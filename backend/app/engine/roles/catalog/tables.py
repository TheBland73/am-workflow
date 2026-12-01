"""ROLE_SPECS 派生的查找表。"""

from __future__ import annotations

from ..spec import RoleSpec
from .specs import ROLE_SPECS

ROLES: dict[str, RoleSpec] = {spec.role_key: spec for spec in ROLE_SPECS}

# 别名（旧名 / 口语名）→ 正式 role_key
_ALIASES: dict[str, str] = {}
for _spec in ROLE_SPECS:
    for _alias in _spec.aliases + _spec.legacy_types:
        _ALIASES.setdefault(_alias.strip().upper(), _spec.role_key)

# 旧 type → 角色（迁移期推断用；执行仍走 type_key 的原语，行为不变）
_LEGACY_ROLE: dict[str, str] = {}
for _spec in ROLE_SPECS:
    for _legacy in _spec.legacy_types:
        _LEGACY_ROLE.setdefault(_legacy.strip().upper(), _spec.role_key)

# 类型键 → 默认角色
_TYPE_ROLE: dict[str, str] = {
    "core.pass": "pass",
    "core.decision": "route",
    "core.checkpoint": "checkpoint",
    "core.taskgraph": "task_graph",
    "branch.condition": "route",
    "verify.command": "gate",
    "gate.verify": "verify",
    "gate.guardrail": "guardrail",
    "gate.spec_integrity": "spec_integrity_guard",
    "judge.qa": "junior_qa",
    "agent.review": "critic",
    "agent.task": "dev",
    "gate.human": "human_gate",
    "wait.timer": "timer_wait",
    "notify.webhook": "notify",
    "http.request": "tool_call",
    "fanout.tasks": "fanout",
    "loop.until": "loop",
    "subflow.run": "subflow",
    "group.stage": "pass",
    "state.checkpoint": "checkpoint",
    "state.restore": "restore",
    "state.archive": "archive",
    "state.compensate": "compensate",
    "hub.join": "join",
    "hub.loop": "loop",
    "gov.budget": "budget_governor",
    "gov.eval": "eval_gate",
    "exec.specialist": "specialist",
    "exec.deploy": "deploy",
    "exec.tool": "tool_call",
    # ---- 角色专属类型：55 个角色一一对应，一个角色一个类型键 ----
    "entry.start": "start",
    "entry.intake": "intake",
    "entry.end": "end",
    "plan.planner": "planner",
    "plan.requirement": "requirement_writer",
    "plan.design": "design_writer",
    "plan.task": "task_decomposer",
    "plan.graph": "task_graph",
    "exec.dev": "dev",
    "exec.integrate": "integration_manager",
    "control.pass": "pass",
    "control.route": "route",
    "control.mode": "decision_mode",
    "control.fanout": "fanout",
    "control.merger": "merger",
    "control.supervisor": "supervisor",
    "control.subflow": "subflow",
    "judge.gate": "gate",
    "gate.traceability": "traceability_check",
    "gate.audit": "audit",
    "judge.critic": "critic",
    "judge.verifier": "verifier",
    "judge.precheck": "pre_qa_selfcheck",
    "judge.jqa": "jqa_audit",
    "judge.senior": "senior_qa",
    "judge.sqa": "sqa_reviewer",
    "judge.arbiter": "arbiter",
    "judge.debate": "debate",
    "judge.meeting": "review_meeting",
    "human.gate": "human_gate",
    "human.proxy": "human_proxy",
    "state.restore_dev": "restore_dev",
    "state.spec_integrator": "spec_integrator",
    "state.patch": "state_patch",
    "state.memory": "memory_write",
    "gov.cost": "cost_governor",
    "gov.slo": "slo_guard",
    "gov.trace": "trace",
    "gov.notify": "notify",
    "gov.timer": "timer_wait",
}

DEFAULT_ROLE = "pass"
