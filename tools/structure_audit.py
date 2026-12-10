#!/usr/bin/env python3
"""结构审计：把「不混乱」变成可测量的数字。

用法：
    python tools/structure_audit.py            # 报告模式，永远 exit 0
    python tools/structure_audit.py --strict   # 门禁模式，超阈值 exit 1
    python tools/structure_audit.py --root DIR # 审计另一个仓库根（守卫自测用）

阈值来自 pyproject.toml 的 [tool.amworkflow.structure]，不要在代码里写死。
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git", ".venv", "node_modules", "__pycache__", "dist", ".pytest_cache",
    "_bak", "_archive",
    ".pytest-tmp", ".work", ".tmp", "pytest-of-PL-um", ".mypy_cache", ".ruff_cache",
}
# 命名检查比体量检查看得更远：`tools/`、`specs/` 和仓库根都在命名治理范围内。
SCOPE_ROOTS = ("backend", "frontend/src", "packages", "tools", "specs")
# 体量检查只看代码三个根，和改造前保持一致，避免一次动两个变量。
SIZE_ROOTS = ("backend/app", "frontend/src", "packages")
NAME_SKIP = {".git", ".venv", "node_modules", "__pycache__", "dist", "_bak", "_archive"}

# 在 pyproject.toml 的 forbid_dir_names 之外追加的禁名。
# 细则与理由见 docs/refs/naming.md；这里是运行时唯一真相。
EXTRA_BANNED = frozenset({
    "temp", "tmp", "new", "old", "old2", "final", "final2",
    "bak", "backup", "test1", "test2", "other", "misc2",
})

# 既有且合法的「共享层」文件：前端页面按域拆分后的既有结构，不属于 S3/S4 的后端
# 改名批次。新增文件不得再取这些名字；后续命名批次若要收敛，先删这里的对应行。
LEGACY_ALLOWED = {
    "frontend/src/pages/group/shared.ts": "组会详情页域内共享层",
    "frontend/src/pages/node-types/shared.ts": "节点类型页域内共享层",
    "frontend/src/pages/templates/shared.ts": "模板页域内共享层",
}

# 已跟踪但尚未改名的违规模块：显式列出，报 WARN 而不是 FAIL，保证门禁在改名批次
# 落地前仍然可合并。S3/S4 已清空；这张表只许缩短，不许新增。
PENDING_RENAMES = frozenset()


@dataclass
class Finding:
    level: str  # FAIL | WARN
    rule: str
    detail: str


def configure_root(root: Path) -> None:
    """把模块级 ROOT 指向指定仓库根；默认就是脚本所在仓库。"""
    global ROOT  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()


def load_thresholds() -> dict:
    cfg = ROOT / "pyproject.toml"
    default = {
        "max_top_level_dirs": 9,
        "max_file_lines": 600,
        "max_file_bytes": 200_000,
        "max_utils_lines": 200,
        "forbid_dir_names": ["common", "utils", "shared", "misc", "helpers"],
    }
    if not cfg.is_file():
        return default
    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    return {**default, **data.get("tool", {}).get("amworkflow", {}).get("structure", {})}


def walk(root: Path):
    """遍历 root 下的文件；只按 root 相对路径判跳过，祖先目录名不参与。"""
    if not root.is_dir():
        return
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        yield path


def count_lines(path: Path) -> int:
    try:
        with path.open("rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def tracked_paths() -> list[Path]:
    """命名检查的对象：git 跟踪的文件。

    用 `git ls-files` 而不是 `rglob`，是为了天然跳过 `.venv`、`node_modules` 和运行期
    产物；守卫自测会拿一个非 git 的 tmp 目录当根，这时退回文件系统遍历。
    """
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", "--", *SCOPE_ROOTS],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    if out.returncode == 0:
        return [ROOT / rel for rel in out.stdout.split("\0") if rel]
    return [
        path
        for base in SCOPE_ROOTS
        for path in walk(ROOT / base)
        if path.is_file()
    ]


def tracked_top_level() -> set[str]:
    """哪些顶层目录里有 git 跟踪的文件。

    少于 9 个顶层目录是给"人读代码时扫一眼目录名"定的，所以只该数**入库**的目录：
    `data/` `runs/` `logs/` 是运行期产物（.gitignore 里），本地跑过测试就会冒出来，
    把它们算进去会让这个指标随时间抖动。
    """
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--", "."],
        capture_output=True, text=True, check=False,
    )
    if out.returncode != 0:
        return set()
    return {line.split("/", 1)[0] for line in out.stdout.splitlines() if "/" in line}


def check_top_level(th: dict) -> list[Finding]:
    tracked = tracked_top_level()
    dirs = sorted(
        p.name for p in ROOT.iterdir()
        if p.is_dir() and p.name not in SKIP_DIRS and not p.name.startswith(".")
        and (not tracked or p.name in tracked)
    )
    limit = th["max_top_level_dirs"]
    names = ", ".join(dirs)
    if len(dirs) <= limit:
        return [Finding("PASS", "top-level", f"{len(dirs)} 个目录（上限 {limit}）：{names}")]
    return [Finding("FAIL", "top-level", f"{len(dirs)} 个目录 > 上限 {limit}：{names}")]


def load_exceptions() -> dict[str, dict]:
    """读 `specs/structure-exceptions.txt` 里的已知例外。

    格式（`#` 开头是注释，`|` 分隔）：
        路径 | 上限行数 | 理由 | 复核日期 YYYY-MM-DD

    为什么要有这个文件：`--strict` 一旦打开，任何一个暂时降不下来的文件都会把门堵死，
    于是门就会被关掉。显式的例外表让门可以一直开着，同时把"欠账"和"谁在什么时候复核"
    写在明面上——过期的例外直接算失败，不能靠遗忘混过去。
    """
    path = ROOT / "specs" / "structure-exceptions.txt"
    if not path.is_file():
        return {}
    out: dict[str, dict] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 4:
            continue
        rel, limit, reason, review_by = parts[0], parts[1], parts[2], parts[3]
        out[rel] = {"limit": int(limit), "reason": reason, "review_by": review_by}
    return out


def check_big_files(th: dict) -> list[Finding]:
    out: list[Finding] = []
    exceptions = load_exceptions()
    today = datetime.date.today().isoformat()
    for base in (ROOT / rel for rel in SIZE_ROOTS):
        for path in walk(base):
            if path.suffix not in {".py", ".ts", ".tsx", ".css", ".mjs"}:
                continue
            lines = count_lines(path)
            rel = path.relative_to(ROOT).as_posix()
            if path.stat().st_size > th["max_file_bytes"]:
                kb = path.stat().st_size // 1024
                out.append(Finding("WARN", "file-bytes", f"{rel}  {kb} KB"))
            if lines <= th["max_file_lines"]:
                continue
            exc = exceptions.get(rel)
            expired = False
            if exc is not None:
                try:
                    expired = datetime.date.fromisoformat(exc["review_by"]) < datetime.date.fromisoformat(today)
                except ValueError:
                    expired = True  # 日期写坏按过期处理，不允许靠格式混过去
            if exc is None:
                out.append(Finding("FAIL", "file-lines", f"{rel}  {lines} 行"))
            elif expired:
                detail = (
                    f"{rel}  {lines} 行，例外已于 {exc['review_by']} 过期"
                    f"（理由：{exc['reason']}）"
                )
                out.append(Finding("FAIL", "exception-expired", detail))
            elif lines > exc["limit"]:
                detail = (
                    f"{rel}  {lines} 行 > 例外上限 {exc['limit']}"
                    f"（理由：{exc['reason']}）"
                )
                out.append(Finding("FAIL", "exception-overflow", detail))
            else:
                detail = (
                    f"{rel}  {lines} 行（例外，上限 {exc['limit']}，"
                    f"{exc['review_by']} 前复核）"
                )
                out.append(Finding("WARN", "exception", detail))
                # 续期必须重写理由，且理由里的实测数必须与当前行数一致；
                # 否则「续期」可以只改日期、不重新测量。
                if f"实测 {lines} 行" not in exc["reason"]:
                    out.append(Finding(
                        "FAIL", "exception-stale-reason",
                        f"{rel}  理由未写「实测 {lines} 行」，续期前请重新测量并改写理由",
                    ))
                slack = exc["limit"] - lines
                if slack > 5:
                    out.append(Finding(
                        "WARN", "exception-slack",
                        f"{rel}  上限 {exc['limit']}，实际 {lines}，余量 {slack} 行"
                        f"（应收紧到实际行数 + 5 以内）",
                    ))
    flagged = any(f.level == "FAIL" for f in out)
    quiet = not any(f.rule in {"exception", "file-bytes"} for f in out)
    if not flagged and quiet:
        out.append(Finding("PASS", "file-lines", f"无文件超过 {th['max_file_lines']} 行"))
    return out


def is_repo_root() -> bool:
    """ROOT 是否正好是本仓库的 git 根；守卫自测的 tmp 目录不是。"""
    out = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=False,
    )
    if out.returncode != 0 or not out.stdout.strip():
        return False
    return Path(out.stdout.strip()).resolve() == ROOT.resolve()


def check_forbidden_names(th: dict) -> list[Finding]:
    """目录名与文件名都按禁名表判；命中即 FAIL，待改名清单里的旧路径降为 WARN。"""
    banned = {n.lower() for n in th["forbid_dir_names"]} | EXTRA_BANNED
    # 两张清单只描述「本仓库已跟踪的旧账」；对 tmp 根（守卫自测）一律按 FAIL 判。
    known = is_repo_root()
    fails: list[Finding] = []
    pending: list[Finding] = []
    for path in tracked_paths():
        parts_rel = path.relative_to(ROOT).parts
        if set(parts_rel) & NAME_SKIP:
            continue
        # 目录段直接比；文件名去前导下划线后比（`_helpers.py` 按 helpers 算）。
        segments = [seg.lower() for seg in parts_rel[:-1]]
        segments.append(path.stem.lower().strip("_"))
        word = next((seg for seg in segments if seg in banned), None)
        if word is None:
            continue
        rel = path.relative_to(ROOT).as_posix()
        if known and rel in PENDING_RENAMES:
            detail = f"{rel}（待改名，命中 {word}）"
            pending.append(Finding("WARN", "forbidden-name-pending", detail))
        elif known and rel in LEGACY_ALLOWED:
            detail = f"{rel}（既有共享层，命中 {word}：{LEGACY_ALLOWED[rel]}）"
            pending.append(Finding("WARN", "forbidden-name-legacy", detail))
        else:
            detail = f"{rel}（文件名或目录名命中 {word}）"
            fails.append(Finding("FAIL", "forbidden-name", detail))
    out = fails + pending
    if not out:
        detail = "无 common/utils/shared/misc/helpers 等零信息量命名"
        return [Finding("PASS", "forbidden-name", detail)]
    return out


def check_utils(th: dict) -> list[Finding]:
    """只做行数预算；命名命中的判定已经交给 `check_forbidden_names`（D1）。"""
    banned = {n.lower() for n in th["forbid_dir_names"]} | EXTRA_BANNED
    out: list[Finding] = []
    size_prefixes = tuple(f"{rel}/" for rel in SIZE_ROOTS)
    for path in tracked_paths():
        rel = path.relative_to(ROOT).as_posix()
        if path.suffix != ".py" or not rel.startswith(size_prefixes):
            continue
        stem = path.stem.lower()
        if "util" not in stem and "helper" not in stem:
            continue
        if stem.strip("_") in banned:
            continue  # 已经由 forbidden-name 判过，不重复报
        lines = count_lines(path)
        if lines > th["max_utils_lines"]:
            out.append(Finding("WARN", "utils-lines", f"{rel}  {lines} 行"))
    return out or [Finding("PASS", "utils-lines", "无膨胀的 util/helper 模块")]


def inventory() -> list[str]:
    def count(pattern: str, base: Path) -> int:
        return sum(1 for _ in walk(base) if _.is_file() and _.match(pattern))

    return [
        f"后端 py 文件      : {count('*.py', ROOT / 'backend' / 'app')}",
        f"后端测试文件      : {count('test_*.py', ROOT / 'backend' / 'tests')}",
        f"前端 tsx/ts 文件  : {count('*.ts*', ROOT / 'frontend' / 'src')}",
        f"docs markdown     : {count('*.md', ROOT / 'docs')}",
        f"新增 packages     : {count('*.py', ROOT / 'packages')}",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="AM-Workflow 结构审计")
    parser.add_argument("--strict", action="store_true", help="超阈值时以退出码 1 结束")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    th = load_thresholds()
    findings: list[Finding] = []
    for check in (check_top_level, check_big_files, check_forbidden_names, check_utils):
        findings.extend(check(th))

    print("== 结构审计 ==")
    for line in inventory():
        print("  " + line)
    print()

    fails = [f for f in findings if f.level == "FAIL"]
    warns = [f for f in findings if f.level == "WARN"]
    for f in fails + warns:
        print(f"[{f.level}] {f.rule:<15} {f.detail}")
    passes = [f for f in findings if f.level == "PASS"]
    for f in passes:
        print(f"[PASS] {f.rule:<15} {f.detail}")

    print(f"\n小结：{len(fails)} 项失败 / {len(warns)} 项警告 / {len(passes)} 项通过")
    if args.strict and fails:
        print("门禁未通过（--strict）。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
