"""探针判分：无执行不通过、硬门封顶、skipped 不算通过（S13 · 02 C3/C5）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import ClassVar

import pytest

from app.config import settings
from app.engine.roles.handlers.gates import verify as verify_module
from app.engine.verification import junit, probes, scores
from app.engine.verification.scores import H1, H2, H3

RECEIPT = {
    "cmd": ["python", "-m", "pytest", "tests/test_x.py::test_y", "-q"],
    "cwd": "backend",
    "exit_code": 0,
    "duration_ms": 120,
    "ac_ids": ["AC-01"],
    "sha256": "a" * 64,
}


class _FakeRC:
    run_id = "run-probe"
    slots: ClassVar[dict] = {}

    def tasks_of(self, slot_key: str) -> list[dict]:
        return []


def _row(**over) -> dict:
    base = {
        "ac_id": "AC-01",
        "required": True,
        "title": "示例验收",
        "mapped": True,
        "registered_cases": ["tests/test_x.py::test_y"],
        "missing_registered": [],
        "receipt": dict(RECEIPT),
        "status": "passed",
        "exit_code": 0,
        "expect_exit": 0,
        "runs": 1,
        "consistent": True,
        "collected": 1,
        "skipped": 0,
        "sha_mismatch": False,
        "counted_as_passed": False,
        "policy_denied": 0,
        "undeclared_deps": 0,
        "timeouts": 0,
    }
    base.update(over)
    return base


@pytest.mark.asyncio
async def test_verify_fails_without_execution(monkeypatch) -> None:
    """on 模式只有文本、没有 receipt / 探针执行 → fail，而不是按工件子串放行。"""
    monkeypatch.setattr(settings, "verify_probe", "on")
    monkeypatch.setattr(
        verify_module.probes, "collect_report",
        lambda *args, **kwargs: {"run_id": "run-probe", "rows": [
            _row(status="not_run", receipt=None, exit_code=None, runs=0,
                 consistent=False, collected=0)]},
    )
    result = await verify_module.verify_handler(_FakeRC())
    assert result.verdict == "fail"
    assert result.details["score"]["required_passed"] == 0


def test_hard_gate_caps_score_at_49() -> None:
    result = scores.score_report([_row(status="failed", exit_code=1)])
    assert result["hard_gates"][H2] is True
    assert result["total"] == 49
    assert result["tier"] == scores.TIER_FAIL
    assert result["dimensions"]["correctness"] == 0


def test_skipped_case_counts_as_not_passed() -> None:
    result = scores.score_report([
        _row(status="skipped", counted_as_passed=True, skipped=1, collected=1)])
    assert result["hard_gates"][H3] is True
    assert result["required_passed"] == 0
    assert result["total"] <= scores.HARD_CAP


def test_h1_fires_when_required_ac_has_no_probe() -> None:
    result = scores.score_report([_row(mapped=False, registered_cases=[], receipt=None,
                                       status="not_run", exit_code=None, runs=0)])
    assert result["hard_gates"][H1] is True


def test_junit_three_state_parser(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="3">
    <testcase classname="tests.test_x" name="test_ok" />
    <testcase classname="tests.test_x" name="test_bad"><failure message="x" /></testcase>
    <testcase classname="tests.test_x" name="test_skip"><skipped message="s" /></testcase>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )
    parsed = junit.parse_junit(path)
    assert parsed["ok"] is True
    assert parsed["collected"] == 3
    assert parsed["cases"]["tests/test_x.py::test_ok"] == junit.PASSED
    assert parsed["cases"]["tests/test_x.py::test_bad"] == junit.FAILED
    assert parsed["cases"]["tests/test_x.py::test_skip"] == junit.SKIPPED
    assert junit.status_of(parsed, "tests/test_x.py::test_skip") == junit.SKIPPED
    assert junit.status_of(parsed, "tests/test_x.py::test_missing") is None


def test_probe_runner_writes_receipt(tmp_path: Path) -> None:
    run_id = "run-probe-write"
    ac = {
        "ac_id": "AC-99",
        "probe": {"cmd": [sys.executable, "-c", "print('ok')"],
                  "cwd": str(tmp_path), "timeout_s": 30, "expect_exit": 0},
        "cases": [],
    }
    receipt = probes.run_probe(run_id, ac, base_dir=tmp_path)
    stored = probes.read_receipt(run_id, "AC-99")
    assert stored is not None
    assert receipt["exit_code"] == 0
    for field in ("cmd", "cwd", "exit_code", "duration_ms", "ac_ids"):
        assert field in stored
    assert stored["ac_ids"] == ["AC-99"]
    # 没有登记用例就没有可判定的断言：不拿退出码 0 冒充通过。
    assert stored["status"] == "not_run"


@pytest.mark.asyncio
async def test_shadow_score_is_attached_without_blocking(monkeypatch) -> None:
    monkeypatch.setattr(settings, "verify_probe", "shadow")
    monkeypatch.setattr(
        verify_module.probes, "collect_report",
        lambda *args, **kwargs: {"run_id": "run-probe", "rows": [
            _row(status="not_run", receipt=None, exit_code=None, runs=0)]},
    )
    result = await verify_module.verify_handler(_FakeRC())
    # shadow：仍走旧的空 AC 判定（fail + empty_ac），探针分数只是附注。
    assert result.details["reason"] == "empty_ac"
    assert result.details["verification_score"]["total"] < scores.PASS_LINE
