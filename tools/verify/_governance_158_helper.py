"""共享 helper：issue #158 治理验收脚本（158a–158k，D-098 独立 Verify Author）。

只提供与业务无关的公共设施：断言、临时目录、CLI 子进程、run 目录夹具、TOML
夹具、快照比较。所有场景断言仍写在各 ``ticket_158*.py`` 里；本模块不 import
``se`` 的任何 ``_internal``，也不替实现做任何事。

用法::

    import _governance_158_helper as H
    from se.retention import plan_retention

    def scenario_x() -> None:
        with H.temp_work("se-verify-158x-") as root:
            ...
            H.check(cond, "中文说明")

    raise SystemExit(H.run_scenarios("#158x", [("场景 X ...", scenario_x)]))
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
SRC_STR = str(SRC)
if SRC_STR not in sys.path:
    sys.path.insert(0, SRC_STR)

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover - best effort for redirected streams
            pass

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


# --------------------------------------------------------------------------- #
# 断言 / 场景框架
# --------------------------------------------------------------------------- #
def check(condition: object, message: str) -> None:
    """Assert *condition*; failure text is the Chinese scenario explanation."""
    if not condition:
        raise AssertionError(message)


def require(condition: object, message: str) -> None:
    """Alias of :func:`check` (readability at call sites)."""
    check(condition, message)


def fail(message: str) -> None:
    raise AssertionError(message)


def expect_raises(
    exc_types: type[BaseException] | tuple[type[BaseException], ...],
    fn: Callable[[], Any],
    message: str,
) -> BaseException:
    """Run *fn* expecting one of *exc_types*; return the exception."""
    try:
        fn()
    except exc_types as exc:  # type: ignore[misc]
        return exc
    except BaseException as exc:  # noqa: BLE001 - report the wrong exception type
        raise AssertionError(
            f"{message}：期望抛 {exc_types}，实际抛 {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(f"{message}：期望抛 {exc_types}，但没有抛异常")


def run_scenarios(label: str, scenarios: Sequence[tuple[str, Callable[[], None]]]) -> int:
    """Run every scenario; print ``OK/FAIL`` lines + summary; return exit code."""
    failures: list[str] = []
    print(f"{label} 独立验收：共 {len(scenarios)} 个场景")
    for name, fn in scenarios:
        started = time.monotonic()
        try:
            fn()
        except AssertionError as exc:
            message = str(exc)
            if not message.startswith(label):
                message = f"{label} {message}"
            failures.append(f"{name}: {message}")
            print(f"FAIL {label} {name}: {message} ({time.monotonic() - started:.1f}s)")
        except Exception as exc:  # noqa: BLE001 - a crash is a failed scenario too
            detail = traceback.format_exc()
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
            print(
                f"FAIL {label} {name}: 未预期异常 {type(exc).__name__}: {exc} ({time.monotonic() - started:.1f}s)"
            )
            print(detail[-4000:])
        else:
            print(f"OK {label} {name} ({time.monotonic() - started:.1f}s)")
    passed = len(scenarios) - len(failures)
    print(f"{label} 汇总：{passed}/{len(scenarios)} 场景 OK，{len(failures)} 场景 FAIL")
    if failures:
        for item in failures:
            print(f"  - {item}")
        return 1
    print(f"OK {label}: all {len(scenarios)} scenarios passed")
    return 0


# --------------------------------------------------------------------------- #
# 临时目录 / 文件
# --------------------------------------------------------------------------- #
@contextmanager
def temp_work(prefix: str = "se-verify-158-") -> Iterator[Path]:
    """Temporary directory cleaned up on exit (never the repository tree)."""
    with tempfile.TemporaryDirectory(prefix=prefix, ignore_cleanup_errors=True) as tmp:
        yield Path(tmp)


def write_text(path: str | os.PathLike[str], text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def write_bytes(path: str | os.PathLike[str], data: bytes) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def write_json(path: str | os.PathLike[str], payload: Any) -> Path:
    return write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def write_jsonl(path: str | os.PathLike[str], rows: Sequence[Any]) -> Path:
    return write_text(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def read_json(path: str | os.PathLike[str]) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_text(path: str | os.PathLike[str]) -> str:
    return Path(path).read_text(encoding="utf-8")


def read_jsonl(path: str | os.PathLike[str]) -> list[Any]:
    target = Path(path)
    if not target.is_file():
        return []
    rows: list[Any] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def jsonl_lines(path: str | os.PathLike[str]) -> list[str]:
    target = Path(path)
    if not target.is_file():
        return []
    return [line for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    return sha256_bytes(Path(path).read_bytes())


def snapshot_files(root: str | os.PathLike[str]) -> dict[str, str]:
    """``{relative posix path: sha256}`` for every file under *root* (no symlink follow)."""
    base = Path(root)
    result: dict[str, str] = {}
    if not base.exists():
        return result
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(base).as_posix()
            try:
                if path.is_symlink():
                    result[rel] = "symlink:" + os.readlink(path)
                else:
                    result[rel] = sha256_file(path)
            except OSError as exc:  # pragma: no cover - transient Windows lock
                result[rel] = f"unreadable:{type(exc).__name__}"
    return result


def snapshot_tree(root: str | os.PathLike[str]) -> dict[str, tuple[str, int]]:
    """Like :func:`snapshot_files` plus ``st_mtime_ns`` for each file/dir-entry."""
    base = Path(root)
    result: dict[str, tuple[str, int]] = {}
    if not base.exists():
        return result
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(base).as_posix()
            try:
                stat = path.lstat()
                if path.is_symlink():
                    result[rel] = ("symlink:" + os.readlink(path), stat.st_mtime_ns)
                else:
                    result[rel] = (sha256_file(path), stat.st_mtime_ns)
            except OSError as exc:  # pragma: no cover
                result[rel] = (f"unreadable:{type(exc).__name__}", 0)
    return result


def assert_snapshot_unchanged(
    before: Mapping[str, Any], after: Mapping[str, Any], message: str
) -> None:
    if dict(before) == dict(after):
        return
    missing = sorted(set(before) - set(after))
    added = sorted(set(after) - set(before))
    changed = sorted(key for key in set(before) & set(after) if before[key] != after[key])
    raise AssertionError(
        f"{message}：missing={missing[:8]} added={added[:8]} changed={changed[:8]}"
    )


def dir_entries(path: str | os.PathLike[str]) -> list[str]:
    target = Path(path)
    if not target.is_dir():
        return []
    return sorted(item.name for item in target.iterdir())


def list_tmp_files(directory: str | os.PathLike[str]) -> list[str]:
    """Return any leftover temp file names (``*.tmp`` or ``.*.tmp``) in *directory*."""
    target = Path(directory)
    if not target.is_dir():
        return []
    return sorted(
        item.name for item in target.iterdir() if item.name.endswith(".tmp") or ".tmp" in item.name
    )


# --------------------------------------------------------------------------- #
# 时间
# --------------------------------------------------------------------------- #
UTC = timezone.utc


def utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def iso_utc(moment: datetime | None = None) -> str:
    value = moment if moment is not None else datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def days_before(moment: datetime, days: float) -> datetime:
    return moment - timedelta(days=days)


# --------------------------------------------------------------------------- #
# CLI 子进程
# --------------------------------------------------------------------------- #
@dataclass
class CliResult:
    returncode: int
    stdout: str
    stderr: str
    argv: list[str]

    def json(self) -> Any:
        """Parse stdout as one strict JSON document."""
        text = self.stdout.strip()
        check(
            bool(text), f"CLI 输出为空，期望 JSON：argv={self.argv!r} stderr={self.stderr[:400]!r}"
        )
        try:
            return json.loads(text)
        except ValueError as exc:
            raise AssertionError(
                f"CLI stdout 不是纯 JSON：{exc}; argv={self.argv!r}; "
                f"stdout={self.stdout[:600]!r}; stderr={self.stderr[:600]!r}"
            ) from exc

    def summary(self) -> str:
        return (
            f"rc={self.returncode} argv={self.argv!r}\n"
            f"STDOUT:\n{self.stdout[-1500:]}\nSTDERR:\n{self.stderr[-1500:]}"
        )


def cli_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for subprocesses: current worktree src first, UTF-8, no real provider."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([SRC_STR, *([existing] if existing else [])])
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("SE_PROVIDER", None)
    env.pop("SE_MODEL_PROVIDER", None)
    if extra:
        env.update({key: str(value) for key, value in extra.items()})
    return env


def run_cli(
    args: Sequence[str],
    *,
    cwd: str | os.PathLike[str],
    env: Mapping[str, str] | None = None,
    timeout: float = 240,
    input_text: str | None = None,
) -> CliResult:
    """Run the real CLI entry in-process: ``se.cli.main([...])`` (public API).

    The CLI contract explicitly allows ``se.cli.main`` as a verify entry.  The
    process cwd is switched to *cwd* for the call (so ``se.toml`` resolution
    matches ``python -m se`` run from that directory) and restored afterwards.
    ``run_cli_subprocess`` below is the same contract through a real subprocess.
    """
    del env, timeout, input_text  # in-process: no subprocess environment/timeout
    import contextlib
    import io

    from se.cli import main as cli_main

    old_cwd = os.getcwd()
    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        os.chdir(str(cwd))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = int(cli_main([str(item) for item in args]))
            except SystemExit as exc:
                raw = exc.code
                code = raw if isinstance(raw, int) else (0 if raw is None else 1)
    finally:
        os.chdir(old_cwd)
    return CliResult(code, out.getvalue(), err.getvalue(), list(args))


def run_cli_subprocess(
    args: Sequence[str],
    *,
    cwd: str | os.PathLike[str],
    env: Mapping[str, str] | None = None,
    timeout: float = 240,
    input_text: str | None = None,
) -> CliResult:
    """Run the CLI through a fresh interpreter: ``python -m se <args>``."""
    argv = [sys.executable, "-m", "se", *[str(item) for item in args]]
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        env=cli_env(env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        input=input_text,
        check=False,
    )
    return CliResult(proc.returncode, proc.stdout or "", proc.stderr or "", list(args))


def run_python(
    code: str,
    *,
    cwd: str | os.PathLike[str],
    env: Mapping[str, str] | None = None,
    timeout: float = 240,
) -> CliResult:
    """Run an inline Python driver against the worktree src (for ``se.run`` e2e)."""
    argv = [sys.executable, "-c", code]
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        env=cli_env(env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    return CliResult(proc.returncode, proc.stdout or "", proc.stderr or "", ["python", "-c"])


def assert_no_traceback(result: CliResult, label: str) -> None:
    check(
        "Traceback" not in result.stdout, f"{label}：stdout 不应出现 traceback\n{result.summary()}"
    )
    check(
        "Traceback" not in result.stderr, f"{label}：stderr 不应出现 traceback\n{result.summary()}"
    )


def assert_single_line_cn_error(result: CliResult, label: str, *, code: int = 1) -> None:
    """CLI 错误契约：exit *code*、stderr 单行中文、无 traceback。"""
    check(
        result.returncode == code,
        f"{label}：期望 exit {code}，实际 {result.returncode}\n{result.summary()}",
    )
    assert_no_traceback(result, label)
    stderr = result.stderr.strip()
    check(bool(stderr), f"{label}：stderr 应有中文错误信息\n{result.summary()}")
    lines = [line for line in stderr.splitlines() if line.strip()]
    check(len(lines) == 1, f"{label}：stderr 应为单行，实际 {len(lines)} 行：{lines!r}")
    check(bool(_CJK_RE.search(stderr)), f"{label}：stderr 应含中文错误，实际 {stderr!r}")


# --------------------------------------------------------------------------- #
# run 目录夹具（仅构造输入；不调用实现写 run）
# --------------------------------------------------------------------------- #
_DEFAULT_SEALED = "2026-01-01T00:00:00Z"


def make_run(
    runs_dir: str | os.PathLike[str],
    run_id: str,
    *,
    status: str = "completed",
    sealed_at: Any = _DEFAULT_SEALED,
    tasks: Sequence[Mapping[str, Any]] | None = None,
    manifest_payload: Any = None,
    state_payload: Any = None,
    write_manifest: bool = True,
    write_state: bool = True,
    payload_bytes: int = 16,
    extra_files: Mapping[str, str | bytes] | None = None,
    idea: str = "verify-158 fixture",
) -> Path:
    """Create a minimal direct-child run dir under *runs_dir* and return it.

    Defaults: a sealed ``completed`` run with one DONE task, a small
    ``artifacts/report.md`` + ``logs/run.log``.  Tests override status /
    sealed_at / tasks / manifest / state to construct each protection case.
    """
    root = Path(runs_dir)
    run_dir = root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "artifacts").mkdir(exist_ok=True)
    (run_dir / "logs").mkdir(exist_ok=True)
    if write_manifest:
        if manifest_payload is not None:
            if isinstance(manifest_payload, str):
                write_text(run_dir / "manifest.json", manifest_payload)
            else:
                write_json(run_dir / "manifest.json", manifest_payload)
        else:
            write_json(
                run_dir / "manifest.json",
                {
                    "run_id": run_id,
                    "created_at": sealed_at
                    if isinstance(sealed_at, str)
                    else "2026-01-01T00:00:00Z",
                    "idea": idea,
                    "project_path": (run_dir / "project").as_posix(),
                    "config": {},
                    "versions": {},
                    "roles": [],
                    "sealed_at": sealed_at,
                },
            )
    if write_state:
        if state_payload is not None:
            if isinstance(state_payload, str):
                write_text(run_dir / "state.json", state_payload)
            else:
                write_json(run_dir / "state.json", state_payload)
        else:
            write_json(
                run_dir / "state.json",
                {
                    "run_id": run_id,
                    "seq": 1,
                    "status": status,
                    "project_path": (run_dir / "project").as_posix(),
                    "graph_ref": "graph.json",
                    "config": {},
                    "versions": {},
                    "tasks": [
                        dict(item)
                        for item in (
                            tasks if tasks is not None else [{"id": "T1", "status": "DONE"}]
                        )
                    ],
                    "tickets": [],
                    "running": [],
                    "queue": [],
                    "quarantine": [],
                },
            )
    write_text(run_dir / "artifacts" / "report.md", f"# {run_id}\n\nfixture artifact\n")
    write_text(run_dir / "logs" / "run.log", f"{run_id} log line\n")
    if payload_bytes:
        (run_dir / "artifacts" / "blob.bin").write_bytes(b"\x5a" * payload_bytes)
    if extra_files:
        for relative, content in extra_files.items():
            target = run_dir / relative
            if isinstance(content, bytes):
                write_bytes(target, content)
            else:
                write_text(target, content)
    return run_dir


def write_se_toml(
    path: str | os.PathLike[str],
    *,
    retention: Mapping[str, Any] | None = None,
    budget: Mapping[str, Any] | None = None,
    paths: Mapping[str, Any] | None = None,
    harness: Mapping[str, Any] | None = None,
    run: Mapping[str, Any] | None = None,
    extra: str = "",
) -> Path:
    """Write a temp ``se.toml`` (never the repository one)."""
    lines: list[str] = []
    for section, values in (
        ("retention", retention),
        ("budget", budget),
        ("paths", paths),
        ("harness", harness),
        ("run", run),
    ):
        if values is None:
            continue
        lines.append(f"[{section}]")
        for key, value in values.items():
            if isinstance(value, bool):
                rendered = "true" if value else "false"
            elif isinstance(value, str):
                rendered = json.dumps(value, ensure_ascii=False)
            else:
                rendered = repr(value)
            lines.append(f"{key} = {rendered}")
        lines.append("")
    if extra:
        lines.append(extra.rstrip("\n"))
        lines.append("")
    return write_text(path, "\n".join(lines))


FAKE_HARNESS_SOURCE = """\
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('ok')\\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "verify-158 fake harness",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""


def write_fake_harness(work: str | os.PathLike[str]) -> Path:
    """Write the minimal success CLI harness used by ``se run`` e2e (no network)."""
    target = Path(work) / "fake_158_harness.py"
    write_text(target, FAKE_HARNESS_SOURCE)
    return target


# --------------------------------------------------------------------------- #
# 其它
# --------------------------------------------------------------------------- #
def is_link_like(path: str | os.PathLike[str]) -> bool:
    target = Path(path)
    if target.is_symlink():
        return True
    checker = getattr(os.path, "isjunction", None)
    return bool(checker is not None and checker(target))


def dir_size(path: str | os.PathLike[str]) -> int:
    """Best-effort recursive file byte sum without following links."""
    base = Path(path)
    total = 0
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = [name for name in dirnames if not is_link_like(Path(dirpath) / name)]
        for name in filenames:
            file_path = Path(dirpath) / name
            if is_link_like(file_path):
                continue
            try:
                total += file_path.lstat().st_size
            except OSError:
                continue
    return total


def make_dir_link(link: str | os.PathLike[str], target: str | os.PathLike[str]) -> bool:
    """Create a directory symlink (or Windows junction fallback); return success."""
    link_path, target_path = Path(link), Path(target)
    try:
        os.symlink(target_path, link_path, target_is_directory=True)
        return True
    except OSError:
        pass
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return proc.returncode == 0 and link_path.exists()
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def rmtree_quiet(path: str | os.PathLike[str]) -> None:
    shutil.rmtree(path, ignore_errors=True)


def copy_run(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> Path:
    target = Path(dst)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, target)
    return target


__all__ = [
    "REPO",
    "SRC",
    "CliResult",
    "assert_no_traceback",
    "assert_single_line_cn_error",
    "assert_snapshot_unchanged",
    "check",
    "cli_env",
    "copy_run",
    "days_before",
    "dir_entries",
    "dir_size",
    "expect_raises",
    "fail",
    "is_link_like",
    "iso_utc",
    "jsonl_lines",
    "list_tmp_files",
    "make_dir_link",
    "make_run",
    "parse_iso",
    "read_json",
    "read_jsonl",
    "read_text",
    "require",
    "rmtree_quiet",
    "run_cli",
    "run_cli_subprocess",
    "run_python",
    "run_scenarios",
    "sha256_bytes",
    "sha256_file",
    "snapshot_files",
    "snapshot_tree",
    "temp_work",
    "utc",
    "write_bytes",
    "write_fake_harness",
    "write_json",
    "write_jsonl",
    "write_se_toml",
    "write_text",
]
