"""扇出类 Agent：任务图展开成多路 prompt。"""

from __future__ import annotations

from app.artifacts.store import (
    parse_front_matter,
    read_artifact,
)
from app.db.base import session_scope
from app.db.models import Node, Task
from app.engine.events import emit
from app.engine.graph import GraphError, compute_waves
from app.engine.tasks import parse_tasks, validate_tasks

from .base import (
    NodeContext,
    NodeFailureError,
)


async def _run_taskgraph(ctx: NodeContext) -> dict:
    mode = (ctx.config or {}).get("mode", "parse")
    if mode == "parse":
        return await _taskgraph_parse(ctx)
    if mode == "expand":
        return await _taskgraph_expand(ctx)
    raise NodeFailureError(f"未知 TASKGRAPH 模式：{mode}", fatal=True)


async def _taskgraph_parse(ctx: NodeContext) -> dict:
    raw = read_artifact(ctx.run_id, "task")
    if raw is None:
        raise NodeFailureError("未找到 task.md 工件", fatal=True)
    _meta, body = parse_front_matter(raw)
    parsed = parse_tasks(body)
    try:
        validate_tasks(parsed)
    except GraphError as exc:
        raise NodeFailureError(f"任务图非法：{exc}") from exc

    created: list[dict] = []
    updated: list[dict] = []
    with session_scope() as s:
        existing = {
            row.task_uid: row
            for row in s.query(Task).filter(Task.run_id == ctx.run_id).all()
        }
        wanted = {t["task_uid"] for t in parsed}
        for uid, row in existing.items():
            if uid not in wanted:
                s.delete(row)
        for item in parsed:
            row = existing.get(item["task_uid"])
            if row is None:
                row = Task(
                    run_id=ctx.run_id, task_uid=item["task_uid"], title=item["title"],
                    deps_json=item["deps"], design_section=item["design_section"],
                    test_cases_json=item["test_cases"],
                    assignee_json={"role": item["assignee"] or "dev"},
                    wave=item["wave"], status=item["status"],
                )
                s.add(row)
                created.append({"task_uid": item["task_uid"], "title": item["title"],
                                "wave": item["wave"], "deps": item["deps"]})
            else:
                row.title = item["title"]
                row.deps_json = item["deps"]
                row.design_section = item["design_section"]
                row.test_cases_json = item["test_cases"]
                row.wave = item["wave"]
                updated.append({"task_uid": item["task_uid"], "title": item["title"],
                                "wave": item["wave"], "deps": item["deps"]})
    for item in created:
        await emit(ctx.run_id, "task_created", ctx.node_id, item)
    for item in updated:
        await emit(ctx.run_id, "task_updated", ctx.node_id, item)
    return {"summary": f"任务图已构建：{len(parsed)} 个任务", "tasks": created or updated}


async def _taskgraph_expand(ctx: NodeContext) -> dict:
    with session_scope() as s:
        tasks = (
            s.query(Task).filter(Task.run_id == ctx.run_id).order_by(Task.wave, Task.id).all()
        )
        task_list = [
            {"task_uid": t.task_uid, "title": t.title, "deps": list(t.deps_json or []),
             "wave": t.wave, "design_section": t.design_section}
            for t in tasks
        ]
    if not task_list:
        raise NodeFailureError("没有可展开的任务", fatal=True)

    created: list[dict] = []
    with session_scope() as s:
        nodes = {n.node_key: n for n in s.query(Node).filter(Node.run_id == ctx.run_id).all()}
        for task in task_list:
            key = f"dev_{task['task_uid']}"
            deps = ["expand_exec"] + [f"dev_{d}" for d in task["deps"]]
            config = {"task_uid": task["task_uid"], "task_title": task["title"],
                      "design_section": task["design_section"]}
            node = nodes.get(key)
            if node is None:
                node = Node(
                    run_id=ctx.run_id, node_key=key, type="AGENT",
                    name=f"开发 {task['task_uid']} {task['title']}", phase="execution",
                    status="pending", assignee_json={"role": "dev"}, deps_json=deps,
                    config_json=config, max_attempts=3, order_index=100 + len(nodes),
                )
                s.add(node)
                s.flush()
                nodes[key] = node
                created.append({"node_key": key, "name": node.name})
            else:
                node.deps_json = deps
                node.config_json = {**config, "feedback": (node.config_json or {}).get("feedback")}
                node.status = "pending"
                node.wave = None
        verify = nodes.get("verify")
        if verify is not None:
            verify.deps_json = [f"dev_{t['task_uid']}" for t in task_list]
        s.flush()
        all_nodes = s.query(Node).filter(Node.run_id == ctx.run_id).all()
        deps_map = {n.node_key: list(n.deps_json or []) for n in all_nodes}
        waves = compute_waves(deps_map)
        for node in all_nodes:
            node.wave = waves.get(node.node_key, node.wave)
        task_count = len(task_list)
    for item in created:
        await emit(ctx.run_id, "node_created", ctx.node_id, item)
    return {"summary": f"已展开 {task_count} 个并行开发节点", "nodes": created}
