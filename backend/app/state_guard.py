"""状态契约的运行期强制（P0-3 S3）。

契约分两半：静态那一半在 `app.engine.state_contract`（S4 落地，编译期校验图），
这里只负责运行期——一个节点真的跑完之后，拿它的**结果键**和**真正读到过的产物 kind**
去比对类型声明，越界即报错。

放在 `app/` 根下而不是 `app/engine/`：它是只依赖 `engine.state_keys` 与类型目录的薄层，
而 `backend/app/engine` 的行数是要往下压的（漂移指标），契约实现不该把一个新模块
塞进那个预算里。

开关 `AM_STATE_CONTRACT`：

- `strict`（缺省）：越界直接抛 `state_keys` 里的四个错误之一，节点判失败；
- `warn`：只记一条 warning（同一 `类型+越界 key` 只记一次），节点照常通过——迁移期用；
- `off`：完全不检查（等价于 S2 的行为），回滚开关。

一条边界写在最前面，免得后人把它当漏洞修：**没声明任何字段的类型不受强制**。
72 个内置类型里到 S3 只有 10 个带真语义，其余的空声明表示「还没轮到它」（S5 补齐），
不是「声明了空集合所以什么都不许写」。`reads: []` 与「没有 reads 字段」是两件事：
前者表示「这个类型确实不读产物」（要强制），后者表示「还没声明」（不强制）。
"""

from __future__ import annotations

import logging
import os
from typing import Any

from app.artifacts import store as artifact_store
from app.engine import state_keys

log = logging.getLogger(__name__)

# 读侧钩子接到工件的唯一读口上：无论谁读（runner / 角色 / 会议 / API），都能被记一笔；
# 非执行期窗口是关的，`note_read` 空操作，所以这条钩子对普通请求零影响。
artifact_store.read_hook = state_keys.note_read

MODE_ENV = "AM_STATE_CONTRACT"
MODES = ("strict", "warn", "off")

# 这三个键的取值就是出边条件（`verdict` 直接是条件名；`exhausted` 折成 done/exhausted；
# `route` 是角色层给出的显式路由）。只有它们需要比对 `routes` 声明。
ROUTE_KEYS: tuple[str, ...] = ("verdict", "exhausted", "route")

_warned: set[str] = set()


def mode() -> str:
    """当前开关；非法值按缺省处理（宁可严，不静默放宽）。"""
    raw = str(os.environ.get(MODE_ENV) or "").strip().lower()
    return raw if raw in MODES else "strict"


def _keys(item: dict[str, Any], field: str) -> set[str] | None:
    """取一组声明；字段缺失或为 None 表示「还没声明」，空列表表示「声明为空，什么都不许」。

    这个区分是 S3 的关键：`gate.human` 声明 `reads: []`（它真的不读产物），
    而 `core.pass` 干脆没有 `reads` 键（S5 才补）。前者要强制，后者不能强制。
    """
    raw = item.get(field)
    if raw is None:
        return None
    return {str(key) for key in raw}


def declarations(node_type: str) -> tuple[set[str] | None, set[str] | None, set[str] | None]:
    """取类型的 `reads/writes/routes` 声明；`None` 表示没声明，空集表示声明为空。

    `returns`（读侧, 写侧, 路由侧）都是完整状态 key（`artifact:<kind>` / `result:<key>`）。
    """
    from app.engine.node_types.catalog import BUILTIN_TYPES

    for item in BUILTIN_TYPES:
        if str(item.get("type_key") or "") == node_type:
            return _keys(item, "reads"), _keys(item, "writes"), _keys(item, "routes")
    try:
        from app.engine.node_types import registry

        row = registry.get_type(node_type)
    except Exception:
        log.warning("读不到类型 %s 的声明，跳过状态契约检查", node_type, exc_info=True)
        return None, None, None
    if not row:
        return None, None, None
    return _keys(row, "reads"), _keys(row, "writes"), _keys(row, "routes")


def declarations_map() -> dict[str, dict[str, list[str]]]:
    """整张声明表：内置目录打底、库里改过的覆盖掉同名项（S4 的静态校验用）。

    与 `declarations()` 的区别：这里一次把全部类型取出来给纯函数用，不做单点查询。
    """
    out: dict[str, dict[str, list[str]]] = {}
    from app.engine.node_types.catalog import BUILTIN_TYPES

    for item in BUILTIN_TYPES:
        key = str(item.get("type_key") or "")
        if not key:
            continue
        out[key] = {
            "reads": list(item.get("reads") or []),
            "writes": list(item.get("writes") or []),
            "routes": list(item.get("routes") or []),
        }
    try:
        from app.engine.node_types import registry

        rows = registry.list_types(include_disabled=True)
    except Exception:
        log.warning("声明表读不全，静态校验只用内置目录里的那份", exc_info=True)
        return out
    for row in rows:
        key = str(row.get("type_key") or "")
        if not key:
            continue
        out[key] = {
            "reads": list(row.get("reads") or []),
            "writes": list(row.get("writes") or []),
            "routes": list(row.get("routes") or []),
        }
    return out


def route_value(key: str, value: Any) -> str:
    """把结果里的路由键折成出边条件名。"""
    if key == "exhausted":
        return "exhausted" if value else "done"
    return str(value or "")


def _report(
    problem: str,
    hint: str,
    *,
    tag: str,
    exc_cls: type[state_keys.StateContractError],
) -> None:
    if mode() == "strict":
        raise exc_cls(problem, hint)
    if tag not in _warned:
        _warned.add(tag)
        log.warning("%s —— %s（AM_STATE_CONTRACT=warn，同一处只提示一次）", problem, hint)


def check(
    *,
    node_type: str,
    result: dict[str, Any],
    reads: list[str],
    node_key: str = "",
) -> None:
    """节点跑完后比对声明。`strict` 越界即抛；`warn` 只记一次；`off` 直接返回。"""
    if mode() == "off":
        return

    declared_reads, declared_writes, declared_routes = declarations(node_type)
    if declared_reads is None and declared_writes is None and declared_routes is None:
        tag = f"undeclared::{node_type}"
        if tag not in _warned:
            _warned.add(tag)
            log.info("类型 %s 还没有状态声明，S5 补齐前不强制（节点 %s）", node_type, node_key)
        return

    if declared_writes is not None:
        written = {
            state_keys.result(str(key))
            for key in result
            if str(key) not in state_keys.INTERNAL_RESULT_KEYS
        }
        extra = sorted(written - declared_writes)
        if extra:
            _report(
                f"节点 {node_key or node_type} 写了未声明的状态键：{'、'.join(extra)}",
                f"类型 {node_type} 的 writes 是 {sorted(declared_writes)}；"
                "要写就先把 key 登记到 app/engine/state_keys.py 并补进类型声明。",
                tag=f"writes::{node_type}::{','.join(extra)}",
                exc_cls=state_keys.UndeclaredWrite,
            )

    if declared_reads is not None:
        # 观测到的是 artifact kind（`proposal`），声明写的是状态 key（`artifact:proposal`）；
        # 两种形态都接受，免得调用方为了对齐前缀再拼一遍。
        observed = {
            name if state_keys.is_state_key(name) else state_keys.kind(name) for name in reads
        }
        extra_reads = sorted(observed - declared_reads)
        if extra_reads:
            _report(
                f"节点 {node_key or node_type} 读了未声明的产物：{'、'.join(extra_reads)}",
                f"类型 {node_type} 的 reads 是 {sorted(declared_reads)}；"
                "读之前先把它写进类型声明，否则下游会拿到没在契约里的输入。",
                tag=f"reads::{node_type}::{','.join(extra_reads)}",
                exc_cls=state_keys.UndeclaredRead,
            )

    if declared_routes is not None and "*" not in declared_routes:
        for key in ROUTE_KEYS:
            if key not in result:
                continue
            value = route_value(key, result[key])
            if value and value not in declared_routes:
                _report(
                    f"节点 {node_key or node_type} 的路由值 {value!r} 不在声明里",
                    f"类型 {node_type} 的 routes 是 {sorted(declared_routes)}；"
                    "出边条件必须是声明过的取值，否则图上的分支永远走不到。",
                    tag=f"routes::{node_type}::{value}",
                    exc_cls=state_keys.UnroutedBranch,
                )
