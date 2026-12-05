"""返工语义（P2-3）与恢复环防护（P2-4）的锁定用例。

锁四件事：

1. ``fix_prompt`` 的骨架是契约：固定前缀 ``【失败证据】``、失败命令、``输出（截断 4000 字）：``
   + 截断后的输出、固定结尾要求；缺字段写「未提供」而不是崩。
2. verify 失败后**不**把 run 标 finished、也**不**原地重试：它停在 ``pending`` 等返工，
   ``fix_<task_uid>`` 节点拿证据去修（依赖方向是 verify 依赖 fix，否则调度会死锁）。
3. fix 跑完 → verify 的依赖重新满足 → 回流复跑；连续第 2 次验证失败转升级门，
   门载荷里带 fix 历史与证据摘要。
4. 同一 error_code 连续第 3 次升级 → run ``failed``、现场冻结、**不再** request_gate。

造数与 ``tests/test_verify_gates.py``、``tests/test_retry_budget.py`` 一致：
``init_db() + seed_defaults()`` 走 conftest 指向的临时库与临时 runs 目录。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

import app.engine.gates as gates_module
from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, Run, Task, Workflow, new_run_id
from app.engine.orchestrator import Orchestrator
from app.engine.orchestrator import repair
from app.engine.templates import seed_defaults
from app.storage import run_dir, workspace_dir

#: verify 节点真实的配置命令（本用例不真跑它，只当证据里的"失败命令"）。
VERIFY_CMD = 'python -m pytest -q'
#: 失败文案：首行是命令、其后是输出尾巴；和 runners/verify.py 抛出的形状一致。
MESSAGE = (
    "验证命令失败：python -m pytest -q\n"
    "E   AssertionError: 1 failed, 3 passed\n"
    "E   assert {\"total\": 1} == {\"total\": 2}\n"
    "退出码：1"
)
#: 非 verify 的普通节点失败文案（P2-4 用它反复触发同一个 error_code）。
AGENT_MESSAGE = "Agent 在第 12 步以 max_steps 结束，未调用 finish 声明完成，视为未完成"


def _run_with_verify() -> tuple[str, int]:
    """造一条 run：design(done) → verify(running) + 两个待办任务。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  idea_text="返工语义")
        s.add(run)
        s.flush()
        design = Node(run_id=run.id, node_key="design", type="AGENT", name="设计",
                      phase="design", status="done", order_index=10)
        verify = Node(run_id=run.id, node_key="verify", type="VERIFY", name="验证",
                      phase="execution", status="running", deps_json=["design"],
                      config_json={"type_key": "verify.command", "command": VERIFY_CMD},
                      order_index=20, max_attempts=3)
        s.add_all([design, verify])
        for uid in ("T1", "T2"):
            s.add(Task(run_id=run.id, task_uid=uid, title=f"任务 {uid}", wave=1,
                       status="pending"))
        s.flush()
        return run.id, verify.id


def _run_with_agent() -> tuple[str, int]:
    """造一条 run：只有一个普通 AGENT 节点（P2-4 的熔断现场）。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        workflow = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  idea_text="恢复环防护")
        s.add(run)
        s.flush()
        node = Node(run_id=run.id, node_key="agent", type="AGENT", name="执行",
                    phase="execution", status="running", assignee_json={"role": "dev"},
                    deps_json=[], config_json={"type_key": "agent.task"},
                    order_index=10, max_attempts=3)
        s.add(node)
        s.flush()
        return run.id, node.id


def _exhaust(node_id: int, times: int) -> None:
    """写 ``times`` 条失败收据：把真实重试预算用光（预算只数真实尝试）。"""
    with session_scope() as s:
        for index in range(times):
            s.add(NodeAttempt(node_id=node_id, attempt_no=index + 1, status="failed",
                              error="历史失败"))


def _nodes(orchestrator: Orchestrator, run_id: str) -> dict[str, dict]:
    return {node["node_key"]: node for node in orchestrator._load(run_id)[1]}


def _node(orchestrator: Orchestrator, run_id: str, key: str) -> dict:
    return _nodes(orchestrator, run_id)[key]


def _status(node_id: int) -> str:
    with session_scope() as s:
        return s.get(Node, node_id).status


def _config(node_id: int) -> dict:
    with session_scope() as s:
        return dict(s.get(Node, node_id).config_json or {})


def _run_row(run_id: str) -> Run:
    with session_scope() as s:
        return s.get(Run, run_id)


def _gates(node_id: int) -> list[Gate]:
    with session_scope() as s:
        return list(s.query(Gate).filter(Gate.node_id == node_id).order_by(Gate.id.asc()).all())


def _fail(orchestrator: Orchestrator, run_id: str, key: str, attempt_no: int,
          message: str = MESSAGE, fatal: bool = False) -> None:
    """驱动一次失败流：attempt_id 传 0（库里没有这条收据，_fail_attempt 会跳过）。"""
    node = _node(orchestrator, run_id, key)
    asyncio.run(orchestrator._handle_failure(run_id, node, 0, attempt_no, message, fatal))


# ---------------- P2-3：证据拼装 ----------------

def test_fix_prompt_has_fixed_prefix_and_truncates_output_to_4000() -> None:
    """前缀、命令、截断标记、固定结尾四段都在，输出确实截在 4000 字。"""
    prompt = repair.fix_prompt({
        "command": VERIFY_CMD, "exit_code": 1,
        "output": "E" * 5000, "tasks": ["T1", "T2"],
    })
    assert prompt.startswith(repair.EVIDENCE_HEAD + "命令：" + VERIFY_CMD)
    assert "退出码：1" in prompt
    assert "影响任务：T1、T2" in prompt
    marker = f"输出（截断 {repair.OUTPUT_LIMIT} 字）："
    assert marker in prompt
    body = prompt.split(marker, 1)[1].split("【要求】", 1)[0].strip()
    assert len(body) == 4000
    assert set(body) == {"E"}
    assert prompt.rstrip().endswith(repair.REQUIREMENT_TAIL)


def test_fix_prompt_fills_missing_fields_with_placeholder() -> None:
    """字段全缺时不崩：占位「未提供」，骨架照旧。"""
    prompt = repair.fix_prompt({})
    assert prompt.startswith(repair.EVIDENCE_HEAD)
    assert prompt.count("未提供") >= 3
    assert prompt.rstrip().endswith(repair.REQUIREMENT_TAIL)


def test_error_code_ignores_volatile_numbers() -> None:
    """同一类失败的 error_code 必须相同，否则「连续升级」永远数不到 3。"""
    first = repair.error_code("Agent 在第 12 步以 max_steps 结束，未调用 finish 声明完成")
    second = repair.error_code("Agent 在第 7 步以 max_steps 结束，未调用 finish 声明完成")
    other = repair.error_code("验证命令失败：python -m pytest -q")
    assert first == second
    assert first != other


# ---------------- P2-3：verify 失败 → fix 节点 ----------------

def test_verify_failure_opens_fix_nodes_and_parks_verify() -> None:
    """verify 失败后：开 fix_<uid>、证据进提示词、verify 停 pending、不开门、不判死。"""
    run_id, verify_id = _run_with_verify()
    orchestrator = Orchestrator()
    _fail(orchestrator, run_id, "verify", 1)

    assert _status(verify_id) == "pending"
    assert _run_row(run_id).status == "running"
    assert _gates(verify_id) == []                       # 第一次失败不开门

    nodes = _nodes(orchestrator, run_id)
    # 依赖方向：verify 依赖 fix（fix 跑完 verify 才会重新 ready），而不是反过来
    assert nodes["verify"]["deps"] == ["design", "fix_T1", "fix_T2"]
    for uid in ("T1", "T2"):
        fix = nodes[f"fix_{uid}"]
        assert fix["type"] == "AGENT"
        assert fix["assignee"] == {"role": "dev"}
        assert fix["config"]["task_uid"] == uid
        assert fix["deps"] == ["design"]
        assert fix["config"]["prompt"].startswith(repair.EVIDENCE_HEAD)
        assert VERIFY_CMD in fix["config"]["prompt"]
        assert fix["config"]["evidence"]["exit_code"] == "1"
    history = _config(verify_id)["repair_history"]
    assert [entry["fix_nodes"] for entry in history] == [["fix_T1", "fix_T2"]]
    assert _config(verify_id)["repair_round"] == 1


def test_fix_nodes_done_makes_verify_ready_again() -> None:
    """fix 跑完 → verify 依赖重新满足 → 回流复跑（不另造一套状态机）。"""
    run_id, verify_id = _run_with_verify()
    orchestrator = Orchestrator()
    _fail(orchestrator, run_id, "verify", 1)

    nodes = _nodes(orchestrator, run_id)
    assert orchestrator._deps_done(nodes["verify"], list(nodes.values())) is False

    with session_scope() as s:
        for uid in ("T1", "T2"):
            row = (s.query(Node)
                   .filter(Node.run_id == run_id, Node.node_key == f"fix_{uid}")
                   .one())
            row.status = "done"

    nodes = _nodes(orchestrator, run_id)
    assert orchestrator._deps_done(nodes["verify"], list(nodes.values())) is True
    assert nodes["verify"]["status"] == "pending"
    assert _status(verify_id) == "pending"


def test_second_verify_failure_escalates_with_fix_history() -> None:
    """连续第 2 次验证失败：不再开第二个 fix，转升级门且载荷带 fix 历史与证据摘要。"""
    run_id, verify_id = _run_with_verify()
    orchestrator = Orchestrator()
    _fail(orchestrator, run_id, "verify", 1)
    # 两轮真实失败已经烧掉：用收据把预算计数抬到 2（第 2 次验证失败）
    _exhaust(verify_id, 2)
    _fail(orchestrator, run_id, "verify", 2)

    gates = _gates(verify_id)
    assert len(gates) == 1
    gate = gates[0]
    assert gate.status == "open"
    assert gate.kind == "escalation"
    payload = dict(gate.payload_json or {})
    assert payload["targets"] == ["verify"]
    assert payload["fix_history"][0]["fix_nodes"] == ["fix_T1", "fix_T2"]
    assert payload["evidence"]["command"] == VERIFY_CMD
    assert payload["evidence"]["error_code"]
    assert _status(verify_id) == "waiting_human"
    assert _run_row(run_id).status == "waiting_human"
    # 没有第二个 fix 节点，也没有第二份证据提示词
    nodes = _nodes(orchestrator, run_id)
    assert [key for key in nodes if key.startswith(repair.FIX_PREFIX)] == ["fix_T1", "fix_T2"]


# ---------------- P2-4：同一 error_code 连续第 3 次升级 ----------------

def test_third_same_code_escalation_freezes_scene_and_stops_requesting_gate(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """第 3 次同码升级：run failed + 现场冻结 + 不再 request_gate（重启后计数仍在）。"""
    run_id, node_id = _run_with_agent()
    _exhaust(node_id, 3)                        # 预算用光：直接走"预算用完"分支
    calls: list[tuple] = []
    real_request_gate = gates_module.request_gate

    def spy(*args, **kwargs):
        calls.append(args)
        return real_request_gate(*args, **kwargs)

    monkeypatch.setattr(gates_module, "request_gate", spy)

    orchestrator = Orchestrator()
    _fail(orchestrator, run_id, "agent", 1, AGENT_MESSAGE)
    _fail(orchestrator, run_id, "agent", 2, AGENT_MESSAGE)
    assert len(calls) == 2
    assert _gates(node_id)[0].status == "open"

    # 模拟进程重启：新实例、重新从库里读计数
    restarted = Orchestrator()
    _fail(restarted, run_id, "agent", 3, AGENT_MESSAGE)

    assert len(calls) == 2                      # 第 3 次没有再 request_gate
    assert len(_gates(node_id)) == 1            # 也没有多出一扇门
    run = _run_row(run_id)
    assert run.status == "failed"
    assert "同一错误码连续 3 次升级，已冻结现场：" in (run.error or "")
    assert repair.error_code(AGENT_MESSAGE) in run.error
    assert _status(node_id) == "failed"
    assert _config(node_id)["escalation_streak"]["count"] == 3

    frozen = Path(run_dir(run_id)) / "frozen"
    scene = frozen / "agent-attempt3"
    assert scene.is_dir()
    assert (scene / "MANIFEST.jsonl").exists()
    assert (scene / "FREEZE.json").exists()
    last_output = frozen / "agent-last-output.txt"
    assert last_output.read_text(encoding="utf-8") == AGENT_MESSAGE


def test_freeze_copies_manifest_and_key_files_but_skips_huge_ones() -> None:
    """冻结口径：小文件抄正文、超大文件只记清单；FREEZE.json 记下 error_code 与次数。"""
    run_id, node_id = _run_with_agent()
    workspace = Path(workspace_dir(run_id))
    (workspace / "main.py").write_text("print('broken')\n", encoding="utf-8")
    (workspace / "dump.bin").write_bytes(b"0" * (repair_limit := 300 * 1024))
    _exhaust(node_id, 3)
    orchestrator = Orchestrator()
    for attempt in (1, 2, 3):
        _fail(orchestrator, run_id, "agent", attempt, AGENT_MESSAGE)

    scene = Path(run_dir(run_id)) / "frozen" / "agent-attempt3"
    assert (scene / "main.py").read_text(encoding="utf-8") == "print('broken')\n"
    assert not (scene / "dump.bin").exists()          # 超大文件不抄正文
    rows = [json.loads(line) for line in
            (scene / "MANIFEST.jsonl").read_text(encoding="utf-8").splitlines() if line]
    manifest = {row["path"]: row for row in rows}
    assert manifest["main.py"]["copied"] is True
    assert manifest["dump.bin"] == {"path": "dump.bin", "bytes": repair_limit, "copied": False}
    freeze = json.loads((scene / "FREEZE.json").read_text(encoding="utf-8"))
    assert freeze["error_code"] == repair.error_code(AGENT_MESSAGE)
    assert freeze["streak"] == 3


def test_changed_error_code_restarts_the_streak() -> None:
    run_id, node_id = _run_with_agent()
    _exhaust(node_id, 3)
    orchestrator = Orchestrator()
    _fail(orchestrator, run_id, "agent", 1, AGENT_MESSAGE)
    _fail(orchestrator, run_id, "agent", 2, "工具调用失败：write_file 写入被拒绝")
    _fail(orchestrator, run_id, "agent", 3, "工具调用失败：write_file 写入被拒绝")

    assert _status(node_id) == "waiting_human"
    assert _run_row(run_id).status == "waiting_human"
    assert _config(node_id)["escalation_streak"]["count"] == 2
    assert not (Path(run_dir(run_id)) / "frozen").exists()
