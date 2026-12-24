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
_BEARER_RE = re.compile(r"(?i)(\bbearer\s+)[^\s,;'\"\\]+")
_AUTH_SCHEME_RE = re.compile(
    r"(?i)(\bauthorization\s*[:=]\s*"
    r"(?:basic|digest|negotiate|ntlm|hoba|oauth|aws4-hmac-sha256)\s+)"
    r"[^\s,;'\"\\]+"
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(\b(?:proxy-)?authorization\s*[:=]\s*)[^\r\n]+(?:\n[ \t]+[^\r\n]+)*"
)
_COOKIE_HEADER_RE = re.compile(r"(?i)(\bcookie\s*:\s*)[^\r\n]+(?:\n[ \t]+[^\r\n]+)*")
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:api[_-]?key|access[_-]?token|token|key|secret)=)[^&\s]+"
)
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_UNICODE_ESCAPE_RE = re.compile(r"\\+u([0-9a-fA-F]{4})")
_ESCAPED_KEY_ASSIGNMENT_RE = re.compile(
    r"""(?P<prefix>\\*(?:["'`]\\*)?)(?P<key>(?=[A-Za-z0-9_./\\-]{0,255}\\)"""
    r"""[A-Za-z_][A-Za-z0-9_./\\-]{0,255})(?P<suffix>\\*["'`]?)(?P<delimiter>\s*[:=])"""
)
_KEY_ASSIGNMENT_RE = re.compile(
    r"""(?:\\*(?:["'`]\\*)?)(?P<key>[A-Za-z_][A-Za-z0-9_./-]{0,95})\\*["'`]?\s*[:=]"""
)
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_KEY_WORD_SPLIT_RE = re.compile(r"[^A-Za-z0-9]+")
_SENSITIVE_KEY_FRAGMENTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "credential",
    "cookie",
    "authorization",
    "signature",
    "passphrase",
    "passcode",
    "apikey",
    "privatekey",
    "accesskey",
    "authkey",
    "sessionid",
)
_SENSITIVE_KEY_WORDS = frozenset(
    {
        "key",
        "keys",
        "pwd",
        "auth",
        "authentication",
        "bearer",
        "session",
        "sessions",
        "sid",
        "jwt",
        "dsn",
    }
)
_CONTAINER_ENDS = {"{": "}", "[": "]", "(": ")"}
_BARE_VALUE_STOPS = frozenset(" \t\r\n,;}&|)]")
_YAML_BLOCK_HEADER_RE = re.compile(r"[|>](?:[+-][1-9]?|[1-9][+-]?)?[ \t]*(?:#.*)?$")
_YAML_ANCHOR_RE = re.compile(r"&([A-Za-z_][A-Za-z0-9_.-]*)")
_YAML_ALIAS_RE = re.compile(r"\*([A-Za-z_][A-Za-z0-9_.-]*)")


def _decode_unicode_escape(match: re.Match[str]) -> str:
    """Decode JSON/Python unicode-escaped keys before pattern matching."""
    codepoint = int(match.group(1), 16)
    if 0xD800 <= codepoint <= 0xDFFF:
        return match.group(0)
    return chr(codepoint)


def _normalize_escaped_text(text: str) -> str:
    """Undo repeated unicode escapes and inter-letter backslashes in sensitive keys."""
    for _ in range(16):
        decoded = _UNICODE_ESCAPE_RE.sub(_decode_unicode_escape, text)
        if decoded == text:
            break
        text = decoded

    def collapse(match: re.Match[str]) -> str:
        key = match.group("key").replace("\\", "")
        if not _is_sensitive_key(key):
            return match.group(0)
        prefix = match.group("prefix")
        quote_at = next((i for i, char in enumerate(prefix) if char in "'\"`"), -1)
        if quote_at >= 0:
            prefix = prefix[: quote_at + 1] + prefix[quote_at + 1 :].replace("\\", "")
        return prefix + key + match.group("suffix") + match.group("delimiter")

    if "\\" not in text:
        return text
    return _ESCAPED_KEY_ASSIGNMENT_RE.sub(collapse, text)


def _is_sensitive_key(key: str) -> bool:
    """Match provider key aliases, including separators and camelCase."""
    words = _KEY_WORD_SPLIT_RE.split(_CAMEL_BOUNDARY_RE.sub("_", key))
    for raw_word in words:
        word = raw_word.lower()
        if not word:
            continue
        base = word.rstrip("0123456789")
        if base in _SENSITIVE_KEY_WORDS or base.endswith("key"):
            return True
        if any(fragment in word for fragment in _SENSITIVE_KEY_FRAGMENTS):
            return True
    return False


def _raw_quoted_end(text: str, start: int) -> int:
    """Return the end of a plain quoted value, honoring backslash escapes."""
    quote = text[start]
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == quote:
            return index + 1
        index += 1
    return len(text)


def _escaped_quoted_end(text: str, start: int) -> int:
    """Return the end of a quote whose delimiter is backslash-escaped."""
    index = start
    while index < len(text) and text[index] == "\\":
        index += 1
    backslashes = index - start
    quote = text[index]
    index += 1
    while index < len(text):
        if text[index] == quote:
            prior = index - 1
            while prior >= start and text[prior] == "\\":
                prior -= 1
            if index - 1 - prior == backslashes:
                return index + 1
        index += 1
    return len(text)


def _quoted_end(text: str, start: int) -> int:
    """Return the end of a plain or Python-style triple-quoted string."""
    quote = text[start]
    marker = quote * 3
    if not text.startswith(marker, start):
        return _raw_quoted_end(text, start)
    index = start + len(marker)
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text.startswith(marker, index):
            return index + len(marker)
        index += 1
    return len(text)


def _container_end(text: str, start: int) -> int:
    """Return the end of a balanced JSON-like object or array value."""
    stack = [_CONTAINER_ENDS[text[start]]]
    index = start + 1
    while index < len(text):
        char = text[index]
        if char in {"'", '"'}:
            index = _quoted_end(text, index)
            continue
        if char == "\\":
            escaped = index
            while escaped < len(text) and text[escaped] == "\\":
                escaped += 1
            if escaped < len(text) and text[escaped] in {"'", '"'}:
                index = _escaped_quoted_end(text, index)
                continue
            index += 1
            continue
        if char in _CONTAINER_ENDS:
            stack.append(_CONTAINER_ENDS[char])
            index += 1
            continue
        if char == stack[-1]:
            stack.pop()
            index += 1
            if not stack:
                return index
            continue
        index += 1
    return len(text)


def _value_end(text: str, start: int) -> int:
    """Return the end of the sensitive value beginning at ``start``."""
    if start >= len(text):
        return start
    char = text[start]
    prefixed = start
    while prefixed < len(text) and prefixed - start < 2 and text[prefixed] in "rRbBuUfF":
        prefixed += 1
    if prefixed < len(text) and text[prefixed] in "'\"":
        return _quoted_end(text, prefixed)
    if char in {"'", '"'}:
        return _quoted_end(text, start)
    if char == "\\":
        escaped = start
        while escaped < len(text) and text[escaped] == "\\":
            escaped += 1
        if escaped < len(text) and text[escaped] in {"'", '"'}:
            return _escaped_quoted_end(text, start)
    if char in _CONTAINER_ENDS:
        return _container_end(text, start)
    if char in _BARE_VALUE_STOPS:
        return start
    index = start
    while index < len(text) and text[index] not in _BARE_VALUE_STOPS:
        index += 1
    return index


def _line_indent(text: str, position: int) -> int:
    """Measure indentation of the line containing ``position``."""
    start = text.rfind("\n", 0, position) + 1
    index = start
    while index < len(text) and text[index] in " \t":
        index += 1
    return index - start


def _skip_value_space(text: str, start: int) -> int:
    """Skip physical or escaped newline indentation before a sensitive value."""
    index = start
    while index < len(text):
        char = text[index]
        if char in " \t\r\n":
            index += 1
            continue
        if char == "\\":
            escaped = index
            while escaped < len(text) and text[escaped] == "\\":
                escaped += 1
            if escaped < len(text) and text[escaped] in "nrt":
                index = escaped + 1
                continue
        break
    return index


def _yaml_block_end(text: str, start: int, key_indent: int) -> int:
    """Return the end of an indented YAML literal/folded block scalar."""
    line_end = text.find("\n", start)
    if line_end < 0:
        return len(text)
    end = line_end
    cursor = line_end + 1
    while cursor < len(text):
        next_end = text.find("\n", cursor)
        if next_end < 0:
            next_end = len(text)
        line = text[cursor:next_end]
        if not line.strip():
            cursor = next_end + 1
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent <= key_indent:
            break
        end = next_end
        cursor = next_end + 1
    return end


def _yaml_indentless_sequence_end(text: str, start: int, key_indent: int) -> int:
    """Return the end of a YAML sequence aligned with its parent mapping key."""
    line_end = text.find("\n", start)
    if line_end < 0:
        return len(text)
    end = line_end
    cursor = line_end + 1
    while cursor < len(text):
        next_end = text.find("\n", cursor)
        if next_end < 0:
            next_end = len(text)
        line = text[cursor:next_end]
        stripped = line.lstrip(" \t")
        if not stripped:
            cursor = next_end + 1
            continue
        indent = len(line) - len(stripped)
        if indent > key_indent or (
            indent == key_indent
            and (
                stripped == "-"
                or stripped.startswith("- ")
                or stripped.startswith("-\t")
                or stripped.startswith("#")
            )
        ):
            if not stripped.startswith("#"):
                end = next_end
            cursor = next_end + 1
            continue
        break
    return end


def _plain_block_end(text: str, value_end: int, key_indent: int) -> int:
    """Extend a bare value through more-indented YAML continuation lines."""
    line_end = text.find("\n", value_end)
    if line_end < 0:
        return value_end
    end = value_end
    continued = False
    cursor = line_end + 1
    while cursor < len(text):
        next_end = text.find("\n", cursor)
        if next_end < 0:
            next_end = len(text)
        line = text[cursor:next_end]
        if not line.strip():
            cursor = next_end + 1
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent <= key_indent:
            break
        end = next_end
        continued = True
        cursor = next_end + 1
    return end if continued else value_end


def _indented_yaml_value(text: str, line_end: int, key_indent: int) -> tuple[int, int] | None:
    """Return a more-indented YAML mapping, sequence, or scalar value."""
    cursor = line_end + 1
    while cursor < len(text):
        next_end = text.find("\n", cursor)
        if next_end < 0:
            next_end = len(text)
        line = text[cursor:next_end]
        stripped = line.lstrip(" \t")
        if stripped and not stripped.startswith("#"):
            indent = len(line) - len(stripped)
            if indent <= key_indent:
                if indent == key_indent and (
                    stripped == "-" or stripped.startswith("- ") or stripped.startswith("-\t")
                ):
                    start = cursor + indent
                    return start, _yaml_indentless_sequence_end(text, start, key_indent)
                return None
            start = cursor + indent
            return start, _yaml_block_end(text, start, key_indent)
        cursor = next_end + 1
    return None


def _yaml_tagged_value_end(text: str, start: int, line_end: int, key_indent: int) -> int:
    """Return the end of a YAML value carrying a tag, anchor, or alias."""
    if text[start] == "*":
        return len(text) if line_end < 0 else line_end
    probe = start
    while probe < len(text) and text[probe] in "!&":
        while probe < len(text) and text[probe] not in " \t\r\n":
            probe += 1
        while probe < len(text) and text[probe] in " \t":
            probe += 1
    if probe < len(text) and text[probe] in "'\"{[":
        return _value_end(text, probe)
    remainder_end = len(text) if line_end < 0 else line_end
    if line_end < 0:
        return len(text)
    if _YAML_BLOCK_HEADER_RE.fullmatch(text[probe:remainder_end]):
        return _yaml_block_end(text, probe, key_indent)
    return _yaml_block_end(text, start, key_indent)


def _sensitive_yaml_alias_names(text: str) -> set[str]:
    """Find YAML aliases anywhere inside a sensitive key's value."""
    names: set[str] = set()
    for match in _KEY_ASSIGNMENT_RE.finditer(text):
        if match.group(0)[-1] != ":" or not _is_sensitive_key(match.group("key")):
            continue
        key_indent = _line_indent(text, match.start())
        line_end = text.find("\n", match.end())
        inline_end = len(text) if line_end < 0 else line_end
        inline = text[match.end() : inline_end].strip()
        span: tuple[int, int] | None = None
        if line_end >= 0 and (not inline or inline.startswith("#")):
            span = _indented_yaml_value(text, line_end, key_indent)
        else:
            probe = _skip_value_space(text, match.end())
            value_end = _value_end(text, probe)
            span = (probe, max(value_end, inline_end))
        if span is not None:
            for alias in _YAML_ALIAS_RE.finditer(text[span[0] : span[1]]):
                names.add(alias.group(1))
    return names


def _redact_yaml_anchor_definitions(text: str) -> str:
    """Redact YAML anchor values referenced by sensitive-key aliases."""
    names = _sensitive_yaml_alias_names(text)
    if not names:
        return text
    pieces: list[str] = []
    position = 0
    for match in _YAML_ANCHOR_RE.finditer(text):
        if match.group(1) not in names or match.start() < position:
            continue
        key_indent = _line_indent(text, match.start())
        value_start = _skip_value_space(text, match.end())
        if value_start >= len(text):
            continue
        line_end = text.find("\n", value_start)
        header = text[value_start : len(text) if line_end < 0 else line_end]
        if header.lstrip().startswith(("'", '"', "{", "[", "(")):
            value_end = _value_end(text, value_start)
        elif line_end >= 0 and _YAML_BLOCK_HEADER_RE.fullmatch(header):
            value_end = _yaml_block_end(text, value_start, key_indent)
        else:
            value_end = _value_end(text, value_start)
            if value_end > value_start:
                value_end = _plain_block_end(text, value_end, key_indent)
        if value_end <= value_start:
            continue
        pieces.append(text[position:value_start])
        pieces.append("[REDACTED]")
        position = value_end
    if not pieces:
        return text
    pieces.append(text[position:])
    return "".join(pieces)


def _redact_sensitive_values(text: str) -> str:
    """Redact plain, quoted, escaped, mapping-repr and nested structured values."""
    text = _redact_yaml_anchor_definitions(text)
    pieces: list[str] = []
    position = 0
    search_position = 0
    while match := _KEY_ASSIGNMENT_RE.search(text, search_position):
        if not _is_sensitive_key(match.group("key")):
            search_position = match.end()
            continue
        delimiter = match.group(0)[-1]
        key_indent = _line_indent(text, match.start())
        line_end = text.find("\n", match.end())
        inline_end = len(text) if line_end < 0 else line_end
        inline = text[match.end() : inline_end].strip()
        if delimiter == ":" and line_end >= 0 and (not inline or inline.startswith("#")):
            indented = _indented_yaml_value(text, line_end, key_indent)
            if indented is not None:
                value_start, value_end = indented
                if value_end <= value_start:
                    search_position = match.end()
                    continue
                pieces.append(text[position:value_start])
                pieces.append("[REDACTED]")
                position = value_end
                search_position = value_end
                continue
        value_start = _skip_value_space(text, match.end())
        if value_start >= len(text):
            search_position = match.end()
            continue
        line_end = text.find("\n", value_start)
        header = text[value_start : len(text) if line_end < 0 else line_end]
        if delimiter == ":" and header.lstrip().startswith(("!", "&", "*")):
            value_end = _yaml_tagged_value_end(text, value_start, line_end, key_indent)
        elif delimiter == ":" and _YAML_BLOCK_HEADER_RE.fullmatch(header):
            value_end = _yaml_block_end(text, value_start, key_indent)
        else:
            value_end = _value_end(text, value_start)
            char = text[value_start]
            escaped_quote = False
            if char == "\\":
                escaped = value_start
                while escaped < len(text) and text[escaped] == "\\":
                    escaped += 1
                escaped_quote = escaped < len(text) and text[escaped] in "'\""
            explicit = char in "'\"" or char in _CONTAINER_ENDS or escaped_quote
            if value_end > value_start and not explicit:
                value_end = _plain_block_end(text, value_end, key_indent)
        if value_end <= value_start:
            search_position = match.end()
            continue
        pieces.append(text[position:value_start])
        pieces.append("[REDACTED]")
        position = value_end
        search_position = value_end
    pieces.append(text[position:])
    return "".join(pieces)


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
    text = _normalize_escaped_text(str(value))
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return None
    text = _AUTH_HEADER_RE.sub(lambda match: match.group(1) + "[REDACTED]", text)
    text = _BEARER_RE.sub(lambda match: match.group(1) + "[REDACTED]", text)
    text = _AUTH_SCHEME_RE.sub(lambda match: match.group(1) + "[REDACTED]", text)
    text = _COOKIE_HEADER_RE.sub(lambda match: match.group(1) + "[REDACTED]", text)
    text = _QUERY_SECRET_RE.sub(lambda match: match.group(1) + "[REDACTED]", text)
    text = _SK_RE.sub("[REDACTED]", text)
    text = _redact_sensitive_values(text)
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
