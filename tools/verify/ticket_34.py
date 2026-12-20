#!/usr/bin/env python3
"""#34 验收：rerun-ticket 语义、拒绝原因、幂等与 paused 边界重跑。

本脚本由不实现该票的一方编写（D-098），全程离线，只经公开 CLI
``uv run --project <worktree> se run``、控制文件与磁盘产物断言。

覆盖点：
1. RUNNING 拒绝：T1.1 的票 RUNNING 期间投递 rerun-ticket，命令进入
   control/rejected/<uuid>.json + reason code=TASK_RUNNING（message/at 非空），
   run 不被破坏，当前票正常完成。
2. DONE 拒绝：T1.1 已 DONE 后（T2.1 派发前 paused 边界）投递 rerun-ticket，
   驳回 code=TASK_DONE，任务状态与尝试/票数量不变。
3. 预算耗尽拒绝：T1.1 三次尝试耗尽进入 NEEDS_HUMAN/quarantine 后投递，
   驳回 code=BUDGET_EXHAUSTED，reason 说明预算耗尽/需 adjudicate retry，
   不新增尝试/票/派发，且被拒不占幂等键（同名重提仍被重新消费）。
4. paused 边界合法重跑：T1.1 attempt 1 失败后停在重试前，提交带多余
   ``attempt: 99`` / ``extra`` 字段的 rerun-ticket；命令被接受进 control/done/
   而非 rejected；paused 期间不派发；resume 后只产生一个编号为已有 attempts+1
   （本例为 2）的新尝试，旧 attempt 1 记录保留，新票 attempt_no=2（不是 99），
   无重复票/重复派发；下游 T2.1（deps T1.1）解锁并最终 completed 封存。
   同一文件名先因 TASK_RUNNING 被拒、再提交合法请求被接受，验证被拒不占幂等键。
5. 非法命令 INVALID_COMMAND：缺 task_id、task_id 非字符串、task_id 指向
   不存在任务项（含票 ID），均进入 rejected/ 且 reason.code=INVALID_COMMAND，
   run 继续/不受影响。
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import psutil

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")
SINGLE_MARKER = "single-task-34"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （复用规划文档契约与 artifact 推断风格）

PLANNING = ticket_15e.PLANNING
DOC_PLANNING = ticket_15e.DOC_PLANNING
ALL_PLANNING_ARTIFACTS = {entry[1] for entry in PLANNING}

_PROBE_APP = (
    'probe_cmd: python -c "import pathlib, sys; '
    "sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)\"\n"
)
_PROBE_LIB = (
    'probe_cmd: python -c "import pathlib, sys; '
    "sys.exit(0 if pathlib.Path('src/lib.py').is_file() else 1)\"\n"
)
_TC_HEAD = "requirement: REQ-01\npreconditions: 临时目录\n"
_DEPLOY = 'deploy_cmd: python -c "import sys; sys.exit(0)"\n'

MULTI_TEST = (
    "### TC-01\n\n"
    + _TC_HEAD
    + "input: T1.1\nexpected: src/app.py 存在\n"
    + _DEPLOY
    + _PROBE_APP
    + "\n### TC-02\n\n"
    + _TC_HEAD
    + "input: T2.1\nexpected: src/lib.py 存在\n"
    + _DEPLOY
    + _PROBE_LIB
)

_META_APP = (
    "<!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; "
    "allowed-files: src/app.py; retry-limit: 3; scope: app -->"
)
_META_LIB = (
    "<!-- id: T2.1; kind: coding; deps: T1.1; design-section: 2; test-cases: TC-02; "
    "allowed-files: src/lib.py; retry-limit: 3; scope: lib -->"
)
MULTI_TASK = f"## Phase 1\n\n- [ ] T1.1 创建 app {_META_APP}\n- [ ] T2.1 创建 lib {_META_LIB}\n"

FAKE_CLAUDE = r"""
import json
import os
import sys
import time
from pathlib import Path


def _package():
    for arg in reversed(sys.argv[1:]):
        if arg.endswith(".json") and Path(arg).is_file():
            try:
                return json.loads(Path(arg).read_text(encoding="utf-8"))
            except ValueError:
                pass
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    start = raw.find("{")
    if start != -1:
        try:
            return json.loads(raw[start:])
        except ValueError:
            pass
    raise SystemExit("fake claude: missing input package")


package = _package()
ticket = package.get("ticket") or package.get("ticket_data") or {}
task_id = str(ticket.get("task_id") or "")
attempt = int(ticket.get("attempt_no") or 0)
ticket_id = str(ticket.get("id") or "")
mode = os.environ.get("SE34_MODE", "")
fake_dir = Path(os.environ["SE34_FAKE_DIR"])
fake_dir.mkdir(parents=True, exist_ok=True)
with (fake_dir / "calls.ndjson").open("a", encoding="utf-8") as handle:
    handle.write(
        json.dumps(
            {"task_id": task_id, "attempt": attempt, "ticket_id": ticket_id},
            ensure_ascii=False,
        )
        + "\n"
    )


def wait_release(name):
    (fake_dir / f"started-{name}").write_text(str(os.getpid()), encoding="utf-8")
    deadline = time.time() + float(os.environ.get("SE34_WAIT_S", "90"))
    release = fake_dir / f"release-{name}"
    while time.time() < deadline:
        if release.exists():
            return
        time.sleep(0.02)
    raise SystemExit(f"fake claude wait timeout: {name}")


def write_success(rel_path, marker):
    target = Path(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"# {marker}\nVALUE = {marker!r}\n", encoding="utf-8")
    envelope = {
        "files_modified": [{"path": rel_path, "change": "created"}],
        "evidence": [{"type": "log", "ref": rel_path, "summary": f"created {rel_path}"}],
        "payload": {},
        "self_report": f"34 fake CLI {ticket_id}",
    }
    Path(package["result_path"]).write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


if mode == "run_a":
    if task_id == "T1.1" and attempt == 1:
        wait_release("T1.1-a1")
        write_success("src/app.py", "app-34-a")
    elif task_id == "T2.1" and attempt == 1:
        wait_release("T2.1-a1")
        write_success("src/lib.py", "lib-34-a")
    else:
        raise SystemExit(2)
elif mode == "budget":
    raise SystemExit(1)
elif mode == "run_c":
    if task_id == "T1.1" and attempt == 1:
        wait_release("T1.1-a1")
        raise SystemExit(1)
    elif task_id == "T1.1" and attempt >= 2:
        write_success("src/app.py", f"app-34-c-a{attempt}")
    elif task_id == "T2.1" and attempt == 1:
        write_success("src/lib.py", "lib-34-c")
    else:
        raise SystemExit(2)
else:
    raise SystemExit(3)
"""


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [
            item if isinstance(item, str) else item.get("text", "")
            for item in value
            if isinstance(item, str) or isinstance(item, dict)
        ]
        return "\n".join(part for part in parts if isinstance(part, str))
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return value["text"]
    return ""


def _split_messages(messages: Any) -> tuple[str, str]:
    system_parts: list[str] = []
    user_parts: list[str] = []
    if not isinstance(messages, list):
        return "", ""
    for message in messages:
        if not isinstance(message, dict):
            continue
        text = _message_text(message.get("content"))
        role = message.get("role")
        if role == "system":
            system_parts.append(text)
        elif role == "user":
            user_parts.append(text)
    return "\n".join(system_parts), "\n".join(user_parts)


def _infer_artifact(text: str, index: int) -> str:
    matches = [artifact for _, artifact, *_ in DOC_PLANNING if artifact in text]
    if len(matches) == 1:
        return matches[0]
    return DOC_PLANNING[index % len(DOC_PLANNING)][1]


def _is_review(system: str, user: str, reviewer_prompt: str) -> bool:
    combined = f"{system}\n{user}"
    if '"verdict"' in combined:
        return True
    if reviewer_prompt and reviewer_prompt.strip() in system.strip():
        return True
    if "reviewer（审查者）" in system or "只读审查 diff" in system:
        return True
    return "verdict" in system and "rubric" in system


def _review_content() -> str:
    return json.dumps(
        {
            "verdict": "PASSED",
            "rubric": [
                {
                    "item": "34-rerun",
                    "status": "PASSED",
                    "evidence": "offline fake provider",
                }
            ],
        },
        ensure_ascii=False,
    )


def _body_for(artifact: str, single: bool) -> str:
    if single and artifact in {"task.md", "test.md"}:
        return ticket_15e.BODIES[artifact]
    if artifact == "test.md":
        return MULTI_TEST
    if artifact == "task.md":
        return MULTI_TASK
    return ticket_15e.BODIES[artifact]


def _document(artifact: str, doc_id: str, role: str, deps: list[str], single: bool) -> str:
    return (
        "---\n"
        f"doc_id: {doc_id}\n"
        f"type: {doc_id}\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        f"depends_on: [{', '.join(deps)}]\n"
        f"author_role: {role}\n"
        "created_at: 2026-12-14T00:00:00Z\n"
        "---\n\n"
        f"<!-- offline-fake-34: {artifact} -->\n\n"
        f"{_body_for(artifact, single)}"
    )


class FakeProvider:
    """OpenAI-compatible offline server: custom docs and review PASSED."""

    def __init__(self, reviewer_prompt: str) -> None:
        self._lock = threading.Lock()
        self._index = 0
        self._reviewer_prompt = reviewer_prompt.strip()
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []

    def artifacts(self) -> list[str]:
        with self._lock:
            return [str(item["artifact"]) for item in self.planning_requests]

    def respond(self, body: dict[str, Any]) -> str:
        system, user = _split_messages(body.get("messages") or [])
        record: dict[str, Any] = {
            "model": body.get("model"),
            "system": system,
            "user": user,
            "response_format": body.get("response_format"),
        }
        combined = f"{system}\n{user}"
        if _is_review(system, user, self._reviewer_prompt):
            with self._lock:
                self.review_requests.append(record)
            return _review_content()
        schema = ticket_15e._extract_schema(system)
        if ticket_15e._is_goal_schema(schema):
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(idea_match.group(1).strip() if idea_match else "34 rerun"),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            return json.dumps(ticket_15e.review_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            return json.dumps(ticket_15e.author_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_discussion_request(system, user):
            with self._lock:
                record["artifact"] = "discussion.md"
                record["single"] = SINGLE_MARKER in combined
                self.planning_requests.append(record)
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        with self._lock:
            index = self._index
            self._index += 1
            artifact = _infer_artifact(combined, index)
            record["artifact"] = artifact
            record["single"] = SINGLE_MARKER in combined
            self.planning_requests.append(record)
        entry = next(item for item in PLANNING if item[1] == artifact)
        content = _document(artifact, entry[2], entry[3], list(entry[4]), SINGLE_MARKER in combined)
        ticket_15e.remember_proposal(artifact, content)
        payload = {
            "artifact": artifact,
            "content": content,
        }
        return json.dumps(payload, ensure_ascii=False)


def _make_handler(provider: FakeProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                body = {}
            content = provider.respond(body)
            reply = {
                "id": "chatcmpl-34",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model") or "offline-doc-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
            data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    return Handler


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        upper = name.upper()
        if upper.startswith("ANTHROPIC_") or name in {
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
        }:
            env.pop(name, None)
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    if extra:
        env.update(extra)
    return env


def _write_config(work: Path, *, base_url: str, script: Path) -> None:
    (work / "se.toml").write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                'name = "offline-doc-model"',
                'api_key_env = "SE_FAKE_KEY"',
                "request_timeout_s = 120",
                "",
                "[run]",
                "max_concurrency = 1",
                "tick_interval_ms = 50",
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
                "[timeouts]",
                "coding_s = 180",
                "probe_s = 120",
                "",
            ]
        ),
        encoding="utf-8",
    )


@dataclass
class Running:
    proc: subprocess.Popen[bytes]
    out: Path
    err: Path
    label: str

    def stdout(self) -> str:
        return _safe_text(self.out)

    def stderr(self) -> str:
        return _safe_text(self.err)

    def tail(self, limit: int = 1600) -> str:
        out = self.stdout().strip()[-limit:]
        err = self.stderr().strip()[-limit:]
        return f"[{self.label}] rc={self.proc.poll()}\nSTDOUT:\n{out}\nSTDERR:\n{err}"


def _safe_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _safe_json(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _start(cmd: list[str], cwd: Path, env: dict[str, str], label: str) -> Running:
    out = cwd / f".{label}.stdout.log"
    err = cwd / f".{label}.stderr.log"
    with out.open("wb") as out_handle, err.open("wb") as err_handle:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out_handle,
            stderr=err_handle,
        )
    return Running(proc=proc, out=out, err=err, label=label)


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    root: psutil.Process | None = None
    children: list[psutil.Process] = []
    try:
        root = psutil.Process(proc.pid)
        children = root.children(recursive=True)
    except psutil.Error:
        root = None
    for child in reversed(children):
        try:
            child.terminate()
        except psutil.Error:
            pass
    if root is not None:
        try:
            root.terminate()
        except psutil.Error:
            pass
    targets = ([root] if root is not None else []) + children
    _, alive = psutil.wait_procs(targets, timeout=3)
    for item in alive:
        try:
            item.kill()
        except psutil.Error:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _snapshot(run_dir: Path | None, running: Running | None = None) -> str:
    lines: list[str] = []
    if run_dir is not None:
        state = _safe_json(run_dir / "state.json")
        manifest = _safe_json(run_dir / "manifest.json")
        if state is not None:
            tasks = [
                {
                    "id": item.get("id"),
                    "status": item.get("status"),
                    "attempt": item.get("attempt"),
                    "attempts": [
                        {"attempt_no": entry.get("attempt_no"), "outcome": entry.get("outcome")}
                        for entry in item.get("attempts") or []
                        if isinstance(entry, dict)
                    ],
                }
                for item in state.get("tasks") or []
                if isinstance(item, dict)
            ]
            tickets = [
                {
                    "id": item.get("id"),
                    "task_id": item.get("task_id"),
                    "attempt_no": item.get("attempt_no"),
                    "status": item.get("status"),
                    "executor": item.get("executor"),
                }
                for item in state.get("tickets") or []
                if isinstance(item, dict)
            ]
            lines.append(
                "STATE "
                + json.dumps(
                    {"status": state.get("status"), "tasks": tasks, "tickets": tickets},
                    ensure_ascii=False,
                )
            )
        if manifest is not None:
            lines.append(
                "MANIFEST "
                + json.dumps({"sealed_at": manifest.get("sealed_at")}, ensure_ascii=False)
            )
        events_path = run_dir / "events.jsonl"
        if events_path.is_file():
            names: list[str] = []
            for line in _safe_text(events_path).splitlines()[-25:]:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    names.append(str(event.get("event")))
            lines.append("EVENTS_TAIL " + json.dumps(names, ensure_ascii=False))
        control = run_dir / "control"
        for label, path in (
            ("PENDING", control),
            ("DONE", control / "done"),
            ("REJECTED", control / "rejected"),
        ):
            if path.is_dir():
                names = sorted(item.name for item in path.glob("*.json"))
                lines.append(f"{label} {json.dumps(names, ensure_ascii=False)}")
        rejected = control / "rejected"
        if rejected.is_dir():
            reasons: dict[str, Any] = {}
            for item in sorted(rejected.glob("*.reason.json")):
                data = _safe_json(item)
                reasons[item.name] = None if data is None else data.get("code")
            if reasons:
                lines.append("REJECTED_CODES " + json.dumps(reasons, ensure_ascii=False))
    if running is not None:
        lines.append(running.tail())
    return "\n".join(lines)


def _wait_for(
    predicate: Callable[[], Any],
    timeout: float,
    message: str,
    snapshot: Callable[[], str] | None = None,
    interval: float = 0.05,
) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = predicate()
        except AssertionError:
            raise
        except Exception:
            value = None
        if value:
            return value
        if time.monotonic() >= deadline:
            detail = snapshot() if snapshot is not None else ""
            raise AssertionError(f"{message}\n{detail}")
        time.sleep(interval)


def _place_control(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: dict[str, Any]) -> None:
    _place_control(run_dir, name, json.dumps(payload, ensure_ascii=False))


def _task_map(state: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not state:
        return {}
    return {
        str(task.get("id")): task for task in state.get("tasks") or [] if isinstance(task, dict)
    }


def _tickets(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not state:
        return []
    return [item for item in state.get("tickets") or [] if isinstance(item, dict)]


def _coding_tickets(state: dict[str, Any] | None, task_id: str) -> list[dict[str, Any]]:
    return [
        item
        for item in _tickets(state)
        if item.get("task_id") == task_id and item.get("executor") == "cli"
    ]


def _task_running(state: dict[str, Any] | None, task_id: str, attempt: int | None = None) -> bool:
    task = _task_map(state).get(task_id)
    if not task or task.get("status") != "RUNNING":
        return False
    if attempt is not None and task.get("attempt") != attempt:
        return False
    return any(
        item.get("task_id") == task_id
        and item.get("status") == "RUNNING"
        and (attempt is None or item.get("attempt_no") == attempt)
        for item in _tickets(state)
    )


def _fake_calls(fake_dir: Path) -> list[dict[str, Any]]:
    path = fake_dir / "calls.ndjson"
    if not path.is_file():
        return []
    calls: list[dict[str, Any]] = []
    for line in _safe_text(path).splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            calls.append(item)
    return calls


def _has_fake_call(fake_dir: Path, task_id: str, attempt: int | None = None) -> bool:
    return any(
        call.get("task_id") == task_id and (attempt is None or call.get("attempt") == attempt)
        for call in _fake_calls(fake_dir)
    )


def _find_run_dirs(work: Path) -> list[Path]:
    runs = work / "runs"
    if not runs.is_dir():
        return []
    return [
        item for item in sorted(runs.iterdir()) if item.is_dir() and (item / "state.json").is_file()
    ]


def _reason_fields(reason: dict[str, Any], name: str, expected_code: str) -> None:
    _assert(
        reason.get("code") == expected_code,
        f"#34 rejected/{name[:-5]}.reason.json code={reason.get('code')!r}，"
        f"期望 {expected_code!r}：{reason!r}",
    )
    message = reason.get("message")
    _assert(
        isinstance(message, str) and bool(message.strip()),
        f"#34 rejected reason.message 为空或非字符串：{reason!r}",
    )
    at = reason.get("at")
    _assert(
        isinstance(at, str) and bool(at.strip()),
        f"#34 rejected reason.at 为空或非字符串：{reason!r}",
    )


def _assert_json_preserved(path: Path, payload: dict[str, Any]) -> None:
    _assert(path.is_file(), f"#34 缺少被拒原命令文件：{path}")
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise AssertionError(f"#34 rejected 原命令不是合法 JSON：{path}") from exc
    _assert(loaded == payload, f"#34 rejected 原命令内容改变：{loaded!r} != {payload!r}")


def _rejection_if_ready(run_dir: Path, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    control = run_dir / "control"
    rejected = control / "rejected"
    reason_path = rejected / f"{name[:-5]}.reason.json"
    if (control / name).exists() or not (rejected / name).is_file() or not reason_path.is_file():
        return None
    _assert_json_preserved(rejected / name, payload)
    reason = _safe_json(reason_path)
    _assert(reason is not None, f"#34 rejected reason 不是 JSON 对象：{reason_path}")
    return reason


def _poll_rejection(
    run_dir: Path,
    name: str,
    payload: dict[str, Any],
    timeout: float,
) -> dict[str, Any] | None:
    """Return a rejection reason if consumed within *timeout*, else None.

    Some implementations poll control while a ticket is RUNNING; others consume
    it right after the child returns while the RUNNING state is still current.
    The caller releases the blocked child when this short window times out.
    """
    deadline = time.monotonic() + timeout
    while True:
        reason = _rejection_if_ready(run_dir, name, payload)
        if reason is not None:
            return reason
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


def _wait_rejected(
    run_dir: Path,
    name: str,
    payload: dict[str, Any],
    snapshot: Callable[[], str],
    timeout: float = 15,
    expected_code: str = "INVALID_COMMAND",
) -> dict[str, Any]:
    control = run_dir / "control"
    rejected = control / "rejected"
    reason_path = rejected / f"{name[:-5]}.reason.json"
    _wait_for(
        lambda: (
            not (control / name).exists() and (rejected / name).is_file() and reason_path.is_file()
        ),
        timeout,
        f"#34 命令 {name} 未在 {timeout}s 内被移入 rejected/ 并写 reason"
        f"（期望 code={expected_code}；当前可能仍 pending 或未实现）",
        snapshot,
    )
    _assert_json_preserved(rejected / name, payload)
    reason = _safe_json(reason_path)
    _assert(reason is not None, f"#34 rejected reason 不是 JSON 对象：{reason_path}")
    _reason_fields(reason, name, expected_code)
    return reason


def _wait_done(
    run_dir: Path,
    name: str,
    snapshot: Callable[[], str],
    timeout: float = 15,
) -> dict[str, Any] | None:
    control = run_dir / "control"
    done = control / "done"
    _wait_for(
        lambda: not (control / name).exists() and (done / name).is_file(),
        timeout,
        f"#34 命令 {name} 未在 {timeout}s 内被接受并移入 control/done/",
        snapshot,
    )
    return _safe_json(done / name)


def _wait_completed(
    run_dir: Path,
    running: Running,
    timeout: float,
    snapshot: Callable[[], str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + timeout
    state: dict[str, Any] = {}
    manifest: dict[str, Any] = {}
    while True:
        state = _safe_json(run_dir / "state.json") or {}
        manifest = _safe_json(run_dir / "manifest.json") or {}
        sealed = isinstance(manifest.get("sealed_at"), str) and bool(
            str(manifest.get("sealed_at")).strip()
        )
        if state.get("status") == "completed" and sealed:
            break
        _assert(state.get("status") != "failed", f"#34 run 最终 failed\n{snapshot()}")
        if running.proc.poll() is not None:
            _assert(
                state.get("status") == "completed" and sealed,
                f"#34 se run 提前退出 rc={running.proc.poll()} 且未 completed/sealed\n{snapshot()}",
            )
            break
        _assert(
            time.monotonic() < deadline,
            f"#34 run 未在 {timeout}s 内 completed 并封存\n{snapshot()}",
        )
        time.sleep(0.05)
    rc = running.proc.wait(timeout=15)
    _assert(rc == 0, f"#34 se run 退出码 {rc}，期望 0\n{running.tail()}")
    return _safe_json(run_dir / "state.json") or state, _safe_json(
        run_dir / "manifest.json"
    ) or manifest


def _setup_work(root: Path, name: str, base_url: str, mode: str) -> tuple[Path, Path, Path]:
    work = root / name
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    return work, fake_dir, script


def _env_for(fake_dir: Path, mode: str) -> dict[str, str]:
    return _clean_env(
        {
            "SE34_MODE": mode,
            "SE34_FAKE_DIR": str(fake_dir),
            "SE34_WAIT_S": "90",
        }
    )


def _run_a(provider: FakeProvider, root: Path, base_url: str) -> None:
    del provider
    work, fake_dir, _script = _setup_work(root, "run-a", base_url, "run_a")
    running = _start(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "34 multi-task-34 run-a"],
        work,
        _env_for(fake_dir, "run_a"),
        "se34-a",
    )
    try:
        _run_a_flow(work, fake_dir, running)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _run_a_flow(work: Path, fake_dir: Path, running: Running) -> None:
    run_dir = _wait_for(
        lambda: (_find_run_dirs(work) or [None])[0],
        30,
        "#34 A 未找到 run 目录",
        lambda: _snapshot(None, running),
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"

    # --- 1. T1.1 RUNNING 时投递 rerun-ticket -> 拒绝 TASK_RUNNING，run 继续。 ---
    _wait_for(
        lambda: (
            (fake_dir / "started-T1.1-a1").is_file()
            and _task_running(_safe_json(run_dir / "state.json"), "T1.1", 1)
        ),
        60,
        "#34 A T1.1 未进入 RUNNING（假 claude 未启动或被阻塞）",
        snapshot,
    )
    r_running = "00000000-0000-4000-8434-00000000a001.json"
    pause_a = "00000000-0000-4000-8434-00000000a002.json"
    payload_running = {"type": "rerun-ticket", "task_id": "T1.1"}
    _place_json(run_dir, r_running, payload_running)
    _place_json(run_dir, pause_a, {"type": "pause", "kill_running": False})
    reason_running = _poll_rejection(run_dir, r_running, payload_running, timeout=2.0)
    if reason_running is None:
        # 兼容在子进程返回后、状态尚未更新时消费控制的实现：放行当前票。
        (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
        reason_running = _wait_rejected(
            run_dir,
            r_running,
            payload_running,
            snapshot,
            timeout=15,
            expected_code="TASK_RUNNING",
        )
    else:
        state = _safe_json(run_dir / "state.json")
        _assert(
            _task_running(state, "T1.1", 1),
            f"#34 A 拒绝 rerun-ticket 时 T1.1 应仍为 RUNNING\n{snapshot()}",
        )
        _assert(
            running.proc.poll() is None,
            f"#34 A RUNNING 拒绝后 se run 不应退出 rc={running.proc.poll()}\n{snapshot()}",
        )
        _assert(
            not _has_fake_call(fake_dir, "T1.1", 2) and not _coding_tickets(state, "T1.1")[1:],
            f"#34 A TASK_RUNNING 拒绝不应派发新票/新尝试\n{snapshot()}",
        )
        (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
    _reason_fields(reason_running, r_running, "TASK_RUNNING")
    _assert(
        not (done / r_running).exists(),
        f"#34 A RUNNING 被拒命令不应出现在 done/：{r_running}\n{snapshot()}",
    )
    state = _safe_json(run_dir / "state.json")
    _assert(
        not _has_fake_call(fake_dir, "T1.1", 2) and not _coding_tickets(state, "T1.1")[1:],
        f"#34 A TASK_RUNNING 拒绝不应派发新票/新尝试\n{snapshot()}",
    )
    _assert(
        running.proc.poll() is None,
        f"#34 A RUNNING 拒绝后 se run 不应退出 rc={running.proc.poll()}\n{snapshot()}",
    )

    # --- 2. pause 后 T1.1 正常完成进入 paused；T1.1 DONE 时 rerun -> TASK_DONE。 ---
    paused_state = _wait_for(
        lambda: (
            state
            if (state := _safe_json(run_dir / "state.json")) is not None
            and state.get("status") == "paused"
            and _task_map(state).get("T1.1", {}).get("status") == "DONE"
            and _task_map(state).get("T1.1", {}).get("attempt") == 1
            and [
                item.get("outcome")
                for item in _task_map(state).get("T1.1", {}).get("attempts") or []
                if isinstance(item, dict)
            ]
            == ["PASS"]
            and _task_map(state).get("T2.1", {}).get("attempt") == 0
            and _task_map(state).get("T2.1", {}).get("status") not in {"RUNNING", "DONE"}
            and not _has_fake_call(fake_dir, "T2.1")
            else None
        ),
        30,
        "#34 A T1.1 成功后未在 T2.1 派发前进入 paused（当前票应正常完成）",
        snapshot,
    )
    _wait_done(run_dir, pause_a, snapshot, 15)
    _assert(
        not (fake_dir / "started-T2.1-a1").exists() and not _coding_tickets(paused_state, "T2.1"),
        f"#34 A paused 后不应派发 T2.1\n{snapshot()}",
    )
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        not str(manifest.get("sealed_at") or "").strip(),
        f"#34 A paused 时 manifest 不应已封存：{manifest!r}",
    )
    _assert(running.proc.poll() is None, f"#34 A paused 时进程不应退出\n{snapshot()}")

    before_done_state = _safe_json(run_dir / "state.json") or {}
    before_t1 = _task_map(before_done_state).get("T1.1") or {}
    before_attempts = copy.deepcopy(before_t1.get("attempts") or [])
    before_ticket_ids = [item.get("id") for item in _tickets(before_done_state)]

    r_done = f"{uuid.uuid4()}.json"
    payload_done = {"type": "rerun-ticket", "task_id": "T1.1"}
    _place_json(run_dir, r_done, payload_done)
    reason_done = _wait_rejected(
        run_dir, r_done, payload_done, snapshot, timeout=15, expected_code="TASK_DONE"
    )
    _reason_fields(reason_done, r_done, "TASK_DONE")
    _assert(
        not (done / r_done).exists(),
        f"#34 A TASK_DONE 被拒命令不应出现在 done/：{r_done}\n{snapshot()}",
    )
    after_state = _safe_json(run_dir / "state.json") or {}
    after_t1 = _task_map(after_state).get("T1.1") or {}
    _assert(
        after_t1.get("status") == "DONE"
        and after_t1.get("attempt") == 1
        and after_t1.get("attempts") == before_attempts,
        f"#34 A TASK_DONE 拒绝不应改变 T1.1 状态/尝试：{after_t1!r}",
    )
    _assert(
        [item.get("id") for item in _tickets(after_state)] == before_ticket_ids,
        f"#34 A TASK_DONE 拒绝不应新增票\n{snapshot()}",
    )
    _assert(
        not _has_fake_call(fake_dir, "T2.1")
        and _task_map(after_state).get("T2.1", {}).get("attempt") == 0,
        f"#34 A TASK_DONE 拒绝不应触发 T2.1 派发\n{snapshot()}",
    )
    _assert(
        running.proc.poll() is None
        and after_state.get("status") == "paused"
        and not str((_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or "").strip(),
        f"#34 A TASK_DONE 拒绝破坏了 paused 常驻 run\n{snapshot()}",
    )

    # --- 5. 非法 rerun-ticket -> INVALID_COMMAND，run 不受影响。 ---
    invalid_cases: list[tuple[str, dict[str, Any]]] = [
        ("00000000-0000-4000-8434-0000000000b1.json", {"type": "rerun-ticket"}),
        (
            "00000000-0000-4000-8434-0000000000b2.json",
            {"type": "rerun-ticket", "task_id": 123},
        ),
        (
            "00000000-0000-4000-8434-0000000000b3.json",
            {"type": "rerun-ticket", "task_id": "T9.9"},
        ),
        (
            "00000000-0000-4000-8434-0000000000b4.json",
            {"type": "rerun-ticket", "task_id": "T1.1-a1-N_code"},
        ),
    ]
    for name, payload in invalid_cases:
        _place_json(run_dir, name, payload)
    for name, payload in invalid_cases:
        reason = _wait_rejected(
            run_dir, name, payload, snapshot, timeout=15, expected_code="INVALID_COMMAND"
        )
        _reason_fields(reason, name, "INVALID_COMMAND")
        _assert(
            not (done / name).exists(),
            f"#34 A 非法命令 {name} 不应出现于 done/",
        )
    invalid_state = _safe_json(run_dir / "state.json") or {}
    _assert(
        invalid_state.get("status") == "paused"
        and not _has_fake_call(fake_dir, "T2.1")
        and _task_map(invalid_state).get("T2.1", {}).get("attempt") == 0
        and running.proc.poll() is None,
        f"#34 A 非法命令处理后 paused run 不应受影响\n{snapshot()}",
    )

    # --- resume 后 T2.1 派发并完成封存。 ---
    resume_a = f"{uuid.uuid4()}.json"
    _place_json(run_dir, resume_a, {"type": "resume"})
    _wait_for(
        lambda: (
            _task_running(_safe_json(run_dir / "state.json"), "T2.1", 1)
            and (fake_dir / "started-T2.1-a1").is_file()
        ),
        30,
        "#34 A resume 后未派发 T2.1-a1",
        snapshot,
    )
    _wait_done(run_dir, resume_a, snapshot, 10)
    (fake_dir / "release-T2.1-a1").write_text("go", encoding="utf-8")
    final_state, final_manifest = _wait_completed(run_dir, running, 45, snapshot)
    tasks = _task_map(final_state)
    for task_id in ("T1.1", "T2.1"):
        task = tasks.get(task_id, {})
        attempts = [item for item in task.get("attempts") or [] if isinstance(item, dict)]
        _assert(
            task.get("status") == "DONE"
            and task.get("attempt") == 1
            and len(attempts) == 1
            and attempts[0].get("attempt_no") == 1
            and attempts[0].get("outcome") == "PASS",
            f"#34 A 任务 {task_id} 最终尝试异常：{task!r}\n{snapshot()}",
        )
    _assert(
        tasks["T2.1"].get("deps") == ["T1.1"],
        f"#34 A T2.1 应依赖 T1.1：{tasks['T2.1'].get('deps')!r}",
    )
    cli_t1 = _coding_tickets(final_state, "T1.1")
    cli_t2 = _coding_tickets(final_state, "T2.1")
    _assert(
        len(cli_t1) == 1
        and cli_t1[0].get("attempt_no") == 1
        and len(cli_t2) == 1
        and cli_t2[0].get("attempt_no") == 1,
        f"#34 A 编码票应恰为一任务一票：T1={cli_t1!r} T2={cli_t2!r}\n{snapshot()}",
    )
    ticket_ids = [item.get("id") for item in _tickets(final_state)]
    _assert(
        len(ticket_ids) == len(set(ticket_ids))
        and all(item.get("status") != "RUNNING" for item in _tickets(final_state)),
        f"#34 A 结束时出现重复票或 RUNNING 票：{ticket_ids!r}\n{snapshot()}",
    )
    _assert(
        isinstance(final_manifest.get("sealed_at"), str)
        and bool(str(final_manifest.get("sealed_at")).strip()),
        f"#34 A manifest.sealed_at 为空：{final_manifest!r}",
    )
    for name in (pause_a, resume_a):
        _assert(
            (done / name).is_file(),
            f"#34 A 已完成命令缺少 done/{name}\n{snapshot()}",
        )
    rejected_expected = [(r_running, "TASK_RUNNING"), (r_done, "TASK_DONE")] + [
        (name, "INVALID_COMMAND") for name, _payload in invalid_cases
    ]
    for name, expected_code in rejected_expected:
        _assert(
            (rejected / name).is_file() and not (done / name).exists(),
            f"#34 A rejected/{name} 丢失或误入 done/\n{snapshot()}",
        )
        reason = _safe_json(rejected / f"{name[:-5]}.reason.json")
        _assert(reason is not None, f"#34 A 缺少 rejected/{name[:-5]}.reason.json")
        _reason_fields(reason, name, expected_code)
    pending = sorted(item.name for item in control.glob("*.json"))
    _assert(not pending, f"#34 A control/ 仍滞留待处理命令：{pending!r}")
    stdout_lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
    _assert(
        bool(stdout_lines) and stdout_lines[-1] == run_dir.name,
        f"#34 A se run 末行未打印 run-id={run_dir.name!r}：{stdout_lines[-3:]!r}",
    )


def _run_b(provider: FakeProvider, root: Path, base_url: str) -> None:
    del provider
    work, fake_dir, _script = _setup_work(root, "run-b", base_url, "budget")
    running = _start(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "34 single-task-34 budget"],
        work,
        _env_for(fake_dir, "budget"),
        "se34-b",
    )
    try:
        _run_b_flow(work, fake_dir, running)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _run_b_flow(work: Path, fake_dir: Path, running: Running) -> None:
    run_dir = _wait_for(
        lambda: (_find_run_dirs(work) or [None])[0],
        30,
        "#34 B 未找到 run 目录",
        lambda: _snapshot(None, running),
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"

    exhausted = _wait_for(
        lambda: (
            state
            if (state := _safe_json(run_dir / "state.json")) is not None
            and state.get("status") == "needs_human"
            and _task_map(state).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
            and len(_task_map(state).get("T1.1", {}).get("attempts") or []) == 3
            else None
        ),
        90,
        "#34 B T1.1 三次尝试后未进入 NEEDS_HUMAN",
        snapshot,
    )
    _assert(
        running.proc.poll() is None,
        f"#34 B 常驻模式 needs_human 时不应退出 rc={running.proc.poll()}\n{snapshot()}",
    )
    _assert(
        not str((_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or "").strip(),
        f"#34 B needs_human 时 manifest 不应封存\n{snapshot()}",
    )
    t1 = _task_map(exhausted).get("T1.1") or {}
    attempts_before = copy.deepcopy(t1.get("attempts") or [])
    _assert(
        [item.get("outcome") for item in attempts_before if isinstance(item, dict)]
        == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT"]
        and t1.get("attempt") == 3,
        f"#34 B 三次尝试记录异常：{t1!r}",
    )
    quarantine = t1.get("quarantine")
    quarantine_path = (
        run_dir / str(quarantine)
        if isinstance(quarantine, str) and quarantine
        else run_dir / "quarantine" / "T1.1"
    )
    _assert(
        quarantine_path.is_dir(),
        f"#34 B 预算耗尽后缺少隔离区 {quarantine_path}\n{snapshot()}",
    )
    ticket_ids_before = [item.get("id") for item in _tickets(exhausted)]
    calls_before = len(_fake_calls(fake_dir))
    _assert(calls_before == 3, f"#34 B 预算耗尽前应恰有 3 次尝试调用，实际 {calls_before}")

    # --- 3. 预算耗尽时 rerun-ticket -> BUDGET_EXHAUSTED，不增加尝试/票/派发。 ---
    r_budget = f"{uuid.uuid4()}.json"
    payload_budget = {"type": "rerun-ticket", "task_id": "T1.1"}
    _place_json(run_dir, r_budget, payload_budget)
    reason = _wait_rejected(
        run_dir, r_budget, payload_budget, snapshot, timeout=15, expected_code="BUDGET_EXHAUSTED"
    )
    _reason_fields(reason, r_budget, "BUDGET_EXHAUSTED")
    message = str(reason.get("message") or "").lower()
    _assert(
        any(
            word in message for word in ("budget", "预算", "exhaust", "耗尽", "adjudicate", "retry")
        ),
        f"#34 B BUDGET_EXHAUSTED reason.message 未说明预算耗尽/需 adjudicate retry：{reason!r}",
    )
    _assert(
        not (done / r_budget).exists(),
        f"#34 B 预算耗尽被拒命令不应出现在 done/：{r_budget}\n{snapshot()}",
    )
    time.sleep(0.5)
    after = _safe_json(run_dir / "state.json") or {}
    after_t1 = _task_map(after).get("T1.1") or {}
    _assert(
        after.get("status") == "needs_human"
        and after_t1.get("status") == "NEEDS_HUMAN"
        and after_t1.get("attempt") == 3
        and after_t1.get("attempts") == attempts_before
        and [item.get("id") for item in _tickets(after)] == ticket_ids_before
        and len(_fake_calls(fake_dir)) == calls_before
        and running.proc.poll() is None,
        f"#34 B BUDGET_EXHAUSTED 拒绝不应增加尝试/票/派发或影响 run\n{snapshot()}",
    )
    _assert(
        quarantine_path.is_dir(),
        f"#34 B 拒绝后隔离区不应消失：{quarantine_path}\n{snapshot()}",
    )

    # 被拒不占幂等键：同名文件重新提交应再次被消费（仍拒绝），而非按已处理跳过。
    reason_path = rejected / f"{r_budget[:-5]}.reason.json"
    before_at = reason.get("at")
    before_mtime_ns = reason_path.stat().st_mtime_ns
    _place_json(run_dir, r_budget, payload_budget)
    reason2 = _wait_for(
        lambda: (
            data
            if not (control / r_budget).exists()
            and (rejected / r_budget).is_file()
            and (data := _safe_json(reason_path)) is not None
            and (data.get("at") != before_at or reason_path.stat().st_mtime_ns != before_mtime_ns)
            else None
        ),
        12,
        "#34 B 被拒文件同名重提未被重新消费（疑似被拒占用了幂等键或在 pending 滞留）",
        snapshot,
    )
    _reason_fields(reason2, r_budget, "BUDGET_EXHAUSTED")
    _assert(
        not (done / r_budget).exists(),
        f"#34 B 预算耗尽同名重提不应出现于 done/：{r_budget}",
    )
    final_state = _safe_json(run_dir / "state.json") or {}
    final_t1 = _task_map(final_state).get("T1.1") or {}
    _assert(
        final_state.get("status") == "needs_human"
        and final_t1.get("attempt") == 3
        and final_t1.get("attempts") == attempts_before
        and [item.get("id") for item in _tickets(final_state)] == ticket_ids_before
        and len(_fake_calls(fake_dir)) == calls_before
        and running.proc.poll() is None,
        f"#34 B 同名重提后仍不应增加尝试/票/派发\n{snapshot()}",
    )
    pending = sorted(item.name for item in control.glob("*.json"))
    _assert(not pending, f"#34 B control/ 仍滞留待处理命令：{pending!r}")


def _run_c(provider: FakeProvider, root: Path, base_url: str) -> None:
    del provider
    work, fake_dir, _script = _setup_work(root, "run-c", base_url, "run_c")
    running = _start(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", "34 multi-task-34 run-c"],
        work,
        _env_for(fake_dir, "run_c"),
        "se34-c",
    )
    try:
        _run_c_flow(work, fake_dir, running)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _run_c_flow(work: Path, fake_dir: Path, running: Running) -> None:
    run_dir = _wait_for(
        lambda: (_find_run_dirs(work) or [None])[0],
        30,
        "#34 C 未找到 run 目录",
        lambda: _snapshot(None, running),
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"

    # --- 4. T1.1-a1 RUNNING 时同名被拒（TASK_RUNNING），随后在 paused 边界合法重提。 ---
    _wait_for(
        lambda: (
            (fake_dir / "started-T1.1-a1").is_file()
            and _task_running(_safe_json(run_dir / "state.json"), "T1.1", 1)
        ),
        60,
        "#34 C T1.1 未进入 RUNNING（假 claude 未启动或被阻塞）",
        snapshot,
    )
    reuse_name = "00000000-0000-4000-8434-00000000c001.json"
    pause_seed = "00000000-0000-4000-8434-00000000c002.json"
    first_payload = {"type": "rerun-ticket", "task_id": "T1.1"}
    _place_json(run_dir, reuse_name, first_payload)
    _place_json(run_dir, pause_seed, {"type": "pause", "kill_running": False})
    first_reason = _poll_rejection(run_dir, reuse_name, first_payload, timeout=2.0)
    if first_reason is None:
        # 兼容在子进程返回后、状态尚未更新时消费控制的实现：放行当前票。
        (fake_dir / "release-T1.1-a1").write_text("fail", encoding="utf-8")
        first_reason = _wait_rejected(
            run_dir,
            reuse_name,
            first_payload,
            snapshot,
            timeout=15,
            expected_code="TASK_RUNNING",
        )
    else:
        state = _safe_json(run_dir / "state.json")
        _assert(
            _task_running(state, "T1.1", 1)
            and not (done / reuse_name).exists()
            and running.proc.poll() is None,
            f"#34 C RUNNING 时 rerun-ticket 应被拒且不影响当前票\n{snapshot()}",
        )
        (fake_dir / "release-T1.1-a1").write_text("fail", encoding="utf-8")
    _reason_fields(first_reason, reuse_name, "TASK_RUNNING")
    _assert(
        not (done / reuse_name).exists() and running.proc.poll() is None,
        f"#34 C RUNNING 时 rerun-ticket 应被拒且不影响当前票\n{snapshot()}",
    )
    paused_state = _wait_for(
        lambda: (
            state
            if (state := _safe_json(run_dir / "state.json")) is not None
            and state.get("status") == "paused"
            and _task_map(state).get("T1.1", {}).get("status") == "READY"
            and _task_map(state).get("T1.1", {}).get("attempt") == 1
            and len(_task_map(state).get("T1.1", {}).get("attempts") or []) == 1
            and _task_map(state).get("T2.1", {}).get("attempt") == 0
            and _task_map(state).get("T2.1", {}).get("status") not in {"RUNNING", "DONE"}
            and not _has_fake_call(fake_dir, "T1.1", 2)
            and not _has_fake_call(fake_dir, "T2.1")
            else None
        ),
        30,
        "#34 C T1.1-a1 失败后未暂停在重试 attempt2 派发前",
        snapshot,
    )
    _wait_done(run_dir, pause_seed, snapshot, 15)
    old_t1 = _task_map(paused_state).get("T1.1") or {}
    old_attempts = copy.deepcopy(old_t1.get("attempts") or [])
    old_t1_tickets = copy.deepcopy(_coding_tickets(paused_state, "T1.1"))
    _assert(
        len(old_attempts) == 1
        and old_attempts[0].get("attempt_no") == 1
        and old_attempts[0].get("outcome") == "FAIL_CONTRACT"
        and len(old_t1_tickets) == 1
        and old_t1_tickets[0].get("attempt_no") == 1,
        f"#34 C 重跑前 T1.1 历史异常：attempts={old_attempts!r} "
        f"tickets={old_t1_tickets!r}\n{snapshot()}",
    )
    _assert(
        not str((_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or "").strip()
        and running.proc.poll() is None,
        f"#34 C paused 边界不应封存或退出\n{snapshot()}",
    )

    # 合法 rerun-ticket：同一被拒文件名 + 未识别字段 attempt/extra，应被接受进 done/。
    rerun_payload = {
        "type": "rerun-ticket",
        "task_id": "T1.1",
        "attempt": 99,
        "extra": "ignored",
    }
    _place_json(run_dir, reuse_name, rerun_payload)
    accepted = _wait_done(run_dir, reuse_name, snapshot, timeout=15)
    _assert(
        accepted == rerun_payload,
        f"#34 C 合法 rerun-ticket 未按原样移入 done/：{accepted!r}",
    )
    _assert(
        (done / reuse_name).is_file() and not (control / reuse_name).exists(),
        f"#34 C 同名被拒文件合法重提未进入 done/{reuse_name}\n{snapshot()}",
    )

    # paused 期间不立即派发：等待若干 tick 仍无新尝试/新票/新调用。
    time.sleep(0.6)
    settled = _safe_json(run_dir / "state.json") or {}
    settled_t1 = _task_map(settled).get("T1.1") or {}
    settled_tickets = _coding_tickets(settled, "T1.1")
    old_t1_ids = [item.get("id") for item in old_t1_tickets]
    _assert(
        settled.get("status") == "paused"
        and settled_t1.get("status") == "READY"
        and settled_t1.get("attempt") == 1
        and settled_t1.get("attempts") == old_attempts
        and len(settled_tickets) == 1
        and [item.get("id") for item in settled_tickets] == old_t1_ids
        and not _has_fake_call(fake_dir, "T1.1", 2)
        and not _has_fake_call(fake_dir, "T2.1")
        and running.proc.poll() is None,
        f"#34 C paused 期间提交合法 rerun 后不应立即派发\n{snapshot()}",
    )

    resume_name = "00000000-0000-4000-8434-00000000c003.json"
    _place_json(run_dir, resume_name, {"type": "resume"})
    resumed_state = _wait_for(
        lambda: (
            state
            if (state := _safe_json(run_dir / "state.json")) is not None
            and _task_map(state).get("T1.1", {}).get("status") == "DONE"
            and len(_task_map(state).get("T1.1", {}).get("attempts") or []) == 2
            else None
        ),
        30,
        "#34 C resume 后 T1.1 未完成且产生恰好 2 个 attempts",
        snapshot,
    )
    _wait_done(run_dir, resume_name, snapshot, 10)
    new_t1 = _task_map(resumed_state).get("T1.1") or {}
    new_attempts = [item for item in new_t1.get("attempts") or [] if isinstance(item, dict)]
    _assert(
        len(new_attempts) == 2
        and [item.get("attempt_no") for item in new_attempts] == [1, 2]
        and [item.get("outcome") for item in new_attempts] == ["FAIL_CONTRACT", "PASS"]
        and new_t1.get("attempt") == 2,
        f"#34 C 重跑后 attempts 不符合「已有数量+1」：{new_attempts!r} "
        f"attempt={new_t1.get('attempt')!r}\n{snapshot()}",
    )
    _assert(
        new_attempts[0] == old_attempts[0],
        f"#34 C 旧 attempt 1 记录被改动：{new_attempts[0]!r} != {old_attempts[0]!r}",
    )
    new_t1_tickets = _coding_tickets(resumed_state, "T1.1")
    _assert(
        len(new_t1_tickets) == 2
        and sorted(item.get("attempt_no") for item in new_t1_tickets) == [1, 2]
        and len({item.get("id") for item in new_t1_tickets}) == 2
        and all(item.get("attempt_no") != 99 for item in new_t1_tickets),
        f"#34 C 重跑后 T1.1 编码票重复或编号错误：{new_t1_tickets!r}\n{snapshot()}",
    )
    calls = [call for call in _fake_calls(fake_dir) if call.get("task_id") == "T1.1"]
    _assert(
        [call.get("attempt") for call in calls] == [1, 2],
        f"#34 C T1.1 应恰有 attempt 1 与 2 各一次 harness 调用：{calls!r}",
    )

    final_state, final_manifest = _wait_completed(run_dir, running, 45, snapshot)
    tasks = _task_map(final_state)
    t1_final = tasks.get("T1.1") or {}
    t2_final = tasks.get("T2.1") or {}
    t1_attempts = [item for item in t1_final.get("attempts") or [] if isinstance(item, dict)]
    t2_attempts = [item for item in t2_final.get("attempts") or [] if isinstance(item, dict)]
    _assert(
        t1_final.get("status") == "DONE"
        and t1_final.get("attempt") == 2
        and len(t1_attempts) == 2
        and [item.get("attempt_no") for item in t1_attempts] == [1, 2]
        and [item.get("outcome") for item in t1_attempts] == ["FAIL_CONTRACT", "PASS"]
        and t1_attempts[0] == old_attempts[0],
        f"#34 C 结束时 T1.1 尝试历史异常：{t1_attempts!r}\n{snapshot()}",
    )
    _assert(
        t2_final.get("status") == "DONE"
        and t2_final.get("attempt") == 1
        and len(t2_attempts) == 1
        and t2_attempts[0].get("attempt_no") == 1
        and t2_attempts[0].get("outcome") == "PASS"
        and t2_final.get("deps") == ["T1.1"],
        f"#34 C 下游 T2.1 未在 T1.1 重跑成功后解锁完成：{t2_final!r}\n{snapshot()}",
    )
    final_cli_t1 = _coding_tickets(final_state, "T1.1")
    final_cli_t2 = _coding_tickets(final_state, "T2.1")
    _assert(
        len(final_cli_t1) == 2
        and sorted(item.get("attempt_no") for item in final_cli_t1) == [1, 2]
        and all(item.get("attempt_no") != 99 for item in final_cli_t1)
        and len(final_cli_t2) == 1
        and final_cli_t2[0].get("attempt_no") == 1,
        f"#34 C 最终票集合异常：T1={final_cli_t1!r} T2={final_cli_t2!r}\n{snapshot()}",
    )
    all_ids = [item.get("id") for item in _tickets(final_state)]
    _assert(
        len(all_ids) == len(set(all_ids))
        and all(item.get("status") != "RUNNING" for item in _tickets(final_state)),
        f"#34 C 最终出现重复票或 RUNNING 票：{all_ids!r}\n{snapshot()}",
    )
    final_calls = [call for call in _fake_calls(fake_dir) if call.get("task_id") == "T1.1"]
    _assert(
        [call.get("attempt") for call in final_calls] == [1, 2] and len(_fake_calls(fake_dir)) == 3,
        f"#34 C 最终 harness 调用异常：{_fake_calls(fake_dir)!r}",
    )
    _assert(
        isinstance(final_manifest.get("sealed_at"), str)
        and bool(str(final_manifest.get("sealed_at")).strip()),
        f"#34 C manifest.sealed_at 为空：{final_manifest!r}",
    )
    for name in (pause_seed, reuse_name, resume_name):
        _assert(
            (done / name).is_file(),
            f"#34 C 已完成命令缺少 done/{name}\n{snapshot()}",
        )
    pending = sorted(item.name for item in control.glob("*.json"))
    _assert(not pending, f"#34 C control/ 仍滞留待处理命令：{pending!r}")
    stdout_lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
    _assert(
        bool(stdout_lines) and stdout_lines[-1] == run_dir.name,
        f"#34 C se run 末行未打印 run-id={run_dir.name!r}：{stdout_lines[-3:]!r}",
    )


def main() -> int:
    _assert(UV is not None, "#34 找不到 uv，无法启动 se run")
    reviewer_prompt = ""
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        reviewer_prompt = prompt_path.read_text(encoding="utf-8-sig")
    provider = FakeProvider(reviewer_prompt)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    root = Path(tempfile.mkdtemp(prefix="se-verify-34-"))
    try:
        _run_a(provider, root, base_url)
        _run_b(provider, root, base_url)
        _run_c(provider, root, base_url)
        print(
            f"OK #34 rerun-ticket "
            f"planning_requests={len(provider.planning_requests)} "
            f"review_requests={len(provider.review_requests)}"
        )
        return 0
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
