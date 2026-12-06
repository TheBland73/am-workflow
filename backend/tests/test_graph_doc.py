"""图的唯一真相（P0-4）：document 与两张投影表的差分对账。

这里不测「图长什么样」（那是 `test_plan_graph.py` / `test_plan_compile.py` 的事），只测
`docs/adr/0007-图的唯一真相.md` 的六条判据里能落到单测的部分：

- 投影能从真相重建（删表后物化回来，字段逐个相等）；
- 指纹稳定且敏感；
- document 不合法时拒绝写；
- `GRAPH_DOC=rows` 时两表仍是真相（document 只做镜像，不物化）。
"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.base import session_scope
from app.db.models import Plan, PlanEdge, PlanGraph, PlanNode, PlanTask
from app.graph import document as graph_doc
from app.graph.document import GraphDocError
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(
    encoding="utf-8"
)


@pytest.fixture()
def client() -> Iterator[TestClient]:
    """带 lifespan 的客户端：建库、装配内核都在 startup 里，进出必须成对。"""
    with TestClient(app) as opened:
        yield opened


def compiled_plan(client: TestClient, name: str = "图唯一真相样例") -> str:
    """建计划 → 塞两条任务 → 编译。返回 plan_id。"""
    created = client.post(
        "/api/plans",
        json={"product_name": name, "source_type": "text", "design_text": DESIGN},
    )
    assert created.status_code == 201, created.text
    plan_id = created.json()["plan"]["id"]
    _seed_tasks(plan_id)
    compiled = client.post(f"/api/plans/{plan_id}/compile", json={})
    assert compiled.status_code == 200, compiled.text
    return plan_id


def _seed_tasks(plan_id: str) -> None:
    from app.engine.planner import normalize_node_key

    with session_scope() as session:
        for index, title in enumerate(["梳理目标与范围", "建立会话模型"]):
            session.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=f"T{index + 1}",
                    title=title,
                    description="实现主体逻辑并自测。",
                    deps_json=[f"T{index}"] if index else [],
                    design_section=f"{index + 1} 章节{index + 1}",
                    acceptance_json=["退出码为 0"],
                    role_key="dev",
                    node_key=normalize_node_key(None, "dev"),
                    order_index=index,
                )
            )


def rows_of(plan_id: str) -> tuple[list[tuple], list[tuple]]:
    """两张投影表的业务字段快照（不含自增 id — 物化会重建行）。"""
    with session_scope() as session:
        nodes = (
            session.query(PlanNode)
            .filter(PlanNode.plan_id == plan_id)
            .order_by(PlanNode.order_index, PlanNode.node_uid)
            .all()
        )
        edges = (
            session.query(PlanEdge)
            .filter(PlanEdge.plan_id == plan_id)
            .order_by(PlanEdge.order_index, PlanEdge.from_node, PlanEdge.to_node)
            .all()
        )
        node_rows = [
            (
                node.node_uid,
                node.name,
                node.type_key,
                node.role_key or "",
                node.order_index,
                node.x,
                node.y,
            )
            for node in nodes
        ]
        edge_rows = [
            (
                edge.from_node,
                edge.to_node,
                edge.kind,
                edge.label or "",
                edge.condition or "",
                edge.managed,
                edge.order_index,
            )
            for edge in edges
        ]
        return node_rows, edge_rows


def test_document_roundtrips_projection(client: TestClient) -> None:
    plan_id = compiled_plan(client)
    node_rows, edge_rows = rows_of(plan_id)

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        document = graph_doc.load_document(session, plan)

    assert [node["uid"] for node in document["nodes"]] == [row[0] for row in node_rows]
    assert [(edge["from"], edge["to"], edge["kind"]) for edge in document["edges"]] == [
        (row[0], row[1], row[2]) for row in edge_rows
    ]
    # 坐标进 document 的 layout，重建时原样回到 x/y 列
    assert document["layout"]
    assert all(len(point) == 2 for point in document["layout"].values())


def test_materialize_after_wipe_rebuilds_same_rows(client: TestClient) -> None:
    """判据 2：投影可以从真相重建——删掉全部行，物化一次就回来。"""
    plan_id = compiled_plan(client)
    before = rows_of(plan_id)

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        document = graph_doc.load_document(session, plan)
        session.query(PlanEdge).filter(PlanEdge.plan_id == plan_id).delete(
            synchronize_session=False
        )
        session.query(PlanNode).filter(PlanNode.plan_id == plan_id).delete(
            synchronize_session=False
        )
    assert rows_of(plan_id) == ([], [])

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        graph_doc.save_document(session, plan, document)

    assert rows_of(plan_id) == before


def test_fingerprint_is_stable_and_sensitive() -> None:
    document = {
        "nodes": [
            {"uid": "N1", "name": "开始", "type_key": "entry.start", "order_index": 0},
            {"uid": "N2", "name": "开发", "type_key": "agent.task", "order_index": 1},
        ],
        "edges": [{"from": "N1", "to": "N2", "kind": "flow", "order_index": 0}],
    }
    first = graph_doc.fingerprint(document)
    assert first == graph_doc.fingerprint({**document})
    # 字段顺序、空白都不影响
    reordered = {"edges": document["edges"], "nodes": document["nodes"]}
    assert first == graph_doc.fingerprint(reordered)

    renamed = {
        **document,
        "nodes": [document["nodes"][0], {**document["nodes"][1], "name": "开发（改）"}],
    }
    assert graph_doc.fingerprint(renamed) != first


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (
            {
                "nodes": [{"uid": "N1"}],
                "edges": [{"from": "N1", "to": "N9", "kind": "flow"}],
            },
            "不存在的节点",
        ),
        (
            {"nodes": [{"uid": "N1"}, {"uid": "N1"}], "edges": []},
            "uid 重复",
        ),
        (
            {
                "nodes": [{"uid": "N1"}, {"uid": "N2"}],
                "edges": [
                    {"from": "N1", "to": "N2", "kind": "flow"},
                    {"from": "N2", "to": "N1", "kind": "join"},
                ],
            },
            "成环",
        ),
        (
            {"nodes": [{"uid": "N1"}], "edges": [{"from": "N1", "to": "N1", "kind": "flow"}]},
            "自环",
        ),
        (
            {
                "nodes": [{"uid": "N1"}, {"uid": "N2"}],
                "edges": [{"from": "N1", "to": "N2", "kind": "teleport"}],
            },
            "未知的边类型",
        ),
    ],
)
def test_validate_rejects_broken_documents(document: dict, message: str) -> None:
    with pytest.raises(GraphDocError, match=message):
        graph_doc.validate(graph_doc.normalize(document))


def test_back_edges_may_cycle() -> None:
    """rework / reject 天生带回环，它们不参与分层，不该被拦。"""
    document = graph_doc.normalize(
        {
            "nodes": [{"uid": "N1"}, {"uid": "N2"}],
            "edges": [
                {"from": "N1", "to": "N2", "kind": "flow"},
                {"from": "N2", "to": "N1", "kind": "rework"},
            ],
        }
    )
    graph_doc.validate(document)  # 不抛就算过


def test_mode_defaults_to_doc_and_rejects_unknown(monkeypatch) -> None:
    monkeypatch.delenv(graph_doc.MODE_ENV, raising=False)
    assert graph_doc.mode() == graph_doc.MODE_DOC
    assert graph_doc.mode({"GRAPH_DOC": "rows"}) == graph_doc.MODE_ROWS
    with pytest.raises(GraphDocError, match="不是已注册的图真相模式"):
        graph_doc.mode({"GRAPH_DOC": "file"})


def test_load_document_migrates_once(client: TestClient, monkeypatch) -> None:
    plan_id = compiled_plan(client)
    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        first = graph_doc.load_document(session, plan)
        second = graph_doc.load_document(session, plan)
        stored = session.get(PlanGraph, plan_id)
    assert graph_doc.fingerprint(first) == graph_doc.fingerprint(second)
    assert stored is not None
    assert stored.fingerprint == graph_doc.fingerprint(first)


def test_rows_mode_keeps_rows_as_truth(client: TestClient, monkeypatch) -> None:
    """回滚位：``GRAPH_DOC=rows`` 时 document 只是镜像，不许物化改投影。"""
    plan_id = compiled_plan(client)
    before = rows_of(plan_id)

    monkeypatch.setenv(graph_doc.MODE_ENV, graph_doc.MODE_ROWS)
    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        document = graph_doc.load_document(session, plan)
        touched = graph_doc.normalize(document)
        touched["nodes"][0]["name"] = "只改镜像里的名字"
        graph_doc.save_document(session, plan, touched)

    assert rows_of(plan_id) == before


def assert_projection_matches(plan_id: str) -> None:
    """真相与它的投影逐字段相等——「投影 = 真相」的唯一机器判据。

    ``options``（编译选项/拖动记录）只活在真相里，行表装不下，比对时排除。
    """
    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        truth = graph_doc.load_document(session, plan)
        derived = graph_doc.normalize(graph_doc.from_rows(session, plan))
    rows_side = {key: value for key, value in truth.items() if key != "options"}
    derived.pop("options", None)  # 行表装不下 options，它不是投影的一部分
    assert rows_side == derived


def node_uids(client: TestClient, plan_id: str) -> list[str]:
    items = client.get(f"/api/plans/{plan_id}/nodes").json()["items"]
    return [item["node_uid"] for item in items]


def test_every_api_write_goes_through_the_document(client: TestClient) -> None:
    """S3 收口：加节点 / 改节点 / 加边 / 删边 / 存坐标都只经真相，投影逐字段跟着变。"""
    plan_id = compiled_plan(client)
    assert_projection_matches(plan_id)

    made = client.post(
        f"/api/plans/{plan_id}/nodes",
        json={"name": "手工节点", "type_key": "agent.task"},
    )
    assert made.status_code == 201, made.text
    new_uid = made.json()["node_uid"]
    assert_projection_matches(plan_id)

    patched = client.patch(
        f"/api/plans/{plan_id}/nodes/{new_uid}",
        json={"name": "改过的名字", "x": 12.5, "y": 340.0},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "改过的名字"
    assert_projection_matches(plan_id)

    first = node_uids(client, plan_id)[0]
    # 新节点没有任何出边，加一条指向它的 flow 边不可能成环
    edge = client.post(
        f"/api/plans/{plan_id}/edges",
        json={"from_node": first, "to_node": new_uid, "kind": "flow"},
    )
    assert edge.status_code == 201, edge.text
    assert_projection_matches(plan_id)

    removed = client.delete(
        f"/api/plans/{plan_id}/edges",
        params={"from": first, "to": new_uid, "kind": "flow"},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] == 1
    assert_projection_matches(plan_id)


def test_layout_writes_split_between_document_and_plan(client: TestClient) -> None:
    """节点坐标进真相（并记 dragged），任务坐标仍在 plans.layout_json，读侧合成。"""
    plan_id = compiled_plan(client)
    node_uid = node_uids(client, plan_id)[0]

    saved = client.patch(
        f"/api/plans/{plan_id}/layout",
        json={"positions": {node_uid: {"x": 1.5, "y": 2.5}, "T1": {"x": 9.0, "y": 9.0}}},
    )
    assert saved.status_code == 200, saved.text

    with session_scope() as session:
        plan = session.get(Plan, plan_id)
        assert plan is not None
        assert plan.layout_json == {"T1": {"x": 9.0, "y": 9.0}}
        document = graph_doc.load_document(session, plan)
    assert document["layout"][node_uid] == [1.5, 2.5]
    assert node_uid in document["options"]["dragged"]
    assert_projection_matches(plan_id)

    view = client.get(f"/api/plans/{plan_id}")
    assert view.status_code == 200, view.text
    layout = view.json()["plan"]["layout"]
    assert layout["T1"] == {"x": 9.0, "y": 9.0}
    assert layout[node_uid] == {"x": 1.5, "y": 2.5}
