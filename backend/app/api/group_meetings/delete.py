"""删除面：清理运行目录与关联记录。"""

from __future__ import annotations

import contextlib
import shutil

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from app import storage
from app.db.base import session_scope
from app.db.models import (
    Artifact,
    Conversation,
    ConversationMessage,
    DecisionPoint,
    Event,
    Gate,
    Meeting,
    MeetingIntervention,
    MeetingParticipant,
    MeetingTurn,
    Node,
    NodeAttempt,
    Plan,
    Run,
    Task,
)
from app.engine.orchestrator import orchestrator

from .meeting_defaults import (
    router,
)

# 非终态 run 需要先让调度器撒手；终态 finished/failed/stopped 不会再有写入循环。
PURGE_BLOCKED = ("created", "running", "paused", "waiting_human")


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
