#!/usr/bin/env python3
"""#15 验收：真执行器与真 provider 接进 se.run（单次尝试，不返工）。

覆盖三件可观察事实：
1. 真 provider 请求：``DirectModelExecutor`` 对本机 HTTP 服务器发出真实请求。
2. 真子进程：``se.run`` 按 ``se.toml`` 的 harness 配置启动 CLI 子进程，并在独立
   worktree 中写出 ``src/app.py``（成功）或不写（失败）。
3. 单次尝试：成功 run 走到 ``completed``；失败 run 一次即停，不产生
   ``retry_scheduled`` / ``quarantine_created``，不创建 ``quarantine/``。

当前 main 未支持 ``harness.claude_args`` 或单次尝试接线时以 AssertionError 报
「未实现」，不得是语法错误。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_IMPORT_ERROR: Exception | None = None
try:
    import se
    from se.config import load_config
    from se.runtime import DirectModelExecutor
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    se = None
    load_config = None
    DirectModelExecutor = None
    _IMPORT_ERROR = exc

assert se is not None and load_config is not None and DirectModelExecutor is not None, (
    f"#15 未实现：se / load_config / DirectModelExecutor 不可用："
    f"{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)

REQUESTS: list[int] = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        self.rfile.read(length)
        REQUESTS.append(1)
        body = {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps({"ok": True})}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


SUCCESS_HARNESS = """
import json, os, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
ticket = request["ticket_data"]
marker = Path({marker!r})
marker.parent.mkdir(parents=True, exist_ok=True)
with marker.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps({{
        "pid": os.getpid(),
        "attempt": ticket["attempt_no"],
        "cwd": os.getcwd(),
        "run_dir": request["run_dir"],
    }}) + "\\n")
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\\n", encoding="utf-8")
envelope = {{
    "files_modified": ["src/app.py"],
    "evidence": [{{"type": "artifact", "ref": "src/app.py", "summary": "created"}}],
    "payload": {{}},
    "self_report": "real subprocess",
}}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""

FAIL_HARNESS = """
import json, os, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
ticket = request["ticket_data"]
marker = Path({marker!r})
marker.parent.mkdir(parents=True, exist_ok=True)
with marker.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps({{
        "pid": os.getpid(),
        "attempt": ticket["attempt_no"],
        "cwd": os.getcwd(),
        "run_dir": request["run_dir"],
    }}) + "\\n")
raise SystemExit(1)
"""


def _config(work: Path, script: Path):
    work.mkdir(parents=True, exist_ok=True)
    config_path = work / "se.toml"
    config_path.write_text(
        "\n".join(
            [
                "[paths]",
                f"runs_dir = {json.dumps(str(work / 'runs'))}",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )
    try:
        return load_config(config_path)
    except (ValueError, TypeError) as exc:
        assert False, f"#15 未实现：配置尚不支持 harness.claude_args：{type(exc).__name__}: {exc}"


def _events(run_dir: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _marker_lines(marker: Path) -> list[dict]:
    assert marker.is_file(), f"CLI 子进程没有写 marker：{marker}"
    return [
        json.loads(line) for line in marker.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _assert_real_subprocess(marker: Path, run_dir: Path) -> None:
    lines = _marker_lines(marker)
    assert len(lines) == 1, f"单次尝试应只启动 1 个子进程，实际 {len(lines)} 次"
    entry = lines[0]
    assert entry["attempt"] == 1, f"子进程看到的 attempt={entry['attempt']!r}"
    assert entry["pid"] != os.getpid(), "marker 来自本进程，不是真实子进程"
    cwd = Path(entry["cwd"]).resolve()
    assert cwd != Path(run_dir).resolve(), f"CLI 子进程没有在独立 worktree 中运行：{cwd}"
    assert cwd != REPO.resolve(), f"CLI 子进程直接在仓库根运行：{cwd}"


def main() -> int:
    # 1) 真 provider 请求：对本机 HTTP 服务器发一次真实 Messages 调用。
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=1, timeout_s=5.0, backoff_s=0.01
        )
        assert provider.complete(system="s", prompt="p") == {"ok": True}, (
            "provider 未返回结构化结果"
        )
        assert len(REQUESTS) >= 1, "DirectModelExecutor 没有发出真实 HTTP 请求"
    finally:
        server.shutdown()
        server.server_close()

    work = Path(tempfile.mkdtemp(prefix="se-verify-15-"))

    # 2) 成功 run：一次尝试、真子进程写出 src/app.py、run completed。
    ok_marker = work / "ok-marker.jsonl"
    ok_script = work / "ok_harness.py"
    ok_script.write_text(SUCCESS_HARNESS.format(marker=str(ok_marker)), encoding="utf-8")
    ok_config = _config(work / "ok", ok_script)
    ok_run = se.run("第二批 #15 成功验收", config=ok_config, runs_dir=work / "ok" / "runs")
    ok_state = json.loads((ok_run / "state.json").read_text(encoding="utf-8"))
    ok_task = next((item for item in ok_state["tasks"] if item["id"] == "T1.1"), None)
    assert ok_task is not None, f"T1.1 未进入 state.tasks：{[t['id'] for t in ok_state['tasks']]}"
    assert ok_task["attempt"] == 1 and len(ok_task["attempts"]) == 1, ok_task
    assert ok_task["status"] == "DONE", f"T1.1.status={ok_task.get('status')!r}"
    assert ok_state["status"] == "completed", f"run.status={ok_state.get('status')!r}"
    ok_manifest = json.loads((ok_run / "manifest.json").read_text(encoding="utf-8"))
    assert ok_manifest["sealed_at"], f"completed run 未封存：{ok_manifest.get('sealed_at')!r}"
    _assert_real_subprocess(ok_marker, ok_run)
    ok_events = _events(ok_run)
    assert [e for e in ok_events if e["event"] == "retry_scheduled"] == [], "成功 run 不应有返工"
    assert [e for e in ok_events if e["event"] == "quarantine_created"] == [], (
        "成功 run 不应有隔离区"
    )

    # 3) 失败 run：一次即停，不进入返工 loop，不建隔离区。
    bad_marker = work / "bad-marker.jsonl"
    bad_script = work / "bad_harness.py"
    bad_script.write_text(FAIL_HARNESS.format(marker=str(bad_marker)), encoding="utf-8")
    bad_config = _config(work / "bad", bad_script)
    bad_run = se.run("第二批 #15 失败验收", config=bad_config, runs_dir=work / "bad" / "runs")
    bad_state = json.loads((bad_run / "state.json").read_text(encoding="utf-8"))
    bad_task = next((item for item in bad_state["tasks"] if item["id"] == "T1.1"), None)
    assert bad_task is not None, f"T1.1 未进入 state.tasks：{[t['id'] for t in bad_state['tasks']]}"
    assert bad_task["attempt"] == 1 and len(bad_task["attempts"]) == 1, bad_task
    assert bad_task["status"] in {"NEEDS_HUMAN", "FAILED"}, bad_task["status"]
    assert bad_state["status"] in {"needs_human", "failed"}, bad_state["status"]
    _assert_real_subprocess(bad_marker, bad_run)
    bad_events = _events(bad_run)
    names = [event["event"] for event in bad_events]
    assert names.count("retry_scheduled") == 0, (
        f"单次尝试不应返工：{names.count('retry_scheduled')}"
    )
    assert names.count("quarantine_created") == 0, (
        f"单次尝试不应建隔离区：{names.count('quarantine_created')}"
    )
    assert not (bad_run / "quarantine").exists(), "失败 run 不应创建 quarantine/"
    codes = [
        event.get("exit_code")
        for event in bad_events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    assert codes == [1], f"T1.1 ticket_finished exit_code={codes!r}"
    bad_manifest = json.loads((bad_run / "manifest.json").read_text(encoding="utf-8"))
    if bad_state["status"] == "needs_human":
        assert bad_manifest["sealed_at"] is None, (
            f"needs_human run 不应封存：{bad_manifest.get('sealed_at')!r}"
        )

    # 4) 接线单测：config→执行器映射、未知 harness 拒绝、ProbeRunner/PlanningExecutor 组合。
    assert UV is not None, "找不到 uv，无法跑 pytest"
    catalog = subprocess.run(
        [UV, "run", "pytest", "-q", "tests/unit/test_se_run_wiring.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert catalog.returncode == 0, (
        f"pytest 退出码 {catalog.returncode}\nSTDOUT:\n{catalog.stdout}\nSTDERR:\n{catalog.stderr}"
    )

    print("OK", ok_run.name, bad_run.name, f"provider_requests={len(REQUESTS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
