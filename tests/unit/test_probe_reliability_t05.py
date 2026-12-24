"""Unit: T05 argv fidelity, fail-closed operators and structured probe results."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from se.probe import ProbeRunner

pytestmark = pytest.mark.unit

PY = sys.executable
OK = f'"{PY}" -c "print(\'deploy-ok\')"'
TICKET_ID = "T1.1-a1-N_t05"


def _block(
    probe: str | None,
    *,
    deploy: str | None = OK,
    tc_id: str = "TC-01",
) -> str:
    lines = [f"### {tc_id}", "requirement: REQ-01", "expected: observable"]
    if deploy is not None:
        lines.append(f"deploy_cmd: {deploy}")
    if probe is not None:
        lines.append(f"probe_cmd: {probe}")
    return "\n".join(lines) + "\n"


def _gate(
    tmp_path: Path,
    text: str | None,
    cases: list[str] | None = None,
    timeout_s: float = 10.0,
) -> tuple[int, Path, dict[str, Any]]:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    if text is not None:
        (artifacts / "test.md").write_text(text, encoding="utf-8")
    ticket: dict[str, Any] = {"id": TICKET_ID}
    if cases is not None:
        ticket["anchors"] = {"test_cases": cases}
    log_dir = tmp_path / "logs" / TICKET_ID
    code = ProbeRunner(timeout_s=timeout_s).run(ticket, tmp_path)
    report_path = log_dir / "probe-result.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    return code, log_dir, report


@pytest.mark.skipif(sys.platform != "win32", reason="Windows argv quoting")
def test_windows_quotes_unicode_spaces_and_multiline_argument_reach_child(
    tmp_path: Path,
) -> None:
    code = (
        "import sys; v = \\\"a b\\\"; assert v == 'a b'; "
        "assert sys.argv[1] == '你好'; assert sys.argv[2] == 'line1\\nline2'; print('OK-05')"
    )
    probe = f'"{PY}" -c "{code}" "你好" "line1\nline2"'
    exit_code, log_dir, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 0, report
    assert report["status"] == "passed"
    assert report["commands"][-1]["raw_exit_code"] == 0
    assert (log_dir / "stdout.log").read_text(encoding="utf-8").rstrip().endswith("OK-05")


def test_operator_characters_inside_quotes_remain_literal_arguments(tmp_path: Path) -> None:
    probe = f'"{PY}" -c "assert 2 > 1 and 1 < 2; print(\'a|b;c&d\')"'
    exit_code, _, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 0, report
    assert [entry["status"] for entry in report["commands"]] == ["passed", "passed"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native argv rules")
def test_windows_native_apostrophes_survive_in_unquoted_arguments(tmp_path: Path) -> None:
    expected = [r"C:\Users\O'Brien\project\file.txt", "O'Brien", "rock'n'roll"]
    code = f"import json, sys; assert sys.argv[1:] == {expected!r}; print('APOSTROPHE-OK')"
    probe = subprocess.list2cmdline([PY, "-c", code, *expected])
    exit_code, _, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 0, report
    assert report["status"] == "passed"
    assert report["commands"][-1]["raw_exit_code"] == 0


def test_leading_single_quotes_still_wrap_a_legacy_argument(tmp_path: Path) -> None:
    probe = f'"{PY}" -c \'print("single-quote-ok")\''
    exit_code, log_dir, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 0, report
    assert report["status"] == "passed"
    assert (log_dir / "stdout.log").read_text(encoding="utf-8").rstrip().endswith("single-quote-ok")


@pytest.mark.parametrize(
    "suffix",
    [
        " | findstr T05",
        " > t05-ignored.txt",
        " < t05-missing.txt",
        f' && "{PY}" -c "pass"',
        f' || "{PY}" -c "pass"',
        f' ; "{PY}" -c "pass"',
    ],
)
def test_unquoted_shell_operators_are_rejected_before_launch(tmp_path: Path, suffix: str) -> None:
    probe = f'"{PY}" -c "print(\'T05\')"' + suffix
    marker = tmp_path / "t05-deploy-must-not-run.txt"
    deploy = (
        f'"{PY}" -c "import sys; from pathlib import Path; '
        "Path(sys.argv[1]).write_text('ran', encoding='utf-8')\" "
        f'"{marker}"'
    )
    exit_code, log_dir, report = _gate(tmp_path, _block(probe, deploy=deploy), ["TC-01"])
    assert exit_code == 125
    assert report["status"] == "start_error"
    assert report["exit_code"] == 125
    assert "unsupported shell operator" in report["error"]
    assert len(report["commands"]) == 1
    rejected = report["commands"][0]
    assert rejected["stage"] == "probe" and rejected["field"] == "probe_cmd"
    assert rejected["status"] == "start_error"
    assert rejected["timed_out"] is False and rejected["raw_exit_code"] is None
    assert "unsupported shell operator" in (log_dir / "stderr.log").read_text(encoding="utf-8")
    assert not marker.exists()
    assert not (tmp_path / "t05-ignored.txt").exists()


def test_missing_executable_is_structured_and_does_not_echo_arguments(
    tmp_path: Path,
) -> None:
    secret = "super-secret-T05-value"
    probe = f'"T05_NO_SUCH_EXECUTABLE" --token {secret}'
    exit_code, log_dir, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 125
    assert report["status"] == "start_error"
    assert "executable not found" in report["error"]
    rejected = report["commands"][-1]
    assert rejected["status"] == "start_error"
    assert rejected["executable"] is None and rejected["timed_out"] is False
    diagnostic = (log_dir / "probe-result.json").read_text(encoding="utf-8")
    stderr_log = (log_dir / "stderr.log").read_text(encoding="utf-8")
    stdout_log = (log_dir / "stdout.log").read_text(encoding="utf-8")
    assert secret not in diagnostic
    assert secret not in stderr_log
    assert secret not in stdout_log
    assert "executable not found" in stderr_log
    assert "### T05_NO_SUCH_EXECUTABLE" in stdout_log


def test_nonzero_report_preserves_raw_code_stage_and_both_logs(tmp_path: Path) -> None:
    probe = (
        f'"{PY}" -c "import sys; print(\'out-marker\'); '
        "print('err-marker', file=sys.stderr); raise SystemExit(7)\""
    )
    exit_code, log_dir, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 7
    assert report["status"] == "nonzero"
    assert report["exit_code"] == 7 and report["error"] is None
    deploy, failed = report["commands"]
    assert (deploy["stage"], deploy["status"], deploy["runner_code"]) == (
        "deploy",
        "passed",
        0,
    )
    assert failed["test_case"] == "TC-01"
    assert (failed["stage"], failed["field"], failed["status"]) == (
        "probe",
        "probe_cmd",
        "nonzero",
    )
    assert (failed["runner_code"], failed["raw_exit_code"], failed["timed_out"]) == (
        7,
        7,
        False,
    )
    assert failed["executable"] == str(Path(PY).resolve())
    assert Path(failed["stdout_log"]) == (log_dir / "stdout.log").resolve()
    assert Path(failed["stderr_log"]) == (log_dir / "stderr.log").resolve()
    assert (log_dir / "stdout.log").read_text(encoding="utf-8").rstrip().endswith("out-marker")
    assert (log_dir / "stderr.log").read_text(encoding="utf-8").rstrip().endswith("err-marker")


def test_deploy_failure_reports_deploy_stage_and_skips_probe(tmp_path: Path) -> None:
    deploy = f'"{PY}" -c "print(\'deploy-out\'); raise SystemExit(6)"'
    marker = tmp_path / "t05-probe-must-not-run.txt"
    probe = (
        f'"{PY}" -c "import sys; from pathlib import Path; '
        "Path(sys.argv[1]).write_text('ran', encoding='utf-8')\" "
        f'"{marker}"'
    )
    exit_code, log_dir, report = _gate(tmp_path, _block(probe, deploy=deploy), ["TC-01"])
    assert exit_code == 6
    assert report["status"] == "nonzero"
    assert len(report["commands"]) == 1
    failed = report["commands"][0]
    assert (failed["stage"], failed["status"], failed["runner_code"]) == (
        "deploy",
        "nonzero",
        6,
    )
    assert not marker.exists()
    assert "deploy-out" in (log_dir / "stdout.log").read_text(encoding="utf-8")


def test_timeout_report_is_distinct_and_keeps_partial_output(tmp_path: Path) -> None:
    probe = f'"{PY}" -c "import time; print(\'before-timeout\', flush=True); time.sleep(30)"'
    started = time.monotonic()
    exit_code, log_dir, report = _gate(tmp_path, _block(probe), ["TC-01"], timeout_s=0.5)
    assert exit_code == 124
    assert time.monotonic() - started < 8.0
    assert report["status"] == "timeout"
    assert report["exit_code"] == 124
    failed = report["commands"][-1]
    assert (failed["stage"], failed["status"], failed["runner_code"]) == (
        "probe",
        "timeout",
        124,
    )
    assert failed["timed_out"] is True and failed["raw_exit_code"] is None
    assert "before-timeout" in (log_dir / "stdout.log").read_text(encoding="utf-8")


def test_natural_exit_124_is_nonzero_not_timeout(tmp_path: Path) -> None:
    probe = f'"{PY}" -c "raise SystemExit(124)"'
    exit_code, _, report = _gate(tmp_path, _block(probe), ["TC-01"])
    assert exit_code == 124
    assert report["status"] == "nonzero"
    failed = report["commands"][-1]
    assert (failed["status"], failed["raw_exit_code"], failed["timed_out"]) == (
        "nonzero",
        124,
        False,
    )


@pytest.mark.parametrize(
    ("text", "cases", "expected"),
    [
        (None, ["TC-01"], "artifacts/test.md is missing or unreadable"),
        (_block(OK), None, "ticket anchors.test_cases is missing or empty"),
        (_block(OK), ["TC-99"], "test case TC-99 is missing"),
        (_block(None), ["TC-01"], "probe_cmd is missing for TC-01"),
    ],
)
def test_structural_preflight_failures_have_report_and_stderr_reason(
    tmp_path: Path,
    text: str | None,
    cases: list[str] | None,
    expected: str,
) -> None:
    exit_code, log_dir, report = _gate(tmp_path, text, cases)
    assert exit_code == 125
    assert report["status"] == "start_error" and report["exit_code"] == 125
    assert expected in report["error"]
    assert expected in (log_dir / "stderr.log").read_text(encoding="utf-8")
    assert (log_dir / "stdout.log").is_file()


def test_late_missing_probe_field_prevents_deploy_side_effect(tmp_path: Path) -> None:
    marker = tmp_path / "t05-deploy-before-missing-probe.txt"
    deploy = (
        f'"{PY}" -c "import sys; from pathlib import Path; '
        "Path(sys.argv[1]).write_text('ran', encoding='utf-8')\" "
        f'"{marker}"'
    )
    exit_code, _, report = _gate(tmp_path, _block(None, deploy=deploy), ["TC-01"])
    assert exit_code == 125
    assert report["status"] == "start_error"
    assert "probe_cmd is missing for TC-01" in report["error"]
    assert len(report["commands"]) == 1
    rejected = report["commands"][0]
    assert (rejected["stage"], rejected["field"], rejected["status"]) == (
        "probe",
        "probe_cmd",
        "start_error",
    )
    assert not marker.exists()


def test_later_missing_case_prevents_earlier_case_side_effect(tmp_path: Path) -> None:
    marker = tmp_path / "t05-earlier-case-must-not-run.txt"
    command = (
        f'"{PY}" -c "import sys; from pathlib import Path; '
        "Path(sys.argv[1]).write_text('ran', encoding='utf-8')\" "
        f'"{marker}"'
    )
    exit_code, _, report = _gate(tmp_path, _block(command, deploy=command), ["TC-01", "TC-99"])
    assert exit_code == 125
    assert report["status"] == "start_error"
    assert "test case TC-99 is missing" in report["error"]
    assert report["commands"] == []
    assert not marker.exists()
