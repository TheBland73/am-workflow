"""节点角色：契约层。

分层（与 ``node_types`` 的关系）：

- ``node_types`` 回答「这个节点长什么样」——端口、配置字段、执行原语；
- ``roles``    回答「这个位置是谁、凭什么判定、要留下什么证据、能挂哪些任务」。

一个节点 = **一个角色实例 + 一组挂载任务**。角色本身不写业务代码，只声明契约：

1. ``task_slots``：它能挂载哪几类任务（每个槽一位"座位"，说明放什么、必需还是可选）；
2. ``criteria``：它凭什么说"通过"（退出码 / schema / AC 勾选 / 规则 / rubric / 状态 / 人工）；
3. ``evidence``：它必须留下什么证据，事后才能审计与回放；
4. ``logic``：不通过时去哪（重试 / 回流 / 回溯 / 升级 / 补偿）。

因此"编排器上画一个 Gate"不是画一个框，而是声明"这里允许一个布尔判据，且它必须
由程序可读的证据得出"。判定与动作分离、判据程序可读、副作用幂等或可补偿 —— 三条硬规则
落在结构上，而不是靠提示词约束。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ---------------- 角色家族 ----------------
# 家族是稳定轴：角色名会随产品话术变，家族不变。前端按家族分组展示。
FAMILIES: dict[str, dict[str, str]] = {
    "entrance": {"label": "入口与出口", "desc": "把外部请求收成一次可追溯的变更，并在收尾时把这次变更归档。"},
    "plan": {"label": "规划", "desc": "把需求与设计变成可执行、可验证的任务结构；不写实现。"},
    "exec": {"label": "执行", "desc": "产出代码或产物；执行角色不持有判定权。"},
    "control": {"label": "控制", "desc": "决定走哪条边、并行多少、何时合并、何时重试；不做业务判断。"},
    "judge": {"label": "判定", "desc": "只出结论与证据，不改产物；几种判据形态之间不能互相替代。"},
    "state": {"label": "状态与记忆", "desc": "快照、回滚、补偿、归档与记忆，让失败可以退一步而不是全量重跑。"},
    "human": {"label": "人工", "desc": "由人拍板的位置：挂起等待，不占执行槽。"},
    "govern": {"label": "治理", "desc": "预算、成本、SLO、评测、埋点与通知，管的是这次运行还能不能继续。"},
}

# ---------------- 判据形态 ----------------
# 五种判定形态必须分开：混成一个"QA 节点"，门禁就只会"报"不会"拦"。
CRITERIA: dict[str, dict[str, str]] = {
    "exit_code": {"label": "命令退出码", "desc": "跑一条命令看退出码。最硬也最便宜，能用就用它。"},
    "schema": {"label": "结构契约", "desc": "JSON schema、字段齐全、类型正确；格式错的东西不往下游走。"},
    "ac": {"label": "验收条目", "desc": "Given/When/Then 式陈述或勾选式验收条目，每一条都要对得上证据。"},
    "rules": {"label": "规则集", "desc": "内容边界与顺序约束（禁项、必填项、路径白名单），可以触发短路。"},
    "rubric": {"label": "评分表", "desc": "多维度打分比对阈值，判的是质量；必须写明不可执行建议的降级规则。"},
    "trace": {"label": "编号追溯", "desc": "需求、设计、任务、测试与代码首尾相连；断链即判不通过。"},
    "state": {"label": "状态一致性", "desc": "比对快照与当前状态，或确认下游是否已失效；这是回滚类角色的判据。"},
    "manual": {"label": "人工决定", "desc": "由人看证据做判断；系统只负责把证据铺全。"},
    "none": {"label": "不做判定", "desc": "只干活或只转发、不给出通过或失败结论的执行、控制与观测角色。"},
}

# ---------------- 挂载策略 ----------------
# strict：槽位不满足即拒绝启动（配置错误必须暴露）；advisory：记警告照跑；
# forbidden：本角色不挂任务，挂了就是画错了。
MOUNT_POLICIES = ("strict", "advisory", "forbidden")

VERDICTS = ("pass", "fail", "block", "rework", "wait", "skip")


class RoleError(RuntimeError):
    """角色契约层错误：配置缺失、挂载不合法、前置证据不存在。"""

    def __init__(self, message: str, *, role_key: str = "", fatal: bool = True,
                 hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.role_key = role_key
        self.fatal = fatal
        self.hint = hint


@dataclass(frozen=True)
class TaskSlot:
    """任务槽：角色身上的一个"座位"。

    节点挂载的任务集按槽归位。槽声明的是"这里该放什么"，不是具体任务——
    具体任务是计划层的实例（``PlanTask``），运行期是 ``Task`` 行。
    """

    slot_key: str
    label: str
    desc: str = ""
    required: bool = False
    multiple: bool = True
    role_keys: tuple[str, ...] = ()  # 允许挂进来的任务角色；空 = 不限

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_key": self.slot_key,
            "label": self.label,
            "desc": self.desc,
            "required": self.required,
            "multiple": self.multiple,
            "role_keys": list(self.role_keys),
        }


@dataclass(frozen=True)
class RoleSpec:
    """角色声明。"""

    role_key: str
    name: str
    family: str
    node_type: str          # 默认 type_key（必须存在于 node_types 内置目录）
    kind: str               # exec / wait / control / group / fanout / subflow
    criteria: str = "none"  # CRITERIA 的键
    delegates: str = "none"  # 内部真正干活的执行原语：prompt / command / manual / none
    task_slots: tuple[TaskSlot, ...] = ()
    mount_policy: str = "advisory"
    # 任务来源：mounted = 只看挂在本节点上的任务（缺必需槽即挂载不合法）；
    # run = 看整轮运行的任务集（判定角色按工件审全量任务，节点本身不必挂任务）。
    # 后者不做槽校验：它的槽只是"审哪些任务"的说明，不是装配契约。
    task_scope: str = "mounted"
    evidence: tuple[str, ...] = ()
    stage: str = ""
    blocking: bool = True   # 是否阻塞主链（false = 旁路观测）
    human: bool = False
    dynamic: bool = False   # 会在运行期改变图结构
    idempotent: bool = True
    description: str = ""   # 它解决什么问题（为什么不能用别的角色替代）
    when: str = ""          # 什么时候用它
    logic: str = ""         # 判定逻辑、失败走向、上限
    config_fields: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    legacy_types: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_key": self.role_key,
            "name": self.name,
            "family": self.family,
            "family_label": FAMILIES.get(self.family, {}).get("label", self.family),
            "node_type": self.node_type,
            "kind": self.kind,
            "criteria": self.criteria,
            "criteria_label": CRITERIA.get(self.criteria, {}).get("label", self.criteria),
            "delegates": self.delegates,
            "task_slots": [slot.to_dict() for slot in self.task_slots],
            "mount_policy": self.mount_policy,
            "task_scope": self.task_scope,
            "evidence": list(self.evidence),
            "stage": self.stage,
            "blocking": self.blocking,
            "human": self.human,
            "dynamic": self.dynamic,
            "idempotent": self.idempotent,
            "description": self.description,
            "when": self.when,
            "logic": self.logic,
            "config_fields": list(self.config_fields),
            "aliases": list(self.aliases),
            "legacy_types": list(self.legacy_types),
        }


@dataclass
class RoleContext:
    """一次角色执行的上下文：节点 + 角色 + 挂载任务集。"""

    spec: RoleSpec
    node: Any                       # runners.NodeContext
    tasks: list[dict] = field(default_factory=list)
    slots: dict[str, list[dict]] = field(default_factory=dict)
    mount_issues: list[dict] = field(default_factory=list)
    issued: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- 便捷访问 ----
    @property
    def run_id(self) -> str:
        return self.node.run_id

    @property
    def node_id(self) -> int:
        return self.node.node_id

    @property
    def node_key(self) -> str:
        return self.node.node_key

    @property
    def attempt_no(self) -> int:
        return getattr(self.node, "attempt_no", 0) or 0

    @property
    def config(self) -> dict:
        return dict(getattr(self.node, "config", None) or {})

    @property
    def feedback(self) -> str:
        return str(getattr(self.node, "feedback", "") or "")

    @property
    def idea(self) -> str:
        return str(getattr(self.node, "idea", "") or "")

    def cfg(self, key: str, default: Any = None) -> Any:
        value = self.config.get(key, default)
        return default if value in (None, "") else value

    def tasks_of(self, slot_key: str) -> list[dict]:
        return list(self.slots.get(slot_key) or [])

    def task_uids(self, slot_key: str = "") -> list[str]:
        rows = self.tasks_of(slot_key) if slot_key else list(self.tasks)
        return [str(row.get("task_uid")) for row in rows if row.get("task_uid")]

    def first_task_uid(self) -> str | None:
        uids = self.task_uids()
        return uids[0] if uids else None

    # ---- 证据 ----
    def evidence(self, key: str, value: Any) -> None:
        self.issued[key] = value

    def metric(self, key: str, value: float) -> None:
        self.metrics[key] = float(value)

    async def emit(self, type_: str, payload: dict | None = None) -> None:
        from app.engine.events import emit

        await emit(self.run_id, type_, self.node_id, payload or {})


@dataclass
class RoleResult:
    """角色执行结果：结论 + 证据 + 走向。"""

    verdict: str = "pass"
    summary: str = ""
    route: str | None = None
    restore_to: str | None = None
    evidences: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)
    blocking: int = 0
    targets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "summary": self.summary or "已完成",
            "verdict": self.verdict,
            "role_verdict": self.verdict,
        }
        if self.route:
            data["route"] = self.route
        if self.restore_to:
            data["restore_to"] = self.restore_to
        if self.evidences:
            data["evidence"] = self.evidences
        if self.metrics:
            data["metrics"] = self.metrics
        if self.details:
            data["details"] = self.details
        if self.blocking:
            data["blocking"] = self.blocking
        if self.targets:
            data["targets"] = self.targets
        return data
