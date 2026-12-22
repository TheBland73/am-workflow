"""Unit: targeted replay (Issue #145 / ADR-145) — offline, source run read-only.

Covers the four acceptance scenarios: successful replay, failed-ticket replay,
refusal when input/upstream/config/git-base drift, and downstream stale marking.
Every replay asserts the source run directory is byte-level unchanged.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

import se
from se.cli import main
from se.config import load_config

pytestmark = pytest.mark.unit

_GOOD_HARNESS = """
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "replay fake harness",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""

_FAIL_HARNESS = """
import sys
sys.exit(1)
"""


def _write_harness(root: Path, name: str, source: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    script = root / f"{name}.py"
    script.write_text(source, encoding="utf-8")
    return script


def _config(root: Path, script: Path) -> Any:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "se.toml"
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


def _tree_digest(root: Path) -> str:
    entries: list[list[str]] = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            entries.append([rel, hashlib.sha256(path.read_bytes()).hexdigest()])
    return hashlib.sha256(json.dumps(entries).encode("utf-8")).hexdigest()


def _ticket_id(run_dir: Path, task_id: str, role: str | None = None) -> str:
    state = _json(run_dir / "state.json")
    for ticket in state["tickets"]:
        if ticket.get("task_id") == task_id and (role is None or ticket.get("role") == role):
            return str(ticket["id"])
    raise AssertionError(f"ticket not found: {task_id}")


@pytest.fixture(scope="module")
def completed_source(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("replay_ok")
    script = _write_harness(root, "harness", _GOOD_HARNESS)
    config = _config(root, script)
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("SE_PROVIDER", raising=False)
        run_dir = se.run("replay source", config=config, runs_dir=root / "runs")
    return {"root": root, "config": config, "run_dir": run_dir, "run_id": run_dir.name}


def _failed_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.delenv("SE_PROVIDER", raising=False)
    root = tmp_path / "failed"
    script = _write_harness(root, "fail_harness", _FAIL_HARNESS)
    config = _config(root, script)
    run_dir = se.run("replay failed source", config=config, runs_dir=root / "runs")
    return {"root": root, "config": config, "run_dir": run_dir, "run_id": run_dir.name}


class _FixExecutor:
    """Success executor that writes the allowed file into the replay worktree."""

    def run(
        self, ticket: Mapping[str, Any], run_dir: Path, *, on_start: Any = None
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        worktree = Path(str(ticket["worktree"]))
        (worktree / "src").mkdir(exist_ok=True)
        (worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "fixed"}],
                "payload": {},
                "self_report": "replay fixer",
            },
        }


def test_replay_completed_ticket_creates_new_sealed_run_with_provenance(
    completed_source: dict[str, Any], tmp_path: Path
) -> None:
    source = completed_source
    src_dir: Path = source["run_dir"]
    before = _tree_digest(src_dir)
    ticket_id = _ticket_id(src_dir, "P-PROPOSAL")
    result = se.replay_ticket(
        src_dir,
        ticket_id,
        config=source["config"],
        runs_dir=source["root"] / "runs",
    )

    assert result["ok"] is True
    assert result["source_run_id"] == source["run_id"]
    assert result["source_ticket_id"] == ticket_id
    assert result["source_attempt"] == 1
    assert result["replay_id"] == Path(result["replay_dir"]).name
    assert result["status"] == "DONE" and result["outcome"] == "PASS"
    assert Path(result["replay_dir"]) != src_dir
    assert _tree_digest(src_dir) == before
    # The new result lives under its own run dir and carries the source chain.
    replay_dir = Path(result["replay_dir"])
    replay = _json(replay_dir / "replay.json")
    assert replay["source_run_id"] == source["run_id"]
    assert replay["source_attempt"] == 1
    assert replay["replay_id"] == result["replay_id"]
    assert replay["comparison"]["source_outcome"] == "PASS"
    assert replay["comparison"]["replay_outcome"] == "PASS"
    manifest = _json(replay_dir / "manifest.json")
    assert manifest["replay_id"] == result["replay_id"]
    assert manifest["source_run_id"] == source["run_id"]
    assert manifest["source_attempt"] == 1
    assert isinstance(manifest["sealed_at"], str) and manifest["sealed_at"]
    state = _json(replay_dir / "state.json")
    record = next(t for t in state["tickets"] if t.get("replay_id") == result["replay_id"])
    assert record["source_run_id"] == source["run_id"]
    assert record["source_attempt"] == 1
    assert record["status"] == "DONE"
    task = next(t for t in state["tasks"] if t["id"] == "P-PROPOSAL")
    replay_attempt = next(a for a in task["attempts"] if result["replay_id"] == a.get("replay_id"))
    assert replay_attempt["source_attempt"] == 1
    assert replay_attempt["outcome"] == "PASS"


def test_replay_failed_ticket_produces_new_result_keeping_source_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _failed_source(tmp_path, monkeypatch)
    src_dir: Path = source["run_dir"]
    before = _tree_digest(src_dir)
    ticket_id = _ticket_id(src_dir, "T1.1", role="coder")
    original = next(t for t in _json(src_dir / "state.json")["tickets"] if t["id"] == ticket_id)
    assert original["status"] == "FAILED"
    result = se.replay_ticket(
        src_dir,
        ticket_id,
        config=source["config"],
        runs_dir=source["root"] / "runs",
        executor=_FixExecutor(),
    )

    assert result["ok"] is True
    assert result["status"] == "DONE" and result["outcome"] == "PASS"
    assert result["comparison"]["source_status"] == "FAILED"
    assert result["comparison"]["source_outcome"] == "FAIL_CONTRACT"
    assert result["comparison"]["replay_outcome"] == "PASS"
    assert _tree_digest(src_dir) == before
    # The failed source ticket stays exactly as it was; the replay is a new record.
    state = _json(Path(result["replay_dir"]) / "state.json")
    old = next(t for t in state["tickets"] if t["id"] == ticket_id)
    assert old["status"] == "FAILED"
    new = next(t for t in state["tickets"] if t.get("replay_id") == result["replay_id"])
    assert new["id"] != ticket_id and new["status"] == "DONE"


def test_replay_refuses_when_input_upstream_config_or_git_base_changed(
    completed_source: dict[str, Any], tmp_path: Path
) -> None:
    source = completed_source
    src_dir: Path = source["run_dir"]
    before = _tree_digest(src_dir)
    runs_dir = tmp_path / "runs"
    proposal = _ticket_id(src_dir, "P-PROPOSAL")
    coding = _ticket_id(src_dir, "T1.1", role="coder")

    # 1. Input hash drift.
    bad_input = tmp_path / "bad_input"
    shutil.copytree(src_dir, bad_input)
    state = _json(bad_input / "state.json")
    ticket = next(t for t in state["tickets"] if t["id"] == proposal)
    ticket["input_hash"] = "0" * 64
    (bad_input / "state.json").write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(se.ReplayError) as exc:
        se.replay_ticket(bad_input, proposal, config=source["config"], runs_dir=runs_dir)
    assert exc.value.code == "input_hash_mismatch"
    assert exc.value.details["expected"] == "0" * 64
    assert exc.value.details["actual"] != "0" * 64

    # 2. Upstream document hash drift (design.md edited without version bump).
    bad_doc = tmp_path / "bad_doc"
    shutil.copytree(src_dir, bad_doc)
    design = bad_doc / "artifacts" / "design.md"
    design.write_text(design.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
    with pytest.raises(se.ReplayError) as exc:
        se.replay_ticket(bad_doc, coding, config=source["config"], runs_dir=runs_dir)
    assert exc.value.code == "upstream_version_mismatch"
    assert exc.value.details["artifact"] == "design"

    # 3. Config snapshot drift.
    alt_root = tmp_path / "alt"
    alt_root.mkdir(parents=True, exist_ok=True)
    alt_path = alt_root / "se.toml"
    alt_path.write_text("[run]\nmax_concurrency = 1\n", encoding="utf-8")
    alt = load_config(alt_path)
    with pytest.raises(se.ReplayError) as exc:
        se.replay_ticket(src_dir, proposal, config=alt, runs_dir=runs_dir)
    assert exc.value.code == "config_snapshot_mismatch"
    assert exc.value.details["field"] == "current_vs_source"

    # 4. Git base drift: commit on the source project's main after seal.
    bad_git = tmp_path / "bad_git"
    shutil.copytree(src_dir, bad_git)
    subprocess.run(
        [
            "git",
            "-C",
            str(bad_git / "project"),
            "-c",
            "user.name=replay-test",
            "-c",
            "user.email=replay-test@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "tamper",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    with pytest.raises(se.ReplayError) as exc:
        se.replay_ticket(bad_git, proposal, config=source["config"], runs_dir=runs_dir)
    assert exc.value.code == "git_base_mismatch"
    assert exc.value.details["actual"] != exc.value.details["expected"]
    # Refusals only read the source; the original run stays byte-identical.
    assert _tree_digest(src_dir) == before


def test_replay_marks_downstream_tasks_stale_with_comparison_summary(
    completed_source: dict[str, Any], tmp_path: Path
) -> None:
    source = completed_source
    src_dir: Path = source["run_dir"]
    before = _tree_digest(src_dir)
    ticket_id = _ticket_id(src_dir, "P-SPEC")
    result = se.replay_ticket(
        src_dir, ticket_id, config=source["config"], runs_dir=source["root"] / "runs"
    )

    assert set(result["stale_tasks"]) == {"P-DESIGN", "P-TEST", "P-TASK"}
    state = _json(Path(result["replay_dir"]) / "state.json")
    for task_id in ("P-DESIGN", "P-TEST", "P-TASK"):
        task = next(t for t in state["tasks"] if t["id"] == task_id)
        assert task["stale"] is True
        assert task["stale_source_task_id"] == "P-SPEC"
        assert task["status"] == "TODO"
    target = next(t for t in state["tasks"] if t["id"] == "P-SPEC")
    assert target["status"] == "DONE"
    assert "stale" not in target
    unaffected = next(t for t in state["tasks"] if t["id"] == "P-REQUIREMENT")
    assert unaffected["status"] == "DONE" and "stale" not in unaffected
    replay = _json(Path(result["replay_dir"]) / "replay.json")
    assert replay["stale_tasks"] == result["stale_tasks"]
    assert replay["comparison"]["summary"]
    assert replay["comparison"]["artifact"]["old_sha256"]
    assert replay["comparison"]["artifact"]["new_sha256"]
    # graph.json is copied frozen, never edited by stale marking.
    assert (Path(result["replay_dir"]) / "graph.json").read_bytes() == (
        src_dir / "graph.json"
    ).read_bytes()
    assert _tree_digest(src_dir) == before


def test_cli_replay_prints_structured_result_and_refusal(
    completed_source: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = completed_source
    monkeypatch.delenv("SE_PROVIDER", raising=False)
    src_dir: Path = source["run_dir"]
    before = _tree_digest(src_dir)
    ticket_id = _ticket_id(src_dir, "P-DESIGN")
    monkeypatch.chdir(source["root"])

    code = main(["replay", source["run_id"], "--ticket", ticket_id, "--attempt", "1"])
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["ok"] is True
    assert out["source_attempt"] == 1 and out["outcome"] == "PASS"
    assert Path(out["replay_dir"]).is_dir()

    code = main(["replay", source["run_id"], "--ticket", ticket_id, "--attempt", "2"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["ok"] is False
    assert out["error"]["code"] == "attempt_mismatch"

    tampered_id = "tampered-run-145"
    tampered = source["root"] / "runs" / tampered_id
    shutil.copytree(src_dir, tampered)
    state = _json(tampered / "state.json")
    next(t for t in state["tickets"] if t["id"] == ticket_id)["input_hash"] = "1" * 64
    (tampered / "state.json").write_text(json.dumps(state), encoding="utf-8")
    code = main(["replay", tampered_id, "--ticket", ticket_id])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["error"]["code"] == "input_hash_mismatch"
    assert "expected" in out["error"]["details"]
    assert _tree_digest(src_dir) == before
