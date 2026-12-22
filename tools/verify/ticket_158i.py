#!/usr/bin/env python3
"""#158i 独立验收：预算 CLI（status/ledger/reconcile）与可插拔对账接口（D-098）。

覆盖 BACKLOG 158i A1–A5：``se budget status|ledger|reconcile`` 的 JSON/人类输出、
退出码、默认 runs-dir 与 ``--run`` 过滤；``reconcile_statement`` /
``jsonl_statement_adapter`` / ``csv_statement_adapter`` 导出与可插拔 adapter；
statement 校验与行号/字段错误；对账报告聚合/delta/matched/unknown cost/
ledger_only/statement_only/reconciled；审计 ``budget.reconcile``；错误单行中文。
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

import _governance_158_helper as H

from se.budget import (
    RECONCILE_SCHEMA_VERSION,
    csv_statement_adapter,
    evaluate_budget,
    jsonl_statement_adapter,
    load_ledger,
    reconcile_statement,
    record_spend,
)
from se.config import load_config

T0 = H.utc(2026, 6, 1)


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _cfg_path(root: Path, runs: Path) -> Path:
    return H.write_se_toml(
        root / "se.toml",
        budget={
            "enabled": True,
            "on_exceed": "pause",
            "warn_percent": 80,
            "run_tokens": 100,
            "ticket_tokens": 60,
            "role_tokens": 55,
            "global_tokens": 100,
        },
        paths={"runs_dir": str(runs)},
    )


def _populate(runs: Path) -> None:
    record_spend(
        runs, run_id="run-A", ticket_id="T1", role="coder", tokens=60, cost_usd=0.3, recorded_at=T0
    )
    record_spend(
        runs, run_id="run-A", ticket_id="T2", role="tester", tokens=50, cost_usd=0.2, recorded_at=T0
    )
    record_spend(
        runs, run_id="run-B", ticket_id="T1", role="coder", tokens=20, cost_usd=0.1, recorded_at=T0
    )


def _strip_generated(payload: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(payload)
    data.pop("generated_at", None)
    return data


def _is_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


# --------------------------------------------------------------------------- #
# A1: se budget status
# --------------------------------------------------------------------------- #
def _scenario_status_cli() -> None:
    with H.temp_work("se-verify-158i-status-") as root:
        runs = root / "custom-runs"
        H.make_run(runs, "run-A")
        _populate(runs)
        cfg_path = _cfg_path(root, runs)
        policy = load_config(cfg_path).budget

        # 无 --run：只 global；JSON == evaluate_budget（除 generated_at）。
        # 第一条走真实子进程 `python -m se`，其余走公开入口 `se.cli.main`。
        result = H.run_cli_subprocess(["budget", "status", "--json"], cwd=root, timeout=180)
        H.check(result.returncode == 0, f"A1 budget status --json 应 exit 0：{result.summary()}")
        H.assert_no_traceback(result, "budget status --json")
        data = result.json()
        expected = evaluate_budget(runs, policy=policy, run_id=None)
        H.check(
            _strip_generated(data) == _strip_generated(expected),
            f"A1 status --json 应等于 evaluate_budget：\n{data}\n!=\n{expected}",
        )
        H.check(
            data["run"] is None and data["by_ticket"] == {} and data["by_role"] == {},
            "A1 无 --run 时 run=None / by_*={}",
        )
        H.check(
            data["global"] == {"tokens": 130, "cost_usd": 0.6, "runs": 2, "records": 3},
            f"A1 global 汇总错误：{data['global']!r}",
        )
        H.check(
            [(b["scope"], b["key"], b["metric"]) for b in data["breaches"]]
            == [("global", None, "tokens")],
            f"A1 无 --run 只应评估 global：{data['breaches']!r}",
        )
        H.check(data["exceeded"] is True, "A1 global 130/100 应 exceeded=true")

        # 有 --run：run/by_ticket/by_role/global 全量。
        res_run = H.run_cli(["budget", "status", "--run", "run-A", "--json"], cwd=root, timeout=120)
        H.check(res_run.returncode == 0, f"A1 budget status --run 应 exit 0：{res_run.summary()}")
        run_data = res_run.json()
        expected_run = evaluate_budget(runs, policy=policy, run_id="run-A")
        H.check(
            _strip_generated(run_data) == _strip_generated(expected_run),
            "A1 status --run --json 应等于 evaluate_budget(run_id=...)",
        )
        H.check(
            run_data["run"] == {"run_id": "run-A", "tokens": 110, "cost_usd": 0.5, "records": 2},
            f"A1 --run run 汇总错误：{run_data['run']!r}",
        )
        H.check(
            set(run_data["by_ticket"]) == {"T1", "T2"},
            f"A1 --run by_ticket 错误：{run_data['by_ticket']!r}",
        )
        H.check(
            set(run_data["by_role"]) == {"coder", "tester"},
            f"A1 --run by_role 错误：{run_data['by_role']!r}",
        )
        H.check(run_data["global"]["tokens"] == 130, "A1 --run 时 global 仍应是全账本")
        states = {(b["scope"], b["key"], b["metric"]): b["state"] for b in run_data["breaches"]}
        H.check(
            states.get(("run", None, "tokens")) == "exceeded",
            f"A1 run 110/100 应 exceeded：{states!r}",
        )
        H.check(
            states.get(("ticket", "T1", "tokens")) == "exceeded",
            f"A1 ticket T1 60/60 应 exceeded：{states!r}",
        )
        H.check(
            states.get(("ticket", "T2", "tokens")) == "warn",
            f"A1 ticket T2 50/60 应 warn：{states!r}",
        )
        H.check(
            states.get(("role", "coder", "tokens")) == "exceeded",
            f"A1 role coder 60/55 应 exceeded：{states!r}",
        )
        H.check(
            states.get(("role", "tester", "tokens")) == "warn",
            f"A1 role tester 50/55 应 warn：{states!r}",
        )
        H.check(
            states.get(("global", None, "tokens")) == "exceeded",
            f"A1 global 应始终评估：{states!r}",
        )

        # 人类摘要：含 tokens/cost/global；--run 时含 run/ticket/role；告警/超限列表。
        human = H.run_cli(["budget", "status"], cwd=root, timeout=120)
        H.check(human.returncode == 0, f"A1 budget status 人类输出应 exit 0：{human.summary()}")
        H.assert_no_traceback(human, "budget status human")
        low = human.stdout.lower()
        for word in ("budget", "tokens", "cost", "global"):
            H.check(word in low, f"A1 status 人类摘要应含 {word!r}：{human.stdout!r}")
        H.check(
            "exceeded" in low or "超限" in human.stdout,
            f"A1 有告警时摘要应列超限：{human.stdout!r}",
        )
        human_run = H.run_cli(["budget", "status", "--run", "run-A"], cwd=root, timeout=120)
        H.check(human_run.returncode == 0, "A1 budget status --run 人类输出应 exit 0")
        for word in ("run-A", "T1", "coder", "exceeded"):
            H.check(
                word in human_run.stdout,
                f"A1 status --run 人类摘要应含 {word!r}：{human_run.stdout!r}",
            )

        # 空账本：合法零值。
        with H.temp_work("se-verify-158i-status-empty-") as r2:
            empty_runs = r2 / "runs"
            empty_runs.mkdir(parents=True)
            _cfg_path(r2, empty_runs)
            z = H.run_cli(["budget", "status", "--json"], cwd=r2, timeout=120)
            H.check(z.returncode == 0, f"A1 空账本 status --json 应 exit 0：{z.summary()}")
            zdata = z.json()
            H.check(
                zdata["global"] == {"tokens": 0, "cost_usd": 0.0, "runs": 0, "records": 0},
                f"A1 空账本 global 应为零值：{zdata['global']!r}",
            )
            H.check(
                zdata["run"] is None and zdata["by_ticket"] == {} and zdata["by_role"] == {},
                "A1 空账本无 run_id 字段异常",
            )
            H.check(
                zdata["breaches"] == [] and zdata["exceeded"] is False,
                "A1 空账本 breaches=[]/exceeded=false",
            )
            zr = H.run_cli(["budget", "status", "--run", "ghost", "--json"], cwd=r2, timeout=120)
            H.check(zr.returncode == 0, "A1 未知 --run 的 status 应 exit 0")
            zrdata = zr.json()
            H.check(
                zrdata["run"] == {"run_id": "ghost", "tokens": 0, "cost_usd": 0.0, "records": 0},
                f"A1 未知 run 的 run 汇总应为零值：{zrdata['run']!r}",
            )
            H.check(
                zrdata["breaches"] == [] and zrdata["exceeded"] is False,
                "A1 未知 run 不应有 breach",
            )

            # --runs-dir 覆盖 config。
            other = r2 / "other-runs"
            record_spend(
                other,
                run_id="only",
                ticket_id="T",
                role="coder",
                tokens=7,
                cost_usd=0.01,
                recorded_at=T0,
            )
            od = H.run_cli(
                ["budget", "status", "--runs-dir", str(other), "--json"], cwd=r2, timeout=120
            )
            oddata = od.json()
            H.check(
                od.returncode == 0
                and oddata["global"] == {"tokens": 7, "cost_usd": 0.01, "runs": 1, "records": 1},
                f"A1 --runs-dir 覆盖失效：{oddata['global']!r}",
            )


# --------------------------------------------------------------------------- #
# A2: se budget ledger
# --------------------------------------------------------------------------- #
def _scenario_ledger_cli() -> None:
    with H.temp_work("se-verify-158i-ledger-") as root:
        runs = root / "custom-runs"
        H.make_run(runs, "run-A")
        _populate(runs)
        _cfg_path(root, runs)
        run_snap = H.snapshot_tree(runs / "run-A")

        res = H.run_cli(["budget", "ledger", "--json"], cwd=root, timeout=120)
        H.check(res.returncode == 0, f"A2 budget ledger --json 应 exit 0：{res.summary()}")
        H.assert_no_traceback(res, "budget ledger --json")
        events = res.json()
        H.check(
            isinstance(events, list) and len(events) == 3,
            f"A2 ledger --json 应为 3 条数组：{events!r}",
        )
        H.check(events == load_ledger(runs), "A2 ledger --json 应等于 load_ledger（seq 升序）")
        H.check(
            [e["seq"] for e in events] == [1, 2, 3],
            f"A2 ledger seq 应升序：{[e['seq'] for e in events]}",
        )
        H.check(
            [e["run_id"] for e in events] == ["run-A", "run-A", "run-B"],
            "A2 全量账本 run 顺序/过滤错误",
        )

        fa = H.run_cli(["budget", "ledger", "--run", "run-A", "--json"], cwd=root, timeout=120)
        H.check(fa.returncode == 0, f"A2 ledger --run --json 应 exit 0：{fa.summary()}")
        fa_data = fa.json()
        H.check(
            [e["seq"] for e in fa_data] == [1, 2] and all(e["run_id"] == "run-A" for e in fa_data),
            f"A2 --run 过滤错误：{fa_data!r}",
        )
        fb = H.run_cli(["budget", "ledger", "--run", "run-B", "--json"], cwd=root, timeout=120)
        H.check([e["run_id"] for e in fb.json()] == ["run-B"], "A2 --run run-B 过滤错误")

        # --run 不存在 → 合法空（不是错误）。
        ghost = H.run_cli(
            ["budget", "ledger", "--run", "no-such-run", "--json"], cwd=root, timeout=120
        )
        H.check(ghost.returncode == 0, f"A2 --run 不存在应 exit 0：{ghost.summary()}")
        H.check(ghost.json() == [], f"A2 --run 不存在应输出 []：{ghost.json()!r}")

        human = H.run_cli(["budget", "ledger"], cwd=root, timeout=120)
        H.check(human.returncode == 0, "A2 ledger 人类输出应 exit 0")
        H.assert_no_traceback(human, "budget ledger human")
        for word in ("run-A", "run-B", "tokens", "coder"):
            H.check(word in human.stdout, f"A2 ledger 人类输出应含 {word!r}：{human.stdout!r}")
        H.check(
            "#1" in human.stdout and "#3" in human.stdout,
            f"A2 人类输出应逐条含 seq：{human.stdout!r}",
        )

        # 缺失账本 → 空；不写 run 目录。
        with H.temp_work("se-verify-158i-ledger-missing-") as r2:
            rd = r2 / "runs"
            rd.mkdir(parents=True)
            _cfg_path(r2, rd)
            miss = H.run_cli(["budget", "ledger", "--json"], cwd=r2, timeout=120)
            H.check(
                miss.returncode == 0 and miss.json() == [],
                f"A2 缺失账本应输出 [] 且 exit 0：{miss.summary()}",
            )
            miss_human = H.run_cli(["budget", "ledger"], cwd=r2, timeout=120)
            H.check(miss_human.returncode == 0, "A2 缺失账本人类输出应 exit 0")

        # --runs-dir 覆盖 config（独立 parent，避免与主 runs 共用同一个 .se 侧车）。
        other = root / "alt" / "runs"
        record_spend(other, run_id="other", ticket_id="T", tokens=9, recorded_at=T0)
        od = H.run_cli(
            ["budget", "ledger", "--runs-dir", str(other), "--json"], cwd=root, timeout=120
        )
        H.check(
            od.returncode == 0 and [e["run_id"] for e in od.json()] == ["other"],
            f"A2 ledger --runs-dir 覆盖失效：{od.stdout!r}",
        )

        H.assert_snapshot_unchanged(
            run_snap, H.snapshot_tree(runs / "run-A"), "A2 status/ledger 不得写 run 目录"
        )
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A2 status/ledger 为只读，不应写审计")


# --------------------------------------------------------------------------- #
# A3: 导出 + 适配器
# --------------------------------------------------------------------------- #
def _scenario_adapters() -> None:
    H.check(
        RECONCILE_SCHEMA_VERSION == "budget-reconcile/1",
        f"A3 RECONCILE_SCHEMA_VERSION 应为 budget-reconcile/1：{RECONCILE_SCHEMA_VERSION!r}",
    )
    import se.budget as budget

    for name in (
        "reconcile_statement",
        "jsonl_statement_adapter",
        "csv_statement_adapter",
        "RECONCILE_SCHEMA_VERSION",
    ):
        H.check(
            name in (getattr(budget, "__all__", ()) or ()), f"A3 se.budget.__all__ 应导出 {name}"
        )
        H.check(hasattr(budget, name), f"A3 se.budget 缺 {name}")

    with H.temp_work("se-verify-158i-adapters-") as root:
        # jsonl 适配器：逐行对象、空行跳过。
        jl = H.write_text(
            root / "s.jsonl",
            '{"provider": "p1", "tokens": 10, "cost_usd": 0.5}\n\n{"provider": "p2", "tokens": 3}\n',
        )
        rows = jsonl_statement_adapter(jl)
        H.check(
            rows
            == [{"provider": "p1", "tokens": 10, "cost_usd": 0.5}, {"provider": "p2", "tokens": 3}],
            f"A3 jsonl adapter 解析错误：{rows!r}",
        )
        bad = H.write_text(root / "bad.jsonl", '{"provider": "p1"}\nnot json\n')
        exc = H.expect_raises(
            ValueError, lambda: jsonl_statement_adapter(bad), "A3 jsonl 坏 JSON 应 ValueError"
        )
        H.check("2" in str(exc), f"A3 jsonl 坏 JSON 错误应含行号 2：{exc}")
        nonobj = H.write_text(root / "arr.jsonl", "[1, 2]\n")
        exc = H.expect_raises(
            ValueError, lambda: jsonl_statement_adapter(nonobj), "A3 jsonl 非对象行应 ValueError"
        )
        H.check("1" in str(exc), f"A3 jsonl 非对象错误应含行号 1：{exc}")

        # csv 适配器：header provider,tokens,cost_usd；额外列允许；空值 cost 默认 0。
        cv = H.write_text(
            root / "s.csv",
            "provider,tokens,cost_usd,note\np1,10,0.5,hello\np2,3,0.0,world\n",
        )
        rows = csv_statement_adapter(cv)
        H.check(
            rows
            == [
                {"provider": "p1", "tokens": 10, "cost_usd": 0.5},
                {"provider": "p2", "tokens": 3, "cost_usd": 0.0},
            ],
            f"A3 csv adapter 解析错误：{rows!r}",
        )
        nohead = H.write_text(root / "empty.csv", "")
        H.expect_raises(
            ValueError, lambda: csv_statement_adapter(nohead), "A3 空 csv 应 ValueError"
        )
        noprov = H.write_text(root / "noprov.csv", "tokens,cost_usd\n1,0.1\n")
        exc = H.expect_raises(
            ValueError, lambda: csv_statement_adapter(noprov), "A3 csv 缺 provider 列应 ValueError"
        )
        H.check("provider" in str(exc), f"A3 csv 缺 provider 列错误应含 provider：{exc}")
        badtok = H.write_text(root / "badtok.csv", "provider,tokens,cost_usd\np1,abc,0.1\n")
        exc = H.expect_raises(
            ValueError, lambda: csv_statement_adapter(badtok), "A3 csv 非法 tokens 应 ValueError"
        )
        H.check(
            "tokens" in str(exc) and "2" in str(exc),
            f"A3 csv 非法 tokens 错误应含 tokens 与行号 2：{exc}",
        )
        badcost = H.write_text(root / "badcost.csv", "provider,tokens,cost_usd\np1,1,abc\n")
        exc = H.expect_raises(
            ValueError, lambda: csv_statement_adapter(badcost), "A3 csv 非法 cost 应 ValueError"
        )
        H.check(
            "cost" in str(exc) and "2" in str(exc),
            f"A3 csv 非法 cost 错误应含 cost 与行号 2：{exc}",
        )

        # 语法合法但字段非法的行（通过 adapter 注入）→ 行号或字段。
        runs = root / "runs"
        runs.mkdir()
        bad_rows = [
            ([{"tokens": 1}], "provider"),
            ([{"provider": "p1", "tokens": -1}], "tokens"),
            ([{"provider": "p1", "tokens": "3"}], "tokens"),
            ([{"provider": "p1", "tokens": 1, "cost_usd": -0.1}], "cost_usd"),
            ([{"provider": "p1", "tokens": 1, "cost_usd": "x"}], "cost_usd"),
            ([{"provider": "   ", "tokens": 1}], "provider"),
            ([], "空"),
        ]
        for idx, (rows_bad, needle) in enumerate(bad_rows):
            exc = H.expect_raises(
                ValueError,
                lambda rows_bad=rows_bad: reconcile_statement(
                    runs,
                    root / f"virtual{idx}.jsonl",
                    adapter=lambda p, rows_bad=rows_bad: rows_bad,
                ),
                f"A3 非法 statement 行 {rows_bad!r} 应 ValueError",
            )
            H.check(needle in str(exc), f"A3 非法行错误应含 {needle!r}：{exc}")
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A3 非法 statement 不得写审计")


# --------------------------------------------------------------------------- #
# A3: reconcile 错误分支（文件级）
# --------------------------------------------------------------------------- #
def _scenario_statement_errors() -> None:
    with H.temp_work("se-verify-158i-stmt-err-") as root:
        runs = root / "runs"
        H.make_run(runs, "run-A")
        record_spend(
            runs,
            run_id="run-A",
            ticket_id="T",
            provider="p1",
            tokens=10,
            cost_usd=0.5,
            recorded_at=T0,
        )

        def bad(label: str, filename: str, text: str, **kwargs: Any) -> Exception:
            path = H.write_text(root / filename, text)
            return H.expect_raises(
                ValueError,
                lambda: reconcile_statement(runs, path, **kwargs),
                f"A3 非法 statement（{label}）应 ValueError",
            )

        e = bad("bad json", "bad.jsonl", '{"provider":"p1"}\n{oops\n')
        H.check("2" in str(e), f"A3 坏 JSON 错误应含行号 2：{e}")
        e = bad("missing provider", "noprov.jsonl", '{"tokens": 1}\n')
        H.check("provider" in str(e) and "1" in str(e), f"A3 缺 provider 错误应含字段与行号：{e}")
        e = bad("negative tokens", "negtok.jsonl", '{"provider":"p1","tokens":-1}\n')
        H.check("tokens" in str(e), f"A3 负 tokens 错误应含 tokens：{e}")
        e = bad("negative cost", "negcost.jsonl", '{"provider":"p1","tokens":1,"cost_usd":-1}\n')
        H.check("cost_usd" in str(e), f"A3 负 cost 错误应含 cost_usd：{e}")
        e = bad("empty jsonl", "empty.jsonl", "")
        H.check("空" in str(e) or "empty" in str(e).lower(), f"A3 空 statement 错误应提示为空：{e}")
        e = bad("bad csv tokens", "badtok.csv", "provider,tokens,cost_usd\np1,oops,0.1\n")
        H.check("tokens" in str(e) and "2" in str(e), f"A3 坏 CSV tokens 错误应含字段与行号：{e}")
        e = bad("csv no provider header", "noprov.csv", "tokens,cost_usd\n1,0.1\n")
        H.check("provider" in str(e), f"A3 CSV 缺 provider 表头错误应含 provider：{e}")
        e = bad("empty csv", "empty.csv", "")
        H.check("表头" in str(e) or "header" in str(e).lower(), f"A3 空 CSV 应提示缺表头：{e}")
        e = bad("unknown extension", "unknown.txt", '{"provider":"p1","tokens":1}\n')
        H.check(
            "格式" in str(e) or "format" in str(e).lower() or "扩展名" in str(e),
            f"A3 未知扩展名应提示格式：{e}",
        )
        e = bad("invalid format", "fmt.jsonl", '{"provider":"p1","tokens":1}\n', format="xml")
        H.check("format" in str(e) or "格式" in str(e), f"A3 非法 format 应提示 format：{e}")

        # 文件缺失：默认 adapter 要 FileNotFoundError；adapter 优先时不需要文件。
        H.expect_raises(
            FileNotFoundError,
            lambda: reconcile_statement(runs, root / "no-such.jsonl"),
            "A3 默认 adapter 缺失 statement 应 FileNotFoundError",
        )
        seen: list[Path] = []

        def custom(path: Path) -> list[dict[str, Any]]:
            seen.append(path)
            return [{"provider": "p1", "tokens": 10, "cost_usd": 0.5}]

        report = reconcile_statement(
            runs, root / "no-such-virtual.bin", adapter=custom, format="csv", now=T0, actor="cli"
        )
        H.check(
            seen == [root / "no-such-virtual.bin"],
            f"A3 自定义 adapter 应收到 statement Path（且无需文件存在）：{seen!r}",
        )
        H.check(report["reconciled"] is True, f"A3 adapter 优先于 format 且可对账：{report!r}")

        # 其余失败分支不得留下额外审计（上面成功的 adapter 调用会写 1 条 budget.reconcile）。
        audit = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(
            len(audit) == 1 and audit[0]["event"] == "budget.reconcile",
            f"A3 只有成功对账应写审计：{audit!r}",
        )
        H.check(
            not any(
                p.name in {"state.json", "events.jsonl"} and p.parent != runs / "run-A"
                for p in root.rglob("*")
            ),
            "A3 不应写 run/state/events",
        )


# --------------------------------------------------------------------------- #
# A4: reconcile 报告
# --------------------------------------------------------------------------- #
def _provider_map(report: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["provider"]: item for item in report["providers"]}


def _check_reconcile_report(report: Mapping[str, Any], runs: Path) -> None:
    H.check(
        set(report)
        >= {
            "schema_version",
            "generated_at",
            "statement_path",
            "providers",
            "ledger_only_providers",
            "statement_only_providers",
            "ledger_cost_unknown_records",
            "reconciled",
        },
        f"A4 对账报告缺字段：{sorted(report)}",
    )
    H.check(
        report["schema_version"] == "budget-reconcile/1",
        f"A4 schema_version 错误：{report['schema_version']!r}",
    )
    H.check(
        H.parse_iso(report["generated_at"]).utcoffset() == timedelta(0), "A4 generated_at 应 UTC"
    )
    H.check(
        str(report["generated_at"]).endswith("Z"),
        f"A4 generated_at 应为 UTC Z：{report['generated_at']!r}",
    )
    names = [item["provider"] for item in report["providers"]]
    H.check(names == sorted(names), f"A4 providers 应按 provider 排序：{names}")
    for item in report["providers"]:
        for key in (
            "provider",
            "ledger_tokens",
            "ledger_cost_usd",
            "statement_tokens",
            "statement_cost_usd",
            "token_delta",
            "cost_delta",
            "matched",
        ):
            H.check(key in item, f"A4 provider 项缺 {key}：{item!r}")
        H.check(
            item["token_delta"] == item["statement_tokens"] - item["ledger_tokens"],
            f"A4 token_delta 应为 statement-ledger：{item!r}",
        )
        H.check(
            abs(item["cost_delta"] - (item["statement_cost_usd"] - item["ledger_cost_usd"])) < 1e-9,
            f"A4 cost_delta 应为 statement-ledger：{item!r}",
        )
        H.check(isinstance(item["matched"], bool), "A4 matched 应为 bool")
    H.check(isinstance(report["reconciled"], bool), "A4 reconciled 应为 bool")
    H.check(
        isinstance(report["ledger_cost_unknown_records"], int),
        "A4 ledger_cost_unknown_records 应为 int",
    )


def _scenario_reconcile_report() -> None:
    with H.temp_work("se-verify-158i-reconcile-") as root:
        runs = root / "runs"
        runs.mkdir(parents=True)
        # ledger: p1 100/0.5；p2 50/None（cost 未知）；provider=None 10/0.1 → "unknown"。
        record_spend(
            runs, run_id="r", ticket_id="T", provider="p1", tokens=100, cost_usd=0.5, recorded_at=T0
        )
        record_spend(
            runs, run_id="r", ticket_id="T", provider="p2", tokens=50, cost_usd=None, recorded_at=T0
        )
        record_spend(
            runs, run_id="r", ticket_id="T", provider=None, tokens=10, cost_usd=0.1, recorded_at=T0
        )
        statement = H.write_text(
            root / "statement.jsonl",
            "\n".join(
                [
                    json.dumps({"provider": "p1", "tokens": 100, "cost_usd": 0.5}),
                    json.dumps({"provider": "p2", "tokens": 50, "cost_usd": 0.0}),
                ]
            )
            + "\n",
        )
        report = reconcile_statement(runs, statement, now=T0)
        _check_reconcile_report(report, runs)
        H.check(
            report["generated_at"] == "2026-06-01T00:00:00Z",
            f"A4 generated_at 应为 now：{report['generated_at']!r}",
        )
        H.check(
            report["statement_path"] == str(statement),
            f"A4 statement_path 应为 str(path)：{report['statement_path']!r}",
        )
        pm = _provider_map(report)
        H.check(
            set(pm) == {"p1", "p2", "unknown"}, f"A4 provider 集合应含 p1/p2/unknown：{set(pm)}"
        )
        H.check(pm["p1"]["matched"] is True, f"A4 p1 应 matched：{pm['p1']!r}")
        H.check(pm["p2"]["matched"] is False, f"A4 p2 cost None → 不应 matched：{pm['p2']!r}")
        H.check(
            pm["p2"]["ledger_cost_unknown_records"] == 1,
            f"A4 p2 ledger_cost_unknown_records 应为 1：{pm['p2']!r}",
        )
        H.check(
            pm["p2"]["ledger_cost_usd"] == 0.0 and pm["p2"]["token_delta"] == 0,
            "A4 p2 只加已知 cost（0.0）且 token delta=0",
        )
        H.check(
            pm["unknown"]["ledger_tokens"] == 10
            and abs(pm["unknown"]["ledger_cost_usd"] - 0.1) < 1e-9,
            f"A4 provider=None 应归 'unknown'：{pm['unknown']!r}",
        )
        H.check(
            pm["unknown"]["matched"] is False and pm["unknown"]["token_delta"] == -10,
            "A4 'unknown' 是 ledger-only，不 matched",
        )
        H.check(
            report["ledger_only_providers"] == ["unknown"],
            f"A4 ledger_only 应为 ['unknown']：{report['ledger_only_providers']!r}",
        )
        H.check(
            report["statement_only_providers"] == [],
            f"A4 statement_only 应为 []：{report['statement_only_providers']!r}",
        )
        H.check(
            report["ledger_cost_unknown_records"] == 1,
            f"A4 ledger_cost_unknown_records 应为 1：{report['ledger_cost_unknown_records']!r}",
        )
        H.check(
            report["reconciled"] is False, "A4 有 unknown cost / ledger_only 时 reconciled 应 False"
        )

        audit = H.read_jsonl(root / ".se" / "audit.jsonl")
        recs = [r for r in audit if r["event"] == "budget.reconcile"]
        H.check(len(recs) == 1, f"A4 对账应写一条 budget.reconcile 审计：{audit!r}")
        rec = recs[0]
        H.check(
            rec["actor"] == "cli" and rec.get("run_id") is None,
            f"A4 budget.reconcile actor/run_id 错误：{rec!r}",
        )
        d = rec["details"]
        H.check(d.get("reconciled") is False, f"A4 审计 details.reconciled 应 False：{d!r}")
        H.check(
            d.get("statement_path") == str(statement), f"A4 审计 details.statement_path 错误：{d!r}"
        )
        H.check(
            "providers" in d and len(d["providers"]) == len(report["providers"]),
            f"A4 审计 details 应含 provider 数：{d!r}",
        )

        # 完整匹配 + 容差 + provider 集合不一致。
        with H.temp_work("se-verify-158i-match-") as r2:
            rd = r2 / "runs"
            rd.mkdir(parents=True)
            record_spend(
                rd,
                run_id="r",
                ticket_id="T",
                provider="p1",
                tokens=100,
                cost_usd=0.5,
                recorded_at=T0,
            )
            record_spend(
                rd,
                run_id="r",
                ticket_id="T",
                provider="p2",
                tokens=50,
                cost_usd=0.25,
                recorded_at=T0,
            )
            match_path = H.write_text(
                r2 / "match.jsonl",
                json.dumps({"provider": "p2", "tokens": 50, "cost_usd": 0.25})
                + "\n"
                + json.dumps({"provider": "p1", "tokens": 100, "cost_usd": 0.5})
                + "\n",
            )
            rep = reconcile_statement(rd, match_path, now=T0)
            _check_reconcile_report(rep, rd)
            H.check(rep["reconciled"] is True, f"A4 全匹配应 reconciled=true：{rep!r}")
            H.check(
                [i["provider"] for i in rep["providers"]] == ["p1", "p2"], "A4 providers 应排序"
            )
            H.check(
                all(
                    i["matched"] and i["token_delta"] == 0 and i["cost_delta"] == 0
                    for i in rep["providers"]
                ),
                "A4 全匹配项 delta 应为 0",
            )
            H.check(
                rep["ledger_only_providers"] == [] and rep["statement_only_providers"] == [],
                "A4 全匹配应无 only 集合",
            )
            H.check(rep["ledger_cost_unknown_records"] == 0, "A4 全匹配置信 cost unknown 应为 0")

            # cost 容差：差 5e-10（<1e-9）仍 matched；差 1e-6 不 matched。
            near = H.write_text(
                r2 / "near.jsonl",
                "\n".join(
                    json.dumps(r)
                    for r in (
                        {"provider": "p1", "tokens": 100, "cost_usd": 0.5000000005},
                        {"provider": "p2", "tokens": 50, "cost_usd": 0.25},
                    )
                )
                + "\n",
            )
            rep_near = reconcile_statement(rd, near, now=T0)
            H.check(
                _provider_map(rep_near)["p1"]["matched"] is True and rep_near["reconciled"] is True,
                f"A4 cost 差 <1e-9 应 matched：{rep_near!r}",
            )
            off = H.write_text(
                r2 / "off.jsonl",
                "\n".join(
                    json.dumps(r)
                    for r in (
                        {"provider": "p1", "tokens": 100, "cost_usd": 0.500001},
                        {"provider": "p2", "tokens": 50, "cost_usd": 0.25},
                    )
                )
                + "\n",
            )
            rep_off = reconcile_statement(rd, off, now=T0)
            H.check(
                _provider_map(rep_off)["p1"]["matched"] is False and rep_off["reconciled"] is False,
                "A4 cost 差 1e-6 应不 matched",
            )
            H.check(
                abs(_provider_map(rep_off)["p1"]["cost_delta"] - 0.000001) < 1e-9,
                "A4 cost_delta 数值错误",
            )

            # token 不一致。
            tok = H.write_text(
                r2 / "tok.jsonl",
                "\n".join(
                    json.dumps(r)
                    for r in (
                        {"provider": "p1", "tokens": 101, "cost_usd": 0.5},
                        {"provider": "p2", "tokens": 50, "cost_usd": 0.25},
                    )
                )
                + "\n",
            )
            rep_tok = reconcile_statement(rd, tok, now=T0)
            p1 = _provider_map(rep_tok)["p1"]
            H.check(
                p1["token_delta"] == 1
                and p1["matched"] is False
                and rep_tok["reconciled"] is False,
                f"A4 token 不一致应不 matched：{p1!r}",
            )

            # provider 集合不一致：statement 缺 p2、多 p3。
            only = H.write_text(
                r2 / "only.jsonl",
                "\n".join(
                    json.dumps(r)
                    for r in (
                        {"provider": "p1", "tokens": 100, "cost_usd": 0.5},
                        {"provider": "p3", "tokens": 5, "cost_usd": 0.05},
                    )
                )
                + "\n",
            )
            rep_only = reconcile_statement(rd, only, now=T0)
            H.check(
                rep_only["ledger_only_providers"] == ["p2"]
                and rep_only["statement_only_providers"] == ["p3"],
                f"A4 only 集合错误：{rep_only!r}",
            )
            H.check(rep_only["reconciled"] is False, "A4 provider 集合不同应 reconciled=false")
            p3 = _provider_map(rep_only)["p3"]
            H.check(
                p3["ledger_tokens"] == 0 and p3["statement_tokens"] == 5 and p3["token_delta"] == 5,
                f"A4 statement-only provider 数值错误：{p3!r}",
            )
            H.check(
                _provider_map(rep_only)["p2"]["statement_tokens"] == 0
                and _provider_map(rep_only)["p2"]["token_delta"] == -50,
                "A4 ledger-only provider 数值错误",
            )

            # 多行同 provider 聚合；缺省 tokens/cost 为 0。
            dup = H.write_text(
                r2 / "dup.jsonl",
                "\n".join(
                    json.dumps(r)
                    for r in (
                        {"provider": "p1", "tokens": 60, "cost_usd": 0.3},
                        {"provider": "p1", "tokens": 40, "cost_usd": 0.2},
                        {"provider": "p2", "tokens": 50, "cost_usd": 0.25},
                    )
                )
                + "\n",
            )
            rep_dup = reconcile_statement(rd, dup, now=T0)
            H.check(
                rep_dup["reconciled"] is True, f"A4 同 provider 多行应聚合后 matched：{rep_dup!r}"
            )

        # 缺省字段 + adapter 自定义来源。
        with H.temp_work("se-verify-158i-defaults-") as r3:
            rd = r3 / "runs"
            rd.mkdir(parents=True)
            record_spend(
                rd,
                run_id="r",
                ticket_id="T",
                provider="p1",
                tokens=0,
                cost_usd=None,
                recorded_at=T0,
            )
            rep = reconcile_statement(
                rd,
                r3 / "virtual.any",
                adapter=lambda path: [{"provider": "p1"}],
                now=T0,
            )
            _check_reconcile_report(rep, rd)
            item = _provider_map(rep)["p1"]
            H.check(
                item["statement_tokens"] == 0
                and item["statement_cost_usd"] == 0.0
                and item["ledger_cost_unknown_records"] == 1,
                f"A4 缺省 tokens/cost 应默认 0 + unknown=1：{item!r}",
            )
            H.check(
                item["matched"] is False and rep["reconciled"] is False,
                "A4 ledger cost unknown 时不得 matched",
            )


# --------------------------------------------------------------------------- #
# A5: se budget reconcile CLI
# --------------------------------------------------------------------------- #
def _scenario_reconcile_cli() -> None:
    with H.temp_work("se-verify-158i-reccli-") as root:
        runs = root / "custom-runs"
        H.make_run(runs, "run-A")
        run_snap = H.snapshot_tree(runs / "run-A")
        record_spend(
            runs,
            run_id="run-A",
            ticket_id="T",
            provider="p1",
            tokens=100,
            cost_usd=0.5,
            recorded_at=T0,
        )
        record_spend(
            runs,
            run_id="run-A",
            ticket_id="T2",
            provider="p2",
            tokens=50,
            cost_usd=0.25,
            recorded_at=T0,
        )
        # 默认 runs_dir 来自 config.paths.runs_dir；budget 节不参与 reconcile。
        H.write_se_toml(
            root / "se.toml",
            budget={"enabled": True, "run_tokens": 100},
            paths={"runs_dir": "custom-runs"},
        )
        good = H.write_text(
            root / "statement.jsonl",
            json.dumps({"provider": "p1", "tokens": 100, "cost_usd": 0.5})
            + "\n"
            + json.dumps({"provider": "p2", "tokens": 50, "cost_usd": 0.25})
            + "\n",
        )
        res = H.run_cli(
            ["budget", "reconcile", "--statement", str(good), "--json"], cwd=root, timeout=120
        )
        H.check(res.returncode == 0, f"A5 reconciled=true 应 exit 0：{res.summary()}")
        H.assert_no_traceback(res, "budget reconcile --json")
        report = res.json()
        _check_reconcile_report(report, runs)
        H.check(report["reconciled"] is True, f"A5 全匹配 CLI 应输出 reconciled=true：{report!r}")
        H.check(report["statement_path"] == str(good), "A5 statement_path 错误")
        audit = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(
            [r["event"] for r in audit].count("budget.reconcile") == 1,
            f"A5 CLI reconcile 应写 budget.reconcile 审计：{audit!r}",
        )
        H.check(audit[-1]["actor"] == "cli", "A5 CLI reconcile 审计 actor 应为 cli")
        H.check(len(audit[-1]["details"]["providers"]) == 2, "A5 审计 details.providers 应 2 个")

        # reconciled=false → exit 1，仍输出报告。
        bad_stmt = H.write_text(
            root / "mismatch.jsonl",
            json.dumps({"provider": "p1", "tokens": 999, "cost_usd": 0.5})
            + "\n"
            + json.dumps({"provider": "p2", "tokens": 50, "cost_usd": 0.25})
            + "\n",
        )
        res_bad = H.run_cli(
            ["budget", "reconcile", "--statement", str(bad_stmt), "--json"], cwd=root, timeout=120
        )
        H.check(res_bad.returncode == 1, f"A5 reconciled=false 应 exit 1：{res_bad.summary()}")
        bad_report = res_bad.json()
        _check_reconcile_report(bad_report, runs)
        H.check(
            bad_report["reconciled"] is False
            and _provider_map(bad_report)["p1"]["token_delta"] == 899,
            f"A5 mismatch 报告错误：{bad_report!r}",
        )

        # 人类输出：含 reconciled / providers / delta；exit 1 仍打印。
        human_bad = H.run_cli(
            ["budget", "reconcile", "--statement", str(bad_stmt)], cwd=root, timeout=120
        )
        H.check(human_bad.returncode == 1, "A5 reconcile 人类输出 mismatch 应 exit 1")
        H.assert_no_traceback(human_bad, "budget reconcile human")
        H.check(
            "p1" in human_bad.stdout and "reconciled=false" in human_bad.stdout.lower(),
            f"A5 reconcile 人类输出应含 reconciled 状态：{human_bad.stdout!r}",
        )
        H.check("899" in human_bad.stdout, f"A5 reconcile 人类输出应含 delta：{human_bad.stdout!r}")

        # CSV + 扩展名推断；--format 强制；--runs-dir 覆盖。
        csv_path = H.write_text(
            root / "statement.csv", "provider,tokens,cost_usd\np2,50,0.25\np1,100,0.5\n"
        )
        res_csv = H.run_cli(
            ["budget", "reconcile", "--statement", str(csv_path), "--json"], cwd=root, timeout=120
        )
        H.check(
            res_csv.returncode == 0 and res_csv.json()["reconciled"] is True,
            f"A5 CSV 扩展名推断对账应成功：{res_csv.summary()}",
        )
        txt = H.write_text(
            root / "statement.txt", "provider,tokens,cost_usd\np2,50,0.25\np1,100,0.5\n"
        )
        res_fmt = H.run_cli(
            ["budget", "reconcile", "--statement", str(txt), "--format", "csv", "--json"],
            cwd=root,
            timeout=120,
        )
        H.check(
            res_fmt.returncode == 0 and res_fmt.json()["reconciled"] is True,
            f"A5 --format csv 应生效：{res_fmt.summary()}",
        )
        txt_jsonl = H.write_text(
            root / "statement-jsonl.txt",
            json.dumps({"provider": "p1", "tokens": 100, "cost_usd": 0.5})
            + "\n"
            + json.dumps({"provider": "p2", "tokens": 50, "cost_usd": 0.25})
            + "\n",
        )
        res_fmt2 = H.run_cli(
            ["budget", "reconcile", "--statement", str(txt_jsonl), "--format", "jsonl", "--json"],
            cwd=root,
            timeout=120,
        )
        H.check(
            res_fmt2.returncode == 0 and res_fmt2.json()["reconciled"] is True,
            f"A5 --format jsonl 应生效：{res_fmt2.summary()}",
        )

        other = root / "alt" / "runs"
        record_spend(
            other,
            run_id="o",
            ticket_id="T",
            provider="p1",
            tokens=100,
            cost_usd=0.5,
            recorded_at=T0,
        )
        other_stmt = H.write_text(
            root / "other.jsonl",
            json.dumps({"provider": "p1", "tokens": 100, "cost_usd": 0.5}) + "\n",
        )
        res_other = H.run_cli(
            [
                "budget",
                "reconcile",
                "--statement",
                str(other_stmt),
                "--runs-dir",
                str(other),
                "--json",
            ],
            cwd=root,
            timeout=120,
        )
        H.check(
            res_other.returncode == 0 and res_other.json()["reconciled"] is True,
            f"A5 reconcile --runs-dir 覆盖失效：{res_other.summary()}",
        )

        # --statement 缺失文件 / 非法 statement → stderr 单行中文、exit 1、无 traceback、不写新审计。
        audit_before = len(H.read_jsonl(root / ".se" / "audit.jsonl"))
        missing = H.run_cli(
            ["budget", "reconcile", "--statement", str(root / "no-such.jsonl"), "--json"],
            cwd=root,
            timeout=120,
        )
        H.assert_single_line_cn_error(missing, "A5 reconcile 缺失 statement")
        invalid = H.write_text(root / "broken.jsonl", '{"tokens": 1}\n')
        bad_res = H.run_cli(
            ["budget", "reconcile", "--statement", str(invalid), "--json"], cwd=root, timeout=120
        )
        H.assert_single_line_cn_error(bad_res, "A5 reconcile 非法 statement")
        H.check(
            "provider" in bad_res.stderr or "statement" in bad_res.stderr,
            f"A5 非法 statement 错误信息应可定位：{bad_res.stderr!r}",
        )
        H.check(
            len(H.read_jsonl(root / ".se" / "audit.jsonl")) == audit_before,
            "A5 非法/缺失 statement 不得追加审计",
        )
        H.check(
            bad_res.stdout.strip() == "",
            f"A5 非法 statement 不应输出报告到 stdout：{bad_res.stdout!r}",
        )

        # --statement 缺参 → argparse exit 2。
        noarg = H.run_cli(["budget", "reconcile"], cwd=root, timeout=120)
        H.check(
            noarg.returncode == 2,
            f"A5 reconcile 缺 --statement 应 argparse exit 2：{noarg.summary()}",
        )
        H.assert_no_traceback(noarg, "reconcile missing --statement")

        H.assert_snapshot_unchanged(
            run_snap, H.snapshot_tree(runs / "run-A"), "A5 reconcile 不得写 run/state/events"
        )
        H.check(
            not any(p.name == "audit.jsonl" for p in runs.rglob("*")), "A5 审计不得写 runs_dir 内"
        )


# --------------------------------------------------------------------------- #
# A5: help / 只读
# --------------------------------------------------------------------------- #
def _scenario_help_and_readonly() -> None:
    with H.temp_work("se-verify-158i-help-") as root:
        for args in (
            ["budget", "--help"],
            ["budget", "status", "--help"],
            ["budget", "ledger", "--help"],
            ["budget", "reconcile", "--help"],
        ):
            res = H.run_cli(args, cwd=root, timeout=60)
            H.check(res.returncode == 0, f"A5 {' '.join(args)} 应 exit 0：{res.summary()}")
            H.assert_no_traceback(res, f"A5 {' '.join(args)}")
            H.check(
                "usage" in res.stdout.lower(),
                f"A5 {' '.join(args)} 应打印 usage：{res.stdout[:200]!r}",
            )
        status_help = H.run_cli(["budget", "status", "--help"], cwd=root, timeout=60).stdout
        for opt in ("--run", "--json", "--runs-dir"):
            H.check(opt in status_help, f"A5 budget status --help 应含 {opt}：{status_help!r}")
        rec_help = H.run_cli(["budget", "reconcile", "--help"], cwd=root, timeout=60).stdout
        for opt in ("--statement", "--format", "--json", "--runs-dir"):
            H.check(opt in rec_help, f"A5 budget reconcile --help 应含 {opt}：{rec_help!r}")
        no_sub = H.run_cli(["budget"], cwd=root, timeout=60)
        H.check(
            no_sub.returncode == 2, f"A5 se budget 缺子命令应 argparse exit 2：{no_sub.summary()}"
        )
        H.assert_no_traceback(no_sub, "se budget no subcommand")

    # status/ledger 只读：不创建 .se/audit.jsonl、不改 run。
    with H.temp_work("se-verify-158i-readonly-") as root:
        runs = root / "runs"
        run_dir = H.make_run(runs, "r1")
        H.write_se_toml(root / "se.toml", paths={"runs_dir": str(runs)})
        snap = H.snapshot_tree(run_dir)
        for args in (
            ["budget", "status", "--json"],
            ["budget", "status"],
            ["budget", "ledger", "--json"],
            ["budget", "ledger"],
        ):
            res = H.run_cli(args, cwd=root, timeout=120)
            H.check(res.returncode == 0, f"A5 只读命令 {args!r} 应 exit 0：{res.summary()}")
            H.assert_no_traceback(res, f"A5 {args!r}")
        H.assert_snapshot_unchanged(
            snap, H.snapshot_tree(run_dir), "A5 status/ledger 不得写 run 目录"
        )
        H.check(not (root / ".se").exists(), "A5 status/ledger 只读，不应创建 .se")


SCENARIOS = [
    (
        "A1 se budget status（JSON==evaluate、--run、空账本、默认 runs-dir、人类）",
        _scenario_status_cli,
    ),
    ("A2 se budget ledger（JSON 数组、--run 过滤、缺失/未知 run、人类）", _scenario_ledger_cli),
    ("A3 导出 + jsonl/csv 适配器 + 非法行校验", _scenario_adapters),
    (
        "A3 文件级 statement 错误 → ValueError 行号/字段、不写审计、adapter 可插拔",
        _scenario_statement_errors,
    ),
    (
        "A4 reconcile 报告：聚合/delta/unknown cost/matched/only 集合/审计",
        _scenario_reconcile_report,
    ),
    (
        "A5 se budget reconcile CLI：exit 0/1、--format、--runs-dir、错误单行中文",
        _scenario_reconcile_cli,
    ),
    ("A5 budget help/子命令 help + status/ledger 只读", _scenario_help_and_readonly),
]


def main() -> int:
    return H.run_scenarios("#158i", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
