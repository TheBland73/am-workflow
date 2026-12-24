"""Ticket outcome derivation (D-088: kept out of the dispatch loop)."""

from __future__ import annotations
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from . import failure

_KEYS = {"files_modified", "evidence", "payload", "self_report"}
Probe = Callable[[Mapping[str, Any], Path], int]
Derived = tuple[str, str, list[Mapping[str, Any]], str | None]


def derive(
    ticket: Mapping[str, Any], outcome: Mapping[str, Any], probe: Probe, run_dir: Path
) -> Derived:
    """Return ``(ticket_status, attempt_outcome, evidence, attempt_error)``."""
    if outcome.get("interrupted"):
        # #36: pause kill_running interrupted a running child; never probe.
        return "INTERRUPTED", "FAIL_INTERRUPTED", [], "interrupted by pause kill_running"
    if outcome.get("timed_out"):
        return (
            "FAILED",
            "FAIL_CONTRACT",
            [],
            f"executor timeout after {outcome.get('timeout_s')}s",
        )
    returncode = outcome.get("returncode")
    if returncode != 0:
        return "FAILED", "FAIL_CONTRACT", [], f"executor exit {returncode}"
    envelope = outcome.get("result")
    if not isinstance(envelope, Mapping):
        return "FAILED", "FAIL_CONTRACT", [], "result.json unreadable"
    if missing := _KEYS - set(envelope):
        return "FAILED", "FAIL_CONTRACT", [], f"envelope missing {sorted(missing)}"
    evidence: list[Mapping[str, Any]] = list(envelope.get("evidence") or [])
    try:
        probe_exit = probe(ticket, run_dir)
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        evidence.append({"type": "probe", "ref": ticket["id"], "summary": detail})
        # T04: a non-PASS gate is not task completion. Keep the process exit
        # code in the evidence, but never label the ticket DONE.
        return "FAILED", "FAIL_GATE", evidence, f"probe error: {detail}"
    evidence.append({"type": "probe", "ref": ticket["id"], "summary": f"exit {probe_exit}"})
    if probe_exit != 0:
        return "FAILED", "FAIL_GATE", evidence, f"probe exit {probe_exit}"
    return "DONE", "PASS", evidence, None


def finished_event(
    ticket: Mapping[str, Any], status: str, outcome: Mapping[str, Any], error: str | None
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event": "ticket_finished",
        "task_id": ticket["task_id"],
        "ticket": ticket["id"],
        "node": ticket["node_id"],
        "status": status,
        "attempt": ticket["attempt_no"],
    }
    for extra_key in ("round", "utterance_id"):
        if extra_key in ticket:
            event[extra_key] = ticket[extra_key]
    returncode = outcome.get("returncode")
    if returncode is not None:
        event["exit_code"] = returncode
    # T04: exit_code / probe exit / task status are separate facts. A FAILED
    # gate keeps exit_code == 0 while the error and status make the failure
    # visible to the timeline and report renderers.
    if error is not None and status != "DONE":
        event["error"] = error
    raw_error = outcome.get("error")
    if isinstance(raw_error, Mapping):
        provider_error = {
            key: raw_error.get(key)
            for key in ("kind", "status_code", "message", "attempts", "finish_reason")
        }
        event["provider_error"] = {
            key: failure.redact(value) if isinstance(value, str) else value
            for key, value in provider_error.items()
        }
    return event
