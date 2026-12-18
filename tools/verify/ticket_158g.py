#!/usr/bin/env python3
"""#158g 独立验收：预算策略、账本与评估（D-098）。

覆盖 BACKLOG 158g A1–A5：``[budget]`` 配置默认值/覆盖/严格校验；``BudgetPolicy``
与公开导出；``record_spend`` 账本事件/seq/校验/fsync/warn→exceeded 审计交叉
（含 ticket/role/global 与 cost）；``load_ledger``；``evaluate_budget`` 报告
（run/by_ticket/by_role/global、只 enabled 时 breaches、四 scope 判定）；
``render_budget_status``。
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import unittest.mock as mock
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import _governance_158_helper as H

T0 = H.utc(2026, 6, 1, 0, 0, 0)
TOKEN_FIELDS = ("run_tokens", "ticket_tokens", "role_tokens", "global_tokens")
USD_FIELDS = ("run_cost_usd", "ticket_cost_usd", "role_cost_usd", "global_cost_usd")


def _budget() -> Any:
    import se.budget as budget

    return budget


def _err(root: Path, name: str, body: str) -> Exception:
    from se.config import load_config

    safe = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in name)
    path = H.write_text(root / f"{safe}.toml", body)
    try:
        load_config(path)
    except (ValueError, TypeError) as exc:
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"A1 {name} 期望 ValueError/TypeError，实际 {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(f"A1 {name} 应被配置校验拒绝，却 load_config 成功：{body!r}")


def _scenario_defaults_exports_and_toml() -> None:
    budget = _budget()
    from se.config import load_config

    default = budget.BudgetPolicy()
    expected = {
        "enabled": False,
        "on_exceed": "pause",
        "warn_percent": 80,
        "run_tokens": 0,
        "run_cost_usd": 0.0,
        "ticket_tokens": 0,
        "ticket_cost_usd": 0.0,
        "role_tokens": 0,
        "role_cost_usd": 0.0,
        "global_tokens": 0,
        "global_cost_usd": 0.0,
    }
    H.check(dataclasses.is_dataclass(default), "A1 BudgetPolicy 应为 dataclass")
    for key, value in expected.items():
        actual = getattr(default, key, "<missing>")
        H.check(
            actual == value and type(actual) is type(value),
            f"A1 BudgetPolicy.{key} 默认应为 {value!r}，实际 {actual!r}",
        )
    try:
        setattr(default, "run_tokens", 9)  # type: ignore[misc]
    except (dataclasses.FrozenInstanceError, AttributeError):
        pass
    else:
        raise AssertionError("A1 BudgetPolicy 必须 frozen")

    for name, value in (
        ("BUDGET_STATUS_SCHEMA_VERSION", "budget-status/1"),
        ("SPEND_SCHEMA_VERSION", "budget-spend/1"),
    ):
        H.check(
            getattr(budget, name, None) == value,
            f"A2 {name} 应为 {value!r}，实际 {getattr(budget, name, None)!r}",
        )
    for name in (
        "BudgetPolicy",
        "record_spend",
        "load_ledger",
        "evaluate_budget",
        "render_budget_status",
        "ledger_path",
        "budget_dir",
        "BUDGET_STATUS_SCHEMA_VERSION",
        "SPEND_SCHEMA_VERSION",
    ):
        H.check(hasattr(budget, name), f"A2 se.budget 包根缺少 {name}")
        H.check(
            name in (getattr(budget, "__all__", ()) or ()), f"A2 se.budget.__all__ 应导出 {name}"
        )
    H.check(
        Path(budget.__file__).resolve().is_relative_to((H.REPO / "src").resolve()),
        "A2 se.budget 应来自当前 worktree",
    )

    with H.temp_work("se-verify-158g-defaults-") as root:
        loaded = load_config(root / "missing.toml")
        H.check(
            loaded.budget == default,
            f"A1 load_config(missing).budget 应等于 BudgetPolicy()：{loaded.budget!r}",
        )
        H.check(
            isinstance(loaded.budget, budget.BudgetPolicy),
            "A1 config.budget 应为 BudgetPolicy 实例",
        )

        # 路径：budget_dir / ledger_path（不创建目录）。
        runs_dir = root / "runs"
        expected_dir = root.resolve() / ".se" / "budget"
        H.check(
            budget.budget_dir(runs_dir) == expected_dir,
            f"A2 budget_dir 应为 {expected_dir}，实际 {budget.budget_dir(runs_dir)}",
        )
        H.check(
            budget.ledger_path(runs_dir) == expected_dir / "ledger.jsonl",
            f"A2 ledger_path 应为 <ops_dir>/budget/ledger.jsonl，实际 {budget.ledger_path(runs_dir)}",
        )
        H.check(not (root / ".se").exists(), "A2 budget_dir/ledger_path 不应创建目录")

        # 全字段覆盖；USD 接受 int 并归一为 float。
        toml = H.write_text(
            root / "budget.toml",
            "\n".join(
                [
                    "[budget]",
                    "enabled = true",
                    'on_exceed = "reject"',
                    "warn_percent = 90",
                    "run_tokens = 1000",
                    "run_cost_usd = 1.5",
                    "ticket_tokens = 100",
                    "ticket_cost_usd = 0.5",
                    "role_tokens = 200",
                    "role_cost_usd = 0.25",
                    "global_tokens = 5000",
                    "global_cost_usd = 10",
                    "",
                ]
            ),
        )
        loaded = load_config(toml)
        want = budget.BudgetPolicy(
            enabled=True,
            on_exceed="reject",
            warn_percent=90,
            run_tokens=1000,
            run_cost_usd=1.5,
            ticket_tokens=100,
            ticket_cost_usd=0.5,
            role_tokens=200,
            role_cost_usd=0.25,
            global_tokens=5000,
            global_cost_usd=10.0,
        )
        H.check(loaded.budget == want, f"A1 se.toml [budget] 覆盖结果不符：{loaded.budget!r}")
        H.check(type(loaded.budget.global_cost_usd) is float, "A1 USD 整数配置应归一为 float 快照")
        # 0 值允许；warn_percent 1..100 边界；on_exceed 三态合法。
        for on_exceed in ("warn", "pause", "reject"):
            for warn in (1, 100):
                path = H.write_text(
                    root / f"ok-{on_exceed}-{warn}.toml",
                    f'[budget]\non_exceed = "{on_exceed}"\nwarn_percent = {warn}\n'
                    + "\n".join(f"{key} = 0" for key in (*TOKEN_FIELDS, *USD_FIELDS))
                    + "\n",
                )
                got = load_config(path).budget
                H.check(
                    got.on_exceed == on_exceed and got.warn_percent == warn,
                    f"A1 合法边界 on_exceed={on_exceed}/warn_percent={warn} 被误拒",
                )


def _scenario_config_validation() -> None:
    with H.temp_work("se-verify-158g-cfg-") as root:
        # enabled 只收 bool。
        for raw in ("1", "0", '"true"', '"false"'):
            exc = _err(root, f"enabled-{raw[:2]}", f"[budget]\nenabled = {raw}\n")
            H.check(
                "budget.enabled" in str(exc), f"A1 enabled={raw} 错误应含 budget.enabled：{exc}"
            )
        # on_exceed 枚举。
        for raw in ('"block"', '""', "1", "true"):
            exc = _err(root, f"onexceed-{raw[:3]}", f"[budget]\non_exceed = {raw}\n")
            H.check(
                "budget.on_exceed" in str(exc),
                f"A1 on_exceed={raw} 错误应含 budget.on_exceed：{exc}",
            )
        # warn_percent 1..100 int。
        for raw in ("0", "101", "-5", "80.5", '"80"', "true"):
            exc = _err(root, f"warn-{raw[:3]}", f"[budget]\nwarn_percent = {raw}\n")
            H.check(
                "budget.warn_percent" in str(exc),
                f"A1 warn_percent={raw} 错误应含 budget.warn_percent：{exc}",
            )
        # tokens 非负 int。
        for key in TOKEN_FIELDS:
            for label, raw in (("neg", "-1"), ("str", '"10"'), ("bool", "true"), ("float", "1.5")):
                exc = _err(root, f"{key}-{label}", f"[budget]\n{key} = {raw}\n")
                H.check(f"budget.{key}" in str(exc), f"A1 {key}={raw} 错误应含 budget.{key}：{exc}")
        # USD 非负有限 number；bool 拒绝。
        for key in USD_FIELDS:
            for label, raw in (
                ("neg", "-0.5"),
                ("nan", "nan"),
                ("inf", "inf"),
                ("neginf", "-inf"),
                ("str", '"1.5"'),
                ("bool", "true"),
            ):
                exc = _err(root, f"{key}-{label}", f"[budget]\n{key} = {raw}\n")
                H.check(f"budget.{key}" in str(exc), f"A1 {key}={raw} 错误应含 budget.{key}：{exc}")
        # 未知键 → 含 budget.<key>。
        exc = _err(root, "unknown", "[budget]\nno_such_key = 1\n")
        H.check(
            "budget.no_such_key" in str(exc), f"A1 未知 budget 键错误应含 budget.no_such_key：{exc}"
        )
        # 既有配置校验不回归。
        for label, body, typename in (
            ("run-zero", "[run]\nmax_concurrency = 0\n", "ValueError"),
            ("run-bool", "[run]\nattempt_limit = true\n", "TypeError"),
            ("ui-host", '[ui]\nhost = "0.0.0.0"\n', "ValueError"),
        ):
            err = _err(root, label, body)
            H.check(
                err.__class__.__name__ == typename,
                f"A1 既有校验 {label} 期望 {typename}，实际 {type(err).__name__}: {err}",
            )
        # 合法 0/0.0 与 int USD。
        from se.config import load_config

        ok = H.write_text(
            root / "ok.toml", "[budget]\nrun_tokens = 0\nrun_cost_usd = 0\nticket_cost_usd = 2\n"
        )
        got = load_config(ok).budget
        H.check(
            got.run_tokens == 0 and got.run_cost_usd == 0.0 and got.ticket_cost_usd == 2.0,
            f"A1 合法 0/int USD 配置被误拒：{got!r}",
        )


def _record(root: Path, runs_dir: Path, **kwargs: Any) -> dict[str, Any]:
    budget = _budget()
    return budget.record_spend(runs_dir, **kwargs)


def _audit(root: Path) -> list[dict[str, Any]]:
    return H.read_jsonl(root / ".se" / "audit.jsonl")


def _ledger(root: Path) -> list[dict[str, Any]]:
    return H.read_jsonl(root / ".se" / "budget" / "ledger.jsonl")


def _scenario_record_spend_basic() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-record-") as root:
        runs_dir = root / "runs"
        run_dir = H.make_run(runs_dir, "run-1")
        run_snap = H.snapshot_tree(run_dir)
        rec = budget.record_spend(
            runs_dir,
            run_id="run-1",
            ticket_id="T1",
            task_id="T1-a1-N_code",
            role="coder",
            tokens=120,
            cost_usd=0.0123,
            provider="fake-provider",
            model="fake-model",
            recorded_at="2026-06-01T10:00:00+08:00",
        )
        path = budget.ledger_path(runs_dir)
        H.check(
            path == root.resolve() / ".se" / "budget" / "ledger.jsonl",
            "A2 账本位置应为 .se/budget/ledger.jsonl",
        )
        H.check(path.is_file(), f"A3 record_spend 应创建账本：{path}")
        H.check(path.read_bytes().decode("utf-8").endswith("\n"), "A3 账本行应以换行结尾")
        H.check(
            set(rec)
            == {
                "schema_version",
                "seq",
                "recorded_at",
                "run_id",
                "ticket_id",
                "task_id",
                "role",
                "tokens",
                "cost_usd",
                "provider",
                "model",
            },
            f"A3 账本事件字段集不符：{sorted(rec)}",
        )
        H.check(
            rec["schema_version"] == "budget-spend/1",
            f"A3 schema_version 应为 budget-spend/1：{rec['schema_version']!r}",
        )
        H.check(rec["seq"] == 1, f"A3 首条 seq 应为 1：{rec['seq']!r}")
        H.check(
            rec["recorded_at"] == "2026-06-01T02:00:00Z",
            f"A3 recorded_at 应归一 UTC Z：{rec['recorded_at']!r}",
        )
        H.check(
            rec["run_id"] == "run-1"
            and rec["ticket_id"] == "T1"
            and rec["task_id"] == "T1-a1-N_code"
            and rec["role"] == "coder",
            f"A3 事件字段回显错误：{rec!r}",
        )
        H.check(
            rec["tokens"] == 120 and rec["cost_usd"] == 0.0123,
            f"A3 tokens/cost_usd 回显错误：{rec!r}",
        )
        H.check(
            rec["provider"] == "fake-provider" and rec["model"] == "fake-model",
            "A3 provider/model 回显错误",
        )
        H.check(_ledger(root) == [rec], "A3 账本文件内容应与返回记录一致")
        H.assert_snapshot_unchanged(
            run_snap, H.snapshot_tree(run_dir), "A3 record_spend 不得写 run 目录"
        )
        H.check(
            not any(p.name == "ledger.jsonl" for p in runs_dir.rglob("*")),
            "A2 账本不得写 runs_dir 内",
        )
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A3 policy=None 时不应写预算告警审计")

        # 追加 + fsync + 缺省字段 + naive datetime recorded_at。
        raw_before = path.read_bytes()
        fsync_calls: list[int] = []
        real_fsync = os.fsync

        def spy(fd: int) -> None:
            fsync_calls.append(fd)
            real_fsync(fd)

        with mock.patch("os.fsync", side_effect=spy):
            rec2 = budget.record_spend(
                runs_dir,
                run_id="run-2",
                ticket_id="T2",
                recorded_at=datetime(2026, 6, 1, 3, 0, 0),
            )
        H.check(path.read_bytes().startswith(raw_before), "A3 账本必须只追加")
        H.check(len(fsync_calls) >= 1, "A3 record_spend 必须 fsync 账本")
        H.check(rec2["seq"] == 2, f"A3 第二条 seq 应为 2：{rec2['seq']!r}")
        H.check(rec2["recorded_at"] == "2026-06-01T03:00:00Z", "A3 naive recorded_at 应视为 UTC")
        H.check(
            rec2["tokens"] == 0 and rec2["cost_usd"] is None, "A3 tokens 缺省 0、cost_usd 缺省 None"
        )
        H.check(
            rec2["task_id"] is None
            and rec2["role"] is None
            and rec2["provider"] is None
            and rec2["model"] is None,
            "A3 可选字段缺省应为 None",
        )
        H.check(len(_ledger(root)) == 2, "A3 两次 record 后应两行")
        # recorded_at=None → 当前 UTC 时间附近。
        near = datetime.now(timezone.utc)
        rec3 = budget.record_spend(runs_dir, run_id="run-1", ticket_id="T1", tokens=0, cost_usd=0.0)
        delta = abs((H.parse_iso(rec3["recorded_at"]) - near).total_seconds())
        H.check(delta < 120, f"A3 recorded_at=None 应为当前 UTC：delta={delta}s")
        H.assert_snapshot_unchanged(
            run_snap, H.snapshot_tree(run_dir), "A3 多次 record_spend 后 run 目录仍不得被写"
        )


def _scenario_record_spend_validation() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-recvalid-") as root:
        runs_dir = root / "runs"
        base = {"run_id": "r", "ticket_id": "T"}
        cases: list[tuple[str, dict[str, Any], tuple[type[BaseException], ...]]] = []
        for key in ("run_id", "ticket_id"):
            for bad in ("", "   ", None, 5):
                cases.append((f"{key}={bad!r}", {**base, key: bad}, (ValueError, TypeError)))
        for key in ("task_id", "role", "provider", "model"):
            for bad in ("", "   ", 5):
                cases.append((f"{key}={bad!r}", {**base, key: bad}, (ValueError, TypeError)))
        for bad in (-1, 1.5, True, "10", None):
            cases.append((f"tokens={bad!r}", {**base, "tokens": bad}, (ValueError, TypeError)))
        for bad in (-0.1, True, "0.1", float("nan"), float("inf"), float("-inf")):
            cases.append((f"cost_usd={bad!r}", {**base, "cost_usd": bad}, (ValueError, TypeError)))
        for label, kwargs, exc_types in cases:
            H.expect_raises(
                exc_types,
                lambda kwargs=kwargs: budget.record_spend(runs_dir, **kwargs),
                f"A3 record_spend 非法 {label} 应抛 ValueError/TypeError",
            )
        for bad_time, exc_types in (
            ("not-a-date", (ValueError,)),
            ("", (ValueError,)),
            (123, (TypeError,)),
        ):
            H.expect_raises(
                exc_types,
                lambda bad_time=bad_time: budget.record_spend(
                    runs_dir, run_id="r", ticket_id="T", recorded_at=bad_time
                ),
                f"A3 非法 recorded_at {bad_time!r} 应被拒绝",
            )
        H.check(not budget.ledger_path(runs_dir).exists(), "A3 全部校验失败不应写账本")
        H.check(not (root / ".se").exists(), "A3 校验失败不应创建 .se")

        # 合法边界：tokens=0、cost_usd=None/0/int、空字符串以外。
        a = budget.record_spend(runs_dir, run_id="r", ticket_id="T", tokens=0, cost_usd=0)
        H.check(
            a["tokens"] == 0 and a["cost_usd"] == 0.0 and isinstance(a["cost_usd"], float),
            f"A3 cost_usd 整数 0 应归一 float：{a!r}",
        )
        b = budget.record_spend(runs_dir, run_id="r", ticket_id="T", cost_usd=None)
        H.check(b["cost_usd"] is None, "A3 cost_usd=None 应保留 None")
        c = budget.record_spend(runs_dir, run_id="r", ticket_id="T", cost_usd=2)
        H.check(c["cost_usd"] == 2.0, "A3 cost_usd int 2 应归一 2.0")
        H.check(len(budget.load_ledger(runs_dir)) == 3, "A3 合法 3 条应可读")


def _valid_row(seq: int, **overrides: Any) -> dict[str, Any]:
    row = {
        "schema_version": "budget-spend/1",
        "seq": seq,
        "recorded_at": "2026-01-01T00:00:00Z",
        "run_id": "r",
        "ticket_id": "T",
        "task_id": None,
        "role": None,
        "tokens": 1,
        "cost_usd": None,
        "provider": None,
        "model": None,
    }
    row.update(overrides)
    return row


def _scenario_seq_bad_lines_and_load() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-seq-") as root:
        runs_dir = root / "runs"
        H.check(budget.load_ledger(runs_dir) == [], "A3 缺失账本 load_ledger 应返回 []")
        H.check(not (root / ".se").exists(), "A3 load_ledger 不应创建目录")
        path = budget.ledger_path(runs_dir)
        path.parent.mkdir(parents=True)
        rows = [
            json.dumps(_valid_row(3, run_id="run-a", ticket_id="T1", tokens=30)),
            "not json at all",
            json.dumps(
                {"schema_version": "budget-spend/1", "seq": 50}
            ),  # 缺 run_id/ticket_id/tokens → 坏行
            json.dumps({"seq": "60", "run_id": "r", "ticket_id": "T", "tokens": 1}),
            json.dumps(_valid_row(2, run_id="run-a", ticket_id="T1", tokens=2)),
            json.dumps(
                {**_valid_row(9, run_id="run-a", ticket_id="T1"), "tokens": -5}
            ),  # 负 tokens → 坏行
            json.dumps(
                {**_valid_row(8, run_id="run-a", ticket_id="T1"), "cost_usd": "bad"}
            ),  # 坏 cost → 坏行
            json.dumps(_valid_row(5, run_id="run-b", ticket_id="T2", tokens=5, cost_usd=0.5)),
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        before = H.snapshot_tree(root)
        loaded = budget.load_ledger(runs_dir)
        H.assert_snapshot_unchanged(before, H.snapshot_tree(root), "A3 load_ledger 必须只读")
        H.check(
            [r["seq"] for r in loaded] == [2, 3, 5],
            f"A3 load_ledger 应只返回合法行且按 seq 升序：{[r.get('seq') for r in loaded]!r}",
        )
        H.check(
            [r["run_id"] for r in loaded] == ["run-a", "run-a", "run-b"], "A3 load_ledger 内容异常"
        )
        original = path.read_bytes()
        rec = budget.record_spend(
            runs_dir, run_id="run-c", ticket_id="T3", tokens=7, recorded_at="2026-06-01T00:00:00Z"
        )
        H.check(
            rec["seq"] == 6,
            f"A3 seq 应为现有合法最大 5 + 1 = 6（坏行/缺字段行跳过），实际 {rec['seq']}",
        )
        H.check(path.read_bytes().startswith(original), "A3 追加不得改写已有坏行/合法行")
        H.check(
            [r["seq"] for r in budget.load_ledger(runs_dir)] == [2, 3, 5, 6],
            "A3 追加后 load_ledger 应为 2,3,5,6",
        )
        H.check(budget.load_ledger(runs_dir)[-1]["ticket_id"] == "T3", "A3 追加记录字段异常")
        # 空文件/仅坏行 → 下一条从 1 开始。
        with H.temp_work("se-verify-158g-seq2-") as r2:
            rd2 = r2 / "runs"
            p2 = budget.ledger_path(rd2)
            p2.parent.mkdir(parents=True)
            p2.write_text('garbage\n{"seq": 99}\n', encoding="utf-8")
            r = budget.record_spend(rd2, run_id="x", ticket_id="y")
            H.check(r["seq"] == 1, f"A3 全为坏行时 seq 应从 1 开始，实际 {r['seq']}")
            H.check(
                len(budget.load_ledger(rd2)) == 1, "A3 仅坏行 + 新记录时 load_ledger 应返回 1 条"
            )


def _scenario_warn_exceeded_run_tokens() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-audit-run-") as root:
        runs_dir = root / "runs"
        run_dir = H.make_run(runs_dir, "r-1")
        snap = H.snapshot_tree(run_dir)
        policy = budget.BudgetPolicy(enabled=True, run_tokens=100, warn_percent=80)

        def record(tokens: int) -> dict[str, Any]:
            return budget.record_spend(
                runs_dir,
                run_id="r-1",
                ticket_id="T1",
                role="coder",
                tokens=tokens,
                cost_usd=None,
                recorded_at=T0,
                policy=policy,
            )

        record(50)
        H.check(_audit(root) == [], "A3 50/100 未进 warn 带，不应写预算审计")
        record(30)  # 80 → warn 边界
        audits = _audit(root)
        warns = [r for r in audits if r["event"] == "budget.warn"]
        H.check(len(warns) == 1, f"A3 首次进入 warn 带应写一条 budget.warn：{audits!r}")
        w = warns[0]
        H.check(w["schema_version"] == "ops-audit/1", "A3 预算审计应经 se.ops.append_audit")
        H.check(w["run_id"] == "r-1", "A3 budget.warn run_id 应为 r-1")
        H.check(
            isinstance(w.get("actor"), str) and w["actor"].strip(), "A3 budget.warn 应有非空 actor"
        )
        d = w["details"]
        for key in ("scope", "key", "metric", "limit", "spent", "ratio"):
            H.check(key in d, f"A3 budget.warn details 缺 {key}：{d!r}")
        H.check(
            d["scope"] == "run" and d["key"] is None and d["metric"] == "tokens",
            f"A3 budget.warn scope/key/metric 错误：{d!r}",
        )
        H.check(d["limit"] == 100 and d["spent"] == 80, f"A3 budget.warn limit/spent 错误：{d!r}")
        H.check(
            math.isclose(d["ratio"], 0.8, rel_tol=1e-9),
            f"A3 budget.warn ratio 应 0.8：{d['ratio']!r}",
        )
        H.check(
            d.get("state") == "warn", f"A3 budget.warn details.state 应为 warn：{d.get('state')!r}"
        )
        H.check(
            not any(r["event"] == "budget.exceeded" for r in audits), "A3 warn 边界不应算 exceeded"
        )

        record(10)  # 90 → 仍在 warn，不重复
        H.check(len(_audit(root)) == 1, f"A3 同态 warn 不得重复告警：{_audit(root)!r}")
        record(20)  # 110 → exceeded
        audits = _audit(root)
        exceeded = [r for r in audits if r["event"] == "budget.exceeded"]
        H.check(len(exceeded) == 1, f"A3 首次超过 limit 应写一条 budget.exceeded：{audits!r}")
        e = exceeded[0]
        ed = e["details"]
        H.check(
            ed["scope"] == "run" and ed["key"] is None and ed["metric"] == "tokens",
            f"A3 exceeded scope/key/metric 错误：{ed!r}",
        )
        H.check(
            ed["limit"] == 100
            and ed["spent"] == 110
            and math.isclose(ed["ratio"], 1.1, rel_tol=1e-9),
            f"A3 exceeded 数值错误：{ed!r}",
        )
        H.check(ed.get("state") == "exceeded", "A3 budget.exceeded details.state 应为 exceeded")
        H.check(len(audits) == 2, f"A3 应恰有 warn + exceeded 两条预算审计：{audits!r}")
        record(10)  # 120 → 已 exceeded，不重复
        H.check(len(_audit(root)) == 2, f"A3 已 exceeded 同态不得重复告警：{_audit(root)!r}")

        # evaluate 确认 exceeded=true。
        status = budget.evaluate_budget(runs_dir, policy=policy, run_id="r-1", now=T0)
        H.check(status["exceeded"] is True, "A3 超限后 evaluate_budget.exceeded 应 True")
        H.check(
            any(
                b["scope"] == "run" and b["metric"] == "tokens" and b["state"] == "exceeded"
                for b in status["breaches"]
            ),
            f"A3 breaches 应含 run tokens exceeded：{status['breaches']!r}",
        )
        H.assert_snapshot_unchanged(snap, H.snapshot_tree(run_dir), "A3 告警审计不得写 run 目录")

        # policy enabled=false 或 None：比较前后不算告警、不写审计。
        with H.temp_work("se-verify-158g-audit-off-") as r2:
            rd = r2 / "runs"
            off = budget.BudgetPolicy(enabled=False, run_tokens=10)
            budget.record_spend(
                rd, run_id="r", ticket_id="T", tokens=100, policy=off, recorded_at=T0
            )
            budget.record_spend(
                rd, run_id="r", ticket_id="T", tokens=100, policy=None, recorded_at=T0
            )
            H.check(
                not (r2 / ".se" / "audit.jsonl").exists(),
                "A3 enabled=false / policy=None 不应写预算审计",
            )


def _scenario_warn_exceeded_scopes_and_cost() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-audit-scopes-") as root:
        runs_dir = root / "runs"
        policy = budget.BudgetPolicy(
            enabled=True, ticket_tokens=100, role_tokens=100, global_tokens=100, warn_percent=80
        )
        budget.record_spend(
            runs_dir,
            run_id="r-1",
            ticket_id="T1",
            role="coder",
            tokens=85,
            recorded_at=T0,
            policy=policy,
        )
        audits = _audit(root)
        warns = [
            (r["details"]["scope"], r["details"]["key"])
            for r in audits
            if r["event"] == "budget.warn"
        ]
        H.check(
            set(warns) == {("ticket", "T1"), ("role", "coder"), ("global", None)},
            f"A3 首次进入 warn 带应覆盖 ticket/role/global 三个 scope：{warns!r}（audits={audits!r}）",
        )
        H.check(len(audits) == 3, f"A3 85 tokens 应产生 3 条 warn 审计：{audits!r}")
        for r in audits:
            H.check(
                r["details"]["metric"] == "tokens"
                and r["details"]["limit"] == 100
                and r["details"]["spent"] == 85,
                f"A3 scope warn 数值错误：{r['details']!r}",
            )
            H.check(
                math.isclose(r["details"]["ratio"], 0.85, rel_tol=1e-9),
                "A3 scope warn ratio 应为 0.85",
            )
        budget.record_spend(
            runs_dir,
            run_id="r-1",
            ticket_id="T1",
            role="coder",
            tokens=20,
            recorded_at=T0,
            policy=policy,
        )
        audits = _audit(root)
        exceeded = [
            (r["details"]["scope"], r["details"]["key"])
            for r in audits
            if r["event"] == "budget.exceeded"
        ]
        H.check(
            set(exceeded) == {("ticket", "T1"), ("role", "coder"), ("global", None)},
            f"A3 首次越过 limit 应覆盖 ticket/role/global：{exceeded!r}",
        )
        H.check(len(audits) == 6, f"A3 应恰有 3 warn + 3 exceeded：{len(audits)}")
        for r in audits:
            if r["event"] == "budget.exceeded":
                H.check(
                    r["details"]["spent"] == 105 and r["details"]["limit"] == 100,
                    "A3 exceeded spent/limit 错误",
                )
                H.check(
                    math.isclose(r["details"]["ratio"], 1.05, rel_tol=1e-9),
                    "A3 exceeded ratio 应为 1.05",
                )
        budget.record_spend(
            runs_dir,
            run_id="r-1",
            ticket_id="T1",
            role="coder",
            tokens=5,
            recorded_at=T0,
            policy=policy,
        )
        H.check(len(_audit(root)) == 6, "A3 已 exceeded 同态不得重复告警")

    # cost 口径：只累加已知值；warn→exceeded 与 tokens 独立。
    with H.temp_work("se-verify-158g-audit-cost-") as root:
        runs_dir = root / "runs"
        policy = budget.BudgetPolicy(enabled=True, run_cost_usd=1.0, warn_percent=80)
        budget.record_spend(
            runs_dir,
            run_id="r",
            ticket_id="T",
            tokens=0,
            cost_usd=0.4,
            recorded_at=T0,
            policy=policy,
        )
        H.check(_audit(root) == [], "A3 cost 0.4/1.0 未进 warn 带不应审计")
        budget.record_spend(
            runs_dir,
            run_id="r",
            ticket_id="T",
            tokens=0,
            cost_usd=None,
            recorded_at=T0,
            policy=policy,
        )
        H.check(_audit(root) == [], "A3 cost_usd=None 不得被当作 0 触发告警")
        budget.record_spend(
            runs_dir,
            run_id="r",
            ticket_id="T",
            tokens=0,
            cost_usd=0.4,
            recorded_at=T0,
            policy=policy,
        )
        audits = _audit(root)
        H.check(
            len(audits) == 1 and audits[0]["event"] == "budget.warn",
            f"A3 cost 0.8 应 warn：{audits!r}",
        )
        d = audits[0]["details"]
        H.check(
            d["metric"] == "cost_usd"
            and d["scope"] == "run"
            and d["limit"] == 1.0
            and math.isclose(d["spent"], 0.8),
            f"A3 cost warn 数值错误：{d!r}",
        )
        budget.record_spend(
            runs_dir,
            run_id="r",
            ticket_id="T",
            tokens=0,
            cost_usd=0.2,
            recorded_at=T0,
            policy=policy,
        )
        audits = _audit(root)
        H.check(
            [r["event"] for r in audits] == ["budget.warn", "budget.exceeded"],
            f"A3 cost 1.0 应 exceeded：{audits!r}",
        )
        H.check(
            math.isclose(audits[1]["details"]["spent"], 1.0)
            and audits[1]["details"]["metric"] == "cost_usd",
            "A3 cost exceeded 数值错误",
        )
        budget.record_spend(
            runs_dir,
            run_id="r",
            ticket_id="T",
            tokens=0,
            cost_usd=0.5,
            recorded_at=T0,
            policy=policy,
        )
        H.check(len(_audit(root)) == 2, "A3 cost 已 exceeded 同态不得重复告警")
        # evaluate 的 cost 只加已知值。
        status = budget.evaluate_budget(runs_dir, policy=policy, run_id="r", now=T0)
        H.check(
            math.isclose(status["run"]["cost_usd"], 1.5),
            f"A3 evaluate cost 应为已知值之和 1.5：{status['run']['cost_usd']!r}",
        )
        H.check(
            status["run"]["records"] == 5,
            f"A3 records 应计全部 5 条（含 cost None）：{status['run']['records']!r}",
        )


def _scenario_evaluate_report() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-eval-") as root:
        runs_dir = root / "runs"
        # 空账本：合法零值、默认 policy、只读。
        empty = budget.evaluate_budget(runs_dir, now=T0)
        H.check(
            set(empty)
            == {
                "schema_version",
                "generated_at",
                "enabled",
                "policy",
                "run",
                "by_ticket",
                "by_role",
                "global",
                "breaches",
                "exceeded",
            },
            f"A4 报告顶层字段集不符：{sorted(empty)}",
        )
        H.check(
            empty["schema_version"] == "budget-status/1", "A4 schema_version 应为 budget-status/1"
        )
        H.check(
            empty["generated_at"] == "2026-06-01T00:00:00Z", "A4 generated_at 应为 now 的 UTC Z"
        )
        H.check(empty["enabled"] is False, "A4 默认 enabled 应为 False")
        H.check(
            empty["policy"] == dataclasses.asdict(budget.BudgetPolicy()),
            "A4 默认 policy 应为全部字段的默认值",
        )
        H.check(
            empty["run"] is None and empty["by_ticket"] == {} and empty["by_role"] == {},
            "A4 无 run_id 时 run=None / by_ticket={} / by_role={}",
        )
        H.check(
            empty["global"] == {"tokens": 0, "cost_usd": 0.0, "runs": 0, "records": 0},
            f"A4 空账本 global 应为零值：{empty['global']!r}",
        )
        H.check(
            empty["breaches"] == [] and empty["exceeded"] is False,
            "A4 空账本 breaches=[]/exceeded=false",
        )
        H.check(not (root / ".se").exists(), "A4 evaluate_budget 只读，不得建账本目录")
        # now 形式：naive / 偏移 ISO。
        H.check(
            budget.evaluate_budget(runs_dir, now=datetime(2026, 6, 1))["generated_at"]
            == "2026-06-01T00:00:00Z",
            "A4 naive now 应视为 UTC",
        )
        H.check(
            budget.evaluate_budget(runs_dir, now="2026-06-01T08:00:00+08:00")["generated_at"]
            == "2026-06-01T00:00:00Z",
            "A4 偏移 now 应转 UTC",
        )

        # 账本：run-A 3 条（T1 coder x2 + T2 tester x1），run-B 1 条。
        budget.record_spend(
            runs_dir,
            run_id="run-A",
            ticket_id="T1",
            role="coder",
            tokens=100,
            cost_usd=0.5,
            recorded_at=T0,
        )
        budget.record_spend(
            runs_dir,
            run_id="run-A",
            ticket_id="T1",
            role="coder",
            tokens=50,
            cost_usd=None,
            recorded_at=T0,
        )
        budget.record_spend(
            runs_dir,
            run_id="run-A",
            ticket_id="T2",
            role="tester",
            tokens=20,
            cost_usd=0.25,
            recorded_at=T0,
        )
        budget.record_spend(
            runs_dir,
            run_id="run-B",
            ticket_id="T1",
            role="coder",
            tokens=200,
            cost_usd=1.0,
            recorded_at=T0,
        )
        status = budget.evaluate_budget(runs_dir, now=T0)
        H.check(
            status["run"] is None and status["by_ticket"] == {} and status["by_role"] == {},
            "A4 无 run_id 时三 scope 为 None/{}",
        )
        H.check(
            status["global"] == {"tokens": 370, "cost_usd": 1.75, "runs": 2, "records": 4},
            f"A4 global 统计错误：{status['global']!r}",
        )
        H.check(
            status["breaches"] == [] and status["exceeded"] is False,
            "A4 policy=None 默认 disabled → breaches=[]/exceeded=false",
        )

        scoped = budget.evaluate_budget(runs_dir, run_id="run-A", now=T0)
        H.check(
            scoped["run"] == {"run_id": "run-A", "tokens": 170, "cost_usd": 0.75, "records": 3},
            f"A4 run 汇总错误：{scoped['run']!r}",
        )
        H.check(
            set(scoped["by_ticket"]) == {"T1", "T2"},
            f"A4 by_ticket keys 错误：{scoped['by_ticket']!r}",
        )
        H.check(
            scoped["by_ticket"]["T1"]
            == {"tokens": 150, "cost_usd": 0.5, "role": "coder", "records": 2},
            f"A4 by_ticket.T1 错误：{scoped['by_ticket']['T1']!r}",
        )
        H.check(
            scoped["by_ticket"]["T2"]
            == {"tokens": 20, "cost_usd": 0.25, "role": "tester", "records": 1},
            f"A4 by_ticket.T2 错误：{scoped['by_ticket']['T2']!r}",
        )
        H.check(
            scoped["by_role"]
            == {
                "coder": {"tokens": 150, "cost_usd": 0.5, "records": 2},
                "tester": {"tokens": 20, "cost_usd": 0.25, "records": 1},
            },
            f"A4 by_role 错误：{scoped['by_role']!r}",
        )
        H.check(
            scoped["global"] == {"tokens": 370, "cost_usd": 1.75, "runs": 2, "records": 4},
            "A4 带 run_id 时 global 仍应统计全账本",
        )

        # 未知 run_id → run 零值、by_* 空、global 仍是全账本。
        unknown = budget.evaluate_budget(runs_dir, run_id="no-such-run", now=T0)
        H.check(
            unknown["run"] == {"run_id": "no-such-run", "tokens": 0, "cost_usd": 0.0, "records": 0},
            f"A4 未知 run_id 的 run 汇总应为零值：{unknown['run']!r}",
        )
        H.check(
            unknown["by_ticket"] == {} and unknown["by_role"] == {},
            "A4 未知 run_id 的 by_ticket/by_role 应为空",
        )
        H.check(unknown["global"]["records"] == 4, "A4 未知 run_id 时 global 不变")

        # 只 enabled=true 才计算 breaches（disabled 即使超限也空）。
        over = budget.BudgetPolicy(
            enabled=False,
            run_tokens=1,
            ticket_tokens=1,
            role_tokens=1,
            global_tokens=1,
            warn_percent=1,
        )
        off = budget.evaluate_budget(runs_dir, policy=over, run_id="run-A", now=T0)
        H.check(
            off["enabled"] is False and off["breaches"] == [] and off["exceeded"] is False,
            f"A4 disabled 时不得计算 breaches：{off['breaches']!r}",
        )
        H.check(
            off["run"]["tokens"] == 170 and off["global"]["tokens"] == 370,
            "A4 disabled 时仍应汇总 tokens",
        )
        on = budget.evaluate_budget(
            runs_dir,
            policy=budget.BudgetPolicy(enabled=True, global_tokens=300),
            run_id=None,
            now=T0,
        )
        H.check(
            on["enabled"] is True and len(on["breaches"]) == 1,
            f"A4 无 run_id 时只评估 global：{on['breaches']!r}",
        )
        H.check(
            on["breaches"][0]["scope"] == "global" and on["breaches"][0]["state"] == "exceeded",
            f"A4 global breach 错误：{on['breaches']!r}",
        )
        H.check(on["exceeded"] is True, "A4 global exceeded 应使 exceeded=true")


def _check_breach_shape(breaches: list[dict[str, Any]]) -> None:
    seen: set[tuple[str, str | None, str]] = set()
    for item in breaches:
        H.check(
            set(item) >= {"scope", "key", "metric", "limit", "spent", "ratio", "state"},
            f"A5 breach 项字段不全：{item!r}",
        )
        H.check(item["state"] in {"warn", "exceeded"}, f"A5 breach.state 非法：{item['state']!r}")
        H.check(
            item["metric"] in {"tokens", "cost_usd"}, f"A5 breach.metric 非法：{item['metric']!r}"
        )
        H.check(
            item["scope"] in {"run", "ticket", "role", "global"},
            f"A5 breach.scope 非法：{item['scope']!r}",
        )
        H.check(item["limit"] > 0 and item["spent"] >= 0, f"A5 breach limit/spent 非法：{item!r}")
        H.check(
            math.isclose(item["ratio"], item["spent"] / item["limit"], rel_tol=1e-9),
            f"A5 breach.ratio 应为 spent/limit：{item!r}",
        )
        key = (item["scope"], item["key"], item["metric"])
        H.check(key not in seen, f"A5 每 scope/key/metric 至多一条 breach：{key!r} 重复")
        seen.add(key)


def _scenario_breach_rules() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-breach-") as root:
        runs_dir = root / "runs"
        policy = budget.BudgetPolicy(
            enabled=True, run_tokens=100, run_cost_usd=1.0, warn_percent=80
        )

        # tokens/cost 阈值：79 → 无；80 → warn；100 → exceeded。
        budget.record_spend(
            runs_dir, run_id="r", ticket_id="T", tokens=79, cost_usd=None, recorded_at=T0
        )
        s79 = budget.evaluate_budget(runs_dir, policy=policy, run_id="r", now=T0)
        H.check(
            s79["breaches"] == [] and s79["exceeded"] is False,
            f"A5 79/100 不应 breach：{s79['breaches']!r}",
        )
        H.check(
            s79["run"]["cost_usd"] == 0.0 and s79["run"]["tokens"] == 79, "A5 cost None 时应为 0.0"
        )
        budget.record_spend(
            runs_dir, run_id="r", ticket_id="T", tokens=1, cost_usd=0.8, recorded_at=T0
        )
        s80 = budget.evaluate_budget(runs_dir, policy=policy, run_id="r", now=T0)
        _check_breach_shape(s80["breaches"])
        states = {(b["scope"], b["metric"]): b["state"] for b in s80["breaches"]}
        H.check(states.get(("run", "tokens")) == "warn", f"A5 80/100 应 warn：{states!r}")
        H.check(states.get(("run", "cost_usd")) == "warn", f"A5 0.8/1.0 应 warn：{states!r}")
        H.check(s80["exceeded"] is False, "A5 warn 状态不应使 exceeded=true")
        budget.record_spend(
            runs_dir, run_id="r", ticket_id="T", tokens=20, cost_usd=0.2, recorded_at=T0
        )
        s100 = budget.evaluate_budget(runs_dir, policy=policy, run_id="r", now=T0)
        _check_breach_shape(s100["breaches"])
        states = {(b["scope"], b["metric"]): b["state"] for b in s100["breaches"]}
        H.check(states.get(("run", "tokens")) == "exceeded", f"A5 100/100 应 exceeded：{states!r}")
        H.check(
            states.get(("run", "cost_usd")) == "exceeded", f"A5 1.0/1.0 应 exceeded：{states!r}"
        )
        H.check(s100["exceeded"] is True, "A5 exceeded 状态应使 exceeded=true")
        H.check(
            len(s100["breaches"]) == 2,
            f"A5 同一 run 的 tokens+cost_usd 可各一条：{s100['breaches']!r}",
        )

        # ticket / role 仅在给定 run_id 时评估；global 始终评估。
        with H.temp_work("se-verify-158g-breach-scopes-") as r2:
            rd = r2 / "runs"
            scoped_policy = budget.BudgetPolicy(
                enabled=True,
                run_tokens=1000,
                ticket_tokens=100,
                role_tokens=150,
                global_tokens=200,
                warn_percent=80,
            )
            budget.record_spend(
                rd, run_id="A", ticket_id="T1", role="coder", tokens=90, recorded_at=T0
            )
            budget.record_spend(
                rd, run_id="A", ticket_id="T2", role="tester", tokens=40, recorded_at=T0
            )
            budget.record_spend(
                rd, run_id="B", ticket_id="T1", role="coder", tokens=80, recorded_at=T0
            )
            # 不加 run_id：只评估 global（230 ≥ 200 → exceeded）；run/ticket/role 即使超限也不出 breach。
            g = budget.evaluate_budget(rd, policy=scoped_policy, now=T0)
            _check_breach_shape(g["breaches"])
            H.check(
                [(b["scope"], b["key"], b["metric"], b["state"]) for b in g["breaches"]]
                == [("global", None, "tokens", "exceeded")],
                f"A5 无 run_id 只应评估 global：{g['breaches']!r}",
            )
            ra = budget.evaluate_budget(rd, policy=scoped_policy, run_id="A", now=T0)
            _check_breach_shape(ra["breaches"])
            got = {(b["scope"], b["key"], b["metric"]): b["state"] for b in ra["breaches"]}
            H.check(
                got.get(("ticket", "T1", "tokens")) == "warn",
                f"A5 T1 90/100 应 warn（A 的 ticket）：{got!r}",
            )
            H.check(
                got.get(("ticket", "T2", "tokens")) is None, f"A5 T2 40/100 不应 breach：{got!r}"
            )
            H.check(
                got.get(("role", "coder", "tokens")) is None,
                f"A5 A 的 coder 90/150 = 60% 不应 breach：{got!r}",
            )
            H.check(
                got.get(("role", "tester", "tokens")) is None,
                f"A5 tester 40/150 不应 breach：{got!r}",
            )
            H.check(
                got.get(("global", None, "tokens")) == "exceeded", f"A5 global 应始终评估：{got!r}"
            )
            H.check(
                got.get(("run", None, "tokens")) is None, f"A5 run 90/1000 不应 breach：{got!r}"
            )
            # 同一 scope 多 key 排序稳定（ticket key 升序）。
            H.check(
                [b["key"] for b in ra["breaches"] if b["scope"] == "ticket"] == ["T1"],
                "A5 ticket breaches 应按 key 排序",
            )
            rb = budget.evaluate_budget(rd, policy=scoped_policy, run_id="B", now=T0)
            _check_breach_shape(rb["breaches"])
            gotb = {(b["scope"], b["key"]): b["state"] for b in rb["breaches"]}
            H.check(gotb.get(("ticket", "T1")) == "warn", f"A5 B 的 T1 80/100 应 warn：{gotb!r}")
            H.check(
                gotb.get(("role", "coder")) is None,
                f"A5 B 的 coder 80/150 = 53% 不应 breach：{gotb!r}",
            )
            H.check(
                gotb.get(("global", None)) == "exceeded", f"A5 global 跨 run 应 exceeded：{gotb!r}"
            )

        # role 独立累计（跨 ticket）与 global 跨 run 累计；每 key 最多一条。
        with H.temp_work("se-verify-158g-breach-role-") as r3:
            rd = r3 / "runs"
            role_policy = budget.BudgetPolicy(
                enabled=True, role_tokens=100, global_tokens=120, warn_percent=80
            )
            budget.record_spend(
                rd, run_id="A", ticket_id="T1", role="coder", tokens=60, recorded_at=T0
            )
            budget.record_spend(
                rd, run_id="A", ticket_id="T2", role="coder", tokens=40, recorded_at=T0
            )
            budget.record_spend(
                rd, run_id="B", ticket_id="T1", role="coder", tokens=30, recorded_at=T0
            )
            s = budget.evaluate_budget(rd, policy=role_policy, run_id="A", now=T0)
            _check_breach_shape(s["breaches"])
            got = {(b["scope"], b["key"]): b["state"] for b in s["breaches"]}
            H.check(
                got.get(("role", "coder")) == "exceeded",
                f"A5 coder 100/100（跨 T1/T2）应 exceeded：{got!r}",
            )
            H.check(
                got.get(("global", None)) == "exceeded", f"A5 global 130/120 应 exceeded：{got!r}"
            )
            H.check(len(s["breaches"]) == 2, f"A5 role/global 各至多一条：{s['breaches']!r}")


def _scenario_render() -> None:
    budget = _budget()
    with H.temp_work("se-verify-158g-render-") as root:
        runs_dir = root / "runs"
        clean_status = budget.evaluate_budget(runs_dir)
        text = budget.render_budget_status(clean_status)
        H.check(isinstance(text, str) and text.strip(), "A5 render_budget_status 应返回非空字符串")
        low = text.lower()
        H.check("token" in low and "cost" in low, f"A5 人类摘要应含 tokens/cost 信息：{text!r}")
        H.check(
            any(word in text for word in ("无", "未触发", "没有", "none", "no breach", "0 条")),
            f"A5 无告警时应有明确提示：{text!r}",
        )
        H.check("global" in low, f"A5 摘要应含 global：{text!r}")

        budget.record_spend(
            runs_dir,
            run_id="run-1",
            ticket_id="T1",
            role="coder",
            tokens=120,
            cost_usd=2.0,
            recorded_at=T0,
        )
        policy = budget.BudgetPolicy(
            enabled=True,
            run_tokens=100,
            ticket_tokens=100,
            role_tokens=100,
            global_tokens=100,
            run_cost_usd=1.0,
            warn_percent=80,
        )
        status = budget.evaluate_budget(runs_dir, policy=policy, run_id="run-1", now=T0)
        H.check(status["breaches"], "A5 夹具应产生 breaches")
        text = budget.render_budget_status(status)
        H.check(isinstance(text, str) and len(text) > 30, "A5 render 应输出摘要")
        for word in ("exceeded", "tokens", "cost", "limit"):
            H.check(word in text.lower(), f"A5 有告警时摘要应含 {word!r}：{text!r}")
        H.check(
            "run-1" in text and "T1" in text and "coder" in text,
            f"A5 摘要应含 run/ticket/role 信息：{text!r}",
        )
        H.check("global" in text.lower(), f"A5 摘要应含 global breach：{text!r}")


SCENARIOS = [
    ("A1/A2 默认值/导出/frozen/TOML 覆盖/合法边界", _scenario_defaults_exports_and_toml),
    (
        "A1 [budget] 校验（bool/enum/warn_percent/tokens/USD/未知键）+ 既有不回归",
        _scenario_config_validation,
    ),
    ("A2/A3 record_spend 基础字段/fsync/追加/不写 run 目录", _scenario_record_spend_basic),
    ("A3 record_spend 参数校验", _scenario_record_spend_validation),
    ("A3 seq 坏行跳过 + load_ledger 坏行/升序/只读", _scenario_seq_bad_lines_and_load),
    ("A3 阈值审计：run tokens warn→exceeded 不重复", _scenario_warn_exceeded_run_tokens),
    ("A3 阈值审计：ticket/role/global 与 cost 口径", _scenario_warn_exceeded_scopes_and_cost),
    ("A4 evaluate_budget 报告：空/无 run_id/有 run_id/未知 run", _scenario_evaluate_report),
    ("A4/A5 breach 判定：边界/四 scope/cost/disabled/唯一性", _scenario_breach_rules),
    ("A5 render_budget_status 摘要", _scenario_render),
]


def main() -> int:
    return H.run_scenarios("#158g", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
