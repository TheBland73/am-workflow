"""Unit: the real CLI executor runs a child, parses the envelope, kills the tree."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from se.runtime import CliAgentExecutor

pytestmark = pytest.mark.unit

TICKET = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}


def _writer(*, self_report: str = "unit", exit_code: int = 0, stdout: str = "hello\n") -> str:
    """A real, non-fixture harness: write result.json, print, then exit."""
    return (
        "import json, sys\n"
        "from pathlib import Path\n"
        "request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))\n"
        "result = Path(request['result_path'])\n"
        "result.parent.mkdir(parents=True, exist_ok=True)\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        f"'self_report': {self_report!r}}}\n"
        "result.write_text(json.dumps({'pid': 0, 'envelope': envelope}), encoding='utf-8')\n"
        f"sys.stdout.write({stdout!r})\n"
        f"raise SystemExit({exit_code})\n"
    )


def test_registered_claude_harness_resolves() -> None:
    executor = CliAgentExecutor("claude", timeout_s=5)
    assert executor.command[0] == "claude"
    assert "-p" in executor.command
    assert executor.command[executor.command.index("--permission-mode") + 1] == "acceptEdits"
    assert executor.timeout_s == 5


@pytest.mark.parametrize("name", ["codex", "unknown"])
def test_unregistered_harness_is_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="harness"):
        CliAgentExecutor(name)


@pytest.mark.parametrize("bin_name", ["claude.CMD", "C:\\tools\\claude.exe"])
def test_configured_harness_bin_keeps_registered_flags(bin_name: str) -> None:
    """``harness.claude_bin`` may be a path; it must still get the claude flags."""
    executor = CliAgentExecutor(bin_name, timeout_s=5)
    assert executor.command[0] == bin_name
    assert "-p" in executor.command
    assert "--output-format" in executor.command
    assert "--permission-mode" in executor.command


def test_registered_claude_harness_appends_the_role_model() -> None:
    """#27(a): the coder role's ``model.cli`` becomes ``--model <value>``."""
    executor = CliAgentExecutor("claude", model="claude-sonnet-5-5", timeout_s=5)
    assert executor.command.count("--model") == 1
    assert executor.command[executor.command.index("--model") + 1] == "claude-sonnet-5-5"


def test_operator_model_arg_is_not_duplicated() -> None:
    """An explicit operator ``--model`` wins; claude never sees two of them."""
    executor = CliAgentExecutor(
        "claude",
        harness_args=("--model", "operator-model"),
        model="role-model",
        timeout_s=5,
    )
    assert executor.command.count("--model") == 1
    assert executor.command[executor.command.index("--model") + 1] == "operator-model"


def test_explicit_argv_rejects_a_role_model() -> None:
    with pytest.raises(ValueError, match="model"):
        CliAgentExecutor([sys.executable, "-c", "pass"], model="claude-sonnet-5-5")


def test_run_parses_envelope_and_writes_logs(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    executor = CliAgentExecutor([sys.executable, "-c", _writer()], timeout_s=10)
    outcome = executor.run(TICKET, run_dir)

    assert outcome["returncode"] == 0
    assert outcome["result"]["self_report"] == "unit"
    assert outcome["stdout"] == "hello\n"

    logs = run_dir / "logs" / TICKET["id"]
    assert (logs / "input.json").is_file()
    assert (logs / "stdout.log").is_file()
    assert (logs / "stderr.log").is_file()
    request = json.loads((logs / "input.json").read_text(encoding="utf-8"))
    assert request["result_path"] == str(logs / "result.json")
    assert request["run_dir"] == str(run_dir)


def test_child_env_drops_inherited_model_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#27(b): the host model overrides are stripped, everything else flows."""
    polluted = {
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "host-haiku",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "host-opus",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "host-sonnet",
    }
    for name, value in polluted.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SE_VERIFY_ENV_MARKER", "ticket_27")
    names = (*polluted, "SE_VERIFY_ENV_MARKER")
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))\n"
        f"names = {names!r}\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        "'self_report': {name: os.environ.get(name) for name in names}}\n"
        "Path(request['result_path']).write_text(json.dumps({'envelope': envelope}), "
        "encoding='utf-8')\n"
    )
    outcome = CliAgentExecutor([sys.executable, "-c", code], timeout_s=10).run(
        TICKET, tmp_path / "run"
    )

    seen = outcome["result"]["self_report"]
    assert seen["SE_VERIFY_ENV_MARKER"] == "ticket_27"
    for name, value in polluted.items():
        assert seen[name] is None
        # The parent environment must stay untouched.
        assert os.environ[name] == value


def test_nonzero_exit_code_is_preserved(tmp_path: Path) -> None:
    executor = CliAgentExecutor([sys.executable, "-c", _writer(exit_code=7)], timeout_s=10)
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome["returncode"] == 7


def test_cwd_is_applied_to_the_child(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        "'self_report': os.getcwd()}\n"
        "Path(request['result_path']).write_text(json.dumps({'envelope': envelope}), "
        "encoding='utf-8')\n"
    )
    outcome = CliAgentExecutor([sys.executable, "-c", code], cwd=project).run(
        TICKET, tmp_path / "run"
    )
    assert os.path.normcase(Path(outcome["result"]["self_report"]).resolve()) == os.path.normcase(
        project.resolve()
    )


def test_timeout_flags_and_returns_promptly(tmp_path: Path) -> None:
    started = time.monotonic()
    executor = CliAgentExecutor(
        [sys.executable, "-c", "import time; time.sleep(30)"], timeout_s=0.3
    )
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome.get("timed_out") is True
    assert time.monotonic() - started < 10


def test_unreachable_grandchild_does_not_block_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A grandchild holding the inherited log handles must not stall the call.

    The worst case for tree tracking is no job object: emulate the POSIX path
    so the executor never creates one, then have the leader spawn a grandchild
    and exit. The executor must return once the leader is reaped rather than
    waiting for the log handles the grandchild still owns.
    """
    real_platform = sys.platform
    # ``start_new_session`` is accepted (and ignored) by Windows Popen, so the
    # POSIX spawn flags the executor receives are harmless here.
    monkeypatch.setattr(sys, "platform", "linux")
    code = (
        "import json, subprocess, sys\n"
        "from pathlib import Path\n"
        "request = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "Path(request['result_path']).with_suffix('.grandchild').write_text("
        "str(child.pid))\n"
    )
    started = time.monotonic()
    try:
        outcome = CliAgentExecutor([sys.executable, "-c", code], timeout_s=10).run(
            TICKET, tmp_path / "run"
        )
        assert outcome["returncode"] == 0
        assert time.monotonic() - started < 10
    finally:
        pid_file = tmp_path / "run" / "logs" / TICKET["id"] / "result.grandchild"
        try:
            pid = int(pid_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pid = 0
        if pid:
            if real_platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False
                )
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_relative_run_dir_resolves_against_parent_not_child_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative ``runs_dir`` must be read from the parent, not the worktree."""
    monkeypatch.chdir(tmp_path)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        "'self_report': request['run_dir']}\n"
        "Path(request['result_path']).write_text(json.dumps({'envelope': envelope}), "
        "encoding='utf-8')\n"
    )
    outcome = CliAgentExecutor([sys.executable, "-c", code], cwd=worktree).run(TICKET, Path("run"))
    assert Path(outcome["result"]["self_report"]).is_absolute()
    assert (tmp_path / "run" / "logs" / TICKET["id"] / "result.json").is_file()
    assert not (worktree / "run").exists()


def test_stale_result_is_not_reused(tmp_path: Path) -> None:
    """A re-dispatched ticket must not read the previous attempt's envelope."""
    logs = tmp_path / "run" / "logs" / TICKET["id"]
    logs.mkdir(parents=True)
    (logs / "result.json").write_text(
        json.dumps({"pid": 1, "envelope": {"self_report": "stale"}}), encoding="utf-8"
    )
    executor = CliAgentExecutor([sys.executable, "-c", "pass"], timeout_s=10)
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome["result"] is None
    assert outcome["pid"] != 1


def test_child_output_is_decoded_as_utf8(tmp_path: Path) -> None:
    """A UTF-8 child reply must not be decoded with the Windows locale codec."""
    code = "import sys; sys.stdout.buffer.write('中文\\n'.encode('utf-8'))"
    executor = CliAgentExecutor([sys.executable, "-c", code], timeout_s=10)
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome["stdout"] == "中文\n"


@pytest.mark.skipif(sys.platform != "win32", reason="npm-style claude.CMD shim")
def test_registered_claude_reads_stdin_and_parses_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registered claude path must feed the input on stdin and read stdout JSON."""
    script = tmp_path / "fake_claude.py"
    script.write_text(
        "import json, sys\n"
        "prompt = sys.stdin.read()\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        "'self_report': prompt}\n"
        "print(json.dumps({'type': 'result', 'is_error': False, "
        "'result': json.dumps(envelope)}))\n",
        encoding="utf-8",
    )
    wrapper = tmp_path / "claude.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}"\r\n', encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))

    outcome = CliAgentExecutor("claude", timeout_s=10).run(TICKET, tmp_path / "run")
    assert outcome["returncode"] == 0
    assert "T1.1-a1-N_code" in outcome["result"]["self_report"]
    assert (tmp_path / "run" / "logs" / TICKET["id"] / "stdout.log").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="npm-style claude.CMD shim")
def test_registered_claude_bare_envelope_in_result_json_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The prompt asks for the bare unified envelope; the reader must accept it."""
    script = tmp_path / "fake_claude_bare.py"
    script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "prompt = sys.stdin.read()\n"
        "request = json.loads(prompt.split('\\n\\n', 1)[1])\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        "'self_report': 'bare'}\n"
        "Path(request['result_path']).write_text(json.dumps(envelope), encoding='utf-8')\n"
        "print(json.dumps({'type': 'result', 'is_error': False, "
        "'result': 'Wrote ' + request['result_path']}))\n",
        encoding="utf-8",
    )
    wrapper = tmp_path / "claude.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}"\r\n', encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))

    outcome = CliAgentExecutor("claude", timeout_s=10).run(TICKET, tmp_path / "run")
    assert outcome["returncode"] == 0
    assert isinstance(outcome["result"], Mapping)
    assert outcome["result"]["self_report"] == "bare"
    assert outcome["result"]["payload"] == {}


@pytest.mark.skipif(sys.platform != "win32", reason="PATHEXT resolution is Windows-only")
def test_bare_command_name_resolves_through_pathext(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Popen(['claude', ...])`` cannot see npm's ``claude.CMD``; resolution must."""
    writer = tmp_path / "writer.py"
    writer.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))\n"
        "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, "
        "'self_report': 'cmd'}\n"
        "Path(request['result_path']).write_text(json.dumps({'envelope': envelope}), "
        "encoding='utf-8')\n",
        encoding="utf-8",
    )
    wrapper = tmp_path / "se-unit-harness.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{writer}" %*\r\n', encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    executor = CliAgentExecutor(["se-unit-harness"], timeout_s=10)
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome["returncode"] == 0
    assert outcome["result"]["self_report"] == "cmd"
