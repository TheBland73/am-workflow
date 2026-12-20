#!/usr/bin/env python3
"""Clean-clone acceptance check for the SE Workflow repository.

Exports the committed ``git HEAD`` into a fresh temporary directory (no outer
``.venv`` / ``node_modules`` / ``.se`` / ``runs``), installs locked dependencies,
runs every offline gate, and smoke-tests the four CLI commands with a temporary
offline fake harness and cleared provider/API-key environment.  The temporary
clone is always removed.  Exits 0 and prints ``CLEAN CLONE CHECK OK`` on success.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MARKER = "CLEAN CLONE CHECK OK"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FAKE_HARNESS = """\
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
    "self_report": "clean clone offline fake harness",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""


def _log(message: str) -> None:
    print(f"[clean-clone] {message}", flush=True)


def _tool(name: str) -> str:
    return shutil.which(name) or name


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "SE_PROVIDER",
        "SE_MODEL_PROVIDER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "NODE_PATH",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "UV_PROJECT_ENVIRONMENT",
    ):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run(
    label: str,
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int = 600,
) -> subprocess.CompletedProcess[bytes]:
    _log(f"{label}: {' '.join(command)}")
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _log(f"FAIL {label}: {type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc
    text = proc.stdout.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        _log(f"FAIL {label}: exit {proc.returncode}")
        print(text, end="" if text.endswith("\n") else "\n", flush=True)
        raise SystemExit(1)
    tail = [line for line in text.splitlines() if line.strip()]
    _log(f"OK {label}" + (f" ({tail[-1].strip()})" if tail else ""))
    return proc


def _export_head(destination: Path) -> None:
    proc = subprocess.run(
        ["git", "-C", str(REPO), "archive", "--format=tar", "HEAD"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace")
        raise SystemExit(f"git archive HEAD failed: {detail.strip()}")
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as archive:
        archive.extractall(destination, filter="data")


def _run_id_from(stdout: str) -> str:
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    for candidate in reversed(lines):
        if re.fullmatch(r"\d{8}T\d+Z-[0-9a-f]{8}", candidate):
            return candidate
    raise SystemExit(f"se run did not print a run-id in stdout: {stdout!r}")


def _short_temp_dir() -> str | None:
    """Prefer the OS temp root directly to keep Windows git worktree paths short."""
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            base = Path(local) / "Temp"
            if base.is_dir():
                return str(base)
        return None
    base = Path("/tmp")
    return str(base) if base.is_dir() else None


def _main() -> int:
    uv = _tool("uv")
    npm = _tool("npm")
    env = _clean_env()
    temp_base = _short_temp_dir()
    with (
        tempfile.TemporaryDirectory(prefix="se-c-", dir=temp_base) as tmp,
        tempfile.TemporaryDirectory(prefix="t-", dir=temp_base) as work_tmp,
    ):
        clone = Path(tmp)
        _log(f"exporting committed HEAD to {clone}")
        _export_head(clone)
        env["TMP"] = work_tmp
        env["TEMP"] = work_tmp
        env["TMPDIR"] = work_tmp
        env["NODE_COMPILE_CACHE"] = str(Path(work_tmp) / "node-compile-cache")
        for forbidden in (".venv", "node_modules", ".se", "runs"):
            if (clone / forbidden).exists():
                raise SystemExit(f"clean clone unexpectedly contains {forbidden}")
        _run("install Python deps", [uv, "sync", "--locked"], cwd=clone, env=env)
        _run(
            "install UI deps",
            [npm, "ci", "--prefix", "src/ui"],
            cwd=clone,
            env=env,
        )
        _run(
            "build UI",
            [npm, "--prefix", "src/ui", "run", "build"],
            cwd=clone,
            env=env,
        )
        _run(
            "ruff check",
            [uv, "run", "--no-sync", "ruff", "check", "."],
            cwd=clone,
            env=env,
        )
        _run(
            "ruff format check",
            [uv, "run", "--no-sync", "ruff", "format", "--check", "."],
            cwd=clone,
            env=env,
        )
        _run(
            "mypy",
            [uv, "run", "--no-sync", "mypy", "src/se"],
            cwd=clone,
            env=env,
        )
        _run(
            "pytest full suite",
            [uv, "run", "--no-sync", "pytest", "-q"],
            cwd=clone,
            env=env,
            timeout=600,
        )
        _run(
            "UI tests",
            [npm, "--prefix", "src/ui", "test"],
            cwd=clone,
            env=env,
        )

        help_proc = _run(
            "CLI help",
            [uv, "run", "--no-sync", "se", "--help"],
            cwd=clone,
            env=env,
        )
        help_text = help_proc.stdout.decode("utf-8", errors="replace")
        for subcommand in ("run", "check", "seal", "gc"):
            if subcommand not in help_text:
                raise SystemExit(f"se --help missing subcommand {subcommand!r}")

        harness = clone / "offline_fake_harness.py"
        harness.write_text(FAKE_HARNESS, encoding="utf-8")
        se_toml = clone / "se.toml"
        config_text = se_toml.read_text(encoding="utf-8") if se_toml.is_file() else ""
        config_text += (
            "\n[harness]\n"
            'default = "claude"\n'
            f"claude_bin = {json.dumps(Path(sys.executable).as_posix())}\n"
            f"claude_args = [{json.dumps(harness.as_posix())}]\n"
        )
        se_toml.write_text(config_text, encoding="utf-8")

        run_proc = _run(
            "CLI run (offline fake harness)",
            [
                uv,
                "run",
                "--no-sync",
                "se",
                "run",
                "--idea",
                "clean clone smoke",
            ],
            cwd=clone,
            env=env,
            timeout=300,
        )
        run_output = run_proc.stdout.decode("utf-8", errors="replace")
        run_id = _run_id_from(run_output)
        run_dir = clone / "runs" / run_id
        state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        if state.get("status") != "completed" or not manifest.get("sealed_at"):
            raise SystemExit("smoke run did not complete and seal")
        _log(f"run completed and sealed: {run_id}")

        _run(
            "CLI check",
            [uv, "run", "--no-sync", "se", "check", run_id],
            cwd=clone,
            env=env,
        )
        _run(
            "CLI seal (idempotent no-op)",
            [uv, "run", "--no-sync", "se", "seal", run_id],
            cwd=clone,
            env=env,
        )
        gc_proc = _run(
            "CLI gc dry-run",
            [
                uv,
                "run",
                "--no-sync",
                "se",
                "gc",
                "--runs-dir",
                "runs",
                "--all-sealed",
                "--dry-run",
                "--json",
            ],
            cwd=clone,
            env=env,
        )
        report = json.loads(gc_proc.stdout.decode("utf-8", errors="replace"))
        if not (
            isinstance(report, dict)
            and set(report) == {"dry_run", "deleted", "skipped"}
            and report["dry_run"] is True
            and isinstance(report["deleted"], list)
            and isinstance(report["skipped"], list)
            and run_id in report["deleted"]
        ):
            raise SystemExit(f"unexpected gc dry-run JSON: {report!r}")
        _log(f"gc dry-run planned deletion: {run_id}")

    _log("all gates, CLI smoke and cleanup passed")
    print(MARKER, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
