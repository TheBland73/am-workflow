"""节点类型内置目录。

设计要点（与 `templates.py` 的内置指纹机制保持一致）：
- 一个类型 = 一份声明（端口、配置字段、UI 元数据）+ 一个执行原语（executor_key）。
- 声明写在代码里，落库只是“投影”；用户改过的行用 builtin_hash 区分，升级时不覆盖。
- 用户也可以在界面上自建类型，但只能从 `EXECUTORS` 白名单里挑执行原语，
  不能凭空造执行逻辑 —— 这样“类型可扩展”和“引擎不执行任意代码”同时成立。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

# 执行原语白名单：每个键对应 engine 里的一段真实执行逻辑（后续接入 orchestrator 时实现）。
# 用户自建类型只能引用这里已有的键，因此新增能力仍需开发者写一次原语。
EXECUTORS: dict[str, dict[str, str]] = {
    "prompt": {
        "label": "模型调用",
        "desc": "把配置好的指令连同上游输入一起交给绑定的模型，返回文本或结构化 JSON。",
    },
    "command": {
        "label": "本地命令",
        "desc": "在工作区里执行一条命令，以退出码判定成败。",
    },
    "http": {
        "label": "HTTP 请求",
        "desc": "向外部地址发起请求，可按响应状态与字段判定结果。",
    },
    "manual": {
        "label": "人工审批",
        "desc": "挂起等待人工裁决（通过 / 驳回 / 带修改通过），不占执行槽。",
    },
    "timer": {
        "label": "定时",
        "desc": "按固定延时或指定时刻继续，用于限流与延后复检。",
    },
    "fanout": {
        "label": "任务扇出",
        "desc": "把上游任务集展开成并行实例，全部完成才算通过。",
    },
    "subflow": {
        "label": "子流程",
        "desc": "调用另一份工作流定义，用子流程的终态决定本节点状态。",
    },
    "condition": {
        "label": "条件分支",
        "desc": "读取上游输出做判断，只走一条出边。",
    },
    "loop": {
        "label": "循环",
        "desc": "重复执行子节点，直到条件成立或触达次数上限。",
    },
    "noop": {
        "label": "聚合占位",
        "desc": "不执行任何动作，只用于分组与状态聚合。",
    },
    "role": {
        "label": "角色执行",
        "desc": "转交角色层：由角色声明判据、证据与可挂任务槽，节点只承载任务集。",
    },
    "meeting": {
        "label": "会议",
        "desc": "多角色会议：按协议进行多轮发言与会内确认，产出会议纪要与产物。",
    },
}

KINDS: dict[str, str] = {
    "exec": "执行（有 attempt，可重试、可超时、可取消）",
    "wait": "等待（人工或定时，挂起后可恢复，不占执行槽）",
    "fanout": "扇出（一个实例展开成多个子实例）",
    "subflow": "子流程（复用另一份工作流定义）",
    "control": "控制（决定走哪条边，不做业务）",
    "group": "分组（只聚合状态，不执行）",
}


def port(key: str, label: str, type_: str = "any", required: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "type": type_, "required": required}


def field(
    key: str,
    label: str,
    type_: str = "text",
    default: Any = None,
    required: bool = False,
    help_: str = "",
    options: list[str] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "key": key,
        "label": label,
        "type": type_,
        "default": default,
        "required": required,
        "help": help_,
    }
    if options:
        item["options"] = options
    return item


# 内置类型：覆盖「顺序 / 条件 / 并行 / 循环 / 人工审批 / 子流程 / 通知」七种编排需求。
# type_key 用 `族.动作` 命名，前端按族分组展示；不写死任何业务阶段名。
BUILTIN_TYPES: tuple[dict[str, Any], ...] = (
    {
        "type_key": "agent.task",
        "name": "Agent Task",
        "kind": "exec",
        "executor_key": "prompt",
        "description": "通用执行节点：用一条提示驱动模型，交付一个可验证的工作单元。",
        "inputs": [port("in", "上游输入"), port("context", "参考材料")],
        "outputs": [port("out", "文本输出"), port("result", "结构化结果")],
        "config": [
            field("instruction", "指令", "textarea", required=True, help_="模型该做什么；不要重复平台规则。"),
            field("role", "角色模板", "text", default="dev", help_="绑定 agent_templates 里的角色，由它决定系统提示与工具。"),
            field("output", "输出格式", "select", default="text", options=["text", "json"]),
            field("max_steps", "最大步数", "number", default=8),
        ],
        "ui": {"group": "执行", "icon": "play", "color": "blue"},
    },
    {
        "type_key": "agent.review",
        "name": "Agent Review",
        "kind": "exec",
        "executor_key": "prompt",
        "description": "评审上游输出并给出结论（通过 / 返工 / 阻塞）与理由。",
        "inputs": [port("in", "待评审产物", required=True)],
        "outputs": [port("verdict", "结论", "json")],
        "config": [
            field("criteria", "评审标准", "textarea", help_="留空则用角色模板自带的评审标准。"),
            field("max_rounds", "最大返工轮数", "number", default=2),
        ],
        "ui": {"group": "执行", "icon": "eye", "color": "violet"},
    },
    {
        "type_key": "meeting.protocol",
        "name": "Meeting Protocol",
        "kind": "exec",
        "executor_key": "meeting",
        "description": "多角色会议：按协议进行多轮发言与会内确认，产出会议纪要与产物。",
        "inputs": [port("in", "输入材料")],
        "outputs": [port("artifact", "会议产物", "text"), port("verdict", "结论", "json")],
        "config": [
            field("protocol", "会议协议", "select", required=True, options=["discussion", "review", "confirm"]),
            field("artifact", "产物类型", "text"),
            field("timeout_s", "超时（秒）", "number", default=3600),
            field("round", "轮次", "number", default=1),
            field("max_rounds", "最多轮次", "number", default=3),
        ],
        "ui": {"group": "执行", "icon": "users", "color": "amber"},
    },
    {
        "type_key": "verify.command",
        "name": "Command Verification",
        "kind": "exec",
        "executor_key": "command",
        "description": "在工作区执行命令，按退出码与输出判定通过或不通过。",
        "inputs": [port("in", "上游产物")],
        "outputs": [port("passed", "是否通过", "bool"), port("log", "日志", "text")],
        "config": [
            field("command", "命令", "text", required=True, help_="在工作区根目录执行。"),
            field("timeout_s", "超时（秒）", "number", default=180),
        ],
        "ui": {"group": "验收", "icon": "check", "color": "green"},
    },
    {
        "type_key": "gate.human",
        "name": "Human Approval",
        "kind": "wait",
        "executor_key": "manual",
        "description": "挂起等待人工裁决；通过、驳回、带修改通过各走一条独立出边。",
        "inputs": [port("in", "待审批内容", required=True)],
        "outputs": [port("approved", "通过"), port("rejected", "驳回")],
        "config": [
            field("prompt", "审批提示", "textarea", help_="告诉审批人该看什么。"),
            field("allow_edit", "允许带修改通过", "bool", default=True),
            field("timeout_s", "超时（秒）", "number", default=0, help_="0 表示一直等。"),
        ],
        "ui": {"group": "人工", "icon": "user", "color": "amber"},
    },
    {
        "type_key": "wait.timer",
        "name": "Timed Wait",
        "kind": "wait",
        "executor_key": "timer",
        "description": "按固定延时或指定时刻继续。",
        "inputs": [port("in", "输入")],
        "outputs": [port("out", "继续")],
        "config": [
            field("delay_s", "延时（秒）", "number", default=0),
            field("until", "开始时刻", "text", help_="ISO 时间戳；优先级高于延时。"),
        ],
        "ui": {"group": "人工", "icon": "clock", "color": "amber"},
    },
    {
        "type_key": "notify.webhook",
        "name": "Webhook Notification",
        "kind": "exec",
        "executor_key": "http",
        "description": "把消息推给 webhook 或聊天机器人；投递失败可以重试。",
        "inputs": [port("in", "消息", required=True)],
        "outputs": [port("ok", "是否送达", "bool")],
        "config": [
            field("url", "URL", "text", required=True),
            field("method", "方法", "select", default="POST", options=["POST", "PUT"]),
            field("body_template", "请求体模板", "textarea", help_="用 {{ input }} 引用上游内容。"),
        ],
        "ui": {"group": "集成", "icon": "link", "color": "cyan"},
    },
    {
        "type_key": "http.request",
        "name": "HTTP Request",
        "kind": "exec",
        "executor_key": "http",
        "description": "调用外部接口，把响应交给下游节点。",
        "inputs": [port("in", "请求参数")],
        "outputs": [port("body", "响应体", "json"), port("status", "状态码", "number")],
        "config": [
            field("url", "URL", "text", required=True),
            field("method", "方法", "select", default="GET", options=["GET", "POST", "PUT", "PATCH", "DELETE"]),
            field("headers", "请求头", "json", default={}),
            field("body", "请求体", "json", default={}),
        ],
        "ui": {"group": "集成", "icon": "globe", "color": "cyan"},
    },
    {
        "type_key": "fanout.tasks",
        "name": "Task Fan-out",
        "kind": "fanout",
        "executor_key": "fanout",
        "description": "把一个任务集展开成并行实例；全部成功才算完成，任一失败按配置的策略处理。",
        "inputs": [port("items", "任务集", "array", required=True)],
        "outputs": [port("done", "全部完成"), port("failed", "任一失败")],
        "config": [
            field("each_type", "子实例类型", "text", default="agent.task", help_="每个展开实例使用的类型。"),
            field("max_parallel", "最大并行", "number", default=0, help_="0 表示跟随全局并发闸门。"),
            field("failure_policy", "失败策略", "select", default="fail_fast", options=["fail_fast", "continue"]),
        ],
        "ui": {"group": "编排", "icon": "branch", "color": "blue"},
    },
    {
        "type_key": "branch.condition",
        "name": "Conditional Branch",
        "kind": "control",
        "executor_key": "condition",
        "description": "求值一个表达式后只走一条出边；本身不做任何业务计算。",
        "inputs": [port("in", "上游结果", required=True)],
        "outputs": [port("true", "真"), port("false", "假")],
        "config": [
            field("expression", "表达式", "text", required=True, help_="例如 outputs.passed == true。"),
        ],
        "ui": {"group": "编排", "icon": "split", "color": "gray"},
    },
    {
        "type_key": "loop.until",
        "name": "Loop Until",
        "kind": "control",
        "executor_key": "loop",
        "description": "重复执行内部子图，直到条件成立或触达迭代上限。",
        "inputs": [port("in", "输入")],
        "outputs": [port("done", "完成"), port("exhausted", "触达上限")],
        "config": [
            field("condition", "退出条件", "text", required=True),
            field("max_rounds", "最大轮数", "number", default=3),
        ],
        "ui": {"group": "编排", "icon": "refresh", "color": "gray"},
    },
    {
        "type_key": "subflow.run",
        "name": "Subflow",
        "kind": "subflow",
        "executor_key": "subflow",
        "description": "调用另一份工作流定义；本节点的状态镜像子流程的终态。",
        "inputs": [port("in", "参数", "json")],
        "outputs": [port("out", "子流程输出", "json")],
        "config": [
            field("template_key", "子流程模板", "text", required=True),
            field("pass_inputs", "透传输入", "json", default={}),
        ],
        "ui": {"group": "编排", "icon": "layers", "color": "violet"},
    },
    {
        "type_key": "group.stage",
        "name": "Stage Container",
        "kind": "group",
        "executor_key": "noop",
        "description": "把节点归到一个阶段，只聚合状态；成员关系来自连边或归属字段。",
        "inputs": [port("in", "输入")],
        "outputs": [port("out", "输出")],
        "config": [
            field("label", "显示名", "text", default="阶段"),
        ],
        "ui": {"group": "编排", "icon": "box", "color": "gray"},
    },
    # 以下四个是「引擎语义类型」：模板里原本写成 PASS / DECISION / TASKGRAPH /
    # RESTORE 这类硬编码 type，现在有了正式的类型键，旧 type 只在兼容表里存在。
    {
        "type_key": "core.pass",
        "name": "Pass-through",
        "kind": "control",
        "executor_key": "noop",
        "description": "把上游产物记为输入并原样放行；用于在工作流开头把想法落到图上。",
        "inputs": [port("in", "输入", required=False)],
        "outputs": [port("out", "输出")],
        "config": [
            field("label", "显示名", "text", default="直通"),
        ],
        "ui": {"group": "编排", "icon": "circle", "color": "gray"},
    },
    {
        "type_key": "core.decision",
        "name": "Decision Branch",
        "kind": "control",
        "executor_key": "condition",
        "description": "按表达式走一条出边；没有表达式时走唯一的默认边。",
        "inputs": [port("in", "输入")],
        "outputs": [port("out", "输出")],
        "config": [
            field("expr", "守卫表达式", "textarea", help_="留空表示总走默认分支。"),
        ],
        "ui": {"group": "编排", "icon": "branch", "color": "violet"},
    },
    {
        "type_key": "core.taskgraph",
        "name": "Task Graph",
        "kind": "fanout",
        "executor_key": "fanout",
        "description": "把任务文档解析成任务行并算出执行波次；expand 模式下直接派发执行。",
        "inputs": [port("in", "任务文档")],
        "outputs": [port("out", "任务集")],
        "config": [
            field("mode", "模式", "select", default="parse", options=["parse", "expand"]),
        ],
        "ui": {"group": "编排", "icon": "layers", "color": "violet"},
    },
    {
        "type_key": "core.checkpoint",
        "name": "Snapshot Checkpoint",
        "kind": "control",
        "executor_key": "noop",
        "description": "记录一份可回滚的快照，让失败的运行能从已知位置续跑。",
        "inputs": [port("in", "输入")],
        "outputs": [port("out", "输出")],
        "config": [
            field("label", "显示名", "text", default="检查点"),
        ],
        "ui": {"group": "编排", "icon": "clock", "color": "gray"},
    },
)

WEBHOOK_HINT = "http.request 与 notify.webhook 共用 http 原语，区别只在默认配置与界面分组。"


# ---------------- 角色类型：把角色层接进类型注册表 ----------------
# 角色类型与上面「执行原语类型」的区别：
# - 上面那些描述**怎么执行**（prompt / command / fanout / noop）；
# - 下面这些描述**这是谁的位置**（角色声明判据、证据、可挂任务槽），执行统一走
#   `role` 原语 → 角色层。config.role_key 可以换角色而不换类型，未指定时按
#   `roles.catalog.role_for_type_key` 的默认映射取。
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

# ---------------------------------------------------------------------------
# 角色类型矩阵：55 个角色各占一个类型键，一一对应，不合并、不共享。
#
# 为什么一个角色一个类型，而不是「十五个常用类型 + 角色配置」：
# 节点类型决定端口、默认配置与画布呈现，角色决定判据、证据与可挂任务槽。
# 两者若多对一，用户在画布上选「judge.qa」时不知道自己拿到的是初级评审
# 还是流程评审——判据不同，面板上必须看得出差别。留 legacy 类型只为兼容
# 旧图，新图一律从角色类型起步。
# ---------------------------------------------------------------------------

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


# (type_key, 名称, 角色键, 说明, kind, 家族)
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

# 关键角色的必填配置（其余只带 role_key 一项，够跑且不吓人）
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

BUILTIN_TYPES = BUILTIN_TYPES + ROLE_TYPES


def _list(value: Any) -> list[dict[str, Any]]:
    """只保留 dict 元素；非列表一律当空 —— 指纹计算必须容错。"""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def canonical(data: Any) -> str:
    """稳定序列化：键排序 + 紧凑分隔符 + 保留中文。"""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def type_fields(item: dict[str, Any]) -> dict[str, Any]:
    """参与内置指纹的字段（用户可改这些；builtin_key/hash 本身不算）。

    全部走 .get：调用方有时只给部分字段（例如测试里只给 name/kind），
    缺省值必须与 validate() 归一化后的结果一致，否则指纹会抖动。
    """
    return {
        "name": str(item.get("name") or ""),
        "kind": str(item.get("kind") or "exec"),
        "executor_key": str(item.get("executor_key") or ""),
        "description": str(item.get("description") or ""),
        "inputs": _list(item.get("inputs")),
        "outputs": _list(item.get("outputs")),
        "config": _list(item.get("config")),
        "ui": item.get("ui") if isinstance(item.get("ui"), dict) else {},
    }


def type_fingerprint(item: dict[str, Any]) -> str:
    payload = canonical(type_fields(item)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
