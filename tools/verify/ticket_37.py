#!/usr/bin/env python3
"""#37 验收：HITL 端到端集成（verify-only）。

本脚本由不实现该票的一方编写（D-098），全程离线，只经公开 CLI
``uv run --project <worktree> se run``、控制文件与磁盘产物断言。

覆盖场景（每个场景使用独立临时目录 + 真实 git 仓库 + 离线 OpenAI 兼容服务 +
假 claude harness）：
A. adjudicate accept：T1.1 三次耗尽 -> NEEDS_HUMAN/隔离区/常驻存活；accept 后
   隔离区 --no-ff 合入 main、不重跑探针、human_accept 进状态/事件/changelog、
   隔离区保留、下游 T2.1 完成、run completed/sealed、退出码 0、stdout 末行 run-id。
B. pause/resume：T1.1 RUNNING 时 pause(kill_running:false) -> 当前完成、下一票
   不派发、paused/常驻/未封存；非法命令 rejected+reason；done 幂等键跳过；
   T1.1 DONE 时 rerun-ticket -> TASK_DONE；resume 后 T2.1 完成并封存。
C. rerun-ticket：T1.1 RUNNING 时 rerun -> TASK_RUNNING（reason sidecar、不派发）；
   attempt 1 失败后 paused 边界合法 rerun -> 暂停不派发；resume 后 attempt 2
   单调递增并成功，下游完成封存。
D. adjudicate reject：T1.1 耗尽 -> reject -> 隔离区丢弃、T1.1 FAILED、T2.1
   BLOCKED、run failed + run_failed phase=human_reject、封存退出、无合并/
   changelog/human_accept、封存后无写入。
E. adjudicate retry：T1.1 耗尽 -> retry -> 隔离区丢弃、旧 attempts 保留、
   attempt 归零（终态 attempt=1）、新票 attempt_no=len+1=4 从当前 main 重开、
   人工理由进 prior_evidence、下一次成功 -> completed/sealed。
F. kill_running：T1.1 RUNNING 时 pause(kill_running:true) 终止父子孙进程树 ->
   INTERRUPTED/FAIL_INTERRUPTED、计一次尝试、running 清空、worktree 删除、
   paused 常驻未封存、命令 done；resume 后剩余预算成功并完成封存。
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
SLEEP_LONG_S = 120.0
TIMELY_S = 20.0

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

PLANNING = ticket_15e.PLANNING
DOC_PLANNING = ticket_15e.DOC_PLANNING
_DEPLOY = 'deploy_cmd: python -c "import sys; sys.exit(0)"\n'


def _probe_cmd(tc: str, expected: str) -> str:
    script = (
        "import os,pathlib,sys; "
        "p=pathlib.Path(os.environ['SE37_PROBE_LOG']); "
        "f=p.open('a',encoding='utf-8'); "
        f"f.write('{tc}'+chr(10)); "
        "f.close(); "
        f"t=pathlib.Path('{expected}'); "
        "ok=t.is_file() and 'GOOD' in t.read_text(encoding='utf-8',errors='replace'); "
        "sys.exit(0 if ok else 1)"
    )
    return f'python -c "{script}"'


TEST_MD = (
    "### TC-01\n\n"
    "requirement: REQ-01\npreconditions: 临时目录\n"
    "input: T1.1\nexpected: src/app.py 存在且含 GOOD\n"
    + _DEPLOY
    + f"probe_cmd: {_probe_cmd('TC-01', 'src/app.py')}\n"
    + "\n### TC-02\n\n"
    + "requirement: REQ-01\npreconditions: 临时目录\n"
    + "input: T2.1\nexpected: src/lib.py 存在且含 GOOD\n"
    + _DEPLOY
    + f"probe_cmd: {_probe_cmd('TC-02', 'src/lib.py')}\n"
)

_META_T1 = (
    "<!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; "
    "allowed-files: src/app.py; retry-limit: 3; scope: app -->"
)
_META_T2 = (
    "<!-- id: T2.1; kind: coding; deps: T1.1; design-section: 2; test-cases: TC-02; "
    "allowed-files: src/lib.py; retry-limit: 3; scope: lib -->"
)
TASK_MD = f"## Phase 1\n\n- [ ] T1.1 创建 app {_META_T1}\n- [ ] T2.1 创建 lib {_META_T2}\n"

FAKE_SLEEPER = r"""
import os
import subprocess
import sys
import time
from pathlib import Path

mode = sys.argv[1]
pid_file = Path(sys.argv[2])
sleep_s = float(sys.argv[3])
if mode == "grandchild":
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(sleep_s)
else:
    gc_file = Path(str(pid_file) + ".gc")
    subprocess.Popen(
        [sys.executable, __file__, "grandchild", str(gc_file), str(sleep_s)]
    )
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(sleep_s)
"""

FAKE_CLAUDE = r"""
import json
import os
import subprocess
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
mode = os.environ.get("SE37_MODE", "")
fake_dir = Path(os.environ["SE37_FAKE_DIR"])
fake_dir.mkdir(parents=True, exist_ok=True)
with (fake_dir / "calls.ndjson").open("a", encoding="utf-8") as handle:
    handle.write(
        json.dumps(
            {
                "task_id": task_id,
                "attempt": attempt,
                "ticket_id": ticket_id,
                "prior_evidence": ticket.get("prior_evidence"),
                "main_marker": Path("src/main_marker.txt").is_file(),
            },
            ensure_ascii=False,
        )
        + "\n"
    )


def wait_release(name):
    (fake_dir / f"started-{name}").write_text(str(os.getpid()), encoding="utf-8")
    deadline = time.time() + float(os.environ.get("SE37_WAIT_S", "90"))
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
        "self_report": f"37 fake CLI {ticket_id}",
    }
    Path(package["result_path"]).write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


def spawn_tree(name, child_sleep_s):
    sleeper = Path(__file__).resolve().with_name("fake_sleeper.py")
    child_file = fake_dir / f"child-{name}.pid"
    gc_file = fake_dir / f"child-{name}.pid.gc"
    for path in (child_file, gc_file):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    proc = subprocess.Popen(
        [sys.executable, str(sleeper), "child", str(child_file), str(child_sleep_s)]
    )
    deadline = time.time() + 15
    grandchild = None
    while time.time() < deadline:
        if gc_file.is_file():
            raw = gc_file.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                grandchild = int(raw)
                break
        time.sleep(0.02)
    if grandchild is None:
        raise SystemExit("fake claude: grandchild did not start")
    info = {"parent": os.getpid(), "child": proc.pid, "grandchild": grandchild}
    pids_path = fake_dir / f"pids-{name}.json"
    temp = pids_path.with_name(pids_path.name + ".tmp")
    temp.write_text(json.dumps(info), encoding="utf-8")
    os.replace(temp, pids_path)
    time.sleep(float(os.environ.get("SE37_SLEEP_S", "120")))
    raise SystemExit(9)


if mode == "accept":
    if task_id == "T1.1":
        write_success("src/app.py", f"bad-37-acc-{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-37-acc")
    else:
        raise SystemExit(2)
elif mode == "pause":
    if task_id == "T1.1" and attempt == 1:
        wait_release("T1.1-a1")
        write_success("src/app.py", "GOOD-app-37-pause")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-37-pause")
    else:
        raise SystemExit(2)
elif mode == "rerun":
    if task_id == "T1.1" and attempt == 1:
        wait_release("T1.1-a1")
        raise SystemExit(1)
    elif task_id == "T1.1":
        write_success("src/app.py", f"GOOD-app-37-rerun-a{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-37-rerun")
    else:
        raise SystemExit(2)
elif mode == "reject":
    if task_id == "T1.1":
        write_success("src/app.py", f"bad-37-rej-{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-37-rej")
    else:
        raise SystemExit(2)
elif mode == "retry":
    if task_id == "T1.1":
        if attempt <= 3:
            write_success("src/app.py", f"bad-37-retry-{attempt}")
        else:
            write_success("src/app.py", f"GOOD-app-37-retry-a{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-37-retry")
    else:
        raise SystemExit(2)
elif mode == "kill":
    if task_id == "T1.1" and attempt == 1:
        spawn_tree("T1.1-a1", float(os.environ.get("SE37_SLEEP_S", "120")))
    elif task_id == "T1.1":
        write_success("src/app.py", f"GOOD-app-37-kill-a{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-37-kill")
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
                    "item": "37-hitl-integration",
                    "status": "PASSED",
                    "evidence": "offline fake provider",
                }
            ],
        },
        ensure_ascii=False,
    )


def _document(artifact: str, doc_id: str, role: str, deps: list[str]) -> str:
    if artifact == "test.md":
        body = TEST_MD
    elif artifact == "task.md":
        body = TASK_MD
    else:
        body = ticket_15e.BODIES[artifact]
    return (
        "---\n"
        f"doc_id: {doc_id}\n"
        f"type: {doc_id}\n"
        "doc_status: draft\n"
        "version: 00000000\n"
        f"depends_on: [{', '.join(deps)}]\n"
        f"author_role: {role}\n"
        "created_at: 2026-12-15T00:00:00Z\n"
        "---\n\n"
        f"<!-- offline-fake-37: {artifact} -->\n\n"
        f"{body}"
    )


class FakeProvider:
    """OpenAI-compatible offline server: fixed 2-task docs and review PASSED."""

    def __init__(self, reviewer_prompt: str) -> None:
        self._lock = threading.Lock()
        self._index = 0
        self._reviewer_prompt = reviewer_prompt.strip()
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []
        self.goal_requests: list[dict[str, Any]] = []
        self.evaluator_requests: list[dict[str, Any]] = []
        self.author_requests: list[dict[str, Any]] = []
        ticket_15e.PROPOSAL_HASHES.clear()

    def respond(self, body: dict[str, Any]) -> str:
        system, user = _split_messages(body.get("messages") or [])
        combined = f"{system}\n{user}"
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
            with self._lock:
                self.goal_requests.append(record)
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(idea_match.group(1).strip() if idea_match else "37 hitl"),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            with self._lock:
                payload_eval = ticket_15e.review_payload(system, user)
                self.evaluator_requests.append({**record, "response": payload_eval})
            return json.dumps(payload_eval, ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            with self._lock:
                payload_author = ticket_15e.author_payload(system, user)
                self.author_requests.append(record)
            return json.dumps(payload_author, ensure_ascii=False)
        if ticket_15e._is_discussion_request(system, user):
            with self._lock:
                record["artifact"] = "discussion.md"
                self.planning_requests.append(record)
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        with self._lock:
            index = self._index
            self._index += 1
            artifact = _infer_artifact(combined, index)
            record["artifact"] = artifact
            self.planning_requests.append(record)
        entry = next(item for item in PLANNING if item[1] == artifact)
        content = _document(artifact, entry[2], entry[3], list(entry[4]))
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
                "id": "chatcmpl-37",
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
        if upper.startswith("ANTHROPIC_") or name in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}:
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
    try:
        root = psutil.Process(proc.pid)
        children = root.children(recursive=True)
    except psutil.Error:
        root = None
        children = []
    for child in reversed(children):
        try:
            child.kill()
        except psutil.Error:
            pass
    if root is not None:
        try:
            root.kill()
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


def _create_time(pid: int) -> float | None:
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return None
        return float(proc.create_time())
    except psutil.Error:
        return None


def _pid_alive(pid: int, create_time: float | None) -> bool:
    if create_time is None:
        return False
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        if abs(float(proc.create_time()) - create_time) > 1.0:
            return False
        return bool(proc.is_running())
    except psutil.Error:
        return False


class TrackedPids:
    """Identity-safe registry of fake-harness PIDs in one scenario work dir."""

    def __init__(self) -> None:
        self._procs: dict[int, float] = {}

    def capture_tree(self, info: dict[str, Any], label: str) -> None:
        for role in ("parent", "child", "grandchild"):
            pid = info.get(role)
            _assert(
                isinstance(pid, int) and not isinstance(pid, bool) and pid > 0,
                f"#37 {label} 假 harness 记录的 {role} PID 非法：{pid!r}",
            )
            ct = _create_time(pid)
            _assert(
                ct is not None,
                f"#37 {label} 记录的 {role} PID {pid} 已不存在（进程树未存活）",
            )
            self._procs[pid] = ct

    def alive_pids(self) -> list[int]:
        return [pid for pid, ct in self._procs.items() if _pid_alive(pid, ct)]

    def all_dead(self) -> bool:
        return not self.alive_pids()

    def describe(self) -> dict[str, Any]:
        return {
            str(pid): {"create_time": ct, "alive": _pid_alive(pid, ct)}
            for pid, ct in self._procs.items()
        }

    def cleanup(self) -> None:
        for pid, ct in list(self._procs.items()):
            if not _pid_alive(pid, ct):
                continue
            try:
                root = psutil.Process(pid)
                if abs(float(root.create_time()) - ct) > 1.0:
                    continue
                children = root.children(recursive=True)
            except psutil.Error:
                continue
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.Error:
                    pass
            try:
                root.kill()
            except psutil.Error:
                pass


def _snapshot(
    run_dir: Path | None,
    running: Running | None = None,
    tracked: TrackedPids | None = None,
) -> str:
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
                    "quarantine": item.get("quarantine"),
                    "human_accept": item.get("human_accept"),
                    "attempts": [
                        {"attempt_no": a.get("attempt_no"), "outcome": a.get("outcome")}
                        for a in item.get("attempts") or []
                        if isinstance(a, dict)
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
                }
                for item in state.get("tickets") or []
                if isinstance(item, dict)
            ]
            lines.append(
                "STATE "
                + json.dumps(
                    {
                        "status": state.get("status"),
                        "running": state.get("running"),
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
            codes: dict[str, Any] = {}
            for item in sorted(rejected.glob("*.reason.json")):
                data = _safe_json(item)
                codes[item.name] = None if data is None else data.get("code")
            if codes:
                lines.append("REJECTED_CODES " + json.dumps(codes, ensure_ascii=False))
    if tracked is not None:
        lines.append("PIDS " + json.dumps(tracked.describe(), ensure_ascii=False))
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


def _place_text(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: dict[str, Any]) -> None:
    _place_text(run_dir, name, json.dumps(payload, ensure_ascii=False))


def _new_name() -> str:
    return f"{uuid.uuid4()}.json"


def _find_run_dirs(work: Path) -> list[Path]:
    runs = work / "runs"
    if not runs.is_dir():
        return []
    return [
        item for item in sorted(runs.iterdir()) if item.is_dir() and (item / "state.json").is_file()
    ]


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


def _ticket_for(
    state: dict[str, Any] | None, task_id: str, attempt_no: int
) -> dict[str, Any] | None:
    for item in _coding_tickets(state, task_id):
        if item.get("attempt_no") == attempt_no:
            return item
    for item in _tickets(state):
        if item.get("task_id") == task_id and item.get("attempt_no") == attempt_no:
            return item
    return None


def _attempts(task: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not task:
        return []
    return [item for item in task.get("attempts") or [] if isinstance(item, dict)]


def _attempt_core(records: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (
            item.get("attempt_no"),
            item.get("outcome"),
            tuple(item.get("ticket_ids") or []),
            item.get("started_at"),
            item.get("finished_at"),
        )
        for item in records
        if isinstance(item, dict)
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


def _calls_for(fake_dir: Path, task_id: str) -> list[dict[str, Any]]:
    return [call for call in _fake_calls(fake_dir) if call.get("task_id") == task_id]


def _events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    events: list[dict[str, Any]] = []
    if not path.is_file():
        return events
    for line in _safe_text(path).splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def _matching_events(
    events: list[dict[str, Any]], name: str, **fields: Any
) -> list[dict[str, Any]]:
    return [
        event
        for event in events
        if event.get("event") == name and all(event.get(k) == v for k, v in fields.items())
    ]


def _require_event(events: list[dict[str, Any]], name: str, **fields: Any) -> dict[str, Any]:
    found = _matching_events(events, name, **fields)
    _assert(
        bool(found),
        f"#37 缺少事件 {name} {fields!r}；现有事件名："
        f"{sorted({str(event.get('event')) for event in events})!r}",
    )
    return found[0]


def _event_index(events: list[dict[str, Any]], target: dict[str, Any]) -> int:
    for index, event in enumerate(events):
        if event is target:
            return index
    return events.index(target)


def _require_ticket_events(
    events: list[dict[str, Any]],
    task_id: str,
    attempt: int,
    outcome: str,
    ticket_status: str,
) -> None:
    _require_event(
        events, "ticket_finished", task_id=task_id, attempt=attempt, status=ticket_status
    )
    _require_event(events, "outcome_derived", task_id=task_id, attempt=attempt, outcome=outcome)


def _changelog_entries(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in _safe_text(path).splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            entries.append(item)
    return entries


def _probe_records(probe_log: Path) -> list[str]:
    if not probe_log.is_file():
        return []
    return [line.strip() for line in _safe_text(probe_log).splitlines() if line.strip()]


def _probe_count(probe_log: Path, tc: str) -> int:
    return sum(1 for item in _probe_records(probe_log) if item == tc)


def _git(project: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(project), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"#37 git {' '.join(args)} 失败 rc={proc.returncode}: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc.stdout.strip()


def _commit_on_main(project: Path, rel_path: str, content: str, message: str) -> str:
    target = project / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(project, "add", "--", rel_path)
    _git(
        project,
        "-c",
        "user.name=verify-37",
        "-c",
        "user.email=verify-37@example.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-m",
        message,
    )
    return _git(project, "rev-parse", "HEAD")


def _merge_parent_count(project: Path, commit: str) -> int:
    tokens = _git(project, "rev-list", "--parents", "-n", "1", commit).split()
    return max(0, len(tokens) - 1)


def _reason_fields(reason: dict[str, Any], name: str, expected_code: str) -> None:
    _assert(
        reason.get("code") == expected_code,
        f"#37 rejected/{name[:-5]}.reason.json code={reason.get('code')!r}，"
        f"期望 {expected_code!r}：{reason!r}",
    )
    message = reason.get("message")
    _assert(
        isinstance(message, str) and bool(message.strip()),
        f"#37 rejected reason.message 为空或非字符串：{reason!r}",
    )
    at = reason.get("at")
    _assert(
        isinstance(at, str) and bool(at.strip()),
        f"#37 rejected reason.at 为空或非字符串：{reason!r}",
    )


def _wait_rejected(
    run_dir: Path,
    name: str,
    expected: dict[str, Any] | str,
    expected_code: str,
    snapshot: Callable[[], str],
    timeout: float = 15,
) -> dict[str, Any]:
    control = run_dir / "control"
    rejected = control / "rejected"
    reason_path = rejected / f"{name[:-5]}.reason.json"

    def ready() -> bool:
        state = _safe_json(run_dir / "state.json") or {}
        status = state.get("status")
        if status in {"failed", "completed"}:
            raise AssertionError(
                f"#37 等待 rejected/{name}（期望 {expected_code}）时 run 已进入 {status}"
                f"（疑似崩溃/误终态）\n{snapshot()}"
            )
        if (
            not (control / name).exists()
            and (control / "done" / name).is_file()
            and not (rejected / name).is_file()
        ):
            raise AssertionError(
                f"#37 命令 {name} 被错误接受并移入 control/done/，期望 rejected "
                f"code={expected_code}\n{snapshot()}"
            )
        return (
            not (control / name).exists() and (rejected / name).is_file() and reason_path.is_file()
        )

    _wait_for(
        ready,
        timeout,
        f"#37 命令 {name} 未在 {timeout}s 内被移入 rejected/ 并写 reason"
        f"（期望 code={expected_code}；当前可能仍 pending 或未实现）",
        snapshot,
    )
    raw = _safe_text(rejected / name)
    if isinstance(expected, dict):
        try:
            loaded = json.loads(raw)
        except ValueError as exc:
            raise AssertionError(f"#37 rejected/{name} 不是合法 JSON：{raw[:200]}") from exc
        _assert(
            loaded == expected, f"#37 rejected/{name} 原命令内容改变：{loaded!r} != {expected!r}"
        )
    else:
        _assert(
            raw.strip() == expected.strip(),
            f"#37 rejected/{name} 原命令内容改变：{raw[:200]!r}",
        )
    _assert(not (control / "done" / name).exists(), f"#37 被拒命令 {name} 不应出现在 done/")
    reason = _safe_json(reason_path)
    _assert(reason is not None, f"#37 rejected reason 不是 JSON 对象：{reason_path}")
    _reason_fields(reason, name, expected_code)
    return reason


def _wait_done(
    run_dir: Path,
    name: str,
    payload: dict[str, Any],
    snapshot: Callable[[], str],
    timeout: float = 15,
) -> dict[str, Any]:
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    reason_path = rejected / f"{name[:-5]}.reason.json"
    deadline = time.monotonic() + timeout
    while True:
        if not (control / name).exists() and (done / name).is_file():
            loaded = _safe_json(done / name)
            _assert(
                loaded == payload,
                f"#37 done/{name} 未按原样保留命令：{loaded!r} != {payload!r}\n{snapshot()}",
            )
            return payload
        if (rejected / name).is_file() or reason_path.is_file():
            reason = _safe_json(reason_path) or {}
            raise AssertionError(
                f"#37 命令 {name} 被拒绝而非接受：code={reason.get('code')!r} "
                f"reason={reason!r}\n{snapshot()}"
            )
        _assert(
            time.monotonic() < deadline,
            f"#37 命令 {name} 未在 {timeout}s 内被接受并移入 control/done/\n{snapshot()}",
        )
        time.sleep(0.05)


def _wait_pending_gone(
    run_dir: Path, name: str, snapshot: Callable[[], str], timeout: float = 15
) -> None:
    _wait_for(
        lambda: not (run_dir / "control" / name).exists(),
        timeout,
        f"#37 待处理命令 {name} 未被消费/跳过",
        snapshot,
    )


def _wait_state(
    run_dir: Path,
    predicate: Callable[[dict[str, Any]], Any],
    timeout: float,
    message: str,
    snapshot: Callable[[], str],
) -> dict[str, Any]:
    def check() -> dict[str, Any] | None:
        state = _safe_json(run_dir / "state.json")
        if state is not None and predicate(state):
            return state
        return None

    return _wait_for(check, timeout, message, snapshot)


def _wait_terminal(
    run_dir: Path,
    running: Running,
    expected_status: str,
    timeout: float,
    snapshot: Callable[[], str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + timeout
    state: dict[str, Any] = {}
    manifest: dict[str, Any] = {}
    other = "failed" if expected_status == "completed" else "completed"
    while True:
        state = _safe_json(run_dir / "state.json") or {}
        manifest = _safe_json(run_dir / "manifest.json") or {}
        sealed = isinstance(manifest.get("sealed_at"), str) and bool(
            str(manifest.get("sealed_at")).strip()
        )
        _assert(
            state.get("status") != other,
            f"#37 run 终态为 {other}，期望 {expected_status}\n{snapshot()}",
        )
        if sealed and state.get("status") != expected_status:
            raise AssertionError(
                f"#37 run 已封存但状态漂移为 {state.get('status')!r}，期望 {expected_status} "
                f"（封存后仍有状态写入）\n{snapshot()}"
            )
        if state.get("status") == expected_status and sealed:
            if running.proc.poll() is not None:
                break
            _assert(
                time.monotonic() < deadline,
                f"#37 run 已 {expected_status}/sealed 但常驻进程未在 {timeout}s 内退出\n"
                f"{snapshot()}",
            )
            time.sleep(0.05)
            continue
        if running.proc.poll() is not None:
            _assert(
                state.get("status") == expected_status and sealed,
                f"#37 se run 提前退出 rc={running.proc.poll()} 且未 {expected_status}/sealed\n"
                f"{snapshot()}",
            )
            break
        _assert(
            time.monotonic() < deadline,
            f"#37 run 未在 {timeout}s 内进入 {expected_status} 并封存\n{snapshot()}",
        )
        time.sleep(0.05)
    rc = running.proc.wait(timeout=20)
    _assert(rc == 0, f"#37 se run 退出码 {rc}，期望 0\n{running.tail()}")
    return _safe_json(run_dir / "state.json") or state, _safe_json(
        run_dir / "manifest.json"
    ) or manifest


def _assert_stdout_run_id(running: Running, run_dir: Path) -> None:
    lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
    _assert(
        bool(lines) and lines[-1] == run_dir.name,
        f"#37 se run 末行未打印 run-id={run_dir.name!r}：{lines[-3:]!r}",
    )


def _worktrees_root(work: Path, run_dir: Path) -> Path:
    return (work / ".se" / "worktrees" / run_dir.name).resolve()


def _assert_worktree_gone(worktree: Path, snapshot: Callable[[], str], label: str) -> None:
    _wait_for(
        lambda: not worktree.exists(),
        10,
        f"#37 {label} worktree 未清理/删除：{worktree}",
        snapshot,
    )


def _assert_worktrees_clean(work: Path, run_dir: Path, label: str) -> None:
    root = _worktrees_root(work, run_dir)
    if root.is_dir():
        remaining = sorted(item.name for item in root.iterdir())
        _assert(
            not remaining,
            f"#37 {label} 运行结束 worktree 根目录仍有残留：{remaining!r} ({root})",
        )


def _assert_consistency(run_dir: Path, state: dict[str, Any]) -> None:
    _assert(
        run_dir.name == state.get("run_id"),
        f"#37 state.run_id 不匹配：{state.get('run_id')!r}",
    )
    events = _events(run_dir)
    seqs: list[int] = []
    for event in events:
        seq = event.get("seq")
        _assert(
            isinstance(seq, int) and not isinstance(seq, bool) and seq >= 1,
            f"#37 事件缺少合法 seq：{event!r}",
        )
        _assert(
            isinstance(event.get("event"), str) and bool(event["event"]),
            f"#37 事件缺少 event 名：{event!r}",
        )
        _assert(
            event.get("run_id") == run_dir.name,
            f"#37 事件 run_id 不匹配：{event!r}",
        )
        seqs.append(seq)
    _assert(seqs == sorted(seqs), f"#37 events.jsonl seq 非单调：{seqs[-20:]!r}")
    state_seq = state.get("seq")
    _assert(
        isinstance(state_seq, int) and (not seqs or state_seq >= seqs[-1]),
        f"#37 state.seq={state_seq!r} 落后于事件末 seq={seqs[-1] if seqs else None!r}",
    )
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        manifest.get("run_id") == run_dir.name,
        f"#37 manifest.run_id 不匹配：{manifest.get('run_id')!r}",
    )
    pending = sorted(item.name for item in (run_dir / "control").glob("*.json") if item.is_file())
    _assert(not pending, f"#37 control/ 仍滞留待处理命令：{pending!r}")
    running_tickets = [
        item.get("id") for item in _tickets(state) if item.get("status") == "RUNNING"
    ]
    _assert(not running_tickets, f"#37 state 仍存在 RUNNING 票：{running_tickets!r}")
    quarantine_paths: set[str] = set()
    for item in state.get("quarantine") or []:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            quarantine_paths.add(item["path"])
    for task in state.get("tasks") or []:
        if isinstance(task, dict) and isinstance(task.get("quarantine"), str):
            if task["quarantine"]:
                quarantine_paths.add(task["quarantine"])
    for relative in quarantine_paths:
        candidate = Path(relative)
        target = candidate if candidate.is_absolute() else run_dir / candidate
        _assert(target.exists(), f"#37 state 记录的隔离区路径在磁盘不存在：{relative!r}")


def _assert_no_post_seal_writes(
    run_dir: Path,
    state: dict[str, Any],
    events: list[dict[str, Any]],
    expected_last_event: str,
    label: str,
) -> None:
    manifest = _safe_json(run_dir / "manifest.json") or {}
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#37 {label} manifest.sealed_at 为空或非字符串：{manifest!r}",
    )
    last = events[-1] if events else {}
    _assert(
        last.get("event") == expected_last_event,
        f"#37 {label} manifest.sealed_at 之后仍追加事件：last={last!r}",
    )
    sealed_ns = (run_dir / "manifest.json").stat().st_mtime_ns
    tracked = ("state.json", "events.jsonl", "artifacts/changelog.ndjson", "artifacts/CHANGELOG.md")
    before: dict[str, int | None] = {}
    for relative in tracked:
        path = run_dir / relative
        before[relative] = path.stat().st_mtime_ns if path.is_file() else None
    time.sleep(0.3)
    for relative in tracked:
        path = run_dir / relative
        after = path.stat().st_mtime_ns if path.is_file() else None
        _assert(
            after == before[relative],
            f"#37 {label} manifest 封存后仍写入 {relative}：mtime_ns {before[relative]} -> {after}",
        )
        if after is not None:
            _assert(
                after <= sealed_ns,
                f"#37 {label} manifest 封存后写入 {relative}：mtime_ns={after} > {sealed_ns}",
            )
    fresh = _safe_json(run_dir / "state.json") or {}
    _assert(
        fresh.get("seq") == state.get("seq"),
        f"#37 {label} manifest 封存后 state.seq 继续增长：{state.get('seq')} -> {fresh.get('seq')}",
    )


def _force_rmtree(path: Path) -> None:
    if not path.exists():
        return
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files:
            try:
                os.chmod(Path(root) / name, 0o666)
            except OSError:
                pass
        for name in dirs:
            try:
                os.chmod(Path(root) / name, 0o777)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def _setup_work(root: Path, name: str, base_url: str) -> tuple[Path, Path, Path]:
    work = root / name
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    (work / "fake_sleeper.py").write_text(FAKE_SLEEPER, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    return work, fake_dir, fake_dir / "probe.log"


def _launch(
    root: Path, name: str, base_url: str, mode: str, marker: str, label: str
) -> tuple[Path, Path, Path, Running, Path]:
    work, fake_dir, probe_log = _setup_work(root, name, base_url)
    env = _clean_env(
        {
            "SE37_MODE": mode,
            "SE37_FAKE_DIR": str(fake_dir),
            "SE37_WAIT_S": "90",
            "SE37_SLEEP_S": str(SLEEP_LONG_S),
            "SE37_PROBE_LOG": str(probe_log),
        }
    )
    running = _start(
        [UV or "uv", "run", "--project", str(REPO), "se", "run", "--idea", f"{marker} {mode}"],
        work,
        env,
        label,
    )
    try:
        run_dir = _wait_for(
            lambda: (_find_run_dirs(work) or [None])[0],
            30,
            f"#37 {label} 未找到 run 目录",
            lambda: _snapshot(None, running),
        )
    except BaseException:
        _kill_process_tree(running.proc)
        raise
    return work, fake_dir, probe_log, running, run_dir


def _exhausted_ok(run_dir: Path, state: dict[str, Any]) -> bool:
    t1 = _task_map(state).get("T1.1") or {}
    attempts = _attempts(t1)
    return (
        state.get("status") == "needs_human"
        and t1.get("status") == "NEEDS_HUMAN"
        and [item.get("attempt_no") for item in attempts] == [1, 2, 3]
        and [item.get("outcome") for item in attempts] == ["FAIL_GATE"] * 3
        and t1.get("quarantine") == "quarantine/T1.1"
        and (run_dir / "quarantine" / "T1.1").is_dir()
    )


def _wait_exhausted(
    run_dir: Path,
    running: Running,
    snapshot: Callable[[], str],
    label: str,
    timeout: float = 90,
) -> dict[str, Any]:
    return _wait_state(
        run_dir,
        lambda state: (
            _exhausted_ok(run_dir, state)
            and running.proc.poll() is None
            and not bool((_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"))
        ),
        timeout,
        f"#37 {label} T1.1 三次尝试后未进入 NEEDS_HUMAN/隔离区并保持常驻未封存",
        snapshot,
    )


def _assert_control_final(
    run_dir: Path,
    done_names: list[str],
    rejected: dict[str, str],
    snapshot: Callable[[], str],
    label: str,
) -> None:
    control = run_dir / "control"
    done = control / "done"
    rejected_dir = control / "rejected"
    for name in done_names:
        _assert((done / name).is_file(), f"#37 {label} 已完成命令缺少 done/{name}\n{snapshot()}")
    for name, code in rejected.items():
        _assert(
            (rejected_dir / name).is_file() and not (done / name).exists(),
            f"#37 {label} rejected/{name} 丢失或误入 done/\n{snapshot()}",
        )
        reason = _safe_json(rejected_dir / f"{name[:-5]}.reason.json")
        _assert(reason is not None, f"#37 {label} 缺少 rejected/{name[:-5]}.reason.json")
        _reason_fields(reason, name, code)
    pending = sorted(item.name for item in control.glob("*.json") if item.is_file())
    _assert(not pending, f"#37 {label} control/ 仍滞留待处理命令：{pending!r}")


def _assert_sealed(manifest: dict[str, Any], label: str) -> str:
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#37 {label} manifest.sealed_at 为空或非字符串：{manifest!r}",
    )
    return sealed_at


def _prior_evidence_blobs(state: dict[str, Any], task_id: str, attempt_no: int) -> list[Any]:
    blobs: list[Any] = []
    for ticket in _coding_tickets(state, task_id):
        if ticket.get("attempt_no") == attempt_no and ticket.get("prior_evidence"):
            blobs.append(ticket["prior_evidence"])
    task = _task_map(state).get(task_id) or {}
    for record in _attempts(task):
        if record.get("attempt_no") == attempt_no and record.get("prior_evidence"):
            blobs.append(record["prior_evidence"])
    return blobs


def _scenario_accept(root: Path, base_url: str) -> None:
    work, fake_dir, probe_log, running, run_dir = _launch(
        root, "accept", base_url, "accept", "#37-ACCEPT", "se37-accept"
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    try:
        state = _wait_exhausted(run_dir, running, snapshot, "A")
        t1 = _task_map(state)["T1.1"]
        t2 = _task_map(state).get("T2.1") or {}
        quarantine = run_dir / "quarantine" / "T1.1"
        _assert(
            t1.get("attempt") == 3
            and (quarantine / "src" / "app.py").is_file()
            and "bad-37-acc-3" in _safe_text(quarantine / "src" / "app.py"),
            f"#37 A 耗尽后 T1.1 attempt/隔离区内容异常：{t1!r}\n{snapshot()}",
        )
        _assert(
            t2.get("status") in {"TODO", "BLOCKED"} and t2.get("attempt") == 0,
            f"#37 A 耗尽时下游 T2.1 不应被派发：{t2!r}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3]
            and _calls_for(fake_dir, "T2.1") == [],
            f"#37 A 耗尽时应恰有 T1.1 三次尝试：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-01") == 3 and _probe_count(probe_log, "TC-02") == 0,
            f"#37 A 耗尽时探针计数异常：{_probe_records(probe_log)!r}",
        )
        _assert(
            not (run_dir / "project" / "src" / "app.py").exists(),
            "#37 A 耗尽未 accept 前不应合并 src/app.py 到 main",
        )
        before_events = _events(run_dir)
        _require_event(before_events, "quarantine_created", task_id="T1.1")
        for attempt in (1, 2, 3):
            _require_ticket_events(before_events, "T1.1", attempt, "FAIL_GATE", "DONE")
        _assert(
            not _matching_events(before_events, "human_accept", task_id="T1.1"),
            f"#37 A accept 前不应出现 human_accept 事件：{before_events[-8:]!r}",
        )

        reason = "human reviewed quarantine 37; accept"
        accept_name = _new_name()
        accept_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": reason,
            "operator": "human",
            "extra_field": {"nested": [1, 2, 3]},
        }
        tc01_before = _probe_count(probe_log, "TC-01")
        _place_json(run_dir, accept_name, accept_payload)
        _wait_done(run_dir, accept_name, accept_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and tasks.get("T2.1", {}).get("status") == "DONE",
            f"#37 A accept 后任务未全部 DONE：{tasks!r}\n{snapshot()}",
        )
        _assert(
            tasks["T1.1"].get("human_accept") is True,
            f"#37 A state 未记录 T1.1 human_accept=true：{tasks['T1.1']!r}",
        )
        owning = _ticket_for(final_state, "T1.1", 3)
        _assert(
            owning is not None and owning.get("status") == "DONE",
            f"#37 A T1.1 拥有票 a3 应为 DONE：{owning!r}",
        )
        stale = [
            item.get("id")
            for item in _tickets(final_state)
            if item.get("status") in {"RUNNING", "NEEDS_HUMAN"}
        ]
        _assert(not stale, f"#37 A 终态仍残留 RUNNING/NEEDS_HUMAN 票：{stale!r}")
        _assert(
            quarantine.is_dir() and "bad-37-acc-3" in _safe_text(quarantine / "src" / "app.py"),
            f"#37 A accept 后隔离区应保留且内容不变：{quarantine}",
        )
        events = _events(run_dir)
        adj_event = _require_event(
            events, "adjudication_received", task_id="T1.1", decision="accept", reason=reason
        )
        _assert(
            str(adj_event.get("command_file", "")).endswith(accept_name),
            f"#37 A adjudication_received.command_file 应指向 {accept_name}：{adj_event!r}",
        )
        human_event = _require_event(events, "human_accept", task_id="T1.1")
        merge_event = _require_event(events, "merge_completed", task_id="T1.1", human_accept=True)
        changelog_event = _require_event(
            events, "changelog_appended", task_id="T1.1", status="HUMAN_ACCEPT"
        )
        merge_sha = str(merge_event.get("commit") or "")
        _assert(
            bool(merge_sha)
            and human_event.get("merged") is True
            and human_event.get("reason") == reason
            and human_event.get("commit", merge_sha) == merge_sha,
            f"#37 A human_accept 事件字段异常：{human_event!r}",
        )
        files = merge_event.get("files_modified") or []
        _assert(
            any(isinstance(item, dict) and item.get("path") == "src/app.py" for item in files),
            f"#37 A merge_completed.files_modified 缺少 src/app.py：{files!r}",
        )
        _assert(
            changelog_event.get("commit") == merge_sha,
            f"#37 A changelog_appended.commit 与合并提交不一致：{changelog_event!r}",
        )
        run_completed = _require_event(events, "run_completed")
        _require_event(events, "run_status_changed", to="completed")
        _require_ticket_events(events, "T2.1", 1, "PASS", "DONE")
        _assert(
            _event_index(events, adj_event)
            < _event_index(events, human_event)
            < _event_index(events, merge_event)
            < _event_index(events, changelog_event)
            < _event_index(events, run_completed),
            f"#37 A accept 事件顺序异常：{events[-16:]!r}",
        )
        project = run_dir / "project"
        _assert(
            _merge_parent_count(project, merge_sha) >= 2,
            f"#37 A T1.1 accept 合并不是 --no-ff 双亲提交：{merge_sha}",
        )
        _assert(
            "bad-37-acc-3" in _git(project, "show", f"{merge_sha}:src/app.py"),
            f"#37 A main 中 src/app.py 不是隔离区第 3 次尝试内容："
            f"{_git(project, 'show', f'{merge_sha}:src/app.py')!r}",
        )
        _assert(
            "GOOD-lib-37-acc" in _git(project, "show", "HEAD:src/lib.py"),
            "#37 A 下游 T2.1 未合入 main",
        )
        t2_merge = _require_event(events, "merge_completed", task_id="T2.1", human_accept=False)
        _assert(
            _merge_parent_count(project, str(t2_merge.get("commit") or "")) >= 2,
            f"#37 A T2.1 合并不是 --no-ff：{t2_merge!r}",
        )
        _assert(
            tc01_before == 3 and _probe_count(probe_log, "TC-01") == 3,
            f"#37 A accept 不得重跑探针：before={tc01_before} "
            f"after={_probe_count(probe_log, 'TC-01')} records={_probe_records(probe_log)!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-02") == 1,
            f"#37 A 下游 T2.1 探针应只运行 1 次：{_probe_records(probe_log)!r}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#37 A accept 不得重跑 harness：{_fake_calls(fake_dir)!r}",
        )
        entries = _changelog_entries(run_dir)
        t1_entries = [entry for entry in entries if entry.get("task_id") == "T1.1"]
        t2_entries = [entry for entry in entries if entry.get("task_id") == "T2.1"]
        _assert(
            len(t1_entries) == 1
            and t1_entries[0].get("status") == "HUMAN_ACCEPT"
            and t1_entries[0].get("human_accept") is not False
            and t1_entries[0].get("commit") == merge_sha
            and len(t2_entries) == 1
            and t2_entries[0].get("status") == "SUCCESS",
            f"#37 A changelog 条目异常：{entries!r}",
        )
        _assert((run_dir / "artifacts" / "CHANGELOG.md").is_file(), "#37 A 缺少 CHANGELOG.md")
        _assert_sealed(final_manifest, "A")
        _assert_consistency(run_dir, final_state)
        _assert_control_final(run_dir, [accept_name], {}, snapshot, "A")
        _assert_stdout_run_id(running, run_dir)
        _assert_worktrees_clean(work, run_dir, "A")
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_pause(root: Path, base_url: str) -> None:
    work, fake_dir, probe_log, running, run_dir = _launch(
        root, "pause", base_url, "pause", "#37-PAUSE", "se37-pause"
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    try:
        _wait_for(
            lambda: (
                (fake_dir / "started-T1.1-a1").is_file()
                and _task_running(_safe_json(run_dir / "state.json"), "T1.1", 1)
            ),
            60,
            "#37 B T1.1 未进入 RUNNING（假 claude 未启动或被阻塞）",
            snapshot,
        )
        running_state = _safe_json(run_dir / "state.json") or {}
        ticket = _ticket_for(running_state, "T1.1", 1) or {}
        worktree = Path(str(ticket.get("worktree") or ""))
        _assert(
            bool(str(ticket.get("worktree") or "")) and worktree.is_dir(),
            f"#37 B T1.1 RUNNING 缺少 worktree：{ticket!r}",
        )
        _assert(running_state.get("running"), "#37 B RUNNING 时 state.running 不应为空")
        pause_name = _new_name()
        pause_payload = {"type": "pause", "kill_running": False}
        _place_json(run_dir, pause_name, pause_payload)
        _wait_done(run_dir, pause_name, pause_payload, snapshot, 15)
        mid = _wait_state(
            run_dir,
            lambda state: state.get("status") == "paused" and _task_running(state, "T1.1", 1),
            15,
            "#37 B pause 未在 T1.1 RUNNING 时被消费并置 paused",
            snapshot,
        )
        _assert(
            mid.get("running") and running.proc.poll() is None,
            f"#37 B pause(kill_running:false) 不应终止当前票或进程\n{snapshot()}",
        )
        _assert(
            not (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
            f"#37 B pause 期间 manifest 不应封存\n{snapshot()}",
        )
        inv_bad = _new_name()
        inv_bad_payload = "{not-json"
        inv_type = _new_name()
        inv_type_payload = {"type": "bogus-command-37", "task_id": "T1.1"}
        _place_text(run_dir, inv_bad, inv_bad_payload)
        _place_json(run_dir, inv_type, inv_type_payload)
        (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
        paused = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "paused"
                and _task_map(state).get("T1.1", {}).get("status") == "DONE"
                and _task_map(state).get("T1.1", {}).get("attempt") == 1
                and _task_map(state).get("T2.1", {}).get("attempt") == 0
                and _task_map(state).get("T2.1", {}).get("status") not in {"RUNNING", "DONE"}
                and not _calls_for(fake_dir, "T2.1")
            ),
            30,
            "#37 B T1.1 完成后未在 T2.1 派发前保持 paused",
            snapshot,
        )
        _wait_rejected(run_dir, inv_bad, inv_bad_payload, "INVALID_COMMAND", snapshot, 15)
        _wait_rejected(run_dir, inv_type, inv_type_payload, "INVALID_COMMAND", snapshot, 15)
        _assert(
            not (fake_dir / "started-T2.1-a1").exists()
            and not _coding_tickets(paused, "T2.1")
            and running.proc.poll() is None
            and not (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
            f"#37 B paused 后不应派发 T2.1/封存/退出\n{snapshot()}",
        )
        # done/ 幂等键：与已 done 命令同名的待处理文件应被跳过且不应用（不 resume）。
        _place_json(run_dir, pause_name, {"type": "resume"})
        _wait_pending_gone(run_dir, pause_name, snapshot, 15)
        _assert(
            not (run_dir / "control" / "rejected" / pause_name).exists(),
            f"#37 B 与 done/ 同名的重复待处理命令应被跳过，不应进 rejected/\n{snapshot()}",
        )
        _assert(
            _safe_json(run_dir / "control" / "done" / pause_name) == pause_payload,
            f"#37 B 重复命令覆盖了 done/{pause_name} 的幂等内容\n{snapshot()}",
        )
        time.sleep(0.3)
        after_dup = _safe_json(run_dir / "state.json") or {}
        _assert(
            after_dup.get("status") == "paused"
            and not _calls_for(fake_dir, "T2.1")
            and running.proc.poll() is None,
            f"#37 B 被跳过的重复 resume 不应解除 paused\n{snapshot()}",
        )
        before_t1 = copy.deepcopy(_task_map(after_dup).get("T1.1") or {})
        before_ticket_ids = [item.get("id") for item in _tickets(after_dup)]
        rr_done = _new_name()
        rr_done_payload = {"type": "rerun-ticket", "task_id": "T1.1"}
        _place_json(run_dir, rr_done, rr_done_payload)
        _wait_rejected(run_dir, rr_done, rr_done_payload, "TASK_DONE", snapshot, 15)
        after_rr = _safe_json(run_dir / "state.json") or {}
        _assert(
            _task_map(after_rr).get("T1.1") == before_t1
            and [item.get("id") for item in _tickets(after_rr)] == before_ticket_ids
            and not _calls_for(fake_dir, "T2.1"),
            f"#37 B TASK_DONE 拒绝不应改变 T1.1 状态/票或派发 T2.1\n{snapshot()}",
        )
        resume_name = _new_name()
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name, resume_payload, snapshot, 15)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and tasks.get("T2.1", {}).get("status") == "DONE",
            f"#37 B resume 后任务未全部 DONE：{tasks!r}\n{snapshot()}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#37 B harness 调用异常：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-01") == 1 and _probe_count(probe_log, "TC-02") == 1,
            f"#37 B 探针计数异常：{_probe_records(probe_log)!r}",
        )
        project = run_dir / "project"
        _assert(
            "GOOD-app-37-pause" in _git(project, "show", "HEAD:src/app.py")
            and "GOOD-lib-37-pause" in _git(project, "show", "HEAD:src/lib.py"),
            "#37 B project/main 内容异常",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            [e.get("status") for e in entries if e.get("task_id") == "T1.1"] == ["SUCCESS"]
            and [e.get("status") for e in entries if e.get("task_id") == "T2.1"] == ["SUCCESS"],
            f"#37 B changelog 条目异常：{entries!r}",
        )
        events = _events(run_dir)
        _require_event(events, "run_status_changed", to="paused")
        _require_event(events, "run_completed")
        _require_event(events, "run_status_changed", to="completed")
        _require_ticket_events(events, "T1.1", 1, "PASS", "DONE")
        _require_ticket_events(events, "T2.1", 1, "PASS", "DONE")
        _assert_worktree_gone(worktree, snapshot, "B")
        _assert_sealed(final_manifest, "B")
        _assert_consistency(run_dir, final_state)
        _assert_control_final(
            run_dir,
            [pause_name, resume_name],
            {
                inv_bad: "INVALID_COMMAND",
                inv_type: "INVALID_COMMAND",
                rr_done: "TASK_DONE",
            },
            snapshot,
            "B",
        )
        _assert_stdout_run_id(running, run_dir)
        _assert_worktrees_clean(work, run_dir, "B")
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_rerun(root: Path, base_url: str) -> None:
    work, fake_dir, probe_log, running, run_dir = _launch(
        root, "rerun", base_url, "rerun", "#37-RERUN", "se37-rerun"
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    try:
        _wait_for(
            lambda: (
                (fake_dir / "started-T1.1-a1").is_file()
                and _task_running(_safe_json(run_dir / "state.json"), "T1.1", 1)
            ),
            60,
            "#37 C T1.1 未进入 RUNNING（假 claude 未启动或被阻塞）",
            snapshot,
        )
        running_state = _safe_json(run_dir / "state.json") or {}
        ticket = _ticket_for(running_state, "T1.1", 1) or {}
        worktree = Path(str(ticket.get("worktree") or ""))
        _assert(worktree.is_dir(), f"#37 C T1.1 RUNNING 缺少 worktree：{ticket!r}")
        pause_name = _new_name()
        pause_payload = {"type": "pause", "kill_running": False}
        _place_json(run_dir, pause_name, pause_payload)
        _wait_done(run_dir, pause_name, pause_payload, snapshot, 15)
        _wait_state(
            run_dir,
            lambda state: state.get("status") == "paused" and _task_running(state, "T1.1", 1),
            15,
            "#37 C pause 未在 T1.1 RUNNING 时被消费并置 paused",
            snapshot,
        )
        rr_running = _new_name()
        rr_running_payload = {"type": "rerun-ticket", "task_id": "T1.1"}
        _place_json(run_dir, rr_running, rr_running_payload)
        (fake_dir / "release-T1.1-a1").write_text("fail", encoding="utf-8")
        _wait_rejected(run_dir, rr_running, rr_running_payload, "TASK_RUNNING", snapshot, 15)
        paused_state = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "paused"
                and _task_map(state).get("T1.1", {}).get("status") == "READY"
                and _task_map(state).get("T1.1", {}).get("attempt") == 1
                and [a.get("outcome") for a in _attempts(_task_map(state).get("T1.1"))]
                == ["FAIL_CONTRACT"]
                and _task_map(state).get("T2.1", {}).get("attempt") == 0
                and [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1]
                and not _calls_for(fake_dir, "T2.1")
                and running.proc.poll() is None
                and not bool((_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"))
            ),
            30,
            "#37 C T1.1-a1 失败后未暂停在重试 attempt2 派发前",
            snapshot,
        )
        _assert(
            not (run_dir / "control" / "done" / rr_running).exists(),
            f"#37 C TASK_RUNNING 被拒命令不应出现在 done/：{rr_running}",
        )
        old_t1 = _task_map(paused_state)["T1.1"]
        old_attempts = copy.deepcopy(_attempts(old_t1))
        old_ticket_ids = [item.get("id") for item in _coding_tickets(paused_state, "T1.1")]
        _assert(
            len(old_attempts) == 1
            and old_attempts[0].get("attempt_no") == 1
            and old_attempts[0].get("outcome") == "FAIL_CONTRACT"
            and len(old_ticket_ids) == 1,
            f"#37 C 重跑前 T1.1 历史异常：attempts={old_attempts!r} tickets={old_ticket_ids!r}",
        )
        rerun_name = _new_name()
        rerun_payload = {
            "type": "rerun-ticket",
            "task_id": "T1.1",
            "attempt": 99,
            "extra": "ignored-37",
        }
        _place_json(run_dir, rerun_name, rerun_payload)
        _wait_done(run_dir, rerun_name, rerun_payload, snapshot, 15)
        time.sleep(0.6)
        settled = _safe_json(run_dir / "state.json") or {}
        settled_t1 = _task_map(settled).get("T1.1") or {}
        _assert(
            settled.get("status") == "paused"
            and settled_t1.get("status") == "READY"
            and settled_t1.get("attempt") == 1
            and _attempts(settled_t1) == old_attempts
            and [item.get("id") for item in _coding_tickets(settled, "T1.1")] == old_ticket_ids
            and [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1]
            and not _calls_for(fake_dir, "T2.1")
            and running.proc.poll() is None,
            f"#37 C paused 期间提交合法 rerun 后不应立即派发\n{snapshot()}",
        )
        resume_name = _new_name()
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name, resume_payload, snapshot, 10)
        resumed = _wait_state(
            run_dir,
            lambda state: (
                _task_map(state).get("T1.1", {}).get("status") == "DONE"
                and len(_attempts(_task_map(state).get("T1.1"))) == 2
            ),
            30,
            "#37 C resume 后 T1.1 未完成且产生恰好 2 个 attempts",
            snapshot,
        )
        new_t1 = _task_map(resumed)["T1.1"]
        new_attempts = _attempts(new_t1)
        _assert(
            len(new_attempts) == 2
            and [item.get("attempt_no") for item in new_attempts] == [1, 2]
            and [item.get("outcome") for item in new_attempts] == ["FAIL_CONTRACT", "PASS"]
            and new_t1.get("attempt") == 2
            and _attempt_core(new_attempts[:1]) == _attempt_core(old_attempts),
            f"#37 C 重跑后 attempts 不符合「已有数量+1」：{new_attempts!r} "
            f"attempt={new_t1.get('attempt')!r}\n{snapshot()}",
        )
        new_tickets = _coding_tickets(resumed, "T1.1")
        _assert(
            len(new_tickets) == 2
            and sorted(item.get("attempt_no") for item in new_tickets) == [1, 2]
            and len({item.get("id") for item in new_tickets}) == 2
            and all(item.get("attempt_no") != 99 for item in new_tickets),
            f"#37 C 重跑后 T1.1 编码票重复或编号错误：{new_tickets!r}\n{snapshot()}",
        )
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        t1_final = tasks.get("T1.1") or {}
        t2_final = tasks.get("T2.1") or {}
        t1_attempts = _attempts(t1_final)
        _assert(
            t1_final.get("status") == "DONE"
            and t1_final.get("attempt") == 2
            and [item.get("attempt_no") for item in t1_attempts] == [1, 2]
            and [item.get("outcome") for item in t1_attempts] == ["FAIL_CONTRACT", "PASS"]
            and _attempt_core(t1_attempts[:1]) == _attempt_core(old_attempts),
            f"#37 C 结束时 T1.1 尝试历史异常：{t1_attempts!r}\n{snapshot()}",
        )
        _assert(
            t2_final.get("status") == "DONE"
            and t2_final.get("deps") == ["T1.1"]
            and [item.get("attempt_no") for item in _attempts(t2_final)] == [1]
            and [item.get("outcome") for item in _attempts(t2_final)] == ["PASS"],
            f"#37 C 下游 T2.1 未在重跑成功后解锁完成：{t2_final!r}\n{snapshot()}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#37 C harness 调用异常：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-01") == 1 and _probe_count(probe_log, "TC-02") == 1,
            f"#37 C 探针计数异常：{_probe_records(probe_log)!r}",
        )
        project = run_dir / "project"
        _assert(
            "GOOD-app-37-rerun-a2" in _git(project, "show", "HEAD:src/app.py")
            and "GOOD-lib-37-rerun" in _git(project, "show", "HEAD:src/lib.py"),
            "#37 C project/main 内容异常",
        )
        events = _events(run_dir)
        t1_merge = _require_event(events, "merge_completed", task_id="T1.1")
        _assert(
            t1_merge.get("human_accept") is False,
            f"#37 C 重跑成功合并不应标记 human_accept：{t1_merge!r}",
        )
        _assert(
            not _matching_events(events, "human_accept", task_id="T1.1"),
            "#37 C 重跑不应产生 human_accept 事件",
        )
        _require_event(events, "changelog_appended", task_id="T1.1", status="SUCCESS")
        _require_event(events, "run_completed")
        _require_ticket_events(events, "T1.1", 1, "FAIL_CONTRACT", "FAILED")
        _require_ticket_events(events, "T1.1", 2, "PASS", "DONE")
        _require_ticket_events(events, "T2.1", 1, "PASS", "DONE")
        entries = _changelog_entries(run_dir)
        _assert(
            [e.get("status") for e in entries if e.get("task_id") == "T1.1"] == ["SUCCESS"]
            and [e.get("status") for e in entries if e.get("task_id") == "T2.1"] == ["SUCCESS"],
            f"#37 C changelog 条目异常：{entries!r}",
        )
        _assert_worktree_gone(worktree, snapshot, "C")
        _assert_sealed(final_manifest, "C")
        _assert_consistency(run_dir, final_state)
        _assert_control_final(
            run_dir,
            [pause_name, rerun_name, resume_name],
            {rr_running: "TASK_RUNNING"},
            snapshot,
            "C",
        )
        _assert_stdout_run_id(running, run_dir)
        _assert_worktrees_clean(work, run_dir, "C")
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_reject(root: Path, base_url: str) -> None:
    work, fake_dir, probe_log, running, run_dir = _launch(
        root, "reject", base_url, "reject", "#37-REJECT", "se37-reject"
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    try:
        state = _wait_exhausted(run_dir, running, snapshot, "D")
        t1 = _task_map(state)["T1.1"]
        old_attempts = copy.deepcopy(_attempts(t1))
        old_core = _attempt_core(old_attempts)
        quarantine = run_dir / "quarantine" / "T1.1"
        _assert(
            quarantine.is_dir()
            and "bad-37-rej-3" in _safe_text(quarantine / "src" / "app.py")
            and t1.get("quarantine") == "quarantine/T1.1",
            f"#37 D 耗尽后隔离区异常：{t1!r}\n{snapshot()}",
        )
        project = run_dir / "project"
        head_before = _git(project, "rev-parse", "HEAD")
        tree_before = _git(project, "ls-tree", "-r", "--name-only", "HEAD")
        _assert("src/app.py" not in tree_before, "#37 D reject 前 main 不应含 src/app.py")
        reason = "human rejected 37: do not merge quarantine"
        reject_name = _new_name()
        reject_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "reject",
            "reason": reason,
        }
        _place_json(run_dir, reject_name, reject_payload)
        _wait_done(run_dir, reject_name, reject_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 60, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "FAILED"
            and tasks.get("T2.1", {}).get("status") == "BLOCKED",
            f"#37 D reject 后任务状态应为 FAILED/BLOCKED：{tasks!r}\n{snapshot()}",
        )
        _assert(
            final_state.get("running") == [] and final_state.get("status") == "failed",
            f"#37 D reject 后 run/running 异常：{final_state.get('status')!r} "
            f"{final_state.get('running')!r}",
        )
        _assert(
            not quarantine.exists(),
            f"#37 D reject 后隔离区应被丢弃：{quarantine}",
        )
        _assert(
            "quarantine" not in tasks["T1.1"]
            and not any(
                isinstance(item, dict) and item.get("task_id") == "T1.1"
                for item in final_state.get("quarantine") or []
            ),
            f"#37 D reject 后 state 隔离区记录未清理：{final_state.get('quarantine')!r} "
            f"{tasks['T1.1'].get('quarantine')!r}",
        )
        final_t1 = tasks["T1.1"]
        _assert(
            _attempt_core(_attempts(final_t1)) == old_core,
            f"#37 D reject 不应改写旧 attempts：{_attempts(final_t1)!r}",
        )
        t1_tickets = _coding_tickets(final_state, "T1.1")
        owning = _ticket_for(final_state, "T1.1", 3) or {}
        _assert(
            t1_tickets
            and owning.get("status") == "FAILED"
            and all(item.get("status") in {"DONE", "FAILED"} for item in t1_tickets)
            and not any(
                item.get("status") in {"RUNNING", "NEEDS_HUMAN"} for item in _tickets(final_state)
            ),
            f"#37 D reject 后票状态异常：{[i.get('id') + ':' + str(i.get('status')) for i in _tickets(final_state)]!r}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3]
            and _calls_for(fake_dir, "T2.1") == [],
            f"#37 D reject 不应派发 T2.1：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-01") == 3 and _probe_count(probe_log, "TC-02") == 0,
            f"#37 D reject 探针计数异常：{_probe_records(probe_log)!r}",
        )
        _assert(
            _git(project, "rev-parse", "HEAD") == head_before
            and "src/app.py" not in _git(project, "ls-tree", "-r", "--name-only", "HEAD"),
            "#37 D reject 不应产生合并/改变 project/main",
        )
        events = _events(run_dir)
        _require_event(
            events, "adjudication_received", task_id="T1.1", decision="reject", reason=reason
        )
        for attempt in (1, 2, 3):
            _require_ticket_events(events, "T1.1", attempt, "FAIL_GATE", "DONE")
        _require_event(events, "run_status_changed", to="failed")
        failed_event = _require_event(events, "run_failed")
        _assert(
            failed_event.get("phase") == "human_reject"
            and failed_event.get("reason") == reason
            and isinstance(failed_event.get("failed_at"), str)
            and bool(failed_event["failed_at"].strip()),
            f"#37 D run_failed 事件字段异常：{failed_event!r}",
        )
        _assert(
            not _matching_events(events, "human_accept"),
            f"#37 D reject 不应产生 human_accept 事件：{events[-8:]!r}",
        )
        _assert(
            not _matching_events(events, "merge_completed", task_id="T1.1")
            and not _matching_events(events, "changelog_appended", task_id="T1.1"),
            f"#37 D reject 不应产生合并/changelog 事件：{events[-8:]!r}",
        )
        _assert(
            not any(
                event.get("task_id") == "T2.1"
                and event.get("event") in {"ticket_dispatched", "outcome_derived"}
                for event in events
            ),
            "#37 D reject 后不应有 T2.1 派发/结果事件",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            not any(entry.get("task_id") in {"T1.1", "T2.1"} for entry in entries),
            f"#37 D reject 任务不应进入 changelog：{entries!r}",
        )
        _assert_sealed(final_manifest, "D")
        _assert_no_post_seal_writes(run_dir, final_state, events, "run_failed", "D")
        _assert_consistency(run_dir, final_state)
        _assert_control_final(run_dir, [reject_name], {}, snapshot, "D")
        _assert_stdout_run_id(running, run_dir)
        _assert_worktrees_clean(work, run_dir, "D")
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_retry(root: Path, base_url: str) -> None:
    work, fake_dir, probe_log, running, run_dir = _launch(
        root, "retry", base_url, "retry", "#37-RETRY", "se37-retry"
    )
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    try:
        state = _wait_exhausted(run_dir, running, snapshot, "E")
        t1 = _task_map(state)["T1.1"]
        old_attempts = copy.deepcopy(_attempts(t1))
        old_core = _attempt_core(old_attempts)
        old_ticket_ids = [item.get("id") for item in _coding_tickets(state, "T1.1")]
        quarantine = run_dir / "quarantine" / "T1.1"
        _assert(
            quarantine.is_dir() and len(old_attempts) == 3 and len(old_ticket_ids) == 3,
            f"#37 E 重试前历史异常：attempts={old_attempts!r} tickets={old_ticket_ids!r}",
        )
        project = run_dir / "project"
        _commit_on_main(
            project, "src/main_marker.txt", "marker-37-retry\n", "chore: advance main before retry"
        )
        reason = "human retry 37: fix app per review"
        retry_name = _new_name()
        retry_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "retry",
            "reason": reason,
            "ignored_field": "extra-37",
        }
        _place_json(run_dir, retry_name, retry_payload)
        _wait_done(run_dir, retry_name, retry_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        t1_final = tasks.get("T1.1") or {}
        t2_final = tasks.get("T2.1") or {}
        new_attempts = _attempts(t1_final)
        _assert(
            t1_final.get("status") == "DONE"
            and t2_final.get("status") == "DONE"
            and t1_final.get("attempt") == 1
            and len(new_attempts) == 4
            and [item.get("attempt_no") for item in new_attempts] == [1, 2, 3, 4]
            and [item.get("outcome") for item in new_attempts]
            == ["FAIL_GATE", "FAIL_GATE", "FAIL_GATE", "PASS"]
            and _attempt_core(new_attempts[:3]) == old_core,
            f"#37 E retry 后 T1.1 状态/尝试历史异常：{t1_final!r}\n{snapshot()}",
        )
        _assert(
            not quarantine.exists()
            and "quarantine" not in t1_final
            and not any(
                isinstance(item, dict) and item.get("task_id") == "T1.1"
                for item in final_state.get("quarantine") or []
            ),
            f"#37 E retry 后旧隔离区应被丢弃：{quarantine}\n{snapshot()}",
        )
        tickets_t1 = _coding_tickets(final_state, "T1.1")
        _assert(
            len(tickets_t1) == 4
            and sorted(ticket.get("attempt_no") for ticket in tickets_t1) == [1, 2, 3, 4]
            and len({ticket.get("id") for ticket in tickets_t1}) == 4
            and set(old_ticket_ids).issubset({ticket.get("id") for ticket in tickets_t1})
            and not any(
                ticket.get("status") in {"NEEDS_HUMAN", "RUNNING"} for ticket in tickets_t1
            ),
            f"#37 E retry 后 T1.1 票集合异常：{tickets_t1!r}\n{snapshot()}",
        )
        new_ticket = next((ticket for ticket in tickets_t1 if ticket.get("attempt_no") == 4), {})
        _assert(
            str(new_ticket.get("id", "")).startswith("T1.1-a4-"),
            f"#37 E 新票 attempt_no 应为 len(attempts)+1=4：{new_ticket!r}",
        )
        blobs = _prior_evidence_blobs(final_state, "T1.1", 4)
        _assert(
            blobs and any(reason in json.dumps(blob, ensure_ascii=False) for blob in blobs),
            f"#37 E 人工 retry reason 未注入新轮 prior_evidence（state）：{blobs!r}",
        )
        calls_t1 = _calls_for(fake_dir, "T1.1")
        _assert(
            [call.get("attempt") for call in calls_t1] == [1, 2, 3, 4]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#37 E retry 不应重跑旧尝试：{_fake_calls(fake_dir)!r}",
        )
        call4 = calls_t1[-1]
        _assert(
            call4.get("main_marker") is True,
            f"#37 E retry 新尝试未从当前 main 重开（未见 main_marker）：{call4!r}",
        )
        _assert(
            reason in json.dumps(call4.get("prior_evidence"), ensure_ascii=False),
            f"#37 E 人工 retry reason 未进入 harness 输入 prior_evidence：{call4!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-01") == 4 and _probe_count(probe_log, "TC-02") == 1,
            f"#37 E retry 探针计数异常：{_probe_records(probe_log)!r}",
        )
        _assert(
            "GOOD-app-37-retry-a4" in _git(project, "show", "HEAD:src/app.py")
            and "GOOD-lib-37-retry" in _git(project, "show", "HEAD:src/lib.py")
            and "marker-37-retry" in _git(project, "show", "HEAD:src/main_marker.txt"),
            "#37 E project/main 内容异常",
        )
        events = _events(run_dir)
        adj_event = _require_event(
            events, "adjudication_received", task_id="T1.1", decision="retry", reason=reason
        )
        merge_event = _require_event(events, "merge_completed", task_id="T1.1")
        _assert(
            merge_event.get("human_accept") is False,
            f"#37 E retry 成功合并不应标记 human_accept：{merge_event!r}",
        )
        _assert(
            not _matching_events(events, "human_accept", task_id="T1.1"),
            f"#37 E retry 不应产生 human_accept 事件：{events[-8:]!r}",
        )
        merge_sha = str(merge_event.get("commit") or "")
        _assert(
            bool(merge_sha) and _merge_parent_count(project, merge_sha) >= 2,
            f"#37 E T1.1 合并提交不是 --no-ff：{merge_sha}",
        )
        _require_event(events, "changelog_appended", task_id="T1.1", status="SUCCESS")
        dispatch4 = _require_event(events, "ticket_dispatched", task_id="T1.1", attempt=4)
        _assert(
            _event_index(events, adj_event) < _event_index(events, dispatch4),
            f"#37 E retry 裁决应先于 attempt 4 派发：{adj_event!r} {dispatch4!r}",
        )
        _require_event(events, "run_completed")
        _require_event(events, "retry_scheduled", task_id="T1.1")
        for attempt in (1, 2, 3):
            _require_ticket_events(events, "T1.1", attempt, "FAIL_GATE", "DONE")
        _require_ticket_events(events, "T1.1", 4, "PASS", "DONE")
        _require_ticket_events(events, "T2.1", 1, "PASS", "DONE")
        entries = _changelog_entries(run_dir)
        _assert(
            [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["SUCCESS"]
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T2.1"]
            == ["SUCCESS"],
            f"#37 E changelog 不应出现 HUMAN_ACCEPT：{entries!r}",
        )
        _assert_sealed(final_manifest, "E")
        _assert_consistency(run_dir, final_state)
        _assert_control_final(run_dir, [retry_name], {}, snapshot, "E")
        _assert_stdout_run_id(running, run_dir)
        _assert_worktrees_clean(work, run_dir, "E")
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _interrupt_ready(run_dir: Path, task_id: str, tracked: TrackedPids) -> dict[str, Any] | None:
    state = _safe_json(run_dir / "state.json")
    if not state or state.get("status") != "paused" or state.get("running"):
        return None
    task = _task_map(state).get(task_id) or {}
    attempts = _attempts(task)
    if task.get("attempt") != 1 or [item.get("outcome") for item in attempts] != [
        "FAIL_INTERRUPTED"
    ]:
        return None
    ticket = _ticket_for(state, task_id, 1)
    if ticket is None or ticket.get("status") != "INTERRUPTED":
        return None
    if not tracked.all_dead():
        return None
    return state


def _scenario_kill(root: Path, base_url: str) -> None:
    work, fake_dir, probe_log, running, run_dir = _launch(
        root, "kill", base_url, "kill", "#37-KILL", "se37-kill"
    )
    tracked = TrackedPids()
    snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
    try:
        pids_path = fake_dir / "pids-T1.1-a1.json"
        info = _wait_for(
            lambda: _safe_json(pids_path),
            30,
            f"#37 F 假 harness 未记录 T1.1-a1 父子孙 PID：{pids_path}",
            snapshot,
        )
        tracked.capture_tree(info, "F")
        for role, pid in info.items():
            _assert(
                pid not in {running.proc.pid, os.getpid(), os.getppid()},
                f"#37 F 假 harness {role} PID {pid} 与编排器/宿主冲突"
                f"（orchestrator={running.proc.pid}, self={os.getpid()}）",
            )
        pending_state = _wait_for(
            lambda: (
                state
                if (state := _safe_json(run_dir / "state.json")) is not None
                and _task_running(state, "T1.1", 1)
                and (_ticket_for(state, "T1.1", 1) or {}).get("worktree")
                else None
            ),
            15,
            "#37 F T1.1 尝试票未进入 RUNNING 或缺少 worktree",
            snapshot,
        )
        ticket = _ticket_for(pending_state, "T1.1", 1) or {}
        worktree = Path(str(ticket.get("worktree") or ""))
        _assert(worktree.is_dir(), f"#37 F 派发后 worktree 目录不存在：{worktree}")
        pause_name = _new_name()
        pause_payload = {"type": "pause", "kill_running": True}
        pause_at = time.monotonic()
        _place_json(run_dir, pause_name, pause_payload)
        state = _wait_for(
            lambda: _interrupt_ready(run_dir, "T1.1", tracked),
            TIMELY_S,
            "#37 F pause(kill_running:true) 未在运行中及时消费/终止父子孙进程树，"
            "或票未 INTERRUPTED/attempt 未 FAIL_INTERRUPTED/paused",
            snapshot,
        )
        elapsed = time.monotonic() - pause_at
        _assert(
            elapsed < TIMELY_S,
            f"#37 F kill_running 消费耗时 {elapsed:.1f}s，超过及时上限 {TIMELY_S}s",
        )
        _assert(
            running.proc.poll() is None,
            f"#37 F 中断后常驻 se run 进程不应退出\n{snapshot()}",
        )
        _assert(
            tracked.all_dead(),
            f"#37 F 仍有假 harness 进程存活：{tracked.alive_pids()}\n{snapshot()}",
        )
        _wait_done(run_dir, pause_name, pause_payload, snapshot, 10)
        _assert_worktree_gone(worktree, snapshot, "F")
        _assert(
            state.get("status") == "paused" and state.get("running") == [],
            f"#37 F 中断后应为 paused 且 state.running 为空：{state.get('status')!r} "
            f"{state.get('running')!r}\n{snapshot()}",
        )
        t1 = _task_map(state).get("T1.1") or {}
        _assert(
            t1.get("attempt") == 1
            and [item.get("outcome") for item in _attempts(t1)] == ["FAIL_INTERRUPTED"]
            and (t1.get("status") in {"READY", "TODO"}),
            f"#37 F 中断后 attempt/outcome/任务状态异常：{t1!r}\n{snapshot()}",
        )
        interrupted_ticket = _ticket_for(state, "T1.1", 1)
        _assert(
            interrupted_ticket is not None
            and interrupted_ticket.get("status") == "INTERRUPTED"
            and not interrupted_ticket.get("evidence"),
            f"#37 F T1.1 attempt 1 票应为 INTERRUPTED 且无 evidence：{interrupted_ticket!r}",
        )
        _assert(
            not (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
            f"#37 F 中断 paused 时 manifest 不应封存\n{snapshot()}",
        )
        events = _events(run_dir)
        interrupted_events = [
            event
            for event in events
            if event.get("event") in {"ticket_finished", "ticket_interrupted"}
            and event.get("task_id") == "T1.1"
            and event.get("attempt") == 1
            and event.get("status") == "INTERRUPTED"
        ]
        _assert(
            bool(interrupted_events),
            f"#37 F events 缺少 T1.1 attempt 1 的 INTERRUPTED 结束事件："
            f"{json.dumps([e.get('event') for e in events][-20:], ensure_ascii=False)}",
        )
        outcome_events = [
            event
            for event in events
            if event.get("event") == "outcome_derived"
            and event.get("task_id") == "T1.1"
            and event.get("attempt") == 1
            and event.get("outcome") == "FAIL_INTERRUPTED"
        ]
        _assert(
            bool(outcome_events),
            f"#37 F events 缺少 T1.1 attempt 1 的 outcome=FAIL_INTERRUPTED 事件："
            f"{json.dumps([e.get('event') for e in events][-20:], ensure_ascii=False)}",
        )
        _require_event(events, "run_status_changed", to="paused")
        _assert(
            _calls_for(fake_dir, "T2.1") == []
            and _probe_count(probe_log, "TC-01") == 0
            and _probe_count(probe_log, "TC-02") == 0,
            f"#37 F 中断尝试不应跑探针/派发 T2.1：probes={_probe_records(probe_log)!r} "
            f"calls={_fake_calls(fake_dir)!r}",
        )
        _assert(
            not (run_dir / "project" / "src" / "app.py").exists()
            and not any(entry.get("task_id") == "T1.1" for entry in _changelog_entries(run_dir)),
            "#37 F 中断尝试不应合并或写 changelog",
        )
        resume_name = _new_name()
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name, resume_payload, snapshot, 15)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        t1_final = tasks.get("T1.1") or {}
        t2_final = tasks.get("T2.1") or {}
        _assert(
            t1_final.get("status") == "DONE" and t2_final.get("status") == "DONE",
            f"#37 F resume 后任务未全部 DONE：{tasks!r}\n{snapshot()}",
        )
        final_attempts = _attempts(t1_final)
        _assert(
            [item.get("attempt_no") for item in final_attempts] == [1, 2]
            and [item.get("outcome") for item in final_attempts] == ["FAIL_INTERRUPTED", "PASS"]
            and t1_final.get("attempt") == 2,
            f"#37 F resume 后 T1.1 attempts 异常：{final_attempts!r} "
            f"attempt={t1_final.get('attempt')!r}\n{snapshot()}",
        )
        tickets_t1 = _coding_tickets(final_state, "T1.1")
        by_attempt = {item.get("attempt_no"): item for item in tickets_t1}
        _assert(
            len(tickets_t1) == 2
            and len({item.get("id") for item in tickets_t1}) == 2
            and by_attempt.get(1, {}).get("status") == "INTERRUPTED"
            and by_attempt.get(2, {}).get("status") == "DONE",
            f"#37 F resume 后 T1.1 票集合异常：{tickets_t1!r}\n{snapshot()}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#37 F harness 调用异常：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            _probe_count(probe_log, "TC-01") == 1 and _probe_count(probe_log, "TC-02") == 1,
            f"#37 F resume 后探针计数异常：{_probe_records(probe_log)!r}",
        )
        project = run_dir / "project"
        _assert(
            "GOOD-app-37-kill-a2" in _git(project, "show", "HEAD:src/app.py")
            and "GOOD-lib-37-kill" in _git(project, "show", "HEAD:src/lib.py"),
            "#37 F project/main 内容异常",
        )
        events = _events(run_dir)
        t1_merge = _require_event(events, "merge_completed", task_id="T1.1")
        _assert(
            t1_merge.get("human_accept") is False
            and _merge_parent_count(project, str(t1_merge.get("commit") or "")) >= 2,
            f"#37 F T1.1 正常合并不符合 --no-ff/human_accept=false：{t1_merge!r}",
        )
        _assert(
            not _matching_events(events, "human_accept", task_id="T1.1"),
            "#37 F kill_running 恢复不应产生 human_accept",
        )
        _require_event(events, "changelog_appended", task_id="T1.1", status="SUCCESS")
        _require_event(events, "run_completed")
        _require_ticket_events(events, "T1.1", 2, "PASS", "DONE")
        _require_ticket_events(events, "T2.1", 1, "PASS", "DONE")
        entries = _changelog_entries(run_dir)
        _assert(
            [e.get("status") for e in entries if e.get("task_id") == "T1.1"] == ["SUCCESS"]
            and [e.get("status") for e in entries if e.get("task_id") == "T2.1"] == ["SUCCESS"],
            f"#37 F changelog 条目异常：{entries!r}",
        )
        _assert_sealed(final_manifest, "F")
        _assert_consistency(run_dir, final_state)
        _assert_control_final(run_dir, [pause_name, resume_name], {}, snapshot, "F")
        _assert_stdout_run_id(running, run_dir)
        _assert_worktrees_clean(work, run_dir, "F")
    finally:
        tracked.cleanup()
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def main() -> int:
    _assert(UV is not None, "#37 找不到 uv，无法启动 se run")
    reviewer_prompt = ""
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        reviewer_prompt = prompt_path.read_text(encoding="utf-8-sig")
    provider = FakeProvider(reviewer_prompt)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    root = Path(tempfile.mkdtemp(prefix="se-verify-37-"))
    try:
        _scenario_accept(root, base_url)
        _scenario_pause(root, base_url)
        _scenario_rerun(root, base_url)
        _scenario_reject(root, base_url)
        _scenario_retry(root, base_url)
        _scenario_kill(root, base_url)
        print(
            f"OK #37 HITL integration "
            f"planning_requests={len(provider.planning_requests)} "
            f"review_requests={len(provider.review_requests)}"
        )
        return 0
    finally:
        server.shutdown()
        server.server_close()
        _force_rmtree(root)


if __name__ == "__main__":
    raise SystemExit(main())
