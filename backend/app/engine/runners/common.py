"""共用小函数：模板、产物正文、输入产物、任务行读写。"""

from __future__ import annotations

from app.artifacts.store import (
    parse_front_matter,
    read_artifact,
)
from app.db.base import session_scope
from app.db.models import AgentTemplate, Task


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
    with session_scope() as s:
        row = (
            s.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == task_uid)
            .one_or_none()
        )
        if row is None:
            return None
        return {
            "task_uid": row.task_uid, "title": row.title, "deps": list(row.deps_json or []),
            "design_section": row.design_section, "test_cases": list(row.test_cases_json or []),
            "wave": row.wave, "status": row.status,
            "role_key": (row.assignee_json or {}).get("role_key") or "dev",
        }


def _mark_task(run_id: str, task_uid: str, status: str) -> None:
    with session_scope() as s:
        row = (
            s.query(Task)
            .filter(Task.run_id == run_id, Task.task_uid == task_uid)
            .one_or_none()
        )
        if row:
            row.status = status
