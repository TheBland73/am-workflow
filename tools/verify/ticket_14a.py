#!/usr/bin/env python3
"""#14a 验收：VCS 层（项目仓库、干净 worktree 重切、移除、diff）。

断言从 tools/verify/ticket_14.py 的验收里按层切出：干净重写（D-052）与
worktree 清理。当前 main 未实现 ``se.vcs`` 时以 AssertionError 报「未实现」，
不得是语法错误。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GIT = shutil.which("git")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_IMPORT_ERROR: Exception | None = None
try:
    from se.vcs import CliGit, GitAdapter
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    CliGit = None
    GitAdapter = None
    _IMPORT_ERROR = exc

assert CliGit is not None and GitAdapter is not None, (
    f"#14a 未实现：se.vcs.CliGit / GitAdapter 不可用："
    f"{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
assert GIT is not None, "找不到 git，无法验收 VCS 层"


def _git(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    assert GIT is not None
    return subprocess.run(
        [GIT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="se-verify-14a-"))
    # 固定 git 的全局/系统配置，避免本机 core.quotepath=false 掩盖 B5。
    empty_config = work / "gitconfig-empty"
    empty_config.write_text("", encoding="utf-8")
    os.environ["GIT_CONFIG_GLOBAL"] = str(empty_config)
    os.environ["GIT_CONFIG_SYSTEM"] = str(empty_config)

    project = work / "project"
    git = CliGit(project)
    git.ensure_repo()
    assert (project / ".git").exists(), f"项目仓库未初始化：{project}"
    branch = _git("symbolic-ref", "--short", "HEAD", cwd=project)
    assert branch.stdout.strip() == "main", branch.stdout

    first = work / "attempt-1"
    git.add_worktree(first)
    assert first.is_dir(), f"worktree 未创建：{first}"
    (first / "leak.txt").write_text("1", encoding="utf-8")
    git.remove_worktree(first)
    assert not first.exists(), f"失败的 worktree 未删除：{first}"

    second = work / "attempt-2"
    git.add_worktree(second)
    assert second.is_dir(), f"worktree 未创建：{second}"
    assert not (second / "leak.txt").exists(), (
        "worktree 不是从 main 干净重切：第二次尝试看到了第一次的 leak.txt（D-052）"
    )
    (second / "中文 文件.txt").write_text("x", encoding="utf-8")
    sub = second / "src"
    sub.mkdir()
    (sub / "app.py").write_text("print('ok')\n", encoding="utf-8")
    _git("add", "-A", cwd=second)
    names = git.diff_names(second)
    assert set(names) == {"中文 文件.txt", "src/app.py"}, (
        f"diff_names 未按 core.quotepath=false 返回仓库相对路径：{names!r}"
    )
    git.remove_worktree(second)
    assert not second.exists(), f"worktree 未删除：{second}"

    print("OK", work.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
