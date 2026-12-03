"""`doc_read` 是 task.md 的读入口：文档优先、库行兜底（W4 第 3 步）。

写侧早就只剩一条路（`FileDocStore`），读侧还散在 `Task` 表上。这组用例钉住新入口的
四条约定，以及「详情接口真的按文档说话」这件事：

- 文档不存在（legacy run、刚建还没跑到的 run）时，行为与只读库**完全一致**；
- 文档里有的行：八列都取文档，`status`/`wave`/`assignee`/`node-key` 也在文档里；
- 执行态不再有例外：文档写了 `status` 就一律按文档（`running`/`failed` 也一样），
  执行器改库之后会把状态写回文档；只有文档没写 `status` 的 legacy 行才回落库；
- 文档里的空值回落库：`node-key:` 空着就继续用库的 `node_key`，`wave: 0` 同理；
- 库里有、文档里还没有的行追加在末尾，不丢数据；
- `GET /runs/{run_id}` 的响应结构一字不改。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.db.base import session_scope
from app.db.models import Run, Task, Workflow
from app.engine.doc_read import read_task_doc, task_rows
from app.engine.doc_store import content_hash, parse_tasks
from app.engine.doc_store_file import FileDocStore
from app.main import app

DOC = (
    "# 任务清单\n\n"
    "- [ ] 文档里的标题 <!-- id: T1; deps: ; design-section: 3.1; "
    "test-cases: TC-01; assignee: qa; wave: 1; status: pending -->\n"
)

DB_ROW = {
    "task_uid": "T1",
    "title": "库里的旧标题",
    "deps": [],
    "design_section": "2.9",
    "test_cases": ["OLD-01"],
    "assignee": {"role_key": "dev", "phase": "阶段一"},
    "wave": 3,
    "status": "running",
    "node_key": "dev",
}


@pytest.fixture()
def ready():
    """进 lifespan 建表；铺一份 run 目录与一条 Run 行。"""
    with TestClient(app) as _client:

        def _prepare(run_id: str, *, in_db: bool = True) -> Path:
            root = storage.run_dir(run_id)
            for name in ("artifacts", "records", "workspace", "logs"):
                (root / name).mkdir(parents=True, exist_ok=True)
            if in_db:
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
                            idea_text="读入口",
                            config_json={},
                        )
                    )
                    session.flush()
            return root

        yield _prepare


def test_read_task_doc_reports_missing_without_raising(ready):
    run_id = f"r-w4-read-none-{uuid.uuid4().hex[:8]}"
    ready(run_id)

    snapshot = read_task_doc(run_id)

    assert snapshot.exists is False
    assert snapshot.body == ""
    assert snapshot.tasks == ()
    assert snapshot.content_hash == ""
    assert snapshot.run_id == run_id
    # 运行目录都没有（还没建 run）也不能炸
    assert read_task_doc("r-w4-read-unknown-run").exists is False


def test_read_task_doc_parses_rows_and_exposes_lock_hash(ready):
    run_id = f"r-w4-read-parse-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    FileDocStore().write(run_id, DOC)

    snapshot = read_task_doc(run_id)

    assert snapshot.exists is True
    assert snapshot.body == DOC
    assert snapshot.tasks == tuple(parse_tasks(DOC))
    assert snapshot.tasks[0]["title"] == "文档里的标题"
    # 快照里的 hash 就是乐观锁用的那个 hash
    assert snapshot.content_hash == FileDocStore().current_hash(run_id)
    assert snapshot.content_hash == content_hash(DOC)


def test_read_task_doc_strips_front_matter_from_legacy_copies(ready):
    run_id = f"r-w4-read-legacy-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    raw = "---\nid: r-legacy-task\nkind: task\nversion: 2\n---\n" + DOC
    FileDocStore().write(run_id, raw)

    snapshot = read_task_doc(run_id)

    assert snapshot.body == DOC, "正文要剥掉旧副本残留的 front-matter"
    assert [task["task_uid"] for task in snapshot.tasks] == ["T1"]
    # hash 仍然算磁盘原文，才能当 expected_hash 用
    assert snapshot.content_hash == content_hash(raw)


def test_task_rows_falls_back_to_library_rows_without_a_document(ready):
    run_id = f"r-w4-read-fallback-{uuid.uuid4().hex[:8]}"
    ready(run_id)

    rows = task_rows(run_id, [DB_ROW])

    assert rows == (DB_ROW,)
    assert task_rows(run_id) == ()


def test_task_rows_prefers_doc_columns_over_the_table(ready):
    run_id = f"r-w4-read-merge-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    FileDocStore().write(run_id, DOC)

    (row,) = task_rows(run_id, [DB_ROW])

    # 八列都听文档的：计划期写进库的旧值不再压过文档
    assert row["title"] == "文档里的标题"
    assert row["design_section"] == "3.1"
    assert row["test_cases"] == ["TC-01"]
    assert row["wave"] == 1
    assert row["assignee"] == {"role": "qa"}
    # 文档没写 `node-key`，回落库里的；写了 `status: pending` 就按文档——执行态由
    # `SetStatus` 写回文档，读侧不再拿库里的 running 去覆盖它
    assert row["node_key"] == "dev"
    assert row["status"] == "pending"


def test_task_rows_appends_library_rows_the_doc_has_not_collected(ready):
    run_id = f"r-w4-read-extra-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    FileDocStore().write(run_id, DOC)
    extra = {**DB_ROW, "task_uid": "T9", "title": "文档还没收录的任务", "wave": 4}

    rows = task_rows(run_id, [extra, DB_ROW])

    assert [row["task_uid"] for row in rows] == ["T1", "T9"]
    assert rows[1]["title"] == "文档还没收录的任务"


def test_task_rows_uses_doc_values_when_library_has_no_row(ready):
    run_id = f"r-w4-read-doconly-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    body = DOC.replace("[ ]", "[x]").replace("status: pending", "status: done")
    FileDocStore().write(run_id, body)

    (row,) = task_rows(run_id)

    assert row["title"] == "文档里的标题"
    assert row["status"] == "done", "库里没这行时，文档就是唯一结论"
    assert row["wave"] == 1
    assert row["assignee"] == {"role": "qa"}
    assert row["node_key"] == "dev"


def test_run_detail_reads_every_column_from_the_doc(ready):
    """`GET /runs/{run_id}` 的真反转点：连执行态在内，八列一起看文档。"""
    run_id = f"r-w4-read-api-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    with session_scope() as session:
        session.add(
            Task(
                run_id=run_id,
                task_uid="T1",
                title="库里的旧标题",
                deps_json=[],
                design_section="2.9",
                test_cases_json=["OLD-01"],
                assignee_json={"role_key": "dev", "phase": "阶段一"},
                node_key="dev",
                wave=3,
                status="running",
            )
        )
        session.add(
            Task(
                run_id=run_id,
                task_uid="T9",
                title="只在库里的任务",
                deps_json=["T1"],
                design_section="9.9",
                test_cases_json=[],
                assignee_json={"role_key": "qa"},
                node_key="dev",
                wave=4,
                status="pending",
            )
        )
    FileDocStore().write(run_id, DOC)

    with TestClient(app) as client:
        detail = client.get(f"/api/runs/{run_id}").json()

    tasks = detail["tasks"]
    assert [row["task_uid"] for row in tasks] == ["T1", "T9"]
    assert set(tasks[0]) == {
        "task_uid", "title", "deps", "design_section", "test_cases",
        "assignee", "wave", "status", "node_key",
    }
    assert tasks[0]["title"] == "文档里的标题"
    assert tasks[0]["test_cases"] == ["TC-01"]
    assert tasks[0]["wave"] == 1, "波次也跟着文档走了"
    assert tasks[0]["status"] == "pending", "文档说了 pending 就是 pending，库里的 running 不再压过它"
    assert tasks[0]["assignee"] == {"role": "qa"}
    assert tasks[1]["title"] == "只在库里的任务"


def test_run_detail_without_task_doc_still_lists_library_rows(ready):
    """legacy run（没有 task.md）走老路：库行原样返回，顺序不变。"""
    run_id = f"r-w4-read-api-legacy-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    with session_scope() as session:
        session.add(
            Task(
                run_id=run_id,
                task_uid="T1",
                title="旧运行的任务",
                deps_json=[],
                design_section="1.1",
                test_cases_json=["TC-09"],
                assignee_json={"role_key": "dev"},
                node_key="dev",
                wave=1,
                status="pending",
            )
        )

    with TestClient(app) as client:
        detail = client.get(f"/api/runs/{run_id}").json()

    assert detail["tasks"] == [
        {
            "task_uid": "T1",
            "title": "旧运行的任务",
            "deps": [],
            "design_section": "1.1",
            "test_cases": ["TC-09"],
            "assignee": {"role_key": "dev"},
            "wave": 1,
            "status": "pending",
            "node_key": "dev",
        }
    ]
