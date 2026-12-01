"""提交成运行：把计划固化成 Run/Task/Node 并启动编排器。"""

from __future__ import annotations

from app.api.schemas import (
    PlanCommit,
)
from app.artifacts.store import write_artifact
from app.config import settings
from app.db.base import session_scope
from app.db.models import (
    Node,
    Plan,
    PlanSnapshot,
    PlanTask,
    Run,
    Task,
    Workflow,
    new_run_id,
    utcnow,
)
from app.engine import team as team_engine
from app.engine.graph import compute_waves
from app.engine.orchestrator import orchestrator
from app.engine.planner import (
    match_section,
    normalize_node_key,
)
from app.engine.versioning import definition_hash

from .common import (
    _error,
    _load_plan,
    _section_index,
    router,
)


@router.post("/plans/{plan_id}/commit")
async def commit_plan(plan_id: str, payload: PlanCommit) -> dict:
    if payload.mode not in {"save", "run"}:
        raise _error(400, "mode", "提交模式必须是 save 或 run")
    if payload.budget_tokens is not None and not (10_000 <= payload.budget_tokens <= 20_000_000):
        raise _error(
            400,
            "budget",
            "预算需在 10,000 到 20,000,000 tokens 之间",
            "留空则使用系统默认预算。",
        )
    budget_tokens = int(payload.budget_tokens or settings.default_budget_tokens)
    run_id: str | None = None
    created_run = False
    design_text = ""
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status != "committed":
            if plan.status != "valid":
                raise _error(
                    400,
                    "plan_not_valid",
                    "只有校验通过的计划才能提交",
                    "先修复校验错误并重新校验。",
                )
            if payload.mode == "save":
                plan.status = "committed"
                plan.updated_at = utcnow()
            else:
                workflow = (
                    s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
                )
                if workflow is None:
                    raise _error(400, "workflow_missing", "默认工作流尚未初始化")
                run_id = new_run_id()
                design_text = plan.design_text or ""
                rows = (
                    s.query(PlanTask)
                    .filter(PlanTask.plan_id == plan_id)
                    .order_by(PlanTask.order_index.asc())
                    .all()
                )
                deps_map = {row.task_uid: list(row.deps_json or []) for row in rows}
                waves = compute_waves(deps_map)
                sections = list(plan.sections_json or [])
                phase_of: dict[str, int | None] = {}
                for row in rows:
                    phase_of[row.task_uid] = _section_index(
                        sections, match_section(row.design_section, sections)
                    )
                phase_order = {
                    position: index
                    for index, position in enumerate(
                        sorted({value for value in phase_of.values() if value is not None}), start=1
                    )
                }
                phase_labels = {
                    position: sections[position]["title"] for position in phase_order
                }

                def phase_label(uid: str) -> str:
                    position = phase_of.get(uid)
                    return phase_labels.get(position, "未归类") if position is not None else "未归类"

                node_keys = {
                    row.task_uid: normalize_node_key(row.node_key, row.role_key)
                    for row in rows
                }

                def node_key_of(uid: str) -> str:
                    return node_keys.get(uid, "dev")

                # 冻结版本：运行必须绑定一份不可变定义，历史 run 才不会被后续编辑带跑。
                # 快照来自 /validate（is_valid=True），这里只补指纹与发布时刻，不改内容。
                published = (
                    s.query(PlanSnapshot)
                    .filter(
                        PlanSnapshot.plan_id == plan_id,
                        PlanSnapshot.is_valid.is_(True),
                    )
                    .order_by(PlanSnapshot.version.desc())
                    .first()
                )
                if published is None:
                    raise _error(
                        400,
                        "snapshot_missing",
                        "缺少有效快照，无法冻结版本",
                        "先执行一次校验生成快照再提交。",
                    )
                digest = published.definition_hash or definition_hash(
                    published.tasks_json or [], published.dag_json or {}
                )
                if published.definition_hash != digest:
                    published.definition_hash = digest
                published.published_at = utcnow()

                run = Run(
                    id=run_id,
                    workflow_id=workflow.id,
                    status="created",
                    current_phase="execution",
                    idea_text=f"编排工作台 {plan_id}：{plan.product_name}（{len(rows)} 个任务 / {len(phase_order)} 个阶段）",
                    budget_tokens=budget_tokens,
                    plan_id=plan_id,
                    plan_version=published.version,
                    definition_hash=digest,
                )
                s.add(run)
                s.flush()
                for row in rows:
                    s.add(
                        Task(
                            run_id=run_id,
                            task_uid=row.task_uid,
                            title=row.title,
                            deps_json=list(row.deps_json or []),
                            design_section=row.design_section,
                            test_cases_json=list(row.acceptance_json or []),
                            assignee_json={
                                "role_key": row.role_key,
                                "phase": phase_label(row.task_uid),
                            },
                            node_key=node_key_of(row.task_uid),
                            wave=waves.get(row.task_uid, 1),
                            status="pending",
                        )
                    )
                dev_keys: list[str] = []
                for index, row in enumerate(rows):
                    key = f"dev_{row.task_uid}"
                    dev_keys.append(key)
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key=key,
                            type="AGENT",
                            name=f"开发 {row.task_uid} {row.title}",
                            phase="execution",
                            status="pending",
                            assignee_json={"role_key": row.role_key},
                            deps_json=[f"dev_{dep}" for dep in (row.deps_json or [])],
                            config_json={
                                "task_uid": row.task_uid,
                                "task_title": row.title,
                                "design_section": row.design_section,
                                "behaviour": node_key_of(row.task_uid),
      "type_key": "agent.task",
                                # 计划节点的 uid：运行期按 node_uid 精确匹配团队分配，
                                # 而不是按角色/家族模糊蹭到别人的模型与资源。
                                "node_uid": row.node_uid,
                                "phase": phase_label(row.task_uid),
                                "phase_index": (
                                    phase_order[phase_of[row.task_uid]]
                                    if phase_of.get(row.task_uid) is not None
                                    else 0
                                ),
                                "role_key": row.role_key,
                                "description": row.description,
                                "effort": row.effort,
                                "priority": row.priority,
                            },
                            max_attempts=3,
                            order_index=index,
                            wave=waves.get(row.task_uid, 1),
                        )
                    )
                base_wave = max(waves.values(), default=1)
                accept_deps: list[str] = list(dev_keys)
                if dev_keys:
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="verify",
                            type="VERIFY",
                            name="验证测试",
                            phase="execution",
                            status="pending",
                            deps_json=dev_keys,
                            config_json={
                                "type_key": "verify.command",
      "command": 'python -m unittest discover -s . -p "test_*.py"'
                            },
                            max_attempts=2,
                            order_index=len(rows),
                            wave=base_wave + 1,
                        )
                    )
                    accept_deps = ["verify"]

                # 评审节点：读 workspace + 验收标准，产出 review 工件；阻塞项由编排器回退任务。
                review_key: str | None = None
                if dev_keys and payload.review:
                    review_key = "review"
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="review",
                            type="REVIEW",
                            name="代码评审",
                            phase="execution",
                            status="pending",
                            deps_json=["verify"],
                            config_json={
                                "type_key": "agent.review",
      "task_uids": [row.task_uid for row in rows],
                                "max_rounds": 2,
                                "round": 1,
                                "artifact": "review",
                                "kind": "plan_review",
                                "timeout_s": 600,
                            },
                            max_attempts=2,
                            order_index=len(rows) + 1,
                            wave=base_wave + 2,
                        )
                    )
                    accept_deps = ["review"]

                # 验收门：计划 Run 不再「verify 通过即结束」，保留最后一次人工确认。
                if dev_keys and payload.accept_gate:
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="gate_accept",
                            type="HUMAN_GATE",
                            name="验收确认",
                            phase="execution",
                            status="pending",
                            deps_json=accept_deps,
                            config_json={
                                "type_key": "gate.human",
      "title": "验收确认",
                                "description": "确认评审报告、验证结果与交付物后再结束运行。",
                                "artifact": review_key or "design",
                                "kind": "accept",
                            },
                            max_attempts=1,
                            order_index=len(rows) + 2,
                            wave=base_wave + 3,
                        )
                    )
                # 运行启动即固化团队配置：模型与资源写进节点快照，
                # 之后改计划配置不会回溯影响这次运行（Run 只读，见团队配置面板）。
                s.flush()
                plan_team = team_engine.team_for_plan(s, plan_id)
                if plan_team is not None:
                    team_engine.apply(s, plan_team, plan_id=plan_id, run_id=run_id)
                plan.status = "committed"
                plan.run_id = run_id
                plan.updated_at = utcnow()
                created_run = True
        run_id = plan.run_id or run_id
    if created_run and run_id:
        write_artifact(
            run_id,
            "design",
            design_text,
            created_by="plan",
            inputs=["plan"],
            status="approved",
        )
        orchestrator.start(run_id)
    result = _load_plan(plan_id)
    return {**result, "run_id": run_id}
