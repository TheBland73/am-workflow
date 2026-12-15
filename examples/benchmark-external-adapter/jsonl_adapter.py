"""Example external JSONL adapter implementing :class:`se.benchmark.BenchmarkAdapter`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from se.benchmark import (
    SCHEMA_VERSION,
    BenchmarkTask,
    PreparedTask,
    ScoreResult,
    prepare_task,
    score_task,
    validate_task_data,
)


class JsonlExternalAdapter:
    """Plug-in adapter that maps external JSONL records into validated ``BenchmarkTask`` objects."""

    def __init__(self, jsonl_path: str | Path, *, adapter_name: str = "jsonl-external") -> None:
        self._path = Path(jsonl_path)
        self.name = adapter_name
        self._tasks: dict[str, BenchmarkTask] | None = None

    def _load_all(self) -> dict[str, BenchmarkTask]:
        if self._tasks is not None:
            return self._tasks
        loaded: dict[str, BenchmarkTask] = {}
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec: dict[str, Any] = json.loads(line)
            task_dict: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "id": rec["instance_id"],
                "version": rec.get("version", "1.0.0"),
                "title": rec["title"],
                "idea": rec["problem_statement"],
                "source": {
                    "kind": "external",
                    "origin": rec["repo"],
                    "verified": bool(rec["verified"]),
                    "url": rec.get("url"),
                    "revision": rec.get("base_commit"),
                },
                "license": rec.get("license", "UNKNOWN"),
                "contamination_risk": {
                    "level": rec["contamination_level"],
                    "reason": rec["contamination_reason"],
                },
                "availability": rec.get("availability", "active"),
                "status_reason": rec.get("status_reason"),
                "initial_repo": {
                    "kind": "inline",
                    "files": rec["files"],
                    "init_git": True,
                    "base_branch": "main",
                },
                "environment": {
                    "python": ">=3.13",
                    "os": ["linux", "windows"],
                    "tools": ["git"],
                    "packages": [],
                },
                "network": {
                    "allow_network": False,
                    "dependency_policy": rec.get("dependency_policy", "preinstalled"),
                },
                "probe": {
                    "probe_cmd": [sys.executable, "-c", rec["eval_script"]],
                    "timeout_s": 30,
                    "expected_exit_code": 0,
                },
                "difficulty": rec.get("difficulty", "medium"),
                "domain": rec.get("domain", "library"),
                "tags": rec.get("tags", ["external"]),
                "adapter": self.name,
                "metadata": rec.get("extra", {}),
            }
            task = validate_task_data(task_dict)
            loaded[task.id] = task
        self._tasks = loaded
        return loaded

    def list_tasks(self, *, include_inactive: bool = False) -> tuple[BenchmarkTask, ...]:
        return tuple(
            t for t in self._load_all().values() if include_inactive or t.availability == "active"
        )

    def load_task(self, task_id: str) -> BenchmarkTask:
        if task_id not in self._load_all():
            raise KeyError(f"unknown external task: {task_id!r}")
        return self._load_all()[task_id]

    def prepare_workspace(
        self, task: BenchmarkTask, dest_dir: str | Path, **kw: bool
    ) -> PreparedTask:
        return prepare_task(task, dest_dir, **kw)

    def score(self, task: BenchmarkTask, workspace_dir: str | Path, **kw: bool) -> ScoreResult:
        return score_task(task, workspace_dir, **kw)
