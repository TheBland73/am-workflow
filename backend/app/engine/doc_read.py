"""task.md 的读入口：文档有的行整行信文档、文档缺这行才回落库（W4 第 3 步）。

写侧已收口到 ``FileDocStore``（``app/artifacts/store.py`` 只把正文交给它，自己补索引行）。
W4d 只反转了运行详情一个读点：内容取文档，执行态（``status``/``wave``/``node_key``/
``assignee``）仍取库，因为当时的格式装不下这几列。W4e 把它们写进了文档
（``wave`` / ``status`` 补齐，新增 ``node-key``），所以这里可以整行交给文档：

- 文档里有这条任务 → 八列全取文档；空值（没写 ``design-section`` / ``wave: 0`` /
  空 ``assignee`` / 空 ``node-key``）逐列回落库，库里也没有才用默认值；
- 唯一的例外是 ``status``：勾选框只有 ``[ ]`` / ``[x]`` 两态，写不出 ``running`` /
  ``failed`` / ``skipped`` 这类执行态，所以文档说 ``pending`` 而库里是这些态时保留库值
  ——``[ ]`` 只说明"还没完成"，不是"没在跑"；文档说 ``done`` 或写了明确的 meta
  ``status`` 时按文档；
- 文档不存在／解析不出任务行 → 原样返回库行（legacy run 行为不变）；
- 库里有、文档里没有的行追加末尾，不丢数据。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.artifacts.store import parse_front_matter
from app.engine.doc_store import content_hash, parse_tasks
from app.engine.doc_store_file import DocStoreError, FileDocStore

__all__ = ["TaskDocSnapshot", "read_task_doc", "role_of", "task_rows"]

#: 文档与库对齐后由文档说话的列，顺序与 ``render_task_line`` 的 meta 一致。
DOC_COLUMNS = (
    "title", "deps", "design_section", "test_cases",
    "assignee", "wave", "status", "node_key",
)

#: 勾选框表达不了的执行态：库里是这些值时，文档的 ``[ ]`` 只是"还没完成"，不是"没在跑"。
_EXECUTION_ONLY = frozenset(
    {"running", "failed", "skipped", "waiting_human", "blocked", "cancelled"}
)


@dataclass(frozen=True, slots=True)
class TaskDocSnapshot:
    """一份 task.md 的只读快照：``content_hash`` 算磁盘原文，可直接当 patch 的乐观锁。"""

    run_id: str
    exists: bool
    body: str
    tasks: tuple[dict[str, Any], ...]
    content_hash: str


def read_task_doc(run_id: str) -> TaskDocSnapshot:
    """读一次 ``<run>/artifacts/task.md``；没有就返回 ``exists=False``，不抛异常。"""
    try:
        raw = FileDocStore().read(run_id)
    except DocStoreError:
        return TaskDocSnapshot(
            run_id=run_id, exists=False, body="", tasks=(), content_hash=""
        )
    _meta, body = parse_front_matter(raw)
    return TaskDocSnapshot(
        run_id=run_id,
        exists=True,
        body=body,
        tasks=tuple(parse_tasks(body)),
        content_hash=content_hash(raw),
    )


def role_of(assignee: Mapping[str, Any] | None) -> str:
    """``assignee`` 里的角色键：文档行是 ``role``，计划期旧行是 ``role_key``，兜底 dev。"""
    data = assignee or {}
    return str(data.get("role") or data.get("role_key") or "dev")


def task_rows(run_id: str, fallback: Iterable[Any] | None = None) -> tuple[dict[str, Any], ...]:
    """运行任务行：文档有的行整行信文档，缺行回落库；``fallback`` 是 ``Task`` 行或 dict。"""
    base = [_from_row(row) for row in (fallback or ())]
    snapshot = read_task_doc(run_id)
    if not snapshot.tasks:
        return tuple(base)
    by_uid = {row["task_uid"]: row for row in base if row["task_uid"]}
    merged: list[dict[str, Any]] = []
    for task in snapshot.tasks:
        uid = str(task.get("task_uid") or "")
        merged.append(_merge(task, by_uid.pop(uid, None)))
    # 文档还没收编的库行：原样接在后面，宁多勿丢。
    merged.extend(by_uid.values())
    return tuple(merged)


def _from_row(row: Any) -> dict[str, Any]:
    """把 ORM ``Task`` 行或已拍平的 dict 归一成同一套键。"""
    if isinstance(row, Mapping):
        source: Mapping[str, Any] = row
    else:
        source = {
            "task_uid": getattr(row, "task_uid", ""),
            "title": getattr(row, "title", ""),
            "deps": getattr(row, "deps_json", None),
            "design_section": getattr(row, "design_section", None),
            "test_cases": getattr(row, "test_cases_json", None),
            "assignee": getattr(row, "assignee_json", None),
            "wave": getattr(row, "wave", 0),
            "status": getattr(row, "status", ""),
            "node_key": getattr(row, "node_key", ""),
        }
    out = _empty(str(source.get("task_uid") or ""))
    out["title"] = str(source.get("title") or "")
    out["deps"] = _list(source.get("deps"))
    out["design_section"] = source.get("design_section") or None
    out["test_cases"] = _list(source.get("test_cases"))
    out["assignee"] = dict(source.get("assignee") or {})
    out["wave"] = _int(source.get("wave"))
    out["status"] = str(source.get("status") or "pending")
    out["node_key"] = str(source.get("node_key") or "dev")
    return out


def _merge(task: Mapping[str, Any], db: Mapping[str, Any] | None) -> dict[str, Any]:
    """文档行整行说话；文档留空的列回落库行，库里也没有就用默认值。"""
    row = dict(db) if db else _empty(str(task.get("task_uid") or ""))
    row["task_uid"] = str(task.get("task_uid") or row["task_uid"])
    row["title"] = str(task.get("title") or row["title"])
    row["deps"] = _list(task.get("deps"))
    row["design_section"] = task.get("design_section") or row["design_section"]
    row["test_cases"] = _list(task.get("test_cases"))
    role = str(task.get("assignee") or "").strip()
    if role:
        current = dict(row["assignee"])
        # 角色一致就保留库里的附带信息（``phase`` 之类文档装不下的列），不一致以文档为准。
        row["assignee"] = current if role_of(current) == role else {"role": role}
    wave = _int(task.get("wave"))
    if wave:
        row["wave"] = wave
    node_key = str(task.get("node_key") or "").strip()
    if node_key:
        row["node_key"] = node_key
    status = str(task.get("status") or "").strip()
    if status and not (status == "pending" and row["status"] in _EXECUTION_ONLY):
        row["status"] = status
    return row


def _empty(task_uid: str = "") -> dict[str, Any]:
    return {"task_uid": task_uid, "title": "", "deps": [], "design_section": None, "test_cases": [],
            "assignee": {}, "wave": 0, "status": "pending", "node_key": "dev"}


def _list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(item) for item in (value or [])]


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
