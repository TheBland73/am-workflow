"""W5 换芯验收：三条黄金路径（计划落地起跑 / 人工门挂起续跑 / 评审返工回流）。

守的是 `docs/adr/0002-执行内核边界.md`「接 LangGraph 前必须有什么」那条前提：
换掉执行内核之后，下面这些**从外部可观测**的行为必须仍然成立。用例只依赖 HTTP 契约、
落库结果与事件流，不依赖任何内核内部结构——所以内核换成 LangGraph，这些断言应该原样通过。

与既有用例的分工（避免重复造）：
- 会议级决策回流（discuss 复议 → proposal v2 → review 第二轮）与会话恢复已由
  `tests/test_e2e_front_half.py` 覆盖；本文件不重复会议协议。
- `test_golden_human_gate_*` 盯的是人工门**门外可见状态**（run 挂起、门对象、事件流）
  与决策后继续推进；会议内确认点（kind=clarify/roster/consensus）由 `tests/test_gates.py` 覆盖。
- `test_golden_review_rework_*` 是 `tests/test_review.py::test_review_block_resets_targets_then_passes`
  的窄化补充：那条盯 round / targets / escalated 三个引擎契约，这条只钉它没盯的两点——
  返工指令（feedback 原文）真的写回目标节点、第二轮通过后 run 真的走到 finished。
- `test_golden_manifest_ledger_records_node_outputs` 对应 ADR 里「run_manifests 表记录节点
  产出与输入指纹」这一条前提。该账本由 W5a（feat/w5a-manifest）交付，尚未合入本基线，
  因此用 `xfail(strict=False)` 记录：合入后自动 XPASS，届时去掉标记即可。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, PlanTask, Run, Task, Workflow, new_run_id
from app.engine import orchestrator as orch_mod
from app.engine import plan_generation as plan_gen
from app.engine.events import load_events
from app.engine.orchestrator import Orchestrator
from app.engine.planner import extract_sections
from app.engine.templates import seed_defaults
from app.llm.types import Message, StreamEvent, Usage
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
DESIGN = (BACKEND_DIR / "tests" / "fixtures" / "designs" / "chat-product.md").read_text(encoding="utf-8")
TITLES = [
    "Feedback intake form", "Conversation model", "Keyword search", "Category and priority",
    "Permission and rate limits", "Unit and regression tests", "Monitoring panel", "README and demo",
]
# 评审第一轮阻塞时引擎拼给目标节点的返工指令：summary + 阻塞项数（见 failures._handle_review_block）
BLOCK_SUMMARY = "接口错误处理缺失"
REWORK_FEEDBACK = f"{BLOCK_SUMMARY}（1 个阻塞项）"


# ---------------------------------------------------------------- 离线执行 / 离线模型


async def _ok_execute(ctx) -> dict:
    """把任意节点直接判成成功：黄金用例只关心调度、门与回流这些编排行为。"""
    return {"summary": "ok", "verdict": "pass"}


class _FakePlanAdapter:
    """按脚本回一份计划 JSON 的离线适配器：不碰网络，也不碰真实模型。"""

    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[dict] = []

    async def stream(self, messages, tools=None, params=None):
        self.calls.append({"messages": messages, "tools": tools, "params": params})
        text = json.dumps(self.payload, ensure_ascii=False)
        yield StreamEvent(kind="text_delta", text=text)
        yield StreamEvent(kind="usage", usage=Usage(input_tokens=500, output_tokens=500))
        yield StreamEvent(kind="done", message=Message(role="assistant", content=text), finish_reason="stop")


class _FakePlanPool:
    """只实现 generate_plan 用到的那几个方法：选模型、取适配器、拿并发槽。"""

    def __init__(self, adapter: _FakePlanAdapter) -> None:
        self.adapter = adapter
        # id 留空：plan.model_id 可空，用例不需要真的建一条 ModelEntry
        self.model = SimpleNamespace(
            id=None, model_name="golden-plan", display_name="Golden Plan",
            context_window=65536, max_output_tokens=8192, cap_json=True, provider="golden",
        )

    def pick_role_model(self, role: str):
        return self.model

    def adapter_for(self, model):
        assert model is self.model
        return self.adapter

    async def slot(self, provider):
        return asyncio.Semaphore(1)


def _plan_payload() -> dict:
    """模型该回的那份计划：8 个任务 + 一条依赖链，满足 validate_plan 的全部硬约束。"""
    sections = extract_sections(DESIGN)
    tasks = []
    for index, title in enumerate(TITLES):
        tasks.append({
            "uid": f"T{index + 1}",
            "title": title,
            "description": "Implement the task end to end, including error paths and tests.",
            "deps": [f"T{index}"] if index else [],
            "design_section": sections[index]["title"],
            "acceptance": ["unit tests pass", "no new dependency"],
            "role": "dev",
            "effort": "M",
            "priority": "P1",
        })
    return {"product": "Golden path demo", "summary": "八段任务链", "tasks": tasks}


# ---------------------------------------------------------------- 轮询与断言工具


def _wait_for(predicate, *, timeout: float = 20.0, interval: float = 0.02, note: str = ""):
    """轮询到 predicate 返回真值为止；超时把「最后观测」带进断言消息。

    行程里没有固定 sleep：后台推进有多快就多快结束，慢的时候最多等 timeout。
    """
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"等待超时（{timeout:g}s）：{note or '条件未满足'}；最后观测={last!r}")


def _nodes(detail: dict) -> dict:
    return {node["node_key"]: node for node in detail["nodes"]}


def _status(detail: dict, node_key: str):
    node = _nodes(detail).get(node_key)
    return node["status"] if node else None


def _wait_run_until(client: TestClient, run_id: str, predicate, *, timeout: float = 25.0, note: str = ""):
    def ready():
        detail = client.get(f"/api/runs/{run_id}").json()
        return detail if predicate(detail) else None

    return _wait_for(ready, timeout=timeout, note=note or f"运行 {run_id} 推进")


def _event_types(client: TestClient, run_id: str) -> list[str]:
    items = client.get(f"/api/runs/{run_id}/events/history").json()["items"]
    return [item["type"] for item in items]


def _wait_plan_settled(client: TestClient, plan_id: str, timeout: float = 25.0) -> dict:
    def settled():
        data = client.get(f"/api/plans/{plan_id}").json()
        return data if data["plan"]["status"] not in {"draft", "generating", "validating"} else None

    return _wait_for(settled, timeout=timeout, note="计划生成落库")


# ---------------------------------------------------------------- 建数据


def _create_plan(client: TestClient, product: str = "Golden path demo") -> str:
    created = client.post("/api/plans", json={
        "product_name": product, "source_type": "text", "design_text": DESIGN,
    })
    assert created.status_code == 201, created.text
    return created.json()["plan"]["id"]


def _seed_plan(client: TestClient) -> str:
    """直接把 8 条任务写进库再校验：第 2 条用例要的是执行面，不需要再跑一次生成。"""
    plan_id = _create_plan(client, product="Human gate demo")
    sections = extract_sections(DESIGN)
    with session_scope() as session:
        for index in range(8):
            session.add(PlanTask(
                plan_id=plan_id, task_uid=f"T{index + 1}", title=TITLES[index],
                description="Implement the task end to end, including error paths and tests.",
                deps_json=[f"T{index}"] if index else [],
                design_section=sections[index]["title"],
                acceptance_json=["unit tests pass", "no new dependency"],
                role_key="dev", effort="M", priority="P1", order_index=index,
            ))
    validated = client.post(f"/api/plans/{plan_id}/validate")
    assert validated.status_code == 200, validated.text
    return plan_id


def _bare_run() -> str:
    """最简运行：一条 task 记录 + 待用例替换的节点图，不经过任何 API 建运行。

    本用例可以脱离 TestClient 单独跑，所以表结构与内置模板要自己先备好。
    """
    init_db()
    seed_defaults()
    with session_scope() as session:
        workflow = session.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        session.add(Run(id=run_id, workflow_id=workflow.id, status="running", idea_text="golden path"))
        session.add(Task(
            run_id=run_id, task_uid="T1", title="Task one", deps_json=[], design_section="",
            test_cases_json=[], wave=1, status="done", assignee_json={"role": "dev"},
        ))
    return run_id


def _replace_nodes(run_id: str, specs: list[dict]) -> None:
    with session_scope() as session:
        session.query(Node).filter(Node.run_id == run_id).delete()
        for index, spec in enumerate(specs):
            session.add(Node(
                run_id=run_id, node_key=spec["key"], type=spec.get("type", "AGENT"),
                name=spec.get("name", spec["key"]), phase=spec.get("phase", "execution"),
                status=spec.get("status", "pending"), deps_json=spec.get("deps", []),
                wave=spec.get("wave", 1), max_attempts=spec.get("max_attempts", 2),
                config_json=spec.get("config", {}), order_index=index,
            ))


def _node(run_id: str, key: str) -> Node:
    with session_scope() as session:
        return session.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()


def _spy_feedback(monkeypatch) -> list[dict]:
    """记录每次节点状态改写里的 feedback 原文。

    节点跑成功后 `_run_attempt` 会 clear_feedback，事后查库看不到返工指令，
    只能在改写的当下把它截下来——这不是测内部实现，而是测「返工指令必须传下去」。
    """
    seen: list[dict] = []
    original = Orchestrator._update_node

    def spy(self, node_id, *, status, feedback=None, **kwargs):
        seen.append({"node_id": node_id, "status": status, "feedback": feedback})
        return original(self, node_id, status=status, feedback=feedback, **kwargs)

    monkeypatch.setattr(Orchestrator, "_update_node", spy)
    return seen


# ---------------------------------------------------------------- 用例 1：计划生成 → 提交 → 起跑


def test_golden_plan_generate_commit_and_start(monkeypatch) -> None:
    """想法 → 计划（可提交的 DAG）→ commit 成 Run → 编排器把首节点推到终态。

    这是换内核后最容易被打破的一条：生成、编译、提交、调度任一环节换了实现，
    只要「计划→运行」这条链子断了，用户看到的就是一个永远 created 的运行。
    """
    adapter = _FakePlanAdapter(_plan_payload())
    monkeypatch.setattr(plan_gen, "pool", _FakePlanPool(adapter))
    monkeypatch.setattr(orch_mod, "execute_node", _ok_execute)

    with TestClient(app) as client:
        plan_id = _create_plan(client)
        started = client.post(f"/api/plans/{plan_id}/generate")
        assert started.status_code == 202, started.text

        plan = _wait_plan_settled(client, plan_id)
        # 契约：生成结果必须通过 validate_plan，否则计划不可提交（status=valid 是提交的前置条件）
        assert plan["plan"]["status"] == "valid", plan.get("snapshot")
        assert adapter.calls, "计划生成没有调用模型适配器"

        tasks = plan["tasks"]
        # 契约：计划至少 3 个任务，否则「节点图」退化成一个节点，DAG 语义没有意义
        assert len(tasks) >= 3
        uids = {task["task_uid"] for task in tasks}
        # 契约：任务依赖闭包——每条依赖都必须落在同一计划的任务集合里（没有悬空引用）
        assert any(task["deps"] for task in tasks), "依赖全空说明生成没接上计划结构"
        dangling = [(task["task_uid"], dep) for task in tasks for dep in task["deps"] if dep not in uids]
        assert not dangling, f"悬空依赖：{dangling}"

        nodes = {item["node_uid"] for item in client.get(f"/api/plans/{plan_id}/nodes").json()["items"]}
        edges = client.get(f"/api/plans/{plan_id}/edges").json()["items"]
        assert nodes and edges, "生成后没有编译出节点图"
        # 契约：节点图闭包——每条边的两端都在节点集合里（DAG 编辑器与运行时都靠这条）
        loose = [(e["from_node"], e["to_node"]) for e in edges
                 if e["from_node"] not in nodes or e["to_node"] not in nodes]
        assert not loose, f"悬空边：{loose}"

        committed = client.post(f"/api/plans/{plan_id}/commit", json={"mode": "run"})
        assert committed.status_code == 200, committed.text
        run_id = committed.json()["run_id"]

        detail = _wait_run_until(
            client, run_id, lambda d: _status(d, "dev_T1") == "done", note="首个任务节点到达终态",
        )
        # 契约：提交后运行必须自己跑起来，不能停在 created（换内核最容易漏的就是「谁去启动」）
        assert detail["run"]["status"] != "created"

        with session_scope() as session:
            run = session.get(Run, run_id)
            assert run is not None
            # 契约：Run 与 Plan 的绑定（含版本与定义指纹），恢复与追溯都靠这三列
            assert run.plan_id == plan_id
            assert run.status != "created"
            assert (run.plan_version or 0) >= 1
            assert run.definition_hash

            node_rows = {n.node_key: n for n in session.query(Node).filter(Node.run_id == run_id)}
            task_rows = {t.task_uid: t for t in session.query(Task).filter(Task.run_id == run_id)}
            for plan_task in session.query(PlanTask).filter(PlanTask.plan_id == plan_id):
                # 契约：编译把任务归到计划节点上（node_uid 回填），提交再把它带进运行时
                assert plan_task.node_uid
                assert task_rows[plan_task.task_uid].node_key == plan_task.node_key
                node = node_rows[f"dev_{plan_task.task_uid}"]
                assert node.config_json["task_uid"] == plan_task.task_uid
                assert node.config_json["node_uid"] == plan_task.node_uid
                assert node.deps_json == [f"dev_{dep}" for dep in plan_task.deps_json]

        # 契约：整条链子跑完后停在人工门或正常收尾——不是 failed，也不是还在 created
        detail = _wait_run_until(
            client, run_id, lambda d: d["run"]["status"] in {"waiting_human", "finished"},
            note="提交的运行停到稳定态",
        )
        assert detail["run"]["status"] in {"waiting_human", "finished"}


# ---------------------------------------------------------------- 用例 2：人工门挂起 → 决策 → 继续


def test_golden_human_gate_suspends_and_resumes(monkeypatch) -> None:
    """跑到 human.gate 挂起 → 门通过 → 运行继续推进。

    换内核后最危险的回归是「门变成了纯 UI 状态」：库里挂着 waiting_human，
    但决策写回去没人唤醒调度器，Run 永远停在原地。
    """
    monkeypatch.setattr(orch_mod, "execute_node", _ok_execute)

    with TestClient(app) as client:
        plan_id = _seed_plan(client)
        committed = client.post(f"/api/plans/{plan_id}/commit", json={"mode": "run"})
        assert committed.status_code == 200, committed.text
        run_id = committed.json()["run_id"]

        gate = _wait_for(
            lambda: next(
                (g for g in client.get("/api/gates", params={"run_id": run_id}).json()["items"]
                 if g["status"] == "open"),
                None,
            ),
            note="人工门打开",
        )
        detail = _wait_run_until(
            client, run_id, lambda d: d["run"]["status"] == "waiting_human", note="运行挂起等人",
        )
        # 契约：人工门打开时 run 必须是 waiting_human，节点必须是 waiting_human
        gate_node = _nodes(detail)["gate_accept"]
        assert gate_node["id"] == gate["node_id"]
        assert gate_node["status"] == "waiting_human"

        types = _event_types(client, run_id)
        # 契约：门外可见事件是 gate_requested（本仓事件名），且此刻还没有决策事件
        assert "gate_requested" in types
        assert "gate_decided" not in types

        approved = client.post(
            f"/api/gates/{gate['id']}/approve",
            json={"decided_by": "human", "feedback": "验收通过"},
        )
        assert approved.status_code == 200, approved.text

        detail = _wait_run_until(
            client, run_id,
            lambda d: _status(d, "gate_accept") == "done" and d["run"]["status"] != "waiting_human",
            note="门通过后节点离开 waiting_human",
        )
        # 契约：决策后运行离开 waiting_human（回到 running 或直接收尾）
        assert detail["run"]["status"] in {"running", "finished"}
        detail = _wait_run_until(
            client, run_id, lambda d: d["run"]["status"] == "finished", note="运行收尾到 finished",
        )
        assert detail["run"]["status"] == "finished"

        types = _event_types(client, run_id)
        # 契约：决策事件入流水（换内核后审计链不能断）
        assert "gate_decided" in types

        with session_scope() as session:
            row = session.get(Gate, gate["id"])
            # 契约：门对象的最终态与决策人落库，重启后仍可审计
            assert row.status == "approved"
            assert row.decided_by == "human"
            assert row.decided_at is not None
            open_gates = session.query(Gate).filter(
                Gate.run_id == run_id, Gate.status == "open",
            ).count()
            assert open_gates == 0


# ---------------------------------------------------------------- 用例 3：评审阻塞 → 返工 → 第二轮通过


def test_golden_review_rework_contract(monkeypatch) -> None:
    """只看回流契约：目标节点被打回 pending（带返工指令）、轮次 +1、第二轮通过后收尾。

    与 `tests/test_review.py::test_review_block_resets_targets_then_passes` 的分工：
    那条用例盯 round / targets / escalated 三个引擎字段；这条补它没盯的两点——
    feedback 原文真的写回目标节点（换内核后「为什么重跑」不能丢），以及第二轮通过后
    run 真的走到 finished（不能卡在 running）。
    """
    run_id = _bare_run()
    _replace_nodes(run_id, [
        {"key": "dev_T1", "wave": 1, "config": {"task_uid": "T1"}},
        {"key": "verify", "type": "VERIFY", "wave": 2, "deps": ["dev_T1"]},
        {"key": "review", "type": "REVIEW", "wave": 3, "deps": ["verify"],
         "config": {"round": 1, "max_rounds": 2}},
    ])
    calls = {"review": 0}

    async def fake_execute(ctx):
        if ctx.type != "REVIEW":
            return {"summary": "ok"}
        calls["review"] += 1
        if calls["review"] == 1:
            return {"summary": BLOCK_SUMMARY, "verdict": "block", "issues": 1,
                    "blocking": 1, "targets": ["T1"]}
        return {"summary": "通过", "verdict": "pass", "issues": 0, "blocking": 0, "targets": []}

    monkeypatch.setattr(orch_mod, "execute_node", fake_execute)
    seen = _spy_feedback(monkeypatch)
    asyncio.run(Orchestrator()._loop(run_id))

    review = _node(run_id, "review")
    dev = _node(run_id, "dev_T1")
    # 契约：第二轮评审通过后，目标节点与评审节点都回到 done
    assert review.status == "done"
    assert dev.status == "done"
    # 契约：评审轮次 +1 落在评审节点 config 上（换内核后轮次计数不能丢）
    assert review.config_json["round"] == 2

    # 契约：返工指令原文写回目标节点，且是「打回 pending」而不是别的状态
    resets = [item for item in seen if item["node_id"] == dev.id and item["feedback"]]
    assert resets, "评审阻塞没有把返工指令写回目标节点"
    assert resets[0]["status"] == "pending"
    assert resets[0]["feedback"] == REWORK_FEEDBACK

    with session_scope() as session:
        # 契约：第二轮通过后 run 收尾到 finished，不再停在 running
        assert session.get(Run, run_id).status == "finished"
        # 契约：返工是真的重跑了一次（两次 attempt），不是只把状态改回 done
        attempts = session.query(NodeAttempt).filter(NodeAttempt.node_id == dev.id).count()
    assert attempts == 2

    blocked = [event for event in load_events(run_id) if event["type"] == "review_blocked"]
    # 契约：回流事件入流水，且轮次/目标/是否升级三个字段齐全（前端与审计都读它）
    assert len(blocked) == 1
    payload = blocked[0]["payload"]
    assert (payload["round"], payload["max_rounds"]) == (1, 2)
    assert payload["targets"] == ["T1"]
    assert payload["escalated"] is False


# ---------------------------------------------------------------- 账本契约（W5a 交付）


@pytest.mark.xfail(
    strict=False,
    reason="run_manifests 账本由 W5a（feat/w5a-manifest）交付，尚未合入本基线；合入后本用例自动 XPASS",
)
def test_golden_manifest_ledger_records_node_outputs(monkeypatch) -> None:
    """契约：节点跑完后 run_manifests 至少留一行（节点、尝试号、输入/输出指纹）。

    ADR 0002 把这张表列为「接 LangGraph 前必须有什么」的第一条：换内核后 resume/recover
    只能靠账本回答「这个节点当时算了什么、输入变没变」。本用例只要求「跑过就有记录」，
    不约束记录内容的具体形状。
    """
    from app.db.models import Manifest

    run_id = _bare_run()
    _replace_nodes(run_id, [{"key": "dev_T1", "wave": 1, "config": {"task_uid": "T1"}}])
    monkeypatch.setattr(orch_mod, "execute_node", _ok_execute)
    asyncio.run(Orchestrator()._loop(run_id))

    with session_scope() as session:
        rows = session.query(Manifest).filter(Manifest.run_id == run_id).all()
    assert [(row.node_key, row.attempt) for row in rows] == [("dev_T1", 1)]
