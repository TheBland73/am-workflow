"""Unit: human template node schema, config and graph freeze (#146a, D-111)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import GraphBuilder, Orchestrator, RunStore
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _new_run(tmp_path: Path) -> Path:
    return RunStore(tmp_path / "runs").create_run(idea="human")


def _schema(**overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": "N_design_human",
        "type": "human",
        "label": "Design approval",
        "approval_type": "approval",
        "materials": ["design_section", "artifact:design.md"],
        "actions": ["approve", "reject", "supplement"],
        "allowed_roles": ["operator", "reviewer"],
        "timeout": {
            "seconds": 30,
            "on_timeout": "default",
            "default_action": "reject",
        },
    }
    node.update(overrides)
    return node


def test_default_graph_has_no_human_node(tmp_path: Path) -> None:
    run_dir = _new_run(tmp_path)
    graph = _read(GraphBuilder(run_dir).freeze_template())
    assert not any(node["type"] == "human" for node in graph["workflow"]["nodes"])
    assert graph["workflow"]["playbooks"]["coding.v1"]["nodes"][-2:] == ["N_dec2", "N_merge"]


def test_human_config_inserts_node_before_merge(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        '[human]\nenabled = true\ntimeout_s = 60\non_timeout = "escalate"\n'
        'default_action = "reject"\nescalate_roles = ["lead"]\n',
        encoding="utf-8",
    )
    config = load_config(config_path)
    run_dir = _new_run(tmp_path)
    graph = _read(GraphBuilder(run_dir, config=config).freeze_template())
    node = next(node for node in graph["workflow"]["nodes"] if node["id"] == "N_human_merge")
    assert node["type"] == "human"
    assert node["materials"] == ["diff", "design_section", "review"]
    assert node["actions"] == ["approve", "reject", "supplement"]
    assert node["allowed_roles"] == ["operator"]
    assert node["timeout"] == {
        "seconds": 60,
        "on_timeout": "escalate",
        "default_action": "reject",
        "escalate_roles": ["lead"],
    }
    for playbook in ("coding.v1", "test-code.v1"):
        nodes = graph["workflow"]["playbooks"][playbook]["nodes"]
        assert nodes.index("N_dec2") < nodes.index("N_human_merge") < nodes.index("N_merge")
    edges = graph["workflow"]["edges"]
    assert {"from": "N_dec2", "to": "N_human_merge", "condition": "pass"} in edges
    assert {"from": "N_human_merge", "to": "N_merge", "condition": "pass"} in edges
    assert {"from": "N_human_merge", "to": "N_end", "condition": "fail"} in edges
    assert {"from": "N_dec2", "to": "N_merge", "condition": "pass"} not in edges


def test_explicit_doc_human_node_and_invalid_schema(tmp_path: Path) -> None:
    run_dir = _new_run(tmp_path)
    builder = GraphBuilder(run_dir, human_nodes=[{"playbook": "doc-design.v1", "node": _schema()}])
    graph = _read(builder.freeze_template())
    nodes = graph["workflow"]["playbooks"]["doc-design.v1"]["nodes"]
    assert nodes[-2:] == ["N_design_audit", "N_design_human"]
    edges = graph["workflow"]["edges"]
    assert {"from": "N_design_audit", "to": "N_design_human"} in edges
    assert {"from": "N_design_human", "to": "N_end"} in edges

    invalid = [
        _schema(bogus=1),
        _schema(approval_type="unknown"),
        _schema(actions=[]),
        _schema(allowed_roles=[]),
        _schema(timeout={"seconds": 0, "on_timeout": "default", "default_action": "reject"}),
        _schema(timeout={"seconds": 10, "on_timeout": "escalate", "default_action": "reject"}),
    ]
    for node in invalid:
        with pytest.raises(ValueError):
            GraphBuilder(
                _new_run(tmp_path),
                human_nodes=[{"playbook": "doc-design.v1", "node": node}],
            )
    with pytest.raises(ValueError):
        GraphBuilder(
            _new_run(tmp_path),
            human_nodes=[{"playbook": "discussion.v1", "node": _schema()}],
        )


class _NoopExecutor:
    def run(self, ticket: Any, run_dir: Any, *, on_start: Any = None) -> dict[str, Any]:
        del ticket, run_dir, on_start
        return {}


def test_invalid_human_config_fails_startup_without_dispatch(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[human]\nenabled = true\napproval_type = "bogus"\n', encoding="utf-8")
    config = load_config(config_path)
    runs_dir = tmp_path / "runs"
    orchestrator = Orchestrator(
        runs_dir,
        config=config,
        executor=_NoopExecutor(),
        probe=lambda ticket, run_dir: 0,
    )
    with pytest.raises(ValueError, match="approval_type"):
        orchestrator.run_to_completion("bad human config")
    run_dir = next(runs_dir.iterdir())
    state = _read(run_dir / "state.json")
    manifest = _read(run_dir / "manifest.json")
    assert state["status"] == "failed"
    assert state["tickets"] == []
    assert manifest["sealed_at"] is not None


class _Coder:
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "human test coder",
            },
        }


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _place(control: Path, name: str, payload: str | Mapping[str, Any]) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _human_orchestrator(tmp_path: Path, extra_human: str = "") -> Orchestrator:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "[run]\ntick_interval_ms = 20\n"
        "[human]\nenabled = true\ntimeout_s = 3600\n"
        'allowed_roles = ["operator", "reviewer"]\n'
        'actions = ["approve", "reject", "supplement"]\n' + extra_human,
        encoding="utf-8",
    )
    return Orchestrator(
        tmp_path / "runs",
        config=load_config(config_path),
        executor=_Coder(),
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )


def _start_waiting(orchestrator: Orchestrator, tmp_path: Path) -> tuple[Path, threading.Thread]:
    thread = threading.Thread(
        target=orchestrator.run_to_completion,
        args=("human runtime",),
        kwargs={"wait_for_control": True},
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        runs_dir = tmp_path / "runs"
        if runs_dir.is_dir():
            for run_dir in runs_dir.iterdir():
                state_path = run_dir / "state.json"
                try:
                    state = json.loads(state_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if state.get("status") == "waiting_human":
                    return run_dir, thread
        time.sleep(0.02)
    raise AssertionError("run never reached waiting_human")


def _command(action: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": action,
        "reason": "unit test decision",
        "role": "operator",
    }
    payload.update(extra)
    return payload


def test_approve_waits_then_merges_and_completes(tmp_path: Path) -> None:
    orchestrator = _human_orchestrator(tmp_path)
    run_dir, thread = _start_waiting(orchestrator, tmp_path)
    state = _read(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    request = state["human"]["requests"][0]
    assert task["status"] == "WAITING_HUMAN"
    assert request["status"] == "waiting"
    assert request["node_id"] == "N_human_merge"
    assert request["actions"] == ["approve", "reject", "supplement"]
    assert request["allowed_roles"] == ["operator", "reviewer"]
    assert {item["type"] for item in request["materials"]} == {"diff", "design_section", "review"}
    assert _read(run_dir / "manifest.json")["sealed_at"] is None
    assert not (run_dir / "artifacts" / "changelog.ndjson").exists()
    events = _events(run_dir)
    assert any(event["event"] == "human_node_waiting" for event in events)

    _place(run_dir / "control", "approve.json", _command("approve", unknown="ignored"))
    thread.join(30)
    assert not thread.is_alive()
    state = _read(run_dir / "state.json")
    manifest = _read(run_dir / "manifest.json")
    assert state["status"] == "completed"
    assert manifest["sealed_at"] is not None
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE"
    assert task["attempts"][-1]["outcome"] == "PASS"
    assert state["human"]["requests"][0]["status"] == "approved"
    assert (run_dir / "control" / "done" / "approve.json").is_file()
    resolved = [event for event in _events(run_dir) if event["event"] == "human_node_resolved"]
    assert resolved and resolved[-1]["action"] == "approve"
    assert resolved[-1]["role"] == "operator"
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    assert len([line for line in changelog.read_text(encoding="utf-8").splitlines() if line]) == 1
    merges = run_dir / "project"
    tree = subprocess.run(
        ["git", "-C", str(merges), "log", "--merges", "--oneline"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    assert tree.strip()


def test_reject_fails_run_without_merge(tmp_path: Path) -> None:
    orchestrator = _human_orchestrator(tmp_path)
    run_dir, thread = _start_waiting(orchestrator, tmp_path)
    task_dir = next(iter((tmp_path / ".se" / "worktrees").glob("*/T1.1-*")), None)
    assert task_dir is not None
    _place(run_dir / "control", "reject.json", _command("reject"))
    thread.join(30)
    assert not thread.is_alive()
    state = _read(run_dir / "state.json")
    manifest = _read(run_dir / "manifest.json")
    assert state["status"] == "failed"
    assert manifest["sealed_at"] is not None
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "FAILED"
    assert task["attempts"][-1]["outcome"] == "FAIL_HUMAN"
    assert state["human"]["requests"][0]["status"] == "rejected"
    assert not task_dir.exists()
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    assert not changelog.exists() or not changelog.read_text(encoding="utf-8").strip()
    events = _events(run_dir)
    failed = [event for event in events if event["event"] == "run_failed"][-1]
    assert failed["phase"] == "human_reject"


def test_supplement_records_input_and_continues(tmp_path: Path) -> None:
    orchestrator = _human_orchestrator(tmp_path)
    run_dir, thread = _start_waiting(orchestrator, tmp_path)
    _place(
        run_dir / "control",
        "supplement.json",
        _command("supplement", input="补充验收口径"),
    )
    thread.join(30)
    assert not thread.is_alive()
    state = _read(run_dir / "state.json")
    assert state["status"] == "completed"
    request = state["human"]["requests"][0]
    assert request["status"] == "supplemented" and request["input"] == "补充验收口径"
    resolved = [e for e in _events(run_dir) if e["event"] == "human_node_resolved"][-1]
    assert resolved["action"] == "supplement" and resolved["input"] == "补充验收口径"


def test_resolve_human_rejections_and_idempotency(tmp_path: Path) -> None:
    orchestrator = _human_orchestrator(tmp_path)
    run_dir, thread = _start_waiting(orchestrator, tmp_path)
    control = run_dir / "control"
    rejected = control / "rejected"
    cases: list[tuple[str, str | dict[str, Any], str]] = [
        ("001-bad.json", "{not json", "INVALID_COMMAND"),
        ("002-no-node.json", _command("approve") | {"node_id": ""}, "INVALID_COMMAND"),
        ("003-role.json", _command("approve", role="hacker"), "ROLE_NOT_ALLOWED"),
        ("004-node.json", _command("approve", node_id="N_missing"), "NOT_WAITING_HUMAN"),
        (
            "005-task.json",
            _command("approve", task_id="NOPE"),
            "INVALID_COMMAND",
        ),
    ]
    for name, payload, code in cases:
        _place(control, name, payload)
        deadline = time.monotonic() + 20
        reason = rejected / f"{name[:-5]}.reason.json"
        while time.monotonic() < deadline and not reason.is_file():
            time.sleep(0.02)
        assert reason.is_file(), name
        assert _read(reason)["code"] == code
    # Rejected files do not own the idempotency key: reuse a rejected filename.
    _place(control, "001-bad.json", _command("approve"))
    thread.join(30)
    assert not thread.is_alive()
    assert _read(run_dir / "state.json")["status"] == "completed"
    assert (control / "done" / "001-bad.json").is_file()


def test_doc_playbook_human_wait_and_approve(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "[run]\ntick_interval_ms = 20\n"
        '[human]\nenabled = true\nplaybooks = ["doc-design.v1"]\ntimeout_s = 3600\n'
        'allowed_roles = ["operator"]\n',
        encoding="utf-8",
    )
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(config_path),
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    thread = threading.Thread(
        target=orchestrator.run_to_completion,
        args=("doc human",),
        kwargs={"wait_for_control": True},
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 60
    run_dir: Path | None = None
    while time.monotonic() < deadline:
        runs = tmp_path / "runs"
        if runs.is_dir():
            for candidate in runs.iterdir():
                try:
                    state = _read(candidate / "state.json")
                except (OSError, ValueError):
                    continue
                if state.get("status") == "waiting_human":
                    run_dir = candidate
                    break
        if run_dir is not None:
            break
        time.sleep(0.02)
    assert run_dir is not None
    state = _read(run_dir / "state.json")
    tasks = {item["id"]: item["status"] for item in state["tasks"]}
    assert tasks["P-DESIGN"] == "WAITING_HUMAN"
    assert tasks["P-TASK"] == "BLOCKED"
    request = state["human"]["requests"][0]
    assert request["node_id"] == "N_human_design"
    _place(
        run_dir / "control",
        "approve-doc.json",
        _command("approve", task_id="P-DESIGN", node_id="N_human_design"),
    )
    thread.join(30)
    assert not thread.is_alive()
    state = _read(run_dir / "state.json")
    manifest = _read(run_dir / "manifest.json")
    assert state["status"] == "completed" and manifest["sealed_at"] is not None
    assert all(item["status"] == "DONE" for item in state["tasks"])


def test_human_timeout_default_and_escalate(tmp_path: Path) -> None:
    for human_toml, expected_events, expected_status in (
        (
            'timeout_s = 0.2\non_timeout = "default"\ndefault_action = "approve"\n',
            [("human_node_timeout", "default"), ("human_node_resolved", None)],
            "completed",
        ),
        (
            'timeout_s = 0.2\non_timeout = "escalate"\ndefault_action = "approve"\n'
            'escalate_roles = ["lead"]\n',
            [
                ("human_node_timeout", "escalate"),
                ("human_node_timeout", "default"),
                ("human_node_resolved", None),
            ],
            "completed",
        ),
    ):
        work = tmp_path / str(abs(hash(human_toml)))
        config_path = work / "se.toml"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            '[run]\ntick_interval_ms = 20\n[human]\nenabled = true\nallowed_roles = ["operator"]\n'
            + human_toml,
            encoding="utf-8",
        )
        orchestrator = Orchestrator(
            work / "runs",
            config=load_config(config_path),
            executor=_Coder(),
            direct_executor=PlanningExecutor(),
            doc_verify=PlanningExecutor.verify,
            probe=lambda ticket, run_dir: 0,
        )
        run_dir = orchestrator.run_to_completion("timeout", wait_for_control=True)
        state = _read(run_dir / "state.json")
        assert state["status"] == expected_status
        events = [
            event
            for event in _events(run_dir)
            if event["event"] in {"human_node_timeout", "human_node_resolved"}
        ]
        observed = [(e["event"], e.get("action")) for e in events]
        assert [(name, action) for name, action in observed if name != "human_node_resolved"] == [
            (name, action) for name, action in expected_events if name != "human_node_resolved"
        ]
        assert any(event["event"] == "human_node_resolved" for event in events)
        if "escalate" in human_toml:
            assert state["human"]["requests"][0]["allowed_roles"] == ["operator", "lead"]
            assert state["human"]["requests"][0]["escalations"] == 1


def test_rerun_ticket_rejected_while_waiting_human(tmp_path: Path) -> None:
    orchestrator = _human_orchestrator(tmp_path)
    run_dir, thread = _start_waiting(orchestrator, tmp_path)
    control = run_dir / "control"
    _place(control, "rerun.json", {"type": "rerun-ticket", "task_id": "T1.1"})
    rejected = control / "rejected"
    reason_path = rejected / "rerun.reason.json"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not (
        (rejected / "rerun.json").is_file() and reason_path.is_file()
    ):
        time.sleep(0.02)
    assert (rejected / "rerun.json").is_file() and reason_path.is_file()
    assert _read(reason_path)["code"] == "TASK_RUNNING"
    state = _read(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "WAITING_HUMAN"
    assert len(state["human"]["requests"]) == 1
    assert state["human"]["requests"][0]["status"] == "waiting"
    assert not (control / "rerun.json").exists()
    _place(control, "approve.json", _command("approve"))
    thread.join(30)
    assert not thread.is_alive()
    assert _read(run_dir / "state.json")["status"] == "completed"


def test_doc_reject_keeps_draft_documents(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "[run]\ntick_interval_ms = 20\n"
        '[human]\nenabled = true\nplaybooks = ["task-plan.v1"]\ntimeout_s = 3600\n'
        'allowed_roles = ["operator"]\n',
        encoding="utf-8",
    )
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(config_path),
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
        probe=lambda ticket, run_dir: 0,
    )
    thread = threading.Thread(
        target=orchestrator.run_to_completion,
        args=("doc human reject",),
        kwargs={"wait_for_control": True},
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 60
    run_dir: Path | None = None
    request: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        runs = tmp_path / "runs"
        if runs.is_dir():
            for candidate in runs.iterdir():
                try:
                    state = _read(candidate / "state.json")
                except (OSError, ValueError):
                    continue
                entries = state.get("human", {}).get("requests", [])
                if state.get("status") == "waiting_human" and entries:
                    run_dir, request = candidate, entries[0]
                    break
        if run_dir is not None:
            break
        time.sleep(0.02)
    assert run_dir is not None and request is not None
    assert request["task_id"] == "P-TASK"
    _place(
        run_dir / "control",
        "reject-doc.json",
        _command(
            "reject",
            task_id=request["task_id"],
            node_id=request["node_id"],
        ),
    )
    thread.join(30)
    assert not thread.is_alive()
    state = _read(run_dir / "state.json")
    manifest = _read(run_dir / "manifest.json")
    assert state["status"] == "failed" and manifest["sealed_at"] is not None
    for stem in ("discussion", "proposal", "requirement", "spec", "design", "test", "task"):
        text = (run_dir / "artifacts" / f"{stem}.md").read_text(encoding="utf-8")
        assert "doc_status: draft" in text
    events = _events(run_dir)
    assert not any(
        event["event"] == "doc_status_changed" and event.get("from") == "approved"
        for event in events
    )


def test_duplicate_explicit_human_playbook_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate"):
        GraphBuilder(
            _new_run(tmp_path),
            human_nodes=[
                {"playbook": "doc-design.v1", "node": _schema()},
                {"playbook": "doc-design.v1", "node": _schema(id="N_design_human_2")},
            ],
        )
