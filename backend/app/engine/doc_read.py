"""task.md 的读入口：文档优先、库行兜底（W4 第 3 步）。

写侧已收口到 ``FileDocStore``（``app/artifacts/store.py`` 只把正文交给它，自己补索引行），读侧
却还散在 ``Task`` 表上。这里给「一次运行的那几张任务」一个真源入口，并只在一个读点
（``app/api/runs/crud.py`` 的运行详情）先反转。

约定：文档不存在或解析不出任务行 → 原样返回库行（legacy run 行为不变）；文档里有的行，
``title``/``deps``/``design_section``/``test_cases`` 取文档（人改文档改的是这四列）；
``status``/``wave``/``node_key``/``assignee`` 取库——``render_task_doc`` 连 ``wave`` 都不渲染，
也写不出 ``running``；库里没有该行才回落文档；库里有、文档里没有的行追加末尾，不丢数据。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.artifacts.store import parse_front_matter
from app.engine.doc_store import content_hash, parse_tasks
from app.engine.doc_store_file import DocStoreError, FileDocStore

__all__ = ["TaskDocSnapshot", "read_task_doc", "task_rows"]

#: 文档能表达内容的列：人改文档改的就是这四列。
CONTENT_FIELDS = ("title", "deps", "design_section", "test_cases")
#: 执行态列：文档表达不了（或被执行改写），一律以库行为准。
EXECUTION_FIELDS = ("status", "wave", "node_key", "assignee")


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


def task_rows(run_id: str, fallback: Iterable[Any] | None = None) -> tuple[dict[str, Any], ...]:
    """运行任务行：文档优先、库行补执行态；``fallback`` 是 ``Task`` 行或已拍平的 dict。"""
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
    """文档出内容、库出执行态；库行缺失时逐列回落文档。"""
    row = dict(db or _empty(str(task.get("task_uid") or "")))
    role = str(task.get("assignee") or "").strip()
    row["task_uid"] = str(task.get("task_uid") or row["task_uid"])
    row["title"] = str(task.get("title") or row["title"])
    row["deps"] = _list(task.get("deps"))
    row["design_section"] = task.get("design_section") or None
    row["test_cases"] = _list(task.get("test_cases"))
    if db is None:
        row["assignee"] = {"role": role} if role else {}
        row["status"] = str(task.get("status") or "pending")
        row["wave"] = _int(task.get("wave"))
        row["node_key"] = "dev"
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
