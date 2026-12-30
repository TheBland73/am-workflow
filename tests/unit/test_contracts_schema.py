"""Unit tests for ``se.contracts.check_schema`` (spec-doc-contracts §7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from se.contracts import check_schema

pytestmark = pytest.mark.unit


def _doc(
    *,
    doc_id: str,
    doc_type: str,
    author_role: str,
    body: str,
    depends: str = "[]",
    extra: str = "",
) -> str:
    return (
        f"---\ndoc_id: {doc_id}\ntype: {doc_type}\ndoc_status: frozen\n"
        f"version: 12345678\ndepends_on: {depends}\nauthor_role: {author_role}\n"
        f"created_at: 2026-12-20T00:00:00Z\n{extra}---\n\n{body}"
    )


def _write_run(root: Path) -> Path:
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "proposal.md").write_text(
        _doc(
            doc_id="proposal",
            doc_type="proposal",
            author_role="pm",
            depends="[discussion@12345678]",
            body="## Context\nx\n## Proposed Solution\nx\n## ROI\nx\n## 决策依据\nx\n",
        ),
        encoding="utf-8",
    )
    (artifacts / "discussion.md").write_text(
        _doc(
            doc_id="discussion",
            doc_type="discussion",
            author_role="orchestrator",
            body=(
                "## R1\n\n### pm-R1\n\nclaim: c\nevidence:\n- ref: x\n  quote: q\n"
                "risk:\nresponse_to: null\nstop: true\n\n## open_questions\n\n无\n"
            ),
        ),
        encoding="utf-8",
    )
    (artifacts / "test.md").write_text(
        _doc(
            doc_id="test",
            doc_type="test",
            author_role="tester",
            depends="[spec@12345678]",
            body=(
                "### TC-01\n\nrequirement: REQ-01\npreconditions: p\ninput: i\n"
                "expected: e\ndeploy_cmd: python -c 'pass'\nprobe_cmd: python -c 'pass'\n"
            ),
        ),
        encoding="utf-8",
    )
    (artifacts / "task.md").write_text(
        _doc(
            doc_id="task",
            doc_type="task",
            author_role="planner",
            depends="[design@12345678, test@12345678]",
            body=(
                "## Phase 1\n\n- [ ] t1-1 x <!-- id: t1-1; kind: coding; deps: ; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py -->\n"
            ),
        ),
        encoding="utf-8",
    )
    review = artifacts / "review" / "T1.1.md"
    review.parent.mkdir()
    review.write_text(
        _doc(
            doc_id="review-t1-1",
            doc_type="review",
            author_role="reviewer",
            depends="[task@12345678, test@12345678]",
            extra="task_id: T1.1\nattempt: 1\n",
            body="## 结论\n\nPASSED\n\n## Rubric\n\n- ok: PASSED — x\n\n## 修复建议\n\n无\n",
        ),
        encoding="utf-8",
    )
    entry = {
        "seq": 1,
        "ts": "2026-12-20T00:00:00Z",
        "task_id": "T1.1",
        "ticket_id": "T1.1-a1-N_code",
        "attempt": 1,
        "agent_role": "coder",
        "status": "HUMAN_ACCEPT",
        "human_accept": True,
        "files_modified": [{"path": "src/app.py", "change": "created"}],
        "reason": "design §1; TC-01",
        "commit": "abc123",
        "source": "code",
    }
    (artifacts / "changelog.ndjson").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return root


def test_valid_fixture_accepts_uppercase_task_id_empty_deps_and_human_accept(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert check_schema(root) == []
    after = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_review_uppercase_task_id_is_still_validated(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    path = root / "artifacts" / "review" / "T1.1.md"
    path.write_text(path.read_text(encoding="utf-8").replace("PASSED", "MAYBE"), encoding="utf-8")
    findings = check_schema(root)
    assert any(f["file"] == "artifacts/review/T1.1.md" and f["rule"] == "W2" for f in findings)


def test_missing_deps_metadata_is_still_reported(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    task = root / "artifacts" / "task.md"
    task.write_text(task.read_text(encoding="utf-8").replace("deps: ; ", ""), encoding="utf-8")
    findings = check_schema(root)
    assert any(f["file"] == "artifacts/task.md" and f["rule"] == "W1" for f in findings)


def test_changelog_malformed_numbers_and_unhashable_enums_do_not_crash(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    path = root / "artifacts" / "changelog.ndjson"
    huge = "9" * 5000
    path.write_text(f'{{"seq": {huge}}}\n', encoding="utf-8")
    first = check_schema(root)
    assert any(f["file"] == "artifacts/changelog.ndjson" for f in first)
    entry = {
        "seq": 1,
        "ts": "x",
        "task_id": "t",
        "ticket_id": "k",
        "attempt": 1,
        "agent_role": ["coder"],
        "status": {"x": 1},
        "files_modified": [],
        "reason": "r",
        "commit": "c",
        "source": ["code"],
    }
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    second = check_schema(root)
    assert len([f for f in second if f["rule"] == "W2"]) == 3


def test_single_character_evidence_ref_is_valid(tmp_path: Path):
    root = _write_run(tmp_path / "run")
    discussion = root / "artifacts" / "discussion.md"
    discussion.write_text(
        discussion.read_text(encoding="utf-8").replace("- ref: x\n", "- ref: y\n"),
        encoding="utf-8",
    )
    assert check_schema(root) == []


def test_missing_run_directory_raises_clean_error(tmp_path: Path):
    with pytest.raises((FileNotFoundError, NotADirectoryError)):
        check_schema(tmp_path / "missing")


def test_multiline_deploy_and_probe_code_is_not_an_unknown_tc_field(tmp_path: Path) -> None:
    root = _write_run(tmp_path / "run")
    path = root / "artifacts" / "test.md"
    text = path.read_text(encoding="utf-8")
    multiline_deploy = (
        'deploy_cmd: python -c "\ntry:\n    value = 1\nexcept Exception:\n    value = 0\n"\n'
    )
    multiline_probe = (
        'probe_cmd: python -c "\ntry:\n    value = 1\nexcept Exception:\n    value = 0\n"\n'
    )
    updated = text.replace("deploy_cmd: python -c 'pass'\n", multiline_deploy).replace(
        "probe_cmd: python -c 'pass'\n", multiline_probe
    )
    assert multiline_deploy in updated and multiline_probe in updated
    path.write_text(updated, encoding="utf-8")

    findings = check_schema(root)

    assert [finding for finding in findings if finding["path"].endswith(".try")] == []
    assert findings == []


_VALID_SINGLE = "python -c \"import sys; x = 1; assert x == 1, 'ok'; sys.exit(0)\""
_VALID_EMPTY = 'python -c "import sys; sys.exit(0)"'
_VALID_MULTILINE_DEPLOY = (
    'python -c "\n'
    "try:\n"
    "    value = 1\n"
    "except Exception:\n"
    "    value = 2\n"
    "else:\n"
    "    value = 3\n"
    "finally:\n"
    "    value += 1\n"
    "if value != 4:\n"
    "    raise SystemExit(1)\n"
    '"'
)
_VALID_MULTILINE_PROBE = (
    'python -c "\n'
    "from pathlib import Path\n"
    "try:\n"
    "    value = 1\n"
    "except Exception:\n"
    "    value = 0\n"
    "if value != 1:\n"
    "    raise SystemExit(5)\n"
    '"'
)


def _set_test_commands(root: Path, deploy: str, probe: str) -> None:
    path = root / "artifacts" / "test.md"
    lines = path.read_text(encoding="utf-8").splitlines()
    deploy_lines = [line for line in lines if line.startswith("deploy_cmd: ")]
    probe_lines = [line for line in lines if line.startswith("probe_cmd: ")]
    assert deploy_lines and probe_lines
    for index, line in enumerate(lines):
        if line.startswith("deploy_cmd: "):
            lines[index] = f"deploy_cmd: {deploy}"
        elif line.startswith("probe_cmd: "):
            lines[index] = f"probe_cmd: {probe}"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("deploy", "probe", "expected_field"),
    (
        (_VALID_EMPTY, 'python -c "x=1; def post(): return 1"', "probe_cmd"),
        ('python -c "x=1; def deploy(): return 1"', _VALID_EMPTY, "deploy_cmd"),
        ('python -c "print(1"', _VALID_EMPTY, "deploy_cmd"),
        (_VALID_EMPTY, 'python -c "x = \'abc"', "probe_cmd"),
        (_VALID_EMPTY, 'python3 -c "x=1; def post(): return 1"', "probe_cmd"),
        (
            'python -c "\nif True:\n    x = 1\n  y = 2\n"',
            _VALID_EMPTY,
            "deploy_cmd",
        ),
    ),
)
def test_inline_python_syntax_errors_are_w2_findings(
    tmp_path: Path, deploy: str, probe: str, expected_field: str
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    findings = check_schema(root)

    assert {finding["path"] for finding in findings} == {f"tc.TC-01.{expected_field}"}
    issue = findings[0]
    assert issue["file"] == "artifacts/test.md"
    assert issue["rule"] == "W2"
    message = issue["message"].lower()
    assert "syntax" in message or "syntaxerror" in message


@pytest.mark.parametrize(
    ("deploy", "probe"),
    (
        (_VALID_SINGLE, _VALID_SINGLE),
        (_VALID_MULTILINE_DEPLOY, _VALID_MULTILINE_PROBE),
        (_VALID_EMPTY, "python script.py --check"),
        ("node --version", "node -e \"console.log('ok')\""),
    ),
)
def test_valid_inline_python_and_non_python_commands_pass(
    tmp_path: Path, deploy: str, probe: str
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    assert check_schema(root) == []


def test_inline_python_syntax_check_is_static_only(tmp_path: Path) -> None:
    root = _write_run(tmp_path / "run")
    marker = tmp_path / "probe-ran.txt"
    valid = f"python -c \"from pathlib import Path; Path('{marker.as_posix()}').write_text('ran')\""
    _set_test_commands(root, _VALID_EMPTY, valid)
    assert check_schema(root) == []
    assert not marker.exists()

    invalid = (
        'python -c "from pathlib import Path; '
        f"Path('{marker.as_posix()}').write_text('ran'); "
        'x=1; def post(): return 1"'
    )
    _set_test_commands(root, _VALID_EMPTY, invalid)
    findings = check_schema(root)
    assert any(
        finding["file"] == "artifacts/test.md"
        and finding["rule"] == "W2"
        and finding["path"] == "tc.TC-01.probe_cmd"
        for finding in findings
    )
    assert not marker.exists()


@pytest.mark.parametrize(
    "command",
    (
        "python -c 'pass' | findstr x",
        "python -c 'pass' > ignored.txt",
        "python -c 'pass' && python -c 'pass'",
    ),
)
def test_w2_unquoted_shell_operator_is_a_command_error(tmp_path: Path, command: str) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, _VALID_EMPTY, command)

    findings = check_schema(root)

    assert len(findings) == 1
    issue = findings[0]
    assert issue["file"] == "artifacts/test.md"
    assert issue["rule"] == "W2"
    assert issue["path"] == "tc.TC-01.probe_cmd"
    assert "unsupported shell operator" in issue["message"]


@pytest.mark.parametrize(
    "deploy",
    (
        "python -c \"import subprocess,sys; subprocess.Popen([sys.executable,'app.py'])\"",
        "python -c \"from subprocess import Popen as P; import sys; P([sys.executable,'app.py'])\"",
        'python -c "import multiprocessing; multiprocessing.Process(target=print)"',
        "python -c \"import asyncio; asyncio.create_subprocess_exec('app')\"",
        "python -c \"from asyncio import create_subprocess_shell; create_subprocess_shell('app')\"",
    ),
)
def test_deploy_cmd_background_service_is_w5(tmp_path: Path, deploy: str) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, _VALID_EMPTY)

    findings = check_schema(root)

    assert [finding["path"] for finding in findings] == ["tc.TC-01.deploy_cmd"]
    issue = findings[0]
    assert issue["file"] == "artifacts/test.md"
    assert issue["rule"] == "W5"
    assert "deploy_cmd" in issue["message"]


@pytest.mark.parametrize(
    ("deploy", "probe", "expected_field"),
    (
        ("app.py --port 8171", _VALID_EMPTY, "deploy_cmd"),
        (_VALID_EMPTY, "python -c \"x='--port 8172'\"", "probe_cmd"),
        ('python -c "port=8173"', _VALID_EMPTY, "deploy_cmd"),
        (_VALID_EMPTY, "python -c \"x='--port=8174'\"", "probe_cmd"),
        (_VALID_EMPTY, "python -c \"url='http://127.0.0.1:8175'\"", "probe_cmd"),
        (_VALID_EMPTY, "python -c \"url='http://localhost:8176'\"", "probe_cmd"),
    ),
)
def test_fixed_port_literal_is_w6(
    tmp_path: Path, deploy: str, probe: str, expected_field: str
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    findings = check_schema(root)

    assert {finding["path"] for finding in findings} == {f"tc.TC-01.{expected_field}"}
    issue = findings[0]
    assert issue["file"] == "artifacts/test.md"
    assert issue["rule"] == "W6"
    assert "port" in issue["message"].lower()


@pytest.mark.parametrize(
    ("deploy", "probe"),
    (
        (
            _VALID_EMPTY,
            'python -c "\n'
            "import socket,subprocess,sys\n"
            "s=socket.socket(); s.bind(('127.0.0.1',0)); port=s.getsockname()[1]; s.close()\n"
            "p=subprocess.Popen([sys.executable,'app.py','--port',str(port)])\n"
            "try:\n"
            "    url=f'http://127.0.0.1:{port}/health'\n"
            "finally:\n"
            "    p.terminate(); p.wait()\n"
            '"',
        ),
        ('python -c "port=0; print(port)"', _VALID_EMPTY),
        (_VALID_EMPTY, "python -c \"port=int('0'); url=f'http://127.0.0.1:{port}'\""),
        ("app.py --port 0", _VALID_EMPTY),
    ),
)
def test_dynamic_or_ephemeral_port_passes_contract_gate(
    tmp_path: Path, deploy: str, probe: str
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    assert check_schema(root) == []


@pytest.mark.parametrize(
    ("deploy", "probe"),
    (
        (_VALID_EMPTY, 'python -c "from http import cookiejar; assert cookiejar.CookieJar()"'),
        (_VALID_EMPTY, 'python -c "import http.cookiejar; assert http.cookiejar.CookieJar()"'),
        (
            _VALID_EMPTY,
            'python -c "import json,os,socket,subprocess,sys,urllib.request; assert True"',
        ),
        (
            _VALID_EMPTY,
            'python -c "from __future__ import annotations; from pathlib import Path"',
        ),
        (
            _VALID_EMPTY,
            'python -c "\nfrom http import cookiejar\nimport http.cookiejar\nassert True\n"',
        ),
        (_VALID_EMPTY, "python -c \"print('import cookiejar')\""),
        (_VALID_EMPTY, "node -e \"console.log('import cookiejar')\""),
        (_VALID_EMPTY, "python script.py --check"),
    ),
)
def test_stdlib_inline_imports_and_non_python_commands_pass_w7(
    tmp_path: Path, deploy: str, probe: str
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    assert check_schema(root) == []


@pytest.mark.parametrize(
    ("deploy", "probe", "expected_field", "token"),
    (
        (_VALID_EMPTY, 'python -c "import cookiejar"', "probe_cmd", "cookiejar"),
        (
            _VALID_EMPTY,
            'python -c "import json,os,socket,subprocess,sys,time,urllib.request,'
            'urllib.error,cookiejar"',
            "probe_cmd",
            "cookiejar",
        ),
        (
            _VALID_EMPTY,
            'python -c "from cookiejar import CookieJar"',
            "probe_cmd",
            "cookiejar",
        ),
        (_VALID_EMPTY, 'python -c "import cookiejar as cj"', "probe_cmd", "cookiejar"),
        (_VALID_EMPTY, 'python -c "import json,os,myproject"', "probe_cmd", "myproject"),
        (_VALID_EMPTY, 'python -c "import pytest"', "probe_cmd", "pytest"),
        (_VALID_EMPTY, 'python -c "from .foo import bar"', "probe_cmd", ".foo"),
        (_VALID_EMPTY, 'python -c "from . import foo"', "probe_cmd", "relative"),
        (
            _VALID_EMPTY,
            'python -c "\ndef lazy():\n    import cookiejar\n"',
            "probe_cmd",
            "cookiejar",
        ),
        (_VALID_EMPTY, 'python3 -c "import cookiejar"', "probe_cmd", "cookiejar"),
        (
            _VALID_EMPTY,
            'python -c "\nimport json,os\nimport cookiejar\nassert True\n"',
            "probe_cmd",
            "cookiejar",
        ),
        (
            _VALID_EMPTY,
            'python -c "\nimport json, \\\n    cookiejar\n"',
            "probe_cmd",
            "cookiejar",
        ),
        (
            _VALID_EMPTY,
            'python -c "import json,os; \\\nimport cookiejar"',
            "probe_cmd",
            "cookiejar",
        ),
        ('python -c "import cookiejar"', _VALID_EMPTY, "deploy_cmd", "cookiejar"),
        (
            'python -c "from cookiejar import CookieJar"',
            _VALID_EMPTY,
            "deploy_cmd",
            "cookiejar",
        ),
    ),
)
def test_non_stdlib_or_relative_inline_imports_are_w7(
    tmp_path: Path,
    deploy: str,
    probe: str,
    expected_field: str,
    token: str,
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    findings = check_schema(root)

    assert {finding["path"] for finding in findings} == {f"tc.TC-01.{expected_field}"}
    assert {finding["rule"] for finding in findings} == {"W7"}
    issue = findings[0]
    assert issue["file"] == "artifacts/test.md"
    assert token in issue["message"]
    assert "standard library" in issue["message"] or "stdlib" in issue["message"]


@pytest.mark.parametrize(
    ("deploy", "probe", "expected_field"),
    (
        (_VALID_EMPTY, 'python -c "import json,cookiejar,"', "probe_cmd"),
        ('python -c "from cookiejar import ("', _VALID_EMPTY, "deploy_cmd"),
    ),
)
def test_w7_is_skipped_when_syntax_error_already_w2(
    tmp_path: Path,
    deploy: str,
    probe: str,
    expected_field: str,
) -> None:
    root = _write_run(tmp_path / "run")
    _set_test_commands(root, deploy, probe)

    findings = check_schema(root)

    assert {finding["rule"] for finding in findings} == {"W2"}
    assert {finding["path"] for finding in findings} == {f"tc.TC-01.{expected_field}"}


def test_w7_check_is_static_only(tmp_path: Path) -> None:
    root = _write_run(tmp_path / "run")
    marker = tmp_path / "w7-probe-ran.txt"
    code = (
        'python -c "import cookiejar; from pathlib import Path; '
        f"Path('{marker.as_posix()}').write_text('ran')\""
    )
    _set_test_commands(root, _VALID_EMPTY, code)

    findings = check_schema(root)

    assert [finding["rule"] for finding in findings] == ["W7"]
    assert not marker.exists()
