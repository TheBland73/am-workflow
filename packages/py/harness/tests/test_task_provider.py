"""P1-5 契约与 provider 的用例。

钉三件事：
1. ``TaskSpec``/``HarnessResult`` 窄到不含图、不含状态 key；
2. ``HARNESS_PROVIDER`` 选不到就报错，不回落（与 ``AM_KERNEL`` 同一立场）；
3. 适配器的三条硬约束——``--`` 之后才是提示词、超时杀进程组并回报 ``timeout``、
   取消杀进程组后**原样上抛** ``CancelledError``。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from am_contracts.harness import (
    HarnessError,
    HarnessEvent,
    HarnessResult,
    TaskHarness,
    TaskSpec,
)
from am_harness.providers import (
    DEFAULT_PROVIDER,
    PROVIDER_ENV,
    available,
    get_provider,
    provider_name,
)
from am_harness.providers.base import changed_between, snapshot_tree, translate_line
from am_harness.providers.mock import MockProvider
from am_harness.providers.pi import PiProvider, build_argv, resolve_exe


def _spec(tmp_path: Path, **over: Any) -> TaskSpec:
    data: dict[str, Any] = {"prompt": "把 README 的错别字修掉", "cwd": str(tmp_path)}
    data.update(over)
    return TaskSpec(**data)


@pytest.fixture(autouse=True)
def _isolated_log_dir(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """原始日志写到 cwd 之外，否则它会自己出现在 ``changed_files`` 里。"""
    monkeypatch.setenv("AM_HARNESS_LOG_DIR", str(tmp_path_factory.mktemp("harness-logs")))


def _cli(script: str) -> list[str]:
    return [sys.executable, "-c", script]


# --------------------------------------------------------------------------
# 契约
# --------------------------------------------------------------------------


def test_task_spec_is_minimal() -> None:
    """任务书里不该出现图、节点、状态 key —— 那是执行内核的事。"""
    fields = set(TaskSpec.__dataclass_fields__)
    assert fields == {"prompt", "cwd", "allowed_tools", "timeout_s", "env", "expect"}
    assert not fields & {"run_id", "node_id", "graph", "type_key", "reads", "writes"}


def test_harness_result_defaults_are_empty() -> None:
    result = HarnessResult(ok=True)
    assert result.changed_files == ()
    assert result.usage == {}
    assert result.reason == ""
    assert result.raw_log_path == ""


def test_both_providers_satisfy_protocol() -> None:
    assert isinstance(MockProvider(), TaskHarness)
    assert isinstance(PiProvider(), TaskHarness)


# --------------------------------------------------------------------------
# 注册表
# --------------------------------------------------------------------------


def test_default_provider_is_pi() -> None:
    assert DEFAULT_PROVIDER == "pi"
    assert provider_name({}) == "pi"
    assert "mock" in available()


def test_unknown_provider_raises_instead_of_falling_back() -> None:
    with pytest.raises(HarnessError) as exc:
        provider_name({PROVIDER_ENV: "claude-code"})
    assert "不回落" in str(exc.value)
    with pytest.raises(HarnessError):
        get_provider("nope")


def test_get_provider_by_name() -> None:
    assert get_provider("mock").name == "mock"
    assert get_provider(config={PROVIDER_ENV: "mock"}).name == "mock"


# --------------------------------------------------------------------------
# 归一化与快照（适配器的两个公共零件）
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ('{"type":"session","id":"s"}', "session"),
        ('{"type":"tool_use","name":"edit"}', "tool_call"),
        ('{"type":"assistant","text":"hi"}', "message"),
        ('{"type":"weird"}', "log"),
        ("not json at all", "log"),
        ("", "log"),
    ],
)
def test_translate_line_never_drops_data(line: str, kind: str) -> None:
    event = translate_line(line)
    assert isinstance(event, HarnessEvent)
    assert event.kind == kind
    assert event.raw == line.rstrip("\r\n")


def test_snapshot_detects_new_and_modified(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("1", encoding="utf-8")
    before = snapshot_tree(tmp_path)
    (tmp_path / "b.md").write_text("2", encoding="utf-8")
    (tmp_path / "a.md").write_text("12", encoding="utf-8")
    changed = changed_between(before, snapshot_tree(tmp_path))
    assert changed == ("a.md", "b.md")


# --------------------------------------------------------------------------
# Mock provider
# --------------------------------------------------------------------------


def test_mock_provider_reports_changes(tmp_path: Path) -> None:
    result = asyncio.run(MockProvider().run(_spec(tmp_path, env={"MOCK_BEHAVIOR": "write"})))
    assert result.ok is True
    assert result.changed_files == ("mock-output.md",)
    assert Path(result.raw_log_path).is_file()


@pytest.mark.parametrize(
    ("behavior", "reason"), [("fail", "failed"), ("timeout", "timeout")]
)
def test_mock_provider_failure_reasons(tmp_path: Path, behavior: str, reason: str) -> None:
    result = asyncio.run(MockProvider().run(_spec(tmp_path, env={"MOCK_BEHAVIOR": behavior})))
    assert result.ok is False
    assert result.reason == reason


# --------------------------------------------------------------------------
# Pi provider
# --------------------------------------------------------------------------


def test_build_argv_puts_prompt_after_double_dash() -> None:
    spec = TaskSpec(prompt="-v 这不是参数", cwd=".", allowed_tools=("edit", "bash"))
    argv = build_argv(spec, "pi")
    assert argv[:6] == ["pi", "-p", "--mode", "json", "--approve", "--no-session"]
    assert argv[-2:] == ["--", "-v 这不是参数"]
    assert argv[argv.index("--tools") + 1] == "edit,bash"


def test_resolve_exe_wraps_powershell_script(tmp_path: Path) -> None:
    script = tmp_path / "pi.ps1"
    script.write_text("# fake", encoding="utf-8")
    head = resolve_exe(str(script))
    assert head is not None
    parts = head.split("\x1f")
    assert parts[0].lower().endswith(("pwsh.exe", "powershell.exe")) or "powershell" in parts[0]
    assert "-File" in parts
    assert parts[-1] == str(script)


def test_resolve_exe_returns_none_when_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("am_harness.providers.pi.shutil.which", lambda _name: None)
    assert resolve_exe(None) is None


def test_pi_run_parses_events_and_summary(tmp_path: Path) -> None:
    script = (
        "import json\n"
        "for item in [{'type':'session','id':'s1'},"
        "{'type':'tool_use','name':'edit'},"
        "{'type':'message','text':'改完了','usage':{'input_tokens':7}}]:\n"
        "    print(json.dumps(item, ensure_ascii=False), flush=True)\n"
    )
    provider = PiProvider(argv_builder=lambda _spec: _cli(script))
    seen: list[HarnessEvent] = []
    result = asyncio.run(provider.run(_spec(tmp_path), on_event=seen.append))

    assert result.ok is True
    assert result.summary == "改完了"
    assert result.usage == {"input_tokens": 7}
    assert [event.kind for event in seen] == ["session", "tool_call", "message"]
    assert Path(result.raw_log_path).read_text(encoding="utf-8").strip()


def test_pi_run_reports_changed_files_from_snapshot(tmp_path: Path) -> None:
    script = (
        "import json, pathlib\n"
        "pathlib.Path('made-by-agent.txt').write_text('x', encoding='utf-8')\n"
        "print(json.dumps({'type':'message','text':'wrote'}), flush=True)\n"
    )
    provider = PiProvider(argv_builder=lambda _spec: _cli(script))
    result = asyncio.run(provider.run(_spec(tmp_path)))
    assert result.ok is True
    assert result.changed_files == ("made-by-agent.txt",)


def test_pi_run_nonzero_exit_is_failure(tmp_path: Path) -> None:
    script = 'import sys\nprint(\'{"type":"error","text":"boom"}\', flush=True)\nsys.exit(3)\n'
    provider = PiProvider(argv_builder=lambda _spec: _cli(script))
    result = asyncio.run(provider.run(_spec(tmp_path)))
    assert result.ok is False
    assert result.reason == "failed"


def test_pi_run_failure_keeps_plain_text_reason(tmp_path: Path) -> None:
    """失败原因常常只在纯文本行里；收据不能是空的。"""
    script = (
        "import sys\n"
        "print('No API key found for the selected model.', flush=True)\n"
        "sys.exit(1)\n"
    )
    provider = PiProvider(argv_builder=lambda _spec: _cli(script))
    result = asyncio.run(provider.run(_spec(tmp_path)))
    assert result.ok is False
    assert "No API key found" in result.summary


def test_pi_run_timeout_kills_and_reports(tmp_path: Path) -> None:
    script = "import time\nprint('{\"type\":\"session\"}', flush=True)\ntime.sleep(10)\n"
    provider = PiProvider(argv_builder=lambda _spec: _cli(script))
    result = asyncio.run(provider.run(_spec(tmp_path, timeout_s=0.3)))
    assert result.ok is False
    assert result.reason == "timeout"
    assert "超时" in result.summary


def test_pi_run_cancel_propagates_after_killing(tmp_path: Path) -> None:
    script = "import time\nprint('{\"type\":\"session\"}', flush=True)\ntime.sleep(10)\n"
    provider = PiProvider(argv_builder=lambda _spec: _cli(script))

    async def scenario() -> None:
        task = asyncio.ensure_future(provider.run(_spec(tmp_path)))
        await asyncio.sleep(0.4)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_pi_run_missing_cli_does_not_pretend(tmp_path: Path) -> None:
    provider = PiProvider(argv_builder=lambda _spec: None)  # type: ignore[return-value]
    result = asyncio.run(provider.run(_spec(tmp_path)))
    assert result.ok is False
    assert result.reason == "missing_cli"


def test_pi_run_rejects_missing_cwd(tmp_path: Path) -> None:
    provider = PiProvider(argv_builder=lambda _spec: _cli("print('x')"))
    result = asyncio.run(provider.run(_spec(tmp_path / "nope")))
    assert result.ok is False
    assert result.reason == "failed"
