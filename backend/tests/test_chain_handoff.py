r"""链路用例：想法 → … → 任务分解 → 编排（计划）→ 执行 → 交付物。

它守的是这条链的**接缝**，不是单个模块：

1. 模板直跑能从想法走到任务分解（``taskgraph`` / ``gate_tasks`` 到终态）；
2. ``POST /runs/{run_id}/plan`` 把这次运行的任务分解变成一份**校验通过**的计划；
3. ``POST /plans/{plan_id}/commit`` 建出的运行**有图快照**，且快照里既有开发节点也有交付节点；
4. 执行跑完：两个开发节点各自执行自己的任务（不是同一个任务跑两遍——内核实例按 run 缓存，
   同一波次的并发执行必须各拿各的 invocation）、任务行写回 done、``changelog`` 工件落盘。

外部 agent 用脚本化 provider 替身：正文走 ``backend/scripts/mock_provider.py`` 的脚本表，
另外真的往 workspace 写一个可跑的用例，让 ``verify`` 有东西可验。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from am_contracts.harness import HarnessResult

from app.db.base import session_scope
from app.db.models import Run, Task
from app.main import app
from app.storage import workspace_dir
from tests.test_e2e_front_half import (
    CONFIG,
    ScriptedCalls,
    ScriptedProvider,
    _create_run,
    _install,
    _snapshot,
    e2e_model,
)

PASSING_TEST = '''"""替身写的最小可跑用例。"""
import unittest


class SmokeTest(unittest.TestCase):
    def test_smoke(self) -> None:
        self.assertTrue(True)
'''


class WritingProvider(ScriptedProvider):
    """外部 agent 的替身：正文照旧走脚本表，另外真的往 workspace 写文件。"""

    name = "mock"

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def run(self, spec, on_event=None) -> HarnessResult:
        cwd = Path(spec.cwd)
        cwd.mkdir(parents=True, exist_ok=True)
        target = cwd / "test_ok.py"
        if not target.exists():
            target.write_text(PASSING_TEST, encoding="utf-8")
        self.calls.append(str(cwd))
        # 评审节点的提示词里带「评审 + verdict」；脚本表按关键词分类会把它归到别的节点，
        # 这里显式给一个 pass，让评审走通过分支（真实模型看到的是同一份系统提示）。
        prompt = spec.prompt or ""
        if "评审" in prompt and "verdict" in prompt:
            return HarnessResult(
                ok=True,
                summary=json.dumps(
                    {"verdict": "pass", "strengths": [], "issues": []}, ensure_ascii=False
                ),
                usage={"input_tokens": 0, "output_tokens": 0},
            )
        return await super().run(spec, on_event)


def _answer(client: TestClient, gate: dict) -> None:
    kind = gate.get("kind") or ""
    path = f"/api/gates/{gate['id']}"
    if kind == "clarify":
        questions = (gate.get("payload") or {}).get("questions") or []
        client.post(f"{path}/approve", json={"data": {"answers": ["以背景材料为准"] * max(1, len(questions))}})
    elif kind == "consensus":
        client.post(f"{path}/approve", json={"data": {"option": "integrate"}})
    elif kind == "escalation":
        client.post(f"{path}/approve", json={"data": {"option": "accept"}})
    else:
        response = client.post(f"{path}/approve", json={"feedback": "", "data": {}})
        assert response.status_code == 200, (gate.get("node_key"), kind, response.text)


def _drive(client: TestClient, run_id: str, *, timeout: float, until=()) -> dict:
    """一路放行，直到运行终态、或 ``until`` 里的节点全部到达终态。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = _snapshot(client, run_id)
        if snap["run"]["status"] in ("finished", "failed", "stopped"):
            return snap
        if until:
            by_key = {node["node_key"]: node for node in snap["nodes"]}
            if all(
                by_key.get(key, {}).get("status") in ("done", "failed", "skipped")
                for key in until
            ):
                return snap
        gate = next((item for item in snap["gates"] if item["status"] == "open"), None)
        if gate is not None:
            _answer(client, gate)
            continue
        time.sleep(0.05)
    raise AssertionError(f"驱动超时：{run_id}")


def test_chain_from_idea_to_delivery(monkeypatch, e2e_model) -> None:
    _install(monkeypatch, ScriptedCalls(inject_review_issue=False, cancel_second_merge=False))
    provider = WritingProvider()
    from am_harness import providers

    monkeypatch.setitem(providers._FACTORIES, "mock", lambda: provider)

    with TestClient(app) as client:
        # 第一段：想法 → 讨论 → 方案 → 评价 → 需求 → 设计 → 任务分解
        run_id = _create_run(client, CONFIG)
        snap = _drive(client, run_id, timeout=180, until=("taskgraph", "gate_tasks"))
        by_key = {node["node_key"]: node["status"] for node in snap["nodes"]}
        assert by_key["requirement"] == "done"
        assert by_key["design"] == "done"
        assert by_key["taskgraph"] == "done"
        kinds = {
            item["kind"] for item in client.get(f"/api/runs/{run_id}/artifacts").json()["items"]
        }
        assert {"idea", "proposal", "requirement", "design", "task"} <= kinds

        # 第二段：任务分解 → 编排（计划）
        planned = client.post(f"/api/runs/{run_id}/plan")
        assert planned.status_code == 201, planned.text
        payload = planned.json()
        plan_id = payload["plan"]["id"]
        assert payload["plan"]["status"] == "valid"
        assert payload["validation"]["status"] == "valid"
        assert payload["validation"]["errors"] == []
        assert len(payload["tasks"]) >= 1
        assert payload["snapshot"]["is_valid"] is True

        # 交接是幂等的：同一个运行再点一次「交给编排器」不该建出第二份计划。
        again = client.post(f"/api/runs/{run_id}/plan")
        assert again.status_code == 201, again.text
        assert again.json()["plan"]["id"] == plan_id

        # 第三段：编排 → 执行 → 交付物
        committed = client.post(f"/api/plans/{plan_id}/commit", json={"mode": "run"})
        assert committed.status_code == 200, committed.text
        exec_run = committed.json()["run_id"]

        from app.engine import snapshot as snap_mod

        topo = snap_mod.topology(exec_run)
        assert topo is not None, "计划提交建出的运行必须有图快照（ADR-0011）"
        keys = [node["node_key"] for node in topo]
        assert "dev_T1" in keys and "delivery" in keys
        assert keys.index("delivery") > keys.index("gate_accept")

        snap2 = _drive(client, exec_run, timeout=240)
        assert snap2["run"]["status"] == "finished", snap2["run"].get("error")
        statuses = {node["node_key"]: node["status"] for node in snap2["nodes"]}
        assert set(statuses.values()) == {"done"}, statuses

        # 两个开发节点各跑各的任务：并发执行不能串台（内核实例按 run 缓存）。
        with session_scope() as s:
            tasks = {
                task.task_uid: task.status
                for task in s.query(Task).filter(Task.run_id == exec_run).all()
            }
            row = s.get(Run, exec_run)
            assert row is not None and row.error is None
        assert tasks and set(tasks.values()) == {"done"}, tasks

        kinds = {
            item["kind"]
            for item in client.get(f"/api/runs/{exec_run}/artifacts").json()["items"]
        }
        assert "changelog" in kinds
        # 交付证据由系统采集后追加在模型正文之后：分支/HEAD/提交必须是真的
        from app.artifacts.store import latest_artifact, read_record

        record = latest_artifact(exec_run, "changelog")
        assert record is not None
        changelog = read_record(record) or ""
        assert "## 交付证据（系统采集）" in changelog
        assert "- 分支：`" in changelog
        assert "node:dev_T1 attempt:1" in changelog
        assert (workspace_dir(exec_run) / "test_ok.py").exists()
        assert len(provider.calls) >= 6
