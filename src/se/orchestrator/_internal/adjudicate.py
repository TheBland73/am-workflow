"""Pure adjudication helpers for coding-ticket HITL (#35a, spec-orchestrator §4.7).

Internal only. These helpers decide whether an ``adjudicate`` command may
apply and derive the task-state transitions; the orchestrator owns the VCS
operations, event/changelog writes and persistence.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

#: Closed decision vocabulary for ``type=adjudicate`` (spec-ui §5.2).
DECISIONS = frozenset({"accept", "reject", "retry"})
_DRIFT_OUTCOMES = frozenset({"FAIL_DRIFT", "FAILED_DRIFT"})
_MUTABLE_STATUSES = frozenset({"READY", "TODO", "BLOCKED"})
_BLOCKING_STATUSES = frozenset({"NEEDS_HUMAN", "FAILED", "BLOCKED", "WAITING_HUMAN"})


def find_task(state: Mapping[str, Any], task_id: str) -> dict[str, Any] | None:
    """Return the task item whose ``id`` matches *task_id*, if present."""
    for task in state.get("tasks") or []:
        if isinstance(task, dict) and task.get("id") == task_id:
            return task
    return None


def task_tickets(state: Mapping[str, Any], task_id: str) -> list[dict[str, Any]]:
    """Return every ticket belonging to *task_id* in state insertion order."""
    return [
        ticket
        for ticket in state.get("tickets") or []
        if isinstance(ticket, dict) and ticket.get("task_id") == task_id
    ]


def last_outcome(task: Mapping[str, Any]) -> str | None:
    """Return the outcome of the task's latest attempt, if any."""
    attempts = task.get("attempts")
    if isinstance(attempts, list) and attempts:
        last = attempts[-1]
        if isinstance(last, Mapping):
            outcome = last.get("outcome")
            return str(outcome) if outcome is not None else None
    return None


def semantic_rejection(
    state: Mapping[str, Any], task_id: str, decision: str
) -> tuple[str, str] | None:
    """Return ``(code, message)`` when an ``adjudicate`` command cannot apply.

    Validation order (spec-orchestrator §4.7 / spec-ui §5.4): unknown task,
    still running, not awaiting adjudication, then drift refusing ``accept``.
    """
    task = find_task(state, task_id)
    if task is None:
        return ("INVALID_COMMAND", f"adjudicate: unknown task_id {task_id!r}")
    tickets = task_tickets(state, task_id)
    if task.get("status") == "RUNNING" or any(
        ticket.get("status") == "RUNNING" for ticket in tickets
    ):
        return ("TASK_RUNNING", f"{task_id} still has a RUNNING ticket")
    if task.get("status") != "NEEDS_HUMAN":
        return (
            "NOT_NEEDS_HUMAN",
            f"{task_id} is not NEEDS_HUMAN (status={task.get('status')!r})",
        )
    if decision == "accept" and last_outcome(task) in _DRIFT_OUTCOMES:
        return (
            "FAILED_DRIFT_ACCEPT",
            f"{task_id} failed with FAILED_DRIFT; only retry or reject is allowed",
        )
    return None


def owning_ticket(state: Mapping[str, Any], task_id: str) -> dict[str, Any] | None:
    """Return the latest CLI execution ticket for *task_id* (the quarantine owner)."""
    tickets = task_tickets(state, task_id)
    for ticket in reversed(tickets):
        if ticket.get("executor") == "cli":
            return ticket
    return tickets[-1] if tickets else None


def quarantine_dir(run_dir: Path, task: Mapping[str, Any]) -> Path | None:
    """Return the absolute quarantine directory recorded on *task*, if any."""
    relative = task.get("quarantine")
    if isinstance(relative, str) and relative:
        candidate = Path(relative)
        return candidate if candidate.is_absolute() else run_dir / candidate
    task_id = task.get("id")
    if isinstance(task_id, str) and task_id:
        fallback = run_dir / "quarantine" / task_id
        if fallback.is_dir():
            return fallback
    return None


def clear_quarantine(state: dict[str, Any], task_id: str) -> None:
    """Forget a discarded quarantine in state (the task field and global list)."""
    task = find_task(state, task_id)
    if task is not None:
        task.pop("quarantine", None)
    entries = state.get("quarantine")
    if isinstance(entries, list):
        state["quarantine"] = [
            item
            for item in entries
            if not (isinstance(item, Mapping) and item.get("task_id") == task_id)
        ]


def settle_tickets(state: Mapping[str, Any], task_id: str, status: str) -> None:
    """Transition stale ``NEEDS_HUMAN`` tickets of *task_id* to *status*."""
    for ticket in state.get("tickets") or []:
        if isinstance(ticket, dict) and ticket.get("task_id") == task_id:
            if ticket.get("status") == "NEEDS_HUMAN":
                ticket["status"] = status


def retry_prior_evidence(task: Mapping[str, Any]) -> list[Any]:
    """Return the ``prior_evidence`` payload for the next attempt after a retry.

    Attempts history is kept verbatim (spec-orchestrator §4.7); human retry
    reasons are appended as advisory notes so the rework ticket sees them.
    """
    prior: list[Any] = list(task.get("attempts") or [])
    notes = task.get("retry_reasons")
    if isinstance(notes, list):
        for note in notes:
            if isinstance(note, Mapping):
                prior.append({"source": "human_adjudication", "decision": "retry", **note})
    return prior


def recompute_downstream(state: dict[str, Any]) -> None:
    """Re-derive task statuses (planning and coding) from deps after an adjudication.

    Only ``READY`` / ``TODO`` / ``BLOCKED`` tasks move; ``DONE``, ``RUNNING``,
    ``NEEDS_HUMAN`` and ``FAILED`` keep their adjudication-derived meaning.
    """
    tasks = [task for task in state.get("tasks") or [] if isinstance(task, dict)]
    changed = True
    while changed:
        changed = False
        done = {task.get("id") for task in tasks if task.get("status") == "DONE"}
        blocking = {task.get("id") for task in tasks if task.get("status") in _BLOCKING_STATUSES}
        for task in tasks:
            if task.get("status") not in _MUTABLE_STATUSES:
                continue
            deps = task.get("deps") or []
            if any(dep in blocking for dep in deps):
                target = "BLOCKED"
            elif all(dep in done for dep in deps):
                target = "READY"
            else:
                target = "TODO"
            if task.get("status") != target:
                task["status"] = target
                changed = True
