"""编排图编译（ORCH-02）：按类型成图、按章节拆分、幂等、坐标稳定、守卫与状态边界。"""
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
    """三个章节、三条任务：默认压成一个「开发」节点，按章节拆就是三个。"""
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


def by_type(client: TestClient, plan_id: str) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for item in nodes_of(client, plan_id):
        grouped.setdefault(item["type_key"], []).append(item)
    return grouped


def test_compile_builds_one_node_per_type() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "按类型成图")
        seed_tasks(plan_id)

        compiled = client.post(f"/api/plans/{plan_id}/compile", json={})
        assert compiled.status_code == 200, compiled.text
        result = compiled.json()
        assert result["plan_id"] == plan_id
        assert result["group_by"] == "type"
        # 全部任务压在一个「开发」节点下：节点不再按模块划分膨胀
        assert result["nodes"] == 6
        assert result["edges"] == 7

        grouped = by_type(client, plan_id)
        assert [item["name"] for item in grouped["exec.dev"]] == ["开发"]
        assert [item["name"] for item in grouped["judge.sqa"]] == ["校验"]
        assert [item["name"] for item in grouped["judge.senior"]] == ["复核"]
        assert [item["name"] for item in grouped["human.gate"]] == ["验收门"]
        assert [item["name"] for item in grouped["entry.start"]] == ["开始"]
        assert [item["name"] for item in grouped["entry.end"]] == ["结束"]
        # 每条节点都从节点类型来：类型没了才轮得到名字
        assert set(grouped) == {
            "entry.start",
            "exec.dev",
            "judge.sqa",
            "judge.senior",
            "human.gate",
            "entry.end",
        }

        dev = grouped["exec.dev"][0]["node_uid"]
        qa = grouped["judge.sqa"][0]["node_uid"]
        guard = grouped["judge.senior"][0]["node_uid"]
        gate = grouped["human.gate"][0]["node_uid"]
        start = grouped["entry.start"][0]["node_uid"]
        end = grouped["entry.end"][0]["node_uid"]

        edges = edges_of(client, plan_id)
        assert [
            (edge["from_node"], edge["to_node"], edge["kind"], edge["label"], edge["condition"])
            for edge in edges
        ] == [
            (start, dev, "parallel", "并行", ""),
            (dev, qa, "flow", "交付", ""),
            (qa, guard, "flow", "校验", ""),
            (guard, gate, "flow", "裁决", ""),
            (gate, end, "approve", "通过", "gate == approved"),
            (gate, qa, "reject", "驳回", "gate == rejected"),
            (qa, dev, "rework", "返工", "verdict == block"),
        ]
        # 旧的 join 汇合边与第二套（判定 → 每条车道）回退边都不再生成
        assert result["kinds"]["join"] == 0
        assert result["kinds"]["rework"] == 1

        # 列 = 阶段：开始 0、开发 1、校验 2、复核 3、验收门 4、结束 5
        layout = positions(client, plan_id)
        assert [layout[uid][0] for uid in (start, dev, qa, guard, gate, end)] == [
            0.0,
            220.0,
            440.0,
            660.0,
            880.0,
            1100.0,
        ]
        assert all(layout[uid][1] == 0.0 for uid in (start, dev, qa, guard, gate, end))

        counts: dict[str, int] = {}
        for edge in edges:
            counts[edge["kind"]] = counts.get(edge["kind"], 0) + 1
        assert {kind: value for kind, value in result["kinds"].items() if value} == counts
        assert result["edges"] == len(edges)


def test_compile_group_by_section_splits_dev_nodes() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "按章节拆分")
        seed_tasks(plan_id)

        compiled = client.post(f"/api/plans/{plan_id}/compile", json={"group_by": "section"})
        assert compiled.status_code == 200, compiled.text
        result = compiled.json()
        assert result["group_by"] == "section"

        devs = [item["name"] for item in by_type(client, plan_id)["exec.dev"]]
        assert len(devs) == 3
        assert all(name.startswith("开发 · ") for name in devs)
        # 3 个开发节点 → 3 * 3 + 4 = 13 条边
        assert result["edges"] == 13
        assert result["kinds"]["parallel"] == 3
        assert result["kinds"]["flow"] == 5
        assert result["kinds"]["rework"] == 3
        assert result["kinds"]["join"] == 0

        # 口径记在计划上：下次不带参数编译仍按章节
        again = client.post(f"/api/plans/{plan_id}/compile", json={"force": True})
        assert again.status_code == 200, again.text
        assert again.json()["group_by"] == "section"
        assert again.json()["nodes"] == result["nodes"]


def test_compile_rejects_unknown_group_by() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "非法口径")
        rejected = client.post(f"/api/plans/{plan_id}/compile", json={"group_by": "module"})
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["detail"]["code"] == "invalid_group_by"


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
        assert [before[uid] for uid in ("N2", "N3", "N4", "N5", "N6")] == [
            (220.0, 0.0),
            (440.0, 0.0),
            (660.0, 0.0),
            (880.0, 0.0),
            (1100.0, 0.0),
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


def test_compile_retires_hand_added_duplicate_stage_nodes() -> None:
    """手工加过第二个 QA 门或旧 Merge：force 编译时退休没挂任务的，任务不丢。"""
    with TestClient(app) as client:
        plan_id = make_plan(client, "退休旧节点")
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

        extra = client.post(
            f"/api/plans/{plan_id}/nodes",
            json={"name": "Merge", "type_key": "control.merger"},
        )
        assert extra.status_code == 201, extra.text
        extra_uid = extra.json()["node_uid"]

        recompiled = client.post(f"/api/plans/{plan_id}/compile", json={"force": True})
        assert recompiled.status_code == 200, recompiled.text
        assert extra_uid not in {item["node_uid"] for item in nodes_of(client, plan_id)}


def test_compile_never_overwrites_dragged_position() -> None:
    with TestClient(app) as client:
        plan_id = make_plan(client, "拖动过的坐标")
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).status_code == 200

        lane = client.post(
            f"/api/plans/{plan_id}/nodes",
            json={"name": "自建开发节点", "type_key": "exec.dev", "role_key": "dev", "x": 777.0, "y": 555.0},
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
        guard = next(edge["from_node"] for edge in edges if edge["kind"] == "reject")
        gate = next(edge["from_node"] for edge in edges if edge["kind"] == "approve")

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
            json={"from_node": lane, "to_node": guard, "kind": "flow", "label": "FAST"},
        )
        assert added.status_code == 201, added.text
        assert added.json() == {
            "from_node": lane,
            "to_node": guard,
            "kind": "flow",
            "label": "FAST",
            "condition": "",
            "order_index": added.json()["order_index"],
        }
        assert len(edges_of(client, plan_id)) == len(edges) + 1

        removed = client.delete(
            f"/api/plans/{plan_id}/edges",
            params={"from": lane, "to": guard, "kind": "flow"},
        )
        assert removed.status_code == 200, removed.text
        assert removed.json() == {"removed": 1}
        assert len(edges_of(client, plan_id)) == len(edges)


def test_compile_on_plan_without_tasks_builds_type_skeleton() -> None:
    """还没生成任务的草稿也要有一张能看的图：每种类型一个节点，链路照样通。"""
    with TestClient(app) as client:
        plan_id = make_plan(client, "空计划骨架")
        assert edges_of(client, plan_id) == []

        compiled = client.post(f"/api/plans/{plan_id}/compile", json={"force": True})
        assert compiled.status_code == 200, compiled.text
        body = compiled.json()
        assert body["nodes"] == 6
        assert body["edges"] == 7
        assert body["kinds"]["parallel"] == 1
        assert body["kinds"]["approve"] == 1
        assert body["kinds"]["reject"] == 1
        assert [item["name"] for item in by_type(client, plan_id)["exec.dev"]] == ["开发"]
        # 编译出来的边是托管的：删掉后下一次编译会补回来
        assert client.delete(
            f"/api/plans/{plan_id}/edges", params={"from": "N1", "to": "N2"}
        ).json() == {"removed": 1}
        assert client.post(f"/api/plans/{plan_id}/compile", json={}).json()["edges"] == 7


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
