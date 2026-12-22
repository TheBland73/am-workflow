"""Control channel consumer helpers (#33, spec-orchestrator §4.4 / §4.7; spec-ui §5).

Internal only. The orchestrator owns command semantics; this module owns the
file protocol: scan direct ``control/*.json`` in deterministic name order, parse
the JSON body, move handled commands to ``control/done/`` and rejected ones to
``control/rejected/`` with a ``<uuid>.reason.json`` sidecar.

#34 adds ``rerun-ticket``, #35 adds ``adjudicate`` and #46 adds ``evaluation-decision``.
#146 adds ``resolve-human`` for human template nodes (D-113).
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class InvalidCommand(ValueError):
    """The command file cannot be parsed or fails field validation."""


@dataclass(frozen=True)
class Command:
    """One parsed control command (filename kept for idempotency and moves)."""

    name: str
    path: Path
    kind: str
    payload: Mapping[str, Any]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Same-directory temp + flush + fsync + replace, retrying Windows locks."""
    text = json.dumps(payload, ensure_ascii=False) + "\n"
    for attempt in range(6):
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            Path(temp_name).unlink(missing_ok=True)
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise


def _replace_with_retry(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(6):
        try:
            os.replace(source, destination)
            return
        except FileNotFoundError:
            raise
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)


def _unlink_with_retry(path: Path) -> None:
    for attempt in range(6):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)


def _control_dir(run_dir: Path) -> Path:
    return run_dir / "control"


def pending_files(run_dir: Path) -> list[Path]:
    """Return direct ``control/*.json`` files sorted by filename.

    ``done/`` / ``rejected/`` are directories and ``nested/`` files are not
    direct children, so only the flat command channel is ever listed.
    """
    control = _control_dir(run_dir)
    try:
        entries = list(control.iterdir())
    except OSError:
        return []
    return sorted(
        (item for item in entries if item.is_file() and item.name.endswith(".json")),
        key=lambda item: item.name,
    )


def already_done(run_dir: Path, name: str) -> bool:
    """Idempotency key: a same-named file under ``control/done/``."""
    return (_control_dir(run_dir) / "done" / name).is_file()


def parse_command(path: Path) -> Command:
    """Parse one command file; raise :class:`InvalidCommand` on any violation."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise InvalidCommand(f"command file is not valid UTF-8: {error}") from error
    try:
        payload = json.loads(text)
    except ValueError as error:
        raise InvalidCommand(f"invalid JSON: {error}") from error
    if not isinstance(payload, dict):
        raise InvalidCommand("command body must be a JSON object")
    kind = payload.get("type")
    if not isinstance(kind, str) or not kind:
        raise InvalidCommand("command is missing a string 'type'")
    if kind == "pause":
        kill_running = payload.get("kill_running", False)
        if not isinstance(kill_running, bool):
            raise InvalidCommand("pause.kill_running must be a boolean")
        return Command(name=path.name, path=path, kind=kind, payload=dict(payload))
    if kind == "resume":
        # Unknown fields are ignored (spec-ui §5.2).
        return Command(name=path.name, path=path, kind=kind, payload=dict(payload))
    if kind == "rerun-ticket":
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise InvalidCommand("rerun-ticket.task_id must be a non-empty string")
        # Unknown fields (including ``attempt``) are ignored (spec-ui §5.2).
        return Command(name=path.name, path=path, kind=kind, payload=dict(payload))
    if kind == "adjudicate":
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise InvalidCommand("adjudicate.task_id must be a non-empty string")
        decision = payload.get("decision")
        if not isinstance(decision, str) or decision not in {"accept", "reject", "retry"}:
            raise InvalidCommand("adjudicate.decision must be accept, reject or retry")
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise InvalidCommand("adjudicate.reason must be a non-empty string")
        # Unknown fields (``operator`` etc.) are ignored (spec-ui §5.2).
        return Command(name=path.name, path=path, kind=kind, payload=dict(payload))
    if kind == "resolve-human":
        task_id = payload.get("task_id")
        node_id = payload.get("node_id")
        action = payload.get("action")
        reason = payload.get("reason")
        role = payload.get("role")
        if not isinstance(task_id, str) or not task_id.strip():
            raise InvalidCommand("resolve-human.task_id must be a non-empty string")
        if not isinstance(node_id, str) or not node_id.strip():
            raise InvalidCommand("resolve-human.node_id must be a non-empty string")
        if not isinstance(action, str) or action not in {"approve", "reject", "supplement"}:
            raise InvalidCommand("resolve-human.action must be approve, reject or supplement")
        if not isinstance(reason, str) or not reason.strip():
            raise InvalidCommand("resolve-human.reason must be a non-empty string")
        if not isinstance(role, str) or not role.strip():
            raise InvalidCommand("resolve-human.role must be a non-empty string")
        input_value = payload.get("input")
        if action == "supplement" and (not isinstance(input_value, str) or not input_value.strip()):
            raise InvalidCommand("resolve-human.input must be a non-empty string for supplement")
        if input_value is not None and not isinstance(input_value, str):
            raise InvalidCommand("resolve-human.input must be a string")
        actor = payload.get("actor")
        if actor is not None and (not isinstance(actor, str) or not actor.strip()):
            raise InvalidCommand("resolve-human.actor must be a non-empty string")
        # Unknown fields are ignored (spec-ui §5.2).
        return Command(name=path.name, path=path, kind=kind, payload=dict(payload))
    if kind == "evaluation-decision":
        evaluation_id = payload.get("evaluation_id")
        if not isinstance(evaluation_id, str) or not evaluation_id.strip():
            raise InvalidCommand("evaluation-decision.evaluation_id must be a non-empty string")
        decision = payload.get("decision")
        if not isinstance(decision, str) or decision not in {
            "accept",
            "request_revision",
            "terminate",
            "retry_evaluation",
        }:
            raise InvalidCommand(
                "evaluation-decision.decision must be accept, request_revision, "
                "terminate or retry_evaluation"
            )
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise InvalidCommand("evaluation-decision.reason must be a non-empty string")
        required_changes = payload.get("required_changes")
        if not isinstance(required_changes, list) or any(
            not isinstance(item, str) or not item.strip() for item in required_changes
        ):
            raise InvalidCommand(
                "evaluation-decision.required_changes must be a list of non-empty strings"
            )
        # Unknown fields are ignored (spec-ui §5.2).
        return Command(name=path.name, path=path, kind=kind, payload=dict(payload))
    raise InvalidCommand(f"unsupported command type: {kind!r}")


def reject(run_dir: Path, path: Path, message: str, *, code: str = "INVALID_COMMAND") -> None:
    """Move *path* to ``control/rejected/`` and write its reason sidecar."""
    rejected = _control_dir(run_dir) / "rejected"
    rejected.mkdir(parents=True, exist_ok=True)
    stem = path.name[:-5] if path.name.endswith(".json") else path.stem
    reason = {
        "code": code,
        "message": message.strip() or "invalid command",
        "at": _now(),
    }
    _write_json_atomic(rejected / f"{stem}.reason.json", reason)
    _replace_with_retry(path, rejected / path.name)


def complete(run_dir: Path, path: Path) -> None:
    """Move a handled command into ``control/done/`` (atomic replace)."""
    _replace_with_retry(path, _control_dir(run_dir) / "done" / path.name)


def discard(path: Path) -> None:
    """Remove a duplicate pending command whose key is already in ``done/``."""
    _unlink_with_retry(path)
