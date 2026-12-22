"""Usage extraction from executor output (#157 / D-112, D-113).

The usage ledger is a side channel: this module only *reads* what an executor
already reports and normalises it into one report shape; it never changes a
verdict, a result envelope or an outcome's existing keys.

CLI harnesses are recognised by their event-stream shape, not by the harness
name or version (``#153``'s registry may not exist yet, and explicit-argv fake
harnesses have no registry name):

- claude ``--output-format json``: one JSON object with ``usage`` (and usually
  ``total_cost_usd`` / ``num_turns`` / ``modelUsage``);
- pi ``--mode json``: JSONL; *assistant* ``message_end`` events carry
  ``message.usage`` (``input`` / ``output`` / ``cacheRead`` / ``cacheWrite`` /
  ``totalTokens`` / ``cost.total``), tool calls are ``tool_execution_start`` /
  ``tool_execution_end``;
- DSH ``--json``: JSONL; ``status`` events with ``phase == "step_end"`` carry
  ``usage`` (``inputTokens`` / ``outputTokens`` / ``cacheReadTokens`` /
  ``cacheWriteTokens`` / ``totalTokens``), tool calls are ``tool_call`` /
  ``tool_result``.

Token buckets follow one convention (see ``docs/usage-observability.md``):
``input`` is the *uncached* input, ``cache_read`` / ``cache_write`` are cache
buckets and ``total`` is always the sum of the four buckets.  Each model request
is counted exactly once: pi usage is read from assistant ``message_end`` events
only (``turn_end`` / ``agent_end`` repeat it), DSH usage from ``step_end`` only.

Anything else (legacy fake claude output, unknown harness, malformed JSON)
leaves the outcome without a ``usage`` key so the ledger can record the
execution as ``unavailable`` without affecting scheduling.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

_TOKEN_KEYS = ("input", "output", "cache_read", "cache_write", "total")


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if value != value or value in (float("inf"), float("-inf")):
        return 0
    return max(int(value), 0)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return float(value) if value >= 0 else None


def _field(obj: Any, name: str) -> Any:
    """Read *name* from an object attribute or a mapping (SDK/fake friendly)."""
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _empty_tokens() -> dict[str, int]:
    return {key: 0 for key in _TOKEN_KEYS}


def _tokens(input_: int, output: int, cache_read: int, cache_write: int) -> dict[str, int]:
    return {
        "input": input_,
        "output": output,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "total": input_ + output + cache_read + cache_write,
    }


def _report(
    reporter: str,
    *,
    harness: str | None,
    model: str | None,
    tokens: dict[str, int],
    cost_usd: float | None,
    requests: int | None,
    tool_calls: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "reporter": reporter,
        "harness": harness,
        "model": model,
        "tokens": tokens,
        "cost": {
            "usd": cost_usd,
            "source": "reported" if cost_usd is not None else "none",
        },
        "requests": requests,
        "tool_calls": tool_calls,
    }


def _jsonl_events(stdout: str | None) -> list[dict[str, Any]]:
    if not stdout:
        return []
    events: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            loaded = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(loaded, dict):
            events.append(loaded)
    return events


def _has_event(events: list[dict[str, Any]], names: frozenset[str]) -> bool:
    return any(event.get("type") in names for event in events)


def _tool_name(value: Any) -> str:
    return value if isinstance(value, str) and value.strip() else "unknown"


def _claude_report(reply: Mapping[str, Any]) -> dict[str, Any] | None:
    usage = reply.get("usage")
    if not isinstance(usage, Mapping):
        return None
    known = (
        usage.get("input_tokens"),
        usage.get("output_tokens"),
        usage.get("cache_read_input_tokens"),
        usage.get("cache_creation_input_tokens"),
    )
    if all(value is None for value in known):
        # A JSON object that merely happens to carry a ``usage`` key is not a
        # claude reply (e.g. ``{"usage": {"foo": 1}}``): no known token field →
        # no usage report, so an unknown format degrades to unavailable.
        return None
    tokens = _tokens(
        _nonneg_int(usage.get("input_tokens")),
        _nonneg_int(usage.get("output_tokens")),
        _nonneg_int(usage.get("cache_read_input_tokens")),
        _nonneg_int(usage.get("cache_creation_input_tokens")),
    )
    cost_usd = _number(reply.get("total_cost_usd"))
    turns = reply.get("num_turns")
    requests = turns if type(turns) is int and turns >= 0 else None
    model = reply.get("model")
    if not isinstance(model, str) or not model.strip():
        model_usage = reply.get("modelUsage")
        model = (
            next(iter(model_usage))
            if isinstance(model_usage, Mapping) and len(model_usage) == 1
            else None
        )
    return _report(
        "claude",
        harness="claude",
        model=model if isinstance(model, str) and model.strip() else None,
        tokens=tokens,
        cost_usd=cost_usd,
        requests=requests,
        tool_calls=None,
    )


def _pi_report(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    tokens = _empty_tokens()
    requests = 0
    cost_total = 0.0
    cost_seen = False
    model: str | None = None
    by_name: dict[str, int] = {}
    tool_total = 0
    tool_errors = 0
    for event in events:
        kind = event.get("type")
        if kind == "message_end":
            message = event.get("message")
            if not isinstance(message, Mapping) or message.get("role") != "assistant":
                continue
            usage = message.get("usage")
            if not isinstance(usage, Mapping):
                continue
            if not any(
                usage.get(key) is not None
                for key in ("input", "output", "cacheRead", "cacheWrite", "totalTokens")
            ):
                # An empty/irrelevant usage object is not a usage report: do not
                # turn an old or unknown harness into a "reported all-zero" run.
                continue
            requests += 1
            tokens["input"] += _nonneg_int(usage.get("input"))
            tokens["output"] += _nonneg_int(usage.get("output"))
            tokens["cache_read"] += _nonneg_int(usage.get("cacheRead"))
            tokens["cache_write"] += _nonneg_int(usage.get("cacheWrite"))
            cost = usage.get("cost")
            if isinstance(cost, Mapping):
                amount = _number(cost.get("total"))
                if amount is not None:
                    cost_seen = True
                    cost_total += amount
            candidate = message.get("model")
            if isinstance(candidate, str) and candidate.strip():
                model = candidate.strip()
        elif kind == "tool_execution_start":
            name = _tool_name(event.get("toolName"))
            by_name[name] = by_name.get(name, 0) + 1
            tool_total += 1
        elif kind == "tool_execution_end":
            result = event.get("result")
            failed = bool(event.get("isError")) or (
                isinstance(result, Mapping) and bool(result.get("isError"))
            )
            if failed:
                tool_errors += 1
    if requests == 0:
        return None
    tokens["total"] = (
        tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"]
    )
    return _report(
        "pi",
        harness="pi",
        model=model,
        tokens=tokens,
        cost_usd=cost_total if cost_seen else None,
        requests=requests,
        tool_calls={
            "total": tool_total,
            "errors": tool_errors,
            "by_name": dict(sorted(by_name.items())),
        },
    )


def _dsh_report(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    tokens = _empty_tokens()
    requests = 0
    model: str | None = None
    by_name: dict[str, int] = {}
    tool_total = 0
    tool_errors = 0
    for event in events:
        kind = event.get("type")
        candidate = event.get("model")
        if isinstance(candidate, str) and candidate.strip():
            model = candidate.strip()
        if kind == "status" and event.get("phase") == "step_end":
            usage = event.get("usage")
            if not isinstance(usage, Mapping):
                continue
            if not any(
                usage.get(key) is not None
                for key in (
                    "inputTokens",
                    "outputTokens",
                    "cacheReadTokens",
                    "cacheWriteTokens",
                    "totalTokens",
                )
            ):
                continue
            requests += 1
            tokens["input"] += _nonneg_int(usage.get("inputTokens"))
            tokens["output"] += _nonneg_int(usage.get("outputTokens"))
            tokens["cache_read"] += _nonneg_int(usage.get("cacheReadTokens"))
            tokens["cache_write"] += _nonneg_int(usage.get("cacheWriteTokens"))
        elif kind == "tool_call":
            name = _tool_name(event.get("tool"))
            by_name[name] = by_name.get(name, 0) + 1
            tool_total += 1
        elif kind == "tool_result":
            if event.get("status") != "completed":
                tool_errors += 1
    if requests == 0:
        return None
    tokens["total"] = (
        tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"]
    )
    return _report(
        "dsh",
        harness="dsh",
        model=model,
        tokens=tokens,
        cost_usd=None,
        requests=requests,
        tool_calls={
            "total": tool_total,
            "errors": tool_errors,
            "by_name": dict(sorted(by_name.items())),
        },
    )


def cli_usage_report(stdout: str | None) -> dict[str, Any] | None:
    """Return the normalised usage report for a CLI harness stdout, or ``None``.

    Detection is by content, not by harness name: a whole-text claude JSON
    object, or a JSONL event stream whose event shapes identify pi or DSH.
    """
    if not stdout or not stdout.strip():
        return None
    stripped = stdout.strip()
    # claude ``--output-format json``: one JSON object for the whole run.
    try:
        whole = json.loads(stripped)
    except ValueError:
        whole = None
    if isinstance(whole, Mapping) and (
        "usage" in whole
        or "total_cost_usd" in whole
        or whole.get("type") == "result"
        or "modelUsage" in whole
    ):
        return _claude_report(whole)

    events = _jsonl_events(stdout)
    if not events:
        return None
    if _has_event(
        events,
        frozenset({"message_end", "turn_end", "agent_end", "tool_execution_start"}),
    ):
        return _pi_report(events)
    if _has_event(events, frozenset({"status", "final", "tool_call", "tool_result", "session"})):
        return _dsh_report(events)
    return None


def anthropic_usage_report(response: Any, *, model: str, attempts: int) -> dict[str, Any] | None:
    """Normalise an Anthropic ``Message`` response's usage (successful attempt)."""
    usage = _field(response, "usage")
    if usage is None:
        return None
    input_ = _field(usage, "input_tokens")
    output = _field(usage, "output_tokens")
    cache_read = _field(usage, "cache_read_input_tokens")
    cache_write = _field(usage, "cache_creation_input_tokens")
    if all(value is None for value in (input_, output, cache_read, cache_write)):
        return None
    reported_model = _field(response, "model")
    chosen = reported_model if isinstance(reported_model, str) and reported_model else model
    return _report(
        "anthropic",
        harness=None,
        model=chosen,
        tokens=_tokens(
            _nonneg_int(input_),
            _nonneg_int(output),
            _nonneg_int(cache_read),
            _nonneg_int(cache_write),
        ),
        cost_usd=None,
        requests=max(int(attempts), 0),
        tool_calls=None,
    )


def openai_usage_report(response: Any, *, model: str, attempts: int) -> dict[str, Any] | None:
    """Normalise an OpenAI chat-completions usage block (successful attempt).

    OpenAI's ``prompt_tokens`` *includes* cached tokens, so the uncached input
    bucket is ``prompt_tokens - prompt_tokens_details.cached_tokens``.  The
    contract's ``total`` remains the sum of the four buckets, which equals
    ``prompt_tokens + completion_tokens``.
    """
    usage = _field(response, "usage")
    if usage is None:
        return None
    prompt = _field(usage, "prompt_tokens")
    completion = _field(usage, "completion_tokens")
    if prompt is None and completion is None:
        return None
    detail = _field(usage, "prompt_tokens_details")
    cached_raw = _field(detail, "cached_tokens") if detail is not None else None
    cached = _nonneg_int(cached_raw)
    prompt_tokens = _nonneg_int(prompt)
    completion_tokens = _nonneg_int(completion)
    input_tokens = max(prompt_tokens - cached, 0)
    reported_model = _field(response, "model")
    chosen = reported_model if isinstance(reported_model, str) and reported_model else model
    return _report(
        "openai",
        harness=None,
        model=chosen,
        tokens=_tokens(input_tokens, completion_tokens, cached, 0),
        cost_usd=None,
        requests=max(int(attempts), 0),
        tool_calls=None,
    )


__all__ = [
    "anthropic_usage_report",
    "cli_usage_report",
    "openai_usage_report",
]
