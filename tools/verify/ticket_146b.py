#!/usr/bin/env python3
"""#146b 验收：human 节点运行时等待与 resolve-human 控制命令。

独立 verify-author 编写（D-098），离线、确定性、可重复；只经公开包根
（``se.config.load_config``、``se.orchestrator.Orchestrator``、
``se.runtime.PlanningExecutor``）驱动真实 run，不 import
``se.orchestrator._internal``，不依赖网络 / 模型 / 真实 claude。

覆盖 acceptance：
1. 启用 [human] 的编码任务经 coder/gate/review 后停在 human 节点：
   state.status=waiting_human、任务 WAITING_HUMAN、state.human.requests
   pending 请求含全部字段与 materials、events 含 human_node_waiting；不 merge、
   不写 changelog、manifest 未封存；非常驻 run_to_completion 返回未封存
   run_dir，常驻 wait_for_control=True 保持等待控制命令。
2. resolve-human approve：命令进 control/done/，事件含 action/role/reason，
   request 变 approved 并记 decided_at/role/reason，任务 DONE，--no-ff merge
   含 src/app.py，changelog 1 行，run completed + manifest.sealed_at 非空；
   等待态 pause/resume 仍工作，done/ 同名重复命令不重复执行。
3. reject：任务 FAILED、下游 BLOCKED、run failed 封存、run_failed.phase=
   human_reject、无 merge/changelog、worktree 清理、命令进 done/；supplement
   带 input 记入事件与请求并继续 merge/DONE/completed。
4. 拒绝语义：非法 JSON / 缺 node_id / 缺 role / 空 reason / 未知 action /
   supplement 缺 input / 未知 task_id -> INVALID_COMMAND；非等待任务 ->
   NOT_WAITING_HUMAN；role 不在 allowed_roles -> ROLE_NOT_ALLOWED；action 不在
   节点 actions -> ACTION_NOT_ALLOWED；RUNNING 票 -> TASK_RUNNING；全部进
   control/rejected/ + <stem>.reason.json；被拒不占幂等键可同名重提；未知字段
   忽略。
5. 并发 human 节点：两个独立 coding 任务同时 WAITING_HUMAN，先批准 T1.1 后
   T2.1 仍 WAITING_HUMAN 且 run 仍 waiting_human，再 supplement T2.1 后
   全部 DONE、run completed 封存。
6. 旧模板：默认无 [human] 配置的单任务 run 正常 completed 封存，不出现
   waiting_human / state.human。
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
from datetime import datetime
from pathlib import Path
from typing import Any

from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _force_rmtree(path: Path) -> None:
    """Remove a temp tree including read-only git objects (Windows-safe)."""
    if not path.exists():
        return
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files:
            try:
                os.chmod(Path(root) / name, 0o666)
            except OSError:
                pass
        for name in dirs:
            try:
                os.chmod(Path(root) / name, 0o777)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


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
        f"缺少事件 {name} {fields!r}；现有事件名："
        f"{sorted({str(event.get('event')) for event in events})!r}",
    )
    return found[0]


def _task_map(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("id")): item for item in state.get("tasks") or [] if isinstance(item, Mapping)
    }


def _requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    human = state.get("human")
    entries = human.get("requests") if isinstance(human, Mapping) else None
    return [item for item in entries or [] if isinstance(item, dict)]


def _pending_requests(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _requests(state) if item.get("status") == "waiting"]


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
            raise AssertionError(f"changelog.ndjson 第 {line_no} 行非法 JSON：{exc}") from exc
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


def _assert_merge_commit(project: Path, sha: str, rel_path: str, marker: str) -> None:
    _assert(isinstance(sha, str) and bool(sha.strip()), f"merge commit sha 为空：{sha!r}")
    parents = _git(project, "rev-list", "--parents", "-n", "1", sha).stdout.split()
    _assert(
        len(parents) - 1 >= 2,
        f"提交 {sha} 不是 --no-ff 两父 merge 提交：{parents!r}",
    )
    ancestor = _git(project, "merge-base", "--is-ancestor", sha, "main", check=False)
    _assert(ancestor.returncode == 0, f"merge 提交 {sha} 不在 project/main 历史中")
    content = _git(project, "show", f"{sha}:{rel_path}").stdout
    _assert(marker in content, f"merge 提交 {sha} 的 {rel_path} 缺少标记 {marker!r}")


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
            "task_id": req.get("task_id"),
            "node_id": req.get("node_id"),
            "status": req.get("status"),
        }
        for req in _requests(state)
    ]
    control = run_dir / "control"
    listing: dict[str, list[str]] = {}
    for label, path in (
        ("pending", control),
        ("done", control / "done"),
        ("rejected", control / "rejected"),
    ):
        if path.is_dir():
            listing[label] = sorted(item.name for item in path.iterdir() if item.is_file())
    return (
        f"STATE status={state.get('status')!r} tasks={tasks!r} human.requests={requests!r} "
        f"manifest.sealed_at={manifest.get('sealed_at')!r} control={listing!r}"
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
    message = reason.get("message")
    _assert(
        isinstance(message, str) and bool(message.strip()),
        f"rejected/{reason_path.name} message 为空或非字符串：{reason!r}",
    )
    at = reason.get("at")
    _assert(
        isinstance(at, str) and bool(at.strip()),
        f"rejected/{reason_path.name} at 为空或非字符串：{reason!r}",
    )
    return reason


def _write_human_toml(
    work: Path,
    *,
    actions: tuple[str, ...] = ("approve", "reject", "supplement"),
    allowed_roles: tuple[str, ...] = ("operator", "reviewer"),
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
                f"allowed_roles = {json.dumps(list(allowed_roles))}",
                f"actions = {json.dumps(list(actions))}",
                "timeout_s = 3600",
                'on_timeout = "default"',
                'default_action = "reject"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def _load_human_config(path: Path) -> Any:
    try:
        config = load_config(path)
    except Exception as exc:
        raise AssertionError(
            f"[human] 配置加载失败（#146b 配置能力尚未实现或未接入）：{type(exc).__name__}: {exc}"
        ) from exc
    human = getattr(config, "human", None)
    _assert(
        human is not None and getattr(human, "enabled", None) is True,
        f"load_config 未产出 enabled=true 的 [human] 配置：{human!r}",
    )
    return config


class _Planner(PlanningExecutor):
    """PlanningExecutor with an optional second independent/dependent coding task."""

    def __init__(self, *, two_tasks: bool = False, dependent: bool = False) -> None:
        self._two_tasks = two_tasks
        self._dependent = dependent

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        outcome = dict(super().run(ticket, run_dir, on_start=on_start))
        if not self._two_tasks:
            return outcome
        task_id = str(ticket.get("task_id"))
        if task_id not in {"P-TASK", "P-TEST"}:
            return outcome
        result = dict(outcome["result"])
        payload = dict(result["payload"])
        document = str(payload["document"])
        if task_id == "P-TASK":
            old = (
                "- [ ] T1.1 实现最小流程 <!-- id: T1.1; kind: coding; deps: -; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
                "retry-limit: 3; scope: app -->"
            )
            _assert(old in document, f"PlanningExecutor task.md 模板不符合预期：{document!r}")
            deps = "T1.1" if self._dependent else "-"
            new = (
                "- [ ] T1.1 创建 app <!-- id: T1.1; kind: coding; deps: -; "
                "design-section: 1; test-cases: TC-01; allowed-files: src/app.py; "
                "retry-limit: 3; scope: app -->\n"
                f"- [ ] T2.1 创建 lib <!-- id: T2.1; kind: coding; deps: {deps}; "
                "design-section: 2; test-cases: TC-02; allowed-files: src/lib.py; "
                "retry-limit: 3; scope: lib -->"
            )
            payload["document"] = document.replace(old, new)
        else:
            payload["document"] = document + (
                "\n### TC-02\n\n"
                "requirement: REQ-01\n"
                "preconditions: 临时目录\n"
                "input: T2.1\n"
                "expected: src/lib.py 存在\n"
                'deploy_cmd: python -c "import sys; sys.exit(0)"\n'
                'probe_cmd: python -c "import pathlib, sys; '
                "sys.exit(0 if pathlib.Path('src/lib.py').is_file() else 1)\"\n"
            )
        result["payload"] = payload
        return {**outcome, "result": result}


class _Coder:
    FILES = {
        "T1.1": ("src/app.py", "app-146b"),
        "T2.1": ("src/lib.py", "lib-146b"),
    }

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def _produce(self, ticket: Mapping[str, Any]) -> Mapping[str, Any]:
        task_id = str(ticket.get("task_id"))
        self.calls.append((task_id, ticket.get("attempt_no")))
        rel_path, marker = self.FILES.get(task_id, (f"src/{task_id}.py", f"task-{task_id}"))
        worktree = Path(str(ticket["worktree"]))
        target = worktree / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# {marker}\nVALUE = {marker!r}\n", encoding="utf-8")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": rel_path, "change": "created"}],
                "evidence": [{"type": "log", "ref": rel_path, "summary": f"created {rel_path}"}],
                "payload": {},
                "self_report": f"verify-146b coder {task_id}",
            },
        }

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
        return self._produce(ticket)


class _GatedCoder(_Coder):
    """Block inside the coding attempt until the verify thread releases it."""

    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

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
        self.started.set()
        if not self.release.wait(timeout=30):
            raise RuntimeError("verify-146b gated coder was not released")
        return self._produce(ticket)


def _make_orchestrator(
    work: Path,
    config: Any,
    executor: Any,
    *,
    planner: PlanningExecutor | None = None,
) -> Orchestrator:
    try:
        return Orchestrator(
            work / "runs",
            config=config,
            versions={"se": "verify-146b"},
            executor=executor,
            direct_executor=planner if planner is not None else PlanningExecutor(),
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
        self.thread = threading.Thread(target=self._drive, name=f"verify-146b-{idea}", daemon=True)

    def _drive(self) -> None:
        try:
            self.result["run_dir"] = self.orchestrator.run_to_completion(
                self.idea, wait_for_control=True
            )
        except BaseException as exc:  # surfaced by join() with traceback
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


def _shutdown(resident: _Resident | None, run_dir: Path | None, coder: Any = None) -> None:
    """Best-effort cleanup for a resident run when a scenario fails midway."""
    release = getattr(coder, "release", None)
    if release is not None:
        try:
            release.set()
        except Exception:
            pass
    if resident is None or not resident.thread.is_alive():
        return
    for attempt in range(20):
        if not resident.thread.is_alive():
            return
        if run_dir is not None and run_dir.is_dir():
            try:
                state = _json_or_none(run_dir / "state.json") or {}
                status = state.get("status")
                if status == "paused":
                    _place_json(run_dir, f"9999-abort-resume-{attempt}.json", {"type": "resume"})
                elif status == "waiting_human":
                    pending = _pending_requests(state)
                    if not pending:
                        pending = [
                            {
                                "task_id": task.get("id"),
                                "node_id": "N_human_merge",
                                "allowed_roles": ["operator"],
                            }
                            for task in state.get("tasks") or []
                            if isinstance(task, Mapping) and task.get("status") == "WAITING_HUMAN"
                        ]
                    for index, req in enumerate(pending):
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


def _validate_waiting_request(req: Mapping[str, Any]) -> None:
    _assert(
        isinstance(req.get("request_id"), str) and bool(req["request_id"].strip()),
        f"pending 请求缺少 request_id：{req!r}",
    )
    _assert(req.get("task_id") == "T1.1", f"pending 请求 task_id 应为 T1.1：{req!r}")
    _assert(
        req.get("node_id") == "N_human_merge", f"pending 请求 node_id 应为 N_human_merge：{req!r}"
    )
    attempt_no = req.get("attempt_no")
    _assert(
        isinstance(attempt_no, int) and not isinstance(attempt_no, bool) and attempt_no >= 1,
        f"pending 请求 attempt_no 应为 >=1 的整数：{req!r}",
    )
    _assert(
        isinstance(req.get("ticket_id"), str) and bool(req["ticket_id"].strip()),
        f"pending 请求缺少 ticket_id：{req!r}",
    )
    _assert(
        req.get("actions") == ["approve", "reject", "supplement"],
        f"pending 请求 actions 与配置不符：{req.get('actions')!r}",
    )
    _assert(
        req.get("allowed_roles") == ["operator", "reviewer"],
        f"pending 请求 allowed_roles 与配置不符：{req.get('allowed_roles')!r}",
    )
    for field in ("requested_at", "deadline_at"):
        value = req.get(field)
        _assert(
            isinstance(value, str) and bool(value.strip()),
            f"pending 请求缺少 {field}：{req!r}",
        )
    try:
        requested = datetime.fromisoformat(str(req["requested_at"]).replace("Z", "+00:00"))
        deadline = datetime.fromisoformat(str(req["deadline_at"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise AssertionError(
            f"pending 请求 requested_at/deadline_at 不是 ISO 时间：{req!r}"
        ) from exc
    delta = (deadline - requested).total_seconds()
    _assert(
        abs(delta - 3600) <= 2,
        f"deadline_at - requested_at={delta}s，应与 timeout_s=3600 一致：{req!r}",
    )
    materials = req.get("materials")
    _assert(
        isinstance(materials, list) and bool(materials),
        f"pending 请求 materials 应为非空 list：{req!r}",
    )
    for material in materials:
        _assert(isinstance(material, dict), f"materials 项不是对象：{material!r}")
        for key in ("type", "ref", "content"):
            _assert(key in material, f"material 缺少字段 {key}：{material!r}")
        _assert(
            isinstance(material.get("type"), str)
            and isinstance(material.get("ref"), str)
            and isinstance(material.get("content"), str),
            f"material 字段类型不符：{material!r}",
        )
    kinds = {material.get("type") for material in materials}
    _assert(
        {"diff", "design_section", "review"} <= kinds,
        f"materials 未覆盖配置的 diff/design_section/review：{kinds!r}",
    )
    by_kind = {material.get("type"): material for material in materials}
    _assert(
        "src/app.py" in str(by_kind["diff"].get("content", "")),
        f"diff material 未包含 T1.1 改动 src/app.py：{by_kind['diff']!r}",
    )
    _assert(
        bool(str(by_kind["design_section"].get("content", "")).strip()),
        f"design_section material 内容为空：{by_kind['design_section']!r}",
    )
    _assert(
        bool(str(by_kind["review"].get("content", "")).strip()),
        f"review material 内容为空：{by_kind['review']!r}",
    )


def _assert_merge_events_and_changelog(
    run_dir: Path,
    state: Mapping[str, Any],
    *,
    expected_entries: int,
) -> str:
    events = _events(run_dir)
    merges = _matching_events(events, "merge_completed", task_id="T1.1")
    _assert(bool(merges), f"缺少 merge_completed 事件（T1.1）\n{_snapshot(run_dir)}")
    merge_sha = str(merges[0].get("commit") or "")
    _assert_merge_commit(run_dir / "project", merge_sha, "src/app.py", "app-146b")
    entries = _changelog_entries(run_dir)
    _assert(
        len(entries) == expected_entries,
        f"changelog.ndjson 应为 {expected_entries} 行，实际 {len(entries)} 行：{entries!r}",
    )
    _assert(
        any(
            entry.get("task_id") == "T1.1" and entry.get("commit") == merge_sha for entry in entries
        ),
        f"changelog 缺少 T1.1 且 commit 与实际 merge 一致的条目：{entries!r}",
    )
    tickets = [
        item
        for item in state.get("tickets") or []
        if isinstance(item, Mapping)
        and item.get("task_id") == "T1.1"
        and item.get("executor") == "cli"
    ]
    _assert(bool(tickets), f"state 缺少 T1.1 的 cli 票：{state.get('tickets')!r}")
    worktree = str(tickets[0].get("worktree") or "")
    _assert(bool(worktree), f"ticket 缺少 worktree：{tickets[0]!r}")
    return worktree


def check_nonresident_wait(root: Path) -> None:
    work = root / "nonresident"
    config_path = _write_human_toml(work)
    config = _load_human_config(config_path)
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    try:
        run_dir = orchestrator.run_to_completion("146b nonresident wait", wait_for_control=False)
    except Exception as exc:
        raise AssertionError(
            f"非常驻 run_to_completion 在 human 节点等待路径异常：{type(exc).__name__}: {exc}"
        ) from exc
    _assert(run_dir.is_dir(), f"非常驻 run_to_completion 未返回有效 run_dir：{run_dir!r}")
    state = _load_json(run_dir / "state.json")
    _assert(
        state.get("status") == "waiting_human",
        f"非常驻等待时 state.status 应为 waiting_human，实际 {state.get('status')!r}\n"
        f"{_snapshot(run_dir)}",
    )
    task = _task_map(state).get("T1.1") or {}
    _assert(
        task.get("status") == "WAITING_HUMAN",
        f"T1.1 状态应为 WAITING_HUMAN，实际 {task.get('status')!r}\n{_snapshot(run_dir)}",
    )
    pending = _pending_requests(state)
    _assert(len(pending) == 1, f"应恰有 1 个 pending human 请求，实际 {pending!r}")
    _validate_waiting_request(pending[0])
    events = _events(run_dir)
    _require_event(
        events,
        "human_node_waiting",
        task_id="T1.1",
        node_id="N_human_merge",
        request_id=pending[0]["request_id"],
    )
    project = run_dir / "project"
    _assert(not _main_has_path(project, "src/app.py"), "等待 human 时 T1.1 不应已合入 project/main")
    _assert(
        not _main_merges(project),
        f"等待 human 时 project/main 不应有 merge 提交：{_main_merges(project)!r}",
    )
    _assert(_changelog_empty(run_dir), "等待 human 时 changelog.ndjson 应不存在或为空")
    manifest = _load_json(run_dir / "manifest.json")
    _assert(
        manifest.get("sealed_at") is None,
        f"等待 human 时 manifest.sealed_at 应为 None：{manifest.get('sealed_at')!r}",
    )
    _assert(coder.calls == [("T1.1", 1)], f"非预期 coder 调用：{coder.calls!r}")


def check_approve_flow(root: Path) -> None:
    work = root / "approve"
    config_path = _write_human_toml(work)
    config = _load_human_config(config_path)
    coder = _GatedCoder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146b approve flow")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        _assert(coder.started.wait(timeout=25), f"coder 未开始执行\n{_snapshot(run_dir)}")
        _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "running"
                and (_task_map(state).get("T1.1") or {}).get("status") == "RUNNING"
            ),
            15,
            "T1.1 未进入 RUNNING（coder 阻塞阶段）",
        )

        # RUNNING 票收到 resolve-human -> TASK_RUNNING（命令留给 dispatch 边界消费）。
        running_name = "0010-task-running.json"
        running_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "task still running",
            "role": "operator",
        }
        _place_json(run_dir, running_name, running_payload)
        coder.release.set()
        _wait_rejected(run_dir, running_name, "TASK_RUNNING")

        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "waiting_human"
                and (_task_map(item).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
                and len(_pending_requests(item)) == 1
            ),
            25,
            "T1.1 经 review 后未停在 waiting_human",
        )
        req = _pending_requests(state)[0]
        _validate_waiting_request(req)
        waiting_request_id = str(req["request_id"])
        events = _events(run_dir)
        _require_event(
            events,
            "human_node_waiting",
            task_id="T1.1",
            node_id="N_human_merge",
            request_id=waiting_request_id,
        )
        _assert(
            not _matching_events(events, "human_node_resolved"),
            f"尚未批准前不应出现 human_node_resolved：{events[-5:]!r}",
        )
        manifest_at_wait = _load_json(run_dir / "manifest.json")
        _assert(
            not manifest_at_wait.get("sealed_at"),
            f"常驻等待 human 时 manifest 不应封存：{manifest_at_wait!r}",
        )
        _assert(
            resident.thread.is_alive(),
            "常驻模式到达 waiting_human 后应保持线程存活等待控制命令",
        )

        # 既有控制命令 pause 在等待态可用，且 done/ 同名重复投递不重复执行。
        pause_name = "0020-pause.json"
        pause_payload = {"type": "pause", "kill_running": False}
        _place_json(run_dir, pause_name, pause_payload)
        done_pause = _wait_done(run_dir, pause_name)
        _assert(done_pause == pause_payload, f"done/{pause_name} 内容被改写：{done_pause!r}")
        paused = _wait_state(
            run_dir,
            lambda item: item.get("status") == "paused",
            15,
            "等待态投递 pause 后 run 未进入 paused",
        )
        _assert(
            (_task_map(paused).get("T1.1") or {}).get("status") == "WAITING_HUMAN",
            f"paused 时 T1.1 应仍为 WAITING_HUMAN：{_snapshot(run_dir)}",
        )
        manifest = _load_json(run_dir / "manifest.json")
        _assert(not manifest.get("sealed_at"), f"paused 时 manifest 不应封存：{manifest!r}")

        _place_json(run_dir, pause_name, {"type": "resume"})
        _wait_for(
            lambda: not (run_dir / "control" / pause_name).exists(),
            15,
            f"与 done/ 同名的重复命令 {pause_name} 未跳过后移除（滞留）",
            run_dir,
        )
        time.sleep(0.15)
        still_paused = _load_json(run_dir / "state.json")
        _assert(
            still_paused.get("status") == "paused",
            f"与 done/ 同名的重复命令被再次执行（状态应保持 paused）\n{_snapshot(run_dir)}",
        )
        _assert(
            _load_json(run_dir / "control" / "done" / pause_name) == pause_payload,
            f"done/{pause_name} 幂等键内容被覆盖",
        )

        resume_name = "0021-resume.json"
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name)
        _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "waiting_human"
                and (_task_map(item).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
            ),
            15,
            "resume 后应回到 waiting_human 且 T1.1 仍 WAITING_HUMAN",
        )

        # 拒绝语义：全部进 rejected/ 且 reason.code 正确，不改变等待状态。
        rejected_cases: list[tuple[str, str | dict[str, Any], str]] = [
            ("0101-invalid-json.json", "{not valid json", "INVALID_COMMAND"),
            (
                "0102-missing-node.json",
                {
                    "type": "resolve-human",
                    "task_id": "T1.1",
                    "action": "approve",
                    "reason": "missing node",
                    "role": "operator",
                },
                "INVALID_COMMAND",
            ),
            (
                "0103-missing-role.json",
                {
                    "type": "resolve-human",
                    "task_id": "T1.1",
                    "node_id": "N_human_merge",
                    "action": "approve",
                    "reason": "missing role",
                },
                "INVALID_COMMAND",
            ),
            (
                "0104-empty-reason.json",
                {
                    "type": "resolve-human",
                    "task_id": "T1.1",
                    "node_id": "N_human_merge",
                    "action": "approve",
                    "reason": "   ",
                    "role": "operator",
                },
                "INVALID_COMMAND",
            ),
            (
                "0105-unknown-action.json",
                {
                    "type": "resolve-human",
                    "task_id": "T1.1",
                    "node_id": "N_human_merge",
                    "action": "bogus",
                    "reason": "unknown action",
                    "role": "operator",
                },
                "INVALID_COMMAND",
            ),
            (
                "0106-supplement-no-input.json",
                {
                    "type": "resolve-human",
                    "task_id": "T1.1",
                    "node_id": "N_human_merge",
                    "action": "supplement",
                    "reason": "missing input",
                    "role": "operator",
                },
                "INVALID_COMMAND",
            ),
            (
                "0107-unknown-task.json",
                {
                    "type": "resolve-human",
                    "task_id": "T9.9",
                    "node_id": "N_human_merge",
                    "action": "approve",
                    "reason": "unknown task",
                    "role": "operator",
                },
                "INVALID_COMMAND",
            ),
            (
                "0108-not-waiting.json",
                {
                    "type": "resolve-human",
                    "task_id": "P-DISCUSSION",
                    "node_id": "N_human_merge",
                    "action": "approve",
                    "reason": "not waiting",
                    "role": "operator",
                },
                "NOT_WAITING_HUMAN",
            ),
            (
                "0109-role-hacker.json",
                {
                    "type": "resolve-human",
                    "task_id": "T1.1",
                    "node_id": "N_human_merge",
                    "action": "approve",
                    "reason": "bad role",
                    "role": "hacker",
                },
                "ROLE_NOT_ALLOWED",
            ),
        ]
        for name, payload, _code in rejected_cases:
            if isinstance(payload, str):
                _place_control(run_dir, name, payload)
            else:
                _place_json(run_dir, name, payload)
        for name, _payload, code in rejected_cases:
            _wait_rejected(run_dir, name, code)
        unchanged = _load_json(run_dir / "state.json")
        _assert(
            unchanged.get("status") == "waiting_human"
            and (_task_map(unchanged).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
            and len(_pending_requests(unchanged)) == 1,
            f"被拒命令不应改变等待状态\n{_snapshot(run_dir)}",
        )
        _assert(
            not _matching_events(_events(run_dir), "human_node_resolved"),
            "被拒命令不应产生 human_node_resolved 事件",
        )
        manifest = _load_json(run_dir / "manifest.json")
        _assert(not manifest.get("sealed_at"), f"被拒命令不应封存 manifest：{manifest!r}")

        # 被拒不占幂等键：同名重新写合法 approve（含未知字段）应被接受进 done/。
        approve_name = "0109-role-hacker.json"
        approve_reason = "approved by test"
        approve_payload: dict[str, Any] = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": approve_reason,
            "role": "operator",
            "actor": "verify-146b",
            "unknown_field": {"ignored": [1, 2, 3]},
        }
        _place_json(run_dir, approve_name, approve_payload)
        done_approve = _wait_done(run_dir, approve_name)
        _assert(
            done_approve == approve_payload,
            f"done/{approve_name} 未保留原命令（含未知字段）：{done_approve!r}",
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
            f"approve 后 run 应 completed，实际 {final_state.get('status')!r}\n{_snapshot(run_dir)}",
        )
        sealed_at = final_manifest.get("sealed_at")
        _assert(
            isinstance(sealed_at, str) and bool(sealed_at.strip()),
            f"approve 后 manifest.sealed_at 应非空：{sealed_at!r}",
        )
        final_task = _task_map(final_state).get("T1.1") or {}
        _assert(
            final_task.get("status") == "DONE",
            f"approve 后 T1.1 应为 DONE：{final_task!r}",
        )
        matched = [
            item for item in _requests(final_state) if item.get("request_id") == waiting_request_id
        ]
        _assert(
            len(matched) == 1, f"state.human.requests 应保留同一请求：{_requests(final_state)!r}"
        )
        decided = matched[0]
        _assert(
            decided.get("status") == "approved",
            f"请求 status 应变为 approved：{decided!r}",
        )
        _assert(
            decided.get("role") == "operator" and decided.get("reason") == approve_reason,
            f"请求应记录 role/reason：{decided!r}",
        )
        _assert(
            isinstance(decided.get("decided_at"), str) and bool(decided["decided_at"].strip()),
            f"请求应记录 decided_at：{decided!r}",
        )
        events = _events(run_dir)
        resolved = _require_event(
            events,
            "human_node_resolved",
            task_id="T1.1",
            node_id="N_human_merge",
            request_id=waiting_request_id,
            action="approve",
            role="operator",
            reason=approve_reason,
        )
        _assert(
            isinstance(resolved.get("reason"), str) and bool(resolved["reason"].strip()),
            f"human_node_resolved.reason 为空：{resolved!r}",
        )
        worktree = _assert_merge_events_and_changelog(run_dir, final_state, expected_entries=1)
        _assert(
            not Path(worktree).exists(),
            f"approve 合并后 worktree 应被清理：{worktree}",
        )
        _assert(
            _main_has_path(run_dir / "project", "src/app.py"),
            "approve 后 project/main 应包含 src/app.py",
        )
        for name in (pause_name, resume_name, approve_name):
            _assert(
                (run_dir / "control" / "done" / name).is_file(),
                f"命令 {name} 应在 control/done/",
            )
        pending = sorted(
            item.name for item in (run_dir / "control").glob("*.json") if item.is_file()
        )
        _assert(not pending, f"control/ 仍滞留待处理命令：{pending!r}")
        _assert(
            len(_matching_events(events, "merge_completed", task_id="T1.1")) == 1,
            "approve 不应产生重复合并",
        )
    finally:
        _shutdown(resident, run_dir, coder)


def check_reject_flow(root: Path) -> None:
    work = root / "reject"
    config_path = _write_human_toml(work)
    config = _load_human_config(config_path)
    coder = _Coder()
    planner = _Planner(two_tasks=True, dependent=True)
    orchestrator = _make_orchestrator(work, config, coder, planner=planner)
    resident = _Resident(orchestrator, "146b reject flow")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "waiting_human"
                and (_task_map(state).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
                and len(_pending_requests(state)) >= 1
            ),
            25,
            "reject 场景 T1.1 未停在 waiting_human",
        )
        _assert(
            (_task_map(waiting).get("T2.1") or {}).get("status") == "BLOCKED",
            f"依赖 T1.1 的 T2.1 应 BLOCKED：{_task_map(waiting).get('T2.1')!r}",
        )
        project = run_dir / "project"
        main_head_before = _git(project, "rev-parse", "main").stdout.strip()
        ticket = next(
            item
            for item in state_tickets(waiting)
            if item.get("task_id") == "T1.1" and item.get("executor") == "cli"
        )
        worktree = str(ticket.get("worktree") or "")
        _assert(worktree and Path(worktree).is_dir(), f"等待时 T1.1 worktree 应存在：{worktree!r}")
        _assert(not _main_has_path(project, "src/app.py"), "等待时 T1.1 不应已合入 main")

        reject_name = "0001-reject.json"
        reject_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "reject",
            "reason": "rejected by test",
            "role": "operator",
        }
        _place_json(run_dir, reject_name, reject_payload)
        done = _wait_done(run_dir, reject_name)
        _assert(done == reject_payload, f"done/{reject_name} 内容不符：{done!r}")
        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(), f"reject 常驻返回 run_dir 不匹配：{returned!r}"
        )

        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        tasks = _task_map(final_state)
        _assert(
            final_state.get("status") == "failed",
            f"reject 后 run 应 failed，实际 {final_state.get('status')!r}\n{_snapshot(run_dir)}",
        )
        _assert(
            (tasks.get("T1.1") or {}).get("status") == "FAILED",
            f"reject 后 T1.1 应 FAILED：{tasks.get('T1.1')!r}",
        )
        _assert(
            (tasks.get("T2.1") or {}).get("status") == "BLOCKED",
            f"reject 后下游 T2.1 应 BLOCKED：{tasks.get('T2.1')!r}",
        )
        sealed_at = final_manifest.get("sealed_at")
        _assert(
            isinstance(sealed_at, str) and bool(sealed_at.strip()),
            f"reject 后 manifest.sealed_at 应非空：{sealed_at!r}",
        )
        events = _events(run_dir)
        resolved = _require_event(
            events,
            "human_node_resolved",
            task_id="T1.1",
            node_id="N_human_merge",
            action="reject",
            role="operator",
            reason="rejected by test",
        )
        _assert(
            resolved.get("request_id")
            in {item.get("request_id") for item in _requests(final_state)},
            f"reject 的 human_node_resolved.request_id 未对应 state 请求：{resolved!r}",
        )
        failed = _require_event(events, "run_failed", phase="human_reject", task_id="T1.1")
        _assert(
            isinstance(failed.get("reason"), str) and bool(failed["reason"].strip()),
            f"run_failed.reason 为空：{failed!r}",
        )
        _assert(
            not _matching_events(events, "merge_completed", task_id="T1.1"),
            "reject 不应产生 T1.1 merge_completed 事件",
        )
        _assert(
            not _matching_events(events, "changelog_appended", task_id="T1.1"),
            "reject 不应产生 T1.1 changelog_appended 事件",
        )
        _assert(_changelog_empty(run_dir), "reject 时 changelog.ndjson 应不存在或为空")
        _assert(
            _git(project, "rev-parse", "main").stdout.strip() == main_head_before,
            "reject 不应改变 project/main HEAD",
        )
        _assert(not _main_has_path(project, "src/app.py"), "reject 不应把 src/app.py 合入 main")
        _assert(not Path(worktree).exists(), f"reject 后 T1.1 worktree 未清理：{worktree}")
        worktrees_root = work / ".se" / "worktrees" / run_dir.name
        if worktrees_root.is_dir():
            leftovers = [
                item.name for item in worktrees_root.iterdir() if item.name.startswith("T1.1")
            ]
            _assert(
                not leftovers, f"reject 后 .se/worktrees/<run-id>/ 仍残留 T1.1 目录：{leftovers!r}"
            )
        _assert(
            (run_dir / "control" / "done" / reject_name).is_file(),
            f"reject 命令应在 done/：{reject_name}",
        )
        _assert(
            coder.calls == [("T1.1", 1)],
            f"reject 场景 T2.1 不应被派发，coder calls={coder.calls!r}",
        )
        matched = [item for item in _requests(final_state) if item.get("task_id") == "T1.1"]
        _assert(bool(matched), f"reject 后 state 应保留请求历史：{_requests(final_state)!r}")
        _assert(
            matched[0].get("status") != "waiting",
            f"reject 后请求不应仍为 waiting：{matched[0]!r}",
        )
    finally:
        _shutdown(resident, run_dir)


def state_tickets(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [item for item in state.get("tickets") or [] if isinstance(item, dict)]


def check_supplement_flow(root: Path) -> None:
    work = root / "supplement"
    config_path = _write_human_toml(work)
    config = _load_human_config(config_path)
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146b supplement flow")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "waiting_human"
                and (_task_map(state).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
                and len(_pending_requests(state)) == 1
            ),
            25,
            "supplement 场景 T1.1 未停在 waiting_human",
        )
        req_id = str(_pending_requests(waiting)[0]["request_id"])
        supplement_text = "补充说明"
        name = "0001-supplement.json"
        payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "supplement",
            "reason": "need more context",
            "role": "reviewer",
            "input": supplement_text,
        }
        _place_json(run_dir, name, payload)
        done = _wait_done(run_dir, name)
        _assert(done == payload, f"done/{name} 内容不符：{done!r}")
        returned = resident.join(45)
        _assert(returned.resolve() == run_dir.resolve(), "supplement 常驻返回 run_dir 不匹配")

        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        _assert(
            final_state.get("status") == "completed",
            f"supplement 后 run 应 completed：{final_state.get('status')!r}\n{_snapshot(run_dir)}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"supplement 后 manifest 未封存：{final_manifest!r}",
        )
        _assert(
            (_task_map(final_state).get("T1.1") or {}).get("status") == "DONE",
            f"supplement 后 T1.1 应 DONE：{_task_map(final_state).get('T1.1')!r}",
        )
        events = _events(run_dir)
        resolved = _require_event(
            events,
            "human_node_resolved",
            task_id="T1.1",
            node_id="N_human_merge",
            request_id=req_id,
            action="supplement",
            role="reviewer",
            reason="need more context",
            input=supplement_text,
        )
        _assert(
            resolved.get("input") == supplement_text,
            f"human_node_resolved.input 不符：{resolved!r}",
        )
        matched = [item for item in _requests(final_state) if item.get("request_id") == req_id]
        _assert(len(matched) == 1, f"state 缺少 supplement 请求：{_requests(final_state)!r}")
        entry = matched[0]
        _assert(
            entry.get("status") != "waiting" and entry.get("action") == "supplement",
            f"supplement 请求状态/动作异常：{entry!r}",
        )
        _assert(
            entry.get("input") == supplement_text,
            f"state 请求未保留 input：{entry!r}",
        )
        final_task = _task_map(final_state).get("T1.1") or {}
        attempts = [item for item in final_task.get("attempts") or [] if isinstance(item, dict)]
        _assert(
            bool(attempts)
            and attempts[-1].get("outcome") == "PASS"
            and attempts[-1].get("human_input") == supplement_text,
            f"supplement 后 attempt 记录应含 human_input 且 outcome=PASS：{attempts!r}",
        )
        _assert_merge_events_and_changelog(run_dir, final_state, expected_entries=1)
        _assert(
            _main_has_path(run_dir / "project", "src/app.py"), "supplement 后 main 应含 src/app.py"
        )
    finally:
        _shutdown(resident, run_dir)


def check_concurrent_flow(root: Path) -> None:
    work = root / "concurrent"
    config_path = _write_human_toml(work)
    config = _load_human_config(config_path)
    coder = _Coder()
    planner = _Planner(two_tasks=True, dependent=False)
    orchestrator = _make_orchestrator(work, config, coder, planner=planner)
    resident = _Resident(orchestrator, "146b concurrent flow")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "waiting_human"
                and (_task_map(state).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
                and (_task_map(state).get("T2.1") or {}).get("status") == "WAITING_HUMAN"
                and len(_pending_requests(state)) == 2
            ),
            30,
            "两个独立 coding 任务未同时停在 waiting_human",
        )
        pending = _pending_requests(waiting)
        by_task = {str(req.get("task_id")): req for req in pending}
        _assert(
            set(by_task) == {"T1.1", "T2.1"},
            f"pending 请求 task_id 集合异常：{sorted(by_task)!r}",
        )
        for task_id in ("T1.1", "T2.1"):
            req = by_task[task_id]
            _assert(
                req.get("node_id") == "N_human_merge"
                and isinstance(req.get("request_id"), str)
                and bool(req["request_id"].strip())
                and isinstance(req.get("materials"), list)
                and bool(req["materials"]),
                f"{task_id} pending 请求字段异常：{req!r}",
            )
        events = _events(run_dir)
        for task_id in ("T1.1", "T2.1"):
            _require_event(
                events,
                "human_node_waiting",
                task_id=task_id,
                node_id="N_human_merge",
                request_id=by_task[task_id]["request_id"],
            )
        _assert(
            any(call[0] == "T1.1" for call in coder.calls)
            and any(call[0] == "T2.1" for call in coder.calls),
            f"先等待的 T1.1 不应阻塞 T2.1 派发：coder calls={coder.calls!r}",
        )
        manifest = _load_json(run_dir / "manifest.json")
        _assert(not manifest.get("sealed_at"), f"并发等待时 manifest 不应封存：{manifest!r}")
        project = run_dir / "project"
        _assert(not _main_has_path(project, "src/app.py"), "等待时 T1.1 不应已合并")
        _assert(not _main_has_path(project, "src/lib.py"), "等待时 T2.1 不应已合并")
        _assert(_changelog_empty(run_dir), "并发等待时 changelog 应不存在或为空")

        # 先批准 T1.1：T2.1 仍等待，run 仍 waiting_human。
        approve_t1 = "0001-approve-t1.json"
        approve_t1_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "approve T1.1 only",
            "role": "operator",
        }
        _place_json(run_dir, approve_t1, approve_t1_payload)
        _wait_done(run_dir, approve_t1)
        after_t1 = _wait_state(
            run_dir,
            lambda state: (
                (_task_map(state).get("T1.1") or {}).get("status") == "DONE"
                and (_task_map(state).get("T2.1") or {}).get("status") == "WAITING_HUMAN"
                and state.get("status") == "waiting_human"
            ),
            25,
            "批准 T1.1 后 T2.1 应仍 WAITING_HUMAN 且 run 仍 waiting_human",
        )
        _assert(
            len(_pending_requests(after_t1)) == 1
            and _pending_requests(after_t1)[0].get("task_id") == "T2.1",
            f"批准 T1.1 后仅 T2.1 应继续 pending：{_requests(after_t1)!r}",
        )
        _assert(
            _main_has_path(project, "src/app.py") and not _main_has_path(project, "src/lib.py"),
            "批准 T1.1 后仅 src/app.py 应合入 main，T2.1 不应合入",
        )
        entries_after_t1 = _changelog_entries(run_dir)
        _assert(
            len(entries_after_t1) == 1 and entries_after_t1[0].get("task_id") == "T1.1",
            f"仅批准 T1.1 时 changelog 应恰有 1 行 T1.1：{entries_after_t1!r}",
        )
        events_after_t1 = _events(run_dir)
        _require_event(
            events_after_t1,
            "human_node_resolved",
            task_id="T1.1",
            action="approve",
            role="operator",
        )
        _assert(
            not _matching_events(events_after_t1, "human_node_resolved", task_id="T2.1"),
            "未裁决 T2.1 前不应出现 T2.1 的 human_node_resolved",
        )
        manifest = _load_json(run_dir / "manifest.json")
        _assert(not manifest.get("sealed_at"), f"仅批准 T1.1 时 manifest 不应封存：{manifest!r}")
        _assert(resident.thread.is_alive(), "仅批准 T1.1 后常驻线程不应退出")

        # 再 supplement T2.1：全部完成并封存。
        supplement_t2 = "0002-supplement-t2.json"
        supplement_t2_payload = {
            "type": "resolve-human",
            "task_id": "T2.1",
            "node_id": "N_human_merge",
            "action": "supplement",
            "reason": "supplement T2.1",
            "role": "reviewer",
            "input": "补充说明2",
        }
        _place_json(run_dir, supplement_t2, supplement_t2_payload)
        _wait_done(run_dir, supplement_t2)
        returned = resident.join(45)
        _assert(returned.resolve() == run_dir.resolve(), "并发场景常驻返回 run_dir 不匹配")
        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        tasks = _task_map(final_state)
        _assert(
            final_state.get("status") == "completed",
            f"并发任务全部解决后 run 应 completed：{final_state.get('status')!r}\n{_snapshot(run_dir)}",
        )
        _assert(
            (tasks.get("T1.1") or {}).get("status") == "DONE"
            and (tasks.get("T2.1") or {}).get("status") == "DONE",
            f"并发任务应均 DONE：{tasks!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"并发 run 未封存：{final_manifest!r}",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            len(entries) == 2, f"并发 run changelog 应有 2 行，实际 {len(entries)}：{entries!r}"
        )
        events = _events(run_dir)
        merge_shas: dict[str, str] = {}
        for task_id, rel_path, marker in (
            ("T1.1", "src/app.py", "app-146b"),
            ("T2.1", "src/lib.py", "lib-146b"),
        ):
            task_merges = _matching_events(events, "merge_completed", task_id=task_id)
            _assert(
                len(task_merges) == 1,
                f"并发 run 中 {task_id} 应恰有 1 个 merge_completed：{task_merges!r}",
            )
            sha = str(task_merges[0].get("commit") or "")
            _assert_merge_commit(project, sha, rel_path, marker)
            merge_shas[task_id] = sha
            _assert(_main_has_path(project, rel_path), f"最终 main 应包含 {rel_path}")
            _assert(
                any(
                    entry.get("task_id") == task_id and entry.get("commit") == sha
                    for entry in entries
                ),
                f"changelog 缺少 {task_id} 且 commit 与其 merge 一致的条目：{entries!r}",
            )
        _assert(
            merge_shas["T1.1"] != merge_shas["T2.1"],
            f"两个任务的 merge commit 不应相同：{merge_shas!r}",
        )
        _require_event(
            events,
            "human_node_resolved",
            task_id="T2.1",
            action="supplement",
            role="reviewer",
            input="补充说明2",
        )
        final_requests = {str(item.get("task_id")): item for item in _requests(final_state)}
        _assert(
            final_requests["T1.1"].get("status") == "approved"
            and final_requests["T1.1"].get("role") == "operator",
            f"最终 T1.1 请求应 approved/operator：{final_requests.get('T1.1')!r}",
        )
        _assert(
            final_requests["T2.1"].get("status") != "waiting"
            and final_requests["T2.1"].get("input") == "补充说明2",
            f"最终 T2.1 请求未记录 supplement input：{final_requests.get('T2.1')!r}",
        )
        pending_files = sorted(
            item.name for item in (run_dir / "control").glob("*.json") if item.is_file()
        )
        _assert(not pending_files, f"并发 run 结束时 control/ 仍有滞留命令：{pending_files!r}")
    finally:
        _shutdown(resident, run_dir)


def check_action_not_allowed(root: Path) -> None:
    work = root / "action-not-allowed"
    config_path = _write_human_toml(work, actions=("approve", "reject"))
    config = _load_human_config(config_path)
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    resident = _Resident(orchestrator, "146b action not allowed")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "waiting_human"
                and (_task_map(state).get("T1.1") or {}).get("status") == "WAITING_HUMAN"
                and len(_pending_requests(state)) == 1
            ),
            25,
            "action-not-allowed 场景未停在 waiting_human",
        )
        req = _pending_requests(waiting)[0]
        _assert(
            req.get("actions") == ["approve", "reject"],
            f"节点 actions 应冻结为配置值 ['approve','reject']：{req.get('actions')!r}",
        )
        bad_name = "0001-supplement-disallowed.json"
        bad_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "supplement",
            "reason": "supplement not configured",
            "role": "operator",
            "input": "input",
        }
        _place_json(run_dir, bad_name, bad_payload)
        _wait_rejected(run_dir, bad_name, "ACTION_NOT_ALLOWED")
        after = _load_json(run_dir / "state.json")
        _assert(
            after.get("status") == "waiting_human"
            and (_task_map(after).get("T1.1") or {}).get("status") == "WAITING_HUMAN",
            f"ACTION_NOT_ALLOWED 后状态不应改变\n{_snapshot(run_dir)}",
        )
        _assert(
            not _matching_events(_events(run_dir), "human_node_resolved"),
            "ACTION_NOT_ALLOWED 不应产生 human_node_resolved",
        )
        ok_name = "0002-approve.json"
        ok_payload = {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "approve after disallowed supplement",
            "role": "operator",
        }
        _place_json(run_dir, ok_name, ok_payload)
        _wait_done(run_dir, ok_name)
        resident.join(45)
        final_state = _load_json(run_dir / "state.json")
        final_manifest = _load_json(run_dir / "manifest.json")
        _assert(
            final_state.get("status") == "completed" and bool(final_manifest.get("sealed_at")),
            f"ACTION_NOT_ALLOWED 后合法 approve 仍应完成封存\n{_snapshot(run_dir)}",
        )
    finally:
        _shutdown(resident, run_dir)


def check_default_template_unchanged(root: Path) -> None:
    work = root / "default-template"
    work.mkdir(parents=True, exist_ok=True)
    try:
        config = load_config(work / "missing-se.toml")
    except Exception as exc:
        raise AssertionError(f"默认配置加载失败：{type(exc).__name__}: {exc}") from exc
    human = getattr(config, "human", None)
    _assert(
        human is None or getattr(human, "enabled", False) is False,
        f"默认无 [human] 配置时 human.enabled 应为 false：{human!r}",
    )
    coder = _Coder()
    orchestrator = _make_orchestrator(work, config, coder)
    try:
        run_dir = orchestrator.run_to_completion("146b default template", wait_for_control=False)
    except Exception as exc:
        raise AssertionError(
            f"默认无 [human] 模板下单任务 run 异常：{type(exc).__name__}: {exc}"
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
    _assert(
        not state.get("human"),
        f"默认模板 run 不应出现 state.human：{state.get('human')!r}",
    )
    _assert(
        state.get("status") != "waiting_human"
        and not any(
            isinstance(item, Mapping) and item.get("status") == "WAITING_HUMAN"
            for item in state.get("tasks") or []
        ),
        "默认模板 run state 不应出现 waiting_human/WAITING_HUMAN 状态",
    )
    events = _events(run_dir)
    _assert(
        not _matching_events(events, "human_node_waiting")
        and not _matching_events(events, "human_node_resolved"),
        "默认模板 run 不应出现 human 节点事件",
    )
    entries = _changelog_entries(run_dir)
    _assert(len(entries) == 1, f"默认模板 run changelog 应为 1 行：{entries!r}")
    _assert(_main_has_path(run_dir / "project", "src/app.py"), "默认模板 run 应合入 src/app.py")
    merges = _matching_events(events, "merge_completed", task_id="T1.1")
    _assert(bool(merges), "默认模板 run 缺少 merge_completed")
    _assert_merge_commit(
        run_dir / "project", str(merges[0].get("commit") or ""), "src/app.py", "app-146b"
    )


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="verify-146b-"))
    try:
        checks = (
            ("非驻留等待", check_nonresident_wait),
            ("approve 与拒绝语义", check_approve_flow),
            ("reject 终态", check_reject_flow),
            ("supplement 继续", check_supplement_flow),
            ("并发 human 节点", check_concurrent_flow),
            ("ACTION_NOT_ALLOWED", check_action_not_allowed),
            ("默认模板不变", check_default_template_unchanged),
        )
        for label, check in checks:
            try:
                check(root)
            except AssertionError as exc:
                raise AssertionError(f"[{label}] {exc}") from exc
        print(
            "OK #146b human 节点等待、resolve-human approve/reject/supplement、"
            "拒绝语义、并发与默认模板验收通过",
            flush=True,
        )
        return 0
    finally:
        _force_rmtree(root)


if __name__ == "__main__":
    raise SystemExit(main())
