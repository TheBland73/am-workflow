"""升级门 approve 必须真正重置"同因"记忆：点一次「通过」= 重新买一整轮重试预算。

现场 run df1209a8dff3：review 节点失败 → 开升级门（feedback 是失败原因原文）→ 人点「通过」
→ 重跑仍报同一句原因 → ``_escalation_repeated`` 立刻判真 → 节点 failed、run failed。
两处根因：
1. 升级门 approve 分支只写了 ``retry_baseline``，没写 ``last_human_retry_at``；
2. 判据逐字比较 feedback，且不处理"时间戳秒级、decided_at 带微秒"的截断——
   于是同一次 approve 自己就成了"人已经处理过、还是不行"的证据。

本文件锁住修复后的顺序：预算还有 → 重试；预算用完 → 只再转一次人工，不判死。
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, Run, Workflow, new_run_id
from app.engine.gates import decide_gate, open_gate_for_run, request_gate
from app.engine.orchestrator import Orchestrator
from app.engine.orchestrator.failures import _attempts_used
from app.engine.templates import seed_defaults

MESSAGE = "超过最大步数 16，Agent 未声明完成"


# ---------------- 造数与读取 helper ----------------
def _new_run(status: str = "running") -> str:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status=status, idea_text="升级门重试预算"))
    return run_id


def _add_node(run_id: str, *, key: str = "review", status: str = "waiting_human",
              max_attempts: int = 3, config: dict | None = None) -> int:
    with session_scope() as s:
        node = Node(run_id=run_id, node_key=key, type="AGENT", name=f"节点 {key}",
                    phase="test", status=status, max_attempts=max_attempts,
                    config_json=dict(config or {}), order_index=0)
        s.add(node)
        s.flush()
        return node.id


def _exhaust(node_id: int, times: int) -> None:
    """写真实执行过的失败收据（不是重启留下的空转收据）。"""
    with session_scope() as s:
        used = s.query(NodeAttempt).filter(NodeAttempt.node_id == node_id).count()
        for index in range(times):
            s.add(NodeAttempt(node_id=node_id, attempt_no=used + index + 1,
                              status="failed", error=MESSAGE))


def _receipt(node_id: int, attempt_no: int) -> int:
    with session_scope() as s:
        row = NodeAttempt(node_id=node_id, attempt_no=attempt_no, status="failed",
                          error=MESSAGE)
        s.add(row)
        s.flush()
        return row.id


def _config(node_id: int) -> dict:
    with session_scope() as s:
        return dict(s.get(Node, node_id).config_json or {})


def _set_config(node_id: int, config: dict) -> None:
    with session_scope() as s:
        s.get(Node, node_id).config_json = dict(config)


def _node_status(node_id: int) -> str:
    with session_scope() as s:
        return s.get(Node, node_id).status


def _open_escalation(run_id: str, node_id: int) -> dict:
    """按 _handle_failure 的写法开门：节点等人、配置带 escalation、门带失败原因原文。"""
    _set_config(node_id, {"feedback": MESSAGE, "escalation": True,
                          "escalation_reason": MESSAGE})
    return request_gate(run_id, node_id, feedback=MESSAGE, kind="escalation")


def _node_dict(orchestrator: Orchestrator, run_id: str, node_id: int) -> dict:
    _, nodes = orchestrator._load(run_id)
    return next(item for item in nodes if item["id"] == node_id)


def _finish(run_id: str) -> None:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is not None and run.status not in ("finished", "failed", "stopped"):
            run.status = "finished"


# ---------------- 时间戳与预算 ----------------
def test_approve_escalation_stamps_human_retry_and_keeps_the_baseline() -> None:
    """approve 同时写「人要求重跑」的时间戳与 retry_baseline，格式必须能被解析。"""
    run_id = _new_run()
    node_id = _add_node(run_id)
    _exhaust(node_id, 3)
    gate = _open_escalation(run_id, node_id)

    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")

    config = _config(node_id)
    raw = config.get("last_human_retry_at")
    assert raw, "人工 approve 必须留时间戳；否则熔断会把这次 approve 当成旧证据"
    stamp = datetime.fromisoformat(str(raw))
    # 与 node_actions.stamp_human_retry 同格式：UTC、秒级（isoformat 会带 +00:00 后缀）
    assert stamp.utcoffset() == timedelta(0) and stamp.microsecond == 0
    now = datetime.now(UTC).replace(tzinfo=None)
    assert abs((now - stamp.replace(tzinfo=None)).total_seconds()) < 120
    # 熔断侧必须真的解析得了：_human_retry_since 去掉时区后与门上的 naive 时间比较
    since = Orchestrator()._human_retry_since(node_id)
    assert since == stamp.replace(tzinfo=None)
    # 历史 3 次尝试已由人处理过：基线等于它，预算从零重新算满 max_attempts
    assert config["retry_baseline"] == _attempts_used(node_id) == 3
    assert _attempts_used(node_id, config["retry_baseline"]) == 0
    assert "escalation" not in config
    _finish(run_id)


# ---------------- 核心判据 ----------------
def test_approve_itself_is_not_evidence_of_repeated_failure() -> None:
    """核心断言：approve 之后同一句原因不能再判死（否则人只得到一次机会）。"""
    run_id = _new_run()
    node_id = _add_node(run_id)
    _exhaust(node_id, 3)
    gate = _open_escalation(run_id, node_id)
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")

    orchestrator = Orchestrator()
    assert orchestrator._escalation_repeated(node_id, MESSAGE) is False
    # 空白/全角空格差异也还是同一条原因，同样不该被判死
    assert orchestrator._escalation_repeated(node_id, f"  {MESSAGE}\u3000\n") is False
    _finish(run_id)


def test_fuse_still_trips_when_no_retry_was_requested() -> None:
    """清掉时间戳后（旧数据/没点过重试）：已 approve 的同因门仍然判死，熔断没被废掉。"""
    run_id = _new_run()
    node_id = _add_node(run_id)
    _exhaust(node_id, 3)
    gate = _open_escalation(run_id, node_id)
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")
    orchestrator = Orchestrator()
    assert orchestrator._escalation_repeated(node_id, MESSAGE) is False

    config = _config(node_id)
    config.pop("last_human_retry_at", None)
    _set_config(node_id, config)

    assert orchestrator._escalation_repeated(node_id, MESSAGE) is True
    _finish(run_id)


def test_reason_comparison_normalizes_whitespace_and_fullwidth_spaces() -> None:
    """48/50/53 三扇门的文案混着无分隔符拼接：归一化后同句算同因，不同句不算。"""
    run_id = _new_run()
    node_id = _add_node(run_id, status="failed")
    stored = "补齐这些章节## 目标与成功标准、验收标准"
    with session_scope() as s:
        s.add(Gate(run_id=run_id, node_id=node_id, status="approved", feedback=stored,
                   decision_json={"action": "approve"},
                   decided_at=datetime.now(UTC) - timedelta(days=1)))

    orchestrator = Orchestrator()
    # 全角空格与首尾换行/空白归一后与库里那句完全一致 → 同因
    assert orchestrator._escalation_repeated(
        node_id, "补齐这些章节##\u3000目标与成功标准、验收标准\n ") is True
    assert orchestrator._escalation_repeated(
        node_id, "补齐这些章节## 目标与成功标准") is False
    _finish(run_id)


# ---------------- 完整顺序：重试 → 再转人工 ----------------
def test_after_approve_the_node_gets_a_whole_new_round_before_another_human_gate() -> None:
    """approve 后第一次同因失败只触发重试；预算再次用完才再转人工，而不是当场判死。"""
    run_id = _new_run()
    node_id = _add_node(run_id)
    _exhaust(node_id, 3)
    gate = _open_escalation(run_id, node_id)
    decide_gate(gate_id=gate["id"], action="approve", decided_by="tester")
    orchestrator = Orchestrator()

    # 第 4 次尝试仍是同一句原因：预算从 approve 起重新算，应当带反馈重试
    receipt = _receipt(node_id, 4)
    node = _node_dict(orchestrator, run_id, node_id)
    asyncio.run(orchestrator._handle_failure(run_id, node, receipt, 4, MESSAGE, False))
    assert _node_status(node_id) == "pending"
    assert open_gate_for_run(run_id) is None

    # 再把这一轮预算用满（基线之后第 2、3 次失败）：同因只允许再转一次人工
    _receipt(node_id, 5)
    _receipt(node_id, 6)
    node = _node_dict(orchestrator, run_id, node_id)
    asyncio.run(orchestrator._handle_failure(run_id, node, 0, 6, MESSAGE, False))
    assert _node_status(node_id) == "waiting_human"
    opened = open_gate_for_run(run_id)
    assert opened is not None and opened["node_id"] == node_id
    config = _config(node_id)
    assert config.get("escalation") is True
    assert not config.get("escalation_repeated")
    _finish(run_id)
