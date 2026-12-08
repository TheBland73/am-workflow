"""runner 的读路径：任务图与评审都从 `doc_read.task_rows()` 取列（W4 第 3 步）。

重点不是"能不能读到"，而是**文档与 `Task` 表故意不一致时**读哪一边。用例直接把两份数据
写成不同值来制造差异：

- `expand`：文档报了 2 个任务、标题/分节/依赖都是新的，库里还是旧标题旧波次——
  展开出来的节点必须按文档建（名字、config、依赖、wave 全都来自文档）；
- `parse`：文档改了标题、删了一行、加了一行——落库结果跟文档走，文档里显式写的
  执行态（如 `running`）也照原样落库（执行态由 `SetStatus` 写回文档，文档是唯一结论）；
- legacy run（没有 task.md）：两个入口都老老实实读库，行为与改造前一致。
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.artifacts.store import write_artifact
from app.db.base import session_scope
from app.db.models import Node, Run, Task, Workflow
from app.engine.doc_store_file import FileDocStore
from app.engine.runners import taskgraph as taskgraph_runner
from app.engine.runners.base import NodeContext
from app.main import app

DOC = (
    "# 任务清单\n\n"
    "- [ ] 搭出编排骨架（重写） <!-- id: T1; deps: ; design-section: 3.1; "
    "test-cases: TC-01; assignee: dev; wave: 1; status: pending; node-key: dev -->\n"
    "- [ ] 接上任务面板（重写） <!-- id: T2; deps: T1; design-section: 3.2; "
    "test-cases: TC-02; assignee: qa; wave: 2; status: pending; node-key: dev -->\n"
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
                        idea_text="读入口",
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


def _ctx(run_id: str, mode: str) -> NodeContext:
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
        config={"mode": mode},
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
        "assignee_json": {"role_key": "dev"},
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


def _tasks(run_id: str) -> dict[str, dict]:
    with session_scope() as session:
        return {
            row.task_uid: {
                "title": row.title,
                "deps": list(row.deps_json or []),
                "design_section": row.design_section,
                "test_cases": list(row.test_cases_json or []),
                "assignee": dict(row.assignee_json or {}),
                "node_key": row.node_key,
                "wave": row.wave,
                "status": row.status,
            }
            for row in session.query(Task).filter(Task.run_id == run_id).all()
        }


def test_expand_builds_the_graph_out_of_the_document(ready):
    """文档改了标题/分节/依赖/波次，展开出来的节点立刻跟着变。"""
    run_id = f"r-w4e-expand-{uuid.uuid4().hex[:8]}"
    ready(run_id, extra_nodes=("expand_exec", "verify"))
    _add_task(run_id, "T1", title="库里的旧标题", wave=3, design_section="2.9")
    _add_task(run_id, "T2", title="库里的旧面板", wave=3, design_section="2.9")
    FileDocStore().write(run_id, DOC)

    result = asyncio.run(taskgraph_runner._taskgraph_expand(_ctx(run_id, "expand")))

    assert "2 个" in result["summary"]
    nodes = _nodes(run_id)
    assert nodes["dev_T1"]["name"] == "开发 T1 搭出编排骨架（重写）"
    assert nodes["dev_T1"]["config"]["design_section"] == "3.1"
    assert nodes["dev_T2"]["config"]["task_title"] == "接上任务面板（重写）"
    # 依赖也来自文档：T2 依赖 T1，于是 dev_T2 排在 dev_T1 之后
    assert nodes["dev_T2"]["deps"] == ["expand_exec", "dev_T1"]
    assert nodes["dev_T1"]["wave"] < nodes["dev_T2"]["wave"]
    # 评审节点的依赖跟着文档里的任务走
    assert nodes["verify"]["deps"] == ["dev_T1", "dev_T2"]


def test_expand_reads_the_table_when_there_is_no_document(ready):
    """legacy run 没有 task.md：节点按库行建，行为与改造前一致。"""
    run_id = f"r-w4e-expand-legacy-{uuid.uuid4().hex[:8]}"
    ready(run_id, extra_nodes=("expand_exec",))
    _add_task(run_id, "T1", title="旧运行的任务")

    asyncio.run(taskgraph_runner._taskgraph_expand(_ctx(run_id, "expand")))

    assert _nodes(run_id)["dev_T1"]["name"] == "开发 T1 旧运行的任务"


def test_parse_writes_the_document_columns_back_into_the_table(ready):
    """`parse` 的差异比对以文档为准：改行、删行、加行，顺带补上 node-key。"""
    run_id = f"r-w4e-parse-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    _add_task(run_id, "T1", title="库里的旧标题")
    _add_task(run_id, "T9", title="只在库里、文档已删掉的行")
    write_artifact(run_id, "task", DOC, created_by="docs_agent")

    asyncio.run(taskgraph_runner._taskgraph_parse(_ctx(run_id, "parse")))

    tasks = _tasks(run_id)
    assert sorted(tasks) == ["T1", "T2"]
    assert tasks["T1"]["title"] == "搭出编排骨架（重写）"
    assert tasks["T1"]["design_section"] == "3.1"
    assert tasks["T1"]["test_cases"] == ["TC-01"]
    assert tasks["T1"]["wave"] == 1
    assert tasks["T1"]["node_key"] == "dev"
    assert tasks["T2"]["deps"] == ["T1"]
    assert tasks["T2"]["assignee"] == {"role": "qa"}


def test_parse_keeps_the_running_status_written_in_the_document(ready):
    """执行态已写进文档：`status: running` 落库仍是 running，不会被 `[ ]` 抹成 pending。"""
    run_id = f"r-w4e-parse-live-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    _add_task(run_id, "T1", status="pending", wave=3)
    live = DOC.replace("status: pending", "status: running", 1)
    write_artifact(run_id, "task", live, created_by="docs_agent")

    asyncio.run(taskgraph_runner._taskgraph_parse(_ctx(run_id, "parse")))

    tasks = _tasks(run_id)
    assert tasks["T1"]["status"] == "running"
    assert tasks["T2"]["status"] == "pending"
