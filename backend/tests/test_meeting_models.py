"""会议相关的表与加列：建表幂等，行能写能读，旧库靠显式迁移补列。"""
from __future__ import annotations

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

from app.db import base
from app.db.base import init_db, session_scope
from app.db.migrate_legacy import SCHEMA_VERSION, applied_versions, apply
from app.db.models import (
    DecisionPoint,
    Gate,
    Meeting,
    MeetingIntervention,
    MeetingParticipant,
    MeetingTurn,
    Node,
    Run,
    Workflow,
)
from app.engine.templates import seed_defaults


def test_init_db_is_idempotent_and_tables_exist() -> None:
    init_db()
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow_id = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one().id
        run = Run(id="model-run", workflow_id=workflow_id, status="created",
                  config_json={"automation": {"level": "L2"}})
        s.add(run)
        s.flush()
        node = Node(node_key="discuss", type="MEETING", name="讨论会议", run_id="model-run",
                    status="pending")
        s.add(node)
        s.flush()
        gate = Gate(run_id="model-run", node_id=node.id, status="open", kind="consensus",
                    payload_json={"open": ["D2"]}, decision_json={})
        s.add(gate)
        meeting = Meeting(run_id="model-run", node_id=node.id, node_key="discuss",
                          protocol="discussion", status="active", phase="prepare", round=1,
                          charter_json={"idea": "x"}, config_json={}, state_json={})
        s.add(meeting)
        s.flush()
        speaker = MeetingParticipant(meeting_id=meeting.id, role_key="architect",
                                     display_name="架构", mode="participant", source="template")
        s.add(speaker)
        s.flush()
        turn = MeetingTurn(meeting_id=meeting.id, seq=1, round=1, phase="prepare",
                           speaker_id=speaker.id, speaker_name="架构", kind="position",
                           content="立场", structured_json={"must": ["可验证"]})
        s.add(turn)
        point = DecisionPoint(meeting_id=meeting.id, index="D1", title="先做哪个平台",
                              status="open", stances_json={})
        s.add(point)
        s.add(MeetingIntervention(meeting_id=meeting.id, content="注意成本", status="queued"))
        s.flush()
        ids = (run.id, gate.id, meeting.id, speaker.id, turn.id, point.id)
    with session_scope() as s:
        assert s.get(Run, ids[0]).config_json == {"automation": {"level": "L2"}}
        assert s.get(Gate, ids[1]).kind == "consensus"
        assert s.get(Meeting, ids[2]).status == "active"
        assert s.get(MeetingTurn, ids[4]).structured_json == {"must": ["可验证"]}
        assert s.get(DecisionPoint, ids[5]).index == "D1"


def test_startup_does_not_add_columns(monkeypatch) -> None:
    """意图变了（P1-4）：启动只建缺失的表，不再顺手补列。

    旧行为是 ``init_db()`` 每次 inspect 全表再 ``ALTER``；现在老库必须先跑
    ``scripts/migrate_legacy_schema.py``。这条用例把「启动路径不含补列」钉住。
    """
    old_engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    with old_engine.begin() as conn:
        conn.execute(text("CREATE TABLE runs (id VARCHAR(24) PRIMARY KEY, workflow_id INTEGER, "
                          "status VARCHAR(30))"))
    monkeypatch.setattr(base, "engine", old_engine)
    try:
        init_db()
        columns = {column["name"] for column in inspect(old_engine).get_columns("runs")}
    finally:
        old_engine.dispose()
    assert "config_json" not in columns


def test_old_database_is_migrated_by_the_explicit_script() -> None:
    # 开发库是在加列之前建的：新列靠一次性迁移 scripts/migrate_legacy_schema.py 补上
    old_engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    with old_engine.begin() as conn:
        conn.execute(text("CREATE TABLE runs (id VARCHAR(24) PRIMARY KEY, workflow_id INTEGER, "
                          "status VARCHAR(30))"))
        conn.execute(text("CREATE TABLE gates (id INTEGER PRIMARY KEY, run_id VARCHAR(24), "
                          "node_id INTEGER, status VARCHAR(30))"))
        conn.execute(text("CREATE TABLE agent_templates (id INTEGER PRIMARY KEY, "
                          "role_key VARCHAR(80), name VARCHAR(120))"))
        conn.execute(text("INSERT INTO gates (id, run_id, node_id, status) "
                          "VALUES (1, 'old-run', 1, 'approved')"))
    try:
        assert apply(old_engine) == 1
        assert apply(old_engine) == 0           # 可重入：版本已登记就是空操作
        assert applied_versions(old_engine) == {SCHEMA_VERSION}
        inspector = inspect(old_engine)
        def names(table):
            return {column["name"] for column in inspector.get_columns(table)}
        assert {"config_json"} <= names("runs")
        assert {"kind", "payload_json", "decision_json", "meeting_id"} <= names("gates")
        assert {"meta_json"} <= names("agent_templates")
        with old_engine.connect() as conn:
            old_gate = conn.execute(
                text("SELECT kind, payload_json, decision_json, meeting_id FROM gates "
                     "WHERE id = 1")).one()
    finally:
        old_engine.dispose()
    # 旧行不会填默认值：读这几列的地方要自己兜底
    assert tuple(old_gate) == (None, None, None, None)
