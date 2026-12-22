#!/usr/bin/env python3
"""#62 se-gc 独立黑盒验证（D-098，仅标准库 + 真实 CLI 子进程）。

通过 ``python -m se gc ...``（``PYTHONPATH=<worktree>/src``，cwd 为系统临时目录）
验收 ``docs/spec-infra.md`` §1.4、``docs/spec-doc-contracts.md`` §11.4、
``docs/spec-evaluation.md`` §6.5、``docs/spec-runtime.md`` 清理、``CLAUDE.md`` 与
BACKLOG #62：

1. 参数：``se gc [--runs-dir <path>] (--older-than <duration> | --all-sealed)
   [--dry-run] [--yes] [--json]``；互斥/必填由 argparse 以退出 2 拒绝；
   ``--older-than`` 严格匹配 ``^[1-9][0-9]*[dhm]$``；默认/相对/绝对 runs-dir；
   拒绝含 ``..`` 路径。
2. 模式：``--dry-run``（即使同时 ``--yes``）不删除且退出 0；``--yes`` 无 dry-run
   实际删除；二者皆无时打印计划退出 2 不删除。
3. 安全边界：只处理直接子目录、不递归、不跟随 symlink/junction、不动普通文件；
   只删 ``manifest.sealed_at`` 非空合法 ISO + ``state.status`` ∈ {completed, failed}
   （且满足年龄）的整 run 目录；未封存永不删；损坏 run 跳过并最终退出 1，其余
   合法候选继续删除；整棵 run 树（artifacts/targets/evaluations/acceptances 等）
   一并移除；``.se/worktrees/`` 始终不动；删除失败退出 1。
4. JSON：stdout 为单一 JSON 对象，精确形状
   ``{"dry_run":bool,"deleted":[str],"skipped":[{"run_id":str,"reason":非空str}]}``。
5. 非删除调用不修改任何文件字节 / mtime；不访问网络，不使用真实 key。

歧义裁决（脚本内固定，作为验收契约）：
- dry-run 的 ``deleted`` 是「计划删除的 run-id 列表」；实际删除时是「已删除的
  run-id 列表」；``dry_run`` 分别为 true / false。
- 缺少 ``--yes`` 且未给 ``--dry-run`` 时退出 2 且绝不删除；``--json`` 输出允许
  两种自洽形态之一：(A) ``dry_run=false, deleted=[]`` 或
  (B) ``dry_run=true, deleted=计划删除列表``；两者都必须报告 skipped。
- 发现损坏 run（缺/坏/非对象 manifest 或 state、非法 sealed_at、已 sealed 但
  state.status 非终态）时退出 1，dry-run 同样退出 1（退出码表：1 = 删除失败或
  发现损坏 run）。
- ``--runs-dir`` 不存在：规范未固定；接受干净的退出 1/2（有错误输出），或退出 0
  且空结果（JSON 形状合法）。无论哪种都不得创建目录或删除任何东西。
- 直接子目录缺 manifest/state 视为损坏 run：跳过并退出 1；其嵌套内容绝不递归删除。

当前 #62 未实现（无 ``gc`` 子命令）时本脚本失败退出 1。所有夹具仅建在临时目录。
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CREATED_AT = "2026-12-20T00:00:00Z"
OLD_SEALED_AT = "2000-01-01T00:00:00Z"
FUTURE_SEALED_AT = "2099-01-01T00:00:00Z"
_ABSENT = object()

REPORT_KEYS = {"dry_run", "deleted", "skipped"}
SKIP_KEYS = {"run_id", "reason"}


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _clip(value: Any, limit: int = 900) -> str:
    return " ".join(str(value).split())[:limit]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, payload: Any) -> None:
    _write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _rid(tag: str) -> str:
    return f"20261220T000000000000Z-{tag}"


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_run(
    run_dir: Path,
    *,
    state_status: Any = "completed",
    sealed_at: Any = OLD_SEALED_AT,
    include_manifest: bool = True,
    include_state: bool = True,
    omit_status: bool = False,
    tree: bool = True,
) -> None:
    """Write a run fixture; ``sealed_at=_ABSENT`` omits the manifest key."""
    run_dir.mkdir(parents=True, exist_ok=True)
    run_id = run_dir.name
    if include_manifest:
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "created_at": CREATED_AT,
            "idea": f"ticket-62 fixture for {run_id}",
        }
        if sealed_at is not _ABSENT:
            manifest["sealed_at"] = sealed_at
        _write_json(run_dir / "manifest.json", manifest)
    if include_state:
        state: dict[str, Any] = {"run_id": run_id, "seq": 1}
        if not omit_status:
            state["status"] = state_status
        _write_json(run_dir / "state.json", state)
    if tree:
        _write(run_dir / "artifacts" / "proposal.md", f"# Proposal {run_id}\n")
        _write(run_dir / "artifacts" / "CHANGELOG.md", f"# Changelog\n\n## [{run_id}]\n")
        _write_json(run_dir / "targets" / "goal.json", {"goal": "gc"})
        _write_json(run_dir / "evaluations" / "eval-0001" / "decision.json", {"outcome": "pass"})
        _write_json(run_dir / "acceptances" / "acceptance-0001.json", {"accepted": True})
        _write_json(run_dir / "control" / "rejected" / "entry.json", {"rejected": True})
        _write(run_dir / "logs" / "run.log", "log line\n")


def _file_state(path: Path) -> tuple[int, bytes]:
    return (path.stat().st_mtime_ns, path.read_bytes())


# ---------------------------------------------------------------------------
# snapshots (bytes + mtime; never follow links/junctions)
# ---------------------------------------------------------------------------


def _snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    root = Path(root)
    entries: dict[str, tuple[Any, ...]] = {}
    if not root.exists() and not root.is_symlink():
        return {"<missing>": ("missing",)}

    def visit(path: Path, rel: str) -> None:
        st = path.lstat()
        reparse = bool(getattr(st, "st_file_attributes", 0) & 0x400)
        if stat.S_ISLNK(st.st_mode) or reparse:
            target = ""
            try:
                target = os.readlink(path)
            except OSError:
                pass
            entries[rel] = ("link", st.st_mtime_ns, target)
            return
        if stat.S_ISDIR(st.st_mode):
            entries[rel] = ("dir", st.st_mtime_ns)
            with os.scandir(path) as iterator:
                children = sorted(iterator, key=lambda item: item.name)
            for child in children:
                child_rel = child.name if rel == "." else f"{rel}/{child.name}"
                visit(Path(child.path), child_rel)
            return
        if stat.S_ISREG(st.st_mode):
            entries[rel] = ("file", st.st_mtime_ns, st.st_size, path.read_bytes())
            return
        entries[rel] = ("other", st.st_mtime_ns, st.st_size)

    visit(root, ".")
    return entries


def _snapshot_diff(before: Mapping[str, Any], after: Mapping[str, Any], limit: int = 8) -> str:
    keys = sorted(set(before) | set(after))
    changed = [key for key in keys if before.get(key) != after.get(key)]
    return ", ".join(changed[:limit]) if changed else ""


def _assert_snapshot_unchanged(root: Path, before: Mapping[str, Any], label: str) -> None:
    after = _snapshot(root)
    if before != after:
        raise AssertionError(f"{label}: 文件系统被修改，变更: {_snapshot_diff(before, after)}")


def _make_dir_link(link: Path, target: Path) -> bool:
    try:
        os.symlink(target, link, target_is_directory=True)
        if os.path.lexists(link):
            return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0 and os.path.lexists(link):
            return True
    return False


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    for key in (
        "SE_PROVIDER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
    ):
        env.pop(key, None)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), existing or "") if part)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "se", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _gc(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run_cli(cwd, "gc", *args)


def _no_traceback(proc: subprocess.CompletedProcess[str], label: str) -> None:
    marker = "Traceback (most recent call last)"
    if marker in proc.stdout or marker in proc.stderr:
        raise AssertionError(f"{label}: CLI 输出含 traceback; stderr={_clip(proc.stderr)!r}")


def _combined(proc: subprocess.CompletedProcess[str]) -> str:
    return f"{proc.stdout}\n{proc.stderr}".strip()


def _assert_gc_known(proc: subprocess.CompletedProcess[str], label: str) -> None:
    """Guard exit-2 assertions against a build where `gc` is simply unknown."""
    text = f"{proc.stdout}\n{proc.stderr}"
    if re.search(r"invalid choice:\s*['\"]gc['\"]", text):
        raise AssertionError(f"{label}: gc 子命令未被识别; output={_clip(text)!r}")


def _assert_ok(proc: subprocess.CompletedProcess[str], label: str) -> None:
    _no_traceback(proc, label)
    if proc.returncode != 0:
        raise AssertionError(
            f"{label}: 期望退出 0，实际 {proc.returncode}; "
            f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
        )


def _assert_cli_error(
    proc: subprocess.CompletedProcess[str],
    label: str,
    *,
    allowed: tuple[int, ...] = (1, 2),
    exact: int | None = None,
) -> None:
    _no_traceback(proc, label)
    _assert_gc_known(proc, label)
    if exact is not None:
        if proc.returncode != exact:
            raise AssertionError(
                f"{label}: 期望退出 {exact}，实际 {proc.returncode}; "
                f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
            )
    elif proc.returncode not in allowed:
        raise AssertionError(
            f"{label}: 期望退出 {allowed}，实际 {proc.returncode}; "
            f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
        )
    if not _combined(proc):
        raise AssertionError(f"{label}: 缺少清晰错误信息")


def _parse_report(proc: subprocess.CompletedProcess[str], label: str) -> dict[str, Any]:
    _no_traceback(proc, label)
    _assert_gc_known(proc, label)
    raw = proc.stdout.strip()
    if not raw:
        raise AssertionError(f"{label}: --json stdout 为空; stderr={_clip(proc.stderr)!r}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"{label}: --json stdout 不是单一 JSON 对象: {exc}; stdout={_clip(raw)!r}"
        ) from exc
    if not isinstance(data, dict):
        raise AssertionError(f"{label}: JSON 顶层应为 object，实际 {type(data).__name__}")
    if set(data) != REPORT_KEYS:
        raise AssertionError(f"{label}: JSON 键应为 {sorted(REPORT_KEYS)}，实际 {sorted(data)}")
    if type(data["dry_run"]) is not bool:
        raise AssertionError(
            f"{label}: dry_run 应为 bool，实际 {type(data['dry_run']).__name__}: {data['dry_run']!r}"
        )
    deleted = data["deleted"]
    if not isinstance(deleted, list) or not all(isinstance(item, str) and item for item in deleted):
        raise AssertionError(f"{label}: deleted 应为非空字符串列表，实际 {deleted!r}")
    if len(set(deleted)) != len(deleted):
        raise AssertionError(f"{label}: deleted 含重复 run_id: {deleted!r}")
    skipped = data["skipped"]
    if not isinstance(skipped, list):
        raise AssertionError(f"{label}: skipped 应为 list，实际 {type(skipped).__name__}")
    for index, item in enumerate(skipped):
        if not isinstance(item, dict):
            raise AssertionError(f"{label}: skipped[{index}] 应为 object，实际 {item!r}")
        if set(item) != SKIP_KEYS:
            raise AssertionError(
                f"{label}: skipped[{index}] 键应为 {sorted(SKIP_KEYS)}，实际 {sorted(item)}"
            )
        if not isinstance(item["run_id"], str) or not item["run_id"].strip():
            raise AssertionError(f"{label}: skipped[{index}].run_id 非法: {item['run_id']!r}")
        if not isinstance(item["reason"], str) or not item["reason"].strip():
            raise AssertionError(
                f"{label}: skipped[{index}].reason 应为非空字符串: {item['reason']!r}"
            )
    return data


def _skipped_map(data: Mapping[str, Any], label: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in data["skipped"]:
        run_id = item["run_id"]
        if run_id in result:
            raise AssertionError(f"{label}: skipped 含重复 run_id {run_id!r}")
        result[run_id] = item["reason"]
    return result


def _listed_with_description(help_text: str, name: str) -> bool:
    return re.search(rf"(?m)^\s+(?:se\s+)?{re.escape(name)}\s+\S", help_text) is not None


# ---------------------------------------------------------------------------
# cases
# ---------------------------------------------------------------------------


def case_help_lists_gc_and_existing_commands() -> None:
    proc = _run_cli(REPO, "--help")
    _assert_ok(proc, "se --help")
    for name in ("run", "check", "seal", "gc"):
        if not _listed_with_description(proc.stdout, name):
            raise AssertionError(
                f"se --help 未列出带描述的 {name!r}; stdout={_clip(proc.stdout)!r}"
            )
    gc_help = _run_cli(REPO, "gc", "--help")
    _assert_ok(gc_help, "se gc --help")
    text = gc_help.stdout.lower()
    for flag in ("--runs-dir", "--older-than", "--all-sealed", "--dry-run", "--yes", "--json"):
        if flag not in text:
            raise AssertionError(f"se gc --help 缺少 {flag}; stdout={_clip(gc_help.stdout)!r}")
    if "gc" not in text:
        raise AssertionError(f"se gc --help 输出未提及 gc: {_clip(gc_help.stdout)!r}")
    for name in ("run", "check", "seal"):
        sub_help = _run_cli(REPO, name, "--help")
        _assert_ok(sub_help, f"se {name} --help")


def case_cli_argument_errors_exit2() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-args-") as tmp:
        root = Path(tmp)
        run_id = _rid("args0001")
        _write_run(root / "runs" / run_id, sealed_at=OLD_SEALED_AT)
        before = _snapshot(root)
        commands: list[tuple[str, list[str]]] = [
            ("no-args", []),
            ("only-runs-dir", ["--runs-dir", "runs"]),
            ("runs-dir-yes-missing-group", ["--runs-dir", "runs", "--yes"]),
            ("both-selection-flags", ["--all-sealed", "--older-than", "1d", "--yes"]),
            ("both-flags-dry-run", ["--older-than", "1d", "--all-sealed", "--dry-run"]),
            ("extra-positional", ["--all-sealed", "--yes", "extra"]),
            ("extra-positional-dry-run", ["--all-sealed", "--dry-run", "extra"]),
            ("unknown-option", ["--bogus", "--all-sealed", "--yes"]),
            ("missing-runs-dir-value", ["--all-sealed", "--yes", "--runs-dir"]),
            ("missing-older-than-value", ["--older-than", "--yes"]),
        ]
        for label, args in commands:
            proc = _gc(root, *args)
            _assert_cli_error(proc, label, exact=2)
            _assert_snapshot_unchanged(root, before, label)


def case_duration_valid_units() -> None:
    for duration, tag in (
        ("1d", "d1"),
        ("10d", "d10"),
        ("1h", "h1"),
        ("24h", "h24"),
        ("1m", "m1"),
        ("90m", "m90"),
    ):
        with tempfile.TemporaryDirectory(prefix=f"se-t62-dur-{tag}-") as tmp:
            root = Path(tmp)
            past_id = _rid(f"{tag}p")
            future_id = _rid(f"{tag}f")
            _write_run(root / "runs" / past_id, sealed_at=OLD_SEALED_AT, state_status="completed")
            future_dir = root / "runs" / future_id
            _write_run(future_dir, sealed_at=FUTURE_SEALED_AT, state_status="completed")
            future_before = _snapshot(future_dir)
            proc = _gc(root, "--runs-dir", "runs", "--older-than", duration, "--yes", "--json")
            _assert_ok(proc, f"duration-{duration}")
            data = _parse_report(proc, f"duration-{duration}")
            if data["dry_run"] is not False:
                raise AssertionError(f"duration-{duration}: dry_run 应为 false")
            if set(data["deleted"]) != {past_id}:
                raise AssertionError(
                    f"duration-{duration}: deleted 应为 {[past_id]}，实际 {data['deleted']!r}"
                )
            skipped = _skipped_map(data, f"duration-{duration}")
            if future_id not in skipped:
                raise AssertionError(
                    f"duration-{duration}: 未来 sealed run 应出现在 skipped: {data['skipped']!r}"
                )
            if (root / "runs" / past_id).exists():
                raise AssertionError(f"duration-{duration}: 过去 sealed run 未删除")
            if not future_dir.is_dir():
                raise AssertionError(f"duration-{duration}: 未来 sealed run 被删除")
            _assert_snapshot_unchanged(future_dir, future_before, f"duration-{duration}-future")


def case_duration_invalid_rejected() -> None:
    invalid = [
        "0d",
        "0h",
        "0m",
        "-1d",
        "+1d",
        "1",
        "d",
        "1s",
        "1w",
        "1.5d",
        "1D",
        "1M",
        "01d",
        "",
        " 1d",
        "1d ",
        "1d2h",
        "d1",
    ]
    with tempfile.TemporaryDirectory(prefix="se-t62-baddur-") as tmp:
        root = Path(tmp)
        run_id = _rid("baddur01")
        _write_run(root / "runs" / run_id, sealed_at=OLD_SEALED_AT)
        before = _snapshot(root)
        for value in invalid:
            label = f"invalid-duration-{value!r}"
            proc = _gc(root, "--runs-dir", "runs", "--older-than", value, "--yes")
            _assert_cli_error(proc, label, allowed=(1, 2))
            _assert_snapshot_unchanged(root, before, label)


def case_age_thresholds_d_h_m() -> None:
    thresholds = [
        ("5m", 10 * 60, 30),
        ("2h", 3 * 3600, 10 * 60),
        ("1d", 3 * 24 * 3600, 2 * 3600),
    ]
    for threshold, older_seconds, younger_seconds in thresholds:
        with tempfile.TemporaryDirectory(prefix="se-t62-age-") as tmp:
            root = Path(tmp)
            now = datetime.now(timezone.utc)
            older_id = _rid("older001")
            younger_id = _rid("young001")
            _write_run(
                root / "runs" / older_id,
                sealed_at=_iso_utc(now - timedelta(seconds=older_seconds)),
                state_status="completed",
            )
            younger_dir = root / "runs" / younger_id
            _write_run(
                younger_dir,
                sealed_at=_iso_utc(now - timedelta(seconds=younger_seconds)),
                state_status="completed",
            )
            younger_before = _snapshot(younger_dir)
            proc = _gc(root, "--runs-dir", "runs", "--older-than", threshold, "--yes", "--json")
            label = f"age-{threshold}"
            _assert_ok(proc, label)
            data = _parse_report(proc, label)
            if data["dry_run"] is not False:
                raise AssertionError(f"{label}: dry_run 应为 false")
            if set(data["deleted"]) != {older_id}:
                raise AssertionError(
                    f"{label}: deleted 应为 {[older_id]}，实际 {data['deleted']!r}"
                )
            skipped = _skipped_map(data, label)
            if younger_id not in skipped:
                raise AssertionError(f"{label}: 未到龄 sealed run 应被跳过: {data['skipped']!r}")
            if (root / "runs" / older_id).exists():
                raise AssertionError(f"{label}: 到龄 sealed run 未删除")
            if not younger_dir.is_dir():
                raise AssertionError(f"{label}: 未到龄 sealed run 被删除")
            _assert_snapshot_unchanged(younger_dir, younger_before, f"{label}-younger")


def case_older_than_timezone_offsets() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-tz-") as tmp:
        root = Path(tmp)
        now = datetime.now(timezone.utc)
        older_id = _rid("tzold001")
        younger_id = _rid("tzyng001")
        older_local = (now - timedelta(minutes=10)).astimezone(timezone(timedelta(hours=8)))
        younger_local = (now - timedelta(seconds=30)).astimezone(timezone(timedelta(hours=-8)))
        older_iso = older_local.isoformat(timespec="seconds")
        younger_iso = younger_local.isoformat(timespec="seconds")
        if not older_iso.endswith("+08:00") or not younger_iso.endswith("-08:00"):
            raise AssertionError(f"夹具时区格式异常: {older_iso!r} {younger_iso!r}")
        _write_run(root / "runs" / older_id, sealed_at=older_iso, state_status="completed")
        younger_dir = root / "runs" / younger_id
        _write_run(younger_dir, sealed_at=younger_iso, state_status="completed")
        younger_before = _snapshot(younger_dir)
        proc = _gc(root, "--runs-dir", "runs", "--older-than", "5m", "--yes", "--json")
        _assert_ok(proc, "timezone")
        data = _parse_report(proc, "timezone")
        if data["dry_run"] is not False:
            raise AssertionError("timezone: dry_run 应为 false")
        if set(data["deleted"]) != {older_id}:
            raise AssertionError(
                f"timezone: 应按真实时刻比较并只删除 {older_id}，实际 {data['deleted']!r}"
            )
        skipped = _skipped_map(data, "timezone")
        if younger_id not in skipped:
            raise AssertionError(f"timezone: {younger_id} 应被跳过: {data['skipped']!r}")
        if (root / "runs" / older_id).exists():
            raise AssertionError("timezone: 过去 sealed run 未删除")
        _assert_snapshot_unchanged(younger_dir, younger_before, "timezone-younger")


def case_default_and_se_toml_runs_dir() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-default-") as tmp:
        root = Path(tmp)
        run_id = _rid("def00001")
        _write_run(root / "runs" / run_id, sealed_at=OLD_SEALED_AT)
        proc = _gc(root, "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "default-runs")
        data = _parse_report(proc, "default-runs")
        if set(data["deleted"]) != {run_id}:
            raise AssertionError(f"default-runs: deleted 不符: {data['deleted']!r}")
        if (root / "runs" / run_id).exists():
            raise AssertionError("default-runs: 默认 runs/ 中 sealed run 未删除")

    with tempfile.TemporaryDirectory(prefix="se-t62-toml-") as tmp:
        root = Path(tmp)
        _write(root / "se.toml", '[paths]\nruns_dir = "state/runs"\n')
        cfg_id = _rid("cfg00001")
        decoy_id = _rid("dec00001")
        _write_run(root / "state" / "runs" / cfg_id, sealed_at=OLD_SEALED_AT)
        decoy_dir = root / "runs" / decoy_id
        _write_run(decoy_dir, sealed_at=OLD_SEALED_AT)
        decoy_before = _snapshot(decoy_dir)
        proc = _gc(root, "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "se-toml-runs")
        data = _parse_report(proc, "se-toml-runs")
        if set(data["deleted"]) != {cfg_id}:
            raise AssertionError(
                f"se-toml-runs: 应只删除配置目录中的 {cfg_id}，实际 {data['deleted']!r}"
            )
        if (root / "state" / "runs" / cfg_id).exists():
            raise AssertionError("se-toml-runs: 配置 runs_dir 中 sealed run 未删除")
        if not decoy_dir.is_dir():
            raise AssertionError("se-toml-runs: 误删默认 runs/ 诱饵")
        _assert_snapshot_unchanged(decoy_dir, decoy_before, "se-toml-runs-decoy")


def case_runs_dir_override_relative_and_absolute() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-rel-") as tmp:
        root = Path(tmp)
        _write(root / "se.toml", '[paths]\nruns_dir = "state/runs"\n')
        cfg_id = _rid("cfg00002")
        rel_id = _rid("rel00002")
        _write_run(root / "state" / "runs" / cfg_id, sealed_at=OLD_SEALED_AT)
        _write_run(root / "alt" / "runs" / rel_id, sealed_at=OLD_SEALED_AT)
        proc = _gc(root, "--runs-dir", "alt/runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "runs-dir-relative")
        data = _parse_report(proc, "runs-dir-relative")
        if set(data["deleted"]) != {rel_id}:
            raise AssertionError(f"runs-dir-relative: deleted 不符: {data['deleted']!r}")
        if (root / "alt" / "runs" / rel_id).exists():
            raise AssertionError("runs-dir-relative: 覆盖目录中的 run 未删除")
        if not (root / "state" / "runs" / cfg_id).is_dir():
            raise AssertionError("runs-dir-relative: 配置目录中的 run 不应被删除")

    with tempfile.TemporaryDirectory(prefix="se-t62-abs-") as tmp:
        root = Path(tmp)
        abs_id = _rid("abs00002")
        abs_runs = root / "elsewhere" / "runs"
        _write_run(abs_runs / abs_id, sealed_at=OLD_SEALED_AT)
        proc = _gc(root, "--runs-dir", str(abs_runs), "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "runs-dir-absolute")
        data = _parse_report(proc, "runs-dir-absolute")
        if set(data["deleted"]) != {abs_id}:
            raise AssertionError(f"runs-dir-absolute: deleted 不符: {data['deleted']!r}")
        if (abs_runs / abs_id).exists():
            raise AssertionError("runs-dir-absolute: 绝对路径 run 未删除")


def case_runs_dir_invalid_paths_and_nonexistent() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-dotdot-") as tmp:
        outer = Path(tmp)
        proj = outer / "proj"
        inside_id = _rid("in000009")
        outside_id = _rid("out00009")
        _write_run(proj / "runs" / inside_id, sealed_at=OLD_SEALED_AT)
        _write_run(outer / "runs" / outside_id, sealed_at=OLD_SEALED_AT)
        before = _snapshot(outer)
        bad_paths = [
            "../runs",
            "runs/../runs",
            str(proj) + os.sep + "runs" + os.sep + ".." + os.sep + "runs",
        ]
        if os.name == "nt":
            bad_paths.append("..\\runs")
        for bad in bad_paths:
            label = f"runs-dir-dotdot-{bad!r}"
            proc = _gc(proj, "--runs-dir", bad, "--all-sealed", "--yes", "--json")
            _assert_cli_error(proc, label, allowed=(1, 2))
            _assert_snapshot_unchanged(outer, before, label)

    with tempfile.TemporaryDirectory(prefix="se-t62-notdir-") as tmp:
        root = Path(tmp)
        not_dir = root / "runs-file"
        _write(not_dir, "not a directory\n")
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs-file", "--all-sealed", "--yes", "--json")
        _assert_cli_error(proc, "runs-dir-not-a-directory", allowed=(1, 2))
        _assert_snapshot_unchanged(root, before, "runs-dir-not-a-directory")

    with tempfile.TemporaryDirectory(prefix="se-t62-missingrd-") as tmp:
        root = Path(tmp)
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "missing-runs", "--all-sealed", "--yes", "--json")
        _no_traceback(proc, "runs-dir-nonexistent")
        _assert_gc_known(proc, "runs-dir-nonexistent")
        if proc.returncode == 0:
            data = _parse_report(proc, "runs-dir-nonexistent")
            if data["dry_run"] is not False or data["deleted"] != [] or data["skipped"] != []:
                raise AssertionError(
                    "runs-dir-nonexistent: 空结果应 dry_run=false deleted=[] skipped=[]，"
                    f"实际 {data!r}"
                )
        elif proc.returncode in (1, 2):
            if not _combined(proc):
                raise AssertionError("runs-dir-nonexistent: 非零退出缺少错误信息")
        else:
            raise AssertionError(
                f"runs-dir-nonexistent: 非预期退出码 {proc.returncode}; "
                f"stdout={_clip(proc.stdout)!r} stderr={_clip(proc.stderr)!r}"
            )
        if (root / "missing-runs").exists():
            raise AssertionError("runs-dir-nonexistent: 不应创建不存在的 runs-dir")
        _assert_snapshot_unchanged(root, before, "runs-dir-nonexistent")


def case_dry_run_human_prints_plan_and_no_delete() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-dryhuman-") as tmp:
        root = Path(tmp)
        cand_id = _rid("cand0010")
        unsealed_id = _rid("unse0010")
        _write_run(root / "runs" / cand_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        _write_run(root / "runs" / unsealed_id, sealed_at=None, state_status="completed")
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--dry-run")
        _assert_ok(proc, "dry-run-human")
        output = _combined(proc)
        for run_id in (cand_id, unsealed_id):
            if run_id not in output:
                raise AssertionError(
                    f"dry-run-human: 输出未列出 {run_id}; output={_clip(output)!r}"
                )
        if not (root / "runs" / cand_id).is_dir():
            raise AssertionError("dry-run-human: dry-run 删除了候选 run")
        _assert_snapshot_unchanged(root, before, "dry-run-human")


def case_dry_run_wins_over_yes() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-dryyes-") as tmp:
        root = Path(tmp)
        run_id = _rid("dry0011")
        run_dir = root / "runs" / run_id
        _write_run(run_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        before = _snapshot(root)
        proc1 = _gc(root, "--runs-dir", "runs", "--all-sealed", "--dry-run", "--yes", "--json")
        _assert_ok(proc1, "dry-run-yes-json")
        data = _parse_report(proc1, "dry-run-yes-json")
        if data["dry_run"] is not True:
            raise AssertionError("dry-run-yes-json: dry_run 应为 true")
        if set(data["deleted"]) != {run_id}:
            raise AssertionError(
                f"dry-run-yes-json: deleted 应为计划候选 {[run_id]}，实际 {data['deleted']!r}"
            )
        if not run_dir.is_dir():
            raise AssertionError("dry-run-yes-json: 同时给 --yes 时仍不得删除")
        _assert_snapshot_unchanged(root, before, "dry-run-yes-json")
        proc2 = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--dry-run")
        _assert_ok(proc2, "dry-run-yes-human")
        if not run_dir.is_dir():
            raise AssertionError("dry-run-yes-human: 参数顺序变化后仍不得删除")
        _assert_snapshot_unchanged(root, before, "dry-run-yes-human")


def case_delete_all_sealed_whole_tree() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-delete-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        completed_id = _rid("delc0012")
        failed_id = _rid("delf0012")
        future_id = _rid("delfut12")
        unsealed_id = _rid("unse0012")
        _write_run(runs / completed_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        _write_run(runs / failed_id, sealed_at=OLD_SEALED_AT, state_status="failed")
        _write_run(runs / future_id, sealed_at=FUTURE_SEALED_AT, state_status="completed")
        unsealed_dir = runs / unsealed_id
        _write_run(unsealed_dir, sealed_at=None, state_status="completed")
        unsealed_before = _snapshot(unsealed_dir)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "delete-all-sealed")
        data = _parse_report(proc, "delete-all-sealed")
        if data["dry_run"] is not False:
            raise AssertionError("delete-all-sealed: dry_run 应为 false")
        if set(data["deleted"]) != {completed_id, failed_id, future_id}:
            raise AssertionError(f"delete-all-sealed: deleted 不符: {data['deleted']!r}")
        skipped = _skipped_map(data, "delete-all-sealed")
        if unsealed_id not in skipped:
            raise AssertionError(f"delete-all-sealed: 未封存 run 应跳过: {data['skipped']!r}")
        for run_id in (completed_id, failed_id, future_id):
            if (runs / run_id).exists():
                raise AssertionError(f"delete-all-sealed: 整 run 目录未删除: {run_id}")
        if not runs.is_dir():
            raise AssertionError("delete-all-sealed: runs-dir 本身不应被删除")
        if not unsealed_dir.is_dir():
            raise AssertionError("delete-all-sealed: 未封存 run 被删除")
        _assert_snapshot_unchanged(unsealed_dir, unsealed_before, "delete-all-sealed-unsealed")


def case_human_delete_success() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-human-") as tmp:
        root = Path(tmp)
        run_id = _rid("human013")
        run_dir = root / "runs" / run_id
        _write_run(run_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes")
        _assert_ok(proc, "human-delete")
        if run_dir.exists():
            raise AssertionError("human-delete: 候选 run 未删除")
        if not _combined(proc):
            raise AssertionError("human-delete: 应打印删除结果")


def case_missing_yes_human_plan_exit2() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-noyes-h-") as tmp:
        root = Path(tmp)
        cand_id = _rid("cand0014")
        unsealed_id = _rid("unse0014")
        _write_run(root / "runs" / cand_id, sealed_at=OLD_SEALED_AT)
        _write_run(root / "runs" / unsealed_id, sealed_at="", state_status="failed")
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed")
        _assert_cli_error(proc, "missing-yes-human", exact=2)
        if cand_id not in _combined(proc):
            raise AssertionError(
                f"missing-yes-human: 应打印计划（含 {cand_id}）; output={_clip(_combined(proc))!r}"
            )
        if not (root / "runs" / cand_id).is_dir():
            raise AssertionError("missing-yes-human: 缺 --yes 却删除了 run")
        _assert_snapshot_unchanged(root, before, "missing-yes-human")


def case_missing_yes_json_shape_exit2() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-noyes-j-") as tmp:
        root = Path(tmp)
        cand_id = _rid("cand0015")
        unsealed_id = _rid("unse0015")
        _write_run(root / "runs" / cand_id, sealed_at=OLD_SEALED_AT)
        _write_run(root / "runs" / unsealed_id, sealed_at=None, state_status="completed")
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--json")
        _assert_cli_error(proc, "missing-yes-json", exact=2)
        data = _parse_report(proc, "missing-yes-json")
        if data["dry_run"] is False:
            if data["deleted"] != []:
                raise AssertionError(
                    "missing-yes-json: dry_run=false 时 deleted 必须为空（未删除），"
                    f"实际 {data['deleted']!r}"
                )
        else:
            if set(data["deleted"]) != {cand_id}:
                raise AssertionError(
                    "missing-yes-json: dry_run=true 时 deleted 应为计划候选 "
                    f"{[cand_id]}，实际 {data['deleted']!r}"
                )
        skipped = _skipped_map(data, "missing-yes-json")
        if unsealed_id not in skipped:
            raise AssertionError(f"missing-yes-json: 计划应报告 skipped: {data['skipped']!r}")
        if not (root / "runs" / cand_id).is_dir():
            raise AssertionError("missing-yes-json: 缺 --yes 却删除了 run")
        _assert_snapshot_unchanged(root, before, "missing-yes-json")


def case_unsealed_variants_never_deleted() -> None:
    variants: list[tuple[str, Any, Any, bool]] = [
        ("null-completed", None, "completed", False),
        ("empty-failed", "", "failed", False),
        ("absent-completed", _ABSENT, "completed", False),
        ("null-failed", None, "failed", False),
        ("empty-completed", "", "completed", False),
        ("absent-failed", _ABSENT, "failed", False),
    ]
    with tempfile.TemporaryDirectory(prefix="se-t62-unsealed-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        ids: list[str] = []
        for index, (name, sealed, status, _) in enumerate(variants):
            run_id = _rid(f"un{index:02d}0016")
            ids.append(run_id)
            _write_run(runs / run_id, sealed_at=sealed, state_status=status)
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "unsealed-all-sealed")
        data = _parse_report(proc, "unsealed-all-sealed")
        if data["dry_run"] is not False:
            raise AssertionError("unsealed-all-sealed: dry_run 应为 false")
        if data["deleted"] != []:
            raise AssertionError(
                f"unsealed-all-sealed: 未封存 run 永不删，deleted 应为 []，实际 {data['deleted']!r}"
            )
        skipped = _skipped_map(data, "unsealed-all-sealed")
        for run_id in ids:
            if run_id not in skipped:
                raise AssertionError(
                    f"unsealed-all-sealed: 缺少跳过报告 {run_id}: {data['skipped']!r}"
                )
            if not (runs / run_id).is_dir():
                raise AssertionError(f"unsealed-all-sealed: 未封存 run 被删除: {run_id}")
        _assert_snapshot_unchanged(root, before, "unsealed-all-sealed")


def case_unsealed_skipped_under_older_than() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-unsealed-age-") as tmp:
        root = Path(tmp)
        run_id = _rid("unse0017")
        _write_run(root / "runs" / run_id, sealed_at=None, state_status="completed")
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--older-than", "1d", "--yes", "--json")
        _assert_ok(proc, "unsealed-older-than")
        data = _parse_report(proc, "unsealed-older-than")
        if data["deleted"] != []:
            raise AssertionError(f"unsealed-older-than: deleted 应为 []: {data['deleted']!r}")
        if run_id not in _skipped_map(data, "unsealed-older-than"):
            raise AssertionError("unsealed-older-than: 未报告跳过")
        _assert_snapshot_unchanged(root, before, "unsealed-older-than")


def case_corrupt_state_status_variants() -> None:
    variants: list[tuple[str, Any, bool]] = [
        ("running", "running", False),
        ("paused", "paused", False),
        ("needs_human", "needs_human", False),
        ("unknown", "unknown", False),
        ("empty", "", False),
        ("int", 123, False),
        ("null", None, False),
        ("missing", _ABSENT, True),
    ]
    for name, status, omit in variants:
        label = f"corrupt-status-{name}"
        with tempfile.TemporaryDirectory(prefix="se-t62-cstatus-") as tmp:
            root = Path(tmp)
            run_id = _rid("cstat019")
            run_dir = root / "runs" / run_id
            _write_run(
                run_dir,
                state_status=status,
                omit_status=omit,
                sealed_at=OLD_SEALED_AT,
            )
            before = _snapshot(root)
            proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
            _assert_cli_error(proc, label, exact=1)
            data = _parse_report(proc, label)
            if data["dry_run"] is not False or data["deleted"] != []:
                raise AssertionError(
                    f"{label}: 损坏 run 不应被删除: dry_run={data['dry_run']} deleted={data['deleted']!r}"
                )
            if run_id not in _skipped_map(data, label):
                raise AssertionError(f"{label}: skipped 缺少 {run_id}: {data['skipped']!r}")
            _assert_snapshot_unchanged(root, before, label)


def case_corrupt_manifest_structure_variants() -> None:
    variants: list[tuple[str, str | None]] = [
        ("missing", None),
        ("malformed", "{bad json\n"),
        ("array", "[]\n"),
        ("null", "null\n"),
        ("string", '"text"\n'),
        ("number", "123\n"),
    ]
    for name, raw in variants:
        label = f"corrupt-manifest-{name}"
        with tempfile.TemporaryDirectory(prefix="se-t62-cman-") as tmp:
            root = Path(tmp)
            run_id = _rid("cman0020")
            run_dir = root / "runs" / run_id
            _write_run(run_dir, include_manifest=False, sealed_at=OLD_SEALED_AT)
            if raw is not None:
                _write(run_dir / "manifest.json", raw)
            before = _snapshot(root)
            proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
            _assert_cli_error(proc, label, exact=1)
            data = _parse_report(proc, label)
            if data["dry_run"] is not False or data["deleted"] != []:
                raise AssertionError(f"{label}: 损坏 manifest run 不应被删除: {data!r}")
            if run_id not in _skipped_map(data, label):
                raise AssertionError(f"{label}: skipped 缺少 {run_id}: {data['skipped']!r}")
            _assert_snapshot_unchanged(root, before, label)


def case_corrupt_manifest_sealed_at_variants() -> None:
    variants: list[tuple[str, Any]] = [
        ("bad-text", "not-a-date"),
        ("bad-date", "2026-13-40T25:61:61Z"),
        ("int", 123),
        ("bool", True),
        ("list", ["2000-01-01T00:00:00Z"]),
        ("object", {"value": "2000-01-01T00:00:00Z"}),
    ]
    for name, sealed_at in variants:
        label = f"corrupt-sealed-at-{name}"
        with tempfile.TemporaryDirectory(prefix="se-t62-cseal-") as tmp:
            root = Path(tmp)
            run_id = _rid("cseal021")
            run_dir = root / "runs" / run_id
            _write_run(run_dir, sealed_at=sealed_at, state_status="completed")
            before = _snapshot(root)
            proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
            _assert_cli_error(proc, label, exact=1)
            data = _parse_report(proc, label)
            if data["dry_run"] is not False or data["deleted"] != []:
                raise AssertionError(f"{label}: 非法 sealed_at run 不应被删除: {data!r}")
            if run_id not in _skipped_map(data, label):
                raise AssertionError(f"{label}: skipped 缺少 {run_id}: {data['skipped']!r}")
            _assert_snapshot_unchanged(root, before, label)


def case_corrupt_state_file_variants() -> None:
    variants: list[tuple[str, str | None]] = [
        ("missing", None),
        ("malformed", "{bad json\n"),
        ("array", "[]\n"),
        ("null", "null\n"),
        ("string", '"completed"\n'),
        ("number", "123\n"),
    ]
    for name, raw in variants:
        label = f"corrupt-state-file-{name}"
        with tempfile.TemporaryDirectory(prefix="se-t62-cst-") as tmp:
            root = Path(tmp)
            run_id = _rid("cstat022")
            run_dir = root / "runs" / run_id
            _write_run(run_dir, include_state=False, sealed_at=OLD_SEALED_AT)
            if raw is not None:
                _write(run_dir / "state.json", raw)
            before = _snapshot(root)
            proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
            _assert_cli_error(proc, label, exact=1)
            data = _parse_report(proc, label)
            if data["dry_run"] is not False or data["deleted"] != []:
                raise AssertionError(f"{label}: 损坏 state run 不应被删除: {data!r}")
            if run_id not in _skipped_map(data, label):
                raise AssertionError(f"{label}: skipped 缺少 {run_id}: {data['skipped']!r}")
            _assert_snapshot_unchanged(root, before, label)


def case_corrupt_and_valid_mixed_continues() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-mixed-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        valid_id = _rid("valid023")
        corrupt_id = _rid("corr023a")
        corrupt_state_id = _rid("corr023b")
        _write_run(runs / valid_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        corrupt_dir = runs / corrupt_id
        _write_run(corrupt_dir, sealed_at=OLD_SEALED_AT, state_status="running")
        bad_state_dir = runs / corrupt_state_id
        _write_run(bad_state_dir, sealed_at=OLD_SEALED_AT)
        _write(bad_state_dir / "state.json", "{broken\n")
        corrupt_before = _snapshot(corrupt_dir)
        bad_state_before = _snapshot(bad_state_dir)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_error(proc, "mixed-corrupt", exact=1)
        data = _parse_report(proc, "mixed-corrupt")
        if data["dry_run"] is not False:
            raise AssertionError("mixed-corrupt: dry_run 应为 false")
        if set(data["deleted"]) != {valid_id}:
            raise AssertionError(
                f"mixed-corrupt: 应继续删除合法 run {valid_id}: {data['deleted']!r}"
            )
        skipped = _skipped_map(data, "mixed-corrupt")
        for run_id in (corrupt_id, corrupt_state_id):
            if run_id not in skipped:
                raise AssertionError(f"mixed-corrupt: skipped 缺少 {run_id}: {data['skipped']!r}")
        if (runs / valid_id).exists():
            raise AssertionError("mixed-corrupt: 合法 run 未删除")
        _assert_snapshot_unchanged(corrupt_dir, corrupt_before, "mixed-corrupt-running")
        _assert_snapshot_unchanged(bad_state_dir, bad_state_before, "mixed-corrupt-badstate")


def case_corrupt_dry_run_reports_exit1_no_delete() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-cdry-") as tmp:
        root = Path(tmp)
        valid_id = _rid("valid024")
        corrupt_id = _rid("corr024")
        _write_run(root / "runs" / valid_id, sealed_at=OLD_SEALED_AT)
        _write_run(
            root / "runs" / corrupt_id,
            sealed_at=OLD_SEALED_AT,
            state_status="paused",
        )
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--dry-run", "--json")
        _assert_cli_error(proc, "corrupt-dry-run", exact=1)
        data = _parse_report(proc, "corrupt-dry-run")
        if data["dry_run"] is not True:
            raise AssertionError("corrupt-dry-run: dry_run 应为 true")
        if set(data["deleted"]) != {valid_id}:
            raise AssertionError(
                f"corrupt-dry-run: deleted 应为计划候选 {[valid_id]}，实际 {data['deleted']!r}"
            )
        if corrupt_id not in _skipped_map(data, "corrupt-dry-run"):
            raise AssertionError("corrupt-dry-run: skipped 缺少损坏 run")
        _assert_snapshot_unchanged(root, before, "corrupt-dry-run")


def case_dry_run_json_clean_shape() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-dryjson-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        old_completed = _rid("dryc025a")
        old_failed = _rid("dryf025b")
        unsealed_id = _rid("dryu025c")
        young_id = _rid("dryy025d")
        now = datetime.now(timezone.utc)
        _write_run(runs / old_completed, sealed_at=OLD_SEALED_AT, state_status="completed")
        _write_run(runs / old_failed, sealed_at=OLD_SEALED_AT, state_status="failed")
        _write_run(runs / unsealed_id, sealed_at=None, state_status="completed")
        _write_run(
            runs / young_id,
            sealed_at=_iso_utc(now - timedelta(seconds=30)),
            state_status="completed",
        )
        before = _snapshot(root)
        proc = _gc(root, "--runs-dir", "runs", "--older-than", "5m", "--dry-run", "--json")
        _assert_ok(proc, "dry-run-json-clean")
        data = _parse_report(proc, "dry-run-json-clean")
        if data["dry_run"] is not True:
            raise AssertionError("dry-run-json-clean: dry_run 应为 true")
        if set(data["deleted"]) != {old_completed, old_failed}:
            raise AssertionError(
                f"dry-run-json-clean: deleted 应为计划候选，实际 {data['deleted']!r}"
            )
        skipped = _skipped_map(data, "dry-run-json-clean")
        for run_id in (unsealed_id, young_id):
            if run_id not in skipped:
                raise AssertionError(
                    f"dry-run-json-clean: skipped 缺少 {run_id}: {data['skipped']!r}"
                )
        _assert_snapshot_unchanged(root, before, "dry-run-json-clean")


def case_delete_json_clean_shape() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-deljson-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        old_completed = _rid("delc026a")
        old_failed = _rid("delf026b")
        unsealed_id = _rid("delu026c")
        _write_run(runs / old_completed, sealed_at=OLD_SEALED_AT, state_status="completed")
        _write_run(runs / old_failed, sealed_at=OLD_SEALED_AT, state_status="failed")
        unsealed_dir = runs / unsealed_id
        _write_run(unsealed_dir, sealed_at=None, state_status="completed")
        unsealed_before = _snapshot(unsealed_dir)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "delete-json-clean")
        data = _parse_report(proc, "delete-json-clean")
        if data["dry_run"] is not False:
            raise AssertionError("delete-json-clean: dry_run 应为 false")
        if set(data["deleted"]) != {old_completed, old_failed}:
            raise AssertionError(
                f"delete-json-clean: deleted 应为实际删除 ID，实际 {data['deleted']!r}"
            )
        if unsealed_id not in _skipped_map(data, "delete-json-clean"):
            raise AssertionError("delete-json-clean: skipped 缺少未封存 run")
        children = sorted(entry.name for entry in os.scandir(runs))
        if children != [unsealed_id]:
            raise AssertionError(
                f"delete-json-clean: 删除后 runs-dir 应只剩未封存 run，实际 {children!r}"
            )
        _assert_snapshot_unchanged(unsealed_dir, unsealed_before, "delete-json-clean-unsealed")


def case_direct_regular_files_ignored() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-files-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        runs.mkdir()
        stray = runs / "stray.txt"
        stray_json = runs / "not-a-run.json"
        file_run_id = _rid("file027")
        file_like = runs / file_run_id
        _write(stray, "stray bytes\n")
        _write(stray_json, '{"sealed_at": "2000-01-01T00:00:00Z"}\n')
        _write(file_like, "plain file with run-id name\n")
        states = {path: _file_state(path) for path in (stray, stray_json, file_like)}
        run_id = _rid("real027")
        _write_run(runs / run_id, sealed_at=OLD_SEALED_AT, state_status="completed")
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "direct-files")
        data = _parse_report(proc, "direct-files")
        if set(data["deleted"]) != {run_id}:
            raise AssertionError(f"direct-files: deleted 不符: {data['deleted']!r}")
        if (runs / run_id).exists():
            raise AssertionError("direct-files: 合法 run 目录未删除")
        for path, state in states.items():
            if not path.is_file():
                raise AssertionError(f"direct-files: 直接普通文件被删除: {path.name}")
            if _file_state(path) != state:
                raise AssertionError(f"direct-files: 直接普通文件被修改: {path.name}")


def case_nested_directories_not_recursed() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-nested-") as tmp:
        root = Path(tmp)
        runs = root / "runs"
        group = runs / "group"
        nested_id = _rid("nested028")
        nested_dir = group / "deeper" / nested_id
        _write_run(nested_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        # group itself is a direct child directory without manifest/state.
        group_before = _snapshot(group)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_cli_error(proc, "nested-not-recursed", exact=1)
        data = _parse_report(proc, "nested-not-recursed")
        if data["dry_run"] is not False or data["deleted"] != []:
            raise AssertionError(f"nested-not-recursed: 不应删除嵌套 run: {data!r}")
        skipped = _skipped_map(data, "nested-not-recursed")
        if "group" not in skipped:
            raise AssertionError(
                f"nested-not-recursed: skipped 缺少直接子目录 group: {data['skipped']!r}"
            )
        if not (nested_dir / "manifest.json").is_file():
            raise AssertionError("nested-not-recursed: 嵌套 sealed run 被递归删除")
        _assert_snapshot_unchanged(group, group_before, "nested-not-recursed")


def case_symlink_junction_direct_child_not_followed() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-link-") as tmp:
        root = Path(tmp)
        outside_id = _rid("link029")
        outside_dir = root / "outside" / outside_id
        _write_run(outside_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        runs = root / "runs"
        runs.mkdir()
        link = runs / outside_id
        if not _make_dir_link(link, outside_dir):
            return  # environment cannot create symlink/junction; case skipped
        before_root = _snapshot(root)
        before_outside = _snapshot(outside_dir)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "direct-link")
        data = _parse_report(proc, "direct-link")
        if outside_id in data["deleted"]:
            raise AssertionError(f"direct-link: 跟随并删除了链接目标: {data['deleted']!r}")
        if not os.path.lexists(link):
            raise AssertionError("direct-link: 直接子项 symlink/junction 不应被删除")
        if not (outside_dir / "manifest.json").is_file():
            raise AssertionError("direct-link: 链接目标 run 被删除")
        _assert_snapshot_unchanged(root, before_root, "direct-link-root")
        _assert_snapshot_unchanged(outside_dir, before_outside, "direct-link-outside")


def case_link_inside_deleted_run_target_untouched() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-inlink-") as tmp:
        root = Path(tmp)
        outside_target = root / "outside-target"
        _write(outside_target / "sentinel.txt", "keep me\n")
        run_id = _rid("inlink030")
        run_dir = root / "runs" / run_id
        _write_run(run_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        link = run_dir / "targets" / "out-link"
        if not _make_dir_link(link, outside_target):
            return  # environment cannot create symlink/junction; case skipped
        before_target = _snapshot(outside_target)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "link-inside-run")
        data = _parse_report(proc, "link-inside-run")
        if set(data["deleted"]) != {run_id}:
            raise AssertionError(f"link-inside-run: deleted 不符: {data['deleted']!r}")
        if run_dir.exists():
            raise AssertionError("link-inside-run: 整 run 目录未删除")
        _assert_snapshot_unchanged(outside_target, before_target, "link-inside-run-target")


def _deletion_block_mode() -> str | None:
    if os.name == "nt":
        with tempfile.TemporaryDirectory(prefix="se-t62-probe-") as tmp:
            path = Path(tmp) / "probe.bin"
            path.write_text("x", encoding="utf-8")
            with open(path, "rb"):
                try:
                    path.unlink()
                except OSError:
                    return "handle"
            return None
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return None
    with tempfile.TemporaryDirectory(prefix="se-t62-probe-") as tmp:
        directory = Path(tmp) / "d"
        directory.mkdir()
        (directory / "probe.bin").write_text("x", encoding="utf-8")
        os.chmod(directory, stat.S_IRUSR | stat.S_IXUSR)
        try:
            try:
                (directory / "probe.bin").unlink()
            except OSError:
                return "dir"
            return None
        finally:
            os.chmod(directory, stat.S_IRWXU)


def case_deletion_failure_exit1() -> None:
    mode = _deletion_block_mode()
    if mode is None:
        return  # environment could not hold a blocking handle/permission; case skipped
    with tempfile.TemporaryDirectory(prefix="se-t62-delfail-") as tmp:
        root = Path(tmp)
        run_id = _rid("fail031")
        run_dir = root / "runs" / run_id
        _write_run(run_dir, sealed_at=OLD_SEALED_AT, state_status="completed")
        artifact = run_dir / "artifacts" / "proposal.md"
        handle = None
        if mode == "handle":
            handle = open(artifact, "rb")
        else:
            artifact_dir = run_dir / "artifacts"
            os.chmod(artifact_dir, stat.S_IRUSR | stat.S_IXUSR)
        try:
            proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes")
            _assert_cli_error(proc, "deletion-failure", exact=1)
            if mode == "handle" and not artifact.exists():
                raise AssertionError("deletion-failure: 被占用文件不应能被删除")
        finally:
            if handle is not None:
                handle.close()
            if mode == "dir":
                os.chmod(run_dir / "artifacts", stat.S_IRWXU)


def case_worktrees_sibling_untouched() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-wt-default-") as tmp:
        root = Path(tmp)
        run_id = _rid("gcwt032a")
        _write_run(root / "runs" / run_id, sealed_at=OLD_SEALED_AT)
        wt_root = root / ".se" / "worktrees"
        _write(wt_root / "wt1" / "project" / "file.txt", "worktree file\n")
        _write_run(wt_root / "wt1" / _rid("wtseal32"), sealed_at=OLD_SEALED_AT)
        # #158: a successful gc also appends .se/audit.jsonl (global ops audit);
        # the safety assertion is that .se/worktrees itself stays untouched.
        before = _snapshot(wt_root)
        proc = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "worktrees-default")
        data = _parse_report(proc, "worktrees-default")
        if set(data["deleted"]) != {run_id}:
            raise AssertionError(f"worktrees-default: deleted 不符: {data['deleted']!r}")
        if (root / "runs" / run_id).exists():
            raise AssertionError("worktrees-default: 候选 run 未删除")
        _assert_snapshot_unchanged(wt_root, before, "worktrees-default")

    with tempfile.TemporaryDirectory(prefix="se-t62-wt-custom-") as tmp:
        root = Path(tmp)
        run_id = _rid("gcwt032b")
        _write_run(root / "state" / "runs" / run_id, sealed_at=OLD_SEALED_AT)
        wt_root = root / ".se" / "worktrees"
        _write(wt_root / "wt2" / "project" / "file.txt", "worktree file\n")
        _write_run(wt_root / "wt2" / _rid("wtseal33"), sealed_at=OLD_SEALED_AT)
        before = _snapshot(wt_root)
        proc = _gc(root, "--runs-dir", "state/runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc, "worktrees-custom")
        data = _parse_report(proc, "worktrees-custom")
        if set(data["deleted"]) != {run_id}:
            raise AssertionError(f"worktrees-custom: deleted 不符: {data['deleted']!r}")
        if (root / "state" / "runs" / run_id).exists():
            raise AssertionError("worktrees-custom: 候选 run 未删除")
        _assert_snapshot_unchanged(wt_root, before, "worktrees-custom")


def case_empty_runs_dir_success() -> None:
    with tempfile.TemporaryDirectory(prefix="se-t62-empty-") as tmp:
        root = Path(tmp)
        (root / "runs").mkdir()
        before = _snapshot(root)
        proc1 = _gc(root, "--runs-dir", "runs", "--all-sealed", "--yes", "--json")
        _assert_ok(proc1, "empty-runs-delete")
        data1 = _parse_report(proc1, "empty-runs-delete")
        if data1["dry_run"] is not False or data1["deleted"] != [] or data1["skipped"] != []:
            raise AssertionError(f"empty-runs-delete: 空结果不符: {data1!r}")
        _assert_snapshot_unchanged(root, before, "empty-runs-delete")
        proc2 = _gc(root, "--runs-dir", "runs", "--older-than", "1d", "--dry-run", "--json")
        _assert_ok(proc2, "empty-runs-dry")
        data2 = _parse_report(proc2, "empty-runs-dry")
        if data2["dry_run"] is not True or data2["deleted"] != [] or data2["skipped"] != []:
            raise AssertionError(f"empty-runs-dry: 空结果不符: {data2!r}")
        _assert_snapshot_unchanged(root, before, "empty-runs-dry")


CASES: list[tuple[str, Callable[[], None]]] = [
    ("help-lists-gc-and-existing-commands", case_help_lists_gc_and_existing_commands),
    ("cli-argument-errors-exit2", case_cli_argument_errors_exit2),
    ("duration-valid-units", case_duration_valid_units),
    ("duration-invalid-rejected", case_duration_invalid_rejected),
    ("age-thresholds-d-h-m", case_age_thresholds_d_h_m),
    ("older-than-timezone-offsets", case_older_than_timezone_offsets),
    ("default-and-se-toml-runs-dir", case_default_and_se_toml_runs_dir),
    ("runs-dir-override-relative-and-absolute", case_runs_dir_override_relative_and_absolute),
    (
        "runs-dir-invalid-paths-and-nonexistent",
        case_runs_dir_invalid_paths_and_nonexistent,
    ),
    ("dry-run-human-prints-plan-and-no-delete", case_dry_run_human_prints_plan_and_no_delete),
    ("dry-run-wins-over-yes", case_dry_run_wins_over_yes),
    ("delete-all-sealed-whole-tree", case_delete_all_sealed_whole_tree),
    ("human-delete-success", case_human_delete_success),
    ("missing-yes-human-plan-exit2", case_missing_yes_human_plan_exit2),
    ("missing-yes-json-shape-exit2", case_missing_yes_json_shape_exit2),
    ("unsealed-variants-never-deleted", case_unsealed_variants_never_deleted),
    ("unsealed-skipped-under-older-than", case_unsealed_skipped_under_older_than),
    ("corrupt-state-status-variants", case_corrupt_state_status_variants),
    ("corrupt-manifest-structure-variants", case_corrupt_manifest_structure_variants),
    ("corrupt-manifest-sealed-at-variants", case_corrupt_manifest_sealed_at_variants),
    ("corrupt-state-file-variants", case_corrupt_state_file_variants),
    ("corrupt-and-valid-mixed-continues", case_corrupt_and_valid_mixed_continues),
    ("corrupt-dry-run-reports-exit1-no-delete", case_corrupt_dry_run_reports_exit1_no_delete),
    ("dry-run-json-clean-shape", case_dry_run_json_clean_shape),
    ("delete-json-clean-shape", case_delete_json_clean_shape),
    ("direct-regular-files-ignored", case_direct_regular_files_ignored),
    ("nested-directories-not-recursed", case_nested_directories_not_recursed),
    (
        "symlink-junction-direct-child-not-followed",
        case_symlink_junction_direct_child_not_followed,
    ),
    ("link-inside-deleted-run-target-untouched", case_link_inside_deleted_run_target_untouched),
    ("deletion-failure-exit1", case_deletion_failure_exit1),
    ("worktrees-sibling-untouched", case_worktrees_sibling_untouched),
    ("empty-runs-dir-success", case_empty_runs_dir_success),
]


def main() -> int:
    passed = 0
    for name, case in CASES:
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - any failure is a red verification
            print(f"FAIL {name}: {_clip(exc, 900)}", flush=True)
        else:
            passed += 1
            print(f"PASS {name}", flush=True)
    print(f"summary: {passed}/{len(CASES)} passed", flush=True)
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
