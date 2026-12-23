#!/usr/bin/env python3
"""D-098 independent verification for tickets 104a–104e.

This file is authored by a verifier who did not implement the interventions UI.
It exercises the real built React application through Chromium/CDP, the local
app-service (including its session/origin/content-type checks), and the real
filesystem control queue.  It is intentionally independent of UI internals.

Usage:
    python tools/verify/ticket_104.py --evidence-dir <dir>
    python tools/verify/ticket_104.py --quick   # local iteration only
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WORKTREE = Path(__file__).resolve().parents[2]
REPORT: list[dict[str, Any]] = []
CHECKS = 0


def check(condition: object, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(message)


def note(name: str, **values: Any) -> None:
    item = {"scenario": name, **values}
    REPORT.append(item)
    print("VERIFY104 " + json.dumps(item, ensure_ascii=False), flush=True)


def sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path: Path, value: object, *, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    path.write_text(("\ufeff" if bom else "") + raw, encoding="utf-8", newline="")


def write_text(path: Path, value: str, *, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(("\ufeff" if bom else "") + value, encoding="utf-8", newline="")


def status_name(code: int) -> str:
    return {200: "DONE", 201: "DONE", 400: "FAILED", 409: "FAILED", 500: "FAILED"}.get(code, "DONE")


def base_state(
    run_id: str,
    status: str,
    *,
    tasks: list[dict[str, Any]] | None = None,
    tickets: list[dict[str, Any]] | None = None,
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "run_id": run_id,
        "seq": 12,
        "status": status,
        "project_path": "C:/synthetic/ticket-104",
        "created_at": "2026-12-22T01:00:00.000Z",
        "updated_at": "2026-12-22T04:00:00.000Z",
        "tasks": tasks or [],
        "tickets": tickets or [],
        "running": [],
        "queue": [],
        "quarantine": [],
    }
    if evaluation is not None:
        state["evaluation"] = evaluation
    return state


def new_run(
    runs: Path,
    run_id: str,
    state: dict[str, Any],
    *,
    decision: dict[str, Any] | None = None,
    manifest_extra: dict[str, Any] | None = None,
) -> Path:
    run = runs / run_id
    manifest: dict[str, Any] = {
        "idea": f"独立验收夹具 {run_id}",
        "created_at": "2026-12-22T01:00:00.000Z",
        "project_path": "C:/synthetic/ticket-104",
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    dump(run / "manifest.json", manifest)
    dump(run / "state.json", state)
    dump(
        run / "graph.json",
        {"workflow": {"version": 1, "nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    dump(run / "layout.json", {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}})
    write_text(
        run / "events.jsonl",
        json.dumps(
            {"seq": 1, "event": "run_started", "run_id": run_id, "ts": "2026-12-22T01:00:01.000Z"}
        )
        + "\n",
    )
    if decision is not None:
        dump(run / "evaluations" / "eval-0104" / "decision.json", decision)
    return run


def task(
    task_id: str, status: str, outcomes: list[str], *, limit: int = 3, error: str | None = None
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": task_id,
        "status": status,
        "attempt": len(outcomes),
        "attempt_count": len(outcomes),
        "retry_limit": limit,
        "attempts": [{"outcome": outcome} for outcome in outcomes],
    }
    if error is not None:
        value["last_error"] = error
    return value


def ticket(task_id: str, ticket_id: str, status: str) -> dict[str, Any]:
    return {"id": ticket_id, "task_id": task_id, "ticket_id": ticket_id, "status": status}


def build_fixtures(runs: Path) -> None:
    if runs.exists():
        shutil.rmtree(runs)
    runs.mkdir(parents=True)
    decision = {
        "outcome": "needs_human",
        "rule_id": "rule-0104",
        "open_blocking_finding_ids": ["F-104", "F-202"],
        "budget": {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
    }
    evaluation = {
        "status": "waiting_human",
        "current_evaluation_id": "eval-0104",
        "current_acceptance_id": None,
        "waiting_human": {"evaluation_id": "eval-0104", "reason": "needs_human", "round_no": 1},
    }
    # Rich read/project model for 104a/104b.  The browser will actually submit
    # the evaluation decision through the confirmation dialog.
    hub_tasks = [
        task("T-RISK", "NEEDS_HUMAN", ["FAIL_EVAL"]),
        task("T-DRIFT", "NEEDS_HUMAN", ["FAIL_DRIFT"]),
        task(
            "T-FAIL",
            "FAILED",
            ["FAIL_EVAL", "FAIL_EVAL", "FAIL_EVAL"],
            error="worker crashed on contract check",
        ),
        task("T-OK", "DONE", ["PASS"]),
        task("P-EVALUATION", "NEEDS_HUMAN", [], limit=0),
    ]
    hub_tickets = [
        ticket("T-RISK", "TCK-R1", "DONE"),
        ticket("T-RISK", "TCK-R2", "DONE"),
        ticket("T-DRIFT", "TCK-D1", "FAILED"),
        ticket("T-FAIL", "TCK-F1", "FAILED"),
        ticket("T-OK", "TCK-OK", "DONE"),
        ticket("T-ORPH", "TCK-ORPH", "NEEDS_HUMAN"),
    ]
    new_run(
        runs,
        "run-104-hub",
        base_state(
            "run-104-hub",
            "needs_human",
            tasks=hub_tasks,
            tickets=hub_tickets,
            evaluation=evaluation,
        ),
        decision=decision,
    )

    # Stale-fingerprint and target-removal scenarios.
    for rid, task_id, ticket_id in [
        ("run-104-stale", "T-STALE", "TCK-STALE"),
        ("run-104-race", "T-RACE", "TCK-RACE"),
        ("run-104-dup", "T-DUP", "TCK-DUP"),
        ("run-104-done", "T-DONE", "TCK-DONE"),
        ("run-104-fault", "T-FAULT", "TCK-FAULT"),
        ("run-104-rerun", "T-RERUN", "TCK-RERUN"),
    ]:
        st = base_state(
            rid,
            "needs_human",
            tasks=[task(task_id, "NEEDS_HUMAN", ["FAIL_EVAL"])],
            tickets=[ticket(task_id, ticket_id, "DONE")],
        )
        new_run(runs, rid, st)
    new_run(runs, "run-104-pause", base_state("run-104-pause", "running"))

    # API/control-store protocol fixtures.
    for rid, status in [
        ("run-104-api", "paused"),
        ("run-104-concurrent", "paused"),
        ("run-104-commands", "paused"),
        ("run-104-badreview", "paused"),
    ]:
        new_run(runs, rid, base_state(rid, status))
    new_run(
        runs,
        "run-104-sealed",
        base_state("run-104-sealed", "paused"),
        manifest_extra={"sealed_at": "2026-12-22T05:00:00.000Z"},
    )
    bad = new_run(runs, "run-104-badmanifest", base_state("run-104-badmanifest", "paused"))
    (bad / "manifest.json").write_text("{broken json", encoding="utf-8")
    new_run(
        runs, "run-104-bom", base_state("run-104-bom", "paused"), manifest_extra={"note": "bom"}
    )
    (runs / "run-104-bom" / "manifest.json").write_bytes(
        b"\xef\xbb\xbf" + (runs / "run-104-bom" / "manifest.json").read_bytes()
    )


SERVICE_JS = r"""
import { createAppService } from "./src/ui/server/app-service.ts";
const service = createAppService({
  appInfo: { name: "SE ticket104 independent verifier", version: "0.0.0", platform: process.platform },
  runsDir: process.env.T104_RUNS_DIR, assetsDir: process.env.T104_ASSETS_DIR, secureCookies: false,
});
const address = await service.start();
process.stdout.write("TICKET104_SERVICE=" + JSON.stringify(address) + "\n");
const stop = async () => { try { await service.close(); } finally { process.exit(0); } };
process.on("SIGTERM", stop); process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
"""


class GatewayState:
    def __init__(self, port: int, log_path: Path) -> None:
        self.port, self.log_path = port, log_path
        self.lock = threading.Lock()
        self.hits: list[dict[str, Any]] = []
        self.delay_ms = 0
        self.force_control_status = 0
        self.drop_control = False
        self.log_file = log_path.open("a", encoding="utf-8")

    def control(self, query: dict[str, list[str]]) -> dict[str, Any]:
        with self.lock:
            if query.get("reset_hits") == ["1"]:
                self.hits.clear()
            if "delay_ms" in query:
                self.delay_ms = int(query["delay_ms"][0])
            if "force_control_status" in query:
                self.force_control_status = int(query["force_control_status"][0])
            if "drop_control" in query:
                self.drop_control = query["drop_control"][0] == "1"
            return {
                "hits": list(self.hits),
                "delay_ms": self.delay_ms,
                "force_control_status": self.force_control_status,
                "drop_control": self.drop_control,
            }

    def record(self, item: dict[str, Any]) -> None:
        with self.lock:
            self.hits.append(item)
            self.log_file.write(json.dumps(item, ensure_ascii=False) + "\n")
            self.log_file.flush()


class GatewayHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: GatewayState

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _handle(self, method: str) -> None:
        state = self.state
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/__control":
            payload = state.control(urllib.parse.parse_qs(parsed.query))
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else None
        is_control = (
            method == "POST"
            and parsed.path.startswith("/api/runs/")
            and parsed.path.endswith("/control")
        )
        if is_control and state.delay_ms:
            time.sleep(state.delay_ms / 1000.0)
        if is_control and state.drop_control:
            state.record(
                {
                    "method": method,
                    "path": self.path,
                    "status": 0,
                    "api": True,
                    "control": True,
                    "idempotencyKey": self.headers.get("Idempotency-Key"),
                    "dropped": True,
                    "body": body.decode("utf-8", "replace") if body else "",
                }
            )
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        upstream = http.client.HTTPConnection("127.0.0.1", state.port, timeout=35)
        status = 502
        headers: list[tuple[str, str]] = []
        response_body = (
            b'{"ok":false,"error":{"code":"INTERNAL_ERROR","message":"ticket104 gateway outage"}}'
        )
        try:
            if is_control and state.force_control_status:
                status = state.force_control_status
                headers = [("Content-Type", "application/json; charset=utf-8")]
                response_body = json.dumps(
                    {
                        "ok": False,
                        "error": {
                            "code": f"FORCED_{status}",
                            "message": "independent fault injection",
                        },
                    }
                ).encode("utf-8")
            else:
                forwarded = {
                    key: value
                    for key, value in self.headers.items()
                    if key.lower()
                    not in {
                        "host",
                        "connection",
                        "proxy-connection",
                        "accept-encoding",
                        "content-length",
                    }
                }
                forwarded["Host"] = f"127.0.0.1:{state.port}"
                forwarded["Accept-Encoding"] = "identity"
                if is_control:
                    forwarded["Origin"] = f"http://127.0.0.1:{state.port}"
                upstream.request(method, self.path, body=body, headers=forwarded)
                response = upstream.getresponse()
                status = response.status
                response_body = response.read()
                headers = [
                    (k, v)
                    for k, v in response.getheaders()
                    if k.lower()
                    not in {"transfer-encoding", "connection", "content-length", "keep-alive"}
                ]
        finally:
            upstream.close()
        item: dict[str, Any] = {
            "method": method,
            "path": self.path,
            "status": status,
            "api": parsed.path.startswith("/api/"),
        }
        if is_control:
            item.update(
                {
                    "control": True,
                    "idempotencyKey": self.headers.get("Idempotency-Key"),
                    "origin": self.headers.get("Origin"),
                    "contentType": self.headers.get("Content-Type"),
                    "body": body.decode("utf-8", "replace") if body else "",
                    "response": response_body.decode("utf-8", "replace")[:800],
                }
            )
        state.record(item)
        try:
            self.send_response(status)
            has_length = False
            for key, value in headers:
                if key.lower() == "content-length":
                    has_length = True
                self.send_header(key, value)
            if not has_length:
                self.send_header("Content-Length", str(len(response_body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(response_body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        self.close_connection = True

    def do_GET(self) -> None:
        self._handle("GET")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_POST(self) -> None:
        self._handle("POST")


class Gateway(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: GatewayState) -> None:
        self.state = state
        GatewayHandler.state = state
        super().__init__(("127.0.0.1", 0), GatewayHandler)


def find_chrome() -> str:
    candidates = [
        os.environ.get("TICKET_104_CHROME", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("Chromium/Edge not found for ticket 104 verifier")


def start_app_service(
    runs: Path, dist: Path, log_path: Path
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node not on PATH")
    env = os.environ.copy()
    env["T104_RUNS_DIR"], env["T104_ASSETS_DIR"] = str(runs), str(dist)
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            [node, "--input-type=module", "-e", SERVICE_JS],
            cwd=str(WORKTREE),
            env=env,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        line = proc.stdout.readline()
    if not line.startswith("TICKET104_SERVICE="):
        raise RuntimeError(
            f"app-service failed: {line!r}\n{log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}"
        )
    return proc, json.loads(line[len("TICKET104_SERVICE=") :])


def stop_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)


def gateway_request(port: int, path: str) -> dict[str, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return {
            "status": response.status,
            "headers": response.getheaders(),
            "body": response.read(),
        }
    finally:
        conn.close()


def raw_request(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        raw = response.read()
        try:
            parsed: Any = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = None
        return {
            "status": response.status,
            "headers": response.getheaders(),
            "raw": raw.decode("utf-8", "replace"),
            "json": parsed,
        }
    finally:
        conn.close()


def ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def stop_chrome(profile: Path, proc: subprocess.Popen[bytes] | None) -> None:
    if proc is not None and proc.poll() is None:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    marker = ps_quote(str(profile))
    script = (
        f"$p={marker}; Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like ('*' + $p + '*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )
    for _ in range(30):
        if not profile.exists():
            return
        try:
            shutil.rmtree(profile)
            return
        except OSError:
            time.sleep(0.15)


def chrome_ws_url(profile: Path) -> str:
    port_file = profile / "DevToolsActivePort"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + 20
    last: object = None
    while time.time() < deadline:
        if port_file.is_file():
            try:
                port = int(port_file.read_text(encoding="utf-8").splitlines()[0].strip())
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                    targets = json.loads(response.read().decode("utf-8"))
                pages = [
                    item
                    for item in targets
                    if item.get("type") == "page" and item.get("webSocketDebuggerUrl")
                ]
                if pages:
                    return str(pages[0]["webSocketDebuggerUrl"])
                last = targets
            except Exception as error:
                last = repr(error)
        time.sleep(0.12)
    raise RuntimeError(f"Chrome DevTools not ready: {last!r}")


def launch_browser(chrome: str, node: str, profile: Path, evidence_dir: Path) -> str:
    launcher = evidence_dir / "launch_browser.mjs"
    write_text(
        launcher,
        "import { spawn } from 'node:child_process';\n"
        "const [exe, profile] = process.argv.slice(2);\n"
        "const args = ['--headless=new', '--do-not-de-elevate', '--no-sandbox', '--disable-gpu', '--no-first-run', '--no-default-browser-check',\n"
        "  '--disable-extensions', '--disable-background-networking', '--disable-component-update', '--disable-sync',\n"
        "  '--disable-crash-reporter', '--disable-breakpad', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--window-size=1440,1100', 'about:blank'];\n"
        "const child = spawn(exe, args, { detached: true, stdio: 'ignore', windowsHide: true });\n"
        "child.unref(); console.log(JSON.stringify({ pid: child.pid }));\n",
    )
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    launched = subprocess.run(
        [node, str(launcher), chrome, str(profile)],
        cwd=str(evidence_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if launched.returncode != 0 or '"pid"' not in (launched.stdout or ""):
        raise RuntimeError(
            f"Chromium launch failed: {launched.returncode} {launched.stdout!r} {launched.stderr!r}"
        )
    return chrome_ws_url(profile)


def run_driver(
    evidence_dir: Path,
    gateway_port: int,
    cookie_name: str,
    cookie_value: str,
    runs: Path,
    chrome: str,
) -> dict[str, Any]:
    node = shutil.which("node")
    assert node
    profile = Path(tempfile.mkdtemp(prefix="t104-chrome-profile-"))
    driver = evidence_dir / "cdp_driver.mjs"
    write_text(driver, CDP_DRIVER)
    try:
        ws_url = launch_browser(chrome, node, profile, evidence_dir)
        env = os.environ.copy()
        env.update(
            {
                "T104_WS_URL": ws_url,
                "T104_ORIGIN": f"http://127.0.0.1:{gateway_port}",
                "T104_COOKIE": f"{cookie_name}={cookie_value}",
                "T104_RUNS": str(runs),
                "T104_ARTIFACTS": str(evidence_dir),
            }
        )
        stdout_log = evidence_dir / "browser-stdout.log"
        stderr_log = evidence_dir / "browser-stderr.log"
        timed_out = False
        with (
            stdout_log.open("w", encoding="utf-8") as stdout_file,
            stderr_log.open("w", encoding="utf-8") as stderr_file,
        ):
            proc = subprocess.Popen(
                [node, str(driver)],
                cwd=str(WORKTREE),
                env=env,
                stdout=stdout_file,
                stderr=stderr_file,
            )
            try:
                returncode = proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                returncode = proc.wait()
        stdout_text = stdout_log.read_text(encoding="utf-8", errors="replace")
        stderr_text = stderr_log.read_text(encoding="utf-8", errors="replace")
        line = next(
            (item for item in stdout_text.splitlines() if item.startswith("TICKET104_BROWSER=")),
            None,
        )
        if line is None:
            raise RuntimeError(
                f"CDP driver produced no result rc={returncode} timeout={timed_out}: {stderr_text[-2500:]}"
            )
        result = json.loads(line[len("TICKET104_BROWSER=") :])
        dump(evidence_dir / "browser-observations.json", result)
        if returncode != 0 or result.get("harnessError"):
            raise RuntimeError(
                f"CDP driver failed rc={returncode} timeout={timed_out}: {result.get('harnessError')} stderr={stderr_text[-1200:]}"
            )
        return result
    finally:
        stop_chrome(profile, None)


def run_gate(label: str, argv: list[str], cwd: Path, evidence_dir: Path) -> dict[str, Any]:
    started = time.time()
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
    )
    log = evidence_dir / f"gate-{label}.log"
    log.write_text(
        f"COMMAND: {argv!r}\nCWD: {cwd}\nEXIT: {proc.returncode}\n--- STDOUT ---\n{proc.stdout}\n--- STDERR ---\n{proc.stderr}\n",
        encoding="utf-8",
    )
    item = {
        "label": label,
        "command": argv,
        "cwd": str(cwd),
        "code": proc.returncode,
        "log": str(log),
        "seconds": round(time.time() - started, 2),
    }
    note("gate", **item)
    check(proc.returncode == 0, f"gate {label} exited {proc.returncode}; see {log}")
    return item


def run_gates(evidence_dir: Path, quick: bool) -> list[dict[str, Any]]:
    npm = "npm.cmd" if os.name == "nt" else "npm"
    npx = "npx.cmd" if os.name == "nt" else "npx"
    ui = WORKTREE / "src" / "ui"
    desktop = WORKTREE / "src" / "desktop"
    results: list[dict[str, Any]] = []
    results.append(run_gate("ui-build", [npm, "run", "build"], ui, evidence_dir))
    if quick:
        (evidence_dir / "QUICK-MODE-NOT-A-GATE.txt").write_text(
            "Quick mode is a development convenience and is not a completion gate.\n",
            encoding="utf-8",
        )
        return results
    results.append(run_gate("ui-tests", [npm, "test"], ui, evidence_dir))
    # src/ui declares TypeScript but no package.json typecheck script; invoke
    # the same installed compiler directly, matching ticket_101's gate.
    results.append(run_gate("ui-typecheck", [npx, "tsc", "--noEmit"], ui, evidence_dir))
    results.append(run_gate("desktop-build", [npm, "run", "build"], desktop, evidence_dir))
    results.append(run_gate("desktop-tests", [npm, "test"], desktop, evidence_dir))
    results.append(run_gate("desktop-typecheck", [npm, "run", "typecheck"], desktop, evidence_dir))
    results.append(run_gate("py-ruff", ["uv", "run", "ruff", "check", "."], WORKTREE, evidence_dir))
    results.append(run_gate("py-mypy", ["uv", "run", "mypy", "src/se"], WORKTREE, evidence_dir))
    results.append(run_gate("pytest-full", ["uv", "run", "pytest", "-q"], WORKTREE, evidence_dir))
    return results


def api_checks(
    address: dict[str, Any],
    gateway_state: GatewayState,
    runs: Path,
    evidence_dir: Path,
    cookie_header: str,
) -> list[str]:
    """Exercise the authentic HTTP boundary and inspect actual queue files."""
    port = int(address["port"])
    origin = f"http://127.0.0.1:{port}"
    # Reuse the HttpOnly session obtained from the one-shot public bootstrap
    # through the gateway; tickets are intentionally non-replayable.
    cookie = cookie_header
    log: list[dict[str, Any]] = []
    scenarios: list[str] = []

    def record(name: str, result: dict[str, Any]) -> None:
        log.append({"name": name, "status": result["status"], "response": result["raw"][:1200]})

    def get(path: str, *, cookie_value: str | None = cookie) -> dict[str, Any]:
        headers = {"Cookie": cookie_value} if cookie_value else {}
        return raw_request(port, "GET", path, headers=headers)

    def code(result: dict[str, Any]) -> str | None:
        body = result.get("json")
        return (
            body.get("error", {}).get("code")
            if isinstance(body, dict) and isinstance(body.get("error"), dict)
            else None
        )

    def post(
        run_id: str,
        key: str | None,
        payload: object,
        *,
        name: str,
        content_type: str | None = "application/json",
        origin_value: str | None = origin,
        cookie_value: str | None = cookie,
        raw_body: bytes | None = None,
        expected: int | None = None,
    ) -> dict[str, Any]:
        headers = {"Content-Type": content_type or ""}
        if origin_value is not None:
            headers["Origin"] = origin_value
        if cookie_value is not None:
            headers["Cookie"] = cookie_value
        if key is not None:
            headers["Idempotency-Key"] = key
        body = (
            raw_body
            if raw_body is not None
            else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        result = raw_request(
            port, "POST", f"/api/runs/{run_id}/control", body=body, headers=headers
        )
        record(name, result)
        if expected is not None:
            check(
                result["status"] == expected,
                f"{name}: expected HTTP {expected}, got {result['status']} {result['raw'][:300]}",
            )
        return result

    # Session, exact Origin, media type and JSON parsing are all enforced
    # before any command can reach the queue.
    r = get("/api/runs", cookie_value=None)
    record("unauth-get", r)
    check(
        r["status"] == 401 and code(r) == "UNAUTHENTICATED",
        f"unauthenticated GET: {r['status']} {r['raw']}",
    )
    probe_key = str(uuid.uuid4())
    r = post(
        "run-104-api",
        probe_key,
        {"type": "resume"},
        name="no-origin",
        origin_value=None,
        expected=403,
    )
    check(code(r) == "FORBIDDEN", f"no Origin must be FORBIDDEN: {r['raw']}")
    r = post(
        "run-104-api",
        probe_key,
        {"type": "resume"},
        name="wrong-origin",
        origin_value="http://127.0.0.1:1",
        expected=403,
    )
    check(code(r) == "FORBIDDEN", f"wrong Origin must be FORBIDDEN: {r['raw']}")
    r = post(
        "run-104-api",
        probe_key,
        {"type": "resume"},
        name="wrong-media",
        content_type="text/plain",
        expected=415,
    )
    check(code(r) == "UNSUPPORTED_MEDIA_TYPE", f"wrong media type: {r['raw']}")
    r = post("run-104-api", probe_key, None, name="bad-json", raw_body=b"{not json", expected=400)
    check(code(r) == "BAD_REQUEST", f"bad JSON: {r['raw']}")
    r = post("run-104-api", None, {"type": "resume"}, name="missing-key", expected=400)
    check(code(r) == "INVALID_IDEMPOTENCY_KEY", f"missing key: {r['raw']}")
    for badkey in ["not-a-uuid", "../../escape", str(uuid.uuid4()) + "/suffix"]:
        r = post("run-104-api", badkey, {"type": "resume"}, name="bad-key", expected=400)
        check(code(r) == "INVALID_IDEMPOTENCY_KEY", f"bad key {badkey!r}: {r['raw']}")
    scenarios.append("auth/origin/media/json/key validation")

    bad_bodies: list[tuple[str, object]] = [
        ("not-object", []),
        ("missing-type", {}),
        ("unknown-type", {"type": "delete-everything"}),
        ("pause-nonbool", {"type": "pause", "kill_running": "true"}),
        ("resume-no-task-ok-but-extra", {"type": "resume"}),  # replaced below: this shape is valid
        ("rerun-no-id", {"type": "rerun-ticket"}),
        ("rerun-blank-id", {"type": "rerun-ticket", "task_id": "   "}),
        ("adj-no-id", {"type": "adjudicate", "decision": "accept", "reason": "why"}),
        (
            "adj-bad-decision",
            {"type": "adjudicate", "task_id": "T", "decision": "approve", "reason": "why"},
        ),
        ("adj-no-reason", {"type": "adjudicate", "task_id": "T", "decision": "accept"}),
        (
            "eval-no-id",
            {
                "type": "evaluation-decision",
                "decision": "accept",
                "reason": "why",
                "required_changes": [],
            },
        ),
        (
            "eval-bad-decision",
            {
                "type": "evaluation-decision",
                "evaluation_id": "e",
                "decision": "retry",
                "reason": "why",
                "required_changes": [],
            },
        ),
        (
            "eval-no-reason",
            {"type": "evaluation-decision", "evaluation_id": "e", "decision": "terminate"},
        ),
        (
            "eval-changes-string",
            {
                "type": "evaluation-decision",
                "evaluation_id": "e",
                "decision": "accept",
                "reason": "why",
                "required_changes": "one",
            },
        ),
        (
            "eval-blank-change",
            {
                "type": "evaluation-decision",
                "evaluation_id": "e",
                "decision": "accept",
                "reason": "why",
                "required_changes": ["ok", "  "],
            },
        ),
    ]
    for label, payload in bad_bodies:
        if label == "resume-no-task-ok-but-extra":
            continue
        key = str(uuid.uuid4())
        r = post(
            "run-104-badreview" if label.startswith("eval-") else "run-104-api",
            key,
            payload,
            name=label,
            expected=400,
        )
        check(
            code(r) in {"INVALID_TYPE", "INVALID_BODY", "BAD_REQUEST"},
            f"{label}: expected shape error, got {r['raw']}",
        )
        check(
            not (
                runs
                / ("run-104-badreview" if label.startswith("eval-") else "run-104-api")
                / "control"
                / f"{key}.json"
            ).exists(),
            f"{label}: invalid body created a queue file",
        )
    scenarios.append("malformed shapes rejected before write")

    canonical = [
        (
            "resume",
            {"type": "resume", "extra": "ignored", "kill_running": True},
            {"type": "resume"},
        ),
        ("pause-default", {"type": "pause"}, {"type": "pause", "kill_running": False}),
        (
            "pause-kill",
            {"type": "pause", "kill_running": True, "ignored": 9},
            {"type": "pause", "kill_running": True},
        ),
        (
            "rerun",
            {
                "type": "rerun-ticket",
                "task_id": "T-104",
                "ticket_id": "TCK-historical",
                "attempt": 7,
            },
            {"type": "rerun-ticket", "task_id": "T-104"},
        ),
        (
            "adjudicate",
            {
                "type": "adjudicate",
                "task_id": "T-104",
                "decision": "accept",
                "reason": "证据足够",
                "operator": "ignored",
            },
            {"type": "adjudicate", "task_id": "T-104", "decision": "accept", "reason": "证据足够"},
        ),
        (
            "eval-accept",
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-104",
                "decision": "accept",
                "reason": "接受风险",
                "required_changes": ["补充回滚证据", "保留审阅记录"],
                "extra": 1,
            },
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-104",
                "decision": "accept",
                "reason": "接受风险",
                "required_changes": ["补充回滚证据", "保留审阅记录"],
            },
        ),
        (
            "eval-revision",
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-104",
                "decision": "request_revision",
                "reason": "继续修改",
                "required_changes": ["修复边界"],
            },
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-104",
                "decision": "request_revision",
                "reason": "继续修改",
                "required_changes": ["修复边界"],
            },
        ),
        (
            "eval-terminate",
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-104",
                "decision": "terminate",
                "reason": "停止",
                "required_changes": [],
                "ignore_me": True,
            },
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-104",
                "decision": "terminate",
                "reason": "停止",
                "required_changes": [],
            },
        ),
    ]
    state_path = runs / "run-104-commands" / "state.json"
    before_state = sha_file(state_path)
    written: dict[str, Path] = {}
    keys_by_name: dict[str, str] = {}
    for name, payload, expected in canonical:
        key = str(uuid.uuid4())
        keys_by_name[name] = key
        r = post("run-104-commands", key, payload, name="canonical-" + name, expected=202)
        target = runs / "run-104-commands" / "control" / f"{key}.json"
        written[name] = target
        check(
            r["json"] == {"ok": True, "file": f"{key}.json"}, f"{name}: queue response {r['raw']}"
        )
        check(target.is_file(), f"{name}: direct child control/<uuid>.json missing")
        check(
            json.loads(target.read_text(encoding="utf-8")) == expected,
            f"{name}: non-canonical stored command {target.read_text(encoding='utf-8')}",
        )
        check(
            target.read_text(encoding="utf-8").count("\n") == 1,
            f"{name}: command file must be one compact JSON document + newline",
        )
    check(sha_file(state_path) == before_state, "queueing changed formal state.json")
    control_dir = runs / "run-104-commands" / "control"
    check(
        not (control_dir / "pending").exists(),
        "queue pollution: wrong control/pending directory exists",
    )
    check(
        not [p for p in control_dir.iterdir() if p.name.endswith(".tmp") or p.name.startswith(".")],
        "private temp files leaked after enqueue",
    )
    scenarios.append(
        "canonical command persistence for resume/pause/rerun/adjudicate/evaluation-decision"
    )

    # 409 pending never clobbers; 200 done takes precedence and does not queue.
    dup_key = keys_by_name["resume"]
    old_hash = sha_file(written["resume"])
    r = post(
        "run-104-commands",
        dup_key,
        {"type": "pause", "kill_running": True},
        name="duplicate-pending",
        expected=409,
    )
    check(code(r) == "DUPLICATE_PENDING", f"duplicate pending code: {r['raw']}")
    check(
        sha_file(written["resume"]) == old_hash
        and json.loads(written["resume"].read_text(encoding="utf-8")) == {"type": "resume"},
        "409 overwrote existing pending bytes",
    )
    done = control_dir / "done"
    done.mkdir(parents=True, exist_ok=True)
    marker = '{"marker":"done-kept-by-test"}\n'
    write_text(done / f"{dup_key}.json", marker)
    r = post(
        "run-104-commands",
        dup_key,
        {"type": "rerun-ticket", "task_id": "other"},
        name="done-precedence",
        expected=200,
    )
    check(r["json"] == {"ok": True, "status": "already_processed"}, f"done response: {r['raw']}")
    check(
        sha_file(written["resume"]) == old_hash
        and sha_file(done / f"{dup_key}.json")
        == hashlib.sha256(marker.encode("utf-8")).hexdigest(),
        "200 done path modified queue files",
    )
    fresh = str(uuid.uuid4())
    write_text(done / f"{fresh}.json", '{"type":"resume"}\n')
    r = post("run-104-commands", fresh, {"type": "pause"}, name="done-only", expected=200)
    check(
        r["json"] == {"ok": True, "status": "already_processed"}, f"done-only response: {r['raw']}"
    )
    check(
        not (control_dir / f"{fresh}.json").exists(),
        "already processed key created a new pending file",
    )
    scenarios.append(
        "409 DUPLICATE_PENDING preserves bytes; 200 already_processed has done precedence"
    )

    # File system and manifest gates.
    guarded_key = str(uuid.uuid4())
    for rid, expected_status, expected_code in [
        ("run-104-sealed", 409, "RUN_SEALED"),
        ("run-104-badmanifest", 500, "MANIFEST_UNREADABLE"),
        ("run-104-missing-run", 404, "NOT_FOUND"),
    ]:
        r = post(rid, guarded_key, {"type": "resume"}, name=rid, expected=expected_status)
        check(code(r) == expected_code, f"{rid}: {r['status']} {r['raw']}")
        if expected_status != 404:
            check(
                not (runs / rid / "control" / f"{guarded_key}.json").exists(),
                f"{rid}: guarded command reached queue",
            )
    r = post(
        "run-104-bom", str(uuid.uuid4()), {"type": "resume"}, name="bom-manifest", expected=202
    )
    check(r["json"].get("ok") is True, f"UTF-8 BOM manifest rejected: {r['raw']}")
    scenarios.append("sealed / invalid manifest / missing run gates and BOM acceptance")

    # Actual same-key concurrency: one hard-link publisher wins, nothing is
    # overwritten by the loser, and no temp file remains.
    conc_key = str(uuid.uuid4())
    barrier = threading.Barrier(2)
    outcomes: list[dict[str, Any]] = []
    lock = threading.Lock()
    candidates = [
        ({"type": "resume"}, {"type": "resume"}),
        ({"type": "pause", "kill_running": True}, {"type": "pause", "kill_running": True}),
    ]

    def racer(index: int) -> None:
        barrier.wait()
        headers = {
            "Content-Type": "application/json",
            "Origin": origin,
            "Cookie": cookie,
            "Idempotency-Key": conc_key,
        }
        result = raw_request(
            port,
            "POST",
            "/api/runs/run-104-concurrent/control",
            body=json.dumps(candidates[index][0]).encode(),
            headers=headers,
        )
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=racer, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    check(len(outcomes) == 2, "concurrent requests did not both finish")
    for outcome in outcomes:
        log.append(
            {"name": "concurrent", "status": outcome["status"], "response": outcome["raw"][:1200]}
        )
    check(
        sorted(o["status"] for o in outcomes) == [202, 409],
        f"concurrent statuses {[o['status'] for o in outcomes]} {[o['raw'] for o in outcomes]}",
    )
    conc_path = runs / "run-104-concurrent" / "control" / f"{conc_key}.json"
    stored = json.loads(conc_path.read_text(encoding="utf-8"))
    check(
        stored in [value for _, value in candidates],
        f"concurrent winner has unexpected command {stored}",
    )
    conc_dir = runs / "run-104-concurrent" / "control"
    check(
        not [p for p in conc_dir.iterdir() if p.name.startswith(".") or p.name.endswith(".tmp")],
        "concurrent publish leaked temp files",
    )
    scenarios.append("same-key concurrency publishes exactly one command without overwrite")

    # The rejection sidecar location is the real orchestrator protocol and is
    # readable through the public data endpoint used by UI outcome checks.
    rejected_key = str(uuid.uuid4())
    rejection = {
        "code": "EVAL_RISK_UNVERIFIED",
        "message": "阻断证据尚未解决",
        "at": "2026-12-22T12:00:00.000Z",
    }
    dump(
        runs / "run-104-commands" / "control" / "rejected" / f"{rejected_key}.reason.json",
        rejection,
    )
    r = get(f"/api/runs/run-104-commands/data/control/rejected/{rejected_key}.reason.json")
    record("rejection-sidecar-read", r)
    check(r["status"] == 200, f"rejection sidecar not readable: {r['status']} {r['raw']}")
    body = r["json"]["data"]["content"]
    check(json.loads(body)["code"] == "EVAL_RISK_UNVERIFIED", f"rejection content mismatch: {body}")
    dump(evidence_dir / "api-log.json", {"requests": log, "scenarios": scenarios})
    return scenarios


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument(
        "--quick", action="store_true", help="development-only: build UI, skip full gates"
    )
    parser.add_argument(
        "--skip-gates",
        action="store_true",
        help="internal iteration only; never used for D-098 evidence",
    )
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    evidence_dir = (
        args.evidence_dir
        or (WORKTREE / ".se" / "ctx" / "night-stage2" / "step-14" / f"verify-{stamp}")
    ).resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    runs = evidence_dir / "runs"
    started = time.time()
    exit_code = 1
    error = ""
    service: subprocess.Popen[str] | None = None
    gateway: Gateway | None = None
    browser_checks: list[dict[str, Any]] = []
    try:
        note(
            "start",
            worktree=str(WORKTREE),
            evidence=str(evidence_dir),
            quick=args.quick,
            skipped_gates=args.skip_gates,
        )
        if not args.skip_gates:
            run_gates(evidence_dir, args.quick)
        build_fixtures(runs)
        dist = WORKTREE / "src" / "ui" / "dist"
        service, address = start_app_service(runs, dist, evidence_dir / "app-service-stderr.log")
        gateway_state = GatewayState(int(address["port"]), evidence_dir / "gateway-hits.jsonl")
        gateway = Gateway(gateway_state)
        threading.Thread(
            target=gateway.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()
        boot = urllib.parse.urlsplit(str(address["bootstrapUrl"]))
        boot_path = boot.path + ("?" + boot.query if boot.query else "")
        boot_result = gateway_request(int(gateway.server_address[1]), boot_path)
        cookies = [v for k, v in boot_result["headers"] if k.lower() == "set-cookie"]
        check(
            boot_result["status"] == 303 and cookies,
            f"bootstrap through gateway failed: {boot_result['status']}",
        )
        cookie_name, cookie_value = cookies[0].split(";", 1)[0].split("=", 1)

        api_results = api_checks(
            address, gateway_state, runs, evidence_dir, f"{cookie_name}={cookie_value}"
        )
        note("api-summary", scenarios=api_results)

        browser = run_driver(
            evidence_dir,
            int(gateway.server_address[1]),
            cookie_name,
            cookie_value,
            runs,
            find_chrome(),
        )
        browser_checks = browser.get("checks", [])
        dump(
            evidence_dir / "verification-summary.json",
            {
                "checks": CHECKS,
                "api": api_results,
                "browserChecks": browser_checks,
                "report": REPORT,
            },
        )
        note("browser-summary", checks=len(browser.get("checks", [])))
        exit_code = 0
        print(
            f"TICKET104 PASS checks={CHECKS} seconds={round(time.time() - started, 1)} evidence={evidence_dir}",
            flush=True,
        )
        return 0
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        import traceback

        trace = traceback.format_exc()
        (evidence_dir / "failure.txt").write_text(error + "\n" + trace, encoding="utf-8")
        print("TICKET104 FAIL " + error, file=sys.stderr, flush=True)
        print(trace, file=sys.stderr, flush=True)
        return 1
    finally:
        if gateway is not None:
            gateway.shutdown()
            gateway.server_close()
            gateway.state.log_file.close()
        stop_process(service)
        try:
            dump(
                evidence_dir / "verification-summary.json",
                {
                    "ok": exit_code == 0,
                    "error": error,
                    "checks": CHECKS,
                    "browserChecks": browser_checks,
                    "seconds": round(time.time() - started, 1),
                    "report": REPORT,
                },
            )
        except OSError:
            pass


# The browser driver is embedded so the verifier is one self-contained file.
# It talks only through Chromium's public CDP input/runtime APIs and the real
# HTTP service; no module-internal model, store, or React component is imported.
CDP_DRIVER = r"""
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

const origin = process.env.T104_ORIGIN;
const RUNS = process.env.T104_RUNS;
const ARTIFACTS = process.env.T104_ARTIFACTS;
const ws = new WebSocket(process.env.T104_WS_URL);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error('CDP WebSocket failed')); });
let seq = 0;
const pending = new Map();
const runtimeExceptions = [];
const consoleErrors = [];
const jsDialogs = [];
const checks = [];
ws.onmessage = (event) => {
  const message = JSON.parse(typeof event.data === 'string' ? event.data : Buffer.from(event.data).toString('utf8'));
  if (message.id !== undefined) {
    const item = pending.get(message.id); if (!item) return; pending.delete(message.id);
    message.error ? item.reject(new Error(`${item.method}: ${message.error.message}`)) : item.resolve(message.result);
    return;
  }
  if (message.method === 'Runtime.exceptionThrown') {
    const detail = message.params?.exceptionDetails;
    runtimeExceptions.push(detail?.exception?.description ?? detail?.text ?? JSON.stringify(detail));
  }
  if (message.method === 'Runtime.consoleAPICalled' && message.params?.type === 'error') {
    consoleErrors.push((message.params.args ?? []).map(a => a.value ?? a.description ?? '').join(' ').slice(0, 700));
  }
  if (message.method === 'Page.javascriptDialogOpening') {
    jsDialogs.push({type: message.params?.type, message: message.params?.message ?? '', url: message.params?.url ?? ''});
    send('Page.handleJavaScriptDialog', {accept: true}).catch(() => {});
  }
};
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq;
  const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP command timeout: ${method}`)); }, 15000);
  pending.set(id, {
    resolve: value => { clearTimeout(timer); resolve(value); },
    reject: error => { clearTimeout(timer); reject(error); },
    method,
  });
  ws.send(JSON.stringify({ id, method, params }));
});
const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms));
const ok = (condition, message) => { checks.push({ ok: !!condition, label: message }); if (!condition) throw new Error('ASSERT ' + message); };

const PRE = `
const clean = s => typeof s === 'string' ? s.replace(/\\s+/g, ' ').trim() : '';
const q = (s, r = document) => r.querySelector(s);
const qa = (s, r = document) => Array.from(r.querySelectorAll(s));
const txt = el => el ? clean(el.textContent) : '';
const rect = el => { if (!el) return null; const r = el.getBoundingClientRect(); return {x:r.x,y:r.y,width:r.width,height:r.height,left:r.left,right:r.right,top:r.top,bottom:r.bottom}; };
`;
async function evaluate(body) {
  const result = await send('Runtime.evaluate', {
    expression: `(() => { ${PRE}\n${body}\n})()`,
    returnByValue: true, awaitPromise: true, userGesture: true,
  });
  if (result.exceptionDetails) throw new Error('evaluate failed: ' + (result.exceptionDetails.exception?.description ?? result.exceptionDetails.text));
  return result.result.value;
}
async function waitFor(expression, label = expression, timeout = 12000) {
  const deadline = Date.now() + timeout;
  let lastError = '';
  while (Date.now() < deadline) {
    try { if (await evaluate(`return !!(${expression})`)) return; } catch (error) { lastError = String(error); }
    await sleep(55);
  }
  throw new Error(`waitFor timeout (${label}): ${lastError}`);
}
async function control(query) {
  const response = await fetch(origin + '/__control' + (query ? '?' + query : ''));
  if (!response.ok) throw new Error('gateway control failed ' + response.status);
  return response.json();
}
async function point(selector, contains = null, exact = false) {
  const result = await evaluate(`
    const list = Array.from(document.querySelectorAll(${JSON.stringify(selector)})).filter(el => {
      const wanted = ${JSON.stringify(contains)};
      if (wanted === null) return true;
      return ${exact ? 'txt(el) === wanted' : 'txt(el).includes(wanted)'};
    });
    const el = list.find(e => { const r=e.getBoundingClientRect(); const s=getComputedStyle(e); return r.width>0 && r.height>0 && s.display!=='none' && s.visibility!=='hidden'; });
    if (!el) return null;
    el.scrollIntoView({block:'center', inline:'center', behavior:'instant'});
    const r = el.getBoundingClientRect();
    return {x:r.x+r.width/2, y:r.y+r.height/2, text:txt(el), disabled:!!el.disabled};
  `);
  if (!result) throw new Error('visible click target missing: ' + selector + ' / ' + contains);
  if (result.disabled) throw new Error('click target disabled: ' + selector + ' / ' + result.text);
  return result;
}
async function click(selector, contains = null, exact = false) {
  const target = await point(selector, contains, exact);
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: target.x, y: target.y });
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: target.x, y: target.y, button: 'left', buttons: 1, clickCount: 1 });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: target.x, y: target.y, button: 'left', buttons: 0, clickCount: 1 });
  await sleep(160);
}
const KEYMAP = {
  Tab: ['Tab', 9], Escape: ['Escape', 27], Enter: ['Enter', 13], ' ': ['Space', 32], End: ['End', 35], Home: ['Home', 36],
};
async function key(name, modifiers = 0) {
  const [code, vk] = KEYMAP[name] ?? [name, name.length === 1 ? name.toUpperCase().charCodeAt(0) : 0];
  const base = { key: name, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers };
  await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base });
  if (name.length === 1 && !modifiers) await send('Input.dispatchKeyEvent', { type: 'char', ...base, text: name });
  if (name === 'Enter' && !modifiers) await send('Input.dispatchKeyEvent', { type: 'char', ...base, text: '\r' });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
  await sleep(90);
}
async function fill(selector, text) {
  await click(selector);
  await key('a', 2);
  await send('Input.insertText', { text });
  await sleep(140);
}
async function shot(name, fullPage = false) {
  let params = { format: 'png', fromSurface: true, captureBeyondViewport: fullPage };
  if (fullPage) {
    const metrics = await send('Page.getLayoutMetrics');
    const size = metrics.cssContentSize ?? metrics.contentSize;
    params.clip = { x: 0, y: 0, width: Math.ceil(size.width), height: Math.ceil(size.height), scale: 1 };
  }
  const result = await send('Page.captureScreenshot', params);
  fs.writeFileSync(path.join(ARTIFACTS, name), Buffer.from(result.data, 'base64'));
  return name;
}
async function metrics(width, height) {
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false, screenWidth: width, screenHeight: height });
  await sleep(160);
}
async function emulate(color = 'light', motion = 'no-preference') {
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: color }, { name: 'prefers-reduced-motion', value: motion }] });
  await sleep(160);
}

let navCounter = 0;
async function navigate(runId) {
  navCounter += 1;
  const url = `${origin}/runs/${runId}?tab=interventions&t104nav=${navCounter}`;
  await send('Page.navigate', { url });
  await waitFor(`document.querySelector('.iv-page') && document.querySelector('.iv-status')`, 'interventions shell');
  await waitFor(`document.querySelectorAll('.iv-todo').length > 0 || document.querySelector('.iv-empty')`, 'projected todos');
  await sleep(350);
}

async function snap() {
  return evaluate(`
    const el = q('.iv-context');
    const receipt = q('.iv-receipt');
    const dialog = q('.iv-confirm');
    const active = document.activeElement;
    const fieldset = q('.iv-form-card fieldset');
    const primary = q('.iv-primary');
    const page = q('.iv-page');
    const ps = primary ? getComputedStyle(primary) : null;
    const pageStyle = page ? getComputedStyle(page) : null;
    const bodyStyle = getComputedStyle(document.body);
    return {
      title: document.title, theme: document.documentElement.dataset.theme || null,
      themePreference: document.documentElement.dataset.themePreference || null,
      width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth,
      status: txt(q('.iv-status')),
      empty: txt(q('.iv-empty')),
      todos: qa('.iv-todo').map((e,i) => ({index:i, text:txt(e), title:txt(e.querySelector('strong')), source:txt(e.querySelector('small')), tag:txt(e.querySelector('em')), current:e.getAttribute('aria-current')==='true', dot:!!e.querySelector('.iv-draft-dot')})),
      context: el ? { className: el.className, title:txt(el.querySelector('h2')), text:txt(el), reason:txt(el.querySelector('.iv-reason')), facts:txt(el.querySelector('.iv-facts')), links:qa('button',el).map(txt) } : null,
      info: txt(q('.iv-info[role=note]')),
      orphan: txt(q('.iv-context-orphan')),
      footnote: txt(q('.iv-footnote')),
      form: !!q('.iv-form-card'),
      fieldsetDisabled: !!fieldset?.disabled,
      key: q('.iv-key')?.getAttribute('title') || null, keyShort: txt(q('.iv-key')),
      badges: qa('.iv-draft-meta .iv-badge').map(txt),
      choices: qa('input[name=intervention-choice]').map(e => ({value:e.value, checked:e.checked, disabled:e.disabled})),
      optionLabels: qa('.iv-option').map(txt),
      reason: q('#iv-reason')?.value ?? null, reasonPresent: !!q('#iv-reason'), reasonDisabled: !!q('#iv-reason')?.disabled,
      changes: q('#iv-changes')?.value ?? null, changesPresent: !!q('#iv-changes'), changesDisabled: !!q('#iv-changes')?.disabled,
      changesLabel: txt(q('label[for=iv-changes]')),
      killPresent: !!q('.iv-kill input[type=checkbox]'), killChecked: !!q('.iv-kill input[type=checkbox]')?.checked, killDisabled: !!q('.iv-kill input[type=checkbox]')?.disabled,
      primary: primary ? {text:txt(primary), disabled:primary.disabled, hidden:getComputedStyle(primary).display==='none'} : null,
      primaryStyle: ps ? {transitionDuration:ps.transitionDuration, transitionProperty:ps.transitionProperty, animationDuration:ps.animationDuration, backgroundColor:ps.backgroundColor, color:ps.color, outlineStyle:ps.outlineStyle, outlineWidth:ps.outlineWidth} : null,
      secondary: qa('.iv-secondary').map(e => ({text:txt(e), disabled:e.disabled})),
      quiet: qa('.iv-quiet').map(e => ({text:txt(e), disabled:e.disabled})),
      errorSummary: txt(q('.iv-error-summary')),
      errorRole: q('.iv-error-summary')?.getAttribute('role') || null,
      receipt: receipt ? {kind:receipt.getAttribute('data-kind'), role:receipt.getAttribute('role'), tabindex:receipt.getAttribute('tabindex'), title:txt(receipt.querySelector('strong')), text:txt(receipt)} : null,
      rejection: txt(q('.iv-rejection')),
      dialog: dialog ? {role:dialog.getAttribute('role'), modal:dialog.getAttribute('aria-modal'), labelledby:dialog.getAttribute('aria-labelledby'), describedby:dialog.getAttribute('aria-describedby'), title:txt(q('#'+dialog.getAttribute('aria-labelledby'))), detail:txt(q('#'+dialog.getAttribute('aria-describedby'))), text:txt(dialog), buttons:qa('button',dialog).map(txt)} : null,
      active: active ? {tag:active.tagName, cls:typeof active.className==='string'?active.className:'', id:active.id||'', role:active.getAttribute('role'), text:txt(active).slice(0,180), outlineStyle:getComputedStyle(active).outlineStyle, outlineWidth:getComputedStyle(active).outlineWidth, boxShadow:getComputedStyle(active).boxShadow} : null,
      pageStyle: pageStyle ? {backgroundColor:pageStyle.backgroundColor, color:pageStyle.color} : null,
      bodyStyle: {backgroundColor:bodyStyle.backgroundColor, color:bodyStyle.color},
      buttonsWithoutNames: qa('button').filter(b => { const r=b.getBoundingClientRect(); return r.width>0&&r.height>0&&!txt(b)&&!b.getAttribute('aria-label')&&!b.getAttribute('title'); }).length,
      radiosWithoutLabels: qa('input[type=radio]').filter(i => !(i.labels && i.labels.length)).length,
    };
  `);
}
const todoByText = (s, title) => { const t = s.todos.find(x => x.title === title); if (!t) throw new Error(`todo missing: ${title}; got ${s.todos.map(x=>x.title).join(' | ')}`); return t; };
const controlHits = async () => (await control('')).hits.filter(h => h.control);
const controlPost = async () => (await control('')).hits.filter(h => h.method === 'POST' && h.api && !h.control);

function jsonFile(file) { return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); }
function writeJson(file, value) { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, JSON.stringify(value, null, 2) + '\n'); }
function sha(file) { return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex'); }
function treeHash(root, skipControl = true) {
  const rows = [];
  const walk = (dir) => {
    for (const name of fs.readdirSync(dir).sort()) {
      if (skipControl && dir === path.join(root, 'control')) continue;
      if (skipControl && path.basename(path.dirname(dir)) === 'control' && dir.endsWith('control')) continue;
      const full = path.join(dir, name); const rel = path.relative(root, full).replaceAll('\\', '/');
      if (skipControl && (rel === 'control' || rel.startsWith('control/'))) continue;
      const st = fs.statSync(full); st.isDirectory() ? walk(full) : rows.push(`${rel}:${sha(full)}`);
    }
  };
  walk(root); return crypto.createHash('sha256').update(rows.join('\n')).digest('hex');
}

const result = { startedAt: new Date().toISOString(), checks, exceptions: runtimeExceptions, consoleErrors };
try {
  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  const sessionValue = process.env.T104_COOKIE.split('=').slice(1).join('=');
  await send('Network.setCookie', { name: 'se_session', value: sessionValue, url: origin + '/', httpOnly: true, sameSite: 'Strict' });
  await send('Page.addScriptToEvaluateOnNewDocument', {
    source: `(() => { const original = Crypto.prototype.randomUUID; Object.defineProperty(Crypto.prototype, 'randomUUID', { configurable: true, value: function() { return (typeof window !== 'undefined' && window.__t104ForceKey) || original.call(this); } }); })();`,
  });
  await metrics(1440, 1020);
  await emulate('light');

  // ---------- 104b: read-only hub, real themes, keyboard, accessibility ----------
  await navigate('run-104-hub');
  let s = await snap();
  ok(s.status.includes('等待人工'), 'hub status is needs_human');
  const hubTitles = ['评价等你作出取舍', '任务 T-RISK 等待人工裁决', '任务 T-RISK 可重跑', '任务 T-DRIFT 等待人工裁决', '任务 T-DRIFT 可重跑', '任务 T-FAIL 执行失败', '票 TCK-ORPH 等待人工处理'];
  for (const title of hubTitles) todoByText(s, title);
  ok(s.todos.length === hubTitles.length, 'hub projects exactly seven intervention items');
  ok(!s.todos.some(t => t.title.includes('T-OK') || t.title.includes('P-EVALUATION') || t.title.includes('T-FAIL 可重跑')), 'completed/evaluation-control/no-budget items are filtered');
  ok(s.todos[0].current && s.context?.title === '评价等你作出取舍', 'first actionable evaluation is selected');
  ok(s.choices.map(c => c.value).sort().join(',') === 'accept,request_revision,terminate', 'blocked evaluation presents accept/request_revision/terminate');
  ok(s.context.facts.includes('rule-0104') && s.context.facts.includes('F-104') && s.context.facts.includes('F-202'), 'evaluation facts expose rule and blocking findings');
  ok(s.choices.some(c => c.value === 'accept' && s.optionLabels.some(l => l.includes('需二次确认'))), 'blocked accept is marked as risk confirmation');
  ok(s.buttonsWithoutNames === 0 && s.radiosWithoutLabels === 0, 'visible buttons and radio controls have accessible names/labels');

  // Real mouse theme selection, explicit light/dark screenshots and computed contrast.
  await click('.run-theme__option', '浅色', true);
  await waitFor(`document.documentElement.dataset.theme==='light' && document.documentElement.dataset.themePreference==='light'`, 'explicit light theme');
  const light = await snap();
  await shot('104-hub-light-1440.png', true);
  await click('.run-theme__option', '深色', true);
  await waitFor(`document.documentElement.dataset.theme==='dark' && document.documentElement.dataset.themePreference==='dark'`, 'explicit dark theme');
  const dark = await snap();
  await shot('104-hub-dark-1440.png', true);
  ok(light.pageStyle.backgroundColor !== dark.pageStyle.backgroundColor || light.pageStyle.color !== dark.pageStyle.color, 'light and dark produce distinct computed theme colors');
  ok(light.primaryStyle.backgroundColor !== dark.primaryStyle.backgroundColor, 'primary action changes computed palette with theme');
  await emulate('dark');
  await click('.run-theme__option', '跟随系统', true);
  await waitFor(`document.documentElement.dataset.themePreference==='system' && document.documentElement.dataset.theme==='dark'`, 'system follows dark');
  await shot('104-hub-system-dark-1440.png', true);
  await emulate('light');
  await waitFor(`document.documentElement.dataset.themePreference==='system' && document.documentElement.dataset.theme==='light'`, 'system follows light media change');
  ok(true, 'theme choices: explicit light, explicit dark, system live follow');

  // Reduced motion must remove transitions/animations from the main actions.
  await click('.run-theme__option', '浅色', true);
  await emulate('light', 'reduce');
  const reduced = await snap();
  const durationZero = (v) => String(v).split(',').every(x => x.trim() === '0s');
  ok(durationZero(reduced.primaryStyle.transitionDuration) && durationZero(reduced.primaryStyle.animationDuration), 'prefers-reduced-motion reduces primary transition and animation durations to zero');
  await emulate('light', 'no-preference');

  // Narrow viewport: full-page screenshots in both themes and no horizontal overflow.
  await metrics(390, 844);
  await click('.run-theme__option', '浅色', true);
  const narrowLight = await snap();
  ok(narrowLight.width === 390 && narrowLight.scrollWidth <= 391, `narrow light viewport has no horizontal overflow: ${narrowLight.scrollWidth}`);
  await shot('104-hub-narrow-light-390.png', true);
  await click('.run-theme__option', '深色', true);
  const narrowDark = await snap();
  ok(narrowDark.width === 390 && narrowDark.scrollWidth <= 391, `narrow dark viewport has no horizontal overflow: ${narrowDark.scrollWidth}`);
  await shot('104-hub-narrow-dark-390.png', true);
  ok(true, '390px light/dark full-page screenshots captured');
  await metrics(1440, 1020);
  await click('.run-theme__option', '浅色', true);

  // Real keyboard Tab traversal + Enter selection + visible focus indicator.
  await navigate('run-104-hub');
  let reached = false;
  const tabTrace = [];
  for (let i = 0; i < 80; i++) {
    await key('Tab');
    const active = await evaluate(`const e=document.activeElement; return {tag:e?.tagName||'', cls:typeof e?.className==='string'?e.className:'', text:txt(e), isRisk:!!e?.matches?.('.iv-todo') && txt(e).includes('任务 T-RISK 等待人工裁决')};`);
    tabTrace.push(active.tag + ':' + active.text.slice(0, 34));
    if (active.isRisk) { reached = true; break; }
  }
  ok(reached, 'Tab traversal reaches the T-RISK intervention');
  const focusStyle = await evaluate(`const e=document.activeElement; const s=getComputedStyle(e); return {outlineStyle:s.outlineStyle,outlineWidth:s.outlineWidth,boxShadow:s.boxShadow,text:txt(e)};`);
  ok((focusStyle.outlineStyle !== 'none' && parseFloat(focusStyle.outlineWidth) > 0) || focusStyle.boxShadow !== 'none', 'keyboard focus has a visible outline/box-shadow');
  await key('Enter');
  await waitFor(`document.querySelector('.iv-context h2')?.textContent.includes('T-RISK')`, 'Enter selects focused todo');
  s = await snap();
  ok(s.context.title.includes('T-RISK') && todoByText(s, '任务 T-RISK 等待人工裁决').current, 'Enter on focused todo changes selection');
  await shot('104-keyboard-todo-focus-1440.png');
  ok(true, 'keyboard Tab + Enter selection recorded');

  // Option filtering: drift loses accept; rerun is non-risk and scoped; read-only items have no form.
  await click('.iv-todo', '任务 T-DRIFT 等待人工裁决');
  s = await snap();
  ok(s.choices.map(c => c.value).sort().join(',') === 'reject,retry', 'drift adjudication removes accept but keeps reject/retry');
  await click('.iv-todo', '任务 T-RISK 可重跑');
  s = await snap();
  ok(s.choices.map(c => c.value).join(',') === 'rerun-ticket' && !s.reasonPresent && !s.changesPresent, 'rerun card offers only non-risk rerun-ticket without reason/changes');
  for (const title of ['任务 T-FAIL 执行失败', '票 TCK-ORPH 等待人工处理']) {
    await click('.iv-todo', title);
    s = await snap();
    writeJson(path.join(ARTIFACTS, 'readonly-observations.json'), s);
    ok(s.choices.length === 0 && !s.reasonPresent && !s.changesPresent
      && (!s.primary || s.primary.disabled) && (s.info.length > 0 || /没有|只读|暂无/.test(s.footnote)),
      `${title} is read-only without executable command controls and explains why`);
  }
  await shot('104-readonly-failed-1440.png', true);

  // Task accept is a destructive/risk choice: inspect real confirmation copy, Escape preserves draft.
  await click('.iv-todo', '任务 T-RISK 等待人工裁决');
  await click('input[name=intervention-choice][value=accept]');
  await fill('#iv-reason', '接受规范风险，保留独立审计记录');
  s = await snap();
  const taskKey = s.key;
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`!!document.querySelector('.iv-confirm')`, 'task risk confirmation');
  s = await snap();
  ok(s.dialog?.role === 'alertdialog' && s.dialog.modal === 'true', 'task risk uses modal alertdialog');
  ok(s.dialog.labelledby === 'iv-confirm-title' && s.dialog.describedby === 'iv-confirm-detail' && s.dialog.title.includes('T-RISK'), 'task confirmation title is wired with aria-labelledby');
  ok(s.dialog.detail.includes('accept') || s.dialog.detail.includes('人工接受任务结果'), 'task confirmation summarises chosen option');
  ok(s.dialog.detail.includes('接受规范风险，保留独立审计记录'), 'confirmation shows trimmed reason');
  ok(s.active?.cls.includes('iv-danger'), 'confirmation moves focus to destructive action');
  ok((await controlHits()).length === 0, 'opening confirmation does not enqueue');
  await shot('104-task-risk-confirm-1440.png');
  await key('Escape');
  await waitFor(`!document.querySelector('.iv-confirm')`, 'Escape closes confirmation');
  s = await snap();
  ok(s.key === taskKey && s.reason === '接受规范风险，保留独立审计记录' && s.primary && !s.primary.disabled, 'Escape cancels without losing choice/reason/key');
  ok(s.dialog === null && (await controlHits()).length === 0, 'Escape never submits');
  ok(true, 'task accept confirmation, focus and Escape cancellation verified');

  // ---------- 104a/104b: evaluation validation → confirmation → pending → rejection note ----------
  // Escape cancels the confirmation but deliberately keeps the unsaved draft.
  // A same-tab navigation now triggers the browser's native leave warning.
  const beforeLeaveDialogs = jsDialogs.length;
  await navigate('run-104-hub');
  writeJson(path.join(ARTIFACTS, 'native-leave-dialog.json'), jsDialogs.at(-1));
  ok(jsDialogs.length === beforeLeaveDialogs + 1 && jsDialogs.at(-1).type === 'beforeunload', 'switching with an unsaved draft presents a native leave confirmation');
  await click('.iv-todo', '评价等你作出取舍');
  s = await snap();
  // Independent baseline finding: a draft is created from the first partial
  // snapshot and is already stale when decision.json arrives. The readonly
  // draft has no choice/reason, so the conditionally rendered discard action
  // is absent too. Record the actual observations and fail honestly; the
  // downstream matrix remains in this script for a fixed implementation.
  if (s.badges.some(b => b.includes('草稿基于旧状态'))) {
    checks.push({ ok: false, label: 'fresh risk evaluation draft is current before any user edit (not created from a partial snapshot)' });
    writeJson(path.join(ARTIFACTS, 'baseline-stale-draft.json'), s);
    result.assertionFailures = checks.filter(check => typeof check === 'object' && check.ok === false);
    throw new Error('ASSERT risk evaluation draft is already stale before the first user edit; fieldset disabled and no discard action is rendered');
  }
  const evalKey = s.key;
  ok(!!evalKey && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(evalKey), 'draft exposes a canonical lowercase UUIDv4 idempotency key');
  const formalBefore = treeHash(path.join(RUNS, 'run-104-hub'));
  await click('input[name=intervention-choice][value=accept]');
  writeJson(path.join(ARTIFACTS, 'evaluation-after-choice.json'), await snap());
  await fill('#iv-reason', '风险已在独立审阅中接受');
  ok((await snap()).changesPresent && (await snap()).changesLabel.includes('必须坚持'), 'risk evaluation accept exposes required downstream conditions');
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`!!document.querySelector('.iv-error-summary') && document.activeElement===document.querySelector('.iv-error-summary')`, 'required condition error focus');
  s = await snap();
  ok(s.dialog === null && s.primary && !s.primary.disabled, 'missing required downstream conditions blocks confirmation');
  ok(s.errorRole === 'alert' && s.errorSummary.includes('每行一条') || s.errorSummary.length > 0, 'validation error is announced through role=alert');
  ok(s.active?.cls.includes('iv-error-summary'), 'validation summary receives focus');
  ok((await controlHits()).length === 0, 'validation failure sends no control POST');
  await shot('104-evaluation-validation-1440.png', true);
  await fill('#iv-changes', '\n  补充回滚证据  \n\n 保留独立审阅记录 \n');
  s = await snap();
  ok(s.key !== evalKey && /^[0-9a-f-]{36}$/.test(s.key), 'editing draft rotates idempotency key');
  const finalEvalKey = s.key;
  const desiredReason = '风险已在独立审阅中接受';
  const desiredChanges = ['补充回滚证据', '保留独立审阅记录'];
  await click('.iv-primary');
  await waitFor(`!!document.querySelector('.iv-confirm')`, 'evaluation accept confirmation');
  s = await snap();
  ok(s.dialog.role === 'alertdialog' && s.dialog.modal === 'true', 'risk evaluation accept uses alertdialog');
  ok(s.dialog.title.includes('评价等你作出取舍'), 'evaluation dialog names target title');
  ok(s.dialog.detail.includes(evalKey !== finalEvalKey ? 'eval-0104' : 'eval-0104') || s.dialog.detail.includes('eval-0104'), 'dialog includes exact evaluation target');
  ok(s.dialog.detail.includes('接受当前方案'), 'dialog includes selected option label');
  ok(s.dialog.detail.includes('必须坚持的下游条件'), 'dialog includes condition-summary label');
  ok(s.dialog.detail.includes(desiredChanges[0]) && s.dialog.detail.includes(desiredChanges[1]), 'dialog includes parsed line conditions');
  ok(s.dialog.detail.includes(desiredReason), 'dialog includes trimmed reason');
  ok(s.active?.cls.includes('iv-danger'), 'evaluation dialog focuses confirm danger button');
  ok((await controlHits()).length === 0, 'evaluation dialog does not enqueue before confirm');
  await shot('104-evaluation-confirm-1440.png', true);
  await control('delay_ms=1300');
  await click('.iv-danger');
  await waitFor(`document.querySelector('.iv-primary')?.textContent.includes('提交中')`, 'pending state during delayed request', 3000);
  s = await snap();
  ok(s.primary.disabled && s.primary.text.includes('提交中') && s.fieldsetDisabled, 'in-flight draft locks fields and marks 提交中');
  ok(s.dialog === null, 'confirmation closes into pending receipt');
  await shot('104-evaluation-submitting-1440.png', true);
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='submitted'`, 'evaluation submitted receipt', 10000);
  await control('delay_ms=0');
  s = await snap();
  ok(s.receipt.kind === 'submitted' && s.receipt.role === 'status' && s.receipt.title === '已提交，等待编排器处理，尚未生效', 'pending receipt exact title/role');
  ok(s.receipt.text.includes(`control/${finalEvalKey}.json`), 'receipt names actual queue file');
  ok(s.fieldsetDisabled && s.primary.disabled && s.key === finalEvalKey, 'submitted draft remains locked on original key');
  ok(s.choices.find(c => c.value === 'accept')?.checked && s.reason === desiredReason && s.changes?.includes(desiredChanges[0]), 'submitted form keeps selected option and entered values visible');
  ok(s.secondary.some(b => b.text === '刷新并核对结果') && s.quiet.length === 0, 'locked pending receipt offers only refresh/check action');
  const evalFile = path.join(RUNS, 'run-104-hub', 'control', `${finalEvalKey}.json`);
  ok(fs.existsSync(evalFile), 'real app-service persisted direct child queue file');
  const expectedEval = { type: 'evaluation-decision', evaluation_id: 'eval-0104', decision: 'accept', reason: desiredReason, required_changes: desiredChanges };
  ok(JSON.stringify(jsonFile(evalFile)) === JSON.stringify(expectedEval), 'persisted evaluation-decision has exact canonical semantic body');
  let hits = await controlHits();
  ok(hits.length === 1 && hits[0].status === 202 && hits[0].idempotencyKey === finalEvalKey && JSON.stringify(JSON.parse(hits[0].body)) === JSON.stringify(expectedEval), 'browser sent one POST with same Idempotency-Key and canonical body');
  ok(hits[0].path === '/api/runs/run-104-hub/control', 'browser posted to real run control endpoint');
  ok(fs.readdirSync(path.join(RUNS, 'run-104-hub', 'control')).filter(n => n.endsWith('.tmp') || n.startsWith('.')).length === 0, 'no temp queue file remains after browser submit');
  ok(treeHash(path.join(RUNS, 'run-104-hub')) === formalBefore, 'submitting queue command does not alter formal run data');
  await shot('104-evaluation-pending-1440.png', true);

  // A real sidecar in the orchestrator's rejected directory is surfaced by refresh, without changing formal state or unlocking.
  const rejectionFile = path.join(RUNS, 'run-104-hub', 'control', 'rejected', `${finalEvalKey}.reason.json`);
  writeJson(rejectionFile, { code: 'EVAL_RISK_UNVERIFIED', message: '阻断证据尚未解决', at: '2026-12-22T12:00:00.000Z' });
  await control('reset_hits=1');
  await click('.iv-receipt .iv-secondary');
  await waitFor(`(document.querySelector('.iv-rejection')?.textContent||'').includes('EVAL_RISK_UNVERIFIED')`, 'orchestrator rejection explanation');
  s = await snap();
  ok(s.receipt.kind === 'submitted' && s.receipt.title.includes('尚未生效'), 'rejection note does not rewrite queued receipt');
  ok(s.rejection.includes('EVAL_RISK_UNVERIFIED') && s.rejection.includes('阻断证据尚未解决'), 'rejection displays real code and message from sidecar');
  ok(s.fieldsetDisabled && s.primary.disabled && s.key === finalEvalKey, 'semantic rejection keeps failed-risk draft locked and same key');
  hits = await controlHits();
  ok(hits.filter(h => h.control && h.method === 'POST').length === 0, 'refresh/check does not re-POST rejected key');
  ok(treeHash(path.join(RUNS, 'run-104-hub')) === formalBefore, 'orchestrator rejection note alone changes no formal state');
  await shot('104-evaluation-semantic-rejected-1440.png', true);
  ok(true, 'evaluation accept validation, confirmation summary, pending lock, canonical queue body, rejection explanation all verified');

  // ---------- 104b: pause non-destructive default, destructive confirmation, Escape ----------
  await navigate('run-104-pause');
  s = await snap();
  ok(s.todos.length === 1 && s.choices.map(c => c.value).join(',') === 'pause', 'running run projects only pause intervention');
  ok(s.killPresent && !s.killChecked && !s.reasonPresent && !s.changesPresent, 'pause defaults kill_running unchecked without reason/changes fields');
  await click('.iv-kill input[type=checkbox]');
  ok((await snap()).killChecked, 'pause kill checkbox is really checkable');
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`!!document.querySelector('.iv-confirm')`, 'pause kill confirmation');
  s = await snap();
  ok(s.dialog.role === 'alertdialog' && s.dialog.detail.includes('中断选项') && s.dialog.detail.includes('已勾选'), 'pause+kill confirmation includes interruption summary');
  ok(s.active?.cls.includes('iv-danger') && (await controlHits()).length === 0, 'pause danger is focused and not yet submitted');
  await shot('104-pause-kill-confirm-1440.png', true);
  await key('Escape');
  await waitFor(`!document.querySelector('.iv-confirm')`, 'Escape closes pause kill dialog');
  await click('.iv-kill input[type=checkbox]');
  ok(!(await snap()).killChecked, 'Escape preserved checked state until user explicitly unchecks');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='submitted'`, 'non-destructive pause receipt');
  s = await snap();
  ok(s.dialog === null && s.fieldsetDisabled && s.receipt.title.includes('尚未生效'), 'unchecked pause submits without confirmation and locks pending');
  hits = await controlHits();
  ok(hits.length === 1 && JSON.stringify(JSON.parse(hits[0].body)) === JSON.stringify({ type: 'pause', kill_running: false }), 'unchecked pause persists kill_running:false');
  ok(fs.readFileSync(path.join(RUNS, 'run-104-pause', 'control', `${s.key}.json`), 'utf8').trim() === '{"type":"pause","kill_running":false}', 'pause default persisted exactly without UI-only fields');
  await shot('104-pause-pending-1440.png', true);
  ok(true, 'pause default false, kill summary, confirmation Escape, pending lock verified');

  // ---------- 104b: rerun is non-risk and sends only task_id ----------
  await navigate('run-104-rerun');
  await click('.iv-todo', '任务 T-RERUN 可重跑');
  s = await snap();
  ok(s.choices.map(c => c.value).join(',') === 'rerun-ticket' && !s.reasonPresent && !s.changesPresent, 'rerun uses only non-risk choice and no reason');
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='submitted'`, 'rerun pending');
  s = await snap();
  ok(s.dialog === null && s.receipt.title.includes('尚未生效') && s.fieldsetDisabled, 'rerun skips risk dialog and locks');
  const rerunFile = path.join(RUNS, 'run-104-rerun', 'control', `${s.key}.json`);
  ok(fs.readFileSync(rerunFile, 'utf8').trim() === '{"type":"rerun-ticket","task_id":"T-RERUN"}', 'rerun queue file contains canonical task_id only (no ticket/attempt)');
  await shot('104-rerun-pending-1440.png', true);
  ok(true, 'rerun-ticket real canonical submission verified');

  // ---------- 104c: deterministic idempotency through real browser + real backend ----------
  const fixedDup = '00000000-0000-4000-8000-000000000104';
  await navigate('run-104-dup');
  await evaluate(`window.__t104ForceKey=${JSON.stringify(fixedDup)}; return true;`);
  await click('.iv-todo', '任务 T-DUP 等待人工裁决');
  await click('input[name=intervention-choice][value=retry]');
  await fill('#iv-reason', '重复待消费请求不能覆盖');
  s = await snap();
  ok(s.key === fixedDup, 'browser uses supplied deterministic UUID for idempotency probe');
  const dupPath = path.join(RUNS, 'run-104-dup', 'control', `${fixedDup}.json`);
  fs.mkdirSync(path.dirname(dupPath), { recursive: true });
  fs.writeFileSync(dupPath, '{"marker":"original-pending-must-survive"}\n');
  const dupHash = sha(dupPath);
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='duplicate_pending'`, 'duplicate_pending receipt');
  s = await snap();
  ok(s.receipt.title.includes('DUPLICATE_PENDING') && s.receipt.text.includes(fixedDup), 'duplicate pending receipt names DUPLICATE_PENDING and key');
  ok(s.fieldsetDisabled && s.key === fixedDup && s.reason === '重复待消费请求不能覆盖', 'duplicate pending locks same draft while preserving input');
  ok(s.receipt.role === 'alert', 'duplicate pending receipt uses alert role');
  hits = await controlHits();
  ok(hits.length === 1 && hits[0].status === 409 && hits[0].idempotencyKey === fixedDup, 'browser received real HTTP 409 for same key');
  ok(sha(dupPath) === dupHash && jsonFile(dupPath).marker === 'original-pending-must-survive', '409 did not overwrite existing pending file');
  await shot('104-duplicate-pending-1440.png', true);

  const fixedDone = '00000000-0000-4000-8000-000000000202';
  await navigate('run-104-done');
  await evaluate(`window.__t104ForceKey=${JSON.stringify(fixedDone)}; return true;`);
  await click('.iv-todo', '任务 T-DONE 等待人工裁决');
  await click('input[name=intervention-choice][value=retry]');
  await fill('#iv-reason', '这是此前已经处理的键');
  const doneDir = path.join(RUNS, 'run-104-done', 'control', 'done');
  fs.mkdirSync(doneDir, { recursive: true });
  const donePath = path.join(doneDir, `${fixedDone}.json`);
  fs.writeFileSync(donePath, '{"marker":"already-processed-original"}\n');
  const doneHash = sha(donePath);
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='processed'`, 'already processed receipt');
  s = await snap();
  ok(s.receipt.title === '服务返回：此前已处理' && s.receipt.text.includes('不替代') && s.fieldsetDisabled, 'already processed receipt does not claim formal state replaced');
  ok(s.key === fixedDone && s.reason === '这是此前已经处理的键', 'already processed state is locked and retains same key');
  hits = await controlHits();
  ok(hits.length === 1 && hits[0].status === 200 && hits[0].idempotencyKey === fixedDone, 'browser observed real 200 already_processed response');
  ok(!fs.existsSync(path.join(RUNS, 'run-104-done', 'control', `${fixedDone}.json`)) && sha(donePath) === doneHash, 'done response creates no pending file and preserves original done bytes');
  await shot('104-already-processed-1440.png', true);
  ok(true, 'DUPLICATE_PENDING and already_processed rendered from real HTTP responses without overwrite');

  // ---------- 104c/d: failures preserve draft + same key, eventual retry succeeds ----------
  await navigate('run-104-fault');
  await click('.iv-todo', '任务 T-FAULT 等待人工裁决');
  await click('input[name=intervention-choice][value=retry]');
  await fill('#iv-reason', '  故障期间保留同键草稿  ');
  s = await snap();
  const faultKey = s.key;
  await control('reset_hits=1');
  const faultHeaders = [];
  const expectFault = async (status, kind, title, label) => {
    await control(`force_control_status=${status}`);
    await click('.iv-primary');
    if (kind === 'network') await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='network'`, 'network receipt');
    else await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='${kind}' && (document.querySelector('.iv-receipt')?.textContent||'').includes(${JSON.stringify(title)})`, label);
    await sleep(220);
    const now = await snap();
    ok(now.receipt.kind === kind && now.receipt.text.includes(title), `${label}: receipt kind/title ${kind}/${title}`);
    ok(now.key === faultKey && now.reason.trim() === '故障期间保留同键草稿' && now.choices.find(c=>c.value==='retry')?.checked, `${label}: input/choice/original key retained`);
    ok(now.primary && !now.primary.disabled && now.primary.text.includes('沿用同键重新提交') && !now.fieldsetDisabled, `${label}: editable retry uses same-key submit`);
    ok(now.dialog === null, `${label}: non-risk retry never re-confirms unexpectedly`);
    const file = path.join(RUNS, 'run-104-fault', 'control', `${faultKey}.json`);
    ok(!fs.existsSync(file), `${label}: no pending file on failed response`);
    return now;
  };
  let faultSnap = await expectFault(400, 'rejected', 'HTTP 400', '400 rejected');
  ok(faultSnap.receipt.title.includes('FORCED_400') && faultSnap.receipt.role === 'alert', 'HTTP 400 shows status/code and alert role');
  await shot('104-fault-400-retryable-1440.png', true);
  faultSnap = await expectFault(403, 'rejected', 'HTTP 403', '403 rejected');
  ok(faultSnap.receipt.title.includes('FORCED_403'), 'HTTP 403 shows status/code');
  faultSnap = await expectFault(503, 'failed', '500', 'mapped 500 failed');
  ok(faultSnap.receipt.title.includes('FORCED_503') && faultSnap.receipt.title.includes('HTTP 500'), 'unexpected 503 is normalised to HTTP 500 in failed receipt');
  await control('force_control_status=0');
  await control('drop_control=1');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='network'`, 'dropped connection network receipt');
  await sleep(200);
  faultSnap = await snap();
  ok(faultSnap.receipt.kind === 'network' && faultSnap.receipt.title.includes('结果尚未知'), 'dropped response produces unknown-result network receipt');
  ok(faultSnap.key === faultKey && faultSnap.reason.trim() === '故障期间保留同键草稿' && faultSnap.primary && !faultSnap.primary.disabled && faultSnap.primary.text.includes('沿用同键重新提交'), 'network uncertainty preserves input and same-key retry');
  ok(!fs.existsSync(path.join(RUNS, 'run-104-fault', 'control', `${faultKey}.json`)), 'dropped response before backend wrote no file');
  await shot('104-fault-network-retryable-1440.png', true);
  await control('drop_control=0');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='submitted'`, 'same-key recovery success');
  s = await snap();
  ok(s.key === faultKey && s.receipt.title.includes('尚未生效') && s.receipt.text.includes(`control/${faultKey}.json`) && s.fieldsetDisabled, 'same-key retry after faults finally submits and locks original key');
  hits = await controlHits();
  ok(hits.length === 5 && hits.every(h => h.idempotencyKey === faultKey), `all five fault/retry POSTs reuse one Idempotency-Key: ${hits.length}`);
  ok(hits.map(h=>h.status).join(',') === '400,403,503,0,202', `fault status sequence ${hits.map(h=>h.status).join(',')}`);
  const faultBody = { type: 'adjudicate', task_id: 'T-FAULT', decision: 'retry', reason: '故障期间保留同键草稿' };
  ok(JSON.stringify(jsonFile(path.join(RUNS, 'run-104-fault', 'control', `${faultKey}.json`))) === JSON.stringify(faultBody), 'recovered retry wrote trimmed canonical adjudicate command');
  await shot('104-fault-recovered-1440.png', true);
  ok(true, '400/403/mapped-500/dropped-connection all retain same key/input; one eventual 202 with 5 POSTs');

  // ---------- 104b/c: stale fingerprints and orphaned draft/receipt protection ----------
  await navigate('run-104-stale');
  await click('.iv-todo', '任务 T-STALE 等待人工裁决');
  await click('input[name=intervention-choice][value=retry]');
  await fill('#iv-reason', '不能提交基于旧指纹的草稿');
  s = await snap();
  const staleKey = s.key;
  const stalePath = path.join(RUNS, 'run-104-stale', 'state.json');
  const state1 = jsonFile(stalePath);
  state1.tickets.find(t => t.ticket_id === 'TCK-STALE').status = 'FAILED';
  state1.seq += 1;
  writeJson(stalePath, state1);
  await control('reset_hits=1');
  await click('.iv-rail-foot .iv-secondary');
  await waitFor(`Array.from(document.querySelectorAll('.iv-draft-meta .iv-badge')).some(e=>e.textContent.includes('草稿基于旧状态'))`, 'stale fingerprint badge');
  s = await snap();
  ok(s.primary && s.primary.disabled && s.fieldsetDisabled && s.key === staleKey && s.reason === '不能提交基于旧指纹的草稿', 'same-status fingerprint change disables old draft while preserving key/input');
  ok(s.badges.some(b => b.includes('草稿基于旧状态')), 'stale draft clearly marked based on old state');
  ok((await controlHits()).length === 0, 'stale draft submits nothing');
  await shot('104-stale-fingerprint-1440.png', true);
  const state2 = jsonFile(stalePath);
  Object.assign(state2.tasks.find(t => t.id === 'T-STALE'), { status: 'DONE', attempts: [{ outcome: 'PASS' }] });
  state2.tickets.find(t => t.ticket_id === 'TCK-STALE').status = 'DONE';
  state2.seq += 1;
  writeJson(stalePath, state2);
  await click('.iv-rail-foot .iv-secondary');
  await waitFor(`!Array.from(document.querySelectorAll('.iv-todo')).some(e=>e.textContent.includes('T-STALE')) && !!document.querySelector('.iv-context-orphan')`, 'target removed leaving orphan draft');
  s = await snap();
  ok(s.todos.length === 0 && s.orphan.length > 0 && s.form, 'target disappearance shows orphan context and retains draft card');
  ok(s.key === staleKey && s.reason === '不能提交基于旧指纹的草稿', 'orphan draft retains original key and entered reason');
  ok(s.fieldsetDisabled && (!s.primary || s.primary.disabled), 'orphan draft has no enabled submit');
  ok((await controlHits()).length === 0, 'orphan draft cannot enqueue stale command');
  await shot('104-orphan-draft-1440.png', true);
  ok(true, 'same-status fingerprint drift and target removal both block old draft');

  await navigate('run-104-race');
  await click('.iv-todo', '任务 T-RACE 等待人工裁决');
  await click('input[name=intervention-choice][value=retry]');
  await fill('#iv-reason', '先提交，随后目标失效，回执仍需留存');
  s = await snap();
  const raceKey = s.key;
  // Scope the gateway hit counter to this scenario: the first submit below is
  // a legitimate 202 that must be present before refresh; only hits AFTER the
  // refresh click would be duplicates.
  await control('reset_hits=1');
  await click('.iv-primary');
  await waitFor(`document.querySelector('.iv-receipt')?.getAttribute('data-kind')==='submitted'`, 'race command pending');
  const queuedHits = await controlHits();
  ok(queuedHits.length === 1 && queuedHits[0].status === 202 && queuedHits[0].idempotencyKey === raceKey, `race submit enqueues exactly one legitimate 202 with original key: got ${JSON.stringify(queuedHits.map(h => ({status:h.status,key:h.idempotencyKey})))}`);
  const racePath = path.join(RUNS, 'run-104-race', 'state.json');
  const raceState = jsonFile(racePath);
  Object.assign(raceState.tasks.find(t => t.id === 'T-RACE'), { status: 'DONE', attempts: [{ outcome: 'PASS' }] });
  raceState.tickets.find(t => t.ticket_id === 'TCK-RACE').status = 'DONE';
  raceState.seq += 1;
  writeJson(racePath, raceState);
  const externalHash = sha(racePath);
  await click('.iv-receipt .iv-secondary');
  await waitFor(`!!document.querySelector('.iv-context-orphan') && !Array.from(document.querySelectorAll('.iv-todo')).some(e=>e.textContent.includes('T-RACE'))`, 'race target vanished after queued');
  s = await snap();
  ok(s.orphan.length > 0 && s.form && s.receipt?.kind === 'submitted', 'queued receipt survives target disappearance');
  ok(s.receipt.text.includes(`control/${raceKey}.json`) && s.receipt.title.includes('尚未生效'), 'queued receipt keeps original key and pending wording');
  ok(s.key === raceKey && s.fieldsetDisabled && s.fieldsetDisabled, 'orphaned queued draft remains locked on original key');
  ok(sha(racePath) === externalHash, 'UI never rewrites formal state changed externally');
  // Give any refresh-triggered request time to reach the gateway before
  // reading the counter, so a late duplicate POST cannot slip past the check.
  await sleep(150);
  const refreshHits = await controlHits();
  ok(refreshHits.length === queuedHits.length && refreshHits.every((h, i) => h.control === queuedHits[i].control && h.path === queuedHits[i].path && h.status === queuedHits[i].status), `refresh/check for orphaned queued receipt adds no control POST beyond the one legitimate 202: before=${queuedHits.length} after=${refreshHits.length}`);
  ok(refreshHits.filter(h => h.control).length === 1, 'only the pre-refresh legitimate queued control POST is recorded for this scenario');
  await shot('104-orphan-submitted-receipt-1440.png', true);
  ok(true, 'queued command + later external disappearance keeps receipt/key locked and formal state untouched');

  ok(runtimeExceptions.length === 0, `browser runtime exceptions: ${runtimeExceptions.join(' || ')}`);
  ok(consoleErrors.length === 0, `browser console errors: ${consoleErrors.join(' || ')}`);
  const failedChecks = checks.filter(check => !check.ok);
  result.ok = failedChecks.length === 0;
  if (failedChecks.length > 0) result.harnessError = `ASSERTIONS FAILED (${failedChecks.length}): ${failedChecks.map(check => check.label).join(' || ')}`;
} catch (error) {
  result.harnessError = String(error?.stack ?? error);
} finally {
  result.checks = checks;
  result.exceptions = runtimeExceptions;
  result.consoleErrors = consoleErrors;
  result.finishedAt = new Date().toISOString();
  fs.writeSync(1, 'TICKET104_BROWSER=' + JSON.stringify(result) + '\n');
  ws.close();
  process.exit(result.ok ? 0 : 1);
}
"""

if __name__ == "__main__":
    raise SystemExit(main())
