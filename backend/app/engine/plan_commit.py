"""提交成运行：把计划固化成 Run/Task/Node 并启动编排器。

路由只做「解析请求 → 调服务 → 映射 HTTP」；这里不碰 HTTPException，
失败一律用 :class:`PlanCommitError` 表达，由 API 层翻译成既有的状态码与 detail。

事务边界与重构前一致：所有写库都在同一个 ``session_scope()`` 里，退出时提交；
工件与编排器启动放在提交之后，顺序不变：先 design，再 ``artifacts/task.md``
（由 :class:`~app.engine.doc_store_file.FileDocStore` 首次渲染），最后启动编排器。
文档写失败只记 warning，不影响提交结果（ADR 0003：文档是事实源，但不能拿它挡住业务）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from app.artifacts.store import adopt_artifact, write_artifact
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
from app.engine import changelog
from app.engine import snapshot as snapshot_engine
from app.engine import team as team_engine
from app.engine.doc_render import render_task_doc
from app.engine.doc_store_file import FileDocStore
from app.engine.graph import compute_waves
from app.engine.node_types import kinds
from app.engine.flow import orchestrator
from app.engine.planner import (
    match_section,
    normalize_node_key,
)
from app.engine.versioning import definition_hash

#: 文档层的日志口。写不出来只在这里留痕，不往上抛。
doc_logger = logging.getLogger("am-workflow.docstore")


#: 设计正文里的入口路径：``todo_app/__main__.py``、``main.py``、``__main__.py`` 这类写法。
#: 这是「最低保障」而不是推断器 —— 只做字面提取，识别技术栈、猜启动命令的事不在这里做。
_ENTRY_PATH_RE = re.compile(r"[A-Za-z0-9_.\-/\\]{1,200}\.py")
_ENTRY_BASENAMES = {"main.py", "__main__.py"}


def _infer_entry_point(text: str) -> str | None:
    """从设计正文里取第一个可运行入口路径；没有就返回 None。

    ``smoke`` 不自动推断：同一份入口在 Flask / FastAPI / CLI 下的启动方式完全不同，
    硬猜只会制造假失败，留给模板或 API 显式覆盖（verify 节点支持 entry / smoke 两个键）。
    """
    if not text:
        return None
    for match in _ENTRY_PATH_RE.finditer(text):
        value = match.group(0).replace("\\", "/")
        if value.rsplit("/", 1)[-1] not in _ENTRY_BASENAMES:
            continue
        if value.startswith("./"):
            value = value[2:]
        return value
    return None


class PlanCommitError(Exception):
    """提交失败：``reason`` 是业务错误码，由路由层映射成 HTTP 状态与 detail。"""

    def __init__(
        self,
        reason: str,
        message: str,
        hint: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.hint = hint
        self.details = dict(details or {})


@dataclass(frozen=True)
class CommitResult:
    """一次提交的结果：只装数据，不装 HTTP 语义。"""

    run_id: str | None
    created_run: bool
    tasks: int = 0
    nodes: int = 0
    phases: int = 0
    snapshot_version: int | None = None
    review_gate: bool = False
    accept_gate: bool = False


def _section_index(sections: list[dict], section: dict | None) -> int | None:
    """与 ``app.api.plans.common._section_index`` 同义。

    领域层不反向依赖 API 层，故在这里保留一份；两处都只被各自层使用。
    """
    if section is None:
        return None
    for index, item in enumerate(sections):
        if item is section:
            return index
        if item.get("key") == section.get("key") and item.get("line") == section.get("line"):
            return index
    return None


def materialize_task_doc(run_id: str, plan_id: str) -> bool:
    """首次生成 ``<run>/artifacts/task.md``：计划行 → 文档，只写这一次。

    为什么不在计划端点里写：端点的路径参数只有 ``plan_id``，而 ``PlanTask`` 没有 ``run_id``、
    ``Plan.run_id`` 要到提交时才写，计划阶段根本没有 run，也就没有 ``artifacts/task.md``。
    提交是"计划行变成事实源"的唯一时刻，所以首次渲染放在这里。

    幂等：文件已存在就一个字都不动（返回 ``False``），之后的改动只能走
    :meth:`FileDocStore.patch`，避免"第二次渲染"覆盖掉别人的 patch。
    失败降级：任何异常都记 ``am-workflow.docstore`` warning 并返回 ``False``，不让提交失败。
    """
    try:
        with session_scope() as s:
            rows = (
                s.query(PlanTask)
                .filter(PlanTask.plan_id == plan_id)
                .order_by(PlanTask.order_index.asc(), PlanTask.id.asc())
                .all()
            )
            items = [
                {
                    "task_uid": row.task_uid,
                    "title": row.title,
                    "deps": list(row.deps_json or []),
                    "design_section": row.design_section,
                    "acceptance": list(row.acceptance_json or []),
                    "role_key": row.role_key,
                }
                for row in rows
            ]
        if not items:
            doc_logger.info("计划没有任务，不生成 task.md：plan_id=%s", plan_id)
            return False
        store = FileDocStore()
        if store.exists(run_id):
            doc_logger.info("task.md 已存在，跳过首次渲染：run_id=%s", run_id)
            return False
        body = render_task_doc(items)
        store.write(run_id, body)
        adopt_artifact(run_id, "task", created_by="plan", status="approved")
        return True
    except Exception as exc:  # 文档写失败不能挡住提交：记下来，业务照常返回
        doc_logger.warning(
            "首次生成 task.md 失败（run_id=%s, plan_id=%s）：%s", run_id, plan_id, exc, exc_info=True
        )
        return False


def commit_plan(
    plan_id: str,
    *,
    mode: str,
    budget_tokens: int | None = None,
    review: bool = True,
    accept_gate: bool = True,
) -> CommitResult:
    """把计划提交成 Run/Task/Node；失败抛 :class:`PlanCommitError`。"""
    if mode not in {"save", "run"}:
        raise PlanCommitError("mode", "提交模式必须是 save 或 run")
    if budget_tokens is not None and not (10_000 <= budget_tokens <= 20_000_000):
        raise PlanCommitError(
            "budget",
            "预算需在 10,000 到 20,000,000 tokens 之间",
            "留空则使用系统默认预算。",
        )
    budget = int(budget_tokens or settings.default_budget_tokens)
    run_id: str | None = None
    created_run = False
    design_text = ""
    tasks_created = 0
    nodes_created = 0
    phase_count = 0
    snapshot_version: int | None = None
    review_gate = False
    accept_gate_created = False
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise PlanCommitError("plan_not_found", "计划不存在")
        if plan.status != "committed":
            if plan.status != "valid":
                raise PlanCommitError(
                    "plan_not_valid",
                    "只有校验通过的计划才能提交",
                    "先修复校验错误并重新校验。",
                )
            if mode == "save":
                plan.status = "committed"
                plan.updated_at = utcnow()
            else:
                workflow = (
                    s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
                )
                if workflow is None:
                    raise PlanCommitError("workflow_missing", "默认工作流尚未初始化")
                run_id = new_run_id()
                design_text = plan.design_text or ""
                rows = (
                    s.query(PlanTask)
                    .filter(PlanTask.plan_id == plan_id)
                    .order_by(PlanTask.order_index.asc())
                    .all()
                )
                tasks_created = len(rows)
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
                phase_count = len(phase_order)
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
                    raise PlanCommitError(
                        "snapshot_missing",
                        "缺少有效快照，无法冻结版本",
                        "先执行一次校验生成快照再提交。",
                    )
                snapshot_version = published.version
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
                    idea_text=(
                        f"编排工作台 {plan_id}：{plan.product_name}"
                        f"（{len(rows)} 个任务 / {len(phase_order)} 个阶段）"
                    ),
                    budget_tokens=budget,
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
                nodes_created = len(rows)
                dev_keys: list[str] = []
                for index, row in enumerate(rows):
                    key = f"dev_{row.task_uid}"
                    dev_type = "agent.task"
                    dev_keys.append(key)
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key=key,
                            type=kinds.kind_for(dev_type),
                            name=f"开发 {row.task_uid} {row.title}",
                            phase="execution",
                            status="pending",
                            assignee_json={"role_key": row.role_key},
                            deps_json=[f"dev_{dep}" for dep in (row.deps_json or [])],
                            config_json=kinds.with_key({
                                "task_uid": row.task_uid,
                                "task_title": row.title,
                                "design_section": row.design_section,
                                "behaviour": node_key_of(row.task_uid),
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
                            }, dev_type),
                            max_attempts=3,
                            order_index=index,
                            wave=waves.get(row.task_uid, 1),
                        )
                    )
                base_wave = max(waves.values(), default=1)
                accept_deps: list[str] = list(dev_keys)
                if dev_keys:
                    nodes_created += 1
                    # verify：单测退出码之外，再带上「入口存在 / 冒烟启动」两级校验的配置。
                    # 入口只做最低保障提取（设计正文里出现 main.py / __main__.py 才写），
                    # 提取不到就不写这个键（不写 None）；smoke 由模板 / API 显式覆盖。
                    verify_type = "verify.command"
                    verify_config: dict[str, Any] = kinds.with_key({
                        "command": 'python -m unittest discover -s . -p "test_*.py"',
                    }, verify_type)
                    inferred_entry = _infer_entry_point(design_text)
                    if inferred_entry:
                        verify_config["entry"] = inferred_entry
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="verify",
                            type=kinds.kind_for(verify_type),
                            name="验证测试",
                            phase="execution",
                            status="pending",
                            deps_json=dev_keys,
                            config_json=verify_config,
                            max_attempts=2,
                            order_index=len(rows),
                            wave=base_wave + 1,
                        )
                    )
                    accept_deps = ["verify"]

                # 评审节点：读 workspace + 验收标准，产出 review 工件；阻塞项由编排器回退任务。
                review_key: str | None = None
                if dev_keys and review:
                    review_key = "review"
                    review_gate = True
                    review_type = "agent.review"
                    nodes_created += 1
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="review",
                            type=kinds.kind_for(review_type),
                            name="代码评审",
                            phase="execution",
                            status="pending",
                            deps_json=["verify"],
                            config_json=kinds.with_key({
                                "task_uids": [row.task_uid for row in rows],
                                "max_rounds": 2,
                                "round": 1,
                                "artifact": "review",
                                "kind": "plan_review",
                                "timeout_s": 600,
                            }, review_type),
                            max_attempts=2,
                            order_index=len(rows) + 1,
                            wave=base_wave + 2,
                        )
                    )
                    accept_deps = ["review"]

                # 验收门：计划 Run 不再「verify 通过即结束」，保留最后一次人工确认。
                if dev_keys and accept_gate:
                    accept_gate_created = True
                    gate_type = "gate.human"
                    nodes_created += 1
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="gate_accept",
                            type=kinds.kind_for(gate_type),
                            name="验收确认",
                            phase="execution",
                            status="pending",
                            deps_json=accept_deps,
                            config_json=kinds.with_key({
                                "title": "验收确认",
                                "description": "确认评审报告、验证结果与交付物后再结束运行。",
                                "artifact": review_key or "design",
                                "kind": "accept",
                            }, gate_type),
                            max_attempts=1,
                            order_index=len(rows) + 2,
                            wave=base_wave + 3,
                        )
                    )
                # 交付节点：计划运行也要以「交付物」收尾（与模板 sdlc_v1 的 delivery 同义）。
                # 没有它，运行在验收门就结束，workspace 里只有代码，链路上少了最后一份
                # 可读的交付说明（changelog 会把工件链、验证证据与成本摘要汇到一起）。
                if dev_keys:
                    nodes_created += 1
                    delivery_type = "agent.task"
                    s.add(
                        Node(
                            run_id=run_id,
                            node_key="delivery",
                            type=kinds.kind_for(delivery_type),
                            name="集成交付",
                            phase="delivery",
                            status="pending",
                            deps_json=["gate_accept"] if accept_gate_created else list(accept_deps),
                            # 文档类 agent 节点必须带 assignee.role（dispatch 拿它当产出人），
                            # 与模板 sdlc_v1 的 delivery 节点保持一致。
                            assignee_json={"role": "delivery"},
                            config_json=kinds.with_key({
                                "artifact": "changelog",
                                "inputs": ["proposal", "requirement", "design", "task"],
                                "instruction": "汇总工件链与验证证据，产出 changelog。",
                            }, delivery_type),
                            max_attempts=2,
                            order_index=len(rows) + 3,
                            wave=base_wave + 4,
                        )
                    )
                # 运行启动即固化团队配置：模型与资源写进节点快照，
                # 之后改计划配置不会回溯影响这次运行（Run 只读，见团队配置面板）。
                s.flush()
                plan_team = team_engine.team_for_plan(s, plan_id)
                if plan_team is not None:
                    team_engine.apply(s, plan_team, plan_id=plan_id, run_id=run_id)
                # ADR-0011：新运行一律定格。计划提交建出来的运行同样只写一次快照，
                # 否则调度会一直走「没有快照就回落读 nodes 行」的兼容路径——那条路
                # 让运行期拓扑仍可被行表改写，等于把唯一真相又交回给行。
                snapshot_engine.freeze(s, run_id, template_key=workflow.template_key)
                plan.status = "committed"
                plan.run_id = run_id
                plan.updated_at = utcnow()
                created_run = True
                # 提交是编排 → 运行的转折点：日志里要能看出这次运行是从哪版计划、
                # 多少个任务、几个波次折出来的，后面排查「图上 N 个节点为什么只跑了 M 个」全靠它。
                changelog.record(
                    s,
                    kind="run",
                    action="committed",
                    title=f"从计划 {plan_id} 建运行：{len(rows)} 个任务 / {len(phase_order)} 个阶段",
                    run_id=run_id,
                    plan_id=plan_id,
                    detail=(
                        f"快照 v{published.version}；波次 {base_wave + 3} 层；"
                        f"评审门 {'开' if review else '关'}、验收门 {'开' if accept_gate else '关'}"
                    ),
                    actor="plan.commit",
                )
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
        materialize_task_doc(run_id, plan_id)
        orchestrator.start(run_id)
    return CommitResult(
        run_id=run_id,
        created_run=created_run,
        tasks=tasks_created,
        nodes=nodes_created,
        phases=phase_count,
        snapshot_version=snapshot_version,
        review_gate=review_gate,
        accept_gate=accept_gate_created,
    )

