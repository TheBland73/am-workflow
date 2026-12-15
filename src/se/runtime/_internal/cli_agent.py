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
can keep the call alive. On timeout the whole process tree is killed — a
Windows job object (with ``taskkill /F /T`` as fallback), POSIX ``killpg`` on
the child's own session — and only the leader's process handle is reaped, with
a hard bound. A grandchild may outlive the direct child while still holding the
inherited log handles, so the tree kill must not be skipped just because the
leader already exited.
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
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .capabilities import capabilities_to_claude_args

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

#: Host Claude Code exports these model overrides; inheriting them into a child
#: ``claude`` made it reject the role's model as ``unrecognized_model`` (#27).
#: Only these three are stripped: base URL, credentials and every other variable
#: keep flowing so the child still reaches its configured endpoint.
_SCRUBBED_ENV = frozenset(
    {
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
    }
)

#: Keys of the unified output envelope (D-026). The stdin prompt asks a harness
#: to write this bare object to ``result.json``; an explicit-argv harness wraps
#: it as ``{"pid": ..., "envelope": ...}``.
_ENVELOPE_KEYS = frozenset({"files_modified", "evidence", "payload", "self_report"})

#: Hard upper bound for the second wait after killing the tree.
_STOP_TIMEOUT_S = 5.0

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


def _popen_kwargs() -> dict[str, Any]:
    """Give the child its own session on POSIX so killpg only hits its tree."""
    return {} if sys.platform == "win32" else {"start_new_session": True}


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
    candidate = Path(command)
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


def _windows_job() -> int | None:
    """Create a job object so the whole tree dies even across launcher processes."""
    import ctypes

    create = _kernel32().CreateJobObjectW
    create.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    return create(None, None) or None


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


def _job_close(job: int) -> None:
    import ctypes

    close = _kernel32().CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    close(job)


def _kill_tree(process: subprocess.Popen[str]) -> None:
    """Terminate the direct child *and* any grandchildren it spawned.

    Never returns early when the leader has already exited: a grandchild may
    still hold the inherited stdout / stderr pipes. On POSIX ``start_new_session``
    makes the child a process-group leader, so its pid is also the pgid while
    any member survived.
    """
    if sys.platform == "win32":
        # Popen.kill() only hits the direct child; /T terminates the tree.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        if process.poll() is None:
            process.kill()
    except PermissionError:
        if process.poll() is None:
            process.kill()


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


def _kill_tree_and_wait(process: subprocess.Popen[Any], job: int | None) -> None:
    """Kill the tree, then reap the leader with a hard, bounded wait.

    Output goes straight to files rather than pipes, so there is no reader
    thread whose buffer lock could keep the caller alive when a process we could
    not reach still holds an inherited handle.
    """
    if job is not None:
        # The job holds every process the ticket started, including a launcher
        # that exited between spawning its child and the timeout.
        if not _job_terminate(job):
            _kill_tree(process)
    else:
        _kill_tree(process)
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
    ``model`` is the coder role's ``model.cli`` (#27); a registered harness gets
    ``--model <value>`` unless the operator already supplied one in
    ``harness_args`` (an explicit argv never gets an injected model).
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
            if model is not None:
                if not isinstance(model, str) or not model.strip():
                    raise ValueError(f"model 必须是非空字符串，当前为 {model!r}")
                # An operator-provided ``--model`` in ``harness_args`` wins over
                # the role default; appending both would make claude see two
                # conflicting model flags.
                if not any(
                    token == "--model" or token.startswith("--model=")
                    for token in (*_HARNESS_COMMANDS[harness][1:], *harness_args)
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
        if timeout_s <= 0:
            raise ValueError(f"timeout_s 必须为正数，当前为 {timeout_s!r}")
        self._timeout_s = timeout_s
        self._cwd = Path(cwd) if cwd is not None else None

    @property
    def command(self) -> tuple[str, ...]:
        """Registry argv (or explicit argv) without the per-ticket input path."""
        return self._command

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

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
                "Execute the ticket described by the following input package. "
                "Write the output envelope JSON object to "
                f"{result_path}.\n\n{input_text}"
            )
            return argv, prompt
        return [*argv, str(input_path)], None

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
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
        job = _windows_job() if sys.platform == "win32" else None
        process: subprocess.Popen[Any]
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
                    **_popen_kwargs(),
                )
                if job is not None and not _job_assign(job, process.pid):
                    _job_close(job)
                    job = None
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
                        _kill_tree_and_wait(process, job)
                        raise

                timed_out = False
                try:
                    process.wait(timeout=self._timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _kill_tree_and_wait(process, job)
        finally:
            if job is not None:
                # Kill any grandchild the ticket left behind (including one
                # holding the inherited log handles), then release the handle.
                _job_terminate(job)
                _job_close(job)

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
        if timed_out:
            outcome["timed_out"] = True
            outcome["timeout_s"] = self._timeout_s
        return outcome
