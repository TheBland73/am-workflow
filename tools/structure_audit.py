#!/usr/bin/env python3
"""结构审计：把「不混乱」变成可测量的数字。

用法：
    python tools/structure_audit.py            # 报告模式，永远 exit 0
    python tools/structure_audit.py --strict   # 门禁模式，超阈值 exit 1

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
CODE_ROOTS = [ROOT / "backend" / "app", ROOT / "frontend" / "src", ROOT / "packages"]


@dataclass
class Finding:
    level: str  # FAIL | WARN
    rule: str
    detail: str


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
    if not root.is_dir():
        return
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def count_lines(path: Path) -> int:
    try:
        with path.open("rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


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
    if len(dirs) <= limit:
        return [Finding("PASS", "top-level", f"{len(dirs)} 个目录（上限 {limit}）：{', '.join(dirs)}")]
    return [Finding("FAIL", "top-level", f"{len(dirs)} 个目录 > 上限 {limit}：{', '.join(dirs)}")]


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
    for base in CODE_ROOTS:
        for path in walk(base):
            if path.suffix not in {".py", ".ts", ".tsx", ".css", ".mjs"}:
                continue
            lines = count_lines(path)
            rel = path.relative_to(ROOT).as_posix()
            if path.stat().st_size > th["max_file_bytes"]:
                out.append(Finding("WARN", "file-bytes", f"{rel}  {path.stat().st_size // 1024} KB"))
            if lines <= th["max_file_lines"]:
                continue
            exc = exceptions.get(rel)
            if exc is None:
                out.append(Finding("FAIL", "file-lines", f"{rel}  {lines} 行"))
            elif exc["review_by"] < today:
                out.append(
                    Finding(
                        "FAIL",
                        "exception-expired",
                        f"{rel}  {lines} 行，例外已于 {exc['review_by']} 过期（理由：{exc['reason']}）",
                    )
                )
            elif lines > exc["limit"]:
                out.append(
                    Finding(
                        "FAIL",
                        "exception-overflow",
                        f"{rel}  {lines} 行 > 例外上限 {exc['limit']}（理由：{exc['reason']}）",
                    )
                )
            else:
                out.append(
                    Finding(
                        "WARN",
                        "exception",
                        f"{rel}  {lines} 行（例外，上限 {exc['limit']}，{exc['review_by']} 前复核）",
                    )
                )
    if not any(f.level == "FAIL" for f in out):
        if not any(f.rule in {"exception", "file-bytes"} for f in out):
            out.append(Finding("PASS", "file-lines", f"无文件超过 {th['max_file_lines']} 行"))
    return out


def check_forbidden_dirs(th: dict) -> list[Finding]:
    names = set(th["forbid_dir_names"])
    hits = [
        p.relative_to(ROOT).as_posix()
        for base in [ROOT / "backend" / "app", ROOT / "frontend" / "src", ROOT / "packages"]
        for p in walk(base)
        if p.is_dir() and p.name.lower() in names
    ]
    if not hits:
        return [Finding("PASS", "forbidden-dirs", "无 common/utils/shared 之类垃圾桶目录")]
    return [Finding("WARN", "forbidden-dirs", "垃圾桶目录：" + ", ".join(hits))]


def check_utils(th: dict) -> list[Finding]:
    out = []
    for base in CODE_ROOTS:
        for path in walk(base):
            stem = path.stem.lower()
            if path.suffix == ".py" and ("util" in stem or "helper" in stem):
                lines = count_lines(path)
                if lines > th["max_utils_lines"]:
                    out.append(
                        Finding("WARN", "utils-lines", f"{path.relative_to(ROOT).as_posix()}  {lines} 行")
                    )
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
    args = parser.parse_args()

    th = load_thresholds()
    findings: list[Finding] = []
    for check in (check_top_level, check_big_files, check_forbidden_dirs, check_utils):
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
