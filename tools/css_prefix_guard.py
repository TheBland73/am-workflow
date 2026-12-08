#!/usr/bin/env python3
"""CSS 前缀守卫：新样式必须落在受控前缀里，避免全局命名继续发散。

扫描 frontend/src/**/*.css，抽出带命名空间的类选择器（如 .mc-btn__icon），
按 `__` 与 `-` 取第一段作为前缀：

    .mc-btn__icon   -> mc
    .gp-card-title  -> gp

只治理带 `-` / `__` 分隔符的类：`.mono`、`.k` 这类单词式工具类是全局
utility，没有组件归属，不在前缀体系内（也不参与统计）。

跳过：
    * 状态类 `.is-*`（is 前缀）——状态是横切的，不属于任何组件前缀；
    * `--x` 形式的 CSS 自定义属性（扫描器不会把它们当成类选择器）；
    * 第三方 `.ant-*`（antd）。

用法：
    python tools/css_prefix_guard.py            # 报告白名单外前缀，exit 0
    python tools/css_prefix_guard.py --strict   # 白名单外前缀 exit 1

退出码：
    0  报告模式 / --strict 下全部前缀都在白名单内
    1  --strict 下出现白名单外前缀
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS_ROOT = ROOT / "frontend" / "src"

# 已存在并允许继续使用的前缀。新增前缀要先确认归属，不要往这里随手加。
#   mc  mac 设计系统          gp  团队/分组页
#   gmn group monitor         gcs group canvas
#   gsb group sidebar         pc  plan canvas
#   rp  run page              an  analytics
#   st  settings              ml  meeting list
WHITELIST = frozenset({"mc", "gp", "gmn", "gcs", "gsb", "pc", "rp", "an", "st", "ml"})
# 状态类（is-active / is-open ...）横切所有组件，单独跳过。
STATE_PREFIX = "is"
# antd 自带样式前缀，第三方，不参与本仓库命名治理。
THIRD_PARTY_PREFIXES = frozenset({"ant"})

# 必须带 `-` 或 `__` 分隔符，才被视为组件命名空间类（工具类如 .mono 不算）。
CLASS_RE = re.compile(r"\.(-?[_a-zA-Z][-_a-zA-Z0-9]*(?:__|-)[-_a-zA-Z0-9]*)")
COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
STRING_RE = re.compile(r'"[^"]*"|\'[^\']*\'')
SPLIT_RE = re.compile(r"__|-")


def iter_class_names(css: str):
    """只从选择器前导里取类名，避开声明值里的 url(a.png)、0.5rem 等。"""
    text = COMMENT_RE.sub("", css)
    buf: list[str] = []
    for ch in text:
        if ch == "{":
            prelude = "".join(buf).strip()
            buf.clear()
            if prelude and not prelude.startswith("@"):
                yield from CLASS_RE.findall(STRING_RE.sub("", prelude))
        elif ch in "};":
            # `;` 结束声明/at 语句；`}` 结束块。两者都把缓冲区当噪声丢掉。
            buf.clear()
        else:
            buf.append(ch)


def prefix_of(class_name: str) -> str:
    return SPLIT_RE.split(class_name.lstrip("-"), maxsplit=1)[0]


def scan() -> tuple[int, int, dict[str, set[str]], dict[str, set[str]]]:
    """返回 (扫描文件数, 含类选择器文件数, 前缀->类名, 白名单外前缀->类名)。"""
    files = sorted(CSS_ROOT.rglob("*.css")) if CSS_ROOT.is_dir() else []
    prefixes: dict[str, set[str]] = {}
    files_with_classes = 0
    for path in files:
        try:
            css = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"[css] 读取失败：{path}：{exc}", file=sys.stderr)
            continue
        found = False
        for class_name in iter_class_names(css):
            found = True
            prefix = prefix_of(class_name)
            if not prefix or prefix in THIRD_PARTY_PREFIXES or prefix == STATE_PREFIX:
                continue
            prefixes.setdefault(prefix, set()).add(class_name)
        if found:
            files_with_classes += 1
    outside = {p: names for p, names in prefixes.items() if p not in WHITELIST}
    return len(files), files_with_classes, prefixes, outside


def examples(names: set[str], limit: int = 3) -> str:
    ordered = sorted(names)
    shown = ", ".join("." + name for name in ordered[:limit])
    if len(ordered) > limit:
        shown += f" 等 {len(ordered)} 个"
    return shown


def configure_root(root: Path) -> None:
    """把模块级 ROOT / CSS_ROOT 指向指定仓库根。"""
    global ROOT, CSS_ROOT  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()
    CSS_ROOT = ROOT / "frontend" / "src"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="CSS 类名前缀守卫（扫描 frontend/src/**/*.css）",
        epilog="退出码：0 = 通过 / 仅报告；1 = --strict 下发现白名单外前缀。",
    )
    parser.add_argument(
        "--strict", action="store_true", help="出现白名单外前缀时 exit 1"
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    total, with_classes, prefixes, outside = scan()
    if total == 0:
        print(f"[css] 失败：{CSS_ROOT} 下没有找到任何 .css 文件", file=sys.stderr)
        return 1
    print("[css] 扫描 frontend/src/**/*.css")
    print(f"[css] 文件：{total} 个（其中 {with_classes} 个含类选择器）")
    print(f"[css] 前缀集合（{len(prefixes)}）：{', '.join(sorted(prefixes))}")
    for prefix in sorted(prefixes):
        mark = "OK" if prefix in WHITELIST else "NEW"
        print(f"  [{mark:3}] {prefix:<5} {len(prefixes[prefix]):>4} 个类  "
              f"{examples(prefixes[prefix])}")

    if not outside:
        print("[css] 通过：所有前缀都在白名单内。")
        return 0

    print(f"[css] 白名单外前缀 {len(outside)} 个：")
    for prefix in sorted(outside):
        print(f"  [NEW] {prefix:<5} {examples(outside[prefix])}")
    if args.strict:
        print("[css] 失败（--strict）：请把新样式归入既有前缀，"
              "或在评审后显式扩充白名单。", file=sys.stderr)
        return 1
    print("[css] 报告模式：不拦截（加 --strict 才会失败）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
