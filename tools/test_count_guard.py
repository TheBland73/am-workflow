#!/usr/bin/env python3
"""用例计数守卫：防止用「删测试」或「悄悄加测试」换绿。

用法：
    python tools/test_count_guard.py                 # 收集用例并与基线严格比较
    python tools/test_count_guard.py --update        # 把当前数量写成新基线
    python tools/test_count_guard.py --allow-growth  # 允许用例数高于基线（CI 不传）

基线文件 specs/test-baseline.txt 只存一个整数。--collect-only 不执行用例，
通常几秒内完成。基线是双向锚：少了说明有人删测，多了说明有人加测却没落基线。

退出码：
    0  用例数等于基线；或高于基线且带了 --allow-growth；或 --update 已写入
    1  用例数与基线不一致 / 收集失败 / 基线文件缺失或损坏
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BASELINE = ROOT / "specs" / "test-baseline.txt"

# pytest -q 的收尾行形如：
#   881 tests collected in 2.55s
#   1 test collected in 0.12s
COLLECTED_RE = re.compile(r"(\d+)\s+tests?\s+collected", re.IGNORECASE)

# 逐条用例行形如：
#   tests/test_api.py::test_health
#   tests/test_params.py::test_merge[case-1]
COLLECT_LINE_RE = re.compile(r"^(?P<file>[^\s:]+\.py)::(?P<test>\S.*)$")


def count_by_file(output: str) -> Counter[str]:
    """从 --collect-only 输出里数出每个测试文件的用例数。"""
    counts: Counter[str] = Counter()
    for raw in output.splitlines():
        match = COLLECT_LINE_RE.match(raw.strip())
        if match:
            counts[match.group("file")] += 1
    return counts


def collect_tests() -> tuple[int, Counter[str], str]:
    """返回 (用例数, 按文件分布, 完整输出)；收集失败时抛 RuntimeError。"""
    cmd = [sys.executable, "-X", "utf8", "-m", "pytest", "--collect-only", "-q"]
    proc = subprocess.run(
        cmd,
        check=False,
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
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
        return int(matches[-1]), count_by_file(output), output

    # 兜底：某些版本在 -q 下只留一行「881 tests collected」，或输出被截断。
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if stripped.isdigit():
            return int(stripped), count_by_file(output), output
    if proc.returncode == 5:
        return 0, Counter(), output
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


def print_breakdown(counts: Counter[str], stream: TextIO) -> None:
    """打印当前各文件用例数。没有 per-file 基线，只能给分布、判不了「哪几条是新增」。"""
    if not counts:
        print("[tests] （未能从 pytest 输出解析出按文件的用例分布）", file=stream)
        return
    print(
        "[tests] 当前各文件用例数（没有 per-file 基线，判不出哪几条是新增；按数量倒序）：",
        file=stream,
    )
    for name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"[tests]   {name}  {count}", file=stream)
    print(
        "[tests] 对照 `git diff --name-only -- backend/tests` 可看出哪些文件是你这批动的。",
        file=stream,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="pytest 用例计数守卫（用例数两个方向都不许漂移）",
        epilog=(
            "退出码：0 = 与基线一致（或 --allow-growth 放行增长）；"
            "1 = 与基线不一致或收集失败。"
        ),
    )
    parser.add_argument(
        "--update", action="store_true", help="用当前用例数重写 specs/test-baseline.txt"
    )
    parser.add_argument(
        "--allow-growth",
        action="store_true",
        help="允许用例数高于基线（批量新增用例的分支用；CI 不传这个开关）",
    )
    args = parser.parse_args()

    try:
        current, counts, _ = collect_tests()
    except RuntimeError as exc:
        print(f"[tests] 收集失败：{exc}", file=sys.stderr)
        return 1

    print(f"[tests] 当前收集到 {current} 个用例。")

    if args.update:
        try:
            previous: int | None = read_baseline()
        except RuntimeError:
            previous = None
        if previous is None:
            write_baseline(current)
            print("[tests] 原基线缺失或不可读，已直接写入。")
            return 0
        delta = current - previous
        if delta == 0:
            print(f"[tests] 基线 {previous} → {current}（无变化）。")
        else:
            print(f"[tests] 基线 {previous} → {current}（{delta:+d}）。")
            if delta < 0:
                print(
                    "[tests] 注意：这次是下调基线。若确实是有意删测，"
                    "请在同一个提交里写清原因。"
                )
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
            f"[tests] 失败：比基线少了 {baseline - current} 个用例"
            f"（基线 {baseline} → 当前 {current}）。\n"
            f"[tests] 风险：删除测试可以快速让 CI 变绿，但覆盖会悄悄退化；\n"
            f"[tests]       如果确实是有意删测，请在同一个提交里说明原因并运行 --update。",
            file=sys.stderr,
        )
        print_breakdown(counts, sys.stderr)
        return 1

    if current > baseline:
        if args.allow_growth:
            print(
                f"[tests] 通过（--allow-growth）：比基线多 {current - baseline} 个用例"
                f"（基线 {baseline} → 当前 {current}）；合入前请用 --update 抬高基线。"
            )
            return 0
        print(
            f"[tests] 失败：比基线多了 {current - baseline} 个用例"
            f"（基线 {baseline} → 当前 {current}）。\n"
            f"[tests] 原因：基线是双向锚——少了说明有人删测，多了说明有人加测却没落基线；\n"
            f"[tests]       只拦一个方向时，新增用例永远进不了基线，下次删测就能拿它抵账。\n"
            f"[tests] 处理：确认这批新增是有意的，运行 --update 抬高基线；\n"
            f"[tests]       只是临时放行就加 --allow-growth（CI 不传这个开关）。",
            file=sys.stderr,
        )
        print_breakdown(counts, sys.stderr)
        return 1

    print("[tests] 通过：与基线一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
