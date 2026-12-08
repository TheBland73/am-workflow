"""升级门 approve 必须保住失败原因、并真正重新给一整轮重试预算。

现场 run cffbdf341252：dev_T2/T3 反复「超过最大步数 16」失败 → 升级门 → 人点「通过」
（空反馈）→ gate.feedback 被覆盖成空串、retry_baseline 没写 → 重跑一次立刻又转人工，
同款门无限重生。这里锁住修复后的两件事：

1. 空反馈不覆盖门上的失败原因（_escalation_repeated 的判据）；
2. approve 记录 retry_baseline 与 last_human_retry_at，approve 自己不算"已处理过"。
"""
from __future__ import annotations

from app.db.base import init_db, session_scope
from app.db.models import Gate, Node, NodeAttempt, Run, Workflow, new_run_id
from app.engine.gates import decide_gate, request_gate
from app.engine.orchestrator import Orchestrator
from app.engine.orchestrator.failures import _attempts_used
from app.engine.templates import seed_defaults

MESSAGE = "超过最大步数 16，Agent 未声明完成"


def _make_node(*, attempts: int = 5) -> tuple[str, int]:
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status="waiting_human", idea_text="升级门重试"))
        s.flush()
        node = Node(run_id=run_id, node_key="dev_T2", type="AGENT", name="开发者",
                    phase="execution", status="waiting_human", max_attempts=3,
                    config_json={"escalation": True, "escalation_reason": MESSAGE},
                    order_index=0)
        s.add(node)
        s.flush()
        node_id = node.id
        for index in range(attempts):
            s.add(NodeAttempt(node_id=node_id, attempt_no=index + 1,
                              status="failed", error=MESSAGE))
    return run_id, node_id


def test_empty_approve_keeps_reason_and_grants_fresh_budget() -> None:
    run_id, node_id = _make_node(attempts=5)
    gate = request_gate(run_id, node_id, feedback=MESSAGE)

    decide_gate(gate_id=gate["id"], action="approve", decided_by="human")  # 空反馈

    with session_scope() as s:
        row = s.get(Gate, gate["id"])
        node = s.get(Node, node_id)
        assert row.feedback == MESSAGE                    # 失败原因没有被空反馈抹掉
        assert row.status == "approved"
        assert node.status == "pending"
        config = dict(node.config_json or {})
        assert "escalation" not in config                 # 升级标记已清
        assert config["retry_baseline"] == 5             # 已用掉的 5 次不再占预算
        assert config.get("last_human_retry_at")          # 记下了「人要求重跑」的时刻
    assert _attempts_used(node_id, 5) == 0               # 新预算从 0 开始


def test_approve_itself_is_not_evidence_of_repeated_failure() -> None:
    run_id, node_id = _make_node(attempts=3)
    gate = request_gate(run_id, node_id, feedback=MESSAGE)
    decide_gate(gate_id=gate["id"], action="approve", decided_by="human")

    # approve 就是重跑指令：它自己不能被当成「人已处理过、还是不行」的证据
    assert Orchestrator()._escalation_repeated(node_id, MESSAGE) is False


def test_human_feedback_is_carried_into_retry() -> None:
    run_id, node_id = _make_node(attempts=1)
    gate = request_gate(run_id, node_id, feedback=MESSAGE)
    decide_gate(gate_id=gate["id"], action="approve", decided_by="human",
                feedback="先 write_file 落盘，再调 finish")

    with session_scope() as s:
        config = dict(s.get(Node, node_id).config_json or {})
    assert config.get("feedback") == "先 write_file 落盘，再调 finish"
