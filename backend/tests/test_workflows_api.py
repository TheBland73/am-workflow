"""流程定义 API：读、覆盖（版本 +1）、四类校验、预校验不落库。

关注点不是 CRUD，而是「写入口的边界」：结构、节点身份、类型引用、依赖图。
版本断言一律用相对值 —— 每次 TestClient 启动都会 seed_defaults()，把 definition_json
重置回模板文件（见 engine/templates.py），但 version 单调递增，所以相对断言才稳。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

KEY = "sdlc_v1"


@pytest.fixture(autouse=True)
def _restore_template_definition() -> None:
    """PUT 改的是共享临时库里的模板定义，用完要还回去。

    同一 pytest 进程内所有用例共用一个 SQLite 库：留一份「只剩两个节点」的
    sdlc_v1，后面任何按模板定义跑的用例都会被污染。seed_defaults() 只重置
    definition_json、不动 version，所以版本单调性不受影响。
    """
    yield
    from app.engine.templates import seed_defaults

    seed_defaults()


def _definition(nodes: list[dict], phases: list[dict] | None = None) -> dict:
    return {
        "key": KEY,
        "name": "SDLC",
        "phases": phases if phases is not None else [{"key": "idea", "name": "想法"}],
        "nodes": nodes,
    }


def _node(key: str, **over) -> dict:
    payload = {"key": key, "type": "AGENT", "deps": []}
    payload.update(over)
    return payload


def _version(client: TestClient) -> int:
    response = client.get(f"/api/workflows/{KEY}")
    assert response.status_code == 200, response.text
    return response.json()["version"]


def test_list_workflows_counts_nodes() -> None:
    with TestClient(app) as client:
        response = client.get("/api/workflows")
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        row = next(item for item in items if item["template_key"] == KEY)
        assert row["version"] >= 1
        assert row["node_count"] > 0
        assert row["updated_at"]


def test_detail_returns_definition_as_is() -> None:
    with TestClient(app) as client:
        response = client.get(f"/api/workflows/{KEY}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["definition"]["key"] == KEY
        assert set(body["definition"]) >= {"phases", "nodes"}
        assert body["node_count"] == len(body["definition"]["nodes"])
        # 内置模板节点不带 type_key，依赖完整且无环 → 不该有任何错误
        assert body["errors"] == []

        missing = client.get("/api/workflows/nope.none")
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "not_found"


def test_put_bumps_version_and_persists() -> None:
    nodes = [
        _node("produce", type_key="agent.task"),
        _node("review", type="REVIEW", deps=["produce"], type_key="agent.review"),
    ]
    with TestClient(app) as client:
        before = _version(client)
        response = client.put(
            f"/api/workflows/{KEY}",
            json={"definition": _definition(nodes), "name": "自定义 SDLC"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["version"] == before + 1
        assert body["name"] == "自定义 SDLC"
        assert body["node_count"] == 2
        assert body["errors"] == []
        assert body["updated_at"]

        detail = client.get(f"/api/workflows/{KEY}").json()
        assert detail["version"] == before + 1
        assert detail["name"] == "自定义 SDLC"
        assert [item["key"] for item in detail["definition"]["nodes"]] == ["produce", "review"]
        assert detail["errors"] == []


def test_put_missing_phases_is_400_and_keeps_version() -> None:
    broken = _definition([_node("only", type_key="agent.task")])
    broken.pop("phases")
    with TestClient(app) as client:
        before = _version(client)
        response = client.put(f"/api/workflows/{KEY}", json={"definition": broken})
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "phases_invalid"
        assert _version(client) == before


def test_put_dangling_deps_is_400() -> None:
    nodes = [_node("build", type_key="agent.task", deps=["ghost"])]
    with TestClient(app) as client:
        before = _version(client)
        response = client.put(f"/api/workflows/{KEY}", json={"definition": _definition(nodes)})
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "deps_dangling"
        assert detail["node"] == "build"
        assert "ghost" in detail["message"]
        assert _version(client) == before


def test_put_cycle_is_400() -> None:
    nodes = [
        _node("a", type_key="agent.task", deps=["b"]),
        _node("b", type_key="agent.task", deps=["a"]),
    ]
    with TestClient(app) as client:
        before = _version(client)
        response = client.put(f"/api/workflows/{KEY}", json={"definition": _definition(nodes)})
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "graph_cycle"
        assert "环" in detail["message"]
        assert detail["node"] in {"a", "b"}
        assert _version(client) == before


def test_put_rejects_unknown_type_key_and_accepts_builtin() -> None:
    bad = [_node("scan", type_key="nope.nothing")]
    good = [_node("scan", type_key="agent.task")]
    with TestClient(app) as client:
        before = _version(client)
        rejected = client.put(f"/api/workflows/{KEY}", json={"definition": _definition(bad)})
        assert rejected.status_code == 400, rejected.text
        detail = rejected.json()["detail"]
        assert detail["code"] == "node_type_invalid"
        assert detail["node"] == "scan"
        assert "nope.nothing" in detail["message"]
        assert _version(client) == before

        accepted = client.put(f"/api/workflows/{KEY}", json={"definition": _definition(good)})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["version"] == before + 1


def test_validate_does_not_persist() -> None:
    nodes = [
        _node("produce", type_key="agent.task"),
        _node("gate", type="HUMAN_GATE", deps=["produce"], type_key="gate.human"),
    ]
    with TestClient(app) as client:
        before = _version(client)

        ok = client.post(f"/api/workflows/{KEY}/validate", json={"definition": _definition(nodes)})
        assert ok.status_code == 200, ok.text
        assert ok.json()["ok"] is True
        assert ok.json()["errors"] == []
        assert ok.json()["version"] == before
        assert _version(client) == before

        # 反例：同一端点给错误清单（缺 type + 悬空 deps），仍然不落库
        bad = client.post(
            f"/api/workflows/{KEY}/validate",
            json={"definition": _definition([_node("a", type="", deps=["ghost"])])},
        )
        assert bad.status_code == 200, bad.text
        assert bad.json()["ok"] is False
        codes = {item["code"] for item in bad.json()["errors"]}
        assert {"node_type_missing", "deps_dangling"} <= codes
        assert _version(client) == before

        # 不传 body 时校验库里当前这份定义
        stored = client.post(f"/api/workflows/{KEY}/validate")
        assert stored.status_code == 200, stored.text
        assert stored.json()["ok"] is True
        assert _version(client) == before
