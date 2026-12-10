"""evidence_check 反例：合法记录必须 PASS，篡改/错结论/坏 patch 必须按闸报错。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def load_check():
    spec = importlib.util.spec_from_file_location(
        "evidence_check_under_test", TOOLS / "evidence_check.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 在 `from __future__ import annotations` 下会回查 sys.modules。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, data: dict) -> bytes:
    body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    path.write_bytes(body)
    return body


def make_record(
    root: Path,
    *,
    conclusion: str = "通过",
    exit_code: int = 0,
    expected: int = 0,
    rerun: str = "cd backend && python -c pass",
    patch: bytes = b"diff --git a/x b/x\n--- a/x\n+++ b/x\n",
    index_sha: str | None = None,
    index_entry: bool = True,
    coverage: str = "AC-01",
) -> tuple[Path, str, dict]:
    module = load_check()
    record = "2026-01-01/demo-record"
    record_dir = root / "evidence" / record
    record_dir.mkdir(parents=True)
    readme = f"结论：{conclusion}\n复跑：{rerun}\n覆盖 AC：{coverage}\n复核：2026-01-01\n"
    (record_dir / "README.md").write_text(readme, encoding="utf-8", newline="\n")
    patch_name = "demo-record-abcdef.patch"
    (record_dir / patch_name).write_bytes(patch)
    files = [
        {
            "path": "README.md", "role": "readme",
            "sha256": module.sha256_bytes(readme.encode("utf-8")),
            "bytes": len(readme.encode("utf-8")),
        },
        {
            "path": patch_name, "role": "patch",
            "sha256": module.sha256_bytes(patch), "bytes": len(patch),
        },
    ]
    receipt = {
        "schema_version": 1,
        "record_id": record,
        "created_at": "2026-01-01T00:00:00+08:00",
        "git": {"commit": "abcdef0", "dirty": False, "branch": "main"},
        "command": {"argv": ["python", "-c", "pass"], "cwd": "backend", "timeout_s": 60},
        "result": {"exit_code": exit_code, "duration_ms": 1},
        "run": {"run_id": "demo", "status": "finished", "error": None},
        "gates": [],
        "usage": {"tokens_in": 0, "tokens_out": 0, "budget": None},
        "ac": [{"id": "AC-01", "status": "passed", "evidence": "README.md"}],
        "reproducible": {"command": rerun, "expected_exit_code": expected, "network": "none"},
        "files": files,
        "root_sha256": module.root_hash(files),
    }
    receipt_bytes = write_json(record_dir / "receipt.json", receipt)
    bundle_files = [
        *files,
        {
            "path": "receipt.json", "role": "receipt",
            "sha256": module.sha256_bytes(receipt_bytes), "bytes": len(receipt_bytes),
        },
    ]
    bundle = {
        "record_id": record,
        "created_at": receipt["created_at"],
        "receipt_sha256": module.sha256_bytes(receipt_bytes),
        "root_sha256": module.root_hash(bundle_files),
        "files": bundle_files,
    }
    bundle_bytes = write_json(record_dir / "bundle.json", bundle)
    index = {
        "schema_version": 1,
        "updated_at": receipt["created_at"],
        "records": ([{
            "dir": record,
            "root_sha256": bundle["root_sha256"],
            "bundle_sha256": index_sha or module.sha256_bytes(bundle_bytes),
            "verified_at": receipt["created_at"],
        }] if index_entry else []),
    }
    write_json(root / "evidence" / "bundle.json", index)
    return record_dir, record, receipt


def test_valid_record_passes(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path)
    assert module.check_record(tmp_path, record_dir, record) == []


def test_tampered_file_is_reported(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path)
    readme = record_dir / "README.md"
    readme.write_bytes(readme.read_bytes() + b"x")
    failures = module.check_record(tmp_path, record_dir, record)
    assert any(item.code == 1 and "sha256" in item.detail for item in failures)


def test_conclusion_mismatch_is_reported(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path, exit_code=1, expected=0)
    failures = module.check_record(tmp_path, record_dir, record)
    assert any(item.gate == 1 and "结论=通过" in item.detail for item in failures)


def test_readme_coverage_must_match_receipt_ac(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path, coverage="AC-02")
    failures = module.check_record(tmp_path, record_dir, record)
    assert any(item.gate == 1 and "覆盖 AC" in item.detail for item in failures)


def test_readme_coverage_status_must_match_receipt(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path, coverage="AC-01(not_run)")
    failures = module.check_record(tmp_path, record_dir, record)
    assert any(item.gate == 1 and "AC-01" in item.detail for item in failures)


def test_missing_index_entry_is_code_4(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path, index_entry=False)
    failures = module.check_top_index(tmp_path / "evidence", [(record, record_dir)])
    assert any(item.code == 4 and "缺少条目" in item.detail for item in failures)


def test_index_sha_mismatch_is_code_1(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, _ = make_record(tmp_path, index_sha="0" * 64)
    failures = module.check_top_index(tmp_path / "evidence", [(record, record_dir)])
    assert any(item.code == 1 and "bundle_sha256" in item.detail for item in failures)


def test_self_test_catches_tamper() -> None:
    assert load_check().self_test() == 1


def test_crlf_patch_is_rejected_before_git(tmp_path: Path) -> None:
    module = load_check()
    record_dir, record, receipt = make_record(
        tmp_path, patch=b"diff --git a/x b/x\r\n--- a/x\r\n+++ b/x\r\n",
    )
    failures = module.check_patch(tmp_path, record_dir, receipt, record)
    assert failures and failures[0].code == 3
    assert "CRLF" in failures[0].detail


def git(tmp_path: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(tmp_path), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return proc.stdout.strip()


def test_patch_applies_on_pinned_commit(tmp_path: Path) -> None:
    module = load_check()
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    (tmp_path / "a.txt").write_text("one\n", encoding="utf-8")
    git(tmp_path, "add", "a.txt")
    git(tmp_path, "commit", "-q", "-m", "init")
    commit = git(tmp_path, "rev-parse", "--short", "HEAD")
    (tmp_path / "a.txt").write_text("two\n", encoding="utf-8")
    patch = subprocess.run(
        ["git", "-C", str(tmp_path), "diff", "--binary", "--no-color", "HEAD"],
        capture_output=True, check=True,
    ).stdout

    record_dir, record, receipt = make_record(tmp_path, patch=patch)
    receipt["git"]["commit"] = commit
    write_json(record_dir / "receipt.json", receipt)
    assert module.check_patch(tmp_path, record_dir, receipt, record) == []


def test_main_returns_content_exit_code(tmp_path: Path) -> None:
    module = load_check()
    record_dir, _, _ = make_record(tmp_path)
    assert module.main(["--root", str(tmp_path), "--record", str(record_dir)]) == 0
    readme = record_dir / "README.md"
    readme.write_bytes(readme.read_bytes() + b"x")
    assert module.main(["--root", str(tmp_path), "--record", str(record_dir)]) == 1
