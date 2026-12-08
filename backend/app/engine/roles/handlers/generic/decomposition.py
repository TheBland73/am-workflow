"""任务分解与任务图。"""

from __future__ import annotations

from app.engine import runners as runners_mod
from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .role_clone import (
    _clone,
    _failure,
)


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
            if dep in graph and walk(dep, [*path, node]):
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
        await runners_mod._run_taskgraph(node)
    except runners_mod.NodeFailureError as exc:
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
        data = await runners_mod._run_taskgraph(node)
    except runners_mod.NodeFailureError as exc:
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

def _resolve_task_uid(rc: RoleContext) -> str:
    return str(rc.cfg("task_uid") or rc.first_task_uid() or "")
