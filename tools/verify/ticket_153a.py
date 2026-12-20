#!/usr/bin/env python3
"""#153a 验收：harness 适配器注册表与能力映射（claude 兼容迁移）。

独立 Verify Author 编写（D-098），实现方只读。脚本只打公开入口：
``se.runtime.harness_names`` / ``capabilities_to_harness_args`` /
``capabilities_to_claude_args`` / ``CliAgentExecutor``、``se.roles.load_roles``、
``se.run``，以及真实 ``python -m se run`` 子进程。

覆盖（对应 BACKLOG 153a acceptance）：

1. ``harness_registry.py`` 存在 ``HarnessSpec``，``CliAgentExecutor`` 改由注册表解析；
2. ``harness_names()`` 返回排序的已注册名（含 claude）；claude 能力映射与旧
   ``capabilities_to_claude_args`` 逐项一致，并拒绝 network / mcp:* / 未知词；
3. claude 行为零变化：argv 形态、路径形态、role model 追加、operator --model
   不重复、能力参数在末尾、with_cwd 克隆、stdin prompt、stdout 与 result.json
   信封解析、未注册名构造即 ValueError；
4. ``se.roles.load_roles`` 遇到 role 显式 harness 或 default_harness 回退的未注册名
   启动即 ValueError（消息含该名）；既有七角色加载不变；
5. 既有 claude 回归测试全绿（定向 pytest）。
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness_153_helper as H  # noqa: E402

import se  # noqa: E402
from se.config import load_config  # noqa: E402
from se.roles import load_roles  # noqa: E402
from se.runtime import (  # noqa: E402
    CliAgentExecutor,
    capabilities_to_claude_args,
    capabilities_to_harness_args,
    harness_names,
)

REPO = H.REPO
ROLES = REPO / "roles"
REGISTRY_FILE = REPO / "src" / "se" / "runtime" / "_internal" / "harness_registry.py"
CLI_AGENT_FILE = REPO / "src" / "se" / "runtime" / "_internal" / "cli_agent.py"
ROLE_CODES = {
    "architect",
    "coder",
    "evaluator",
    "fixer",
    "planner",
    "pm",
    "reviewer",
    "tester",
}
CLAUDE_HEADLESS = (
    "claude",
    "-p",
    "--output-format",
    "json",
    "--permission-mode",
    "acceptEdits",
)


def _expect_value_error(fn: Any, label: str) -> ValueError:
    try:
        fn()
    except ValueError as error:
        return error
    raise AssertionError(f"{label}：应抛 ValueError，实际没有抛")


@contextlib.contextmanager
def _patched_env(values: dict[str, str], *, remove: tuple[str, ...] = ()) -> Iterator[None]:
    old = {key: os.environ.get(key) for key in (*values, *remove)}
    try:
        for key in remove:
            os.environ.pop(key, None)
        os.environ.update(values)
        yield
    finally:
        for key, previous in old.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


# --------------------------------------------------------------------------- #
# 1. registry shape
# --------------------------------------------------------------------------- #


def _check_registry_shape() -> None:
    H._assert(REGISTRY_FILE.is_file(), f"缺注册表模块：{REGISTRY_FILE}")
    registry_text = REGISTRY_FILE.read_text(encoding="utf-8")
    H._assert(
        "HarnessSpec" in registry_text,
        "harness_registry.py 未定义/引用 HarnessSpec 注册表",
    )
    cli_text = CLI_AGENT_FILE.read_text(encoding="utf-8")
    H._assert(
        "harness_registry" in cli_text,
        "CliAgentExecutor 未改由 harness_registry 注册表解析（cli_agent.py 未引用它）",
    )
    names = harness_names()
    H._assert(isinstance(names, tuple), f"harness_names() 应返回 tuple，实际 {type(names)}")
    H._assert(names == tuple(sorted(names)), f"harness_names() 未排序：{names!r}")
    H._assert(len(set(names)) == len(names), f"harness_names() 有重名：{names!r}")
    H._assert("claude" in names, f"harness_names() 未包含 claude：{names!r}")
    print(f"  registry: names={names}")


# --------------------------------------------------------------------------- #
# 2. capability mapping
# --------------------------------------------------------------------------- #


def _check_capability_mapping() -> None:
    cases: list[tuple[tuple[str, ...], list[str]]] = [
        ((), []),
        (("fs:read",), ["--allowedTools", "Read,Glob,Grep"]),
        (("fs:write",), ["--allowedTools", "Write,Edit,NotebookEdit"]),
        (("shell",), ["--allowedTools", "Bash"]),
        (("fs:read", "fs:write"), ["--allowedTools", "Read,Glob,Grep,Write,Edit,NotebookEdit"]),
        (("fs:read", "shell"), ["--allowedTools", "Read,Glob,Grep,Bash"]),
        (("fs:write", "shell"), ["--allowedTools", "Write,Edit,NotebookEdit,Bash"]),
        (
            ("fs:read", "fs:write", "shell"),
            ["--allowedTools", "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash"],
        ),
        # The neutral vocabulary is a set: input order must not matter.
        (
            ("shell", "fs:write", "fs:read"),
            ["--allowedTools", "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash"],
        ),
    ]
    for capabilities, expected in cases:
        got = capabilities_to_harness_args("claude", capabilities)
        legacy = capabilities_to_claude_args(capabilities)
        H._assert(
            got == expected,
            f"capabilities_to_harness_args('claude', {capabilities!r}) = {got!r}，期望 {expected!r}",
        )
        H._assert(
            got == legacy,
            f"claude 映射与 capabilities_to_claude_args 不一致：{got!r} != {legacy!r}",
        )

    for word in ("network", "mcp:filesystem", "fs:exec", "unknown-word"):
        error = _expect_value_error(
            lambda word=word: capabilities_to_harness_args("claude", (word,)),
            f"harness 映射未拒绝能力 {word!r}",
        )
        H._assert(str(error).strip() != "", f"拒绝 {word!r} 的 ValueError 消息为空")
        _expect_value_error(
            lambda word=word: capabilities_to_claude_args((word,)),
            f"旧 capabilities_to_claude_args 未拒绝 {word!r}",
        )

    _expect_value_error(
        lambda: capabilities_to_harness_args("codex", ("fs:read",)),
        "未知 harness 名 codex 未抛 ValueError",
    )
    print("  capabilities: claude == legacy; reject network/mcp/unknown; unknown harness rejected")


# --------------------------------------------------------------------------- #
# 3. claude argv / clone / constructor contract
# --------------------------------------------------------------------------- #


def _check_claude_argv(tmp: Path) -> None:
    executor = CliAgentExecutor("claude", timeout_s=5)
    H._assert(executor.command == CLAUDE_HEADLESS, f"claude 基础 argv 变化：{executor.command!r}")
    H._assert(executor.timeout_s == 5, f"timeout_s 丢失：{executor.timeout_s!r}")

    # ``claude.CMD`` and an absolute path to a claude.* file must keep the flags.
    for token in (
        "claude.CMD",
        str(tmp / "tools" / "claude.CMD"),
        str(tmp / "tools" / "claude.exe"),
    ):
        command = CliAgentExecutor(token, timeout_s=5).command
        H._assert(command[0] == token, f"claude bin 形态被改写：{command[0]!r} != {token!r}")
        H._assert(
            command[1:] == CLAUDE_HEADLESS[1:],
            f"claude 路径形态 {token!r} 丢了注册表参数：{command!r}",
        )

    model_cmd = CliAgentExecutor("claude", model="claude-sonnet-5-5", timeout_s=5).command
    H._assert(
        model_cmd == (*CLAUDE_HEADLESS, "--model", "claude-sonnet-5-5"),
        f"role model 未按契约追加：{model_cmd!r}",
    )

    operator = CliAgentExecutor(
        "claude", harness_args=("--model", "operator-model"), model="role-model", timeout_s=5
    ).command
    H._assert(operator.count("--model") == 1, f"operator --model 被重复：{operator!r}")
    H._assert(
        H.arg_value(list(operator), "--model") == "operator-model",
        f"operator --model 未优先：{operator!r}",
    )

    full = CliAgentExecutor(
        "claude",
        harness_args=("--verbose",),
        model="role-model",
        capabilities=("fs:read", "fs:write", "shell"),
        timeout_s=5,
    ).command
    expected = (
        *CLAUDE_HEADLESS,
        "--verbose",
        "--model",
        "role-model",
        "--allowedTools",
        "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash",
    )
    H._assert(full == expected, f"claude argv 顺序变化：\n  got={full!r}\n  want={expected!r}")

    base = CliAgentExecutor("claude", timeout_s=5)
    clone = base.with_cwd(tmp / "wt")
    H._assert(clone is not base, "with_cwd 应返回克隆而不是原对象")
    H._assert(clone.command == base.command, "with_cwd 改变了 command")
    H._assert(clone.timeout_s == base.timeout_s, "with_cwd 改变了 timeout_s")

    for name in ("codex", "claude-code", "unknown"):
        error = _expect_value_error(
            lambda name=name: CliAgentExecutor(name, timeout_s=5),
            f"未注册 harness {name!r} 未在构造时拒绝",
        )
        H._assert("harness" in str(error).lower(), f"未注册 harness 错误消息无 harness：{error}")
    print(
        "  argv: headless flags, bin paths, role/operator model, capability args last, clone, reject"
    )


# --------------------------------------------------------------------------- #
# 4. roles loader rejects unregistered harness at startup
# --------------------------------------------------------------------------- #


def _check_load_roles(tmp: Path) -> None:
    roles = load_roles()
    H._assert(set(roles) == ROLE_CODES, f"既有七角色加载异常：{sorted(roles)}")
    H._assert(roles["coder"].harness == "claude", f"coder harness 变化：{roles['coder'].harness!r}")
    H._assert(
        set(roles["coder"].capabilities) == {"fs:read", "fs:write", "shell"},
        f"coder capabilities 变化：{roles['coder'].capabilities!r}",
    )

    # (a) an explicit role ``harness`` naming an unregistered harness.
    explicit_root = tmp / "roles_explicit"
    shutil.copytree(ROLES, explicit_root)
    coder = explicit_root / "coder" / "role.yaml"
    original = coder.read_text(encoding="utf-8")
    H._assert("harness: claude" in original, "测试前提：coder/role.yaml 应声明 harness: claude")
    coder.write_text(original.replace("harness: claude", "harness: codex", 1), encoding="utf-8")
    try:
        load_roles(root=explicit_root, default_harness="claude")
    except ValueError as error:
        H._assert("codex" in str(error), f"未知 role harness 错误消息不含 harness 名：{error}")
    else:
        raise AssertionError("role 显式 harness: codex 未被 load_roles 拒绝")

    # (b) the default_harness fallback value names an unregistered harness.
    fallback_root = tmp / "roles_fallback"
    shutil.copytree(ROLES, fallback_root)
    coder = fallback_root / "coder" / "role.yaml"
    lines = [
        line
        for line in coder.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("harness:")
    ]
    coder.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        load_roles(root=fallback_root, default_harness="codex")
    except ValueError as error:
        H._assert("codex" in str(error), f"未知 default_harness 错误消息不含 harness 名：{error}")
    else:
        raise AssertionError("default_harness=codex 未被 load_roles 拒绝")

    # (c) se.run with an unregistered configured harness fails at startup, before any run dir.
    config_path = tmp / "unknown_harness.toml"
    config_path.write_text('[harness]\ndefault = "codex"\n', encoding="utf-8")
    runs_dir = tmp / "runs_unknown_harness"
    try:
        se.run("unknown harness 153a", config=load_config(config_path), runs_dir=runs_dir)
    except ValueError as error:
        H._assert("codex" in str(error), f"se.run 未知 harness 错误消息不含 harness 名：{error}")
    else:
        raise AssertionError("se.run 未拒绝未注册 harness default=codex")
    H._assert(not runs_dir.exists(), f"未知 harness 不应创建 run 目录：{runs_dir}")
    print(
        "  roles: explicit unknown harness, default_harness fallback, se.run default all rejected"
    )


# --------------------------------------------------------------------------- #
# 5. claude runtime: stdin prompt, stdout/result.json envelopes, cwd, env
# --------------------------------------------------------------------------- #


def _check_claude_runtime(tmp: Path) -> None:
    work = tmp / "claude_runtime"
    work.mkdir()
    fake = H.write_fake_harness(work, "claude", version="2.9.0", self_report="fake claude 153a")
    worktree = work / "worktree"
    worktree.mkdir()
    alt = work / "alt"
    alt.mkdir()
    run_1, run_2 = work / "run1", work / "run2"

    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = os.pathsep.join([str(fake.wrapper.parent), old_path])
    try:
        with _patched_env(
            {
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": "host-haiku-153a",
                "SE_VERIFY_153_MARKER": "claude-153a",
            }
        ):
            executor = CliAgentExecutor(
                "claude",
                cwd=alt,
                timeout_s=40,
                capabilities=("fs:read", "fs:write", "shell"),
                model="role-model",
            )
            clone = executor.with_cwd(worktree)
            outcome = clone.run(H.ticket(), run_1)
            executor.run(H.ticket(), run_2)
            env_after = {
                key: os.environ.get(key)
                for key in ("ANTHROPIC_DEFAULT_HAIKU_MODEL", "SE_VERIFY_153_MARKER")
            }
    finally:
        os.environ["PATH"] = old_path

    H._assert(outcome["returncode"] == 0, f"假 claude 运行失败：{outcome!r}")
    result = outcome["result"]
    H._assert(isinstance(result, dict), f"result.json bare envelope 未解析：{result!r}")
    H._assert(result.get("self_report") == "fake claude 153a", f"信封 self_report：{result!r}")
    H._assert(
        result.get("payload") == {} and "files_modified" in result,
        f"信封字段不完整：{result!r}",
    )

    records = fake.records("run")
    H._assert(len(records) == 2, f"假 claude 调用次数 {len(records)} != 2")
    first, second_record = records
    H._assert(
        Path(first["cwd"]).resolve() == worktree.resolve(),
        f"with_cwd 未作用于子进程 cwd：{first['cwd']!r} != {worktree}",
    )
    H._assert(
        Path(second_record["cwd"]).resolve() == alt.resolve(),
        f"with_cwd 污染了原 executor 的 cwd：{second_record['cwd']!r} != {alt}",
    )

    expected_argv = [
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits",
        "--model",
        "role-model",
        "--allowedTools",
        "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash",
    ]
    H._assert(first["argv"] == expected_argv, f"假 claude argv 异常：{first['argv']!r}")
    H._assert(
        second_record["argv"] == expected_argv,
        f"clone 后原 executor argv 变化：{second_record['argv']!r}",
    )

    prompt = H.prompt_text(first["prompt"])
    H._assert(
        prompt.startswith(
            "Execute the ticket described by the following input package. "
            "Write the output envelope JSON object to "
        ),
        f"claude stdin prompt 前缀变化：{prompt[:120]!r}",
    )
    request = H.prompt_request(first["prompt"])
    logs = H.log_dir_of(run_1)
    H._assert(
        request["result_path"] == str(logs / "result.json"),
        f"prompt 中 result_path 异常：{request['result_path']!r}",
    )
    H._assert(
        request["ticket"]["id"] == H.TICKET_ID,
        f"prompt 中 ticket id 异常：{request['ticket']!r}",
    )
    input_json = H.read_json(logs / "input.json")
    H._assert(input_json["ticket"]["id"] == H.TICKET_ID, f"input.json 内容异常：{input_json!r}")
    H._assert(input_json["result_path"] == str(logs / "result.json"), "input.json result_path 异常")
    H._assert(input_json["run_dir"] == str(run_1.resolve()), "input.json run_dir 异常")

    for name in ("input.json", "stdout.log", "stderr.log", "result.json"):
        H._assert((logs / name).is_file(), f"缺日志文件：{logs / name}")
    stdout_text = (logs / "stdout.log").read_text(encoding="utf-8")
    H._assert(
        '"type": "result"' in stdout_text, f"stdout.log 不像 claude 回执：{stdout_text[:120]!r}"
    )
    H._assert(
        first["env"].get("ANTHROPIC_DEFAULT_HAIKU_MODEL") is None, "claude 未清理宿主模型覆盖"
    )
    H._assert(first["env"].get("SE_VERIFY_153_MARKER") == "claude-153a", "claude 未继承父环境标记")
    H._assert(
        env_after
        == {
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "host-haiku-153a",
            "SE_VERIFY_153_MARKER": "claude-153a",
        },
        f"父进程 env 被污染：{env_after!r}",
    )

    # --- stdout envelope parsing (no result.json), both v1 shapes -----------
    fake.update(result_mode="stdout", claude_stdout_style="result_string")
    executor = CliAgentExecutor(
        str(fake.wrapper),
        cwd=worktree,
        timeout_s=40,
        capabilities=("fs:read",),
        model="role-model",
    )
    stdout_outcome = executor.run(H.ticket(), work / "run_stdout_string")
    H._assert(stdout_outcome["returncode"] == 0, f"stdout 回退运行失败：{stdout_outcome!r}")
    H._assert(
        isinstance(stdout_outcome["result"], dict)
        and stdout_outcome["result"].get("self_report") == "fake claude 153a",
        f"claude stdout result 字符串信封未解析：{stdout_outcome['result']!r}",
    )
    H._assert(
        not (H.log_dir_of(work / "run_stdout_string") / "result.json").exists(),
        "stdout 回退场景不应有 result.json",
    )

    fake.update(result_mode="stdout", claude_stdout_style="envelope_field")
    envelope_outcome = executor.run(H.ticket(), work / "run_stdout_envelope")
    H._assert(
        isinstance(envelope_outcome["result"], dict)
        and envelope_outcome["result"].get("self_report") == "fake claude 153a",
        f"claude stdout envelope 字段未解析：{envelope_outcome['result']!r}",
    )

    # --- wrapped {"envelope": ...} result.json ---------------------------------
    fake.update(result_mode="result_json", result_wrapper="wrapped", self_report="wrapped claude")
    wrapped_outcome = executor.run(H.ticket(), work / "run_wrapped")
    H._assert(
        isinstance(wrapped_outcome["result"], dict)
        and wrapped_outcome["result"].get("self_report") == "wrapped claude",
        f"claude result.json 包裹信封未解析：{wrapped_outcome['result']!r}",
    )
    print(
        "  claude runtime: PATH/.CMD stdin prompt, cwd clone, stdout + result.json envelopes, env"
    )


# --------------------------------------------------------------------------- #
# 6. existing claude regression suite
# --------------------------------------------------------------------------- #


def _check_regressions() -> None:
    tests = [
        "tests/unit/test_cli_agent.py",
        "tests/unit/test_capabilities.py",
        "tests/unit/test_run_smoke.py",
        "tests/unit/test_se_run_wiring.py",
        "tests/e2e/test_run_full_flow.py",
        "tests/unit/test_roles.py",
    ]
    for relative in tests:
        H._assert((REPO / relative).is_file(), f"回归测试文件不存在：{relative}")
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *tests],
        cwd=str(REPO),
        env=H.cli_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
    )
    tail = "\n".join(completed.stdout.strip().splitlines()[-12:])
    H._assert(
        completed.returncode == 0,
        f"claude 既有回归未全绿（exit {completed.returncode}）：\n{tail}\n"
        f"stderr 末尾：{completed.stderr.strip()[-600:]}",
    )
    summary = [line for line in completed.stdout.splitlines() if " passed" in line]
    print(f"  regressions: {summary[-1].strip() if summary else tail[-200:]}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    print("#153a verify: harness adapter registry + claude compatibility")
    with tempfile.TemporaryDirectory(prefix="se-verify-153a-") as raw:
        tmp = Path(raw)
        _check_registry_shape()
        _check_capability_mapping()
        _check_claude_argv(tmp)
        _check_load_roles(tmp)
        _check_claude_runtime(tmp)
        _check_regressions()
    print(
        "OK 153a registry=HarnessSpec names sorted incl claude; capabilities claude==legacy; "
        "claude argv/stdin/envelopes/cwd unchanged; unknown role/default harness rejected; "
        "regression pytest green"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
