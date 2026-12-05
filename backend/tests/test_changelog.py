"""变更日志：进库、成文、随运行落盘，别让「谁改了什么」只活在内存里。"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import ChangeLog, Plan, Run, Workflow
from app.engine import changelog
from app.main import app


def _client() -> TestClient:
    init_db()
    return TestClient(app)


def _plan(plan_id: str = "plan-a") -> str:
    with session_scope() as session:
        session.add(Plan(id=plan_id, product_name="番茄钟", source_type="manual", status="valid"))
    return plan_id


def _run(run_id: str = "run-a") -> str:
    with session_scope() as session:
        workflow = session.query(Workflow).order_by(Workflow.id).first()
        if workflow is None:
            workflow = Workflow(template_key="sdlc_v1", name="测试流程", definition_json={})
            session.add(workflow)
            session.flush()
        session.add(Run(id=run_id, workflow_id=workflow.id, status="running",
                        current_phase="tasks", idea_text="日志测试", config_json={}))
    return run_id


def test_record_writes_row_and_markdown() -> None:
    init_db()
    run_id = _run("run-log")
    with session_scope() as session:
        row = changelog.record(
            session, kind="node", action="finished", title="节点「开发」完成",
            run_id=run_id, ref="dev", detail="第 1 次尝试；产物 artifacts/x.py", actor="exec.dev",
        )
        assert row.id > 0
        assert row.title == "节点「开发」完成"

    path = Path(settings.runs_dir) / run_id / "artifacts" / "changelog.md"
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "# 变更日志" in text
    assert "节点「开发」完成" in text
    assert "`node/finished`" in text


def test_record_clamps_long_text() -> None:
    run_id = _run("run-clamp")
    with session_scope() as session:
        row = changelog.record(
            session, kind="gate", action="rejected", title="驳" * 400,
            run_id=run_id, ref="r" * 200, detail="细" * 4000, actor="user",
        )
        assert len(row.title) == 200
        assert len(row.ref) == 120
        assert 2000 <= len(row.detail) <= 2040


def test_note_survives_bad_reference() -> None:
    """写日志不能把工作流带崩：不存在的 run 只返回 False。"""
    assert changelog.note(kind="node", action="failed", title="孤儿日志", run_id="nope") is False


def test_entries_filters_and_orders() -> None:
    plan_id = _plan("plan-entries")
    run_id = _run("run-entries")
    with session_scope() as session:
        changelog.record(session, kind="plan", action="compiled", title="编译一", plan_id=plan_id)
        changelog.record(session, kind="run", action="committed", title="提交", plan_id=plan_id, run_id=run_id)
        changelog.record(session, kind="node", action="finished", title="节点完成", run_id=run_id)

    with session_scope() as session:
        by_plan = changelog.entries(session, plan_id=plan_id)
        by_run = changelog.entries(session, run_id=run_id)
    assert [row.title for row in by_plan] == ["提交", "编译一"]
    assert [row.title for row in by_run] == ["节点完成", "提交"]


def test_api_lists_by_plan_and_run() -> None:
    plan_id = _plan("plan-api")
    run_id = _run("run-api")
    with session_scope() as session:
        changelog.record(session, kind="plan", action="compiled", title="编译两", plan_id=plan_id)
        changelog.record(session, kind="gate", action="approved", title="门通过", run_id=run_id, actor="user")

    client = _client()
    plan_body = client.get("/api/changelogs", params={"plan_id": plan_id}).json()
    run_body = client.get("/api/changelogs", params={"run_id": run_id}).json()
    assert plan_body["total"] == 1
    assert plan_body["items"][0]["title"] == "编译两"
    assert plan_body["items"][0]["kind"] == "plan"
    assert run_body["total"] == 1
    assert run_body["items"][0]["actor"] == "user"


def test_render_markdown_groups_detail() -> None:
    rows = [
        ChangeLog(id=2, kind="gate", action="approved", title="确认点 #56 通过", ref="dev",
                  detail="类型 requirement", actor="user"),
        ChangeLog(id=1, kind="node", action="finished", title="节点「开发」完成", ref="dev", actor=""),
    ]
    text = changelog.render_markdown(rows, title="运行变更日志")
    assert text.startswith("# 运行变更日志")
    assert text.index("确认点 #56 通过") < text.index("节点「开发」完成")
    assert "类型 requirement" in text
