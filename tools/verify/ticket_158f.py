#!/usr/bin/env python3
"""#158f 独立验收：治理 CLI（``se gc`` / ``se retention …``）与 ``se.run`` 自动清理钩子。

覆盖 BACKLOG 158f A1–A5：
- A1 ``se gc`` 参数/默认 runs-dir/互斥/--yes/--dry-run/--json/退出码 0/1/2、
  损坏 run、删除失败、缺 runs-dir 单行中文错误；
- A2 ``se retention plan|apply|pin|unpin|pins|restore|audit`` 全部子命令、
  ``--yes`` 缺省保护、失败 exit 1、``--json`` 纯 JSON、错误单行中文；
- A3 ``se.run`` 末尾自动清理（enabled / disabled / 异常吞掉 / wait_for_control
  两路径一致 / actor=auto / 当前 run 受保护）；
- A4 ``se run --idea`` 既有行为不变、help 无异常、CLI 只经公开 API；
- A5 上述 CLI 退出码/JSON + e2e 自动清理（假 harness，无网络）。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import _governance_158_helper as H

REAL_NOW = datetime.now(timezone.utc)


def _sealed(days: float) -> str:
    return H.iso_utc(REAL_NOW - timedelta(days=days))


def _cfg(root: Path, *, retention: dict[str, Any] | None = None, runs_dir: str = "runs") -> Path:
    return H.write_se_toml(
        root / "se.toml",
        retention=retention,
        paths={"runs_dir": runs_dir},
    )


def _json_cli(
    args: list[str], cwd: Path, *, expect: int | None = None, label: str = ""
) -> tuple[Any, H.CliResult]:
    result = H.run_cli(args, cwd=cwd, timeout=180)
    H.assert_no_traceback(result, label or f"CLI {args!r}")
    if expect is not None:
        H.check(
            result.returncode == expect,
            f"{label}：期望 exit {expect}，实际 {result.returncode}\n{result.summary()}",
        )
    return result.json(), result


# --------------------------------------------------------------------------- #
# A1: se gc 参数契约 / dry-run / JSON / 人类输出
# --------------------------------------------------------------------------- #
def _scenario_gc_dry_run_and_defaults() -> None:
    # #62 CLI contract (main): JSON is exactly {dry_run, deleted, skipped};
    # preview `deleted` is the plan; corrupt/failed are reported as skipped.
    with H.temp_work("se-verify-158f-gc1-") as root:
        custom = root / "custom-runs"
        other = root / "other-runs"
        H.make_run(custom, "cfg-old", sealed_at=_sealed(40))
        H.make_run(custom, "cfg-new", sealed_at=_sealed(0.01))
        H.write_text(custom / "notes.txt", "ordinary\n")
        H.make_run(other, "other-old", sealed_at=_sealed(40))
        H.make_run(root / "runs", "default-old", sealed_at=_sealed(40))
        _cfg(root, runs_dir="custom-runs")

        # 默认 runs_dir 来自 config.paths.runs_dir（不是仓库 runs/，也不是 --runs-dir 外的目录）。
        # 第一条走真实子进程 `python -m se`，其余场景走公开入口 `se.cli.main`。
        sub = H.run_cli_subprocess(
            ["gc", "--all-sealed", "--dry-run", "--json"], cwd=root, timeout=180
        )
        H.assert_no_traceback(sub, "gc default runs-dir (subprocess)")
        H.check(sub.returncode == 0, f"A1 gc 子进程 --json 应 exit 0：{sub.summary()}")
        data = sub.json()
        H.check(data["dry_run"] is True, f"A1 --dry-run --json 的 dry_run 应为 true：{data!r}")
        H.check(
            set(data) == {"dry_run", "deleted", "skipped"},
            f"A1 gc --json 应恰为 #62 三字段：{sorted(data)}",
        )
        H.check(
            set(data["deleted"]) == {"cfg-old", "cfg-new"},
            f"A1 --all-sealed 应选 config runs_dir 的两个已封存 run：{data['deleted']!r}",
        )
        H.check("other-old" not in data["deleted"], "A1 不应扫描 --runs-dir 之外的 other-runs")
        H.check("default-old" not in data["deleted"], "A1 有 [paths].runs_dir 时不应回落到 ./runs")
        H.check(
            (custom / "cfg-old").is_dir() and (custom / "cfg-new").is_dir(),
            "A1 --dry-run 不得删除 run",
        )
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A1 --dry-run 不得写审计")

        # 人类输出：含将删/跳过摘要。
        human = H.run_cli(["gc", "--all-sealed", "--dry-run"], cwd=root, timeout=120)
        H.check(human.returncode == 0, f"A1 gc --dry-run 人类输出应 exit 0：{human.summary()}")
        H.assert_no_traceback(human, "gc human dry-run")
        H.check(
            "cfg-old" in human.stdout and "cfg-new" in human.stdout,
            f"A1 人类输出应含将删 run：{human.stdout!r}",
        )
        H.check(
            any(
                word in human.stdout
                for word in ("would delete", "skip", "would_delete", "将删", "跳过")
            ),
            f"A1 人类输出应含将删/跳过摘要：{human.stdout!r}",
        )
        try:
            json.loads(human.stdout)
        except ValueError:
            pass
        else:
            raise AssertionError("A1 未加 --json 的人类输出不应是纯 JSON")

        # --runs-dir 覆盖 config。
        data, _ = _json_cli(
            ["gc", "--runs-dir", str(other), "--all-sealed", "--dry-run", "--json"],
            root,
            expect=0,
            label="gc --runs-dir",
        )
        H.check(
            set(data["deleted"]) == {"other-old"},
            f"A1 --runs-dir 覆盖失效：{data['deleted']!r}",
        )

        # --older-than：阈值按 sealed_at；未命中 too-recent。
        data, _ = _json_cli(
            ["gc", "--runs-dir", str(custom), "--older-than", "30d", "--dry-run", "--json"],
            root,
            expect=0,
            label="gc --older-than",
        )
        H.check(
            set(data["deleted"]) == {"cfg-old"},
            f"A1 --older-than 30d 应只选 cfg-old：{data['deleted']!r}",
        )
        reasons = {item["run_id"]: item["reason"] for item in data["skipped"]}
        H.check(
            reasons.get("cfg-new") == "too-recent",
            f"A1 未到 --older-than 应 too-recent：{reasons!r}",
        )
        H.check("notes.txt" not in reasons, "A1 普通文件不应出现在 skipped")

        # 人工确认保护：非 dry-run 缺 --yes → 打印计划并 exit 2；不删不审计。
        before = H.snapshot_tree(root)
        noyes_human = H.run_cli(
            ["gc", "--runs-dir", str(custom), "--all-sealed"], cwd=root, timeout=120
        )
        H.check(noyes_human.returncode == 2, f"A1 缺 --yes 应 exit 2：{noyes_human.summary()}")
        H.assert_no_traceback(noyes_human, "gc no --yes human")
        H.check(
            "cfg-old" in noyes_human.stdout,
            f"A1 缺 --yes 应打印计划（含将删 run）：{noyes_human.stdout!r}",
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A1 缺 --yes 不得删除/改动任何文件"
        )
        noyes_json, _ = _json_cli(
            ["gc", "--runs-dir", str(custom), "--all-sealed", "--json"],
            root,
            expect=2,
            label="gc no --yes --json",
        )
        H.check(
            noyes_json["dry_run"] is True and set(noyes_json["deleted"]) == {"cfg-old", "cfg-new"},
            f"A1 缺 --yes --json 应输出 dry-run 计划：{noyes_json!r}",
        )
        H.check((custom / "cfg-old").is_dir(), "A1 缺 --yes 不得删除")


def _scenario_gc_exit_codes_and_failures() -> None:
    with H.temp_work("se-verify-158f-gc2-") as root:
        runs = root / "runs"
        H.make_run(runs, "old-a", sealed_at=_sealed(40))
        H.make_run(runs, "old-b", sealed_at=_sealed(20))
        H.make_run(runs, "new-a", sealed_at=_sealed(0.01))

        # argparse：缺少 / 同时给出模式 → exit 2。
        for args in (
            ["gc", "--dry-run", "--json"],
            ["gc", "--older-than", "1d", "--all-sealed", "--dry-run"],
            ["gc", "--runs-dir", str(runs)],
        ):
            res = H.run_cli(args, cwd=root, timeout=120)
            H.check(
                res.returncode == 2, f"A1 argparse 参数错误应 exit 2：{args!r}\n{res.summary()}"
            )
            H.assert_no_traceback(res, f"argparse {args!r}")
            H.check(
                "usage" in res.stderr.lower() or "error" in res.stderr.lower(),
                f"A1 argparse 应打印 usage/error：{res.stderr!r}",
            )

        # #62 CLI contract: 非法 duration 是 argparse 错误 → exit 2 + usage，无 traceback。
        bad_duration = H.run_cli(
            ["gc", "--runs-dir", str(runs), "--older-than", "bogus", "--dry-run"],
            cwd=root,
            timeout=120,
        )
        H.assert_no_traceback(bad_duration, "A1 非法 --older-than")
        H.check(
            bad_duration.returncode == 2,
            f"A1 非法 --older-than 应 argparse exit 2：{bad_duration.summary()}",
        )
        H.check(
            "usage" in bad_duration.stderr.lower() or "error" in bad_duration.stderr.lower(),
            f"A1 非法 --older-than 应打印 usage/error：{bad_duration.stderr!r}",
        )

        # runs-dir 不存在 / 是文件 → 单行中文、exit 1。
        missing = H.run_cli(
            ["gc", "--runs-dir", str(root / "no-such-runs"), "--all-sealed", "--dry-run"],
            cwd=root,
            timeout=120,
        )
        H.assert_single_line_cn_error(missing, "A1 --runs-dir 不存在")
        H.write_text(root / "afile.txt", "file\n")
        notdir = H.run_cli(
            ["gc", "--runs-dir", str(root / "afile.txt"), "--all-sealed", "--dry-run"],
            cwd=root,
            timeout=120,
        )
        H.assert_single_line_cn_error(notdir, "A1 --runs-dir 是文件")

        # 损坏 run：dry-run 也 exit 1；#62 三字段 JSON 中在 skipped 报告（不删除）。
        H.make_run(runs, "bad-corrupt", status="running", sealed_at=_sealed(40), tasks=[])
        corrupt, _ = _json_cli(
            ["gc", "--runs-dir", str(runs), "--all-sealed", "--dry-run", "--json"],
            root,
            expect=1,
            label="gc corrupt dry-run",
        )
        H.check(
            set(corrupt) == {"dry_run", "deleted", "skipped"},
            f"A1 corrupt dry-run JSON 应恰为 #62 三字段：{sorted(corrupt)}",
        )
        crippled = {item["run_id"]: item["reason"] for item in corrupt["skipped"]}
        H.check(
            crippled.get("bad-corrupt") == "status-not-terminal",
            f"A1 损坏 run 应进 skipped(status-not-terminal)：{crippled!r}",
        )
        H.check(
            {"old-a", "old-b", "new-a"} <= set(corrupt["deleted"]),
            f"A1 dry-run 仍应列将删：{corrupt['deleted']!r}",
        )
        H.check((runs / "bad-corrupt").is_dir(), "A1 dry-run 不得删除 corrupt run")
        H.check((runs / "old-a").is_dir(), "A1 dry-run 不得删除 old-a")

        # --dry-run --yes 同时给：dry-run 优先，不删（exit 0）。
        with H.temp_work("se-verify-158f-gc2b-") as r2:
            rd2 = r2 / "runs"
            H.make_run(rd2, "only-old", sealed_at=_sealed(40))
            dry_yes = H.run_cli(
                ["gc", "--runs-dir", str(rd2), "--all-sealed", "--dry-run", "--yes", "--json"],
                cwd=r2,
                timeout=120,
            )
            H.check(
                dry_yes.returncode == 0,
                f"A1 --dry-run 应优先于 --yes 且 exit 0：{dry_yes.summary()}",
            )
            H.check((rd2 / "only-old").is_dir(), "A1 --dry-run --yes 不得删除")

        # --yes 执行（带 1 个 corrupt）：exit 1，其余候选继续删，审计 gc.delete ×3。
        data, _ = _json_cli(
            ["gc", "--runs-dir", str(runs), "--all-sealed", "--yes", "--json"],
            root,
            expect=1,
            label="gc corrupt execute",
        )
        H.check(set(data) == {"dry_run", "deleted", "skipped"}, "A2 执行 JSON 应为 #62 三字段")
        H.check(
            set(data["deleted"]) == {"old-a", "old-b", "new-a"},
            f"A2 执行应删 old-a/old-b/new-a（全 sealed）：{data['deleted']!r}",
        )
        crippled = {item["run_id"]: item["reason"] for item in data["skipped"]}
        H.check(
            crippled.get("bad-corrupt") == "status-not-terminal",
            f"A2 执行模式仍应在 skipped 报告 corrupt（exit 1 的依据）：{crippled!r}",
        )
        H.check((runs / "bad-corrupt").is_dir(), "A2 corrupt run 不得被删除")
        H.check(not (runs / "old-a").exists(), "A2 --yes 后 old-a 应删除")
        audit = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(
            len([r for r in audit if r["event"] == "gc.delete"]) == 3,
            "A2 --yes 成功删除应各写 gc.delete 审计",
        )
        H.check(
            all(r["actor"] == "cli" for r in audit if r["event"] == "gc.delete"),
            "A2 CLI 删除审计 actor 应为 cli",
        )

        # 干净目录 --yes → exit 0。
        with H.temp_work("se-verify-158f-gc2c-") as r3:
            rd3 = r3 / "runs"
            H.make_run(rd3, "good", sealed_at=_sealed(40))
            ok, _ = _json_cli(
                ["gc", "--runs-dir", str(rd3), "--all-sealed", "--yes", "--json"],
                r3,
                expect=0,
                label="gc --yes clean",
            )
            H.check(
                ok["deleted"] == ["good"],
                f"A1 干净 --yes 应 exit 0 且 deleted=['good']：{ok!r}",
            )
            H.check(not (rd3 / "good").exists(), "A1 --yes 应实际删除")

            # 删除失败（Windows 打开句柄锁住文件）→ failed 进 skipped、exit 1、run 保留、可重跑。
            locked = H.make_run(rd3, "locked-run", sealed_at=_sealed(40))
            handle = open(locked / "artifacts" / "report.md", "r", encoding="utf-8")
            try:
                fail, _ = _json_cli(
                    ["gc", "--runs-dir", str(rd3), "--all-sealed", "--yes", "--json"],
                    r3,
                    expect=1,
                    label="gc locked failure",
                )
            finally:
                handle.close()
            failed_reasons = {item["run_id"]: item["reason"] for item in fail["skipped"]}
            H.check(
                failed_reasons.get("locked-run", "").startswith("delete failed:"),
                f"A1 删除失败应在 skipped 报告 delete failed：{failed_reasons!r}",
            )
            H.check(fail["deleted"] == [], f"A1 删除失败不得静默进 deleted：{fail['deleted']!r}")
            H.check((rd3 / "locked-run").is_dir(), "A1 删除失败后原目录应保留")
            retry, _ = _json_cli(
                ["gc", "--runs-dir", str(rd3), "--all-sealed", "--yes", "--json"],
                r3,
                expect=0,
                label="gc retry after unlock",
            )
            H.check(
                retry["deleted"] == ["locked-run"],
                f"A1 解锁后重跑应成功删除：{retry!r}",
            )
            H.check(not (rd3 / "locked-run").exists(), "A1 重跑后 locked-run 应删除")


def _scenario_retention_plan_apply_cli() -> None:
    with H.temp_work("se-verify-158f-ret-") as root:
        runs = root / "runs"
        H.make_run(runs, "old-a", sealed_at=_sealed(40))
        H.make_run(runs, "old-b", sealed_at=_sealed(20))
        H.make_run(runs, "new-a", sealed_at=_sealed(0.01))
        H.write_text(runs / "notes.txt", "keep\n")
        _cfg(root, retention={"max_age_days": 1})

        # plan --json：来自 config 的 [retention]，默认 dry-run；输出 report。
        before = H.snapshot_tree(root)
        plan, _ = _json_cli(
            ["retention", "plan", "--json"], root, expect=0, label="retention plan --json"
        )
        H.check(
            plan["schema_version"] == "retention-plan/1",
            f"A2 plan schema 错误：{plan.get('schema_version')!r}",
        )
        H.check(plan["dry_run"] is True, "A2 retention plan 默认 dry-run")
        H.check(
            plan["policy"]["max_age_days"] == 1,
            f"A2 plan 的 policy 应来自 se.toml [retention]：{plan['policy']!r}",
        )
        H.check(
            {i["run_id"] for i in plan["eligible"]} == {"old-a", "old-b"},
            f"A2 plan eligible 应为 old-a/old-b：{plan['eligible']!r}",
        )
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A2 retention plan 必须只读")

        # 人类摘要：scanned/eligible/skipped/totals。
        human = H.run_cli(["retention", "plan"], cwd=root, timeout=120)
        H.check(human.returncode == 0, f"A2 retention plan 人类输出应 exit 0：{human.summary()}")
        H.assert_no_traceback(human, "retention plan human")
        for word in ("scanned", "eligible", "old-a", "skipped"):
            H.check(
                word in human.stdout, f"A2 retention plan 人类摘要应含 {word!r}：{human.stdout!r}"
            )
        H.check(
            "over_capacity" in human.stdout or "kept" in human.stdout,
            f"A2 人类摘要应含 totals 信息：{human.stdout!r}",
        )

        # 未配置 [retention]（全 0）→ 无 eligible；policy 来自 config。
        with H.temp_work("se-verify-158f-ret-default-") as r0:
            rd0 = r0 / "runs"
            H.make_run(rd0, "very-old", sealed_at=_sealed(400))
            _cfg(r0, retention={})
            p0, _ = _json_cli(
                ["retention", "plan", "--json"], r0, expect=0, label="retention plan default policy"
            )
            H.check(
                p0["eligible"] == [], f"A2 未配置 retention 时不应有 eligible：{p0['eligible']!r}"
            )
            H.check(
                p0["policy"]
                == {
                    "enabled": False,
                    "max_age_days": 0,
                    "failed_max_age_days": 0,
                    "max_runs": 0,
                    "max_bytes": 0,
                    "keep_recent": 0,
                    "archive": False,
                },
                f"A2 默认 policy 不符：{p0['policy']!r}",
            )
            # --config 放在 se 后 / 叶命令后均生效。
            alt = H.write_se_toml(r0 / "alt.toml", retention={"max_age_days": 2})
            p1, _ = _json_cli(
                ["retention", "plan", "--config", str(alt), "--json"],
                r0,
                expect=0,
                label="retention plan --config leaf",
            )
            H.check(
                {i["run_id"] for i in p1["eligible"]} == {"very-old"},
                f"A2 --config（叶命令后）应生效：{p1['eligible']!r}",
            )
            p2, _ = _json_cli(
                ["--config", str(alt), "retention", "plan", "--json"],
                r0,
                expect=0,
                label="retention plan --config global",
            )
            H.check(
                {i["run_id"] for i in p2["eligible"]} == {"very-old"},
                f"A2 --config（se 后）应生效：{p2['eligible']!r}",
            )

        # plan --runs-dir 覆盖 config。
        other = root / "other-runs"
        H.make_run(other, "only-other", sealed_at=_sealed(40))
        p_other, _ = _json_cli(
            ["retention", "plan", "--runs-dir", str(other), "--json"],
            root,
            expect=0,
            label="retention plan --runs-dir",
        )
        H.check(
            {i["run_id"] for i in p_other["eligible"]} == {"only-other"},
            f"A2 plan --runs-dir 覆盖失效：{p_other['eligible']!r}",
        )

        # apply 缺 --yes → 打印计划、exit 2、不删不审计。
        audit_before = list(H.read_jsonl(root / ".se" / "audit.jsonl"))
        noyes = H.run_cli(["retention", "apply", "--json"], cwd=root, timeout=120)
        H.check(noyes.returncode == 2, f"A2 retention apply 缺 --yes 应 exit 2：{noyes.summary()}")
        H.assert_no_traceback(noyes, "retention apply no --yes")
        noyes_data = noyes.json()
        H.check(
            noyes_data["dry_run"] is True
            and {i["run_id"] for i in noyes_data["eligible"]} == {"old-a", "old-b"},
            f"A2 缺 --yes 应输出计划：{noyes_data!r}",
        )
        H.check((runs / "old-a").is_dir() and (runs / "old-b").is_dir(), "A2 缺 --yes 不得删除")
        H.check(
            H.read_jsonl(root / ".se" / "audit.jsonl") == audit_before, "A2 缺 --yes 不得写审计"
        )
        noyes_human = H.run_cli(["retention", "apply"], cwd=root, timeout=120)
        H.check(
            noyes_human.returncode == 2,
            f"A2 retention apply 人类输出缺 --yes 应 exit 2：{noyes_human.summary()}",
        )
        H.check(
            "old-a" in noyes_human.stdout, f"A2 缺 --yes 人类输出应含计划：{noyes_human.stdout!r}"
        )

        # apply --yes --json → 执行、exit 0、JSON 结果、删除、审计 actor cli。
        data, _ = _json_cli(
            ["retention", "apply", "--yes", "--json"],
            root,
            expect=0,
            label="retention apply --yes --json",
        )
        H.check(data["dry_run"] is False, f"A2 apply 报告 dry_run 应为 false：{data!r}")
        H.check(
            set(data["deleted"]) == {"old-a", "old-b"}
            and data["archived"] == []
            and data["failed"] == [],
            f"A2 apply 删除结果异常：{data!r}",
        )
        H.check(data["audit_written"] is True, "A2 apply 成功应 audit_written=true")
        H.check(
            not (runs / "old-a").exists() and not (runs / "old-b").exists(),
            "A2 apply --yes 应删除 old-a/old-b",
        )
        H.check(
            (runs / "new-a").is_dir() and (runs / "notes.txt").is_file(),
            "A2 apply 不得删除未命中 run / 普通文件",
        )
        records = H.read_jsonl(root / ".se" / "audit.jsonl")
        deletes = [r for r in records if r["event"] == "retention.delete"]
        H.check(
            len(deletes) == 2 and all(r["actor"] == "cli" for r in deletes),
            f"A2 CLI apply 应写 2 条 retention.delete（actor=cli）：{deletes!r}",
        )
        # 人类输出含结果摘要。
        H.make_run(runs, "old-c", sealed_at=_sealed(30))
        human_apply = H.run_cli(["retention", "apply", "--yes"], cwd=root, timeout=120)
        H.check(
            human_apply.returncode == 0,
            f"A2 retention apply --yes 人类输出应 exit 0：{human_apply.summary()}",
        )
        H.check(
            "old-c" in human_apply.stdout
            and any(w in human_apply.stdout for w in ("deleted", "applied", "已删")),
            f"A2 apply 人类输出应含已删摘要：{human_apply.stdout!r}",
        )

        # apply 失败（archive 目标冲突）→ exit 1、仍输出 JSON、原 run 保留。
        with H.temp_work("se-verify-158f-ret-fail-") as r2:
            rd2 = r2 / "runs"
            H.make_run(rd2, "arch-x", sealed_at=_sealed(40))
            _cfg(r2, retention={"max_age_days": 1, "archive": True})
            H.write_text(r2 / ".se" / "archive" / "arch-x" / "sentinel.txt", "SENTINEL-158f\n")
            conflict, _ = _json_cli(
                ["retention", "apply", "--yes", "--json"],
                r2,
                expect=1,
                label="retention apply failed exit 1",
            )
            H.check(
                len(conflict["failed"]) == 1 and conflict["failed"][0]["run_id"] == "arch-x",
                f"A2 apply 失败应进 failed：{conflict['failed']!r}",
            )
            H.check(conflict["archived"] == [], "A2 目标冲突时不应 archived")
            H.check((rd2 / "arch-x").is_dir(), "A2 apply 失败应保留原 run")
            H.check(
                (r2 / ".se" / "archive" / "arch-x" / "sentinel.txt").is_file(),
                "A2 apply 不得覆盖已有归档目标",
            )
            H.check(
                any(
                    r["event"] == "retention.failed"
                    for r in H.read_jsonl(r2 / ".se" / "audit.jsonl")
                ),
                "A2 apply 失败应写 retention.failed 审计",
            )


# --------------------------------------------------------------------------- #
# A2: se retention pin/unpin/pins/restore/audit
# --------------------------------------------------------------------------- #
def _scenario_retention_subcommands_cli() -> None:
    with H.temp_work("se-verify-158f-sub-") as root:
        runs = root / "runs"
        H.make_run(runs, "old-pin", sealed_at=_sealed(40))
        H.make_run(runs, "old-free", sealed_at=_sealed(40))
        H.make_run(runs, "new-a", sealed_at=_sealed(0.01))
        _cfg(root, retention={"max_age_days": 1, "archive": True})

        # pin（--runs-dir 生效；--reason 落 pins + 审计）
        res = H.run_cli(
            ["retention", "pin", "old-pin", "--reason", "保留审计", "--runs-dir", str(runs)],
            cwd=root,
            timeout=120,
        )
        H.check(res.returncode == 0, f"A2 pin 应 exit 0：{res.summary()}")
        H.assert_no_traceback(res, "retention pin")
        pins = H.read_json(root / ".se" / "pins.json")["pins"]
        H.check(
            "old-pin" in pins and pins["old-pin"]["reason"] == "保留审计",
            f"A2 pin 应写 .se/pins.json：{pins!r}",
        )
        H.check((runs / "old-pin").is_dir(), "A2 pin 不得删除 run")

        # pins --json 纯 JSON；人类含 run id / reason。
        pins_json, _ = _json_cli(
            ["retention", "pins", "--json", "--runs-dir", str(runs)],
            root,
            expect=0,
            label="retention pins --json",
        )
        H.check(
            list(pins_json) == ["old-pin"] and pins_json["old-pin"]["reason"] == "保留审计",
            f"A2 pins --json 结果错误：{pins_json!r}",
        )
        pins_human = H.run_cli(
            ["retention", "pins", "--runs-dir", str(runs)], cwd=root, timeout=120
        )
        H.check(
            pins_human.returncode == 0
            and "old-pin" in pins_human.stdout
            and "保留审计" in pins_human.stdout,
            f"A2 pins 人类输出应含 run/reason：{pins_human.stdout!r}",
        )

        # plan：pinned → skipped pinned；old-free → eligible。
        plan, _ = _json_cli(
            ["retention", "plan", "--json", "--runs-dir", str(runs)],
            root,
            expect=0,
            label="retention plan with pin",
        )
        H.check(
            {i["run_id"] for i in plan["eligible"]} == {"old-free"},
            f"A2 pinned run 不应 eligible：{plan['eligible']!r}",
        )
        H.check(
            {i["run_id"]: i["reason"] for i in plan["skipped"]}.get("old-pin") == "pinned",
            f"A2 pinned 应 skipped pinned：{plan['skipped']!r}",
        )

        # unpin → pins 空 + 审计。
        res = H.run_cli(
            ["retention", "unpin", "old-pin", "--runs-dir", str(runs)], cwd=root, timeout=120
        )
        H.check(res.returncode == 0, f"A2 unpin 应 exit 0：{res.summary()}")
        H.check(H.read_json(root / ".se" / "pins.json")["pins"] == {}, "A2 unpin 后 pins 应为空")

        # archive → restore 经由 CLI（apply 使用 archive=true 的 config）。
        arch, _ = _json_cli(
            ["retention", "apply", "--yes", "--json", "--runs-dir", str(runs)],
            root,
            expect=0,
            label="retention apply archive",
        )
        H.check(
            set(arch["archived"]) == {"old-free", "old-pin"},
            f"A2 archive 应归档 old-free/old-pin：{arch['archived']!r}",
        )
        H.check(
            (root / ".se" / "archive" / "old-pin").is_dir(),
            "A2 archive 应位于 .se/archive/<run_id>",
        )
        H.check(not (runs / "old-pin").exists(), "A2 归档后原目录应移走")
        restore = H.run_cli(
            ["retention", "restore", "old-pin", "--runs-dir", str(runs)], cwd=root, timeout=120
        )
        H.check(restore.returncode == 0, f"A2 restore 应 exit 0：{restore.summary()}")
        H.assert_no_traceback(restore, "retention restore")
        H.check(
            (runs / "old-pin").is_dir() and not (root / ".se" / "archive" / "old-pin").exists(),
            "A2 restore 应把 run 移回 runs_dir",
        )

        # audit --json 纯 JSON、seq 升序、event 含 pin/unpin/archive/restore；--limit 取末 N 条。
        audit, _ = _json_cli(
            ["retention", "audit", "--json", "--runs-dir", str(runs)],
            root,
            expect=0,
            label="retention audit --json",
        )
        H.check(isinstance(audit, list) and audit, f"A2 audit --json 应为非空数组：{audit!r}")
        H.check(
            [r["seq"] for r in audit] == sorted(r["seq"] for r in audit), "A2 audit 应按 seq 升序"
        )
        events = {r["event"] for r in audit}
        H.check(
            {"retention.pin", "retention.unpin", "retention.archive", "retention.restore"}
            <= events,
            f"A2 audit 应含 pin/unpin/archive/restore：{events}",
        )
        limited, _ = _json_cli(
            ["retention", "audit", "--limit", "2", "--json", "--runs-dir", str(runs)],
            root,
            expect=0,
            label="retention audit --limit",
        )
        H.check(limited == audit[-2:], f"A2 audit --limit 2 应返回末 2 条：{limited!r}")
        audit_human = H.run_cli(
            ["retention", "audit", "--limit", "3", "--runs-dir", str(runs)], cwd=root, timeout=120
        )
        H.check(
            audit_human.returncode == 0 and "retention." in audit_human.stdout,
            f"A2 audit 人类输出应含事件：{audit_human.stdout!r}",
        )

        # 默认 runs_dir 来自 config（无 --runs-dir 时 pin 也生效）。
        with H.temp_work("se-verify-158f-sub-default-") as r2:
            rd2 = r2 / "runs"
            H.make_run(rd2, "only-run", sealed_at=_sealed(40))
            _cfg(r2, retention={"max_age_days": 1})
            res2 = H.run_cli(["retention", "pin", "only-run"], cwd=r2, timeout=120)
            H.check(
                res2.returncode == 0 and (r2 / ".se" / "pins.json").is_file(),
                f"A2 无 --runs-dir 时 pin 应用 config.paths.runs_dir：{res2.summary()}",
            )
            H.check(
                list(H.read_json(r2 / ".se" / "pins.json")["pins"]) == ["only-run"],
                "A2 默认 runs_dir pin 未生效",
            )

        # 错误：run 不存在 / 非法 run_id / 恢复不存在 / 坏 pins → stderr 单行中文、exit 1、无 traceback。
        cases = [
            ["retention", "pin", "no-such-run", "--runs-dir", str(runs)],
            ["retention", "pin", "../evil", "--runs-dir", str(runs)],
            ["retention", "restore", "no-such-archive", "--runs-dir", str(runs)],
            ["retention", "restore", "../evil", "--runs-dir", str(runs)],
        ]
        for args in cases:
            res = H.run_cli(args, cwd=root, timeout=120)
            H.assert_single_line_cn_error(res, f"A2 {args[:3]!r}")
        # 坏 pins：pins / plan / apply 都应单行中文 exit 1。
        bad_dir = root / "badpins" / "runs"
        H.make_run(bad_dir, "old", sealed_at=_sealed(40))
        H.write_text(root / "badpins" / ".se" / "pins.json", "{broken")
        for args in (
            ["retention", "pins", "--runs-dir", str(bad_dir)],
            ["retention", "plan", "--runs-dir", str(bad_dir), "--json"],
            ["retention", "apply", "--yes", "--runs-dir", str(bad_dir), "--json"],
        ):
            res = H.run_cli(args, cwd=root, timeout=120)
            H.assert_single_line_cn_error(res, f"A2 坏 pins {args[:2]!r}")
        H.check((bad_dir / "old").is_dir(), "A2 坏 pins 时不得继续清理（fail-safe）")


# --------------------------------------------------------------------------- #
# A3/A5: se.run 自动清理钩子（假 harness 真 e2e）
# --------------------------------------------------------------------------- #
def _run_config(root: Path, runs: Path, harness: Path, retention: dict[str, Any]) -> Any:
    from se.config import load_config

    path = H.write_se_toml(
        root / "se.toml",
        retention=retention,
        paths={"runs_dir": str(runs)},
        harness={"default": "claude", "claude_bin": sys.executable, "claude_args": [str(harness)]},
        run={"tick_interval_ms": 20, "max_concurrency": 1},
    )
    return load_config(path)


def _assert_run_sealed(run_dir: Path, label: str) -> None:
    state = H.read_json(run_dir / "state.json")
    manifest = H.read_json(run_dir / "manifest.json")
    H.check(
        state.get("status") == "completed",
        f"{label}：run 应 completed，实际 {state.get('status')!r}",
    )
    H.check(bool(manifest.get("sealed_at")), f"{label}：manifest.sealed_at 应存在（封存）")
    H.check(
        state.get("status") == "completed" and len(state) == 13,
        f"{label}：state 顶层应保持 13 键（main 含 evaluation），实际 {len(state)}：{sorted(state)}",
    )


def _scenario_auto_clean_hook() -> None:
    import se

    with H.temp_work("se-verify-158f-auto-") as root:
        runs = root / "runs"
        old = H.make_run(runs, "old-auto", sealed_at=_sealed(40), payload_bytes=64)
        harness = H.write_fake_harness(root)
        # max_bytes=1：不加 protect 时当前 run 也会被上限命中；hook 必须 protect 当前 run。
        cfg = _run_config(root, runs, harness, {"enabled": True, "max_bytes": 1})
        run_dir = se.run("158f auto clean", config=cfg)
        H.check(
            run_dir.is_dir() and run_dir.parent == runs.resolve(),
            f"A3 se.run 应在 runs_dir 下建 run：{run_dir}",
        )
        _assert_run_sealed(run_dir, "A3 enabled auto-clean")
        H.check(run_dir.is_dir(), "A3 当前 run 不得被自动清理删除")
        H.check(not old.exists(), "A3 自动清理应按 config.retention 删除旧 run")
        records = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(
            any(r["event"] == "retention.delete" and r["run_id"] == "old-auto" for r in records),
            f"A3 自动清理应写 retention.delete(old-auto) 审计：{records!r}",
        )
        H.check(
            all(r["actor"] == "auto" for r in records if r["event"] == "retention.delete"),
            f"A3 自动清理审计 actor 应为 auto：{records!r}",
        )
        H.check(
            all(r["run_id"] != run_dir.name for r in records),
            f"A3 当前 run 不应出现在审计（protect 当前 run）：{records!r}",
        )
        H.check(
            not any(p.name == "audit.jsonl" for p in run_dir.rglob("*")),
            "A3 自动清理审计不得写当前 run 目录",
        )
        H.check(
            not any(p.name == "pins.json" for p in run_dir.rglob("*")),
            "A3 治理旁路文件不得写当前 run 目录",
        )
        # 当前 run 封存后内容保持：审计/清理未写它（快照在调用后稳定，再读一次仍一致）。
        snap = H.snapshot_tree(run_dir)
        H.check(H.snapshot_tree(run_dir) == snap, "A3 当前 run 内容应稳定")
        H.check(
            (run_dir / "artifacts" / "task.md").is_file()
            or (run_dir / "artifacts" / "proposal.md").is_file(),
            "A3 自动清理不应影响 run 产物",
        )

    # enabled=false（默认）：旧 run 不清理、不写审计。
    with H.temp_work("se-verify-158f-auto-off-") as root:
        runs = root / "runs"
        old = H.make_run(runs, "old-keep", sealed_at=_sealed(40))
        harness = H.write_fake_harness(root)
        cfg = _run_config(root, runs, harness, {})
        run_dir = se.run("158f auto off", config=cfg)
        _assert_run_sealed(run_dir, "A3 disabled auto-clean")
        H.check(old.is_dir(), "A3 enabled=false（默认）不得自动清理")
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A3 enabled=false 不得写治理审计")
        H.check(not (root / ".se" / "archive").exists(), "A3 enabled=false 不得建 archive")

    # 清理异常被吞掉：坏 pins → plan 抛 ValueError，但 se.run 仍正常返回且 run 封存。
    with H.temp_work("se-verify-158f-auto-err-") as root:
        runs = root / "runs"
        old = H.make_run(runs, "old-err", sealed_at=_sealed(40))
        H.write_text(root / ".se" / "pins.json", "{corrupt pins")
        harness = H.write_fake_harness(root)
        cfg = _run_config(root, runs, harness, {"enabled": True, "max_age_days": 1})
        run_dir = se.run("158f auto exception swallowed", config=cfg)
        H.check(run_dir.is_dir(), "A3 自动清理异常不得影响 se.run 返回")
        _assert_run_sealed(run_dir, "A3 auto-clean exception swallowed")
        H.check(old.is_dir(), "A3 坏 pins 时自动清理应 fail-safe 不删任何 run")
        H.check(
            (root / ".se" / "pins.json").read_text(encoding="utf-8") == "{corrupt pins",
            "A3 自动清理不得修复/改写坏 pins",
        )
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A3 清理异常被吞掉时不应有删除审计")

    # wait_for_control=True 路径一致：同样在返回后自动清理并 protect 当前 run。
    with H.temp_work("se-verify-158f-auto-wait-") as root:
        runs = root / "runs"
        old = H.make_run(runs, "old-wait", sealed_at=_sealed(40), payload_bytes=64)
        harness = H.write_fake_harness(root)
        cfg = _run_config(root, runs, harness, {"enabled": True, "max_bytes": 1})
        run_dir = se.run("158f auto wait", config=cfg, wait_for_control=True)
        _assert_run_sealed(run_dir, "A3 wait_for_control auto-clean")
        H.check(run_dir.is_dir(), "A3 wait_for_control 路径当前 run 不得被清理")
        H.check(not old.exists(), "A3 wait_for_control 路径也应自动清理旧 run")
        records = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(
            any(
                r["event"] == "retention.delete"
                and r["run_id"] == "old-wait"
                and r["actor"] == "auto"
                for r in records
            ),
            f"A3 wait_for_control 自动清理审计异常：{records!r}",
        )
        H.check(
            all(r["run_id"] != run_dir.name for r in records),
            "A3 wait_for_control 路径当前 run 应 protected",
        )


# --------------------------------------------------------------------------- #
# A4: se run --idea 既有行为 / help / CLI 只走公开 API
# --------------------------------------------------------------------------- #
def _scenario_existing_run_and_help() -> None:
    with H.temp_work("se-verify-158f-runcli-") as root:
        runs = root / "runs"
        H.make_run(runs, "old-for-cli", sealed_at=_sealed(40))
        harness = H.write_fake_harness(root)
        H.write_se_toml(
            root / "se.toml",
            paths={"runs_dir": "runs"},
            harness={
                "default": "claude",
                "claude_bin": sys.executable,
                "claude_args": [str(harness)],
            },
            run={"tick_interval_ms": 20, "max_concurrency": 1},
        )
        result = H.run_cli(["run", "--idea", "158f CLI baseline"], cwd=root, timeout=240)
        H.check(result.returncode == 0, f"A4 se run --idea 应 exit 0：{result.summary()}")
        H.assert_no_traceback(result, "se run --idea")
        run_id = result.stdout.strip()
        H.check(
            bool(run_id) and "\n" not in run_id,
            f"A4 se run --idea 应仅打印 run-id：{result.stdout!r}",
        )
        run_dir = runs / run_id
        H.check(run_dir.is_dir(), f"A4 打印的 run-id 应存在目录：{run_dir}")
        _assert_run_sealed(run_dir, "A4 se run --idea")
        H.check(
            (runs / "old-for-cli").is_dir(), "A4 默认（retention 未启用）se run --idea 不得触发清理"
        )
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A4 默认 se run --idea 不得写治理审计")

        # help 全部 exit 0、无 traceback。
        helps = [
            ["--help"],
            ["gc", "--help"],
            ["retention", "--help"],
            ["retention", "plan", "--help"],
            ["retention", "apply", "--help"],
            ["retention", "pin", "--help"],
            ["retention", "audit", "--help"],
        ]
        for args in helps:
            res = H.run_cli(args, cwd=root, timeout=60)
            H.check(res.returncode == 0, f"A4 {' '.join(args)} 应 exit 0：{res.summary()}")
            H.assert_no_traceback(res, f"A4 {' '.join(args)}")
            H.check(
                "usage" in res.stdout.lower(),
                f"A4 {' '.join(args)} 应打印 usage：{res.stdout[:200]!r}",
            )
        gc_help = H.run_cli(["gc", "--help"], cwd=root, timeout=60).stdout
        for opt in ("--older-than", "--all-sealed", "--dry-run", "--yes", "--json", "--runs-dir"):
            H.check(opt in gc_help, f"A4 se gc --help 应含 {opt}：{gc_help!r}")
        retention_help = H.run_cli(["retention", "--help"], cwd=root, timeout=60).stdout
        for word in ("plan", "apply", "pin", "unpin", "pins", "restore", "audit"):
            H.check(
                word in retention_help,
                f"A4 se retention --help 应含子命令 {word}：{retention_help!r}",
            )
        main_help_res = H.run_cli_subprocess(["--help"], cwd=root, timeout=120)
        H.check(
            main_help_res.returncode == 0,
            f"A4 se --help（子进程）应 exit 0：{main_help_res.summary()}",
        )
        H.assert_no_traceback(main_help_res, "A4 se --help（子进程）")
        main_help = main_help_res.stdout
        for word in ("gc", "retention", "budget", "run"):
            H.check(word in main_help, f"A4 se --help 应含命令 {word}：{main_help!r}")

    # A4 静态：CLI 只经公开 API（不 import se.retention/se.config/se.ops 的 _internal）。
    cli_source = (H.REPO / "src" / "se" / "cli" / "__init__.py").read_text(encoding="utf-8")
    budget_cli = H.REPO / "src" / "se" / "cli" / "_budget_cli.py"
    sources = [cli_source, budget_cli.read_text(encoding="utf-8") if budget_cli.is_file() else ""]
    for text in sources:
        for forbidden in (
            "retention._internal",
            "budget._internal",
            "ops._internal",
            "config._internal",
        ):
            H.check(forbidden not in text, f"A4 CLI 不应 import 内部模块（发现 {forbidden!r}）")
    H.check(
        "from se import retention" in cli_source or "from se.retention import" in cli_source,
        "A4 CLI 应通过公开入口使用 se.retention",
    )
    H.check(
        "from se.config import load_config" in cli_source, "A4 CLI 应通过公开入口使用 se.config"
    )


SCENARIOS = [
    (
        "A1 gc --dry-run/--json/默认 runs-dir/人类摘要/缺 --yes exit 2",
        _scenario_gc_dry_run_and_defaults,
    ),
    (
        "A1 gc 退出码（argparse 2 / 损坏与失败 1 / 成功 0）+ 锁文件删除失败",
        _scenario_gc_exit_codes_and_failures,
    ),
    (
        "A2 se retention plan/apply --json/--yes/失败 exit 1/--config",
        _scenario_retention_plan_apply_cli,
    ),
    (
        "A2 se retention pin/unpin/pins/restore/audit + 错误契约",
        _scenario_retention_subcommands_cli,
    ),
    (
        "A3 se.run 自动清理（enabled/disabled/异常吞掉/wait_for_control/protect 当前 run）",
        _scenario_auto_clean_hook,
    ),
    ("A4 se run --idea 既有行为 + help + CLI 只走公开 API", _scenario_existing_run_and_help),
]


def main() -> int:
    return H.run_scenarios("#158f", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
