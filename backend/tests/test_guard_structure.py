"""结构守卫反例：文件名命中禁名表必须红，改名后必须绿。

样本写在 pytest 的 tmp_path 里，`--root` 让守卫把 tmp 当仓库根，不碰真实仓库。
"""
from __future__ import annotations

import importlib.util
import re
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
            str(TOOLS / "structure_audit.py"),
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


def test_forbidden_filename_fails(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/api/plans/common.py", "x = 1\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "forbidden-name" in proc.stdout
    assert "common.py" in proc.stdout


def test_renamed_file_passes(tmp_path: Path) -> None:
    write(tmp_path, "backend/app/api/plans/plan_payload.py", "x = 1\n")
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 0, proc.stdout


def load_structure_audit():
    spec = importlib.util.spec_from_file_location(
        "structure_audit_under_test", TOOLS / "structure_audit.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 在 `from __future__ import annotations` 下会回查 sys.modules，
    # 不先登记会拿到 None；登记名带后缀，避免与真实模块同名。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_naming_doc_matches_constant() -> None:
    """naming.md 的禁名代码块必须等于代码常量与 pyproject 覆盖口的并集。"""
    module = load_structure_audit()
    text = (REPO_ROOT / "docs" / "refs" / "naming.md").read_text(encoding="utf-8")
    match = re.search(r"```naming-forbidden\n(.*?)```", text, re.DOTALL)
    assert match is not None
    documented = {line.strip() for line in match.group(1).splitlines() if line.strip()}
    expected = set(module.EXTRA_BANNED)
    expected |= {name.lower() for name in module.load_thresholds()["forbid_dir_names"]}
    assert documented == expected


def write_big_file(root: Path) -> None:
    body = "\n".join(f"x{index} = {index}" for index in range(601)) + "\n"
    write(root, "backend/app/big.py", body)


def test_exception_reason_must_carry_measurement(tmp_path: Path) -> None:
    """续期只改日期、不重测：理由里没有「实测 601 行」必须红。"""
    write_big_file(tmp_path)
    write(
        tmp_path,
        "specs/structure-exceptions.txt",
        "backend/app/big.py | 700 | 历史欠账，续期未重测 | 2099-01-01\n",
    )
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "exception-stale-reason" in proc.stdout


def test_exception_slack_is_warned(tmp_path: Path) -> None:
    """上限比实际多出 5 行以上要报余量，但 WARN 不堵门。"""
    write_big_file(tmp_path)
    write(
        tmp_path,
        "specs/structure-exceptions.txt",
        "backend/app/big.py | 700 | 实测 601 行，等待拆分 | 2099-01-01\n",
    )
    proc = run_guard(tmp_path, "--strict")
    assert proc.returncode == 0, proc.stdout
    assert "exception-slack" in proc.stdout
