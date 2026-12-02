"""文档漂移只读比对（W4 第 1 步）。

三方数据：

- 文档：``runs/<run_id>/artifacts/task.md`` 里解析出的任务行；
- 计划期：``plan_tasks`` 表（``PlanTask``）；
- 运行期：``tasks`` 表（``Task``）。

本模块只做纯函数：输入是 Markdown 字符串和 dict 行，输出 :class:`DriftReport`；
不读盘、不连库、不写任何文件。命令行入口在 ``tools/doc_drift.py``。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.engine.tasks import parse_tasks

THREE_WAY = "three_way"
DOC_TASK = "doc_task"
DOC_PLAN = "doc_plan"
DOC_ONLY = "doc_only"

COMPARABILITY_LABEL = {
    THREE_WAY: "三方",
    DOC_TASK: "文档/Task（无 PlanTask）",
    DOC_PLAN: "文档/PlanTask（无 Task）",
    DOC_ONLY: "仅文档",
}


@dataclass(frozen=True)
class TaskView:
    """一条任务在某一侧的投影；只保留能对齐的字段。"""

    task_uid: str
    title: str
    acceptance: int
    node_uid: str | None
    order: int
    source: str


@dataclass
class DriftReport:
    """一个 run 的比对结果；字段都是纯数据，可直接 JSON 化。"""

    run_id: str
    plan_id: str | None
    comparability: str
    counts: dict[str, int]
    doc_only_ids: list[str]
    db_only_ids: list[str]
    ids: dict[str, dict[str, list[str]]]
    titles: dict[str, list[dict[str, Any]]]
    acceptance: dict[str, list[dict[str, Any]]]
    node_binding: dict[str, Any]
    order: dict[str, dict[str, Any]]
    duplicates: dict[str, list[str]]
    notes: list[str] = field(default_factory=list)

    def categories(self) -> dict[str, int]:
        """按「一条漂移只记一次」归类的计数。"""
        renamed = {
            item["task_uid"]
            for items in self.titles.values()
            for item in items
        }
        acceptance = {
            item["task_uid"]
            for items in self.acceptance.values()
            for item in items
        }
        order = set(self.order["doc_vs_plan"].get("displaced") or [])
        node = {
            item["task_uid"]
            for item in self.node_binding.get("mismatches") or []
        } | {
            item["task_uid"]
            for item in self.node_binding.get("plan_bound_run_missing") or []
        } | {
            item["task_uid"]
            for item in self.node_binding.get("plan_node_missing") or []
        }
        duplicates = {
            uid for uids in self.duplicates.values() for uid in uids
        }
        return {
            "id_doc_only": len(self.doc_only_ids),
            "id_db_only": len(self.db_only_ids),
            "renamed": len(renamed),
            "acceptance": len(acceptance),
            "order": len(order),
            "node_binding": len(node),
            "duplicates": len(duplicates),
        }

    @property
    def drift_total(self) -> int:
        return sum(self.categories().values())

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "comparability": self.comparability,
            "comparability_label": COMPARABILITY_LABEL.get(
                self.comparability, self.comparability
            ),
            "counts": self.counts,
            "ids": {
                "doc_only": self.doc_only_ids,
                "db_only": self.db_only_ids,
                "pairs": self.ids,
            },
            "titles": self.titles,
            "acceptance": self.acceptance,
            "node_binding": self.node_binding,
            "order": self.order,
            "duplicates": self.duplicates,
            "categories": self.categories(),
            "drift_total": self.drift_total,
            "notes": self.notes,
        }


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _json_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def doc_task_views(
    markdown: str,
    node_uids: Mapping[str, str | None] | None = None,
) -> list[TaskView]:
    """从 task.md 正文解析任务；解析本身复用 ``app.engine.tasks.parse_tasks``。

    ``node_uids`` 是给未来格式预留的：当前 task.md 的 HTML 注释里没有节点字段，
    所以 CLI 不传，文档侧 ``node_uid`` 恒为 None。
    """
    bindings = node_uids or {}
    views: list[TaskView] = []
    for index, item in enumerate(parse_tasks(markdown)):
        uid = _text(item.get("task_uid"))
        views.append(
            TaskView(
                task_uid=uid,
                title=_text(item.get("title")),
                acceptance=len(item.get("test_cases") or []),
                node_uid=_text(bindings.get(uid)) or None,
                order=index,
                source="doc",
            )
        )
    return views


def plan_task_views(rows: Sequence[Mapping[str, Any]]) -> list[TaskView]:
    """把 ``plan_tasks`` 行转成统一投影；兼容 JSON 已解析与未解析两种输入。"""
    views: list[TaskView] = []
    for index, row in enumerate(rows):
        raw_acceptance = row.get("acceptance_json")
        if raw_acceptance is None:
            raw_acceptance = row.get("acceptance")
        views.append(
            TaskView(
                task_uid=_text(row.get("task_uid")),
                title=_text(row.get("title")),
                acceptance=len(_json_list(raw_acceptance)),
                node_uid=_text(row.get("node_uid")) or None,
                order=_int(row.get("order_index"), index),
                source="plan",
            )
        )
    return views


def run_task_views(
    rows: Sequence[Mapping[str, Any]],
    node_uids: Mapping[str, str | None] | None = None,
) -> list[TaskView]:
    """把 ``tasks`` 行转成统一投影。

    ``Task`` 没有 ``node_uid`` 与 ``order_index``：节点绑定从运行节点的
    ``config_json`` 反查；顺序用行下标近似（plan 提交时按 ``order_index`` 插入）。
    """
    bindings = node_uids or {}
    views: list[TaskView] = []
    for index, row in enumerate(rows):
        uid = _text(row.get("task_uid"))
        raw_acceptance = row.get("test_cases_json")
        if raw_acceptance is None:
            raw_acceptance = row.get("test_cases")
        views.append(
            TaskView(
                task_uid=uid,
                title=_text(row.get("title")),
                acceptance=len(_json_list(raw_acceptance)),
                node_uid=_text(bindings.get(uid)) or None,
                order=index,
                source="run",
            )
        )
    return views


def _by_uid(views: Sequence[TaskView]) -> dict[str, TaskView]:
    out: dict[str, TaskView] = {}
    for view in views:
        if view.task_uid and view.task_uid not in out:
            out[view.task_uid] = view
    return out


def _duplicate_ids(views: Sequence[TaskView]) -> list[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for view in views:
        if view.task_uid in seen:
            duplicates.add(view.task_uid)
        seen.add(view.task_uid)
    return sorted(duplicates)


def _id_diff(left: Sequence[TaskView], right: Sequence[TaskView]) -> dict[str, list[str]]:
    left_ids = {view.task_uid for view in left if view.task_uid}
    right_ids = {view.task_uid for view in right if view.task_uid}
    return {
        "left_only": sorted(left_ids - right_ids),
        "right_only": sorted(right_ids - left_ids),
    }


def _renamed(
    left: Sequence[TaskView], right: Sequence[TaskView]
) -> list[dict[str, str]]:
    left_by = _by_uid(left)
    right_by = _by_uid(right)
    out: list[dict[str, str]] = []
    for uid in sorted(set(left_by) & set(right_by)):
        if left_by[uid].title != right_by[uid].title:
            out.append(
                {
                    "task_uid": uid,
                    "left": left_by[uid].title,
                    "right": right_by[uid].title,
                }
            )
    return out


def _acceptance_diff(
    left: Sequence[TaskView], right: Sequence[TaskView]
) -> list[dict[str, Any]]:
    left_by = _by_uid(left)
    right_by = _by_uid(right)
    out: list[dict[str, Any]] = []
    for uid in sorted(set(left_by) & set(right_by)):
        if left_by[uid].acceptance != right_by[uid].acceptance:
            out.append(
                {
                    "task_uid": uid,
                    "left": left_by[uid].acceptance,
                    "right": right_by[uid].acceptance,
                }
            )
    return out


def _order_key(view: TaskView) -> tuple[int, str]:
    return (view.order, view.task_uid)


def _order_diff(
    left: Sequence[TaskView],
    right: Sequence[TaskView],
    left_label: str,
    right_label: str,
) -> dict[str, Any]:
    left_by = _by_uid(left)
    right_by = _by_uid(right)
    common = set(left_by) & set(right_by)
    if not common:
        return {"available": False, "reason": f"{left_label} 与 {right_label} 没有共同任务"}
    left_order = [
        view.task_uid
        for view in sorted((left_by[uid] for uid in common), key=_order_key)
    ]
    right_order = [
        view.task_uid
        for view in sorted((right_by[uid] for uid in common), key=_order_key)
    ]
    rank = {uid: index for index, uid in enumerate(right_order)}
    inversions = 0
    for i, uid in enumerate(left_order):
        for other in left_order[i + 1:]:
            if rank[uid] > rank[other]:
                inversions += 1
    right_index = {uid: index for index, uid in enumerate(right_order)}
    displaced = [
        uid for index, uid in enumerate(left_order) if right_index[uid] != index
    ]
    return {
        "available": True,
        "inversions": inversions,
        "displaced": displaced,
        "left_order": left_order,
        "right_order": right_order,
    }


def _node_binding(
    doc: Sequence[TaskView],
    plan: Sequence[TaskView],
    run: Sequence[TaskView],
    plan_node_uids: Sequence[str] | None = None,
) -> dict[str, Any]:
    doc_bound = {view.task_uid: view.node_uid for view in doc if view.node_uid}
    plan_bound = {view.task_uid: view.node_uid for view in plan if view.node_uid}
    run_bound = {view.task_uid: view.node_uid for view in run if view.node_uid}
    run_ids = {view.task_uid for view in run if view.task_uid}
    mismatches: list[dict[str, str]] = []
    pairs = (
        ("doc_vs_plan", doc_bound, plan_bound),
        ("doc_vs_run", doc_bound, run_bound),
        ("plan_vs_run", plan_bound, run_bound),
    )
    for pair, left, right in pairs:
        for uid in sorted(set(left) & set(right)):
            if left[uid] != right[uid]:
                mismatches.append(
                    {
                        "pair": pair,
                        "task_uid": uid,
                        "left": left[uid] or "",
                        "right": right[uid] or "",
                    }
                )
    plan_bound_run_missing = [
        {"task_uid": uid, "node_uid": plan_bound[uid]}
        for uid in sorted(plan_bound)
        if uid in run_ids and uid not in run_bound
    ]
    plan_node_missing: list[dict[str, str]] = []
    plan_node_known: int | None = None
    if plan_node_uids is not None:
        known = {str(uid).strip() for uid in plan_node_uids if str(uid).strip()}
        plan_node_known = len(known)
        plan_node_missing = [
            {"task_uid": view.task_uid, "node_uid": view.node_uid or ""}
            for view in plan
            if view.node_uid and view.node_uid not in known
        ]
    return {
        "doc_total": len(doc),
        "doc_covered": len(doc_bound),
        "plan_bound": len(plan_bound),
        "run_bound": len(run_bound),
        "plan_node_known": plan_node_known,
        "mismatches": mismatches,
        "plan_bound_run_missing": plan_bound_run_missing,
        "plan_node_missing": plan_node_missing,
        "note": "task.md 当前格式不写 node_uid；未显式传入 doc_node_uids 时文档侧覆盖为 0",
    }


def compare_run(
    run_id: str,
    doc_text: str,
    *,
    plan_tasks: Sequence[Mapping[str, Any]] = (),
    run_tasks: Sequence[Mapping[str, Any]] = (),
    node_uids: Mapping[str, str | None] | None = None,
    doc_node_uids: Mapping[str, str | None] | None = None,
    plan_node_uids: Sequence[str] | None = None,
    plan_id: str | None = None,
) -> DriftReport:
    """纯函数：比对一份 task.md 与同一 run 的 PlanTask/Task 行。"""
    doc = doc_task_views(doc_text, doc_node_uids)
    plan = plan_task_views(plan_tasks)
    run = run_task_views(run_tasks, node_uids)
    if plan and run:
        comparability = THREE_WAY
    elif plan:
        comparability = DOC_PLAN
    elif run:
        comparability = DOC_TASK
    else:
        comparability = DOC_ONLY

    doc_ids = {view.task_uid for view in doc if view.task_uid}
    plan_ids = {view.task_uid for view in plan if view.task_uid}
    run_ids = {view.task_uid for view in run if view.task_uid}
    db_ids = plan_ids | run_ids
    doc_only_ids = sorted(doc_ids - db_ids)
    db_only_ids = sorted(db_ids - doc_ids)

    ids = {
        "doc_vs_plan": _id_diff(doc, plan),
        "doc_vs_run": _id_diff(doc, run),
        "plan_vs_run": _id_diff(plan, run),
    }
    titles = {
        "doc_vs_plan": _renamed(doc, plan),
        "doc_vs_run": _renamed(doc, run),
        "plan_vs_run": _renamed(plan, run),
    }
    acceptance = {
        "doc_vs_plan": _acceptance_diff(doc, plan),
        "doc_vs_run": _acceptance_diff(doc, run),
        "plan_vs_run": _acceptance_diff(plan, run),
    }
    order = {
        "doc_vs_plan": _order_diff(doc, plan, "文档", "PlanTask"),
        "doc_vs_run": _order_diff(doc, run, "文档", "Task"),
    }
    node_binding = _node_binding(doc, plan, run, plan_node_uids)

    notes: list[str] = []
    if doc and not doc_node_uids:
        notes.append("task.md 当前格式不承载 node_uid，节点绑定只能比对 PlanTask/Task/PlanNode")
    if doc and not plan:
        notes.append(
            "该 run 没有 PlanTask（plan_id 为空或计划行已删），"
            "只能做文档与 Task 的二方比对"
        )
    if doc and not run:
        notes.append("该 run 没有 Task 行，只能做文档与 PlanTask 的二方比对")
    if plan and not run:
        notes.append("该 run 有 PlanTask 但没有 Task 行（计划已提交但运行期行缺失）")
    if not doc:
        notes.append("task.md 中没有解析到任务行（需要 `- [ ] 标题 <!-- id: ... -->` 格式）")

    counts = {
        "doc": len(doc),
        "plan": len(plan),
        "run": len(run),
        "doc_acceptance": sum(view.acceptance for view in doc),
        "plan_acceptance": sum(view.acceptance for view in plan),
        "run_acceptance": sum(view.acceptance for view in run),
    }
    duplicates = {
        "doc": _duplicate_ids(doc),
        "plan": _duplicate_ids(plan),
        "run": _duplicate_ids(run),
    }
    return DriftReport(
        run_id=run_id,
        plan_id=plan_id,
        comparability=comparability,
        counts=counts,
        doc_only_ids=doc_only_ids,
        db_only_ids=db_only_ids,
        ids=ids,
        titles=titles,
        acceptance=acceptance,
        node_binding=node_binding,
        order=order,
        duplicates=duplicates,
        notes=notes,
    )


def summarize(reports: Sequence[DriftReport]) -> dict[str, Any]:
    """跨 run 汇总：可比性分布 + 分类漂移数。"""
    comparability = dict.fromkeys(COMPARABILITY_LABEL, 0)
    categories = {
        "id_doc_only": 0,
        "id_db_only": 0,
        "renamed": 0,
        "acceptance": 0,
        "order": 0,
        "node_binding": 0,
        "duplicates": 0,
    }
    for report in reports:
        comparability[report.comparability] = comparability.get(report.comparability, 0) + 1
        for key, value in report.categories().items():
            categories[key] = categories.get(key, 0) + value
    return {
        "scanned": len(reports),
        "comparability": comparability,
        "categories": categories,
        "drift_total": sum(categories.values()),
    }
