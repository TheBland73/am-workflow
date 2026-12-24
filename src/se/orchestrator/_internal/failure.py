"""Classify dispatch failures and compute bounded retry timing (internal)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any

_CONFIG_KINDS = frozenset(
    "config config_error dispatch_config_error unrecognized_model unknown_model "
    "model_not_found model_not_configured missing_model missing_model_config".split()
)
_TRANSIENT_KINDS = frozenset(
    "retryable timeout transient network rate_limit service_unavailable "
    "temporarily_unavailable overloaded".split()
)
_CONFIG_RE = re.compile(
    r"(?i)\b(?:unrecognized[_ -]?model|unknown[_ -]model|model[_ -]not[_ -]found|"
    r"missing[_ -]model(?:[_ -]config(?:uration)?)?|model[_ -]not[_ -]configured|"
    r"no[_ -]model[_ -]configured|invalid[_ -]model(?:[_ -]name)?)\b"
)
_TRANSIENT_RE = re.compile(
    r"(?i)\b(?:timed?[_ -]?out|timeout|connection (?:refused|reset|aborted)|"
    r"temporarily unavailable|service unavailable|rate limit(?:ed)?|too many requests|"
    r"bad gateway|gateway timeout|econnreset|econnrefused|enotfound|eai_again|"
    r"http (?:429|502|503|504))\b"
)
_SECRET_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[^\s,;]+"),
    re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|token|secret|password)\s*[=:]\s*)[^\s,;&]+"),
    re.compile(r"(?i)([?&](?:api[_-]?key|access[_-]?token|token|key|secret)=)[^&\s]+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
)


@dataclass(frozen=True)
class FailureDecision:
    classification: str
    code: str
    reason: str
    retryable: bool
    consumes_attempt: bool
    diagnostic: str | None = None

    def fields(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "failure_class": self.classification,
            "failure_code": self.code,
            "failure_reason": self.reason,
            "retryable": self.retryable,
            "consumes_attempt": self.consumes_attempt,
        }
        if self.diagnostic is not None:
            payload["diagnostic"] = self.diagnostic
        return payload


def redact(value: Any, limit: int = 600) -> str | None:
    """Return a bounded, secret-redacted diagnostic suitable for logs."""
    if value is None:
        return None
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return None
    for pattern in _SECRET_PATTERNS:
        replacement = (lambda m: m.group(1) + "[REDACTED]") if pattern.groups else "[REDACTED]"
        text = pattern.sub(replacement, text)
    return text[: limit - 1].rstrip() + "…" if len(text) > limit else text


def diagnostic_excerpt(outcome: Mapping[str, Any], error: str | None = None) -> str | None:
    """Preserve a bounded stderr / structured-error excerpt without secrets."""
    parts: list[str] = []
    stderr = redact(outcome.get("stderr"))
    if stderr:
        parts.append(stderr)
    raw = outcome.get("error")
    message = (raw.get("message") or raw.get("error")) if isinstance(raw, Mapping) else raw
    text = redact(message)
    if text and text not in "\n".join(parts):
        parts.append(text)
    return redact(" | ".join(parts)) if parts else None


def decision_from_fields(data: Mapping[str, Any]) -> FailureDecision:
    cls = str(data.get("failure_class") or "contract")
    return FailureDecision(
        cls,
        str(data.get("failure_code") or cls),
        str(data.get("failure_reason") or data.get("reason") or cls),
        bool(data.get("retryable", cls in {"transient", "contract", "gate"})),
        bool(data.get("consumes_attempt", cls != "config")),
        data.get("diagnostic") if isinstance(data.get("diagnostic"), str) else None,
    )


def retry_delay(round_no: int, initial_s: float, max_s: float) -> float:
    initial, ceiling = float(initial_s), float(max_s)
    if initial <= 0 or ceiling <= 0:
        return 0.0
    return float(min(ceiling, initial * (2 ** max(0, min(int(round_no) - 1, 30)))))


def verdict_fields(decision, outcome_name, terminal, round_no, clock, config) -> dict[str, Any]:
    """Build the common retry/attribution fields for one verdict."""
    cls = decision.classification
    retry = outcome_name != "PASS" and decision.retryable and not terminal
    delay = (
        retry_delay(round_no, config.retry_backoff_s, config.retry_backoff_max_s)
        if retry and cls == "transient"
        else 0.0
    )
    next_at = None
    if retry:
        due = datetime.fromtimestamp(float(clock()) + delay, timezone.utc)
        next_at = due.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if outcome_name == "PASS" and cls == "normal":
        attribution = "success"
    elif cls in {"config", "merge_conflict"}:
        attribution = f"needs_human:{cls}"
    elif cls == "interrupted":
        attribution = "interrupted"
    elif retry:
        attribution = "retry_scheduled"
    elif terminal and decision.retryable:
        attribution = "exhausted"
    else:
        attribution = f"needs_human:{cls}"
    return {
        **decision.fields(),
        "will_retry": retry,
        "retry_delay_s": delay if retry else None,
        "next_retry_at": next_at,
        "final_attribution": attribution,
    }


def classify_dispatch(
    *,
    outcome: Mapping[str, Any],
    outcome_name: str,
    ticket_status: str,
    error: str | None,
    contract_error: str | None = None,
    executor_error: str | None = None,
    drift_error: str | None = None,
    interrupted: bool = False,
) -> FailureDecision:
    """Classify from structured outcome fields; stderr is only an unreadable-envelope fallback."""
    diag = diagnostic_excerpt(outcome, error)

    def d(
        cls: str, code: str, reason: str | None, retry: bool = True, spend: bool = True
    ) -> FailureDecision:
        return FailureDecision(cls, code, reason or code, retry, spend, diag)

    if outcome_name == "PASS" and ticket_status == "DONE" and error is None:
        return d("normal", "complete_result", "complete_result", False)
    if interrupted or outcome_name == "FAIL_INTERRUPTED":
        return d("interrupted", "interrupted", redact(error) or "interrupted by control", False)
    raw_error = outcome.get("error")
    provider_error = raw_error if isinstance(raw_error, Mapping) else {}
    kind = str(provider_error.get("kind") or "").strip().lower()
    code = str(provider_error.get("code") or "").strip().lower()
    message = str(provider_error.get("message") or provider_error.get("error") or "")
    detail = redact(error) or redact(message)
    if (
        bool(outcome.get("timed_out")) or outcome_name == "FAIL_TIMEOUT" or kind == "timeout"
    ) and kind not in _CONFIG_KINDS:
        return d("transient", "timeout", redact(error) or "dispatch timed out")
    explicit = (
        kind in _CONFIG_KINDS
        or code in _CONFIG_KINDS
        or str(outcome.get("failure_class") or "").lower() == "config"
        or str(outcome.get("error_kind") or "").lower() in _CONFIG_KINDS
    )
    if explicit:
        return d("config", "model_config", detail or "model configuration error", False, False)
    if outcome_name == "MERGE_CONFLICT":
        return d("merge_conflict", "merge_conflict", redact(error) or "merge conflict", False)
    if executor_error is not None:
        return d("contract", "executor_error", redact(executor_error) or "executor raised")
    failure_class = str(outcome.get("failure_class") or "").lower()
    if kind in _TRANSIENT_KINDS or code in _TRANSIENT_KINDS or failure_class == "transient":
        return d("transient", "provider_retryable", detail or "transient provider failure")
    if provider_error and (kind or code):
        failure_code = "provider_" + (kind or code)
        # Keep legacy task-level budget for provider contract/fatal; only
        # transient classes sleep, and only config stops before an attempt.
        return d("contract", failure_code, detail or failure_code)
    stderr_text = str(outcome.get("stderr") or "")
    unreadable = contract_error is not None or not isinstance(outcome.get("result"), Mapping)
    if (provider_error and _CONFIG_RE.search(message)) or (
        unreadable and _CONFIG_RE.search(stderr_text)
    ):
        return d("config", "model_config", detail or "model configuration error", False, False)
    if provider_error:
        failure_code = "provider_" + (kind or code or "error")
        return d("contract", failure_code, detail or failure_code)
    if contract_error is not None:
        return d("contract", "contract_error", redact(contract_error) or "contract error")
    if outcome_name == "FAIL_CONTRACT" and _TRANSIENT_RE.search(stderr_text):
        if outcome.get("returncode") not in (0, None) or error:
            err = redact(stderr_text)
            return d("transient", "transient_diagnostic", detail or err or "transient failure")
    if outcome_name in {"FAIL_GATE", "FAIL_REVIEW"}:
        return d("gate", "gate_failed", redact(error) or "validation gate failed")
    if drift_error is not None or outcome_name == "FAIL_DRIFT":
        return d("contract", "drift", redact(drift_error or error) or "out-of-whitelist diff")
    if outcome_name in {"FAIL_CONTRACT", "FAILED"}:
        return d("contract", "invalid_result", redact(error) or "dispatch failed")
    return d("contract", "unknown", redact(error) or f"unclassified outcome {outcome_name}")
