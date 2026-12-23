#!/usr/bin/env python3
"""Independent D-098 verification for ticket 106 (shell hardening).

No arguments. Builds an isolated production UI bundle in .se/ctx/106-verify/,
starts the real loopback app-service against temporary runs, launches real
headless Chromium over CDP, and asserts the observable acceptance behaviour:

  1. real GET /api/capabilities reports active run:read/control/layout:write and
     inactive run:start/run:resume with their reasons;
  2. the real shell hides disabled entries and shows why via live capability
     refresh/withdrawal (real HTTP for baseline, CDP Fetch override for changes);
  3. FlowView is read-only without run:layout:write and blocks layout writes,
     while a normally granted run still drags and saves through a real PUT;
  4. InterventionsView disables editing/submission without run:control (both
     inside the real shell and as the real component bundled with the
     production capability context), while enabled control stays operable;
  5. CommandPalette traps Tab/Shift+Tab and restores focus on Escape;
  6. the production ErrorBoundary withholds paths, URLs, tokens, stacks and
     oversized messages while preserving short deliberate messages.

Prints ``TICKET106 PASS`` and exits 0 on success; exits non-zero on any failure.
All generated artifacts stay under .se/ctx/106-verify/.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / ".se" / "ctx" / "106-verify"
DIST = WORK / "dist"
HARNESS_SRC = WORK / "harness"
RUNS = WORK / "runs"
USER_DATA = WORK / "user-data"
SHOTS = WORK / "screenshots"

UI = ROOT / "src" / "ui"
NODE = shutil.which("node") or "node"
ESBUILD = UI / "node_modules" / "@esbuild" / "win32-x64" / "esbuild.exe"

PROBE_DETAIL_LAYOUT = "验收受控事实：布局写能力已关闭。"
PROBE_DETAIL_CONTROL = "验收受控事实：控制队列能力已关闭。"
PROBE_DETAIL_SETTINGS = "验收受控事实：设置存储已关闭。"
ERROR_FALLBACK = "页面遇到未预期的问题。请重新加载后继续；已保存的记录不受影响。"

CHECKS: list[dict[str, Any]] = []

try:  # keep redirected evidence logs UTF-8 even on Windows PowerShell pipelines
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def log(message: str) -> None:
    print(f"[ticket106] {message}", flush=True)


def check(condition: Any, name: str, detail: Any = None) -> None:
    if not condition:
        suffix = "" if detail is None else f" | {detail!r}"
        raise AssertionError(f"{name}{suffix}")
    CHECKS.append({"name": name, "detail": detail})
    rendered = ""
    if detail is not None:
        text = (
            detail
            if isinstance(detail, str)
            else json.dumps(detail, ensure_ascii=False, default=str)
        )
        rendered = f" :: {text[:600]}"
    log(f"PASS {name}{rendered}")


def run_command(
    args: list[str], *, cwd: Path, env: dict[str, str] | None = None, timeout: int = 240
) -> None:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    completed = subprocess.run(
        args,
        cwd=str(cwd),
        env=merged,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if completed.returncode != 0:
        tail = (completed.stdout or "")[-4000:]
        raise RuntimeError(f"command failed ({completed.returncode}): {' '.join(args)}\n{tail}")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, value: Any) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2))


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Fixtures, isolated production UI build, and real component harnesses
# ---------------------------------------------------------------------------


def make_run(run_id: str, layout_nodes: dict[str, dict[str, int]]) -> Path:
    run = RUNS / run_id
    manifest = {
        "idea": f"ticket106 独立验收合成夹具 {run_id}",
        "created_at": "2026-12-23T01:00:00.000Z",
        "project_path": "C:/synthetic/ticket-106",
        "sealed_at": None,
    }
    state = {
        "run_id": run_id,
        "seq": 7,
        "status": "paused",
        "project_path": "C:/synthetic/ticket-106",
        "created_at": "2026-12-23T01:00:00.000Z",
        "updated_at": "2026-12-23T04:00:00.000Z",
        "tasks": [],
        "tickets": [],
        "running": [],
        "queue": [],
        "quarantine": [],
    }
    graph = {
        "workflow": {
            "version": 1,
            "nodes": [
                {"id": "N_one", "type": "execute", "label": "合成节点 One"},
                {"id": "N_two", "type": "gate", "label": "合成节点 Two"},
            ],
            "edges": [{"from": "N_one", "to": "N_two"}],
            "playbooks": {},
        },
        "tasks": [],
    }
    layout = {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": layout_nodes}
    events = [
        {
            "seq": 1,
            "event": "run_started",
            "run_id": run_id,
            "ts": "2026-12-23T01:00:01.000Z",
        }
    ]
    write_json(run / "manifest.json", manifest)
    write_json(run / "state.json", state)
    write_json(run / "graph.json", graph)
    write_json(run / "layout.json", layout)
    write_text(
        run / "events.jsonl",
        "\n".join(json.dumps(item, ensure_ascii=False) for item in events) + "\n",
    )
    return run


def prepare_fixtures() -> None:
    for directory in (RUNS, USER_DATA, SHOTS, HARNESS_SRC):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)
    make_run("run-106-editable", {"N_one": {"x": 140, "y": 160}, "N_two": {"x": 460, "y": 160}})
    make_run("run-106-flow", {"N_one": {"x": 140, "y": 160}, "N_two": {"x": 460, "y": 160}})
    make_run("run-106-control", {"N_one": {"x": 140, "y": 160}, "N_two": {"x": 460, "y": 160}})


def build_ui_dist() -> None:
    shutil.rmtree(DIST, ignore_errors=True)
    DIST.mkdir(parents=True, exist_ok=True)
    vite = UI / "node_modules" / "vite" / "bin" / "vite.js"
    run_command(
        [NODE, str(vite), "build", "--outDir", str(DIST), "--emptyOutDir", "--logLevel", "warn"],
        cwd=UI,
    )
    index = DIST / "index.html"
    check(
        index.is_file() and any((DIST / "assets").glob("*.js")),
        "isolated production Vite build created index.html and JS bundle",
        str(DIST),
    )
    modules = list((DIST / "assets").glob("*.js"))
    # The lazy-loaded shell views are separate chunks in the production build.
    check(len(modules) >= 1, "production build emitted shell assets", {"js_files": len(modules)})
    log(
        f"dist index={sha256_bytes(index.read_bytes())[:16]} assets={len(list((DIST / 'assets').glob('*')))}"
    )


def build_harnesses() -> None:
    interventions_src = HARNESS_SRC / "interventions-harness.tsx"
    error_src = HARNESS_SRC / "error-harness.tsx"
    abs_interventions = (
        UI / "src" / "modules" / "interventions" / "InterventionsView.tsx"
    ).as_posix()
    abs_registry = (UI / "src" / "core" / "registry" / "index.ts").as_posix()
    abs_error = (UI / "src" / "app" / "ErrorBoundary.tsx").as_posix()

    write_text(
        interventions_src,
        "\n".join(
            [
                'import { createRoot } from "react-dom/client";',
                f"import InterventionsView from {json.dumps(abs_interventions)};",
                f"import {{ createCapabilityContext }} from {json.dumps(abs_registry)};",
                "const params = new URLSearchParams(window.location.search);",
                'const controlOn = params.get("control") === "1";',
                f"const deniedDetail = {json.dumps(PROBE_DETAIL_CONTROL, ensure_ascii=False)};",
                'const facts = [{ id: "run:read", label: "运行读取", active: true, detail: "本机只读运行快照接口可用。" }, { id: "run:control", label: "人工控制", active: controlOn, detail: controlOn ? "本机控制队列接口可用。" : deniedDetail }];',
                'const active = controlOn ? ["run:read", "run:control"] : ["run:read"];',
                "const capabilities = createCapabilityContext(active, facts);",
                "const context = { capabilities };",
                'createRoot(document.getElementById("root")!).render(<InterventionsView context={context} runId="run-106-control" />);',
                "",
            ]
        ),
    )

    cases = [
        {"name": "path", "message": "无法读取 C:\\Users\\someone\\secret.json 的配置"},
        {"name": "url", "message": "请求 http://127.0.0.1:4586/api?token=abc123 失败"},
        {"name": "token", "message": "上游返回 token=abc123，请重试"},
        {"name": "stack", "message": "Error: boom at run (bundle.js:10:5)"},
        {"name": "oversized", "message": "长" * 170},
        {"name": "benign", "message": "模块响应超时"},
        {"name": "control", "message": "坏消息\n\r\u0000 尾部"},
    ]
    error_lines = [
        'import { createRoot } from "react-dom/client";',
        f"import {{ ErrorBoundary }} from {json.dumps(abs_error)};",
        f"const cases = {json.dumps(cases, ensure_ascii=False)};",
        "function Thrower({ message }: { message: string }): JSX.Element { throw new Error(message); }",
        "function App(): JSX.Element {",
        "  return <div>{cases.map((item) => <section key={item.name} data-case={item.name}><ErrorBoundary><Thrower message={item.message} /></ErrorBoundary></section>)}</div>;",
        "}",
        'createRoot(document.getElementById("root")!).render(<App />);',
        "",
    ]
    write_text(error_src, "\n".join(error_lines))

    common = [
        str(ESBUILD),
        "--bundle",
        "--format=esm",
        "--jsx=automatic",
        '--define:process.env.NODE_ENV="production"',
        "--log-level=warning",
    ]
    esbuild_env = {"NODE_PATH": str(UI / "node_modules")}
    run_command(
        common + [str(error_src), f"--outfile={DIST / 'harness-error.js'}"],
        cwd=ROOT,
        env=esbuild_env,
    )
    run_command(
        common + [str(interventions_src), f"--outfile={DIST / 'harness-interventions.js'}"],
        cwd=ROOT,
        env=esbuild_env,
    )

    for name, script, title, with_css in [
        ("error", "harness-error.js", "T106 error boundary harness", False),
        ("interventions", "harness-interventions.js", "T106 interventions harness", True),
    ]:
        css_link = (
            f'<link rel="stylesheet" href="/{name}.css">'
            if with_css and (DIST / f"{name}.css").is_file()
            else ""
        )
        html = "\n".join(
            [
                "<!doctype html>",
                '<html lang="zh-CN"><head><meta charset="utf-8">',
                f"<title>{title}</title>",
                css_link,
                "</head><body>",
                '<div id="root"></div>',
                f'<script type="module" src="/{script}"></script>',
                "</body></html>",
                "",
            ]
        )
        write_text(DIST / f"harness-{name}.html", html)
        check(
            (DIST / script).is_file() and (DIST / script).stat().st_size > 1000,
            f"real component harness bundle built: {script}",
        )
    css_note = "with CSS" if (DIST / "interventions.css").is_file() else "JS bundle"
    log(f"interventions harness {css_note}; error harness bundled against production ErrorBoundary")


# ---------------------------------------------------------------------------
# Real app-service process and direct loopback HTTP helpers
# ---------------------------------------------------------------------------


SERVICE_JS = r"""
import { createAppService } from "./src/ui/server/app-service.ts";
const service = createAppService({
  appInfo: { name: "SE ticket106 independent verifier", version: "0.0.0", platform: process.platform },
  runsDir: process.env.T106_RUNS_DIR,
  assetsDir: process.env.T106_ASSETS_DIR,
  userDataDir: process.env.T106_USER_DATA_DIR,
  secureCookies: false,
});
const address = await service.start();
process.stdout.write("TICKET106_SERVICE=" + JSON.stringify(address) + "\n");
const stop = async () => { try { await service.close(); } finally { process.exit(0); } };
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
"""


def raw_http(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, list[tuple[str, str]], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        data = response.read()
        return response.status, list(response.getheaders()), data
    finally:
        conn.close()


class AppService:
    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.address: dict[str, Any] | None = None
        self.origin = ""
        self.port = 0
        self.cookie_name = ""
        self.cookie_value = ""
        self.stderr_path = WORK / "app-service.stderr.log"

    def start(self) -> None:
        env = os.environ.copy()
        env.update(
            {
                "T106_RUNS_DIR": str(RUNS),
                "T106_ASSETS_DIR": str(DIST),
                "T106_USER_DATA_DIR": str(USER_DATA),
            }
        )
        with self.stderr_path.open("wb") as stderr:
            self.proc = subprocess.Popen(
                [NODE, "--input-type=module", "-e", SERVICE_JS],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=stderr,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            assert self.proc.stdout is not None
            line = self.proc.stdout.readline()
        if not line.startswith("TICKET106_SERVICE="):
            tail = self.stderr_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise RuntimeError(f"app-service failed to start: {line!r}\n{tail}")
        self.address = json.loads(line[len("TICKET106_SERVICE=") :])
        self.origin = str(self.address["origin"])
        self.port = int(self.address["port"])
        parsed = urllib.parse.urlsplit(str(self.address["bootstrapUrl"]))
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        status, headers, _ = raw_http(self.port, "GET", path)
        cookies = [value for key, value in headers if key.lower() == "set-cookie"]
        check(
            status == 303 and bool(cookies),
            "real app-service bootstrap issues same-origin session cookie",
            status,
        )
        raw = cookies[0].split(";", 1)[0]
        self.cookie_name, self.cookie_value = raw.split("=", 1)
        log(f"app-service origin={self.origin} pid={self.proc.pid}")

    def close(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.proc.stdout.close()
        self.proc = None


# ---------------------------------------------------------------------------
# Threaded real Chromium CDP client with Fetch override + Network observation
# ---------------------------------------------------------------------------


def find_browser() -> str:
    candidates = [
        os.environ.get("PROGRAMFILES", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("LOCALAPPDATA", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome") or "",
        shutil.which("chromium") or "",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("no local Chromium executable found")


class WebSocket:
    """Minimal blocking RFC 6455 client for CDP (stdlib only, localhost ws://)."""

    _GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    def __init__(self, url: str, *, timeout: float = 20.0) -> None:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "ws" or not parsed.hostname:
            raise ValueError(f"unsupported WebSocket URL: {url}")
        sock = socket.create_connection((parsed.hostname, parsed.port or 80), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = sock
        self._buffer = bytearray()
        self._send_lock = threading.Lock()
        self._closed = False
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parsed.netloc}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        while b"\r\n\r\n" not in self._buffer:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket handshake closed before response")
            self._buffer.extend(chunk)
        head, _, rest = bytes(self._buffer).partition(b"\r\n\r\n")
        self._buffer = bytearray(rest)
        lines = head.decode("iso-8859-1").split("\r\n")
        if not lines or lines[0].split(" ", 2)[1:2] != ["101"]:
            raise ConnectionError(f"WebSocket upgrade rejected: {lines[0] if lines else ''}")
        headers = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(
            hashlib.sha1((key + self._GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            raise ConnectionError("WebSocket handshake returned invalid Sec-WebSocket-Accept")
        sock.settimeout(None)

    def _read_exact(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = self.sock.recv(max(65536, size - len(self._buffer)))
            if not chunk:
                raise ConnectionError("WebSocket connection closed")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        with self._send_lock:
            self.sock.sendall(bytes(header) + masked)

    def send(self, message: str) -> None:
        self._send_frame(0x1, message.encode("utf-8"))

    def recv(self) -> str:
        fragments: list[bytes] = []
        text = False
        while True:
            first, second = self._read_exact(2)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 0x8:
                raise ConnectionError("WebSocket closed by peer")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                fragments = [payload]
                text = opcode == 0x1
            elif opcode == 0x0:
                fragments.append(payload)
            else:
                raise ConnectionError(f"WebSocket received unsupported opcode {opcode}")
            if fin:
                if not text:
                    raise ConnectionError("WebSocket received unexpected binary message")
                return b"".join(fragments).decode("utf-8")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._send_frame(0x8, struct.pack("!H", 1000))
        except Exception:
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        self.sock.close()


class CDP:
    def __init__(self, ws_url: str, origin: str) -> None:
        self.ws = WebSocket(ws_url, timeout=20)
        self.origin = origin
        self.next_id = 0
        self.lock = threading.Lock()
        self.pending: dict[int, dict[str, Any]] = {}
        self.send_lock = threading.Lock()
        self.closed = False
        self.reader_error: Exception | None = None
        self.override: list[dict[str, Any]] | None = None
        self.cap_requests: list[dict[str, Any]] = []
        self.put_requests: list[dict[str, Any]] = []
        self.fulfilled: list[dict[str, Any]] = []
        self.console_errors: list[str] = []
        self.events_seen: dict[str, int] = {}
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.reader.start()

    def _allocate(self) -> int:
        with self.lock:
            self.next_id += 1
            return self.next_id

    def _raw_send(self, message: dict[str, Any]) -> None:
        with self.send_lock:
            self.ws.send(json.dumps(message))

    def _fire(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._raw_send({"id": self._allocate(), "method": method, "params": params or {}})

    def _read_loop(self) -> None:
        try:
            while True:
                raw = self.ws.recv()
                message = json.loads(raw)
                if "id" in message:
                    with self.lock:
                        slot = self.pending.pop(message["id"], None)
                    if slot is not None:
                        slot["response"] = message
                        slot["event"].set()
                    # Responses to fire-and-forget commands (Fetch continue/fulfill) are ignored.
                    continue
                self._handle_event(message)
        except Exception as exc:  # reader shutdown after ws.close() lands here
            if not self.closed:
                self.reader_error = exc
                with self.lock:
                    waiting = list(self.pending.values())
                    self.pending.clear()
                for slot in waiting:
                    slot["response"] = {"error": {"message": f"CDP reader failed: {exc!r}"}}
                    slot["event"].set()

    def _handle_event(self, message: dict[str, Any]) -> None:
        method = str(message.get("method", ""))
        params = message.get("params", {})
        self.events_seen[method] = self.events_seen.get(method, 0) + 1
        if method == "Network.requestWillBeSent":
            request = params.get("request", {})
            url = str(request.get("url", ""))
            parsed = urllib.parse.urlsplit(url)
            if parsed.path == "/api/capabilities" and request.get("method") == "GET":
                self.cap_requests.append({"url": url, "method": "GET", "ts": time.time()})
            if request.get("method") == "PUT" and parsed.path.endswith("/layout"):
                self.put_requests.append(
                    {
                        "url": url,
                        "method": "PUT",
                        "postData": request.get("postData"),
                        "ts": time.time(),
                    }
                )
        elif method == "Fetch.requestPaused":
            request_id = params.get("requestId")
            request = params.get("request", {})
            url = str(request.get("url", ""))
            parsed = urllib.parse.urlsplit(url)
            try:
                if (
                    self.override is not None
                    and parsed.path == "/api/capabilities"
                    and request.get("method") == "GET"
                ):
                    payload = json.dumps(
                        {"ok": True, "data": {"items": self.override}}, ensure_ascii=False
                    ).encode("utf-8")
                    self.fulfilled.append(
                        {"url": url, "items": len(self.override), "ts": time.time()}
                    )
                    self._fire(
                        "Fetch.fulfillRequest",
                        {
                            "requestId": request_id,
                            "responseCode": 200,
                            "responseHeaders": [
                                {"name": "Content-Type", "value": "application/json; charset=utf-8"}
                            ],
                            "body": base64.b64encode(payload).decode("ascii"),
                        },
                    )
                else:
                    self._fire("Fetch.continueRequest", {"requestId": request_id})
            except Exception as exc:
                self.reader_error = exc
        elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
            text = " ".join(
                str(arg.get("value", arg.get("description", ""))) for arg in params.get("args", [])
            )
            self.console_errors.append(text[:500])
        elif method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails", {})
            self.console_errors.append(str(details.get("text", "exception"))[:500])

    def send(
        self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0
    ) -> dict[str, Any]:
        ident = self._allocate()
        slot: dict[str, Any] = {"event": threading.Event(), "response": None}
        with self.lock:
            self.pending[ident] = slot
        self._raw_send({"id": ident, "method": method, "params": params or {}})
        if not slot["event"].wait(timeout):
            with self.lock:
                self.pending.pop(ident, None)
            raise TimeoutError(f"CDP {method} timed out after {timeout}s")
        message = slot["response"]
        if "error" in message:
            raise RuntimeError(f"CDP {method} error: {message['error']}")
        return message.get("result", {})

    def evaluate(self, expression: str, *, timeout: float = 30.0) -> Any:
        result = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": True,
                "returnByValue": True,
                "userGesture": True,
            },
            timeout=timeout,
        )
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            description = details.get("exception", {}).get("description", "")
            raise RuntimeError(f"page JavaScript exception: {details.get('text')} {description}")
        return result.get("result", {}).get("value")

    def close(self) -> None:
        self.closed = True
        try:
            self.ws.close()
        except Exception:
            pass


def wait_js(
    cdp: CDP, predicate: str, description: str, timeout: float = 25.0, interval: float = 0.08
) -> Any:
    deadline = time.time() + timeout
    last: Any = None
    while time.time() < deadline:
        try:
            last = cdp.evaluate(f"(() => ({predicate}))()")
            if last:
                return last
        except Exception as exc:
            last = f"evaluate error: {exc}"
        time.sleep(interval)
    try:
        url = cdp.evaluate("location.href")
    except Exception:
        url = "<unavailable>"
    try:
        probe = cdp.evaluate(
            "(() => ({ text: document.body.innerText.slice(0, 1400), unavailable: document.querySelector('[data-testid=\"unavailable-modules\"]')?.innerText ?? null, unavailableHtml: document.querySelector('[data-testid=\"unavailable-modules\"]')?.outerHTML.slice(0, 1000) ?? null, appError: document.querySelector('[data-testid=\"app-error\"]')?.innerText ?? null }))()"
        )
    except Exception as exc:
        probe = f"probe failed: {exc}"
    raise AssertionError(
        f"timed out waiting for {description}; last={last!r}; url={url}; probe={probe!r}"
    )


def wait_python(
    predicate: Callable[[], Any], description: str, timeout: float = 25.0, interval: float = 0.06
) -> Any:
    deadline = time.time() + timeout
    last: Any = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}; last={last!r}")


def navigate(cdp: CDP, url: str, timeout: float = 35.0) -> None:
    parsed = urllib.parse.urlsplit(url)
    expected_path = parsed.path or "/"
    expected_search = "?" + parsed.query if parsed.query else ""
    result = cdp.send("Page.navigate", {"url": url})
    if result.get("errorText"):
        raise RuntimeError(f"Page.navigate {url} failed: {result['errorText']}")
    expression = (
        "(() => { const u = new URL(location.href); return u.pathname === "
        + json.dumps(expected_path)
        + " && u.search === "
        + json.dumps(expected_search)
        + " && document.readyState === 'complete'; })()"
    )
    wait_js(cdp, expression, f"navigation to {url}", timeout=timeout, interval=0.1)


def dispatch_mouse(
    cdp: CDP,
    event_type: str,
    x: float,
    y: float,
    *,
    button: str = "none",
    buttons: int = 0,
    click_count: int = 0,
) -> None:
    cdp.send(
        "Input.dispatchMouseEvent",
        {
            "type": event_type,
            "x": x,
            "y": y,
            "button": button,
            "buttons": buttons,
            "clickCount": click_count,
        },
    )


def click_at(cdp: CDP, x: float, y: float) -> None:
    dispatch_mouse(cdp, "mouseMoved", x, y)
    dispatch_mouse(cdp, "mousePressed", x, y, button="left", buttons=1, click_count=1)
    dispatch_mouse(cdp, "mouseReleased", x, y, button="left", buttons=0, click_count=1)


def drag_from_to(cdp: CDP, x1: float, y1: float, x2: float, y2: float, *, steps: int = 12) -> None:
    dispatch_mouse(cdp, "mouseMoved", x1, y1)
    time.sleep(0.08)
    dispatch_mouse(cdp, "mousePressed", x1, y1, button="left", buttons=1, click_count=1)
    time.sleep(0.08)
    for index in range(1, steps + 1):
        fraction = index / steps
        x = x1 + (x2 - x1) * fraction
        y = y1 + (y2 - y1) * fraction
        dispatch_mouse(cdp, "mouseMoved", x, y, button="left", buttons=1)
        time.sleep(0.025)
    time.sleep(0.08)
    dispatch_mouse(cdp, "mouseReleased", x2, y2, button="left", buttons=0, click_count=1)


def press_key(
    cdp: CDP, key: str, code: str, vk: int, *, modifiers: int = 0, settle: float = 0.07
) -> None:
    event = {
        "key": key,
        "code": code,
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
        "modifiers": modifiers,
    }
    cdp.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", **event})
    cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **event})
    time.sleep(settle)


def screenshot(cdp: CDP, name: str) -> str:
    result = cdp.send("Page.captureScreenshot", {"format": "png", "fromSurface": True})
    data = base64.b64decode(result["data"])
    path = SHOTS / f"{name}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    log(f"screenshot {path} ({len(data)} bytes)")
    return str(path)


def with_overrides(
    items: list[dict[str, Any]], changes: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in items:
        copy = dict(item)
        if copy.get("id") in changes:
            copy.update(changes[copy["id"]])
        result.append(copy)
    return result


def trigger_capability_refresh(
    cdp: CDP, before_count: int, label: str, timeout: float = 12.0
) -> int:
    cdp.evaluate("window.dispatchEvent(new Event('focus')); true")
    wait_python(
        lambda: len(cdp.cap_requests) > before_count,
        f"{label}: a fresh real /api/capabilities request is issued after capability change event",
        timeout=timeout,
    )
    return len(cdp.cap_requests)


# ---------------------------------------------------------------------------
# Acceptance checks
# ---------------------------------------------------------------------------


def http_capability_checks(service: AppService) -> list[dict[str, Any]]:
    cookie = {"Cookie": f"{service.cookie_name}={service.cookie_value}"}
    status, _, body = raw_http(service.port, "GET", "/api/capabilities", headers=cookie)
    check(status == 200, "real HTTP GET /api/capabilities returns 200", status)
    envelope = json.loads(body.decode("utf-8"))
    check(envelope.get("ok") is True, "real HTTP /api/capabilities envelope ok=true")
    items = envelope["data"]["items"]
    facts = {item["id"]: item for item in items}
    for active_id in ("run:read", "run:control", "run:layout:write"):
        fact = facts.get(active_id)
        check(
            isinstance(fact, dict) and fact.get("active") is True,
            f"real HTTP capability {active_id} is active",
            fact,
        )
        check(
            isinstance(fact.get("detail"), str) and len(fact["detail"]) > 0,
            f"real HTTP capability {active_id} carries its detail",
            fact.get("detail"),
        )
    for inactive_id in ("run:start", "run:resume"):
        fact = facts.get(inactive_id)
        check(
            isinstance(fact, dict) and fact.get("active") is False,
            f"real HTTP capability {inactive_id} is inactive without a supervisor",
            fact,
        )
        check(
            "监督器" in str(fact.get("detail", "")),
            f"real HTTP inactive capability {inactive_id} explains the missing supervisor",
            fact.get("detail"),
        )
    log(
        "real HTTP capabilities active="
        + json.dumps([i for i, f in facts.items() if f.get("active")], ensure_ascii=False)
        + " inactive="
        + json.dumps([i for i, f in facts.items() if not f.get("active")], ensure_ascii=False)
    )
    return items


def main_shell_checks(cdp: CDP, service: AppService, baseline: list[dict[str, Any]]) -> None:
    origin = service.origin
    navigate(cdp, origin + "/")
    wait_js(
        cdp, "!!document.querySelector('.se-shell[data-testid=\"app\"]')", "real shell app mounted"
    )
    wait_js(
        cdp,
        "document.querySelectorAll('.se-shell__nav-item').length >= 4",
        "shell navigation entries rendered",
    )
    wait_js(
        cdp,
        "Array.from(document.querySelectorAll('.se-shell__nav-item')).some((el) => el.getAttribute('aria-label') === '设置与诊断')",
        "settings entry visible with baseline active settings:read",
    )
    baseline_caps = len(cdp.cap_requests)
    check(
        baseline_caps >= 1,
        "real Chromium shell fetched real /api/capabilities over loopback HTTP",
        {"requests": baseline_caps, "fulfilled_overrides": len(cdp.fulfilled)},
    )
    check(
        len(cdp.fulfilled) == 0,
        "baseline shell requests were not intercepted or overridden",
        {"fulfilled": len(cdp.fulfilled)},
    )
    settings_off = with_overrides(
        baseline,
        {"settings:read": {"active": False, "detail": PROBE_DETAIL_SETTINGS}},
    )
    cdp.override = settings_off
    before = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before, "settings:read withdrawn")
    wait_js(
        cdp,
        "!Array.from(document.querySelectorAll('.se-shell__nav-item')).some((el) => el.getAttribute('aria-label') === '设置与诊断')",
        "settings entry hidden after live capability withdrawal",
    )
    state = wait_js(
        cdp,
        """(() => {
            const section = document.querySelector('[data-testid="unavailable-modules"]');
            if (!section) return null;
            const item = section.querySelector('[data-module-disabled="app-settings"]');
            const missing = item ? item.querySelector('[data-missing-capability="settings:read"]') : null;
            if (!item || !missing) return null;
            const rect = section.getBoundingClientRect();
            const visible = rect.width > 0 && rect.height > 0 && getComputedStyle(section).display !== 'none';
            return { visible, itemText: item.textContent || '', missingText: missing.textContent || '', navCount: document.querySelectorAll('.se-shell__nav-item').length };
        })()""",
        "unavailable-modules shows app-settings reason",
    )
    check(
        state["visible"] is True,
        "unavailable-modules section is visibly rendered in the real shell",
        state,
    )
    check(
        "settings:read" in state["missingText"] and PROBE_DETAIL_SETTINGS in state["missingText"],
        "disabled settings entry displays capability marker and live reason",
        state["missingText"],
    )
    check(
        "设置与诊断" in state["itemText"],
        "unavailable explanation names the hidden module",
        state["itemText"],
    )
    screenshot(cdp, "01-shell-settings-withdrawn")
    log(
        f"shell live withdrawal: settings tab hidden; reason={state['missingText']!r}; fulfilled_overrides={len(cdp.fulfilled)}"
    )

    # Restoring the real facts via live refresh brings back the entry and removes the notice.
    cdp.override = None
    before = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before, "settings:read restored")
    wait_js(
        cdp,
        "Array.from(document.querySelectorAll('.se-shell__nav-item')).some((el) => el.getAttribute('aria-label') === '设置与诊断') && !document.querySelector('[data-testid=\"unavailable-modules\"]')",
        "settings entry restored and unavailable notice cleared",
    )
    check(
        True, "live restore via real HTTP brings back settings entry and clears unavailable notice"
    )

    # Synthetic scale fixture: baseline + 400 extra inactive facts still renders the shell coherently.
    scaled = [dict(item) for item in baseline]
    for index in range(400):
        scaled.append(
            {
                "id": f"probe:synthetic:{index:03d}",
                "label": f"合成能力 {index:03d}",
                "active": False,
                "detail": f"合成规模夹具占位说明 {index:03d}。",
            }
        )
    cdp.override = scaled
    before = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before, "synthetic scale facts")
    wait_js(
        cdp,
        "!!document.querySelector('.se-shell[data-testid=\"app\"]') && !document.querySelector('[data-testid=\"unavailable-modules\"]') && Array.from(document.querySelectorAll('.se-shell__nav-item')).some((el) => el.getAttribute('aria-label') === '设置与诊断')",
        "shell remains coherent with 400+ synthetic capability facts",
    )
    scaled_dom = cdp.evaluate(
        "(() => ({ nav: document.querySelectorAll('.se-shell__nav-item').length, unavailable: document.querySelectorAll('[data-testid=\"unavailable-modules\"]').length, text: document.querySelector('.se-shell__nav-item[aria-label=\"设置与诊断\"]')?.textContent || '' }))()"
    )
    check(
        scaled_dom["nav"] >= 4 and scaled_dom["unavailable"] == 0,
        "synthetic scale fixture keeps required shell entries enabled without spurious unavailable modules",
        scaled_dom,
    )
    log(
        f"synthetic scale fixture facts={len(scaled)} nav={scaled_dom['nav']} fulfilled_overrides={len(cdp.fulfilled)}"
    )
    cdp.override = None
    before = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before, "baseline facts restored after scale fixture")
    wait_js(
        cdp,
        "Array.from(document.querySelectorAll('.se-shell__nav-item')).some((el) => el.getAttribute('aria-label') === '设置与诊断') && !document.querySelector('[data-testid=\"unavailable-modules\"]')",
        "baseline shell restored after synthetic scale fixture",
    )


def flow_checks(cdp: CDP, baseline: list[dict[str, Any]]) -> None:
    origin = cdp.origin
    editable_layout = RUNS / "run-106-editable" / "layout.json"

    # Positive control: a fully granted run lets a real pointer drag persist through PUT /layout.
    navigate(cdp, origin + "/runs/run-106-editable?tab=flow.flow")
    wait_js(
        cdp,
        "!!document.querySelector('.flow-page') && !!document.querySelector('.flow-save-status') && document.querySelector('.flow-node[data-node-id=\"N_one\"]') !== null",
        "editable FlowView mounted with real fixture node",
    )
    wait_js(
        cdp,
        "document.querySelector('.flow-save-status')?.getAttribute('data-read-only') === 'false' && document.querySelector('.flow-save-status')?.getAttribute('data-save-status') !== 'pending'",
        "FlowView is editable with real layout:write active",
    )
    initial_layout = read_json(editable_layout)
    before_puts = len(cdp.put_requests)
    geometry = cdp.evaluate(
        """(() => {
            const node = document.querySelector('.flow-node[data-node-id="N_one"]');
            node.scrollIntoView({ block: 'center', inline: 'center' });
            const rect = node.getBoundingClientRect();
            return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, width: rect.width, height: rect.height, transform: node.getAttribute('transform') };
        })()"""
    )
    check(
        geometry["width"] > 10 and geometry["height"] > 10,
        "editable flow node has a real on-page pointer target",
        geometry,
    )
    drag_from_to(cdp, geometry["x"], geometry["y"], geometry["x"] + 70, geometry["y"] + 36)
    wait_python(
        lambda: read_json(editable_layout)["nodes"]["N_one"] != initial_layout["nodes"]["N_one"],
        "real pointer drag changed persisted layout.json for editable run",
        timeout=10,
    )
    wait_js(
        cdp,
        "document.querySelector('.flow-save-status')?.getAttribute('data-save-status') === 'saved'",
        "FlowView save status reaches saved after PUT",
    )
    saved_layout = read_json(editable_layout)
    check(
        saved_layout["nodes"]["N_one"]["x"] != initial_layout["nodes"]["N_one"]["x"]
        or saved_layout["nodes"]["N_one"]["y"] != initial_layout["nodes"]["N_one"]["y"],
        "editable run drag persisted new node coordinates",
        {"before": initial_layout["nodes"]["N_one"], "after": saved_layout["nodes"]["N_one"]},
    )
    check(
        len(cdp.put_requests) > before_puts,
        "editable run layout persistence used real PUT /api/runs/:id/layout",
        [{"url": p["url"], "postData": p["postData"]} for p in cdp.put_requests[before_puts:]],
    )
    last_put = cdp.put_requests[-1]
    check(
        last_put["url"] == origin + "/api/runs/run-106-editable/layout"
        and last_put["postData"]
        and json.loads(last_put["postData"])["nodes"]["N_one"] == saved_layout["nodes"]["N_one"],
        "PUT body matches the persisted editable layout",
        last_put["postData"],
    )
    log(
        f"positive FlowView drag: N_one {initial_layout['nodes']['N_one']} -> {saved_layout['nodes']['N_one']}; PUTs={len(cdp.put_requests) - before_puts}"
    )

    # Withdrawn run:layout:write on a second run => read-only, visible reason, no persistence.
    layout_path = RUNS / "run-106-flow" / "layout.json"
    navigate(cdp, origin + "/runs/run-106-flow?tab=flow.flow")
    wait_js(
        cdp,
        "!!document.querySelector('.flow-page') && !!document.querySelector('.flow-save-status') && document.querySelector('.flow-node[data-node-id=\"N_one\"]') !== null",
        "second FlowView mounted for read-only denial",
    )
    wait_js(
        cdp,
        "document.querySelector('.flow-save-status')?.getAttribute('data-read-only') === 'false'",
        "second FlowView starts editable before withdrawal",
    )
    no_layout = with_overrides(
        baseline,
        {"run:layout:write": {"active": False, "detail": PROBE_DETAIL_LAYOUT}},
    )
    cdp.override = no_layout
    before_caps = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before_caps, "run:layout:write withdrawn")
    wait_js(
        cdp,
        "document.querySelector('.flow-save-status')?.getAttribute('data-read-only') === 'true' && !!document.querySelector('[data-layout-denied=\"true\"]')",
        "FlowView becomes read-only with denial reason after live capability withdrawal",
    )
    deny = cdp.evaluate(
        """(() => {
            const note = document.querySelector('[data-layout-denied="true"]');
            const status = document.querySelector('.flow-save-status');
            const buttons = Array.from(document.querySelectorAll('button')).map((b) => b.textContent || '');
            return { note: note ? note.textContent || '' : '', readOnly: status?.getAttribute('data-read-only'), saveStatus: status?.getAttribute('data-save-status'), retryLayout: buttons.filter((t) => t.includes('重试保存布局')).length };
        })()"""
    )
    check(
        "布局写入未开启" in deny["note"]
        and "run:layout:write" in deny["note"]
        and PROBE_DETAIL_LAYOUT in deny["note"]
        and "节点拖动与布局保存已停用" in deny["note"],
        "FlowView read-only note explains missing run:layout:write with live detail",
        deny["note"],
    )
    check(deny["readOnly"] == "true", "FlowView exposes read-only state in its status marker", deny)
    check(
        deny["retryLayout"] == 0,
        "FlowView does not offer retry-save while layout write is withdrawn",
        deny,
    )
    bytes_before = layout_path.read_bytes()
    transform_before = cdp.evaluate(
        "document.querySelector('.flow-node[data-node-id=\"N_one\"]').getAttribute('transform')"
    )
    puts_before = len(cdp.put_requests)
    geometry = cdp.evaluate(
        """(() => {
            const node = document.querySelector('.flow-node[data-node-id="N_one"]');
            node.scrollIntoView({ block: 'center', inline: 'center' });
            const rect = node.getBoundingClientRect();
            return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, width: rect.width, height: rect.height };
        })()"""
    )
    check(
        geometry["width"] > 10 and geometry["height"] > 10,
        "read-only flow node still rendered for drag attempt",
        geometry,
    )
    drag_from_to(cdp, geometry["x"], geometry["y"], geometry["x"] + 64, geometry["y"] + 32)
    time.sleep(0.95)
    transform_after = cdp.evaluate(
        "document.querySelector('.flow-node[data-node-id=\"N_one\"]').getAttribute('transform')"
    )
    bytes_after = layout_path.read_bytes()
    check(
        transform_after == transform_before,
        "read-only FlowView does not move a node after real drag attempt",
        {"before": transform_before, "after": transform_after},
    )
    check(
        bytes_after == bytes_before,
        "read-only FlowView leaves layout.json byte-identical after drag attempt",
        {
            "sha_before": sha256_bytes(bytes_before)[:16],
            "sha_after": sha256_bytes(bytes_after)[:16],
        },
    )
    check(
        len(cdp.put_requests) == puts_before,
        "read-only FlowView issues zero PUT /layout requests",
        {"puts_before": puts_before, "puts_after": len(cdp.put_requests)},
    )
    screenshot(cdp, "02-flow-readonly-denied")
    log(
        f"read-only FlowView: reason={deny['note']!r}; layout unchanged={bytes_before == bytes_after}; PUTs delta={len(cdp.put_requests) - puts_before}"
    )

    # Restoring the capability alone neither moves nodes nor saves.
    cdp.override = None
    before_caps = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before_caps, "run:layout:write restored")
    wait_js(
        cdp,
        "document.querySelector('.flow-save-status')?.getAttribute('data-read-only') === 'false' && !document.querySelector('[data-layout-denied=\"true\"]')",
        "FlowView becomes editable again after restoring layout write",
    )
    check(
        layout_path.read_bytes() == bytes_before and len(cdp.put_requests) == puts_before,
        "restoring run:layout:write does not itself rewrite layout or issue PUT",
        {"puts": len(cdp.put_requests)},
    )


def control_checks(cdp: CDP, baseline: list[dict[str, Any]]) -> None:
    origin = cdp.origin
    # Live withdrawal on a flow page: interventions subnav entry disappears, reason is visible, flow stays available.
    navigate(cdp, origin + "/runs/run-106-flow?tab=flow.flow")
    wait_js(
        cdp,
        "!!document.querySelector('.run-subnav__tab[data-module-id=\"interventions\"]') && !!document.querySelector('.flow-page')",
        "run workbench exposes interventions tab and flow view with baseline facts",
    )
    no_control = with_overrides(
        baseline,
        {"run:control": {"active": False, "detail": PROBE_DETAIL_CONTROL}},
    )
    cdp.override = no_control
    before_caps = len(cdp.cap_requests)
    trigger_capability_refresh(cdp, before_caps, "run:control withdrawn")
    wait_js(
        cdp,
        '!document.querySelector(\'.run-subnav__tab[data-module-id="interventions"]\') && !!document.querySelector(\'[data-testid="unavailable-modules"] [data-module-disabled="interventions"] [data-missing-capability="run:control"]\')',
        "interventions tab hidden and explained after control withdrawal",
    )
    info = cdp.evaluate(
        """(() => {
            const tabs = Array.from(document.querySelectorAll('.run-subnav__tab')).map((el) => el.getAttribute('data-module-id'));
            const section = document.querySelector('[data-testid="unavailable-modules"]');
            const item = section?.querySelector('[data-module-disabled="interventions"]');
            const missing = item?.querySelector('[data-missing-capability="run:control"]');
            const rect = section ? section.getBoundingClientRect() : null;
            return { tabs, reason: missing ? missing.textContent || '' : '', visible: !!rect && rect.width > 0 && rect.height > 0 && getComputedStyle(section).display !== 'none', flowStillVisible: !!document.querySelector('.flow-page'), readOnly: document.querySelector('.flow-save-status')?.getAttribute('data-read-only') };
        })()"""
    )
    check(
        "interventions" not in info["tabs"] and "flow" in info["tabs"],
        "real run subnav hides interventions but retains flow when only run:control is withdrawn",
        info["tabs"],
    )
    check(
        info["visible"]
        and "run:control" in info["reason"]
        and PROBE_DETAIL_CONTROL in info["reason"],
        "unavailable-modules visibly explains the withdrawn interventions entry",
        info["reason"],
    )
    check(
        info["flowStillVisible"] and info["readOnly"] == "false",
        "flow remains available and editable when only run:control is withdrawn",
        info,
    )
    screenshot(cdp, "03-workbench-control-withdrawn")
    log(f"run workbench control withdrawal: tabs={info['tabs']}; reason={info['reason']!r}")

    # Queue a run URL whose tab is disabled: the shell must fall back to an available view and explain why.
    navigate(cdp, origin + "/runs/run-106-control?tab=interventions")
    wait_js(
        cdp,
        "!!document.querySelector('.run-subnav') && !document.querySelector('.run-subnav__tab[data-module-id=\"interventions\"]') && !!document.querySelector('[data-testid=\"unavailable-modules\"] [data-module-disabled=\"interventions\"] [data-missing-capability=\"run:control\"]') && !document.querySelector('.iv-page')",
        "direct interventions URL falls back to an available view and shows unavailable reason",
    )
    fallback = cdp.evaluate(
        """(() => ({ tabs: Array.from(document.querySelectorAll('.run-subnav__tab')).map((el) => ({ id: el.getAttribute('data-module-id'), current: el.getAttribute('aria-current') || el.getAttribute('aria-selected') || el.className })), hasIv: !!document.querySelector('.iv-page'), unavailable: document.querySelector('[data-missing-capability="run:control"]')?.textContent || '' }))()"""
    )
    check(
        fallback["hasIv"] is False and "flow" in [t["id"] for t in fallback["tabs"]],
        "disabled interventions view is not mounted from a direct URL",
        fallback["tabs"],
    )
    check(
        "run:control" in fallback["unavailable"]
        and PROBE_DETAIL_CONTROL in fallback["unavailable"],
        "fallback still explains missing run:control",
        fallback["unavailable"],
    )
    log(
        f"direct disabled tab fallback: tabs={[t['id'] for t in fallback['tabs']]}; unavailable={fallback['unavailable']!r}"
    )

    # Real InterventionsView component bundled against the real production capability factory.
    cdp.override = None
    navigate(cdp, origin + "/harness-interventions.html?control=0")
    wait_js(
        cdp,
        "!!document.querySelector('.iv-page') && !!document.querySelector('.iv-form-card') && !!document.querySelector('[data-testid=\"intervention-readonly\"]')",
        "InterventionsView harness renders a real draft form with denial",
    )
    denied = cdp.evaluate(
        """(() => {
            const page = document.querySelector('.iv-page');
            const note = page.querySelector('[data-testid="intervention-readonly"]');
            const card = page.querySelector('.iv-form-card');
            const submit = card.querySelector('.iv-primary');
            const fieldset = card.querySelector('fieldset');
            const reason = card.querySelector('#iv-reason');
            const resume = card.querySelector('input[name="intervention-choice"][value="resume"]');
            return {
                note: note ? note.textContent || '' : '',
                submitText: submit ? submit.textContent || '' : '',
                submitDisabled: submit ? submit.disabled : null,
                fieldsetDisabled: fieldset ? fieldset.disabled : null,
                reasonDisabled: reason ? reason.matches(':disabled') : null,
                resumeExists: !!resume,
                resumeDisabled: resume ? resume.matches(':disabled') : null,
                controls: fieldset ? Array.from(fieldset.querySelectorAll('input, textarea, select, button')).map((el) => ({ tag: el.tagName.toLowerCase(), name: el.getAttribute('name') || el.id || '', disabled: el.matches(':disabled') })) : [],
                staleReadonly: !!page.querySelector('[data-testid="intervention-stale-readonly"]'),
            };
        })()"""
    )
    check(
        "只读查看" in denied["note"]
        and "人工控制未开启（" in denied["note"]
        and "run:control" in denied["note"]
        and PROBE_DETAIL_CONTROL in denied["note"]
        and "草稿修改与提交已停用" in denied["note"],
        "InterventionsView without run:control shows read-only reason from real capability context",
        denied["note"],
    )
    check(
        denied["submitDisabled"] is True and "核对并提交" in denied["submitText"],
        "InterventionsView disables the submit button without run:control",
        {"submitText": denied["submitText"], "disabled": denied["submitDisabled"]},
    )
    check(
        denied["fieldsetDisabled"] is True
        and denied["resumeDisabled"] is True
        and denied["resumeExists"] is True
        and len(denied["controls"]) > 0
        and all(item["disabled"] for item in denied["controls"]),
        "InterventionsView disables draft fieldset and every draft control without run:control",
        denied,
    )
    screenshot(cdp, "04-interventions-no-control")
    log(
        f"InterventionsView denied: note={denied['note']!r}; submitDisabled={denied['submitDisabled']}; fieldsetDisabled={denied['fieldsetDisabled']}"
    )

    # Positive control: with run:control active the same real component settles and keeps submit enabled.
    navigate(cdp, origin + "/harness-interventions.html?control=1")
    wait_js(
        cdp,
        "!!document.querySelector('.iv-page') && !!document.querySelector('.iv-form-card') && !document.querySelector('[data-testid=\"intervention-readonly\"]') && !!document.querySelector('.iv-form-card .iv-primary')",
        "InterventionsView harness without denial settles to an editable draft",
    )
    allowed = wait_js(
        cdp,
        """(() => {
            const submit = document.querySelector('.iv-form-card .iv-primary');
            if (!submit) return null;
            const disabled = submit.disabled;
            return disabled ? null : {
                submitDisabled: disabled,
                submitText: submit.textContent || '',
                readonlyNote: !!document.querySelector('[data-testid="intervention-readonly"]'),
                resumeExists: !!document.querySelector('input[name="intervention-choice"][value="resume"]'),
                fieldsetDisabled: document.querySelector('.iv-form-card fieldset')?.disabled ?? null,
            };
        })()""",
        "InterventionsView with run:control active keeps submit enabled",
        timeout=25,
    )
    check(
        allowed["readonlyNote"] is False
        and allowed["submitDisabled"] is False
        and "核对并提交" in allowed["submitText"],
        "InterventionsView keeps draft submission enabled with run:control active",
        allowed,
    )
    check(
        allowed["resumeExists"] is True and allowed["fieldsetDisabled"] is False,
        "InterventionsView positive control drafts a real paused-run resume command",
        allowed,
    )
    log(
        f"InterventionsView enabled control: submitDisabled={allowed['submitDisabled']} fieldsetDisabled={allowed['fieldsetDisabled']}"
    )
    cdp.override = None


def command_palette_checks(cdp: CDP, service: AppService) -> None:
    origin = service.origin
    navigate(cdp, origin + "/")
    wait_js(
        cdp,
        "!!document.querySelector('.se-shell[data-testid=\"app\"]') && !!document.querySelector('.se-shell__command-trigger') && document.readyState === 'complete'",
        "shell ready for command palette focus test",
    )
    rect = cdp.evaluate(
        """(() => { const el = document.querySelector('.se-shell__command-trigger'); el.scrollIntoView({block:'center'}); const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2, width: r.width, height: r.height }; })()"""
    )
    check(rect["width"] > 10 and rect["height"] > 10, "command trigger has real click target", rect)
    click_at(cdp, rect["x"], rect["y"])
    wait_js(
        cdp,
        "!!document.querySelector('.se-command[role=\"dialog\"]') && document.activeElement?.id === 'se-command-input'",
        "real mouse click opens palette with input focused",
    )
    info_js = """(() => {
        const dialog = document.querySelector('.se-command[role="dialog"]');
        if (!dialog) return null;
        const focusable = Array.from(dialog.querySelectorAll('button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex="-1"])')).filter((el) => el.tabIndex >= 0 && !el.hasAttribute('hidden'));
        const active = document.activeElement;
        const trigger = document.querySelector('.se-shell__command-trigger');
        return {
            count: focusable.length,
            index: focusable.indexOf(active),
            inside: dialog.contains(active),
            activeId: active?.id || null,
            activeRole: active?.getAttribute('role') || null,
            activeClass: typeof active?.className === 'string' ? active.className : '',
            optionCount: focusable.filter((el) => el.getAttribute('role') === 'option').length,
            triggerFocused: trigger === active,
            open: true,
        };
    })()"""
    info = cdp.evaluate(info_js)
    check(
        info and info["index"] == 0 and info["count"] >= 3 and info["optionCount"] >= 2,
        "palette input is first focusable; real options are focusable",
        info,
    )
    n = info["count"]

    # Shift+Tab from first wraps to last within the dialog.
    press_key(cdp, "Tab", "Tab", 9, modifiers=8)
    wait_python(
        lambda: (cdp.evaluate(info_js) or {}).get("index") == n - 1,
        "Shift+Tab from first focusable wraps to last inside command dialog",
        timeout=6,
    )
    wrapped_back = cdp.evaluate(info_js)
    check(
        wrapped_back["inside"] is True and wrapped_back["index"] == n - 1,
        "Shift+Tab wraps to the last command option without leaving dialog",
        wrapped_back,
    )

    # Tab from last wraps to first.
    press_key(cdp, "Tab", "Tab", 9)
    wait_python(
        lambda: (cdp.evaluate(info_js) or {}).get("index") == 0,
        "Tab from last focusable wraps to first inside command dialog",
        timeout=6,
    )
    wrapped_forward = cdp.evaluate(info_js)
    check(
        wrapped_forward["inside"] is True
        and wrapped_forward["index"] == 0
        and wrapped_forward["activeId"] == "se-command-input",
        "Tab wraps from last option back to first input",
        wrapped_forward,
    )

    # Walk the complete forward cycle: 0 -> 1 -> ... -> n-1 -> 0, always inside the dialog.
    sequence: list[int] = []
    for _ in range(n):
        press_key(cdp, "Tab", "Tab", 9)
        snapshot = cdp.evaluate(info_js)
        check(
            snapshot is not None and snapshot["inside"] is True,
            f"focus remains inside command dialog on Tab step {len(sequence) + 1}",
            snapshot,
        )
        sequence.append(snapshot["index"])
    expected = list(range(1, n)) + [0]
    check(
        sequence == expected,
        "complete forward Tab cycle visits every focusable then returns to input",
        {"count": n, "sequence": sequence, "expected": expected},
    )
    log(
        f"command palette focusables={n} options={info['optionCount']} shift+tab->last Tab->first cycle={sequence}"
    )

    # Escape closes and restores focus to the invoking trigger.
    press_key(cdp, "Escape", "Escape", 27)
    wait_js(
        cdp,
        "!document.querySelector('.se-command[role=\"dialog\"]')",
        "Escape closes command palette",
    )
    restored = wait_js(
        cdp,
        "document.querySelector('.se-shell__command-trigger') === document.activeElement",
        "Escape restores focus to command trigger",
        timeout=6,
    )
    check(restored is True, "Escape restores keyboard focus to the real command trigger")
    trigger_state = cdp.evaluate(
        "(() => { const t = document.querySelector('.se-shell__command-trigger'); return { focused: document.activeElement === t, expanded: t.getAttribute('aria-expanded') }; })()"
    )
    check(
        trigger_state["focused"] is True and trigger_state["expanded"] == "false",
        "trigger reports collapsed and focused after palette close",
        trigger_state,
    )
    log("command palette closed via Escape and restored focus to trigger")


def error_boundary_checks(cdp: CDP, service: AppService) -> None:
    origin = service.origin
    navigate(cdp, origin + "/harness-error.html")
    wait_js(
        cdp,
        "document.querySelectorAll('[data-case]').length === 7 && document.querySelectorAll('[data-case] [data-testid=\"app-error\"]').length === 7",
        "production ErrorBoundary catches all seven real render-thrown cases",
    )
    result = cdp.evaluate(
        """(() => {
            const cases = {};
            for (const section of document.querySelectorAll('[data-case]')) {
                const error = section.querySelector('[data-testid="app-error"]');
                cases[section.getAttribute('data-case')] = {
                    text: error ? (error.querySelector('p')?.textContent || '') : '',
                    heading: error?.querySelector('strong')?.textContent || '',
                    button: error?.querySelector('button')?.textContent || '',
                    html: error?.innerHTML || '',
                };
            }
            return { cases, bodyText: document.body.innerText, bodyHtml: document.body.innerHTML };
        })()"""
    )
    cases = result["cases"]
    for name in ("path", "url", "token", "stack", "oversized"):
        item = cases.get(name, {})
        check(
            item.get("text") == ERROR_FALLBACK,
            f"ErrorBoundary withholds sensitive/oversized {name} message",
            item.get("text"),
        )
        check(
            "页面遇到了一点问题" in item.get("heading", "")
            and "重新加载页面" in item.get("button", ""),
            f"ErrorBoundary {name} renders stable fallback heading and reload action",
            {"heading": item.get("heading"), "button": item.get("button")},
        )
    check(
        cases.get("benign", {}).get("text") == "模块响应超时",
        "ErrorBoundary preserves short deliberate UI message",
        cases.get("benign", {}).get("text"),
    )
    check(
        cases.get("control", {}).get("text") == "坏消息 尾部",
        "ErrorBoundary strips control characters from otherwise short message",
        cases.get("control", {}).get("text"),
    )
    forbidden = [
        "someone",
        "secret.json",
        "token=abc123",
        "127.0.0.1:4586",
        "bundle.js:10",
        "at run",
        "长" * 10,
    ]
    leaked = [
        needle
        for needle in forbidden
        if needle in result["bodyText"] or needle in result["bodyHtml"]
    ]
    check(
        not leaked,
        "ErrorBoundary DOM contains no path, URL, token, stack or oversized message fragments",
        {"leaked": leaked},
    )
    check(
        result["bodyHtml"].count('data-testid="app-error"') == 7,
        "all seven boundaries render the production app-error fallback",
        result["bodyHtml"].count('data-testid="app-error"'),
    )
    allowed_sensitive = [
        needle
        for needle in ["无法读取", "请求 ", "上游返回", "Error: boom", "长"]
        if needle in result["bodyText"]
    ]
    check(
        not allowed_sensitive,
        "redacted error messages do not survive in the rendered page text",
        {"leaked": allowed_sensitive},
    )
    screenshot(cdp, "05-error-boundary-redacted")
    log(
        "ErrorBoundary redaction: path/url/token/stack/oversized -> FALLBACK; benign='模块响应超时'; control='坏消息 尾部'; leaked="
        + json.dumps(leaked, ensure_ascii=False)
    )


def terminate_profile_processes(profile: Path) -> int:
    """Stop the complete headless Chromium tree identified by our unique profile directory.

    On Windows the chrome.exe started by Popen can hand off to another browser
    process, so terminating only the launcher PID leaves the profile running.
    """
    if not profile.name.startswith("chromium-profile-"):
        raise ValueError("refusing to terminate processes for an unexpected profile")
    if os.name == "nt":
        script = (
            f"$needle = '{profile.name}'; "
            "$procs = @(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
            "Where-Object { $_.CommandLine -and $_.CommandLine.Contains($needle) }); "
            "$procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
            "Write-Output $procs.Count"
        )
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        return int(lines[-1]) if lines and lines[-1].isdigit() else 0
    subprocess.run(["pkill", "-f", profile.name], capture_output=True, timeout=10)
    return 0


def main() -> int:
    started = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    log(f"workspace={ROOT} evidence={WORK}")
    log("stage 1/4 isolated production build and fixtures")
    prepare_fixtures()
    build_ui_dist()
    build_harnesses()

    service = AppService()
    chrome_proc: subprocess.Popen[bytes] | None = None
    chrome_log = None
    cdp: CDP | None = None
    profile = WORK / f"chromium-profile-{os.getpid()}-{time.time_ns()}"
    try:
        log("stage 2/4 real app-service + loopback HTTP")
        service.start()
        baseline = http_capability_checks(service)

        log("stage 3/4 real headless Chromium over CDP")
        browser = find_browser()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        debug_port = sock.getsockname()[1]
        sock.close()
        chrome_log = (WORK / "chromium.stderr.log").open("wb")
        chrome_proc = subprocess.Popen(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--disable-extensions",
                "--disable-default-apps",
                "--metrics-recording-only",
                "--no-proxy-server",
                "--remote-allow-origins=*",
                f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={profile}",
                "--window-size=1440,1100",
                "about:blank",
            ],
            stdout=chrome_log,
            stderr=subprocess.STDOUT,
        )
        ws_url = ""
        deadline = time.time() + 20
        while time.time() < deadline and not ws_url:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", debug_port, timeout=1)
                conn.request("GET", "/json/list")
                listing = json.loads(conn.getresponse().read().decode("utf-8"))
                conn.close()
                target = next((item for item in listing if item.get("type") == "page"), None)
                if target:
                    ws_url = str(target["webSocketDebuggerUrl"])
            except Exception:
                time.sleep(0.12)
        check(bool(ws_url), "real Chromium exposes a local page target over CDP", ws_url)
        log(f"chromium={browser} debug_port={debug_port}")
        cdp = CDP(ws_url, service.origin)
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Network.enable")
        cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False},
        )
        cookie = cdp.send(
            "Network.setCookie",
            {
                "name": service.cookie_name,
                "value": service.cookie_value,
                "url": service.origin + "/",
                "path": "/",
                "httpOnly": True,
            },
        )
        check(
            cookie.get("success") is True,
            "real Chromium receives the app-service HttpOnly session cookie",
            cookie,
        )
        cdp.send(
            "Fetch.enable",
            {"patterns": [{"urlPattern": "*/api/capabilities*", "requestStage": "Request"}]},
        )
        check(True, "CDP Fetch interception armed for capability withdrawal/restore scenarios")

        log("stage 4/4 live browser acceptance scenarios")
        log("-- (1)(2) real HTTP capabilities + real shell live hide/restore/reason")
        main_shell_checks(cdp, service, baseline)
        log("-- (3) FlowView layout write gate with positive drag control")
        flow_checks(cdp, baseline)
        log("-- (4) run:control gate in workbench and real InterventionsView")
        control_checks(cdp, baseline)
        log("-- (5) CommandPalette Tab focus loop and Escape restore")
        command_palette_checks(cdp, service)
        log("-- (6) ErrorBoundary redaction")
        error_boundary_checks(cdp, service)
        log(
            f"browser network observations: cap GETs={len(cdp.cap_requests)} overrides_fulfilled={len(cdp.fulfilled)} layout PUTs={len(cdp.put_requests)} reader_error={cdp.reader_error!r}"
        )

        report = {
            "ticket": "106",
            "started_at": started,
            "elapsed_seconds": round(time.time() - started, 2),
            "checks": CHECKS,
            "network": {
                "capability_requests": len(cdp.cap_requests),
                "override_responses": len(cdp.fulfilled),
                "layout_puts": [
                    {"url": p["url"], "postData": p["postData"]} for p in cdp.put_requests
                ],
            },
            "screenshots": sorted(path.name for path in SHOTS.glob("*.png")),
        }
        write_json(WORK / "report.json", report)
        log(
            f"checks={len(CHECKS)} elapsed={report['elapsed_seconds']}s report={WORK / 'report.json'}"
        )
        log("TICKET106 PASS")
        return 0
    except Exception as exc:
        log(f"TICKET106 FAIL: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        try:
            write_json(
                WORK / "failure.json",
                {"error": f"{type(exc).__name__}: {exc}", "checks_so_far": CHECKS},
            )
        except Exception:
            pass
        return 1
    finally:
        if cdp is not None:
            if cdp.reader_error is not None:
                log(f"CDP reader_error at teardown: {cdp.reader_error!r}")
            cdp.close()
        service.close()
        stopped = 0
        try:
            stopped = terminate_profile_processes(profile)
        except Exception as exc:
            log(f"teardown profile process cleanup failed: {exc!r}")
        if stopped > 0:
            log(f"teardown stopped {stopped} Chromium profile process(es)")
        if chrome_proc is not None:
            if chrome_proc.poll() is None:
                chrome_proc.terminate()
                try:
                    chrome_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    chrome_proc.kill()
                    try:
                        chrome_proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        if chrome_log is not None:
            chrome_log.close()
        for _ in range(20):
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists():
                break
            time.sleep(0.15)


if __name__ == "__main__":
    sys.exit(main())
