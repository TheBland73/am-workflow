"""文档漂移只读比对的核心函数测试（W4 第 1 步）。

夹具在 ``specs/fixtures/doc-drift/``：完全一致 / 标题改名 / 库里多一条。
测试只读 JSON 与 Markdown，不建库、不写 runs。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.engine.doc_drift import compare_run, summarize

FIXTURES = Path(__file__).resolve().parents[2] / "specs" / "fixtures" / "doc-drift"


def _fixture(name: str) -> tuple[str, dict]:
    root = FIXTURES / name
    data = json.loads((root / "db.json").read_text(encoding="utf-8"))
    return (root / "task.md").read_text(encoding="utf-8"), data


def _report(name: str):
    doc, data = _fixture(name)
    return compare_run(
        name,
        doc,
        plan_tasks=data["plan_tasks"],
        run_tasks=data["run_tasks"],
        node_uids=data["node_uids"],
        plan_node_uids=data.get("plan_nodes"),
        plan_id=data["plan_id"],
    )


def test_consistent_fixture_has_no_drift() -> None:
    report = _report("consistent")
    assert report.comparability == "three_way"
    assert report.counts["doc"] == 2
    assert report.counts["plan"] == 2
    assert report.counts["run"] == 2
    assert report.categories() == {
        "id_doc_only": 0,
        "id_db_only": 0,
        "renamed": 0,
        "acceptance": 0,
        "order": 0,
        "node_binding": 0,
        "duplicates": 0,
    }
    assert report.drift_total == 0


def test_renamed_title_is_detected() -> None:
    report = _report("renamed")
    assert report.categories()["renamed"] == 1
    assert report.titles["doc_vs_plan"] == [
        {"task_uid": "T1", "left": "实现账号登录", "right": "实现登录"}
    ]
    assert report.titles["doc_vs_run"] == [
        {"task_uid": "T1", "left": "实现账号登录", "right": "实现登录"}
    ]
    assert report.drift_total == 1


def test_db_extra_task_is_detected() -> None:
    report = _report("db-extra")
    assert report.db_only_ids == ["T2"]
    assert report.doc_only_ids == []
    assert report.categories()["id_db_only"] == 1
    assert report.ids["doc_vs_plan"]["right_only"] == ["T2"]
    assert report.drift_total == 1


def test_doc_extra_task_is_detected() -> None:
    doc = (
        "# 任务\n\n"
        "- [ ] A <!-- id: T1; test-cases: TC-1 -->\n"
        "- [ ] C <!-- id: T3; test-cases: TC-3 -->\n"
    )
    plan = [{"task_uid": "T1", "title": "A", "acceptance": ["TC-1"]}]
    run = [{"task_uid": "T1", "title": "A", "test_cases": ["TC-1"]}]
    report = compare_run("doc-extra", doc, plan_tasks=plan, run_tasks=run)
    assert report.doc_only_ids == ["T3"]
    assert report.categories()["id_doc_only"] == 1
    assert report.ids["doc_vs_plan"]["left_only"] == ["T3"]


def test_acceptance_count_and_node_binding_are_detected() -> None:
    doc = (
        "- [ ] A <!-- id: T1; test-cases: TC-1 -->\n"
        "- [ ] B <!-- id: T2; test-cases: TC-2 -->\n"
    )
    plan = [
        {
            "task_uid": "T2",
            "title": "B",
            "acceptance": ["TC-2"],
            "node_uid": "N2",
            "order_index": 0,
        },
        {
            "task_uid": "T1",
            "title": "A",
            "acceptance": ["TC-1"],
            "node_uid": "N1",
            "order_index": 1,
        },
    ]
    run = [
        {"task_uid": "T1", "title": "A", "test_cases": []},
        {"task_uid": "T2", "title": "B", "test_cases": ["TC-2"]},
    ]
    report = compare_run(
        "node-order",
        doc,
        plan_tasks=plan,
        run_tasks=run,
        node_uids={"T1": "N9", "T2": "N2"},
    )
    assert report.categories()["acceptance"] == 1
    assert report.categories()["node_binding"] == 1
    assert report.node_binding["mismatches"] == [
        {"pair": "plan_vs_run", "task_uid": "T1", "left": "N1", "right": "N9"}
    ]
    assert report.order["doc_vs_plan"]["inversions"] == 1
    assert report.order["doc_vs_plan"]["displaced"] == ["T1", "T2"]


def test_order_change_is_detected_when_counts_match() -> None:
    doc = (
        "- [ ] A <!-- id: T1; test-cases: TC-1 -->\n"
        "- [ ] B <!-- id: T2; test-cases: TC-2 -->\n"
    )
    plan = [
        {"task_uid": "T2", "title": "B", "acceptance": ["TC-2"], "order_index": 0},
        {"task_uid": "T1", "title": "A", "acceptance": ["TC-1"], "order_index": 1},
    ]
    run = [
        {"task_uid": "T1", "title": "A", "test_cases": ["TC-1"]},
        {"task_uid": "T2", "title": "B", "test_cases": ["TC-2"]},
    ]
    report = compare_run("order", doc, plan_tasks=plan, run_tasks=run)
    assert report.categories()["order"] == 2
    assert report.order["doc_vs_plan"]["inversions"] == 1


def test_doc_node_uids_hook_covers_document_side() -> None:
    doc = "- [ ] A <!-- id: T1; test-cases: TC-1 -->\n"
    plan = [{"task_uid": "T1", "title": "A", "acceptance": ["TC-1"], "node_uid": "N1"}]
    run = [{"task_uid": "T1", "title": "A", "test_cases": ["TC-1"]}]
    report = compare_run(
        "doc-node",
        doc,
        plan_tasks=plan,
        run_tasks=run,
        node_uids={"T1": "N1"},
        doc_node_uids={"T1": "N1"},
    )
    assert report.node_binding["doc_covered"] == 1
    assert report.node_binding["mismatches"] == []


def test_missing_plan_node_is_detected() -> None:
    doc = "- [ ] A <!-- id: T1; test-cases: TC-1 -->\n"
    plan = [
        {
            "task_uid": "T1",
            "title": "A",
            "acceptance": ["TC-1"],
            "node_uid": "N404",
        }
    ]
    report = compare_run("missing-node", doc, plan_tasks=plan, plan_node_uids=["N1"])
    assert report.node_binding["plan_node_missing"] == [
        {"task_uid": "T1", "node_uid": "N404"}
    ]
    assert report.categories()["node_binding"] == 1


def test_fixture_manifest_matches_reports() -> None:
    manifest = json.loads(
        (FIXTURES / "expected.json").read_text(encoding="utf-8")
    )
    reports = [_report(name) for name in manifest["fixtures"]]
    summary = summarize(reports)
    assert summary["scanned"] == manifest["runs"]
    assert summary["comparability"]["three_way"] == manifest["three_way"]
    assert summary["drift_total"] == manifest["drift_total"]
    for name, expected in manifest["fixtures"].items():
        report = _report(name)
        assert report.drift_total == expected["drift_total"]
        for category, count in expected.items():
            if category != "drift_total":
                assert report.categories()[category] == count
