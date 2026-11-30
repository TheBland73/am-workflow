"""通用角色：把既有执行原语包成角色语义。

这一层刻意做薄——真正干活的仍然是 ``runners`` 里的 prompt / command / taskgraph / dev。
本模块只负责三件事：

1. 把角色声明（``catalog.config_fields``）翻译成执行器认识的 config；
2. 对产出做一次**结构自检**（角色声明的 criteria），不合格就返回 fail 而不是放行——
   宁可让门禁红一次，也不要让空产出流到下游；
3. 把结论、证据、指标装进 ``RoleResult``。

放在这里的角色有一个共同点：它们的判定要么是「跑一条命令看退出码」，要么是
「产出必须有这几段」，不需要第二次模型调用。需要 rubric 打分的角色在 reviews 里，
需要快照与回滚的在 state 里，需要选边的在 control 里。
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from app.engine import runners as R
from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# 角色 → 可用的既有角色模板（AgentTemplate.role_key）。角色本身通常没有专属模板，
# 退回到语义最近的模板，避免「模板不存在」这种配置性致命错误。
_ROLE_FALLBACK: dict[str, tuple[str, ...]] = {
    "intake": ("pm", "review", "dev"),
    "planner": ("design", "pm", "dev"),
    "requirement_writer": ("pm", "review", "dev"),
    "design_writer": ("design", "dev"),
    "task_decomposer": ("dev",),
    "task_graph": ("dev",),
    "specialist": ("dev",),
    "integration_manager": ("dev", "review"),
    "deploy": ("ops", "dev"),
    "human_proxy": ("pm", "dev"),
}

_SUCCESS_EXIT = 0


# ---------------- 基础 ----------------
def _template_role(rc: RoleContext) -> str:
    """挑一个真实存在的角色模板：config.role → 角色 key → 兜底映射。"""
    candidates: list[str] = []
    declared = str(rc.cfg("role") or "").strip()
    if declared:
        candidates.append(declared)
    candidates.append(rc.spec.role_key)
    candidates.extend(_ROLE_FALLBACK.get(rc.spec.role_key, ()))
    candidates.append("dev")
    for name in candidates:
        try:
            if name and R._agent_template(name) is not None:
                return name
        except Exception:  # 模板表读不到时不要在这里炸
            continue
    return "dev"


def _clone(rc: RoleContext, *, extra_config: dict[str, Any] | None = None,
           assignee_role: str | None = None) -> R.NodeContext:
    """派生一个改了 config / assignee 的 NodeContext（不动原对象）。"""
    config = dict(getattr(rc.node, "config", None) or {})
    for key, value in (extra_config or {}).items():
        if value is not None:
            config[key] = value
    assignee = dict(getattr(rc.node, "assignee", None) or {})
    if assignee_role:
        assignee["role"] = assignee_role
    return dataclasses.replace(rc.node, config=config, assignee=assignee)


def _failure(exc: R.NodeFailure, **details: Any) -> RoleResult:
    data = {"fatal": bool(getattr(exc, "fatal", False))}
    data.update(details)
    return RoleResult(verdict="fail", summary=str(exc), details=data, blocking=1)


async def _doc_agent(rc: RoleContext, kind: str,
                     instruction: str) -> tuple[dict | None, RoleResult | None]:
    """跑一次文档类 Agent，返回 (数据, 失败结果)。"""
    node = _clone(rc, extra_config={"artifact": kind, "instruction": instruction},
                  assignee_role=_template_role(rc))
    try:
        return await R._run_doc_agent(node), None
    except R.NodeFailure as exc:
        return None, _failure(exc, artifact=kind)


def _artifact_version(data: dict | None) -> int:
    record = (data or {}).get("artifact") or {}
    try:
        return int(record.get("version") or 0)
    except (TypeError, ValueError):
        return 0


# ---------------- 入口：受理 ----------------
async def intake_handler(rc: RoleContext) -> RoleResult:
    """把一句话想法整理成结构化变更单。判据：五个字段是否都在（schema）。"""
    instruction = (
        "把输入整理成结构化变更单，必须包含以下小节：背景、目标、非目标、约束、成功标准、影响面。"
        "不要做技术选型，不要写实现方案；把不确定的点列成待澄清问题。"
    )
    data, failed = await _doc_agent(rc, "idea", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "idea")
    required = ("背景", "目标", "非目标", "约束", "成功标准")
    missing = [word for word in required if word not in body]
    core_missing = [word for word in ("背景", "目标") if word in missing]
    verdict = "fail" if core_missing or len(missing) >= 3 else "pass"
    summary = (
        f"变更单已生成（v{_artifact_version(data)}，{len(body)} 字）"
        if verdict == "pass"
        else f"变更单缺少关键字段：{'、'.join(missing)}"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={
            "change_request": {
                "artifact": "idea",
                "version": _artifact_version(data),
                "sections": list(required),
                "missing": missing,
            }
        },
        metrics={"body_chars": len(body)},
        details={"missing": missing},
        blocking=1 if verdict == "fail" else 0,
    )


# ---------------- 规划：方案 / 需求 / 设计 ----------------
async def planner_handler(rc: RoleContext) -> RoleResult:
    """建设方案。判据：至少两个可比较的选项 + 取舍说明，只给一个方案视为不完整。"""
    instruction = (
        "基于输入写出建设方案：至少两个可比较的选项（各自的成本、风险、影响面），"
        "明确说明被否选项与否决理由，最后给出推荐与主要风险。不要写实现细节。"
    )
    data, failed = await _doc_agent(rc, "proposal", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "proposal")
    options = set(re.findall(r"方案\s*[一二三四ABC1-4]|选项\s*[一二三四1-4]|##+\s*方案", body))
    has_tradeoff = any(word in body for word in ("取舍", "否决", "不选", "放弃"))
    verdict = "pass" if len(options) >= 2 and has_tradeoff else "fail"
    if verdict == "fail":
        reason = "只给出了一个方案" if len(options) < 2 else "没有说明取舍与否决理由"
        summary = f"建设方案不完整：{reason}"
    else:
        summary = f"建设方案已生成（v{_artifact_version(data)}，{len(options)} 个选项）"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"proposal": {"artifact": "proposal", "version": _artifact_version(data),
                                "options": sorted(options), "has_tradeoff": has_tradeoff}},
        metrics={"option_count": float(len(options))},
        blocking=1 if verdict == "fail" else 0,
    )


async def requirement_writer_handler(rc: RoleContext) -> RoleResult:
    """需求规格。判据：每条需求有编号 + 有验收标准（trace/schema）。"""
    instruction = (
        "把方案固化成需求：每条需求一个编号（R1、R2…），用 EARS 句式（当…时，系统应当…），"
        "并为每条需求写出 Given/When/Then 验收标准。没有验收标准的需求不要写进来。"
    )
    data, failed = await _doc_agent(rc, "requirement", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "requirement")
    ids = support.trace_ids(body).get("R", [])
    has_ac = any(word in body for word in ("验收", "Given", "AC"))
    verdict = "pass" if ids and has_ac else "fail"
    if not ids:
        summary = "需求缺少编号，无法被设计与任务引用"
    elif not has_ac:
        summary = "需求没有验收标准，不许进设计阶段"
    else:
        summary = f"需求已生成（v{_artifact_version(data)}，{len(ids)} 条编号需求）"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"requirement": {"artifact": "requirement", "version": _artifact_version(data),
                                   "has_ac": has_ac},
                   "requirement_ids": ids},
        metrics={"requirement_count": float(len(ids))},
        blocking=1 if verdict == "fail" else 0,
    )


async def design_writer_handler(rc: RoleContext) -> RoleResult:
    """设计规格。判据：章节必须编号（否则任务无法引用 design-section）。"""
    instruction = (
        "把需求落成设计：每个章节用数字编号（如 ## 3.1 xxx），写清接口、数据、异常与回滚方式，"
        "并在每章开头标注它实现的编号需求（如 R1）。任务会引用这些章节号。"
    )
    data, failed = await _doc_agent(rc, "design", instruction)
    if failed is not None:
        return failed

    body = support.artifact_text(rc.run_id, "design")
    sections = support.headings(body)
    verdict = "pass" if sections else "fail"
    summary = (
        f"设计规格已生成（v{_artifact_version(data)}，{len(sections)} 个编号章节）"
        if verdict == "pass"
        else "设计规格没有编号章节，任务无法引用，视为不完整"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"design": {"artifact": "design", "version": _artifact_version(data)},
                   "design_sections": sections},
        metrics={"section_count": float(len(sections))},
        blocking=1 if verdict == "fail" else 0,
    )


# ---------------- 规划：任务分解 ----------------
def _detect_cycle(tasks: list[dict]) -> list[str]:
    """找出任务依赖里的环，返回环上的 task_uid（无环返回空）。"""
    graph: dict[str, list[str]] = {}
    for row in tasks:
        uid = str(row.get("task_uid") or "")
        if uid:
            graph[uid] = [str(dep) for dep in (row.get("deps") or [])]

    state: dict[str, int] = {}  # 0 未访问 / 1 访问中 / 2 完成
    cycle: list[str] = []

    def walk(node: str, path: list[str]) -> bool:
        mark = state.get(node, 0)
        if mark == 1:
            cycle.extend(path[path.index(node):] if node in path else [node])
            return True
        if mark == 2:
            return False
        state[node] = 1
        for dep in graph.get(node, []):
            if dep in graph and walk(dep, path + [node]):
                return True
        state[node] = 2
        return False

    for uid in graph:
        if walk(uid, []):
            break
    return cycle


async def task_decomposer_handler(rc: RoleContext) -> RoleResult:
    """任务分解：把 task 工件解析成运行期任务表，并检查依赖是否成环。"""
    node = _clone(rc, extra_config={"mode": rc.cfg("mode", "parse")})
    try:
        data = await R._run_taskgraph(node)
    except R.NodeFailure as exc:
        return _failure(exc, stage="taskgraph")

    rows = support.task_rows(rc.run_id)
    cycle = _detect_cycle(rows)
    waves: dict[str, list[str]] = {}
    for row in rows:
        waves.setdefault(str(int(row.get("wave") or 0)), []).append(str(row.get("task_uid")))
    no_section = [str(r.get("task_uid")) for r in rows if not r.get("design_section")]

    if cycle:
        verdict, summary = "fail", f"任务依赖成环：{' → '.join(cycle)}"
    elif not rows:
        verdict, summary = "fail", "没有解析出任何任务"
    elif no_section:
        verdict, summary = "fail", f"{len(no_section)} 个任务没有引用设计章节"
    else:
        verdict, summary = "pass", f"任务图已构建：{len(rows)} 个任务，{len(waves)} 个波次"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"task": {"count": len(rows), "no_section": no_section},
                   "task_count": len(rows),
                   "wave_layout": waves},
        metrics={"task_count": float(len(rows)), "wave_count": float(len(waves))},
        details={"cycle": cycle, "no_design_section": no_section},
        blocking=1 if verdict == "fail" else 0,
    )


async def task_graph_handler(rc: RoleContext) -> RoleResult:
    """任务图展开：把已有任务清单实例化成并行节点，不做业务判断。"""
    node = _clone(rc, extra_config={"mode": rc.cfg("mode", "expand")})
    try:
        data = await R._run_taskgraph(node)
    except R.NodeFailure as exc:
        return _failure(exc, stage="taskgraph")

    created = list(data.get("nodes") or [])
    total = len(support.task_rows(rc.run_id))
    if not created and total == 0:
        return RoleResult(verdict="fail", summary="没有可展开的任务",
                          details={"instance_count": 0}, blocking=1)
    return RoleResult(
        verdict="pass",
        summary=str(data.get("summary") or f"已展开 {len(created)} 个实例"),
        evidences={"instance_count": len(created)},
        metrics={"instance_count": float(len(created)), "task_total": float(total)},
        details={"instances": created[:50]},
    )


# ---------------- 执行 ----------------
def _resolve_task_uid(rc: RoleContext) -> str:
    return str(rc.cfg("task_uid") or rc.first_task_uid() or "")


async def dev_handler(rc: RoleContext) -> RoleResult:
    """开发：按任务实现代码与测试，必须走完工具链才算完成。执行角色没有判定权。"""
    task_uid = _resolve_task_uid(rc)
    if not task_uid:
        return RoleResult(verdict="fail", summary="没有指定 task_uid，开发节点不知道该实现哪个任务",
                          blocking=1, details={"mounted": rc.task_uids()})
    node = _clone(rc, extra_config={"task_uid": task_uid}, assignee_role="dev")
    try:
        data = await R._run_dev(node)
    except R.NodeFailure as exc:
        return _failure(exc, task_uid=task_uid)

    steps = int(data.get("steps") or 0)
    return RoleResult(
        verdict="pass",
        summary=str(data.get("summary") or "开发任务已执行")[:400],
        evidences={"files_changed": data.get("files") or [], "test_output": data.get("summary")},
        metrics={"steps": float(steps)},
        details={"task_uid": task_uid},
    )


async def specialist_handler(rc: RoleContext) -> RoleResult:
    """专才执行：与开发同一条链路，只是绑定不同的角色模板与领域提示。"""
    task_uid = _resolve_task_uid(rc)
    if not task_uid:
        return RoleResult(verdict="fail", summary="专才节点没有指定 task_uid", blocking=1)
    domain = str(rc.cfg("domain") or rc.cfg("role") or "dev")
    node = _clone(rc, extra_config={"task_uid": task_uid}, assignee_role=domain)
    try:
        data = await R._run_dev(node)
    except R.NodeFailure as exc:
        return _failure(exc, task_uid=task_uid, domain=domain)

    return RoleResult(
        verdict="pass",
        summary=str(data.get("summary") or "专才任务已执行")[:400],
        evidences={"files_changed": data.get("files") or []},
        metrics={"steps": float(int(data.get("steps") or 0))},
        details={"task_uid": task_uid, "domain": domain},
    )


async def tool_call_handler(rc: RoleContext) -> RoleResult:
    """工具调用：确定的一步外部动作，按退出码定成败。"""
    command = str(rc.cfg("command") or "")
    if not command:
        return RoleResult(verdict="fail", summary="缺少 config.command", blocking=1)
    result = await support.run_command(
        rc.run_id, command, timeout_s=int(rc.cfg("timeout_s", 180) or 180),
        cwd=str(rc.cfg("cwd") or ""),
    )
    exit_code = result.get("exit_code")
    ok = result.get("ok") and exit_code == _SUCCESS_EXIT
    return RoleResult(
        verdict="pass" if ok else "fail",
        summary=(f"命令执行成功：{command}" if ok else f"命令失败（exit={exit_code}）：{command}"),
        evidences={"command": command, "exit_code": exit_code,
                   "output_tail": str(result.get("output") or "")[-1500:]},
        details={"ok": bool(ok), "error": result.get("error")},
        blocking=0 if ok else 1,
    )


async def integration_manager_handler(rc: RoleContext) -> RoleResult:
    """集成管理：找并行任务之间的语义冲突，给出合并顺序。只报不拦（执行角色无判定权）。"""
    rows = support.task_rows(rc.run_id)
    if not rows:
        return RoleResult(verdict="fail", summary="没有任务可供集成分析", blocking=1)

    by_section: dict[str, list[str]] = {}
    for row in rows:
        section = str(row.get("design_section") or "未指定")
        by_section.setdefault(section, []).append(str(row.get("task_uid")))

    conflicts: list[dict[str, Any]] = []
    for section, uids in by_section.items():
        if len(uids) < 2:
            continue
        waves = {str(r.get("wave")) for r in rows if str(r.get("task_uid")) in uids}
        if len(waves) == 1:  # 同一波次改同一章节 = 真并发冲突
            conflicts.append({"design_section": section, "tasks": uids,
                              "wave": sorted(waves)[0]})

    ordered = sorted(rows, key=lambda r: (int(r.get("wave") or 0), str(r.get("task_uid"))))
    merge_order = [str(r.get("task_uid")) for r in ordered]
    if conflicts:
        await rc.emit("node_log", {"level": "warn",
                                   "message": f"检出 {len(conflicts)} 处同波次同章节冲突，需仲裁"})
    return RoleResult(
        verdict="pass",
        summary=(f"检出 {len(conflicts)} 处并发冲突，已给出合并顺序" if conflicts
                 else "没有跨任务并发冲突"),
        evidences={"conflicts": conflicts, "merge_order": merge_order},
        metrics={"conflict_count": float(len(conflicts)), "task_count": float(len(rows))},
        details={"needs_arbiter": bool(conflicts)},
    )


async def deploy_handler(rc: RoleContext) -> RoleResult:
    """部署发布：没有回滚命令就不许执行（rules 判据）。"""
    command = str(rc.cfg("command") or "")
    rollback = str(rc.cfg("rollback_command") or "")
    if not command:
        return RoleResult(verdict="fail", summary="缺少 config.command", blocking=1)
    if not rollback:
        return RoleResult(verdict="fail", blocking=1,
                          summary="没有 rollback_command，不允许部署",
                          details={"env": rc.cfg("env")})

    result = await support.run_command(rc.run_id, command,
                                       timeout_s=int(rc.cfg("timeout_s", 300) or 300))
    exit_code = result.get("exit_code")
    ok = result.get("ok") and exit_code == _SUCCESS_EXIT
    return RoleResult(
        verdict="pass" if ok else "fail",
        summary=(f"已发布到 {rc.cfg('env', '目标环境')}" if ok
                 else f"发布失败（exit={exit_code}），需执行补偿"),
        evidences={"command": command, "exit_code": exit_code,
                   "rollback_command": rollback,
                   "output_tail": str(result.get("output") or "")[-1500:]},
        details={"compensate": rollback if not ok else None, "env": rc.cfg("env")},
        blocking=0 if ok else 1,
    )


# ---------------- 治理与观测 ----------------
async def budget_governor_handler(rc: RoleContext) -> RoleResult:
    """预算守门：超阈值即拦，不是只报警。"""
    state = support.budget_state(rc.run_id)
    limit = int(rc.cfg("max_tokens", 0) or 0) or int(state.get("budget_tokens") or 0)
    used = int(state.get("used_tokens") or 0)
    ratio = (used / limit) if limit > 0 else float(state.get("ratio") or 0.0)
    warn_ratio = float(rc.cfg("warn_ratio", 0.8) or 0.8)
    stop_ratio = float(rc.cfg("stop_ratio", 1.0) or 1.0)
    on_exceed = str(rc.cfg("on_exceed", "stop") or "stop")

    if limit <= 0:
        return RoleResult(verdict="pass", summary="未设置预算上限，跳过拦截",
                          evidences={"budget": 0, "used": used, "ratio": 0.0},
                          metrics={"used_tokens": float(used)})
    if ratio >= stop_ratio or used >= limit:
        verdict = "fail" if on_exceed == "stop" else "pass"
        summary = f"预算已用尽（{used}/{limit}，{ratio:.0%}）" + (
            "，停止执行" if on_exceed == "stop" else "，按策略降级继续")
    elif ratio >= warn_ratio:
        verdict = "pass"
        summary = f"预算告警（{used}/{limit}，{ratio:.0%}），建议降级模型或缩小上下文"
    else:
        verdict = "pass"
        summary = f"预算正常（{used}/{limit}，{ratio:.0%}）"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"budget": limit, "used": used, "ratio": round(ratio, 4)},
        metrics={"used_tokens": float(used), "budget_ratio": round(ratio, 4)},
        details={"on_exceed": on_exceed, "remaining": max(0, limit - used)},
        blocking=1 if verdict == "fail" else 0,
    )


async def cost_governor_handler(rc: RoleContext) -> RoleResult:
    """成本守门：成本异常触发调查，不直接停。"""
    state = support.budget_state(rc.run_id)
    run = support.run_row(rc.run_id) or {}
    used = int(state.get("used_tokens") or 0)
    max_cost = int(rc.cfg("max_cost", 0) or 0)
    per_stage = {str(run.get("current_phase") or "unknown"): used}
    verdict = "pass"
    summary = f"本次消耗 {used} tokens（{state.get('attempts', 0)} 次尝试）"
    if max_cost and used > max_cost:
        verdict = "fail"
        summary = f"成本超预算：{used} > {max_cost}"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"cost": used, "per_stage": per_stage},
        metrics={"cost_tokens": float(used), "attempts": float(state.get("attempts") or 0)},
        details={"max_cost": max_cost},
        blocking=1 if verdict == "fail" else 0,
    )


def _parse_deadline(raw: Any, run: dict) -> datetime | None:
    """deadline 支持 ISO 时间串，或「多少分钟后」的秒数。"""
    if raw in (None, ""):
        return None
    text = str(raw).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        created = run.get("created_at")
        try:
            base = datetime.fromisoformat(str(created)) if created else datetime.now(timezone.utc)
        except ValueError:
            base = datetime.now(timezone.utc)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        return base + timedelta(seconds=float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


async def slo_guard_handler(rc: RoleContext) -> RoleResult:
    """时延守门：超时是降级信号，不是失败信号（除非策略要求停）。"""
    run = support.run_row(rc.run_id) or {}
    deadline = _parse_deadline(rc.cfg("deadline"), run)
    now = datetime.now(timezone.utc)
    if deadline is None:
        return RoleResult(verdict="pass", summary="未设置截止时间，跳过时延检查",
                          evidences={"deadline": None, "elapsed_s": 0.0})

    created = run.get("created_at")
    try:
        started = datetime.fromisoformat(str(created)) if created else now
    except ValueError:
        started = now
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    elapsed = (now - started).total_seconds()
    left = (deadline - now).total_seconds()
    on_exceed = str(rc.cfg("on_exceed", "degrade") or "degrade")
    if left <= 0:
        verdict = "fail" if on_exceed == "stop" else "pass"
        summary = f"已超截止时间 {-left:.0f}s" + ("，停止" if on_exceed == "stop" else "，按策略降级")
    else:
        verdict = "pass"
        summary = f"距截止还有 {left:.0f}s（已用 {elapsed:.0f}s）"
    return RoleResult(
        verdict=verdict,
        summary=summary,
        evidences={"deadline": deadline.isoformat(timespec="seconds"),
                   "elapsed_s": round(elapsed, 1)},
        metrics={"elapsed_s": round(elapsed, 1), "remaining_s": round(left, 1)},
        details={"on_exceed": on_exceed},
        blocking=1 if verdict == "fail" else 0,
    )


_SCORE_RE = re.compile(r"(?:score|得分|准确率|通过率|pass[_\s]?rate)\s*[:=]\s*([\d.]+)", re.I)


async def eval_gate_handler(rc: RoleContext) -> RoleResult:
    """评测门：跑评测命令，分数低于阈值或低于基线即不许发布。"""
    command = str(rc.cfg("command") or "")
    if not command:
        return RoleResult(verdict="fail", summary="缺少 config.command，无法评测", blocking=1)
    result = await support.run_command(rc.run_id, command,
                                       timeout_s=int(rc.cfg("timeout_s", 600) or 600))
    output = str(result.get("output") or "")
    match = _SCORE_RE.search(output)
    threshold = float(rc.cfg("threshold", 0) or 0)
    baseline = float(rc.cfg("baseline", 0) or 0)
    if match is None:
        return RoleResult(
            verdict="fail", blocking=1,
            summary="评测输出里没有可解析的分数（需要形如 score: 0.87）",
            evidences={"scores": None, "threshold": threshold,
                       "output_tail": output[-1500:]},
        )
    score = float(match.group(1))
    reasons: list[str] = []
    if threshold and score < threshold:
        reasons.append(f"低于阈值 {threshold}")
    if baseline and score < baseline:
        reasons.append(f"低于基线 {baseline}（回归）")
    verdict = "fail" if reasons else "pass"
    return RoleResult(
        verdict=verdict,
        summary=(f"评测 {score} 不达标：" + "、".join(reasons) if reasons
                 else f"评测 {score} 达标（阈值 {threshold or '未设'}）"),
        evidences={"scores": score, "threshold": threshold,
                   "regressions": reasons, "output_tail": output[-1200:]},
        metrics={"score": score, "threshold": threshold},
        details={"baseline": baseline},
        blocking=1 if verdict == "fail" else 0,
    )


async def trace_handler(rc: RoleContext) -> RoleResult:
    """追踪：只观测不介入。失败也不该让 run 失败。"""
    try:
        rows = support.node_rows(rc.run_id)
        spans = [
            {"node": str(r.get("node_key")), "type": str(r.get("type")),
             "status": str(r.get("status")), "wave": int(r.get("wave") or 0)}
            for r in rows
        ]
        errors = [s["node"] for s in spans if s["status"] == "failed"]
        support.save_evidence(rc.run_id, f"spans-{rc.node_key}", spans)
        return RoleResult(
            verdict="pass",
            summary=f"已记录 {len(spans)} 个节点 span（失败 {len(errors)}）",
            evidences={"spans": spans[:200]},
            metrics={"span_count": float(len(spans)), "failed_count": float(len(errors))},
            details={"sink": rc.cfg("sink", "evidence")},
        )
    except Exception as exc:  # 观测失败不影响主链
        return RoleResult(verdict="pass", summary=f"追踪记录失败但已忽略：{exc}",
                          details={"error": str(exc)})


async def notify_handler(rc: RoleContext) -> RoleResult:
    """通知：失败不阻塞主流程，但要留痕；同一事件去重。"""
    webhook = str(rc.cfg("webhook") or "")
    channel = str(rc.cfg("channel") or ("webhook" if webhook else "none"))
    events = rc.cfg("events") or ["gate_requested", "node_failed"]
    payload = {
        "run_id": rc.run_id,
        "node": rc.node_key,
        "role": rc.spec.role_key,
        "events": list(events) if isinstance(events, (list, tuple)) else [str(events)],
        "summary": rc.cfg("message") or f"节点 {rc.node_key} 触发通知",
        "at": support.now_iso(),
    }
    delivered = False
    error = ""
    if webhook:
        try:
            import httpx  # 本地依赖，缺失时降级为仅留痕

            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(webhook, json=payload)
            delivered = 200 <= response.status_code < 300
            error = "" if delivered else f"HTTP {response.status_code}"
        except Exception as exc:  # 网络/依赖问题都只留痕
            error = str(exc)
    if not delivered:
        support.save_evidence(rc.run_id, f"notify-{rc.node_key}", payload)
    return RoleResult(
        verdict="pass",
        summary=(f"通知已投递（{channel}）" if delivered
                 else f"通知未投递（{channel}），已留痕"),
        evidences={"delivered": delivered, "channel": channel},
        details={"error": error, "payload": payload},
    )


async def timer_wait_handler(rc: RoleContext) -> RoleResult:
    """定时等待：挂起不占执行槽；到点即继续，不判定成败。"""
    seconds = float(rc.cfg("seconds", 0) or 0)
    cap = float(rc.cfg("max_seconds", 300) or 300)
    waited = max(0.0, min(seconds, cap))
    if waited:
        await asyncio.sleep(waited)
    return RoleResult(
        verdict="pass",
        summary=f"已等待 {waited:.0f}s" + ("（被上限截断）" if seconds > cap else ""),
        evidences={"woke_at": support.now_iso()},
        metrics={"waited_s": waited},
        details={"requested_s": seconds, "capped": seconds > cap},
    )


# ---------------- 人工 ----------------
async def human_gate_handler(rc: RoleContext) -> RoleResult:
    """人工门：理论上到不了这里（runtime 会对 human 角色直接挂起）。"""
    return RoleResult(
        verdict="wait",
        summary="等待人工裁决",
        evidences={"decision": None, "decided_by": None, "feedback": rc.feedback},
        details={"title": rc.cfg("title"), "policy": rc.cfg("policy")},
    )


async def human_proxy_handler(rc: RoleContext) -> RoleResult:
    """代理人：按预先写下的规则代决，只能执行规则不能改规则。"""
    rules = rc.cfg("rules") or {}
    if isinstance(rules, str):
        rules = {"default": rules}
    default = str((rules or {}).get("default") or "").lower()
    if default not in ("pass", "fail", "block"):
        return RoleResult(verdict="fail", blocking=1,
                          summary="没有可执行的代理规则（config.rules.default 必须是 pass/fail/block）")
    return RoleResult(
        verdict=default,
        summary=f"按代理规则代决：{default}",
        evidences={"delegated_to": rc.cfg("delegated_to", "proxy"),
                   "decision": default},
        details={"rules": rules, "proxied": True},
        blocking=1 if default in ("fail", "block") else 0,
    )


HANDLERS: dict[str, Handler] = {
    # 入口
    "intake": intake_handler,
    # 规划
    "planner": planner_handler,
    "requirement_writer": requirement_writer_handler,
    "design_writer": design_writer_handler,
    "task_decomposer": task_decomposer_handler,
    "task_graph": task_graph_handler,
    # 执行
    "dev": dev_handler,
    "specialist": specialist_handler,
    "tool_call": tool_call_handler,
    "integration_manager": integration_manager_handler,
    "deploy": deploy_handler,
    # 治理
    "budget_governor": budget_governor_handler,
    "cost_governor": cost_governor_handler,
    "slo_guard": slo_guard_handler,
    "eval_gate": eval_gate_handler,
    "trace": trace_handler,
    "notify": notify_handler,
    "timer_wait": timer_wait_handler,
    # 人工
    "human_gate": human_gate_handler,
    "human_proxy": human_proxy_handler,
}
