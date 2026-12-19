"""#158a: ``se.ops`` — global operations audit log + atomic JSON write."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import se.ops as ops

pytestmark = pytest.mark.unit


def test_ops_paths_are_derived_from_runs_dir(tmp_path: Path) -> None:
    runs = tmp_path / "data" / "runs"
    runs.mkdir(parents=True)
    assert ops.ops_dir(runs) == (tmp_path / "data" / ".se").resolve()
    assert ops.audit_path(runs) == (tmp_path / "data" / ".se" / "audit.jsonl").resolve()
    assert ops.AUDIT_SCHEMA_VERSION == "ops-audit/1"


def test_append_and_read_roundtrip(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    first = ops.append_audit(
        runs,
        event="retention.delete",
        actor="cli",
        run_id="r1",
        details={"bytes": 3},
        now="2026-01-02T03:04:05Z",
    )
    assert first["schema_version"] == "ops-audit/1"
    assert first["seq"] == 1 and first["ts"] == "2026-01-02T03:04:05Z"
    assert first["event"] == "retention.delete" and first["actor"] == "cli"
    assert first["run_id"] == "r1" and first["details"] == {"bytes": 3}
    second = ops.append_audit(runs, event="budget.pause", actor="orchestrator")
    assert second["seq"] == 2 and second["run_id"] is None and second["details"] == {}
    rows = ops.read_audit(runs)
    assert [row["seq"] for row in rows] == [1, 2]
    assert ops.read_audit(runs, limit=1) == [rows[-1]]
    assert ops.audit_path(runs).read_text(encoding="utf-8").count("\n") == 2


def test_bad_lines_are_skipped_and_seq_continues_from_valid_max(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    path = ops.audit_path(runs)
    path.parent.mkdir(parents=True)
    valid = {
        "schema_version": "ops-audit/1",
        "seq": 10,
        "ts": "2026-01-01T00:00:00Z",
        "event": "retention.pin",
        "actor": "cli",
        "run_id": None,
        "details": {},
    }
    path.write_text(
        "\n".join(
            [
                json.dumps(valid),
                "not json",
                json.dumps({"seq": 50}),  # missing event: not a valid row
                json.dumps({"seq": 11, "event": ""}),
                json.dumps([1, 2]),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert [row["seq"] for row in ops.read_audit(runs)] == [10]
    # A line without event is bad -> skipped; seq must be max(valid)+1 = 11.
    record = ops.append_audit(runs, event="retention.unpin", actor="cli")
    assert record["seq"] == 11
    assert [row["seq"] for row in ops.read_audit(runs)] == [10, 11]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"event": "Bad Event", "actor": "cli"},
        {"event": "1bad", "actor": "cli"},
        {"event": "ok", "actor": ""},
        {"event": "ok", "actor": 5},
        {"event": "ok", "actor": "cli", "run_id": ""},
        {"event": "ok", "actor": "cli", "details": ["x"]},
        {"event": "ok", "actor": "cli", "details": {"bad": object()}},
    ],
)
def test_invalid_arguments_are_rejected(tmp_path: Path, kwargs: dict) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    with pytest.raises((ValueError, TypeError)):
        ops.append_audit(runs, **kwargs)
    assert ops.read_audit(runs) == []
    assert not ops.audit_path(runs).exists()


def test_read_audit_missing_is_empty_and_read_only(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    assert ops.read_audit(runs) == []
    assert not (tmp_path / ".se").exists()
    with pytest.raises(ValueError):
        ops.read_audit(runs, limit=0)


def test_write_json_atomic_roundtrip_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "pins.json"
    ops.write_json_atomic(target, {"a": 1, "中文": "值"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1, "中文": "值"}
    assert [entry.name for entry in target.parent.iterdir()] == ["pins.json"]
