#!/usr/bin/env python3
"""#146c 验收：规划文档 playbook 的 human 节点挂点。

独立 verify-author 编写（D-098），离线、确定性、可重复；只经包根公开 API
（``se.config.load_config``、``se.orchestrator.Orchestrator``、
``se.runtime.PlanningExecutor``）驱动真实 run，不 import 内部模块，不依赖
网络 / 模型 / 真实 claude。

覆盖 acceptance：
1. 启用 [human] 且 playbooks=["doc-design.v1"] 后，P-DESIGN 在产出文档并通过
   C 校验后停在 human 节点（节点 N_human_design）：任务 WAITING_HUMAN、run
   waiting_human、state.human.requests 有完整 pending 请求、events 有
   human_node_waiting；独立分支 P-TEST 可继续运行至 DONE，下游 P-TASK 未
   DONE；无 worktree / merge / changelog。
2. approve：命令进 control/done/、事件 human_node_resolved(action=approve)
   记 role/reason、请求变 approved、P-DESIGN DONE、P-TASK 解锁继续、run
   completed 且 manifest.sealed_at 非空；文档流程无 --no-ff merge、无
   changelog 新行。
3. reject：P-DESIGN FAILED、P-TASK BLOCKED、run failed 封存、events 有
   run_failed(phase=human_reject)、命令进 done/、无 merge/changelog。
4. supplement 带 input：事件与状态保留 input，流程继续至 completed 封存。
5. 并发 doc-design.v1 + doc-test.v1：P-DESIGN/P-TEST 同时等待，按各自请求
   独立裁决；先 approve P-DESIGN 后 P-TEST 仍 WAITING_HUMAN 且 run 仍
   waiting_human，再 supplement P-TEST 后两者与 P-TASK 均 DONE、run
   completed 封存。
6. 默认无 [human] 配置（executor=None）的规划流程正常 completed 封存，
   无 human 请求 / waiting_human / human_node_* 事件，图无 human 节点。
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

_DESIGN_TASK = "P-DESIGN"
_DESIGN_NODE = "N_human_design"
_TEST_TASK = "P-TEST"
_TEST_NODE = "N_human_test"
_DOWNSTREAM_TASK = "P-TASK"
_PLANNING_TASKS = (
    "P-DISCUSSION",
    "P-GOAL",
    "P-PROPOSAL",
    "P-EVALUATION",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
)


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
    try:
        events = _events(run_dir)
        recent_events = [str(item.get("event")) for item in events[-6:]]
    except AssertionError:
        recent_events = []
    return (
        f"STATE status={state.get('status')!r} tasks={tasks!r} "
        f"human.requests={requests!r} manifest.sealed_at={manifest.get('sealed_at')!r} "
        f"control={listing!r} recent_events={recent_events!r}"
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


def _write_human_toml(work: Path, playbooks: list[str]) -> Path:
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
                f"playbooks = {json.dumps(playbooks)}",
                "timeout_s = 3600",
                'allowed_roles = ["operator", "reviewer"]',
                'actions = ["approve", "reject", "supplement"]',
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
            f"[human] 配置加载失败（#146c 所需配置能力尚未实现或未接入）："
            f"{type(exc).__name__}: {exc}"
        ) from exc
    human = getattr(config, "human", None)
    _assert(
        human is not None and getattr(human, "enabled", None) is True,
        f"load_config 未产出 enabled=true 的 [human] 配置：{human!r}",
    )
    return config


def _make_orchestrator(work: Path, config: Any) -> Orchestrator:
    try:
        return Orchestrator(
            work / "runs",
            config=config,
            versions={"se": "verify-146c"},
            executor=None,
            direct_executor=PlanningExecutor(),
            probe=lambda ticket, run_dir: 0,
            doc_verify=PlanningExecutor.verify,
        )
    except TypeError as exc:
        raise AssertionError(
            f"Orchestrator 不接受公开入口参数（#146c 能力尚未实现或签名不符）："
            f"{type(exc).__name__}: {exc}"
        ) from exc


class _Resident:
    """Run ``run_to_completion(..., wait_for_control=True)`` on a background thread."""

    def __init__(self, orchestrator: Orchestrator, idea: str) -> None:
        self.orchestrator = orchestrator
        self.idea = idea
        self.result: dict[str, Any] = {}
        self.thread = threading.Thread(target=self._drive, name=f"verify-146c-{idea}", daemon=True)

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
        _assert(
            isinstance(run_dir, Path),
            f"run_to_completion 未返回 run_dir：{run_dir!r}",
        )
        return run_dir


def _shutdown(resident: _Resident | None, run_dir: Path | None) -> None:
    """Best-effort cleanup for a resident run when a scenario fails midway."""
    if resident is None or not resident.thread.is_alive():
        return
    for attempt in range(20):
        if not resident.thread.is_alive():
            return
        if run_dir is not None and run_dir.is_dir():
            try:
                state = _json_or_none(run_dir / "state.json") or {}
                if state.get("status") == "waiting_human":
                    pending = _pending_requests(state)
                    if not pending:
                        pending = [
                            {
                                "task_id": task.get("id"),
                                "node_id": _DESIGN_NODE,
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
                                "node_id": req.get("node_id") or _DESIGN_NODE,
                                "action": "reject",
                                "reason": "verify abort",
                                "role": role,
                            },
                        )
            except Exception:
                pass
        resident.thread.join(0.2)


def _validate_pending_request(
    req: Mapping[str, Any], expected_task_id: str, expected_node_id: str
) -> None:
    _assert(
        isinstance(req.get("request_id"), str) and bool(req["request_id"].strip()),
        f"pending 请求缺少 request_id：{req!r}",
    )
    _assert(
        req.get("task_id") == expected_task_id,
        f"pending 请求 task_id 应为 {expected_task_id}：{req!r}",
    )
    _assert(
        req.get("node_id") == expected_node_id,
        f"pending 请求 node_id 应为 {expected_node_id}：{req!r}",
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
        req.get("status") == "waiting",
        f"pending 请求 status 应为 waiting：{req!r}",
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
        kinds == {"diff", "design_section", "review"},
        f"materials 型别列表应与配置材料一致（diff/design_section/review），实际：{kinds!r}",
    )


def _assert_no_git_deliverables(run_dir: Path, work: Path) -> None:
    """Planning document flows must not create worktrees, merges or changelog rows."""
    project = run_dir / "project"
    _assert(project.is_dir(), f"run 缺少 project 目录：{project}")
    state = _load_json(run_dir / "state.json")
    for ticket in state.get("tickets") or []:
        if not isinstance(ticket, Mapping):
            continue
        worktree = ticket.get("worktree")
        _assert(
            not worktree,
            f"规划文档流程不应创建 worktree，ticket={ticket.get('id')!r} worktree={worktree!r}",
        )
    worktrees_root = work / ".se" / "worktrees"
    if worktrees_root.is_dir():
        leftovers = [item.name for item in worktrees_root.iterdir()]
        _assert(
            not leftovers,
            f"规划文档流程不应有 worktree 目录，实际残留：{leftovers!r}",
        )
    if (project / ".git").exists():
        _assert(
            not _main_merges(project),
            f"规划文档流程不应产生 --no-ff merge 提交：{_main_merges(project)!r}",
        )
        _assert(
            not _main_has_path(project, "src/app.py"),
            "规划文档流程不应把编码产物 src/app.py 合入 project/main",
        )
    else:
        _assert(
            not (project / "src" / "app.py").exists(),
            "规划文档流程不应写入 project/src/app.py",
        )
    _assert(
        _changelog_empty(run_dir),
        f"规划文档流程 changelog.ndjson 应无新增行：{_changelog_entries(run_dir)!r}",
    )
    events = _events(run_dir)
    _assert(
        not _matching_events(events, "merge_completed"),
        f"规划文档流程不应产生 merge_completed 事件："
        f"{_matching_events(events, 'merge_completed')!r}",
    )
    _assert(
        not _matching_events(events, "changelog_appended"),
        f"规划文档流程不应产生 changelog_appended 事件："
        f"{_matching_events(events, 'changelog_appended')!r}",
    )


def _wait_design_human_wait(work: Path, run_dir: Path, timeout: float = 30) -> dict[str, Any]:
    return _wait_state(
        run_dir,
        lambda state: (
            state.get("status") == "waiting_human"
            and (_task_map(state).get(_DESIGN_TASK) or {}).get("status") == "WAITING_HUMAN"
            and len(_pending_requests(state)) == 1
            and _pending_requests(state)[0].get("task_id") == _DESIGN_TASK
        ),
        timeout,
        f"P-DESIGN 经文档产出与 C 校验后未停在 waiting_human（work={work}）",
    )


def _check_waiting_snapshot(
    run_dir: Path, work: Path, waiting: Mapping[str, Any]
) -> tuple[dict[str, Any], str]:
    req = _pending_requests(waiting)[0]
    _validate_pending_request(req, _DESIGN_TASK, _DESIGN_NODE)
    request_id = str(req["request_id"])
    events = _events(run_dir)
    _require_event(
        events,
        "human_node_waiting",
        task_id=_DESIGN_TASK,
        node_id=_DESIGN_NODE,
        request_id=request_id,
    )
    _assert(
        not _matching_events(events, "human_node_resolved"),
        f"尚未裁决前不应出现 human_node_resolved：{events[-5:]!r}",
    )
    tasks = _task_map(waiting)
    _assert(
        (tasks.get(_TEST_TASK) or {}).get("status") == "DONE",
        f"独立规划分支 P-TEST 应可继续运行至 DONE：{tasks.get(_TEST_TASK)!r}\n{_snapshot(run_dir)}",
    )
    p_task_status = (tasks.get(_DOWNSTREAM_TASK) or {}).get("status")
    _assert(
        p_task_status in {"BLOCKED", "TODO"} and p_task_status != "DONE",
        f"等待 P-DESIGN 时下游 P-TASK 应为 BLOCKED/TODO 且未 DONE：{p_task_status!r}",
    )
    design_doc = run_dir / "artifacts" / "design.md"
    _assert(
        design_doc.is_file() and bool(design_doc.read_text(encoding="utf-8").strip()),
        f"P-DESIGN 停止等待前应已产出 design.md：{design_doc}",
    )
    manifest = _load_json(run_dir / "manifest.json")
    _assert(
        not manifest.get("sealed_at"),
        f"等待人工时 manifest.sealed_at 应为空：{manifest.get('sealed_at')!r}",
    )
    _assert_no_git_deliverables(run_dir, work)
    return req, request_id


def _find_request(state: Mapping[str, Any], request_id: str) -> dict[str, Any]:
    matched = [item for item in _requests(state) if item.get("request_id") == request_id]
    _assert(
        len(matched) == 1,
        f"state.human.requests 应保留唯一同 request_id={request_id!r} 的请求：{_requests(state)!r}",
    )
    return matched[0]


def _assert_completed_and_sealed(run_dir: Path, state: Mapping[str, Any]) -> None:
    _assert(
        state.get("status") == "completed",
        f"run 应为 completed，实际 {state.get('status')!r}\n{_snapshot(run_dir)}",
    )
    manifest = _load_json(run_dir / "manifest.json")
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"manifest.sealed_at 应非空：{sealed_at!r}",
    )
    _require_event(_events(run_dir), "run_completed")


def _assert_planning_done(state: Mapping[str, Any], *, include_test: bool = True) -> None:
    tasks = _task_map(state)
    expected = [_DESIGN_TASK, _DOWNSTREAM_TASK]
    if include_test:
        expected.append(_TEST_TASK)
    for task_id in expected:
        status = (tasks.get(task_id) or {}).get("status")
        _assert(
            status == "DONE",
            f"{task_id} 应为 DONE，实际 {status!r}",
        )


def check_approve_flow(root: Path) -> None:
    work = root / "approve"
    config = _load_human_config(_write_human_toml(work, ["doc-design.v1"]))
    orchestrator = _make_orchestrator(work, config)
    resident = _Resident(orchestrator, "146c approve")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_design_human_wait(work, run_dir)
        req, request_id = _check_waiting_snapshot(run_dir, work, waiting)
        reason = "design approved by verify-146c"
        name = "0001-approve-design.json"
        payload = {
            "type": "resolve-human",
            "task_id": _DESIGN_TASK,
            "node_id": _DESIGN_NODE,
            "action": "approve",
            "reason": reason,
            "role": "operator",
        }
        _place_json(run_dir, name, payload)
        done = _wait_done(run_dir, name)
        _assert(done == payload, f"done/{name} 内容被改写：{done!r}")
        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"常驻 run_to_completion 返回的 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )

        final_state = _load_json(run_dir / "state.json")
        _assert_completed_and_sealed(run_dir, final_state)
        _assert_planning_done(final_state)
        final_tasks = _task_map(final_state)
        _assert(
            (final_tasks.get("P-TASK") or {}).get("status") == "DONE",
            f"approve 后下游 P-TASK 应解锁继续至 DONE：{final_tasks.get('P-TASK')!r}",
        )
        request = _find_request(final_state, request_id)
        _assert(
            request.get("status") == "approved",
            f"approve 后请求 status 应为 approved：{request!r}",
        )
        _assert(
            request.get("role") == "operator" and request.get("reason") == reason,
            f"approve 后请求应记录 role/reason：{request!r}",
        )
        _assert(
            isinstance(request.get("decided_at"), str) and bool(request["decided_at"].strip()),
            f"approve 后请求应记录 decided_at：{request!r}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "human_node_resolved",
            task_id=_DESIGN_TASK,
            node_id=_DESIGN_NODE,
            request_id=request_id,
            action="approve",
            role="operator",
            reason=reason,
        )
        _assert(
            (run_dir / "control" / "done" / name).is_file(),
            f"approve 命令应在 control/done/：{name}",
        )
        _assert_no_git_deliverables(run_dir, work)
        pending_files = sorted(
            item.name for item in (run_dir / "control").glob("*.json") if item.is_file()
        )
        _assert(
            not pending_files,
            f"approve 结束后 control/ 仍滞留待处理命令：{pending_files!r}",
        )
    finally:
        _shutdown(resident, run_dir)


def check_reject_flow(root: Path) -> None:
    work = root / "reject"
    config = _load_human_config(_write_human_toml(work, ["doc-design.v1"]))
    orchestrator = _make_orchestrator(work, config)
    resident = _Resident(orchestrator, "146c reject")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_design_human_wait(work, run_dir)
        _req, request_id = _check_waiting_snapshot(run_dir, work, waiting)
        reason = "design rejected by verify-146c"
        name = "0001-reject-design.json"
        payload = {
            "type": "resolve-human",
            "task_id": _DESIGN_TASK,
            "node_id": _DESIGN_NODE,
            "action": "reject",
            "reason": reason,
            "role": "reviewer",
        }
        _place_json(run_dir, name, payload)
        done = _wait_done(run_dir, name)
        _assert(done == payload, f"done/{name} 内容被改写：{done!r}")
        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"reject 常驻返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )

        final_state = _load_json(run_dir / "state.json")
        manifest = _load_json(run_dir / "manifest.json")
        tasks = _task_map(final_state)
        _assert(
            final_state.get("status") == "failed",
            f"reject 后 run 应 failed，实际 {final_state.get('status')!r}\n{_snapshot(run_dir)}",
        )
        _assert(
            (tasks.get(_DESIGN_TASK) or {}).get("status") == "FAILED",
            f"reject 后 P-DESIGN 应 FAILED：{tasks.get(_DESIGN_TASK)!r}",
        )
        _assert(
            (tasks.get(_DOWNSTREAM_TASK) or {}).get("status") == "BLOCKED",
            f"reject 后下游 P-TASK 应 BLOCKED：{tasks.get(_DOWNSTREAM_TASK)!r}",
        )
        sealed_at = manifest.get("sealed_at")
        _assert(
            isinstance(sealed_at, str) and bool(sealed_at.strip()),
            f"reject 后 manifest.sealed_at 应非空：{sealed_at!r}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "human_node_resolved",
            task_id=_DESIGN_TASK,
            node_id=_DESIGN_NODE,
            request_id=request_id,
            action="reject",
            role="reviewer",
            reason=reason,
        )
        failed = _require_event(events, "run_failed", phase="human_reject")
        _assert(
            isinstance(failed.get("reason"), str) and bool(failed["reason"].strip()),
            f"run_failed.reason 为空：{failed!r}",
        )
        request = _find_request(final_state, request_id)
        _assert(
            request.get("status") != "waiting" and request.get("status") == "rejected",
            f"reject 后请求应变为 rejected：{request!r}",
        )
        _assert(
            (run_dir / "control" / "done" / name).is_file(),
            f"reject 命令应在 control/done/：{name}",
        )
        _assert_no_git_deliverables(run_dir, work)
    finally:
        _shutdown(resident, run_dir)


def check_supplement_flow(root: Path) -> None:
    work = root / "supplement"
    config = _load_human_config(_write_human_toml(work, ["doc-design.v1"]))
    orchestrator = _make_orchestrator(work, config)
    resident = _Resident(orchestrator, "146c supplement")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_design_human_wait(work, run_dir)
        _req, request_id = _check_waiting_snapshot(run_dir, work, waiting)
        supplement_text = "补充：设计需增加错误码章节"
        reason = "need design supplement"
        name = "0001-supplement-design.json"
        payload = {
            "type": "resolve-human",
            "task_id": _DESIGN_TASK,
            "node_id": _DESIGN_NODE,
            "action": "supplement",
            "reason": reason,
            "role": "reviewer",
            "input": supplement_text,
        }
        _place_json(run_dir, name, payload)
        done = _wait_done(run_dir, name)
        _assert(done == payload, f"done/{name} 内容被改写：{done!r}")
        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"supplement 常驻返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )

        final_state = _load_json(run_dir / "state.json")
        _assert_completed_and_sealed(run_dir, final_state)
        _assert_planning_done(final_state)
        request = _find_request(final_state, request_id)
        _assert(
            request.get("status") != "waiting",
            f"supplement 后请求不应仍为 waiting：{request!r}",
        )
        _assert(
            request.get("action") == "supplement" and request.get("status") == "supplemented",
            f"supplement 后请求应记录 action=supplement / status=supplemented：{request!r}",
        )
        _assert(
            request.get("input") == supplement_text,
            f"state 请求未保留 supplement input：{request!r}",
        )
        events = _events(run_dir)
        resolved = _require_event(
            events,
            "human_node_resolved",
            task_id=_DESIGN_TASK,
            node_id=_DESIGN_NODE,
            request_id=request_id,
            action="supplement",
            role="reviewer",
            reason=reason,
            input=supplement_text,
        )
        _assert(
            resolved.get("input") == supplement_text,
            f"human_node_resolved.input 不符：{resolved!r}",
        )
        _assert(
            supplement_text in json.dumps(final_state, ensure_ascii=False),
            "state.json 未保留 supplement input",
        )
        _assert(
            (run_dir / "control" / "done" / name).is_file(),
            f"supplement 命令应在 control/done/：{name}",
        )
        _assert_no_git_deliverables(run_dir, work)
    finally:
        _shutdown(resident, run_dir)


def check_concurrent_flow(root: Path) -> None:
    work = root / "concurrent"
    config = _load_human_config(_write_human_toml(work, ["doc-design.v1", "doc-test.v1"]))
    orchestrator = _make_orchestrator(work, config)
    resident = _Resident(orchestrator, "146c concurrent")
    run_dir: Path | None = None
    resident.start()
    try:
        run_dir = resident.wait_run_dir(work)
        waiting = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "waiting_human"
                and (_task_map(state).get(_DESIGN_TASK) or {}).get("status") == "WAITING_HUMAN"
                and (_task_map(state).get(_TEST_TASK) or {}).get("status") == "WAITING_HUMAN"
                and len(_pending_requests(state)) == 2
            ),
            35,
            "P-DESIGN 与 P-TEST 两个独立规划任务未同时停在 waiting_human",
        )
        pending = _pending_requests(waiting)
        by_task = {str(req.get("task_id")): req for req in pending}
        _assert(
            set(by_task) == {_DESIGN_TASK, _TEST_TASK},
            f"pending 请求 task_id 集合异常：{sorted(by_task)!r}",
        )
        _validate_pending_request(by_task[_DESIGN_TASK], _DESIGN_TASK, _DESIGN_NODE)
        _validate_pending_request(by_task[_TEST_TASK], _TEST_TASK, _TEST_NODE)
        events = _events(run_dir)
        for task_id, node_id in (
            (_DESIGN_TASK, _DESIGN_NODE),
            (_TEST_TASK, _TEST_NODE),
        ):
            _require_event(
                events,
                "human_node_waiting",
                task_id=task_id,
                node_id=node_id,
                request_id=by_task[task_id]["request_id"],
            )
        tasks = _task_map(waiting)
        p_task_status = (tasks.get(_DOWNSTREAM_TASK) or {}).get("status")
        _assert(
            p_task_status in {"BLOCKED", "TODO"} and p_task_status != "DONE",
            f"并发等待时下游 P-TASK 应为 BLOCKED/TODO 且未 DONE：{p_task_status!r}",
        )
        manifest = _load_json(run_dir / "manifest.json")
        _assert(
            not manifest.get("sealed_at"),
            f"并发等待时 manifest 不应封存：{manifest.get('sealed_at')!r}",
        )
        _assert_no_git_deliverables(run_dir, work)

        approve_name = "0001-approve-design.json"
        approve_payload = {
            "type": "resolve-human",
            "task_id": _DESIGN_TASK,
            "node_id": _DESIGN_NODE,
            "action": "approve",
            "reason": "approve design only",
            "role": "operator",
        }
        _place_json(run_dir, approve_name, approve_payload)
        _wait_done(run_dir, approve_name)
        after_design = _wait_state(
            run_dir,
            lambda state: (
                (_task_map(state).get(_DESIGN_TASK) or {}).get("status") == "DONE"
                and (_task_map(state).get(_TEST_TASK) or {}).get("status") == "WAITING_HUMAN"
                and state.get("status") == "waiting_human"
            ),
            25,
            "先 approve P-DESIGN 后 P-TEST 应仍 WAITING_HUMAN 且 run 仍 waiting_human",
        )
        pending_after = _pending_requests(after_design)
        _assert(
            len(pending_after) == 1
            and pending_after[0].get("task_id") == _TEST_TASK
            and pending_after[0].get("node_id") == _TEST_NODE,
            f"approve P-DESIGN 后应只剩 P-TEST 请求 pending：{_requests(after_design)!r}",
        )
        _assert(
            (run_dir / "control" / "done" / approve_name).is_file(),
            f"approve P-DESIGN 命令应在 control/done/：{approve_name}",
        )
        _assert(
            resident.thread.is_alive(),
            "仅裁决 P-DESIGN 后常驻线程不应退出（P-TEST 仍在等待）",
        )
        manifest = _load_json(run_dir / "manifest.json")
        _assert(
            not manifest.get("sealed_at"),
            f"仅批准 P-DESIGN 时 manifest 不应封存：{manifest.get('sealed_at')!r}",
        )
        _assert(
            (tasks.get(_DOWNSTREAM_TASK) or {}).get("status") != "DONE"
            and (_task_map(after_design).get(_DOWNSTREAM_TASK) or {}).get("status") != "DONE",
            f"仅批准 P-DESIGN 时 P-TASK 不应 DONE："
            f"{_task_map(after_design).get(_DOWNSTREAM_TASK)!r}",
        )
        resolved_design = _require_event(
            _events(run_dir),
            "human_node_resolved",
            task_id=_DESIGN_TASK,
            node_id=_DESIGN_NODE,
            request_id=by_task[_DESIGN_TASK]["request_id"],
            action="approve",
            role="operator",
            reason="approve design only",
        )
        _assert(
            isinstance(resolved_design.get("reason"), str)
            and bool(resolved_design["reason"].strip()),
            f"human_node_resolved.reason 为空：{resolved_design!r}",
        )

        supplement_text = "补充：test.md 用例需覆盖边界"
        supplement_name = "0002-supplement-test.json"
        supplement_payload = {
            "type": "resolve-human",
            "task_id": _TEST_TASK,
            "node_id": _TEST_NODE,
            "action": "supplement",
            "reason": "supplement test only",
            "role": "reviewer",
            "input": supplement_text,
        }
        _place_json(run_dir, supplement_name, supplement_payload)
        done = _wait_done(run_dir, supplement_name)
        _assert(
            done == supplement_payload,
            f"done/{supplement_name} 内容被改写：{done!r}",
        )
        returned = resident.join(45)
        _assert(
            returned.resolve() == run_dir.resolve(),
            f"并发场景常驻返回 run_dir 不匹配：{returned!r} != {run_dir!r}",
        )
        final_state = _load_json(run_dir / "state.json")
        _assert_completed_and_sealed(run_dir, final_state)
        _assert_planning_done(final_state)
        events = _events(run_dir)
        _require_event(
            events,
            "human_node_resolved",
            task_id=_TEST_TASK,
            node_id=_TEST_NODE,
            request_id=by_task[_TEST_TASK]["request_id"],
            action="supplement",
            role="reviewer",
            reason="supplement test only",
            input=supplement_text,
        )
        design_request = _find_request(final_state, str(by_task[_DESIGN_TASK]["request_id"]))
        test_request = _find_request(final_state, str(by_task[_TEST_TASK]["request_id"]))
        _assert(
            design_request.get("status") == "approved" and design_request.get("role") == "operator",
            f"最终 P-DESIGN 请求应 approved/operator：{design_request!r}",
        )
        _assert(
            test_request.get("status") == "supplemented"
            and test_request.get("action") == "supplement"
            and test_request.get("input") == supplement_text,
            f"最终 P-TEST 请求应记录 supplement input：{test_request!r}",
        )
        _assert(
            (run_dir / "control" / "done" / supplement_name).is_file(),
            f"supplement P-TEST 命令应在 control/done/：{supplement_name}",
        )
        pending_files = sorted(
            item.name for item in (run_dir / "control").glob("*.json") if item.is_file()
        )
        _assert(
            not pending_files,
            f"并发 run 结束时 control/ 仍有滞留命令：{pending_files!r}",
        )
        _assert_no_git_deliverables(run_dir, work)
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
    orchestrator = _make_orchestrator(work, config)
    try:
        run_dir = orchestrator.run_to_completion("146c default template", wait_for_control=False)
    except AssertionError:
        raise
    except Exception as exc:
        raise AssertionError(
            f"默认无 [human] 模板下规划 flow 异常：{type(exc).__name__}: {exc}"
        ) from exc
    state = _load_json(run_dir / "state.json")
    manifest = _load_json(run_dir / "manifest.json")
    _assert_completed_and_sealed(run_dir, state)
    _assert(
        isinstance(manifest.get("sealed_at"), str) and bool(manifest["sealed_at"].strip()),
        f"默认模板 run 应封存 manifest：{manifest!r}",
    )
    tasks = _task_map(state)
    for task_id in _PLANNING_TASKS:
        _assert(
            (tasks.get(task_id) or {}).get("status") == "DONE",
            f"默认模板 {task_id} 应 DONE：{tasks.get(task_id)!r}",
        )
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
        not any(str(event.get("event", "")).startswith("human_node_") for event in events),
        f"默认模板 run 不应出现 human_node_* 事件：{[event.get('event') for event in events]!r}",
    )
    graph = _load_json(run_dir / "graph.json")
    workflow = graph.get("workflow")
    _assert(
        isinstance(workflow, Mapping),
        f"graph.json 缺少 workflow 对象：{graph!r}",
    )
    _assert(
        not any(
            node.get("type") == "human"
            for node in workflow.get("nodes") or []
            if isinstance(node, Mapping)
        ),
        "默认模板（无 [human]）图不应含 type=human 节点",
    )
    _assert_no_git_deliverables(run_dir, work)


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="verify-146c-"))
    try:
        checks = (
            ("approve 文档 human 节点", check_approve_flow),
            ("reject 文档 human 节点", check_reject_flow),
            ("supplement 继续", check_supplement_flow),
            ("并发 doc-design/doc-test", check_concurrent_flow),
            ("默认模板不变", check_default_template_unchanged),
        )
        for label, check in checks:
            try:
                check(root)
            except AssertionError as exc:
                raise AssertionError(f"[{label}] {exc}") from exc
            except Exception as exc:
                raise AssertionError(f"[{label}] 未预期异常：{type(exc).__name__}: {exc}") from exc
        print(
            "OK #146c 规划文档 playbook human 节点挂点：approve/reject/supplement、"
            "并发独立裁决与默认模板不变验收通过",
            flush=True,
        )
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
