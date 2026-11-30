"""计划节点层：按章节建节点、任务挂载、删除保护。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Plan, PlanTask
from app.engine import task_versions
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _db():
    init_db()
    yield


def _plan_with_tasks() -> str:
    """一份带两个章节四条任务的计划。"""
    plan_id = f"pn{uuid.uuid4().hex[:10]}"
    with session_scope() as s:
        s.add(
            Plan(
                id=plan_id,
                product_name="节点测试",
                source_type="design_text",
                design_text="# 设计\n\n## 1 解析\n\n## 2 生成\n",
                sections_json=[],
                status="editing",
            )
        )
        s.flush()
        rows = [
            ("T1", "读入", "1 解析", "dev"),
            ("T2", "校验", "1 解析", "test"),
            ("T3", "渲染", "2 生成", "dev"),
            ("T4", "导出", "2 生成", "dev"),
        ]
        for index, (uid, title, section, node_key) in enumerate(rows):
            s.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=uid,
                    title=title,
                    description="",
                    deps_json=[],
                    design_section=section,
                    acceptance_json=[],
                    role_key=node_key,
                    node_key=node_key,
                    effort="M",
                    priority="P1",
                    order_index=index,
                )
            )
        s.flush()
        # 真实链路里每条任务都有 1.0.0 基线（迁移/生成/新增都会建档），
        # 这里补上，否则第一次改动因「无历史」被当成结构性变更升 minor。
        for row in s.query(PlanTask).filter(PlanTask.plan_id == plan_id).all():
            task_versions.record(s, row, created_by="system", note="历史任务建档")
    return plan_id


def test_nodes_are_built_from_sections_and_tasks_attached():
    plan_id = _plan_with_tasks()
    response = client.get(f"/api/plans/{plan_id}/nodes")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 2
    names = [item["name"] for item in data["items"]]
    assert names == ["解析", "生成"]  # 章节序号被去掉
    first = data["items"][0]
    assert first["task_count"] == 2
    assert first["task_uids"] == ["T1", "T2"]
    assert first["type_key"] == "agent.task"  # 多数派 dev
    assert data["items"][1]["task_uids"] == ["T3", "T4"]

    # 任务上也能读到归属
    tasks = client.get(f"/api/plans/{plan_id}").json()["tasks"]
    assert [task["node_uid"] for task in tasks] == [
        first["node_uid"],
        first["node_uid"],
        data["items"][1]["node_uid"],
        data["items"][1]["node_uid"],
    ]


def test_create_and_rename_node():
    plan_id = _plan_with_tasks()
    created = client.post(
        f"/api/plans/{plan_id}/nodes",
        json={"name": "3 发布", "type_key": "agent.task"},
    )
    assert created.status_code == 201, created.text
    node = created.json()
    assert node["name"] == "发布"
    assert node["task_count"] == 0

    renamed = client.patch(
        f"/api/plans/{plan_id}/nodes/{node['node_uid']}",
        json={"name": "上线", "type_key": "gate.human"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "上线"
    assert renamed.json()["type_key"] == "gate.human"


def test_task_can_move_between_nodes():
    plan_id = _plan_with_tasks()
    nodes = client.get(f"/api/plans/{plan_id}/nodes").json()["items"]
    target = nodes[1]["node_uid"]

    moved = client.patch(
        f"/api/plans/{plan_id}/tasks/T1",
        json={"node_uid": target},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["node_uid"] == target

    after = client.get(f"/api/plans/{plan_id}/nodes").json()["items"]
    assert after[0]["task_uids"] == ["T2"]
    assert after[1]["task_uids"] == ["T1", "T3", "T4"]


def test_move_to_unknown_node_is_rejected():
    plan_id = _plan_with_tasks()
    client.get(f"/api/plans/{plan_id}/nodes")
    response = client.patch(
        f"/api/plans/{plan_id}/tasks/T1", json={"node_uid": "N99"}
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "node_not_found"


def test_delete_node_requires_empty():
    plan_id = _plan_with_tasks()
    nodes = client.get(f"/api/plans/{plan_id}/nodes").json()["items"]
    busy = nodes[0]["node_uid"]
    response = client.delete(f"/api/plans/{plan_id}/nodes/{busy}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "node_not_empty"

    created = client.post(f"/api/plans/{plan_id}/nodes", json={"name": "临时"}).json()
    assert client.delete(f"/api/plans/{plan_id}/nodes/{created['node_uid']}").status_code == 204
    assert client.get(f"/api/plans/{plan_id}/nodes").json()["total"] == 2


def test_node_reports_latest_version():
    plan_id = _plan_with_tasks()
    client.get(f"/api/plans/{plan_id}/nodes")
    client.patch(f"/api/plans/{plan_id}/tasks/T1", json={"title": "读入（改）"})
    node = client.get(f"/api/plans/{plan_id}/nodes").json()["items"][0]
    assert node["latest_version"] == "1.0.1"
