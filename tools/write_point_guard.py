#!/usr/bin/env python3
r"""写点守卫：`backend/app` 里只允许一处写字节（P0-2 / ADR-0008）。
`tools/drift_audit.py` 的 `direct_writes` 是**减法指标**（从 22 数到 0），它认的只是
`\.write_text\(` 与 `open(..., "w"`。这个守卫是**加法守卫**：把「会产生字节」的写法
全列出来，除了登记过的例外，出现一处就失败。两者互补——

* 指标防「又长回去」，靠数字；
* 守卫防「换个写法绕过去」（`.write_bytes(` / `Path.open("wb")` / `os.open(O_WRONLY)` /
  `shutil.copy2`），靠模式清单。

例外表是 `specs/write-points-allowlist.txt`，一行一个仓库相对路径加一句理由，
`#` 开头是注释。往里加一行等于给自己开一个洞，所以配套要求：路径必须存在于
`backend/app`，并且必须在本文件的 PASS 行里被重新列出来（加洞要看得见）。

用法：
    python tools/write_point_guard.py            # 报告，违规时 exit 1
    python tools/write_point_guard.py --strict   # 例外表里的路径不存在也算失败
    python tools/write_point_guard.py --list     # 只打印当前命中的行

退出码：
    0  没有违规（--strict 下例外路径也都存在）
    1  有违规 / 例外路径不存在（--strict）/ 例外表格式错
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOT = ROOT / "backend" / "app"
ALLOWLIST = ROOT / "specs" / "write-points-allowlist.txt"


@dataclass(frozen=True)
class Pattern:
    """一条写字节的写法。`note` 是给人看的「该改用哪个 API」。"""

    key: str
    regex: re.Pattern[str]
    note: str


# 模式清单：只加「真的会产生字节」的写法，读文件不要进来。
PATTERNS: tuple[Pattern, ...] = (
    Pattern("path-write-text", re.compile(r"\.write_text\("),
            "改用 writer.put_text(...)"),
    Pattern("path-write-bytes", re.compile(r"\.write_bytes\("),
            "改用 writer.put_bytes(...)"),
    Pattern("open-mode-w", re.compile(
        r"""\bopen\([^)\n]*,\s*["'](?:w|wb|a|ab|x|xb|w\+|wb\+|a\+|ab\+)["']"""),
        "改用 writer.put_text/put_bytes（要原子写就在这里加 API，不要就地开文件）"),
    # `Path.open("wb")` 只有一个参数，上面那条带逗号的模式抓不到——这正是「换个写法绕过去」。
    Pattern("path-open-mode", re.compile(
        r"""\.open\(\s*(?:mode\s*=\s*)?["'](?:w|wb|a|ab|x|xb|w\+|wb\+|a\+|ab\+)["']"""),
        "改用 writer.put_text/put_bytes"),
    Pattern("open-kw-mode", re.compile(r"""\bmode\s*=\s*["'](?:w|a|x|wb|ab|xb)["']"""),
        "改用 writer.put_text/put_bytes"),
    Pattern("os-open-write", re.compile(r"os\.open\([^)\n]*os\.O_(?:WRONLY|RDWR|CREAT|APPEND)"),
        "改用 writer.put_*；只想探可写性就在例外表登记并写明理由"),
    # 裸 fd 这条路也能写出字节：`os.write(fd, data)`。写者自己走的就是它，所以它在例外表里。
    Pattern("os-write-fd", re.compile(r"\bos\.write\("),
        "改用 writer.put_bytes(...)；裸 fd 只允许出现在 writer 里"),
    Pattern("shutil-file-copy", re.compile(r"shutil\.(?:copyfile|copy2|move)\("),
        "改用 writer.put_bytes(...)，复制也算写"),
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    key: str
    text: str
    note: str


def read_allowlist() -> dict[str, str]:
    """返回 {仓库相对路径: 理由}。格式错直接抛 SystemExit(1)。"""
    if not ALLOWLIST.exists():
        return {}
    table: dict[str, str] = {}
    for lineno, raw in enumerate(ALLOWLIST.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            print(f"[FAIL] {ALLOWLIST.name}:{lineno} 需要「路径 理由」，现在是 {line!r}",
                  file=sys.stderr)
            raise SystemExit(1)
        table[parts[0]] = parts[1]
    return table


def scan(allow: dict[str, str]) -> tuple[list[Finding], list[Finding], int]:
    """返回 (违规, 已登记的命中, 扫描文件数)。"""
    violations: list[Finding] = []
    allowed: list[Finding] = []
    scanned = 0
    for path in sorted(SCAN_ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        scanned += 1
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            code = line.split("#", 1)[0]
            for pattern in PATTERNS:
                if not pattern.regex.search(code):
                    continue
                finding = Finding(rel, lineno, pattern.key, code.strip(), pattern.note)
                (allowed if rel in allow else violations).append(finding)
    return violations, allowed, scanned


def main() -> int:
    parser = argparse.ArgumentParser(description="写点守卫（P0-2 / ADR-0008）")
    parser.add_argument("--strict", action="store_true", help="例外路径不存在也算失败")
    parser.add_argument("--list", action="store_true", help="只列出命中行")
    args = parser.parse_args()

    allow = read_allowlist()
    violations, allowed, scanned = scan(allow)

    if args.list:
        for finding in violations + allowed:
            print(f"{finding.path}:{finding.line}: [{finding.key}] {finding.text}")
        print(f"\n扫描 {scanned} 个文件；违规 {len(violations)} 处、登记 {len(allowed)} 处")
        return 0

    print("== 写点守卫（backend/app 只允许一处写字节）==")
    print(f"模式 {len(PATTERNS)} 条，扫描 {scanned} 个文件，例外表 {len(allow)} 条")

    for finding in violations:
        print(f"[FAIL] {finding.path}:{finding.line}  [{finding.key}] {finding.text}")
        print(f"       → {finding.note}")

    for path, reason in sorted(allow.items()):
        hits = [f for f in allowed if f.path == path]
        mark = "存在" if (ROOT / path).exists() else "缺失"
        print(f"[EXC ] {path}（{mark}，命中 {len(hits)} 处）：{reason}")

    print(f"\n小结：{len(violations)} 项失败 / {len(allowed)} 处已登记")
    if violations:
        print("门禁未通过：出现了绕过 writer 的写字节路径（ADR-0008）。", file=sys.stderr)
        return 1
    if args.strict:
        missing = [p for p in allow if not (ROOT / p).exists()]
        if missing:
            print(f"门禁未通过（--strict）：例外表里的路径不存在：{missing}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
