"""单一写者（W4 第 2 步）的守卫测试：文档只在提交时出生，之后只准走 patch。

守七件事：
1. ``FileDocStore`` 的落点就是 ``artifacts/task.md``——和 ``read_artifact``/``doc_drift``
   读的是同一个目录，``records/`` 不再使用；
2. 乐观锁：``expected_hash`` 不匹配抛 ``DocConflictError``，文件字节一个都不变；
3. 文档写失败不让接口 500、也不改库状态（提交照常成功）；
4. DocStore 写出来的正文能被 ``read_artifact(run_id, "task")`` 读到（索引行补上了）；
5. 往返：写出来的文档与 PlanTask 比对 0 漂移，不报"没有解析到任务行"；
6. 幂等：第二次渲染不覆盖、不产生重复任务行；
7. 渲染清洗：标题里的保留字符不会把元信息解析歪。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi.testclient import TestClient

from app import storage
from app.artifacts.store import read_artifact
from app.db.base import session_scope
from app.db.models import PlanTask, Task
from app.engine import plan_commit
from app.engine.doc_drift import compare_run
from app.engine.doc_render import render_task_doc
from app.engine.doc_store import parse_tasks
from app.engine.doc_store_file import DocConflictError, DocStoreError, FileDocStore
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(encoding="utf-8")

TASK_TITLES = [
    "梳理目标与范围",
    "建立会话模型",
    "实现检索与知识库",
    "实现界面与交互",
    "补齐权限与安全",
    "编写测试与回归",
    "配置部署与监控",
    "输出验收与文档",
]
TASK_COUNT = len(TASK_TITLES)


def _make_store(tmp_path, monkeypatch, run_id: str = "run-1"):
    """隔离的运行根目录：``storage.run_dir`` 指到 tmp_path 下。"""
    root = tmp_path / "runs"
    (root / run_id).mkdir(parents=True)
    monkeypatch.setattr(storage, "run_dir", lambda rid, root=root: root / rid)
    return FileDocStore(), root / run_id


def _seed_tasks(plan_id: str) -> None:
    from app.engine.planner import extract_sections, normalize_node_key

    sections = extract_sections(DESIGN)
    with session_scope() as session:
        for index, title in enumerate(TASK_TITLES):
            session.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=f"T{index + 1}",
                    title=title,
                    description=(
                        "依据设计章节完成实现、边界处理与自测，产出可运行代码并保持"
                        "与上下游接口一致，失败路径有明确提示。"
                    ),
                    deps_json=[f"T{index}"] if index else [],
                    design_section=sections[index]["title"],
                    acceptance_json=["主流程有单元测试覆盖", "验收命令退出码为 0"],
                    role_key="dev",
                    node_key=normalize_node_key(None, "dev"),
                    effort="M",
                    priority="P1",
                    order_index=index,
                )
            )


def _create_plan(client: TestClient) -> str:
    created = client.post(
        "/api/plans",
        json={
            "product_name": "客户反馈收集与归类",
            "source_type": "text",
            "design_text": DESIGN,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["plan"]["id"]


def _validate(client: TestClient, plan_id: str) -> None:
    validated = client.post(f"/api/plans/{plan_id}/validate")
    assert validated.status_code == 200, validated.text
    assert validated.json()["status"] == "valid", validated.text


def _commit(client: TestClient, plan_id: str) -> dict:
    committed = client.post(
        f"/api/plans/{plan_id}/commit", json={"mode": "run", "budget_tokens": 350_000}
    )
    assert committed.status_code == 200, committed.text
    return committed.json()


def _ready_plan(client: TestClient) -> str:
    plan_id = _create_plan(client)
    _seed_tasks(plan_id)
    _validate(client, plan_id)
    return plan_id


def _plan_rows(plan_id: str) -> list[dict]:
    with session_scope() as session:
        rows = (
            session.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id)
            .order_by(PlanTask.order_index.asc())
            .all()
        )
        return [
            {
                "task_uid": row.task_uid,
                "title": row.title,
                "acceptance_json": row.acceptance_json,
                "node_uid": row.node_uid,
                "order_index": row.order_index,
            }
            for row in rows
        ]


def test_file_store_targets_artifacts_task_md(tmp_path, monkeypatch) -> None:
    """① 落点就是 ``<run>/artifacts/task.md``，且与工件读路径同一个目录。"""
    store, run_root = _make_store(tmp_path, monkeypatch)
    target = store.path("run-1")
    assert target == run_root / "artifacts" / "task.md"
    assert target.parent == storage.artifacts_dir("run-1")
    assert not (run_root / "records").exists()

    body = "# 任务清单\n\n- [ ] 写代码 <!-- id: T1; deps: ; assignee: dev -->\n"
    store.write("run-1", body)
    assert (run_root / "artifacts" / "task.md").read_text(encoding="utf-8") == body
    assert not (run_root / "records").exists()
    assert store.exists("run-1") is True


def test_stale_expected_hash_rejects_and_keeps_bytes(tmp_path, monkeypatch) -> None:
    """② 乐观锁：hash 对不上就抛 DocConflictError，文件字节保持原样。"""
    from app.engine.doc_store import RenameTask

    store, run_root = _make_store(tmp_path, monkeypatch)
    digest = store.write("run-1", "# 任务清单\n\n- [ ] 旧标题 <!-- id: T1; deps: ; assignee: dev -->\n")
    before = (run_root / "artifacts" / "task.md").read_bytes()

    try:
        store.patch("run-1", [RenameTask(0, "新标题")], expected_hash="0" * 16)
    except DocConflictError as exc:
        assert "已被改动" in str(exc)
    else:  # pragma: no cover - 走到这里说明乐观锁失效
        raise AssertionError("expected DocConflictError")

    assert (run_root / "artifacts" / "task.md").read_bytes() == before
    assert store.current_hash("run-1") == digest


def test_doc_write_failure_keeps_commit_green(monkeypatch, caplog) -> None:
    """③ 文档写失败只记 warning：接口仍 200，库照常提交，任务行不少。"""
    from app.api import plans as plans_api

    monkeypatch.setattr(plans_api.orchestrator, "start", lambda run_id: None)

    def boom(self, run_id, text):  # 替身只要签名对得上
        raise DocStoreError("磁盘满了（测试替身）")

    monkeypatch.setattr(FileDocStore, "write", boom)

    caplog.set_level(logging.WARNING, logger="am-workflow.docstore")
    with TestClient(app) as client:
        plan_id = _ready_plan(client)
        body = _commit(client, plan_id)

        run_id = body["run_id"]
        assert body["plan"]["status"] == "committed"
        assert len(body["tasks"]) == TASK_COUNT
        with session_scope() as session:
            assert session.query(Task).filter(Task.run_id == run_id).count() == TASK_COUNT
            assert session.query(PlanTask).filter(PlanTask.plan_id == plan_id).count() == TASK_COUNT
        assert not storage.artifacts_dir(run_id).joinpath("task.md").exists()

    assert any("task.md 失败" in record.getMessage() for record in caplog.records)


def test_committed_doc_is_readable_via_read_artifact(monkeypatch) -> None:
    """④ 提交写出 task.md 的同时补了索引行，``read_artifact`` 读到同一份正文。"""
    from app.api import plans as plans_api

    monkeypatch.setattr(plans_api.orchestrator, "start", lambda run_id: None)
    with TestClient(app) as client:
        plan_id = _ready_plan(client)
        run_id = _commit(client, plan_id)["run_id"]

        body = read_artifact(run_id, "task")
        assert body is not None
        assert body.startswith("# 任务清单")
        assert "- [ ] 建立会话模型 <!-- id: T2; deps: T1;" in body
        assert storage.artifacts_dir(run_id).joinpath("task.md").read_text(encoding="utf-8") == body

        parsed = parse_tasks(body)
        assert [item["task_uid"] for item in parsed] == [f"T{index + 1}" for index in range(TASK_COUNT)]


def test_committed_doc_round_trips_against_plan_rows(monkeypatch) -> None:
    """⑤ 往返：文档 ↔ PlanTask 0 漂移，不再出现"没有解析到任务行"。"""
    from app.api import plans as plans_api

    monkeypatch.setattr(plans_api.orchestrator, "start", lambda run_id: None)
    with TestClient(app) as client:
        plan_id = _ready_plan(client)
        run_id = _commit(client, plan_id)["run_id"]

        doc_text = read_artifact(run_id, "task") or ""
        report = compare_run(run_id, doc_text, plan_tasks=_plan_rows(plan_id), plan_id=plan_id)

        assert report.counts["doc"] == TASK_COUNT
        assert report.counts["plan"] == TASK_COUNT
        assert report.doc_only_ids == []
        assert report.db_only_ids == []
        assert report.categories() == {
            "id_doc_only": 0,
            "id_db_only": 0,
            "renamed": 0,
            "acceptance": 0,
            "order": 0,
            "node_binding": 0,
            "duplicates": 0,
        }
        assert not any("没有解析到任务行" in note for note in report.notes)


def test_second_materialize_keeps_doc_and_task_rows(monkeypatch) -> None:
    """⑥ 幂等：再渲染一次既不覆盖文档，也不产生重复任务行。"""
    from app.api import plans as plans_api

    monkeypatch.setattr(plans_api.orchestrator, "start", lambda run_id: None)
    with TestClient(app) as client:
        plan_id = _ready_plan(client)
        run_id = _commit(client, plan_id)["run_id"]

        path = storage.artifacts_dir(run_id) / "task.md"
        before = path.read_bytes()
        assert plan_commit.materialize_task_doc(run_id, plan_id) is False
        assert path.read_bytes() == before

        with session_scope() as session:
            tasks = session.query(Task).filter(Task.run_id == run_id).all()
            uids = [task.task_uid for task in tasks]
            assert uids == [f"T{index + 1}" for index in range(TASK_COUNT)]
            assert len(set(uids)) == TASK_COUNT


def test_render_survives_reserved_characters() -> None:
    """⑦ 渲染清洗：标题里的 ``;``/``<!--``/换行不会把元信息解析歪。"""
    rows = [
        {
            "task_uid": "T1",
            "title": "收口写;顺便 <!-- 注释 --> 换\n行",
            "deps": [],
            "design_section": "第 2 章;边界",
            "acceptance": ["退出码 0, 无残留", ""],
            "role_key": "dev",
        }
    ]
    text = render_task_doc(rows)
    parsed = parse_tasks(text)
    assert len(parsed) == 1
    assert parsed[0]["task_uid"] == "T1"
    assert parsed[0]["design_section"] == "第 2 章 边界"
    assert parsed[0]["test_cases"] == ["退出码 0，无残留"]
    assert parsed[0]["assignee"] == "dev"
    assert parsed[0]["title"] == "收口写 顺便 注释 换 行"
