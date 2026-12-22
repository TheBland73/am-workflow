#!/usr/bin/env python3
"""#35b 验收：文档票规划重试、C 校验与人工裁决（accept / reject / retry）。

本脚本由不实现该票的一方编写（D-098），全程离线，只经公开 CLI
``uv run --project <worktree> se run``（常驻模式，内部调用公开入口
``se.run(..., wait_for_control=True)``）、控制文件与磁盘产物断言。

覆盖点：
1. 规划流尝试循环：文档 / 讨论票 C 校验失败按 retry_limit=3 重试，记录
   attempts/tickets/events，outcome=FAIL_CONTRACT、票 FAILED；耗尽后任务与
   最后一次失败票 NEEDS_HUMAN、进程存活且未封存、不产生隔离区；独立规划分支
   继续运行。
2. 文档票 accept：产物未过 C 校验（缺 frontmatter 字段、P-TASK 锚点不存在）
   时命令进 rejected/ 并写 DOC_VALIDATION_FAILED，任务保持 NEEDS_HUMAN 且
   state/events/changelog 无变更；人修复 ``artifacts/<name>.md`` 后复用同一
   文件名提交成功：任务 DONE、下游解锁、state 记 human_accept、事件含
   adjudication_received/human_accept(merged=false)/run_status_changed，无
   merge_completed/changelog_appended、无 git 提交、无文档 changelog 行，
   run 继续到 completed 并封存。
3. 文档票 reject：任务 FAILED、下游 BLOCKED、run failed 且
   ``run_failed.phase=human_reject``、封存、常驻退出、封存后无写入。
4. 文档 / 讨论票 retry：attempt 归零、旧 attempts 保留、下一尝试编号
   ``len(attempts)+1``、人工理由注入 prior_evidence、旧 NEEDS_HUMAN 票结算；
   重入规划成功可完成 run，再次耗尽回到 NEEDS_HUMAN（attempts 1..6、
   attempt=3）；双 NEEDS_HUMAN 触发 paused 锁存，暂停中 accept/retry 只改
   状态不派发，显式 resume 后才继续。
5. done/ rejected 幂等键行为保持：被拒文件名可复用；done/ 同名重复待处理命令
   被跳过且不覆盖 done/ 内容、不产生额外事件或状态变更。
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
BODIES = ticket_15e.BODIES
_REVIEWER_PROMPT = ""

_MARKERS = {
    "#35B-A": "A",
    "#35B-B": "B",
    "#35B-C": "C",
    "#35B-D": "D",
    "#35B-E": "E",
    "#35B-F": "F",
    "#35B-G": "G",
    "#35B-H": "H",
    "#35B-I": "I",
}

#: scenario -> artifact -> invalid attempts count (provider call index <= count).
#: For ``discussion.md`` the count applies to speech requests: a failing
#: attempt aborts on its first invalid pm-R1 speech, so 999 gives one failed
#: request per attempt and 3 gives three failed pm-R1 requests before a4's
#: three valid speeches (indices 4..6).
_BAD_COUNTS: dict[str, dict[str, int]] = {
    "A": {"design.md": 999},
    "B": {"task.md": 999},
    "C": {"discussion.md": 999},
    "D": {"discussion.md": 3},
    "E": {"design.md": 999},
    "F": {"design.md": 3, "test.md": 3},
    "G": {"discussion.md": 999},
    "H": {"design.md": 999},
    "I": {"design.md": 999},
}

#: Invalid speech payload for discussion requests that must fail C validation.
_INVALID_SPEECH: dict[str, object] = {
    "claim": "",
    "evidence": [],
    "risk": "",
    "response_to": None,
    "stop": False,
}

FAKE_CLAUDE = r"""
import json
import os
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
    raise SystemExit("fake claude: missing input package")


package = _package()
ticket = package.get("ticket") or package.get("ticket_data") or {}
task_id = str(ticket.get("task_id") or "")
attempt = int(ticket.get("attempt_no") or 0)
ticket_id = str(ticket.get("id") or "")
fake_dir = Path(os.environ["SE35B_FAKE_DIR"])
fake_dir.mkdir(parents=True, exist_ok=True)
with (fake_dir / "calls.ndjson").open("a", encoding="utf-8") as handle:
    handle.write(
        json.dumps(
            {"task_id": task_id, "attempt": attempt, "ticket_id": ticket_id},
            ensure_ascii=False,
        )
        + "\n"
    )
target = Path("src/app.py")
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text("# GOOD-35B\nVALUE = 'GOOD-35B'\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": f"35b fake CLI {ticket_id}",
}
Path(package["result_path"]).write_text(
    json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
)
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


def _requested_artifact(text: str) -> str:
    for pattern in (
        r'"artifact"\s*:\s*"([A-Za-z0-9_.-]+\.md)"',
        r"请产出\s*([A-Za-z0-9_.-]+\.md)",
    ):
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    matches = [artifact for _, artifact, *_ in DOC_PLANNING if artifact in text]
    if len(matches) == 1:
        return matches[0]
    return ""


def _is_review(system: str, user: str) -> bool:
    combined = f"{system}\n{user}"
    if '"verdict"' in combined:
        return True
    if _REVIEWER_PROMPT and _REVIEWER_PROMPT.strip() in system.strip():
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
                    "item": "35b-doc-adjudicate",
                    "status": "PASSED",
                    "evidence": "offline fake provider",
                }
            ],
        },
        ensure_ascii=False,
    )


def _entry(artifact: str) -> tuple[str, str, str, str, list[str]]:
    for task_id, item_artifact, doc_id, role, deps in PLANNING:
        if item_artifact == artifact:
            return task_id, artifact, doc_id, role, list(deps)
    raise KeyError(artifact)


def _valid_doc(artifact: str) -> str:
    _task_id, _artifact, doc_id, role, deps = _entry(artifact)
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
        f"<!-- offline-fake-35b: {artifact} -->\n\n"
        f"{BODIES[artifact]}"
    )


def _invalid_frontmatter(artifact: str) -> str:
    lines = _valid_doc(artifact).splitlines()
    filtered = [line for line in lines if not line.startswith(("author_role:", "version:"))]
    return "\n".join(filtered)


def _bad_anchor_task() -> str:
    return _valid_doc("task.md").replace("design-section: 1;", "design-section: 9;")


class FakeProvider:
    """OpenAI-compatible offline provider for #35b scenarios."""

    def __init__(self, reviewer_prompt: str) -> None:
        self._lock = threading.Lock()
        self._reviewer_prompt = reviewer_prompt.strip()
        self._counters: dict[tuple[str, str], int] = {}
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []
        self._hold_key: tuple[str, str, int] | None = None
        self._hold_started = threading.Event()
        self._hold_release = threading.Event()

    def count(self, scenario: str, artifact: str) -> int:
        with self._lock:
            return self._counters.get((scenario, artifact), 0)

    def counts_snapshot(self) -> dict[str, int]:
        with self._lock:
            return {f"{key[0]}:{key[1]}": value for key, value in sorted(self._counters.items())}

    def total_planning(self) -> int:
        with self._lock:
            return len(self.planning_requests)

    def total_reviews(self) -> int:
        with self._lock:
            return len(self.review_requests)

    def set_hold(self, scenario: str, artifact: str, index: int) -> None:
        with self._lock:
            self._hold_key = (scenario, artifact, index)
            self._hold_started.clear()
            self._hold_release.clear()

    def hold_started(self) -> bool:
        return self._hold_started.is_set()

    def release_hold(self) -> None:
        self._hold_release.set()

    def clear_hold(self) -> None:
        with self._lock:
            self._hold_key = None
        self._hold_release.set()

    def respond(self, body: dict[str, Any]) -> str:
        system, user = _split_messages(body.get("messages") or [])
        combined = f"{system}\n{user}"
        if _is_review(system, user):
            with self._lock:
                self.review_requests.append(
                    {"model": body.get("model"), "system": system, "user": user}
                )
            return _review_content()
        schema = ticket_15e._extract_schema(system)
        if ticket_15e._is_goal_schema(schema):
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "35b verification"
                ),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            return json.dumps(ticket_15e.review_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            return json.dumps(ticket_15e.author_payload(system, user), ensure_ascii=False)
        scenario = next((value for marker, value in _MARKERS.items() if marker in combined), "A")
        is_discussion = ticket_15e._is_discussion_request(system, user)
        artifact = "discussion.md" if is_discussion else _requested_artifact(combined)
        with self._lock:
            if not artifact:
                doc_count = sum(1 for item in self.planning_requests if item.get("kind") == "doc")
                artifact = DOC_PLANNING[doc_count % len(DOC_PLANNING)][1]
            key = (scenario, artifact)
            index = self._counters.get(key, 0) + 1
            self._counters[key] = index
            bad_limit = _BAD_COUNTS.get(scenario, {}).get(artifact, 0)
            invalid = index <= bad_limit
            self.planning_requests.append(
                {
                    "scenario": scenario,
                    "artifact": artifact,
                    "index": index,
                    "invalid": invalid,
                    "model": body.get("model"),
                    "kind": "discussion" if is_discussion else "doc",
                }
            )
            hold_key = self._hold_key
        if hold_key == (scenario, artifact, index):
            self._hold_started.set()
            if not self._hold_release.wait(timeout=120):
                raise RuntimeError(f"35b provider hold timeout for {scenario}:{artifact}#{index}")
        if is_discussion:
            payload = dict(_INVALID_SPEECH) if invalid else dict(ticket_15e.DISCUSSION_PAYLOAD)
            return json.dumps(payload, ensure_ascii=False)
        content = _invalid_frontmatter(artifact) if invalid else _valid_doc(artifact)
        ticket_15e.remember_proposal(artifact, content)
        payload = {"artifact": artifact, "content": content}
        return json.dumps(payload, ensure_ascii=False)


def _make_handler(provider: FakeProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                body = {}
            try:
                content = provider.respond(body)
                status = 200
                data = json.dumps(
                    {
                        "id": "chatcmpl-35b",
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
                        "usage": {
                            "prompt_tokens": 1,
                            "completion_tokens": 1,
                            "total_tokens": 2,
                        },
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            except Exception as error:  # pragma: no cover - debug escape hatch
                status = 500
                data = json.dumps({"error": f"{type(error).__name__}: {error}"}).encode("utf-8")
            self.send_response(status)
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
                "attempt_limit = 3",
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

    def tail(self, limit: int = 2400) -> str:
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


def _snapshot(
    run_dir: Path | None,
    running: Running | None = None,
    provider: FakeProvider | None = None,
) -> str:
    lines: list[str] = []
    if run_dir is not None:
        state = _safe_json(run_dir / "state.json")
        manifest = _safe_json(run_dir / "manifest.json")
        if state is not None:
            tasks = []
            for item in state.get("tasks") or []:
                if not isinstance(item, dict):
                    continue
                tasks.append(
                    {
                        "id": item.get("id"),
                        "status": item.get("status"),
                        "attempt": item.get("attempt"),
                        "quarantine": item.get("quarantine"),
                        "human_accept": item.get("human_accept"),
                        "attempts": [
                            {
                                "attempt_no": entry.get("attempt_no"),
                                "outcome": entry.get("outcome"),
                                "ticket_ids": entry.get("ticket_ids"),
                                "prior_evidence": bool(entry.get("prior_evidence")),
                            }
                            for entry in item.get("attempts") or []
                            if isinstance(entry, dict)
                        ],
                    }
                )
            tickets = [
                {
                    "id": item.get("id"),
                    "task_id": item.get("task_id"),
                    "attempt_no": item.get("attempt_no"),
                    "status": item.get("status"),
                    "kind": item.get("kind"),
                }
                for item in state.get("tickets") or []
                if isinstance(item, dict)
            ]
            lines.append(
                "STATE "
                + json.dumps(
                    {
                        "status": state.get("status"),
                        "seq": state.get("seq"),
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
                names = sorted(item.name for item in path.iterdir() if item.is_file())
                lines.append(f"{label} {json.dumps(names, ensure_ascii=False)}")
        rejected = control / "rejected"
        if rejected.is_dir():
            reasons: dict[str, Any] = {}
            for item in sorted(rejected.glob("*.reason.json")):
                data = _safe_json(item)
                reasons[item.name] = None if data is None else data.get("code")
            if reasons:
                lines.append("REJECTED_CODES " + json.dumps(reasons, ensure_ascii=False))
    if provider is not None:
        lines.append(
            "PROVIDER_COUNTS " + json.dumps(provider.counts_snapshot(), ensure_ascii=False)
        )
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


def _wait_live(
    run_dir: Path,
    running: Running,
    predicate: Callable[[dict[str, Any]], Any],
    timeout: float,
    message: str,
    snapshot: Callable[[], str],
) -> dict[str, Any]:
    """Wait for *predicate* while the resident must stay alive and unsealed."""
    deadline = time.monotonic() + timeout
    while True:
        state = _safe_json(run_dir / "state.json")
        manifest = _safe_json(run_dir / "manifest.json") or {}
        sealed = isinstance(manifest.get("sealed_at"), str) and bool(
            str(manifest.get("sealed_at")).strip()
        )
        if running.proc.poll() is not None:
            raise AssertionError(
                f"{message}；但常驻进程已提前退出 rc={running.proc.poll()}"
                f"（疑似规划流仍抛错/run failed）\n{snapshot()}"
            )
        if state is not None:
            if state.get("status") == "failed":
                raise AssertionError(f"{message}；但 run 已进入 failed\n{snapshot()}")
            if sealed:
                raise AssertionError(f"{message}；但 run 已提前封存\n{snapshot()}")
            if predicate(state):
                return state
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"{message}（{timeout}s 超时；期望 NEEDS_HUMAN/指定 attempts，"
                f"实际可能仍 running 或未重试）\n{snapshot()}"
            )
        time.sleep(0.05)


def _place_text(run_dir: Path, name: str, text: str) -> None:
    control = run_dir / "control"
    control.mkdir(parents=True, exist_ok=True)
    temp = control / f".{name}.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, control / name)


def _place_json(run_dir: Path, name: str, payload: dict[str, Any]) -> None:
    _place_text(run_dir, name, json.dumps(payload, ensure_ascii=False))


def _write_artifact_disk(run_dir: Path, artifact: str, text: str) -> None:
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    target = artifacts / artifact
    temp = artifacts / f".{artifact}.verify.tmp"
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, target)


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


def _tickets_for_task(state: dict[str, Any] | None, task_id: str) -> list[dict[str, Any]]:
    return [ticket for ticket in _tickets(state) if ticket.get("task_id") == task_id]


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


def _reason_fields(reason: dict[str, Any], name: str, expected_code: str) -> None:
    _assert(
        reason.get("code") == expected_code,
        f"#35b rejected/{name[:-5]}.reason.json code={reason.get('code')!r}，"
        f"期望 {expected_code!r}：{reason!r}",
    )
    message = reason.get("message")
    _assert(
        isinstance(message, str) and bool(message.strip()),
        f"#35b rejected reason.message 为空或非字符串：{reason!r}",
    )
    at = reason.get("at")
    _assert(
        isinstance(at, str) and bool(at.strip()),
        f"#35b rejected reason.at 为空或非字符串：{reason!r}",
    )


def _wait_rejected(
    run_dir: Path,
    running: Running,
    name: str,
    expected: dict[str, Any],
    expected_code: str,
    snapshot: Callable[[], str],
    timeout: float = 20,
) -> dict[str, Any]:
    control = run_dir / "control"
    rejected = control / "rejected"
    reason_path = rejected / f"{name[:-5]}.reason.json"

    def ready() -> bool:
        if running.proc.poll() is not None:
            raise AssertionError(
                f"#35b 等待 rejected/{name}（期望 {expected_code}）时常驻进程退出 "
                f"rc={running.proc.poll()}\n{snapshot()}"
            )
        state = _safe_json(run_dir / "state.json") or {}
        status = state.get("status")
        if status in {"failed", "completed"}:
            raise AssertionError(
                f"#35b 等待 rejected/{name}（期望 {expected_code}）时 run 已进入 {status}"
                f"（疑似误终态）\n{snapshot()}"
            )
        if (
            not (control / name).exists()
            and (control / "done" / name).is_file()
            and not (rejected / name).is_file()
        ):
            raise AssertionError(
                f"#35b 命令 {name} 被错误接受并移入 control/done/，期望 rejected "
                f"code={expected_code}\n{snapshot()}"
            )
        return (
            not (control / name).exists() and (rejected / name).is_file() and reason_path.is_file()
        )

    _wait_for(
        ready,
        timeout,
        f"#35b 命令 {name} 未在 {timeout}s 内被移入 rejected/ 并写 reason"
        f"（期望 code={expected_code}）",
        snapshot,
    )
    raw = _safe_text(rejected / name)
    try:
        loaded = json.loads(raw)
    except ValueError as exc:
        raise AssertionError(f"#35b rejected/{name} 不是合法 JSON：{raw[:200]}") from exc
    _assert(
        loaded == expected,
        f"#35b rejected/{name} 原命令内容改变：{loaded!r} != {expected!r}",
    )
    _assert(not (control / "done" / name).exists(), f"#35b 被拒命令 {name} 不应在 done/")
    reason = _safe_json(reason_path)
    _assert(reason is not None, f"#35b rejected reason 不是 JSON 对象：{reason_path}")
    _reason_fields(reason, name, expected_code)
    return reason


def _wait_done(
    run_dir: Path,
    running: Running,
    name: str,
    payload: dict[str, Any],
    snapshot: Callable[[], str],
    timeout: float = 25,
) -> dict[str, Any]:
    control = run_dir / "control"
    done = control / "done"

    def ready() -> bool:
        if not (control / name).exists() and (done / name).is_file():
            return True
        if running.proc.poll() is not None:
            raise AssertionError(
                f"#35b 等待 done/{name} 时常驻进程已退出 rc={running.proc.poll()}\n{snapshot()}"
            )
        return False

    _wait_for(
        ready,
        timeout,
        f"#35b 命令 {name} 未在 {timeout}s 内被接受并移入 control/done/",
        snapshot,
    )
    loaded = _safe_json(done / name)
    _assert(loaded is not None, f"#35b done/{name} 不是 JSON 对象")
    _assert(loaded == payload, f"#35b done/{name} 未按原样保留命令：{loaded!r} != {payload!r}")
    return loaded


def _wait_pending_gone(
    run_dir: Path, name: str, snapshot: Callable[[], str], timeout: float = 20
) -> None:
    _wait_for(
        lambda: not (run_dir / "control" / name).exists(),
        timeout,
        f"#35b 待处理命令 {name} 未被消费/跳过",
        snapshot,
    )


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
            f"#35b run 终态为 {other}，期望 {expected_status}\n{snapshot()}",
        )
        if sealed and state.get("status") != expected_status:
            raise AssertionError(
                f"#35b run 已封存但状态漂移为 {state.get('status')!r}，期望 {expected_status} "
                f"（封存后仍有状态写入）\n{snapshot()}"
            )
        if state.get("status") == expected_status and sealed:
            if running.proc.poll() is not None:
                break
            _assert(
                time.monotonic() < deadline,
                f"#35b run 已 {expected_status}/sealed 但常驻进程未在 {timeout}s 内退出\n"
                f"{snapshot()}",
            )
            time.sleep(0.05)
            continue
        if running.proc.poll() is not None:
            _assert(
                state.get("status") == expected_status and sealed,
                f"#35b se run 提前退出 rc={running.proc.poll()} 且未 {expected_status}/sealed\n"
                f"{snapshot()}",
            )
            break
        _assert(
            time.monotonic() < deadline,
            f"#35b run 未在 {timeout}s 内进入 {expected_status} 并封存\n{snapshot()}",
        )
        time.sleep(0.05)
    rc = running.proc.wait(timeout=20)
    _assert(rc == 0, f"#35b se run 退出码 {rc}，期望 0\n{running.tail()}")
    return (
        _safe_json(run_dir / "state.json") or state,
        _safe_json(run_dir / "manifest.json") or manifest,
    )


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
            raise AssertionError(f"#35b events.jsonl 第 {index} 行非法 JSON：{line[:160]}") from exc
        _assert(isinstance(item, dict), f"#35b events.jsonl 第 {index} 行不是对象")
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
        f"#35b 缺少事件 {name} {fields!r}；现有事件名："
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
            raise AssertionError(f"#35b changelog.ndjson 第 {index} 行非法 JSON") from exc
        _assert(isinstance(item, dict), f"#35b changelog.ndjson 第 {index} 行不是对象")
        entries.append(item)
    return entries


def _json_contains(value: Any, needle: str) -> bool:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return needle in text


def _assert_no_doc_quarantine(run_dir: Path, state: dict[str, Any], task_id: str) -> None:
    task = _task_map(state).get(task_id) or {}
    _assert(
        not task.get("quarantine"),
        f"#35b 文档票 {task_id} 不应有 quarantine 字段：{task.get('quarantine')!r}",
    )
    for entry in state.get("quarantine") or []:
        _assert(
            task_id not in json.dumps(entry, ensure_ascii=False, default=str),
            f"#35b 文档票 {task_id} 不应进入 state.quarantine：{entry!r}",
        )
    _assert(
        not (run_dir / "quarantine" / task_id).exists(),
        f"#35b 文档票 {task_id} 不应创建隔离区目录",
    )
    _assert(
        not _matching_events(_events(run_dir), "quarantine_created", task_id=task_id),
        f"#35b 文档票 {task_id} 不应产生 quarantine_created 事件",
    )


def _assert_consistency(run_dir: Path, state: dict[str, Any]) -> None:
    _assert(
        run_dir.name == state.get("run_id"),
        f"#35b state.run_id 不匹配：{state.get('run_id')!r}",
    )
    events = _events(run_dir)
    seqs: list[int] = []
    for event in events:
        seq = event.get("seq")
        _assert(
            isinstance(seq, int) and not isinstance(seq, bool) and seq >= 1,
            f"#35b 事件缺少合法 seq：{event!r}",
        )
        _assert(
            isinstance(event.get("event"), str) and event["event"],
            f"#35b 事件缺少 event 名：{event!r}",
        )
        _assert(
            event.get("run_id") == run_dir.name,
            f"#35b 事件 run_id 不匹配：{event!r}",
        )
        seqs.append(seq)
    _assert(seqs == sorted(seqs), f"#35b events.jsonl seq 非单调：{seqs[-20:]!r}")
    state_seq = state.get("seq")
    _assert(
        isinstance(state_seq, int) and (not seqs or state_seq >= seqs[-1]),
        f"#35b state.seq={state_seq!r} 落后于事件末 seq={seqs[-1] if seqs else None!r}",
    )
    manifest = _safe_json(run_dir / "manifest.json") or {}
    _assert(
        manifest.get("run_id") == run_dir.name,
        f"#35b manifest.run_id 不匹配：{manifest.get('run_id')!r}",
    )
    control = run_dir / "control"
    pending = (
        sorted(
            item.name
            for item in control.iterdir()
            if item.is_file() and item.name.endswith(".json")
        )
        if control.is_dir()
        else []
    )
    _assert(not pending, f"#35b control/ 仍滞留待处理命令：{pending!r}")
    running_tickets = [
        item.get("id") for item in _tickets(state) if item.get("status") == "RUNNING"
    ]
    _assert(not running_tickets, f"#35b state 仍存在 RUNNING 票：{running_tickets!r}")


def _assert_no_post_seal_writes(
    run_dir: Path, state: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any]:
    manifest = _safe_json(run_dir / "manifest.json") or {}
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#35b manifest.sealed_at 为空或非字符串：{manifest!r}",
    )
    failed = _require_event(events, "run_failed")
    last = events[-1] if events else {}
    _assert(
        last.get("event") == "run_failed",
        f"#35b manifest.sealed_at 之后仍追加事件：last={last!r}",
    )
    state_seq = int(state.get("seq") or 0)
    failed_seq = int(failed.get("seq") or 0)
    _assert(
        state_seq <= failed_seq,
        f"#35b manifest.sealed_at 之后 state.seq 继续增长：state={state_seq} run_failed={failed_seq}",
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
                f"#35b manifest.sealed_at 之后仍写入 {relative}：mtime_ns={mtime} > {sealed_ns}",
            )
    return failed


def _assert_exhausted_doc(
    state: dict[str, Any],
    task_id: str,
    *,
    attempts_count: int = 3,
    expected_kind: str | None = None,
) -> dict[str, Any]:
    task = _task_map(state).get(task_id)
    _assert(isinstance(task, dict), f"#35b state 缺少任务 {task_id}")
    _assert(
        task.get("status") == "NEEDS_HUMAN",
        f"#35b {task_id} 状态应为 NEEDS_HUMAN：{task.get('status')!r}",
    )
    _assert(
        task.get("attempt") == 3,
        f"#35b {task_id} 预算轮 attempt 应为 3：{task.get('attempt')!r}",
    )
    attempts = _attempts(task)
    _assert(
        [item.get("attempt_no") for item in attempts] == list(range(1, attempts_count + 1)),
        f"#35b {task_id} attempts 编号应为 1..{attempts_count}："
        f"{[item.get('attempt_no') for item in attempts]!r}",
    )
    _assert(
        all(item.get("outcome") == "FAIL_CONTRACT" for item in attempts),
        f"#35b {task_id} 文档 C 校验失败 outcome 应为 FAIL_CONTRACT："
        f"{[item.get('outcome') for item in attempts]!r}",
    )
    tickets = _tickets_for_task(state, task_id)
    _assert(
        [ticket.get("attempt_no") for ticket in tickets] == list(range(1, attempts_count + 1)),
        f"#35b {task_id} 票编号应为 1..{attempts_count}："
        f"{[ticket.get('attempt_no') for ticket in tickets]!r}",
    )
    if expected_kind is not None:
        _assert(
            all(ticket.get("kind") == expected_kind for ticket in tickets),
            f"#35b {task_id} 票 kind 应全为 {expected_kind!r}："
            f"{[ticket.get('kind') for ticket in tickets]!r}",
        )
    expected_statuses = ["FAILED"] * (attempts_count - 1) + ["NEEDS_HUMAN"]
    _assert(
        [ticket.get("status") for ticket in tickets] == expected_statuses,
        f"#35b {task_id} 票状态应为 {expected_statuses!r}："
        f"{[ticket.get('status') for ticket in tickets]!r}",
    )
    for record, ticket in zip(attempts, tickets, strict=False):
        ids = record.get("ticket_ids") or []
        _assert(
            ticket.get("id") in ids,
            f"#35b {task_id} a{record.get('attempt_no')} attempt.ticket_ids 缺少票 "
            f"{ticket.get('id')!r}：{ids!r}",
        )
    return task


def _mutation_view(run_dir: Path, state: dict[str, Any]) -> str:
    tasks = _task_map(state)
    payload = {
        "seq": state.get("seq"),
        "status": state.get("status"),
        "tasks": {
            task_id: {
                key: tasks[task_id].get(key)
                for key in ("status", "attempt", "human_accept", "attempts", "quarantine")
            }
            for task_id in sorted(tasks)
        },
        "tickets": [
            (ticket.get("id"), ticket.get("status"), ticket.get("attempt_no"))
            for ticket in _tickets(state)
        ],
        "events": len(_events(run_dir)),
        "changelog": _changelog_entries(run_dir),
        "sealed_at": (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at"),
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)


def _setup_work(root: Path, name: str, base_url: str) -> tuple[Path, Path, dict[str, str]]:
    work = root / name
    work.mkdir()
    fake_dir = work / "fake-state"
    fake_dir.mkdir()
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    _write_config(work, base_url=base_url, script=script)
    env = _clean_env({"SE35B_FAKE_DIR": str(fake_dir)})
    return work, fake_dir, env


def _launch(
    root: Path,
    name: str,
    base_url: str,
    marker: str,
    idea: str,
    label: str,
) -> tuple[Path, Running, Path]:
    work, fake_dir, env = _setup_work(root, name, base_url)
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
            f"#35b {name} 未找到 run 目录",
            lambda: _snapshot(None, running),
        )
    except BaseException:
        _kill_process_tree(running.proc)
        raise
    return fake_dir, running, run_dir


def _assert_stdout_run_id(running: Running, run_dir: Path) -> None:
    lines = [line.strip() for line in running.stdout().splitlines() if line.strip()]
    _assert(
        bool(lines) and lines[-1] == run_dir.name,
        f"#35b se run 末行未打印 run-id={run_dir.name!r}：{lines[-3:]!r}",
    )


def _snapshotter(
    run_dir: Path, running: Running, provider: FakeProvider | None = None
) -> Callable[[], str]:
    return lambda: _snapshot(run_dir, running, provider)


def _scenario_a(root: Path, base_url: str) -> None:
    """3 attempts fail C validation -> NEEDS_HUMAN/alive; independent branch continues."""
    _, running, run_dir = _launch(
        root,
        "run-a",
        base_url,
        "#35B-A",
        "doc attempt exhaustion",
        "se35b-a",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DESIGN"))) == 3
                and _task_map(item).get("P-TEST", {}).get("status") == "DONE"
                and _task_map(item).get("P-TASK", {}).get("status") == "BLOCKED"
                and not _tickets_for_task(item, "P-TASK")
            ),
            60,
            "#35b A P-DESIGN 应重试 3 次进入 NEEDS_HUMAN、独立分支 P-TEST 继续 DONE、"
            "下游 P-TASK BLOCKED 且常驻存活（当前 main 首次文档失败会抛 RuntimeError 退出）",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-DESIGN", expected_kind="doc")
        tasks = _task_map(state)
        t_test = tasks["P-TEST"]
        _assert(
            [entry.get("attempt_no") for entry in _attempts(t_test)] == [1]
            and [entry.get("outcome") for entry in _attempts(t_test)] == ["PASS"],
            f"#35b A 独立分支 P-TEST 应第 1 次尝试即 PASS：{_attempts(t_test)!r}",
        )
        test_tickets = _tickets_for_task(state, "P-TEST")
        _assert(
            len(test_tickets) == 1 and test_tickets[0].get("status") == "DONE",
            f"#35b A P-TEST 应只有一张 DONE 票：{test_tickets!r}",
        )
        t_task = tasks.get("P-TASK") or {}
        _assert(
            t_task.get("status") == "BLOCKED"
            and not _tickets_for_task(state, "P-TASK")
            and _attempts(t_task) == []
            and t_task.get("attempt") == 0,
            f"#35b A 单个 NEEDS_HUMAN 后下游 P-TASK 应 BLOCKED 且无票/无尝试：{t_task!r}",
        )
        _assert(
            provider.count("A", "design.md") == 3 and provider.count("A", "test.md") == 1,
            f"#35b A provider 调用次数异常：design={provider.count('A', 'design.md')} "
            f"test={provider.count('A', 'test.md')}",
        )
        events = _events(run_dir)
        derived = _matching_events(
            events, "outcome_derived", task_id="P-DESIGN", outcome="FAIL_CONTRACT"
        )
        _assert(
            sorted({event.get("attempt") for event in derived}) == [1, 2, 3],
            f"#35b A P-DESIGN 应有 1..3 的 FAIL_CONTRACT outcome_derived 事件：{derived!r}",
        )
        for attempt in (2, 3):
            retry_event = _require_event(
                events, "retry_scheduled", task_id="P-DESIGN", attempt=attempt
            )
            _assert(
                retry_event.get("retry_limit") == 3,
                f"#35b A retry_scheduled retry_limit 应为 3：{retry_event!r}",
            )
        finished_ids = {
            event.get("ticket")
            for event in events
            if event.get("event") == "ticket_finished" and event.get("task_id") == "P-DESIGN"
        }
        _assert(
            set(ticket.get("id") for ticket in _tickets_for_task(state, "P-DESIGN"))
            <= finished_ids,
            f"#35b A P-DESIGN 每张失败票都应有 ticket_finished 事件：{finished_ids!r}",
        )
        _assert_no_doc_quarantine(run_dir, state, "P-DESIGN")
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not str(manifest.get("sealed_at") or "").strip(),
            f"#35b A needs_human 时不应封存：{manifest!r}",
        )
        _assert(
            running.proc.poll() is None,
            f"#35b A needs_human 时常驻进程不应退出\n{snapshot()}",
        )
        _assert_consistency(run_dir, state)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_b(root: Path, base_url: str) -> None:
    """Doc accept: C validation rejects, repair + reuse filename succeeds, no changelog."""
    fake_dir, running, run_dir = _launch(
        root,
        "run-b",
        base_url,
        "#35B-B",
        "doc accept validation",
        "se35b-b",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    name1 = "00000000-0000-4000-843b-000000000101.json"
    name2 = "00000000-0000-4000-843b-000000000102.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-TASK", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-TASK"))) == 3
            ),
            60,
            "#35b B P-TASK 应重试 3 次进入 NEEDS_HUMAN 并等待裁决",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-TASK", expected_kind="doc")
        task_before = _task_map(state)["P-TASK"]
        _assert(
            not task_before.get("human_accept"),
            f"#35b B 耗尽时不应已有 human_accept：{task_before!r}",
        )
        before_view = _mutation_view(run_dir, state)
        planning_before_accept = provider.total_planning()

        accept1 = {
            "type": "adjudicate",
            "task_id": "P-TASK",
            "decision": "accept",
            "reason": "accept invalid frontmatter doc",
        }
        _place_json(run_dir, name1, accept1)
        _wait_rejected(run_dir, running, name1, accept1, "DOC_VALIDATION_FAILED", snapshot)
        mid_state = _safe_json(run_dir / "state.json") or {}
        _assert(
            _mutation_view(run_dir, mid_state) == before_view,
            f"#35b B 坏 frontmatter accept 被拒后 state/events/changelog 不得变更\n{snapshot()}",
        )
        _assert(
            running.proc.poll() is None
            and (_safe_json(run_dir / "manifest.json") or {}).get("sealed_at") in (None, ""),
            f"#35b B C 校验拒绝后常驻应存活且未封存\n{snapshot()}",
        )

        _write_artifact_disk(run_dir, "task.md", _bad_anchor_task())
        accept2_bad = {
            "type": "adjudicate",
            "task_id": "P-TASK",
            "decision": "accept",
            "reason": "accept task with missing design anchor",
        }
        _place_json(run_dir, name2, accept2_bad)
        _wait_rejected(run_dir, running, name2, accept2_bad, "DOC_VALIDATION_FAILED", snapshot)
        mid_state2 = _safe_json(run_dir / "state.json") or {}
        _assert(
            _mutation_view(run_dir, mid_state2) == before_view,
            f"#35b B 坏 design-section accept 被拒后 state/events/changelog 不得变更\n{snapshot()}",
        )

        _write_artifact_disk(run_dir, "task.md", _valid_doc("task.md"))
        accept2_good = {
            "type": "adjudicate",
            "task_id": "P-TASK",
            "decision": "accept",
            "reason": "accept repaired task doc",
        }
        _place_json(run_dir, name2, accept2_good)
        _wait_done(run_dir, running, name2, accept2_good, snapshot, 25)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 90, snapshot)
        tasks = _task_map(final_state)
        task = tasks.get("P-TASK") or {}
        _assert(
            task.get("status") == "DONE" and tasks.get("T1.1", {}).get("status") == "DONE",
            f"#35b B accept 后 P-TASK/T1.1 应 DONE："
            f"P-TASK={task.get('status')!r} T1.1={tasks.get('T1.1', {}).get('status')!r}\n"
            f"{snapshot()}",
        )
        _assert(
            _state_human_accept(final_state, "P-TASK"),
            f"#35b B state 未记录 P-TASK human_accept：{task!r}",
        )
        _assert(
            len(_attempts(task)) == 3 and len(_tickets_for_task(final_state, "P-TASK")) == 3,
            f"#35b B accept 不得重跑规划尝试：attempts={len(_attempts(task))} "
            f"tickets={len(_tickets_for_task(final_state, 'P-TASK'))}",
        )
        p_tickets = _tickets_for_task(final_state, "P-TASK")
        _assert(
            [ticket.get("status") for ticket in p_tickets] == ["FAILED", "FAILED", "DONE"],
            f"#35b B accept 后 P-TASK 拥有票应 DONE、旧票 FAILED："
            f"{[ticket.get('status') for ticket in p_tickets]!r}",
        )
        events = _events(run_dir)
        adj_events = _matching_events(
            events, "adjudication_received", task_id="P-TASK", decision="accept"
        )
        _assert(
            len(adj_events) == 1
            and adj_events[0].get("reason") == accept2_good["reason"]
            and str(adj_events[0].get("command_file", "")).endswith(name2),
            f"#35b B P-TASK 应恰有一次有效 accept 的 adjudication_received：{adj_events!r}",
        )
        adj_event = adj_events[0]
        human_events = _matching_events(events, "human_accept", task_id="P-TASK")
        _assert(
            len(human_events) == 1,
            f"#35b B P-TASK 应恰有一次 human_accept 事件：{human_events!r}",
        )
        human_event = human_events[0]
        _assert(
            human_event.get("merged") is False
            and human_event.get("reason") == accept2_good["reason"],
            f"#35b B 文档票 human_accept 应 merged=false 且 reason 匹配：{human_event!r}",
        )
        _assert(
            not _matching_events(events, "merge_completed", task_id="P-TASK")
            and not _matching_events(events, "changelog_appended", task_id="P-TASK"),
            f"#35b B 文档票 accept 不得产生 merge_completed/changelog_appended：{events[-12:]!r}",
        )
        adj_seq = int(adj_event.get("seq") or 0)
        _assert(
            any(
                event.get("event") == "run_status_changed"
                and event.get("to") == "running"
                and isinstance(event.get("seq"), int)
                and event["seq"] >= adj_seq
                for event in events
            ),
            f"#35b B accept 之后缺少 run_status_changed(to=running)：{events[-12:]!r}",
        )
        _require_event(events, "run_status_changed", to="completed")
        entries = _changelog_entries(run_dir)
        _assert(
            entries
            and all(str(entry.get("task_id")).startswith("T") for entry in entries)
            and not any(str(entry.get("task_id", "")).startswith("P-") for entry in entries),
            f"#35b B 文档票 accept 不得写 changelog 行（应只有编码票行）：{entries!r}",
        )
        t1_entries = [entry for entry in entries if entry.get("task_id") == "T1.1"]
        _assert(
            len(t1_entries) == 1 and t1_entries[0].get("status") == "SUCCESS",
            f"#35b B 编码 T1.1 changelog 行异常：{entries!r}",
        )
        project = run_dir / "project"
        subjects = _git(project, "log", "--format=%s").splitlines()
        _assert(
            any("T1.1" in subject for subject in subjects)
            and not any("P-TASK" in subject for subject in subjects)
            and not any(
                "accept" in subject.lower() and "doc" in subject.lower() for subject in subjects
            ),
            f"#35b B 文档票 accept 不得产生 git commit：{subjects!r}",
        )
        rejected1 = _safe_json(rejected / name1)
        rejected2 = _safe_json(rejected / name2)
        _assert(
            rejected1 == accept1 and rejected2 == accept2_bad,
            f"#35b B rejected/ 应保留被拒原命令：name1={rejected1!r} name2={rejected2!r}",
        )
        reason1 = _safe_json(rejected / f"{name1[:-5]}.reason.json")
        reason2 = _safe_json(rejected / f"{name2[:-5]}.reason.json")
        _assert(reason1 is not None and reason2 is not None, "#35b B 缺少 rejected reason sidecar")
        _reason_fields(reason1, name1, "DOC_VALIDATION_FAILED")
        _reason_fields(reason2, name2, "DOC_VALIDATION_FAILED")
        _assert(
            _safe_json(done / name2) == accept2_good,
            f"#35b B 复用被拒文件名后 done/{name2} 应为新 accept 命令",
        )
        _assert(
            provider.total_planning() == planning_before_accept,
            f"#35b B 文档 accept/reject 与磁盘修复不得触发 provider 请求："
            f"before={planning_before_accept} after={provider.total_planning()}",
        )
        fake_calls = _fake_calls(fake_dir)
        _assert(
            [call.get("task_id") for call in fake_calls] == ["T1.1"],
            f"#35b B 文档 accept 自身不得调用执行器（仅下游 T1.1）：{fake_calls!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35b B completed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_c(root: Path, base_url: str) -> None:
    """Doc reject -> FAILED / downstream BLOCKED / failed sealed exit / no post-seal writes."""
    _, running, run_dir = _launch(
        root,
        "run-c",
        base_url,
        "#35B-C",
        "doc reject discussion",
        "se35b-c",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    name = "00000000-0000-4000-843b-000000000201.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DISCUSSION", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DISCUSSION"))) == 3
            ),
            60,
            "#35b C P-DISCUSSION 应重试 3 次进入 NEEDS_HUMAN",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-DISCUSSION", expected_kind="discussion")
        reject_payload = {
            "type": "adjudicate",
            "task_id": "P-DISCUSSION",
            "decision": "reject",
            "reason": "reject discussion after human review",
        }
        _place_json(run_dir, name, reject_payload)
        _wait_done(run_dir, running, name, reject_payload, snapshot, 25)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 45, snapshot)
        tasks = _task_map(final_state)
        _assert(
            final_state.get("status") == "failed"
            and tasks.get("P-DISCUSSION", {}).get("status") == "FAILED",
            f"#35b C reject 后 run/P-DISCUSSION 状态异常：{final_state.get('status')!r} "
            f"{tasks.get('P-DISCUSSION', {}).get('status')!r}\n{snapshot()}",
        )
        downstream = [
            "P-PROPOSAL",
            "P-REQUIREMENT",
            "P-SPEC",
            "P-DESIGN",
            "P-TEST",
            "P-TASK",
        ]
        bad_downstream = {
            task_id: tasks.get(task_id, {}).get("status")
            for task_id in downstream
            if tasks.get(task_id, {}).get("status") != "BLOCKED"
        }
        _assert(
            not bad_downstream,
            f"#35b C reject 后下游任务应全部 BLOCKED：{bad_downstream!r}",
        )
        p_tickets = _tickets_for_task(final_state, "P-DISCUSSION")
        _assert(
            len(p_tickets) == 3 and all(ticket.get("status") == "FAILED" for ticket in p_tickets),
            f"#35b C reject 后 P-DISCUSSION 票应全部结算 FAILED：{p_tickets!r}",
        )
        _assert(
            not _tickets_for_task(final_state, "P-PROPOSAL"),
            "#35b C reject 后下游不应派发任何规划票",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="P-DISCUSSION",
            decision="reject",
            reason=reject_payload["reason"],
        )
        _require_event(events, "run_status_changed", to="failed")
        _assert(
            not _matching_events(events, "human_accept")
            and not _matching_events(events, "merge_completed")
            and not _matching_events(events, "changelog_appended"),
            f"#35b C reject 不得产生 human_accept/merge_completed/changelog_appended：{events[-12:]!r}",
        )
        _assert(
            _changelog_entries(run_dir) == [],
            f"#35b C 纯规划 run reject 不应有 changelog 条目：{_changelog_entries(run_dir)!r}",
        )
        failed_event = _assert_no_post_seal_writes(run_dir, final_state, events)
        _assert(
            failed_event.get("phase") == "human_reject"
            and isinstance(failed_event.get("failed_at"), str)
            and bool(failed_event["failed_at"].strip()),
            f"#35b C run_failed 缺少 phase=human_reject/failed_at：{failed_event!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35b C failed run 未封存：{final_manifest!r}",
        )
        _assert_no_doc_quarantine(run_dir, final_state, "P-DISCUSSION")
        _assert_consistency(run_dir, final_state)
        _assert((done / name).is_file(), f"#35b C 缺少 done/{name}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_d(root: Path, base_url: str) -> None:
    """Doc retry success: attempts kept, a4 fresh ticket, prior_evidence, completion."""
    _, running, run_dir = _launch(
        root,
        "run-d",
        base_url,
        "#35B-D",
        "doc retry success",
        "se35b-d",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    name = "00000000-0000-4000-843b-000000000301.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DISCUSSION", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DISCUSSION"))) == 3
            ),
            60,
            "#35b D P-DISCUSSION 应重试 3 次进入 NEEDS_HUMAN",
            snapshot,
        )
        task_before = _assert_exhausted_doc(state, "P-DISCUSSION", expected_kind="discussion")
        pre_core = _attempt_core(_attempts(task_before))
        pre_tickets = _tickets_for_task(state, "P-DISCUSSION")
        _assert(
            pre_tickets[-1].get("status") == "NEEDS_HUMAN",
            f"#35b D retry 前最后票应为 NEEDS_HUMAN：{pre_tickets[-1]!r}",
        )
        retry_payload = {
            "type": "adjudicate",
            "task_id": "P-DISCUSSION",
            "decision": "retry",
            "reason": "human retry: include unresolved risk evidence",
        }
        _place_json(run_dir, name, retry_payload)
        _wait_done(run_dir, running, name, retry_payload, snapshot, 25)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 90, snapshot)
        tasks = _task_map(final_state)
        task = tasks.get("P-DISCUSSION") or {}
        attempts = _attempts(task)
        _assert(
            task.get("status") == "DONE" and task.get("attempt") == 1 and len(attempts) == 4,
            f"#35b D retry 成功后 P-DISCUSSION 状态/attempt/attempts 异常："
            f"status={task.get('status')!r} attempt={task.get('attempt')!r} "
            f"len_attempts={len(attempts)}\n{snapshot()}",
        )
        _assert(
            [entry.get("attempt_no") for entry in attempts] == [1, 2, 3, 4]
            and [entry.get("outcome") for entry in attempts]
            == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
            f"#35b D attempts 应保留 1..3 失败并追加 a4 PASS：{attempts!r}",
        )
        _assert(
            _attempt_core(attempts[:3]) == pre_core,
            f"#35b D 旧 attempts[0:3] 历史被改写：{_attempt_core(attempts[:3])!r} != {pre_core!r}",
        )
        tickets = _tickets_for_task(final_state, "P-DISCUSSION")
        _assert(
            [ticket.get("attempt_no") for ticket in tickets] == [1, 2, 3, 4, 4, 4]
            and len({ticket.get("id") for ticket in tickets}) == 6,
            f"#35b D 应有 6 张唯一规划票（失败尝试各 1 张 + a4 3 条发言）：{tickets!r}",
        )
        _assert(
            [ticket.get("status") for ticket in tickets]
            == ["FAILED", "FAILED", "FAILED", "DONE", "DONE", "DONE"],
            f"#35b D 旧 NEEDS_HUMAN 票应结算 FAILED、a4 三张发言票 DONE："
            f"{[ticket.get('status') for ticket in tickets]!r}",
        )
        a4_tickets = [ticket for ticket in tickets if ticket.get("attempt_no") == 4]
        _assert(
            len(a4_tickets) == 3 and all("-a4-" in str(ticket.get("id")) for ticket in a4_tickets),
            f"#35b D a4 成功尝试应有 3 张 -a4- 发言票：{a4_tickets!r}",
        )
        ticket4 = tickets[-1]
        _assert(
            "-a4-" in str(ticket4.get("id")),
            f"#35b D 新票 id 应含 -a4-：{ticket4.get('id')!r}",
        )
        reason = retry_payload["reason"]
        _assert(
            _json_contains(attempts[-1].get("prior_evidence"), reason)
            and _json_contains(ticket4.get("prior_evidence"), reason),
            f"#35b D 人工 retry reason 未注入 a4 prior_evidence："
            f"attempt={attempts[-1].get('prior_evidence')!r} "
            f"ticket={ticket4.get('prior_evidence')!r}",
        )
        _assert(
            provider.count("D", "discussion.md") == 6,
            f"#35b D P-DISCUSSION 应调用模型 6 次（3 次失败 pm-R1 + a4 3 条发言），实际 "
            f"{provider.count('D', 'discussion.md')}",
        )
        _assert(
            tasks.get("T1.1", {}).get("status") == "DONE",
            f"#35b D retry 成功后续流程应完成 T1.1：{tasks.get('T1.1')!r}",
        )
        events = _events(run_dir)
        adj = _require_event(
            events,
            "adjudication_received",
            task_id="P-DISCUSSION",
            decision="retry",
            reason=reason,
        )
        adj_seq = int(adj.get("seq") or 0)
        _assert(
            any(
                event.get("event") == "run_status_changed"
                and event.get("to") == "running"
                and isinstance(event.get("seq"), int)
                and event["seq"] >= adj_seq
                for event in events
            ),
            f"#35b D retry 后缺少恢复 running 的 run_status_changed：{events[-12:]!r}",
        )
        _assert(
            not _matching_events(events, "human_accept", task_id="P-DISCUSSION"),
            f"#35b D retry 不应产生 human_accept：{events[-12:]!r}",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            not any(str(entry.get("task_id", "")).startswith("P-") for entry in entries)
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["SUCCESS"],
            f"#35b D retry 完成 changelog 异常：{entries!r}",
        )
        _assert_no_doc_quarantine(run_dir, final_state, "P-DISCUSSION")
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35b D completed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert((done / name).is_file(), f"#35b D 缺少 done/{name}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_e(root: Path, base_url: str) -> None:
    """Doc retry re-exhaust: attempts 1..6, attempt=3, NEEDS_HUMAN again."""
    _, running, run_dir = _launch(
        root,
        "run-e",
        base_url,
        "#35B-E",
        "doc retry re-exhaust",
        "se35b-e",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    name = "00000000-0000-4000-843b-000000000401.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DESIGN"))) == 3
                and _task_map(item).get("P-TEST", {}).get("status") == "DONE"
            ),
            60,
            "#35b E P-DESIGN 首轮应耗尽进入 NEEDS_HUMAN 且 P-TEST 完成",
            snapshot,
        )
        task_before = _assert_exhausted_doc(state, "P-DESIGN", expected_kind="doc")
        pre_core = _attempt_core(_attempts(task_before))
        retry_payload = {
            "type": "adjudicate",
            "task_id": "P-DESIGN",
            "decision": "retry",
            "reason": "human retry: second budget for design doc",
        }
        _place_json(run_dir, name, retry_payload)
        _wait_done(run_dir, running, name, retry_payload, snapshot, 25)
        state2 = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DESIGN"))) == 6
                and _attempts(_task_map(item).get("P-DESIGN"))[-1].get("outcome") == "FAIL_CONTRACT"
                and _task_map(item).get("P-DESIGN", {}).get("attempt") == 3
                and _task_map(item).get("P-TEST", {}).get("status") == "DONE"
            ),
            90,
            "#35b E retry 后 P-DESIGN 应再次耗尽：attempts 1..6、attempt=3、NEEDS_HUMAN、存活",
            snapshot,
        )
        _assert_exhausted_doc(state2, "P-DESIGN", attempts_count=6, expected_kind="doc")
        task = _task_map(state2)["P-DESIGN"]
        attempts = _attempts(task)
        _assert(
            _attempt_core(attempts[:3]) == pre_core,
            f"#35b E 重试后旧 attempts[0:3] 历史被改写：{_attempt_core(attempts[:3])!r}",
        )
        _assert(
            any(
                _json_contains(entry.get("prior_evidence"), retry_payload["reason"])
                for entry in attempts[3:]
            ),
            f"#35b E retry reason 未注入新轮 prior_evidence：{attempts[3:]!r}",
        )
        tickets = _tickets_for_task(state2, "P-DESIGN")
        _assert(
            [ticket.get("attempt_no") for ticket in tickets] == [1, 2, 3, 4, 5, 6],
            f"#35b E 应有 6 张单调递增规划票：{[ticket.get('attempt_no') for ticket in tickets]!r}",
        )
        _assert(
            provider.count("E", "design.md") == 6 and provider.count("E", "test.md") == 1,
            f"#35b E provider 调用次数异常：design={provider.count('E', 'design.md')} "
            f"test={provider.count('E', 'test.md')}",
        )
        _assert(
            len(_attempts(_task_map(state2)["P-TEST"])) == 1
            and len(_tickets_for_task(state2, "P-TEST")) == 1
            and not _tickets_for_task(state2, "P-TASK"),
            "#35b E 独立分支 P-TEST 不得被重跑，P-TASK 不应派发",
        )
        events = _events(run_dir)
        _require_event(
            events,
            "adjudication_received",
            task_id="P-DESIGN",
            decision="retry",
            reason=retry_payload["reason"],
        )
        _assert(
            not _matching_events(events, "human_accept")
            and not _matching_events(events, "merge_completed")
            and not _matching_events(events, "changelog_appended"),
            f"#35b E retry 再耗尽不应产生 accept/merge/changelog 事件：{events[-12:]!r}",
        )
        _assert(
            _changelog_entries(run_dir) == [],
            f"#35b E 重试再耗尽的规划 run 不应有 changelog 条目：{_changelog_entries(run_dir)!r}",
        )
        manifest = _safe_json(run_dir / "manifest.json") or {}
        _assert(
            not str(manifest.get("sealed_at") or "").strip() and running.proc.poll() is None,
            f"#35b E 再耗尽应保持存活且未封存\n{snapshot()}",
        )
        _assert_no_doc_quarantine(run_dir, state2, "P-DESIGN")
        _assert_consistency(run_dir, state2)
        _assert((done / name).is_file(), f"#35b E 缺少 done/{name}")
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_f(root: Path, base_url: str) -> None:
    """Double NEEDS_HUMAN paused latch; accept/retry while paused do not dispatch; resume."""

    fake_dir, running, run_dir = _launch(
        root,
        "run-f",
        base_url,
        "#35B-F",
        "double doc needs_human paused",
        "se35b-f",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    name_accept = "00000000-0000-4000-843b-000000000501.json"
    name_retry = "00000000-0000-4000-843b-000000000502.json"
    name_resume = "00000000-0000-4000-843b-000000000503.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "paused"
                and _task_map(item).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN"
                and _task_map(item).get("P-TEST", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DESIGN"))) == 3
                and len(_attempts(_task_map(item).get("P-TEST"))) == 3
            ),
            90,
            "#35b F P-DESIGN 与 P-TEST 双耗尽应触发全局 paused 锁存且常驻存活",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-DESIGN", expected_kind="doc")
        _assert_exhausted_doc(state, "P-TEST", expected_kind="doc")
        paused_seq = int(state.get("seq") or 0)
        _assert(
            not _tickets_for_task(state, "P-TASK"),
            "#35b F 双耗尽暂停时 P-TASK 不应派发",
        )
        _assert(
            provider.count("F", "design.md") == 3
            and provider.count("F", "test.md") == 3
            and provider.count("F", "task.md") == 0,
            f"#35b F 初始 provider 调用次数异常：design={provider.count('F', 'design.md')} "
            f"test={provider.count('F', 'test.md')} task={provider.count('F', 'task.md')}",
        )
        _assert_consistency(run_dir, state)
        planning_before_accept = provider.total_planning()
        reviews_before_accept = provider.total_reviews()
        claude_before_accept = _fake_calls(fake_dir)

        _write_artifact_disk(run_dir, "design.md", _valid_doc("design.md"))
        accept_payload = {
            "type": "adjudicate",
            "task_id": "P-DESIGN",
            "decision": "accept",
            "reason": "accept repaired design while paused",
        }
        _place_json(run_dir, name_accept, accept_payload)
        _wait_done(run_dir, running, name_accept, accept_payload, snapshot, 25)
        _wait_for(
            lambda: (
                _task_map(_safe_json(run_dir / "state.json")).get("P-DESIGN", {}).get("status")
                == "DONE"
            ),
            20,
            "#35b F accept P-DESIGN 后任务未 DONE",
            snapshot,
        )
        time.sleep(0.8)
        paused_after_accept = _safe_json(run_dir / "state.json") or {}
        tasks = _task_map(paused_after_accept)
        _assert(
            paused_after_accept.get("status") == "paused"
            and tasks.get("P-DESIGN", {}).get("status") == "DONE"
            and tasks.get("P-TEST", {}).get("status") == "NEEDS_HUMAN"
            and _state_human_accept(paused_after_accept, "P-DESIGN"),
            f"#35b F paused 中 accept 应只改任务状态且保持 run paused："
            f"{paused_after_accept.get('status')!r} {tasks.get('P-DESIGN', {}).get('status')!r} "
            f"{tasks.get('P-TEST', {}).get('status')!r}\n{snapshot()}",
        )
        _assert(
            len(_tickets(paused_after_accept)) == len(_tickets(state))
            and not _tickets_for_task(paused_after_accept, "P-TASK")
            and provider.count("F", "design.md") == 3
            and provider.count("F", "test.md") == 3
            and provider.count("F", "task.md") == 0
            and running.proc.poll() is None,
            f"#35b F paused 中 accept 不得派发新票\n{snapshot()}",
        )
        _assert(
            provider.total_planning() == planning_before_accept
            and provider.total_reviews() == reviews_before_accept
            and _fake_calls(fake_dir) == claude_before_accept,
            f"#35b F paused 中文档 accept 不得触发任何 provider/执行器调用："
            f"planning={planning_before_accept}->{provider.total_planning()} "
            f"reviews={reviews_before_accept}->{provider.total_reviews()} "
            f"claude={len(claude_before_accept)}->{len(_fake_calls(fake_dir))}",
        )
        events_after_accept = _events(run_dir)
        _assert(
            not [
                event
                for event in events_after_accept
                if event.get("event") == "run_status_changed"
                and isinstance(event.get("seq"), int)
                and event["seq"] > paused_seq
            ],
            f"#35b F paused 中 accept 不得改变 run 状态（仍应 paused）\n{snapshot()}",
        )
        adj_accept = _require_event(
            events_after_accept,
            "adjudication_received",
            task_id="P-DESIGN",
            decision="accept",
            reason=accept_payload["reason"],
        )
        human_accept = _require_event(
            events_after_accept,
            "human_accept",
            task_id="P-DESIGN",
            reason=accept_payload["reason"],
        )
        _assert(
            human_accept.get("merged") is False,
            f"#35b F 文档票 human_accept 应 merged=false：{human_accept!r}",
        )
        _assert(
            not _matching_events(events_after_accept, "merge_completed", task_id="P-DESIGN")
            and not _matching_events(events_after_accept, "changelog_appended", task_id="P-DESIGN"),
            f"#35b F accept 文档票不得写 merge/changelog 事件：{events_after_accept[-10:]!r}",
        )
        _assert(
            adj_accept.get("command_file") == name_accept,
            f"#35b F adjudication_received.command_file 异常：{adj_accept!r}",
        )

        retry_payload = {
            "type": "adjudicate",
            "task_id": "P-TEST",
            "decision": "retry",
            "reason": "retry test doc while paused",
        }
        _place_json(run_dir, name_retry, retry_payload)
        _wait_done(run_dir, running, name_retry, retry_payload, snapshot, 25)

        def _retry_applied() -> dict[str, Any] | None:
            current = _safe_json(run_dir / "state.json")
            if current is None:
                return None
            task = _task_map(current).get("P-TEST", {})
            if (
                task.get("status") in {"READY", "TODO"}
                and task.get("attempt") == 0
                and [ticket.get("status") for ticket in _tickets_for_task(current, "P-TEST")]
                == ["FAILED", "FAILED", "FAILED"]
            ):
                return current
            return None

        paused_after_retry = _wait_for(
            _retry_applied,
            20,
            "#35b F paused 中 retry P-TEST 应重置 attempt=0 并结算旧 NEEDS_HUMAN 票",
            snapshot,
        )
        time.sleep(0.9)
        paused_after_wait = _safe_json(run_dir / "state.json") or {}
        tasks = _task_map(paused_after_wait)
        _assert(
            paused_after_wait.get("status") == "paused"
            and running.proc.poll() is None
            and tasks.get("P-TEST", {}).get("attempt") == 0
            and len(_attempts(tasks.get("P-TEST"))) == 3
            and len(_tickets_for_task(paused_after_wait, "P-TEST")) == 3
            and len(_tickets(paused_after_wait)) == len(_tickets(paused_after_retry)),
            f"#35b F paused 中 retry 不得派发新尝试：status="
            f"{paused_after_wait.get('status')!r} attempt="
            f"{tasks.get('P-TEST', {}).get('attempt')!r} tickets="
            f"{len(_tickets_for_task(paused_after_wait, 'P-TEST'))}\n{snapshot()}",
        )
        _assert(
            provider.count("F", "test.md") == 3 and provider.count("F", "task.md") == 0,
            f"#35b F paused 中 retry 不得调用模型：test={provider.count('F', 'test.md')} "
            f"task={provider.count('F', 'task.md')}",
        )
        events_after_retry = _events(run_dir)
        _assert(
            not [
                event
                for event in events_after_retry
                if event.get("event") == "run_status_changed"
                and isinstance(event.get("seq"), int)
                and event["seq"] > paused_seq
            ],
            f"#35b F paused 中 retry 不得改变 run 状态（仍应 paused）\n{snapshot()}",
        )
        _require_event(
            events_after_retry,
            "adjudication_received",
            task_id="P-TEST",
            decision="retry",
            reason=retry_payload["reason"],
        )
        _assert(
            _changelog_entries(run_dir) == [],
            f"#35b F 暂停中 accept/retry 不得写 changelog：{_changelog_entries(run_dir)!r}",
        )

        resume_payload = {"type": "resume"}
        _place_json(run_dir, name_resume, resume_payload)
        _wait_done(run_dir, running, name_resume, resume_payload, snapshot, 25)
        final_state, final_manifest = _wait_terminal(run_dir, running, "completed", 90, snapshot)
        tasks = _task_map(final_state)
        _assert(
            tasks.get("P-DESIGN", {}).get("status") == "DONE"
            and tasks.get("P-TEST", {}).get("status") == "DONE"
            and tasks.get("P-TASK", {}).get("status") == "DONE"
            and tasks.get("T1.1", {}).get("status") == "DONE",
            f"#35b F resume 后任务应全部 DONE："
            f"{ {tid: tasks.get(tid, {}).get('status') for tid in ('P-DESIGN', 'P-TEST', 'P-TASK', 'T1.1')} }\n"
            f"{snapshot()}",
        )
        test_task = tasks["P-TEST"]
        _assert(
            test_task.get("attempt") == 1
            and [entry.get("attempt_no") for entry in _attempts(test_task)] == [1, 2, 3, 4]
            and [entry.get("outcome") for entry in _attempts(test_task)]
            == ["FAIL_CONTRACT", "FAIL_CONTRACT", "FAIL_CONTRACT", "PASS"],
            f"#35b F P-TEST resume 后新轮 attempts 异常：attempt={test_task.get('attempt')!r} "
            f"{_attempts(test_task)!r}",
        )
        test_tickets = _tickets_for_task(final_state, "P-TEST")
        _assert(
            [ticket.get("attempt_no") for ticket in test_tickets] == [1, 2, 3, 4]
            and [ticket.get("status") for ticket in test_tickets]
            == ["FAILED", "FAILED", "FAILED", "DONE"],
            f"#35b F P-TEST 票状态异常：{test_tickets!r}",
        )
        _assert(
            provider.count("F", "test.md") == 4
            and provider.count("F", "task.md") == 1
            and provider.count("F", "design.md") == 3,
            f"#35b F resume 后调用次数异常：test={provider.count('F', 'test.md')} "
            f"task={provider.count('F', 'task.md')} design={provider.count('F', 'design.md')}",
        )
        events = _events(run_dir)
        _assert(
            len(_matching_events(events, "human_accept")) == 1
            and not _matching_events(events, "human_accept", task_id="P-TEST")
            and not _matching_events(events, "merge_completed", task_id="P-DESIGN")
            and not _matching_events(events, "changelog_appended", task_id="P-DESIGN"),
            f"#35b F 最终 accept/merge/changelog 事件异常：{events[-18:]!r}",
        )
        entries = _changelog_entries(run_dir)
        _assert(
            not any(str(entry.get("task_id", "")).startswith("P-") for entry in entries)
            and [entry.get("status") for entry in entries if entry.get("task_id") == "T1.1"]
            == ["SUCCESS"],
            f"#35b F 文档 accept 不应写 changelog，仅编码 T1.1：{entries!r}",
        )
        _require_event(events, "run_status_changed", **{"from": "paused", "to": "running"})
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35b F completed run 未封存：{final_manifest!r}",
        )
        _assert_no_doc_quarantine(run_dir, final_state, "P-DESIGN")
        _assert_no_doc_quarantine(run_dir, final_state, "P-TEST")
        _assert_consistency(run_dir, final_state)
        for name in (name_accept, name_retry, name_resume):
            _assert((done / name).is_file(), f"#35b F 缺少 done/{name}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_g(root: Path, base_url: str) -> None:
    """done/rejected idempotency: rejected filename reusable, done duplicate skipped."""
    fake_dir, running, run_dir = _launch(
        root,
        "run-g",
        base_url,
        "#35B-G",
        "doc adjudicate idempotency",
        "se35b-g",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    rejected = control / "rejected"
    name_pause = "00000000-0000-4000-843b-000000000601.json"
    name_adj = "00000000-0000-4000-843b-000000000602.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DISCUSSION", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DISCUSSION"))) == 3
            ),
            60,
            "#35b G P-DISCUSSION 应重试 3 次进入 NEEDS_HUMAN",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-DISCUSSION", expected_kind="discussion")
        pause_payload = {"type": "pause"}
        _place_json(run_dir, name_pause, pause_payload)
        _wait_done(run_dir, running, name_pause, pause_payload, snapshot, 20)
        paused_state = _wait_live(
            run_dir,
            running,
            lambda item: item.get("status") == "paused",
            20,
            "#35b G pause 后 run 应进入 paused 且常驻存活",
            snapshot,
        )
        _assert(
            _tickets_for_task(paused_state, "P-PROPOSAL") == [],
            "#35b G paused 时下游不应派发",
        )
        planning_before_accept = provider.total_planning()
        reviews_before_accept = provider.total_reviews()
        claude_before_accept = _fake_calls(fake_dir)

        bad_accept = {
            "type": "adjudicate",
            "task_id": "P-DISCUSSION",
            "decision": "accept",
            "reason": "accept invalid discussion doc",
        }
        _place_json(run_dir, name_adj, bad_accept)
        _wait_rejected(run_dir, running, name_adj, bad_accept, "DOC_VALIDATION_FAILED", snapshot)
        after_bad = _safe_json(run_dir / "state.json") or {}
        _assert(
            after_bad.get("status") == "paused"
            and _task_map(after_bad).get("P-DISCUSSION", {}).get("status") == "NEEDS_HUMAN",
            f"#35b G paused 中 C 校验拒绝不应改变状态\n{snapshot()}",
        )

        _write_artifact_disk(run_dir, "discussion.md", _valid_doc("discussion.md"))
        good_accept = {
            "type": "adjudicate",
            "task_id": "P-DISCUSSION",
            "decision": "accept",
            "reason": "accept repaired discussion doc",
        }
        _place_json(run_dir, name_adj, good_accept)
        _wait_done(run_dir, running, name_adj, good_accept, snapshot, 20)
        accepted_state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "paused"
                and _task_map(item).get("P-DISCUSSION", {}).get("status") == "DONE"
                and _state_human_accept(item, "P-DISCUSSION")
            ),
            20,
            "#35b G paused 中修复产物并复用被拒文件名 accept 应成功",
            snapshot,
        )
        time.sleep(0.5)
        accepted_state = _safe_json(run_dir / "state.json") or accepted_state
        _assert(
            accepted_state.get("status") == "paused"
            and provider.count("G", "discussion.md") == 3
            and not _tickets_for_task(accepted_state, "P-PROPOSAL")
            and running.proc.poll() is None,
            f"#35b G paused 中 accept 不得派发后续规划票\n{snapshot()}",
        )
        _assert(
            provider.total_planning() == planning_before_accept
            and provider.total_reviews() == reviews_before_accept
            and _fake_calls(fake_dir) == claude_before_accept,
            f"#35b G 被拒/成功 accept 与磁盘修复均不得触发 provider/执行器调用："
            f"planning={planning_before_accept}->{provider.total_planning()} "
            f"reviews={reviews_before_accept}->{provider.total_reviews()} "
            f"claude={len(claude_before_accept)}->{len(_fake_calls(fake_dir))}",
        )
        rejected_after = _safe_json(rejected / name_adj)
        _assert(
            rejected_after == bad_accept,
            f"#35b G rejected/{name_adj} 应保留第一次被拒命令：{rejected_after!r}",
        )
        reason = _safe_json(rejected / f"{name_adj[:-5]}.reason.json")
        _assert(reason is not None, "#35b G 缺少 rejected reason sidecar")
        _reason_fields(reason, name_adj, "DOC_VALIDATION_FAILED")
        _assert(
            _safe_json(done / name_adj) == good_accept,
            f"#35b G 复用被拒文件名后 done/{name_adj} 应为新 accept 命令",
        )

        events_before_dup = _events(run_dir)
        view_before_dup = _mutation_view(run_dir, accepted_state)
        dup_payload = {
            "type": "adjudicate",
            "task_id": "P-DISCUSSION",
            "decision": "reject",
            "reason": "duplicate done filename must be skipped",
        }
        _place_json(run_dir, name_adj, dup_payload)
        _wait_pending_gone(run_dir, name_adj, snapshot, 20)
        time.sleep(0.2)
        state_after_dup = _safe_json(run_dir / "state.json") or {}
        events_after_dup = _events(run_dir)
        _assert(
            not (rejected / name_adj).exists() or _safe_json(rejected / name_adj) == bad_accept,
            f"#35b G 与 done/ 同名的重复命令不应覆盖 rejected/{name_adj}",
        )
        _assert(
            _safe_json(done / name_adj) == good_accept,
            f"#35b G 重复命令覆盖了 done/{name_adj} 的幂等键内容：{_safe_json(done / name_adj)!r}",
        )
        _assert(
            _mutation_view(run_dir, state_after_dup) == view_before_dup
            and len(events_after_dup) == len(events_before_dup),
            f"#35b G 被跳过的重复 done 命令不得改变状态或追加事件\n{snapshot()}",
        )
        _assert(
            len(_matching_events(events_after_dup, "adjudication_received", task_id="P-DISCUSSION"))
            == 1
            and len(_matching_events(events_after_dup, "human_accept")) == 1
            and not _matching_events(events_after_dup, "run_failed"),
            f"#35b G 重复 done 命令不应被再次裁决：{events_after_dup[-10:]!r}",
        )
        _assert(
            not [
                event for event in events_after_dup if event.get("reason") == dup_payload["reason"]
            ],
            f"#35b G 重复命令的 reason 不应出现在任何事件：{events_after_dup[-10:]!r}",
        )
        _assert(
            _changelog_entries(run_dir) == [] and running.proc.poll() is None,
            f"#35b G accept/重复跳过不得写 changelog，常驻仍存活\n{snapshot()}",
        )
        _assert_consistency(run_dir, state_after_dup)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_h(root: Path, base_url: str) -> None:
    """Reject exhausted doc P-DESIGN while independent planning ticket P-TEST is RUNNING."""
    provider = _provider()
    provider.set_hold("H", "test.md", 1)
    running: Running | None = None
    try:
        _, running, run_dir = _launch(
            root,
            "run-h",
            base_url,
            "#35B-H",
            "reject doc during running independent planning",
            "se35b-h",
        )
        snapshot = _snapshotter(run_dir, running, provider)
        control = run_dir / "control"
        done = control / "done"
        name = "00000000-0000-4000-843b-000000000701.json"
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                provider.hold_started()
                and _task_map(item).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DESIGN"))) == 3
                and _task_map(item).get("P-TEST", {}).get("status") != "DONE"
                and _task_map(item).get("P-TASK", {}).get("status") != "DONE"
            ),
            60,
            "#35b H P-DESIGN 耗尽 NEEDS_HUMAN 后独立 P-TEST 规划票应进入 RUNNING 窗口",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-DESIGN", expected_kind="doc")
        _assert(
            provider.count("H", "design.md") == 3 and provider.count("H", "test.md") == 1,
            f"#35b H provider 调用状态异常：design={provider.count('H', 'design.md')} "
            f"test={provider.count('H', 'test.md')}",
        )
        reject_payload = {
            "type": "adjudicate",
            "task_id": "P-DESIGN",
            "decision": "reject",
            "reason": "reject design while independent test planning ticket is running",
        }
        _place_json(run_dir, name, reject_payload)
        _assert(
            (control / name).is_file(),
            f"#35b H reject 命令应已投递到 control/ 等待 RUNNING 窗口边界消费\n{snapshot()}",
        )
        time.sleep(0.2)
        _assert(
            (control / name).is_file() and running.proc.poll() is None,
            f"#35b H P-TEST 仍 RUNNING 时 reject 命令不应提前生效/进程不应退出\n{snapshot()}",
        )
        provider.release_hold()
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 45, snapshot)
        _assert(
            "Traceback" not in running.stderr() and "RuntimeError" not in running.stderr(),
            f"#35b H 常驻退出不得有 traceback/未捕获异常：\n{running.tail()}",
        )
        tasks = _task_map(final_state)
        _assert(
            final_state.get("status") == "failed"
            and tasks.get("P-DESIGN", {}).get("status") == "FAILED",
            f"#35b H reject 后 run/P-DESIGN 状态异常：{final_state.get('status')!r} "
            f"{tasks.get('P-DESIGN', {}).get('status')!r}\n{snapshot()}",
        )
        test_task = tasks.get("P-TEST") or {}
        _assert(
            test_task.get("status") not in {"DONE", "RUNNING"}
            and all(entry.get("outcome") != "PASS" for entry in _attempts(test_task)),
            f"#35b H 独立 RUNNING 规划票 P-TEST 应中止且不 DONE：{test_task!r}",
        )
        test_tickets = _tickets_for_task(final_state, "P-TEST")
        _assert(
            all(ticket.get("status") not in {"DONE", "RUNNING"} for ticket in test_tickets),
            f"#35b H P-TEST 票不得保持 RUNNING 或变 DONE：{test_tickets!r}",
        )
        _assert(
            tasks.get("P-TASK", {}).get("status") == "BLOCKED",
            f"#35b H reject 后下游 P-TASK 应 BLOCKED：{tasks.get('P-TASK')!r}",
        )
        running_tickets = [
            ticket.get("id")
            for ticket in _tickets(final_state)
            if ticket.get("status") == "RUNNING"
        ]
        running_tasks = [
            task.get("id")
            for task in final_state.get("tasks") or []
            if isinstance(task, dict) and task.get("status") == "RUNNING"
        ]
        _assert(
            not running_tickets and not running_tasks,
            f"#35b H 终态不得残留 RUNNING 票/任务：tickets={running_tickets!r} "
            f"tasks={running_tasks!r}",
        )
        events = _events(run_dir)
        _assert(
            not any(
                event.get("event") == "ticket_finished"
                and event.get("task_id") == "P-TEST"
                and event.get("status") == "DONE"
                for event in events
            ),
            "#35b H P-TEST 不应产生 DONE ticket_finished 事件",
        )
        _require_event(
            events,
            "adjudication_received",
            task_id="P-DESIGN",
            decision="reject",
            reason=reject_payload["reason"],
        )
        _require_event(events, "run_status_changed", to="failed")
        _assert(
            not _matching_events(events, "human_accept")
            and not _matching_events(events, "merge_completed")
            and not _matching_events(events, "changelog_appended"),
            f"#35b H reject 不得产生 accept/merge/changelog 事件：{events[-12:]!r}",
        )
        _assert(
            _changelog_entries(run_dir) == [],
            f"#35b H 纯规划 run reject 不应有 changelog 条目：{_changelog_entries(run_dir)!r}",
        )
        failed_event = _assert_no_post_seal_writes(run_dir, final_state, events)
        _assert(
            failed_event.get("phase") == "human_reject"
            and isinstance(failed_event.get("failed_at"), str)
            and bool(failed_event["failed_at"].strip()),
            f"#35b H run_failed 缺少 phase=human_reject/failed_at：{failed_event!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35b H failed run 未封存：{final_manifest!r}",
        )
        _assert_consistency(run_dir, final_state)
        _assert((done / name).is_file(), f"#35b H 缺少 done/{name}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        provider.clear_hold()
        if running is not None and running.proc.poll() is None:
            _kill_process_tree(running.proc)


def _scenario_i(root: Path, base_url: str) -> None:
    """Reject a NEEDS_HUMAN doc while explicitly paused: terminal precedence, no post-seal writes."""
    _, running, run_dir = _launch(
        root,
        "run-i",
        base_url,
        "#35B-I",
        "paused doc reject terminal",
        "se35b-i",
    )
    provider = _provider()
    snapshot = _snapshotter(run_dir, running, provider)
    control = run_dir / "control"
    done = control / "done"
    name_pause = "00000000-0000-4000-843b-000000000801.json"
    name_reject = "00000000-0000-4000-843b-000000000802.json"
    try:
        state = _wait_live(
            run_dir,
            running,
            lambda item: (
                item.get("status") == "needs_human"
                and _task_map(item).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN"
                and len(_attempts(_task_map(item).get("P-DESIGN"))) == 3
                and _task_map(item).get("P-TEST", {}).get("status") == "DONE"
            ),
            60,
            "#35b I P-DESIGN 耗尽 NEEDS_HUMAN 且独立 P-TEST 完成",
            snapshot,
        )
        _assert_exhausted_doc(state, "P-DESIGN", expected_kind="doc")
        pause_payload = {"type": "pause"}
        _place_json(run_dir, name_pause, pause_payload)
        _wait_done(run_dir, running, name_pause, pause_payload, snapshot, 20)
        paused_state = _wait_live(
            run_dir,
            running,
            lambda item: item.get("status") == "paused",
            20,
            "#35b I pause 后 run 应进入 paused 且常驻存活",
            snapshot,
        )
        _assert(
            _task_map(paused_state).get("P-DESIGN", {}).get("status") == "NEEDS_HUMAN",
            f"#35b I pause 不应改变 P-DESIGN 的 NEEDS_HUMAN 状态\n{snapshot()}",
        )
        reject_payload = {
            "type": "adjudicate",
            "task_id": "P-DESIGN",
            "decision": "reject",
            "reason": "reject design doc while paused",
        }
        _place_json(run_dir, name_reject, reject_payload)
        _wait_done(run_dir, running, name_reject, reject_payload, snapshot, 25)
        final_state, final_manifest = _wait_terminal(run_dir, running, "failed", 45, snapshot)
        _assert(
            "Traceback" not in running.stderr() and "RuntimeError" not in running.stderr(),
            f"#35b I 暂停态 reject 后常驻退出不得有 traceback：\n{running.tail()}",
        )
        tasks = _task_map(final_state)
        _assert(
            final_state.get("status") == "failed"
            and tasks.get("P-DESIGN", {}).get("status") == "FAILED"
            and tasks.get("P-TEST", {}).get("status") == "DONE"
            and tasks.get("P-TASK", {}).get("status") == "BLOCKED",
            f"#35b I 暂停态 reject 终态异常：status={final_state.get('status')!r} "
            f"{ {tid: tasks.get(tid, {}).get('status') for tid in ('P-DESIGN', 'P-TEST', 'P-TASK')} }\n"
            f"{snapshot()}",
        )
        p_tickets = _tickets_for_task(final_state, "P-DESIGN")
        _assert(
            len(p_tickets) == 3 and all(ticket.get("status") == "FAILED" for ticket in p_tickets),
            f"#35b I reject 后 P-DESIGN 票应全部结算 FAILED：{p_tickets!r}",
        )
        running_tickets = [
            ticket.get("id")
            for ticket in _tickets(final_state)
            if ticket.get("status") == "RUNNING"
        ]
        running_tasks = [
            task.get("id")
            for task in final_state.get("tasks") or []
            if isinstance(task, dict) and task.get("status") == "RUNNING"
        ]
        _assert(
            not running_tickets and not running_tasks,
            f"#35b I 终态不得残留 RUNNING 票/任务：tickets={running_tickets!r} "
            f"tasks={running_tasks!r}",
        )
        events = _events(run_dir)
        _require_event(events, "run_status_changed", to="paused")
        _require_event(
            events,
            "adjudication_received",
            task_id="P-DESIGN",
            decision="reject",
            reason=reject_payload["reason"],
        )
        _require_event(events, "run_status_changed", **{"from": "paused", "to": "failed"})
        _assert(
            not _matching_events(events, "human_accept")
            and not _matching_events(events, "merge_completed")
            and not _matching_events(events, "changelog_appended"),
            f"#35b I reject 不得产生 accept/merge/changelog 事件：{events[-12:]!r}",
        )
        _assert(
            _changelog_entries(run_dir) == [],
            f"#35b I 纯规划 run reject 不应有 changelog 条目：{_changelog_entries(run_dir)!r}",
        )
        failed_event = _assert_no_post_seal_writes(run_dir, final_state, events)
        _assert(
            failed_event.get("phase") == "human_reject"
            and isinstance(failed_event.get("failed_at"), str)
            and bool(failed_event["failed_at"].strip()),
            f"#35b I run_failed 缺少 phase=human_reject/failed_at：{failed_event!r}",
        )
        _assert(
            isinstance(final_manifest.get("sealed_at"), str)
            and bool(final_manifest["sealed_at"].strip()),
            f"#35b I failed run 未封存：{final_manifest!r}",
        )
        _assert_no_doc_quarantine(run_dir, final_state, "P-DESIGN")
        _assert_consistency(run_dir, final_state)
        for name in (name_pause, name_reject):
            _assert((done / name).is_file(), f"#35b I 缺少 done/{name}")
        _assert_stdout_run_id(running, run_dir)
    finally:
        if running.proc.poll() is None:
            _kill_process_tree(running.proc)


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
            f"#35b git {' '.join(args)} 失败 rc={proc.returncode}: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc.stdout.strip()


PROVIDER: FakeProvider | None = None


def _provider() -> FakeProvider:
    assert PROVIDER is not None, "#35b provider not initialized"
    return PROVIDER


def main() -> int:
    global _REVIEWER_PROMPT, PROVIDER
    _assert(UV is not None, "#35b 找不到 uv，无法启动 se run")
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        _REVIEWER_PROMPT = prompt_path.read_text(encoding="utf-8-sig")
    provider = FakeProvider(_REVIEWER_PROMPT)
    PROVIDER = provider
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    root = Path(tempfile.mkdtemp(prefix="se-verify-35b-"))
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
            f"OK #35b doc-adjudicate "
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
