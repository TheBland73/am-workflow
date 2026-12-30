"""OpenAI-compatible provider (15d): structured reply over ``/chat/completions``.

The orchestrator stays provider-agnostic (D-100). This adapter speaks the
OpenAI chat-completions protocol, so it works against any compatible endpoint
(OpenAI, DeepSeek, a local gateway) selected by ``model.base_url``.

Failure classification is intentionally identical to ``DirectModelExecutor``
(D-097 / spec-execution §4.5); the shared helpers and :class:`ProviderError`
are imported from :mod:`._internal.direct_model` instead of duplicated, so the
two adapters cannot drift:

- ``retryable``: 408 / 409 / 425 / 429 / 5xx and connection errors; retried
  until ``max_attempts``, then reported with the total attempt count.
- ``fatal``: other 4xx such as 401 / 403 / 404 / 400; never retried.
- ``timeout``: ``openai.APITimeoutError``; never retried.
- ``contract``: a 200 reply whose content is not a JSON object matching the
  requested schema; never retried (a deterministic failure).

The SDK defaults to ``max_retries=2``; the client is constructed with
``max_retries=0`` so retries belong to the parent (D-009), matching
``DirectModelExecutor``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import openai

from .direct_model import (
    ProviderError,
    _ContractViolation,
    _is_retryable_status,
    _parse_payload,
    _system_with_schema,
    _ticket_request,
)
from .usage import openai_usage_report


class OpenAICompatibleExecutor:
    """Call an OpenAI-compatible endpoint for one structured model reply.

    The public surface mirrors :class:`DirectModelExecutor` (15d acceptance a):
    :meth:`complete` is the low-level call exposing :attr:`last_attempts`, and
    :meth:`respond` / :meth:`run` satisfy the ``ModelProvider`` /
    ``ExecutorAdapter`` ports so the same orchestrator wiring can inject either
    provider without branching.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "gpt-4o-mini",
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
        # #157: last normalised usage report (side channel, see direct_model).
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
            # D-009: retries belong to the parent. An injected client still
            # carries the SDK default ``max_retries=2``; disable it on the
            # instance as well (non-SDK fakes may have no such knob).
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
        self._client = openai.OpenAI(**kwargs)
        return self._client

    def _parse_response(
        self, response: Any, schema: Mapping[str, Any] | None, attempt: int
    ) -> dict[str, Any]:
        choices = getattr(response, "choices", None)
        if not isinstance(choices, Sequence) or isinstance(choices, (str, bytes)) or not choices:
            raise ProviderError(
                "contract", "模型响应缺少 choices", attempts=attempt, finish_reason=None
            )
        choice = choices[0]
        raw_finish = getattr(choice, "finish_reason", None)
        finish_reason = raw_finish if isinstance(raw_finish, str) and raw_finish else None
        if finish_reason == "length":
            raise ProviderError(
                "contract",
                "模型响应被截断（finish_reason=length，truncated by max_tokens）",
                attempts=attempt,
                finish_reason=finish_reason,
            )
        content = getattr(getattr(choice, "message", None), "content", None)
        if not isinstance(content, str):
            suffix = f"（finish_reason={finish_reason}）" if finish_reason else ""
            raise ProviderError(
                "contract",
                f"模型响应缺少 content 文本{suffix}",
                attempts=attempt,
                finish_reason=finish_reason,
            )
        try:
            return _parse_payload(content, schema)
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
        """``ModelProvider`` port (G-34): one structured reply as an envelope."""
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
            "self_report": "openai model reply",
        }

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        """``ExecutorAdapter`` port (G-34) for a ``direct`` ticket.

        Mirrors :meth:`DirectModelExecutor.run`: in-process execution, no child
        pid. Provider failures become a non-zero ``returncode`` instead of
        raising, and a timeout also sets ``timed_out``.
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
        if schema is None:
            # JSON mode requires the word ``json`` in the messages. Planning
            # tickets carry no schema, so state the contract explicitly instead
            # of relying on the prompt to happen to mention it.
            instruction = "Return only one JSON object. Do not add prose or code fences."
            request_system = f"{request_system}\n\n{instruction}" if request_system else instruction
        messages = [
            {"role": "system", "content": request_system},
            {"role": "user", "content": prompt},
        ]
        chosen_model = model if isinstance(model, str) and model.strip() else self._model
        # Only retryable failures fall through to the next iteration.
        last_error: BaseException | None = None
        self._last_attempts = 0
        self._last_usage = None
        for attempt in range(1, self._max_attempts + 1):
            self._last_attempts = attempt
            try:
                response = client.chat.completions.create(
                    model=chosen_model,
                    max_tokens=self._max_tokens,
                    messages=messages,
                    response_format={"type": "json_object"},
                )
            except json.JSONDecodeError as exc:
                # A 200 whose body is not JSON is a deterministic contract
                # failure, not a transport failure.
                raise ProviderError(
                    "contract",
                    f"模型响应不是合法 JSON：{exc}",
                    attempts=attempt,
                ) from exc
            except openai.APITimeoutError as exc:
                raise ProviderError(
                    "timeout",
                    f"模型请求超时（timeout_s={self._timeout_s!r}）",
                    attempts=attempt,
                ) from exc
            except openai.APIStatusError as exc:
                if not _is_retryable_status(exc.status_code):
                    raise ProviderError(
                        "fatal",
                        f"模型请求返回不可重试的 HTTP {exc.status_code}",
                        attempts=attempt,
                        status_code=exc.status_code,
                    ) from exc
                last_error = exc
            except openai.APIConnectionError as exc:
                last_error = exc
            except openai.APIError as exc:
                raise ProviderError("fatal", f"模型请求失败：{exc}", attempts=attempt) from exc
            else:
                self._last_usage = openai_usage_report(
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


__all__ = ["OpenAICompatibleExecutor"]
