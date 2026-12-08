"""组会接口：列表 / 创建 / 详情聚合 / 群聊流。

这一组用例除了「能不能建出组会」，重点锁三件事：
1. 创建走的是 run 的既有校验链 —— 非法角色、非法参数、非法材料都要 400 并带上原因；
2. 「阶段」与「收敛度」是推导出来的、不是存的 —— 改一改节点状态与议题状态，
   列表与详情必须同时跟着变；
3. 群聊流在没有会议时给空结构（不 404），有会议时与既有的
   ``GET /runs/{id}/meetings/{mid}/turns`` 完全一致。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.artifacts.store import write_artifact
from app.db.base import init_db, session_scope
from app.db.models import Gate, Meeting, Node, Run, Workflow
from app.engine.orchestrator import orchestrator
from app.engine.templates import seed_defaults
from app.main import app
from app.meeting import store

IDEA = "组会：讨论一个小团队协作工具的第一版范围"
MEMBERS = ["architect", "ux", "qa"]
STAGE_KEYS = ["idea", "discuss", "proposal", "review", "requirement", "confirm",
              "design", "design_gate", "tasks", "taskgraph", "exec", "delivery"]
NODE_KEYS = ["idea", "discuss", "gate_proposal", "review", "gate_review", "requirement",
             "confirm", "gate_requirement", "design", "gate_design", "tasks", "taskgraph",
             "gate_tasks", "expand_exec", "verify", "delivery"]
TAIL_KEYS = NODE_KEYS[8:]


def _client(monkeypatch) -> TestClient:
    init_db()
    seed_defaults()
    monkeypatch.setattr(orchestrator, "start", lambda run_id: None)     # 不真正开始调度
    return TestClient(app)


def _create(client: TestClient, **extra) -> dict:
    payload = {"idea": IDEA, "members": [{"role_key": key} for key in MEMBERS], **extra}
    response = client.post("/api/group-meetings", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _node(run_id: str, key: str) -> Node:
    with session_scope() as s:
        return s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()


def _set_node(run_id: str, key: str, status: str) -> None:
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == key).one()
        node.status = status


def _decide_gate(run_id: str, node_key: str, status: str) -> None:
    """直接落一条人工门记录（kind 为空），模拟主持人点过了/驳回了。"""
    with session_scope() as s:
        node = s.query(Node).filter(Node.run_id == run_id, Node.node_key == node_key).one()
        s.add(Gate(run_id=run_id, node_id=node.id, status=status, payload_json={},
                   decision_json={}, kind=None))


def _open_meeting(run_id: str, node_key: str = "discuss",
                  protocol: str = "discussion") -> int:
    """在指定节点上开一场会（不跑模型，只造数据）。"""
    node = _node(run_id, node_key)
    _set_node(run_id, node_key, "running")
    meeting_id = store.create_meeting(run_id=run_id, node_id=node.id, node_key=node_key,
                                      protocol=protocol, charter={}, config={})
    store.update_meeting(meeting_id, phase="discussion", round=1)
    store.add_participant(meeting_id, role_key="architect", display_name="架构",
                          mode="participant")
    return meeting_id


def _point(meeting_id: int, index: str, status: str, stances: dict | None = None) -> None:
    store.upsert_decision_point(meeting_id, index, title=f"议题 {index}", status=status,
                                stances_json=stances or {})


def _say(meeting_id: int, text: str = "先做最小闭环。", round_no: int = 1) -> int:
    turn_id = store.add_turn(meeting_id, round=round_no, phase="discussion", speaker_id=None,
                             speaker_name="架构", kind="opening")
    store.finish_turn(turn_id, content=text)
    return turn_id


def _list_item(client: TestClient, run_id: str) -> dict:
    body = client.get("/api/group-meetings", params={"q": "组会", "limit": 100}).json()
    return next(item for item in body["items"] if item["run_id"] == run_id)


# ---------------- A. 列表 ----------------
def test_template_is_seeded(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        items = client.get("/api/workflows").json()["items"]
    row = next(item for item in items if item["template_key"] == "group_meeting")
    assert row["node_count"] == 16


# ---------------- B. 创建 ----------------
def test_create_returns_run_with_full_chain_template(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        body = _create(client, params={"rounds_max": 5, "closure_rule": "all_agreed"})
    assert body["stage"] == "idea"                 # 讨论还没开跑
    assert body["meeting_id"] is None
    run_id = body["run_id"]
    with session_scope() as s:
        run = s.get(Run, run_id)
        template_key = s.get(Workflow, run.workflow_id).template_key
    assert template_key == "group_meeting"
    assert run.config_json["rosters"]["participants"]["role_keys"] == MEMBERS
    with session_scope() as s:
        keys = [row.node_key for row in s.query(Node).filter(Node.run_id == run_id)
                .order_by(Node.order_index.asc()).all()]
    assert keys == NODE_KEYS
    params = _node(run_id, "discuss").config_json["params"]
    assert params["rounds_max"] == 5
    assert params["closure_rule"] == "unanimous"   # all_agreed 归一成模板的取值


def test_create_rejects_bad_roster_with_reasons(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        missing = client.post("/api/group-meetings",
                              json={"idea": IDEA, "members": [{"role_key": "no_such_role"}]})
        # judge 是唯一仍然只坐裁决席、标了会议角色的角色（meeting_roles: []）。
        unsuitable = client.post("/api/group-meetings",
                                 json={"idea": IDEA, "members": [{"role_key": "judge"}]})
    assert missing.status_code == 400
    assert "角色模板不存在：no_such_role" in missing.json()["detail"]
    assert unsuitable.status_code == 400
    assert "不适合参加讨论会议：judge" in unsuitable.json()["detail"]


def test_create_rejects_bad_params_and_materials(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        bad_level = client.post("/api/group-meetings", json={"idea": IDEA, "level": "L9"})
        bad_rule = client.post("/api/group-meetings",
                               json={"idea": IDEA, "params": {"closure_rule": "whatever"}})
        bad_material = client.post("/api/group-meetings", json={
            "idea": IDEA,
            "materials": [{"name": "a/b", "content": "x"}, {"name": "背景", "content": "y"}],
        })
        duplicate = client.post("/api/group-meetings", json={
            "idea": IDEA,
            "materials": [{"name": "背景", "content": "x"}, {"name": "背景", "content": "y"}],
        })
    assert bad_level.status_code == 400
    assert "运行级配置不合法：" in bad_level.json()["detail"]
    assert "未知的自动化等级：L9" in bad_level.json()["detail"]
    assert bad_rule.status_code == 400
    assert "闭合规则只能是" in bad_rule.json()["detail"]
    assert bad_material.status_code == 400
    assert "材料名称不能包含" in bad_material.json()["detail"]
    assert duplicate.status_code == 400
    assert "材料名称重复：背景" in duplicate.json()["detail"]


# ---------------- C. 列表 ----------------
def test_list_shows_stage_points_and_query_filter(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)["run_id"]
        meeting_id = _open_meeting(run_id)
        _point(meeting_id, "D1", "agreed")
        _point(meeting_id, "D2", "open")
        _say(meeting_id)
        item = _list_item(client, run_id)
        hit = client.get("/api/group-meetings", params={"q": "绝不可能命中的词"}).json()
    assert item["stage"] == "discuss"
    assert item["meeting_id"] == meeting_id
    assert item["participants"] == 1
    assert item["turns"] == 1
    assert item["points"] == {"total": 2, "agreed": 1, "open": 1, "deferred": 0}
    assert item["requirement_ready"] is False
    assert hit == {"items": [], "total": 0}


def test_list_handles_many_runs_with_large_meeting_state(monkeypatch) -> None:
    """列表有 20+ 场会议、每场 state_json 很大时也必须 200。

    回归背景：2026-12-07 的运行里，会议列表到 15 场以上时 SQLite 报
    ``unable to open database file``（整实体加载把大 JSON 带进 ORDER BY 结果集）；
    查询改成只取需要的列后，临时存储压力不再随 state_json 增长。
    """
    marker = "批量列表回归：大 state_json"
    with _client(monkeypatch) as client:
        expected: dict[str, int] = {}
        for _ in range(20):
            run_id = _create(client, idea=marker)["run_id"]
            meeting_id = _open_meeting(run_id)
            with session_scope() as s:
                s.get(Meeting, meeting_id).state_json = {"blob": "x" * 120_000}
            expected[run_id] = meeting_id
        response = client.get("/api/group-meetings", params={"q": marker, "limit": 50})
    assert response.status_code == 200, response.text
    items = {item["run_id"]: item for item in response.json()["items"]}
    assert set(items) == set(expected)
    assert all(items[run_id]["meeting_id"] == meeting_id
               for run_id, meeting_id in expected.items())


def test_list_filters_by_status(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)["run_id"]
        with session_scope() as s:
            s.get(Run, run_id).status = "failed"
        failed = client.get("/api/group-meetings", params={"status": "failed",
                                                          "q": "组会"}).json()
    assert [item["run_id"] for item in failed["items"]] == [run_id]


# ---------------- D. 详情 ----------------
def test_detail_lists_all_stages_and_convergence(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client, params={"rounds_max": 5})["run_id"]
        _set_node(run_id, "idea", "done")
        meeting_id = _open_meeting(run_id)
        _point(meeting_id, "D1", "agreed", stances={"1": {"level": 1, "note": ""}})
        _point(meeting_id, "D2", "open", stances={"2": {"level": 5, "note": ""}})
        body = client.get(f"/api/group-meetings/{run_id}").json()

        assert [stage["key"] for stage in body["stages"]] == STAGE_KEYS
        assert [stage["state"] for stage in body["stages"]][:2] == ["done", "active"]
        proposal = next(stage for stage in body["stages"] if stage["key"] == "proposal")
        assert proposal["owner"] == "human"        # 建设方案确认是人工门
        discuss = next(stage for stage in body["stages"] if stage["key"] == "discuss")
        assert discuss["meeting_id"] == meeting_id
        assert discuss["turn_count"] == 0
        assert body["stage"] == "discuss"
        assert body["run"]["template_key"] == "group_meeting"
        assert body["meetings"] == [{"id": meeting_id, "node_key": "discuss",
                                     "protocol": "discussion", "status": "active",
                                     "round": 1}]
        convergence = body["convergence"]
        assert convergence["protocol"] == "discussion"
        assert convergence["round"] == 1
        assert convergence["max_rounds"] == 5
        assert {key: convergence[key] for key in ("total", "agreed", "open")} == {
            "total": 2, "agreed": 1, "open": 1}
        assert convergence["ratio"] == 0.5
        assert convergence["converged"] is False
        assert convergence["stances"]["agree"] == 1
        assert convergence["stances"]["oppose"] == 1

        # 议题全闭合 → 同一份聚合应当给出收敛
        _point(meeting_id, "D2", "agreed")
        again = client.get(f"/api/group-meetings/{run_id}").json()
    assert again["convergence"]["ratio"] == 1.0
    assert again["convergence"]["converged"] is True
    assert again["stages"][1]["points"] == {"total": 2, "agreed": 2, "open": 0,
                                            "deferred": 0}


def test_detail_requirement_moves_stage_to_confirm(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)["run_id"]
        write_artifact(run_id, "requirement", "# 需求规格\n\nR1 收集反馈。",
                       created_by="node", inputs=[], status="approved")
        _set_node(run_id, "requirement", "done")
        body = client.get(f"/api/group-meetings/{run_id}").json()
    assert body["stage"] == "confirm"
    assert body["requirement"]["content"].startswith("# 需求规格")
    assert [item["kind"] for item in body["artifacts"]][-1] == "requirement"
    requirement_stage = next(s for s in body["stages"] if s["key"] == "requirement")
    assert requirement_stage["state"] == "done"


def test_detail_moves_to_design_then_done_after_requirement_gate(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)["run_id"]
        _decide_gate(run_id, "gate_proposal", "approved")
        mid = client.get(f"/api/group-meetings/{run_id}").json()
        _decide_gate(run_id, "gate_review", "approved")
        after_review = client.get(f"/api/group-meetings/{run_id}").json()
        _decide_gate(run_id, "gate_requirement", "approved")
        after_requirement = client.get(f"/api/group-meetings/{run_id}").json()
        for key in TAIL_KEYS:                       # 后端链路跑完（这里直接改状态）
            _set_node(run_id, key, "done")
        body = client.get(f"/api/group-meetings/{run_id}").json()
    assert after_review["stage"] == "requirement"
    assert mid["stage"] == "review"                # 方案已过 → 下一站是评价
    assert after_requirement["stage"] == "design"   # 需求确认通过 → 进入设计规格
    assert body["stage"] == "done"
    gate_keys = {item["node_key"]: item["status"] for item in body["gates"]}
    assert gate_keys["gate_requirement"] == "approved"


def test_detail_404_for_unknown_run(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        response = client.get("/api/group-meetings/no-such-run")
    assert response.status_code == 404


# ---------------- E. 群聊流 ----------------
def test_turns_without_meeting_is_empty_shape(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)["run_id"]
        response = client.get(f"/api/group-meetings/{run_id}/turns")
    assert response.status_code == 200
    assert response.json() == {"meeting_id": None, "status": "", "round": 0, "items": []}


def test_turns_match_existing_meeting_endpoint(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        run_id = _create(client)["run_id"]
        meeting_id = _open_meeting(run_id)
        _say(meeting_id, "先做最小闭环。")
        _say(meeting_id, "同意，范围越小越好。")
        group = client.get(f"/api/group-meetings/{run_id}/turns").json()
        existing = client.get(f"/api/runs/{run_id}/meetings/{meeting_id}/turns").json()
        latest = client.get(f"/api/group-meetings/{run_id}/turns",
                            params={"since_seq": 1}).json()
    assert group["meeting_id"] == meeting_id
    assert group["status"] == "active"
    assert group["round"] == 1
    assert [item["content"] for item in group["items"]] == ["先做最小闭环。",
                                                            "同意，范围越小越好。"]
    # 与既有端点逐字段对得上（组会这边只多一个前端读的 speaker 别名）
    assert [{k: v for k, v in item.items() if k != "speaker"} for item in group["items"]] \
        == existing["items"]
    assert [item["speaker"] for item in group["items"]] == ["架构", "架构"]
    assert [item["seq"] for item in latest["items"]] == [2]


def test_turns_404_for_unknown_run(monkeypatch) -> None:
    with _client(monkeypatch) as client:
        response = client.get("/api/group-meetings/no-such-run/turns")
    assert response.status_code == 404
