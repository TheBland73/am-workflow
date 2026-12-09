"""事件清单快照：emit/transport 双向比对、payload schema 归属与仓库现状。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "events_snapshot_under_test", TOOLS / "events_snapshot.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_tree(root: Path, source: str) -> None:
    (root / "backend" / "app").mkdir(parents=True)
    (root / "backend" / "app" / "sample.py").write_text(source, encoding="utf-8")
    (root / "specs" / "events" / "payloads").mkdir(parents=True)
    (root / "specs" / "events" / "events.json").parent.mkdir(parents=True, exist_ok=True)


SAMPLE_SOURCE = """
from app.engine.events import emit, emit_token
from app.engine.plan_bus import plan_bus

EVENT_PAUSED = "run_paused"


async def run(plan_id: str) -> None:
    await emit("r", "alpha", None, {})
    await emit("r", EVENT_PAUSED, None, {})
    emit_token("r", None, "x")
    await plan_bus.publish(plan_id, "plan_token", {"text": "x"})
"""


def test_repository_snapshot_is_in_sync() -> None:
    module = load_tool()
    assert module.main(["--check", "--root", str(REPO_ROOT)]) == 0


def test_write_then_new_emit_fails_check(tmp_path: Path, capsys) -> None:
    module = load_tool()
    make_tree(tmp_path, SAMPLE_SOURCE)
    assert module.main(["--write", "--root", str(tmp_path)]) == 0
    assert module.main(["--check", "--root", str(tmp_path)]) == 0

    source = tmp_path / "backend" / "app" / "sample.py"
    source.write_text(
        SAMPLE_SOURCE + '\n\nasync def extra() -> None:\n    await emit("r", "beta", None, {})\n',
        encoding="utf-8",
    )
    assert module.main(["--check", "--root", str(tmp_path)]) == 1
    assert "beta" in capsys.readouterr().out


def test_snapshot_records_transport_events(tmp_path: Path) -> None:
    module = load_tool()
    make_tree(tmp_path, SAMPLE_SOURCE)
    assert module.main(["--write", "--root", str(tmp_path)]) == 0
    snapshot = json.loads(
        (tmp_path / "specs" / "events" / "events.json").read_text(encoding="utf-8")
    )
    transport = {item["name"] for item in snapshot["transport_events"]}
    assert {"node_token", "plan_token"} <= transport
    events = {item["name"] for item in snapshot["events"]}
    assert {"alpha", "run_paused"} <= events


def test_payload_schema_must_name_a_known_event(tmp_path: Path, capsys) -> None:
    module = load_tool()
    make_tree(tmp_path, SAMPLE_SOURCE)
    assert module.main(["--write", "--root", str(tmp_path)]) == 0
    payload_dir = tmp_path / "specs" / "events" / "payloads"
    (payload_dir / "ghost.schema.json").write_text(
        '{"type": "object", "properties": {}}', encoding="utf-8"
    )
    assert module.main(["--check", "--root", str(tmp_path)]) == 1
    assert "ghost" in capsys.readouterr().out
