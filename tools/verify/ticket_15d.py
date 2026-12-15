#!/usr/bin/env python3
"""#15d 验收：OpenAI 兼容协议 provider 适配。

离线可跑：本机起一个假服务器，模拟 OpenAI 的 ``POST /v1/chat/completions``，
不连 DeepSeek、不读真实 key。断言覆盖 acceptance (a)–(e)：

- (a) ``OpenAICompatibleExecutor.complete(system=, prompt=, schema=)`` 与
  ``DirectModelExecutor`` 同签名，暴露 ``last_attempts``；
- (b) 结构化输出走 ``response_format={"type":"json_object"}``，system 里附
  JSON Schema 全文，返回内容按 schema 校验；
- (c) 失败分类逐条对齐：retryable / fatal / timeout / contract；
- (d) 配置或环境变量都能选择 provider；本脚本经公开 ``se.run`` 观察装配；
- (e) 真 key 只出现在 ``live`` 标记的 pytest 用例里，默认门禁不收集。

未实现时必须在导入处报 AssertionError（不是语法错误）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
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
    import se
    from se.config import load_config
    from se.runtime import DirectModelExecutor, OpenAICompatibleExecutor, ProviderError
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    se = None
    load_config = None
    DirectModelExecutor = None
    OpenAICompatibleExecutor = None
    ProviderError = None
    _IMPORT_ERROR = exc

assert OpenAICompatibleExecutor is not None and ProviderError is not None, (
    "#15d 未实现：se.runtime.OpenAICompatibleExecutor / ProviderError 不可用："
    f"{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：适配器与错误类型从包根公开入口导入；依据：acceptance (a)

SCHEMA: dict = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}

#: Queued replies: ``(delay_s, status, body)``. A str body is sent verbatim.
RESPONSES: list[tuple[float, int, object]] = []
#: Every HTTP request the SDK actually sends, in arrival order.
REQUESTS: list[dict] = []


def completion(content: str) -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "test-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def error_body(message: str) -> dict:
    return {"error": {"message": message, "type": "server_error", "param": None, "code": None}}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {}
        REQUESTS.append({"path": self.path, "body": body})
        delay, status, payload = RESPONSES.pop(0)
        if delay:
            time.sleep(delay)
        data = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload).encode()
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


def executor(base: str, **kwargs: object) -> object:
    options: dict[str, object] = {
        "api_key": "test",
        "base_url": f"{base}/v1",
        "model": "test-model",
        "max_attempts": 3,
        "timeout_s": 5.0,
        "backoff_s": 0.01,
    }
    options.update(kwargs)
    return OpenAICompatibleExecutor(**options)  # type: ignore[arg-type]


def expect(kind: str, attempts: int, call) -> None:
    try:
        call()
    except ProviderError as exc:
        assert (exc.kind, exc.attempts) == (kind, attempts), (
            f"期望 {kind}/{attempts}，实际 {exc.kind}/{exc.attempts}"
        )
    else:
        raise AssertionError(f"期望 ProviderError({kind!r})，实际调用成功")


def config_selection() -> None:
    """(d) 配置与 SE_MODEL_PROVIDER 都能选中 provider，且彼此不冲突。"""
    assert se is not None and load_config is not None, "se.run / load_config 不可用"
    captured: dict = {}

    class _Capture:
        def __init__(self, runs_dir: object, **kwargs: object) -> None:
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            captured["idea"] = idea
            return Path("captured-run")

    previous_provider = os.environ.get("SE_MODEL_PROVIDER")
    previous_se_provider = os.environ.get("SE_PROVIDER")
    original_orchestrator = se.Orchestrator
    try:
        se.Orchestrator = _Capture  # type: ignore[attr-defined]
        os.environ["SE_PROVIDER"] = "1"
        os.environ.pop("SE_MODEL_PROVIDER", None)
        with tempfile.TemporaryDirectory(prefix="se-verify-15d-cfg-") as tmp:
            path = Path(tmp) / "se.toml"
            path.write_text(
                "\n".join(
                    [
                        "[model]",
                        'provider = "openai"',
                        'base_url = "http://127.0.0.1:1/v1"',
                        'name = "test-model"',
                        'api_key_env = "TEST_OPENAI_KEY"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            se.run("config selects openai", config=load_config(path))
            assert isinstance(captured["direct_executor"], OpenAICompatibleExecutor), (
                "model.provider=openai 未选中 OpenAICompatibleExecutor"
            )

            # 环境变量覆盖配置，两种开关并存不冲突。
            path.write_text('[model]\nprovider = "anthropic"\n', encoding="utf-8")
            os.environ["SE_MODEL_PROVIDER"] = "openai"
            se.run("env selects openai", config=load_config(path))
            assert isinstance(captured["direct_executor"], OpenAICompatibleExecutor), (
                "SE_MODEL_PROVIDER=openai 未覆盖 model.provider"
            )

            # 无覆盖时回到配置的 anthropic。
            os.environ.pop("SE_MODEL_PROVIDER", None)
            path.write_text('[model]\nprovider = "anthropic"\n', encoding="utf-8")
            se.run("config selects anthropic", config=load_config(path))
            assert isinstance(captured["direct_executor"], DirectModelExecutor), (
                "model.provider=anthropic 未选中 DirectModelExecutor"
            )
    finally:
        se.Orchestrator = original_orchestrator  # type: ignore[attr-defined]
        for key, value in (
            ("SE_MODEL_PROVIDER", previous_provider),
            ("SE_PROVIDER", previous_se_provider),
        ):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    # 断言：配置与 SE_MODEL_PROVIDER 都能选中 provider，环境变量覆盖不冲突；依据：acceptance (d)


def live_marker() -> None:
    """(e) 默认 pytest 不收集 live；显式 -m live 且 SE_LIVE=0 时 skip。"""
    assert UV is not None, "找不到 uv，无法跑 live 用例入口"
    default = subprocess.run(
        [UV, "run", "pytest", "-q", "tests/unit/test_openai_model.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "SE_LIVE": "0"},
    )
    assert default.returncode == 0, (
        f"默认门禁收集了 live 用例或测试失败\nSTDOUT:\n{default.stdout}\nSTDERR:\n{default.stderr}"
    )
    live = subprocess.run(
        [UV, "run", "pytest", "-q", "-m", "live", "tests/unit/test_openai_model.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "SE_LIVE": "0"},
    )
    assert live.returncode == 0, (
        f"SE_LIVE=0 时 live 用例没有 skip\nSTDOUT:\n{live.stdout}\nSTDERR:\n{live.stderr}"
    )
    # 断言：真 key 只在 live 用例里使用，默认 pytest 不收集，不进 CI；依据：acceptance (e)


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        # (a)(b) 正常返回：按 schema 解析，且请求体符合 OpenAI 结构化输出约定。
        RESPONSES[:] = [(0, 200, completion('{"ok": true}'))]
        provider = executor(base)
        assert provider.complete(system="be terse", prompt="p", schema=SCHEMA) == {"ok": True}
        assert provider.last_attempts == 1, provider.last_attempts
        # 断言：complete(system=, prompt=, schema=) 返回符合 schema 的 dict，暴露 last_attempts；依据：acceptance (a)

        request = REQUESTS[-1]
        assert request["path"].endswith("/chat/completions"), request["path"]
        body = request["body"]
        assert body["response_format"] == {"type": "json_object"}, body.get("response_format")
        system_text = body["messages"][0]["content"]
        assert json.dumps(SCHEMA, ensure_ascii=False, sort_keys=True) in system_text, system_text
        assert body["model"] == "test-model", body.get("model")
        # 断言：response_format=json_object，system 附 JSON Schema 全文；依据：acceptance (b)

        # (b) schema 不符合 → contract，不重试。
        RESPONSES[:] = [(0, 200, completion('{"ok": "yes"}'))]
        expect(
            "contract", 1, lambda: executor(base).complete(system="s", prompt="p", schema=SCHEMA)
        )
        # 断言：200 但内容不符合 schema 归 contract；依据：acceptance (b)

        # (c) 两次 500 后 200 → 第 3 次成功。
        RESPONSES[:] = [
            (0, 500, error_body("boom")),
            (0, 500, error_body("boom")),
            (0, 200, completion('{"ok": true}')),
        ]
        provider = executor(base)
        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}
        assert provider.last_attempts == 3, provider.last_attempts
        # 断言：两次 500 后 200，last_attempts == 3；依据：acceptance (c)

        # (c) 连续 500 → retryable，用满 max_attempts。
        RESPONSES[:] = [(0, 500, error_body("boom"))] * 3
        expect(
            "retryable", 3, lambda: executor(base).complete(system="s", prompt="p", schema=SCHEMA)
        )
        # 断言：连续 500 → retryable 且 attempts == max_attempts；依据：acceptance (c)

        # (c) 401 → fatal，不重试。
        RESPONSES[:] = [(0, 401, error_body("no"))]
        expect("fatal", 1, lambda: executor(base).complete(system="s", prompt="p", schema=SCHEMA))
        # 断言：401 → fatal 且 attempts == 1；依据：acceptance (c)

        # (c) 响应超时 → timeout，不重试。
        RESPONSES[:] = [(2.0, 200, completion('{"ok": true}'))]
        started = time.monotonic()
        expect(
            "timeout",
            1,
            lambda: executor(base, max_attempts=2, timeout_s=0.5).complete(
                system="s", prompt="p", schema=SCHEMA
            ),
        )
        assert time.monotonic() - started < 5, "超时失败耗时超过 5s"
        # 断言：响应超时 → timeout，且在有限时间内失败；依据：acceptance (c)

        # (c) 200 但 content 不是合法 JSON → contract，不重试。
        RESPONSES[:] = [(0, 200, completion("not json"))]
        expect(
            "contract", 1, lambda: executor(base).complete(system="s", prompt="p", schema=SCHEMA)
        )
        # 断言：200 但 content 非 JSON → contract 且 attempts == 1；依据：acceptance (c)
    finally:
        server.shutdown()
        server.server_close()

    config_selection()
    live_marker()

    print("OK 15d")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
