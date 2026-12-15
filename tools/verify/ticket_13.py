#!/usr/bin/env python3
"""#13 验收：真 provider 的超时、重试与失败分类。

原 bash 对照：tools/verify/ticket_13.bash.bak
运行：uv run python tools/verify/ticket_13.py
未实现时应以 AssertionError 失败；导入失败也转成断言失败。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_IMPORT_ERROR: Exception | None = None
try:
    from se.runtime import DirectModelExecutor, ProviderError
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    DirectModelExecutor = None
    ProviderError = None
    _IMPORT_ERROR = exc

assert DirectModelExecutor is not None and ProviderError is not None, (
    f"#13 未实现：se.runtime.DirectModelExecutor / ProviderError 不可用："
    f"{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：真实 provider 与错误类型可从包根公开入口导入；依据：acceptance 1

RESPONSES: list[tuple[float, int, dict | str]] = []
#: Every HTTP request the SDK actually sends, in arrival order.
REQUESTS: list[int] = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        self.rfile.read(length)
        delay, status, body = RESPONSES.pop(0)
        REQUESTS.append(status)
        if delay:
            time.sleep(delay)
        if isinstance(body, str):
            # A malformed 200 body: the SDK gets these bytes verbatim.
            data = body.encode("utf-8")
        else:
            data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def log_message(self, *args: object) -> None:
        pass


def message(text: str) -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
SERVER_ERROR = {"type": "error", "error": {"type": "server_error", "message": "boom"}}


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        RESPONSES[:] = [
            (0, 500, SERVER_ERROR),
            (0, 500, SERVER_ERROR),
            (0, 200, message('{"ok": true}')),
        ]
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=3, timeout_s=5.0, backoff_s=0.01
        )
        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}, (
            "两次 500 后仍没有成功返回结构化结果"
        )
        # 断言：可重试错误最终成功返回解析后的 payload；依据：acceptance 1
        assert provider.last_attempts == 3, f"last_attempts={provider.last_attempts!r}"
        # 断言：两次 500 + 一次成功共尝试 3 次；依据：acceptance 1

        RESPONSES[:] = [(0, 500, SERVER_ERROR)] * 3
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=3, timeout_s=5.0, backoff_s=0.01
        )
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            assert exc.kind == "retryable" and exc.attempts == 3, (exc.kind, exc.attempts)
            # 断言：重试耗尽归类 retryable 且尝试 3 次；依据：acceptance 2
        else:
            assert False, "连续三次 500 没有失败"
            # 断言：重试耗尽必须失败；依据：acceptance 2

        # Parent-owned retries: the SDK's own max_retries must be disabled, so
        # max_attempts=2 sends exactly two HTTP requests (D-009).
        RESPONSES[:] = [(0, 500, SERVER_ERROR)] * 2
        before = len(REQUESTS)
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=2, timeout_s=5.0, backoff_s=0.01
        )
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            assert exc.kind == "retryable" and exc.attempts == 2, (exc.kind, exc.attempts)
        else:
            assert False, "连续两次 500 没有失败"
        sent = len(REQUESTS) - before
        assert sent == 2, f"max_attempts=2 实际发出 {sent} 个 HTTP 请求（SDK 内建重试未关闭）"
        # 断言：重试只由父进程执行，实际请求数 == max_attempts；依据：acceptance 2 / D-009

        RESPONSES[:] = [
            (0, 401, {"type": "error", "error": {"type": "authentication_error", "message": "no"}})
        ]
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=3, timeout_s=5.0, backoff_s=0.01
        )
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            assert exc.kind == "fatal" and exc.attempts == 1, (exc.kind, exc.attempts)
            # 断言：401 归类 fatal 且不重试；依据：acceptance 2
        else:
            assert False, "401 没有失败"
            # 断言：鉴权错误必须失败；依据：acceptance 2

        RESPONSES[:] = [(2.0, 200, message('{"ok": true}'))]
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=2, timeout_s=0.5, backoff_s=0.01
        )
        started = time.monotonic()
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            elapsed = time.monotonic() - started
            assert exc.kind == "timeout", f"kind={exc.kind!r}"
            # 断言：超时归类 timeout；依据：acceptance 3
            assert elapsed < 5, f"超时失败耗时 {elapsed:.1f}s，期望 < 5s"
            # 断言：超时在有限时间内失败；依据：acceptance 3
        else:
            assert False, "服务器延迟超过 timeout_s 却没有失败"
            # 断言：超时必须失败；依据：acceptance 3

        RESPONSES[:] = [(0, 200, message("not json"))]
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=3, timeout_s=5.0, backoff_s=0.01
        )
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            assert exc.kind == "contract" and exc.attempts == 1, (exc.kind, exc.attempts)
            # 断言：正文不可解析归类 contract 且不重试；依据：acceptance 3
        else:
            assert False, "200 但正文不是 JSON 却没有失败"
            # 断言：契约错误必须失败；依据：acceptance 3

        # A malformed 2xx body (not a Message envelope at all): the SDK raises
        # JSONDecodeError; it must still surface as ProviderError("contract").
        RESPONSES[:] = [(0, 200, "this body is not json")]
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=3, timeout_s=5.0, backoff_s=0.01
        )
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            assert exc.kind == "contract" and exc.attempts == 1, (exc.kind, exc.attempts)
            # 断言：非 JSON 响应体归类 contract 且不重试；依据：acceptance 3
        else:
            assert False, "200 但响应体不是 JSON 却没有失败"

        # A valid JSON Message envelope without ``content``.
        missing_content = {key: value for key, value in message("").items() if key != "content"}
        RESPONSES[:] = [(0, 200, missing_content)]
        provider = DirectModelExecutor(
            base_url=base, api_key="test", max_attempts=3, timeout_s=5.0, backoff_s=0.01
        )
        try:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        except ProviderError as exc:
            assert exc.kind == "contract" and exc.attempts == 1, (exc.kind, exc.attempts)
            # 断言：缺 content 归类 contract 且不重试；依据：acceptance 3
        else:
            assert False, "200 但缺少 content 却没有失败"
    finally:
        server.shutdown()

    assert UV is not None, "找不到 uv，无法跑 live 测试入口"
    # 断言：uv 在 PATH 上；依据：acceptance 4
    live = subprocess.run(
        [UV, "run", "pytest", "-q", "-m", "live", "tests/unit/test_direct_model.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "SE_LIVE": "0"},
    )
    assert live.returncode == 0, (
        f"live 测试入口退出码 {live.returncode}\nSTDOUT:\n{live.stdout}\nSTDERR:\n{live.stderr}"
    )
    # 断言：无凭据时 live 测试 skip 且退出 0；依据：acceptance 4

    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
