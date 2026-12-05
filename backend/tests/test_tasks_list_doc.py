"""`GET /api/runs/{run_id}/tasks` 的读侧：文档优先，缺行／缺文档回落库。

写侧已经在 PR#125 改走 op（先文档后库），但读侧 `list_tasks` 仍 `query(Task)`，
于是「文档说 done、库说 pending」时，界面看到的状态和门／返工决策看到的状态会不一致。
这里钉住四条：

- 文档与库一致时，返回体与旧实现**逐字段相同**（键集合不变、顺序仍按 wave/id）。
- 文档说 done、库说 pending 时，返回体给 done。
- 文档里多出一行（库还没有）时，它能出现在列表里，且排在库行之后。
- 文档不存在（legacy run）时，行为与旧实现完全一致。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.db.base import session_scope
from app.db.models import Run, Task, Workflow
from app.main import app

KEYS = {"task_uid", "title", "deps", "design_section", "test_cases", "assignee", "wave", "status"}

DOC = (
    "# 任务清单\n\n"
    "- [ ] 4 落库 <!-- id: T1; deps: ; design-section: 4; test-cases: TC-01; "
    "assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
    "- [ ] 5 联调 <!-- id: T2; deps: T1; design-section: 5; test-cases: TC-02; "
    "assignee: dev; wave: 2; status: pending; node-key: dev -->\n"
)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _seed(run_id: str, *, doc: str | None, statuses: dict[str, str] | None = None,
          extra_tasks: tuple[tuple[str, str, int], ...] = ()) -> Path:
    """建 run 目录与两行 ``Task``；``doc`` 非空时写一份 ``task.md``。"""
    root = storage.run_dir(run_id)
    for name in ("artifacts", "records", "workspace", "logs"):
        (root / name).mkdir(parents=True, exist_ok=True)
    marks = statuses or {}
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
        for uid, title, wave in [("T1", "4 落库", 1), ("T2", "5 联调", 2), *extra_tasks]:
            session.add(Task(
                run_id=run_id, task_uid=uid, title=title, deps_json=[],
                design_section="", test_cases_json=[], assignee_json={"role": "dev"},
                wave=wave, status=marks.get(uid, "pending"),
            ))
    if doc is not None:
        (root / "artifacts" / "task.md").write_text(doc, encoding="utf-8", newline="")
    return root


def test_returns_same_shape_as_before(client):
    run_id = f"lst-{uuid.uuid4().hex[:8]}"
    _seed(run_id, doc=DOC)
    items = client.get(f"/api/runs/{run_id}/tasks").json()["items"]
    assert [i["task_uid"] for i in items] == ["T1", "T2"]
    assert set(items[0]) == KEYS
    assert items[0]["title"] == "4 落库" and items[0]["assignee"] == {"role": "dev"}
    assert items[1]["deps"] == ["T1"] and items[1]["wave"] == 2


def test_doc_status_wins_over_db(client):
    run_id = f"lst-{uuid.uuid4().hex[:8]}"
    _seed(run_id, doc=DOC.replace("status: pending", "status: done"),
          statuses={"T1": "pending", "T2": "pending"})
    items = client.get(f"/api/runs/{run_id}/tasks").json()["items"]
    assert [i["status"] for i in items] == ["done", "done"]


def test_doc_only_row_is_listed_after_db_rows(client):
    run_id = f"lst-{uuid.uuid4().hex[:8]}"
    extra_doc = DOC + (
        "- [ ] 6 补测 <!-- id: T3; deps: T2; design-section: 6; test-cases: TC-03; "
        "assignee: dev; wave: 3; status: pending; node-key: dev -->\n"
    )
    _seed(run_id, doc=extra_doc)
    items = client.get(f"/api/runs/{run_id}/tasks").json()["items"]
    assert [i["task_uid"] for i in items] == ["T1", "T2", "T3"]
    assert items[2]["wave"] == 3


def test_legacy_run_without_doc_reads_db(client):
    run_id = f"lst-{uuid.uuid4().hex[:8]}"
    _seed(run_id, doc=None, statuses={"T1": "done", "T2": "pending"})
    items = client.get(f"/api/runs/{run_id}/tasks").json()["items"]
    assert [i["status"] for i in items] == ["done", "pending"]
    assert [i["title"] for i in items] == ["4 落库", "5 联调"]
