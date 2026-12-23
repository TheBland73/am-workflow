#!/usr/bin/env python3
"""Ticket #102 independent acceptance: real preview, real HTTP, real browser.

Run from the repository root:
    .venv/Scripts/python.exe tools/verify/ticket_102.py

The script only writes isolated fixtures/logs under .se/verify-author-102/ and the
same ignored directory.  It does not import product tests or implementation
helpers from Python; Node is used to boot the real app-service and the built UI
is driven through real HTTP and Playwright mouse/keyboard input.
Exit code 0 means every observable acceptance assertion is green.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "src" / "ui"
DESKTOP = ROOT / "src" / "desktop"
OUT = ROOT / ".se" / "verify-author-102"
NODE = shutil.which("node") or "node"
NPM = shutil.which("npm.cmd") or "npm.cmd"
GIT = shutil.which("git") or "git"

CHECKS: list[dict[str, Any]] = []
FAILURES: list[str] = []
LOGS: dict[str, Any] = {}


def check(condition: object, message: str, detail: object = None) -> bool:
    frame = sys._getframe(1)
    line = frame.f_lineno
    ok = bool(condition)
    entry = {"ok": ok, "line": line, "message": message}
    if detail is not None:
        entry["detail"] = detail
    CHECKS.append(entry)
    if ok:
        print(f"PASS L{line}: {message}")
    else:
        FAILURES.append(f"L{line}: {message}")
        print(f"FAIL L{line}: {message}" + (f" | {detail}" if detail is not None else ""))
    return ok


def require(condition: object, message: str, detail: object = None) -> None:
    if not check(condition, message, detail):
        raise AssertionError(f"L{CHECKS[-1]['line']}: {message}")


def sha_tree(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root)).replace("\\", "/")
        if path.is_dir():
            result[rel + "/"] = "dir"
        elif path.is_file():
            st = path.stat()
            result[rel] = (
                f"{st.st_size}:{st.st_mtime_ns}:{hashlib.sha256(path.read_bytes()).hexdigest()}"
            )
    return result


def put(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def kill_tree(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        else:
            proc.terminate()
    try:
        proc.wait(timeout=6)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_logged(
    args: list[str], stdout_log: Path, stderr_log: Path, cwd: Path, timeout: int
) -> tuple[int, str, str]:
    with stdout_log.open("wb") as out, stderr_log.open("wb") as err:
        proc = subprocess.run(
            args, cwd=str(cwd), stdout=out, stderr=err, timeout=timeout, check=False
        )
    return (
        proc.returncode,
        stdout_log.read_text(encoding="utf-8", errors="replace"),
        stderr_log.read_text(encoding="utf-8", errors="replace"),
    )


def http_raw(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15,
) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(url)
    conn = http.client.HTTPConnection(
        parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=timeout
    )
    path = parsed.path + (("?" + parsed.query) if parsed.query else "")
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        return {
            "status": resp.status,
            "headers": {k.lower(): v for k, v in resp.getheaders()},
            "body": raw.decode("utf-8", errors="replace"),
            "raw": raw,
        }
    finally:
        conn.close()


class Api:
    def __init__(self, startup: dict[str, Any]) -> None:
        self.origin = startup["origin"]
        self.control = startup.get("controlOrigin")
        self.cookie: str | None = None

    def login(self) -> dict[str, Any]:
        resp = http_raw("GET", self.bootstrap_url)
        location = resp["headers"].get("location", "")
        set_cookie = resp["headers"].get("set-cookie", "")
        self.cookie = set_cookie.split(";", 1)[0] if set_cookie else None
        return {
            "status": resp["status"],
            "location": location,
            "hasCookie": bool(self.cookie),
            "cookieHeader": set_cookie,
        }

    def request(
        self,
        method: str,
        path: str,
        payload: object = None,
        headers: dict[str, str] | None = None,
        timeout: float = 15,
    ) -> dict[str, Any]:
        hdrs = {"Accept": "application/json"}
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
            hdrs["Origin"] = self.origin
        if headers:
            hdrs.update(headers)
        resp = http_raw(method, self.origin + path, body=body, headers=hdrs, timeout=timeout)
        try:
            resp["json"] = json.loads(resp["body"])
        except Exception:
            resp["json"] = None
        return resp

    def get(self, path: str) -> dict[str, Any]:
        return self.request("GET", path)

    def post(
        self, path: str, payload: object, headers: dict[str, str] | None = None, timeout: float = 15
    ) -> dict[str, Any]:
        return self.request(
            "POST", path, payload if payload is not None else {}, headers=headers, timeout=timeout
        )

    def control_get(self, path: str) -> dict[str, Any]:
        assert self.control
        resp = http_raw("GET", self.control + path)
        return json.loads(resp["body"])

    def control_post(self, path: str, payload: object | None = None) -> dict[str, Any]:
        assert self.control
        data = json.dumps(payload or {}).encode("utf-8")
        resp = http_raw(
            "POST", self.control + path, body=data, headers={"Content-Type": "application/json"}
        )
        return json.loads(resp["body"])


HARNESS_SERVER = r"""
import http from "node:http";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const root = cfg.root;
const imp = (rel) => import(pathToFileURL(path.join(root, rel)).href);
const { createAppService } = await imp("src/ui/server/app-service.ts");
const { createPreflightService } = await imp("src/ui/server/preflight-service.ts");
const { RunSupervisor } = await imp("src/ui/server/run-supervisor.ts");
const { createNodeSeRuntimeAdapter } = await imp("src/ui/server/runtime-adapter.ts");
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
await fsp.mkdir(cfg.userDataDir, { recursive: true });
if (cfg.fixtureRunsDir) await fsp.mkdir(cfg.fixtureRunsDir, { recursive: true });
const stats = { launches: [], resumes: [], releases: [] };
let gateNext = false;
let resumeEnabled = cfg.resumeEnabled !== false;
let pending = [];
let seq = 0;

function makeHandle(pid, launch) {
  let alive = true;
  let cb = null;
  return {
    pid,
    identity: { adapter: "ticket102-harness", pid, token: launch.token },
    onExit(listener) { cb = listener; return () => { cb = null; }; },
    async politeStop() { alive = false; if (cb) cb({ code: 0, signal: null }); return true; },
    async treeAlive() { return alive; },
    close() { alive = false; },
  };
}

async function createRunDir(input, runId) {
  const dir = path.join(input.runsDir, runId);
  await fsp.mkdir(dir, { recursive: true });
  await fsp.writeFile(path.join(dir, "manifest.json"), JSON.stringify({ run_id: runId, created_at: new Date().toISOString(), idea: input.idea }));
  await fsp.writeFile(path.join(dir, "state.json"), JSON.stringify({ status: "running", updated_at: new Date().toISOString() }));
}

const adapter = {
  name: "ticket102-harness-adapter",
  get capabilities() { return { startNewRun: true, resumeExistingRun: resumeEnabled, submitControlledCommand: false, terminateProcessTree: true }; },
  evidence: { adapter: "ticket102-harness", deterministicFixture: true },
  async launchNewRun(input) {
    seq += 1;
    const runId = `${cfg.runIdPrefix || "run-102-ui"}-${String(seq).padStart(4, "0")}`;
    const entry = { input, runId, token: `tok-${seq}`, gate: gateNext };
    gateNext = false;
    stats.launches.push({ projectPath: input.projectPath, idea: input.idea, runId, gated: entry.gate, at: new Date().toISOString() });
    if (cfg.launchDelayMs) await sleep(cfg.launchDelayMs);
    const pid = 42000 + seq;
    const handle = makeHandle(pid, entry);
    entry.handle = handle;
    entry.cb = null;
    if (entry.gate) pending.push(entry); else await createRunDir(input, runId);
    return handle;
  },
  async inspectIdentity() { return { state: "alive" }; },
  async terminateTree() { return { terminated: true }; },
  async resumeExistingRun(runId) {
    stats.resumes.push({ runId, at: new Date().toISOString() });
    if (cfg.resumeMode === "throw") throw new Error("fixture resume failure");
    if (!resumeEnabled) throw new Error("resume capability is off");
    return { detail: `ticket-102 fixture resumed ${runId}` };
  },
  async close() {},
};

let supervisor;
if (cfg.supervisorKind === "real") {
  const pythonPath = [path.join(root, "src"), process.env.PYTHONPATH || ""].filter(Boolean).join(path.delimiter);
  const adapterReal = await createNodeSeRuntimeAdapter({ pythonExecutable: cfg.venvPython, cwd: root, env: { ...process.env, PYTHONPATH: pythonPath } });
  supervisor = new RunSupervisor({ adapter: adapterReal, userDataDir: cfg.userDataDir, runsResolver: (project) => path.join(project, "runs"), ownershipTimeoutMs: 800, pollIntervalMs: 25 });
} else {
  supervisor = new RunSupervisor({ adapter, userDataDir: cfg.userDataDir, runsResolver: (project) => path.join(project, "runs"), ownershipTimeoutMs: cfg.ownershipTimeoutMs || 700, pollIntervalMs: 25 });
}
await supervisor.initialize();

let preflightService;
if (cfg.preflightKind === "custom") {
  preflightService = createPreflightService({ projectRoot: root, env: cfg.preflightEnv, pythonExecutable: cfg.preflightPython, timeoutMs: cfg.timeoutMs || 400, getSupervisor: () => supervisor });
}
const options = {
  appInfo: { name: cfg.appName || "SE", version: "0.0.0", platform: process.platform },
  runsDir: cfg.serviceRunsDir,
  assetsDir: path.join(root, "src/ui/dist"),
  supervisor,
  secureCookies: false,
  userDataDir: cfg.userDataDir,
  projectRoot: root,
};
if (preflightService) options.preflightService = preflightService;
const service = createAppService(options);

const control = http.createServer(async (req, res) => {
  const send = (code, value) => { res.writeHead(code, { "Content-Type": "application/json" }); res.end(JSON.stringify(value)); };
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    if (url.pathname === "/stats") return send(200, stats);
    if (url.pathname === "/gate") { gateNext = url.searchParams.get("value") !== "0"; return send(200, { gateNext }); }
    if (url.pathname === "/resume") { resumeEnabled = url.searchParams.get("value") === "1"; return send(200, { resumeEnabled }); }
    if (url.pathname === "/release") {
      const done = [];
      for (const entry of pending) { await createRunDir(entry.input, entry.runId); done.push(entry.runId); stats.releases.push({ runId: entry.runId, at: new Date().toISOString() }); }
      pending = [];
      return send(200, { released: done });
    }
    return send(404, { error: "unknown control" });
  } catch (error) { return send(500, { error: String(error && error.stack || error) }); }
});
await new Promise((resolve) => control.listen(0, "127.0.0.1", resolve));
const controlAddress = control.address();
const address = await service.start();
const startup = { origin: address.origin, bootstrapUrl: address.bootstrapUrl, port: address.port, controlOrigin: `http://127.0.0.1:${controlAddress.port}`, capabilities: supervisor.capabilities, pid: process.pid };
const tmp = cfg.startupFile + ".tmp";
fs.writeFileSync(tmp, JSON.stringify(startup, null, 2));
fs.renameSync(tmp, cfg.startupFile);

let closing = false;
async function shutdown() {
  if (closing) return;
  closing = true;
  try { control.close(); } catch {}
  try { await service.close(); } catch {}
  try { await supervisor.shutdown({ terminate: false }); } catch {}
  process.exit(0);
}
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
process.stdin.resume();
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { if (chunk.includes("shutdown")) void shutdown(); });
"""


BROWSER_DRIVER = r"""
const path = require("node:path");
const fs = require("node:fs");
const readline = require("node:readline");
const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const { chromium } = require(path.join(cfg.root, "src/desktop/node_modules/playwright-core"));

(async () => {
  const browser = await chromium.launch({ executablePath: cfg.chrome, headless: true, args: ["--no-sandbox", "--disable-dev-shm-usage"] });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: "zh-CN" });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  const pageErrors = [];
  const consoleErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error && error.stack || error)));
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  let dialogPolicy = "dismiss";
  let lastDialog = null;
  page.on("dialog", async (dialog) => {
    lastDialog = { type: dialog.type(), message: dialog.message(), policy: dialogPolicy, handled: false };
    try { if (dialogPolicy === "accept") await dialog.accept(); else await dialog.dismiss(); lastDialog.handled = true; }
    catch (error) { lastDialog.error = String(error); }
  });
  const roleLocator = (c) => {
    const opts = {};
    if (c.name !== undefined) opts.name = c.regex ? new RegExp(c.name) : c.name;
    opts.exact = c.exact === undefined ? !c.regex : c.exact;
    return page.getByRole(c.role, opts);
  };
  const textLocator = (c) => {
    const scope = c.scope ? page.locator(c.scope) : page;
    return scope.getByText(c.text, { exact: c.exact === undefined ? true : c.exact });
  };
  async function run(c) {
    switch (c.cmd) {
      case "goto": {
        const r = await page.goto(c.url, { waitUntil: "domcontentloaded", timeout: c.timeout || 15000 });
        if (c.waitFor) await textLocator({ text: c.waitFor, exact: c.waitForExact !== false }).first().waitFor({ state: "visible", timeout: c.waitTimeout || 15000 });
        return { status: r ? r.status() : 0, url: page.url() };
      }
      case "reload": {
        const r = await page.reload({ waitUntil: "domcontentloaded" });
        if (c.waitFor) await textLocator({ text: c.waitFor, exact: c.waitForExact !== false }).first().waitFor({ state: "visible" });
        return { status: r ? r.status() : 0, url: page.url() };
      }
      case "click_role": {
        await roleLocator(c).nth(c.nth || 0).click({ timeout: c.timeout || 12000, clickCount: c.clickCount || 1, force: !!c.force });
        if (c.settle !== 0) await page.waitForTimeout(c.settle || 120);
        return { url: page.url() };
      }
      case "click_text": {
        await textLocator(c).nth(c.nth || 0).click({ timeout: c.timeout || 12000 });
        if (c.settle !== 0) await page.waitForTimeout(c.settle || 100);
        return { url: page.url() };
      }
      case "type_label": {
        const loc = page.getByLabel(c.label, { exact: true });
        await loc.click({ timeout: c.timeout || 12000 });
        if (c.clear !== false) { await page.keyboard.press("Control+A"); await page.keyboard.press("Backspace"); }
        if (c.mode === "type") await page.keyboard.type(c.text, { delay: c.delay || 0 });
        else await page.keyboard.insertText(c.text);
        return { value: await loc.inputValue() };
      }
      case "input_value": return { value: await page.getByLabel(c.label, { exact: true }).inputValue() };
      case "wait_text": {
        await textLocator(c).first().waitFor({ state: c.state || "visible", timeout: c.timeout || 15000 });
        return { count: await textLocator(c).count() };
      }
      case "wait_text_gone": {
        await textLocator(c).first().waitFor({ state: "hidden", timeout: c.timeout || 15000 });
        return { count: await textLocator(c).count() };
      }
      case "count_text": return { count: await textLocator(c).count() };
      case "count_role": return { count: await roleLocator(c).count() };
      case "is_disabled_role": return { disabled: await roleLocator(c).first().isDisabled() };
      case "wait_role": {
        await roleLocator(c).first().waitFor({ state: c.state || "visible", timeout: c.timeout || 15000 });
        return { count: await roleLocator(c).count() };
      }
      case "wait_url": {
        await page.waitForURL((u) => u.toString().includes(c.part), { timeout: c.timeout || 15000 });
        return { url: page.url() };
      }
      case "url": return { url: page.url() };
      case "press_key": {
        if (c.modifiers && c.modifiers.length) await page.keyboard.press((c.modifiers.join("+")) + "+" + c.key);
        else await page.keyboard.press(c.key);
        await page.waitForTimeout(c.settle || 80);
        return { url: page.url() };
      }
      case "set_dialog": dialogPolicy = c.accept ? "accept" : "dismiss"; if (c.clear) lastDialog = null; return { policy: dialogPolicy };
      case "set_cookie": {
        const eq = c.cookie.indexOf("=");
        await context.addCookies([{ name: c.cookie.slice(0, eq), value: c.cookie.slice(eq + 1), url: c.url }]);
        return { cookies: (await context.cookies(c.url)).length };
      }
      case "get_dialog": return { dialog: lastDialog };
      case "text": return { text: await page.locator("body").innerText() };
      case "screenshot": await page.screenshot({ path: c.path, fullPage: true }); return { path: c.path };
      case "logs": return { pageErrors: [...pageErrors], consoleErrors: [...consoleErrors] };
      case "quit": await browser.close(); return { bye: true };
      default: throw new Error("unknown browser command: " + c.cmd);
    }
  }
  process.stdout.write(JSON.stringify({ ready: true }) + "\n");
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of rl) {
    if (!line.trim()) continue;
    const req = JSON.parse(line);
    try { const result = await run(req); process.stdout.write(JSON.stringify({ id: req.id, ok: true, result }) + "\n"); }
    catch (error) { process.stdout.write(JSON.stringify({ id: req.id, ok: false, error: String(error && error.stack || error) }) + "\n"); }
    if (req.cmd === "quit") process.exit(0);
  }
  await browser.close().catch(() => {});
})().catch((error) => { process.stdout.write(JSON.stringify({ ready: false, error: String(error && error.stack || error) }) + "\n"); process.exit(1); });
"""


class NodeServer:
    def __init__(self, name: str, config: dict[str, Any], timeout: float = 30) -> None:
        self.name = name
        self.dir = OUT / name
        if self.dir.exists():
            shutil.rmtree(self.dir)
        self.dir.mkdir(parents=True)
        self.config_path = self.dir / "config.json"
        self.startup_path = self.dir / "startup.json"
        config = dict(config)
        config.update(
            {
                "root": str(ROOT),
                "startupFile": str(self.startup_path),
                "userDataDir": str(self.dir / "userdata"),
                "serviceRunsDir": str(self.dir / "service-runs"),
            }
        )
        put(self.config_path, json.dumps(config, ensure_ascii=False, indent=2))
        self.out = (self.dir / "server.out.log").open("wb")
        self.err = (self.dir / "server.err.log").open("wb")
        harness = OUT / "harness_server.mjs"
        put(harness, HARNESS_SERVER)
        self.proc = subprocess.Popen(
            [NODE, "--no-warnings", str(harness), str(self.config_path)],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=self.out,
            stderr=self.err,
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.startup_path.exists():
                try:
                    self.startup = json.loads(self.startup_path.read_text(encoding="utf-8"))
                    self.api = Api(self.startup)
                    self.api.bootstrap_url = self.startup["bootstrapUrl"]
                    return
                except Exception:
                    pass
            if self.proc.poll() is not None:
                break
            time.sleep(0.08)
        raise RuntimeError(
            f"server {name} did not start: rc={self.proc.poll()} stderr={self.read_err()}"
        )

    def read_err(self) -> str:
        try:
            return (self.dir / "server.err.log").read_text(encoding="utf-8", errors="replace")[
                -3000:
            ]
        except Exception:
            return ""

    def close(self) -> None:
        if self.proc.poll() is None and self.proc.stdin is not None:
            try:
                self.proc.stdin.write(b"shutdown\n")
                self.proc.stdin.flush()
                self.proc.wait(timeout=4)
            except Exception:
                pass
        kill_tree(self.proc)
        try:
            self.out.close()
            self.err.close()
        except Exception:
            pass


class Browser:
    def __init__(self) -> None:
        self.dir = OUT / "browser"
        self.dir.mkdir(parents=True, exist_ok=True)
        chrome = os.environ.get("TICKET_102_CHROME") or next(
            (
                p
                for p in [
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                ]
                if Path(p).exists()
            ),
            None,
        )
        if chrome is None:
            raise RuntimeError("No Chrome/Edge executable found; set TICKET_102_CHROME")
        driver = OUT / "browser_driver.cjs"
        put(driver, BROWSER_DRIVER)
        cfg_path = self.dir / "config.json"
        put(cfg_path, json.dumps({"root": str(ROOT), "chrome": chrome}))
        self.err = (self.dir / "browser.err.log").open("wb")
        self.proc = subprocess.Popen(
            [NODE, "--no-warnings", str(driver), str(cfg_path)],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.err,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        assert self.proc.stdout is not None
        first = self.proc.stdout.readline()
        try:
            ready = json.loads(first)
        except Exception as error:
            raise RuntimeError(
                f"browser did not start: {first!r} {self.dir.joinpath('browser.err.log').read_text(encoding='utf-8', errors='replace')[-2000:]}"
            ) from error
        if not ready.get("ready"):
            raise RuntimeError(f"browser launch failed: {ready}")
        self.next_id = 0

    def send(self, cmd: str, **kwargs: Any) -> Any:
        self.next_id += 1
        assert self.proc.stdin is not None and self.proc.stdout is not None
        req = {"id": self.next_id, "cmd": cmd, **kwargs}
        self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(
                f"browser driver exited: rc={self.proc.poll()} {self.dir.joinpath('browser.err.log').read_text(encoding='utf-8', errors='replace')[-1500:]}"
            )
        resp = json.loads(line)
        if resp.get("id") != self.next_id:
            raise RuntimeError(f"browser response id mismatch: {resp}")
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error")))
        return resp.get("result")

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.send("quit")
        except Exception:
            pass
        kill_tree(self.proc)
        try:
            self.err.close()
        except Exception:
            pass


def write_fixture(
    name: str, toml: str | None, runs: dict[str, dict[str, Any]] | None = None
) -> Path:
    project = OUT / "fixtures" / name
    if project.exists():
        shutil.rmtree(project)
    project.mkdir(parents=True)
    if toml is not None:
        put(project / "se.toml", toml)
    for run_id, data in (runs or {}).items():
        put(
            project / "runs" / run_id / "manifest.json",
            data.get("manifest", '{"run_id":"%s"}' % run_id),
        )
        if "state" in data:
            put(project / "runs" / run_id / "state.json", data["state"])
    return project


VALID_TOML = '[paths]\nruns_dir = "runs"\n'
PAUSED_RUNS = {
    "run-102-paused-0001": {"state": '{"status":"paused","updated_at":"2026-12-22T10:00:00Z"}'},
    "run-102-paused-0002": {
        "state": '{"status":"needs_human","updated_at":"2026-12-23T11:00:00Z"}'
    },
    "run-102-done-0001": {"state": '{"status":"completed","updated_at":"2026-12-23T12:00:00Z"}'},
    "run-102-sealed-0001": {
        "manifest": '{"sealed_at":"2026-12-23T01:00:00Z"}',
        "state": '{"status":"paused","updated_at":"2026-12-23T09:00:00Z"}',
    },
    "run-102-bad-0001": {"state": "{broken json"},
}


def check_data_shape(result: dict[str, Any], label: str) -> None:
    data = result.get("json") or {}
    require(isinstance(data, dict) and data.get("ok") is True, f"{label} 返回 ApiSuccess")
    if isinstance(data, dict) and data.get("ok") is True:
        LOGS[label] = data.get("data")


def preflight_ok(api: Api, path: Path) -> None:
    resp = api.post("/api/preflight", {"projectPath": str(path)})
    check(resp["status"] == 200, f"真实 HTTP 预检返回 200 ({path.name})", resp["status"])
    check_data_shape(resp, f"preflight:{path.name}")
    data = resp["json"]["data"]
    levels = {c["id"]: c["level"] for c in data["checks"]}
    check(
        levels
        == {
            "project": "pass",
            "runtime": "pass",
            "config": "pass",
            "output": "pass",
            "tools": "pass",
            "supervisor": "pass",
        },
        f"真实预检六项全通过 ({path.name})",
        levels,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--skip-build", action="store_true", help="reuse existing dist (default rebuilds)"
    )
    parser.add_argument(
        "--skip-tests", action="store_true", help="skip existing regression test suites"
    )
    parser.add_argument("--stay", action="store_true", help="reserved for local debugging")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    venv_python = ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_python.exists():
        print(f"FAIL: project venv missing at {venv_python}")
        return 2
    print(f"VERIFY #102 root={ROOT}")

    # 1. Production build + real Vite preview resources.
    if not args.skip_build:
        rc, out, err = run_logged(
            [NPM, "--prefix", str(UI), "run", "build"],
            OUT / "build.out.log",
            OUT / "build.err.log",
            ROOT,
            180,
        )
        LOGS["build"] = {"rc": rc, "tail": (out + err)[-1200:]}
        check(rc == 0, "npm --prefix src/ui run build 生产构建成功", f"rc={rc} {err[-400:]}")
        if rc != 0:
            (OUT / "summary.json").write_text(
                json.dumps(
                    {"checks": CHECKS, "failures": FAILURES, "logs": LOGS},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            return 1
    dist = UI / "dist"
    assets = dist / "assets"
    dist_js = list(assets.glob("*.js")) if assets.exists() else []
    check(
        (dist / "index.html").is_file() and len(dist_js) > 0,
        "生产 dist 含 index.html 与 JS 资源",
        [p.name for p in dist_js[:5]],
    )
    marker_hits = []
    for path in dist_js:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "准备一次新的运行" in text or "新建运行：打开启动向导" in text:
            marker_hits.append(path.name)
    check(bool(marker_hits), "生产构建包含启动向导视图/注册指令 chunk", marker_hits)

    preview: subprocess.Popen[Any] | None = None
    try:
        port = free_port()
        pout = (OUT / "preview.out.log").open("wb")
        perr = (OUT / "preview.err.log").open("wb")
        preview = subprocess.Popen(
            [
                NODE,
                str(UI / "node_modules" / "vite" / "bin" / "vite.js"),
                "preview",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--strictPort",
            ],
            cwd=str(UI),
            stdout=pout,
            stderr=perr,
        )
        deadline = time.time() + 20
        root_resp = None
        last_err = ""
        while time.time() < deadline:
            if preview.poll() is not None:
                last_err = f"preview exited rc={preview.poll()}"
                break
            try:
                root_resp = http_raw("GET", f"http://127.0.0.1:{port}/", timeout=3)
                if root_resp["status"] == 200:
                    break
            except Exception as error:
                last_err = str(error)
            time.sleep(0.2)
        require(
            root_resp is not None and root_resp["status"] == 200,
            "真实 vite preview 服务在独立端口启动并返回 200",
            last_err or (preview.poll() if preview else None),
        )
        html = root_resp["body"]
        check(
            "text/html" in root_resp["headers"].get("content-type", ""),
            "preview 首页 Content-Type 为 text/html",
            root_resp["headers"].get("content-type"),
        )
        check('<div id="root">' in html, "preview 首页包含 React 挂载点 #root")
        refs = sorted(set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)))
        js_refs = [r for r in refs if r.endswith(".js")]
        css_refs = [r for r in refs if r.endswith(".css")]
        check(len(js_refs) >= 1 and len(css_refs) >= 1, "preview 首页引用生产 JS 与 CSS 资源", refs)
        failed_assets = []
        asset_sizes: dict[str, int] = {}
        for ref in refs:
            res = http_raw("GET", f"http://127.0.0.1:{port}{ref}", timeout=5)
            asset_sizes[ref] = len(res["raw"])
            ctype = res["headers"].get("content-type", "")
            good_type = ("javascript" in ctype) if ref.endswith(".js") else ("css" in ctype)
            if res["status"] != 200 or len(res["raw"]) == 0 or not good_type:
                failed_assets.append(
                    {"ref": ref, "status": res["status"], "ctype": ctype, "size": len(res["raw"])}
                )
        check(
            not failed_assets,
            "preview 引用的每个 JS/CSS 资源均可真实获取且类型正确",
            failed_assets or asset_sizes,
        )
        LOGS["preview"] = {"port": port, "refs": refs, "assetSizes": asset_sizes}
        # Real app-service deep-link entry: /start must serve the built shell, not a JSON 404.
        # (This is asserted again after service boots below so the failure is not hidden by preview SPA fallback.)
    finally:
        kill_tree(preview)
        try:
            pout.close()
            perr.close()
        except Exception:
            pass

    # 2. Independent static wiring assertions (registration only; no shell-specific StartView imports).
    shell_text = (UI / "src" / "shell" / "AppShell.tsx").read_text(encoding="utf-8")
    modules_text = (UI / "src" / "modules" / "index.ts").read_text(encoding="utf-8")
    registry_text = (
        (UI / "src" / "core" / "registry" / "builtin.ts").read_text(encoding="utf-8")
        if (UI / "src" / "core" / "registry" / "builtin.ts").exists()
        else "\n".join(
            p.read_text(encoding="utf-8") for p in (UI / "src" / "core" / "registry").glob("*.ts")
        )
    )
    check(
        "startModule" in modules_text and "workbenchModules" in modules_text,
        "startModule 通过工作台注册表 modules/index.ts 注册",
    )
    check(
        "startModule" not in registry_text and "app-start" not in registry_text,
        "核心 registry/builtin 未硬编码 startModule",
    )
    shell_business = re.findall(r"app-start|StartView|StartWizard|/start\b|新建运行", shell_text)
    check(not shell_business, "AppShell 无 start 业务特判", shell_business)

    # 3. Shared fixtures.
    valid = write_fixture("project-valid", VALID_TOML, PAUSED_RUNS)
    warn = write_fixture(
        "project-warn-no-toml",
        None,
        {
            "run-102-warn-pause": {
                "state": '{"status":"paused","updated_at":"2026-12-22T08:00:00Z"}'
            }
        },
    )
    bad = write_fixture("project-bad-config", '[paths\nruns_dir = "runs"\n')
    ui_project = write_fixture("project-ui", VALID_TOML, PAUSED_RUNS)
    resume_project = write_fixture("project-ui-resume", VALID_TOML, PAUSED_RUNS)
    unconfirmed_project = write_fixture("project-ui-unconfirmed", VALID_TOML)
    idem_project = write_fixture("project-idem", VALID_TOML)
    missing = OUT / "fixtures" / "project-does-not-exist"

    # 4. Runtime layer failure and timeout through real HTTP + real preflight subprocess probe.
    base_python = Path(getattr(sys, "_base_executable", sys.executable))
    if not base_python.exists():
        base_python = Path(sys.base_prefix) / "python.exe"
    runtime_cfg = {
        "supervisorKind": "harness",
        "resumeEnabled": False,
        "preflightKind": "custom",
        "preflightPython": str(base_python),
        "preflightEnv": {
            "Path": os.environ.get("PATH", ""),
            "PYTHONPATH": str(ROOT / "src"),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        },
        "timeoutMs": 5000,
        "runIdPrefix": "run-102-runtime",
    }
    srv = NodeServer("server-runtime-fail", runtime_cfg)
    try:
        login = srv.api.login()
        check(
            login["status"] in (302, 303, 307) and login["location"] == "/" and login["hasCookie"],
            "bootstrap 一次性票据换会话 cookie",
            {k: v for k, v in login.items() if k != "cookieHeader"},
        )
        resp = srv.api.post("/api/preflight", {"projectPath": str(valid)})
        data = (resp.get("json") or {}).get("data") or {}
        levels = {c["id"]: c["level"] for c in data.get("checks", [])}
        reasons = {c["id"]: c["reason"] for c in data.get("checks", [])}
        check(
            resp["status"] == 200 and data.get("ready") is False,
            "运行层探测失败时真实 HTTP 预检 200 但 ready=false",
            resp["status"],
        )
        check(
            levels.get("runtime") == "block"
            and levels.get("config") == "block"
            and levels.get("output") == "block",
            "运行层失败给出 runtime/config/output 阻塞",
            levels,
        )
        check(
            all(c.get("hint") for c in data.get("checks", []) if c["level"] == "block"),
            "每个阻塞项都带可操作 hint",
            [c for c in data.get("checks", []) if c["level"] == "block"],
        )
        LOGS["runtimeFail"] = data
    finally:
        srv.close()

    slow_dir = OUT / "slow-pythonpath"
    put(slow_dir / "sitecustomize.py", "import time\ntime.sleep(3)\n")
    timeout_cfg = {
        "supervisorKind": "harness",
        "resumeEnabled": False,
        "preflightKind": "custom",
        "preflightPython": str(venv_python),
        "preflightEnv": {
            "Path": os.environ.get("PATH", ""),
            "PYTHONPATH": str(slow_dir) + os.pathsep + str(ROOT / "src"),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        },
        "timeoutMs": 350,
        "runIdPrefix": "run-102-timeout",
    }
    srv = NodeServer("server-timeout", timeout_cfg)
    try:
        srv.api.login()
        started = time.time()
        resp = srv.api.post("/api/preflight", {"projectPath": str(valid)}, timeout=20)
        elapsed = time.time() - started
        data = (resp.get("json") or {}).get("data") or {}
        levels = {c["id"]: c["level"] for c in data.get("checks", [])}
        reasons = {c["id"]: c["reason"] for c in data.get("checks", [])}
        check(
            resp["status"] == 200 and data.get("ready") is False,
            "预检超时真实 HTTP 200 且 ready=false",
            resp["status"],
        )
        check(
            levels.get("runtime") == "block" and "超时" in reasons.get("runtime", ""),
            "超时被真实子进程 kill 并报 runtime 阻塞（非悬挂）",
            reasons.get("runtime"),
        )
        check(
            elapsed < 4.0,
            "预检超时在配置时限附近返回（未等待慢进程 3s 自然结束）",
            f"{elapsed:.2f}s",
        )
        check(
            levels.get("config") == "block" and levels.get("output") == "block",
            "超时后 config/output 降级为阻塞而非误报通过",
            levels,
        )
        LOGS["timeout"] = {"elapsed": elapsed, "checks": data.get("checks")}
    finally:
        srv.close()

    # 5. Real service + real supervisor + real Node SE adapter: preflight outcomes, read-only, capability unavailable.
    real_cfg = {
        "supervisorKind": "real",
        "venvPython": str(venv_python),
        "runIdPrefix": "run-102-real",
    }
    srv = NodeServer("server-real", real_cfg)
    browser: Browser | None = None
    try:
        login = srv.api.login()
        check(login["hasCookie"], "真实服务会话建立")
        # 5a. pass + read-only hashes.
        before_valid = sha_tree(valid)
        preflight_ok(srv.api, valid)
        pass_resp = srv.api.post("/api/preflight", {"projectPath": str(valid)})
        pass_data = pass_resp["json"]["data"]
        check(
            sha_tree(valid) == before_valid,
            "预检通过路径只读：valid 项目文件字节/mtime/目录树完全未变",
        )
        resumable = [r["runId"] for r in pass_data.get("resumableRuns", [])]
        check(
            resumable == ["run-102-paused-0002", "run-102-paused-0001"],
            "可续跑仅含正式未完成且未封存的运行并按 updatedAt 降序",
            resumable,
        )
        check(
            pass_data.get("projectPath") == str(valid.resolve()).replace("\\", "\\")
            or Path(pass_data.get("projectPath", "")).resolve() == valid.resolve(),
            "预检 projectPath 返回规范路径",
            pass_data.get("projectPath"),
        )
        # 5b. warning: no se.toml.
        before_warn = sha_tree(warn)
        resp = srv.api.post("/api/preflight", {"projectPath": str(warn)})
        check(
            resp["status"] == 200 and resp["json"]["ok"] is True,
            "缺 se.toml 的真实 HTTP 预检返回 200 success",
        )
        data = resp["json"]["data"]
        levels = {c["id"]: c["level"] for c in data["checks"]}
        warn_item = next(c for c in data["checks"] if c["id"] == "config")
        check(
            data.get("ready") is True
            and levels.get("runtime") == "pass"
            and levels.get("config") == "warn",
            "缺 se.toml 为可继续的 warn 且 runtime pass",
            levels,
        )
        check(
            bool(warn_item.get("hint")) and "se.toml" in warn_item.get("reason", ""),
            "缺 se.toml 警告带修复提示",
            warn_item,
        )
        check(sha_tree(warn) == before_warn, "预检警告路径只读：warn 项目未新增 se.toml 或 runs")
        LOGS["warn"] = data
        # 5c. block: bad config + missing directory + invalid request.
        before_bad = sha_tree(bad)
        resp = srv.api.post("/api/preflight", {"projectPath": str(bad)})
        check(
            resp["status"] == 200 and resp["json"]["ok"] is True,
            "坏 se.toml 的真实 HTTP 预检返回 200 success 结构",
        )
        data = resp["json"]["data"]
        levels = {c["id"]: c["level"] for c in data["checks"]}
        config_item = next(c for c in data["checks"] if c["id"] == "config")
        check(
            data.get("ready") is False
            and levels.get("config") == "block"
            and levels.get("runtime") == "pass",
            "坏 se.toml 阻塞配置项并保留 runtime pass",
            levels,
        )
        check(
            "项目配置加载失败" in config_item.get("reason", "")
            and "se.toml" in (config_item.get("hint") or ""),
            "坏配置阻塞原因/hint 指向 se.toml",
            config_item,
        )
        check(sha_tree(bad) == before_bad, "坏配置预检只读：未自动改坏夹具文件")
        LOGS["badConfig"] = data
        resp = srv.api.post("/api/preflight", {"projectPath": str(missing)})
        data = (resp.get("json") or {}).get("data") or {}
        levels = {c["id"]: c["level"] for c in data.get("checks", [])}
        check(
            resp["status"] == 200
            and data.get("ready") is False
            and levels.get("project") == "block",
            "不存在目录预检为 project block 且 ready=false",
            levels,
        )
        resp = srv.api.post("/api/preflight", {"projectPath": 42})
        check(
            resp["status"] == 400
            and (resp.get("json") or {}).get("error", {}).get("code") == "BAD_REQUEST",
            "非法 preflight body 返回 400 BAD_REQUEST",
        )
        # 5d. capability gate: real adapter does not declare resume; API must refuse honestly.
        snap = srv.api.get("/api/supervisor")
        capabilities = ((snap.get("json") or {}).get("data") or {}).get("capabilities") or {}
        check(
            capabilities.get("resumeExistingRun") is False,
            "真实 Node SE 适配器快照声明 resumeExistingRun=false",
            capabilities,
        )
        resp = srv.api.post("/api/supervisor/runs/run-102-paused-0001/resume", {})
        check(
            resp["status"] == 409
            and (resp.get("json") or {}).get("error", {}).get("code") == "CAPABILITY_UNAVAILABLE",
            "续跑能力为 false 时 HTTP resume 409 CAPABILITY_UNAVAILABLE，绝不伪装成功",
            {"status": resp["status"], "body": resp.get("json")},
        )
        # 5e. direct /start entry served by real app-service.
        root_direct = http_raw("GET", srv.startup["origin"] + "/")
        check(
            root_direct["status"] == 200 and '<div id="root">' in root_direct["body"],
            "真实 app-service GET / 返回生产壳 HTML",
        )
        start_direct = http_raw("GET", srv.startup["origin"] + "/start")
        check(
            start_direct["status"] == 200
            and '<div id="root">' in start_direct["body"]
            and "text/html" in start_direct["headers"].get("content-type", ""),
            "真实 app-service GET /start 深链返回生产壳 HTML（SPA 回落）",
            {
                "status": start_direct["status"],
                "ctype": start_direct["headers"].get("content-type"),
                "body": start_direct["body"][:120],
            },
        )
        LOGS["realCapabilities"] = capabilities

        # 5f. Browser on real service: /start deep link works, nav stays clean, resume entry hidden with truthful gate.
        browser = Browser()
        require(srv.api.cookie, "浏览器需要共享已登录会话")
        browser.send("set_cookie", cookie=srv.api.cookie, url=srv.startup["origin"])
        nav = browser.send("goto", url=srv.startup["origin"] + "/start", waitFor="准备一次新的运行")
        check(nav["status"] == 200, "浏览器真实打开 /start 得到 200 而非 404", nav)
        check(
            browser.send("count_role", role="heading", name="准备一次新的运行", exact=True)["count"]
            >= 1,
            "深链 /start 渲染启动向导标题",
        )
        check(
            browser.send("count_text", text="新建运行", scope='nav[aria-label="主导航"]')["count"]
            == 0,
            "启动模块不占主导航",
        )
        browser.send("set_dialog", accept=False, clear=True)
        browser.send("type_label", label="项目目录", text=str(valid), mode="type")
        browser.send("click_role", role="button", name="检查项目")
        browser.send("wait_text", text="检查通过，可以开始")
        browser.send("wait_text", text="前置检查已通过。")
        body = browser.send("text")["text"]
        check(
            "继续已有的运行" in body and "当前运行层还没有提供「继续已有运行」的能力" in body,
            "真实适配器 resume=false 时 UI 明确说明能力未提供",
            body[-500:],
        )
        check(
            browser.send("count_role", role="button", name="继续运行", exact=True)["count"] == 0,
            "resume=false 时即使项目有 paused 运行也不出现“继续运行”按钮",
        )
        check("run-102-paused-0002" not in body, "resume=false 时 UI 不泄露可续跑列表条目")
    finally:
        if browser is not None:
            browser.close()
            browser = None
        srv.close()

    # 6. Harness supervisor (real RunSupervisor + real app-service + harness adapter) for starts/resume/browser.
    # Start from UI project *without* extra runs; preflight will create its own resumable fixture before browser check.
    ui_cfg = {
        "supervisorKind": "harness",
        "resumeEnabled": True,
        "launchDelayMs": 260,
        "ownershipTimeoutMs": 5000,
        "runIdPrefix": "run-102-ui",
    }
    srv = NodeServer("server-ui", ui_cfg)
    browser = None
    try:
        srv.api.login()
        # 6a. HTTP idempotent concurrent duplicate key + conflict + blocked preflight does not launch.
        gate_closed = srv.api.post("/api/preflight", {"projectPath": str(bad)})
        _ = gate_closed
        headers = {"Idempotency-Key": "ticket102-idem-key-0001"}
        payload = {"projectPath": str(idem_project), "idea": "ticket102 idempotent duplicate"}
        results: list[dict[str, Any]] = []
        barrier = threading.Barrier(3)

        def call_start() -> None:
            api_local = Api(srv.startup)
            api_local.cookie = srv.api.cookie
            barrier.wait()
            results.append(api_local.post("/api/supervisor/runs", payload, headers))

        threads = [threading.Thread(target=call_start) for _ in range(2)]
        for t in threads:
            t.start()
        barrier.wait()
        for t in threads:
            t.join(timeout=20)
        check(
            len(results) == 2 and all(r["status"] == 202 for r in results),
            "同键并发重复启动两次均返回 202",
            [r["status"] for r in results],
        )
        ids = {
            (((r.get("json") or {}).get("data") or {}).get("supervision") or {}).get(
                "supervisionId"
            )
            for r in results
        }
        check(len(ids) == 1 and None not in ids, "同键并发两次拿到同一 supervisionId", list(ids))
        deadline = time.time() + 5
        snap_data: dict[str, Any] = {}
        while time.time() < deadline:
            snap_data = srv.api.get("/api/supervisor")["json"]["data"]
            recs = [r for r in snap_data.get("records", []) if r["supervisionId"] in ids]
            if recs and recs[0]["attribution"] != "pending":
                break
            time.sleep(0.06)
        records = [r for r in snap_data.get("records", []) if r["supervisionId"] in ids]
        check(
            len(records) == 1
            and records[0]["attribution"] == "confirmed"
            and records[0]["runId"] == "run-102-ui-0001",
            "同键重复追认为真实新建 run 目录且只有一条监督记录",
            records,
        )
        stats = srv.api.control_get("/stats")
        check(
            len(stats["launches"]) == 1 and stats["launches"][0]["idea"] == payload["idea"],
            "同键并发真实只调用一次 adapter.launchNewRun",
            stats["launches"],
        )
        again = srv.api.post("/api/supervisor/runs", payload, headers)
        again_id = (((again.get("json") or {}).get("data") or {}).get("supervision") or {}).get(
            "supervisionId"
        )
        check(
            again["status"] == 202 and again_id in ids,
            "完成后同键同内容重试复用同条监督记录",
            {"status": again["status"], "supervisionId": again_id},
        )
        stats2 = srv.api.control_get("/stats")
        check(len(stats2["launches"]) == 1, "完成后重复键不产生第二次启动", len(stats2["launches"]))
        conflict = srv.api.post(
            "/api/supervisor/runs",
            {"projectPath": str(idem_project), "idea": "different idea"},
            headers,
        )
        check(
            conflict["status"] == 409
            and (conflict.get("json") or {}).get("error", {}).get("code") == "CONFLICT",
            "同键不同内容返回 409 CONFLICT",
            conflict.get("json"),
        )
        stats3 = srv.api.control_get("/stats")
        check(len(stats3["launches"]) == 1, "冲突请求未触发 adapter.launchNewRun")
        blocked_start = srv.api.post(
            "/api/supervisor/runs",
            {"projectPath": str(bad), "idea": "must not launch"},
            {"Idempotency-Key": "ticket102-idem-key-blocked"},
        )
        blocked_err = (blocked_start.get("json") or {}).get("error") or {}
        check(
            blocked_start["status"] == 409 and blocked_err.get("code") == "PREFLIGHT_BLOCKED",
            "阻塞项目绕过预检直接 POST 启动被 409 PREFLIGHT_BLOCKED 拒绝",
            {"status": blocked_start["status"], "error": blocked_err},
        )
        stats4 = srv.api.control_get("/stats")
        check(len(stats4["launches"]) == 1, "被阻塞启动未触达 adapter.launchNewRun")
        # Active project conflict: gate a start on ui_project for browser flow later, but first HTTP conflict on idem_project with new key while first still alive.
        second_key = srv.api.post(
            "/api/supervisor/runs",
            {"projectPath": str(idem_project), "idea": "second active run"},
            {"Idempotency-Key": "ticket102-idem-key-active"},
        )
        second_err = (second_key.get("json") or {}).get("error") or {}
        check(
            second_key["status"] == 409
            and second_err.get("code") in {"SUPERVISOR_CONFLICT", "PREFLIGHT_BLOCKED"}
            and "已有活动运行" in second_err.get("message", ""),
            "同项目活动运行存在时新键启动被 409 拒绝（活动运行冲突，不启动第二个）",
            second_key.get("json"),
        )
        # 6b. Resume capability positive: adapter supports, real supervisor confirms, HTTP returns resumed true.
        snap_caps = srv.api.get("/api/supervisor")["json"]["data"]["capabilities"]
        check(
            snap_caps.get("resumeExistingRun") is True,
            "门控开启时快照 capabilities.resumeExistingRun=true",
        )
        resume_resp = srv.api.post("/api/supervisor/runs/run-102-paused-0001/resume", {})
        rdata = (resume_resp.get("json") or {}).get("data") or {}
        check(
            resume_resp["status"] == 200
            and rdata.get("resumed") is True
            and rdata.get("runId") == "run-102-paused-0001"
            and rdata.get("adapter") == "ticket102-harness-adapter",
            "能力开启时 HTTP resume 由真实 supervisor 确认 resumed=true/runId/adapter",
            rdata,
        )
        stats_resume = srv.api.control_get("/stats")
        check(
            [r["runId"] for r in stats_resume["resumes"]] == ["run-102-paused-0001"]
            and len(stats_resume["launches"]) == 1,
            "续跑只调用 resumeExistingRun，未改用新建流程",
            stats_resume,
        )

        # 6c. Real browser flow with real keyboard/mouse via Playwright.
        browser = Browser()
        require(srv.api.cookie, "浏览器需要会话 cookie 才能加载真实壳")
        cookie_result = browser.send("set_cookie", cookie=srv.api.cookie, url=srv.startup["origin"])
        check(cookie_result.get("cookies") == 1, "Playwright 浏览器上下文装载真实会话 cookie")
        nav = browser.send("goto", url=srv.startup["origin"] + "/", waitFor="设置与诊断")
        check(nav["status"] == 200, "真实生产 UI 从真实 app-service 根路径加载", nav)
        check(
            browser.send("count_text", text="新建运行", scope='nav[aria-label="主导航"]')["count"]
            == 0,
            "生产壳主导航无“新建运行”入口",
        )
        browser.send("click_role", role="button", name="打开命令面板")
        browser.send("wait_role", role="combobox", name="搜索命令")
        browser.send("type_label", label="搜索命令", text="新建运行", mode="type")
        browser.send("wait_text", text="新建运行：打开启动向导")
        browser.send("click_text", text="新建运行：打开启动向导")
        browser.send("wait_text", text="准备一次新的运行")
        check(True, "通过真实命令面板进入启动向导视图")
        # blocked project: honest block UI, start disabled, edit clears stale result, idea preserved.
        browser.send("type_label", label="项目目录", text=str(bad), mode="type")
        browser.send("type_label", label="这次想做什么", text="保留的想法-102", mode="insert")
        browser.send("click_role", role="button", name="检查项目")
        browser.send("wait_text", text="暂时不能开始")
        body = browser.send("text")["text"]
        check(
            "项目配置加载失败" in body and "怎么处理：" in body and "se.toml" in body,
            "坏配置在浏览器显示阻塞原因与可操作修复提示",
        )
        disabled_block = browser.send("is_disabled_role", role="button", name="开始运行")[
            "disabled"
        ]
        check(disabled_block is True, "预检阻塞时“开始运行”按钮 disabled")
        browser.send("type_label", label="项目目录", text=str(ui_project), mode="type")
        check(
            browser.send("count_text", text="暂时不能开始")["count"] == 0
            and browser.send("count_text", text="检查通过，可以开始")["count"] == 0,
            "换项目后旧的阻塞/通过结果立即清除",
        )
        check(
            browser.send("input_value", label="这次想做什么")["value"] == "保留的想法-102",
            "换项目不丢用户已填写的想法",
        )
        # valid project preflight through real browser wait.
        browser.send("click_role", role="button", name="检查项目")
        browser.send("wait_text", text="检查通过，可以开始")
        browser.send("wait_text", text="前置检查已通过。")
        body = browser.send("text")["text"]
        check(
            "run-102-paused-0002" in body and "run-102-paused-0001" in body,
            "能力开启且预检通过时浏览器列出可续跑运行",
        )
        check(
            "run-102-done-0001" not in body and "run-102-sealed-0001" not in body,
            "已完成/已封存运行不出现在续跑列表",
        )
        browser.send("screenshot", path=str(OUT / "01-preflight-ready.png"))
        # leave guard: dirty state triggers confirmation; dismiss keeps input, accept leaves.
        browser.send("set_dialog", accept=False, clear=True)
        browser.send("click_role", role="button", name="设置与诊断")
        dl = browser.send("get_dialog")["dialog"]
        check(
            dl and dl.get("type") == "confirm" and "确定离开" in dl.get("message", ""),
            "有未提交输入时点击主导航触发离开确认",
            dl,
        )
        check(
            browser.send("count_text", text="准备一次新的运行")["count"] == 1
            and browser.send("input_value", label="这次想做什么")["value"] == "保留的想法-102",
            "取消离开保留当前向导与想法输入",
        )
        browser.send("set_dialog", accept=True, clear=True)
        browser.send("click_role", role="button", name="设置与诊断")
        browser.send("wait_text", text="设置与诊断")
        check(
            browser.send("count_text", text="准备一次新的运行")["count"] == 0,
            "确认离开后真实切回设置视图",
        )
        # reopen via command palette; recent project should not exist yet because no successful start.
        browser.send("click_role", role="button", name="打开命令面板")
        browser.send("type_label", label="搜索命令", text="新建运行", mode="type")
        browser.send("click_text", text="新建运行：打开启动向导")
        browser.send("wait_text", text="准备一次新的运行")
        browser.send("type_label", label="项目目录", text=str(ui_project), mode="type")
        browser.send("type_label", label="这次想做什么", text="真实浏览器提交-102", mode="insert")
        browser.send("click_role", role="button", name="检查项目")
        browser.send("wait_text", text="检查通过，可以开始")
        # confirmation is mandatory: nothing launched before explicit confirm.
        pre_stats = srv.api.control_get("/stats")
        browser.send("click_role", role="button", name="开始运行")
        browser.send("wait_role", role="dialog", name="现在开始这次新的运行？")
        body = browser.send("text")["text"]
        check(
            "真实浏览器提交-102" in body and str(ui_project) in body and "确认开始" in body,
            "点击开始只打开确认弹窗并展示项目/想法",
        )
        check(
            len(srv.api.control_get("/stats")["launches"]) == len(pre_stats["launches"]),
            "仅点击“开始运行”尚未调用 launchNewRun",
        )
        # cancel confirm retains input, then reopen confirm and gate attribution.
        browser.send("click_role", role="button", name="返回修改")
        browser.send("wait_text_gone", text="现在开始这次新的运行？")
        check(
            browser.send("input_value", label="这次想做什么")["value"] == "真实浏览器提交-102",
            "取消确认返回后保留想法",
        )
        srv.api.control_post("/gate", {"value": 1})
        browser.send("click_role", role="button", name="开始运行")
        browser.send("wait_role", role="dialog", name="现在开始这次新的运行？")
        # click confirm twice as fast as possible; backend must still see one launch and UI lock must keep single flight.
        browser.send("click_role", role="button", name="确认开始", clickCount=2)
        browser.send("wait_text", text="正在确认这次运行", exact=False, timeout=8000)
        time.sleep(max(0.5, 0.26 + 0.25))
        stats_pending = srv.api.control_get("/stats")
        ui_launches = [
            x
            for x in stats_pending["launches"]
            if x["projectPath"] and Path(x["projectPath"]).resolve() == ui_project.resolve()
        ]
        check(len(ui_launches) == 1, "重复点击确认仅调用一次 adapter.launchNewRun", ui_launches)
        snap_pending = srv.api.get("/api/supervisor")["json"]["data"]
        rec_pending = (
            [
                r
                for r in snap_pending["records"]
                if r["supervisionId"] == ui_launches[0].get("supervisionId")
            ]
            if ui_launches and ui_launches[0].get("supervisionId")
            else [
                r
                for r in snap_pending["records"]
                if r["runId"] is None and Path(r["projectPath"]).resolve() == ui_project.resolve()
            ]
        )
        check(
            len(rec_pending) == 1
            and rec_pending[0]["attribution"] == "pending"
            and rec_pending[0]["runId"] is None,
            "run 目录尚未出现时监督记录 attribution=pending/runId=null",
            rec_pending,
        )
        page_url_pending = browser.send("url")["url"]
        check(
            "/runs/" not in page_url_pending,
            "归属未确认时浏览器仍停留向导，不跳工作台",
            page_url_pending,
        )
        pending_body = browser.send("text")["text"]
        check(
            "正在确认这次运行" in pending_body and "归属" in pending_body,
            "待确认期间 UI 明确展示正在确认而非成功",
        )
        browser.send("screenshot", path=str(OUT / "02-pending-confirmation.png"))
        # release directory -> real supervisor confirms -> UI navigates to real run page.
        released = srv.api.control_post("/release", {})
        check(len(released.get("released", [])) == 1, "夹具释放唯一新 run 目录", released)
        final_url = browser.send("wait_url", part="/runs/run-102-ui-0002", timeout=10000)["url"]
        check(
            re.fullmatch(r".*/runs/run-102-ui-0002", urllib.parse.urlsplit(final_url).path)
            is not None,
            "真实归属 confirmed 后浏览器才跳转 /runs/<runId>",
            final_url,
        )
        stats_done = srv.api.control_get("/stats")
        check(
            len([x for x in stats_done["launches"] if x["idea"] == "真实浏览器提交-102"]) == 1,
            "完整浏览器提交只创建一次启动",
            stats_done["launches"],
        )
        # localStorage recent: reopen fresh wizard in same browser and verify persisted project chip auto-checks.
        browser.send("goto", url=srv.startup["origin"] + "/", waitFor="设置与诊断")
        browser.send("click_role", role="button", name="打开命令面板")
        browser.send("type_label", label="搜索命令", text="新建运行", mode="type")
        browser.send("click_text", text="新建运行：打开启动向导")
        browser.send("wait_text", text="准备一次新的运行")
        browser.send("wait_text", text="最近项目")
        check(
            browser.send("count_role", role="button", name=ui_project.name, exact=True)["count"]
            >= 1,
            "成功启动后最近项目写入本地存储，重新打开向导仍可恢复",
        )
        browser.send("screenshot", path=str(OUT / "03-recent-project.png"))
        # UI resume positive: list button -> confirm dialog -> real supervisor -> navigate.
        browser.send("type_label", label="项目目录", text=str(resume_project), mode="type")
        browser.send("click_role", role="button", name="检查项目")
        browser.send("wait_text", text="检查通过，可以开始")
        browser.send("wait_text", text="run-102-paused-0002", exact=False)
        resume_buttons = browser.send("count_role", role="button", name="继续运行", exact=True)[
            "count"
        ]
        check(resume_buttons >= 2, "能力开启且预检通过时 UI 提供“继续运行”按钮", resume_buttons)
        resume_before = len(srv.api.control_get("/stats")["resumes"])
        # click the first paused row's button; list sorted newest first = 0002.
        browser.send("click_role", role="button", name="继续运行", exact=True, nth=0)
        browser.send("wait_role", role="dialog", name="继续这次已有的运行？")
        check(
            browser.send("count_text", text="run-102-paused-0002", exact=False)["count"] >= 1,
            "续跑确认弹窗显示准确 runId",
        )
        browser.send("click_role", role="button", name="确认继续")
        final_resume = browser.send("wait_url", part="/runs/run-102-paused-0002", timeout=10000)[
            "url"
        ]
        check(
            final_resume.endswith("/runs/run-102-paused-0002"),
            "续跑由真实 supervisor 确认成功后跳转原 runId 页面",
            final_resume,
        )
        stats_after_resume = srv.api.control_get("/stats")
        check(
            len(stats_after_resume["resumes"]) == resume_before + 1
            and stats_after_resume["resumes"][-1]["runId"] == "run-102-paused-0002",
            "浏览器续跑调用 resumeExistingRun 正确 runId",
            stats_after_resume["resumes"],
        )
        check(
            len(stats_after_resume["launches"]) == len(stats_done["launches"]),
            "浏览器续跑未触发任何 new launch",
        )
        # Unconfirmed-ownership flow: process alive, no new run directory arrives before ownership timeout.
        browser.send("goto", url=srv.startup["origin"] + "/", waitFor="设置与诊断")
        browser.send("click_role", role="button", name="打开命令面板")
        browser.send("type_label", label="搜索命令", text="新建运行", mode="type")
        browser.send("click_text", text="新建运行：打开启动向导")
        browser.send("wait_text", text="准备一次新的运行")
        browser.send("type_label", label="项目目录", text=str(unconfirmed_project), mode="type")
        browser.send("type_label", label="这次想做什么", text="归属无法确认的启动", mode="insert")
        browser.send("click_role", role="button", name="检查项目")
        browser.send("wait_text", text="检查通过，可以开始")
        srv.api.control_post("/gate", {"value": 1})
        browser.send("click_role", role="button", name="开始运行")
        browser.send("wait_role", role="dialog", name="现在开始这次新的运行？")
        browser.send("click_role", role="button", name="确认开始")
        browser.send("wait_text", text="运行层没能确认这次启动的归属", timeout=9000)
        body = browser.send("text")["text"]
        check(
            "startup_timeout" in body and "没有被当作成功" in body and "没有跳转" in body,
            "归属超时后 UI 明确显示未能确认且未当作成功",
        )
        unconfirmed_url = browser.send("url")["url"]
        check(
            "/runs/" not in unconfirmed_url, "归属未确认时浏览器不跳转任何运行页", unconfirmed_url
        )
        snap_unconfirmed = srv.api.get("/api/supervisor")["json"]["data"]
        unconfirmed_rec = next(
            (
                r
                for r in snap_unconfirmed["records"]
                if Path(r["projectPath"]).resolve() == unconfirmed_project.resolve()
            ),
            None,
        )
        check(
            unconfirmed_rec is not None
            and unconfirmed_rec["attribution"] == "unconfirmed"
            and unconfirmed_rec["runId"] is None
            and unconfirmed_rec["attributionNote"] == "startup_timeout",
            "真实 supervisor 记录 attribution=unconfirmed/runId=null/startup_timeout",
            unconfirmed_rec,
        )
        stats_unconfirmed = srv.api.control_get("/stats")
        ui_unconfirmed_launches = [
            x for x in stats_unconfirmed["launches"] if x["idea"] == "归属无法确认的启动"
        ]
        check(
            len(ui_unconfirmed_launches) == 1
            and ui_unconfirmed_launches[0]["idea"] == "归属无法确认的启动",
            "归属失败场景仍只调用一次 launchNewRun",
        )
        browser.send("screenshot", path=str(OUT / "04-unconfirmed-ownership.png"))
        logs = browser.send("logs")
        check(
            not logs.get("pageErrors"), "完整浏览器流程无未捕获 pageerror", logs.get("pageErrors")
        )
    finally:
        if browser is not None:
            browser.close()
            browser = None
        srv.close()

    # 7. Existing related contract regressions (real commands).
    if not args.skip_tests:
        tsc = UI / "node_modules" / "typescript" / "bin" / "tsc"
        rc, out, err = run_logged(
            [NODE, str(tsc), "--noEmit"], OUT / "ui-tsc.out.log", OUT / "ui-tsc.err.log", UI, 180
        )
        check(rc == 0, "UI TypeScript npx tsc --noEmit 回归通过", f"rc={rc} {(out + err)[-500:]}")
        vitest = UI / "node_modules" / "vitest" / "vitest.mjs"
        ui_specs = [
            "src/__tests__/ticket_102_preflight_start.test.ts",
            "src/__tests__/ticket_102_start_wizard.test.tsx",
            "src/__tests__/ticket_89_shell_registry.test.tsx",
            "src/__tests__/ticket_95_http_port.test.ts",
            "src/__tests__/ticket_97_settings_ui.test.tsx",
        ]
        rc, out, err = run_logged(
            [NODE, str(vitest), "run", *ui_specs],
            OUT / "ui-vitest.out.log",
            OUT / "ui-vitest.err.log",
            UI,
            300,
        )
        summary = out + err
        LOGS["uiVitest"] = {"rc": rc, "tail": summary[-1200:]}
        m = re.search(r"Test Files\s+(\d+) passed|Tests\s+(\d+) passed", summary)
        check(
            rc == 0 and m is not None,
            f"相关 UI 契约/回归测试 {len(ui_specs)} 个文件通过（含 #102 新增）",
            summary[-500:],
        )
        desktop_vitest = DESKTOP / "node_modules" / "vitest" / "vitest.mjs"
        if desktop_vitest.exists():
            rc, out, err = run_logged(
                [
                    NODE,
                    str(desktop_vitest),
                    "run",
                    "tests/app-service.test.ts",
                    "tests/run-supervisor.test.ts",
                ],
                OUT / "desktop-vitest.out.log",
                OUT / "desktop-vitest.err.log",
                DESKTOP,
                300,
            )
            LOGS["desktopVitest"] = {"rc": rc, "tail": (out + err)[-1200:]}
            check(
                rc == 0,
                "既有 desktop app-service / run-supervisor 契约回归通过",
                (out + err)[-500:],
            )

    summary_doc = {
        "ticket": 102,
        "root": str(ROOT),
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "checks": len(CHECKS),
        "passed": sum(1 for c in CHECKS if c["ok"]),
        "failed": len(FAILURES),
        "failures": FAILURES,
        "results": CHECKS,
        "logs": LOGS,
        "gitHead": subprocess.run(
            [GIT, "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True
        ).stdout.strip(),
        "gitDirty": subprocess.run(
            [GIT, "status", "--short"], cwd=str(ROOT), capture_output=True, text=True
        ).stdout,
    }
    (OUT / "summary.json").write_text(
        json.dumps(summary_doc, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    if FAILURES:
        print(f"FAIL #102 verify: {len(FAILURES)} failed / {len(CHECKS)} checks")
        for item in FAILURES:
            print("  - " + item)
        return 1
    print(f"PASS #102 verify: {len(CHECKS)} checks green; summary={OUT / 'summary.json'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        traceback.print_exc()
        print(f"HARNESS ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        OUT.mkdir(parents=True, exist_ok=True)
        try:
            (OUT / "harness-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        sys.exit(1)
