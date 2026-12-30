#!/usr/bin/env python3
"""#157d 独立验收（D-098）：``se usage show/export/prune`` CLI 与保留期清理。

全部经 ``se.cli.main([...])``（公开入口）+ ``se.usage`` 包根断言：
  A. ``show``：人类摘要含 tokens(input/output/cache_read/cache_write/total)、
     cost（USD/不完整/未上报）、requests、tool total/errors/by_name、
     records/reported/unavailable、degraded、retention days+expires_at；
     ``--json`` stdout 仅 JSON 且等于 usage.json；``--run`` 目录或
     ``--run-id --runs-dir`` 解析；只读不写盘。
  B. ``export``：默认单行 summary JSON；``--records`` 逐行合法 ledger 记录（无额外文案，
     坏行跳过）；空账本/缺失 usage 提示且 exit 0。
  C. 降级：run 不存在 → stderr 中文单行 + 非 0；无 usage → 提示 + exit 0；
     usage.json 损坏 → 回退 usage.jsonl（或提示）；ledger 坏行跳过；
     usage.json 落后于 ledger → 以 ledger 为准；空账本优雅。
  D. ``prune``：dry-run 不改文件；命中=已封存 + 有 usage 侧车 + 过期；
     ``--apply`` 只删 usage.jsonl/usage.json（state/events/artifacts/logs/manifest/graph
     原样）；未封存/未过期/无 usage 跳过；``--days`` 覆盖；幂等；``--json`` 有
     scanned/eligible/removed/skipped + dry_run；人类输出含摘要词。
  E. ``prune_usage`` 公开函数：固定 now 的边界、参数校验。
  F. help 正常；``se run`` 回归（pytest tests/unit/test_run_smoke.py）。
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402

RUN_NAME = "20261218T000000000000Z-157dshow"
CJK = re.compile(r"[\u4e00-\u9fff]")


def _tokens(
    input_: int = 12345, output: int = 678, cache_read: int = 90, cache_write: int = 12
) -> dict[str, int]:
    return {
        "input": input_,
        "output": output,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "total": input_ + output + cache_read + cache_write,
    }


def _record(seq: int = 1, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "usage-record/1",
        "run_id": RUN_NAME,
        "seq": seq,
        "recorded_at": "2026-05-01T00:00:00Z",
        "ticket": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt": 1,
        "node": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
        "harness": "claude",
        "status": "reported",
        "reporter": "claude",
        "model": "claude-157d-model",
        "tokens": _tokens(),
        "cost": {"usd": 0.012345, "source": "reported"},
        "requests": 7,
        "tool_calls": {"total": 21, "errors": 2, "by_name": {"bash": 17, "read": 3, "write": 1}},
        "duration_ms": 4321,
        "error_code": None,
    }
    base.update(overrides)
    return base


def _show_records() -> list[dict[str, Any]]:
    r1 = _record(
        seq=1,
        recorded_at="2026-05-01T00:00:00Z",
        ticket="T1.1-a1-N_code",
        task_id="T1.1",
        node="N_code",
        kind="coding",
        role="coder",
        executor="cli",
    )
    r2 = _record(
        seq=2,
        recorded_at="2026-05-02T00:00:00Z",
        ticket="P-PROPOSAL-a1-N_doc",
        task_id="P-PROPOSAL",
        node="N_doc",
        kind="doc",
        role="pm",
        executor="direct",
        harness=None,
        status="unavailable",
        reporter="none",
        model=None,
        tokens=_tokens(0, 0, 0, 0),
        cost={"usd": None, "source": "none"},
        requests=None,
        tool_calls=None,
        duration_ms=500,
        error_code="timeout",
    )
    r3 = _record(
        seq=3,
        recorded_at="2026-05-03T00:00:00Z",
        ticket="T2.1-a1-N_doc",
        task_id="T2.1",
        attempt=2,
        node="N_doc",
        kind="doc",
        role="pm",
        executor="direct",
        harness=None,
        reporter="anthropic",
        model="m2",
        tokens=_tokens(1, 2, 0, 0),
        cost={"usd": None, "source": "none"},
        requests=1,
        tool_calls=None,
        duration_ms=100,
        error_code=None,
    )
    return [r1, r2, r3]


def _summary_for(
    usage: Any, records: list[dict[str, Any]], run_id: str, *, retention_days: int = 30
) -> dict[str, Any]:
    return usage.summarize_usage(
        records,
        run_id=run_id,
        generated_at="2026-05-04T00:00:00Z",
        retention_days=retention_days,
    )


def _make_run(
    runs_dir: Path,
    name: str,
    records: list[dict[str, Any]] | None = None,
    *,
    sealed_at: str | None = "2026-05-04T00:00:00Z",
    write_ledger: bool = True,
    write_summary: bool = True,
    summary: dict[str, Any] | None = None,
    retention_days: int = 30,
    manifest_config: dict[str, Any] | None = None,
) -> Path:
    """Create a synthetic run directory with all side files a prune must keep."""
    usage = H.require_usage()
    run_dir = runs_dir / name
    run_dir.mkdir(parents=True, exist_ok=True)
    config = {"usage": {"enabled": True, "retention_days": retention_days}}
    if manifest_config is not None:
        config = manifest_config
    H.write_json(
        run_dir / "manifest.json",
        {
            "run_id": name,
            "created_at": "2026-04-01T00:00:00Z",
            "sealed_at": sealed_at,
            "config": config,
        },
    )
    H.write_json(
        run_dir / "state.json",
        {
            "run_id": name,
            "seq": 2,
            "status": "completed" if sealed_at else "running",
            "tasks": [],
            "tickets": [],
        },
    )
    H.write_json(
        run_dir / "graph.json",
        {"workflow": {"nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    (run_dir / "events.jsonl").write_text(
        json.dumps({"seq": 1, "ts": "2026-04-01T00:00:00Z", "run_id": name, "event": "run_started"})
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "artifacts").mkdir(exist_ok=True)
    (run_dir / "artifacts" / "keep.md").write_text("# keep 157d\n", encoding="utf-8")
    (run_dir / "logs" / "T1.1-a1-N_code").mkdir(parents=True, exist_ok=True)
    (run_dir / "logs" / "T1.1-a1-N_code" / "stdout.log").write_text(
        "keep log 157d\n", encoding="utf-8"
    )
    if records is None:
        records = _show_records()
    if write_ledger:
        (run_dir / "usage.jsonl").write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
            encoding="utf-8",
        )
    if write_summary:
        payload = (
            summary
            if summary is not None
            else _summary_for(usage, records, name, retention_days=retention_days)
        )
        H.write_json(run_dir / "usage.json", payload)
    return run_dir


def _run_show(*args: str) -> tuple[int, str, str]:
    return H.run_cli(["usage", "show", *args])


def _run_export(*args: str) -> tuple[int, str, str]:
    return H.run_cli(["usage", "export", *args])


def _run_prune(*args: str) -> tuple[int, str, str]:
    return H.run_cli(["usage", "prune", *args])


def _no_traceback(text: str) -> None:
    H.check("Traceback" not in text, f"输出出现 traceback：{text[-500:]}")


# --------------------------------------------------------------------------- #
# A. show
# --------------------------------------------------------------------------- #


def scenario_show_human_and_json() -> None:
    usage = H.require_usage()
    with H.temp_work("157d-show") as work:
        runs_dir = work / "runs"
        records = _show_records()
        run_dir = _make_run(runs_dir, RUN_NAME, records)
        summary = _summary_for(usage, records, RUN_NAME)
        snapshot = H.snapshot_tree(run_dir)

        code, out, err = _run_show("--run", str(run_dir))
        _no_traceback(out + err)
        H.check(code == 0, f"show --run <dir> 退出码 {code}，stderr={err[:200]}")
        text = H.strip_thousands(out)
        for needle in (
            "input=12346",
            "output=680",
            "cache_read=90",
            "cache_write=12",
            "total=13128",
            "0.012345",
            "USD",
            "不完整",
            "requests: 8",
            "total=21",
            "errors=2",
            "bash=17",
            "read=3",
            "write=1",
            "records: 3",
            "reported 2",
            "unavailable 1",
            "degraded",
            "P-PROPOSAL-a1-N_doc",
            "retention",
            "30",
            "2026-06-02T00:00:00Z",
            "by_executor",
            "by_ticket",
        ):
            H.check(needle in text, f"show 人类输出缺 {needle!r}；实际输出：\n{out}")
        # run id appears.
        H.check(RUN_NAME in out, "show 人类输出缺 run id")

        # --json: stdout is exactly one JSON object equal to usage.json.
        code, out, err = _run_show("--run", str(run_dir), "--json")
        H.check(code == 0, f"show --json 退出码 {code}，stderr={err[:200]}")
        _no_traceback(err)
        parsed = json.loads(out)
        usage.validate_usage_summary(parsed)
        H.check(parsed == summary, "show --json 与 usage.json 不等价")
        H.check(
            parsed["totals"]["tokens"]["total"] == 13128,
            f"show --json totals.tokens={parsed['totals']['tokens']}",
        )
        H.check(
            parsed["degraded"] == ["P-PROPOSAL-a1-N_doc"],
            f"show --json degraded={parsed['degraded']}",
        )

        # Resolve by run-id under --runs-dir (both human and JSON forms).
        code, out, err = _run_show("--run", RUN_NAME, "--runs-dir", str(runs_dir), "--json")
        H.check(code == 0, f"show --run <id> --runs-dir 退出码 {code}，stderr={err[:200]}")
        H.check(json.loads(out) == summary, "show --run-id --runs-dir --json 解析错")
        code, out, err = _run_show("--run", RUN_NAME, "--runs-dir", str(runs_dir))
        H.check(
            code == 0 and "tokens:" in out and RUN_NAME in out,
            "show --run-id --runs-dir 人类输出异常",
        )

        H.check(H.snapshot_tree(run_dir) == snapshot, "show 查询不应改写 run 目录文件")
        H.check(H.read_json(run_dir / "usage.json") == summary, "show 后 usage.json 被改写")


def scenario_show_no_cost_and_all_unavailable() -> None:
    usage = H.require_usage()
    with H.temp_work("157d-show-degraded") as work:
        runs_dir = work / "runs"
        # Reported records only with unknown cost → 未上报（无已知成本）.
        r1 = _record(
            seq=1,
            ticket="A-a1-N_doc",
            task_id="A",
            cost={"usd": None, "source": "none"},
            requests=1,
            tool_calls=None,
        )
        name = "20261218T000000000000Z-157dnocost"
        run_dir = _make_run(runs_dir, name, [r1])
        code, out, err = _run_show("--run", str(run_dir))
        H.check(code == 0, f"show 无成本 run 退出码 {code}: {err[:200]}")
        H.check("未上报" in out, f"cost_usd=null 时人类输出必须显示「未上报」：\n{out}")
        H.check("不完整" not in out or "未上报" in out, "无成本不得显示为完整")
        H.check("0.000000" not in out, "cost_usd=null 不得显示为 0")
        H.check("USD 0.000000" not in out, "cost_usd=null 不得显示为 USD 0")

        # A fully-unavailable run: prompts/degrades gracefully (human + JSON).
        r_un = _record(
            seq=1,
            ticket="B-a1-N_doc",
            task_id="B",
            node="N_doc",
            kind="doc",
            role="pm",
            executor="direct",
            harness=None,
            status="unavailable",
            reporter="none",
            model=None,
            tokens=_tokens(0, 0, 0, 0),
            cost={"usd": None, "source": "none"},
            requests=None,
            tool_calls=None,
            duration_ms=10,
            error_code="executor_error",
        )
        name2 = "20261218T000000000000Z-157dallun"
        run2 = _make_run(runs_dir, name2, [r_un])
        code, out, err = _run_show("--run", str(run2))
        H.check(code == 0, f"全 unavailable show 退出码 {code}: {err[:200]}")
        H.check(
            "B-a1-N_doc" in out and "unavailable" in out, "全 unavailable show 未列出 degraded 票"
        )
        code, out, err = _run_show("--run", str(run2), "--json")
        H.check(code == 0, "全 unavailable show --json 退出码非 0")
        parsed = json.loads(out)
        usage.validate_usage_summary(parsed)
        H.check(
            parsed["reported_records"] == 0 and parsed["unavailable_records"] == 1,
            "全 unavailable summary 计数错",
        )
        H.check(
            parsed["totals"]["cost_usd"] is None and parsed["totals"]["cost_complete"] is False,
            "全 unavailable cost 应 null/false",
        )
        H.check(parsed["degraded"] == ["B-a1-N_doc"], "全 unavailable degraded 错")


# --------------------------------------------------------------------------- #
# B. export
# --------------------------------------------------------------------------- #


def scenario_export_summary_and_records() -> None:
    usage = H.require_usage()
    with H.temp_work("157d-export") as work:
        runs_dir = work / "runs"
        records = _show_records()
        run_dir = _make_run(runs_dir, RUN_NAME, records)
        summary = _summary_for(usage, records, RUN_NAME)

        # Default: one single-line JSON summary on stdout, nothing else.
        code, out, err = _run_export("--run", str(run_dir))
        H.check(code == 0, f"export 默认退出码 {code}，stderr={err[:200]}")
        _no_traceback(err)
        H.check(
            len(out.strip().splitlines()) == 1,
            f"export 默认应输出单行 JSON，实际 {len(out.strip().splitlines())} 行：\n{out}",
        )
        parsed = json.loads(out)
        usage.validate_usage_summary(parsed)
        H.check(parsed == summary, "export 默认输出与 usage.json 不等价")
        H.check(err.strip() == "", f"export 默认不应有 stderr 文案：{err[:200]!r}")

        # --records: one valid usage-record/1 JSON per line, no extra prose.
        code, out, err = _run_export("--run", str(run_dir), "--records")
        H.check(code == 0, f"export --records 退出码 {code}，stderr={err[:200]}")
        _no_traceback(err)
        lines = [line for line in out.splitlines() if line.strip()]
        H.check(
            len(lines) == 3,
            f"export --records 应 3 行（账本 3 条），实际 {len(lines)}：\n{out[:500]}",
        )
        exported = [json.loads(line) for line in lines]
        for record in exported:
            usage.validate_usage_record(record)
        H.check(exported == records, "export --records 与 usage.jsonl 合法记录不一致")
        H.check(err.strip() == "", f"export --records 不应有 stderr 文案：{err[:200]!r}")

        # Resolve by run-id + --runs-dir.
        code, out, err = _run_export("--run", RUN_NAME, "--runs-dir", str(runs_dir))
        H.check(code == 0 and json.loads(out) == summary, "export --run-id --runs-dir 失败")
        code, out, err = _run_export("--run", RUN_NAME, "--runs-dir", str(runs_dir), "--records")
        H.check(
            code == 0 and len(out.strip().splitlines()) == 3,
            "export --records --run-id --runs-dir 失败",
        )

        # Bad ledger lines are skipped; only valid records are exported.
        with (run_dir / "usage.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("{not json 157d\n")
            handle.write(json.dumps({"schema_version": "usage-record/1", "seq": 0}) + "\n")
            handle.write("\n")
        snapshot_dirty = H.snapshot_tree(run_dir)
        code, out, err = _run_export("--run", str(run_dir), "--records")
        H.check(code == 0, f"坏行场景 export --records 退出码 {code}")
        bad_lines = [line for line in out.splitlines() if line.strip()]
        H.check(len(bad_lines) == 3, f"坏行应被跳过，仍只导出 3 条，实际 {len(bad_lines)}")
        H.check([json.loads(line)["seq"] for line in bad_lines] == [1, 2, 3], "坏行场景导出 seq 错")
        # show --json still returns the consistent 3-record summary.
        code, out, err = _run_show("--run", str(run_dir), "--json")
        H.check(code == 0, "坏行场景 show --json 退出码非 0")
        H.check(json.loads(out) == summary, "坏行场景 show --json 与 usage.json 不一致")
        H.check(H.snapshot_tree(run_dir) == snapshot_dirty, "export/show 查询不应改写 run 目录文件")


def scenario_empty_ledger_and_no_usage() -> None:
    usage = H.require_usage()
    with H.temp_work("157d-empty") as work:
        runs_dir = work / "runs"
        # Empty ledger with a valid empty summary.
        name = "20261218T000000000000Z-157dempty"
        empty_summary = usage.summarize_usage([], run_id=name, generated_at="2026-05-04T00:00:00Z")
        run_dir = _make_run(runs_dir, name, [], summary=empty_summary)
        code, out, err = _run_show("--run", str(run_dir))
        H.check(code == 0, f"空账本 show 退出码 {code}: {err[:200]}")
        H.check(
            "records: 0" in out and "tokens: input=0" in out, f"空账本 show 应优雅显示 0：\n{out}"
        )
        code, out, err = _run_show("--run", str(run_dir), "--json")
        H.check(
            code == 0 and json.loads(out) == empty_summary, "空账本 show --json 应等于空 summary"
        )
        code, out, err = _run_export("--run", str(run_dir))
        H.check(
            code == 0 and json.loads(out) == empty_summary,
            "空账本 export 默认应输出空 summary JSON",
        )
        code, out, err = _run_export("--run", str(run_dir), "--records")
        H.check(code == 0, f"空账本 export --records 退出码 {code}")
        H.check(out.strip() == "", f"空账本 export --records stdout 应为空：{out[:200]!r}")
        _no_traceback(out + err)

        # Run exists but has no usage files at all (old run / usage disabled).
        name2 = "20261218T000000000000Z-157dnousage"
        run2 = _make_run(runs_dir, name2, [], write_ledger=False, write_summary=False)
        for argv in (
            ["usage", "show", "--run", str(run2)],
            ["usage", "export", "--run", str(run2)],
            ["usage", "export", "--run", str(run2), "--records"],
        ):
            code, out, err = H.run_cli(argv)
            text = out + err
            _no_traceback(text)
            H.check(code == 0, f"{argv[:2]} 无 usage 文件应 exit 0，实际 {code}")
            H.check(
                "无 usage" in text,
                f"{argv[:2]} 无 usage 文件应给出明确提示，实际输出：{text[:300]!r}",
            )
        H.check(
            not (run2 / "usage.json").exists() and not (run2 / "usage.jsonl").exists(),
            "show/export 不应为无 usage 的 run 创建文件",
        )

        # Run directory does not exist → stderr single-line Chinese error + non-zero.
        for argv in (
            ["usage", "show", "--run", "no-such-run-157d", "--runs-dir", str(runs_dir)],
            ["usage", "export", "--run", "no-such-run-157d", "--runs-dir", str(runs_dir)],
            ["usage", "show", "--run", str(work / "missing-dir-157d")],
        ):
            code, out, err = H.run_cli(argv)
            _no_traceback(out + err)
            H.check(code != 0, f"缺失 run 应非 0：{argv[:3]} → {code}")
            lines = [line for line in err.splitlines() if line.strip()]
            H.check(len(lines) == 1, f"缺失 run 的 stderr 应为单行：{err[:300]!r}")
            H.check(CJK.search(err) is not None, f"缺失 run 的 stderr 应为中文错误：{err[:200]!r}")
            H.check("Traceback" not in err, "缺失 run 不应 traceback")


def scenario_corrupt_summary_fallback() -> None:
    usage = H.require_usage()
    with H.temp_work("157d-corrupt") as work:
        runs_dir = work / "runs"
        records = _show_records()
        # usage.json broken, ledger valid → fall back to ledger (read-only).
        name = "20261218T000000000000Z-157dcorrupt"
        run_dir = _make_run(runs_dir, name, records)
        (run_dir / "usage.json").write_text("{broken json 157d", encoding="utf-8")
        snapshot = H.snapshot_tree(run_dir)
        code, out, err = _run_show("--run", str(run_dir), "--json")
        H.check(
            code == 0,
            f"usage.json 损坏时 show --json 应回退账本（exit 0），实际 {code}；stderr={err[:200]}",
        )
        _no_traceback(out + err)
        parsed = json.loads(out)
        usage.validate_usage_summary(parsed)
        H.check(parsed["records"] == 3, f"损坏 summary 回退后 records={parsed['records']} 应为 3")
        H.check(
            parsed["totals"]["tokens"]["total"] == 13128,
            f"损坏 summary 回退后 tokens={parsed['totals']['tokens']}",
        )
        H.check(parsed["degraded"] == ["P-PROPOSAL-a1-N_doc"], "损坏 summary 回退后 degraded 错")
        rebuilt = usage.summarize_usage(
            records, run_id=name, generated_at=parsed["generated_at"], retention_days=30
        )
        H.check(parsed == rebuilt, "损坏 summary 回退结果应等于 summarize_usage(ledger)")
        code, out, err = _run_show("--run", str(run_dir))
        H.check(
            code == 0 and "12345" in H.strip_thousands(out),
            "损坏 summary 时人类 show 未显示账本数据",
        )
        H.check(
            H.snapshot_tree(run_dir) == snapshot,
            "损坏 summary 回退查询不应写回文件（不能重写 usage.json）",
        )

        # usage.json missing but ledger valid → same fallback.
        (run_dir / "usage.json").unlink()
        code, out, err = _run_show("--run", str(run_dir), "--json")
        H.check(code == 0 and json.loads(out)["records"] == 3, "缺失 usage.json 时应回退账本")
        H.check(not (run_dir / "usage.json").exists(), "回退查询不应重建 usage.json")

        # usage.json is stale (only 1 record) while ledger has 3 → ledger wins.
        stale_summary = _summary_for(usage, records[:1], name)
        H.write_json(run_dir / "usage.json", stale_summary)
        code, out, err = _run_show("--run", str(run_dir), "--json")
        H.check(code == 0, "usage.json 落后于 ledger 时 show 退出码非 0")
        parsed = json.loads(out)
        H.check(
            parsed["records"] == 3 and parsed["totals"]["tokens"]["total"] == 13128,
            f"usage.json 落后时应以 ledger 为准：records={parsed['records']}",
        )
        H.check(
            parsed["by_ticket"][2]["ticket"] == "T2.1-a1-N_doc",
            "落后 summary 的回退 by_ticket 缺最后一条",
        )

        # Corrupt summary + no valid ledger records → graceful "无 usage" prompt, exit 0.
        name2 = "20261218T000000000000Z-157dcorrupt2"
        run2 = _make_run(runs_dir, name2, records, write_ledger=True, write_summary=False)
        (run2 / "usage.json").write_text("{bad", encoding="utf-8")
        (run2 / "usage.jsonl").write_text("{also bad\nnot json\n", encoding="utf-8")
        code, out, err = H.run_cli(["usage", "show", "--run", str(run2)])
        _no_traceback(out + err)
        H.check(code == 0, "summary 损坏且 ledger 无合法记录时 show 应 exit 0")
        H.check("无 usage" in out + err, "summary 损坏且 ledger 无合法记录时应给出「无 usage」提示")


# --------------------------------------------------------------------------- #
# D. prune via CLI
# --------------------------------------------------------------------------- #


def _old_record(
    seq: int, ticket: str, recorded_at: str, *, tokens: dict[str, int] | None = None
) -> dict[str, Any]:
    return _record(
        seq=seq,
        recorded_at=recorded_at,
        ticket=ticket,
        task_id=ticket.split("-")[0],
        tokens=tokens or _tokens(10, 2, 0, 0),
        cost={"usd": 0.001, "source": "reported"},
        requests=1,
        tool_calls=None,
        duration_ms=10,
    )


def _prune_fixture(work: Path) -> tuple[Path, dict[str, str], datetime]:
    """Build the prune fixture; return (runs_dir, names, now)."""
    usage = H.require_usage()
    runs_dir = work / "runs"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    names: dict[str, str] = {}
    # 1) sealed + expired via retention.expires_at (recorded 40d ago, 30d retention).
    names["expired"] = "20260101T000000000000Z-157dexpired"
    old = (now - timedelta(days=40)).isoformat().replace("+00:00", "Z")
    rec_exp = _old_record(1, "T1.1-a1-N_code", old)
    exp_summary = usage.summarize_usage(
        [rec_exp], run_id=names["expired"], generated_at=old, retention_days=30
    )
    _make_run(runs_dir, names["expired"], [rec_exp], sealed_at=old, summary=exp_summary)
    # 2) sealed + expired via ledger-only fallback (no usage.json, recorded 50d ago).
    names["expired_ledger"] = "20260101T000000000000Z-157dledgexp"
    old2 = (now - timedelta(days=50)).isoformat().replace("+00:00", "Z")
    rec2 = _old_record(1, "T2.1-a1-N_code", old2)
    _make_run(runs_dir, names["expired_ledger"], [rec2], sealed_at=old2, write_summary=False)
    # 3) sealed + fresh (recorded 1d ago → expires in 29d).
    names["fresh"] = "20260101T000000000000Z-157dfresh"
    recent = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    rec3 = _old_record(1, "T3.1-a1-N_code", recent)
    _make_run(runs_dir, names["fresh"], [rec3], sealed_at=recent)
    # 4) unsealed + old usage → must be skipped (never deleted).
    names["unsealed"] = "20260101T000000000000Z-157dunsealed"
    rec4 = _old_record(1, "T4.1-a1-N_code", old)
    _make_run(
        runs_dir,
        names["unsealed"],
        [rec4],
        sealed_at=None,
        summary=usage.summarize_usage(
            [rec4], run_id=names["unsealed"], generated_at=old, retention_days=30
        ),
    )
    # 5) sealed + 10d old (default retention 30d → fresh; --days 5 → expired).
    names["days"] = "20260101T000000000000Z-157ddays"
    ten = (now - timedelta(days=10)).isoformat().replace("+00:00", "Z")
    rec5 = _old_record(1, "T5.1-a1-N_code", ten)
    _make_run(runs_dir, names["days"], [rec5], sealed_at=ten)
    # 6) sealed + no usage → skipped "no-usage".
    names["nousage"] = "20260101T000000000000Z-157dnousage"
    _make_run(
        runs_dir, names["nousage"], [], write_ledger=False, write_summary=False, sealed_at=ten
    )
    return runs_dir, names, now


def scenario_prune_dry_run_and_apply() -> None:
    with H.temp_work("157d-prune") as work:
        runs_dir, names, now = _prune_fixture(work)
        before = H.snapshot_tree(runs_dir)

        # --- dry-run (JSON) -------------------------------------------------
        code, out, err = _run_prune("--runs-dir", str(runs_dir), "--json")
        H.check(code == 0, f"prune dry-run 退出码 {code}，stderr={err[:300]}")
        _no_traceback(err)
        report = json.loads(out)
        for key in ("scanned", "eligible", "removed", "skipped"):
            H.check(key in report, f"prune --json 缺键 {key}：{sorted(report)}")
        H.check(report.get("dry_run") is True, f"dry-run 应 dry_run=true：{report.get('dry_run')}")
        H.check(
            isinstance(report["scanned"], int) and report["scanned"] == 6,
            f"scanned={report['scanned']} 应为 6",
        )
        H.check(
            set(report["eligible"]) == {names["expired"], names["expired_ledger"]},
            f"eligible={report['eligible']} 应=过期两条",
        )
        H.check(report["removed"] == [], f"dry-run removed 应=[]：{report['removed']}")
        by_run = {item["run"]: item["reason"] for item in report["skipped"]}
        H.check(by_run.get(names["unsealed"]) == "unsealed", f"未封存 skip reason 错：{by_run}")
        H.check(by_run.get(names["fresh"]) == "not-expired", f"未过期 skip reason 错：{by_run}")
        H.check(
            by_run.get(names["days"]) == "not-expired",
            f"10d 记录在默认 30d 下应 not-expired：{by_run}",
        )
        H.check(by_run.get(names["nousage"]) == "no-usage", f"无 usage skip reason 错：{by_run}")
        H.check(H.snapshot_tree(runs_dir) == before, "prune dry-run 改动了文件")

        # --- dry-run (human) ------------------------------------------------
        code, out, err = _run_prune("--runs-dir", str(runs_dir))
        H.check(code == 0, f"prune 人类 dry-run 退出码 {code}，stderr={err[:300]}")
        _no_traceback(out + err)
        lowered = out.lower()
        for word in ("dry-run", "scanned", "eligible", "removed", "skipped"):
            H.check(word in lowered, f"prune 人类输出缺 {word!r}：\n{out}")
        H.check(
            names["expired"] in out and names["expired_ledger"] in out,
            "prune 人类输出未列出命中 run",
        )
        H.check(
            names["unsealed"] in out and names["fresh"] in out, "prune 人类输出未列出 skipped run"
        )
        H.check(H.snapshot_tree(runs_dir) == before, "prune 人类 dry-run 改动了文件")

        # --- --days 5 dry-run selects the 10d-old run ------------------------
        code, out, err = _run_prune("--runs-dir", str(runs_dir), "--days", "5", "--json")
        H.check(code == 0, f"prune --days 5 退出码 {code}: {err[:200]}")
        report_days = json.loads(out)
        H.check(
            names["days"] in report_days["eligible"],
            f"--days 5 未覆盖保留天数（days run 不在 eligible）：{report_days['eligible']}",
        )
        H.check(
            names["fresh"] not in report_days["eligible"],
            "--days 5 不应把 10d 以内的 fresh 变 eligible？fresh 记录 1d 前 → 应仍 fresh",
        )
        H.check(report_days["removed"] == [], "--days dry-run removed 应=[]")
        H.check(H.snapshot_tree(runs_dir) == before, "--days dry-run 改动了文件")

        # --- apply (JSON) ----------------------------------------------------
        code, out, err = _run_prune("--runs-dir", str(runs_dir), "--apply", "--json")
        H.check(code == 0, f"prune --apply 退出码 {code}，stderr={err[:300]}")
        _no_traceback(err)
        applied = json.loads(out)
        H.check(
            applied.get("dry_run") is False,
            f"apply 报告 dry_run 应 false：{applied.get('dry_run')}",
        )
        H.check(
            set(applied["removed"]) == {names["expired"], names["expired_ledger"]},
            f"apply removed={applied['removed']} 应=两条过期 run",
        )
        H.check(applied["eligible"] == report["eligible"], "apply 的 eligible 应与 dry-run 一致")
        # Only usage sidecars are gone for eligible runs; every other file stays byte-identical.
        for key in ("expired", "expired_ledger"):
            run_dir = runs_dir / names[key]
            H.check(
                not (run_dir / "usage.jsonl").exists() and not (run_dir / "usage.json").exists(),
                f"{key} 的 usage 侧车未删除",
            )
            for rel in (
                "state.json",
                "events.jsonl",
                "graph.json",
                "manifest.json",
                "artifacts/keep.md",
                "logs/T1.1-a1-N_code/stdout.log",
            ):
                path = run_dir / rel
                H.check(path.is_file(), f"{key} 的非 usage 文件被误删：{rel}")
                H.check(
                    H.file_sha(path) == before[f"{names[key]}/{rel}"],
                    f"{key} 的非 usage 文件内容被改写：{rel}",
                )
        # Non-eligible runs are byte-identical.
        for key in ("fresh", "unsealed", "days", "nousage"):
            run_dir = runs_dir / names[key]
            H.check(
                H.snapshot_tree(run_dir)
                == {
                    k.split("/", 1)[1]: v
                    for k, v in before.items()
                    if k.startswith(names[key] + "/")
                },
                f"非命中 run {key} 被改动",
            )
        # The run directories themselves still exist.
        H.check(
            all((runs_dir / name).is_dir() for name in names.values()),
            "apply 不应删除 run 目录（#158 边界）",
        )

        # --- idempotent second apply ----------------------------------------
        after_first = H.snapshot_tree(runs_dir)
        code, out, err = _run_prune("--runs-dir", str(runs_dir), "--apply", "--json")
        H.check(code == 0, f"prune 第二次 --apply 退出码 {code}")
        second = json.loads(out)
        H.check(second["removed"] == [], f"幂等第二次 apply removed 应=[]：{second['removed']}")
        H.check(second["eligible"] == [], f"幂等第二次 apply eligible 应=[]：{second['eligible']}")
        H.check(H.snapshot_tree(runs_dir) == after_first, "第二次 apply 改动了文件（不幂等）")
        skipped2 = {item["run"]: item["reason"] for item in second["skipped"]}
        H.check(
            skipped2.get(names["expired"]) == "no-usage",
            f"已清理 run 第二次应 skip no-usage：{skipped2.get(names['expired'])}",
        )

        # --- --days 5 --apply (human) removes the 10d-old run ----------------
        code, out, err = _run_prune("--runs-dir", str(runs_dir), "--days", "5", "--apply")
        H.check(code == 0, f"prune --days 5 --apply 退出码 {code}: {err[:200]}")
        _no_traceback(out + err)
        H.check(
            names["days"] in out and "removed" in out.lower(),
            f"--days 5 --apply 人类输出未列出删除项：\n{out}",
        )
        run_days = runs_dir / names["days"]
        H.check(
            not (run_days / "usage.jsonl").exists() and not (run_days / "usage.json").exists(),
            "--days 5 apply 未删除 days 的 usage 文件",
        )
        for rel in (
            "state.json",
            "events.jsonl",
            "graph.json",
            "manifest.json",
            "artifacts/keep.md",
        ):
            H.check((run_days / rel).is_file(), f"--days apply 误删 {rel}")
        H.check(
            (runs_dir / names["fresh"] / "usage.json").is_file()
            and (runs_dir / names["fresh"] / "usage.jsonl").is_file(),
            "fresh run 不应被 --days 5 删除",
        )
        H.check(
            (runs_dir / names["unsealed"] / "usage.json").is_file()
            and (runs_dir / names["unsealed"] / "usage.jsonl").is_file(),
            "未封存 run 的 usage 文件必须保留",
        )
        H.check(
            not (runs_dir / names["nousage"] / "usage.json").exists(),
            "no-usage run 不应被创建 usage 文件",
        )


def scenario_prune_errors() -> None:
    with H.temp_work("157d-prune-err") as work:
        missing = work / "no-such-runs-dir"
        code, out, err = _run_prune("--runs-dir", str(missing), "--json")
        _no_traceback(out + err)
        H.check(code != 0, f"prune 缺失 runs-dir 应非 0：{code}")
        H.check(err.strip() != "", "prune 缺失 runs-dir 应有 stderr 错误")
        H.check(CJK.search(err) is not None, f"prune 缺失 runs-dir stderr 应为中文：{err[:200]!r}")

        runs_dir = work / "runs"
        runs_dir.mkdir()
        code, out, err = _run_prune("--runs-dir", str(runs_dir), "--days", "0", "--json")
        _no_traceback(out + err)
        H.check(code != 0, f"prune --days 0 应非 0：{code}")
        H.check(err.strip() != "", "prune --days 0 应有 stderr 错误")


def scenario_prune_usage_public() -> None:
    usage = H.require_usage()
    H.check(
        hasattr(usage, "prune_usage") and callable(usage.prune_usage),
        "se.usage.prune_usage 未从包根导出",
    )
    with H.temp_work("157d-prune-api") as work:
        runs_dir = work / "runs"
        name = "20260101T000000000000Z-157dapirun"
        rec = _old_record(1, "T1.1-a1-N_code", "2026-01-01T00:00:00Z")
        _make_run(runs_dir, name, [rec], sealed_at="2026-01-01T00:00:00Z", retention_days=30)
        before = H.snapshot_tree(runs_dir)

        # Fixed `now`: 2026-01-15 → expiry 2026-01-31 → not expired.
        report = usage.prune_usage(runs_dir, now="2026-01-15T00:00:00Z", apply=False)
        H.check(
            report["eligible"] == [] and report["removed"] == [], f"未到期不应 eligible：{report}"
        )
        H.check(
            "not-expired" in [item["reason"] for item in report["skipped"]],
            f"未到期应 skip not-expired：{report['skipped']}",
        )
        # Fixed `now`: 2026-02-01 → expired.
        report = usage.prune_usage(runs_dir, now="2026-02-01T00:00:00Z", apply=False)
        H.check(
            report["eligible"] == [name] and report["removed"] == [],
            f"固定 now 过期判断错：{report}",
        )
        H.check(report["dry_run"] is True, "prune_usage 默认应 dry_run=True")
        H.check(H.snapshot_tree(runs_dir) == before, "prune_usage dry-run 不应改文件")
        H.check(
            usage.prune_usage(runs_dir, retention_days=5, now="2026-01-10T00:00:00Z", apply=False)[
                "eligible"
            ]
            == [name],
            "retention_days 覆盖未生效（5d 后应过期）",
        )
        applied = usage.prune_usage(runs_dir, now="2026-02-01T00:00:00Z", apply=True)
        H.check(
            applied["removed"] == [name] and applied["dry_run"] is False, f"apply 报告错：{applied}"
        )
        H.check(
            not (runs_dir / name / "usage.json").exists()
            and not (runs_dir / name / "usage.jsonl").exists(),
            "apply 未删除 usage 文件",
        )
        H.check(
            (runs_dir / name / "state.json").is_file()
            and (runs_dir / name / "manifest.json").is_file(),
            "apply 误删其他文件",
        )
        H.check(
            usage.prune_usage(runs_dir, now="2026-02-01T00:00:00Z", apply=False)["eligible"] == [],
            "清理后 eligible 应空",
        )
        try:
            usage.prune_usage(runs_dir, retention_days=0)
        except ValueError:
            pass
        else:
            raise AssertionError("prune_usage(retention_days=0) 应抛 ValueError")
        try:
            usage.prune_usage(work / "missing-runs-dir")
        except (FileNotFoundError, ValueError, OSError):
            pass
        else:
            raise AssertionError("prune_usage 对不存在的 runs_dir 应抛错")


# --------------------------------------------------------------------------- #
# F. help + se run regression
# --------------------------------------------------------------------------- #


def scenario_help() -> None:
    code, out, err = H.run_cli(["--help"])
    H.check(code == 0, f"se --help 退出码 {code}: {err[:200]}")
    H.check("run" in out and "usage" in out, f"se --help 未列出 run/usage 子命令：\n{out[:400]}")
    code, out, err = H.run_cli(["usage", "--help"])
    H.check(code == 0, f"se usage --help 退出码 {code}: {err[:200]}")
    for word in ("show", "export", "prune"):
        H.check(word in out, f"se usage --help 未列出 {word}：\n{out[:500]}")
    code, out, err = H.run_cli(["usage", "show", "--help"])
    H.check(
        code == 0 and "--run" in out and "--json" in out and "--runs-dir" in out,
        f"se usage show --help 缺参数：\n{out[:400]}",
    )
    code, out, err = H.run_cli(["usage", "export", "--help"])
    H.check(code == 0 and "--records" in out, f"se usage export --help 缺 --records：\n{out[:400]}")
    code, out, err = H.run_cli(["usage", "prune", "--help"])
    H.check(
        code == 0 and "--apply" in out and "--days" in out and "--json" in out,
        f"se usage prune --help 缺参数：\n{out[:400]}",
    )
    # Existing se run CLI surface is unchanged (still requires --idea).
    code, out, err = H.run_cli(["run"])
    H.check(code != 0, "se run 缺 --idea 应非 0（既有行为）")
    code, out, err = H.run_cli([])
    H.check(code != 0, "se 无子命令应非 0（既有行为）")


def scenario_run_smoke_regression() -> None:
    code, out, err = H.run_pytest(["tests/unit/test_run_smoke.py"], timeout=600)
    if code != 0:
        raise AssertionError(
            f"tests/unit/test_run_smoke.py 回归失败 rc={code}：\n{(out + err)[-2000:]}"
        )
    tail = [line.strip() for line in (out + err).splitlines() if line.strip()][-3:]
    print(f"  [157d] test_run_smoke: {' | '.join(tail)}")


SCENARIOS = [
    ("A1 show 人类摘要/--json/--run-id 解析/只读", scenario_show_human_and_json),
    ("A2 show 无成本=未上报、全 unavailable 降级显示", scenario_show_no_cost_and_all_unavailable),
    ("B1 export 默认单行 summary / --records 逐行 / 坏行跳过", scenario_export_summary_and_records),
    (
        "B2 空账本优雅 / 无 usage 文件提示 exit 0 / 缺失 run 非 0",
        scenario_empty_ledger_and_no_usage,
    ),
    ("C1 usage.json 损坏/缺失/落后 → 回退账本或提示", scenario_corrupt_summary_fallback),
    ("D1 prune dry-run/--days/--apply/只删 usage 侧车/幂等", scenario_prune_dry_run_and_apply),
    ("D2 prune 错误路径（缺失 runs-dir、--days 0）", scenario_prune_errors),
    ("E1 prune_usage 公开 API 固定 now 边界与参数校验", scenario_prune_usage_public),
    ("F1 se usage/se --help 与 se run 参数面", scenario_help),
    ("F2 回归 pytest tests/unit/test_run_smoke.py", scenario_run_smoke_regression),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157d",
        SCENARIOS,
        "se usage show/export/prune、降级、保留期清理与 se run 回归全部通过",
    )


if __name__ == "__main__":
    raise SystemExit(main())
