#!/usr/bin/env python3
"""#33 验收：控制通道 + pause/resume + 常驻控制等待。

本脚本由不实现该票的一方编写（D-098），全程离线、只经公开入口
``uv run --project <worktree> se run`` / ``se.run`` / ``Orchestrator.run_to_completion``
与磁盘产物断言。

覆盖点：
1. 规划阶段（P-DISCUSSION 进行中写入 pause）停止派发下一张规划票，状态 paused，
   CLI 进程保持存活；resume 后继续规划。
2. 编码阶段多任务 run：T1.1 RUNNING 时写 pause（默认 kill_running:false），当前票
   跑完并合并，下一票 T2.1 不派发，状态 paused，命令进入 control/done/；期间验证
       日志/非直接 json 不被扫描、非法命令进 rejected 且 reason 字段正确、被拒文件不占
   幂等键可重提、未识别字段忽略、done/ 同名命令重复出现不重复执行且不滞留。
3. 返工重试边界：T2.1 attempt 1 失败后 pause 阻止 attempt 2 派发；同时以同批
   pause/resume 命令的文件名升序验证确定顺序，resume 后 T2.1 返工与 T3.1 继续并
   最终 completed + manifest.sealed_at 非空。
4. 公开入口开关：``se.run(..., wait_for_control=True)`` 与
   ``Orchestrator.run_to_completion(..., wait_for_control=True)`` 可用并封存。
5. 兼容旧行为：不带等待开关的 ``se.run`` 在 needs_human 时仍立即返回未封存 run_dir。
"""

from __future__ import annotations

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
MAIN_IDEA = "33：控制通道多任务 pause/resume 验收"
SINGLE_MARKER = "single-task-33"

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
_PROBE_EXTRA = (
    'probe_cmd: python -c "import pathlib, sys; '
    "sys.exit(0 if pathlib.Path('src/extra.py').is_file() else 1)\"\n"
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
    + "\n### TC-03\n\n"
    + _TC_HEAD
    + "input: T3.1\nexpected: src/extra.py 存在\n"
    + _DEPLOY
    + _PROBE_EXTRA
)

_META_APP = (
    "<!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; "
    "allowed-files: src/app.py; retry-limit: 3; scope: app -->"
)
_META_LIB = (
    "<!-- id: T2.1; kind: coding; deps: -; design-section: 2; test-cases: TC-02; "
    "allowed-files: src/lib.py; retry-limit: 3; scope: lib -->"
)
_META_EXTRA = (
    "<!-- id: T3.1; kind: coding; deps: -; design-section: 3; test-cases: TC-03; "
    "allowed-files: src/extra.py; retry-limit: 3; scope: extra -->"
)
MULTI_TASK = (
    "## Phase 1\n\n"
    f"- [ ] T1.1 创建 app {_META_APP}\n"
    f"- [ ] T2.1 创建 lib {_META_LIB}\n"
    f"- [ ] T3.1 创建 extra {_META_EXTRA}\n"
)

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
fake_dir = Path(os.environ["SE33_FAKE_DIR"])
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
    deadline = time.time() + float(os.environ.get("SE33_WAIT_S", "90"))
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
        "self_report": f"33 fake CLI {ticket_id}",
    }
    Path(package["result_path"]).write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


if task_id == "T1.1" and attempt == 1:
    wait_release("T1.1-a1")
    write_success("src/app.py", "app-33")
elif task_id == "T2.1" and attempt == 1:
    wait_release("T2.1-a1")
    raise SystemExit(1)
elif task_id == "T2.1" and attempt >= 2:
    wait_release("T2.1-a2")
    write_success("src/lib.py", "lib-33")
elif task_id == "T3.1" and attempt == 1:
    write_success("src/extra.py", "extra-33")
else:
    raise SystemExit(2)
"""

SUCCESS_CLAUDE = r"""
import json
import sys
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
    raise SystemExit("success claude: missing input package")


package = _package()
ticket = package.get("ticket") or package.get("ticket_data") or {}
task_id = str(ticket.get("task_id") or "")
paths = {"T1.1": "src/app.py", "T2.1": "src/lib.py", "T3.1": "src/extra.py"}
rel_path = paths.get(task_id, "src/app.py")
target = Path(rel_path)
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text("VALUE = 'single-task'\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": rel_path, "change": "created"}],
    "evidence": [{"type": "log", "ref": rel_path, "summary": "created"}],
    "payload": {},
    "self_report": "33 single-task success",
}
Path(package["result_path"]).write_text(
    json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
)
"""

FAIL_CLAUDE = r"""
import json
import sys
from pathlib import Path

for arg in reversed(sys.argv[1:]):
    if arg.endswith(".json") and Path(arg).is_file():
        try:
            json.loads(Path(arg).read_text(encoding="utf-8"))
        except ValueError:
            pass
        break
raise SystemExit(1)
"""

SE_NOWAIT_RUNNER = r"""
from pathlib import Path

import se
from se.config import load_config

run_dir = se.run("33 single-task-33 nowait", config=load_config())
print(Path(run_dir).resolve())
"""

SE_WAIT_RUNNER = r"""
from pathlib import Path

import se
from se.config import load_config

run_dir = se.run("33 single-task-33 wait", config=load_config(), wait_for_control=True)
print(Path(run_dir).resolve())
"""

ORCH_WAIT_RUNNER = r"""
import os
import sys
from pathlib import Path

from se.config import load_config
from se.orchestrator import Orchestrator
from se.probe import ProbeRunner
from se.runtime import CliAgentExecutor, OpenAICompatibleExecutor, PlanningExecutor

config = load_config()
script = Path(__HARNESS_PATH__)
key_env = config.model.api_key_env
executor = CliAgentExecutor(
    (sys.executable, str(script)), timeout_s=float(config.timeouts.coding_s)
)
direct = OpenAICompatibleExecutor(
    api_key=os.environ.get(key_env) if key_env is not None else None,
    base_url=config.model.base_url,
    model=config.model.name or "offline-doc-model",
    timeout_s=float(config.model.request_timeout_s),
)
orchestrator = Orchestrator(
    Path.cwd() / "runs",
    config=config,
    versions={"se": "verify-33"},
    executor=executor,
    direct_executor=direct,
    probe=ProbeRunner(timeout_s=float(config.timeouts.probe_s)),
    doc_verify=PlanningExecutor.verify,
)
run_dir = orchestrator.run_to_completion(__CALL__)
print(Path(run_dir).resolve())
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
                    "item": "33-control",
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
        f"<!-- offline-fake-33: {artifact} -->\n\n"
        f"{_body_for(artifact, single)}"
    )


class FakeProvider:
    """OpenAI-compatible server: custom task/test docs, review PASSED, one-shot block."""

    def __init__(self, reviewer_prompt: str, block_artifact: str | None = None) -> None:
        self._lock = threading.Lock()
        self._index = 0
        self._reviewer_prompt = reviewer_prompt.strip()
        self._block_artifact = block_artifact
        self._blocked = threading.Event()
        self._released = threading.Event()
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []

    def wait_blocked(self, timeout: float) -> bool:
        return self._blocked.wait(timeout)

    def release(self) -> None:
        self._released.set()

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
        if _is_review(system, user, self._reviewer_prompt):
            with self._lock:
                self.review_requests.append(record)
            return _review_content()
        schema = ticket_15e._extract_schema(system)
        if ticket_15e._is_goal_schema(schema):
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "33 control"
                ),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            return json.dumps(ticket_15e.review_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            return json.dumps(ticket_15e.author_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_discussion_request(system, user):
            block = False
            with self._lock:
                record["artifact"] = "discussion.md"
                record["single"] = SINGLE_MARKER in f"{system}\n{user}"
                self.planning_requests.append(record)
                if self._block_artifact is not None and self._block_artifact == "discussion.md":
                    self._block_artifact = None
                    block = True
            if block:
                self._blocked.set()
                self._released.wait(timeout=60)
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        block = False
        with self._lock:
            index = self._index
            self._index += 1
            artifact = _infer_artifact(f"{system}\n{user}", index)
            record["artifact"] = artifact
            single = SINGLE_MARKER in f"{system}\n{user}"
            record["single"] = single
            self.planning_requests.append(record)
            if self._block_artifact is not None and artifact == self._block_artifact:
                self._block_artifact = None
                block = True
        if block:
            self._blocked.set()
            self._released.wait(timeout=60)
        entry = next(item for item in PLANNING if item[1] == artifact)
        content = _document(artifact, entry[2], entry[3], list(entry[4]), single)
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
                "id": "chatcmpl-33",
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


def _tree_cpu_seconds(pid: int) -> float:
    try:
        root = psutil.Process(pid)
        processes = [root, *root.children(recursive=True)]
    except psutil.Error:
        return 0.0
    total = 0.0
    for process in processes:
        try:
            times = process.cpu_times()
        except psutil.Error:
            continue
        total += float(times.user) + float(times.system)
    return total


def _run_bounded(
    cmd: list[str], cwd: Path, env: dict[str, str], timeout: float, label: str
) -> tuple[int, str, str]:
    running = _start(cmd, cwd, env, label)
    try:
        rc = running.proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(running.proc)
        raise AssertionError(f"#33 {label} 超时（{timeout}s）\n{running.tail()}") from None
    return rc, running.stdout(), running.stderr()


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
                }
                for item in state.get("tickets") or []
                if isinstance(item, dict)
            ]
            lines.append(
                "STATE "
                + json.dumps(
                    {
                        "status": state.get("status"),
                        "tasks": tasks,
                        "tickets": tickets,
                    },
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
        for label, path, pattern in (
            ("CONTROL", control, "*.json"),
            ("DONE", control / "done", "*.json"),
            ("REJECTED", control / "rejected", "*.json"),
        ):
            if path.is_dir():
                names = sorted(item.name for item in path.glob(pattern))
                lines.append(f"{label} {json.dumps(names, ensure_ascii=False)}")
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


def _dispatched_tickets(state: dict[str, Any] | None, task_id: str) -> list[dict[str, Any]]:
    return [
        item
        for item in _tickets(state)
        if item.get("task_id") == task_id and item.get("status") in {"RUNNING", "DONE"}
    ]


def _find_run_dirs(work: Path) -> list[Path]:
    runs = work / "runs"
    if not runs.is_dir():
        return []
    return [
        item for item in sorted(runs.iterdir()) if item.is_dir() and (item / "state.json").is_file()
    ]


def _wait_file(path: Path, timeout: float, message: str, snapshot: Callable[[], str]) -> None:
    _wait_for(path.is_file, timeout, message, snapshot)


def _assert_rejected(
    run_dir: Path, name: str, original_text: str, payload: dict[str, Any] | None
) -> None:
    control = run_dir / "control"
    rejected = control / "rejected"
    _wait_for(
        lambda: (
            not (control / name).exists()
            and (rejected / name).is_file()
            and (rejected / f"{name[:-5]}.reason.json").is_file()
        ),
        15,
        f"#33 非法命令 {name} 未被移入 rejected/ 或缺少 reason",
        lambda: _snapshot(run_dir),
    )
    original = rejected / name
    _assert(original.is_file(), f"#33 rejected 缺少原命令文件：{original}")
    text = original.read_text(encoding="utf-8")
    if payload is None:
        _assert(text == original_text, f"#33 坏 JSON 原文件内容被改变：{text!r}")
    else:
        try:
            loaded = json.loads(text)
        except ValueError as exc:
            raise AssertionError(f"#33 rejected 原命令不是合法 JSON：{text!r}") from exc
        _assert(loaded == payload, f"#33 rejected 原命令内容改变：{loaded!r} != {payload!r}")
    reason = _safe_json(rejected / f"{name[:-5]}.reason.json")
    _assert(reason is not None, f"#33 rejected reason 不是 JSON 对象：{name}")
    _assert(
        reason.get("code") == "INVALID_COMMAND",
        f"#33 rejected reason.code={reason.get('code')!r}，期望 'INVALID_COMMAND'：{reason!r}",
    )
    message = reason.get("message")
    _assert(
        isinstance(message, str) and bool(message.strip()),
        f"#33 rejected reason.message 为空或非字符串：{reason!r}",
    )
    at = reason.get("at")
    _assert(
        isinstance(at, str) and bool(at.strip()),
        f"#33 rejected reason.at 为空或非字符串：{reason!r}",
    )


def _main_scenario(provider: FakeProvider, root: Path, base_url: str) -> None:
    work = root / "main"
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    env = _clean_env({"SE33_FAKE_DIR": str(fake_dir), "SE33_WAIT_S": "90"})
    running = _start(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", MAIN_IDEA],
        work,
        env,
        "se33-main",
    )
    try:
        _run_main_flow(provider, work, fake_dir, running)
    finally:
        provider.release()
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _run_main_flow(provider: FakeProvider, work: Path, fake_dir: Path, running: Running) -> None:
    _assert(
        provider.wait_blocked(30),
        f"#33 假 provider 未收到首个规划请求\n{running.tail()}",
    )
    run_dir = _wait_for(
        lambda: (_find_run_dirs(work) or [None])[0],
        30,
        "#33 未找到 run 目录",
        lambda: _snapshot(None, running),
    )
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731

    # --- 1. 规划阶段 pause：当前规划票完成后不得派发下一张，进程保持存活。 ---
    pause_plan = f"{uuid.uuid4()}.json"
    _place_json(run_dir, pause_plan, {"type": "pause", "kill_running": False})
    provider.release()
    deadline = time.monotonic() + 25
    while True:
        artifacts = provider.artifacts()
        _assert(
            len(artifacts) <= 1,
            "#33 规划阶段写入 pause.json 后仍派发了下一张规划票："
            f"artifacts={artifacts!r}\n{snapshot()}",
        )
        state = _safe_json(run_dir / "state.json")
        if state is not None and state.get("status") == "paused":
            break
        _assert(
            running.proc.poll() is None,
            f"#33 规划阶段 pause 后进程提前退出 rc={running.proc.poll()}\n{snapshot()}",
        )
        _assert(
            time.monotonic() < deadline,
            f"#33 规划阶段 pause 后未进入 paused\n{snapshot()}",
        )
        time.sleep(0.05)
    _assert(
        not _dispatched_tickets(state, "P-PROPOSAL"),
        f"#33 规划阶段 pause 后不应派发 P-PROPOSAL 票\n{snapshot()}",
    )
    _wait_for(
        lambda: (done / pause_plan).is_file(),
        10,
        f"#33 规划 pause 命令未移入 control/done：{pause_plan}",
        snapshot,
    )
    _assert(running.proc.poll() is None, f"#33 paused 时 se run 进程不应退出\n{snapshot()}")
    manifest = _safe_json(run_dir / "manifest.json")
    _assert(
        manifest is not None and not manifest.get("sealed_at"),
        f"#33 paused 时 manifest 不应已封存：{manifest!r}",
    )

    resume_plan = f"{uuid.uuid4()}.json"
    _place_json(run_dir, resume_plan, {"type": "resume"})
    _wait_for(
        lambda: (
            set(provider.artifacts()) >= ALL_PLANNING_ARTIFACTS
            and _task_running(_safe_json(run_dir / "state.json"), "T1.1", 1)
        ),
        30,
        "#33 规划阶段 resume 后未完成规划并派发 T1.1",
        snapshot,
    )
    _assert(
        (done / resume_plan).is_file(),
        f"#33 规划 resume 命令未移入 done：{resume_plan}\n{snapshot()}",
    )

    # --- 2. T1.1 RUNNING 时 pause：当前票跑完后 T2.1 不派发，状态 paused。 ---
    pause_main = f"{uuid.uuid4()}.json"
    _place_json(run_dir, pause_main, {"type": "pause", "kill_running": False})
    _wait_file(
        fake_dir / "started-T1.1-a1",
        15,
        "#33 fake claude 未启动 T1.1 尝试",
        snapshot,
    )
    (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
    paused_state = _wait_for(
        lambda: (
            state
            if (state := _safe_json(run_dir / "state.json")) is not None
            and state.get("status") == "paused"
            and _task_map(state).get("T1.1", {}).get("status") == "DONE"
            else None
        ),
        30,
        "#33 T1.1 完成后 run 未进入 paused",
        snapshot,
    )
    _assert(
        (done / pause_main).is_file() and not (control / pause_main).exists(),
        f"#33 编码 pause 命令未移入 control/done\n{snapshot()}",
    )
    tasks = _task_map(paused_state)
    _assert(
        tasks.get("T2.1", {}).get("status") not in {"RUNNING", "DONE"}
        and tasks.get("T2.1", {}).get("attempt") == 0,
        f"#33 pause 后 T2.1 不应被派发：{tasks.get('T2.1')!r}\n{snapshot()}",
    )
    _assert(
        not _has_fake_call(fake_dir, "T2.1") and not _dispatched_tickets(paused_state, "T2.1"),
        f"#33 pause 后不应派发 T2.1 或调用其 harness\n{snapshot()}",
    )
    _assert(running.proc.poll() is None, f"#33 paused 时进程不应退出\n{snapshot()}")
    manifest = _safe_json(run_dir / "manifest.json")
    _assert(
        manifest is not None and not manifest.get("sealed_at"),
        f"#33 paused 时 manifest 不应封存：{manifest!r}",
    )
    config = paused_state.get("config") or {}
    run_cfg = config.get("run") or {}
    _assert(
        run_cfg.get("tick_interval_ms") == 50,
        f"#33 state 配置中 tick_interval_ms={run_cfg.get('tick_interval_ms')!r}，期望 50",
    )
    cpu_before = _tree_cpu_seconds(running.proc.pid)
    time.sleep(1.0)
    cpu_delta = _tree_cpu_seconds(running.proc.pid) - cpu_before
    _assert(
        cpu_delta < 0.7,
        f"#33 paused 期间进程疑似空转：CPU {cpu_delta:.2f}s / 1.0s wall\n{snapshot()}",
    )
    time.sleep(0.4)
    still = _safe_json(run_dir / "state.json") or {}
    _assert(
        still.get("status") == "paused"
        and not _has_fake_call(fake_dir, "T2.1")
        and not _dispatched_tickets(still, "T2.1"),
        f"#33 paused 后无命令时状态不应变化\n{snapshot()}",
    )

    # --- 3. 非法命令、扫描边界、被拒重提、未识别字段、幂等。 ---
    nested = control / "nested"
    nested.mkdir(parents=True, exist_ok=True)
    nested_cmd = nested / "ignored.json"
    nested_payload = {"type": "resume"}
    nested_cmd.write_text(json.dumps(nested_payload), encoding="utf-8")
    ignored_txt = control / "ignored.txt"
    ignored_payload = {"type": "pause", "kill_running": False}
    ignored_txt.write_text(json.dumps(ignored_payload), encoding="utf-8")

    bad_cases: list[tuple[str, str, dict[str, Any] | None]] = [
        (
            "00000000-0000-4000-8333-000000000001.json",
            "{ this is not valid json",
            None,
        ),
        (
            "00000000-0000-4000-8333-000000000002.json",
            json.dumps({"kill_running": False}),
            {"kill_running": False},
        ),
        (
            "00000000-0000-4000-8333-000000000003.json",
            json.dumps({"type": "pause", "kill_running": "yes"}),
            {"type": "pause", "kill_running": "yes"},
        ),
        (
            "00000000-0000-4000-8333-000000000004.json",
            json.dumps({"type": "bogus"}),
            {"type": "bogus"},
        ),
        (
            "00000000-0000-4000-8333-000000000005.json",
            json.dumps({"type": "rerun-ticket"}),
            {"type": "rerun-ticket"},
        ),
        (
            "00000000-0000-4000-8333-000000000006.json",
            json.dumps({"type": "rerun-ticket", "task_id": 123}),
            {"type": "rerun-ticket", "task_id": 123},
        ),
    ]
    for name, text, _payload in bad_cases:
        _place_control(run_dir, name, text)
    for name, text, payload in bad_cases:
        _assert_rejected(run_dir, name, text, payload)
    state = _safe_json(run_dir / "state.json") or {}
    _assert(
        state.get("status") == "paused"
        and not _has_fake_call(fake_dir, "T2.1")
        and not _dispatched_tickets(state, "T2.1"),
        f"#33 非法命令处理不应影响 paused 状态或触发派发\n{snapshot()}",
    )
    _assert(running.proc.poll() is None, f"#33 非法命令后进程不应退出\n{snapshot()}")
    _assert(
        nested_cmd.is_file() and ignored_txt.is_file(),
        f"#33 非直接 *.json 文件被误处理：{sorted(p.name for p in control.rglob('*'))!r}",
    )
    _assert(
        json.loads(nested_cmd.read_text(encoding="utf-8")) == nested_payload
        and json.loads(ignored_txt.read_text(encoding="utf-8")) == ignored_payload,
        "#33 非直接 *.json 文件内容被改写",
    )

    # 被拒文件不占幂等键：同名重新提交（并带未识别字段）应被接受进 done/。
    resubmit_name = bad_cases[3][0]
    _place_json(
        run_dir,
        resubmit_name,
        {"type": "pause", "kill_running": False, "ignored_field": "ignored"},
    )
    _wait_for(
        lambda: (done / resubmit_name).is_file() and not (control / resubmit_name).exists(),
        15,
        f"#33 被拒文件同名重提未被接受：{resubmit_name}",
        snapshot,
    )
    state = _safe_json(run_dir / "state.json") or {}
    _assert(
        state.get("status") == "paused"
        and not _has_fake_call(fake_dir, "T2.1")
        and not _dispatched_tickets(state, "T2.1"),
        f"#33 重提 pause（含未识别字段）不应恢复派发\n{snapshot()}",
    )

    # done/ 已存在同名命令：再放同名 pending（内容是 resume）必须跳过且不滞留。
    _place_json(run_dir, pause_main, {"type": "resume"})
    _wait_for(
        lambda: not (control / pause_main).exists(),
        15,
        f"#33 同名已完成命令重复出现后 pending 仍滞留：{pause_main}",
        snapshot,
    )
    time.sleep(0.5)
    state = _safe_json(run_dir / "state.json") or {}
    _assert(
        state.get("status") == "paused"
        and not _has_fake_call(fake_dir, "T2.1")
        and not _dispatched_tickets(state, "T2.1"),
        f"#33 done/ 同名命令重复出现被再次执行（应跳过）\n{snapshot()}",
    )
    _assert((done / pause_main).is_file(), f"#33 幂等键 done/{pause_main} 丢失")
    _assert(running.proc.poll() is None, f"#33 幂等处理后进程不应退出\n{snapshot()}")
    _assert(
        nested_cmd.is_file() and ignored_txt.is_file(),
        "#33 扫描非直接 *.json 后文件不应被移动",
    )

    # --- 4. resume 进入 T2.1 attempt1；其上 pause 阻止返工 attempt2。 ---
    resume_mid = f"{uuid.uuid4()}.json"
    _place_json(run_dir, resume_mid, {"type": "resume"})
    _wait_for(
        lambda: _task_running(_safe_json(run_dir / "state.json"), "T2.1", 1),
        20,
        "#33 resume 后未派发 T2.1 首次尝试",
        snapshot,
    )
    _assert(
        (done / resume_mid).is_file(),
        f"#33 resume 命令未移入 done：{resume_mid}",
    )
    _wait_file(
        fake_dir / "started-T2.1-a1",
        15,
        "#33 fake claude 未启动 T2.1-a1",
        snapshot,
    )
    pause_retry = f"{uuid.uuid4()}.json"
    _place_json(run_dir, pause_retry, {"type": "pause", "kill_running": False})
    (fake_dir / "release-T2.1-a1").write_text("fail", encoding="utf-8")
    paused_retry = _wait_for(
        lambda: (
            state
            if (state := _safe_json(run_dir / "state.json")) is not None
            and state.get("status") == "paused"
            and len(_task_map(state).get("T2.1", {}).get("attempts") or []) == 1
            else None
        ),
        25,
        "#33 T2.1-a1 失败后返工边界未进入 paused（可能直接派发了 attempt 2）",
        snapshot,
    )
    _assert(
        (done / pause_retry).is_file(),
        f"#33 返工边界 pause 命令未移入 done：{pause_retry}",
    )
    t2 = _task_map(paused_retry).get("T2.1") or {}
    attempts = [item for item in t2.get("attempts") or [] if isinstance(item, dict)]
    _assert(
        len(attempts) == 1 and attempts[0].get("outcome") == "FAIL_CONTRACT",
        f"#33 T2.1 返工前 attempts 记录异常：{attempts!r}",
    )
    _assert(
        not _has_fake_call(fake_dir, "T2.1", 2)
        and not [
            item
            for item in _dispatched_tickets(paused_retry, "T2.1")
            if item.get("attempt_no") not in {None, 1}
        ],
        f"#33 返工边界 pause 后不应派发 T2.1-a2\n{snapshot()}",
    )
    _assert(running.proc.poll() is None, f"#33 返工 paused 时进程不应退出\n{snapshot()}")
    manifest = _safe_json(run_dir / "manifest.json")
    _assert(
        manifest is not None and not manifest.get("sealed_at"),
        f"#33 返工 paused 时 manifest 不应封存：{manifest!r}",
    )
    time.sleep(0.4)
    state = _safe_json(run_dir / "state.json") or {}
    _assert(
        state.get("status") == "paused",
        f"#33 返工 paused 后无命令时状态不应变化\n{snapshot()}",
    )

    # --- 5. 同批 pause/resume 按文件名升序：先 pause 后 resume => 恢复派发。 ---
    order_pause = "00000000-0000-4000-8333-0000000000a1.json"
    order_resume = "00000000-0000-4000-8333-0000000000a2.json"
    temp_pause = control / ".order-pause.tmp"
    temp_resume = control / ".order-resume.tmp"
    temp_pause.write_text(json.dumps({"type": "pause", "kill_running": False}), encoding="utf-8")
    temp_resume.write_text(json.dumps({"type": "resume"}), encoding="utf-8")
    os.replace(temp_pause, control / order_pause)
    os.replace(temp_resume, control / order_resume)
    _wait_for(
        lambda: _task_running(_safe_json(run_dir / "state.json"), "T2.1", 2),
        25,
        "#33 同批 pause/resume 升序时应恢复并派发 T2.1-a2（顺序或恢复语义不符）",
        snapshot,
    )
    _wait_for(
        lambda: (done / order_pause).is_file() and (done / order_resume).is_file(),
        10,
        "#33 同批 pause/resume 命令未全部移入 done/",
        snapshot,
    )
    _wait_file(
        fake_dir / "started-T2.1-a2",
        15,
        "#33 fake claude 未启动 T2.1-a2 返工",
        snapshot,
    )
    (fake_dir / "release-T2.1-a2").write_text("go", encoding="utf-8")

    deadline = time.monotonic() + 45
    while True:
        state = _safe_json(run_dir / "state.json") or {}
        manifest = _safe_json(run_dir / "manifest.json") or {}
        if state.get("status") == "completed" and manifest.get("sealed_at"):
            break
        _assert(
            state.get("status") != "failed",
            f"#33 run 最终 failed\n{snapshot()}",
        )
        if running.proc.poll() is not None:
            _assert(
                state.get("status") == "completed" and bool(manifest.get("sealed_at")),
                f"#33 se run 提前退出 rc={running.proc.poll()} 且未 completed/sealed\n{snapshot()}",
            )
            break
        _assert(
            time.monotonic() < deadline,
            f"#33 T2.1-a2 与 T3.1 未在期限内完成并封存\n{snapshot()}",
        )
        time.sleep(0.05)
    rc = running.proc.wait(timeout=15)
    _assert(rc == 0, f"#33 se run 最终退出码 {rc}，期望 0\n{running.tail()}")
    _assert(
        state.get("status") == "completed",
        f"#33 run status={state.get('status')!r}，期望 'completed'\n{snapshot()}",
    )
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#33 manifest.sealed_at 为空：{manifest!r}",
    )

    tasks = _task_map(state)
    for task_id in ("T1.1", "T2.1", "T3.1"):
        _assert(
            tasks.get(task_id, {}).get("status") == "DONE",
            f"#33 任务 {task_id} 未 DONE：{tasks.get(task_id)!r}",
        )
    t1 = tasks["T1.1"]
    _assert(
        t1.get("attempt") == 1 and [a.get("outcome") for a in t1.get("attempts") or []] == ["PASS"],
        f"#33 T1.1 尝试异常：{t1.get('attempts')!r}",
    )
    t2 = tasks["T2.1"]
    _assert(
        t2.get("attempt") == 2
        and [a.get("outcome") for a in t2.get("attempts") or []] == ["FAIL_CONTRACT", "PASS"],
        f"#33 T2.1 尝试异常：attempt={t2.get('attempt')!r} attempts={t2.get('attempts')!r}",
    )
    t3 = tasks["T3.1"]
    _assert(
        t3.get("attempt") == 1 and [a.get("outcome") for a in t3.get("attempts") or []] == ["PASS"],
        f"#33 T3.1 尝试异常：{t3.get('attempts')!r}",
    )
    _assert(
        all(item.get("status") != "RUNNING" for item in _tickets(state)),
        f"#33 完成后仍有 RUNNING 票\n{snapshot()}",
    )

    expected_done = [
        pause_plan,
        resume_plan,
        pause_main,
        resubmit_name,
        resume_mid,
        pause_retry,
        order_pause,
        order_resume,
    ]
    for name in expected_done:
        _assert(
            (done / name).is_file(),
            f"#33 已完成命令缺少 done/{name}\n{snapshot()}",
        )
    pending = sorted(item.name for item in control.glob("*.json"))
    _assert(not pending, f"#33 control/ 仍滞留待处理命令：{pending!r}")
    for name, _text, _payload in bad_cases:
        if name == resubmit_name:
            continue
        _assert(
            not (done / name).exists(),
            f"#33 非法命令 {name} 不应出现于 done/",
        )
        _assert(
            (rejected / name).is_file(),
            f"#33 rejected/{name} 丢失",
        )
    _assert(
        nested_cmd.is_file()
        and json.loads(nested_cmd.read_text(encoding="utf-8")) == nested_payload,
        "#33 control/nested/ignored.json 不应被扫描或改写",
    )
    _assert(
        ignored_txt.is_file()
        and json.loads(ignored_txt.read_text(encoding="utf-8")) == ignored_payload,
        "#33 control/ignored.txt 不应被扫描或改写",
    )
    stdout_lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
    _assert(
        bool(stdout_lines) and stdout_lines[-1] == run_dir.name,
        f"#33 se run 末行未打印 run-id={run_dir.name!r}：{stdout_lines[-3:]!r}",
    )


def _prepare_work(
    root: Path, name: str, base_url: str, harness_source: str, harness_name: str
) -> tuple[Path, Path]:
    work = root / name
    work.mkdir()
    script = work / harness_name
    script.write_text(harness_source, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    return work, script


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _compat_and_api_scenarios(root: Path, base_url: str) -> None:
    # 兼容旧行为：默认不带等待开关的 se.run 在 needs_human 立即返回未封存 run_dir。
    work, _script = _prepare_work(root, "compat", base_url, FAIL_CLAUDE, "fail_claude.py")
    runner = work / "run_se_nowait.py"
    runner.write_text(SE_NOWAIT_RUNNER, encoding="utf-8")
    rc, out, err = _run_bounded(
        ["uv", "run", "--project", str(REPO), "python", str(runner)],
        work,
        _clean_env(),
        60,
        "compat-nowait",
    )
    _assert(
        rc == 0,
        f"#33 兼容旧行为：se.run 默认（无 wait）退出码 {rc}，期望 0\n"
        f"STDOUT:\n{out}\nSTDERR:\n{err}",
    )
    run_dir = Path(_last_line(out)).resolve()
    _assert(
        run_dir.is_dir() and (run_dir / "state.json").is_file(),
        f"#33 兼容旧行为：未打印有效 run_dir：{out!r}",
    )
    state = _safe_json(run_dir / "state.json") or {}
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        state.get("status") == "needs_human",
        f"#33 兼容旧行为：se.run 默认 status={state.get('status')!r}，期望 'needs_human'",
    )
    _assert(
        not manifest.get("sealed_at"),
        f"#33 兼容旧行为：needs_human 时不应封存 manifest：{manifest!r}",
    )

    # 兼容旧行为：不带等待开关的 Orchestrator.run_to_completion 同样立即返回。
    work, script = _prepare_work(root, "orch-nowait", base_url, FAIL_CLAUDE, "fail_claude.py")
    runner = work / "run_orch_nowait.py"
    orch_source = ORCH_WAIT_RUNNER.replace("__HARNESS_PATH__", repr(str(script.resolve()))).replace(
        "__CALL__", '"33 single-task-33 orchno"'
    )
    runner.write_text(orch_source, encoding="utf-8")
    rc, out, err = _run_bounded(
        ["uv", "run", "--project", str(REPO), "python", str(runner)],
        work,
        _clean_env(),
        60,
        "orch-nowait",
    )
    _assert(
        rc == 0,
        f"#33 兼容旧行为：Orchestrator.run_to_completion 默认（无 wait）退出码 {rc}\n"
        f"STDOUT:\n{out}\nSTDERR:\n{err}",
    )
    run_dir = Path(_last_line(out)).resolve()
    _assert(
        run_dir.is_dir() and (run_dir / "state.json").is_file(),
        f"#33 兼容旧行为：Orchestrator 未打印有效 run_dir：{out!r}",
    )
    state = _safe_json(run_dir / "state.json") or {}
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        state.get("status") == "needs_human",
        f"#33 兼容旧行为：Orchestrator 默认 status={state.get('status')!r}，期望 'needs_human'",
    )
    _assert(
        not manifest.get("sealed_at"),
        f"#33 兼容旧行为：Orchestrator needs_human 时不应封存：{manifest!r}",
    )

    # 公开入口 se.run(..., wait_for_control=True) 可用并完成封存。
    work, _script = _prepare_work(root, "se-wait", base_url, SUCCESS_CLAUDE, "ok_claude.py")
    runner = work / "run_se_wait.py"
    runner.write_text(SE_WAIT_RUNNER, encoding="utf-8")
    rc, out, err = _run_bounded(
        ["uv", "run", "--project", str(REPO), "python", str(runner)],
        work,
        _clean_env(),
        90,
        "se-wait",
    )
    _assert(
        rc == 0,
        f"#33 se.run(..., wait_for_control=True) 失败，退出码 {rc}\nSTDOUT:\n{out}\nSTDERR:\n{err}",
    )
    run_dir = Path(_last_line(out)).resolve()
    state = _safe_json(run_dir / "state.json") or {}
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        state.get("status") == "completed" and bool(manifest.get("sealed_at")),
        f"#33 se.run(..., wait_for_control=True) 未 completed/sealed："
        f"status={state.get('status')!r} sealed_at={manifest.get('sealed_at')!r}",
    )

    # 公开入口 Orchestrator.run_to_completion(..., wait_for_control=True) 可用。
    work, script = _prepare_work(root, "orch-wait", base_url, SUCCESS_CLAUDE, "ok_claude.py")
    runner = work / "run_orch_wait.py"
    runner.write_text(
        ORCH_WAIT_RUNNER.replace("__HARNESS_PATH__", repr(str(script.resolve()))).replace(
            "__CALL__", '"33 single-task-33 orchwait", wait_for_control=True'
        ),
        encoding="utf-8",
    )
    rc, out, err = _run_bounded(
        ["uv", "run", "--project", str(REPO), "python", str(runner)],
        work,
        _clean_env(),
        90,
        "orch-wait",
    )
    _assert(
        rc == 0,
        f"#33 Orchestrator.run_to_completion(..., wait_for_control=True) 失败，"
        f"退出码 {rc}\nSTDOUT:\n{out}\nSTDERR:\n{err}",
    )
    run_dir = Path(_last_line(out)).resolve()
    state = _safe_json(run_dir / "state.json") or {}
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        state.get("status") == "completed" and bool(manifest.get("sealed_at")),
        f"#33 Orchestrator.run_to_completion(..., wait_for_control=True) 未 "
        f"completed/sealed：status={state.get('status')!r} "
        f"sealed_at={manifest.get('sealed_at')!r}",
    )


def _resident_needs_human_scenario(root: Path, base_url: str) -> None:
    """CLI 常驻模式在 needs_human 时保持存活、不封存、不空转。"""
    work, _script = _prepare_work(root, "nh-resident", base_url, FAIL_CLAUDE, "fail_claude.py")
    running = _start(
        [
            "uv",
            "run",
            "--project",
            str(REPO),
            "se",
            "run",
            "--idea",
            "33 single-task-33 nhres",
        ],
        work,
        _clean_env(),
        "nh-resident",
    )
    try:
        run_dir = _wait_for(
            lambda: (_find_run_dirs(work) or [None])[0],
            30,
            "#33 resident-needs-human：未找到 run 目录",
            lambda: _snapshot(None, running),
        )
        snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
        deadline = time.monotonic() + 60
        while True:
            state = _safe_json(run_dir / "state.json") or {}
            if state.get("status") == "needs_human":
                break
            _assert(
                running.proc.poll() is None,
                f"#33 常驻模式在 needs_human 达成前已退出 rc={running.proc.poll()}\n{snapshot()}",
            )
            _assert(
                time.monotonic() < deadline,
                f"#33 常驻模式未进入 needs_human\n{snapshot()}",
            )
            time.sleep(0.05)
        time.sleep(1.0)
        _assert(
            running.proc.poll() is None,
            f"#33 常驻模式在 needs_human 时不应退出（只有 completed/failed 才退出）\n{snapshot()}",
        )
        state = _safe_json(run_dir / "state.json") or {}
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            state.get("status") == "needs_human",
            f"#33 常驻 needs_human 状态漂移：{state.get('status')!r}\n{snapshot()}",
        )
        _assert(
            not manifest.get("sealed_at"),
            f"#33 常驻 needs_human 不应封存 manifest：{manifest!r}",
        )
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def main() -> int:
    _assert(UV is not None, "#33 找不到 uv，无法启动 se run")
    reviewer_prompt = ""
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        reviewer_prompt = prompt_path.read_text(encoding="utf-8-sig")
    provider = FakeProvider(reviewer_prompt, block_artifact="discussion.md")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    root = Path(tempfile.mkdtemp(prefix="se-verify-33-"))
    try:
        _main_scenario(provider, root, base_url)
        _compat_and_api_scenarios(root, base_url)
        _resident_needs_human_scenario(root, base_url)
        print(
            f"OK #33 control pause/resume "
            f"planning_requests={len(provider.planning_requests)} "
            f"review_requests={len(provider.review_requests)}"
        )
        return 0
    finally:
        provider.release()
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
