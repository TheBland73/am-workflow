"""共用小函数：模板、产物正文、输入产物、任务行读写。"""

from __future__ import annotations

import logging

from app.artifacts.store import (
    parse_front_matter,
    read_artifact,
)
from app.db.base import session_scope
from app.db.models import AgentTemplate, Task
from app.engine.cost import COST_SUMMARY_KIND, cost_summary
from app.engine.doc_read import read_task_doc, role_of
from app.engine.doc_read import task_rows as doc_task_rows
from app.engine.doc_store import DocPatchError, SetStatus
from app.engine.doc_store_file import DocConflictError, DocStoreError, FileDocStore

#: 文档层的日志口，与 ``plan_commit`` 用同一个名字：一次写回失败能按 logger 一把捞出来。
doc_logger = logging.getLogger("am-workflow.docstore")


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


def _input_artifacts(run_id: str, kinds: list[str], *,
                     inject: list[str] | None = None) -> list[tuple[str, str]]:
    """按顺序取输入工件正文。

    ``inject`` 是"有就注入"的附加工件（例如并行代理产出的 ``cost_summary``）：
    存在且正文非空才追加，已经在 ``kinds`` 里的不重复，缺失**静默跳过**——
    这类工件不属于必需输入，拿不到就由 prompt 写"未提供"，不把节点判失败。
    """
    out: list[tuple[str, str]] = []
    for kind in kinds:
        body = _artifact_body(run_id, kind)
        if body:
            out.append((kind, body))
    for kind in inject or []:
        if any(name == kind for name, _body in out):
            continue
        body = _artifact_body(run_id, kind)
        if not body and kind == COST_SUMMARY_KIND:
            # 成本摘要（P1-4）不落工件：按需从 attempt / 确认点 / 干预记录里现算，
            # 只读派生，拿不到就是空串（该段输入随之省略）。
            body = cost_summary(run_id)
        if body:
            out.append((kind, body))
    if not any(name == COST_SUMMARY_KIND for name, _body in out):
        # 成本摘要（P1-4）不落工件：按需从 attempt / 确认点 / 干预记录里现算，
        # 只读派生，拿不到就是空串（该段输入随之省略）。
        summary = cost_summary(run_id)
        if summary:
            out.append((COST_SUMMARY_KIND, summary))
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
    _write_status_back(run_id, task_uid, status)


def _write_status_back(run_id: str, task_uid: str, status: str) -> None:
    """改完库之后尽力把执行态写回 ``task.md``：失败只记 warning，绝不影响节点执行。

    文档是事实源，执行态不再只活在 ``Task`` 表里；但写回是**尽力**语义——文档缺失、
    文档里没有这个 uid、乐观锁冲突、读写/格式失败，全部吞掉。乐观锁冲突重读一次再试
    （另一个写者可能刚好改了别的行），其余情况重试也是同样的结果，不再多试。
    """
    store = FileDocStore()
    for attempt in range(2):
        try:
            snapshot = read_task_doc(run_id)
            if not snapshot.exists:
                doc_logger.warning(
                    "task.md 不存在，跳过状态写回：run_id=%s, task=%s, status=%s",
                    run_id, task_uid, status,
                )
                return
            index = next(
                (
                    position
                    for position, task in enumerate(snapshot.tasks)
                    if str(task.get("task_uid") or "") == task_uid
                ),
                None,
            )
            if index is None:
                doc_logger.warning(
                    "task.md 里找不到任务 %s，跳过状态写回：run_id=%s", task_uid, run_id
                )
                return
            store.patch(run_id, [SetStatus(index, status)], expected_hash=snapshot.content_hash)
            return
        except DocConflictError as exc:
            if attempt == 0:
                continue
            doc_logger.warning(
                "task.md 状态写回连续两次乐观锁冲突，跳过：run_id=%s, task=%s, status=%s（%s）",
                run_id, task_uid, status, exc,
            )
            return
        except (DocStoreError, DocPatchError) as exc:
            doc_logger.warning(
                "task.md 状态写回失败，跳过：run_id=%s, task=%s, status=%s（%s）",
                run_id, task_uid, status, exc,
            )
            return
