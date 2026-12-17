/**
 * G-70 本地页面服务：静态只读 + POST /control + PUT /layout。
 * 只绑定 127.0.0.1，不读 state.json，写盘前只读 manifest.sealed_at（D-074 / D-084 / D-086）。
 */
import { randomUUID } from "node:crypto";
import { createReadStream } from "node:fs";
import { createServer } from "node:http";
import * as fsp from "node:fs/promises";
import { basename, dirname, extname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { pipeline } from "node:stream";
import { fileURLToPath, pathToFileURL } from "node:url";

const HOST = "127.0.0.1";
const DEFAULT_PORT = 4173;
// 源码固定在 <repo>/src/ui/server/index.ts；默认 runs 根与进程 cwd 解耦，
// 因为 `npm --prefix src/ui run serve` 会把脚本 cwd 设为 src/ui（spec-infra §1.2）。
const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const DEFAULT_RUNS_DIR = join(REPO_ROOT, "runs");
const MAX_BODY = 1024 * 1024;
const DATA_FILES = new Set(["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"]);
const DATA_DIRS = ["artifacts", "logs", "quarantine", "control/rejected"];
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".jsonl": "application/x-ndjson; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".log": "text/plain; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
};

function send(res, status, body, headers = {}) {
  res.writeHead(status, { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", ...headers });
  res.end(body);
}

function sendJson(res, status, payload) {
  send(res, status, JSON.stringify(payload), { "Content-Type": "application/json; charset=utf-8" });
}

function fail(res, status, code, message) {
  sendJson(res, status, { ok: false, error: { code, message } });
}

function logReject(req, message) {
  console.error(`page server: ${req.method} ${req.url}: ${message}`);
}

function plainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasHiddenSegment(rel) {
  return rel.split("/").some((segment) => segment.startsWith("."));
}

/** F-observability §2.1：点文件（含 .env / .git）明确拒绝，读与列举都不得放行。 */
function isAllowedData(rel) {
  if (hasHiddenSegment(rel)) return false;
  return DATA_FILES.has(rel) || DATA_DIRS.some((dir) => rel === dir || rel.startsWith(`${dir}/`));
}

/** 把 /data/<rel> 转成 run 目录内的相对路径；不允许 . / .. / 反斜杠 / 空段。 */
function dataRelative(pathname) {
  if (pathname !== "/data" && !pathname.startsWith("/data/")) return undefined;
  let raw;
  try {
    raw = decodeURIComponent(pathname.slice("/data/".length));
  } catch {
    return null;
  }
  const rel = raw.replace(/\/+$/, "");
  if (!rel || rel.includes("\\") || rel.includes("\0")) return null;
  const segments = rel.split("/");
  if (segments.some((segment) => segment === "" || segment.startsWith("."))) return null;
  if (!isAllowedData(rel)) return null;
  return { rel, segments };
}

function dataRealRelative(runReal, real) {
  const rel = relative(runReal, real);
  if (!rel || rel.startsWith("..") || isAbsolute(rel)) return null;
  return rel.split(sep).join("/");
}

function stripBom(text) {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

async function readJsonFile(path) {
  return JSON.parse(stripBom(await fsp.readFile(path, "utf8")));
}

/**
 * 封存门只读 manifest（G-69 / spec-infra §1.2）。读不到 / JSON 损坏一律按
 * 不可写处理，绝不吞成“未封存”；UTF-8 BOM 视为合法编码先剥掉再解析。
 */
async function readSealState(runDir) {
  let raw;
  try {
    raw = await fsp.readFile(join(runDir, "manifest.json"), "utf8");
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return { kind: "missing" };
    throw error;
  }
  let manifest;
  try {
    manifest = JSON.parse(stripBom(raw));
  } catch {
    return { kind: "invalid" };
  }
  if (!plainObject(manifest)) return { kind: "invalid" };
  if (typeof manifest.sealed_at === "string" && manifest.sealed_at.trim() !== "") {
    return { kind: "sealed" };
  }
  return { kind: "open" };
}

/** 写端点前置门：run 缺失 404、manifest 损坏 500、已封存 409；返回 false 表示已响应。 */
async function guardWritableRun(req, res, runDir) {
  let seal;
  try {
    seal = await readSealState(runDir);
  } catch (error) {
    logReject(req, `manifest read failed: ${error.message}`);
    fail(res, 500, "MANIFEST_UNREADABLE", "could not read manifest.json");
    return false;
  }
  if (seal.kind === "missing") {
    fail(res, 404, "NOT_FOUND", "run directory or manifest.json not found");
    return false;
  }
  if (seal.kind === "invalid") {
    logReject(req, "manifest.json is not a valid JSON object");
    fail(res, 500, "MANIFEST_UNREADABLE", "manifest.json is not a valid JSON object");
    return false;
  }
  if (seal.kind === "sealed") {
    fail(res, 409, "RUN_SEALED", "run is sealed");
    return false;
  }
  return true;
}

function originAllowed(req, port) {
  const origin = req.headers.origin;
  return origin === undefined || origin === `http://${HOST}:${port}`;
}

function validateControl(body) {
  if (!plainObject(body)) return { code: "INVALID_BODY" };
  const type = body.type;
  if (!["pause", "resume", "rerun-ticket", "adjudicate", "resolve-human"].includes(type)) {
    return { code: "INVALID_TYPE" };
  }
  if (type === "pause") {
    const killRunning = body.kill_running === undefined ? false : body.kill_running;
    if (typeof killRunning !== "boolean") return { code: "INVALID_BODY" };
    return { command: { type, kill_running: killRunning } };
  }
  if (type === "resume") return { command: { type } };
  if (type === "resolve-human") {
    if (typeof body.task_id !== "string" || body.task_id.trim() === "") return { code: "INVALID_BODY" };
    if (typeof body.node_id !== "string" || body.node_id.trim() === "") return { code: "INVALID_BODY" };
    if (!["approve", "reject", "supplement"].includes(body.action)) return { code: "INVALID_BODY" };
    if (typeof body.reason !== "string" || body.reason.trim() === "") return { code: "INVALID_BODY" };
    if (typeof body.role !== "string" || body.role.trim() === "") return { code: "INVALID_BODY" };
    const command = {
      type,
      task_id: body.task_id,
      node_id: body.node_id,
      action: body.action,
      reason: body.reason,
      role: body.role,
    };
    if (body.action === "supplement") {
      if (typeof body.input !== "string" || body.input.trim() === "") return { code: "INVALID_BODY" };
      command.input = body.input;
    } else if (body.input !== undefined && typeof body.input !== "string") {
      return { code: "INVALID_BODY" };
    }
    if (body.actor !== undefined) {
      if (typeof body.actor !== "string" || body.actor.trim() === "") return { code: "INVALID_BODY" };
      command.actor = body.actor;
    }
    return { command };
  }
  if (typeof body.task_id !== "string" || body.task_id === "") return { code: "INVALID_BODY" };
  if (type === "rerun-ticket") return { command: { type, task_id: body.task_id } };
  if (!["accept", "reject", "retry"].includes(body.decision)) return { code: "INVALID_BODY" };
  if (typeof body.reason !== "string" || body.reason.trim() === "") return { code: "INVALID_BODY" };
  return { command: { type, task_id: body.task_id, decision: body.decision, reason: body.reason } };
}

function validPosition(value) {
  return plainObject(value) && Object.keys(value).every((key) => key === "x" || key === "y")
    && typeof value.x === "number" && Number.isFinite(value.x)
    && typeof value.y === "number" && Number.isFinite(value.y);
}

/** spec-ui §6：只允许 viewport + nodes；未知节点丢弃，未知顶层键 / 非法坐标拒绝。 */
function validateLayout(body, nodeIds) {
  if (!plainObject(body)) return null;
  const keys = Object.keys(body);
  if (keys.length !== 2 || !("viewport" in body) || !("nodes" in body)) return null;
  const viewport = body.viewport;
  if (!plainObject(viewport) || Object.keys(viewport).some((key) => !["x", "y", "zoom"].includes(key))) return null;
  const { x, y, zoom } = viewport;
  if (![x, y, zoom].every((value) => typeof value === "number" && Number.isFinite(value))) return null;
  if (zoom < 0.1 || zoom > 4 || !plainObject(body.nodes)) return null;
  const nodes = {};
  for (const [id, position] of Object.entries(body.nodes)) {
    if (!nodeIds.has(id)) continue;
    if (!validPosition(position)) return null;
    nodes[id] = { x: position.x, y: position.y };
  }
  return { viewport: { x, y, zoom }, nodes };
}

/** 同一目标路径的读-判-写串行化，避免同 key 并发请求都通过 pending 检查。 */
const writeLocks = new Map();

function withWriteLock(key, task) {
  const previous = writeLocks.get(key) ?? Promise.resolve();
  const run = previous.then(task, task);
  writeLocks.set(key, run);
  return run.finally(() => {
    if (writeLocks.get(key) === run) writeLocks.delete(key);
  });
}

async function writeAtomic(target, text) {
  // 每次写入独立临时名：并发写同一目标不会撞同一临时路径，rename 互相覆盖的是完整文件。
  const temp = join(dirname(target), `.${basename(target)}.${process.pid}.${randomUUID()}.tmp`);
  for (let attempt = 0; ; attempt += 1) {
    try {
      const handle = await fsp.open(temp, "w");
      try {
        await handle.writeFile(text, "utf8");
        await handle.sync();
      } finally {
        await handle.close();
      }
      await fsp.rename(temp, target);
      return;
    } catch (error) {
      await fsp.unlink(temp).catch(() => {});
      const transient = ["EPERM", "EACCES", "EBUSY"].includes(error.code);
      if (!transient || attempt >= 5) throw error;
      await new Promise((done) => setTimeout(done, 10 * 2 ** attempt));
    }
  }
}

async function readBody(req, res) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY) {
      fail(res, 400, "INVALID_BODY", "request body too large");
      req.destroy();
      return null;
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

/**
 * 发送文件流：open 失败时回错误响应而不是抛未处理 'error' 杀进程；
 * 客户端中断时由 pipeline 销毁源流，避免 fd 泄漏。调用方负责先 stat。
 */
function streamFile(res, filePath, headers) {
  const source = createReadStream(filePath);
  const onOpen = () => {
    source.off("error", onOpenError);
    if (res.destroyed) {
      source.destroy();
      return;
    }
    res.writeHead(200, headers);
    pipeline(source, res, (error) => {
      if (error && !res.destroyed) res.destroy();
    });
  };
  const onOpenError = (error) => {
    source.off("open", onOpen);
    if (res.destroyed) return;
    if (res.headersSent) {
      res.destroy();
      return;
    }
    if (error.code === "ENOENT" || error.code === "ENOTDIR") {
      fail(res, 404, "NOT_FOUND", "not found");
    } else {
      console.error(`page server: read ${filePath} failed: ${error.message}`);
      fail(res, 500, "WRITE_FAILED", "could not read file");
    }
  };
  source.once("open", onOpen);
  source.once("error", onOpenError);
  res.once("close", () => {
    if (!source.destroyed) source.destroy();
  });
}

/** stat 只把 ENOENT 视为「不存在」；EPERM/EACCES/EBUSY 等一律上抛，不得静默当成缺失。 */
async function statOrMissing(target) {
  try {
    return await fsp.stat(target);
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}

async function handleControl(req, res, runDir) {
  if (req.method !== "POST") {
    send(res, 405, "method not allowed", { Allow: "POST" });
    return;
  }
  if (!(await guardWritableRun(req, res, runDir))) return;
  if ((req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase() !== "application/json") {
    logReject(req, "invalid content-type");
    fail(res, 400, "INVALID_BODY", "Content-Type must be application/json");
    return;
  }
  const key = req.headers["idempotency-key"];
  if (typeof key !== "string" || !UUID_V4.test(key)) {
    logReject(req, "invalid idempotency key");
    fail(res, 400, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key must be a UUIDv4");
    return;
  }
  const raw = await readBody(req, res);
  if (raw === null) return;
  let body;
  try {
    body = JSON.parse(raw.toString("utf8"));
  } catch {
    logReject(req, "invalid json");
    fail(res, 400, "INVALID_BODY", "body must be valid JSON");
    return;
  }
  const result = validateControl(body);
  if (!result.command) {
    logReject(req, result.code);
    fail(res, 400, result.code, "command shape is invalid");
    return;
  }
  const controlDir = join(runDir, "control");
  const pending = join(controlDir, `${key.toLowerCase()}.json`);
  const done = join(controlDir, "done", `${key.toLowerCase()}.json`);
  await withWriteLock(pending, async () => {
    let processed;
    try {
      processed = await statOrMissing(done);
    } catch (error) {
      logReject(req, `stat failed: ${error.message}`);
      fail(res, 500, "WRITE_FAILED", "could not stat control state");
      return;
    }
    if (processed) {
      sendJson(res, 200, { ok: true, status: "already_processed" });
      return;
    }
    try {
      await fsp.mkdir(controlDir, { recursive: true });
      // 独占创建：同 key 并发时只有一个请求能建立 pending，其余在 EEXIST 处分流。
      const handle = await fsp.open(pending, "wx");
      try {
        await handle.writeFile(`${JSON.stringify(result.command)}\n`, "utf8");
        await handle.sync();
      } finally {
        await handle.close();
      }
    } catch (error) {
      if (error.code === "EEXIST") {
        let processedNow;
        try {
          processedNow = await statOrMissing(done);
        } catch (statError) {
          logReject(req, `stat failed: ${statError.message}`);
          fail(res, 500, "WRITE_FAILED", "could not stat control state");
          return;
        }
        if (processedNow) {
          sendJson(res, 200, { ok: true, status: "already_processed" });
        } else {
          fail(res, 409, "DUPLICATE_PENDING", "command with this key is still pending");
        }
        return;
      }
      await fsp.unlink(pending).catch(() => {});
      logReject(req, `write failed: ${error.message}`);
      fail(res, 500, "WRITE_FAILED", "could not write control command");
      return;
    }
    sendJson(res, 202, { ok: true, file: `${key.toLowerCase()}.json` });
  });
}

async function handleLayout(req, res, runDir) {
  if (req.method !== "PUT") {
    send(res, 405, "method not allowed", { Allow: "PUT" });
    return;
  }
  if (!(await guardWritableRun(req, res, runDir))) return;
  if ((req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase() !== "application/json") {
    logReject(req, "invalid content-type");
    fail(res, 400, "INVALID_BODY", "Content-Type must be application/json");
    return;
  }
  const raw = await readBody(req, res);
  if (raw === null) return;
  let body;
  try {
    body = JSON.parse(raw.toString("utf8"));
  } catch {
    logReject(req, "invalid json");
    fail(res, 400, "INVALID_BODY", "body must be valid JSON");
    return;
  }
  let nodeIds;
  try {
    const graph = await readJsonFile(join(runDir, "graph.json"));
    nodeIds = new Set((graph.workflow?.nodes ?? []).map((node) => node.id));
  } catch {
    fail(res, 500, "WRITE_FAILED", "graph.json unavailable");
    return;
  }
  const layout = validateLayout(body, nodeIds);
  if (!layout) {
    logReject(req, "invalid layout");
    fail(res, 400, "INVALID_BODY", "layout does not match spec-ui §6");
    return;
  }
  try {
    await writeAtomic(join(runDir, "layout.json"), `${JSON.stringify(layout, null, 2)}\n`);
  } catch (error) {
    logReject(req, `write failed: ${error.message}`);
    fail(res, 500, "WRITE_FAILED", "could not write layout.json");
    return;
  }
  res.writeHead(204, { "Cache-Control": "no-store" });
  res.end();
}

async function handleData(req, res, runDir, pathname) {
  const parsed = dataRelative(pathname);
  if (parsed === undefined) return false;
  if (req.method !== "GET") {
    send(res, 405, "method not allowed", { Allow: "GET" });
    return true;
  }
  if (parsed === null) {
    logReject(req, "path outside read whitelist");
    fail(res, 403, "FORBIDDEN", "path outside the read whitelist");
    return true;
  }
  let runReal;
  try {
    runReal = await fsp.realpath(runDir);
  } catch {
    fail(res, 404, "NOT_FOUND", "run directory not found");
    return true;
  }
  const target = resolve(runReal, ...parsed.segments);
  if (target !== runReal && !target.startsWith(`${runReal}${sep}`)) {
    fail(res, 403, "FORBIDDEN", "path escapes the run directory");
    return true;
  }
  let real;
  let stat;
  try {
    real = await fsp.realpath(target);
    stat = await fsp.stat(real);
  } catch {
    fail(res, 404, "NOT_FOUND", "not found");
    return true;
  }
  const realRel = dataRealRelative(runReal, real);
  if (realRel === null || (realRel !== "" && !isAllowedData(realRel))) {
    logReject(req, "resolved path outside read whitelist");
    fail(res, 403, "FORBIDDEN", "path outside the read whitelist");
    return true;
  }
  if (stat.isDirectory()) {
    const entries = await fsp.readdir(real, { withFileTypes: true });
    sendJson(res, 200, {
      entries: entries
        .filter((entry) => !entry.name.startsWith("."))
        .map((entry) => ({ name: entry.name, type: entry.isDirectory() ? "dir" : "file" }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    });
    return true;
  }
  if (!stat.isFile()) {
    fail(res, 404, "NOT_FOUND", "not found");
    return true;
  }
  streamFile(res, real, {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Type": MIME[extname(real).toLowerCase()] ?? "application/octet-stream",
  });
  return true;
}

function resolveStatic(assetsDir, pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return null;
  }
  if (decoded === "/") decoded = "/index.html";
  if (decoded.includes("\\") || decoded.includes("\0")) return null;
  const segments = decoded.split("/").filter(Boolean);
  if (segments.some((segment) => segment === "." || segment === "..")) return null;
  const target = resolve(assetsDir, ...segments);
  if (target !== assetsDir && !target.startsWith(`${assetsDir}${sep}`)) return null;
  return target;
}

async function handleStatic(req, res, assetsDir, pathname) {
  if (req.method !== "GET" && req.method !== "HEAD") {
    send(res, 405, "method not allowed", { Allow: "GET, HEAD" });
    return;
  }
  const target = resolveStatic(assetsDir, pathname);
  if (target === null) {
    fail(res, 403, "FORBIDDEN", "path outside the static root");
    return;
  }
  let stat;
  try {
    stat = await fsp.stat(target);
  } catch {
    send(res, 404, "not found", { "Content-Type": "text/plain; charset=utf-8" });
    return;
  }
  if (!stat.isFile()) {
    send(res, 404, "not found", { "Content-Type": "text/plain; charset=utf-8" });
    return;
  }
  const headers = {
    "Content-Type": MIME[extname(target).toLowerCase()] ?? "application/octet-stream",
    "X-Content-Type-Options": "nosniff",
  };
  if (req.method === "HEAD") {
    res.writeHead(200, headers);
    res.end();
    return;
  }
  streamFile(res, target, headers);
}

/**
 * 页面服务公开入口（spec-infra §2.1）。
 * @returns {{server: import("node:http").Server, start: () => Promise<any>, close: () => Promise<void>}}
 */
export function createPageServer(options) {
  const runId = options.runId;
  // 默认 / 相对 --runs-dir 都以仓库根为基准，而不是 npm 脚本的 cwd（src/ui）。
  const runsDir = options.runsDir === undefined
    ? DEFAULT_RUNS_DIR
    : resolve(REPO_ROOT, options.runsDir);
  const runDir = join(runsDir, runId);
  const assetsDir = resolve(options.assetsDir ?? resolve(dirname(fileURLToPath(import.meta.url)), "..", "dist"));
  const port = options.port ?? DEFAULT_PORT;

  const server = createServer((req, res) => {
    (async () => {
      const actualPort = server.address()?.port ?? port;
      if (!originAllowed(req, actualPort)) {
        logReject(req, `origin not allowed: ${req.headers.origin}`);
        fail(res, 403, "FORBIDDEN", "origin not allowed");
        return;
      }
      let pathname;
      try {
        pathname = new URL(req.url ?? "/", `http://${HOST}`).pathname;
      } catch {
        fail(res, 400, "INVALID_BODY", "invalid request target");
        return;
      }
      if (await handleData(req, res, runDir, pathname)) return;
      if (pathname === "/control") {
        await handleControl(req, res, runDir);
        return;
      }
      if (pathname === "/layout") {
        await handleLayout(req, res, runDir);
        return;
      }
      await handleStatic(req, res, assetsDir, pathname);
    })().catch((error) => {
      logReject(req, `unhandled: ${error.message}`);
      if (!res.headersSent) fail(res, 500, "WRITE_FAILED", "internal page server error");
      else res.destroy();
    });
  });

  return {
    server,
    runDir,
    start: () =>
      new Promise((done, reject) => {
        const onError = (error) => reject(error);
        server.once("error", onError);
        server.listen(port, HOST, () => {
          server.off("error", onError);
          server.on("error", (error) => console.error(`page server error: ${error.message}`));
          console.log(`page server listening on http://${HOST}:${server.address().port}`);
          done(server);
        });
      }),
    close: () => new Promise((done) => server.close(() => done())),
  };
}

function parseArgs(argv) {
  const options = { runId: null, runsDir: "runs", port: DEFAULT_PORT, assetsDir: undefined };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--run") options.runId = argv[++index];
    else if (arg === "--runs-dir") options.runsDir = argv[++index];
    else if (arg === "--port") options.port = Number(argv[++index]);
    else if (arg === "--assets-dir") options.assetsDir = argv[++index];
    else throw new Error(`unknown argument: ${arg}`);
  }
  if (!/^[A-Za-z0-9._-]+$/.test(options.runId ?? "") || options.runId === "." || options.runId === "..") {
    throw new Error("--run <run-id> is required and must be a single path segment");
  }
  if (!Number.isInteger(options.port) || options.port < 0 || options.port > 65535) {
    throw new Error("--port must be an integer in 0..65535");
  }
  return options;
}

const entry = process.argv[1] ? pathToFileURL(resolve(process.argv[1])).href : "";
if (entry === import.meta.url) {
  try {
    const app = createPageServer(parseArgs(process.argv.slice(2)));
    await app.start();
  } catch (error) {
    console.error(`page server: ${error.message}`);
    process.exit(1);
  }
}
