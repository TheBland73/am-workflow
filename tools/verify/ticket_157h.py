#!/usr/bin/env python3
"""#157h 独立验收（D-098）：usage-summary 聚合口径与只读加载（自 157a 拆出，D-096）。

只通过公开入口 ``se.usage`` 包根断言（不 import ``_internal``）。#157a 验契约与
validate_*；本脚本验聚合与读取：
  C. ``summarize_usage`` 口径：仅 reported 计入 token/cost/request/tool 合计；
     unavailable 不计；cost_usd 可空；cost_complete 仅在 records>0 且无 unavailable
     且 reported 全部有成本时为 true；by_executor / by_harness(null→none) /
     by_model(null→unknown) / by_ticket(按 seq) / degraded / retention
     (expires_at = 最大 recorded_at + days)；空账本；全 unavailable；坏 record 拒绝。
  D. ``load_usage`` 坏行/空行/非对象行跳过、缺失→[]；``load_usage_summary``
     缺失/损坏/结构非法→None；两者只读不写盘。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402


def _tokens(input_: int = 100, output: int = 20, cache_read: int = 5, cache_write: int = 0) -> dict:
    return {
        "input": input_,
        "output": output,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "total": input_ + output + cache_read + cache_write,
    }


def _record(seq: int = 1, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "usage-record/1",
        "run_id": "20261218T000000000000Z-157a0001",
        "seq": seq,
        "recorded_at": "2026-01-01T00:00:00Z",
        "ticket": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt": 1,
        "node": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
        "harness": "claude",
        "status": "reported",
        "reporter": "claude",
        "model": "claude-fixture-model",
        "tokens": _tokens(),
        "cost": {"usd": 0.01, "source": "reported"},
        "requests": 3,
        "tool_calls": {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
        "duration_ms": 1000,
        "error_code": None,
    }
    base.update(overrides)
    return base


def _unavailable(seq: int = 3, **overrides: Any) -> dict[str, Any]:
    base = _record(
        seq,
        recorded_at="2026-01-01T00:00:00Z",
        ticket="P-PROPOSAL-a1-N_doc",
        task_id="P-PROPOSAL",
        node="N_doc",
        kind="doc",
        role="pm",
        executor="direct",
        harness=None,
        status="unavailable",
        reporter="none",
        model=None,
        tokens=_tokens(0, 0, 0, 0),
        cost={"usd": None, "source": "none"},
        requests=None,
        tool_calls=None,
        duration_ms=300,
        error_code="timeout",
    )
    base.update(overrides)
    return base


# --------------------------------------------------------------------------- #
# C. summarize_usage semantics
# --------------------------------------------------------------------------- #


def _fixture() -> list[dict[str, Any]]:
    """4 records: 2 cli + 2 direct; 3 reported + 1 unavailable; 2 known costs."""
    return [
        _record(
            seq=1,
            recorded_at="2026-01-01T00:00:00Z",
            ticket="T1.1-a1-N_code",
            task_id="T1.1",
            attempt=1,
            node="N_code",
            kind="coding",
            role="coder",
            executor="cli",
            harness="claude",
            reporter="claude",
            model="model-a",
            tokens=_tokens(100, 20, 5, 0),
            cost={"usd": 0.01, "source": "reported"},
            requests=3,
            tool_calls={"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
            duration_ms=1000,
            error_code=None,
        ),
        _record(
            seq=2,
            recorded_at="2026-01-02T00:00:00Z",
            ticket="P-PROPOSAL-a1-N_doc",
            task_id="P-PROPOSAL",
            attempt=1,
            node="N_doc",
            kind="doc",
            role="pm",
            executor="direct",
            harness=None,
            reporter="anthropic",
            model=None,
            tokens=_tokens(10, 5, 0, 0),
            cost={"usd": None, "source": "none"},
            requests=1,
            tool_calls=None,
            duration_ms=500,
            error_code=None,
        ),
        _record(
            seq=3,
            recorded_at="2026-01-02T12:00:00Z",
            ticket="T1.1-a1-N_review",
            task_id="T1.1",
            attempt=1,
            node="N_review",
            kind="review",
            role="reviewer",
            executor="direct",
            harness=None,
            status="unavailable",
            reporter="none",
            model=None,
            tokens=_tokens(0, 0, 0, 0),
            cost={"usd": None, "source": "none"},
            requests=None,
            tool_calls=None,
            duration_ms=300,
            error_code="executor_error",
        ),
        _record(
            seq=4,
            recorded_at="2026-01-03T00:00:00Z",
            ticket="T2.1-a1-N_code",
            task_id="T2.1",
            attempt=2,
            node="N_code",
            kind="test-code",
            role="tester",
            executor="cli",
            harness="pi",
            reporter="pi",
            model="model-b",
            tokens=_tokens(1, 2, 0, 0),
            cost={"usd": 0.005, "source": "reported"},
            requests=2,
            tool_calls={"total": 0, "errors": 0, "by_name": {}},
            duration_ms=100,
            error_code=None,
        ),
    ]


def scenario_summarize_totals_and_buckets() -> None:
    usage = H.require_usage()
    records = _fixture()
    summary = usage.summarize_usage(
        records,
        run_id="20261218T000000000000Z-157a0001",
        generated_at="2026-01-04T00:00:00Z",
        retention_days=30,
    )
    usage.validate_usage_summary(summary)
    H.check(summary["schema_version"] == "usage-summary/1", "summary schema_version 错")
    H.check(summary["run_id"] == "20261218T000000000000Z-157a0001", "summary run_id 错")
    H.check(summary["generated_at"] == "2026-01-04T00:00:00Z", "summary generated_at 错")
    H.check(summary["records"] == 4, f"records={summary['records']}")
    H.check(summary["reported_records"] == 3, f"reported_records={summary['reported_records']}")
    H.check(
        summary["unavailable_records"] == 1, f"unavailable_records={summary['unavailable_records']}"
    )

    totals = summary["totals"]
    H.check(
        totals["tokens"]
        == {"input": 111, "output": 27, "cache_read": 5, "cache_write": 0, "total": 143},
        f"totals.tokens={totals['tokens']}",
    )
    H.check(
        abs(totals["cost_usd"] - 0.015) < 1e-12,
        f"totals.cost_usd={totals['cost_usd']} 期望 0.015（只加非空 usd）",
    )
    H.check(totals["cost_known_records"] == 2, f"cost_known_records={totals['cost_known_records']}")
    H.check(
        totals["cost_complete"] is False, "3 条 reported 仅 2 条成本 → cost_complete 必须 False"
    )
    H.check(totals["requests"] == 6, f"requests={totals['requests']} 期望 3+1+2")
    H.check(
        totals["requests_known_records"] == 3,
        f"requests_known_records={totals['requests_known_records']}",
    )
    H.check(
        totals["tool_calls"] == {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
        f"totals.tool_calls={totals['tool_calls']}",
    )
    H.check(
        totals["tool_calls_known_records"] == 2,
        f"tool_calls_known_records={totals['tool_calls_known_records']}",
    )
    H.check(totals["duration_ms"] == 1900, f"duration_ms={totals['duration_ms']}")
    H.check(
        totals["records"] == 4 and totals["reported"] == 3 and totals["unavailable"] == 1,
        "totals records/reported/unavailable 不一致",
    )

    # by_executor: both observed; buckets never mix unavailable into reported sums.
    by_executor = summary["by_executor"]
    H.check(set(by_executor) == {"cli", "direct"}, f"by_executor keys={sorted(by_executor)}")
    cli = by_executor["cli"]
    H.check(
        cli["records"] == 2 and cli["reported"] == 2 and cli["unavailable"] == 0,
        f"cli bucket counts={cli}",
    )
    H.check(
        cli["tokens"]
        == {"input": 101, "output": 22, "cache_read": 5, "cache_write": 0, "total": 128},
        f"cli tokens={cli['tokens']}",
    )
    H.check(
        abs(cli["cost_usd"] - 0.015) < 1e-12
        and cli["cost_known_records"] == 2
        and cli["cost_complete"] is True,
        f"cli cost bucket={cli}",
    )
    H.check(
        cli["requests"] == 5 and cli["requests_known_records"] == 2,
        f"cli requests={cli['requests']}",
    )
    H.check(
        cli["tool_calls"] == {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
        f"cli tool_calls={cli['tool_calls']}",
    )
    H.check(
        cli["tool_calls_known_records"] == 2 and cli["duration_ms"] == 1100,
        "cli tool/duration 汇总错",
    )
    direct = by_executor["direct"]
    H.check(
        direct["records"] == 2 and direct["reported"] == 1 and direct["unavailable"] == 1,
        f"direct bucket counts={direct}",
    )
    H.check(
        direct["tokens"]
        == {"input": 10, "output": 5, "cache_read": 0, "cache_write": 0, "total": 15},
        f"direct tokens={direct['tokens']}",
    )
    H.check(
        direct["cost_usd"] is None
        and direct["cost_known_records"] == 0
        and direct["cost_complete"] is False,
        f"direct cost bucket={direct}",
    )
    H.check(
        direct["requests"] == 1 and direct["requests_known_records"] == 1,
        f"direct requests={direct['requests']}",
    )
    H.check(
        direct["tool_calls"] == {"total": 0, "errors": 0, "by_name": {}},
        f"direct tool_calls={direct['tool_calls']}",
    )
    H.check(
        direct["tool_calls_known_records"] == 0 and direct["duration_ms"] == 800,
        "direct tool/duration 汇总错",
    )

    # by_harness: null → "none"; only observed keys.
    by_harness = summary["by_harness"]
    H.check(set(by_harness) == {"claude", "none", "pi"}, f"by_harness keys={sorted(by_harness)}")
    none_bucket = by_harness["none"]
    H.check(
        none_bucket["records"] == 2
        and none_bucket["reported"] == 1
        and none_bucket["unavailable"] == 1,
        f"by_harness[none] counts={none_bucket}",
    )
    H.check(none_bucket["tokens"]["total"] == 15, "by_harness[none] 应只含 reported 的 15 tokens")
    H.check(
        none_bucket["cost_usd"] is None and none_bucket["cost_complete"] is False,
        "by_harness[none] cost 应为空",
    )
    H.check(
        by_harness["claude"]["tokens"]["total"] == 125 and by_harness["pi"]["tokens"]["total"] == 3,
        "by_harness claude/pi tokens 错",
    )

    # by_model: null → "unknown".
    by_model = summary["by_model"]
    H.check(set(by_model) == {"model-a", "model-b", "unknown"}, f"by_model keys={sorted(by_model)}")
    H.check(
        by_model["model-a"]["tokens"]["total"] == 125
        and by_model["model-b"]["tokens"]["total"] == 3,
        "by_model 已知模型 tokens 错",
    )
    unknown = by_model["unknown"]
    H.check(
        unknown["records"] == 2 and unknown["reported"] == 1 and unknown["unavailable"] == 1,
        f"by_model[unknown] counts={unknown}",
    )
    H.check(
        unknown["tokens"]["total"] == 15
        and unknown["cost_usd"] is None
        and unknown["cost_complete"] is False,
        "by_model[unknown] 汇总错",
    )

    # degraded: unavailable ticket list.
    H.check(summary["degraded"] == ["T1.1-a1-N_review"], f"degraded={summary['degraded']}")

    # retention: max recorded_at + retention_days, ISO UTC Z.
    expected_expiry = "2026-02-02T00:00:00Z"
    H.check(
        summary["retention"] == {"days": 30, "expires_at": expected_expiry},
        f"retention={summary['retention']}，期望 {expected_expiry}（最大 recorded_at 2026-01-03 + 30d）",
    )

    # by_ticket: seq order, required fields, per-record values.
    rows = summary["by_ticket"]
    H.check(len(rows) == 4, f"by_ticket len={len(rows)}")
    H.check(
        [row["ticket"] for row in rows]
        == ["T1.1-a1-N_code", "P-PROPOSAL-a1-N_doc", "T1.1-a1-N_review", "T2.1-a1-N_code"],
        "by_ticket 未按 seq 排序",
    )
    required_row_fields = {
        "ticket",
        "task_id",
        "attempt",
        "node",
        "kind",
        "role",
        "executor",
        "harness",
        "reporter",
        "status",
        "model",
        "tokens",
        "cost_usd",
        "requests",
        "tool_calls",
        "duration_ms",
        "error_code",
    }
    for row in rows:
        missing = required_row_fields - set(row)
        H.check(not missing, f"by_ticket 行缺字段 {sorted(missing)}：{row}")
    row1, row2, row3, row4 = rows
    H.check(
        row1["ticket"] == "T1.1-a1-N_code" and row1["task_id"] == "T1.1" and row1["attempt"] == 1,
        "by_ticket[0] 身份错",
    )
    H.check(
        row1["node"] == "N_code" and row1["kind"] == "coding" and row1["role"] == "coder",
        "by_ticket[0] node/kind/role 错",
    )
    H.check(
        row1["executor"] == "cli" and row1["harness"] == "claude" and row1["reporter"] == "claude",
        "by_ticket[0] 执行器元数据错",
    )
    H.check(
        row1["status"] == "reported" and row1["model"] == "model-a", "by_ticket[0] status/model 错"
    )
    H.check(
        row1["tokens"]
        == {"input": 100, "output": 20, "cache_read": 5, "cache_write": 0, "total": 125},
        f"by_ticket[0].tokens={row1['tokens']}",
    )
    H.check(
        abs(row1["cost_usd"] - 0.01) < 1e-12 and row1["requests"] == 3,
        "by_ticket[0] cost/requests 错",
    )
    H.check(
        row1["tool_calls"] == 4 and row1["duration_ms"] == 1000 and row1["error_code"] is None,
        "by_ticket[0] tool/duration/error 错",
    )
    H.check(
        row2["harness"] is None and row2["model"] is None and row2["cost_usd"] is None,
        "by_ticket[1] 应保留 null harness/model/无成本",
    )
    H.check(
        row3["status"] == "unavailable" and row3["tokens"]["total"] == 0,
        "by_ticket[2] unavailable 行 tokens 应全 0",
    )
    H.check(
        row3["requests"] is None and row3["tool_calls"] is None and row3["cost_usd"] is None,
        "by_ticket[2] unavailable 的 requests/tool_calls/cost 应为 null",
    )
    H.check(row3["error_code"] == "executor_error", f"by_ticket[2].error_code={row3['error_code']}")
    H.check(
        row4["attempt"] == 2 and row4["ticket"] == "T2.1-a1-N_code",
        "by_ticket[3] attempt/ticket 错",
    )

    # Input order must not affect by_ticket (sorted by seq).
    shuffled = [records[2], records[0], records[3], records[1]]
    summary2 = usage.summarize_usage(
        shuffled, run_id="20261218T000000000000Z-157a0001", generated_at="2026-01-04T00:00:00Z"
    )
    H.check(summary2 == summary, "summarize_usage 结果依赖输入顺序（应按 seq 排序且幂等）")


def scenario_summarize_cost_nullable() -> None:
    usage = H.require_usage()
    # Only a reported record with unknown cost → cost_usd must be null (not 0).
    unknown_only = [_record(seq=1, cost={"usd": None, "source": "none"})]
    summary = usage.summarize_usage(unknown_only, run_id="r", generated_at="2026-01-02T00:00:00Z")
    usage.validate_usage_summary(summary)
    H.check(
        summary["totals"]["cost_usd"] is None,
        f"全未知成本时 cost_usd 应为 null，实际 {summary['totals']['cost_usd']!r}",
    )
    H.check(summary["totals"]["cost_known_records"] == 0, "全未知成本时 cost_known_records 应为 0")
    H.check(summary["totals"]["cost_complete"] is False, "全未知成本时 cost_complete 应为 False")
    H.check(summary["reported_records"] == 1, "reported_records 应为 1")
    H.check(summary["by_ticket"][0]["cost_usd"] is None, "by_ticket 行 cost_usd 应为 null")
    H.check(summary["totals"]["requests"] == 3, "无成本不影响 requests 合计")
    H.check(summary["totals"]["tool_calls"]["total"] == 4, "无成本不影响 tool_calls 合计")

    # All reported have known cost → cost_complete true.
    known = [
        _record(seq=1, cost={"usd": 0.25, "source": "reported"}),
        _record(seq=2, cost={"usd": 0.5, "source": "reported"}),
    ]
    summary_known = usage.summarize_usage(known, run_id="r", generated_at="2026-01-02T00:00:00Z")
    H.check(abs(summary_known["totals"]["cost_usd"] - 0.75) < 1e-12, "cost_usd 求和不正确")
    H.check(summary_known["totals"]["cost_known_records"] == 2, "cost_known_records 应为 2")
    H.check(
        summary_known["totals"]["cost_complete"] is True,
        "reported 全部有成本时 cost_complete 必须 True",
    )

    # New (stricter) rule: any unavailable record makes the whole bucket's cost
    # incomplete, even when every *reported* record carries a known cost.
    mixed = [*known, _unavailable(seq=3, cost={"usd": 0.5, "source": "reported"})]
    summary_mixed = usage.summarize_usage(mixed, run_id="r", generated_at="2026-01-02T00:00:00Z")
    H.check(
        summary_mixed["totals"]["cost_known_records"] == 2,
        "unavailable 的 cost 不应计入 cost_known_records",
    )
    H.check(
        summary_mixed["totals"]["cost_complete"] is False,
        "存在 unavailable 记录 → cost_complete 必须 false（即使 reported 全部有成本）",
    )
    H.check(
        summary_mixed["by_executor"]["cli"]["cost_complete"] is True,
        "纯 reported 且全部有成本的 by_executor[cli] 桶可为 true",
    )

    # Empty ledger.
    empty = usage.summarize_usage([], run_id="r", generated_at="2026-01-02T00:00:00Z")
    usage.validate_usage_summary(empty)
    H.check(
        empty["records"] == 0
        and empty["reported_records"] == 0
        and empty["unavailable_records"] == 0,
        "空账本计数应为 0",
    )
    H.check(empty["totals"]["tokens"] == {key: 0 for key in H.TOKEN_KEYS}, "空账本 tokens 应全 0")
    H.check(
        empty["totals"]["cost_usd"] is None and empty["totals"]["cost_complete"] is False,
        "空账本 cost 应为 null/false",
    )
    H.check(
        empty["totals"]["records"] == 0
        and empty["totals"]["reported"] == 0
        and empty["totals"]["unavailable"] == 0,
        "空账本 totals 计数错",
    )
    H.check(
        empty["by_executor"] == {} and empty["by_harness"] == {} and empty["by_model"] == {},
        "空账本 by_* 应为空对象",
    )
    H.check(
        empty["by_ticket"] == [] and empty["degraded"] == [], "空账本 by_ticket/degraded 应为空数组"
    )
    H.check(
        empty["retention"] == {"days": 30, "expires_at": None},
        f"空账本 retention={empty['retention']}",
    )

    # All-unavailable ledger: totals must not count the zero tokens; degraded lists all tickets.
    unavailable = [
        _unavailable(seq=1, ticket="T1.1-a1-N_review", recorded_at="2026-02-01T00:00:00Z"),
        _unavailable(seq=2, ticket="P-PROPOSAL-a1-N_doc", recorded_at="2026-02-02T00:00:00Z"),
    ]
    summary_unavailable = usage.summarize_usage(
        unavailable, run_id="r", generated_at="2026-02-03T00:00:00Z"
    )
    usage.validate_usage_summary(summary_unavailable)
    H.check(
        summary_unavailable["records"] == 2
        and summary_unavailable["reported_records"] == 0
        and summary_unavailable["unavailable_records"] == 2,
        "全 unavailable 计数错",
    )
    H.check(
        summary_unavailable["totals"]["tokens"] == {key: 0 for key in H.TOKEN_KEYS},
        "全 unavailable totals.tokens 应全 0",
    )
    H.check(
        summary_unavailable["totals"]["cost_usd"] is None
        and summary_unavailable["totals"]["cost_complete"] is False,
        "全 unavailable cost 应 null/false",
    )
    H.check(
        summary_unavailable["totals"]["requests"] == 0
        and summary_unavailable["totals"]["tool_calls"]["total"] == 0,
        "全 unavailable requests/tool 应 0",
    )
    H.check(
        summary_unavailable["totals"]["requests_known_records"] == 0
        and summary_unavailable["totals"]["tool_calls_known_records"] == 0,
        "全 unavailable known_records 应 0",
    )
    H.check(
        sorted(summary_unavailable["degraded"]) == ["P-PROPOSAL-a1-N_doc", "T1.1-a1-N_review"],
        f"全 unavailable degraded={summary_unavailable['degraded']}",
    )
    H.check(
        summary_unavailable["retention"]["expires_at"] == "2026-03-04T00:00:00Z",
        f"retention 应按最大 recorded_at (2026-02-02)+30d：{summary_unavailable['retention']}",
    )
    # Unavailable rows are all-zero, not treated as reported zero usage.
    for row in summary_unavailable["by_ticket"]:
        H.check(
            row["status"] == "unavailable" and row["tokens"] == {key: 0 for key in H.TOKEN_KEYS},
            "unavailable by_ticket 行 tokens 应全 0",
        )
        H.check(
            row["cost_usd"] is None and row["requests"] is None and row["tool_calls"] is None,
            "unavailable by_ticket 行应为 null 侧",
        )

    # retention_days argument is honoured.
    custom = usage.summarize_usage(
        [_record(seq=1, recorded_at="2026-06-01T00:00:00Z")],
        run_id="r",
        generated_at="2026-06-01T00:00:01Z",
        retention_days=7,
    )
    H.check(
        custom["retention"] == {"days": 7, "expires_at": "2026-06-08T00:00:00Z"},
        f"retention_days=7 未生效：{custom['retention']}",
    )

    # summarize_usage validates its input.
    bad = _record(seq=1)
    bad["tokens"]["input"] = -5
    try:
        usage.summarize_usage([bad], run_id="r", generated_at="2026-01-02T00:00:00Z")
    except ValueError:
        pass
    else:
        raise AssertionError("summarize_usage 未校验非法 record")


def scenario_summarize_ignores_unavailable_metrics() -> None:
    """An unavailable record carrying plausible tokens must not enter any sum."""
    usage = H.require_usage()
    poisoned = _record(
        seq=2,
        ticket="X-a1-N_x",
        status="unavailable",
        reporter="none",
        harness=None,
        model=None,
        tokens=_tokens(9999, 9999, 9999, 9999),
        cost={"usd": 9.99, "source": "reported"},
        requests=999,
        tool_calls={"total": 999, "errors": 999, "by_name": {"bash": 999}},
        duration_ms=777,
    )
    good = _record(seq=1)
    summary = usage.summarize_usage(
        [good, poisoned], run_id="r", generated_at="2026-01-02T00:00:00Z"
    )
    usage.validate_usage_summary(summary)
    H.check(
        summary["totals"]["tokens"] == good["tokens"],
        f"unavailable 的 token 被计入：{summary['totals']['tokens']}",
    )
    H.check(
        abs(summary["totals"]["cost_usd"] - 0.01) < 1e-12,
        f"unavailable 的 cost 被计入：{summary['totals']['cost_usd']}",
    )
    H.check(
        summary["totals"]["requests"] == 3,
        f"unavailable 的 requests 被计入：{summary['totals']['requests']}",
    )
    H.check(summary["totals"]["tool_calls"]["total"] == 4, "unavailable 的 tool_calls 被计入")
    H.check(
        summary["totals"]["cost_complete"] is False,
        "存在 unavailable 记录（记录集不完整）→ cost_complete 必须为 false（新口径）",
    )
    H.check(summary["degraded"] == ["X-a1-N_x"], f"degraded={summary['degraded']}")
    H.check(
        summary["totals"]["duration_ms"] == 1000 + 777,
        "duration_ms 应包含所有记录的墙钟耗时（含 unavailable）",
    )
    # by_harness['none']/by_model['unknown'] must not read the poisoned metrics either.
    H.check(
        summary["by_harness"]["none"]["tokens"]["total"] == 0,
        "by_harness[none] 计入了 unavailable 的 token",
    )
    H.check(
        summary["by_model"]["unknown"]["tokens"]["total"] == 0,
        "by_model[unknown] 计入了 unavailable 的 token",
    )
    row = summary["by_ticket"][1]
    H.check(
        row["tokens"] == poisoned["tokens"],
        "by_ticket 行保留 record 原始 tokens（unavailable 不应被改写为 0）",
    )


# --------------------------------------------------------------------------- #
# D. load_usage / load_usage_summary
# --------------------------------------------------------------------------- #


def scenario_load_usage() -> None:
    usage = H.require_usage()
    with H.temp_work("157a-load") as work:
        run_dir = work / "runs" / "20261218T000000000000Z-157a0001"
        run_dir.mkdir(parents=True)
        # Missing files: [] / None, and nothing gets created.
        before = sorted(p.name for p in run_dir.iterdir())
        H.check(usage.load_usage(run_dir) == [], "缺失 usage.jsonl 时 load_usage 应返回 []")
        H.check(
            usage.load_usage_summary(run_dir) is None,
            "缺失 usage.json 时 load_usage_summary 应返回 None",
        )
        H.check(sorted(p.name for p in run_dir.iterdir()) == before, "load_usage* 在缺失时不应写盘")

        r1 = _record(seq=1)
        r2 = _unavailable(seq=2)
        r3 = _record(
            seq=3, ticket="T2.1-a1-N_code", task_id="T2.1", recorded_at="2026-01-03T00:00:00Z"
        )
        lines = [
            json.dumps(r1, ensure_ascii=False),
            "",
            "{not json at all",
            json.dumps(r2, ensure_ascii=False),
            json.dumps([1, 2, 3]),
            json.dumps("a string"),
            json.dumps(dict(r1, seq=9, unknown="x"), ensure_ascii=False),  # invalid: unknown key
            json.dumps(
                dict(r1, seq=8, tokens={**r1["tokens"], "input": -1}), ensure_ascii=False
            ),  # invalid: negative
            "   ",
            json.dumps(r3, ensure_ascii=False),
        ]
        (run_dir / "usage.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        snapshot = H.snapshot_tree(run_dir)
        loaded = usage.load_usage(run_dir)
        H.check(
            [item["seq"] for item in loaded] == [1, 2, 3],
            f"load_usage 应跳过坏行并返回 3 条合法记录，实际 seq={[i.get('seq') for i in loaded]}",
        )
        H.check(
            loaded[0] == r1 and loaded[1] == r2 and loaded[2] == r3,
            "load_usage 返回内容与写入不一致",
        )
        H.check(H.snapshot_tree(run_dir) == snapshot, "load_usage 不应写盘")

        # Empty file → [].
        (run_dir / "usage.jsonl").write_text("", encoding="utf-8")
        H.check(usage.load_usage(run_dir) == [], "空 usage.jsonl 应返回 []")
        (run_dir / "usage.jsonl").write_text("\n\n  \n", encoding="utf-8")
        H.check(usage.load_usage(run_dir) == [], "仅空白的 usage.jsonl 应返回 []")

        # Valid summary round-trip; corrupt/invalid summary → None.
        records = [r1, r2, r3]
        summary = usage.summarize_usage(
            records, run_id=run_dir.name, generated_at="2026-01-04T00:00:00Z"
        )
        H.write_json(run_dir / "usage.json", summary)
        loaded_summary = usage.load_usage_summary(run_dir)
        H.check(loaded_summary == summary, "load_usage_summary 与写入的 summary 不一致")
        snapshot = H.snapshot_tree(run_dir)
        usage.load_usage_summary(run_dir)
        H.check(H.snapshot_tree(run_dir) == snapshot, "load_usage_summary 不应写盘")

        for label, payload in [
            ("malformed JSON", "{oops"),
            ("JSON array", "[]"),
            ("JSON string", '"x"'),
            ("JSON null", "null"),
            ("empty", ""),
        ]:
            (run_dir / "usage.json").write_text(payload, encoding="utf-8")
            H.check(usage.load_usage_summary(run_dir) is None, f"usage.json {label} 应返回 None")
        # Structurally invalid summary (valid JSON, missing required fields) → None.
        broken = dict(summary)
        broken.pop("totals")
        H.write_json(run_dir / "usage.json", broken)
        H.check(usage.load_usage_summary(run_dir) is None, "缺 totals 的 usage.json 应返回 None")
        broken = dict(summary)
        broken["schema_version"] = "usage-summary/9"
        H.write_json(run_dir / "usage.json", broken)
        H.check(
            usage.load_usage_summary(run_dir) is None,
            "schema_version 非法的 usage.json 应返回 None",
        )
        broken = json.loads(json.dumps(summary))
        broken["totals"]["tokens"]["input"] = -9
        H.write_json(run_dir / "usage.json", broken)
        H.check(usage.load_usage_summary(run_dir) is None, "负 token 的 usage.json 应返回 None")
        # A bad usage.json does not prevent loading the ledger.
        (run_dir / "usage.json").write_text("{broken", encoding="utf-8")
        H.check(
            [item["seq"] for item in usage.load_usage(run_dir)] == [],
            "usage.json 损坏不影响 load_usage",
        )
        # Restore a valid ledger and confirm summary can be rebuilt from it.
        (run_dir / "usage.jsonl").write_text(
            "\n".join(json.dumps(item) for item in records) + "\n", encoding="utf-8"
        )
        rebuilt = usage.summarize_usage(
            usage.load_usage(run_dir), run_id=run_dir.name, generated_at="2026-01-04T00:00:00Z"
        )
        usage.validate_usage_summary(rebuilt)
        H.check(
            rebuilt["records"] == 3 and rebuilt["degraded"] == [r2["ticket"]],
            "从 ledger 重建 summary 失败",
        )


def scenario_load_usage_accepts_any_pathlike() -> None:
    usage = H.require_usage()
    with H.temp_work("157a-load-str") as work:
        run_dir = work / "run"
        run_dir.mkdir()
        (run_dir / "usage.jsonl").write_text(json.dumps(_record(seq=1)) + "\n", encoding="utf-8")
        # str path is part of the public signature.
        H.check(len(usage.load_usage(str(run_dir))) == 1, "load_usage 应接受 str 路径")
        H.check(usage.load_usage_summary(str(run_dir)) is None, "str 路径缺失 summary 应 None")
        H.check(usage.load_usage(work / "nope") == [], "不存在的 run 目录 load_usage 应 []")
        H.check(
            usage.load_usage_summary(work / "nope") is None,
            "不存在的 run 目录 load_usage_summary 应 None",
        )


SCENARIOS = [
    (
        "C1 totals 与 by_executor/by_harness/by_model/by_ticket/degraded/retention",
        scenario_summarize_totals_and_buckets,
    ),
    (
        "C2 cost 可空/cost_complete/空账本/全 unavailable/retention_days",
        scenario_summarize_cost_nullable,
    ),
    ("C3 unavailable 记录不计入任何指标合计", scenario_summarize_ignores_unavailable_metrics),
    ("D1 load_usage 坏行跳过/缺失 []/只读", scenario_load_usage),
    ("D2 load_usage* 路径与缺失行为", scenario_load_usage_accepts_any_pathlike),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157h",
        SCENARIOS,
        "summarize_usage 聚合口径 + load_usage/load_usage_summary 只读加载全部通过",
    )


if __name__ == "__main__":
    raise SystemExit(main())
