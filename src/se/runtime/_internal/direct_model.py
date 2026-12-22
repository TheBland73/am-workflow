"""Real model provider (G-34 port): Anthropic API with parent-owned retries.

The orchestrator is the only authority for timeouts and retries (spec-runtime
§4.4 / D-009). The official SDK defaults to ``max_retries=2`` and retries on
timeouts too, which would make the real request count exceed ``max_attempts``
and hide the failure classification. This adapter therefore constructs the
client with ``max_retries=0`` and owns the retry loop, the backoff and the
classification itself.

Failure classification (``ProviderError.kind``):

- ``retryable``: 408 / 409 / 425 / 429 / 5xx and connection errors; retried
  until ``max_attempts``, then reported with the total attempt count.
- ``fatal``: other 4xx such as 401 / 403 / 404 / 400; never retried.
- ``timeout``: ``APITimeoutError``; never retried, so a slow provider cannot
  multiply the caller's ``timeout_s`` by ``max_attempts``.
- ``contract``: a 200 reply whose text is not a JSON object matching the
  requested schema; never retried (a deterministic failure).

A 5xx error body is itself valid JSON; it is classified from the HTTP status
before any body parsing, so it is never mistaken for ``contract``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import anthropic

from .usage import anthropic_usage_report

#: HTTP statuses that are worth another attempt (429 + 408/409/425).
_RETRYABLE_STATUS = frozenset({408, 409, 425, 429})

#: The closed set of ``ProviderError.kind`` values.
PROVIDER_ERROR_KINDS = frozenset({"retryable", "fatal", "timeout", "contract"})


class ProviderError(Exception):
    """A real-provider failure with a machine-readable kind and attempt count.

    ``attempts`` is the total number of HTTP requests actually made, not the
    remaining budget. A ``fatal`` / ``timeout`` / ``contract`` failure made one
    request; an exhausted ``retryable`` failure made ``max_attempts``.
    """

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        attempts: int,
        status_code: int | None = None,
        finish_reason: str | None = None,
    ) -> None:
        if kind not in PROVIDER_ERROR_KINDS:
            raise ValueError(f"未知的 ProviderError.kind：{kind!r}")
        super().__init__(message)
        self.kind = kind
        self.attempts = attempts
        self.status_code = status_code
        self.finish_reason = finish_reason


class _ContractViolation(Exception):
    """Internal marker: a 200 reply that cannot satisfy the output contract."""


def _is_retryable_status(status_code: int) -> bool:
    return status_code in _RETRYABLE_STATUS or 500 <= status_code <= 599


def _strip_code_fence(text: str) -> str:
    """Accept a JSON object wrapped in a single ``` / ```json fence.

    The contract is still "a JSON object"; this only removes the transport
    decoration some models add. Prose such as ``not json`` is left untouched
    and fails to parse.
    """
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    first_newline = stripped.find("\n")
    if first_newline < 0:
        return stripped
    body = stripped[first_newline + 1 :]
    if body.rstrip().endswith("```"):
        body = body.rstrip()[:-3]
    return body.strip()


_JSON_TYPE_NAMES = frozenset({"object", "array", "string", "number", "integer", "boolean", "null"})


def _matches_json_type(value: Any, expected: str) -> bool:
    """Check the JSON-Schema subset used by ticket payloads.

    ``bool`` is a subclass of ``int`` in Python, so integer / number checks must
    exclude it explicitly.
    """
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _check_schema(value: Any, schema: Mapping[str, Any], path: str) -> None:
    """Validate the small schema subset used by the provider call.

    Only ``type`` / ``properties`` / ``required`` / ``items`` /
    ``additionalProperties`` are enforced; unknown keywords are ignored so this
    stays a dependency-free check rather than a second JSON-Schema engine.
    """
    expected = schema.get("type")
    if isinstance(expected, str) and expected in _JSON_TYPE_NAMES:
        if not _matches_json_type(value, expected):
            raise _ContractViolation(f"{path} 的类型应为 {expected}")

    if isinstance(value, Mapping):
        required = schema.get("required")
        if isinstance(required, Sequence) and not isinstance(required, (str, bytes)):
            missing = [key for key in required if key not in value]
            if missing:
                raise _ContractViolation(f"{path} 缺少必需字段：{', '.join(missing)}")
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            for key, subschema in properties.items():
                if key in value and isinstance(subschema, Mapping):
                    _check_schema(value[key], subschema, f"{path}.{key}")
            if schema.get("additionalProperties") is False:
                extra = sorted(str(key) for key in value if key not in properties)
                if extra:
                    raise _ContractViolation(f"{path} 含未声明字段：{', '.join(extra)}")

    if isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                _check_schema(item, items, f"{path}[{index}]")


def _parse_payload(text: str, schema: Mapping[str, Any] | None) -> dict[str, Any]:
    """Parse the first JSON object and validate it against *schema*.

    Some providers (DeepSeek observed in 15e) append transport decoration after
    the object - an extra ``}``, a closing fence, or ``<｜｜DSML｜｜ ...>`` tool
    markers. ``raw_decode`` stops at the end of the first value, so that
    decoration is ignored. Only the decoration is tolerated: the first value
    must still be an object and must still satisfy *schema*.
    """
    raw = _strip_code_fence(text)
    try:
        payload: Any = json.JSONDecoder().raw_decode(raw)[0]
    except ValueError as exc:
        raise _ContractViolation(f"模型正文不是合法 JSON：{raw[:80]!r}") from exc
    if not isinstance(payload, dict):
        raise _ContractViolation("模型正文不是 JSON 对象")
    if schema is not None:
        _check_schema(payload, schema, "$")
    return cast("dict[str, Any]", payload)


def _ticket_request(
    ticket: Mapping[str, Any],
) -> tuple[str, str, Mapping[str, Any] | None]:
    """Extract the assembled request fields a direct ticket carries.

    Input assembly belongs to the E domain and is not part of this ticket, so a
    ticket without a ``prompt`` falls back to its own JSON: a deterministic
    request that still exercises the provider instead of guessing at missing
    slices.
    """
    system = ticket.get("system")
    prompt = ticket.get("prompt")
    schema = ticket.get("schema")
    system_text = system if isinstance(system, str) else ""
    if isinstance(prompt, str):
        prompt_text = prompt
    else:
        prompt_text = json.dumps(dict(ticket), ensure_ascii=False, sort_keys=True, default=str)
    schema_value = schema if isinstance(schema, Mapping) else None
    return system_text, prompt_text, schema_value


def _system_with_schema(system: str, schema: Mapping[str, Any] | None) -> str:
    if schema is None:
        return system
    instruction = (
        "Return only one JSON object that conforms to the JSON Schema below. "
        "Do not add prose or code fences.\n"
        + json.dumps(schema, ensure_ascii=False, sort_keys=True)
    )
    return f"{system}\n\n{instruction}" if system else instruction


class DirectModelExecutor:
    """Call the official Anthropic SDK for one structured model reply.

    The class is the v1 direct implementation of both public runtime ports
    (G-34): :meth:`run` satisfies ``ExecutorAdapter`` (D-092 in-process ticket)
    and :meth:`respond` satisfies ``ModelProvider`` (structured model output).
    :meth:`complete` is the shared low-level call they build on, so injecting
    the executor or the provider never fails with an ``AttributeError``.

    Parameters are injected by the caller (they are not read from
    ``config/__init__.py`` in this ticket): ``max_attempts`` counts total
    requests including the first, ``timeout_s`` bounds one request, and
    ``backoff_s`` only sleeps between retryable failures. ``base_url`` is passed
    straight to the SDK, which appends ``/v1/messages``.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "claude-opus-5-5",
        max_attempts: int = 3,
        timeout_s: float = 120.0,
        backoff_s: float = 1.0,
        max_tokens: int = 8192,
        client: Any | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError(f"max_attempts 必须 >= 1，当前为 {max_attempts!r}")
        if timeout_s <= 0:
            raise ValueError(f"timeout_s 必须为正数，当前为 {timeout_s!r}")
        if backoff_s < 0:
            raise ValueError(f"backoff_s 不能为负数，当前为 {backoff_s!r}")
        if max_tokens < 1:
            raise ValueError(f"max_tokens 必须 >= 1，当前为 {max_tokens!r}")
        self._api_key = api_key
        self._base_url = base_url
        self._model = model
        self._max_attempts = max_attempts
        self._timeout_s = timeout_s
        self._backoff_s = backoff_s
        self._max_tokens = max_tokens
        self._client: Any = client
        self._last_attempts = 0
        # #157: last successful/attempted response's normalised usage report
        # (side channel; never part of the payload contract).
        self._last_usage: dict[str, Any] | None = None

    @property
    def last_attempts(self) -> int:
        """Total requests made by the most recent ``complete()`` call."""
        return self._last_attempts

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def max_attempts(self) -> int:
        return self._max_attempts

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    def _client_or_create(self) -> Any:
        if self._client is not None:
            # D-009: retries belong to the parent. An injected Anthropic client
            # still carries the SDK default ``max_retries=2``, so disable it on
            # the injected instance as well; non-SDK fakes have no such knob.
            try:
                self._client.max_retries = 0
            except AttributeError:
                pass
            return self._client
        kwargs: dict[str, Any] = {"max_retries": 0, "timeout": self._timeout_s}
        if self._api_key is not None:
            kwargs["api_key"] = self._api_key
        if self._base_url is not None:
            kwargs["base_url"] = self._base_url
        self._client = anthropic.Anthropic(**kwargs)
        return self._client

    def _parse_response(
        self, response: Any, schema: Mapping[str, Any] | None, attempt: int
    ) -> dict[str, Any]:
        raw_finish = getattr(response, "stop_reason", None)
        if raw_finish == "max_tokens":
            finish_reason: str | None = "length"
        elif isinstance(raw_finish, str) and raw_finish:
            finish_reason = raw_finish
        else:
            finish_reason = None
        if finish_reason == "length":
            raise ProviderError(
                "contract",
                f"模型响应被截断（finish_reason=length，stop_reason={raw_finish!r}）",
                attempts=attempt,
                finish_reason=finish_reason,
            )
        content = getattr(response, "content", None)
        if not isinstance(content, Sequence) or isinstance(content, (str, bytes)):
            # A 200 reply that is not a Message envelope: no content blocks.
            suffix = f"（finish_reason={finish_reason}）" if finish_reason else ""
            raise ProviderError(
                "contract",
                f"模型响应缺少 content 块{suffix}",
                attempts=attempt,
                finish_reason=finish_reason,
            )
        text = "".join(block.text for block in content if getattr(block, "type", None) == "text")
        try:
            return _parse_payload(text, schema)
        except _ContractViolation as exc:
            suffix = f"（finish_reason={finish_reason}）" if finish_reason else ""
            raise ProviderError(
                "contract",
                f"{exc}{suffix}",
                attempts=attempt,
                finish_reason=finish_reason,
            ) from exc

    def respond(
        self,
        *,
        role: str,
        ticket_kind: str,
        node_id: str,
        attempt: int,
        system: str = "",
        prompt: str | None = None,
        schema: Mapping[str, Any] | None = None,
        model: str | None = None,
    ) -> Mapping[str, Any]:
        """``ModelProvider`` port (G-34): one structured reply as a unified envelope.

        The port signature only carries the ticket identity. A caller that has
        the assembled input package also passes ``system`` / ``prompt`` /
        ``schema``; without them the identity itself is the deterministic
        prompt, so the port stays callable before E-domain input assembly lands.
        A provider failure is raised as :class:`ProviderError` for the caller to
        classify; the executor's :meth:`run` turns it into a failed outcome.
        """
        if prompt is None:
            prompt = json.dumps(
                {
                    "role": role,
                    "ticket_kind": ticket_kind,
                    "node_id": node_id,
                    "attempt": attempt,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        payload = self.complete(system=system, prompt=prompt, schema=schema, model=model)
        return {
            "files_modified": [],
            "evidence": [],
            "payload": payload,
            "self_report": "direct model reply",
        }

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        """``ExecutorAdapter`` port (G-34) for a ``direct`` ticket.

        A direct ticket runs in the orchestrator process (D-092), so there is no
        child pid and ``on_start`` / ``run_dir`` are unused here. The model
        reply is wrapped in the unified envelope (D-026). Provider failures are
        reported as a non-zero ``returncode`` instead of raising, mirroring
        ``CliAgentExecutor``; a timeout also sets ``timed_out`` so the
        orchestrator applies its parent-authoritative verdict.
        """
        del run_dir, on_start
        system, prompt, schema = _ticket_request(ticket)
        requested = ticket.get("model")
        model = requested if isinstance(requested, str) and requested.strip() else None
        try:
            envelope = self.respond(
                role=str(ticket.get("role", "")),
                ticket_kind=str(ticket.get("kind", "")),
                node_id=str(ticket.get("node_id", "")),
                attempt=int(ticket.get("attempt_no") or 1),
                system=system,
                prompt=prompt,
                schema=schema,
                model=model,
            )
        except ProviderError as exc:
            outcome: dict[str, Any] = {
                "returncode": 1,
                "pid": None,
                "result": None,
                "error": {
                    "kind": exc.kind,
                    "attempts": exc.attempts,
                    "status_code": exc.status_code,
                    "message": str(exc),
                    "finish_reason": exc.finish_reason,
                },
            }
            if exc.kind == "timeout":
                outcome["timed_out"] = True
                outcome["timeout_s"] = self._timeout_s
            if self._last_usage is not None:
                outcome["usage"] = self._last_usage
            return outcome
        if ticket.get("response_kind") == "goal":
            evidence = [{"type": "artifact", "ref": "targets/goal.json", "summary": "goal"}]
            envelope = {**envelope, "evidence": evidence}
        outcome = {"returncode": 0, "pid": None, "result": envelope}
        if self._last_usage is not None:
            outcome["usage"] = self._last_usage
        return outcome

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        schema: Mapping[str, Any] | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Return the parsed JSON payload, or raise :class:`ProviderError`."""
        client = self._client_or_create()
        request_system = _system_with_schema(system, schema)
        messages = [{"role": "user", "content": prompt}]
        chosen_model = model if isinstance(model, str) and model.strip() else self._model
        # Only retryable failures fall through to the next iteration.
        last_error: BaseException | None = None
        self._last_attempts = 0
        self._last_usage = None
        for attempt in range(1, self._max_attempts + 1):
            self._last_attempts = attempt
            try:
                response = client.messages.create(
                    model=chosen_model,
                    max_tokens=self._max_tokens,
                    system=request_system,
                    messages=messages,
                )
            except json.JSONDecodeError as exc:
                # The SDK raises this for a 200 whose body is not JSON; it is a
                # deterministic contract failure, not a transport failure.
                raise ProviderError(
                    "contract",
                    f"模型响应不是合法 JSON：{exc}",
                    attempts=attempt,
                ) from exc
            except anthropic.APITimeoutError as exc:
                raise ProviderError(
                    "timeout",
                    f"模型请求超时（timeout_s={self._timeout_s!r}）",
                    attempts=attempt,
                ) from exc
            except anthropic.APIStatusError as exc:
                if not _is_retryable_status(exc.status_code):
                    raise ProviderError(
                        "fatal",
                        f"模型请求返回不可重试的 HTTP {exc.status_code}",
                        attempts=attempt,
                        status_code=exc.status_code,
                    ) from exc
                last_error = exc
            except anthropic.APIConnectionError as exc:
                last_error = exc
            except anthropic.APIError as exc:
                raise ProviderError("fatal", f"模型请求失败：{exc}", attempts=attempt) from exc
            else:
                # Capture before parsing: a contract failure still consumed the
                # reported tokens, and the outcome's error path keeps the report.
                self._last_usage = anthropic_usage_report(
                    response, model=chosen_model, attempts=attempt
                )
                return self._parse_response(response, schema, attempt)

            if attempt < self._max_attempts:
                time.sleep(self._backoff_s)

        raise ProviderError(
            "retryable",
            f"模型请求连续 {self._max_attempts} 次可重试失败",
            attempts=self._max_attempts,
        ) from last_error
