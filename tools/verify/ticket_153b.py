#!/usr/bin/env python3
"""#153b 验收：注册 pi 适配器（pi 1.8.0 headless，离线假 pi + 真实 CLI 入口）。

独立 Verify Author 编写（D-098），实现方只读。只用公开入口：
``se.runtime.capabilities_to_harness_args`` / ``CliAgentExecutor`` / ``harness_names``
与真实 ``python -m se run --idea`` 子进程；不联网、不调用真实 pi。

覆盖（对应 BACKLOG 153b acceptance）：

1. 能力映射：fs:read→read；fs:write→write,edit；shell→bash；固定顺序
   read,write,edit,bash；空能力→``--no-tools``；拒绝 network/mcp/未知词；
2. headless argv ``pi -p --mode json --no-mcp``，*pi_args* 按序追加，role model
   追加为 ``--model``（pi_args 已有 --model 时不重复），能力参数在末尾；
3. 运行期追加 ``--session-dir <run>/logs/<ticket>/pi-session``（已指定
   --session-dir / --no-session 时不追加），cwd 为票 worktree，stdin prompt
   带 input JSON，日志四件套落 logs/<ticket>/；
4. 输出解析：result.json 优先（bare 或 {"envelope": ...}）；无 result.json 时从
   pi JSONL 的最后一条 assistant message 的 text 块提取信封（纯 JSON / 代码围栏 /
   前后说明文字 / agent_end.messages 均可），tool 事件与更早 assistant 消息不干扰；
5. 离线端到端：临时 pi.cmd 作为 pi_bin，se.toml default="pi"，真实 CLI 跑到
   completed（T1.1 DONE）；记录 argv（含 --tools 全能力与 --session-dir）、cwd、
   prompt、env、日志与 manifest/run_started 版本。
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness_153_helper as H  # noqa: E402

import se  # noqa: E402
from se.runtime import CliAgentExecutor, capabilities_to_harness_args, harness_names  # noqa: E402

FULL_CAPS = ("fs:read", "fs:write", "shell")


def _expect_value_error(fn: Any, label: str) -> ValueError:
    try:
        fn()
    except ValueError as error:
        return error
    raise AssertionError(f"{label}：应抛 ValueError，实际没有抛")


@contextlib.contextmanager
def _patched_env(values: dict[str, str]) -> Iterator[None]:
    old = {key: os.environ.get(key) for key in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for key, previous in old.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


# --------------------------------------------------------------------------- #
# 1. capability mapping
# --------------------------------------------------------------------------- #


def _check_capabilities() -> None:
    cases: list[tuple[tuple[str, ...], list[str]]] = [
        ((), ["--no-tools"]),
        (("fs:read",), ["--tools", "read"]),
        (("fs:write",), ["--tools", "write,edit"]),
        (("shell",), ["--tools", "bash"]),
        (("fs:read", "fs:write"), ["--tools", "read,write,edit"]),
        (("fs:read", "shell"), ["--tools", "read,bash"]),
        (("fs:write", "shell"), ["--tools", "write,edit,bash"]),
        (("fs:read", "fs:write", "shell"), ["--tools", "read,write,edit,bash"]),
        # Fixed order regardless of the input set's iteration order.
        (("shell", "fs:write", "fs:read"), ["--tools", "read,write,edit,bash"]),
    ]
    for capabilities, expected in cases:
        got = capabilities_to_harness_args("pi", capabilities)
        H._assert(
            got == expected,
            f"capabilities_to_harness_args('pi', {capabilities!r}) = {got!r}，期望 {expected!r}",
        )
    for word in ("network", "mcp:filesystem", "fs:exec", "write", "bash"):
        _expect_value_error(
            lambda word=word: capabilities_to_harness_args("pi", (word,)),
            f"pi 映射未拒绝能力 {word!r}",
        )
    H._assert("pi" in harness_names(), f"harness_names() 未注册 pi：{harness_names()!r}")
    print(
        "  capabilities: read/write,edit/bash fixed order; empty->--no-tools; reject network/mcp/unknown"
    )


# --------------------------------------------------------------------------- #
# 2. argv construction
# --------------------------------------------------------------------------- #


def _check_argv() -> None:
    headless = ("pi", "-p", "--mode", "json", "--no-mcp")
    full = CliAgentExecutor("pi", model="role-model", capabilities=FULL_CAPS, timeout_s=5).command
    H._assert(
        full == (*headless, "--model", "role-model", "--tools", "read,write,edit,bash"),
        f"pi 全能力 argv 异常：{full!r}",
    )

    empty = CliAgentExecutor("pi", capabilities=(), timeout_s=5).command
    H._assert(empty == (*headless, "--no-tools"), f"pi 空能力 argv 异常：{empty!r}")

    ordered = CliAgentExecutor(
        "pi",
        harness_args=("--provider", "fake"),
        model="role-model",
        capabilities=("fs:read",),
        timeout_s=5,
    ).command
    H._assert(
        ordered == (*headless, "--provider", "fake", "--model", "role-model", "--tools", "read"),
        f"pi argv 顺序（headless → pi_args → model → 能力）异常：{ordered!r}",
    )

    operator = CliAgentExecutor(
        "pi",
        harness_args=("--model", "operator-model"),
        model="role-model",
        capabilities=FULL_CAPS,
        timeout_s=5,
    ).command
    H._assert(operator.count("--model") == 1, f"pi operator --model 被重复：{operator!r}")
    H._assert(
        H.arg_value(list(operator), "--model") == "operator-model",
        f"operator 模型未优先：{operator!r}",
    )

    operator_eq = CliAgentExecutor(
        "pi",
        harness_args=("--model=operator-model",),
        model="role-model",
        capabilities=FULL_CAPS,
        timeout_s=5,
    ).command
    H._assert(
        operator_eq.count("--model") == 0,
        f"pi --model=x 形式仍追加了 role --model：{operator_eq!r}",
    )
    H._assert("--model=operator-model" in operator_eq, f"--model=x 形态丢失：{operator_eq!r}")

    no_model = CliAgentExecutor("pi", capabilities=FULL_CAPS, timeout_s=5).command
    H._assert("--model" not in no_model, f"未传 model 却注入 --model：{no_model!r}")
    print(
        "  argv: -p --mode json --no-mcp; pi_args order; role/operator model; capability args last"
    )


# --------------------------------------------------------------------------- #
# 3. direct executor: run semantics, session-dir, output parsing
# --------------------------------------------------------------------------- #


def _configure(fake: H.FakeHarness, **changes: Any) -> None:
    settings: dict[str, Any] = {
        "result_mode": "result_json",
        "result_wrapper": "bare",
        "self_report": "pi-default",
        "stdout_self_report": None,
        "text_style": "plain",
        "pi_style": "message_end",
        "decoy_earlier": False,
        "exit_code": 0,
        "sleep_s": 0,
    }
    settings.update(changes)
    fake.update(**settings)


def _check_direct_runs(tmp: Path) -> None:
    work = tmp / "pi_direct"
    work.mkdir()
    fake = H.write_fake_harness(work, "pi", version="1.8.0")
    worktree = work / "worktree"
    worktree.mkdir()

    env_values = {
        "DEEPSEEK_API_KEY": "sk-153b-offline",
        "DSH_HOME": "C:/dsh-home-153b",
        "DSH_SESSION_ID": "host-dsh-session-153b",
        "SE_VERIFY_153_MARKER": "pi-153b",
    }
    _configure(
        fake, self_report="pi-result-json", stdout_self_report="pi-stdout-decoy", decoy_earlier=True
    )
    executor = CliAgentExecutor(
        str(fake.wrapper),
        cwd=worktree,
        timeout_s=40,
        capabilities=FULL_CAPS,
        model="role-model",
    )
    with _patched_env(env_values):
        outcome = executor.run(H.ticket(), work / "run_result_json")
        env_after = os.environ.get("DEEPSEEK_API_KEY")

    H._assert(outcome["returncode"] == 0, f"假 pi 运行失败：{outcome!r}")
    result = outcome["result"]
    H._assert(isinstance(result, dict), f"pi result.json 未解析：{result!r}")
    H._assert(
        result.get("self_report") == "pi-result-json",
        f"pi 未让 result.json 优先于 stdout 信封：{result.get('self_report')!r}",
    )
    H._assert(env_after == "sk-153b-offline", "父进程 env 被 run() 污染")

    logs = H.log_dir_of(work / "run_result_json")
    records = fake.records("run")
    H._assert(len(records) == 1, f"假 pi 调用次数 {len(records)} != 1")
    record = records[0]
    argv = record["argv"]
    H._assert(
        argv[:6] == ["-p", "--mode", "json", "--no-mcp", "--model", "role-model"],
        f"pi argv 前缀异常：{argv!r}",
    )
    H._assert(H.arg_value(argv, "--tools") == "read,write,edit,bash", f"pi --tools 异常：{argv!r}")
    H._assert(arg_values_count(argv, "--model") == 1, f"pi 出现多个 --model：{argv!r}")
    session_values = H.arg_values(argv, "--session-dir")
    H._assert(len(session_values) == 1, f"pi --session-dir 应恰好一次：{argv!r}")
    H._assert(
        Path(session_values[0]).resolve() == (logs / "pi-session").resolve(),
        f"pi --session-dir 不指向 logs/<ticket>/pi-session：{session_values[0]!r}",
    )
    H._assert(
        Path(record["cwd"]).resolve() == worktree.resolve(),
        f"pi 子进程 cwd 不是票 worktree：{record['cwd']!r}",
    )

    prompt = H.prompt_text(record["prompt"])
    H._assert(
        prompt.startswith(
            "Execute the ticket described by the following input package. "
            "Write the output envelope JSON object to "
        ),
        f"pi stdin prompt 前缀变化：{prompt[:120]!r}",
    )
    request = H.prompt_request(record["prompt"])
    H._assert(
        request["result_path"] == str(logs / "result.json"),
        f"prompt 中 result_path 异常：{request['result_path']!r}",
    )
    H._assert(
        request["ticket"]["id"] == H.TICKET_ID, f"prompt 中 ticket 异常：{request['ticket']!r}"
    )
    H._assert(
        request["run_dir"] == str((work / "run_result_json").resolve()), "prompt 中 run_dir 异常"
    )
    H.assert_logs(work / "run_result_json")
    input_json = H.read_json(logs / "input.json")
    H._assert(input_json["ticket"]["id"] == H.TICKET_ID, f"input.json 内容异常：{input_json!r}")
    H._assert(input_json["result_path"] == str(logs / "result.json"), "input.json result_path 异常")

    stdout_log = (logs / "stdout.log").read_text(encoding="utf-8")
    stdout_events = H.jsonl_objects(stdout_log)
    H._assert(
        any(event.get("type") == "message_end" for event in stdout_events),
        f"stdout.log 不是 pi JSONL 事件流：{stdout_log[:120]!r}",
    )
    H._assert(outcome["stdout"] == stdout_log, "outcome stdout 与 stdout.log 不一致")
    H._assert((logs / "stderr.log").read_text(encoding="utf-8") == "", "stderr.log 应为空")
    H._assert(
        (logs / "pi-session" / "session.jsonl").is_file(),
        "pi-session/ 未创建（--session-dir 未生效）",
    )

    env = record["env"]
    H._assert(env.get("DEEPSEEK_API_KEY") == "sk-153b-offline", f"pi 未继承凭据环境变量：{env!r}")
    H._assert(env.get("DSH_HOME") == "C:/dsh-home-153b", f"pi 未继承 DSH_HOME：{env!r}")
    H._assert(
        env.get("DSH_SESSION_ID") == "host-dsh-session-153b", f"pi 不应清理宿主 DSH 变量：{env!r}"
    )
    H._assert(env.get("SE_VERIFY_153_MARKER") == "pi-153b", f"pi 未继承父环境标记：{env!r}")

    # --- result.json wrapped as {"envelope": ...} -----------------------------
    _configure(fake, self_report="pi-wrapped", result_wrapper="wrapped")
    wrapped = executor.run(H.ticket(), work / "run_wrapped")
    H._assert(
        isinstance(wrapped["result"], dict)
        and wrapped["result"].get("self_report") == "pi-wrapped",
        f"pi result.json 包裹信封未解析：{wrapped['result']!r}",
    )

    # --- stdout fallbacks (no result.json) ------------------------------------
    stdout_cases = [
        ("plain", {"text_style": "plain"}, "pi-stdout-plain"),
        ("fenced", {"text_style": "fenced"}, "pi-stdout-fenced"),
        ("prose", {"text_style": "prose"}, "pi-stdout-prose"),
        ("agent_end", {"pi_style": "agent_end"}, "pi-agent-end"),
    ]
    for index, (label, overrides, self_report) in enumerate(stdout_cases):
        _configure(
            fake, result_mode="stdout", self_report=self_report, decoy_earlier=True, **overrides
        )
        run_dir = work / f"run_stdout_{index}_{label}"
        outcome = executor.run(H.ticket(), run_dir)
        H._assert(outcome["returncode"] == 0, f"pi stdout {label} 运行失败：{outcome!r}")
        H._assert(
            not (H.log_dir_of(run_dir) / "result.json").exists(),
            f"pi stdout {label} 场景不应写 result.json",
        )
        parsed = outcome["result"]
        H._assert(
            isinstance(parsed, dict) and parsed.get("self_report") == self_report,
            f"pi stdout {label} 信封未提取：{parsed!r}",
        )
        H._assert(
            parsed.get("payload") == {} and "files_modified" in parsed,
            f"pi stdout {label} 信封字段不完整：{parsed!r}",
        )

    # --- with_cwd clone + operator-provided --session-dir ---------------------
    alt = work / "alt"
    alt.mkdir()
    worktree_b = work / "worktree_b"
    worktree_b.mkdir()
    custom_session = work / "custom-session"
    _configure(fake, self_report="pi-clone")
    clone_base = CliAgentExecutor(
        str(fake.wrapper),
        cwd=alt,
        harness_args=("--session-dir", str(custom_session)),
        timeout_s=40,
        capabilities=FULL_CAPS,
        model="role-model",
    )
    clone = clone_base.with_cwd(worktree_b)
    clone_outcome = clone.run(H.ticket(), work / "run_clone")
    H._assert(clone_outcome["returncode"] == 0, f"pi clone 运行失败：{clone_outcome!r}")
    clone_record = fake.records("run")[-1]
    H._assert(
        Path(clone_record["cwd"]).resolve() == worktree_b.resolve(),
        f"with_cwd 未把 pi 子进程 cwd 切到 worktree_b：{clone_record['cwd']!r}",
    )
    H._assert(
        H.arg_values(clone_record["argv"], "--session-dir") == [str(custom_session)],
        f"pi_args 已指定 --session-dir 仍重复追加：{clone_record['argv']!r}",
    )
    H._assert(
        str(work / "run_clone" / "logs" / H.TICKET_ID / "pi-session") not in clone_record["argv"],
        f"pi_args 已有 --session-dir 时不应再追加默认 session 目录：{clone_record['argv']!r}",
    )
    original_outcome = clone_base.run(H.ticket(), work / "run_original_cwd")
    H._assert(original_outcome["returncode"] == 0, "原 executor（cwd=alt）运行失败")
    original_record = fake.records("run")[-1]
    H._assert(
        Path(original_record["cwd"]).resolve() == alt.resolve(),
        f"with_cwd 克隆污染了原 executor 的 cwd：{original_record['cwd']!r}",
    )

    # --- operator-provided --no-session suppresses --session-dir --------------
    _configure(fake, self_report="pi-no-session")
    no_session = CliAgentExecutor(
        str(fake.wrapper),
        cwd=worktree,
        harness_args=("--no-session",),
        timeout_s=40,
        capabilities=FULL_CAPS,
    ).run(H.ticket(), work / "run_no_session")
    H._assert(no_session["returncode"] == 0, "pi --no-session 运行失败")
    no_session_argv = fake.records("run")[-1]["argv"]
    H._assert("--no-session" in no_session_argv, f"pi --no-session 丢失：{no_session_argv!r}")
    H._assert(
        "--session-dir" not in no_session_argv,
        f"pi 已有 --no-session 仍追加 --session-dir：{no_session_argv!r}",
    )

    # --- exit code and timeout semantics preserved ------------------------------
    _configure(fake, self_report="pi-exit", exit_code=7)
    code_outcome = executor.run(H.ticket(), work / "run_exit7")
    H._assert(
        code_outcome["returncode"] == 7, f"pi 非零退出码未保留：{code_outcome['returncode']!r}"
    )

    _configure(fake, self_report="pi-sleep", sleep_s=20)
    short_timeout = CliAgentExecutor(
        str(fake.wrapper), cwd=worktree, timeout_s=0.6, capabilities=FULL_CAPS
    )
    started = time.monotonic()
    timed_out = short_timeout.run(H.ticket(), work / "run_timeout")
    elapsed = time.monotonic() - started
    H._assert(timed_out.get("timed_out") is True, f"pi 超时未标记 timed_out：{timed_out!r}")
    H._assert(elapsed < 10, f"pi 超时未及时返回：{elapsed:.1f}s")
    _configure(fake)
    print(
        "  direct runs: result.json priority (bare/wrapped), stdout JSONL (plain/fenced/prose/agent_end), "
        "session-dir isolation, with_cwd clone, exit code & timeout"
    )


def arg_values_count(argv: list[str], flag: str) -> int:
    return sum(1 for token in argv if token == flag or token.startswith(flag + "="))


# --------------------------------------------------------------------------- #
# 4. offline end-to-end via the real CLI
# --------------------------------------------------------------------------- #


def _check_e2e(tmp: Path) -> None:
    work = tmp / "pi_e2e"
    work.mkdir()
    fake = H.write_fake_harness(work, "pi", version="1.8.0", self_report="pi e2e fake")
    H.write_harness_config(work, "pi", fake.wrapper, ["--model", "deepseek-flash"])
    env_extra = {
        "SE_VERIFY_153_MARKER": "pi-e2e-153b",
        "DEEPSEEK_API_KEY": "sk-153b-offline-e2e",
        "DSH_HOME": "C:/dsh-home-153b-e2e",
        "DSH_SESSION_ID": "host-dsh-session-153b-e2e",
    }
    proc = H.run_cli(work, "153b offline pi e2e", env_extra=env_extra, timeout=300)
    run_id = H.run_id_of(proc)
    run_dir = work / "runs" / run_id
    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)

    H._assert(state["status"] == "completed", f"pi e2e run 未 completed：{state['status']!r}")
    task = H.task_of(state, "T1.1")
    H._assert(task is not None, "state.tasks 缺 T1.1")
    H._assert(
        task.get("status") == "DONE",
        f"T1.1 未 DONE：status={task.get('status')!r} attempts={task.get('attempts')!r}",
    )
    H._assert(task.get("attempt") == 1, f"T1.1 attempt 应 1：{task.get('attempt')!r}")
    H._assert(
        [item.get("outcome") for item in task.get("attempts") or []] == ["PASS"],
        f"T1.1 attempts 异常：{task.get('attempts')!r}",
    )
    ticket = next((item for item in state["tickets"] if item.get("id") == H.TICKET_ID), None)
    H._assert(ticket is not None, f"state.tickets 缺 {H.TICKET_ID}")
    H._assert(ticket.get("status") == "DONE", f"{H.TICKET_ID} 未 DONE：{ticket.get('status')!r}")

    H._assert(
        manifest["versions"].get("harness") == "pi 1.8.0",
        f"manifest.versions.harness 异常：{manifest['versions']!r}",
    )
    H._assert(
        manifest["versions"].get("se") == se.__version__,
        f"versions.se 丢失：{manifest['versions']!r}",
    )
    H._assert(
        events[0].get("event") == "run_started", f"events 第一行不是 run_started：{events[0]!r}"
    )
    H._assert(
        events[0].get("harness") == "pi 1.8.0",
        f"run_started.harness 异常：{events[0].get('harness')!r}",
    )
    H._assert(
        not any(item.get("event") == "retry_scheduled" for item in events),
        "pi e2e 不应有 retry_scheduled",
    )
    H._assert(
        not any(item.get("event") == "quarantine_created" for item in events),
        "pi e2e 不应有 quarantine_created",
    )

    records = fake.records("run")
    H._assert(len(records) == 1, f"pi e2e 编码票调用次数 {len(records)} != 1")
    record = records[0]
    logs = H.log_dir_of(run_dir)
    argv = record["argv"]
    H._assert(
        argv[:5] == ["-p", "--mode", "json", "--no-mcp", "--model"],
        f"pi e2e argv 前缀异常：{argv!r}",
    )
    H._assert(H.arg_value(argv, "--model") == "deepseek-flash", f"pi e2e 模型异常：{argv!r}")
    H._assert(arg_values_count(argv, "--model") == 1, f"pi e2e --model 应恰好一次：{argv!r}")
    H._assert(
        H.arg_value(argv, "--tools") == "read,write,edit,bash", f"pi e2e --tools 异常：{argv!r}"
    )
    session_values = H.arg_values(argv, "--session-dir")
    H._assert(len(session_values) == 1, f"pi e2e --session-dir 应恰好一次：{argv!r}")
    expected_session = logs / "pi-session"
    H._assert(
        Path(session_values[0]).resolve() == expected_session.resolve(),
        f"pi e2e --session-dir={session_values[0]!r}，期望 {expected_session}",
    )
    order = [
        H.arg_index(argv, "--mode"),
        H.arg_index(argv, "--model"),
        H.arg_index(argv, "--tools"),
        H.arg_index(argv, "--session-dir"),
    ]
    H._assert(
        all(index >= 0 for index in order) and order == sorted(order),
        f"pi e2e argv 顺序异常：{argv!r}",
    )

    worktree = H.worktree_path(work, run_id)
    H._assert(
        Path(record["cwd"]).resolve() == worktree.resolve(),
        f"pi e2e cwd 不是票 worktree：{record['cwd']!r} != {worktree}",
    )
    H._assert(
        Path(ticket.get("worktree", "")).resolve() == worktree.resolve(),
        f"state 票 worktree 与记录 cwd 不一致：{ticket.get('worktree')!r}",
    )

    prompt = H.prompt_text(record["prompt"])
    H._assert(
        prompt.startswith("Execute the ticket described by the following input package. "),
        "pi e2e prompt 前缀异常",
    )
    request = H.prompt_request(record["prompt"])
    H._assert(
        request["ticket"]["id"] == H.TICKET_ID, f"pi e2e prompt ticket 异常：{request['ticket']!r}"
    )
    H._assert(
        request["result_path"] == str(logs / "result.json"),
        f"pi e2e prompt result_path 异常：{request['result_path']!r}",
    )
    H._assert(request["run_dir"] == str(run_dir.resolve()), "pi e2e prompt run_dir 异常")

    env = record["env"]
    H._assert(
        env.get("DEEPSEEK_API_KEY") == env_extra["DEEPSEEK_API_KEY"], f"pi e2e 凭据未继承：{env!r}"
    )
    H._assert(env.get("DSH_HOME") == env_extra["DSH_HOME"], f"pi e2e DSH_HOME 未继承：{env!r}")
    H._assert(
        env.get("DSH_SESSION_ID") == env_extra["DSH_SESSION_ID"],
        f"pi e2e 不应清理宿主 DSH 变量：{env!r}",
    )
    H._assert(env.get("SE_VERIFY_153_MARKER") == "pi-e2e-153b", "pi e2e 未继承父环境标记")

    H.assert_logs(run_dir)
    H._assert(
        (logs / "pi-session" / "session.jsonl").is_file(), f"缺 pi-session：{logs / 'pi-session'}"
    )
    stdout_events = H.stdout_events(logs / "stdout.log")
    H._assert(
        any(event.get("type") == "message_end" for event in stdout_events),
        "pi e2e stdout.log 不是 pi JSONL 事件流",
    )
    result = H.read_json(logs / "result.json")
    H._assert(result.get("self_report") == "pi e2e fake", f"pi e2e result.json 异常：{result!r}")
    input_json = H.read_json(logs / "input.json")
    H._assert(input_json["ticket"]["id"] == H.TICKET_ID, f"pi e2e input.json 异常：{input_json!r}")
    print(
        f"  e2e: completed run_id={run_id} T1.1=DONE argv={argv[:8]}... cwd=worktree logs+session OK"
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    print("#153b verify: pi harness adapter (offline fake pi, real CLI entry)")
    with tempfile.TemporaryDirectory(prefix="se-verify-153b-") as raw:
        tmp = Path(raw)
        _check_capabilities()
        _check_argv()
        _check_direct_runs(tmp)
        _check_e2e(tmp)
    print(
        "OK 153b pi argv=-p --mode json --no-mcp + model + --tools; --session-dir isolation; "
        "result.json priority + JSONL fallbacks; real CLI e2e completed (T1.1 DONE); "
        "manifest/run_started harness='pi 1.8.0'"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
