"""Human template node schema and placement helpers (v2 #146; G-102, D-111).

Internal only. A human node is frozen into ``graph.json.workflow.nodes[]`` with
the closed schema below; ``GraphBuilder`` validates it before writing and the
orchestrator drives it at runtime (G-103 ~ G-106).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from . import adjudicate

#: Closed human node vocabularies (spec-human-nodes §2).
APPROVAL_TYPES = frozenset({"approval", "information", "decision"})
ACTIONS = frozenset({"approve", "reject", "supplement"})
_TIMEOUT_ACTIONS = frozenset({"default", "escalate"})
_MATERIALS = frozenset({"diff", "design_section", "review"})
_CODING_PLAYBOOKS = frozenset({"coding.v1", "test-code.v1"})
_DOC_PLAYBOOKS = frozenset(
    {
        "doc-proposal.v1",
        "doc-requirement.v1",
        "doc-spec.v1",
        "doc-design.v1",
        "doc-test.v1",
        "task-plan.v1",
    }
)
SUPPORTED_PLAYBOOKS = _CODING_PLAYBOOKS | _DOC_PLAYBOOKS
_NODE_FIELDS = (
    "id",
    "type",
    "label",
    "approval_type",
    "materials",
    "actions",
    "allowed_roles",
    "timeout",
)
_TIMEOUT_FIELDS = ("seconds", "on_timeout", "default_action", "escalate_roles")
_SAFE_ID = re.compile(r"[A-Za-z0-9._-]+")


def _strings(value: object, name: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"human node {name} must be a list of strings")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"human node {name} entries must be non-empty strings")
        text = item.strip()
        if text not in items:
            items.append(text)
    if not items and not allow_empty:
        raise ValueError(f"human node {name} must not be empty")
    return items


def _material_list(value: object) -> list[str]:
    items = _strings(value, "materials")
    for item in items:
        if item in _MATERIALS:
            continue
        if not item.startswith("artifact:"):
            raise ValueError(f"unknown human node material: {item!r}")
        name = item.removeprefix("artifact:")
        if (
            not name
            or name in {".", ".."}
            or "/" in name
            or "\\" in name
            or not name.endswith(".md")
            or name.startswith(".")
        ):
            raise ValueError(f"invalid artifact material selector: {item!r}")
    return items


def _timeout(raw: object) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("human node timeout must be an object")
    unknown = sorted(set(raw) - set(_TIMEOUT_FIELDS))
    if unknown:
        raise ValueError(f"human node timeout has unknown keys: {unknown!r}")
    seconds = raw.get("seconds")
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not math.isfinite(float(seconds))
        or seconds <= 0
    ):
        raise ValueError("human node timeout.seconds must be a positive number")
    on_timeout = raw.get("on_timeout")
    if on_timeout not in _TIMEOUT_ACTIONS:
        raise ValueError("human node timeout.on_timeout must be default or escalate")
    default_action = raw.get("default_action")
    if default_action not in {"approve", "reject"}:
        raise ValueError("human node timeout.default_action must be approve or reject")
    escalate_roles = _strings(
        raw.get("escalate_roles", []), "timeout.escalate_roles", allow_empty=True
    )
    if on_timeout == "escalate" and not escalate_roles:
        raise ValueError("human node timeout.escalate_roles is required when on_timeout=escalate")
    return {
        "seconds": seconds,
        "on_timeout": on_timeout,
        "default_action": default_action,
        "escalate_roles": escalate_roles,
    }


def validate_human_node(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize one human node schema (raises ``ValueError``)."""
    if not isinstance(raw, Mapping):
        raise ValueError("human node must be an object")
    unknown = sorted(set(raw) - set(_NODE_FIELDS))
    if unknown:
        raise ValueError(f"human node has unknown fields: {unknown!r}")
    node_id = raw.get("id")
    if (
        not isinstance(node_id, str)
        or _SAFE_ID.fullmatch(node_id) is None
        or node_id in {".", ".."}
    ):
        raise ValueError(f"human node id is not a safe component: {node_id!r}")
    if raw.get("type") != "human":
        raise ValueError("human node type must be 'human'")
    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        raise ValueError("human node label must be a non-empty string")
    approval_type = raw.get("approval_type")
    if approval_type not in APPROVAL_TYPES:
        raise ValueError(
            f"human node approval_type must be approval, information or decision: {approval_type!r}"
        )
    materials = _material_list(raw.get("materials"))
    actions = _strings(raw.get("actions"), "actions")
    invalid_actions = sorted(set(actions) - ACTIONS)
    if invalid_actions:
        raise ValueError(f"human node has unknown actions: {invalid_actions!r}")
    if approval_type == "information" and "supplement" not in actions:
        raise ValueError("human node approval_type=information requires action supplement")
    if approval_type in {"approval", "decision"} and not ({"approve", "reject"} & set(actions)):
        raise ValueError(
            f"human node approval_type={approval_type} requires approve or reject action"
        )
    allowed_roles = _strings(raw.get("allowed_roles"), "allowed_roles")
    node: dict[str, Any] = {
        "id": node_id,
        "type": "human",
        "label": label.strip(),
        "approval_type": approval_type,
        "materials": materials,
        "actions": actions,
        "allowed_roles": allowed_roles,
    }
    timeout = _timeout(raw.get("timeout"))
    if timeout is not None:
        node["timeout"] = timeout
    return node


def human_nodes_from_config(config: Any) -> list[dict[str, Any]]:
    """Return normalized placement specs for ``[human]`` (empty when disabled)."""
    human = getattr(config, "human", None)
    if human is None or not bool(getattr(human, "enabled", False)):
        return []
    playbooks = _strings(getattr(human, "playbooks", ()), "human.playbooks")
    unsupported = [name for name in playbooks if name not in SUPPORTED_PLAYBOOKS]
    if unsupported:
        raise ValueError(f"human.playbooks contains unsupported playbooks: {unsupported!r}")
    base = {
        "type": "human",
        "label": "Human approval",
        "approval_type": human.approval_type,
        "materials": human.materials,
        "actions": human.actions,
        "allowed_roles": human.allowed_roles,
        "timeout": {
            "seconds": human.timeout_s,
            "on_timeout": human.on_timeout,
            "default_action": human.default_action,
            "escalate_roles": human.escalate_roles,
        },
    }
    specs: list[dict[str, Any]] = []
    for playbook in playbooks:
        if playbook in _CODING_PLAYBOOKS:
            node_id = "N_human_merge"
        else:
            slug = playbook.split(".", 1)[0].removeprefix("doc-")
            node_id = f"N_human_{slug}"
        specs.append(
            {
                "playbook": playbook,
                "node": validate_human_node({**base, "id": node_id}),
            }
        )
    return specs


def normalize_human_specs(
    specs: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Validate explicit ``GraphBuilder(human_nodes=...)`` placement specs."""
    if specs is None:
        return []
    normalized: list[dict[str, Any]] = []
    seen_playbooks: set[str] = set()
    for spec in specs:
        if not isinstance(spec, Mapping):
            raise ValueError("human_nodes entries must be objects")
        playbook = spec.get("playbook")
        if not isinstance(playbook, str) or playbook not in SUPPORTED_PLAYBOOKS:
            raise ValueError(f"human node playbook is not supported: {playbook!r}")
        if playbook in seen_playbooks:
            raise ValueError(f"duplicate human node playbook: {playbook!r}")
        seen_playbooks.add(playbook)
        raw_node = spec.get("node")
        if not isinstance(raw_node, Mapping):
            raise ValueError("human_nodes entry node must be an object")
        node = validate_human_node(raw_node)
        normalized.append({"playbook": playbook, "node": node})
    return normalized


def human_node_for_playbook(
    workflow: Mapping[str, Any], playbook_name: object
) -> dict[str, Any] | None:
    """Return the validated human node of *playbook_name*, if any."""
    playbooks = workflow.get("playbooks")
    if not isinstance(playbooks, Mapping):
        return None
    playbook = playbooks.get(playbook_name)
    if not isinstance(playbook, Mapping):
        return None
    nodes = {
        str(node.get("id")): node for node in workflow.get("nodes", []) if isinstance(node, Mapping)
    }
    for node_id in playbook.get("nodes", []):
        node = nodes.get(str(node_id))
        if isinstance(node, Mapping) and node.get("type") == "human":
            return validate_human_node(node)
    return None


_DECISION_STATUS = {
    "approve": "approved",
    "reject": "rejected",
    "supplement": "supplemented",
}


def requests(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the mutable ``state.human.requests[]`` list, creating it lazily."""
    human = state.get("human")
    if not isinstance(human, dict):
        human = state["human"] = {}
    entries = human.get("requests")
    if not isinstance(entries, list):
        entries = human["requests"] = []
    return entries


def pending_request(
    state: Mapping[str, Any], task_id: str, node_id: str | None = None
) -> dict[str, Any] | None:
    """Return the pending human request for *task_id* (and *node_id*), if any."""
    raw = state.get("human")
    entries = raw.get("requests") if isinstance(raw, Mapping) else None
    if not isinstance(entries, list):
        return None
    for entry in reversed(entries):
        if not isinstance(entry, dict):
            continue
        if entry.get("task_id") != task_id:
            continue
        if node_id is not None and entry.get("node_id") != node_id:
            continue
        if entry.get("status") in {"waiting", "escalated"}:
            return entry
    return None


def semantic_rejection(
    state: Mapping[str, Any], task_id: str, node_id: str, action: str, role: str
) -> tuple[str, str] | None:
    """Return ``(code, message)`` when ``resolve-human`` cannot apply (D-113)."""
    task = adjudicate.find_task(state, task_id)
    if task is None:
        return ("INVALID_COMMAND", f"resolve-human: unknown task_id {task_id!r}")
    tickets = adjudicate.task_tickets(state, task_id)
    if task.get("status") == "RUNNING" or any(
        ticket.get("status") == "RUNNING" for ticket in tickets
    ):
        return ("TASK_RUNNING", f"{task_id} still has a RUNNING ticket")
    request = pending_request(state, task_id, node_id)
    if task.get("status") != "WAITING_HUMAN" or request is None:
        return (
            "NOT_WAITING_HUMAN",
            f"{task_id} has no pending human node {node_id!r}",
        )
    if action not in (request.get("actions") or []):
        return (
            "ACTION_NOT_ALLOWED",
            f"action {action!r} is not allowed for human node {node_id!r}",
        )
    if role not in (request.get("allowed_roles") or []):
        return (
            "ROLE_NOT_ALLOWED",
            f"role {role!r} is not allowed for human node {node_id!r}",
        )
    return None


def deadline_from(requested_at: str, seconds: float) -> str:
    """Return the ISO-8601 UTC deadline for a request created at *requested_at*."""
    moment = datetime.fromisoformat(requested_at.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    deadline = moment.astimezone(timezone.utc) + timedelta(seconds=float(seconds))
    return deadline.isoformat().replace("+00:00", "Z")


def _instant(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def timeout_due(deadline_at: object, now: str) -> bool:
    """Return whether *deadline_at* has been reached at *now* (both ISO-8601)."""
    if not isinstance(deadline_at, str) or not deadline_at:
        return False
    try:
        return _instant(now) >= _instant(deadline_at)
    except ValueError:
        return False


def escalate_request(request: dict[str, Any], now: str) -> tuple[list[str], str | None]:
    """Broaden allowed roles once and reset the timeout window (D-112)."""
    timeout = request.get("timeout")
    policy = timeout if isinstance(timeout, Mapping) else {}
    roles = list(request.get("allowed_roles") or [])
    for role in policy.get("escalate_roles") or []:
        if isinstance(role, str) and role not in roles:
            roles.append(role)
    request["allowed_roles"] = roles
    request["escalations"] = int(request.get("escalations") or 0) + 1
    request["status"] = "escalated"
    request["escalated_at"] = now
    seconds = policy.get("seconds")
    deadline = (
        deadline_from(now, float(seconds))
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
        else None
    )
    request["deadline_at"] = deadline
    return roles, deadline


def resolve_request(
    request: dict[str, Any],
    *,
    action: str,
    role: str,
    reason: str,
    at: str,
    actor: str | None = None,
    input_text: str | None = None,
    via: str = "human",
) -> dict[str, Any]:
    """Apply one human decision to *request* in place and return the event payload."""
    request["status"] = _DECISION_STATUS[action]
    request["action"] = action
    request["role"] = role
    request["reason"] = reason
    request["decided_at"] = at
    request["via"] = via
    if via == "timeout":
        request["timed_out"] = True
    if actor is not None:
        request["actor"] = actor
    if input_text is not None:
        request["input"] = input_text
    event: dict[str, Any] = {
        "event": "human_node_resolved",
        "request_id": request.get("request_id"),
        "task_id": request.get("task_id"),
        "node_id": request.get("node_id"),
        "attempt": request.get("attempt_no"),
        "ticket": request.get("ticket_id"),
        "action": action,
        "role": role,
        "reason": reason,
        "via": via,
    }
    if actor is not None:
        event["actor"] = actor
    if input_text is not None:
        event["input"] = input_text
    if via == "timeout":
        event["timed_out"] = True
    return event
