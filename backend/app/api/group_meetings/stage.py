"""阶段推导：节点状态 → 组会阶段，尾部节点与人工门。"""

from __future__ import annotations

from fastapi import HTTPException

from app.db.base import session_scope
from app.db.models import (
    MEETING_ABANDONED,
    MEETING_COMPLETED,
    Artifact,
    Gate,
    Meeting,
    Node,
    Run,
)
from app.engine.gates import gate_payload

from .meeting_defaults import (
    _iso,
)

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


# 节点状态（不是 run 状态）：ready 是节点被排入但尚未开跑。
NODE_RUNNING_STATUSES = ("ready", "running", "waiting_human")


# run 状态只用七值集里的 finished；completed 从来不是合法 run 状态。
FINISHED_RUN_STATUSES = ("finished",)


GATE_APPROVED = "approved"


GATE_REJECTED = "rejected"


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
    if node("confirm") in NODE_RUNNING_STATUSES or requirement_ready:
        return "confirm"
    proposal_approved = gate("gate_proposal") == GATE_APPROVED
    if node("review") in NODE_RUNNING_STATUSES:
        return "review"
    if proposal_approved:
        # 方案已过：下一站是评价（评价门没过就停在评价），门也过了就进需求规格
        return "requirement" if gate("gate_review") == GATE_APPROVED else "review"
    if node("discuss") in DONE_STATUSES:
        return "proposal"
    if node("discuss") in ("", "pending"):
        return "idea"                       # 讨论还没开：停在想法阶段
    return "discuss"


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


def _current_meeting(run_id: str) -> dict | None:
    """单次查询：某个 run 的当前会议（没会议返回 None，run 不存在抛 404）。"""
    with session_scope() as s:
        if s.get(Run, run_id) is None:
            raise HTTPException(404, "组会不存在")
        meetings = _meetings_of(s, [run_id])[run_id]
    return _pick_meeting(meetings)


def _pick_meeting(meetings: list[dict]) -> dict | None:
    """当前会议：状态未结束的最新一个；都结束了就退到最新的那场。"""
    if not meetings:
        return None
    active = [item for item in meetings
              if item["status"] not in (MEETING_COMPLETED, MEETING_ABANDONED)]
    return (active or meetings)[-1]


def _meetings_of(s, run_ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {run_id: [] for run_id in run_ids}
    if not run_ids:
        return out
    # 只取列表要用的列。整实体加载会连 state_json（单场可达上百 KB）一起读进
    # ORDER BY 的结果集，会议一多就把 SQLite 推到落临时存储的路径上 ——
    # 历史故障就是列表到 15 场以上时进程报 "unable to open database file"。
    rows = (
        s.query(
            Meeting.id,
            Meeting.run_id,
            Meeting.node_id,
            Meeting.node_key,
            Meeting.protocol,
            Meeting.status,
            Meeting.phase,
            Meeting.round,
            Meeting.created_at,
        )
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
