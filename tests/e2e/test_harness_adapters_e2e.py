"""E2E: registered pi / dsh / claude harness runs, preflight errors and version records (#153)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import se
from se.config import load_config
from se.orchestrator import Orchestrator
from se.probe import ProbeRunner
from se.runtime import CliAgentExecutor, HarnessError, PlanningExecutor

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

ENVELOPE = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "fake harness",
}


def _wrapper(tmp: Path, name: str, script: str) -> Path:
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


def _script(version: str, events: list[str], *, claude_style: bool = False) -> str:
    """Fake harness: --version reply, stdin package handling, stdout event lines."""
    lines = [
        "import json, os, sys",
        "from pathlib import Path",
        "",
        "if '--version' in sys.argv[1:]:",
    ]
    if claude_style:
        lines += ["    print('unexpected call: --version', flush=True)", "    raise SystemExit(99)"]
    else:
        lines += [f"    print({version!r})", "    raise SystemExit(0)"]
    lines += [
        "",
        "raw = sys.stdin.buffer.read().decode('utf-8', 'replace').replace('\\r\\n', '\\n')",
        "_, _, body = raw.partition('\\n\\n')",
        "request = json.loads(body)",
        "record = {",
        "    'argv': sys.argv[1:],",
        "    'cwd': os.getcwd(),",
        "    'env': {n: os.environ.get(n) for n in (",
        "        'DSH_SESSION_ID', 'DSH_HOME', 'ANTHROPIC_DEFAULT_OPUS_MODEL')},",
        "}",
        "Path(request['run_dir'], 'harness-record.json').write_text(",
        "    json.dumps(record, ensure_ascii=False), encoding='utf-8')",
        "Path('src').mkdir(exist_ok=True)",
        "Path('src/app.py').write_text(\"print('ok')\\n\", encoding='utf-8')",
        f"envelope = {ENVELOPE!r}",
        "Path(request['result_path']).write_text(",
        "    json.dumps(envelope, ensure_ascii=False), encoding='utf-8')",
        f"for line in {events!r}:",
        "    print(line.replace('{envelope}', json.dumps(json.dumps(envelope, ensure_ascii=False),",
        "        ensure_ascii=False)[1:-1]), flush=True)",
    ]
    return "\n".join(lines) + "\n"


def _config(tmp_path: Path, harness: str, wrapper: Path, *extra: str) -> Any:
    lines = ["[harness]", f'default = "{harness}"', f"{harness}_bin = {json.dumps(str(wrapper))}"]
    lines.extend(extra)
    path = tmp_path / "se.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return load_config(path)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _record(run_dir: Path) -> dict[str, Any]:
    return _json(run_dir / "harness-record.json")


def _worktree(run_dir: Path, ticket: str) -> Path:
    root = run_dir.parent.parent / ".se" / "worktrees" / run_dir.name
    return root / ticket


# --------------------------------------------------------------------------- #
# full runs through the public se.run entry
# --------------------------------------------------------------------------- #


def test_pi_harness_full_run_completes_with_version_recorded(tmp_path: Path) -> None:
    pi = _wrapper(
        tmp_path,
        "pi",
        _script(
            "1.8.0",
            [
                '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"DONE"}]}}',
                '{"type":"agent_end","messages":[]}',
            ],
        ),
    )
    config = _config(tmp_path, "pi", pi)
    run_dir = se.run("pi full run", config=config, runs_dir=tmp_path / "runs")

    state = _json(run_dir / "state.json")
    assert state["status"] == "completed", state["status"]
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE" and task["attempt"] == 1

    manifest = _json(run_dir / "manifest.json")
    assert manifest["versions"] == {"se": se.__version__, "harness": "pi 1.8.0"}
    events = _events(run_dir)
    assert events[0]["event"] == "run_started"
    assert events[0]["harness"] == "pi 1.8.0"

    record = _record(run_dir)
    argv = record["argv"]
    assert argv[:4] == ["-p", "--mode", "json", "--no-mcp"]
    # Minimal pi config: the coder role declares harness claude, so its model
    # name is not injected into pi (D-114); pi uses its own default model.
    assert "--model" not in argv
    assert argv[argv.index("--tools") + 1] == "read,write,edit,bash"
    assert Path(argv[argv.index("--session-dir") + 1]).name == "pi-session"
    cwd = Path(record["cwd"]).resolve()
    assert cwd == _worktree(run_dir, "T1.1-a1-N_code").resolve()
    logs = run_dir / "logs" / "T1.1-a1-N_code"
    for name in ("input.json", "stdout.log", "stderr.log", "result.json"):
        assert (logs / name).is_file(), name


def test_pi_minimal_config_with_operator_model_override(tmp_path: Path) -> None:
    """The documented pi setup passes ``--model deepseek-flash`` via ``pi_args`` once."""
    pi = _wrapper(
        tmp_path,
        "pi",
        _script(
            "1.8.0",
            [
                '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"DONE"}]}}'
            ],
        ),
    )
    config = _config(tmp_path, "pi", pi, 'pi_args = ["--model", "deepseek-flash"]')
    run_dir = se.run("pi operator model", config=config, runs_dir=tmp_path / "runs")
    assert _json(run_dir / "state.json")["status"] == "completed"
    argv = _record(run_dir)["argv"]
    assert argv.count("--model") == 1
    assert argv[argv.index("--model") + 1] == "deepseek-flash"


def test_dsh_harness_full_run_completes_with_version_recorded(tmp_path: Path) -> None:
    dsh = _wrapper(
        tmp_path,
        "dsh",
        _script(
            "0.3.0-rc.3",
            [
                '{"type":"session","sessionId":"s-1"}',
                '{"type":"status","phase":"step_end","usage":{"inputTokens":3,"outputTokens":4}}',
                '{"type":"text","text":"DONE"}',
                '{"type":"final","sessionId":"s-1","reason":{"kind":"completed"},"text":"DONE"}',
            ],
        ),
    )
    config = _config(tmp_path, "dsh", dsh)
    run_dir = se.run("dsh full run", config=config, runs_dir=tmp_path / "runs")

    state = _json(run_dir / "state.json")
    assert state["status"] == "completed", state["status"]
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "DONE" and task["attempt"] == 1

    manifest = _json(run_dir / "manifest.json")
    assert manifest["versions"] == {"se": se.__version__, "harness": "dsh 0.3.0-rc.3"}
    events = _events(run_dir)
    assert events[0]["event"] == "run_started"
    assert events[0]["harness"] == "dsh 0.3.0-rc.3"

    record = _record(run_dir)
    argv = record["argv"]
    assert argv[:5] == ["--profile", "headless", "--json", "--approval-policy", "never"]
    assert argv[argv.index("--permission-mode") + 1] == "workspace-write"
    assert "--model" not in argv
    logs = run_dir / "logs" / "T1.1-a1-N_code"
    assert Path(argv[argv.index("--add-dir") + 1]).resolve() == logs.resolve()
    cwd = Path(record["cwd"]).resolve()
    assert cwd == _worktree(run_dir, "T1.1-a1-N_code").resolve()
    for name in ("input.json", "stdout.log", "stderr.log", "result.json"):
        assert (logs / name).is_file(), name


def test_existing_fake_claude_wrapper_still_completes(tmp_path: Path) -> None:
    """A claude.cmd fake that cannot answer --version must not be blocked."""
    claude = _wrapper(
        tmp_path,
        "claude",
        _script(
            "0.0.0",
            ['{"type":"result","is_error":false,"result":"done"}'],
            claude_style=True,
        ),
    )
    config = _config(tmp_path, "claude", claude)
    run_dir = se.run("claude regression", config=config, runs_dir=tmp_path / "runs")

    assert _json(run_dir / "state.json")["status"] == "completed"
    manifest = _json(run_dir / "manifest.json")
    # Version could not be parsed: the registered harness is recorded by name only.
    assert manifest["versions"] == {"se": se.__version__, "harness": "claude"}
    assert _events(run_dir)[0]["harness"] == "claude"
    argv = _record(run_dir)["argv"]
    assert argv[:5] == ["-p", "--output-format", "json", "--permission-mode", "acceptEdits"]
    assert argv[argv.index("--allowedTools") + 1] == "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash"


def test_unversioned_registered_harness_is_recorded_by_name(tmp_path: Path) -> None:
    pi = _wrapper(
        tmp_path,
        "pi",
        _script("not-a-version", ['{"type":"final","text":"DONE"}']),
    )
    config = _config(tmp_path, "pi", pi)
    run_dir = se.run("pi unversioned", config=config, runs_dir=tmp_path / "runs")
    manifest = _json(run_dir / "manifest.json")
    assert manifest["versions"] == {"se": se.__version__, "harness": "pi"}
    assert _events(run_dir)[0]["harness"] == "pi"


# --------------------------------------------------------------------------- #
# preflight failures happen before any run directory exists
# --------------------------------------------------------------------------- #


def test_missing_registered_harness_fails_before_creating_a_run(tmp_path: Path) -> None:
    missing = tmp_path / "missing" / "pi.cmd"
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        f'[harness]\ndefault = "pi"\npi_bin = {json.dumps(str(missing))}\n', encoding="utf-8"
    )
    with pytest.raises(HarnessError) as caught:
        se.run("no harness", config=load_config(config_path), runs_dir=tmp_path / "runs")
    error = caught.value
    assert error.kind == "not_installed"
    assert "not_installed" in str(error) and "pi" in str(error) and "pi_bin" in str(error)
    assert not (tmp_path / "runs").exists()


def test_missing_plain_bin_name_fails_before_creating_a_run(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        '[harness]\ndefault = "pi"\npi_bin = "definitely-no-such-pi-153"\n', encoding="utf-8"
    )
    with pytest.raises(HarnessError) as caught:
        se.run("no harness", config=load_config(config_path), runs_dir=tmp_path / "runs")
    assert caught.value.kind == "not_installed"
    assert "pi_bin" in str(caught.value)
    assert not (tmp_path / "runs").exists()


def test_incompatible_harness_version_fails_before_creating_a_run(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _script("1.7.0", []))
    config = _config(tmp_path, "pi", pi)
    with pytest.raises(HarnessError) as caught:
        se.run("old pi", config=config, runs_dir=tmp_path / "runs")
    error = caught.value
    assert error.kind == "version_incompatible"
    assert "1.7.0" in str(error) and "1.8.0" in str(error)
    assert not (tmp_path / "runs").exists()


# --------------------------------------------------------------------------- #
# dispatch-time recheck and the CLI error surface
# --------------------------------------------------------------------------- #


def test_dispatch_recheck_turns_a_vanished_harness_into_a_config_error(tmp_path: Path) -> None:
    pi = _wrapper(tmp_path, "pi", _script("1.8.0", ['{"type":"final","text":"DONE"}']))

    class _VanishingHarness(CliAgentExecutor):
        calls = 0

        def preflight(self) -> dict[str, Any]:
            type(self).calls += 1
            if type(self).calls == 1:
                return super().preflight()
            raise HarnessError(
                "not_installed",
                "harness 'pi' 不可用（not_installed）：运行中可执行文件消失",
                harness="pi",
                executable=str(pi),
            )

    config = _config(tmp_path, "pi", pi)
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=config,
        versions={"se": "test"},
        executor=_VanishingHarness(str(pi), timeout_s=30),
        direct_executor=PlanningExecutor(),
        probe=ProbeRunner(timeout_s=5),
        doc_verify=PlanningExecutor.verify,
    )
    run_dir = orchestrator.run_to_completion("dispatch recheck")

    assert _VanishingHarness.calls == 2
    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["status"] == "NEEDS_HUMAN", task
    assert task["attempt"] == 0 and task["attempts"] == []
    assert [ticket for ticket in state["tickets"] if ticket["task_id"] == "T1.1"] == []

    events = _events(run_dir)
    config_errors = [event for event in events if event["event"] == "config_error"]
    assert len(config_errors) == 1, config_errors
    assert config_errors[0]["phase"] == "dispatch"
    assert config_errors[0]["task_id"] == "T1.1"
    assert "not_installed" in config_errors[0]["message"]
    assert [event for event in events if event["event"] == "retry_scheduled"] == []
    assert set(state) == {
        "run_id",
        "seq",
        "status",
        "project_path",
        "graph_ref",
        "config",
        "versions",
        "tasks",
        "tickets",
        "running",
        "queue",
        "quarantine",
        "evaluation",
    }


def test_cli_reports_missing_harness_without_a_traceback(tmp_path: Path) -> None:
    missing = tmp_path / "missing" / "pi.cmd"
    (tmp_path / "se.toml").write_text(
        f'[harness]\ndefault = "pi"\npi_bin = {json.dumps(str(missing))}\n', encoding="utf-8"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), env.get("PYTHONPATH")) if part)
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, "-m", "se", "run", "--idea", "no harness"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode != 0
    assert "Traceback" not in completed.stderr
    assert "not_installed" in completed.stderr
    assert "pi_bin" in completed.stderr
    assert "错误" in completed.stderr
    assert not (tmp_path / "runs").exists()
