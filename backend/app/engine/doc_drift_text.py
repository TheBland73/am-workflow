"""文档漂移的文本渲染：与比对逻辑分开，避免单文件超结构审计上限。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.engine.doc_drift import (
    COMPARABILITY_LABEL,
    DOC_ONLY,
    DOC_PLAN,
    DOC_TASK,
    THREE_WAY,
    DriftReport,
)


def _preview(items: Sequence[str], limit: int = 8) -> str:
    shown = list(items)[:limit]
    suffix = f" ... 另有 {len(items) - limit} 条" if len(items) > limit else ""
    return ", ".join(shown) + suffix


def render_report(report: DriftReport, *, detail_limit: int = 8) -> str:
    """人读文本：一行一个维度，漂移明细另起缩进行。"""
    counts = report.counts
    label = COMPARABILITY_LABEL.get(report.comparability, report.comparability)
    lines = [
        "",
        f"[{report.run_id}] plan={report.plan_id or '-'}  可比性={label}",
        (
            f"  任务数：文档 {counts['doc']} / PlanTask {counts['plan']} / "
            f"Task {counts['run']}；验收条数 "
            f"{counts['doc_acceptance']}/{counts['plan_acceptance']}/{counts['run_acceptance']}"
        ),
        (
            f"  id：文档独有 {len(report.doc_only_ids)}；库独有 {len(report.db_only_ids)}；"
            f"重复 文档 {len(report.duplicates['doc'])} / PlanTask "
            f"{len(report.duplicates['plan'])} / Task {len(report.duplicates['run'])}"
        ),
    ]
    renamed = sorted(
        {item["task_uid"] for items in report.titles.values() for item in items}
    )
    lines.append(f"  标题：改名 {len(renamed)}")
    acceptance = sorted(
        {item["task_uid"] for items in report.acceptance.values() for item in items}
    )
    lines.append(f"  验收：条数不一致 {len(acceptance)}")
    order_plan = report.order["doc_vs_plan"]
    order_run = report.order["doc_vs_run"]
    lines.append(
        "  顺序：文档/PlanTask 倒置 {}、错位 {}；文档/Task 倒置 {}、错位 {}".format(
            order_plan.get("inversions", 0) if order_plan.get("available") else "-",
            len(order_plan.get("displaced") or []) if order_plan.get("available") else "-",
            order_run.get("inversions", 0) if order_run.get("available") else "-",
            len(order_run.get("displaced") or []) if order_run.get("available") else "-",
        )
    )
    node = report.node_binding
    plan_node_missing = len(node.get("plan_node_missing") or [])
    plan_node_known = (
        "-" if node.get("plan_node_known") is None else str(node["plan_node_known"])
    )
    lines.append(
        "  节点：文档覆盖 {}/{}；PlanTask 已绑定 {}；Task 已绑定 {}；"
        "节点表 {}；不一致 {}；运行缺失 {}；PlanNode 缺失 {}".format(
            node["doc_covered"],
            node["doc_total"],
            node["plan_bound"],
            node["run_bound"],
            plan_node_known,
            len(node["mismatches"]),
            len(node["plan_bound_run_missing"]),
            plan_node_missing,
        )
    )
    lines.append(f"  漂移合计：{report.drift_total}")

    if report.drift_total:
        lines.extend(_detail_lines(report, detail_limit))

    for note in report.notes:
        lines.append(f"  注：{note}")
    return "\n".join(lines)


def _detail_lines(report: DriftReport, detail_limit: int) -> list[str]:
    lines: list[str] = []
    lines.extend(_id_lines(report, detail_limit))
    lines.extend(_title_lines(report, detail_limit))
    lines.extend(_acceptance_lines(report, detail_limit))
    lines.extend(_node_lines(report, detail_limit))
    lines.extend(_order_lines(report, detail_limit))
    lines.extend(_duplicate_lines(report, detail_limit))
    return lines


def _id_lines(report: DriftReport, detail_limit: int) -> list[str]:
    lines: list[str] = []
    if report.doc_only_ids:
        lines.append(f"    - 文档有、库里没有：{_preview(report.doc_only_ids, detail_limit)}")
    if report.db_only_ids:
        lines.append(f"    - 库里有、文档没有：{_preview(report.db_only_ids, detail_limit)}")
    return lines


def _title_lines(report: DriftReport, detail_limit: int) -> list[str]:
    lines: list[str] = []
    for group, items in report.titles.items():
        for item in items[:detail_limit]:
            lines.append(
                f"    - 改名 [{group}] {item['task_uid']}："
                f"{item['left']} -> {item['right']}"
            )
    return lines


def _acceptance_lines(report: DriftReport, detail_limit: int) -> list[str]:
    lines: list[str] = []
    for group, items in report.acceptance.items():
        for item in items[:detail_limit]:
            lines.append(
                f"    - 验收 [{group}] {item['task_uid']}："
                f"{item['left']} -> {item['right']} 条"
            )
    return lines


def _node_lines(report: DriftReport, detail_limit: int) -> list[str]:
    node = report.node_binding
    lines: list[str] = []
    for item in node["mismatches"][:detail_limit]:
        lines.append(
            f"    - 节点 [{item['pair']}] {item['task_uid']}："
            f"{item['left']} -> {item['right']}"
        )
    for item in node["plan_bound_run_missing"][:detail_limit]:
        lines.append(
            f"    - 节点运行缺失 {item['task_uid']}：PlanTask={item['node_uid']}"
        )
    for item in node.get("plan_node_missing") or []:
        lines.append(
            f"    - PlanNode 缺失 {item['task_uid']}：node_uid={item['node_uid']}"
        )
    return lines


def _order_lines(report: DriftReport, detail_limit: int) -> list[str]:
    order_plan = report.order["doc_vs_plan"]
    order_run = report.order["doc_vs_run"]
    lines: list[str] = []
    if order_plan.get("available") and order_plan.get("displaced"):
        lines.append(
            f"    - 顺序错位（文档/PlanTask）："
            f"{_preview(order_plan['displaced'], detail_limit)}"
        )
    if order_run.get("available") and order_run.get("displaced"):
        lines.append(
            f"    - 顺序错位（文档/Task，按行序近似）："
            f"{_preview(order_run['displaced'], detail_limit)}"
        )
    return lines


def _duplicate_lines(report: DriftReport, detail_limit: int) -> list[str]:
    lines: list[str] = []
    for source, uids in report.duplicates.items():
        if uids:
            lines.append(f"    - 重复 id（{source}）：{_preview(uids, detail_limit)}")
    return lines


def render_summary(summary: Mapping[str, Any]) -> str:
    comparability = summary["comparability"]
    categories = summary["categories"]
    return (
        "\n汇总：扫描 {scanned} 个 run（有 task.md）；三方 {three}；"
        "文档/Task {doc_task}；文档/PlanTask {doc_plan}；仅文档 {doc_only}。\n"
        "漂移 {drift} 条：id 仅文档 {id_doc_only} / id 仅库 {id_db_only} / "
        "改名 {renamed} / 验收 {acceptance} / 顺序 {order} / 节点 {node} / 重复 {dups}"
    ).format(
        scanned=summary["scanned"],
        three=comparability.get(THREE_WAY, 0),
        doc_task=comparability.get(DOC_TASK, 0),
        doc_plan=comparability.get(DOC_PLAN, 0),
        doc_only=comparability.get(DOC_ONLY, 0),
        drift=summary["drift_total"],
        id_doc_only=categories.get("id_doc_only", 0),
        id_db_only=categories.get("id_db_only", 0),
        renamed=categories.get("renamed", 0),
        acceptance=categories.get("acceptance", 0),
        order=categories.get("order", 0),
        node=categories.get("node_binding", 0),
        dups=categories.get("duplicates", 0),
    )
