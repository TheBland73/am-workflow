"""文档守卫反例：坏引用与缺状态行必须红，修好后必须绿。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run_guard(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(TOOLS / "docs_check.py"),
            "--root",
            str(root),
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_bad_reference_and_missing_header_fail(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/main.py", "x = 1\ny = 2\n")
    write(tmp_path, "docs/x.md", "# X\n\n看 `backend/app/main.py:99999`。\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "行号越界" in proc.stdout
    assert "缺少状态行" in proc.stdout


def test_fixed_reference_passes(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/main.py", "x = 1\n")
    write(
        tmp_path,
        "docs/x.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# X\n\n看 `backend/app/main.py:1`。\n",
    )
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 0, proc.stdout


def test_anchor_symbol_must_appear_near_line(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/engine/foo.py", "def alpha():\n    return 1\n")
    write(
        tmp_path,
        "docs/x.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# X\n\n看 `backend/app/engine/foo.py:1~beta`。\n",
    )
    proc = run_guard(tmp_path, "--strict", "--anchor")
    assert proc.returncode == 1
    assert "锚点不符" in proc.stdout


def test_anchor_symbol_passes_and_other_dirs_are_ignored(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/engine/foo.py", "def alpha():\n    return 1\n")
    write(tmp_path, "backend/app/config.py", "VALUE = 1\n")
    write(
        tmp_path,
        "docs/x.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# X\n\n"
        "看 `backend/app/engine/foo.py:1~alpha` 与 `backend/app/config.py:1~missing`。\n",
    )
    proc = run_guard(tmp_path, "--strict", "--anchor")
    assert proc.returncode == 0, proc.stdout


def test_all_requires_at_least_one_reference(tmp_path: Path) -> None:
    write(tmp_path, "docs/empty.md", "状态：现行 ｜ 校准基线：e54055f\n\n# 空文档\n\n没有引用。\n")
    proc = run_guard(tmp_path, "--strict", "--all")
    assert proc.returncode == 1
    assert "无引用" in proc.stdout


def test_all_includes_specs_readme(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/main.py", "x = 1\n")
    write(
        tmp_path,
        "docs/x.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# X\n\n看 `backend/app/main.py:1`。\n",
    )
    write(
        tmp_path,
        "specs/README.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# specs\n\n看 `backend/app/main.py:1`。\n",
    )
    proc = run_guard(tmp_path, "--strict", "--all")
    assert proc.returncode == 0, proc.stdout
    assert "文档 2 份" in proc.stdout


def write_naming_fixture(root: Path, documented: str) -> None:
    write(
        root,
        "pyproject.toml",
        '[tool.amworkflow.structure]\n'
        'forbid_dir_names = ["common", "utils", "shared", "misc", "helpers"]\n',
    )
    write(
        root,
        "docs/refs/naming.md",
        "状态：现行 ｜ 校准基线：e54055f\n\n# 命名\n\n"
        f"```naming-dirs\n{documented}```\n",
    )


def test_cross_naming_reports_same_source(tmp_path: Path) -> None:
    write_naming_fixture(tmp_path, "common\nhelpers\nmisc\nshared\nutils\n")
    proc = run_guard(tmp_path, "--strict", "--cross", "naming")
    assert proc.returncode == 0, proc.stdout
    assert "黑名单同源 5/5" in proc.stdout


def test_cross_naming_detects_drift(tmp_path: Path) -> None:
    write_naming_fixture(tmp_path, "common\nhelpers\nmisc\nmisc2\nshared\nutils\n")
    proc = run_guard(tmp_path, "--strict", "--cross", "naming")
    assert proc.returncode == 1
    assert "黑名单不同源" in proc.stdout


HEADER = "状态：现行 ｜ 校准基线：e54055f\n"


def write_l1(root: Path, agents_lines: int, constraints_lines: int, context_lines: int) -> None:
    """造三个常驻文件；后两个会被扫描，必须带合法状态行。"""

    def lines(count: int, first: str) -> str:
        return first + "\n" * count

    write(root, "AGENTS.md", "\n" * agents_lines)
    write(root, "docs/CONSTRAINTS.md", lines(constraints_lines, HEADER.strip()))
    write(root, "docs/CONTEXT.md", lines(context_lines, HEADER.strip()))


def test_budget_rejects_oversized_l1_and_live_doc_count(tmp_path: Path) -> None:
    write_l1(tmp_path, agents_lines=81, constraints_lines=21, context_lines=41)
    for index in range(38):
        write(tmp_path, f"docs/refs/doc-{index:02d}.md", HEADER + "# X\n")
    proc = run_guard(tmp_path, "--strict", "--budget")
    assert proc.returncode == 1
    assert "AGENTS.md 81 行，上限 80" in proc.stdout
    assert "docs/CONSTRAINTS.md 21 行，上限 20" in proc.stdout
    assert "docs/CONTEXT.md 41 行，上限 40" in proc.stdout
    assert "活文档 41 篇，上限 40" in proc.stdout


def test_budget_passes_at_the_limit(tmp_path: Path) -> None:
    write_l1(tmp_path, agents_lines=80, constraints_lines=20, context_lines=40)
    proc = run_guard(tmp_path, "--strict", "--budget")
    assert proc.returncode == 0, proc.stdout
    assert "活文档 3 篇" in proc.stdout
