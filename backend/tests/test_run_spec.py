"""运行声明导出（`app.engine.run_spec`）的契约测试。

守三件事：
1. 形状与 `packages/py/contracts/src/am_contracts/harness.py` 的 `RunSpec` / `GraphSpec` 同构
   （用 ast 读契约源码对齐键名，不装包也能跑；找不到包直接判红，不静默跳过）；
2. 内容对得上库：节点、边、分层、params、budget 都来自落库的行，不臆造；
3. **只读**：导出前后库里行数与内容都不变，两次导出结果完全相同。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.db.base import init_db, session_scope
from app.db.models import (
    Node,
    Plan,
    PlanEdge,
    Run,
    Workflow,
    new_run_id,
    utcnow,
)
from app.engine.graph_spec import content_hash
from app.engine.plan_graph import EDGE_KINDS
from app.engine.run_spec import RUN_SPEC_KEYS, RunSpecError, build_run_spec
from app.engine.templates import seed_defaults

BACKEND_DIR = Path(__file__).resolve().parents[1]
CONTRACT = BACKEND_DIR.parent / "packages" / "py" / "contracts" / "src" / "am_contracts" / "harness.py"


def _contract_fields(name: str) -> list[str]:
    """从契约源码里取某个 class 的字段名；拿不到包就 skip。"""
    if not CONTRACT.exists():
        raise AssertionError("契约包不在本仓库里：同构守卫必须判红，不能静默跳过")
    tree = ast.parse(CONTRACT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            fields = []
            for stmt in node.body:
                ann = None
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    ann = stmt.target.id
                fields.append(ann)
            return [item for item in fields if item]
    raise AssertionError(f"契约里找不到 {name}")


def _seed(*, with_plan: bool = True) -> str:
    """直接落库造一个运行：3 个节点、一条 native 依赖、可选的一批计划边。"""
    init_db()
    seed_defaults()
    run_id = new_run_id()
    with session_scope() as session:
        workflow = session.query(Workflow).order_by(Workflow.id).first()
        assert workflow is not None
        plan_id = f"plan_{run_id[-8:]}"
        if with_plan:
            session.add(
                Plan(
                    id=plan_id,
                    product_name="run spec demo",
                    source_type="text",
                    design_text="## 1 需求\n## 2 实现",
                    status="committed",
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
        session.add(
            Run(
                id=run_id,
                workflow_id=workflow.id,
                status="running",
                idea_text="demo idea",
                budget_tokens=2048,
                config_json={"budget_tokens": 2048, "review": True},
                plan_id=plan_id if with_plan else None,
                definition_hash=None,
            )
        )
        session.flush()
        rows = [
            ("entry", "entry.start", "Start", "", {"deps": [], "wave": 1, "role": ""}),
            ("dev_T1", "exec.dev", "T1 实现", "dev", {"deps": ["entry"], "wave": 2, "role": "dev_implementer"}),
            ("end", "entry.end", "End", "", {"deps": ["dev_T1"], "wave": 3, "role": ""}),
        ]
        for order, (key, type_key, name, phase, extra) in enumerate(rows):
            session.add(
                Node(
                    run_id=run_id,
                    node_key=key,
                    type=type_key,
                    name=name,
                    phase=phase,
                    deps_json=extra["deps"],
                    wave=extra["wave"],
                    order_index=order,
                    assignee_json={"role_key": extra["role"]} if extra["role"] else {},
                )
            )
        if with_plan:
            session.add(
                PlanEdge(
                    plan_id=plan_id,
                    from_node="dev_T1",
                    to_node="dev_T1",
                    kind="rework",
                    label="返工",
                    condition="verdict=reject",
                    order_index=0,
                )
            )
            session.add(
                PlanEdge(
                    plan_id=plan_id,
                    from_node="entry",
                    to_node="dev_T1",
                    kind="reject",
                    label="跳回",
                    condition="",
                    order_index=1,
                )
            )
            session.add(
                PlanEdge(
                    plan_id=plan_id,
                    from_node="ghost",
                    to_node="dev_T1",
                    kind="flow",
                    label="悬挂边",
                    condition="",
                    order_index=2,
                )
            )
    return run_id


def test_keys_match_contract_shape():
    """键名与契约对齐：契约加字段、这里没跟，这条就红。"""
    fields = _contract_fields("RunSpec")
    assert tuple(fields) == RUN_SPEC_KEYS

    graph_fields = _contract_fields("GraphSpec")
    assert tuple(graph_fields) == (
        "template_key",
        "nodes",
        "edges",
        "phases",
        "definition_hash",
    )


def test_nodes_edges_phases_come_from_rows():
    run_id = _seed()
    with session_scope() as session:
        spec = build_run_spec(session, run_id)
        nodes = {row.node_key: row for row in session.query(Node).filter(Node.run_id == run_id)}

    graph = spec["graph"]
    assert {item["uid"] for item in graph["nodes"]} == set(nodes)
    assert all(item["x"] is None and item["y"] is None for item in graph["nodes"])
    dev = next(item for item in graph["nodes"] if item["uid"] == "dev_T1")
    assert dev["type_key"] == "exec.dev"
    assert dev["role_key"] == "dev_implementer"

    # 边：计划边在前（含 rework / reject），native 依赖补上没被覆盖的那条，悬挂边被丢掉
    kinds = {(item["from"], item["to"]): item["kind"] for item in graph["edges"]}
    assert kinds[("dev_T1", "dev_T1")] == "rework"
    assert kinds[("entry", "dev_T1")] == "reject"
    assert kinds[("dev_T1", "end")] == "flow"
    assert all(item["kind"] in EDGE_KINDS for item in graph["edges"])
    assert "ghost" not in {item["from"] for item in graph["edges"]}

    assert [phase["index"] for phase in graph["phases"]] == [1, 2, 3]
    assert graph["phases"][0]["nodes"] == ["entry"]
    assert graph["phases"][2]["nodes"] == ["end"]


def test_params_budget_and_hash():
    run_id = _seed()
    with session_scope() as session:
        run = session.get(Run, run_id)
        spec = build_run_spec(session, run_id)
        body = {
            "template_key": spec["graph"]["template_key"],
            "nodes": spec["graph"]["nodes"],
            "edges": spec["graph"]["edges"],
            "phases": spec["graph"]["phases"],
        }
        expected_hash = run.definition_hash or content_hash(body)

    assert spec["run_id"] == run_id
    assert spec["params"] == {"budget_tokens": 2048, "review": True}
    assert spec["budget_tokens"] == 2048
    assert spec["graph"]["definition_hash"] == expected_hash
    assert len(spec["graph"]["definition_hash"]) == 16


def test_uses_stored_definition_hash_when_present():
    """运行上落了 ``definition_hash`` 就沿用它，不拿重算值覆盖。"""
    run_id = _seed()
    with session_scope() as session:
        session.get(Run, run_id).definition_hash = "deadbeefdeadbeef"
        spec = build_run_spec(session, run_id)
    assert spec["graph"]["definition_hash"] == "deadbeefdeadbeef"


def test_spec_is_read_only_and_stable():
    run_id = _seed()

    def snapshot() -> tuple[int, int, int]:
        with session_scope() as session:
            return (
                session.query(Node).filter(Node.run_id == run_id).count(),
                session.query(PlanEdge).count(),
                session.query(Run).count(),
            )

    before = snapshot()
    with session_scope() as session:
        first = build_run_spec(session, run_id)
    with session_scope() as session:
        second = build_run_spec(session, run_id)
    assert first == second
    assert snapshot() == before


def test_run_without_plan_falls_back_to_deps():
    """模板直跑的运行没有 PlanEdge：边全由 ``deps_json`` 推出来，kind 一律 flow。"""
    run_id = _seed(with_plan=False)
    with session_scope() as session:
        spec = build_run_spec(session, run_id)
    kinds = {item["kind"] for item in spec["graph"]["edges"]}
    assert kinds == {"flow"}
    assert len(spec["graph"]["edges"]) == 2


def test_unknown_run_and_empty_graph():
    init_db()
    seed_defaults()
    with session_scope() as session, pytest.raises(RunSpecError, match="运行不存在"):
        build_run_spec(session, "run_missing")

    empty = new_run_id()
    with session_scope() as session:
        workflow = session.query(Workflow).order_by(Workflow.id).first()
        assert workflow is not None
        session.add(Run(id=empty, workflow_id=workflow.id, status="created", idea_text=""))
    with session_scope() as session, pytest.raises(RunSpecError, match="没有任何节点"):
        build_run_spec(session, empty)
