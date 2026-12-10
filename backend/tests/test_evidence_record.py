"""evidence_record：从快照生成 receipt/bundle，并交给 evidence_check 反向验收。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def load_tool(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def snapshot() -> dict:
    return {
        "run": {"id": "run12345678", "status": "finished", "error": None},
        "gates": [
            {
                "node_key": "gate_requirement", "kind": "gate", "status": "rejected",
                "decided_by": "demo", "feedback": "缺少验收标准",
                "decision": {"target_node": "requirement"},
            },
            {"node_key": "gate_proposal", "kind": "gate", "status": "open"},
        ],
        "usage": {"tokens_in": 12, "tokens_out": 34, "budget": 1000},
        "artifacts": [{
            "kind": "spec", "version": 2,
            "path": "runs/run12345678/artifacts/spec.v2.md", "status": "active",
        }],
    }


def make_options(module, patch: Path, **changes):
    options = module.RecordOptions(
        topic="demo-record",
        day="2026-01-01",
        command="python -c pass",
        cwd="backend",
        commit="abcdef0",
        dirty=False,
        branch="main",
        patch_path=patch,
    )
    for key, value in changes.items():
        setattr(options, key, value)
    return options


def test_record_generates_consistent_three_layers(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    check = load_tool("evidence_check")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(b"diff --git a/x b/x\n--- a/x\n+++ b/x\n")

    summary = record.record_from_snapshot(
        tmp_path, tmp_path / "evidence", tmp_path / "runs", snapshot(),
        make_options(record, patch, conclusion="通过"),
    )

    record_dir = tmp_path / "evidence" / "2026-01-01" / "demo-record"
    receipt = json.loads((record_dir / "receipt.json").read_text(encoding="utf-8"))
    bundle = json.loads((record_dir / "bundle.json").read_text(encoding="utf-8"))
    index = json.loads((tmp_path / "evidence" / "bundle.json").read_text(encoding="utf-8"))

    assert summary["record"] == "2026-01-01/demo-record"
    assert receipt["record_id"] == "2026-01-01/demo-record"
    assert receipt["run"]["run_id"] == "run12345678"
    assert [gate["decision"] for gate in receipt["gates"]] == ["rejected"]
    assert receipt["gates"][0]["target_node"] == "requirement"
    assert receipt["usage"] == {"tokens_in": 12, "tokens_out": 34, "budget": 1000}
    assert receipt["command"]["argv"] == ["python", "-c", "pass"]
    assert receipt["command"]["cwd"] == "backend"
    assert receipt["reproducible"]["command"] == "cd backend && python -c pass"
    assert receipt["root_sha256"] == record.root_hash(receipt["files"])
    assert len(receipt["files"]) == 2
    assert len(bundle["files"]) == 3
    assert bundle["root_sha256"] == record.root_hash(bundle["files"])
    assert index["records"][0]["dir"] == "2026-01-01/demo-record"

    readme = (record_dir / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("结论：通过")
    assert "复跑：cd backend && python -c pass" in readme

    assert check.check_record(tmp_path, record_dir, "2026-01-01/demo-record") == []
    assert check.check_top_index(
        tmp_path / "evidence", [("2026-01-01/demo-record", record_dir)],
    ) == []


def test_pending_conclusion_is_red(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    check = load_tool("evidence_check")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(b"diff --git a/x b/x\n")
    record.record_from_snapshot(
        tmp_path, tmp_path / "evidence", tmp_path / "runs", snapshot(),
        make_options(record, patch, conclusion="待填写"),
    )
    record_dir = tmp_path / "evidence" / "2026-01-01" / "demo-record"
    failures = check.check_record(tmp_path, record_dir, "2026-01-01/demo-record")
    assert len(failures) == 1 and failures[0].code == 4 and failures[0].gate == 1


def test_record_refuses_to_overwrite(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(b"diff --git a/x b/x\n")
    record.record_from_snapshot(
        tmp_path, tmp_path / "evidence", tmp_path / "runs", snapshot(),
        make_options(record, patch),
    )
    try:
        record.record_from_snapshot(
            tmp_path, tmp_path / "evidence", tmp_path / "runs", snapshot(),
            make_options(record, patch),
        )
    except record.RecordError as exc:
        assert "只追加" in str(exc)
    else:  # pragma: no cover - 走到这里说明覆盖保护失效
        raise AssertionError("重复记录必须被拒绝")


def test_command_with_cd_prefix_is_normalized(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(b"diff --git a/x b/x\n")
    options = make_options(record, patch, command="cd backend && python -c pass")
    record.record_from_snapshot(
        tmp_path, tmp_path / "evidence", tmp_path / "runs", snapshot(), options,
    )
    receipt = json.loads(
        (tmp_path / "evidence" / "2026-01-01" / "demo-record" / "receipt.json")
        .read_text(encoding="utf-8")
    )
    assert receipt["command"]["argv"] == ["python", "-c", "pass"]
    assert receipt["command"]["cwd"] == "backend"
    assert receipt["reproducible"]["command"] == "cd backend && python -c pass"


def test_no_run_record_omits_run_and_still_validates(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    check = load_tool("evidence_check")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(b"diff --git a/x b/x\n--- a/x\n+++ b/x\n")

    record.record_from_snapshot(
        tmp_path, tmp_path / "evidence", tmp_path / "runs", {},
        make_options(record, patch, conclusion="通过", no_run=True),
    )

    record_dir = tmp_path / "evidence" / "2026-01-01" / "demo-record"
    receipt = json.loads((record_dir / "receipt.json").read_text(encoding="utf-8"))
    assert "run" not in receipt
    readme = (record_dir / "README.md").read_text(encoding="utf-8")
    assert "运行：无" in readme
    assert check.check_record(tmp_path, record_dir, "2026-01-01/demo-record") == []


def test_details_normalize_crlf_and_fall_back_after_conclusion(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    details = tmp_path / "details.md"
    details.write_bytes(b"| a | b |\r\n")
    text = "结论：通过\n复跑：x\n\n# t\n"
    assert record.read_details(details) == "| a | b |"
    assert record.merge_details(text, record.read_details(details)) == (
        "结论：通过\n复跑：x\n\n| a | b |\n\n# t\n"
    )


def test_parse_ac_rejects_bad_status() -> None:
    record = load_tool("evidence_record")
    assert record.parse_ac(["AC-01=passed"]) == [
        {"id": "AC-01", "status": "passed", "evidence": ""}
    ]
    try:
        record.parse_ac(["AC-01=maybe"])
    except record.RecordError as exc:
        assert "status" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("非法 AC 状态必须被拒绝")


def git(tmp_path: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(tmp_path), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return proc.stdout.strip()


def test_main_writes_record_from_snapshot_file(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    (tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(tmp_path, "add", "seed.txt")
    git(tmp_path, "commit", "-q", "-m", "init")
    commit = git(tmp_path, "rev-parse", "--short", "HEAD")

    snapshot_path = tmp_path / "run.json"
    snapshot_path.write_text(json.dumps(snapshot()), encoding="utf-8")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(b"diff --git a/x b/x\n")
    code = record.main([
        "--root", str(tmp_path),
        "--snapshot", str(snapshot_path),
        "--topic", "demo-record",
        "--date", "2026-01-01",
        "--command", "python -c pass",
        "--conclusion", "通过",
        "--patch", str(patch),
        "--exit-code", "0",
    ])
    assert code == 0
    receipt = json.loads(
        (tmp_path / "evidence" / "2026-01-01" / "demo-record" / "receipt.json")
        .read_text(encoding="utf-8")
    )
    assert receipt["result"]["exit_code"] == 0
    assert receipt["git"]["commit"] == commit
    assert receipt["git"]["dirty"] is True


def test_details_are_embedded_in_readme_and_covered_by_sha(tmp_path: Path) -> None:
    record = load_tool("evidence_record")
    check = load_tool("evidence_check")
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    (tmp_path / "seed.txt").write_bytes(b"seed\n")
    git(tmp_path, "add", "seed.txt")
    git(tmp_path, "commit", "-q", "-m", "init")

    (tmp_path / "seed.txt").write_bytes(b"seed\nchanged\n")
    diff = subprocess.run(
        ["git", "-C", str(tmp_path), "diff", "--no-color"],
        capture_output=True, check=True,
    ).stdout.replace(b"\r\n", b"\n")
    patch = tmp_path / "changes.patch"
    patch.write_bytes(diff)

    snapshot_path = tmp_path / "run.json"
    snapshot_path.write_text(json.dumps(snapshot()), encoding="utf-8")
    details = tmp_path / "switch-matrix.md"
    details.write_bytes("| 开关 | 状态 |\n| --- | --- |\n| FEATURE_X | 开启 |\n".encode())

    code = record.main([
        "--root", str(tmp_path),
        "--snapshot", str(snapshot_path),
        "--topic", "demo-details",
        "--date", "2026-01-01",
        "--command", "python -c pass",
        "--conclusion", "通过",
        "--patch", str(patch),
        "--details", str(details),
    ])
    assert code == 0

    record_dir = tmp_path / "evidence" / "2026-01-01" / "demo-details"
    readme_bytes = (record_dir / "README.md").read_bytes()
    readme = readme_bytes.decode("utf-8")
    assert "| FEATURE_X | 开启 |" in readme
    assert readme.index("| FEATURE_X | 开启 |") < readme.index("## 谁读它")

    receipt = json.loads((record_dir / "receipt.json").read_text(encoding="utf-8"))
    readme_entry = next(item for item in receipt["files"] if item["path"] == "README.md")
    assert readme_entry["sha256"] == record.sha256_bytes(readme_bytes)
    assert readme_entry["bytes"] == len(readme_bytes)

    assert check.main(["--root", str(tmp_path), "--record", str(record_dir), "--all"]) == 0
