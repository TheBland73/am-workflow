#!/usr/bin/env node
/**
 * gateway.mjs —— 单端口网关。
 *
 * 一个对外端口（默认 8099）把整条链路收进来：
 *
 *   http://127.0.0.1:8099/
 *     ├─ /api/**  /docs  /redoc  /openapi.json   → 内部 uvicorn（API）
 *     └─ 其余全部（含 /@vite/client、/src/*.tsx） → 内部 Vite（dev）或 uvicorn（prod）
 *   ws://127.0.0.1:8099/  （Sec-WebSocket-Protocol: vite-hmr） → 内部 Vite 的 HMR
 *
 * 为什么需要它：dev 以前是「界面 5173 + API 8099」两个端口，用户要记两个地址，
 * 前端还要靠 Vite 的 proxy 转 /api；prod 又是「8099 一个端口同源托管」。
 * 两种模式对外行为不一样，书签、收藏、脚本都得跟着改。现在对外永远只有一个地址，
 * 内部端口（18099 / 15173）纯属实现细节，从浏览器里根本看不见。
 *
 * 第二个职责是「别让人看到白屏」：内部服务还没起来（冷启动、后端改完 .py 正在重起）时，
 * 页面类请求先返回一张引导页，就绪后自己 reload 进应用 —— 同一个标签页、同一个地址。
 * 判断就绪的方式是真的去请求内部 /api/health 与前端首页，而不是相信某个状态文件。
 *
 * 环境变量（由 tools/am.mjs 注入，不写死是为了端口顺延后还能对上）：
 *   AM_PUBLIC_PORT  对外端口
 *   AM_MODE         dev | prod
 *   AM_API_PORT     内部 API 端口
 *   AM_WEB_PORT     内部 Vite 端口（prod 不用）
 */
import http from "node:http";
import net from "node:net";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BOOT_PAGE = path.join(ROOT, "tools", "boot.html");

const num = (raw, fallback) => {
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : fallback;
};

const PUBLIC_PORT = num(process.env.AM_PUBLIC_PORT, 8099);
const MODE = process.env.AM_MODE === "prod" ? "prod" : "dev";
const API_PORT = num(process.env.AM_API_PORT, PUBLIC_PORT + 10000);
const WEB_PORT = MODE === "dev" ? num(process.env.AM_WEB_PORT, 15173) : 0;
const BOOTED_AT = Date.now();

/** 逐跳头不能转发（RFC 7230），转发了两头会各按自己的 framing 解析，容易挂。 */
const HOP_BY_HOP = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

/** dev 里这些前缀属于后端；其余都归前端。prod 全部归后端（它自己托管 dist）。 */
const API_PREFIX = /^\/(?:api|docs|redoc|openapi\.json)(?:[/?#]|$)/i;

function routeTo(pathname) {
  if (MODE === "prod") return { port: API_PORT, kind: "api" };
  return API_PREFIX.test(pathname)
    ? { port: API_PORT, kind: "api" }
    : { port: WEB_PORT, kind: "web" };
}

/* ---------- 就绪探测 ---------- */

const state = { api: false, web: false, at: 0 };
let inflight = null;

async function reachable(url, ms = 900) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(ms), redirect: "manual" });
    // 只要不是连接层失败就算「这个进程已经能接活了」；状态码交给下面各自判断
    return r;
  } catch {
    return null;
  }
}

async function probe() {
  const [api, web] = await Promise.all([
    reachable(`http://127.0.0.1:${API_PORT}/api/health`),
    MODE === "dev" ? reachable(`http://127.0.0.1:${WEB_PORT}/`) : Promise.resolve(null),
  ]);
  state.api = Boolean(api && api.status === 200);
  // prod 由 uvicorn 自己托管 dist，界面能不能渲染跟 API 是同一个进程
  state.web = MODE === "prod" ? state.api : Boolean(web && web.status === 200);
  state.at = Date.now();
  return state.api && state.web;
}

/** 500ms 内复用上一次结果：一次页面加载几十个请求，不必个个去探。 */
async function ready() {
  if (Date.now() - state.at < 500) return state.api && state.web;
  if (!inflight) {
    inflight = probe().finally(() => {
      inflight = null;
    });
  }
  return inflight;
}

function stateDoc() {
  const ok = state.api && state.web;
  return {
    ready: ok,
    mode: MODE,
    port: PUBLIC_PORT,
    url: `http://127.0.0.1:${PUBLIC_PORT}`,
    upstream: { api: API_PORT, web: WEB_PORT || null },
    steps: [
      { key: "gateway", label: "启动网关", ok: true, note: `:${PUBLIC_PORT}` },
      { key: "api", label: "后端 API", ok: state.api, note: `:${API_PORT}` },
      {
        key: "web",
        label: MODE === "dev" ? "前端 Vite" : "界面托管",
        ok: state.web,
        note: MODE === "dev" ? `:${WEB_PORT}` : "同源",
      },
    ],
    uptimeMs: Date.now() - BOOTED_AT,
    checkedAt: state.at ? new Date(state.at).toISOString() : null,
  };
}

/* ---------- 引导页 ---------- */

let bootCache = null;

function bootHtml() {
  if (bootCache) return bootCache;
  try {
    bootCache = fs.readFileSync(BOOT_PAGE, "utf8");
  } catch {
    bootCache = `<!doctype html><meta charset="utf-8"><title>AM-Workflow</title>
<body style="font:14px/1.7 system-ui;background:#111;color:#ddd;padding:48px">
<h1 style="font-size:18px">AM-Workflow 正在启动…</h1>
<p>就绪后本页会自动进入应用。日志在 logs\\last-error.txt。</p>
<script>setInterval(async()=>{try{const r=await fetch('/__gw/state',{cache:'no-store'});const d=await r.json();if(d.ready)location.reload()}catch{}},600)</script>`;
  }
  return bootCache;
}

function wantsHtml(req) {
  if (req.method !== "GET" && req.method !== "HEAD") return false;
  return String(req.headers.accept || "").includes("text/html");
}

/* ---------- 转发 ---------- */

function forwardedHeaders(raw, port) {
  const out = {};
  for (const [k, v] of Object.entries(raw)) {
    const key = k.toLowerCase();
    if (HOP_BY_HOP.has(key) || key === "host") continue;
    if (v !== undefined) out[k] = v;
  }
  // Host 改成内部端口：Vite 的 allowedHosts / uvicorn 的 Host 校验都按它判断
  out.host = `127.0.0.1:${port}`;
  return out;
}

function responseHeaders(raw) {
  const out = {};
  for (const [k, v] of Object.entries(raw || {})) {
    if (HOP_BY_HOP.has(k.toLowerCase())) continue;
    if (v !== undefined) out[k] = v;
  }
  out["x-am-gateway"] = MODE;
  return out;
}

function sendJson(res, code, body) {
  const text = JSON.stringify(body);
  res.writeHead(code, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(text),
    "cache-control": "no-store",
  });
  res.end(text);
}

function sendBoot(res, head = false) {
  const html = bootHtml();
  res.writeHead(200, {
    "content-type": "text/html; charset=utf-8",
    "content-length": Buffer.byteLength(html),
    // 引导页必须每次都是新的：就绪后 reload 才能拿到应用而不是缓存里的这一张
    "cache-control": "no-store, must-revalidate",
  });
  res.end(head ? undefined : html);
}

function proxy(req, res, target) {
  const headers = forwardedHeaders(req.headers, target.port);
  const up = http.request(
    {
      host: "127.0.0.1",
      port: target.port,
      method: req.method,
      path: req.url,
      headers,
      // 不复用连接：后端/Vite 每次重起都是新进程，池子里的旧 socket 只会给出 ECONNRESET
      agent: false,
    },
    (ur) => {
      res.writeHead(ur.statusCode || 502, responseHeaders(ur.headers));
      ur.pipe(res);
      ur.on("error", () => res.destroy());
    },
  );

  up.on("error", (err) => {
    if (res.headersSent) {
      res.destroy();
      return;
    }
    // 内部进程正在重起：接口给出可重试的 503，页面给出引导页
    if (wantsHtml(req) && !String(req.url || "").startsWith("/api/")) {
      sendBoot(res, req.method === "HEAD");
      return;
    }
    const code = err?.code === "ECONNREFUSED" || err?.code === "ECONNRESET" ? 503 : 502;
    sendJson(res, code, {
      detail:
        code === 503
          ? "服务正在启动或重载，稍后重试"
          : `网关转发失败：${err?.code || err?.message || "unknown"}`,
      mode: MODE,
      upstream: target.kind,
    });
  });

  // 流式响应（SSE）靠这一句把背压交给 pipe，别在网关里攒包
  req.pipe(up);

  res.on("close", () => {
    // 客户端关了（切页、断网）：上游必须一起断，否则 SSE 生成器会一直挂着
    if (!res.writableEnded) up.destroy();
  });
}

/* ---------- WebSocket / HMR 透传 ---------- */

function rewriteUpgradeHead(req, port) {
  const lines = [`${req.method} ${req.url} HTTP/1.1`];
  for (let i = 0; i < req.rawHeaders.length; i += 2) {
    const key = req.rawHeaders[i];
    const val = req.rawHeaders[i + 1];
    if (key.toLowerCase() === "host") continue;
    lines.push(`${key}: ${val}`);
  }
  lines.push(`Host: 127.0.0.1:${port}`);
  return `${lines.join("\r\n")}\r\n\r\n`;
}

function forwardUpgrade(req, socket, head) {
  const pathname = String(req.url || "/").split("?")[0];
  // HMR 永远在 Vite 那边；prod 没有 Vite，也就没有需要转发的 upgrade
  const target = MODE === "dev" ? WEB_PORT : routeTo(pathname).port;

  socket.setNoDelay(true);
  socket.setTimeout(0);

  const up = net.connect({ host: "127.0.0.1", port: target }, () => {
    up.write(rewriteUpgradeHead(req, target));
    if (head && head.length) up.write(head);
    up.pipe(socket);
    socket.pipe(up);
  });

  const kill = () => {
    up.destroy();
    socket.destroy();
  };
  up.on("error", kill);
  socket.on("error", kill);
  up.on("close", () => socket.destroy());
  socket.on("close", () => up.destroy());
}

/* ---------- 服务 ---------- */

const server = http.createServer(async (req, res) => {
  const pathname = String(req.url || "/").split("?")[0];

  // 引导页自己的轮询接口：不转发、不缓冲、永远最新
  if (pathname === "/__gw/state") {
    await ready();
    return sendJson(res, 200, stateDoc());
  }
  if (pathname === "/__gw/ping") {
    return sendJson(res, 200, { ok: true, mode: MODE });
  }

  const ok = await ready();
  if (!ok && wantsHtml(req)) return sendBoot(res, req.method === "HEAD");

  proxy(req, res, routeTo(pathname));
});

server.keepAliveTimeout = 65_000;
server.headersTimeout = 70_000;

server.on("upgrade", forwardUpgrade);

server.on("clientError", (err, socket) => {
  // 浏览器预连接后立刻断开是常态，别让它变成一次未捕获异常
  if (socket.writable && err?.code !== "ECONNRESET") {
    socket.end("HTTP/1.1 400 Bad Request\r\n\r\n");
  } else {
    socket.destroy();
  }
});

server.on("error", (err) => {
  if (err?.code === "EADDRINUSE") {
    console.error(`[gateway] 端口 ${PUBLIC_PORT} 已被占用，退出`);
  } else {
    console.error(`[gateway] ${err?.message || err}`);
  }
  process.exit(2);
});

server.listen(PUBLIC_PORT, "127.0.0.1", () => {
  console.log(
    `[gateway] ${MODE} · 对外 http://127.0.0.1:${PUBLIC_PORT} · api :${API_PORT}` +
      (MODE === "dev" ? ` · web :${WEB_PORT}` : " · 同源托管 dist"),
  );
});

for (const sig of ["SIGINT", "SIGTERM", "SIGBREAK"]) {
  process.on(sig, () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 1500).unref();
  });
}
