"""#158b: ``[retention]`` config, RetentionPolicy and human pins."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from se.config import load_config
from se.ops import read_audit
from se.retention import RetentionPolicy, list_pins, pin_run, unpin_run

pytestmark = pytest.mark.unit


def test_retention_config_defaults_and_override(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.retention == RetentionPolicy()
    assert cfg.retention.enabled is False and cfg.retention.archive is False
    path = tmp_path / "se.toml"
    path.write_text(
        "[retention]\n"
        "enabled = true\n"
        "max_age_days = 7\n"
        "failed_max_age_days = 3\n"
        "max_runs = 10\n"
        "max_bytes = 2048\n"
        "keep_recent = 2\n"
        "archive = true\n",
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded.retention == RetentionPolicy(
        enabled=True,
        max_age_days=7,
        failed_max_age_days=3,
        max_runs=10,
        max_bytes=2048,
        keep_recent=2,
        archive=True,
    )


@pytest.mark.parametrize(
    ("body", "exc"),
    [
        ("enabled = 1\n", TypeError),
        ("archive = 'yes'\n", TypeError),
        ("max_age_days = -1\n", ValueError),
        ("max_age_days = '7'\n", TypeError),
        ("max_age_days = true\n", TypeError),
        ("max_bytes = 1.5\n", TypeError),
        ("keep_recent = 0\n", None),  # 0 = rule disabled -> accepted
        ("unknown_key = 1\n", ValueError),
    ],
)
def test_retention_config_validation(
    tmp_path: Path, body: str, exc: type[Exception] | None
) -> None:
    path = tmp_path / "se.toml"
    path.write_text("[retention]\n" + body, encoding="utf-8")
    if exc is None:
        assert load_config(path).retention.keep_recent == 0
        return
    with pytest.raises(exc, match="retention."):
        load_config(path)


def test_existing_config_validation_still_rejects_nonpositive_timeout(tmp_path: Path) -> None:
    path = tmp_path / "se.toml"
    path.write_text("[timeouts]\nreview_s = 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="timeouts.review_s"):
        load_config(path)


def test_pin_unpin_list_and_audit(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "r1")
    make_run(runs, "r2")
    record = pin_run(runs, "r1", reason="keep evidence", now="2026-01-02T00:00:00Z")
    assert record == {
        "run_id": "r1",
        "reason": "keep evidence",
        "pinned_at": "2026-01-02T00:00:00Z",
    }
    pins_file = tmp_path / ".se" / "pins.json"
    assert pins_file.is_file()
    raw = json.loads(pins_file.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "ops-pins/1" and "r1" in raw["pins"]
    assert list_pins(runs) == {
        "r1": {"reason": "keep evidence", "pinned_at": "2026-01-02T00:00:00Z"}
    }
    # A second pin keeps the original pinned_at (idempotent) and may update reason.
    again = pin_run(runs, "r1", reason="new reason", now="2026-03-01T00:00:00Z")
    assert again["pinned_at"] == "2026-01-02T00:00:00Z"
    assert again["reason"] == "new reason"
    assert list_pins(runs)["r1"]["reason"] == "new reason"
    log = read_audit(runs)
    assert [entry["event"] for entry in log] == ["retention.pin", "retention.pin"]
    assert log[0]["actor"] == "cli" and log[0]["run_id"] == "r1"
    assert unpin_run(runs, "r1") is True
    assert unpin_run(runs, "r1") is False
    assert list_pins(runs) == {}
    assert [entry["event"] for entry in read_audit(runs)] == [
        "retention.pin",
        "retention.pin",
        "retention.unpin",
    ]
    # pins/audit live in the governance sidecar, never inside a run directory.
    assert not any(path.name in {"pins.json", "audit.jsonl"} for path in (runs / "r1").rglob("*"))


def test_pin_rejects_missing_or_unsafe_run_id(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "r1")
    with pytest.raises(FileNotFoundError):
        pin_run(runs, "nope")
    for bad in ("../r1", "r1/../x", "", ".hidden", "a\\b", ".."):
        with pytest.raises(ValueError):
            pin_run(runs, bad)
    (runs / "afile").write_text("x", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        pin_run(runs, "afile")


def test_corrupt_pins_fail_safe(tmp_path: Path, make_run) -> None:
    runs = tmp_path / "runs"
    make_run(runs, "r1")
    path = tmp_path / ".se" / "pins.json"
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError):
        list_pins(runs)
    with pytest.raises(ValueError):
        pin_run(runs, "r1")
    path.write_text(json.dumps({"schema_version": "nope", "pins": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        list_pins(runs)
