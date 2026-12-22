#!/usr/bin/env python3
"""#15 验收：``se.run`` 真的经过 ``DirectModelExecutor``。

公开入口 ``import se`` → 起本机假 provider → ``subprocess`` 调
``uv run se run --idea ...``（``SE_PROVIDER=1`` + ``ANTHROPIC_BASE_URL``
指向假 provider）→ 断言假 provider 收到 >=1 个请求、run ``status == completed``。
``SE_PROVIDER=1`` 是显式 opt-in：宿主环境本身可能已有 ``ANTHROPIC_BASE_URL``。
未实现（``se.run`` 仍走 ``PlanningExecutor``）时以 AssertionError 失败。

原脚本保留为 ``ticket_15_bad.py``：它自己构造 ``DirectModelExecutor``，
没有经过 ``se.run``，因此把假 DONE 当成了证据。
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
    from se.runtime import PlanningExecutor
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    se = None
    PlanningExecutor = None
    _IMPORT_ERROR = exc

assert se is not None and PlanningExecutor is not None and callable(getattr(se, "run", None)), (
    f"#15 未实现：se.run / PlanningExecutor 不可用：{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)

REQUESTS: list[str] = []


def _render_document(prompt: str) -> dict:
    """Use the official renderer so the fake reply satisfies doc_verify."""
    ticket = json.loads(prompt)
    task_id = str(ticket["task_id"])
    with tempfile.TemporaryDirectory(prefix="se-verify-15-doc-") as tmp:
        outcome = PlanningExecutor().run({"task_id": task_id}, Path(tmp))
    payload = outcome["result"]["payload"]
    assert isinstance(payload, dict), outcome
    return payload


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        prompt = body["messages"][0]["content"]
        REQUESTS.append(self.path)
        payload = _render_document(prompt)
        message = {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        data = json.dumps(message, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def main() -> int:
    assert UV is not None, "找不到 uv，无法启动 se run"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    env = os.environ.copy()
    env["SE_PROVIDER"] = "1"
    env["ANTHROPIC_BASE_URL"] = base
    env["ANTHROPIC_API_KEY"] = "test"
    try:
        proc = subprocess.run(
            [UV, "run", "se", "run", "--idea", "第二批 #15 provider 验收"],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    finally:
        server.shutdown()
        server.server_close()

    assert proc.returncode == 0, (
        f"se run 退出码 {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert lines, f"se run 没有输出 run-id：{proc.stdout!r}"
    run_id = lines[-1]
    assert len(REQUESTS) >= 1, f"se.run 没有请求假 provider：provider_requests={len(REQUESTS)}"

    run_dir = REPO / "runs" / run_id
    assert run_dir.is_dir(), f"run 目录不存在：{run_dir}"
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed", f"run.status={state.get('status')!r}"
    artifacts = sorted(path.name for path in (run_dir / "artifacts").glob("*.md"))
    assert artifacts, f"没有 artifacts：{run_dir / 'artifacts'}"

    print(
        "OK",
        run_id,
        f"provider_requests={len(REQUESTS)}",
        f"artifacts={len(artifacts)}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
