"""任务行与节点之间的桥接：文档优先的状态表、任务回退、任务 uid → 节点 key。

从 `failures.py` 拆出（行为零变化）：文档是读入口的事实源，所以这三个函数一律
"文档说就算文档的，没说才回落库"，写序先库后文档（同 ``runners.common._mark_task``）。
"""
from __future__ import annotations

from app.db.base import session_scope
from app.db.models import Task
from app.engine.doc_read import read_task_doc, task_rows


def _doc_first_status(run_id: str) -> dict[str, str]:
    """文档优先的任务状态表：文档写了 ``status`` 就是它，没写才回落库（legacy run 即库值）。"""
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
    return {str(row["task_uid"]): str(row["status"]) for row in task_rows(run_id, rows)}


def _revert_tasks(run_id: str, task_uids: list[str], status: str = "pending") -> list[str]:
    """把任务打回去：库与文档都改，返回真正动过的 uid。

    要不要动手由文档说了算（``_doc_first_status``）：只比 ``Task.status`` 时，「文档说 done、
    库说 pending」会被当成「已经回退过」而漏改，评审报告接着按 done 读。
    写序先库后文档（同 ``runners.common._mark_task``）：回退动作不能被文档写失败挡住，
    文档写回是尽力而为的投影，失败只 warning。
    """
    current = _doc_first_status(run_id)
    changed = [uid for uid in task_uids if current.get(uid) not in (None, status)]
    if not changed:
        return []
    with session_scope() as s:
        for uid in changed:
            row = s.query(Task).filter(Task.run_id == run_id, Task.task_uid == uid).one_or_none()
            if row is not None:
                row.status = status
    from app.engine.runners.common import _write_status_back

    for uid in changed:
        _write_status_back(run_id, uid, status)
    return changed


def _node_keys(run_id: str) -> dict[str, str]:
    """任务 uid → 承载它的节点 key：文档写了 ``node-key`` 就用文档的，没写才回落库。

    空串一律保留（调用方靠它判断"这行没指定节点"），不做默认值归一。
    """
    with session_scope() as s:
        rows = s.query(Task).filter(Task.run_id == run_id).all()
        keys = {str(row.task_uid): str(row.node_key or "") for row in rows}
    for task in read_task_doc(run_id).tasks:
        node_key = str(task.get("node_key") or "").strip()
        if node_key:
            keys[str(task.get("task_uid") or "")] = node_key
    return keys


class FailureTaskMixin:
    """任务 uid → 节点 key 的定位（角色层只认任务，编排器只认节点）。"""

    def _nodes_for_targets(self, run_id: str, targets: list[str],
                           nodes: list[dict]) -> list[str]:
        """任务 uid → 承载它的节点 key。

        角色层只认任务（"T3 不合格"），编排器只认节点（"dev_T3 要重跑"），这里做桥接。
        顺序：任务行的 node_key（文档优先） → 旧模板的 dev_<uid> → 同名节点。
        """
        by_key = {n["node_key"]: n for n in nodes}
        wanted: list[str] = []
        keys = _node_keys(run_id)
        for uid in targets:
            key = str(uid or "").strip()
            if not key:
                continue
            candidates = []
            if keys.get(key, "").strip():
                candidates.append(keys[key])
            candidates.extend([f"dev_{key}", key])
            for candidate in candidates:
                if candidate in by_key and candidate not in wanted:
                    wanted.append(candidate)
                    break
        return wanted
