#!/usr/bin/env python3
"""#158a 独立验收：治理操作审计底座 ``se.ops``（D-098 独立 Verify Author）。

只 import 公开包根 ``se.ops``；所有断言来自 BACKLOG 158a 的 acceptance：

- A1 公开包根符号与 ``AUDIT_SCHEMA_VERSION``；
- A2 ``ops_dir`` / ``audit_path`` 路径；``write_json_atomic`` 同目录临时文件 +
  fsync + replace、UTF-8 JSON 尾换行、成功无 tmp 残留、失败清理临时文件；
- A3 ``append_audit`` 只追加、父目录自动创建、seq 续号（坏行跳过）、ts 归一化、
  参数校验、快照隔离；
- A4 ``read_audit`` 缺失→[]、坏行跳过、seq 升序、limit 取末 N 条、只读且不写
  ``runs/<id>/``；
- A5 包根导入 + CLI 冒烟（既有入口不回归）。
"""

from __future__ import annotations

import json
import os
import unittest.mock as mock
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import _governance_158_helper as H


def _import_ops() -> Any:
    import se.ops as ops

    return ops


def _scenario_exports() -> None:
    ops = _import_ops()
    H.check(
        getattr(ops, "AUDIT_SCHEMA_VERSION", None) == "ops-audit/1",
        f"A1 AUDIT_SCHEMA_VERSION 应为 'ops-audit/1'，实际 {getattr(ops, 'AUDIT_SCHEMA_VERSION', None)!r}",
    )
    for name in ("ops_dir", "audit_path", "append_audit", "read_audit", "write_json_atomic"):
        H.check(callable(getattr(ops, name, None)), f"A1 se.ops 缺少可调用公开符号 {name}")
    exported = set(getattr(ops, "__all__", ()) or ())
    for name in (
        "AUDIT_SCHEMA_VERSION",
        "append_audit",
        "audit_path",
        "ops_dir",
        "read_audit",
        "write_json_atomic",
    ):
        H.check(name in exported, f"A1 se.ops.__all__ 应导出 {name}，实际 {sorted(exported)!r}")
    module_file = Path(str(ops.__file__)).resolve()
    H.check(
        module_file.is_relative_to((H.REPO / "src").resolve()),
        f"A1 se.ops 应来自当前 worktree 源码，实际 {module_file}",
    )


def _scenario_paths() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-paths-") as root:
        runs_dir = root / "runs"
        expected = root.resolve() / ".se"
        H.check(
            ops.ops_dir(runs_dir) == expected,
            f"A2 ops_dir 应为 {expected}，实际 {ops.ops_dir(runs_dir)}",
        )
        H.check(
            ops.audit_path(runs_dir) == expected / "audit.jsonl",
            f"A2 audit_path 应为 {expected / 'audit.jsonl'}，实际 {ops.audit_path(runs_dir)}",
        )
        # 不改磁盘：不存在 runs_dir / .se 时调用只返回路径。
        H.check(not runs_dir.exists(), "A2 ops_dir 不应创建 runs_dir")
        H.check(not (root / ".se").exists(), "A2 ops_dir 不应创建 .se")
        deep = root / "deep" / "nested" / "runs"
        H.check(
            ops.ops_dir(deep) == (root / "deep" / "nested").resolve() / ".se",
            f"A2 嵌套 runs_dir 的 ops_dir 错误：{ops.ops_dir(deep)}",
        )
        H.check(not (root / "deep").exists(), "A2 ops_dir 对不存在的嵌套路径不应建目录")
        # 相对路径按 resolve() 后的父目录（cwd 可切换）。
        old_cwd = os.getcwd()
        try:
            os.chdir(root)
            rel = ops.ops_dir("runs")
        finally:
            os.chdir(old_cwd)
        H.check(rel == expected, f"A2 相对 runs_dir 的 ops_dir 应为 cwd 父目录/.se，实际 {rel}")
        H.check(not runs_dir.exists() and not (root / ".se").exists(), "A2 ops_dir 不应触碰磁盘")


def _scenario_write_json_atomic_ok() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-atomic-") as root:
        target = root / "ops" / "payload.json"
        target.parent.mkdir(parents=True)
        payload = {"name": "治理验收", "nested": {"list": [1, 2, 3], "ok": True}, "none": None}
        ops.write_json_atomic(target, payload)
        raw = target.read_bytes()
        text = raw.decode("utf-8")
        H.check(text.endswith("\n"), "A2 write_json_atomic 输出应以换行结尾")
        H.check("\r\n" not in text, "A2 write_json_atomic 应使用 \\n 换行")
        H.check(json.loads(text) == payload, f"A2 write_json_atomic 内容不一致：{text!r}")
        H.check(
            H.list_tmp_files(target.parent) == [],
            f"A2 成功后不应有 .tmp 残留：{H.list_tmp_files(target.parent)}",
        )
        H.check(
            H.dir_entries(target.parent) == ["payload.json"],
            f"A2 成功后目录应只剩目标文件：{H.dir_entries(target.parent)}",
        )

        # 覆盖已有文件：必须走 replace 原子替换且不残留旧内容 / 临时文件。
        ops.write_json_atomic(target, {"version": 2, "text": "覆盖后"})
        H.check(
            json.loads(target.read_text(encoding="utf-8")) == {"version": 2, "text": "覆盖后"},
            "A2 覆盖写内容错误",
        )
        H.check(H.list_tmp_files(target.parent) == [], "A2 覆盖写后仍有 .tmp 残留")

        # 观测机制：同目录临时文件 + flush/fsync + os.replace。
        events: list[str] = []
        replace_calls: list[tuple[str, str]] = []
        real_replace = os.replace
        real_fsync = os.fsync

        def spy_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
            events.append("replace")
            replace_calls.append((str(src), str(dst)))
            real_replace(src, dst, *args, **kwargs)

        def spy_fsync(fd: int) -> None:
            events.append("fsync")
            real_fsync(fd)

        with (
            mock.patch("os.replace", side_effect=spy_replace),
            mock.patch("os.fsync", side_effect=spy_fsync),
        ):
            ops.write_json_atomic(target, {"observed": True})

        H.check(replace_calls, "A2 write_json_atomic 必须经 os.replace 原子替换")
        src, dst = replace_calls[-1]
        H.check(dst == str(target), f"A2 os.replace 目标应为 {target}，实际 {dst}")
        src_path, dst_path = Path(src), Path(dst)
        H.check(
            src_path.parent == dst_path.parent == target.parent,
            f"A2 临时文件必须与目标同目录：src={src_path} dst={dst_path}",
        )
        H.check(src_path != dst_path, "A2 os.replace 的源与目标不能相同")
        H.check("fsync" in events, "A2 write_json_atomic 必须调用 os.fsync")
        H.check(
            events.index("fsync") < events.index("replace"), f"A2 必须先 fsync 再 replace：{events}"
        )
        H.check(
            json.loads(target.read_text(encoding="utf-8")) == {"observed": True},
            "A2 观测写内容错误",
        )
        H.check(
            H.list_tmp_files(target.parent) == [],
            f"A2 观测写后仍有 .tmp：{H.list_tmp_files(target.parent)}",
        )


def _scenario_write_json_atomic_failure() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-atomic-fail-") as root:
        target = root / "payload.json"
        ops.write_json_atomic(target, {"keep": "old"})
        before = target.read_bytes()

        def boom(src: Any, dst: Any) -> None:
            raise OSError("simulated replace failure 158a")

        with mock.patch("os.replace", side_effect=boom):
            exc = H.expect_raises(
                OSError,
                lambda: ops.write_json_atomic(target, {"new": True}),
                "A2 replace 失败应上抛",
            )
        H.check("158a" in str(exc), f"A2 应是注入的失败被上抛，实际 {exc!r}")
        H.check(target.read_bytes() == before, "A2 替换失败后旧文件应保持原样")
        H.check(
            H.list_tmp_files(root) == [], f"A2 替换失败后应清理临时文件：{H.list_tmp_files(root)}"
        )
        H.check(
            H.dir_entries(root) == ["payload.json"],
            f"A2 失败后目录不应残留临时文件：{H.dir_entries(root)}",
        )

        # 不可序列化 payload：失败不得产生文件或临时文件。
        missing = root / "bad.json"
        H.expect_raises(
            (TypeError, ValueError),
            lambda: ops.write_json_atomic(missing, {"bad": {1, 2}}),
            "A2 不可 JSON 序列化的 payload 应抛 TypeError/ValueError",
        )
        H.check(not missing.exists(), "A2 序列化失败不应产生目标文件")
        H.check(
            H.list_tmp_files(root) == [], f"A2 序列化失败后不应残留 tmp：{H.list_tmp_files(root)}"
        )


def _audit_fields(record: Mapping[str, Any]) -> set[str]:
    return set(record.keys())


def _scenario_append_basic() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-append-") as root:
        runs_dir = root / "runs"
        H.check(not runs_dir.exists(), "A3 夹具前置：runs_dir 不应存在")
        before = datetime.now(timezone.utc) - timedelta(seconds=2)
        first = ops.append_audit(
            runs_dir,
            event="retention.pin",
            actor="cli",
            run_id="run-1",
            details={"run_id": "run-1", "reason": "keep"},
        )
        after = datetime.now(timezone.utc) + timedelta(seconds=2)
        path = root / ".se" / "audit.jsonl"
        H.check(path.is_file(), f"A3 应在 <ops_dir>/audit.jsonl 落盘：期望 {path}")
        H.check(
            ops.audit_path(runs_dir) == path, "A3 audit_path 与 append_audit 实际落盘路径不一致"
        )
        H.check(H.dir_entries(root / ".se") == ["audit.jsonl"], "A3 <ops_dir> 下只应有 audit.jsonl")
        H.check(
            _audit_fields(first)
            == {"schema_version", "seq", "ts", "event", "actor", "run_id", "details"},
            f"A3 记录字段集不符：{sorted(first)}",
        )
        H.check(
            first["schema_version"] == "ops-audit/1",
            f"A3 schema_version 错误：{first['schema_version']!r}",
        )
        H.check(first["seq"] == 1, f"A3 首条 seq 应为 1，实际 {first['seq']!r}")
        H.check(
            first["event"] == "retention.pin" and first["actor"] == "cli", "A3 event/actor 回显错误"
        )
        H.check(first["run_id"] == "run-1", f"A3 run_id 回显错误：{first['run_id']!r}")
        H.check(
            first["details"] == {"run_id": "run-1", "reason": "keep"},
            f"A3 details 回显错误：{first['details']!r}",
        )
        # ts 是 UTC ISO，且落在调用前后窗口内。
        stamp = H.parse_iso(str(first["ts"]))
        H.check(stamp.utcoffset() == timedelta(0), f"A3 ts 必须是 UTC ISO：{first['ts']!r}")
        H.check(str(first["ts"]).endswith("Z"), f"A3 ts 应为 UTC Z 形式：{first['ts']!r}")
        H.check(before <= stamp <= after, f"A3 now=None 的 ts 应在调用窗口内：{first['ts']!r}")

        # 只追加：已有字节前缀不变，逐条追加；run_id=None、details=None 合法。
        raw_before = path.read_bytes()
        second = ops.append_audit(
            runs_dir, event="gc.delete", actor="auto", now="2026-02-01T00:00:00Z"
        )
        raw_after = path.read_bytes()
        H.check(raw_after.startswith(raw_before), "A3 append_audit 必须只追加，不得改写既有字节")
        H.check(second["seq"] == 2, f"A3 第二条 seq 应为 2，实际 {second['seq']!r}")
        H.check(second["run_id"] is None, "A3 run_id 缺省应为 None")
        H.check(second["details"] == {}, f"A3 details=None 应落为 {{}}，实际 {second['details']!r}")
        H.check(
            second["ts"] == "2026-02-01T00:00:00Z",
            f"A3 now ISO 字符串未原样归一化：{second['ts']!r}",
        )
        lines = path.read_text(encoding="utf-8").splitlines()
        H.check(len(lines) == 2, f"A3 应有两行 JSONL，实际 {len(lines)}：{lines!r}")
        H.check([json.loads(line)["seq"] for line in lines] == [1, 2], "A3 文件内 seq 应为 1,2")

        # flush + fsync：写审计必须 fsync。
        fsync_calls: list[int] = []
        real_fsync = os.fsync

        def spy_fsync(fd: int) -> None:
            fsync_calls.append(fd)
            real_fsync(fd)

        with mock.patch("os.fsync", side_effect=spy_fsync):
            third = ops.append_audit(runs_dir, event="a", actor="x", now="2026-02-01T00:00:00Z")
        H.check(third["seq"] == 3, f"A3 第三条 seq 应为 3，实际 {third['seq']!r}")
        H.check(fsync_calls, "A3 append_audit 必须调用 fsync 落盘")
        H.check(len(H.jsonl_lines(path)) == 3, "A3 三次 append 后应有三行")

        # 事件名合法边界：a / a.b-c_d / 数字/点号。
        for idx, event in enumerate(("a", "a.b-c_d", "retention.delete", "budget.pause"), start=4):
            record = ops.append_audit(
                runs_dir, event=event, actor="cli", now="2026-02-01T00:00:00Z"
            )
            H.check(
                record["seq"] == idx,
                f"A3 合法事件 {event!r} 的 seq 应为 {idx}，实际 {record['seq']}",
            )


def _scenario_append_seq_and_now() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-seq-") as root:
        runs_dir = root / "runs"
        path = root / ".se" / "audit.jsonl"
        path.parent.mkdir(parents=True)
        # 已有文件：合法 seq 10、坏行、合法 seq 7、缺 event 的坏行、非 JSON、数组。
        path.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "schema_version": "ops-audit/1",
                            "seq": 10,
                            "ts": "2026-01-01T00:00:00Z",
                            "event": "x",
                            "actor": "cli",
                        }
                    ),
                    "this is not json",
                    json.dumps(
                        {
                            "schema_version": "ops-audit/1",
                            "seq": 7,
                            "ts": "2026-01-01T00:00:00Z",
                            "event": "y",
                            "actor": "cli",
                        }
                    ),
                    json.dumps(
                        {
                            "schema_version": "ops-audit/1",
                            "seq": 50,
                            "ts": "2026-01-01T00:00:00Z",
                            "actor": "cli",
                        }
                    ),
                    "[1, 2, 3]",
                    json.dumps(
                        {
                            "schema_version": "ops-audit/1",
                            "seq": "100",
                            "event": "z",
                            "actor": "cli",
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        original = path.read_bytes()
        record = ops.append_audit(
            runs_dir, event="after.bad", actor="cli", now="2026-03-01T10:00:00+08:00"
        )
        H.check(
            record["seq"] == 11,
            f"A3 seq 应为现有合法最大 seq 10 + 1 = 11（坏行/缺 event 行跳过），实际 {record['seq']}",
        )
        H.check(path.read_bytes().startswith(original), "A3 追加不得重排/改写已有行（含坏行）")
        H.check(len(H.jsonl_lines(path)) == 7, "A3 原有 6 行 + 追加 1 行")
        H.check(record["ts"] == "2026-03-01T02:00:00Z", f"A3 带偏移 ISO 应转 UTC：{record['ts']!r}")

        # now 支持 naive datetime（视为 UTC）与 aware datetime（转 UTC）。
        naive = ops.append_audit(
            runs_dir, event="naive", actor="cli", now=datetime(2026, 4, 1, 8, 30, 0)
        )
        H.check(
            naive["ts"] == "2026-04-01T08:30:00Z", f"A3 naive datetime 应视为 UTC：{naive['ts']!r}"
        )
        aware = ops.append_audit(
            runs_dir,
            event="aware",
            actor="cli",
            now=datetime(2026, 4, 1, 8, 30, 0, tzinfo=timezone(timedelta(hours=8))),
        )
        H.check(
            aware["ts"] == "2026-04-01T00:30:00Z", f"A3 aware datetime 应转 UTC：{aware['ts']!r}"
        )
        H.check(
            naive["seq"] == 12 and aware["seq"] == 13,
            f"A3 连续追加 seq 应为 12/13，实际 {naive['seq']}/{aware['seq']}",
        )


def _scenario_append_validation() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-valid-") as root:
        runs_dir = root / "runs"
        path = root / ".se" / "audit.jsonl"
        bad_events: list[Any] = [
            "",
            "Upper",
            "1abc",
            "a b",
            "a/b",
            "a:b",
            "bad event",
            "évent",
            None,
            7,
        ]
        for value in bad_events:
            H.expect_raises(
                (ValueError, TypeError),
                lambda value=value: ops.append_audit(runs_dir, event=value, actor="cli"),
                f"A3 非法 event {value!r} 应抛 ValueError/TypeError",
            )
        bad_actors: list[Any] = ["", "   ", None, 7]
        for actor in bad_actors:
            H.expect_raises(
                (ValueError, TypeError),
                lambda actor=actor: ops.append_audit(runs_dir, event="ok.event", actor=actor),
                f"A3 非法 actor {actor!r} 应抛 ValueError/TypeError",
            )
        bad_run_ids: list[Any] = ["", "   ", 7, ["r"]]
        for run_id in bad_run_ids:
            H.expect_raises(
                (ValueError, TypeError),
                lambda run_id=run_id: ops.append_audit(
                    runs_dir, event="ok.event", actor="cli", run_id=run_id
                ),
                f"A3 非法 run_id {run_id!r} 应抛 ValueError/TypeError",
            )
        bad_details: list[Any] = [["a"], "text", 3, 1.5]
        for details in bad_details:
            H.expect_raises(
                (ValueError, TypeError),
                lambda details=details: ops.append_audit(
                    runs_dir, event="ok.event", actor="cli", details=details
                ),
                f"A3 非法 details {details!r} 应抛 ValueError/TypeError",
            )
        H.check(not path.exists(), f"A3 event/actor/run_id/details 校验失败不应落盘审计：{path}")
        H.check(
            not (root / ".se").exists(), "A3 event/actor/run_id/details 校验失败不应创建 .se 目录"
        )

        # now 非法同样拒绝；不得写出审计行（创建空目录不在 acceptance 约束内）。
        for now in ["not-a-date", "", "   "]:
            H.expect_raises(
                ValueError,
                lambda now=now: ops.append_audit(runs_dir, event="ok.event", actor="cli", now=now),
                f"A3 非法 now {now!r} 应抛 ValueError",
            )
        bad_now: Any = 123
        H.expect_raises(
            TypeError,
            lambda: ops.append_audit(runs_dir, event="ok.event", actor="cli", now=bad_now),
            "A3 非法 now 类型应抛 TypeError",
        )
        H.check(not path.exists(), f"A3 now 校验失败不应落盘审计：{path}")

        record = ops.append_audit(runs_dir, event="ok.event", actor="cli", details={"a": 1})
        H.check(
            record["details"] == {"a": 1}, f"A3 Mapping details 应可序列化：{record['details']!r}"
        )
        H.check(path.is_file(), "A3 合法调用应创建审计文件")


def _scenario_append_snapshot_isolation() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-snap-") as root:
        runs_dir = root / "runs"
        details: dict[str, Any] = {"nested": {"items": [1, 2]}, "reason": "原始"}
        record = ops.append_audit(runs_dir, event="retention.pin", actor="cli", details=details)
        details["nested"]["items"].append(3)
        details["reason"] = "被调用方改动"
        rows = ops.read_audit(runs_dir)
        H.check(
            rows[0]["details"] == {"nested": {"items": [1, 2]}, "reason": "原始"},
            f"A3 调用方改动入参不应影响已存快照：{rows[0]['details']!r}",
        )
        H.check(record["details"] is not details, "A3 返回记录 details 不应与入参共享同一对象")
        record["details"]["nested"]["items"].append(99)
        record["details"]["reason"] = "返回记录被改"
        rows = ops.read_audit(runs_dir)
        H.check(
            rows[0]["details"] == {"nested": {"items": [1, 2]}, "reason": "原始"},
            f"A3 改动返回记录不应影响已落盘审计：{rows[0]['details']!r}",
        )


def _write_audit_rows(path: Path, rows: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _scenario_read_audit() -> None:
    ops = _import_ops()
    with H.temp_work("se-verify-158a-read-") as root:
        runs_dir = root / "runs"
        H.check(ops.read_audit(runs_dir) == [], "A4 缺失审计文件应返回 []")
        H.check(not (root / ".se").exists(), "A4 缺失时 read_audit 不应创建 .se 目录")
        H.check(not runs_dir.exists(), "A4 read_audit 不应创建 runs_dir")

        path = root / ".se" / "audit.jsonl"
        rows = [
            "not json at all",
            json.dumps([1, 2, 3]),
            json.dumps("just a string"),
            json.dumps({"event": "no-seq", "actor": "cli"}),
            json.dumps({"seq": 1, "actor": "cli"}),
            json.dumps({"seq": "2", "event": "str-seq", "actor": "cli"}),
            json.dumps({"seq": True, "event": "bool-seq", "actor": "cli"}),
            json.dumps(
                {
                    "schema_version": "ops-audit/1",
                    "seq": 3,
                    "ts": "2026-01-01T00:00:00Z",
                    "event": "third",
                    "actor": "cli",
                    "run_id": None,
                    "details": {},
                }
            ),
            json.dumps(
                {
                    "schema_version": "ops-audit/1",
                    "seq": 1,
                    "ts": "2026-01-01T00:00:00Z",
                    "event": "first",
                    "actor": "cli",
                    "run_id": None,
                    "details": {},
                }
            ),
            json.dumps(
                {
                    "schema_version": "ops-audit/1",
                    "seq": 2,
                    "ts": "2026-01-01T00:00:00Z",
                    "event": "second",
                    "actor": "cli",
                    "run_id": None,
                    "details": {},
                }
            ),
        ]
        _write_audit_rows(path, rows)
        before = H.snapshot_tree(root)
        loaded = ops.read_audit(runs_dir)
        H.check(
            [row["event"] for row in loaded] == ["first", "second", "third"],
            f"A4 应只返回合法行并按 seq 升序：{[row.get('event') for row in loaded]!r}",
        )
        H.check(
            [row["seq"] for row in loaded] == [1, 2, 3],
            f"A4 seq 升序错误：{[row.get('seq') for row in loaded]!r}",
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(root), "A4 read_audit 必须只读（文件/时间戳不变）"
        )
        H.check(ops.read_audit(runs_dir, limit=2) == loaded[-2:], "A4 limit=2 应返回最后 2 条")
        H.check(ops.read_audit(runs_dir, limit=1) == loaded[-1:], "A4 limit=1 应返回最后 1 条")
        H.check(ops.read_audit(runs_dir, limit=10) == loaded, "A4 limit 大于条数时应返回全部")
        H.check(len(ops.read_audit(runs_dir)) == 3, "A4 limit=None 应返回全部")

        # 不写 runs/<id>/：带封存 run 的快照前后一致。
        run_dir = H.make_run(
            runs_dir, "20260101T000000000000Z-aaaaaaaa", sealed_at="2026-01-01T00:00:00Z"
        )
        run_snapshot = H.snapshot_tree(run_dir)
        ops.append_audit(
            runs_dir,
            event="retention.pin",
            actor="cli",
            run_id=run_dir.name,
            details={"run_id": run_dir.name},
        )
        ops.read_audit(runs_dir)
        H.assert_snapshot_unchanged(
            run_snapshot, H.snapshot_tree(run_dir), "A4 审计读写不得触碰 runs/<id>/ 内任何文件"
        )


def _scenario_a5_smoke() -> None:
    # A5：包根可用 + 既有 CLI 入口冒烟（无 traceback）。
    ops = _import_ops()
    H.check(Path(ops.__file__).name == "__init__.py", "A1 se.ops 应为包（__init__.py）")
    with H.temp_work("se-verify-158a-smoke-") as root:
        result = H.run_cli_subprocess(["--help"], cwd=root, timeout=60)
        H.check(result.returncode == 0, f"A5 `se --help` 应 exit 0：{result.summary()}")
        H.assert_no_traceback(result, "A5 se --help")
        H.check(
            "usage" in result.stdout.lower(), f"A5 se --help 应输出 usage：{result.stdout[:200]!r}"
        )
    H.check(ops.AUDIT_SCHEMA_VERSION == "ops-audit/1", "A5 常量回归")


SCENARIOS = [
    ("A1 公开包根导出与版本常量", _scenario_exports),
    ("A2 ops_dir/audit_path 路径且不改盘", _scenario_paths),
    ("A2 write_json_atomic 原子写+fsync+replace", _scenario_write_json_atomic_ok),
    ("A2 write_json_atomic 失败清理与旧文件保全", _scenario_write_json_atomic_failure),
    ("A3 append_audit 追加/字段/seq/ts/fsync", _scenario_append_basic),
    ("A3 seq 续号（坏行跳过）+ now 归一化", _scenario_append_seq_and_now),
    ("A3 非法 event/actor/run_id/details/now 拒绝且不落盘", _scenario_append_validation),
    ("A3 details 快照隔离（调用方不可变共享）", _scenario_append_snapshot_isolation),
    ("A4 read_audit 坏行跳过/升序/limit/只读", _scenario_read_audit),
    ("A5 包根与既有 CLI 冒烟", _scenario_a5_smoke),
]


def main() -> int:
    return H.run_scenarios("#158a", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
