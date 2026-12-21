"""Benchmark protocol, read-only scorer and offline runner (Issue #138)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import platform
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from se.config import load_config

PROTOCOL_VERSION = "se-benchmark-protocol.v1"
REPORT_VERSION = "se-benchmark-report.v1"
FAILURE_CLASSES = (
    "budget_exceeded contract_failed drift gate_failed interrupted "
    "needs_human none not_completed paused runner_error unknown"
).split()
_BUDGET = ("max_runs", "max_seconds_per_run", "max_tokens_per_run", "max_cost_per_run")
_PRICE = ("input_per_million", "output_per_million")
_OUTCOMES = dict(
    pair.split(":")
    for pair in "FAIL_GATE:gate_failed FAIL_CONTRACT:contract_failed "
    "FAIL_INTERRUPTED:interrupted NEEDS_HUMAN:needs_human FAILED_DRIFT:drift".split()
)
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_ROW = (
    "task_id config repeat attempt hard_result failure_class task_completion_rate "
    "gate_pass_rate rework_rate human_intervention duration_s total_tokens cost_usd run_id"
).split()


class BenchmarkProtocolError(ValueError):
    pass


class BenchmarkReadonlyError(RuntimeError):
    pass


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canon(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise BenchmarkProtocolError(f"JSON 解析失败 {path}：{exc}") from exc


def _duration(start: Any, end: Any) -> float:
    try:
        first = datetime.fromisoformat(str(start).replace("Z", "+00:00")) if start else None
        last = datetime.fromisoformat(str(end).replace("Z", "+00:00")) if end else None
        if first is None or last is None:
            return 0.0
        return max(0.0, round((last - first).total_seconds(), 4))
    except ValueError:
        return 0.0


def _num(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise BenchmarkProtocolError(f"{label} 必须是非负数字")
    return float(value)


def _int(value: Any, label: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise BenchmarkProtocolError(f"{label} 必须是 >= {minimum} 的整数")
    return value


def load_plan(tasks_path: str | Path, configs_path: str | Path) -> tuple[Any, ...]:
    """Read and validate ``--tasks`` / ``--configs`` JSON files."""
    tp, cp = Path(tasks_path).resolve(), Path(configs_path).resolve()
    tdoc, cdoc = _read(tp), _read(cp)
    if not isinstance(tdoc, Mapping) or tdoc.get("schema_version") != PROTOCOL_VERSION:
        raise BenchmarkProtocolError("任务清单协议非法")
    if not isinstance(tdoc.get("tasks"), list) or not tdoc["tasks"]:
        raise BenchmarkProtocolError("tasks 必须是非空数组")
    tasks = []
    for raw in tdoc["tasks"]:
        tid = raw.get("id")
        if not isinstance(tid, str) or _ID.fullmatch(tid) is None:
            raise BenchmarkProtocolError(f"任务 id 非法：{tid!r}")
        if any(not raw.get(key) for key in ("title", "idea", "version")):
            raise BenchmarkProtocolError(f"任务 {tid} 缺少 title/idea/version")
        tasks.append(raw)
    if not tasks or len({task["id"] for task in tasks}) != len(tasks):
        raise BenchmarkProtocolError("tasks 必须非空且 id 唯一")
    if tdoc.get("select") is not None:
        select = set(tdoc["select"])
        tasks = [task for task in tasks if task["id"] in select]
        if not tasks or select - {task["id"] for task in tasks}:
            raise BenchmarkProtocolError("select 非法")
    if not isinstance(cdoc, Mapping) or cdoc.get("schema_version") != PROTOCOL_VERSION:
        raise BenchmarkProtocolError("配置清单协议非法")
    configs, public = [], []
    for raw in cdoc.get("configs") or []:
        name, version, path_text = raw.get("name"), raw.get("version"), raw.get("path")
        if not all(isinstance(value, str) and value for value in (name, version, path_text)):
            raise BenchmarkProtocolError("配置项字段必须是非空字符串")
        path = Path(str(path_text))
        path = path if path.is_absolute() else (cp.parent / path).resolve()
        if not path.is_file():
            raise BenchmarkProtocolError(f"配置 {name} 的 TOML 不存在：{path}")
        cfg = load_config(path)
        config_hash = _sha(_canon(dataclasses.asdict(cfg)))
        configs.append((name, version, cfg, config_hash))
        public.append(
            {
                "name": name,
                "version": version,
                "config_hash": config_hash,
                "model": cfg.model.name or cfg.model.provider,
                "harness": cfg.harness.default,
            }
        )
    if not configs or len({item[0] for item in configs}) != len(configs):
        raise BenchmarkProtocolError("configs 必须非空且 name 唯一")
    repeats = _int(cdoc.get("repeats", 1), "repeats", 1)
    raw_budget = cdoc.get("budget") or {}
    budget = {
        key: None if raw_budget.get(key) is None else _num(raw_budget[key], key) for key in _BUDGET
    }
    raw_retry = cdoc.get("retry") or {}
    max_retries = _int(raw_retry.get("max_retries", 0), "retry.max_retries")
    on_failure = raw_retry.get("on_failure", ["runner_error"] if max_retries else [])
    if any(item not in FAILURE_CLASSES for item in on_failure):
        raise BenchmarkProtocolError("retry.on_failure 含未知分类")
    raw_price = cdoc.get("pricing") or {}
    pricing = {key: _num(raw_price.get(key, 0.0), key) for key in _PRICE}
    export = cdoc.get("export", ["json", "markdown"])
    if set(export) - {"json", "markdown"} or not export:
        raise BenchmarkProtocolError("export 必须是 ['json','markdown'] 的子集")
    retry = {"max_retries": max_retries, "on_failure": list(on_failure)}
    return tasks, configs, public, repeats, budget, retry, pricing, list(export), (tp, cp)


def _usage(run_dir: Path, pricing: Mapping[str, float]) -> tuple[int, float]:
    tin = tout = total = 0
    for path in sorted((run_dir / "logs").rglob("*.json")):
        try:
            record = _read(path)
        except (OSError, BenchmarkProtocolError):
            continue
        payload = record.get("usage") if isinstance(record, Mapping) else None
        if not isinstance(payload, Mapping):
            continue
        got = [
            value if isinstance(value, int) and not isinstance(value, bool) else 0
            for value in (
                payload.get("input_tokens"),
                payload.get("output_tokens"),
                payload.get("total_tokens"),
            )
        ]
        tin += got[0]
        tout += got[1]
        total += got[2] or got[0] + got[1]
    if not (total or tin or tout):
        return 0, 0.0
    cost = round(
        tin / 1_000_000 * pricing["input_per_million"]
        + tout / 1_000_000 * pricing["output_per_million"],
        6,
    )
    return total, cost


def score_run(run_dir: str | Path, *, pricing: Mapping[str, float] | None = None) -> dict[str, Any]:
    """Read one run directory and return a fixed-shape, read-only metric record."""
    rd = Path(run_dir)
    manifest, state = _read(rd / "manifest.json"), _read(rd / "state.json")
    if not isinstance(manifest, Mapping) or not isinstance(state, Mapping):
        raise BenchmarkProtocolError(f"run 数据顶层必须是对象：{rd}")
    raw_tasks = state.get("tasks") or []
    tasks = [task for task in raw_tasks if isinstance(task, Mapping)]
    attempts = [
        attempt
        for task in tasks
        if isinstance(task.get("attempts"), list)
        for attempt in task["attempts"]
        if isinstance(attempt, Mapping)
    ]
    outcomes = [str(item["outcome"]) for item in attempts if isinstance(item.get("outcome"), str)]
    status = state.get("status")
    done = sum(1 for task in tasks if task.get("status") == "DONE")
    sealed = manifest.get("sealed_at") is not None
    hard = "pass" if status == "completed" and sealed and done == len(tasks) and tasks else "fail"
    if hard == "pass":
        failure = "none"
    else:
        failure = next((_OUTCOMES[o] for o in outcomes if o in _OUTCOMES), "")
        if not failure:
            waiting = status == "needs_human" or any(
                t.get("status") == "NEEDS_HUMAN" for t in tasks
            )
            fallback = {"paused": "paused", "completed": "unknown", "failed": "unknown"}
            failure = "needs_human" if waiting else fallback.get(str(status), "not_completed")
    evaluation = state.get("evaluation") or {}
    human = bool(
        list((rd / "control" / "done").glob("*.json"))
        or list((rd / "evaluations").glob("*/human-decisions/*.json"))
        or evaluation.get("waiting_human")
        or evaluation.get("human_decision_ids")
        or status in {"needs_human", "paused"}
    )
    duration = _duration(manifest.get("created_at"), manifest.get("sealed_at"))
    if duration <= 0:
        duration = round(
            sum(_duration(item.get("started_at"), item.get("finished_at")) for item in attempts), 4
        )
    tokens, cost = _usage(rd, pricing or {"input_per_million": 0.0, "output_per_million": 0.0})
    with_attempts = [
        task for task in tasks if isinstance(task.get("attempts"), list) and task["attempts"]
    ]
    reworked = sum(1 for task in with_attempts if len(task["attempts"]) > 1)
    return {
        "run_id": str(manifest.get("run_id") or state.get("run_id") or rd.name),
        "hard_result": hard,
        "failure_class": failure,
        "task_completion_rate": round(done / len(tasks), 6) if tasks else 0.0,
        "gate_pass_rate": round(outcomes.count("PASS") / len(outcomes), 6) if outcomes else 0.0,
        "rework_rate": round(reworked / len(with_attempts), 6) if with_attempts else 0.0,
        "human_intervention": human,
        "duration_s": duration,
        "total_tokens": tokens,
        "cost_usd": cost,
    }


def _fingerprint(root: Path) -> dict[str, tuple[int, str, int]]:
    result: dict[str, tuple[int, str, int]] = {}
    for path in sorted(root.rglob("*")) if root.is_dir() else []:
        if path.is_file():
            stat = path.stat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            result[path.relative_to(root).as_posix()] = (stat.st_size, digest, stat.st_mtime_ns)
    return result


def run_benchmark(
    tasks_path: str | Path,
    configs_path: str | Path,
    out_dir: str | Path,
    *,
    run_fn: Callable[[Mapping[str, Any], tuple[Any, ...], Path], Path] | None = None,
) -> dict[str, Any]:
    """Execute the protocol and write ``report.json`` / ``report.md`` under *out_dir*."""
    tasks, configs, public, repeats, budget, retry, pricing, export, paths = load_plan(
        tasks_path, configs_path
    )
    out = Path(out_dir).resolve()
    runs_dir = out / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    before = _fingerprint(runs_dir)
    inputs_before = {path: _sha(path.read_text(encoding="utf-8")) for path in paths}
    runner = run_fn or (
        lambda task, config, runs_dir: __import__("se").run(
            task["idea"], config=config[2], runs_dir=runs_dir
        )
    )
    executed, rows, skipped = 0, [], []
    for task in tasks:
        for config in configs:
            for repeat in range(1, repeats + 1):
                for attempt in range(1, retry["max_retries"] + 2):
                    limit = budget["max_runs"]
                    if limit is not None and executed >= limit:
                        skipped.append(
                            {"task_id": task["id"], "repeat": repeat, "reason": "max_runs"}
                        )
                        break
                    executed += 1
                    started = time.monotonic()
                    try:
                        run_path = Path(runner(task, config, runs_dir)).resolve()
                        row = score_run(run_path, pricing=pricing)
                    except Exception as exc:
                        row = _error_row(exc, time.monotonic() - started)
                    over = any(
                        limit is not None and value > limit
                        for limit, value in (
                            (budget["max_seconds_per_run"], row["duration_s"]),
                            (budget["max_tokens_per_run"], row["total_tokens"]),
                            (budget["max_cost_per_run"], row["cost_usd"]),
                        )
                    )
                    if over:
                        row["failure_class"] = "budget_exceeded"
                    rows.append(
                        {
                            "task_id": task["id"],
                            "config": config[0],
                            "repeat": repeat,
                            "attempt": attempt,
                            **row,
                        }
                    )
                    if (
                        row["failure_class"] not in retry["on_failure"]
                        or attempt > retry["max_retries"]
                    ):
                        break
    after = _fingerprint(runs_dir)
    changed = sorted(key for key in before if after.get(key) != before[key])
    inputs_after = {path: _sha(path.read_text(encoding="utf-8")) for path in paths}
    readonly = {
        "existing_files": len(before),
        "unchanged": not changed,
        "changed": changed[:20],
        "inputs_unchanged": inputs_after == inputs_before,
    }
    if changed or not readonly["inputs_unchanged"]:
        raise BenchmarkReadonlyError(f"评测过程改动了已有 run 或输入文件：{changed[:5]}")
    report = _build_report(
        tasks, configs, public, repeats, budget, retry, pricing, export, rows, skipped, readonly
    )
    if "json" in export:
        text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        (out / "report.json").write_text(text, encoding="utf-8")
    if "markdown" in export:
        (out / "report.md").write_text(render_report_markdown(report), encoding="utf-8")
    return report


def _error_row(error: Exception, duration: float) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(
        ("task_completion_rate", "gate_pass_rate", "rework_rate", "total_tokens", "cost_usd"), 0
    )
    row.update(
        run_id=None,
        hard_result="fail",
        failure_class="runner_error",
        human_intervention=False,
        duration_s=round(duration, 4),
        runner_error=f"{type(error).__name__}: {error}",
    )
    return row


def _build_report(
    tasks: list[dict[str, Any]],
    configs: list[tuple[Any, ...]],
    public: list[dict[str, Any]],
    repeats: int,
    budget: Mapping[str, Any],
    retry: Mapping[str, Any],
    pricing: Mapping[str, float],
    export: list[str],
    rows: list[dict[str, Any]],
    skipped: list[dict[str, Any]],
    readonly: dict[str, Any],
) -> dict[str, Any]:
    final: dict[tuple[str, str, int], dict[str, Any]] = {}
    for row in rows:
        final[(row["task_id"], row["config"], row["repeat"])] = row
    ordered = sorted(final.values(), key=lambda row: (row["task_id"], row["config"], row["repeat"]))
    succeeded = sum(1 for row in ordered if row["hard_result"] == "pass")
    avg = {
        key: round(sum(float(row.get(key, 0.0)) for row in ordered) / len(ordered), 6)
        if ordered
        else 0.0
        for key in ("task_completion_rate", "gate_pass_rate", "rework_rate", "human_intervention")
    }
    summary = {
        "runs_executed": len(ordered),
        "retries": sum(1 for row in rows if int(row["attempt"]) > 1),
        "runs_skipped": len(skipped),
        "runs_succeeded": succeeded,
        "runs_failed": len(ordered) - succeeded,
        "task_completion_rate": avg["task_completion_rate"],
        "quality_gate_pass_rate": avg["gate_pass_rate"],
        "rework_rate": avg["rework_rate"],
        "human_intervention_rate": avg["human_intervention"],
        "total_duration_s": round(sum(row["duration_s"] for row in rows), 4),
        "total_tokens": sum(row["total_tokens"] for row in rows),
        "total_cost_usd": round(sum(row["cost_usd"] for row in rows), 6),
        "failure_categories": dict(
            sorted(Counter(row["failure_class"] for row in ordered).items())
        ),
    }
    stable_keys = (
        "task_id",
        "config",
        "repeat",
        "hard_result",
        "failure_class",
        "task_completion_rate",
        "gate_pass_rate",
        "rework_rate",
        "human_intervention",
        "total_tokens",
        "cost_usd",
    )
    stable = {
        "schema_version": REPORT_VERSION,
        "configs": public,
        "tasks": tasks,
        "results": [{key: row.get(key, 0) for key in stable_keys} for row in ordered],
    }
    stable["signature"] = _sha(_canon(stable))
    protocol = {
        "schema_version": PROTOCOL_VERSION,
        "tasks": tasks,
        "configs": public,
        "repeats": repeats,
        "budget": budget,
        "retry": retry,
        "pricing": pricing,
        "export": export,
        "environment": {
            "python": platform.python_version(),
            "platform": sys.platform,
            "se_version": __import__("se").__version__,
        },
    }
    return {
        "schema_version": REPORT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "protocol": protocol,
        "summary": summary,
        "runs": sorted(
            rows, key=lambda row: (row["task_id"], row["config"], row["repeat"], row["attempt"])
        ),
        "skipped": skipped,
        "stable": stable,
        "readonly": readonly,
    }


def render_report_markdown(report: Mapping[str, Any]) -> str:
    """Render the fixed-format Markdown export for a benchmark report."""
    summary = report["summary"]
    failures = [f"- `{k}`：{v}" for k, v in summary["failure_categories"].items()] or ["- 无。"]
    rows = [
        "| " + " | ".join(str(row.get(key, "")) for key in _ROW) + " |" for row in report["runs"]
    ]
    readonly = report["readonly"]
    return "\n".join(
        [
            "# SE 基准评测报告",
            f"- 模板：{report['schema_version']}；生成：{report['generated_at']}",
            "",
            "## 摘要",
            *(f"- `{k}`：{v}" for k, v in summary.items()),
            "",
            "## 每条任务结果",
            "| 任务 | 配置 | 重复 | 尝试 | 硬结果 | 失败分类 | 完成率 | 门通过率 | 返工率 | 人工介入 | 耗时(s) | token | 成本(USD) | run-id |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
            *rows,
            "",
            "## 失败分类",
            *failures,
            "",
            "## 只读校验",
            f"- 已有文件 {readonly['existing_files']}；未改动 {readonly['unchanged']}；"
            f"输入未改动 {readonly['inputs_unchanged']}",
            "",
            "## 边界",
            "- v1 端到端验收之后的度量层，不替代验收；缺失 usage 时 token/成本记为 0。",
            "- 复现：`se benchmark run --tasks <tasks.json> --configs <configs.json> --out <dir>`。",
            "",
        ]
    )


__all__ = (
    "BenchmarkProtocolError BenchmarkReadonlyError FAILURE_CLASSES PROTOCOL_VERSION "
    "REPORT_VERSION load_plan render_report_markdown run_benchmark score_run"
).split()
