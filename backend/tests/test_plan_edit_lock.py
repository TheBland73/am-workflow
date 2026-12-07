"""编排结构编辑锁：运行中锁图、暂停也要 fork、运行结束放行，只读接口不受影响。"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Plan, PlanTask, Run, Workflow, new_run_id
from app.engine.templates import seed_defaults
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(encoding="utf-8")
# ADR-0011：拓扑在建 Run 时就定格到 `graph.snapshot.json`，所以暂停不等于"这张图还能改"。
LOCK_MESSAGE = "这条计划有未结束的运行，改图必须 fork"

TASK_TITLES = [
    "梳理目标与范围", "建立会话模型", "实现检索与知识库", "实现界面与交互",
    "补齐权限与安全", "编写测试与回归", "配置部署与监控", "输出验收与文档",
]


def seed_tasks(plan_id: str, count: int = 8) -> None:
    from app.engine.planner import extract_sections, normalize_node_key

    sections = extract_sections(DESIGN)
    with session_scope() as session:
        for index in range(count):
            session.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=f"T{index + 1}",
                    title=TASK_TITLES[index],
                    description=(
                        "依据设计章节完成实现、边界处理与自测，产出可运行代码并保证"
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
    init_db()
    seed_defaults()
    created = client.post("/api/plans", json={
        "product_name": "客户反馈收集与归类",
        "source_type": "text",
        "design_text": DESIGN,
    })
    assert created.status_code == 201, created.text
    return created.json()["plan"]["id"]


def _attach_run(plan_id: str, status: str = "running") -> str:
    """给计划挂一条运行记录；计划本身保持 valid，好让「暂停后能改」说得清。"""
    seed_defaults()
    run_id = new_run_id()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        s.add(
            Run(
                id=run_id,
                workflow_id=wf.id,
                status=status,
                idea_text="编辑锁测试运行",
                plan_id=plan_id,
                plan_version=1,
            )
        )
        plan = s.get(Plan, plan_id)
        plan.run_id = run_id
    return run_id


def _set_run_status(run_id: str, status: str) -> None:
    with session_scope() as s:
        s.get(Run, run_id).status = status


def _task_title(plan_id: str, task_uid: str) -> str:
    with session_scope() as s:
        task = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid == task_uid)
            .one()
        )
        return task.title


def _prepare(monkeypatch) -> TestClient:
    from app.engine.flow import orchestrator

    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)
    return TestClient(app)


# ---------------------------------------------------------------- 运行中锁图
def test_structure_writes_are_rejected_while_running(monkeypatch) -> None:
    with _prepare(monkeypatch) as client:
        plan_id = _create_plan(client)
        seed_tasks(plan_id)
        validated = client.post(f"/api/plans/{plan_id}/validate")
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "valid"
        _attach_run(plan_id, status="running")

        patched = client.patch(f"/api/plans/{plan_id}/tasks/T1", json={"title": "改个标题"})
        assert patched.status_code == 409, patched.text
        assert patched.json()["detail"]["code"] == "fork_required"
        assert patched.json()["detail"]["message"] == LOCK_MESSAGE
        assert _task_title(plan_id, "T1") == TASK_TITLES[0]

        created_node = client.post(
            f"/api/plans/{plan_id}/nodes", json={"name": "实现位", "type_key": "agent.task"}
        )
        assert created_node.status_code == 409, created_node.text

        added_task = client.post(f"/api/plans/{plan_id}/tasks", json={
            "title": "补一个任务",
            "description": "描述够长，避免被校验规则挡住，这里只是编辑锁测试用的占位文本。",
            "role_key": "dev",
        })
        assert added_task.status_code == 409, added_task.text

        layout = client.patch(
            f"/api/plans/{plan_id}/layout", json={"positions": {"T1": {"x": 10, "y": 20}}}
        )
        assert layout.status_code == 409, layout.text

        dep = client.post(f"/api/plans/{plan_id}/deps", json={"source": "T2", "target": "T4"})
        assert dep.status_code == 409, dep.text

        # 只读接口不能被拦
        assert client.get(f"/api/plans/{plan_id}").status_code == 200
        assert client.get(f"/api/plans/{plan_id}/nodes").status_code == 200
        assert client.get(f"/api/plans/{plan_id}/snapshots").status_code == 200


def test_paused_run_also_requires_fork(monkeypatch) -> None:
    """暂停不解除锁：那次运行仍按旧拓扑跑，改图只能 fork（ADR-0011）。"""
    with _prepare(monkeypatch) as client:
        plan_id = _create_plan(client)
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/validate").status_code == 200
        run_id = _attach_run(plan_id, status="running")
        assert client.patch(
            f"/api/plans/{plan_id}/tasks/T1", json={"title": "运行中"}
        ).status_code == 409

        _set_run_status(run_id, "paused")
        paused = client.patch(f"/api/plans/{plan_id}/tasks/T1", json={"title": "暂停后改的标题"})
        assert paused.status_code == 409, paused.text
        assert paused.json()["detail"]["code"] == "fork_required"
        assert _task_title(plan_id, "T1") == TASK_TITLES[0]

        node = client.post(
            f"/api/plans/{plan_id}/nodes", json={"name": "实现位", "type_key": "agent.task"}
        )
        assert node.status_code == 409, node.text
        assert client.patch(
            f"/api/plans/{plan_id}/layout", json={"positions": {"T1": {"x": 10, "y": 20}}}
        ).status_code == 409


def test_finished_run_allows_structure_writes(monkeypatch) -> None:
    with _prepare(monkeypatch) as client:
        plan_id = _create_plan(client)
        seed_tasks(plan_id)
        assert client.post(f"/api/plans/{plan_id}/validate").status_code == 200
        run_id = _attach_run(plan_id, status="running")
        _set_run_status(run_id, "finished")

        patched = client.patch(f"/api/plans/{plan_id}/tasks/T1", json={"title": "结束后改的标题"})
        assert patched.status_code == 200, patched.text
        assert _task_title(plan_id, "T1") == "结束后改的标题"
