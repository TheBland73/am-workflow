"""CLI 模型适配器（S18 · 03 R7）：逐行 JSON、纯文本回退、超时树杀与环境白名单。"""
from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from pathlib import Path

import pytest

from app.config import settings
from app.llm.pool import ModelInfo, ProviderInfo, pool
from app.llm.providers.cli import CliAdapter, CliError, cli_env
from app.llm.types import GenParams, Message


def _provider(tmp_path: Path, timeout_s: int = 30) -> ProviderInfo:
    return ProviderInfo(id=1, name="cli", protocol="openai_chat",
                        base_url=str(tmp_path), timeout_s=timeout_s)


def _model(tmp_path: Path, script: Path, timeout_s: int = 30) -> ModelInfo:
    provider = _provider(tmp_path, timeout_s)
    return ModelInfo(
        id=1, provider_id=1, model_name=json.dumps([sys.executable, str(script)]),
        display_name="fake-cli", kind="cli", provider=provider,
    )


def _script(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "fake_cli.py"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def test_json_protocol_streams_text_tool_calls_and_usage(tmp_path: Path) -> None:
    script = _script(tmp_path, """
        import json, sys
        request = json.loads(sys.stdin.readline())
        tail = request["messages"][-1]["content"]
        print(json.dumps({"type": "text_delta", "text": "hello "}), flush=True)
        print(json.dumps({"type": "text_delta", "text": tail}), flush=True)
        print(json.dumps({"type": "usage",
                          "usage": {"input_tokens": 7, "output_tokens": 3}}), flush=True)
        print(json.dumps({"type": "done", "stop_reason": "stop", "message": {
            "role": "assistant", "content": "hello " + tail,
            "tool_calls": [{"id": "t1", "name": "finish", "args": {"summary": "ok"}}],
        }}), flush=True)
    """)
    adapter = CliAdapter(model=_model(tmp_path, script))

    async def run():
        events = [event async for event in adapter.stream(
            [Message(role="user", content="ping")], None, GenParams())]
        return events

    events = asyncio.run(run())
    assert [event.text for event in events if event.kind == "text_delta"] == ["hello ", "ping"]
    done = next(event for event in events if event.kind == "done")
    assert done.message is not None
    assert done.message.content == "hello ping"
    assert done.message.tool_calls[0].name == "finish"
    assert done.usage is not None
    assert done.usage.input_tokens == 7
    assert done.usage.estimated is False


def test_plain_text_fallback_estimates_usage(tmp_path: Path) -> None:
    script = _script(tmp_path, """
        import sys
        sys.stdin.readline()
        print("plain line", flush=True)
    """)
    adapter = CliAdapter(model=_model(tmp_path, script))

    message = asyncio.run(adapter.chat(
        [Message(role="user", content="hi")], None, GenParams()))
    assert "plain line" in message.content
    assert message.usage is not None
    assert message.usage.estimated is True
    assert message.usage.total > 0


def test_timeout_kills_cli_process(tmp_path: Path) -> None:
    script = _script(tmp_path, """
        import sys, time
        sys.stdin.readline()
        time.sleep(30)
    """)
    adapter = CliAdapter(model=_model(tmp_path, script, timeout_s=1))

    with pytest.raises(CliError) as caught:
        asyncio.run(adapter.chat([Message(role="user", content="hi")], None, GenParams()))
    assert caught.value.code == "E_CLI_TIMEOUT"


def test_nonzero_exit_is_reported(tmp_path: Path) -> None:
    script = _script(tmp_path, """
        import sys
        sys.stdin.readline()
        print("boom", file=sys.stderr)
        raise SystemExit(3)
    """)
    adapter = CliAdapter(model=_model(tmp_path, script))

    with pytest.raises(CliError) as caught:
        asyncio.run(adapter.chat([Message(role="user", content="hi")], None, GenParams()))
    assert caught.value.code == "E_CLI_EXIT"
    assert "boom" in str(caught.value)


def test_count_tokens_estimate_supports_json_protocol(tmp_path: Path) -> None:
    adapter = CliAdapter(model=_model(tmp_path, _script(tmp_path, "pass")))
    assert adapter.count_tokens_estimate([Message(role="user", content="12345678")]) == 2


def test_cli_env_drops_secrets() -> None:
    env = cli_env({
        "PATH": "x", "HOME": "h", "AM_DATA_DIR": "d",
        "OPENAI_API_KEY": "secret", "GITHUB_TOKEN": "secret", "AM_SECRET": "secret",
    })
    assert env == {"PATH": "x", "HOME": "h", "AM_DATA_DIR": "d"}


def test_adapter_for_dispatches_by_kind(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "cli_routes", True)
    model = _model(tmp_path, _script(tmp_path, "pass"))
    assert isinstance(pool.adapter_for(model), CliAdapter)

    monkeypatch.setattr(settings, "cli_routes", False)
    http_model = ModelInfo(
        id=2, provider_id=1, model_name="gpt-4.1-mini", display_name="http",
        kind="http", provider=_provider(tmp_path),
    )
    adapter = pool.adapter_for(http_model)
    assert adapter.protocol == "openai_chat"
