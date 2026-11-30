"""编排图编译（ORCH-02）：扇出/汇合/回退形状、幂等、坐标稳定、守卫与状态边界。"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.db.base import session_scope
from app.db.models import Plan, PlanEdge, PlanTask
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(
    encoding="utf-8"
)

TASK_TITLES = ["梳理目标与范围", "建立会话模型", "实现检索与知识库"]


def make_plan(client: TestClient, name: str = "图编译样例") -> str:
    created = client.post(
        "/api/plans",
        json={"product_name": name, "source_type": "text", "design_text": DESIGN},
    )
    assert created.status_code == 201, created.text
    return created.json()["plan"]["id"]


def seed_tasks(plan_id: str) -> None:
    """三个章节、三条任务，正好对应三条车道。"""
    from app.engine.planner import extract_sections, normalize_node_key

    sections = extract_sections(DESIGN)
    with session_scope() as session:
        for index, title in enumerate(TASK_TITLES):
            session.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=f"T{index + 1}",
                    title=title,
                    description=(
                        "依据设计章节完成实现、边界处理与自测，产出可运行代码并保证"
                        "与上下游接口一致，失败路径有明确提示。"
                    ),
                    deps_json=[f"T{index}"] if index else [],
                    design_section=sections[index]["title"],
                    acceptance_json=["主流程有单元测试覆盖", "验收命令退出码为 0"],
                    role_key="dev",
                    node_key=normalize_node_key(None, "dev"),
                    effort="M",
                    priority="P1",
                    order_index=index,
                )
            )


def edges_of(client: TestClient, plan_id: str) -> list[dict]:
    response = client.get(f"/api/plans/{plan_id}/edges")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["plan_id"] == plan_id
    assert body["total"] == len(body["items"])
    return body["items"]


def nodes_of(client: TestClient, plan_id: str) -> list[dict]:
    response = client.get(f"/api/plans/{plan_id}/nodes")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def positions(client: TestClient, plan_id: str) -> dict[str, tuple[float, float]]:
    return {item["node_uid"]: (item["x"], item["y"]) for item in nodes_of(client, plan_id)}


def test_compile_builds_parallel_graph_with_join_and_rework() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "并行图形状")
        seed_tasks(plan_id)

        compiled = client.post(f"/api/plans/{plan_id}/compile", json={})
        assert compiled.status_code == 200, compiled.text
        result = compiled.json()
        assert result["plan_id"] == plan_id

        nodes = nodes_of(client, plan_id)
        lanes = [item for item in nodes if item["type_key"] == "exec.dev"]
        qa_gates = [item for item in nodes if item["type_key"] == "judge.sqa"]
        assert len(lanes) >= 2, "三条任务应该编译出至少两条车道，不能被串成一条线"
        assert len(qa_gates) == len(lanes), "每条车道要有自己的 QA 门（异构模型防御的落点）"
        lane_uids = {item["node_uid"] for item in lanes}
        qa_uids = {item["node_uid"] for item in qa_gates}
        # 5 个骨架节点 + 每车道 车道节点 + QA 门
        assert result["nodes"] == 5 + 2 * len(lanes)

        edges = edges_of(client, plan_id)
        expected_kinds = {
            "parallel": len(lanes),
            "flow": len(lanes) + 2,
            "join": len(lanes),
            "approve": 1,
            "rework": 2 * len(lanes),
            "reject": 1,
        }
        assert result["edges"] == sum(expected_kinds.values())

        parallel = [edge for edge in edges if edge["kind"] == "parallel"]
        assert len(parallel) >= 2
        assert {edge["to_node"] for edge in parallel} == lane_uids
        assert all(edge["label"] == "FAN-OUT" for edge in parallel)

        joins = [edge for edge in edges if edge["kind"] == "join"]
        assert {edge["from_node"] for edge in joins} == qa_uids
        assert len(joins) == len(lanes)

        # 返工有两条来源：车道 QA 打回自己那条车道，交叉判定打回所有车道
        rework = [edge for edge in edges if edge["kind"] == "rework"]
        assert {edge["to_node"] for edge in rework} == lane_uids
        assert len(rework) == 2 * len(lanes)
        assert {edge["condition"] for edge in rework} == {"verdict == block"}

        approve = [edge for edge in edges if edge["kind"] == "approve"]
        assert [edge["condition"] for edge in approve] == ["gate == approved"]
        reject = [edge for edge in edges if edge["kind"] == "reject"]
        assert len(reject) == 1
        assert reject[0]["condition"] == "gate == rejected"

        # 列 = 拓扑深度：Start 0、车道 1、QA 2、Merge 3、判定 4、人审 5、End 6
        layout = positions(client, plan_id)
        assert layout[approve[0]["from_node"]][0] == 1100.0
        assert layout[approve[0]["to_node"]][0] == 1320.0

        counts: dict[str, int] = {}
        for edge in edges:
            counts[edge["kind"]] = counts.get(edge["kind"], 0) + 1
        assert {kind: value for kind, value in result["kinds"].items() if value} == counts
        assert result["edges"] == len(edges)


def test_compile_is_idempotent_and_keeps_layout_stable() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "幂等与坐标")
        seed_tasks(plan_id)

        first = client.post(f"/api/plans/{plan_id}/compile", json={})
        assert first.status_code == 200, first.text
        before = positions(client, plan_id)
        assert before, "编译后节点必须带坐标"
        assert all(x is not None and y is not None for x, y in before.values())
        assert before["N1"] == (0.0, 0.0)
        assert [before[uid] for uid in ("N2", "N3", "N4")] == [
            (220.0, 0.0),
            (220.0, 96.0),
            (220.0, 192.0),
        ]

        second = client.post(f"/api/plans/{plan_id}/compile", json={"force": True})
        assert second.status_code == 200, second.text
        assert second.json()["nodes"] == first.json()["nodes"]
        assert second.json()["edges"] == first.json()["edges"]
        assert positions(client, plan_id) == before

        with session_scope() as session:
            assert (
                session.query(PlanEdge).filter(PlanEdge.plan_id == plan_id).count()
                == first.json()["edges"]
            )


def test_compile_never_overwrites_dragged_position() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "拖动过的坐标")
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

        lane = client.post(
            f"/api/plans/{plan_id}/nodes",
            json={"name": "实现车道", "type_key": "exec.dev", "role_key": "dev", "x": 777.0, "y": 555.0},
        )
        assert lane.status_code == 201, lane.text
        lane_uid = lane.json()["node_uid"]
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200
        moved = positions(client, plan_id)
        assert moved[lane_uid] == (777.0, 555.0)


def test_manual_edge_crud_and_guards() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "手加边守卫")
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

        edges = edges_of(client, plan_id)
        start = next(edge["from_node"] for edge in edges if edge["kind"] == "parallel")
        lane = next(edge["to_node"] for edge in edges if edge["kind"] == "parallel")
        merge = next(edge["to_node"] for edge in edges if edge["kind"] == "join")
        gate = next(edge["from_node"] for edge in edges if edge["kind"] == "approve")
        judge = next(edge["from_node"] for edge in edges if edge["kind"] == "reject")

        unknown_kind = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": start, "to_node": lane, "kind": "teleport"},
        )
        assert unknown_kind.status_code == 400, unknown_kind.text
        assert unknown_kind.json()["detail"]["code"] == "invalid_edge_kind"

        ghost = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": "N99", "to_node": lane, "kind": "flow"},
        )
        assert ghost.status_code == 400, ghost.text
        assert ghost.json()["detail"]["code"] == "unknown_node"

        self_loop = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": start, "to_node": start, "kind": "flow"},
        )
        assert self_loop.status_code == 400, self_loop.text
        assert "self-loop" in self_loop.json()["detail"]["message"]

        duplicate = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": start, "to_node": lane, "kind": "parallel"},
        )
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["detail"]["code"] == "edge_exists"

        cycle = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": gate, "to_node": start, "kind": "flow"},
        )
        assert cycle.status_code == 400, cycle.text
        assert "cycle" in cycle.json()["detail"]["message"]

        # 绕过接口塞一条回边，编译必须自己拦下来，且失败不能留下半张图
        node_total = len(nodes_of(client, plan_id))
        with session_scope() as session:
            session.add(
                PlanEdge(
                    plan_id=plan_id,
                    from_node=gate,
                    to_node=start,
                    kind="flow",
                    label="LOOP",
                    condition="",
                    order_index=99,
                )
            )
        blocked = client.post(f"/api/plans/{plan_id}/compile", json={})
        assert blocked.status_code == 400, blocked.text
        assert blocked.json()["detail"]["code"] == "graph_invalid"
        assert len(nodes_of(client, plan_id)) == node_total
        with session_scope() as session:
            session.query(PlanEdge).filter(
                PlanEdge.plan_id == plan_id, PlanEdge.label == "LOOP"
            ).delete(synchronize_session=False)

        added = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": lane, "to_node": judge, "kind": "flow", "label": "FAST"},
        )
        assert added.status_code == 201, added.text
        assert added.json() == {
            "from_node": lane,
            "to_node": judge,
            "kind": "flow",
            "label": "FAST",
            "condition": "",
            "order_index": added.json()["order_index"],
        }
        assert len(edges_of(client, plan_id)) == len(edges) + 1

        removed = client.delete(
            f"/api/plans/{plan_id}/edges",
            params={"from": lane, "to": judge, "kind": "flow"},
        )
        assert removed.status_code == 200, removed.text
        assert removed.json() == {"removed": 1}
        assert len(edges_of(client, plan_id)) == len(edges)
        assert merge in {item["node_uid"] for item in nodes_of(client, plan_id)}


def test_compile_on_plan_without_tasks_builds_skeleton() -> None:
    """还没生成任务的草稿也要有一张能看的图：只有骨架，没有扇出。"""
    with TestClient(app) as client:
        plan_id = make_plan(client, "空计划骨架")
        assert edges_of(client, plan_id) == []

        compiled = client.post(f"/api/plans/{plan_id}/compile", json={"force": True})
        assert compiled.status_code == 200, compiled.text
        body = compiled.json()
        assert body["nodes"] == 5
        assert body["edges"] == 4
        assert body["kinds"]["parallel"] == 0
        assert body["kinds"]["approve"] == 1
        assert body["kinds"]["reject"] == 1
        assert client.delete(
            f"/api/plans/{plan_id}/edges", params={"from": "N1", "to": "N2"}
        ).json() == {"removed": 0}


def test_committed_plan_cannot_compile_or_edit_edges() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "已提交计划")
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200
        with session_scope() as session:
            session.get(Plan, plan_id).status = "committed"

        compiled = client.post(f"/api/plans/{plan_id}/compile", json={"force": True})
        assert compiled.status_code == 409, compiled.text
        assert compiled.json()["detail"]["code"] == "plan_locked"

        edges = edges_of(client, plan_id)
        assert edges, "已提交计划的图仍然要能读"
        rejected = client.post(
            f"/api/plans/{plan_id}/edges",
            json={"from_node": edges[0]["from_node"], "to_node": edges[0]["to_node"], "kind": "flow"},
        )
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["detail"]["code"] == "plan_locked"
