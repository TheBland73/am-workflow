#!/usr/bin/env python3
"""#158b 独立验收：``[retention]`` 配置 + ``RetentionPolicy`` + pins（D-098）。

断言来源：BACKLOG 158b acceptance。

- A1 默认值 / se.toml 覆盖 / 类型校验（bool 只收 bool；整数非负；错误含
  ``retention.<key>``）/ 既有配置校验不回归；
- A2 ``se.retention`` 包根导出、frozen、``config.retention`` 即实例；
- A3 pins 落 ``<ops_dir>/pins.json``（= ``.se/pins.json``；不写 run 目录）、
  原子写、幂等、reason 校验、审计 ``retention.pin``（actor=cli）；
- A4 ``unpin_run`` / ``list_pins``、损坏 pins fail-safe（ValueError）。
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import _governance_158_helper as H


def _import() -> tuple[Any, Any, Any]:
    import se.config as config_mod
    import se.ops as ops
    import se.retention as retention

    return retention, config_mod, ops


def _write_toml(root: Path, body: str) -> Path:
    return H.write_text(root / "se.toml", body)


RETENTION_INT_FIELDS = (
    "max_age_days",
    "failed_max_age_days",
    "max_runs",
    "max_bytes",
    "keep_recent",
)
RETENTION_ALL_FIELDS = (
    "enabled",
    "max_age_days",
    "failed_max_age_days",
    "max_runs",
    "max_bytes",
    "keep_recent",
    "archive",
)


def _scenario_defaults() -> None:
    retention, config_mod, _ = _import()
    default = retention.RetentionPolicy()
    H.check(dataclasses.is_dataclass(default), "A2 RetentionPolicy 应为 dataclass")
    expected = {
        "enabled": False,
        "max_age_days": 0,
        "failed_max_age_days": 0,
        "max_runs": 0,
        "max_bytes": 0,
        "keep_recent": 0,
        "archive": False,
    }
    H.check(
        set(expected) == set(RETENTION_ALL_FIELDS), "A1 字段清单与 acceptance 不一致（脚本自检）"
    )
    for key, value in expected.items():
        actual = getattr(default, key, "<missing>")
        H.check(
            actual == value and type(actual) is type(value),
            f"A1 RetentionPolicy.{key} 默认应为 {value!r}，实际 {actual!r}",
        )
    with H.temp_work("se-verify-158b-defaults-") as root:
        loaded = config_mod.load_config(root / "missing.toml")
        H.check(
            loaded.retention == default,
            f"A2 load_config(missing).retention 应等于 RetentionPolicy()，实际 {loaded.retention!r}",
        )
        H.check(
            isinstance(loaded.retention, retention.RetentionPolicy),
            "A2 config.retention 应为 RetentionPolicy 实例",
        )
        # frozen
        try:
            setattr(loaded.retention, "max_runs", 9)
        except (dataclasses.FrozenInstanceError, AttributeError):
            pass
        else:
            raise AssertionError("A2 RetentionPolicy 必须 frozen（赋值应失败）")
        H.check(loaded.retention.max_runs == 0, "A2 frozen 失败后值不应改变")
        # 空 se.toml 也走全默认。
        empty = H.write_text(root / "empty.toml", "")
        H.check(
            config_mod.load_config(empty).retention == default,
            "A1 空 se.toml 的 retention 应为默认",
        )


def _scenario_toml_override() -> None:
    retention, config_mod, _ = _import()
    with H.temp_work("se-verify-158b-toml-") as root:
        path = _write_toml(
            root,
            "\n".join(
                [
                    "[retention]",
                    "enabled = true",
                    "max_age_days = 30",
                    "failed_max_age_days = 7",
                    "max_runs = 5",
                    "max_bytes = 1024",
                    "keep_recent = 2",
                    "archive = true",
                    "",
                ]
            ),
        )
        loaded = config_mod.load_config(path)
        expected = retention.RetentionPolicy(
            enabled=True,
            max_age_days=30,
            failed_max_age_days=7,
            max_runs=5,
            max_bytes=1024,
            keep_recent=2,
            archive=True,
        )
        H.check(
            loaded.retention == expected,
            f"A1 se.toml 覆盖后的 retention 不符：{loaded.retention!r}",
        )
        H.check(
            isinstance(loaded.retention, retention.RetentionPolicy),
            "A1 覆盖后仍是 RetentionPolicy 实例",
        )

        # 只写一项：其余保持默认；0 是合法“关闭该规则”。
        partial = H.write_text(root / "partial.toml", "[retention]\nmax_runs = 3\n")
        loaded = config_mod.load_config(partial)
        H.check(
            loaded.retention == retention.RetentionPolicy(max_runs=3),
            f"A1 局部覆盖应只改 max_runs：{loaded.retention!r}",
        )
        zeros = H.write_text(
            root / "zeros.toml",
            "[retention]\n" + "\n".join(f"{key} = 0" for key in RETENTION_INT_FIELDS) + "\n",
        )
        loaded = config_mod.load_config(zeros)
        H.check(
            all(getattr(loaded.retention, key) == 0 for key in RETENTION_INT_FIELDS),
            "A1 整数项 0 应允许（规则关闭）",
        )
        # bool 项仅接受 bool：false 合法。
        off = H.write_text(root / "off.toml", "[retention]\nenabled = false\narchive = false\n")
        loaded = config_mod.load_config(off)
        H.check(
            loaded.retention.enabled is False and loaded.retention.archive is False,
            "A1 bool 项 false 应合法",
        )


def _error(root: Path, name: str, body: str) -> Exception:
    _, config_mod, _ = _import()
    path = H.write_text(root / f"{name}.toml", body)
    try:
        config_mod.load_config(path)
    except (ValueError, TypeError) as exc:
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"A1 {name} 期望 ValueError/TypeError，实际 {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(f"A1 {name} 应被配置校验拒绝，但 load_config 成功：{body!r}")


def _scenario_bool_validation() -> None:
    with H.temp_work("se-verify-158b-bool-") as root:
        for key in ("enabled", "archive"):
            for raw, label in (
                ("1", "int 1"),
                ("0", "int 0"),
                ('"true"', "string true"),
                ('"false"', "string false"),
            ):
                exc = _error(root, f"{key}-{label.split()[0]}", f"[retention]\n{key} = {raw}\n")
                H.check(
                    f"retention.{key}" in str(exc),
                    f"A1 {key}={raw} 的错误信息应含 retention.{key}，实际 {str(exc)!r}",
                )
        # 合法 bool 不得被误拒。
        _, config_mod, _ = _import()
        path = H.write_text(root / "ok.toml", "[retention]\nenabled = true\narchive = true\n")
        loaded = config_mod.load_config(path)
        H.check(
            loaded.retention.enabled is True and loaded.retention.archive is True,
            "A1 合法 bool 被误拒",
        )


def _scenario_int_validation() -> None:
    with H.temp_work("se-verify-158b-int-") as root:
        for key in RETENTION_INT_FIELDS:
            cases = [
                ("neg", f"[retention]\n{key} = -1\n"),
                ("str", f'[retention]\n{key} = "5"\n'),
                ("bool", f"[retention]\n{key} = true\n"),
                ("float", f"[retention]\n{key} = 1.5\n"),
            ]
            for label, body in cases:
                exc = _error(root, f"{key}-{label}", body)
                H.check(
                    f"retention.{key}" in str(exc),
                    f"A1 {key} 非法值({label}) 错误信息应含 retention.{key}，实际 {str(exc)!r}",
                )


def _scenario_unknown_and_regression() -> None:
    with H.temp_work("se-verify-158b-reg-") as root:
        exc = _error(root, "unknown", "[retention]\nno_such_key = 1\n")
        H.check(
            "retention.no_such_key" in str(exc),
            f"A1 未知 retention 键错误信息应含 retention.no_such_key，实际 {str(exc)!r}",
        )
        # 既有校验不回归。
        for label, body, typename in (
            ("run-zero", "[run]\nmax_concurrency = 0\n", "ValueError"),
            ("run-neg", "[run]\nattempt_limit = -2\n", "ValueError"),
            ("run-bool", "[run]\nmax_concurrency = true\n", "TypeError"),
            ("run-str", '[run]\nmax_concurrency = "3"\n', "TypeError"),
            ("ui-port", "[ui]\nport = 70000\n", "ValueError"),
            ("unknown-section", "[nope]\nx = 1\n", "ValueError"),
        ):
            err = _error(root, label, body)
            H.check(
                err.__class__.__name__ == typename,
                f"A1 既有校验 {label} 期望 {typename}，实际 {type(err).__name__}: {err}",
            )
        # 既有配置节仍可加载。
        _, config_mod, _ = _import()
        ok = H.write_text(
            root / "ok.toml",
            '[run]\nmax_concurrency = 2\nattempt_limit = 4\n[paths]\nruns_dir = "rr"\n',
        )
        loaded = config_mod.load_config(ok)
        H.check(
            loaded.run.max_concurrency == 2 and loaded.run.attempt_limit == 4,
            "A1 既有 [run] 配置应仍可覆盖",
        )
        H.check(loaded.paths.runs_dir == "rr", "A1 既有 [paths] 配置应仍可覆盖")
        H.check(
            loaded.retention == _import()[0].RetentionPolicy(), "A1 未写 [retention] 时仍为默认策略"
        )


def _scenario_exports() -> None:
    retention, _, _ = _import()
    H.check(
        getattr(retention, "PINS_SCHEMA_VERSION", None) == "ops-pins/1",
        f"A2 PINS_SCHEMA_VERSION 应为 ops-pins/1，实际 {getattr(retention, 'PINS_SCHEMA_VERSION', None)!r}",
    )
    for name in ("RetentionPolicy", "pin_run", "unpin_run", "list_pins"):
        H.check(hasattr(retention, name), f"A2 se.retention 包根缺少 {name}")
    exported = set(getattr(retention, "__all__", ()) or ())
    for name in ("RetentionPolicy", "PINS_SCHEMA_VERSION", "pin_run", "unpin_run", "list_pins"):
        H.check(name in exported, f"A2 se.retention.__all__ 应含 {name}，实际 {sorted(exported)!r}")
    H.check(
        callable(retention.pin_run)
        and callable(retention.unpin_run)
        and callable(retention.list_pins),
        "A2 pin 系列应为可调用",
    )
    H.check(
        Path(retention.__file__).resolve().is_relative_to((H.REPO / "src").resolve()),
        "A2 se.retention 应来自当前 worktree",
    )


def _pins_path(runs_dir: Path) -> Path:
    return runs_dir.resolve().parent / ".se" / "pins.json"


def _scenario_pin_basic() -> None:
    retention, _, _ = _import()
    with H.temp_work("se-verify-158b-pin-") as root:
        runs_dir = root / "runs"
        run_dir = H.make_run(runs_dir, "run-a")
        other = H.make_run(runs_dir, "run-b")
        run_snapshot = H.snapshot_tree(run_dir)
        other_snapshot = H.snapshot_tree(other)
        pin = retention.pin_run(
            runs_dir,
            "run-a",
            reason="保留给审计",
            now="2026-05-01T10:00:00+08:00",
        )
        pins_file = _pins_path(runs_dir)
        H.check(pins_file.is_file(), f"A3 pins 应存于 <ops_dir>/pins.json = {pins_file}")
        H.check(
            pins_file.parent == (runs_dir.resolve().parent / ".se"),
            "A3 pins 必须在 ops_dir（.se），不能在 .se/ops",
        )
        H.check(not (run_dir / "pins.json").exists(), "A3 pins 不得写进 run 目录")
        payload = H.read_json(pins_file)
        H.check(
            set(payload) == {"schema_version", "pins"},
            f"A3 pins.json 顶层字段应为 schema_version/pins：{sorted(payload)}",
        )
        H.check(
            payload["schema_version"] == "ops-pins/1",
            f"A3 pins schema_version 错误：{payload['schema_version']!r}",
        )
        entries = payload["pins"]
        H.check(list(entries) == ["run-a"], f"A3 pins 应只有 run-a：{list(entries)}")
        entry = entries["run-a"]
        H.check(
            set(entry) == {"reason", "pinned_at"},
            f"A3 pin 条目字段应为 reason/pinned_at：{sorted(entry)}",
        )
        H.check(entry["reason"] == "保留给审计", f"A3 reason 未持久化：{entry['reason']!r}")
        H.check(
            entry["pinned_at"] == "2026-05-01T02:00:00Z",
            f"A3 pinned_at 应为 UTC ISO：{entry['pinned_at']!r}",
        )
        H.check(
            pin["run_id"] == "run-a" and pin["reason"] == "保留给审计",
            f"A3 pin_run 返回值异常：{pin!r}",
        )
        H.check(pin["pinned_at"] == "2026-05-01T02:00:00Z", f"A3 返回 pinned_at 异常：{pin!r}")
        H.check(
            H.list_tmp_files(pins_file.parent) == [],
            f"A3 pins.json 原子写后不应残留 tmp：{H.list_tmp_files(pins_file.parent)}",
        )
        H.assert_snapshot_unchanged(
            run_snapshot, H.snapshot_tree(run_dir), "A3 pin 不得修改 run 目录"
        )
        H.assert_snapshot_unchanged(
            other_snapshot, H.snapshot_tree(other), "A3 pin 不得修改其它 run"
        )

        # 审计：retention.pin，actor=cli，details 含 run_id/reason。
        audit = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(len(audit) == 1, f"A3 pin 应写一条审计，实际 {len(audit)}：{audit!r}")
        record = audit[0]
        H.check(
            record["event"] == "retention.pin",
            f"A3 审计事件应为 retention.pin：{record['event']!r}",
        )
        H.check(record["actor"] == "cli", f"A3 pin 审计 actor 应为 cli：{record['actor']!r}")
        H.check(record["run_id"] == "run-a", f"A3 pin 审计 run_id 应为 run-a：{record['run_id']!r}")
        H.check(
            record["details"].get("run_id") == "run-a",
            f"A3 pin 审计 details 缺 run_id：{record['details']!r}",
        )
        H.check(
            record["details"].get("reason") == "保留给审计",
            f"A3 pin 审计 details 缺 reason：{record['details']!r}",
        )
        H.check(
            record.get("schema_version") == "ops-audit/1",
            "A3 pin 审计应经 se.ops.append_audit（schema_version=ops-audit/1）",
        )

        # list_pins 值正确且是副本。
        listed = retention.list_pins(runs_dir)
        H.check(list(listed) == ["run-a"], f"A3 list_pins 应返回 run-a：{listed!r}")
        H.check(listed["run-a"]["reason"] == "保留给审计", "A3 list_pins reason 错误")
        listed["run-a"]["reason"] = "被调用方篡改"
        listed["run-x"] = {"reason": "x", "pinned_at": "x"}
        again = retention.list_pins(runs_dir)
        H.check(
            list(again) == ["run-a"] and again["run-a"]["reason"] == "保留给审计",
            "A3 list_pins 应返回副本（调用方改动不生效）",
        )

        # 默认 reason=None、now=None 可生成 pinned_at；再 pin 已存在 run 仍为一条。
        second = retention.pin_run(
            runs_dir, "run-b", now=datetime(2026, 5, 2, 0, 0, tzinfo=timezone.utc)
        )
        H.check(second["reason"] is None, f"A3 reason=None 应保持 None：{second['reason']!r}")
        H.check(
            second["pinned_at"] == "2026-05-02T00:00:00Z",
            f"A3 datetime now 归一化错误：{second['pinned_at']!r}",
        )
        listed = retention.list_pins(runs_dir)
        H.check(
            list(listed) == ["run-a", "run-b"], f"A3 list_pins 应按 run_id 排序：{list(listed)}"
        )

        # 重复 pin：仍一条；更新 reason 生效；pinned_at 保留或更新均可。
        before_count = len(H.read_jsonl(root / ".se" / "audit.jsonl"))
        repin = retention.pin_run(runs_dir, "run-a", reason="新理由", now="2026-05-03T00:00:00Z")
        payload = H.read_json(pins_file)
        H.check(
            list(payload["pins"]) == ["run-a", "run-b"],
            f"A3 重复 pin 后仍应只有两条：{list(payload['pins'])}",
        )
        H.check(
            payload["pins"]["run-a"]["reason"] == "新理由",
            f"A3 重复 pin 应更新 reason：{payload['pins']['run-a']!r}",
        )
        H.check(
            payload["pins"]["run-a"]["pinned_at"]
            in {"2026-05-01T02:00:00Z", "2026-05-03T00:00:00Z"},
            f"A3 重复 pin pinned_at 异常：{payload['pins']['run-a']!r}",
        )
        H.check(repin["run_id"] == "run-a", "A3 重复 pin 返回值 run_id 错误")
        H.check(
            len(H.read_jsonl(root / ".se" / "audit.jsonl")) == before_count + 1,
            "A3 重复 pin 每次尝试应记一条 retention.pin 审计",
        )

        # 不带 reason 的重复 pin 不得清掉已有 reason（可选保守断言：保留旧值或 None 都算合法更新，但保持稳定优先）。
        retention.pin_run(runs_dir, "run-a", now="2026-05-04T00:00:00Z")
        payload = H.read_json(pins_file)
        H.check(
            payload["pins"]["run-a"]["reason"] in {"新理由", None},
            f"A3 重复 pin(reason=None) 结果异常：{payload['pins']['run-a']!r}",
        )
        H.assert_snapshot_unchanged(
            run_snapshot, H.snapshot_tree(run_dir), "A3 多次 pin 后 run 目录仍不变"
        )


def _scenario_pin_validation() -> None:
    retention, _, _ = _import()
    with H.temp_work("se-verify-158b-pinvalid-") as root:
        runs_dir = root / "runs"
        H.make_run(runs_dir, "run-ok")
        H.write_text(runs_dir / "plain-file.txt", "not a run dir\n")
        before = H.snapshot_tree(runs_dir)
        bad_ids: list[Any] = [
            "",
            "   ",
            "..",
            "../evil",
            "a/b",
            "a\\b",
            ".",
            ".hidden",
            "nested/run",
        ]
        for bad in bad_ids:
            H.expect_raises(
                (ValueError, FileNotFoundError),
                lambda bad=bad: retention.pin_run(runs_dir, bad),
                f"A3 非法 run_id {bad!r} 应抛 ValueError/FileNotFoundError",
            )
        H.expect_raises(
            (ValueError, FileNotFoundError),
            lambda: retention.pin_run(runs_dir, "missing-run"),
            "A3 不存在的 run 应抛 ValueError/FileNotFoundError",
        )
        H.expect_raises(
            (ValueError, FileNotFoundError),
            lambda: retention.pin_run(runs_dir, "plain-file.txt"),
            "A3 直接普通文件不是 run 目录，应拒绝 pin",
        )
        H.assert_snapshot_unchanged(
            before, H.snapshot_tree(runs_dir), "A3 非法 pin 不得创建/删除 run 目录或文件"
        )
        H.check(not (runs_dir / "evil").exists(), "A3 非法 run_id 不得在 runs_dir 下创建目录")
        H.check(not _pins_path(runs_dir).exists(), "A3 非法 pin 不应写出 pins.json")
        H.check(not (root / ".se").exists(), "A3 非法 pin 不应创建 .se")

        # reason 校验。
        for bad_reason in ["", "   ", "x" * 201]:
            H.expect_raises(
                ValueError,
                lambda bad_reason=bad_reason: retention.pin_run(
                    runs_dir, "run-ok", reason=bad_reason
                ),
                f"A3 非法 reason（len={len(bad_reason)}）应抛 ValueError",
            )
        bad_reason_value: Any = 123
        H.expect_raises(
            (ValueError, TypeError),
            lambda: retention.pin_run(runs_dir, "run-ok", reason=bad_reason_value),
            "A3 非字符串 reason 应抛 ValueError/TypeError",
        )
        H.check(not _pins_path(runs_dir).exists(), "A3 reason 校验失败不应写 pins.json")
        # 200 字符边界合法。
        exact = "理" * 200
        result = retention.pin_run(runs_dir, "run-ok", reason=exact, now="2026-05-01T00:00:00Z")
        H.check(result["reason"] == exact, "A3 200 字符 reason 应合法")
        H.check(
            retention.list_pins(runs_dir)["run-ok"]["reason"] == exact,
            "A3 200 字符 reason 应持久化",
        )


def _scenario_unpin() -> None:
    retention, _, _ = _import()
    with H.temp_work("se-verify-158b-unpin-") as root:
        runs_dir = root / "runs"
        run_dir = H.make_run(runs_dir, "run-u")
        run_snapshot = H.snapshot_tree(run_dir)
        H.check(
            retention.unpin_run(runs_dir, "run-u") is False, "A4 未 pin 的 run unpin 应返回 False"
        )
        H.check(not (root / ".se" / "audit.jsonl").exists(), "A4 unpin 不存在项不应写审计")
        H.check(not _pins_path(runs_dir).exists(), "A4 未 pin 时 unpin 不应创建 pins.json")

        retention.pin_run(runs_dir, "run-u", reason="temporary", now="2026-05-01T00:00:00Z")
        audit_before = len(H.read_jsonl(root / ".se" / "audit.jsonl"))
        H.check(
            retention.unpin_run(runs_dir, "run-u") is True, "A4 已 pin 的 run unpin 应返回 True"
        )
        H.check(
            retention.list_pins(runs_dir) == {},
            f"A4 unpin 后 list_pins 应为空：{retention.list_pins(runs_dir)!r}",
        )
        audit = H.read_jsonl(root / ".se" / "audit.jsonl")
        H.check(len(audit) == audit_before + 1, "A4 unpin 成功应追加一条审计")
        last = audit[-1]
        H.check(
            last["event"] == "retention.unpin",
            f"A4 unpin 审计事件应为 retention.unpin：{last['event']!r}",
        )
        H.check(last["actor"] == "cli", f"A4 unpin 审计 actor 应为 cli：{last['actor']!r}")
        H.check(last["run_id"] == "run-u", f"A4 unpin 审计 run_id 应为 run-u：{last['run_id']!r}")
        H.check(
            H.read_json(_pins_path(runs_dir))["pins"] == {},
            "A4 unpin 后 pins.json 应持久化为空对象",
        )

        count = len(H.read_jsonl(root / ".se" / "audit.jsonl"))
        H.check(retention.unpin_run(runs_dir, "run-u") is False, "A4 再次 unpin 应返回 False")
        H.check(
            len(H.read_jsonl(root / ".se" / "audit.jsonl")) == count,
            "A4 不存在项 unpin 不应追加审计",
        )
        for bad in ["", "..", "../x", "a/b", "a\\b", ".hidden"]:
            H.expect_raises(
                ValueError,
                lambda bad=bad: retention.unpin_run(runs_dir, bad),
                f"A4 非法 run_id {bad!r} unpin 应抛 ValueError",
            )
        H.assert_snapshot_unchanged(
            run_snapshot, H.snapshot_tree(run_dir), "A4 pin/unpin 不应触碰 run 目录"
        )


def _scenario_list_pins_failsafe() -> None:
    retention, _, _ = _import()
    with H.temp_work("se-verify-158b-list-") as root:
        runs_dir = root / "runs"
        runs_dir.mkdir(parents=True)
        H.check(retention.list_pins(runs_dir) == {}, "A4 缺失 pins.json 应返回 {}")
        H.check(not (root / ".se").exists(), "A4 缺失 pins.json 时 list_pins 不应创建 .se")

        pins_file = _pins_path(runs_dir)
        pins_file.parent.mkdir(parents=True, exist_ok=True)
        corrupt_cases = {
            "bad-json": "{not json",
            "not-object": json.dumps(["pins"]),
            "wrong-schema": json.dumps({"schema_version": "ops-pins/9", "pins": {}}),
            "pins-not-object": json.dumps({"schema_version": "ops-pins/1", "pins": []}),
            "entry-not-object": json.dumps(
                {"schema_version": "ops-pins/1", "pins": {"run-a": "x"}}
            ),
            "entry-no-pinned-at": json.dumps(
                {"schema_version": "ops-pins/1", "pins": {"run-a": {"reason": "x"}}}
            ),
            "no-schema": json.dumps({"pins": {}}),
        }
        for label, text in corrupt_cases.items():
            pins_file.write_text(text, encoding="utf-8")
            H.expect_raises(
                ValueError,
                lambda: retention.list_pins(runs_dir),
                f"A4 损坏 pins.json（{label}）应抛 ValueError（fail-safe，不得当空 pins）",
            )
            H.expect_raises(
                ValueError,
                lambda: retention.plan_retention(runs_dir),
                f"A4 损坏 pins.json（{label}）时 plan_retention 也必须 fail-safe 抛 ValueError，不得继续清理",
            )


SCENARIOS = [
    ("A1/A2 默认值 + frozen + load_config(missing)", _scenario_defaults),
    ("A1 se.toml 覆盖 + 0/false 关闭规则", _scenario_toml_override),
    ("A1 bool 字段只收 bool", _scenario_bool_validation),
    ("A1 整数项非负 int 校验（含错误含 retention.<key>）", _scenario_int_validation),
    ("A1 未知键 + 既有配置校验不回归", _scenario_unknown_and_regression),
    ("A2 se.retention 包根导出", _scenario_exports),
    ("A3 pin 落盘/原子/审计/幂等/list 副本", _scenario_pin_basic),
    ("A3 pin 的 run_id/reason 校验与不触碰 run", _scenario_pin_validation),
    ("A4 unpin 语义 + 审计 + 非法 run_id", _scenario_unpin),
    ("A4 list_pins 缺失→{}、损坏 fail-safe", _scenario_list_pins_failsafe),
]


def main() -> int:
    return H.run_scenarios("#158b", SCENARIOS)


if __name__ == "__main__":
    raise SystemExit(main())
