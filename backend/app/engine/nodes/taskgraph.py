"""扇出类 Agent：任务图展开成多路 prompt。"""

from __future__ import annotations

from app.artifacts.store import (
    parse_front_matter,
    read_artifact,
)
from app.db.base import session_scope
from app.db.models import Node, Task
from app.engine import snapshot as snapshot_engine
from app.engine.doc_read import task_rows as doc_task_rows
from app.engine.events import emit
from app.engine.graph import GraphError, compute_waves
from app.engine.node_types import kinds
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
        rows = s.query(Task).filter(Task.run_id == ctx.run_id).all()
        existing = {row.task_uid: row for row in rows}
        # 差异比对的"现状"取读入口：文档有的行整行信文档，文档没写的列（``node-key``、
        # 计划期的 ``wave``）回落库；这样再算差异时不会拿库里的旧值去覆盖文档。
        current = {row["task_uid"]: row for row in doc_task_rows(ctx.run_id, rows)}
        wanted = {t["task_uid"] for t in parsed}
        for uid, row in existing.items():
            if uid not in wanted:
                s.delete(row)
        for item in parsed:
            row = existing.get(item["task_uid"])
            merged = current.get(item["task_uid"]) or item
            assignee = dict(merged["assignee"]) or {"role": item["assignee"] or "dev"}
            if row is None:
                row = Task(
                    run_id=ctx.run_id, task_uid=item["task_uid"], title=item["title"],
                    deps_json=item["deps"], design_section=item["design_section"],
                    test_cases_json=item["test_cases"], assignee_json=assignee,
                    wave=item["wave"], status=merged["status"],
                    node_key=merged["node_key"] or "dev",
                )
                s.add(row)
                created.append({"task_uid": item["task_uid"], "title": item["title"],
                                "wave": item["wave"], "deps": item["deps"]})
            else:
                row.title = item["title"]
                row.deps_json = item["deps"]
                row.design_section = item["design_section"]
                row.test_cases_json = item["test_cases"]
                row.assignee_json = assignee
                row.wave = item["wave"]
                row.status = merged["status"]
                row.node_key = merged["node_key"] or row.node_key or "dev"
                updated.append({"task_uid": item["task_uid"], "title": item["title"],
                                "wave": item["wave"], "deps": item["deps"]})
    for item in created:
        await emit(ctx.run_id, "task_created", ctx.node_id, item)
    for item in updated:
        await emit(ctx.run_id, "task_updated", ctx.node_id, item)
    return {"summary": f"任务图已构建：{len(parsed)} 个任务", "tasks": created or updated}


async def _taskgraph_expand(ctx: NodeContext) -> dict:
    # 运行期拓扑由快照定格（ADR-0011）：模板直跑的快照里没有 dev_* 节点，这里再插行也
    # 不会被调度。与其让它「插了行却没人跑、验证在空 workspace 上连挂三次」，不如一次
    # 性说清下一步——执行发生在计划提交出来的运行里（ADR-0014）。
    frozen = snapshot_engine.load(ctx.run_id)
    if frozen is not None and not any(
        str(node.get("node_key") or "").startswith("dev_") for node in frozen.get("nodes") or []
    ):
        raise NodeFailureError(
            "这次运行没有执行段：模板直跑到任务分解为止。"
            "请到运行页点「交给编排器」，在计划提交出来的运行里执行。",
            fatal=True,
        )
    with session_scope() as s:
        # 这条查询留着只为两件事：给 ``task_rows`` 当回落行（文档八列没有的列，如
        # ``assignee_json["phase"]``，只能从库行来；本函数只取前五列），以及给 legacy run
        # 提供 ``wave, id`` 顺序。
        tasks = s.query(Task).filter(Task.run_id == ctx.run_id).order_by(Task.wave, Task.id).all()
    # 执行图的来源是读入口而不是 Task 表：文档改了标题/依赖/分节/波次，展开出来的节点
    # 立刻跟着变。legacy run 没有文档，``task_rows`` 原样返回库行（顺序＝上面的 wave,id）。
    task_list = [
        {"task_uid": row["task_uid"], "title": row["title"], "deps": list(row["deps"]),
         "wave": row["wave"], "design_section": row["design_section"]}
        for row in doc_task_rows(ctx.run_id, tasks)
    ]
    if not task_list:
        raise NodeFailureError("没有可展开的任务", fatal=True)
    # 同一波内按读入口给的顺序（文档顺序）展开，稳定排序保证幂等。
    task_list = [task for _, task in sorted(
        enumerate(task_list), key=lambda pair: (pair[1]["wave"], pair[0])
    )]

    created: list[dict] = []
    with session_scope() as s:
        nodes = {n.node_key: n for n in s.query(Node).filter(Node.run_id == ctx.run_id).all()}
        for task in task_list:
            key = f"dev_{task['task_uid']}"
            deps = ["expand_exec"] + [f"dev_{d}" for d in task["deps"]]
            task_type = "agent.task"
            config = kinds.with_key({"task_uid": task["task_uid"],
                                     "task_title": task["title"],
                                     "design_section": task["design_section"]}, task_type)
            node = nodes.get(key)
            if node is None:
                node = Node(
                    run_id=ctx.run_id, node_key=key, type=kinds.kind_for(task_type),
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
