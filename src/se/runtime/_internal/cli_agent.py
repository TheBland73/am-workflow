"""Real CLI agent executor (G-23) for ``cli`` tickets (D-092).

One ticket is one child process (D-006). The executor writes the input package
to ``logs/<ticket-id>/input.json`` (D-036 / D-064), hands it to the harness,
captures stdout / stderr into the same log directory, and reads the structured
envelope from ``logs/<ticket-id>/result.json``.

A registered harness (``claude``) is started the way that harness is meant to
be used: its executable name is resolved through ``PATH`` / ``PATHEXT`` (npm on
Windows exposes ``claude.CMD``, which ``CreateProcess`` will not find from the
bare ``claude`` argv[0]), the input package is fed on stdin as the prompt, and
the ``--output-format json`` reply on stdout is used as the final result when no
``result.json`` was written. An explicit argv sequence keeps the fake-harness
contract: the input path is appended last.

The child's stdout / stderr are redirected straight to files, so no pipe reader
can keep the call alive. On timeout, cancellation (``on_poll`` returning true),
or normal exit leftovers the whole process tree is killed — a Windows job
object with ``KILL_ON_JOB_CLOSE`` (assigned while the leader is suspended, with
a ``taskkill /F /T`` / psutil fallback), POSIX ``killpg`` on the child's own
session — and only the leader's process handle is reaped, with a hard bound. A
grandchild may outlive the direct child while still holding the inherited log
handles, so the tree kill must not be skipped just because the leader already
exited (#36).
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import psutil

from .capabilities import capabilities_to_claude_args
from .usage import cli_usage_report

#: v1 harness registry (G-75 / D-010): only Claude Code headless is registered.
#: ``pi`` has no agreed headless flags yet, so an unknown name is rejected at
#: construction instead of running with guessed arguments. A ``-p`` run cannot
#: answer an interactive permission prompt, so registered ``claude`` defaults to
#: ``--permission-mode acceptEdits`` (verified with ``claude --help``, #26):
#: file edits are accepted and the tool surface still comes from
#: ``--allowedTools``.
_HARNESS_COMMANDS: dict[str, tuple[str, ...]] = {
    "claude": (
        "claude",
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits",
    ),
}

#: Harnesses that take the input package as a stdin prompt and answer on stdout
#: instead of reading an argv path and writing ``result.json`` themselves.
_STDIN_HARNESSES = frozenset({"claude"})

#: Host Claude Code model-routing variables. They are removed from the copied
#: child environment (the parent is never mutated); a registered claude child is
#: then routed explicitly to the selected model. Base URL and credentials are
#: deliberately absent here and keep flowing so the child reaches its endpoint.
_SCRUBBED_ENV = frozenset(
    {
        "ANTHROPIC_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "CLAUDE_CODE_SUBAGENT_MODEL",
    }
)

#: Keys of the unified output envelope (D-026). The stdin prompt asks a harness
#: to write this bare object to ``result.json``; an explicit-argv harness wraps
#: it as ``{"pid": ..., "envelope": ...}``.
_ENVELOPE_KEYS = frozenset({"files_modified", "evidence", "payload", "self_report"})

#: Hard upper bound for the second wait after killing the tree.
_STOP_TIMEOUT_S = 5.0
#: Bound for waiting until killed Windows job members are actually gone.
_TREE_DRAIN_TIMEOUT_S = 2.0

#: One wait/cancel slice: how often control is polled while a ticket runs (#36).
_POLL_SLICE_S = 0.05
#: Bounded grace after ``on_poll`` requests cancellation for the leader to
#: finish an exit already in progress. On Windows a callback can observe the
#: leader as gone (psutil) a few milliseconds before the kernel signals the
#: leader's process handle, so killing immediately would misclassify a valid
#: normal completion at the boundary as interrupted (#36 reopen).
_CANCEL_EXIT_GRACE_S = 0.5
#: Tighter slice while no Windows job tracks the tree, so a short-lived
#: launcher's children are attributed before it exits.
_JOBLESS_POLL_SLICE_S = 0.01
#: ``create_time`` is re-read from the OS; allow float noise but still
#: distinguish two different processes reusing one pid.
_IDENTITY_TOLERANCE_S = 0.001
_TH32CS_SNAPPROCESS = 0x00000002
_MAX_PATH_W = 260

#: Windows ``CREATE_SUSPENDED``: hold the leader until it joins the job object.
_CREATE_SUSPENDED = 0x00000004
#: Terminate every job member when the last handle closes (crash safety).
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_EXTENDED_LIMIT_CLASS = 9

#: A ticket id is a single path component under ``logs/``; separators or ``..``
#: would escape the run directory (D-017). The orchestrator derives ticket ids
#: from validated task / node ids, and this guards seeded / direct callers.
_SAFE_TICKET_ID = re.compile(r"[A-Za-z0-9._-]+")


def _log_component(ticket_id: object) -> str:
    """Return *ticket_id* when it is safe as one path component, else raise."""
    if (
        not isinstance(ticket_id, str)
        or _SAFE_TICKET_ID.fullmatch(ticket_id) is None
        or ticket_id in {".", ".."}
    ):
        raise ValueError(f"不安全的票 id：{ticket_id!r}（只允许 [A-Za-z0-9._-]）")
    return ticket_id


# Job-object rights used by ``assign_process_to_job`` (Windows).
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001


def _popen_kwargs(suspend: bool) -> dict[str, Any]:
    """Isolate the child's tree; on Windows hold it until it joins the job."""
    if sys.platform == "win32":
        return {"creationflags": _CREATE_SUSPENDED} if suspend else {}
    return {"start_new_session": True}


def _resolve_executable(token: str) -> str:
    """Resolve a harness executable through ``PATH`` and ``PATHEXT``.

    ``CreateProcess`` only appends ``.exe``: an npm-installed ``claude.CMD`` is
    invisible to ``Popen(["claude", ...])`` but is found by ``shutil.which``.
    """
    found = shutil.which(token)
    return found if found is not None else token


def _harness_key(command: str) -> str | None:
    """Map an exact registry name *or* a path to a registered executable.

    ``harness.claude_bin`` (spec-infra §1.3) defaults to ``"claude"`` but an
    operator may set a path such as ``C:\\tools\\claude.exe`` or the npm shim
    ``claude.CMD``; both must keep the registered headless flags. A bare,
    unknown name such as ``"pi"`` is still rejected at construction.
    """
    if command in _HARNESS_COMMANDS:
        return command
    candidate = Path(command.replace("\\", "/"))
    stem = candidate.stem.lower()
    if stem in _HARNESS_COMMANDS and (
        candidate.parent != Path(".")
        or candidate.suffix.lower() in {".exe", ".cmd", ".bat", ".com"}
    ):
        return stem
    return None


def _kernel32() -> Any:
    import ctypes

    return getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)


def _job_set_kill_on_close(job: int) -> bool:
    """Bind job members' lifetime to the job handle (crash/orphan safety)."""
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
    return bool(set_info(job, _JOB_EXTENDED_LIMIT_CLASS, ctypes.byref(info), ctypes.sizeof(info)))


def _windows_job() -> int | None:
    """Create a job object so the whole tree dies even across launcher processes."""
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


def _resume_process(process: subprocess.Popen[Any]) -> None:
    """Resume a Windows leader created with ``CREATE_SUSPENDED``."""
    if sys.platform != "win32":
        return
    psutil.Process(process.pid).resume()


def _job_assign(job: int, pid: int) -> bool:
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


def _job_terminate(job: int) -> bool:
    import ctypes

    terminate = _kernel32().TerminateJobObject
    terminate.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    terminate.restype = ctypes.c_int
    return bool(terminate(job, 1))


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
    if not query(job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return int(info.ActiveProcesses)


def _job_close(job: int) -> None:
    import ctypes

    close = _kernel32().CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    close(job)


def _process_identity(pid: int) -> float | None:
    try:
        return float(psutil.Process(pid).create_time())
    except psutil.Error:
        return None


def _is_same_process(pid: int, expected: float | None) -> bool:
    """Whether *pid* still names the process whose ``create_time`` we recorded."""
    if expected is None:
        return False
    current = _process_identity(pid)
    return current is not None and abs(current - expected) <= _IDENTITY_TOLERANCE_S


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


def _refresh_tree(identities: dict[int, float | None]) -> bool:
    """Attribute newly observed Windows descendants to *identities*.

    A parent link outlives its parent, so an orphaned grandchild stays
    attributable after a short-lived launcher exits. Returns False when the
    snapshot itself is unreadable.
    """
    entries = _snapshot_processes()
    if entries is None:
        return False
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
    return True


def _tree_cpu_s(identities: Mapping[int, float | None]) -> float:
    """Sum CPU seconds of identity-checked processes; unreadable means no evidence."""
    total = 0.0
    for pid, expected in identities.items():
        try:
            proc = psutil.Process(pid)
            if expected is not None and not _is_same_process(pid, expected):
                continue
            times = proc.cpu_times()
            total += float(times.user) + float(times.system)
        except (psutil.Error, OSError):
            continue
    return total


def _bounded_taskkill(args: list[str]) -> None:
    try:
        subprocess.run(args, capture_output=True, check=False, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _kill_tree(
    process: subprocess.Popen[Any],
    job: int | None = None,
    identities: dict[int, float | None] | None = None,
) -> None:
    """Terminate the direct child *and* any grandchildren it spawned.

    Never returns early when the leader has already exited: a grandchild may
    still hold the inherited stdout / stderr pipes. On POSIX ``start_new_session``
    makes the child a process-group leader, so its pid is also the pgid while
    any member survived. On Windows the job object is primary; without one the
    identity-tracked descendants are killed even after the leader is gone.
    """
    if job is not None and _job_terminate(job):
        return
    if sys.platform == "win32":
        tracked = identities if identities is not None else {}
        _refresh_tree(tracked)
        entries = _snapshot_processes()
        alive = {pid for pid, _ in entries} if entries is not None else set()
        leader_known = _is_same_process(process.pid, tracked.get(process.pid))
        candidates: set[int] = set()
        if entries is not None and leader_known:
            for pid in _windows_descendants(process.pid, entries):
                if pid not in tracked:
                    tracked[pid] = _process_identity(pid)
                candidates.add(pid)
        for pid in tracked:
            if pid == process.pid:
                continue
            if entries is not None and pid not in alive:
                continue
            candidates.add(pid)
        victims = {pid for pid in candidates if _is_same_process(pid, tracked.get(pid))}
        if victims:
            args = ["taskkill", "/F"]
            for pid in sorted(victims):
                args += ["/PID", str(pid)]
            _bounded_taskkill(args)
        if _is_same_process(process.pid, tracked.get(process.pid)):
            _bounded_taskkill(["taskkill", "/F", "/T", "/PID", str(process.pid)])
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        return
    if hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError):
            pass
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass


def _feed_stdin(pipe: Any, text: str) -> None:
    """Write the prompt to the child on a daemon thread.

    A harness that never reads stdin (or dies first) must not block the caller,
    and the pipe may be larger than the OS buffer.
    """
    try:
        pipe.write(text)
    except (OSError, ValueError):
        pass
    finally:
        try:
            pipe.close()
        except (OSError, ValueError):
            pass


def _tree_alive(
    process: subprocess.Popen[Any],
    job: int | None,
    identities: dict[int, float | None] | None,
) -> bool:
    """Whether any member of the killed tree is still alive (fail closed)."""
    if sys.platform == "win32":
        if job is not None:
            active = _job_active_processes(job)
            return active is None or active > 0
        tracked = identities if identities is not None else {}
        _refresh_tree(tracked)
        entries = _snapshot_processes()
        if entries is None:
            return True
        alive = {pid for pid, _ in entries}
        return any(
            pid in alive and (expected is None or _is_same_process(pid, expected))
            for pid, expected in tracked.items()
        )
    if hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    return process.poll() is None


def _drain_tree(
    process: subprocess.Popen[Any],
    job: int | None,
    identities: dict[int, float | None] | None,
) -> None:
    deadline = time.monotonic() + _TREE_DRAIN_TIMEOUT_S
    while time.monotonic() < deadline:
        if not _tree_alive(process, job, identities):
            return
        time.sleep(0.01)


def _kill_tree_and_wait(
    process: subprocess.Popen[Any],
    job: int | None,
    identities: dict[int, float | None] | None = None,
) -> None:
    """Kill the tree, then reap the leader and drain descendants with bounds.

    Output goes straight to files rather than pipes, so there is no reader
    thread whose buffer lock could keep the caller alive when a process we could
    not reach still holds an inherited handle.
    """
    _kill_tree(process, job, identities)
    try:
        process.wait(timeout=_STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
    # Do not hand control back while killed descendants are still alive:
    # a following cleanup/seal must observe the whole tree dead.
    _drain_tree(process, job, identities)


def _read_log(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _loads_json(text: str | None) -> Any:
    if not text:
        return None
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except ValueError:
        # A harness may frame its JSON with a banner; try the last object line.
        for line in reversed(stripped.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def _result_from_stdout(stdout: str | None) -> Any:
    """Extract the final result from a ``--output-format json`` harness reply."""
    reply = _loads_json(stdout)
    if not isinstance(reply, Mapping):
        return None
    envelope = reply.get("envelope")
    if isinstance(envelope, Mapping):
        return envelope
    result = reply.get("result")
    if isinstance(result, str):
        parsed = _loads_json(result)
        if isinstance(parsed, Mapping):
            inner = parsed.get("envelope")
            return inner if isinstance(inner, Mapping) else parsed
    return result


def _as_bare_envelope(loaded: Any) -> Mapping[str, Any] | None:
    """Accept the bare unified envelope the stdin prompt asks for (D-026).

    A stdin harness is told to write ``{files_modified, evidence, payload,
    self_report}`` directly to ``result.json``; only the argv-path contract uses
    the ``{"envelope": ...}`` wrapper. A partial envelope is still returned so
    contract derivation can name the missing keys.
    """
    if isinstance(loaded, Mapping) and _ENVELOPE_KEYS & set(loaded):
        return loaded
    return None


class CliAgentExecutor:
    """Runs a registered harness or an explicit command as a ticket child.

    ``command`` is a harness name from the v1 registry (G-75), the configured
    executable for a registered harness (``harness.claude_bin``), or an
    explicit argv sequence. For an explicit argv the input package path is
    appended last; the harness reads the request from ``sys.argv[-1]`` and
    writes the envelope to the ``result_path`` it finds there. A registered
    harness resolves its executable through ``PATH`` / ``PATHEXT`` at spawn
    time, so ``harness.claude_bin = "claude"`` (spec-infra §1.3) also works on
    Windows where npm exposes ``claude.CMD``.

    ``capabilities`` is the neutral ``role.yaml`` vocabulary (D-025 / D-041). For
    the registered ``claude`` harness it is mapped to ``--allowedTools`` at
    construction, so an unknown or un-granted word fails before any child runs.
    ``model`` is resolved from central configuration (T01); a registered harness
    gets ``--model <value>`` unless the operator already supplied one in
    ``harness_args`` (an explicit argv never gets an injected model). Its child
    environment is routed to the same effective model.
    """

    def __init__(
        self,
        command: Sequence[str] | str,
        *,
        timeout_s: float = 1800.0,
        cwd: str | Path | None = None,
        harness_args: Sequence[str] = (),
        capabilities: Iterable[str] | None = None,
        model: str | None = None,
        heartbeat_interval_s: float = 1.0,
        stall_timeout_s: float = 0.0,
    ) -> None:
        mapped_args = capabilities_to_claude_args(capabilities or ())
        self._harness: str | None = None
        if isinstance(command, str):
            harness = _harness_key(command)
            if harness is None:
                known = "、".join(sorted(_HARNESS_COMMANDS))
                raise ValueError(f"未注册 harness：{command!r}（已注册：{known}）")
            self._harness = harness
            model_args: tuple[str, ...] = ()
            operator_model: str | None = None
            operator_has_model = False
            for index, token in enumerate(harness_args):
                if token == "--model":
                    operator_has_model = True
                    if index + 1 < len(harness_args):
                        operator_model = harness_args[index + 1]
                elif token.startswith("--model="):
                    operator_has_model = True
                    operator_model = token.partition("=")[2]
            if model is not None:
                if not isinstance(model, str) or not model.strip():
                    raise ValueError(f"model 必须是非空字符串，当前为 {model!r}")
                # An operator-provided ``--model`` in ``harness_args`` wins over
                # the role default; appending both would make claude see two
                # conflicting model flags.
                if not operator_has_model and not any(
                    token == "--model" or token.startswith("--model=")
                    for token in _HARNESS_COMMANDS[harness][1:]
                ):
                    model_args = ("--model", model)
            # ``harness_args`` extends the registered headless flags; it never
            # replaces them, so the stdin-prompt contract stays intact. The
            # role model precedes the capability mapping, which stays last and
            # is harness-native (D-025).
            self._command = (
                command,
                *_HARNESS_COMMANDS[harness][1:],
                *harness_args,
                *model_args,
                *mapped_args,
            )
            self._model = operator_model if operator_has_model else model
        else:
            resolved = tuple(command)
            if not resolved:
                raise ValueError("command 不能为空")
            if harness_args:
                raise ValueError("harness_args 只能与已注册 harness 名称一起使用")
            if mapped_args:
                raise ValueError("capabilities 只能与已注册的 claude harness 一起使用")
            if model is not None:
                raise ValueError("model 只能与已注册的 claude harness 一起使用")
            self._command = resolved
            self._model = None
        if timeout_s <= 0:
            raise ValueError(f"timeout_s 必须为正数，当前为 {timeout_s!r}")
        if heartbeat_interval_s <= 0:
            raise ValueError("heartbeat_interval_s must be positive")
        if stall_timeout_s < 0:
            raise ValueError("stall_timeout_s must be non-negative")
        self._timeout_s = timeout_s
        self._heartbeat_interval_s = float(heartbeat_interval_s)
        self._stall_timeout_s = float(stall_timeout_s)
        self._cwd = Path(cwd) if cwd is not None else None

    @property
    def command(self) -> tuple[str, ...]:
        """Registry argv (or explicit argv) without the per-ticket input path."""
        return self._command

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def harness(self) -> str | None:
        """Registered harness selected for this command, or ``None`` if explicit."""
        return self._harness

    @property
    def model(self) -> str | None:
        """Effective routed model for a registered harness (operator override wins)."""
        return self._model

    def with_cwd(self, cwd: str | Path) -> CliAgentExecutor:
        """Return a clone bound to *cwd* (one ticket's isolated worktree).

        Built by cloning, not by re-running ``__init__`` with ``self._command``:
        the stored command already carries the registered harness flags, so
        re-constructing it would take the explicit-argv branch and silently drop
        the stdin-prompt / stdout-envelope behaviour (G-75 / G-76).
        """
        clone = copy.copy(self)
        clone._cwd = Path(cwd)
        return clone

    def _argv_for(
        self, input_path: Path, input_text: str, result_path: Path
    ) -> tuple[list[str], str | None]:
        """Build argv and the stdin prompt (``None`` for the argv-path contract)."""
        argv = [_resolve_executable(self._command[0]), *self._command[1:]]
        if self._harness in _STDIN_HARNESSES:
            prompt = (
                "You are the worker for the ticket in the following input package. "
                "Read ticket_data.system, ticket_data.prompt and ticket_data.schema first, "
                "then perform the real implementation in the current working directory.\n"
                "Write ONE bare JSON object (no markdown fences) to the absolute result_path "
                f"{result_path} with top-level keys: files_modified (string[] of worktree-relative "
                "paths actually changed), evidence (non-empty array of {type, ref, summary}), "
                "payload (object conforming to ticket_data.schema), and self_report (string). "
                "For coding/fixer tickets, payload MUST include files_modified and summary. "
                "Do not claim success before the implementation exists and the relevant checks ran. "
                "The harness exits after you write result.json, so finish the work first.\n\n"
                f"{input_text}"
            )
            return argv, prompt
        return [*argv, str(input_path)], None

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
        on_poll: Callable[[], bool] | None = None,
        on_heartbeat: Callable[[dict[str, Any]], None] | None = None,
    ) -> Mapping[str, Any]:
        run_started = time.monotonic()
        # Resolve against the caller's cwd, not the child's worktree cwd: a
        # relative ``paths.runs_dir`` must still point at the parent's runs/.
        run_path = Path(run_dir).resolve()
        log_dir = run_path / "logs" / _log_component(ticket["id"])
        log_dir.mkdir(parents=True, exist_ok=True)
        result_path = log_dir / "result.json"
        input_path = log_dir / "input.json"
        # ``ticket`` is the ticket object a harness may index (attempt_no,
        # worktree, ...); ``ticket_data.id`` stays a plain string (B10), and
        # ``logs/<ticket-id>/`` above is derived from that same string.
        request = {
            "ticket": dict(ticket),
            "ticket_data": dict(ticket),
            "result_path": str(result_path),
            "run_dir": str(run_path),
        }
        input_text = json.dumps(request, ensure_ascii=False)
        input_path.write_text(input_text, encoding="utf-8")
        # A re-dispatched ticket must not read the previous attempt's envelope.
        try:
            result_path.unlink()
        except FileNotFoundError:
            pass

        argv, stdin_text = self._argv_for(input_path, input_text, result_path)
        stdout_path = log_dir / "stdout.log"
        stderr_path = log_dir / "stderr.log"
        # Copy the parent environment and strip the host model overrides (#27):
        # the parent's ``os.environ`` is never mutated, and every other variable
        # (credentials, base URL, marker variables) keeps flowing to the child.
        child_env = {name: value for name, value in os.environ.items() if name not in _SCRUBBED_ENV}
        if self._harness == "claude" and self._model is not None and self._model.strip():
            for name in _SCRUBBED_ENV:
                child_env[name] = self._model
        job = _windows_job() if sys.platform == "win32" else None
        process: subprocess.Popen[Any] | None = None
        identities: dict[int, float | None] = {}
        try:
            with (
                stdout_path.open("w", encoding="utf-8", errors="replace") as out,
                stderr_path.open("w", encoding="utf-8", errors="replace") as err,
            ):
                process = subprocess.Popen(
                    argv,
                    cwd=str(self._cwd) if self._cwd is not None else None,
                    env=child_env,
                    stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **_popen_kwargs(job is not None),
                )
                identities[process.pid] = _process_identity(process.pid)
                if job is not None:
                    assigned = False
                    try:
                        assigned = _job_assign(job, process.pid)
                    except Exception:
                        assigned = False
                    if not assigned:
                        _job_close(job)
                        job = None
                    try:
                        # The leader was created suspended; it must run whether
                        # or not it joined the job.
                        _resume_process(process)
                    except Exception as error:
                        # Never leave a suspended child parked until timeout.
                        _kill_tree_and_wait(process, job, identities)
                        raise RuntimeError(
                            f"failed to resume suspended harness process: {error}"
                        ) from error
                if stdin_text is not None and process.stdin is not None:
                    threading.Thread(
                        target=_feed_stdin,
                        args=(process.stdin, stdin_text),
                        daemon=True,
                    ).start()

                if on_start is not None:
                    try:
                        on_start(process.pid)
                    except BaseException:
                        # A raising callback must not leave an unreaped child.
                        _kill_tree_and_wait(process, job, identities)
                        raise

                timed_out = False
                timeout_kind = ""
                interrupted = False
                loop_started = time.monotonic()
                deadline = loop_started + self._timeout_s
                last_progress = loop_started
                last_emit = 0.0
                last_stdout = stdout_path.stat().st_size
                last_stderr = stderr_path.stat().st_size
                last_cpu = _tree_cpu_s(identities)
                progress_since_emit = False

                def emit_heartbeat(now: float, *, force: bool = False) -> None:
                    nonlocal last_emit, progress_since_emit
                    if on_heartbeat is None:
                        return
                    if not force and now - last_emit < self._heartbeat_interval_s:
                        return
                    payload = {
                        "pid": process.pid,
                        "phase": "running",
                        "observed_at": now,
                        "progress": progress_since_emit,
                        "elapsed_s": max(0.0, now - loop_started),
                        "remaining_s": max(0.0, deadline - now),
                        "timeout_s": self._timeout_s,
                        "stall_timeout_s": self._stall_timeout_s,
                    }
                    try:
                        on_heartbeat(payload)
                    except Exception:
                        # Observability is advisory; a failed status write must not
                        # terminate or orphan a healthy child.
                        pass
                    last_emit = now
                    progress_since_emit = False

                emit_heartbeat(loop_started, force=True)
                poll_s = (
                    _JOBLESS_POLL_SLICE_S
                    if sys.platform == "win32" and job is None
                    else _POLL_SLICE_S
                )
                tight_until = time.monotonic() + 1.0
                try:
                    while True:
                        if process.poll() is not None:
                            break
                        if sys.platform == "win32" and job is None:
                            _refresh_tree(identities)
                            if len(identities) > 1 or time.monotonic() >= tight_until:
                                poll_s = _POLL_SLICE_S
                        if on_poll is not None and on_poll():
                            # The callback may consume control with slow I/O or
                            # observe the leader as already gone/exiting at the
                            # completion boundary; give the in-flight exit a
                            # short bounded grace so a normal result is kept.
                            if process.poll() is not None:
                                break
                            try:
                                process.wait(timeout=_CANCEL_EXIT_GRACE_S)
                            except subprocess.TimeoutExpired:
                                pass
                            if process.poll() is not None:
                                break
                            interrupted = True
                            _kill_tree_and_wait(process, job, identities)
                            break
                        now = time.monotonic()
                        stdout_size = stdout_path.stat().st_size
                        stderr_size = stderr_path.stat().st_size
                        cpu_s = _tree_cpu_s(identities)
                        if (
                            stdout_size > last_stdout
                            or stderr_size > last_stderr
                            or cpu_s > last_cpu + 1e-6
                        ):
                            last_progress = now
                            progress_since_emit = True
                        last_stdout = max(last_stdout, stdout_size)
                        last_stderr = max(last_stderr, stderr_size)
                        last_cpu = max(last_cpu, cpu_s)
                        emit_heartbeat(now)
                        remaining = deadline - now
                        if remaining <= 0:
                            timed_out = True
                            timeout_kind = "execution"
                            _kill_tree_and_wait(process, job, identities)
                            break
                        if (
                            self._stall_timeout_s > 0
                            and now - last_progress >= self._stall_timeout_s
                        ):
                            timed_out = True
                            timeout_kind = "stall"
                            _kill_tree_and_wait(process, job, identities)
                            break
                        try:
                            process.wait(timeout=min(remaining, poll_s))
                        except subprocess.TimeoutExpired:
                            pass
                except BaseException:
                    # A raising poll callback must not leave a child behind.
                    _kill_tree_and_wait(process, job, identities)
                    raise
        finally:
            if job is not None:
                # Kill any grandchild the ticket left behind (including one
                # holding the inherited log handles), drain it, then close.
                _job_terminate(job)
                if process is not None:
                    _drain_tree(process, job, identities)
                _job_close(job)
            elif process is not None:
                # POSIX normal exit / a missing job can leave descendants
                # behind; kill the group/tracked tree and drain it (#36).
                _kill_tree(process, None, identities)
                _drain_tree(process, None, identities)

        assert process is not None
        stdout = _read_log(stdout_path)
        stderr = _read_log(stderr_path)

        body: Mapping[str, Any] = {}
        loaded = _loads_json(
            result_path.read_text(encoding="utf-8") if result_path.is_file() else None
        )
        if isinstance(loaded, Mapping):
            body = loaded

        result = body.get("envelope")
        if result is None:
            # The bare unified envelope is accepted from ``result.json`` for
            # every carrier. A stdin harness is told to write it there; an
            # explicit-argv harness (``--claude-args``) uses the same contract,
            # so a bare envelope must not be misread as FAIL_CONTRACT.
            result = _as_bare_envelope(loaded)
        if result is None and self._harness in _STDIN_HARNESSES:
            # Only a stdin harness replies on stdout; an explicit argv's stdout
            # is its own log, not a second result channel.
            result = _result_from_stdout(stdout)

        outcome: dict[str, Any] = {
            "returncode": process.returncode,
            "pid": body.get("pid", process.pid),
            "result": result,
            "stdout": stdout,
            "stderr": stderr,
        }
        if timed_out and process.returncode == 0 and result is not None:
            # A valid natural completion that crossed the deadline/kill boundary wins.
            timed_out = False
        if timed_out:
            outcome["timed_out"] = True
            outcome["timeout_kind"] = timeout_kind
            outcome["timeout_s"] = (
                self._stall_timeout_s if timeout_kind == "stall" else self._timeout_s
            )
            outcome["execution_timeout_s"] = self._timeout_s
        outcome["elapsed_s"] = round(max(0.0, time.monotonic() - run_started), 3)
        if interrupted:
            outcome["interrupted"] = True
        usage_report = cli_usage_report(stdout)
        if usage_report is not None:
            # #157: a side-channel report only; existing outcome keys and the
            # result/verdict derivation are untouched. Formats are recognised by
            # content (claude JSON / pi JSONL / DSH JSONL); anything else leaves
            # ``usage`` absent so the ledger records the execution as unavailable.
            outcome["usage"] = usage_report
        return outcome
