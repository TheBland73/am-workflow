"""Internal graph builder (D-043); public entry point is ``se.orchestrator.GraphBuilder``.

``graph.json`` is generated from a code-internal workflow template (G-51) with a two-phase
freeze (G-55, D-043): phase one writes the workflow plus planning tasks; phase two appends
coding / test-code tasks and seals the task area. Workflow never changes after phase one.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .human import human_nodes_from_config, normalize_human_specs
from .run_store import _write_json

_TASK_KINDS = frozenset({"coding", "test-code"})
_TASK_FIELDS = ("id", "phase", "kind", "playbook", "deps", "allowed_files", "anchors")
_DOCS = (
    ("doc-proposal.v1", "proposal", "Proposal", "pm"),
    ("doc-requirement.v1", "requirement", "Requirement", "pm"),
    ("doc-spec.v1", "spec", "Spec", "pm"),
    ("doc-design.v1", "design", "Design", "architect"),
    ("doc-test.v1", "test", "Test", "tester"),
    ("task-plan.v1", "task", "Task", "planner"),
)
_PLANNING = (
    ("P-DISCUSSION", "discussion", "discussion.v1", ()),
    ("P-GOAL", "doc", "doc-goal.v1", ("P-DISCUSSION",)),
    ("P-PROPOSAL", "doc", "doc-proposal.v1", ("P-GOAL",)),
    ("P-EVALUATION", "doc", "evaluation.v1", ("P-PROPOSAL",)),
    ("P-REQUIREMENT", "doc", "doc-requirement.v1", ("P-EVALUATION",)),
    ("P-SPEC", "doc", "doc-spec.v1", ("P-REQUIREMENT",)),
    ("P-DESIGN", "doc", "doc-design.v1", ("P-SPEC",)),
    ("P-TEST", "doc", "doc-test.v1", ("P-SPEC",)),
    ("P-TASK", "doc", "task-plan.v1", ("P-DESIGN", "P-TEST")),
)


def _insert_coding_human(
    edges: list[dict[str, Any]], playbook: dict[str, Any], node_id: str
) -> None:
    """Insert a human node between the review decision and merge (#146, D-111)."""
    nodes = playbook.get("nodes")
    if not isinstance(nodes, list) or "N_merge" not in nodes:
        raise ValueError("coding playbook is missing N_merge")
    replaced = False
    for edge in edges:
        if edge.get("from") == "N_dec2" and edge.get("to") == "N_merge":
            if edge.get("condition") == "pass":
                edge["to"] = node_id
                replaced = True
        elif edge.get("from") == "N_dec2" and edge.get("to") == node_id:
            replaced = True
    if not replaced:
        raise ValueError("coding playbook template is missing N_dec2 pass edge to N_merge")
    for src, dst, cond in ((node_id, "N_merge", "pass"), (node_id, "N_end", "fail")):
        item: dict[str, Any] = {"from": src, "to": dst}
        if cond:
            item["condition"] = cond
        if item not in edges:
            edges.append(item)
    if node_id not in nodes:
        nodes.insert(nodes.index("N_merge"), node_id)


def _insert_doc_human(edges: list[dict[str, Any]], playbook: dict[str, Any], node_id: str) -> None:
    """Insert a human node after the document audit node, before end (#146, D-111)."""
    nodes = playbook.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("doc playbook has no nodes")
    if node_id in nodes:
        return
    audit = nodes[-1]
    replaced = False
    for edge in edges:
        if edge.get("from") == audit and edge.get("to") == "N_end":
            edge["to"] = node_id
            replaced = True
            break
    if not replaced:
        raise ValueError(f"doc playbook template is missing {audit} -> N_end edge")
    tail: dict[str, Any] = {"from": node_id, "to": "N_end"}
    if tail not in edges:
        edges.append(tail)
    nodes.append(node_id)


def _apply_human_specs(workflow: dict[str, Any], specs: Sequence[Mapping[str, Any]]) -> None:
    nodes = workflow["nodes"]
    edges = workflow["edges"]
    playbooks = workflow["playbooks"]
    node_by_id = {node["id"]: node for node in nodes}
    for spec in specs:
        playbook_name = str(spec["playbook"])
        node = dict(spec["node"])
        node_id = str(node["id"])
        existing = node_by_id.get(node_id)
        if existing is None:
            nodes.append(node)
            node_by_id[node_id] = node
        elif existing != node:
            raise ValueError(f"conflicting human node definition: {node_id!r}")
        playbook = playbooks.get(playbook_name)
        if not isinstance(playbook, dict):
            raise ValueError(f"unknown playbook: {playbook_name!r}")
        if playbook_name in {"coding.v1", "test-code.v1"}:
            for shared_name in ("coding.v1", "test-code.v1"):
                shared = playbooks.get(shared_name)
                if isinstance(shared, dict):
                    _insert_coding_human(edges, shared, node_id)
        else:
            _insert_doc_human(edges, playbook, node_id)


def _workflow(specs: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Return the code-internal fixed workflow (G-51), freshly built for writing."""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    playbooks: dict[str, Any] = {}

    def node(nid: str, kind: str, label: str, role: str = "", tkind: str = "") -> None:
        item = {"id": nid, "type": kind, "label": label}
        if role:
            item["role"] = role
        if tkind:
            item["ticket_kind"] = tkind
        nodes.append(item)

    def edge(src: str, dst: str, cond: str = "") -> None:
        item = {"from": src, "to": dst}
        if cond:
            item["condition"] = cond
        edges.append(item)

    def chain(*ids: str) -> None:
        for src, dst in zip(ids, ids[1:]):
            edge(src, dst)

    node("N_start", "start", "Start")
    node("N_end", "end", "End")
    node("N_discussion", "discussion", "Discussion", tkind="discussion")
    node("N_discussion_verify", "verify", "Verify discussion output")
    playbooks["discussion.v1"] = {
        "entry": "N_discussion",
        "retry_entry": "N_discussion",
        "nodes": ["N_discussion", "N_discussion_verify"],
    }
    chain("N_start", "N_discussion", "N_discussion_verify", "N_end")

    for name, slug, label, role in _DOCS:
        verify, execute, audit = (f"N_{slug}_{part}" for part in ("verify", "execute", "audit"))
        node(verify, "verify", f"Verify {label} inputs")
        node(execute, "execute", label, role=role, tkind="doc")
        node(audit, "verify", f"Verify {label} output")
        playbooks[name] = {
            "entry": verify,
            "retry_entry": execute,
            "nodes": [verify, execute, audit],
        }
        chain("N_start", verify, execute, audit, "N_end")

    node("N_goal_verify", "verify", "Verify Goal inputs")
    node("N_goal_execute", "execute", "Goal", role="pm", tkind="doc")
    node("N_goal_audit", "verify", "Verify Goal output")
    goal_pb: Any = {"entry": "N_goal_verify", "retry_entry": "N_goal_execute"}
    goal_pb["nodes"] = ["N_goal_verify", "N_goal_execute", "N_goal_audit"]
    playbooks["doc-goal.v1"] = goal_pb
    chain("N_start", "N_goal_verify", "N_goal_execute", "N_goal_audit", "N_end")
    node("N_evaluation", "evaluation", "Evaluation")
    node("N_evaluation_verify", "verify", "Verify Evaluation output")
    eval_pb: Any = {"entry": "N_evaluation", "retry_entry": "N_evaluation"}
    eval_pb["nodes"] = ["N_evaluation", "N_evaluation_verify"]
    playbooks["evaluation.v1"] = eval_pb
    chain("N_start", "N_evaluation", "N_evaluation_verify", "N_end")

    node("N_gate", "gate", "Gate")
    node("N_dec1", "decision", "Decide after gate")
    node("N_review", "review", "Reviewer", role="reviewer", tkind="doc")
    node("N_dec2", "decision", "Decide after review")
    node("N_merge", "merge", "Merge")
    chain("N_gate", "N_dec1")
    edge("N_dec1", "N_review", "pass")
    edge("N_dec1", "N_end", "fail")
    chain("N_review", "N_dec2")
    edge("N_dec2", "N_merge", "pass")
    edge("N_dec2", "N_end", "fail")
    edge("N_merge", "N_end")

    for playbook, tkind, verify, code, fix in (
        ("coding.v1", "coding", "N_coding_verify", "N_code", "N_fix"),
        ("test-code.v1", "test-code", "N_test_code_verify", "N_code_test", "N_fix_test"),
    ):
        node(verify, "verify", f"Verify {tkind} inputs")
        node(code, "execute", "Coder", role="coder", tkind=tkind)
        node(fix, "rework", "Fixer", role="fixer", tkind=tkind)
        playbooks[playbook] = {
            "entry": verify,
            "retry_entry": fix,
            "nodes": [verify, code, fix, "N_gate", "N_dec1", "N_review", "N_dec2", "N_merge"],
        }
        chain("N_start", verify, code, "N_gate")

    workflow = {"nodes": nodes, "edges": edges, "playbooks": playbooks}
    if specs:
        _apply_human_specs(workflow, specs)
    return workflow


class GraphBuilder:
    """Generate and freeze ``graph.json`` for one run directory (D-043, D-044)."""

    def __init__(
        self,
        run_dir: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
        config: Any = None,
        human_nodes: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self._run_dir = Path(run_dir)
        self._path = self._run_dir / "graph.json"
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        raw_specs = human_nodes if human_nodes is not None else human_nodes_from_config(config)
        self._human_specs = normalize_human_specs(raw_specs)

    def freeze_template(self) -> Path:
        """Phase one: write the full workflow + planning tasks; idempotent."""
        if self._path.exists() and self._read().get("template_frozen_at"):
            return self._path
        self._write(
            {
                "workflow": _workflow(self._human_specs),
                "tasks": [self._planning_task(raw) for raw in _PLANNING],
                "template_frozen_at": self._timestamp(),
                "task_graph_sealed_at": None,
            }
        )
        return self._path

    def seal_tasks(self, tasks: Sequence[Mapping[str, Any]]) -> Path:
        """Phase two: append coding / test-code tasks and seal the task area; idempotent."""
        if not self._path.exists():
            raise RuntimeError("graph.json does not exist; freeze_template() first")
        graph = self._read()
        if not graph.get("template_frozen_at"):
            raise RuntimeError("template is not frozen; freeze_template() first")
        existing = {task["id"] for task in graph["tasks"]}
        if graph.get("task_graph_sealed_at"):
            if all(str(raw.get("id")) in existing for raw in tasks):
                return self._path
            raise RuntimeError("task graph is sealed; task items cannot be appended")
        for raw in tasks:
            task = self._coding_task(raw)
            if task["id"] in existing:
                raise ValueError(f"duplicate task id: {task['id']}")
            graph["tasks"].append(task)
            existing.add(task["id"])
        graph["task_graph_sealed_at"] = self._timestamp()
        self._write(graph)
        return self._path

    def _read(self) -> dict[str, Any]:
        return json.loads(self._path.read_text(encoding="utf-8"))

    @staticmethod
    def _planning_task(raw: tuple[str, str, str, Sequence[str]]) -> dict[str, Any]:
        task_id, kind, playbook, deps = raw
        return {
            "id": task_id,
            "phase": "planning",
            "kind": kind,
            "playbook": playbook,
            "deps": list(deps),
            "allowed_files": [],
            "anchors": {},
            "retry_limit": 3,
        }

    @staticmethod
    def _coding_task(raw: Mapping[str, Any]) -> dict[str, Any]:
        if raw.get("kind") not in _TASK_KINDS:
            raise ValueError(f"not a coding / test-code task: {raw.get('kind')!r}")
        task = {field: copy.deepcopy(raw[field]) for field in _TASK_FIELDS}
        task["retry_limit"] = int(raw.get("retry_limit", 3))
        return task

    def _timestamp(self) -> str:
        moment = self._clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def _write(self, graph: Mapping[str, Any]) -> None:
        self._run_dir.mkdir(parents=True, exist_ok=True)
        _write_json(self._path, graph, retry_limit=5, backoff=_backoff, sleep=time.sleep)


def _backoff(attempt: int) -> float:
    return 0.01 * (2**attempt)
