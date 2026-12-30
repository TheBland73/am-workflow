"""Usage ledger writer (#157 / D-127, D-130, D-131).

``record_usage`` appends one validated ``usage-record/1`` line to
``runs/<run-id>/usage.jsonl`` and atomically rewrites ``usage.json`` (a
``usage-summary/1`` aggregate).  The ledger is a *side channel*: the caller
(orchestrator) treats every failure as best-effort and never lets it change a
verdict, an attempt count, the run status or the seal.

Sanitisation is enforced here, at the single ledger boundary: only allow-listed
scalar fields are copied out of the executor's usage report, tool names are
allow-listed/bounded, model ids are allow-listed/truncated, and the completed
record is validated against ``usage-record/1`` (unknown keys are rejected).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
from _thread import RLock as _RLock
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from .contract import (
    MAX_MODEL_LEN,
    MAX_RETENTION_DAYS,
    MAX_TOOL_NAMES,
    MODEL_ID_RE,
    TOOL_NAME_RE,
    USAGE_ERROR_CODES,
    USAGE_EXECUTORS,
    USAGE_RECORD_SCHEMA_VERSION,
    USAGE_REPORTERS,
    validate_usage_record,
)
from .summary import load_usage, summarize_usage

#: Sanitisation limits/helpers enforced at the ledger boundary (D-130).
_REPORT_TOKEN_KEYS = ("input", "output", "cache_read", "cache_write")

#: One re-entrant lock per run directory (process-local).  Serialises the
#: read-seq → append → rebuild-summary sequence so concurrent writers in the
#: same process never mint duplicate sequence numbers or lose a record.
_RUN_LOCKS_GUARD = threading.Lock()
_RUN_LOCKS: dict[str, _RLock] = {}
_LOCK_WAIT_TIMEOUT_S = 10.0


def _run_lock(run_path: Path) -> _RLock:
    key = os.path.normcase(str(run_path.resolve()))
    with _RUN_LOCKS_GUARD:
        lock = _RUN_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _RUN_LOCKS[key] = lock
        return lock


@contextmanager
def _interprocess_lock(run_path: Path) -> Iterator[None]:
    """Cross-process advisory lock, keyed by the resolved run directory.

    The zero-byte lock file lives under the OS temp directory (never inside the
    run directory, which owns only ``usage.jsonl`` / ``usage.json`` usage
    sidecars).  Lock files are intentionally left in place: deleting a lock
    file while another process waits on it breaks mutual exclusion on POSIX.
    The OS releases the lock when the descriptor closes or the process dies.
    """
    key = hashlib.sha256(os.path.normcase(str(run_path.resolve())).encode("utf-8")).hexdigest()[:32]
    lock_dir = Path(tempfile.gettempdir()) / "se-usage-locks"
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = lock_dir / f"{key}.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + _LOCK_WAIT_TIMEOUT_S
        while True:
            try:
                if sys.platform == "win32":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"等待 usage 账本锁超时（{_LOCK_WAIT_TIMEOUT_S:.0f}s）：{lock_path}"
                    ) from exc
                time.sleep(0.005)
        try:
            yield
        finally:
            try:
                if sys.platform == "win32":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                # Closing the descriptor below still releases the OS lock;
                # never mask a ledger write error with an unlock error.
                pass
    finally:
        os.close(fd)


def sanitize_tool_name(name: Any) -> str:
    """Allow-list one tool name; anything unexpected collapses to ``other``."""
    if isinstance(name, str):
        candidate = name.strip()
        if TOOL_NAME_RE.fullmatch(candidate):
            return candidate
    return "other"


def sanitize_model(name: Any) -> str | None:
    """Allow-list a model id (no spaces/control chars); invalid → ``None``."""
    if isinstance(name, str):
        candidate = name.strip()
        if MODEL_ID_RE.fullmatch(candidate) and len(candidate) <= MAX_MODEL_LEN:
            return candidate
    return None


def sanitize_tool_calls(total: Any, errors: Any, by_name: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise and bound a reported tool-call breakdown.

    Names are allow-listed (:func:`sanitize_tool_name`) and at most
    ``MAX_TOOL_NAMES`` buckets are kept; every further bucket is folded into
    ``other``.  ``sum(by_name.values())`` always equals ``total``: when the
    harness reports a total larger than the named breakdown, the difference is
    folded into ``other``; a smaller reported total is raised to the sum.
    """

    def _clean(value: Any) -> int:
        return value if type(value) is int and value >= 0 else 0

    def _clean_name(raw: Any) -> str:
        return sanitize_tool_name(raw)

    cleaned: dict[str, int] = {}
    for raw_name, count in by_name.items():
        amount = _clean(count)
        if amount == 0:
            continue
        name = _clean_name(raw_name)
        cleaned[name] = cleaned.get(name, 0) + amount
    reported_total = _clean(total)
    counted = sum(cleaned.values())
    if reported_total > counted:
        cleaned["other"] = cleaned.get("other", 0) + (reported_total - counted)
    total_value = max(reported_total, counted)
    if len(cleaned) > MAX_TOOL_NAMES:
        ordered = sorted(cleaned.items(), key=lambda item: (-item[1], item[0]))
        kept = dict(ordered[: MAX_TOOL_NAMES - 1])
        overflow = sum(count for _, count in ordered[MAX_TOOL_NAMES - 1 :])
        if overflow:
            kept["other"] = kept.get("other", 0) + overflow
        cleaned = kept
    return {
        "total": total_value,
        "errors": min(_clean(errors), total_value),
        "by_name": dict(sorted(cleaned.items())),
    }


_HARNESS_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
_VALID_ERROR_CODES = frozenset(USAGE_ERROR_CODES)
_VALID_REPORTERS = frozenset(USAGE_REPORTERS) - {"none"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if value != value or value in (float("inf"), float("-inf")):
        return 0
    return max(int(value), 0)


def _usd(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = float(value)
    if amount != amount or amount in (float("inf"), float("-inf")) or amount < 0:
        return None
    return amount


def _harness_label(value: Any) -> str | None:
    if isinstance(value, str) and _HARNESS_RE.fullmatch(value.strip()):
        return value.strip()
    return None


def _text(value: Any, fallback: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()[:200]
    return fallback


def _build_record(
    *,
    run_id: str,
    seq: int,
    ticket: Mapping[str, Any],
    outcome: Mapping[str, Any] | None,
    duration_ms: int,
    error_code: str | None,
    recorded_at: str,
    harness: str | None,
) -> dict[str, Any]:
    outcome_map: Mapping[str, Any] = outcome if isinstance(outcome, Mapping) else {}
    report = outcome_map.get("usage")
    reported = isinstance(report, Mapping)
    reporter = "none"
    status = "unavailable"
    tokens = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0}
    cost: dict[str, Any] = {"usd": None, "source": "none"}
    requests: int | None = None
    tool_calls: dict[str, Any] | None = None
    model: str | None = None
    report_harness: str | None = None

    if reported and isinstance(report, Mapping):
        candidate = report.get("reporter")
        raw_tokens = report.get("tokens")
        if (
            isinstance(candidate, str)
            and candidate in _VALID_REPORTERS
            and isinstance(raw_tokens, Mapping)
            and any(key in raw_tokens for key in _REPORT_TOKEN_KEYS)
        ):
            reporter = candidate
            status = "reported"
            tokens = {
                "input": _nonneg_int(raw_tokens.get("input")),
                "output": _nonneg_int(raw_tokens.get("output")),
                "cache_read": _nonneg_int(raw_tokens.get("cache_read")),
                "cache_write": _nonneg_int(raw_tokens.get("cache_write")),
            }
            tokens["total"] = (
                tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"]
            )
            raw_cost = report.get("cost")
            if isinstance(raw_cost, Mapping):
                usd = _usd(raw_cost.get("usd"))
                cost = {"usd": usd, "source": "reported" if usd is not None else "none"}
            raw_requests = report.get("requests")
            if type(raw_requests) is int and raw_requests >= 0:
                requests = raw_requests
            raw_tools = report.get("tool_calls")
            if isinstance(raw_tools, Mapping):
                by_name = raw_tools.get("by_name")
                tool_calls = sanitize_tool_calls(
                    raw_tools.get("total"),
                    raw_tools.get("errors"),
                    by_name if isinstance(by_name, Mapping) else {},
                )
            model = sanitize_model(report.get("model"))
            report_harness = _harness_label(report.get("harness"))

    executor = ticket.get("executor")
    if executor not in USAGE_EXECUTORS:
        executor = "cli"
    attempt_raw = ticket.get("attempt_no")
    if attempt_raw is None:
        attempt_raw = ticket.get("attempt")
    attempt = attempt_raw if type(attempt_raw) is int and attempt_raw >= 1 else 1
    record: dict[str, Any] = {
        "schema_version": USAGE_RECORD_SCHEMA_VERSION,
        "run_id": _text(run_id, "unknown-run"),
        "seq": seq,
        "recorded_at": _text(recorded_at, _now_iso()),
        "ticket": _text(ticket.get("id"), "unknown-ticket"),
        "task_id": _text(ticket.get("task_id"), "unknown-task"),
        "attempt": attempt,
        "node": _text(ticket.get("node_id"), "unknown-node"),
        "kind": _text(ticket.get("kind"), "unknown"),
        "role": _text(ticket.get("role"), "unknown"),
        "executor": executor,
        "harness": report_harness or _harness_label(harness),
        "status": status,
        "reporter": reporter,
        "model": model,
        "tokens": tokens,
        "cost": cost,
        "requests": requests,
        "tool_calls": tool_calls,
        "duration_ms": _nonneg_int(duration_ms),
        "error_code": error_code if error_code in _VALID_ERROR_CODES else None,
    }
    validate_usage_record(record)
    return record


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Same-directory temp + fsync + replace (D-015 style), bounded Windows retry."""
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    attempt = 0
    while True:
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
            )
        except PermissionError:
            # ``mkstemp`` created nothing to clean up; retry the same bounded
            # schedule as a transient ``os.replace`` PermissionError.
            if attempt >= 5:
                raise
            time.sleep(0.01 * (2**attempt))
            attempt += 1
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            if attempt >= 5:
                raise
            time.sleep(0.01 * (2**attempt))
            attempt += 1
        except BaseException:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise


def record_usage(
    run_dir: str | Path,
    *,
    ticket: Mapping[str, Any],
    outcome: Mapping[str, Any] | None,
    duration_ms: int,
    error_code: str | None = None,
    recorded_at: str | None = None,
    retention_days: int = 30,
    harness: str | None = None,
) -> dict[str, Any]:
    """Append one usage record and refresh ``usage.json``; return the record.

    Raises on I/O or contract errors; the orchestrator catches them
    (best-effort side channel, D-131).  ``retention_days`` must be a positive
    integer.
    """
    run_path = Path(run_dir)
    if not run_path.is_dir():
        raise FileNotFoundError(f"run 目录不存在：{run_path}")
    if type(retention_days) is not int or not 1 <= retention_days <= MAX_RETENTION_DAYS:
        raise ValueError(
            f"retention_days 必须是 1..{MAX_RETENTION_DAYS} 的整数，当前为 {retention_days!r}"
        )
    with _run_lock(run_path):
        with _interprocess_lock(run_path):
            records = load_usage(run_path)
            seq = max((int(record["seq"]) for record in records), default=0) + 1
            stamp = (
                recorded_at if isinstance(recorded_at, str) and recorded_at.strip() else _now_iso()
            )
            record = _build_record(
                run_id=run_path.name,
                seq=seq,
                ticket=ticket,
                outcome=outcome,
                duration_ms=duration_ms,
                error_code=error_code,
                recorded_at=stamp,
                harness=harness,
            )
            ledger_path = run_path / "usage.jsonl"
            # A crash or manual edit can leave a fragment without a trailing
            # newline.  load_usage skips that line; isolate it with a separator
            # before appending so the new JSON line never glues onto the fragment.
            with ledger_path.open("a+b") as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell() > 0:
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) != b"\n":
                        handle.write(b"\n")
                handle.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            records.append(record)
            summary = summarize_usage(
                records,
                run_id=run_path.name,
                generated_at=stamp,
                retention_days=retention_days,
            )
            _write_json_atomic(run_path / "usage.json", summary)
            return record


__all__ = ["record_usage"]
