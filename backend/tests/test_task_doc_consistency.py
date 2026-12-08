"""提交即一致：`commit_plan` 之后 `task.md` 与 `plan_tasks` 必须零漂移（W4 第 3 步的前置守卫）。

`docs/adr/0003-文档即事实源.md` 定了「文档是唯一事实源、库是索引」，但反转读路径之前，
至少要先保证**写**是一致的：一次提交写出来的 `artifacts/task.md` 与 `plan_tasks` 要对得上。

比对逻辑复用 `app.engine.doc_drift.compare_run`（纯函数，不读盘不连库），这里只负责造数据、
读文档、把 `DriftReport` 翻译成断言。

两处与 `Task` 表无关：运行期的 `tasks` 表没有 `order_index`，也**不复制** `acceptance`，
所以这条守卫只比文档与 `plan_tasks`（`doc_plan` 形态）——"文档/库两份状态"的真正对象是它。
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.base import session_scope
from app.db.models import PlanTask
from app.engine.doc_drift import compare_run
from app.engine.doc_store_file import FileDocStore
from app.main import app


def _plan_rows(plan_id: str) -> list[dict[str, Any]]:
    with session_scope() as session:
        return [
            {
                "task_uid": row.task_uid,
                "title": row.title,
                "acceptance": len(row.acceptance_json or []),
                "node_uid": row.node_uid,
                "order": row.order_index,
            }
            for row in session.scalars(
                select(PlanTask)
                .where(PlanTask.plan_id == plan_id)
                .order_by(PlanTask.order_index, PlanTask.id)
            )
        ]


def test_commit_writes_task_doc_that_matches_plan_tasks():
    """一次提交之后：`task.md` 的任务行与 `plan_tasks` 逐条对齐、顺序一致。"""
    from tests.test_golden_path import _seed_plan

    with TestClient(app) as client:
        plan_id = _seed_plan(client)
        committed = client.post(f"/api/plans/{plan_id}/commit", json={"mode": "run"})
        assert committed.status_code == 200, committed.text
        run_id = committed.json()["run_id"]

        document = FileDocStore().read(run_id)
        plan_rows = _plan_rows(plan_id)
        report = compare_run(run_id, document, plan_tasks=plan_rows, plan_id=plan_id)

    assert report.comparability == "doc_plan", report.comparability
    assert report.counts["doc"] == len(plan_rows)
    # 已知缺口（W4 第 3 步的目标）：`task.md` 的 `test-cases` 来自设计规格，
    # 而 `plan_tasks.acceptance_json` 至今是空的——文档此刻确实承载了库里没有的信息。
    # 这条断言把现状钉住：等哪天真把验收条写进 `PlanTask`，这里会红，提醒同步改反转后的读路径。
    assert report.counts["plan_acceptance"] == 0, report.counts
    assert report.counts["doc_acceptance"] > 0, report.counts
    assert report.doc_only_ids == [], f"文档有、库里没有：{report.doc_only_ids}"
    assert report.db_only_ids == [], f"库里有、文档没有：{report.db_only_ids}"
    assert report.titles["doc_vs_plan"] == [], report.titles
    assert report.node_binding["mismatches"] == [], report.node_binding
