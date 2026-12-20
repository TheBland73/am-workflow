"""Unit: ``se.run`` wires the real CLI carrier, probe and planning executor.

The carrier is built from ``[harness]`` (``default`` / ``claude_bin`` /
``claude_args``); the sealed ``T1.1`` coding task then runs in an isolated
worktree re-cut from ``main`` on every attempt (D-052). A failure spends all
three attempts and stops at ``needs_human``; quarantine events are 14c/14d.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

import se
from se.config import Config, load_config
from se.probe import ProbeRunner
from se.roles import load_roles
from se.runtime import CliAgentExecutor, DirectModelExecutor, PlanningExecutor

pytestmark = pytest.mark.unit

SUCCESS_HARNESS = """
import json, os, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
ticket = request["ticket_data"]
# The marker lives in the run directory: anything written inside the worktree
# is a diff and would legitimately trip the allowed_files drift check.
Path(request["run_dir"], "cwd.txt").write_text(os.getcwd(), encoding="utf-8")
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\\n", encoding="utf-8")
envelope = {
    "files_modified": ["src/app.py"],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": f"wired attempt {ticket['attempt_no']}",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""

FAIL_HARNESS = """
import json, sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
Path("cwd.txt").write_text(str(Path.cwd()), encoding="utf-8")
raise SystemExit(1)
"""


def _script(work: Path, name: str, source: str) -> Path:
    path = work / name
    path.write_text(source, encoding="utf-8")
    return path


def _config(work: Path, script: Path):
    work.mkdir(parents=True, exist_ok=True)
    path = work / "se.toml"
    path.write_text(
        "\n".join(
            [
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return load_config(path)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_se_run_maps_harness_config_to_carrier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SE_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    script = _script(tmp_path, "harness.py", "pass")
    config = _config(tmp_path, script)
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            captured["runs_dir"] = runs_dir
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            captured["idea"] = idea
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)

    assert se.run("wired", config=config, runs_dir=tmp_path / "runs") == Path("captured-run")

    executor = captured["executor"]
    assert isinstance(executor, CliAgentExecutor)
    assert executor.command == (sys.executable, str(script))
    assert executor.timeout_s == float(config.timeouts.coding_s)
    assert isinstance(captured["direct_executor"], PlanningExecutor)
    assert isinstance(captured["probe"], ProbeRunner)
    assert captured["doc_verify"] == PlanningExecutor.verify
    assert captured["idea"] == "wired"


def test_se_run_uses_the_real_provider_when_env_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SE_PROVIDER", "1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            captured["runs_dir"] = runs_dir
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            captured["idea"] = idea
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)
    config = Config()

    assert se.run("provider", config=config) == Path("captured-run")

    executor = captured["direct_executor"]
    assert isinstance(executor, DirectModelExecutor)
    assert executor.timeout_s == float(config.model.request_timeout_s)
    assert executor.max_tokens == config.model.max_tokens
    assert captured["idea"] == "provider"


def test_registered_harness_keeps_registry_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registered ``claude`` harness keeps its headless flags and gains #26 flags."""
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "\n".join(
            [
                "[harness]",
                'default = "claude"',
                'claude_bin = "claude"',
                'claude_args = ["--verbose"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)

    se.run("registered", config=load_config(config_path), runs_dir=tmp_path / "runs")

    executor = captured["executor"]
    assert isinstance(executor, CliAgentExecutor)
    coder_model = load_roles()["coder"].model
    # The registry flags come first; the operator's ``_args`` extend them, then
    # the coder role model (#27) and capabilities (#26) are appended.
    assert executor.command == (
        "claude",
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits",
        "--verbose",
        "--model",
        coder_model,
        "--allowedTools",
        "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash",
    )


def test_stock_harness_injects_the_cli_carrier_without_explicit_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """15c: an empty ``claude_args`` must still inject the CLI carrier."""
    config = load_config(tmp_path / "missing.toml")
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)

    se.run("coding phase", config=config, runs_dir=tmp_path / "runs")

    executor = captured["executor"]
    assert isinstance(executor, CliAgentExecutor)
    coder_model = load_roles()["coder"].model
    assert executor.command == (
        "claude",
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits",
        "--model",
        coder_model,
        "--allowedTools",
        "Read,Glob,Grep,Write,Edit,NotebookEdit,Bash",
    )
    assert isinstance(captured["direct_executor"], PlanningExecutor)


def test_unknown_harness_is_rejected_before_creating_a_run(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[harness]\ndefault = "unknown"\n', encoding="utf-8")

    with pytest.raises(ValueError, match="harness"):
        se.run("nope", config=load_config(config_path), runs_dir=tmp_path / "runs")

    assert not (tmp_path / "runs").exists()


def test_pi_harness_uses_the_registered_headless_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[harness]\ndefault = "pi"\n', encoding="utf-8")
    config = load_config(config_path)
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)

    se.run("pi coding", config=config, runs_dir=tmp_path / "runs")

    # #153 / D-114: pi is a registered harness, so the config default keeps its
    # headless flags and --tools capability mapping.  The coder role declares
    # ``harness: claude``, so its model name (a claude-namespace id) is NOT
    # injected into pi: pi falls back to its own configured default model.
    executor = captured["executor"]
    assert isinstance(executor, CliAgentExecutor)
    assert executor.command == (
        "pi",
        "-p",
        "--mode",
        "json",
        "--no-mcp",
        "--tools",
        "read,write,edit,bash",
    )
    assert "--model" not in executor.command
    assert isinstance(captured["direct_executor"], PlanningExecutor)


def test_pi_harness_operator_model_override_is_passed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The documented minimal pi setup overrides the model via ``pi_args``."""
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        '[harness]\ndefault = "pi"\npi_args = ["--model", "deepseek-flash"]\n', encoding="utf-8"
    )
    config = load_config(config_path)
    captured: dict[str, Any] = {}

    class _Capture:
        def __init__(self, runs_dir: Any, **kwargs: Any) -> None:
            captured.update(kwargs)

        def run_to_completion(self, idea: str) -> Path:
            return Path("captured-run")

    monkeypatch.setattr(se, "Orchestrator", _Capture)

    se.run("pi coding", config=config, runs_dir=tmp_path / "runs")

    executor = captured["executor"]
    assert isinstance(executor, CliAgentExecutor)
    assert executor.command == (
        "pi",
        "-p",
        "--mode",
        "json",
        "--no-mcp",
        "--model",
        "deepseek-flash",
        "--tools",
        "read,write,edit,bash",
    )
    assert executor.command.count("--model") == 1


@pytest.mark.parametrize("value", ['"foo"', "{ a = 1 }"])
def test_harness_args_must_be_arrays(tmp_path: Path, value: str) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f"[harness]\nclaude_args = {value}\n", encoding="utf-8")

    # A TOML scalar / inline table must not be silently turned into argv.
    with pytest.raises(TypeError, match="harness.claude_args"):
        load_config(config_path)


def test_success_run_executes_t1_1_once_and_completes(tmp_path: Path) -> None:
    script = _script(tmp_path, "ok_harness.py", SUCCESS_HARNESS)
    config = _config(tmp_path / "cfg", script)

    run_dir = se.run("success path", config=config, runs_dir=tmp_path / "runs")

    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    assert task["attempt"] == 1 and len(task["attempts"]) == 1, task
    assert task["status"] == "DONE", task
    assert state["status"] == "completed", state["status"]

    manifest = _json(run_dir / "manifest.json")
    assert manifest["sealed_at"], manifest

    # 15c: a PASSing coding ticket contributes one changelog truth-source line.
    changelog = run_dir / "artifacts" / "changelog.ndjson"
    entries = [line for line in changelog.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(entries) == 1, entries
    assert json.loads(entries[0])["task_id"] == "T1.1"

    names = [event["event"] for event in _events(run_dir)]
    assert names.count("retry_scheduled") == 0
    assert names.count("quarantine_created") == 0

    worktrees = run_dir.parent.parent / ".se" / "worktrees" / run_dir.name
    cwd = Path((run_dir / "cwd.txt").read_text(encoding="utf-8"))
    assert cwd.resolve() == (worktrees / "T1.1-a1-N_code").resolve()
    assert cwd.resolve() != run_dir.resolve()


def test_failure_run_retries_three_clean_attempts(tmp_path: Path) -> None:
    script = _script(tmp_path, "bad_harness.py", FAIL_HARNESS)
    config = _config(tmp_path / "cfg", script)

    run_dir = se.run("failure path", config=config, runs_dir=tmp_path / "runs")

    state = _json(run_dir / "state.json")
    task = next(item for item in state["tasks"] if item["id"] == "T1.1")
    # D-053: one initial attempt plus two rework attempts.
    assert task["attempt"] == 3 and len(task["attempts"]) == 3, task
    assert task["status"] == "NEEDS_HUMAN", task["status"]
    assert state["status"] == "needs_human", state["status"]
    # 14c preserves the exhausted worktree under quarantine/<task-id> (D-056);
    # 14d announces it with one quarantine_created event.
    leak = run_dir / "quarantine" / "T1.1" / "cwd.txt"
    assert leak.is_file(), leak
    assert "T1.1-a3-N_fix" in leak.read_text(encoding="utf-8")

    events = _events(run_dir)
    names = [event["event"] for event in events]
    assert names.count("retry_scheduled") == 2
    assert names.count("quarantine_created") == 1
    codes = [
        event.get("exit_code")
        for event in events
        if event["event"] == "ticket_finished" and event["task_id"] == "T1.1"
    ]
    # The contract failure is exit 1 on every attempt; the leak-based clean
    # re-cut proof lives in tools/verify/ticket_14b.py's harness.
    assert codes == [1, 1, 1], codes
    assert _json(run_dir / "manifest.json")["sealed_at"] is None
