#!/usr/bin/env python3
"""Independent acceptance verifier for ticket 108b (remove the system theme).

The verifier never edits production source or existing tests. It executes the
real settings contract, theme module and settings store from the checkout in
isolated temporary directories, renders the real AppearancePanel under jsdom,
and runs every declared quality gate. Evidence goes to ``.se/ctx/108b`` (or
``--evidence-dir``). Exit code 0 means every gate is green; 1 means at least
one gate failed or a probe/tool dependency was unavailable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PROBE = HERE / "ticket_108b_probe.mjs"

GATE_ORDER = [
    "B1-static",
    "B1-ui",
    "B2-migration",
    "B2-persist",
    "B3-invalid",
    "B4-ruff-check",
    "B4-ruff-format",
    "B4-mypy",
    "B4-ui-build",
    "B4-pytest",
    "B4-ui-test",
    "B4-desktop-test",
]
PROBE_GATES = ["B1-static", "B1-ui", "B2-migration", "B2-persist", "B3-invalid"]
PROBE_MODES = (
    ("contract", ["B1-static", "B2-migration", "B2-persist", "B3-invalid"]),
    ("ui", ["B1-ui"]),
)
GATE_SPECS = [
    ("B4-ruff-check", "uv run ruff check .", "uv", 120),
    ("B4-ruff-format", "uv run ruff format --check .", "uv", 120),
    ("B4-mypy", "uv run mypy src/se", "uv", 300),
    ("B4-ui-build", "npm --prefix src/ui run build", "npm", 300),
    ("B4-pytest", "uv run pytest -q", "uv", 600),
    ("B4-ui-test", "npm --prefix src/ui run test", "npm", 360),
    ("B4-desktop-test", "npm --prefix src/desktop run test", "npm", 360),
]
LIMITATIONS = [
    "No Electron window is launched; ticket 108b is a pure contract/React/theme change.",
    "Persistence is exercised through the real settings-store module used by the HTTP API on an isolated temp userDataDir.",
    "The React probe bundles the real AppearancePanel and PreferencesProvider with the checkout's esbuild and renders them under jsdom.",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo", default=str(ROOT), help="checkout root (default: this repository)"
    )
    parser.add_argument(
        "--evidence-dir",
        default=None,
        help="artifact directory (default: <repo>/.se/ctx/108b)",
    )
    return parser.parse_args()


def relative(path: Path, repo: Path) -> str:
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return str(path)


def command_environment() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "NO_COLOR": "1",
            "FORCE_COLOR": "0",
            "npm_config_update_notifier": "false",
        }
    )
    return env


def git_info(repo: Path) -> dict[str, Any]:
    info: dict[str, Any] = {}
    for key, args in (
        ("head", ["rev-parse", "HEAD"]),
        ("branch", ["rev-parse", "--abbrev-ref", "HEAD"]),
        ("statusShort", ["status", "--short"]),
    ):
        try:
            completed = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
            info[key] = completed.stdout.strip() if completed.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            info[key] = None
    return info


def is_transient_ui_timeout(raw: str) -> bool:
    return bool(
        re.search(
            r"timed out|timeout(?:error)?|test timeout|hook timeout",
            raw,
            flags=re.IGNORECASE,
        )
    )


def run_process(
    label: str,
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    logs_dir: Path,
    timeout: int,
    repo: Path,
    display: str | None = None,
) -> dict[str, Any]:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"{label}.log"
    shown = display or " ".join(command)
    started = time.monotonic()
    timed_out = False
    with log_path.open("wb") as output:
        try:
            completed = subprocess.run(
                command,
                cwd=str(cwd),
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
            code = completed.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            code = 124
            output.write(f"\n[verifier] command timed out after {timeout}s\n".encode())
        except OSError as error:
            code = 127
            output.write(f"\n[verifier] command could not start: {error}\n".encode())
    elapsed = time.monotonic() - started
    raw = log_path.read_text(encoding="utf-8", errors="replace")
    print(f"\n=== [{label}] $ {shown}", flush=True)
    sys.stdout.write(raw)
    if raw and not raw.endswith("\n"):
        sys.stdout.write("\n")
    print(
        f"=== [{label}] exit={code} elapsed={elapsed:.2f}s "
        f"timedOut={timed_out} log={relative(log_path, repo)}",
        flush=True,
    )
    return {
        "label": label,
        "command": command,
        "display": shown,
        "exitCode": code,
        "timedOut": timed_out,
        "elapsedSeconds": round(elapsed, 2),
        "log": relative(log_path, repo),
        "raw": raw,
    }


def summarize_process(process: dict[str, Any]) -> dict[str, Any]:
    keys = ("label", "command", "display", "exitCode", "timedOut", "elapsedSeconds", "log")
    return {key: process[key] for key in keys}


def run_probes(
    *,
    repo: Path,
    evidence_dir: Path,
    logs_dir: Path,
    env: dict[str, str],
    node: str | None,
    temp_dir: Path,
    add_check: Any,
    report_probes: list[dict[str, Any]],
    report_notes: list[str],
) -> None:
    if node is None:
        for gate in PROBE_GATES:
            add_check(
                gate,
                "node runtime available for independent probe",
                False,
                "missing dependency: node executable not found on PATH",
                source="verifier",
            )
        return
    if not PROBE.is_file():
        for gate in PROBE_GATES:
            add_check(
                gate,
                "independent probe helper exists",
                False,
                f"missing helper: {PROBE}",
                source="verifier",
            )
        return

    for mode, gates in PROBE_MODES:
        result_path = evidence_dir / f"{mode}-result.json"
        try:
            result_path.unlink()
        except FileNotFoundError:
            pass
        process = run_process(
            f"probe-{mode}",
            [
                node,
                str(PROBE),
                mode,
                "--repo",
                str(repo),
                "--result",
                str(result_path),
                "--temp",
                str(temp_dir),
            ],
            cwd=repo,
            env=env,
            logs_dir=logs_dir,
            timeout=180,
            repo=repo,
        )
        report_probes.append(summarize_process(process))
        data: dict[str, Any] | None = None
        parse_error: str | None = None
        if result_path.is_file():
            try:
                loaded = json.loads(result_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
                else:
                    parse_error = "probe result is not a JSON object"
            except (OSError, json.JSONDecodeError) as error:
                parse_error = f"cannot parse probe result: {error}"
        else:
            parse_error = f"probe result file missing: {relative(result_path, repo)}"

        ingest_error: str | None = None
        if data is not None:
            for note in data.get("notes", []) if isinstance(data.get("notes"), list) else []:
                report_notes.append(f"{mode}: {note}")
            raw_checks = data.get("checks")
            if isinstance(raw_checks, list):
                for item in raw_checks:
                    if not isinstance(item, dict):
                        continue
                    gate = item.get("gate")
                    name = item.get("name")
                    passed = item.get("passed")
                    detail = item.get("detail")
                    if (
                        gate not in gates
                        or not isinstance(name, str)
                        or not isinstance(passed, bool)
                    ):
                        ingest_error = f"malformed probe check: {item!r}"
                        continue
                    add_check(
                        gate,
                        name,
                        passed,
                        str(detail) if detail is not None else "",
                        source=f"probe:{mode}",
                    )
            else:
                ingest_error = "probe result has no checks list"

        probe_failed = process["exitCode"] != 0 or process["timedOut"]
        if probe_failed or data is None or parse_error is not None or ingest_error is not None:
            reason = parse_error or ingest_error or f"probe exit={process['exitCode']}"
            for gate in gates:
                add_check(
                    gate,
                    f"independent probe ({mode}) completed and returned structured checks",
                    False,
                    f"exit={process['exitCode']} timedOut={process['timedOut']} log={process['log']} detail={reason}",
                    source="verifier",
                )
        for gate in gates:
            if not any(check["gate"] == gate for check in CHECKS):
                add_check(
                    gate,
                    f"independent probe ({mode}) reported checks for gate",
                    False,
                    "probe produced zero checks for this gate",
                    source="verifier",
                )


def run_quality_gates(
    *,
    repo: Path,
    logs_dir: Path,
    env: dict[str, str],
    add_check: Any,
    report_commands: list[dict[str, Any]],
) -> None:
    uv = shutil.which("uv")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    comspec = os.environ.get("ComSpec") or shutil.which("cmd.exe") or "cmd.exe"
    for gate, display, kind, timeout in GATE_SPECS:
        tool = uv if kind == "uv" else npm
        if tool is None:
            detail = f"missing dependency: {kind} is unavailable on PATH"
            add_check(gate, display, False, detail, source="command")
            report_commands.append(
                {
                    "gate": gate,
                    "label": gate,
                    "display": display,
                    "exitCode": None,
                    "timedOut": False,
                    "elapsedSeconds": 0.0,
                    "log": None,
                    "attempts": [],
                    "missingDependency": detail,
                }
            )
            print(f"\n=== [{gate}] SKIPPED (missing dependency) {display}: {detail}", flush=True)
            continue
        if kind == "uv":
            command = [uv, "run", *display.removeprefix("uv run ").split()]
        else:
            command = [comspec, "/d", "/s", "/c", display]
        process = run_process(
            gate if gate != "B4-ui-test" else "ui-test",
            command,
            cwd=repo,
            env=env,
            logs_dir=logs_dir,
            timeout=timeout,
            repo=repo,
            display=display,
        )
        attempts = [summarize_process(process)]
        if (
            gate == "B4-ui-test"
            and process["exitCode"] != 0
            and not process["timedOut"]
            and is_transient_ui_timeout(process["raw"])
        ):
            print(
                "[verifier] UI test reported an async timeout; retrying once with a separate raw log",
                flush=True,
            )
            time.sleep(1.5)
            retry = run_process(
                "ui-test-retry1",
                command,
                cwd=repo,
                env=env,
                logs_dir=logs_dir,
                timeout=timeout,
                repo=repo,
                display=display,
            )
            attempts.append(summarize_process(retry))
            process = retry
        passed = process["exitCode"] == 0 and not process["timedOut"]
        detail = (
            f"exit={process['exitCode']} elapsed={process['elapsedSeconds']:.2f}s "
            f"log={process['log']}"
        )
        if len(attempts) > 1:
            compact_attempts = [
                {
                    "label": item["label"],
                    "exitCode": item["exitCode"],
                    "timedOut": item["timedOut"],
                    "elapsedSeconds": item["elapsedSeconds"],
                    "log": item["log"],
                }
                for item in attempts
            ]
            detail += " attempts=" + json.dumps(compact_attempts, ensure_ascii=False)
        add_check(gate, display, passed, detail, source="command")
        report_commands.append(
            {
                "gate": gate,
                "label": process["label"],
                "display": display,
                "exitCode": process["exitCode"],
                "timedOut": process["timedOut"],
                "elapsedSeconds": process["elapsedSeconds"],
                "log": process["log"],
                "attempts": attempts,
            }
        )


CHECKS: list[dict[str, Any]] = []


def add_check(gate: str, name: str, passed: bool, detail: str, *, source: str) -> None:
    CHECKS.append(
        {
            "gate": gate,
            "name": name,
            "passed": bool(passed),
            "detail": detail,
            "source": source,
        }
    )


def main() -> int:
    args = parse_args()
    repo = Path(args.repo).resolve()
    evidence_dir = (
        Path(args.evidence_dir).resolve() if args.evidence_dir else repo / ".se" / "ctx" / "108b"
    )
    evidence_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = evidence_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    env = command_environment()
    report_probes: list[dict[str, Any]] = []
    report_commands: list[dict[str, Any]] = []
    report_notes: list[str] = []

    print(f"ticket 108b verifier | repo={repo} | evidence={evidence_dir}", flush=True)
    node = shutil.which("node")
    with tempfile.TemporaryDirectory(prefix="ticket_108b_") as temp:
        run_probes(
            repo=repo,
            evidence_dir=evidence_dir,
            logs_dir=logs_dir,
            env=env,
            node=node,
            temp_dir=Path(temp),
            add_check=add_check,
            report_probes=report_probes,
            report_notes=report_notes,
        )
    run_quality_gates(
        repo=repo,
        logs_dir=logs_dir,
        env=env,
        add_check=add_check,
        report_commands=report_commands,
    )

    for gate in GATE_ORDER:
        if not any(check["gate"] == gate for check in CHECKS):
            add_check(
                gate,
                "gate has at least one independent check",
                False,
                "no check was recorded for this gate",
                source="verifier",
            )

    gates: dict[str, dict[str, Any]] = {}
    for gate in GATE_ORDER:
        gate_checks = [check for check in CHECKS if check["gate"] == gate]
        gates[gate] = {
            "passed": bool(gate_checks) and all(check["passed"] for check in gate_checks),
            "passedCount": sum(1 for check in gate_checks if check["passed"]),
            "totalCount": len(gate_checks),
            "checks": gate_checks,
        }
    failed_gates = [gate for gate in GATE_ORDER if not gates[gate]["passed"]]
    all_passed = len(failed_gates) == 0
    report: dict[str, Any] = {
        "ticket": "108b",
        "title": "移除 system 主题（仅 light / dark）独立验收",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "repo": str(repo),
        "evidenceDir": str(evidence_dir),
        "git": git_info(repo),
        "verdict": "PASS" if all_passed else "FAIL",
        "ok": all_passed,
        "failedGates": failed_gates,
        "gateOrder": GATE_ORDER,
        "gates": gates,
        "checks": CHECKS,
        "commands": report_commands,
        "probes": report_probes,
        "probeNotes": report_notes,
        "limitations": LIMITATIONS,
    }
    report_path = evidence_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("\n===== ticket 108b verification summary =====", flush=True)
    for gate in GATE_ORDER:
        item = gates[gate]
        state = "PASS" if item["passed"] else "FAIL"
        print(
            f"{state} {gate} ({item['passedCount']}/{item['totalCount']} checks)",
            flush=True,
        )
        for check in item["checks"]:
            if not check["passed"]:
                print(f"    FAIL {check['name']}: {check['detail']}", flush=True)
    print(
        f"verdict={'PASS' if all_passed else 'FAIL'} failedGates={json.dumps(failed_gates, ensure_ascii=False)}",
        flush=True,
    )
    print(f"report={report_path}", flush=True)
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
