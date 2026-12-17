"""157b: executor usage extraction (CLI stdout formats + direct provider usage)."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import openai
import pytest

from se.runtime import CliAgentExecutor, DirectModelExecutor, OpenAICompatibleExecutor

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- #
# helpers: run an explicit-argv child that prints canned stdout
# --------------------------------------------------------------------------- #


def _run_stdout(tmp_path: Path, stdout_text: str) -> dict[str, Any]:
    payload = tmp_path / "payload.txt"
    payload.write_text(stdout_text, encoding="utf-8")
    code = "import sys; sys.stdout.write(open(sys.argv[1], encoding='utf-8').read())"
    executor = CliAgentExecutor((sys.executable, "-c", code, str(payload)), timeout_s=30)
    outcome = executor.run({"id": "T1.1-a1-N_code"}, tmp_path / "run")
    return dict(outcome)


def _stdout_jsonl(events: Sequence[dict[str, Any]]) -> str:
    return "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n"


# --------------------------------------------------------------------------- #
# pi sample: 13 assistant message_end (requests), trap usage in turn_end/agent_end
# --------------------------------------------------------------------------- #


def _pi_events() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    total_in, total_out, total_cache = 23124, 3916, 202752
    per = 13
    for index in range(per):
        usage = {
            "input": total_in // per + (1 if index < total_in % per else 0),
            "output": total_out // per + (1 if index < total_out % per else 0),
            "cacheRead": total_cache // per + (1 if index < total_cache % per else 0),
            "cacheWrite": 0,
            "reasoning": 50,
            "totalTokens": 0,
            "cost": {
                "input": 0,
                "output": 0,
                "cacheRead": 0,
                "cacheWrite": 0,
                "total": 0.0001,
                "totalFromProvider": True,
            },
        }
        usage["totalTokens"] = usage["input"] + usage["output"] + usage["cacheRead"]
        message = {
            "role": "assistant",
            "content": [{"type": "text", "text": f"step {index}"}],
            "usage": usage,
            "model": "deepseek-flash",
            "provider": "deepseek",
        }
        events.append({"type": "message_start", "message": {"role": "assistant", "content": []}})
        events.append({"type": "message_end", "message": message})
        # Traps: the same usage repeated in turn_end / agent_end must not double count.
        events.append({"type": "turn_end", "message": message})
        events.append({"type": "agent_end", "messages": [message]})
    names = ["bash"] * 17 + ["read"] * 3 + ["write"] * 1
    for index, name in enumerate(names):
        call_id = f"call-{index}"
        events.append(
            {
                "type": "tool_execution_start",
                "toolCallId": call_id,
                "toolName": name,
                "args": {"command": "echo SECRET_TOOL_ARG"},
            }
        )
        end: dict[str, Any] = {
            "type": "tool_execution_end",
            "toolCallId": call_id,
            "toolName": name,
            "result": {"content": [{"type": "text", "text": "SECRET_TOOL_RESULT"}]},
        }
        if index == 0:
            end["isError"] = True
        if index == 1:
            end["result"]["isError"] = True
        events.append(end)
    return events


def test_pi_stdout_usage_is_summed_once_without_double_counting(tmp_path: Path) -> None:
    outcome = _run_stdout(tmp_path, _stdout_jsonl(_pi_events()))
    report = outcome["usage"]
    assert report["reporter"] == "pi"
    assert report["harness"] == "pi"
    assert report["model"] == "deepseek-flash"
    assert report["tokens"] == {
        "input": 23124,
        "output": 3916,
        "cache_read": 202752,
        "cache_write": 0,
        "total": 229792,
    }
    assert report["requests"] == 13
    assert report["cost"]["source"] == "reported"
    assert report["cost"]["usd"] == pytest.approx(0.0013)
    tools = report["tool_calls"]
    assert tools["total"] == 21
    assert tools["errors"] == 2
    assert tools["by_name"] == {"bash": 17, "read": 3, "write": 1}
    # Existing outcome keys are intact.
    assert {"returncode", "pid", "result", "stdout", "stderr"} <= set(outcome)
    assert outcome["returncode"] == 0
    assert outcome["result"] is None
    assert "SECRET_TOOL_ARG" in outcome["stdout"]


# --------------------------------------------------------------------------- #
# DSH sample: 22 step_end (requests) + 59 tool_call / 1 error
# --------------------------------------------------------------------------- #


def _dsh_events() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [
        {"type": "session", "sessionId": "session-x", "cwd": "C:/work", "model": "deepseek-v4-pro"},
        {"type": "status", "phase": "turn_start", "turn": 1},
    ]
    total_in, total_out, total_cache = 73029, 9310, 1205120
    per = 22
    for index in range(per):
        events.append({"type": "status", "phase": "step_start", "turn": 1, "step": index + 1})
        usage = {
            "inputTokens": total_in // per + (1 if index < total_in % per else 0),
            "outputTokens": total_out // per + (1 if index < total_out % per else 0),
            "cacheReadTokens": total_cache // per + (1 if index < total_cache % per else 0),
            "cacheWriteTokens": 0,
            "totalTokens": 0,
        }
        usage["totalTokens"] = (
            usage["inputTokens"] + usage["outputTokens"] + usage["cacheReadTokens"]
        )
        events.append(
            {"type": "status", "phase": "step_end", "turn": 1, "step": index + 1, "usage": usage}
        )
    events.append({"type": "status", "phase": "turn_end", "turn": 1})
    tool_names = ["pwsh"] * 40 + ["read"] * 19
    for index, name in enumerate(tool_names):
        events.append(
            {
                "type": "tool_call",
                "callId": f"call-{index}",
                "tool": name,
                "input": {"command": "echo SECRET_TOOL_ARG"},
            }
        )
        events.append(
            {
                "type": "tool_result",
                "callId": f"call-{index}",
                "status": "error" if index == 0 else "completed",
                "result": "SECRET_TOOL_RESULT",
            }
        )
    events.append(
        {"type": "final", "sessionId": "session-x", "reason": {"kind": "completed"}, "text": "done"}
    )
    return events


def test_dsh_stdout_usage_is_summed_per_step_with_tool_errors(tmp_path: Path) -> None:
    outcome = _run_stdout(tmp_path, _stdout_jsonl(_dsh_events()))
    report = outcome["usage"]
    assert report["reporter"] == "dsh"
    assert report["harness"] == "dsh"
    assert report["model"] == "deepseek-v4-pro"
    assert report["tokens"] == {
        "input": 73029,
        "output": 9310,
        "cache_read": 1205120,
        "cache_write": 0,
        "total": 1287459,
    }
    assert report["requests"] == 22
    assert report["cost"] == {"usd": None, "source": "none"}
    tools = report["tool_calls"]
    assert tools["total"] == 59
    assert tools["errors"] == 1
    assert tools["by_name"] == {"pwsh": 40, "read": 19}


# --------------------------------------------------------------------------- #
# claude --output-format json sample
# --------------------------------------------------------------------------- #


def test_claude_stdout_usage_cost_and_turns(tmp_path: Path) -> None:
    reply = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "done",
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 200,
            "cache_read_input_tokens": 300,
            "cache_creation_input_tokens": 50,
        },
        "total_cost_usd": 0.012345,
        "num_turns": 7,
        "model": "claude-opus-5-5",
        "modelUsage": {"claude-opus-5-5": {"inputTokens": 1000}},
    }
    outcome = _run_stdout(tmp_path, json.dumps(reply, ensure_ascii=False) + "\n")
    report = outcome["usage"]
    assert report["reporter"] == "claude"
    assert report["harness"] == "claude"
    assert report["model"] == "claude-opus-5-5"
    assert report["tokens"] == {
        "input": 1000,
        "output": 200,
        "cache_read": 300,
        "cache_write": 50,
        "total": 1550,
    }
    assert report["cost"] == {"usd": 0.012345, "source": "reported"}
    assert report["requests"] == 7
    assert report["tool_calls"] is None


def test_claude_stdout_model_falls_back_to_single_model_usage_key(tmp_path: Path) -> None:
    reply = {
        "type": "result",
        "usage": {"input_tokens": 1, "output_tokens": 2},
        "modelUsage": {"claude-sonnet-x": {"inputTokens": 1}},
    }
    outcome = _run_stdout(tmp_path, json.dumps(reply))
    assert outcome["usage"]["model"] == "claude-sonnet-x"
    assert outcome["usage"]["requests"] is None
    assert outcome["usage"]["cost"] == {"usd": None, "source": "none"}


# --------------------------------------------------------------------------- #
# degradation: no usable usage → no ``usage`` key, existing outcome intact
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "stdout_text",
    [
        '{"type":"result","result":"plain legacy reply"}\n',
        "not json at all\n",
        '{"type":"something","foo":1}\n',
        '{"type":"message_end","message":{"role":"user","content":[{"type":"text","text":"hi"}]}}\n',
        '{"hello":"world","usage":{"foo":1}}\n',
        '{"type":"result","usage":{}}\n',
    ],
)
def test_output_without_usage_does_not_attach_a_report(tmp_path: Path, stdout_text: str) -> None:
    outcome = _run_stdout(tmp_path, stdout_text)
    assert "usage" not in outcome
    assert outcome["returncode"] == 0
    assert {"pid", "result", "stdout", "stderr"} <= set(outcome)


def test_cli_executor_harness_property(tmp_path: Path) -> None:
    registered = CliAgentExecutor("claude")
    assert registered.harness == "claude"
    explicit = CliAgentExecutor((sys.executable, "-c", "print(1)"))
    assert explicit.harness is None


def test_empty_usage_object_is_not_a_reported_harness(tmp_path: Path) -> None:
    """QA NIT: ``usage:{}`` must degrade to unavailable, not a reported all-zero run."""
    pi_events = ['{"type":"message_end","message":{"role":"assistant","content":[],"usage":{}}}']
    outcome = _run_stdout(tmp_path, _stdout_jsonl([json.loads(pi_events[0])]))
    assert "usage" not in outcome
    dsh_events = [
        '{"type":"status","phase":"step_end","usage":{}}',
        '{"type":"final","text":"done"}',
    ]
    outcome2 = _run_stdout(tmp_path, _stdout_jsonl([json.loads(item) for item in dsh_events]))
    assert "usage" not in outcome2


# --------------------------------------------------------------------------- #
# direct executors: Anthropic + OpenAI response.usage
# --------------------------------------------------------------------------- #


def _anthropic_reply(
    text: str = '{"ok": true}', *, with_usage: bool = True, model: str = "claude-opus-5-5"
) -> Any:
    message = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], model=model)
    if with_usage:
        message.usage = SimpleNamespace(
            input_tokens=1000,
            output_tokens=200,
            cache_read_input_tokens=300,
            cache_creation_input_tokens=50,
        )
    return message


def _openai_reply(
    text: str = '{"ok": true}', *, with_usage: bool = True, model: str = "gpt-test"
) -> Any:
    message = SimpleNamespace(content=text)
    reply = SimpleNamespace(choices=[SimpleNamespace(message=message)], model=model)
    if with_usage:
        reply.usage = SimpleNamespace(
            prompt_tokens=1000,
            completion_tokens=200,
            prompt_tokens_details=SimpleNamespace(cached_tokens=300),
        )
    return reply


class _AnthropicMessages:
    def __init__(self, outcomes: Sequence[Any]) -> None:
        self._outcomes = list(outcomes)

    def create(self, **kwargs: Any) -> Any:
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _AnthropicClient:
    def __init__(self, outcomes: Sequence[Any]) -> None:
        self.messages = _AnthropicMessages(outcomes)


class _OpenAICompletions(_AnthropicMessages):
    pass


class _OpenAIClient:
    def __init__(self, outcomes: Sequence[Any]) -> None:
        self.chat = SimpleNamespace(completions=_OpenAICompletions(outcomes))


def _anthropic_status_error(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "http://provider.test/v1/messages")
    body = {"type": "error", "error": {"type": "test_error", "message": "boom"}}
    response = httpx2.Response(status, request=request, json=body)
    return anthropic.APIStatusError("boom", response=response, body=body)


def _openai_status_error(status: int) -> openai.APIStatusError:
    request = httpx2.Request("POST", "http://provider.test/v1/chat/completions")
    body = {"error": {"message": "boom", "type": "test_error"}}
    response = httpx2.Response(status, request=request, json=body)
    return openai.APIStatusError("boom", response=response, body=body)


_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def _ticket() -> dict[str, Any]:
    return {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "doc",
        "role": "coder",
        "executor": "direct",
        "prompt": "say ok",
        "system": "",
        "schema": _SCHEMA,
    }


def test_direct_anthropic_usage_attached_to_outcome(tmp_path: Path) -> None:
    executor = DirectModelExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_AnthropicClient([_anthropic_reply()]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 0
    assert outcome["result"]["payload"] == {"ok": True}
    report = outcome["usage"]
    assert report["reporter"] == "anthropic"
    assert report["harness"] is None
    assert report["model"] == "claude-opus-5-5"
    assert report["tokens"] == {
        "input": 1000,
        "output": 200,
        "cache_read": 300,
        "cache_write": 50,
        "total": 1550,
    }
    assert report["requests"] == 1
    assert report["cost"] == {"usd": None, "source": "none"}
    assert report["tool_calls"] is None


def test_direct_anthropic_requests_count_retry_attempts(tmp_path: Path) -> None:
    executor = DirectModelExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_AnthropicClient([_anthropic_status_error(500), _anthropic_reply()]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 0
    assert outcome["usage"]["requests"] == 2


def test_direct_anthropic_without_usage_has_no_report(tmp_path: Path) -> None:
    executor = DirectModelExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_AnthropicClient([_anthropic_reply(with_usage=False)]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 0
    assert "usage" not in outcome


def test_direct_contract_failure_keeps_the_consumed_usage(tmp_path: Path) -> None:
    executor = DirectModelExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_AnthropicClient([_anthropic_reply("not-json")]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 1
    assert outcome["error"]["kind"] == "contract"
    assert outcome["usage"]["reporter"] == "anthropic"
    assert outcome["usage"]["tokens"]["total"] == 1550
    assert outcome["usage"]["requests"] == 1


def test_direct_openai_usage_normalises_cached_tokens(tmp_path: Path) -> None:
    executor = OpenAICompatibleExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_OpenAIClient([_openai_reply()]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 0
    report = outcome["usage"]
    assert report["reporter"] == "openai"
    assert report["harness"] is None
    assert report["model"] == "gpt-test"
    # prompt_tokens=1000 includes cached=300 -> input=700, cache_read=300, total=1200.
    assert report["tokens"] == {
        "input": 700,
        "output": 200,
        "cache_read": 300,
        "cache_write": 0,
        "total": 1200,
    }
    assert report["requests"] == 1
    assert report["cost"] == {"usd": None, "source": "none"}


def test_direct_openai_retry_then_success_counts_attempts(tmp_path: Path) -> None:
    executor = OpenAICompatibleExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_OpenAIClient([_openai_status_error(429), _openai_reply()]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 0
    assert outcome["usage"]["requests"] == 2


def test_direct_openai_without_usage_has_no_report(tmp_path: Path) -> None:
    executor = OpenAICompatibleExecutor(
        api_key="test",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=_OpenAIClient([_openai_reply(with_usage=False)]),
    )
    outcome = executor.run(_ticket(), tmp_path)
    assert outcome["returncode"] == 0
    assert "usage" not in outcome
