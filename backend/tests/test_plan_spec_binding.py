"""图声明与库里的图必须对得上：``graph_spec`` 是 ``compile_plan`` 的只读投影。

这条测试守的是一件容易腐化的事——声明层能导出，但导出的不是库里那张图（少一条边、
多一个节点、坐标对不上）。所以断言直接用库里的行去核对声明。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.base import session_scope
from app.db.models import Plan, PlanEdge, PlanNode
from app.engine import plan_compile
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(
    encoding="utf-8"
)


@pytest.fixture()
def client() -> TestClient:
    """本仓 conftest 不提供 client fixture，用例自己起一个。"""
    with TestClient(app) as instance:
        yield instance


def make_plan(client: TestClient) -> str:
    created = client.post(
        "/api/plans",
        json={"product_name": "图声明对账", "source_type": "text", "design_text": DESIGN},
    )
    assert created.status_code == 201, created.text
    return created.json()["plan"]["id"]


def test_spec_matches_persisted_graph(client: TestClient) -> None:
    plan_id = make_plan(client)
    assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        spec = plan_compile.graph_spec(session, plan)
        nodes = session.query(PlanNode).filter(PlanNode.plan_id == plan_id).all()
        edges = session.query(PlanEdge).filter(PlanEdge.plan_id == plan_id).all()
        stored_nodes = {(node.node_uid, node.type_key, node.name) for node in nodes}
        stored_edges = {(edge.from_node, edge.to_node, edge.kind) for edge in edges}

    assert {(node["uid"], node["type_key"], node["name"]) for node in spec["nodes"]} == stored_nodes
    assert {(edge["from"], edge["to"], edge["kind"]) for edge in spec["edges"]} == stored_edges
    assert len(spec["nodes"]) == len(nodes)
    assert len(spec["edges"]) == len(edges)


def test_spec_is_read_only_and_stable(client: TestClient) -> None:
    plan_id = make_plan(client)
    assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        first = plan_compile.graph_spec(session, plan)
    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        second = plan_compile.graph_spec(session, plan)
        # 导出不应写库
        assert session.query(PlanNode).filter(PlanNode.plan_id == plan_id).count() == len(
            first["nodes"]
        )

    assert first == second
    assert first["definition_hash"] == second["definition_hash"]


def test_spec_phases_and_edges_are_consistent(client: TestClient) -> None:
    plan_id = make_plan(client)
    assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        spec = plan_compile.graph_spec(session, plan)

    phased = {uid for phase in spec["phases"] for uid in phase["nodes"]}
    assert phased == {node["uid"] for node in spec["nodes"]}
    # 每一层非空，且层号连续
    assert [phase["index"] for phase in spec["phases"]] == list(range(1, len(spec["phases"]) + 1))
    assert all(phase["nodes"] for phase in spec["phases"])
