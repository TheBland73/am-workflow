#!/usr/bin/env python3
r"""基准资产：实测序列 + 基线 + 容差，防止「功能没坏但慢了」的静默回退。

对应 `docs/refactor/plans/04-过程资产.md` A13 与 §3.12：

* `specs/benchmarks/<metric>.json` 手写指标定义与基线，`--measure` 只追加实测历史；
* 每次测量至少 3 个原始样本，`p50` / `p95` 由样本算出，不许手填；
* `--check` 取最近三次历史的 p50 中位数与基线比较，超出 `tolerance_pct` 退出 1；
* `--accept` 才允许抬基线，并记录当时的 commit 与日期。

用法（仓库根）：
    .\.venv\Scripts\python.exe tools/bench_check.py --check
    .\.venv\Scripts\python.exe tools/bench_check.py --measure --metric pytest_wall_ms
    .\.venv\Scripts\python.exe tools/bench_check.py --measure --accept
    .\.venv\Scripts\python.exe tools/bench_check.py --accept --metric e2e_demo_wall_ms

退出码：0 = 通过；1 = 超容差/数据缺失/样本不足；2 = 参数或指标文件缺失。
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import statistics
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH_REL = Path("specs/benchmarks")
DIRECTIONS = {"lower_is_better", "higher_is_better"}
MEASURES = {"wall_time", "artifact_size"}
MIN_SAMPLES = 3


def load_metrics(root: Path, metric: str | None = None) -> tuple[dict[str, dict], list[str]]:
    directory = root / BENCH_REL
    if not directory.is_dir():
        return {}, [f"基准目录不存在：{BENCH_REL.as_posix()}"]
    metrics: dict[str, dict] = {}
    problems: list[str] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"{path.name}：无法解析（{exc}）")
            continue
        name = data.get("metric")
        if not isinstance(name, str) or not name:
            problems.append(f"{path.name}：缺少 metric")
            continue
        if data.get("direction") not in DIRECTIONS:
            problems.append(f"{name}：direction 必须是 {sorted(DIRECTIONS)}")
        if data.get("measure") not in MEASURES:
            problems.append(f"{name}：measure 必须是 {sorted(MEASURES)}")
        metrics[name] = data
    if metric is not None:
        if metric not in metrics:
            return {}, [f"找不到指标：{metric}"]
        metrics = {metric: metrics[metric]}
    return metrics, problems


def percentile(samples: list[float], fraction: float) -> float:
    """nearest-rank 百分位：3 个样本时 p95 就是最大值，不做插值。"""
    ordered = sorted(samples)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def summarize(samples: list[float]) -> tuple[float, float]:
    return statistics.median(samples), percentile(samples, 0.95)


def resolve_cwd(root: Path, metric: dict) -> Path:
    raw = str(metric.get("cwd") or ".")
    path = Path(raw)
    return path if path.is_absolute() else (root / path)


def run_command(root: Path, metric: dict, command: object) -> float:
    cwd = resolve_cwd(root, metric)
    timeout = int(metric.get("timeout_s") or 1800)
    started = time.perf_counter()
    if isinstance(command, str) or metric.get("shell"):
        text = command if isinstance(command, str) else " ".join(str(part) for part in command)
        proc = subprocess.run(
            text, cwd=cwd, shell=True, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
    else:
        argv = [str(part) for part in command]
        # Windows 的 CreateProcess 按父进程 cwd 解析可执行文件，而 `cwd=` 只作用于子进程：
        # `..\.venv\Scripts\python.exe` 在 backend/ 下会被当成仓库外的路径。这里先按子进程
        # cwd 解析一遍，找到就换成绝对路径。
        executable = Path(argv[0])
        if not executable.is_absolute() and ("/" in argv[0] or "\\" in argv[0]):
            candidate = (cwd / executable).resolve()
            if candidate.is_file():
                argv[0] = str(candidate)
        proc = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
    elapsed = (time.perf_counter() - started) * 1000
    if proc.returncode != 0:
        tail = ((proc.stdout or "") + (proc.stderr or ""))[-1500:]
        raise RuntimeError(f"命令退出码 {proc.returncode}：{tail}")
    return elapsed


def measure_once(root: Path, metric: dict) -> float:
    if metric["measure"] == "artifact_size":
        command = metric.get("command")
        if command is None:
            raise RuntimeError("artifact_size 指标缺少 command")
        run_command(root, metric, command)
        pattern = root / resolve_cwd(root, metric) / str(metric.get("glob") or "")
        matches = [Path(item) for item in glob.glob(str(pattern))]
        files = [item for item in matches if item.is_file()]
        if not files:
            raise RuntimeError(f"glob 没有命中文件：{pattern}")
        return float(max(item.stat().st_size for item in files))
    steps = metric.get("steps")
    if steps:
        return sum(run_command(root, metric, step) for step in steps)
    command = metric.get("command")
    if command is None:
        raise RuntimeError("wall_time 指标缺少 command 或 steps")
    return run_command(root, metric, command)


def git_short_commit(root: Path) -> tuple[str, bool]:
    def call(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
        )
        return proc.stdout.strip()

    commit = call("rev-parse", "--short", "HEAD") or "unknown"
    dirty = bool(call("status", "--porcelain"))
    return commit, dirty


def write_metric(root: Path, metric: dict) -> None:
    path = root / BENCH_REL / f"{metric['metric']}.json"
    path.write_text(
        json.dumps(metric, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )


def measure(root: Path, metrics: dict[str, dict], samples_count: int) -> list[str]:
    problems: list[str] = []
    commit, dirty = git_short_commit(root)
    for name, metric in metrics.items():
        try:
            samples = [round(measure_once(root, metric), 1) for _ in range(samples_count)]
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            problems.append(f"{name}：测量失败（{exc}）")
            continue
        p50, p95 = summarize(samples)
        metric.setdefault("history", []).append({
            "commit": commit,
            "p50": round(p50, 1),
            "p95": round(p95, 1),
            "measured_at": date.today().isoformat(),
            "dirty": dirty,
            "samples": samples,
        })
        write_metric(root, metric)
        print(f"[bench] {name}：p50={p50:.1f} p95={p95:.1f}（samples={samples}）")
    return problems


def accept(root: Path, metrics: dict[str, dict]) -> list[str]:
    problems: list[str] = []
    for name, metric in metrics.items():
        history = metric.get("history") or []
        if not history:
            problems.append(f"{name}：没有历史样本，先跑 --measure")
            continue
        latest = history[-1]
        metric["baseline"] = {
            "p50": latest.get("p50"),
            "p95": latest.get("p95"),
            "commit": latest.get("commit"),
            "measured_at": latest.get("measured_at"),
        }
        write_metric(root, metric)
        print(f"[bench] {name}：基线抬到 p50={latest.get('p50')}")
    return problems


def check(metrics: dict[str, dict]) -> list[str]:
    problems: list[str] = []
    for name, metric in metrics.items():
        history = metric.get("history") or []
        if not history:
            problems.append(f"{name}：history 为空")
            continue
        latest = history[-1]
        samples = latest.get("samples") or []
        if len(samples) < MIN_SAMPLES:
            problems.append(f"{name}：最近一次只有 {len(samples)} 个样本（至少 {MIN_SAMPLES}）")
        baseline = metric.get("baseline") or {}
        base = baseline.get("p50")
        if not isinstance(base, (int, float)):
            problems.append(f"{name}：baseline.p50 为空，先跑 --measure --accept")
            continue
        recent = [
            item.get("p50") for item in history[-3:]
            if isinstance(item.get("p50"), (int, float))
        ]
        value = statistics.median(recent)
        tolerance = float(metric.get("tolerance_pct") or 0)
        if metric.get("direction") == "higher_is_better":
            floor = base * (1 - tolerance / 100)
            if value < floor:
                problems.append(f"{name}：{value:.1f} 低于基线下限 {floor:.1f}")
        else:
            ceiling = base * (1 + tolerance / 100)
            if value > ceiling:
                problems.append(f"{name}：{value:.1f} 超过基线上限 {ceiling:.1f}")
    return problems


def main(argv: list[str] | None = None) -> int:
    # 命令输出里可能带无法编码的字节（子进程按 errors="replace" 读成 U+FFFD）；
    # Windows 控制台默认 GBK，直接 print 会抛 UnicodeEncodeError，把真正的失败原因盖掉。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="基准资产校验与测量")
    parser.add_argument("--check", action="store_true", help="最近三次 p50 与基线比较")
    parser.add_argument("--measure", action="store_true", help="实测并追加 history")
    # 允许 `--measure --accept`：首次入库要同一条命令测完就抬基线。
    parser.add_argument("--accept", action="store_true", help="用最近一次 history 抬基线")
    parser.add_argument("--metric", help="只处理指定指标")
    parser.add_argument("--samples", type=int, default=MIN_SAMPLES, help="每次测量的样本数")
    parser.add_argument("--json", action="store_true", help="输出机读汇总")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args(argv)

    if not (args.check or args.measure or args.accept):
        print("[bench] 需要 --check / --measure / --accept 之一", file=sys.stderr)
        return 2
    if args.check and args.accept:
        print("[bench] --check 与 --accept 不能同时使用", file=sys.stderr)
        return 2

    root = args.root.resolve()
    metrics, problems = load_metrics(root, args.metric)
    if not metrics:
        for item in problems:
            print(f"[bench] {item}")
        return 2

    if args.measure:
        if args.samples < MIN_SAMPLES:
            print(f"[bench] --samples 至少 {MIN_SAMPLES}")
            return 2
        problems.extend(measure(root, metrics, args.samples))
        # 重新读一遍，accept 用的是刚追加的 history。
        metrics, reload_problems = load_metrics(root, args.metric)
        problems.extend(reload_problems)
        if args.accept and not problems:
            problems.extend(accept(root, metrics))
    elif args.accept:
        problems.extend(accept(root, metrics))
    else:
        problems.extend(check(metrics))

    code = 1 if problems else 0
    if args.json:
        print(json.dumps(
            {"ok": code == 0, "metrics": sorted(metrics), "problems": problems},
            ensure_ascii=False, indent=2,
        ))
        return code
    for item in problems:
        print(f"[bench] {item}")
    print(f"\n基准指标 {len(metrics)} 个；问题 {len(problems)} 条；退出码 {code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
