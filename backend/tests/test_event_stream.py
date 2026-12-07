"""统一事件流：一个信封、一个订阅入口、先落盘再推、可回放（D5 ｜ ADR-0010）。

覆盖四件事：

1. plan 主体的事件真落盘（jsonl），两次回放逐字一致；
2. 按游标续传只补 ``seq > since``，遇终态事件即收尾，不需要等超时；
3. run 侧 token 的规矩：实时帧不落库、摘要块落库且顺序在前；
4. ``AM_TOKEN_EVENTS=off`` 能关掉摘要。
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Node, Plan, Run, Workflow, new_run_id
from app.engine import stream
from app.engine.events import (
    TOKEN_SUMMARY_CHARS,
    emit,
    emit_token,
    load_events,
    reset_seq_cache,
)
from app.engine.templates import instantiate_nodes, seed_defaults, workflow_definition
from app.main import app


def _new_plan() -> str:
    init_db()
    plan_id = new_run_id()
    with session_scope() as s:
        s.add(Plan(id=plan_id, product_name="事件流测试"))
    return plan_id


def _new_run() -> str:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="事件流测试"))
    instantiate_nodes(run_id, workflow_definition("sdlc_v1"))
    return run_id


def _first_node_id(run_id: str) -> int:
    with session_scope() as s:
        return (
            s.query(Node.id).filter(Node.run_id == run_id)
            .order_by(Node.order_index.asc()).first()[0]
        )


def test_plan_stream_is_persisted_and_replays_identically() -> None:
    plan_id = _new_plan()
    try:
        stream.append_sync("plan", plan_id, "plan_token", {"text": "第一段"})
        stream.append_sync("plan", plan_id, "plan_token", {"text": "第二段"})
        stream.append_sync("plan", plan_id, "plan_generated", {"plan_id": plan_id})

        path = stream.plan_log_path(plan_id)
        assert path.is_file(), "plan 事件必须先落盘再推"
        assert [row["seq"] for row in stream.read("plan", plan_id)] == [1, 2, 3]

        # 回放不依赖内存态：重新读一次盘，逐字一致
        first = stream.read("plan", plan_id)
        second = stream.read("plan", plan_id)
        assert first == second
        assert [event["type"] for event in first] == [
            "plan_token", "plan_token", "plan_generated",
        ]
    finally:
        stream.plan_log_path(plan_id).unlink(missing_ok=True)


def test_sse_resumes_from_cursor_and_stops_at_terminal() -> None:
    plan_id = _new_plan()
    try:
        stream.append_sync("plan", plan_id, "plan_token", {"text": "a"})
        stream.append_sync("plan", plan_id, "plan_token", {"text": "b"})
        stream.append_sync("plan", plan_id, "plan_generated", {"plan_id": plan_id})
        with TestClient(app) as client:
            with client.stream("GET", f"/api/streams/plan/{plan_id}?since=1") as response:
                assert response.status_code == 200
                body = "".join(response.iter_text())
            # 只补 seq>1 的，且到终态就收尾（不需要超时兜底）
            assert "id: 1" not in body
            assert body.count("id: 2") == 1
            assert body.count("id: 3") == 1
            assert "event: plan_generated" in body

            history = client.get(f"/api/streams/plan/{plan_id}/history").json()
            assert [item["seq"] for item in history["items"]] == [1, 2, 3]
            assert history["subject"] == "plan"
    finally:
        stream.plan_log_path(plan_id).unlink(missing_ok=True)


def test_unknown_subject_is_rejected() -> None:
    with TestClient(app) as client:
        assert client.get("/api/streams/whatever/x/history").status_code == 404
        assert client.get("/api/streams/run/run_not_exist/history").status_code == 404


def test_run_stream_history_reads_the_same_envelope() -> None:
    run_id = _new_run()
    reset_seq_cache(run_id)
    asyncio.run(emit(run_id, "run_created", None, {"idea": "x"}))
    asyncio.run(emit(run_id, "run_finished", None, {"status": "done"}))
    with TestClient(app) as client:
        items = client.get(f"/api/streams/run/{run_id}/history").json()["items"]
    assert [item["type"] for item in items] == ["run_created", "run_finished"]
    assert all(set(item) == {"seq", "type", "node_id", "ts", "payload"} for item in items)


def test_token_frames_stay_in_memory_and_summary_is_persisted() -> None:
    run_id = _new_run()
    node_id = _first_node_id(run_id)
    reset_seq_cache(run_id)

    chunk = "x" * 100
    for _ in range(5):
        emit_token(run_id, node_id, chunk)
    asyncio.run(emit(run_id, "node_finished", node_id, {"status": "done"}))

    events = load_events(run_id)
    types = [event["type"] for event in events]
    assert "node_token" not in types, "实时 token 帧不能进 events 表"
    # 500 字符 > 400 阈值：第 4 段到阈值时落一块（final=False），余量在 node_finished 前收尾
    summaries = [event for event in events if event["type"] == "node_token_summary"]
    assert len(summaries) == 2
    assert all(event["node_id"] == node_id for event in summaries)
    assert sum(event["payload"]["chars"] for event in summaries) == 5 * len(chunk)
    assert "".join(event["payload"]["text"] for event in summaries) == chunk * 5
    assert summaries[0]["payload"]["final"] is False
    assert summaries[-1]["payload"]["final"] is True
    assert types.index("node_token_summary") < types.index("node_finished")

    # 整场回放两次一致（不依赖内存缓冲）
    assert load_events(run_id) == load_events(run_id)


def test_token_summary_flushes_when_run_ends() -> None:
    run_id = _new_run()
    node_id = _first_node_id(run_id)
    reset_seq_cache(run_id)

    emit_token(run_id, node_id, "y" * (TOKEN_SUMMARY_CHARS - 1))
    asyncio.run(emit(run_id, "run_finished", None, {"status": "done"}))
    types = [event["type"] for event in load_events(run_id)]
    assert "node_token_summary" in types


def test_token_summary_can_be_switched_off(monkeypatch) -> None:
    monkeypatch.setenv("AM_TOKEN_EVENTS", "off")
    run_id = _new_run()
    node_id = _first_node_id(run_id)
    reset_seq_cache(run_id)

    for _ in range(5):
        emit_token(run_id, node_id, "z" * 100)
    asyncio.run(emit(run_id, "node_finished", node_id, {"status": "done"}))
    assert "node_token_summary" not in [event["type"] for event in load_events(run_id)]


def test_sse_frame_without_seq_has_no_id_line() -> None:
    frame = stream.sse_format({"seq": None, "type": "node_token", "payload": {"text": "a"}})
    assert frame.startswith("event: node_token")
    assert "id:" not in frame


def test_second_channel_is_gone() -> None:
    import app.engine  # noqa: F401 - 只为确认包内没有那个模块

    assert not hasattr(__import__("app.engine", fromlist=["plan_bus"]), "plan_bus")
