// Reproducible Chrome/CDP capture for ticket #103.
// Usage (from the repository root, after `npm --prefix src/ui run build`):
//   node docs/evidence/ticket-103/capture-home.mjs
// Optional: set CHROME_PATH to a Chromium-based browser executable.
// The script starts the real local app-service, creates isolated temporary run
// directories under the git-ignored `.se/ctx/103/` area, renders the built UI,
// and writes the three PNG files into this directory. No product source is
// modified and no production run directory is touched.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import * as fsp from "node:fs/promises";
import { createServer } from "node:net";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../../..");
const { createAppService } = await import(pathToFileURL(join(root, "src/ui/server/app-service.ts")).href);
const scratch = join(root, ".se/ctx/103/capture");
const chromePath = process.env.CHROME_PATH ?? [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
].find((candidate) => existsSync(candidate));
if (chromePath === undefined) throw new Error("Set CHROME_PATH to a Chromium-based browser executable.");

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const iso = (value) => new Date(value).toISOString();

async function makeRuns(base) {
  await fsp.rm(base, { recursive: true, force: true });
  await fsp.mkdir(base, { recursive: true });
  return base;
}

const RICH_RUNS = [
  { id: "20261223T0918-weekly-notes", idea: "把本周评审纪要整理成行动清单", status: "needs_human", updatedAt: iso("2026-12-23T04:12:00+08:00"), pending: true },
  { id: "20261223T0835-atlas-editor", idea: "给个人知识库加上标签筛选", status: "running", updatedAt: iso("2026-12-23T03:48:00+08:00"), pending: false },
  { id: "20261223T0710-field-guide", idea: "整理一份离线可用的值班手册", status: "completed", updatedAt: iso("2026-12-23T02:25:00+08:00"), pending: false },
  { id: "20261222T1640-reading-list", idea: "设计一个家庭阅读打卡小工具", status: "paused", updatedAt: iso("2026-12-22T18:40:00+08:00"), pending: false },
];

async function seed(runsDir, specs) {
  for (const spec of specs) {
    const dir = join(runsDir, spec.id);
    await fsp.mkdir(dir, { recursive: true });
    const manifest = { run_id: spec.id, idea: spec.idea, created_at: spec.updatedAt, project_path: `runs/${spec.id}/project` };
    const state = {
      run_id: spec.id,
      status: spec.status,
      updated_at: spec.updatedAt,
      tasks: spec.pending ? [{ id: "review-release-checklist", title: "确认发布前检查清单", status: "NEEDS_HUMAN" }] : [],
      tickets: [],
    };
    await fsp.writeFile(join(dir, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
    await fsp.writeFile(join(dir, "state.json"), `${JSON.stringify(state, null, 2)}\n`, "utf8");
  }
}

const supervisorFixture = Object.freeze({
  capabilities: { startNewRun: true, resumeExistingRun: false, submitControlledCommand: false, terminateProcessTree: true },
  evidence: { adapter: "screenshot-fixture", probedAt: iso("2026-12-23T04:15:00+08:00"), detail: "仅用于首页视觉截图；真实能力开关由独立验收覆盖" },
  snapshot: () => ({ capabilities: supervisorFixture.capabilities, evidence: supervisorFixture.evidence, records: [], notices: [] }),
  startNewRun: async () => { throw new Error("read-only screenshot fixture"); },
  stop: async () => { throw new Error("read-only screenshot fixture"); },
  pause: async () => { throw new Error("read-only screenshot fixture"); },
  resumeExistingRun: async () => { throw new Error("read-only screenshot fixture"); },
  shutdown: async () => {},
});

async function freePort() {
  const probe = createServer();
  await new Promise((done) => probe.listen(0, "127.0.0.1", done));
  const { port } = probe.address();
  await new Promise((done) => probe.close(done));
  return port;
}

async function waitForEnvironment(origin, cookie) {
  const started = Date.now();
  while (Date.now() - started < 90000) {
    const payload = await (await fetch(`${origin}/api/environment`, { headers: { Cookie: cookie } })).json();
    const snapshot = payload?.data ?? payload;
    if (snapshot && snapshot.state === "checked") return snapshot;
    await sleep(500);
  }
  throw new Error("environment check did not settle within 90s");
}

async function connectChrome(port) {
  for (let attempt = 0; attempt < 80; attempt += 1) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((item) => item.type === "page");
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl;
    } catch { /* browser still starting */ }
    await sleep(250);
  }
  throw new Error("Chrome DevTools endpoint did not become ready");
}

function cdpClient(url) {
  const socket = new WebSocket(url);
  const pending = new Map();
  let nextId = 0;
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(String(event.data));
    if (message.id === undefined) return;
    const entry = pending.get(message.id);
    if (entry === undefined) return;
    pending.delete(message.id);
    if (message.error) entry.reject(new Error(message.error.message));
    else entry.resolve(message.result);
  });
  const opened = new Promise((resolveOpen, rejectOpen) => {
    socket.addEventListener("open", resolveOpen, { once: true });
    socket.addEventListener("error", () => rejectOpen(new Error("CDP socket error")), { once: true });
  });
  return {
    async send(method, params = {}) {
      await opened;
      const id = ++nextId;
      const result = new Promise((resolveResult, rejectResult) => pending.set(id, { resolve: resolveResult, reject: rejectResult }));
      socket.send(JSON.stringify({ id, method, params }));
      return result;
    },
    close() { socket.close(); },
  };
}

async function capture({ name, theme, runs }) {
  const caseDir = join(scratch, name);
  await fsp.rm(caseDir, { recursive: true, force: true });
  const runsDir = await makeRuns(join(caseDir, "runs"));
  const userDataDir = join(caseDir, "user-data");
  await fsp.mkdir(userDataDir, { recursive: true });
  await fsp.writeFile(join(userDataDir, "settings.json"), `${JSON.stringify({ schemaVersion: 1, theme, uiScale: "100", reduceMotion: "system" }, null, 2)}\n`, "utf8");
  await seed(runsDir, runs);
  const service = createAppService({
    appInfo: { name: "Software Engine", version: "0.1.0", platform: process.platform },
    runsDir,
    assetsDir: join(root, "src/ui/dist"),
    userDataDir,
    projectRoot: root,
    runtimeInfo: { node: process.version },
    supervisor: supervisorFixture,
  });
  const address = await service.start();
  let browser;
  let cdp;
  try {
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    const cookie = boot.headers.getSetCookie()[0].split(";")[0];
    const [cookieName, cookieValue] = cookie.split("=");
    const check = await fetch(`${address.origin}/api/environment/check`, {
      method: "POST",
      headers: { Cookie: cookie, Origin: address.origin, "Content-Type": "application/json" },
      body: "{}",
    });
    if (!check.ok) throw new Error(`environment check returned ${check.status}`);
    const snapshot = await waitForEnvironment(address.origin, cookie);
    console.log(`[${name}] environment state=${snapshot.state} readiness=${snapshot.readiness} checks=${snapshot.checks.map((item) => `${item.id}:${item.status}`).join(",")}`);
    const listed = await (await fetch(`${address.origin}/api/runs`, { headers: { Cookie: cookie } })).json();
    console.log(`[${name}] real /api/runs -> ${listed.data.runs.map((run) => `${run.runId}:${run.status}`).join(", ") || "(empty)"}`);

    const port = await freePort();
    const profile = join(caseDir, "chrome-profile");
    browser = spawn(chromePath, [
      "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
      "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--mute-audio",
      `--remote-debugging-port=${port}`, "--remote-allow-origins=*", `--user-data-dir=${profile}`,
      "--window-size=1440,1900", "--force-device-scale-factor=1", "--lang=zh-CN", "about:blank",
    ], { stdio: "ignore" });
    cdp = cdpClient(await connectChrome(port));
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("Network.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1900, deviceScaleFactor: 1, mobile: false });
    const set = await cdp.send("Network.setCookie", { name: cookieName, value: cookieValue, url: address.origin, path: "/", httpOnly: true, sameSite: "Strict" });
    if (!set.success) throw new Error("could not install the real session cookie in Chrome");
    await cdp.send("Page.navigate", { url: `${address.origin}/` });
    let state = null;
    for (let attempt = 0; attempt < 120; attempt += 1) {
      await sleep(250);
      const evaluated = await cdp.send("Runtime.evaluate", {
        returnByValue: true,
        expression: `(() => {
          const home = document.querySelector('[data-testid="home-page"]');
          if (!home) return null;
          if (home.querySelector('.se-home__loading')) return null;
          const rows = home.querySelectorAll('[data-testid="home-run-row"]').length;
          const empty = home.querySelector('[data-testid="home-runs-empty"]') !== null;
          const env = home.querySelector('[data-testid="home-env-freshness"]')?.textContent ?? "";
          const refreshed = home.querySelector('[data-testid="home-last-refreshed"]')?.textContent ?? "";
          if (rows === 0 && !empty) return null;
          if (home.querySelector('[data-testid="home-env-error"]')) return null;
          return { rows, empty, env, refreshed, text: home.innerText };
        })()`,
      });
      const value = evaluated.result?.value;
      if (value) { state = value; break; }
    }
    if (state === null) throw new Error(`home page did not reach a settled state for ${name}`);
    await sleep(600);
    // The workbench scrolls inside its main pane, so the document height stays at the
    // viewport height. Measure the home page itself plus its top offset to capture the
    // complete set of sections rather than a viewport-sized crop.
    const extent = await cdp.send("Runtime.evaluate", {
      returnByValue: true,
      expression: `(() => {
        const home = document.querySelector('[data-testid="home-page"]');
        const sections = Array.from(home.children).map((child) => Math.ceil(child.getBoundingClientRect().bottom + window.scrollY));
        return { bottom: Math.max(...sections), children: sections.length };
      })()`,
    });
    const measured = Number(extent.result?.value?.bottom ?? 0);
    const height = Math.max(900, Math.min(2400, measured + 36));
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1440, height, deviceScaleFactor: 1, mobile: false });
    await sleep(350);
    const shot = await cdp.send("Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: false,
      fromSurface: true,
    });
    const target = join(here, `103-home-${name}.png`);
    await fsp.writeFile(target, Buffer.from(shot.data, "base64"));
    console.log(`[${name}] screenshot -> ${target} (1440x${height}); rows=${state.rows}; env="${state.env}"; ${state.refreshed}`);
    console.log(`[${name}] visible text summary: ${state.text.replace(/\s+/g, " ").slice(0, 260)}`);
    await cdp.send("Browser.close").catch(() => {});
    cdp.close();
    cdp = undefined;
    await Promise.race([new Promise((done) => browser.once("exit", done)), sleep(3000)]);
    if (browser.exitCode === null) browser.kill();
    browser = undefined;
  } finally {
    try { cdp?.close(); } catch { /* already closed */ }
    if (browser && browser.exitCode === null) browser.kill();
    await service.close().catch(() => {});
  }
}

await capture({ name: "light", theme: "light", runs: RICH_RUNS });
await capture({ name: "dark", theme: "dark", runs: RICH_RUNS });
await capture({ name: "empty-light", theme: "light", runs: [] });
console.log("DONE ticket-103 screenshots");
