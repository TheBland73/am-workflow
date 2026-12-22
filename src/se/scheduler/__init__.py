"""全局多 run 调度域包（Issue #142, D-107, ADR-142）。"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATE_VERSION = 1
EXIT_OK, EXIT_TASK_FAILED, EXIT_USAGE = 0, 1, 2
EXIT_BUDGET_PAUSED, EXIT_BUDGET_TERMINATED, EXIT_PAUSED = 3, 4, 5
_TERMINAL = frozenset({"done", "failed", "terminated"})
_ENDED = frozenset({"completed", "failed", "terminated"})


def _need(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class Budget:
    max_tokens: int | None = None
    max_cost: float | None = None
    max_duration_s: float | None = None
    max_attempts: int | None = None
    on_exceed: str = "pause"

    def __post_init__(self) -> None:
        _need(self.on_exceed in ("pause", "terminate"), f"预算策略非法：{self.on_exceed!r}")


@dataclasses.dataclass(frozen=True, slots=True)
class TaskSpec:
    task_id: str
    model: str = "default"
    kind: str = "coding"


@dataclasses.dataclass(frozen=True, slots=True)
class RunSpec:
    run_id: str
    tasks: tuple[TaskSpec, ...]
    priority: int = 0
    max_concurrency: int = 1
    budget: Budget | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tasks", tuple(self.tasks))
        _need(bool(self.tasks) and all(isinstance(t, TaskSpec) for t in self.tasks), "tasks 非法")
        ids = [t.task_id for t in self.tasks]
        _need(len(set(ids)) == len(ids), "重复 task_id")
        _need(
            type(self.max_concurrency) is int and self.max_concurrency >= 1, "max_concurrency 非法"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class SchedulerConfig:
    max_concurrency: int = 3
    model_limits: Mapping[str, int] = dataclasses.field(default_factory=dict)
    kind_limits: Mapping[str, int] = dataclasses.field(default_factory=dict)
    aging_steps: int = 3

    def __post_init__(self) -> None:
        _need(
            type(self.max_concurrency) is int and self.max_concurrency >= 1, "max_concurrency 非法"
        )
        _need(type(self.aging_steps) is int and self.aging_steps >= 1, "aging_steps 非法")


@dataclasses.dataclass(frozen=True, slots=True)
class ExecutionResult:
    status: str = "done"
    tokens: int = 0
    cost: float = 0.0
    duration_s: float = 0.0


@dataclasses.dataclass(frozen=True, slots=True)
class TaskExecution:
    run_id: str
    task_id: str
    model: str
    kind: str
    attempt: int


TaskExecutor = Callable[[TaskExecution], ExecutionResult]


def _zero() -> dict[str, Any]:
    return {"tokens": 0, "cost": 0.0, "duration_s": 0.0, "attempts": 0}


def _config_from(data: Any) -> SchedulerConfig:
    return SchedulerConfig(**data) if isinstance(data, Mapping) else SchedulerConfig()


def _budget_hit(
    budget: Mapping[str, Any] | None, usage: Mapping[str, Any], *, extra_attempt: bool
) -> tuple[str, int | float, int | float] | None:
    if budget is None:
        return None
    for field, key in (
        ("max_tokens", "tokens"),
        ("max_cost", "cost"),
        ("max_duration_s", "duration_s"),
    ):
        limit = budget.get(field)
        if limit is not None and usage[key] > limit:
            return key, usage[key], limit
    limit = budget.get("max_attempts")
    projected = int(usage["attempts"]) + (1 if extra_attempt else 0)
    return ("attempts", projected, limit) if limit is not None and projected > limit else None


def _attempts_hit(budget: Mapping[str, Any] | None, attempts: int) -> tuple[int, int] | None:
    limit = None if budget is None else budget.get("max_attempts")
    return (attempts + 1, int(limit)) if limit is not None and attempts + 1 > limit else None


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise


class Scheduler:
    """单机全局多 run 调度器；同一 ``state_dir`` 同一时刻只允许一个写者。"""

    def __init__(
        self,
        state_dir: str | os.PathLike[str] = ".se/scheduler",
        *,
        config: SchedulerConfig | None = None,
    ) -> None:
        self._dir = Path(state_dir)
        self._queue_path = self._dir / "queue.json"
        self._events_path = self._dir / "events.jsonl"
        self._lock = threading.RLock()
        self._dir.mkdir(parents=True, exist_ok=True)
        if self._queue_path.exists():
            raw = json.loads(self._queue_path.read_text(encoding="utf-8"))
            _need(isinstance(raw, dict) and raw.get("version") == STATE_VERSION, "状态文件非法")
            self._state: dict[str, Any] = raw
            self._config = config if config is not None else _config_from(raw.get("config"))
        else:
            self._config = config if config is not None else SchedulerConfig()
            self._state = {
                "version": STATE_VERSION,
                "seq": 0,
                "paused": False,
                "config": dataclasses.asdict(self._config),
                "runs": {},
                "run_order": [],
                "fair": {"tick": 0, "last_served": {}},
            }
        if config is not None:
            self._config = config
            self._state["config"] = dataclasses.asdict(config)
        recovered: list[tuple[str, str]] = []
        for run in self._state["runs"].values():
            for task in run["tasks"]:
                if task["status"] == "running":
                    task["status"] = "queued"
                    recovered.append((str(run["run_id"]), str(task["task_id"])))
            self._refresh(run)
        if recovered:
            self._save(
                "queue_recovered",
                count=len(recovered),
                tasks=[{"run_id": r, "task_id": t} for r, t in recovered],
            )
        else:
            _atomic_write_json(self._queue_path, self._state)

    def enqueue(self, run: RunSpec) -> None:
        with self._lock:
            _need(run.run_id not in self._state["runs"], f"run 已存在：{run.run_id}")
            tasks = [
                {**dataclasses.asdict(spec), "status": "queued", "attempts": 0, "usage": _zero()}
                for spec in run.tasks
            ]
            self._state["runs"][run.run_id] = {
                "run_id": run.run_id,
                "priority": run.priority,
                "max_concurrency": run.max_concurrency,
                "budget": dataclasses.asdict(run.budget) if run.budget is not None else None,
                "status": "queued",
                "termination_reason": None,
                "budget_exceeded": None,
                "usage": _zero(),
                "tasks": tasks,
            }
            self._state["run_order"].append(run.run_id)
            self._state["fair"]["last_served"][run.run_id] = 0
            _atomic_write_json(self._queue_path, self._state)

    def pause(self) -> None:
        with self._lock:
            self._state["paused"] = True
            _atomic_write_json(self._queue_path, self._state)

    def resume(self) -> None:
        with self._lock:
            self._state["paused"] = False
            for run in self._state["runs"].values():
                run["budget_exceeded"] = None
            _atomic_write_json(self._queue_path, self._state)

    def dispatch(self, max_tasks: int | None = None) -> tuple[TaskExecution, ...]:
        with self._lock:
            if self._state["paused"]:
                return ()
            active = sum(
                1
                for run in self._state["runs"].values()
                for task in run["tasks"]
                if task["status"] == "running"
            )
            capacity = self._config.max_concurrency - active
            if max_tasks is not None:
                capacity = min(capacity, max_tasks)
            out: list[TaskExecution] = []
            for _ in range(max(0, capacity)):
                chosen = self._next()
                if chosen is None:
                    break
                out.append(self._start(*chosen))
            return tuple(out)

    def complete(self, run_id: str, task_id: str, result: ExecutionResult) -> None:
        with self._lock:
            run = self._state["runs"][run_id]
            task = next(item for item in run["tasks"] if item["task_id"] == task_id)
            _need(task["status"] == "running", f"任务不在 running：{run_id}/{task_id}")
            task["status"] = "done" if result.status == "done" else "failed"
            for target in (task["usage"], run["usage"]):
                target["tokens"] += result.tokens
                target["cost"] += result.cost
                target["duration_s"] += result.duration_s
            self._refresh(run)
            _atomic_write_json(self._queue_path, self._state)
            self._gate(run, task, pre=False)

    def run_until_idle(self, executor: TaskExecutor, *, max_workers: int | None = None) -> int:
        workers = self._config.max_concurrency if max_workers is None else max_workers
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures: dict[Future[ExecutionResult], tuple[str, str]] = {}
            while True:
                for execution in self.dispatch():
                    future = pool.submit(executor, execution)
                    futures[future] = (execution.run_id, execution.task_id)
                if not futures:
                    break
                done, _ = wait(list(futures), return_when=FIRST_COMPLETED)
                for future in done:
                    run_id, task_id = futures.pop(future)
                    try:
                        result = future.result()
                    except Exception:
                        result = ExecutionResult(status="failed")
                    self.complete(run_id, task_id, result)
        return self.exit_code()

    def exit_code(self) -> int:
        with self._lock:
            runs = list(self._state["runs"].values())
            gates = [run.get("budget_exceeded") or {} for run in runs]
            if any(gate.get("policy") == "terminate" for gate in gates):
                return EXIT_BUDGET_TERMINATED
            if any(gates):
                return EXIT_BUDGET_PAUSED
            if self._state["paused"]:
                return EXIT_PAUSED
            failed = any(
                run["status"] == "failed" or any(t["status"] == "failed" for t in run["tasks"])
                for run in runs
            )
            return EXIT_TASK_FAILED if failed else EXIT_OK

    def status(self) -> dict[str, Any]:
        with self._lock:
            runs = [
                {**run, "tasks": [{**task, "usage": dict(task["usage"])} for task in run["tasks"]]}
                for run in (self._state["runs"][rid] for rid in self._state["run_order"])
            ]
            counts = dict(Counter(task["status"] for run in runs for task in run["tasks"]))
            return {
                "paused": self._state["paused"],
                "config": dict(self._state["config"]),
                "runs": runs,
                "task_counts": counts,
                "exit_code": self.exit_code(),
            }

    def _save(self, event_type: str, **fields: Any) -> None:
        self._state["seq"] = int(self._state.get("seq", 0)) + 1
        stamp = datetime.now(timezone.utc).isoformat()
        event = {"seq": self._state["seq"], "ts": stamp, "type": event_type, **fields}
        _atomic_write_json(self._queue_path, self._state)
        with self._events_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")

    @staticmethod
    def _refresh(run: dict[str, Any]) -> None:
        if run["status"] == "terminated":
            return
        tasks = run["tasks"]
        if all(task["status"] in _TERMINAL for task in tasks):
            states = {task["status"] for task in tasks}
            if "failed" in states:
                run["status"] = "failed"
            elif "terminated" in states:
                run["status"] = "terminated"
            else:
                run["status"] = "completed"
        elif any(task["status"] == "running" or task["attempts"] > 0 for task in tasks):
            run["status"] = "running"
        else:
            run["status"] = "queued"

    @staticmethod
    def _terminate(run: dict[str, Any]) -> None:
        run["status"], run["termination_reason"] = "terminated", "budget"
        for task in run["tasks"]:
            if task["status"] == "queued":
                task["status"] = "terminated"

    def _next(self) -> tuple[dict[str, Any], dict[str, Any]] | None:
        if self._state["paused"]:
            return None
        runs = self._state["runs"]
        running = [
            (rid, t) for rid, run in runs.items() for t in run["tasks"] if t["status"] == "running"
        ]
        if len(running) >= self._config.max_concurrency:
            return None
        active_run = Counter(run_id for run_id, _ in running)
        active_model = Counter(task["model"] for _, task in running)
        active_kind = Counter(task["kind"] for _, task in running)
        fair, aging = self._state["fair"], self._config.aging_steps
        while True:
            best: tuple[tuple[int, int, int, int], dict[str, Any], dict[str, Any]] | None = None
            for index, run_id in enumerate(self._state["run_order"]):
                run = runs[run_id]
                if run["status"] in _ENDED or active_run.get(run_id, 0) >= int(
                    run["max_concurrency"]
                ):
                    continue
                last = int(fair["last_served"].get(run_id, 0))
                bonus = (int(fair["tick"]) - last) // aging
                for task_index, task in enumerate(run["tasks"]):
                    if task["status"] != "queued":
                        continue
                    model_limit = self._config.model_limits.get(task["model"])
                    if (
                        model_limit is not None
                        and active_model.get(task["model"], 0) >= model_limit
                    ):
                        continue
                    kind_limit = self._config.kind_limits.get(task["kind"])
                    if kind_limit is not None and active_kind.get(task["kind"], 0) >= kind_limit:
                        continue
                    key = (-(int(run["priority"]) + bonus), last, index, task_index)
                    if best is None or key < best[0]:
                        best = (key, run, task)
            if best is None:
                return None
            run, task = best[1], best[2]
            if self._gate(run, task, pre=True):
                if self._state["paused"]:
                    return None
                continue
            return run, task

    def _start(self, run: dict[str, Any], task: dict[str, Any]) -> TaskExecution:
        fair = self._state["fair"]
        tick = int(fair["tick"]) + 1
        fair["tick"] = tick
        fair["last_served"][run["run_id"]] = tick
        task["status"] = "running"
        task["attempts"] = int(task["attempts"]) + 1
        task["usage"]["attempts"] = task["attempts"]
        run["usage"]["attempts"] = int(run["usage"]["attempts"]) + 1
        self._refresh(run)
        _atomic_write_json(self._queue_path, self._state)
        return TaskExecution(
            str(run["run_id"]),
            str(task["task_id"]),
            str(task["model"]),
            str(task["kind"]),
            int(task["attempts"]),
        )

    def _gate(self, run: dict[str, Any], task: dict[str, Any], *, pre: bool) -> bool:
        budget = run.get("budget")
        if pre:
            ah = _attempts_hit(budget, int(run["usage"]["attempts"]))
            if ah is None:
                return False
            values: tuple[str, int | float, int | float] = ("attempts", ah[0], ah[1])
        else:
            bh = _budget_hit(budget, run["usage"], extra_attempt=False)
            if bh is None:
                return False
            values = (str(bh[0]), bh[1], bh[2])
        resource, used, limit = values
        assert budget is not None
        if run.get("budget_exceeded"):
            return True
        policy = str(budget["on_exceed"])
        info = {
            "resource": resource,
            "used": used,
            "limit": limit,
            "policy": policy,
            "run_id": run["run_id"],
            "task_id": task["task_id"],
        }
        run["budget_exceeded"] = info
        if policy == "terminate":
            self._terminate(run)
        else:
            self._state["paused"] = True
        action = "terminated" if policy == "terminate" else "paused"
        self._save("budget_exceeded", **info, action=action, pre_dispatch=pre)
        return True


__all__ = ["EXIT_BUDGET_PAUSED", "EXIT_BUDGET_TERMINATED", "EXIT_OK", "EXIT_PAUSED", "EXIT_TASK_FAILED", "EXIT_USAGE", "STATE_VERSION", "Budget", "ExecutionResult", "RunSpec", "Scheduler", "SchedulerConfig", "TaskExecution", "TaskExecutor", "TaskSpec"]  # fmt: skip
