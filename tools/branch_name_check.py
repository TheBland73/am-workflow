#!/usr/bin/env python3
"""分支命名检查：单斜杠、kebab-case、≤40 字符，禁用无意义片段。

口径的唯一真相是 `docs/refs/naming.md` 第 4 节；本脚本只做只读判定。
两个检查点共用：

* 本地 `.githooks/pre-commit` 传 `git symbolic-ref --short HEAD`；
* CI 在 `pull_request` 上传 `$GITHUB_HEAD_REF`。

`BANNED_SEGMENTS` 只检查前缀之后的部分，所以 `test/...` 这种合法前缀不会被自己的
前缀名误伤。

用法：
    python tools/branch_name_check.py <branch>

退出码：
    0  合规
    1  不合规 / 入参为空 / 超长
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import re
import sys

MAX_LENGTH = 40

# 与 docs/refs/naming.md 第 4 节逐字一致；改口径先改文档再改这里。
BRANCH = re.compile(
    r"^(main"
    r"|(feat|fix|chore|docs|refactor|test|perf|integ|safety)/[a-z0-9]+(-[a-z0-9]+){1,5}"
    r"|archive/[0-9]{2}-[a-z0-9]+(-[a-z0-9]+)*)$"
)
BANNED_SEGMENTS = {
    "test", "misc", "tmp", "temp", "new", "old", "bak",
    "backup", "changes", "wip", "final",
}


def descriptive_segments(branch: str) -> list[str]:
    """返回前缀之后的全部词段；`main` 这类无前缀分支返回空。"""
    if "/" not in branch:
        return []
    _, rest = branch.split("/", 1)
    return [segment for segment in re.split(r"[/\-]", rest) if segment]


def check(branch: str) -> list[str]:
    """返回问题清单；空列表表示合规。"""
    if not branch:
        return ["分支名为空（detached HEAD 请由调用方跳过检查）"]
    problems: list[str] = []
    if len(branch) > MAX_LENGTH:
        problems.append(f"长度 {len(branch)} > {MAX_LENGTH}")
    if not BRANCH.match(branch):
        problems.append(
            "不匹配命名正则：只允许单斜杠、kebab-case；前缀限 "
            "feat/fix/chore/docs/refactor/test/perf/integ/safety，或 archive/<两位数>-<描述>"
        )
    banned = sorted(set(descriptive_segments(branch)) & BANNED_SEGMENTS)
    if banned:
        problems.append(f"含禁用词段：{', '.join(banned)}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(
        description="分支命名检查（单斜杠、kebab-case、≤40 字符、禁段）",
        epilog="退出码：0 = 合规；1 = 不合规。",
    )
    parser.add_argument("branch", help="待检查的分支名，例如 refactor/s5-branch-terminology")
    args = parser.parse_args()

    problems = check(args.branch)
    if problems:
        print(f"[branch] 失败：{args.branch}")
        for problem in problems:
            print(f"[branch]   - {problem}")
        print("[branch] 口径见 docs/refs/naming.md 第 4 节。")
        return 1

    print(f"[branch] 通过：{args.branch}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
