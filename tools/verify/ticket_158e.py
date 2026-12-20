#!/usr/bin/env python3
"""#158e 独立验收：``gc_runs`` / ``se gc`` 契约引擎（D-098）。

覆盖 BACKLOG 158e A1–A5：``--older-than`` / ``--all-sealed`` 二选一与 duration
解析；sealed-only 入选条件与损坏检测（``corrupt``）；报告字段与 skip reason
闭集；dry-run 只读、执行删除 + ``gc.delete`` 审计（run_id/sealed_at/status/
bytes）、失败继续与幂等；spec-infra §1.4 安全边界（直接子目录、symlink、
unsealed 永不删、runs_dir 自身不删、普通文件/非 eligible 不动）。
"""

from __future__ import annotations

import json
import shutil
import unittest.mock as mock
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import _governance_158_helper as H

T0 = H.utc(2026, 6, 1, 0, 0, 0)
GC_SKIP_REASONS = {
    "manifest-unreadable",
    "unsealed",
    "sealed-at-invalid",
    "state-unreadable",
    "status-not-terminal",
    "needs-human",
    "pinned",
    "protected",
    "too-recent",
    "symlink",
    "hidden",
    "retained",
}
#: #62 契约（main 已合入的 se gc）：不可读 manifest/state、非法 sealed_at 与
#: 已封存但非终态都算 corrupt（skipped 同时保留具体 reason）。
GC_CORRUPT_REASONS = {
    "manifest-unreadable",
    "sealed-at-invalid",
    "state-unreadable",
    "status-not-terminal",
}
_SEEN: set[str] = set()


def _sealed(days: float = 10.0) -> str:
    return H.iso_utc(T0 - timedelta(days=days))


def _retention() -> Any:
    import se.retention as retention

    return retention


def _gc(runs_dir: Path, **kwargs: Any) -> dict[str, Any]:
    retention = _retention()
    report = retention.gc_runs(runs_dir, **kwargs)
    _validate(report, runs_dir)
    for item in report["skipped"]:
        _SEEN.add(item["reason"])
    return report


def _validate(report: dict[str, Any], runs_dir: Path) -> None:
    H.check(isinstance(report, dict), "A3 gc_runs 必须返回 dict")
    for key in ("dry_run", "runs_dir", "deleted", "would_delete", "skipped", "failed", "corrupt"):
        H.check(key in report, f"A3 gc 报告缺字段 {key}：{sorted(report)}")
    H.check(isinstance(report["dry_run"], bool), "A3 gc.dry_run 应为 bool")
    H.check(
        report["runs_dir"] == str(runs_dir.resolve()),
        f"A3 gc.runs_dir 应为绝对路径 str：{report['runs_dir']!r}",
    )
    for key in ("deleted", "would_delete", "corrupt"):
        H.check(isinstance(report[key], list), f"A3 gc.{key} 应为数组")
        H.check(all(isinstance(item, str) for item in report[key]), f"A3 gc.{key} 元素应为 str")
    H.check(isinstance(report["skipped"], list), "A3 gc.skipped 应为数组")
    H.check(isinstance(report["failed"], list), "A3 gc.failed 应为数组")
    for item in report["skipped"]:
        H.check(set(item) >= {"run_id", "reason"}, f"A3 gc.skipped 项应含 run_id/reason：{item!r}")
        H.check(
            item["reason"] in GC_SKIP_REASONS, f"A3 gc skip reason 不在闭集：{item['reason']!r}"
        )
    for item in report["failed"]:
        H.check(set(item) >= {"run_id", "error"}, f"A4 gc.failed 项应含 run_id/error：{item!r}")
    corrupt_reasons = {i["run_id"] for i in report["skipped"] if i["reason"] in GC_CORRUPT_REASONS}
    H.check(
        corrupt_reasons == set(report["corrupt"]),
        f"A3 corrupt 应恰为 corrupt 类 skipped 项（#62 口径）：{report['corrupt']!r}",
    )
    json.dumps(report, ensure_ascii=False)


def _by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["run_id"]: item for item in report["skipped"]}


def _audit(root: Path) -> list[dict[str, Any]]:
    return H.read_jsonl(root / ".se" / "audit.jsonl")


def _scenario_exports_and_arg_validation() -> None:
    retention = _retention()
    H.check(callable(getattr(retention, "gc_runs", None)), "A1 se.retention 包根缺少 gc_runs")
    H.check(
        "gc_runs" in (getattr(retention, "__all__", ()) or ()),
        "A1 se.retention.__all__ 应导出 gc_runs",
    )
    with H.temp_work("se-verify-158e-args-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "old", sealed_at=_sealed(30))
        before = H.snapshot_tree(root)

        # 二选一：都给 / 都不给 / 非法 duration → ValueError。
        H.expect_raises(
            ValueError,
            lambda: retention.gc_runs(runs_dir, older_than="1d", all_sealed=True, now=T0),
            "A1 older_than 与 all_sealed 同时给出应 ValueError",
        )
        H.expect_raises(
            ValueError, lambda: retention.gc_runs(runs_dir, now=T0), "A1 两者都不给应 ValueError"
        )
        for bad in ["", "0d", "-1d", "1x", "1.5d", "d", "1 d", "1D", "abc", "1h30m", "0m", "01x"]:
            H.expect_raises(
                ValueError,
                lambda bad=bad: retention.gc_runs(runs_dir, older_than=bad, now=T0),
                f"A1 非法 duration {bad!r} 应 ValueError",
            )
        for bad_td in (timedelta(0), timedelta(seconds=-1)):
            H.expect_raises(
                ValueError,
                lambda bad_td=bad_td: retention.gc_runs(runs_dir, older_than=bad_td, now=T0),
                f"A1 非正 timedelta {bad_td!r} 应 ValueError",
            )
        bad_older: Any = 5
        H.expect_raises(
            (ValueError, TypeError),
            lambda: retention.gc_runs(runs_dir, older_than=bad_older, now=T0),
            "A1 非字符串/非 timedelta 的 older_than 应 ValueError/TypeError",
        )
        bad_sealed: Any = "yes"
        H.expect_raises(
            (ValueError, TypeError),
            lambda: retention.gc_runs(runs_dir, all_sealed=bad_sealed, now=T0),
            "A1 非 bool 的 all_sealed 应 ValueError/TypeError",
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A1 参数校验失败不得触碰任何 run"
        )
        H.check(not (root / ".se").exists(), "A1 参数校验失败不应创建 .se / 审计")

        # 合法 duration 单位 + timedelta。
        for value in ("1d", "2h", "90m", timedelta(hours=2)):
            rep = _gc(runs_dir, older_than=value, dry_run=True, now=T0)
            H.check(rep["dry_run"] is True, "A1 dry_run 应为 True")
            H.check(rep["deleted"] == [], "A1 dry-run deleted 应为空")
            H.check(isinstance(rep["would_delete"], list), "A1 dry-run would_delete 应为数组")
        # 1d 的边界：恰好 sealed_at == now - 1d 入选；晚 1s → too-recent。
        with H.temp_work("se-verify-158e-boundary-") as r2:
            rd = r2 / "runs"
            cutoff = T0 - timedelta(days=1)
            H.make_run(rd, "exact", sealed_at=H.iso_utc(cutoff))
            H.make_run(rd, "newer-1s", sealed_at=H.iso_utc(cutoff + timedelta(seconds=1)))
            H.make_run(rd, "older-1s", sealed_at=H.iso_utc(cutoff - timedelta(seconds=1)))
            rep = _gc(rd, older_than="1d", dry_run=True, now=T0)
            H.check(
                set(rep["would_delete"]) == {"exact", "older-1s"},
                f"A1 older_than 边界应 sealed_at<=cutoff 入选：{rep['would_delete']!r}",
            )
            H.check(
                _by_id(rep)["newer-1s"]["reason"] == "too-recent",
                f"A1 未到截止应 too-recent：{_by_id(rep).get('newer-1s')!r}",
            )
            # 小时 / 分钟单位同一边界。
            cut_h = T0 - timedelta(hours=3)
            H.make_run(rd, "h-exact", sealed_at=H.iso_utc(cut_h))
            H.make_run(rd, "h-newer", sealed_at=H.iso_utc(cut_h + timedelta(seconds=1)))
            rep_h = _gc(rd, older_than="3h", dry_run=True, now=T0)
            H.check(
                {"exact", "older-1s", "h-exact"} <= set(rep_h["would_delete"]), "A1 3h 单位边界错误"
            )
            H.check(
                "h-newer" not in rep_h["would_delete"]
                and _by_id(rep_h)["h-newer"]["reason"] == "too-recent",
                "A1 3h 未到截止应 too-recent",
            )
            cut_m = T0 - timedelta(minutes=30)
            H.make_run(rd, "m-exact", sealed_at=H.iso_utc(cut_m))
            rep_m = _gc(rd, older_than="30m", dry_run=True, now=T0)
            H.check("m-exact" in rep_m["would_delete"], "A1 30m 单位边界错误")
            # timedelta 与字符串等价。
            rep_td = _gc(rd, older_than=timedelta(minutes=30), dry_run=True, now=T0)
            H.check(
                set(rep_td["would_delete"]) == set(rep_m["would_delete"]),
                "A1 timedelta 与字符串 duration 应等价",
            )
            # now 支持 naive datetime 与带偏移 ISO。
            rep_naive = _gc(rd, older_than="1d", dry_run=True, now=datetime(2026, 6, 1, 0, 0, 0))
            rep_off = _gc(rd, older_than="1d", dry_run=True, now="2026-06-01T08:00:00+08:00")
            H.check(
                set(rep_naive["would_delete"]) == set(rep_off["would_delete"]),
                "A1 now 的 naive/偏移形式应等价",
            )
            H.check(
                set(rep_naive["would_delete"]) == set(rep["would_delete"]),
                "A1 naive now 边界应与 UTC 一致",
            )


def _build_full_fixture(rd: Path) -> None:
    old = _sealed(20)
    H.make_run(rd, "z-done-old", sealed_at=old)
    H.make_run(rd, "z-failed-old", status="failed", sealed_at=old)
    H.make_run(rd, "a-done-just", sealed_at=H.iso_utc(T0 - timedelta(seconds=5)))
    H.make_run(rd, "a-unsealed", sealed_at=None)
    H.make_run(rd, "b-manifest-missing", sealed_at=old)
    (rd / "b-manifest-missing" / "manifest.json").unlink()
    H.make_run(rd, "b-manifest-bad", sealed_at=old, manifest_payload="{oops")
    H.make_run(rd, "b-sealed-invalid", sealed_at="not-an-iso")
    H.make_run(rd, "c-state-missing", sealed_at=old)
    (rd / "c-state-missing" / "state.json").unlink()
    H.make_run(rd, "c-state-bad", sealed_at=old, state_payload="{oops")
    # sealed 但 state 非终态 → 损坏（status-not-terminal）。
    H.make_run(rd, "d-running", status="running", sealed_at=old, tasks=[])
    H.make_run(rd, "d-paused", status="paused", sealed_at=old, tasks=[])
    H.make_run(rd, "d-weird", status="weird", sealed_at=old, tasks=[])
    H.make_run(rd, "e-needs-human", sealed_at=old, tasks=[{"id": "T1", "status": "NEEDS_HUMAN"}])
    H.make_run(rd, "f-pinned", sealed_at=old)
    H.make_run(rd, "f-protected", sealed_at=old)
    (rd / "h-junk-dir").mkdir()
    H.write_text(rd / "h-junk-dir" / "x.txt", "not a run\n")
    H.write_text(rd / "notes.txt", "ordinary file\n")
    # 隐藏目录改名（make_run 已建 g-hidden-run；再建一个 .dot 目录）。
    H.make_run(rd, ".dot-run", sealed_at=old)


def _scenario_all_sealed_and_corrupt() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158e-allsealed-") as root:
        runs_dir = root / "runs"
        _build_full_fixture(runs_dir)
        retention.pin_run(runs_dir, "f-pinned", reason="keep", now=T0)
        outside = root / "outside"
        H.make_run(outside, "victim", sealed_at=_sealed(20))
        outside_snap = H.snapshot_tree(outside)
        link = runs_dir / "g-link-run"
        H.check(H.make_dir_link(link, outside), "A2 夹具未能创建 symlink/junction")
        # 再建一个真实目录作为 hidden 名。
        H.make_run(runs_dir, ".dot-valid", sealed_at=_sealed(20))
        protected = {
            "a-unsealed": runs_dir / "a-unsealed",
            "e-needs-human": runs_dir / "e-needs-human",
            "f-pinned": runs_dir / "f-pinned",
            "f-protected": runs_dir / "f-protected",
            ".dot-run": runs_dir / ".dot-run",
            ".dot-valid": runs_dir / ".dot-valid",
            "h-junk-dir": runs_dir / "h-junk-dir",
        }
        snaps = {name: H.snapshot_tree(path) for name, path in protected.items()}
        before = H.snapshot_tree(root)
        rep = _gc(runs_dir, all_sealed=True, dry_run=True, now=T0, protect=["f-protected"])
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A4 all_sealed dry_run 必须只读")
        H.check(rep["dry_run"] is True and rep["deleted"] == [], "A4 dry-run deleted 应为空")
        expected_eligible = {"z-done-old", "z-failed-old", "a-done-just"}
        H.check(
            set(rep["would_delete"]) == expected_eligible,
            f"A2 all_sealed 应只选已 sealed 终态且未受保护的 run：{rep['would_delete']!r}",
        )
        skipped = _by_id(rep)
        expect_reasons = {
            "a-unsealed": "unsealed",
            "b-manifest-missing": "manifest-unreadable",
            "b-manifest-bad": "manifest-unreadable",
            "b-sealed-invalid": "sealed-at-invalid",
            "c-state-missing": "state-unreadable",
            "c-state-bad": "state-unreadable",
            "d-running": "status-not-terminal",
            "d-paused": "status-not-terminal",
            "d-weird": "status-not-terminal",
            "e-needs-human": "needs-human",
            "f-pinned": "pinned",
            "f-protected": "protected",
            "h-junk-dir": "manifest-unreadable",
            ".dot-run": "hidden",
            ".dot-valid": "hidden",
            "g-link-run": "symlink",
        }
        for rid, reason in expect_reasons.items():
            H.check(rid in skipped, f"A2 {rid} 应在 skipped（{reason}）：{sorted(skipped)}")
            H.check(
                skipped[rid]["reason"] == reason,
                f"A2 {rid} 应 skip reason={reason}，实际 {skipped[rid]['reason']!r}",
            )
        expected_corrupt = {
            rid for rid, reason in expect_reasons.items() if reason in GC_CORRUPT_REASONS
        }
        H.check(
            set(rep["corrupt"]) == expected_corrupt,
            f"A3 corrupt 应恰为损坏类 run（#62 口径）：{rep['corrupt']!r}",
        )
        H.check(
            not (set(rep["would_delete"]) & set(expect_reasons)),
            "A2 受保护/损坏/未封存 run 不得进入 would_delete",
        )
        H.assert_snapshot_unchanged(
            outside_snap, H.snapshot_tree(outside), "A2 不得跟随 symlink/junction"
        )
        H.assert_snapshot_unchanged(
            before,
            H.snapshot_tree(root),
            "A2 all_sealed dry-run 不得改动任何文件（含 hidden/junk）",
        )

        # all_sealed 不看 TTL：刚封存 5 秒的 a-done-just 也入选（上面已含）；再看 older_than 下的差异。
        rep_old = _gc(runs_dir, older_than="1d", dry_run=True, now=T0, protect=["f-protected"])
        by = _by_id(rep_old)
        H.check(
            set(rep_old["would_delete"]) == {"z-done-old", "z-failed-old"},
            f"A2 older_than=1d 应仅选 20 天前 run：{rep_old['would_delete']!r}",
        )
        H.check(
            by["a-done-just"]["reason"] == "too-recent",
            f"A2 未到 older_than 应 too-recent：{by.get('a-done-just')!r}",
        )
        H.check(
            set(rep_old["corrupt"]) == expected_corrupt,
            "A3 older_than 模式下 corrupt 仍应识别",
        )
        H.check(
            by["a-unsealed"]["reason"] == "unsealed", "A2 未封存 run 永不入选（即使状态 completed）"
        )

        # dry_run=False：只删 would_delete；损坏/未封存/保护项/普通文件保留，runs_dir 保留。
        applied = _gc(runs_dir, all_sealed=True, dry_run=False, now=T0, protect=["f-protected"])
        H.check(
            set(applied["deleted"]) == expected_eligible,
            f"A4 实际删除应恰为 would_delete：{applied['deleted']!r}",
        )
        H.check(
            set(applied["corrupt"]) == expected_corrupt,
            "A4 执行模式仍应报告 corrupt",
        )
        for rid in expected_eligible:
            H.check(not (runs_dir / rid).exists(), f"A4 已删 run 不应残留：{rid}")
        for name, snapshot in snaps.items():
            H.assert_snapshot_unchanged(
                snapshot, H.snapshot_tree(protected[name]), f"A4 执行 all_sealed 不得改动 {name}"
            )
        H.assert_snapshot_unchanged(
            outside_snap, H.snapshot_tree(outside), "A4 执行不得跟随 symlink"
        )
        H.check(runs_dir.is_dir(), "A4 不得删除 runs_dir 自身")
        H.check(
            (runs_dir / "notes.txt").read_text(encoding="utf-8") == "ordinary file\n",
            "A4 普通文件不得被动",
        )
        H.check(H.is_link_like(link), "A4 symlink 本身不应被删")

        # 第二次 all_sealed：已删不再出现；损坏仍 corrupt；无 eligible → 不写审计。
        audit_before = len(_audit(root))
        again = _gc(runs_dir, all_sealed=True, dry_run=False, now=T0, protect=["f-protected"])
        H.check(again["deleted"] == [], f"A4 重复 gc 不应再删：{again['deleted']!r}")
        H.check(again["would_delete"] == [], "A4 重复 gc would_delete 应为空")
        H.check(
            again["corrupt"] == applied["corrupt"] or set(again["corrupt"]) == expected_corrupt,
            "A4 重复 gc 仍应报告损坏 run",
        )
        H.check(len(_audit(root)) == audit_before, "A4 无 eligible 时不得追加审计")
        H.check((root / ".se" / "archive").exists() is False, "A4 gc 不使用 archive 目录")


def _scenario_delete_audit_and_idempotent() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158e-delete-") as root:
        runs_dir = root / "runs"
        c1 = H.make_run(runs_dir, "old-completed", sealed_at=_sealed(20), payload_bytes=33)
        c2 = H.make_run(
            runs_dir, "old-failed", status="failed", sealed_at=_sealed(15), payload_bytes=34
        )
        new = H.make_run(runs_dir, "just-now", sealed_at=H.iso_utc(T0 - timedelta(seconds=2)))
        unsealed = H.make_run(runs_dir, "unsealed", sealed_at=None)
        pinned = H.make_run(runs_dir, "pinned", sealed_at=_sealed(20))
        retention.pin_run(runs_dir, "pinned", reason="keep", now=T0)
        H.write_text(runs_dir / "notes.txt", "keep\n")
        H.make_run(runs_dir, "protected-by-caller", sealed_at=_sealed(20))
        sizes = {"old-completed": H.dir_size(c1), "old-failed": H.dir_size(c2)}
        snaps = {
            name: H.snapshot_tree(path)
            for name, path in (("just-now", new), ("unsealed", unsealed), ("pinned", pinned))
        }
        before = H.snapshot_tree(root)
        audit_before_dry = len(_audit(root))

        # dry-run 不改盘不写审计（pin 已在之前写了一条 retention.pin，这里比长度不变）。
        dry = _gc(runs_dir, older_than="10d", dry_run=True, now=T0, protect=["protected-by-caller"])
        H.check(
            set(dry["would_delete"]) == {"old-completed", "old-failed"},
            f"A4 dry-run would_delete 错误：{dry['would_delete']!r}",
        )
        H.check(dry["deleted"] == [] and dry["failed"] == [], "A4 dry-run 不应 deleted/failed")
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A4 dry-run 必须只读")
        H.check(len(_audit(root)) == audit_before_dry, "A4 dry-run 不得写审计（含 gc.*）")
        H.check(
            all(not r["event"].startswith("gc.") for r in _audit(root)),
            "A4 dry-run 不得写 gc.* 审计",
        )

        report = _gc(
            runs_dir, older_than="10d", dry_run=False, now=T0, protect=["protected-by-caller"]
        )
        H.check(report["dry_run"] is False, "A4 执行报告 dry_run 应为 false")
        H.check(
            set(report["deleted"]) == {"old-completed", "old-failed"},
            f"A4 deleted 应恰为命中 run：{report['deleted']!r}",
        )
        H.check(report["failed"] == [], f"A4 不应 failed：{report['failed']!r}")
        H.check(report["corrupt"] == [], "A4 无损坏时 corrupt 应为空")
        H.check(not c1.exists() and not c2.exists(), "A4 整目录应被删除")
        H.check(runs_dir.is_dir(), "A4 不得删除 runs_dir 自身")
        for name, snapshot in snaps.items():
            H.assert_snapshot_unchanged(
                snapshot, H.snapshot_tree(runs_dir / name), f"A4 非 eligible {name} 不得被动"
            )
        H.check((runs_dir / "protected-by-caller").is_dir(), "A4 protect 中的 run 不得被删")
        H.check((runs_dir / "notes.txt").is_file(), "A4 普通文件不得被动")
        H.check((root / ".se" / "pins.json").is_file(), "A4 gc 不得删除 pins.json")

        records = _audit(root)
        gc_delete_records = [r for r in records if r["event"] == "gc.delete"]
        H.check(len(gc_delete_records) == 2, f"A4 两个成功删除应各一条 gc.delete 审计：{records!r}")
        for rid, status, sealed in (
            ("old-completed", "completed", _sealed(20)),
            ("old-failed", "failed", _sealed(15)),
        ):
            matches = [r for r in records if r["event"] == "gc.delete" and r["run_id"] == rid]
            H.check(len(matches) == 1, f"A4 每个删项应恰有一条 gc.delete（{rid}）：{matches!r}")
            rec = matches[0]
            H.check(
                rec.get("schema_version") == "ops-audit/1",
                "A4 gc 审计应经 se.ops.append_audit（ops-audit/1）",
            )
            H.check(rec["actor"] == "cli", f"A4 gc.delete 默认 actor 应为 cli：{rec['actor']!r}")
            details = rec["details"]
            for key in ("run_id", "sealed_at", "status", "bytes"):
                H.check(
                    key in details,
                    f"A4 gc.delete details 缺 {key}（A4 要求 run_id/sealed_at/status/bytes）：{details!r}",
                )
            H.check(details["run_id"] == rid, "A4 gc.delete details.run_id 错误")
            H.check(
                details["sealed_at"] == sealed,
                f"A4 gc.delete details.sealed_at 应={sealed}，实际 {details.get('sealed_at')!r}",
            )
            H.check(
                details["status"] == status,
                f"A4 gc.delete details.status 应={status}，实际 {details.get('status')!r}",
            )
            H.check(
                details["bytes"] == sizes[rid],
                f"A4 gc.delete details.bytes 应={sizes[rid]}，实际 {details.get('bytes')!r}",
            )
        H.check(
            not any(p.name == "audit.jsonl" for p in runs_dir.rglob("*")),
            "A4 审计不得写 runs_dir 内",
        )
        H.check(not (root / ".se" / "archive").exists(), "A4 gc 不应创建 archive 目录")

        # 幂等：再调用无 eligible → 空报告、不写审计。
        count = len(_audit(root))
        again = _gc(
            runs_dir, older_than="10d", dry_run=False, now=T0, protect=["protected-by-caller"]
        )
        H.check(
            again["deleted"] == [] and again["would_delete"] == [] and again["failed"] == [],
            f"A4 重复调用应幂等：{again!r}",
        )
        H.check(len(_audit(root)) == count, "A4 无 eligible 时不得写审计")
        # 参数化 actor：auto 写入审计。
        H.make_run(runs_dir, "auto-old", sealed_at=_sealed(20))
        auto = _gc(
            runs_dir,
            older_than="1d",
            dry_run=False,
            now=T0,
            protect=["protected-by-caller"],
            actor="auto",
        )
        H.check(
            auto["deleted"] == ["auto-old"], f"A4 actor=auto 场景 deleted 异常：{auto['deleted']!r}"
        )
        auto_rec = _audit(root)[-1]
        H.check(
            auto_rec["event"] == "gc.delete" and auto_rec["actor"] == "auto",
            f"A4 actor 参数应写入审计：{auto_rec!r}",
        )
        H.expect_raises(
            ValueError,
            lambda: retention.gc_runs(runs_dir, all_sealed=True, dry_run=False, now=T0, actor=""),
            "A4 空 actor 应 ValueError",
        )

        # 全删后 runs_dir 仍存在。
        with H.temp_work("se-verify-158e-empty-") as r2:
            rd = r2 / "runs"
            H.make_run(rd, "only1", sealed_at=_sealed(20))
            H.make_run(rd, "only2", sealed_at=_sealed(20))
            rep2 = _gc(rd, all_sealed=True, dry_run=False, now=T0)
            H.check(set(rep2["deleted"]) == {"only1", "only2"}, "A4 全删场景 deleted 异常")
            H.check(
                rd.is_dir() and [p.name for p in rd.iterdir()] == [],
                "A4 删除所有 run 后 runs_dir 应保留为空目录",
            )


def _scenario_failure_continues() -> None:
    with H.temp_work("se-verify-158e-fail-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "g1", sealed_at=_sealed(30))
        g2 = H.make_run(runs_dir, "g2", sealed_at=_sealed(20))
        H.make_run(runs_dir, "g3", sealed_at=_sealed(10))
        g2_snap = H.snapshot_tree(g2)
        real_rmtree = shutil.rmtree

        def flaky(path: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(path).name == "g2":
                raise OSError("simulated gc lock 158e")
            return real_rmtree(path, *args, **kwargs)

        with mock.patch.object(shutil, "rmtree", side_effect=flaky):
            report = _gc(runs_dir, older_than="5d", dry_run=False, now=T0)
        H.check(
            set(report["deleted"]) == {"g1", "g3"},
            f"A4 单项失败不得阻止其余删除：{report['deleted']!r}",
        )
        H.check(
            len(report["failed"]) == 1 and report["failed"][0]["run_id"] == "g2",
            f"A4 失败项应进 failed：{report['failed']!r}",
        )
        H.check(
            "simulated gc lock 158e" in str(report["failed"][0]["error"]),
            "A4 failed.error 应含原始错误",
        )
        H.check(g2.is_dir(), "A4 删除失败时原目录应保留（不得静默成功）")
        H.assert_snapshot_unchanged(
            g2_snap, H.snapshot_tree(g2), "A4 删除失败不得改动失败 run 内容"
        )
        H.check("g2" not in report["deleted"], "A4 失败项不得出现在 deleted")
        records = _audit(root)
        H.check(
            len([r for r in records if r["event"] == "gc.delete"]) == 2,
            "A4 两个成功项应各写 gc.delete",
        )
        H.check(
            all(r["run_id"] != "g2" for r in records if r["event"] == "gc.delete"),
            "A4 失败项不得写 gc.delete",
        )
        # 失败项仍可被下次 gc 选中并删除。
        plan_again = _gc(runs_dir, older_than="5d", dry_run=True, now=T0)
        H.check(
            plan_again["would_delete"] == ["g2"],
            f"A4 失败项下次应仍 eligible：{plan_again['would_delete']!r}",
        )
        rerun = _gc(runs_dir, older_than="5d", dry_run=False, now=T0)
        H.check(
            rerun["deleted"] == ["g2"] and rerun["failed"] == [], f"A4 重跑应删除 g2：{rerun!r}"
        )
        H.check(not g2.exists() and runs_dir.is_dir(), "A4 重跑后 g2 应删除且 runs_dir 仍在")

        # 非目录 runs_dir 的错误契约。
        H.make_run(runs_dir, "x", sealed_at=_sealed(20))
        H.write_text(root / "a-file.txt", "x\n")
        H.expect_raises(
            FileNotFoundError,
            lambda: _gc(root / "no-such-runs", all_sealed=True, now=T0),
            "A5 runs_dir 不存在应 FileNotFoundError",
        )
        H.expect_raises(
            (NotADirectoryError, ValueError),
            lambda: _gc(root / "a-file.txt", all_sealed=True, now=T0),
            "A5 runs_dir 是文件应 NotADirectoryError/ValueError",
        )


def _scenario_closed_set() -> None:
    H.check(_SEEN <= GC_SKIP_REASONS, f"A3 出现闭集外 skip reason：{_SEEN - GC_SKIP_REASONS}")
    missing = GC_SKIP_REASONS - _SEEN
    # retained 在 acceptance 的闭集里但实现选择 too-recent 表示 older_than 未命中；不强制其出现。
    H.check(missing <= {"retained"}, f"A3 前面场景未覆盖到应覆盖的 skip reason：{sorted(missing)}")
    H.check(
        {
            "manifest-unreadable",
            "unsealed",
            "sealed-at-invalid",
            "state-unreadable",
            "status-not-terminal",
            "needs-human",
            "pinned",
            "protected",
            "too-recent",
            "symlink",
            "hidden",
        }
        <= _SEEN,
        f"A3 skip reason 覆盖不足：{sorted(_SEEN)}",
    )


SCENARIOS = [
    ("A1 导出/参数校验/duration 单位与 older_than 边界", _scenario_exports_and_arg_validation),
    ("A2 all_sealed 入选条件、未封存永不删、损坏检测、保护项", _scenario_all_sealed_and_corrupt),
    (
        "A4 删除 + gc.delete 审计（run_id/sealed_at/status/bytes）+ 幂等 + actor",
        _scenario_delete_audit_and_idempotent,
    ),
    ("A4 单项失败继续其余 + failed 可重跑 + runs_dir 异常", _scenario_failure_continues),
    ("A3 skip reason 闭集覆盖检查", _scenario_closed_set),
]


def main() -> int:
    return H.run_scenarios("#158e", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
