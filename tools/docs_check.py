"""文档引用校验：把 docs/ 里写下的 `路径:行号` 逐条落到真实文件上。

文档规范要求"论断必须带 `路径:行号`"（见 docs/README.md），但没人愿意手工核对几百条
引用。这个脚本只做三件事：

1. 抽出每份文档里的引用，解析成仓库内的真实路径；
2. 文件不存在、行号超过文件总行数、路径解析不到、或裸文件名有歧义（仓库里同名多份、
   同一行上下文无法区分），算作问题；
3. 打印问题清单，`--strict` 时以非零退出码结束（CI 用）。

用法：
    python tools/docs_check.py            # 只报告
    python tools/docs_check.py --strict   # 有问题就 exit 1
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 引用形如 `backend/app/main.py:46`、`engine/runners.py:131-144`、`frontend/src/App.tsx:29`。
# 后缀限定成代码/配置文件，避免把 `README.md:x` 之类的散句误判成引用。
_REF = re.compile(
    r"([A-Za-z0-9_./\-]+\.(?:py|ts|tsx|css|json|mjs|txt|yml|yaml))"
    r"(?::(\d+)(?:[-–](\d+))?)?"
)

# 文档里为了短，经常只写后半段路径（`engine/runners.py:131`、`discussion.py:687`）。
# 这些前缀按顺序尝试，命中即算解析成功。
PREFIXES = (
    "",
    "backend/",
    "backend/app/",
    "backend/app/meeting/protocols/",
    "backend/app/meeting/",
    "backend/app/engine/",
    "backend/app/api/",
    "backend/tests/",
    "frontend/src/",
    "frontend/src/ui/mac/",
    "frontend/",
    "docs/",
    "tools/",
)

SKIP_PARTS = {
    "_bak", "_archive", ".git", ".venv", "site-packages", "node_modules",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build",
    ".work", "runs", "logs",
}

_BY_NAME: dict[str, list[Path]] = {}


def by_name(name: str) -> list[Path]:
    """按文件名兜底查找。同名多份时返回全部，交给行号判断谁对上。"""
    if not _BY_NAME:
        for candidate in ROOT.rglob("*"):
            if not candidate.is_file():
                continue
            if set(candidate.parts) & SKIP_PARTS:
                continue
            _BY_NAME.setdefault(candidate.name, []).append(candidate)
    return _BY_NAME.get(name, [])


def iter_docs() -> list[Path]:
    return sorted(
        p for p in (ROOT / "docs").rglob("*.md")
        if not (set(p.parts) & SKIP_PARTS)
    )


def ambiguous(raw: str, line: int | None, context: str) -> list[Path]:
    """裸文件名命中多份、且排序键最高分并列时，返回并列的候选（可能为空）。

    背景：`catalog.py` 曾在 `engine/node_types/` 与 `engine/roles/` 下各有一份，文档里
    只写 `catalog.py:138`，兜底逻辑会静默挑一个——被选中的那份恰好行号容得下，于是
    校验通过、指错的却是另一份。规则：同名必带父目录；这里只报不平局，平局就是真歧义。
    """
    if "/" in raw:
        return []
    matches = by_name(raw)
    if len(matches) < 2:
        return []

    def score(candidate: Path) -> tuple[bool, bool, int]:
        parts = candidate.relative_to(ROOT).as_posix().split("/")[:-1]
        depth = 0
        for index in range(len(parts)):
            if "/".join(parts[index:]) in context:
                depth = len(parts) - index
                break
        fits = line is not None and line <= line_count(candidate)
        return False, fits, depth

    ranked = sorted(matches, key=score, reverse=True)
    top = score(ranked[0])
    if score(ranked[1]) == top:
        return [p for p in ranked if score(p) == top]
    return []


def resolve(raw: str, line: int | None = None, context: str = "") -> Path | None:
    # 带目录的引用按前缀表直解；只有裸文件名（`store.py:166`）不猜目录，
    # 否则会被前缀表里的某个偶然同名文件接住，比不做检查更糟。
    prefixes = PREFIXES if "/" in raw else ("",)
    for prefix in prefixes:
        candidate = ROOT / f"{prefix}{raw}"
        if candidate.is_file():
            return candidate
    # 兜底：按文件名找。`__init__.py`、`store.py`、`runner.py` 这类重名文件在文档里
    # 只写文件名，靠"这句话里提到了哪个目录"来选：候选文件的父目录链越长地出现在
    # 上下文里，越可能是它。同分时再用行号是否越界来裁决。
    matches = by_name(raw.rsplit("/", 1)[-1])
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]

    def score(candidate: Path) -> tuple[bool, bool, int]:
        """排序键：目录前缀吻合 > 行号容得下 > 上下文里出现多长的父目录链。

        行号容不下（`api/gates.py` 只有 137 行却引到 `:343`）说明这份文件不可能是
        被引用的那个，哪怕它的目录在上下文里出现得更完整。
        """
        parent = candidate.parent.as_posix()
        dir_part = raw.rsplit("/", 1)[0] if "/" in raw else ""
        prefix_hit = bool(dir_part) and parent.endswith(dir_part)
        depth = 0
        parts = candidate.relative_to(ROOT).as_posix().split("/")[:-1]
        for index in range(len(parts)):
            if "/".join(parts[index:]) in context:
                depth = len(parts) - index
                break
        fits = line is not None and line <= line_count(candidate)
        return prefix_hit, fits, depth

    return sorted(matches, key=score, reverse=True)[0]


def line_count(path: Path) -> int:
    try:
        return len(path.read_bytes().splitlines())
    except OSError:
        return 0


_STATUS = re.compile(r"^状态：(现行|草稿|已废弃)\s*[｜|]\s*校准基线：`?[0-9a-f]{7,40}`?")


def check_header(path: Path, lines: list[str]) -> list[str]:
    """规范第 1 条：每份文档在第一个二级标题之前必须写明状态与校准基线。"""
    problem = "缺少状态行：应在首个 `## ` 之前写 `状态：现行 ｜ 校准基线：<短 sha>`"
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            break
        if _STATUS.match(stripped):
            return []
    return [problem]


def check_markers(lines: list[str]) -> list[str]:
    """兜住残留的合并冲突标记。

    这类标记一旦进主干，说明某次 rebase/merge 是盲提交的（`git rebase --continue`
    不看内容）。``<<<<<<<``/``>>>>>>>`` 单独出现即可判定；``=======`` 只有跟在
    ``<<<<<<<`` 之后才算，否则会误伤 Markdown 的 setext 一级标题下划线。
    """
    problems: list[str] = []
    opened = False
    for index, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("<<<<<<<"):
            opened = True
            problems.append(f"残留冲突标记（第 {index} 行）: {stripped[:24]}")
        elif opened and stripped and set(stripped) == {"="}:
            problems.append(f"残留冲突标记（第 {index} 行）: {stripped[:24]}")
        elif stripped.startswith(">>>>>>>"):
            opened = False
            problems.append(f"残留冲突标记（第 {index} 行）: {stripped[:24]}")
    return problems


def scan(path: Path) -> tuple[list[str], int]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    problems: list[str] = check_header(path, lines) + check_markers(lines)
    seen: set[str] = set()
    checked = 0
    for index, raw_line in enumerate(text.splitlines()):
        # 消歧用的上下文：本行 + 前两行。文档里常见"上一行给目录，下一行只写文件名"。
        context = " ".join(lines[max(0, index - 2): index + 1])
        for match in _REF.finditer(raw_line):
            raw, start, end = match.group(1), match.group(2), match.group(3)
            if raw.startswith(("http://", "https://")):
                continue
            line = int(start) if start else None
            target = resolve(raw, line, context)
            rivals = ambiguous(raw, line, raw_line) if start else []
            if rivals:
                label = f"{raw}:{start}"
                if label not in seen:
                    seen.add(label)
                    names = "、".join(p.relative_to(ROOT).as_posix() for p in rivals)
                    problems.append(f"裸文件名有歧义: {label}（同级候选：{names}）")
            if target is None:
                # 只对带行号的引用报"找不到文件"，纯文件名的散文提及不追究
                if start and raw not in seen:
                    seen.add(raw)
                    problems.append(f"解析不到: {raw}:{start}")
                continue
            checked += 1
            if line is None:
                continue
            total = line_count(target)
            if line > total and raw not in seen:
                seen.add(raw)
                problems.append(f"行号越界: {raw}:{line}（{target.name} 共 {total} 行）")
            if end and int(end) > total and raw not in seen:
                seen.add(raw)
                problems.append(f"区间越界: {raw}:{start}-{end}（{target.name} 共 {total} 行）")
    return problems, checked


def configure_root(root: Path) -> None:
    """把模块级 ROOT 指向指定仓库根，并清空按文件名建的索引缓存。"""
    global ROOT  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()
    _BY_NAME.clear()


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 docs/ 里的 路径:行号 引用")
    parser.add_argument("--strict", action="store_true", help="有问题时以退出码 1 结束")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    docs = iter_docs()
    if not docs:
        print("docs/ 下没有 Markdown")
        return 1 if args.strict else 0

    all_problems: list[tuple[str, str]] = []
    total_refs = 0
    for doc in docs:
        problems, checked = scan(doc)
        total_refs += checked
        for item in problems:
            all_problems.append((doc.relative_to(ROOT).as_posix(), item))

    for name, item in all_problems:
        print(f"{name}: {item}")

    print(f"\n文档 {len(docs)} 份，可解析引用 {total_refs} 条，问题 {len(all_problems)} 条")
    if all_problems and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
