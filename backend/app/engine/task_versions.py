"""任务内容的版本留档。

为什么单独一层：任务会随迭代演进（改标题、改描述、改验收、改依赖），
用户需要看到「这条任务现在是 v1.3.0」并能翻回历史。它和 ``PlanSnapshot`` 是两件事：

- ``PlanSnapshot``：整张计划图被冻结一次（校验通过 / 提交运行），版本属于「计划」；
- ``PlanTaskVersion``：单条任务被改过几次，版本属于「任务内容」。

版本号用三段式（``major.minor.patch``，显示成 ``v1.0.0``）：

- ``patch`` 文字类改动（标题、描述、验收、工作量、优先级）；
- ``minor`` 结构类改动（依赖、设计章节、角色、行为节点），进位时 patch 归零；
- ``major`` 手动升（恢复历史版本、重新生成），进位时 minor / patch 归零。

``version`` 整数列仍然保留，它是「第几版」的序号，唯一键 ``(task_id, version)``
与历史排序都靠它 —— 三段式版本号可能重复（比如手动指定），不适合做键。
"""
from __future__ import annotations

from datetime import timezone

from sqlalchemy.orm import Session

from app.db.models import PlanTask, PlanTaskVersion

# 参与版本比对与留档的字段：只放「内容」，不放 order_index / created_at 这类排版属性。
FIELDS = (
    "title",
    "description",
    "deps_json",
    "design_section",
    "acceptance_json",
    "role_key",
    "node_key",
    "effort",
    "priority",
)

# 结构性字段：这些变了算「接口变了」，升 minor；其余算文字修订，升 patch。
STRUCT_FIELDS = ("deps_json", "design_section", "role_key", "node_key")

SEMVER_FIELDS = ("major", "minor", "patch")


def label(major: int, minor: int, patch: int) -> str:
    return f"{int(major)}.{int(minor)}.{int(patch)}"


def iso_utc(value) -> str | None:
    """库里存的是 UTC 裸时间，序列化时必须带时区，否则浏览器会当本地时间解释。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def task_label(task: PlanTask) -> str:
    return label(task.major or 1, task.minor or 0, task.patch or 0)


def _plain(value):
    """JSON 列取出后统一成 list，避免 None 与 [] 造成假变更。"""
    return list(value or [])


def content(task: PlanTask) -> dict:
    data = {}
    for field in FIELDS:
        value = getattr(task, field)
        data[field] = _plain(value) if field.endswith("_json") else value
    return data


def row_content(row: PlanTaskVersion) -> dict:
    return content(row)  # 字段名与 PlanTask 一致，可直接复用


def latest(session: Session, task: PlanTask) -> PlanTaskVersion | None:
    return (
        session.query(PlanTaskVersion)
        .filter(PlanTaskVersion.task_id == task.id)
        .order_by(PlanTaskVersion.version.desc())
        .first()
    )


def changed_fields(session: Session, task: PlanTask) -> tuple[str, ...]:
    """当前内容与最后一版相比改了哪些字段（没有历史时视为全部改了）。"""
    previous = latest(session, task)
    if previous is None:
        return FIELDS
    now, before = content(task), row_content(previous)
    return tuple(field for field in FIELDS if now[field] != before[field])


def differs(session: Session, task: PlanTask) -> bool:
    """当前内容与该任务最后一版是否不同（没有历史时视为不同）。"""
    return bool(changed_fields(session, task))


def next_version(
    task: PlanTask, fields: tuple[str, ...], *, major: bool = False
) -> tuple[int, int, int]:
    """按改动字段推下一版三段式版本号。"""
    cur_major = int(task.major or 1)
    cur_minor = int(task.minor or 0)
    cur_patch = int(task.patch or 0)
    if major:
        return cur_major + 1, 0, 0
    if any(field in STRUCT_FIELDS for field in fields):
        return cur_major, cur_minor + 1, 0
    return cur_major, cur_minor, cur_patch + 1


def record(
    session: Session,
    task: PlanTask,
    *,
    created_by: str = "user",
    note: str | None = None,
) -> PlanTaskVersion:
    """把任务当前内容按现有版本号留一档（不升版）。"""
    row = PlanTaskVersion(
        plan_id=task.plan_id,
        task_id=task.id,
        task_uid=task.task_uid,
        version=int(task.version or 1),
        major=int(task.major or 1),
        minor=int(task.minor or 0),
        patch=int(task.patch or 0),
        created_by=created_by,
        note=note,
        **content(task),
    )
    session.add(row)
    return row


def bump(
    session: Session,
    task: PlanTask,
    *,
    created_by: str = "user",
    note: str | None = None,
    major: bool = False,
) -> str:
    """内容有变才升版并留档，返回新的版本标签（如 ``"1.0.1"``）。

    无变化时不动版本、也不写重复行 —— 否则「打开抽屉点了保存」也会刷出一个版本，
    历史很快就没法看了。
    """
    fields = changed_fields(session, task)
    if not fields:
        return task_label(task)
    task.version = int(task.version or 1) + 1
    task.major, task.minor, task.patch = next_version(task, fields, major=major)
    record(session, task, created_by=created_by, note=note)
    return task_label(task)


def list_rows(session: Session, plan_id: str, task_uid: str) -> list[PlanTaskVersion]:
    return (
        session.query(PlanTaskVersion)
        .filter(
            PlanTaskVersion.plan_id == plan_id,
            PlanTaskVersion.task_uid == task_uid,
        )
        .order_by(PlanTaskVersion.version.desc())
        .all()
    )


def version_row(
    session: Session, plan_id: str, task_uid: str, version: int
) -> PlanTaskVersion | None:
    return (
        session.query(PlanTaskVersion)
        .filter(
            PlanTaskVersion.plan_id == plan_id,
            PlanTaskVersion.task_uid == task_uid,
            PlanTaskVersion.version == version,
        )
        .one_or_none()
    )


def version_dict(row: PlanTaskVersion, *, include_body: bool = False) -> dict:
    data = {
        "version": row.version,
        "label": label(row.major or 1, row.minor or 0, row.patch or 0),
        "task_uid": row.task_uid,
        "title": row.title,
        "created_by": row.created_by,
        "note": row.note,
        "created_at": iso_utc(row.created_at),
    }
    if include_body:
        data.update(
            {
                "description": row.description,
                "deps": _plain(row.deps_json),
                "design_section": row.design_section,
                "acceptance": _plain(row.acceptance_json),
                "role_key": row.role_key,
                "node_key": row.node_key,
                "effort": row.effort,
                "priority": row.priority,
            }
        )
    return data
