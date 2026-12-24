"""Idempotent run sealing (spec-infra §1.4, D-061/D-069)."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...changelog import ChangelogWriter

_DOC_ORDER = ("discussion", "proposal", "requirement", "spec", "design", "test", "task")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{label} 不存在：{path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} 损坏：{exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} 必须是 JSON 对象")
    return value


def _atomic_write(path: Path, text: str) -> None:
    for attempt in range(6):
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            Path(temp_name).unlink(missing_ok=True)
            if attempt == 5:
                raise
            time.sleep(0.01 * 2**attempt)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise


def seal_guard_error(state: Mapping[str, Any]) -> str | None:
    """Return why a terminal state is not safe to seal (T04).

    Legacy fixtures may contain only ``status``; absent collections remain
    compatible and read-only. Whenever task/ticket collections exist, a
    ``completed`` run must have every task DONE with no queued/running work,
    and an accepted evaluation. A ``failed`` run may retain failed/blocked
    tasks, but never dangling RUNNING tasks, tickets, or process entries.
    """
    status = state.get("status")
    raw_collections: dict[str, Any] = {}
    for key in ("tasks", "tickets", "queue", "running"):
        raw = state.get(key, [])
        if not isinstance(raw, (list, tuple)):
            return f"字段损坏，拒绝封存: {key} 不是列表"
        raw_collections[key] = raw
    tasks = raw_collections["tasks"]
    tickets = raw_collections["tickets"]
    if any(not isinstance(item, Mapping) for item in [*tasks, *tickets]):
        return "字段损坏，拒绝封存: tasks/tickets 含非对象条目"
    running = raw_collections["running"]
    queue = raw_collections["queue"]
    if status == "completed":
        unfinished = [
            f"{task.get('id')}={task.get('status')}"
            for task in tasks
            if task.get("status") != "DONE"
        ]
        if unfinished:
            return "存在未完成任务，拒绝封存: " + ", ".join(unfinished)
        active = [
            f"{ticket.get('id')}={ticket.get('status')}"
            for ticket in tickets
            if ticket.get("status") in {"QUEUED", "RUNNING"}
        ]
        if active:
            return "存在未结束 ticket，拒绝封存: " + ", ".join(active)
        if running or queue:
            return f"存在悬空 running/queue，拒绝封存: running={len(running)} queue={len(queue)}"
        evaluation = state.get("evaluation")
        if evaluation is not None and not isinstance(evaluation, Mapping):
            return "字段损坏，拒绝封存: evaluation 不是对象"
        if isinstance(evaluation, Mapping) and evaluation.get("status") != "accepted":
            return f"验收尚未接受，拒绝封存: evaluation={evaluation.get('status')!r}"
    elif status == "failed":
        pending = [
            f"{task.get('id')}={task.get('status')}"
            for task in tasks
            if task.get("status") in {"RUNNING", "READY", "TODO"}
        ]
        active = [
            f"{ticket.get('id')}={ticket.get('status')}"
            for ticket in tickets
            if ticket.get("status") in {"RUNNING", "QUEUED"}
        ]
        if pending or active or running or queue:
            details = ", ".join([*pending, *active]) or "-"
            return (
                "失败 run 仍含可调度/运行中工作，拒绝封存: "
                f"{details}; running={len(running)} queue={len(queue)}"
            )
    return None


def _status_of(lines: list[str]) -> str | None:
    for line in lines:
        if line.startswith("doc_status:"):
            return line.partition(":")[2].strip()
    return None


def _depends_refs(line: str) -> list[str]:
    raw = line.partition(":")[2].strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        raise ValueError(f"非法 depends_on 行：{line!r}")
    return [ref.strip() for ref in raw[1:-1].split(",") if ref.strip()]


def _freeze_lines(path: Path, lines: list[str], versions: dict[str, str]) -> tuple[str, str] | None:
    if _status_of(lines) != "approved":
        return None
    output: list[str] = []
    version_at: int | None = None
    for raw in lines:
        if raw.startswith("version:"):
            version_at = len(output)
            continue
        line = raw
        if line.startswith("doc_status:"):
            line = "doc_status: frozen"
        elif line.startswith("depends_on:"):
            names = [ref.partition("@")[0] for ref in _depends_refs(line)]
            for name in names:
                if name not in versions:
                    raise ValueError(f"depends_on 引用未处理文档：{name!r}")
            line = "depends_on: [" + ", ".join(f"{name}@{versions[name]}" for name in names) + "]"
        output.append(line)
    if version_at is None:
        raise ValueError(f"{path.name} 缺少 version 行")
    normalized = "\n".join(line.rstrip() for line in output)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    output.insert(version_at, f"version: {digest}")
    return "\n".join(output), digest


def _plan_freeze(run_dir: Path) -> list[tuple[Path, str]]:
    artifacts = run_dir / "artifacts"
    if not artifacts.is_dir():
        return []
    top_docs: list[tuple[str, Path, list[str]]] = []
    for stem in _DOC_ORDER:
        path = artifacts / f"{stem}.md"
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").replace("\r\n", "\n").splitlines()
        top_docs.append((stem, path, lines))
    versions: dict[str, str] = {}
    for stem, _path, lines in top_docs:
        for line in lines:
            if line.startswith("version:"):
                versions[stem] = line.partition(":")[2].strip()
                break
    writes: list[tuple[Path, str]] = []
    for stem, path, lines in top_docs:
        frozen = _freeze_lines(path, lines, versions)
        if frozen is not None:
            text, digest = frozen
            versions[stem] = digest
            writes.append((path, text))
    review_dir = artifacts / "review"
    if review_dir.is_dir():
        for path in sorted(review_dir.glob("*.md")):
            lines = path.read_text(encoding="utf-8").replace("\r\n", "\n").splitlines()
            frozen = _freeze_lines(path, lines, versions)
            if frozen is not None:
                writes.append((path, frozen[0]))
    return writes


class Sealer:
    """Seal a ``completed`` / ``failed`` run idempotently (spec-infra §1.4)."""

    def __init__(self, run_dir: str | Path) -> None:
        self._run_dir = Path(run_dir)

    def seal(self) -> str:
        run_dir = self._run_dir
        if not run_dir.is_dir():
            raise FileNotFoundError(f"run 目录不存在：{run_dir}")
        manifest = _read_json(run_dir / "manifest.json", "manifest.json")
        existing = manifest.get("sealed_at")
        if existing is not None and not isinstance(existing, str):
            raise ValueError("manifest.sealed_at 必须是字符串或 null")
        if existing:
            return existing
        state = _read_json(run_dir / "state.json", "state.json")
        status = state.get("status")
        if not isinstance(status, str) or status not in {"completed", "failed"}:
            raise ValueError(f"run 非终态，拒绝封存：{status!r}")
        if guard := seal_guard_error(state):
            raise ValueError(guard)
        writes = _plan_freeze(run_dir)
        for path, text in writes:
            _atomic_write(path, text)
        changelog = run_dir / "artifacts" / "CHANGELOG.md"
        if not changelog.exists():
            run_id = manifest.get("run_id")
            if not isinstance(run_id, str) or not run_id:
                run_id = run_dir.name
            ChangelogWriter(run_dir).write(run_id)
        sealed_at = _now()
        manifest["sealed_at"] = sealed_at
        text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        _atomic_write(run_dir / "manifest.json", text)
        return sealed_at
