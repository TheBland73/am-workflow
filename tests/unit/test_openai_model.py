"""Unit + live tests for the OpenAI-compatible provider (15d, D-078).

Unit tests inject a fake SDK client and exercise retry / timeout /
classification without any network or real key. The live test is the only
place that talks to a real OpenAI-compatible endpoint; it is skipped unless
``SE_LIVE=1`` and an API key are present, and the default gate excludes it via
the ``live`` marker (acceptance e).
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any

import httpx2
import openai
import pytest

from se.runtime import OpenAICompatibleExecutor, ProviderError

SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def _reply(text: str | None, finish_reason: str | None = None) -> Any:
    """A minimal stand-in for ``openai.types.chat.ChatCompletion``."""
    message = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish_reason)])


def _request() -> httpx2.Request:
    return httpx2.Request("POST", "http://provider.test/v1/chat/completions")


def _status_error(status: int) -> openai.APIStatusError:
    body = {"error": {"message": "boom", "type": "test_error"}}
    response = httpx2.Response(status, request=_request(), json=body)
    return openai.APIStatusError("boom", response=response, body=body)


def _timeout() -> openai.APITimeoutError:
    return openai.APITimeoutError(request=_request())


def _connection_error() -> openai.APIConnectionError:
    return openai.APIConnectionError(request=_request())


class _FakeCompletions:
    def __init__(self, outcomes: Sequence[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _FakeClient:
    def __init__(self, outcomes: Sequence[Any]) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(outcomes))

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.chat.completions.calls


def _provider(client: _FakeClient, **kwargs: Any) -> OpenAICompatibleExecutor:
    options: dict[str, Any] = {
        "api_key": "test",
        "max_attempts": 3,
        "timeout_s": 5.0,
        "backoff_s": 0.0,
        "client": client,
    }
    options.update(kwargs)
    return OpenAICompatibleExecutor(**options)


class TestFailureClassification:
    pytestmark = pytest.mark.unit

    def test_two_server_errors_then_success_use_three_attempts(self) -> None:
        client = _FakeClient([_status_error(500), _status_error(500), _reply('{"ok": true}')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}
        assert provider.last_attempts == 3
        assert len(client.calls) == 3

    def test_exhausted_server_errors_are_retryable_with_total_attempts(self) -> None:
        client = _FakeClient([_status_error(500), _status_error(502), _status_error(503)])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "retryable"
        assert caught.value.attempts == 3
        assert len(client.calls) == 3

    def test_rate_limit_is_retryable(self) -> None:
        client = _FakeClient([_status_error(429), _reply('{"ok": true}')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}
        assert provider.last_attempts == 2

    def test_connection_error_is_retryable(self) -> None:
        client = _FakeClient([_connection_error(), _reply('{"ok": true}')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}
        assert provider.last_attempts == 2

    def test_401_is_fatal_and_not_retried(self) -> None:
        client = _FakeClient([_status_error(401)])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "fatal"
        assert caught.value.attempts == 1
        assert caught.value.status_code == 401
        assert len(client.calls) == 1

    def test_timeout_is_not_retried(self) -> None:
        client = _FakeClient([_timeout(), _reply('{"ok": true}')])
        provider = _provider(client, max_attempts=2, timeout_s=0.5)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "timeout"
        assert caught.value.attempts == 1
        assert len(client.calls) == 1

    def test_non_json_text_is_contract_and_not_retried(self) -> None:
        client = _FakeClient([_reply("not json")])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1
        assert len(client.calls) == 1

    def test_length_finish_reason_is_truncation_contract_even_for_valid_json(self) -> None:
        client = _FakeClient([_reply('{"ok": true}', finish_reason="length")])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        exc = caught.value
        assert exc.kind == "contract"
        assert exc.attempts == 1
        assert exc.finish_reason == "length"
        assert "truncated" in str(exc).lower() or "截断" in str(exc)
        assert len(client.calls) == 1

    def test_stop_finish_reason_still_succeeds(self) -> None:
        client = _FakeClient([_reply('{"ok": true}', finish_reason="stop")])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}

    def test_contract_error_preserves_finish_reason(self) -> None:
        client = _FakeClient([_reply('{"ok": "yes"}', finish_reason="stop")])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.finish_reason == "stop"

    def test_missing_content_is_contract_and_not_retried(self) -> None:
        client = _FakeClient([_reply(None)])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1

    def test_missing_choices_is_contract_and_not_retried(self) -> None:
        client = _FakeClient([SimpleNamespace(choices=[])])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1

    def test_non_json_response_body_is_contract_and_not_retried(self) -> None:
        client = _FakeClient([json.JSONDecodeError("Expecting value", "", 0)])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1

    def test_schema_mismatch_is_contract(self) -> None:
        client = _FakeClient([_reply('{"ok": "yes"}')])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1

    def test_json_code_fence_is_unwrapped(self) -> None:
        client = _FakeClient([_reply('```json\n{"ok": true}\n```')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}

    def test_sdk_retries_are_disabled_and_connection_options_are_passed(self) -> None:
        captured: dict[str, Any] = {}

        def fake_openai(**kwargs: Any) -> _FakeClient:
            captured.update(kwargs)
            return _FakeClient([_reply('{"ok": true}')])

        monkeypatch = pytest.MonkeyPatch()
        try:
            monkeypatch.setattr(openai, "OpenAI", fake_openai)
            provider = OpenAICompatibleExecutor(
                api_key="test",
                base_url="http://provider.test/v1",
                max_attempts=3,
                timeout_s=5.0,
                backoff_s=0.0,
            )
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        finally:
            monkeypatch.undo()

        assert captured["max_retries"] == 0
        assert captured["timeout"] == 5.0
        assert captured["base_url"] == "http://provider.test/v1"
        assert captured["api_key"] == "test"

    def test_json_mode_without_a_schema_still_instructs_json(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client)

        assert provider.complete(system="", prompt="p") == {"ok": True}

        request = client.calls[0]
        assert request["response_format"] == {"type": "json_object"}
        assert "json" in request["messages"][0]["content"].lower()

    def test_injected_client_sdk_retries_are_disabled(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        client.max_retries = 2
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}
        assert client.max_retries == 0

    def test_request_uses_json_object_and_embeds_the_schema(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client)

        provider.complete(system="be terse", prompt="p", schema=SCHEMA)

        request = client.calls[0]
        assert request["response_format"] == {"type": "json_object"}
        system = request["messages"][0]
        assert system["role"] == "system"
        assert "be terse" in system["content"]
        assert json.dumps(SCHEMA, ensure_ascii=False, sort_keys=True) in system["content"]
        assert request["messages"][1] == {"role": "user", "content": "p"}
        assert request["model"] == "gpt-4o-mini"
        assert request["max_tokens"] == 8192

    def test_request_uses_configured_max_tokens(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client, max_tokens=16384)

        provider.complete(system="s", prompt="p", schema=SCHEMA)

        assert client.calls[0]["max_tokens"] == 16384

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"max_attempts": 0},
            {"timeout_s": 0},
            {"backoff_s": -1},
            {"max_tokens": 0},
        ],
    )
    def test_invalid_options_are_rejected(self, kwargs: Mapping[str, Any]) -> None:
        with pytest.raises(ValueError):
            _provider(_FakeClient([]), **kwargs)


class TestPorts:
    """The public class is injected as ``ExecutorAdapter`` / ``ModelProvider``."""

    pytestmark = pytest.mark.unit

    TICKET: dict[str, Any] = {
        "id": "T1.1-a1-N_doc",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_doc",
        "kind": "doc",
        "role": "pm",
        "executor": "direct",
        "prompt": "return ok",
        "schema": SCHEMA,
    }

    def test_run_returns_the_unified_envelope_without_a_child_pid(self, tmp_path: Any) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        assert outcome["returncode"] == 0
        assert outcome["pid"] is None
        result = outcome["result"]
        assert isinstance(result, Mapping)
        assert set(result) == {"files_modified", "evidence", "payload", "self_report"}
        assert result["payload"] == {"ok": True}
        assert client.calls[0]["messages"][1]["content"] == "return ok"

    def test_run_reports_a_provider_failure_as_a_nonzero_exit(self, tmp_path: Any) -> None:
        client = _FakeClient([_status_error(401)])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        assert outcome["returncode"] == 1
        assert outcome["result"] is None
        assert outcome["error"]["kind"] == "fatal"
        assert outcome["error"]["attempts"] == 1

    def test_run_failure_error_includes_finish_reason(self, tmp_path: Any) -> None:
        client = _FakeClient([_reply('{"ok": true}', finish_reason="length")])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        assert outcome["returncode"] == 1
        assert outcome["result"] is None
        error = outcome["error"]
        assert error["kind"] == "contract"
        assert error["attempts"] == 1
        assert error["status_code"] is None
        assert error["finish_reason"] == "length"
        assert error["message"]

    def test_run_fatal_error_has_no_finish_reason(self, tmp_path: Any) -> None:
        client = _FakeClient([_status_error(401)])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        error = outcome["error"]
        assert error["kind"] == "fatal"
        assert error["attempts"] == 1
        assert error["status_code"] == 401
        assert error["finish_reason"] is None
        assert error["message"]

    def test_run_timeout_is_marked_for_the_orchestrator(self, tmp_path: Any) -> None:
        client = _FakeClient([_timeout()])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        assert outcome["returncode"] == 1
        assert outcome["timed_out"] is True
        assert outcome["timeout_s"] == 5.0

    def test_respond_is_callable_through_the_model_provider_signature(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client)

        envelope = provider.respond(role="pm", ticket_kind="doc", node_id="N_doc", attempt=1)

        assert envelope["payload"] == {"ok": True}
        prompt = client.calls[0]["messages"][1]["content"]
        assert "pm" in prompt and "doc" in prompt


@pytest.mark.live
def test_live_openai_request() -> None:
    """One real request; skipped offline so the default gate never reads a key."""
    if os.environ.get("SE_LIVE", "0") != "1":
        pytest.skip("SE_LIVE != 1：跳过真实模型请求（D-078）")
    if not os.environ.get("OPENAI_API_KEY"):
        pytest.skip("OPENAI_API_KEY 未设置")

    provider = OpenAICompatibleExecutor(
        api_key=os.environ.get("OPENAI_API_KEY"),
        base_url=os.environ.get("OPENAI_BASE_URL"),
        model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        max_attempts=1,
        timeout_s=120.0,
    )
    result = provider.complete(
        system='Reply with JSON only: {"ok": true}',
        prompt='Return exactly {"ok": true}.',
        schema=SCHEMA,
    )
    assert result == {"ok": True}
