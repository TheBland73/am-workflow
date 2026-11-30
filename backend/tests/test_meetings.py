"""组会域：建会、逐轮推进、确定性指标、人类介入、冻结、重说回滚、导出与交接。

这里不连真实模型：`_stream_once` 被替换成返回固定补丁的假实现，验证的仍然是
「补丁 → state → metrics → 落库 → 事件」这条真实链路。
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.artifacts.store import read_artifact
from app.db.base import session_scope
from app.db.models import Meeting, MeetingMessage, MeetingSnapshot, Run
from app.meetings import service
from app.main import app
from app.models.types import Usage


def _fake_model():
    return SimpleNamespace(id=None, model_name="mock-fast", display_name="Mock Fast",
                           context_window=8192, max_output_tokens=1024, provider=None)


def _fake_adapter():
    return SimpleNamespace(count_tokens_estimate=lambda messages: 12)


def _create(client: TestClient, **overrides) -> str:
    payload = {"idea": "做一个团队协作的看板产品，先做单人链路", "preset": "small"}
    payload.update(overrides)
    res = client.post("/api/meetings", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["meeting"]["id"]


def _use_stream(monkeypatch, texts: list[str]) -> list[str]:
    """把模型输出替换成给定文本序列（可只给一条，重复使用）。"""
    queue = list(texts)

    async def fake_stream(adapter, model, messages, params, on_delta):
        text = queue.pop(0) if len(queue) > 1 else queue[0]
        on_delta(text[:20])
        return text, Usage(input_tokens=11, output_tokens=7), 5

    monkeypatch.setattr(service, "_resolve_model", lambda participant: _fake_model())
    monkeypatch.setattr(service.pool, "adapter_for", lambda model: _fake_adapter())
    monkeypatch.setattr(service, "_stream_once", fake_stream)
    return queue


def _patch(**extra) -> str:
    payload = {
        "say": "## 主张\n\n先做主链路，把扩展点留到下一波。",
        "addresses": [],
        "decisions": [{"op": "add", "text": "第一波只做主链路", "rationale": "范围可控"}],
        "questions": [{"op": "open", "text": "第一波的验收证据怎么留？"}],
        "conflicts": [],
        "consensus": [],
        "changes": [{"kind": "scope", "summary": "范围收敛到主链路"}],
        "next_speaker": "discuss_con",
    }
    payload.update(extra)
    return json.dumps(payload, ensure_ascii=False)


def _turn(meeting_id: str, **kwargs) -> dict:
    return asyncio.run(service.run_turn(meeting_id, **kwargs))


def test_presets_and_create_follows_preset() -> None:
    with TestClient(app) as client:
        presets = client.get("/api/meeting-presets").json()["items"]
        keys = [item["key"] for item in presets]
        assert keys == ["pair", "small", "standard", "large", "custom"]
        small = next(item for item in presets if item["key"] == "small")
        assert small["roles"] == ["discuss_pro", "discuss_con", "discuss_mod"]

        data = client.post("/api/meetings", json={
            "idea": "做一个团队协作的看板产品", "preset": "small"}).json()
    meeting = data["meeting"]
    assert meeting["status"] == "draft"
    assert meeting["max_turns"] == small["max_turns"]
    assert meeting["budget_tokens"] == small["budget_tokens"]
    people = data["participants"]
    assert [p["role_key"] for p in people] == ["discuss_pro", "discuss_con", "discuss_mod"]
    assert [p["is_host"] for p in people] == [False, False, True]
    assert [p["seat"] for p in people] == [1, 2, 3]
    assert data["state"]["counters"] == {"D": 0, "Q": 0, "C": 0, "S": 0}


def test_create_rejects_duplicate_roles_and_two_hosts() -> None:
    with TestClient(app) as client:
        dup = client.post("/api/meetings", json={
            "idea": "x idea for meeting", "preset": "custom",
            "participants": [{"role_key": "discuss_pro"}, {"role_key": "discuss_pro"}]})
        assert dup.status_code == 400
        assert "重复" in dup.json()["detail"]
        hosts = client.post("/api/meetings", json={
            "idea": "x idea for meeting", "preset": "custom",
            "participants": [{"role_key": "discuss_mod"},
                             {"role_key": "discuss_mod", "is_host": True}]})
        assert hosts.status_code == 400


def test_turn_applies_patch_and_computes_metrics(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    result = _turn(meeting_id)

    assert result["structured_ok"] is True
    assert result["turns_used"] == 1
    assert result["message"]["seq"] == 1
    assert result["message"]["role_key"] == "discuss_pro"
    assert result["effects"]["opened"][0]["id"] == "D1"

    data = service.get_meeting(meeting_id)
    state = data["state"]
    assert state["decisions"]["D1"]["status"] == "proposed"
    assert state["decisions"]["D1"]["text"] == "第一波只做主链路"
    assert list(state["questions"].values())[0]["status"] == "open"
    assert state["changes"][0]["kind"] == "scope"
    assert data["meeting"]["pending_speaker"] == "discuss_con"

    metrics = data["metrics"]
    assert metrics["decisions"]["total"] == 1
    assert metrics["questions"]["open"] == 1
    # 指标必须带公式：前端要能展示「这个数字是怎么算出来的」。
    assert "0.45" in metrics["convergence"]["formula"]
    assert metrics["convergence"]["value"] == round(
        0.45 * metrics["coverage"]["value"] + 0.35 * metrics["settled"]["ratio"] + 0.20, 2)
    assert metrics["progress"]["turns"] == 1
    assert metrics["progress"]["tokens"] == 18

    assert len(data["snapshots"]) == 1
    assert data["snapshots"][0]["seq"] == 1
    assert data["participants"][0]["speak_count"] == 1
    assert data["participants"][0]["tokens_in"] == 11


def test_evidence_pack_keeps_full_prompt(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    result = _turn(meeting_id)

    with TestClient(app) as client:
        detail = client.get(
            f"/api/meetings/{meeting_id}/messages/{result['message']['id']}").json()
    prompt = detail["prompt"]
    assert "组会纪律" in prompt["system"]
    assert prompt["model"] == "mock-fast"
    assert prompt["temperature"] == service.TEMPERATURE
    assert prompt["role_key"] == "discuss_pro"
    assert "## 当前状态（服务端从各轮补丁计算，不是模型自评）" in prompt["user"]
    assert detail["raw_output"]


def test_invalid_json_is_retried_then_flagged(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, ["这不是 JSON", "仍然不是 JSON"])
    result = _turn(meeting_id)

    assert result["structured_ok"] is False
    assert result["message"]["patch"] == {}
    data = service.get_meeting(meeting_id)
    assert data["state"]["decisions"] == {}
    assert "结构化输出失败" in " ".join(data["messages"][0]["context_notes"])
    assert data["messages"][0]["content"]  # 自然语言发言仍然保留，不丢
    # 结构化失败不等于组会失败：状态没变，但会议还能继续。
    assert data["meeting"]["status"] == "running"


def test_human_interrupt_is_highest_priority(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
        human = client.post(f"/api/meetings/{meeting_id}/messages", json={
            "content": "先别管扩展，回答我一个问题：第一波谁来验收？",
            "mentions": ["discuss_con"], "next_speaker": "discuss_con"})
        assert human.status_code == 201, human.text

    data = service.get_meeting(meeting_id)
    assert data["messages"][0]["speaker_type"] == "human"
    assert data["meeting"]["pending_speaker"] == "discuss_con"

    _use_stream(monkeypatch, [_patch()])
    result = _turn(meeting_id)
    assert result["message"]["role_key"] == "discuss_con"  # 点名优先于轮转
    with TestClient(app) as client:
        detail = client.get(
            f"/api/meetings/{meeting_id}/messages/{result['message']['id']}").json()
    assert "人类刚刚插话" in detail["prompt"]["user"]
    assert "第一波谁来验收" in detail["prompt"]["user"]


def test_frozen_decision_rejects_model_revision(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    first = _turn(meeting_id)
    decision_id = first["effects"]["opened"][0]["id"]

    with TestClient(app) as client:
        decided = client.post(f"/api/meetings/{meeting_id}/decisions/{decision_id}",
                              json={"action": "accept", "note": "就按这条做"})
        assert decided.status_code == 200, decided.text
        assert decided.json()["decision"]["status"] == "accepted"
        assert decided.json()["decision"]["frozen"] is True

    _use_stream(monkeypatch, [_patch(decisions=[
        {"op": "revise", "id": decision_id, "text": "改成全量一起做", "rationale": "想快"}])])
    result = _turn(meeting_id)

    assert result["effects"]["revised"] == []
    assert result["effects"]["rejected"], "越权修订必须留下被拒记录"
    state = service.get_meeting(meeting_id)["state"]
    assert state["decisions"][decision_id]["text"] == "第一波只做主链路"
    assert state["rejected"][-1]["reason"].startswith(f"决策 {decision_id} 已被人工冻结")


def test_rewrite_rolls_state_back_and_respeaks(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    _turn(meeting_id)
    _use_stream(monkeypatch, [_patch(decisions=[
        {"op": "add", "text": "第二条：先写验收脚本"}])])
    second = _turn(meeting_id)
    assert second["effects"]["opened"][0]["id"] == "D2"

    _use_stream(monkeypatch, [_patch(decisions=[
        {"op": "add", "text": "重说后的新决策"}])])
    with TestClient(app) as client:
        res = client.post(
            f"/api/meetings/{meeting_id}/messages/{second['message']['id']}/rewrite",
            json={"content": "这一条要说清楚证据口径", "note": "人工改写"})
        assert res.status_code == 200, res.text

    data = service.get_meeting(meeting_id)
    ids = sorted(data["state"]["decisions"])
    assert "D2" not in ids, "重说必须把该条之后的状态回滚掉"
    assert len(ids) == 2 and ids[-1].startswith("D"), ids
    assert data["messages"][1]["notes"] == "" or data["messages"][1]["seq"] == 3
    assert data["messages"][1]["superseded_by"] == data["messages"][2]["id"]


def test_session_diff_and_graph(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    _turn(meeting_id)

    with TestClient(app) as client:
        diff = client.get(f"/api/meetings/{meeting_id}/diff",
                          params={"from_seq": 1, "to_seq": 1})
        assert diff.status_code == 200, diff.text
        graph = client.get(f"/api/meetings/{meeting_id}/graph").json()
    assert graph["nodes"]
    person = next(node for node in graph["nodes"] if node["kind"] == "person")
    assert person["role_key"] == "discuss_pro"
    assert any(edge["kind"] == "address" for edge in graph["edges"]) is False


def test_export_markdown_and_handoff_creates_run(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    _turn(meeting_id)

    with TestClient(app) as client:
        finished = client.post(f"/api/meetings/{meeting_id}/finish")
        assert finished.status_code == 200, finished.text
        assert finished.json()["status"] == "finished"
        exported = client.get(f"/api/meetings/{meeting_id}/export").json()
        handed = client.post(f"/api/meetings/{meeting_id}/handoff",
                             json={"create_run": True})
        assert handed.status_code == 200, handed.text

    assert exported["format"] == "md"
    assert "## 结论摘要" in exported["content"]
    assert "## 未决问题" in exported["content"]
    assert "D1" in exported["content"]

    run_id = handed.json()["run_id"]
    assert handed.json()["created_run"] is True
    with session_scope() as s:
        assert s.get(Run, run_id) is not None
        meeting = s.get(Meeting, meeting_id)
        assert meeting.run_id == run_id
    assert "第一波只做主链路" in (read_artifact(run_id, "discussion") or "")


def test_runner_single_step_stops_after_one_turn(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client, max_turns=6)
    _use_stream(monkeypatch, [_patch()])

    from app.meetings.runner import runner

    async def flow() -> None:
        service.arm(meeting_id, single_step=True)
        assert runner.start(meeting_id) is True
        task = runner._tasks[meeting_id]
        await asyncio.wait_for(task, timeout=10)

    asyncio.run(flow())
    data = service.get_meeting(meeting_id)
    assert data["meeting"]["turns_used"] == 1
    assert data["meeting"]["status"] == "paused"
    assert data["meeting"]["single_step"] is False


def test_runner_stops_at_turn_limit(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client, max_turns=4)
    _use_stream(monkeypatch, [_patch()])

    from app.meetings.runner import runner

    async def flow() -> None:
        service.arm(meeting_id)
        runner.start(meeting_id)
        await asyncio.wait_for(runner._tasks[meeting_id], timeout=20)

    asyncio.run(flow())
    data = service.get_meeting(meeting_id)
    assert data["meeting"]["turns_used"] == 4
    assert data["meeting"]["status"] == "finished"
    events = service.get_meeting(meeting_id)
    assert events["messages"][0]["turn"] == 1
    assert len(events["messages"]) == 4


def test_events_history_records_turn_and_metrics(monkeypatch) -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        service.arm(meeting_id)  # 只挂状态、不起后台循环：测试里自己驱动 run_turn
    _use_stream(monkeypatch, [_patch()])
    _turn(meeting_id)

    with TestClient(app) as client:
        items = client.get(f"/api/meetings/{meeting_id}/events/history").json()["items"]
    types = [item["type"] for item in items]
    assert "meeting_created" in types
    assert "turn_started" in types
    assert "message_finished" in types
    assert "metrics_updated" in types
    assert [item["seq"] for item in items] == sorted(item["seq"] for item in items)


def test_add_and_remove_participant_keeps_minimum() -> None:
    with TestClient(app) as client:
        meeting_id = _create(client)
        added = client.post(f"/api/meetings/{meeting_id}/participants",
                            json={"role_key": "requirement"})
        assert added.status_code == 201, added.text
        assert added.json()["seat"] == 4

        for participant in client.get(f"/api/meetings/{meeting_id}").json()["participants"]:
            removed = client.delete(
                f"/api/meetings/{meeting_id}/participants/{participant['id']}")
            if removed.status_code == 400:
                break
        assert removed.status_code == 400
        data = client.get(f"/api/meetings/{meeting_id}").json()
    assert len([p for p in data["participants"] if p["status"] == "active"]) == 2
