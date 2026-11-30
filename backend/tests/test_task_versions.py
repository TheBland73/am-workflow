"""任务内容版本：每次内容变更升一版，保存未改动的内容不刷版本。

这一组的价值在于「历史要能看」：
1. 改标题 → v2，历史里同时留着 v1（改之前的样子）；
2. 原样再保存一次 → 版本不动、也不写重复行（否则点两次保存就把历史冲掉了）；
3. 删任务 → 它的历史一起清掉，不留孤儿行；
4. 生成的 v1 与人工改的 v2 都标出来源（generate / user）。
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import Plan, PlanTask, PlanTaskVersion
from app.engine import task_versions
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _db():
    init_db()
    yield


def _make_plan(title: str = "初始标题") -> str:
    """建一个带单条任务（已留 v1）的计划，返回 plan_id。"""
    plan_id = f"pv{uuid.uuid4().hex[:10]}"
    with session_scope() as s:
        s.add(
            Plan(
                id=plan_id,
                product_name="版本测试",
                source_type="design_text",
                design_text="# 设计\n\n## 一、目标\n\n做点东西。\n",
                sections_json=[],
                status="editing",
            )
        )
        s.flush()
        task = PlanTask(
            plan_id=plan_id,
            task_uid="T1",
            title=title,
            description="初始描述",
            deps_json=[],
            design_section="目标",
            acceptance_json=["能编译"],
            role_key="dev",
            node_key="dev",
            effort="M",
            priority="P1",
            order_index=0,
        )
        s.add(task)
        s.flush()
        task_versions.record(s, task, created_by="generate", note="计划生成")
    return plan_id


def test_patch_creates_new_version_and_keeps_old():
    plan_id = _make_plan()
    response = client.patch(
        f"/api/plans/{plan_id}/tasks/T1",
        json={"title": "改过的标题", "version_note": "按评审意见改标题"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    # 只改文字 → 修订号进位：1.0.0 → 1.0.1
    assert response.json()["version_label"] == "1.0.1"

    versions = client.get(f"/api/plans/{plan_id}/tasks/T1/versions").json()
    assert versions["current"] == 2
    assert [item["version"] for item in versions["items"]] == [2, 1]
    assert [item["label"] for item in versions["items"]] == ["1.0.1", "1.0.0"]
    assert versions["items"][0]["note"] == "按评审意见改标题"
    assert versions["items"][1]["created_by"] == "generate"

    first = client.get(f"/api/plans/{plan_id}/tasks/T1/versions/1").json()
    assert first["title"] == "初始标题"
    assert first["acceptance"] == ["能编译"]


def test_structural_change_bumps_minor():
    """改依赖属于结构变更：次版本进位、修订号归零。"""
    plan_id = _make_plan()
    response = client.patch(
        f"/api/plans/{plan_id}/tasks/T1",
        json={"deps": ["T9"], "version_note": "补一个前置"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["version_label"] == "1.1.0"


def test_unchanged_label_does_not_advance():
    plan_id = _make_plan()
    body = client.get(f"/api/plans/{plan_id}").json()["tasks"][0]
    response = client.patch(
        f"/api/plans/{plan_id}/tasks/T1",
        json={"title": body["title"], "effort": body["effort"]},
    )
    assert response.status_code == 200
    assert response.json()["version_label"] == "1.0.0"


def test_saving_unchanged_content_keeps_version():
    plan_id = _make_plan()
    before = client.get(f"/api/plans/{plan_id}/tasks/T1/versions").json()
    assert before["current"] == 1

    # 把当前内容原样提交一次：不该产生新版本
    response = client.patch(
        f"/api/plans/{plan_id}/tasks/T1",
        json={"title": "初始标题", "description": "初始描述"},
    )
    assert response.status_code == 200
    assert response.json()["version"] == 1

    after = client.get(f"/api/plans/{plan_id}/tasks/T1/versions").json()
    assert after["current"] == 1
    assert len(after["items"]) == 1


def test_delete_task_drops_its_versions():
    plan_id = _make_plan()
    client.patch(f"/api/plans/{plan_id}/tasks/T1", json={"title": "第二版"})
    assert client.get(f"/api/plans/{plan_id}/tasks/T1/versions").json()["current"] == 2

    assert client.delete(f"/api/plans/{plan_id}/tasks/T1").status_code == 200

    with session_scope() as s:
        left = (
            s.query(PlanTaskVersion)
            .filter(PlanTaskVersion.plan_id == plan_id)
            .count()
        )
    assert left == 0


def test_added_task_starts_at_v1():
    plan_id = _make_plan()
    response = client.post(
        f"/api/plans/{plan_id}/tasks",
        json={"title": "新增任务", "role_key": "test"},
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["version"] == 1

    versions = client.get(
        f"/api/plans/{plan_id}/tasks/{created['task_uid']}/versions"
    ).json()
    assert versions["current"] == 1
    assert len(versions["items"]) == 1
    assert versions["items"][0]["note"] == "新建任务"


def test_version_detail_missing_returns_404():
    plan_id = _make_plan()
    response = client.get(f"/api/plans/{plan_id}/tasks/T1/versions/9")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "version_not_found"
