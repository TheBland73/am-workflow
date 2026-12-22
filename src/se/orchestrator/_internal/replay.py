"""Targeted replay (Issue #145 / ADR-145); internal only.

Replays one terminal ticket into a new sealed run; the source run is read-only.
"""

# fmt: off

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...config import Config, load_config
from ...runtime import PlanningExecutor
from ...vcs import CliGit
from . import attempts
from .orchestrator import Orchestrator
from .run_store import RunStore, _write_json as _atomic_write

_TERMINAL = frozenset({"DONE", "FAILED", "FAILED_DRIFT", "NEEDS_HUMAN"})
_DOCS = frozenset({"discussion", "proposal", "requirement", "spec", "design", "test", "task"})
_PLANNING = {
    "P-DISCUSSION": ("discussion", ()),
    "P-PROPOSAL": ("proposal", ("discussion",)),
    "P-REQUIREMENT": ("requirement", ("proposal", "discussion")),
    "P-SPEC": ("spec", ("requirement",)),
    "P-DESIGN": ("design", ("spec",)),
    "P-TEST": ("test", ("spec",)),
    "P-TASK": ("task", ("design", "test")),
}


class ReplayError(RuntimeError):
    """Structured refusal carrying ``code`` and verifiable ``details``."""

    def __init__(self, code: str, message: str, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, dict(details or {})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    _atomic_write(path, payload, retry_limit=5, backoff=lambda a: 0.01 * 2**a, sleep=time.sleep)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _hash(value: Any) -> str:
    return _sha(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))


def _frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    data: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep:
            data[key.strip()] = value.strip()
    return data


def _content_version(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines() if not line.startswith("version:")]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:8]


def _depends(value: str) -> list[tuple[str, str]]:
    body = value.strip().strip("[]")
    refs: list[tuple[str, str]] = []
    for item in body.split(","):
        stem, sep, version = item.strip().strip("\"'").partition("@")
        if sep and stem.strip():
            refs.append((stem.strip(), version.strip()))
    return refs


def _git(project: Path, args: list[str], git_bin: str, check: bool = False) -> str | None:
    if not (project / ".git").exists():
        return None
    try:
        done = subprocess.run([git_bin, "-C", str(project), *args], capture_output=True,
                              text=True, check=check, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _resolve_source(source: str | Path, runs_dir: str | Path | None, config: Config) -> Path:
    if Path(source).is_dir():
        return Path(source).resolve()
    base = Path(runs_dir) if runs_dir is not None else Path(config.paths.runs_dir)
    candidate = base / str(source)
    if not candidate.is_dir():
        raise ReplayError("source_run_not_found", f"源 run 不存在：{source}", {"run_id": str(source)})
    return candidate.resolve()


def _select_ticket(state: Mapping[str, Any], ticket_id: str, attempt: int | None) -> dict[str, Any]:
    tickets = [item for item in state.get("tickets", []) if isinstance(item, dict)]
    exact = next((item for item in tickets if item.get("id") == ticket_id), None)
    if exact is not None:
        selected = exact
    else:
        matches = [item for item in tickets if item.get("task_id") == ticket_id
                   and (attempt is None or int(item.get("attempt_no", 0)) == attempt)]
        if not matches:
            raise ReplayError("ticket_not_found", f"找不到票或任务：{ticket_id}", {"ticket_id": ticket_id})
        if attempt is None:
            latest = max(int(item.get("attempt_no", 0)) for item in matches)
            matches = [item for item in matches if int(item.get("attempt_no", 0)) == latest]
        matches.sort(key=lambda item: item.get("role") == "reviewer")
        selected = matches[0]
    if attempt is not None and int(selected.get("attempt_no", 0)) != attempt:
        detail = {"ticket_id": selected.get("id"), "ticket_attempt": selected.get("attempt_no")}
        raise ReplayError("attempt_mismatch", f"票 {selected.get('id')} 不属于 attempt {attempt}", detail)
    if selected.get("status") not in _TERMINAL:
        detail = {"ticket_id": selected.get("id"), "status": selected.get("status")}
        raise ReplayError("ticket_not_replayable", f"票 {selected.get('id')} 不允许重放", detail)
    return selected


def _validate(
    manifest: Mapping[str, Any],
    state: Mapping[str, Any],
    ticket: Mapping[str, Any],
    task: Mapping[str, Any],
    source: Path,
    config: Config,
) -> dict[str, Any]:
    stored = str(ticket.get("input_hash") or "")
    actual_hash = ""
    for status in ("QUEUED", "RUNNING"):
        candidate = {
            key: value
            for key, value in ticket.items()
            if key not in {"status", "evidence", "error", "verdict", "rubric"}
        }
        candidate["status"], candidate["evidence"], candidate["input_hash"] = status, {}, ""
        actual_hash = _hash(candidate)
        if stored and actual_hash == stored:
            break
    else:
        detail = {"ticket_id": ticket.get("id"), "field": "input_hash", "expected": stored, "actual": actual_hash}
        raise ReplayError("input_hash_mismatch", f"票 {ticket.get('id')} 的输入哈希不一致", detail)
    validation: dict[str, Any] = {"ticket_input_hash": {"recorded": stored, "recomputed": actual_hash}}
    snapshot, current = manifest.get("config"), dataclasses.asdict(config)
    if snapshot != state.get("config"):
        detail = {"field": "manifest_vs_state", "expected": _hash(snapshot), "actual": _hash(state.get("config"))}
        raise ReplayError("config_snapshot_mismatch", "源 run 配置快照自相矛盾", detail)
    if _hash(snapshot) != _hash(current):
        detail = {"field": "current_vs_source", "expected": _hash(snapshot), "actual": _hash(current)}
        raise ReplayError("config_snapshot_mismatch", "当前配置与源 run 快照不一致", detail)
    validation["config"] = {"sha256": _hash(snapshot)}
    project, recorded = source / "project", manifest.get("git_base")
    head = _git(project, ["rev-parse", "main"], config.git.bin)
    if recorded and head != recorded:
        detail = {"field": "manifest.git_base", "expected": recorded, "actual": head}
        raise ReplayError("git_base_mismatch", "源 run 的 git base 与封存记录不一致", detail)
    ticket_base = ticket.get("git_base")
    if ticket_base and _git(project, ["cat-file", "-e", f"{ticket_base}^{{commit}}"], config.git.bin) is None:
        detail = {"field": "ticket.git_base", "expected": ticket_base, "actual": None}
        raise ReplayError("git_base_mismatch", f"票 {ticket.get('id')} 的 git base 不在源仓库中", detail)
    validation["git_base"] = {"recorded": recorded, "actual": head, "ticket_git_base": ticket_base}
    parsed: dict[str, tuple[str | None, str, str, str]] = {}
    artifacts = source / "artifacts"
    if artifacts.is_dir():
        for path in sorted(artifacts.glob("*.md")):
            if path.stem in _DOCS:
                text = path.read_text(encoding="utf-8")
                front = _frontmatter(text)
                parsed[path.stem] = (front.get("version"), _content_version(text),
                                     front.get("depends_on", ""), _sha(text))
    task_id = str(task.get("id"))
    if task_id in _PLANNING:
        required = list(_PLANNING[task_id][1])
    elif parsed and (task.get("kind") in {"coding", "test-code"} or ticket.get("role") == "reviewer"):
        required = ["task", "design", "test"]
    else:
        required = []
    for stem in required:
        if stem not in parsed:
            detail = {"artifact": stem, "reason": "missing", "required_by": task_id}
            raise ReplayError("upstream_version_mismatch", f"上游文档缺失：{stem}.md", detail)
    for stem, (version, computed, deps, _sha256) in parsed.items():
        if version != computed:
            detail = {"artifact": stem, "reason": "content_hash_mismatch", "expected": version, "actual": computed}
            raise ReplayError("upstream_version_mismatch", f"{stem}.md 的 version 与内容哈希不一致", detail)
        for dep, declared in _depends(deps):
            actual = parsed.get(dep, (None,))[0]
            if dep in parsed and declared == actual:
                continue
            detail = {
                "artifact": stem, "dependency": dep, "expected": declared, "actual": actual,
                "reason": "dependency_missing" if dep not in parsed else "depends_on_version_mismatch",
            }
            raise ReplayError("upstream_version_mismatch", f"{stem}.md 的依赖 {dep} 不一致", detail)
    validation["upstream_versions"] = {
        stem: {"version": info[0], "sha256": info[3]} for stem, info in parsed.items()
    }
    return validation


def _artifact_name(task: Mapping[str, Any], ticket: Mapping[str, Any]) -> str | None:
    task_id = str(task.get("id"))
    if task_id in _PLANNING:
        return f"{_PLANNING[task_id][0]}.md"
    return f"review/{task_id}.md" if ticket.get("role") == "reviewer" else None


def _snapshot(run_dir: Path, name: str | None) -> tuple[str, str | None] | None:
    path = run_dir / "artifacts" / name if name else None
    if path is None or not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    return _sha(text), _frontmatter(text).get("version")


def _downstream(tasks: list[dict[str, Any]], target: str) -> list[str]:
    deps: dict[str, list[str]] = {}
    for task in tasks:
        for dep in task.get("deps", []) or []:
            deps.setdefault(str(dep), []).append(str(task.get("id")))
    seen: set[str] = set()
    stack = list(deps.get(target, []))
    while stack:
        current = stack.pop()
        if current != target and current not in seen:
            seen.add(current)
            stack.extend(deps.get(current, []))
    return [str(task.get("id")) for task in tasks if str(task.get("id")) in seen]


def _old_outcome(task: Mapping[str, Any], ticket: Mapping[str, Any]) -> str | None:
    records = [item for item in task.get("attempts", []) or [] if isinstance(item, Mapping)]
    for record in records:
        if ticket.get("id") in (record.get("ticket_ids") or []):
            return str(record.get("outcome"))
    for record in records:
        if record.get("attempt_no") == ticket.get("attempt_no"):
            return str(record.get("outcome"))
    return None


def replay_ticket(
    source: str | Path,
    ticket_id: str,
    *,
    attempt: int | None = None,
    runs_dir: str | Path | None = None,
    config: Config | None = None,
    executor: Any | None = None,
    probe: Callable[[Mapping[str, Any], Path], int] | None = None,
    mark_downstream_stale: bool = True,
) -> dict[str, Any]:
    """Replay one terminal ticket into a new sealed run; never touch *source*."""
    config = config if config is not None else load_config()
    if attempt is not None and int(attempt) < 1:
        raise ReplayError("invalid_attempt", "attempt 必须是正整数", {"attempt": attempt})
    source_dir = _resolve_source(source, runs_dir, config)
    try:
        manifest = _read_json(source_dir / "manifest.json")
        source_state = _read_json(source_dir / "state.json")
    except (OSError, ValueError) as exc:
        raise ReplayError("source_run_invalid", f"源 run 不可读：{exc}", {}) from exc
    selected = _select_ticket(source_state, ticket_id, attempt)
    source_task = next(
        (item for item in source_state.get("tasks", []) if item.get("id") == selected.get("task_id")), None
    )
    if not isinstance(source_task, dict):
        raise ReplayError("source_run_invalid", f"缺少任务项 {selected.get('task_id')}", {})
    validation = _validate(manifest, source_state, selected, source_task, source_dir, config)
    source_id = str(manifest.get("run_id") or source_state.get("run_id") or source_dir.name)
    source_attempt = int(selected.get("attempt_no", 1))
    source_config = manifest.get("config") or source_state.get("config") or {}
    store = RunStore(
        Path(runs_dir).resolve() if runs_dir is not None else Path(config.paths.runs_dir).resolve()
    )
    replay_dir = store.create_run(
        idea=f"replay {source_id} {selected.get('id')}",
        config=source_config,
        versions=manifest.get("versions") or {},
        roles=manifest.get("roles") or [],
    )
    replay_id = replay_dir.name
    replay_ticket_id = f"{selected['id']}-r{replay_id[-8:]}"
    if (source_dir / "artifacts").is_dir():
        shutil.copytree(source_dir / "artifacts", replay_dir / "artifacts", dirs_exist_ok=True)
    if (source_dir / "graph.json").is_file():
        (replay_dir / "graph.json").write_bytes((source_dir / "graph.json").read_bytes())
    state = copy.deepcopy(source_state)
    state.update(
        run_id=replay_id, status="running", project_path=(replay_dir / "project").as_posix(),
        config=source_config, versions=manifest.get("versions") or {}, running=[], queue=[], quarantine=[],
    )
    ticket = copy.deepcopy(selected)
    for key in ("error", "verdict", "rubric"):
        ticket.pop(key, None)
    ticket.update(id=replay_ticket_id, status="QUEUED", evidence={})
    state["tickets"].append(ticket)
    task = next(item for item in state["tasks"] if item.get("id") == selected.get("task_id"))
    active = executor
    if active is None:
        if str(selected.get("executor") or "direct") == "direct":
            active = PlanningExecutor()
        else:
            from ... import _harness_executor

            active = _harness_executor(config)
    artifact_name = _artifact_name(source_task, selected)
    old_artifact = _snapshot(replay_dir, artifact_name)
    old_outcome = _old_outcome(source_task, selected)
    prior_attempt = int(task.get("attempt", 0))
    worktree: Path | None = None
    repo: CliGit | None = None
    changed: list[str] = []
    orch = Orchestrator(replay_dir.parent, config=config, store=store, executor=active, probe=probe)
    try:
        if ticket.get("kind") in {"coding", "test-code"}:
            origin = source_dir / "project"
            if not (origin / ".git").exists():
                raise ReplayError("git_base_mismatch", "源 run 没有可重放的 project git 仓库", {})
            destination = replay_dir / "project"
            if destination.exists():
                shutil.rmtree(destination)
            shutil.copytree(origin, destination)
            repo = CliGit(destination, git_bin=config.git.bin)
            base = str(selected.get("git_base") or validation["git_base"].get("recorded") or "main")
            _git(destination, ["worktree", "prune"], config.git.bin)
            if base != "main":
                _git(destination, ["reset", "--hard", base], config.git.bin, check=True)
            configured = Path(config.paths.worktrees_dir)
            root = configured if configured.is_absolute() else replay_dir.parent.parent / configured
            worktree = root / replay_id / replay_ticket_id
            repo.add_worktree(worktree)
            ticket["worktree"] = str(worktree)
            bound = Orchestrator._bind_worktree(active, worktree)

            def drift_check(_ticket: Mapping[str, Any]) -> str | None:
                changed[:] = repo.diff_names(worktree)
                outside = attempts.drift_paths(changed, ticket.get("allowed_files", []))
                return f"diff outside allowed_files: {outside}" if outside else None

            result = orch._dispatch(
                replay_dir, state, ticket, task, bound, probe or (lambda _t, _r: 0),
                terminal=True, emit_run_status=False, drift_check=drift_check,
            )
        else:
            if probe is not None:
                probe_fn = probe
            elif str(task.get("id")) in _PLANNING:
                probe_fn = PlanningExecutor.verify
            else:
                probe_fn = lambda _t, _r: 0  # noqa: E731
            result = orch._dispatch(
                replay_dir, state, ticket, task, active, probe_fn, terminal=True, emit_run_status=False,
            )
    finally:
        if repo is not None and worktree is not None:
            try:
                repo.remove_worktree(worktree)
            except Exception:
                pass
    new_artifact = _snapshot(replay_dir, artifact_name)
    artifact_diff = None
    if old_artifact is not None or new_artifact is not None:
        before, after = old_artifact or ("", None), new_artifact or ("", None)
        artifact_diff = {
            "old_sha256": before[0] or None, "new_sha256": after[0] or None,
            "old_version": before[1], "new_version": after[1], "changed": before != after,
        }
    summary = f"{selected['id']}: {selected.get('status')}/{old_outcome} -> "
    summary += f"{result['status']}/{result['outcome']}"
    comparison = {
        "summary": summary, "task_id": source_task.get("id"), "source_ticket_id": selected.get("id"),
        "source_status": selected.get("status"), "source_outcome": old_outcome,
        "replay_status": result["status"], "replay_outcome": result["outcome"],
        "status_changed": selected.get("status") != result["status"],
        "outcome_changed": old_outcome != result["outcome"],
        "artifact": artifact_diff, "changed_paths": changed,
    }
    state = _read_json(replay_dir / "state.json")
    target = next(item for item in state["tasks"] if item.get("id") == source_task.get("id"))
    for record in target.get("attempts", []):
        if replay_ticket_id in (record.get("ticket_ids") or []):
            record.update(
                attempt_no=prior_attempt + 1, source_run_id=source_id,
                source_ticket_id=selected.get("id"), source_attempt=source_attempt, replay_id=replay_id,
            )
    target["attempt"] = prior_attempt + 1
    stale_ids = _downstream(state["tasks"], str(source_task.get("id"))) if mark_downstream_stale else []
    for item in state["tasks"]:
        if item.get("id") in stale_ids:
            item.update(
                stale=True, stale_reason=f"upstream task {source_task.get('id')} replayed",
                stale_source_task_id=source_task.get("id"), status="TODO",
            )
    replay_record = next(item for item in state["tickets"] if item.get("id") == replay_ticket_id)
    replay_record.update(
        source_run_id=source_id, source_ticket_id=selected.get("id"),
        source_attempt=source_attempt, replay_id=replay_id,
    )
    state["status"] = "completed" if result["outcome"] == "PASS" else "failed"
    state["queue"], state["running"] = [], []
    finished_at = _now()
    event = {
        "event": "replay_finished", "replay_id": replay_id, "source_run_id": source_id,
        "source_ticket_id": selected.get("id"), "source_attempt": source_attempt,
        "status": result["status"], "outcome": result["outcome"], "stale_tasks": stale_ids,
    }
    orch._persist(replay_dir, state, [event])
    outcome_result = {
        "status": result["status"], "outcome": result["outcome"],
        "error": result.get("error"), "evidence": result.get("evidence", []),
    }
    payload: dict[str, Any] = {
        "ok": True, "replay_id": replay_id, "replay_dir": replay_dir.as_posix(),
        "source_run_id": source_id, "source_ticket_id": selected.get("id"),
        "source_attempt": source_attempt, "source_task_id": source_task.get("id"),
        "source_node_id": selected.get("node_id"), "source_status": selected.get("status"),
        "source_outcome": old_outcome, "ticket_id": replay_ticket_id,
        "status": result["status"], "outcome": result["outcome"], "error": result.get("error"),
        "result": outcome_result, "comparison": comparison, "validation": validation,
        "stale_tasks": stale_ids, "finished_at": finished_at,
    }
    _write_json(replay_dir / "replay.json", payload)
    replay_manifest = _read_json(replay_dir / "manifest.json")
    replay_manifest.update({
        "idea": f"replay {source_id} {selected.get('id')}", "source_run_id": source_id,
        "source_ticket_id": selected.get("id"), "source_attempt": source_attempt,
        "replay_id": replay_id, "sealed_at": finished_at,
        "git_base": _git(replay_dir / "project", ["rev-parse", "main"], config.git.bin),
    })
    _write_json(replay_dir / "manifest.json", replay_manifest)
    return payload
