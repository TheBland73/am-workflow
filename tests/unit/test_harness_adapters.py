"""Unit: harness adapter registry, capability maps, preflight and stdout parsing (#153)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.roles import load_roles
from se.runtime import (
    CliAgentExecutor,
    HarnessError,
    capabilities_to_claude_args,
    capabilities_to_harness_args,
    harness_names,
)

pytestmark = pytest.mark.unit

TICKET = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}

PI_VERSION = "1.8.0"
DSH_VERSION = "0.3.0-rc.3"

ENVELOPE = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "fake harness",
}


def _wrapper(tmp: Path, name: str, script: str) -> Path:
    """Create a scripted harness wrapper named after the harness (pi.cmd / pi)."""
    impl = tmp / f"{name}_impl.py"
    impl.write_text(script, encoding="utf-8")
    if sys.platform == "win32":
        path = tmp / f"{name}.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "{impl}" %*\r\n', encoding="utf-8")
    else:
        path = tmp / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{impl}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


def _record_script(version: str, events: list[str], *, write_result: bool = True) -> str:
    """A scripted harness: --version reply, stdin package handling, JSONL reply.

    Each event line may carry the literal placeholder ``{envelope}``, replaced
    with the compact unified envelope JSON when the script runs (no str.format:
    the JSONL lines contain braces of their own).
    """
    lines = [
        "import json, os, sys",
        "from pathlib import Path",
        "",
        "if '--version' in sys.argv[1:]:",
        f"    print({version!r})",
        "    raise SystemExit(0)",
        "",
        "raw = sys.stdin.buffer.read().decode('utf-8', 'replace').replace('\\r\\n', '\\n')",
        "_, _, body = raw.partition('\\n\\n')",
        "request = json.loads(body)",
        "record = {",
        "    'argv': sys.argv[1:],",
        "    'cwd': os.getcwd(),",
        "    'env': {n: os.environ.get(n) for n in (",
        "        'DSH_SESSION_ID', 'DSH_PROFILE', 'DSH_PROFILE_DIR', 'DSH_HOME', 'DSH_WEB_URL',",
        "        'DSH_PERMISSION_MODE',",
        "        'DEEPSEEK_API_KEY', 'ANTHROPIC_DEFAULT_OPUS_MODEL', 'SE_TEST_MARKER')},",
        "}",
        "Path(request['run_dir'], 'harness-record.json').write_text(",
        "    json.dumps(record, ensure_ascii=False), encoding='utf-8')",
        "Path('src').mkdir(exist_ok=True)",
        "Path('src/app.py').write_text(\"print('ok')\\n\", encoding='utf-8')",
        f"envelope = {ENVELOPE!r}",
    ]
    if write_result:
        lines += [
            "Path(request['result_path']).write_text(",
            "    json.dumps(envelope, ensure_ascii=False), encoding='utf-8')",
        ]
    lines += [
        f"for line in {events!r}:",
        "    print(line.replace('{envelope}', json.dumps(json.dumps(envelope, ensure_ascii=False),",
        "        ensure_ascii=False)[1:-1]), flush=True)",
    ]
    return "\n".join(lines) + "\n"


def _record(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "harness-record.json").read_text(encoding="utf-8"))


def _run(
    tmp_path: Path,
    wrapper: Path,
    *,
    cwd: Path | None = None,
    capabilities: tuple[str, ...] | None = None,
) -> tuple[dict, Path]:
    run_dir = tmp_path / "run"
    if cwd is None:
        cwd = tmp_path / "worktree"
        cwd.mkdir(exist_ok=True)
    executor = CliAgentExecutor(str(wrapper), timeout_s=30, capabilities=capabilities)
    executor = executor.with_cwd(cwd)
    outcome = dict(executor.run(TICKET, run_dir))
    return outcome, run_dir


# --------------------------------------------------------------------------- #
# registry and capability mapping
# --------------------------------------------------------------------------- #


def test_registry_exposes_three_harnesses() -> None:
    assert harness_names() == ("claude", "dsh", "pi")


def test_claude_mapping_is_unchanged() -> None:
    cases: list[set[str]] = [
        set(),
        {"fs:read"},
        {"fs:write"},
        {"shell"},
        {"fs:read", "fs:write"},
        {"fs:read", "fs:write", "shell"},
    ]
    for capabilities in cases:
        assert capabilities_to_harness_args("claude", capabilities) == capabilities_to_claude_args(
            capabilities
        )
    assert capabilities_to_harness_args("claude", {"fs:read"}) == [
        "--allowedTools",
        "Read,Glob,Grep",
    ]
    assert capabilities_to_harness_args("claude", {"shell"}) == ["--allowedTools", "Bash"]


def test_pi_mapping_uses_a_fixed_allowlist() -> None:
    assert capabilities_to_harness_args("pi", {"fs:read"}) == ["--tools", "read"]
    assert capabilities_to_harness_args("pi", {"fs:write"}) == ["--tools", "write,edit"]
    assert capabilities_to_harness_args("pi", {"shell"}) == ["--tools", "bash"]
    assert capabilities_to_harness_args("pi", {"fs:read", "fs:write", "shell"}) == [
        "--tools",
        "read,write,edit,bash",
    ]
    # Omitting --tools would leave pi's default tool set on: empty caps => --no-tools.
    assert capabilities_to_harness_args("pi", set()) == ["--no-tools"]


def test_dsh_mapping_negotiates_a_permission_preset() -> None:
    assert capabilities_to_harness_args("dsh", {"fs:read", "fs:write", "shell"}) == [
        "--permission-mode",
        "workspace-write",
    ]
    assert capabilities_to_harness_args("dsh", {"fs:write"}) == [
        "--permission-mode",
        "workspace-write",
    ]
    assert capabilities_to_harness_args("dsh", {"shell"}) == [
        "--permission-mode",
        "workspace-write",
    ]
    assert capabilities_to_harness_args("dsh", {"fs:read"}) == ["--permission-mode", "read-only"]
    assert capabilities_to_harness_args("dsh", set()) == ["--permission-mode", "read-only"]


@pytest.mark.parametrize("harness", ["claude", "pi", "dsh"])
@pytest.mark.parametrize("capability", ["network", "mcp:filesystem", "fs:exec"])
def test_every_mapper_rejects_ungranted_and_unknown_capabilities(
    harness: str, capability: str
) -> None:
    with pytest.raises(ValueError):
        capabilities_to_harness_args(harness, {capability})


def test_unknown_harness_mapping_is_rejected() -> None:
    with pytest.raises(ValueError, match="harness"):
        capabilities_to_harness_args("codex", {"fs:read"})


# --------------------------------------------------------------------------- #
# constructor argv
# --------------------------------------------------------------------------- #


def test_pi_command_uses_registered_flags_model_and_tools() -> None:
    executor = CliAgentExecutor(
        "pi",
        capabilities=("fs:read", "fs:write", "shell"),
        model="deepseek-v4.1-flash",
        timeout_s=10,
    )
    assert executor.harness == "pi"
    assert executor.command == (
        "pi",
        "-p",
        "--mode",
        "json",
        "--no-mcp",
        "--model",
        "deepseek-v4.1-flash",
        "--tools",
        "read,write,edit,bash",
    )


def test_pi_operator_model_wins_and_empty_caps_disable_tools() -> None:
    executor = CliAgentExecutor(
        "pi",
        harness_args=("--model", "deepseek-flash"),
        model="role-model",
        capabilities=("fs:read",),
        timeout_s=10,
    )
    assert executor.command.count("--model") == 1
    assert executor.command[executor.command.index("--model") + 1] == "deepseek-flash"
    assert executor.command[executor.command.index("--tools") + 1] == "read"
    empty = CliAgentExecutor("pi", capabilities=(), timeout_s=10)
    assert "--no-tools" in empty.command
    assert "--tools" not in empty.command


def test_dsh_command_uses_headless_profile_and_permission_preset() -> None:
    executor = CliAgentExecutor(
        "dsh",
        capabilities=("fs:read", "fs:write", "shell"),
        model="a-model-the-harness-does-not-take",
        harness_args=("--verbose",),
        timeout_s=10,
    )
    assert executor.harness == "dsh"
    assert executor.command == (
        "dsh",
        "--profile",
        "headless",
        "--json",
        "--approval-policy",
        "never",
        "--verbose",
        "--permission-mode",
        "workspace-write",
    )
    # DSH headless has no --model flag; the role model is never injected.
    assert "--model" not in executor.command


def test_dsh_read_only_capabilities_select_read_only() -> None:
    executor = CliAgentExecutor("dsh", capabilities=("fs:read",), timeout_s=10)
    assert executor.command[executor.command.index("--permission-mode") + 1] == "read-only"


def test_with_cwd_keeps_registered_harness_semantics() -> None:
    executor = CliAgentExecutor("pi", capabilities=("fs:read",), timeout_s=10)
    clone = executor.with_cwd(Path("somewhere"))
    assert clone.harness == "pi"
    assert clone.command == executor.command


# --------------------------------------------------------------------------- #
# preflight: install state, version compatibility, error taxonomy
# --------------------------------------------------------------------------- #


def test_preflight_reports_registered_harness_version(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, []))
    probe = CliAgentExecutor(str(pi), timeout_s=10).preflight()
    assert probe["harness"] == "pi"
    assert probe["version"] == PI_VERSION
    assert probe["mode"] == "registered"
    assert Path(probe["executable"]).resolve() == pi.resolve()


def test_preflight_missing_registered_harness_is_not_installed(tmp_path: Path) -> None:
    executor = CliAgentExecutor(str(tmp_path / "missing" / "pi.cmd"), timeout_s=10)
    with pytest.raises(HarnessError) as caught:
        executor.preflight()
    error = caught.value
    assert error.kind == "not_installed"
    assert error.harness == "pi"
    assert "not_installed" in str(error) and "pi" in str(error) and "pi_bin" in str(error)


def test_preflight_lower_version_is_incompatible(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _record_script("1.7.0", []))
    with pytest.raises(HarnessError) as caught:
        CliAgentExecutor(str(pi), timeout_s=10).preflight()
    error = caught.value
    assert error.kind == "version_incompatible"
    assert error.version == "1.7.0"
    assert "1.7.0" in str(error) and "1.8.0" in str(error) and "version_incompatible" in str(error)


def test_preflight_accepts_a_prerelease_above_the_numeric_floor(tmp_path: Path) -> None:
    dsh_low = _wrapper(tmp_path, "dsh", _record_script("0.2.9", []))
    with pytest.raises(HarnessError) as caught:
        CliAgentExecutor(str(dsh_low), timeout_s=10).preflight()
    assert caught.value.kind == "version_incompatible"
    dsh_ok = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, []))
    probe = CliAgentExecutor(str(dsh_ok), timeout_s=10).preflight()
    assert probe["harness"] == "dsh" and probe["version"] == DSH_VERSION


def test_preflight_unparsable_version_is_recorded_unversioned(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _record_script("not-a-version", []))
    probe = CliAgentExecutor(str(pi), timeout_s=10).preflight()
    assert probe["harness"] == "pi"
    assert probe["version"] is None
    assert probe["mode"] == "registered"


def test_preflight_ignores_runtime_banner_versions(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _record_script("Node v22.19.0\npi 1.8.0", []))
    assert CliAgentExecutor(str(pi), timeout_s=10).preflight()["version"] == "1.8.0"
    low = _wrapper(tmp_path, "pi", _record_script("python 3.15.3\n1.7.9", []))
    with pytest.raises(HarnessError) as caught:
        CliAgentExecutor(str(low), timeout_s=10).preflight()
    assert caught.value.kind == "version_incompatible"
    assert caught.value.version == "1.7.9"
    banner_only = tmp_path / "banner"
    banner_only.mkdir()
    only = _wrapper(banner_only, "pi", _record_script("Node v22.19.0", []))
    # A banner-only reply is unparsable; the Node version is never adopted.
    assert CliAgentExecutor(str(only), timeout_s=10).preflight()["version"] is None


def test_dsh_last_final_with_non_string_text_does_not_use_an_earlier_final(tmp_path: Path) -> None:
    earlier = json.dumps(ENVELOPE, ensure_ascii=False)
    events = [
        '{"type":"final","text":' + json.dumps(earlier) + "}",
        '{"type":"final","text":123}',
    ]
    dsh = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, dsh)
    assert outcome["returncode"] == 0
    assert outcome["result"] is None


def test_wrapper_in_a_path_with_spaces_preflights_and_runs(tmp_path: Path) -> None:
    spaced = tmp_path / "dir with space"
    spaced.mkdir()
    pi = _wrapper(spaced, "pi", _record_script(PI_VERSION, []))
    assert CliAgentExecutor(str(pi), timeout_s=30).preflight()["version"] == PI_VERSION
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    executor = CliAgentExecutor(str(pi), capabilities=("fs:read",), timeout_s=30).with_cwd(worktree)
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome["returncode"] == 0
    record = _record(tmp_path / "run")
    assert Path(record["argv"][record["argv"].index("--session-dir") + 1]).name == "pi-session"


def test_preflight_explicit_argv_mode(tmp_path: Path) -> None:
    probe = CliAgentExecutor([sys.executable, "-c", "pass"], timeout_s=10).preflight()
    assert probe["harness"] is None
    assert probe["version"] is None
    assert probe["mode"] == "explicit"


def test_preflight_explicit_missing_binary_is_not_installed() -> None:
    with pytest.raises(HarnessError) as caught:
        CliAgentExecutor(["definitely-not-a-real-binary-153"], timeout_s=10).preflight()
    assert caught.value.kind == "not_installed"


def test_run_launch_failure_is_classified(tmp_path: Path) -> None:
    impl = tmp_path / "token-script.py"
    impl.write_text("print('never')\n", encoding="utf-8")
    wrapper = tmp_path / "vanishing.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{impl}"\r\n', encoding="utf-8")
    executor = CliAgentExecutor([str(wrapper)], timeout_s=10)
    wrapper.unlink()  # exists at construction, gone before the child is spawned
    with pytest.raises(HarnessError) as caught:
        executor.run(TICKET, tmp_path / "run")
    assert caught.value.kind == "launch_failed"
    assert "launch_failed" in str(caught.value)


# --------------------------------------------------------------------------- #
# stdout fallbacks (no result.json) and run-time argv/env behaviour
# --------------------------------------------------------------------------- #


def test_pi_stdout_jsonl_envelope_is_parsed_without_result_json(tmp_path: Path) -> None:
    events = [
        '{"type":"message_start","message":{"role":"assistant","content":[{"type":"text","text":"working"}]}}',
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"Here is the result:\\n```json\\n{envelope}\\n```"}]}}',
        '{"type":"agent_end","messages":[]}',
    ]
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, events, write_result=False))
    outcome, run_dir = _run(tmp_path, pi)
    assert outcome["returncode"] == 0
    assert isinstance(outcome["result"], dict)
    assert outcome["result"]["self_report"] == "fake harness"
    assert outcome["result"]["files_modified"] == ENVELOPE["files_modified"]
    assert not (run_dir / "logs" / TICKET["id"] / "result.json").exists()
    stdout_log = (run_dir / "logs" / TICKET["id"] / "stdout.log").read_text(encoding="utf-8")
    assert "message_end" in stdout_log


def test_pi_stdout_fallback_ignores_an_earlier_message_envelope(tmp_path: Path) -> None:
    """#153 / D-115: only the last assistant message may supply the result."""
    earlier = json.dumps(ENVELOPE, ensure_ascii=False)
    events = [
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":'
        + json.dumps(earlier)
        + "}]}}",
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"I could not complete the ticket."}]}}',
        '{"type":"agent_end","messages":[]}',
    ]
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, pi)
    assert outcome["returncode"] == 0
    assert outcome["result"] is None


def test_pi_agent_end_last_assistant_is_the_final_message(tmp_path: Path) -> None:
    """agent_end.messages supersedes an earlier (decoy) message_end envelope."""
    earlier = json.dumps(dict(ENVELOPE, self_report="EARLIER"), ensure_ascii=False)
    final = json.dumps(dict(ENVELOPE, self_report="final-answer"), ensure_ascii=False)
    events = [
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":'
        + json.dumps(earlier)
        + "}]}}",
        '{"type":"agent_end","messages":[{"role":"user","content":[{"type":"text","text":"prompt"}]},'
        '{"role":"assistant","content":[{"type":"text","text":'
        + json.dumps("Done:\n```json\n" + final + "\n```")
        + "}]}]}",
    ]
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, pi)
    assert isinstance(outcome["result"], dict)
    assert outcome["result"]["self_report"] == "final-answer"


def test_pi_stdout_partial_envelope_is_not_accepted(tmp_path: Path) -> None:
    events = [
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"{\\"payload\\": 1}"}]}}',
        '{"type":"agent_end","messages":[]}',
    ]
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, pi)
    assert outcome["returncode"] == 0
    assert outcome["result"] is None


def test_result_json_partial_envelope_is_still_accepted_for_diagnostics(tmp_path: Path) -> None:
    """result.json keeps the partial-envelope path so missing keys can be named."""
    script = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "if '--version' in sys.argv[1:]:\n"
        "    print('1.8.0')\n"
        "    raise SystemExit(0)\n"
        "raw = sys.stdin.buffer.read().decode('utf-8', 'replace').replace('\\r\\n', '\\n')\n"
        "request = json.loads(raw.partition('\\n\\n')[2])\n"
        "Path(request['run_dir'], 'harness-record.json').write_text('{}', encoding='utf-8')\n"
        "Path(request['result_path']).write_text(json.dumps({'payload': {'task_id': 'T1.1'}}), encoding='utf-8')\n"
        'print(\'{"type":"final","text":"done"}\')\n'
    )
    pi = _wrapper(tmp_path, "pi", script)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    executor = CliAgentExecutor(str(pi), timeout_s=30).with_cwd(worktree)
    outcome = executor.run(TICKET, tmp_path / "run")
    assert outcome["returncode"] == 0
    assert outcome["result"] == {"payload": {"task_id": "T1.1"}}


def test_pi_run_adds_session_dir_and_keeps_tool_allowlist(tmp_path: Path) -> None:
    events = [
        '{"type":"tool_execution_start","toolName":"write"}',
        '{"type":"tool_execution_end","toolName":"write"}',
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"DONE"}]}}',
        '{"type":"agent_end","messages":[]}',
    ]
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, events))
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    outcome, run_dir = _run(
        tmp_path, pi, cwd=worktree, capabilities=("fs:read", "fs:write", "shell")
    )
    assert outcome["returncode"] == 0
    record = _record(run_dir)
    argv = record["argv"]
    assert argv[:4] == ["-p", "--mode", "json", "--no-mcp"]
    assert argv[argv.index("--tools") + 1] == "read,write,edit,bash"
    session_dir = Path(argv[argv.index("--session-dir") + 1])
    assert session_dir.resolve() == (run_dir / "logs" / TICKET["id"] / "pi-session").resolve()
    assert Path(record["cwd"]).resolve() == worktree.resolve()
    assert (run_dir / "logs" / TICKET["id"] / "input.json").is_file()


def test_pi_operator_session_dir_is_not_duplicated(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _record_script(PI_VERSION, []))
    custom = tmp_path / "my-sessions"
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    executor = CliAgentExecutor(
        str(pi), harness_args=("--session-dir", str(custom)), timeout_s=30
    ).with_cwd(worktree)
    executor.run(TICKET, tmp_path / "run")
    assert executor.command.count("--session-dir") == 1


def test_dsh_stdout_final_envelope_is_parsed_without_result_json(tmp_path: Path) -> None:
    events = [
        '{"type":"session","sessionId":"s-1"}',
        '{"type":"status","phase":"step_end","usage":{"inputTokens":1,"outputTokens":2}}',
        '{"type":"text","text":"done"}',
        '{"type":"final","sessionId":"s-1","reason":{"kind":"completed"},"text":"Result follows:\\n{envelope}"}',
    ]
    dsh = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, dsh)
    assert outcome["returncode"] == 0
    assert isinstance(outcome["result"], dict)
    assert outcome["result"]["self_report"] == "fake harness"


def test_dsh_final_answer_without_envelope_does_not_fall_back_to_text_events(
    tmp_path: Path,
) -> None:
    """#153 / D-115: an earlier text envelope never wins over the final answer."""
    earlier = json.dumps(ENVELOPE, ensure_ascii=False)
    events = [
        '{"type":"text","text":' + json.dumps(earlier) + "}",
        '{"type":"final","sessionId":"s-1","reason":{"kind":"completed"},"text":"I could not complete the ticket."}',
    ]
    dsh = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, dsh)
    assert outcome["returncode"] == 0
    assert outcome["result"] is None


def test_dsh_text_only_stream_still_concatenates_when_no_final_event(tmp_path: Path) -> None:
    body = json.dumps(ENVELOPE, ensure_ascii=False)
    cut = len(body) // 2
    events = [
        '{"type":"text","text":' + json.dumps(body[:cut]) + "}",
        '{"type":"text","text":' + json.dumps(body[cut:]) + "}",
        '{"type":"done"}',
    ]
    dsh = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, events, write_result=False))
    outcome, _ = _run(tmp_path, dsh)
    assert outcome["returncode"] == 0
    assert isinstance(outcome["result"], dict)
    assert outcome["result"]["self_report"] == "fake harness"


def test_dsh_run_adds_log_dir_and_scrubs_host_session_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DSH_SESSION_ID", "host-session")
    monkeypatch.setenv("DSH_PROFILE", "desktop")
    monkeypatch.setenv("DSH_PROFILE_DIR", "C:/host/profile")
    monkeypatch.setenv("DSH_WEB_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("DSH_HOME", "C:/host/dsh-home")
    monkeypatch.setenv("DSH_PERMISSION_MODE", "danger-full-access")
    monkeypatch.setenv("ANTHROPIC_DEFAULT_OPUS_MODEL", "host-opus")
    monkeypatch.setenv("SE_TEST_MARKER", "kept")
    dsh = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, []))
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    outcome, run_dir = _run(
        tmp_path, dsh, cwd=worktree, capabilities=("fs:read", "fs:write", "shell")
    )
    assert outcome["returncode"] == 0
    record = _record(run_dir)
    argv = record["argv"]
    assert argv[:5] == ["--profile", "headless", "--json", "--approval-policy", "never"]
    assert argv[argv.index("--permission-mode") + 1] == "workspace-write"
    add_dir = Path(argv[argv.index("--add-dir") + 1])
    assert add_dir.resolve() == (run_dir / "logs" / TICKET["id"]).resolve()
    assert "--model" not in argv
    assert Path(record["cwd"]).resolve() == worktree.resolve()
    env = record["env"]
    assert env["DSH_SESSION_ID"] is None
    assert env["DSH_PROFILE"] is None
    assert env["DSH_PROFILE_DIR"] is None
    assert env["DSH_WEB_URL"] is None
    assert env["DSH_PERMISSION_MODE"] is None
    assert env["DSH_HOME"] == "C:/host/dsh-home"
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] is None
    assert env["SE_TEST_MARKER"] == "kept"
    # The parent environment is never mutated.
    assert os.environ["DSH_SESSION_ID"] == "host-session"


def test_dsh_read_only_role_still_gets_add_dir_but_read_only_preset(tmp_path: Path) -> None:
    dsh = _wrapper(tmp_path, "dsh", _record_script(DSH_VERSION, []))
    run_dir = tmp_path / "run"
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    executor = CliAgentExecutor(str(dsh), capabilities=("fs:read",), timeout_s=30).with_cwd(
        worktree
    )
    executor.run(TICKET, run_dir)
    record = _record(run_dir)
    argv = record["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "read-only"
    assert "--add-dir" in argv


# --------------------------------------------------------------------------- #
# config and role validation
# --------------------------------------------------------------------------- #


def test_config_supports_dsh_bin_and_args(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        '[harness]\ndefault = "dsh"\ndsh_bin = "C:/tools/dsh.cmd"\ndsh_args = ["--verbose"]\n',
        encoding="utf-8",
    )
    config = load_config(config_path)
    assert config.harness.default == "dsh"
    assert config.harness.dsh_bin == "C:/tools/dsh.cmd"
    assert config.harness.dsh_args == ("--verbose",)
    bad = tmp_path / "bad.toml"
    bad.write_text('[harness]\ndsh_args = "not-an-array"\n', encoding="utf-8")
    with pytest.raises(TypeError, match="harness.dsh_args"):
        load_config(bad)


def test_roles_reject_an_unregistered_harness(tmp_path: Path) -> None:
    import shutil

    source = Path(__file__).resolve().parents[2] / "roles"
    target = tmp_path / "roles"
    shutil.copytree(source, target)
    coder = target / "coder" / "role.yaml"
    coder.write_text(
        coder.read_text(encoding="utf-8").replace("harness: claude", "harness: codex"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="codex"):
        load_roles(root=target, default_harness="claude")


def test_shipped_roles_still_load_with_registered_harnesses() -> None:
    roles = load_roles()
    assert roles["coder"].harness == "claude"
    assert roles["fixer"].harness == "claude"


def test_pi_dsh_wrappers_expose_their_versions(tmp_path: Path) -> None:
    for name, version in (("pi", PI_VERSION), ("dsh", DSH_VERSION)):
        wrapper = _wrapper(tmp_path, name, _record_script(version, []))
        executor = CliAgentExecutor(str(wrapper), capabilities=("fs:read",), timeout_s=30)
        assert executor.preflight()["version"] == version
