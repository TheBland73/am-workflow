"""Pytest bootstrap: make the worktree ``src`` importable without installing."""

import json
import sys
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def pytest_configure(config: pytest.Config) -> None:
    """Register the layer marker locally; ticket 1 owns ``pyproject.toml``."""
    config.addinivalue_line("markers", "unit: fast pure tests (spec-infra §3.1)")


#: Minimal success harness: writes ``src/app.py`` in the worktree and a valid
#: unified envelope to the ``result_path`` from ``input.json`` (15c).
_FAKE_HARNESS = """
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
    "self_report": "fake unit harness",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""


@pytest.fixture
def fake_harness_toml():
    """Return ``write(dir) -> str``: a fake CLI plus its ``[harness]`` TOML.

    ``se.run`` always injects a CLI carrier (15c), so tests that exercise the
    full run must point ``harness.claude_bin`` at a deterministic script
    instead of spawning the real ``claude`` binary.
    """

    def _write(work: Path) -> str:
        work.mkdir(parents=True, exist_ok=True)
        script = work / "fake_unit_harness.py"
        script.write_text(_FAKE_HARNESS, encoding="utf-8")
        return "\n".join(
            [
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
            ]
        )

    return _write


def _make_run_dir(
    runs_dir: Path,
    run_id: str,
    *,
    status: str = "completed",
    sealed_at: str | None = "2026-01-01T00:00:00Z",
    tasks: list[dict] | None = None,
    payload_bytes: int = 0,
) -> Path:
    """Create a minimal run directory for retention / governance tests (#158)."""
    run = Path(runs_dir) / run_id
    for sub in ("artifacts", "logs", "control/done", "control/rejected", "quarantine"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    manifest: dict = {"run_id": run_id, "sealed_at": sealed_at}
    state: dict = {
        "run_id": run_id,
        "status": status,
        "tasks": list(tasks or []),
        "tickets": [],
        "queue": [],
        "running": [],
    }
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (run / "events.jsonl").write_text("", encoding="utf-8")
    if payload_bytes:
        (run / "artifacts" / "blob.bin").write_bytes(b"x" * payload_bytes)
    return run


@pytest.fixture
def make_run():
    """Return a helper that creates a minimal sealed/unsealed run directory."""

    def _factory(runs_dir: Path, run_id: str, **kwargs) -> Path:
        return _make_run_dir(runs_dir, run_id, **kwargs)

    return _factory
