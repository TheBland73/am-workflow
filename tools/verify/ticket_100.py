#!/usr/bin/env python3
"""Ticket #100 independent acceptance: focused tests, real app-service HTTP, real Chromium DOM.

Run from anywhere: python tools/verify/ticket_100c.py [--skip-build] [--out DIR] [--keep-temp]
No production or test source is edited by this script. The D-098 mutation is a separate,
manually invoked driver; this verifier is read-only outside its evidence directory.
"""

from __future__ import annotations

import argparse
import http.client
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from pathlib import Path

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = ROOT.parents[1]
UI = ROOT / "src" / "ui"
DIST = UI / "dist"
NODE = shutil.which("node") or "node"
NPM = shutil.which("npm.cmd") or "npm.cmd"
CTX = WORKSPACE / "ctx" / "100c"
CHROME_CANDIDATES = [
    os.environ.get("TICKET_100C_CHROME"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
RUN_ID = "20260101T000000000000Z-uitest"
NODES = ["N_start", "N_plan", "N_code", "N_gate", "N_review", "N_dec", "N_eval", "N_fix", "N_end"]
EDGE_TITLES = [
    "N_start → N_plan",
    "N_plan → N_gate · ready",
    "N_code → N_gate",
    "N_gate → N_review · pass",
    "N_code → N_code · retry",
    "N_review → N_dec · confirmed",
    "N_dec → N_code · revise",
    "N_review → N_eval · confirmed",
    "N_eval → N_end",
    "N_fix → N_code · fixed",
]


def log(message: str = "") -> None:
    print(message, flush=True)


def run(
    cmd: list[str], *, cwd: Path | None = None, env: dict | None = None, timeout: int = 180
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def check_unit() -> None:
    log("[A] focused unit/contract")
    proc = run(
        [NPM, "exec", "--", "vitest", "run", "src/__tests__/ticket_100_flow_workbench.test.tsx"],
        cwd=UI,
        timeout=180,
    )
    out = proc.stdout + proc.stderr
    clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", out)
    log(
        "\n".join(
            line
            for line in clean.splitlines()
            if re.search(r"✓|Test Files|Tests |Duration|passed|failed", line)
        )
    )
    m = re.search(r"Tests\s+(\d+)\s+passed", clean)
    assert m and int(m.group(1)) == 12, (
        f"expected 12 focused tests passed, got: {m.group(0) if m else clean[-1200:]}"
    )
    assert re.search(r"Test Files\s+1 passed", clean), "expected exactly one passing test file"
    log("PASS unit/contract: 12 passed, 1 file")


def make_fixture(temp: Path) -> dict:
    seed = temp / "seed-fixture.ts"
    fixture = (UI / "src/test-utils/stage4Fixture.ts").as_posix()
    seed.write_text(
        f'import {{ createStage4Run }} from "{fixture}";\n'
        'const r = createStage4Run("ticket100c-verify-");\n'
        'console.log("FIXTURE=" + JSON.stringify({ dir: r.runDir, runsDir: r.runsDir, id: r.runId }));\n',
        encoding="utf-8",
    )
    vite_node = UI / "node_modules/vite-node/vite-node.mjs"
    proc = run(
        [NODE, str(vite_node), str(seed)], cwd=UI, env={**os.environ, "KEEP": "1"}, timeout=90
    )
    line = next((x for x in proc.stdout.splitlines() if x.startswith("FIXTURE=")), None)
    assert line, f"fixture seed produced no FIXTURE line: {proc.stdout}\n{proc.stderr}"
    info = json.loads(line.split("=", 1)[1])
    assert info["id"] == RUN_ID and (Path(info["dir"]) / "manifest.json").is_file()
    log(f"fixture: runsDir={info['runsDir']} run={info['id']}")
    return info


def start_service(runs_dir: str) -> tuple[subprocess.Popen[str], dict]:
    js = (
        "import {createAppService} from './server/app-service.ts';"
        "const svc=createAppService({appInfo:{name:'ticket-100c',version:'1.0.0',platform:'win32'},"
        "runsDir:process.env.T100_RUNS_DIR,assetsDir:'./dist',secureCookies:false});"
        "const a=await svc.start();console.log('SERVICE='+JSON.stringify(a));"
        "process.stdin.resume();process.stdin.on('end',async()=>{await svc.close();process.exit(0)});"
    )
    proc = subprocess.Popen(
        [NODE, "--input-type=module", "-e", js],
        cwd=str(UI),
        env={**os.environ, "T100_RUNS_DIR": runs_dir},
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.PIPE,
    )
    deadline = time.time() + 30
    assert proc.stdout is not None
    while time.time() < deadline:
        line = proc.stdout.readline()
        if line.startswith("SERVICE="):
            address = json.loads(line.split("=", 1)[1])
            log(f"app-service: origin={address['origin']}")
            return proc, address
        if proc.poll() is not None:
            break
    err = proc.stderr.read() if proc.stderr else ""
    proc.kill()
    raise AssertionError(f"app-service did not start: {err}")


def stop_service(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=8)
    except Exception:
        proc.kill()
        proc.wait(timeout=5)


def http_request(
    address: dict,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    cookie: str | None = None,
    origin: str | None = None,
) -> tuple[int, str, bytes]:
    parsed = urllib.parse.urlsplit(address["origin"])
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=15)
    headers: dict[str, str] = {}
    if cookie:
        headers["Cookie"] = cookie
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if method not in ("GET", "HEAD"):
        headers["Origin"] = origin or address["origin"]
    conn.request(method, path, body=payload, headers=headers)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, response.reason, data


def obtain_cookie(address: dict) -> str:
    parsed = urllib.parse.urlsplit(address["bootstrapUrl"])
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=15)
    conn.request("GET", parsed.path + (f"?{parsed.query}" if parsed.query else ""))
    response = conn.getresponse()
    raw_cookie = response.getheader("Set-Cookie")
    status = response.status
    response.read()
    conn.close()
    assert raw_cookie and status in (302, 303), f"bootstrap did not issue cookie: status={status}"
    return raw_cookie.split(";", 1)[0]


def check_layout_http(address: dict, cookie: str, run_dir: Path) -> None:
    log("[B] real app-service + HTTP layout boundaries")
    layout_path = run_dir / "layout.json"
    manifest_path = run_dir / "manifest.json"
    assert layout_path.is_file() and manifest_path.is_file()
    valid = {
        "viewport": {"x": 33.5, "y": -12.25, "zoom": 1.5},
        "nodes": {"N_gate": {"x": 444.5, "y": 222.25}, "N_code": {"x": 111, "y": 333}},
    }
    before = layout_path.read_bytes()
    status, _, raw = http_request(
        address, "PUT", f"/api/runs/{RUN_ID}/layout", cookie=cookie, body=valid
    )
    assert status == 204, f"valid PUT expected 204, got {status}: {raw[:300]!r}"
    assert layout_path.read_bytes() != before, (
        "valid PUT returned success but layout.json was unchanged"
    )
    saved = json.loads(layout_path.read_text(encoding="utf-8"))
    assert saved["viewport"] == valid["viewport"], f"viewport not persisted: {saved['viewport']}"
    assert saved["nodes"] == valid["nodes"], f"nodes not persisted: {saved['nodes']}"
    log(
        f"PUT valid {{viewport:{valid['viewport']}, nodes:N_gate,N_code}} -> {status}; layout.json persisted exact viewport/nodes"
    )

    before_invalid = layout_path.read_bytes()
    invalid = {"viewport": {"x": 0, "y": 0, "zoom": 0}, "nodes": {}}
    status, reason, raw = http_request(
        address, "PUT", f"/api/runs/{RUN_ID}/layout", cookie=cookie, body=invalid
    )
    assert 400 <= status < 500, f"invalid PUT expected 4xx, got {status}: {raw[:300]!r}"
    assert layout_path.read_bytes() == before_invalid, "invalid PUT modified layout.json"
    log(
        f"PUT invalid zoom=0 -> {status} {reason}; layout.json byte-identical ({len(before_invalid)} bytes)"
    )

    original_manifest = manifest_path.read_bytes()
    try:
        manifest = json.loads(original_manifest.decode("utf-8"))
        manifest["sealed_at"] = "2026-12-22T12:00:00Z"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        before_sealed = layout_path.read_bytes()
        status, reason, raw = http_request(
            address,
            "PUT",
            f"/api/runs/{RUN_ID}/layout",
            cookie=cookie,
            body={"viewport": {"x": 9, "y": 9, "zoom": 2}, "nodes": {}},
        )
        assert status >= 400, f"sealed PUT must be rejected, got {status}"
        assert layout_path.read_bytes() == before_sealed, "sealed PUT modified layout.json"
        log(
            f"PUT sealed -> {status} {reason} body={raw.decode('utf-8', 'replace')[:160]}; layout.json byte-identical"
        )

        manifest_path.write_text("{broken", encoding="utf-8")
        before_corrupt = layout_path.read_bytes()
        status, reason, raw = http_request(
            address,
            "PUT",
            f"/api/runs/{RUN_ID}/layout",
            cookie=cookie,
            body={"viewport": {"x": 8, "y": 8, "zoom": 1}, "nodes": {}},
        )
        assert status >= 400, f"corrupt-manifest PUT must be rejected, got {status}"
        assert layout_path.read_bytes() == before_corrupt, (
            "corrupt-manifest PUT modified layout.json"
        )
        log(
            f"PUT corrupt manifest -> {status} {reason} body={raw.decode('utf-8', 'replace')[:160]}; layout.json byte-identical"
        )
    finally:
        manifest_path.write_bytes(original_manifest)
    assert manifest_path.read_bytes() == original_manifest
    assert layout_path.read_bytes() == before_invalid
    layout_path.write_bytes(before)
    assert layout_path.read_bytes() == before
    log(
        "PASS app-service HTTP: open persist / invalid / sealed / corrupt rejection all verified; manifest+fixture layout restored"
    )


class Gateway:
    """Tiny same-origin shell + reverse proxy. Only injects authoritative Host/Origin for loopback app-service."""

    def __init__(self, upstream: dict, run_id: str, dist: Path):
        parsed = urllib.parse.urlsplit(upstream["origin"])
        self.upstream_host, self.upstream_port = parsed.hostname, parsed.port
        self.upstream_origin = upstream["origin"]
        self.shell = (dist / "index.html").read_bytes()
        self.run_route = f"/runs/{run_id}"
        self.hits: list[dict] = []
        gateway = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: object) -> None:
                return

            def _serve_shell(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(gateway.shell)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(gateway.shell)

            def _proxy(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else None
                method = self.command
                path = self.path
                headers: dict[str, str] = {}
                for key, value in self.headers.items():
                    if key.lower() in {
                        "host",
                        "origin",
                        "referer",
                        "connection",
                        "keep-alive",
                        "proxy-connection",
                        "transfer-encoding",
                        "te",
                        "trailer",
                        "upgrade",
                        "accept-encoding",
                        "content-length",
                    }:
                        continue
                    headers[key] = value
                headers["Host"] = f"{gateway.upstream_host}:{gateway.upstream_port}"
                headers["Accept-Encoding"] = "identity"
                if method not in ("GET", "HEAD"):
                    headers["Origin"] = gateway.upstream_origin
                conn = http.client.HTTPConnection(
                    gateway.upstream_host, gateway.upstream_port, timeout=30
                )
                try:
                    conn.request(method, path, body=body, headers=headers)
                    response = conn.getresponse()
                    data = response.read()
                    status = response.status
                    gateway.hits.append(
                        {"method": method, "path": path.split("?", 1)[0], "status": status}
                    )
                    self.send_response(status, response.reason)
                    for key, value in response.getheaders():
                        if key.lower() in {
                            "connection",
                            "keep-alive",
                            "transfer-encoding",
                            "content-length",
                            "content-encoding",
                        }:
                            continue
                        self.send_header(key, value)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if method != "HEAD":
                        self.wfile.write(data)
                finally:
                    conn.close()

            def _handle(self) -> None:
                try:
                    path_only = urllib.parse.urlsplit(self.path).path
                    if self.command in ("GET", "HEAD") and path_only == gateway.run_route:
                        self._serve_shell()
                    else:
                        self._proxy()
                except (BrokenPipeError, ConnectionResetError):
                    return

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

        class QuietServer(http.server.ThreadingHTTPServer):
            def handle_error(self, _request: object, _client: object) -> None:
                return

        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.origin = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise AssertionError("no supported Chromium executable found")


def launch_chrome(chrome: str, profile: Path, port: int) -> None:
    args = [
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--headless=new",
        "--no-first-run",
        "--no-default-browser-check",
        "--do-not-de-elevate",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-crash-reporter",
        "--disable-breakpad",
        "--window-size=1440,1100",
        "about:blank",
    ]
    launcher = (
        "const {spawn}=require('node:child_process');const [exe,...args]=process.argv.slice(1);"
        "const p=spawn(exe,args,{detached:true,stdio:'ignore'});console.log(p.pid);p.unref();"
    )
    proc = run([NODE, "-e", launcher, chrome, *args], timeout=30)
    log(f"chrome: {Path(chrome).name} launcher pid={proc.stdout.strip()} port={port} headless=new")


def stop_chrome(profile: Path) -> None:
    script = (
        "$targets=Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like ('*'+$env:T100_PROFILE+'*') "
        "-and $_.Name -match 'chrome|msedge' }; foreach($p in $targets){ Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        env={**os.environ, "T100_PROFILE": str(profile)},
        capture_output=True,
        timeout=30,
    )


def wait_devtools(port: int, timeout: float = 25.0) -> list[dict]:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            import urllib.request

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                targets = json.loads(response.read().decode("utf-8"))
            pages = [item for item in targets if item.get("type") == "page"]
            if pages:
                return pages
        except Exception as error:
            last = str(error)
        time.sleep(0.25)
    raise AssertionError(f"Chrome DevTools target unavailable on {port}: {last}")


BROWSER_JS = r"""
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
const [origin, runId, cookieName, cookieValue, outDir] = process.argv.slice(2);
const expectedEdges = [
  "N_start → N_plan", "N_plan → N_gate · ready", "N_code → N_gate",
  "N_gate → N_review · pass", "N_code → N_code · retry", "N_review → N_dec · confirmed",
  "N_dec → N_code · revise", "N_review → N_eval · confirmed", "N_eval → N_end", "N_fix → N_code · fixed",
];
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const ok = (condition, message) => { if (!condition) throw new Error("ASSERT FAILED: " + message); console.log("PASS " + message); };
const same = (actual, expected, message) => ok(JSON.stringify(actual) === JSON.stringify(expected),
  `${message} [${JSON.stringify(actual)}]`);
const ws = new WebSocket(process.env.T100_DEVTOOLS_WS);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("DevTools websocket failed")); });
let sequence = 0;
const pending = new Map();
ws.onmessage = (event) => {
  const message = JSON.parse(event.data);
  if (message.id && pending.has(message.id)) {
    const { resolve, reject } = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message)); else resolve(message.result);
  }
};
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++sequence;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});
async function value(expression) {
  const reply = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true, userGesture: true });
  if (reply.exceptionDetails) throw new Error("eval failed: " + (reply.exceptionDetails.exception?.description ?? reply.exceptionDetails.text));
  return reply.result.value;
}
async function waitFor(label, expression, timeout = 18000) {
  const deadline = Date.now() + timeout;
  let seen = null;
  while (Date.now() < deadline) {
    try { seen = await value(expression); if (seen) return seen; } catch (error) { seen = String(error); }
    await sleep(100);
  }
  const href = await value("location.href").catch(() => "unknown");
  const diag = await value(`({ heading: document.querySelector(".flow-inspector-head h3")?.textContent ?? null,
    pressed: [...document.querySelectorAll("[data-node-id][aria-pressed='true']")].map((n) => n.dataset.nodeId),
    active: document.activeElement?.tagName ?? null, graphNodes: document.querySelectorAll(".flow-graph [data-node-id]").length,
    jumps: document.querySelector(".flow-jump-message")?.textContent ?? null })`).catch((error) => String(error));
  throw new Error(`timeout: ${label}; url=${href}; last=${JSON.stringify(seen)}; diag=${JSON.stringify(diag)}`);
}
async function navigate(relative) {
  await send("Page.navigate", { url: origin + relative });
  await waitFor("SPA navigation " + relative, `location.pathname === ${JSON.stringify("/runs/" + runId)} && location.search === ${JSON.stringify(relative.slice(relative.indexOf("?")))} && document.readyState === "complete"`);
}
async function click(selector) {
  const point = await value(`(() => { const e = document.querySelector(${JSON.stringify(selector)}); if (!e) return null;
    e.scrollIntoView({ block: "center", inline: "center" }); const r = e.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height }; })()`);
  ok(point && point.w > 0 && point.h > 0, `real mouse target ${selector} is visible (${point?.w}x${point?.h})`);
  const hit = await value(`(() => { const e = document.elementFromPoint(${point.x}, ${point.y});
    return e ? { tag: e.tagName, cls: e.getAttribute("class"), node: e.closest("[data-node-id]")?.dataset.nodeId ?? null } : null; })()`);
  console.log("INFO click " + selector + " at " + JSON.stringify(point) + " hits " + JSON.stringify(hit));
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: point.x, y: point.y, pointerType: "mouse" });
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x: point.x, y: point.y, button: "left", buttons: 1, clickCount: 1, pointerType: "mouse" });
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: point.x, y: point.y, button: "left", buttons: 0, clickCount: 1, pointerType: "mouse" });
  await sleep(180);
}
const vk = { ArrowDown: 40, ArrowUp: 38, ArrowRight: 39, ArrowLeft: 37, Enter: 13, Home: 36, End: 35 };
async function key(name) {
  const base = { key: name, code: name, windowsVirtualKeyCode: vk[name], nativeVirtualKeyCode: vk[name] };
  await send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...base });
  await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
  await sleep(150);
}
async function shot(name) {
  const result = await send("Page.captureScreenshot", { format: "png", fromSurface: true, captureBeyondViewport: false });
  const bytes = Buffer.from(result.data, "base64");
  const target = path.join(outDir, name);
  fs.writeFileSync(target, bytes);
  ok(bytes.length > 20480 && bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])),
    `screenshot ${name}: ${bytes.length} bytes PNG sha256=${crypto.createHash("sha256").update(bytes).digest("hex").slice(0, 16)}`);
  return { name, bytes: bytes.length, sha256: crypto.createHash("sha256").update(bytes).digest("hex") };
}
try {
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1050, deviceScaleFactor: 1, mobile: false });
  const cookie = await send("Network.setCookie", { name: cookieName, value: cookieValue, url: origin, path: "/" });
  ok(cookie.success === true, "Chromium session cookie installed for same-origin gateway");
  const shots = [];
  const base = `/runs/${runId}`;

  // A. Graph deep link, authoritative state, dependency edges, inspector, focus.
  await navigate(base + "?tab=flow.flow&view=graph&node=N_gate");
  const graph = await waitFor("graph with 9 nodes, 10 edges, Gate inspector", `(() => {
    const nodes = [...document.querySelectorAll(".flow-graph [data-node-id]")];
    const aside = document.querySelector("aside.flow-inspector");
    const heading = aside?.querySelector(".flow-inspector-head h3")?.textContent?.trim();
    if (nodes.length !== 9 || !aside || heading !== "Gate") return null;
    const norm = (e) => (e?.textContent ?? "").replace(/\\s+/g, " ").trim();
    const sections = {};
    for (const section of aside.querySelectorAll(".flow-inspector-section")) {
      const title = norm(section.querySelector("h4"));
      sections[title] = [...section.querySelectorAll("button")].map((b) => norm(b));
    }
    return {
      href: location.href, search: location.search,
      nodes: nodes.map((n) => ({ id: n.dataset.nodeId, label: n.getAttribute("aria-label"), pressed: n.getAttribute("aria-pressed"),
        status: norm(n.querySelector(".flow-node-status")) })),
      edges: [...document.querySelectorAll(".flow-graph [data-edge-from]")].map((e) => ({ from: e.dataset.edgeFrom,
        to: e.dataset.edgeTo, title: norm(e.querySelector("title")) })),
      svgLabel: document.querySelector(".flow-graph svg")?.getAttribute("aria-label"),
      inspector: {
        tag: aside.tagName, ariaLabel: aside.getAttribute("aria-label"), focused: document.activeElement === aside,
        heading, id: norm(aside.querySelector(".flow-inspector-id code")),
        facts: Object.fromEntries([...aside.querySelectorAll(".flow-facts > div")].map((d) => [norm(d.querySelector("dt")), norm(d.querySelector("dd"))])),
        dependencies: [...aside.querySelectorAll(".flow-inspector-section")].find((s) => norm(s.querySelector("h4")) === "依赖")?.querySelectorAll("code").length,
        dependencyCodes: [...([...aside.querySelectorAll(".flow-inspector-section")].find((s) => norm(s.querySelector("h4")) === "依赖")?.querySelectorAll("code") ?? [])].map((c) => norm(c)),
        dependentCodes: [...([...aside.querySelectorAll(".flow-inspector-section")].find((s) => norm(s.querySelector("h4")) === "被依赖")?.querySelectorAll("code") ?? [])].map((c) => norm(c)),
        sections,
      },
    };
  })()`);
  same(graph.nodes.map((n) => n.id).sort(), ["N_code","N_dec","N_end","N_eval","N_fix","N_gate","N_plan","N_review","N_start"], "graph renders exact 9 real fixture nodes");
  same(graph.edges.map((e) => e.title).sort(), expectedEdges.slice().sort(), "graph renders 10 real dependency edges with exact labels/conditions");
  same(graph.edges.map((e) => `${e.from}->${e.to}`).sort(), ["N_code->N_code","N_code->N_gate","N_dec->N_code","N_eval->N_end","N_fix->N_code","N_gate->N_review","N_plan->N_gate","N_review->N_dec","N_review->N_eval","N_start->N_plan"].sort(), "edge endpoints include self-loop/revise/fixed real graph topology");
  const gate = graph.nodes.find((n) => n.id === "N_gate");
  await sleep(500);
  same(gate.status, "状态：未记录", "fixture schema: node N_gate has no same-id state.tasks entry, so SVG honestly renders 未记录");
  ok(gate.label.includes("状态 未记录") && gate.pressed === "true", "N_gate aria-label/unknown state and deep-link selection");
  ok(graph.edges.filter((e) => e.from === gate.id || e.to === gate.id).length === 3, "N_gate has 3 incident edges from real graph (2 in, 1 out)");
  same(graph.inspector.ariaLabel, "流程检查器", "inspector landmark label");
  same(graph.inspector.tag, "ASIDE", "inspector is an aside (not graph)");
  same(graph.inspector.heading, "Gate", "deep-link inspector heading Gate");
  same(graph.inspector.id, "N_gate", "deep-link inspector canonical id N_gate");
  ok(graph.inspector.focused, "deep-link focus lands on inspector aside");
  same(graph.inspector.facts["权威状态"], "未记录", "inspector N_gate authoritative status honestly 未记录 (no same-id task)");
  same(graph.inspector.facts["类型原文"], "gate", "inspector raw node type gate");
  ok(Object.keys(graph.inspector.facts).includes("角色") && Object.keys(graph.inspector.facts).includes("所属任务项"), "inspector Gate fields include role and owning task");
  same(graph.inspector.dependencyCodes.sort(), ["N_code", "N_plan"], "inspector dependencies match incoming graph edges");
  same(graph.inspector.dependentCodes, ["N_review"], "inspector dependents match outgoing graph edge");
  ok(["依赖", "被依赖", "尝试记录", "审查 / 合并", "允许文件", "证据与时间线"].every((h) => Object.hasOwn(graph.inspector.sections, h)),
    "inspector renders all six evidence sections");
  console.log("INFO initial graph url=" + graph.href + " svgLabel=" + graph.svgLabel + " facts=" + JSON.stringify(graph.inspector.facts));
  shots.push(await shot("graph.png"));

  // B. Evidence intent: visible stable URL message, no navigation.
  const beforeEvidence = await value("({ href: location.href, history: history.length })");
  await click(".flow-evidence-jump");
  const evidence = await waitFor("visible evidence intent message", `(() => { const p = document.querySelector(".flow-jump-message");
    return p ? { text: p.textContent.replace(/\\s+/g, " ").trim(), role: p.getAttribute("role"), href: location.href,
      history: history.length, graph: !!document.querySelector(".flow-graph"), heading: document.querySelector(".flow-inspector-head h3")?.textContent?.trim() } : null; })()`);
  same(evidence.href, beforeEvidence.href, "evidence intent leaves browser URL unchanged");
  ok(evidence.history === beforeEvidence.history && evidence.graph && evidence.heading === "Gate", "evidence intent causes no navigation/route change");
  same(evidence.role, "status", "evidence intent message is a live status region");
  const match = evidence.text.match(/^已生成时间线定位意图：(\/runs\/[^\s。]+)。时间线模块尚未接入，本页保持当前流程视图，未执行页面跳转。$/);
  ok(match !== null, "evidence message is visible with exact unimplemented-timeline wording");
  const intent = new URL(match[1], origin);
  ok(intent.pathname === `/runs/${runId}` && intent.searchParams.get("tab") === "timeline" && intent.searchParams.get("view") === "timeline.evidence"
    && intent.searchParams.get("evidence") === "timeline" && intent.searchParams.get("node") === "N_gate", "evidence intent URL is stable timeline evidence deep link for N_gate");
  console.log("INFO evidence message=" + evidence.text);
  await value(`document.querySelector("aside.flow-inspector").scrollIntoView({ block: "start" })`);
  await sleep(220);
  shots.push(await shot("inspector.png"));

  // C. Real mouse selection + browser back/forward + refresh.
  await click('[data-node-id="N_review"]');
  const review = await waitFor("mouse selection N_review", `(() => {
    const u = new URL(location.href); if (u.searchParams.get("node") !== "N_review") return null;
    const aside = document.querySelector("aside.flow-inspector"); const heading = aside?.querySelector(".flow-inspector-head h3")?.textContent?.trim();
    const pressed = document.querySelector('[data-node-id="N_review"]')?.getAttribute("aria-pressed");
    if (heading !== "Review" || pressed !== "true") return null;
    return { node: u.searchParams.get("node"), heading, pressed, gatePressed: document.querySelector('[data-node-id="N_gate"]')?.getAttribute("aria-pressed"),
      id: aside.querySelector(".flow-inspector-id code")?.textContent?.trim() }; })()`);
  same(review, { node: "N_review", heading: "Review", pressed: "true", gatePressed: "false", id: "N_review" }, "real mouse click selects N_review and updates URL/inspector/pressed state");
  let history = await send("Page.getNavigationHistory");
  const reviewEntry = history.entries[history.currentIndex];
  const gateEntry = history.entries[history.currentIndex - 1];
  ok(reviewEntry.url.includes("node=N_review") && gateEntry.url.includes("node=N_gate"), "selection is a new browser history entry after N_gate");
  await send("Page.navigateToHistoryEntry", { entryId: gateEntry.id });
  const back = await waitFor("browser back restores Gate", `(() => { const u = new URL(location.href);
    const aside = document.querySelector("aside.flow-inspector"); const h = aside?.querySelector(".flow-inspector-head h3")?.textContent?.trim();
    return u.searchParams.get("node") === "N_gate" && h === "Gate" && document.querySelector('[data-node-id="N_gate"]')?.getAttribute("aria-pressed") === "true" ? h : null; })()`);
  same(back, "Gate", "browser Back restores node=N_gate and Gate inspector");
  history = await send("Page.getNavigationHistory");
  const forwardEntry = history.entries[history.currentIndex + 1];
  ok(forwardEntry?.url.includes("node=N_review"), "forward history entry is N_review");
  await send("Page.navigateToHistoryEntry", { entryId: forwardEntry.id });
  const forward = await waitFor("browser forward restores Review", `(() => { const u = new URL(location.href);
    const h = document.querySelector("aside.flow-inspector .flow-inspector-head h3")?.textContent?.trim();
    return u.searchParams.get("node") === "N_review" && h === "Review" && document.querySelector('[data-node-id="N_review"]')?.getAttribute("aria-pressed") === "true" ? h : null; })()`);
  same(forward, "Review", "browser Forward restores node=N_review and Review inspector");
  await send("Page.reload", { ignoreCache: true });
  const afterReload = await waitFor("graph refresh preserves selected Review", `(() => { const u = new URL(location.href);
    const h = document.querySelector("aside.flow-inspector .flow-inspector-head h3")?.textContent?.trim();
    return u.searchParams.get("node") === "N_review" && h === "Review" && document.querySelectorAll(".flow-graph [data-node-id]").length === 9 ? { node: u.searchParams.get("node"), heading: h, view: u.searchParams.get("view") } : null; })()`);
  same(afterReload, { node: "N_review", heading: "Review", view: "graph" }, "hard refresh preserves explicit graph view, node=N_review and inspector");

  // C2. The real running task keeps its own id T2.2 (N_gate is only its entry node in an attempt).
  // A task is not a graph node, so an explicit graph URL must safely fall back to tree.
  await send("Page.navigate", { url: origin + base + "?tab=flow.flow&view=graph&node=T2.2" });
  const runningTask = await waitFor("real state task T2.2 inspector with authoritative RUNNING", `(() => {
    const u = new URL(location.href); if (u.searchParams.get("view") !== "tree" || u.searchParams.get("node") !== "T2.2") return null;
    const aside = document.querySelector("aside.flow-inspector");
    const facts = Object.fromEntries([...(aside?.querySelectorAll(".flow-facts > div") ?? [])].map((d) => [
      (d.querySelector("dt")?.textContent ?? "").trim(), (d.querySelector("dd")?.textContent ?? "").replace(/\\s+/g, " ").trim()]));
    if (aside?.querySelector(".flow-inspector-id code")?.textContent?.trim() !== "T2.2" || facts["权威状态"] !== "运行中（RUNNING）") return null;
    return { id: "T2.2", facts, view: u.searchParams.get("view"), typeLabel: aside.querySelector(".flow-inspector-id span")?.textContent?.trim(), title: aside.querySelector(".flow-inspector-head h3")?.textContent?.trim() };
  })()`);
  console.log("INFO real running task inspector view=" + runningTask.view + " typeLabel=" + runningTask.typeLabel + " title=" + runningTask.title + " facts=" + JSON.stringify(runningTask.facts));
  ok(runningTask.facts["所属任务项"] === "T2.2" && runningTask.typeLabel === "任务项 · coding",
    "real state.tasks[T2.2] inspector reports 权威状态=运行中（RUNNING）, 所属任务项=T2.2, typeLabel=任务项 · coding");

  // D. Explicit tree survives hard refresh with graph-node inspector.
  const treeExpr = `(() => {
    const u = new URL(location.href); if (u.searchParams.get("view") !== "tree" || u.searchParams.get("node") !== "N_gate") return null;
    const root = document.querySelector('[role="tree"]'); const aside = document.querySelector("aside.flow-inspector");
    if (!root || aside?.querySelector(".flow-inspector-head h3")?.textContent?.trim() !== "Gate") return null;
    const norm = (e) => (e?.textContent ?? "").replace(/\\s+/g, " ").trim();
    return { ariaLabel: root.getAttribute("aria-label"), className: root.className, graphNodes: document.querySelectorAll(".flow-graph [data-node-id]").length,
      heading: norm(aside.querySelector(".flow-inspector-head h3")), focused: document.activeElement === aside,
      rows: [...root.querySelectorAll('[role="treeitem"]')].map((row) => ({ id: row.dataset.treeId, level: row.getAttribute("aria-level"),
        expanded: row.getAttribute("aria-expanded"), selected: row.getAttribute("aria-selected"), tabIndex: row.tabIndex, text: norm(row) })) }; })()`;
  await navigate(base + "?tab=flow.flow&view=tree&node=N_gate");
  const tree = await waitFor("explicit tree view with Gate inspector", treeExpr);
  same(tree.ariaLabel, "运行流程结构化树", "tree exposes ARIA role=tree with exact label");
  ok(tree.className.includes("flow-tree-root") && tree.graphNodes === 0, "tree replaces graph (0 SVG node buttons)");
  same(tree.heading, "Gate", "explicit view=tree keeps Gate graph-node inspector");
  ok(tree.focused, "tree deep link focuses inspector");
  ok(tree.rows.length >= 4 && tree.rows[0].id === "group:tasks" && tree.rows[0].level === "1" && tree.rows[0].expanded === "true",
    `tree renders ${tree.rows.length} visible real items, root expanded, levels=${tree.rows.map((r) => r.level).join("/")}`);
  ok(tree.rows.filter((r) => r.tabIndex === 0).length === 1 && tree.rows.every((r) => r.selected !== "true"),
    `one roving tab stop; no tree row is selected while inspector shows node N_gate (selected=true count=${tree.rows.filter((r) => r.selected === "true").length}, tabStops=${tree.rows.filter((r) => r.tabIndex === 0).length})`);
  await send("Page.reload", { ignoreCache: true });
  const treeReload = await waitFor("hard refresh preserves explicit tree", treeExpr);
  same({ heading: treeReload.heading, graphNodes: treeReload.graphNodes, rows: treeReload.rows.map((r) => r.id) },
    { heading: "Gate", graphNodes: 0, rows: tree.rows.map((r) => r.id) }, "hard refresh stays tree with same expanded rows and Gate inspector");
  shots.push(await shot("tree.png"));

  // E. Real keyboard events on role=tree.
  const rows = treeReload.rows;
  const root = rows[0];
  const phase = rows[1];
  const firstTask = rows[2];
  const ticketRow = rows.find((r) => r.id.startsWith("ticket:"));
  ok(root.id === "group:tasks" && root.expanded === "true" && root.level === "1" && phase.level === "2" && firstTask.level === "3",
    `fixture tree order: root=${root.id}, first child=${phase.id}, first task=${firstTask.id}`);
  ok(ticketRow?.level === "2" && ticketRow.selected === "false", `ticket row is selectable and keyboard-blue, not preselected: ${ticketRow?.id}`);
  const focusTree = (id) => value(`(() => { const row = document.querySelector('[data-tree-id="' + ${JSON.stringify(id)} + '"]');
    row?.focus(); return { id: document.activeElement?.dataset?.treeId ?? null, role: document.activeElement?.getAttribute("role") ?? null }; })()`);
  same(await focusTree(root.id), { id: root.id, role: "treeitem" }, "root branch focused as treeitem");
  const activeTree = () => value(`(() => { const e = document.activeElement; return e?.getAttribute("role") === "treeitem" ? {
    id: e.dataset.treeId, expanded: e.getAttribute("aria-expanded"), level: e.getAttribute("aria-level") } : null; })()`);
  const expandedRows = () => value(`document.querySelectorAll('[role="tree"] [role="treeitem"]').length`);
  const countExpanded = await expandedRows();
  await key("ArrowLeft");
  let active = await activeTree();
  const countCollapsed = await expandedRows();
  ok(active.id === root.id && active.expanded === "false" && countCollapsed < countExpanded,
    `ArrowLeft collapses root (${countExpanded} -> ${countCollapsed} visible rows), focus stays on ${active.id}`);
  await key("ArrowRight");
  active = await activeTree();
  same({ id: active.id, expanded: active.expanded, count: await expandedRows() },
    { id: root.id, expanded: "true", count: countExpanded }, "ArrowRight expands collapsed root, restores descendants and keeps focus");
  await key("ArrowRight");
  same((await activeTree()).id, phase.id, "ArrowRight on expanded root moves focus to first child phase");
  await key("ArrowDown");
  same((await activeTree()).id, firstTask.id, "ArrowDown moves from phase to first task");
  await key("ArrowLeft");
  same((await activeTree()).id, phase.id, "ArrowLeft from task leaf moves focus to parent phase");
  await key("ArrowLeft");
  active = await activeTree();
  const nestedCollapsed = await expandedRows();
  ok(active.id === phase.id && active.expanded === "false" && nestedCollapsed < countExpanded,
    `ArrowLeft collapses nested phase (${countExpanded} -> ${nestedCollapsed} visible rows)`);
  await key("ArrowRight");
  active = await activeTree();
  same({ id: active.id, expanded: active.expanded, count: await expandedRows() },
    { id: phase.id, expanded: "true", count: countExpanded }, "ArrowRight re-expands nested phase");
  // Re-enter the tree from its root using only ArrowDown until the first real ticket.
  same((await focusTree(root.id)).id, root.id, "refocus root before traversing to selectable ticket");
  let steps = 0;
  while ((await activeTree()).id !== ticketRow.id && steps < rows.length) {
    await key("ArrowDown");
    steps += 1;
  }
  same({ id: (await activeTree()).id, steps }, { id: ticketRow.id, steps: rows.indexOf(ticketRow) }, "ArrowDown walks depth-first to real ticket leaf");
  await key("Enter");
  const selected = await waitFor("Enter selects ticket and updates inspector", `(() => { const u = new URL(location.href);
    if (u.searchParams.get("node") !== ${JSON.stringify(ticketRow.id)} || u.searchParams.get("view") !== "tree") return null;
    const aside = document.querySelector("aside.flow-inspector"); const heading = aside?.querySelector(".flow-inspector-head h3")?.textContent?.trim();
    if (!heading || heading === "Gate") return null;
    const row = document.querySelector('[role="tree"] [aria-selected="true"]');
    return { node: u.searchParams.get("node"), heading, id: aside.querySelector(".flow-inspector-id code")?.textContent?.trim(),
      typeLabel: aside.querySelector(".flow-inspector-id span")?.textContent?.trim(), selectedId: row?.dataset.treeId, text: aside.textContent }; })()`);
  same([selected.node, selected.selectedId], [ticketRow.id, ticketRow.id], "Enter selects ticket in tree and URL");
  await sleep(500);
  const settled = await value(`(() => { const aside = document.querySelector("aside.flow-inspector"); const row = document.querySelector('[role="tree"] [aria-selected="true"]');
    return { node: new URL(location.href).searchParams.get("node"), heading: aside?.querySelector(".flow-inspector-head h3")?.textContent?.trim(),
      id: aside?.querySelector(".flow-inspector-id code")?.textContent?.trim(), typeLabel: aside?.querySelector(".flow-inspector-id span")?.textContent?.trim(),
      selectedId: row?.dataset.treeId }; })()`);
  console.log("INFO Enter selection immediate=" + JSON.stringify(selected) + " settled=" + JSON.stringify(settled));
  ok(settled.heading !== "Gate" && settled.typeLabel.startsWith("票") && settled.id === settled.node.replace(/^ticket:/, "") && settled.selectedId === ticketRow.id,
    `inspector updates to selected ticket typeLabel=${settled.typeLabel} heading=${settled.heading} id=${settled.id}`);
  console.log("INFO tree keyboard: rows=" + countExpanded + "->" + countCollapsed + "->" + nestedCollapsed + "->" + (await expandedRows()) + "; ticket=" + selected.node + "; heading=" + selected.heading + "; inspectorId=" + selected.id);

  // F. Missing node never falls back silently.
  await navigate(base + "?tab=flow.flow&view=graph&node=ghost");
  const missing = await waitFor("explicit missing ghost inspector", `(() => { const u = new URL(location.href);
    const box = document.querySelector(".flow-inspector-missing"); const nodeCount = document.querySelectorAll(".flow-graph [data-node-id]").length;
    if (!box || nodeCount !== 9) return null;
    return { node: u.searchParams.get("node"), role: box.getAttribute("role"), heading: box.querySelector("h3")?.textContent?.trim(),
      text: box.textContent.replace(/\\s+/g, " ").trim(), pressed: document.querySelectorAll('[data-node-id][aria-pressed="true"]').length,
      treeSelected: document.querySelectorAll('[role="treeitem"][aria-selected="true"]').length, graphNodes: nodeCount }; })()`);
  same([missing.node, missing.role, missing.heading], ["ghost", "status", "未找到节点"], "node=ghost shows explicit role=status not-found inspector while keeping URL");
  ok(missing.text.includes("ghost") && missing.text.includes("不会静默改选"), "missing message names requested ghost and promises no silent substitution");
  ok(missing.pressed === 0 && missing.treeSelected === 0 && missing.graphNodes === 9, "missing node leaves 0 selected nodes/items and still renders all 9 graph nodes");

  // G. Temp-fixture-only schema mapping: when state contains task id N_gate=RUNNING, graph+inspector turn RUNNING.
  const stateFile = path.join(process.env.T100_RUN_DIR, "state.json");
  const state = JSON.parse(fs.readFileSync(stateFile, "utf8"));
  const runningSeed = state.tasks.find((task) => task.id === "T2.2" && task.status === "RUNNING");
  ok(runningSeed !== undefined, "temp state.json contains real RUNNING task T2.2 before mapping probe");
  fs.writeFileSync(stateFile, JSON.stringify({ ...state, tasks: [...state.tasks, { ...runningSeed, id: "N_gate" }] }, null, 2), "utf8");
  await navigate(base + "?tab=flow.flow&view=graph&node=N_gate");
  const known = await waitFor("N_gate graph+inspector known RUNNING after temp state mapping", `(() => {
    const n = document.querySelector('.flow-graph [data-node-id="N_gate"]'); const aside = document.querySelector("aside.flow-inspector");
    const status = (n?.querySelector(".flow-node-status")?.textContent ?? "").trim();
    const authority = (aside?.querySelector(".flow-facts dt")?.nextElementSibling?.textContent ?? "").trim();
    if (status !== "状态：运行中（RUNNING）" || authority !== "运行中（RUNNING）") return null;
    return { status, authority, label: n.getAttribute("aria-label"), pressed: n.getAttribute("aria-pressed"), heading: aside.querySelector(".flow-inspector-head h3")?.textContent?.trim() };
  })()`);
  ok(known.label.includes("状态 运行中（RUNNING）") && known.pressed === "true", "known N_gate SVG aria-label/status and inspector both report RUNNING");
  shots.push(await shot("graph-running.png"));
  console.log("INFO mapped running graph status=" + known.status + " authority=" + known.authority);

  ok(new Set(shots.map((s) => s.sha256)).size === shots.length && shots.length === 4, "four distinct evidence screenshots produced");
  console.log("BROWSER_SUMMARY=" + JSON.stringify({ shots, baselineGateStatus: gate.status, baselineGateFacts: graph.inspector.facts,
    runningTask: { id: runningTask.id, title: runningTask.title, authority: runningTask.facts["权威状态"] }, knownRunning: known,
    graphNodes: graph.nodes.length, edges: graph.edges.length, evidence: evidence.text,
    review, back, forward, afterReload, treeRows: tree.rows.length, collapsedRows: countCollapsed, selected: selected.node,
    missing: { heading: missing.heading, pressed: missing.pressed, graphNodes: missing.graphNodes } }));
} catch (error) {
  console.error("BROWSER_FAIL: " + (error?.stack ?? error));
  process.exitCode = 1;
} finally {
  try { ws.close(); } catch {}
}
"""


def run_browser(gateway: Gateway, cookie: str, out_dir: Path, temp: Path, run_dir: Path) -> dict:
    import socket

    log("[C] real Chromium via CDP against built UI + same-origin gateway + real app-service")
    chrome = find_chrome()
    profile = temp / "chrome-profile"
    profile.mkdir(parents=True, exist_ok=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    launch_chrome(chrome, profile, port)
    try:
        targets = wait_devtools(port)
        ws_url = targets[0]["webSocketDebuggerUrl"].replace("localhost", "127.0.0.1")
        driver = out_dir / "browser-driver.mjs"
        driver.write_text(BROWSER_JS, encoding="utf-8")
        env = {**os.environ, "T100_DEVTOOLS_WS": ws_url, "T100_RUN_DIR": str(run_dir)}
        proc = subprocess.run(
            [NODE, str(driver), gateway.origin, RUN_ID, *cookie.split("=", 1), str(out_dir)],
            env=env,
            cwd=str(UI),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=150,
        )
        if proc.stdout:
            log(proc.stdout.rstrip())
        if proc.stderr:
            log(proc.stderr.rstrip())
        if proc.returncode != 0:
            counts: dict[str, int] = {}
            for hit in gateway.hits:
                key = f"{hit['method']} {hit['path'].replace(RUN_ID, ':id')} -> {hit['status']}"
                counts[key] = counts.get(key, 0) + 1
            log(
                "gateway hits at failure (count method endpoint -> status): "
                + json.dumps(counts, ensure_ascii=False)
            )
        assert proc.returncode == 0, f"Chromium acceptance failed (driver exit {proc.returncode})"
        line = next((x for x in proc.stdout.splitlines() if x.startswith("BROWSER_SUMMARY=")), None)
        assert line, "browser driver produced no summary"
        summary = json.loads(line.split("=", 1)[1])
    finally:
        stop_chrome(profile)
    api_hits = [
        h for h in gateway.hits if h["method"] == "GET" and h["path"].startswith("/api/runs/")
    ]
    asset_hits = [
        h for h in gateway.hits if h["method"] == "GET" and h["path"].startswith("/assets/")
    ]
    assert any(h["status"] == 200 for h in api_hits), (
        f"browser made no successful real API read: {gateway.hits}"
    )
    assert any(h["status"] == 200 and h["path"].endswith(".js") for h in asset_hits), (
        f"browser did not load built assets: {gateway.hits}"
    )
    unique_hits = sorted({(h["method"], h["path"], h["status"]) for h in gateway.hits})
    log(
        f"gateway observed {len(gateway.hits)} proxied requests, {len(api_hits)} GET /api/runs/*; asset loads={len(asset_hits)}"
    )
    for method, path, status in unique_hits:
        log(f"  gateway {method} {path} -> {status}")
    log(
        "PASS Chromium/CDP: graph, inspector, evidence intent, history, refresh, tree keyboard, missing node, mapped RUNNING; 4 screenshots written"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-build", action="store_true", help="skip npm build (already freshly built)"
    )
    parser.add_argument(
        "--skip-unit",
        action="store_true",
        help="developer diagnostics only; final gate runs focused tests",
    )
    parser.add_argument(
        "--out", default=str(CTX), help="evidence directory for browser PNGs and driver"
    )
    parser.add_argument(
        "--keep-temp", action="store_true", help="keep generated temp fixture/profile for debugging"
    )
    args = parser.parse_args()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix="ticket100c-"))
    service = None
    gateway = None
    fixture_created = False
    try:
        if not args.skip_build:
            log("[0] npm --prefix src/ui run build")
            run([NPM, "--prefix", str(UI), "run", "build"], timeout=180)
            assert (DIST / "index.html").is_file()
            log(f"PASS build: {DIST / 'index.html'}")
        if not args.skip_unit:
            check_unit()
        fixture = make_fixture(temp)
        fixture_created = True
        run_dir = Path(fixture["dir"])
        service, address = start_service(fixture["runsDir"])
        cookie = obtain_cookie(address)
        check_layout_http(address, cookie, run_dir)
        gateway = Gateway(address, fixture["id"], DIST)
        gateway.start()
        log(f"gateway: {gateway.origin} -> {address['origin']} (shell only GET /runs/:id)")
        summary = run_browser(gateway, cookie, out_dir, temp, run_dir)
        log(
            "SUMMARY="
            + json.dumps(
                {
                    "unit": "12 passed / 1 file",
                    "http": [
                        "GET layout 200",
                        "PUT valid 204 persisted",
                        "PUT invalid zoom=0 4xx unchanged",
                        "PUT sealed 4xx unchanged",
                        "PUT corrupt manifest 5xx unchanged",
                    ],
                    "screenshots": summary["shots"],
                },
                ensure_ascii=False,
            )
        )
        log("TICKET_100C_ALL_GREEN")
        return 0
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        stop_service(service)
        if gateway is not None:
            gateway.close()
        if fixture_created and not args.keep_temp:
            shutil.rmtree(fixture["runsDir"], ignore_errors=True)
        if not args.keep_temp:
            shutil.rmtree(temp, ignore_errors=True)
        else:
            log(f"kept temp: {temp}")


if __name__ == "__main__":
    sys.exit(main())
