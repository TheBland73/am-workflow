"""交付节点的编排侧：读配置、调 GitHub、把证据交回 changelog。

为什么单独一层：`github_delivery` 只管 git/API，这里管「这次运行该交付到哪、
什么时候算配置齐全、失败怎么变成人能读的节点错误」。
"""

from __future__ import annotations

import os
from typing import Any

from app.artifacts.store import workspace_dir
from app.db.base import session_scope
from app.db.models import Run
from app.engine import github_delivery
from app.engine.events import emit

from .base import NodeContext, NodeFailureError

REPO_ENV = "AM_DELIVERY_REPO"


def delivery_config(ctx: NodeContext) -> dict[str, Any]:
    """节点 config 优先，其次运行级 `config.delivery`，最后环境变量。"""
    node_cfg = dict(ctx.config or {})
    run_cfg: dict[str, Any] = {}
    with session_scope() as s:
        row = s.get(Run, ctx.run_id)
        if row is not None and isinstance(row.config_json, dict):
            run_cfg = dict(row.config_json.get("delivery") or {})
    merged = {**run_cfg, **{k: v for k, v in node_cfg.items() if k.startswith("repo_") or k in {
        "release_tag", "release_assets", "release", "repo_url", "repo_base", "repo_branch"}}}
    if not merged.get("repo_url") and os.environ.get(REPO_ENV):
        merged["repo_url"] = os.environ[REPO_ENV]
    return merged


def _roots(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value.strip():
        return tuple(part.strip() for part in value.split(",") if part.strip())
    if isinstance(value, (list, tuple)):
        return tuple(str(part).strip() for part in value if str(part).strip())
    return ()


async def publish_if_configured(ctx: NodeContext, body: str) -> tuple[str, dict | None]:
    """有 repository 配置就交付，返回（正文, 结果）；没配置就原样返回。

    失败一律转成 `NodeFailureError(fatal=True)`：仓库配错是配置问题，重试不会变好。
    """
    cfg = delivery_config(ctx)
    repo_url = str(cfg.get("repo_url") or "").strip()
    if not repo_url:
        await emit(ctx.run_id, "node_log", ctx.node_id,
                   {"level": "warn", "message": "没配置 delivery.repo_url，跳过 GitHub 交付"})
        return body, None

    workspace = workspace_dir(ctx.run_id)
    if not workspace.exists() or not any(workspace.iterdir()):
        raise NodeFailureError(
            "工作区是空的，没有可交付的代码：这次运行没有真的写代码（检查 dev 节点与模型配置）",
            fatal=True,
        )
    title = (ctx.idea or "交付").strip().splitlines()[0][:80] or "交付"
    try:
        result = github_delivery.publish(
            workspace,
            repo_url=repo_url,
            run_id=ctx.run_id,
            title=title,
            body=body,
            base=str(cfg.get("repo_base") or ""),
            branch=str(cfg.get("repo_branch") or ""),
            release_tag=str(cfg.get("release_tag") or ""),
            asset_roots=_roots(cfg.get("release_assets")),
            make_release=cfg.get("release", True) is not False,
        )
    except github_delivery.DeliveryError as exc:
        raise NodeFailureError(f"交付失败：{exc}", fatal=True) from exc
    await emit(ctx.run_id, "node_log", ctx.node_id,
               {"level": "info",
                "message": f"已推 {result['branch']} → PR #{result['pr']['number']}"
                           + (f"，release {result['release']['tag']}" if result.get("release") else "")})
    evidence = github_delivery.render_evidence(result)
    return body.rstrip() + "\n\n" + evidence, result
