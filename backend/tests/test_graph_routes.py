"""图上 routes 的判定（P1-3）：条件边决定下游跑不跑，代码里不再现算分支。"""

from __future__ import annotations

import json

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine import routes, snapshot
from app.engine.templates import seed_defaults


def _edge(src: str, dst: str, **condition) -> dict:
    body = {"from": src, "to": dst, "kind": "flow", "label": "", "condition": {}}
    if condition:
        body["condition"] = condition
    return body


DIAMOND = [
    _edge("gate", "done_node", verdict="approve"),
    _edge("gate", "dev", verdict="rework"),
    _edge("dev", "join"),
    _edge("done_node", "join"),
]


def _seed(nodes: list[tuple[str, list[str]]]) -> str:
    init_db()
    seed_defaults()
    run_id = new_run_id()
    with session_scope() as s:
        workflow = s.query(Workflow).order_by(Workflow.id).first()
        assert workflow is not None
        s.add(Run(id=run_id, workflow_id=workflow.id, status="running", idea_text="",
                  config_json={}))
        s.flush()
        for index, (key, deps) in enumerate(nodes):
            s.add(Node(run_id=run_id, node_key=key, type="AGENT", name=key, phase="p",
                       status="pending", deps_json=list(deps), config_json={},
                       order_index=index, wave=index + 1))
    return run_id


def test_condition_semantics() -> None:
    assert routes.matches({}, {"verdict": "approve"}) is True
    assert routes.matches({"verdict": "approve"}, {"verdict": " APPROVE "}) is True
    assert routes.matches({"verdict": "approve"}, {"verdict": "reject"}) is False
    assert routes.matches({"verdict": "approve", "status": "pass"},
                          {"verdict": "approve", "status": "fail"}) is False
    assert routes.matches({"verdict": "approve"},
                          {"verdict": "approve", "status": "pass"}) is True
    # 编译期注入的是字符串条件（plan_graph._shape() 的 "verdict == block"）
    assert routes.matches("verdict == approve", {"verdict": "approve"}) is True
    assert routes.matches("verdict == block", {"verdict": "approve"}) is False
    assert routes.matches("verdict == block and status == fail",
                          {"verdict": "block", "status": "fail"}) is True
    with pytest.raises(routes.RouteError):
        routes.matches("verdict != approve", {})


def test_targets_follow_condition_and_keep_order() -> None:
    edges = [_edge("gate", "a", verdict="approve"), _edge("gate", "b"),
             _edge("gate", "c", verdict="approve"), _edge("other", "d")]
    assert routes.targets(edges, "gate", {"verdict": "approve"}) == ["a", "b", "c"]
    assert routes.targets(edges, "gate", {"verdict": "reject"}) == ["b"]


def test_approve_skips_rework_branch() -> None:
    assert routes.plan_skips(DIAMOND, "gate", {"verdict": "approve"}) == ["dev"]
    # dev 被剪 → 它的条件出边全被剪 → join 只剩 done_node 一条入边还在等，不提前剪。


def test_rework_skips_main_branch_and_join_survives() -> None:
    skips = routes.plan_skips(DIAMOND, "gate", {"verdict": "rework"},
                              {"dev": "pending"})
    assert skips == ["done_node"]
    assert "join" not in skips  # done_node → join 是无条件边，主干 join 点不许被剪


def test_join_with_unconditional_incoming_edge_is_kept() -> None:
    edges = [_edge("gate", "a", verdict="approve"), _edge("gate", "join", verdict="approve"),
             _edge("a", "join")]
    assert routes.plan_skips(edges, "gate", {"verdict": "reject"},
                             {"a": "pending"}) == ["a"]  # a 被剪；join 有无条件入边 → 不动


def test_undecided_upstream_defers() -> None:
    edges = [_edge("gate", "a", verdict="approve"), _edge("other", "b", verdict="pass"),
             _edge("a", "b")]
    # b 的入边有一条来自还没跑的 a → 现在不剪；只有直属下游 a 被剪
    assert routes.plan_skips(edges, "gate", {"verdict": "reject"}) == ["a"]


def test_apply_marks_rows_skipped_and_emits() -> None:
    run_id = _seed([("gate", []), ("done_node", ["gate"]), ("dev", ["gate"]),
                    ("join", ["done_node", "dev"])])
    with session_scope() as s:
        row = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "gate").one()
        row.status = "done"
    hit = routes.apply(run_id, "gate", {"verdict": "approve"}, edges=DIAMOND)
    assert hit == ["dev"]

    with session_scope() as s:
        rows = {row.node_key: row.status
                for row in s.query(Node).filter(Node.run_id == run_id).all()}
    assert rows["dev"] == "skipped"
    assert rows["done_node"] == "pending"

    from app.engine import events

    kinds = [(item["type"], item["payload"].get("node_key"), item["payload"].get("skipped"))
             for item in events.load_events(run_id)]
    assert ("node_finished", "dev", True) in kinds


def test_apply_without_edges_is_noop() -> None:
    run_id = _seed([("gate", []), ("dev", ["gate"])])
    assert routes.apply(run_id, "gate", {"verdict": "approve"}, edges=[]) == []


def test_string_condition_edges_from_plan_compile() -> None:
    edges = [
        {"from": "gate", "to": "dev", "kind": "rework", "label": "返工",
         "condition": "verdict == rework"},
        {"from": "gate", "to": "done_node", "kind": "approve", "label": "通过",
         "condition": "verdict == approve"},
    ]
    assert routes.targets(edges, "gate", {"verdict": "rework"}) == ["dev"]
    assert routes.plan_skips(edges, "gate", {"verdict": "rework"}) == ["done_node"]


def test_apply_reads_edges_from_snapshot() -> None:
    run_id = _seed([("gate", []), ("done_node", ["gate"]), ("dev", ["gate"])])
    with session_scope() as s:
        snapshot.freeze(s, run_id)
    path = snapshot.snapshot_path(run_id)
    body = json.loads(path.read_text(encoding="utf-8"))
    body["edges"] = DIAMOND
    path.write_text(json.dumps(body), encoding="utf-8")

    assert routes.apply(run_id, "gate", {"verdict": "approve"}) == ["dev"]
