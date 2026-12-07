"""任务图展开的读入口：`Task` 行只是回落，`task.md` 才是展开的事实源（W4-01）。

四个面各一例：

1. 库里一条 `Task` 都没有、只有 `task.md`：展开照样成立——`task_rows` 用文档行补齐，
   节点名、`config_json`、依赖、波次全部从文档来，`Task` 表保持空（展开不写库行）；
2. 文档与库不一致：标题/分节/依赖/顺序按文档走，多出来的库行追加末尾不丢；
3. legacy run 没有 `task.md`：原样读库，展开顺序仍是 `wave, id`，与改造前一致；
4. 文档装不下的列仍回落库：`assignee` 的附带键（`phase`）、`wave: 0`（文档没写）、
   没写 `node-key` 的行——这三样只能从库行来，而文档写了 `status` 就以文档为准。
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.db.base import session_scope
from app.db.models import Node, Run, Task, Workflow
from app.engine.doc_read import task_rows
from app.engine.doc_store_file import FileDocStore
from app.engine.nodes import taskgraph as taskgraph_runner
from app.engine.nodes.base import NodeContext
from app.main import app

DOC_THREE = (
    "# 任务清单\n\n"
    "- [ ] 搭出编排骨架 <!-- id: T1; deps: ; design-section: 3.1; "
    "test-cases: TC-01; assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
    "- [ ] 接上任务面板 <!-- id: T2; deps: T1; design-section: 3.2; "
    "test-cases: TC-02; assignee: qa; wave: 2; status: pending; node-key: dev -->\n"
    "- [ ] 补交付文档 <!-- id: T3; deps: T1; design-section: 3.3; "
    "test-cases: TC-03; assignee: dev; wave: 2; status: pending; node-key: dev -->\n"
)

DOC_TWO = (
    "# 任务清单\n\n"
    "- [ ] 文档标题一 <!-- id: T1; deps: ; design-section: 3.1; "
    "test-cases: TC-01; assignee: dev; wave: 1; status: done; node-key: plan -->\n"
    "- [ ] 文档标题二 <!-- id: T2; deps: T1; design-section: 3.2; "
    "test-cases: TC-02; assignee: qa; wave: 2; status: running; node-key: plan -->\n"
)


@pytest.fixture()
def ready():
    """进 lifespan 建表；铺 run 目录、Run 行与 `taskgraph` 节点。"""
    with TestClient(app) as _client:

        def _prepare(run_id: str, *, extra_nodes: tuple[str, ...] = ()) -> Path:
            root = storage.run_dir(run_id)
            for name in ("artifacts", "records", "workspace", "logs"):
                (root / name).mkdir(parents=True, exist_ok=True)
            with session_scope() as session:
                workflow = session.query(Workflow).order_by(Workflow.id).first()
                if workflow is None:
                    workflow = Workflow(
                        template_key="sdlc_v1", name="测试流程", definition_json={}
                    )
                    session.add(workflow)
                    session.flush()
                session.add(
                    Run(
                        id=run_id,
                        workflow_id=workflow.id,
                        status="running",
                        idea_text="任务图展开读文档",
                        config_json={},
                    )
                )
                session.flush()
                session.add(
                    Node(
                        run_id=run_id,
                        node_key="taskgraph",
                        type="TASKGRAPH",
                        name="任务图构建",
                        phase="tasks",
                        status="running",
                        deps_json=[],
                        config_json={},
                        order_index=0,
                    )
                )
                for index, key in enumerate(extra_nodes, start=1):
                    session.add(
                        Node(
                            run_id=run_id,
                            node_key=key,
                            type="AGENT",
                            name=key,
                            phase="execution",
                            status="pending",
                            deps_json=[],
                            config_json={},
                            order_index=index,
                        )
                    )
            return root

        yield _prepare


def _ctx(run_id: str) -> NodeContext:
    with session_scope() as session:
        node_id = (
            session.query(Node.id)
            .filter(Node.run_id == run_id, Node.node_key == "taskgraph")
            .scalar()
        )
    return NodeContext(
        run_id=run_id,
        node_id=int(node_id),
        node_key="taskgraph",
        type="TASKGRAPH",
        name="任务图构建",
        phase="tasks",
        config={"mode": "expand"},
        assignee={},
        attempt_id=0,
        attempt_no=1,
    )


def _add_task(run_id: str, task_uid: str, **columns) -> None:
    defaults = {
        "title": "库里的旧标题",
        "deps_json": [],
        "design_section": "2.9",
        "test_cases_json": ["OLD-01"],
        "assignee_json": {"role": "dev"},
        "node_key": "dev",
        "wave": 3,
        "status": "pending",
    }
    with session_scope() as session:
        session.add(Task(run_id=run_id, task_uid=task_uid, **{**defaults, **columns}))


def _nodes(run_id: str) -> dict[str, dict]:
    with session_scope() as session:
        return {
            node.node_key: {
                "name": node.name,
                "deps": list(node.deps_json or []),
                "config": dict(node.config_json or {}),
                "wave": node.wave,
            }
            for node in session.query(Node).filter(Node.run_id == run_id).all()
        }


def _task_uids(run_id: str) -> tuple[str, ...]:
    with session_scope() as session:
        return tuple(
            row.task_uid
            for row in session.query(Task).filter(Task.run_id == run_id).order_by(Task.id).all()
        )


def test_expand_without_any_task_row_reads_the_document(ready):
    """库里没有 `Task` 行、只有 `task.md`：展开仍成立，且不回头写库行。"""
    run_id = f"r-w401-no-db-{uuid.uuid4().hex[:8]}"
    ready(run_id, extra_nodes=("expand_exec", "verify"))
    FileDocStore().write(run_id, DOC_THREE)
    assert _task_uids(run_id) == ()

    result = asyncio.run(taskgraph_runner._taskgraph_expand(_ctx(run_id)))

    assert result["summary"] == "已展开 3 个并行开发节点"
    nodes = _nodes(run_id)
    assert nodes["dev_T1"]["name"] == "开发 T1 搭出编排骨架"
    assert nodes["dev_T1"]["config"] == {"type_key": "agent.task", "task_uid": "T1",
                                         "task_title": "搭出编排骨架",
                                         "design_section": "3.1"}
    assert nodes["dev_T2"]["deps"] == ["expand_exec", "dev_T1"]
    assert nodes["dev_T2"]["config"]["task_title"] == "接上任务面板"
    assert nodes["dev_T2"]["wave"] == nodes["dev_T3"]["wave"]
    assert nodes["dev_T1"]["wave"] < nodes["dev_T2"]["wave"]
    assert nodes["verify"]["deps"] == ["dev_T1", "dev_T2", "dev_T3"]
    # 展开只建节点，不补 `Task` 表：库行不是这份 run 的事实源。
    assert _task_uids(run_id) == ()


def test_expand_follows_the_document_when_the_table_disagrees(ready):
    """文档与库打架时按文档：标题、分节、依赖、顺序；库里多出的行追加末尾。"""
    run_id = f"r-w401-doc-wins-{uuid.uuid4().hex[:8]}"
    ready(run_id, extra_nodes=("expand_exec", "verify"))
    _add_task(run_id, "T1", title="库里的旧标题一", wave=3, design_section="2.9")
    _add_task(run_id, "T2", title="库里的旧标题二", wave=1, design_section="2.8")
    _add_task(run_id, "T9", title="只在库里的任务", wave=4)
    FileDocStore().write(run_id, DOC_TWO)

    result = asyncio.run(taskgraph_runner._taskgraph_expand(_ctx(run_id)))

    assert [item["node_key"] for item in result["nodes"]] == ["dev_T1", "dev_T2", "dev_T9"]
    nodes = _nodes(run_id)
    assert nodes["dev_T1"]["name"] == "开发 T1 文档标题一"
    assert nodes["dev_T1"]["config"]["design_section"] == "3.1"
    assert nodes["dev_T2"]["deps"] == ["expand_exec", "dev_T1"]
    assert nodes["dev_T1"]["wave"] < nodes["dev_T2"]["wave"]
    # 文档没收编的库行不丢，接在末尾
    assert nodes["dev_T9"]["name"] == "开发 T9 只在库里的任务"
    assert nodes["verify"]["deps"] == ["dev_T1", "dev_T2", "dev_T9"]

    with session_scope() as session:
        rows = {row["task_uid"]: row for row in task_rows(run_id, session.query(Task).filter(
            Task.run_id == run_id).all())}
    assert rows["T1"]["title"] == "文档标题一"
    assert rows["T1"]["wave"] == 1
    assert rows["T1"]["status"] == "done"
    assert rows["T1"]["node_key"] == "plan"
    assert rows["T2"]["status"] == "running"
    assert rows["T9"]["title"] == "只在库里的任务"


def test_expand_without_a_document_keeps_the_old_table_order(ready):
    """legacy run 没有 `task.md`：原样读库，顺序仍是 `wave, id`，与改造前一致。"""
    run_id = f"r-w401-legacy-{uuid.uuid4().hex[:8]}"
    ready(run_id, extra_nodes=("expand_exec",))
    _add_task(run_id, "T1", title="旧运行的任务一", wave=3)
    _add_task(run_id, "T2", title="旧运行的任务二", wave=1)

    result = asyncio.run(taskgraph_runner._taskgraph_expand(_ctx(run_id)))

    # 库里 wave 1 的 T2 先出，T1 在后：查询顺序就是展开顺序
    assert [item["node_key"] for item in result["nodes"]] == ["dev_T2", "dev_T1"]
    nodes = _nodes(run_id)
    assert nodes["dev_T2"]["name"] == "开发 T2 旧运行的任务二"
    assert nodes["dev_T1"]["name"] == "开发 T1 旧运行的任务一"
    # 波次仍由依赖图现算（两条都只依赖 expand_exec），与改造前一样不看库里的 wave
    assert nodes["dev_T1"]["wave"] == nodes["dev_T2"]["wave"]


def test_document_empty_columns_still_fall_back_to_the_table(ready):
    """文档没有的列回落库：`assignee` 附带键、`wave: 0`、没写 `node-key`；`status` 信文档。"""
    run_id = f"r-w401-fallback-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    _add_task(
        run_id, "T1", title="库里的标题", wave=5, node_key="db_node",
        assignee_json={"role": "dev", "phase": "execution"}, status="failed",
    )
    FileDocStore().write(
        run_id,
        "# 任务清单\n\n"
        "- [ ] 文档标题 <!-- id: T1; deps: ; design-section: 3.1; test-cases: TC-01; "
        "assignee: dev; wave: 0; status: pending -->\n",
    )

    with session_scope() as session:
        (row,) = task_rows(run_id, session.query(Task).filter(Task.run_id == run_id).all())

    assert row["title"] == "文档标题"
    assert row["wave"] == 5, "文档写 wave: 0 表示没说，回落库里的真实波次"
    assert row["node_key"] == "db_node", "文档没写 node-key，回落库"
    assert row["assignee"] == {"role": "dev", "phase": "execution"}, "角色一致时保留库里的 phase"
    assert row["status"] == "pending", "文档写了 status 就以文档为准"
