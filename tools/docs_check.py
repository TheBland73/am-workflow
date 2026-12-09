"""文档引用校验：把 docs/ 里写下的 `路径:行号` 逐条落到真实文件上。

文档规范要求"论断必须带 `路径:行号`"（见 docs/README.md），但没人愿意手工核对几百条
引用。这个脚本做四件事：

1. 抽出每份文档里的引用，解析成仓库内的真实路径；
2. 文件不存在、行号超过文件总行数、路径解析不到、或裸文件名有歧义（仓库里同名多份、
   同一行上下文无法区分），算作问题；
3. `--anchor` 校验 `路径:行号~符号`：目标行 ±2 行内必须出现该符号，先只对
   `tools/` 与 `backend/app/engine/` 的引用生效（`~符号` 是可选语法）；
4. `--all` 把 `specs/README.md` 纳入扫描，并要求每篇文档至少 1 条可解析引用；
   `--cross naming` 断言 `docs/refs/naming.md` 的目录禁名与 `pyproject.toml` 同源；
5. `--budget` 断言常驻注入面行数（`AGENTS.md` ≤80、`CONSTRAINTS.md` ≤20、
   `CONTEXT.md` ≤40）与活文档篇数（≤40，ADR / 变更包 / refactor 方案不计）。

用法：
    python tools/docs_check.py                       # 只报告
    python tools/docs_check.py --strict              # 有问题就 exit 1
    python tools/docs_check.py --strict --all        # 扩面到 specs/README.md + 每篇必带引用
    python tools/docs_check.py --strict --anchor     # 校验符号锚点
    python tools/docs_check.py --strict --cross naming
    python tools/docs_check.py --index               # 索引覆盖断言（末行「未入索引 0 篇」）
    python tools/docs_check.py --strict --budget     # 常驻面行数与活文档篇数
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 引用形如 `backend/app/main.py:46`、`engine/runners.py:131-144`、`frontend/src/App.tsx:29`。
# 后缀限定成代码/配置文件，避免把 `README.md:x` 之类的散句误判成引用。
# 末尾可选的 `~symbol` 是语义锚点（`tools/docs_check.py:96~emit`），只在 `--anchor` 下校验。
_REF = re.compile(
    r"([A-Za-z0-9_./\-]+\.(?:py|ts|tsx|css|json|mjs|txt|yml|yaml))"
    r"(?::(\d+)(?:[-–](\d+))?)?"
    r"(?:~([A-Za-z_][A-Za-z0-9_.-]*))?"
)

# 符号锚点先只覆盖这两片：行号漂移最频繁，且符号边界清楚。
ANCHOR_SCOPE = ("tools/", "backend/app/engine/")

# `--budget` 的上限：L1 常驻注入面与活文档篇数，口径见
# `docs/refactor/plans/01-规范文档体系.md` §3.2–§3.3。只设上限，不随工作树降。
L1_LINE_BUDGETS = (
    ("AGENTS.md", 80),
    ("docs/CONSTRAINTS.md", 20),
    ("docs/CONTEXT.md", 40),
)
MAX_LIVE_DOCS = 40
# 活文档 = docs/**/*.md 去掉按生命周期只追加的层，再算上仓库根 AGENTS.md。
LIVE_DOC_SKIP = ("docs/adr/", "docs/changes/", "docs/refactor/", "docs/archive/")

# naming.md 里的目录禁名副本；`--cross naming` 用它和 pyproject 的 forbid_dir_names 对表。
_NAMING_DIRS = re.compile(r"```naming-dirs\n(.*?)```", re.DOTALL)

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


def iter_docs(include_specs: bool = False) -> list[Path]:
    docs = sorted(
        p for p in (ROOT / "docs").rglob("*.md")
        if not (set(p.parts) & SKIP_PARTS)
    )
    if include_specs:
        specs_readme = ROOT / "specs" / "README.md"
        if specs_readme.is_file():
            docs.append(specs_readme)
    return docs


def in_anchor_scope(path: Path) -> bool:
    """只有 tools/ 与 backend/app/engine/ 的引用校验符号锚点。"""
    return path.relative_to(ROOT).as_posix().startswith(ANCHOR_SCOPE)


def anchor_matches(path: Path, line: int, symbol: str) -> bool:
    """目标行 ±2 行内出现符号（`Class.method` 只看最后一段）即算命中。"""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    if line > len(lines):
        return False
    low = max(0, line - 3)          # 1-based line-2 对应下标 line-3
    high = min(len(lines), line + 2)  # 1-based line+2 对应下标 line+1（切片右开）
    needle = symbol.rsplit(".", 1)[-1]
    return any(needle in text for text in lines[low:high])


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


def scan(  # noqa: PLR0912 - 引用/歧义/越界/锚点四类判定共用同一遍扫描，拆开会重复解析
    path: Path, *, anchor: bool = False,
) -> tuple[list[str], int, int, int]:
    """返回（问题、可解析引用数、锚点命中数、锚点总数）。"""
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    problems: list[str] = check_header(path, lines) + check_markers(lines)
    seen: set[str] = set()
    checked = 0
    anchors_ok = 0
    anchors_seen = 0
    for index, raw_line in enumerate(text.splitlines()):
        # 消歧用的上下文：本行 + 前两行。文档里常见"上一行给目录，下一行只写文件名"。
        context = " ".join(lines[max(0, index - 2): index + 1])
        for match in _REF.finditer(raw_line):
            raw, start, end, symbol = match.group(1), match.group(2), match.group(3), match.group(4)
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
            if anchor and symbol and in_anchor_scope(target):
                anchors_seen += 1
                if line <= total and anchor_matches(target, line, symbol):
                    anchors_ok += 1
                elif line <= total:
                    short = symbol.rsplit(".", 1)[-1]
                    problems.append(f"锚点不符: {raw}:{line}~{symbol}（±2 行内未见 {short}）")
    return problems, checked, anchors_ok, anchors_seen


def configure_root(root: Path) -> None:
    """把模块级 ROOT 指向指定仓库根，并清空按文件名建的索引缓存。"""
    global ROOT  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()
    _BY_NAME.clear()


def iter_live_docs() -> list[Path]:
    """活文档 = docs/ 下除索引本身外的全部 Markdown + 仓库根 AGENTS.md。"""
    readme = ROOT / "docs" / "README.md"
    docs = [
        p for p in (ROOT / "docs").rglob("*.md")
        if p != readme and not (set(p.parts) & SKIP_PARTS)
    ]
    agents = ROOT / "AGENTS.md"
    if agents.is_file():
        docs.append(agents)
    return sorted(docs)


def check_index() -> tuple[list[str], str]:
    """docs/README.md 是唯一索引：每个活文档都要有一条链接，且索引 ≤120 行。"""
    readme = ROOT / "docs" / "README.md"
    if not readme.is_file():
        return ["docs/README.md 不存在"], "未入索引 0 篇"
    text = readme.read_text(encoding="utf-8", errors="replace")
    linked: set[Path] = set()
    for match in re.finditer(r"\]\(([^)\s]+?\.md)(?:#[^)]*)?\)", text):
        raw = match.group(1)
        if raw.startswith(("http://", "https://")):
            continue
        linked.add((readme.parent / raw).resolve())

    missing = [p for p in iter_live_docs() if p.resolve() not in linked]
    problems: list[str] = []
    lines = len(text.splitlines())
    if lines > 120:
        problems.append(f"索引有 {lines} 行，上限 120")
    if missing:
        names = "、".join(p.relative_to(ROOT).as_posix() for p in missing)
        problems.append(f"未入索引 {len(missing)} 篇：{names}")
    return problems, f"未入索引 {len(missing)} 篇"


def cross_naming() -> tuple[list[str], str]:
    """断言 naming.md 的目录禁名与 pyproject.toml 的 forbid_dir_names 同源。"""
    md = ROOT / "docs" / "refs" / "naming.md"
    pyproject = ROOT / "pyproject.toml"
    problems: list[str] = []

    documented: set[str] = set()
    if md.is_file():
        match = _NAMING_DIRS.search(md.read_text(encoding="utf-8", errors="replace"))
        if match:
            documented = {
                line.strip().lower() for line in match.group(1).splitlines() if line.strip()
            }
        else:
            problems.append("缺少 ```naming-dirs 代码块")
    else:
        problems.append("文件不存在")

    declared: set[str] = set()
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        declared = {
            str(name).lower()
            for name in data["tool"]["amworkflow"]["structure"]["forbid_dir_names"]
        }
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        problems.append(f"读取 pyproject.toml 失败：{exc}")

    if not declared:
        problems.append("pyproject.toml 未声明 forbid_dir_names")
    if problems:
        return problems, "黑名单不同源"

    if documented == declared:
        return [], f"黑名单同源 {len(declared & documented)}/{len(declared)}"

    extra = sorted(documented - declared)
    missing = sorted(declared - documented)
    detail = []
    if extra:
        detail.append(f"naming.md 多出 {extra}")
    if missing:
        detail.append(f"naming.md 缺少 {missing}")
    return [f"黑名单不同源：{'；'.join(detail)}"], "黑名单不同源"


def live_docs() -> list[Path]:
    """按规模口径数活文档：ADR / 变更包 / refactor 方案只追加，不计入 40 篇预算。"""
    docs = [
        p for p in iter_docs()
        if not p.relative_to(ROOT).as_posix().startswith(LIVE_DOC_SKIP)
    ]
    agents = ROOT / "AGENTS.md"
    if agents.is_file():
        docs.append(agents)
    return sorted(docs)


def check_budget() -> tuple[list[str], str]:
    """常驻注入面只减不增：三个 L1 文件按行数封顶，活文档按篇数封顶。"""
    problems: list[str] = []
    for rel, limit in L1_LINE_BUDGETS:
        path = ROOT / rel
        if not path.is_file():
            problems.append(f"{rel} 不存在")
            continue
        lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        if lines > limit:
            problems.append(f"{rel} {lines} 行，上限 {limit}")
    count = len(live_docs())
    if count > MAX_LIVE_DOCS:
        problems.append(f"活文档 {count} 篇，上限 {MAX_LIVE_DOCS}")
    return problems, f"活文档 {count} 篇（上限 {MAX_LIVE_DOCS}）"


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 docs/ 里的 路径:行号 引用")
    parser.add_argument("--strict", action="store_true", help="有问题时以退出码 1 结束")
    parser.add_argument(
        "--all", action="store_true",
        help="纳入 specs/README.md，并要求每篇文档至少 1 条可解析引用",
    )
    parser.add_argument(
        "--anchor", action="store_true",
        help="校验 path:line~symbol（先只覆盖 tools/ 与 backend/app/engine/）",
    )
    parser.add_argument(
        "--cross", choices=["naming"],
        help="跨文件同源断言（naming: naming.md 目录禁名 == pyproject.toml）",
    )
    parser.add_argument(
        "--index", action="store_true",
        help="断言 docs/README.md 覆盖全部活文档，且索引 ≤120 行",
    )
    parser.add_argument(
        "--budget", action="store_true",
        help="断言常驻注入面行数（80/20/40）与活文档篇数（≤40）",
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    docs = iter_docs(include_specs=args.all)
    if not docs:
        print("docs/ 下没有 Markdown")
        return 1 if args.strict else 0

    all_problems: list[tuple[str, str]] = []
    total_refs = 0
    anchors_ok = 0
    anchors_seen = 0
    for doc in docs:
        name = doc.relative_to(ROOT).as_posix()
        problems, checked, doc_anchors_ok, doc_anchors_seen = scan(doc, anchor=args.anchor)
        total_refs += checked
        anchors_ok += doc_anchors_ok
        anchors_seen += doc_anchors_seen
        if args.all and checked == 0:
            problems.append("无引用：每篇文档至少要有 1 条可解析引用")
        for item in problems:
            all_problems.append((name, item))

    if args.cross == "naming":
        cross_problems, cross_message = cross_naming()
        print(f"[cross] {cross_message}")
        for item in cross_problems:
            all_problems.append(("docs/refs/naming.md", item))

    index_summary = ""
    if args.index:
        index_problems, index_summary = check_index()
        for item in index_problems:
            all_problems.append(("docs/README.md", item))

    budget_summary = ""
    if args.budget:
        budget_problems, budget_summary = check_budget()
        for item in budget_problems:
            all_problems.append(("docs/budget", item))

    for name, item in all_problems:
        print(f"{name}: {item}")

    if args.anchor:
        print(f"锚点 {anchors_ok}/{anchors_seen} 通过")
    print(f"\n文档 {len(docs)} 份，可解析引用 {total_refs} 条，问题 {len(all_problems)} 条")
    if args.index:
        print(index_summary)
    if args.budget:
        print(budget_summary)

    if all_problems and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
