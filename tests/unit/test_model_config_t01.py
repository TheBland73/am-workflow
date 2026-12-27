"""T01: one central CLI model source, early config errors and child routing env."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import se
from se.config import load_config
from se.roles import load_roles
from se.runtime import CliAgentExecutor

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "roles"
ROUTED_ENV = (
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
)
PRESERVED_ENV = ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
TICKET = {
    "id": "T1.1-a1-N_code",
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
}


def _config(tmp_path: Path, text: str) -> Any:
    path = tmp_path / "se.toml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_shipped_config_resolves_both_cli_roles_through_explicit_mapping() -> None:
    config = load_config(ROOT / "se.toml")
    roles = load_roles(config=config)
    assert config.model.name == "deepseek-chat"
    assert config.harness.claude_models == {"deepseek-chat": "deepseek-v4.1-flash"}
    assert roles["coder"].model == roles["fixer"].model == "deepseek-v4.1-flash"


def test_coder_and_fixer_share_central_mapping_and_fallback(tmp_path: Path) -> None:
    mapped = _config(
        tmp_path,
        '[model]\nname = "direct-model"\n'
        '[harness.claude_models]\n"direct-model" = "first-mapped"\n',
    )
    first = load_roles(root=ROLES, config=mapped)
    assert first["coder"].model == first["fixer"].model == "first-mapped"

    mapped = _config(
        tmp_path,
        '[model]\nname = "direct-model"\n'
        '[harness.claude_models]\n"direct-model" = "second-mapped"\n',
    )
    second = load_roles(root=ROLES, config=mapped)
    assert second["coder"].model == second["fixer"].model == "second-mapped"

    fallback = _config(
        tmp_path,
        '[model]\nname = "shared-fallback"\n[harness]\ndefault = "claude"\n',
    )
    roles = load_roles(root=ROLES, config=fallback)
    assert roles["coder"].model == roles["fixer"].model == "shared-fallback"
    assert "model:" not in (ROLES / "coder" / "role.yaml").read_text(encoding="utf-8")
    assert "model:" not in (ROLES / "fixer" / "role.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "text",
    [
        '[harness]\ndefault = "claude"\n',
        '[model]\nname = "direct-only"\n'
        '[harness.claude_models]\n"direct-only" = "bad model name"\n',
        '[model]\nname = "unmapped-model"\n'
        '[harness.claude_models]\n"direct-only" = "mapped-model"\n',
        '[harness]\npi_model = "unsupported"\n',
    ],
)
def test_missing_or_invalid_model_mapping_fails_before_run(
    tmp_path: Path, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "se.toml"
    path.write_text(text, encoding="utf-8")
    runs = tmp_path / "runs"
    called: list[bool] = []

    def _must_not_start(*args: Any, **kwargs: Any) -> Any:
        called.append(True)
        raise AssertionError("Orchestrator must not be created for invalid model config")

    monkeypatch.setattr(se, "Orchestrator", _must_not_start)
    with pytest.raises(ValueError, match="claude_models|model.name|未知配置键|合法模型标识|缺少"):
        se.run("invalid model", config=load_config(path), runs_dir=runs)
    assert called == []
    assert not runs.exists()


def test_non_cli_role_cannot_keep_a_second_model_literal(tmp_path: Path) -> None:
    roles = tmp_path / "roles"
    shutil.copytree(ROLES, roles)
    coder = roles / "coder" / "role.yaml"
    coder.write_text(
        coder.read_text(encoding="utf-8") + "model:\n  cli: stale-model\n", encoding="utf-8"
    )
    config = _config(
        tmp_path,
        '[model]\nname = "direct-model"\n'
        '[harness.claude_models]\n"direct-model" = "central-model"\n',
    )
    with pytest.raises(ValueError, match="model|模型"):
        load_roles(root=roles, config=config)


def test_orchestrator_role_cache_uses_its_configured_model_source(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        '[model]\nname = "per-run-source"\n'
        '[harness.claude_models]\n"per-run-source" = "per-run-claude"\n',
    )
    orchestrator = se.Orchestrator(tmp_path / "runs", config=config)
    roles = orchestrator._roles()
    assert roles["coder"].model == roles["fixer"].model == "per-run-claude"


def _fake_python_cli(tmp_path: Path) -> Path:
    script = tmp_path / "fake_cli.py"
    script.write_text(
        "\n".join(
            [
                "import base64, json, os, sys",
                "from pathlib import Path",
                "trace = Path(os.environ['SE_PROBE_TRACE'])",
                "rows = ['ARG|' + base64.b64encode(a.encode()).decode() for a in sys.argv[1:]]",
                "for n in os.environ.get('SE_PROBE_ENV', '').split(','):",
                "    if not n:",
                "        continue",
                "    v = os.environ.get(n)",
                "    rows.append('ENV|' + n + '|' + ('<UNSET>' if v is None else base64.b64encode(v.encode()).decode()))",
                "trace.write_text('\\n'.join(rows), encoding='utf-8')",
                "envelope = {'files_modified': [], 'evidence': [], 'payload': {}, 'self_report': 'fake-cli'}",
                "print(json.dumps({'type': 'result', 'is_error': False, 'result': json.dumps(envelope)}))",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return script


def _decode_trace(path: Path) -> tuple[list[str], dict[str, str | None]]:
    args: list[str] = []
    env: dict[str, str | None] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("|")
        if parts[0] == "ARG":
            args.append(base64.b64decode(parts[1]).decode())
        elif parts[0] == "ENV":
            env[parts[1]] = None if parts[2] == "<UNSET>" else base64.b64decode(parts[2]).decode()
    return args, env


def _polluted_env(monkeypatch: pytest.MonkeyPatch, trace: Path) -> None:
    for name in ROUTED_ENV:
        monkeypatch.setenv(name, f"host-override-{name}")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9/unit-not-real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unit-test-credential-not-real")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "unit-test-token-not-real")
    monkeypatch.setenv("SE_PROBE_TRACE", str(trace))
    monkeypatch.setenv("SE_PROBE_ENV", ",".join((*ROUTED_ENV, *PRESERVED_ENV)))


def _capture_executor(
    monkeypatch: pytest.MonkeyPatch, config: Any, tmp_path: Path
) -> CliAgentExecutor:
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            return tmp_path / "would-run"

    monkeypatch.setattr(se, "Orchestrator", _Capture)
    se.run("probe wiring", config=config, runs_dir=tmp_path / "runs")
    executor = captured["executor"]
    assert isinstance(executor, CliAgentExecutor)
    return executor


@pytest.mark.skipif(sys.platform != "win32", reason="npm-style claude.CMD shim")
def test_cmd_fake_records_actual_argv_and_routed_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _fake_python_cli(tmp_path)
    wrapper = tmp_path / "claude.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    config = _config(
        tmp_path,
        '[model]\nname = "direct-model"\n[harness]\nclaude_bin = "'
        + wrapper.as_posix()
        + '"\n[harness.claude_models]\n"direct-model" = "central-cli-model"\n',
    )
    executor = _capture_executor(monkeypatch, config, tmp_path)
    trace = tmp_path / "trace-cmd.txt"
    _polluted_env(monkeypatch, trace)
    outcome = executor.run(TICKET, tmp_path / "run-cmd")
    assert outcome["returncode"] == 0
    args, env = _decode_trace(trace)
    assert args.count("--model") == 1
    assert args[args.index("--model") + 1] == "central-cli-model"
    for name in ROUTED_ENV:
        assert env[name] == "central-cli-model"
        assert os.environ[name] == f"host-override-{name}"
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:9/unit-not-real"
    assert env["ANTHROPIC_API_KEY"] == "unit-test-credential-not-real"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "unit-test-token-not-real"


def test_operator_model_wins_and_is_the_routed_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _fake_python_cli(tmp_path)
    config = _config(
        tmp_path,
        '[model]\nname = "direct-model"\n[harness]\nclaude_bin = '
        + json.dumps(sys.executable)
        + "\nclaude_args = "
        + json.dumps([str(script), "--model", "operator-model"])
        + '\n[harness.claude_models]\n"direct-model" = "central-cli-model"\n',
    )
    # The configured command is not a registered claude executable, so it stays
    # explicit argv and keeps the operator's model. Check env scrubbing there.
    executor = _capture_executor(monkeypatch, config, tmp_path)
    trace = tmp_path / "trace-operator.txt"
    _polluted_env(monkeypatch, trace)
    outcome = executor.run(TICKET, tmp_path / "run-operator")
    assert outcome["returncode"] == 0
    args, env = _decode_trace(trace)
    assert args.count("--model") == 1
    assert args[args.index("--model") + 1] == "operator-model"
    for name in ROUTED_ENV:
        assert env[name] != f"host-override-{name}"

    # A registered claude argv with an operator --model never receives a second
    # --model and routes the operator's value to Claude's subprocess env.
    direct = CliAgentExecutor(
        "claude", harness_args=("--model", "operator-model"), model="central-cli-model"
    )
    assert direct.command.count("--model") == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PE launcher probe")
def test_exe_fake_records_actual_argv_and_routed_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csc = (
        Path(os.environ.get("WINDIR", r"C:\Windows"))
        / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    if not csc.is_file():
        pytest.skip("Windows C# compiler is unavailable for the PE launcher probe")
    source = tmp_path / "probe.cs"
    source.write_text(
        r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
class P {
    static string B(string s) { return Convert.ToBase64String(Encoding.UTF8.GetBytes(s)); }
    static int Main(string[] args) {
        var rows = new List<string>();
        foreach (var a in args) rows.Add("ARG|" + B(a));
        foreach (var n in new[] {"ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"}) {
            var v = Environment.GetEnvironmentVariable(n);
            rows.Add("ENV|" + n + "|" + (v == null ? "<UNSET>" : B(v)));
        }
        File.WriteAllLines(Environment.GetEnvironmentVariable("SE_PROBE_TRACE"), rows.ToArray());
        Console.WriteLine("{\"type\":\"result\",\"is_error\":false,\"result\":\"{\\\"files_modified\\\":[],\\\"evidence\\\":[],\\\"payload\\\":{},\\\"self_report\\\":\\\"exe\\\"}\"}");
        return 0;
    }
}
""",
        encoding="utf-8",
    )
    exe = tmp_path / "claude.exe"
    compiled = subprocess.run(
        [str(csc), "/nologo", f"/out:{exe}", str(source)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert compiled.returncode == 0, "fake PE compile failed"
    trace = tmp_path / "trace-exe.txt"
    _polluted_env(monkeypatch, trace)
    executor = CliAgentExecutor(str(exe), model="central-cli-model", timeout_s=10)
    outcome = executor.run(TICKET, tmp_path / "run-exe")
    assert outcome["returncode"] == 0
    args, env = _decode_trace(trace)
    assert args.count("--model") == 1
    assert args[args.index("--model") + 1] == "central-cli-model"
    for name in ROUTED_ENV:
        assert env[name] == "central-cli-model"
    for name in PRESERVED_ENV:
        assert env[name] is not None
