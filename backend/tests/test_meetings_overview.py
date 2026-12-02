"""跨运行的会议总览：不先知道 run_id 也能找到会议。"""
from __future__ import annotations

from fastapi.testclient import TestClient
from test_meetings_api import _meeting

from app.main import app


def test_overview_lists_meetings_with_run_context() -> None:
    mtg = _meeting()
    with TestClient(app) as client:
        resp = client.get("/api/meetings")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 1
    row = next(item for item in body["items"] if item["id"] == mtg.meeting_id)
    assert row["run_id"] == mtg.run_id
    assert row["node_key"] == "discuss"
    assert row["protocol"] == "discussion"
    # 总览要能看出「这场会在什么运行里」，所以带 run 的状态与想法开头。
    # 这里会议挂到了确认点，run 会停在 waiting_human。
    assert row["run_status"] == "waiting_human"
    assert "run_idea" in row


def test_overview_filters_by_protocol_and_run() -> None:
    mtg = _meeting()
    with TestClient(app) as client:
        hit = client.get("/api/meetings", params={"protocol": "discussion"}).json()
        miss = client.get("/api/meetings", params={"protocol": "confirm"}).json()
        by_run = client.get("/api/meetings", params={"run_id": mtg.run_id}).json()
    assert any(item["id"] == mtg.meeting_id for item in hit["items"])
    assert all(item["protocol"] == "discussion" for item in hit["items"])
    assert all(item["protocol"] == "confirm" for item in miss["items"])
    assert [item["id"] for item in by_run["items"]] == [mtg.meeting_id]
