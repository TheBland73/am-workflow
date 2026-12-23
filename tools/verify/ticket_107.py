"""工单 107a 的独立验收：静态/门禁 A1–A2 + 真实 Electron 运行态 A3–A4。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WINDOW_OPTIONS = REPO / "src/desktop/src/main/window-options.ts"
SHELL_CSS = REPO / "src/ui/src/shell/shell.css"
SELECTOR = ".se-shell__topbar"
RUNTIME_DRIVER = REPO / "tools/verify/ticket_107_runtime.mjs"
EVIDENCE_ROOT = REPO / ".se/ctx/107a"
_ACTIVE_GATE = "A1"


def _fail(message: str) -> None:
    print(f"FAIL: {message}")
    print(
        "FAILED_GATES_JSON: "
        + json.dumps(
            {"ok": False, "failedGates": [_ACTIVE_GATE], "summary": message}, ensure_ascii=False
        )
    )
    raise SystemExit(1)


def _check_window_options() -> None:
    source = WINDOW_OPTIONS.read_text(encoding="utf-8")
    for pattern, label in (
        (r"titleBarStyle\s*:\s*(['\"])hidden\1\s*,?", "titleBarStyle: 'hidden'"),
        (r"\btitleBarOverlay\s*:", "titleBarOverlay 配置"),
        (r"\bframe\s*:\s*false\b", "禁止遗留 frame: false"),
    ):
        matched = re.search(pattern, source) is not None
        expected = label != "禁止遗留 frame: false"
        if matched != expected:
            _fail(f"{WINDOW_OPTIONS.relative_to(REPO)} {label} 不满足")
        print(f"PASS: {WINDOW_OPTIONS.relative_to(REPO)} {label}")


def _check_topbar() -> None:
    source = SHELL_CSS.read_text(encoding="utf-8")
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    blocks = re.findall(
        rf"(?m)^\s*{re.escape(SELECTOR)}\s*\{{([^{{}}]*)\}}", source, flags=re.DOTALL
    )
    if not blocks:
        _fail(f"{SHELL_CSS.relative_to(REPO)} 缺少 {SELECTOR} 规则")
    if not any(
        re.search(
            r"(?:^|;)\s*-webkit-app-region\s*:\s*drag\s*(?:;|$)",
            block,
            flags=re.MULTILINE,
        )
        for block in blocks
    ):
        _fail(f"{SHELL_CSS.relative_to(REPO)} {SELECTOR} 缺少 -webkit-app-region: drag")
    print(f"PASS: {SHELL_CSS.relative_to(REPO)} {SELECTOR} 声明 -webkit-app-region: drag")


def _run_gate(label: str, command: list[str], env: dict[str, str]) -> None:
    print(f"\n===== {label} =====", flush=True)
    print(f"$ {' '.join(command)}", flush=True)
    try:
        completed = subprocess.run(
            command,
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        _fail(f"{label} 未成功执行：{error}")
    if completed.stdout:
        sys.stdout.write(completed.stdout)
        sys.stdout.flush()
    if completed.stderr:
        sys.stderr.write(completed.stderr)
        sys.stderr.flush()
    if completed.returncode != 0:
        _fail(f"{label} 退出码 {completed.returncode}")
    print(f"PASS: {label} 退出码 0", flush=True)


def _run_runtime(env: dict[str, str], evidence_dir: Path) -> None:
    """Drive the compiled development app and native input; never inspect app internals."""
    global _ACTIVE_GATE
    _ACTIVE_GATE = "A3/A4"
    node = shutil.which("node.exe") or shutil.which("node")
    if node is None:
        _fail("PATH 中找不到 node，真实 Electron 运行态验收所需驱动缺失")
    if not RUNTIME_DRIVER.is_file():
        _fail(f"运行态驱动缺失：{RUNTIME_DRIVER.relative_to(REPO)}")
    evidence_dir.mkdir(parents=True, exist_ok=True)
    command = [
        node,
        str(RUNTIME_DRIVER),
        "--repo",
        str(REPO),
        "--evidence-dir",
        str(evidence_dir),
        "--python",
        sys.executable,
    ]
    print("\n===== A3/A4 真实 Electron 开发入口运行态验收 =====", flush=True)
    print(f"$ {' '.join(command)}", flush=True)
    print(f"EVIDENCE_DIR: {evidence_dir}", flush=True)
    runtime_log = evidence_dir / "runtime-driver.log"
    with runtime_log.open("w", encoding="utf-8", newline="\n") as log:
        process = subprocess.Popen(
            command,
            cwd=REPO,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        try:
            assert process.stdout is not None
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                log.write(line)
                log.flush()
            returncode = process.wait(timeout=240)
        except subprocess.TimeoutExpired:
            process.kill()
            returncode = 124
            print("FAIL: 真实 Electron 运行态驱动 240s 超时，已终止驱动", flush=True)
    if returncode != 0:
        result_file = evidence_dir / "runtime-result.json"
        failed = []
        if result_file.is_file():
            try:
                payload = json.loads(result_file.read_text(encoding="utf-8"))
                failed = payload.get("failures", [])
            except (OSError, json.JSONDecodeError):
                failed = []
        if failed:
            for item in failed:
                print(
                    f"RUNTIME_FAILURE [{item.get('gate')}] {item.get('name')}: {item.get('detail')}",
                    flush=True,
                )
            gates = sorted({str(item.get("gate")) for item in failed})
            _ACTIVE_GATE = "/".join(gates) if gates else "A3/A4"
        _fail(f"真实 Electron 运行态验收退出码 {returncode}；原始记录 {runtime_log}")
    print("PASS: A3/A4 真实 Electron 开发入口运行态验收退出码 0", flush=True)


def main() -> None:
    global _ACTIVE_GATE
    try:
        _ACTIVE_GATE = "A1"
        _check_window_options()
        _check_topbar()
    except FileNotFoundError as error:
        _fail(f"验收目标缺失：{error}")

    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if npm is None:
        _fail("PATH 中找不到 npm")
    env = os.environ.copy()
    env.update({"NO_COLOR": "1", "FORCE_COLOR": "0", "CI": "1"})
    _ACTIVE_GATE = "A1"
    _run_gate("desktop test", [npm, "--prefix", "src/desktop", "run", "test"], env)
    _ACTIVE_GATE = "A2"
    _run_gate("ui build", [npm, "--prefix", "src/ui", "run", "build"], env)
    _run_gate("ui test", [npm, "--prefix", "src/ui", "run", "test"], env)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evidence_dir = EVIDENCE_ROOT / f"run-{stamp}-{os.getpid()}"
    _run_runtime(env, evidence_dir)

    print("\nPASS: ticket_107 全部验收通过")
    print(
        "RESULT_JSON: "
        + json.dumps(
            {"ok": True, "failedGates": [], "evidenceDir": str(evidence_dir.relative_to(REPO))},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
