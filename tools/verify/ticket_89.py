#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""#89 独立验收：应用壳、模块注册表、生产预览与全量门禁。

只经公开入口验收：core/registry、shell、modules，以及真实生产构建预览和浏览器交互。
不导入实现内部模块，不修改 src/、tests/、docs/ 或流程记录。依赖仓库已有的 Node/npm/uv、
已安装的 src/ui/node_modules 和本机 Chromium 浏览器；不安装依赖、不访问外网。

默认运行全部检查。--skip-gates 仅供调试脚本，正式判绿不得带该参数。
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen
import uuid

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "src" / "ui"
VERIFY = ROOT / "tools" / "verify"
DRIVER = VERIFY / "ticket_89_driver.mjs"
FIXTURE = VERIFY / "ticket_89_fixture.tsx"
TMP_TSCONFIG = VERIFY / ".ticket_89_tsconfig.tmp.json"
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, check_id: str, ok: bool, detail: str = "") -> bool:
        ok = bool(ok)
        self.rows.append((check_id, ok, detail))
        lines = (detail or "").splitlines() or [""]
        print(f"[{'PASS' if ok else 'FAIL'}] {check_id} — {lines[0]}", flush=True)
        limit = 16 if ok else 80
        for line in lines[1:limit]:
            print("    " + line, flush=True)
        if len(lines) > limit:
            print(f"    ... ({len(lines) - limit} more lines)", flush=True)
        return ok

    def summary(self) -> int:
        passed = sum(ok for _, ok, _ in self.rows)
        failed = [(cid, detail) for cid, ok, detail in self.rows if not ok]
        print(
            f"SUMMARY ticket_89 PASS={passed} FAIL={len(failed)} TOTAL={len(self.rows)}", flush=True
        )
        if failed:
            print("FAILED_CHECKS " + ", ".join(cid for cid, _ in failed), flush=True)
            return 1
        print("RESULT ticket_89 ALL_CHECKS_PASS", flush=True)
        return 0


def clean(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def tail(text: str, lines: int = 35, chars: int = 10000) -> str:
    out = clean(text).strip().splitlines()
    joined = "\n".join(out[-lines:])
    return joined[-chars:]


def runtime_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "CI": "1"})
    if extra:
        env.update(extra)
    return env


def run_command(
    args: list[str], cwd: Path, timeout: int, extra_env: dict[str, str] | None = None
) -> dict[str, Any]:
    args = list(args)
    if os.name == "nt" and args and args[0] in {"npm", "npx"}:
        args[0] = shutil.which(f"{args[0]}.cmd") or shutil.which(f"{args[0]}.exe") or args[0]
    started = time.monotonic()
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            env=runtime_env(extra_env),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = clean((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else ""))
        return {
            "code": proc.returncode,
            "out": out,
            "elapsed": round(time.monotonic() - started, 2),
        }
    except subprocess.TimeoutExpired as exc:
        out = ""
        for chunk in (exc.stdout, exc.stderr):
            if isinstance(chunk, bytes):
                out += chunk.decode("utf-8", errors="replace")
            elif chunk:
                out += str(chunk)
        return {"code": 124, "out": clean(out), "elapsed": round(time.monotonic() - started, 2)}
    except OSError as exc:
        return {
            "code": 127,
            "out": f"{type(exc).__name__}: {exc}",
            "elapsed": round(time.monotonic() - started, 2),
        }


def stop_tree(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
        else:
            os.killpg(os.getpgid(proc.pid), 15)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def check_static_and_contract(rep: Report) -> None:
    for check_id, path in (
        ("static.independent_driver_present", DRIVER),
        ("static.public_fixture_present", FIXTURE),
    ):
        exists = path.is_file()
        text = path.read_text(encoding="utf-8", errors="replace") if exists else ""
        rep.add(
            check_id,
            exists and len(text) > 2000 and "AssertionError" not in text,
            f"{path.relative_to(ROOT)} bytes={len(text.encode('utf-8'))}",
        )

    test_path = UI / "src" / "__tests__" / "ticket_89_shell_registry.test.tsx"
    test_text = test_path.read_text(encoding="utf-8") if test_path.is_file() else ""
    relative_imports = re.findall(r"""from\s+["'](\.[^"']+)["']""", test_text)
    allowed = {"../core/registry", "../shell", "../modules"}
    required_api = [
        "validateRegistry",
        "createCapabilityContext",
        "listNavigation",
        "listCommands",
        "resolveView",
        "AppShell",
        "builtInModules",
    ]
    used = [name for name in required_api if name in test_text]
    cases = len(re.findall(r"(?m)^\s*(?:it|test)\(", test_text))
    deep = [p for p in relative_imports if p not in allowed]
    static_tests = "modules/" in test_text or "shell/" in test_text
    ok = bool(test_text) and not deep and used == required_api and cases >= 10 and static_tests
    rep.add(
        "static.new_tests_use_public_roots_and_cover_contract",
        ok,
        f"file={test_path.relative_to(ROOT)} cases={cases} imports={sorted(set(relative_imports))} api={used} deep_or_unexpected={deep} module_isolation_scan={static_tests}",
    )

    fixture_imports = re.findall(
        r"""from\s+["'](\.[^"']+)["']""",
        FIXTURE.read_text(encoding="utf-8") if FIXTURE.is_file() else "",
    )
    fixture_allowed = {
        "../../src/ui/src/core/registry",
        "../../src/ui/src/shell",
        "../../src/ui/src/modules",
    }
    rep.add(
        "static.browser_fixture_uses_only_public_roots",
        set(fixture_imports) == fixture_allowed,
        f"relative imports={sorted(set(fixture_imports))}",
    )

    pkg = json.loads((UI / "package.json").read_text(encoding="utf-8"))
    script = pkg.get("scripts", {}).get("preview:shell", "")
    config = (
        (UI / "vite.shell.config.ts").read_text(encoding="utf-8")
        if (UI / "vite.shell.config.ts").is_file()
        else ""
    )
    entry = (
        (UI / "preview-shell.html").read_text(encoding="utf-8")
        if (UI / "preview-shell.html").is_file()
        else ""
    )
    source = (
        (UI / "src" / "preview-shell-main.tsx").read_text(encoding="utf-8")
        if (UI / "src" / "preview-shell-main.tsx").is_file()
        else ""
    )
    preview_registry = UI / "src" / "preview-shell" / "registry.tsx"
    registry_source = (
        preview_registry.read_text(encoding="utf-8") if preview_registry.is_file() else ""
    )
    ok = (
        "vite build" in script
        and "vite preview" in script
        and "vite.shell.config.ts" in script
        and "input" in config
        and "outDir" in config
        and "preview-shell" in entry
        and "createRoot" in source
        and "AppShell" in source
        and "previewRegistry" in source
        and "validateRegistry" in registry_source
        and "modules" in registry_source
    )
    rep.add(
        "static.reproducible_preview_entry_wired_to_real_shell",
        ok,
        f"script={script!r}; config=bytes {len(config)}; html=bytes {len(entry)}; main=bytes {len(source)}",
    )


def check_public_types(rep: Report) -> None:
    config = {
        "extends": "../../src/ui/tsconfig.json",
        "compilerOptions": {
            "types": [],
            "noEmit": True,
            "baseUrl": "../../src/ui",
            "paths": {
                "react": ["node_modules/@types/react/index.d.ts"],
                "react/*": ["node_modules/@types/react/*"],
                "react-dom": ["node_modules/@types/react-dom/index.d.ts"],
                "react-dom/*": ["node_modules/@types/react-dom/*"],
            },
        },
        "include": [],
        "files": ["./ticket_89_fixture.tsx"],
    }
    node = shutil.which("node") or "node"
    tsc = UI / "node_modules" / "typescript" / "bin" / "tsc"
    try:
        TMP_TSCONFIG.write_text(json.dumps(config, indent=2), encoding="utf-8")
        res = run_command(
            [node, str(tsc), "--project", str(TMP_TSCONFIG), "--pretty", "false"], ROOT, 180
        )
        rep.add(
            "typescript.public_registry_and_shell_contract",
            res["code"] == 0,
            f"tsc --project {TMP_TSCONFIG.relative_to(ROOT)} (extends src/ui/tsconfig strict) exit={res['code']} {res['elapsed']}s\n{tail(res['out'])}",
        )
    finally:
        TMP_TSCONFIG.unlink(missing_ok=True)


class Preview:
    def __init__(self, port: int) -> None:
        self.port = port
        self.url = f"http://127.0.0.1:{port}/"
        self.proc: subprocess.Popen[Any] | None = None
        self.lines: list[str] = []
        self.lock = threading.Lock()
        self.reader: threading.Thread | None = None

    def start(self) -> bool:
        npm = shutil.which("npm.cmd") if os.name == "nt" else shutil.which("npm")
        if not npm:
            self.lines.append("npm executable not found")
            return False
        args = [npm, "--prefix", str(UI), "run", "preview:shell"]
        if self.port != 5188:
            # The script remains `vite build && vite preview`; npm appends the binding override
            # to the trailing preview command when the default development port is occupied.
            args += ["--", "--port", str(self.port), "--strictPort"]
        kwargs: dict[str, Any] = {}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        try:
            self.proc = subprocess.Popen(
                args,
                cwd=str(ROOT),
                env=runtime_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                **kwargs,
            )
        except OSError as exc:
            self.lines.append(f"launch failed: {exc}")
            return False

        def pump() -> None:
            assert self.proc is not None and self.proc.stdout is not None
            for line in self.proc.stdout:
                with self.lock:
                    self.lines.append(line.rstrip("\r\n"))

        self.reader = threading.Thread(target=pump, daemon=True)
        self.reader.start()
        return True

    def output(self) -> str:
        with self.lock:
            return "\n".join(self.lines)

    def wait_ready(self, timeout: float = 100.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                return False
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                    if self.url in self.output():
                        return True
            except OSError:
                pass
            time.sleep(0.25)
        return False

    def stop(self) -> None:
        stop_tree(self.proc)
        if self.reader is not None:
            self.reader.join(timeout=3)


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def fetch(url: str) -> tuple[int, bytes, str]:
    try:
        with urlopen(url, timeout=15) as response:
            return int(response.status), response.read(), ""
    except (URLError, OSError) as exc:
        return 0, b"", f"{type(exc).__name__}: {exc}"


def check_preview_http(rep: Report, preview: Preview) -> bool:
    ready = preview.wait_ready()
    out = preview.output()
    if not ready:
        rep.add(
            "preview.production_build_server_ready",
            False,
            f"url={preview.url} pid={preview.proc.pid if preview.proc else None}\n{tail(out, 50)}",
        )
        return False
    build_ok = "vite build" in out and ("built in" in out or "modules transformed" in out)
    rep.add(
        "preview.production_build_server_ready",
        build_ok,
        f"npm --prefix src/ui run preview:shell; url={preview.url}\n{tail(out, 18)}",
    )

    status, html_bytes, root_error = fetch(preview.url)
    html = html_bytes.decode("utf-8", errors="replace")
    assets = re.findall(r"""(?:src|href)=["'](/assets/[^"']+)["']""", html)
    asset_rows: list[tuple[str, int, int]] = []
    for path in assets:
        code, body, _ = fetch(preview.url.rstrip("/") + path)
        asset_rows.append((path, code, len(body)))
    js = [r for r in asset_rows if r[0].endswith(".js")]
    ok = (
        status == 200
        and bool(js)
        and all(code == 200 and size > 500 for _, code, size in asset_rows)
    )
    rep.add(
        "preview.http_root_and_hashed_production_assets",
        ok,
        f"GET {preview.url} -> {status}, html={len(html_bytes)} bytes, assets={asset_rows}, raw_source_ref={'/src/' in html}, error={root_error or '(none)'}",
    )
    return ok


def find_browser() -> Path | None:
    candidates: list[str] = []
    if os.environ.get("SE_VERIFY_BROWSER"):
        candidates.append(os.environ["SE_VERIFY_BROWSER"])
    if os.name == "nt":
        candidates += [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]
    for raw in candidates:
        path = Path(raw)
        if path.is_file():
            return path
    return None


def run_browser(rep: Report, preview_url: str) -> None:
    browser = find_browser()
    if not browser:
        rep.add(
            "browser.chromium_launches",
            False,
            "未找到 Chrome/Edge；可用 SE_VERIFY_BROWSER 指定可执行文件",
        )
        return
    profile_tag = f"se-verify89-chrome-{uuid.uuid4().hex[:12]}"
    profile = Path(tempfile.gettempdir()) / profile_tag
    profile.mkdir(parents=True, exist_ok=True)
    harness_dir = Path(tempfile.mkdtemp(prefix="se-verify89-harness-"))
    httpd: http.server.ThreadingHTTPServer | None = None
    # Use the same detached, fixed-port Chromium setup as ticket_87. A launcher may
    # exit after handing off to a child; the TCP CDP endpoint (not its exit code) is
    # the readiness signal. The unique profile is also the cleanup scope.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        cdp_port = int(probe.getsockname()[1])
    args = [
        str(browser),
        "--headless=new",
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile}",
        "--no-sandbox",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--window-size=1440,1024",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        "--disable-gpu",
        "about:blank",
    ]
    proc: subprocess.Popen[Any] | None = None
    try:
        # Build the independent fixture from its public-root imports. This is
        # deliberately separate from the implementation's production preview:
        # the fixture supplies controlled faults and probes public APIs, while
        # the HTTP check above independently verifies the shipped preview.
        node = shutil.which("node") or "node"
        esbuild = UI / "node_modules" / "esbuild" / "bin" / "esbuild"
        bundle = harness_dir / "bundle.js"
        built = run_command(
            [
                node,
                str(esbuild),
                str(FIXTURE),
                "--bundle",
                "--format=iife",
                f"--outfile={bundle}",
                "--jsx=automatic",
                '--define:process.env.NODE_ENV="production"',
                "--log-level=warning",
            ],
            ROOT,
            90,
            {"NODE_PATH": str(UI / "node_modules")},
        )
        if built["code"] != 0 or not bundle.is_file() or not (harness_dir / "bundle.css").is_file():
            rep.add(
                "browser.fixture_bundle_ready",
                False,
                f"esbuild exit={built['code']} bundle={bundle.is_file()} css={(harness_dir / 'bundle.css').is_file()}\n{tail(built['out'], 60)}",
            )
            return
        (harness_dir / "harness.html").write_text(
            '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>SE89 Independent Harness</title>'
            '<link rel="stylesheet" href="./bundle.css"></head><body><div id="root"></div><script src="./bundle.js"></script></body></html>',
            encoding="utf-8",
        )
        rep.add(
            "browser.fixture_bundle_ready",
            True,
            f"esbuild public-fixture bundle.js={bundle.stat().st_size} bytes bundle.css={(harness_dir / 'bundle.css').stat().st_size} bytes",
        )

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

        httpd = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(harness_dir))
        )
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        harness_url = f"http://127.0.0.1:{httpd.server_address[1]}/harness.html"
        try:
            proc = subprocess.Popen(
                args,
                cwd=str(ROOT),
                env=runtime_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            rep.add("browser.chromium_launches", False, f"{browser}: {exc}")
            return
        deadline = time.monotonic() + 25
        ws_path = ""
        while time.monotonic() < deadline:
            try:
                with urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=1) as response:
                    pages = json.loads(response.read().decode("utf-8"))
                page = next(
                    (p for p in pages if p.get("type") == "page" and p.get("webSocketDebuggerUrl")),
                    None,
                )
                if page:
                    ws_path = str(page["webSocketDebuggerUrl"])
                    break
            except (URLError, OSError, ValueError):
                pass
            time.sleep(0.25)
        if not ws_path:
            rep.add(
                "browser.chromium_launches",
                False,
                f"browser={browser} pid={proc.pid} launcher_exit={proc.poll()} CDP /json/list 未就绪 port={cdp_port}",
            )
            return
        rep.add(
            "browser.chromium_launches",
            True,
            f"browser={browser} CDP port={cdp_port} isolated_profile={profile_tag}",
        )
        cdp_config = harness_dir / "browser-config.json"
        cdp_config.write_text(
            json.dumps({"wsUrl": ws_path, "harnessUrl": harness_url}), encoding="utf-8"
        )
        res = run_command(
            [node, str(DRIVER)],
            ROOT,
            160,
            extra_env={"SE89_CDP_CONFIG": str(cdp_config)},
        )
        raw = res["out"]
        begin, end = "@@V89_JSON_BEGIN@@", "@@V89_JSON_END@@"
        parsed: dict[str, Any] | None = None
        if begin in raw and end in raw:
            try:
                parsed = json.loads(raw.split(begin, 1)[1].split(end, 1)[0])
            except json.JSONDecodeError:
                parsed = None
        if parsed is None:
            rep.add(
                "browser.cdp_driver_completes",
                False,
                f"driver exit={res['code']} {res['elapsed']}s no JSON\n{tail(raw, 80)}",
            )
            return
        driver_rows = parsed.get("checks", [])
        diagnostics = ""
        if parsed.get("driverError") or any(not row.get("ok") for row in driver_rows):
            failure_diag = {
                key: value
                for key, value in parsed.get("evidence", {}).items()
                if key.endswith("Diagnostic")
            }
            diagnostics = (
                f"\n  driverError={parsed.get('driverError')}"
                f"\n  exceptions={parsed.get('exceptions')}"
                f"\n  consoleErrors={parsed.get('consoleErrors')}"
                f"\n  browser={parsed.get('browser')}"
                f"\n  failureDiagnostic={json.dumps(failure_diag, ensure_ascii=False)}"
            )
        rep.add(
            "browser.cdp_driver_completes",
            res["code"] == 0 and parsed.get("driverError") is None and len(driver_rows) > 0,
            f"driver exit={res['code']} driverError={parsed.get('driverError')} elapsed={res['elapsed']}s checks={len(driver_rows)} raw_json_bytes={len(raw)} browser={parsed.get('browser')}{diagnostics}",
        )
        for row in driver_rows:
            cid = "browser." + str(row.get("name", row.get("id", "unknown")))
            ok = bool(row.get("ok"))
            detail = row.get("detail", "")
            if not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False)
            rep.add(cid, ok, detail[:5000] if ok else detail[:30000])
        driver_checks = driver_rows
        rep.add(
            "browser.interaction_suite_non_trivial",
            len(driver_checks) >= 55,
            f"browser checks executed={len(driver_checks)} (expected comprehensive shell matrix)",
        )
    except Exception:
        rep.add("browser.harness_exception", False, traceback.format_exc())
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        shutil.rmtree(harness_dir, ignore_errors=True)
        stop_tree(proc)
        if os.name == "nt":
            # A launcher can detach from Popen; only terminate browser processes whose command
            # line carries this run's unique temporary profile. Never touch other windows.
            needle = str(profile).replace("'", "''")
            script = (
                f"$needle = '{needle}'; "
                "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' OR Name='msedge.exe'\" | "
                "Where-Object { $_.CommandLine -and $_.CommandLine.Contains($needle) } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
            )
            try:
                subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
            except Exception:
                pass
        for _ in range(5):
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists():
                break
            time.sleep(0.3)


def run_gates(rep: Report) -> None:
    gates = [
        ("gate.build", ["npm", "--prefix", "src/ui", "run", "build"], ROOT, 240),
        ("gate.test", ["npm", "--prefix", "src/ui", "run", "test"], ROOT, 300),
        ("gate.tsc", ["npx", "tsc", "--noEmit"], UI, 180),
        ("gate.ruff", ["uv", "run", "ruff", "check", "."], ROOT, 240),
        ("gate.mypy", ["uv", "run", "mypy", "src/se"], ROOT, 300),
        ("gate.pytest", ["uv", "run", "pytest", "-q"], ROOT, 600),
    ]
    for check_id, args, cwd, timeout in gates:
        label = " ".join(args)
        print(
            f"\n----- RUN {check_id}: {label} (cwd={cwd.relative_to(ROOT) or '.'}) -----",
            flush=True,
        )
        res = run_command(args, cwd, timeout)
        raw = res["out"]
        print(raw if raw else "(no stdout/stderr)", flush=True)
        ok = res["code"] == 0
        extra = ""
        if check_id == "gate.build":
            ok = ok and (UI / "dist" / "index.html").is_file()
            extra = f" dist/index.html={(UI / 'dist' / 'index.html').is_file()}"
        elif check_id == "gate.test":
            collected = "ticket_89_shell_registry.test.tsx" in raw
            ok = ok and collected
            extra = f" ticket89_collected={collected}"
        tail_text = "\n".join(line for line in raw.splitlines() if line.strip())[-1800:]
        print(
            f"----- END {check_id}: exit={res['code']} elapsed={res['elapsed']}s -----\n",
            flush=True,
        )
        rep.add(
            check_id,
            ok,
            f"{label} (cwd={cwd.relative_to(ROOT) or '.'}) exit={res['code']} elapsed={res['elapsed']}s{extra}\n{tail_text}",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="#89 independent acceptance verifier")
    parser.add_argument(
        "--skip-gates",
        action="store_true",
        help="debug only: skip six project gates; never valid for final proof",
    )
    args = parser.parse_args()
    rep = Report()
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    print(
        f"WORKTREE {ROOT}\nSTARTED {started}\nMODE {'DEBUG_SKIP_GATES' if args.skip_gates else 'FULL_GATES_AND_BROWSER'}",
        flush=True,
    )
    preview: Preview | None = None
    preview_url = ""
    try:
        check_static_and_contract(rep)
        check_public_types(rep)
        preview_port = 5188
        if port_open(preview_port):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", 0))
                preview_port = int(probe.getsockname()[1])
            print(
                f"NOTICE default preview port 5188 is occupied by an existing process; launching the same npm script on isolated port {preview_port}",
                flush=True,
            )
        preview = Preview(preview_port)
        preview_url = preview.url
        if preview.start():
            check_preview_http(rep, preview)
        else:
            rep.add("preview.production_build_server_ready", False, preview.output())

        if preview_url:
            run_browser(rep, preview_url)
    except Exception:
        rep.add("verify.unhandled_error", False, traceback.format_exc())
    finally:
        if preview is not None:
            preview.stop()
    if args.skip_gates:
        print(
            "NOTICE --skip-gates: gate.* checks were not run; this is not a passing acceptance result.",
            flush=True,
        )
    else:
        try:
            run_gates(rep)
        except Exception:
            rep.add("verify.gate_runner_error", False, traceback.format_exc())
    return rep.summary()


if __name__ == "__main__":
    sys.exit(main())
