"""`write_artifact("task", …)` 不再是第二条写路（W4 第 3 步的前置）。

`backend/app/artifacts/store.py` 原本给每个 kind 都拼 front-matter、写一份
`<kind>.vN.md` 再覆盖 `<kind>.md`。对 `task` 来说这是**第二套写者**：`FileDocStore`
已经把 `artifacts/task.md` 当成唯一 canonical 文件（无 front-matter、逐字节往返、
乐观锁基于原文 hash），一旦某个 AGENT 节点被配上 `config.artifact: task`，
`write_artifact` 就会把带 front-matter 的正文盖上去，DocStore 的 hash 立刻失配、
`patch` 的 `expected_hash` 永远对不上，而文件里还多了一段谁都没在管的元信息。

这条用例钉住现在的行为：**正文原样落到 canonical 文件、只多一行索引、不多出 `task.vN.md`**。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.artifacts import writer
from app.artifacts.store import adopt_artifact, read_artifact, write_artifact
from app.db.base import session_scope
from app.db.models import Artifact, Run, Workflow
from app.engine.doc_store import parse_tasks
from app.engine.doc_store_file import FileDocStore
from app.main import app

BODY = "# 任务清单\n\n- [ ] 示例任务 <!-- id: T1; deps: ; design-case: 无 -->\n"


@pytest.fixture()
def ready():
    """进 lifespan 建表，再铺一份 run 目录与 DocStore 写好的 canonical 文档。"""
    with TestClient(app) as _client:

        def _prepare(run_id: str) -> Path:
            root = storage.run_dir(run_id)
            for name in ("artifacts", "records", "workspace", "logs"):
                (root / name).mkdir(parents=True, exist_ok=True)
            with session_scope() as session:
                workflow = session.query(Workflow).order_by(Workflow.id).first()
                if workflow is None:
                    workflow = Workflow(template_key="sdlc_v1", name="测试流程", definition_json={})
                    session.add(workflow)
                    session.flush()
                session.add(
                    Run(
                        id=run_id,
                        workflow_id=workflow.id,
                        status="running",
                        idea_text="写入口守卫",
                        config_json={},
                    )
                )
            FileDocStore().write(run_id, BODY)
            adopt_artifact(run_id, "task", created_by="docstore", status="active")
            return root / "artifacts"

        yield _prepare


def test_write_artifact_for_task_goes_through_docstore(ready):
    run_id = f"r-w4-task-{uuid.uuid4().hex[:8]}"
    artifacts = ready(run_id)

    record = write_artifact(run_id, "task", BODY, created_by="agent")

    written = (artifacts / "task.md").read_text(encoding="utf-8")
    assert written == BODY, "canonical 文件必须逐字节等于正文（不带 front-matter）"
    assert not written.startswith("---"), "不能出现 front-matter"
    assert list(artifacts.glob("task.v*.md")) == [], "不该再产生 task.vN.md"
    assert record["kind"] == "task"
    assert record["path"].endswith("task.md")
    assert read_artifact(run_id, "task") == BODY
    assert [view["title"] for view in parse_tasks(BODY)] == ["示例任务"]


def test_repeated_task_writes_keep_single_physical_file(ready):
    run_id = f"r-w4-task-twice-{uuid.uuid4().hex[:8]}"
    artifacts = ready(run_id)
    body2 = BODY + "\n- [ ] 第二条 <!-- id: T2; deps: T1; design-case: 无 -->\n"

    write_artifact(run_id, "task", body2, created_by="agent")
    write_artifact(run_id, "task", body2, created_by="agent")

    assert (artifacts / "task.md").read_text(encoding="utf-8") == body2
    assert sorted(p.name for p in artifacts.iterdir()) == ["task.md"]
    with session_scope() as session:
        versions = [
            row.version
            for row in session.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == "task")
            .order_by(Artifact.version)
        ]
    # 索引行照常递增（可审计），但磁盘上始终只有一份正文
    assert versions == [1, 2, 3], versions


def test_adopted_task_artifact_carries_sha256(ready):
    """`adopt_artifact` 只补索引行，但指纹必须一起补上（P0-2 判据 3/5）。

    S5 真实 Run 里发现的那一行 `kind=task, sha256=NULL`：正文确实是 DocStore 写的、
    也进了 `file_writes` 台账，唯独 Artifact 索引行没有指纹——校验完整性时这条就漏检。
    """
    run_id = f"r-p02-task-sha-{uuid.uuid4().hex[:8]}"
    artifacts = ready(run_id)

    with session_scope() as session:
        row = (
            session.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == "task")
            .order_by(Artifact.version.desc())
            .first()
        )
        assert row is not None
        assert row.sha256 == writer.sha256_of(artifacts / "task.md")
        assert row.sha256 and len(row.sha256) == 64
