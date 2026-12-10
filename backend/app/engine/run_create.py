"""新建运行的编排：校验 → 建行 → 落盘 → 起跑；中途任何一步失败就把运行标 failed 并清目录。

从 `backend/app/api/runs/__init__.py` 搬下来的（W3-2）。路由只剩参数解包、异常映射与
"读回 run 再包一层"这三件事。

两条边界必须守住：

1. **`save_material` 由调用方注入**。`backend/tests/test_run_config.py:310` 用
   `monkeypatch.setattr("app.api.runs.save_material", broken)` 打桩，被调用的
   `save_material` 只有在与打桩点同一命名空间里才会被替换到——所以这里不 import 它，
   而是当参数传进来。
2. **失败时原样抛出**。校验类错误用 `RunCreateError`（路由映射成 400），
   落盘/起跑阶段的错误一律不包装，让 FastAPI 走 500，与改造前一致。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
from collections.abc import Callable, Sequence
from typing import Any

from app import storage
from app.artifacts.store import write_artifact
from app.config import settings
from app.db.base import session_scope
from app.db.models import Run, Workflow, new_run_id
from app.engine import github_delivery, worktree
from app.engine.events import emit
from app.engine.materials import check_materials, free_material_name
from app.engine.orchestrator import orchestrator
from app.engine.params import apply_run_config, validate_run_config
from app.engine.roster import roster_errors
from app.engine.templates import instantiate_nodes, workflow_definition


class RunCreateError(Exception):
    """请求侧不合法，`message` 原样回给调用方（路由转 400）。"""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def _seed_workspace(run_id: str, run_config: dict[str, Any]) -> None:
    """按开关选择工作区来源：delivery 克隆 > worktree 隔离 > 空目录（旧行为）。

    - 配了 `delivery.repo_url`：仍克隆目标仓（worktree 共用主仓 `.git`，塞 token 会污染
      全局凭据，所以不改这条路径）；
    - `AM_WORKTREE_ISOLATION=1` 且没配仓库：从本仓 HEAD 开一棵 detached worktree；
    - 都没开：保持旧行为，`workspace_dir()` 首次访问时建空目录。
    """
    cfg = (run_config or {}).get("delivery") or {}
    repo_url = ""
    if isinstance(cfg, dict):
        repo_url = str(cfg.get("repo_url") or os.environ.get("AM_DELIVERY_REPO") or "").strip()
    if repo_url:
        try:
            github_delivery.seed_workspace(storage.workspace_dir(run_id), repo_url)
        except github_delivery.DeliveryError as exc:
            raise RunCreateError("delivery", f"仓库播种失败：{exc}") from exc
        return
    if settings.worktree_isolation:
        try:
            worktree.create_worktree(run_id)
        except worktree.WorktreeError as exc:
            raise RunCreateError("worktree", f"worktree 创建失败：{exc}") from exc


async def create_run(
    *,
    template_key: str,
    idea: str,
    budget_tokens: int | None,
    config: dict[str, Any] | None,
    materials: Sequence[tuple[str, str]],
    save_material: Callable[[str, str, str], dict[str, Any]],
) -> str:
    """建一个运行并起跑，返回 `run_id`；不合法抛 `RunCreateError`。"""
    try:
        definition = workflow_definition(template_key)
    except (ValueError, FileNotFoundError) as exc:
        raise RunCreateError("template", str(exc)) from exc
    if config is not None and not isinstance(config, dict):
        raise RunCreateError("config", "运行级配置须是对象")
    run_config = config or {}

    used: set[str] = set()
    named: list[tuple[str, str]] = []
    for index, (raw_name, content) in enumerate(materials):
        name = raw_name.strip()
        if not name:
            name = free_material_name(used, index + 1)
        used.add(name)
        named.append((name, content))

    errors = (validate_run_config(definition, run_config) + roster_errors(run_config)
              + check_materials(named))
    if errors:
        raise RunCreateError("config", "运行级配置不合法：" + "；".join(errors))

    run_id = new_run_id()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == template_key).one_or_none()
        if wf is None:
            raise RunCreateError("template", "工作流模板尚未初始化")
        s.add(Run(id=run_id, workflow_id=wf.id, status="created", idea_text=idea,
                  budget_tokens=budget_tokens or settings.default_budget_tokens,
                  budget_usd=settings.default_budget_usd,
                  config_json=run_config))
    try:
        instantiate_nodes(run_id, definition)
        apply_run_config(run_id, definition, run_config)   # 生效参数写进会议节点
        for name, content in named:
            save_material(run_id, name, content)
        # 播种要 clone 远端仓库，可能几十秒；放进线程池，别把事件循环占住——否则
        # 同一个进程里的其它请求（连「运行列表」）都会一起卡住。
        await asyncio.to_thread(_seed_workspace, run_id, run_config)
        record = write_artifact(run_id, "idea", idea, created_by="user",
                               inputs=[], status="approved")
        await emit(run_id, "run_created", None,
                   {"run_id": run_id, "template": template_key, "idea": idea[:500]})
        await emit(run_id, "artifact_written", None, record)
        orchestrator.start(run_id)
    except Exception as exc:
        # 建运行后的任何一步失败都不能留下一个可被恢复流程拉起的 created 运行
        with session_scope() as s:
            row = s.get(Run, run_id)
            if row is not None:
                row.status = "failed"
                row.error = f"创建运行失败：{exc}"[:2000]
        shutil.rmtree(storage.run_dir(run_id), ignore_errors=True)
        # 事件写不进去也不能盖住原始错误
        with contextlib.suppress(Exception):
            await emit(run_id, "run_error", None, {"error": f"创建运行失败：{exc}"[:500]})
        raise
    return run_id
