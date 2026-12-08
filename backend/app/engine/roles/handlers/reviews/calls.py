"""评审模型调用与失败收口。"""

from __future__ import annotations

from typing import Any

from app.engine.roles.spec import RoleContext, RoleError

from .issue_normalize import (
    _issues_from,
    _node_copy,
    _text,
)


async def _call_review(
    rc: RoleContext, *, focus: str = "", **overrides: Any
) -> tuple[dict | None, list[dict], str]:
    """调一次既有评审回路，返回（原始结论, 问题清单, 错误文本）。

    错误不在这里转 RoleResult：各角色的失败语义不同（critic 是 block，junior 是 fail），
    交给调用方决定怎么记账。只吞 ``NodeFailureError``——预算超限、取消之类的控制流异常
    必须继续往上抛，否则编排器会以为节点正常结束。
    """
    from app.engine import runners as runners_mod  # 延迟导入：handlers 与 runners 互不拖累导入期

    config = dict(rc.config)
    if focus:
        config["review_focus"] = focus
    config.update({key: value for key, value in overrides.items() if value is not None})
    node = _node_copy(rc, config, focus)
    try:
        data = await runners_mod._run_review(node)
    except runners_mod.NodeFailureError as exc:
        return None, [], _text(exc, 500)
    except RoleError as exc:  # 角色/挂载层面的错误同样记成"这次评审没跑成"
        return None, [], _text(exc, 500)
    issues = _issues_from(data, rc)
    return data, issues, ""
