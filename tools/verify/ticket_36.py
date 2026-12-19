#!/usr/bin/env python3
"""#36 验收：运行中 pause + kill_running:true 杀进程树。

本脚本由不实现该票的一方编写（D-098），全程离线，只经公开 CLI
``uv run --project <worktree> se run``、控制文件与磁盘产物断言。

覆盖场景：
A. 编码票 T1.1 attempt 1 运行中，假 claude 启动父子孙三代长睡眠进程；写入
   ``pause kill_running:true`` 后必须在长睡眠结束前被及时消费并终止整棵进程树，
   票变 INTERRUPTED、尝试 outcome=FAIL_INTERRUPTED、attempt 仍计 1、state.running
   清空、worktree 删除、run paused/常驻存活/未封存、命令进 control/done/；
   resume 后剩余预算内重试 attempt 2 成功，下游 T2.1 完成并封存，退出码 0。
B. ``kill_running:false`` 保持 #33 语义：当前票正常 DONE（非 INTERRUPTED），
   下一票不派发、run paused；resume 后继续完成。
C. 无 RUNNING 票时 ``kill_running:true`` 等价普通 pause：命令进 done/，保持
   paused，无票被中断。
D. retry_limit=1 时中断耗尽预算：进入隔离区/NEEDS_HUMAN、不重试；resume 后
   仍停留在 needs_human、无新尝试、常驻存活未封存。
E. 异常非零退出无 pause -> FAIL_CONTRACT 而非 INTERRUPTED；完成边界到达的
   ``pause kill_running:true`` 不把已正常完成的票误判为 INTERRUPTED。
F. 公开 ``se.runtime.CliAgentExecutor`` 完成边界竞态：脚本化假 harness 正常退出 0
   并写合法结果，``on_poll`` 在确认进程退出后才返回 True；断言 outcome 仍为正常
   （非 interrupted / 非 FAIL_INTERRUPTED）且无孤儿后代进程。
G. 独立票 mid-run adjudicate reject：T1 耗尽 NEEDS_HUMAN、T2 编码票 RUNNING 且
   子进程树存活时投递 reject T1；断言命令在 T2 树停止后才进 done/、封存后无写入
   （state seq/事件数不变、manifest 时间不早于状态/命令）、T2 票不残留 RUNNING、
   T2 worktree 清理、run failed 封存 rc0、T2 无 merge/probe/changelog、T1 FAILED
   且下游 T3 BLOCKED。
"""

from __future__ import annotations

import inspect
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
SINGLE_TASK_MARKER = "single-task-36"
LIMIT1_MARKER = "single-limit1-36"
REJECT_MARKER = "reject-running-36"
DOWNSTREAM_MARKER = "paused-downstream-36"
TIMELY_S = 20.0
LONG_SLEEP_S = 120.0

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （复用规划文档契约与 artifact 推断风格）

PLANNING = ticket_15e.PLANNING
DOC_PLANNING = ticket_15e.DOC_PLANNING
ALL_PLANNING_ARTIFACTS = {entry[1] for entry in PLANNING}


def _probe_line(tc_id: str, rel_path: str) -> str:
    return (
        'probe_cmd: python -c "import os,pathlib,sys; '
        "p=pathlib.Path(os.environ['SE36_PROBE_LOG']); "
        "f=p.open('a',encoding='utf-8'); "
        f"f.write('{tc_id};'); f.close(); "
        f"sys.exit(0 if pathlib.Path('{rel_path}').is_file() else 1)\"\n"
    )


_PROBE_APP = _probe_line("TC-01", "src/app.py")
_PROBE_LIB = _probe_line("TC-02", "src/lib.py")
_PROBE_EXTRA = _probe_line("TC-03", "src/extra.py")
_TC_HEAD = "requirement: REQ-01\npreconditions: 临时目录\n"
_DEPLOY = 'deploy_cmd: python -c "import sys; sys.exit(0)"\n'

SINGLE_TEST = (
    "### TC-01\n\n" + _TC_HEAD + "input: se run\nexpected: completed\n" + _DEPLOY + _PROBE_APP
)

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

_META_REJECT_T1 = (
    "<!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; "
    "allowed-files: src/app.py; retry-limit: 1; scope: app -->"
)
_META_REJECT_T2 = (
    "<!-- id: T2.1; kind: coding; deps: -; design-section: 2; test-cases: TC-02; "
    "allowed-files: src/lib.py; retry-limit: 3; scope: lib -->"
)
_META_REJECT_T3 = (
    "<!-- id: T3.1; kind: coding; deps: T1.1; design-section: 3; test-cases: TC-03; "
    "allowed-files: src/extra.py; retry-limit: 3; scope: extra -->"
)
MULTI_REJECT_TEST = (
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
MULTI_REJECT_TASK = (
    "## Phase 1\n\n"
    f"- [ ] T1.1 创建 app {_META_REJECT_T1}\n"
    f"- [ ] T2.1 创建 lib {_META_REJECT_T2}\n"
    f"- [ ] T3.1 创建 extra {_META_REJECT_T3}\n"
)
_META_DOWNSTREAM_T1 = (
    "<!-- id: T1.1; kind: coding; deps: -; design-section: 1; test-cases: TC-01; "
    "allowed-files: src/app.py; retry-limit: 1; scope: app -->"
)
_META_DOWNSTREAM_T2 = (
    "<!-- id: T2.1; kind: coding; deps: T1.1; design-section: 2; test-cases: TC-02; "
    "allowed-files: src/lib.py; retry-limit: 3; scope: lib -->"
)
DOWNSTREAM_TASK = (
    "## Phase 1\n\n"
    f"- [ ] T1.1 创建 app {_META_DOWNSTREAM_T1}\n"
    f"- [ ] T2.1 创建 lib {_META_DOWNSTREAM_T2}\n"
)
SINGLE_LIMIT1_TASK = ticket_15e.BODIES["task.md"].replace("retry-limit: 3", "retry-limit: 1")

BOUNDARY_CLAUDE = r"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

fake = Path(__FAKE_DIR__)
package = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
result_path = Path(package["result_path"])
gc_file = fake / "grandchild.pid"
code = (
    "import os, pathlib, time; "
    f"pathlib.Path({str(gc_file)!r}).write_text(str(os.getpid())); time.sleep(60)"
)
subprocess.Popen([sys.executable, "-c", code])
(fake / "started").write_text(str(os.getpid()), encoding="utf-8")
deadline = time.time() + 15
while time.time() < deadline and not gc_file.is_file():
    time.sleep(0.01)
if not gc_file.is_file():
    raise SystemExit(4)
deadline = time.time() + 15
while time.time() < deadline and not (fake / "exit-now").exists():
    time.sleep(0.01)
if not (fake / "exit-now").exists():
    raise SystemExit(5)
envelope = {
    "files_modified": [],
    "evidence": [{"type": "log", "ref": "boundary", "summary": "normal exit"}],
    "payload": {},
    "self_report": "36 boundary",
}
result_path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
raise SystemExit(0)
"""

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
scenario = os.environ.get("SE36_SCENARIO", "")
fake_dir = Path(os.environ["SE36_FAKE_DIR"])
fake_dir.mkdir(parents=True, exist_ok=True)
with (fake_dir / "calls.ndjson").open("a", encoding="utf-8") as handle:
    handle.write(
        json.dumps(
            {
                "task_id": task_id,
                "attempt": attempt,
                "ticket_id": ticket_id,
                "pid": os.getpid(),
            },
            ensure_ascii=False,
        )
        + "\n"
    )


def _started(name):
    (fake_dir / f"started-{name}").write_text(str(os.getpid()), encoding="utf-8")


def wait_release(name):
    _started(name)
    deadline = time.time() + float(os.environ.get("SE36_WAIT_S", "90"))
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
        "self_report": f"36 fake CLI {ticket_id}",
    }
    Path(package["result_path"]).write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


def launch_tree(name, child_sleep_s):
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


def spawn_tree(name, sleep_s, child_sleep_s=None):
    launch_tree(name, sleep_s if child_sleep_s is None else child_sleep_s)
    end = time.time() + sleep_s
    while time.time() < end:
        time.sleep(0.05)
    raise SystemExit(9)


sleep_s = float(os.environ.get("SE36_SLEEP_S", "120"))
if scenario == "A":
    if task_id == "T1.1" and attempt == 1:
        spawn_tree("T1.1-a1", sleep_s)
    elif task_id == "T1.1" and attempt == 2:
        write_success("src/app.py", "app-36-a")
    elif task_id == "T2.1" and attempt == 1:
        write_success("src/lib.py", "lib-36-a")
    else:
        raise SystemExit(2)
elif scenario == "B":
    if task_id == "T1.1" and attempt == 1:
        wait_release("T1.1-a1")
        write_success("src/app.py", "app-36-b")
    elif task_id == "T2.1" and attempt == 1:
        write_success("src/lib.py", "lib-36-b")
    else:
        raise SystemExit(2)
elif scenario == "D":
    if task_id == "T1.1" and attempt == 1:
        spawn_tree("T1.1-a1", sleep_s)
    else:
        raise SystemExit(2)
elif scenario == "E1":
    if task_id == "T1.1" and attempt == 1:
        time.sleep(0.05)
        raise SystemExit(1)
    elif task_id == "T1.1" and attempt == 2:
        write_success("src/app.py", "app-36-e1")
    else:
        raise SystemExit(2)
elif scenario == "E2":
    if task_id == "T1.1" and attempt == 1:
        wait_release("T1.1-a1")
        write_success("src/app.py", "app-36-e2")
    elif task_id == "T2.1" and attempt == 1:
        wait_release("T2.1-a1")
        write_success("src/lib.py", "lib-36-e2")
    else:
        raise SystemExit(2)
elif scenario == "G":
    if task_id == "T1.1" and attempt == 1:
        time.sleep(0.05)
        raise SystemExit(1)
    elif task_id == "T2.1" and attempt == 1:
        # parent stops after 2.5s (nonzero) while child/grandchild keep sleeping:
        # executor must stop the whole tree, and reject must only be consumed
        # (and done/sealed) after that stop, before any probe/merge/changelog.
        spawn_tree("T2.1-a1", 2.5, sleep_s)
    else:
        raise SystemExit(2)
elif scenario == "H":
    if task_id == "T1.1" and attempt == 1:
        # leader writes result and exits 0 while descendants keep sleeping:
        # normal-exit cleanup must drain the whole tree before completion/seal.
        launch_tree("T1.1-a1", sleep_s)
        (fake_dir / "tree-ready-T1.1-a1").write_text("ready", encoding="utf-8")
        deadline = time.time() + float(os.environ.get("SE36_WAIT_S", "90"))
        while time.time() < deadline and not (
            fake_dir / "release-H-T1.1-a1"
        ).exists():
            time.sleep(0.02)
        if not (fake_dir / "release-H-T1.1-a1").exists():
            raise SystemExit(6)
        write_success("src/app.py", "app-36-h")
        raise SystemExit(0)
    else:
        raise SystemExit(2)
elif scenario == "J":
    if task_id == "T1.1" and attempt == 1:
        spawn_tree("T1.1-a1", sleep_s)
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
                    "item": "36-kill-running",
                    "status": "PASSED",
                    "evidence": "offline fake provider",
                }
            ],
        },
        ensure_ascii=False,
    )


def _body_for(artifact: str, single: bool, limit_one: bool, reject: bool, downstream: bool) -> str:
    if artifact == "test.md":
        if reject:
            return MULTI_REJECT_TEST
        if downstream:
            return MULTI_TEST
        return SINGLE_TEST if single else MULTI_TEST
    if artifact == "task.md":
        if reject:
            return MULTI_REJECT_TASK
        if downstream:
            return DOWNSTREAM_TASK
        if limit_one:
            return SINGLE_LIMIT1_TASK
        if single:
            return ticket_15e.BODIES["task.md"]
        return MULTI_TASK
    return ticket_15e.BODIES[artifact]


def _document(
    artifact: str,
    doc_id: str,
    role: str,
    deps: list[str],
    single: bool,
    limit_one: bool,
    reject: bool,
    downstream: bool,
) -> str:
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
        f"<!-- offline-fake-36: {artifact} -->\n\n"
        f"{_body_for(artifact, single, limit_one, reject, downstream)}"
    )


class FakeProvider:
    """OpenAI-compatible offline server: scenario docs, review PASSED."""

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
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "36 kill running"
                ),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            return json.dumps(ticket_15e.review_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            return json.dumps(ticket_15e.author_payload(system, user), ensure_ascii=False)
        single = SINGLE_TASK_MARKER in combined or LIMIT1_MARKER in combined
        limit_one = LIMIT1_MARKER in combined
        reject = REJECT_MARKER in combined
        downstream = DOWNSTREAM_MARKER in combined
        if ticket_15e._is_discussion_request(system, user):
            with self._lock:
                record["artifact"] = "discussion.md"
                record["single"] = single
                self.planning_requests.append(record)
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        with self._lock:
            index = self._index
            self._index += 1
            artifact = _infer_artifact(combined, index)
            record["artifact"] = artifact
            record["single"] = single
            self.planning_requests.append(record)
        entry = next(item for item in PLANNING if item[1] == artifact)
        content = _document(
            artifact,
            entry[2],
            entry[3],
            list(entry[4]),
            single,
            limit_one,
            reject,
            downstream,
        )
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
                "id": "chatcmpl-36",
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


def _probe_text(fake_dir: Path) -> str:
    return _safe_text(fake_dir / "probe.log")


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


def _mtime_ns(path: Path) -> int:
    try:
        return int(path.stat().st_mtime_ns)
    except OSError:
        return 0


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
    """Identity-safe registry of PIDs spawned by the fake harness in one work dir."""

    def __init__(self) -> None:
        self._procs: dict[int, float] = {}

    def capture_tree(self, info: dict[str, Any], label: str) -> None:
        for role in ("parent", "child", "grandchild"):
            pid = info.get(role)
            _assert(
                isinstance(pid, int) and not isinstance(pid, bool) and pid > 0,
                f"#36 {label} 假 harness 记录的 {role} PID 非法：{pid!r}",
            )
            ct = _create_time(pid)
            _assert(
                ct is not None,
                f"#36 {label} 写入 pause 前记录的 {role} PID {pid} 已不存在（进程树未存活）",
            )
            self._procs[pid] = ct

    def capture_pid(self, pid: int, label: str) -> None:
        ct = _create_time(pid)
        _assert(ct is not None, f"#36 {label} 记录 PID {pid} 已不存在")
        self._procs[pid] = ct

    def add(self, pid: int, create_time: float) -> None:
        self._procs[pid] = create_time

    def create_time_of(self, pid: int) -> float:
        return self._procs[pid]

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
            except psutil.Error:
                continue
            try:
                children = root.children(recursive=True)
            except psutil.Error:
                children = []
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.Error:
                    pass
            try:
                root.kill()
            except psutil.Error:
                pass


def _kill_work_processes(work: Path) -> None:
    """Kill any fake-harness process whose command line contains this work dir."""
    marker = str(work.resolve()).casefold()
    try:
        own = psutil.Process(os.getpid())
    except psutil.Error:
        own = None
    protected = {os.getpid(), os.getppid()}
    if own is not None:
        try:
            protected.update(pid for pid in [own.pid, *[p.pid for p in own.parents()]])
        except psutil.Error:
            pass
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            pid = int(proc.info["pid"])
            if pid in protected:
                continue
            cmdline = " ".join(str(part) for part in (proc.info["cmdline"] or []))
            if marker in cmdline.casefold():
                proc.kill()
        except (psutil.Error, TypeError, ValueError):
            continue


def _cleanup_work_only(work: Path, tracked: TrackedPids | None) -> None:
    if tracked is not None:
        tracked.cleanup()
    _kill_work_processes(work)
    time.sleep(0.2)
    _kill_work_processes(work)
    if tracked is not None:
        tracked.cleanup()


def _cleanup_scenario(work: Path, running: Running, tracked: TrackedPids | None) -> None:
    if tracked is not None:
        tracked.cleanup()
    _kill_work_processes(work)
    if running.proc.poll() is None:
        _kill_process_tree(running.proc)
    time.sleep(0.2)
    _kill_work_processes(work)
    if tracked is not None:
        tracked.cleanup()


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
                    "attempts": [a.get("outcome") for a in item.get("attempts") or []],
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
            for line in _safe_text(events_path).splitlines()[-12:]:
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


def _place_control(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: dict[str, Any]) -> None:
    _place_control(run_dir, name, json.dumps(payload, ensure_ascii=False))


def _new_command() -> str:
    return f"{uuid.uuid4()}.json"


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


def _ticket_for(
    state: dict[str, Any] | None, task_id: str, attempt_no: int
) -> dict[str, Any] | None:
    for item in _tickets(state):
        if item.get("task_id") == task_id and item.get("attempt_no") == attempt_no:
            return item
    return None


def _attempts_outcomes(task: dict[str, Any] | None) -> list[Any]:
    if not task:
        return []
    return [item.get("outcome") for item in task.get("attempts") or [] if isinstance(item, dict)]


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


def _events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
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


def _assert_interrupt_events(
    events: list[dict[str, Any]], task_id: str, attempt: int, label: str
) -> None:
    finished = [
        item
        for item in events
        if item.get("event") in {"ticket_finished", "ticket_interrupted"}
        and item.get("task_id") == task_id
        and item.get("attempt") == attempt
        and item.get("status") == "INTERRUPTED"
    ]
    _assert(
        bool(finished),
        f"#36 {label} events 缺少 {task_id} attempt {attempt} 的 INTERRUPTED 结束事件："
        f"{json.dumps([e.get('event') for e in events][-20:], ensure_ascii=False)}",
    )
    outcomes = [
        item
        for item in events
        if item.get("task_id") == task_id
        and item.get("attempt") == attempt
        and item.get("outcome") == "FAIL_INTERRUPTED"
    ]
    _assert(
        bool(outcomes),
        f"#36 {label} events 缺少 {task_id} attempt {attempt} 的 outcome=FAIL_INTERRUPTED 事件："
        f"{json.dumps([e.get('event') for e in events][-20:], ensure_ascii=False)}",
    )
    bad = [
        item
        for item in events
        if item.get("event") == "ticket_finished"
        and item.get("task_id") == task_id
        and item.get("attempt") == attempt
        and item.get("status") in {"DONE", "FAILED", "FAILED_DRIFT"}
    ]
    _assert(not bad, f"#36 {label} 中断票 {task_id} attempt {attempt} 出现正常结束事件：{bad!r}")


def _assert_no_interrupt_events(
    events: list[dict[str, Any]], label: str, task_id: str | None = None, attempt: int | None = None
) -> None:
    bad: list[dict[str, Any]] = []
    for item in events:
        if task_id is not None and item.get("task_id") != task_id:
            continue
        if attempt is not None and item.get("attempt") != attempt:
            continue
        if item.get("outcome") == "FAIL_INTERRUPTED" or item.get("status") == "INTERRUPTED":
            bad.append(item)
    _assert(
        not bad,
        f"#36 {label} 出现不应有的中断状态/事件：{json.dumps(bad[:5], ensure_ascii=False)}",
    )


def _find_run_dirs(work: Path) -> list[Path]:
    runs = work / "runs"
    if not runs.is_dir():
        return []
    return [
        item for item in sorted(runs.iterdir()) if item.is_dir() and (item / "state.json").is_file()
    ]


def _wait_run_dir(work: Path, running: Running) -> Path:
    return _wait_for(
        lambda: (_find_run_dirs(work) or [None])[0],
        30,
        "#36 未找到 run 目录",
        lambda: _snapshot(None, running),
    )


def _load_tree_pids(
    fake_dir: Path, name: str, running: Running, run_dir: Path, tracked: TrackedPids
) -> dict[str, Any]:
    pids_path = fake_dir / f"pids-{name}.json"
    snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
    info = _wait_for(
        lambda: _safe_json(pids_path),
        20,
        f"#36 假 harness 未记录 {name} 的父子孙 PID 文件：{pids_path}",
        snapshot,
    )
    _assert(
        isinstance(info, dict),
        f"#36 {name} PID 记录不是 JSON 对象：{info!r}",
    )
    return info


def _check_interrupt_state(
    run_dir: Path,
    task_id: str,
    allowed_run_statuses: set[str],
    allowed_ticket_statuses: set[str],
    tracked: TrackedPids,
) -> dict[str, Any] | None:
    state = _safe_json(run_dir / "state.json")
    if not state or state.get("status") not in allowed_run_statuses:
        return None
    if state.get("running"):
        return None
    task = _task_map(state).get(task_id)
    if not task or task.get("attempt") != 1:
        return None
    attempts = [item for item in task.get("attempts") or [] if isinstance(item, dict)]
    if len(attempts) != 1 or attempts[0].get("outcome") != "FAIL_INTERRUPTED":
        return None
    ticket = _ticket_for(state, task_id, 1)
    if ticket is None or ticket.get("status") not in allowed_ticket_statuses:
        return None
    if not tracked.all_dead():
        return None
    return state


def _wait_completed(
    running: Running,
    run_dir: Path,
    timeout: float,
    label: str,
    *,
    expected_status: str = "completed",
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while True:
        state = _safe_json(run_dir / "state.json") or {}
        manifest = _safe_json(run_dir / "manifest.json") or {}
        if (
            state.get("status") in {"completed", "failed"}
            and state.get("status") == expected_status
            and manifest.get("sealed_at")
        ):
            break
        if running.proc.poll() is not None:
            state = _safe_json(run_dir / "state.json") or {}
            manifest = _safe_json(run_dir / "manifest.json") or {}
            _assert(
                state.get("status") == expected_status and bool(manifest.get("sealed_at")),
                f"#36 {label} se run 提前退出 rc={running.proc.poll()} 且未 "
                f"{expected_status}/sealed\n{_snapshot(run_dir, running)}",
            )
            break
        _assert(
            time.monotonic() < deadline,
            f"#36 {label} 未在期限内进入 {expected_status} 并封存\n{_snapshot(run_dir, running)}",
        )
        time.sleep(0.05)
    rc = running.proc.wait(timeout=15)
    state = _safe_json(run_dir / "state.json") or {}
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(rc == 0, f"#36 {label} se run 退出码 {rc}，期望 0\n{running.tail()}")
    _assert(
        state.get("status") == expected_status,
        f"#36 {label} run status={state.get('status')!r}，期望 {expected_status!r}\n"
        f"{_snapshot(run_dir, running)}",
    )
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#36 {label} manifest.sealed_at 为空：{manifest!r}",
    )
    return state, manifest


def _prepare_work(root: Path, name: str, base_url: str) -> tuple[Path, Path]:
    work = root / name
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    (work / "fake_sleeper.py").write_text(FAKE_SLEEPER, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    return work, fake_dir


def _start_cli(work: Path, idea: str, fake_dir: Path, scenario: str, label: str) -> Running:
    env = _clean_env(
        {
            "SE36_FAKE_DIR": str(fake_dir),
            "SE36_SCENARIO": scenario,
            "SE36_SLEEP_S": str(LONG_SLEEP_S),
            "SE36_WAIT_S": "90",
            "SE36_PROBE_LOG": str(fake_dir / "probe.log"),
        }
    )
    return _start(
        ["uv", "run", "--project", str(REPO), "se", "run", "--idea", idea],
        work,
        env,
        label,
    )


def _assert_worktree_gone(run_dir: Path, worktree: Path, running: Running, label: str) -> None:
    _wait_for(
        lambda: not worktree.exists(),
        10,
        f"#36 {label} 被中断票 worktree 未清理/删除：{worktree}",
        lambda: _snapshot(run_dir, running),
    )


def _scenario_a(root: Path, base_url: str, provider: FakeProvider) -> None:
    idea = "36 multi-task-36 A kill running"
    work, fake_dir = _prepare_work(root, "a", base_url)
    running = _start_cli(work, idea, fake_dir, "A", "se36-a")
    tracked = TrackedPids()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        info = _load_tree_pids(fake_dir, "T1.1-a1", running, run_dir, tracked)
        tracked.capture_tree(info, "A")
        for role, pid in info.items():
            _assert(
                pid not in {running.proc.pid, os.getpid(), os.getppid()},
                f"#36 A 假 harness 的 {role} PID {pid} 与编排器/宿主进程冲突（"
                f"orchestrator={running.proc.pid}, self={os.getpid()}）",
            )
        pending_state = _wait_for(
            lambda: (
                state
                if (state := _safe_json(run_dir / "state.json")) is not None
                and (ticket := _ticket_for(state, "T1.1", 1)) is not None
                and ticket.get("status") == "RUNNING"
                and ticket.get("worktree")
                else None
            ),
            10,
            "#36 A T1.1 尝试票未进入 RUNNING 或缺少 worktree",
            snapshot,
        )
        ticket = _ticket_for(pending_state, "T1.1", 1)
        assert ticket is not None
        worktree = Path(str(ticket["worktree"]))
        _assert(worktree.is_dir(), f"#36 A 派发后 worktree 目录不存在：{worktree}")
        review_before = len(provider.review_requests)

        pause_name = _new_command()
        pause_at = time.monotonic()
        _place_json(run_dir, pause_name, {"type": "pause", "kill_running": True})
        state = _wait_for(
            lambda: _check_interrupt_state(run_dir, "T1.1", {"paused"}, {"INTERRUPTED"}, tracked),
            TIMELY_S,
            "#36 A pause(kill_running:true) 未在运行中及时消费/中断 T1.1，"
            "或子进程树（父/子/孙）未终止、票未 INTERRUPTED/attempt 未 FAIL_INTERRUPTED",
            snapshot,
        )
        elapsed = time.monotonic() - pause_at
        _assert(
            elapsed < TIMELY_S,
            f"#36 A 控制命令在运行中消费耗时 {elapsed:.1f}s，超过及时上限 {TIMELY_S}s",
        )
        _assert(
            running.proc.poll() is None,
            f"#36 A 中断后常驻 se run 进程不应退出\n{snapshot()}",
        )
        _assert(
            tracked.all_dead(),
            f"#36 A 仍有假 harness 进程存活：{tracked.alive_pids()}\n{snapshot()}",
        )
        _wait_for(
            lambda: (
                (run_dir / "control" / "done" / pause_name).is_file()
                and not (run_dir / "control" / pause_name).exists()
            ),
            10,
            f"#36 A pause 命令未移入 control/done/：{pause_name}",
            snapshot,
        )
        _assert_worktree_gone(run_dir, worktree, running, "A")
        _assert(
            state.get("status") == "paused",
            f"#36 A run 状态应为 paused，实际 {state.get('status')!r}\n{snapshot()}",
        )
        _assert(
            state.get("running") == [],
            f"#36 A 中断后 state.running 未清空：{state.get('running')!r}\n{snapshot()}",
        )
        task = _task_map(state).get("T1.1") or {}
        _assert(
            task.get("attempt") == 1,
            f"#36 A 中断后 attempt 应保持 1（不回退），实际 {task.get('attempt')!r}",
        )
        _assert(
            _attempts_outcomes(task) == ["FAIL_INTERRUPTED"],
            f"#36 A T1.1 attempts 异常：{task.get('attempts')!r}",
        )
        ticket = _ticket_for(state, "T1.1", 1)
        _assert(
            ticket is not None and ticket.get("status") == "INTERRUPTED",
            f"#36 A T1.1 attempt 1 票状态应为 INTERRUPTED：{ticket!r}",
        )
        _assert(
            task.get("status") in {"READY", "TODO"},
            f"#36 A 中断后未耗尽预算的 T1.1 应可重新入队（READY/TODO），"
            f"实际 {task.get('status')!r}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not manifest.get("sealed_at"),
            f"#36 A paused 时 manifest 不应封存：{manifest!r}",
        )
        events = _events(run_dir)
        _assert_interrupt_events(events, "T1.1", 1, "A")
        _assert(
            any(
                item.get("event") == "run_status_changed" and item.get("to") == "paused"
                for item in events
            ),
            f"#36 A 缺少 run_status_changed -> paused 事件：{snapshot()}",
        )
        _assert(
            [c for c in _fake_calls(fake_dir) if c.get("task_id") == "T2.1"] == [],
            f"#36 A 中断时不应派发 T2.1：{_fake_calls(fake_dir)!r}",
        )
        _assert(running.proc.poll() is None, f"#36 A 中断后进程不应退出\n{snapshot()}")
        # 被中断尝试不得跑探针 / 审查 / 合并 / changelog；相关副作用必须为零。
        probe_before_resume = _probe_text(fake_dir)
        _assert(
            "TC-01;" not in probe_before_resume and "TC-02;" not in probe_before_resume,
            f"#36 A 被中断尝试不应运行探针（完成前出现 probe 标记）：{probe_before_resume!r}",
        )
        _assert(
            len(provider.review_requests) == review_before,
            f"#36 A 被中断尝试不应调用 reviewer：中断前 {review_before}，"
            f"中断后 {len(provider.review_requests)}",
        )
        _assert(
            not _changelog_entries(run_dir),
            f"#36 A 被中断尝试不应写 changelog：{_changelog_entries(run_dir)!r}",
        )
        review_artifact = run_dir / "artifacts" / "review" / "T1.1.md"
        _assert(
            not review_artifact.exists(),
            f"#36 A 被中断尝试不应生成 review 产物：{review_artifact}",
        )
        _assert(
            not (run_dir / "project" / "src" / "app.py").exists(),
            "#36 A 被中断尝试不应合并到 project main：src/app.py 已存在",
        )
        assert ticket is not None
        _assert(
            not ticket.get("evidence"),
            f"#36 A 被中断票 evidence 应为空（未跑探针）：{ticket.get('evidence')!r}",
        )
        attempts_list = [item for item in task.get("attempts") or [] if isinstance(item, dict)]
        _assert(
            len(attempts_list) == 1
            and attempts_list[0].get("ticket_ids") == [ticket.get("id")]
            and not attempts_list[0].get("quarantine"),
            f"#36 A 被中断尝试记录不应含 review/合并票或隔离区：{attempts_list!r}",
        )
        side_events = [
            item
            for item in events
            if item.get("task_id") == "T1.1"
            and item.get("attempt") == 1
            and (
                item.get("event") in {"merge_completed", "changelog_appended"}
                or item.get("event") == "ticket_dispatched"
                and item.get("role") == "reviewer"
                or item.get("outcome") in {"PASS", "FAIL_GATE", "FAIL_REVIEW"}
                or item.get("status") in {"DONE", "FAILED", "FAILED_DRIFT"}
            )
        ]
        _assert(
            not side_events,
            f"#36 A 被中断尝试出现探针/审查/合并/changelog 事件：{side_events!r}",
        )
        _assert(
            not [
                item
                for item in events
                if item.get("event") in {"merge_completed", "changelog_appended"}
            ],
            f"#36 A 中断前不应有任何 merge/changelog 事件：{events[-10:]!r}",
        )

        resume_name = _new_command()
        _place_json(run_dir, resume_name, {"type": "resume"})
        final_state, final_manifest = _wait_completed(running, run_dir, 90, "A resume 后")
        tasks = _task_map(final_state)
        t1 = tasks.get("T1.1") or {}
        t2 = tasks.get("T2.1") or {}
        _assert(
            t1.get("status") == "DONE"
            and t1.get("attempt") == 2
            and _attempts_outcomes(t1) == ["FAIL_INTERRUPTED", "PASS"],
            f"#36 A resume 后 T1.1 应为 attempt=2、outcomes=[FAIL_INTERRUPTED, PASS]，"
            f"实际 attempt={t1.get('attempt')!r} outcomes={_attempts_outcomes(t1)!r}",
        )
        _assert(
            _ticket_for(final_state, "T1.1", 1) is not None
            and (_ticket_for(final_state, "T1.1", 1) or {}).get("status") == "INTERRUPTED",
            f"#36 A resume 后旧票 a1 应保留 INTERRUPTED：{_ticket_for(final_state, 'T1.1', 1)!r}",
        )
        a2 = _ticket_for(final_state, "T1.1", 2)
        _assert(
            a2 is not None and a2.get("status") == "DONE",
            f"#36 A resume 后 T1.1 attempt 2 票应 DONE：{a2!r}",
        )
        _assert(
            t2.get("status") == "DONE"
            and t2.get("attempt") == 1
            and _attempts_outcomes(t2) == ["PASS"],
            f"#36 A 下游 T2.1 未 DONE/PASS：{t2!r}",
        )
        _assert(
            final_state.get("running") == []
            and all(item.get("status") != "RUNNING" for item in _tickets(final_state)),
            f"#36 A 完成后仍有 RUNNING 票/state.running 非空\n{snapshot()}",
        )
        control = run_dir / "control"
        for name in (pause_name, resume_name):
            _assert(
                (control / "done" / name).is_file(),
                f"#36 A 命令未在 done/：{name}\n{snapshot()}",
            )
        _assert(
            not list(control.glob("*.json")),
            f"#36 A control/ 仍滞留命令：{sorted(p.name for p in control.glob('*.json'))!r}",
        )
        calls = _fake_calls(fake_dir)
        call_keys = sorted((str(c.get("task_id")), int(c.get("attempt") or 0)) for c in calls)
        _assert(
            call_keys == [("T1.1", 1), ("T1.1", 2), ("T2.1", 1)],
            f"#36 A 假 harness 调用序列异常（不应多试）：{call_keys!r}",
        )
        probe_final = _probe_text(fake_dir)
        _assert(
            probe_final.count("TC-01;") == 1,
            f"#36 A 探针 TC-01 应只在 resume 后 attempt 2 运行一次，实际 {probe_final!r}",
        )
        _assert(
            probe_final.count("TC-02;") == 1,
            f"#36 A 探针 TC-02 应只在下游 T2.1 运行一次，实际 {probe_final!r}",
        )
        _assert(
            len(provider.review_requests) >= review_before + 2,
            f"#36 A resume 后应产生 attempt 2 与下游审查请求："
            f"before={review_before} after={len(provider.review_requests)}",
        )
        _assert(
            (run_dir / "artifacts" / "review" / "T1.1.md").is_file(),
            "#36 A resume 后正常尝试应生成 review 产物",
        )
        entries = _changelog_entries(run_dir)
        t1_entries = [item for item in entries if item.get("task_id") == "T1.1"]
        _assert(
            len(t1_entries) == 1 and t1_entries[0].get("attempt") == 2,
            f"#36 A changelog 只应有 T1.1 attempt 2 条目：{t1_entries!r}",
        )
        final_events = _events(run_dir)
        _assert(
            not [
                item
                for item in final_events
                if item.get("task_id") == "T1.1"
                and item.get("attempt") == 1
                and (
                    item.get("event") in {"merge_completed", "changelog_appended"}
                    or item.get("event") == "ticket_dispatched"
                    and item.get("role") == "reviewer"
                    or item.get("outcome") == "PASS"
                )
            ],
            "#36 A 完成后仍发现 T1.1 attempt 1 的 merge/changelog/review/PASS 事件",
        )
        lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
        _assert(
            bool(lines) and lines[-1] == run_dir.name,
            f"#36 A se run 末行未打印 run-id={run_dir.name!r}：{lines[-3:]!r}",
        )
        print(f"OK #36 A interrupted_then_resumed elapsed={elapsed:.2f}s run={run_dir.name}")
    finally:
        _cleanup_scenario(work, running, tracked)


def _scenario_bc(root: Path, base_url: str) -> None:
    idea = "36 multi-task-36 B C graceful idle"
    work, fake_dir = _prepare_work(root, "bc", base_url)
    running = _start_cli(work, idea, fake_dir, "B", "se36-bc")
    tracked = TrackedPids()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        _wait_for(
            lambda: (fake_dir / "started-T1.1-a1").is_file(),
            20,
            "#36 B 假 harness 未启动 T1.1 attempt 1",
            snapshot,
        )
        pause_false = _new_command()
        _place_json(run_dir, pause_false, {"type": "pause", "kill_running": False})
        (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
        paused_state = _wait_for(
            lambda: (
                state
                if (state := _safe_json(run_dir / "state.json")) is not None
                and state.get("status") == "paused"
                and (_task_map(state).get("T1.1") or {}).get("status") == "DONE"
                else None
            ),
            30,
            "#36 B kill_running:false 时 T1.1 未正常完成并进入 paused",
            snapshot,
        )
        t1 = _task_map(paused_state).get("T1.1") or {}
        t2 = _task_map(paused_state).get("T2.1") or {}
        a1 = _ticket_for(paused_state, "T1.1", 1)
        _assert(
            a1 is not None and a1.get("status") == "DONE",
            f"#36 B kill_running:false 不得把正常完成的票标成其他状态：{a1!r}",
        )
        _assert(
            t1.get("attempt") == 1 and _attempts_outcomes(t1) == ["PASS"],
            f"#36 B T1.1 尝试异常：{t1!r}",
        )
        _assert(
            t2.get("attempt") == 0
            and t2.get("status") not in {"RUNNING", "DONE"}
            and [c for c in _fake_calls(fake_dir) if c.get("task_id") == "T2.1"] == [],
            f"#36 B pause(kill_running:false) 后不应派发 T2.1：{t2!r}\n{snapshot()}",
        )
        _assert(
            paused_state.get("running") == [],
            f"#36 B paused 后 state.running 未清空：{paused_state.get('running')!r}",
        )
        _wait_for(
            lambda: (run_dir / "control" / "done" / pause_false).is_file(),
            10,
            f"#36 B pause 命令未移入 done/：{pause_false}",
            snapshot,
        )
        _assert(
            running.proc.poll() is None,
            f"#36 B paused 时进程不应退出\n{snapshot()}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not manifest.get("sealed_at"),
            f"#36 B paused 时不应封存：{manifest!r}",
        )
        events = _events(run_dir)
        _assert_no_interrupt_events(events, "B")
        _assert(
            _ticket_for(paused_state, "T1.1", 1) is not None
            and (_ticket_for(paused_state, "T1.1", 1) or {}).get("status") != "INTERRUPTED",
            "#36 B T1.1 票不应 INTERRUPTED",
        )

        # --- C: 当前无 RUNNING 票时 pause(kill_running:true) 等价普通 pause。 ---
        idle_pause = _new_command()
        _place_json(run_dir, idle_pause, {"type": "pause", "kill_running": True})
        _wait_for(
            lambda: (
                (run_dir / "control" / "done" / idle_pause).is_file()
                and not (run_dir / "control" / idle_pause).exists()
            ),
            10,
            f"#36 C 空闲 pause(kill_running:true) 未移入 done/：{idle_pause}",
            snapshot,
        )
        settle_until = time.monotonic() + 0.5
        while True:
            idle_state = _safe_json(run_dir / "state.json") or {}
            idle_events = _events(run_dir)
            _assert(
                idle_state.get("status") == "paused",
                f"#36 C 空闲 kill_running:true 后应保持 paused，实际 {idle_state.get('status')!r}",
            )
            _assert(
                _ticket_for(idle_state, "T1.1", 1) is not None
                and (_ticket_for(idle_state, "T1.1", 1) or {}).get("status") == "DONE",
                "#36 C 空闲 kill_running:true 不应改动已完成票状态",
            )
            _assert(
                _attempts_outcomes(_task_map(idle_state).get("T1.1")) == ["PASS"],
                "#36 C 空闲 kill_running:true 不应改动尝试记录",
            )
            _assert(
                (_task_map(idle_state).get("T2.1") or {}).get("attempt") == 0
                and [c for c in _fake_calls(fake_dir) if c.get("task_id") == "T2.1"] == [],
                f"#36 C 空闲 kill_running:true 不应派发 T2.1\n{snapshot()}",
            )
            _assert(
                idle_state.get("running") == [],
                "#36 C 空闲 kill_running:true 后 state.running 应为空",
            )
            _assert_no_interrupt_events(idle_events, "C")
            _assert(
                running.proc.poll() is None,
                f"#36 C 空闲 pause 后进程不应退出\n{snapshot()}",
            )
            if time.monotonic() >= settle_until:
                break
            time.sleep(0.05)
        idle_manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not idle_manifest.get("sealed_at"),
            f"#36 C 空闲 pause 后不应封存：{idle_manifest!r}",
        )

        resume_name = _new_command()
        _place_json(run_dir, resume_name, {"type": "resume"})
        final_state, _manifest = _wait_completed(running, run_dir, 90, "B/C resume 后")
        tasks = _task_map(final_state)
        _assert(
            _attempts_outcomes(tasks.get("T1.1")) == ["PASS"]
            and _attempts_outcomes(tasks.get("T2.1")) == ["PASS"],
            f"#36 B/C resume 后任务尝试异常：{tasks!r}",
        )
        control = run_dir / "control"
        for name in (pause_false, idle_pause, resume_name):
            _assert(
                (control / "done" / name).is_file(),
                f"#36 B/C 命令未在 done/：{name}\n{snapshot()}",
            )
        print(f"OK #36 B/C graceful_pause_idle run={run_dir.name}")
    finally:
        _cleanup_scenario(work, running, tracked)


def _scenario_d(root: Path, base_url: str) -> None:
    idea = "36 single-limit1-36 D budget exhaustion"
    work, fake_dir = _prepare_work(root, "d", base_url)
    running = _start_cli(work, idea, fake_dir, "D", "se36-d")
    tracked = TrackedPids()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        info = _load_tree_pids(fake_dir, "T1.1-a1", running, run_dir, tracked)
        tracked.capture_tree(info, "D")
        for pid in info.values():
            _assert(
                pid not in {running.proc.pid, os.getpid(), os.getppid()},
                f"#36 D 假 harness PID {pid} 与编排器/宿主进程冲突",
            )
        pending_state = _wait_for(
            lambda: (
                state
                if (state := _safe_json(run_dir / "state.json")) is not None
                and (ticket := _ticket_for(state, "T1.1", 1)) is not None
                and ticket.get("status") == "RUNNING"
                and ticket.get("worktree")
                else None
            ),
            10,
            "#36 D T1.1 尝试票未进入 RUNNING 或缺少 worktree",
            snapshot,
        )
        ticket = _ticket_for(pending_state, "T1.1", 1)
        assert ticket is not None
        worktree = Path(str(ticket["worktree"]))
        _assert(worktree.is_dir(), f"#36 D 派发后 worktree 不存在：{worktree}")
        pause_name = _new_command()
        pause_at = time.monotonic()
        _place_json(run_dir, pause_name, {"type": "pause", "kill_running": True})
        _wait_for(
            lambda: _check_interrupt_state(
                run_dir,
                "T1.1",
                {"paused", "needs_human"},
                {"INTERRUPTED", "NEEDS_HUMAN"},
                tracked,
            ),
            TIMELY_S,
            "#36 D retry_limit=1 中断未及时生效（票未 INTERRUPTED/NEEDS_HUMAN 且 "
            "FAIL_INTERRUPTED、子进程树未死）",
            snapshot,
        )
        elapsed = time.monotonic() - pause_at
        _assert(
            elapsed < TIMELY_S,
            f"#36 D 控制命令消费耗时 {elapsed:.1f}s，超过上限 {TIMELY_S}s",
        )
        _assert(
            running.proc.poll() is None,
            f"#36 D 中断后常驻进程不应退出\n{snapshot()}",
        )
        _assert(
            tracked.all_dead(),
            f"#36 D 假 harness 进程仍存活：{tracked.alive_pids()}\n{snapshot()}",
        )
        final_state = _wait_for(
            lambda: (
                current
                if (current := _safe_json(run_dir / "state.json")) is not None
                and (_task_map(current).get("T1.1") or {}).get("status") == "NEEDS_HUMAN"
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and not worktree.exists()
                else None
            ),
            15,
            f"#36 D 预算耗尽后应进入 NEEDS_HUMAN 并创建 quarantine/T1.1、清理原 worktree；"
            f"quarantine_exists={(run_dir / 'quarantine' / 'T1.1').is_dir()} "
            f"worktree_exists={worktree.exists()}",
            snapshot,
        )
        _wait_for(
            lambda: (
                (run_dir / "control" / "done" / pause_name).is_file()
                and not (run_dir / "control" / pause_name).exists()
            ),
            10,
            f"#36 D pause 命令未移入 done/：{pause_name}",
            snapshot,
        )
        task = _task_map(final_state).get("T1.1") or {}
        _assert(
            task.get("attempt") == 1 and _attempts_outcomes(task) == ["FAIL_INTERRUPTED"],
            f"#36 D 中断尝试必须计入预算且不重试：attempt={task.get('attempt')!r} "
            f"outcomes={_attempts_outcomes(task)!r}",
        )
        _assert(
            task.get("status") == "NEEDS_HUMAN",
            f"#36 D 预算耗尽后任务应 NEEDS_HUMAN，实际 {task.get('status')!r}",
        )
        a1 = _ticket_for(final_state, "T1.1", 1)
        _assert(
            a1 is not None and a1.get("status") in {"INTERRUPTED", "NEEDS_HUMAN"},
            f"#36 D 中断票状态应为 INTERRUPTED（或既有耗尽策略 NEEDS_HUMAN）：{a1!r}",
        )
        _assert(
            _ticket_for(final_state, "T1.1", 2) is None
            and len([c for c in _fake_calls(fake_dir) if c.get("task_id") == "T1.1"]) == 1,
            f"#36 D retry_limit=1 不应派发 attempt 2：tickets={_tickets(final_state)!r} "
            f"calls={_fake_calls(fake_dir)!r}",
        )
        _assert(
            final_state.get("status") in {"paused", "needs_human"},
            f"#36 D 中断耗尽后 run 状态应为 paused/needs_human，实际 {final_state.get('status')!r}",
        )
        _assert(
            final_state.get("running") == [],
            f"#36 D state.running 未清空：{final_state.get('running')!r}",
        )
        events = _events(run_dir)
        _assert(
            any(
                item.get("task_id") == "T1.1"
                and item.get("attempt") == 1
                and item.get("outcome") == "FAIL_INTERRUPTED"
                for item in events
            ),
            f"#36 D events 缺少 FAIL_INTERRUPTED：{snapshot()}",
        )
        _assert(
            not [
                item
                for item in events
                if item.get("event") == "retry_scheduled" and item.get("task_id") == "T1.1"
            ],
            f"#36 D 预算耗尽不应发 retry_scheduled：{snapshot()}",
        )
        _assert(
            not (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
            f"#36 D needs_human/paused 不应封存\n{snapshot()}",
        )
        _assert(running.proc.poll() is None, f"#36 D 中断后常驻进程不应退出\n{snapshot()}")

        resume_name = _new_command()
        _place_json(run_dir, resume_name, {"type": "resume"})
        _wait_for(
            lambda: (
                (run_dir / "control" / "done" / resume_name).is_file()
                and not (run_dir / "control" / resume_name).exists()
            ),
            10,
            f"#36 D resume 命令未移入 done/：{resume_name}",
            snapshot,
        )
        resumed_state = _wait_for(
            lambda: (
                current
                if (current := _safe_json(run_dir / "state.json")) is not None
                and current.get("status") == "needs_human"
                else None
            ),
            15,
            "#36 D 单任务 NEEDS_HUMAN 耗尽后 resume 应收敛到 needs_human（不再派发）",
            snapshot,
        )
        settle_until = time.monotonic() + 0.5
        while True:
            current = _safe_json(run_dir / "state.json") or {}
            task = _task_map(current).get("T1.1") or {}
            _assert(
                current.get("status") == "needs_human"
                and task.get("status") == "NEEDS_HUMAN"
                and task.get("attempt") == 1
                and _attempts_outcomes(task) == ["FAIL_INTERRUPTED"],
                f"#36 D resume 后状态/尝试发生漂移：{current!r}",
            )
            _assert(
                _ticket_for(current, "T1.1", 2) is None
                and len([c for c in _fake_calls(fake_dir) if c.get("task_id") == "T1.1"]) == 1,
                f"#36 D resume 后不得重试已耗尽任务：{_tickets(current)!r}",
            )
            _assert(
                running.proc.poll() is None,
                f"#36 D resume 后常驻进程不应退出\n{snapshot()}",
            )
            _assert(
                not (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
                f"#36 D needs_human 不应封存\n{snapshot()}",
            )
            if time.monotonic() >= settle_until:
                break
            time.sleep(0.05)
        _assert(
            not list((run_dir / "control").glob("*.json")),
            f"#36 D control/ 仍滞留命令\n{snapshot()}",
        )
        _assert(
            resumed_state.get("running") == [],
            f"#36 D resume 后 running 非空：{resumed_state.get('running')!r}",
        )
        print(f"OK #36 D exhausted_interrupted elapsed={elapsed:.2f}s run={run_dir.name}")
    finally:
        _cleanup_scenario(work, running, tracked)


def _scenario_e1(root: Path, base_url: str) -> None:
    idea = "36 single-task-36 E1 abnormal exit"
    work, fake_dir = _prepare_work(root, "e1", base_url)
    running = _start_cli(work, idea, fake_dir, "E1", "se36-e1")
    tracked = TrackedPids()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        state, _manifest = _wait_completed(running, run_dir, 90, "E1 异常退出后重试")
        t1 = _task_map(state).get("T1.1") or {}
        _assert(
            t1.get("status") == "DONE"
            and t1.get("attempt") == 2
            and _attempts_outcomes(t1) == ["FAIL_CONTRACT", "PASS"],
            f"#36 E1 非零退出应记 FAIL_CONTRACT 后重试成功：{t1!r}",
        )
        a1 = _ticket_for(state, "T1.1", 1)
        _assert(
            a1 is not None and a1.get("status") == "FAILED",
            f"#36 E1 非零退出票应为 FAILED（不是 INTERRUPTED）：{a1!r}",
        )
        events = _events(run_dir)
        _assert_no_interrupt_events(events, "E1")
        _assert(
            any(
                item.get("task_id") == "T1.1"
                and item.get("attempt") == 1
                and item.get("outcome") == "FAIL_CONTRACT"
                for item in events
            ),
            f"#36 E1 events 缺少 attempt 1 FAIL_CONTRACT：{snapshot()}",
        )
        print(f"OK #36 E1 abnormal_exit run={run_dir.name}")
    finally:
        _cleanup_scenario(work, running, tracked)


def _scenario_e2(root: Path, base_url: str) -> None:
    idea = "36 multi-task-36 E2 boundary pause"
    work, fake_dir = _prepare_work(root, "e2", base_url)
    running = _start_cli(work, idea, fake_dir, "E2", "se36-e2")
    tracked = TrackedPids()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        started = _wait_for(
            lambda: (fake_dir / "started-T1.1-a1").is_file(),
            20,
            "#36 E2 假 harness 未启动 T1.1 attempt 1",
            snapshot,
        )
        _assert(started, "#36 E2 未观察到 T1.1 启动")
        raw_pid = _safe_text(fake_dir / "started-T1.1-a1").strip()
        _assert(raw_pid.isdigit(), f"#36 E2 started 文件 PID 非法：{raw_pid!r}")
        parent_pid = int(raw_pid)
        tracked.capture_pid(parent_pid, "E2")
        (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
        ct = tracked.create_time_of(parent_pid)
        _wait_for(
            lambda: not _pid_alive(parent_pid, ct),
            15,
            "#36 E2 T1.1 假 harness 未正常退出",
            snapshot,
        )
        # T1.1 子进程已退出、attempt 正常完成在即（到达完成边界）时投递 kill_running:true。
        pause_name = _new_command()
        _place_json(run_dir, pause_name, {"type": "pause", "kill_running": True})
        paused_state = _wait_for(
            lambda: (
                state
                if (state := _safe_json(run_dir / "state.json")) is not None
                and state.get("status") == "paused"
                and (_task_map(state).get("T1.1") or {}).get("status") == "DONE"
                else None
            ),
            25,
            "#36 E2 完成边界投递 pause(kill_running:true) 后未进入 paused/T1.1 DONE",
            snapshot,
        )
        _wait_for(
            lambda: (run_dir / "control" / "done" / pause_name).is_file(),
            10,
            f"#36 E2 pause 命令未移入 done/：{pause_name}",
            snapshot,
        )
        t1 = _task_map(paused_state).get("T1.1") or {}
        _assert(
            t1.get("attempt") == 1 and _attempts_outcomes(t1) == ["PASS"],
            f"#36 E2 已完成尝试应保持 PASS，不被误判中断：{t1!r}",
        )
        a1 = _ticket_for(paused_state, "T1.1", 1)
        _assert(
            a1 is not None and a1.get("status") == "DONE",
            f"#36 E2 完成边界 pause 不应把 T1.1 票标成 INTERRUPTED：{a1!r}",
        )
        events = _events(run_dir)
        _assert_no_interrupt_events(events, "E2", "T1.1", 1)
        _assert(
            any(
                item.get("event") == "merge_completed"
                and item.get("task_id") == "T1.1"
                and item.get("attempt") == 1
                for item in events
            ),
            f"#36 E2 正常完成的 T1.1 应走完 merge_completed（非中断路径）\n{snapshot()}",
        )
        t1_entries = [item for item in _changelog_entries(run_dir) if item.get("task_id") == "T1.1"]
        _assert(
            len(t1_entries) == 1 and t1_entries[0].get("attempt") == 1,
            f"#36 E2 正常完成的 T1.1 应写入 changelog：{t1_entries!r}",
        )
        probe = _probe_text(fake_dir)
        _assert(
            "TC-01;" in probe,
            f"#36 E2 正常完成的 T1.1 应运行过探针：{probe!r}",
        )
        _assert(
            "TC-02;" not in probe,
            f"#36 E2 完成边界 pause 后 T2.1 不应完成并跑探针（T2 混淆）：{probe!r}",
        )
        _assert(
            paused_state.get("running") == []
            and all(item.get("status") != "RUNNING" for item in _tickets(paused_state)),
            f"#36 E2 paused 时不应残留 RUNNING 票/state.running\n{snapshot()}",
        )
        t2_ticket = _ticket_for(paused_state, "T2.1", 1)
        _assert(
            t2_ticket is None or t2_ticket.get("status") != "RUNNING",
            f"#36 E2 T2.1 票不应残留 RUNNING：{t2_ticket!r}",
        )
        worktree = Path(str(a1.get("worktree") or "")) if a1 else Path("")
        if worktree.parts:
            _wait_for(
                lambda: not worktree.exists(),
                10,
                f"#36 E2 已合并票 worktree 未清理：{worktree}",
                snapshot,
            )
        _assert(
            running.proc.poll() is None,
            f"#36 E2 pause 后常驻进程不应退出\n{snapshot()}",
        )
        _assert(
            not (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
            f"#36 E2 paused 时不应封存\n{snapshot()}",
        )
        print(f"OK #36 E2 completion_boundary_pause run={run_dir.name}")
    finally:
        _cleanup_scenario(work, running, tracked)


def _g_ready_state(run_dir: Path) -> dict[str, Any] | None:
    state = _safe_json(run_dir / "state.json")
    if not state:
        return None
    tasks = _task_map(state)
    if (tasks.get("T1.1") or {}).get("status") != "NEEDS_HUMAN":
        return None
    if (tasks.get("T2.1") or {}).get("status") != "RUNNING":
        return None
    if (tasks.get("T3.1") or {}).get("status") != "BLOCKED":
        return None
    t1_ticket = _ticket_for(state, "T1.1", 1)
    if t1_ticket is None or t1_ticket.get("status") != "NEEDS_HUMAN":
        return None
    t2_ticket = _ticket_for(state, "T2.1", 1)
    if t2_ticket is None or t2_ticket.get("status") != "RUNNING":
        return None
    if not (run_dir / "quarantine" / "T1.1").is_dir():
        return None
    return state


def _scenario_f_boundary(root: Path) -> None:
    from se.runtime import CliAgentExecutor  # public package-root runtime entry

    work = root / "f_boundary"
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    script = work / "boundary_claude.py"
    script.write_text(
        BOUNDARY_CLAUDE.replace("__FAKE_DIR__", repr(str(fake_dir.resolve()))),
        encoding="utf-8",
    )
    run_dir = work / "run"
    run_dir.mkdir()
    executor = CliAgentExecutor((sys.executable, str(script)), timeout_s=30)
    _assert(
        "on_poll" in inspect.signature(executor.run).parameters,
        "#36 F 公开 CliAgentExecutor.run 签名缺少 on_poll，无法覆盖完成边界竞态",
    )
    ticket = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }
    tracked = TrackedPids()
    holder: dict[str, Any] = {}
    poll_calls: list[int] = []

    def on_start(pid: int) -> None:
        holder["pid"] = pid
        deadline = time.monotonic() + 2
        ct = _create_time(pid)
        while ct is None and time.monotonic() < deadline:
            time.sleep(0.005)
            ct = _create_time(pid)
        _assert(ct is not None, f"#36 F 无法取得子进程 {pid} 的 create_time")
        holder["ct"] = ct
        tracked.add(pid, ct)

    def on_poll() -> bool:
        poll_calls.append(1)
        _assert("pid" in holder, "#36 F on_poll 在 on_start 之前被调用")
        gc_file = fake_dir / "grandchild.pid"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            raw = _safe_text(gc_file).strip()
            if raw.isdigit():
                break
            time.sleep(0.005)
        raw = _safe_text(gc_file).strip()
        _assert(
            raw.isdigit(),
            f"#36 F 假 harness 未在后代启动后记录孙进程 PID：{raw!r}",
        )
        gc_pid = int(raw)
        if "gc" not in holder:
            gc_ct = _create_time(gc_pid)
            _assert(gc_ct is not None, f"#36 F 孙进程 {gc_pid} 在 on_poll 时已不存在")
            holder["gc"] = (gc_pid, gc_ct)
            tracked.add(gc_pid, gc_ct)
        (fake_dir / "exit-now").write_text("go", encoding="utf-8")
        parent_pid = holder["pid"]
        parent_ct = holder["ct"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if not _pid_alive(parent_pid, parent_ct):
                # 子进程已正常退出后才返回 True，确定性触发“完成边界取消”竞态。
                return True
            time.sleep(0.005)
        raise AssertionError("#36 F 假 harness 未在退出期限内正常结束")

    try:
        outcome = executor.run(ticket, run_dir, on_start=on_start, on_poll=on_poll)
        _assert(
            bool(poll_calls),
            "#36 F on_poll 未被调用，未覆盖完成边界竞态",
        )
        _assert(
            not outcome.get("interrupted"),
            "#36 F CliAgentExecutor 在子进程已正常退出（returncode=0）后仍标记 "
            f"interrupted={outcome.get('interrupted')!r}（会被派生为 FAIL_INTERRUPTED 而非正常结果）",
        )
        _assert(
            not outcome.get("timed_out"),
            f"#36 F 正常退出不应超时：{outcome.get('timed_out')!r}",
        )
        _assert(
            outcome.get("returncode") == 0,
            f"#36 F 正常退出 returncode 应为 0，实际 {outcome.get('returncode')!r}",
        )
        result = outcome.get("result")
        _assert(
            isinstance(result, dict) and result.get("self_report") == "36 boundary",
            f"#36 F 正常信封丢失：{result!r}",
        )
        _assert("gc" in holder and "pid" in holder, "#36 F 未记录父子孙 PID")
        parent_pid, parent_ct = holder["pid"], holder["ct"]
        gc_pid, gc_ct = holder["gc"]
        _wait_for(
            lambda: not _pid_alive(parent_pid, parent_ct) and not _pid_alive(gc_pid, gc_ct),
            10,
            f"#36 F 正常退出后仍有后代进程存活（orphan）：parent={parent_pid} grandchild={gc_pid}",
            lambda: _snapshot(None, None, tracked),
        )
        _assert(
            not _pid_alive(gc_pid, gc_ct),
            f"#36 F 正常退出后孙进程 {gc_pid} 仍存活（orphan）",
        )
        print(
            "OK #36 F completion_boundary_executor returncode=0 "
            "interrupted=False grandchild_dead=True"
        )
    finally:
        _cleanup_work_only(work, tracked)


def _scenario_g_reject_midrun(root: Path, base_url: str) -> None:
    idea = "36 reject-running-36 G mid-run reject"
    work, fake_dir = _prepare_work(root, "g", base_url)
    running = _start_cli(work, idea, fake_dir, "G", "se36-g")
    tracked = TrackedPids()
    monitor_stop = threading.Event()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        info = _load_tree_pids(fake_dir, "T2.1-a1", running, run_dir, tracked)
        tracked.capture_tree(info, "G")
        for role, pid in info.items():
            _assert(
                pid not in {running.proc.pid, os.getpid(), os.getppid()},
                f"#36 G 假 harness 的 {role} PID {pid} 与编排器/宿主进程冲突",
            )
        state = _wait_for(
            lambda: _g_ready_state(run_dir),
            30,
            "#36 G T1 耗尽 NEEDS_HUMAN + 独立 T2 RUNNING 及父子孙存活 + 下游 T3 BLOCKED 未就绪",
            snapshot,
        )
        t2_ticket = _ticket_for(state, "T2.1", 1)
        _assert(t2_ticket is not None, "#36 G 缺少 T2.1 attempt 1 票")
        t2_worktree = Path(str(t2_ticket.get("worktree") or ""))
        _assert(t2_worktree.is_dir(), f"#36 G T2 worktree 不存在：{t2_worktree}")
        # T2 假 harness 父进程 2.5s 后非零退出，子/孙继续长睡眠；等待 reject 的
        # 时间窗内它们仍应存活（reject 命令在此窗口投递并被消费/或被约束到停止后）。
        running_entries = state.get("running") or []
        _assert(
            any(
                isinstance(item, dict) and item.get("ticket_id") == t2_ticket.get("id")
                for item in running_entries
            ),
            f"#36 G state.running 应记录 T2 运行票：{running_entries!r}",
        )
        _assert(
            "TC-02;" not in _probe_text(fake_dir) and "TC-01;" not in _probe_text(fake_dir),
            f"#36 G reject 前不应运行探针：{_probe_text(fake_dir)!r}",
        )

        reject_name = _new_command()
        reject_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "reject",
            "reason": "review gap: reject T1 while independent T2 runs",
        }
        control = run_dir / "control"
        violations: list[tuple[str, list[int], float]] = []
        samples: dict[str, Any] = {}

        def monitor() -> None:
            while not monitor_stop.is_set():
                alive = tracked.alive_pids()
                now = time.monotonic()
                if not alive and samples.get("dead_at") is None:
                    samples["dead_at"] = now
                if (control / "done" / reject_name).is_file() and samples.get("done_at") is None:
                    samples["done_at"] = now
                    if tracked.alive_pids():
                        violations.append(("done_moved_while_t2_alive", tracked.alive_pids(), now))
                manifest = _safe_json(run_dir / "manifest.json") or {}
                if manifest.get("sealed_at") and samples.get("sealed_at") is None:
                    samples["sealed_at"] = now
                    if tracked.alive_pids():
                        violations.append(("sealed_while_t2_alive", tracked.alive_pids(), now))
                    sealed_state = _safe_json(run_dir / "state.json") or {}
                    samples["sealed_seq"] = sealed_state.get("seq")
                    samples["sealed_events"] = len(_events(run_dir))
                time.sleep(0.002)

        monitor_thread = threading.Thread(target=monitor, daemon=True)
        monitor_thread.start()
        reject_at = time.monotonic()
        try:
            _place_json(run_dir, reject_name, reject_payload)
            deadline = reject_at + 40
            while True:
                state = _safe_json(run_dir / "state.json") or {}
                manifest = _safe_json(run_dir / "manifest.json") or {}
                if running.proc.poll() is not None:
                    break
                if (
                    time.monotonic() - reject_at > 10
                    and (control / reject_name).exists()
                    and tracked.alive_pids()
                ):
                    raise AssertionError(
                        "#36 G adjudicate reject T1 在独立 T2 运行中未被消费/未终止 T2 进程树："
                        f"命令仍滞留 control/，T2 进程仍存活 {tracked.alive_pids()}\n{snapshot()}"
                    )
                if time.monotonic() >= deadline:
                    raise AssertionError(
                        "#36 G mid-run reject 超时未进入 failed 并封存："
                        f"status={state.get('status')!r} "
                        f"sealed={bool(manifest.get('sealed_at'))}\n{snapshot()}"
                    )
                time.sleep(0.05)
            settle = time.monotonic() + 1.0
            while time.monotonic() < settle and (
                samples.get("done_at") is None or samples.get("sealed_at") is None
            ):
                time.sleep(0.005)
        finally:
            monitor_stop.set()
            monitor_thread.join(timeout=3)
        rc = running.proc.wait(timeout=15)
        final_state = _safe_json(run_dir / "state.json") or {}
        final_manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(rc == 0, f"#36 G se run 退出码 {rc}，期望 0\n{running.tail()}")
        _assert(
            final_state.get("status") == "failed",
            f"#36 G run status={final_state.get('status')!r}，期望 'failed'\n{snapshot()}",
        )
        sealed_at = final_manifest.get("sealed_at")
        _assert(
            isinstance(sealed_at, str) and bool(sealed_at.strip()),
            f"#36 G manifest.sealed_at 为空：{final_manifest!r}",
        )

        _assert(
            not violations,
            f"#36 G reject 命令在 T2 进程树仍存活时已移入 done/ 或已封存：{violations!r}\n"
            f"{snapshot()}",
        )
        _assert(
            samples.get("dead_at") is not None,
            f"#36 G 未观察到 T2 进程树停止：{samples!r}\n{snapshot()}",
        )
        _assert(
            samples.get("done_at") is not None,
            f"#36 G reject 命令未进入 control/done/：{samples!r}\n{snapshot()}",
        )
        _assert(
            samples.get("sealed_at") is not None,
            f"#36 G 未观察到 manifest 封存：{samples!r}\n{snapshot()}",
        )
        _assert(
            samples["dead_at"] <= samples["done_at"],
            f"#36 G reject 命令进 done/ 早于 T2 进程树停止："
            f"dead_at={samples['dead_at']} done_at={samples['done_at']}",
        )
        _assert(
            samples["dead_at"] <= samples["sealed_at"],
            f"#36 G manifest 封存早于 T2 进程树停止："
            f"dead_at={samples['dead_at']} sealed_at={samples['sealed_at']}",
        )
        _assert(
            not tracked.alive_pids(),
            f"#36 G T2 进程树仍存活：{tracked.alive_pids()}\n{snapshot()}",
        )
        _assert(
            final_state.get("seq") == samples.get("sealed_seq"),
            f"#36 G 封存后 state.seq 仍变化（post-seal write）："
            f"sealed_seq={samples.get('sealed_seq')!r} final_seq={final_state.get('seq')!r}",
        )
        final_event_count = len(_events(run_dir))
        _assert(
            final_event_count == samples.get("sealed_events"),
            f"#36 G 封存后 events 行数仍变化（post-seal write）："
            f"sealed={samples.get('sealed_events')!r} final={final_event_count}",
        )
        state_m = _mtime_ns(run_dir / "state.json")
        events_m = _mtime_ns(run_dir / "events.jsonl")
        manifest_m = _mtime_ns(run_dir / "manifest.json")
        done_m = _mtime_ns(control / "done" / reject_name)
        _assert(
            manifest_m >= state_m and manifest_m >= events_m and manifest_m >= done_m,
            f"#36 G manifest 封存时间不晚于 state/events/done（post-seal write 或命令顺序错误）："
            f"manifest={manifest_m} state={state_m} events={events_m} done={done_m}",
        )

        _assert(
            (control / "done" / reject_name).is_file()
            and not (control / reject_name).exists()
            and not (control / "rejected" / reject_name).exists(),
            f"#36 G reject 命令未正确移入 control/done/\n{snapshot()}",
        )
        _assert(
            not list(control.glob("*.json")),
            f"#36 G control/ 仍滞留命令：{sorted(p.name for p in control.glob('*.json'))!r}",
        )
        tasks = _task_map(final_state)
        _assert(
            (tasks.get("T1.1") or {}).get("status") == "FAILED",
            f"#36 G 目标 T1.1 应 FAILED：{tasks.get('T1.1')!r}",
        )
        _assert(
            (tasks.get("T2.1") or {}).get("status") == "FAILED",
            f"#36 G 被中止的 T2.1 应 FAILED：{tasks.get('T2.1')!r}",
        )
        _assert(
            (tasks.get("T3.1") or {}).get("status") == "BLOCKED",
            f"#36 G T1 下游 T3.1 应 BLOCKED：{tasks.get('T3.1')!r}",
        )
        t1_ticket_final = _ticket_for(final_state, "T1.1", 1)
        _assert(
            t1_ticket_final is not None and t1_ticket_final.get("status") == "FAILED",
            f"#36 G T1 目标票应 FAILED：{t1_ticket_final!r}",
        )
        t2_ticket_final = _ticket_for(final_state, "T2.1", 1)
        _assert(
            t2_ticket_final is not None and t2_ticket_final.get("status") == "FAILED",
            f"#36 G T2 票不应残留 RUNNING/非 FAILED：{t2_ticket_final!r}",
        )
        _assert(
            all(item.get("status") != "RUNNING" for item in _tickets(final_state)),
            f"#36 G 终态仍有 RUNNING 票：{_tickets(final_state)!r}",
        )
        _assert(
            final_state.get("running") == [],
            f"#36 G state.running 未清空：{final_state.get('running')!r}",
        )
        _assert(
            not t2_worktree.exists(),
            f"#36 G T2 worktree 未清理：{t2_worktree}",
        )
        _assert(
            not (run_dir / "quarantine" / "T1.1").exists(),
            "#36 G reject 应丢弃 T1.1 隔离区",
        )
        _assert(
            not (run_dir / "project" / "src" / "lib.py").exists()
            and not (run_dir / "project" / "src" / "app.py").exists(),
            "#36 G T1/T2 不应有任何合并到 project main 的文件",
        )
        events = _events(run_dir)
        _assert(
            any(
                item.get("event") == "adjudication_received"
                and item.get("task_id") == "T1.1"
                and item.get("decision") == "reject"
                and item.get("command_file") == reject_name
                for item in events
            ),
            f"#36 G events 缺少 adjudication_received(reject) 事件\n{snapshot()}",
        )
        _assert(
            any(
                item.get("event") == "run_failed"
                and item.get("phase") == "human_reject"
                and item.get("task_id") == "T1.1"
                for item in events
            ),
            f"#36 G events 缺少 run_failed.phase=human_reject\n{snapshot()}",
        )
        _assert(
            not [
                item
                for item in events
                if item.get("task_id") == "T2.1"
                and item.get("event") in {"merge_completed", "changelog_appended"}
            ],
            f"#36 G T2.1 不应有 merge/changelog 事件：{events[-15:]!r}",
        )
        _assert(
            not [
                item
                for item in events
                if item.get("event") in {"merge_completed", "changelog_appended"}
            ],
            f"#36 G T1/T2 均不应产生 merge/changelog 事件：{events[-15:]!r}",
        )
        probe = _probe_text(fake_dir)
        _assert(
            "TC-02;" not in probe,
            f"#36 G T2.1 被 reject 中止，不应运行探针：{probe!r}",
        )
        _assert(
            "TC-01;" not in probe,
            f"#36 G T1.1 非零失败，不应运行探针：{probe!r}",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            not [item for item in entries if item.get("task_id") in {"T1.1", "T2.1", "T3.1"}],
            f"#36 G 不应有 T1/T2/T3 的 changelog 条目：{entries!r}",
        )
        _assert(
            not (run_dir / "artifacts" / "review" / "T2.1.md").exists(),
            "#36 G T2.1 不应生成 review 产物",
        )
        lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
        _assert(
            bool(lines) and lines[-1] == run_dir.name,
            f"#36 G se run 末行未打印 run-id={run_dir.name!r}：{lines[-3:]!r}",
        )
        print(
            f"OK #36 G midrun_reject dead_to_done="
            f"{samples['done_at'] - samples['dead_at']:.2f}s run={run_dir.name}"
        )
    finally:
        monitor_stop.set()
        _cleanup_scenario(work, running, tracked)


def _assert_state_event_consistency(run_dir: Path, state: dict[str, Any], label: str) -> None:
    _assert(
        run_dir.name == state.get("run_id"),
        f"#36 {label} state.run_id 不匹配：{state.get('run_id')!r}",
    )
    events = _events(run_dir)
    seqs: list[int] = []
    for item in events:
        seq = item.get("seq")
        _assert(
            isinstance(seq, int) and not isinstance(seq, bool) and seq >= 1,
            f"#36 {label} 事件缺少合法 seq：{item!r}",
        )
        _assert(
            isinstance(item.get("event"), str) and bool(item["event"]),
            f"#36 {label} 事件缺少 event 名：{item!r}",
        )
        _assert(
            item.get("run_id") == run_dir.name,
            f"#36 {label} 事件 run_id 不匹配：{item!r}",
        )
        seqs.append(seq)
    _assert(seqs == sorted(seqs), f"#36 {label} events.jsonl seq 非单调：{seqs[-20:]!r}")
    state_seq = state.get("seq")
    _assert(
        isinstance(state_seq, int) and not isinstance(state_seq, bool) and state_seq >= 1,
        f"#36 {label} state.seq 非法：{state_seq!r}",
    )
    if seqs:
        _assert(
            state_seq >= seqs[-1],
            f"#36 {label} state.seq={state_seq!r} 落后于事件末 seq={seqs[-1]!r}",
        )


def _scenario_h_descendant_drain(root: Path, base_url: str) -> None:
    idea = "36 single-task-36 H descendant drain"
    work, fake_dir = _prepare_work(root, "h", base_url)
    running = _start_cli(work, idea, fake_dir, "H", "se36-h")
    tracked = TrackedPids()
    monitor_stop = threading.Event()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        info = _load_tree_pids(fake_dir, "T1.1-a1", running, run_dir, tracked)
        tracked.capture_tree(info, "H")
        for role, pid in info.items():
            _assert(
                pid not in {running.proc.pid, os.getpid(), os.getppid()},
                f"#36 H 假 harness 的 {role} PID {pid} 与编排器/宿主进程冲突",
            )
        _wait_for(
            lambda: (fake_dir / "tree-ready-T1.1-a1").is_file(),
            15,
            "#36 H 假 harness 未准备好长睡眠后代进程",
            snapshot,
        )
        violations: list[tuple[str, list[int], float]] = []
        samples: dict[str, Any] = {}

        def monitor() -> None:
            while not monitor_stop.is_set():
                now = time.monotonic()
                if tracked.all_dead() and samples.get("dead_at") is None:
                    samples["dead_at"] = now
                state = _safe_json(run_dir / "state.json") or {}
                if state.get("status") == "completed" and samples.get("completed_at") is None:
                    samples["completed_at"] = now
                    alive = tracked.alive_pids()
                    if alive:
                        violations.append(("completed_while_descendants_alive", alive, now))
                manifest = _safe_json(run_dir / "manifest.json") or {}
                if manifest.get("sealed_at") and samples.get("sealed_at") is None:
                    samples["sealed_at"] = now
                    alive = tracked.alive_pids()
                    if alive:
                        violations.append(("sealed_while_descendants_alive", alive, now))
                time.sleep(0.002)

        monitor_thread = threading.Thread(target=monitor, daemon=True)
        monitor_thread.start()
        try:
            (fake_dir / "release-H-T1.1-a1").write_text("go", encoding="utf-8")
            final_state, final_manifest = _wait_completed(
                running, run_dir, 60, "H normal-completion descendant drain"
            )
            settle = time.monotonic() + 1.0
            while time.monotonic() < settle and (
                samples.get("completed_at") is None or samples.get("sealed_at") is None
            ):
                time.sleep(0.005)
        finally:
            monitor_stop.set()
            monitor_thread.join(timeout=3)
        _assert(
            not violations,
            "#36 H 正常完成/封存时仍有后代进程存活（tree cleanup 未等待后代退出即返回）："
            f"{violations!r}\n{snapshot()}",
        )
        _assert(
            samples.get("dead_at") is not None,
            f"#36 H 未观察到父子孙进程全部退出：{samples!r}\n{snapshot()}",
        )
        _assert(
            samples.get("completed_at") is not None,
            f"#36 H 未观察到 run completed：{samples!r}\n{snapshot()}",
        )
        _assert(
            samples.get("sealed_at") is not None,
            f"#36 H 未观察到 manifest 封存：{samples!r}\n{snapshot()}",
        )
        _assert(
            samples["dead_at"] <= samples["completed_at"],
            f"#36 H run completed 早于后代进程全部退出："
            f"dead_at={samples['dead_at']} completed_at={samples['completed_at']}",
        )
        _assert(
            samples["dead_at"] <= samples["sealed_at"],
            f"#36 H manifest 封存早于后代进程全部退出："
            f"dead_at={samples['dead_at']} sealed_at={samples['sealed_at']}",
        )
        _assert(
            not tracked.alive_pids(),
            f"#36 H run 完成并退出后仍有孤儿后代：{tracked.alive_pids()}\n{snapshot()}",
        )
        _wait_for(
            lambda: not tracked.alive_pids(),
            10,
            f"#36 H 进程退出后仍有孤儿后代：{tracked.alive_pids()}",
            snapshot,
        )
        t1 = _task_map(final_state).get("T1.1") or {}
        _assert(
            t1.get("status") == "DONE"
            and t1.get("attempt") == 1
            and _attempts_outcomes(t1) == ["PASS"],
            f"#36 H T1.1 应正常 DONE/PASS：{t1!r}",
        )
        a1 = _ticket_for(final_state, "T1.1", 1)
        _assert(
            a1 is not None and a1.get("status") == "DONE",
            f"#36 H T1.1 票应为 DONE：{a1!r}",
        )
        _assert(
            final_state.get("running") == []
            and all(item.get("status") != "RUNNING" for item in _tickets(final_state)),
            f"#36 H 完成后仍有 RUNNING 票/state.running\n{snapshot()}",
        )
        _assert(
            bool(final_manifest.get("sealed_at")),
            f"#36 H manifest 未封存：{final_manifest!r}",
        )
        events = _events(run_dir)
        _assert_no_interrupt_events(events, "H")
        _assert(
            _probe_text(fake_dir).count("TC-01;") == 1,
            f"#36 H 探针 TC-01 应运行一次：{_probe_text(fake_dir)!r}",
        )
        _assert_state_event_consistency(run_dir, final_state, "H")
        lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
        _assert(
            bool(lines) and lines[-1] == run_dir.name,
            f"#36 H se run 末行未打印 run-id={run_dir.name!r}：{lines[-3:]!r}",
        )
        print(
            f"OK #36 H normal_completion_drain "
            f"dead_to_completed={samples['completed_at'] - samples['dead_at']:.2f}s "
            f"run={run_dir.name}"
        )
    finally:
        monitor_stop.set()
        _cleanup_scenario(work, running, tracked)


def _j_paused_state(run_dir: Path, tracked: TrackedPids) -> dict[str, Any] | None:
    state = _safe_json(run_dir / "state.json")
    if not state or state.get("status") != "paused":
        return None
    if state.get("running"):
        return None
    tasks = _task_map(state)
    t1 = tasks.get("T1.1") or {}
    t2 = tasks.get("T2.1") or {}
    if t1.get("status") != "NEEDS_HUMAN" or t2.get("status") != "BLOCKED":
        return None
    if t1.get("attempt") != 1:
        return None
    attempts = [item for item in t1.get("attempts") or [] if isinstance(item, dict)]
    if len(attempts) != 1 or attempts[0].get("outcome") != "FAIL_INTERRUPTED":
        return None
    ticket = _ticket_for(state, "T1.1", 1)
    if ticket is None or ticket.get("status") not in {"INTERRUPTED", "NEEDS_HUMAN"}:
        return None
    if not (run_dir / "quarantine" / "T1.1").is_dir():
        return None
    if not tracked.all_dead():
        return None
    return state


def _scenario_j_paused_downstream(root: Path, base_url: str) -> None:
    idea = "36 paused-downstream-36 J paused downstream"
    work, fake_dir = _prepare_work(root, "j", base_url)
    running = _start_cli(work, idea, fake_dir, "J", "se36-j")
    tracked = TrackedPids()
    try:
        run_dir = _wait_run_dir(work, running)
        snapshot = lambda: _snapshot(run_dir, running, tracked)  # noqa: E731
        info = _load_tree_pids(fake_dir, "T1.1-a1", running, run_dir, tracked)
        tracked.capture_tree(info, "J")
        for role, pid in info.items():
            _assert(
                pid not in {running.proc.pid, os.getpid(), os.getppid()},
                f"#36 J 假 harness 的 {role} PID {pid} 与编排器/宿主进程冲突",
            )
        pending_state = _wait_for(
            lambda: (
                state
                if (state := _safe_json(run_dir / "state.json")) is not None
                and (ticket := _ticket_for(state, "T1.1", 1)) is not None
                and ticket.get("status") == "RUNNING"
                and ticket.get("worktree")
                else None
            ),
            10,
            "#36 J T1.1 尝试票未进入 RUNNING 或缺少 worktree",
            snapshot,
        )
        ticket = _ticket_for(pending_state, "T1.1", 1)
        assert ticket is not None
        t1_worktree = Path(str(ticket["worktree"]))
        _assert(t1_worktree.is_dir(), f"#36 J 派发后 worktree 不存在：{t1_worktree}")
        pause_name = _new_command()
        _place_json(run_dir, pause_name, {"type": "pause", "kill_running": True})
        state = _wait_for(
            lambda: _j_paused_state(run_dir, tracked),
            TIMELY_S,
            "#36 J pause(kill_running:true) 中断 T1.1 后未保持 paused/unsealed，"
            "或 T1.1 未 NEEDS_HUMAN/quarantine，或下游 T2.1 未持久化 BLOCKED（陈旧 TODO）",
            snapshot,
        )
        _assert(
            running.proc.poll() is None,
            f"#36 J 中断后常驻进程不应退出\n{snapshot()}",
        )
        _assert(
            tracked.all_dead(),
            f"#36 J 假 harness 进程仍存活：{tracked.alive_pids()}\n{snapshot()}",
        )
        control = run_dir / "control"
        _wait_for(
            lambda: (
                (control / "done" / pause_name).is_file() and not (control / pause_name).exists()
            ),
            10,
            f"#36 J pause 命令未移入 done/：{pause_name}",
            snapshot,
        )
        _assert_worktree_gone(run_dir, t1_worktree, running, "J")
        tasks = _task_map(state)
        t1 = tasks.get("T1.1") or {}
        t2 = tasks.get("T2.1") or {}
        _assert(
            t1.get("status") == "NEEDS_HUMAN"
            and t1.get("attempt") == 1
            and _attempts_outcomes(t1) == ["FAIL_INTERRUPTED"],
            f"#36 J T1.1 中断耗尽状态异常：{t1!r}",
        )
        _assert(
            t2.get("status") == "BLOCKED",
            f"#36 J 下游 T2.1 应持久化 BLOCKED（不得残留陈旧 TODO/READY），"
            f"实际 {t2.get('status')!r}\n{snapshot()}",
        )
        _assert(
            t2.get("attempt") == 0
            and _ticket_for(state, "T2.1", 1) is None
            and [c for c in _fake_calls(fake_dir) if c.get("task_id") == "T2.1"] == [],
            f"#36 J 下游 T2.1 不应被派发：{t2!r}\n{snapshot()}",
        )
        quarantine = run_dir / "quarantine" / "T1.1"
        _assert(
            quarantine.is_dir(),
            f"#36 J T1.1 隔离区未创建：{quarantine}",
        )
        qrel = t1.get("quarantine")
        _assert(
            isinstance(qrel, str) and bool(qrel) and (run_dir / qrel).is_dir(),
            f"#36 J state task.quarantine 缺失或路径无效：{qrel!r}",
        )
        qstate = state.get("quarantine")
        _assert(
            isinstance(qstate, list)
            and any(isinstance(item, dict) and item.get("task_id") == "T1.1" for item in qstate),
            f"#36 J state.quarantine 未记录 T1.1：{qstate!r}",
        )
        a1 = _ticket_for(state, "T1.1", 1)
        _assert(
            a1 is not None and a1.get("status") in {"INTERRUPTED", "NEEDS_HUMAN"},
            f"#36 J T1.1 中断票状态异常：{a1!r}",
        )
        _assert(
            state.get("status") == "paused",
            f"#36 J 中断耗尽后 run 应保持 paused（等待显式 resume/裁决），"
            f"实际 {state.get('status')!r}",
        )
        _assert(
            state.get("running") == []
            and all(item.get("status") != "RUNNING" for item in _tickets(state)),
            f"#36 J paused 时不应残留 RUNNING：{_tickets(state)!r}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not manifest.get("sealed_at"),
            f"#36 J paused 时 manifest 不应封存：{manifest!r}",
        )
        _assert_state_event_consistency(run_dir, state, "J")
        events = _events(run_dir)
        _assert(
            any(
                item.get("event") == "quarantine_created" and item.get("task_id") == "T1.1"
                for item in events
            ),
            f"#36 J events 缺少 T1.1 quarantine_created：{snapshot()}",
        )
        _assert(
            any(
                item.get("event") == "run_status_changed" and item.get("to") == "paused"
                for item in events
            ),
            f"#36 J events 缺少 run_status_changed -> paused：{snapshot()}",
        )

        # 优雅收尾：paused 状态下 reject T1.1（无 RUNNING 票），run 终止并封存。
        reject_name = _new_command()
        _place_json(
            run_dir,
            reject_name,
            {
                "type": "adjudicate",
                "task_id": "T1.1",
                "decision": "reject",
                "reason": "J paused downstream cleanup after assertions",
            },
        )
        final_state, final_manifest = _wait_completed(
            running,
            run_dir,
            30,
            "J paused reject cleanup",
            expected_status="failed",
        )
        final_tasks = _task_map(final_state)
        _assert(
            (final_tasks.get("T1.1") or {}).get("status") == "FAILED"
            and (final_tasks.get("T2.1") or {}).get("status") == "BLOCKED",
            f"#36 J reject 后 T1/T2 状态异常：{final_tasks!r}",
        )
        _assert(
            all(item.get("status") != "RUNNING" for item in _tickets(final_state))
            and final_state.get("running") == [],
            f"#36 J reject 后仍有 RUNNING 残留\n{snapshot()}",
        )
        _assert(
            not quarantine.exists(),
            f"#36 J reject 后隔离区应丢弃：{quarantine}",
        )
        _assert(
            (control / "done" / reject_name).is_file() and not (control / reject_name).exists(),
            f"#36 J reject 命令未移入 done/\n{snapshot()}",
        )
        _assert(
            bool(final_manifest.get("sealed_at")),
            f"#36 J reject 后 manifest 未封存：{final_manifest!r}",
        )
        _assert_state_event_consistency(run_dir, final_state, "J reject")
        print(
            f"OK #36 J paused_downstream_persisted paused_seq={state.get('seq')} run={run_dir.name}"
        )
    finally:
        _cleanup_scenario(work, running, tracked)


def main() -> int:
    _assert(UV is not None, "#36 找不到 uv，无法启动 se run")
    reviewer_prompt = ""
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        reviewer_prompt = prompt_path.read_text(encoding="utf-8-sig")
    provider = FakeProvider(reviewer_prompt)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    root = Path(tempfile.mkdtemp(prefix="se-verify-36-"))
    try:
        _scenario_a(root, base_url, provider)
        _scenario_bc(root, base_url)
        _scenario_d(root, base_url)
        _scenario_e1(root, base_url)
        _scenario_e2(root, base_url)
        _scenario_f_boundary(root)
        _scenario_g_reject_midrun(root, base_url)
        _scenario_h_descendant_drain(root, base_url)
        _scenario_j_paused_downstream(root, base_url)
        print(
            f"OK #36 kill_running acceptance "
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
