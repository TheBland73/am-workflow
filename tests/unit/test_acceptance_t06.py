"""T06 public contract: independent authorship, runtime checks, tamper refusal."""

from __future__ import annotations

from pathlib import Path

import pytest

from se.acceptance import (
    AcceptanceError,
    freeze_contract,
    revise_contract,
    run_acceptance,
    verify_contract,
)

DEPLOY = 'python -c "import sys; sys.exit(0)"'
LIVE = (
    'python -c "import subprocess, sys; r = subprocess.run('
    "[sys.executable, 'app.py'], capture_output=True, text=True); "
    "sys.exit(0 if r.returncode == 0 and r.stdout.strip() == 'ok' else 1)\""
)
STATIC = (
    'python -c "from pathlib import Path; '
    "assert \\\"print('ok')\\\" in Path('app.py').read_text()\""
)


def _case(probe: str = LIVE, expected: str = "stdout ok", extra: str = "") -> str:
    return (
        "### TC-01\n\nrequirement: REQ-01\npreconditions: 独立 worktree\n"
        f"input: 启动 app.py\nexpected: {expected}\ndeploy_cmd: {DEPLOY}\nprobe_cmd: {probe}\n"
        + extra
    )


def _fixture(tmp_path: Path, text: str | None = None, cases: list[str] | None = None):
    run_dir = tmp_path / "run"
    (run_dir / "artifacts").mkdir(parents=True)
    (run_dir / "artifacts" / "test.md").write_text(text or _case(), encoding="utf-8")
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    (worktree / "app.py").write_text("print('ok')\n", encoding="utf-8")
    tasks = [
        {
            "id": "T1",
            "kind": "coding",
            "anchors": {"design_section": "1", "test_cases": cases or ["TC-01"]},
        }
    ]
    return run_dir, worktree, tasks


def test_only_tester_freezes_and_real_runtime_evidence_is_recorded(tmp_path: Path) -> None:
    run_dir, worktree, tasks = _fixture(tmp_path)
    with pytest.raises(AcceptanceError, match="must not author"):
        freeze_contract(run_dir, tasks, author="coder")
    contract, state = freeze_contract(run_dir, tasks, author="tester")
    task = {"id": "T1"}
    ticket = {"id": "T1-a1-N_code", "attempt_no": 1, "worktree": str(worktree)}
    verdict = run_acceptance(run_dir, {"acceptance": state}, task, ticket, timeout_s=20)
    assert contract["items"][0]["verification_mode"] == "runtime"
    assert verdict["passed"] is True
    evidence = __import__("json").loads(
        (run_dir / verdict["items"][0]["evidence"]).read_text("utf-8")
    )
    assert evidence["exit_code"] == 0 and evidence["probe_cmd"] == LIVE
    assert evidence["runner"]["status"] == "passed"
    assert evidence["runner"]["commands"][-1]["raw_exit_code"] == 0
    assert evidence["runner"]["commands"][-1]["stdout_log"].endswith("stdout.log")
    assert evidence["recorded_by"].startswith("acceptance verifier")


def test_real_command_turns_red_when_behavior_is_wrong(tmp_path: Path) -> None:
    run_dir, worktree, tasks = _fixture(tmp_path)
    _, state = freeze_contract(run_dir, tasks)
    ticket = {"id": "T1-a2-N_fix", "attempt_no": 2, "worktree": str(worktree)}
    (worktree / "app.py").write_text("print('wrong')\n", encoding="utf-8")
    red = run_acceptance(run_dir, {"acceptance": state}, {"id": "T1"}, ticket, timeout_s=20)
    assert red["passed"] is False and "TC-01" in red["reason"]
    (worktree / "app.py").write_text("print('ok')\n", encoding="utf-8")
    repaired = {"id": "T1-a3-N_fix", "attempt_no": 3, "worktree": str(worktree)}
    green = run_acceptance(run_dir, {"acceptance": state}, {"id": "T1"}, repaired, timeout_s=20)
    assert green["passed"] is True
    assert green["evidence"] != red["evidence"]


@pytest.mark.parametrize(
    "text, message",
    [
        (_case(STATIC), "static-only"),
        (_case(expected="代码已实现"), "placeholder"),
        (
            _case(
                extra="### TC-02\nrequirement: REQ-02\npreconditions: x\ninput: y\n"
                "expected: z\ndeploy_cmd: " + DEPLOY + "\nprobe_cmd: " + LIVE + "\n"
            ),
            "unmapped",
        ),
        (
            _case(LIVE, expected="ok", extra="### TC-02\nrequirement: REQ-02\n"),
            "missing acceptance field",
        ),
    ],
)
def test_static_placeholder_and_unmapped_checks_are_rejected(
    tmp_path: Path, text: str, message: str
) -> None:
    run_dir, _, tasks = _fixture(tmp_path, text=text)
    with pytest.raises(AcceptanceError, match=message):
        freeze_contract(run_dir, tasks)
    assert not (run_dir / "acceptance" / "contract.json").exists()


def test_implementer_cannot_rewrite_frozen_test_and_tester_revision_is_audited(
    tmp_path: Path,
) -> None:
    run_dir, worktree, tasks = _fixture(tmp_path)
    _, state = freeze_contract(run_dir, tasks)
    test_path = run_dir / "artifacts" / "test.md"
    test_path.write_text(_case(STATIC), encoding="utf-8")
    tampered = run_acceptance(
        run_dir,
        {"acceptance": state},
        {"id": "T1"},
        {"id": "T1-a1-N_code", "attempt_no": 1, "worktree": str(worktree)},
        timeout_s=20,
    )
    assert tampered["passed"] is False and "sha256 mismatch" in tampered["reason"]
    assert not (run_dir / "acceptance" / "evidence").exists()
    revised = "# 需求澄清：允许返回 Ok\n" + _case()
    with pytest.raises(AcceptanceError, match="must not revise"):
        revise_contract(
            run_dir,
            {"acceptance": state},
            revised,
            revised_by="fixer",
            reason="尝试降低门槛",
            tasks=tasks,
        )
    pointer = revise_contract(
        run_dir,
        {"acceptance": state},
        revised,
        revised_by="tester",
        reason="需求澄清 REQ-01",
        tasks=tasks,
    )
    assert pointer["sha256"] != state["sha256"]
    verify_contract(run_dir, {"acceptance": pointer})
    revisions = (run_dir / "acceptance" / "revisions.jsonl").read_text("utf-8").splitlines()
    assert len(revisions) == 2 and "需求澄清 REQ-01" in revisions[-1]
    frozen = run_acceptance(
        run_dir,
        {"acceptance": pointer},
        {"id": "T1"},
        {"id": "T1-a2-N_fix", "attempt_no": 2, "worktree": str(worktree)},
        timeout_s=20,
    )
    assert frozen["passed"] is True


def test_changed_frozen_script_is_detected_separately_from_test_md(tmp_path: Path) -> None:
    project = tmp_path / "project"
    script = project / "tests" / "verify_app.py"
    script.parent.mkdir(parents=True)
    script.write_text("print('differences')\n", encoding="utf-8")
    run_dir, worktree, tasks = _fixture(tmp_path, text=_case(probe="python tests/verify_app.py"))
    (worktree / "tests").mkdir()
    (worktree / "tests" / "verify_app.py").write_text("print('differences')\n", encoding="utf-8")
    _, state = freeze_contract(run_dir, tasks, project_root=project)
    (worktree / "tests" / "verify_app.py").write_text("print('masked')\n", encoding="utf-8")
    verdict = run_acceptance(
        run_dir,
        {"acceptance": state},
        {"id": "T1"},
        {"id": "T1-a1-N_code", "attempt_no": 1, "worktree": str(worktree)},
        timeout_s=20,
    )
    assert verdict["passed"] is False
    assert "frozen verification file changed" in verdict["reason"]
