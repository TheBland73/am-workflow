#!/usr/bin/env python3
"""#158k 独立验收：治理端到端综合验收（D-098，verify-only）。

用**真 CLI 子进程**（``python -m se …``）+ 真 ``se.run``（假 harness，无网络）
+ 真 ``Orchestrator``（假 executor 上报 usage）跨多 run 验收 issue #158 四条：

- A2 保留：多 run 场景 plan（只读）→ apply --yes 删除/归档 → restore →
  gc --older-than/--all-sealed 退出码 → se.run 自动清理（不删当前 run）→
  失败清理可重跑；普通文件/保护项/隐藏/损坏 run 不动；
- A3 预算：四 scope（run/ticket/role/global）触发；warn 继续；pause→paused、
  attempts 未增、resume 一次宽限、再超再 pause；reject→NEEDS_HUMAN +
  config_error、attempts 未增、不丢既有状态；enabled=false 全关；
  budget status/ledger/reconcile CLI；自定义 reconcile adapter；
  封存/state 12 键/20 事件表/manifest 不变；
- A4 审计：cleanup/budget 事件在 ``.se/audit.jsonl`` 且 actor 区分
  cli/auto/orchestrator；封存 run 只读；停住的 run 不被扫为可清理；doc_check
  0 ERROR；D-098 变异/门禁证据；
- A5 综合报告（由 Lead 的最终报告/DEVLOG 承载，脚本校验其证据存在）。
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

import _governance_158_helper as H

from se.budget import (
    BudgetPolicy,
    evaluate_budget,
    load_ledger,
    reconcile_statement,
    record_spend,
)
from se.config import load_config
from se.orchestrator import Orchestrator
from se.retention import RetentionPolicy, plan_retention
from se.runtime import PlanningExecutor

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
T0 = H.utc(2026, 6, 1)


def _ago(days: float) -> str:
    return H.iso_utc(datetime.now(timezone.utc) - timedelta(days=days))


def _audit(root: Path) -> list[dict[str, Any]]:
    return H.read_jsonl(root / ".se" / "audit.jsonl")


def _audit_events(root: Path, event: str) -> list[dict[str, Any]]:
    return [r for r in _audit(root) if r["event"] == event]


def _cli(args: list[str], cwd: Path, expect: int, label: str) -> H.CliResult:
    res = H.run_cli(args, cwd=cwd, timeout=240)
    H.assert_no_traceback(res, label)
    H.check(
        res.returncode == expect,
        f"{label}：期望 exit {expect}，实际 {res.returncode}\n{res.summary()}",
    )
    return res


def _cli_json(args: list[str], cwd: Path, expect: int, label: str) -> Any:
    return _cli(args, cwd, expect, label).json()


def _contracts(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    state = H.read_json(run_dir / "state.json")
    manifest = H.read_json(run_dir / "manifest.json")
    events = H.read_jsonl(run_dir / "events.jsonl")
    H.check(set(state) == STATE_KEYS, f"A3 state.json 顶层键集被改动：{sorted(state)}")
    H.check(set(manifest) == MANIFEST_KEYS, f"A3 manifest 字段集被改动：{sorted(manifest)}")
    for event in events:
        H.check(
            event.get("event") in EVENT_NAMES,
            f"A3 出现既有事件表之外的事件：{event.get('event')!r}",
        )
        H.check({"seq", "ts", "run_id", "event"} <= set(event), f"A3 事件缺共同信封：{event!r}")
        H.check(event["run_id"] == state["run_id"], "A3 事件 run_id 与 state 不一致")
    H.check(
        not any(str(e.get("event", "")).startswith(("budget", "retention")) for e in events),
        "A3 治理事件不得写 runs/<id>/events.jsonl",
    )
    return state, manifest, events


# --------------------------------------------------------------------------- #
# 假 executor / 假 harness / Orchestrator 夹具
# --------------------------------------------------------------------------- #
class FakeCodingExecutor:
    def __init__(
        self,
        *,
        fail_first: int = 0,
        tokens: int = 0,
        cost: float | None = None,
        provider: str = "fake-cli",
        model: str = "fake-model",
        usage: str = "valid",
    ) -> None:
        self.fail_first = fail_first
        self.tokens = tokens
        self.cost = cost
        self.provider = provider
        self.model = model
        self.usage = usage
        self.calls: list[str] = []

    def run(
        self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None
    ) -> dict[str, Any]:
        del run_dir, on_start
        self.calls.append(str(ticket.get("id")))
        attempt = len(self.calls)
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(parents=True, exist_ok=True)
        (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
        returncode = 1 if attempt <= self.fail_first else 0
        outcome: dict[str, Any] = {
            "returncode": returncode,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "158k fake coding executor",
            },
        }
        if self.usage == "valid":
            outcome["usage"] = {
                "tokens": {"total": self.tokens},
                "cost": {"usd": self.cost},
                "reporter": self.provider,
                "model": self.model,
            }
        return outcome


class SeedExecutor:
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
                "self_report": "158k seed",
            },
        }


class _HookedOrchestrator(Orchestrator):
    def __init__(self, *args: Any, on_started: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_started = on_started

    def start(self, idea: str = "", *, tickets: Any = ()) -> Path:
        run_dir = super().start(idea, tickets=tickets)
        if self._on_started is not None:
            self._on_started(run_dir)
        return run_dir


def _orchestrator(runs: Path, cfg: Any, *, executor: Any, on_started: Any = None) -> Orchestrator:
    return _HookedOrchestrator(
        runs,
        config=cfg,
        executor=executor,
        direct_executor=PlanningExecutor(),
        probe=lambda ticket, run_dir: 0,
        doc_verify=PlanningExecutor.verify,
        on_started=on_started,
    )


def _seeded_config(root: Path, runs: Path, policy: BudgetPolicy, *, attempt_limit: int = 3) -> Any:
    path = H.write_se_toml(
        root / "se.toml",
        budget=dataclasses.asdict(policy),
        paths={"runs_dir": str(runs)},
        run={"attempt_limit": attempt_limit, "tick_interval_ms": 20, "max_concurrency": 1},
    )
    return load_config(path)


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


def _wait_paused(run_dir: Path, *, attempts: int, timeout: float = 90.0) -> dict[str, Any]:
    def probe() -> Any:
        state = H.read_json(run_dir / "state.json")
        if state.get("status") != "paused":
            return None
        task = next((t for t in state.get("tasks", []) if t.get("id") == "T1.1"), None)
        if task is None or len(task.get("attempts", [])) != attempts:
            return None
        return state

    return _wait_for(f"paused 且 T1.1 attempts={attempts}", probe, timeout=timeout)


def _resume(run_dir: Path, name: str) -> None:
    H.write_json(run_dir / "control" / name, {"type": "resume"})


# --------------------------------------------------------------------------- #
# A1/A2: 多 run 保留 / 归档 / 恢复 / gc（真 CLI）
# --------------------------------------------------------------------------- #
def _scenario_retention_multirun_e2e() -> None:
    with H.temp_work("se-verify-158k-ret-") as root:
        runs = root / "runs"
        H.write_se_toml(
            root / "se.toml",
            retention={"enabled": True, "max_age_days": 7, "failed_max_age_days": 5},
            paths={"runs_dir": "runs"},
        )
        H.make_run(runs, "old-completed", sealed_at=_ago(40), payload_bytes=120)
        H.make_run(runs, "old-failed", status="failed", sealed_at=_ago(30), payload_bytes=220)
        recent = H.make_run(runs, "recent-completed", sealed_at=_ago(0.01))
        unsealed = H.make_run(runs, "unsealed", sealed_at=None)
        needs = H.make_run(
            runs,
            "needs-human",
            sealed_at=_ago(20),
            tasks=[{"id": "T1", "status": "DONE"}, {"id": "T2", "status": "NEEDS_HUMAN"}],
        )
        pinned = H.make_run(runs, "pinned-old", sealed_at=_ago(50))
        bad = H.make_run(
            runs, "bad-manifest", sealed_at=_ago(20), manifest_payload="{broken manifest"
        )
        corrupt = H.make_run(
            runs, "corrupt-running", status="running", sealed_at=_ago(20), tasks=[]
        )
        hidden = H.make_run(runs, ".hidden-run", sealed_at=_ago(50))
        junk = runs / "junk-dir"
        junk.mkdir()
        H.write_text(junk / "x.txt", "not a run\n")
        H.write_text(runs / "notes.txt", "ordinary file 158k\n")
        outside = root / "outside-target"
        H.make_run(outside, "victim", sealed_at=_ago(40))
        link = runs / "link-run"
        H.check(H.make_dir_link(link, outside), "A2 夹具未能创建 symlink/junction")

        # CLI pin（actor=cli）→ 审计 retention.pin；之后所有 plan/apply 必须保护 pinned-old。
        pin = _cli(
            ["retention", "pin", "pinned-old", "--reason", "重要"], root, 0, "A2 retention pin"
        )
        H.check(pin.stdout.strip(), "A2 pin 应有输出")
        protected_paths = {
            "recent-completed": recent,
            "unsealed": unsealed,
            "needs-human": needs,
            "pinned-old": pinned,
            "bad-manifest": bad,
            "corrupt-running": corrupt,
            ".hidden-run": hidden,
            "junk-dir": junk,
            "outside-target": outside,
        }
        pinned_snaps = {name: H.snapshot_tree(path) for name, path in protected_paths.items()}
        audit_after_pin = len(_audit(root))
        H.check(
            audit_after_pin == 1 and _audit(root)[0]["event"] == "retention.pin",
            "A4 CLI pin 应写 retention.pin 审计",
        )
        H.check(_audit(root)[0]["actor"] == "cli", "A4 CLI pin 审计 actor 应为 cli")

        # ---- plan：dry-run 报告 + 只读。
        before = H.snapshot_tree(root)
        plan = _cli_json(["retention", "plan", "--json"], root, 0, "A2 retention plan --json")
        H.check(
            plan["schema_version"] == "retention-plan/1" and plan["dry_run"] is True,
            "A2 plan 报告 schema/dry_run 错误",
        )
        eligible = {i["run_id"]: i for i in plan["eligible"]}
        H.check(
            set(eligible) == {"old-completed", "old-failed"},
            f"A2 plan 应只选 old-completed/old-failed：{sorted(eligible)}",
        )
        H.check(
            all(i["reasons"] == ["ttl"] and i["action"] == "delete" for i in eligible.values()),
            f"A2 plan eligible 理由/动作错误：{eligible!r}",
        )
        skipped = {i["run_id"]: i["reason"] for i in plan["skipped"]}
        expect_skip = {
            "recent-completed": "within-ttl",
            "unsealed": "unsealed",
            "needs-human": "needs-human",
            "pinned-old": "pinned",
            "bad-manifest": "manifest-unreadable",
            "corrupt-running": "status-not-terminal",
            ".hidden-run": "hidden",
            "link-run": "symlink",
            "junk-dir": "manifest-unreadable",
        }
        for rid, reason in expect_skip.items():
            H.check(
                skipped.get(rid) == reason,
                f"A2 plan {rid} 应 skip {reason}，实际 {skipped.get(rid)!r}",
            )
        H.check("notes.txt" not in skipped, "A2 普通文件不应被扫描为 run")
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A2 retention plan 必须只读（含 mtime）"
        )
        H.check(len(_audit(root)) == audit_after_pin, "A2 plan 不得写审计")
        H.check(not (root / ".se" / "archive").exists(), "A2 plan 不得创建 archive")

        # ---- apply 缺 --yes → exit 2，不改盘。
        noyes = _cli(["retention", "apply", "--json"], root, 2, "A2 apply 缺 --yes")
        noyes_plan = noyes.json()
        H.check(
            noyes_plan["dry_run"] is True
            and {i["run_id"] for i in noyes_plan["eligible"]} == {"old-completed", "old-failed"},
            "A2 缺 --yes 应输出 dry-run 计划",
        )
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A2 apply 缺 --yes 不得改盘")
        H.check(len(_audit(root)) == audit_after_pin, "A2 apply 缺 --yes 不得写审计")

        # ---- apply --yes：删除命中项，保护项/普通文件不动；审计 retention.delete。
        applied = _cli_json(
            ["retention", "apply", "--yes", "--json"], root, 0, "A2 retention apply --yes"
        )
        H.check(
            applied["dry_run"] is False
            and set(applied["deleted"]) == {"old-completed", "old-failed"},
            f"A2 apply 删除集合错误：{applied!r}",
        )
        H.check(
            applied["archived"] == []
            and applied["failed"] == []
            and applied["audit_written"] is True,
            f"A2 apply 报告异常：{applied!r}",
        )
        H.check(
            not (runs / "old-completed").exists() and not (runs / "old-failed").exists(),
            "A2 apply 后命中 run 应被删除",
        )
        for name, snapshot in pinned_snaps.items():
            H.assert_snapshot_unchanged(
                snapshot,
                H.snapshot_tree(protected_paths[name]),
                f"A2 apply 不得改动保护项/普通项 {name}",
            )
        H.check(
            (runs / "notes.txt").read_text(encoding="utf-8") == "ordinary file 158k\n",
            "A2 apply 不得动普通文件",
        )
        H.check(runs.is_dir(), "A2 不得删除 runs_dir 自身")
        deletes = _audit_events(root, "retention.delete")
        H.check(
            len(deletes) == 2 and all(r["actor"] == "cli" for r in deletes),
            f"A4 应写 2 条 retention.delete（actor=cli）：{deletes!r}",
        )
        for rec in deletes:
            for key in ("run_id", "bytes", "status", "sealed_at", "reasons", "actor"):
                H.check(
                    key in rec["details"],
                    f"A4 retention.delete details 缺 {key}：{rec['details']!r}",
                )
        H.check(
            _audit_events(root, "retention.failed") == [], "A2 成功 apply 不应有 retention.failed"
        )
        H.check((root / ".se" / "pins.json").is_file(), "A2 清理不得删除 pins.json")

        # ---- archive 阶段：改配置 archive=true，移入 .se/archive/<id>，可 restore。
        H.write_se_toml(
            root / "se.toml",
            retention={
                "enabled": True,
                "max_age_days": 7,
                "failed_max_age_days": 5,
                "archive": True,
            },
            paths={"runs_dir": "runs"},
        )
        arch1 = H.make_run(runs, "arch1", sealed_at=_ago(40), payload_bytes=90)
        arch2 = H.make_run(runs, "arch2", status="failed", sealed_at=_ago(30), payload_bytes=110)
        arch_snaps = {"arch1": H.snapshot_files(arch1), "arch2": H.snapshot_files(arch2)}
        arch_report = _cli_json(
            ["retention", "apply", "--yes", "--json"], root, 0, "A2 retention apply archive"
        )
        H.check(
            set(arch_report["archived"]) == {"arch1", "arch2"}
            and arch_report["deleted"] == []
            and arch_report["failed"] == [],
            f"A2 archive 报告异常：{arch_report!r}",
        )
        archive_dir = root / ".se" / "archive"
        H.check(
            (archive_dir / "arch1").is_dir() and (archive_dir / "arch2").is_dir(),
            f"A2 归档应位于 .se/archive/<run_id>：{archive_dir}",
        )
        H.check(not arch1.exists() and not arch2.exists(), "A2 归档后原 run 目录应已移走")
        H.check(
            H.snapshot_files(archive_dir / "arch1") == arch_snaps["arch1"],
            "A2 归档内容应逐字节不变（arch1）",
        )
        H.check(
            H.snapshot_files(archive_dir / "arch2") == arch_snaps["arch2"],
            "A2 归档内容应逐字节不变（arch2）",
        )
        archives = _audit_events(root, "retention.archive")
        H.check(
            len(archives) == 2 and all(r["actor"] == "cli" for r in archives),
            f"A4 应写 2 条 retention.archive（actor=cli）：{archives!r}",
        )

        restore = _cli(["retention", "restore", "arch1"], root, 0, "A2 retention restore")
        H.check(restore.stdout.strip(), "A2 restore 应有输出")
        H.check(
            (runs / "arch1").is_dir() and not (archive_dir / "arch1").exists(),
            "A2 restore 应把 arch1 移回 runs_dir",
        )
        H.check(
            H.snapshot_files(runs / "arch1") == arch_snaps["arch1"],
            "A2 restore 后内容应逐字节与归档前一致",
        )
        restores = _audit_events(root, "retention.restore")
        H.check(
            len(restores) == 1
            and restores[0]["actor"] == "cli"
            and restores[0]["run_id"] == "arch1",
            f"A4 restore 应写 retention.restore（actor=cli）：{restores!r}",
        )
        replan = _cli_json(
            ["retention", "plan", "--json"], root, 0, "A2 retention plan after restore"
        )
        H.check(
            "arch1" in {i["run_id"] for i in replan["eligible"]},
            f"A2 restore 后 arch1 应可被 plan 重新扫描：{replan['eligible']!r}",
        )
        H.check(
            {i["run_id"] for i in replan["eligible"]} == {"arch1"},
            f"A2 归档中的 arch2 不应出现在 runs_dir 扫描：{replan['eligible']!r}",
        )

        # pins / audit 子命令可查，审计事件齐全。
        pins = _cli_json(["retention", "pins", "--json"], root, 0, "A2 retention pins --json")
        H.check(
            "pinned-old" in pins and pins["pinned-old"]["reason"] == "重要",
            f"A2 pins --json 结果错误：{pins!r}",
        )
        audit_rows = _cli_json(
            ["retention", "audit", "--json"], root, 0, "A2 retention audit --json"
        )
        events = {r["event"] for r in audit_rows}
        H.check(
            {"retention.pin", "retention.delete", "retention.archive", "retention.restore"}
            <= events,
            f"A2 审计事件不全：{events}",
        )
        H.check(
            [r["seq"] for r in audit_rows] == sorted(r["seq"] for r in audit_rows),
            "A2 audit 应按 seq 升序",
        )


def _scenario_gc_e2e() -> None:
    # #62 CLI contract (main): JSON is exactly {dry_run, deleted, skipped};
    # preview `deleted` is the plan; corrupt runs appear as skipped + exit 1.
    # #158 adds pins / protect / NEEDS_HUMAN protection and ops audit on top.
    with H.temp_work("se-verify-158k-gc-") as root:
        runs = root / "gc-runs"
        H.write_se_toml(root / "se.toml", paths={"runs_dir": "gc-runs"})
        H.make_run(runs, "gc-old", sealed_at=_ago(40))
        H.make_run(runs, "gc-failed", status="failed", sealed_at=_ago(31))
        H.make_run(runs, "gc-new", sealed_at=_ago(0.01))
        H.make_run(runs, "gc-unsealed", sealed_at=None)
        H.make_run(runs, "gc-corrupt", status="running", sealed_at=_ago(20), tasks=[])
        H.make_run(
            runs,
            "gc-needs-human",
            sealed_at=_ago(20),
            tasks=[{"id": "T1", "status": "NEEDS_HUMAN"}],
        )
        H.make_run(runs, "gc-pinned", sealed_at=_ago(40))
        H.make_run(runs, ".hidden", sealed_at=_ago(40))
        H.make_run(runs, "junk-dir", sealed_at=_ago(40), write_manifest=False)
        H.write_text(runs / "notes.txt", "ordinary\n")
        _cli(["retention", "pin", "gc-pinned", "--reason", "keep"], root, 0, "A2 gc pin")
        before = H.snapshot_tree(root)

        # --older-than dry-run：corrupt → exit 1，报告仍输出；不改盘。第一条走真实子进程。
        sub = H.run_cli_subprocess(
            ["gc", "--older-than", "30d", "--dry-run", "--json"], cwd=root, timeout=180
        )
        H.assert_no_traceback(sub, "A2 gc older-than dry-run (subprocess)")
        H.check(sub.returncode == 1, f"A2 gc corrupt dry-run 应 exit 1：{sub.summary()}")
        dry = sub.json()
        H.check(
            set(dry) == {"dry_run", "deleted", "skipped"},
            f"A2 gc --json 应恰为 #62 三字段：{sorted(dry)}",
        )
        H.check(
            dry["dry_run"] is True and set(dry["deleted"]) == {"gc-old", "gc-failed"},
            f"A2 gc older-than 入选错误：{dry['deleted']!r}",
        )
        skip = {i["run_id"]: i["reason"] for i in dry["skipped"]}
        for rid, reason in (
            ("gc-new", "too-recent"),
            ("gc-unsealed", "unsealed"),
            ("gc-needs-human", "needs-human"),
            ("gc-pinned", "pinned"),
            ("gc-corrupt", "status-not-terminal"),
            ("junk-dir", "manifest-unreadable"),
            (".hidden", "hidden"),
        ):
            H.check(
                skip.get(rid) == reason, f"A2 gc {rid} 应 skip {reason}，实际 {skip.get(rid)!r}"
            )
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A2 gc --dry-run 必须只读")
        H.check(len(_audit(root)) == 1, "A2 gc dry-run 不得写审计（仅 pin 1 条）")

        # 缺 --yes → 计划打印、不删；本夹具含 corrupt，按 main 原语义「损坏 exit 1」优先
        # （干净目录的缺 --yes → exit 2 由 158f 的 A1 覆盖）。
        noyes = _cli(
            ["gc", "--older-than", "30d", "--json"], root, 1, "A2 gc 缺 --yes（含 corrupt）"
        )
        H.check(
            noyes.json()["dry_run"] is True
            and set(noyes.json()["deleted"]) == {"gc-old", "gc-failed"},
            "A2 gc 缺 --yes 应打印计划",
        )
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A2 gc 缺 --yes 不得删除")

        # --yes：删除命中项；corrupt（gc-corrupt + junk-dir）→ exit 1；保护项/普通文件/隐藏仍在。
        yes = _cli_json(
            ["gc", "--older-than", "30d", "--yes", "--json"], root, 1, "A2 gc older-than --yes"
        )
        H.check(
            set(yes["deleted"]) == {"gc-old", "gc-failed"},
            f"A2 gc --yes 结果错误：{yes!r}",
        )
        yes_skip = {i["run_id"]: i["reason"] for i in yes["skipped"]}
        H.check(
            yes_skip.get("gc-corrupt") == "status-not-terminal"
            and yes_skip.get("junk-dir") == "manifest-unreadable",
            f"A2 gc --yes 应仍报告 corrupt 类 skipped：{yes_skip!r}",
        )
        H.check(
            not (runs / "gc-old").exists() and not (runs / "gc-failed").exists(),
            "A2 gc 命中项应被删除",
        )
        for rid in (
            "gc-new",
            "gc-unsealed",
            "gc-corrupt",
            "gc-needs-human",
            "gc-pinned",
            ".hidden",
            "junk-dir",
        ):
            H.check((runs / rid).is_dir(), f"A2 gc 不得删除 {rid}")
        H.check((runs / "notes.txt").is_file(), "A2 gc 不得删除普通文件")
        gc_del = _audit_events(root, "gc.delete")
        H.check(
            len(gc_del) == 2 and all(r["actor"] == "cli" for r in gc_del),
            f"A4 gc.delete 应 2 条 actor=cli：{gc_del!r}",
        )
        for rec in gc_del:
            for key in ("run_id", "sealed_at", "status", "bytes"):
                H.check(key in rec["details"], f"A4 gc.delete details 缺 {key}：{rec['details']!r}")

        # --all-sealed dry-run：只看 sealed；new 入选；pinned/needs-human/unsealed/corrupt 不入选。
        dry_all = _cli_json(
            ["gc", "--all-sealed", "--dry-run", "--json"], root, 1, "A2 gc all-sealed dry-run"
        )
        H.check(
            dry_all["deleted"] == ["gc-new"],
            f"A2 gc --all-sealed 应仅选 gc-new：{dry_all['deleted']!r}",
        )
        dry_all_skip = {i["run_id"]: i["reason"] for i in dry_all["skipped"]}
        H.check(
            dry_all_skip.get("gc-corrupt") == "status-not-terminal"
            and dry_all_skip.get("junk-dir") == "manifest-unreadable",
            f"A2 gc --all-sealed corrupt skipped 错误：{dry_all_skip!r}",
        )
        H.check((runs / "gc-new").is_dir(), "A2 gc --all-sealed --dry-run 不得删 gc-new")

        # 干净目录：--older-than / --all-sealed 成功路径 exit 0。
        clean = root / "clean"
        clean_runs = clean / "runs"
        H.make_run(clean_runs, "c-old", sealed_at=_ago(40))
        H.make_run(clean_runs, "c-new", sealed_at=_ago(0.01))
        cdry = _cli_json(
            ["gc", "--runs-dir", str(clean_runs), "--older-than", "1d", "--dry-run", "--json"],
            clean,
            0,
            "A2 gc clean dry-run",
        )
        H.check(
            cdry["deleted"] == ["c-old"]
            and cdry["skipped"] == [{"run_id": "c-new", "reason": "too-recent"}],
            f"A2 clean gc dry-run 错误：{cdry!r}",
        )
        cyes = _cli_json(
            ["gc", "--runs-dir", str(clean_runs), "--older-than", "1d", "--yes", "--json"],
            clean,
            0,
            "A2 gc clean older-than --yes",
        )
        H.check(
            cyes["deleted"] == ["c-old"] and (clean_runs / "c-new").is_dir(),
            f"A2 clean gc --older-than --yes 错误：{cyes!r}",
        )
        call = _cli_json(
            ["gc", "--runs-dir", str(clean_runs), "--all-sealed", "--yes", "--json"],
            clean,
            0,
            "A2 gc clean all-sealed --yes",
        )
        H.check(
            call["deleted"] == ["c-new"],
            f"A2 clean gc --all-sealed --yes 错误：{call!r}",
        )
        H.check(
            not (clean_runs / "c-new").exists() and clean_runs.is_dir(),
            "A2 clean gc 应删除 c-new 且保留 runs 目录",
        )
        H.check(len(_audit_events(clean, "gc.delete")) == 2, "A4 clean gc 应写 2 条 gc.delete")


# --------------------------------------------------------------------------- #
# A3: 预算 —— run scope pause/grace/再 pause 的完整 e2e + CLI
# --------------------------------------------------------------------------- #
def _scenario_budget_pause_grace_cli_e2e() -> None:
    with H.temp_work("se-verify-158k-budget-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(enabled=True, on_exceed="pause", warn_percent=80, run_tokens=100)
        cfg = _seeded_config(root, runs, policy, attempt_limit=3)
        executor = FakeCodingExecutor(
            fail_first=1, tokens=60, cost=0.01, provider="fake-cli", model="fake-model"
        )
        created: list[Path] = []

        def seed(run_dir: Path) -> None:
            created.append(run_dir)
            record_spend(
                runs,
                run_id=run_dir.name,
                ticket_id="SEED",
                role="seed",
                tokens=100,
                cost_usd=0.0,
                provider="seed-cli",
                model="seed-model",
                policy=None,
            )

        orch = _orchestrator(runs, cfg, executor=executor, on_started=seed)
        holder: list[Path] = []
        errors: list[BaseException] = []

        def target() -> None:
            try:
                holder.append(orch.run_to_completion("158k pause grace", wait_for_control=True))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        try:
            run_dir = _wait_for("run 创建", lambda: created[0] if created else None, timeout=60)
            state = _wait_paused(run_dir, attempts=0)
            task = next(t for t in state["tasks"] if t["id"] == "T1.1")
            H.check(task["attempts"] == [] and task["attempt"] == 0, "A3 pause 不得耗 attempt")
            H.check(executor.calls == [], "A3 第一次 pause 不得派发编码票")
            H.check(
                state["status"] == "paused"
                and not H.read_json(run_dir / "manifest.json").get("sealed_at"),
                "A3 pause 应 paused 且未封存",
            )
            _wait_for(
                "budget.pause 1", lambda: len(_audit_events(root, "budget.pause")) >= 1, timeout=20
            )
            _resume(run_dir, "0001-resume.json")
            state = _wait_paused(run_dir, attempts=1)
            _wait_for(
                "budget.pause 2", lambda: len(_audit_events(root, "budget.pause")) >= 2, timeout=20
            )
            H.check(executor.calls == ["T1.1-a1-N_code"], f"A3 宽限派发一次：{executor.calls!r}")
            H.check(
                len(_audit_events(root, "budget.grace")) == 1,
                "A3 第一次 resume 后应一次 budget.grace",
            )
            task = next(t for t in state["tasks"] if t["id"] == "T1.1")
            H.check(
                len(task["attempts"]) == 1 and task["attempt"] == 1,
                f"A3 第二次 pause 时 attempts 应=1：{task!r}",
            )
            _resume(run_dir, "0002-resume.json")
            thread.join(timeout=120)
            H.check(not thread.is_alive(), "A3 第二次 resume 后 run 应完成")
            H.check(not errors, f"A3 run_to_completion 线程异常：{errors!r}")
            H.check(holder and holder[0] == run_dir, "A3 run_to_completion 应返回 run_dir")

            state, manifest, events = _contracts(run_dir)
            H.check(
                state["status"] == "completed" and bool(manifest["sealed_at"]),
                f"A3 pause/grace 后应 completed+sealed：{state['status']!r}",
            )
            task = next(t for t in state["tasks"] if t["id"] == "T1.1")
            H.check(
                [a["outcome"] for a in task["attempts"]] == ["FAIL_CONTRACT", "PASS"],
                f"A3 两次 attempt outcome 错误：{task['attempts']!r}",
            )
            H.check(
                executor.calls == ["T1.1-a1-N_code", "T1.1-a2-N_fix"],
                f"A3 派发序列错误：{executor.calls!r}",
            )
            pauses = _audit_events(root, "budget.pause")
            graces = _audit_events(root, "budget.grace")
            H.check(
                len(pauses) == 2 and len(graces) == 2,
                f"A3 pause/grace 应各 2 条：pause={len(pauses)} grace={len(graces)}",
            )
            H.check(
                all(
                    r["actor"] == "orchestrator" and r["run_id"] == run_dir.name
                    for r in pauses + graces
                ),
                "A3 pause/grace 审计 actor 应 orchestrator",
            )
            H.check(_audit_events(root, "budget.reject") == [], "A3 pause 模式不应有 budget.reject")
            ledger = load_ledger(runs)
            H.check(
                len(ledger) == 3 and sum(r["tokens"] for r in ledger) == 220,
                f"A3 账本应 3 条共 220 tokens：{ledger!r}",
            )

            # ---- CLI status / ledger：与 evaluate_budget 一致；默认 runs_dir 来自 se.toml。
            status = _cli_json(
                ["budget", "status", "--run", run_dir.name, "--json"],
                root,
                0,
                "A3 budget status --run --json",
            )
            expected = evaluate_budget(runs, policy=policy, run_id=run_dir.name)
            for key in (
                "schema_version",
                "enabled",
                "policy",
                "run",
                "by_ticket",
                "by_role",
                "global",
                "breaches",
                "exceeded",
            ):
                H.check(
                    status[key] == expected[key],
                    f"A3 budget status 的 {key} 应等于 evaluate_budget：{status[key]!r} != {expected[key]!r}",
                )
            H.check(
                status["run"]["tokens"] == 220 and status["run"]["records"] == 3,
                f"A3 status run 汇总错误：{status['run']!r}",
            )
            H.check(status["exceeded"] is True, "A3 220 ≥ 100 应 exceeded=true")
            H.check(
                any(
                    b["scope"] == "run" and b["metric"] == "tokens" and b["state"] == "exceeded"
                    for b in status["breaches"]
                ),
                f"A3 breaches 应含 run tokens exceeded：{status['breaches']!r}",
            )
            global_status = _cli_json(
                ["budget", "status", "--json"], root, 0, "A3 budget status --json"
            )
            H.check(
                global_status["run"] is None and global_status["global"]["tokens"] == 220,
                f"A3 status 无 --run 应只全局：{global_status!r}",
            )
            H.check(
                global_status["exceeded"] is False and global_status["breaches"] == [],
                "A3 无 --run 时 global 阈值 0 → 不 exceeded",
            )
            ledger_json = _cli_json(
                ["budget", "ledger", "--json"], root, 0, "A3 budget ledger --json"
            )
            H.check(ledger_json == ledger, "A3 budget ledger --json 应等于 load_ledger")
            H.check([e["seq"] for e in ledger_json] == [1, 2, 3], "A3 ledger seq 应为 1,2,3")
            filtered = _cli_json(
                ["budget", "ledger", "--run", run_dir.name, "--json"],
                root,
                0,
                "A3 budget ledger --run --json",
            )
            H.check(
                len(filtered) == 3 and all(e["run_id"] == run_dir.name for e in filtered),
                "A3 ledger --run 过滤错误",
            )
            H.check(
                _cli_json(
                    ["budget", "ledger", "--run", "ghost", "--json"], root, 0, "A3 ledger ghost"
                )
                == [],
                "A3 ledger 未知 run 应为 []",
            )

            # ---- CLI reconcile：匹配 → exit 0；不匹配 → exit 1；自定义 adapter。
            match = H.write_text(
                root / "statement.jsonl",
                json.dumps({"provider": "seed-cli", "tokens": 100, "cost_usd": 0.0})
                + "\n"
                + json.dumps({"provider": "fake-cli", "tokens": 120, "cost_usd": 0.02})
                + "\n",
            )
            rec_ok = _cli_json(
                ["budget", "reconcile", "--statement", str(match), "--json"],
                root,
                0,
                "A3 budget reconcile match",
            )
            H.check(
                rec_ok["reconciled"] is True and rec_ok["ledger_cost_unknown_records"] == 0,
                f"A3 reconcile 匹配应 exit 0/reconciled：{rec_ok!r}",
            )
            H.check(
                len(rec_ok["providers"]) == 2 and all(p["matched"] for p in rec_ok["providers"]),
                f"A3 reconcile providers 应全部 matched：{rec_ok['providers']!r}",
            )
            H.check(rec_ok["statement_path"] == str(match), "A3 reconcile statement_path 错误")
            mismatch = H.write_text(
                root / "mismatch.jsonl",
                json.dumps({"provider": "seed-cli", "tokens": 100, "cost_usd": 0.0})
                + "\n"
                + json.dumps({"provider": "fake-cli", "tokens": 121, "cost_usd": 0.02})
                + "\n",
            )
            rec_bad = _cli_json(
                ["budget", "reconcile", "--statement", str(mismatch), "--json"],
                root,
                1,
                "A3 budget reconcile mismatch",
            )
            H.check(rec_bad["reconciled"] is False, "A3 reconcile 不匹配应 reconciled=false")
            p_fake = next(p for p in rec_bad["providers"] if p["provider"] == "fake-cli")
            H.check(
                p_fake["token_delta"] == 1 and p_fake["matched"] is False,
                f"A3 mismatch provider delta 错误：{p_fake!r}",
            )
            rec_custom = reconcile_statement(
                runs,
                root / "virtual-bill.bin",
                adapter=lambda path: [
                    {"provider": "seed-cli", "tokens": 100, "cost_usd": 0.0},
                    {"provider": "fake-cli", "tokens": 120, "cost_usd": 0.02},
                ],
            )
            H.check(
                rec_custom["reconciled"] is True
                and rec_custom["statement_path"].endswith("virtual-bill.bin"),
                f"A3 自定义 adapter 对账失败：{rec_custom!r}",
            )
            rec_audit = _audit_events(root, "budget.reconcile")
            H.check(
                len(rec_audit) >= 3 and all(r["actor"] == "cli" for r in rec_audit),
                f"A4 budget.reconcile 审计 actor 应 cli：{rec_audit!r}",
            )
            H.check(
                all(
                    "statement_path" in r["details"] and "reconciled" in r["details"]
                    for r in rec_audit
                ),
                "A4 budget.reconcile details 缺字段",
            )

            # ---- 封存后只读：CLI 查询/对账/评估不改封存 run 目录。
            snap = H.snapshot_tree(run_dir)
            _cli(["budget", "status", "--run", run_dir.name, "--json"], root, 0, "A4 sealed status")
            _cli(["budget", "ledger", "--json"], root, 0, "A4 sealed ledger")
            _cli(
                ["budget", "reconcile", "--statement", str(match), "--json"],
                root,
                0,
                "A4 sealed reconcile",
            )
            evaluate_budget(runs, policy=policy, run_id=run_dir.name)
            H.assert_snapshot_unchanged(
                snap, H.snapshot_tree(run_dir), "A4 封存 run 在预算 CLI/对账/评估后必须只读"
            )
            H.check(
                not any(p.name == "audit.jsonl" for p in run_dir.rglob("*")),
                "A4 审计不得写封存 run 目录",
            )
        finally:
            if thread.is_alive():
                thread.join(timeout=5)


# --------------------------------------------------------------------------- #
# A3: 四 scope 触发 / reject / warn / enabled=false
# --------------------------------------------------------------------------- #
def _scenario_budget_scopes_reject_warn_disabled() -> None:
    # ticket scope。
    with H.temp_work("se-verify-158k-scope-ticket-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(enabled=True, on_exceed="pause", ticket_tokens=100)
        cfg = _seeded_config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(
            idea="158k ticket scope", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")]
        )
        record_spend(
            runs,
            run_id=run_dir.name,
            ticket_id="T-A-a1-N_code",
            role="coder",
            tokens=100,
            policy=None,
        )
        result = orch.run_once()
        state = H.read_json(run_dir / "state.json")
        H.check(
            result is None and state["status"] == "paused",
            f"A3 ticket scope 应 paused：result={result!r} status={state['status']!r}",
        )
        task = next(t for t in state["tasks"] if t["id"] == "T-A")
        H.check(
            task["attempts"] == [] and task["attempt"] == 0 and executor.calls == [],
            "A3 ticket scope pause 不得耗 attempt/派发",
        )
        _wait_for(
            "ticket scope budget.pause",
            lambda: len(_audit_events(root, "budget.pause")) == 1,
            timeout=10,
        )
        H.check(
            _audit_events(root, "budget.pause")[0]["actor"] == "orchestrator",
            "A3 ticket scope pause 审计 actor 应 orchestrator",
        )

    # role scope。
    with H.temp_work("se-verify-158k-scope-role-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(enabled=True, on_exceed="pause", role_tokens=100)
        cfg = _seeded_config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(idea="158k role scope", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")])
        record_spend(
            runs, run_id=run_dir.name, ticket_id="SEED", role="coder", tokens=100, policy=None
        )
        result = orch.run_once()
        state = H.read_json(run_dir / "state.json")
        H.check(
            result is None and state["status"] == "paused" and executor.calls == [],
            "A3 role scope 应 paused 且不派发",
        )
        H.check(
            next(t for t in state["tasks"] if t["id"] == "T-A")["attempts"] == [],
            "A3 role scope pause 不得耗 attempt",
        )

    # global scope（另一 run 的 ledger 记录累计触发本 run）。
    with H.temp_work("se-verify-158k-scope-global-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(enabled=True, on_exceed="pause", global_tokens=100)
        cfg = _seeded_config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(
            idea="158k global scope", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")]
        )
        record_spend(
            runs, run_id="other-run-158k", ticket_id="OTHER", role="coder", tokens=100, policy=None
        )
        result = orch.run_once()
        state = H.read_json(run_dir / "state.json")
        H.check(
            result is None and state["status"] == "paused" and executor.calls == [],
            "A3 global scope 应跨 run 触发 pause",
        )
        H.check(len(_audit_events(root, "budget.pause")) == 1, "A3 global scope 应写 budget.pause")

    # reject（编码 attempt before_dispatch）：NEEDS_HUMAN + config_error + attempts 未增 + 不丢既有状态。
    with H.temp_work("se-verify-158k-reject-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(enabled=True, on_exceed="reject", run_tokens=100)
        cfg = _seeded_config(root, runs, policy)
        executor = FakeCodingExecutor(usage="none")

        def seed_reject(run_dir: Path) -> None:
            record_spend(
                runs, run_id=run_dir.name, ticket_id="SEED", role="seed", tokens=100, policy=None
            )

        orch = _orchestrator(runs, cfg, executor=executor, on_started=seed_reject)
        run_dir = orch.run_to_completion("158k reject")
        state, manifest, events = _contracts(run_dir)
        H.check(executor.calls == [], f"A3 reject 不得派发编码票：{executor.calls!r}")
        H.check(
            state["status"] == "needs_human" and not manifest["sealed_at"],
            f"A3 reject 应 needs_human 且未封存：{state['status']!r}",
        )
        task = next(t for t in state["tasks"] if t["id"] == "T1.1")
        H.check(
            task["status"] == "NEEDS_HUMAN" and task["attempts"] == [] and task["attempt"] == 0,
            f"A3 reject 应 NEEDS_HUMAN 且不耗 attempt：{task!r}",
        )
        errs = [e for e in events if e["event"] == "config_error"]
        H.check(
            len(errs) == 1
            and errs[0].get("phase") == "dispatch"
            and "budget" in str(errs[0].get("code", "")).lower()
            and errs[0].get("task_id") == "T1.1",
            f"A3 reject config_error 异常：{errs!r}",
        )
        H.check(
            not any(
                e["event"] == "ticket_dispatched" and e.get("task_id") == "T1.1" for e in events
            ),
            "A3 reject 不得 dispatch 编码票",
        )
        planning = [t for t in state["tasks"] if t["id"] != "T1.1"]
        H.check(
            len(planning) == 9
            and all(t["status"] == "DONE" and len(t["attempts"]) == 1 for t in planning),
            "A3 reject 不得丢失既有任务/attempt 记录",
        )
        H.check(
            len(state["tickets"]) >= 9 and all(t["status"] == "DONE" for t in state["tickets"]),
            "A3 reject 不得丢失既有 tickets",
        )
        rej = _audit_events(root, "budget.reject")
        H.check(
            len(rej) == 1
            and rej[0]["actor"] == "orchestrator"
            and rej[0]["run_id"] == run_dir.name,
            f"A3 reject 审计异常：{rej!r}",
        )
        H.check(_audit_events(root, "budget.pause") == [], "A3 reject 不应有 budget.pause")

    # warn：超限只告警、继续完成并封存。
    with H.temp_work("se-verify-158k-warn-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(enabled=True, on_exceed="warn", run_tokens=100)
        cfg = _seeded_config(root, runs, policy)
        executor = FakeCodingExecutor(tokens=10, cost=0.01, provider="fake-cli", model="fake-model")

        def seed_warn(run_dir: Path) -> None:
            record_spend(
                runs,
                run_id=run_dir.name,
                ticket_id="SEED",
                role="seed",
                tokens=120,
                cost_usd=0.0,
                provider="seed-cli",
                policy=policy,
            )

        orch = _orchestrator(runs, cfg, executor=executor, on_started=seed_warn)
        run_dir = orch.run_to_completion("158k warn")
        state, manifest, events = _contracts(run_dir)
        H.check(
            state["status"] == "completed" and bool(manifest["sealed_at"]),
            f"A3 warn 应继续完成封存：{state['status']!r}",
        )
        task = next(t for t in state["tasks"] if t["id"] == "T1.1")
        H.check(
            task["status"] == "DONE" and [a["outcome"] for a in task["attempts"]] == ["PASS"],
            f"A3 warn 后编码票应 PASS：{task!r}",
        )
        H.check(executor.calls == ["T1.1-a1-N_code"], "A3 warn 后应正常派发一次")
        H.check(
            any(r["event"] == "budget.exceeded" for r in _audit(root)),
            "A3 warn 场景应已有 budget.exceeded 告警审计",
        )
        H.check(
            _audit_events(root, "budget.pause") == []
            and _audit_events(root, "budget.reject") == [],
            "A3 warn 不应 pause/reject",
        )
        H.check(
            not any(e["event"] == "run_status_changed" and e.get("to") == "paused" for e in events),
            "A3 warn 不应出现 paused 事件",
        )
        H.check(
            sum(r["tokens"] for r in load_ledger(runs)) == 130, "A3 warn 场景 usage 应入账 120+10"
        )

    # enabled=false 全关：超限也不拦、不记账、不写审计。
    with H.temp_work("se-verify-158k-disabled-") as root:
        runs = root / "runs"
        policy = BudgetPolicy(
            enabled=False,
            on_exceed="reject",
            run_tokens=1,
            ticket_tokens=1,
            role_tokens=1,
            global_tokens=1,
        )
        cfg = _seeded_config(root, runs, policy)
        executor = SeedExecutor()
        orch = _orchestrator(runs, cfg, executor=executor)
        run_dir = orch.start(idea="158k disabled", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")])
        record_spend(
            runs, run_id=run_dir.name, ticket_id="SEED", role="coder", tokens=100, policy=None
        )
        result = orch.run_once()
        state = H.read_json(run_dir / "state.json")
        H.check(
            result is not None and result.get("outcome") == "PASS",
            f"A3 enabled=false 应正常派发：{result!r}",
        )
        H.check(
            executor.calls == ["T-A-a1-N_code"] and state["status"] == "running",
            "A3 enabled=false 不得 pause/reject",
        )
        H.check(len(load_ledger(runs)) == 1, "A3 enabled=false 不得追加账本")
        H.check(
            [r for r in _audit(root) if r["event"].startswith("budget.")] == [],
            "A3 enabled=false 不得写 budget.* 审计",
        )


# --------------------------------------------------------------------------- #
# A4: 审计 actor 区分 + 自动清理（真 se run CLI）+ 封存只读 + 停 run 不被扫
# --------------------------------------------------------------------------- #
def _scenario_auto_clean_audit_actors() -> None:
    with H.temp_work("se-verify-158k-auto-") as root:
        runs = root / "runs"
        H.make_run(runs, "old-auto", sealed_at=_ago(40), payload_bytes=64)
        # 停住的 run（paused 且 sealed）：任何清理都不得把它当作可清理 run。
        stopped = H.make_run(runs, "stopped-run", status="paused", sealed_at=_ago(20), tasks=[])
        harness = H.write_fake_harness(root)
        H.write_se_toml(
            root / "se.toml",
            retention={"enabled": True, "max_bytes": 1},
            paths={"runs_dir": "runs"},
            harness={
                "default": "claude",
                "claude_bin": sys.executable,
                "claude_args": [str(harness)],
            },
            run={"tick_interval_ms": 20, "max_concurrency": 1},
        )
        # 真 `se run --idea` CLI（真实子进程）：完成为 completed+sealed，并触发末尾自动清理。
        result = H.run_cli_subprocess(["run", "--idea", "158k auto clean"], cwd=root, timeout=300)
        H.assert_no_traceback(result, "A4 se run --idea (subprocess)")
        H.check(result.returncode == 0, f"A4 se run --idea 应 exit 0：{result.summary()}")
        run_id = result.stdout.strip()
        H.check(
            bool(run_id) and "\n" not in run_id,
            f"A4 se run --idea 应只打印 run-id：{result.stdout!r}",
        )
        run_dir = runs / run_id
        H.check(run_dir.is_dir(), f"A4 打印的 run-id 应存在：{run_dir}")
        state, manifest, events = _contracts(run_dir)
        H.check(
            state["status"] == "completed" and bool(manifest["sealed_at"]),
            f"A4 自动清理场景 run 应 completed+sealed：{state['status']!r}",
        )
        H.check(run_dir.is_dir(), "A4 自动清理不得删除当前 run")
        H.check(not (runs / "old-auto").exists(), "A4 自动清理应删除旧 run old-auto")
        auto_deletes = _audit_events(root, "retention.delete")
        H.check(
            len(auto_deletes) == 1
            and auto_deletes[0]["actor"] == "auto"
            and auto_deletes[0]["run_id"] == "old-auto",
            f"A4 自动清理应写 retention.delete（actor=auto）：{auto_deletes!r}",
        )
        H.check(
            auto_deletes[0]["details"].get("actor") == "auto", "A4 自动清理 details.actor 应为 auto"
        )
        H.check(
            not any(p.name == "audit.jsonl" for p in run_dir.rglob("*")),
            "A4 审计不得写当前 run 目录",
        )
        snap = H.snapshot_tree(run_dir)

        # CLI pin 当前 run → actor=cli。
        pin = _cli(
            ["retention", "pin", run_id, "--reason", "current"], root, 0, "A4 pin current run"
        )
        H.check(pin.stdout.strip(), "A4 pin 应有输出")
        H.check(
            _audit_events(root, "retention.pin")[-1]["actor"] == "cli", "A4 pin 审计 actor 应 cli"
        )
        H.assert_snapshot_unchanged(snap, H.snapshot_tree(run_dir), "A4 pin 不得改封存 run 目录")

        # 种子路径预算 pause（另一 run）→ actor=orchestrator。
        budget_cfg = load_config(
            H.write_se_toml(
                root / "budget.toml",
                budget={
                    "enabled": True,
                    "on_exceed": "pause",
                    "run_tokens": 100,
                    "warn_percent": 80,
                },
                paths={"runs_dir": str(runs)},
            )
        )
        executor = SeedExecutor()
        orch = _orchestrator(runs, budget_cfg, executor=executor)
        seed_dir = orch.start(
            idea="158k audit orchestrator", tickets=[_seed_ticket("T-A-a1-N_code", "T-A")]
        )
        record_spend(
            runs,
            run_id=seed_dir.name,
            ticket_id="T-A-a1-N_code",
            role="coder",
            tokens=100,
            policy=None,
        )
        st = orch.run_once()
        H.check(
            st is None and H.read_json(seed_dir / "state.json")["status"] == "paused",
            "A4 种子路径预算应 paused",
        )
        _wait_for(
            "orchestrator budget.pause",
            lambda: len(_audit_events(root, "budget.pause")) == 1,
            timeout=10,
        )
        H.check(
            _audit_events(root, "budget.pause")[0]["actor"] == "orchestrator",
            "A4 budget.pause 审计 actor 应 orchestrator",
        )
        H.assert_snapshot_unchanged(
            snap, H.snapshot_tree(run_dir), "A4 其它 run 的预算暂停不得改封存 run"
        )

        # 审计 actor 三态 + 事件路径 + CLI audit 输出。
        audits = _audit(root)
        actors = {r["actor"] for r in audits}
        H.check(
            {"cli", "auto", "orchestrator"} <= actors,
            f"A4 审计应区分 cli/auto/orchestrator：{sorted(actors)}",
        )
        H.check(
            {r["event"] for r in audits} >= {"retention.delete", "retention.pin", "budget.pause"},
            f"A4 审计事件不全：{[r['event'] for r in audits]}",
        )
        H.check(
            all(r.get("schema_version") == "ops-audit/1" for r in audits),
            "A4 治理审计应全为 ops-audit/1",
        )
        audit_cli = _cli_json(
            ["retention", "audit", "--json"], root, 0, "A4 retention audit --json"
        )
        H.check(audit_cli == audits, "A4 retention audit --json 应等于 .se/audit.jsonl 内容")
        H.check(
            not any(p.name == "audit.jsonl" for p in runs.rglob("*")),
            "A4 审计文件只能在 .se/audit.jsonl",
        )
        H.assert_snapshot_unchanged(snap, H.snapshot_tree(run_dir), "A4 审计查询后封存 run 仍只读")

        # 停住的 run 不被 plan 扫为可清理；封存 run 与 paused/unsealed run 都不进 eligible。
        plan = plan_retention(
            runs, policy=RetentionPolicy(max_age_days=1), now=datetime.now(timezone.utc)
        )
        skip_map = {i["run_id"]: i["reason"] for i in plan["skipped"]}
        H.check(
            skip_map.get("stopped-run") == "status-not-terminal",
            f"A4 停住的 sealed run 应 skip status-not-terminal：{skip_map!r}",
        )
        H.check(
            skip_map.get(seed_dir.name) == "unsealed",
            f"A4 未封存的预算 paused run 应 skip unsealed：{skip_map!r}",
        )
        H.check(
            plan["eligible"] == [],
            f"A4 停住/未封存/刚封存 run 都不得进入 eligible：{plan['eligible']!r}",
        )
        H.check(
            stopped.is_dir() and (seed_dir / "state.json").is_file(),
            "A4 停住的 run 不得被 plan 改动/删除",
        )


# --------------------------------------------------------------------------- #
# A2: 失败清理可重跑（真 CLI + 文件锁）
# --------------------------------------------------------------------------- #
def _scenario_apply_failure_retry() -> None:
    with H.temp_work("se-verify-158k-retry-") as root:
        runs = root / "runs"
        H.write_se_toml(
            root / "se.toml",
            retention={"enabled": True, "max_age_days": 1},
            paths={"runs_dir": "runs"},
        )
        H.make_run(runs, "retry1", sealed_at=_ago(40), payload_bytes=32)
        locked = H.make_run(runs, "retry2", sealed_at=_ago(30), payload_bytes=32)
        handle = open(locked / "artifacts" / "report.md", "r", encoding="utf-8")
        try:
            first = _cli_json(
                ["retention", "apply", "--yes", "--json"], root, 1, "A2 apply failure exit 1"
            )
        finally:
            handle.close()
        H.check(
            set(first["deleted"]) == {"retry1"},
            f"A2 单项失败时其余应继续删除：{first['deleted']!r}",
        )
        H.check(
            len(first["failed"]) == 1 and first["failed"][0]["run_id"] == "retry2",
            f"A2 失败项应进 failed：{first['failed']!r}",
        )
        H.check("retry2" in str(first["failed"][0].get("error")), "A2 failed.error 应可读")
        H.check(locked.is_dir() and not (runs / "retry1").exists(), "A2 失败项应保留、成功项应删除")
        H.check(
            len(_audit_events(root, "retention.failed")) == 1
            and _audit_events(root, "retention.failed")[0]["run_id"] == "retry2",
            "A4 失败项应写 retention.failed 审计",
        )
        H.check(
            [r["run_id"] for r in _audit_events(root, "retention.delete")] == ["retry1"],
            "A4 成功项应写 retention.delete",
        )

        # 重跑：失败项仍 eligible 且可成功删除（幂等/可恢复）。
        second = _cli_json(
            ["retention", "apply", "--yes", "--json"], root, 0, "A2 apply retry exit 0"
        )
        H.check(
            second["deleted"] == ["retry2"] and second["failed"] == [],
            f"A2 重跑应删除 retry2：{second!r}",
        )
        H.check(not locked.exists() and runs.is_dir(), "A2 重跑后 retry2 应删除且 runs_dir 仍在")
        H.check(
            len(_audit_events(root, "retention.delete")) == 2, "A4 重跑成功应追加 retention.delete"
        )
        plan = _cli_json(["retention", "plan", "--json"], root, 0, "A2 plan after retry")
        H.check(plan["eligible"] == [], f"A2 重跑后不应再有 eligible：{plan['eligible']!r}")


# --------------------------------------------------------------------------- #
# A4/A5: doc_check + D-098 变异/门禁证据
# --------------------------------------------------------------------------- #
def _scenario_doc_check_and_evidence() -> None:
    proc = subprocess.run(
        [sys.executable, str(H.REPO / "tools" / "doc_check.py")],
        cwd=str(H.REPO),
        env=H.cli_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    H.check(
        proc.returncode == 0, f"A4 doc_check 应 exit 0，实际 {proc.returncode}\n{output[-1200:]}"
    )
    H.check(
        "0 个 ERROR" in output and "Traceback" not in output,
        f"A4 doc_check 应为 0 ERROR：{output[-500:]!r}",
    )

    devlog_all = (H.REPO / "DEVLOG.md").read_text(encoding="utf-8")
    devlog_lines = devlog_all.splitlines()
    starts = [i for i, line in enumerate(devlog_lines) if line.startswith("## ") and "158" in line]
    if not starts:
        starts = [
            i for i, line in enumerate(devlog_lines) if line.startswith("#") and "158" in line
        ]
    devlog = "\n".join(devlog_lines[starts[-1] :]) if starts else ""
    H.check(bool(devlog), "A4 DEVLOG.md 应有 #158 段")
    for word in (
        "D-098",
        "变异",
        "sha256",
        "门禁",
        "QA",
        "pytest",
        "ruff",
        "mypy",
        "passed",
        "doc_check",
    ):
        H.check(word in devlog, f"A4 DEVLOG 应记录全量门禁/D-098 变异证据（缺 {word!r}）")
    H.check("红" in devlog and "绿" in devlog, "A4 DEVLOG 应记录变异打红/回绿")
    H.check("改坏" in devlog or "改回" in devlog or "恢复" in devlog, "A4 DEVLOG 应记录变异后恢复")
    H.check("158k" in devlog, "A4 DEVLOG 应覆盖 158k")
    H.check("D-111" in devlog and "D-118" in devlog, "A4 DEVLOG 应记录 ADR 编号")


SCENARIOS = [
    (
        "A1/A2 多 run：plan 只读 → apply 删除 → archive → restore → 保护项/普通文件不动",
        _scenario_retention_multirun_e2e,
    ),
    (
        "A2/A4 se gc --older-than/--all-sealed 契约与退出码（corrupt=1、缺 --yes=2）",
        _scenario_gc_e2e,
    ),
    (
        "A3 预算 run scope：pause → 宽限 → 再 pause → 完成；status/ledger/reconcile CLI + adapter",
        _scenario_budget_pause_grace_cli_e2e,
    ),
    (
        "A3 四 scope（ticket/role/global）+ reject + warn + enabled=false",
        _scenario_budget_scopes_reject_warn_disabled,
    ),
    (
        "A4 自动清理真 se run CLI + 审计 actor 三态 + 封存只读 + 停住 run 不被扫",
        _scenario_auto_clean_audit_actors,
    ),
    ("A2 失败清理可重跑（文件锁 → failed → 重跑删除）", _scenario_apply_failure_retry),
    ("A4/A5 doc_check 0 ERROR + D-098 变异/门禁证据", _scenario_doc_check_and_evidence),
]


def main() -> int:
    return H.run_scenarios("#158k", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
