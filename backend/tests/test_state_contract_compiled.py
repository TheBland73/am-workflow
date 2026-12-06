"""状态契约的静态校验要对着「会跑的那张图」做（P0-3 S5）。

模板 json 只有 ``deps``，条件边是编译期由 ``plan_graph._shape()`` 注入的（``gate ==
approved`` 这类谓词）。所以工具对着模板报出来的 ``E-ROUTE-NOT-EXPORTED`` 只是「模板
层没写分支」，不等于运行图没有分支——这里把编译后的文档取出来，钉住这份区别。
"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.db.base import session_scope
from app.db.models import Plan, PlanTask
from app.engine import state_contract
from app.engine.planner import normalize_node_key
from app.graph import document as graph_doc
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(
    encoding="utf-8"
)


def _compiled_document(client: TestClient) -> dict:
    created = client.post(
        "/api/plans",
        json={"product_name": "契约视图样例", "source_type": "text", "design_text": DESIGN},
    )
    assert created.status_code == 201, created.text
    plan_id = created.json()["plan"]["id"]
    with session_scope() as session:
        session.add(
            PlanTask(
                plan_id=plan_id,
                task_uid="T1",
                title="建立会话模型",
                description="实现会话与消息的持久化，并覆盖失败路径。",
                deps_json=[],
                acceptance_json=["主流程有单元测试覆盖"],
                role_key="dev",
                node_key=normalize_node_key(None, "dev"),
                effort="M",
                priority="P1",
                order_index=0,
            )
        )
    compiled = client.post(f"/api/plans/{plan_id}/compile", json={})
    assert compiled.status_code == 200, compiled.text
    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        return graph_doc.load_document(session, plan)


def test_condition_values_folds_predicates() -> None:
    """谓词条件折成取值集合：只认右边的值（左边是状态 key，归 writes 管）。"""
    assert state_contract.condition_values("gate == approved") == {"approved"}
    assert state_contract.condition_values("verdict == block and gate == rejected") == {
        "block",
        "rejected",
    }
    assert state_contract.condition_values("approved") == {"approved"}
    assert state_contract.condition_values("") == set()


def test_compiled_graph_exports_gate_branches() -> None:
    """编译后的图里必须有带谓词的分支边——分支在图上，不在代码里。"""
    with TestClient(app) as client:
        document = _compiled_document(client)
    conditions = {
        str(edge.get("condition") or "")
        for edge in document["edges"]
        if str(edge.get("condition") or "")
    }
    assert conditions, "编译出的图里一条条件边都没有，分支全在代码里"
    assert any("approved" in item for item in conditions)


def test_compiled_graph_has_no_unknown_condition() -> None:
    """条件取值都落在源节点声明的 routes 里；对不上的值要能报出来。"""
    from app import state_guard

    with TestClient(app) as client:
        document = _compiled_document(client)
    issues = state_contract.check(document, state_guard.declarations_map())
    unknown = [item for item in issues if item.code == state_contract.EDGE_CONDITION_UNKNOWN]
    assert not unknown, unknown


def test_template_view_and_compiled_view_disagree_on_purpose() -> None:
    """同一份模板：模板层「分支未导出」，编译后「分支已导出」——两者不是一回事。"""
    from app import state_guard

    with TestClient(app) as client:
        document = _compiled_document(client)
    compiled_issues = state_contract.check(document, state_guard.declarations_map())
    compiled_route = [item for item in compiled_issues if item.code == state_contract.ROUTE_NOT_EXPORTED]
    # 编译后的图对 gate 节点已经有 approved/rejected 出边，所以它不该再被判「没导出」
    gate_uids = {
        str(node["uid"])
        for node in document["nodes"]
        if str(node.get("role_key") or "") == ""
        and any(
            str(edge.get("from")) == str(node["uid"])
            and "approved" in str(edge.get("condition") or "")
            for edge in document["edges"]
        )
    }
    assert gate_uids, "编译后的图里找不到门节点"
    assert not [item for item in compiled_route if item.node_uid in gate_uids]
