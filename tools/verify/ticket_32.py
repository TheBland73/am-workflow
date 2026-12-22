#!/usr/bin/env python3
"""#32 验收：闭合回路端到端（idea → 7 份规划文档 → T1.1 → gate → review → merge → changelog）。

本脚本由不实现该票的一方编写（D-098）。全程离线：本地假 OpenAI 兼容服务
提供七份规划文档，并按队列脚本化返回两次 reviewer 响应（首次 NOT_CONFIRMED、
第二次 PASSED）；临时 ``se.toml`` 把 ``[model]`` 指向假服务、把 ``claude``
指向脚本化假 harness；经公开入口 ``uv run --project <worktree> se run --idea ...``
在临时目录跑真实 git 仓库，断言完整闭合回路与清理状态。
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
from typing import Any

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")
MARKER = "closed-loop-marker-32"
PLANNING_ARTIFACTS = (
    "discussion.md",
    "proposal.md",
    "requirement.md",
    "spec.md",
    "design.md",
    "test.md",
    "task.md",
)
ALL_TASK_IDS = (
    "P-DISCUSSION",
    "P-GOAL",
    "P-PROPOSAL",
    "P-EVALUATION",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
    "T1.1",
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402  （复用其七份规划文档与请求辅助）

FAKE_CLAUDE = r"""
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
    raise SystemExit("fake claude: missing input package")


package = _package()
ticket = package.get("ticket") or package.get("ticket_data") or {}
result_path = package.get("result_path")
app = Path("src/app.py")
app.parent.mkdir(parents=True, exist_ok=True)
app.write_text("def main():\n    print('__MARKER__')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [
        {"type": "log", "ref": "src/app.py", "summary": "created app with closed-loop marker"}
    ],
    "payload": {},
    "self_report": "32 fake CLI",
}
if not result_path:
    raise SystemExit("fake claude: missing result_path")
Path(result_path).write_text(json.dumps(envelope), encoding="utf-8")
print(f"fake claude ticket={ticket.get('id')} attempt={ticket.get('attempt_no')}", flush=True)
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


def _review_content(verdict: str) -> str:
    rubric_status = "PASSED" if verdict == "PASSED" else "FAILED"
    evidence = (
        f"src/app.py:2 含 {MARKER}"
        if verdict == "PASSED"
        else "src/app.py:2 尚不满足 design_section"
    )
    payload = {
        "verdict": verdict,
        "rubric": [
            {
                "item": "closed-loop",
                "status": rubric_status,
                "evidence": evidence,
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


class FakeProvider:
    """OpenAI-compatible server: seven planning docs + scripted reviewer replies."""

    def __init__(self, review_responses: list[str], reviewer_prompt: str) -> None:
        self._review_responses = list(review_responses)
        self._reviewer_prompt = reviewer_prompt.strip()
        self._lock = threading.Lock()
        self._planning_index = 0
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []
        self.goal_requests: list[dict[str, Any]] = []
        self.evaluator_requests: list[dict[str, Any]] = []
        self.author_requests: list[dict[str, Any]] = []
        ticket_15e.PROPOSAL_HASHES.clear()

    def _is_review(self, system: str, user: str) -> bool:
        combined = f"{system}\n{user}"
        if '"verdict"' in combined:
            return True
        if self._reviewer_prompt and self._reviewer_prompt in system.strip():
            return True
        if "reviewer（审查者）" in system or "只读审查 diff" in system:
            return True
        return "verdict" in system and "rubric" in system

    def respond(self, body: dict[str, Any]) -> str:
        messages = body.get("messages") or []
        system, user = _split_messages(messages)
        record: dict[str, Any] = {
            "model": body.get("model"),
            "sender": "unknown",
            "system": system,
            "user": user,
            "response_format": body.get("response_format"),
        }
        if self._is_review(system, user):
            with self._lock:
                self.review_requests.append(record)
                if self._review_responses:
                    return self._review_responses.pop(0)
            return _review_content("PASSED")
        schema = ticket_15e._extract_schema(system)
        if ticket_15e._is_goal_schema(schema):
            with self._lock:
                self.goal_requests.append(record)
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "32 closed loop"
                ),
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
                self.planning_requests.append({**record, "artifact": "discussion.md"})
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        with self._lock:
            index = self._planning_index
            self._planning_index += 1
            artifact = ticket_15e._infer_artifact(f"{system}\n{user}", index)
            self.planning_requests.append({**record, "artifact": artifact})
        entry = next(item for item in ticket_15e.PLANNING if item[1] == artifact)
        content = ticket_15e._document(artifact, entry[2], entry[3], list(entry[4]))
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
                "id": "chatcmpl-32",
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


@dataclass
class RunResult:
    run_id: str
    work: Path
    run_dir: Path
    state: dict[str, Any]
    events: list[dict[str, Any]]
    manifest: dict[str, Any]
    provider: FakeProvider


def _write_config(work: Path, *, base_url: str, script: Path) -> None:
    (work / "se.toml").write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                'name = "offline-doc-model"',
                'api_key_env = "SE_FAKE_KEY"',
                "",
                "[harness]",
                'default = "claude"',
                f"claude_bin = {json.dumps(sys.executable)}",
                f"claude_args = [{json.dumps(str(script))}]",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        if name.upper().startswith("ANTHROPIC_") or name in {
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
        }:
            env.pop(name, None)
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    return env


def _git(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(project), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _git_text(project: Path, *args: str) -> str:
    return _git(project, *args).stdout.strip()


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"#32 缺少 {label}：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _assert(isinstance(data, dict), f"#32 {label} 顶层不是对象：{type(data).__name__}")
    return data


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"#32 缺少 events.jsonl：{path}")
    events = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return [event for event in events if isinstance(event, dict)]


def _frontmatter(text: str) -> dict[str, str]:
    _assert(text.startswith("---\n"), "规划文档缺少 frontmatter 起始行")
    end = text.find("\n---", 4)
    _assert(end != -1, "规划文档缺少 frontmatter 结束行")
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return fields


def _markdown_section(text: str, heading: str) -> str | None:
    lines = text.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        if line.strip() == heading:
            start = index + 1
            break
    if start is None:
        return None
    end = len(lines)
    for index in range(start, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    return "\n".join(lines[start:end])


def _ticket_verdict(ticket: dict[str, Any]) -> str | None:
    if isinstance(ticket.get("verdict"), str):
        return ticket["verdict"]
    for key in ("payload", "result"):
        value = ticket.get(key)
        if not isinstance(value, dict):
            continue
        if isinstance(value.get("verdict"), str):
            return value["verdict"]
        inner = value.get("payload")
        if isinstance(inner, dict) and isinstance(inner.get("verdict"), str):
            return inner["verdict"]
    return None


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(event.get("event") or "") for event in events]


def _check_run_state(result: RunResult) -> None:
    state, run_dir = result.state, result.run_dir
    _assert(
        bool(result.manifest.get("sealed_at")),
        f"#32 manifest.sealed_at 为空：{result.manifest!r}",
    )
    _assert(
        state.get("status") == "completed",
        f"#32 run status={state.get('status')!r}，期望 'completed'",
    )
    tasks = {task.get("id"): task for task in state.get("tasks") or [] if isinstance(task, dict)}
    _assert(
        set(ALL_TASK_IDS).issubset(tasks),
        f"#32 state.tasks 缺少任务：{sorted(set(ALL_TASK_IDS) - set(tasks))!r}",
    )
    _assert(
        len(tasks) == len(ALL_TASK_IDS),
        f"#32 state.tasks 期望 {len(ALL_TASK_IDS)} 个任务，实际 {len(tasks)}：{sorted(tasks)!r}",
    )
    for task_id in ALL_TASK_IDS:
        task = tasks[task_id]
        _assert(
            task.get("status") == "DONE",
            f"#32 任务 {task_id} status={task.get('status')!r}，期望 'DONE'",
        )

    main_task = tasks["T1.1"]
    attempts = main_task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(
        main_task.get("attempt") == 2,
        f"#32 T1.1 attempt={main_task.get('attempt')!r}，期望 2",
    )
    _assert(len(attempts) == 2, f"#32 T1.1 attempts 长度 {len(attempts)}，期望 2")
    _assert(
        outcomes == ["FAIL_REVIEW", "PASS"],
        f"#32 T1.1 outcomes={outcomes!r}，期望 ['FAIL_REVIEW', 'PASS']",
    )
    evaluation_state = state.get("evaluation") or {}
    _assert(
        evaluation_state.get("status") == "accepted"
        and evaluation_state.get("current_acceptance_id") == "acceptance-0001",
        f"#32 state.evaluation={evaluation_state!r}",
    )
    _assert(
        tasks["P-EVALUATION"].get("status") == "DONE"
        and tasks["P-EVALUATION"].get("evaluation_acceptance_id") == "acceptance-0001",
        f"#32 P-EVALUATION task={tasks['P-EVALUATION']!r}",
    )
    _assert(
        (run_dir / "targets" / "goal.json").is_file()
        and (run_dir / "targets" / "proposal-0001-r1.md").is_file()
        and (run_dir / "evaluations" / "eval-0001" / "decision.json").is_file()
        and (run_dir / "evaluations" / "eval-0001" / "evaluation.md").is_file()
        and (run_dir / "acceptances" / "acceptance-0001.json").is_file(),
        "#32 缺少 #45 评价目标/记录/接受文件",
    )

    names = _event_names(result.events)
    _assert(
        names.count("retry_scheduled") == 1,
        f"#32 retry_scheduled={names.count('retry_scheduled')}，期望 1",
    )
    _assert(
        names.count("quarantine_created") == 0,
        f"#32 quarantine_created={names.count('quarantine_created')}，期望 0",
    )
    _assert(
        state.get("quarantine") == [],
        f"#32 state.quarantine={state.get('quarantine')!r}，期望 []",
    )
    _assert(
        not (run_dir / "quarantine" / "T1.1").exists(),
        "#32 不应存在 quarantine/T1.1",
    )
    for task_id, task in tasks.items():
        _assert(
            task.get("status") != "RUNNING",
            f"#32 任务 {task_id} 仍为 RUNNING",
        )
    for ticket in state.get("tickets") or []:
        if isinstance(ticket, dict):
            _assert(
                ticket.get("status") != "RUNNING",
                f"#32 票 {ticket.get('id')!r} 仍为 RUNNING",
            )

    worktrees_root = result.work / ".se" / "worktrees" / result.run_id
    if worktrees_root.exists():
        leftovers = sorted(worktrees_root.rglob("*"))
        _assert(
            not leftovers,
            f"#32 成功闭合后遗留 worktree 文件：{[str(p) for p in leftovers]!r}",
        )


def _check_planning_and_review(result: RunResult) -> None:
    artifacts = result.run_dir / "artifacts"
    for artifact in PLANNING_ARTIFACTS:
        path = artifacts / artifact
        _assert(path.is_file(), f"#32 缺少规划产物：{path}")
        fields = _frontmatter(path.read_text(encoding="utf-8"))
        _assert(
            fields.get("doc_status") == "frozen",
            f"#32 {artifact} doc_status={fields.get('doc_status')!r}，期望 'frozen'",
        )

    review_artifact = artifacts / "review" / "T1.1.md"
    _assert(review_artifact.is_file(), f"#32 缺少审查产物：{review_artifact}")
    section = _markdown_section(review_artifact.read_text(encoding="utf-8"), "## 结论")
    _assert(section is not None, "#32 审查产物缺少 '## 结论' 章节")
    _assert(
        "PASSED" in section,
        f"#32 审查产物结论未包含 PASSED：{section!r}",
    )

    tickets = [
        ticket
        for ticket in result.state.get("tickets") or []
        if isinstance(ticket, dict)
        and ticket.get("role") == "reviewer"
        and ticket.get("task_id") == "T1.1"
    ]
    tickets.sort(key=lambda item: item.get("attempt_no") or 0)
    _assert(
        len(tickets) == 2,
        f"#32 期望 2 张 reviewer 票，实际 {len(tickets)} 张：{tickets!r}",
    )
    for index, (attempt_no, verdict) in enumerate([(1, "NOT_CONFIRMED"), (2, "PASSED")]):
        ticket = tickets[index]
        _assert(ticket.get("role") == "reviewer", f"#32 不是 reviewer 票：{ticket!r}")
        _assert(
            ticket.get("executor") == "direct",
            f"#32 reviewer 票 executor={ticket.get('executor')!r}，期望 'direct'",
        )
        _assert(
            ticket.get("node_id") == "N_review",
            f"#32 reviewer 票 node_id={ticket.get('node_id')!r}，期望 'N_review'",
        )
        _assert(
            ticket.get("status") == "DONE",
            f"#32 reviewer 票 attempt {attempt_no} status={ticket.get('status')!r}",
        )
        actual = _ticket_verdict(ticket)
        _assert(
            actual == verdict,
            f"#32 reviewer 票 attempt {attempt_no} verdict={actual!r}，期望 {verdict!r}",
        )
    _assert(
        len(result.provider.review_requests) >= 2,
        f"#32 捕获 reviewer 请求数 {len(result.provider.review_requests)}，期望 >= 2",
    )


def _check_project_and_changelog(result: RunResult) -> str:
    project = result.run_dir / "project"
    _assert(project.is_dir(), f"#32 project 仓库不存在：{project}")

    shown = _git_text(project, "show", "main:src/app.py")
    _assert(
        MARKER in shown,
        f"#32 main:src/app.py 缺少标记 {MARKER}：{shown!r}",
    )

    main_sha = _git_text(project, "rev-parse", "main")
    _assert(bool(main_sha), "#32 无法取得 project main HEAD")
    parents = _git_text(project, "rev-list", "--parents", "-n", "1", main_sha).split()
    _assert(
        len(parents) == 3,
        f"#32 main HEAD {main_sha} 不是双亲合并提交：{parents!r}",
    )
    merges = _git_text(project, "log", "--merges", "--format=%H").splitlines()
    _assert(merges, f"#32 main 没有合并提交（M={main_sha}）")
    _assert(
        main_sha in merges,
        f"#32 main HEAD {main_sha} 不在合并提交列表 {merges!r}",
    )
    status = _git_text(project, "status", "--porcelain")
    _assert(status == "", f"#32 project 工作区不干净：{status!r}")

    changelog = result.run_dir / "artifacts" / "changelog.ndjson"
    _assert(changelog.is_file(), f"#32 缺少 changelog.ndjson：{changelog}")
    lines = [line for line in changelog.read_text(encoding="utf-8").splitlines() if line.strip()]
    _assert(
        len(lines) == 1,
        f"#32 changelog.ndjson 期望恰好 1 行，实际 {len(lines)} 行：{lines!r}",
    )
    entry = json.loads(lines[0])
    _assert(isinstance(entry, dict), f"#32 changelog 行不是对象：{lines[0]!r}")
    _assert(
        entry.get("task_id") == "T1.1",
        f"#32 changelog.task_id={entry.get('task_id')!r}，期望 'T1.1'",
    )
    _assert(
        entry.get("commit") == main_sha,
        f"#32 changelog.commit={entry.get('commit')!r}，期望合并提交 {main_sha}",
    )
    files = entry.get("files_modified")
    _assert(isinstance(files, list), f"#32 files_modified 不是列表：{files!r}")
    _assert(
        all(isinstance(item, dict) for item in files),
        f"#32 files_modified 元素不是对象：{files!r}",
    )
    diff_names = sorted(
        path
        for path in _git_text(
            project, "diff", "--name-only", f"{main_sha}^1", main_sha
        ).splitlines()
        if path
    )
    actual_paths = sorted(str(item.get("path")) for item in files)
    _assert(
        actual_paths == diff_names,
        f"#32 files_modified paths={actual_paths!r}，期望合并 diff {diff_names!r}",
    )
    app_entry = next((item for item in files if item.get("path") == "src/app.py"), None)
    _assert(
        app_entry is not None and app_entry.get("change") == "created",
        f"#32 files_modified 缺少 src/app.py created：{files!r}",
    )
    _assert(
        (result.run_dir / "artifacts" / "CHANGELOG.md").is_file(),
        f"#32 缺少派生物 CHANGELOG.md：{result.run_dir / 'artifacts' / 'CHANGELOG.md'}",
    )
    return main_sha


def main() -> int:
    _assert(UV is not None, "#32 找不到 uv，无法启动 se run")
    reviewer_prompt = ""
    prompt_path = REPO / "roles" / "reviewer" / "prompt.md"
    if prompt_path.is_file():
        reviewer_prompt = prompt_path.read_text(encoding="utf-8-sig")

    provider = FakeProvider(
        [_review_content("NOT_CONFIRMED"), _review_content("PASSED")],
        reviewer_prompt,
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="se-verify-32-") as raw_tmp:
            work = Path(raw_tmp)
            script = work / "fake_claude.py"
            script.write_text(FAKE_CLAUDE.replace("__MARKER__", MARKER), encoding="utf-8")
            _write_config(work, base_url=base_url, script=script)
            proc = subprocess.run(
                [
                    "uv",
                    "run",
                    "--project",
                    str(REPO),
                    "se",
                    "run",
                    "--idea",
                    "32：闭合回路端到端验收",
                ],
                cwd=work,
                env=_clean_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
            _assert(
                proc.returncode == 0,
                f"#32 se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            run_id = lines[-1] if lines else None
            _assert(run_id is not None, f"#32 se run 没有打印 run-id；STDOUT：{proc.stdout!r}")
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"#32 run 目录不存在：{run_dir}")
            result = RunResult(
                run_id=run_id,
                work=work,
                run_dir=run_dir,
                state=_read_json(run_dir / "state.json", "state.json"),
                events=_read_events(run_dir),
                manifest=_read_json(run_dir / "manifest.json", "manifest.json"),
                provider=provider,
            )
            _check_run_state(result)
            _check_planning_and_review(result)
            merge_sha = _check_project_and_changelog(result)
            print(
                f"OK #32 run_id={run_id} merge={merge_sha} "
                f"review_requests={len(provider.review_requests)} "
                f"planning_requests={len(provider.planning_requests)}"
            )
            return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
