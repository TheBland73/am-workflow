"""Fake runtime implementations (G-33): no model, network or real CLI."""

from __future__ import annotations
import copy
import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

# Hard upper bound for the second wait after killing the tree. A grandchild may
# inherit the stdout/stderr pipes; without a bound ``communicate()`` can block
# forever even though the direct child is already dead.
_STOP_TIMEOUT_S = 5.0


def _response_key(role: str, ticket_kind: str, node_id: str, attempt: int) -> str:
    return f"{role}/{ticket_kind}/{node_id}/{attempt}"


class ModelProvider(Protocol):
    def respond(
        self, *, role: str, ticket_kind: str, node_id: str, attempt: int
    ) -> Mapping[str, Any]: ...


class ExecutorAdapter(Protocol):
    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]: ...


class FakeProvider:
    """Preset structured results; a miss raises instead of returning a default."""

    def __init__(self, responses: Mapping[str, Mapping[str, Any]] | str | Path) -> None:
        source: Mapping[str, Mapping[str, Any]]
        if isinstance(responses, (str, Path)):
            source = json.loads(Path(responses).read_text(encoding="utf-8"))["responses"]
        else:
            source = responses
        self._responses = {key: copy.deepcopy(value) for key, value in source.items()}

    def respond(
        self, *, role: str, ticket_kind: str, node_id: str, attempt: int
    ) -> Mapping[str, Any]:
        key = _response_key(role, ticket_kind, node_id, attempt)
        try:
            return copy.deepcopy(self._responses[key])
        except KeyError:
            raise KeyError(f"no fake provider response for {key}") from None


def _popen_kwargs() -> dict[str, Any]:
    """Give the child its own session on POSIX so killpg only hits its tree."""
    return {} if sys.platform == "win32" else {"start_new_session": True}


def _kill_tree(process: subprocess.Popen[str]) -> None:
    """Terminate the direct child *and* any grandchildren it spawned."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        # Popen.kill() only hits the direct child; /T terminates the tree.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()


def _close_pipes(process: subprocess.Popen[str]) -> None:
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def _stop_and_drain(process: subprocess.Popen[str], timeout: float) -> tuple[str, str]:
    """Kill the tree, then collect output with a hard, bounded wait."""
    _kill_tree(process)
    bound = min(timeout, _STOP_TIMEOUT_S)
    try:
        return process.communicate(timeout=bound)
    except subprocess.TimeoutExpired:
        # Closing the read ends releases the reader threads; never wait again.
        _close_pipes(process)
        return "", ""


class FakeCliHarness:
    """Runs ``tests/fixtures/fake_cli.py`` as an executor child."""

    def __init__(
        self,
        script: str | Path,
        scenario: str | Path,
        *,
        python: str = sys.executable,
        timeout_s: float = 30.0,
    ) -> None:
        self._script, self._scenario = Path(script), Path(scenario)
        self._python, self._timeout = python, timeout_s

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        key = _response_key(ticket["role"], ticket["kind"], ticket["node_id"], ticket["attempt_no"])
        log_dir = run_dir / "logs" / ticket["id"]
        log_dir.mkdir(parents=True, exist_ok=True)
        result_path = log_dir / "result.json"
        request = {
            "ticket": ticket["id"],
            "key": key,
            "scenario": str(self._scenario),
            "result_path": str(result_path),
        }
        input_path = log_dir / "input.json"
        input_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        process = subprocess.Popen(
            [self._python, str(self._script), "ticket", str(input_path), str(self._scenario)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            **_popen_kwargs(),
        )
        if on_start is not None:
            try:
                on_start(process.pid)
            except BaseException:
                # A raising callback must not leave an unreaped child or open PIPE.
                _stop_and_drain(process, self._timeout)
                raise
        timed_out = False
        try:
            stdout, stderr = process.communicate(timeout=self._timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            stdout, stderr = _stop_and_drain(process, self._timeout)
        body: Mapping[str, Any] = {}
        try:
            body = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        outcome: dict[str, Any] = {
            "returncode": process.returncode,
            "pid": body.get("pid", process.pid),
            "result": body.get("envelope"),
            "stdout": stdout,
            "stderr": stderr,
        }
        if timed_out:
            outcome["timed_out"] = True
            outcome["timeout_s"] = self._timeout
        return outcome
