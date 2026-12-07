"""直跑路径（没走计划）也只有一条写 task.md 的路（W4 第 3 步）。

直跑的 `tasks` 节点是 ``templates/sdlc_workflow.json:438-457`` 里的 AGENT 节点，声明
``config.artifact: "task"``；正文由 docs_agent 调 ``write_artifact("task")`` 交给
``FileDocStore`` 落到 ``<run>/artifacts/task.md``，紧随其后的 ``taskgraph`` 节点
（``mode: parse``，见 ``templates/sdlc_workflow.json:458-470``）再把这份文档读回来落
``Task`` 行。

这条链路里任何一处自己拼字符串写 task.md、或者让 ``task`` 走回旧的多版本写路，都会让
「文档即事实源」立刻失真。这组用例把它钉住：

1. 写入口只产出一份 canonical 文件，正文逐字节等于 agent 交的正文，索引指回同一份；
2. 解析节点把文档里的每一列原样搬进 ``Task`` 行（title / deps / design_section /
   test_cases / assignee / wave / status 一列不少）；
3. 文档改一次，第二次解析是「改行 + 删行 + 加行」，不留重复 task_uid；
4. ``runners/taskgraph.py`` 自己不写文档（源码里没有第二个写者）；
5. 模板里的 ``tasks`` 节点仍然声明 ``artifact: task``——改名就等于悄悄换掉写入口。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from inspect import getsource
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.artifacts.store import read_artifact, write_artifact
from app.config import settings
from app.db.base import session_scope
from app.db.models import Artifact, Node, Run, Task, Workflow
from app.engine import nodes as runners
from app.engine.doc_store import content_hash, parse_tasks
from app.engine.doc_store_file import FileDocStore
from app.engine.nodes.base import NodeContext
from app.main import app


def _task_doc(*lines: str) -> str:
    """拼一份注释式任务清单；长行在这里断开，免得单行超过 120 列。"""
    return "# 任务清单\n\n" + "\n".join(lines) + "\n"


# 直跑时这份正文由 model 交出来：注释式行，带 wave / status / assignee。
BODY = _task_doc(
    "- [ ] 搭出编排骨架 <!-- id: T1.1; deps: ; design-section: 3.1; "
    "test-cases: TC-01, TC-02; assignee: dev; wave: 1; status: pending -->",
    "- [ ] 接上任务面板 <!-- id: T1.2; deps: T1.1; design-section: 3.2; "
    "test-cases: TC-03; assignee: dev; wave: 2; status: pending -->",
    "- [x] 补一份回归脚本 <!-- id: T1.3; deps: T1.1; design-section: 3.3; "
    "test-cases: TC-04; assignee: qa; wave: 2; status: done -->",
)


@pytest.fixture()
def ready():
    """进 lifespan 建表；铺一份 run 目录（artifacts/records/workspace/logs），不写任何文档。"""
    with TestClient(app) as _client:

        def _prepare(run_id: str) -> Path:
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
                        idea_text="直跑写路径守卫",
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
                        config_json={"mode": "parse"},
                        order_index=0,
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
        config={"mode": "parse"},
        assignee={},
        attempt_id=0,
        attempt_no=1,
    )


def _task_rows(run_id: str) -> list[dict]:
    with session_scope() as session:
        rows = (
            session.query(Task)
            .filter(Task.run_id == run_id)
            .order_by(Task.id)
            .all()
        )
        return [
            {
                "task_uid": row.task_uid,
                "title": row.title,
                "deps": list(row.deps_json or []),
                "design_section": row.design_section,
                "test_cases": list(row.test_cases_json or []),
                "assignee": dict(row.assignee_json or {}),
                "wave": row.wave,
                "status": row.status,
            }
            for row in rows
        ]


def test_docs_agent_write_lands_in_one_canonical_file(ready):
    """`write_artifact("task", …)` = DocStore 写正文 + 补一行索引，磁盘上只有一份。"""
    run_id = f"r-w4-direct-{uuid.uuid4().hex[:8]}"
    root = ready(run_id)

    record = write_artifact(run_id, "task", BODY, created_by="docs_agent")

    canonical = root / "artifacts" / "task.md"
    assert canonical.read_text(encoding="utf-8") == BODY
    assert sorted(p.name for p in (root / "artifacts").iterdir()) == ["task.md"]
    assert Path(record["path"]).name == "task.md"
    assert Path(record["path"]).parent.name == "artifacts"
    assert read_artifact(run_id, "task") == BODY
    # 索引上的 hash 与 DocStore 算的一致——乐观锁的 expected_hash 才有意义
    assert FileDocStore().current_hash(run_id) == content_hash(BODY)
    with session_scope() as session:
        versions = [
            row.version
            for row in session.query(Artifact)
            .filter(Artifact.run_id == run_id, Artifact.kind == "task")
            .order_by(Artifact.version)
        ]
    assert versions == [1], versions


def test_taskgraph_parse_copies_every_column_out_of_the_doc(ready):
    """解析节点读文档 → Task 行，七列逐一对齐（不多不少）。"""
    run_id = f"r-w4-direct-parse-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    write_artifact(run_id, "task", BODY, created_by="docs_agent")

    result = asyncio.run(runners.taskgraph._taskgraph_parse(_ctx(run_id)))

    assert "3 个任务" in result["summary"]
    rows = _task_rows(run_id)
    assert [row["task_uid"] for row in rows] == ["T1.1", "T1.2", "T1.3"]
    assert rows[0] == {
        "task_uid": "T1.1",
        "title": "搭出编排骨架",
        "deps": [],
        "design_section": "3.1",
        "test_cases": ["TC-01", "TC-02"],
        "assignee": {"role": "dev"},
        "wave": 1,
        "status": "pending",
    }
    assert rows[1]["deps"] == ["T1.1"]
    assert rows[1]["wave"] == 2
    # 勾选状态也要一路传到库里，否则前端看不出哪条已完成
    assert rows[2]["status"] == "done"
    assert rows[2]["assignee"] == {"role": "qa"}
    assert rows[2]["test_cases"] == ["TC-04"]


def test_second_parse_reconciles_instead_of_duplicating(ready):
    """文档改一次：改行、删行、加行各就各位，不留重复 task_uid。"""
    run_id = f"r-w4-direct-reconcile-{uuid.uuid4().hex[:8]}"
    ready(run_id)
    write_artifact(run_id, "task", BODY, created_by="docs_agent")
    asyncio.run(runners.taskgraph._taskgraph_parse(_ctx(run_id)))

    edited = _task_doc(
        "- [ ] 搭出编排骨架与面板 <!-- id: T1.1; deps: ; design-section: 3.1; "
        "test-cases: TC-01, TC-02; assignee: dev; wave: 1; status: pending -->",
        "- [ ] 接上任务面板 <!-- id: T1.2; deps: T1.1; design-section: 3.2; "
        "test-cases: TC-03; assignee: dev; wave: 2; status: pending -->",
        "- [ ] 补验收清单 <!-- id: T1.4; deps: T1.2; design-section: 3.4; "
        "test-cases: TC-05; assignee: qa; wave: 3; status: pending -->",
    )
    write_artifact(run_id, "task", edited, created_by="human")
    result = asyncio.run(runners.taskgraph._taskgraph_parse(_ctx(run_id)))

    rows = _task_rows(run_id)
    assert [row["task_uid"] for row in rows] == ["T1.1", "T1.2", "T1.4"]
    assert rows[0]["title"] == "搭出编排骨架与面板"
    assert rows[2]["wave"] == 3
    # 返回值只列出本轮**新建**的行（改行不重复报），新增的只有 T1.4
    assert [item["task_uid"] for item in result["tasks"]] == ["T1.4"]
    # 被改写的行仍复用原行（id 不变），只删掉了 T1.3
    with session_scope() as session:
        assert (
            session.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == "T1.3")
            .count()
            == 0
        )
    # 解析结果与文档解析器一致，没有第二套语义
    assert [t["task_uid"] for t in parse_tasks(edited)] == ["T1.1", "T1.2", "T1.4"]


def test_taskgraph_runner_has_no_second_writer():
    """`runners/taskgraph.py` 只读文档；它一旦开始写 task.md 就是第二个写者。"""
    source = getsource(runners.taskgraph)
    assert "write_artifact" not in source
    assert "FileDocStore" not in source
    assert "adopt_artifact" not in source


def test_template_tasks_node_still_declares_task_artifact():
    """模板里的 `tasks` 节点就是直跑的写入口，`artifact` 改名等于换掉它。"""
    template = json.loads(
        (settings.templates_dir / "sdlc_workflow.json").read_text(encoding="utf-8")
    )
    nodes = {node["key"]: node for node in template["nodes"]}
    assert nodes["tasks"]["config"]["artifact"] == "task"
    graph = nodes["taskgraph"]
    # P1-4 起模板只写 `type_key`（`type` 是派生列，`kinds.kind_for` 才认识它）。
    assert graph["type_key"] == "core.taskgraph"
    assert "type" not in graph
    assert graph["config"]["mode"] == "parse"
    assert graph["deps"] == ["tasks"]
