"""扇出与汇聚。"""

from __future__ import annotations

from typing import Any

from app.engine.roles.spec import RoleContext, RoleResult

from .flows import (
    _render_branch_key,
)
from .values import (
    _as_int,
    _safe_json,
    _truthy,
)


async def fanout_handler(rc: RoleContext) -> RoleResult:
    """按 ``over`` 展开成多路分支：items 列表 / 任务槽 / 固定数量。

    产出 ``details["branches"]`` 与 ``route``（分支 key 列表）；超上限截断并标记
    ``truncated``，绝不静默丢掉一半分支。
    """
    over = str(rc.cfg("over") or "").strip().lower()
    if not over:
        if rc.cfg("items") is not None:
            over = "items"
        elif rc.cfg("tasks_of"):
            over = "tasks_of"
        elif rc.cfg("count") is not None:
            over = "count"
        else:
            over = "items"

    raw_items: list[Any] = []
    if over == "items":
        raw = rc.cfg("items")
        if isinstance(raw, (list, tuple)):
            raw_items = list(raw)
        elif raw is not None:
            raw_items = [raw]
    elif over == "tasks_of":
        slot = str(rc.cfg("tasks_of") or "").strip()
        if not slot:
            return RoleResult(
                verdict="fail",
                summary="并行展开缺少任务槽名（tasks_of）",
                blocking=1,
                details={"over": over},
            )
        raw_items = [dict(row) for row in rc.tasks_of(slot)]
    elif over == "count":
        count = max(0, _as_int(rc.cfg("count"), 0))
        raw_items = [{"index": index} for index in range(count)]
    else:
        return RoleResult(
            verdict="fail",
            summary=f"未知的展开方式 {over}：只支持 items / tasks_of / count",
            blocking=1,
            details={"over": over},
        )

    require_items = _truthy(rc.cfg("require_items", True))
    if not raw_items and require_items:
        return RoleResult(
            verdict="fail",
            summary="并行展开没有可用的分支项（items 为空）",
            blocking=1,
            evidences={"instance_count": 0},
            details={"over": over},
        )

    max_branches = max(1, _as_int(rc.cfg("max_branches"), 32))
    truncated = len(raw_items) > max_branches
    kept = raw_items[:max_branches]

    template = str(rc.cfg("key_template") or "b{index}")
    seen: dict[str, int] = {}
    branches: list[dict[str, Any]] = []
    for index, item in enumerate(kept, start=1):
        payload = dict(item) if isinstance(item, dict) else {"value": item}
        key = _render_branch_key(template, index, payload, seen)
        branches.append(
            {"index": index, "key": key, "payload": _safe_json(payload)}
        )

    keys = [branch["key"] for branch in branches]
    evidences = {
        "instance_count": len(branches),
        "branch_keys": keys,
        "truncated": truncated,
        "over": over,
    }
    details: dict[str, Any] = {
        "branches": branches,
        "over": over,
        "max_branches": max_branches,
        "source_count": len(raw_items),
    }
    if truncated:
        details["truncated"] = True
    if not branches:
        details["empty"] = True

    return RoleResult(
        verdict="pass",
        summary=f"展开 {len(branches)} 路分支" + ("（已截断）" if truncated else ""),
        route=keys,  # type: ignore[arg-type]  # 并行分支允许多目标
        evidences=evidences,
        metrics={"branches": float(len(branches))},
        details=details,
    )

async def join_handler(rc: RoleContext) -> RoleResult:
    """多路进来的栅栏：只判“到齐没有”，完全不改数据。

    与 ``merger`` 的区别：merger 一定产出合并结果；join 满足条件就放行，
    不满足就 ``wait``（让编排器等，而不是报错）。
    """
    branches = rc.cfg("branches")
    if branches is None:
        branches = (rc.extra or {}).get("branches")

    expected_keys: list[str] = []
    expect = 0
    if isinstance(branches, (list, tuple)):
        expected_keys = [str(item) for item in branches]
        expect = len(expected_keys)
    elif branches is not None:
        numeric = _as_int(branches, -1)
        expect = numeric if numeric >= 0 else _as_int(rc.cfg("expect"), 0)
    else:
        expect = _as_int(rc.cfg("expect"), 0)

    raw_done = (rc.extra or {}).get("completed_branches")
    if raw_done is None:
        raw_done = rc.cfg("completed")
    if raw_done is None:
        raw_done = 0

    done_keys: list[str] = []
    if isinstance(raw_done, (list, tuple, set)):
        for item in raw_done:
            if isinstance(item, dict):
                key = item.get("key") or item.get("node_key") or item.get("source")
                if key:
                    done_keys.append(str(key))
            elif item is not None:
                done_keys.append(str(item))
        done_count = len(done_keys)
    else:
        done_count = max(0, _as_int(raw_done, 0))

    if expected_keys:
        if done_keys:
            missing = [key for key in expected_keys if key not in done_keys]
        elif done_count > 0:
            # 只给了完成数量没给 key：按顺序推断前 done_count 路已回，只报真正缺口，
            # 避免 summary 写「已完成 1 / 期望 2」而 missing 却列了两路自相矛盾。
            missing = expected_keys[done_count:]
        else:
            missing = list(expected_keys)
    else:
        missing = [f"branch[{index}]" for index in range(done_count, max(expect, 0))]

    mode = str(rc.cfg("mode") or "all").strip().lower()
    quorum = max(1, _as_int(rc.cfg("quorum"), 1))
    if mode == "all":
        satisfied = done_count >= expect
    elif mode == "any":
        satisfied = done_count >= 1
    elif mode == "quorum":
        satisfied = done_count >= quorum
    else:
        return RoleResult(
            verdict="fail",
            summary=f"未知汇合模式 {mode}：只支持 all / any / quorum",
            blocking=1,
            details={"mode": mode},
        )

    evidences = {
        "expect": expect,
        "completed": done_count,
        "missing": missing,
        "mode": mode,
        "completed_keys": done_keys,
    }
    details: dict[str, Any] = {
        "expect": expect,
        "completed": done_count,
        "missing": missing,
        "mode": mode,
        "quorum": quorum if mode == "quorum" else None,
    }

    if not satisfied:
        threshold = expect if mode == "all" else (1 if mode == "any" else quorum)
        return RoleResult(
            verdict="wait",
            summary=f"已完成 {done_count} / 期望 {expect}（{mode}）",
            evidences=evidences,
            details={
                **details,
                "threshold": threshold,
                "needs": f"还缺 {max(0, threshold - done_count)} 路分支",
            },
        )
    return RoleResult(
        verdict="pass",
        summary=f"汇合完成：{done_count} / {expect}（{mode}）",
        evidences=evidences,
        metrics={"completed": float(done_count), "expect": float(expect)},
        details=details,
    )

def _worker_keys(raw: Any) -> list[str]:
    """把 candidates 归一成 key 列表：字符串/逗号串/dict/对象列表都吃。"""
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, dict):
        return [str(key) for key in raw.keys()]
    keys: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                key = (
                    item.get("key")
                    or item.get("node_key")
                    or item.get("role_key")
                    or item.get("name")
                )
            else:
                key = item
            if key:
                keys.append(str(key))
    return keys
