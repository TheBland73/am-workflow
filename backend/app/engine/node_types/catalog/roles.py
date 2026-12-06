"""角色驱动的类型目录：字面量 ROLE_TYPES，末尾追加由 ROLE_TYPE_MATRIX 生成的部分。"""

from __future__ import annotations

from typing import Any

from app.engine import state_keys

from .common import field, port

# 状态契约（P0-3 S3）：角色执行器返回的「证据包」字段（见 `engine/roles/runtime.py`
# 的 `_evidence_payload`）。这些键逐个进 `node_finished` 事件，前端与排查都靠它们，
# 所以必须声明；`verdict/route/restore_to/blocking/targets` 与编排器的回落分支同名。
ROLE_WRITES: list[str] = [
    state_keys.result(key)
    for key in (
        "role",
        "role_name",
        "family",
        "criteria",
        "delegates",
        "node_key",
        "attempt",
        "created_at",
        "verdict",
        "route",
        "restore_to",
        "blocking",
        "targets",
        "evidence",
        "metrics",
        "details",
        "slots",
        "mount_issues",
        "tasks",
        "fingerprints",
    )
]


def _role_type(
    type_key: str,
    name: str,
    role_key: str,
    description: str,
    *,
    kind: str = "exec",
    config: list[dict[str, Any]] | None = None,
    inputs: list[dict[str, Any]] | None = None,
    outputs: list[dict[str, Any]] | None = None,
    group: str = "角色",
    icon: str = "user-check",
    color: str = "slate",
) -> dict[str, Any]:
    """构造一个角色类型的声明。角色键只是默认值，运行期以节点配置为准。"""
    config_fields = [
        field(
            "role_key",
            "角色",
            "text",
            default=role_key,
            help_="留空则用本类型的默认角色；也可换成同家族的其它角色，判据与证据随之切换。",
        )
    ]
    config_fields.extend(config or [])
    return {
        "type_key": type_key,
        "name": name,
        "kind": kind,
        "executor_key": "role",
        "description": description,
        "inputs": inputs or [port("in", "上游输入")],
        "outputs": outputs or [port("out", "结论与证据")],
        "reads": [],
        "writes": ROLE_WRITES,
        # 角色层的结论走 `verdict`/`route`，取值由角色注册表决定（pass/block/rework…
        # 也可能是目标节点 uid），是**开放词汇**：`["*"]` 表示「有路由，但不逐个列举」。
        # 空列表的含义是另一件事——声明了空集就必须一个路由都不打（`gate.human` 就是这样）。
        "routes": ["*"],
        "config": config_fields,
        "ui": {"group": group, "icon": icon, "color": color},
    }

ROLE_TYPES: tuple[dict[str, Any], ...] = (
    # ---- 判定：四种判据形态各占一个类型，混在一起门禁就只会报不会拦 ----
    _role_type(
        "gate.verify",
        "Verification",
        "verify",
        "按验收条目逐项核对产物（AC 勾选项、必填字段）；漏一项即判不通过。",
        config=[field("artifact", "目标产物", "text", default="task"),
                field("command", "附加校验命令", "textarea")],
        group="Evaluation", icon="check-circle", color="emerald",
    ),
    _role_type(
        "gate.guardrail",
        "Guardrail",
        "guardrail",
        "检查内容与路径边界：命中禁止项直接判阻塞。它不等同于跑一条命令看退出码。",
        config=[field("artifact", "目标产物", "text", default="task"),
                field("forbid", "禁止模式", "textarea", help_="每行一条，支持正则。"),
                field("require", "必需关键词", "textarea", help_="每行一条。"),
                field("paths", "允许路径", "textarea", help_="每行一个前缀；留空则不限。")],
        group="Evaluation", icon="shield", color="amber",
    ),
    _role_type(
        "gate.spec_integrity",
        "Spec Integrity Guard",
        "spec_integrity_guard",
        "执行前确认需求、设计、任务三者互相自洽；三类断链各算一条阻断性发现。",
        group="Evaluation", icon="link", color="amber",
    ),
    _role_type(
        "judge.qa",
        "Junior QA",
        "junior_qa",
        "按评分表逐条评审产物并给出可执行的整改清单；零风险结论视为没评审。",
        config=[field("artifact", "目标产物", "text", default="task"),
                field("max_rounds", "最大返工轮数", "number", default=2)],
        group="Evaluation", icon="clipboard-check", color="emerald",
    ),
    # ---- 状态：快照 / 回滚 / 补偿 / 归档 ----
    _role_type(
        "state.checkpoint",
        "Checkpoint",
        "checkpoint",
        "把运行、节点、任务与产物版本固化成可回放的快照；幂等且只追加。",
        config=[field("label", "标签", "text", help_="留空则由节点与第几次尝试推导。")],
        group="State", icon="bookmark", color="sky",
    ),
    _role_type(
        "state.restore",
        "Restore",
        "restore",
        "回到某个检查点并让其下游失效（图级崩溃恢复）；恢复前先留一份快照。",
        config=[field("checkpoint", "检查点", "text", help_="留空则取最近一个。"),
                field("scope", "恢复范围", "select", default="tasks",
                      options=["nodes", "tasks", "full"])],
        group="State", icon="rewind", color="sky",
    ),
    _role_type(
        "state.compensate",
        "Compensate",
        "compensate",
        "逆向撤销已经发生的外部副作用；补偿不了的必须升级，绝不能标成已补偿。",
        config=[field("command", "补偿命令", "textarea"),
                field("target", "补偿目标", "text"),
                field("timeout_s", "超时（秒）", "number", default=120)],
        group="State", icon="rotate-ccw", color="sky",
    ),
    _role_type(
        "state.archive",
        "Archive",
        "archive",
        "把一次运行的产物与证据封存为不可变历史。",
        config=[field("kinds", "产物种类", "text",
                      default="requirement,design,task,test")],
        group="State", icon="archive", color="sky",
    ),
    # ---- 控制：汇合与循环 ----
    _role_type(
        "hub.join",
        "Join Barrier",
        "join",
        "等分支到齐再继续（全部 / 任一 / 法定数）；只收敛流程，不合并内容。",
        kind="control",
        config=[field("mode", "模式", "select", default="all",
                      options=["all", "any", "quorum"]),
                field("expect", "预期分支数", "number"),
                field("quorum", "法定数", "number")],
        group="Control", icon="git-merge", color="violet",
    ),
    _role_type(
        "hub.loop",
        "Loop",
        "loop",
        "重复子节点直到条件成立或触达上限；触达上限必须显式标为耗尽。",
        kind="control",
        config=[field("max_iterations", "最大迭代数", "number", default=5),
                field("body_to", "循环体入口", "text"),
                field("exit_to", "退出目标", "text")],
        group="Control", icon="repeat", color="violet",
    ),
    # ---- 治理 ----
    _role_type(
        "gov.budget",
        "Budget Governor",
        "budget_governor",
        "按 token 预算决定运行是否还能继续；越过阈值要阻断，而不是只告警。",
        kind="control",
        config=[field("max_tokens", "预算", "number"),
                field("warn_ratio", "告警比例", "number", default=0.8),
                field("on_exceed", "超限处理", "select", default="stop",
                      options=["stop", "degrade"])],
        group="Governance", icon="gauge", color="orange",
    ),
    _role_type(
        "gov.eval",
        "Eval Gate",
        "eval_gate",
        "用离线评测集对照阈值与基线；任一回归都阻断发布。",
        config=[field("command", "评测命令", "textarea"),
                field("threshold", "阈值", "number"),
                field("baseline", "基线", "number"),
                field("timeout_s", "超时（秒）", "number", default=600)],
        group="Governance", icon="activity", color="orange",
    ),
    # ---- 执行的细分角色 ----
    _role_type(
        "exec.specialist",
        "Specialist",
        "specialist",
        "承接需要特定领域技能的活；流水线与开发执行相同，只换角色模板。",
        config=[field("domain", "领域", "text", default="dev"),
                field("task_uid", "任务编号", "text")],
        group="Execution", icon="wrench", color="blue",
    ),
    _role_type(
        "exec.tool",
        "Tool Call",
        "tool_call",
        "不需要模型判断的动作，恰好执行一次（构建 / 迁移 / 格式化）。",
        config=[field("command", "命令", "textarea", required=True),
                field("timeout_s", "超时（秒）", "number", default=180)],
        group="Execution", icon="terminal", color="blue",
    ),
    _role_type(
        "exec.deploy",
        "Delivery",
        "deploy",
        "把已验证的产物发布到目标环境；没有回滚命令就拒绝执行。",
        config=[field("command", "发布命令", "textarea", required=True),
                field("rollback_command", "回滚命令", "textarea", required=True),
                field("env", "环境", "select", default="staging",
                      options=["dev", "staging", "prod"])],
        group="Execution", icon="upload-cloud", color="blue",
    ),
)

_FAMILY_STYLE: dict[str, tuple[str, str, str]] = {
    "entrance": ("Entry/Exit", "log-in", "slate"),
    "plan": ("Planning", "map", "indigo"),
    "exec": ("Execution", "wrench", "blue"),
    "control": ("Control", "git-branch", "violet"),
    "judge": ("Evaluation", "check-circle", "emerald"),
    "human": ("Human", "user-check", "amber"),
    "state": ("State", "bookmark", "sky"),
    "govern": ("Governance", "gauge", "orange"),
}

def _f(key: str, label: str, type_: str = "text", **kw: Any) -> dict[str, Any]:
    """矩阵里的短写法，参数原样转给 field()。"""
    return field(key, label, type_, **kw)

ROLE_TYPE_MATRIX: tuple[tuple[str, str, str, str, str, str], ...] = (
    # ---- 入口出口 ----
    ("entry.start", "Start", "start",
     "运行的入口：记录想法与规格指纹；入口约束缺失会污染整条流水线。", "exec", "entrance"),
    ("entry.intake", "Intake", "intake",
     "把原始想法整理成需求草案，覆盖背景、目标、非目标、约束与成功标准。", "exec", "entrance"),
    ("entry.end", "End", "end",
     "所有节点都到终态后才收口；只要还留着一个未收的节点，图就没算跑完。", "exec", "entrance"),
    # ---- 规划 ----
    ("plan.planner", "Task Planner", "planner",
     "至少给出两套候选方案，每套都要写清取舍与为什么不选它。", "exec", "plan"),
    ("plan.requirement", "Requirement Analysis", "requirement_writer",
     "把选定的方案收敛成可追溯的需求条目，编号统一用 R 前缀。", "exec", "plan"),
    ("plan.design", "System Design", "design_writer",
     "把需求转成分节的设计说明，让任务分解能逐条引用。", "exec", "plan"),
    ("plan.task", "Task Breakdown", "task_decomposer",
     "按设计分节切任务，记下依赖、波次与验收标准；出现环即判失败。", "exec", "plan"),
    ("plan.graph", "Task Graph", "task_graph",
     "把任务组装成可执行的节点图，支持解析与展开两种模式。", "exec", "plan"),
    # ---- 执行 ----
    ("exec.dev", "Implementation Task", "dev",
     "在隔离工作区里做完单个任务，并留下一份可评审的改动摘要。", "exec", "exec"),
    ("exec.integrate", "Integration", "integration_manager",
     "识别同一波次改动之间的冲突并给出合并顺序；只报告，不拦流程。", "exec", "exec"),
    # ---- 控制 ----
    ("control.pass", "Pass-through", "pass",
     "用于连通性、可追溯性与阶段收尾的中性占位。", "exec", "control"),
    ("control.route", "Conditional Route", "route",
     "按字段条件算出下一跳，作为路由建议记下来；图仍按编排顺序推进，不改写任何连边。", "control", "control"),
    ("control.mode", "Decision Mode", "decision_mode",
     "决定哪些门禁需要人工介入（L1/L2/L3），完全不动图结构。", "control", "control"),
    ("control.fanout", "Fan-out", "fanout",
     "算出并行分支清单与上限；真正的展开由任务图执行器做，这里只做计划。", "fanout", "control"),
    ("control.merger", "Merge Join", "merger",
     "把多分支输出并成一份产物，必须留下合并证据；口头合并不算数。", "control", "control"),
    ("control.supervisor", "Supervisor", "supervisor",
     "按评审结论推导下一跳，作为路由建议，并留下证据供人工与后续编排查看。", "control", "control"),
    ("control.subflow", "Subflow", "subflow",
     "校验入口节点存在并记录目标子图；嵌套执行尚未接通，入口缺失即判本节点失败。", "subflow", "control"),
    # ---- 判定：判据形态不同，必须分开 ----
    ("judge.gate", "Quality Gate", "gate",
     "跑一条命令，非零退出码即判阻塞；没有命令就不成其为门禁。", "exec", "judge"),
    ("gate.traceability", "Traceability Check", "traceability_check",
     "查三类断链：孤立需求、孤立任务、以及没有测试用例覆盖的任务。", "exec", "judge"),
    ("gate.audit", "Audit Gate", "audit",
     "扫描密钥泄漏、危险调用与提权路径，并按严重级别分级处置。", "exec", "judge"),
    ("judge.critic", "Read-only Critic", "critic",
     "只找问题、不给修法；不可执行的建议降级为次要问题。", "exec", "judge"),
    ("judge.verifier", "Requirement Verifier", "verifier",
     "信证据不信声明：命令或脚本必须真的跑过，这项检查才算通过。", "exec", "judge"),
    ("judge.precheck", "Pre-check", "pre_qa_selfcheck",
     "交接前自查编号断档、空实现与内容过短。", "exec", "judge"),
    ("judge.jqa", "Independent Review", "jqa_audit",
     "按编码规范逐个文件审查；每条发现都必须带文件名与行号。", "exec", "judge"),
    ("judge.senior", "Senior QA", "senior_qa",
     "盯风险与边界条件；给出零风险的结论视为没评审。", "exec", "judge"),
    ("judge.sqa", "SQA Review", "sqa_reviewer",
     "核对需求、设计、测试三者的过程一致性，并给出整体质量评分。", "exec", "judge"),
    ("judge.arbiter", "Arbiter", "arbiter",
     "对目标冲突给出接受或拒绝，并指明该打回给谁。", "exec", "judge"),
    ("judge.debate", "Debate", "debate",
     "驱动多方立场逐轮收敛；只有立场、没有证据的一轮不算数。", "exec", "judge"),
    ("judge.meeting", "Review Meeting", "review_meeting",
     "收口多人评审的会话，必须产出可执行的后续项。", "exec", "judge"),
    # ---- 人工 ----
    ("human.gate", "Human Approval", "human_gate",
     "挂起等人签字；没有裁决就不往下走。", "wait", "human"),
    ("human.proxy", "Human Proxy", "human_proxy",
     "按预设规则替人做例行决定；规则缺失时一律拒绝。", "wait", "human"),
    # ---- 状态 ----
    ("state.restore_dev", "Restore to Dev", "restore_dev",
     "把问题直接退回责任人，只让其直接下游失效，图结构保持不动。", "exec", "state"),
    ("state.spec_integrator", "Spec Integrator", "spec_integrator",
     "把改动合并回主规格，只给预览；任何冲突都拦下。", "exec", "state"),
    ("state.patch", "State Merge", "state_patch",
     "施加白名单内的节点或任务状态变更，被拒的条目也记成证据。", "exec", "state"),
    ("state.memory", "Memory Write", "memory_write",
     "把本次运行的经验提炼进可检索的记忆；提炼不出经验即判不通过。", "exec", "state"),
    # ---- 治理 ----
    ("gov.cost", "Cost Guard", "cost_governor",
     "按阶段汇总 token 与墙钟耗时，超出预算即阻断。", "control", "govern"),
    ("gov.slo", "SLO Guard", "slo_guard",
     "一到截止时间就阻断，不让人干等一个跑不完的运行。", "control", "govern"),
    ("gov.trace", "Trace", "trace",
     "记录每个节点的开始、结束与结论；它自己不会失败，只有它观测的工作会。", "exec", "govern"),
    ("gov.notify", "Notify", "notify",
     "把结论推到外部渠道；投递失败只记日志，不阻断流程。", "exec", "govern"),
    ("gov.timer", "Timed Wait", "timer_wait",
     "等到指定时刻再继续；单次等待有上限，运行不会无限沉睡。", "wait", "govern"),
)

_ROLE_TYPE_CONFIG: dict[str, list[dict[str, Any]]] = {
    "entry.start": [_f("spec_fingerprint", "规格指纹", help_="填了就与入口规格比对，对不上直接阻断。")],
    "plan.planner": [_f("artifact", "产物", default="proposal")],
    "plan.requirement": [_f("artifact", "产物", default="requirement")],
    "plan.design": [_f("artifact", "产物", default="design")],
    "plan.task": [_f("artifact", "产物", default="task")],
    "plan.graph": [_f("mode", "模式", "select", default="parse", options=["parse", "expand"])],
    "exec.dev": [_f("task_uid", "任务 ID", help_="留空则取第一个挂载的任务。")],
    "control.route": [_f("field", "条件字段", required=True),
                      _f("then", "条件成立时"),
                      _f("else", "条件不成立时")],
    "control.mode": [_f("level", "级别", "select", default="L2", options=["L1", "L2", "L3"])],
    "control.fanout": [_f("items", "分支清单", "textarea", help_="一行一个；留空则取已挂载的任务。"),
                       _f("max_branches", "分支上限", "number", default=32)],
    "control.merger": [_f("mode", "合并方式", "select", default="concat",
                          options=["concat", "dedupe", "union_fields", "vote"])],
    "control.supervisor": [_f("max_rounds", "最大轮次", "number", default=2)],
    "control.subflow": [_f("entry_node", "入口节点", required=True)],
    "judge.gate": [_f("command", "门禁命令", "textarea", required=True, help_="退出码非零即判阻塞。"),
                   _f("timeout_s", "超时（秒）", "number", default=180)],
    "gate.traceability": [_f("strict", "严格模式", "select", default="true",
                             options=["true", "false"])],
    "gate.audit": [_f("severity_threshold", "阻断阈值", "select", default="blocker",
                      options=["blocker", "major", "minor"])],
    "judge.critic": [_f("artifact", "产物", default="task")],
    "judge.verifier": [_f("command", "验证命令", "textarea"),
                       _f("script", "验证脚本")],
    "judge.precheck": [_f("artifact", "产物", default="task")],
    "judge.jqa": [_f("artifact", "产物", default="task")],
    "judge.senior": [_f("artifact", "产物", default="task")],
    "judge.sqa": [_f("artifact", "产物", default="task")],
    "judge.arbiter": [_f("artifact", "产物", default="proposal")],
    "judge.debate": [_f("artifact", "辩论主题", default="proposal"),
                     _f("max_rounds", "最大轮次", "number", default=2)],
    "judge.meeting": [_f("artifact", "产物", default="design"),
                      _f("max_rounds", "最大轮次", "number", default=2)],
    "human.gate": [_f("title", "待办标题", default="Human Approval"),
                   _f("description", "说明", "textarea"),
                   _f("policy", "裁决策略", "select", default="manual",
                      options=["manual", "all", "any"])],
    "human.proxy": [_f("rules", "代理规则", "textarea",
                       help_="默认值就是自动裁决结果：pass / fail / block。")],
    "state.restore_dev": [_f("target", "恢复目标", help_="留空则取目标清单里的第一项。")],
    "state.spec_integrator": [_f("kinds", "待集成产物", default="requirement,design")],
    "state.patch": [_f("patches", "补丁清单", "textarea", help_="一行一条 key=value。")],
    "state.memory": [_f("lessons", "经验条目", "textarea")],
    "gov.cost": [_f("max_tokens", "预算", "number"),
                 _f("warn_ratio", "告警比例", "number", default=0.8)],
    "gov.slo": [_f("deadline_hours", "截止（小时）", "number"),
                _f("deadline", "截止时间")],
    "gov.notify": [_f("url", "回调地址"), _f("channel", "渠道", default="webhook"),
                   _f("timeout_s", "超时（秒）", "number", default=10)],
    "gov.timer": [_f("seconds", "等待（秒）", "number", default=10),
                  _f("max_seconds", "最长等待（秒）", "number", default=300)],
}

ROLE_TYPES = ROLE_TYPES + tuple(
    _role_type(
        type_key,
        name,
        role_key,
        description,
        kind=kind,
        config=_ROLE_TYPE_CONFIG.get(type_key),
        group=_FAMILY_STYLE[family][0],
        icon=_FAMILY_STYLE[family][1],
        color=_FAMILY_STYLE[family][2],
    )
    for type_key, name, role_key, description, kind, family in ROLE_TYPE_MATRIX
)
