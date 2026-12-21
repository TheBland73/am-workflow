"""Unit tests for ``se check <run-id>`` through the public CLI entry."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from se.cli import main

pytestmark = pytest.mark.unit


def _doc(
    doc_id: str,
    doc_type: str,
    role: str,
    version: str,
    depends: str,
    body: str,
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: {version}\ndepends_on: [{depends}]\nauthor_role: {role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def _write_run(root: Path) -> Path:
    run = root / "runs" / "run-60"
    art = run / "artifacts"
    art.mkdir(parents=True)
    files = {
        "discussion.md": _doc(
            "discussion",
            "discussion",
            "orchestrator",
            "11111111",
            "",
            "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: r\n  quote: q\n"
            "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n",
        ),
        "proposal.md": _doc(
            "proposal",
            "proposal",
            "pm",
            "22222222",
            "discussion@11111111",
            "## Context\nx\n## Proposed Solution\nx\n## ROI\nx\n## 决策依据\nx\n",
        ),
        "requirement.md": _doc(
            "requirement",
            "requirement",
            "pm",
            "33333333",
            "proposal@22222222, discussion@11111111",
            "## 背景与目标\nx\n## 核心用户故事\nx\n## Out of Scope\nx\n## 验收标准\nx\n",
        ),
        "spec.md": _doc(
            "spec",
            "spec",
            "pm",
            "44444444",
            "requirement@33333333",
            "## 1. 接口定义\nx\n## 2. 业务状态机与规则\nx\n## 3. 边界条件与错误码\nx\n",
        ),
        "design.md": _doc(
            "design",
            "design",
            "architect",
            "55555555",
            "spec@44444444",
            "## 1. 架构总览\nx\n## 1.2 子模块\ny\n## 2. 模块划分与依赖\nx\n## 3. 核心数据结构\nx\n",
        ),
        "test.md": _doc(
            "test",
            "test",
            "tester",
            "66666666",
            "spec@44444444",
            "### TC-01\n\nrequirement: REQ-01\npreconditions: p\ninput: i\n"
            "expected: e\ndeploy_cmd: x\nprobe_cmd: y\n",
        ),
        "task.md": _doc(
            "task",
            "task",
            "planner",
            "77777777",
            "design@55555555, test@66666666",
            "## Phase 1\n\n- [ ] T1.1 x <!-- id: T1.1; kind: coding; deps: -; "
            "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n",
        ),
    }
    for name, text in files.items():
        (art / name).write_text(text, encoding="utf-8")
    review = art / "review" / "T1.1.md"
    review.parent.mkdir()
    review.write_text(
        _doc(
            "review-t1-1",
            "review",
            "reviewer",
            "88888888",
            "task@77777777, test@66666666",
            "## 结论\n\nPASSED\n\n## Rubric\n\n- ok: PASSED — x\n\n## 修复建议\n\n无\n",
            "task_id: T1.1\nattempt: 1\n",
        ),
        encoding="utf-8",
    )
    (run / "manifest.json").write_text('{"sealed_at": "2026-12-20T00:00:00Z"}\n', encoding="utf-8")
    return run


def test_cli_help_lists_run_and_check(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "run" in out and "check" in out


def test_cli_check_clean_run_is_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    _write_run(tmp_path)
    monkeypatch.chdir(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert main(["check", "run-60"]) == 0
    assert capsys.readouterr().out.strip() == ""
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after


def test_cli_check_emits_json_lines_for_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    run = _write_run(tmp_path)
    (run / "artifacts" / "notes.md").write_text("# unknown\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["check", "run-60"]) == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert lines
    findings = [json.loads(line) for line in lines]
    assert all(set(f) >= {"file", "rule", "path", "message"} for f in findings)
    assert any("notes.md" in f["file"] for f in findings)


def test_cli_check_rejects_unsafe_and_missing_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    _write_run(tmp_path)
    monkeypatch.chdir(tmp_path)
    for bad in ("../escape", "..", ".", "a/b", "missing-id"):
        assert main(["check", bad]) == 1
        assert capsys.readouterr().err.strip()


def test_cli_check_stdout_is_ascii_json_under_non_utf8_locale(tmp_path: Path):
    run = _write_run(tmp_path)
    proposal = run / "artifacts" / "proposal.md"
    proposal.write_text(
        proposal.read_text(encoding="utf-8").replace("## 决策依据\n", ""), encoding="utf-8"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    env["PYTHONIOENCODING"] = "cp1252"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "se", "check", "run-60"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 1, proc.stderr
    text = proc.stdout.decode("ascii")
    findings = [json.loads(line) for line in text.splitlines() if line.strip()]
    assert any("决策依据" in finding["message"] for finding in findings)


def test_cli_check_reports_inline_python_syntax_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    run = _write_run(tmp_path)
    test_md = run / "artifacts" / "test.md"
    text = test_md.read_text(encoding="utf-8").replace(
        "probe_cmd: y",
        'probe_cmd: python -c "x=1; def post(): return 1"',
    )
    assert 'probe_cmd: python -c "x=1; def post(): return 1"' in text
    test_md.write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["check", "run-60"]) == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    findings = [json.loads(line) for line in lines]
    matching = [
        finding
        for finding in findings
        if finding["file"] == "artifacts/test.md"
        and finding["rule"] == "W2"
        and finding["path"] == "tc.TC-01.probe_cmd"
    ]
    assert matching
    assert "syntax" in matching[0]["message"].lower()


def test_cli_check_reports_w7_non_stdlib_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    run = _write_run(tmp_path)
    test_md = run / "artifacts" / "test.md"
    text = test_md.read_text(encoding="utf-8").replace(
        "probe_cmd: y",
        'probe_cmd: python -c "import cookiejar"',
    )
    assert 'probe_cmd: python -c "import cookiejar"' in text
    test_md.write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["check", "run-60"]) == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    findings = [json.loads(line) for line in lines]
    matching = [
        finding
        for finding in findings
        if finding["file"] == "artifacts/test.md"
        and finding["rule"] == "W7"
        and finding["path"] == "tc.TC-01.probe_cmd"
    ]
    assert matching
    assert "cookiejar" in matching[0]["message"]
    assert "stdlib" in matching[0]["message"] or "standard library" in matching[0]["message"]
