#!/usr/bin/env python3
"""#157c 独立验收（D-098）：用量账本接线、``[usage]`` 配置与降级。

通过公开入口：``se.usage.record_usage`` / ``se.run`` / ``se.orchestrator.Orchestrator`` /
``se.config.load_config`` / ``se.runtime.CliAgentExecutor`` / ``DirectModelExecutor`` /
``OpenAICompatibleExecutor``（仅公开类，不 import ``_internal``）。

  A. ``record_usage``：ticket 身份 + outcome['usage'] → usage-record/1；
     seq 从 1 单调递增；usage.jsonl 自动创建；usage.json 原子重写为
     usage-summary/1（by_ticket/degraded/retention）；无 usage → unavailable
     （reporter=none/tokens 全 0/cost null/requests·tool_calls null）；
     坏行容错；脱敏（allowlist、tool 名归一与上限、model 长度、哨兵不入账）。
  B. 真实（假 harness）``se.run`` 到 completed：记录数 == state.tickets 数；
     每条 ticket 恰一条；coding 报告与 stdout 一致；reviewer 记录存在；
     summary.totals/by_ticket 与账本一致；events 不新增事件；既有 state 顶层键（main 13 键）；
     manifest 字段集不变；封存后 usage 文件不再变化；recorded_at <= sealed_at。
  C. ``[usage]`` 配置：默认 enabled=true/retention_days=30；非法值
     （enabled 非 bool / retention_days<=0 / 非 int）load_config 抛错；
     配置快照进入 manifest/state.config；retention_days 生效。
  D. ``enabled=false``：不写 usage 文件，run 仍 completed/T1.1 DONE/封存；
     与 enabled=true 的基线相比 tickets/attempts/outcome/事件名序列一致。
  E. 降级：monkeypatch ``se.usage.record_usage`` 抛 RuntimeError → run 仍
     completed，tickets/attempts/outcome/run 状态/封存与基线一致。
  F. 无 usage 的旧式假 claude / 显式 argv → unavailable 记录进入 degraded。
  G. ``_dispatch`` 错误码映射（种子票 + 公开 Orchestrator）：
     exit_nonzero / timeout / interrupted / executor_error / contract /
     provider_fatal / provider_retryable / provider_contract；每次恰一条记录。
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402

RUN_ID_STYLE = "20261218T000000000000Z-157c0001"
SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}

# --------------------------------------------------------------------------- #
# small local builders
# --------------------------------------------------------------------------- #


def _ticket(
    *,
    ticket_id: str = "T1.1-a1-N_code",
    task_id: str = "T1.1",
    attempt_no: int = 1,
    node_id: str = "N_code",
    kind: str = "coding",
    role: str = "coder",
    executor: str = "cli",
) -> dict[str, Any]:
    return {
        "id": ticket_id,
        "task_id": task_id,
        "attempt_no": attempt_no,
        "node_id": node_id,
        "kind": kind,
        "role": role,
        "executor": executor,
    }


def _report(
    *,
    reporter: str = "claude",
    harness: str | None = "claude",
    model: str | None = "claude-fixture-model",
    tokens: dict[str, int] | None = None,
    cost: dict[str, Any] | None = None,
    requests: int | None = 3,
    tool_calls: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tokens = tokens or {"input": 100, "output": 20, "cache_read": 5, "cache_write": 0, "total": 125}
    return {
        "reporter": reporter,
        "harness": harness,
        "model": model,
        "tokens": tokens,
        "cost": cost if cost is not None else {"usd": 0.01, "source": "reported"},
        "requests": requests,
        "tool_calls": tool_calls
        if tool_calls is not None
        else {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
    }


def _run_dir(work: Path, name: str = RUN_ID_STYLE) -> Path:
    path = work / "runs" / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_ledger(run_dir: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    usage = H.require_usage()
    records = usage.load_usage(run_dir)
    raw_lines = [
        json.loads(line)
        for line in (run_dir / "usage.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary = json.loads((run_dir / "usage.json").read_text(encoding="utf-8"))
    H.check(
        len(raw_lines) == len(records),
        f"usage.jsonl 含非法行：raw={len(raw_lines)} valid={len(records)}",
    )
    usage.validate_usage_summary(summary)
    for record in records:
        usage.validate_usage_record(record)
    return records, summary


def _iso_plus(value: str, days: int) -> str:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (
        (moment + timedelta(days=days)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    )


def _setup_full_run_work(
    work: Path,
    *,
    usage_enabled: bool | None = None,
    retention_days: int | None = None,
    old_claude: bool = False,
) -> tuple[Path, Path]:
    """Write a fake registered claude + se.toml; return (config_path, runs_dir)."""
    if old_claude:
        stdout = H.claude_reply(
            envelope=H.coding_envelope(self_report="old claude 157c"), include_usage=False
        )
    else:
        stdout = H.claude_reply(
            envelope=H.coding_envelope(self_report="claude usage 157c"),
            input_tokens=1000,
            output_tokens=200,
            cache_read=300,
            cache_write=40,
            total_cost_usd=0.05,
            num_turns=4,
            model="claude-157c-model",
        )
    harness_dir = work / "harness"
    wrapper = H.registered_claude(
        harness_dir,
        "fake_claude_157c",
        stdout,
        envelope=H.coding_envelope(self_report="claude usage 157c"),
        write_app=True,
    )
    config_path = H.write_config(
        work / "cfg",
        default="claude",
        claude_bin=wrapper,
        claude_args=[],
        usage_enabled=usage_enabled,
        usage_retention_days=retention_days,
        # Mainline T01 requires the central CLI model source for registered
        # Claude roles; the fake wrapper ignores the selected identifier.
        extra='[model]\nname = "claude-verify-157c"',
    )
    return config_path, work / "runs"


def _full_run(
    work: Path,
    *,
    usage_enabled: bool | None = None,
    retention_days: int | None = None,
    old_claude: bool = False,
) -> tuple[Path, dict[str, Any]]:
    import se
    from se.config import load_config

    config_path, runs_dir = _setup_full_run_work(
        work, usage_enabled=usage_enabled, retention_days=retention_days, old_claude=old_claude
    )
    run_dir = se.run("157c 用量账本验收", config=load_config(config_path), runs_dir=runs_dir)
    state = H.read_json(run_dir / "state.json")
    return run_dir, state


def _expect_coding_reported(records: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
    ticket = next(item for item in state["tickets"] if item.get("kind") == "coding")
    matches = [record for record in records if record["ticket"] == ticket["id"]]
    H.check(
        len(matches) == 1, f"coding 票 {ticket['id']} 应恰有一条 usage 记录，实际 {len(matches)}"
    )
    return matches[0]


# --------------------------------------------------------------------------- #
# A. record_usage direct
# --------------------------------------------------------------------------- #


def scenario_record_usage_basic() -> None:
    usage = H.require_usage()
    with H.temp_work("157c-record") as work:
        run_dir = _run_dir(work)
        t1 = _ticket()
        outcome1 = {
            "usage": _report(),
            "stdout": "STDOUT-SENTINEL-157c",
            "prompt": "PROMPT-SENTINEL-157c",
        }
        record = usage.record_usage(
            run_dir,
            ticket=t1,
            outcome=outcome1,
            duration_ms=123,
            error_code=None,
            recorded_at="2026-01-01T00:00:00Z",
            retention_days=30,
            harness="claude",
        )
        H.check(isinstance(record, dict), "record_usage 必须返回记录 dict")
        usage.validate_usage_record(record)
        H.check(
            set(record) == H.RECORD_KEYS,
            f"record 键必须严格等于契约允许集，实际多/少：{sorted(set(record) ^ H.RECORD_KEYS)}",
        )
        H.check(record["schema_version"] == "usage-record/1", "schema_version 错")
        H.check(record["run_id"] == run_dir.name, f"run_id 应取 run_dir.name：{record['run_id']!r}")
        H.check(record["seq"] == 1, f"首条 seq 应为 1：{record['seq']}")
        H.check(
            record["recorded_at"] == "2026-01-01T00:00:00Z",
            f"recorded_at 未使用传入值：{record['recorded_at']!r}",
        )
        H.check(
            record["ticket"] == t1["id"] and record["task_id"] == t1["task_id"],
            "ticket/task_id 未取自 ticket 身份",
        )
        H.check(
            record["attempt"] == 1 and record["node"] == t1["node_id"],
            "attempt/node 未取自 ticket 身份",
        )
        H.check(
            record["kind"] == "coding"
            and record["role"] == "coder"
            and record["executor"] == "cli",
            "kind/role/executor 错",
        )
        H.check(record["harness"] == "claude", f"harness={record['harness']!r}")
        H.check(record["status"] == "reported", f"status={record['status']!r}")
        H.check(record["reporter"] == "claude", f"reporter={record['reporter']!r}")
        H.check(record["model"] == "claude-fixture-model", f"model={record['model']!r}")
        H.check(
            record["tokens"]
            == {"input": 100, "output": 20, "cache_read": 5, "cache_write": 0, "total": 125},
            f"tokens={record['tokens']}",
        )
        H.check(record["cost"] == {"usd": 0.01, "source": "reported"}, f"cost={record['cost']}")
        H.check(record["requests"] == 3, f"requests={record['requests']}")
        H.check(
            record["tool_calls"] == {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
            f"tool_calls={record['tool_calls']}",
        )
        H.check(record["duration_ms"] == 123, f"duration_ms={record['duration_ms']}")
        H.check(record["error_code"] is None, f"error_code={record['error_code']!r}")

        # usage.jsonl created on first write, one line == returned record.
        raw_jsonl = (run_dir / "usage.jsonl").read_text(encoding="utf-8")
        lines = [json.loads(line) for line in raw_jsonl.splitlines() if line.strip()]
        H.check(lines == [record], "usage.jsonl 内容应恰为返回的 record")
        H.check(raw_jsonl.endswith("\n"), "usage.jsonl 每条记录应以换行结尾")
        # usage.json = usage-summary/1 with by_ticket/degraded/retention.
        summary = H.read_json(run_dir / "usage.json")
        usage.validate_usage_summary(summary)
        H.check(summary["schema_version"] == "usage-summary/1", "usage.json schema_version 错")
        H.check(summary["run_id"] == run_dir.name, "summary.run_id 错")
        H.check(
            summary["records"] == 1
            and summary["reported_records"] == 1
            and summary["unavailable_records"] == 0,
            "summary 计数错",
        )
        H.check(
            summary["totals"]["tokens"] == record["tokens"],
            "summary.totals.tokens 与 record 不一致",
        )
        H.check(abs(summary["totals"]["cost_usd"] - 0.01) < 1e-12, "summary.totals.cost_usd 错")
        H.check(
            summary["totals"]["cost_complete"] is True,
            "单条 reported 有成本 → cost_complete 应 true",
        )
        H.check(
            len(summary["by_ticket"]) == 1 and summary["by_ticket"][0]["ticket"] == t1["id"],
            "by_ticket 缺记录",
        )
        H.check(summary["degraded"] == [], f"degraded 应为空：{summary['degraded']}")
        H.check(
            summary["retention"] == {"days": 30, "expires_at": "2026-01-31T00:00:00Z"},
            f"retention={summary['retention']}",
        )
        H.check(summary["by_executor"]["cli"]["records"] == 1, "by_executor[cli] 缺记录")
        H.check(summary["by_harness"]["claude"]["records"] == 1, "by_harness[claude] 缺记录")
        H.check(summary["by_model"]["claude-fixture-model"]["records"] == 1, "by_model 缺记录")
        # Atomic write: no leftover temp files.
        leftovers = [
            p.name for p in run_dir.iterdir() if p.name not in {"usage.json", "usage.jsonl"}
        ]
        H.check(not leftovers, f"账本目录残留临时文件：{leftovers}")
        # Sentinels from outcome are not copied into either ledger file.
        for raw in (raw_jsonl, (run_dir / "usage.json").read_text(encoding="utf-8")):
            H.check(
                "STDOUT-SENTINEL-157c" not in raw and "PROMPT-SENTINEL-157c" not in raw,
                "outcome 中的提示词/stdout 哨兵泄漏进了 usage 文件",
            )
        H.check(
            all(set(record[k]) == set(record[k]) for k in ("tokens", "cost", "tool_calls")),
            "record 内部结构异常",
        )


def scenario_record_usage_sequence_and_unavailable() -> None:
    usage = H.require_usage()
    with H.temp_work("157c-seq") as work:
        run_dir = _run_dir(work)
        first = usage.record_usage(
            run_dir,
            ticket=_ticket(),
            outcome={"usage": _report()},
            duration_ms=10,
            recorded_at="2026-01-01T00:00:00Z",
            retention_days=30,
        )
        # Explicit-argv / old-claude style: no usage report → unavailable.
        t2 = _ticket(
            ticket_id="P-PROPOSAL-a1-N_doc",
            task_id="P-PROPOSAL",
            node_id="N_doc",
            kind="doc",
            role="pm",
            executor="direct",
        )
        second = usage.record_usage(
            run_dir,
            ticket=t2,
            outcome={"returncode": 0, "pid": None, "result": {"payload": {}}},
            duration_ms=50,
            error_code="timeout",
            recorded_at="2026-01-02T00:00:00Z",
            retention_days=30,
            harness=None,
        )
        H.check(
            first["seq"] == 1 and second["seq"] == 2,
            f"seq 应为 1,2：{[first['seq'], second['seq']]}",
        )
        H.check(
            second["status"] == "unavailable", f"无 usage 报告应 unavailable：{second['status']!r}"
        )
        H.check(
            second["reporter"] == "none", f"unavailable reporter 应为 none：{second['reporter']!r}"
        )
        H.check(
            second["tokens"]
            == {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0},
            f"unavailable tokens 应全 0：{second['tokens']}",
        )
        H.check(
            second["cost"] == {"usd": None, "source": "none"},
            f"unavailable cost 应 none/null：{second['cost']}",
        )
        H.check(
            second["requests"] is None and second["tool_calls"] is None,
            "unavailable requests/tool_calls 应为 null",
        )
        H.check(
            second["harness"] is None,
            "显式 argv/无 report + harness=None 时 record.harness 应为 None",
        )
        H.check(second["error_code"] == "timeout", f"error_code 未保留：{second['error_code']!r}")
        H.check(second["model"] is None, "unavailable model 应为 None")

        # A bad line in the ledger is skipped; seq continues from valid max.
        with (run_dir / "usage.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("{bad line 157c\n")
        third = usage.record_usage(
            run_dir,
            ticket=_ticket(
                ticket_id="T1.1-a1-N_review",
                node_id="N_review",
                kind="review",
                role="reviewer",
                executor="direct",
            ),
            outcome={
                "usage": _report(
                    reporter="anthropic",
                    harness=None,
                    model="reviewer-model",
                    requests=1,
                    tool_calls=None,
                    cost={"usd": None, "source": "none"},
                )
            },
            duration_ms=70,
            recorded_at="2026-01-03T00:00:00Z",
            retention_days=30,
        )
        H.check(third["seq"] == 3, f"坏行后新 record seq 应为 3：{third['seq']}")
        records = usage.load_usage(run_dir)
        H.check(
            [record["seq"] for record in records] == [1, 2, 3],
            f"坏行应被跳过：{[r['seq'] for r in records]}",
        )
        summary = H.read_json(run_dir / "usage.json")
        usage.validate_usage_summary(summary)
        H.check(
            summary["records"] == 3
            and summary["reported_records"] == 2
            and summary["unavailable_records"] == 1,
            f"summary 计数错：{summary['records']}/{summary['reported_records']}/{summary['unavailable_records']}",
        )
        H.check(summary["degraded"] == [t2["id"]], f"degraded={summary['degraded']}")
        H.check(
            [row["ticket"] for row in summary["by_ticket"]]
            == [first["ticket"], t2["id"], third["ticket"]],
            "by_ticket 未按 seq 排序",
        )
        H.check(
            summary["by_ticket"][1]["requests"] is None
            and summary["by_ticket"][1]["tool_calls"] is None,
            "unavailable by_ticket 行应 null",
        )
        H.check(
            summary["by_ticket"][1]["tokens"]["total"] == 0, "unavailable by_ticket 行 tokens 应 0"
        )
        H.check(
            summary["totals"]["tokens"]["total"] == 250,
            f"totals.tokens 应只计 2 条 reported（125+125）：{summary['totals']['tokens']}",
        )
        H.check(
            abs(summary["totals"]["cost_usd"] - 0.01) < 1e-12,
            f"totals.cost_usd 应只计已知 0.01：{summary['totals']['cost_usd']}",
        )
        H.check(
            summary["totals"]["cost_complete"] is False,
            "含 unavailable → cost_complete 必须 false（新口径）",
        )
        H.check(
            summary["by_executor"]["cli"]["cost_complete"] is True,
            "cli 桶（仅 reported 且成本已知）cost_complete 应 true",
        )
        H.check(
            summary["by_model"]["unknown"]["records"] == 1, "model=null 应归入 by_model['unknown']"
        )
        H.check(summary["by_model"]["unknown"]["unavailable"] == 1, "unknown 桶应含 unavailable")
        expected_expiry = _iso_plus("2026-01-03T00:00:00Z", 30)
        H.check(
            summary["retention"]["expires_at"] == expected_expiry,
            f"retention.expires_at={summary['retention']['expires_at']} 期望 {expected_expiry}（最大 recorded_at + 30d）",
        )

        # Default recorded_at (None) → ISO UTC Z derived from current time, seq keeps increasing.
        before = datetime.now(timezone.utc) - timedelta(seconds=5)
        fourth = usage.record_usage(
            run_dir,
            ticket=_ticket(ticket_id="T2.1-a1-N_code", task_id="T2.1"),
            outcome={"usage": _report(reporter="pi", harness="pi", model="pi-model")},
            duration_ms=0,
            recorded_at=None,
            retention_days=30,
        )
        after = datetime.now(timezone.utc) + timedelta(seconds=5)
        H.check(fourth["seq"] == 4, f"默认 recorded_at 时 seq 应 4：{fourth['seq']}")
        H.check(
            fourth["recorded_at"].endswith("Z"),
            f"默认 recorded_at 应为 ISO UTC Z：{fourth['recorded_at']!r}",
        )
        stamp = H.parse_iso(fourth["recorded_at"])
        H.check(
            before <= stamp <= after,
            f"默认 recorded_at 不在当前时间窗口：{fourth['recorded_at']!r}",
        )
        summary4 = H.read_json(run_dir / "usage.json")
        usage.validate_usage_summary(summary4)
        H.check(
            summary4["records"] == 4 and summary4["by_harness"]["pi"]["records"] == 1,
            "第 4 条未进入 summary",
        )
        H.check(
            abs(summary4["totals"]["cost_usd"] - 0.02) < 1e-12,
            f"cost_usd 应累计 0.02：{summary4['totals']['cost_usd']}",
        )

        # Retention days is honoured on every write.
        run2 = _run_dir(work, "20261218T000000000000Z-157c0002")
        rec = usage.record_usage(
            run2,
            ticket=_ticket(),
            outcome={"usage": _report()},
            duration_ms=1,
            recorded_at="2026-03-01T00:00:00Z",
            retention_days=7,
        )
        H.check(rec["seq"] == 1 and rec["run_id"] == run2.name, "retention_days=7 的 record 身份错")
        s2 = H.read_json(run2 / "usage.json")
        H.check(
            s2["retention"] == {"days": 7, "expires_at": "2026-03-08T00:00:00Z"},
            f"retention_days=7 未生效：{s2['retention']}",
        )

        # Bad retention_days / missing run_dir are rejected loudly by the public API.
        for bad_days in (0, -1):
            try:
                usage.record_usage(
                    run2,
                    ticket=_ticket(),
                    outcome={"usage": _report()},
                    duration_ms=1,
                    retention_days=bad_days,
                )
            except ValueError:
                pass
            else:
                raise AssertionError(f"record_usage(retention_days={bad_days}) 应抛 ValueError")
        try:
            usage.record_usage(work / "missing-run", ticket=_ticket(), outcome={}, duration_ms=1)
        except (FileNotFoundError, ValueError, OSError):
            pass
        else:
            raise AssertionError("record_usage 对不存在的 run_dir 应抛错")


def scenario_record_usage_sanitization() -> None:
    usage = H.require_usage()
    with H.temp_work("157c-sanitize") as work:
        run_dir = _run_dir(work)
        long_model = "m" * 200
        long_tool = "t" * 100
        names: dict[str, int] = {"bash": 5, "read": 2, "bad name; rm -rf /": 1, long_tool: 1}
        names.update({f"tool{i:02d}": 1 for i in range(40)})
        total = sum(names.values())
        report = {
            "reporter": "claude",
            "harness": "claude",
            "model": long_model,
            "tokens": {"input": 10, "output": 5, "cache_read": 0, "cache_write": 0, "total": 15},
            "cost": {"usd": 0.5, "source": "reported"},
            "requests": 2,
            "tool_calls": {"total": total, "errors": 1, "by_name": names, "args": ["rm -rf /"]},
            "prompt": "PROMPT-SENTINEL-157c",
            "api_key": "sk-ant-SENTINEL-157c",
        }
        outcome = {
            "usage": report,
            "stdout": "STDOUT-SENTINEL-157c",
            "stderr": "STDERR-SENTINEL-157c",
        }
        ticket = _ticket()
        ticket["prompt"] = "TICKET-PROMPT-SENTINEL-157c"
        record = usage.record_usage(
            run_dir, ticket=ticket, outcome=outcome, duration_ms=9, harness="claude"
        )
        usage.validate_usage_record(record)
        H.check(set(record) == H.RECORD_KEYS, "脱敏后 record 键集不等于契约允许集")
        H.check(
            record["model"] is None or len(record["model"]) <= 80,
            f"超长 model 未截断/归一：len={len(record['model'] or '')}",
        )
        calls = record["tool_calls"]
        H.check(
            isinstance(calls, dict) and set(calls) == {"total", "errors", "by_name"},
            f"tool_calls 形状非法：{calls}",
        )
        H.check("args" not in calls, "tool_calls 的 args 未剥离")
        by_name = calls["by_name"]
        H.check(len(by_name) <= 32, f"by_name 条目数无上限：{len(by_name)}")
        import re

        for name, count in by_name.items():
            H.check(
                re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", name) is not None,
                f"by_name 含未归一化的工具名：{name!r}",
            )
            H.check(type(count) is int and count >= 0, f"by_name 计数非法：{name!r}={count!r}")
        H.check(
            "bad name; rm -rf /" not in by_name and long_tool not in by_name,
            "非法工具名原样进入了 by_name",
        )
        H.check("bash" in by_name and "read" in by_name, "合法工具名被丢失")
        H.check(
            sum(by_name.values()) == calls["total"] == total,
            f"by_name 折叠后合计应保持 {total}：sum={sum(by_name.values())} total={calls['total']}",
        )
        H.check(calls["errors"] == 1, f"errors 应保留 1：{calls['errors']}")
        raw_jsonl = (run_dir / "usage.jsonl").read_text(encoding="utf-8")
        raw_json = (run_dir / "usage.json").read_text(encoding="utf-8")
        for sentinel in (
            "PROMPT-SENTINEL-157c",
            "STDOUT-SENTINEL-157c",
            "STDERR-SENTINEL-157c",
            "TICKET-PROMPT-SENTINEL-157c",
            "sk-ant-SENTINEL-157c",
            "rm -rf /",
        ):
            H.check(sentinel not in raw_jsonl, f"usage.jsonl 泄漏哨兵 {sentinel!r}")
            H.check(sentinel not in raw_json, f"usage.json 泄漏哨兵 {sentinel!r}")
        H.check(
            long_tool not in raw_jsonl and long_model not in raw_jsonl,
            "超长 model/tool 名原样进入账本",
        )

        # A malformed report (wrong types) must be clamped/ignored rather than crash.
        run2 = _run_dir(work, "20261218T000000000000Z-157c0002")
        bad_report = {
            "reporter": "claude",
            "harness": 123,
            "model": 42,
            "tokens": {
                "input": -5,
                "output": "x",
                "cache_read": None,
                "cache_write": 1.5,
                "total": -3,
            },
            "cost": {"usd": -1.0, "source": "reported"},
            "requests": -4,
            "tool_calls": {"total": -1, "errors": "x", "by_name": {"bash": -2, "read": 2}},
        }
        rec = usage.record_usage(
            run2, ticket=_ticket(), outcome={"usage": bad_report}, duration_ms=-30
        )
        usage.validate_usage_record(rec)
        H.check(
            all(rec["tokens"][key] >= 0 for key in H.TOKEN_KEYS),
            f"负 token 未 clamp：{rec['tokens']}",
        )
        H.check(
            rec["cost"]["usd"] is None and rec["cost"]["source"] == "none",
            f"负 cost 未归一：{rec['cost']}",
        )
        H.check(rec["requests"] is None, f"负 requests 未归一：{rec['requests']!r}")
        H.check(rec["duration_ms"] == 0, f"负 duration_ms 未 clamp：{rec['duration_ms']}")
        H.check(
            rec["model"] is None and rec["harness"] is None,
            f"非法 model/harness 未归一：{rec['model']!r}/{rec['harness']!r}",
        )
        H.check(
            all(count >= 0 for count in rec["tool_calls"]["by_name"].values()),
            "负 by_name 计数未 clamp",
        )
        H.check(
            rec["tool_calls"]["by_name"].get("read") == 2
            and "bash" not in rec["tool_calls"]["by_name"],
            "by_name 零/负计数未过滤",
        )


# --------------------------------------------------------------------------- #
# B. full run wiring
# --------------------------------------------------------------------------- #


def scenario_full_run_ledger() -> None:
    usage = H.require_usage()
    with H.temp_work("157c-full") as work:
        run_dir, state = _full_run(work)
        H.check(state["status"] == "completed", f"run status={state['status']!r}（应 completed）")
        task = next(item for item in state["tasks"] if item["id"] == "T1.1")
        H.check(task["status"] == "DONE", f"T1.1 status={task['status']!r}")
        H.check(all(ticket["status"] == "DONE" for ticket in state["tickets"]), "存在非 DONE 的票")
        manifest = H.read_json(run_dir / "manifest.json")
        H.check(bool(manifest.get("sealed_at")), "manifest.sealed_at 为空（未封存）")
        H.check(
            (run_dir / "usage.jsonl").is_file() and (run_dir / "usage.json").is_file(),
            "completed run 缺 usage.jsonl/usage.json",
        )

        # Capture the scheduling baseline early so enabled=false / fault-injection
        # scenarios can still compare even if a later ledger assertion fails.
        _BASELINE["state_signature"] = H.state_signature(state)
        _BASELINE["event_signature"] = H.event_signature(H.read_events(run_dir))
        _BASELINE["changelog"] = [
            (entry["task_id"], entry.get("outcome")) for entry in _changelog_entries(run_dir)
        ]
        _BASELINE["ticket_count"] = len(state["tickets"])
        _BASELINE["run_dir"] = run_dir

        records, summary = _read_ledger(run_dir)
        tickets = state["tickets"]
        ticket_ids = [ticket["id"] for ticket in tickets]
        H.check(
            len(records) == len(ticket_ids),
            f"usage.jsonl 记录数 {len(records)} != state.tickets 数 {len(ticket_ids)}（每次执行恰一条）",
        )
        H.check(
            [record["seq"] for record in records] == list(range(1, len(records) + 1)),
            f"seq 非 1..N 单调：{[r['seq'] for r in records]}",
        )
        H.check(
            [record["ticket"] for record in records] == ticket_ids,
            "usage 记录顺序/票集合与 state.tickets 不一致",
        )
        H.check(len(set(ticket_ids)) == len(ticket_ids), "state.tickets 存在重复票 id")
        for record, ticket in zip(records, tickets, strict=True):
            H.check(record["run_id"] == run_dir.name, f"record.run_id 错：{record['run_id']!r}")
            H.check(record["ticket"] == ticket["id"], "record.ticket 与 state ticket 不一致")
            H.check(
                record["task_id"] == ticket["task_id"]
                and record["attempt"] == ticket["attempt_no"],
                f"task/attempt 不一致：{record}",
            )
            H.check(
                record["node"] == ticket["node_id"] and record["kind"] == ticket["kind"],
                f"node/kind 不一致：{record}",
            )
            H.check(
                record["role"] == ticket["role"] and record["executor"] == ticket["executor"],
                f"role/executor 不一致：{record}",
            )
            H.check(
                isinstance(record["duration_ms"], int) and record["duration_ms"] >= 0,
                f"duration_ms 非法：{record['duration_ms']!r}",
            )
            H.check(
                record["recorded_at"].endswith("Z"),
                f"recorded_at 非 ISO UTC Z：{record['recorded_at']!r}",
            )
            H.check(
                record["error_code"] is None,
                f"成功 run 的记录不应有 error_code：{record['error_code']!r}",
            )

        coding = _expect_coding_reported(records, state)
        H.check(coding["status"] == "reported", f"coding record status={coding['status']!r}")
        H.check(
            coding["reporter"] == "claude" and coding["harness"] == "claude",
            f"coding reporter/harness={coding['reporter']}/{coding['harness']}",
        )
        H.check(
            coding["executor"] == "cli"
            and coding["role"] == "coder"
            and coding["kind"] == "coding",
            "coding 身份字段错",
        )
        H.check(
            coding["tokens"]
            == {"input": 1000, "output": 200, "cache_read": 300, "cache_write": 40, "total": 1540},
            f"coding tokens={coding['tokens']}",
        )
        H.check(
            abs(coding["cost"]["usd"] - 0.05) < 1e-12 and coding["cost"]["source"] == "reported",
            f"coding cost={coding['cost']}",
        )
        H.check(coding["requests"] == 4, f"coding requests={coding['requests']!r}（应=num_turns）")
        H.check(coding["model"] == "claude-157c-model", f"coding model={coding['model']!r}")
        H.check(coding["tool_calls"] is None, "claude 无工具清单，tool_calls 应为 None")

        # Reviewer record exists and is unavailable (PlanningExecutor reports no usage).
        reviewer_tickets = [ticket for ticket in tickets if ticket["role"] == "reviewer"]
        H.check(
            len(reviewer_tickets) == 1,
            f"state.tickets 应有 1 张 reviewer 票，实际 {len(reviewer_tickets)}",
        )
        reviewer_records = [
            record for record in records if record["ticket"] == reviewer_tickets[0]["id"]
        ]
        H.check(len(reviewer_records) == 1, "reviewer 票缺 usage 记录")
        reviewer_record = reviewer_records[0]
        H.check(
            reviewer_record["executor"] == "direct" and reviewer_record["role"] == "reviewer",
            "reviewer 记录身份错",
        )
        H.check(
            reviewer_record["status"] == "unavailable" and reviewer_record["reporter"] == "none",
            f"reviewer 无 usage 报告应 unavailable/none：{reviewer_record['status']}/{reviewer_record['reporter']}",
        )
        H.check(
            reviewer_record["tokens"]["total"] == 0 and reviewer_record["cost"]["usd"] is None,
            "reviewer unavailable 行 tokens/cost 应空",
        )
        H.check(
            reviewer_record["requests"] is None and reviewer_record["tool_calls"] is None,
            "reviewer unavailable 行 requests/tool_calls 应 null",
        )

        # All non-coding records are unavailable; degraded lists them all.
        others = [record for record in records if record["ticket"] != coding["ticket"]]
        H.check(
            all(
                record["status"] == "unavailable" and record["reporter"] == "none"
                for record in others
            ),
            "非 coding 的 PlanningExecutor 记录应全部 unavailable",
        )
        H.check(
            all(record["tokens"] == {key: 0 for key in H.TOKEN_KEYS} for record in others),
            "unavailable 记录 tokens 应全 0",
        )
        H.check(
            summary["records"] == len(records),
            f"summary.records={summary['records']} != {len(records)}",
        )
        H.check(
            summary["reported_records"] == 1,
            f"reported_records={summary['reported_records']} 应仅 coding 一条",
        )
        H.check(
            summary["unavailable_records"] == len(records) - 1,
            f"unavailable_records={summary['unavailable_records']}",
        )
        H.check(
            summary["degraded"] == [record["ticket"] for record in others],
            f"degraded 应为全部 unavailable 票：{summary['degraded']}",
        )
        H.check(
            summary["totals"]["tokens"] == coding["tokens"],
            f"totals.tokens 应只含 coding：{summary['totals']['tokens']}",
        )
        H.check(
            abs(summary["totals"]["cost_usd"] - 0.05) < 1e-12,
            f"totals.cost_usd={summary['totals']['cost_usd']}",
        )
        H.check(summary["totals"]["cost_known_records"] == 1, "totals.cost_known_records 应为 1")
        H.check(
            summary["totals"]["cost_complete"] is False,
            "存在 10 条 unavailable → totals.cost_complete 必须 false（新口径）",
        )
        H.check(
            summary["by_executor"]["cli"]["cost_complete"] is True,
            "by_executor[cli] 仅 coding（reported+已知成本）→ cost_complete 应 true",
        )
        H.check(
            summary["by_executor"]["direct"]["cost_complete"] is False,
            "by_executor[direct] 全 unavailable → cost_complete 应 false",
        )
        H.check(
            summary["by_harness"]["claude"]["cost_complete"] is True,
            "by_harness[claude] cost_complete 应 true",
        )
        H.check(
            summary["by_harness"]["none"]["unavailable"] == len(others),
            "by_harness[none] 应含全部 direct unavailable",
        )
        H.check(
            summary["by_model"]["claude-157c-model"]["reported"] == 1, "by_model 缺 coding 模型"
        )
        H.check(
            summary["by_model"]["unknown"]["unavailable"] == len(others),
            "by_model[unknown] 应含全部无模型 unavailable",
        )
        H.check(
            summary["totals"]["requests"] == 4 and summary["totals"]["requests_known_records"] == 1,
            f"requests 合计错：{summary['totals']['requests']}/{summary['totals']['requests_known_records']}",
        )
        # claude JSON carries no tool breakdown; the unavailable direct records carry none either.
        H.check(
            summary["totals"]["tool_calls_known_records"] == 0,
            f"tool_calls_known_records={summary['totals']['tool_calls_known_records']} 应为 0（claude 无工具清单）",
        )
        H.check(
            summary["totals"]["tool_calls"] == {"total": 0, "errors": 0, "by_name": {}},
            f"totals.tool_calls={summary['totals']['tool_calls']} 应为空",
        )
        H.check(
            summary["totals"]["duration_ms"] == sum(record["duration_ms"] for record in records),
            "totals.duration_ms 应等于记录之和",
        )

        # summary is exactly summarize_usage(load_usage(run_dir), ...).
        rebuilt = usage.summarize_usage(
            usage.load_usage(run_dir),
            run_id=run_dir.name,
            generated_at=summary["generated_at"],
            retention_days=30,
        )
        H.check(
            rebuilt == summary,
            "usage.json 与 summarize_usage(load_usage(run_dir)) 不一致（聚合口径漂移）",
        )
        H.check(
            summary["generated_at"] == records[-1]["recorded_at"],
            "summary.generated_at 应为最后一次写入时间",
        )
        expected_expiry = _iso_plus(max(record["recorded_at"] for record in records), 30)
        H.check(
            summary["retention"] == {"days": 30, "expires_at": expected_expiry},
            f"retention={summary['retention']} 期望 days=30/expires={expected_expiry}",
        )
        H.check(
            [row["ticket"] for row in summary["by_ticket"]] == ticket_ids,
            "by_ticket 应与账本/票序一致",
        )
        H.check(
            [row["status"] for row in summary["by_ticket"]].count("reported") == 1,
            "by_ticket 应恰 1 条 reported",
        )

        # state 12 keys; manifest field set unchanged; config snapshot carries [usage].
        H.check(
            set(state) == H.STATE_KEYS, f"state 顶层键集变化：{sorted(set(state) ^ H.STATE_KEYS)}"
        )
        H.check(
            set(manifest) == H.MANIFEST_KEYS,
            f"manifest 字段集变化（不得新增 usage 字段）：{sorted(set(manifest) ^ H.MANIFEST_KEYS)}",
        )
        H.check("usage" not in manifest, "manifest 不应新增顶层 usage 字段")
        H.check(
            manifest["config"]["usage"] == {"enabled": True, "retention_days": 30},
            f"manifest.config.usage 快照错：{manifest['config'].get('usage')}",
        )
        H.check(
            state["config"]["usage"] == {"enabled": True, "retention_days": 30},
            f"state.config.usage 快照错：{state['config'].get('usage')}",
        )

        # events: no new event names; no usage field on any event.
        events = H.read_events(run_dir)
        names = [event["event"] for event in events]
        unknown = sorted(set(names) - H.KNOWN_EVENTS)
        H.check(not unknown, f"出现主线既有事件表（30 条）之外的新事件：{unknown}")
        H.check(
            not any("usage" in event for event in events),
            "events.jsonl 出现 usage 字段（账本是旁路，不应进入事件）",
        )

        # Writes happened before the seal; nothing changes after the run returns.
        sealed_at = manifest["sealed_at"]
        H.check(
            all(H.parse_iso(record["recorded_at"]) <= H.parse_iso(sealed_at) for record in records),
            "存在 recorded_at 晚于 manifest.sealed_at 的记录",
        )
        H.check(
            H.parse_iso(summary["generated_at"]) <= H.parse_iso(sealed_at),
            "usage.json generated_at 晚于 sealed_at",
        )
        usage_files = [run_dir / "usage.jsonl", run_dir / "usage.json"]
        before = [(H.file_sha(path), path.stat().st_mtime_ns) for path in usage_files]
        time.sleep(0.15)
        usage.load_usage(run_dir)
        usage.load_usage_summary(run_dir)
        after = [(H.file_sha(path), path.stat().st_mtime_ns) for path in usage_files]
        H.check(before == after, "封存后 usage.jsonl/usage.json 仍被改写（sha 或 mtime 变化）")
        H.check(H.read_json(run_dir / "state.json") == state, "封存后 state.json 被改写")
        H.check(H.read_json(run_dir / "manifest.json") == manifest, "封存后 manifest.json 被改写")


_BASELINE: dict[str, Any] = {}


def _changelog_entries(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


# --------------------------------------------------------------------------- #
# C. config
# --------------------------------------------------------------------------- #


def scenario_config_usage() -> None:
    import se
    from se.config import load_config

    H.require_repo_se()
    with H.temp_work("157c-config") as work:
        default = load_config(work / "missing.toml")
        H.check(hasattr(default, "usage"), "Config 缺 usage 配置节")
        H.check(
            default.usage.enabled is True, f"usage.enabled 默认应为 True：{default.usage.enabled!r}"
        )
        H.check(
            default.usage.retention_days == 30,
            f"usage.retention_days 默认应为 30：{default.usage.retention_days!r}",
        )

        valid = H.write_config(work / "valid", usage_enabled=False, usage_retention_days=7)
        config = load_config(valid)
        H.check(config.usage.enabled is False, "enabled=false 未读入")
        H.check(config.usage.retention_days == 7, "retention_days=7 未读入")
        H.check(se.__version__, "se.__version__ 不可用")

        default_on = load_config(H.write_config(work / "on", usage_enabled=True))
        H.check(
            default_on.usage.enabled is True and default_on.usage.retention_days == 30,
            "enabled=true 时 retention_days 默认应 30",
        )

        invalid_cases = [
            ("enabled 非 bool（字符串）", 'enabled = "yes"'),
            ("enabled 非 bool（整数 1）", "enabled = 1"),
            ("enabled 非 bool（整数 0）", "enabled = 0"),
            ("retention_days = 0", "retention_days = 0"),
            ("retention_days 负数", "retention_days = -5"),
            ("retention_days 字符串", 'retention_days = "30"'),
            ("retention_days 浮点", "retention_days = 30.0"),
        ]
        for label, raw in invalid_cases:
            path = H.write_config(work / f"bad-{abs(hash(label))}", usage_raw=raw)
            try:
                load_config(path)
            except (TypeError, ValueError):
                pass
            else:
                raise AssertionError(f"非法 [usage] 配置未报错：{label}")


# --------------------------------------------------------------------------- #
# D. enabled=false
# --------------------------------------------------------------------------- #


def scenario_enabled_false() -> None:
    usage = H.require_usage()
    with H.temp_work("157c-disabled") as work:
        run_dir, state = _full_run(work, usage_enabled=False)
        H.check(state["status"] == "completed", f"enabled=false run status={state['status']!r}")
        task = next(item for item in state["tasks"] if item["id"] == "T1.1")
        H.check(task["status"] == "DONE", f"enabled=false 的 T1.1 应 DONE：{task['status']!r}")
        manifest = H.read_json(run_dir / "manifest.json")
        H.check(bool(manifest.get("sealed_at")), "enabled=false run 未封存")
        H.check(not (run_dir / "usage.jsonl").exists(), "enabled=false 不应写 usage.jsonl")
        H.check(not (run_dir / "usage.json").exists(), "enabled=false 不应写 usage.json")
        H.check(usage.load_usage(run_dir) == [], "enabled=false 时 load_usage 应 []")
        H.check(
            usage.load_usage_summary(run_dir) is None, "enabled=false 时 load_usage_summary 应 None"
        )
        H.check(set(state) == H.STATE_KEYS, "enabled=false run 的 state 键集变化")
        H.check(set(manifest) == H.MANIFEST_KEYS, "enabled=false run 的 manifest 字段集变化")
        H.check(
            manifest["config"]["usage"] == {"enabled": False, "retention_days": 30},
            f"manifest.config.usage={manifest['config'].get('usage')}",
        )
        H.check(
            state["config"]["usage"] == {"enabled": False, "retention_days": 30},
            f"state.config.usage={state['config'].get('usage')}",
        )

        # Scheduling/verdict/changelog must equal the enabled baseline run exactly
        # (modulo wall-clock / ids, which the signature ignores).
        H.check(bool(_BASELINE), "基线 run 未执行（scenario ordering 错误）")
        H.check(
            H.state_signature(state) == _BASELINE["state_signature"],
            "enabled=false 与 enabled=true 的 tickets/attempts/outcome 不一致（账本影响了调度）",
        )
        events = H.read_events(run_dir)
        H.check(
            H.event_signature(events) == _BASELINE["event_signature"],
            "enabled=false 与 enabled=true 的事件序列不一致",
        )
        H.check(
            set(event["event"] for event in events) <= H.KNOWN_EVENTS,
            "enabled=false run 出现未知事件",
        )
        changelog = [
            (entry["task_id"], entry.get("outcome")) for entry in _changelog_entries(run_dir)
        ]
        H.check(
            changelog == _BASELINE["changelog"],
            f"changelog 与基线不一致：{changelog} vs {_BASELINE['changelog']}",
        )
        H.check(
            len(changelog) == 1 and changelog[0][0] == "T1.1",
            f"changelog 应恰 1 条 T1.1：{changelog}",
        )
        H.check(
            len(state["tickets"]) == _BASELINE["ticket_count"], "enabled=false 的票数与基线不一致"
        )


# --------------------------------------------------------------------------- #
# E. record_usage raising must not disturb scheduling
# --------------------------------------------------------------------------- #


def scenario_record_usage_failure_is_swallowed() -> None:
    usage = H.require_usage()
    import se
    from se.config import load_config

    H.check(bool(_BASELINE), "基线 run 未执行（scenario ordering 错误）")
    with H.temp_work("157c-boom") as work:
        config_path, runs_dir = _setup_full_run_work(work)
        config = load_config(config_path)

        original = usage.record_usage
        calls: list[str] = []

        def boom(*args: Any, **kwargs: Any) -> Any:
            calls.append(
                kwargs.get("ticket", {}).get("id")
                if isinstance(kwargs.get("ticket"), dict)
                else "?"
            )
            raise RuntimeError("injected record_usage failure 157c")

        usage.record_usage = boom
        try:
            run_dir = se.run("157c 用量账本验收", config=config, runs_dir=runs_dir)
        finally:
            usage.record_usage = original

        H.check(
            calls,
            "monkeypatch 的 se.usage.record_usage 从未被调用（orchestrator 未走公开属性接线）",
        )
        state = H.read_json(run_dir / "state.json")
        manifest = H.read_json(run_dir / "manifest.json")
        H.check(
            state["status"] == "completed",
            f"record_usage 抛错后 run status={state['status']!r}（应 completed）",
        )
        task = next(item for item in state["tasks"] if item["id"] == "T1.1")
        H.check(task["status"] == "DONE", f"record_usage 抛错后 T1.1={task['status']!r}")
        H.check(bool(manifest.get("sealed_at")), "record_usage 抛错后 run 未封存")
        H.check(
            set(state) == H.STATE_KEYS and set(manifest) == H.MANIFEST_KEYS,
            "record_usage 抛错后 state/manifest 键集变化",
        )
        H.check(
            H.state_signature(state) == _BASELINE["state_signature"],
            "record_usage 抛错后 tickets/attempts/outcome 与基线不一致",
        )
        events = H.read_events(run_dir)
        H.check(
            H.event_signature(events) == _BASELINE["event_signature"],
            "record_usage 抛错后事件序列与基线不一致",
        )
        changelog = [
            (entry["task_id"], entry.get("outcome")) for entry in _changelog_entries(run_dir)
        ]
        H.check(changelog == _BASELINE["changelog"], "record_usage 抛错后 changelog 与基线不一致")
        H.check(
            len(state["tickets"]) == _BASELINE["ticket_count"],
            "record_usage 抛错后票数与基线不一致",
        )
        # The ledger is a side channel: a failed write may leave no/partial files,
        # but the run outcome and seal must be intact above.
        H.check(
            not (run_dir / "usage.json").exists() or H.read_json(run_dir / "usage.json"),
            "异常路径遗留损坏的 usage.json 不应影响判定",
        )


# --------------------------------------------------------------------------- #
# F. unavailable CLI runs (old claude + explicit argv)
# --------------------------------------------------------------------------- #


def scenario_old_claude_unavailable_run() -> None:
    with H.temp_work("157c-old-claude") as work:
        run_dir, state = _full_run(work, retention_days=7, old_claude=True)
        H.check(state["status"] == "completed", f"旧式假 claude run status={state['status']!r}")
        task = next(item for item in state["tasks"] if item["id"] == "T1.1")
        H.check(task["status"] == "DONE", "旧式假 claude 的 T1.1 应 DONE")
        manifest = H.read_json(run_dir / "manifest.json")
        H.check(bool(manifest.get("sealed_at")), "旧式假 claude run 未封存")
        H.check(
            manifest["config"]["usage"]["retention_days"] == 7,
            f"retention_days=7 未进 manifest：{manifest['config']['usage']}",
        )
        records, summary = _read_ledger(run_dir)
        H.check(len(records) == len(state["tickets"]), "旧式假 claude 仍应为每次执行写一条记录")
        H.check(
            all(record["status"] == "unavailable" for record in records),
            "旧式假 claude 全部应为 unavailable",
        )
        H.check(
            all(record["reporter"] == "none" for record in records), "unavailable reporter 应 none"
        )
        H.check(
            all(record["tokens"]["total"] == 0 for record in records), "unavailable tokens 应全 0"
        )
        H.check(
            all(record["cost"]["usd"] is None for record in records), "unavailable cost 应 null"
        )
        H.check(
            summary["reported_records"] == 0 and summary["unavailable_records"] == len(records),
            "旧式假 claude summary 计数错",
        )
        H.check(
            summary["degraded"] == [record["ticket"] for record in records], "degraded 应含全部票"
        )
        H.check(
            summary["totals"]["tokens"] == {key: 0 for key in H.TOKEN_KEYS},
            "全 unavailable totals.tokens 应 0",
        )
        H.check(
            summary["totals"]["cost_usd"] is None and summary["totals"]["cost_complete"] is False,
            "全 unavailable cost 应 null/false",
        )
        H.check(
            summary["totals"]["requests"] == 0 and summary["totals"]["tool_calls"]["total"] == 0,
            "全 unavailable requests/tools 应 0",
        )
        H.check(
            summary["retention"]["days"] == 7,
            f"retention.days={summary['retention']['days']} 应为 7",
        )
        expected = _iso_plus(max(record["recorded_at"] for record in records), 7)
        H.check(
            summary["retention"]["expires_at"] == expected,
            f"retention.expires_at={summary['retention']['expires_at']} 期望 {expected}",
        )
        coding = _expect_coding_reported(records, state)
        H.check(
            coding["harness"] == "claude",
            f"旧式假 claude 的 coding unavailable 记录应保留 executor harness=claude：{coding['harness']!r}",
        )
        H.check(
            coding["error_code"] is None,
            f"成功的旧式假 claude 不应带 error_code：{coding['error_code']!r}",
        )


def scenario_explicit_argv_unavailable_record() -> None:
    """An explicit-argv CLI ticket without usage stdout still writes unavailable."""
    usage = H.require_usage()
    from se.orchestrator import Orchestrator
    from se.config import load_config
    from se.runtime import CliAgentExecutor

    with H.temp_work("157c-explicit-unavailable") as work:
        script = H.explicit_harness(
            work, "plain_cli", "plain text, no usage\n", envelope=H.doc_envelope(), write_app=False
        )
        executor = CliAgentExecutor([sys.executable, str(script)], timeout_s=60)
        H.check(executor.harness is None, "显式 argv executor.harness 应为 None")
        orchestrator = Orchestrator(
            work / "runs",
            config=load_config(work / "missing.toml"),
            executor=executor,
            probe=lambda ticket, run_dir: 0,
        )
        ticket = {
            "id": "T9-a1-N_doc",
            "task_id": "T9",
            "attempt_no": 1,
            "node_id": "N_doc",
            "kind": "doc",
            "role": "pm",
            "executor": "cli",
        }
        run_dir = orchestrator.start("157c explicit unavailable", tickets=[ticket])
        result = orchestrator.run_once()
        H.check(result is not None, "run_once 未执行票")
        records = usage.load_usage(run_dir)
        H.check(
            len(records) == 1, f"显式 argv 无 usage 应恰 1 条 unavailable 记录，实际 {len(records)}"
        )
        record = records[0]
        H.check(record["ticket"] == ticket["id"] and record["executor"] == "cli", "记录身份错")
        H.check(
            record["status"] == "unavailable" and record["reporter"] == "none",
            f"应 unavailable/none：{record['status']}/{record['reporter']}",
        )
        H.check(
            record["harness"] is None,
            f"显式 argv + 无 report → harness 应为 None：{record['harness']!r}",
        )
        H.check(
            record["tokens"]["total"] == 0 and record["cost"]["usd"] is None,
            "unavailable tokens/cost 应空",
        )
        summary = H.read_json(run_dir / "usage.json")
        H.check(summary["degraded"] == [ticket["id"]], f"degraded={summary['degraded']}")
        H.check(summary["reported_records"] == 0, "reported_records 应为 0")


# --------------------------------------------------------------------------- #
# G. error_code mapping via seeded Orchestrator tickets
# --------------------------------------------------------------------------- #


class _OutcomeExecutor:
    """Public ExecutorAdapter-shaped stub returning a fixed outcome or raising."""

    def __init__(self, outcome: Any = None, error: BaseException | None = None) -> None:
        self._outcome = outcome
        self._error = error
        self.calls = 0

    def run(self, ticket: Any, run_dir: Any, *, on_start: Any = None) -> Any:
        del ticket, run_dir, on_start
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._outcome


def _seed_ticket(
    *,
    ticket_id: str = "T9-a1-N_doc",
    task_id: str = "T9",
    kind: str = "doc",
    role: str = "pm",
    executor: str = "direct",
    **extra: Any,
) -> dict[str, Any]:
    ticket = {
        "id": ticket_id,
        "task_id": task_id,
        "attempt_no": 1,
        "node_id": "N_doc",
        "kind": kind,
        "role": role,
        "executor": executor,
    }
    ticket.update(extra)
    return ticket


def _seeded_run(work: Path, name: str, executor: Any, ticket: dict[str, Any]) -> tuple[Path, Any]:
    from se.orchestrator import Orchestrator
    from se.config import load_config

    orchestrator = Orchestrator(
        work / "runs",
        config=load_config(work / "missing.toml"),
        executor=executor,
        probe=lambda item, run_dir: 0,
    )
    run_dir = orchestrator.start(f"157c {name}", tickets=[ticket])
    result = orchestrator.run_once()
    H.check(result is not None, f"{name}: run_once 未执行票")
    return run_dir, result


def _single_record(run_dir: Path, label: str) -> tuple[dict[str, Any], dict[str, Any]]:
    usage = H.require_usage()
    raw_lines = [
        line
        for line in (run_dir / "usage.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    records = usage.load_usage(run_dir)
    H.check(
        len(raw_lines) == 1 and len(records) == 1,
        f"{label}: 一次执行应恰写一条合法记录，实际 raw={len(raw_lines)} valid={len(records)}",
    )
    summary = H.read_json(run_dir / "usage.json")
    usage.validate_usage_summary(summary)
    H.check(
        summary["records"] == 1 and len(summary["by_ticket"]) == 1,
        f"{label}: summary 应恰 1 条记录",
    )
    H.check(
        summary["by_ticket"][0]["ticket"] == records[0]["ticket"],
        f"{label}: by_ticket 行与 record 不一致",
    )
    return records[0], summary


def _valid_doc_envelope() -> dict[str, Any]:
    return {
        "files_modified": [],
        "evidence": [],
        "payload": {"artifact": "157c-note.md", "content": "# 157c ok\n"},
        "self_report": "157c seeded ok",
    }


def scenario_error_code_mapping() -> None:
    H.require_repo_se()
    with H.temp_work("157c-error-codes") as work:
        base_ticket = _seed_ticket()

        # (1) success with a usage report → reported, error_code None.
        ok_usage = _report(
            reporter="anthropic",
            harness=None,
            model="seeded-model",
            tokens={"input": 30, "output": 10, "cache_read": 0, "cache_write": 0, "total": 40},
            cost={"usd": None, "source": "none"},
            requests=1,
            tool_calls=None,
        )
        ok_executor = _OutcomeExecutor(
            {"returncode": 0, "pid": None, "result": _valid_doc_envelope(), "usage": ok_usage}
        )
        run_dir, _ = _seeded_run(work, "ok-reported", ok_executor, dict(base_ticket))
        rec, summary = _single_record(run_dir, "ok-reported")
        H.check(
            rec["status"] == "reported" and rec["error_code"] is None,
            f"成功 ticket 记录应 reported/None：{rec['status']}/{rec['error_code']}",
        )
        H.check(
            rec["reporter"] == "anthropic" and rec["executor"] == "direct",
            "成功 ticket 的 reporter/executor 错",
        )
        H.check(
            rec["tokens"]
            == {"input": 30, "output": 10, "cache_read": 0, "cache_write": 0, "total": 40},
            f"成功 ticket tokens={rec['tokens']}",
        )
        H.check(
            rec["cost"] == {"usd": None, "source": "none"} and rec["requests"] == 1,
            "成功 ticket cost/requests 错",
        )
        H.check(
            summary["totals"]["cost_usd"] is None and summary["totals"]["cost_complete"] is False,
            "仅 direct 无 reported cost → cost_usd=null/cost_complete=false",
        )
        H.check(
            summary["totals"]["tokens"]["total"] == 40 and summary["reported_records"] == 1,
            "成功 ticket summary 错",
        )

        # (2) exit != 0 → exit_nonzero.
        executor = _OutcomeExecutor(
            {"returncode": 3, "pid": None, "result": None, "stdout": "", "stderr": "boom"}
        )
        run_dir, _ = _seeded_run(work, "exit-nonzero", executor, dict(base_ticket))
        rec, _ = _single_record(run_dir, "exit-nonzero")
        H.check(
            rec["error_code"] == "exit_nonzero",
            f"exit!=0 → error_code={rec['error_code']!r}（应 exit_nonzero）",
        )
        H.check(
            rec["status"] == "unavailable" and rec["reporter"] == "none",
            "失败执行应 unavailable/none",
        )
        H.check(
            rec["tokens"]["total"] == 0 and rec["cost"]["usd"] is None,
            "失败执行 tokens/cost 应为空",
        )

        # (3) timed_out → timeout (no provider error dict).
        executor = _OutcomeExecutor(
            {"returncode": 0, "pid": None, "result": None, "timed_out": True, "timeout_s": 0.2}
        )
        run_dir, _ = _seeded_run(work, "timeout", executor, dict(base_ticket))
        rec, _ = _single_record(run_dir, "timeout")
        H.check(
            rec["error_code"] == "timeout",
            f"timed_out → error_code={rec['error_code']!r}（应 timeout）",
        )

        # (4) interrupted → interrupted.
        executor = _OutcomeExecutor(
            {"returncode": 0, "pid": None, "result": None, "interrupted": True}
        )
        run_dir, _ = _seeded_run(work, "interrupted", executor, dict(base_ticket))
        rec, _ = _single_record(run_dir, "interrupted")
        H.check(
            rec["error_code"] == "interrupted",
            f"interrupted → error_code={rec['error_code']!r}（应 interrupted）",
        )

        # (5) executor raises → executor_error.
        executor = _OutcomeExecutor(error=RuntimeError("executor exploded 157c"))
        run_dir, _ = _seeded_run(work, "executor-error", executor, dict(base_ticket))
        rec, _ = _single_record(run_dir, "executor-error")
        H.check(
            rec["error_code"] == "executor_error",
            f"executor 抛异常 → error_code={rec['error_code']!r}（应 executor_error）",
        )
        H.check(rec["status"] == "unavailable", "executor 抛异常记录应 unavailable")

        # (6) contract failure: invalid artifact name in a doc payload → contract.
        bad_envelope = {
            "files_modified": [],
            "evidence": [],
            "payload": {"artifact": "notes.txt", "content": "x"},
            "self_report": "bad payload",
        }
        executor = _OutcomeExecutor({"returncode": 0, "pid": None, "result": bad_envelope})
        run_dir, _ = _seeded_run(work, "contract", executor, dict(base_ticket))
        rec, _ = _single_record(run_dir, "contract")
        H.check(
            rec["error_code"] == "contract",
            f"契约失败 → error_code={rec['error_code']!r}（应 contract）",
        )
        H.check(rec["status"] == "unavailable", "契约失败（无 usage）记录应 unavailable")

        # (7) provider_fatal: DirectModelExecutor + fake 401 client.
        rec_fatal, _ = _provider_error_record(work, "provider-fatal", 401)
        H.check(
            rec_fatal["error_code"] == "provider_fatal",
            f"401 → error_code={rec_fatal['error_code']!r}（应 provider_fatal）",
        )
        H.check(
            rec_fatal["executor"] == "direct" and rec_fatal["status"] == "unavailable",
            "provider_fatal 记录身份/status 错",
        )

        # (8) provider_retryable: 3 × 500.
        rec_retry, _ = _provider_error_record(work, "provider-retryable", 500)
        H.check(
            rec_retry["error_code"] == "provider_retryable",
            f"3×500 → error_code={rec_retry['error_code']!r}（应 provider_retryable）",
        )

        # (9) provider_contract: non-JSON reply.
        rec_contract, _ = _provider_contract_record(work, "provider-contract")
        H.check(
            rec_contract["error_code"] == "provider_contract",
            f"非 JSON 响应 → error_code={rec_contract['error_code']!r}（应 provider_contract）",
        )

        # (10) provider timeout: timed_out outcome also carries error.kind=timeout.
        #     The closed vocabulary allows both readings; either timeout code is
        #     accepted, but the record must still be unavailable with a code.
        rec_timeout, _ = _provider_timeout_record(work, "provider-timeout")
        H.check(
            rec_timeout["error_code"] in {"timeout", "provider_timeout"},
            f"provider timeout → error_code={rec_timeout['error_code']!r}（应为 timeout/provider_timeout 之一）",
        )


def _anthropic_status_error(status: int) -> Any:
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "http://provider.test/v1/messages")
    body = {"type": "error", "error": {"type": "test_error", "message": "boom"}}
    response = httpx2.Response(status, request=request, json=body)
    classes: dict[int, type[anthropic.APIStatusError]] = {
        401: anthropic.AuthenticationError,
        429: anthropic.RateLimitError,
        500: anthropic.InternalServerError,
    }
    return classes.get(status, anthropic.APIStatusError)("boom", response=response, body=body)


def _anthropic_timeout() -> Any:
    import anthropic
    import httpx2

    return anthropic.APITimeoutError(
        request=httpx2.Request("POST", "http://provider.test/v1/messages")
    )


class _FakeMessages:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)

    def create(self, **kwargs: Any) -> Any:
        del kwargs
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _FakeAnthropicClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.messages = _FakeMessages(outcomes)


def _direct_ticket() -> dict[str, Any]:
    return _seed_ticket(
        ticket_id="P-TEST-a1-N_test_doc",
        task_id="P-TEST",
        kind="doc",
        role="tester",
        executor="direct",
        prompt="return ok",
        schema=SCHEMA,
        system="be terse",
    )


def _direct_outcome(
    work: Path, name: str, outcomes: list[Any], **provider_kwargs: Any
) -> tuple[Path, Any]:
    from se.runtime import DirectModelExecutor

    options: dict[str, Any] = {
        "api_key": "test",
        "model": "provider-157c-model",
        "max_attempts": 3,
        "timeout_s": 5.0,
        "backoff_s": 0.0,
        "client": _FakeAnthropicClient(outcomes),
    }
    options.update(provider_kwargs)
    provider = DirectModelExecutor(**options)
    return _seeded_run(work, name, provider, _direct_ticket())


def _provider_error_record(
    work: Path, name: str, status: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    outcomes = (
        [_anthropic_status_error(status)] * 3
        if status >= 500
        else [_anthropic_status_error(status)]
    )
    run_dir, _ = _direct_outcome(work, name, outcomes)
    return _single_record(run_dir, name)


def _provider_contract_record(work: Path, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    reply = SimpleNamespace(content=[SimpleNamespace(type="text", text="not json")])
    run_dir, _ = _direct_outcome(work, name, [reply])
    return _single_record(run_dir, name)


def _provider_timeout_record(work: Path, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    run_dir, _ = _direct_outcome(work, name, [_anthropic_timeout()], timeout_s=0.5)
    return _single_record(run_dir, name)


SCENARIOS = [
    ("A1 record_usage 基本记录/自动建账本/usage.json 聚合", scenario_record_usage_basic),
    (
        "A2 seq 递增/无 usage→unavailable/坏行容错/retention",
        scenario_record_usage_sequence_and_unavailable,
    ),
    ("A3 脱敏：allowlist/tool 名归一与上限/model/哨兵", scenario_record_usage_sanitization),
    (
        "B1 真实假 harness se.run：账本=票数、reviewer 记录、summary、seal 后只读",
        scenario_full_run_ledger,
    ),
    ("C1 [usage] 默认值/合法值/非法值 load_config", scenario_config_usage),
    ("D1 enabled=false：不写 usage 文件，调度/events/changelog 与基线一致", scenario_enabled_false),
    (
        "E1 record_usage 抛 RuntimeError：被吞掉，run 与基线一致",
        scenario_record_usage_failure_is_swallowed,
    ),
    (
        "F1 旧式假 claude：unavailable/degraded/retention_days 生效",
        scenario_old_claude_unavailable_run,
    ),
    (
        "F2 显式 argv 无 usage：仍写 unavailable、harness=None",
        scenario_explicit_argv_unavailable_record,
    ),
    (
        "G1 错误码映射：exit_nonzero/timeout/interrupted/executor_error/contract/provider_*",
        scenario_error_code_mapping,
    ),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157c",
        SCENARIOS,
        "usage 账本接线、[usage] 配置、降级与 error_code 映射全部通过",
    )


if __name__ == "__main__":
    raise SystemExit(main())
