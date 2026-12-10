"""组会删除：删的是整次运行，连带会议、发言、确认点与磁盘目录。

三条约束值得钉住：
1. 删完 ``runs`` 行就没了 —— 组会列表里不该留一个点进去 404 的空壳；
2. 挂在它下面的会议与确认点一起走 —— 否则下次按 run_id 查会撞上半截数据；
3. 推进中（created/running/paused/waiting_human）的不拒删 —— 端点先请调度器撒手，
   再照常清干净；否则后台循环还会往已删的行上写。
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from test_group_meetings_api import _client, _create

from app.db.base import session_scope
from app.db.models import Gate, Meeting, Node, Run
from app.engine.orchestrator import orchestrator


def _attach(run_id: str) -> tuple[int, int]:
    """给这次运行挂一场会议和一个确认点，返回 (meeting_id, gate_id)。"""
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "discuss").one()
        meeting = Meeting(
            run_id=run_id,
            node_id=node.id,
            node_key="discuss",
            protocol="discussion",
            status="active",
            phase="discussion",
            round=1,
        )
        s.add(meeting)
        s.flush()
        gate = Gate(run_id=run_id, node_id=node.id, status="open")
        s.add(gate)
        s.flush()
        return meeting.id, gate.id


def _exists(model, **filters) -> bool:
    with session_scope() as s:
        return s.query(model).filter_by(**filters).first() is not None


def test_delete_removes_run_and_children(monkeypatch) -> None:
    client: TestClient = _client(monkeypatch)
    run_id = _create(client)["run_id"]
    meeting_id, gate_id = _attach(run_id)

    response = client.delete(f"/api/group-meetings/{run_id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["removed"]["runs"] == 1
    assert body["removed"]["meetings"] == 1
    assert not _exists(Run, id=run_id)
    assert not _exists(Meeting, id=meeting_id)
    assert not _exists(Gate, id=gate_id)


def test_delete_then_404(monkeypatch) -> None:
    client: TestClient = _client(monkeypatch)
    run_id = _create(client)["run_id"]

    assert client.delete(f"/api/group-meetings/{run_id}").status_code == 200
    again = client.delete(f"/api/group-meetings/{run_id}")
    assert again.status_code == 404
    assert again.json()["detail"] == "组会不存在"


def test_delete_stops_running_first(monkeypatch) -> None:
    """推进中的组会不再拒删：端点先请调度器撒手，再照常清干净。"""
    client: TestClient = _client(monkeypatch)
    stopped: list[str] = []

    async def _stop(run_id: str) -> None:
        stopped.append(run_id)

    monkeypatch.setattr(orchestrator, "stop", _stop)
    run_id = _create(client)["run_id"]
    with session_scope() as s:
        s.query(Run).filter(Run.id == run_id).one().status = "running"

    response = client.delete(f"/api/group-meetings/{run_id}")

    assert response.status_code == 200, response.text
    assert stopped == [run_id]           # 先停后删
    assert not _exists(Run, id=run_id)
