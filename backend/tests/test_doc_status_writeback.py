"""执行态写回：`_mark_task` 改完库，把 ``status`` 也写进 `task.md`（W4f）。

以前文档只承载计划、执行态只活在 `Task` 表里，所以 `doc_read` 得开一个例外："文档写
pending 而库里在跑时保留库值"。这个例外能去掉的前提是**有人把执行态写进文档**——就是
这里钉的两层：

- `doc_store` 侧：`SetStatus` 是第八个可逆 op（勾选框跟着 `done` 走，`inverse` 逐字节
  还原，连"旧行根本没有 ``status:`` 键"也照样回到原样）；`AddTask` 一次写全八列；
- 执行侧：`_mark_task` 的写回是**尽力**语义——文档缺失、uid 不在文档里、乐观锁冲突、
  存储层报错，四种失败全部吞掉并记 ``am-workflow.docstore`` warning，库更新一律照常。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.artifacts.store import write_artifact
from app.db.base import session_scope
from app.db.models import Run, Task, Workflow
from app.engine.doc_read import read_task_doc, task_rows
from app.engine.doc_store import AddTask, DocPatchError, SetStatus, parse_tasks
from app.engine.doc_store_file import DocStoreError, FileDocStore
from app.engine.runners import task_io
from app.main import app

DOC = (
    "# 任务清单\n\n"
    "- [ ] 4 落库 <!-- id: T1; deps: ; design-section: 4; test-cases: TC-01; "
    "assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
)

#: 六列时代的老行：没有 ``wave`` / ``status`` / ``node-key`` 三个键。
LEGACY = (
    "# 任务清单\n\n"
    "- [ ] 2 接口实现 <!-- id: T1; deps: ; design-section: 2; "
    "test-cases: TC-01, TC-02; assignee: dev -->\n"
)

DB_ROW = {
    "task_uid": "T1",
    "title": "库里的旧标题",
    "deps": [],
    "design_section": "2.9",
    "test_cases": ["OLD-01"],
    "assignee": {"role_key": "dev", "phase": "阶段一"},
    "wave": 3,
    "status": "pending",
    "node_key": "dev",
}


@pytest.fixture()
def ready():
    """进 lifespan 建表；铺 run 目录、Run 行与 ``T1`` 任务行。"""
    with TestClient(app) as _client:

        def _prepare(run_id: str, *, extra_tasks: tuple[str, ...] = ()) -> Path:
            root = storage.run_dir(run_id)
            for name in ("artifacts", "records", "workspace", "logs"):
                (root / name).mkdir(parents=True, exist_ok=True)
            with session_scope() as session:
                workflow = session.query(Workflow).order_by(Workflow.id).first()
                if workflow is None:
                    workflow = Workflow(
                        template_key="sdlc_v1", name="测试流程", definition_json={}
                    )
                    session.add(workflow)
                    session.flush()
                session.add(
                    Run(
                        id=run_id,
                        workflow_id=workflow.id,
                        status="running",
                        idea_text="状态写回",
                        config_json={},
                    )
                )
                session.flush()
                for uid in ("T1", *extra_tasks):
                    session.add(
                        Task(
                            run_id=run_id,
                            task_uid=uid,
                            title=f"任务 {uid}",
                            deps_json=[],
                            design_section="4",
                            test_cases_json=["TC-01"],
                            assignee_json={"role_key": "dev"},
                            node_key="dev",
                            wave=1,
                            status="pending",
                        )
                    )
            return root

        yield _prepare


def _status_of(run_id: str, task_uid: str) -> str:
    with session_scope() as session:
        row = (
            session.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == task_uid)
            .one()
        )
        return row.status


def _doc_uid_status(run_id: str, index: int = 0) -> str:
    return str(parse_tasks(read_task_doc(run_id).body)[index]["status"])


# ---------------------------------------------------------------- SetStatus


def test_set_status_round_trips_and_moves_the_checkbox() -> None:
    applied = SetStatus(0, "done").apply(DOC)

    task = parse_tasks(applied)[0]
    assert task["status"] == "done"
    assert applied.splitlines()[2].startswith("- [x] 4 落库 <!--")
    assert "; status: done;" in applied

    undo = SetStatus(0, "done").inverse(DOC)
    assert undo is not None
    assert undo.apply(applied) == DOC, "inverse 必须逐字节还原，包括 meta 里的键顺序"


def test_set_status_keeps_the_box_unticked_for_execution_states() -> None:
    out = SetStatus(0, "running").apply(DOC)

    assert parse_tasks(out)[0]["status"] == "running"
    # 勾选框只表达"完成没完成"：running 不是 done，勾选框保持 [ ]
    assert out.splitlines()[2].startswith("- [ ] 4 落库 <!--")


def test_set_status_inverse_restores_a_legacy_row_without_the_status_key() -> None:
    applied = SetStatus(0, "failed").apply(LEGACY)
    assert "status: failed -->" in applied

    undo = SetStatus(0, "failed").inverse(LEGACY)
    assert undo is not None
    assert undo.apply(applied) == LEGACY, "旧行原本没有 status: 键，逆操作不能留下一个"


def test_set_status_and_add_task_reject_an_unknown_status() -> None:
    with pytest.raises(DocPatchError) as set_exc:
        SetStatus(0, "started").validate(DOC)
    assert set_exc.value.reason == "status_not_allowed"

    with pytest.raises(DocPatchError) as add_exc:
        AddTask(1, "5 新任务", "4", ["TC-02"], status="started").validate(DOC)
    assert add_exc.value.reason == "status_not_allowed"


def test_set_status_rejects_an_out_of_range_index() -> None:
    with pytest.raises(DocPatchError) as exc:
        SetStatus(9, "done").validate(DOC)
    assert exc.value.reason == "index_out_of_range"


# ------------------------------------------------------------------ AddTask


def test_add_task_writes_all_eight_columns_and_round_trips() -> None:
    out = AddTask(1, "5 联调", "5", ["TC-04"], wave=2, status="done", node_key="qa").apply(DOC)

    row = out.splitlines()[3]
    assert row.startswith("- [x] 5 联调 <!-- id: T2; deps: ; design-section: 5;")
    assert "; wave: 2; status: done; node-key: qa -->" in row

    added = parse_tasks(out)[1]
    assert added["task_uid"] == "T2"
    assert added["wave"] == 2
    assert added["status"] == "done"
    assert added["node_key"] == "qa"
    # 逆操作是 DeleteTask：删掉新行后回到原文
    undo = AddTask(1, "5 联调", "5", ["TC-04"], wave=2, status="done", node_key="qa").inverse(out)
    assert undo is not None
    assert undo.apply(out) == DOC


# ------------------------------------------------------- _mark_task 写回


def test_mark_task_writes_running_back_into_the_document(ready, caplog):
    run_id = f"r-w4f-live-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    write_artifact(run_id, "task", DOC, created_by="docs_agent")

    with caplog.at_level(logging.WARNING, logger="am-workflow.docstore"):
        task_io._mark_task(run_id, "T1", "running")

    assert _status_of(run_id, "T1") == "running", "库照旧更新"
    assert _doc_uid_status(run_id) == "running", "文档也要看到执行态"
    assert read_task_doc(run_id).body.splitlines()[2].startswith("- [ ] 4 落库 <!--")
    # 读入口从此只认文档：running 就是 running，不用再拿库值兜底
    assert task_rows(run_id, [DB_ROW])[0]["status"] == "running"
    assert not [record for record in caplog.records if record.name == "am-workflow.docstore"]


def test_mark_task_keeps_the_table_when_the_document_is_missing(ready, caplog):
    run_id = f"r-w4f-nodoc-{uuid.uuid4().hex[:8]}"
    ready(run_id)

    with caplog.at_level(logging.WARNING, logger="am-workflow.docstore"):
        task_io._mark_task(run_id, "T1", "done")

    assert _status_of(run_id, "T1") == "done"
    assert read_task_doc(run_id).exists is False
    assert any("task.md 不存在" in record.getMessage() for record in caplog.records)


def test_mark_task_skips_a_task_the_document_does_not_carry(ready, caplog):
    run_id = f"r-w4f-norow-{uuid.uuid4().hex[:8]}"
    ready(run_id, extra_tasks=("T2",))
    write_artifact(run_id, "task", DOC, created_by="docs_agent")
    before = FileDocStore().read(run_id)

    with caplog.at_level(logging.WARNING, logger="am-workflow.docstore"):
        task_io._mark_task(run_id, "T2", "done")

    assert _status_of(run_id, "T2") == "done"
    assert FileDocStore().read(run_id) == before, "找不到行时文档一个字节都不许动"
    assert any("找不到任务 T2" in record.getMessage() for record in caplog.records)


def test_mark_task_does_not_corrupt_the_document_on_a_stale_hash(ready, caplog, monkeypatch):
    run_id = f"r-w4f-stale-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    write_artifact(run_id, "task", DOC, created_by="docs_agent")
    before = FileDocStore().read(run_id)

    real_read = task_io.read_task_doc
    attempts: list[str] = []

    def _stale(run_id: str):
        attempts.append(run_id)
        return replace(real_read(run_id), content_hash="stale-hash")

    monkeypatch.setattr(task_io, "read_task_doc", _stale)

    with caplog.at_level(logging.WARNING, logger="am-workflow.docstore"):
        task_io._mark_task(run_id, "T1", "running")

    assert _status_of(run_id, "T1") == "running"
    assert FileDocStore().read(run_id) == before, "乐观锁冲突绝不许写出半份文档"
    assert len(attempts) == 2, "冲突只重试一次，不做长重试"
    assert any("乐观锁冲突" in record.getMessage() for record in caplog.records)


def test_mark_task_survives_a_store_error(ready, caplog, monkeypatch):
    run_id = f"r-w4f-store-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    write_artifact(run_id, "task", DOC, created_by="docs_agent")

    class _BrokenStore:
        def patch(self, *args, **kwargs):
            raise DocStoreError("磁盘写失败")

    monkeypatch.setattr(task_io, "FileDocStore", _BrokenStore)

    with caplog.at_level(logging.WARNING, logger="am-workflow.docstore"):
        task_io._mark_task(run_id, "T1", "done")

    assert _status_of(run_id, "T1") == "done"
    assert any("状态写回失败" in record.getMessage() for record in caplog.records)


# ---------------------------------------------------------------- task_rows


def test_task_rows_reads_running_from_the_document(ready):
    run_id = f"r-w4f-read-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    FileDocStore().write(run_id, DOC.replace("status: pending", "status: running"))

    (row,) = task_rows(run_id, [DB_ROW])

    assert row["status"] == "running", "文档写了 running 就是 running，收窄已去"
    assert row["node_key"] == "dev"
    assert row["wave"] == 1
