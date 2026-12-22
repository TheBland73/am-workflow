#!/usr/bin/env python3
"""#158h 独立验收：预算闸门接线（D-098）。

覆盖 BACKLOG 158h A1–A5（经公开入口 ``se.orchestrator.Orchestrator`` /
``se.runtime.PlanningExecutor`` / ``se.budget`` / ``se.config``）：

- A1 记账：全部 ``_dispatch``（规划票 / 编码票）与 ``_run_review`` 的
  ``outcome["usage"]`` → ``record_spend``；缺 usage / 畸形 usage 不误触发；
  ``enabled=false`` 不写账本/审计；
- A2 闸门：编码 attempt before_dispatch 与 ``run_once`` 种子路径，按 on_exceed
  ``warn`` / ``pause`` / ``reject``；pause 不耗 attempt、审计 budget.pause；
  reject 走 config_error + NEEDS_HUMAN + budget.reject；
- A3 resume 后一次宽限（budget.grace），再超再 pause；
- A4 端到端：run/ticket/role/global 四 scope 触发；warn 继续；无 usage 不误触发；
  enabled=false 全关；开启未超限与未开启调度一致；
- A5 既有 state 顶层键（main 已加 evaluation，共 13 键）/ 既有事件表（28 条）/
  manifest 字段集 / 封存只读不变；#158 不新增。
"""

from __future__ import annotations

import dataclasses
import threading
import time
from pathlib import Path
from typing import Any, Mapping

import _governance_158_helper as H

from se.budget import BudgetPolicy, evaluate_budget, ledger_path, load_ledger, record_spend
from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

T0 = H.utc(2026, 6, 1)

EVENT_NAMES = {
    "run_started",
    "template_frozen",
    "task_created",
    "ticket_selected",
    "ticket_dispatched",
    "ticket_finished",
    "outcome_derived",
    "retry_scheduled",
    "quarantine_created",
    "adjudication_received",
    "human_accept",
    "merge_completed",
    "changelog_appended",
    "task_graph_sealed",
    "run_status_changed",
    "config_error",
    "startup_reconciled",
    "run_completed",
    "run_failed",
    "doc_status_changed",
    "goal_snapshot_frozen",
    "evaluation_round_started",
    "evaluation_review_completed",
    "evaluation_decision_recorded",
    "evaluation_author_revised",
    "evaluation_acceptance_recorded",
    "evaluation_human_decision_recorded",
    "evaluation_terminated",
}
STATE_KEYS = {
    "run_id",
    "seq",
    "status",
    "project_path",
    "graph_ref",
    "config",
    "versions",
    "tasks",
    "tickets",
    "running",
    "queue",
    "quarantine",
    "evaluation",
}
MANIFEST_KEYS = {
    "run_id",
    "created_at",
    "idea",
    "project_path",
    "config",
    "versions",
    "roles",
    "sealed_at",
    "evaluation",
}
_NO_USAGE = object()


# --------------------------------------------------------------------------- #
# 夹具：配置 / Orchestrator / 假 executor
# --------------------------------------------------------------------------- #
def _budget_policy(**overrides: Any) -> BudgetPolicy:
    base: dict[str, Any] = {"enabled": True, "warn_percent": 80}
    base.update(overrides)
    return BudgetPolicy(**base)


def _config(root: Path, runs: Path, policy: BudgetPolicy, *, attempt_limit: int = 3) -> Any:
    path = H.write_se_toml(
        root / "se.toml",
        budget=dataclasses.asdict(policy),
        paths={"runs_dir": str(runs)},
        run={"attempt_limit": attempt_limit, "tick_interval_ms": 20, "max_concurrency": 1},
    )
    return load_config(path)


class _HookedOrchestrator(Orchestrator):
    """Public subclass: hook after ``start`` so a test can seed the ledger."""

    def __init__(self, *args: Any, on_started: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_started = on_started

    def start(self, idea: str = "", *, tickets: Any = ()) -> Path:
        run_dir = super().start(idea, tickets=tickets)
        if self._on_started is not None:
            self._on_started(run_dir)
        return run_dir


def _orchestrator(
    runs: Path,
    cfg: Any,
    *,
    executor: Any,
    direct: Any = None,
    on_started: Any = None,
) -> Orchestrator:
    return _HookedOrchestrator(
        runs,
        config=cfg,
        executor=executor,
        direct_executor=direct if direct is not None else PlanningExecutor(),
        probe=lambda ticket, run_dir: 0,
        doc_verify=PlanningExecutor.verify,
        on_started=on_started,
    )


class FakeCodingExecutor:
    """Fake CLI carrier: writes src/app.py in the worktree; reports usage."""

    def __init__(
        self,
        *,
        fail_first: int = 0,
        tokens: int = 0,
        cost: float | None = None,
        provider: str = "fake-cli",
        model: str = "fake-model",
        usage: str = "valid",
        usages: list[Any] | None = None,
    ) -> None:
        self.fail_first = fail_first
        self.tokens = tokens
        self.cost = cost
        self.provider = provider
        self.model = model
        self.usage = usage
        self.usages = usages
        self.calls: list[str] = []

    def run(
        self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None
    ) -> dict[str, Any]:
        del run_dir, on_start
        ticket_id = str(ticket.get("id"))
        self.calls.append(ticket_id)
        attempt = len(self.calls)
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
        returncode = 1 if attempt <= self.fail_first else 0
        envelope = {
            "files_modified": [{"path": "src/app.py", "change": "created"}],
            "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
            "payload": {},
            "self_report": "158h fake coding executor",
        }
        outcome: dict[str, Any] = {"returncode": returncode, "pid": None, "result": envelope}
        usage = self._usage_for(attempt)
        if usage is not _NO_USAGE:
            outcome["usage"] = usage
        return outcome

    def _usage_for(self, attempt: int) -> Any:
        if self.usages is not None:
            return self.usages[attempt - 1] if attempt <= len(self.usages) else _NO_USAGE
        if self.usage == "none":
            return _NO_USAGE
        if self.usage == "malformed":
            if attempt == 1:
                return {"tokens": {"total": "99999"}, "cost": {"usd": "bad"}}
            return {"tokens": {"total": -7}, "cost": {"usd": -1}}
        return {
            "tokens": {"total": self.tokens},
            "cost": {"usd": self.cost},
            "reporter": self.provider,
            "model": self.model,
        }


class SeedExecutor:
    """Fake executor for seeded ``run_once`` tickets (no worktree needed)."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def run(
        self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None
    ) -> dict[str, Any]:
        del run_dir, on_start
        self.calls.append(str(ticket.get("id")))
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [],
                "payload": {},
                "self_report": "158h seed executor",
            },
        }


class UsageDirectExecutor(PlanningExecutor):
    """PlanningExecutor wrapper: adds usage to one planning ticket + reviewer."""

    def __init__(self, *, review_tokens: int = 11, proposal_tokens: int = 3) -> None:
        super().__init__()
        self.review_tokens = review_tokens
        self.proposal_tokens = proposal_tokens
        self.roles_with_usage: list[str] = []

    def run(
        self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None
    ) -> Mapping[str, Any]:
        outcome = super().run(ticket, run_dir, on_start=on_start)
        out = dict(outcome)
        role = ticket.get("role")
        task_id = ticket.get("task_id")
        if role == "reviewer":
            self.roles_with_usage.append("reviewer")
            out["usage"] = {
                "tokens": {"total": self.review_tokens},
                "cost": {"usd": 0.06},
                "reporter": "fake-review",
                "model": "review-model",
            }
        elif task_id == "P-PROPOSAL":
            self.roles_with_usage.append(str(role))
            out["usage"] = {
                "tokens": {"total": self.proposal_tokens},
                "cost": {"usd": 0.01},
                "reporter": "fake-plan",
                "model": "plan-model",
            }
        return out


# --------------------------------------------------------------------------- #
# 读取 / 等待 / 契约
# --------------------------------------------------------------------------- #
def _audit_path(runs: Path) -> Path:
    return runs.resolve().parent / ".se" / "audit.jsonl"


def _audit(runs: Path) -> list[dict[str, Any]]:
    path = _audit_path(runs)
    for _ in range(25):
        try:
            return H.read_jsonl(path)
        except (OSError, ValueError):
            time.sleep(0.02)
    return []


def _wait_for(label: str, predicate: Any, *, timeout: float = 90.0) -> Any:
    deadline = time.time() + timeout
    last: Any = None
    while time.time() < deadline:
        try:
            value = predicate()
        except (OSError, ValueError, KeyError) as exc:
            last = exc
            value = None
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"等待超时（{timeout:.0f}s）：{label}；last={last!r}")


def _state(run_dir: Path) -> dict[str, Any]:
    return H.read_json(run_dir / "state.json")


def _task(state: Mapping[str, Any], task_id: str) -> dict[str, Any]:
    for item in state.get("tasks", []):
        if item.get("id") == task_id:
            return item
    raise AssertionError(
        f"state.tasks 中找不到 {task_id!r}：{[t.get('id') for t in state.get('tasks', [])]}"
    )


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return H.read_jsonl(run_dir / "events.jsonl")


def _contracts(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    state = _state(run_dir)
    manifest = H.read_json(run_dir / "manifest.json")
    events = _events(run_dir)
    H.check(set(state) == STATE_KEYS, f"A5 state.json 顶层键集被改动，实际 {sorted(state)}")
    H.check(set(manifest) == MANIFEST_KEYS, f"A5 manifest.json 字段集被改动：{sorted(manifest)}")
    for event in events:
        name = event.get("event")
        H.check(name in EVENT_NAMES, f"A5 出现既有事件表之外的事件名：{name!r}")
        H.check({"seq", "ts", "run_id", "event"} <= set(event), f"A5 事件缺共同信封字段：{event!r}")
        H.check(event["run_id"] == state["run_id"], "A5 事件 run_id 与 state 不一致")
    bad = [
        e.get("event")
        for e in events
        if str(e.get("event", "")).startswith(("budget", "retention"))
    ]
    H.check(
        not bad, f"A5 预算/治理事件不得写进 runs/<id>/events.jsonl（应走 .se/audit.jsonl）：{bad!r}"
    )
    return state, manifest, events


def _wait_paused(run_dir: Path, *, attempts: int, timeout: float = 90.0) -> dict[str, Any]:
    def probe() -> Any:
        state = _state(run_dir)
        if state.get("status") != "paused":
            return None
        task = _task(state, "T1.1")
        if len(task.get("attempts", [])) != attempts:
            return None
        return state

    return _wait_for(f"run paused 且 T1.1 attempts={attempts}", probe, timeout=timeout)


def _write_resume(run_dir: Path, name: str) -> Path:
    return H.write_json(run_dir / "control" / name, {"type": "resume"})


def _pause_audit_count(runs: Path) -> int:
    return sum(1 for r in _audit(runs) if r["event"] == "budget.pause")


def _grace_audit_count(runs: Path) -> int:
    return sum(1 for r in _audit(runs) if r["event"] == "budget.grace")


def _budget_audit(runs: Path, event: str | None = None) -> list[dict[str, Any]]:
    rows = _audit(runs)
    if event is None:
        return [r for r in rows if str(r.get("event", "")).startswith("budget.")]
    return [r for r in rows if r["event"] == event]


def _seed_ticket(ticket_id: str, task_id: str, *, role: str = "coder") -> dict[str, Any]:
    return {
        "id": ticket_id,
        "task_id": task_id,
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "doc",
        "role": role,
        "executor": "cli",
    }


# --------------------------------------------------------------------------- #
# A1: usage 记账（规划票 + 编码票 + review）与 evaluate 汇总
# --------------------------------------------------------------------------- #
def _scenario_accounting_all_dispatch() -> None:
    with H.temp_work("se-verify-158h-usage-") as root:
        runs = root / "runs"
        policy = _budget_policy(
            run_tokens=10_000_000,
            ticket_tokens=10_000_000,
            role_tokens=10_000_000,
            global_tokens=10_000_000,
            run_cost_usd=1000.0,
        )
        cfg = _config(root, runs, policy)
        executor = FakeCodingExecutor(
            tokens=7, cost=0.05, provider="fake-code", model="code-model", usage="valid"
        )
        direct = UsageDirectExecutor()
        orch = _orchestrator(runs, cfg, executor=executor, direct=direct)
        run_dir = orch.run_to_completion("158h usage accounting")
        state, manifest, events = _contracts(run_dir)
        H.check(
            state.get("status") == "completed",
            f"A1 记账场景 run 应 completed：{state.get('status')!r}",
        )
        H.check(bool(manifest.get("sealed_at")), "A1 记账场景 run 应封存")
        H.check(
            manifest["sealed_at"] == events[-1].get("sealed_at"),
            "A1 manifest.sealed_at 应与 run_completed 一致",
        )
        H.check(executor.calls == ["T1.1-a1-N_code"], f"A1 编码票应派发一次：{executor.calls!r}")
        H.check("reviewer" in direct.roles_with_usage, "A1 夹具：reviewer 应收到一次 usage")

        ledger = load_ledger(runs)
        H.check(
            len(ledger) == 3,
            f"A1 应记账 3 条（P-PROPOSAL / 编码票 / review），实际 {len(ledger)}：{ledger!r}",
        )
        H.check(
            [r["seq"] for r in ledger] == [1, 2, 3],
            f"A1 账本 seq 应连续 1,2,3：{[r['seq'] for r in ledger]}",
        )
        H.check(all(r["run_id"] == run_dir.name for r in ledger), "A1 账本 run_id 应为当前 run")
        by_task: dict[str, list[dict[str, Any]]] = {}
        for rec in ledger:
            by_task.setdefault(str(rec.get("task_id")), []).append(rec)

        prop = by_task.get("P-PROPOSAL", [])
        H.check(len(prop) == 1, f"A1 规划票 P-PROPOSAL 的 usage 应记一条：{ledger!r}")
        H.check(
            prop[0]["tokens"] == 3 and prop[0]["cost_usd"] == 0.01,
            f"A1 规划票 token/cost 记录错误：{prop[0]!r}",
        )
        H.check(
            prop[0]["provider"] == "fake-plan" and prop[0]["model"] == "plan-model",
            f"A1 规划票 provider/model 错误：{prop[0]!r}",
        )
        H.check(
            str(prop[0]["ticket_id"]).startswith("P-PROPOSAL-"),
            f"A1 规划票 ticket_id 应为其票 id：{prop[0]['ticket_id']!r}",
        )

        code = [r for r in ledger if r.get("ticket_id") == "T1.1-a1-N_code"]
        H.check(len(code) == 1, f"A1 编码票 T1.1-a1-N_code 的 usage 应记一条：{code!r}")
        c = code[0]
        H.check(
            c["ticket_id"] == "T1.1-a1-N_code",
            f"A1 编码票 ticket_id 应为 T1.1-a1-N_code：{c['ticket_id']!r}",
        )
        H.check(c["role"] == "coder", f"A1 编码票 role 应为 coder：{c['role']!r}")
        H.check(c["tokens"] == 7 and c["cost_usd"] == 0.05, f"A1 编码票 token/cost 错误：{c!r}")
        H.check(
            c["provider"] == "fake-code" and c["model"] == "code-model",
            f"A1 编码票 provider/model 错误：{c!r}",
        )

        review = [r for r in ledger if r.get("role") == "reviewer"]
        H.check(len(review) == 1, f"A1 _run_review 的 usage 应记一条（role=reviewer）：{ledger!r}")
        rv = review[0]
        H.check(
            rv["ticket_id"] == "T1.1-a1-N_review",
            f"A1 review ticket_id 应为 T1.1-a1-N_review：{rv['ticket_id']!r}",
        )
        H.check(rv["task_id"] == "T1.1", f"A1 review task_id 应为 T1.1：{rv['task_id']!r}")
        H.check(rv["tokens"] == 11 and rv["cost_usd"] == 0.06, f"A1 review token/cost 错误：{rv!r}")
        H.check(
            rv["provider"] == "fake-review" and rv["model"] == "review-model",
            f"A1 review provider/model 错误：{rv!r}",
        )

        # 预算开启但未超限：不产生 budget.* 审计、不暂停；evaluate 汇总到 usage。
        H.check(
            _budget_audit(runs) == [], f"A1 未超限时不应有 budget.* 审计：{_budget_audit(runs)!r}"
        )
        status = evaluate_budget(runs, policy=policy, run_id=run_dir.name)
        H.check(
            status["run"]["tokens"] == 21,
            f"A1 evaluate run.tokens 应=3+7+11=21：{status['run']['tokens']!r}",
        )
        H.check(
            abs(status["run"]["cost_usd"] - 0.12) < 1e-9,
            f"A1 evaluate run.cost_usd 应=0.12：{status['run']['cost_usd']!r}",
        )
        H.check(status["run"]["records"] == 3, "A1 evaluate run.records 应为 3")
        H.check(
            status["by_role"].get("reviewer", {}).get("tokens") == 11,
            f"A1 by_role.reviewer 应 11：{status['by_role']!r}",
        )
        H.check(
            status["by_role"].get("coder", {}).get("tokens") == 7,
            f"A1 by_role.coder 应 7：{status['by_role']!r}",
        )
        H.check(
            status["by_ticket"].get("T1.1-a1-N_code", {}).get("tokens") == 7,
            "A1 by_ticket 编码票 token 应为 7",
        )
        H.check(
            status["by_ticket"].get("T1.1-a1-N_review", {}).get("tokens") == 11,
            "A1 by_ticket review token 应为 11",
        )
        H.check(status["exceeded"] is False, "A1 未超限时 exceeded 应 False")
        H.check(
            not any(p.name == "audit.jsonl" for p in run_dir.rglob("*")),
            "A1 账本/审计不得写进 run 目录",
        )


# --------------------------------------------------------------------------- #
# A2/A3/A4①: pause → resume 宽限 → 再超再 pause → resume → 完成
# --------------------------------------------------------------------------- #
def _scenario_pause_grace_repause_complete() -> None:
    with H.temp_work("se-verify-158h-pause-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="pause", run_tokens=100, warn_percent=80)
        cfg = _config(root, runs, policy, attempt_limit=3)
        executor = FakeCodingExecutor(fail_first=1, tokens=60, cost=0.01, usage="valid")
        created: list[Path] = []

        def seed(run_dir: Path) -> None:
            created.append(run_dir)
            # 预置 run 级 token 花费 100（未带 policy → 不额外写告警审计），使首个编码闸门超限。
            record_spend(
                runs, run_id=run_dir.name, ticket_id="SEED", role="seed", tokens=100, policy=None
            )
            H.write_json(root / "seeded.json", {"run": run_dir.name})

        orch = _orchestrator(runs, cfg, executor=executor, on_started=seed)
        holder: list[Path] = []
        errors: list[BaseException] = []

        def target() -> None:
            try:
                holder.append(orch.run_to_completion("158h pause grace", wait_for_control=True))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        try:
            run_dir = _wait_for(
                "se.run 创建 run 目录", lambda: created[0] if created else None, timeout=60
            )
            # ---- 第一次 pause：阶段 1（attempts=0），不耗 attempt、未封存、审计 budget.pause。
            state = _wait_paused(run_dir, attempts=0, timeout=90)
            task = _task(state, "T1.1")
            H.check(
                task.get("status") in {"READY", "TODO"},
                f"A2 pause 后 T1.1 应仍 READY/TODO：{task.get('status')!r}",
            )
            H.check(
                task.get("attempt") == 0 and task.get("attempts") == [],
                f"A2 pause 不得消耗 attempt：attempt={task.get('attempt')!r} attempts={task.get('attempts')!r}",
            )
            H.check(executor.calls == [], f"A2 第一次 pause 时不应派发编码票：{executor.calls!r}")
            H.check(
                not (run_dir / "manifest.json").exists()
                or not H.read_json(run_dir / "manifest.json").get("sealed_at"),
                "A2 pause 时 run 不得封存",
            )
            state, manifest, events = _contracts(run_dir)
            paused_events = [
                e
                for e in events
                if e.get("event") == "run_status_changed" and e.get("to") == "paused"
            ]
            H.check(
                len(paused_events) == 1,
                f"A2 第一次 pause 应有一条 run_status_changed→paused：{paused_events!r}",
            )
            H.check(
                "budget" in str(paused_events[0].get("reason", "")).lower(),
                f"A2 pause 的 reason 应含 budget：{paused_events[0].get('reason')!r}",
            )
            H.check(
                not any(
                    e.get("event") == "ticket_dispatched" and e.get("task_id") == "T1.1"
                    for e in events
                ),
                "A2 第一次 pause 时不得有 T1.1 的 ticket_dispatched",
            )
            _wait_for(
                "budget.pause 审计（第 1 次）", lambda: _pause_audit_count(runs) >= 1, timeout=20
            )
            pauses = _budget_audit(runs, "budget.pause")
            H.check(
                pauses[0]["actor"] == "orchestrator",
                f"A2 budget.pause actor 应为 orchestrator：{pauses[0]!r}",
            )
            H.check(pauses[0]["run_id"] == run_dir.name, "A2 budget.pause run_id 应为当前 run")
            H.check(_grace_audit_count(runs) == 0, "A2 首次 pause 前不应有 budget.grace")
            H.check(_budget_audit(runs, "budget.reject") == [], "A2 pause 模式不应写 budget.reject")

            # ---- 第一次 resume → 一次宽限派发（attempt 1 失败，usage 60 → 仍超限）→ 再次 pause。
            _write_resume(run_dir, "0001-resume.json")
            _wait_paused(run_dir, attempts=1, timeout=90)
            _wait_for(
                "budget.pause 审计（第 2 次）", lambda: _pause_audit_count(runs) >= 2, timeout=20
            )
            H.check(
                executor.calls == ["T1.1-a1-N_code"],
                f"A3 宽限派发应执行一次编码票：{executor.calls!r}",
            )
            state = _state(run_dir)
            task = _task(state, "T1.1")
            H.check(
                state.get("status") == "paused",
                f"A3 宽限后再超应再次 paused：{state.get('status')!r}",
            )
            H.check(
                len(task.get("attempts", [])) == 1,
                f"A3 第二次 pause 时 attempts 应=1：{task.get('attempts')!r}",
            )
            H.check(
                task.get("attempt") == 1,
                f"A3 第二次 pause 时 task.attempt 应=1：{task.get('attempt')!r}",
            )
            H.check(
                _grace_audit_count(runs) == 1,
                f"A3 第一次 resume 后应恰有一次 budget.grace：{_budget_audit(runs, 'budget.grace')!r}",
            )
            grace = _budget_audit(runs, "budget.grace")[0]
            H.check(
                grace["actor"] == "orchestrator" and grace["run_id"] == run_dir.name,
                f"A3 budget.grace actor/run_id 错误：{grace!r}",
            )
            H.check(
                _pause_audit_count(runs) == 2,
                f"A3 应已有两次 budget.pause：{_pause_audit_count(runs)}",
            )
            H.check(
                not H.read_json(run_dir / "manifest.json").get("sealed_at"),
                "A3 第二次 pause 时仍不得封存",
            )
            H.check(
                load_ledger(runs) and sum(r["tokens"] for r in load_ledger(runs)) == 160,
                f"A3 宽限 attempt 的 usage 应入账（100+60=160）：{load_ledger(runs)!r}",
            )

            # ---- 第二次 resume → 第二次宽限 → attempt 2 PASS → review/merge → 完成封存。
            _write_resume(run_dir, "0002-resume.json")
            thread.join(timeout=120)
            H.check(not thread.is_alive(), "A3 第二次 resume 后 run 应在超时内完成")
            H.check(not errors, f"A3 run_to_completion 线程异常：{errors!r}")
            H.check(
                holder and holder[0] == run_dir, f"A3 run_to_completion 应返回 run_dir：{holder!r}"
            )

            state, manifest, events = _contracts(run_dir)
            H.check(
                state.get("status") == "completed",
                f"A3 最终状态应 completed：{state.get('status')!r}",
            )
            H.check(bool(manifest.get("sealed_at")), "A3 最终 run 应封存")
            task = _task(state, "T1.1")
            outcomes = [a.get("outcome") for a in task.get("attempts", [])]
            H.check(
                outcomes == ["FAIL_CONTRACT", "PASS"],
                f"A3 两次尝试 outcome 应为 FAIL_CONTRACT,PASS：{outcomes!r}",
            )
            H.check(len(task.get("attempts", [])) == 2, "A3 attempts 应恰 2 条")
            H.check(
                executor.calls == ["T1.1-a1-N_code", "T1.1-a2-N_fix"],
                f"A3 编码票派发序列异常：{executor.calls!r}",
            )
            H.check(
                any(e.get("event") == "retry_scheduled" and e.get("attempt") == 2 for e in events),
                "A3 应有 retry_scheduled(attempt=2)",
            )
            H.check(any(e.get("event") == "run_completed" for e in events), "A3 应有 run_completed")
            H.check(
                sum(
                    1
                    for e in events
                    if e.get("event") == "run_status_changed"
                    and e.get("to") == "paused"
                    and "budget" in str(e.get("reason", "")).lower()
                )
                == 2,
                "A3 事件应有两次 budget 引起的 paused",
            )
            H.check(
                _pause_audit_count(runs) == 2 and _grace_audit_count(runs) == 2,
                f"A3 最终应 pause=2/grace=2：{_budget_audit(runs)!r}",
            )
            H.check(
                _budget_audit(runs, "budget.reject") == [], "A3 pause 模式不应出现 budget.reject"
            )
            H.check(
                all(r["actor"] == "orchestrator" for r in _budget_audit(runs)),
                "A3 budget.* 审计 actor 应全为 orchestrator",
            )
            H.check(
                all(r["run_id"] == run_dir.name for r in _budget_audit(runs)),
                "A3 budget.* 审计 run_id 应为当前 run",
            )
            H.check(
                sum(r["tokens"] for r in load_ledger(runs)) == 220,
                f"A3 两次编码 attempt 的 usage 应入账（100+60+60=220）：{load_ledger(runs)!r}",
            )
            total = evaluate_budget(runs, policy=policy, run_id=run_dir.name)
            H.check(
                total["exceeded"] is True and total["run"]["tokens"] == 220,
                f"A3 完成时 evaluate 应仍显示超限：{total['run']!r}/{total['exceeded']}",
            )

            # 封存后只读：再读账本/评估/审计不改 run 目录。
            snap = H.snapshot_tree(run_dir)
            evaluate_budget(runs, policy=policy, run_id=run_dir.name)
            _audit(runs)
            H.assert_snapshot_unchanged(
                snap, H.snapshot_tree(run_dir), "A5 封存后 run 目录必须只读（评估/读审计不改盘）"
            )
        finally:
            if thread.is_alive():
                thread.join(timeout=5)


# --------------------------------------------------------------------------- #
# A4②: reject（编码 attempt before_dispatch）
# --------------------------------------------------------------------------- #
def _scenario_reject_coding() -> None:
    with H.temp_work("se-verify-158h-reject-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="reject", run_tokens=100)
        cfg = _config(root, runs, policy)
        executor = FakeCodingExecutor(usage="none")

        def seed(run_dir: Path) -> None:
            record_spend(
                runs, run_id=run_dir.name, ticket_id="SEED", role="seed", tokens=100, policy=None
            )

        orch = _orchestrator(runs, cfg, executor=executor, on_started=seed)
        run_dir = orch.run_to_completion("158h reject")
        state, manifest, events = _contracts(run_dir)
        H.check(executor.calls == [], f"A2 reject 不可派发编码票：{executor.calls!r}")
        H.check(
            state.get("status") == "needs_human",
            f"A2 reject 后 run 应 needs_human：{state.get('status')!r}",
        )
        H.check(not manifest.get("sealed_at"), "A2 reject 后 run 不应封存")
        task = _task(state, "T1.1")
        H.check(
            task.get("status") == "NEEDS_HUMAN",
            f"A2 reject 后 T1.1 应 NEEDS_HUMAN：{task.get('status')!r}",
        )
        H.check(
            task.get("attempts") == [] and task.get("attempt") == 0,
            f"A2 reject 不得消耗 attempt：attempt={task.get('attempt')!r} attempts={task.get('attempts')!r}",
        )
        H.check(
            not any(t.get("task_id") == "T1.1" for t in state["tickets"]),
            "A2 reject 不得为 T1.1 创建编码票",
        )
        H.check(
            not any(
                e.get("event") == "ticket_dispatched" and e.get("task_id") == "T1.1" for e in events
            ),
            "A2 reject 不得发 T1.1 ticket_dispatched",
        )
        errors = [e for e in events if e.get("event") == "config_error"]
        H.check(len(errors) == 1, f"A2 reject 应有一条 config_error：{errors!r}")
        err = errors[0]
        H.check(
            err.get("phase") == "dispatch",
            f"A2 config_error.phase 应为 dispatch：{err.get('phase')!r}",
        )
        H.check(
            "budget" in str(err.get("code", "")).lower(),
            f"A2 config_error.code 应含 budget：{err.get('code')!r}",
        )
        H.check(
            err.get("task_id") == "T1.1",
            f"A2 config_error.task_id 应为 T1.1：{err.get('task_id')!r}",
        )
        H.check(
            any(
                e.get("event") == "run_status_changed"
                and e.get("to") == "needs_human"
                and "budget" in str(e.get("reason", "")).lower()
                for e in events
            ),
            f"A2 reject 应走既有 needs_human 派生：{events!r}",
        )
        # 既有 tickets/attempt 记录不丢：规划阶段 9 个任务（main 加入 P-EVALUATION）DONE 且各有 attempts。
        planning = [t for t in state["tasks"] if t["id"] != "T1.1"]
        H.check(
            len(planning) == 9 and all(t.get("status") == "DONE" for t in planning),
            f"A2 reject 不得丢失规划任务：{[(t['id'], t.get('status')) for t in planning]!r}",
        )
        H.check(
            all(len(t.get("attempts", [])) == 1 for t in planning),
            "A2 reject 不得丢失规划 attempts 记录",
        )
        H.check(
            len(state["tickets"]) >= 7,
            f"A2 reject 不得丢失已有规划 tickets：{len(state['tickets'])}",
        )
        H.check(
            all(t.get("status") == "DONE" for t in state["tickets"]),
            "A2 reject 时既有规划票应保持 DONE",
        )
        # 审计。
        rejects = _budget_audit(runs, "budget.reject")
        H.check(len(rejects) == 1, f"A2 reject 应写一条 budget.reject：{_budget_audit(runs)!r}")
        H.check(
            rejects[0]["actor"] == "orchestrator" and rejects[0]["run_id"] == run_dir.name,
            f"A2 budget.reject actor/run_id 错误：{rejects[0]!r}",
        )
        H.check(
            _budget_audit(runs, "budget.pause") == [] and _budget_audit(runs, "budget.grace") == [],
            "A2 reject 不应有 pause/grace 审计",
        )


# --------------------------------------------------------------------------- #
# A4④: warn 只审计告警、继续
# --------------------------------------------------------------------------- #
def _scenario_warn_continues() -> None:
    with H.temp_work("se-verify-158h-warn-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="warn", run_tokens=100)
        cfg = _config(root, runs, policy)
        executor = FakeCodingExecutor(tokens=10, cost=0.01, usage="valid")

        def seed(run_dir: Path) -> None:
            # 带 policy 预置超限花费 → record_spend 自己写 budget.exceeded（告警审计）。
            record_spend(
                runs, run_id=run_dir.name, ticket_id="SEED", role="seed", tokens=120, policy=policy
            )

        orch = _orchestrator(runs, cfg, executor=executor, on_started=seed)
        run_dir = orch.run_to_completion("158h warn continues")
        state, manifest, events = _contracts(run_dir)
        H.check(
            state.get("status") == "completed" and bool(manifest.get("sealed_at")),
            f"A4 warn 应继续完成并封存：{state.get('status')!r}/{manifest.get('sealed_at')!r}",
        )
        task = _task(state, "T1.1")
        H.check(
            task.get("status") == "DONE"
            and [a.get("outcome") for a in task.get("attempts", [])] == ["PASS"],
            f"A4 warn 后编码票应 PASS：{task!r}",
        )
        H.check(
            executor.calls == ["T1.1-a1-N_code"], f"A4 warn 后应正常派发一次：{executor.calls!r}"
        )
        budget_events = _budget_audit(runs)
        H.check(
            any(r["event"] == "budget.exceeded" for r in budget_events),
            f"A4 warn 场景应已有告警/超限审计：{budget_events!r}",
        )
        H.check(
            not any(
                r["event"] in {"budget.pause", "budget.reject", "budget.grace"}
                for r in budget_events
            ),
            f"A4 warn 不得 pause/reject：{budget_events!r}",
        )
        H.check(
            not any(
                e.get("event") == "run_status_changed" and e.get("to") == "paused" for e in events
            ),
            "A4 warn 不应出现 paused 事件",
        )
        H.check(
            not any(e.get("event") == "config_error" for e in events),
            "A4 warn 不应出现 config_error",
        )
        ledger = load_ledger(runs)
        H.check(
            sum(r["tokens"] for r in ledger) == 130,
            f"A4 warn 场景 usage 应全部入账（120+10=130）：{ledger!r}",
        )
        H.check(
            evaluate_budget(runs, policy=policy, run_id=run_dir.name)["exceeded"] is True,
            "A4 warn 场景 evaluate 仍应显示 exceeded=true",
        )


# --------------------------------------------------------------------------- #
# A4⑤: 无 usage / 畸形 usage 不误触发
# --------------------------------------------------------------------------- #
def _scenario_no_usage_and_malformed() -> None:
    # 无 usage 的旧式 executor：不记账、不误触发。
    with H.temp_work("se-verify-158h-nousage-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="pause", run_tokens=10)
        cfg = _config(root, runs, policy)
        executor = FakeCodingExecutor(usage="none")
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.run_to_completion("158h no usage")
        state, manifest, events = _contracts(run_dir)
        H.check(
            state.get("status") == "completed" and bool(manifest.get("sealed_at")),
            f"A4 无 usage 场景应正常完成：{state.get('status')!r}",
        )
        H.check(
            executor.calls == ["T1.1-a1-N_code"], f"A4 无 usage 场景应正常派发：{executor.calls!r}"
        )
        H.check(load_ledger(runs) == [], f"A4 无 usage 不得写账本：{load_ledger(runs)!r}")
        H.check(not ledger_path(runs).exists(), "A4 无 usage 时账本文件不应存在")
        H.check(
            _budget_audit(runs) == [], f"A4 无 usage 不得写 budget.* 审计：{_budget_audit(runs)!r}"
        )
        H.check(
            not any(
                e.get("event") == "run_status_changed" and e.get("to") == "paused" for e in events
            ),
            "A4 无 usage 不应 pause",
        )

    # 畸形 usage：字符串/负 total / 非映射 cost → 不记、不误触发；失败一次后正常重试完成。
    with H.temp_work("se-verify-158h-malformed-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="pause", run_tokens=5)
        cfg = _config(root, runs, policy)
        executor = FakeCodingExecutor(fail_first=1, usage="malformed")
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.run_to_completion("158h malformed usage")
        state, manifest, events = _contracts(run_dir)
        H.check(
            state.get("status") == "completed" and bool(manifest.get("sealed_at")),
            f"A4 畸形 usage 不得影响 verdict/封存：{state.get('status')!r}",
        )
        task = _task(state, "T1.1")
        H.check(
            [a.get("outcome") for a in task.get("attempts", [])] == ["FAIL_CONTRACT", "PASS"],
            f"A4 畸形 usage 场景应正常重试：{task.get('attempts')!r}",
        )
        H.check(
            executor.calls == ["T1.1-a1-N_code", "T1.1-a2-N_fix"],
            f"A4 畸形 usage 不应纳入 token 触发闸门：{executor.calls!r}",
        )
        H.check(load_ledger(runs) == [], f"A4 畸形 usage 不得入账：{load_ledger(runs)!r}")
        H.check(
            _budget_audit(runs) == [],
            f"A4 畸形 usage 不得写 budget.* 审计：{_budget_audit(runs)!r}",
        )


# --------------------------------------------------------------------------- #
# A4⑤⑥: enabled=false 全关；开启未超限与未开启调度一致
# --------------------------------------------------------------------------- #
def _run_shape(run_dir: Path) -> dict[str, Any]:
    state = _state(run_dir)
    return {
        "status": state.get("status"),
        "tasks": [
            (
                t["id"],
                t.get("status"),
                t.get("attempt"),
                [a.get("outcome") for a in t.get("attempts", [])],
            )
            for t in state["tasks"]
        ],
        "tickets": [
            (t["task_id"], t.get("kind"), t.get("role"), t.get("status")) for t in state["tickets"]
        ],
        "sealed": bool(H.read_json(run_dir / "manifest.json").get("sealed_at")),
    }


def _scenario_enabled_false_and_parity() -> None:
    # enabled=false 全关：即使账本已超限、on_exceed=reject，也不拦截、不记账、不写审计。
    with H.temp_work("se-verify-158h-disabled-") as root:
        runs = root / "runs"
        policy = _budget_policy(
            enabled=False,
            on_exceed="reject",
            run_tokens=1,
            ticket_tokens=1,
            role_tokens=1,
            global_tokens=1,
        )
        cfg = _config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        ticket = _seed_ticket("T-A-a1-N_code", "T-A")
        run_dir = orch.start(idea="158h disabled seed", tickets=[ticket])
        record_spend(
            runs, run_id=run_dir.name, ticket_id="SEED", role="coder", tokens=100, policy=None
        )
        result = orch.run_once()
        state = _state(run_dir)
        H.check(
            result is not None and result.get("outcome") == "PASS",
            f"A4 enabled=false 应正常派发：{result!r}",
        )
        H.check(
            executor.calls == ["T-A-a1-N_code"],
            f"A4 enabled=false 应调用 executor：{executor.calls!r}",
        )
        H.check(
            state.get("status") == "running",
            f"A4 enabled=false 不应暂停/拒绝：{state.get('status')!r}",
        )
        task = _task(state, "T-A")
        H.check(
            task.get("status") == "DONE" and len(task.get("attempts", [])) == 1,
            f"A4 enabled=false 应正常完成一次尝试：{task!r}",
        )
        H.check(len(load_ledger(runs)) == 1, "A4 enabled=false 不得追加账本（仅保留 seed）")
        H.check(
            _budget_audit(runs) == [],
            f"A4 enabled=false 不得写 budget.* 审计：{_budget_audit(runs)!r}",
        )

    # 开启但未超限 vs 未开启：调度结果（任务/票/outcome）一致。
    shapes: dict[str, dict[str, Any]] = {}
    for label, policy in (
        ("disabled", _budget_policy(enabled=False)),
        (
            "enabled-high",
            _budget_policy(
                enabled=True, on_exceed="reject", run_tokens=10_000_000, global_tokens=10_000_000
            ),
        ),
    ):
        with H.temp_work(f"se-verify-158h-parity-{label}-") as root:
            runs = root / "runs"
            cfg = _config(root, runs, policy)
            executor = FakeCodingExecutor(usage="none")
            orch = _orchestrator(runs, cfg, executor=executor)
            run_dir = orch.run_to_completion(f"158h parity {label}")
            state, manifest, events = _contracts(run_dir)
            H.check(
                state.get("status") == "completed" and bool(manifest.get("sealed_at")),
                f"A4 {label} run 应完成封存：{state.get('status')!r}",
            )
            shapes[label] = _run_shape(run_dir)
            if label == "enabled-high":
                H.check(load_ledger(runs) == [], "A4 未超限且无 usage 时账本应为空")
                H.check(_budget_audit(runs) == [], "A4 未超限时不应有 budget.* 审计")
                H.check(
                    evaluate_budget(runs, policy=policy, run_id=run_dir.name)["exceeded"] is False,
                    "A4 未超限时 exceeded 应 false",
                )
                H.check(
                    executor.calls == ["T1.1-a1-N_code"],
                    f"A4 enabled-high 应正常派发：{executor.calls!r}",
                )
    H.check(
        shapes["disabled"] == shapes["enabled-high"],
        f"A4 预算开启未超限与未开启的调度结果应一致：\n{shapes['disabled']}\n!=\n{shapes['enabled-high']}",
    )


# --------------------------------------------------------------------------- #
# A2/A3/A4③: run_once 种子路径的 ticket/role/global scope 与宽限只一次
# --------------------------------------------------------------------------- #
def _scenario_seed_scope_gates() -> None:
    # ticket scope：两个种子票；首个 pause → resume 宽限派发 T-A → 下次 run_once 仍超限再次 pause（宽限只一次）。
    with H.temp_work("se-verify-158h-scope-ticket-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="pause", ticket_tokens=100)
        cfg = _config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        ticket_a = _seed_ticket("T-A-a1-N_code", "T-A")
        ticket_b = _seed_ticket("T-B-a1-N_code", "T-B")
        run_dir = orch.start(idea="158h ticket scope", tickets=[ticket_a, ticket_b])
        record_spend(
            runs,
            run_id=run_dir.name,
            ticket_id="T-A-a1-N_code",
            role="coder",
            tokens=100,
            policy=None,
        )
        first = orch.run_once()
        H.check(
            first is None, f"A4 ticket scope：首次 run_once 应被 pause 拦截返回 None：{first!r}"
        )
        state = _state(run_dir)
        H.check(
            state.get("status") == "paused", f"A4 ticket scope 应 paused：{state.get('status')!r}"
        )
        task_a = _task(state, "T-A")
        H.check(
            task_a.get("attempts") == [] and task_a.get("attempt") == 0,
            "A4 ticket scope pause 不得耗 attempt",
        )
        H.check(executor.calls == [], "A4 ticket scope pause 不得派发")
        events = _events(run_dir)
        pe = [
            e for e in events if e.get("event") == "run_status_changed" and e.get("to") == "paused"
        ]
        H.check(
            len(pe) == 1 and "budget" in str(pe[0].get("reason", "")).lower(),
            f"A4 ticket scope pause 事件异常：{pe!r}",
        )
        H.check(
            len(_budget_audit(runs, "budget.pause")) == 1, "A4 ticket scope 应写一条 budget.pause"
        )

        # resume → 宽限派发 T-A（PASS）→ 下一次 run_once 对 T-B 再次 pause。
        _write_resume(run_dir, "0001-resume.json")
        result = orch.run_once()
        H.check(
            result is not None and result.get("ticket_id") == "T-A-a1-N_code",
            f"A4 ticket scope：resume 后应宽限派发 T-A：{result!r}",
        )
        state = _state(run_dir)
        H.check(
            executor.calls == ["T-A-a1-N_code"],
            f"A4 ticket scope 应仅派发一次 T-A：{executor.calls!r}",
        )
        H.check(
            _task(state, "T-A").get("status") == "DONE", "A4 ticket scope：宽限派发 T-A 应 DONE"
        )
        H.check(_grace_audit_count(runs) == 1, "A4 ticket scope：resume 后应有一条 budget.grace")
        H.check(
            state.get("status") == "running",
            f"A4 ticket scope：宽限派发后 run 应回到 running：{state.get('status')!r}",
        )
        second = orch.run_once()
        H.check(second is None, f"A4 ticket scope：第二次 run_once 仍超限应再次 pause：{second!r}")
        state = _state(run_dir)
        H.check(state.get("status") == "paused", "A4 ticket scope：宽限只一次，仍超限应再次 paused")
        H.check(
            _task(state, "T-B").get("attempts") == [] and executor.calls == ["T-A-a1-N_code"],
            "A4 ticket scope：第二次 pause 不得耗 T-B attempt/不得派发",
        )
        H.check(
            _pause_audit_count(runs) == 2 and _grace_audit_count(runs) == 1,
            f"A4 ticket scope：应 pause=2/grace=1：{_budget_audit(runs)!r}",
        )
        _contracts(run_dir)

    # role scope：role_tokens=100，coder 已花 100 → 种子路径 pause。
    with H.temp_work("se-verify-158h-scope-role-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="pause", role_tokens=100)
        cfg = _config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(idea="158h role scope", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")])
        record_spend(
            runs, run_id=run_dir.name, ticket_id="SEED", role="coder", tokens=100, policy=None
        )
        result = orch.run_once()
        H.check(
            result is None and _state(run_dir).get("status") == "paused",
            f"A4 role scope 应触发 pause：result={result!r} status={_state(run_dir).get('status')!r}",
        )
        H.check(executor.calls == [], "A4 role scope pause 不得派发")
        H.check(
            _task(_state(run_dir), "T-A").get("attempts") == [],
            "A4 role scope pause 不得耗 attempt",
        )
        H.check(len(_budget_audit(runs, "budget.pause")) == 1, "A4 role scope 应写 budget.pause")

    # global scope：另一 run 的 ledger 累计触发本 run 的闸门。
    with H.temp_work("se-verify-158h-scope-global-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="pause", global_tokens=100)
        cfg = _config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(
            idea="158h global scope", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")]
        )
        record_spend(
            runs, run_id="other-run-158h", ticket_id="OTHER", role="coder", tokens=100, policy=None
        )
        result = orch.run_once()
        H.check(
            result is None and _state(run_dir).get("status") == "paused",
            f"A4 global scope 应跨 run 累计触发 pause：result={result!r} status={_state(run_dir).get('status')!r}",
        )
        H.check(executor.calls == [], "A4 global scope pause 不得派发")
        H.check(len(_budget_audit(runs, "budget.pause")) == 1, "A4 global scope 应写 budget.pause")
        ev = _events(run_dir)
        H.check(
            any(
                e.get("event") == "run_status_changed"
                and e.get("to") == "paused"
                and "budget" in str(e.get("reason", "")).lower()
                for e in ev
            ),
            "A4 global scope 应写 paused 事件（reason 含 budget）",
        )
        _contracts(run_dir)


def _scenario_seed_reject_and_warn() -> None:
    # 种子路径 reject：task NEEDS_HUMAN + config_error + budget.reject + 不耗 attempt。
    with H.temp_work("se-verify-158h-seed-reject-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="reject", run_tokens=100)
        cfg = _config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(
            idea="158h seed reject", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")]
        )
        record_spend(
            runs, run_id=run_dir.name, ticket_id="SEED", role="seed", tokens=100, policy=None
        )
        result = orch.run_once()
        H.check(result is None, f"A2 种子路径 reject 应返回 None：{result!r}")
        state = _state(run_dir)
        H.check(
            state.get("status") == "needs_human",
            f"A2 种子路径 reject 后 run 应 needs_human：{state.get('status')!r}",
        )
        task = _task(state, "T-A")
        H.check(
            task.get("status") == "NEEDS_HUMAN",
            f"A2 种子路径 reject 后任务应 NEEDS_HUMAN：{task.get('status')!r}",
        )
        H.check(
            task.get("attempts") == [] and task.get("attempt") == 0,
            "A2 种子路径 reject 不得耗 attempt",
        )
        H.check(executor.calls == [], "A2 种子路径 reject 不得派发")
        H.check(
            not H.read_json(run_dir / "manifest.json").get("sealed_at"),
            "A2 种子路径 reject 不得封存",
        )
        events = _events(run_dir)
        errs = [e for e in events if e.get("event") == "config_error"]
        H.check(
            len(errs) == 1
            and errs[0].get("phase") == "dispatch"
            and "budget" in str(errs[0].get("code", "")).lower()
            and errs[0].get("task_id") == "T-A",
            f"A2 种子路径 reject 的 config_error 异常：{errs!r}",
        )
        H.check(
            any(
                e.get("event") == "run_status_changed" and e.get("to") == "needs_human"
                for e in events
            ),
            "A2 种子路径 reject 应写 needs_human 状态事件",
        )
        H.check(
            not any(e.get("event") == "ticket_dispatched" for e in events),
            "A2 种子路径 reject 不得发 ticket_dispatched",
        )
        rejects = _budget_audit(runs, "budget.reject")
        H.check(
            len(rejects) == 1
            and rejects[0]["actor"] == "orchestrator"
            and rejects[0]["run_id"] == run_dir.name,
            f"A2 种子路径 reject 审计异常：{rejects!r}",
        )
        _contracts(run_dir)

    # 种子路径 warn：超限但继续派发。
    with H.temp_work("se-verify-158h-seed-warn-") as root:
        runs = root / "runs"
        policy = _budget_policy(on_exceed="warn", run_tokens=100)
        cfg = _config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(idea="158h seed warn", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")])
        record_spend(
            runs, run_id=run_dir.name, ticket_id="SEED", role="seed", tokens=120, policy=policy
        )
        result = orch.run_once()
        H.check(
            result is not None and result.get("outcome") == "PASS",
            f"A4 种子路径 warn 应继续派发：{result!r}",
        )
        H.check(executor.calls == ["T-A-a1-N_code"], "A4 种子路径 warn 应调用 executor")
        H.check(
            _task(_state(run_dir), "T-A").get("status") == "DONE", "A4 种子路径 warn 后任务应 DONE"
        )
        H.check(
            _budget_audit(runs, "budget.pause") == []
            and _budget_audit(runs, "budget.reject") == [],
            "A4 种子路径 warn 不应 pause/reject",
        )
        H.check(
            any(r["event"] == "budget.exceeded" for r in _budget_audit(runs)),
            "A4 种子路径 warn 应已有告警/超限审计（record_spend 交叉）",
        )


SCENARIOS = [
    ("A1 usage 记账：规划票+编码票+_run_review；未超限不告警", _scenario_accounting_all_dispatch),
    (
        "A2/A3/A4① run 级 pause → 宽限 → 再 pause → 宽限 → 完成封存",
        _scenario_pause_grace_repause_complete,
    ),
    (
        "A2/A4② 编码 attempt reject：NEEDS_HUMAN + config_error + budget.reject",
        _scenario_reject_coding,
    ),
    ("A4④ warn 只审计告警并继续完成", _scenario_warn_continues),
    ("A4⑤ 无 usage / 畸形 usage 不误触发", _scenario_no_usage_and_malformed),
    ("A4⑤⑥ enabled=false 全关 + 未超限与未开启调度一致", _scenario_enabled_false_and_parity),
    (
        "A2/A3/A4③ run_once 种子路径：ticket/role/global scope + 宽限只一次",
        _scenario_seed_scope_gates,
    ),
    ("A2/A4② run_once 种子路径 reject / warn", _scenario_seed_reject_and_warn),
]


def main() -> int:
    return H.run_scenarios("#158h", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
