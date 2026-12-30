"""Unit tests for evaluation checks in ``se.contracts.check_schema``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from se.contracts import check_schema
from se.evaluation import canonical_hash, default_evaluation_plan, version_of

pytestmark = pytest.mark.unit

GOAL: dict[str, Any] = {
    "schema_version": "se.evaluation.goal.v1",
    "goal_id": "goal-0001",
    "idea": "eval schema",
    "confirmed_goals": [{"id": "G-01", "statement": "目标"}],
    "scope": {"in": ["eval"], "out": []},
    "constraints": [{"id": "CON-01", "statement": "约束"}],
    "decision_criteria": [{"id": "DC-01", "statement": "标准"}],
    "acceptance_expectations": [{"id": "AE-01", "statement": "验收"}],
    "clarifications": [],
    "open_questions": [],
}
REPORT_HEADINGS = (
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
)
HD_HEADINGS = ("## 决定", "## 理由", "## 豁免的问题与接受的风险", "## 下游约束", "## 对应自动评价")


def _report(eval_id: str, version: str = "se.evaluation.report.v1") -> str:
    head = (
        f"report_type: evaluation\nreport_version: {version}\n"
        f"evaluation_id: {eval_id}\n\n# 多智能体评价报告\n\n"
    )
    return head + "\n\n".join(f"{h}\n\n内容。" for h in REPORT_HEADINGS) + "\n"


def _hd_md() -> str:
    return "# 人工决定报告\n\n" + "\n\n".join(f"{h}\n\n内容。" for h in HD_HEADINGS) + "\n"


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _minimal_run(tmp_path: Path) -> Path:
    root = tmp_path / "run"
    (root / "artifacts").mkdir(parents=True)
    _write_json(root / "targets" / "goal.json", GOAL)
    plan = default_evaluation_plan(2)
    _write_json(root / "evaluations" / "eval-0001" / "plan.json", plan)
    _write_text(root / "evaluations" / "eval-0001" / "evaluation.md", _report("eval-0001"))
    _write_text(root / "evaluations" / "eval-0001" / "human-decisions" / "hd-0001.md", _hd_md())
    return root


def test_valid_minimal_evaluation_fixture(tmp_path: Path):
    root = _minimal_run(tmp_path)
    assert check_schema(root) == []
    assert version_of(GOAL) and canonical_hash(GOAL).startswith("sha256:")


def test_invalid_record_and_unknown_paths_are_findings(tmp_path: Path):
    root = _minimal_run(tmp_path)
    bad_plan = default_evaluation_plan(2)
    bad_plan["max_revisions"] = -1
    _write_json(root / "evaluations" / "eval-0001" / "plan.json", bad_plan)
    _write_text(root / "evaluations" / "eval-0001" / "extra.txt", "bad\n")
    findings = check_schema(root)
    assert any(f["file"] == "evaluations/eval-0001/plan.json" for f in findings)
    assert any(f["file"] == "evaluations/eval-0001/extra.txt" for f in findings)


def test_report_and_human_decision_template_checks(tmp_path: Path):
    root = _minimal_run(tmp_path)
    _write_text(
        root / "evaluations" / "eval-0001" / "evaluation.md",
        _report("eval-0001", "se.evaluation.report.v2"),
    )
    _write_text(
        root / "evaluations" / "eval-0001" / "human-decisions" / "hd-0001.md",
        "# 人工决定\n\n## 决定\n",
    )
    findings = check_schema(root)
    assert any(f["file"] == "evaluations/eval-0001/evaluation.md" for f in findings)
    assert any(f["file"].endswith("hd-0001.md") for f in findings)


def test_malformed_evaluation_json_does_not_crash(tmp_path: Path):
    root = _minimal_run(tmp_path)
    _write_text(root / "targets" / "goal.json", "{not json\n")
    findings = check_schema(root)
    assert any(f["file"] == "targets/goal.json" for f in findings)
