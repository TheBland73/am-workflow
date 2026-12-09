"""变更包冻结锁：approved 才能冻结，冻结后改一字节即 stale。"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"
CHANGE = "CHG-9001-demo"


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "change_lock_under_test", TOOLS / "change_lock.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_package(root: Path, *, status: str = "approved", req_line: str = "| REQ-01 | 行为 | AC-01 |") -> Path:
    directory = root / "docs" / "changes" / CHANGE
    (root / "specs" / "acceptance").mkdir(parents=True, exist_ok=True)
    (root / "specs" / "acceptance" / "sdlc_v1.json").write_text("{}", encoding="utf-8")
    evidence = root / "evidence" / "2026-12-09" / "demo"
    evidence.mkdir(parents=True)
    receipt = evidence / "receipt.json"
    receipt.write_bytes(b'{"schema_version": 1}\n')
    receipt_sha = hashlib.sha256(receipt.read_bytes()).hexdigest()

    common = (
        "---\n"
        "id: CHG-9001\n"
        f"change_id: {CHANGE}\n"
        "doc_type: {kind}\n"
        f"status: {status}\n"
        "owner: tester\n"
        "created: 2026-12-09\n"
        "updated: 2026-12-09\n"
        "depends_on: []\n"
        "{extra}"
        "---\n"
        "# {kind}\n\n"
        "状态：现行 ｜ 校准基线：`b0125a2`\n\n"
    )
    bodies = {
        "proposal": "## 问题\n示例。\n\n## 目标\n示例。\n",
        "spec": (
            "## ADDED\n\n"
            "| 需求 | 说明 | AC |\n| --- | --- | --- |\n"
            f"{req_line}\n\n"
            "## MODIFIED\n无。\n\n## REMOVED\n无。\n"
        ),
        "tasks": "## 任务\n| task_id | scope |\n| --- | --- |\n| T1 | specs/ |\n",
        "test": "## 用例矩阵\n| AC | 命令 | 期望 |\n| --- | --- | --- |\n| AC-01 | pytest | 0 |\n",
        "evidence": "## 结论\n通过。\n\n## 复跑\npytest。\n",
    }
    extras = {
        "proposal": "",
        "spec": "spec_version: 1\nacceptance_ref: specs/acceptance/sdlc_v1.json\n",
        "tasks": "wave: 1\n",
        "test": "baseline_ref: specs/test-baseline.txt\n",
        "evidence": (
            "evidence_dir: evidence/2026-12-09/demo\n"
            f"receipt_sha256: {receipt_sha}\n"
            "signed_by: tools/evidence_record.py\n"
        ),
    }
    directory.mkdir(parents=True, exist_ok=True)
    for kind, body in bodies.items():
        text = common.format(kind=kind, extra=extras[kind]) + body
        (directory / f"{kind}.md").write_text(text, encoding="utf-8", newline="\n")
    return directory


def test_freeze_then_verify_and_tamper(tmp_path: Path) -> None:
    module = load_tool()
    directory = make_package(tmp_path)
    assert module.command_status(directory, tmp_path) == 0
    assert module.command_freeze(directory, tmp_path, "review: session S12", "tester") == 0
    assert (directory / "lock.json").is_file()
    assert module.command_verify(directory, tmp_path) == 0

    proposal = directory / "proposal.md"
    proposal.write_text(proposal.read_text(encoding="utf-8") + "\n加一行\n", encoding="utf-8")
    assert module.command_verify(directory, tmp_path) == 1


def test_freeze_requires_approved_status(tmp_path: Path) -> None:
    module = load_tool()
    directory = make_package(tmp_path, status="draft")
    assert module.command_freeze(directory, tmp_path, "ref", "tester") == 1
    assert not (directory / "lock.json").exists()


def test_requirement_without_ac_is_rejected(tmp_path: Path) -> None:
    module = load_tool()
    directory = make_package(tmp_path, req_line="| REQ-01 | 行为 | 缺映射 |")
    docs, problems = module.collect_package(directory, tmp_path)
    assert docs
    assert any("没有 AC 映射" in item for item in problems)
    assert module.command_freeze(directory, tmp_path, "ref", "tester") == 1
