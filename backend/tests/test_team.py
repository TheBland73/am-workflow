"""团队配置：角色实例、异构防御体检、运行期模型绑定。

这些用例守的是「换团队配置」这条链上的四个接缝：

- 团队 CRUD 不能留孤儿 assignment，也不能出现两个默认团队；
- 异构策略必须真的把判定节点的模型岔开（否则多模型只是摆设）；
- 同源/单一供应商要被体检报告抓出来（HET-SHARED-MODEL / HET-SINGLE-VENDOR）；
- ``apply`` 写进 run 节点的 ``config_json["team"]`` / ``model_id`` 必须能被
  ``pool.pick_node_model`` 读出来——这是执行期换模型的唯一通路。

模型候选全部来自本文件自己播的种子数据（1~2 个供应商、若干模型），
不依赖真实连接：一切都在 ``enabled`` 开关上做文章。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.db.base import init_db, session_scope
from app.db.models import (
    ModelEntry,
    Node,
    Plan,
    PlanNode,
    ProviderConfig,
    RoleAssignment,
    Run,
    Workflow,
    new_run_id,
)
from app.main import app
from app.models.pool import pool

# 判定家族的两个节点类型：critic / gate 在 catalog 里都属于 judge
JUDGE_TYPE = "agent.review"


def _uniq(prefix: str) -> str:
    return f"{prefix}-{new_run_id()}"


def _reset_providers() -> None:
    """把此前用例播的供应商/模型全部停用：候选集合必须只由本用例决定。"""
    with session_scope() as s:
        s.query(ModelEntry).update({ModelEntry.enabled: False}, synchronize_session=False)
        s.query(ProviderConfig).update(
            {ProviderConfig.enabled: False}, synchronize_session=False
        )


def _seed_provider(name: str, models: list[str], enabled: bool = True) -> list[int]:
    """播一个供应商 + 若干模型，返回 model_id 列表。"""
    with session_scope() as s:
        provider = ProviderConfig(
            name=name,
            protocol="openai_chat",
            base_url="http://127.0.0.1:9/v1",
            enabled=enabled,
        )
        s.add(provider)
        s.flush()
        ids: list[int] = []
        for model_name in models:
            row = ModelEntry(
                provider_id=provider.id,
                model_name=model_name,
                display_name=model_name,
                enabled=True,
            )
            s.add(row)
            s.flush()
            ids.append(row.id)
        return ids


def _seed_plan(nodes: list[tuple[str, str, str]], product: str = "团队配置测试") -> str:
    """播一张计划：nodes 为 (node_uid, name, type_key)。"""
    with session_scope() as s:
        plan = Plan(product_name=product, source_type="text", design_text="占位设计稿")
        s.add(plan)
        s.flush()
        for index, (uid, name, type_key) in enumerate(nodes):
            s.add(
                PlanNode(
                    plan_id=plan.id,
                    node_uid=uid,
                    name=name,
                    type_key=type_key,
                    order_index=index,
                )
            )
        return plan.id


def _create_team(client: TestClient, **extra) -> dict:
    body = {"name": _uniq("team"), "description": "teams fixture", **extra}
    resp = client.post("/api/team/configs", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _judge_assignments(detail: dict) -> list[dict]:
    return [item for item in detail["assignments"] if item["family"] == "judge"]


def _codes(report: dict) -> set[str]:
    return {finding["code"] for finding in report["findings"]}


# ---------------------------------------------------------------- 团队 CRUD
def test_team_crud_and_default_flag() -> None:
    init_db()
    with TestClient(app) as client:
        first = _create_team(client, is_default=True, strategy="vendor-diverse")
        assert first["name"]
        assert first["strategy"] == "vendor-diverse"
        assert first["is_default"] is True
        assert first["assignments"] == []
        assert first["assignment_count"] == 0

        # 再建一个默认团队：老团队必须被摘掉默认标记，默认只允许一个
        second = _create_team(client, is_default=True)
        assert second["is_default"] is True
        assert client.get(f"/api/team/configs/{first['id']}").json()["is_default"] is False

        patched = client.patch(
            f"/api/team/configs/{second['id']}",
            json={"name": "renamed team", "strategy": "homogeneous", "description": "改过"},
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert body["name"] == "renamed team"
        assert body["strategy"] == "homogeneous"
        assert body["description"] == "改过"

        # 非法策略要 400，而不是悄悄落回默认值
        bad = client.patch(f"/api/team/configs/{second['id']}", json={"strategy": "wild"})
        assert bad.status_code == 400

        listing = client.get("/api/team/configs").json()["items"]
        assert any(item["id"] == second["id"] for item in listing)

        assert client.delete(f"/api/team/configs/{second['id']}").status_code == 204
        assert client.get(f"/api/team/configs/{second['id']}").status_code == 404
        with session_scope() as s:
            assert (
                s.query(RoleAssignment).filter(RoleAssignment.team_id == second["id"]).count() == 0
            )


def test_binding_a_team_to_a_plan_releases_the_previous_one() -> None:
    """一个计划只挂一个团队：绑定是互斥的，不该出现两个 plan_id 相同的团队。"""
    init_db()
    plan_id = _seed_plan([("N1", "impl", "agent.task")])
    with TestClient(app) as client:
        first = _create_team(client, plan_id=plan_id)
        second = _create_team(client)
        assert client.get(f"/api/team/configs/{first['id']}").json()["plan_id"] == plan_id

        resp = client.patch(f"/api/team/configs/{second['id']}", json={"plan_id": plan_id})
        assert resp.status_code == 200, resp.text
        assert resp.json()["plan_id"] == plan_id
        # 旧团队被摘掉：同计划下只剩一个绑定
        assert client.get(f"/api/team/configs/{first['id']}").json()["plan_id"] is None

        bound = [
            item
            for item in client.get("/api/team/configs").json()["items"]
            if item["plan_id"] == plan_id
        ]
        assert [item["id"] for item in bound] == [second["id"]]

        # 解绑只影响自己
        client.patch(f"/api/team/configs/{second['id']}", json={"plan_id": None})
        assert client.get(f"/api/team/configs/{second['id']}").json()["plan_id"] is None


def test_candidates_only_enabled() -> None:
    init_db()
    _reset_providers()
    live = _seed_provider(_uniq("cand-live"), ["cand-a", "cand-b"])
    dead = _seed_provider(_uniq("cand-dead"), ["cand-c"], enabled=False)
    with TestClient(app) as client:
        items = client.get("/api/team/candidates").json()["items"]
    ids = {item["model_id"] for item in items}
    assert ids == set(live)
    assert not (set(dead) & ids)
    sample = next(item for item in items if item["model_id"] == live[0])
    assert sample["protocol"] == "openai_chat"
    assert sample["provider_name"].startswith("cand-live")
    assert sample["model_name"] == "cand-a"


# ---------------------------------------------------------------- 实例化
def test_instantiate_heterogeneous_separates_judges() -> None:
    init_db()
    _reset_providers()
    _seed_provider(_uniq("het-alpha"), ["alpha-1", "alpha-2"])
    _seed_provider(_uniq("het-beta"), ["beta-1", "beta-2"])
    plan_id = _seed_plan(
        [
            ("N1", "实现位", "agent.task"),
            ("N2", "评审位", JUDGE_TYPE),
            ("N3", "复核位", JUDGE_TYPE),
            ("N4", "验证位", "verify.command"),
        ]
    )
    with TestClient(app) as client:
        team = _create_team(client)
        resp = client.post(
            f"/api/team/configs/{team['id']}/instantiate",
            json={"plan_id": plan_id},
        )
        assert resp.status_code == 200, resp.text
        result = resp.json()
        assert result["created"] == 4
        assert len(result["items"]) == 4

        detail = client.get(f"/api/team/configs/{team['id']}").json()
        judges = _judge_assignments(detail)
        assert len(judges) == 3
        judge_models = [item["model_id"] for item in judges]
        assert all(model_id is not None for model_id in judge_models)
        # 异构的核心承诺：判定节点之间不共享模型
        assert len(set(judge_models)) == len(judge_models)

        # 判定家族资源收紧、执行家族放宽
        judge = judges[0]
        assert (judge["concurrency"], judge["timeout_s"], judge["temperature"]) == (1, 1200, 0.2)
        dev = next(item for item in detail["assignments"] if item["family"] == "exec")
        assert (dev["concurrency"], dev["timeout_s"], dev["temperature"]) == (2, 900, 0.4)

        report = client.get(f"/api/team/configs/{team['id']}/heterogeneity").json()
        assert report["judge_nodes"] == 3
        assert "HET-SHARED-MODEL" not in _codes(report)
        assert report["distinct_providers"] >= 2
        assert report["ok"] is True
        assert report["score"] > 0

        # 再实例化但不覆盖：什么都不该动
        again = client.post(
            f"/api/team/configs/{team['id']}/instantiate",
            json={"plan_id": plan_id},
        ).json()
        assert again["created"] == 0 and again["updated"] == 0


def test_instantiate_homogeneous_flags_shared_model() -> None:
    init_db()
    _reset_providers()
    _seed_provider(_uniq("homo-alpha"), ["homo-1", "homo-2"])
    _seed_provider(_uniq("homo-beta"), ["homo-3"])
    plan_id = _seed_plan(
        [
            ("N1", "实现位", "agent.task"),
            ("N2", "评审位", JUDGE_TYPE),
            ("N3", "验证位", "verify.command"),
        ]
    )
    with TestClient(app) as client:
        team = _create_team(client, strategy="homogeneous")
        client.post(f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": plan_id})
        report = client.get(f"/api/team/configs/{team['id']}/heterogeneity").json()
        assert report["judge_nodes"] == 2
        assert report["distinct_models"] == 1
        assert "HET-SHARED-MODEL" in _codes(report)
        assert report["ok"] is False


def test_single_vendor_judges_warn() -> None:
    init_db()
    _reset_providers()
    only = _seed_provider(_uniq("solo-vendor"), ["solo-1", "solo-2", "solo-3"])
    plan_id = _seed_plan(
        [
            ("N1", "评审位", JUDGE_TYPE),
            ("N2", "验证位", "verify.command"),
        ]
    )
    with TestClient(app) as client:
        team = _create_team(client)
        client.post(f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": plan_id})
        detail = client.get(f"/api/team/configs/{team['id']}").json()
        assert {item["model_id"] for item in _judge_assignments(detail)} <= set(only)
        report = client.get(f"/api/team/configs/{team['id']}/heterogeneity").json()
        assert report["distinct_providers"] == 1
        assert "HET-SINGLE-VENDOR" in _codes(report)
        # 单一供应商只是告警，不是错误
        assert report["ok"] is True


def test_assignments_upsert_and_delete() -> None:
    init_db()
    _reset_providers()
    model_ids = _seed_provider(_uniq("manual"), ["manual-1", "manual-2"])
    plan_id = _seed_plan([("N1", "实现位", "agent.task")])
    with TestClient(app) as client:
        team = _create_team(client, plan_id=plan_id)
        client.post(f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": plan_id})

        resp = client.put(
            f"/api/team/configs/{team['id']}/assignments",
            json={
                "items": [
                    {
                        "node_uid": "N1",
                        "model_id": model_ids[1],
                        "concurrency": 3,
                        "timeout_s": 600,
                        "temperature": 0.7,
                        "tags_json": ["手工"],
                        "notes": "手工绑定",
                    }
                ]
            },
        )
        assert resp.status_code == 200, resp.text
        item = resp.json()["items"][0]
        assert item["model_id"] == model_ids[1]
        assert item["model_name"] == "manual-2"
        assert item["concurrency"] == 3
        assert item["tags_json"] == ["手工"]

        bad = client.put(
            f"/api/team/configs/{team['id']}/assignments",
            json={"items": [{"node_uid": "N1", "model_id": 10**7}]},
        )
        assert bad.status_code == 400

        assert (
            client.delete(
                f"/api/team/configs/{team['id']}/assignments/{item['id']}"
            ).status_code
            == 204
        )
        assert client.get(f"/api/team/configs/{team['id']}").json()["assignments"] == []


# ---------------------------------------------------------------- 落地到运行
def _seed_run_with_nodes(plan_id: str) -> str:
    """建一条运行：dev 节点按 node_uid 命中，评审节点走角色回退匹配。"""
    from app.engine.templates import seed_defaults

    seed_defaults()
    run_id = new_run_id()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="团队配置落地"))
        s.flush()  # 先落 runs 行，node 的 FK 才不会撞在同一个 flush 里
        dev = Node(
            run_id=run_id,
            node_key="N1",
            type="AGENT",
            name="实现位",
            phase="execution",
            config_json={"node_uid": "N1"},
        )
        review = Node(
            run_id=run_id,
            node_key="review",
            type="REVIEW",
            name="评审位",
            phase="review",
            config_json={"role": "critic"},
        )
        s.add_all([dev, review])
        return run_id


def test_apply_binds_models_into_run_nodes() -> None:
    init_db()
    _reset_providers()
    _seed_provider(_uniq("apply-alpha"), ["apply-1", "apply-2"])
    _seed_provider(_uniq("apply-beta"), ["apply-3"])
    plan_id = _seed_plan(
        [
            ("N1", "实现位", "agent.task"),
            ("N2", "评审位", JUDGE_TYPE),
        ]
    )
    run_id = _seed_run_with_nodes(plan_id)
    with TestClient(app) as client:
        team = _create_team(client, plan_id=plan_id)
        client.post(f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": plan_id})
        detail = client.get(f"/api/team/configs/{team['id']}").json()
        by_uid = {item["node_uid"]: item for item in detail["assignments"]}

        resp = client.post(
            f"/api/team/configs/{team['id']}/apply",
            json={"run_id": run_id},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["target"] == "run"
        assert body["applied"] == 2

    with session_scope() as s:
        dev_config = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "N1").one().config_json
        rev_config = s.query(Node).filter(Node.run_id == run_id, Node.node_key == "review").one().config_json
    assert dev_config["team"]["model_id"] == by_uid["N1"]["model_id"]
    assert dev_config["model_id"] == by_uid["N1"]["model_id"]
    assert dev_config["team"]["team_id"]
    assert rev_config["team"]["model_id"] == by_uid["N2"]["model_id"]

    # 运行期真正读的是配置里的绑定：pick_node_model 必须照着它取模型
    picked = pool.pick_node_model(dev_config, "dev")
    assert picked is not None and picked.id == by_uid["N1"]["model_id"]
    # 模型被删/停用只当「没配」，回落到角色绑定，绝不抛错
    fallback = pool.pick_node_model({"team": {"model_id": 10**7}}, "dev")
    assert fallback is None or fallback.id != 10**7


def test_apply_to_plan_and_errors() -> None:
    init_db()
    plan_id = _seed_plan([("N1", "实现位", "agent.task")])
    with TestClient(app) as client:
        team = _create_team(client)
        client.post(f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": plan_id})

        applied = client.post(
            f"/api/team/configs/{team['id']}/apply", json={"plan_id": plan_id}
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["target"] == "plan"
        assert applied.json()["applied"] == 1

        assert client.post(f"/api/team/configs/{team['id']}/apply", json={}).status_code == 400
        assert (
            client.post(
                f"/api/team/configs/{team['id']}/apply", json={"run_id": "nope"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/team/configs/nope/apply", json={"plan_id": plan_id}
            ).status_code
            == 404
        )
        assert client.get("/api/team/configs/nope").status_code == 404

        unknown_plan = client.post(
            f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": "nope"}
        )
        assert unknown_plan.status_code == 404
        assert (
            client.post(
                f"/api/team/configs/{team['id']}/instantiate",
                json={"plan_id": plan_id, "strategy": "wild"},
            ).status_code
            == 400
        )

# ---------------------------------------------------------------- 计划级配置
def test_plan_team_is_created_on_demand_and_reused() -> None:
    """面板打开即可用：GET /team/plan/{id} 就地建配置，再打开还是同一份。"""
    init_db()
    plan_id = _seed_plan([("N1", "impl", "agent.task"), ("N2", "judge", JUDGE_TYPE)])
    with TestClient(app) as client:
        first = client.get(f"/api/team/plan/{plan_id}")
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["plan_id"] == plan_id
        assert body["assignments"] == []
        assert body["heterogeneity"]["judge_nodes"] == 0

        again = client.get(f"/api/team/plan/{plan_id}").json()
        assert again["id"] == body["id"]

        # 同计划只允许一份配置：再查不会长出第二份
        bound = [
            item
            for item in client.get("/api/team/configs").json()["items"]
            if item["plan_id"] == plan_id
        ]
        assert len(bound) == 1


def test_defaults_inherit_and_pinned_survives_restrategize() -> None:
    """四层继承：族默认铺行，手工覆盖钉住，改默认不冲掉人的决定。"""
    init_db()
    _reset_providers()
    alpha = _seed_provider(_uniq("def-alpha"), ["def-a1", "def-a2"])[0]
    beta = _seed_provider(_uniq("def-beta"), ["def-b1", "def-b2"])[0]
    plan_id = _seed_plan(
        [
            ("N1", "impl", "agent.task"),
            ("N2", "judge-1", JUDGE_TYPE),
            ("N3", "judge-2", JUDGE_TYPE),
        ]
    )
    with TestClient(app) as client:
        team = client.get(f"/api/team/plan/{plan_id}").json()
        tid = team["id"]

        # 族默认：判定族用 alpha，执行族用 beta
        resp = client.put(
            f"/api/team/configs/{tid}/family-defaults",
            json={"items": {"judge": {"model_id": alpha}, "exec": {"model_id": beta}}},
        )
        assert resp.status_code == 200, resp.text

        client.post(f"/api/team/configs/{tid}/instantiate", json={"plan_id": plan_id})
        detail = client.get(f"/api/team/configs/{tid}").json()
        by_uid = {item["node_uid"]: item for item in detail["assignments"]}
        assert by_uid["N2"]["model_id"] == alpha
        assert by_uid["N3"]["model_id"] == alpha
        assert by_uid["N1"]["model_id"] == beta

        # 手工把 N2 改到 beta：必须钉住
        client.put(
            f"/api/team/configs/{tid}/assignments",
            json={"items": [{"node_uid": "N2", "model_id": beta}]},
        )

        # 换计划默认模型并重排：N2 保持手工值，其它行跟着族默认走
        client.patch(f"/api/team/configs/{tid}", json={"default_model_id": beta})
        client.post(
            f"/api/team/configs/{tid}/instantiate",
            json={"plan_id": plan_id, "strategy": "homogeneous", "overwrite": True},
        )
        detail = client.get(f"/api/team/configs/{tid}").json()
        by_uid = {item["node_uid"]: item for item in detail["assignments"]}
        assert by_uid["N2"]["model_id"] == beta
        assert by_uid["N2"]["pinned"] is True
        assert by_uid["N3"]["model_id"] == alpha  # 未被钉住，仍按族默认
        assert by_uid["N1"]["model_id"] == beta


def test_copy_from_copies_policy_and_overrides_only() -> None:
    """跨计划复用：策略/默认全量复制，节点只复制钉住的覆盖。"""
    init_db()
    _reset_providers()
    alpha = _seed_provider(_uniq("cp-alpha"), ["cp-a1", "cp-a2"])[0]
    beta = _seed_provider(_uniq("cp-beta"), ["cp-b1", "cp-b2"])[0]
    src_plan = _seed_plan([("N1", "impl", "agent.task"), ("N2", "judge", JUDGE_TYPE)])
    dst_plan = _seed_plan([("N1", "impl", "agent.task"), ("N2", "judge", JUDGE_TYPE)])
    with TestClient(app) as client:
        src = client.get(f"/api/team/plan/{src_plan}").json()
        dst = client.get(f"/api/team/plan/{dst_plan}").json()
        client.patch(
            f"/api/team/configs/{src['id']}",
            json={"strategy": "vendor-diverse", "default_model_id": alpha},
        )
        client.post(f"/api/team/configs/{src['id']}/instantiate", json={"plan_id": src_plan})
        client.put(
            f"/api/team/configs/{src['id']}/assignments",
            json={"items": [{"node_uid": "N1", "model_id": beta, "temperature": 0.9}]},
        )

        resp = client.post(
            f"/api/team/configs/{dst['id']}/copy-from", json={"source_team_id": src["id"]}
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["strategy"] == "vendor-diverse"
        assert body["default_model_id"] == alpha
        by_uid = {item["node_uid"]: item for item in body["assignments"]}
        # 覆盖被复制，非覆盖行按目标策略重铺
        assert by_uid["N1"]["model_id"] == beta
        assert by_uid["N1"]["temperature"] == 0.9
        assert by_uid["N2"]["pinned"] is False
        assert body["copied"] == 1


def test_summaries_report_one_row_per_plan() -> None:
    init_db()
    _reset_providers()
    _seed_provider(_uniq("sum-alpha"), ["sum-a1", "sum-a2"])
    plan_id = _seed_plan([("N1", "impl", "agent.task"), ("N2", "judge", JUDGE_TYPE)])
    with TestClient(app) as client:
        team = client.get(f"/api/team/plan/{plan_id}").json()
        client.post(f"/api/team/configs/{team['id']}/instantiate", json={"plan_id": plan_id})
        items = client.get(f"/api/team/summaries?plan_ids={plan_id}").json()["items"]
        assert len(items) == 1
        row = items[0]
        assert row["plan_id"] == plan_id
        assert row["judge_nodes"] == 1
        assert row["assignment_count"] == 2
        assert 0 <= row["score"] <= 100

def test_apply_snapshot_inherits_plan_default_for_unassigned_nodes() -> None:
    """运行期落地：没有对应分配行的节点也要按计划默认写入快照。"""
    init_db()
    _reset_providers()
    model_id = _seed_provider(_uniq("snap-alpha"), ["snap-a1"])[0]
    plan_id = _seed_plan([("N1", "impl", "agent.task")])
    with TestClient(app) as client:
        team = client.get(f"/api/team/plan/{plan_id}").json()
        client.patch(f"/api/team/configs/{team['id']}", json={"default_model_id": model_id})

        with session_scope() as s:
            flow = Workflow(name=_uniq("snap-flow"), template_key=_uniq("snap-flow"), definition_json={})
            s.add(flow)
            s.flush()
            run = Run(
                id=new_run_id(),
                workflow_id=flow.id,
                status="running",
                current_phase="execution",
                idea_text="snapshot fixture",
            )
            s.add(run)
            s.flush()
            run_id = run.id
            s.add(
                Node(
                    run_id=run_id,
                    node_key="review",
                    type="AGENT",
                    name="Review",
                    phase="execution",
                    status="pending",
                    config_json={"type_key": "agent.review", "role_key": "senior_qa"},
                )
            )

        resp = client.post(
            f"/api/team/configs/{team['id']}/apply", json={"run_id": run_id, "plan_id": plan_id}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["applied"] == 1

        with session_scope() as s:
            node = s.query(Node).filter(Node.run_id == run_id).one()
            config = dict(node.config_json or {})
            assert config["model_id"] == model_id
            assert config["team"]["model_id"] == model_id
            # 没有逐节点行时标记为 inherited，审计能看出这条是继承来的
            assert config["team"]["source"] in {"inherited", "policy"}
