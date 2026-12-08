#!/usr/bin/env node
/**
 * 一个只会干一件事的守夜人：把子进程跑起来，文件变了就重起它。
 *
 * 为什么不用 `uvicorn --reload`：它内部是 multiprocessing + 信号，在这套
 * 「脱离终端 + stdio 重定向」的启动方式下，改一次文件 reloader 会停在
 * "Reloading..." 上不再回来，之后所有改动都不生效 —— 看起来就像代码没保存。
 * 自己用 fs.watch 盯着目录、整进程重起，行为可预测，也不依赖 uvicorn 版本。
 *
 * 参数全部走环境变量，因为它是由 tools/am.mjs 拉起来的，不是给人直接跑的：
 *   AM_EXE / AM_ARGS(JSON 数组) / AM_CWD / AM_WATCH / AM_OUT / AM_ERR
 */
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const LOG_DIR = path.join(ROOT, "logs");
const PID_FILE = path.join(LOG_DIR, "supervisor.pid");
const DEFAULT_WATCH = path.join(ROOT, "backend", "app");

const EXE = process.env.AM_EXE;
const CWD = process.env.AM_CWD;
const OUT = process.env.AM_OUT;
const ERR = process.env.AM_ERR;

/** 崩溃重起的退避：1s → 2s → 4s → 8s → 15s 封顶；成功启动后复位。 */
const BACKOFF_CAP = 15_000;
const backoff = (n) => Math.min(1000 * 2 ** Math.max(0, n - 1), BACKOFF_CAP);

const log = (msg) => {
  console.log(`${new Date().toISOString()} ${msg}`);
};

/** 致命错误：既要进 supervisor.log（stdout 被 am 重定向到那里），
 *  也要在直接手动跑的时候看得见，所以两边都写。 */
function fatal(msg) {
  const line = `${new Date().toISOString()} FATAL ${msg}`;
  console.error(line);
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    fs.appendFileSync(path.join(LOG_DIR, "supervisor.log"), `${line}\n`, "utf8");
  } catch {
    /* 日志写不进去也不能因此再挂一次 */
  }
}

if (!EXE || !CWD) {
  fatal(`AM_EXE / AM_CWD 没给（EXE=${EXE ?? "?"} CWD=${CWD ?? "?"}），退出`);
  process.exit(1);
}

/** AM_ARGS 是 am.mjs 用 JSON.stringify 传过来的数组，解析失败说明启动器/手跑参数不对，
 *  以前会抛未捕获异常直接消失，日志里只有一坨 stack，看不出是人参数错了。 */
let ARGS;
try {
  ARGS = JSON.parse(process.env.AM_ARGS || "[]");
  if (!Array.isArray(ARGS)) throw new Error("AM_ARGS 必须是 JSON 数组，例如 [\"-m\",\"uvicorn\",...]");
} catch (e) {
  fatal(`AM_ARGS 解析失败：${e?.message ?? e}；实际值=${JSON.stringify(process.env.AM_ARGS ?? null)}`);
  process.exit(1);
}

/** 端口：从参数里捞 --port，重起前先等老进程把端口让出来，
 *  否则 uvicorn 直接 exit code 3，日志里就是「起一次死一次」的刷屏。 */
const portArg = (() => {
  const i = ARGS.indexOf("--port");
  const n = i >= 0 ? Number(ARGS[i + 1]) : 0;
  return Number.isFinite(n) && n > 0 ? n : 0;
})();

/**
 * 监听目录固定为传入的 AM_WATCH，缺省 backend/app。
 * 绝对不能退化成 ROOT —— 那会把 tools/、frontend/ 一起盯上，
 * 历史日志里就出现过 `change detected (tools\__init__.py)` 这种自杀式重起。
 */
const WATCH = (() => {
  const raw = process.env.AM_WATCH || DEFAULT_WATCH;
  const abs = path.resolve(ROOT, raw);
  if (abs === ROOT) {
    log(`AM_WATCH 指到了项目根 ${ROOT}，范围太大，回退到 ${DEFAULT_WATCH}`);
    return DEFAULT_WATCH;
  }
  return abs;
})();

/* ---------- pid 文件 ---------- */

function writePidFile() {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    fs.writeFileSync(PID_FILE, String(process.pid), "utf8");
  } catch (e) {
    log(`写 ${PID_FILE} 失败：${e?.message ?? e}`);
  }
}

function removePidFile() {
  try {
    // 只删自己的，别把新 supervisor 的 pid 文件删了
    if (fs.existsSync(PID_FILE) && fs.readFileSync(PID_FILE, "utf8").trim() === String(process.pid)) {
      fs.unlinkSync(PID_FILE);
    }
  } catch {
    /* ignore */
  }
}

/* ---------- 子进程 ---------- */

let child = null;
let restarting = false;
let stopping = false;
let failures = 0;
let retryTimer = null;

function portFree(port) {
  return new Promise((resolve) => {
    const s = net.createServer();
    s.once("error", () => resolve(false));
    s.once("listening", () => s.close(() => resolve(true)));
    s.listen(port, "127.0.0.1");
  });
}

async function waitPortFree(port, ms) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    if (await portFree(port)) return true;
    await new Promise((r) => setTimeout(r, 200));
  }
  return false;
}

async function boot() {
  if (stopping) return;
  if (portArg && !(await waitPortFree(portArg, 5000))) {
    log(`端口 ${portArg} 还被占着，先等等再起`);
  }
  if (stopping) return;

  const out = fs.openSync(OUT, "a");
  const err = fs.openSync(ERR, "a");
  child = spawn(EXE, ARGS, {
    cwd: CWD,
    stdio: ["ignore", out, err],
    windowsHide: true,
    env: process.env,
  });
  log(`started pid=${child.pid}`);
  const self = child;

  // 活过 5 秒就算这次启动是好的，失败计数归零（退避复位）
  setTimeout(() => {
    if (child === self) {
      if (failures > 0) log(`已稳定运行，退避复位（之前连续失败 ${failures} 次）`);
      failures = 0;
    }
  }, 5000);

  self.on("error", (e) => {
    log(`spawn 失败：${e?.message ?? e}`);
    if (child === self) child = null;
  });

  self.on("exit", (code, signal) => {
    log(`exited pid=${self.pid} code=${code} signal=${signal}`);
    if (child === self) child = null;
    // 自己挂掉（端口被占、导入报错）不能就这么算了 —— 否则一次崩溃之后
    // 「改代码自动重起」会静默失效，界面上看着像什么都没变。
    if (!restarting && !stopping && child === null) {
      failures += 1;
      const wait = backoff(failures);
      log(`意外退出，${wait}ms 后重起（连续第 ${failures} 次）`);
      retryTimer = setTimeout(() => {
        retryTimer = null;
        if (child === null && !restarting && !stopping) boot();
      }, wait);
    }
  });
}

/** 整棵树杀掉再重起。只杀父进程会留下监听端口的孤儿，下次启动就 EADDRINUSE。 */
function restart(reason) {
  if (restarting || stopping) return;
  restarting = true;
  log(`change detected (${reason}) → restart`);
  const old = child;
  child = null;
  const done = () => {
    if (stopping) {
      restarting = false;
      return;
    }
    boot();
    restarting = false;
  };
  if (!old) {
    done();
    return;
  }
  spawnSync("taskkill", ["/PID", String(old.pid), "/T", "/F"], { windowsHide: true });
  // taskkill 是同步的，但端口释放要一点时间
  setTimeout(done, 400);
}

/* ---------- 启动 ---------- */

writePidFile();
log(`supervisor pid=${process.pid} cwd=${process.cwd()}`);

boot();

if (fs.existsSync(WATCH)) {
  let timer = null;
  fs.watch(WATCH, { recursive: true }, (_event, file) => {
    if (!file) return;
    const name = String(file);
    if (!name.endsWith(".py")) return;
    if (name.includes("__pycache__") || name.includes(".tmp")) return;
    // Windows 的 recursive watch 会报出根本没动过的路径（历史日志里就有 views.py / crud.py
    // 这种 mtime 停在几小时前的「改动」）。重起会打断正在跑的 run —— 恢复流程要么作废旧
    // attempt、要么等一个心跳窗口，代价都是分钟级。这里用 mtime 复核，只有真的刚改过才算。
    try {
      const ageMs = Date.now() - fs.statSync(path.join(WATCH, name)).mtimeMs;
      if (ageMs > 30000) return;
    } catch {
      // 文件被删或改名：当成真改动，走重起
    }
    // 日志里只记相对路径，改动来自哪一目了然
    const shown = path.relative(WATCH, path.join(WATCH, name)) || name;
    clearTimeout(timer);
    timer = setTimeout(() => restart(shown), 350);
  });
  log(`watching ${WATCH}`);
} else {
  log(`监听目录不存在（${WATCH}），只当普通守护用`);
}

/* ---------- 退出 ---------- */

const shutdown = (sig) => {
  if (stopping) return;
  stopping = true;
  log(`收到 ${sig}，退出`);
  if (retryTimer) clearTimeout(retryTimer);
  if (child) {
    spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true });
  }
  removePidFile();
  process.exit(0);
};
process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));
// taskkill /F 是 TerminateProcess，收不到信号；但被正常关闭时至少别留下 pid 文件
process.on("exit", removePidFile);
