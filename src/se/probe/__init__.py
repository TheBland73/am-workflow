"""Probe runner (G-03): run ``test.md`` commands and judge them by exit code.

The gate (G-05) reads the ``anchors.test_cases`` of a ticket, finds the matching
``### TC-<id>`` blocks in ``artifacts/test.md``, and executes each block's
``deploy_cmd`` followed by its ``probe_cmd``.  Commands are executed directly
(no shell): the exit code is the only verdict, and a timeout kills the whole
process tree so a pipe-holding grandchild cannot wedge the caller.
"""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psutil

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

_TC_HEADING = re.compile(r"^###\s+(TC-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\s*$")
_FIELD = re.compile(r"^(requirement|preconditions|input|expected|deploy_cmd|probe_cmd)\s*:\s?(.*)$")


def _read_test_md(run_dir: Path) -> str | None:
    try:
        return (run_dir / "artifacts" / "test.md").read_text(encoding="utf-8")
    except OSError:
        return None


def _parse_blocks(text: str) -> dict[str, dict[str, str]]:
    """Map ``TC-<id>`` to its fields; non-field lines continue the active field.

    A long ``probe_cmd`` may be written as a single-line ``python -c "..."`` or
    as a first line followed by Python continuation lines until the next known
    field line or TC heading.  Continuation lines keep their newlines so the
    quoted code stays valid Python for ``python -c`` while ``shlex`` parses it
    as one argv item.
    """
    blocks: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    active: str | None = None
    lines: list[str] = []

    def flush() -> None:
        nonlocal active, lines
        if current is not None and active is not None:
            current[active] = "\n".join(lines).strip()
        active = None
        lines = []

    for raw in text.splitlines():
        line = raw.rstrip("\r")
        heading = _TC_HEADING.match(line)
        if heading is not None:
            flush()
            current = blocks.setdefault(heading.group(1), {})
            continue
        if line.startswith("### "):
            flush()
            current = None
            continue
        if current is None:
            continue
        field = _FIELD.match(line)
        if field is not None:
            flush()
            active = field.group(1)
            lines = [field.group(2).strip()]
            continue
        if active is not None:
            lines.append(line)
    flush()
    return blocks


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


def _strip_windows_quotes(token: str) -> str:
    """Drop one matched pair of quotes that non-POSIX ``shlex`` keeps in the token."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


def _split_command(command: str) -> list[str] | None:
    """Split one command line into argv without a shell (quotes and spaces kept).

    POSIX ``shlex`` treats ``\\`` as an escape, which silently mangles unquoted
    Windows paths (``C:\\Python313\\python.exe`` -> ``C:Python313python.exe``).
    On Windows split in non-POSIX mode so separators survive, then remove the
    surrounding quotes that mode leaves on quoted arguments.
    """
    windows = sys.platform == "win32"
    try:
        argv = shlex.split(command, posix=not windows)
    except ValueError:
        return None
    if windows:
        argv = [_strip_windows_quotes(token) for token in argv]
    return argv or None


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


def _run_command(argv: list[str], cwd: Path, timeout_s: float, log_dir: Path) -> int:
    """Run one command; return its exit code, or 124 when the tree outlived it.

    stdout/stderr go straight to ``logs/<ticket-id>/stdout.log`` and
    ``stderr.log`` (the #12 pattern) instead of an anonymous temporary file, so
    a probe that times out or fails after a long wait still leaves evidence.

    A leader that exits by itself does not finish the command: a grandchild may
    still hold the inherited log handles (or keep working). The command only
    counts as finished once the whole tree is empty; otherwise the deadline
    terminates the tree and the result is 124.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = log_dir / "stdout.log"
    stderr_path = log_dir / "stderr.log"
    job = _windows_job() if sys.platform == "win32" else None
    with (
        stdout_path.open("a", encoding="utf-8", errors="replace") as out,
        stderr_path.open("a", encoding="utf-8", errors="replace") as err,
    ):
        # One file accumulates every command of the ticket; mark which command
        # produced the lines that follow.
        header = "### " + " ".join(argv) + "\n"
        out.write(header)
        err.write(header)
        out.flush()
        err.flush()
        try:
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                **_popen_kwargs(job is not None),
            )
        except OSError:
            if job is not None:
                _job_close(job)
            return 1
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
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_tree(process, job, identities)
                    tree_done = True
                    return 124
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
    code = process.returncode
    return code if code is not None else 1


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
        text = _read_test_md(run_dir)
        if text is None:
            return 1
        blocks = _parse_blocks(text)
        ids = _requested_ids(ticket)
        if not ids:
            return 1
        cwd = self._cwd if self._cwd is not None else Path(run_dir)
        # D-064 layout: ``logs/<ticket-id>/``; shared with the #12 executor so
        # every command's output stays with the ticket that produced it.
        log_id = ticket.get("id") or ticket.get("task_id") or "probe"
        log_dir = Path(run_dir) / "logs" / str(log_id)
        for tc_id in ids:
            block = blocks.get(tc_id)
            if block is None:
                return 1
            for field in ("deploy_cmd", "probe_cmd"):
                command = block.get(field, "")
                if not command:
                    return 1
                argv = _split_command(command)
                if argv is None:
                    return 1
                code = _run_command(argv, cwd, self._timeout, log_dir)
                if code != 0:
                    return code
        return 0

    def __call__(self, ticket: Mapping[str, Any], run_dir: Path) -> int:
        """Allow use directly as the orchestrator's probe port (Callable)."""
        return self.run(ticket, run_dir)
