"""每节点成本（P1-4）：只读派生，逐项相加必须精确等于运行用量。

`GET /runs/{id}` 的 usage 原本只有总量；新增的 per_node 是把同一批
`node_attempts` 按节点切开，切完再加回去不能多也不能少，旧字段一个都不许变。
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, utcnow
from app.engine import cost
from app.engine.orchestrator import orchestrator
from app.engine.runners.common import _input_artifacts
from app.engine.templates import seed_defaults
from app.main import app
from app.meeting import store

IDEA = "给小团队做一个反馈收集工具"
_counter = iter(range(1, 1000))
OLD_USAGE_KEYS = {"tokens_in", "tokens_out", "total", "remaining", "budget"}


def _client(monkeypatch) -> TestClient:
    """起一个不调度执行器的 API 现场：只验读接口，不跑节点。"""
    init_db()
    seed_defaults()
    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)
    return TestClient(app)


def _create(client: TestClient) -> str:
    response = client.post("/api/runs", json={"idea": IDEA})
    assert response.status_code == 201, response.text
    return response.json()["run"]["id"]


def _nodes(run_id: str) -> list[Node]:
    with session_scope() as s:
        return (s.query(Node).filter(Node.run_id == run_id)
                .order_by(Node.order_index, Node.id).all())


def _spend(run_id: str, key: str, *, tokens_in: int, tokens_out: int,
           wall_ms: int = 0, finish_reason: str | None = None) -> None:
    """给某个节点记一条已结束的 attempt：token 就是 usage 的来源。"""
    start = utcnow()
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()
        s.add(NodeAttempt(node_id=node.id, attempt_no=1, status="done", started_at=start,
                          finished_at=start + timedelta(milliseconds=wall_ms),
                          tokens_in=tokens_in, tokens_out=tokens_out,
                          finish_reason=finish_reason))


def _seed_costs(run_id: str) -> None:
    """两个节点各花一笔，其中一个挂过确认点，另一个的会议里有人工干预。"""
    nodes = _nodes(run_id)
    first, second = nodes[0], nodes[1]
    _spend(run_id, first.node_key, tokens_in=1200, tokens_out=300, wall_ms=1500)
    _spend(run_id, second.node_key, tokens_in=800, tokens_out=100, wall_ms=500)
    with session_scope() as s:
        s.add(Gate(run_id=run_id, node_id=first.id, status="open", kind="manual"))
    meeting_id = store.create_meeting(run_id=run_id, node_id=second.id,
                                      node_key=second.node_key, protocol="review",
                                      charter={}, config={})
    store.queue_intervention(meeting_id, content="这里的验收标准再收紧一点")


def test_per_node_sums_exactly_to_the_run_total(monkeypatch) -> None:
    """逐节点相加等于 usage.used；确认点与人工干预按节点计数。"""
    client = _client(monkeypatch)
    run_id = _create(client)
    _seed_costs(run_id)

    rows = cost.per_node_usage(run_id)

    assert sum(row["tokens_in"] + row["tokens_out"] for row in rows) == 2400
    assert [row["node"] for row in rows] == [node.node_key for node in _nodes(run_id)]
    by_key = {row["node"]: row for row in rows}
    keys = [node.node_key for node in _nodes(run_id)]
    assert by_key[keys[0]]["gates"] == 1 and by_key[keys[1]]["gates"] == 0
    assert by_key[keys[1]]["interventions"] == 1 and by_key[keys[0]]["interventions"] == 0
    assert by_key[keys[0]]["wall_ms"] >= 1500
    assert set(by_key[keys[0]]) == {"node", "tokens_in", "tokens_out", "wall_ms",
                                    "gates", "interventions"}
    with session_scope() as s:
        total = sum(int(a.tokens_in or 0) + int(a.tokens_out or 0)
                    for a in s.query(NodeAttempt).join(Node, Node.id == NodeAttempt.node_id)
                    .filter(Node.run_id == run_id).all())
    assert total == 2400, "按节点切开再加回去必须与原总量一致"


def test_run_view_exposes_per_node_without_touching_old_fields(monkeypatch) -> None:
    """GET /runs/{id}：usage 里新增 per_node，原有字段与总量一个字都不改。"""
    client = _client(monkeypatch)
    run_id = _create(client)
    _seed_costs(run_id)

    body = client.get(f"/api/runs/{run_id}").json()
    usage = body["usage"]

    assert set(usage) >= OLD_USAGE_KEYS                 # 旧字段一个都没丢
    assert usage["tokens_in"] == 2000 and usage["tokens_out"] == 400
    assert usage["total"] == 2400
    assert usage["remaining"] + usage["tokens_in"] + usage["tokens_out"] == usage["budget"]
    per_node = usage["per_node"]
    assert isinstance(per_node, list) and len(per_node) == len(_nodes(run_id))
    assert sum(row["tokens_in"] + row["tokens_out"] for row in per_node) == usage["total"]
    for row in per_node:
        assert set(row) == {"node", "tokens_in", "tokens_out", "wall_ms",
                            "gates", "interventions"}


def test_a_missing_attribution_is_listed_not_rounded_away(monkeypatch) -> None:
    """底层冒出归集不到的调用时：差额单列一条「未归属」，合计仍精确相等。"""
    client = _client(monkeypatch)
    run_id = _create(client)
    _seed_costs(run_id)
    real = cost.run_usage
    monkeypatch.setattr(cost, "run_usage",
                        lambda rid: {"used": int(real(rid)["used"]) + 77,
                                     "remaining": 0})

    rows = cost.per_node_usage(run_id)
    summary = cost.cost_summary(run_id)

    assert rows[-1]["node"] == cost.UNATTRIBUTED
    assert rows[-1]["tokens_in"] == 77 and rows[-1]["tokens_out"] == 0
    assert sum(row["tokens_in"] + row["tokens_out"] for row in rows) == 2477
    assert "未归属" in summary


def test_the_summary_is_empty_until_something_was_spent(monkeypatch) -> None:
    """没有 token、没有确认点也没有干预：摘要返回空串，调用方据此跳过这段输入。"""
    client = _client(monkeypatch)
    run_id = _create(client)

    assert cost.cost_summary(run_id) == ""
    assert cost.per_node_usage(run_id) == [
        {"node": node.node_key, "tokens_in": 0, "tokens_out": 0, "wall_ms": 0,
         "gates": 0, "interventions": 0} for node in _nodes(run_id)]


def test_unknown_run_is_empty_not_an_error(monkeypatch) -> None:
    """查不到运行：返回空列表与空摘要，不抛异常。"""
    _client(monkeypatch)

    assert cost.per_node_usage(f"no-such-run-{next(_counter)}") == []
    assert cost.cost_summary(f"no-such-run-{next(_counter)}") == ""


def test_the_summary_reaches_the_agent_inputs(monkeypatch) -> None:
    """成本摘要在有花费时作为 cost_summary 文本输入进上下文；没花费就整段省略。"""
    client = _client(monkeypatch)
    empty_run = _create(client)
    assert _input_artifacts(empty_run, []) == []
    assert _input_artifacts(empty_run, [], inject=["cost_summary"]) == []

    run_id = _create(client)
    _seed_costs(run_id)
    injected = _input_artifacts(run_id, [])

    assert [label for label, _text in injected] == ["cost_summary"]
    assert injected[0][1].startswith("## 成本摘要")
    # 显式 inject 同一项不会重复注入
    assert _input_artifacts(run_id, [], inject=["cost_summary"]) == injected


@pytest.mark.parametrize("key", ["tokens_in", "tokens_out"])
def test_finish_reason_and_output_tokens_land_on_the_attempt(monkeypatch, key) -> None:
    """attempt 表能存输出量与停止原因：per_node 读的就是这两列。"""
    client = _client(monkeypatch)
    run_id = _create(client)
    node = _nodes(run_id)[0]
    _spend(run_id, node.node_key, tokens_in=10, tokens_out=20, finish_reason="length")

    with session_scope() as s:
        attempt = (s.query(NodeAttempt).filter(NodeAttempt.node_id == node.id)
                   .order_by(NodeAttempt.id.desc()).first())
        assert attempt.finish_reason == "length"
        assert int(getattr(attempt, key) or 0) == (10 if key == "tokens_in" else 20)
    rows = cost.per_node_usage(run_id)
    assert (rows[0]["tokens_in"], rows[0]["tokens_out"]) == (10, 20)
