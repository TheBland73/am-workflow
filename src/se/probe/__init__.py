"""Probe runner (G-03): run ``test.md`` commands and judge them by exit code.

The gate (G-05) reads the ``anchors.test_cases`` of a ticket, finds the matching
``### TC-<id>`` blocks in ``artifacts/test.md``, and executes each block's
``deploy_cmd`` followed by its ``probe_cmd``.  Commands are executed directly
(no shell): the exit code is the only verdict, and a timeout kills the whole
process tree so a pipe-holding grandchild cannot wedge the caller.
"""

from __future__ import annotations

import os
import json
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psutil

from ._internal import command_error as _command_error
from ._internal import parse_blocks as _parse_blocks
from ._internal import split_command as _split_command

__all__ = ["ProbeRunner"]

#: spec-infra §1.3 ``timeouts.probe_s``: one probe command, in seconds.
_DEFAULT_TIMEOUT_S = 900.0
#: Upper bound for reaping the leader after killing the process tree.
_STOP_TIMEOUT_S = 1.0
#: Upper bound for one ``taskkill`` invocation; a hung helper must not hang us.
_TASKKILL_TIMEOUT_S = 0.5
#: One poll slice: how often the tree is re-checked while the leader runs.
_POLL_INTERVAL_S = 0.05
#: Tighter slice when no job tracks the tree: an intermediate launcher (a venv
#: ``python.exe`` trampoline) can be short-lived, and its pid must be recorded
#: before it exits so its orphaned children keep resolving to the command.
_JOBLESS_POLL_INTERVAL_S = 0.01
#: Windows ``CREATE_SUSPENDED``: the leader cannot run, and therefore cannot
#: spawn an escapee, until it has been put in the job object.
_CREATE_SUSPENDED = 0x00000004
#: ``create_time`` is re-read from the OS, so allow for float representation
#: noise while still distinguishing two different processes on one pid.
_IDENTITY_TOLERANCE_S = 0.01
#: 未启动/启动前错误：与自然非0及超时分离，且不冒充通过。
_START_ERROR_EXIT_CODE = 125
#: 截止时间到达时命令树仍存活；只有这个 124 才由运行器合成。
_TIMEOUT_EXIT_CODE = 124
_RESULT_VERSION = 1


def _read_test_md(run_dir: Path) -> str | None:
    try:
        return (run_dir / "artifacts" / "test.md").read_text(encoding="utf-8")
    except OSError:
        return None


def _requested_ids(ticket: Mapping[str, Any]) -> list[str]:
    anchors = ticket.get("anchors")
    if not isinstance(anchors, Mapping):
        return []
    raw = anchors.get("test_cases")
    if isinstance(raw, str):
        return [raw] if raw else []
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw if str(item)]
    return []


def _popen_kwargs(suspend: bool) -> dict[str, Any]:
    """Isolate the child's tree and, on Windows, hold it until it joins the job.

    ``CREATE_SUSPENDED`` closes the spawn-before-assignment window: without it
    the leader can fork a grandchild in the interval between ``Popen`` returning
    and ``AssignProcessToJobObject`` running, and that grandchild would never
    belong to the job.  POSIX instead gets its own session so ``killpg`` only
    hits the command's tree.
    """
    if sys.platform == "win32":
        return {"creationflags": _CREATE_SUSPENDED} if suspend else {}
    return {"start_new_session": True}


def _resume_process(process: subprocess.Popen[Any]) -> None:
    """Resume a leader created with ``CREATE_SUSPENDED`` (Windows only).

    Called whether or not the job assignment succeeded: a suspended leader that
    is never resumed would hang forever, turning a job failure into a gate hang.
    """
    if sys.platform != "win32":
        return
    try:
        psutil.Process(process.pid).resume()
    except psutil.Error:
        # The process already exited or access was denied; there is nothing
        # left to resume and the tree cleanup still knows the pid.
        pass


def _process_identity(pid: int) -> float | None:
    """Return ``create_time`` for *pid*, or None when it cannot be read.

    None covers both "the process is already gone" (a fast launcher may exit
    before its first observation) and "access denied"; either way the pid
    identity is unproven.
    """
    try:
        return float(psutil.Process(pid).create_time())
    except psutil.Error:
        return None


def _is_same_process(pid: int, expected: float | None) -> bool:
    """Whether *pid* still names the process whose ``create_time`` we recorded.

    A pid can be recycled by the OS as soon as its previous process exits;
    killing by pid alone would then hit an unrelated process.  An unrecorded
    identity can never be proven, so it is treated as a mismatch (never kill).
    """
    if expected is None:
        return False
    current = _process_identity(pid)
    return current is not None and abs(current - expected) <= _IDENTITY_TOLERANCE_S


_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001

#: ``JobObjectBasicAccountingInformation``: the struct's ``ActiveProcesses``
#: tells whether the tree still has live members after the leader exited.
_JOB_ACCOUNTING_CLASS = 1
#: ``JobObjectExtendedLimitInformation``: the only class that carries the
#: ``LimitFlags`` field; the basic accounting class cannot set a limit.
_JOB_EXTENDED_LIMIT_CLASS = 9
#: Terminate every member when the last handle to the job closes.  The OS runs
#: this during process teardown even when the orchestrator dies without reaching
#: its ``finally``, so a crash cannot orphan the probe tree.
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


def _kernel32() -> Any:
    import ctypes

    return getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)


def _job_set_kill_on_close(job: int) -> bool:
    """Bind the job members' lifetime to the job handle.

    Without ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` a crash or forced kill of the
    orchestrator merely closes the handle during process teardown; the OS does
    not terminate the members, and the probe descendants survive as orphans that
    no ``state.json`` reconciliation knows about.
    """
    import ctypes

    class _BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimitInformation),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    info = _ExtendedLimitInformation()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    set_info = _kernel32().SetInformationJobObject
    set_info.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    set_info.restype = ctypes.c_int
    return bool(
        set_info(
            job,
            _JOB_EXTENDED_LIMIT_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
    )


def _windows_job() -> int | None:
    """Create a job object so the whole tree dies even across launcher processes.

    A job that cannot take ``KILL_ON_JOB_CLOSE`` is discarded: relying on an
    explicit ``TerminateJobObject`` alone would reintroduce the orphan-on-crash
    window this limit exists to close, so the caller falls back to the
    identity-checked tree kill instead.
    """
    import ctypes

    create = _kernel32().CreateJobObjectW
    create.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    job = create(None, None) or None
    if job is None:
        return None
    if not _job_set_kill_on_close(job):
        _job_close(job)
        return None
    return job


def _job_assign(job: int, pid: int) -> bool:
    """Put the freshly spawned leader in the job so its whole tree is bound.

    Kept as a module-level ``_job_assign`` on purpose: the ticket verify swaps
    this attribute to force the "job unavailable" worst case, so the patch must
    intercept the real assignment call.
    """
    import ctypes

    kernel32 = _kernel32()
    open_process = kernel32.OpenProcess
    open_process.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    open_process.restype = ctypes.c_void_p
    assign = kernel32.AssignProcessToJobObject
    assign.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    assign.restype = ctypes.c_int
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    handle = open_process(_PROCESS_TERMINATE | _PROCESS_SET_QUOTA, False, pid)
    if not handle:
        return False
    try:
        return bool(assign(job, handle))
    finally:
        close(handle)


def _job_active_processes(job: int) -> int | None:
    """Return how many live processes the job still holds, or None if unreadable."""
    import ctypes

    class _Accounting(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_longlong),
            ("TotalKernelTime", ctypes.c_longlong),
            ("ThisPeriodTotalUserTime", ctypes.c_longlong),
            ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
            ("TotalPageFaultCount", ctypes.c_uint32),
            ("TotalProcesses", ctypes.c_uint32),
            ("ActiveProcesses", ctypes.c_uint32),
            ("TotalTerminatedProcesses", ctypes.c_uint32),
        ]

    info = _Accounting()
    query = _kernel32().QueryInformationJobObject
    query.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    query.restype = ctypes.c_int
    if not query(job, _JOB_ACCOUNTING_CLASS, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return int(info.ActiveProcesses)


def _job_terminate(job: int) -> bool:
    import ctypes

    terminate = _kernel32().TerminateJobObject
    terminate.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    terminate.restype = ctypes.c_int
    return bool(terminate(job, 1))


def _job_close(job: int) -> None:
    import ctypes

    close = _kernel32().CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    close(job)


_TH32CS_SNAPPROCESS = 0x00000002
_MAX_PATH_W = 260


def _snapshot_processes() -> list[tuple[int, int]] | None:
    """Return ``(pid, parent_pid)`` for every process, or None if unreadable."""
    import ctypes

    class _ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("cntUsage", ctypes.c_uint32),
            ("th32ProcessID", ctypes.c_uint32),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_uint32),
            ("cntThreads", ctypes.c_uint32),
            ("th32ParentProcessID", ctypes.c_uint32),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_uint32),
            ("szExeFile", ctypes.c_wchar * _MAX_PATH_W),
        ]

    kernel32 = _kernel32()
    create = kernel32.CreateToolhelp32Snapshot
    create.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    create.restype = ctypes.c_void_p
    first = kernel32.Process32FirstW
    first.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    first.restype = ctypes.c_int
    step = kernel32.Process32NextW
    step.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    step.restype = ctypes.c_int
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int

    snapshot = create(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return None
    entries: list[tuple[int, int]] = []
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
        if not first(snapshot, ctypes.byref(entry)):
            return None
        entries.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
        while step(snapshot, ctypes.byref(entry)):
            entries.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
    finally:
        close(snapshot)
    return entries


def _windows_descendants(pid: int, entries: list[tuple[int, int]]) -> list[int]:
    """Return every live descendant of *pid* in one process snapshot."""
    children: dict[int, list[int]] = {}
    for child_pid, parent_pid in entries:
        children.setdefault(parent_pid, []).append(child_pid)
    found: list[int] = []
    seen: set[int] = {pid}
    stack = list(children.get(pid, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        found.append(current)
        stack.extend(children.get(current, []))
    return found


def _refresh_tree(identities: dict[int, float | None]) -> set[int] | None:
    """Add newly observed descendants to *identities*; return the live pid set.

    *identities* maps every pid attributed to the command to the ``create_time``
    recorded when it was first attributed (None if that read failed).  A parent
    link outlives its parent, so an orphaned grandchild stays attributable after
    the intermediate that spawned it (for example a venv launcher) has exited.
    A dead parent cannot have been recycled into a live process, so its stale
    link is still trusted; a *live* process on a tracked parent pid must prove
    the identity before its children are followed.

    None means the snapshot itself was unreadable.
    """
    entries = _snapshot_processes()
    if entries is None:
        return None
    alive = {pid for pid, _ in entries}
    changed = True
    while changed:
        changed = False
        for pid, parent in entries:
            if pid in identities or parent not in identities:
                continue
            if parent in alive and not _is_same_process(parent, identities[parent]):
                continue
            identities[pid] = _process_identity(pid)
            changed = True
    return alive


def _bounded_taskkill(args: list[str]) -> None:
    """Run one ``taskkill`` with a hard bound; a hung helper must not hang us."""
    try:
        subprocess.run(args, capture_output=True, check=False, timeout=_TASKKILL_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _kill_tree(process: subprocess.Popen[Any], identities: dict[int, float | None]) -> None:
    """Terminate the direct child *and* any grandchildren it spawned (fallback).

    On Windows ``taskkill /T`` cannot reach a child through an already-dead
    leader, so every attributed descendant is killed by pid first.  Each pid is
    re-checked against the ``create_time`` recorded at attribution: a recycled
    pid must never be hit, and a pid whose identity was never recorded is left
    alone.  The leader's own pid is only hit while it still proves its identity.
    """
    if sys.platform == "win32":
        entries = _snapshot_processes()
        alive = {pid for pid, _ in entries} if entries is not None else set()
        leader_is_ours = _is_same_process(process.pid, identities.get(process.pid))
        candidates: set[int] = set()
        if entries is not None and leader_is_ours:
            # Enumerate through a live, identity-proven leader; its children are
            # genuinely part of this tree even if polling has not seen them yet.
            # Reading ``create_time`` now records the identity that must still
            # match at kill time.
            for pid in _windows_descendants(process.pid, entries):
                if pid not in identities:
                    identities[pid] = _process_identity(pid)
                candidates.add(pid)
        for pid in identities:
            if pid == process.pid or pid not in alive:
                continue
            candidates.add(pid)
        # The snapshot and the identity reads above are stale by the time
        # ``taskkill`` starts: a candidate may have exited and had its pid
        # recycled.  Re-check every candidate against its recorded
        # ``create_time`` immediately before building the kill list; a pid
        # whose identity cannot be proven is never killed.
        victims = {pid for pid in candidates if _is_same_process(pid, identities.get(pid))}
        if victims:
            args = ["taskkill", "/F"]
            for pid in sorted(victims):
                args += ["/PID", str(pid)]
            _bounded_taskkill(args)
        # ``taskkill /T`` on a recycled leader pid would take out an unrelated
        # tree, so the leader must also still prove its identity at kill time.
        if _is_same_process(process.pid, identities.get(process.pid)):
            _bounded_taskkill(["taskkill", "/F", "/T", "/PID", str(process.pid)])
        return
    # ``start_new_session`` made the child a process-group leader, so its pid is
    # also the pgid even after the leader itself has been reaped.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        if process.poll() is None:
            process.kill()
    except PermissionError:
        if process.poll() is None:
            process.kill()


def _tree_alive(
    process: subprocess.Popen[Any], job: int | None, identities: dict[int, float | None]
) -> bool:
    """Whether anything besides a reaped leader still belongs to the tree.

    On Windows the job object is the primary witness once the leader has
    exited.  When no job could be created or assigned (CI / sandbox worst
    case), fall back to the tracked parent links instead of declaring the tree
    empty.  On POSIX the leader's pid is the pgid while any member survives.
    """
    if sys.platform == "win32":
        if job is not None:
            active = _job_active_processes(job)
            # An unreadable job is not an empty tree: keep the command alive
            # until the deadline rather than reporting a leak as success.
            return active is None or active > 0
        alive = _refresh_tree(identities)
        if alive is None:
            # Enumeration failure cannot be read as "tree empty": keep the
            # command alive until the deadline so it can never pass as clean.
            return True
        for pid, expected in identities.items():
            if pid == process.pid or pid not in alive:
                continue
            # Unproven identity counts as alive: reporting a leak as success is
            # worse than a false timeout, and cleanup refuses to kill it.
            if expected is None or _is_same_process(pid, expected):
                return True
        return False
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_tree(
    process: subprocess.Popen[Any], job: int | None, identities: dict[int, float | None]
) -> None:
    """Kill the whole tree, then reap the leader with a hard, bounded wait.

    Output goes straight to files instead of pipes, so a grandchild holding an
    inherited handle can never keep the caller waiting.
    """
    if job is not None:
        # The job holds every process the command started, including a leader
        # that exited between spawning its child and the deadline.
        if not _job_terminate(job):
            _kill_tree(process, identities)
    else:
        _kill_tree(process, identities)
    try:
        process.wait(timeout=_STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass


def _locate_executable(name: str, cwd: Path) -> str | None:
    """Resolve the executable that argv[0] names, or return None when absent."""
    found: str | None
    if os.path.dirname(name):
        candidate = Path(name)
        if not candidate.is_absolute():
            candidate = cwd / candidate
        if candidate.is_file():
            return str(candidate.resolve())
        found = shutil.which(str(candidate))
    else:
        found = shutil.which(name)
    if not found:
        return None
    try:
        return str(Path(found).resolve())
    except OSError:
        return found


def _write_diagnostic(
    log_dir: Path,
    ticket_id: str,
    status: str,
    exit_code: int,
    commands: list[dict[str, Any]],
    error: str | None,
) -> None:
    """Persist G-112 without touching the orchestrator's result contract."""
    payload = {
        "version": _RESULT_VERSION,
        "ticket_id": ticket_id,
        "status": status,
        "exit_code": exit_code,
        "error": error,
        "commands": commands,
    }
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "probe-result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _preflight_failure(
    log_dir: Path,
    ticket_id: str,
    reason: str,
    *,
    commands: list[dict[str, Any]] | None = None,
    context: dict[str, str] | None = None,
) -> int:
    """Record a command that never started and return the distinct 125 code."""
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = (log_dir / "stdout.log").resolve()
    stderr_path = (log_dir / "stderr.log").resolve()
    stdout_path.touch(exist_ok=True)
    label = " ".join(
        item
        for item in (
            context.get("test_case", "") if context else "",
            context.get("field", "") if context else "",
        )
        if item
    )
    with stderr_path.open("a", encoding="utf-8") as err:
        err.write(f"[probe] {label + ': ' if label else ''}{reason}\n")
    entries = list(commands or [])
    if context is not None:
        entries.append(
            {
                **context,
                "status": "start_error",
                "runner_code": _START_ERROR_EXIT_CODE,
                "raw_exit_code": None,
                "timed_out": False,
                "executable": None,
                "stdout_log": str(stdout_path),
                "stderr_log": str(stderr_path),
                "reason": reason,
            }
        )
    _write_diagnostic(log_dir, ticket_id, "start_error", _START_ERROR_EXIT_CODE, entries, reason)
    return _START_ERROR_EXIT_CODE


def _run_command(
    argv: list[str], cwd: Path, timeout_s: float, log_dir: Path
) -> tuple[int, dict[str, Any]]:
    """Run one command and return its runner code plus argument-free diagnostics.

    stdout/stderr go straight to ``logs/<ticket-id>/stdout.log`` and
    ``stderr.log`` (the #12 pattern) instead of an anonymous temporary file, so
    a probe that times out or fails after a long wait still leaves evidence.

    A leader that exits by itself does not finish the command: a grandchild may
    still hold the inherited log handles (or keep working). The command only
    counts as finished once the whole tree is empty; otherwise the deadline
    terminates the tree and the result is 124. A natural exit 124 is ``nonzero``.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = (log_dir / "stdout.log").resolve()
    stderr_path = (log_dir / "stderr.log").resolve()
    executable = _locate_executable(argv[0], cwd)
    job = _windows_job() if sys.platform == "win32" else None
    with (
        stdout_path.open("a", encoding="utf-8", errors="replace") as out,
        stderr_path.open("a", encoding="utf-8", errors="replace") as err,
    ):
        # One file accumulates every command of the ticket. The header names
        # only the executable: arguments can contain credentials and a failed
        # launch must not echo them into diagnostics.
        header = "### " + argv[0] + "\n"
        out.write(header)
        err.write(header)
        out.flush()
        err.flush()
        try:
            probe_env = os.environ.copy()
            # Probe commands are verification, not build artifacts.  Without
            # this, ``python probe.py`` inside a fresh ticket worktree creates
            # ``__pycache__`` after the drift check and the reviewer sees an
            # out-of-scope file in the final diff.  Keep the override local to
            # this child so the orchestrator's own Python process is unchanged.
            probe_env["PYTHONDONTWRITEBYTECODE"] = "1"
            # Probes are generated and run on the same Windows host.  Its
            # legacy code page (cp936 here) makes Python's default text-mode
            # ``open()`` emit bytes that Flutter's UTF-8 reader rejects.  The
            # orchestrator may be launched with ``-X utf8``, but that flag is
            # not an environment variable and is not inherited by this child.
            # Pin UTF-8 for every probe process (and any Python it spawns).
            probe_env["PYTHONUTF8"] = "1"
            probe_env["PYTHONIOENCODING"] = "utf-8"
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                env=probe_env,
                **_popen_kwargs(job is not None),
            )
        except OSError as exc:
            if job is not None:
                _job_close(job)
            missing = isinstance(exc, FileNotFoundError)
            reason = (
                f"executable not found: {argv[0]}"
                if missing
                else f"could not start executable {argv[0]} ({type(exc).__name__})"
            )
            err.write(f"[probe] {reason}\n")
            return _START_ERROR_EXIT_CODE, {
                "status": "start_error",
                "runner_code": _START_ERROR_EXIT_CODE,
                "raw_exit_code": None,
                "timed_out": False,
                "executable": executable,
                "stdout_log": str(stdout_path),
                "stderr_log": str(stderr_path),
                "reason": reason,
            }
        if executable is None:
            executable = argv[0]
        # Every attributed pid keeps its ``create_time``; a pid alone is not an
        # identity, because the OS may recycle it once the process exits.
        identities: dict[int, float | None] = {process.pid: _process_identity(process.pid)}
        tree_done = False
        try:
            if job is not None:
                assigned = False
                try:
                    assigned = _job_assign(job, process.pid)
                finally:
                    # The leader was created suspended; it must run whether or
                    # not it joined the job, or the command can never finish.
                    _resume_process(process)
                if not assigned:
                    _job_close(job)
                    job = None
            poll_s = (
                _JOBLESS_POLL_INTERVAL_S
                if sys.platform == "win32" and job is None
                else _POLL_INTERVAL_S
            )
            deadline = time.monotonic() + timeout_s
            # Tight polling is only needed until the short-lived launcher has
            # been mapped; a grace period covers a slow one.
            tight_until = time.monotonic() + 1.0
            runner_code = 1
            raw_exit_code: int | None = None
            timed_out = False
            status = "nonzero"
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    # The leader may already have exited naturally while a
                    # descendant held the tree open. Preserve that raw code;
                    # a leader still running has no natural exit code.
                    raw_exit_code = process.poll()
                    _terminate_tree(process, job, identities)
                    tree_done = True
                    runner_code = _TIMEOUT_EXIT_CODE
                    timed_out = True
                    status = "timeout"
                    break
                if process.poll() is None:
                    if sys.platform == "win32" and job is None:
                        _refresh_tree(identities)
                        if len(identities) > 1 or time.monotonic() >= tight_until:
                            # The launcher is mapped (or had enough time to
                            # be), so later descendants link to a known pid
                            # even at the normal poll rate.
                            poll_s = _POLL_INTERVAL_S
                    try:
                        process.wait(timeout=min(remaining, poll_s))
                    except subprocess.TimeoutExpired:
                        pass
                    continue
                if not _tree_alive(process, job, identities):
                    tree_done = True
                    raw_exit_code = process.returncode
                    if raw_exit_code is None:
                        raw_exit_code = 1
                    runner_code = raw_exit_code
                    status = "passed" if raw_exit_code == 0 else "nonzero"
                    break
                time.sleep(min(remaining, poll_s))
        finally:
            # Any exit that did not prove the tree empty — most plausibly a
            # KeyboardInterrupt while a probe may run for 900s — must leave
            # nothing behind. Closing a job handle alone does not terminate
            # its members, so terminate the tree explicitly on both platforms
            # before closing the handle.
            if not tree_done:
                _terminate_tree(process, job, identities)
            if job is not None:
                _job_close(job)
    detail = {
        "status": status,
        "runner_code": runner_code,
        "raw_exit_code": raw_exit_code,
        "timed_out": timed_out,
        "executable": executable,
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
        "reason": None,
    }
    return runner_code, detail


class ProbeRunner:
    """Run the deploy / probe commands of selected test cases (G-03, G-04).

    ``test.md`` is always read from the run directory.  Commands execute in
    ``cwd`` when one is given, otherwise in that same run directory.  Coding
    tickets pass their worktree as ``cwd`` (spec-orchestrator §4.5 step 5: the
    gate runs in the same worktree as the ticket), while ``run`` still receives
    the run directory that holds ``artifacts/test.md``.
    """

    def __init__(
        self, timeout_s: float = _DEFAULT_TIMEOUT_S, *, cwd: str | Path | None = None
    ) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        self._timeout = float(timeout_s)
        self._cwd = Path(cwd) if cwd is not None else None

    def run(self, ticket: Mapping[str, Any], run_dir: Path) -> int:
        """Return 0 only when every selected ``deploy_cmd`` and ``probe_cmd`` exits 0."""
        log_id = str(ticket.get("id") or ticket.get("task_id") or "probe")
        log_dir = (Path(run_dir) / "logs" / log_id).resolve()
        text = _read_test_md(run_dir)
        if text is None:
            return _preflight_failure(log_dir, log_id, "artifacts/test.md is missing or unreadable")
        blocks = _parse_blocks(text)
        ids = _requested_ids(ticket)
        if not ids:
            return _preflight_failure(
                log_dir, log_id, "ticket anchors.test_cases is missing or empty"
            )
        cwd = self._cwd if self._cwd is not None else Path(run_dir)
        # D-064 layout: ``logs/<ticket-id>/``; shared with the #12 executor so
        # every command's output stays with the ticket that produced it.
        # Validate the complete selected test-case set before launching any
        # child.  A malformed later test case or field is a preflight error,
        # not a reason to leave earlier side effects behind.
        planned: list[tuple[dict[str, str], list[str]]] = []
        for tc_id in ids:
            block = blocks.get(tc_id)
            if block is None:
                return _preflight_failure(
                    log_dir,
                    log_id,
                    f"test case {tc_id} is missing from artifacts/test.md",
                )
            for field in ("deploy_cmd", "probe_cmd"):
                stage = "deploy" if field == "deploy_cmd" else "probe"
                context = {"test_case": tc_id, "stage": stage, "field": field}
                command = block.get(field, "")
                if not command:
                    return _preflight_failure(
                        log_dir,
                        log_id,
                        f"{field} is missing for {tc_id}",
                        context=context,
                    )
                parse_error = _command_error(command)
                argv = _split_command(command)
                if parse_error is not None or argv is None:
                    return _preflight_failure(
                        log_dir,
                        log_id,
                        f"{field} cannot be executed: {parse_error or 'command could not be parsed safely'}",
                        context=context,
                    )
                planned.append((context, argv))
        executed: list[dict[str, Any]] = []
        for context, argv in planned:
            code, detail = _run_command(argv, cwd, self._timeout, log_dir)
            entry = {**context, **detail}
            executed.append(entry)
            if code != 0:
                top_error = detail["reason"] if detail["status"] == "start_error" else None
                _write_diagnostic(log_dir, log_id, str(entry["status"]), code, executed, top_error)
                return code
        _write_diagnostic(log_dir, log_id, "passed", 0, executed, None)
        return 0

    def __call__(self, ticket: Mapping[str, Any], run_dir: Path) -> int:
        """Allow use directly as the orchestrator's probe port (Callable)."""
        return self.run(ticket, run_dir)
