"""存储目录：一条 run 一个文件夹、改根目录、搬迁、记录文件化。

锁四件事：
1. 默认根目录就是 `settings.runs_dir`，`describe()` 报可写与 run 清单；
2. 改根目录只影响之后的读写，`migrate` 能把老 run 搬过去（必须用改之前的根）；
3. records 同步把发言、门账本、索引写进 `<根>/<run_id>/records/`，且内容没变不重写；
4. 记录文件接口只放行 records 目录里的普通文件名。
"""
from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import records, storage
from app.db.base import init_db, session_scope
from app.db.models import AppSetting, Meeting, MeetingTurn, Node, Run, Workflow
from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """把存储根目录指到临时目录，避免测试写到真实 runs/。"""
    monkeypatch.setattr(storage.settings, "runs_dir", tmp_path / "runs")
    # 表要先建出来：reset_root() 会去查 app_settings
    init_db()
    storage.reset_root()
    storage._cache = None
    with TestClient(app) as test_client:
        yield test_client
    with session_scope() as s:
        s.query(AppSetting).filter(AppSetting.key == storage.STORAGE_ROOT_KEY).delete()
    storage._cache = None


def test_default_root_and_describe(client):
    info = client.get("/api/storage").json()
    assert info["root"] == info["default_root"]
    assert info["layout"].endswith("{artifacts,records,workspace,logs}")
    assert info["writable"] is True
    assert isinstance(info["runs"], list)


def _seed_run(run_id: str, idea: str) -> None:
    """runs.workflow_id 是 NOT NULL，先挂一个最小工作流。"""
    with session_scope() as s:
        workflow = (
            s.query(Workflow).filter(Workflow.template_key == "storage_fixture").one_or_none()
        )
        if workflow is None:
            workflow = Workflow(name="storage fixture", template_key="storage_fixture",
                                definition_json={})
            s.add(workflow)
            s.flush()
        s.add(Run(id=run_id, workflow_id=workflow.id, idea_text=idea, status="finished"))


def test_switch_root_keeps_old_runs(client, tmp_path):
    _seed_run("keep00000001", "旧目录里的 run")
    storage.artifacts_dir("keep00000001").mkdir(parents=True, exist_ok=True)
    (storage.artifacts_dir("keep00000001") / "idea.md").write_text("# 想法\n", encoding="utf-8")

    # 不带 migrate：只换设置，老 run 留在原处
    new_root = tmp_path / "elsewhere"
    plain = client.put("/api/storage", json={"root": str(new_root), "migrate": False}).json()
    assert plain["root"] == str(new_root)
    assert plain["runs"] == []
    assert (tmp_path / "runs" / "keep00000001").exists()

    # 带 migrate：这一次把老目录里的 run 搬过来（用改之前的根）
    moved_in = client.put(
        "/api/storage", json={"root": str(new_root), "migrate": True}
    ).json()
    assert moved_in["migrated"]["moved"] == []      # 老目录已经不是当前根，没东西可搬
    assert [item["run_id"] for item in moved_in["runs"]] == []

    # 搬回默认根：这一次是从 elsewhere 搬（空）→ 再把默认根里的 run 搬回来
    back = client.put(
        "/api/storage", json={"root": str(tmp_path / "runs"), "migrate": True}
    ).json()
    assert [item["run_id"] for item in back["runs"]] == ["keep00000001"]
    assert (tmp_path / "runs" / "keep00000001" / "artifacts" / "idea.md").exists()


def test_rejects_unwritable_root(client, tmp_path):
    """根目录落在普通文件下面（建不出来）时必须 400，而不是把设置写进去。"""
    blocker = tmp_path / "blocker.txt"
    blocker.write_text("not a dir", encoding="utf-8")
    resp = client.put("/api/storage", json={"root": str(blocker / "deep"), "migrate": False})
    assert resp.status_code == 400
    assert "目录" in resp.json()["detail"]
    assert client.get("/api/storage").json()["root"] == client.get("/api/storage").json()["default_root"]


def _seed_meeting(run_id: str) -> int:
    with session_scope() as s:
        node = Node(run_id=run_id, node_key="discuss", type="MEETING", name="多体讨论",
                    phase="discuss", status="done", assignee_json={}, deps_json=[],
                    max_attempts=3, config_json={}, order_index=1)
        s.add(node)
        s.flush()
        meeting = Meeting(run_id=run_id, node_id=node.id, node_key="discuss",
                          protocol="discussion", status="completed", phase="summary", round=1)
        s.add(meeting)
        s.flush()
        meeting_id = meeting.id
        s.add(MeetingTurn(meeting_id=meeting_id, seq=1, round=1, phase="agenda",
                          kind="facilitator_note", speaker_name="主持人",
                          content="先把范围收窄到三条。", tokens_in=11, tokens_out=22))
        s.add(MeetingTurn(meeting_id=meeting_id, seq=2, round=1, phase="positions",
                          kind="position", speaker_name="架构师",
                          content="同意，先做最小闭环。", tokens_in=13, tokens_out=31))
    return meeting_id


def test_records_sync_writes_files_once(client):
    _seed_run("recs00000001", "给待办应用定范围")
    meeting_id = _seed_meeting("recs00000001")

    first = client.post("/api/group-meetings/recs00000001/records/export").json()
    names = {item["name"] for item in first["records"]}
    assert {"README.md", "gates.md", "gates.json", f"meeting-{meeting_id}.md",
            f"meeting-{meeting_id}.jsonl"} <= names

    md = (storage.records_dir("recs00000001") / f"meeting-{meeting_id}.md").read_text(encoding="utf-8")
    assert "组会记录" in md and "架构师" in md and "33 tokens" in md and "44 tokens" in md
    jsonl = (storage.records_dir("recs00000001") / f"meeting-{meeting_id}.jsonl").read_text(encoding="utf-8")
    assert jsonl.count("\n") == 2

    again = records.sync_run("recs00000001")
    assert again["changed"] == []       # 内容没变就不重写


def test_records_sync_is_serialized_per_run(client):
    """回归：emit（事件循环）与导出接口（线程池）会并发重算同一条 run，不能撞共享临时名。"""
    _seed_run("recs00000003", "并发重算记录")
    meeting_id = _seed_meeting("recs00000003")
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            records.sync_run("recs00000003")
        except BaseException as exc:  # 收集线程内异常，回主线程断言
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    records_dir = storage.records_dir("recs00000003")
    index = json.loads((records_dir / ".index.json").read_text(encoding="utf-8"))
    assert f"meeting-{meeting_id}.md" in index and "README.md" in index
    assert not [path for path in records_dir.iterdir() if path.name.endswith(".tmp")]


def test_read_record_guards_names(client):
    _seed_run("recs00000002", "x")
    client.post("/api/group-meetings/recs00000002/records/export")

    ok = client.get("/api/group-meetings/recs00000002/records/README.md")
    assert ok.status_code == 200 and ok.json()["content"].startswith("#")

    assert client.get("/api/group-meetings/recs00000002/records/..%2Fdata%2Fam.db").status_code in (400, 404)
    assert client.get("/api/group-meetings/recs00000002/records/nope.md").status_code == 404


def test_migrate_uses_root_before_switch(tmp_path):
    """回归：先 set_root 再 migrate 会把「老根」读成新根，一个文件都搬不动。"""
    old = tmp_path / "old"
    (old / "abc000000001" / "artifacts").mkdir(parents=True)
    (old / "abc000000001" / "artifacts" / "idea.md").write_text("# 想法\n", encoding="utf-8")
    new = tmp_path / "new"

    result = storage.migrate(new, old)
    assert result["moved"] == ["abc000000001"]
    assert (new / "abc000000001" / "artifacts" / "idea.md").exists()
    assert not (old / "abc000000001").exists()
