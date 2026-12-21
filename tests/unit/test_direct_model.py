"""Unit + live tests for the real model provider (G-34, D-078).

Unit tests inject a fake SDK client and exercise retry / timeout /
classification without any network. The live test is the only place that
touches the real Anthropic API; it is skipped unless ``SE_LIVE=1`` and an API
key are present (D-078), so the default gate never reads a key or goes online.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from se.runtime import DirectModelExecutor, ProviderError

SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def _reply(text: str, stop_reason: str | None = None) -> Any:
    """A minimal stand-in for ``anthropic.types.Message`` (content blocks)."""
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason
    )


def _request() -> httpx2.Request:
    return httpx2.Request("POST", "http://provider.test/v1/messages")


def _status_error(status: int) -> anthropic.APIStatusError:
    body = {"type": "error", "error": {"type": "test_error", "message": "boom"}}
    response = httpx2.Response(status, request=_request(), json=body)
    classes: dict[int, type[anthropic.APIStatusError]] = {
        401: anthropic.AuthenticationError,
        429: anthropic.RateLimitError,
        500: anthropic.InternalServerError,
    }
    return classes.get(status, anthropic.APIStatusError)("boom", response=response, body=body)


def _timeout() -> anthropic.APITimeoutError:
    return anthropic.APITimeoutError(request=_request())


def _connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=_request())


class _FakeMessages:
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
        self.messages = _FakeMessages(outcomes)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.messages.calls


def _provider(client: _FakeClient, **kwargs: Any) -> DirectModelExecutor:
    options: dict[str, Any] = {
        "api_key": "test",
        "max_attempts": 3,
        "timeout_s": 5.0,
        "backoff_s": 0.0,
        "client": client,
    }
    options.update(kwargs)
    return DirectModelExecutor(**options)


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

    def test_max_tokens_is_normalized_to_length_and_truncation_contract(self) -> None:
        client = _FakeClient([_reply('{"ok": true}', stop_reason="max_tokens")])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        exc = caught.value
        assert exc.kind == "contract"
        assert exc.attempts == 1
        assert exc.finish_reason == "length"
        assert "truncated" in str(exc).lower() or "截断" in str(exc)
        assert len(client.calls) == 1

    def test_end_turn_stop_reason_still_succeeds(self) -> None:
        client = _FakeClient([_reply('{"ok": true}', stop_reason="end_turn")])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}

    def test_contract_error_preserves_finish_reason(self) -> None:
        client = _FakeClient([_reply('{"ok": "yes"}', stop_reason="end_turn")])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.finish_reason == "end_turn"

    def test_missing_content_is_contract_and_not_retried(self) -> None:
        client = _FakeClient([SimpleNamespace(content=None)])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1
        assert len(client.calls) == 1

    def test_non_json_response_body_is_contract_and_not_retried(self) -> None:
        # The real SDK raises JSONDecodeError for a malformed 2xx body; the
        # provider must translate it instead of letting it escape.
        client = _FakeClient([json.JSONDecodeError("Expecting value", "", 0)])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1
        assert len(client.calls) == 1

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

    def test_trailing_extra_brace_is_tolerated(self) -> None:
        """15e: DeepSeek sometimes appends one extra ``}``; keep the object."""
        client = _FakeClient([_reply('{"ok": true}}')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}

    def test_trailing_dsml_marker_is_tolerated(self) -> None:
        """15e: DeepSeek sometimes appends ``<｜｜DSML｜｜ ...>`` after JSON."""
        client = _FakeClient([_reply('{"ok": true}</｜｜DSML｜｜ invoke>')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}

    def test_pure_garbage_is_still_contract(self) -> None:
        """Tolerating decoration must not turn non-JSON text into a payload."""
        client = _FakeClient([_reply("not json")])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"
        assert caught.value.attempts == 1

    def test_two_concatenated_objects_take_the_first(self) -> None:
        """Documented 15e choice: the first object wins; the rest is decoration."""
        client = _FakeClient([_reply('{"ok": true}{"ok": false}')])
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}

    def test_trailing_decoration_does_not_bypass_schema(self) -> None:
        """Only decoration is ignored: the first object must still match SCHEMA."""
        client = _FakeClient([_reply('{"other": 1}}</｜｜DSML｜｜ invoke>')])
        provider = _provider(client)

        with pytest.raises(ProviderError) as caught:
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert caught.value.kind == "contract"

    def test_request_uses_default_and_configured_max_tokens(self) -> None:
        default_client = _FakeClient([_reply('{"ok": true}')])
        _provider(default_client).complete(system="s", prompt="p", schema=SCHEMA)
        assert default_client.calls[0]["max_tokens"] == 8192

        custom_client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(custom_client, max_tokens=16384)
        provider.complete(system="s", prompt="p", schema=SCHEMA)
        assert custom_client.calls[0]["max_tokens"] == 16384

    def test_sdk_retries_are_disabled_and_timeout_is_passed(self) -> None:
        captured: dict[str, Any] = {}

        def fake_anthropic(**kwargs: Any) -> _FakeClient:
            captured.update(kwargs)
            return _FakeClient([_reply('{"ok": true}')])

        monkeypatch = pytest.MonkeyPatch()
        try:
            monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic)
            provider = DirectModelExecutor(
                api_key="test",
                base_url="http://provider.test",
                max_attempts=3,
                timeout_s=5.0,
                backoff_s=0.0,
            )
            provider.complete(system="s", prompt="p", schema=SCHEMA)
        finally:
            monkeypatch.undo()

        assert captured["max_retries"] == 0
        assert captured["timeout"] == 5.0
        assert captured["base_url"] == "http://provider.test"
        assert captured["api_key"] == "test"

    def test_injected_client_sdk_retries_are_disabled(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        client.max_retries = 2
        provider = _provider(client)

        assert provider.complete(system="s", prompt="p", schema=SCHEMA) == {"ok": True}
        assert client.max_retries == 0

    def test_schema_instruction_reaches_the_system_prompt(self) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client)

        provider.complete(system="be terse", prompt="p", schema=SCHEMA)
        system = client.calls[0]["system"]
        assert "be terse" in system
        assert json.dumps(SCHEMA, ensure_ascii=False, sort_keys=True) in system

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
        assert result["files_modified"] == []
        assert result["payload"] == {"ok": True}
        assert client.calls[0]["messages"][0]["content"] == "return ok"

    def test_run_reports_a_provider_failure_as_a_nonzero_exit(self, tmp_path: Any) -> None:
        client = _FakeClient([_status_error(401)])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        assert outcome["returncode"] == 1
        assert outcome["result"] is None
        assert outcome["error"]["kind"] == "fatal"
        assert outcome["error"]["attempts"] == 1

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

    def test_run_truncated_error_includes_finish_reason(self, tmp_path: Any) -> None:
        client = _FakeClient([_reply('{"ok": true}', stop_reason="max_tokens")])
        provider = _provider(client)

        outcome = provider.run(self.TICKET, tmp_path)

        assert outcome["returncode"] == 1
        assert outcome["result"] is None
        error = outcome["error"]
        assert error["kind"] == "contract"
        assert error["attempts"] == 1
        assert error["finish_reason"] == "length"
        assert "truncated" in error["message"].lower() or "截断" in error["message"]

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
        prompt = client.calls[0]["messages"][0]["content"]
        assert "pm" in prompt and "doc" in prompt

    def test_run_without_prompt_falls_back_to_the_ticket_json(self, tmp_path: Any) -> None:
        client = _FakeClient([_reply('{"ok": true}')])
        provider = _provider(client)
        ticket = dict(self.TICKET)
        ticket.pop("prompt")

        provider.run(ticket, tmp_path)

        prompt = client.calls[0]["messages"][0]["content"]
        assert "T1.1-a1-N_doc" in prompt


@pytest.mark.live
def test_live_anthropic_request() -> None:
    """One real request; skipped offline so the default gate never reads a key."""
    if os.environ.get("SE_LIVE", "0") != "1":
        pytest.skip("SE_LIVE != 1：跳过真实模型请求（D-078）")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("ANTHROPIC_API_KEY 未设置")

    provider = DirectModelExecutor(max_attempts=1, timeout_s=120.0)
    result = provider.complete(
        system='Reply with JSON only: {"ok": true}',
        prompt='Return exactly {"ok": true}.',
        schema=SCHEMA,
    )
    assert result == {"ok": True}
