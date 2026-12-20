#!/usr/bin/env python3
"""#153 verify 脚本共享夹具：脚本化假 harness、临时 se.toml 与真实 CLI 入口。

只被 ``tools/verify/ticket_153{a..f}.py`` import。全程离线：不调用真实 harness，
不联网；真实 harness 的 live 验收在 ``ticket_153f.py --live`` 单独做。

假 harness 是临时目录里的 ``<name>.cmd``（POSIX 为可执行 shell 脚本），包装一份
Python 脚本；行为由同目录 ``config.json`` 决定：

- 收到 ``--version``：打印 ``config["version"]``（或不可解析的文本）并退出；
- 正常调用：从 stdin 读 prompt，取 ``\\n\\n`` 之后的 input JSON（回退：第一个
  ``{``），把 argv/cwd/env/prompt 记到临时记录文件（不写进 worktree），在 cwd 写
  ``src/app.py``，按需写 ``result_path``，并输出对应 harness 的 stdout 事件流。

记录文件在临时目录里，不在票 worktree 内，所以合法 run 不会触发 drift。
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

#: state.json 的顶层键（main 合并后 13 键，#153 新增版本记录后集合不变）。
STATE_KEYS = frozenset(
    {
        "run_id",
        "seq",
        "status",
        "project_path",
        "graph_ref",
        "config",
        "versions",
        "tasks",
        "tickets",
        "running",
        "queue",
        "quarantine",
        "evaluation",
    }
)

TICKET_ID = "T1.1-a1-N_code"


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def ticket(**overrides: Any) -> dict[str, Any]:
    """The ticket shape the coding phase hands to a CLI harness."""
    base: dict[str, Any] = {
        "id": TICKET_ID,
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }
    base.update(overrides)
    return base


def read_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def jsonl_objects(text: str) -> list[dict[str, Any]]:
    """JSON-object lines of an event stream; non-JSON lines (probe output) are skipped."""
    objects: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            value = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(value, dict):
            objects.append(value)
    return objects


def stdout_events(path: Path | str) -> list[dict[str, Any]]:
    """Parse harness JSONL from a ticket's stdout.log (probe output may follow it)."""
    return jsonl_objects(Path(path).read_text(encoding="utf-8"))


def state_of(run_dir: Path | str) -> dict[str, Any]:
    return read_json(Path(run_dir) / "state.json")


def manifest_of(run_dir: Path | str) -> dict[str, Any]:
    return read_json(Path(run_dir) / "manifest.json")


def events_of(run_dir: Path | str) -> list[dict[str, Any]]:
    return read_jsonl(Path(run_dir) / "events.jsonl")


def task_of(state: dict[str, Any], task_id: str) -> dict[str, Any] | None:
    return next((task for task in state.get("tasks", []) if task.get("id") == task_id), None)


def arg_values(argv: list[str], flag: str) -> list[str]:
    """Every value of *flag* in *argv*, accepting ``--flag value`` and ``--flag=value``."""
    values: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == flag and index + 1 < len(argv):
            values.append(argv[index + 1])
            index += 1
        elif token.startswith(flag + "="):
            values.append(token.split("=", 1)[1])
        index += 1
    return values


def arg_value(argv: list[str], flag: str) -> str | None:
    values = arg_values(argv, flag)
    return values[0] if values else None


def arg_index(argv: list[str], flag: str) -> int:
    """index of *flag* (or its ``=`` form); -1 when absent."""
    for index, token in enumerate(argv):
        if token == flag or token.startswith(flag + "="):
            return index
    return -1


def prompt_text(prompt: str) -> str:
    """Normalize the child stdin text (Windows text-mode pipes turn ``\\n`` into CRLF)."""
    return prompt.replace("\r\n", "\n")


def prompt_request(prompt: str) -> dict[str, Any]:
    """Parse the input package JSON carried after the fixed prompt header."""
    text = prompt_text(prompt)
    if "\n\n" in text:
        return json.loads(text.split("\n\n", 1)[1])
    start = text.find("{")
    _assert(start >= 0, f"stdin prompt 里找不到 input JSON：{text[:200]!r}")
    return json.loads(text[start:])


# --------------------------------------------------------------------------- #
# fake harness source
# --------------------------------------------------------------------------- #

_FAKE_SOURCE = r"""
import json
import os
import sys
import time
from pathlib import Path

HARNESS = "__HARNESS__"
CONFIG_PATH = Path(__file__).with_name("config.json")


def _load_config():
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _env_snapshot():
    snapshot = {}
    for key, value in os.environ.items():
        if key.startswith("DSH_") or key in {
            "DEEPSEEK_API_KEY",
            "SE_VERIFY_153_MARKER",
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        }:
            snapshot[key] = value
    return snapshot


def _append_record(config, payload):
    path = Path(config["record_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _write_stdout(text):
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def _write_stderr(text):
    sys.stderr.buffer.write(text.encode("utf-8"))
    sys.stderr.buffer.flush()


def _envelope(config, self_report=None):
    return {
        "files_modified": [{"path": "src/app.py", "change": "created"}],
        "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
        "payload": {},
        "self_report": self_report or config.get("self_report") or f"fake {HARNESS}",
    }


def _envelope_text(envelope, style):
    body = json.dumps(envelope, ensure_ascii=False)
    if style == "fenced":
        return "Done. The required envelope is:\n```json\n" + body + "\n```\n"
    if style == "prose":
        return (
            "I completed the ticket and wrote the file.\n"
            + body
            + "\nLet me know if anything else is needed."
        )
    return body


def _emit_claude(config, envelope):
    style = config.get("claude_stdout_style", "result_string")
    if style == "envelope_field":
        payload = {"type": "result", "is_error": False, "envelope": envelope}
    elif style == "result_string":
        payload = {
            "type": "result",
            "is_error": False,
            "result": json.dumps(envelope, ensure_ascii=False),
        }
    elif style == "plain_envelope":
        payload = envelope
    else:
        payload = {"type": "result", "is_error": False, "result": "done"}
    _write_stdout(json.dumps(payload, ensure_ascii=False) + "\n")


def _emit_pi(config, text):
    events = [
        {"type": "tool_execution_start", "toolCallId": "call-1", "toolName": "write"},
        {"type": "tool_execution_end", "toolCallId": "call-1", "toolName": "write"},
    ]
    if config.get("final_text") is not None:
        # The last assistant message carries this verbatim text (no envelope).
        text = config["final_text"]
    if config.get("decoy_earlier"):
        old = _envelope(config, "earlier assistant message (must be ignored)")
        events.append(
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": json.dumps(old, ensure_ascii=False)}],
                },
            }
        )
    if config.get("pi_style") == "agent_end":
        events.append(
            {
                "type": "agent_end",
                "messages": [
                    {"role": "user", "content": [{"type": "text", "text": "prompt"}]},
                    {"role": "assistant", "content": [{"type": "text", "text": text}]},
                ],
            }
        )
    else:
        events.append({"type": "message_start", "message": {"role": "assistant", "content": []}})
        events.append(
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": text}],
                },
            }
        )
    _write_stdout("\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n")


def _emit_dsh(config, text):
    events = [{"type": "session", "id": "fake-dsh-session"}]
    if config.get("dsh_style") == "text_only":
        cut = max(1, len(text) // 2)
        events.append({"type": "text", "text": text[:cut]})
        events.append({"type": "tool", "name": "write", "status": "ok"})
        events.append({"type": "text", "text": text[cut:]})
        events.append({"type": "done"})
    else:
        if config.get("decoy_earlier"):
            events.append(
                {"type": "text", "text": json.dumps(_envelope(config, "decoy text event 1"))}
            )
            events.append(
                {"type": "text", "text": json.dumps(_envelope(config, "decoy text event 2"))}
            )
        events.append({"type": "text", "text": "Working on the ticket."})
        final_texts = config.get("final_texts")
        if not isinstance(final_texts, list) or not final_texts:
            if config.get("final_text") is not None:
                text = config["final_text"]
            final_texts = [text]
        for value in final_texts:
            events.append(
                {
                    "type": "final",
                    "text": value,
                    "reason": {"kind": "completed"},
                    "session_id": "fake-dsh-session",
                }
            )
    _write_stdout("\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n")


def _main():
    config = _load_config()
    argv = sys.argv[1:]
    if "--version" in argv:
        _append_record(
            config,
            {"kind": "version", "argv": argv, "cwd": os.getcwd(), "env": _env_snapshot()},
        )
        text = config.get("version_text")
        if text is None:
            version = config.get("version")
            text = (version + "\n") if version else "fake harness (unversioned build)\n"
        if text:
            if config.get("version_to_stderr"):
                _write_stderr(text)
            else:
                _write_stdout(text)
        raise SystemExit(int(config.get("version_exit_code", 0)))

    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    request = None
    if "\n\n" in raw:
        try:
            request = json.loads(raw.split("\n\n", 1)[1])
        except ValueError:
            request = None
    if request is None:
        start = raw.find("{")
        if start >= 0:
            try:
                request = json.loads(raw[start:])
            except ValueError:
                request = None
    if not isinstance(request, dict):
        request = {}
    record = {
        "kind": "run",
        "argv": argv,
        "cwd": os.getcwd(),
        "env": _env_snapshot(),
        "prompt": raw,
        "result_path": request.get("result_path"),
        "run_dir": request.get("run_dir"),
        "request": request,
        "ticket": request.get("ticket_data") or request.get("ticket") or {},
    }
    _append_record(config, record)
    if config.get("sleep_s"):
        time.sleep(float(config["sleep_s"]))
    if config.get("write_app", True):
        Path("src").mkdir(parents=True, exist_ok=True)
        Path("src/app.py").write_text(config.get("app_text", "print('ok')\n"), encoding="utf-8")

    envelope = config.get("result_envelope")
    if envelope is None:
        envelope = _envelope(config)
    stdout_envelope = config.get("stdout_envelope")
    if stdout_envelope is None:
        stdout_envelope = _envelope(config)
        if config.get("stdout_self_report"):
            stdout_envelope = _envelope(config, config["stdout_self_report"])
    text_style = config.get("text_style", "plain")
    stdout_text = _envelope_text(stdout_envelope, text_style)

    if config.get("result_mode", "result_json") == "result_json" and request.get("result_path"):
        result_path = Path(request["result_path"])
        result_path.parent.mkdir(parents=True, exist_ok=True)
        if config.get("result_wrapper", "bare") == "wrapped":
            body = {"pid": os.getpid(), "envelope": envelope}
        else:
            body = envelope
        result_path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")

    if HARNESS == "claude":
        _emit_claude(config, stdout_envelope)
    elif HARNESS == "pi":
        _emit_pi(config, stdout_text)
    else:
        _emit_dsh(config, stdout_text)

    if HARNESS == "pi" and "--session-dir" in argv:
        index = argv.index("--session-dir")
        if index + 1 < len(argv):
            session = Path(argv[index + 1])
            session.mkdir(parents=True, exist_ok=True)
            (session / "session.jsonl").write_text('{"fake": true}\n', encoding="utf-8")

    if config.get("stderr_text"):
        _write_stderr(config["stderr_text"])
    raise SystemExit(int(config.get("exit_code", 0)))


if __name__ == "__main__":
    _main()
"""


@dataclasses.dataclass
class FakeHarness:
    """Paths and record file of one scripted fake harness."""

    harness: str
    root: Path
    script: Path
    wrapper: Path
    config_path: Path
    record_path: Path

    def records(self, kind: str | None = None) -> list[dict[str, Any]]:
        if not self.record_path.is_file():
            return []
        rows = read_jsonl(self.record_path)
        if kind is None:
            return rows
        return [row for row in rows if row.get("kind") == kind]

    def update(self, **changes: Any) -> None:
        config = read_json(self.config_path)
        config.update(changes)
        self.config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def write_fake_harness(
    work: Path | str, harness: str, *, version: str | None = "1.8.0", **config: Any
) -> FakeHarness:
    """Create a fake ``<harness>`` script + wrapper under *work* and return its paths.

    ``version=None`` prints an unparseable banner instead of a semver; extra
    keyword arguments override the behaviour toggles read by the fake script.
    """
    work = Path(work)
    root = work / f"fake_{harness}"
    root.mkdir(parents=True, exist_ok=True)
    script = root / f"fake_{harness}.py"
    script.write_text(_FAKE_SOURCE.replace("__HARNESS__", harness), encoding="utf-8")
    record_path = work / f"records_{harness}.ndjson"
    settings: dict[str, Any] = {"record_path": str(record_path), "version": version}
    settings.update(config)
    config_path = root / "config.json"
    config_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    bin_dir = work / f"bin_{harness}"
    bin_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        wrapper = bin_dir / f"{harness}.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        wrapper = bin_dir / harness
        wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        wrapper.chmod(0o755)
    return FakeHarness(
        harness=harness,
        root=root,
        script=script,
        wrapper=wrapper,
        config_path=config_path,
        record_path=record_path,
    )


# --------------------------------------------------------------------------- #
# se.toml + real CLI entry
# --------------------------------------------------------------------------- #


def write_harness_config(
    work: Path | str,
    harness: str,
    binary: Path | str,
    args: list[str] | tuple[str, ...] = (),
    *,
    extra: str = "",
) -> Path:
    """Write ``<work>/se.toml`` selecting *harness* with the given bin/args."""
    lines: list[str] = []
    if extra.strip():
        lines.append(extra.rstrip())
        lines.append("")
    lines.extend(
        [
            "[harness]",
            f'default = "{harness}"',
            f"{harness}_bin = {json.dumps(str(binary))}",
            f"{harness}_args = {json.dumps(list(args))}",
            "",
        ]
    )
    path = Path(work) / "se.toml"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def cli_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for a real ``python -m se`` subprocess (offline by default)."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(SRC), existing) if part)
    env["PYTHONIOENCODING"] = "utf-8"
    for name in ("SE_PROVIDER", "SE_MODEL_PROVIDER"):
        env.pop(name, None)
    for name in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(name, None)
    if extra:
        env.update(extra)
    return env


def run_cli(
    work: Path | str,
    idea: str,
    *,
    env_extra: dict[str, str] | None = None,
    timeout: float = 300.0,
) -> subprocess.CompletedProcess[str]:
    """Run the real CLI entry ``python -m se run --idea ...`` with cwd=*work*."""
    return subprocess.run(
        [sys.executable, "-m", "se", "run", "--idea", idea],
        cwd=str(work),
        env=cli_env(env_extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def run_id_of(proc: subprocess.CompletedProcess[str]) -> str:
    """Extract the run-id the CLI printed; fail loudly with stderr on a bad exit."""
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    run_id = lines[-1] if lines else ""
    _assert(
        proc.returncode == 0 and bool(run_id) and "\n" not in run_id,
        "se run 未成功：exit="
        f"{proc.returncode} stdout={proc.stdout.strip()[-300:]!r} "
        f"stderr={proc.stderr.strip()[-700:]!r}",
    )
    _assert("Traceback" not in proc.stderr, f"se run stderr 出现 Traceback：{proc.stderr[-500:]}")
    return run_id


def worktree_path(work: Path | str, run_id: str, ticket_id: str = TICKET_ID) -> Path:
    return Path(work) / ".se" / "worktrees" / run_id / ticket_id


def log_dir_of(run_dir: Path | str, ticket_id: str = TICKET_ID) -> Path:
    return Path(run_dir) / "logs" / ticket_id


def assert_logs(run_dir: Path | str, ticket_id: str = TICKET_ID) -> Path:
    """Assert the four standard per-ticket log files exist; return the log dir."""
    logs = log_dir_of(run_dir, ticket_id)
    for name in ("input.json", "stdout.log", "stderr.log", "result.json"):
        _assert((logs / name).is_file(), f"缺日志文件：{logs / name}")
    return logs
