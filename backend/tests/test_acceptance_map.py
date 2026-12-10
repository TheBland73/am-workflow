"""验收清单：结构、测试文件 SHA、pytest 可收集性与规划期闸门。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.config import settings
from app.db.base import init_db
from app.engine import acceptance, plan_commit

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def _manifest(**case_changes) -> dict:
    case = {
        "ac_id": "AC-01",
        "required": True,
        "requirement": "R1",
        "title": "示例",
        "given": "给定",
        "when": "当",
        "then": "则",
        "probe": {
            "cmd": [
                "python", "-m", "pytest",
                "tests/test_gates.py::test_approve_marks_gate_done_and_run_running", "-q",
            ],
            "cwd": "backend",
            "timeout_s": 180,
            "expect_exit": 0,
        },
        "cases": [{
            "case": "tests/test_gates.py::test_approve_marks_gate_done_and_run_running",
            "sha256": "0" * 64,
        }],
        "evidence": ["exit_code"],
        "evidence_packages": ["2026-01-01/demo-record"],
    }
    case.update(case_changes)
    return {
        "schema_version": 1,
        "template_key": "sdlc_v1",
        "version": 1,
        "requirements": [{"id": "R1", "title": "供应商配置"}],
        "acceptance_cases": [case],
    }


def test_repository_manifest_is_complete_and_collectable() -> None:
    manifest, problems = acceptance.load_manifest("sdlc_v1", REPO_ROOT)
    assert problems == []
    assert manifest is not None
    assert len(manifest["acceptance_cases"]) >= 6
    assert all(case["required"] for case in manifest["acceptance_cases"])
    assert acceptance.validate_manifest(manifest, base_dir=REPO_ROOT, collect=True) == []


def test_required_ac_without_probe_is_rejected() -> None:
    manifest = _manifest()
    manifest["acceptance_cases"][0].pop("probe")
    manifest["acceptance_cases"][0].pop("cases")
    problems = acceptance.validate_manifest(manifest, base_dir=REPO_ROOT, collect=False)
    assert any(".probe 缺失" in item for item in problems)
    assert any(".cases 必须是非空数组" in item for item in problems)


def test_required_ac_without_evidence_package_is_rejected() -> None:
    manifest = _manifest()
    manifest["acceptance_cases"][0].pop("evidence_packages")
    problems = acceptance.validate_manifest(manifest, base_dir=REPO_ROOT, collect=False)
    assert any(".evidence_packages 必须是非空数组" in item for item in problems)


def test_evidence_package_path_must_be_record_shaped() -> None:
    manifest = _manifest(evidence_packages=["../escape"])
    problems = acceptance.validate_manifest(manifest, base_dir=REPO_ROOT, collect=False)
    assert any(".evidence_packages[0] 不匹配" in item for item in problems)


def test_case_sha_mismatch_is_rejected() -> None:
    problems = acceptance.validate_manifest(_manifest(), base_dir=REPO_ROOT, collect=False)
    assert any(".sha256 与测试文件不符" in item for item in problems)


def test_plan_commit_blocks_when_switch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "acceptance_map", "on")
    monkeypatch.setattr(
        acceptance, "validate_for_commit", lambda *args, **kwargs: ["AC-01 缺少探针"],
    )
    with pytest.raises(plan_commit.PlanCommitError) as caught:
        plan_commit.commit_plan("missing-plan", mode="run")
    assert caught.value.reason == "MISSING_RUNTIME_PROBE"
    assert caught.value.details["problems"] == ["AC-01 缺少探针"]


def test_plan_commit_skips_validation_when_switch_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_db()
    monkeypatch.setattr(settings, "acceptance_map", "off")

    def boom(*args, **kwargs):
        raise AssertionError("开关关闭时不得读取验收清单")

    monkeypatch.setattr(acceptance, "validate_for_commit", boom)
    with pytest.raises(plan_commit.PlanCommitError) as caught:
        plan_commit.commit_plan("missing-plan", mode="run")
    assert caught.value.reason == "plan_not_found"


def test_acceptance_check_cli_reports_repository_manifest() -> None:
    spec = importlib.util.spec_from_file_location(
        "acceptance_check_under_test", TOOLS / "acceptance_check.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(["--check", "--no-collect"]) == 0
    assert module.main([]) == 2
