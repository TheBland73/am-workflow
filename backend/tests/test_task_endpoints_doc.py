"""三个任务端点改走文档 op（W4 第 4 步）。

`POST/PATCH/DELETE /api/runs/{run_id}/tasks` 以前是 `Task` 表上的第二套写者：改了库，
`task.md` 一点没动，读入口（`doc_read.task_rows`）随后按文档说话，两边说法不一样。
这里钉住新的写序与它的边界：

- **先文档、后库**：先读 ``content_hash`` 当乐观锁，``FileDocStore.patch`` 成功才动 ``Task``；
  库写失败就把 op 的逆操作打回去；乐观锁冲突重读重建 ops、第二次仍冲突回 409，两侧都不许变。
- **返回体键集合一个字都不改**（前端和既有调用方都按这套键读）。
- **文档装不下的列不静默丢**：``X-Doc-Ops-Skipped`` 响应头 + 事件里的 ``doc_skipped``。
- **legacy run（没有 task.md）行为不变**：三个端点照旧只写库。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.api import tasks as tasks_api
from app.db.base import session_scope
from app.db.models import Node, Run, Task, Workflow
from app.engine import node_actions
from app.engine.doc_read import read_task_doc, task_rows
from app.engine.doc_store import parse_tasks
from app.engine.doc_store_file import DocConflictError, FileDocStore
from app.engine.orchestrator import failures
from app.engine.roles import support
from app.main import app

#: 端点返回体的键集合：改这里等于改契约，必须在 PR 里说清楚。
KEYS = {"task_uid", "title", "deps", "design_section", "test_cases", "assignee", "wave", "status"}

DOC = (
    "# 任务清单\n\n"
    "- [ ] 4 落库 <!-- id: T1; deps: ; design-section: 4; test-cases: TC-01; "
    "assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
    "- [ ] 5 联调 <!-- id: T2; deps: ; design-section: 5; test-cases: TC-02; "
    "assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
)

#: 文档说 done、库说 pending：决策读点必须按文档走。
DONE_DOC = DOC.replace("status: pending", "status: done")


@pytest.fixture()
def api():
    """进 lifespan 建表；返回 ``(client, seed)``，``seed`` 铺 run 目录/行，可选落一份 task.md。"""
    with TestClient(app) as client:

        def _seed(run_id: str, *, uids: tuple[str, ...] = ("T1", "T2"),
                  doc: str | None = None, nodes: tuple[tuple[str, str, str, int], ...] = (),
                  statuses: dict[str, str] | None = None,
                  node_key: str = "dev") -> Path:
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
                    idea_text="端点走 op", config_json={},
                ))
                session.flush()
                for uid in uids:
                    session.add(Task(
                        run_id=run_id, task_uid=uid, title=f"任务 {uid}", deps_json=[],
                        design_section="4", test_cases_json=["TC-01"],
                        assignee_json={"role_key": "dev"}, node_key=node_key, wave=1,
                        status=(statuses or {}).get(uid, "pending"),
                    ))
                for key, status, kind, order in nodes:
                    session.add(Node(
                        run_id=run_id, node_key=key, type=kind, name=key, phase="execution",
                        status=status, order_index=order, config_json={},
                    ))
            if doc is not None:
                FileDocStore().write(run_id, doc)
            return root

        yield client, _seed


def _uid() -> str:
    return f"r-w4g-api-{uuid.uuid4().hex[:8]}"


def _rows(run_id: str, index: int = 0) -> dict:
    return parse_tasks(read_task_doc(run_id).body)[index]


def _db_task(run_id: str, task_uid: str) -> Task | None:
    with session_scope() as session:
        return (
            session.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == task_uid)
            .one_or_none()
        )


def _db_status(run_id: str, task_uid: str) -> str:
    row = _db_task(run_id, task_uid)
    return "" if row is None else row.status


# ------------------------------------------------------------------ create


def test_create_appends_a_doc_row_and_syncs_the_table(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)

    resp = client.post(f"/api/runs/{run_id}/tasks", json={
        "task_uid": "T3", "title": "6 验收收尾", "deps": ["T1"], "design_section": "6",
        "test_cases": ["TC-09"], "assignee": "dev", "wave": 1,
    })

    assert resp.status_code == 201, resp.text
    assert set(resp.json()) == KEYS, "返回体键集合不许变"
    body = resp.json()
    assert body["task_uid"] == "T3" and body["deps"] == ["T1"]
    assert resp.headers.get("X-Doc-Ops-Skipped") is None, "八列都装得下就不该有跳过的字段"

    rows = parse_tasks(read_task_doc(run_id).body)
    assert len(rows) == 3, "create 必须在文档末尾多一行"
    created = rows[2]
    assert created["task_uid"] == "T3"
    assert created["title"] == "6 验收收尾"
    assert created["deps"] == ["T1"], "依赖要落进 deps 列，不能只写库"
    assert created["design_section"] == "6"
    assert created["test_cases"] == ["TC-09"]
    assert created["assignee"] == "dev"
    assert created["status"] == "pending"
    assert created["wave"] == 0, "wave 填 0 = 文档没说，读侧回落库（_rewave 会立刻重算）"

    row = _db_task(run_id, "T3")
    assert row is not None
    assert row.deps_json == ["T1"] and row.wave == 2, "库照旧 _rewave"
    with session_scope() as session:
        db_rows = session.query(Task).filter(Task.run_id == run_id).order_by(Task.wave, Task.id).all()
    assert [item["wave"] for item in task_rows(run_id, db_rows)] == [1, 1, 2], "读入口按库行补齐真 wave"


def test_create_refuses_an_uid_the_document_already_carries(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, uids=("T1",), doc=DOC)

    resp = client.post(f"/api/runs/{run_id}/tasks", json={"task_uid": "T2", "title": "重复"})

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "任务 id 已存在"
    assert len(parse_tasks(read_task_doc(run_id).body)) == 2, "文档不许被写坏"


# ------------------------------------------------------------------ update


def test_update_renames_in_the_document_and_the_table_follows(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)

    resp = client.patch(f"/api/runs/{run_id}/tasks/T1", json={"title": "4 落库（改名）"})

    assert resp.status_code == 200, resp.text
    assert set(resp.json()) == KEYS
    assert _rows(run_id)["title"] == "4 落库（改名）"
    assert _db_task(run_id, "T1").title == "4 落库（改名）"


def test_update_writes_acceptance_and_status_into_the_document(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)

    resp = client.patch(f"/api/runs/{run_id}/tasks/T1",
                        json={"test_cases": ["TC-07"], "status": "done"})

    assert resp.status_code == 200, resp.text
    row = _rows(run_id)
    assert row["test_cases"] == ["TC-07"]
    assert row["status"] == "done"
    assert "status: done" in read_task_doc(run_id).body
    # done 连勾选框一起翻，人工看文档时不用再对一遍 meta
    assert read_task_doc(run_id).body.splitlines()[2].startswith("- [x] 4 落库 <!--")
    assert _db_task(run_id, "T1").status == "done"
    assert _db_task(run_id, "T1").test_cases_json == ["TC-07"]


def test_update_rewrites_the_dependency_column(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)

    resp = client.patch(f"/api/runs/{run_id}/tasks/T1", json={"deps": ["T2"]})

    assert resp.status_code == 200, resp.text
    assert _rows(run_id)["deps"] == ["T2"]
    assert _db_task(run_id, "T1").deps_json == ["T2"]
    assert _db_task(run_id, "T1").wave == 2


def test_update_reports_the_columns_the_document_cannot_hold(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)
    before = FileDocStore().read(run_id)

    resp = client.patch(f"/api/runs/{run_id}/tasks/T1",
                        json={"assignee": "qa", "design_section": "7"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["assignee"] == {"role_key": "qa"}, "库照样改"
    skipped = resp.headers["X-Doc-Ops-Skipped"]
    assert "assignee" in skipped and "design_section" in skipped, "装不下的列必须报账"
    assert FileDocStore().read(run_id) == before, "没有 op 的列不能靠含糊写文档"


# ------------------------------------------------------------------ delete


def test_delete_removes_the_doc_row_and_the_table_row(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)

    resp = client.delete(f"/api/runs/{run_id}/tasks/T2")

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"task_uid": "T2", "deleted": True}, "删除的返回体不变"
    rows = parse_tasks(read_task_doc(run_id).body)
    assert [row["task_uid"] for row in rows] == ["T1"], "文档行要消失"
    assert _db_task(run_id, "T2") is None, "库行也要消失"


def test_delete_is_refused_while_the_document_still_has_dependents(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC.replace("id: T2; deps: ;", "id: T2; deps: T1;"))

    resp = client.delete(f"/api/runs/{run_id}/tasks/T1")

    assert resp.status_code == 400, resp.text
    assert _db_task(run_id, "T1") is not None, "文档拒绝时库行不许先掉"
    assert len(parse_tasks(read_task_doc(run_id).body)) == 2


# ------------------------------------------------------------- 乐观锁 / legacy


def test_a_doc_conflict_returns_409_and_leaves_both_sides_untouched(api, monkeypatch) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id, doc=DOC)
    before = FileDocStore().read(run_id)
    calls: list[str] = []

    class _AlwaysConflict:
        def patch(self, run_id: str, ops, *, expected_hash=None):
            calls.append(run_id)
            raise DocConflictError("被别人改过")

    monkeypatch.setattr(tasks_api, "FileDocStore", _AlwaysConflict)

    resp = client.post(f"/api/runs/{run_id}/tasks", json={"task_uid": "T3", "title": "6 收尾"})

    assert resp.status_code == 409, resp.text
    assert len(calls) == 2, "冲突只重读重试一次"
    assert FileDocStore().read(run_id) == before, "文档一个字节都不许动"
    assert _db_task(run_id, "T3") is None, "文档没写成功就不许先落库"


def test_a_legacy_run_without_a_document_behaves_as_before(api) -> None:
    client, seed = api
    run_id = _uid()
    seed(run_id)

    created = client.post(f"/api/runs/{run_id}/tasks",
                          json={"task_uid": "T3", "title": "6 收尾", "deps": ["T1"]})
    assert created.status_code == 201, created.text
    assert created.headers.get("X-Doc-Ops-Skipped") is None

    updated = client.patch(f"/api/runs/{run_id}/tasks/T3", json={"status": "done"})
    assert updated.status_code == 200, updated.text
    assert _db_status(run_id, "T3") == "done"

    deleted = client.delete(f"/api/runs/{run_id}/tasks/T3")
    assert deleted.status_code == 200, deleted.text
    assert _db_task(run_id, "T3") is None

    assert read_task_doc(run_id).exists is False, "legacy run 不许被顺手造出一份任务文档"


# ---------------------------------------------------- 决策读点：文档优先


def test_revert_tasks_follows_the_document_over_a_stale_table_row(api) -> None:
    """评审阻塞/人工回退：库说 pending、文档说 done，也得真的回退（否则评审继续按 done 读）。"""
    _client, seed = api
    run_id = _uid()
    seed(run_id, doc=DONE_DOC)

    changed = failures._revert_tasks(run_id, ["T1"])

    assert changed == ["T1"], "只看库会以为已经回退过而漏改"
    assert _rows(run_id)["status"] == "pending", "文档跟着回到 pending"
    assert _db_status(run_id, "T1") == "pending"


def test_apply_snapshot_uses_the_document_status(api) -> None:
    _client, seed = api
    run_id = _uid()
    seed(run_id, doc=DONE_DOC)

    result = support.apply_snapshot(
        run_id, {"tasks": [{"task_uid": "T1", "status": "pending"}]}, scope="tasks",
    )

    assert result["tasks"] == ["T1"], "文档说 done，就不能按库的 pending 跳过"
    assert _rows(run_id)["status"] == "pending"
    assert _db_status(run_id, "T1") == "pending"


def test_invalidate_downstream_follows_the_document_status(api) -> None:
    _client, seed = api
    run_id = _uid()
    seed(run_id, uids=("T1",), doc=DONE_DOC, node_key="dev_T1",
         nodes=(("dev", "done", "DEV", 0), ("dev_T1", "done", "DEV", 1)))

    victims = support.invalidate_downstream(run_id, "dev")

    assert victims == ["dev_T1"]
    assert _rows(run_id)["status"] == "pending", "文档说 done 的任务同样要作废"
    assert _db_status(run_id, "T1") == "pending"


def test_sync_task_status_writes_the_status_back_into_the_document(api) -> None:
    _client, seed = api
    run_id = _uid()
    seed(run_id, uids=("T1",), doc=DONE_DOC, node_key="dev_T1")

    with session_scope() as session:
        node_actions._sync_task_status(session, run_id, "dev_T1", "skipped")

    assert _db_status(run_id, "T1") == "skipped"
    assert _rows(run_id)["status"] == "skipped", "跳过的任务不能在文档里还写着 done"
