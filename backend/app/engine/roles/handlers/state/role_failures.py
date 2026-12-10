"""状态族共用的常量、通知、失败结果与列表小工具。"""

from __future__ import annotations

from typing import Any

from app.engine.roles.spec import RoleContext, RoleResult

NODE_PATCH_STATUSES: tuple[str, ...] = ("pending", "skipped")

TASK_PATCH_STATUSES: tuple[str, ...] = ("pending", "done", "skipped")

DEFAULT_ARCHIVE_KINDS: tuple[str, ...] = ("requirement", "design", "task", "test")

PRE_RESTORE_PREFIX = "pre-restore-"

COMPENSATE_OUTPUT_LIMIT = 500

MERGE_PREVIEW_LIMIT = 2000

async def _notice(rc: RoleContext, level: str, message: str, **extra: Any) -> None:
    """发一条节点日志。日志发不出去不能改变角色结论，所以要兜住。"""
    try:
        await rc.emit("node_log", {"level": level, "message": message, **extra})
    except Exception:  # 事件层故障不该让"已经有结论的节点"变成失败
        return

def _fail(summary: str, *, blocking: int = 0, details: dict[str, Any] | None = None,
          evidences: dict[str, Any] | None = None,
          metrics: dict[str, float] | None = None) -> RoleResult:
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=dict(evidences or {}),
        metrics=dict(metrics or {}),
        details=dict(details or {}),
        blocking=blocking,
    )

def _dedupe(items: list[str]) -> list[str]:
    """保序去重：内存记忆与返工目标都不希望出现重复项。"""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result

def _as_list(value: Any) -> list[str]:
    """把 cfg 里的"一个值或一串值"统一成字符串列表。"""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value)]
