"""FastAPI 应用入口。

启动顺序：建表 → 载入模板/角色 → 恢复未完成的 run。
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    agent_templates,
    analytics,
    artifacts,
    changelog,
    gates,
    group_meetings,
    meetings,
    memories,
    model_entries,
    node_types,
    nodes,
    plans,
    providers,
    roles,
    runs,
    tasks,
    team,
    workflows,
)
from app.api import storage as storage_api
from app.config import settings
from app.db.base import init_db
from app.engine.kernel_entry import install as install_kernel
from app.engine.node_types import seed_builtin_types
from app.engine.orchestrator import orchestrator
from app.engine.templates import seed_defaults

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("am-workflow")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    init_db()
    seed_defaults()
    planted = seed_builtin_types()
    log.info(
        "节点类型：新增 %d / 升级 %d / 保留 %d",
        planted["created"], planted["updated"], planted["kept"],
    )
    # 启动就把唯一内核装好：缺依赖在启动期炸，而不是第一个节点跑起来才发现。
    log.info("执行内核：%s", install_kernel())
    await orchestrator.recover()
    log.info("AM-Workflow 已就绪：data=%s runs=%s", settings.data_dir, settings.runs_dir)
    yield
    await orchestrator.shutdown()


app = FastAPI(title="AM-Workflow", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def cache_headers(request, call_next):
    """Hashed assets are immutable; index.html must revalidate so a deploy is
    picked up on the next load instead of serving a stale app shell."""
    response = await call_next(request)
    if request.url.path.startswith("/assets/"):
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return response

API_PREFIX = "/api"
for module in (providers, model_entries, agent_templates, runs, artifacts, gates,
               group_meetings, tasks, nodes, memories, plans, meetings, node_types, changelog,
               workflows, roles, team, analytics, storage_api):
    app.include_router(module.router, prefix=API_PREFIX)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "app": settings.app_name, "version": app.version}


# 生产模式：若已构建前端，则同源托管（开发模式由 Vite 代理 /api）。
# 前端是单页应用：/runs/:id 这类深链接要回退到 index.html，静态目录托管做不到。
dist = Path(settings.base_dir) / "frontend" / "dist"
# 开发模式（tools/am.mjs start）会设 AM_DISABLE_DIST=1：此时 8099 只当 API 用，
# 界面统一走 Vite 的 5173。否则「改了代码却看到上次构建的旧页面」这种情况会反复发生 ——
# dist 目录一直在，用户又习惯开 8099，看起来就像改动没生效。
serve_dist = dist.exists() and os.environ.get("AM_DISABLE_DIST") != "1"

if serve_dist:
    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")
    root = dist.resolve()
    no_cache = {"Cache-Control": "no-cache, must-revalidate"}

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        if full_path:
            candidate = (root / full_path).resolve()
            if root in candidate.parents and candidate.is_file():
                return FileResponse(candidate, headers=no_cache if candidate.suffix == ".html" else None)
            if "." in full_path.rsplit("/", 1)[-1]:
                raise HTTPException(404, "Not Found")
        return FileResponse(root / "index.html", headers=no_cache)

else:

    @app.get("/", include_in_schema=False)
    def dev_root() -> dict:
        """没有托管前端时的根路径：直接告诉你界面在哪，省得对着 404 猜。"""
        return {
            "app": settings.app_name,
            "mode": "dev",
            "ui": "http://127.0.0.1:5173",
            "api": "/api",
            "docs": "/docs",
        }

