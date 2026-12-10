#!/usr/bin/env python3
"""用例计数守卫：防止用「删测试」的方式换 CI 变绿。

用法：
    python tools/test_count_guard.py            # 收集用例并与基线比较
    python tools/test_count_guard.py --update   # 把当前数量写成新基线

基线文件 specs/test-baseline.txt 只存一个整数。--collect-only 不执行用例，
通常几秒内完成。

退出码：
    0  用例数 >= 基线（或 --update 已写入）
    1  用例数 < 基线 / 收集失败 / 基线文件缺失或损坏
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BASELINE = ROOT / "specs" / "test-baseline.txt"

# pytest -q 的收尾行形如：
#   881 tests collected in 2.55s
#   1 test collected in 0.12s
COLLECTED_RE = re.compile(r"(\d+)\s+tests?\s+collected", re.IGNORECASE)


def collect_tests() -> tuple[int, str]:
    """返回 (用例数, 完整输出)；收集失败时抛 RuntimeError。"""
    cmd = [sys.executable, "-X", "utf8", "-m", "pytest", "--collect-only", "-q"]
    proc = subprocess.run(
        cmd,
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = (proc.stdout or "") + (proc.stderr or "")

    # pytest: 0 = 正常；5 = 一个用例都没收集到；其余（含 2）都算收集失败。
    if proc.returncode not in (0, 5):
        raise RuntimeError(
            f"pytest --collect-only 退出码 {proc.returncode}\n"
            f"{output[-4000:]}"
        )

    matches = COLLECTED_RE.findall(output)
    if matches:
        return int(matches[-1]), output

    # 兜底：某些版本在 -q 下只留一行「881 tests collected」，或输出被截断。
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if stripped.isdigit():
            return int(stripped), output
    if proc.returncode == 5:
        return 0, output
    raise RuntimeError(f"无法从 pytest 输出中解析用例数\n{output[-4000:]}")


def read_baseline() -> int:
    if not BASELINE.is_file():
        raise RuntimeError(
            f"基线文件不存在：{BASELINE.relative_to(ROOT).as_posix()}；"
            f"先运行 --update"
        )
    text = BASELINE.read_text(encoding="utf-8").strip()
    if not text.isdigit():
        raise RuntimeError(
            f"基线文件内容不是整数：{BASELINE.relative_to(ROOT).as_posix()}"
        )
    return int(text)


def write_baseline(count: int) -> None:
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    with BASELINE.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{count}\n")
    print(f"[tests] 已更新基线：{BASELINE.relative_to(ROOT).as_posix()} = {count}")


def configure_root(root: Path) -> None:
    """把模块级 ROOT / BACKEND / BASELINE 指向指定仓库根。"""
    global ROOT, BACKEND, BASELINE  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()
    BACKEND = ROOT / "backend"
    BASELINE = ROOT / "specs" / "test-baseline.txt"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="pytest 用例计数守卫（防止删测试换绿）",
        epilog="退出码：0 = 达标；1 = 少于基线或收集失败。",
    )
    parser.add_argument(
        "--update", action="store_true", help="用当前用例数重写 specs/test-baseline.txt"
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    try:
        current, _ = collect_tests()
    except RuntimeError as exc:
        print(f"[tests] 收集失败：{exc}", file=sys.stderr)
        return 1

    print(f"[tests] 当前收集到 {current} 个用例。")

    if args.update:
        write_baseline(current)
        return 0

    try:
        baseline = read_baseline()
    except RuntimeError as exc:
        print(f"[tests] {exc}", file=sys.stderr)
        return 1

    print(f"[tests] 基线 {baseline} 个用例。")
    if current < baseline:
        print(
            f"[tests] 失败：比基线少了 {baseline - current} 个用例。\n"
            f"[tests] 风险：删除测试可以快速让 CI 变绿，但覆盖会悄悄退化；\n"
            f"[tests]       如果确实是有意删测，请在同一个提交里说明原因并运行 --update。",
            file=sys.stderr,
        )
        return 1
    if current > baseline:
        print("[tests] 通过（用例数高于基线；可运行 --update 抬高基线）。")
    else:
        print("[tests] 通过：与基线一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
