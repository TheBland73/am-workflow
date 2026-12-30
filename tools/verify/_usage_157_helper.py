#!/usr/bin/env python3
"""Shared helpers for the #157 independent usage-observability verify scripts.

Only public entry points are used by the ticket_157*.py scripts: this module
builds deterministic fake CLI harnesses / fake provider clients and reads the
run directory's files.  It never imports ``se.*._internal``.

All temporary files live under ``tempfile.mkdtemp()`` and are removed again;
nothing is written into the repository.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

#: The exact allow-listed top-level fields of ``usage-record/1``.
RECORD_KEYS = frozenset(
    {
        "schema_version",
        "run_id",
        "seq",
        "recorded_at",
        "ticket",
        "task_id",
        "attempt",
        "node",
        "kind",
        "role",
        "executor",
        "harness",
        "status",
        "reporter",
        "model",
        "tokens",
        "cost",
        "requests",
        "tool_calls",
        "duration_ms",
        "error_code",
    }
)
TOKEN_KEYS = ("input", "output", "cache_read", "cache_write", "total")
ERROR_CODES = (
    "timeout",
    "interrupted",
    "exit_nonzero",
    "executor_error",
    "contract",
    "provider_retryable",
    "provider_fatal",
    "provider_timeout",
    "provider_contract",
)
#: Manifest field set after merging main (#42 added ``evaluation``): #157 adds none.
MANIFEST_KEYS = frozenset(
    {
        "config",
        "created_at",
        "evaluation",
        "idea",
        "project_path",
        "roles",
        "run_id",
        "sealed_at",
        "versions",
    }
)
#: State top-level keys after merging main (#42 added ``evaluation``): #157 adds none.
STATE_KEYS = frozenset(
    "run_id seq status project_path graph_ref config versions tasks tickets running queue quarantine evaluation".split()
)
#: Mainline's closed event vocabulary: the original spec-ui §1.2 set plus the
#: two acceptance-contract freeze outcomes emitted alongside task_graph_sealed.
#: #157 adds none.
KNOWN_EVENTS = frozenset(
    {
        "run_started",
        "template_frozen",
        "task_created",
        "ticket_selected",
        "ticket_dispatched",
        "ticket_finished",
        "outcome_derived",
        "retry_scheduled",
        "quarantine_created",
        "adjudication_received",
        "human_accept",
        "merge_completed",
        "changelog_appended",
        "task_graph_sealed",
        "run_status_changed",
        "config_error",
        "startup_reconciled",
        "run_completed",
        "run_failed",
        "doc_status_changed",
        "goal_snapshot_frozen",
        "evaluation_round_started",
        "evaluation_review_completed",
        "evaluation_decision_recorded",
        "evaluation_author_revised",
        "evaluation_acceptance_recorded",
        "evaluation_human_decision_recorded",
        "evaluation_terminated",
        "acceptance_frozen",
        "acceptance_skipped",
    }
)


def check(condition: object, message: str) -> None:
    """Raise AssertionError with a clear message when *condition* is falsy."""
    if not condition:
        raise AssertionError(message)


# --------------------------------------------------------------------------- #
# JSON / filesystem / time helpers
# --------------------------------------------------------------------------- #


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            loaded = json.loads(line)
        except ValueError:
            continue
        if isinstance(loaded, dict):
            rows.append(loaded)
    return rows


def file_sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def snapshot_tree(root: str | Path) -> dict[str, str]:
    """Map relative path -> sha256 for every file under *root* (sorted)."""
    base = Path(root)
    result: dict[str, str] = {}
    if not base.exists():
        return result
    for path in sorted(base.rglob("*")):
        if path.is_file():
            result[path.relative_to(base).as_posix()] = file_sha(path)
    return result


def parse_iso(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


@contextlib.contextmanager
def temp_work(prefix: str) -> Iterator[Path]:
    """Yield a fresh temporary directory and remove it on the way out."""
    path = Path(tempfile.mkdtemp(prefix=f"se-verify-{prefix}-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def require_repo_se() -> Path:
    """Make sure ``se`` resolves to this worktree's ``src`` (never another install)."""
    import se

    path = Path(se.__file__).resolve()
    check(
        path.is_relative_to((SRC).resolve()),
        f"se 导入自 {path}，不在当前 worktree 的 src 下（期望 {SRC}）",
    )
    return path


def require_usage() -> Any:
    """Import the public ``se.usage`` package root."""
    try:
        import se.usage as usage
    except Exception as exc:  # pragma: no cover - initial-red path
        raise AssertionError(f"se.usage 公开包不可导入：{type(exc).__name__}: {exc}") from exc
    return usage


# --------------------------------------------------------------------------- #
# Scenario / CLI runners
# --------------------------------------------------------------------------- #


def run_scenarios(
    tag: str,
    scenarios: Sequence[tuple[str, Callable[[], None]]],
    final_message: str | None = None,
) -> int:
    """Run named scenarios; print ``OK 157x ...`` / ``FAIL ...``; return exit code."""
    failures: list[str] = []
    for label, fn in scenarios:
        try:
            fn()
        except Exception as exc:
            message = str(exc) or type(exc).__name__
            failures.append(f"{label}: {message}")
            print(f"FAIL {tag} {label}: {type(exc).__name__}: {message}")
            traceback.print_exc(limit=5)
        else:
            print(f"OK {tag} {label}")
    if failures:
        print(f"FAIL {tag} {len(failures)}/{len(scenarios)} 项失败")
        return 1
    if final_message:
        print(f"OK {tag} {final_message}")
    return 0


def run_cli(argv: Sequence[str]) -> tuple[int, str, str]:
    """Call the public ``se.cli.main(argv)`` in-process and capture its output.

    Handles both a returned int and ``SystemExit`` (argparse ``--help`` / usage
    errors).  Never lets a traceback escape.
    """
    import io

    from se.cli import main

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(list(argv))
        except SystemExit as exc:  # argparse
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 2)
        except Exception as exc:  # pragma: no cover - surfaced as failure detail
            code = 99
            err.write(f"EXCEPTION {type(exc).__name__}: {exc}\n")
    return int(code if isinstance(code, int) else 1), out.getvalue(), err.getvalue()


def run_subprocess(
    args: Sequence[str],
    *,
    timeout: float = 900,
    cwd: str | Path = REPO,
    env: Mapping[str, str] | None = None,
) -> tuple[int, str, str]:
    """Run a subprocess (pytest / npm / doc_check) from the repo root."""
    merged = os.environ.copy()
    merged["PYTHONIOENCODING"] = "utf-8"
    merged["PYTHONPATH"] = os.pathsep.join(
        [str(SRC), *([merged["PYTHONPATH"]] if merged.get("PYTHONPATH") else [])]
    )
    if env:
        merged.update(env)
    try:
        proc = subprocess.run(
            list(args),
            cwd=str(cwd),
            env=merged,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return 124, str(exc.stdout or ""), f"TIMEOUT after {timeout}s: {exc}"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def run_pytest(paths: Sequence[str], *, timeout: float = 900) -> tuple[int, str, str]:
    return run_subprocess([sys.executable, "-m", "pytest", "-q", *paths], timeout=timeout)


# --------------------------------------------------------------------------- #
# Fake CLI harness builders
# --------------------------------------------------------------------------- #


def coding_envelope(*, self_report: str = "fake cli 157") -> dict[str, Any]:
    """The unified envelope used by the coding ticket (writes ``src/app.py``)."""
    return {
        "files_modified": [{"path": "src/app.py", "change": "created"}],
        "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
        "payload": {},
        "self_report": self_report,
    }


def doc_envelope(*, artifact: str = "157-note.md", content: str = "# 157\n") -> dict[str, Any]:
    """A legal document-ticket payload (artifact + content)."""
    return {
        "files_modified": [],
        "evidence": [],
        "payload": {"artifact": artifact, "content": content},
        "self_report": "fake doc 157",
    }


def plain_envelope(*, self_report: str = "fake cli 157") -> dict[str, Any]:
    return {"files_modified": [], "evidence": [], "payload": {}, "self_report": self_report}


def _script_write_app(write_app: bool) -> str:
    if not write_app:
        return ""
    return (
        "Path('src').mkdir(exist_ok=True)\n"
        "Path('src/app.py').write_text(\"print('ok')\\n\", encoding='utf-8')\n"
    )


_EXPLICIT_TEMPLATE = """\
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
result_path = Path(request["result_path"])
result_path.parent.mkdir(parents=True, exist_ok=True)
__WRITE_APP__
result_path.write_text(json.dumps({"envelope": __ENVELOPE__}, ensure_ascii=False), encoding="utf-8")
sys.stdout.buffer.write(Path(__STDOUT_PATH__).read_bytes())
sys.stdout.buffer.flush()
raise SystemExit(__EXIT_CODE__)
"""

_CLAUDE_TEMPLATE = """\
import json
import sys
from pathlib import Path

raw = sys.stdin.buffer.read().decode("utf-8", "replace").replace("\\r\\n", "\\n")
body = raw.split("\\n\\n", 1)[1] if "\\n\\n" in raw else raw
request = json.loads(body)
result_path = Path(request["result_path"])
result_path.parent.mkdir(parents=True, exist_ok=True)
__WRITE_APP__
result_path.write_text(json.dumps({"envelope": __ENVELOPE__}, ensure_ascii=False), encoding="utf-8")
sys.stdout.buffer.write(Path(__STDOUT_PATH__).read_bytes())
sys.stdout.buffer.flush()
raise SystemExit(__EXIT_CODE__)
"""


def _fill_script(
    template: str,
    stdout_file: Path,
    envelope: Mapping[str, Any],
    *,
    write_app: bool,
    exit_code: int,
) -> str:
    return (
        template.replace("__WRITE_APP__", _script_write_app(write_app).rstrip("\n"))
        .replace("__ENVELOPE__", repr(dict(envelope)))
        .replace("__STDOUT_PATH__", repr(str(stdout_file)))
        .replace("__EXIT_CODE__", str(int(exit_code)))
    )


def explicit_harness(
    work: Path,
    name: str,
    stdout_text: str,
    *,
    envelope: Mapping[str, Any] | None = None,
    write_app: bool = False,
    exit_code: int = 0,
) -> Path:
    """Write a fake harness for the explicit-argv contract; return its script path.

    Runs as ``CliAgentExecutor([sys.executable, script])``: reads the request
    path from ``sys.argv[-1]``, writes ``result.json`` and emits *stdout_text*.
    """
    work.mkdir(parents=True, exist_ok=True)
    stdout_file = work / f"{name}.stdout"
    stdout_file.write_text(stdout_text, encoding="utf-8")
    script = work / f"{name}.py"
    script.write_text(
        _fill_script(
            _EXPLICIT_TEMPLATE,
            stdout_file,
            envelope if envelope is not None else plain_envelope(),
            write_app=write_app,
            exit_code=exit_code,
        ),
        encoding="utf-8",
    )
    return script


def registered_claude(
    work: Path,
    name: str,
    stdout_text: str,
    *,
    envelope: Mapping[str, Any] | None = None,
    write_app: bool = False,
    exit_code: int = 0,
) -> Path:
    """Write a fake *registered claude* (``claude.cmd`` / ``claude`` + script).

    The wrapper sits in *work* and is passed as ``harness.claude_bin``, so the
    executor keeps its registered ``-p --output-format json`` argv and feeds the
    request on stdin.  The script reads the request from stdin, writes
    ``result.json`` and prints *stdout_text*.
    """
    work.mkdir(parents=True, exist_ok=True)
    stdout_file = work / f"{name}.stdout"
    stdout_file.write_text(stdout_text, encoding="utf-8")
    script = work / f"{name}.py"
    script.write_text(
        _fill_script(
            _CLAUDE_TEMPLATE,
            stdout_file,
            envelope if envelope is not None else plain_envelope(),
            write_app=write_app,
            exit_code=exit_code,
        ),
        encoding="utf-8",
    )
    if os.name == "nt":
        wrapper = work / "claude.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        wrapper = work / "claude"
        wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        wrapper.chmod(0o755)
    return wrapper


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return json.dumps(str(value))


def write_config(
    work: Path,
    *,
    default: str = "claude",
    claude_bin: str | Path | None = None,
    claude_args: Sequence[str] | None = None,
    pi_bin: str | Path | None = None,
    pi_args: Sequence[str] | None = None,
    usage_enabled: bool | None = None,
    usage_retention_days: int | None = None,
    usage_raw: str | None = None,
    extra: str = "",
) -> Path:
    """Write a temp ``se.toml``; return its path (never touches repo se.toml)."""
    work.mkdir(parents=True, exist_ok=True)
    lines = ["[harness]", f"default = {_toml_value(default)}"]
    if claude_bin is not None:
        lines.append(f"claude_bin = {_toml_value(str(claude_bin))}")
    if claude_args is not None:
        lines.append(f"claude_args = {_toml_value(list(claude_args))}")
    if pi_bin is not None:
        lines.append(f"pi_bin = {_toml_value(str(pi_bin))}")
    if pi_args is not None:
        lines.append(f"pi_args = {_toml_value(list(pi_args))}")
    if usage_raw is not None:
        lines.extend(["[usage]", usage_raw])
    elif usage_enabled is not None or usage_retention_days is not None:
        lines.append("[usage]")
        if usage_enabled is not None:
            lines.append(f"enabled = {_toml_value(usage_enabled)}")
        if usage_retention_days is not None:
            lines.append(f"retention_days = {_toml_value(usage_retention_days)}")
    if extra:
        lines.extend(["", extra])
    path = work / "se.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Usage report / event-stream fixtures
# --------------------------------------------------------------------------- #


def claude_reply(
    *,
    envelope: Mapping[str, Any] | None = None,
    input_tokens: int = 1200,
    output_tokens: int = 345,
    cache_read: int = 678,
    cache_write: int = 90,
    total_cost_usd: float = 0.012345,
    num_turns: int = 7,
    model: str = "claude-fixture-model",
    include_usage: bool = True,
    include_model_usage: bool = True,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """A ``claude --output-format json`` result object (single JSON line)."""
    reply: dict[str, Any] = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "envelope": dict(envelope if envelope is not None else plain_envelope()),
    }
    if include_usage:
        reply["usage"] = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
        }
        reply["total_cost_usd"] = total_cost_usd
        reply["num_turns"] = num_turns
        reply["model"] = model
        if include_model_usage:
            reply["modelUsage"] = {
                model: {
                    "inputTokens": input_tokens,
                    "outputTokens": output_tokens,
                    "cacheReadInputTokens": cache_read,
                    "cacheCreationInputTokens": cache_write,
                    "costUSD": total_cost_usd,
                }
            }
    if extra:
        reply.update(dict(extra))
    return json.dumps(reply, ensure_ascii=False)


def _split_total(total: int, parts: int) -> list[int]:
    base, remainder = divmod(total, parts)
    return [base + (1 if index < remainder else 0) for index in range(parts)]


def pi_stream(
    *,
    requests: int = 13,
    input_total: int = 23124,
    output_total: int = 3916,
    cache_read_total: int = 202752,
    cache_write_total: int = 0,
    cost_total: float = 0.012345,
    model: str = "pi-fixture-model",
    tool_counts: Sequence[tuple[str, int]] = (("bash", 17), ("read", 3), ("write", 1)),
    error_count: int = 2,
    include_traps: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a synthetic pi ``--mode json`` JSONL event stream.

    Only assistant ``message_end`` events carry the countable usage.  When
    ``include_traps`` is on, ``turn_end`` / ``agent_end`` / a user ``message_end``
    carry decoy usage numbers that a correct extractor must ignore.
    """
    inputs = _split_total(input_total, requests)
    outputs = _split_total(output_total, requests)
    cache_reads = _split_total(cache_read_total, requests)
    cache_writes = _split_total(cache_write_total, requests)
    per_cost = cost_total / requests
    events: list[dict[str, Any]] = []
    for index in range(requests):
        usage = {
            "input": inputs[index],
            "output": outputs[index],
            "cacheRead": cache_reads[index],
            "cacheWrite": cache_writes[index],
            "totalTokens": (
                inputs[index] + outputs[index] + cache_reads[index] + cache_writes[index]
            ),
            "cost": {
                "input": 0.0,
                "output": 0.0,
                "cacheRead": 0.0,
                "cacheWrite": 0.0,
                "total": per_cost,
            },
        }
        events.append(
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "model": model,
                    "content": [{"type": "text", "text": "working"}],
                    "usage": usage,
                },
            }
        )
        if include_traps and index == 0:
            events.append(
                {
                    "type": "message_end",
                    "message": {
                        "role": "user",
                        "usage": {
                            "input": 77777,
                            "output": 77777,
                            "cacheRead": 77777,
                            "cacheWrite": 77777,
                            "totalTokens": 311108,
                            "cost": {"total": 7.77},
                        },
                    },
                }
            )
        if include_traps and index % 4 == 3:
            events.append(
                {
                    "type": "turn_end",
                    "message": {
                        "role": "assistant",
                        "usage": {
                            "input": 99999,
                            "output": 99999,
                            "cacheRead": 99999,
                            "cacheWrite": 99999,
                            "totalTokens": 399996,
                            "cost": {"total": 9.99},
                        },
                    },
                    "toolResults": [],
                }
            )

    tool_names: list[str] = []
    for name, count in tool_counts:
        tool_names.extend([name] * count)
    total_tools = len(tool_names)
    errors = 0
    for index, name in enumerate(tool_names):
        call_id = f"call-{index:03d}"
        events.append(
            {
                "type": "tool_execution_start",
                "toolCallId": call_id,
                "toolName": name,
                "args": {"command": f"echo TOOLARG-SENTINEL-157 {name} {index}"},
            }
        )
        is_error = index < error_count
        end_event: dict[str, Any] = {
            "type": "tool_execution_end",
            "toolCallId": call_id,
            "toolName": name,
            "result": {"content": f"TOOLRESULT-SENTINEL-157 {name} {index}"},
        }
        if is_error:
            errors += 1
            if index % 2 == 0:
                end_event["isError"] = True
            else:
                end_event["result"]["isError"] = True
        else:
            end_event["isError"] = False
        events.append(end_event)

    if include_traps:
        events.append(
            {
                "type": "agent_end",
                "messages": [],
                "usage": {
                    "input": 88888,
                    "output": 88888,
                    "cacheRead": 88888,
                    "cacheWrite": 88888,
                    "totalTokens": 355552,
                    "cost": {"total": 8.88},
                },
            }
        )
    expected_cost = sum(_per_event_cost(event) for event in events)
    stats = {
        "requests": requests,
        "tokens": {
            "input": input_total,
            "output": output_total,
            "cache_read": cache_read_total,
            "cache_write": cache_write_total,
            "total": input_total + output_total + cache_read_total + cache_write_total,
        },
        "cost_usd": expected_cost,
        "tool_calls": {
            "total": total_tools,
            "errors": errors,
            "by_name": {name: count for name, count in tool_counts},
        },
        "model": model,
    }
    return events, stats


def _per_event_cost(event: Mapping[str, Any]) -> float:
    if event.get("type") != "message_end":
        return 0.0
    message = event.get("message")
    if not isinstance(message, Mapping) or message.get("role") != "assistant":
        return 0.0
    usage = message.get("usage")
    if not isinstance(usage, Mapping):
        return 0.0
    cost = usage.get("cost")
    if isinstance(cost, Mapping) and isinstance(cost.get("total"), (int, float)):
        return float(cost["total"])
    return 0.0


def jsonl(events: Sequence[Mapping[str, Any]]) -> str:
    return "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)


def dsh_stream(
    *,
    requests: int = 22,
    input_total: int = 73029,
    output_total: int = 9310,
    cache_read_total: int = 1205120,
    cache_write_total: int = 0,
    model: str | None = "dsh-fixture-model",
    tool_counts: Sequence[tuple[str, int]] = (("bash", 40), ("read", 15), ("grep", 4)),
    error_count: int = 1,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a synthetic DSH ``--json`` JSONL event stream."""
    inputs = _split_total(input_total, requests)
    outputs = _split_total(output_total, requests)
    cache_reads = _split_total(cache_read_total, requests)
    cache_writes = _split_total(cache_write_total, requests)
    events: list[dict[str, Any]] = []
    if model is not None:
        events.append({"type": "session", "model": model})
    for index in range(requests):
        events.append({"type": "status", "phase": "step_start"})
        status: dict[str, Any] = {
            "type": "status",
            "phase": "step_end",
            "usage": {
                "inputTokens": inputs[index],
                "outputTokens": outputs[index],
                "cacheReadTokens": cache_reads[index],
                "cacheWriteTokens": cache_writes[index],
                "totalTokens": (
                    inputs[index] + outputs[index] + cache_reads[index] + cache_writes[index]
                ),
            },
        }
        if model is not None:
            status["model"] = model
        events.append(status)

    tool_names: list[str] = []
    for name, count in tool_counts:
        tool_names.extend([name] * count)
    errors = 0
    for index, name in enumerate(tool_names):
        call_id = f"dsh-call-{index:03d}"
        events.append(
            {
                "type": "tool_call",
                "id": call_id,
                "tool": name,
                "arguments": {"command": f"echo TOOLARG-SENTINEL-157 {name} {index}"},
            }
        )
        is_error = index < error_count
        events.append(
            {
                "type": "tool_result",
                "id": call_id,
                "tool": name,
                "status": "failed" if is_error else "completed",
                "content": f"TOOLRESULT-SENTINEL-157 {name} {index}",
            }
        )
        if is_error:
            errors += 1

    stats = {
        "requests": requests,
        "tokens": {
            "input": input_total,
            "output": output_total,
            "cache_read": cache_read_total,
            "cache_write": cache_write_total,
            "total": input_total + output_total + cache_read_total + cache_write_total,
        },
        "cost_usd": None,
        "tool_calls": {
            "total": len(tool_names),
            "errors": errors,
            "by_name": {name: count for name, count in tool_counts},
        },
        "model": model,
    }
    return events, stats


# --------------------------------------------------------------------------- #
# Usage-file assertions
# --------------------------------------------------------------------------- #


def usage_files(run_dir: Path) -> tuple[list[dict[str, Any]], dict[str, Any] | None, str, str]:
    """Return (records, summary, raw_jsonl, raw_json) for a run directory."""
    jsonl_path = run_dir / "usage.jsonl"
    json_path = run_dir / "usage.json"
    raw_jsonl = jsonl_path.read_text(encoding="utf-8") if jsonl_path.is_file() else ""
    raw_json = json_path.read_text(encoding="utf-8") if json_path.is_file() else ""
    records: list[dict[str, Any]] = []
    for line in raw_jsonl.splitlines():
        if line.strip():
            records.append(json.loads(line))
    summary = json.loads(raw_json) if raw_json.strip() else None
    return records, summary, raw_jsonl, raw_json


def usage_summary_path(run_id: str) -> str:
    return run_id


def state_signature(state: Mapping[str, Any]) -> dict[str, Any]:
    """Comparable scheduling/verdict projection (ignores ids, timestamps, paths)."""
    return {
        "status": state.get("status"),
        "tasks": [
            {
                "id": task.get("id"),
                "status": task.get("status"),
                "attempt": task.get("attempt"),
                "outcomes": [attempt.get("outcome") for attempt in task.get("attempts", [])],
            }
            for task in state.get("tasks", [])
        ],
        "tickets": [
            {
                "id": ticket.get("id"),
                "task_id": ticket.get("task_id"),
                "status": ticket.get("status"),
                "role": ticket.get("role"),
                "kind": ticket.get("kind"),
                "attempt_no": ticket.get("attempt_no"),
            }
            for ticket in state.get("tickets", [])
        ],
    }


def event_signature(
    events: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str | None, str | None]]:
    """Event-name/outcome sequence, ignoring wall-clock values and run ids."""
    signature: list[tuple[str, str | None, str | None]] = []
    for event in events:
        signature.append(
            (
                str(event.get("event")),
                None if event.get("task_id") is None else str(event["task_id"]),
                None if event.get("outcome") is None else str(event["outcome"]),
            )
        )
    return signature


def read_events(run_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(run_dir / "events.jsonl")


def doc_lines(path: str | Path) -> int:
    return len(Path(path).read_text(encoding="utf-8").splitlines())


def strip_thousands(text: str) -> str:
    """Remove digit-group commas so human-formatted numbers can be searched."""
    import re

    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
