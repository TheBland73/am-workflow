#!/usr/bin/env python3
"""#35a 验收：编码票人工裁决（adjudicate accept / reject / retry）。

本脚本由不实现该票的一方编写（D-098），全程离线，只经公开 CLI
``uv run --project <worktree> se run``（内部调用公开入口
``se.run(..., wait_for_control=True)``）、控制文件与磁盘产物断言。

覆盖点：
1. 命令校验：非法 JSON / 缺字段 / 未知 decision / 空 reason / 未知 type 均
   INVALID_COMMAND；RUNNING 票 -> TASK_RUNNING；非 NEEDS_HUMAN -> NOT_NEEDS_HUMAN；
   FAILED_DRIFT + accept -> FAILED_DRIFT_ACCEPT；合并冲突 -> MERGE_FAILED；被拒
   文件进 rejected/ + <uuid>.reason.json {code,message,at}，不占幂等键；与 done/
   同名的待处理文件被跳过；未识别字段忽略；仅语义有效命令写 adjudication_received。
2. accept：隔离区改动提交后 --no-ff 合入 project/main、探针计数证明未重跑探针；
   任务 DONE、下游解锁完成、run 封存；state/events/changelog 记 human_accept；
   隔离区保留；合并失败保留 NEEDS_HUMAN/隔离区且不误封存，修复后可重新 accept。
3. reject：丢弃隔离区，任务 FAILED，下游 BLOCKED，run failed + 封存，常驻退出；
   暂停态下 reject 仍按终态生效。
4. retry：丢弃隔离区、attempt 归零、旧 attempts[] 保留、新票 attempt_no =
   旧 attempts 数 + 1、从当前 main 重开干净票、人工 reason 进 prior_evidence；
   常驻重入调度，成功 -> DONE，再次耗尽 -> NEEDS_HUMAN。
5. 双 NEEDS_HUMAN -> 全局 paused；暂停中裁决改状态但不派发，显式 resume 后才
   继续派发；state/events/changelog 一致且 control/ 无滞留命令。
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
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import psutil

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

PLANNING = ticket_15e.PLANNING
DOC_PLANNING = ticket_15e.DOC_PLANNING
_DEPLOY = 'deploy_cmd: python -c "import sys; sys.exit(0)"\n'
_REVIEWER_PROMPT = ""

SCENARIO_TASKS: dict[str, list[tuple[str, list[str], str, str, str]]] = {
    # scenario -> (task_id, deps, tc, allowed_files, expected_probe_file)
    "A": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", ["T1.1"], "TC-02", "src/lib.py", "src/lib.py"),
    ],
    "B": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", ["T1.1"], "TC-02", "src/lib.py", "src/lib.py"),
    ],
    "C": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", ["T1.1"], "TC-02", "src/lib.py", "src/lib.py"),
    ],
    "D": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", ["T1.1"], "TC-02", "src/lib.py", "src/lib.py"),
    ],
    "E": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", [], "TC-02", "src/lib.py", "src/lib.py"),
        ("T3.1", ["T1.1"], "TC-03", "src/extra.py", "src/extra.py"),
    ],
    "F": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", ["T1.1"], "TC-02", "src/lib.py", "src/lib.py"),
    ],
    "G": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", [], "TC-02", "src/lib.py", "src/lib.py"),
        ("T3.1", ["T1.1"], "TC-03", "src/extra.py", "src/extra.py"),
    ],
    "H": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", ["T1.1"], "TC-02", "src/lib.py", "src/lib.py"),
    ],
    "I": [
        ("T1.1", [], "TC-01", "src/app.py", "src/app.py"),
        ("T2.1", [], "TC-02", "src/lib.py", "src/lib.py"),
    ],
}
_MARKERS = {
    "#35A-A": "A",
    "#35A-B": "B",
    "#35A-C": "C",
    "#35A-D": "D",
    "#35A-E": "E",
    "#35A-F": "F",
    "#35A-G": "G",
    "#35A-H": "H",
    "#35A-I": "I",
}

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
mode = os.environ.get("SE35_MODE", "")
fake_dir = Path(os.environ["SE35_FAKE_DIR"])
fake_dir.mkdir(parents=True, exist_ok=True)
with (fake_dir / "calls.ndjson").open("a", encoding="utf-8") as handle:
    handle.write(
        json.dumps(
            {
                "task_id": task_id,
                "attempt": attempt,
                "ticket_id": ticket_id,
                "main_marker": Path("src/main_marker.txt").is_file(),
            },
            ensure_ascii=False,
        )
        + "\n"
    )


def wait_release(name):
    (fake_dir / f"started-{name}").write_text(str(os.getpid()), encoding="utf-8")
    deadline = time.time() + float(os.environ.get("SE35_WAIT_S", "90"))
    release = fake_dir / f"release-{name}"
    while time.time() < deadline:
        if release.exists():
            return
        time.sleep(0.02)
    raise SystemExit(f"fake claude wait timeout: {name}")


def write_file(rel_path, marker):
    target = Path(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"# {marker}\nVALUE = {marker!r}\n", encoding="utf-8")


def write_success(rel_path, marker):
    write_file(rel_path, marker)
    envelope = {
        "files_modified": [{"path": rel_path, "change": "created"}],
        "evidence": [{"type": "log", "ref": rel_path, "summary": f"created {rel_path}"}],
        "payload": {},
        "self_report": f"35a fake CLI {ticket_id}",
    }
    Path(package["result_path"]).write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


def write_empty():
    envelope = {
        "files_modified": [],
        "evidence": [],
        "payload": {},
        "self_report": f"35a empty fake CLI {ticket_id}",
    }
    Path(package["result_path"]).write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


if mode == "accept":
    if task_id == "T1.1":
        if attempt == 1:
            wait_release("T1.1-a1")
        write_success("src/app.py", f"bad-35a-a-{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-35a-a")
    else:
        raise SystemExit(2)
elif mode == "retry_success":
    if task_id == "T1.1":
        if attempt <= 3:
            write_success("src/app.py", f"bad-35a-b-{attempt}")
        else:
            write_success("src/app.py", f"GOOD-app-35a-b-a{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-35a-b")
    else:
        raise SystemExit(2)
elif mode == "drift":
    if task_id == "T1.1":
        write_success("src/evil.py", f"evil-35a-c-{attempt}")
    else:
        raise SystemExit(2)
elif mode == "merge_fail":
    if task_id == "T1.1":
        write_success("src/app.py", f"bad-35a-d-{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-35a-d")
    else:
        raise SystemExit(2)
elif mode == "paused_two":
    if task_id == "T1.1":
        write_success("src/app.py", f"bad-35a-e-{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", f"bad-35a-e-{attempt}")
    elif task_id == "T3.1":
        write_success("src/extra.py", "GOOD-extra-35a-e")
    else:
        raise SystemExit(2)
elif mode == "retry_exhaust":
    if task_id == "T1.1":
        write_success("src/app.py", f"bad-35a-f-{attempt}")
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-35a-f")
    else:
        raise SystemExit(2)
elif mode == "reject_running":
    if task_id == "T1.1":
        write_success("src/app.py", f"bad-35a-g-{attempt}")
    elif task_id == "T2.1":
        if attempt == 1:
            wait_release("T2.1-a1")
        write_success("src/lib.py", "GOOD-lib-35a-g")
    elif task_id == "T3.1":
        write_success("src/extra.py", "GOOD-extra-35a-g")
    else:
        raise SystemExit(2)
elif mode == "empty":
    if task_id == "T1.1":
        write_empty()
    elif task_id == "T2.1":
        write_success("src/lib.py", "GOOD-lib-35a-h")
    else:
        raise SystemExit(2)
elif mode == "retry_paused":
    if task_id == "T1.1":
        if attempt <= 3:
            write_success("src/app.py", f"bad-35a-i-{attempt}")
        else:
            write_success("src/app.py", f"GOOD-app-35a-i-a{attempt}")
    elif task_id == "T2.1":
        if attempt <= 3:
            write_success("src/lib.py", f"bad-35a-i-{attempt}")
        else:
            write_success("src/lib.py", f"GOOD-lib-35a-i-a{attempt}")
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
                    "item": "35a-adjudicate",
                    "status": "PASSED",
                    "evidence": "offline fake provider",
                }
            ],
        },
        ensure_ascii=False,
    )


def _probe_cmd(tc: str, expected: str) -> str:
    script = (
        "import os,pathlib,sys; "
        "p=pathlib.Path(os.environ['SE35_PROBE_COUNT']); "
        "f=p.open('a'); "
        f"f.write('{tc}' + chr(10)); "
        "f.close(); "
        f"t=pathlib.Path('{expected}'); "
        "ok=t.is_file() and 'GOOD' in t.read_text(encoding='utf-8',errors='replace'); "
        "sys.exit(0 if ok else 1)"
    )
    return f'python -c "{script}"'


def _test_md(scenario: str) -> str:
    blocks: list[str] = []
    for task_id, _deps, tc, _allowed, expected in SCENARIO_TASKS[scenario]:
        blocks.append(
            f"### {tc}\n\n"
            "requirement: REQ-01\n"
            "preconditions: 临时目录\n"
            f"input: {task_id}\n"
            f"expected: {expected} 存在\n"
            f"{_DEPLOY}"
            f"probe_cmd: {_probe_cmd(tc, expected)}\n"
        )
    return "\n".join(blocks)


def _task_md(scenario: str) -> str:
    lines = ["## Phase 1", ""]
    for task_id, deps, tc, allowed, _expected in SCENARIO_TASKS[scenario]:
        dep_text = ", ".join(deps) if deps else "-"
        meta = (
            f"<!-- id: {task_id}; kind: coding; deps: {dep_text}; design-section: 1; "
            f"test-cases: {tc}; allowed-files: {allowed}; retry-limit: 3; scope: {task_id} -->"
        )
        lines.append(f"- [ ] {task_id} task {task_id} {meta}")
    return "\n".join(lines) + "\n"


def _document(artifact: str, doc_id: str, role: str, deps: list[str], scenario: str) -> str:
    if artifact == "test.md":
        body = _test_md(scenario)
    elif artifact == "task.md":
        body = _task_md(scenario)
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
        f"<!-- offline-fake-35a: {artifact} -->\n\n"
        f"{body}"
    )


class FakeProvider:
    """OpenAI-compatible offline server: scenario docs and review PASSED."""

    def __init__(self, reviewer_prompt: str) -> None:
        self._lock = threading.Lock()
        self._index = 0
        self._reviewer_prompt = reviewer_prompt.strip()
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []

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
                ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "35a verification"
                ),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            return json.dumps(ticket_15e.review_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            return json.dumps(ticket_15e.author_payload(system, user), ensure_ascii=False)
        scenario = next((value for key, value in _MARKERS.items() if key in combined), "A")
        if ticket_15e._is_discussion_request(system, user):
            with self._lock:
                record["artifact"] = "discussion.md"
                record["scenario"] = scenario
                self.planning_requests.append(record)
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        with self._lock:
            index = self._index
            self._index += 1
            artifact = _infer_artifact(combined, index)
            record["artifact"] = artifact
            record["scenario"] = scenario
            self.planning_requests.append(record)
        entry = next(item for item in PLANNING if item[1] == artifact)
        content = _document(artifact, entry[2], entry[3], list(entry[4]), scenario)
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
                "id": "chatcmpl-35a",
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

    def tail(self, limit: int = 1800) -> str:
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
                    "quarantine": item.get("quarantine"),
                    "attempts": [
                        {
                            "attempt_no": entry.get("attempt_no"),
                            "outcome": entry.get("outcome"),
                        }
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
            for line in _safe_text(events_path).splitlines()[-30:]:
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


def _place_text(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: dict[str, Any]) -> None:
    _place_text(run_dir, name, json.dumps(payload, ensure_ascii=False))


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


def _probe_records(counter: Path) -> list[str]:
    if not counter.is_file():
        return []
    return [line.strip() for line in _safe_text(counter).splitlines() if line.strip()]


def _probe_count(counter: Path, tc: str) -> int:
    return sum(1 for item in _probe_records(counter) if item == tc)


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
            f"#35a git {' '.join(args)} 失败 rc={proc.returncode}: "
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
        "user.name=verify-35a",
        "-c",
        "user.email=verify-35a@example.com",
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
        f"#35a rejected/{name[:-5]}.reason.json code={reason.get('code')!r}，"
        f"期望 {expected_code!r}：{reason!r}",
    )
    message = reason.get("message")
    _assert(
        isinstance(message, str) and bool(message.strip()),
        f"#35a rejected reason.message 为空或非字符串：{reason!r}",
    )
    at = reason.get("at")
    _assert(
        isinstance(at, str) and bool(at.strip()),
        f"#35a rejected reason.at 为空或非字符串：{reason!r}",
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
                f"#35a 等待 rejected/{name}（期望 {expected_code}）时 run 已进入 {status}"
                f"（疑似崩溃/误终态）\n{snapshot()}"
            )
        if (
            not (control / name).exists()
            and (control / "done" / name).is_file()
            and not (rejected / name).is_file()
        ):
            raise AssertionError(
                f"#35a 命令 {name} 被错误接受并移入 control/done/，期望 rejected "
                f"code={expected_code}\n{snapshot()}"
            )
        return (
            not (control / name).exists() and (rejected / name).is_file() and reason_path.is_file()
        )

    _wait_for(
        ready,
        timeout,
        f"#35a 命令 {name} 未在 {timeout}s 内被移入 rejected/ 并写 reason"
        f"（期望 code={expected_code}；当前可能仍 pending 或未实现）",
        snapshot,
    )
    raw = _safe_text(rejected / name)
    if isinstance(expected, dict):
        try:
            loaded = json.loads(raw)
        except ValueError as exc:
            raise AssertionError(f"#35a rejected/{name} 不是合法 JSON：{raw[:200]}") from exc
        _assert(
            loaded == expected, f"#35a rejected/{name} 原命令内容改变：{loaded!r} != {expected!r}"
        )
    else:
        _assert(
            raw.strip() == expected.strip(),
            f"#35a rejected/{name} 原命令内容改变：{raw[:200]!r}",
        )
    _assert(not (control / "done" / name).exists(), f"#35a 被拒命令 {name} 不应出现在 done/")
    reason = _safe_json(reason_path)
    _assert(reason is not None, f"#35a rejected reason 不是 JSON 对象：{reason_path}")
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
    _wait_for(
        lambda: not (control / name).exists() and (done / name).is_file(),
        timeout,
        f"#35a 命令 {name} 未在 {timeout}s 内被接受并移入 control/done/",
        snapshot,
    )
    loaded = _safe_json(done / name)
    _assert(loaded == payload, f"#35a done/{name} 未按原样保留命令：{loaded!r} != {payload!r}")
    _assert(loaded is not None, f"#35a done/{name} 不是 JSON 对象")
    return loaded


def _wait_pending_gone(
    run_dir: Path, name: str, snapshot: Callable[[], str], timeout: float = 15
) -> None:
    _wait_for(
        lambda: not (run_dir / "control" / name).exists(),
        timeout,
        f"#35a 待处理命令 {name} 未被消费/跳过",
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


def _wait_quarantine(
    run_dir: Path, task_id: str, timeout: float, message: str, snapshot: Callable[[], str]
) -> Path:
    path = run_dir / "quarantine" / task_id
    _wait_for(lambda: path.is_dir() and path, timeout, message, snapshot)
    return path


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
    while True:
        state = _safe_json(run_dir / "state.json") or {}
        manifest = _safe_json(run_dir / "manifest.json") or {}
        sealed = isinstance(manifest.get("sealed_at"), str) and bool(
            str(manifest.get("sealed_at")).strip()
        )
        other = "failed" if expected_status == "completed" else "completed"
        _assert(
            state.get("status") != other,
            f"#35a run 终态为 {other}，期望 {expected_status}\n{snapshot()}",
        )
        if sealed and state.get("status") != expected_status:
            raise AssertionError(
                f"#35a run 已封存但状态漂移为 {state.get('status')!r}，期望 {expected_status} "
                f"（封存后仍有状态写入）\n{snapshot()}"
            )
        if state.get("status") == expected_status and sealed:
            if running.proc.poll() is not None:
                break
            _assert(
                time.monotonic() < deadline,
                f"#35a run 已 {expected_status}/sealed 但常驻进程未在 {timeout}s 内退出\n"
                f"{snapshot()}",
            )
            time.sleep(0.05)
            continue
        if running.proc.poll() is not None:
            _assert(
                state.get("status") == expected_status and sealed,
                f"#35a se run 提前退出 rc={running.proc.poll()} 且未 {expected_status}/sealed\n"
                f"{snapshot()}",
            )
            break
        _assert(
            time.monotonic() < deadline,
            f"#35a run 未在 {timeout}s 内进入 {expected_status} 并封存\n{snapshot()}",
        )
        time.sleep(0.05)
    rc = running.proc.wait(timeout=20)
    _assert(rc == 0, f"#35a se run 退出码 {rc}，期望 0\n{running.tail()}")
    return _safe_json(run_dir / "state.json") or state, _safe_json(
        run_dir / "manifest.json"
    ) or manifest


def _events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    result: list[dict[str, Any]] = []
    if not path.is_file():
        return result
    for index, line in enumerate(_safe_text(path).splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"#35a events.jsonl 第 {index} 行非法 JSON：{line[:160]}") from exc
        _assert(isinstance(item, dict), f"#35a events.jsonl 第 {index} 行不是对象")
        result.append(item)
    return result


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
        f"#35a 缺少事件 {name} {fields!r}；现有事件名："
        f"{sorted({str(event.get('event')) for event in events})!r}",
    )
    return found[0]


def _state_human_accept(state: dict[str, Any], task_id: str) -> bool:
    task = _task_map(state).get(task_id) or {}
    if task.get("human_accept"):
        return True
    for entry in _attempts(task):
        if entry.get("human_accept"):
            return True
    for ticket in _tickets(state):
        if ticket.get("task_id") == task_id and ticket.get("human_accept"):
            return True
    top = state.get("human_accept")
    if top:
        if isinstance(top, dict):
            if top.get(task_id) or top.get("task_id") == task_id:
                return True
        elif isinstance(top, list):
            if any(
                item == task_id or (isinstance(item, dict) and item.get("task_id") == task_id)
                for item in top
            ):
                return True
    for key in ("adjudications", "adjudication"):
        entries = state.get(key)
        if not entries:
            continue
        items = entries if isinstance(entries, list) else [entries]
        for item in items:
            if (
                isinstance(item, dict)
                and item.get("task_id") == task_id
                and (item.get("decision") == "accept" or item.get("human_accept"))
            ):
                return True
    return False


def _quarantine_paths(state: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    for item in state.get("quarantine") or []:
        if isinstance(item, str) and item:
            paths.add(item)
        elif isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            paths.add(item["path"])
    for task in state.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        value = task.get("quarantine")
        if isinstance(value, str) and value:
            paths.add(value)
    return paths


def _assert_quarantine_consistent(run_dir: Path, state: dict[str, Any]) -> None:
    for relative in _quarantine_paths(state):
        candidate = Path(relative)
        target = candidate if candidate.is_absolute() else run_dir / candidate
        _assert(
            target.exists(),
            f"#35a state 记录的隔离区路径在磁盘不存在：{relative!r}",
        )


def _assert_consistency(
    run_dir: Path, state: dict[str, Any], *, check_quarantine: bool = True
) -> None:
    _assert(
        run_dir.name == state.get("run_id"), f"#35a state.run_id 不匹配：{state.get('run_id')!r}"
    )
    events = _events(run_dir)
    seqs: list[int] = []
    for event in events:
        seq = event.get("seq")
        _assert(
            isinstance(seq, int) and not isinstance(seq, bool) and seq >= 1,
            f"#35a 事件缺少合法 seq：{event!r}",
        )
        _assert(
            isinstance(event.get("event"), str) and event["event"],
            f"#35a 事件缺少 event 名：{event!r}",
        )
        _assert(
            event.get("run_id") == run_dir.name,
            f"#35a 事件 run_id 不匹配：{event!r}",
        )
        seqs.append(seq)
    _assert(seqs == sorted(seqs), f"#35a events.jsonl seq 非单调：{seqs[-20:]!r}")
    state_seq = state.get("seq")
    _assert(
        isinstance(state_seq, int) and (not seqs or state_seq >= seqs[-1]),
        f"#35a state.seq={state_seq!r} 落后于事件末 seq={seqs[-1] if seqs else None!r}",
    )
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        manifest.get("run_id") == run_dir.name,
        f"#35a manifest.run_id 不匹配：{manifest.get('run_id')!r}",
    )
    pending = sorted(item.name for item in (run_dir / "control").glob("*.json") if item.is_file())
    _assert(not pending, f"#35a control/ 仍滞留待处理命令：{pending!r}")
    running_tickets = [
        item.get("id") for item in _tickets(state) if item.get("status") == "RUNNING"
    ]
    _assert(not running_tickets, f"#35a state 仍存在 RUNNING 票：{running_tickets!r}")
    if check_quarantine:
        _assert_quarantine_consistent(run_dir, state)


def _assert_no_post_seal_writes(
    run_dir: Path, state: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any]:
    manifest = _safe_json(run_dir / "manifest.json") or {}
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#35a manifest.sealed_at 为空或非字符串：{manifest!r}",
    )
    failed = _require_event(events, "run_failed")
    last = events[-1] if events else {}
    _assert(
        last.get("event") == "run_failed",
        f"#35a manifest.sealed_at 之后仍追加事件：last={last!r}",
    )
    state_seq = int(state.get("seq") or 0)
    failed_seq = int(failed.get("seq") or 0)
    _assert(
        state_seq <= failed_seq,
        f"#35a manifest.sealed_at 之后 state.seq 继续增长：state={state_seq} run_failed={failed_seq}",
    )
    sealed_ns = (run_dir / "manifest.json").stat().st_mtime_ns
    for relative in (
        "state.json",
        "events.jsonl",
        "artifacts/changelog.ndjson",
        "artifacts/CHANGELOG.md",
    ):
        path = run_dir / relative
        if path.is_file():
            mtime = path.stat().st_mtime_ns
            _assert(
                mtime <= sealed_ns,
                f"#35a manifest.sealed_at 之后仍写入 {relative}：mtime_ns={mtime} > {sealed_ns}",
            )
    return failed


def _tickets_for_task(state: dict[str, Any], task_id: str) -> list[dict[str, Any]]:
    return [ticket for ticket in _tickets(state) if ticket.get("task_id") == task_id]


def _changelog_entries(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for index, line in enumerate(_safe_text(path).splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise AssertionError(f"#35a changelog.ndjson 第 {index} 行非法 JSON") from exc
        _assert(isinstance(item, dict), f"#35a changelog.ndjson 第 {index} 行不是对象")
        entries.append(item)
    return entries


def _setup_work(
    root: Path, name: str, base_url: str, mode: str
) -> tuple[Path, Path, Path, dict[str, str]]:
    work = root / name
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    counter = work / "probe-counter.txt"
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    env = _clean_env(
        {
            "SE35_MODE": mode,
            "SE35_FAKE_DIR": str(fake_dir),
            "SE35_WAIT_S": "90",
            "SE35_PROBE_COUNT": str(counter),
        }
    )
    return work, fake_dir, counter, env


def _launch(
    root: Path,
    name: str,
    base_url: str,
    mode: str,
    marker: str,
    idea: str,
    label: str,
) -> tuple[Path, Path, Path, Running, Path]:
    work, fake_dir, counter, env = _setup_work(root, name, base_url, mode)
    running = _start(
        [UV or "uv", "run", "--project", str(REPO), "se", "run", "--idea", f"{marker} {idea}"],
        work,
        env,
        label,
    )
    try:
        run_dir = _wait_for(
            lambda: (_find_run_dirs(work) or [None])[0],
            30,
            f"#35a {name} 未找到 run 目录",
            lambda: _snapshot(None, running),
        )
    except BaseException:
        _kill_process_tree(running.proc)
        raise
    return work, fake_dir, counter, running, run_dir


def _assert_stdout_run_id(running: Running, run_dir: Path) -> None:
    lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
    _assert(
        bool(lines) and lines[-1] == run_dir.name,
        f"#35a se run 末行未打印 run-id={run_dir.name!r}：{lines[-3:]!r}",
    )


def _scenario_a(root: Path, base_url: str) -> None:
    """Accept success + command validation/idempotency/unknown-field coverage."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-a", base_url, "accept", "#35A-A", "accept flow", "se35a-a"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    try:
        _wait_for(
            lambda: (
                (fake_dir / "started-T1.1-a1").is_file()
                and _task_running(_safe_json(run_dir / "state.json"), "T1.1", 1)
            ),
            60,
            "#35a A T1.1 未进入 RUNNING（假 claude 未启动或被阻塞）",
            snapshot,
        )
        invalid_cases: list[tuple[str, dict[str, Any] | str, str]] = [
            ("00000000-0000-4000-8435-000000000001.json", "{not-json", "INVALID_COMMAND"),
            (
                "00000000-0000-4000-8435-000000000002.json",
                {"type": "adjudicate", "decision": "accept", "reason": "missing task"},
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-000000000003.json",
                {"type": "adjudicate", "task_id": "T1.1", "decision": "maybe", "reason": "x"},
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-000000000004.json",
                {"type": "adjudicate", "task_id": "T1.1", "decision": "accept", "reason": "   "},
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-000000000005.json",
                {"type": "adjudicate", "task_id": "T1.1", "decision": "retry"},
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-000000000006.json",
                {"type": "not-a-command", "task_id": "T1.1"},
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-000000000007.json",
                {
                    "type": "adjudicate",
                    "task_id": "T1.1",
                    "decision": "accept",
                    "reason": "running",
                },
                "TASK_RUNNING",
            ),
            (
                "00000000-0000-4000-8435-000000000008.json",
                {
                    "type": "adjudicate",
                    "task_id": "T2.1",
                    "decision": "accept",
                    "reason": "not needs human yet",
                },
                "NOT_NEEDS_HUMAN",
            ),
            (
                "00000000-0000-4000-8435-000000000009.json",
                {
                    "type": "adjudicate",
                    "task_id": "T1.1",
                    "decision": ["accept"],
                    "reason": "decision is a list",
                },
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-00000000000a.json",
                {
                    "type": "adjudicate",
                    "task_id": "T1.1",
                    "decision": {"value": "accept"},
                    "reason": "decision is an object",
                },
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-00000000000b.json",
                {
                    "type": "adjudicate",
                    "task_id": "T1.1",
                    "decision": None,
                    "reason": "decision is null",
                },
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-00000000000c.json",
                {
                    "type": "adjudicate",
                    "task_id": "T1.1",
                    "decision": 7,
                    "reason": "decision is an int",
                },
                "INVALID_COMMAND",
            ),
            (
                "00000000-0000-4000-8435-00000000000d.json",
                {"type": "adjudicate", "task_id": "T1.1", "reason": "decision missing"},
                "INVALID_COMMAND",
            ),
        ]
        for name, payload, _code in invalid_cases:
            if isinstance(payload, str):
                _place_text(run_dir, name, payload)
            else:
                _place_json(run_dir, name, payload)
        pause_name = "00000000-0000-4000-8435-000000000000.json"
        pause_payload = {"type": "pause", "kill_running": False}
        _place_json(run_dir, pause_name, pause_payload)
        (fake_dir / "release-T1.1-a1").write_text("go", encoding="utf-8")
        _wait_done(run_dir, pause_name, pause_payload, snapshot, 20)
        for name, payload, code in invalid_cases:
            _wait_rejected(run_dir, name, payload, code, snapshot, 20)
        after_invalid = _safe_json(run_dir / "state.json") or {}
        manifest_invalid = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            after_invalid.get("status") not in {"failed", "completed"}
            and not str(manifest_invalid.get("sealed_at") or "").strip()
            and running.proc.poll() is None,
            f"#35a A 非法 adjudicate/decision 类型处理后 run 不应 failed/sealed/退出\n{snapshot()}",
        )
        paused = _wait_state(
            run_dir,
            lambda state: (
                state.get("status") == "paused"
                and len(_attempts(_task_map(state).get("T1.1"))) == 1
                and not _matching_events(_events(run_dir), "adjudication_received")
                and running.proc.poll() is None
            ),
            20,
            "#35a A T1.1-a1 失败后未进入 paused 常驻等待",
            snapshot,
        )
        t1_paused = _task_map(paused).get("T1.1") or {}
        _assert(
            t1_paused.get("status") == "READY"
            and _attempts(t1_paused)[0].get("outcome") == "FAIL_GATE",
            f"#35a A paused 时 T1.1 状态异常：{t1_paused!r}",
        )
        _assert(
            _probe_count(counter, "TC-01") == 1,
            f"#35a A T1.1-a1 探针应只跑 1 次：{_probe_records(counter)!r}",
        )
        events = _events(run_dir)
        _assert(
            not _matching_events(events, "adjudication_received"),
            "#35a A 非法/语义拒绝的 adjudicate 不应写 adjudication_received："
            f"{_matching_events(events, 'adjudication_received')!r}",
        )

        resume_name = "00000000-0000-4000-8435-000000000100.json"
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name, resume_payload, snapshot, 15)
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            45,
            "#35a A T1.1 耗尽后未进入 NEEDS_HUMAN/隔离区并保持常驻存活",
            snapshot,
        )
        t1 = _task_map(state)["T1.1"]
        _assert(
            t1.get("quarantine") == "quarantine/T1.1"
            and (run_dir / "quarantine" / "T1.1" / "src" / "app.py").is_file(),
            f"#35a A T1.1 隔离区或路径异常：{t1.get('quarantine')!r}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3],
            f"#35a A T1.1 应恰好运行尝试 1..3：{_calls_for(fake_dir, 'T1.1')!r}",
        )
        _assert(
            _probe_count(counter, "TC-01") == 3,
            f"#35a A T1.1 耗尽后 TC-01 探针计数应仍为 3：{_probe_records(counter)!r}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not str(manifest.get("sealed_at") or "").strip(),
            f"#35a A needs_human 时不应封存：{manifest!r}",
        )
        _assert(
            running.proc.poll() is None,
            f"#35a A needs_human 时常驻进程不应退出\n{snapshot()}",
        )

        # 同名 done/ 幂等键：待处理重复文件应被跳过而非执行或拒绝。
        dup_name = "00000000-0000-4000-8435-000000000200.json"
        _place_json(run_dir, dup_name, {"type": "resume"})
        _wait_done(run_dir, dup_name, {"type": "resume"}, snapshot, 15)
        _place_json(
            run_dir,
            dup_name,
            {"type": "adjudicate", "task_id": "T1.1", "decision": "accept", "reason": "dup-skip"},
        )
        _wait_pending_gone(run_dir, dup_name, snapshot, 15)
        _assert(
            not (rejected / dup_name).exists(),
            f"#35a A 与 done/ 同名的重复待处理命令应被跳过，不应进 rejected/\n{snapshot()}",
        )
        dup_done = _safe_json(done / dup_name) or {}
        _assert(
            dup_done == {"type": "resume"},
            f"#35a A 重复命令覆盖了 done/{dup_name} 的幂等键内容：{dup_done!r}",
        )
        skip_state = _safe_json(run_dir / "state.json") or {}
        _assert(
            _task_map(skip_state).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
            and not _matching_events(_events(run_dir), "adjudication_received"),
            f"#35a A 被跳过的重复 adjudicate 不应改变状态或写 adjudication_received\n{snapshot()}",
        )

        accept_name = "00000000-0000-4000-8435-000000000201.json"
        accept_reason = "human reviewed quarantine; accept"
        accept_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": accept_reason,
            "operator": "human",
            "unknown_field": {"nested": [1, 2, 3]},
        }
        tc01_before = _probe_count(counter, "TC-01")
        _place_json(run_dir, accept_name, accept_payload)
        _wait_done(run_dir, accept_name, accept_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and tasks.get("T2.1", {}).get("status") == "DONE",
            f"#35a A accept 后任务未全部 DONE：{tasks!r}\n{snapshot()}",
        )
        _assert(
            _state_human_accept(final_state, "T1.1"),
            f"#35a A state 未记录 T1.1 human_accept：{tasks.get('T1.1')!r}",
        )
        _assert(
            (run_dir / "quarantine" / "T1.1").is_dir(),
            f"#35a A accept 后隔离区应保留：{run_dir / 'quarantine' / 'T1.1'}",
        )
        events = _events(run_dir)
        adj_event = _require_event(
            events, "adjudication_received", task_id="T1.1", decision="accept", reason=accept_reason
        )
        _assert(
            str(adj_event.get("command_file", "")).endswith(accept_name),
            f"#35a A adjudication_received.command_file 应指向 {accept_name}：{adj_event!r}",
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
            and human_event.get("reason") == accept_reason
            and human_event.get("commit", merge_sha) == merge_sha,
            f"#35a A human_accept 事件字段异常：{human_event!r}",
        )
        files = merge_event.get("files_modified") or []
        _assert(
            any(isinstance(item, dict) and item.get("path") == "src/app.py" for item in files),
            f"#35a A merge_completed.files_modified 缺少 src/app.py：{files!r}",
        )
        _assert(
            changelog_event.get("commit") == merge_sha,
            f"#35a A changelog_appended.commit 与合并提交不一致：{changelog_event!r}",
        )
        _require_event(events, "run_status_changed", to="completed")
        adj_seq = int(adj_event.get("seq") or 0)
        _assert(
            any(
                event.get("event") == "run_status_changed"
                and isinstance(event.get("seq"), int)
                and event["seq"] > adj_seq
                for event in events
            ),
            f"#35a A accept 之后缺少 run_status_changed 事件：{events[-8:]!r}",
        )
        project = run_dir / "project"
        _assert(
            _merge_parent_count(project, merge_sha) >= 2,
            f"#35a A T1.1 accept 合并不是 --no-ff 双亲提交：{merge_sha}",
        )
        app_content = _git(project, "show", f"{merge_sha}:src/app.py")
        _assert(
            "bad-35a-a-3" in app_content,
            f"#35a A main 中 src/app.py 不是隔离区第 3 次尝试内容：{app_content!r}",
        )
        _assert(
            "lib-35a-a" in _git(project, "show", "HEAD:src/lib.py"),
            "#35a A 下游 T2.1 未合入 main",
        )
        _assert(
            tc01_before == 3 and _probe_count(counter, "TC-01") == 3,
            f"#35a A accept 不得重跑探针：before={tc01_before} after={_probe_count(counter, 'TC-01')} "
            f"records={_probe_records(counter)!r}",
        )
        _assert(
            _probe_count(counter, "TC-02") == 1,
            f"#35a A 下游 T2.1 探针应只运行 1 次：{_probe_records(counter)!r}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#35a A accept 不得重跑 harness：{_fake_calls(fake_dir)!r}",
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
            f"#35a A changelog 条目异常：{entries!r}",
        )
        _assert(
            (run_dir / "artifacts" / "CHANGELOG.md").is_file(),
            "#35a A 缺少 artifacts/CHANGELOG.md",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a A manifest.sealed_at 为空：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        for name in (pause_name, resume_name, dup_name, accept_name):
            _assert((done / name).is_file(), f"#35a A 已完成命令缺少 done/{name}\n{snapshot()}")
        for name, _payload, _code in invalid_cases:
            _assert(
                (rejected / name).is_file() and not (done / name).exists(),
                f"#35a A rejected/{name} 丢失或误入 done/\n{snapshot()}",
            )
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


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


def _scenario_b(root: Path, base_url: str) -> None:
    """Retry succeeds: quarantine discarded, attempt reset, old history kept."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-b", base_url, "retry_success", "#35A-B", "retry success", "se35a-b"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            60,
            "#35a B T1.1 未耗尽进入 NEEDS_HUMAN/隔离区",
            snapshot,
        )
        old_t1 = _task_map(state)["T1.1"]
        old_attempts = copy.deepcopy(_attempts(old_t1))
        old_ticket_ids = [ticket.get("id") for ticket in _coding_tickets(state, "T1.1")]
        _assert(
            [record.get("attempt_no") for record in old_attempts] == [1, 2, 3]
            and len(old_ticket_ids) == 3,
            f"#35a B 重试前 T1.1 历史异常：{old_attempts!r} tickets={old_ticket_ids!r}",
        )
        project = run_dir / "project"
        _commit_on_main(
            project, "src/main_marker.txt", "marker-35a-b\n", "chore: advance main before retry"
        )
        retry_name = "00000000-0000-4000-8436-000000000001.json"
        retry_reason = "please fix per human review 35a"
        retry_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "retry",
            "reason": retry_reason,
            "ignored_field": "extra",
        }
        _place_json(run_dir, retry_name, retry_payload)
        _wait_done(run_dir, retry_name, retry_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        t1 = tasks.get("T1.1") or {}
        t2 = tasks.get("T2.1") or {}
        new_attempts = _attempts(t1)
        _assert(
            t1.get("status") == "DONE"
            and t2.get("status") == "DONE"
            and t1.get("attempt") == 1
            and len(new_attempts) == 4
            and _attempt_core(new_attempts[:3]) == _attempt_core(old_attempts)
            and [record.get("attempt_no") for record in new_attempts] == [1, 2, 3, 4]
            and [record.get("outcome") for record in new_attempts]
            == ["FAIL_GATE", "FAIL_GATE", "FAIL_GATE", "PASS"],
            f"#35a B retry 后 T1.1 状态/尝试历史异常：{t1!r}\n{snapshot()}",
        )
        _assert(
            not (run_dir / "quarantine" / "T1.1").exists(),
            f"#35a B retry 后旧隔离区应被丢弃：{run_dir / 'quarantine' / 'T1.1'}",
        )
        tickets_t1 = _coding_tickets(final_state, "T1.1")
        _assert(
            len(tickets_t1) == 4
            and sorted(ticket.get("attempt_no") for ticket in tickets_t1) == [1, 2, 3, 4]
            and len({ticket.get("id") for ticket in tickets_t1}) == 4
            and set(old_ticket_ids).issubset({ticket.get("id") for ticket in tickets_t1}),
            f"#35a B retry 后 T1.1 票集合异常：{tickets_t1!r}",
        )
        stale_tickets = [ticket for ticket in tickets_t1 if ticket.get("status") == "NEEDS_HUMAN"]
        _assert(
            not stale_tickets,
            f"#35a B retry 成功后旧执行票不应残留 NEEDS_HUMAN：{stale_tickets!r}",
        )
        new_ticket = next((ticket for ticket in tickets_t1 if ticket.get("attempt_no") == 4), {})
        _assert(
            str(new_ticket.get("id", "")).startswith("T1.1-a4-"),
            f"#35a B 新票 attempt_no 应为 len(attempts)+1=4：{new_ticket!r}",
        )
        blobs = _prior_evidence_blobs(final_state, "T1.1", 4)
        _assert(
            blobs and any(retry_reason in json.dumps(blob, ensure_ascii=False) for blob in blobs),
            f"#35a B 人工 retry reason 未注入新轮 prior_evidence：{blobs!r}",
        )
        calls_t1 = _calls_for(fake_dir, "T1.1")
        _assert(
            [call.get("attempt") for call in calls_t1] == [1, 2, 3, 4]
            and calls_t1[-1].get("main_marker") is True
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#35a B retry 应从当前 main 重开新票且不重跑旧尝试：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            _probe_count(counter, "TC-01") == 4 and _probe_count(counter, "TC-02") == 1,
            f"#35a B 探针计数异常：{_probe_records(counter)!r}",
        )
        app_content = _git(project, "show", "HEAD:src/app.py")
        _assert(
            "app-35a-b-a4" in app_content
            and "marker-35a-b" in _git(project, "show", "HEAD:src/main_marker.txt"),
            f"#35a B main 内容异常：{app_content!r}",
        )
        events = _events(run_dir)
        _require_event(
            events, "adjudication_received", task_id="T1.1", decision="retry", reason=retry_reason
        )
        merge_event = _require_event(events, "merge_completed", task_id="T1.1")
        _assert(
            merge_event.get("human_accept") is False,
            f"#35a B retry 成功合并不应标记 human_accept：{merge_event!r}",
        )
        merge_sha = str(merge_event.get("commit") or "")
        _assert(
            bool(merge_sha) and _merge_parent_count(project, merge_sha) >= 2,
            f"#35a B T1.1 合并提交不是 --no-ff：{merge_sha}",
        )
        _require_event(events, "changelog_appended", task_id="T1.1", status="SUCCESS")
        _assert(
            not _matching_events(events, "human_accept", task_id="T1.1"),
            f"#35a B retry 不应产生 human_accept 事件：{events!r}",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["SUCCESS"]
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T2.1"]
            == ["SUCCESS"],
            f"#35a B changelog 不应出现 HUMAN_ACCEPT：{entries!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a B manifest.sealed_at 为空：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert((done / retry_name).is_file(), f"#35a B retry 命令未进入 done/\n{snapshot()}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_c(root: Path, base_url: str) -> None:
    """FAILED_DRIFT accept rejected; reject while paused terminates and seals."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-c", base_url, "drift", "#35A-C", "drift reject", "se35a-c"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            60,
            "#35a C T1.1 漂移耗尽后未进入 NEEDS_HUMAN/隔离区",
            snapshot,
        )
        t1 = _task_map(state)["T1.1"]
        attempts = _attempts(t1)
        _assert(
            all(record.get("outcome") in {"FAIL_DRIFT", "FAILED_DRIFT"} for record in attempts),
            f"#35a C T1.1 最后一次失败原因应为漂移：{attempts!r}",
        )
        _assert(
            _probe_count(counter, "TC-01") == 3,
            f"#35a C 漂移尝试探针计数应为 3：{_probe_records(counter)!r}",
        )
        quarantine = run_dir / "quarantine" / "T1.1"
        _assert(
            (quarantine / "src" / "evil.py").is_file(),
            f"#35a C 隔离区应保留越界文件：{quarantine}",
        )
        pause_name = "00000000-0000-4000-8437-000000000001.json"
        pause_payload = {"type": "pause", "kill_running": False}
        _place_json(run_dir, pause_name, pause_payload)
        _wait_done(run_dir, pause_name, pause_payload, snapshot, 15)
        _wait_state(
            run_dir,
            lambda item: item.get("status") == "paused" and running.proc.poll() is None,
            20,
            "#35a C pause 后未进入 paused",
            snapshot,
        )
        accept_name = "00000000-0000-4000-8437-000000000002.json"
        accept_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": "try accept drift",
        }
        _place_json(run_dir, accept_name, accept_payload)
        _wait_rejected(run_dir, accept_name, accept_payload, "FAILED_DRIFT_ACCEPT", snapshot, 20)
        after_accept = _safe_json(run_dir / "state.json") or {}
        _assert(
            _task_map(after_accept).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
            and quarantine.is_dir()
            and after_accept.get("status") == "paused"
            and not str(
                (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or ""
            ).strip()
            and running.proc.poll() is None,
            f"#35a C FAILED_DRIFT_ACCEPT 被拒后不应破坏 paused/隔离区\n{snapshot()}",
        )
        events = _events(run_dir)
        _assert(
            not _matching_events(
                events,
                "adjudication_received",
                task_id="T1.1",
                decision="accept",
                reason="try accept drift",
            ),
            f"#35a C FAILED_DRIFT_ACCEPT 是语义拒绝，不应写 adjudication_received：{events!r}",
        )
        reject_name = "00000000-0000-4000-8437-000000000003.json"
        reject_reason = "drift cannot be accepted; reject task"
        reject_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "reject",
            "reason": reject_reason,
        }
        _place_json(run_dir, reject_name, reject_payload)
        _wait_done(run_dir, reject_name, reject_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 40, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "FAILED"
            and tasks.get("T2.1", {}).get("status") == "BLOCKED",
            f"#35a C reject 后任务状态应为 FAILED/BLOCKED：{tasks!r}\n{snapshot()}",
        )
        _assert(
            not quarantine.exists(),
            f"#35a C reject 后隔离区应被丢弃：{quarantine}",
        )
        _assert(
            _attempt_core(_attempts(tasks.get("T1.1"))) == _attempt_core(attempts),
            f"#35a C reject 不应改写旧 attempts：{_attempts(tasks.get('T1.1'))!r}",
        )
        events = _events(run_dir)
        _require_event(
            events, "adjudication_received", task_id="T1.1", decision="reject", reason=reject_reason
        )
        _require_event(events, "run_status_changed", to="failed")
        failed_event = _require_event(events, "run_failed")
        _assert(
            isinstance(failed_event.get("reason"), str) and bool(failed_event["reason"].strip()),
            f"#35a C run_failed 缺少 reason：{failed_event!r}",
        )
        _assert(
            failed_event.get("phase") == "human_reject"
            and isinstance(failed_event.get("failed_at"), str)
            and bool(failed_event["failed_at"].strip()),
            f"#35a C run_failed 事件必须含 phase=human_reject 与 failed_at：{failed_event!r}",
        )
        _assert_no_post_seal_writes(run_dir, final_state, events)
        _assert(
            not _matching_events(events, "human_accept"),
            f"#35a C reject 不应产生 human_accept 事件：{events!r}",
        )
        _assert(
            not any(entry.get("task_id") == "T1.1" for entry in _changelog_entries(run_dir)),
            f"#35a C reject 的未合并任务不应进入 changelog：{_changelog_entries(run_dir)!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a C failed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert((done / pause_name).is_file(), "#35a C pause 命令未进入 done/")
        _assert((done / reject_name).is_file(), "#35a C reject 命令未进入 done/")
        _assert(
            (rejected / accept_name).is_file() and not (done / accept_name).exists(),
            f"#35a C FAILED_DRIFT_ACCEPT 命令应仅在 rejected/\n{snapshot()}",
        )
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_d(root: Path, base_url: str) -> None:
    """Accept merge conflict -> MERGE_FAILED, state recoverable, then accept succeeds."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-d", base_url, "merge_fail", "#35A-D", "merge failure recovery", "se35a-d"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            60,
            "#35a D T1.1 未耗尽进入 NEEDS_HUMAN/隔离区",
            snapshot,
        )
        del state
        project = run_dir / "project"
        pre_head = _git(project, "rev-parse", "HEAD")
        tc01_before = _probe_count(counter, "TC-01")
        _commit_on_main(
            project,
            "src/app.py",
            "# conflicting main content\nVALUE = 'main-conflict'\n",
            "chore: conflicting main change for 35a",
        )
        merge_name = "00000000-0000-4000-8438-000000000001.json"
        first_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": "accept with conflicting main",
        }
        _place_json(run_dir, merge_name, first_payload)
        _wait_rejected(run_dir, merge_name, first_payload, "MERGE_FAILED", snapshot, 20)
        after = _safe_json(run_dir / "state.json") or {}
        t1_after = _task_map(after).get("T1.1") or {}
        quarantine_file = run_dir / "quarantine" / "T1.1" / "src" / "app.py"
        _assert(
            t1_after.get("status") == "NEEDS_HUMAN"
            and quarantine_file.is_file()
            and "bad-35a-d-3" in _safe_text(quarantine_file)
            and after.get("status") == "needs_human"
            and not _state_human_accept(after, "T1.1")
            and not str(
                (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or ""
            ).strip()
            and running.proc.poll() is None
            and not _calls_for(fake_dir, "T2.1"),
            f"#35a D MERGE_FAILED 后应保留 NEEDS_HUMAN/隔离区且不封存\n{snapshot()}",
        )
        events = _events(run_dir)
        _assert(
            not _matching_events(events, "human_accept", task_id="T1.1")
            and not _matching_events(events, "merge_completed", task_id="T1.1")
            and not _changelog_entries(run_dir),
            f"#35a D 合并失败不应产生 human_accept/merge/changelog：{events[-8:]!r}",
        )
        _git(project, "reset", "--hard", pre_head)
        _assert(
            _git(project, "rev-parse", "HEAD") == pre_head
            and _git(project, "status", "--porcelain") == "",
            "#35a D 清理冲突 main 后工作区应干净",
        )
        second_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": "accept after resolving main conflict",
        }
        _place_json(run_dir, merge_name, second_payload)
        _wait_done(run_dir, merge_name, second_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and tasks.get("T2.1", {}).get("status") == "DONE"
            and _state_human_accept(final_state, "T1.1")
            and (run_dir / "quarantine" / "T1.1").is_dir(),
            f"#35a D 修复冲突后 accept 未使任务 DONE/保留隔离区\n{snapshot()}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="T1.1",
            decision="accept",
            reason=second_payload["reason"],
        )
        human_event = _require_event(
            events, "human_accept", task_id="T1.1", reason=second_payload["reason"]
        )
        merge_event = _require_event(events, "merge_completed", task_id="T1.1", human_accept=True)
        _assert(
            human_event.get("merged") is True and bool(human_event.get("commit")),
            f"#35a D human_accept 事件字段异常：{human_event!r}",
        )
        merge_sha = str(merge_event.get("commit") or "")
        _assert(
            human_event.get("commit") == merge_sha and _merge_parent_count(project, merge_sha) >= 2,
            f"#35a D 合并提交不是 --no-ff：{merge_sha}",
        )
        _require_event(events, "changelog_appended", task_id="T1.1", status="HUMAN_ACCEPT")
        _assert(
            "bad-35a-d-3" in _git(project, "show", f"{merge_sha}:src/app.py")
            and "lib-35a-d" in _git(project, "show", "HEAD:src/lib.py"),
            "#35a D accept 合并内容异常",
        )
        _assert(
            tc01_before == 3
            and _probe_count(counter, "TC-01") == 3
            and _probe_count(counter, "TC-02") == 1,
            f"#35a D accept 不得重跑探针：before={tc01_before} records={_probe_records(counter)!r}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#35a D accept 不得重跑 harness：{_fake_calls(fake_dir)!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a D manifest.sealed_at 为空：{final_manifest!r}",
        )
        rejected_payload = _safe_json(rejected / merge_name)
        _assert(
            rejected_payload == first_payload
            and (rejected / f"{merge_name[:-5]}.reason.json").is_file(),
            f"#35a D rejected/{merge_name} 应保留第一次被拒命令及 reason",
        )
        reason = _safe_json(rejected / f"{merge_name[:-5]}.reason.json")
        _assert(reason is not None, f"#35a D 缺少 {merge_name[:-5]}.reason.json")
        _reason_fields(reason, merge_name, "MERGE_FAILED")
        _assert(
            _safe_json(done / merge_name) == second_payload,
            f"#35a D done/{merge_name} 应保存复用幂等键后的新命令",
        )
        for name in (merge_name,):
            _assert((done / name).is_file(), f"#35a D 缺少 done/{name}")
        _assert_consistency(run_dir, final_state)
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_e(root: Path, base_url: str) -> None:
    """Two NEEDS_HUMAN -> global paused; adjudicate stays paused until resume."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-e", base_url, "paused_two", "#35A-E", "two needs human paused", "se35a-e"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "paused"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and _task_map(item).get("T2.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and len(_attempts(_task_map(item).get("T2.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and (run_dir / "quarantine" / "T2.1").is_dir()
                and not _calls_for(fake_dir, "T3.1")
                and running.proc.poll() is None
            ),
            90,
            "#35a E 双 NEEDS_HUMAN 未触发全局 paused 或下游被误派发",
            snapshot,
        )
        t3 = _task_map(state).get("T3.1") or {}
        _assert(
            t3.get("status") != "DONE"
            and _probe_count(counter, "TC-01") == 3
            and _probe_count(counter, "TC-02") == 3
            and _probe_count(counter, "TC-03") == 0,
            f"#35a E paused 时 T3.1/探针状态异常：T3={t3!r} probes={_probe_records(counter)!r}",
        )
        events = _events(run_dir)
        paused_event = _require_event(
            events, "run_status_changed", to="paused", needs_human_count=2
        )
        _assert(bool(paused_event), "#35a E 缺少 needs_human_count=2 的 paused 事件")
        quarantined = _matching_events(events, "quarantine_created")
        _assert(
            {event.get("task_id") for event in quarantined} == {"T1.1", "T2.1"},
            f"#35a E 隔离区事件异常：{quarantined!r}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not str(manifest.get("sealed_at") or "").strip() and running.proc.poll() is None,
            f"#35a E paused 时不应封存或退出\n{snapshot()}",
        )

        accept_name = "00000000-0000-4000-8439-000000000001.json"
        accept_reason = "accept T1.1 while globally paused"
        accept_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": accept_reason,
        }
        _place_json(run_dir, accept_name, accept_payload)
        _wait_done(run_dir, accept_name, accept_payload, snapshot, 20)
        _wait_state(
            run_dir,
            lambda item: (
                _task_map(item).get("T1.1", {}).get("status") == "DONE"
                and _state_human_accept(item, "T1.1")
                and item.get("status") == "paused"
                and running.proc.poll() is None
            ),
            30,
            "#35a E paused 中 accept T1.1 未改状态或未保持 paused",
            snapshot,
        )
        time.sleep(1.2)
        settled = _safe_json(run_dir / "state.json") or {}
        _assert(
            settled.get("status") == "paused"
            and _task_map(settled).get("T1.1", {}).get("status") == "DONE"
            and _task_map(settled).get("T2.1", {}).get("status") == "NEEDS_HUMAN"
            and (run_dir / "quarantine" / "T1.1").is_dir()
            and (run_dir / "quarantine" / "T2.1").is_dir()
            and not _calls_for(fake_dir, "T3.1")
            and not any(ticket.get("status") == "RUNNING" for ticket in _tickets(settled))
            and not str(
                (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or ""
            ).strip()
            and running.proc.poll() is None,
            f"#35a E paused 中裁决后不应自动恢复派发/解除 paused\n{snapshot()}",
        )

        resume_name = "00000000-0000-4000-8439-000000000002.json"
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name, resume_payload, snapshot, 15)
        resumed = _wait_state(
            run_dir,
            lambda item: (
                _task_map(item).get("T3.1", {}).get("status") == "DONE"
                and _task_map(item).get("T2.1", {}).get("status") == "NEEDS_HUMAN"
                and item.get("status") == "needs_human"
                and running.proc.poll() is None
            ),
            60,
            "#35a E 显式 resume 后下游 T3.1 未派发完成或未回到 needs_human",
            snapshot,
        )
        _assert(
            _attempts(_task_map(resumed).get("T3.1"))[-1].get("outcome") == "PASS"
            and [call.get("attempt") for call in _calls_for(fake_dir, "T3.1")] == [1]
            and _probe_count(counter, "TC-01") == 3
            and _probe_count(counter, "TC-03") == 1
            and (run_dir / "quarantine" / "T1.1").is_dir()
            and (run_dir / "quarantine" / "T2.1").is_dir()
            and not str(
                (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or ""
            ).strip()
            and running.proc.poll() is None,
            f"#35a E resume 后状态/探针/隔离区异常\n{snapshot()}",
        )

        reject_name = "00000000-0000-4000-8439-000000000003.json"
        reject_reason = "reject remaining needs human T2.1"
        reject_payload = {
            "type": "adjudicate",
            "task_id": "T2.1",
            "decision": "reject",
            "reason": reject_reason,
        }
        _place_json(run_dir, reject_name, reject_payload)
        _wait_done(run_dir, reject_name, reject_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 40, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and tasks.get("T3.1", {}).get("status") == "DONE"
            and tasks.get("T2.1", {}).get("status") == "FAILED"
            and (run_dir / "quarantine" / "T1.1").is_dir()
            and not (run_dir / "quarantine" / "T2.1").exists(),
            f"#35a E reject T2.1 后任务/隔离区异常：{tasks!r}\n{snapshot()}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="T1.1",
            decision="accept",
            reason=accept_reason,
        )
        _require_event(
            events, "adjudication_received", task_id="T2.1", decision="reject", reason=reject_reason
        )
        _require_event(events, "human_accept", task_id="T1.1", reason=accept_reason)
        _assert(
            not _matching_events(events, "human_accept", task_id="T2.1"),
            f"#35a E reject 的 T2.1 不应有 human_accept 事件：{events!r}",
        )
        _require_event(events, "run_failed")
        entries = _changelog_entries(run_dir)
        _assert(
            [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["HUMAN_ACCEPT"]
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T3.1"]
            == ["SUCCESS"]
            and not any(entry.get("task_id") == "T2.1" for entry in entries),
            f"#35a E changelog 条目异常：{entries!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a E failed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        for name in (accept_name, resume_name, reject_name):
            _assert((done / name).is_file(), f"#35a E 缺少 done/{name}\n{snapshot()}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_f(root: Path, base_url: str) -> None:
    """Retry re-exhausts: NEEDS_HUMAN again with old attempts preserved."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-f", base_url, "retry_exhaust", "#35A-F", "retry exhaust", "se35a-f"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            60,
            "#35a F T1.1 首次耗尽未进入 NEEDS_HUMAN/隔离区",
            snapshot,
        )
        old_t1 = _task_map(state)["T1.1"]
        old_attempts = copy.deepcopy(_attempts(old_t1))
        old_ticket_ids = [ticket.get("id") for ticket in _coding_tickets(state, "T1.1")]
        retry_name = "00000000-0000-4000-8440-000000000001.json"
        retry_reason = "second human retry reason 35a"
        retry_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "retry",
            "reason": retry_reason,
        }
        _place_json(run_dir, retry_name, retry_payload)
        _wait_done(run_dir, retry_name, retry_payload, snapshot, 20)
        final_state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 6
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            90,
            "#35a F retry 后再次耗尽未回到 NEEDS_HUMAN/隔离区",
            snapshot,
        )
        t1 = _task_map(final_state)["T1.1"]
        new_attempts = _attempts(t1)
        _assert(
            t1.get("attempt") == 3
            and len(new_attempts) == 6
            and _attempt_core(new_attempts[:3]) == _attempt_core(old_attempts)
            and [record.get("attempt_no") for record in new_attempts] == [1, 2, 3, 4, 5, 6]
            and all(record.get("outcome") != "PASS" for record in new_attempts),
            f"#35a F 再次耗尽后 T1.1 状态/历史异常：{t1!r}\n{snapshot()}",
        )
        tickets_t1 = _coding_tickets(final_state, "T1.1")
        ids = {ticket.get("id") for ticket in tickets_t1}
        _assert(
            len(tickets_t1) == 6
            and sorted(ticket.get("attempt_no") for ticket in tickets_t1) == [1, 2, 3, 4, 5, 6]
            and len(ids) == 6
            and set(old_ticket_ids).issubset(ids),
            f"#35a F 再次耗尽后 T1.1 票集合异常：{tickets_t1!r}",
        )
        stale_old = [
            ticket
            for ticket in tickets_t1
            if int(ticket.get("attempt_no") or 0) < 6 and ticket.get("status") == "NEEDS_HUMAN"
        ]
        _assert(
            not stale_old,
            f"#35a F retry 后旧执行票仍残留 NEEDS_HUMAN：{stale_old!r}",
        )
        blobs = _prior_evidence_blobs(final_state, "T1.1", 4)
        _assert(
            blobs and any(retry_reason in json.dumps(blob, ensure_ascii=False) for blob in blobs),
            f"#35a F 人工 retry reason 未注入第 4 次尝试 prior_evidence：{blobs!r}",
        )
        calls_t1 = _calls_for(fake_dir, "T1.1")
        _assert(
            [call.get("attempt") for call in calls_t1] == [1, 2, 3, 4, 5, 6]
            and not _calls_for(fake_dir, "T2.1")
            and _probe_count(counter, "TC-01") == 6
            and _probe_count(counter, "TC-02") == 0,
            f"#35a F 再次耗尽调用/探针异常：calls={_fake_calls(fake_dir)!r} "
            f"probes={_probe_records(counter)!r}",
        )
        _assert(
            (run_dir / "quarantine" / "T1.1" / "src" / "app.py").is_file()
            and "bad-35a-f-6" in _safe_text(run_dir / "quarantine" / "T1.1" / "src" / "app.py"),
            f"#35a F 再次耗尽后隔离区内容异常：{run_dir / 'quarantine' / 'T1.1'}",
        )
        events = _events(run_dir)
        _require_event(
            events, "adjudication_received", task_id="T1.1", decision="retry", reason=retry_reason
        )
        _assert(
            not _matching_events(events, "human_accept")
            and not _matching_events(events, "merge_completed")
            and not _changelog_entries(run_dir),
            f"#35a F 再次耗尽不应产生 human_accept/merge/changelog：{events[-8:]!r}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not str(manifest.get("sealed_at") or "").strip() and running.proc.poll() is None,
            f"#35a F needs_human 时不应封存或退出\n{snapshot()}",
        )
        _assert_consistency(run_dir, final_state)
        _assert((done / retry_name).is_file(), f"#35a F 缺少 done/{retry_name}\n{snapshot()}")

        accept_name = "00000000-0000-4000-8440-000000000002.json"
        accept_reason = "accept after retry re-exhaust 35a"
        accept_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": accept_reason,
        }
        _place_json(run_dir, accept_name, accept_payload)
        _wait_done(run_dir, accept_name, accept_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 70, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and tasks.get("T2.1", {}).get("status") == "DONE"
            and (run_dir / "quarantine" / "T1.1").is_dir(),
            f"#35a F re-exhaust 后 accept 未使任务 DONE/保留隔离区：{tasks!r}\n{snapshot()}",
        )
        stale_final = [
            ticket
            for ticket in _tickets_for_task(final_state, "T1.1")
            if ticket.get("status") == "NEEDS_HUMAN"
        ]
        _assert(
            not stale_final,
            f"#35a F retry re-exhaust 后 accept 仍残留 NEEDS_HUMAN 执行票：{stale_final!r}",
        )
        _assert(
            _probe_count(counter, "TC-01") == 6
            and _probe_count(counter, "TC-02") == 1
            and [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3, 4, 5, 6]
            and [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1],
            f"#35a F accept 后调用/探针异常：calls={_fake_calls(fake_dir)!r} "
            f"probes={_probe_records(counter)!r}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="T1.1",
            decision="accept",
            reason=accept_reason,
        )
        _require_event(events, "human_accept", task_id="T1.1", reason=accept_reason)
        _require_event(events, "merge_completed", task_id="T1.1", human_accept=True)
        _require_event(events, "changelog_appended", task_id="T1.1", status="HUMAN_ACCEPT")
        entries = _changelog_entries(run_dir)
        _assert(
            [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["HUMAN_ACCEPT"]
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T2.1"]
            == ["SUCCESS"],
            f"#35a F accept 后 changelog 条目异常：{entries!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a F accept 后 manifest.sealed_at 为空：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        for name in (retry_name, accept_name):
            _assert((done / name).is_file(), f"#35a F 缺少 done/{name}\n{snapshot()}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_g(root: Path, base_url: str) -> None:
    """Reject T1 while independent T2.1 ticket is RUNNING: no post-seal writes."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-g", base_url, "reject_running", "#35A-G", "reject while other running", "se35a-g"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and _task_running(item, "T2.1", 1)
                and (fake_dir / "started-T2.1-a1").is_file()
                and running.proc.poll() is None
            ),
            90,
            "#35a G T1.1 NEEDS_HUMAN + 独立 T2.1 RUNNING 窗口未出现",
            snapshot,
        )
        _assert(
            _task_map(state).get("T3.1", {}).get("status") != "DONE"
            and _probe_count(counter, "TC-01") == 3
            and _probe_count(counter, "TC-02") == 0,
            f"#35a G 窗口状态异常\n{snapshot()}",
        )
        reject_name = "00000000-0000-4000-8441-000000000001.json"
        reject_reason = "reject T1 while T2 ticket running"
        reject_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "reject",
            "reason": reject_reason,
        }
        _place_json(run_dir, reject_name, reject_payload)
        (fake_dir / "release-T2.1-a1").write_text("go", encoding="utf-8")
        _wait_done(run_dir, reject_name, reject_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 30, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "FAILED"
            and tasks.get("T3.1", {}).get("status") == "BLOCKED"
            and final_state.get("status") == "failed",
            f"#35a G reject 后目标/下游/run 状态异常：{tasks!r}\n{snapshot()}",
        )
        _assert(
            tasks.get("T2.1", {}).get("status") not in {"RUNNING", "DONE"},
            f"#35a G reject 后 T2.1 任务不应 RUNNING/DONE：{tasks.get('T2.1')!r}\n{snapshot()}",
        )
        running_tickets = [
            ticket.get("id")
            for ticket in _tickets(final_state)
            if ticket.get("status") == "RUNNING"
        ]
        t2_tickets = _tickets_for_task(final_state, "T2.1")
        _assert(
            not running_tickets
            and not any(ticket.get("status") in {"RUNNING", "DONE"} for ticket in t2_tickets),
            f"#35a G 终态仍存在 RUNNING 票或 T2.1 票被置 DONE："
            f"running={running_tickets!r} T2={t2_tickets!r}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="T1.1",
            decision="reject",
            reason=reject_reason,
        )
        _require_event(events, "run_status_changed", to="failed")
        failed_event = _assert_no_post_seal_writes(run_dir, final_state, events)
        _assert(
            failed_event.get("phase") == "human_reject"
            and isinstance(failed_event.get("failed_at"), str)
            and bool(failed_event["failed_at"].strip()),
            f"#35a G run_failed 事件缺少 phase=human_reject/failed_at：{failed_event!r}",
        )
        _assert(
            not _matching_events(events, "merge_completed", task_id="T2.1")
            and not any(entry.get("task_id") == "T2.1" for entry in _changelog_entries(run_dir)),
            f"#35a G reject 后不得再合并 T2.1 或写入 T2.1 changelog：{events[-10:]!r}",
        )
        _assert(
            not (run_dir / "quarantine" / "T1.1").exists()
            and not _matching_events(events, "human_accept"),
            f"#35a G reject 后应丢弃目标隔离区且无 human_accept\n{snapshot()}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a G failed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert((done / reject_name).is_file(), f"#35a G 缺少 done/{reject_name}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_h(root: Path, base_url: str) -> None:
    """Empty/unchanged quarantine accept is rejected MERGE_FAILED."""
    work, fake_dir, counter, running, run_dir = _launch(
        root, "run-h", base_url, "empty", "#35A-H", "empty quarantine accept", "se35a-h"
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and running.proc.poll() is None
            ),
            60,
            "#35a H T1.1 空改动耗尽未进入 NEEDS_HUMAN/隔离区",
            snapshot,
        )
        del state
        project = run_dir / "project"
        quarantine = run_dir / "quarantine" / "T1.1"
        _assert(
            _git(quarantine, "status", "--porcelain") == "",
            f"#35a H 隔离区应为空改动：{_git(quarantine, 'status', '--porcelain')!r}",
        )
        _assert(
            _probe_count(counter, "TC-01") == 3 and not _calls_for(fake_dir, "T2.1"),
            f"#35a H 耗尽调用/探针异常：calls={_fake_calls(fake_dir)!r} "
            f"probes={_probe_records(counter)!r}",
        )
        marker_sha = _commit_on_main(
            project, "src/main_marker.txt", "marker-35a-h\n", "chore: advance main 35a-h"
        )
        accept_name = "00000000-0000-4000-8442-000000000001.json"
        accept_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "accept",
            "reason": "accept empty quarantine must fail",
        }
        _place_json(run_dir, accept_name, accept_payload)
        _wait_rejected(run_dir, accept_name, accept_payload, "MERGE_FAILED", snapshot, 20)
        after = _safe_json(run_dir / "state.json") or {}
        events = _events(run_dir)
        _assert(
            _task_map(after).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
            and quarantine.is_dir()
            and after.get("status") == "needs_human"
            and not _state_human_accept(after, "T1.1")
            and not str(
                (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or ""
            ).strip()
            and running.proc.poll() is None
            and not _calls_for(fake_dir, "T2.1"),
            f"#35a H 空隔离区 accept 被拒后状态异常\n{snapshot()}",
        )
        _assert(
            _git(project, "rev-parse", "HEAD") == marker_sha
            and not _matching_events(events, "human_accept")
            and not _matching_events(events, "merge_completed")
            and not _matching_events(events, "changelog_appended")
            and not _changelog_entries(run_dir)
            and _probe_count(counter, "TC-01") == 3,
            f"#35a H 空隔离区 accept 不得伪造合并/human_accept/changelog：{events[-8:]!r}",
        )
        _assert(
            (rejected / accept_name).is_file() and not (done / accept_name).exists(),
            f"#35a H 空隔离区 accept 应在 rejected/\n{snapshot()}",
        )
        reject_name = "00000000-0000-4000-8442-000000000002.json"
        reject_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "reject",
            "reason": "reject empty quarantine task",
        }
        _place_json(run_dir, reject_name, reject_payload)
        _wait_done(run_dir, reject_name, reject_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 40, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("T1.1", {}).get("status") == "FAILED"
            and tasks.get("T2.1", {}).get("status") == "BLOCKED"
            and not quarantine.exists(),
            f"#35a H 收尾 reject 后状态异常：{tasks!r}\n{snapshot()}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a H failed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_i(root: Path, base_url: str) -> None:
    """Retry while paused mutates state but does not dispatch until resume."""
    work, fake_dir, counter, running, run_dir = _launch(
        root,
        "run-i",
        base_url,
        "retry_paused",
        "#35A-I",
        "retry while paused then resume",
        "se35a-i",
    )
    del work
    snapshot = lambda: _snapshot(run_dir, running)  # noqa: E731
    control = run_dir / "control"
    done = control / "done"
    try:
        state = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "paused"
                and _task_map(item).get("T1.1", {}).get("status") == "NEEDS_HUMAN"
                and _task_map(item).get("T2.1", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("T1.1"))) == 3
                and len(_attempts(_task_map(item).get("T2.1"))) == 3
                and (run_dir / "quarantine" / "T1.1").is_dir()
                and (run_dir / "quarantine" / "T2.1").is_dir()
                and running.proc.poll() is None
            ),
            90,
            "#35a I 双 NEEDS_HUMAN 未进入 paused",
            snapshot,
        )
        old_t1_attempts = copy.deepcopy(_attempts(_task_map(state)["T1.1"]))
        old_t2_attempts = copy.deepcopy(_attempts(_task_map(state)["T2.1"]))
        old_t1_ids = {ticket.get("id") for ticket in _coding_tickets(state, "T1.1")}
        retry1_name = "00000000-0000-4000-8443-000000000001.json"
        retry1_reason = "retry T1 while globally paused 35a"
        retry1_payload = {
            "type": "adjudicate",
            "task_id": "T1.1",
            "decision": "retry",
            "reason": retry1_reason,
        }
        _place_json(run_dir, retry1_name, retry1_payload)
        _wait_done(run_dir, retry1_name, retry1_payload, snapshot, 20)
        retried = _wait_state(
            run_dir,
            lambda item: (
                item.get("status") == "paused"
                and _task_map(item).get("T1.1", {}).get("status") in {"READY", "TODO"}
                and _task_map(item).get("T1.1", {}).get("attempt") == 0
                and not (run_dir / "quarantine" / "T1.1").exists()
                and _task_map(item).get("T2.1", {}).get("status") == "NEEDS_HUMAN"
                and running.proc.poll() is None
            ),
            30,
            "#35a I paused 中 retry T1 未改状态或未保持 paused",
            snapshot,
        )
        stale_t1 = [
            ticket
            for ticket in _tickets_for_task(retried, "T1.1")
            if ticket.get("id") in old_t1_ids and ticket.get("status") == "NEEDS_HUMAN"
        ]
        _assert(
            not stale_t1,
            f"#35a I paused 中 retry 后旧执行票仍残留 NEEDS_HUMAN：{stale_t1!r}",
        )
        _require_event(
            _events(run_dir),
            "adjudication_received",
            task_id="T1.1",
            decision="retry",
            reason=retry1_reason,
        )
        _assert_consistency(run_dir, retried)
        time.sleep(1.2)
        settled = _safe_json(run_dir / "state.json") or {}
        _assert(
            settled.get("status") == "paused"
            and _task_map(settled).get("T1.1", {}).get("status") in {"READY", "TODO"}
            and _calls_for(fake_dir, "T1.1")[-1].get("attempt") == 3
            and not any(ticket.get("status") == "RUNNING" for ticket in _tickets(settled))
            and (run_dir / "quarantine" / "T2.1").is_dir()
            and not str(
                (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") or ""
            ).strip()
            and running.proc.poll() is None,
            f"#35a I retry while paused 后未显式 resume 不应派发\n{snapshot()}",
        )
        resume_name = "00000000-0000-4000-8443-000000000002.json"
        resume_payload = {"type": "resume"}
        _place_json(run_dir, resume_name, resume_payload)
        _wait_done(run_dir, resume_name, resume_payload, snapshot, 15)
        resumed = _wait_state(
            run_dir,
            lambda item: (
                _task_map(item).get("T1.1", {}).get("status") == "DONE"
                and _task_map(item).get("T2.1", {}).get("status") == "NEEDS_HUMAN"
                and item.get("status") == "needs_human"
                and running.proc.poll() is None
            ),
            60,
            "#35a I resume 后 T1.1 未完成或 run 未回到 needs_human",
            snapshot,
        )
        t1 = _task_map(resumed)["T1.1"]
        t1_attempts = _attempts(t1)
        _assert(
            t1.get("attempt") == 1
            and len(t1_attempts) == 4
            and _attempt_core(t1_attempts[:3]) == _attempt_core(old_t1_attempts)
            and [record.get("attempt_no") for record in t1_attempts] == [1, 2, 3, 4]
            and t1_attempts[-1].get("outcome") == "PASS"
            and [call.get("attempt") for call in _calls_for(fake_dir, "T1.1")] == [1, 2, 3, 4]
            and _probe_count(counter, "TC-01") == 4
            and _probe_count(counter, "TC-02") == 3
            and not any(
                ticket.get("status") == "NEEDS_HUMAN"
                for ticket in _tickets_for_task(resumed, "T1.1")
            )
            and not (run_dir / "quarantine" / "T1.1").exists()
            and (run_dir / "quarantine" / "T2.1").is_dir(),
            f"#35a I resume 后 T1.1 重试结果异常：{t1!r}\n{snapshot()}",
        )
        blobs_t1 = _prior_evidence_blobs(resumed, "T1.1", 4)
        _assert(
            blobs_t1
            and any(retry1_reason in json.dumps(blob, ensure_ascii=False) for blob in blobs_t1),
            f"#35a I T1 retry reason 未注入 prior_evidence：{blobs_t1!r}",
        )
        retry2_name = "00000000-0000-4000-8443-000000000003.json"
        retry2_reason = "retry T2 after resume 35a"
        retry2_payload = {
            "type": "adjudicate",
            "task_id": "T2.1",
            "decision": "retry",
            "reason": retry2_reason,
        }
        _place_json(run_dir, retry2_name, retry2_payload)
        _wait_done(run_dir, retry2_name, retry2_payload, snapshot, 20)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 60, snapshot)
        tasks = _task_map(final_state)
        t2 = tasks.get("T2.1") or {}
        t2_attempts = _attempts(t2)
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE"
            and t2.get("status") == "DONE"
            and t2.get("attempt") == 1
            and len(t2_attempts) == 4
            and _attempt_core(t2_attempts[:3]) == _attempt_core(old_t2_attempts)
            and [record.get("attempt_no") for record in t2_attempts] == [1, 2, 3, 4]
            and t2_attempts[-1].get("outcome") == "PASS",
            f"#35a I T2.1 重试完成状态异常：{t2!r}\n{snapshot()}",
        )
        _assert(
            [call.get("attempt") for call in _calls_for(fake_dir, "T2.1")] == [1, 2, 3, 4]
            and _probe_count(counter, "TC-01") == 4
            and _probe_count(counter, "TC-02") == 4
            and not (run_dir / "quarantine" / "T1.1").exists()
            and not (run_dir / "quarantine" / "T2.1").exists()
            and not any(ticket.get("status") == "NEEDS_HUMAN" for ticket in _tickets(final_state)),
            f"#35a I 最终调用/探针/隔离区/旧票状态异常：{_fake_calls(fake_dir)!r} "
            f"{_probe_records(counter)!r}\n{snapshot()}",
        )
        blobs_t2 = _prior_evidence_blobs(final_state, "T2.1", 4)
        _assert(
            blobs_t2
            and any(retry2_reason in json.dumps(blob, ensure_ascii=False) for blob in blobs_t2),
            f"#35a I T2 retry reason 未注入 prior_evidence：{blobs_t2!r}",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="T1.1",
            decision="retry",
            reason=retry1_reason,
        )
        _require_event(
            events,
            "adjudication_received",
            task_id="T2.1",
            decision="retry",
            reason=retry2_reason,
        )
        _assert(
            not _matching_events(events, "human_accept"),
            f"#35a I retry 完成不应产生 human_accept：{events!r}",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["SUCCESS"]
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T2.1"]
            == ["SUCCESS"],
            f"#35a I retry 完成 changelog 异常：{entries!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35a I manifest.sealed_at 为空：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        for name in (retry1_name, resume_name, retry2_name):
            _assert((done / name).is_file(), f"#35a I 缺少 done/{name}\n{snapshot()}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def main() -> int:
    _assert(UV is not None, "#35a 找不到 uv，无法启动 se run")
    global _REVIEWER_PROMPT
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        _REVIEWER_PROMPT = prompt_path.read_text(encoding="utf-8-sig")
    provider = FakeProvider(_REVIEWER_PROMPT)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    root = Path(tempfile.mkdtemp(prefix="se-verify-35a-"))
    try:
        _scenario_a(root, base_url)
        _scenario_b(root, base_url)
        _scenario_c(root, base_url)
        _scenario_d(root, base_url)
        _scenario_e(root, base_url)
        _scenario_f(root, base_url)
        _scenario_g(root, base_url)
        _scenario_h(root, base_url)
        _scenario_i(root, base_url)
        print(
            f"OK #35a adjudicate "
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
