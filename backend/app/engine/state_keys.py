"""状态 key 的唯一登记处（P0-3 / `docs/adr/0009-节点状态契约.md` §2）。

这个模块回答三个问题，答案只在这里维护：

1. **一个 key 是什么**：`artifact:<kind>` 是上游产出的正文，`result:<key>` 是节点回执里的结果键；
2. **它怎么合并**：七种 reducer，多个节点写同一个 key 时的合并方式；
3. **谁写谁读**：`produced_by` / `consumed_by` 只用于文档与静态校验的提示，运行时不做推断。

边界（ADR-0009 §1）：`Task.status`、`task.md` 是**副作用**不是状态，不进这张表；判据是
「下游会读到的，才叫状态」。所以 82 个候选键里只有 18 个进登记表，其余是内部子类型
（`text_delta`、`author_revise` 等），它们随产物正文走，不需要独立身份。

登记表**不是白名单**：声明式契约的判据是「节点写了自己声明的键」，不是「键在表里」。
对未登记的良构 key，`resolve()` 会合成一个 `declared=False` 的占位（reducer=`replace`），
真正的拦截发生在 `dispatch()` 的声明比对里（S3）。这样登记表能慢慢补全，而不会因为
少录一条就把正常的写入打死。
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final

ARTIFACT_PREFIX: Final = "artifact:"
RESULT_PREFIX: Final = "result:"

#: 七种 reducer。前四种是列表/字典语义，后三种是数值与「先写者赢」。
REDUCERS: Final = ("replace", "append", "appendUnique", "merge", "sum", "max", "min", "firstWrite")

#: 结果键里由执行层回填、不需要节点声明的内部键（`dispatch()` 与校验器共用）。
INTERNAL_RESULT_KEYS: Final = frozenset(
    {
        "summary",
        "artifact",
        "artifact_kind",
        "artifact_version",
        "tokens",
        "cost_usd",
        "elapsed_s",
    }
)


class StateContractError(ValueError):
    """状态契约相关的错误基类，带一个稳定的错误码，方便前端与日志对齐。"""

    code = "state_contract"

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class UndeclaredKey(StateContractError):  # noqa: N818 — 名字与 ADR-0009 §4 的错误码对齐
    """key 既没有前缀也不在登记表里。"""

    code = "key_undeclared"


class UndeclaredRead(StateContractError):  # noqa: N818 — 同上（read_undeclared）
    """节点读了一个它没有声明过的 key（S3 起由 `dispatch()` 抛出）。"""

    code = "read_undeclared"


class UndeclaredWrite(StateContractError):  # noqa: N818 — 同上（write_undeclared）
    """节点写了它没有声明过的 key（S3 起由 `dispatch()` 抛出）。"""

    code = "write_undeclared"


class UnroutedBranch(StateContractError):  # noqa: N818 — 同上（branch_unrouted）
    """节点给出的分支值没有对应的出边条件（S3 起由 `dispatch()` 抛出）。"""

    code = "branch_unrouted"


@dataclass(frozen=True)
class StateKey:
    """一条状态 key 的登记项。"""

    key: str
    reducer: str = "replace"
    produced_by: tuple[str, ...] = ()
    consumed_by: tuple[str, ...] = ()
    doc: str = ""
    declared: bool = True

    @property
    def is_artifact(self) -> bool:
        return self.key.startswith(ARTIFACT_PREFIX)

    @property
    def kind(self) -> str:
        """产物 kind（只对 `artifact:` 有意义，否则空串）。"""
        return self.key[len(ARTIFACT_PREFIX) :] if self.is_artifact else ""

    @property
    def name(self) -> str:
        """去掉前缀后的短名，日志里用它。"""
        for prefix in (ARTIFACT_PREFIX, RESULT_PREFIX):
            if self.key.startswith(prefix):
                return self.key[len(prefix) :]
        return self.key


def kind(name: str) -> str:
    """拼一个产物 key：`kind("review") -> "artifact:review"`。"""
    return f"{ARTIFACT_PREFIX}{_clean(name)}"


def result(name: str) -> str:
    """拼一个结果 key：`result("verdict") -> "result:verdict"`。"""
    return f"{RESULT_PREFIX}{_clean(name)}"


def _clean(name: str) -> str:
    value = str(name or "").strip()
    if not value:
        raise UndeclaredKey("状态 key 不能为空", "产物用 kind('review')，结果用 result('verdict')。")
    if ":" in value:
        raise UndeclaredKey(
            f"key 里不要再带冒号：{value!r}",
            "前缀由 state_keys.kind()/result() 负责拼，传进来只要短名。",
        )
    return value


#: 登记表本体。键是带前缀的全名，值是 `StateKey`。
#: 顺序按「产物 → 结果」排，新增条目跟着同一段追加，方便对账。
_ENTRIES: Final[tuple[StateKey, ...]] = (
    # ── 产物通道：6 个真被 read_artifact() 读的 kind（S1 盘点结果）
    StateKey(
        kind("requirement"),
        produced_by=("agent.requirement", "discussion"),
        consumed_by=("agent.design", "agent.task", "agent.test"),
        doc="需求正文，设计/任务/测试三条线都从这里取条目",
    ),
    StateKey(
        kind("design"),
        produced_by=("agent.design",),
        consumed_by=("agent.task",),
        doc="设计正文，任务拆解的输入",
    ),
    StateKey(
        kind("proposal"),
        produced_by=("agent.proposal",),
        consumed_by=("agent.review",),
        doc="方案正文，评审节点的核对对象",
    ),
    StateKey(
        kind("review"),
        produced_by=("agent.review",),
        consumed_by=("agent.author_revise", "branch.condition"),
        doc="评审意见；verdict 与之配套走结果通道",
    ),
    StateKey(
        kind("task"),
        produced_by=("agent.task", "fanout.tasks"),
        consumed_by=("agent.dev", "verify.command"),
        doc="单个任务说明（task.md 的正文由 DocStore 独占写）",
    ),
    StateKey(
        kind("test"),
        produced_by=("agent.test",),
        consumed_by=("verify.command",),
        doc="测试报告正文",
    ),
    # ── 结果通道：编排器真正消费的 12 个键（S1 盘点结果）
    StateKey(
        result("verdict"),
        produced_by=("agent.review", "verify.command"),
        consumed_by=("branch.condition", "orchestrator"),
        doc="评审/校验结论，驱动出边条件",
    ),
    StateKey(
        result("issues"),
        reducer="append",
        produced_by=("agent.review",),
        consumed_by=("agent.author_revise",),
        doc="评审意见列表，回流给作者节点",
    ),
    StateKey(
        result("targets"),
        produced_by=("agent.review",),
        consumed_by=("orchestrator",),
        doc="要返工的节点清单（runtime 定位用）",
    ),
    StateKey(
        result("blocking"),
        produced_by=("agent.review", "verify.command"),
        consumed_by=("orchestrator",),
        doc="硬阻断标记，直接影响是否进人工门",
    ),
    StateKey(
        result("suspended"),
        produced_by=("gate.human", "meeting.protocol"),
        consumed_by=("orchestrator",),
        doc="挂起标记：等待人工确认或组会决议",
    ),
    StateKey(
        result("reroute"),
        produced_by=("agent.review", "branch.condition"),
        consumed_by=("orchestrator",),
        doc="改道目标节点 uid",
    ),
    StateKey(
        result("restore_to"),
        produced_by=("gate.human", "meeting.protocol"),
        consumed_by=("orchestrator",),
        doc="恢复现场：回到哪个节点继续",
    ),
    StateKey(
        result("rounds"),
        reducer="max",
        produced_by=("orchestrator",),
        consumed_by=("branch.condition", "loop.until"),
        doc="返工轮次计数，配合 loop 上限",
    ),
    StateKey(
        result("exhausted"),
        produced_by=("loop.until", "orchestrator"),
        consumed_by=("branch.condition",),
        doc="轮次用尽标记",
    ),
    StateKey(
        result("round"),
        produced_by=("orchestrator",),
        consumed_by=("orchestrator",),
        doc="当前循环内的第几轮",
    ),
    StateKey(
        result("checkpoint"),
        reducer="firstWrite",
        produced_by=("orchestrator",),
        consumed_by=("orchestrator",),
        doc="节点开跑前的现场快照指针",
    ),
    StateKey(
        result("meeting_id"),
        reducer="firstWrite",
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="会议节点产出的会议 id",
    ),
    # ── 会议三协议的收尾键（S3 真机 e2e 抓出来的：runner 把 extra 摊进结果）
    StateKey(
        result("already_waiting"),
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="会议节点再次进入时发现已经在等人工，直接挂起不重复建会",
    ),
    StateKey(
        result("done"),
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="会议走到 done 分支（区别于 suspend / reroute）",
    ),
    StateKey(
        result("decision_points"),
        reducer="append",
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator", "agent.task"),
        doc="确认式会议里逐条拍板的决议点",
    ),
    StateKey(
        result("deferred"),
        reducer="append",
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="会上决定缓办的事项",
    ),
    StateKey(
        result("minutes"),
        reducer="firstWrite",
        produced_by=("meeting.protocol",),
        consumed_by=("agent.task",),
        doc="会议纪要正文（讨论式协议的产物）",
    ),
    StateKey(
        result("items"),
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="评审/确认式会议处理过的条目数",
    ),
    StateKey(
        result("precheck_ok"),
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="会议自检是否通过（不通过会直接升级成人工确认点）",
    ),
    StateKey(
        result("precheck_reason"),
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="自检不通过的原因，随确认点一起给人看",
    ),
    StateKey(
        result("accepted_by_user"),
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator",),
        doc="人在确认式会议上拍板接受",
    ),
    StateKey(
        result("report"),
        reducer="firstWrite",
        produced_by=("meeting.protocol",),
        consumed_by=("orchestrator", "agent.task"),
        doc="评审式会议的汇总报告正文",
    ),
)

REGISTRY: Final[dict[str, StateKey]] = {entry.key: entry for entry in _ENTRIES}


def is_state_key(value: str) -> bool:
    """这个字符串看起来是不是一个状态 key（不校验是否登记）。"""
    return str(value or "").startswith((ARTIFACT_PREFIX, RESULT_PREFIX))


def resolve(key: str) -> StateKey:
    """取登记项；未登记但前缀合法的 key 返回 `declared=False` 的占位。"""
    name = str(key or "").strip()
    if not name:
        raise UndeclaredKey("状态 key 不能为空", "见 state_keys.kind()/result()。")
    entry = REGISTRY.get(name)
    if entry is not None:
        return entry
    if name.startswith(ARTIFACT_PREFIX) or name.startswith(RESULT_PREFIX):
        head = name.split(":", 1)[1]
        if not head:
            raise UndeclaredKey(f"key 缺少短名：{name!r}", "形如 artifact:review 或 result:verdict。")
        return StateKey(name, declared=False)
    raise UndeclaredKey(
        f"不认识的状态 key：{name!r}",
        "状态只有两条通道：artifact:<kind> 与 result:<key>；其它字段（如 status、task.md）是副作用。",
    )


def entries() -> tuple[StateKey, ...]:
    """登记表快照（按登记顺序）。"""
    return _ENTRIES


def reducer_of(key: str) -> str:
    return resolve(key).reducer


# ── 读侧观测（S3） ──
#
# 「节点读了什么」过去只有静态约定（`runners.base.DEFAULT_INPUTS`），运行期无迹可查。
# 这里给一次节点执行开一个记录窗口：`begin_reads()` 开、`end_reads()` 收，
# `note_read()` 由真正取工件正文的地方调用。窗口没开时 `note_read()` 是空操作，
# 所以在 runner 之外（CLI、脚本、测试）调用同一函数不会产生副作用。
_READS: ContextVar[list[str] | None] = ContextVar("am_state_reads", default=None)


def begin_reads() -> list[str]:
    """开一个记录窗口，返回收集用的列表（同一协程内嵌套调用会覆盖外层的窗口）。"""
    buf: list[str] = []
    _READS.set(buf)
    return buf


def end_reads() -> list[str]:
    """关窗口并返回这次读到的 kind（去重、保序）。"""
    buf = _READS.get() or []
    _READS.set(None)
    return list(buf)


def note_read(kind: str) -> None:
    """记一次产物读取；窗口没开时什么都不做。"""
    buf = _READS.get()
    name = str(kind or "").strip()
    if buf is None or not name or name in buf:
        return
    buf.append(name)

