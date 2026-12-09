"""探针判分：无执行不通过、硬门封顶、skipped 不算通过（S13 · 02 C3/C5）。

S17（02 C6）补写隔离与 SHA 篡改两条硬断言：agent 不能写验收资产，
测试文件哈希与规划期登记不一致直接触发 H3。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import ClassVar

import pytest

from app.config import settings
from app.engine.roles.handlers.gates import verify as verify_module
from app.engine.verification import junit, probes, scores
from app.engine.verification.scores import H1, H2, H3
from app.toolkit.registry import Toolbox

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


def test_skipped_required_ac_trips_h3_without_cosmetics() -> None:
    """真实报告里 ``counted_as_passed`` 永远是 False；skip 本身就必须触发 H3。"""
    result = scores.score_report([_row(status="skipped", counted_as_passed=False)])
    assert result["hard_gates"][H3] is True
    assert result["total"] <= scores.HARD_CAP


@pytest.mark.parametrize("rel", [
    "backend/tests/test_x.py",
    "specs/acceptance/sdlc_v1.json",
    "evidence/2026-12-09/s17-write-isolation/receipt.json",
])
def test_agent_cannot_write_test_files(tmp_path: Path, rel: str) -> None:
    """写隔离：验收资产只读，写即 ``POLICY_DENIED``，且不落盘。"""
    box = Toolbox(tmp_path, v2=True, guard=True, write_isolation=True)
    outcome = asyncio.run(box.execute("write_file", {"path": rel, "content": "篡改"}))
    assert outcome.is_error is True
    assert outcome.code == "E_POLICY_DENIED"
    assert "POLICY_DENIED" in outcome.output
    assert not (tmp_path / rel).exists()


def test_write_isolation_still_allows_reads(tmp_path: Path) -> None:
    """隔离只拦写；模型需要能读测试文件才能改实现。"""
    target = tmp_path / "backend" / "tests" / "test_x.py"
    target.parent.mkdir(parents=True)
    target.write_text("def test_y():\n    assert True\n", encoding="utf-8")
    box = Toolbox(tmp_path, v2=True, guard=True, write_isolation=True)
    outcome = asyncio.run(box.execute("read_file", {"path": "backend/tests/test_x.py"}))
    assert outcome.is_error is False
    assert "def test_y" in outcome.output


def test_write_isolation_can_be_exempted_for_ops(tmp_path: Path) -> None:
    box = Toolbox(tmp_path, v2=True, guard=True, write_isolation=False)
    outcome = asyncio.run(box.execute(
        "write_file", {"path": "specs/ops-note.md", "content": "运维说明"}))
    assert outcome.is_error is False
    assert (tmp_path / "specs" / "ops-note.md").is_file()


def test_test_file_sha_mismatch_fails_gate(tmp_path: Path, monkeypatch) -> None:
    """登记哈希与磁盘不一致 → H3，总分封顶 49。"""
    source = tmp_path / "backend" / "tests" / "test_x.py"
    source.parent.mkdir(parents=True)
    source.write_text("def test_y():\n    assert True\n", encoding="utf-8")
    manifest = {"acceptance_cases": [{
        "ac_id": "AC-01",
        "required": True,
        "probe": {"cmd": ["python", "-m", "pytest"], "cwd": "backend",
                  "timeout_s": 30, "expect_exit": 0},
        "cases": [{"case": "tests/test_x.py::test_y", "sha256": "0" * 64}],
    }]}
    monkeypatch.setattr(probes, "read_receipt",
                        lambda *args, **kwargs: dict(RECEIPT, status="passed"))

    report = probes.collect_report("run-sha", manifest, base_dir=tmp_path)
    row = report["rows"][0]
    assert row["sha_mismatch"] is True
    score = scores.score_report(report["rows"])
    assert score["hard_gates"][H3] is True
    assert score["total"] <= scores.HARD_CAP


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
