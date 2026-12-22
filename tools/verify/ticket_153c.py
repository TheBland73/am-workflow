#!/usr/bin/env python3
"""#153c 验收：注册 DSH 适配器（dsh 0.3.0-rc.3 headless，离线假 dsh + 真实 CLI 入口）。

独立 Verify Author 编写（D-098），实现方只读。只用公开入口：
``se.runtime.capabilities_to_harness_args`` / ``CliAgentExecutor`` / ``harness_names``、
``se.config.load_config`` 与真实 ``python -m se run --idea`` 子进程；不联网。

覆盖（对应 BACKLOG 153c acceptance）：

1. 能力映射：含 fs:write 或 shell → ``--permission-mode workspace-write``，否则
   （含空能力）→ ``--permission-mode read-only``；拒绝 network/mcp/未知词；
2. headless argv ``dsh --profile headless --json --approval-policy never``，
   *dsh_args* 追加，**不注入 --model**，能力参数在末尾；
3. 配置：新增 ``dsh_bin``（默认 "dsh"）与 ``dsh_args``（默认空数组，非数组拒绝），
   ``[harness] default="dsh"`` 生效；
4. 运行期追加 ``--add-dir <run>/logs/<ticket>``，cwd 为票 worktree，stdout.log
   保存 --json NDJSON、stderr 落 stderr.log；子进程清理宿主 DSH 会话/权限变量
   （DSH_SESSION_ID / DSH_PROFILE / DSH_PROFILE_DIR / DSH_SHELL / DSH_WEB_URL /
   DSH_PERMISSION_MODE），保留 DSH_HOME 与 DEEPSEEK_API_KEY；
5. 输出解析（B2 收紧）：result.json 优先（bare 或 {"envelope": ...}）且允许
   partial 信封；否则只取**最后一个 final.text**；仅当没有任何 final 事件时才拼接
   text 事件；stdout 回退要求四键齐全，早期 text/信封与 partial 不得当结果；
   纯 JSON / 代码围栏 / 前后说明文字均可；
6. 离线端到端：临时 dsh.cmd 作为 dsh_bin，se.toml default="dsh"，真实 CLI 跑到
   completed（T1.1 DONE），记录 argv（--permission-mode workspace-write 与
   --add-dir）、cwd、env、日志与 manifest/run_started 版本。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness_153_helper as H  # noqa: E402

import se  # noqa: E402
from se.config import Config, load_config  # noqa: E402
from se.runtime import CliAgentExecutor, capabilities_to_harness_args, harness_names  # noqa: E402

FULL_CAPS = ("fs:read", "fs:write", "shell")
DSH_HEADLESS = ("dsh", "--profile", "headless", "--json", "--approval-policy", "never")
DSH_SESSION_VARS = (
    "DSH_SESSION_ID",
    "DSH_PROFILE",
    "DSH_PROFILE_DIR",
    "DSH_SHELL",
    "DSH_WEB_URL",
    "DSH_PERMISSION_MODE",
)
DSH_SENTINELS = {
    "DSH_SESSION_ID": "host-session-153c",
    "DSH_PROFILE": "desktop-153c",
    "DSH_PROFILE_DIR": "C:/dsh/profiles/desktop-153c",
    "DSH_SHELL": "1",
    "DSH_WEB_URL": "http://127.0.0.1:9/153c",
    "DSH_PERMISSION_MODE": "bypassPermissions",
    "DSH_HOME": "C:/dsh-home-153c",
    "DEEPSEEK_API_KEY": "sk-153c-offline",
    "SE_VERIFY_153_MARKER": "dsh-153c",
}


def _expect_error(
    types: type[BaseException] | tuple[type[BaseException], ...], fn: Any, label: str
) -> BaseException:
    try:
        fn()
    except types as error:
        return error
    raise AssertionError(f"{label}：应抛 {types}，实际没有抛")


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
    read_only = ["--permission-mode", "read-only"]
    workspace_write = ["--permission-mode", "workspace-write"]
    cases: list[tuple[tuple[str, ...], list[str]]] = [
        ((), read_only),
        (("fs:read",), read_only),
        (("fs:write",), workspace_write),
        (("shell",), workspace_write),
        (("fs:read", "fs:write"), workspace_write),
        (("fs:read", "shell"), workspace_write),
        (("fs:write", "shell"), workspace_write),
        (("fs:read", "fs:write", "shell"), workspace_write),
        (("shell", "fs:read", "fs:write"), workspace_write),
    ]
    for capabilities, expected in cases:
        got = capabilities_to_harness_args("dsh", capabilities)
        H._assert(
            got == expected,
            f"capabilities_to_harness_args('dsh', {capabilities!r}) = {got!r}，期望 {expected!r}",
        )
    for word in ("network", "mcp:filesystem", "fs:exec", "read"):
        _expect_error(
            ValueError,
            lambda word=word: capabilities_to_harness_args("dsh", (word,)),
            f"dsh 映射未拒绝能力 {word!r}",
        )
    H._assert("dsh" in harness_names(), f"harness_names() 未注册 dsh：{harness_names()!r}")
    print(
        "  capabilities: fs:write/shell->workspace-write else read-only; reject network/mcp/unknown"
    )


# --------------------------------------------------------------------------- #
# 2. argv construction
# --------------------------------------------------------------------------- #


def _check_argv() -> None:
    full = CliAgentExecutor("dsh", capabilities=FULL_CAPS, timeout_s=5).command
    H._assert(
        full == (*DSH_HEADLESS, "--permission-mode", "workspace-write"),
        f"dsh 全能力 argv 异常：{full!r}",
    )
    read_only = CliAgentExecutor("dsh", capabilities=(), timeout_s=5).command
    H._assert(
        read_only == (*DSH_HEADLESS, "--permission-mode", "read-only"),
        f"dsh 空能力 argv 异常：{read_only!r}",
    )
    ordered = CliAgentExecutor(
        "dsh",
        harness_args=("--foo", "bar"),
        capabilities=("fs:read",),
        timeout_s=5,
    ).command
    H._assert(
        ordered == (*DSH_HEADLESS, "--foo", "bar", "--permission-mode", "read-only"),
        f"dsh argv 顺序（headless → dsh_args → 能力）异常：{ordered!r}",
    )

    # DSH takes its model from the profile: no --model is ever injected, even
    # when a caller passes the role model it wired for claude/pi.
    with_model = CliAgentExecutor(
        "dsh", model="role-model-153c", capabilities=("fs:write",), timeout_s=5
    ).command
    H._assert(
        "--model" not in with_model,
        f"dsh 不应注入 --model（模型由 profile 决定）：{with_model!r}",
    )
    H._assert(
        with_model == (*DSH_HEADLESS, "--permission-mode", "workspace-write"),
        f"dsh model 参数影响了 argv：{with_model!r}",
    )
    print(
        "  argv: --profile headless --json --approval-policy never; dsh_args; workspace-write; no --model"
    )


# --------------------------------------------------------------------------- #
# 3. config: dsh_bin / dsh_args
# --------------------------------------------------------------------------- #


def _check_config(tmp: Path) -> None:
    defaults = Config()
    H._assert(
        defaults.harness.dsh_bin == "dsh", f"dsh_bin 默认值异常：{defaults.harness.dsh_bin!r}"
    )
    H._assert(
        defaults.harness.dsh_args == (), f"dsh_args 默认值异常：{defaults.harness.dsh_args!r}"
    )

    missing = load_config(tmp / "no-such-153c.toml")
    H._assert(
        missing.harness.dsh_bin == "dsh", f"缺省配置 dsh_bin 异常：{missing.harness.dsh_bin!r}"
    )
    H._assert(
        missing.harness.dsh_args == (), f"缺省配置 dsh_args 异常：{missing.harness.dsh_args!r}"
    )

    config_path = tmp / "dsh_config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[harness]",
                'default = "dsh"',
                'dsh_bin = "C:/tools/dsh.cmd"',
                'dsh_args = ["--foo", "bar"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    H._assert(config.harness.default == "dsh", f"default='dsh' 未生效：{config.harness.default!r}")
    H._assert(
        config.harness.dsh_bin == "C:/tools/dsh.cmd", f"dsh_bin 未加载：{config.harness.dsh_bin!r}"
    )
    H._assert(
        config.harness.dsh_args == ("--foo", "bar"), f"dsh_args 未加载：{config.harness.dsh_args!r}"
    )

    invalid_args = [
        ("string", '[harness]\ndsh_args = "foo"\n', "harness.dsh_args"),
        ("inline-table", "[harness]\ndsh_args = { a = 1 }\n", "harness.dsh_args"),
        ("int-array", "[harness]\ndsh_args = [1]\n", "harness.dsh_args"),
        ("empty-string", '[harness]\ndsh_args = [""]\n', "harness.dsh_args"),
    ]
    for label, text, needle in invalid_args:
        path = tmp / f"bad_dsh_args_{label}.toml"
        path.write_text(text, encoding="utf-8")
        error = _expect_error(
            (TypeError, ValueError),
            lambda path=path: load_config(path),
            f"dsh_args 非法值（{label}）未被拒绝",
        )
        H._assert(needle in str(error), f"dsh_args 非法值（{label}）错误信息缺 {needle}：{error}")
    for label, text in [
        ("empty", '[harness]\ndsh_bin = ""\n'),
        ("int", "[harness]\ndsh_bin = 5\n"),
    ]:
        path = tmp / f"bad_dsh_bin_{label}.toml"
        path.write_text(text, encoding="utf-8")
        error = _expect_error(
            (TypeError, ValueError),
            lambda path=path: load_config(path),
            f"dsh_bin 非法值（{label}）未被拒绝",
        )
        H._assert(
            "harness.dsh_bin" in str(error), f"dsh_bin 非法值错误信息缺 harness.dsh_bin：{error}"
        )
    print("  config: dsh_bin='dsh' / dsh_args=() defaults; TOML load; non-array/int/empty rejected")


# --------------------------------------------------------------------------- #
# 4. direct executor runs: argv, add-dir, cwd, env scrub, output parsing
# --------------------------------------------------------------------------- #


def _configure(fake: H.FakeHarness, **changes: Any) -> None:
    settings: dict[str, Any] = {
        "result_mode": "result_json",
        "result_wrapper": "bare",
        "self_report": "dsh-default",
        "stdout_self_report": None,
        "result_envelope": None,
        "stdout_envelope": None,
        "final_text": None,
        "final_texts": None,
        "text_style": "plain",
        "dsh_style": "final",
        "decoy_earlier": False,
        "exit_code": 0,
        "sleep_s": 0,
    }
    settings.update(changes)
    fake.update(**settings)


def _check_direct_runs(tmp: Path) -> None:
    work = tmp / "dsh_direct"
    work.mkdir()
    fake = H.write_fake_harness(work, "dsh", version="0.3.0-rc.3")
    worktree = work / "worktree"
    worktree.mkdir()

    _configure(
        fake,
        self_report="dsh-result-json",
        stdout_self_report="dsh-stdout-decoy",
        decoy_earlier=True,
    )
    executor = CliAgentExecutor(
        str(fake.wrapper), cwd=worktree, timeout_s=40, capabilities=FULL_CAPS
    )
    with _patched_env(DSH_SENTINELS):
        outcome = executor.run(H.ticket(), work / "run_result_json")
        parent_env_after = {key: os.environ.get(key) for key in DSH_SENTINELS}

    H._assert(outcome["returncode"] == 0, f"假 dsh 运行失败：{outcome!r}")
    result = outcome["result"]
    H._assert(isinstance(result, dict), f"dsh result.json 未解析：{result!r}")
    H._assert(
        result.get("self_report") == "dsh-result-json",
        f"dsh 未让 result.json 优先于 final.text：{result.get('self_report')!r}",
    )
    H._assert(parent_env_after == DSH_SENTINELS, f"父进程 env 被 run() 污染：{parent_env_after!r}")

    logs = H.log_dir_of(work / "run_result_json")
    records = fake.records("run")
    H._assert(len(records) == 1, f"假 dsh 调用次数 {len(records)} != 1")
    record = records[0]
    argv = record["argv"]
    expected_argv = [
        "--profile",
        "headless",
        "--json",
        "--approval-policy",
        "never",
        "--permission-mode",
        "workspace-write",
        "--add-dir",
        str(logs),
    ]
    H._assert(argv == expected_argv, f"dsh argv 异常：\n  got={argv!r}\n  want={expected_argv!r}")
    H._assert("--model" not in argv, f"dsh 不应含 --model：{argv!r}")
    H._assert(
        Path(record["cwd"]).resolve() == worktree.resolve(),
        f"dsh 子进程 cwd 不是票 worktree：{record['cwd']!r}",
    )

    prompt = H.prompt_text(record["prompt"])
    H._assert(
        prompt.startswith(
            "Execute the ticket described by the following input package. "
            "Write the output envelope JSON object to "
        ),
        f"dsh stdin prompt 前缀变化：{prompt[:120]!r}",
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
        any(event.get("type") == "final" for event in stdout_events),
        f"stdout.log 不是 dsh --json NDJSON：{stdout_log[:120]!r}",
    )
    H._assert(outcome["stdout"] == stdout_log, "outcome stdout 与 stdout.log 不一致")
    H._assert((logs / "stderr.log").read_text(encoding="utf-8") == "", "stderr.log 应为空")

    env = record["env"]
    for name in DSH_SESSION_VARS:
        H._assert(env.get(name) is None, f"dsh 未清理宿主会话变量 {name}：{env.get(name)!r}")
    H._assert(env.get("DSH_HOME") == DSH_SENTINELS["DSH_HOME"], f"dsh 未保留 DSH_HOME：{env!r}")
    H._assert(
        env.get("DEEPSEEK_API_KEY") == DSH_SENTINELS["DEEPSEEK_API_KEY"],
        f"dsh 未保留 DEEPSEEK_API_KEY：{env!r}",
    )
    H._assert(env.get("SE_VERIFY_153_MARKER") == "dsh-153c", f"dsh 未继承父环境标记：{env!r}")

    # --- result.json wrapped as {"envelope": ...} -----------------------------
    _configure(fake, self_report="dsh-wrapped", result_wrapper="wrapped")
    wrapped = executor.run(H.ticket(), work / "run_wrapped")
    H._assert(
        isinstance(wrapped["result"], dict)
        and wrapped["result"].get("self_report") == "dsh-wrapped",
        f"dsh result.json 包裹信封未解析：{wrapped['result']!r}",
    )

    # --- stdout fallbacks (no result.json) ------------------------------------
    final_cases = [
        ("plain", {"text_style": "plain"}, "dsh-final-plain"),
        ("fenced", {"text_style": "fenced"}, "dsh-final-fenced"),
        ("prose", {"text_style": "prose"}, "dsh-final-prose"),
    ]
    for index, (label, overrides, self_report) in enumerate(final_cases):
        _configure(
            fake, result_mode="stdout", self_report=self_report, decoy_earlier=True, **overrides
        )
        run_dir = work / f"run_final_{index}_{label}"
        outcome = executor.run(H.ticket(), run_dir)
        H._assert(outcome["returncode"] == 0, f"dsh final {label} 运行失败：{outcome!r}")
        H._assert(
            not (H.log_dir_of(run_dir) / "result.json").exists(),
            f"dsh final {label} 场景不应写 result.json",
        )
        parsed = outcome["result"]
        H._assert(
            isinstance(parsed, dict) and parsed.get("self_report") == self_report,
            f"dsh final {label} 信封未提取：{parsed!r}",
        )

    # final is absent: concatenate the text events, then extract the envelope.
    _configure(fake, result_mode="stdout", dsh_style="text_only", self_report="dsh-text-only")
    text_only = executor.run(H.ticket(), work / "run_text_only")
    H._assert(text_only["returncode"] == 0, f"dsh text 事件回退运行失败：{text_only!r}")
    parsed = text_only["result"]
    H._assert(
        isinstance(parsed, dict) and parsed.get("self_report") == "dsh-text-only",
        f"dsh 缺失 final 时未拼接 text 事件提取信封：{parsed!r}",
    )
    H._assert(
        parsed.get("payload") == {} and "files_modified" in parsed,
        f"dsh text-only 信封字段不完整：{parsed!r}",
    )

    # --- B2: a final event suppresses the text fallback; only the last final --
    _configure(
        fake,
        result_mode="stdout",
        self_report="must-not-be-used",
        decoy_earlier=True,
        final_text="I could not complete the ticket.",
    )
    final_not_envelope = executor.run(H.ticket(), work / "run_final_not_envelope")
    H._assert(
        final_not_envelope["returncode"] == 0,
        f"dsh final-not-envelope 运行失败：{final_not_envelope!r}",
    )
    H._assert(
        final_not_envelope["result"] is None,
        "dsh 存在 final 时只取最后一个 final.text；final 非信封时不得回退到 text 事件里的"
        f" EARLIER 信封：{final_not_envelope['result']!r}",
    )
    H._assert(
        "decoy text event 1" in final_not_envelope["stdout"],
        "测试前提：stdout 里应含早期 text 信封（decoy）",
    )

    earlier_envelope_json = json.dumps(
        {
            "files_modified": [{"path": "src/app.py", "change": "created"}],
            "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
            "payload": {},
            "self_report": "EARLIER-FINAL",
        },
        ensure_ascii=False,
    )
    _configure(
        fake,
        result_mode="stdout",
        final_texts=[earlier_envelope_json, "I could not complete the ticket."],
    )
    last_final_not_envelope = executor.run(H.ticket(), work / "run_last_final_not_envelope")
    H._assert(
        last_final_not_envelope["result"] is None,
        "dsh 应只取最后一个 final.text（不能取更早 final 的信封）："
        f"{last_final_not_envelope['result']!r}",
    )
    _configure(
        fake,
        result_mode="stdout",
        final_texts=["I could not complete the ticket.", earlier_envelope_json],
    )
    last_final_envelope = executor.run(H.ticket(), work / "run_last_final_envelope")
    H._assert(
        isinstance(last_final_envelope["result"], dict)
        and last_final_envelope["result"].get("self_report") == "EARLIER-FINAL",
        f"dsh 最后一个 final.text 若是信封应被采用：{last_final_envelope['result']!r}",
    )

    # stdout fallback requires the complete 4-key envelope (partial is not a result).
    partial_cases = [
        ("payload_only", {"payload": 1}),
        ("missing_self_report", {"files_modified": [], "evidence": [], "payload": {}}),
    ]
    for label, partial in partial_cases:
        _configure(fake, result_mode="stdout", stdout_envelope=partial)
        partial_outcome = executor.run(H.ticket(), work / f"run_stdout_partial_{label}")
        H._assert(
            partial_outcome["result"] is None,
            f"dsh stdout 部分信封（{label}）不得当结果：{partial_outcome['result']!r}",
        )
    _configure(fake, result_mode="stdout", dsh_style="text_only", stdout_envelope={"payload": 1})
    text_only_partial = executor.run(H.ticket(), work / "run_text_only_partial")
    H._assert(
        text_only_partial["result"] is None,
        f"dsh text 拼接后只有部分信封也不得当结果：{text_only_partial['result']!r}",
    )

    # result.json keeps accepting a partial envelope (existing #153 semantics).
    for label, partial in partial_cases:
        _configure(fake, result_mode="result_json", result_envelope=partial)
        partial_result = executor.run(H.ticket(), work / f"run_result_partial_{label}")
        H._assert(
            partial_result["result"] == partial,
            f"dsh result.json 部分信封（{label}）应被接受：{partial_result['result']!r}",
        )

    # --- with_cwd clone --------------------------------------------------------
    alt = work / "alt"
    alt.mkdir()
    worktree_b = work / "worktree_b"
    worktree_b.mkdir()
    _configure(fake, self_report="dsh-clone")
    base = CliAgentExecutor(str(fake.wrapper), cwd=alt, timeout_s=40, capabilities=("fs:read",))
    clone = base.with_cwd(worktree_b)
    clone_outcome = clone.run(H.ticket(), work / "run_clone")
    H._assert(clone_outcome["returncode"] == 0, f"dsh clone 运行失败：{clone_outcome!r}")
    clone_record = fake.records("run")[-1]
    H._assert(
        Path(clone_record["cwd"]).resolve() == worktree_b.resolve(),
        f"with_cwd 未把 dsh 子进程 cwd 切到 worktree_b：{clone_record['cwd']!r}",
    )
    H._assert(
        H.arg_value(clone_record["argv"], "--permission-mode") == "read-only",
        f"dsh clone 能力映射异常：{clone_record['argv']!r}",
    )
    H._assert(
        H.arg_value(clone_record["argv"], "--add-dir")
        == str(work / "run_clone" / "logs" / H.TICKET_ID),
        f"dsh clone --add-dir 异常：{clone_record['argv']!r}",
    )
    original_outcome = base.run(H.ticket(), work / "run_original_cwd")
    H._assert(original_outcome["returncode"] == 0, "dsh 原 executor（cwd=alt）运行失败")
    original_record = fake.records("run")[-1]
    H._assert(
        Path(original_record["cwd"]).resolve() == alt.resolve(),
        f"with_cwd 克隆污染了原 executor 的 cwd：{original_record['cwd']!r}",
    )

    # --- exit code preserved ----------------------------------------------------
    _configure(fake, self_report="dsh-exit", exit_code=7)
    code_outcome = executor.run(H.ticket(), work / "run_exit7")
    H._assert(
        code_outcome["returncode"] == 7, f"dsh 非零退出码未保留：{code_outcome['returncode']!r}"
    )
    _configure(fake)
    print(
        "  direct runs: --add-dir logs dir, cwd, env scrub (6 session/permission vars; "
        "DSH_HOME/key kept), result.json priority, last-final-only/text-only fallbacks, "
        "4-key stdout, partial result.json, clone, exit code"
    )


# --------------------------------------------------------------------------- #
# 5. offline end-to-end via the real CLI
# --------------------------------------------------------------------------- #


def _check_e2e(tmp: Path) -> None:
    work = tmp / "dsh_e2e"
    work.mkdir()
    fake = H.write_fake_harness(work, "dsh", version="0.3.0-rc.3", self_report="dsh e2e fake")
    H.write_harness_config(work, "dsh", fake.wrapper, ["--fake-extra"])
    env_extra = {**DSH_SENTINELS, "SE_VERIFY_153_MARKER": "dsh-e2e-153c"}
    proc = H.run_cli(work, "153c offline dsh e2e", env_extra=env_extra, timeout=300)
    run_id = H.run_id_of(proc)
    run_dir = work / "runs" / run_id
    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)

    H._assert(state["status"] == "completed", f"dsh e2e run 未 completed：{state['status']!r}")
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
        manifest["versions"].get("harness") == "dsh 0.3.0-rc.3",
        f"manifest.versions.harness 未保留预发布后缀：{manifest['versions']!r}",
    )
    H._assert(
        manifest["versions"].get("se") == se.__version__,
        f"versions.se 丢失：{manifest['versions']!r}",
    )
    H._assert(
        events[0].get("event") == "run_started", f"events 第一行不是 run_started：{events[0]!r}"
    )
    H._assert(
        events[0].get("harness") == "dsh 0.3.0-rc.3",
        f"run_started.harness 异常：{events[0].get('harness')!r}",
    )
    H._assert(
        not any(item.get("event") == "retry_scheduled" for item in events),
        "dsh e2e 不应有 retry_scheduled",
    )
    H._assert(
        not any(item.get("event") == "quarantine_created" for item in events),
        "dsh e2e 不应有 quarantine_created",
    )

    records = fake.records("run")
    H._assert(len(records) == 1, f"dsh e2e 编码票调用次数 {len(records)} != 1")
    record = records[0]
    logs = H.log_dir_of(run_dir)
    argv = record["argv"]
    expected_argv = [
        "--profile",
        "headless",
        "--json",
        "--approval-policy",
        "never",
        "--fake-extra",
        "--permission-mode",
        "workspace-write",
        "--add-dir",
        str(logs),
    ]
    H._assert(
        argv == expected_argv, f"dsh e2e argv 异常：\n  got={argv!r}\n  want={expected_argv!r}"
    )
    H._assert("--model" not in argv, f"dsh e2e 不应含 --model：{argv!r}")

    worktree = H.worktree_path(work, run_id)
    H._assert(
        Path(record["cwd"]).resolve() == worktree.resolve(),
        f"dsh e2e cwd 不是票 worktree：{record['cwd']!r} != {worktree}",
    )
    H._assert(
        Path(ticket.get("worktree", "")).resolve() == worktree.resolve(),
        f"state 票 worktree 与记录 cwd 不一致：{ticket.get('worktree')!r}",
    )

    prompt = H.prompt_text(record["prompt"])
    H._assert(
        prompt.startswith("Execute the ticket described by the following input package. "),
        "dsh e2e prompt 前缀异常",
    )
    request = H.prompt_request(record["prompt"])
    H._assert(
        request["ticket"]["id"] == H.TICKET_ID, f"dsh e2e prompt ticket 异常：{request['ticket']!r}"
    )
    H._assert(
        request["result_path"] == str(logs / "result.json"),
        f"dsh e2e prompt result_path 异常：{request['result_path']!r}",
    )
    H._assert(request["run_dir"] == str(run_dir.resolve()), "dsh e2e prompt run_dir 异常")

    env = record["env"]
    for name in DSH_SESSION_VARS:
        H._assert(env.get(name) is None, f"dsh e2e 未清理宿主会话变量 {name}：{env.get(name)!r}")
    H._assert(env.get("DSH_HOME") == env_extra["DSH_HOME"], f"dsh e2e 未保留 DSH_HOME：{env!r}")
    H._assert(
        env.get("DEEPSEEK_API_KEY") == env_extra["DEEPSEEK_API_KEY"],
        f"dsh e2e 未保留 DEEPSEEK_API_KEY：{env!r}",
    )
    H._assert(env.get("SE_VERIFY_153_MARKER") == "dsh-e2e-153c", "dsh e2e 未继承父环境标记")

    H.assert_logs(run_dir)
    stdout_events = H.stdout_events(logs / "stdout.log")
    H._assert(
        any(event.get("type") == "final" for event in stdout_events),
        "dsh e2e stdout.log 不是 --json NDJSON（缺 final 事件）",
    )
    result = H.read_json(logs / "result.json")
    H._assert(result.get("self_report") == "dsh e2e fake", f"dsh e2e result.json 异常：{result!r}")
    input_json = H.read_json(logs / "input.json")
    H._assert(input_json["ticket"]["id"] == H.TICKET_ID, f"dsh e2e input.json 异常：{input_json!r}")
    print(
        f"  e2e: completed run_id={run_id} T1.1=DONE argv={argv[:7]}... cwd=worktree "
        "env scrubbed logs OK"
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    print("#153c verify: DSH harness adapter (offline fake dsh, real CLI entry)")
    with tempfile.TemporaryDirectory(prefix="se-verify-153c-") as raw:
        tmp = Path(raw)
        _check_capabilities()
        _check_argv()
        _check_config(tmp)
        _check_direct_runs(tmp)
        _check_e2e(tmp)
    print(
        "OK 153c dsh argv=--profile headless --json --approval-policy never + dsh_args + "
        "--permission-mode; no --model; --add-dir logs; DSH session/permission env scrubbed "
        "(incl DSH_PERMISSION_MODE); result.json (partial allowed) / last-final-only / "
        "text-only 4-key stdout parsing; real CLI e2e completed (T1.1 DONE); "
        "manifest/run_started harness='dsh 0.3.0-rc.3'"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
