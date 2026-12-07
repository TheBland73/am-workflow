"""提交即派生：`commit_plan` 之后 `task.md` 逐字节等于 `plan_tasks` 的那一次渲染（P2-3 守卫）。

`docs/adr/0003-文档即事实源.md` 定了「文档是唯一事实源、库是索引」。P2-3 把方向钉成**单向**：
库行 → 文档只在提交那一刻发生一次（`app.engine.plan_commit.materialize_task_doc`），此后
文档只说自己的话；没有任何模块拿两边的差异去"对齐"——所以这里不再做三方比对，只断言一件事：

    artifacts/task.md  ==  render_task_doc(plan_tasks 按 order_index 排好、取六列)

两处与运行期的 `tasks` 表无关：`Task` 没有 `order_index`，也**不复制** `acceptance`。
`node_key` / `wave` / `status` 不参与首次渲染（它们属于执行态，见 `app.engine.doc_render`
的模块注释），文档里留占位、读侧回落库 —— 这条守卫顺带把"首渲染只有六列"钉住。
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.base import session_scope
from app.db.models import PlanTask
from app.engine.doc_render import render_task_doc
from app.engine.doc_store_file import FileDocStore
from app.engine.tasks import parse_tasks
from app.main import app


def _plan_rows(plan_id: str) -> list[dict[str, Any]]:
    """`materialize_task_doc` 取的那六列，顺序与它一致（`order_index`, `id`）。"""
    with session_scope() as session:
        return [
            {
                "task_uid": row.task_uid,
                "title": row.title,
                "deps": list(row.deps_json or []),
                "design_section": row.design_section,
                "acceptance": list(row.acceptance_json or []),
                "role_key": row.role_key,
            }
            for row in session.scalars(
                select(PlanTask)
                .where(PlanTask.plan_id == plan_id)
                .order_by(PlanTask.order_index, PlanTask.id)
            )
        ]


def test_commit_writes_task_doc_that_matches_plan_tasks(monkeypatch):
    """一次提交之后：`task.md` 就是 `plan_tasks` 的一次渲染，没有第二份解释。

    编排器不在这里启动：它一跑起来就会把 `plan_tasks.status` 改成 done，而 `task.md`
    是提交那一刻的快照——两边本来就不该再相等。这条守卫要钉的是「提交时那一次渲染」，
    所以把执行挡掉，只留提交路径。
    """
    from app.engine.flow import orchestrator
    from tests.test_golden_path import _seed_plan

    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)

    with TestClient(app) as client:
        plan_id = _seed_plan(client)
        committed = client.post(f"/api/plans/{plan_id}/commit", json={"mode": "run"})
        assert committed.status_code == 200, committed.text
        run_id = committed.json()["run_id"]

        document = FileDocStore().read(run_id)
        plan_rows = _plan_rows(plan_id)

    # 逐字节：文档不是"看起来一致"，而是同一批行渲染出来的那一份。
    assert document == render_task_doc(plan_rows)

    parsed = parse_tasks(document)
    assert [item["task_uid"] for item in parsed] == [row["task_uid"] for row in plan_rows]
    assert [item["title"] for item in parsed] == [row["title"] for row in plan_rows]
    assert [item["deps"] for item in parsed] == [row["deps"] for row in plan_rows]
    # 验收条已经写进 `PlanTask.acceptance_json`（原先只活在文档里），所以两侧逐条相等，
    # 不再需要"文档多带信息"的豁免断言；这条一旦再出现不对称就是回退。
    assert [item["test_cases"] for item in parsed] == [
        row["acceptance"] for row in plan_rows
    ]
