"""Run 图快照（`app.engine.snapshot`）与 fork 的契约测试（P1-1）。

守四件事：
1. 建 Run 时定格一次，**第二次定格必须被拒**，且文件字节不变（不可覆盖）；
2. 调度视图的拓扑来自快照，不来自 `nodes` 行——删行会让 `_load` 报错，加行不会生效；
3. 快照自带的 sha256 与文件对得上，能用来对账「跑的是不是同一张图」；
4. `POST /runs/{id}/fork` 已注册（未知运行给 404），结构编辑在有用运行在跑时要求 fork。
"""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app.api.plans.structure import _ensure_plan_structure_editable
from app.db.base import init_db, session_scope
from app.db.models import Node, Plan, PlanEdge, Run, Workflow, new_run_id, utcnow
from app.engine import snapshot
from app.engine.flow import orchestrator
from app.engine.templates import seed_defaults
from app.main import app

client = TestClient(app)


def _seed_run(*, status: str = "created", plan_id: str | None = None) -> str:
    """落库造一条运行：三个节点、一条依赖、两层波次。"""
    init_db()
    seed_defaults()
    run_id = new_run_id()
    with session_scope() as s:
        workflow = s.query(Workflow).order_by(Workflow.id).first()
        assert workflow is not None
        s.add(Run(id=run_id, workflow_id=workflow.id, status=status, idea_text="快照用例",
                  budget_tokens=1000, config_json={"note": "快照"}, plan_id=plan_id))
        s.flush()
        for index, (key, deps, wave) in enumerate(
            [("plan", [], 1), ("dev", ["plan"], 2), ("review", ["dev"], 3)]
        ):
            s.add(Node(run_id=run_id, node_key=key, type="AGENT", name=key, phase="p1",
                       status="pending", deps_json=list(deps), max_attempts=2,
                       config_json={"type_key": "agent.dev"}, order_index=index, wave=wave))
    return run_id


def test_freeze_writes_snapshot_exactly_once() -> None:
    run_id = _seed_run()
    with session_scope() as s:
        body = snapshot.freeze(s, run_id)

    path = snapshot.snapshot_path(run_id)
    assert path.exists()
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk == body
    assert on_disk["run_id"] == run_id
    assert on_disk["schema"] == snapshot.SCHEMA_VERSION
    assert [item["node_key"] for item in on_disk["nodes"]] == ["plan", "dev", "review"]
    assert on_disk["nodes"][1]["deps"] == ["plan"]
    assert on_disk["params"] == {"note": "快照"}
    assert on_disk["budget_tokens"] == 1000
    assert [edge["from"] for edge in on_disk["edges"]] == ["plan", "dev"]

    digest = snapshot.hash_of(run_id)
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()


def test_second_freeze_is_refused_and_bytes_unchanged() -> None:
    run_id = _seed_run()
    with session_scope() as s:
        snapshot.freeze(s, run_id)
    before = snapshot.snapshot_path(run_id).read_bytes()

    with session_scope() as s:
        with pytest.raises(snapshot.SnapshotError):
            snapshot.freeze(s, run_id)

    assert snapshot.snapshot_path(run_id).read_bytes() == before


def test_load_rejects_snapshot_of_another_run() -> None:
    run_id = _seed_run()
    with session_scope() as s:
        snapshot.freeze(s, run_id)
    path = snapshot.snapshot_path(run_id)
    body = json.loads(path.read_text(encoding="utf-8"))
    body["run_id"] = "run_other"
    path.write_text(json.dumps(body), encoding="utf-8")

    with pytest.raises(snapshot.SnapshotError):
        snapshot.load(run_id)


def test_topology_comes_from_snapshot_not_rows() -> None:
    run_id = _seed_run()
    with session_scope() as s:
        snapshot.freeze(s, run_id)

    # 加一行：不是快照里的节点，调度视图里不该出现（Node 行不再是拓扑来源）
    with session_scope() as s:
        s.add(Node(run_id=run_id, node_key="intruder", type="AGENT", name="intruder",
                   phase="p1", status="pending", deps_json=[], config_json={},
                   order_index=9, wave=9))
    _run, nodes = orchestrator._load(run_id)
    assert [n["node_key"] for n in nodes] == ["plan", "dev", "review"]

    # 改依赖行：拓扑仍按快照，不跟着库走
    with session_scope() as s:
        row = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "dev").one()
        row.deps_json = []
        row.wave = 7
    _run, nodes = orchestrator._load(run_id)
    by_key = {n["node_key"]: n for n in nodes}
    assert by_key["dev"]["deps"] == ["plan"]
    assert by_key["dev"]["wave"] == 2

    # 删行：快照与库对不上必须当场报错，不能静默跳过
    with session_scope() as s:
        row = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "review").one()
        s.delete(row)
    with pytest.raises(snapshot.SnapshotError):
        orchestrator._load(run_id)


def test_legacy_run_without_snapshot_falls_back_to_rows() -> None:
    run_id = _seed_run()
    assert snapshot.load(run_id) is None
    _run, nodes = orchestrator._load(run_id)
    assert [n["node_key"] for n in nodes] == ["plan", "dev", "review"]


def test_fork_route_is_registered() -> None:
    assert client.post("/api/runs/run_missing/fork").status_code == 404


def test_plan_structure_edit_requires_fork_while_run_active() -> None:
    plan_id = new_run_id()
    with session_scope() as s:
        workflow = s.query(Workflow).order_by(Workflow.id).first()
        assert workflow is not None
        s.add(Plan(id=plan_id, product_name="快照计划", source_type="manual", status="valid"))
        s.add(Run(id=new_run_id(), workflow_id=workflow.id, status="paused",
                  idea_text="", config_json={}, plan_id=plan_id))
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        assert plan is not None
        with pytest.raises(Exception) as excinfo:
            _ensure_plan_structure_editable(s, plan)
    assert "fork" in str(excinfo.value).lower()

    with session_scope() as s:
        for row in s.query(Run).filter(Run.plan_id == plan_id).all():
            row.status = "finished"
            row.finished_at = utcnow()
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        assert plan is not None
        _ensure_plan_structure_editable(s, plan)  # 终态之后可以改


def test_snapshot_keeps_plan_edge_conditions() -> None:
    """计划直跑：快照照抄计划侧的边，条件不许在定格时被抹平（P1-3 靠它判分支）。"""
    plan_id = new_run_id()
    run_id = _seed_run(plan_id=plan_id)
    with session_scope() as s:
        s.add(Plan(id=plan_id, product_name="条件边", source_type="manual", status="valid"))
        s.flush()
        s.add_all([
            PlanEdge(plan_id=plan_id, from_node="plan", to_node="dev", kind="flow",
                     label="", condition=""),
            PlanEdge(plan_id=plan_id, from_node="review", to_node="dev", kind="rework",
                     label="返工", condition="verdict == block"),
            PlanEdge(plan_id=plan_id, from_node="review", to_node="done_node", kind="approve",
                     label="放行", condition="verdict == approve"),
        ])
    with session_scope() as s:
        body = snapshot.freeze(s, run_id)

    edges = {(edge["from"], edge["to"]): edge for edge in body["edges"]}
    assert edges[("review", "dev")]["condition"] == "verdict == block"
    assert edges[("review", "dev")]["kind"] == "rework"
    assert edges[("review", "done_node")]["condition"] == "verdict == approve"
    # 计划侧只有三条边：不再按 deps 合成长出别的边
    assert len(edges) == 3
