"""变更日志（changelog）：一次编排 / 一次运行里「谁在什么时候改了什么」。

工作流里最贵的错误不是写错代码，而是没人知道上一轮改了什么、为什么改。所以
changelog 不是界面上的一个说明栏，而是和产物一起落盘的记录：
- 每写一条就重写 `runs/<run>/artifacts/changelog.md`，交付时跟着产物一起走；
- 计划侧（编译、换类型、提交）和运行侧（节点、门、会议）都往同一张表写，
  画布与运行详情读的是同一份数据，不会各说各话。

`kind` 只区分来源域，`action` 是动词，`ref` 指回具体对象（节点 uid / 任务 uid /
产物名），`detail` 放人话级别的补充。
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.artifacts import writer
from app.config import settings
from app.db.base import session_scope
from app.db.models import ChangeLog

__all__ = ["ACTION", "KIND", "entries", "note", "record", "render_markdown", "write_markdown"]

KIND = ("plan", "node", "gate", "artifact", "task", "meeting", "run")
ACTION = (
    "created",
    "updated",
    "compiled",
    "committed",
    "started",
    "finished",
    "failed",
    "approved",
    "rejected",
    "retried",
    "wrote",
)


def record(
    session: Session,
    *,
    kind: str,
    action: str,
    title: str,
    run_id: str | None = None,
    plan_id: str | None = None,
    ref: str | None = None,
    detail: str | None = None,
    actor: str | None = None,
) -> ChangeLog:
    """写一条变更并同步刷新该 run 的 `changelog.md`。调用方负责提交事务。"""
    row = ChangeLog(
        run_id=run_id,
        plan_id=plan_id,
        kind=kind,
        action=action,
        title=title[:200],
        ref=(ref or None) and ref[:120],
        detail=(detail or None) and detail[:2000],
        actor=(actor or None) and actor[:120],
    )
    session.add(row)
    session.flush()
    if run_id:
        try:
            write_markdown(session, run_id)
        except OSError:
            # 落盘失败不该让整个工作流停下来：库里已经有这条记录了。
            row.detail = ((row.detail or "") + "（日志文件写入失败）")[:2000]
    return row


def note_node(
    node: dict,
    action: str,
    title: str,
    *,
    run_id: str,
    detail: str | None = None,
) -> bool:
    """节点级留痕：失败、转人工、完成都走这里，调用点不必各写一遍六个参数。"""
    return note(
        kind="node", action=action, title=title, run_id=run_id,
        ref=str(node.get("node_key") or ""), detail=detail,
        actor=str(node.get("type") or ""),
    )


def note(
    *,
    kind: str,
    action: str,
    title: str,
    run_id: str | None = None,
    plan_id: str | None = None,
    ref: str | None = None,
    detail: str | None = None,
    actor: str | None = None,
) -> bool:
    """工作流内部的一行调用：自己开事务写一条，错了不打断正在跑的节点。

    返回是否写成功——需要严格审计的调用方可以看返回值，普通调用方忽略。
    """
    try:
        with session_scope() as s:
            record(
                s,
                kind=kind,
                action=action,
                title=title,
                run_id=run_id,
                plan_id=plan_id,
                ref=ref,
                detail=detail,
                actor=actor,
            )
        return True
    except Exception:
        return False


def entries(
    session: Session,
    *,
    run_id: str | None = None,
    plan_id: str | None = None,
    limit: int = 200,
) -> list[ChangeLog]:
    """按时间倒序取变更；run 与 plan 都给时取并集（同一份编排的两侧记录）。"""
    stmt = select(ChangeLog)
    if run_id and plan_id:
        stmt = stmt.where((ChangeLog.run_id == run_id) | (ChangeLog.plan_id == plan_id))
    elif run_id:
        stmt = stmt.where(ChangeLog.run_id == run_id)
    elif plan_id:
        stmt = stmt.where(ChangeLog.plan_id == plan_id)
    stmt = stmt.order_by(ChangeLog.id.desc()).limit(max(1, min(limit, 1000)))
    return list(session.scalars(stmt))


def render_markdown(rows: Iterable[ChangeLog], *, title: str = "变更日志") -> str:
    lines = [f"# {title}", ""]
    lines.append("> 由工作流自动维护：计划侧（编译 / 接线 / 提交）与运行侧（节点 / 门 / 会议）")
    lines.append("> 的每次改动都记一行，按时间倒序。")
    lines.append("")
    items = list(rows)
    if not items:
        lines.append("（还没有任何变更）")
        lines.append("")
        return "\n".join(lines)
    for row in items:
        stamp = row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "—"
        who = f" · {row.actor}" if row.actor else ""
        target = f" · `{row.ref}`" if row.ref else ""
        lines.append(f"- **{stamp}** `{row.kind}/{row.action}` {row.title}{target}{who}")
        if row.detail:
            lines.append(f"  - {row.detail}")
    lines.append("")
    return "\n".join(lines)


def write_markdown(session: Session, run_id: str, *, title: str = "变更日志") -> Path:
    """把该 run 的变更渲染到 `runs/<run>/artifacts/changelog.md`。"""
    rows = entries(session, run_id=run_id, limit=1000)
    path = Path(settings.runs_dir) / run_id / "artifacts" / "changelog.md"
    writer.put_text(path, render_markdown(reversed(rows), title=title), run_id=run_id,
                    kind="changelog", writer="changelog", session=session)
    return path

