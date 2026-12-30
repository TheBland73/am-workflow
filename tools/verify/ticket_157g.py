#!/usr/bin/env python3
"""#157g 独立验收（D-098）：用量观测端到端综合验收。

一次假 CLI harness（pi JSONL，带已知 tokens / cost / tools）跑真实 ``se.run`` 到
completed；``se usage show/export`` 查询与 usage.json 一致；direct（离线 fake SDK
client 的 Anthropic/OpenAI usage）经公开执行器 + ``record_usage`` 进账本；旧式
无 usage 假 claude 降级；``[usage] enabled=false``；``record_usage`` 注入异常不影响
调度；stdout 哨兵（密钥 / prompt / 工具参数 / 结果）不得进入 usage 文件；记录键
严格等于契约允许集；retention.expires_at 正确；真实 run 的 usage 侧车 prune
dry-run / apply / 幂等，只删已封存且过期的 usage 文件。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402

SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
SENTINELS = (
    "PROMPT-SENTINEL-157g",
    "sk-ant-APIKEY-SENTINEL-157g",
    "RESULT-SENTINEL-157g",
    "E2E-SENTINEL-157g",
    "TOOLARG-SENTINEL-157",
    "TOOLRESULT-SENTINEL-157",
)
_BASE: dict[str, Any] = {}
_WORK: Path | None = None


def _work(name: str) -> Path:
    assert _WORK is not None
    path = _WORK / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ticket(
    *,
    ticket_id: str,
    task_id: str,
    kind: str = "coding",
    role: str = "coder",
    executor: str = "cli",
    **extra: Any,
) -> dict[str, Any]:
    ticket = {
        "id": ticket_id,
        "task_id": task_id,
        "attempt_no": 1,
        "node_id": "N_code" if executor == "cli" else "N_doc",
        "kind": kind,
        "role": role,
        "executor": executor,
    }
    ticket.update(extra)
    return ticket


# --------------------------------------------------------------------------- #
# A. fake pi harness → real se.run → ledger → show/export
# --------------------------------------------------------------------------- #


def _pi_e2e_events() -> tuple[str, dict[str, Any]]:
    events, stats = H.pi_stream(requests=13, error_count=1, include_traps=True)
    for event in events:
        if event.get("type") == "message_end" and event["message"].get("role") == "assistant":
            event["message"]["content"] = [
                {
                    "type": "text",
                    "text": "PROMPT-SENTINEL-157g sk-ant-APIKEY-SENTINEL-157g RESULT-SENTINEL-157g",
                }
            ]
            break
    return H.jsonl(events), stats


def _setup_pi_run(
    work: Path, *, usage_enabled: bool | None = None, retention_days: int | None = None
) -> tuple[Path, Path]:
    stdout, stats = _pi_e2e_events()
    script = H.explicit_harness(
        work / "harness",
        "fake_pi_e2e",
        stdout,
        envelope=H.coding_envelope(self_report="E2E-SENTINEL-157g"),
        write_app=True,
    )
    config = H.write_config(
        work / "cfg",
        default="pi",
        pi_bin=sys.executable,
        pi_args=[str(script)],
        usage_enabled=usage_enabled,
        usage_retention_days=retention_days,
    )
    return config, work / "runs"


def scenario_e2e_pi_run_and_queries() -> None:
    import se
    from se.config import load_config

    usage = H.require_usage()
    work = _work("pi")
    config_path, runs_dir = _setup_pi_run(work)
    run_dir = se.run("157g 用量观测端到端验收", config=load_config(config_path), runs_dir=runs_dir)
    state = H.read_json(run_dir / "state.json")
    manifest = H.read_json(run_dir / "manifest.json")
    H.check(state["status"] == "completed", f"run status={state['status']!r}（应 completed）")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    H.check(task["status"] == "DONE", f"T1.1 status={task['status']!r}")
    H.check(all(ticket["status"] == "DONE" for ticket in state["tickets"]), "存在非 DONE 的票")
    H.check(bool(manifest.get("sealed_at")), "run 未封存")
    H.check(
        (run_dir / "usage.jsonl").is_file() and (run_dir / "usage.json").is_file(),
        "completed run 缺 usage 文件",
    )

    records, summary, raw_jsonl, raw_json = H.usage_files(run_dir)
    tickets = state["tickets"]
    ticket_ids = [ticket["id"] for ticket in tickets]
    # Capture the baseline before the detailed ledger assertions so the
    # degraded/disabled/fault-injection scenarios can still compare.
    _BASE.update(
        {
            "run_dir": run_dir,
            "runs_dir": runs_dir,
            "state": state,
            "manifest": manifest,
            "records": records,
            "summary": summary,
            "state_signature": H.state_signature(state),
            "event_signature": H.event_signature(H.read_events(run_dir)),
            "ticket_count": len(tickets),
            "changelog": [entry.get("task_id") for entry in _changelog(run_dir)],
        }
    )
    H.check(
        len(records) == len(ticket_ids),
        f"usage.jsonl 记录数 {len(records)} != state.tickets {len(ticket_ids)}",
    )
    H.check(
        [record["seq"] for record in records] == list(range(1, len(records) + 1)), "seq 非 1..N"
    )
    H.check(
        [record["ticket"] for record in records] == ticket_ids, "账本票序与 state.tickets 不一致"
    )
    usage.validate_usage_summary(summary)
    for record in records:
        usage.validate_usage_record(record)
        H.check(
            set(record) == H.RECORD_KEYS,
            f"record 键集不等于契约允许集：{sorted(set(record) ^ H.RECORD_KEYS)}",
        )
        H.check(set(record["tokens"]) == set(H.TOKEN_KEYS), f"tokens 键集非法：{record['tokens']}")
        H.check(set(record["cost"]) == {"usd", "source"}, f"cost 键集非法：{record['cost']}")
        if record["tool_calls"] is not None:
            H.check(
                set(record["tool_calls"]) == {"total", "errors", "by_name"},
                f"tool_calls 键集非法：{record['tool_calls']}",
            )
        H.check(record["run_id"] == run_dir.name, f"record.run_id={record['run_id']!r}")

    # ---- the one reported record is the coding ticket, matching the pi report.
    coding = next(record for record in records if record["kind"] == "coding")
    H.check(coding["status"] == "reported", f"coding record status={coding['status']!r}")
    H.check(
        coding["reporter"] == "pi" and coding["harness"] == "pi",
        f"coding reporter/harness={coding['reporter']}/{coding['harness']}",
    )
    H.check(coding["executor"] == "cli" and coding["role"] == "coder", "coding executor/role 错")
    H.check(coding["model"] == "pi-fixture-model", f"coding model={coding['model']!r}")
    H.check(
        coding["tokens"]
        == {
            "input": 23124,
            "output": 3916,
            "cache_read": 202752,
            "cache_write": 0,
            "total": 229792,
        },
        f"coding tokens 与 pi 报告不一致：{coding['tokens']}",
    )
    H.check(coding["requests"] == 13, f"coding requests={coding['requests']!r} 应=13")
    H.check(
        coding["tool_calls"]
        == {"total": 21, "errors": 1, "by_name": {"bash": 17, "read": 3, "write": 1}},
        f"coding tool_calls 与 pi 报告不一致：{coding['tool_calls']}",
    )
    H.check(
        abs(coding["cost"]["usd"] - 0.012345) < 1e-9 and coding["cost"]["source"] == "reported",
        f"coding cost={coding['cost']}",
    )
    H.check(coding["error_code"] is None, f"coding error_code={coding['error_code']!r}")

    others = [record for record in records if record["ticket"] != coding["ticket"]]
    H.check(
        all(record["status"] == "unavailable" for record in others),
        "direct planning/review 记录应 unavailable",
    )
    H.check(
        all(record["reporter"] == "none" and record["tokens"]["total"] == 0 for record in others),
        "unavailable 记录应为 none/0",
    )
    H.check(summary["records"] == len(records), "summary.records 错")
    H.check(
        summary["reported_records"] == 1, f"reported_records={summary['reported_records']} 应=1"
    )
    H.check(
        summary["unavailable_records"] == len(records) - 1,
        f"unavailable_records={summary['unavailable_records']}",
    )
    H.check(
        summary["degraded"] == [record["ticket"] for record in others],
        "degraded 应=全部 unavailable 票",
    )

    # ---- totals / by_ticket match the executor report item by item.
    totals = summary["totals"]
    H.check(
        totals["tokens"] == coding["tokens"], f"totals.tokens={totals['tokens']} 应=coding tokens"
    )
    H.check(
        abs(totals["cost_usd"] - 0.012345) < 1e-9,
        f"totals.cost_usd={totals['cost_usd']!r} 应=0.012345",
    )
    H.check(totals["cost_known_records"] == 1, f"cost_known_records={totals['cost_known_records']}")
    H.check(
        totals["cost_complete"] is False,
        "存在 unavailable → totals.cost_complete 必须 false（新口径）",
    )
    H.check(
        totals["requests"] == 13 and totals["requests_known_records"] == 1,
        f"requests 合计={totals['requests']}/{totals['requests_known_records']}",
    )
    H.check(
        totals["tool_calls"] == coding["tool_calls"],
        f"totals.tool_calls={totals['tool_calls']} 应=coding",
    )
    H.check(
        totals["tool_calls_known_records"] == 1,
        f"tool_calls_known_records={totals['tool_calls_known_records']}",
    )
    H.check(
        totals["duration_ms"] == sum(record["duration_ms"] for record in records),
        "totals.duration_ms 应=记录之和",
    )
    H.check(
        totals["records"] == len(records)
        and totals["reported"] == 1
        and totals["unavailable"] == len(records) - 1,
        "totals 计数错",
    )
    row = next(item for item in summary["by_ticket"] if item["ticket"] == coding["ticket"])
    for key in (
        "tokens",
        "requests",
        "duration_ms",
        "role",
        "executor",
        "harness",
        "reporter",
        "status",
        "model",
        "error_code",
    ):
        H.check(
            row[key] == coding[key],
            f"by_ticket 行 {key} 与 record 不一致：{row[key]!r} vs {coding[key]!r}",
        )
    H.check(row["cost_usd"] == coding["cost"]["usd"], "by_ticket cost_usd 与 record 不一致")
    H.check(
        row["tool_calls"] == coding["tool_calls"]["total"],
        f"by_ticket tool_calls={row['tool_calls']!r} 应为总数 21",
    )
    H.check(
        row["tool_call_errors"] == coding["tool_calls"]["errors"],
        "by_ticket tool_call_errors 应为 1",
    )
    H.check(
        summary["by_executor"]["cli"]["cost_complete"] is True,
        "by_executor[cli]（仅 coding reported+已知成本）cost_complete 应 true",
    )
    H.check(
        summary["by_executor"]["direct"]["cost_complete"] is False,
        "by_executor[direct] 全 unavailable → cost_complete false",
    )
    H.check(
        summary["by_harness"]["pi"]["reported"] == 1
        and summary["by_harness"]["pi"]["tokens"] == coding["tokens"],
        "by_harness[pi] 错",
    )
    H.check(
        summary["by_harness"]["none"]["unavailable"] == len(others),
        "by_harness[none] 应含全部 direct unavailable",
    )
    H.check(summary["by_model"]["pi-fixture-model"]["reported"] == 1, "by_model 缺 pi 模型")
    H.check(summary["by_model"]["unknown"]["unavailable"] == len(others), "by_model[unknown] 错")
    for bucket in (
        summary["by_executor"]["cli"],
        summary["by_harness"]["pi"],
        summary["by_model"]["pi-fixture-model"],
    ):
        H.check(
            bucket["tokens"] == coding["tokens"] and bucket["requests"] == 13,
            "reported 分组桶的 tokens/requests 错",
        )
        H.check(bucket["tool_calls"] == coding["tool_calls"], "reported 分组桶的 tool_calls 错")
        H.check(abs(bucket["cost_usd"] - 0.012345) < 1e-9, "reported 分组桶的 cost 错")

    # ---- retention.expires_at = max recorded_at + 30 days.
    max_recorded = max(record["recorded_at"] for record in records)
    expected_expiry = _iso(
        datetime.fromisoformat(max_recorded.replace("Z", "+00:00")) + timedelta(days=30)
    )
    H.check(
        summary["retention"] == {"days": 30, "expires_at": expected_expiry},
        f"retention={summary['retention']} 期望 days=30/expires={expected_expiry}",
    )
    H.check(
        all(
            H.parse_iso(record["recorded_at"]) <= H.parse_iso(manifest["sealed_at"])
            for record in records
        ),
        "recorded_at 晚于 sealed_at",
    )

    # ---- redaction: sentinels really were in stdout, never in usage files.
    stdout_log = run_dir / "logs" / "T1.1-a1-N_code" / "stdout.log"
    H.check(stdout_log.is_file(), "缺 coding 票 stdout.log")
    stdout_text = stdout_log.read_text(encoding="utf-8", errors="replace")
    H.check(
        "PROMPT-SENTINEL-157g" in stdout_text and "TOOLARG-SENTINEL-157" in stdout_text,
        "哨兵未出现在 stdout（fixture 未生效，脱敏断言无效）",
    )
    for raw, label in ((raw_jsonl, "usage.jsonl"), (raw_json, "usage.json")):
        for sentinel in SENTINELS:
            H.check(sentinel not in raw, f"哨兵 {sentinel!r} 泄漏进 {label}")
        for phrase in ("prompt", "stdout", "stderr", "self_report"):
            H.check(phrase not in raw, f"{label} 出现 {phrase!r} 字样（疑似泄漏非契约字段）")

    # ---- se usage show/export agree with usage.json.
    code, out, err = H.run_cli(["usage", "show", "--run", str(run_dir), "--json"])
    H.check(code == 0, f"usage show --json rc={code}: {err[:200]}")
    H.check(json.loads(out) == summary, "se usage show --run <dir> --json 与 usage.json 不一致")
    code, out, err = H.run_cli(
        ["usage", "show", "--run", run_dir.name, "--runs-dir", str(runs_dir), "--json"]
    )
    H.check(code == 0 and json.loads(out) == summary, "se usage show --run <id> --runs-dir 不一致")
    code, out, err = H.run_cli(["usage", "show", "--run", str(run_dir)])
    H.check(code == 0, f"se usage show 人类输出 rc={code}: {err[:200]}")
    human = H.strip_thousands(out)
    for needle in (
        "23124",
        "3916",
        "202752",
        "229792",
        "0.012345",
        "USD",
        "不完整",
        "requests: 13",
        "total=21",
        "errors=1",
        "bash=17",
        "read=3",
        "write=1",
        "reported 1",
        "unavailable",
        "degraded",
        "retention",
        "expires_at",
        expected_expiry,
    ):
        H.check(needle in human, f"usage show 人类输出缺 {needle!r}：\n{out}")
    code, out, err = H.run_cli(["usage", "export", "--run", str(run_dir)])
    H.check(
        code == 0 and len(out.strip().splitlines()) == 1 and json.loads(out) == summary,
        "se usage export 默认输出与 summary 不一致",
    )
    code, out, err = H.run_cli(["usage", "export", "--run", str(run_dir), "--records"])
    H.check(code == 0, f"se usage export --records rc={code}: {err[:200]}")
    exported_lines = [line for line in out.splitlines() if line.strip()]
    H.check(
        len(exported_lines) == len(records) == len(raw_jsonl.splitlines()),
        f"export --records 行数 {len(exported_lines)} != 账本 {len(records)}",
    )
    exported = [json.loads(line) for line in exported_lines]
    for record in exported:
        usage.validate_usage_record(record)
    H.check(exported == records, "export --records 内容与账本不一致")
    for raw in (out,):
        for sentinel in SENTINELS:
            H.check(sentinel not in raw, f"export 输出泄漏哨兵 {sentinel!r}")

    H.check(_BASE.get("run_dir") == run_dir, "基线采集失败")


def _changelog(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


# --------------------------------------------------------------------------- #
# B. direct providers → record_usage → ledger
# --------------------------------------------------------------------------- #


def _anthropic_status_error(status: int) -> Any:
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "http://provider.test/v1/messages")
    body = {"type": "error", "error": {"type": "test_error", "message": "boom"}}
    response = httpx2.Response(status, request=request, json=body)
    return (
        anthropic.InternalServerError("boom", response=response, body=body)
        if status >= 500
        else anthropic.APIStatusError("boom", response=response, body=body)
    )


def _openai_status_error(status: int) -> Any:
    import httpx2
    import openai

    request = httpx2.Request("POST", "http://provider.test/v1/chat/completions")
    body = {"error": {"message": "boom", "type": "test_error"}}
    response = httpx2.Response(status, request=request, json=body)
    return openai.APIStatusError("boom", response=response, body=body)


class _Messages:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def create(self, **kwargs: Any) -> Any:
        del kwargs
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _Completions:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def create(self, **kwargs: Any) -> Any:
        del kwargs
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _AnthropicClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.messages = _Messages(outcomes)


class _OpenAIClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.chat = SimpleNamespace(completions=_Completions(outcomes))


def _anthropic_reply() -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text='{"ok": true}')],
        model="anthropic-e2e-model",
        usage=SimpleNamespace(
            input_tokens=400,
            output_tokens=80,
            cache_creation_input_tokens=10,
            cache_read_input_tokens=110,
        ),
    )


def _openai_reply() -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))],
        model="openai-e2e-model",
        usage=SimpleNamespace(
            prompt_tokens=1000,
            completion_tokens=200,
            total_tokens=1200,
            prompt_tokens_details=SimpleNamespace(cached_tokens=300),
        ),
    )


def scenario_direct_providers_into_ledger() -> None:
    usage = H.require_usage()
    from se.runtime import DirectModelExecutor, OpenAICompatibleExecutor

    work = _work("direct")
    ledger_dir = work / "runs" / "20261218T000000000000Z-157gdirect"
    ledger_dir.mkdir(parents=True)
    H.write_json(ledger_dir / "manifest.json", {"run_id": ledger_dir.name, "sealed_at": None})
    H.write_json(
        ledger_dir / "state.json", {"run_id": ledger_dir.name, "seq": 1, "status": "running"}
    )
    run_logs = work / "run-artifacts"

    # Anthropic: two retryable 500s, then success on attempt 3 → requests=3.
    anthropic_client = _AnthropicClient(
        [_anthropic_status_error(500), _anthropic_status_error(500), _anthropic_reply()]
    )
    anthropic_provider = DirectModelExecutor(
        api_key="test",
        model="anthropic-e2e-model",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=anthropic_client,
    )
    ticket_a = _ticket(
        ticket_id="P-PROPOSAL-a1-N_doc",
        task_id="P-PROPOSAL",
        kind="doc",
        role="pm",
        executor="direct",
        prompt="return ok",
        schema=SCHEMA,
    )
    outcome_a = anthropic_provider.run(ticket_a, run_logs)
    H.check(outcome_a["returncode"] == 0, f"anthropic run returncode={outcome_a['returncode']}")
    report_a = outcome_a.get("usage")
    H.check(isinstance(report_a, dict), "anthropic outcome 缺 usage 报告")
    H.check(
        report_a["reporter"] == "anthropic" and report_a["harness"] is None,
        f"anthropic reporter/harness={report_a['reporter']}/{report_a['harness']}",
    )
    H.check(
        report_a["tokens"]
        == {"input": 400, "output": 80, "cache_read": 110, "cache_write": 10, "total": 600},
        f"anthropic tokens={report_a['tokens']}",
    )
    H.check(
        report_a["requests"] == 3,
        f"anthropic requests={report_a['requests']!r} 应=3（实际尝试次数）",
    )
    H.check(
        report_a["cost"] == {"usd": None, "source": "none"}, f"anthropic cost={report_a['cost']}"
    )
    H.check(report_a["tool_calls"] is None, "anthropic tool_calls 应为 None")

    # OpenAI: 429 then success → requests=2; prompt-cached → input=700, cache_read=300.
    openai_client = _OpenAIClient([_openai_status_error(429), _openai_reply()])
    openai_provider = OpenAICompatibleExecutor(
        api_key="test",
        model="openai-e2e-model",
        max_attempts=3,
        timeout_s=5.0,
        backoff_s=0.0,
        client=openai_client,
    )
    ticket_o = _ticket(
        ticket_id="P-REQUIREMENT-a1-N_doc",
        task_id="P-REQUIREMENT",
        kind="doc",
        role="pm",
        executor="direct",
        prompt="return ok",
        schema=SCHEMA,
    )
    outcome_o = openai_provider.run(ticket_o, run_logs)
    H.check(outcome_o["returncode"] == 0, f"openai run returncode={outcome_o['returncode']}")
    report_o = outcome_o.get("usage")
    H.check(isinstance(report_o, dict), "openai outcome 缺 usage 报告")
    H.check(
        report_o["reporter"] == "openai" and report_o["harness"] is None,
        f"openai reporter/harness={report_o['reporter']}/{report_o['harness']}",
    )
    H.check(
        report_o["tokens"]
        == {"input": 700, "output": 200, "cache_read": 300, "cache_write": 0, "total": 1200},
        f"openai tokens={report_o['tokens']}",
    )
    H.check(
        report_o["requests"] == 2, f"openai requests={report_o['requests']!r} 应=2（实际尝试次数）"
    )
    H.check(report_o["cost"] == {"usd": None, "source": "none"}, f"openai cost={report_o['cost']}")

    # Enter the ledger via the public record_usage.
    rec_a = usage.record_usage(
        ledger_dir,
        ticket=ticket_a,
        outcome=outcome_a,
        duration_ms=321,
        retention_days=30,
        harness=None,
    )
    rec_o = usage.record_usage(
        ledger_dir,
        ticket=ticket_o,
        outcome=outcome_o,
        duration_ms=123,
        retention_days=30,
        harness=None,
    )
    records, summary, raw_jsonl, raw_json = H.usage_files(ledger_dir)
    H.check(
        [rec["seq"] for rec in records] == [1, 2], f"direct 账本 seq={[r['seq'] for r in records]}"
    )
    H.check(records == [rec_a, rec_o], "record_usage 返回值与账本不一致")
    usage.validate_usage_summary(summary)
    for record, reporter, model, tokens, requests in (
        (rec_a, "anthropic", "anthropic-e2e-model", report_a["tokens"], 3),
        (rec_o, "openai", "openai-e2e-model", report_o["tokens"], 2),
    ):
        H.check(set(record) == H.RECORD_KEYS, "direct record 键集不等于契约允许集")
        H.check(
            record["status"] == "reported" and record["reporter"] == reporter,
            f"direct record status/reporter={record['status']}/{record['reporter']}",
        )
        H.check(record["harness"] is None, f"direct record.harness 应 None：{record['harness']!r}")
        H.check(record["executor"] == "direct", "direct record.executor 应为 direct")
        H.check(
            record["tokens"] == tokens and record["requests"] == requests,
            f"direct record tokens/requests 与报告不一致：{record['tokens']}/{record['requests']}",
        )
        H.check(
            record["cost"] == {"usd": None, "source": "none"},
            f"direct record cost 应为 none/null：{record['cost']}",
        )
        H.check(record["model"] == model, f"direct record model={record['model']!r}")
        H.check(record["tool_calls"] is None, "direct record tool_calls 应为 None")
        H.check(record["error_code"] is None, "成功 direct 执行 error_code 应为 None")

    H.check(
        summary["records"] == 2
        and summary["reported_records"] == 2
        and summary["unavailable_records"] == 0,
        "direct summary 计数错",
    )
    H.check(
        summary["totals"]["tokens"]
        == {"input": 1100, "output": 280, "cache_read": 410, "cache_write": 10, "total": 1800},
        f"direct totals.tokens={summary['totals']['tokens']}",
    )
    H.check(
        summary["totals"]["cost_usd"] is None,
        f"direct 无 reported cost 时 cost_usd 应为 null：{summary['totals']['cost_usd']!r}",
    )
    H.check(summary["totals"]["cost_known_records"] == 0, "direct cost_known_records 应为 0")
    H.check(
        summary["totals"]["cost_complete"] is False,
        "direct 无 reported cost 时 cost_complete 必须 false",
    )
    H.check(
        summary["totals"]["requests"] == 5 and summary["totals"]["requests_known_records"] == 2,
        f"direct requests={summary['totals']['requests']}/{summary['totals']['requests_known_records']}",
    )
    H.check(
        summary["totals"]["tool_calls"] == {"total": 0, "errors": 0, "by_name": {}},
        "direct tool_calls 应空",
    )
    H.check(summary["degraded"] == [], "direct 无 unavailable → degraded 应 []")
    H.check(
        set(summary["by_model"]) == {"anthropic-e2e-model", "openai-e2e-model"},
        f"by_model={sorted(summary['by_model'])}",
    )
    H.check(
        summary["by_model"]["anthropic-e2e-model"]["requests"] == 3,
        "by_model anthropic requests 错",
    )
    H.check(summary["by_model"]["openai-e2e-model"]["requests"] == 2, "by_model openai requests 错")
    H.check(
        list(summary["by_harness"]) == ["none"],
        f"direct by_harness 应为 none：{list(summary['by_harness'])}",
    )
    H.check(
        list(summary["by_executor"]) == ["direct"],
        f"direct by_executor 应为 direct：{list(summary['by_executor'])}",
    )
    H.check(
        summary["by_executor"]["direct"]["cost_complete"] is False,
        "direct by_executor cost_complete 应 false",
    )
    H.check(
        summary["by_ticket"][0]["cost_usd"] is None and summary["by_ticket"][1]["cost_usd"] is None,
        "direct by_ticket cost_usd 应 null",
    )
    max_recorded = max(record["recorded_at"] for record in records)
    expected_expiry = _iso(
        datetime.fromisoformat(max_recorded.replace("Z", "+00:00")) + timedelta(days=30)
    )
    H.check(
        summary["retention"] == {"days": 30, "expires_at": expected_expiry},
        f"direct retention={summary['retention']}",
    )
    H.check(H.read_json(ledger_dir / "usage.json") == summary, "usage.json 与读取的 summary 不一致")
    for sentinel in ("E2E-SENTINEL-157g", "PROMPT-SENTINEL-157g"):
        H.check(sentinel not in raw_jsonl and sentinel not in raw_json, "direct 账本出现哨兵")

    # Query CLI sees the direct-derived summary too (cost 未上报).
    code, out, err = H.run_cli(["usage", "show", "--run", str(ledger_dir), "--json"])
    H.check(code == 0 and json.loads(out) == summary, "direct 账本 show --json 不一致")
    code, out, err = H.run_cli(["usage", "show", "--run", str(ledger_dir)])
    H.check(
        code == 0 and "未上报" in out and "USD 0.000000" not in out,
        f"direct 账本 show 未显示「未上报」：\n{out[:500]}",
    )
    H.check(
        "1800" in H.strip_thousands(out) and "requests: 5" in out,
        "direct show 未显示总 tokens/requests",
    )


# --------------------------------------------------------------------------- #
# C/D/E. degraded / disabled / fault-injected runs vs baseline
# --------------------------------------------------------------------------- #


def _compare_with_baseline(state: dict[str, Any], run_dir: Path, label: str) -> None:
    H.check(bool(_BASE), "基线 run 未执行（scenario 顺序错误）")
    H.check(
        H.state_signature(state) == _BASE["state_signature"],
        f"{label}: tickets/attempts/outcome 与基线不一致",
    )
    H.check(
        H.event_signature(H.read_events(run_dir)) == _BASE["event_signature"],
        f"{label}: 事件序列与基线不一致",
    )
    H.check(
        [entry.get("task_id") for entry in _changelog(run_dir)] == _BASE["changelog"],
        f"{label}: changelog 与基线不一致",
    )
    H.check(len(state["tickets"]) == _BASE["ticket_count"], f"{label}: 票数与基线不一致")
    H.check(set(state) == H.STATE_KEYS, f"{label}: state 键集变化")


def scenario_degraded_old_claude() -> None:
    import se
    from se.config import load_config

    usage = H.require_usage()
    work = _work("oldclaude")
    stdout = H.claude_reply(
        envelope=H.coding_envelope(self_report="old claude 157g"), include_usage=False
    )
    wrapper = H.registered_claude(
        work / "harness",
        "fake_claude_old",
        stdout,
        envelope=H.coding_envelope(self_report="old claude 157g"),
        write_app=True,
    )
    config = H.write_config(
        work / "cfg",
        default="claude",
        claude_bin=wrapper,
        claude_args=[],
        # Mainline T01 requires [model].name before loading a registered
        # Claude role; fake wrapper still emits the deliberately old reply.
        extra='[model]\nname = "claude-verify-157g"',
    )
    run_dir = se.run("157g 旧式假 claude 降级", config=load_config(config), runs_dir=work / "runs")
    state = H.read_json(run_dir / "state.json")
    manifest = H.read_json(run_dir / "manifest.json")
    H.check(state["status"] == "completed", f"旧式假 claude run status={state['status']!r}")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    H.check(task["status"] == "DONE", f"旧式假 claude T1.1={task['status']!r}")
    H.check(bool(manifest.get("sealed_at")), "旧式假 claude run 未封存")
    records, summary, _raw_jsonl, _raw_json = H.usage_files(run_dir)
    usage.validate_usage_summary(summary)
    H.check(
        len(records) == len(state["tickets"]),
        f"旧式假 claude 记录数 {len(records)} != 票数 {len(state['tickets'])}",
    )
    H.check(
        all(
            record["status"] == "unavailable" and record["reporter"] == "none" for record in records
        ),
        "旧式假 claude 应全部 unavailable/none",
    )
    H.check(
        all(record["tokens"]["total"] == 0 and record["cost"]["usd"] is None for record in records),
        "unavailable tokens/cost 应为空",
    )
    H.check(
        summary["reported_records"] == 0 and summary["unavailable_records"] == len(records),
        "旧式假 claude summary 计数错",
    )
    H.check(
        summary["degraded"] == [record["ticket"] for record in records],
        "旧式假 claude degraded 应含全部票",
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
    coding = next(record for record in records if record["kind"] == "coding")
    H.check(
        coding["harness"] == "claude" and coding["reporter"] == "none",
        f"旧式注册 claude coding 记录 harness={coding['harness']!r} reporter={coding['reporter']!r}",
    )
    _compare_with_baseline(state, run_dir, "旧式假 claude")
    # A 2nd run at the same runs_dir shows no cross-run bleed: still all unavailable.
    run_dir2 = se.run(
        "157g 旧式假 claude 降级 2", config=load_config(config), runs_dir=work / "runs"
    )
    state2 = H.read_json(run_dir2 / "state.json")
    records2, summary2, _a, _b = H.usage_files(run_dir2)
    H.check(
        state2["status"] == "completed" and len(records2) == len(state2["tickets"]),
        "第二次旧式 run 账本异常",
    )
    H.check(
        all(record["run_id"] == run_dir2.name for record in records2),
        "第二次 run 账本混入其他 run 的记录",
    )
    H.check(summary2["reported_records"] == 0, "第二次旧式 run 不应有 reported")


def scenario_enabled_false() -> None:
    import se
    from se.config import load_config

    usage = H.require_usage()
    work = _work("disabled")
    config, runs_dir = _setup_pi_run(work, usage_enabled=False)
    run_dir = se.run("157g usage.enabled=false", config=load_config(config), runs_dir=runs_dir)
    state = H.read_json(run_dir / "state.json")
    manifest = H.read_json(run_dir / "manifest.json")
    H.check(state["status"] == "completed", f"enabled=false run status={state['status']!r}")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    H.check(task["status"] == "DONE", "enabled=false T1.1 应 DONE")
    H.check(bool(manifest.get("sealed_at")), "enabled=false run 未封存")
    H.check(
        not (run_dir / "usage.jsonl").exists() and not (run_dir / "usage.json").exists(),
        "enabled=false 不应写 usage 文件",
    )
    H.check(
        usage.load_usage(run_dir) == [] and usage.load_usage_summary(run_dir) is None,
        "enabled=false load_usage* 应 []/None",
    )
    H.check(
        manifest["config"]["usage"] == {"enabled": False, "retention_days": 30},
        f"manifest.config.usage={manifest['config'].get('usage')}",
    )
    H.check(
        state["config"]["usage"] == {"enabled": False, "retention_days": 30},
        f"state.config.usage={state['config'].get('usage')}",
    )
    _compare_with_baseline(state, run_dir, "enabled=false")
    # Query CLI degrades gracefully for an enabled=false run.
    code, out, err = H.run_cli(["usage", "show", "--run", str(run_dir)])
    H.check(
        code == 0 and "无 usage" in out + err,
        f"enabled=false run 的 show 应提示无 usage：rc={code} {out[:100]!r} {err[:100]!r}",
    )


def scenario_record_usage_failure_is_swallowed() -> None:
    import se
    from se.config import load_config

    usage = H.require_usage()
    work = _work("boom")
    config, runs_dir = _setup_pi_run(work)
    original = usage.record_usage
    calls: list[str] = []

    def boom(*args: Any, **kwargs: Any) -> Any:
        ticket = kwargs.get("ticket")
        calls.append(ticket.get("id") if isinstance(ticket, dict) else "?")
        raise RuntimeError("injected record_usage failure 157g")

    usage.record_usage = boom
    try:
        run_dir = se.run(
            "157g 注入 record_usage 异常", config=load_config(config), runs_dir=runs_dir
        )
    finally:
        usage.record_usage = original
    H.check(calls, "注入的 se.usage.record_usage 从未被调用（orchestrator 未走公开属性）")
    state = H.read_json(run_dir / "state.json")
    manifest = H.read_json(run_dir / "manifest.json")
    H.check(state["status"] == "completed", f"注入异常后 run status={state['status']!r}")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    H.check(task["status"] == "DONE", "注入异常后 T1.1 应 DONE")
    H.check(bool(manifest.get("sealed_at")), "注入异常后 run 未封存")
    _compare_with_baseline(state, run_dir, "record_usage 注入异常")
    H.check(set(manifest) == H.MANIFEST_KEYS, "注入异常后 manifest 字段集变化")
    H.check(not (run_dir / "usage.json").exists(), "record_usage 全抛错时不应产生 usage.json")


# --------------------------------------------------------------------------- #
# F. retention + prune on the real run
# --------------------------------------------------------------------------- #


def scenario_prune_real_run() -> None:
    usage = H.require_usage()
    work = _work("prune")
    base_run = _BASE["run_dir"]
    base_runs = _BASE["runs_dir"]
    H.check(base_run.is_dir(), "基线 run 目录不存在（scenario 顺序错误）")

    # The real (fresh) run is NOT expired: dry-run and even apply must not touch it.
    before_real = H.snapshot_tree(base_runs)
    code, out, err = H.run_cli(["usage", "prune", "--runs-dir", str(base_runs), "--json"])
    H.check(code == 0, f"真实 run prune dry-run rc={code}: {err[:200]}")
    report_real = json.loads(out)
    H.check(
        report_real["eligible"] == [] and report_real["removed"] == [],
        f"未到期真实 run 不应 eligible：{report_real}",
    )
    H.check(report_real["dry_run"] is True, "prune 默认应 dry_run=true")
    H.check(H.snapshot_tree(base_runs) == before_real, "真实 run prune dry-run 改动了文件")
    code, out, err = H.run_cli(
        ["usage", "prune", "--runs-dir", str(base_runs), "--apply", "--json"]
    )
    H.check(code == 0, f"真实 run prune --apply rc={code}: {err[:200]}")
    report_real_apply = json.loads(out)
    H.check(
        report_real_apply["removed"] == [] and report_real_apply["eligible"] == [],
        f"未到期真实 run 被删除：{report_real_apply}",
    )
    H.check(H.snapshot_tree(base_runs) == before_real, "未到期真实 run 被 --apply 改动")
    H.check(
        (base_run / "usage.json").is_file() and (base_run / "usage.jsonl").is_file(),
        "未到期真实 run 的 usage 文件被删",
    )

    # Build a prune fixture from copies of the real completed run.
    prune_root = work / "runs"
    prune_root.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    expired = prune_root / "20261218T000000000000Z-157g-expired"
    fresh = prune_root / "20261218T000000000000Z-157g-fresh"
    unsealed = prune_root / "20261218T000000000000Z-157g-unsealed"
    shutil.copytree(base_run, expired)
    shutil.copytree(base_run, fresh)
    shutil.copytree(base_run, unsealed)

    # Backdate only the expired copy's usage sidecars (records + summary) by 40 days.
    old_records = usage.load_usage(expired)
    H.check(old_records, "复制的 run 没有可回拨的 ledger 记录")
    stamp = (now - timedelta(days=40)).replace(microsecond=0)
    for index, record in enumerate(old_records):
        record["recorded_at"] = _iso(stamp + timedelta(seconds=index))
        record["run_id"] = expired.name
    (expired / "usage.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in old_records), encoding="utf-8"
    )
    backdated_summary = usage.summarize_usage(
        old_records,
        run_id=expired.name,
        generated_at=_iso(stamp + timedelta(seconds=len(old_records))),
        retention_days=30,
    )
    H.write_json(expired / "usage.json", backdated_summary)
    H.check(
        backdated_summary["retention"]["expires_at"] < _iso(now),
        "回拨后的 retention.expires_at 应早于 now",
    )
    # Unsealed copy: manifest.sealed_at cleared.
    manifest = H.read_json(unsealed / "manifest.json")
    manifest["sealed_at"] = None
    H.write_json(unsealed / "manifest.json", manifest)
    # Make sure the fresh copy still expires in the future.
    fresh_summary = H.read_json(fresh / "usage.json")
    H.check(fresh_summary["retention"]["expires_at"] > _iso(now), "fresh 副本应未过期")

    before = H.snapshot_tree(prune_root)
    code, out, err = H.run_cli(["usage", "prune", "--runs-dir", str(prune_root), "--json"])
    H.check(code == 0, f"prune fixture dry-run rc={code}: {err[:200]}")
    dry = json.loads(out)
    for key in ("scanned", "eligible", "removed", "skipped"):
        H.check(key in dry, f"prune --json 缺键 {key}")
    H.check(dry["dry_run"] is True, "prune dry-run 应 dry_run=true")
    H.check(dry["scanned"] == 3, f"scanned={dry['scanned']} 应=3")
    H.check(dry["eligible"] == [expired.name], f"eligible={dry['eligible']} 应仅过期副本")
    H.check(dry["removed"] == [], f"dry-run removed 应=[]：{dry['removed']}")
    reasons = {item["run"]: item["reason"] for item in dry["skipped"]}
    H.check(
        reasons.get(fresh.name) == "not-expired", f"fresh skip reason={reasons.get(fresh.name)!r}"
    )
    H.check(
        reasons.get(unsealed.name) == "unsealed",
        f"unsealed skip reason={reasons.get(unsealed.name)!r}",
    )
    H.check(H.snapshot_tree(prune_root) == before, "prune dry-run 改动了文件")

    # Apply: only the expired copy's usage sidecars are removed.
    code, out, err = H.run_cli(
        ["usage", "prune", "--runs-dir", str(prune_root), "--apply", "--json"]
    )
    H.check(code == 0, f"prune --apply rc={code}: {err[:200]}")
    applied = json.loads(out)
    H.check(applied["dry_run"] is False, "apply 报告应 dry_run=false")
    H.check(
        applied["removed"] == [expired.name], f"apply removed={applied['removed']} 应仅过期副本"
    )
    H.check(
        not (expired / "usage.jsonl").exists() and not (expired / "usage.json").exists(),
        "过期副本的 usage 侧车未删除",
    )
    # Everything else in the expired run is byte-identical to before.
    expected_expired = {
        rel.split("/", 1)[1]: sha
        for rel, sha in before.items()
        if rel.startswith(expired.name + "/") and not rel.endswith(("usage.jsonl", "usage.json"))
    }
    H.check(
        H.snapshot_tree(expired) == expected_expired,
        f"apply 误删/改写了过期副本的非 usage 文件：{sorted(set(H.snapshot_tree(expired)) ^ set(expected_expired))}",
    )
    for copy in (fresh, unsealed):
        expected_copy = {
            rel.split("/", 1)[1]: sha
            for rel, sha in before.items()
            if rel.startswith(copy.name + "/")
        }
        H.check(
            H.snapshot_tree(copy) == expected_copy,
            f"apply 改动了未命中副本 {copy.name}（{len(expected_copy)} 文件）",
        )
    H.check(
        (base_run / "usage.json").is_file() and (base_run / "usage.jsonl").is_file(),
        "prune 误删真实 run 的 usage 文件",
    )
    H.check(H.snapshot_tree(base_runs) == before_real, "prune 改动了真实 run（未到期应完全不动）")

    # Idempotent second apply.
    after_first = H.snapshot_tree(prune_root)
    code, out, err = H.run_cli(
        ["usage", "prune", "--runs-dir", str(prune_root), "--apply", "--json"]
    )
    H.check(code == 0, f"第二次 prune --apply rc={code}: {err[:200]}")
    second = json.loads(out)
    H.check(second["removed"] == [] and second["eligible"] == [], f"第二次 apply 应空：{second}")
    H.check(H.snapshot_tree(prune_root) == after_first, "第二次 apply 改动了文件（不幂等）")
    H.check(
        all((prune_root / name).is_dir() for name in (expired.name, fresh.name, unsealed.name)),
        "prune 不应删除 run 目录（#158 边界）",
    )


SCENARIOS = [
    (
        "A1 假 pi harness → 真实 se.run → 账本/Cost/tools 与报告逐项一致",
        scenario_e2e_pi_run_and_queries,
    ),
    (
        "B1 direct Anthropic/OpenAI fake usage → record_usage 入账（cost null / cost_complete false）",
        scenario_direct_providers_into_ledger,
    ),
    (
        "C1 旧式无 usage 假 claude：completed/T1.1 DONE、全部 unavailable/degraded",
        scenario_degraded_old_claude,
    ),
    ("D1 usage.enabled=false：不写 usage 文件、调度与基线一致", scenario_enabled_false),
    (
        "E1 注入 record_usage 异常：被吞掉、调度/封存与基线一致",
        scenario_record_usage_failure_is_swallowed,
    ),
    (
        "F1 真实 run 的 prune：dry-run 不改 / apply 只删过期已封存 usage 侧车 / 幂等",
        scenario_prune_real_run,
    ),
]


def main() -> int:
    global _WORK
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    _WORK = Path(tempfile.mkdtemp(prefix="se-verify-157g-"))
    try:
        return H.run_scenarios(
            "157g",
            SCENARIOS,
            "端到端综合验收：假 provider run 聚合可查询、成本一致、降级、脱敏、保留全部通过",
        )
    finally:
        shutil.rmtree(_WORK, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
