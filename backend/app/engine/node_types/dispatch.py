"""节点分发：把节点的 type / type_key 解析成「执行原语」，再交给对应实现。

工业流编排里，节点类型是声明、执行原语是能力。这里只做三件事：

1. 解析：``type_key`` 优先（来自节点配置或流程定义），否则按旧 ``type`` 走兼容表；
   解析顺序见 :func:`app.engine.node_types.registry.resolve`（预设 → 六原语 → 自建类型）；
2. 路由：按原语（prompt / command / fanout / condition / noop …）分派到唯一实现；
3. 同一原语下的业务差异走**预设参数**（``presets.handler_for(key)`` 查表），
   这里不再出现「类型键 == "agent.review"」这类业务分支（红线 3：分支上图和参数）。

迁移期兼容：模板里的节点仍写 ``PASS`` / ``AGENT`` / ``VERIFY`` 这类旧 type，
``LEGACY`` 表把它们映射到类型键与原语，行为与改造前逐字等价（含固定的 summary 文案）。
等流程定义可编辑后，新节点直接写 ``type_key``，旧分支自然退场。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.node_types.catalog.common import LOOP_DEFAULT_MAX_ROUNDS, LOOP_MAX_ROUNDS_CAP, PENDING_EXECUTORS
from app.engine.node_types.presets import handler_for
from app.engine.node_types.registry import NodeTypeError, resolve_executor

Handler = Callable[..., Awaitable[dict]]

# 旧 type -> (类型键, 执行原语, 固定文案)。文案里的 {type} 用旧 type 替换。
LEGACY: dict[str, tuple[str, str, str | None]] = {
    "PASS": ("core.pass", "noop", "输入已记录"),
    "AGENT": ("agent.task", "prompt", None),
    "VERIFY": ("verify.command", "command", None),
    "REVIEW": ("agent.review", "prompt", None),
    "TASKGRAPH": ("core.taskgraph", "fanout", None),
    "DECISION": ("core.decision", "condition", "无分支条件，直接放行"),
    "RESTORE": ("core.checkpoint", "noop", "{type} 节点通过"),
    "CHECKPOINT": ("core.checkpoint", "noop", "{type} 节点通过"),
    "GROUP": ("group.stage", "noop", "分组完成"),
    "MEETING": ("meeting.protocol", "meeting", None),
}

# 尚未实现的执行原语：给出明确错误，而不是静默通过。
# 定义在 catalog 里（调色板要用同一份，避免两处漂移），这里保留 `PENDING` 这个名字。
PENDING = PENDING_EXECUTORS

_handlers: dict[str, Handler] | None = None


def _build() -> dict[str, Handler]:
    """惰性构造，避免 runners 与 node_types 之间循环导入。"""
    from app.engine import nodes as runners_mod

    # 同一原语（prompt）下的三种实现：按**预设参数**里的 handler 名查表，
    # 不比较类型键。agent.task 的 handler 是 doc_or_dev——带 task_uid 参数就走
    # dev（参数决定，不是类型决定），否则走文档类 agent；agent.review 走 review。
    _prompt_impls = {
        "doc": "_run_doc_agent",
        "dev": "_run_dev",
        "review": "_run_review",
    }

    async def prompt(ctx, legacy, summary, key):
        name = handler_for(key) or "doc"
        if name == "doc_or_dev":
            name = "dev" if (ctx.config or {}).get("task_uid") else "doc"
        # 属性在调用时取（不在建表时绑定），测试与运行期替换实现都还能生效。
        impl = getattr(runners_mod, _prompt_impls.get(name, "_run_doc_agent"))
        return await impl(ctx)

    async def command(ctx, legacy, summary, key):
        return await runners_mod._run_verify(ctx)

    async def fanout(ctx, legacy, summary, key):
        return await runners_mod._run_taskgraph(ctx)

    async def condition(ctx, legacy, summary, key):
        return {"summary": summary or "条件满足，继续"}

    async def noop(ctx, legacy, summary, key):
        return {"summary": summary or f"{ctx.name} 已完成"}

    async def manual(ctx, legacy, summary, key):
        # 人工节点由编排器在跑模型之前拦下；走到这里说明配置有误。
        raise runners_mod.NodeFailureError(f"人工节点 {ctx.node_key} 应由编排器处理，执行器不接管", fatal=True)

    async def role(ctx, legacy, summary, key):
        # 角色层：类型只说「这是谁的位置」，判据、证据与任务槽都由角色声明。
        from app.engine.roles import runtime as runtime_mod

        return await runtime_mod.run(ctx)

    async def meeting(ctx, legacy, summary, key):
        # 会议层：协议由节点 config.protocol 决定（discussion / review / confirm）。
        from app.meeting.runner import run_meeting

        return await run_meeting(ctx)

    return {
        "prompt": prompt,
        "command": command,
        "fanout": fanout,
        "condition": condition,
        "noop": noop,
        "manual": manual,
        "role": role,
        "meeting": meeting,
    }


def handlers() -> dict[str, Handler]:
    global _handlers
    if _handlers is None:
        _handlers = {**_build(), "loop": _loop}
    return _handlers


def type_key_for(ctx) -> str:
    """节点显式指定的类型键；没有就返回空串（调用方回落到兼容表）。"""
    raw = getattr(ctx, "type_key", "") or ""
    if not raw:
        raw = (getattr(ctx, "config", None) or {}).get("type_key") or ""
    return str(raw).strip()


def resolve(type_key: str, legacy: str) -> tuple[str, str]:
    """返回 (实际使用的类型键, 执行原语)。

    解析顺序由 :func:`registry.resolve` 定：**预设 → 六原语名 → 自建类型**；预设缺库行
    也能解析（声明在代码里，库是投影），所以旧库不用先种子化。
    显式给了 type_key 但类型不存在/已停用时直接失败：治理层的问题必须暴露，
    不能悄悄退回旧分支。没给 type_key 时才用兼容表兜底。
    """
    spec = LEGACY.get(legacy)
    fallback_key = spec[0] if spec else ""
    fallback_executor = spec[1] if spec else ""

    key = type_key or fallback_key
    if not key:
        from app.engine.nodes import NodeFailureError

        raise NodeFailureError(f"不支持的节点类型：{legacy or '（空）'}", fatal=True)

    try:
        return key, resolve_executor(key)
    except NodeTypeError as exc:
        from app.engine.nodes import NodeFailureError

        if type_key:
            hint = f" - {exc.hint}" if exc.hint else ""
            raise NodeFailureError(
                f"节点类型 {type_key} 不可用：{exc.message}{hint}",
                fatal=True,
            ) from exc
        # 内置类型没种进库（例如旧库未迁移）时，兼容表仍能跑完本次执行。
        return fallback_key or key, fallback_executor or "noop"


async def dispatch(ctx) -> dict:
    """执行一个节点。签名与 `runners.execute_node` 一致。"""
    from app.engine.nodes import NodeFailureError

    legacy = str(getattr(ctx, "type", "") or "").upper()
    key, executor = resolve(type_key_for(ctx), legacy)

    spec = LEGACY.get(legacy)
    summary = spec[2].replace("{type}", legacy) if spec and spec[2] else None

    handler = handlers().get(executor)
    if handler is not None:
        return await _run_guarded(handler, ctx, legacy, summary, key)

    if executor in PENDING:
        raise NodeFailureError(
            f"执行器 {executor}（{PENDING[executor]}）尚未实现，节点类型 {key} 不可用",
            fatal=True,
        )
    raise NodeFailureError(f"未知执行器 {executor}（节点类型 {key}）", fatal=True)


# ---------------- loop 原语 ----------------
#
# 新增原语一律追加在文件末尾：本文件被文档按行号引用（`docs/guides/03-工程约定.md`、
# `docs/architecture/04-节点与角色体系.md`），在既有分支之间插入会让一批 `path:line` 整体失效。
# `handlers()` 负责把这里的实现并进 handler 表，`_build()` 不必再改。


def round_budget(ctx) -> int:
    """循环节点的轮数预算：配置缺失或非法回落到默认值，越界截到上限。"""
    raw = (getattr(ctx, "config", None) or {}).get("max_rounds", LOOP_DEFAULT_MAX_ROUNDS)
    try:
        rounds = int(raw)
    except (TypeError, ValueError):
        rounds = LOOP_DEFAULT_MAX_ROUNDS
    return max(1, min(rounds, LOOP_MAX_ROUNDS_CAP))


async def _loop(ctx, legacy, summary, key) -> dict:
    """循环原语：只回答"这一轮之后还跑不跑"，不自己执行内部子图。

    终止判据只有轮数：同一节点每被调度一次就多一条 attempt（``attempt_no`` 从 1 递增），
    超过预算即触达上限、走 ``exhausted`` 出边，否则走 ``done`` 继续。子图由编排器沿回边
    重跑；"节点自己展开并驱动一段图"要等整图接管（W5-03）。

    两点边界写在这里，免得后人当 bug 修：

    1. 轮数用的是 ``attempt_no``，它和控制节点自身的失败重试共用同一个计数。``loop.until``
       是 control 类型、本实现不抛错，所以实际只有回边会把它加上去——但若哪天给循环节点
       配了重试，"重试一次"会被算成"多跑一轮"。
    2. ``condition`` 表达式在这一层还不求值（与 ``condition`` 原语同阶段），所以这里不按
       表达式提前退出；表达式留给整图接管后接。
    """
    budget = round_budget(ctx)
    rounds = max(1, int(getattr(ctx, "attempt_no", 1) or 1))
    exhausted = rounds > budget
    text = (
        f"循环触达上限（{budget} 轮），走 exhausted"
        if exhausted
        else f"循环第 {rounds}/{budget} 轮，走 done"
    )
    return {"summary": text, "rounds": rounds, "max_rounds": budget, "exhausted": exhausted}


# ---------------- 状态契约（P0-3 S3） ----------------
#
# 强制点只有这一处：所有节点最终都从 `dispatch()` 出去，绕过它就等于绕过契约。
# 读侧靠 `state_keys` 的窗口观测（`runners/common._artifact_body()` 每取一次正文记一笔），
# 写侧比对 handler 返回的结果键，路由侧比对 verdict / exhausted / route。


async def _run_guarded(handler: Handler, ctx, legacy: str, summary: str | None, key: str) -> dict:
    """跑一次 handler，并在返回前校验它有没有越界读写状态。"""
    from app import state_guard
    from app.engine import state_keys

    state_keys.begin_reads()
    try:
        result = await handler(ctx, legacy, summary, key)
    finally:
        reads = state_keys.end_reads()
    state_guard.check(
        node_type=key,
        result=result,
        reads=reads,
        node_key=str(getattr(ctx, "node_key", "") or ""),
    )
    return result
