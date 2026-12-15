"""Unit tests for v2 A1–A7 / B1–B5 rule-file validation and CLI (D-105 / D-106)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from se.cli import main as cli_main
from se.config import load_config
from se.contracts import RULE_FILE_KEYS, check_rules, validate_rule_file

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "templates" / "rules"


def _copy_v2_example(tmp_path: Path) -> Path:
    target = tmp_path / "proj"
    shutil.copytree(ROOT / "examples" / "rules" / "v2-selective", target)
    return target


def test_check_rules_is_noop_when_enabled_empty(tmp_path: Path) -> None:
    (tmp_path / "se.toml").write_text("[run]\nmax_concurrency = 2\n", encoding="utf-8")
    result = check_rules(tmp_path)
    assert result.ok is True
    assert result.checked == ()
    assert result.skipped == ()
    assert result.errors == ()


def test_check_rules_strict_vs_non_strict_missing_files(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "se.toml").write_text(
        '[rules]\nenabled = ["handoff"]\ndir = "docs"\nstrict = false\n', encoding="utf-8"
    )
    non_strict = check_rules(tmp_path)
    assert non_strict.ok is True
    assert non_strict.skipped == ("handoff",)

    (tmp_path / "se.toml").write_text(
        '[rules]\nenabled = ["handoff"]\ndir = "docs"\nstrict = true\n', encoding="utf-8"
    )
    strict = check_rules(tmp_path)
    assert strict.ok is False
    assert strict.errors[0].rule == "R0_MISSING"


def test_check_rules_rejects_unsafe_dir_and_deprecated_filenames(tmp_path: Path) -> None:
    (tmp_path / "se.toml").write_text(
        '[rules]\nenabled = ["constraints"]\ndir = "../outside"\n', encoding="utf-8"
    )
    escape = check_rules(tmp_path)
    assert escape.ok is False
    assert escape.errors[0].rule == "R0_PATH"

    (tmp_path / "se.toml").write_text(
        '[rules]\nenabled = ["constraints"]\ndir = "runs/r1/artifacts"\n', encoding="utf-8"
    )
    runs_dir = check_rules(tmp_path)
    assert runs_dir.ok is False
    assert runs_dir.errors[0].rule == "R0_PATH"

    proj = _copy_v2_example(tmp_path)
    (proj / "docs" / "require.md").write_text("deprecated\n", encoding="utf-8")
    collision = check_rules(proj)
    assert collision.ok is False
    assert any(err.rule == "R1_COLLISION" for err in collision.errors)


def test_validate_rule_file_enforces_exact_uppercase_filename(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    lower = docs / "constraints.md"
    lower.write_text("1. 禁止跳过门禁。\n", encoding="utf-8")

    # Even on Windows case-insensitive paths, passing CONSTRAINTS.md must catch
    # the lowercase filename on disk.
    res = validate_rule_file("constraints", docs / "CONSTRAINTS.md")
    assert res.ok is False
    assert res.errors[0].rule == "R1"


@pytest.mark.parametrize(
    ("key", "filename", "bad_content", "expected_rule"),
    [
        ("constraints", "CONSTRAINTS.md", "1. 尽量写测试。\n", "R3"),
        (
            "constraints",
            "CONSTRAINTS.md",
            "\n".join(f"{i}. 规则 {i}。" for i in range(1, 12)),
            "R2",
        ),
        (
            "decisions",
            "DECISIONS.md",
            "## D-001 决策\n- 决策：使用 Python。\n- 背景：需要。\n- 状态：accepted\n",
            "R3",
        ),
        (
            "context",
            "CONTEXT.md",
            "| 模块 | 路径 | 职责 |\n|---|---|---|\n| core | `src/` | ok |\n```python\nx = 1\n```\n",
            "R3",
        ),
        (
            "agents",
            "AGENTS.md",
            "\n".join(f"line {i} `cmd` [a](b.md)" for i in range(32)),
            "R2",
        ),
        (
            "tasks",
            "TASKS.md",
            "- [ ] 形成循环一 <!-- id: 1.1; deps: 1.2; scope: src/a.py; req: REQ-01; cp: cp-1 -->\n"
            "- [ ] 形成循环二 <!-- id: 1.2; deps: 1.1; scope: src/b.py; req: REQ-02; cp: cp-2 -->\n",
            "R4",
        ),
        (
            "test",
            "TEST.md",
            "### TC-01\nrequirement: REQ-01\npreconditions: ok\ninput: run\nexpected: exit 0\n"
            'deploy_cmd: <TBD>\nprobe_cmd: python -c "pass"\nread_only_for: coder\n',
            "R4",
        ),
        (
            "proposal",
            "PROPOSAL.md",
            "## Why\nneed\n## What Changes\nadd\n## Capabilities\ncap\n## Non-Goals\n无列表\n",
            "R3",
        ),
        (
            "prd",
            "PRD.md",
            "### REQ-01 缺异常与阈值\nSystem SHALL work GIVEN a WHEN b THEN c.\n",
            "R3",
        ),
        (
            "design",
            "DESIGN.md",
            "---\nchange_tier: T2\n---\n## 1. 变更分级与架构影响\nT2\n",
            "R3",
        ),
        (
            "evidence",
            "EVIDENCE.md",
            "---\nsigned_by: agent\n---\n## 命令与退出码\nexit_code: 0\n",
            "R2",
        ),
        (
            "evidence",
            "EVIDENCE.md",
            "---\nsigned_by: deterministic-e2e-verifier\n---\n"
            "## 命令与退出码\nexit_code: 0\n## 产物校验与指纹\nsha256: abc\n"
            "## 探针与可观察结果\n我改好了\n",
            "R4",
        ),
        (
            "handoff",
            "HANDOFF.md",
            "---\nupdated_at: not-a-date\nbranch: feat/x\n---\n"
            "## 压缩上下文\nx\n## 已定与未决项\ny\n## 下一步\nz\n",
            "R2",
        ),
    ],
)
def test_rule_validators_reject_invalid_documents(
    tmp_path: Path, key: str, filename: str, bad_content: str, expected_rule: str
) -> None:
    target = tmp_path / filename
    target.write_text(bad_content, encoding="utf-8")

    result = validate_rule_file(key, target)
    assert result.ok is False
    assert any(err.rule == expected_rule for err in result.errors), result.errors


def test_fractal_agents_rejects_broken_ref_and_oversized_subdir(tmp_path: Path) -> None:
    proj = _copy_v2_example(tmp_path)
    (proj / "docs" / "refs" / "workflow.md").unlink()
    res = check_rules(proj)
    assert res.ok is False
    assert any(err.rule == "R3" and "workflow.md" in err.path for err in res.errors)

    proj2 = _copy_v2_example(tmp_path / "b")
    (proj2 / "src" / "AGENTS.md").write_text(
        "\n".join(f"rule {i}" for i in range(42)), encoding="utf-8"
    )
    res2 = check_rules(proj2)
    assert res2.ok is False
    assert any(err.rule == "R2" and "40" in err.message for err in res2.errors)


def test_cli_check_rules_json_on_examples(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code_ok = cli_main(
        ["check-rules", "--root", str(ROOT / "examples" / "rules" / "v2-selective"), "--json"]
    )
    assert code_ok == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert set(payload["checked"]) == set(RULE_FILE_KEYS)

    (tmp_path / "se.toml").write_text(
        '[rules]\nenabled = ["evidence"]\ndir = "docs"\nstrict = true\n', encoding="utf-8"
    )
    code_fail = cli_main(["check-rules", "--root", str(tmp_path), "--json"])
    assert code_fail == 1
    bad_payload = json.loads(capsys.readouterr().out)
    assert bad_payload["ok"] is False
    assert bad_payload["errors"][0]["rule"] == "R0_MISSING"


def test_templates_and_config_stay_aligned() -> None:
    assert len(RULE_FILE_KEYS) == 12
    assert (TEMPLATES / "REF.md").is_file()
    cfg = load_config(ROOT / "examples" / "rules" / "v2-selective" / "se.toml")
    assert set(cfg.rules.enabled) == set(RULE_FILE_KEYS)
