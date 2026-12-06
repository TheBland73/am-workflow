"""角色层：目录不变量、挂载校验、运行时收口、分发接入。

这一层的价值是「节点是位置，任务集是输入」，所以用例集中在四条：

1. 目录完整：每个角色都被声明、都有处理器、角色与类型双向对得上；
2. 挂载：strict 缺槽要拦、advisory 只报、forbidden 挂任务要算问题；
3. 运行时：通过→结果字典、不通过→非 fatal 失败（交给重试→升级人工）、
   REVIEW+block→返工字典（走评审回流），且每条结论都留下证据；
4. 分发：`executor_key="role"` 的类型必须真的进角色层，而不是落到「未知原语」。
"""
from __future__ import annotations

import pytest

from app.db.base import init_db, session_scope
from app.db.models import Run, Workflow, new_run_id
from app.engine.node_types import seed_builtin_types
from app.engine.node_types.catalog import BUILTIN_TYPES
from app.engine.node_types.dispatch import dispatch
from app.engine.roles import catalog as role_catalog
from app.engine.roles import mounts, runtime, support
from app.engine.roles.handlers import LOAD_ERRORS, REGISTRY
from app.engine.roles.spec import (
    CRITERIA,
    FAMILIES,
    VERDICTS,
    RoleContext,
    RoleError,
    RoleResult,
    RoleSpec,
    TaskSlot,
)
from app.engine.runners import NodeContext, NodeFailure

ROLE_KEYS = [spec.role_key for spec in role_catalog.ROLE_SPECS]


@pytest.fixture(autouse=True)
def _seeded():
    init_db()
    seed_builtin_types()
    yield


def _ctx(**over) -> NodeContext:
    base = dict(
        run_id="run-roles",
        node_id=1,
        node_key="n1",
        type="AGENT",
        name="节点",
        phase="design",
        config={},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )
    base.update(over)
    return NodeContext(**base)


def _make_run() -> tuple[str, int]:
    """建一个真实 run + 节点：证据与事件都要落到合法的 run/node 上。"""
    from app.db.models import Node
    from app.engine.templates import seed_defaults

    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one()
        run_id = new_run_id()
        s.add(Run(id=run_id, workflow_id=wf.id, status="running", idea_text="角色层测试"))
        s.flush()
        node = Node(
            run_id=run_id,
            node_key="n1",
            type="AGENT",
            name="节点",
            phase="design",
            status="running",
            deps_json=[],
            config_json={},
            order_index=0,
            wave=0,
        )
        s.add(node)
        s.flush()
        node_id = node.id
    return run_id, node_id


# ---------------- 目录不变量 ----------------

def test_every_role_is_declared_once():
    assert len(ROLE_KEYS) == len(set(ROLE_KEYS)), "role_key 重复"
    assert len(ROLE_KEYS) >= 50, f"角色太少：{len(ROLE_KEYS)}"


def test_role_family_and_criteria_are_known():
    for spec in role_catalog.ROLE_SPECS:
        assert spec.family in FAMILIES, f"{spec.role_key} 家族未声明：{spec.family}"
        assert spec.criteria in CRITERIA, f"{spec.role_key} 判据未声明：{spec.criteria}"
        assert spec.mount_policy in ("strict", "advisory", "forbidden")
        assert spec.name and spec.description and spec.when and spec.logic


def test_every_role_has_a_handler():
    assert LOAD_ERRORS == {}, f"处理器模块导入失败：{LOAD_ERRORS}"
    missing = [key for key in ROLE_KEYS if key not in REGISTRY]
    assert missing == [], f"这些角色没有处理器：{missing}"
    for key in ROLE_KEYS:
        assert callable(REGISTRY[key])


def test_role_and_type_registry_agree():
    """类型能不能落到角色，角色声明的类型存不存在——两个方向都要对得上。"""
    known_types = {item["type_key"]: item for item in BUILTIN_TYPES}
    for spec in role_catalog.ROLE_SPECS:
        assert spec.node_type in known_types, f"{spec.role_key} 的类型未注册：{spec.node_type}"
        assert role_catalog.role_for_type_key(spec.node_type) in role_catalog.ROLES


def test_role_types_use_the_role_executor():
    """声明为「角色类型」的节点必须走 role 原语，否则角色声明形同摆设。

    注意：既有类型（agent.task / verify.command …）也映射到角色，但它们保留
    prompt / command 原语——角色只是给它们补了"谁在做、凭什么判"的语义，
    不改变执行方式，否则旧模板会全线改道。
    """
    known = {item["type_key"]: item for item in BUILTIN_TYPES}
    role_types = [item for item in BUILTIN_TYPES if item["executor_key"] == "role"]
    assert len(role_types) >= 15, f"角色类型太少：{len(role_types)}"
    for item in role_types:
        assert item["type_key"] in role_catalog._TYPE_ROLE, item["type_key"]
        assert any(f["key"] == "role_key" for f in item["config"]), item["type_key"]
        default = next(f for f in item["config"] if f["key"] == "role_key")["default"]
        assert default in role_catalog.ROLES, f"{item['type_key']} 默认角色不存在：{default}"
        assert role_catalog.role_for_type_key(item["type_key"]) == default

    # 每个角色声明的类型都必须已注册（否则节点永远落不了地）
    for spec in role_catalog.ROLE_SPECS:
        assert spec.node_type in known, f"{spec.role_key} 的类型未注册：{spec.node_type}"


# ---------------- 挂载 ----------------

def test_resolve_role_prefers_explicit_config():
    ctx = _ctx(type="AGENT", type_key="agent.task", config={"role_key": "senior-qa"})
    assert mounts.resolve_role(ctx).role_key == "senior_qa"


def test_resolve_role_falls_back_to_type_then_legacy():
    assert mounts.resolve_role(_ctx(type_key="gate.verify")).role_key == "verify"
    assert mounts.resolve_role(_ctx(type="VERIFY")).role_key == "gate"
    assert mounts.resolve_role(_ctx(type="")).role_key == role_catalog.DEFAULT_ROLE


def test_resolve_role_rejects_unknown_role():
    with pytest.raises(RoleError) as exc:
        mounts.resolve_role(_ctx(config={"role_key": "不存在的角色"}))
    assert "未知角色" in exc.value.message


def _spec(**over) -> RoleSpec:
    base = dict(
        role_key="t_probe",
        name="探针",
        family="judge",
        node_type="gate.verify",
        kind="exec",
        task_slots=(
            TaskSlot("checks", "待验任务", required=True, multiple=True, role_keys=("dev",)),
            TaskSlot("report", "报告", required=False, multiple=False),
        ),
    )
    base.update(over)
    return RoleSpec(**base)


def test_build_slots_assigns_and_uses_catch_all_slot():
    """没声明 role_keys 的槽是兜底槽：任务归不到专用槽时进这里，不算错误。"""
    spec = _spec()
    tasks = [{"task_uid": "T1", "role_key": "dev"}, {"task_uid": "T2", "role_key": "pm"}]
    slots, issues = mounts.build_slots(spec, tasks)
    assert [t["task_uid"] for t in slots["checks"]] == ["T1"]
    assert [t["task_uid"] for t in slots["report"]] == ["T2"]
    assert issues == []


def test_build_slots_reports_unmatched_without_catch_all():
    """没有兜底槽时，归不了位的任务必须暴露，而不是悄悄丢掉。"""
    spec = _spec(task_slots=(TaskSlot("checks", "待验任务", required=True, role_keys=("dev",)),))
    _, issues = mounts.build_slots(spec, [{"task_uid": "T2", "role_key": "pm"}])
    unmatched = [item for item in issues if item["code"] == "slot_unmatched"]
    assert unmatched and unmatched[0]["severity"] == "warning"  # 报，不拦
    # 这里的 blocking 只来自"必需槽为空"，与归不到位无关
    assert [item["code"] for item in mounts.blocking_issues(issues)] == ["slot_empty"]


def test_build_slots_blocks_empty_required_and_overfilled_single():
    empty_spec = _spec()
    _, issues = mounts.build_slots(empty_spec, [])
    assert any(item["code"] == "slot_empty" and item["severity"] == "blocking" for item in issues)

    over_spec = _spec(task_slots=(TaskSlot("report", "报告", multiple=False),))
    _, issues = mounts.build_slots(
        over_spec, [{"task_uid": "T1"}, {"task_uid": "T2"}]
    )
    assert any(item["code"] == "slot_multi" and item["severity"] == "blocking" for item in issues)


def test_enforce_only_blocks_strict_roles():
    spec = _spec(mount_policy="strict")
    _, issues = mounts.build_slots(spec, [])
    with pytest.raises(RoleError) as exc:
        mounts.enforce(spec, issues)
    assert "挂载不合法" in exc.value.message

    # 同一个缺槽在 advisory 下不许拦：允许「先摆位置、任务后补」
    mounts.enforce(_spec(mount_policy="advisory"), issues)


def test_forbidden_role_flags_mounted_tasks():
    spec = _spec(mount_policy="forbidden")
    slots, issues = mounts.build_slots(spec, [{"task_uid": "T9", "role_key": "dev"}])
    assert slots["tasks"]
    assert issues[0]["code"] == "mount_forbidden"
    assert issues[0]["severity"] == "blocking"


def test_task_set_view_shape():
    spec = _spec()
    tasks = [{"task_uid": "T1", "role_key": "dev"}]
    _, issues = mounts.build_slots(spec, tasks)
    view = mounts.task_set_view(spec, tasks, issues)
    assert view["role"]["role_key"] == "t_probe"
    assert view["task_count"] == 1
    assert [item["slot"]["slot_key"] for item in view["slots"]] == ["checks", "report"]
    assert view["slots"][0]["filled"] is True
    assert view["blocking"] == len(mounts.blocking_issues(issues))


# ---------------- 运行时收口 ----------------

def _patch_registry(monkeypatch, role_key: str, handler) -> None:
    monkeypatch.setattr(runtime, "handler_map", lambda: {role_key: handler})


@pytest.mark.asyncio
async def test_runtime_pass_returns_payload_with_evidence(monkeypatch):
    run_id, node_id = _make_run()

    async def fake(rc: RoleContext) -> RoleResult:
        rc.metric("checks", 3)
        return RoleResult(summary="全部通过", evidences={"log": "ok"})

    _patch_registry(monkeypatch, "pass", fake)
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": "pass"})
    out = await runtime.run(ctx)

    assert out["verdict"] == "pass"
    assert out["role"] == "pass"
    assert out["evidence_fingerprint"]
    assert out["metrics"]["checks"] == 3


@pytest.mark.asyncio
async def test_runtime_failure_is_retryable_not_fatal(monkeypatch):
    run_id, node_id = _make_run()

    async def fake(rc: RoleContext) -> RoleResult:
        return RoleResult(verdict="fail", summary="缺验收标准", blocking=2, targets=["T1"])

    _patch_registry(monkeypatch, "pass", fake)
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": "pass"})
    with pytest.raises(NodeFailure) as exc:
        await runtime.run(ctx)

    assert exc.value.fatal is False, "不通过应当可重试，重试用尽由编排器升级人工"
    assert "缺验收标准" in str(exc.value)
    assert "T1" in str(exc.value)


@pytest.mark.asyncio
async def test_runtime_review_block_returns_rework_payload(monkeypatch):
    """REVIEW 节点的 block 不能抛错，必须把 targets 交回编排器做返工。"""
    run_id, node_id = _make_run()

    async def fake(rc: RoleContext) -> RoleResult:
        return RoleResult(verdict="block", summary="实现与设计不符", targets=["T7"])

    _patch_registry(monkeypatch, "pass", fake)
    ctx = _ctx(run_id=run_id, node_id=node_id, type="REVIEW", config={"role_key": "pass"})
    out = await runtime.run(ctx)

    assert out["verdict"] == "block"
    assert out["targets"] == ["T7"]


@pytest.mark.asyncio
async def test_runtime_unknown_role_is_fatal():
    ctx = _ctx(config={"role_key": "不存在"})
    with pytest.raises(NodeFailure) as exc:
        await runtime.run(ctx)
    assert exc.value.fatal is True


@pytest.mark.asyncio
async def test_runtime_human_role_refuses_to_auto_pass():
    run_id, node_id = _make_run()
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": "human_gate"})
    with pytest.raises(NodeFailure) as exc:
        await runtime.run(ctx)
    assert exc.value.fatal is True
    assert "人工" in str(exc.value)


@pytest.mark.asyncio
async def test_runtime_strict_mount_blocks_before_handler(monkeypatch):
    """strict 角色挂载不合法时，处理器一次都不许被调用。"""
    run_id, node_id = _make_run()
    calls: list[str] = []

    async def fake(rc: RoleContext) -> RoleResult:
        calls.append("ran")
        return RoleResult(summary="不该跑到这里")

    _patch_registry(monkeypatch, "pass", fake)
    # 找一个 strict、带必需槽、且任务来自挂载的角色（task_scope="run" 的判定角色不做槽校验）
    spec = next(
        s for s in role_catalog.ROLE_SPECS
        if s.mount_policy == "strict" and s.task_scope == "mounted"
        and any(slot.required for slot in s.task_slots)
    )
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": spec.role_key})
    with pytest.raises(NodeFailure):
        await runtime.run(ctx)
    assert calls == []


# ---------------- 分发接入 ----------------

@pytest.mark.asyncio
async def test_dispatch_routes_role_types_to_role_runtime(monkeypatch):
    seen: list[str] = []

    async def fake_run(ctx):
        seen.append(ctx.node_key)
        return {"summary": "角色层已执行"}

    monkeypatch.setattr(runtime, "run", fake_run)

    out = await dispatch(_ctx(type_key="gate.verify"))
    assert seen == ["n1"]
    assert out["summary"] == "角色层已执行"


@pytest.mark.asyncio
async def test_dispatch_keeps_legacy_noop_untouched():
    """加了 role 原语后，旧 PASS 的固定文案不许变（中文化后为「输入已记录」）。"""
    assert await dispatch(_ctx(type="PASS")) == {"summary": "输入已记录"}


# ---------------- 处理器冒烟 ----------------

@pytest.mark.asyncio
@pytest.mark.parametrize("role_key", ["pass", "start", "end", "trace", "integration_manager"])
async def test_simple_roles_return_valid_result(role_key: str):
    """这些角色不依赖模型：直接跑，只校验结论形态合法。"""
    run_id, node_id = _make_run()
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": role_key})
    result = await REGISTRY[role_key](mounts.build_context(ctx, mounts.resolve_role(ctx)))

    assert isinstance(result, RoleResult)
    assert result.verdict in VERDICTS
    assert result.summary, f"{role_key} 必须给出结论说明"


@pytest.mark.asyncio
async def test_evidence_is_persisted_with_slot_summary():
    run_id, node_id = _make_run()
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": "trace"})
    await runtime.run(ctx)

    names = [item["name"] for item in support.list_evidence(run_id)]
    assert any(name.startswith("trace-n1") for name in names), names


# ---------------- API ----------------

def test_roles_api_exposes_catalog_and_detail():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        catalog = client.get("/api/roles").json()
        assert catalog["count"] == len(ROLE_KEYS)
        assert {item["key"] for item in catalog["families"]} == set(FAMILIES)
        assert all(item["roles"] for item in catalog["families"])

        detail = client.get("/api/roles/senior-qa")
        assert detail.status_code == 200, detail.text
        assert detail.json()["role_key"] == "senior_qa"
        assert detail.json()["criteria"]

        assert client.get("/api/roles/不存在").status_code == 404


def test_node_type_detail_renders_role_config():
    """角色类型在类型接口里必须能看到可切换的 role_key。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        item = client.get("/api/node-types/gate.verify").json()
        assert item["executor_key"] == "role"
        keys = [f["key"] for f in item["config"]]
        assert "role_key" in keys, keys


def test_plan_node_dict_carries_role():
    """计划画布读的是 node_dict：它必须能直接拿到角色，而不是再查一次目录。"""
    from app.engine.plan_nodes import role_key_for

    assert role_key_for("gate.verify") == "verify"
    assert role_key_for("agent.task") == "dev"
    assert role_key_for("") == role_catalog.DEFAULT_ROLE


def _plan() -> tuple[str, str]:
    """一个计划 + 一个带两条任务的节点。"""
    import uuid

    from app.db.models import Plan, PlanTask
    from app.engine import plan_nodes

    plan_id = f"pr{uuid.uuid4().hex[:10]}"
    with session_scope() as s:
        s.add(
            Plan(
                id=plan_id,
                product_name="角色测试",
                source_type="design_text",
                design_text="# 设计\n\n## 1 解析\n",
                sections_json=[],
                status="editing",
            )
        )
        s.flush()
        node = plan_nodes.create_node(s, plan_id, name="校验位", type_key="gate.verify")
        for index, uid in enumerate(("T1", "T2")):
            s.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=uid,
                    title=f"任务 {uid}",
                    description="",
                    deps_json=[],
                    design_section="1 解析",
                    acceptance_json=[],
                    role_key="dev",
                    node_key="dev",
                    effort="M",
                    priority="P1",
                    order_index=index,
                    node_uid=node.node_uid,
                )
            )
        s.flush()
        return plan_id, node.node_uid


def test_judge_roles_read_the_whole_run_instead_of_their_own_mount():
    """判定角色看整轮任务：它们的 handler 本来就说"没挂任务就看整轮"，不该被槽校验拦死。

    组会流水线里的 trace_check 没有可挂的任务（任务是 dev 产出、node_key 是 dev），
    旧行为据此判「必需槽为空」并直接把整轮运行打成 failed。
    """
    for key in ("traceability_check", "spec_integrity_guard"):
        assert role_catalog.ROLES[key].task_scope == "run", key
    assert role_catalog.ROLES["requirement_writer"].task_scope == "mounted"

    run_id, node_id = _make_run()
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": "traceability_check"})
    rows = [{"task_uid": "T1", "node_key": "dev", "role_key": "dev"}]
    rc = mounts.build_context(ctx, role_catalog.ROLES["traceability_check"], tasks=rows)

    assert [task["task_uid"] for task in rc.tasks] == ["T1"]
    assert rc.mount_issues == [] and rc.slots == {}


def test_run_scope_roles_read_every_task_of_the_run(monkeypatch):
    """不传任务时，run 作用域的角色自己去取整轮任务，不再按 node_key 过滤。"""
    run_id, node_id = _make_run()
    asked: list[str] = []

    def fake_rows(rid: str) -> list[dict]:
        asked.append(rid)
        return [{"task_uid": "T7", "node_key": "dev"}]

    monkeypatch.setattr(mounts, "run_tasks", fake_rows)
    ctx = _ctx(run_id=run_id, node_id=node_id, config={"role_key": "traceability_check"})

    rc = mounts.build_context(ctx, role_catalog.ROLES["traceability_check"])

    assert asked == [run_id]
    assert [task["task_uid"] for task in rc.tasks] == ["T7"]
    assert rc.mount_issues == []


def test_plan_node_role_can_be_overridden_and_cleared():
    """节点的角色可显式声明、可清空回落到类型默认；未知角色不落库。"""
    from app.db.base import session_scope as scope
    from app.db.models import PlanNode
    from app.engine import plan_nodes

    plan_id, node_uid = _plan()
    with scope() as s:
        node = plan_nodes.get_node(s, plan_id, node_uid)
        assert plan_nodes.role_of(node) == "verify"  # 跟随 gate.verify
        # 每次写完都重新取行：写走的是「真相 → 投影」对齐，行对象是一次性快照。
        node = plan_nodes.update_node(s, plan_id, node_uid, {"role_key": "senior-qa"})
        assert plan_nodes.role_of(node) == "senior_qa"  # 别名归一
        node = plan_nodes.update_node(
            s, plan_id, node_uid, {"role_key": "不存在的角色"}
        )
        assert plan_nodes.role_of(node) == "verify"  # 未知 → 回落，不写脏值
        node = plan_nodes.update_node(s, plan_id, node_uid, {"role_key": "senior_qa"})
        node = plan_nodes.update_node(s, plan_id, node_uid, {"role_key": ""})
        assert plan_nodes.role_of(node) == "verify"  # 清空 → 回到类型默认
        row = s.query(PlanNode).filter(PlanNode.plan_id == plan_id).one()
        assert row.role_key is None


def test_plan_role_view_reports_node_role_and_slots():
    """计划期预览：不传 role_key 也要按节点自己的角色给槽位，而不是 500。"""
    from fastapi.testclient import TestClient

    from app.main import app

    plan_id, node_uid = _plan()
    with TestClient(app) as client:
        view = client.get(f"/api/plans/{plan_id}/roles/{node_uid}")
        assert view.status_code == 200, view.text
        data = view.json()
        assert data["role"]["role_key"] == "verify"
        assert data["node_role"] == "verify"
        assert data["task_count"] == 2
        # 显式传角色 = 试算「换成这个角色后任务怎么落槽」，不改库
        alt = client.get(f"/api/plans/{plan_id}/roles/{node_uid}?role_key=sqa_reviewer").json()
        assert alt["role"]["role_key"] == "sqa_reviewer"
        assert client.get(f"/api/plans/{plan_id}/roles/NX").status_code == 400
