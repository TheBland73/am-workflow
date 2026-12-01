"""子流程调用。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult


async def subflow_handler(rc: RoleContext) -> RoleResult:
    """子图入口：只做交接描述与可达性校验，真正展开由外部编排工具负责。

    校验一项：给了 ``entry_node`` 就必须在本 run 里真实存在（否则交接出去也跑不起来）。
    """
    name = str(rc.cfg("subflow") or "").strip()
    if not name:
        return RoleResult(
            verdict="fail",
            summary="缺少 subflow 配置",
            blocking=1,
            details={"hint": "配置 subflow（子图名或 key）"},
        )

    raw_inputs = rc.cfg("inputs")
    inputs = dict(raw_inputs) if isinstance(raw_inputs, dict) else {}
    entry = str(rc.cfg("entry_node") or "").strip()
    entry_exists: bool | None = None

    if entry:
        row = support.node_by_key(rc.run_id, entry)
        entry_exists = row is not None
        if not entry_exists:
            return RoleResult(
                verdict="fail",
                summary=f"子流程入口节点 {entry} 不在本 run 中",
                blocking=1,
                evidences={"subflow": name, "inputs": inputs, "entry_node": entry,
                            "entry_exists": False},
                details={"subflow": name, "inputs": inputs, "entry_node": entry},
            )

    evidences = {
        "subflow": name,
        "inputs": inputs,
        "entry_node": entry or None,
        "entry_exists": entry_exists,
    }
    details: dict[str, Any] = {
        "subflow": name,
        "inputs": inputs,
        "entry_node": entry or None,
        "handoff": {
            "subflow": name,
            "inputs": inputs,
            "entry_node": entry or None,
            "expanded_by": "外部编排工具",
        },
    }
    return RoleResult(
        verdict="pass",
        summary=f"子流程 {name} 交接就绪" + (f"，入口 {entry}" if entry else "（未指定入口节点）"),
        route=entry or None,
        evidences=evidences,
        metrics={"inputs": float(len(inputs))},
        details=details,
    )
