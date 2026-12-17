#!/usr/bin/env python3
"""#146d 验收：human 节点超时策略、默认动作与角色升级。

独立 verify-author 编写（D-098），离线、确定性、可重复；只经包根公开 API
（``se.config.load_config``、``se.orchestrator.Orchestrator``、
``se.orchestrator.GraphBuilder``、``se.runtime.PlanningExecutor``）驱动真实
run，不 import ``se.orchestrator._internal``，不依赖网络 / 模型 / 真实 claude。

覆盖 acceptance：
1. on_timeout=default + default_action=approve：常驻等待进入 waiting_human，
   请求带 requested_at/deadline_at 且 deadline_at 前不出现 human_node_timeout；
   到期后自动批准：events 含 human_node_timeout（action=default、
   default_action=approve、seconds）与 human_node_resolved（role=timeout、
   via=timeout），state 请求 status=approved/via=timeout/role=timeout，
   T1.1 DONE、run completed 封存，有 merge 与 changelog。
2. on_timeout=default + default_action=reject：到期自动拒绝，events/state
   记录超时决议，T1.1 FAILED、run failed 封存、run_failed.phase=human_reject，
   无 merge、无 changelog。
3. on_timeout=escalate：首次超时 action=escalate、escalations>=1、
   allowed_roles 保留原 operator 并加入 lead、请求 status=escalated、
   deadline_at 重置且任务/run 仍 WAITING_HUMAN/waiting_human；升级窗口内
   role=hacker 被拒 ROLE_NOT_ALLOWED，role=lead approve 被接受并完成封存；
   第二轮超时场景不提交人工命令，events 有两次 human_node_timeout
   （escalate → default）并按 default_action 收口到 FAILED/run_failed。
4. timeout 可选：显式 doc-design.v1 human 节点不带 timeout 可 freeze_template；
   默认无 [human] 配置的普通 run 不出现 human_node_timeout。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from se.config import load_config
from se.orchestrator import GraphBuilder, Orchestrator
from se.runtime import PlanningExecutor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

MARKER = "app-146d"


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _json_or_none(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _load_json(path: Path) -> dict[str, Any]:
    _assert(path.is_file(), f"期望文件不存在：{path}")
    data = _json_or_none(path)
    _assert(data is not None, f"文件不是合法 JSON 对象：{path}")
    assert data is not None
    return data


def _events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"缺少 events.jsonl：{path}")
    result: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"events.jsonl 第 {line_no} 行不是合法 JSON：{exc}") from exc
        _assert(isinstance(item, dict), f"events.jsonl 第 {line_no} 行不是对象")
        result.append(item)
    return result


def _events_soft(run_dir: Path) -> list[dict[str, Any]]:
    """Best-effort event read for polling while the resident thread may append."""
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    result: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            result.append(item)
    return result


def _matching_events(
    events: list[dict[str, Any]], name: str, **fields: Any
) -> list[dict[str, Any]]:
    return [
        event
        for event in events
        if event.get("event") == name
        and all(event.get(key) == value for key, value in fields.items())
    ]


def _require_event(events: list[dict[str, Any]], name: str, **fields: Any) -> dict[str, Any]:
    found = _matching_events(events, name, **fields)
    _assert(
        bool(found),
        f"缺少事件 {name} {fields!r}；现有事件："
        f"{[(e.get('event'), e.get('action'), e.get('role')) for e in events]!r}",
    )
    return found[0]


def _parse_iso(value: Any, label: str) -> datetime:
    _assert(
        isinstance(value, str) and bool(value.strip()),
        f"{label} 应为非空 ISO 时间字符串：{value!r}",
    )
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AssertionError(f"{label} 不是合法 ISO 时间：{value!r}") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _task_map(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("id")): item for item in state.get("tasks") or [] if isinstance(item, Mapping)
    }


def _requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = state.get("human")
    entries = raw.get("requests") if isinstance(raw, Mapping) else None
    return [item for item in entries or [] if isinstance(item, dict)]


def _active_requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _requests(state) if item.get("status") in {"waiting", "escalated"}]


def _request_by_id(state: Mapping[str, Any], request_id: str) -> dict[str, Any]:
    matches = [r for r in _requests(state) if r.get("request_id") == request_id]
    _assert(
        len(matches) == 1,
        f"state.human.requests 中 request_id={request_id!r} 应恰有 1 项，实际 {matches!r}",
    )
    return matches[0]


def _single_active_request(state: Mapping[str, Any]) -> dict[str, Any]:
    active = _active_requests(state)
    _assert(
        len(active) == 1,
        f"应恰有 1 个 pending/stalled human 请求，实际 {active!r}",
    )
    return active[0]


def _changelog_entries(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    result: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"changelog.ndjson 第 {line_no} 行不是合法 JSON：{exc}") from exc
        _assert(isinstance(item, dict), f"changelog.ndjson 第 {line_no} 行不是对象")
        result.append(item)
    return result


def _changelog_empty(run_dir: Path) -> bool:
    path = run_dir / "artifacts" / "changelog.ndjson"
    return not path.is_file() or not path.read_text(encoding="utf-8").strip()


def _git(project: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(project), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} 失败 rc={proc.returncode}: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc


def _main_has_path(project: Path, rel_path: str) -> bool:
    return _git(project, "cat-file", "-e", f"main:{rel_path}", check=False).returncode == 0


def _main_merges(project: Path) -> list[str]:
    return _git(project, "rev-list", "--merges", "main").stdout.split()


def _assert_merge_commit(project: Path, sha: str) -> None:
    _assert(isinstance(sha, str) and bool(sha.strip()), f"merge commit sha 为空：{sha!r}")
    parents = _git(project, "rev-list", "--parents", "-n", "1", sha).stdout.split()
    _assert(len(parents) - 1 >= 2, f"提交 {sha} 不是 --no-ff 两父 merge 提交：{parents!r}")
    ancestor = _git(project, "merge-base", "--is-ancestor", sha, "main", check=False)
    _assert(ancestor.returncode == 0, f"merge 提交 {sha} 不在 project/main 历史中")
    content = _git(project, "show", f"{sha}:src/app.py").stdout
    _assert(MARKER in content, f"merge 提交 {sha} 的 src/app.py 缺少标记 {MARKER!r}")


def _assert_merge_and_changelog(
    run_dir: Path, state: Mapping[str, Any], *, expected_entries: int = 1
) -> None:
    events = _events(run_dir)
    merges = _matching_events(events, "merge_completed", task_id="T1.1")
    _assert(bool(merges), f"缺少 merge_completed 事件（T1.1）：{_snapshot(run_dir)}")
    merge_sha = str(merges[0].get("commit") or "")
    project = run_dir / "project"
    _assert_merge_commit(project, merge_sha)
    _assert(_main_has_path(project, "src/app.py"), "merge 后 project/main 应包含 src/app.py")
    entries = _changelog_entries(run_dir)
    _assert(
        len(entries) == expected_entries,
        f"changelog.ndjson 应为 {expected_entries} 行，实际 {len(entries)} 行：{entries!r}",
    )
    _assert(
        any(
            entry.get("task_id") == "T1.1" and entry.get("commit") == merge_sha for entry in entries
        ),
        f"changelog 缺少 T1.1 且 commit={merge_sha!r} 的条目：{entries!r}",
    )
    tickets = [
        item
        for item in state.get("tickets") or []
        if isinstance(item, Mapping)
        and item.get("task_id") == "T1.1"
        and item.get("executor") == "cli"
    ]
    _assert(bool(tickets), f"state 缺少 T1.1 的 cli 票：{state.get('tickets')!r}")


def _snapshot(run_dir: Path | None) -> str:
    if run_dir is None:
        return "(run_dir=None)"
    state = _json_or_none(run_dir / "state.json") or {}
    manifest = _json_or_none(run_dir / "manifest.json") or {}
    tasks = {
        str(task.get("id")): task.get("status")
        for task in state.get("tasks") or []
        if isinstance(task, Mapping)
    }
    requests = [
        {
            "request_id": req.get("request_id"),
            "task_id": req.get("task_id"),
            "status": req.get("status"),
            "escalations": req.get("escalations"),
            "allowed_roles": req.get("allowed_roles"),
            "deadline_at": req.get("deadline_at"),
        }
        for req in _requests(state)
    ]
    events = _events_soft(run_dir)
    tail = [
        {
            "event": event.get("event"),
            "action": event.get("action"),
            "role": event.get("role"),
            "via": event.get("via"),
        }
        for event in events[-6:]
    ]
    control = run_dir / "control"
    listing: dict[str, list[str]] = {}
    for label, path in (
        ("pending", control),
        ("done", control / "done"),
        ("rejected", control / "rejected"),
    ):
        if path.is_dir():
            try:
                listing[label] = sorted(item.name for item in path.iterdir() if item.is_file())
            except OSError:
                listing[label] = []
    return (
        f"STATE status={state.get('status')!r} tasks={tasks!r} "
        f"human.requests={requests!r} manifest.sealed_at={manifest.get('sealed_at')!r} "
        f"events_tail={tail!r} control={listing!r}"
    )


def _wait_for(
    predicate: Callable[[], Any],
    timeout: float,
    message: str,
    run_dir: Path | None = None,
    interval: float = 0.02,
) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = predicate()
        except AssertionError:
            raise
        except Exception:
            value = None
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f"{message}\n{_snapshot(run_dir)}")
        time.sleep(interval)


def _wait_state(
    run_dir: Path,
    predicate: Callable[[dict[str, Any]], Any],
    timeout: float,
    message: str,
) -> dict[str, Any]:
    def ready() -> dict[str, Any] | None:
        state = _json_or_none(run_dir / "state.json")
        if isinstance(state, dict) and predicate(state):
            return state
        return None

    return _wait_for(ready, timeout, message, run_dir)


def _find_run_dir(work: Path) -> Path | None:
    runs = work / "runs"
    if not runs.is_dir():
        return None
    dirs = sorted(
        item for item in runs.iterdir() if item.is_dir() and (item / "state.json").is_file()
    )
    return dirs[0] if dirs else None


def _place_control(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: Mapping[str, Any]) -> None:
    _place_control(run_dir, name, json.dumps(payload, ensure_ascii=False))


def _wait_done(run_dir: Path, name: str, timeout: float = 20) -> dict[str, Any]:
    control = run_dir / "control"
    done = control / "done"
    _wait_for(
        lambda: not (control / name).exists() and (done / name).is_file(),
        timeout,
        f"命令 {name} 未进入 control/done/",
        run_dir,
    )
    return _load_json(done / name)


def _wait_rejected(
    run_dir: Path, name: str, expected_code: str, timeout: float = 20
) -> dict[str, Any]:
    control = run_dir / "control"
    rejected = control / "rejected"
    reason_path = rejected / f"{name[:-5]}.reason.json"

    def ready() -> bool:
        if (control / "done" / name).is_file() and not (rejected / name).is_file():
            raise AssertionError(
                f"命令 {name} 被错误接受进入 done/，期望 rejected code={expected_code}\n"
                f"{_snapshot(run_dir)}"
            )
        return (
            not (control / name).exists() and (rejected / name).is_file() and reason_path.is_file()
        )

    _wait_for(
        ready,
        timeout,
        f"命令 {name} 未进入 rejected/ 并产生 reason（期望 {expected_code}）",
        run_dir,
    )
    _assert(not (control / "done" / name).exists(), f"被拒命令 {name} 不应在 done/")
    reason = _load_json(reason_path)
    _assert(
        reason.get("code") == expected_code,
        f"rejected/{reason_path.name} code={reason.get('code')!r}，期望 {expected_code!r}："
        f"{reason!r}",
    )
    for field in ("message", "at"):
        value = reason.get(field)
        _assert(
            isinstance(value, str) and bool(value.strip()),
            f"rejected/{reason_path.name} {field} 应为非空字符串：{reason!r}",
        )
    return reason


def _write_config(
    work: Path,
    *,
    timeout_s: float,
    on_timeout: str,
    default_action: str,
    allowed_roles: tuple[str, ...] = ("operator",),
    escalate_roles: tuple[str, ...] = ("lead",),
) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    path = work / "se.toml"
    path.write_text(
        "\n".join(
            [
                "[run]",
                "tick_interval_ms = 20",
                "",
                "[human]",
                "enabled = true",
                'playbooks = ["coding.v1"]',
                'approval_type = "approval"',
                'materials = ["diff", "design_section", "review"]',
                'actions = ["approve", "reject", "supplement"]',
                f"allowed_roles = {json.dumps(list(allowed_roles))}",
                f"timeout_s = {float(timeout_s)!r}",
                f'on_timeout = "{on_timeout}"',
                f'default_action = "{default_action}"',
                f"escalate_roles = {json.dumps(list(escalate_roles))}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def _load_config(path: Path) -> Any:
    try:
        config = load_config(path)
    except Exception as exc:
        raise AssertionError(
            f"[human] 配置加载失败（#146d 配置能力尚未实现或未接入）：{type(exc).__name__}: {exc}"
        ) from exc
    human = getattr(config, "human", None)
    _assert(
        human is not None and getattr(human, "enabled", None) is True,
        f"load_config 未产出 enabled=true 的 [human] 配置：{human!r}",
    )
    return config


class _Coder:
    """Offline fake coding executor writing src/app.py and returning the envelope."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir
        if on_start is not None:
            on_start(os.getpid())
        task_id = str(ticket.get("task_id"))
        self.calls.append((task_id, ticket.get("attempt_no")))
        worktree = Path(str(ticket["worktree"]))
        target = worktree / "src" / "app.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# {MARKER}\nVALUE = {MARKER!r}\n", encoding="utf-8")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created src/app.py"}],
                "payload": {},
                "self_report": f"verify-146d coder {task_id}",
            },
        }


def _make_orchestrator(work: Path, config: Any, executor: Any) -> Orchestrator:
    try:
        return Orchestrator(
            work / "runs",
            config=config,
            versions={"se": "verify-146d"},
            executor=executor,
            direct_executor=PlanningExecutor(),
            probe=lambda ticket, run_dir: 0,
            doc_verify=PlanningExecutor.verify,
        )
    except TypeError as exc:
        raise AssertionError(
            f"Orchestrator 不接受公开入口参数或依赖缺失：{type(exc).__name__}: {exc}"
        ) from exc


class _Resident:
    """Run ``run_to_completion(..., wait_for_control=True)`` on a background thread."""

    def __init__(self, orchestrator: Orchestrator, idea: str) -> None:
        self.orchestrator = orchestrator
        self.idea = idea
        self.result: dict[str, Any] = {}
        self.thread = threading.Thread(target=self._drive, name=f"verify-146d-{idea}", daemon=True)

    def _drive(self) -> None:
        try:
            self.result["run_dir"] = self.orchestrator.run_to_completion(
                self.idea, wait_for_control=True
            )
        except BaseException as exc:  # surfaced by join()
            self.result["error"] = exc
            self.result["traceback"] = traceback.format_exc()

    def start(self) -> None:
        self.thread.start()

    def wait_run_dir(self, work: Path, timeout: float = 30) -> Path:
        run_dir = _wait_for(
            lambda: _find_run_dir(work),
            timeout,
            f"常驻 run 未创建 run 目录（work={work}）",
        )
        _assert(isinstance(run_dir, Path), f"未找到 run 目录：{run_dir!r}")
        return run_dir

    def join(self, timeout: float = 45) -> Path:
        self.thread.join(timeout)
        _assert(
            not self.thread.is_alive(),
            f"常驻 run_to_completion(..., wait_for_control=True) 未在 {timeout}s 内结束",
        )
        if "error" in self.result:
            raise AssertionError(
                f"常驻 run_to_completion 抛出异常：{self.result['error']}\n"
                f"{self.result.get('traceback', '')}"
            )
        run_dir = self.result.get("run_dir")
        _assert(isinstance(run_dir, Path), f"run_to_completion 未返回 run_dir：{run_dir!r}")
        return run_dir


def _shutdown(resident: _Resident | None, run_dir: Path | None) -> None:
    """Best-effort cleanup for a resident run when a scenario fails midway."""
    if resident is None or not resident.thread.is_alive():
        return
    for attempt in range(12):
        if not resident.thread.is_alive():
            return
        if run_dir is not None and run_dir.is_dir():
            try:
                state = _json_or_none(run_dir / "state.json") or {}
                status = state.get("status")
                if status == "paused":
                    _place_json(run_dir, f"9999-abort-resume-{attempt}.json", {"type": "resume"})
                elif status == "waiting_human":
                    for index, req in enumerate(_active_requests(state)):
                        roles = req.get("allowed_roles") or ["operator"]
                        role = roles[0] if isinstance(roles, list) and roles else "operator"
                        _place_json(
                            run_dir,
                            f"9998-abort-reject-{attempt}-{index}.json",
                            {
                                "type": "resolve-human",
                                "task_id": req.get("task_id"),
                                "node_id": req.get("node_id") or "N_human_merge",
                                "action": "reject",
                                "reason": "verify abort",
                                "role": role,
                            },
                        )
            except Exception:
                pass
        resident.thread.join(0.2)


def _is_waiting_for_t1(state: Mapping[str, Any]) -> bool:
    return (
        state.get("status") == "waiting_human"
        and (_task_map(state).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
        and len(_active_requests(state)) == 1
    )


def _validate_initial_request(
    req: Mapping[str, Any],
    *,
    timeout_s: float,
    allowed_roles: tuple[str, ...],
) -> str:
    request_id = req.get("request_id")
    _assert(
        isinstance(request_id, str) and bool(request_id.strip()),
        f"pending 请求缺少 request_id：{req!r}",
    )
    _assert(req.get("task_id") == "T1.1", f"pending 请求 task_id 应为 T1.1：{req!r}")
    _assert(
        req.get("node_id") == "N_human_merge",
        f"pending 请求 node_id 应为 N_human_merge：{req!r}",
    )
    _assert(req.get("status") == "waiting", f"pending 请求 status 应为 waiting：{req!r}")
    _assert(
        list(req.get("allowed_roles") or []) == list(allowed_roles),
        f"pending 请求 allowed_roles 与配置不符：{req.get('allowed_roles')!r}",
    )
    requested = _parse_iso(req.get("requested_at"), "requested_at")
    deadline = _parse_iso(req.get("deadline_at"), "deadline_at")
    delta = (deadline - requested).total_seconds()
    _assert(
        abs(delta - timeout_s) <= 0.05,
        f"deadline_at-requested_at={delta:.6f}s，应与 timeout_s={timeout_s} 一致：{req!r}",
    )
    timeout = req.get("timeout")
    _assert(isinstance(timeout, Mapping), f"pending 请求 timeout 应为对象：{req!r}")
    assert isinstance(timeout, Mapping)
    seconds = timeout.get("seconds")
    _assert(
        isinstance(seconds, (int, float))
        and not isinstance(seconds, bool)
        and abs(float(seconds) - timeout_s) <= 0.001,
        f"请求 timeout.seconds 与配置不符：{timeout!r}",
    )
    return str(request_id)


def _is_escalated(state: Mapping[str, Any], request_id: str) -> bool:
    matches = [r for r in _requests(state) if r.get("request_id") == request_id]
    return bool(matches) and matches[0].get("status") == "escalated"


def _assert_no_timeout_before_deadline(
    run_dir: Path,
    deadline: datetime,
    *,
    request_id: str | None = None,
    action: str | None = None,
) -> None:
    """Assert no matching human_node_timeout event is emitted before deadline_at."""
    tolerance = 0.05
    while True:
        now = datetime.now(timezone.utc)
        events = _events_soft(run_dir)
        found = _matching_events(
            events,
            "human_node_timeout",
            **({"request_id": request_id} if request_id is not None else {}),
        )
        if action is not None:
            found = [event for event in found if event.get("action") == action]
        if found:
            _assert(
                now >= deadline - timedelta(seconds=tolerance),
                f"human_node_timeout(action={action or 'any'}) 早于 deadline_at 触发："
                f"now={now.isoformat()} deadline={deadline.isoformat()} event={found[0]!r}",
            )
            return
        if now >= deadline:
            return
        time.sleep(0.005)


def _assert_escalated_state(
    state: Mapping[str, Any],
    request_id: str,
    initial_deadline: datetime,
) -> tuple[dict[str, Any], datetime]:
    _assert(
        state.get("status") == "waiting_human",
        f"升级后 run 状态应仍为 waiting_human，实际 {state.get('status')!r}",
    )
    task = _task_map(state).get("T1.1") or {}
    _assert(
        task.get("status") == "WAITING_HUMAN",
        f"升级后 T1.1 应仍为 WAITING_HUMAN：{task!r}",
    )
    req = _request_by_id(state, request_id)
    _assert(
        req.get("status") == "escalated",
        f"首次超时后请求 status 应为 escalated：{req!r}",
    )
    escalations = req.get("escalations")
    _assert(
        isinstance(escalations, int) and not isinstance(escalations, bool) and escalations >= 1,
        f"升级后请求 escalations 应 >=1：{req!r}",
    )
    roles = req.get("allowed_roles") or []
    _assert(isinstance(roles, list), f"升级后 allowed_roles 应为 list：{req!r}")
    _assert("operator" in roles, f"升级后应保留原角色 operator：{roles!r}")
    _assert("lead" in roles, f"升级后应加入 escalate_roles 的 lead：{roles!r}")
    new_deadline = _parse_iso(req.get("deadline_at"), "升级后 deadline_at")
    _assert(
        new_deadline > initial_deadline,
        f"升级后 deadline_at 应晚于首次 deadline_at："
        f"{new_deadline.isoformat()} <= {initial_deadline.isoformat()}",
    )
    return req, new_deadline


def _require_escalation_event(
    events: list[dict[str, Any]],
    request_id: str,
    *,
    timeout_s: float,
    new_deadline: datetime,
) -> dict[str, Any]:
    timeout_events = _matching_events(
        events,
        "human_node_timeout",
        request_id=request_id,
        task_id="T1.1",
        node_id="N_human_merge",
    )
    escalations = [e for e in timeout_events if e.get("action") == "escalate"]
    _assert(
        bool(escalations),
        f"缺少 action=escalate 的 human_node_timeout 事件：{timeout_events!r}",
    )
    event = escalations[0]
    _assert_seconds(event, timeout_s)
    count = event.get("escalations")
    _assert(
        isinstance(count, int) and not isinstance(count, bool) and count >= 1,
        f"human_node_timeout(escalate) 缺少 escalations>=1：{event!r}",
    )
    roles = event.get("allowed_roles") or []
    _assert(
        isinstance(roles, list) and "operator" in roles and "lead" in roles,
        f"human_node_timeout(escalate).allowed_roles 应包含 operator 与 lead：{event!r}",
    )
    event_deadline = _parse_iso(
        event.get("deadline_at"), "human_node_timeout(escalate).deadline_at"
    )
    _assert(
        event_deadline == new_deadline,
        f"human_node_timeout(escalate).deadline_at 与 state 重置值不一致："
        f"{event_deadline.isoformat()} != {new_deadline.isoformat()}",
    )
    return event


def _assert_seconds(event: Mapping[str, Any], timeout_s: float) -> None:
    seconds = event.get("seconds")
    _assert(
        isinstance(seconds, (int, float))
        and not isinstance(seconds, bool)
        and abs(float(seconds) - timeout_s) <= 0.001,
        f"事件 seconds 与 timeout_s={timeout_s} 不符：{event!r}",
    )


def check_default_approve(root: Path) -> None:
    work = root / "default-approve"
    timeout_s = 0.25
    config = _load_config(
        _write_config(
            work,
            timeout_s=timeout_s,
            on_timeout="default",
            default_action="approve",
            allowed_roles=("operator",),
            escalate_roles=("lead",),
        )
    )
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146d default approve")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            _is_waiting_for_t1,
            30,
            "default→approve 场景未进入 waiting_human",
        )
        req = _single_active_request(waiting)
        request_id = _validate_initial_request(
            req, timeout_s=timeout_s, allowed_roles=("operator",)
        )
        deadline = _parse_iso(req.get("deadline_at"), "deadline_at")
        _assert_no_timeout_before_deadline(run_dir, deadline)

        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"常驻 run_to_completion 返回的 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )
        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        _assert(
            final_state.get("status") == "completed",
            f"default→approve 超时后 run 应 completed，实际 {final_state.get('status')!r}\n"
            f"{_snapshot(run_dir)}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"default→approve 超时后 manifest.sealed_at 应非空：{final_manifest!r}",
        )
        task = _task_map(final_state).get("T1.1") or {}
        _assert(task.get("status") == "DONE", f"default→approve 后 T1.1 应 DONE：{task!r}")
        events = _events(run_dir)
        timeout_event = _require_event(
            events,
            "human_node_timeout",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
            action="default",
            default_action="approve",
        )
        _assert_seconds(timeout_event, timeout_s)
        resolved = _require_event(
            events,
            "human_node_resolved",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
            action="approve",
            role="timeout",
            via="timeout",
        )
        _assert(
            isinstance(resolved.get("reason"), str) and bool(resolved["reason"].strip()),
            f"human_node_resolved.reason 为空：{resolved!r}",
        )
        final_req = _request_by_id(final_state, request_id)
        _assert(
            final_req.get("status") == "approved",
            f"超时批准后请求 status 应为 approved：{final_req!r}",
        )
        _assert(
            final_req.get("via") == "timeout" and final_req.get("role") == "timeout",
            f"超时批准后请求应记录 via/role=timeout：{final_req!r}",
        )
        _assert(
            final_req.get("timed_out") is True,
            f"超时批准后请求应记录 timed_out=true：{final_req!r}",
        )
        _assert_merge_and_changelog(run_dir, final_state, expected_entries=1)
        _assert(coder.calls == [("T1.1", 1)], f"非预期 coder 调用：{coder.calls!r}")
    finally:
        _shutdown(resident, run_dir)


def check_default_reject(root: Path) -> None:
    work = root / "default-reject"
    timeout_s = 0.25
    config = _load_config(
        _write_config(
            work,
            timeout_s=timeout_s,
            on_timeout="default",
            default_action="reject",
            allowed_roles=("operator",),
            escalate_roles=("lead",),
        )
    )
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146d default reject")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            _is_waiting_for_t1,
            30,
            "default→reject 场景未进入 waiting_human",
        )
        req = _single_active_request(waiting)
        request_id = _validate_initial_request(
            req, timeout_s=timeout_s, allowed_roles=("operator",)
        )
        deadline = _parse_iso(req.get("deadline_at"), "deadline_at")
        _assert_no_timeout_before_deadline(run_dir, deadline)

        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"常驻 run_to_completion 返回的 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )
        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        _assert(
            final_state.get("status") == "failed",
            f"default→reject 超时后 run 应 failed，实际 {final_state.get('status')!r}\n"
            f"{_snapshot(run_dir)}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"default→reject 超时后 manifest.sealed_at 应非空：{final_manifest!r}",
        )
        task = _task_map(final_state).get("T1.1") or {}
        _assert(task.get("status") == "FAILED", f"default→reject 后 T1.1 应 FAILED：{task!r}")
        events = _events(run_dir)
        timeout_event = _require_event(
            events,
            "human_node_timeout",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
            action="default",
            default_action="reject",
        )
        _assert_seconds(timeout_event, timeout_s)
        _require_event(
            events,
            "human_node_resolved",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
            action="reject",
            role="timeout",
            via="timeout",
        )
        failed = _require_event(events, "run_failed", phase="human_reject", task_id="T1.1")
        _assert(
            isinstance(failed.get("reason"), str) and bool(failed["reason"].strip()),
            f"run_failed.reason 为空：{failed!r}",
        )
        final_req = _request_by_id(final_state, request_id)
        _assert(
            final_req.get("status") == "rejected",
            f"超时拒绝后请求 status 应为 rejected：{final_req!r}",
        )
        _assert(
            final_req.get("via") == "timeout" and final_req.get("role") == "timeout",
            f"超时拒绝后请求应记录 via/role=timeout：{final_req!r}",
        )
        _assert(
            final_req.get("timed_out") is True,
            f"超时拒绝后请求应记录 timed_out=true：{final_req!r}",
        )
        _assert(
            not _matching_events(events, "merge_completed", task_id="T1.1"),
            "default→reject 不应产生 T1.1 merge_completed 事件",
        )
        _assert(
            not _matching_events(events, "changelog_appended", task_id="T1.1"),
            "default→reject 不应产生 T1.1 changelog_appended 事件",
        )
        _assert(_changelog_empty(run_dir), "default→reject 时 changelog 应不存在或为空")
        project = run_dir / "project"
        _assert(not _main_has_path(project, "src/app.py"), "default→reject 不应合入 src/app.py")
        _assert(
            not _main_merges(project),
            f"default→reject 时 project/main 不应有 merge 提交：{_main_merges(project)!r}",
        )
    finally:
        _shutdown(resident, run_dir)


def check_escalate_lead_approve(root: Path) -> None:
    work = root / "escalate-lead-approve"
    timeout_s = 1.0
    config = _load_config(
        _write_config(
            work,
            timeout_s=timeout_s,
            on_timeout="escalate",
            default_action="approve",
            allowed_roles=("operator",),
            escalate_roles=("lead",),
        )
    )
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146d escalate lead approve")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            _is_waiting_for_t1,
            30,
            "escalate 场景未进入 waiting_human",
        )
        req = _single_active_request(waiting)
        request_id = _validate_initial_request(
            req, timeout_s=timeout_s, allowed_roles=("operator",)
        )
        initial_deadline = _parse_iso(req.get("deadline_at"), "首次 deadline_at")

        escalated = _wait_state(
            run_dir,
            lambda state: _is_escalated(state, request_id),
            30,
            "首次超时后请求未进入 escalated 状态",
        )
        observed_at = datetime.now(timezone.utc)
        _assert(
            observed_at >= initial_deadline - timedelta(seconds=0.05),
            f"首次 human_node_timeout(escalate) 早于 deadline_at 触发："
            f"now={observed_at.isoformat()} deadline={initial_deadline.isoformat()}",
        )
        events_at_escalation = _events_soft(run_dir)

        hacker_name = "0001-hacker.json"
        hacker_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "hacker attempt during escalation",
            "role": "hacker",
        }
        lead_name = "0002-lead-approve.json"
        lead_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "lead approves after escalation",
            "role": "lead",
            "actor": "verify-146d",
        }
        _place_json(run_dir, hacker_name, hacker_payload)
        _place_json(run_dir, lead_name, lead_payload)

        escalated_req, new_deadline = _assert_escalated_state(
            escalated, request_id, initial_deadline
        )
        esc_event = _require_escalation_event(
            events_at_escalation,
            request_id,
            timeout_s=timeout_s,
            new_deadline=new_deadline,
        )
        _assert(
            esc_event.get("action") == "escalate",
            f"升级事件 action 应为 escalate：{esc_event!r}",
        )
        _assert(
            not _matching_events(events_at_escalation, "human_node_resolved"),
            "升级窗口内尚未提交 lead 批准前不应出现 human_node_resolved",
        )

        _wait_rejected(run_dir, hacker_name, "ROLE_NOT_ALLOWED")
        done_lead = _wait_done(run_dir, lead_name)
        _assert(
            done_lead.get("role") == "lead",
            f"done/{lead_name} 应保留 lead 命令：{done_lead!r}",
        )
        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"常驻 run_to_completion 返回的 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )
        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        _assert(
            final_state.get("status") == "completed",
            f"lead 升级批准后 run 应 completed，实际 {final_state.get('status')!r}\n"
            f"{_snapshot(run_dir)}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"lead 升级批准后 manifest.sealed_at 应非空：{final_manifest!r}",
        )
        task = _task_map(final_state).get("T1.1") or {}
        _assert(task.get("status") == "DONE", f"lead 升级批准后 T1.1 应 DONE：{task!r}")
        events = _events(run_dir)
        timeout_events = _matching_events(events, "human_node_timeout", request_id=request_id)
        _assert(
            len(timeout_events) == 1 and timeout_events[0].get("action") == "escalate",
            f"lead 批准前应仅出现一次 action=escalate 的超时事件：{timeout_events!r}",
        )
        _require_escalation_event(
            events, request_id, timeout_s=timeout_s, new_deadline=new_deadline
        )
        resolved = _require_event(
            events,
            "human_node_resolved",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
            action="approve",
            role="lead",
            via="human",
            reason="lead approves after escalation",
            actor="verify-146d",
        )
        _assert(
            not resolved.get("timed_out"),
            f"lead 人工批准不应记 timed_out：{resolved!r}",
        )
        final_req = _request_by_id(final_state, request_id)
        _assert(
            final_req.get("status") == "approved",
            f"lead 批准后请求 status 应为 approved：{final_req!r}",
        )
        _assert(
            final_req.get("action") == "approve"
            and final_req.get("role") == "lead"
            and final_req.get("via") == "human",
            f"lead 批准后请求应记录 action=approve/role=lead/via=human：{final_req!r}",
        )
        _assert(
            int(final_req.get("escalations") or 0) >= 1,
            f"lead 批准后请求应保留升级次数：{final_req!r}",
        )
        final_roles = final_req.get("allowed_roles") or []
        _assert(
            "operator" in final_roles and "lead" in final_roles,
            f"lead 批准后请求 allowed_roles 应含 operator 与 lead：{final_req!r}",
        )
        _assert_merge_and_changelog(run_dir, final_state, expected_entries=1)
    finally:
        _shutdown(resident, run_dir)


def check_escalate_second_timeout(root: Path) -> None:
    work = root / "escalate-second-timeout"
    timeout_s = 0.4
    config = _load_config(
        _write_config(
            work,
            timeout_s=timeout_s,
            on_timeout="escalate",
            default_action="reject",
            allowed_roles=("operator",),
            escalate_roles=("lead",),
        )
    )
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146d escalate second timeout")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            _is_waiting_for_t1,
            30,
            "escalate 第二轮超时场景未进入 waiting_human",
        )
        req = _single_active_request(waiting)
        request_id = _validate_initial_request(
            req, timeout_s=timeout_s, allowed_roles=("operator",)
        )
        initial_deadline = _parse_iso(req.get("deadline_at"), "首次 deadline_at")

        escalated = _wait_state(
            run_dir,
            lambda state: _is_escalated(state, request_id),
            30,
            "首次超时后请求未进入 escalated 状态",
        )
        observed_at = datetime.now(timezone.utc)
        _assert(
            observed_at >= initial_deadline - timedelta(seconds=0.05),
            f"首次 human_node_timeout(escalate) 早于 deadline_at 触发："
            f"now={observed_at.isoformat()} deadline={initial_deadline.isoformat()}",
        )
        events_at_escalation = _events_soft(run_dir)
        escalated_req, new_deadline = _assert_escalated_state(
            escalated, request_id, initial_deadline
        )
        _require_escalation_event(
            events_at_escalation,
            request_id,
            timeout_s=timeout_s,
            new_deadline=new_deadline,
        )
        _assert(
            not _matching_events(
                events_at_escalation, "human_node_resolved", request_id=request_id
            ),
            "首次升级超时不应产生 human_node_resolved",
        )
        _assert_no_timeout_before_deadline(
            run_dir, new_deadline, request_id=request_id, action="default"
        )

        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"常驻 run_to_completion 返回的 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )
        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        _assert(
            final_state.get("status") == "failed",
            f"第二轮 default→reject 后 run 应 failed，实际 {final_state.get('status')!r}\n"
            f"{_snapshot(run_dir)}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"第二轮超时拒绝后 manifest.sealed_at 应非空：{final_manifest!r}",
        )
        task = _task_map(final_state).get("T1.1") or {}
        _assert(
            task.get("status") == "FAILED",
            f"第二轮超时拒绝后 T1.1 应 FAILED：{task!r}",
        )
        events = _events(run_dir)
        timeout_events = _matching_events(
            events,
            "human_node_timeout",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
        )
        _assert(
            [event.get("action") for event in timeout_events] == ["escalate", "default"],
            f"应有两次 human_node_timeout（escalate→default），实际 {timeout_events!r}",
        )
        _assert_seconds(timeout_events[0], timeout_s)
        _assert_seconds(timeout_events[1], timeout_s)
        _assert(
            timeout_events[1].get("default_action") == "reject",
            f"第二次超时事件 default_action 应为 reject：{timeout_events[1]!r}",
        )
        second_escalations = timeout_events[1].get("escalations")
        _assert(
            isinstance(second_escalations, int)
            and not isinstance(second_escalations, bool)
            and second_escalations >= 1,
            f"第二次超时事件应记录 escalations>=1：{timeout_events[1]!r}",
        )
        _require_event(
            events,
            "human_node_resolved",
            request_id=request_id,
            task_id="T1.1",
            node_id="N_human_merge",
            action="reject",
            role="timeout",
            via="timeout",
        )
        failed = _require_event(events, "run_failed", phase="human_reject", task_id="T1.1")
        _assert(
            isinstance(failed.get("reason"), str) and bool(failed["reason"].strip()),
            f"run_failed.reason 为空：{failed!r}",
        )
        final_req = _request_by_id(final_state, request_id)
        _assert(
            final_req.get("status") == "rejected",
            f"第二轮超时拒绝后请求 status 应为 rejected：{final_req!r}",
        )
        _assert(
            final_req.get("via") == "timeout" and final_req.get("role") == "timeout",
            f"第二轮超时拒绝后请求应记录 via/role=timeout：{final_req!r}",
        )
        _assert(
            final_req.get("timed_out") is True,
            f"第二轮超时拒绝后请求应记录 timed_out=true：{final_req!r}",
        )
        final_escalations = final_req.get("escalations")
        _assert(
            isinstance(final_escalations, int)
            and not isinstance(final_escalations, bool)
            and final_escalations >= 1,
            f"最终请求应保留 escalations>=1：{final_req!r}",
        )
        final_roles = final_req.get("allowed_roles") or []
        _assert(
            "operator" in final_roles and "lead" in final_roles,
            f"最终请求应保留升级后的 allowed_roles：{final_req!r}",
        )
        _assert(
            not _matching_events(events, "merge_completed", task_id="T1.1"),
            "第二轮超时拒绝不应产生 T1.1 merge_completed 事件",
        )
        _assert(_changelog_empty(run_dir), "第二轮超时拒绝时 changelog 应不存在或为空")
        project = run_dir / "project"
        _assert(
            not _main_has_path(project, "src/app.py"),
            "第二轮超时拒绝不应合入 src/app.py",
        )
        _assert(
            not _main_merges(project),
            f"第二轮超时拒绝时 project/main 不应有 merge 提交：{_main_merges(project)!r}",
        )
        _assert(coder.calls == [("T1.1", 1)], f"非预期 coder 调用：{coder.calls!r}")
    finally:
        _shutdown(resident, run_dir)


def check_schema_timeout_optional(root: Path) -> None:
    work = root / "schema-timeout-optional"
    run_dir = work / "graph"
    run_dir.mkdir(parents=True, exist_ok=True)
    node: dict[str, Any] = {
        "id": "N_design_human",
        "type": "human",
        "label": "Design human review",
        "approval_type": "approval",
        "materials": ["design_section"],
        "actions": ["approve", "reject"],
        "allowed_roles": ["operator"],
    }
    try:
        builder = GraphBuilder(
            run_dir,
            human_nodes=[{"playbook": "doc-design.v1", "node": node}],
        )
        path = builder.freeze_template()
    except AssertionError:
        raise
    except Exception as exc:
        raise AssertionError(
            f"显式 doc-design.v1 human 节点不带 timeout 时 freeze_template 应成功，"
            f"实际 {type(exc).__name__}: {exc}"
        ) from exc
    graph = _load_json(Path(path))
    _assert(
        graph.get("template_frozen_at") is not None,
        f"freeze_template 未写入 template_frozen_at：{graph!r}",
    )
    workflow = graph.get("workflow")
    _assert(isinstance(workflow, dict), f"graph.workflow 不是对象：{workflow!r}")
    assert isinstance(workflow, dict)
    nodes = [item for item in workflow.get("nodes") or [] if isinstance(item, dict)]
    human = next((item for item in nodes if item.get("id") == "N_design_human"), None)
    _assert(
        human is not None and human.get("type") == "human",
        f"doc-design.v1 未冻结 N_design_human human 节点：{nodes!r}",
    )
    assert human is not None
    _assert(
        "timeout" not in human or human.get("timeout") is None,
        f"未提供 timeout 的 human 节点不应被填入 timeout：{human!r}",
    )
    edges = [item for item in workflow.get("edges") or [] if isinstance(item, dict)]
    _assert(
        any(
            edge.get("from") == "N_design_audit" and edge.get("to") == "N_design_human"
            for edge in edges
        ),
        f"缺少 N_design_audit→N_design_human 边：{edges!r}",
    )
    _assert(
        any(edge.get("from") == "N_design_human" and edge.get("to") == "N_end" for edge in edges),
        f"缺少 N_design_human→N_end 边：{edges!r}",
    )


def check_default_no_timeout_events(root: Path) -> None:
    work = root / "default-template"
    work.mkdir(parents=True, exist_ok=True)
    try:
        config = load_config(work / "missing-se.toml")
    except Exception as exc:
        raise AssertionError(f"默认配置加载失败：{type(exc).__name__}: {exc}") from exc
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    try:
        run_dir = orchestrator.run_to_completion("146d default template", wait_for_control=False)
    except Exception as exc:
        raise AssertionError(
            f"默认无 [human] 配置普通 run 异常：{type(exc).__name__}: {exc}"
        ) from exc
    state = _load_json(run_dir / "state.json")
    manifest = _load_json(run_dir / "manifest.json")
    _assert(
        state.get("status") == "completed",
        f"默认模板 run 应 completed，实际 {state.get('status')!r}\n{_snapshot(run_dir)}",
    )
    _assert(
        isinstance(manifest.get("sealed_at"), str) and bool(manifest["sealed_at"].strip()),
        f"默认模板 run 应封存 manifest：{manifest!r}",
    )
    task = _task_map(state).get("T1.1") or {}
    _assert(task.get("status") == "DONE", f"默认模板 T1.1 应 DONE：{task!r}")
    events = _events(run_dir)
    _assert(
        not _matching_events(events, "human_node_timeout"),
        f"默认无 [human] 配置不应出现 human_node_timeout 事件："
        f"{_matching_events(events, 'human_node_timeout')!r}",
    )


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="verify-146d-"))
    try:
        checks = (
            ("default→approve 超时批准", check_default_approve),
            ("default→reject 超时拒绝", check_default_reject),
            ("escalate 升级后 lead 批准与非法角色拒绝", check_escalate_lead_approve),
            ("escalate 第二轮超时按 default_action 收口", check_escalate_second_timeout),
            ("timeout 可选 schema", check_schema_timeout_optional),
            ("默认模板无 human_node_timeout", check_default_no_timeout_events),
        )
        for label, check in checks:
            try:
                check(root)
            except AssertionError as exc:
                raise AssertionError(f"[{label}] {exc}") from exc
        print(
            "OK #146d human 节点超时 default approve/reject、escalate 升级与二次超时、"
            "timeout 可选 schema 与默认模板验收通过",
            flush=True,
        )
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
