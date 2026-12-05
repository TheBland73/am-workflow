"""task.md 任务行下方的缩进正文：交付物写在那一块里，读侧必须取得到。

规划期把「交付物 / 验收方式」写成了任务行下面的缩进段落（tasks 表没有这一列），
而 ``parse_tasks`` 只认任务行本身。dev 简报若只读 meta，Agent 拿到的就只剩标题和
章节号——这正是 dev_T3 反复通读工作区、16 步一个文件没写的那条路径。
"""

from __future__ import annotations

import uuid
from pathlib import Path

from app import storage
from app.db.base import init_db, session_scope
from app.db.models import Run, Task, Workflow
from app.engine.doc_read import task_note, task_rows

#: T3 的元信息注释单独成段：整行拼进 DOC 会超过 120 列，这里按内容分段再拼回去。
_T3_LINE = (
    "- [ ] 实现 service 层 "
    "<!-- id: T3; deps: T1,T2; design-section: 4.4; test-cases: TC-07; "
    "assignee: dev; wave: 2; status: pending -->"
)

DOC = f"""# 任务清单

{_T3_LINE}

    交付物：`TaskService` 实现 4.4 全部签名。

    验收方式：单元测试桩掉仓库，覆盖 R1–R5。

- [ ] 下一个任务 <!-- id: T4; deps: T3; design-section: 5; test-cases: ; assignee: dev; wave: 3; status: pending -->
"""


def _prepare(run_id: str, doc: str | None = None) -> Path:
    """铺 run 目录（可选写 task.md）与一条 Run 行。"""
    init_db()
    root = storage.run_dir(run_id)
    (root / "artifacts").mkdir(parents=True, exist_ok=True)
    if doc is not None:
        (root / "artifacts" / "task.md").write_text(doc, encoding="utf-8")
    with session_scope() as session:
        workflow = session.query(Workflow).order_by(Workflow.id).first()
        if workflow is None:
            workflow = Workflow(template_key="sdlc_v1", name="测试流程", definition_json={})
            session.add(workflow)
            session.flush()
        session.add(Run(id=run_id, workflow_id=workflow.id, status="running", idea_text="交付物"))
        session.flush()
    return root


def test_task_note_returns_the_indented_block_below_the_task_line() -> None:
    run_id = f"note-{uuid.uuid4().hex[:8]}"
    _prepare(run_id, DOC)

    note = task_note(run_id, "T3")

    assert "TaskService" in note
    assert "验收方式" in note          # 同一块的第二段也属于这个任务
    assert "下一个任务" not in note     # 下一条任务行是块边界，不能被吞进来
    assert not note.startswith(" ")     # 公共缩进已去掉


def test_task_note_is_empty_when_the_task_line_has_no_block() -> None:
    run_id = f"note-{uuid.uuid4().hex[:8]}"
    _prepare(run_id, DOC)

    # T4 后面直接是文件结尾：没有缩进正文就是"文档没写"，不要造内容
    assert task_note(run_id, "T4") == ""


def test_task_note_is_empty_for_unknown_task_or_missing_doc() -> None:
    run_id = f"note-{uuid.uuid4().hex[:8]}"
    _prepare(run_id, DOC)
    assert task_note(run_id, "T9") == ""
    assert task_note(run_id, "") == ""

    empty_run = f"note-{uuid.uuid4().hex[:8]}"
    _prepare(empty_run)
    assert task_note(empty_run, "T3") == ""


def test_task_rows_keeps_library_test_cases_when_doc_leaves_the_column_blank() -> None:
    """文档 `test-cases:` 留空表示"这行没说"，不是"这条任务没有验收用例"。"""
    run_id = f"note-{uuid.uuid4().hex[:8]}"
    _prepare(run_id, DOC)
    with session_scope() as session:
        session.add(Task(
            run_id=run_id, task_uid="T4", title="下一个任务", deps_json=[],
            design_section="5", test_cases_json=["TC-09"], assignee_json={"role": "dev"},
            node_key="dev", wave=3, status="pending",
        ))
        session.flush()
        rows = session.query(Task).filter(Task.run_id == run_id).all()
        # task_rows 的 fallback 由调用方给（库行），读入口自己不去查库
        row = next(r for r in task_rows(run_id, rows) if r["task_uid"] == "T4")

    assert row["test_cases"] == ["TC-09"]
    assert row["title"] == "下一个任务"     # 文档写了标题仍然是文档优先
