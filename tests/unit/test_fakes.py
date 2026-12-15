"""Unit: the fake harness reaps the whole child tree and never blocks on pipes."""

from __future__ import annotations
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import pytest
from se.runtime import FakeCliHarness

pytestmark = pytest.mark.unit
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
KEY = "coder/coding/N_code/1"
TICKET = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}
ENVELOPE = {"files_modified": [], "evidence": [], "payload": {}, "self_report": "done"}


def _scenario(tmp_path: Path, **settings: object) -> Path:
    path = tmp_path / "scenario.json"
    path.write_text(
        json.dumps({"responses": {KEY: ENVELOPE}, "ticket": settings}), encoding="utf-8"
    )
    return path


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        found = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        return str(pid) in found.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False)
    else:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


def _wait_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


def _pids(path: Path, timeout: float = 5.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        time.sleep(0.02)
    raise AssertionError(f"missing pid file: {path}")


def test_on_start_error_reaps_child(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, sleep_s=30)
    harness = FakeCliHarness(FIXTURES / "fake_cli.py", scenario, timeout_s=0.5)
    seen: list[int] = []

    def fail(pid: int) -> None:
        seen.append(pid)
        raise RuntimeError("on_start boom")

    with pytest.raises(RuntimeError, match="on_start boom"):
        harness.run(TICKET, tmp_path / "run", on_start=fail)
    try:
        assert seen and _wait_dead(seen[0])
    finally:
        for pid in seen:
            if _alive(pid):
                _kill(pid)


def test_run_timeout_kills_whole_tree(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, sleep_s=30, grandchild_sleep_s=30)
    harness = FakeCliHarness(FIXTURES / "fake_cli.py", scenario, timeout_s=0.5)
    started = time.monotonic()
    outcome = harness.run(TICKET, tmp_path / "run")
    assert time.monotonic() - started < 10
    assert outcome["timed_out"] is True
    pids = _pids(tmp_path / "run" / "logs" / TICKET["id"] / "result.pids.json")
    try:
        assert outcome["returncode"] != 0
        assert _wait_dead(int(pids["pid"]))
        assert pids["children"] and _wait_dead(int(pids["children"][0]))
    finally:
        for pid in [int(pids["pid"]), *map(int, pids["children"])]:
            if _alive(pid):
                _kill(pid)


def test_fake_harness_has_no_probe(tmp_path: Path) -> None:
    """The real probe (G-03) owns gates; the fake harness no longer fakes one."""
    harness = FakeCliHarness(FIXTURES / "fake_cli.py", _scenario(tmp_path))
    assert not hasattr(harness, "probe")
