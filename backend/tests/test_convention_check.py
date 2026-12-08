"""convention_check 反例：坏写法必须 FAIL，修好后必须 PASS。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"


def load_convention_check():
    spec = importlib.util.spec_from_file_location(
        "convention_check_under_test", TOOLS / "convention_check.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 在 `from __future__ import annotations` 下会回查 sys.modules。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_g1_flags_commit_inside_session_scope(tmp_path: Path) -> None:
    write(
        tmp_path,
        "backend/app/foo.py",
        "from app.db.base import session_scope\n\n"
        "def touch():\n"
        "    with session_scope() as s:\n"
        "        s.commit()\n",
    )
    result = load_convention_check().g1_transactions(tmp_path)
    assert not result.ok
    assert any("commit()" in item for item in result.problems)


def test_g3_flags_naming_drift(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pyproject.toml",
        '[tool.amworkflow.structure]\n'
        'forbid_dir_names = ["common", "utils", "shared", "misc", "helpers"]\n',
    )
    write(
        tmp_path,
        "tools/structure_audit.py",
        'EXTRA_BANNED = frozenset({"tmp"})\n',
    )
    write(
        tmp_path,
        "docs/refs/naming.md",
        "```naming-forbidden\ncommon\n```\n\n```naming-dirs\ncommon\n```\n",
    )
    result = load_convention_check().g3_naming(tmp_path)
    assert not result.ok
    assert any("不同源" in item for item in result.problems)


def test_g6_flags_bad_commit_prefix(tmp_path: Path) -> None:
    message = write(tmp_path, "COMMIT_EDITMSG", "随手提交\n\n正文\n")
    result = load_convention_check().g6_commit(tmp_path, str(message))
    assert not result.ok
    assert any("提交首行" in item for item in result.problems)
