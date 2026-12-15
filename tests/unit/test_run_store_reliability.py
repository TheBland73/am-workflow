"""Ticket 6: run directory write reliability (staging, retry, fsync, no layout.json)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from se.orchestrator import RunStore

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc)


def _flaky_replace(monkeypatch: Any, limit: int, matches: Any) -> dict[str, int]:
    """Make os.replace raise PermissionError while ``matches`` holds and limit remains."""
    real_replace = os.replace
    calls = {"failed": 0}

    def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if calls["failed"] < limit and matches(src, dst):
            calls["failed"] += 1
            raise PermissionError(32, "target is exclusively held")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    return calls


def test_manifest_write_failure_rolls_back_staging(tmp_path: Path, monkeypatch: Any) -> None:
    """Acceptance 1: a failed manifest write leaves neither runs/<id>/ nor .se/tmp/<id>/."""

    def exploding_writer(path: Path, payload: Any) -> None:
        raise TypeError(f"cannot serialize {path.name}")

    store = RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW, write_json=exploding_writer)

    with pytest.raises(TypeError):
        store.create_run(idea="boom")

    assert not list((tmp_path / "runs").iterdir())
    staging = tmp_path / ".se" / "tmp"
    assert not staging.exists() or not list(staging.iterdir())


def test_state_permission_error_retries_then_succeeds(tmp_path: Path, monkeypatch: Any) -> None:
    """Acceptance 2: state.json held by another handle retries 10/20/40/80/160 ms."""
    delays: list[float] = []
    calls = _flaky_replace(monkeypatch, 5, lambda s, d: Path(d).name == "state.json")
    store = RunStore(
        tmp_path / "runs",
        clock=lambda: FIXED_NOW,
        retry_limit=5,
        backoff=lambda attempt: 0.01 * (2**attempt),
        sleep=delays.append,
    )

    run_dir = store.create_run()

    assert calls["failed"] == 5 <= 5
    assert delays == [0.01, 0.02, 0.04, 0.08, 0.16]
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["run_id"] == run_dir.name


def test_final_directory_rename_retries_transient_lock(tmp_path: Path, monkeypatch: Any) -> None:
    """A directory lock during publish retries instead of failing the run."""
    runs_dir, staging = tmp_path / "runs", tmp_path / ".se" / "tmp"
    delays: list[float] = []
    calls = _flaky_replace(monkeypatch, 1, lambda s, d: Path(s).parent == staging)
    store = RunStore(runs_dir, clock=lambda: FIXED_NOW, sleep=delays.append)

    run_dir = store.create_run()

    assert calls["failed"] == 1
    assert delays == [0.01]
    assert (run_dir / "manifest.json").is_file()


class _RecordingHandle:
    def __init__(self, fd: int, handle: Any, events: list[tuple[str, Any]]) -> None:
        self._fd, self._handle, self._events = fd, handle, events

    def write(self, text: str) -> int:
        return self._handle.write(text)

    def flush(self) -> None:
        self._events.append(("flush", self._fd))
        self._handle.flush()

    def fileno(self) -> int:
        return self._handle.fileno()

    def __enter__(self) -> _RecordingHandle:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self._handle.__exit__(*exc_info)


def test_write_json_flushes_and_fsyncs_before_rename(tmp_path: Path, monkeypatch: Any) -> None:
    """Acceptance 3: flush() and os.fsync() both precede the rename."""
    events: list[tuple[str, Any]] = []
    real_fdopen, real_replace = os.fdopen, os.replace

    def recording_fdopen(fd: int, *args: Any, **kwargs: Any) -> _RecordingHandle:
        return _RecordingHandle(fd, real_fdopen(fd, *args, **kwargs), events)

    def recording_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        events.append(("replace", str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "fdopen", recording_fdopen)
    monkeypatch.setattr(os, "fsync", lambda fd: events.append(("fsync", fd)))
    monkeypatch.setattr(os, "replace", recording_replace)

    RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW).create_run()

    replace_at = next(
        i for i, e in enumerate(events) if e[0] == "replace" and e[1].endswith("state.json")
    )
    flush_at = max(i for i in range(replace_at) if events[i][0] == "flush")
    fsync_at = next(i for i in range(flush_at, replace_at) if events[i][0] == "fsync")
    assert flush_at < fsync_at < replace_at


def test_run_store_never_touches_layout_json(tmp_path: Path, monkeypatch: Any) -> None:
    """Acceptance 4: layout.json belongs to the F page service, not RunStore."""
    touched: list[Path] = []
    real_replace, real_os_open = os.replace, os.open

    def recording_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        touched.extend((Path(src), Path(dst)))
        real_replace(src, dst)

    def recording_os_open(file: Any, *args: Any, **kwargs: Any) -> int:
        touched.append(Path(file))
        return real_os_open(file, *args, **kwargs)

    monkeypatch.setattr(os, "replace", recording_replace)
    monkeypatch.setattr(os, "open", recording_os_open)

    run_dir = RunStore(tmp_path / "runs", clock=lambda: FIXED_NOW).create_run()

    assert not [path for path in touched if path.name == "layout.json"]
    assert not list(run_dir.rglob("layout.json"))
