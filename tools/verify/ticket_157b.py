#!/usr/bin/env python3
"""#157b 独立验收（D-098）：执行器 usage 提取 → ``outcome["usage"]``。

全部通过公开入口：``se.runtime.CliAgentExecutor``（真实子进程 + 脚本化 stdout）、
``DirectModelExecutor`` / ``OpenAICompatibleExecutor``（注入离线 fake SDK client）。

  A. ``CliAgentExecutor.harness`` 只读属性：注册 claude → "claude"（含路径/with_cwd），
     显式 argv → None。
  B. CLI stdout 自适应识别，不依赖 harness 名：
     claude JSON（usage + total_cost_usd + num_turns + model）、
     pi JSONL（13 条 assistant message_end → 23124/3916/202752/0/229792，tools 21、
     bash 17/read 3/write 1；turn_end/agent_end/user message_end 不重复计）、
     DSH JSONL（22 条 step_end → 73029/9310/1205120/0/1287459，tools 59/errors 1）。
     另验证：显式 argv 的 pi/DSH 输出 harness 字段为自动识别值；注册 claude 打 pi 流
     同样识别为 pi。
  C. 无 usage（旧式假 claude / 空 stdout / 非 JSON / 未知格式）→ 不附 usage、不报错；
     outcome 旧键 returncode/pid/result/stdout/stderr 与 result 语义不变。
  D. 畸形/负值/缺字段 usage 安全处理（clamp 或忽略，不抛）。
  E. direct：Anthropic response.usage → input/output/cache_read/cache_write；
     OpenAI response.usage → input=prompt−cached、cache_read=cached、total=prompt+completion；
     requests=实际尝试次数（重试 3 次/2 次）、reporter、model、cost.source="none"；
     无 usage 响应不附；ProviderError 的 outcome/错误分类不变。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402

TICKET_CLI = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}
TICKET_DIRECT = {
    "id": "P-TEST-a1-N_test_doc",
    "task_id": "P-TEST",
    "attempt_no": 1,
    "node_id": "N_test",
    "kind": "doc",
    "role": "tester",
    "executor": "direct",
    "system": "be terse",
    "prompt": "return ok",
    "schema": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    },
}
REPORT_KEYS = {"reporter", "harness", "model", "tokens", "cost", "requests", "tool_calls"}
LEGACY_OUTCOME_KEYS = {"returncode", "pid", "result", "stdout", "stderr"}


def _check_report_shape(report: Any, label: str) -> dict[str, Any]:
    H.check(
        isinstance(report, dict), f"{label}: usage 报告必须是 dict，实际 {type(report).__name__}"
    )
    H.check(
        set(report) == REPORT_KEYS,
        f"{label}: usage 报告键必须恰为 {sorted(REPORT_KEYS)}，实际 {sorted(report)}",
    )
    tokens = report["tokens"]
    H.check(
        isinstance(tokens, dict) and set(tokens) == set(H.TOKEN_KEYS),
        f"{label}: tokens 键必须恰为 {list(H.TOKEN_KEYS)}，实际 {tokens}",
    )
    for key in H.TOKEN_KEYS:
        H.check(
            type(tokens[key]) is int and tokens[key] >= 0,
            f"{label}: tokens.{key} 必须是非负 int，实际 {tokens[key]!r}",
        )
    H.check(
        tokens["total"]
        == tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"],
        f"{label}: tokens.total 必须等于四桶之和：{tokens}",
    )
    cost = report["cost"]
    H.check(
        isinstance(cost, dict) and set(cost) == {"usd", "source"}, f"{label}: cost 形状非法：{cost}"
    )
    H.check(
        cost["source"] in {"reported", "none"}, f"{label}: cost.source 非法：{cost['source']!r}"
    )
    if cost["source"] == "none":
        H.check(cost["usd"] is None, f"{label}: cost.source=none 时 usd 必须是 null：{cost}")
    if cost["usd"] is not None:
        H.check(
            isinstance(cost["usd"], (int, float)) and cost["usd"] >= 0,
            f"{label}: cost.usd 非法：{cost['usd']!r}",
        )
    if report["requests"] is not None:
        H.check(
            type(report["requests"]) is int and report["requests"] >= 0,
            f"{label}: requests 非法：{report['requests']!r}",
        )
    calls = report["tool_calls"]
    if calls is not None:
        H.check(
            isinstance(calls, dict) and set(calls) == {"total", "errors", "by_name"},
            f"{label}: tool_calls 形状非法：{calls}",
        )
        H.check(
            type(calls["total"]) is int and calls["total"] >= 0, f"{label}: tool_calls.total 非法"
        )
        H.check(
            type(calls["errors"]) is int and calls["errors"] >= 0,
            f"{label}: tool_calls.errors 非法",
        )
        for name, count in calls["by_name"].items():
            H.check(
                isinstance(name, str) and type(count) is int and count >= 0,
                f"{label}: by_name 非法项 {name!r}={count!r}",
            )
    return report


def _run_cli(executor: Any, run_dir: Path) -> dict[str, Any]:
    outcome = executor.run(TICKET_CLI, run_dir)
    H.check(isinstance(outcome, dict), "CliAgentExecutor.run 必须返回 Mapping")
    missing = LEGACY_OUTCOME_KEYS - set(outcome)
    H.check(not missing, f"outcome 缺旧键 {sorted(missing)}")
    H.check(
        "timed_out" not in outcome and "interrupted" not in outcome,
        "正常执行的 outcome 不应带 timed_out/interrupted",
    )
    return outcome


def _check_no_usage(outcome: dict[str, Any], label: str) -> None:
    H.check(
        outcome.get("usage") is None,
        f"{label}: 无 usage 输出时不应附 usage，实际 {outcome.get('usage')!r}",
    )


# --------------------------------------------------------------------------- #
# A. harness property
# --------------------------------------------------------------------------- #


def scenario_harness_property() -> None:
    from se.runtime import CliAgentExecutor

    H.require_repo_se()
    H.check(
        CliAgentExecutor("claude").harness == "claude",
        "CliAgentExecutor('claude').harness 必须是 'claude'",
    )
    H.check(CliAgentExecutor("claude").harness is not None, "注册 claude 的 harness 不应为 None")
    explicit = CliAgentExecutor([sys.executable, "-c", "pass"])
    H.check(explicit.harness is None, "显式 argv 的 CliAgentExecutor.harness 必须是 None")
    H.check(
        CliAgentExecutor("claude").with_cwd(".").harness == "claude",
        "with_cwd 必须保留 harness 属性",
    )
    H.check(
        CliAgentExecutor([sys.executable, "-c", "pass"]).with_cwd(".").harness is None,
        "with_cwd 必须保留显式 argv 的 None harness",
    )
    # Read-only property.
    try:
        setattr(CliAgentExecutor("claude"), "harness", "pi")
    except (AttributeError, TypeError):
        pass
    else:
        raise AssertionError("CliAgentExecutor.harness 必须是只读属性")


# --------------------------------------------------------------------------- #
# B. CLI format auto-detection
# --------------------------------------------------------------------------- #


def scenario_claude_json_usage() -> None:
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-claude") as work:
        stdout = H.claude_reply(
            envelope=H.plain_envelope(self_report="claude fake 157b"),
            input_tokens=1200,
            output_tokens=345,
            cache_read=678,
            cache_write=90,
            total_cost_usd=0.012345,
            num_turns=7,
            model="claude-fixture-model",
        )
        wrapper = H.registered_claude(
            work, "fake_claude", stdout, envelope=H.plain_envelope(self_report="claude fake 157b")
        )
        H.check(wrapper.name.lower().startswith("claude"), f"假注册 claude 文件名异常：{wrapper}")
        executor = CliAgentExecutor(str(wrapper), timeout_s=60)
        H.check(
            executor.harness == "claude",
            f"路径形态的假 claude 应识别为注册 harness，实际 {executor.harness!r}",
        )
        H.check(
            "--output-format" in executor.command and "-p" in executor.command,
            "注册 claude 必须保留 headless flags",
        )
        outcome = _run_cli(executor, work / "run")
        H.check(outcome["returncode"] == 0, f"claude 假 harness 退出码 {outcome['returncode']}")
        H.check(
            isinstance(outcome["result"], dict)
            and outcome["result"].get("self_report") == "claude fake 157b",
            "claude 信封 result 解析异常",
        )
        H.check(outcome["stdout"] == stdout, "stdout 必须原样保留")
        report = _check_report_shape(outcome.get("usage"), "claude")
        H.check(report["reporter"] == "claude", f"claude reporter={report['reporter']!r}")
        H.check(report["harness"] == "claude", f"claude harness={report['harness']!r}")
        H.check(
            report["model"] == "claude-fixture-model",
            f"claude model={report['model']!r}（应取顶层 model / modelUsage）",
        )
        H.check(
            report["tokens"]
            == {"input": 1200, "output": 345, "cache_read": 678, "cache_write": 90, "total": 2313},
            f"claude tokens={report['tokens']}",
        )
        H.check(
            abs(report["cost"]["usd"] - 0.012345) < 1e-12,
            f"claude cost.usd={report['cost']['usd']!r} 应等于 total_cost_usd",
        )
        H.check(
            report["cost"]["source"] == "reported",
            f"claude cost.source={report['cost']['source']!r}",
        )
        H.check(report["requests"] == 7, f"claude requests={report['requests']!r} 应等于 num_turns")
        H.check(
            report["tool_calls"] is None,
            f"claude tool_calls 应为 None，实际 {report['tool_calls']!r}",
        )


def scenario_claude_without_usage_is_not_attached() -> None:
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-claude-old") as work:
        stdout = H.claude_reply(
            envelope=H.plain_envelope(self_report="old claude 157b"), include_usage=False
        )
        wrapper = H.registered_claude(
            work,
            "fake_old_claude",
            stdout,
            envelope=H.plain_envelope(self_report="old claude 157b"),
        )
        outcome = _run_cli(CliAgentExecutor(str(wrapper), timeout_s=60), work / "run")
        H.check(outcome["returncode"] == 0, f"旧式假 claude 退出码 {outcome['returncode']}")
        H.check(
            isinstance(outcome["result"], dict)
            and outcome["result"].get("self_report") == "old claude 157b",
            "旧式假 claude result 解析异常",
        )
        _check_no_usage(outcome, "旧式假 claude")
        # stdout / stderr / result / returncode semantics kept.
        H.check(outcome["stdout"] == stdout, "旧式假 claude stdout 未原样保留")
        H.check(outcome["stderr"] == "", f"stderr 应为空，实际 {outcome['stderr']!r}")


def scenario_pi_jsonl_usage() -> None:
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-pi") as work:
        events, stats = H.pi_stream(error_count=2, include_traps=True)
        stdout = H.jsonl(events)
        script = H.explicit_harness(
            work, "fake_pi", stdout, envelope=H.plain_envelope(self_report="pi fake 157b")
        )
        executor = CliAgentExecutor([sys.executable, str(script)], timeout_s=60)
        H.check(executor.harness is None, "显式 argv executor.harness 必须为 None")
        outcome = _run_cli(executor, work / "run")
        H.check(outcome["returncode"] == 0, f"pi 假 harness 退出码 {outcome['returncode']}")
        H.check(
            isinstance(outcome["result"], dict)
            and outcome["result"].get("self_report") == "pi fake 157b",
            "pi 信封 result 解析异常",
        )
        H.check(outcome["stdout"] == stdout, "pi stdout 必须原样保留")
        report = _check_report_shape(outcome.get("usage"), "pi")
        H.check(report["reporter"] == "pi", f"pi reporter={report['reporter']!r}")
        H.check(
            report["harness"] == "pi",
            f"pi harness={report['harness']!r}（显式 argv 也应由格式识别）",
        )
        H.check(report["model"] == "pi-fixture-model", f"pi model={report['model']!r}")
        H.check(
            report["tokens"] == stats["tokens"],
            f"pi tokens={report['tokens']}，期望 {stats['tokens']}",
        )
        H.check(
            report["requests"] == 13,
            f"pi requests={report['requests']!r} 应等于 13 条 assistant message_end",
        )
        H.check(
            report["tool_calls"] == stats["tool_calls"],
            f"pi tool_calls={report['tool_calls']!r}，期望 {stats['tool_calls']}",
        )
        H.check(
            stats["tool_calls"]
            == {"total": 21, "errors": 2, "by_name": {"bash": 17, "read": 3, "write": 1}},
            "pi fixture 统计与契约样例不一致",
        )
        H.check(
            report["tokens"]
            == {
                "input": 23124,
                "output": 3916,
                "cache_read": 202752,
                "cache_write": 0,
                "total": 229792,
            },
            f"pi 真实样例数字不一致：{report['tokens']}",
        )
        H.check(
            abs(report["cost"]["usd"] - stats["cost_usd"]) < 1e-12,
            f"pi cost.usd={report['cost']['usd']!r}，期望合计 {stats['cost_usd']!r}",
        )
        H.check(
            abs(report["cost"]["usd"] - 0.012345) < 1e-9,
            f"pi cost 合计应约 0.012345，实际 {report['cost']['usd']!r}",
        )
        H.check(
            report["cost"]["source"] == "reported", f"pi cost.source={report['cost']['source']!r}"
        )
        # No double counting: the fixture's traps would roughly triple the numbers.
        H.check(
            report["requests"] == 13 and report["tokens"]["total"] == 229792,
            "pi usage 出现重复计数（turn_end/agent_end/user message_end 被叠加）",
        )


def scenario_pi_detected_under_registered_claude() -> None:
    """The stdout format decides the reporter, not the executor's harness name."""
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-pi-claude") as work:
        events, stats = H.pi_stream(error_count=1, include_traps=True)
        stdout = H.jsonl(events)
        wrapper = H.registered_claude(
            work, "fake_claude_pi", stdout, envelope=H.plain_envelope(self_report="pi under claude")
        )
        executor = CliAgentExecutor(str(wrapper), timeout_s=60)
        H.check(executor.harness == "claude", "假 claude 路径应注册为 claude")
        outcome = _run_cli(executor, work / "run")
        report = _check_report_shape(outcome.get("usage"), "pi-under-claude")
        H.check(
            report["reporter"] == "pi",
            f"注册 claude 打 pi 流应识别 reporter=pi，实际 {report['reporter']!r}",
        )
        H.check(
            report["harness"] == "pi",
            f"注册 claude 打 pi 流应识别 harness=pi，实际 {report['harness']!r}",
        )
        H.check(report["tokens"] == stats["tokens"], "注册 claude 打 pi 流 tokens 不一致")
        H.check(
            report["requests"] == 13 and report["tool_calls"]["total"] == 21,
            "注册 claude 打 pi 流 requests/tools 不一致",
        )
        H.check(
            report["tool_calls"]["errors"] == 1,
            f"pi errors 应为 1，实际 {report['tool_calls']['errors']}",
        )


def scenario_dsh_jsonl_usage() -> None:
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-dsh") as work:
        events, stats = H.dsh_stream()
        stdout = H.jsonl(events)
        script = H.explicit_harness(
            work, "fake_dsh", stdout, envelope=H.plain_envelope(self_report="dsh fake 157b")
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(script)], timeout_s=60), work / "run"
        )
        H.check(outcome["returncode"] == 0, f"DSH 假 harness 退出码 {outcome['returncode']}")
        H.check(
            isinstance(outcome["result"], dict)
            and outcome["result"].get("self_report") == "dsh fake 157b",
            "DSH 信封 result 解析异常",
        )
        H.check(outcome["stdout"] == stdout, "DSH stdout 必须原样保留")
        report = _check_report_shape(outcome.get("usage"), "dsh")
        H.check(report["reporter"] == "dsh", f"dsh reporter={report['reporter']!r}")
        H.check(
            report["harness"] == "dsh",
            f"dsh harness={report['harness']!r}（显式 argv 也应由格式识别）",
        )
        H.check(report["model"] == "dsh-fixture-model", f"dsh model={report['model']!r}")
        H.check(
            report["tokens"] == stats["tokens"],
            f"dsh tokens={report['tokens']}，期望 {stats['tokens']}",
        )
        H.check(
            report["tokens"]
            == {
                "input": 73029,
                "output": 9310,
                "cache_read": 1205120,
                "cache_write": 0,
                "total": 1287459,
            },
            f"DSH 真实样例数字不一致：{report['tokens']}",
        )
        H.check(
            report["requests"] == 22, f"dsh requests={report['requests']!r} 应等于 22 条 step_end"
        )
        H.check(
            report["tool_calls"] == stats["tool_calls"],
            f"dsh tool_calls={report['tool_calls']!r}，期望 {stats['tool_calls']}",
        )
        H.check(
            report["tool_calls"]["total"] == 59 and report["tool_calls"]["errors"] == 1,
            f"DSH 样例 tool_calls={report['tool_calls']}",
        )
        H.check(
            report["cost"] == {"usd": None, "source": "none"},
            f"dsh cost 应为 none/null，实际 {report['cost']}",
        )
        H.check(
            report["tool_calls"]["errors"] == 1, "DSH tool_result.status != completed 必须计 error"
        )


def scenario_explicit_argv_claude_format() -> None:
    """Explicit argv printing the claude JSON shape also auto-detects."""
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-claude-argv") as work:
        stdout = H.claude_reply(
            envelope=H.plain_envelope(self_report="claude via argv"),
            input_tokens=11,
            output_tokens=7,
            cache_read=3,
            cache_write=2,
            total_cost_usd=0.001,
            num_turns=2,
            model="claude-argv-model",
        )
        script = H.explicit_harness(
            work,
            "fake_claude_argv",
            stdout,
            envelope=H.plain_envelope(self_report="claude via argv"),
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(script)], timeout_s=60), work / "run"
        )
        report = _check_report_shape(outcome.get("usage"), "claude-via-argv")
        H.check(
            report["reporter"] == "claude",
            f"显式 argv 的 claude 形态应识别 reporter=claude：{report['reporter']!r}",
        )
        H.check(
            report["harness"] == "claude",
            f"显式 argv 的 claude 形态 harness 应为 claude：{report['harness']!r}",
        )
        H.check(
            report["tokens"]
            == {"input": 11, "output": 7, "cache_read": 3, "cache_write": 2, "total": 23},
            f"claude-via-argv tokens={report['tokens']}",
        )
        H.check(
            report["requests"] == 2 and abs(report["cost"]["usd"] - 0.001) < 1e-12,
            "claude-via-argv requests/cost 错",
        )


# --------------------------------------------------------------------------- #
# C/D. no usage + malformed safety
# --------------------------------------------------------------------------- #


def scenario_no_usage_formats() -> None:
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-none") as work:
        # 1) Unknown plain-text stdout from an explicit argv harness.
        script = H.explicit_harness(
            work,
            "plain",
            "hello, not a usage stream\n",
            envelope=H.plain_envelope(self_report="plain"),
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(script)], timeout_s=60), work / "run1"
        )
        H.check(outcome["result"].get("self_report") == "plain", "plain harness 的 result 解析异常")
        _check_no_usage(outcome, "非 JSON 文本 stdout")

        # 2) Empty stdout.
        empty = H.explicit_harness(
            work, "empty", "", envelope=H.plain_envelope(self_report="empty")
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(empty)], timeout_s=60), work / "run2"
        )
        H.check(outcome["result"].get("self_report") == "empty", "空 stdout 的 result 解析异常")
        _check_no_usage(outcome, "空 stdout")

        # 3) Arbitrary JSON that is none of the three known event streams.
        other = H.explicit_harness(
            work,
            "otherjson",
            '{"hello": "world"}\n',
            envelope=H.plain_envelope(self_report="otherjson"),
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(other)], timeout_s=60), work / "run3"
        )
        H.check(outcome["returncode"] == 0, "未知 JSON 格式不应影响 returncode")
        _check_no_usage(outcome, "未知 JSON 格式")

        # 4) A registered claude that prints non-JSON text: result comes from result.json.
        wrapper = H.registered_claude(
            work,
            "claude_text",
            "still just text\n",
            envelope=H.plain_envelope(self_report="claude text"),
        )
        outcome = _run_cli(CliAgentExecutor(str(wrapper), timeout_s=60), work / "run4")
        H.check(
            outcome["result"].get("self_report") == "claude text",
            "注册 claude 非 JSON stdout 时结果应回退到 result.json",
        )
        _check_no_usage(outcome, "注册 claude 非 JSON stdout")


def scenario_unknown_json_with_unrelated_usage_key() -> None:
    """A non-claude JSON object that merely has a ``usage`` key is not a report.

    The three known streams are identified by shape; a random object with
    ``usage: {"foo": 1}`` carries no recognised token field and must not attach
    an all-zero claude usage report.
    """
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-unknown-usage-json") as work:
        body = '{"hello": "world", "usage": {"foo": 1}}\n'
        script = H.explicit_harness(
            work, "otherjson_usage", body, envelope=H.plain_envelope(self_report="otherjson")
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(script)], timeout_s=60), work / "run"
        )
        H.check(outcome["returncode"] == 0, "未知 JSON 格式不应影响 returncode")
        _check_no_usage(outcome, "带无关 usage 键的未知 JSON")


def scenario_malformed_usage_safe() -> None:
    from se.runtime import CliAgentExecutor

    with H.temp_work("157b-bad-usage") as work:
        # Negative / wrong-typed claude usage fields must not raise.
        bad = json.loads(
            H.claude_reply(
                envelope=H.plain_envelope(self_report="bad claude usage"),
                include_usage=False,
            )
        )
        bad["usage"] = {
            "input_tokens": -5,
            "output_tokens": 4,
            "cache_read_input_tokens": "oops",
            "cache_creation_input_tokens": None,
        }
        bad["total_cost_usd"] = -1.0
        bad["num_turns"] = -3
        wrapper = H.registered_claude(
            work,
            "bad_claude",
            json.dumps(bad),
            envelope=H.plain_envelope(self_report="bad claude usage"),
        )
        outcome = _run_cli(CliAgentExecutor(str(wrapper), timeout_s=60), work / "run1")
        H.check(outcome["returncode"] == 0, "负值 claude usage 不应影响 returncode")
        H.check(
            outcome["result"].get("self_report") == "bad claude usage", "负值 usage 不应影响 result"
        )
        usage = outcome.get("usage")
        if usage is not None:
            for key in H.TOKEN_KEYS:
                H.check(
                    type(usage["tokens"][key]) is int and usage["tokens"][key] >= 0,
                    f"负值 claude usage 的 tokens.{key} 未 clamp：{usage['tokens'][key]!r}",
                )
            H.check(
                usage["cost"]["usd"] is None or usage["cost"]["usd"] >= 0,
                f"负 cost 未 clamp：{usage['cost']}",
            )
            H.check(
                usage["requests"] is None or usage["requests"] >= 0,
                f"负 num_turns 未 clamp：{usage['requests']}",
            )

        # A pi stream mixing malformed lines with valid assistant messages: no exception.
        events, stats = H.pi_stream(
            requests=2,
            input_total=10,
            output_total=4,
            cache_read_total=0,
            cache_write_total=0,
            cost_total=0.0,
            tool_counts=(("bash", 1),),
            error_count=0,
            include_traps=False,
        )
        raw_lines = [
            "not json",
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "usage": {"input": -9, "output": "x", "totalTokens": -1},
                    },
                }
            ),
        ]
        raw_lines += [json.dumps(ev) for ev in events]
        raw_lines.append("{broken")
        script = H.explicit_harness(
            work,
            "bad_pi",
            "\n".join(raw_lines) + "\n",
            envelope=H.plain_envelope(self_report="bad pi"),
        )
        outcome = _run_cli(
            CliAgentExecutor([sys.executable, str(script)], timeout_s=60), work / "run2"
        )
        H.check(outcome["returncode"] == 0, "畸形 pi 行不应影响 returncode")
        usage = outcome.get("usage")
        if usage is not None:
            _check_report_shape(usage, "bad-pi")
            H.check(usage["tokens"]["total"] >= 0, "畸形 pi usage 的 token 不应为负")

        # A claude reply whose usage is missing only some fields must not raise.
        partial = json.loads(
            H.claude_reply(
                envelope=H.plain_envelope(self_report="partial claude"), include_usage=False
            )
        )
        partial["usage"] = {"input_tokens": 50}
        partial["num_turns"] = 2
        wrapper = H.registered_claude(
            work,
            "partial_claude",
            json.dumps(partial),
            envelope=H.plain_envelope(self_report="partial claude"),
        )
        outcome = _run_cli(CliAgentExecutor(str(wrapper), timeout_s=60), work / "run3")
        H.check(outcome["returncode"] == 0, "缺字段 claude usage 不应影响 returncode")
        if outcome.get("usage") is not None:
            _check_report_shape(outcome["usage"], "partial-claude")


# --------------------------------------------------------------------------- #
# E. direct executors with offline fake SDK clients
# --------------------------------------------------------------------------- #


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


def _openai_status_error(status: int) -> Any:
    import httpx2
    import openai

    request = httpx2.Request("POST", "http://provider.test/v1/chat/completions")
    body = {"error": {"message": "boom", "type": "test_error"}}
    response = httpx2.Response(status, request=request, json=body)
    return openai.APIStatusError("boom", response=response, body=body)


def _openai_timeout() -> Any:
    import httpx2
    import openai

    return openai.APITimeoutError(
        request=httpx2.Request("POST", "http://provider.test/v1/chat/completions")
    )


class _AnthropicMessages:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _AnthropicClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.messages = _AnthropicMessages(outcomes)
        self.max_retries = 2

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.messages.calls


class _OpenAICompletions:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _OpenAIClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.chat = SimpleNamespace(completions=_OpenAICompletions(outcomes))
        self.max_retries = 2

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.chat.completions.calls


def _anthropic_reply(
    usage: Any = None, *, text: str = '{"ok": true}', model: str = "anthropic-fixture-model"
) -> Any:
    result = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], model=model)
    if usage is not None:
        result.usage = usage
    return result


def _openai_reply(
    usage: Any = None, *, text: str = '{"ok": true}', model: str = "openai-fixture-model"
) -> Any:
    result = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        model=model,
    )
    if usage is not None:
        result.usage = usage
    return result


def _anthropic_provider(outcomes: list[Any], **kwargs: Any) -> Any:
    from se.runtime import DirectModelExecutor

    client = _AnthropicClient(outcomes)
    options: dict[str, Any] = {
        "api_key": "test",
        "model": "anthropic-fixture-model",
        "max_attempts": 3,
        "timeout_s": 5.0,
        "backoff_s": 0.0,
        "client": client,
    }
    options.update(kwargs)
    return DirectModelExecutor(**options), client


def _openai_provider(outcomes: list[Any], **kwargs: Any) -> Any:
    from se.runtime import OpenAICompatibleExecutor

    client = _OpenAIClient(outcomes)
    options: dict[str, Any] = {
        "api_key": "test",
        "model": "openai-fixture-model",
        "max_attempts": 3,
        "timeout_s": 5.0,
        "backoff_s": 0.0,
        "client": client,
    }
    options.update(kwargs)
    return OpenAICompatibleExecutor(**options), client


def scenario_direct_anthropic_usage() -> None:
    H.require_repo_se()
    with H.temp_work("157b-anthropic") as work:
        reply = _anthropic_reply(
            SimpleNamespace(
                input_tokens=1000,
                output_tokens=250,
                cache_creation_input_tokens=30,
                cache_read_input_tokens=700,
            )
        )
        provider, client = _anthropic_provider([reply])
        outcome = provider.run(TICKET_DIRECT, work / "run")
        H.check(
            outcome["returncode"] == 0, f"anthropic 成功路径 returncode={outcome['returncode']}"
        )
        H.check(
            isinstance(outcome["result"], dict) and outcome["result"]["payload"] == {"ok": True},
            "anthropic outcome.result 语义改变",
        )
        H.check(outcome["pid"] is None, "direct outcome.pid 应为 None")
        H.check(set(outcome) >= {"returncode", "pid", "result"}, "direct outcome 缺旧键")
        report = _check_report_shape(outcome.get("usage"), "anthropic")
        H.check(report["reporter"] == "anthropic", f"anthropic reporter={report['reporter']!r}")
        H.check(
            report["harness"] is None, f"direct usage.harness 应为 None，实际 {report['harness']!r}"
        )
        H.check(
            report["model"] == "anthropic-fixture-model", f"anthropic model={report['model']!r}"
        )
        H.check(
            report["tokens"]
            == {"input": 1000, "output": 250, "cache_read": 700, "cache_write": 30, "total": 1980},
            f"anthropic tokens={report['tokens']}（input/output/cache_read/cache_write 来源字段错）",
        )
        H.check(report["requests"] == 1, f"anthropic requests={report['requests']!r} 应为 1")
        H.check(
            report["cost"] == {"usd": None, "source": "none"},
            f"anthropic cost 应为 none/null：{report['cost']}",
        )
        H.check(
            report["tool_calls"] is None,
            f"anthropic tool_calls 应为 None：{report['tool_calls']!r}",
        )
        H.check(provider.last_attempts == 1 and len(client.calls) == 1, "anthropic 只应请求一次")
        H.check(client.max_retries == 0, "注入 fake client 也应关闭 SDK 重试")
        H.check(client.calls[0]["model"] == "anthropic-fixture-model", "请求 model 参数异常")


def scenario_direct_anthropic_retries_and_failures() -> None:
    with H.temp_work("157b-anthropic-retry") as work:
        usage = SimpleNamespace(
            input_tokens=111,
            output_tokens=22,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=33,
        )
        reply = _anthropic_reply(usage)
        provider, client = _anthropic_provider(
            [_anthropic_status_error(500), _anthropic_status_error(500), reply]
        )
        outcome = provider.run(TICKET_DIRECT, work / "run-retry")
        H.check(outcome["returncode"] == 0, "两次 500 后成功应 returncode 0")
        report = _check_report_shape(outcome.get("usage"), "anthropic-retry")
        H.check(
            provider.last_attempts == 3 and len(client.calls) == 3,
            f"重试次数异常：last_attempts={provider.last_attempts}",
        )
        H.check(
            report["requests"] == 3,
            f"anthropic 重试后 requests 应=3（实际尝试次数），实际 {report['requests']!r}",
        )
        H.check(
            report["tokens"]
            == {"input": 111, "output": 22, "cache_read": 33, "cache_write": 0, "total": 166},
            f"重试后 tokens={report['tokens']}",
        )

        # 401 fatal: returncode/error semantics preserved; no usage attached.
        provider, _ = _anthropic_provider([_anthropic_status_error(401)])
        outcome = provider.run(TICKET_DIRECT, work / "run-fatal")
        H.check(
            outcome["returncode"] == 1 and outcome["result"] is None, f"401 outcome 异常：{outcome}"
        )
        H.check(
            outcome["error"]["kind"] == "fatal" and outcome["error"]["attempts"] == 1,
            f"401 error 分类异常：{outcome['error']}",
        )
        _check_no_usage(outcome, "anthropic 401")

        # Timeout: timed_out + error.kind timeout unchanged.
        provider, _ = _anthropic_provider([_anthropic_timeout()], timeout_s=0.5)
        outcome = provider.run(TICKET_DIRECT, work / "run-timeout")
        H.check(outcome["returncode"] == 1, "timeout outcome.returncode 应为 1")
        H.check(outcome.get("timed_out") is True, "timeout outcome 必须保留 timed_out=True")
        H.check(
            outcome["error"]["kind"] == "timeout", f"timeout error.kind 异常：{outcome['error']}"
        )
        _check_no_usage(outcome, "anthropic timeout")

        # Contract failure (non-JSON reply): error.kind contract unchanged, no usage.
        provider, _ = _anthropic_provider([_anthropic_reply(None, text="not json")])
        outcome = provider.run(TICKET_DIRECT, work / "run-contract")
        H.check(
            outcome["returncode"] == 1 and outcome["error"]["kind"] == "contract",
            f"contract error 分类异常：{outcome.get('error')}",
        )
        _check_no_usage(outcome, "anthropic contract")

        # Response without .usage → success but no usage report.
        provider, _ = _anthropic_provider([_anthropic_reply(None)])
        outcome = provider.run(TICKET_DIRECT, work / "run-no-usage")
        H.check(
            outcome["returncode"] == 0 and outcome["result"]["payload"] == {"ok": True},
            "无 usage 的成功响应应保持成功",
        )
        _check_no_usage(outcome, "anthropic 无 usage 响应")

        # Malformed usage: negative / None / wrong types must not raise.
        malformed = SimpleNamespace(
            input_tokens=-5,
            output_tokens=None,
            cache_creation_input_tokens="oops",
            cache_read_input_tokens=12,
        )
        provider, _ = _anthropic_provider([_anthropic_reply(malformed)])
        outcome = provider.run(TICKET_DIRECT, work / "run-malformed")
        H.check(
            outcome["returncode"] == 0 and outcome["result"]["payload"] == {"ok": True},
            "畸形 usage 不应影响成功判定",
        )
        if outcome.get("usage") is not None:
            report = _check_report_shape(outcome["usage"], "anthropic-malformed")
            H.check(report["tokens"]["total"] >= 0, "畸形 anthropic usage 的 token 不应为负")


def scenario_direct_openai_usage() -> None:
    with H.temp_work("157b-openai") as work:
        reply = _openai_reply(
            SimpleNamespace(
                prompt_tokens=1000,
                completion_tokens=200,
                total_tokens=1200,
                prompt_tokens_details=SimpleNamespace(cached_tokens=300),
            )
        )
        provider, client = _openai_provider([reply])
        outcome = provider.run(TICKET_DIRECT, work / "run")
        H.check(outcome["returncode"] == 0, f"openai 成功路径 returncode={outcome['returncode']}")
        H.check(
            isinstance(outcome["result"], dict) and outcome["result"]["payload"] == {"ok": True},
            "openai outcome.result 语义改变",
        )
        H.check(outcome["pid"] is None, "direct outcome.pid 应为 None")
        report = _check_report_shape(outcome.get("usage"), "openai")
        H.check(report["reporter"] == "openai", f"openai reporter={report['reporter']!r}")
        H.check(
            report["harness"] is None, f"direct usage.harness 应为 None，实际 {report['harness']!r}"
        )
        H.check(report["model"] == "openai-fixture-model", f"openai model={report['model']!r}")
        H.check(
            report["tokens"]
            == {"input": 700, "output": 200, "cache_read": 300, "cache_write": 0, "total": 1200},
            f"openai tokens={report['tokens']}（应 input=prompt−cached、cache_read=cached、total=prompt+completion）",
        )
        H.check(report["requests"] == 1, f"openai requests={report['requests']!r} 应为 1")
        H.check(
            report["cost"] == {"usd": None, "source": "none"},
            f"openai cost 应为 none/null：{report['cost']}",
        )
        H.check(
            report["tool_calls"] is None, f"openai tool_calls 应为 None：{report['tool_calls']!r}"
        )
        H.check(provider.last_attempts == 1 and len(client.calls) == 1, "openai 只应请求一次")

        # Missing prompt_tokens_details → cache_read=0 and input=prompt_tokens.
        reply2 = _openai_reply(
            SimpleNamespace(prompt_tokens=100, completion_tokens=10, total_tokens=110)
        )
        provider, _ = _openai_provider([reply2])
        outcome = provider.run(TICKET_DIRECT, work / "run-nodetails")
        report = _check_report_shape(outcome.get("usage"), "openai-nodetails")
        H.check(
            report["tokens"]
            == {"input": 100, "output": 10, "cache_read": 0, "cache_write": 0, "total": 110},
            f"无 cached 明细时 tokens={report['tokens']}",
        )
        H.check(report["requests"] == 1, "无 cached 明细时 requests 应为 1")


def scenario_direct_openai_retries_and_failures() -> None:
    with H.temp_work("157b-openai-retry") as work:
        usage = SimpleNamespace(
            prompt_tokens=500,
            completion_tokens=50,
            total_tokens=550,
            prompt_tokens_details=SimpleNamespace(cached_tokens=100),
        )
        provider, client = _openai_provider([_openai_status_error(429), _openai_reply(usage)])
        outcome = provider.run(TICKET_DIRECT, work / "run-retry")
        H.check(outcome["returncode"] == 0, "429 后成功应 returncode 0")
        report = _check_report_shape(outcome.get("usage"), "openai-retry")
        H.check(
            provider.last_attempts == 2 and len(client.calls) == 2,
            f"openai 重试次数异常：{provider.last_attempts}",
        )
        H.check(
            report["requests"] == 2, f"openai 重试后 requests 应=2，实际 {report['requests']!r}"
        )
        H.check(
            report["tokens"]
            == {"input": 400, "output": 50, "cache_read": 100, "cache_write": 0, "total": 550},
            f"openai 重试后 tokens={report['tokens']}",
        )

        provider, _ = _openai_provider([_openai_status_error(401)])
        outcome = provider.run(TICKET_DIRECT, work / "run-fatal")
        H.check(outcome["returncode"] == 1 and outcome["result"] is None, "openai 401 outcome 异常")
        H.check(
            outcome["error"]["kind"] == "fatal" and outcome["error"]["attempts"] == 1,
            f"openai 401 error 分类异常：{outcome['error']}",
        )
        _check_no_usage(outcome, "openai 401")

        provider, _ = _openai_provider([_openai_timeout()], timeout_s=0.5)
        outcome = provider.run(TICKET_DIRECT, work / "run-timeout")
        H.check(
            outcome.get("timed_out") is True and outcome["error"]["kind"] == "timeout",
            "openai timeout 语义异常",
        )
        _check_no_usage(outcome, "openai timeout")

        provider, _ = _openai_provider([_openai_reply(None)])
        outcome = provider.run(TICKET_DIRECT, work / "run-no-usage")
        H.check(
            outcome["returncode"] == 0 and outcome["result"]["payload"] == {"ok": True},
            "openai 无 usage 的成功响应应保持成功",
        )
        _check_no_usage(outcome, "openai 无 usage 响应")

        provider, _ = _openai_provider([_openai_reply(None, text="not json")])
        outcome = provider.run(TICKET_DIRECT, work / "run-contract")
        H.check(
            outcome["returncode"] == 1 and outcome["error"]["kind"] == "contract",
            "openai contract 分类异常",
        )
        _check_no_usage(outcome, "openai contract")


SCENARIOS = [
    ("A1 CliAgentExecutor.harness 只读属性（注册/显式 argv/with_cwd）", scenario_harness_property),
    ("B1 claude JSON usage + total_cost_usd + num_turns + model", scenario_claude_json_usage),
    ("B2 旧式假 claude 无 usage → 不附", scenario_claude_without_usage_is_not_attached),
    ("B3 pi JSONL：13 message_end/真实数字/21 tools/不重复计", scenario_pi_jsonl_usage),
    (
        "B4 注册 claude 打 pi 流 → 格式识别优先（harness=pi）",
        scenario_pi_detected_under_registered_claude,
    ),
    ("B5 DSH JSONL：22 step_end/真实数字/59 tools 1 error", scenario_dsh_jsonl_usage),
    ("B6 显式 argv claude 形态也自动识别", scenario_explicit_argv_claude_format),
    ("C1 无 usage 格式：旧式/空/非 JSON/未知 → 不附不报错", scenario_no_usage_formats),
    (
        "C2 未知 JSON 仅带无关 usage 键 → 不应附全 0 claude 报告",
        scenario_unknown_json_with_unrelated_usage_key,
    ),
    ("D1 畸形/负值/缺字段 usage 安全处理不抛", scenario_malformed_usage_safe),
    ("E1 Anthropic response.usage → outcome.usage", scenario_direct_anthropic_usage),
    (
        "E2 Anthropic 重试 requests=3 / 401 / timeout / contract / 无 usage / 畸形",
        scenario_direct_anthropic_retries_and_failures,
    ),
    (
        "E3 OpenAI response.usage → input=prompt−cached / cache_read=cached",
        scenario_direct_openai_usage,
    ),
    (
        "E4 OpenAI 重试 requests=2 / 401 / timeout / 无 usage / contract",
        scenario_direct_openai_retries_and_failures,
    ),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157b",
        SCENARIOS,
        "CLI stdout 自适应（claude/pi/DSH）+ direct provider usage → outcome['usage'] 全部通过",
    )


if __name__ == "__main__":
    raise SystemExit(main())
