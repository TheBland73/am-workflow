"""执行原语到节点类型的映射，以及内置原语类型字面量。"""

from __future__ import annotations

from typing import Any

from app.engine import state_keys

from .common import field, port

# 状态契约（P0-3 S3）：泛化执行类型（agent.task / agent.review 等）会顶替多种旧 type，
# 读面实际由 `runners.base.DEFAULT_INPUTS` 决定；这里按全集声明，声明窄了会在真实流程里误报。
_READ_ANY: list[str] = [
    state_keys.kind(kind)
    for kind in (
        "idea",
        "discussion",
        "proposal",
        "requirement",
        "design",
        "task",
        "test",
        "changelog",
        "review",
        "cost_summary",
    )
]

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

BUILTIN_TYPES: tuple[dict[str, Any], ...] = (
    {
        "type_key": "agent.task",
        "name": "Agent Task",
        "kind": "exec",
        "executor_key": "prompt",
        "description": "通用执行节点：用一条提示驱动模型，交付一个可验证的工作单元。",
        "inputs": [port("in", "上游输入"), port("context", "参考材料")],
        "outputs": [port("out", "文本输出"), port("result", "结构化结果")],
        "reads": _READ_ANY,
        "writes": [
            state_keys.result("task_uid"),
            state_keys.result("steps"),
            state_keys.result("git_branch"),
            state_keys.result("git_sha"),
            state_keys.result("workspace_digest"),
            state_keys.result("workspace_changed"),
        ],
        "routes": [],
        "config": [
            field("instruction", "指令", "textarea", required=True, help_="模型该做什么；不要重复平台规则。"),
            field(
                "role",
                "角色模板",
                "text",
                default="dev",
                help_="绑定 agent_templates 里的角色，由它决定系统提示与工具。",
            ),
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
        "reads": _READ_ANY,
        "writes": [
            state_keys.result("verdict"),
            state_keys.result("issues"),
            state_keys.result("blocking"),
            state_keys.result("targets"),
            state_keys.result("round"),
        ],
        "routes": ["pass", "block"],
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
        "reads": _READ_ANY,
        "writes": [
            state_keys.result("meeting_id"),
            state_keys.result("suspended"),
            state_keys.result("already_waiting"),
            state_keys.result("checkpoint"),
            state_keys.result("reroute"),
            # 三协议（discussion/review/confirm）各有自己的收尾键：一个类型顶三个协议，
            # 声明取并集（同 `_READ_ANY` 的道理），否则真机跑哪种都要报越界。
            # 见 backend/app/meeting/runner.py 的 `**result.extra` 与 steps.py/roster.py 的 done(...)。
            state_keys.result("done"),
            state_keys.result("decision_points"),
            state_keys.result("deferred"),
            state_keys.result("minutes"),
            state_keys.result("rounds"),
            state_keys.result("verdict"),
            state_keys.result("issues"),
            state_keys.result("blocking"),
            state_keys.result("items"),
            state_keys.result("precheck_ok"),
            state_keys.result("precheck_reason"),
            state_keys.result("accepted_by_user"),
            state_keys.result("report"),
        ],
        # 三协议共用一个类型，路由词表来自各自的协议与角色结论（accept/conditional/return/
        # pass/done/目标节点 uid…），属开放词汇：`["*"]` 表示不逐个列举。
        "routes": ["*"],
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
        "reads": _READ_ANY,
        "writes": [
            state_keys.result("command"),
            state_keys.result("detect"),
            state_keys.result("output"),
            state_keys.result("skipped"),
            state_keys.result("artifact_check"),
        ],
        "routes": ["pass", "fail"],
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
        "reads": [],
        "writes": [state_keys.result("approved"), state_keys.result("rejected")],
        "routes": ["approved", "rejected"],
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
        "reads": [],
        "writes": [state_keys.result("ok"), state_keys.result("status")],
        "routes": [],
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
        "reads": [],
        "writes": [state_keys.result("body"), state_keys.result("status")],
        "routes": [],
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
        "reads": ["artifact:design", "artifact:task"],
        "writes": [state_keys.result("tasks"), state_keys.result("nodes")],
        "routes": [],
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
        "reads": [],
        "writes": [state_keys.result("route")],
        "routes": ["true", "false"],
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
        "reads": [],
        "writes": [
            state_keys.result("rounds"),
            state_keys.result("max_rounds"),
            state_keys.result("exhausted"),
        ],
        "routes": ["done", "exhausted"],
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
