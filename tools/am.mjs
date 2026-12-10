#!/usr/bin/env node
/**
 * am — AM-Workflow 的启动器。
 *
 * 设计目标：双击 `AM-Workflow.bat` 就该能用，且「一个地址、改代码立刻生效」。
 *
 *   1. 唯一的入口：`am start` / `am stop` / `am restart` / `am status` / `am url` / `am open` / `am logs`
 *   2. 服务是常驻的（detached + unref + windowsHide）：启动器退出、关掉终端都不带走服务；
 *      浏览器页面关掉后，网关会在宽限期后自动 `am stop`，端口不再一直挂着
 *      （想让它一直跑：`am start --keep-alive`）
 *   3. 一个端口：对外只有网关那一个端口（默认 8099）。网关按路径分流到内部 uvicorn 与内部 Vite，
 *      HMR 的 WebSocket 也走它 —— 所以 dev 与 prod 对用户是同一个地址（见 tools/gateway.mjs）
 *   4. 热更新：dev 下 Vite HMR 改前端浏览器自己变，supervisor 盯 backend/app 改 .py 整进程重起；
 *      重起的那 1~2 秒里网关顶着一张引导页，不会看到白屏
 *   5. 端口被占就在 49152–65535 随机重试，不硬撞：僵尸 socket、别的项目占着 8099
 *      都不再让整个应用起不来；host 永远是 127.0.0.1（AM_PORT_RANDOM 默认随机，=0 仍首选）
 *   6. 启动互斥 + 单实例 + 就绪契约：logs\.start.lock 防并发启动，runs\instance.lock
 *      防第二个实例（第二次 am start 退出 1 并打印已有 pid/端口）；
 *      logs\run.json 是给启动器 / 引导页读的状态文件，字段见 runDoc()
 *
 * 用法：
 *   node tools/am.mjs <command> [flags]
 * 命令：
 *   start [--auto|--dev|--prod] [--no-browser] [--rebuild]
 *   stop / restart
 *   status [--json]
 *   url / open / logs [gateway|api|web|supervisor]
 *   prune [--dry-run] [--force]    清终态且干净的旧 worktree
 *   clean [--yes]                  清 runs/ 下的 run 目录
 */
import { spawn, spawnSync } from "node:child_process";
import net from "node:net";
import path from "node:path";
import process from "node:process";
import {
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { fileURLToPath } from "node:url";
import {
  checkInstanceLock,
  releaseInstanceLock,
  writeInstanceLock,
} from "./instance_lock.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const NODE = process.execPath;
const PY = path.join(ROOT, ".venv", "Scripts", "python.exe");
const VITE_BIN = path.join(ROOT, "frontend", "node_modules", "vite", "bin", "vite.js");
const SUPERVISOR = path.join(ROOT, "tools", "supervisor.mjs");
const GATEWAY = path.join(ROOT, "tools", "gateway.mjs");
const FRONTEND = path.join(ROOT, "frontend");
const SRC_DIR = path.join(FRONTEND, "src");
const DIST_INDEX = path.join(FRONTEND, "dist", "index.html");
const BACKEND = path.join(ROOT, "backend");
const LOG_DIR = path.join(ROOT, "logs");
const RUN_FILE = path.join(LOG_DIR, "run.json");
const LOCK_FILE = path.join(LOG_DIR, ".start.lock");
const SUPERVISOR_PID = path.join(LOG_DIR, "supervisor.pid");
const LAST_ERROR = path.join(LOG_DIR, "last-error.txt");
/** 单实例锁与 worktree 都在存储根下；后端可用 AM_RUNS_DIR 或「存储设置」改根。 */
const RUNS_DIR = path.resolve(process.env.AM_RUNS_DIR || path.join(ROOT, "runs"));
/** 单实例锁默认开：第二个 am start 打印已有 pid/端口后退出 1；0 退回旧的幂等行为。 */
const SINGLE_INSTANCE = process.env.AM_SINGLE_INSTANCE !== "0";
/** 随机私有端口默认开（2026-12-10 切换）：在 49152–65535 里挑；AM_PORT_RANDOM=0 时仍首选 8099。 */
const PORT_RANDOM = process.env.AM_PORT_RANDOM !== "0";

/** 对外端口：用户只需要记这一个。AM_PORT 可覆盖首选值（仍会被占用顺延）。 */
const PUBLIC_PREF = Number(process.env.AM_PORT) || 8099;

/** 返回挡住本次启动的持有者；没有就返回 null（陈旧锁会被清掉）。 */
function instanceHeldByOther() {
  if (!SINGLE_INSTANCE) return null;
  const guard = checkInstanceLock(RUNS_DIR);
  return guard.ok ? null : guard.holder;
}

/** 把已经在跑的实例登记进锁；pid 未知时不写，免得留下立刻过期的锁。 */
function rememberInstance(port, pid) {
  if (SINGLE_INSTANCE && pid) writeInstanceLock(RUNS_DIR, { pid, port });
}
/** 内部端口只给网关用，不对外暴露（+10000 是为了跟常用端口错开，少撞车）。 */
const API_PREF = PUBLIC_PREF + 10000;
const WEB_PREF = 5173 + 10000;

/** 冷启动上限。第一次要装依赖 / 建库，留足；正常 2~8s。 */
const START_TIMEOUT = 120_000;
/** 锁超过这个时长就当陈旧（上一次 start 被强杀，没来得及删锁）。 */
const LOCK_TTL = 300_000;
/** 服务在跑但此刻没就绪（API 自动重载中）时，先等这么久再考虑重起。 */
const ATTACH_WAIT = 45_000;

const MODE_LABEL = { dev: "dev（HMR 热更新）", prod: "prod（构建产物）" };

mkdirSync(LOG_DIR, { recursive: true });

/* ---------- 小工具 ---------- */

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 端口能连上就算活着；连不上（含被僵尸占着）就算不可用。 */
function tcpAlive(port) {
  if (!port) return Promise.resolve(false);
  return new Promise((resolve) => {
    const s = net.connect({ host: "127.0.0.1", port });
    const done = (v) => {
      s.destroy();
      resolve(v);
    };
    s.setTimeout(600);
    s.once("connect", () => done(true));
    s.once("error", () => done(false));
    s.once("timeout", () => done(false));
  });
}

/** 端口能不能 bind。僵尸 socket 会让 bind 直接 EADDRINUSE，正好当作「不可用」。 */
function portBindable(port) {
  return new Promise((resolve) => {
    const s = net.createServer();
    s.once("error", () => resolve(false));
    s.once("listening", () => s.close(() => resolve(true)));
    s.listen(port, "127.0.0.1");
  });
}

/** 本次启动已经分配给别的服务的端口。端口是「先决定后绑定」，
 *  光看 bind 会被自己的规划坑到 —— 先规划给 API 的端口，
 *  后面规划别的服务时不去撞它。 */
const reserved = new Set();

/** 留给手动起的 Mock（README 里那条 `--port 8100`），自动分配时绕开。 */
const HANDS_ON_PORTS = new Set([8100]);
/** 私有端口段（IANA dynamic/private），避开 8000–9000 里常见的邻居项目。 */
const PRIVATE_PORT_MIN = 49152;
const PRIVATE_PORT_MAX = 65535;

function randomPort() {
  return PRIVATE_PORT_MIN + Math.floor(Math.random() * (PRIVATE_PORT_MAX - PRIVATE_PORT_MIN + 1));
}

/**
 * 端口分配（03 R11）：默认 `AM_PORT_RANDOM=1` 直接在 49152–65535 随机重试 20 次；
 * `AM_PORT_RANDOM=0` 时仍首选偏好端口（8099 / 18099 / 15173），被占才随机。
 * host 始终是 127.0.0.1，随机化只影响端口号。
 */
async function pickPort(pref) {
  const candidates = [];
  if (!PORT_RANDOM) candidates.push(pref);
  for (let i = 0; i < 20; i += 1) candidates.push(randomPort());
  for (const p of candidates) {
    if (reserved.has(p) || HANDS_ON_PORTS.has(p)) continue;
    if (await portBindable(p)) {
      reserved.add(p);
      return p;
    }
  }
  return pref;
}

function http(target, ms = 1500) {
  return fetch(target, { signal: AbortSignal.timeout(ms), redirect: "follow" });
}

function logPath(name) {
  return { out: path.join(LOG_DIR, `${name}.log`), err: path.join(LOG_DIR, `${name}.err.log`) };
}

/** pid 还活着吗。Windows 上 process.kill(pid, 0) 对已退出的进程抛 ESRCH；
 *  对没权限访问的进程抛 EPERM —— 那也是「活着」。 */
function pidAlive(pid) {
  if (!pid) return false;
  try {
    process.kill(Number(pid), 0);
    return true;
  } catch (e) {
    return e?.code === "EPERM";
  }
}

/** run.json 记的那套进程树还活着吗。
 *  和「此刻是否就绪」是两件事：dev 下 uvicorn 每次改 backend/app 都会重起一两秒，
 *  这期间 isReady() 是 false，但服务其实好好的 —— 不能因此把整套服务杀掉重来。 */
function stackAlive(saved) {
  const pids = saved?.pids ?? {};
  if (!pidAlive(pids.gateway)) return false;
  if (saved?.mode === "prod") return pidAlive(pids.api);
  return pidAlive(pids.supervisor) && pidAlive(pids.web);
}

/** 一次 netstat 拿到「端口 → 监听 pid」，比逐个端口查快也稳。 */
function listenMap(ports) {
  const want = new Set(ports.map(Number).filter(Boolean));
  const map = new Map();
  let out = "";
  try {
    out = spawnSync("netstat", ["-ano"], { encoding: "utf8", windowsHide: true, timeout: 15000 }).stdout || "";
  } catch {
    return map;
  }
  for (const line of out.split(/\r?\n/)) {
    const m = line.match(/TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)/);
    if (!m) continue;
    const port = Number(m[1]);
    if (want.has(port)) map.set(port, Number(m[2]));
  }
  return map;
}

function killTree(pid) {
  if (!pid || Number(pid) === process.pid) return false;
  try {
    const r = spawnSync("taskkill", ["/PID", String(pid), "/T", "/F"], { stdio: "ignore", windowsHide: true });
    return r.status === 0;
  } catch {
    return false;
  }
}

/**
 * 跑一段 PowerShell，把输出当 JSON 解析。
 *
 * 为什么走 -EncodedCommand：以前是把多行脚本 join("\n") 塞进 -Command，
 * powershell 把换行当成语句分隔符，`Get-CimInstance ... \n | Where-Object`
 * 就变成「空的管道元素」，整段报错 → stdout 为空 → catch 返回 []，
 * 于是 projectProcs() 永远是空数组，stop 杀不掉 supervisor（端口 6 秒后又活）。
 * EncodedCommand 传的是 UTF-16LE 的 base64，换行原样保留，也不受代码页影响。
 */
function psJson(script) {
  // 关掉进度流，避免 stderr 里冒出 CLIXML 噪声
  const full = `$ProgressPreference = 'SilentlyContinue'\n${script}`;
  const encoded = Buffer.from(full, "utf16le").toString("base64");
  const r = spawnSync(
    "powershell",
    ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
    { encoding: "utf8", windowsHide: true, timeout: 20000 },
  );
  // 输出前可能带 BOM，直接 JSON.parse 会炸
  const out = (r.stdout || "").replace(/^\uFEFF/, "").trim();
  if (!out) {
    // 结果为空时 stderr 里常混着 CLIXML 进度流（"正在准备首次使用模块"），不是真错误
    const err = (r.stderr || "")
      .replace(/^#< CLIXML\s*/i, "")
      .replace(/<Objs[\s\S]*<\/Objs>/i, "")
      .trim();
    if (err) console.error(`  ! PowerShell 报错：${err.split(/\r?\n/)[0]}`);
    return [];
  }
  try {
    const parsed = JSON.parse(out);
    return Array.isArray(parsed) ? parsed : [parsed];
  } catch {
    console.error("  ! 进程列表不是合法 JSON，跳过残留扫描");
    return [];
  }
}

/** 新建的日志先写 UTF-8 BOM：否则 Windows PowerShell 5.1 的 Get-Content 会按 GBK 解，中文全变乱码。 */
function ensureBom(file) {
  try {
    if (!existsSync(file) || statSync(file).size === 0) writeFileSync(file, "\uFEFF", "utf8");
  } catch {
    /* 写不了 BOM 也别挡启动 */
  }
}

/** detached + unref：启动器退出后服务继续活，这是「关窗口不结束」的关键。 */
function spawnDetached(exe, args, cwd, name, envExtra = {}) {
  const p = logPath(name);
  ensureBom(p.out);
  ensureBom(p.err);
  const out = openSync(p.out, "a");
  const err = openSync(p.err, "a");
  const child = spawn(exe, args, {
    cwd,
    env: { ...process.env, PYTHONIOENCODING: "utf-8", ...envExtra },
    detached: true,
    windowsHide: true,
    stdio: ["ignore", out, err],
  });
  child.unref();
  return child.pid;
}

function tailOf(file, lines = 40) {
  try {
    const all = readFileSync(file, "utf8").replace(/^\uFEFF/, "").split(/\r?\n/);
    return all.slice(Math.max(0, all.length - lines)).join("\n").trim();
  } catch {
    return "";
  }
}

function readVersion() {
  try {
    return JSON.parse(readFileSync(path.join(FRONTEND, "package.json"), "utf8")).version ?? "0.1.0";
  } catch {
    return "0.1.0";
  }
}
const VERSION = readVersion();

/* ---------- run.json：给启动器 / 引导页读的就绪契约 ---------- */

function readRun() {
  try {
    return JSON.parse(readFileSync(RUN_FILE, "utf8"));
  } catch {
    return null;
  }
}

function writeRun(data) {
  writeFileSync(RUN_FILE, JSON.stringify(data, null, 2), "utf8");
}

function updateRun(patch) {
  writeRun({ ...(readRun() || {}), ...patch, updatedAt: new Date().toISOString() });
}

function clearRun() {
  try {
    rmSync(RUN_FILE, { force: true });
  } catch {
    /* ignore */
  }
}

/**
 * 字段名是契约：boot.html / `am status --json` / 外部脚本都按这几个键读，别改名。
 *
 *   ports.public  对外端口（唯一需要记的）
 *   ports.api     内部 API 端口
 *   ports.web     内部 Vite 端口（prod 为 0）
 *   url           浏览器应该打开的地址，永远是 public 那个
 */
function runDoc({ mode, ports, pids, ready, phase, error = null, url = "", startedAt }) {
  const now = new Date().toISOString();
  return {
    mode,
    ports: {
      public: ports.public,
      api: ports.api,
      web: ports.web || 0,
    },
    pids: {
      gateway: pids.gateway || 0,
      api: pids.api || 0,
      web: pids.web || 0,
      supervisor: pids.supervisor || 0,
    },
    url,
    ready: Boolean(ready),
    phase,
    error: error,
    startedAt: startedAt || now,
    updatedAt: now,
    version: VERSION,
  };
}

function writeLastError(reason, mode) {
  const lines = [
    `时间：${new Date().toLocaleString()}`,
    `模式：${mode}`,
    `原因：${reason}`,
    "",
    "---- gateway.err.log 尾部 ----",
    tailOf(logPath("gateway").err, 20) || "（空）",
    "",
    "---- api.err.log 尾部 ----",
    tailOf(logPath("api").err, 40) || "（空）",
    "",
    "---- api.log 尾部 ----",
    tailOf(logPath("api").out, 20) || "（空）",
  ];
  if (mode === "dev") {
    lines.push("", "---- web.err.log 尾部 ----", tailOf(logPath("web").err, 20) || "（空）");
  }
  try {
    writeFileSync(LAST_ERROR, lines.join("\n"), "utf8");
  } catch {
    /* 写不了就算了 */
  }
}

/* ---------- 启动锁 ---------- */

function readLock() {
  try {
    return JSON.parse(readFileSync(LOCK_FILE, "utf8"));
  } catch {
    return null;
  }
}

/** 抢锁。拿到返回 {ok:true}；被活进程持有时返回持有者；陈旧锁直接抢。 */
function tryLockOnce() {
  try {
    const fd = openSync(LOCK_FILE, "wx");
    writeFileSync(fd, JSON.stringify({ pid: process.pid, at: new Date().toISOString() }));
    closeSync(fd);
    return { ok: true };
  } catch (e) {
    if (e?.code !== "EEXIST") throw e;
    const held = readLock();
    const age = held?.at ? Date.now() - Date.parse(held.at) : Infinity;
    if (held?.pid && pidAlive(held.pid) && age < LOCK_TTL) return { ok: false, holder: held };
    // 持有者已经没了，或锁放太久：当成陈旧锁抢过来
    try {
      rmSync(LOCK_FILE, { force: true });
    } catch {
      /* ignore */
    }
    return { ok: false, stale: true };
  }
}

function acquireLock() {
  for (let i = 0; i < 4; i += 1) {
    const r = tryLockOnce();
    if (r.ok || r.holder) return r;
  }
  return { ok: false, holder: null };
}

function releaseLock() {
  const held = readLock();
  if (!held || Number(held.pid) === process.pid) {
    try {
      rmSync(LOCK_FILE, { force: true });
    } catch {
      /* ignore */
    }
  }
}

function readSupervisorPid() {
  try {
    const n = Number(readFileSync(SUPERVISOR_PID, "utf8").trim());
    return Number.isFinite(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

/* ---------- 状态探测 ---------- */

/** 读 run.json 并看端口。旧版本的 run.json（dev 双端口时代）没有 ports.public，
 *  退回它的 ports.api —— 只影响「清理残留」这一条路径，清完就会写成新格式。 */
async function inspect() {
  const saved = readRun();
  const ports = {
    public: saved?.ports?.public ?? saved?.ports?.api ?? PUBLIC_PREF,
    api: saved?.ports?.api ?? API_PREF,
    web: saved?.ports?.web ?? WEB_PREF,
  };
  const [pub, api, web] = await Promise.all([
    tcpAlive(ports.public),
    tcpAlive(ports.api),
    tcpAlive(ports.web),
  ]);
  return { saved, ports, public: pub, api, web, mode: saved?.mode ?? "dev" };
}

async function apiHealthy(port) {
  try {
    const r = await http(`http://127.0.0.1:${port}/api/health`);
    return r.status === 200;
  } catch {
    return false;
  }
}

/** 界面是否真的能渲染：200 且 body 里有挂载点。
 *  只看 TCP 通会把「Vite 起来但编译报错」也算成就绪，用户打开就是白屏；
 *  网关没就绪时首页是引导页（没有挂载点），正好也不会误判。 */
async function shellServed(port) {
  try {
    const r = await http(`http://127.0.0.1:${port}/`);
    if (r.status !== 200) return false;
    const body = await r.text();
    return body.includes('<div id="root">');
  } catch {
    return false;
  }
}

/** 对外端口同时满足「API 通」和「界面能渲染」就算就绪 —— 不管内部是 dev 还是 prod。 */
async function isReady(ports) {
  if (!(await apiHealthy(ports.public))) return false;
  return shellServed(ports.public);
}

/**
 * 本项目拉着、但没记在 run.json 里的进程。
 *
 * 为什么需要：`am stop` 以前只认 run.json 里那几个 pid。一旦 run.json 被覆盖过
 * （比如手动起过服务、或者上一次 stop 只杀了一半），supervisor 就成了孤儿，
 * 它会立刻把 api / vite 重新拉起来 —— 表现就是「点了停止，一秒后又起来了」，
 * 甚至两个 uvicorn 抢同一个端口。
 *
 * 只认命令行里带本项目绝对路径的 node / python，绝不误杀别的项目。
 */
function projectProcs() {
  const root = ROOT.replace(/'/g, "''");
  const script = [
    "$ErrorActionPreference = 'Stop'",
    "$OutputEncoding = New-Object System.Text.UTF8Encoding $false",
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false",
    `$root = '${root}'`,
    "$list = @(Get-CimInstance Win32_Process | Where-Object {",
    "  $_.CommandLine -and $_.CommandLine.Contains($root) -and ($_.Name -eq 'node.exe' -or $_.Name -eq 'python.exe')",
    "})",
    "$list | ForEach-Object { [pscustomobject]@{ pid = [int]$_.ProcessId; name = $_.Name; cmd = $_.CommandLine } } | ConvertTo-Json -Compress",
  ].join("\n");
  return psJson(script).filter((p) => /gateway\.mjs|supervisor\.mjs|vite\.js|uvicorn|am\.mjs/.test(p.cmd || ""));
}

/* ---------- 前端产物 ---------- */

/** src 下最新的 mtime 比 dist/index.html 新，就说明产物过期了。 */
function srcNewerThan(distIndex) {
  let newest = 0;
  const walk = (dir) => {
    let entries = [];
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      if (e.name === "node_modules" || e.name.startsWith(".")) continue;
      const full = path.join(dir, e.name);
      if (e.isDirectory()) {
        walk(full);
      } else {
        try {
          newest = Math.max(newest, statSync(full).mtimeMs);
        } catch {
          /* ignore */
        }
      }
    }
  };
  walk(SRC_DIR);
  let built = 0;
  try {
    built = statSync(distIndex).mtimeMs;
  } catch {
    built = 0;
  }
  return newest > built;
}

/** prod 的构建条件：dist 缺失 / --rebuild / src 比产物新。否则复用，别每次都等 build。 */
function distUsable() {
  return existsSync(DIST_INDEX) && !srcNewerThan(DIST_INDEX);
}

/* ---------- 浏览器 ---------- */

function openBrowser(url) {
  if (!url) return;
  try {
    spawn("cmd", ["/c", "start", "", url], { detached: true, stdio: "ignore", windowsHide: true }).unref();
  } catch {
    console.log(`   手动打开：${url}`);
  }
}

/* ---------- start ---------- */

async function waitReady(mode, ports, pids, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let lastCheck = Date.now();
  while (Date.now() < deadline) {
    if (await isReady(ports)) return { ok: true };
    const now = Date.now();
    if (now - lastCheck > 3000) {
      lastCheck = now;
      // 进程都没了就别干等 120 秒
      if (!pidAlive(pids.gateway)) return { ok: false, why: "网关进程已退出（看 am logs gateway）" };
      if (mode === "dev") {
        if (!pidAlive(pids.supervisor)) return { ok: false, why: "supervisor 进程已退出（看 am logs supervisor）" };
        if (!pidAlive(pids.web)) return { ok: false, why: "Vite 进程已退出（看 am logs web）" };
      } else if (!pidAlive(pids.api)) {
        return { ok: false, why: "API 进程已退出（看 am logs api）" };
      }
    }
    await sleep(400);
  }
  return { ok: false, why: `等了 ${Math.round(timeoutMs / 1000)}s，API 或界面仍未就绪` };
}

function printStartBanner(mode) {
  console.log(`· 启动 ${MODE_LABEL[mode]}`);
}

/** 锁已经是我们的了，放心清残留、起服务。rebuild=强制重建前端产物（prod）。 */
async function startLocked(mode, open, rebuild = false) {
  // 单实例：plain start 撞上活锁直接失败，输出已有 pid/端口（A9）。
  // --rebuild 是显式重启，允许往下走；它会在下面自己 cmdStop 收掉旧实例。
  const held = rebuild ? null : instanceHeldByOther();
  if (held) {
    console.error(`✗ 已有实例在运行：pid ${held.pid} · http://127.0.0.1:${held.port}`);
    console.error("  先 am stop 再启动；要保留旧的「重复 start 幂等」行为，设 AM_SINGLE_INSTANCE=0");
    return 1;
  }
  const st = await inspect();
  const saved = st.saved;
  // prod 下源码比 dist 新：复用旧产物会让人看到旧页面，宁可重启一次
  const stale = saved?.mode === "prod" && srcNewerThan(DIST_INDEX);

  if (saved?.ready && saved.phase === "ready" && !rebuild && !stale && (await isReady(saved.ports))) {
    console.log(`✓ 已经在运行（${MODE_LABEL[saved.mode]}），不重启`);
    if (mode && saved.mode && mode !== saved.mode) {
      console.log(`  想换成 ${MODE_LABEL[mode]}：am restart --${mode}`);
    }
    rememberInstance(saved.ports.public, saved.pids?.gateway);
    printUrls(saved.mode, saved.ports);
    if (open) openBrowser(saved.url);
    return 0;
  }
  if (stale && !rebuild) console.log("· 源码比构建产物新，重新构建后重启");

  // 进程树还活着、只是这一刻没就绪（API 在自动重载 / 上一轮 start 还没走完）—— 等它，别重起。
  // 以前这里直接落到下面的「清理残留 + 启动」：双击一次就等于把整套服务杀掉重来，
  // 浏览器恰好在重起窗口里被打开 → 白屏 → 再双击 → 再重起，永远打不开。
  if (!rebuild && !stale && saved && (saved.phase === "ready" || saved.phase === "starting") && stackAlive(saved)) {
    const startedAt = Date.parse(saved.startedAt || "") || Date.now();
    const waitMs =
      saved.phase === "starting"
        ? Math.max(5000, START_TIMEOUT - (Date.now() - startedAt))
        : ATTACH_WAIT;
    console.log(
      saved.phase === "starting"
        ? "· 上一次启动还没走完，等它就绪（不重启）"
        : "· 服务在跑，但这一刻没就绪（多半是 API 在自动重载），等它恢复（不重启）",
    );
    const r = await waitReady(saved.mode, saved.ports, saved.pids, waitMs);
    if (r.ok) {
      const url = saved.url || `http://127.0.0.1:${saved.ports.public}`;
      updateRun({ mode: saved.mode, ports: saved.ports, pids: saved.pids, ready: true, phase: "ready", url, error: null });
      console.log(`✓ 已恢复（${MODE_LABEL[saved.mode]}），没有重启`);
      rememberInstance(saved.ports.public, saved.pids?.gateway);
      printUrls(saved.mode, saved.ports);
      if (open) openBrowser(url);
      return 0;
    }
    console.log(`· 等不到恢复（${r.why}），按残留实例处理`);
  }

  // 有半截实例（只有一半进程活着）或残留端口 —— 先清干净再起。
  // 以前这里没锁，双击两次会把对方半截实例清掉互相打架；现在有锁，清理是安全的。
  if (st.saved || st.public || st.api || st.web) {
    console.log("· 清理上一次的残留实例");
    await cmdStop(true);
  }

  const pythonExe = existsSync(PY) ? PY : "python";
  if (pythonExe === "python") console.log("· 没找到 .venv\\Scripts\\python.exe，回退用 PATH 里的 python");

  // 前置检查：dev 没有 vite 就不可能起得来，别拉起一半再报「已就绪」
  if (mode === "dev" && !existsSync(VITE_BIN)) {
    console.error("✗ dev 模式缺前端依赖：frontend\\node_modules\\vite\\bin\\vite.js 不存在");
    console.error("  修：npm --prefix frontend install　　或用 am start --prod（需要已有 dist）");
    return 1;
  }

  printStartBanner(mode);

  reserved.clear();
  // 先定对外端口：内部端口就算顺延了，用户看到的地址也尽量还是 8099
  const publicPort = await pickPort(PUBLIC_PREF);
  const apiPort = await pickPort(API_PREF);
  const webPort = mode === "dev" ? await pickPort(WEB_PREF) : 0;
  const ports = { public: publicPort, api: apiPort, web: webPort };
  const pids = { gateway: 0, api: 0, web: 0, supervisor: 0 };
  const startedAt = new Date().toISOString();

  // 先落盘 starting，外部（启动器 / 引导页 / 第二个 start）才能判断「在启动中」
  writeRun(runDoc({ mode, ports, pids, ready: false, phase: "starting", url: `http://127.0.0.1:${publicPort}`, startedAt }));

  pids.gateway = spawnDetached(NODE, [GATEWAY], ROOT, "gateway", {
    AM_PUBLIC_PORT: String(publicPort),
    AM_MODE: mode,
    AM_API_PORT: String(apiPort),
    AM_WEB_PORT: String(webPort),
    // 页面关掉/长时间没人用 → 网关自己执行 am stop（--keep-alive 可关闭）
    AM_AUTO_STOP: autoStopEnabled() ? "1" : "0",
  });
  // 锁里记网关 pid：它是「这个实例」的主进程，服务比启动器活得久。
  rememberInstance(publicPort, pids.gateway);
  console.log(`  ✓ 网关         pid ${pids.gateway} · http://127.0.0.1:${publicPort} · 对外唯一端口`);

  if (mode === "dev") {
    pids.supervisor = spawnDetached(NODE, [SUPERVISOR], BACKEND, "supervisor", {
      AM_EXE: pythonExe,
      AM_ARGS: JSON.stringify([
        "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(apiPort),
      ]),
      AM_CWD: BACKEND,
      AM_WATCH: path.join(BACKEND, "app"),
      AM_OUT: logPath("api").out,
      AM_ERR: logPath("api").err,
      AM_DISABLE_DIST: "1",
    });
    console.log(`  ✓ API          supervisor ${pids.supervisor} · 内部 :${apiPort} · 改 backend/app 自动重起`);

    pids.web = spawnDetached(
      NODE,
      [VITE_BIN, "--host", "127.0.0.1", "--port", String(webPort), "--strictPort"],
      FRONTEND,
      "web",
      { AM_API_TARGET: `http://127.0.0.1:${apiPort}` },
    );
    console.log(`  ✓ 前端 Vite    pid ${pids.web} · 内部 :${webPort} · HMR 经网关透传`);
  } else {
    if (rebuild || !distUsable()) {
      if (!existsSync(VITE_BIN)) {
        const why = "前端产物过期或缺失，但又没有 vite 可以构建";
        writeRun(runDoc({ mode, ports, pids, ready: false, phase: "failed", error: why, startedAt }));
        writeLastError(why, mode);
        console.error(`✗ ${why}；执行 npm --prefix frontend install 后重试`);
        return 1;
      }
      console.log("  构建前端产物…");
      const built = spawnSync(NODE, [VITE_BIN, "build"], { cwd: FRONTEND, stdio: "inherit", windowsHide: true });
      if (built.status !== 0) {
        const why = "前端构建失败";
        writeRun(runDoc({ mode, ports, pids, ready: false, phase: "failed", error: why, startedAt }));
        writeLastError(why, mode);
        console.error("✗ 前端构建失败，已中止");
        return 1;
      }
    } else {
      console.log("  复用已有构建产物（需要重构建加 --rebuild）");
    }

    pids.api = spawnDetached(
      pythonExe,
      ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(apiPort)],
      BACKEND,
      "api",
      { AM_DISABLE_DIST: "0" },
    );
    console.log(`  ✓ API          pid ${pids.api} · 内部 :${apiPort} · 同源托管 dist`);
  }

  updateRun(runDoc({ mode, ports, pids, ready: false, phase: "starting", url: `http://127.0.0.1:${publicPort}`, startedAt }));
  console.log("");
  const result = await waitReady(mode, ports, pids, START_TIMEOUT);

  if (!result.ok) {
    // 失败就把这次拉起来的进程收掉，别留个 supervisor 在后台空转、反复重起失败的 api
    for (const pid of [pids.web, pids.supervisor, pids.api, pids.gateway]) {
      if (pid) killTree(pid);
    }
    releaseInstanceLock(RUNS_DIR, pids.gateway);
    writeRun(runDoc({ mode, ports, pids, ready: false, phase: "failed", error: result.why, startedAt }));
    writeLastError(result.why, mode);
    console.log("");
    console.error(`✗ 启动失败：${result.why}`);
    console.error(`  详情见 ${LAST_ERROR}`);
    return 1;
  }

  // dev 的 api 真实 pid 由 supervisor 拉起，从监听端口反查，stop 就不用全靠扫描
  if (mode === "dev") {
    const lm = listenMap([apiPort]);
    pids.api = lm.get(apiPort) || 0;
  }
  const url = `http://127.0.0.1:${publicPort}`;
  writeRun(runDoc({ mode, ports, pids, ready: true, phase: "ready", url, startedAt }));

  console.log("");
  console.log(`✓ ${MODE_LABEL[mode]}已就绪（关掉这个窗口不影响运行）`);
  console.log(
    autoStopEnabled()
      ? "  关掉浏览器页面后会自动停止；想让它常驻：am restart --keep-alive"
      : "  自动停服已关闭（--keep-alive）：关掉页面也会继续运行",
  );
  console.log("");
  printUrls(mode, ports);
  if (open) openBrowser(url);
  return 0;
}

async function cmdStart(mode, open, rebuild = false) {
  const deadline = Date.now() + START_TIMEOUT;
  let noticed = false;
  for (;;) {
    const lock = acquireLock();
    if (lock.ok) {
      try {
        return await startLocked(mode, open, rebuild);
      } finally {
        releaseLock();
      }
    }

    // 另一个 start 正在跑：等它就绪，而不是把半截实例清掉重来
    if (!noticed) {
      console.log(`· 已有启动流程在跑（pid ${lock.holder?.pid ?? "?"}），等它就绪…`);
      noticed = true;
    }
    const saved = readRun();
    if (saved?.ready && saved.phase === "ready" && (await isReady(saved.ports))) {
      console.log("✓ 已在运行（另一个启动流程刚完成）");
      printUrls(saved.mode, saved.ports);
      if (open) openBrowser(saved.url);
      return 0;
    }
    if (saved?.phase === "failed" && saved.error) {
      console.error(`✗ 另一个启动流程失败：${saved.error}`);
      return 1;
    }
    if (Date.now() > deadline) {
      console.error("! 启动仍在进行中（已等 120s），再等一会或看 am logs api");
      return 3;
    }
    await sleep(500);
  }
}

/* ---------- stop ---------- */

/** 连续盯 ms 毫秒，端口一直没人监听才算真的停了。 */
async function portsStayClosed(ports, ms) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    const alive = await Promise.all(ports.map((p) => tcpAlive(p)));
    if (alive.some(Boolean)) return false;
    await sleep(300);
  }
  return true;
}

async function cmdStop(quiet = false) {
  const first = readRun();
  // 只认「本项目记录过的端口」+ 默认端口，别把邻居项目的 8100 也扫进来
  const ports = [
    ...new Set([
      first?.ports?.public ?? PUBLIC_PREF,
      first?.ports?.api ?? API_PREF,
      first?.ports?.web ?? WEB_PREF,
      PUBLIC_PREF,
      API_PREF,
      WEB_PREF,
    ]),
  ].filter(Boolean);

  // 每轮都重读 run.json：上一轮已经删掉了，别拿陈旧 pid 去杀（Windows 会回收 pid）
  const collect = () => {
    const saved = readRun() ?? {};
    const map = new Map();
    const sup = readSupervisorPid() ?? saved.pids?.supervisor ?? 0;
    if (sup) map.set(Number(sup), "supervisor");
    for (const [name, pid] of Object.entries(saved.pids ?? {})) {
      if (pid && Number(pid) !== process.pid) map.set(Number(pid), name);
    }
    // 这一条同时覆盖「还卡在等锁的 am.mjs start」—— 放锁之前先清掉，
    // 否则 stop 一放锁它就抢过去把整套服务重新拉起来（实测就是这么复活的）
    for (const p of projectProcs()) {
      if (p.pid && Number(p.pid) !== process.pid) map.set(Number(p.pid), "残留");
    }
    for (const [port, pid] of listenMap(ports)) {
      if (pid && pid !== process.pid) map.set(pid, `:${port}`);
    }
    return map;
  };

  let stopped = false;
  for (let round = 1; round <= 3; round += 1) {
    const targets = collect();
    // 本来就没东西在跑：不用陪等 3 秒
    if (targets.size === 0) {
      const alive = (await Promise.all(ports.map((p) => tcpAlive(p)))).some(Boolean);
      if (!alive) {
        stopped = true;
        break;
      }
    }
    // supervisor 必须第一个死，否则它下一秒就把刚杀掉的 api 拉回来；网关第二（对外端口先松手）
    const order = { supervisor: 0, gateway: 1 };
    const ordered = [...targets.entries()].sort(
      (a, b) => (order[a[1]] ?? 2) - (order[b[1]] ?? 2),
    );
    for (const [pid, name] of ordered) {
      if (killTree(pid) && !quiet) console.log(`  · 结束 ${name} pid ${pid}`);
    }

    // 状态文件是「在运行 / 在启动」的唯一凭据，先清掉；清锁会放行等锁的 start，
    // 所以下面必须再复查一轮，不能清完就走
    clearRun();
    const held = readLock();
    if (!held || !pidAlive(held.pid)) {
      try {
        rmSync(LOCK_FILE, { force: true });
      } catch {
        /* ignore */
      }
    }
    try {
      rmSync(SUPERVISOR_PID, { force: true });
    } catch {
      /* ignore */
    }

    // 连续 3 秒复查：杀干净了才是真停住
    const closed = await portsStayClosed(ports, 3000);
    const left = collect();
    if (closed && left.size === 0) {
      stopped = true;
      break;
    }
    if (!quiet) {
      console.log(`  ! 第 ${round} 轮之后端口或进程又出现了（剩 ${left.size} 个进程），再清一次`);
    }
  }

  // 杀干净才放实例锁；没停住的半截实例继续挡着下一次 start。
  if (stopped) releaseInstanceLock(RUNS_DIR);
  if (!quiet) console.log(stopped ? "✓ 已停止" : "! 端口仍被占用，可能刚被别的进程抢走");
  return stopped ? 0 : 1;
}

/* ---------- status / url / open / logs ---------- */

function runUrl(ports, saved) {
  return saved?.url || `http://127.0.0.1:${ports.public}`;
}

async function cmdStatus(jsonMode) {
  const st = await inspect();
  const saved = st.saved;
  const mode = st.mode;
  const ports = st.ports;
  const phase = saved?.phase ?? "failed";
  const url = runUrl(ports, saved);

  const readyNow = saved?.ready ? await isReady(ports) : false;
  const exitCode = readyNow ? 0 : phase === "starting" ? 3 : 1;

  if (jsonMode) {
    const doc = runDoc({
      mode,
      ports,
      pids: saved?.pids ?? {},
      ready: readyNow,
      phase: saved ? phase : "failed",
      error: saved ? saved.error ?? null : "未运行（没有 logs\\run.json）",
      url: saved?.url ?? url,
      startedAt: saved?.startedAt,
    });
    doc.live = { public: st.public, api: st.api, web: st.web };
    if (saved?.updatedAt) doc.updatedAt = saved.updatedAt;
    console.log(JSON.stringify(doc, null, 2));
    return exitCode;
  }

  if (!saved) {
    const live = st.public || st.api || st.web;
    console.log(live ? "没有 run.json，但端口上有服务（残留实例）" : "未运行");
    return 1;
  }

  const rows = [
    ["网关", st.public, ports.public, saved.pids?.gateway],
    ["API", st.api, ports.api, saved.pids?.api],
    ["前端", mode === "dev" ? st.web : null, ports.web, saved.pids?.web],
  ];
  console.log("");
  console.log(`  AM-Workflow · ${MODE_LABEL[mode]}  `);
  console.log("");
  for (const [name, alive, port, pid] of rows) {
    if (alive === null) continue;
    const tag = name === "网关" ? "对外" : "内部";
    console.log(
      `  ${name.padEnd(4, " ")} ${alive ? "运行中" : "已停止"}  :${port}${pid ? `  pid ${pid}` : ""}  ${tag}`,
    );
  }
  console.log("");

  if (!readyNow) {
    if (phase === "starting") console.log("  状态  启动中…");
    else if (phase === "failed") console.log(`  状态  启动失败：${saved.error || "未知原因"}（见 logs\\last-error.txt）`);
    else console.log("  状态  未就绪（执行 am start 拉起）");
    return exitCode;
  }

  console.log(`  启动于 ${new Date(saved.startedAt).toLocaleString()}`);
  console.log("");
  printUrls(mode, ports);
  return 0;
}

async function cmdUrl() {
  const st = await inspect();
  if (!st.saved?.ready || !(await isReady(st.ports))) {
    console.error("未运行");
    return 1;
  }
  console.log(runUrl(st.ports, st.saved));
  return 0;
}

async function cmdOpen() {
  const st = await inspect();
  if (!st.saved?.ready || !(await isReady(st.ports))) {
    console.error("还没有在运行，先执行 am start");
    return 1;
  }
  openBrowser(runUrl(st.ports, st.saved));
  console.log("已打开界面");
  return 0;
}

function printUrls(mode, ports) {
  console.log(`  界面  http://127.0.0.1:${ports.public}`);
  console.log(`  API   http://127.0.0.1:${ports.public}/api   ·   http://127.0.0.1:${ports.public}/docs 看接口`);
  if (mode === "dev") {
    console.log(`  内部  api :${ports.api} · web :${ports.web}（只给网关用，浏览器不用管）`);
  } else {
    console.log(`  内部  api :${ports.api}（同源托管 dist）`);
  }
  console.log(`  日志  ${LOG_DIR}  (am logs gateway | api | web | supervisor)`);
}

function cmdLogs(name) {
  const file = path.join(LOG_DIR, `${name || "api"}.log`);
  if (!existsSync(file)) {
    console.error(`没有 ${file}；用 am logs gateway | api | web | supervisor`);
    return 1;
  }
  const tail = spawn("powershell", ["-NoProfile", "-Command", `Get-Content -Path '${file}' -Tail 40 -Wait -Encoding UTF8`], {
    stdio: "inherit",
  });
  tail.on("exit", () => process.exit(0));
  return 0;
}

/* ---------- 回收：worktree 与 run 目录 ---------- */

function backendPython() {
  return existsSync(PY) ? PY : "python";
}

function cmdPrune(dryRun, force) {
  const args = ["prune"];
  if (dryRun) args.push("--dry-run");
  if (force) args.push("--force");
  const done = spawnSync(backendPython(), ["-m", "app.engine.worktree", ...args], {
    cwd: BACKEND,
    stdio: "inherit",
    windowsHide: true,
    env: { ...process.env, PYTHONIOENCODING: "utf-8" },
  });
  return done.status ?? 1;
}

/** 只清 AM_RUNS_DIR/默认 runs 下的 run 目录；`wt/` 交给 am prune，数据库行不动。 */
function cmdClean(assumeYes) {
  const saved = readRun();
  // AM_SINGLE_INSTANCE=0 时没有锁，还得看 run.json 记的进程树。
  if (!checkInstanceLock(RUNS_DIR).ok || (saved && stackAlive(saved))) {
    console.error("✗ 服务还在运行，先 am stop");
    return 1;
  }
  if (!existsSync(RUNS_DIR)) {
    console.log("没有 runs 目录");
    return 0;
  }
  const names = readdirSync(RUNS_DIR, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && entry.name !== "wt")
    .map((entry) => entry.name);
  if (names.length === 0) {
    console.log("没有可清理的 run 目录");
    return 0;
  }
  if (!assumeYes) {
    console.log(`将删除 ${names.length} 条 run 数据（保留 wt/ 里的 worktree）：`);
    for (const name of names.slice(0, 20)) console.log(`  ${name}`);
    if (names.length > 20) console.log(`  … 另有 ${names.length - 20} 条`);
    console.error("确认后加 --yes：am clean --yes");
    return 1;
  }
  for (const name of names) rmSync(path.join(RUNS_DIR, name), { recursive: true, force: true });
  console.log(`✓ 已清理 ${names.length} 条 run 数据（数据库行未动）`);
  return 0;
}

/* ---------- 模式选择 ---------- */

/** 关掉浏览器页面后是否自动停服。默认开；`--keep-alive` 或 AM_AUTO_STOP=0 关闭。 */
function autoStopEnabled() {
  return !flags.has("--keep-alive") && process.env.AM_AUTO_STOP !== "0";
}

/** 默认 --auto：有 vite 就 dev（改代码即时生效），只有 dist 就 prod，都没有则失败。 */
function resolveMode(flags) {
  if (flags.has("--dev")) return { mode: "dev" };
  if (flags.has("--prod")) return { mode: "prod" };
  if (existsSync(VITE_BIN)) return { mode: "dev" };
  if (existsSync(DIST_INDEX)) return { mode: "prod" };
  return { mode: null };
}

function usage() {
  console.log(`AM-Workflow 启动器

  双击 AM-Workflow.bat          等同于 am start（自动选模式、直接打开唯一地址）
  am start                   自动选模式（有前端依赖走 dev，否则用构建产物）
  am start --dev              开发模式：前端 HMR + 后端改 .py 自动重起
  am start --prod             生产模式：构建产物，单端口同源托管
  am start --no-browser       不自动开浏览器
  am start --rebuild          prod 下强制重新构建前端
  am start --keep-alive       关掉浏览器页面后也不自动停（默认会停）
  am stop                     全部停掉（含网关与残留 supervisor）
  am restart                  重启
  am status [--json]          看状态与实际端口（--json 给脚本读）
  am url                      只打印界面地址
  am open                     打开界面
  am logs gateway|api|web|supervisor   跟踪日志
  am prune [--dry-run] [--force]       清终态、干净且超过 TTL 的 worktree
  am clean [--yes]            清 AM_RUNS_DIR/默认 runs 下的 run 目录（不动 wt/ 与数据库）`);
}

/* ---------- main ---------- */

const argv = process.argv.slice(2);
const cmd = argv[0] || "start";
const flags = new Set(argv.slice(1));
const open = !flags.has("--no-browser");
const rebuild = flags.has("--rebuild");

process.on("exit", () => {
  // 中途异常退出也要放锁，否则下一次 start 要等 5 分钟才判陈旧
  releaseLock();
});

(async () => {
  try {
    switch (cmd) {
      case "start": {
        const picked = resolveMode(flags);
        if (!picked.mode) {
          console.error("✗ 既没有前端依赖也没有构建产物，起不来");
          console.error("  任选其一：npm --prefix frontend install（dev）");
          console.error("  　　　　　npm --prefix frontend run build && am start --prod");
          process.exitCode = 1;
          break;
        }
        process.exitCode = await cmdStart(picked.mode, open, rebuild);
        break;
      }
      case "stop":
        process.exitCode = await cmdStop();
        break;
      case "restart": {
        const picked = resolveMode(flags);
        await cmdStop(true);
        if (!picked.mode) {
          console.error("✗ 既没有前端依赖也没有构建产物，起不来");
          process.exitCode = 1;
          break;
        }
        process.exitCode = await cmdStart(picked.mode, open, rebuild);
        break;
      }
      case "status":
        process.exitCode = await cmdStatus(flags.has("--json"));
        break;
      case "url":
        process.exitCode = await cmdUrl();
        break;
      case "open":
        process.exitCode = await cmdOpen();
        break;
      case "logs":
        process.exitCode = cmdLogs(argv[1]);
        break;
      case "prune":
        process.exitCode = cmdPrune(flags.has("--dry-run"), flags.has("--force"));
        break;
      case "clean":
        process.exitCode = cmdClean(flags.has("--yes"));
        break;
      default:
        usage();
        process.exitCode = 1;
    }
  } catch (e) {
    console.error(`✗ ${e?.message ?? e}`);
    process.exitCode = 1;
  }
})();
