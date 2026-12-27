"""Unit: the real probe (G-03) runs test.md commands and judges exit codes."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

import se.probe as probe_module
from se.probe import ProbeRunner
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit

OK = f'"{sys.executable}" -c "raise SystemExit(0)"'
FAIL = f'"{sys.executable}" -c "raise SystemExit(7)"'
SLOW = f'"{sys.executable}" -c "import time; time.sleep(30)"'


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        found = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return str(pid) in found.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _wait_pid_gone(pid: int, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _block(tc_id: str, probe: str, *, deploy: str = OK) -> str:
    return (
        f"### {tc_id}\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
        f"expected: observable\ndeploy_cmd: {deploy}\nprobe_cmd: {probe}\n\n"
    )


def _gate(tmp_path: Path, text: str, cases: list[str], timeout_s: float = 10.0) -> int:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "test.md").write_text(text, encoding="utf-8")
    ticket = {"id": "T1.1-a1-N_gate", "task_id": "T1.1", "anchors": {"test_cases": cases}}
    return ProbeRunner(timeout_s=timeout_s).run(ticket, tmp_path)


def test_zero_exit_deploy_and_probe_pass(tmp_path: Path) -> None:
    assert _gate(tmp_path, _block("TC-01", OK), ["TC-01"]) == 0


def test_probe_nonzero_is_not_a_pass(tmp_path: Path) -> None:
    assert _gate(tmp_path, _block("TC-01", FAIL), ["TC-01"]) != 0


def test_deploy_nonzero_is_not_a_pass(tmp_path: Path) -> None:
    text = _block("TC-01", OK, deploy=FAIL)
    assert _gate(tmp_path, text, ["TC-01"]) != 0


def test_only_selected_test_cases_run(tmp_path: Path) -> None:
    text = _block("TC-01", OK) + _block("TC-02", FAIL)
    assert _gate(tmp_path, text, ["TC-01"]) == 0
    assert _gate(tmp_path, text, ["TC-01", "TC-02"]) != 0


def test_timeout_kills_the_process_and_returns_nonzero(tmp_path: Path) -> None:
    started = time.monotonic()
    assert _gate(tmp_path, _block("TC-01", SLOW), ["TC-01"], timeout_s=0.5) != 0
    assert time.monotonic() - started < 10


def test_leader_exit_with_live_grandchild_times_out_and_kills_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leader may exit at once while its child still holds the log handles.

    The ticket verify forces the "job unavailable" worst case by swapping the
    module-level assignment helper; the real job assignment must not be
    intercepted by that patch, because ``taskkill /T`` cannot reach a grandchild
    through a dead leader.
    """
    if sys.platform == "win32":
        monkeypatch.setattr("se.probe._job_assign", lambda job, pid: False)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    pid_file = tmp_path / "grandchild.pid"
    script = tmp_path / "leader.py"
    script.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n",
        encoding="utf-8",
    )
    command = f'"{sys.executable}" "{script}" "{pid_file}"'
    pid: int | None = None
    started = time.monotonic()
    try:
        code = _gate(tmp_path, _block("TC-01", command), ["TC-01"], timeout_s=1.0)
        elapsed = time.monotonic() - started
        pid = int(pid_file.read_text(encoding="utf-8"))
        assert code != 0, "a leader that leaves a live tree must not report success"
        assert elapsed < 5.0, f"probe hung for {elapsed:.1f}s"
        assert _wait_pid_gone(pid), f"grandchild {pid} survived the probe"
    finally:
        if pid is None and pid_file.is_file():
            try:
                pid = int(pid_file.read_text(encoding="utf-8"))
            except ValueError:
                pid = None
        if pid is not None:
            _kill_pid(pid)


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows-only")
def test_suspended_leader_cannot_spawn_before_joining_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``CREATE_SUSPENDED`` closes the spawn-before-assignment window.

    The real assignment is delayed, and the leader spawns its child and exits
    non-zero inside that delay.  If the leader were allowed to run before the
    delay, the child would never join the job; trusting the job's active count
    would then declare the tree empty and pass the leader's exit code through.
    """
    real_assign = probe_module._job_assign

    def delayed(job: int, pid: int) -> bool:
        time.sleep(0.4)
        return bool(real_assign(job, pid))

    monkeypatch.setattr("se.probe._job_assign", delayed)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    pid_file = tmp_path / "grandchild.pid"
    script = tmp_path / "leader.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(0.6)\n"
        "raise SystemExit(3)\n",
        encoding="utf-8",
    )
    command = f'"{sys.executable}" "{script}" "{pid_file}"'
    pid: int | None = None
    started = time.monotonic()
    try:
        code = _gate(tmp_path, _block("TC-01", command), ["TC-01"], timeout_s=1.5)
        elapsed = time.monotonic() - started
        pid = int(pid_file.read_text(encoding="utf-8"))
        assert code == 124, f"leader exit must not pass while its tree lives; got {code}"
        assert elapsed < 2.5, f"probe hung for {elapsed:.1f}s"
        assert _wait_pid_gone(pid), f"pre-assignment grandchild {pid} survived"
    finally:
        if pid is None and pid_file.is_file():
            try:
                pid = int(pid_file.read_text(encoding="utf-8"))
            except ValueError:
                pid = None
        if pid is not None:
            _kill_pid(pid)


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows-only")
def test_job_close_kills_members_even_without_explicit_termination() -> None:
    """Crashing before ``finally`` must not orphan the probe tree.

    The orchestrator's teardown closes handles without running cleanup; with
    ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` the OS itself terminates the members,
    so a member must not outlive ``_job_close`` without ``TerminateJobObject``.
    """
    job = probe_module._windows_job()
    assert job is not None  # a job without the limit is discarded by design
    member = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert probe_module._job_assign(job, member.pid)
        probe_module._job_close(job)
        assert member.wait(timeout=5) is not None, "job member survived the handle close"
    finally:
        if member.poll() is None:
            member.kill()
            member.wait()


def test_pid_identity_guard_rejects_reuse_and_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recorded pid is only killed while its ``create_time`` still matches."""
    readings = iter([100.0, 100.0004, 512.0])
    monkeypatch.setattr("se.probe._process_identity", lambda pid: next(readings))
    assert probe_module._is_same_process(4321, 100.0)
    assert probe_module._is_same_process(4321, 100.0)  # float noise, not reuse
    assert not probe_module._is_same_process(4321, 100.0)  # pid was recycled
    assert not probe_module._is_same_process(4321, None)  # unproven identity


@pytest.mark.skipif(sys.platform != "win32", reason="Windows tree kill only")
def test_kill_tree_rechecks_identity_before_taskkill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pid recycled after the snapshot is not killed; a proven pid is.

    ``_windows_descendants`` learns pids from one snapshot and ``taskkill`` runs
    later; in between a descendant can exit and the OS can recycle its pid, so
    the recorded ``create_time`` must be compared again right before the kill
    list is built.
    """
    leader = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    recycled_pid = 990_001
    proven_pid = 990_002
    try:
        readings = {
            leader.pid: iter([50.0, 50.0]),
            recycled_pid: iter([60.0, 61.0]),
            proven_pid: iter([70.0, 70.0]),
        }
        monkeypatch.setattr("se.probe._process_identity", lambda pid: next(readings[pid]))
        monkeypatch.setattr(
            "se.probe._snapshot_processes",
            lambda: [
                (leader.pid, 1),
                (recycled_pid, leader.pid),
                (proven_pid, leader.pid),
            ],
        )
        calls: list[list[str]] = []
        monkeypatch.setattr("se.probe._bounded_taskkill", lambda args: calls.append(list(args)))
        probe_module._kill_tree(leader, {leader.pid: 50.0})
    finally:
        leader.kill()
        leader.wait()

    joined = [" ".join(call) for call in calls]
    assert not any(str(recycled_pid) in call for call in joined), joined
    assert any(str(proven_pid) in call for call in joined), joined


def test_output_is_written_to_the_ticket_log_files(tmp_path: Path) -> None:
    command = (
        f'"{sys.executable}" -c "'
        "import sys; print('out-marker'); print('err-marker', file=sys.stderr)"
        '"'
    )
    assert _gate(tmp_path, _block("TC-01", command), ["TC-01"]) == 0
    log_dir = tmp_path / "logs" / "T1.1-a1-N_gate"
    stdout_log = (log_dir / "stdout.log").read_text(encoding="utf-8", errors="replace")
    stderr_log = (log_dir / "stderr.log").read_text(encoding="utf-8", errors="replace")
    assert "out-marker" in stdout_log
    assert "err-marker" in stderr_log


def test_exception_during_polling_still_kills_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An interrupted poll (for example Ctrl-C during a 900s probe) must not leak.

    ``_tree_alive`` stands in for any exception raised after the leader exited
    while its grandchild is still alive: the outer ``finally`` must terminate
    the tree on both the job and the jobless path.
    """
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    pid_file = tmp_path / "grandchild.pid"
    script = tmp_path / "leader.py"
    script.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n",
        encoding="utf-8",
    )
    command = f'"{sys.executable}" "{script}" "{pid_file}"'

    real_tree_alive = probe_module._tree_alive
    calls = {"n": 0}

    def interrupted(
        process: subprocess.Popen[Any], job: int | None, known: dict[int, float | None]
    ) -> bool:
        calls["n"] += 1
        # The deploy command (exit 0) is judged first; only interrupt while
        # judging the probe that left its grandchild behind.
        if calls["n"] == 1:
            return real_tree_alive(process, job, known)
        raise RuntimeError("simulated interrupt")

    monkeypatch.setattr("se.probe._tree_alive", interrupted)
    pid: int | None = None
    try:
        with pytest.raises(RuntimeError):
            _gate(tmp_path, _block("TC-01", command), ["TC-01"], timeout_s=10.0)
        pid = int(pid_file.read_text(encoding="utf-8"))
        assert _wait_pid_gone(pid), f"grandchild {pid} survived an interrupted probe"
    finally:
        if pid is None and pid_file.is_file():
            try:
                pid = int(pid_file.read_text(encoding="utf-8"))
            except ValueError:
                pid = None
        if pid is not None:
            _kill_pid(pid)


def test_quoted_arguments_are_preserved(tmp_path: Path) -> None:
    command = f'"{sys.executable}" -c "import sys; print(\'a b\'); sys.exit(0)"'
    assert _gate(tmp_path, _block("TC-01", command), ["TC-01"]) == 0


@pytest.mark.skipif(sys.platform != "win32", reason="backslash paths are Windows-only")
def test_unquoted_windows_path_keeps_separators(tmp_path: Path) -> None:
    script = tmp_path / "sub" / "ok.py"
    script.parent.mkdir()
    script.write_text("raise SystemExit(0)", encoding="utf-8")
    command = f'"{sys.executable}" sub\\ok.py'
    assert _gate(tmp_path, _block("TC-01", command), ["TC-01"]) == 0


@pytest.mark.skipif(sys.platform != "win32", reason="backslash paths are Windows-only")
def test_quoted_windows_path_with_space_is_unwrapped(tmp_path: Path) -> None:
    script = tmp_path / "dir with space" / "ok.py"
    script.parent.mkdir()
    script.write_text("raise SystemExit(0)", encoding="utf-8")
    command = f'"{sys.executable}" "dir with space\\ok.py"'
    assert _gate(tmp_path, _block("TC-01", command), ["TC-01"]) == 0


def test_missing_test_md_returns_nonzero(tmp_path: Path) -> None:
    ticket = {"id": "T1.1-a1-N_gate", "anchors": {"test_cases": ["TC-01"]}}
    assert ProbeRunner(timeout_s=1.0).run(ticket, tmp_path) != 0


def test_missing_test_case_returns_nonzero(tmp_path: Path) -> None:
    assert _gate(tmp_path, _block("TC-01", OK), ["TC-99"]) != 0


def test_missing_probe_command_returns_nonzero(tmp_path: Path) -> None:
    text = "### TC-01\n\nrequirement: REQ-01\ndeploy_cmd: " + OK + "\n\n"
    assert _gate(tmp_path, text, ["TC-01"]) != 0


def test_missing_anchors_returns_nonzero(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "test.md").write_text(_block("TC-01", OK), encoding="utf-8")
    assert ProbeRunner(timeout_s=1.0).run({"id": "T1.1-a1-N_gate"}, tmp_path) != 0


def test_planning_test_md_commands_are_executable(tmp_path: Path) -> None:
    result = PlanningExecutor().run({"task_id": "P-TEST"}, tmp_path)
    document = result["result"]["payload"]["document"]
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "test.md").write_text(document, encoding="utf-8")
    # §4.5 step 5: the gate runs in the worktree and checks the artifact the
    # ticket produced there (T1.1's allowed file), not state.json in the run dir.
    worktree = tmp_path / "worktree"
    (worktree / "src").mkdir(parents=True)
    (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    ticket = {"id": "P-TEST", "task_id": "P-TEST", "anchors": {"test_cases": ["TC-01"]}}
    assert ProbeRunner(timeout_s=30.0, cwd=worktree).run(ticket, tmp_path) == 0


def test_runner_is_callable_as_probe_port(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "test.md").write_text(_block("TC-01", OK), encoding="utf-8")
    runner = ProbeRunner(timeout_s=10.0)
    ticket = {"id": "T1.1-a1-N_gate", "anchors": {"test_cases": ["TC-01"]}}
    assert runner(ticket, tmp_path) == 0


def test_multiline_probe_command_continuation_executes(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    (run_dir / "artifacts").mkdir(parents=True)
    ok_probe = (
        f'probe_cmd: "{sys.executable}" -c "\n'
        "value = 2 + 2\n"
        "if value != 4:\n"
        "    raise SystemExit(1)\n"
        '"\n'
    )
    (run_dir / "artifacts" / "test.md").write_text(
        "### TC-01\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
        "expected: ok\ndeploy_cmd: " + OK + "\n" + ok_probe + "\n",
        encoding="utf-8",
    )
    ticket = {"id": "T1.1-a1-N_code", "anchors": {"test_cases": ["TC-01"]}}
    assert ProbeRunner(timeout_s=30.0).run(ticket, run_dir) == 0

    failing = ok_probe.replace("value = 2 + 2", "value = 2 + 1")
    (run_dir / "artifacts" / "test.md").write_text(
        "### TC-01\n\nrequirement: REQ-01\npreconditions: none\ninput: none\n"
        "expected: ok\ndeploy_cmd: " + OK + "\n" + failing + "\n",
        encoding="utf-8",
    )
    assert ProbeRunner(timeout_s=30.0).run(ticket, run_dir) != 0


def test_single_line_semicolon_probe_executes(tmp_path: Path) -> None:
    probe = f'"{sys.executable}" -c "x=1; assert x==1, \'ok\'; raise SystemExit(0)"'
    assert _gate(tmp_path, _block("TC-01", probe), ["TC-01"]) == 0


def test_probe_python_command_does_not_leave_bytecode_in_worktree(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    worktree = tmp_path / "worktree"
    (run_dir / "artifacts").mkdir(parents=True)
    worktree.mkdir()
    (worktree / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    probe = f'"{sys.executable}" -c "import sample; assert sample.VALUE == 1"'
    (run_dir / "artifacts" / "test.md").write_text(
        _block("TC-01", probe), encoding="utf-8"
    )
    ticket = {"id": "T1.1-a1-N_code", "anchors": {"test_cases": ["TC-01"]}}

    assert ProbeRunner(timeout_s=30.0, cwd=worktree).run(ticket, run_dir) == 0
    assert not list(worktree.rglob("__pycache__"))
    assert not list(worktree.rglob("*.pyc"))


def test_probe_python_commands_are_pinned_to_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe's default text-mode writes must be UTF-8, even on Windows cp936."""
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    run_dir = tmp_path / "run"
    worktree = tmp_path / "worktree"
    (run_dir / "artifacts").mkdir(parents=True)
    worktree.mkdir()
    (worktree / "write_probe.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "assert sys.flags.utf8_mode == 1, sys.flags\n"
        "with open('generated_test.dart', 'w') as handle:\n"
        "    handle.write(\"const word = '贝贝单词';\\n\")\n"
        "assert Path('generated_test.dart').read_text(encoding='utf-8') == "
        "\"const word = '贝贝单词';\\n\"\n",
        encoding="utf-8",
    )
    probe = f'"{sys.executable}" write_probe.py'
    (run_dir / "artifacts" / "test.md").write_text(
        _block("TC-01", probe), encoding="utf-8"
    )
    ticket = {"id": "T1.3-a1-N_code", "anchors": {"test_cases": ["TC-01"]}}

    assert ProbeRunner(timeout_s=30.0, cwd=worktree).run(ticket, run_dir) == 0
