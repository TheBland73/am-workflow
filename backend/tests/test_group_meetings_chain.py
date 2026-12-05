"""组会链路：模板节点图完整 / 设计·分解节点产出工件 / 门默认值 / 交接成计划。

对应「想法 → 多体讨论 → 建设方案 → 多方评价 → 需求规格 → 设计规格 → 任务分解 →
任务编排 → 执行 → 交付」这条链路。这里不跑真实模型：设计/分解节点用替身回复，
重点锁四件事：
1. 模板把 idea 到 delivery 的节点与边都写全了（deps、type_key、artifact、inputs）；
2. 设计/分解节点真的能产出通过校验的工件，任务工件能被 taskgraph 解析成 Task 行；
3. 门默认值：方案确认/需求确认停人，设计审查/任务图确认默认 auto；
4. 组会跑出的任务图能交接成一条可编译的 plan（幂等）。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, Plan, Task
from app.engine import params as params_module
from app.engine import runners
from app.engine.orchestrator import orchestrator
from app.engine.runners import NodeContext
from app.engine.templates import seed_defaults, workflow_definition
from app.main import app

IDEA = "组会：讨论一个小团队协作工具的第一版范围"
MEMBERS = ["architect", "ux", "qa"]
CHAIN = ["idea", "discuss", "gate_proposal", "review", "gate_review", "requirement",
         "confirm", "gate_requirement", "design", "gate_design", "tasks", "taskgraph",
         "trace_check", "gate_tasks", "expand_exec", "verify", "delivery"]

DESIGN = """# 设计规格

## 1 概述与目标
本设计把小组协作工具拆成反馈收集、议题归档与到期提醒三个模块，目标是先跑通最小闭环，
所有模块共用一个 SQLite 库，便于本地演示与回归测试。

## 2 模块划分
反馈模块负责收集、去重与校验；归档模块负责把反馈聚合到议题；提醒模块负责到期通知与站内信。

## 3 数据与接口
核心表 feedback(id, topic, body, created_at)；接口 `POST /feedback` 写入，`GET /topics` 列出议题。

## 4 关键流程
用户提交反馈 → 去重校验 → 归档到议题 → 到期提醒；每一步失败都写结构化日志。

## 5 失败与回退
写入失败重试两次并落错误日志；提醒失败降级为站内信，不阻塞反馈主链路。

## 6 测试策略
单元测试覆盖去重与归档规则，集成测试覆盖从提交到提醒的完整链路，接口用 TestClient 断言。

## 7 需求映射
R1 收集反馈 → 2 模块划分；R2 归档议题 → 3 数据与接口；R3 到期提醒 → 4 关键流程。
"""

TASK = """# 开发任务

- [ ] 实现反馈收集与去重 <!-- id: T1; deps: ; design-section: 2 模块划分; assignee: dev -->
  交付物：feedback 模块与单元测试。验收：重复反馈只落一条，测试全绿。

- [ ] 实现议题归档与到期提醒 <!-- id: T2; deps: T1; design-section: 3 数据与接口; assignee: dev -->
  交付物：归档与提醒逻辑。验收：提交反馈后能查到议题，到期提醒有记录。

两条任务覆盖设计第 2、3 章，先做反馈收集再做归档与提醒，保证每一步都能独立验证。
"""


def _client(monkeypatch) -> TestClient:
    init_db()
    seed_defaults()
    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)
    return TestClient(app)


def _create(client: TestClient, **extra) -> str:
    payload = {"idea": IDEA, "members": [{"role_key": key} for key in MEMBERS], **extra}
    response = client.post("/api/group-meetings", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["run_id"]


def _ctx(run_id: str, node_key: str) -> NodeContext:
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == node_key).one()
        return NodeContext(
            run_id=run_id, node_id=node.id, node_key=node.node_key, type=node.type,
            name=node.name, phase=node.phase, config=dict(node.config_json or {}),
            assignee=dict(node.assignee_json or {}), attempt_id=0, attempt_no=1,
            feedback=None, idea=IDEA)


def _fake_agent(monkeypatch, text: str) -> list[dict]:
    calls: list[dict] = []

    async def fake_run_agent(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(content=text, steps=1, stopped_by="final")

    monkeypatch.setattr(runners, "run_agent", fake_run_agent)
    monkeypatch.setattr(runners.pool, "pick_node_model",
                        lambda config, role: SimpleNamespace(
                            id=1, model_name="mock-fast", display_name="Mock Fast",
                            context_window=32768, max_output_tokens=4096, cap_tools=True))
    return calls


def _set_node(run_id: str, key: str, status: str) -> None:
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()
        node.status = status


# ---------------- A. 模板节点图 ----------------
def test_template_covers_idea_to_delivery(monkeypatch) -> None:
    with _client(monkeypatch):
        definition = workflow_definition("group_meeting")
    nodes = {item["key"]: item for item in definition["nodes"]}
    assert list(nodes) == CHAIN
    deps = {key: item["deps"] for key, item in nodes.items()}
    assert deps["design"] == ["gate_requirement"]
    assert deps["gate_design"] == ["design"]
    assert deps["tasks"] == ["gate_design"]
    assert deps["taskgraph"] == ["tasks"]
    assert deps["trace_check"] == ["taskgraph"]      # 守卫节点串在任务图与人工确认门之间
    assert deps["gate_tasks"] == ["trace_check"]     # 守卫先跑完，人工门才开
    assert deps["expand_exec"] == ["gate_tasks"]
    assert deps["verify"] == ["expand_exec"]
    assert deps["delivery"] == ["verify"]
    types = {key: item["type"] for key, item in nodes.items()}
    assert types["design"] == "AGENT"
    assert types["gate_design"] == "HUMAN_GATE"
    assert types["tasks"] == "AGENT"
    assert types["taskgraph"] == "TASKGRAPH"
    assert types["expand_exec"] == "TASKGRAPH"
    assert types["verify"] == "VERIFY"
    assert types["delivery"] == "AGENT"
    # 模板阶段与节点阶段都要能表达完整链路
    phases = [item["key"] for item in definition["phases"]]
    assert phases == ["idea", "discussion", "proposal", "review", "requirement",
                      "design", "tasks", "execution", "delivery"]


def test_design_and_tasks_nodes_declare_artifacts(monkeypatch) -> None:
    with _client(monkeypatch):
        definition = workflow_definition("group_meeting")
    nodes = {item["key"]: item for item in definition["nodes"]}
    design = nodes["design"]
    assert design["config"]["artifact"] == "design"
    assert design["config"]["inputs"] == ["requirement", "proposal"]
    assert design["assignee"]["role"] == "design"
    assert design["type_key"] == "agent.task"
    assert int(design.get("max_attempts") or 3) == 3
    tasks = nodes["tasks"]
    assert tasks["config"]["artifact"] == "task"
    assert tasks["config"]["inputs"] == ["design", "requirement"]
    assert tasks["assignee"]["role"] == "task_breaker"
    assert nodes["taskgraph"]["config"] == {"mode": "parse"}
    assert nodes["expand_exec"]["config"] == {"mode": "expand"}
    assert nodes["verify"]["config"]["dynamic"] is True
    assert nodes["delivery"]["config"]["artifact"] == "changelog"


# ---------------- B. 门默认值 ----------------
def test_gate_defaults_stop_only_at_key_points(monkeypatch) -> None:
    from app.api import group_meetings as api

    # 兜底表现在是空表：判定者交给 automation_levels 的等级预设；硬写
    # {"proposal": "human", "review": "auto"} 会把 L1 的 review=human 盖掉。
    assert api.DEFAULT_CHECKPOINTS == {}
    with _client(monkeypatch):
        definition = workflow_definition("group_meeting")
    for level in ("L1", "L2"):
        preset = definition["automation_levels"][level]
        assert preset["design_gate"] == "model"
        assert preset["tasks_gate"] == "model"
    l3 = definition["automation_levels"]["L3"]
    assert l3["design_gate"] == "auto"
    assert l3["tasks_gate"] == "auto"
    run_config = {"automation": {"level": "L1"}}
    assert params_module.decider_for(run_config, definition, "proposal") == "human"
    assert params_module.decider_for(run_config, definition, "requirement") == "human"
    assert params_module.decider_for(run_config, definition, "design_gate") == "model"
    assert params_module.decider_for(run_config, definition, "tasks_gate") == "model"
    assert params_module.decider_for(run_config, definition, "review") == "human"


# ---------------- C. 设计 / 分解节点产出工件 ----------------
def test_design_node_writes_artifact_and_moves_stage(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)
        _fake_agent(monkeypatch, DESIGN)
        result = asyncio.run(runners._run_doc_agent(_ctx(run_id, "design")))
        _set_node(run_id, "design", "done")
        body = client.get(f"/api/group-meetings/{run_id}").json()
    assert result["artifact"]["kind"] == "design"
    assert "v1" in result["summary"]
    design_artifact = next(item for item in body["artifacts"] if item["kind"] == "design")
    assert design_artifact["title"] == "设计规格"
    assert design_artifact["node_key"] == "design"
    assert body["stage"] == "design_gate"        # 设计已产出 → 停在设计审查门


def test_tasks_node_writes_parseable_task_artifact(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)
        _fake_agent(monkeypatch, TASK)
        asyncio.run(runners._run_doc_agent(_ctx(run_id, "tasks")))
        graph = asyncio.run(runners._run_taskgraph(_ctx(run_id, "taskgraph")))
        with session_scope() as s:
            rows = (s.query(Task).filter(Task.run_id == run_id)
                    .order_by(Task.task_uid.asc()).all())
            uids = [row.task_uid for row in rows]
            deps = {row.task_uid: list(row.deps_json or []) for row in rows}
            waves = {row.task_uid: row.wave for row in rows}
    assert graph["summary"].startswith("任务图已构建：2")
    assert uids == ["T1", "T2"]
    assert deps == {"T1": [], "T2": ["T1"]}
    assert waves["T1"] < waves["T2"]


# ---------------- D. 组会 → 计划交接 ----------------
def test_handoff_creates_compilable_plan(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)
        _fake_agent(monkeypatch, DESIGN)
        asyncio.run(runners._run_doc_agent(_ctx(run_id, "design")))
        _set_node(run_id, "design", "done")
        _fake_agent(monkeypatch, TASK)
        asyncio.run(runners._run_doc_agent(_ctx(run_id, "tasks")))
        asyncio.run(runners._run_taskgraph(_ctx(run_id, "taskgraph")))

        first = client.post(f"/api/group-meetings/{run_id}/plan")
        assert first.status_code == 201, first.text
        body = first.json()
        assert body["created"] is True
        assert body["compiled"] is True, body
        assert body["task_count"] == 2
        assert body["nodes"] >= 6 and body["edges"] >= 6

        again = client.post(f"/api/group-meetings/{run_id}/plan").json()
        assert again["plan_id"] == body["plan_id"]
        assert again["created"] is False
        detail = client.get(f"/api/plans/{body['plan_id']}").json()
    with session_scope() as s:
        plan = s.get(Plan, body["plan_id"])
        assert plan.run_id == run_id
        assert plan.status == "valid"
        assert plan.source_ref == f"{run_id}:design"
    assert [task["task_uid"] for task in detail["tasks"]] == ["T1", "T2"]


def test_handoff_requires_design_and_tasks(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)
        response = client.post(f"/api/group-meetings/{run_id}/plan")
    assert response.status_code == 400
    assert "任务图" in response.json()["detail"]


# ---------------- E. 老 run 与鲁棒性 ----------------
def test_old_run_without_tail_nodes_stays_done(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)
        with session_scope() as s:
            rows = (s.query(Node).filter(Node.run_id == run_id,
                                         Node.node_key.in_(["design", "gate_design", "tasks",
                                                            "taskgraph", "gate_tasks",
                                                            "expand_exec", "verify",
                                                            "delivery"])).all())
            for row in rows:
                s.delete(row)
            node = s.query(Node).filter(Node.run_id == run_id,
                                        Node.node_key == "gate_requirement").one()
            s.add(Gate(run_id=run_id, node_id=node.id, status="approved",
                       payload_json={}, decision_json={}, kind=None))
        body = client.get(f"/api/group-meetings/{run_id}").json()
    assert body["stage"] == "done"
    assert len(body["stages"]) == 12
    tail = {item["key"]: item["state"] for item in body["stages"]}
    assert tail["design"] == "pending" and tail["delivery"] == "pending"


def test_verify_dynamic_rejects_zero_tests() -> None:
    """语义收紧后：0 测试是失败，不再是可容忍跳过；环境缺命令仍按跳过处理。"""
    assert not runners._is_dynamic_skip("Ran 0 tests in 0.000s\n\nNO TESTS RAN")
    assert runners._is_dynamic_skip("'python' is not recognized as an internal command")
    assert not runners._is_dynamic_skip("AssertionError: boom")
