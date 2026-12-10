"""节点分发：把节点的 type / type_key 解析成「执行原语」，再交给对应实现。

工业流编排里，节点类型是声明、执行原语是能力。这里只做两件事：

1. 解析：``type_key`` 优先（来自节点配置或流程定义），否则按旧 ``type`` 走兼容表；
2. 路由：按原语（prompt / command / fanout / condition / noop …）分派到唯一实现。

迁移期兼容：模板里的 18 个节点仍写 ``PASS`` / ``AGENT`` / ``VERIFY`` 这类旧 type，
``LEGACY`` 表把它们映射到类型键与原语，行为与改造前逐字等价（含固定的 summary 文案）。
等流程定义可编辑后，新节点直接写 ``type_key``，旧分支自然退场。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.engine.node_types.catalog.spec_builders import PENDING_EXECUTORS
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
    from app.engine import runners as runners_mod

    async def prompt(ctx, legacy, summary, key):
        # 类型决定实现：评审走评审回路，任务级执行走 dev，其余是文档类 Agent。
        if key == "agent.review":
            return await runners_mod._run_review(ctx)
        if (ctx.config or {}).get("task_uid"):
            return await runners_mod._run_dev(ctx)
        return await runners_mod._run_doc_agent(ctx)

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
        _handlers = {**_build(), "timer": _timer, "http": _http, "subflow": _subflow, "loop": _loop}
    return _handlers


def type_key_for(ctx) -> str:
    """节点显式指定的类型键；没有就返回空串（调用方回落到兼容表）。"""
    raw = getattr(ctx, "type_key", "") or ""
    if not raw:
        raw = (getattr(ctx, "config", None) or {}).get("type_key") or ""
    return str(raw).strip()


def resolve(type_key: str, legacy: str) -> tuple[str, str]:
    """返回 (实际使用的类型键, 执行原语)。

    显式给了 type_key 但类型不存在/已停用时直接失败：治理层的问题必须暴露，
    不能悄悄退回旧分支。没给 type_key 时才用兼容表兜底。
    """
    spec = LEGACY.get(legacy)
    fallback_key = spec[0] if spec else ""
    fallback_executor = spec[1] if spec else ""

    key = type_key or fallback_key
    if not key:
        from app.engine.runners import NodeFailureError

        raise NodeFailureError(f"不支持的节点类型：{legacy or '（空）'}", fatal=True)

    try:
        return key, resolve_executor(key)
    except NodeTypeError as exc:
        from app.engine.runners import NodeFailureError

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
    from app.engine.runners import NodeFailureError

    legacy = str(getattr(ctx, "type", "") or "").upper()
    key, executor = resolve(type_key_for(ctx), legacy)

    spec = LEGACY.get(legacy)
    summary = spec[2].replace("{type}", legacy) if spec and spec[2] else None

    handler = handlers().get(executor)
    if handler is not None:
        return await handler(ctx, legacy, summary, key)

    if executor in PENDING:
        raise NodeFailureError(
            f"执行器 {executor}（{PENDING[executor]}）尚未实现，节点类型 {key} 不可用",
            fatal=True,
        )
    raise NodeFailureError(f"未知执行器 {executor}（节点类型 {key}）", fatal=True)


# ---------------- timer / http / subflow / loop 原语 ----------------
#
# 新增原语一律追加在文件末尾：本文件被文档按行号引用，在既有分支之间插入会让一批
# `path:line` 整体失效。`handlers()` 负责把这里的实现并进 handler 表，`_build()` 不必再改。

# 单次等待上限：定时节点不是无限沉睡的入口，超长等待交给节点超时与重试策略。
TIMER_MAX_DELAY_S = 3600.0
HTTP_TIMEOUT_S = 30.0
HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
# loop 的终止判据：轮数预算。默认值与 `loop.until` 的 config 默认保持一致，
# 上限防住"模板作者把 max_rounds 写成极大值，把一张图钉死在一个节点上"。
LOOP_DEFAULT_MAX_ROUNDS = 3
LOOP_MAX_ROUNDS_CAP = 50


def timer_seconds(config: dict) -> float:
    """定时节点的等待秒数：``until`` 优先于 ``delay_s``，负数按 0 处理。"""
    from datetime import UTC, datetime

    from app.engine.runners import NodeFailureError

    raw_until = str(config.get("until") or "").strip()
    if raw_until:
        try:
            target = datetime.fromisoformat(raw_until)
        except ValueError as exc:
            raise NodeFailureError(f"定时节点的 until 不是合法 ISO 时间：{raw_until}", fatal=True) from exc
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        seconds = (target - datetime.now(UTC)).total_seconds()
    else:
        try:
            seconds = float(config.get("delay_s", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise NodeFailureError("定时节点的 delay_s 必须是数字", fatal=True) from exc
    return max(0.0, seconds)


async def _timer(ctx, legacy, summary, key) -> dict:
    """定时等待：到点继续，不判定成败（与角色层 ``timer_wait`` 同一语义）。"""
    import asyncio

    requested = timer_seconds(dict(getattr(ctx, "config", None) or {}))
    waited = min(requested, TIMER_MAX_DELAY_S)
    if waited > 0:
        await asyncio.sleep(waited)
    return {
        "summary": f"已等待 {waited:.0f}s" + ("（被上限截断）" if requested > waited else ""),
        "requested_s": requested,
        "waited_s": waited,
        "capped": requested > waited,
    }


async def _send_http(method: str, url: str, *, headers: dict, timeout_s: float,
                     json_body: object = None, text_body: str | None = None) -> tuple[int, str]:
    """单次 HTTP 往返；单独成函数方便测试替换，不在实现里直接摸 httpx。"""
    import httpx

    kwargs: dict = {}
    if json_body is not None:
        kwargs["json"] = json_body
    if text_body is not None:
        kwargs["content"] = text_body
    async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True) as client:
        response = await client.request(method, url, headers=headers, **kwargs)
    return response.status_code, response.text


def _render_body_template(ctx, template: str) -> str:
    """把 ``{{ input }}`` 换成当前阶段的上游产物正文；没有产物就替换成空串。"""
    placeholder = "{{ input }}"
    if placeholder not in template:
        return template
    from app.engine.runners import DEFAULT_INPUTS, _input_artifacts

    kinds = DEFAULT_INPUTS.get(str(getattr(ctx, "phase", "") or ""), [])
    body = "\n\n".join(text for _kind, text in _input_artifacts(ctx.run_id, kinds))
    return template.replace(placeholder, body)


async def _http(ctx, legacy, summary, key) -> dict:
    """HTTP / webhook：发起一次请求，非 2xx/3xx 视为可重试失败。"""
    from app.engine.runners import NodeFailureError

    config = dict(getattr(ctx, "config", None) or {})
    url = str(config.get("url") or "").strip()
    method = str(config.get("method") or "GET").strip().upper()
    if not url:
        raise NodeFailureError(f"节点类型 {key} 缺少 config.url", fatal=True)
    if method not in HTTP_METHODS:
        raise NodeFailureError(
            f"不支持的 HTTP 方法：{method}（可选：{', '.join(sorted(HTTP_METHODS))}）",
            fatal=True,
        )
    headers = config.get("headers") or {}
    if not isinstance(headers, dict):
        raise NodeFailureError("HTTP 节点的 config.headers 必须是对象", fatal=True)
    try:
        timeout_s = float(config.get("timeout_s", HTTP_TIMEOUT_S) or HTTP_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout_s = HTTP_TIMEOUT_S

    json_body = None
    text_body = None
    body_template = config.get("body_template")
    if body_template:
        text_body = _render_body_template(ctx, str(body_template))
    elif config.get("body") is not None:
        body = config["body"]
        if isinstance(body, (dict, list)):
            json_body = body
        else:
            text_body = str(body)

    try:
        status, response_text = await _send_http(
            method, url, headers=headers, timeout_s=timeout_s,
            json_body=json_body, text_body=text_body,
        )
    except Exception as exc:  # 网络错误统一转成可重试失败，保留原因
        raise NodeFailureError(f"HTTP 请求失败：{method} {url} - {exc}") from exc

    if not 200 <= status < 400:
        raise NodeFailureError(f"HTTP 请求失败：{method} {url} 返回 {status}")
    return {
        "summary": f"HTTP {method} {url} -> {status}",
        "ok": True,
        "status": status,
        "body": response_text[:4000],
    }


async def _subflow(ctx, legacy, summary, key) -> dict:
    """子流程：校验目标工作流定义存在并记录交接参数，展开交给编排器。

    与角色层 ``subflow`` 处理器口径一致：本节点只负责"目标可达 + 参数已带上"，
    不在这里递归驱动另一张图；模板缺失或不可读属于配置错误，直接 fatal。
    """
    from app.engine.runners import NodeFailureError
    from app.engine.templates import WORKFLOW_FILES, workflow_definition

    config = dict(getattr(ctx, "config", None) or {})
    template_key = str(config.get("template_key") or "").strip()
    if not template_key:
        raise NodeFailureError("子流程节点缺少 config.template_key", fatal=True)
    try:
        definition = workflow_definition(template_key)
    except (ValueError, FileNotFoundError) as exc:
        available = "、".join(sorted(WORKFLOW_FILES))
        raise NodeFailureError(
            f"子流程模板不可用：{template_key}（内置可选：{available}）", fatal=True
        ) from exc

    raw_inputs = config.get("pass_inputs")
    pass_inputs = dict(raw_inputs) if isinstance(raw_inputs, dict) else {}
    node_count = len(definition.get("nodes") or [])
    return {
        "summary": f"子流程 {template_key} 交接就绪（{node_count} 个节点）",
        "template_key": template_key,
        "pass_inputs": pass_inputs,
        "node_count": node_count,
        "handoff": True,
    }


def loop_budget(ctx) -> int:
    """循环节点的轮数预算：配置缺失或非法回落到默认值，越界截到上限。"""
    raw = (getattr(ctx, "config", None) or {}).get("max_rounds", LOOP_DEFAULT_MAX_ROUNDS)
    try:
        rounds = int(raw)
    except (TypeError, ValueError):
        rounds = LOOP_DEFAULT_MAX_ROUNDS
    return max(1, min(rounds, LOOP_MAX_ROUNDS_CAP))


async def _loop(ctx, legacy, summary, key) -> dict:
    """循环原语：只回答"这一轮之后还跑不跑"，不自己执行内部子图。

    终止判据是轮数：同一节点每被调度一次就多一条 attempt（``attempt_no`` 从 1 递增），
    超过预算即触达上限、产出 ``exhausted=true``；子图由编排器沿回边重跑。
    ``condition`` 表达式与 ``condition`` 原语同阶段，本层暂不求值。
    """
    budget = loop_budget(ctx)
    rounds = max(1, int(getattr(ctx, "attempt_no", 1) or 1))
    exhausted = rounds > budget
    text = (
        f"循环触达上限（{budget} 轮），走 exhausted"
        if exhausted
        else f"循环第 {rounds}/{budget} 轮，走 done"
    )
    return {"summary": text, "rounds": rounds, "max_rounds": budget, "exhausted": exhausted}
