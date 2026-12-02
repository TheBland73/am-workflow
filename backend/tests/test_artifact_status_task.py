"""`set_status` 对 task 的处理：只落库、不碰 DocStore 的正文。"""

from __future__ import annotations

import pathlib

from fastapi.testclient import TestClient

from app.artifacts.store import read_artifact, set_status, write_artifact
from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import Run, Workflow
from app.engine.doc_store_file import FileDocStore
from app.main import app
from app.storage import ensure_run_dirs


def _new_run() -> str:
    init_db()
    with session_scope() as session:
        workflow = session.query(Workflow).order_by(Workflow.id).first()
        if workflow is None:
            workflow = Workflow(
                template_key="sdlc_v1", name="测试流程", definition_json={}
            )
            session.add(workflow)
            session.flush()
        run = Run(
            workflow_id=workflow.id,
            status="running",
            idea_text="set_status 守卫",
            config_json={},
        )
        session.add(run)
        session.flush()
        run_id = run.id
    ensure_run_dirs(run_id)
    return run_id


BODY = """# 任务清单

## 1 摘要

一句话。

## 2 任务

1. 示例任务
   - 来源段落：摘要
   - 依赖：无
   - 验收：
     - 跑通
"""


def test_set_status_does_not_rewrite_task_body() -> None:
    with TestClient(app):
        run_id = _new_run()
        write_artifact(run_id, "task", BODY, created_by="test")
        before = FileDocStore().read(run_id)

        record = set_status(run_id, "task", "approved")

        assert record is not None
        assert record["status"] == "approved"
        assert FileDocStore().read(run_id) == before
        assert read_artifact(run_id, "task") == before
        assert not before.startswith("---"), "DocStore 的正文不该被塞 front-matter"


def test_set_status_persists_for_task() -> None:
    with TestClient(app):
        run_id = _new_run()
        write_artifact(run_id, "task", BODY, created_by="test")
        set_status(run_id, "task", "approved")

        from app.artifacts.store import latest_artifact

        again = latest_artifact(run_id, "task")
        assert again is not None
        assert again["status"] == "approved"


def test_set_status_still_writes_front_matter_for_other_kinds() -> None:
    with TestClient(app):
        run_id = _new_run()
        write_artifact(run_id, "design", "# 设计\n\n正文\n", created_by="test")
        record = set_status(run_id, "design", "approved")
        assert record is not None
        text = read_artifact(run_id, "design") or ""
        assert text.startswith("---")
        assert "status: approved" in text
        path = pathlib.Path(record["path"])
        if not path.is_absolute():
            path = settings.base_dir / path
        assert path.exists()
