"""组会（``group_meeting`` 模板）的后端接口：列表、创建、详情聚合、群聊流、交接成计划。

组会是 run 粒度的一类运行：模板 ``templates/group_meeting.json`` 从想法一路走到
需求规格 → 设计规格 → 任务分解 → 任务图 → 执行编排 → 交付。这些端点只负责「看」「建」
与「交接」：确认点、运行级配置、名单、插话一律沿用 run / meetings 的既有接口，不在这里
重复实现。

会话纪律：``session_scope()`` 的连接池 size=1，事务里再调 ``app.meeting.store`` 或
``app.artifacts`` 里的函数会在池上死等。所以本模块的写法统一是「先在 session 里把行拍成
纯 dict，出了 with 块再拼装」。
"""
from __future__ import annotations

import contextlib
import shutil
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update

from app.api.meetings import meeting_detail
from app.api.runs import _roster_errors, create_run
from app.api.schemas import MaterialIn, RunIn
from app.artifacts.store import latest_artifact, parse_front_matter, read_record
from app import storage
from app.config import settings
from app.db.base import session_scope
from app.db.models import (MEETING_ABANDONED, MEETING_COMPLETED, Artifact, Conversation,
                           ConversationMessage, DecisionPoint, Event, Gate, Meeting,
                           MeetingIntervention, MeetingParticipant, MeetingTurn, Node,
                           NodeAttempt, Plan, PlanTask, Run, Task, Workflow, new_run_id)
from app.engine import plan_compile, task_versions
from app.engine.events import load_events
from app.engine.gates import gate_payload
from app.engine.materials import check_materials, free_material_name, list_materials
from app.engine.orchestrator import orchestrator
from app.engine.params import validate_run_config
from app.engine.planner import extract_sections
from app.engine.templates import workflow_definition
from app.meeting import store

router = APIRouter(tags=["group-meetings"])

GROUP_TEMPLATE_KEY = "group_meeting"
# 组会列表的取数范围：group_meeting 是组会本体，sdlc_v1 也放进来，便于看到既有运行
LIST_TEMPLATE_KEYS = (GROUP_TEMPLATE_KEY, "sdlc_v1")

# stage 阶段：(stage key, 展示名, 对应的节点 key)
# 前 6 段是组会本体（想法 → 需求确认），后 6 段接上设计 → 任务编排 → 执行 → 交付，
# 与 templates/group_meeting.json 的 node key 一一对应；老 run 缺这些节点时按 pending 处理。
STAGES: tuple[tuple[str, str, str], ...] = (
    ("idea", "想法", "idea"),
    ("discuss", "多体讨论", "discuss"),
    ("proposal", "建设方案", "gate_proposal"),
    ("review", "多方评价", "review"),
    ("requirement", "需求规格", "requirement"),
    ("confirm", "需求确认", "confirm"),
    ("design", "设计规格", "design"),
    ("design_gate", "设计审查", "gate_design"),
    ("tasks", "开发任务分解", "tasks"),
    ("taskgraph", "任务编排", "taskgraph"),
    ("exec", "执行", "expand_exec"),
    ("delivery", "交付", "delivery"),
)
DONE_STATUSES = ("done", "skipped")
RUNNING_STATUSES = ("ready", "running", "waiting_human")
FINISHED_RUN_STATUSES = ("finished", "completed")
OPEN_POINT_STATUSES = ("open", "reopened")
CLOSED_POINT_STATUSES = ("agreed", "ruled")
GATE_APPROVED = "approved"
GATE_REJECTED = "rejected"
# 表态等级 → 收敛度里的计数字段（见 app/meeting/rules.py：1 支持 2 有保留 3 弃权 4 需更多信息 5 反对）
STANCE_FIELDS = {1: "agree", 2: "reserve", 3: "abstain", 4: "need_info", 5: "oppose"}
ZERO_STANCES = {"agree": 0, "reserve": 0, "abstain": 0, "need_info": 0, "oppose": 0}
# 契约里的写法 → 模板 params 的取值（choices 只有 unanimous/no_objection/facilitator_rules）
CLOSURE_ALIASES = {"all_agreed": "unanimous", "unanimous": "unanimous",
                   "no_objection": "no_objection", "facilitator_rules": "facilitator_rules"}
KIND_TITLES = {"idea": "想法", "discussion": "讨论纪要", "proposal": "建设方案",
               "review": "评审报告", "requirement": "需求规格",
               "design": "设计规格", "task": "开发任务", "changelog": "交付说明"}
KIND_NODE_KEYS = {"idea": "idea", "discussion": "discuss", "proposal": "discuss",
                  "review": "review", "requirement": "requirement",
                  "design": "design", "task": "tasks", "changelog": "delivery"}
# 组会默认只在「方案确认」「需求确认」这类关键点停下：
# 评价与需求确认交给模型（L2 预设里 review/requirement 已是 model），设计审查与任务图确认
# 默认 auto（模板 automation_levels 里也是 auto），人要介入仍可在运行配置里逐点覆盖回 human。
DEFAULT_CHECKPOINTS = {"proposal": "human", "review": "auto"}
EVENT_LIMIT = 30


class MemberIn(BaseModel):
    """参会成员。名单落到 rosters.participants.role_keys，后两项只作前端展示。"""

    role_key: str = Field(min_length=1, max_length=80)
    display_name: str | None = Field(default=None, max_length=120)
    persona: str | None = Field(default=None, max_length=4000)


class GroupParamsIn(BaseModel):
    """组会关心的那几个参数；其余沿用模板默认值。"""

    rounds_max: int | None = None
    closure_rule: str | None = None
    proxy_enabled: bool | None = None
    reviewers_min: int | None = None
    reviewers_max: int | None = None


class GroupMeetingIn(BaseModel):
    idea: str = Field(min_length=1, max_length=20000)
    members: list[MemberIn] = Field(default_factory=list, max_length=50)
    params: GroupParamsIn | None = None
    level: str = "L2"
    materials: list[MaterialIn] = Field(default_factory=list, max_length=50)
    budget_tokens: int | None = None


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def _blank_stances() -> dict[str, int]:
    return dict(ZERO_STANCES)


# ---------------- 阶段推导（列表与详情共用） ----------------
# 需求确认之后的节点顺序：第一个还没完成的节点决定当前阶段（节点 key, 阶段 key）。
# 老 run 里这些节点不存在，直接跳过；全部完成即 done。
_TAIL_NODES: tuple[tuple[str, str], ...] = (
    ("design", "design"),
    ("gate_design", "design_gate"),
    ("tasks", "tasks"),
    ("taskgraph", "taskgraph"),
    ("gate_tasks", "taskgraph"),
    ("expand_exec", "exec"),
    ("verify", "exec"),
    ("delivery", "delivery"),
)
# 设计审查 / 任务图确认：门没被自动通过时停在自己的阶段上，让人能看见"卡在哪个门"。
_TAIL_GATE_STAGE = {"gate_design": "design_gate", "gate_tasks": "taskgraph"}


def _tail_stage(node_status: dict[str, str]) -> str:
    """需求确认之后：按节点顺序找第一个没完成的节点，映射成阶段。"""
    for key, stage in _TAIL_NODES:
        if key not in node_status:
            continue                    # 老 run 没有这个节点：跳过，不虚构阶段
        state = str(node_status.get(key) or "")
        if state in DONE_STATUSES:
            continue
        return _TAIL_GATE_STAGE.get(key, stage)
    return "done"


def _tail_touched(node_status: dict[str, str]) -> bool:
    """尾部节点只要动过（不是 pending），阶段就交给尾部推导。

    正常链路里 design 的依赖是 gate_requirement，只有需求确认通过才会动；这里兜住
    人工改状态 / 补跑的情况，免得明明设计已经产出，列表还显示停在 idea。
    """
    return any(str(node_status.get(key) or "") not in ("", "pending") for key, _ in _TAIL_NODES)


def derive_stage(*, run_status: str, node_status: dict[str, str], gate_status: dict[str, str],
                 requirement_ready: bool) -> str:
    """由节点状态、门状态与「需求规格是否已产出」推导当前阶段。

    前半段（想法 → 需求确认）规则与契约 §2.2-C 同序：需求门通过/运行结束 → 后半段或 done；
    确认会议在跑或需求已产出 → confirm；评价在跑或方案门已过而评价门未过 → review；
    方案门未过而讨论已完成 → proposal；否则讨论在跑 → discuss、讨论未开始 → idea。
    需求门通过后进入后半段：design → design_gate → tasks → taskgraph → exec → delivery，
    以「第一个还没完成的节点」为准，节点缺失（老 run）按不存在跳过。
    """

    def node(key: str) -> str:
        return str(node_status.get(key) or "")

    def gate(key: str) -> str:
        return str(gate_status.get(key) or "")

    if run_status in FINISHED_RUN_STATUSES:
        return "done"
    if (gate("gate_requirement") == GATE_APPROVED
            or node("delivery") in DONE_STATUSES
            or _tail_touched(node_status)):
        return _tail_stage(node_status)
    if node("confirm") in RUNNING_STATUSES or requirement_ready:
        return "confirm"
    proposal_approved = gate("gate_proposal") == GATE_APPROVED
    if node("review") in RUNNING_STATUSES:
        return "review"
    if proposal_approved:
        # 方案已过：下一站是评价（评价门没过就停在评价），门也过了就进需求规格
        return "requirement" if gate("gate_review") == GATE_APPROVED else "review"
    if node("discuss") in DONE_STATUSES:
        return "proposal"
    if node("discuss") in ("", "pending"):
        return "idea"                       # 讨论还没开：停在想法阶段
    return "discuss"


def _points_summary(points: list[dict]) -> dict:
    return {
        "total": len(points),
        "agreed": sum(1 for point in points if point["status"] in CLOSED_POINT_STATUSES),
        "open": sum(1 for point in points if point["status"] in OPEN_POINT_STATUSES),
        "deferred": sum(1 for point in points if point["status"] == "deferred"),
    }


def _stance_counts(points: list[dict]) -> dict[str, int]:
    counts = _blank_stances()
    for point in points:
        for stance in (point.get("stances") or {}).values():
            field = STANCE_FIELDS.get(int((stance or {}).get("level") or 0))
            if field:
                counts[field] += 1
    return counts


def _convergence(meeting: dict | None, node_config: dict, points: list[dict]) -> dict:
    summary = _points_summary(points)
    total, agreed = summary["total"], summary["agreed"]
    if meeting is None:
        return {"protocol": "", "round": 0, "max_rounds": 0, "closed": False, **summary,
                "ratio": 0.0, "stances": _blank_stances(), "converged": False}
    config = node_config if isinstance(node_config, dict) else {}
    params = dict(config.get("params") or {})
    max_rounds = params.get("rounds_max") or config.get("max_rounds") or 0
    return {
        "protocol": meeting["protocol"],
        "round": int(meeting.get("round") or 0),
        "max_rounds": int(max_rounds or 0),
        "closed": meeting.get("status") in (MEETING_COMPLETED, MEETING_ABANDONED),
        **summary,
        "ratio": round(agreed / total, 4) if total else 0.0,
        "stances": _stance_counts(points),
        "converged": total > 0 and summary["open"] == 0,
    }


# ---------------- 取数（一次 session 里拍成纯 dict） ----------------
def _human_gates(s, run_id: str) -> tuple[dict[str, str], list[dict]]:
    """该 run 的全部门：node_key → 最近一次的门状态，另附 gate_payload 列表。

    讨论会自开的门（clarify / roster / consensus / escalation）同样带 node_key 与状态，
    详情页要看到它们，否则「运行停在确认点、界面却一条门都没有」。按 id 升序输出，
    同一 node_key 后写覆盖前面，留下最近一次。
    """
    rows = (
        s.query(Gate)
        .filter(Gate.run_id == run_id)
        .order_by(Gate.id.asc())
        .all()
    )
    payloads = [gate_payload(s, gate) for gate in rows]
    status: dict[str, str] = {}
    for item in payloads:                       # 升序遍历：后写的覆盖前面，留下最近一次
        status[str(item.get("node_key") or "")] = str(item.get("status") or "")
    return status, payloads


def _run_row(s, run: Run, template_key: str) -> dict:
    return {
        "run_id": run.id,
        "idea": run.idea_text or "",
        "status": run.status,
        "phase": run.current_phase or "",
        "created_at": _iso(run.created_at),
        "finished_at": _iso(run.finished_at),
        "template_key": template_key,
    }


def _node_status_of(s, run_ids: list[str]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {run_id: {} for run_id in run_ids}
    if not run_ids:
        return out
    for row in s.query(Node).filter(Node.run_id.in_(run_ids)).all():
        out.setdefault(row.run_id, {})[row.node_key] = row.status
    return out


def _gate_status_of(s, run_ids: list[str]) -> dict[str, dict[str, str]]:
    """每个 run 各节点最近一次的门状态：带 kind 的会议内确认点同样计入。"""
    out: dict[str, dict[str, str]] = {run_id: {} for run_id in run_ids}
    if not run_ids:
        return out
    rows = (
        s.query(Gate, Node.node_key)
        .join(Node, Node.id == Gate.node_id)
        .filter(Gate.run_id.in_(run_ids))
        .order_by(Gate.id.asc())
        .all()
    )
    for gate, node_key in rows:
        out.setdefault(gate.run_id, {})[str(node_key)] = str(gate.status)
    return out


def _requirement_ready(s, run_ids: list[str]) -> set[str]:
    if not run_ids:
        return set()
    rows = (
        s.query(Artifact.run_id)
        .filter(Artifact.run_id.in_(run_ids), Artifact.kind == "requirement")
        .all()
    )
    return {row[0] for row in rows}


def _meetings_of(s, run_ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {run_id: [] for run_id in run_ids}
    if not run_ids:
        return out
    rows = (
        s.query(Meeting)
        .filter(Meeting.run_id.in_(run_ids))
        .order_by(Meeting.id.asc())
        .all()
    )
    for row in rows:
        out.setdefault(row.run_id, []).append({
            "id": row.id, "run_id": row.run_id, "node_id": row.node_id,
            "node_key": row.node_key, "protocol": row.protocol, "status": row.status,
            "phase": row.phase, "round": int(row.round or 0), "created_at": _iso(row.created_at),
        })
    return out


def _pick_meeting(meetings: list[dict]) -> dict | None:
    """当前会议：状态未结束的最新一个；都结束了就退到最新的那场。"""
    if not meetings:
        return None
    active = [item for item in meetings
              if item["status"] not in (MEETING_COMPLETED, MEETING_ABANDONED)]
    return (active or meetings)[-1]


def _points_by_meeting(s, meeting_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {meeting_id: [] for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    rows = (
        s.query(DecisionPoint)
        .filter(DecisionPoint.meeting_id.in_(meeting_ids))
        .order_by(DecisionPoint.id.asc())
        .all()
    )
    for row in rows:
        out.setdefault(row.meeting_id, []).append({
            "id": row.id, "meeting_id": row.meeting_id, "index": row.index, "title": row.title,
            "status": row.status, "stances": dict(row.stances_json or {}),
        })
    return out


def _turn_counts(s, meeting_ids: list[int]) -> dict[int, int]:
    out = {meeting_id: 0 for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    rows = (
        s.query(MeetingTurn.meeting_id, func.count(MeetingTurn.id))
        .filter(MeetingTurn.meeting_id.in_(meeting_ids))
        .group_by(MeetingTurn.meeting_id)
        .all()
    )
    for meeting_id, count in rows:
        out[int(meeting_id)] = int(count or 0)
    return out


def _participant_counts(s, meeting_ids: list[int]) -> dict[int, int]:
    out = {meeting_id: 0 for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    rows = (
        s.query(MeetingParticipant.meeting_id, func.count(MeetingParticipant.id))
        .filter(MeetingParticipant.meeting_id.in_(meeting_ids),
                MeetingParticipant.status == "active")
        .group_by(MeetingParticipant.meeting_id)
        .all()
    )
    for meeting_id, count in rows:
        out[int(meeting_id)] = int(count or 0)
    return out


def _current_meeting(run_id: str) -> dict | None:
    """单次查询：某个 run 的当前会议（没会议返回 None，run 不存在抛 404）。"""
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "组会不存在")
        meetings = _meetings_of(s, [run_id])[run_id]
    return _pick_meeting(meetings)


# ---------------- A. 列表 ----------------
@router.get("/group-meetings")
def list_group_meetings(status: str | None = None, q: str | None = None,
                        limit: int = 20, offset: int = 0) -> dict:
    page = max(1, min(limit, 100))
    skip = max(0, offset)
    keyword = (q or "").strip()
    with session_scope() as s:
        query = (
            s.query(Run, Workflow.template_key)
            .join(Workflow, Workflow.id == Run.workflow_id)
            .filter(Workflow.template_key.in_(LIST_TEMPLATE_KEYS))
        )
        if status:
            query = query.filter(Run.status == status)
        if keyword:
            query = query.filter(Run.idea_text.like(f"%{keyword}%"))
        total = query.count()
        rows = (query.order_by(Run.created_at.desc(), Run.id.desc())
                .limit(page).offset(skip).all())
        runs = [_run_row(s, run, str(template_key)) for run, template_key in rows]
        run_ids = [item["run_id"] for item in runs]
        node_status = _node_status_of(s, run_ids)
        gate_status = _gate_status_of(s, run_ids)
        ready_runs = _requirement_ready(s, run_ids)
        meetings = _meetings_of(s, run_ids)
        current = {run_id: _pick_meeting(items) for run_id, items in meetings.items()}
        meeting_ids = [item["id"] for item in current.values() if item]
        points = _points_by_meeting(s, meeting_ids)
        turns = _turn_counts(s, meeting_ids)
        participants = _participant_counts(s, meeting_ids)

    items = []
    for run in runs:
        run_id = run["run_id"]
        meeting = current.get(run_id)
        meeting_id = meeting["id"] if meeting else None
        items.append({
            **run,
            "stage": derive_stage(run_status=run["status"],
                                  node_status=node_status.get(run_id) or {},
                                  gate_status=gate_status.get(run_id) or {},
                                  requirement_ready=run_id in ready_runs),
            "meeting_id": meeting_id,
            "participants": participants.get(meeting_id, 0) if meeting_id else 0,
            "turns": turns.get(meeting_id, 0) if meeting_id else 0,
            "points": _points_summary(points.get(meeting_id, []) if meeting_id else []),
            "requirement_ready": run_id in ready_runs,
        })
    return {"items": items, "total": total}


# ---------------- B. 创建 ----------------
def _build_config(payload: GroupMeetingIn) -> dict:
    """组会请求 → run 级配置。

    形状按契约 §2.2-B：顶层放 level / checkpoints / params / rosters 供前端回读；
    真正生效的位置是 ``automation.level`` 与 ``automation.checkpoints``（见 engine/params.py），
    所以两处都写，避免读的人分不清哪份是真的。
    """
    params_in = payload.params or GroupParamsIn()
    discussion: dict = {}
    if params_in.rounds_max is not None:
        discussion["rounds_max"] = params_in.rounds_max
    if params_in.closure_rule is not None:
        raw = str(params_in.closure_rule)
        discussion["closure_rule"] = CLOSURE_ALIASES.get(raw, raw)
    if params_in.proxy_enabled is not None:
        discussion["proxy_enabled"] = params_in.proxy_enabled
    review: dict = {}
    if params_in.reviewers_min is not None:
        review["reviewers_min"] = params_in.reviewers_min
    if params_in.reviewers_max is not None:
        review["reviewers_max"] = params_in.reviewers_max
    params: dict = {}
    if discussion:
        params["discussion"] = discussion
    if review:
        params["review"] = review
    checkpoints = dict(DEFAULT_CHECKPOINTS)
    config: dict = {
        "level": payload.level,
        "checkpoints": checkpoints,
        "automation": {"level": payload.level, "checkpoints": dict(checkpoints)},
    }
    if params:
        config["params"] = params
    role_keys: list[str] = []
    for member in payload.members:
        if member.role_key not in role_keys:
            role_keys.append(member.role_key)
    if role_keys:
        config["rosters"] = {"participants": {"role_keys": role_keys}}
    return config


def _create_errors(definition: dict, config: dict, materials: list[tuple[str, str]]) -> list[str]:
    """与 POST /runs 同一条校验链：配置 → 名单 → 材料。"""
    return (validate_run_config(definition, config) + _roster_errors(config)
            + check_materials(materials))


@router.post("/group-meetings", status_code=201)
async def create_group_meeting(payload: GroupMeetingIn) -> dict:
    try:
        definition = workflow_definition(GROUP_TEMPLATE_KEY)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    config = _build_config(payload)
    used: set[str] = set()
    materials: list[tuple[str, str]] = []
    for index, item in enumerate(payload.materials):
        name = item.name.strip() or free_material_name(used, index + 1)
        used.add(name)
        materials.append((name, item.content))
    errors = _create_errors(definition, config, materials)
    if errors:
        raise HTTPException(400, "运行级配置不合法：" + "；".join(errors))
    snapshot = await create_run(RunIn(
        idea=payload.idea, template_key=GROUP_TEMPLATE_KEY, budget_tokens=payload.budget_tokens,
        config=config, materials=payload.materials))
    run_id = snapshot["run"]["id"]
    meeting = _current_meeting(run_id)
    with session_scope() as s:
        run = s.get(Run, run_id)
        node_status = _node_status_of(s, [run_id])[run_id]
        gate_status = _gate_status_of(s, [run_id])[run_id]
        requirement_ready = run_id in _requirement_ready(s, [run_id])
        run_status = run.status if run is not None else ""
    return {
        "run_id": run_id,
        "stage": derive_stage(run_status=run_status, node_status=node_status,
                              gate_status=gate_status, requirement_ready=requirement_ready),
        "meeting_id": meeting["id"] if meeting else None,
    }


# ---------------- C. 详情聚合 ----------------
def _stage_entries(stage: str, nodes: dict[str, dict], gate_status: dict[str, str],
                   meetings: list[dict], points: dict[int, list[dict]],
                   turns: dict[int, int]) -> list[dict]:
    by_node: dict[str, dict] = {}
    for meeting in meetings:                    # 同一个节点可能有多场会议：留最新的
        by_node[meeting["node_key"]] = meeting
    entries = []
    for key, label, node_key in STAGES:
        node = nodes.get(node_key) or {}
        node_state = str(node.get("status") or "")
        gate_state = str(gate_status.get(node_key) or "")
        meeting = by_node.get(node_key)
        meeting_id = meeting["id"] if meeting else None
        if node_state == "failed" or (gate_state == GATE_REJECTED and node_state == "pending"):
            state = "blocked"
        elif node_state in DONE_STATUSES:
            state = "done"
        elif node_state in RUNNING_STATUSES or key == stage:
            state = "active"
        else:
            state = "pending"
        entries.append({
            "key": key,
            "label": label,
            "state": state,
            "node_key": node_key,
            "node_status": node_state or None,
            "meeting_id": meeting_id,
            "turn_count": turns.get(meeting_id, 0) if meeting_id else 0,
            "points": _points_summary(points.get(meeting_id, []) if meeting_id else []),
            "owner": "human" if node.get("type") == "HUMAN_GATE" else "model",
        })
    return entries


@router.get("/group-meetings/{run_id}")
def group_meeting_detail(run_id: str) -> dict:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "组会不存在")
        workflow = s.get(Workflow, run.workflow_id)
        template_key = workflow.template_key if workflow is not None else ""
        spent = (
            s.query(func.coalesce(func.sum(NodeAttempt.tokens_in + NodeAttempt.tokens_out), 0))
            .join(Node, Node.id == NodeAttempt.node_id)
            .filter(Node.run_id == run_id)
            .scalar()
            or 0
        )
        run_payload = {
            "id": run.id, "idea": run.idea_text or "", "status": run.status,
            "phase": run.current_phase or "", "template_key": template_key,
            "created_at": _iso(run.created_at), "finished_at": _iso(run.finished_at),
            "budget_tokens": run.budget_tokens, "spent_tokens": int(spent or 0),
            "plan_id": run.plan_id,
        }
        nodes = {
            row.node_key: {"id": row.id, "status": row.status, "type": row.type,
                           "phase": row.phase, "name": row.name,
                           "config": dict(row.config_json or {})}
            for row in s.query(Node).filter(Node.run_id == run_id).all()
        }
        gate_status, gates = _human_gates(s, run_id)
        meetings = _meetings_of(s, [run_id])[run_id]
        meeting_ids = [item["id"] for item in meetings]
        points = _points_by_meeting(s, meeting_ids)
        turns = _turn_counts(s, meeting_ids)
        artifacts: list[dict] = []
        seen: set[str] = set()
        for row in (s.query(Artifact).filter(Artifact.run_id == run_id)
                    .order_by(Artifact.kind.asc(), Artifact.version.desc()).all()):
            if row.kind in seen:                # 每个 kind 只给最新版
                continue
            seen.add(row.kind)
            artifacts.append({
                "kind": row.kind,
                "title": KIND_TITLES.get(row.kind, row.kind),
                "node_key": KIND_NODE_KEYS.get(row.kind, ""),
                "updated_at": _iso(row.created_at),
                "artifact_id": row.id,
                "version": int(row.version or 1),
            })
        requirement_ready = "requirement" in seen

    current = _pick_meeting(meetings)
    current_points = points.get(current["id"], []) if current else []
    current_node_config = (nodes.get(current["node_key"]) or {}).get("config") if current else {}
    stage = derive_stage(run_status=run_payload["status"], node_status={
        key: str((value or {}).get("status") or "") for key, value in nodes.items()},
        gate_status=gate_status, requirement_ready=requirement_ready)
    requirement_record = latest_artifact(run_id, "requirement")
    requirement_raw = read_record(requirement_record)
    requirement_body = None
    if requirement_raw:
        _meta, requirement_body = parse_front_matter(requirement_raw)
    return {
        "run": run_payload,
        "stage": stage,
        "stages": _stage_entries(stage, nodes, gate_status, meetings, points, turns),
        "meeting": meeting_detail(run_id, current["id"]) if current else None,
        "meetings": [{"id": item["id"], "node_key": item["node_key"],
                      "protocol": item["protocol"], "status": item["status"],
                      "round": item["round"]} for item in meetings],
        "convergence": _convergence(current, current_node_config or {}, current_points),
        "gates": gates,
        "artifacts": artifacts,
        "requirement": {"content": (requirement_body or "").strip() or None},
        "materials": list_materials(run_id),
        "events": load_events(run_id)[-EVENT_LIMIT:],
    }


# ---------------- D. 组会 → 编排交接 ----------------
def _run_task_rows(s, run_id: str) -> list[dict]:
    """把组会 taskgraph 节点落下的 Task 行拍成纯 dict（出 session 块再用）。"""
    rows = (s.query(Task).filter(Task.run_id == run_id)
            .order_by(Task.wave.asc(), Task.id.asc()).all())
    return [
        {
            "task_uid": row.task_uid,
            "title": row.title,
            "deps": [str(item) for item in (row.deps_json or [])],
            "design_section": row.design_section or "",
            "acceptance": list(row.test_cases_json or []),
            "role_key": str((row.assignee_json or {}).get("role") or "dev"),
            "node_key": row.node_key or "dev",
        }
        for row in rows
    ]


def _compile_plan_now(plan_id: str) -> dict:
    """编译计划图：失败只回报错误，不让交接整体 500。"""
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            return {"compiled": False, "error": "计划不存在"}
        try:
            stats = plan_compile.compile_plan(s, plan, force=True, layout=True)
        except Exception as exc:                     # noqa: BLE001 —— 编译失败要能原样回报
            return {"compiled": False, "error": str(exc)}
        plan.status = "valid"
        plan.error = None
        s.flush()
    return {"compiled": True, "nodes": int(stats.get("nodes") or 0),
            "edges": int(stats.get("edges") or 0),
            "kinds": stats.get("kinds") or {}}


@router.post("/group-meetings/{run_id}/plan", status_code=201)
def group_meeting_plan(run_id: str) -> dict:
    """把组会跑出来的任务图交接成一条 plan（可编译、可提交执行）。

    幂等：同一条 run 已有 plan 时直接复用并重新编译，不重复建。
    前置条件：design 工件（≥200 字、含编号章节）与 taskgraph 落下的任务行都存在。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "组会不存在")
        idea = (run.idea_text or "").strip()
        existing = (s.query(Plan).filter(Plan.run_id == run_id)
                    .order_by(Plan.id.desc()).first())
        existing_id = existing.id if existing is not None else None
        tasks = _run_task_rows(s, run_id)
    if existing_id is not None:
        with session_scope() as s:          # 老 run 可能是加这个字段之前交接的，补上挂链
            run_row = s.get(Run, run_id)
            if run_row is not None and run_row.plan_id != existing_id:
                run_row.plan_id = existing_id
        return {"plan_id": existing_id, "created": False, "task_count": len(tasks),
                **_compile_plan_now(existing_id)}
    if not tasks:
        raise HTTPException(400, "组会还没有任务图：等 taskgraph 节点完成后再交接")
    record = latest_artifact(run_id, "design")
    if record is None:
        raise HTTPException(400, "组会还没有设计规格：等 design 节点完成后再交接")
    _meta, design_text = parse_front_matter(read_record(record) or "")
    design_text = design_text.strip()
    if len(design_text) < 200:
        raise HTTPException(400, "设计规格过短（少于 200 字），无法作为计划依据")
    sections = extract_sections(design_text)
    if not sections:
        raise HTTPException(400, "设计规格里没有识别到编号章节（`## 1 模块划分`），无法切分任务")
    product_name = (idea.splitlines()[0] if idea else "组会交接计划").strip()[:120]
    plan_id = new_run_id()
    with session_scope() as s:
        s.add(Plan(id=plan_id, product_name=product_name, source_type="artifact",
                   source_ref=f"{run_id}:design", design_text=design_text,
                   sections_json=sections, status="draft", run_id=run_id))
        s.flush()
        # 反向挂回 run：组会页据此显示「已交接」并直接给编排图入口
        run_row = s.get(Run, run_id)
        if run_row is not None:
            run_row.plan_id = plan_id
        for index, item in enumerate(tasks):
            task = PlanTask(plan_id=plan_id, task_uid=item["task_uid"],
                            title=item["title"], description="",
                            deps_json=item["deps"],
                            design_section=item["design_section"],
                            acceptance_json=item["acceptance"],
                            role_key=item["role_key"], node_key=item["node_key"],
                            effort="M", priority="P1", order_index=index)
            s.add(task)
            s.flush()
            task_versions.record(s, task, created_by="group_meeting",
                                 note="组会任务图交接")
        s.flush()
    return {"plan_id": plan_id, "created": True, "task_count": len(tasks),
            **_compile_plan_now(plan_id)}


# ---------------- E. 群聊流 ----------------
@router.get("/group-meetings/{run_id}/turns")
def group_meeting_turns(run_id: str, since_seq: int = 0, limit: int = 200) -> dict:
    meeting = _current_meeting(run_id)
    if meeting is None:                         # 还没开会：给空结构，不当错误
        return {"meeting_id": None, "status": "", "round": 0, "items": []}
    items = store.list_turns(meeting["id"], since_seq=since_seq,
                             limit=max(1, min(limit, 1000)))
    # 群聊流按「发言人」展示，前端读 speaker；原生的 speaker_name 一并保留，
    # 这样这份 items 与 /runs/{id}/meetings/{mid}/turns 逐字段对得上。
    items = [{**item, "speaker": item.get("speaker_name")} for item in items]
    return {"meeting_id": meeting["id"], "status": meeting["status"],
            "round": meeting["round"], "items": items}


# ---------------- F. 删除 ----------------

# 正在推进的状态：会话里有后台循环还会写回这些行，删完它再写就是孤儿数据。
PURGE_BLOCKED = ("pending", "ready", "running")


def _purge_run(s, run_id: str) -> dict[str, int]:
    """按依赖顺序删掉一次运行的全部痕迹，返回每张表真正删掉的行数。

    不依赖 DB 级联：``foreign_keys=ON`` 只对声明了 FK 的列生效，而 ``plans.run_id`` /
    ``conversations.run_id`` 是裸字符串列，靠级联会静默留下孤儿行。
    """
    counts: dict[str, int] = {}

    meeting_ids = [row[0] for row in s.execute(
        select(Meeting.id).where(Meeting.run_id == run_id))]
    if meeting_ids:
        for model in (MeetingIntervention, MeetingTurn, DecisionPoint, MeetingParticipant):
            counts[model.__tablename__] = s.execute(
                delete(model).where(model.meeting_id.in_(meeting_ids))
            ).rowcount
        counts["meetings"] = s.execute(
            delete(Meeting).where(Meeting.id.in_(meeting_ids))).rowcount

    conv_ids = [row[0] for row in s.execute(
        select(Conversation.id).where(Conversation.run_id == run_id))]
    if conv_ids:
        counts["conversation_messages"] = s.execute(
            delete(ConversationMessage).where(ConversationMessage.conversation_id.in_(conv_ids))
        ).rowcount
        counts["conversations"] = s.execute(
            delete(Conversation).where(Conversation.id.in_(conv_ids))).rowcount

    # 尝试记录挂在节点上，节点删掉之前得先清，否则 SQLite 会因 FK 拒绝删除父行。
    node_ids = select(Node.id).where(Node.run_id == run_id)
    counts["node_attempts"] = s.execute(
        delete(NodeAttempt).where(NodeAttempt.node_id.in_(node_ids))).rowcount
    for model in (Gate, Artifact, Event, Task, Node):
        counts[model.__tablename__] = s.execute(
            delete(model).where(model.run_id == run_id)).rowcount

    # 计划留着：它记录的是「这次运行生成过什么」，删运行不该把计划也带走。
    counts["plans_detached"] = s.execute(
        update(Plan).where(Plan.run_id == run_id).values(run_id=None)).rowcount

    run = s.get(Run, run_id)
    if run is not None:
        s.delete(run)
        counts["runs"] = 1
    return {key: value for key, value in counts.items() if value}


@router.delete("/group-meetings/{run_id}")
async def delete_group_meeting(run_id: str) -> dict:
    """删掉一场组会：连带会议、发言、议点、确认点、工件与磁盘目录。

    组会就是一次 run，留个空壳只会在列表里显示成「已收敛」。推进中的先请调度器撒手
    再删 —— 会话里的循环在下一个检查点看到停止标记就会退出，不先停的话删完它还会往
    已经删掉的行上写。计划（plans）不跟着删，只把 ``run_id`` 置空：计划是产物，运行是过程。
    """
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "组会不存在")
        live = run.status in PURGE_BLOCKED

    if live:
        with contextlib.suppress(Exception):     # 调度器侧失败不该拦住删除
            await orchestrator.stop(run_id)

    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "组会不存在")
        removed = _purge_run(s, run_id)

    # 磁盘目录最后删：DB 提交若失败，文件还在，重删一次即可，不会留下无主的数据库行。
    run_dir = storage.run_dir(run_id)
    if run_dir.exists():
        shutil.rmtree(run_dir, ignore_errors=True)

    return {"deleted": True, "run_id": run_id, "removed": removed}
