"""共用小函数：模板、产物正文、输入产物、任务行读写。"""

from __future__ import annotations

from app.artifacts.store import (
    parse_front_matter,
    read_artifact,
)
from app.db.base import session_scope
from app.db.models import AgentTemplate, Task
from app.engine.doc_read import role_of
from app.engine.doc_read import task_rows as doc_task_rows


def _agent_template(role_key: str) -> dict | None:
    with session_scope() as s:
        row = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).first()
        if row is None:
            return None
        return {
            "role_key": row.role_key,
            "name": row.name,
            "system_prompt": row.system_prompt,
            "tools_json": list(row.tools_json or []),
            "max_steps": row.max_steps,
        }


def _artifact_body(run_id: str, kind: str) -> str:
    raw = read_artifact(run_id, kind)
    if raw is None:
        return ""
    _meta, body = parse_front_matter(raw)
    return body.strip()


def _input_artifacts(run_id: str, kinds: list[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for kind in kinds:
        body = _artifact_body(run_id, kind)
        if body:
            out.append((kind, body))
    return out


def _task_row(run_id: str, task_uid: str) -> dict | None:
    """dev 自己那条任务：验收项/角色走读入口，文档里改了验收标准立刻生效。"""
    with session_scope() as s:
        row = (
            s.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == task_uid)
            .one_or_none()
        )
    fallback = [row] if row is not None else None
    for view in doc_task_rows(run_id, fallback):
        if view["task_uid"] != task_uid:
            continue
        return {
            "task_uid": view["task_uid"], "title": view["title"],
            "deps": list(view["deps"]), "design_section": view["design_section"],
            "test_cases": list(view["test_cases"]), "wave": view["wave"],
            "status": view["status"], "role_key": role_of(view["assignee"]),
        }
    return None


def _mark_task(run_id: str, task_uid: str, status: str) -> None:
    with session_scope() as s:
        row = (
            s.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == task_uid)
            .one_or_none()
        )
        if row:
            row.status = status
