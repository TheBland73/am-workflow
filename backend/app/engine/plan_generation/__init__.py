"""PM 任务分解生成：模型只产出候选任务，校验与编排交给 planner（ORCH-01）。"""

from __future__ import annotations

import json  # noqa: F401 - 拆分前模块命名空间的一部分，保留为包属性
import logging
import re  # noqa: F401 - 拆分前模块命名空间的一部分，保留为包属性
import sys
import types
from dataclasses import dataclass, field  # noqa: F401 - 拆分前模块命名空间的一部分

from app.db.base import session_scope
from app.db.models import Plan, PlanSnapshot, PlanTask, PlanTaskVersion
from app.engine import task_versions
from app.engine.plan_bus import plan_bus
from app.engine.plan_compile import compile_plan
from app.engine.planner import (  # noqa: F401 - task_bounds 仅重导出
    extract_sections,
    normalize_node_key,
    task_bounds,
    validate_plan,
)
from app.models.pool import pool
from app.models.types import GenParams, Message, ProviderError  # noqa: F401 - GenParams/Message 仅重导出

from . import chunking, errors, json_parse, llm_calls, prompts, tasks  # noqa: F401
from .chunking import (  # noqa: F401
    _chunk_prompt,
    _count_line,
    _design_brief,
    _design_chunks,
    _feed_char_limit,
    _hard_split,
    _merge_batches,
    _section_spans,
)
from .errors import _Aborted, _fail  # noqa: F401
from .json_parse import _balanced_objects, _extract_json, _has_tasks, _salvage_tasks  # noqa: F401
from .llm_calls import (  # noqa: F401
    _CallResult,
    _LENGTH_STOPS,
    _attempt_plan,
    _budget_hint,
    _complete_text,
    _continuation_messages,
    _diag,
    _estimate_input_tokens,
    _explain_empty,
    _generate_text,
    _is_length_stop,
    _output_budgets,
    _pick_richer,
    _plan_alive,
    _stream_call,
)
from .prompts import (  # noqa: F401
    CONTINUE_PROMPT,
    MAX_TASKS_PER_BATCH,
    REPAIR_PROMPT,
    SYSTEM_MIN_PER_BATCH,
    SYSTEM_PROMPT,
    TASKS_PER_SECTION_BATCH,
    _CHARS_PER_TOKEN,
    _CONTINUATION_INPUT,
    _CONTINUATION_ROUNDS,
    _GENEROUS_OUTPUT_TOKENS,
    _INPUT_CONTEXT_RATIO,
    _INPUT_TOKEN_ESTIMATE,
    _MAX_FEED_CHARS,
    _MIN_FEED_CHARS,
    _MIN_OUTPUT_TOKENS,
)
from .tasks import _generate_tasks, _meta, _truncated_warning  # noqa: F401

log = logging.getLogger("am-workflow.plan")


async def generate_plan(plan_id: str) -> None:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None or plan.status != "generating":
            return
        design_text = plan.design_text or ""
        product = plan.product_name or "未命名产品"

    model = pool.pick_role_model("pm") or pool.pick_role_model("task_breaker")
    if model is None:
        await _fail(plan_id, "没有可用模型：请先在供应商与模型中配置并启用一个模型。")
        return
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            return
        plan.model_id = model.id
    adapter = pool.adapter_for(model)
    text = ""
    try:
        data, warnings, raw_parts = await _generate_tasks(
            plan_id, adapter, model, product, design_text
        )
        text = "\n\n".join(part for part in raw_parts if part)[:200000]
    except _Aborted:
        log.info("plan %s 已不是 generating，放弃本次生成", plan_id)
        return
    except ProviderError as exc:
        await _fail(plan_id, f"PM 调用失败：{exc}", raw_text=text,
                    meta=_meta(model, getattr(exc, "result", None)))
        return
    except Exception as exc:
        await _fail(plan_id, str(exc), raw_text=text,
                    meta=_meta(model, getattr(exc, "result", None)))
        return

    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None or plan.status != "generating":
            return
        plan.raw_output = text[:200000]
        plan.sections_json = extract_sections(design_text)
        result = validate_plan(data.get("tasks") or [], design_text)
        result["warnings"] = list(result.get("warnings") or []) + warnings
        # 用校验后的任务覆盖计划任务（无效也保留，便于人工修正）
        s.query(PlanTask).filter(PlanTask.plan_id == plan_id).delete()
        s.query(PlanTaskVersion).filter(PlanTaskVersion.plan_id == plan_id).delete()
        snapshot = result.get("snapshot")
        tasks = result.get("tasks") or []
        created: list[PlanTask] = []
        for index, task in enumerate(tasks):
            row = PlanTask(
                plan_id=plan_id,
                task_uid=task.get("task_uid") or f"T{index + 1}",
                title=task.get("title") or "",
                description=task.get("description") or "",
                deps_json=task.get("deps") or [],
                design_section=task.get("design_section"),
                acceptance_json=task.get("acceptance") or [],
                role_key=task.get("role_key") or "dev",
                node_key=normalize_node_key(
                    task.get("node_key"), task.get("role_key") or "dev"
                ),
                effort=task.get("effort") or "M",
                priority=task.get("priority") or "P1",
                order_index=index,
            )
            s.add(row)
            created.append(row)
        # 生成出来的任务以 v1 起档，之后人工编辑会逐版累积
        s.flush()
        for row in created:
            task_versions.record(s, row, created_by="generate", note="计划生成")
        last = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .first()
        )
        version = (last.version + 1) if last else 1
        if snapshot:
            s.query(PlanSnapshot).filter(
                PlanSnapshot.plan_id == plan_id, PlanSnapshot.is_valid.is_(True)
            ).update({PlanSnapshot.is_valid: False})
            s.add(
                PlanSnapshot(
                    plan_id=plan_id, version=version, tasks_json=tasks,
                    dag_json=snapshot["dag"], waves_json=snapshot["waves"],
                    critical_path_json=snapshot["critical_path"],
                    metrics_json=snapshot["metrics"],
                    coverage_json=snapshot.get("coverage") or {},
                    validation_json={
                        "ok": True,
                        "errors": [],
                        "warnings": result.get("warnings") or [],
                    },
                    is_valid=True,
                )
            )
            plan.status = "valid"
            plan.error = None
        else:
            s.add(
                PlanSnapshot(
                    plan_id=plan_id, version=version, tasks_json=tasks,
                    dag_json={}, waves_json={}, critical_path_json=[], metrics_json={},
                    coverage_json={},
                    validation_json={"ok": False, "errors": result["errors"], "warnings": []},
                    is_valid=False,
                )
            )
            plan.status = "invalid"
            plan.error = result["errors"][0]["message"] if result["errors"] else "校验未通过"
        payload = {
            "plan_id": plan_id,
            "status": plan.status,
            "version": version,
            "metrics": snapshot["metrics"] if snapshot else {},
            "errors": result["errors"],
        }
    # 任务与快照已落库：顺手把节点图编译出来，画布一打开就是并行的
    _compile_graph(plan_id)
    await plan_bus.publish(plan_id, "plan_generated", payload)


def _compile_graph(plan_id: str) -> None:
    """生成成功后的图编译，best-effort：编译失败不能影响计划本身可用。"""
    try:
        with session_scope() as session:
            plan = session.get(Plan, plan_id)
            if plan is None:
                return
            compile_plan(session, plan, force=False, layout=True)
    except Exception as exc:  # noqa: BLE001 - 图只是增强，失败只记日志
        log.warning("plan graph compile failed for %s: %s", plan_id, exc)


__all__ = ["generate_plan", "SYSTEM_PROMPT", "ProviderError"]


_SUBMODULES = (prompts, errors, json_parse, chunking, llm_calls, tasks)


class _PlanGenerationPackage(types.ModuleType):
    """拆分兼容层：让打在包属性上的 monkeypatch 继续对子模块生效。

    拆分前所有函数共用一个模块命名空间，`monkeypatch.setattr(P, "_plan_alive", ...)`
    这类补丁对所有函数可见。拆分后函数在各自子模块的 globals 里查名，补丁只会落在包上；
    这里在赋属性时把同名绑定同步进定义了它的子模块，保持拆分前的可见性。
    """

    def __setattr__(self, name: str, value: object) -> None:
        super().__setattr__(name, value)
        for module in _SUBMODULES:
            if name in module.__dict__:
                module.__dict__[name] = value


sys.modules[__name__].__class__ = _PlanGenerationPackage
