#!/usr/bin/env python3
"""#158c 独立验收：保留策略判定与 dry-run 报告 ``retention-plan/1``（D-098）。

覆盖 BACKLOG 158c 的 A1–A6：报告形状/只读、直接子目录扫描边界与 symlink/
hidden、全部保护规则、TTL 边界与 age 字段、keep_recent/max_runs/max_bytes
上限与 reasons 叠加、totals 不变式与 skip reason 闭集。
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import _governance_158_helper as H

T0 = H.utc(2026, 6, 1, 0, 0, 0)
CLOSED_SKIP_REASONS = {
    "manifest-unreadable",
    "unsealed",
    "sealed-at-invalid",
    "state-unreadable",
    "status-not-terminal",
    "needs-human",
    "pinned",
    "protected",
    "kept-recent",
    "within-ttl",
    "retained",
    "symlink",
    "hidden",
}
ELIGIBLE_REASONS = {"ttl", "max-runs", "max-bytes"}
_SEEN_SKIP: set[str] = set()
_SEEN_ELIGIBLE: set[str] = set()


def _sealed(days: float = 10.0) -> str:
    return H.iso_utc(T0 - timedelta(days=days))


def _retention() -> Any:
    import se.retention as retention

    return retention


def _validate_report(report: dict[str, Any], runs_dir: Path) -> None:
    retention = _retention()
    H.check(isinstance(report, dict), "A1 plan_retention 必须返回 dict")
    H.check(
        set(report)
        == {
            "schema_version",
            "generated_at",
            "runs_dir",
            "ops_dir",
            "dry_run",
            "policy",
            "scanned",
            "eligible",
            "skipped",
            "totals",
        },
        f"A1 报告顶层字段集不符：{sorted(report)}",
    )
    H.check(
        report["schema_version"] == "retention-plan/1",
        f"A1 schema_version 错误：{report['schema_version']!r}",
    )
    H.check(report["dry_run"] is True, "A1 报告 dry_run 必为 True")
    H.check(
        report["runs_dir"] == str(runs_dir.resolve()),
        f"A1 runs_dir 应为绝对路径 str：{report['runs_dir']!r}",
    )
    H.check(
        report["ops_dir"] == str(runs_dir.resolve().parent / ".se"),
        f"A1 ops_dir 应为 <runs_dir parent>/.se：{report['ops_dir']!r}",
    )
    generated = H.parse_iso(str(report["generated_at"]))
    H.check(
        generated.utcoffset() == timedelta(0),
        f"A1 generated_at 必须 UTC：{report['generated_at']!r}",
    )
    H.check(
        str(report["generated_at"]).endswith("Z"),
        f"A1 generated_at 应为 Z 形式：{report['generated_at']!r}",
    )
    policy = report["policy"]
    H.check(isinstance(policy, dict), "A1 policy 应为 dict")
    H.check(
        set(policy) == set(dataclasses.asdict(retention.RetentionPolicy())),
        f"A1 policy 应含全部字段：{sorted(policy)}",
    )
    H.check(
        report["scanned"] == len(report["eligible"]) + len(report["skipped"]),
        "A2 scanned 必须等于 eligible+skipped",
    )
    H.check(
        report["scanned"] == len(report["eligible"]) + len(report["skipped"]), "A6 scanned 不变式"
    )
    H.check(
        isinstance(report["eligible"], list) and isinstance(report["skipped"], list),
        "A1 eligible/skipped 应为数组",
    )
    # skipped 按 run_id 升序；eligible 按 (sealed_at, run_id) 从旧到新。
    skip_ids = [item["run_id"] for item in report["skipped"]]
    H.check(skip_ids == sorted(skip_ids), f"A2 skipped 应按 run_id 稳定排序：{skip_ids}")
    for item in report["skipped"]:
        H.check(set(item) >= {"run_id", "reason"}, f"A6 skipped 项至少含 run_id/reason：{item!r}")
        H.check(
            item["reason"] in CLOSED_SKIP_REASONS, f"A6 skip reason 不在闭集：{item['reason']!r}"
        )
        _SEEN_SKIP.add(item["reason"])
    keys: list[tuple[datetime, str]] = []
    for item in report["eligible"]:
        H.check(
            set(item)
            == {"run_id", "status", "sealed_at", "age_days", "bytes", "reasons", "action"},
            f"A5 eligible 项字段集不符：{sorted(item)}",
        )
        H.check(
            item["action"] in {"delete", "archive"}, f"A5 eligible.action 非法：{item['action']!r}"
        )
        H.check(
            isinstance(item["reasons"], list) and item["reasons"],
            f"A5 eligible.reasons 非空数组：{item!r}",
        )
        H.check(
            len(set(item["reasons"])) == len(item["reasons"]),
            f"A5 reasons 应去重：{item['reasons']!r}",
        )
        order = ["ttl", "max-runs", "max-bytes"]
        H.check(
            item["reasons"] == [r for r in order if r in item["reasons"]],
            f"A5 reasons 必须固定顺序 ttl,max-runs,max-bytes：{item['reasons']!r}",
        )
        for reason in item["reasons"]:
            H.check(reason in ELIGIBLE_REASONS, f"A5 非法 eligible reason：{reason!r}")
            _SEEN_ELIGIBLE.add(reason)
        H.check(
            isinstance(item["bytes"], int) and item["bytes"] >= 0,
            f"A5 eligible.bytes 非法：{item['bytes']!r}",
        )
        keys.append((H.parse_iso(item["sealed_at"]), item["run_id"]))
    H.check(keys == sorted(keys), f"A2 eligible 应按 (sealed_at, run_id) 从旧到新：{keys}")
    totals = report["totals"]
    H.check(
        set(totals)
        == {
            "runs",
            "bytes",
            "eligible_runs",
            "eligible_bytes",
            "kept_runs",
            "kept_bytes",
            "after_runs",
            "after_bytes",
            "over_capacity",
        },
        f"A6 totals 字段集不符：{sorted(totals)}",
    )
    eligible_bytes = sum(item["bytes"] for item in report["eligible"])
    H.check(totals["runs"] == report["scanned"], "A6 totals.runs != scanned")
    H.check(totals["eligible_runs"] == len(report["eligible"]), "A6 totals.eligible_runs 不符")
    H.check(totals["eligible_bytes"] == eligible_bytes, "A6 totals.eligible_bytes 不符")
    H.check(totals["kept_runs"] == totals["runs"] - totals["eligible_runs"], "A6 kept_runs 不变式")
    H.check(
        totals["kept_bytes"] == totals["bytes"] - totals["eligible_bytes"], "A6 kept_bytes 不变式"
    )
    H.check(totals["after_runs"] == totals["kept_runs"], "A6 after_runs 应为 runs-eligible")
    H.check(totals["after_bytes"] == totals["kept_bytes"], "A6 after_bytes 应为 bytes-eligible")
    H.check(isinstance(totals["over_capacity"], bool), "A6 over_capacity 应为 bool")
    json.dumps(report, ensure_ascii=False)  # 必须 JSON 可序列化


def _plan(runs_dir: Path, **kwargs: Any) -> dict[str, Any]:
    retention = _retention()
    report = retention.plan_retention(runs_dir, **kwargs)
    _validate_report(report, runs_dir)
    return report


def _by_id(report: dict[str, Any], key: str = "skipped") -> dict[str, dict[str, Any]]:
    return {item["run_id"]: item for item in report[key]}


def _scenario_report_default_and_readonly() -> None:
    retention = _retention()
    H.check(
        getattr(retention, "RETENTION_PLAN_SCHEMA_VERSION", None) == "retention-plan/1",
        f"A1 RETENTION_PLAN_SCHEMA_VERSION 应为 retention-plan/1，实际 {getattr(retention, 'RETENTION_PLAN_SCHEMA_VERSION', None)!r}",
    )
    H.check(
        "plan_retention" in (getattr(retention, "__all__", ()) or ()),
        "A1 se.retention.__all__ 应导出 plan_retention",
    )
    H.check(
        "RETENTION_PLAN_SCHEMA_VERSION" in (getattr(retention, "__all__", ()) or ()),
        "A1 __all__ 应导出 RETENTION_PLAN_SCHEMA_VERSION",
    )
    with H.temp_work("se-verify-158c-report-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "run-old", sealed_at=H.iso_utc(T0 - timedelta(days=40)))
        H.make_run(runs_dir, "run-new", sealed_at=H.iso_utc(T0 - timedelta(days=2)))
        before = H.snapshot_tree(root)
        report = _plan(runs_dir, now=T0)
        H.check(
            report["generated_at"] == "2026-06-01T00:00:00Z",
            f"A1 generated_at 应为 now 的 UTC Z：{report['generated_at']!r}",
        )
        H.check(
            report["policy"] == dataclasses.asdict(retention.RetentionPolicy()),
            f"A1 policy=None 应为默认策略：{report['policy']!r}",
        )
        H.check(report["eligible"] == [], f"A1 默认策略不应清理任何 run：{report['eligible']!r}")
        H.check(
            [item["run_id"] for item in report["skipped"]] == ["run-new", "run-old"],
            f"A1 默认 skipped 排序异常：{report['skipped']!r}",
        )
        H.check(
            all(item["reason"] == "retained" for item in report["skipped"]),
            f"A6 ttl=0 且无其它规则应 skip retained：{report['skipped']!r}",
        )
        H.check(
            report["totals"]["runs"] == 2 and report["totals"]["eligible_runs"] == 0,
            "A6 默认 totals 异常",
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A1 plan_retention 必须只读（文件内容+mtime 不变）"
        )
        H.check(not (root / ".se").exists(), "A1 plan_retention 不应创建 .se（含审计）")
        H.check(
            H.dir_entries(root) == ["runs"],
            f"A1 plan_retention 不应创建额外文件/目录：{H.dir_entries(root)}",
        )
        H.check(
            H.dir_entries(runs_dir) == ["run-new", "run-old"],
            "A1 plan_retention 不应改动 runs_dir 内容",
        )

        # policy 显式传入 → report.policy 为全部字段；action 随 archive 切换。
        policy = retention.RetentionPolicy(max_age_days=1, archive=True)
        report = _plan(runs_dir, policy=policy, now=T0)
        H.check(
            report["policy"] == dataclasses.asdict(policy),
            f"A1 report.policy 未回显全部字段：{report['policy']!r}",
        )
        H.check(
            [item["run_id"] for item in report["eligible"]] == ["run-old", "run-new"],
            f"A1 archive 策略 eligible 异常：{report['eligible']!r}",
        )
        H.check(
            all(item["action"] == "archive" for item in report["eligible"]),
            "A5 archive=True 时 eligible.action 应为 archive",
        )
        H.check(
            all(item["reasons"] == ["ttl"] for item in report["eligible"]),
            "A4 老 run 应因 ttl 入选",
        )

        # now 的三种形态：ISO（带偏移）、naive datetime、aware datetime 等价。
        iso_off = _plan(
            runs_dir,
            policy=retention.RetentionPolicy(max_age_days=1),
            now="2026-06-01T08:00:00+08:00",
        )
        naive = _plan(
            runs_dir,
            policy=retention.RetentionPolicy(max_age_days=1),
            now=datetime(2026, 6, 1, 0, 0, 0),
        )
        aware = _plan(
            runs_dir,
            policy=retention.RetentionPolicy(max_age_days=1),
            now=datetime(2026, 6, 1, 0, 0, 0, tzinfo=timezone.utc),
        )
        H.check(
            iso_off["generated_at"] == "2026-06-01T00:00:00Z",
            f"A1 now ISO 偏移归一化错误：{iso_off['generated_at']!r}",
        )
        H.check(naive["generated_at"] == "2026-06-01T00:00:00Z", "A1 naive datetime 应视为 UTC")
        H.check(aware["generated_at"] == "2026-06-01T00:00:00Z", "A1 aware datetime 应转 UTC")
        H.check(
            iso_off["eligible"] == naive["eligible"] == aware["eligible"],
            "A1 三种 now 形态的 eligible 应一致",
        )
        # now=None：generated_at 为当前 UTC 时间。
        near = datetime.now(timezone.utc)
        report = _plan(runs_dir, policy=retention.RetentionPolicy())
        delta = abs((H.parse_iso(report["generated_at"]) - near).total_seconds())
        H.check(delta < 120, f"A1 now=None 的 generated_at 应接近当前 UTC 时间：delta={delta}s")


def _scenario_scan_boundary() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158c-scan-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "r-old", sealed_at=H.iso_utc(T0 - timedelta(days=20)))
        # 隐藏目录（自身看起来像合法 old run）→ hidden，不入选。
        hidden = H.make_run(runs_dir, ".hidden-run", sealed_at=H.iso_utc(T0 - timedelta(days=20)))
        H.write_text(runs_dir / "notes.txt", "ordinary file, not a run\n")
        # 非 run 的直接子目录：缺 manifest → manifest-unreadable；其中的内层 run 不得单独扫描。
        nested = runs_dir / "group"
        nested.mkdir(parents=True, exist_ok=True)
        H.make_run(nested, "inner", sealed_at=H.iso_utc(T0 - timedelta(days=20)))
        # 直接子目录里的非 run 目录（无 manifest）→ manifest-unreadable，不被递归。
        H.write_text(runs_dir / "r-old" / "nested-extra" / "junk.txt", "not a run\n")
        # junction / symlink 指向外部合法 old run：不得跟随、不得入选，外部目标保持原样。
        outside = root / "outside-target"
        H.make_run(outside, "inside-outside", sealed_at=H.iso_utc(T0 - timedelta(days=20)))
        link = runs_dir / "link-run"
        made = H.make_dir_link(link, outside)
        H.check(made, "A2 夹具未能创建 symlink/junction（Windows 需 mklink /J 可用）")
        H.check(H.is_link_like(link), f"A2 夹具 {link} 应被识别为 symlink/junction")
        outside_snapshot = H.snapshot_tree(outside)
        before = H.snapshot_tree(root)

        report = _plan(runs_dir, policy=retention.RetentionPolicy(max_age_days=1), now=T0)
        _ = hidden
        H.check(
            [item["run_id"] for item in report["eligible"]] == ["r-old"],
            f"A2 只有直接子目录 r-old 应入选：{report['eligible']!r}",
        )
        H.check(
            report["scanned"] == 4,
            f"A2 scanned 应为 4 个直接子目录（r-old/.hidden-run/group/link-run），实际 {report['scanned']}",
        )
        skipped = _by_id(report)
        H.check(
            skipped.get(".hidden-run", {}).get("reason") == "hidden",
            f"A2 隐藏目录应 skip hidden：{skipped.get('.hidden-run')!r}",
        )
        H.check(
            skipped.get("group", {}).get("reason") == "manifest-unreadable",
            f"A2 非 run 结构目录应 manifest-unreadable：{skipped.get('group')!r}",
        )
        H.check(
            skipped.get("link-run", {}).get("reason") == "symlink",
            f"A2 symlink/junction 应 skip symlink：{skipped.get('link-run')!r}",
        )
        H.check(
            "notes.txt" not in skipped
            and "notes.txt" not in {i["run_id"] for i in report["eligible"]},
            "A2 普通文件不应被当作 run 扫描",
        )
        H.check(
            "inner" not in skipped and "inner" not in {i["run_id"] for i in report["eligible"]},
            "A2 不得递归到内层 run 目录",
        )
        H.check(
            report["scanned"] == len(report["eligible"]) + len(report["skipped"]),
            "A2 scanned != eligible+skipped",
        )
        H.assert_snapshot_unchanged(
            outside_snapshot, H.snapshot_tree(outside), "A2 plan 不得触碰 symlink 指向的外部目录"
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A2 plan 必须只读（含隐藏/嵌套/symlink 场景）"
        )
        H.check((runs_dir / "notes.txt").is_file(), "A2 普通文件不得被删除")

        # runs_dir 不存在 → FileNotFoundError；是文件 → NotADirectoryError 或 ValueError。
        H.expect_raises(
            FileNotFoundError,
            lambda: retention.plan_retention(root / "missing-runs", now=T0),
            "A2 runs_dir 不存在应抛 FileNotFoundError",
        )
        H.expect_raises(
            (NotADirectoryError, ValueError),
            lambda: retention.plan_retention(runs_dir / "notes.txt", now=T0),
            "A2 runs_dir 是文件应抛 NotADirectoryError 或 ValueError",
        )


def _scenario_protections() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158c-protect-") as root:
        runs_dir = root / "runs"
        old = H.iso_utc(T0 - timedelta(days=30))
        expected_skip: dict[str, str] = {}

        # manifest 类
        d = runs_dir / "p-man-missing"
        d.mkdir(parents=True)
        H.make_run(runs_dir, "p-man-missing", sealed_at=old)  # 先建，再删 manifest
        (d / "manifest.json").unlink()
        expected_skip["p-man-missing"] = "manifest-unreadable"
        H.make_run(runs_dir, "p-man-bad", sealed_at=old, manifest_payload="{not json")
        expected_skip["p-man-bad"] = "manifest-unreadable"
        H.make_run(runs_dir, "p-man-list", sealed_at=old, manifest_payload=["not", "object"])
        expected_skip["p-man-list"] = "manifest-unreadable"
        H.make_run(runs_dir, "p-man-scalar", sealed_at=old, manifest_payload='"a string"')
        expected_skip["p-man-scalar"] = "manifest-unreadable"
        H.make_run(
            runs_dir,
            "p-sealed-missing",
            sealed_at=old,
            manifest_payload={"run_id": "p-sealed-missing"},
        )
        expected_skip["p-sealed-missing"] = "unsealed"
        H.make_run(runs_dir, "p-sealed-null", sealed_at=None)
        expected_skip["p-sealed-null"] = "unsealed"
        H.make_run(runs_dir, "p-sealed-empty", sealed_at="")
        expected_skip["p-sealed-empty"] = "unsealed"
        H.make_run(runs_dir, "p-sealed-int", sealed_at=123)
        # #62 契约：非字符串（int/bool/list/object）sealed_at 视作非法 → sealed-at-invalid。
        expected_skip["p-sealed-int"] = "sealed-at-invalid"
        H.make_run(runs_dir, "p-sealed-invalid", sealed_at="yesterday-at-noon")
        expected_skip["p-sealed-invalid"] = "sealed-at-invalid"
        # state 类
        s = H.make_run(runs_dir, "p-state-missing", sealed_at=old)
        (s / "state.json").unlink()
        expected_skip["p-state-missing"] = "state-unreadable"
        H.make_run(runs_dir, "p-state-bad", sealed_at=old, state_payload="{oops")
        expected_skip["p-state-bad"] = "state-unreadable"
        H.make_run(runs_dir, "p-state-list", sealed_at=old, state_payload="[]")
        expected_skip["p-state-list"] = "state-unreadable"
        for status, rid in (
            ("running", "p-status-running"),
            ("paused", "p-status-paused"),
            ("needs_human", "p-status-needs-human"),
        ):
            H.make_run(runs_dir, rid, status=status, sealed_at=old, tasks=[])
            expected_skip[rid] = "status-not-terminal"
        # 状态缺失 → 非终态
        H.make_run(
            runs_dir,
            "p-status-missing",
            sealed_at=old,
            state_payload={"run_id": "p-status-missing", "tasks": []},
        )
        expected_skip["p-status-missing"] = "status-not-terminal"
        # NEEDS_HUMAN task
        H.make_run(
            runs_dir,
            "p-needs-human",
            sealed_at=old,
            tasks=[{"id": "T1", "status": "DONE"}, {"id": "T2", "status": "NEEDS_HUMAN"}],
        )
        expected_skip["p-needs-human"] = "needs-human"
        H.make_run(
            runs_dir,
            "p-needs-human-failed",
            status="failed",
            sealed_at=old,
            tasks=[{"id": "T1", "status": "NEEDS_HUMAN"}],
        )
        expected_skip["p-needs-human-failed"] = "needs-human"
        # pinned / protected / 两者
        H.make_run(runs_dir, "p-pinned", sealed_at=old)
        H.make_run(runs_dir, "p-protected", sealed_at=old)
        H.make_run(runs_dir, "p-both", sealed_at=old)
        retention.pin_run(runs_dir, "p-pinned", reason="keep", now=T0)
        retention.pin_run(runs_dir, "p-both", reason="keep", now=T0)
        expected_skip["p-pinned"] = "pinned"
        expected_skip["p-protected"] = "protected"
        expected_skip["p-both"] = "pinned"  # 保护规则先于 TTL/上限；pins 先于 protect。
        # 正常老 run 被 protect 保护；刚封存 → within-ttl。
        H.make_run(runs_dir, "normal-old", sealed_at=old)
        H.make_run(runs_dir, "normal-new", sealed_at=H.iso_utc(T0 - timedelta(hours=1)))
        expected_skip["normal-old"] = "protected"

        before = H.snapshot_tree(root)
        audit_before = H.read_jsonl(root / ".se" / "audit.jsonl")
        report = _plan(
            runs_dir,
            policy=retention.RetentionPolicy(max_age_days=1),
            now=T0,
            protect=["p-protected", "p-both", "normal-old"],
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A3 plan 在 pinned/protected 场景仍须只读"
        )
        H.check(
            len(H.read_jsonl(root / ".se" / "audit.jsonl")) == len(audit_before),
            "A3 plan 不得追加审计",
        )

        skipped = _by_id(report)
        for rid, reason in expected_skip.items():
            H.check(
                rid in skipped, f"A3 {rid} 应在 skipped（{reason}），实际不在：{sorted(skipped)}"
            )
            H.check(
                skipped[rid]["reason"] == reason,
                f"A3 {rid} 应 skip reason={reason}，实际 {skipped[rid]['reason']!r}",
            )
        eligible_ids = {item["run_id"] for item in report["eligible"]}
        H.check(
            eligible_ids.isdisjoint(set(expected_skip)),
            f"A3 受保护 run 不得进入 eligible：{eligible_ids & set(expected_skip)}",
        )
        H.check(
            eligible_ids == set(),
            f"A3 本场景所有 run 都受保护或未到 TTL，不应有 eligible：{eligible_ids}",
        )
        H.check(
            "normal-new" in skipped and skipped["normal-new"]["reason"] == "within-ttl",
            f"A3 normal-new 应 within-ttl：{skipped.get('normal-new')!r}",
        )
        H.check(
            report["scanned"] == len(expected_skip) + 1,
            f"A3 scanned 应为 {len(expected_skip) + 1}，实际 {report['scanned']}",
        )


def _scenario_ttl() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158c-ttl-") as root:
        runs_dir = root / "runs"
        # completed 用 max_age_days=10；failed 用 failed_max_age_days=3。
        spec = {
            "c-exact-10d": ("completed", 10.0),
            "c-9d23h": ("completed", 9.0 + 23.0 / 24.0),
            "c-10d1h": ("completed", 10.0 + 1.0 / 24.0),
            "f-exact-3d": ("failed", 3.0),
            "f-2d": ("failed", 2.0),
            "f-4d": ("failed", 4.0),
            "c-5d": ("completed", 5.0),
            "c-future": ("completed", -1.0),
            "c-just": ("completed", 0.0),
        }
        for rid, (status, days) in spec.items():
            H.make_run(runs_dir, rid, status=status, sealed_at=H.iso_utc(T0 - timedelta(days=days)))
        policy = retention.RetentionPolicy(max_age_days=10, failed_max_age_days=3)
        report = _plan(runs_dir, policy=policy, now=T0)
        eligible = _by_id(report, "eligible")
        H.check(
            set(eligible) == {"c-exact-10d", "c-10d1h", "f-exact-3d", "f-4d"},
            f"A4 TTL 边界入选集合错误：{sorted(eligible)}",
        )
        skipped = _by_id(report)
        for rid in ("c-9d23h", "f-2d", "c-5d", "c-future", "c-just"):
            H.check(
                skipped.get(rid, {}).get("reason") == "within-ttl",
                f"A4 {rid} 应 within-ttl：{skipped.get(rid)!r}",
            )
        for rid in eligible:
            H.check(
                eligible[rid]["reasons"] == ["ttl"],
                f"A4 {rid} reasons 应为 ['ttl']：{eligible[rid]['reasons']!r}",
            )
            H.check(eligible[rid]["status"] == spec[rid][0], f"A4 {rid} status 回显错误")
            H.check(
                eligible[rid]["sealed_at"] == H.iso_utc(T0 - timedelta(days=spec[rid][1])),
                f"A4 {rid} sealed_at 回显错误",
            )
            H.check(
                eligible[rid]["bytes"] == H.dir_size(runs_dir / rid),
                f"A4 {rid} bytes 应等于目录递归字节数",
            )
        # age_days：约等于天数、四舍五入到 2 位。
        H.check(
            eligible["c-exact-10d"]["age_days"] == 10.0,
            f"A4 exact 10d 的 age_days 应为 10.0：{eligible['c-exact-10d']['age_days']!r}",
        )
        expected_1004 = round((10.0 + 1.0 / 24.0), 2)
        H.check(
            abs(float(eligible["c-10d1h"]["age_days"]) - expected_1004) <= 0.011,
            f"A4 c-10d1h age_days≈{expected_1004}，实际 {eligible['c-10d1h']['age_days']!r}",
        )
        H.check(
            eligible["f-exact-3d"]["age_days"] == 3.0, "A4 failed exact 3d 的 age_days 应为 3.0"
        )

        # 同 sealed_at 时 eligible 按 run_id 升序（(sealed_at, run_id) 从旧到新）。
        with H.temp_work("se-verify-158c-ttl-tie-") as root2:
            rd = root2 / "runs"
            tie = H.iso_utc(T0 - timedelta(days=20))
            for rid in ("r-b", "r-a", "r-c"):
                H.make_run(rd, rid, sealed_at=tie)
            rep = _plan(rd, policy=retention.RetentionPolicy(max_age_days=1), now=T0)
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["r-a", "r-b", "r-c"],
                f"A2 同 sealed_at 应按 run_id 升序：{[i['run_id'] for i in rep['eligible']]}",
            )

        # failed_max_age_days=0 回退 max_age_days。
        with H.temp_work("se-verify-158c-ttl-fallback-") as root3:
            rd = root3 / "runs"
            H.make_run(rd, "f-5d", status="failed", sealed_at=H.iso_utc(T0 - timedelta(days=5)))
            H.make_run(rd, "f-10d", status="failed", sealed_at=H.iso_utc(T0 - timedelta(days=10)))
            H.make_run(rd, "c-5d", status="completed", sealed_at=H.iso_utc(T0 - timedelta(days=5)))
            rep = _plan(
                rd, policy=retention.RetentionPolicy(max_age_days=10, failed_max_age_days=0), now=T0
            )
            elig = {i["run_id"] for i in rep["eligible"]}
            H.check(elig == {"f-10d"}, f"A4 failed_max_age_days=0 应回退 max_age_days=10：{elig}")
            sk = _by_id(rep)
            H.check(
                sk["f-5d"]["reason"] == "within-ttl" and sk["c-5d"]["reason"] == "within-ttl",
                "A4 回退后 5d run 应 within-ttl",
            )
            rep = _plan(
                rd, policy=retention.RetentionPolicy(max_age_days=0, failed_max_age_days=3), now=T0
            )
            elig = {i["run_id"] for i in rep["eligible"]}
            H.check(
                elig == {"f-5d", "f-10d"},
                f"A4 failed 用 failed_max_age_days=3 时 5d/10d 均应 eligible：{elig}",
            )
            sk2 = _by_id(rep)
            H.check(
                sk2["c-5d"]["reason"] == "retained",
                f"A4 max_age_days=0 时 completed c-5d 应 retained：{sk2.get('c-5d')!r}",
            )
            H.check(
                all(i["reasons"] == ["ttl"] for i in rep["eligible"]),
                "A4 failed TTL 入选 reasons 应 ttl",
            )

        # ttl==0 不按时间清理；旧 run → skipped retained。
        with H.temp_work("se-verify-158c-ttl-off-") as root4:
            rd = root4 / "runs"
            H.make_run(rd, "very-old", sealed_at=H.iso_utc(T0 - timedelta(days=3650)))
            rep = _plan(rd, policy=retention.RetentionPolicy(max_age_days=0), now=T0)
            H.check(rep["eligible"] == [], "A4 max_age_days=0 不应按时间清理")
            H.check(
                _by_id(rep)["very-old"]["reason"] == "retained",
                f"A4 ttl=0 的旧 run 应 retained：{rep['skipped']!r}",
            )
            # now 为 naive datetime 与 ISO 偏移时 TTL 边界一致。
            days = 2.0
            H.make_run(rd, "b-2d", sealed_at=H.iso_utc(T0 - timedelta(days=days)))
            via_naive = _plan(
                rd, policy=retention.RetentionPolicy(max_age_days=2), now=datetime(2026, 6, 1)
            )
            via_offset = _plan(
                rd,
                policy=retention.RetentionPolicy(max_age_days=2),
                now="2026-06-01T08:00:00+08:00",
            )
            H.check(
                [i["run_id"] for i in via_naive["eligible"]] == ["very-old", "b-2d"],
                f"A4 naive now 的 TTL 边界错误：{via_naive['eligible']!r}",
            )
            H.check(
                via_naive["eligible"] == via_offset["eligible"],
                "A4 naive 与偏移 ISO 的 now 结果应一致",
            )


def _scenario_keep_recent_and_max_runs() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158c-maxruns-") as root:
        runs_dir = root / "runs"
        for idx in range(1, 6):
            H.make_run(runs_dir, f"r{idx}", sealed_at=H.iso_utc(T0 - timedelta(days=6 - idx)))
        before = H.snapshot_tree(root)
        policy = retention.RetentionPolicy(max_age_days=0, keep_recent=1, max_runs=2)
        report = _plan(runs_dir, policy=policy, now=T0)
        H.check(
            [i["run_id"] for i in report["eligible"]] == ["r1", "r2", "r3"],
            f"A5 keep_recent=1,max_runs=2 应选 r1,r2,r3：{report['eligible']!r}",
        )
        H.check(
            all(i["reasons"] == ["max-runs"] for i in report["eligible"]),
            f"A5 入选理由应为 max-runs：{[i['reasons'] for i in report['eligible']]!r}",
        )
        skipped = _by_id(report)
        H.check(
            skipped["r5"]["reason"] == "kept-recent",
            f"A5 最新 r5 应 kept-recent：{skipped['r5']!r}",
        )
        H.check(skipped["r4"]["reason"] == "retained", f"A5 r4 应 retained：{skipped['r4']!r}")
        totals = report["totals"]
        sizes = {f"r{i}": H.dir_size(runs_dir / f"r{i}") for i in range(1, 6)}
        H.check(totals["runs"] == 5 and totals["eligible_runs"] == 3, "A5 totals runs 错误")
        H.check(
            totals["eligible_bytes"] == sum(sizes[f"r{i}"] for i in (1, 2, 3)),
            "A5 eligible_bytes 错误",
        )
        H.check(totals["kept_bytes"] == sizes["r4"] + sizes["r5"], "A5 kept_bytes 错误")
        H.check(
            totals["after_runs"] == 2 and totals["after_bytes"] == sizes["r4"] + sizes["r5"],
            "A5 after_* 错误",
        )
        H.check(totals["over_capacity"] is False, "A5 未超容量时 over_capacity 应为 False")
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A5 plan 必须只读")

        # keep_recent 与 TTL 同时生效：最新 K 个即使过 TTL 也 kept-recent。
        with H.temp_work("se-verify-158c-keeprecent-ttl-") as r2:
            rd = r2 / "runs"
            for idx in range(1, 4):
                H.make_run(
                    rd, f"old{idx}", sealed_at=H.iso_utc(T0 - timedelta(days=10 + (idx - 1)))
                )
            rep = _plan(rd, policy=retention.RetentionPolicy(max_age_days=1, keep_recent=1), now=T0)
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["old3", "old2"],
                f"A5 keep_recent=1 应保护最新 old1，其余按旧→新 old3,old2：{rep['eligible']!r}",
            )
            H.check(
                all(i["reasons"] == ["ttl"] for i in rep["eligible"]),
                "A5 其余 old run 理由应为 ttl",
            )
            H.check(_by_id(rep)["old1"]["reason"] == "kept-recent", "A5 old1 应 kept-recent")
            # keep_recent=0 → 不保护。
            rep = _plan(rd, policy=retention.RetentionPolicy(max_age_days=1, keep_recent=0), now=T0)
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["old3", "old2", "old1"],
                "A5 keep_recent=0 不应保护任何 run，eligible 旧→新",
            )
            # keep_recent 大于可清理候选数 → 全部 kept-recent，无 eligible。
            rep = _plan(
                rd, policy=retention.RetentionPolicy(max_age_days=1, keep_recent=99), now=T0
            )
            H.check(rep["eligible"] == [], "A5 keep_recent 超过候选数时不应有 eligible")
            H.check(
                all(i["reason"] == "kept-recent" for i in rep["skipped"]),
                f"A5 全部候选应 kept-recent：{rep['skipped']!r}",
            )

        # max_runs 把保护项/未封存项计入总数：5 run（1 pinned + 1 unsealed + 3 可清理），max_runs=3。
        with H.temp_work("se-verify-158c-maxruns-protected-") as r3:
            rd = r3 / "runs"
            H.make_run(rd, "c1", sealed_at=H.iso_utc(T0 - timedelta(days=3)))
            H.make_run(rd, "c2", sealed_at=H.iso_utc(T0 - timedelta(days=2)))
            H.make_run(rd, "c3", sealed_at=H.iso_utc(T0 - timedelta(days=1)))
            H.make_run(rd, "p1", sealed_at=H.iso_utc(T0 - timedelta(days=9)))
            H.make_run(rd, "u1", sealed_at=None)
            retention.pin_run(rd, "p1", now=T0)
            rep = _plan(rd, policy=retention.RetentionPolicy(max_runs=3), now=T0)
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["c1", "c2"],
                f"A5 含保护项时 max_runs=3 应选 c1,c2：{rep['eligible']!r}",
            )
            H.check(
                rep["totals"]["runs"] == 5 and rep["totals"]["after_runs"] == 3,
                f"A5 totals 未把保护项计入总数：{rep['totals']!r}",
            )
            H.check(
                rep["totals"]["over_capacity"] is False,
                "A5 清理后可满足 max_runs，over_capacity 应 False",
            )
            sk = _by_id(rep)
            H.check(
                sk["p1"]["reason"] == "pinned"
                and sk["u1"]["reason"] == "unsealed"
                and sk["c3"]["reason"] == "retained",
                "A5 保护项 skip reason 异常",
            )

        # over_capacity：3 pinned + 2 可清理，max_runs=1 → 选尽仍 3 > 1。
        with H.temp_work("se-verify-158c-over-") as r4:
            rd = r4 / "runs"
            for rid, days in (("p1", 9), ("p2", 8), ("p3", 7), ("c1", 3), ("c2", 2)):
                H.make_run(rd, rid, sealed_at=H.iso_utc(T0 - timedelta(days=days)))
            for rid in ("p1", "p2", "p3"):
                retention.pin_run(rd, rid, now=T0)
            rep = _plan(rd, policy=retention.RetentionPolicy(max_runs=1), now=T0)
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["c1", "c2"],
                f"A5 over_capacity 时应选尽全部可清理候选：{rep['eligible']!r}",
            )
            H.check(
                rep["totals"]["over_capacity"] is True,
                "A5 选尽候选后仍超 max_runs，over_capacity 应 True",
            )
            H.check(
                rep["totals"]["after_runs"] == 3,
                f"A5 after_runs 应为 3（3 pinned）：{rep['totals']['after_runs']}",
            )
            H.check(
                rep["totals"]["kept_runs"] == 3
                and rep["totals"]["kept_bytes"]
                == sum(H.dir_size(rd / rid) for rid in ("p1", "p2", "p3")),
                "A5 kept_* 应只含保护项",
            )

        # max_runs=0（关）与 max_runs 足够大 → 无 eligible。
        with H.temp_work("se-verify-158c-no-cap-") as r5:
            rd = r5 / "runs"
            for rid in ("a", "b"):
                H.make_run(rd, rid, sealed_at=H.iso_utc(T0 - timedelta(days=5)))
            rep = _plan(rd, policy=retention.RetentionPolicy(max_runs=0), now=T0)
            H.check(rep["eligible"] == [], "A5 max_runs=0 不应清理")
            rep = _plan(rd, policy=retention.RetentionPolicy(max_runs=10), now=T0)
            H.check(
                rep["eligible"] == [] and rep["totals"]["over_capacity"] is False,
                "A5 max_runs>=runs 时不应有 eligible 或 over_capacity",
            )
            H.check(
                all(i["reason"] == "retained" for i in rep["skipped"]),
                "A5 未超容量时 skipped 应 retained",
            )


def _scenario_max_bytes_and_combined() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158c-maxbytes-") as root:
        runs_dir = root / "runs"
        for idx in range(1, 5):
            H.make_run(
                runs_dir,
                f"r{idx}",
                sealed_at=H.iso_utc(T0 - timedelta(days=5 - idx)),
                payload_bytes=100 * idx,
            )
        sizes = {f"r{i}": H.dir_size(runs_dir / f"r{i}") for i in range(1, 5)}
        total = sum(sizes.values())
        # 恰好删除最旧 2 个后 ≤ 上限。
        limit = total - sizes["r1"] - sizes["r2"]
        report = _plan(runs_dir, policy=retention.RetentionPolicy(max_bytes=limit), now=T0)
        H.check(
            [i["run_id"] for i in report["eligible"]] == ["r1", "r2"],
            f"A5 max_bytes 应选最旧 r1,r2：{report['eligible']!r}",
        )
        H.check(
            all(i["reasons"] == ["max-bytes"] for i in report["eligible"]),
            f"A5 入选理由应 max-bytes：{[i['reasons'] for i in report['eligible']]!r}",
        )
        H.check(
            report["totals"]["after_bytes"] == limit,
            f"A5 after_bytes 应恰为 max_bytes={limit}：{report['totals']['after_bytes']}",
        )
        H.check(
            report["totals"]["eligible_bytes"] == sizes["r1"] + sizes["r2"],
            "A5 eligible_bytes 错误",
        )
        H.check(
            report["totals"]["over_capacity"] is False,
            "A5 可满足 max_bytes 时 over_capacity 应 False",
        )
        H.check(_by_id(report)["r4"]["reason"] == "retained", "A5 未入选 r4 应 retained")

        # max_bytes=1：选尽全部可清理候选仍超限 → over_capacity；pinned 的字节不可动。
        with H.temp_work("se-verify-158c-maxbytes-over-") as r2:
            rd = r2 / "runs"
            H.make_run(
                rd, "big-pinned", sealed_at=H.iso_utc(T0 - timedelta(days=9)), payload_bytes=5000
            )
            H.make_run(rd, "c1", sealed_at=H.iso_utc(T0 - timedelta(days=3)), payload_bytes=100)
            H.make_run(rd, "c2", sealed_at=H.iso_utc(T0 - timedelta(days=2)), payload_bytes=100)
            retention.pin_run(rd, "big-pinned", now=T0)
            rep = _plan(rd, policy=retention.RetentionPolicy(max_bytes=1), now=T0)
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["c1", "c2"],
                f"A5 max_bytes 超限应选尽可清理候选：{rep['eligible']!r}",
            )
            H.check(
                rep["totals"]["over_capacity"] is True,
                "A5 保护项占位导致 after_bytes>max_bytes，over_capacity 应 True",
            )
            H.check(
                rep["totals"]["after_bytes"] == H.dir_size(rd / "big-pinned"),
                "A5 after_bytes 应只剩 big-pinned",
            )

        # 组合：ttl 选 r1；max_runs=2、max_bytes 使 r2 同时触发两项、r3 只触发 max-bytes。
        with H.temp_work("se-verify-158c-combined-") as r3:
            rd = r3 / "runs"
            H.make_run(rd, "r1", sealed_at=H.iso_utc(T0 - timedelta(days=10)), payload_bytes=300)
            H.make_run(rd, "r2", sealed_at=H.iso_utc(T0 - timedelta(days=2)), payload_bytes=300)
            H.make_run(rd, "r3", sealed_at=H.iso_utc(T0 - timedelta(days=1)), payload_bytes=300)
            H.make_run(rd, "r4", sealed_at=H.iso_utc(T0 - timedelta(days=0.5)), payload_bytes=300)
            s = {f"r{i}": H.dir_size(rd / f"r{i}") for i in range(1, 5)}
            total_b = sum(s.values())
            limit_b = total_b - s["r1"] - s["r2"] - 1
            rep = _plan(
                rd,
                policy=retention.RetentionPolicy(max_age_days=5, max_runs=2, max_bytes=limit_b),
                now=T0,
            )
            elig = _by_id(rep, "eligible")
            H.check(set(elig) == {"r1", "r2", "r3"}, f"A5 组合上限应选 r1,r2,r3：{sorted(elig)}")
            # A5：ttl 与上限可同时出现，固定顺序 ttl→max-runs→max-bytes。
            H.check(
                elig["r1"]["reasons"] == ["ttl", "max-runs", "max-bytes"],
                f"A5 r1（TTL 命中且纯上限模拟也会选到）应 ttl+max-runs+max-bytes：{elig['r1']['reasons']!r}",
            )
            H.check(
                elig["r2"]["reasons"] == ["max-runs", "max-bytes"],
                f"A5 r2 应同时 max-runs+max-bytes 且有序：{elig['r2']['reasons']!r}",
            )
            H.check(
                elig["r3"]["reasons"] == ["max-bytes"],
                f"A5 r3 应 max-bytes：{elig['r3']['reasons']!r}",
            )
            H.check(
                _by_id(rep)["r4"]["reason"] == "within-ttl",
                f"A5 r4（未到 TTL、未被上限选中）应 within-ttl：{_by_id(rep).get('r4')!r}",
            )
            H.check(rep["totals"]["over_capacity"] is False, "A5 组合清理后应满足两项上限")
            H.check(
                [i["run_id"] for i in rep["eligible"]] == ["r1", "r2", "r3"],
                "A5 组合 eligible 仍应按 sealed_at 从旧到新",
            )

        # A5 字面：5 runs + max_runs=2 + TTL 命中 2 个最旧 → 这 2 个 reasons = ["ttl","max-runs"]。
        with H.temp_work("se-verify-158c-ttl-cap-") as r4:
            rd = r4 / "runs"
            for idx, days in enumerate((10, 9, 8, 7, 6), start=1):
                H.make_run(rd, f"r{idx}", sealed_at=H.iso_utc(T0 - timedelta(days=days)))
            rep = _plan(rd, policy=retention.RetentionPolicy(max_age_days=9, max_runs=2), now=T0)
            elig = _by_id(rep, "eligible")
            H.check(
                set(elig) == {"r1", "r2", "r3"},
                f"A5 TTL 命中 r1,r2 后 max_runs=2 还应选 r3：{sorted(elig)}",
            )
            H.check(
                elig["r1"]["reasons"] == ["ttl", "max-runs"],
                f"A5 r1 应 ttl+max-runs：{elig['r1']['reasons']!r}",
            )
            H.check(
                elig["r2"]["reasons"] == ["ttl", "max-runs"],
                f"A5 r2 应 ttl+max-runs：{elig['r2']['reasons']!r}",
            )
            H.check(
                elig["r3"]["reasons"] == ["max-runs"],
                f"A5 r3 应仅 max-runs：{elig['r3']['reasons']!r}",
            )
            sk = _by_id(rep)
            H.check(
                sk["r4"]["reason"] == "within-ttl" and sk["r5"]["reason"] == "within-ttl",
                f"A5 r4/r5 未到 TTL 应 within-ttl：{sk.get('r4')!r}/{sk.get('r5')!r}",
            )
            H.check(
                rep["totals"]["after_runs"] == 2 and rep["totals"]["eligible_runs"] == 3,
                f"A5 TTL+max_runs 并集后 after_runs 应为 2：{rep['totals']!r}",
            )
            H.check(rep["totals"]["over_capacity"] is False, "A5 TTL+max_runs 清理后应满足上限")
            H.check(
                rep["totals"]["eligible_bytes"]
                == sum(H.dir_size(rd / rid) for rid in ("r1", "r2", "r3")),
                "A5 并集 eligible_bytes 错误",
            )


def _scenario_closed_set_and_totals() -> None:
    H.check(
        _SEEN_SKIP <= CLOSED_SKIP_REASONS,
        f"A6 出现闭集外 skip reason：{_SEEN_SKIP - CLOSED_SKIP_REASONS}",
    )
    missing = CLOSED_SKIP_REASONS - _SEEN_SKIP
    H.check(not missing, f"A6 前面场景尚未覆盖全部 skip reason：{sorted(missing)}")
    H.check(
        _SEEN_ELIGIBLE == ELIGIBLE_REASONS,
        f"A5 前面场景应覆盖 ttl/max-runs/max-bytes：{_SEEN_ELIGIBLE}",
    )
    # 一次大杂烩：不变量仍成立。
    retention = _retention()
    with H.temp_work("se-verify-158c-mixed-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "mix-old-tll", sealed_at=H.iso_utc(T0 - timedelta(days=20)))
        H.make_run(runs_dir, "mix-old-pin", sealed_at=H.iso_utc(T0 - timedelta(days=20)))
        retention.pin_run(runs_dir, "mix-old-pin", now=T0)
        H.make_run(runs_dir, "mix-unsealed", sealed_at=None)
        H.make_run(runs_dir, "mix-new", sealed_at=H.iso_utc(T0 - timedelta(hours=1)))
        (runs_dir / "loose.txt").write_text("loose", encoding="utf-8")
        rep = _plan(runs_dir, policy=retention.RetentionPolicy(max_age_days=1, max_runs=2), now=T0)
        H.check(rep["totals"]["runs"] == 4, f"A6 大杂烩 scanned 应为 4：{rep['totals']['runs']}")
        H.check(
            rep["totals"]["bytes"]
            == sum(
                H.dir_size(runs_dir / rid)
                for rid in ("mix-old-tll", "mix-old-pin", "mix-unsealed", "mix-new")
            ),
            "A6 totals.bytes 应为全部 scanned run 的目录字节和",
        )
        H.check(rep["totals"]["after_runs"] == 2, "A6 大杂烩 max_runs=2 后应剩 2")
        elig = _by_id(rep, "eligible")
        H.check(
            elig["mix-old-tll"]["reasons"] == ["ttl", "max-runs"],
            f"A6 TTL 与 max-runs 并集应合并 reasons：{elig.get('mix-old-tll')!r}",
        )
        H.check(
            elig["mix-new"]["reasons"] == ["max-runs"],
            f"A6 mix-new 应 max-runs：{elig.get('mix-new')!r}",
        )
        H.check(rep["totals"]["eligible_runs"] == 2, "A6 TTL+max_runs 并集应恰好 2 个 eligible")
        H.check((runs_dir / "loose.txt").is_file(), "A6 普通文件不受 plan 影响")


SCENARIOS = [
    ("A1 报告形状/默认策略/now 形态/只读", _scenario_report_default_and_readonly),
    ("A2 直接子目录边界、hidden、symlink、异常 runs_dir", _scenario_scan_boundary),
    (
        "A3 保护规则全覆盖（manifest/state/terminal/NEEDS_HUMAN/pins/protect）",
        _scenario_protections,
    ),
    ("A4 TTL 边界/回退/age_days/now 等价", _scenario_ttl),
    ("A5 keep_recent、max_runs、保护项计入总数、over_capacity", _scenario_keep_recent_and_max_runs),
    ("A5 max_bytes、组合上限与 reasons 叠加顺序", _scenario_max_bytes_and_combined),
    ("A6 skip reason 闭集全覆盖 + totals 大杂烩不变式", _scenario_closed_set_and_totals),
]


def main() -> int:
    return H.run_scenarios("#158c", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
