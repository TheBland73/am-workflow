"""W4-03 三个读点：角色任务行、波次重算、组会计划行都按 ``task.md`` 取值。

三个函数原来直接读 ``Task`` 行，于是「文档说 done、库说 pending」「文档改了依赖、
库还是旧图」这类间隙会被当成事实做决策。这里各钉两条：文档优先，且 legacy run
（没有 ``task.md``）行为与旧实现完全一致。
"""

from __future__ import annotations

import uuid

import pytest

from app import storage
from app.api.group_meetings.plan import _run_task_rows
from app.api.tasks import _rewave
from app.db.base import init_db, session_scope
from app.db.models import Run, Task, Workflow
from app.engine.roles import support

DOC = (
    "# 任务清单\n\n"
    "- [ ] 4 落库 <!-- id: T1; deps: ; design-section: 4; test-cases: ; "
    "assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
    "- [ ] 5 联调 <!-- id: T2; deps: ; design-section: 5; test-cases: TC-09; "
    "assignee: qa; wave: 1; status: done; node-key: dev -->\n"
)

#: 库里的旧值：T2 的依赖、状态、验收标准都与文档不一致。
DB_ROWS = (
    ("T1", "4 落库", [], 1, "pending"),
    ("T2", "5 联调", ["T1"], 2, "pending"),
)


def _seed(run_id: str, *, doc: str | None) -> None:
    init_db()
    root = storage.run_dir(run_id)
    for name in ("artifacts", "records", "workspace", "logs"):
        (root / name).mkdir(parents=True, exist_ok=True)
    with session_scope() as session:
        workflow = session.query(Workflow).order_by(Workflow.id).first()
        if workflow is None:
            workflow = Workflow(template_key="sdlc_v1", name="测试流程", definition_json={})
            session.add(workflow)
            session.flush()
        session.add(Run(
            id=run_id, workflow_id=workflow.id, status="running",
            idea_text="读侧文档优先", config_json={},
        ))
        session.flush()
        for uid, title, deps, wave, status in DB_ROWS:
            session.add(Task(
                run_id=run_id, task_uid=uid, title=title, deps_json=list(deps),
                design_section="", test_cases_json=[], assignee_json={"role": "dev"},
                wave=wave, status=status, node_key="dev",
            ))
    if doc is not None:
        (root / "artifacts" / "task.md").write_text(doc, encoding="utf-8", newline="")


def _new_run() -> str:
    run_id = f"rdp-{uuid.uuid4().hex[:8]}"
    return run_id


def test_support_task_rows_takes_doc_values():
    run_id = _new_run()
    _seed(run_id, doc=DOC)
    rows = {row["task_uid"]: row for row in support.task_rows(run_id)}

    # 键名仍是 ORM 列形状：消费者（检查点、评审板、mounts）按列名取值。
    assert {"deps_json", "test_cases_json", "assignee_json", "node_key", "run_id"} <= set(rows["T2"])
    assert rows["T2"]["status"] == "done"
    assert rows["T2"]["deps_json"] == []
    assert rows["T2"]["test_cases_json"] == ["TC-09"]
    assert rows["T2"]["assignee_json"] == {"role": "qa"}
    assert rows["T2"]["wave"] == 1
    assert rows["T2"]["title"] == "5 联调"
    assert rows["T2"]["run_id"] == run_id


def test_support_task_row_takes_doc_status():
    run_id = _new_run()
    _seed(run_id, doc=DOC)
    assert support.task_row(run_id, "T2")["status"] == "done"
    assert support.task_row(run_id, "T1")["status"] == "pending"
    assert support.task_row(run_id, "nope") is None


def test_support_task_rows_lists_doc_only_row():
    run_id = _new_run()
    _seed(run_id, doc=DOC + (
        "- [ ] 6 补测 <!-- id: T3; deps: T2; design-section: 6; test-cases: TC-10; "
        "assignee: dev; wave: 2; status: pending; node-key: dev -->\n"
    ))
    rows = {row["task_uid"]: row for row in support.task_rows(run_id)}
    assert rows["T3"]["status"] == "pending"
    assert rows["T3"]["id"] is None and rows["T3"]["run_id"] == run_id


def test_support_task_rows_legacy_run_reads_db():
    run_id = _new_run()
    _seed(run_id, doc=None)
    rows = {row["task_uid"]: row for row in support.task_rows(run_id)}
    assert rows["T2"]["status"] == "pending"
    assert rows["T2"]["deps_json"] == ["T1"]
    assert rows["T2"]["wave"] == 2


def test_rewave_uses_doc_deps():
    """文档说 T2 不依赖 T1：两行同波；legacy run 仍按库里的依赖排成两波。"""
    doc_run = _new_run()
    _seed(doc_run, doc=DOC)
    with session_scope() as session:
        _rewave(session, doc_run)
    with session_scope() as session:
        waves = {row.task_uid: row.wave for row in
                 session.query(Task).filter(Task.run_id == doc_run).all()}
    assert waves == {"T1": 1, "T2": 1}

    legacy_run = _new_run()
    _seed(legacy_run, doc=None)
    with session_scope() as session:
        _rewave(session, legacy_run)
    with session_scope() as session:
        waves = {row.task_uid: row.wave for row in
                 session.query(Task).filter(Task.run_id == legacy_run).all()}
    assert waves == {"T1": 1, "T2": 2}


def test_plan_rows_take_doc_acceptance():
    """组会计划行：验收标准与角色取文档的（库行还是空的）。"""
    run_id = _new_run()
    _seed(run_id, doc=DOC)
    with session_scope() as session:
        rows = {row["task_uid"]: row for row in _run_task_rows(session, run_id)}
    assert rows["T2"]["acceptance"] == ["TC-09"]
    assert rows["T2"]["role_key"] == "qa"
    assert rows["T2"]["deps"] == []
    assert rows["T1"]["acceptance"] == []
    assert rows["T1"]["role_key"] == "dev"


def test_plan_rows_legacy_run_reads_db():
    run_id = _new_run()
    _seed(run_id, doc=None)
    with session_scope() as session:
        rows = {row["task_uid"]: row for row in _run_task_rows(session, run_id)}
    assert rows["T2"]["acceptance"] == []
    assert rows["T2"]["role_key"] == "dev"
    assert rows["T2"]["deps"] == ["T1"]


@pytest.mark.parametrize("uid", ["T1", "T2"])
def test_support_task_rows_keeps_wave_int(uid):
    run_id = _new_run()
    _seed(run_id, doc=DOC)
    rows = {row["task_uid"]: row for row in support.task_rows(run_id)}
    assert isinstance(rows[uid]["wave"], int)
