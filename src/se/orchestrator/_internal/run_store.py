"""Internal run store (D-015); public entry point is ``se.orchestrator.RunStore``."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_RUN_DIRECTORIES = (
    "artifacts",
    "logs",
    "quarantine",
    "control",
    "control/done",
    "control/rejected",
    "project",
)
_RUN_ID_ATTEMPTS = 8
_RETRY_LIMIT = 5
_BASE_BACKOFF_S = 0.01


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _new_run_id(moment: datetime) -> str:
    """Return ``<UTC timestamp>-<8 hex chars>``; never an increasing counter."""
    timestamp = _as_utc(moment).strftime("%Y%m%dT%H%M%S%fZ")
    entropy = uuid.uuid4().hex
    digest = hashlib.sha256(f"{timestamp}:{entropy}".encode("utf-8")).hexdigest()
    return f"{timestamp}-{digest[:8]}"


def _discard_temp(temp_name: str) -> None:
    try:
        os.unlink(temp_name)
    except FileNotFoundError:
        pass


def _write_json(
    path: Path,
    payload: Mapping[str, Any],
    *,
    retry_limit: int,
    backoff: Callable[[int], float],
    sleep: Callable[[float], None],
) -> None:
    """Same-directory temp + flush + fsync + rename (D-015, spec-runtime §7).

    A target held by another handle makes ``os.replace`` raise ``PermissionError``
    (WinError 5/32) on Windows; retry with backoff instead of failing.
    """
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    attempt = 0
    while True:
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            _discard_temp(temp_name)
            if attempt >= retry_limit:
                raise
            sleep(backoff(attempt))
            attempt += 1
        except BaseException:
            _discard_temp(temp_name)
            raise


def _clear_staging(staging: Path, error: BaseException | None = None) -> None:
    """Remove a staged run; attach cleanup failures to ``error``, never swallow them."""
    try:
        shutil.rmtree(staging)
    except FileNotFoundError:
        pass
    except OSError as cleanup_error:
        if error is None:
            raise
        error.add_note(f"failed to clean up staging directory {staging}: {cleanup_error}")


class RunStore:
    """Owns the on-disk layout of run instances (G-29, D-015)."""

    def __init__(
        self,
        runs_dir: str | os.PathLike[str] = "runs",
        *,
        clock: Callable[[], datetime] | None = None,
        retry_limit: int = _RETRY_LIMIT,
        backoff: Callable[[int], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        write_json: Callable[[Path, Mapping[str, Any]], None] | None = None,
    ) -> None:
        if retry_limit < 0:
            raise ValueError("retry_limit must be non-negative")
        self._runs_dir = Path(runs_dir)
        # Staging lives on the runs_dir volume so the final rename stays atomic.
        self._staging_dir = self._runs_dir.parent / ".se" / "tmp"
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._retry_limit = retry_limit
        self._backoff = backoff or (lambda attempt: _BASE_BACKOFF_S * (2**attempt))
        self._sleep = sleep or time.sleep
        self._write_json_override = write_json

    @property
    def runs_dir(self) -> Path:
        """Absolute root directory owned by this store."""
        return self._runs_dir.resolve()

    def create_run(
        self,
        *,
        idea: str = "",
        config: Mapping[str, Any] | None = None,
        versions: Mapping[str, Any] | None = None,
        roles: Sequence[Mapping[str, Any]] | None = None,
    ) -> Path:
        """Create ``<runs_dir>/<run-id>/`` with the D-015 skeleton.

        The skeleton is built under ``<staging_dir>/<run-id>/`` then published
        with one directory rename, so a failed write never leaves a partial run.
        ``graph.json`` / ``layout.json`` belong to D-043 / spec-ui §6.2.
        """
        moment = _as_utc(self._clock())
        created_at = moment.isoformat().replace("+00:00", "Z")
        config_snapshot = dict(config or {})
        version_snapshot = dict(versions or {})
        role_snapshot = [dict(role) for role in (roles or ())]

        self._runs_dir.mkdir(parents=True, exist_ok=True)
        self._staging_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(_RUN_ID_ATTEMPTS):
            run_id = _new_run_id(moment)
            run_dir = self._runs_dir / run_id
            staging = self._staging_dir / run_id
            try:
                staging.mkdir(exist_ok=False)
            except FileExistsError:
                continue
            try:
                self._populate(
                    staging,
                    run_dir,
                    run_id,
                    created_at,
                    idea,
                    config_snapshot,
                    version_snapshot,
                    role_snapshot,
                )
            except BaseException as error:
                _clear_staging(staging, error)
                raise
            try:
                self._publish(staging, run_dir)
            except FileExistsError:
                _clear_staging(staging)
                continue
            except BaseException as error:
                _clear_staging(staging, error)
                raise
            return run_dir
        raise RuntimeError("could not allocate a unique run-id")

    def _populate(
        self,
        staging: Path,
        run_dir: Path,
        run_id: str,
        created_at: str,
        idea: str,
        config_snapshot: dict[str, Any],
        version_snapshot: dict[str, Any],
        role_snapshot: list[dict[str, Any]],
    ) -> None:
        project_path = (run_dir / "project").as_posix()
        manifest = {
            "run_id": run_id,
            "created_at": created_at,
            "idea": idea,
            "project_path": project_path,
            "config": config_snapshot,
            "versions": version_snapshot,
            "roles": role_snapshot,
            "sealed_at": None,
        }
        state = {
            "run_id": run_id,
            "seq": 1,
            "status": "running",
            "project_path": project_path,
            "graph_ref": "graph.json",
            "config": config_snapshot,
            "versions": version_snapshot,
            "tasks": [],
            "tickets": [],
            "running": [],
            "queue": [],
            "quarantine": [],
        }

        for relative in _RUN_DIRECTORIES:
            (staging / relative).mkdir(parents=True, exist_ok=True)
        self._write(staging / "manifest.json", manifest)
        (staging / "events.jsonl").touch(exist_ok=True)
        self._write(staging / "state.json", state)

    def _write(self, path: Path, payload: Mapping[str, Any]) -> None:
        if self._write_json_override is not None:
            self._write_json_override(path, payload)
            return
        _write_json(
            path,
            payload,
            retry_limit=self._retry_limit,
            backoff=self._backoff,
            sleep=self._sleep,
        )

    def _publish(self, staging: Path, run_dir: Path) -> None:
        """Rename the staged run into ``runs_dir``, retrying transient locks."""
        attempt = 0
        while True:
            try:
                os.replace(staging, run_dir)
                return
            except OSError as error:
                # Windows reports an existing target as WinError 5 too, so
                # distinguish a collision from a transient lock.
                if run_dir.exists():
                    raise FileExistsError(f"run directory already exists: {run_dir}") from error
                if not isinstance(error, PermissionError):
                    raise
                if attempt >= self._retry_limit:
                    raise
                self._sleep(self._backoff(attempt))
                attempt += 1
