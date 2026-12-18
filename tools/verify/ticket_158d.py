#!/usr/bin/env python3
"""#158d 独立验收：``apply_retention`` 删除/归档、部分失败、restore 与审计（D-098）。

覆盖 BACKLOG 158d A1–A5：dry-run 等价只读；delete 整目录删除与保留项不动；
archive 移到 ``<ops_dir>/archive/<run_id>``（同卷 rename 优先，不复制）；
目标冲突/占用/单项失败进 failed 且继续其余、原 run 保留并可重跑；
restore 语义与错误分支；``retention.delete|archive|failed|restore`` 审计。
"""

from __future__ import annotations

import json
import shutil
import unittest.mock as mock
from datetime import timedelta
from pathlib import Path
from typing import Any

import _governance_158_helper as H

T0 = H.utc(2026, 6, 1, 0, 0, 0)


def _sealed(days: float) -> str:
    return H.iso_utc(T0 - timedelta(days=days))


def _retention() -> Any:
    import se.retention as retention

    return retention


def _audit(root: Path) -> list[dict[str, Any]]:
    return H.read_jsonl(root / ".se" / "audit.jsonl")


def _archive_dir(runs_dir: Path) -> Path:
    return runs_dir.resolve().parent / ".se" / "archive"


def _export_check() -> None:
    retention = _retention()
    for name in ("apply_retention", "restore_archive"):
        H.check(callable(getattr(retention, name, None)), f"A1 se.retention 包根缺少 {name}")
        H.check(
            name in (getattr(retention, "__all__", ()) or ()),
            f"A1 se.retention.__all__ 应导出 {name}",
        )


def _scenario_dry_run_equivalent() -> None:
    retention = _retention()
    _export_check()
    with H.temp_work("se-verify-158d-dry-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "old-a", sealed_at=_sealed(40))
        H.make_run(runs_dir, "old-b", sealed_at=_sealed(20))
        H.make_run(runs_dir, "new", sealed_at=_sealed(0.01))
        H.write_text(runs_dir / "notes.txt", "keep\n")
        policy = retention.RetentionPolicy(max_age_days=1)
        before = H.snapshot_tree(root)
        plan = retention.plan_retention(runs_dir, policy=policy, now=T0)
        report = retention.apply_retention(runs_dir, policy=policy, now=T0)
        H.check(
            report == plan,
            f"A1 apply_retention(dry_run=True) 应与 plan_retention 等价：\n{report}\n!=\n{plan}",
        )
        H.check(report["dry_run"] is True, "A1 dry-run 报告 dry_run 应为 true")
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A1 dry_run=True 不得改盘（内容+mtime）"
        )
        H.check(not (root / ".se").exists(), "A1 dry_run=True 不得创建 .se（archive/audit）")
        H.check(
            (runs_dir / "old-a").is_dir() and (runs_dir / "old-b").is_dir(),
            "A1 dry-run 不得删除 run",
        )
        # 显式 dry_run=True + actor 也不得写审计；不创建 archive 目录。
        report = retention.apply_retention(
            runs_dir, policy=policy, now=T0, dry_run=True, actor="auto"
        )
        H.check(report == plan, "A1 显式 dry_run=True 仍应与 plan 等价")
        H.check(not (root / ".se").exists(), "A1 显式 dry_run=True 不应创建 .se")
        H.check(_audit(root) == [], "A1 dry-run 不得写审计")
        H.check((runs_dir / "notes.txt").is_file(), "A1 dry-run 不得动普通文件")


def _check_delete_audit(
    records: list[dict[str, Any]], run_id: str, *, actor: str, size: int
) -> None:
    matches = [r for r in records if r["event"] == "retention.delete" and r["run_id"] == run_id]
    H.check(
        len(matches) == 1, f"A5 每个成功删除应恰有一条 retention.delete（{run_id}）：{matches!r}"
    )
    rec = matches[0]
    H.check(
        rec.get("schema_version") == "ops-audit/1",
        "A5 审计应来自 se.ops.append_audit（ops-audit/1）",
    )
    H.check(rec["actor"] == actor, f"A5 审计 actor 应为 {actor!r}，实际 {rec['actor']!r}")
    details = rec["details"]
    for key in ("run_id", "bytes", "status", "sealed_at", "reasons", "actor"):
        H.check(key in details, f"A5 retention.delete details 缺 {key}：{details!r}")
    H.check(details["run_id"] == run_id, "A5 delete details.run_id 错误")
    H.check(
        details["bytes"] == size, f"A5 delete details.bytes 应={size}，实际 {details['bytes']!r}"
    )
    H.check(details["status"] == "completed", "A5 delete details.status 应为 completed")
    H.check(details["sealed_at"], "A5 delete details.sealed_at 缺失")
    H.check(
        details["reasons"] == ["ttl"],
        f"A5 delete details.reasons 应为 ['ttl']：{details['reasons']!r}",
    )
    H.check(details["actor"] == actor, "A5 delete details.actor 错误")


def _scenario_delete() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-del-") as root:
        runs_dir = root / "runs"
        old1 = H.make_run(runs_dir, "old1", sealed_at=_sealed(40), payload_bytes=31)
        old2 = H.make_run(runs_dir, "old2", sealed_at=_sealed(20), payload_bytes=32)
        new = H.make_run(runs_dir, "new", sealed_at=_sealed(0.01))
        unsealed = H.make_run(runs_dir, "unsealed", sealed_at=None)
        pinned = H.make_run(runs_dir, "pinned", sealed_at=_sealed(50))
        retention.pin_run(runs_dir, "pinned", reason="keep", now=T0)
        (runs_dir / "junk-dir").mkdir()
        H.write_text(runs_dir / "junk-dir" / "x.txt", "not a run\n")
        H.write_text(runs_dir / "notes.txt", "ordinary file\n")
        sizes = {"old1": H.dir_size(old1), "old2": H.dir_size(old2)}
        protected_snap = {
            name: H.snapshot_tree(path)
            for name, path in (
                ("new", new),
                ("unsealed", unsealed),
                ("pinned", pinned),
                ("junk-dir", runs_dir / "junk-dir"),
            )
        }
        audit_before = _audit(root)
        report = retention.apply_retention(
            runs_dir, policy=retention.RetentionPolicy(max_age_days=1), now=T0, dry_run=False
        )
        H.check(report["dry_run"] is False, "A2 dry_run=False 报告 dry_run 应为 false")
        H.check(
            set(report["deleted"]) == {"old1", "old2"},
            f"A2 deleted 应恰为 old1/old2：{report['deleted']!r}",
        )
        H.check(report["archived"] == [], f"A2 archive=False 不应 archived：{report['archived']!r}")
        H.check(report["failed"] == [], f"A2 不应有 failed：{report['failed']!r}")
        H.check(report["audit_written"] is True, "A2 成功后 audit_written 应为 True")
        H.check(
            [i["run_id"] for i in report["eligible"]] == ["old1", "old2"],
            "A2 eligible 仍应在报告里（旧→新）",
        )
        H.check(
            all(i["action"] == "delete" for i in report["eligible"]),
            "A2 eligible.action 应为 delete",
        )
        json.dumps(report, ensure_ascii=False)
        H.check(not old1.exists() and not old2.exists(), "A2 命中 run 的整目录应被删除")
        H.check(runs_dir.is_dir(), "A3 不得删除 runs_dir 自身")
        for name, snapshot in protected_snap.items():
            H.assert_snapshot_unchanged(
                snapshot, H.snapshot_tree(runs_dir / name), f"A3 非 eligible {name} 不得被改动"
            )
        H.check(
            (runs_dir / "notes.txt").read_text(encoding="utf-8") == "ordinary file\n",
            "A3 普通文件不得被动",
        )
        H.check(not (root / ".se" / "archive").exists(), "A2 delete 模式不应创建 archive 目录")

        records = _audit(root)
        H.check(
            len(records) == len(audit_before) + 2,
            f"A5 应新增 2 条删除审计，实际新增 {len(records) - len(audit_before)}：{records!r}",
        )
        _check_delete_audit(records, "old1", actor="cli", size=sizes["old1"])
        _check_delete_audit(records, "old2", actor="cli", size=sizes["old2"])
        H.check(
            all(r["actor"] == "cli" for r in records if r["event"] == "retention.delete"),
            "A5 默认 actor 应为 cli",
        )
        H.check(
            not any(p.name == "audit.jsonl" for p in runs_dir.rglob("*")),
            "A5 审计不得写在 runs_dir 内",
        )
        # 审计不改动封存后 run：剩余 run 的快照仍一致（上面已测），且 pin 的 pins.json 仍在。
        H.check((root / ".se" / "pins.json").is_file(), "A3 清理不得删除 pins.json")
        H.check(
            retention.list_pins(runs_dir).get("pinned", {}).get("reason") == "keep",
            "A3 清理不得改动 pins 内容",
        )

        # 幂等：再 apply 无 eligible → 不删、不建目录、不写审计。
        count = len(_audit(root))
        again = retention.apply_retention(
            runs_dir, policy=retention.RetentionPolicy(max_age_days=1), now=T0, dry_run=False
        )
        H.check(
            again["eligible"] == []
            and again["deleted"] == []
            and again["archived"] == []
            and again["failed"] == [],
            f"A3 重复 apply 应无动作：{again!r}",
        )
        H.check(again["audit_written"] is False, "A3 无 eligible 时 audit_written 应 False")
        H.check(len(_audit(root)) == count, "A3 无 eligible 时不得写审计")
        H.check(not (root / ".se" / "archive").exists(), "A3 无 eligible 时不得创建 archive 目录")
        plan_after = retention.plan_retention(
            runs_dir, policy=retention.RetentionPolicy(max_age_days=1), now=T0
        )
        H.check(plan_after["eligible"] == [], "A3 已删 run 不应再次出现在 plan")


def _scenario_archive_and_restore() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-archive-") as root:
        runs_dir = root / "runs"
        a1 = H.make_run(runs_dir, "arch1", sealed_at=_sealed(40), payload_bytes=41)
        a2 = H.make_run(runs_dir, "arch2", sealed_at=_sealed(20), payload_bytes=42)
        keep = H.make_run(runs_dir, "keep", sealed_at=_sealed(0.01))
        snap = {"arch1": H.snapshot_files(a1), "arch2": H.snapshot_files(a2)}
        sizes = {"arch1": H.dir_size(a1), "arch2": H.dir_size(a2)}
        policy = retention.RetentionPolicy(max_age_days=1, archive=True)

        # 同卷 rename 优先：把复制函数全部换成“调用即失败”，若能成功归档证明未走 copy。
        def _forbid_copy(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("A2 同卷归档不应复制（应 rename/replace）")

        with (
            mock.patch.object(shutil, "copy2", side_effect=_forbid_copy),
            mock.patch.object(shutil, "copytree", side_effect=_forbid_copy),
            mock.patch.object(shutil, "copyfile", side_effect=_forbid_copy),
            mock.patch.object(shutil, "copy", side_effect=_forbid_copy),
        ):
            report = retention.apply_retention(
                runs_dir, policy=policy, now=T0, dry_run=False, actor="cli"
            )

        archive = _archive_dir(runs_dir)
        H.check(report["deleted"] == [], f"A2 archive 模式 deleted 应为空：{report['deleted']!r}")
        H.check(
            set(report["archived"]) == {"arch1", "arch2"},
            f"A2 archived 应含 arch1/arch2：{report['archived']!r}",
        )
        H.check(report["failed"] == [], f"A2 归档不应 failed：{report['failed']!r}")
        H.check(report["audit_written"] is True, "A2 归档成功 audit_written 应 True")
        H.check(
            all(i["action"] == "archive" for i in report["eligible"]),
            "A2 archive=True 时 eligible.action 应为 archive",
        )
        H.check(not a1.exists() and not a2.exists(), "A2 归档后原 run 目录应不再位于 runs_dir")
        H.check(
            (archive / "arch1").is_dir() and (archive / "arch2").is_dir(),
            "A2 归档应位于 <ops_dir>/archive/<run_id>",
        )
        H.check(
            H.snapshot_files(archive / "arch1") == snap["arch1"],
            "A4 归档内容应与归档前逐字节一致（arch1）",
        )
        H.check(
            H.snapshot_files(archive / "arch2") == snap["arch2"],
            "A4 归档内容应与归档前逐字节一致（arch2）",
        )
        H.check(keep.is_dir(), "A2 未命中 run 应保留")

        records = _audit(root)
        for rid in ("arch1", "arch2"):
            matches = [
                r for r in records if r["event"] == "retention.archive" and r["run_id"] == rid
            ]
            H.check(
                len(matches) == 1, f"A5 每个归档项应一条 retention.archive（{rid}）：{matches!r}"
            )
            details = matches[0]["details"]
            for key in ("run_id", "bytes", "status", "sealed_at", "reasons", "actor"):
                H.check(key in details, f"A5 retention.archive details 缺 {key}：{details!r}")
            H.check(details["bytes"] == sizes[rid], f"A5 archive details.bytes 应={sizes[rid]}")
            H.check(
                details["actor"] == "cli" and matches[0]["actor"] == "cli",
                "A5 archive 审计 actor 应为 cli",
            )
        H.check(
            not any(p.name == "audit.jsonl" for p in runs_dir.rglob("*")),
            "A5 审计不得写 runs_dir 内（归档 run 内也不得有）",
        )

        # 归档后 plan 不再把它们列 eligible（archive=True）。
        plan = retention.plan_retention(runs_dir, policy=policy, now=T0)
        H.check(plan["eligible"] == [], f"A3 归档后不应再 eligible：{plan['eligible']!r}")
        again = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        H.check(
            again["archived"] == [] and again["audit_written"] is False,
            "A3 归档后重复 apply 应幂等无动作",
        )

        # restore：恢复原位、逐字节不变、可重新扫描、审计 retention.restore。
        audit_count = len(_audit(root))
        restored = retention.restore_archive(runs_dir, "arch1")
        H.check(
            restored["run_id"] == "arch1" and restored["restored"] is True,
            f"A4 restore 返回值异常：{restored!r}",
        )
        H.check(
            Path(restored["destination"]) == (runs_dir.resolve() / "arch1"),
            f"A4 restore.destination 应为 runs_dir/arch1：{restored['destination']!r}",
        )
        H.check(
            (runs_dir / "arch1").is_dir() and not (archive / "arch1").exists(),
            "A4 restore 应把目录移回 runs_dir 并移除归档",
        )
        H.check(
            H.snapshot_files(runs_dir / "arch1") == snap["arch1"],
            "A4 恢复后的 run 内容应与归档前逐字节一致",
        )
        records = _audit(root)
        H.check(len(records) == audit_count + 1, "A5 restore 应追加一条审计")
        last = records[-1]
        H.check(
            last["event"] == "retention.restore",
            f"A5 restore 审计事件应为 retention.restore：{last['event']!r}",
        )
        H.check(
            last["actor"] == "cli" and last["run_id"] == "arch1",
            f"A5 restore 审计 actor/run_id 错误：{last!r}",
        )
        replan = retention.plan_retention(runs_dir, policy=policy, now=T0)
        H.check(
            "arch1" in {i["run_id"] for i in replan["eligible"]},
            f"A4 restore 后应可被 plan 重新扫描为 eligible：{replan['eligible']!r}",
        )
        H.expect_raises(
            FileNotFoundError,
            lambda: retention.restore_archive(runs_dir, "arch1"),
            "A4 已恢复的归档再次 restore 应 FileNotFoundError",
        )


def _scenario_archive_target_conflict() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-conflict-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "a1", sealed_at=_sealed(40))
        H.make_run(runs_dir, "a2", sealed_at=_sealed(30))
        H.make_run(runs_dir, "a3", sealed_at=_sealed(20))
        archive = _archive_dir(runs_dir)
        archive.mkdir(parents=True)
        H.write_text(archive / "a1" / "sentinel.txt", "SENTINEL-158d-CONFLICT\n")
        a1_snap = H.snapshot_tree(runs_dir / "a1")
        sentinel_snap = H.snapshot_tree(archive / "a1")
        policy = retention.RetentionPolicy(max_age_days=1, archive=True)
        report = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        H.check(
            report["archived"] == ["a2", "a3"] or set(report["archived"]) == {"a2", "a3"},
            f"A2 目标冲突时其余应继续归档：{report['archived']!r}",
        )
        H.check(
            len(report["failed"]) == 1 and report["failed"][0]["run_id"] == "a1",
            f"A2 a1 应进 failed：{report['failed']!r}",
        )
        H.check(
            isinstance(report["failed"][0].get("error"), str) and report["failed"][0]["error"],
            "A2 failed 项应带非空 error",
        )
        H.check((runs_dir / "a1").is_dir(), "A2 归档目标冲突时原 run 必须保留")
        H.assert_snapshot_unchanged(
            a1_snap, H.snapshot_tree(runs_dir / "a1"), "A2 目标冲突不得改动原 run"
        )
        H.assert_snapshot_unchanged(
            sentinel_snap, H.snapshot_tree(archive / "a1"), "A2 已有归档目标不得被覆盖"
        )
        H.check(
            not (runs_dir / "a2").exists() and not (runs_dir / "a3").exists(), "A2 其余成功项应移走"
        )
        records = _audit(root)
        failed_recs = [
            r for r in records if r["event"] == "retention.failed" and r["run_id"] == "a1"
        ]
        H.check(len(failed_recs) == 1, f"A5 失败项应写 retention.failed：{records!r}")
        H.check(
            "run_id" in failed_recs[0]["details"] and "error" in failed_recs[0]["details"],
            "A5 failed 审计 details 应含 run_id/error",
        )
        H.check(
            len([r for r in records if r["event"] == "retention.archive"]) == 2,
            "A5 应记两条 archive 审计",
        )

        # 失败项下次 plan 仍 eligible；排除冲突后重跑可归档。
        plan = retention.plan_retention(runs_dir, policy=policy, now=T0)
        H.check(
            [i["run_id"] for i in plan["eligible"]] == ["a1"],
            f"A3 失败项下次 plan 应仍 eligible：{plan['eligible']!r}",
        )
        shutil.rmtree(archive / "a1")
        rerun = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        H.check(
            rerun["archived"] == ["a1"] and rerun["failed"] == [],
            f"A3 排除冲突后重跑应归档 a1：{rerun!r}",
        )
        H.check((archive / "a1").is_dir(), "A3 重跑归档后 a1 应出现在 archive")


def _scenario_single_failure_continues() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-fail-") as root:
        runs_dir = root / "runs"
        f1 = H.make_run(runs_dir, "f1", sealed_at=_sealed(40))
        f2 = H.make_run(runs_dir, "f2", sealed_at=_sealed(30))
        f3 = H.make_run(runs_dir, "f3", sealed_at=_sealed(20))
        f2_snap = H.snapshot_tree(f2)
        real_rmtree = shutil.rmtree

        def flaky_rmtree(path: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(path).name == "f2":
                raise OSError("simulated lock 158d")
            return real_rmtree(path, *args, **kwargs)

        policy = retention.RetentionPolicy(max_age_days=1)
        with mock.patch.object(shutil, "rmtree", side_effect=flaky_rmtree):
            report = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        H.check(
            set(report["deleted"]) == {"f1", "f3"},
            f"A3 单项失败不得阻止其余删除：{report['deleted']!r}",
        )
        H.check(
            len(report["failed"]) == 1 and report["failed"][0]["run_id"] == "f2",
            f"A3 f2 应进 failed：{report['failed']!r}",
        )
        H.check(
            "simulated lock 158d" in str(report["failed"][0]["error"]),
            f"A3 failed.error 应含原始错误：{report['failed'][0]['error']!r}",
        )
        H.check(f2.is_dir(), "A3 失败项原 run 应保留")
        H.assert_snapshot_unchanged(f2_snap, H.snapshot_tree(f2), "A3 失败项内容应原样保留")
        H.check(not f1.exists() and not f3.exists(), "A3 其余项应已删除")
        records = _audit(root)
        H.check(
            len([r for r in records if r["event"] == "retention.delete"]) == 2,
            "A5 两个成功项各一条 delete 审计",
        )
        failed = [r for r in records if r["event"] == "retention.failed"]
        H.check(
            len(failed) == 1 and failed[0]["run_id"] == "f2",
            f"A5 失败项应写一条 retention.failed：{failed!r}",
        )
        H.check(
            "error" in failed[0]["details"] and failed[0]["details"]["run_id"] == "f2",
            "A5 failed 审计 details 缺 run_id/error",
        )

        # 失败项仍 eligible，重跑成功。
        plan = retention.plan_retention(runs_dir, policy=policy, now=T0)
        H.check(
            [i["run_id"] for i in plan["eligible"]] == ["f2"],
            f"A3 失败项下次 plan 仍应 eligible：{plan['eligible']!r}",
        )
        rerun = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        H.check(
            rerun["deleted"] == ["f2"] and rerun["failed"] == [], f"A3 重跑应删除 f2：{rerun!r}"
        )
        H.check(not f2.exists(), "A3 重跑后 f2 应已删除")
        H.check(
            len([r for r in _audit(root) if r["event"] == "retention.failed"]) == 1,
            "A5 失败审计不应被重跑撤销或重复",
        )


def _scenario_archive_dir_blocked() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-blocked-") as root:
        runs_dir = root / "runs"
        r1 = H.make_run(runs_dir, "b1", sealed_at=_sealed(40))
        r2 = H.make_run(runs_dir, "b2", sealed_at=_sealed(30))
        s1, s2 = H.snapshot_tree(r1), H.snapshot_tree(r2)
        (root / ".se").mkdir()
        H.write_text(root / ".se" / "archive", "BLOCKER-158d\n")  # archive 被普通文件占用
        policy = retention.RetentionPolicy(max_age_days=1, archive=True)
        report = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)  # 不得抛
        H.check(
            report["archived"] == [],
            f"A3 archive 目录不可用时不应 archived：{report['archived']!r}",
        )
        H.check(
            len(report["failed"]) == 2 and {i["run_id"] for i in report["failed"]} == {"b1", "b2"},
            f"A3 archive 被占用应全部进 failed：{report['failed']!r}",
        )
        H.check(
            all(isinstance(i.get("error"), str) and i["error"] for i in report["failed"]),
            "A3 failed 项 error 应为非空 str",
        )
        H.assert_snapshot_unchanged(s1, H.snapshot_tree(r1), "A3 archive 不可用时 b1 原样保留")
        H.assert_snapshot_unchanged(s2, H.snapshot_tree(r2), "A3 archive 不可用时 b2 原样保留")
        H.check(
            (root / ".se" / "archive").read_text(encoding="utf-8") == "BLOCKER-158d\n",
            "A3 不得覆盖占用 archive 路径的文件",
        )
        records = _audit(root)
        H.check(
            len([r for r in records if r["event"] == "retention.failed"]) == 2,
            "A5 archive 失败应各记 retention.failed",
        )
        # 清除占用后可重跑。
        (root / ".se" / "archive").unlink()
        rerun = retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        H.check(
            set(rerun["archived"]) == {"b1", "b2"} and rerun["failed"] == [],
            f"A3 清除占用后重跑应成功归档：{rerun!r}",
        )


def _scenario_safety_and_actor() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-safety-") as root:
        runs_dir = root / "runs"
        old = H.make_run(runs_dir, "old", sealed_at=_sealed(40))
        pinned = H.make_run(runs_dir, "pinned", sealed_at=_sealed(50))
        unsealed = H.make_run(runs_dir, "unsealed", sealed_at=None)
        hidden = H.make_run(runs_dir, ".hidden", sealed_at=_sealed(60))
        H.write_text(runs_dir / "notes.txt", "keep me\n")
        (runs_dir / "junk").mkdir()
        H.write_text(runs_dir / "junk" / "a.txt", "junk\n")
        outside = root / "outside"
        H.make_run(outside, "victim", sealed_at=_sealed(99))
        outside_snap = H.snapshot_tree(outside)
        link = runs_dir / "link-run"
        H.check(H.make_dir_link(link, outside), "A3 夹具未能创建 symlink/junction")
        retention.pin_run(runs_dir, "pinned", reason="keep", now=T0)
        protected = {
            "pinned": pinned,
            "unsealed": unsealed,
            ".hidden": hidden,
            "junk": runs_dir / "junk",
        }
        snaps = {name: H.snapshot_tree(path) for name, path in protected.items()}

        # 非法 actor 拒绝且不产生任何删除/审计。
        audit_before = len(_audit(root))
        H.expect_raises(
            ValueError,
            lambda: retention.apply_retention(
                runs_dir,
                policy=retention.RetentionPolicy(max_age_days=1),
                now=T0,
                dry_run=False,
                actor="",
            ),
            "A3 actor 为空字符串应抛 ValueError",
        )
        H.check(old.is_dir(), "A3 非法 actor 不应开始清理（old 应仍在）")
        H.check(len(_audit(root)) == audit_before, "A3 非法 actor 不应新增审计")
        report = retention.apply_retention(
            runs_dir,
            policy=retention.RetentionPolicy(max_age_days=1),
            now=T0,
            dry_run=False,
            actor="auto",
        )
        H.check(
            report["deleted"] == ["old"],
            f"A3 仅 old 可删（symlink/hidden/pinned/unsealed 均不可）：{report['deleted']!r}",
        )
        H.check(not old.exists(), "A3 old 应删除")
        H.check(runs_dir.is_dir(), "A3 不得删除 runs_dir 自身")
        H.assert_snapshot_unchanged(
            outside_snap, H.snapshot_tree(outside), "A3 不得跟随 symlink/junction 删除外部目录"
        )
        H.check(H.is_link_like(link), "A3 symlink/junction 本身不应被删除")
        H.assert_snapshot_unchanged(
            snaps["pinned"], H.snapshot_tree(pinned), "A3 pinned run 不得被改动"
        )
        H.assert_snapshot_unchanged(
            snaps["unsealed"], H.snapshot_tree(unsealed), "A3 unsealed run 不得被删除"
        )
        H.assert_snapshot_unchanged(
            snaps[".hidden"], H.snapshot_tree(hidden), "A3 隐藏目录不得被删除"
        )
        H.assert_snapshot_unchanged(
            snaps["junk"], H.snapshot_tree(runs_dir / "junk"), "A3 非 run 目录不得被删除"
        )
        H.check(
            (runs_dir / "notes.txt").read_text(encoding="utf-8") == "keep me\n",
            "A3 普通文件不得被删除",
        )
        records = _audit(root)
        H.check(len(records) == audit_before + 1, "A5 只应为 old 写一条审计")
        last = records[-1]
        H.check(
            last["event"] == "retention.delete" and last["actor"] == "auto",
            f"A3 actor 参数应写入审计：{last!r}",
        )
        H.check(
            last["details"].get("actor") == "auto",
            f"A3 details.actor 应为 auto：{last['details']!r}",
        )

        # 全部可清理时 runs_dir 仍保留（空目录）。
        with H.temp_work("se-verify-158d-empty-") as r2:
            rd = r2 / "runs"
            H.make_run(rd, "x1", sealed_at=_sealed(40))
            H.make_run(rd, "x2", sealed_at=_sealed(30))
            rep = retention.apply_retention(
                rd, policy=retention.RetentionPolicy(max_age_days=1), now=T0, dry_run=False
            )
            H.check(
                set(rep["deleted"]) == {"x1", "x2"}, f"A3 全删场景 deleted 异常：{rep['deleted']!r}"
            )
            H.check(rd.is_dir(), "A3 删除全部 run 后 runs_dir 自身必须仍在")
            H.check([p.name for p in rd.iterdir()] == [], "A3 runs_dir 应清空但不删除自身")


def _scenario_restore_errors() -> None:
    retention = _retention()
    with H.temp_work("se-verify-158d-restore-err-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "ok-run", sealed_at=_sealed(40))
        policy = retention.RetentionPolicy(max_age_days=1, archive=True)
        retention.apply_retention(runs_dir, policy=policy, now=T0, dry_run=False)
        archive = _archive_dir(runs_dir)
        H.check((archive / "ok-run").is_dir(), "A4 夹具：ok-run 应已归档")

        # 非法 run_id。
        for bad in ["", "   ", "..", "../evil", "a/b", "a\\b", ".", ".hidden", "  run  "]:
            H.expect_raises(
                ValueError,
                lambda bad=bad: retention.restore_archive(runs_dir, bad),
                f"A4 非法 run_id {bad!r} restore 应 ValueError",
            )
        # 归档不存在。
        H.expect_raises(
            FileNotFoundError,
            lambda: retention.restore_archive(runs_dir, "no-such-archive"),
            "A4 归档不存在应 FileNotFoundError",
        )
        H.check((archive / "ok-run").is_dir(), "A4 失败的 restore 不应移动归档")

        # 目标已存在 → FileExistsError（不覆盖），两边内容都不变。
        H.make_run(runs_dir, "ok-run", sealed_at=_sealed(40))
        existing_snap = H.snapshot_tree(runs_dir / "ok-run")
        archived_snap = H.snapshot_tree(archive / "ok-run")
        H.expect_raises(
            FileExistsError,
            lambda: retention.restore_archive(runs_dir, "ok-run"),
            "A4 目标已存在应 FileExistsError",
        )
        H.assert_snapshot_unchanged(
            existing_snap, H.snapshot_tree(runs_dir / "ok-run"), "A4 目标已存在时不得覆盖现有 run"
        )
        H.assert_snapshot_unchanged(
            archived_snap, H.snapshot_tree(archive / "ok-run"), "A4 目标已存在时归档不应被移动"
        )
        H.check(
            not any(r["event"] == "retention.restore" for r in _audit(root)),
            "A5 失败的 restore 不应写 retention.restore 审计",
        )

        # 清理目标 run 后可成功 restore；再测 destination 为绝对路径。
        shutil.rmtree(runs_dir / "ok-run")
        result = retention.restore_archive(runs_dir, "ok-run")
        H.check(
            Path(result["destination"]).is_absolute(),
            f"A4 destination 应为绝对路径 str：{result['destination']!r}",
        )
        H.check(
            Path(result["destination"]).resolve() == (runs_dir / "ok-run").resolve(),
            "A4 destination 应指向 runs_dir/<run_id>",
        )
        H.check(
            (runs_dir / "ok-run").is_dir() and not (archive / "ok-run").exists(),
            "A4 restore 成功后归档应移回 runs_dir",
        )


SCENARIOS = [
    ("A1 dry_run 等价 plan、只读无审计", _scenario_dry_run_equivalent),
    ("A2 delete：整目录删除、保护项不动、审计与幂等", _scenario_delete),
    ("A2/A4 archive ↔ restore：rename 不复制、逐字节还原、可重扫", _scenario_archive_and_restore),
    ("A2 归档目标冲突 → failed 不覆盖、其余继续、可重跑", _scenario_archive_target_conflict),
    ("A3 单项删除失败 → failed 继续其余、下次仍 eligible", _scenario_single_failure_continues),
    ("A3 archive 目录被占用 → failed 报告不抛、原 run 保留", _scenario_archive_dir_blocked),
    ("A3/A5 安全边界（symlink/隐藏/非 run/普通文件/全删）+ actor", _scenario_safety_and_actor),
    ("A4 restore 错误分支（非法 id/缺失/目标已存在）", _scenario_restore_errors),
]


def main() -> int:
    return H.run_scenarios("#158d", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
