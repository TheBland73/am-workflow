#!/usr/bin/env python3
"""#30 验收：编码审查闭环（reviewer 票、返工、审查产物与 changelog 门控）。

本脚本由不实现该票的一方编写（D-098）。全程离线：本地假 OpenAI 兼容服务
提供七份规划文档并按队列脚本化返回 reviewer 响应；临时 ``se.toml`` 把
``[model]`` 指向假服务、把 ``claude`` 指向脚本化假 harness；经公开入口
``uv run --project <worktree> se run --idea ...`` 跑三个场景：

1. 首次审查 ``NOT_CONFIRMED``、第二次 ``PASSED`` → 任务 DONE / attempt==2 /
   changelog 1 行 / 无隔离区 / 两张 reviewer 票 / review 产物结论 PASSED。
2. 连续三次 ``NOT_CONFIRMED`` → NEEDS_HUMAN / attempt==3 / retry_scheduled==2 /
   quarantine_created==1 / 无 changelog / 三张 reviewer 票均 NOT_CONFIRMED。
3. 首次 reviewer 契约失败（schema 非法）→ FAIL_CONTRACT 并正常重试，第二次
   PASSED → 任务 DONE / attempt==2 / 失败 reviewer 票 FAILED+error / 下一张 DONE。

同时断言捕获的 reviewer 请求带角色 ``model.direct``、reviewer prompt、
任务上下文 T1.1、完整 diff（含未跟踪 ``src/app.py`` 内容标记）与 design_section。

当前 main 尚无审查闭环，场景 1 应报清晰的 AssertionError。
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

import yaml

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")
DIFF_MARKER = "review-diff-marker-30"
DESIGN_HEADING = "## 1. 架构总览"
DESIGN_BODY = "se.run → Orchestrator → provider adapter"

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
app.write_text("def main():\n    print('review-diff-marker-30')\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [
        {"type": "log", "ref": "src/app.py", "summary": "created app with review diff marker"}
    ],
    "payload": {},
    "self_report": "30 fake CLI",
}
if not result_path:
    raise SystemExit("fake claude: missing result_path")
Path(result_path).write_text(json.dumps(envelope), encoding="utf-8")
print(f"fake claude ticket={ticket.get('id')} attempt={ticket.get('attempt_no')}", flush=True)
"""


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()


def _unescape_unicode(text: str) -> str:
    return re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda match: chr(int(match.group(1), 16)),
        text,
    )


def _contains(haystack: str, needle: str) -> bool:
    return needle in haystack or needle in _unescape_unicode(haystack)


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return value["text"]
    return ""


def _split_messages(messages: Any) -> tuple[str, str]:
    system_parts: list[str] = []
    user_parts: list[str] = []
    all_parts: list[str] = []
    if not isinstance(messages, list):
        return "", ""
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        text = _message_text(message.get("content"))
        all_parts.append(text)
        role = message.get("role")
        if role == "system":
            system_parts.append(text)
        elif role == "user":
            user_parts.append(text)
        elif role is None:
            (system_parts if index == 0 else user_parts).append(text)
    if not system_parts and not user_parts and all_parts:
        return all_parts[0], "\n".join(all_parts[1:])
    return "\n".join(system_parts), "\n".join(user_parts)


def _review_content(verdict: str) -> str:
    rubric_status = "PASSED" if verdict == "PASSED" else "FAILED"
    evidence = (
        f"src/app.py:2 含 {DIFF_MARKER}"
        if verdict == "PASSED"
        else "src/app.py:2 尚不满足 design_section"
    )
    payload = {
        "verdict": verdict,
        "rubric": [
            {
                "item": "实现符合 design_section 与 allowed_files",
                "status": rubric_status,
                "evidence": evidence,
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


class FakeProvider:
    """OpenAI-compatible server state: planning docs + scripted reviewer replies."""

    def __init__(self, review_responses: list[str], reviewer_prompt: str) -> None:
        self._review_responses = list(review_responses)
        self._reviewer_prompt = _normalize(reviewer_prompt)
        self._lock = threading.Lock()
        self._planning_index = 0
        self.planning_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []

    def _is_review(self, system: str, user: str) -> bool:
        combined = f"{system}\n{user}"
        if '"verdict"' in combined:
            return True
        if self._reviewer_prompt and self._reviewer_prompt in _normalize(system):
            return True
        if "reviewer（审查者）" in system or "只读审查 diff" in system:
            return True
        return "verdict" in system and "rubric" in system

    def respond(self, body: dict[str, Any]) -> str:
        messages = body.get("messages") or []
        system, user = _split_messages(messages)
        record: dict[str, Any] = {
            "model": body.get("model"),
            "messages": messages,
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
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            return json.dumps(
                ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "30 review loop"
                ),
                ensure_ascii=False,
            )
        if ticket_15e._is_evaluation_schema(schema):
            return json.dumps(ticket_15e.review_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_author_schema(schema):
            return json.dumps(ticket_15e.author_payload(system, user), ensure_ascii=False)
        if ticket_15e._is_discussion_request(system, user):
            with self._lock:
                self.planning_requests.append({**record, "artifact": "discussion.md"})
            return json.dumps(ticket_15e.DISCUSSION_PAYLOAD, ensure_ascii=False)
        with self._lock:
            index = self._planning_index
            self._planning_index += 1
            combined = f"{system}\n{user}"
            artifact = ticket_15e._infer_artifact(combined, index)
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
                "id": "chatcmpl-30",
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
    run_dir: Path
    state: dict[str, Any]
    events: list[dict[str, Any]]
    manifest: dict[str, Any]
    graph: dict[str, Any]
    provider: FakeProvider


def _write_fake_claude(work: Path) -> Path:
    script = work / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    return script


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
        if name.upper().startswith("ANTHROPIC_") or name in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}:
            env.pop(name, None)
    env["SE_PROVIDER"] = "1"
    env["SE_MODEL_PROVIDER"] = "openai"
    env["SE_FAKE_KEY"] = "offline-test-key"
    return env


def _run_se(work: Path, tag: str, *, no_wait: bool = False) -> subprocess.CompletedProcess[str]:
    _assert(UV is not None, "找不到 uv，无法启动 se run")
    idea = f"30：审查闭环 {tag}"
    if no_wait:
        driver = (
            f"import se; run_dir = se.run({idea!r}, wait_for_control=False); print(run_dir.name)"
        )
        cmd = ["uv", "run", "--project", str(REPO), "python", "-c", driver]
    else:
        cmd = ["uv", "run", "--project", str(REPO), "se", "run", "--idea", idea]
    return subprocess.run(
        cmd,
        cwd=work,
        env=_clean_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )


def _run_id(proc: subprocess.CompletedProcess[str]) -> str | None:
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"#30 缺少 {label}：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _assert(isinstance(data, dict), f"#30 {label} 顶层不是对象：{type(data).__name__}")
    return data


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    _assert(path.is_file(), f"#30 缺少 events.jsonl：{path}")
    events = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return [event for event in events if isinstance(event, dict)]


def _find_task(state: dict[str, Any], task_id: str) -> dict[str, Any]:
    tasks = state.get("tasks") or []
    task = next(
        (item for item in tasks if isinstance(item, dict) and item.get("id") == task_id),
        None,
    )
    _assert(task is not None, f"#30 state.tasks 缺少 {task_id}：{[t.get('id') for t in tasks]}")
    return task


def _reviewer_tickets(state: dict[str, Any]) -> list[dict[str, Any]]:
    tickets = [
        ticket
        for ticket in state.get("tickets") or []
        if isinstance(ticket, dict)
        and ticket.get("role") == "reviewer"
        and ticket.get("task_id") == "T1.1"
    ]
    tickets.sort(key=lambda item: item.get("attempt_no") or 0)
    return tickets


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


def _truthy(value: Any) -> bool:
    if isinstance(value, (list, tuple, dict, str)):
        return bool(value)
    return value is not None


def _assert_reviewer_ticket(
    ticket: dict[str, Any],
    attempt_no: int,
    status: str,
    verdict: str | None,
    *,
    need_evidence: bool = True,
) -> None:
    _assert(ticket.get("task_id") == "T1.1", f"#30 reviewer 票 task_id 错误：{ticket!r}")
    _assert(ticket.get("role") == "reviewer", f"#30 不是 reviewer 票：{ticket!r}")
    _assert(
        ticket.get("executor") == "direct",
        f"#30 reviewer 票应走 direct 执行路径，实际 executor={ticket.get('executor')!r}",
    )
    _assert(
        ticket.get("node_id") == "N_review",
        f"#30 reviewer 票 node_id={ticket.get('node_id')!r}，期望 'N_review'",
    )
    _assert(
        ticket.get("attempt_no") == attempt_no,
        f"#30 reviewer 票 attempt_no={ticket.get('attempt_no')!r}，期望 {attempt_no}",
    )
    _assert(
        ticket.get("status") == status,
        f"#30 reviewer 票（attempt {attempt_no}）status={ticket.get('status')!r}，期望 {status!r}",
    )
    if verdict is not None:
        actual = _ticket_verdict(ticket)
        _assert(
            actual == verdict,
            f"#30 reviewer 票（attempt {attempt_no}）verdict={actual!r}，期望 {verdict!r}",
        )
    if need_evidence:
        _assert(
            _truthy(ticket.get("evidence")),
            f"#30 reviewer 票（attempt {attempt_no}）evidence 为空：{ticket!r}",
        )


def _assert_attempt_links(task: dict[str, Any], tickets: list[dict[str, Any]]) -> None:
    attempts = task.get("attempts") or []
    for index, ticket in enumerate(tickets):
        attempt = attempts[index] if index < len(attempts) else None
        _assert(isinstance(attempt, dict), f"#30 缺少第 {index + 1} 次尝试记录")
        ids = attempt.get("ticket_ids")
        _assert(
            isinstance(ids, list) and ticket.get("id") in ids,
            f"#30 attempt {index + 1} 的 ticket_ids 未包含 reviewer 票 id "
            f"{ticket.get('id')!r}：{ids!r}",
        )


def _changelog_lines(run_dir: Path) -> list[str]:
    path = run_dir / "artifacts" / "changelog.ndjson"
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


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


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(event.get("event") or "") for event in events]


def _reviewer_prompt_text() -> str:
    return (REPO / "roles" / "reviewer" / "prompt.md").read_text(encoding="utf-8-sig")


def _reviewer_model() -> str:
    path = REPO / "roles" / "reviewer" / "role.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    _assert(isinstance(data, dict), f"#30 roles/reviewer/role.yaml 不是映射：{path}")
    _assert(
        data.get("executor") == "direct",
        f"#30 roles/reviewer/role.yaml executor={data.get('executor')!r}，期望 'direct'",
    )
    model = data.get("model")
    direct = model.get("direct") if isinstance(model, dict) else None
    _assert(
        isinstance(direct, str) and bool(direct.strip()),
        f"#30 roles/reviewer/role.yaml model.direct 必须是非空字符串：{direct!r}",
    )
    return direct


def _check_review_requests(result: RunResult) -> None:
    expected_model = _reviewer_model()
    prompt_text = _normalize(_reviewer_prompt_text())
    requests = result.provider.review_requests
    _assert(requests, "#30 场景1：没有捕获到任何 reviewer 模型请求")
    for number, request in enumerate(requests, start=1):
        _assert(
            request.get("model") == expected_model,
            f"#30 reviewer 第 {number} 次请求 model={request.get('model')!r}，"
            f"期望角色配置 model.direct={expected_model!r}",
        )
        system = str(request.get("system") or "")
        _assert(
            prompt_text in _normalize(system),
            f"#30 reviewer 第 {number} 次请求 system 未包含 roles/reviewer/prompt.md 的文本",
        )
        _assert(
            request.get("response_format") == {"type": "json_object"},
            f"#30 reviewer 第 {number} 次请求 response_format={request.get('response_format')!r}",
        )
        user = str(request.get("user") or "")
        _assert(
            _contains(user, "T1.1"),
            f"#30 reviewer 第 {number} 次请求 user 未包含任务/票上下文 T1.1",
        )
        _assert(
            _contains(user, DIFF_MARKER),
            f"#30 reviewer 第 {number} 次请求 user 未包含完整 diff 的未跟踪文件内容标记 "
            f"{DIFF_MARKER!r}",
        )
        _assert(
            _contains(user, DESIGN_HEADING),
            f"#30 reviewer 第 {number} 次请求 user 未包含 design_section 标题 {DESIGN_HEADING!r}",
        )
        _assert(
            _contains(user, DESIGN_BODY),
            f"#30 reviewer 第 {number} 次请求 user 未包含 design_section 正文 {DESIGN_BODY!r}",
        )


def _check_graph_trace(result: RunResult) -> None:
    workflow = result.graph.get("workflow") or {}
    nodes = {node.get("id"): node for node in workflow.get("nodes") or [] if isinstance(node, dict)}
    review_node = nodes.get("N_review")
    _assert(isinstance(review_node, dict), "#30 graph.json workflow.nodes 缺少 N_review")
    _assert(
        review_node.get("role") == "reviewer",
        f"#30 N_review role={review_node.get('role')!r}，期望 'reviewer'",
    )
    _assert(review_node.get("type") == "review", f"#30 N_review type={review_node.get('type')!r}")
    task = _find_task(result.state, "T1.1")
    tickets = _reviewer_tickets(result.state)
    _assert_attempt_links(task, tickets)
    for ticket in tickets:
        _assert(
            ticket.get("executor") == "direct",
            f"#30 reviewer 票 executor={ticket.get('executor')!r}，期望 'direct'",
        )


def _check_scenario_1(result: RunResult) -> None:
    state = result.state
    task = _find_task(state, "T1.1")
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(
        len(result.provider.review_requests) == 2,
        f"#30 场景1：期望捕获 2 次 reviewer 请求（NOT_CONFIRMED 后 PASSED），"
        f"实际 {len(result.provider.review_requests)} 次；run={result.run_id} "
        f"status={state.get('status')!r} T1.1 outcomes={outcomes!r}",
    )
    _assert(state.get("status") == "completed", f"#30 场景1 run status={state.get('status')!r}")
    _assert(task.get("status") == "DONE", f"#30 场景1 T1.1 status={task.get('status')!r}")
    _assert(task.get("attempt") == 2, f"#30 场景1 T1.1 attempt={task.get('attempt')!r}，期望 2")
    _assert(len(attempts) == 2, f"#30 场景1 T1.1 attempts 长度 {len(attempts)}，期望 2")
    _assert(
        outcomes == ["FAIL_REVIEW", "PASS"],
        f"#30 场景1 outcomes={outcomes!r}，期望 ['FAIL_REVIEW', 'PASS']",
    )

    review_tickets = _reviewer_tickets(state)
    _assert(
        len(review_tickets) == 2,
        f"#30 场景1 期望 2 张 reviewer 票，实际 {len(review_tickets)} 张：{review_tickets!r}",
    )
    _assert_reviewer_ticket(review_tickets[0], 1, "DONE", "NOT_CONFIRMED")
    _assert_reviewer_ticket(review_tickets[1], 2, "DONE", "PASSED")
    _assert_attempt_links(task, review_tickets)

    prior_recorded = _truthy(attempts[1].get("prior_evidence"))
    if not prior_recorded:
        prior_recorded = any(
            isinstance(ticket, dict)
            and ticket.get("task_id") == "T1.1"
            and ticket.get("role") in {"coder", "fixer"}
            and ticket.get("attempt_no") == 2
            and _truthy(ticket.get("prior_evidence"))
            for ticket in state.get("tickets") or []
        )
    _assert(
        prior_recorded, "#30 场景1：attempt 2 未记录 prior_evidence（尝试记录与 coding 票均无）"
    )

    lines = _changelog_lines(result.run_dir)
    _assert(
        len(lines) == 1,
        f"#30 场景1 changelog.ndjson 期望恰好 1 行，实际 {len(lines)} 行：{lines!r}",
    )
    entry = json.loads(lines[0])
    _assert(
        isinstance(entry, dict) and entry.get("task_id") == "T1.1",
        f"#30 场景1 changelog 行缺少 task_id T1.1：{lines[0]!r}",
    )

    _assert(
        not (result.run_dir / "quarantine" / "T1.1").exists(),
        "#30 场景1 不应存在 quarantine/T1.1",
    )
    _assert(
        "quarantine_created" not in _event_names(result.events),
        "#30 场景1 events 不应含 quarantine_created",
    )

    review_artifact = result.run_dir / "artifacts" / "review" / "T1.1.md"
    _assert(review_artifact.is_file(), f"#30 场景1 缺少审查产物：{review_artifact}")
    section = _markdown_section(review_artifact.read_text(encoding="utf-8"), "## 结论")
    _assert(section is not None, "#30 场景1 审查产物缺少 '## 结论' 章节")
    _assert(
        "PASSED" in section and "NOT_CONFIRMED" not in section,
        f"#30 场景1 审查产物结论与最终 PASSED 不一致：{section!r}",
    )

    for ticket in review_tickets:
        matches = [
            event
            for event in result.events
            if event.get("task_id") == "T1.1"
            and event.get("attempt") == ticket["attempt_no"]
            and (event.get("ticket") == ticket.get("id") or event.get("node") == "N_review")
            and (
                event.get("event") == "ticket_finished" or "finish" in str(event.get("event") or "")
            )
        ]
        _assert(
            matches,
            f"#30 场景1 events 缺少 reviewer 票 {ticket.get('id')!r} 的 ticket_finished 追溯"
            f"（attempt={ticket['attempt_no']}）",
        )
        _assert(
            any(event.get("status") == "DONE" for event in matches),
            f"#30 场景1 reviewer 票 {ticket.get('id')!r} 的完成事件状态不是 DONE：{matches!r}",
        )

    _assert(
        bool(result.manifest.get("sealed_at")),
        f"#30 场景1 manifest.sealed_at 为空：{result.manifest!r}",
    )
    _check_review_requests(result)
    _check_graph_trace(result)


def _check_scenario_2(result: RunResult) -> None:
    state = result.state
    task = _find_task(state, "T1.1")
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(
        len(result.provider.review_requests) == 3,
        f"#30 场景2：期望捕获 3 次 reviewer 请求，实际 {len(result.provider.review_requests)} 次；"
        f"run={result.run_id} status={state.get('status')!r} outcomes={outcomes!r}",
    )
    _assert(state.get("status") == "needs_human", f"#30 场景2 run status={state.get('status')!r}")
    _assert(task.get("status") == "NEEDS_HUMAN", f"#30 场景2 T1.1 status={task.get('status')!r}")
    _assert(task.get("attempt") == 3, f"#30 场景2 T1.1 attempt={task.get('attempt')!r}，期望 3")
    _assert(len(attempts) == 3, f"#30 场景2 T1.1 attempts 长度 {len(attempts)}，期望 3")
    _assert(
        outcomes == ["FAIL_REVIEW", "FAIL_REVIEW", "FAIL_REVIEW"],
        f"#30 场景2 outcomes={outcomes!r}，期望三次 FAIL_REVIEW",
    )

    review_tickets = _reviewer_tickets(state)
    _assert(
        len(review_tickets) == 3,
        f"#30 场景2 期望 3 张 reviewer 票，实际 {len(review_tickets)} 张：{review_tickets!r}",
    )
    for attempt_no in (1, 2, 3):
        _assert_reviewer_ticket(review_tickets[attempt_no - 1], attempt_no, "DONE", "NOT_CONFIRMED")
    _assert_attempt_links(task, review_tickets)

    _assert(
        result.manifest.get("sealed_at") is None,
        f"#30 场景2 manifest.sealed_at 应为 None：{result.manifest!r}",
    )
    names = _event_names(result.events)
    _assert(
        names.count("retry_scheduled") == 2,
        f"#30 场景2 retry_scheduled={names.count('retry_scheduled')}，期望 2",
    )
    _assert(
        names.count("quarantine_created") == 1,
        f"#30 场景2 quarantine_created={names.count('quarantine_created')}，期望 1",
    )
    lines = _changelog_lines(result.run_dir)
    _assert(
        len(lines) == 0,
        f"#30 场景2 未通过审查不得写 changelog，实际 {len(lines)} 行：{lines!r}",
    )
    _assert(
        (result.run_dir / "quarantine" / "T1.1").is_dir(),
        f"#30 场景2 缺少隔离区目录：{result.run_dir / 'quarantine' / 'T1.1'}",
    )


def _check_scenario_3(result: RunResult) -> None:
    state = result.state
    task = _find_task(state, "T1.1")
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts if isinstance(item, dict)]
    _assert(
        len(result.provider.review_requests) == 2,
        f"#30 场景3：期望捕获 2 次 reviewer 请求，实际 {len(result.provider.review_requests)} 次；"
        f"run={result.run_id} status={state.get('status')!r} outcomes={outcomes!r}",
    )
    _assert(state.get("status") == "completed", f"#30 场景3 run status={state.get('status')!r}")
    _assert(task.get("status") == "DONE", f"#30 场景3 T1.1 status={task.get('status')!r}")
    _assert(task.get("attempt") == 2, f"#30 场景3 T1.1 attempt={task.get('attempt')!r}，期望 2")
    _assert(len(attempts) == 2, f"#30 场景3 T1.1 attempts 长度 {len(attempts)}，期望 2")
    _assert(
        outcomes == ["FAIL_CONTRACT", "PASS"],
        f"#30 场景3 outcomes={outcomes!r}，期望 ['FAIL_CONTRACT', 'PASS']",
    )

    names = _event_names(result.events)
    _assert(
        names.count("retry_scheduled") == 1,
        f"#30 场景3 retry_scheduled={names.count('retry_scheduled')}，期望 1",
    )
    lines = _changelog_lines(result.run_dir)
    _assert(
        len(lines) == 1,
        f"#30 场景3 changelog.ndjson 期望 1 行，实际 {len(lines)} 行：{lines!r}",
    )

    review_tickets = _reviewer_tickets(state)
    _assert(
        len(review_tickets) == 2,
        f"#30 场景3 期望 2 张 reviewer 票，实际 {len(review_tickets)} 张：{review_tickets!r}",
    )
    failed, passed = review_tickets
    _assert_reviewer_ticket(failed, 1, "FAILED", None, need_evidence=False)
    error = failed.get("error")
    _assert(
        isinstance(error, str) and bool(error.strip()),
        f"#30 场景3 契约失败的 reviewer 票缺少 error：{failed!r}",
    )
    _assert_reviewer_ticket(passed, 2, "DONE", "PASSED")
    _assert_attempt_links(task, review_tickets)

    _assert(
        bool(result.manifest.get("sealed_at")),
        f"#30 场景3 manifest.sealed_at 为空：{result.manifest!r}",
    )
    review_artifact = result.run_dir / "artifacts" / "review" / "T1.1.md"
    _assert(review_artifact.is_file(), f"#30 场景3 缺少审查产物：{review_artifact}")
    section = _markdown_section(review_artifact.read_text(encoding="utf-8"), "## 结论")
    _assert(
        section is not None and "PASSED" in section,
        f"#30 场景3 最终通过后审查产物结论不是 PASSED：{section!r}",
    )


def _run_scenario(
    tag: str,
    review_responses: list[str],
    check: Any,
    *,
    no_wait: bool = False,
) -> str:
    provider = FakeProvider(review_responses, _reviewer_prompt_text())
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix=f"se-verify-30-{tag}-") as raw_tmp:
            work = Path(raw_tmp)
            script = _write_fake_claude(work)
            _write_config(work, base_url=base_url, script=script)
            proc = _run_se(work, tag, no_wait=no_wait)
            _assert(
                proc.returncode == 0,
                f"#30 场景{tag} se run 退出码 {proc.returncode}，期望 0\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            run_id = _run_id(proc)
            _assert(
                run_id is not None,
                f"#30 场景{tag} se run 没有打印 run-id；STDOUT：{proc.stdout!r}",
            )
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"#30 场景{tag} run 目录不存在：{run_dir}")
            result = RunResult(
                run_id=run_id,
                run_dir=run_dir,
                state=_read_json(run_dir / "state.json", "state.json"),
                events=_read_events(run_dir),
                manifest=_read_json(run_dir / "manifest.json", "manifest.json"),
                graph=_read_json(run_dir / "graph.json", "graph.json"),
                provider=provider,
            )
            check(result)
            return run_id
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    invalid_contract = json.dumps({"verdict": 123, "rubric": []}, ensure_ascii=False)
    run_1 = _run_scenario(
        "1",
        [_review_content("NOT_CONFIRMED"), _review_content("PASSED")],
        _check_scenario_1,
    )
    run_2 = _run_scenario(
        "2",
        [_review_content("NOT_CONFIRMED")] * 3,
        _check_scenario_2,
        no_wait=True,
    )
    run_3 = _run_scenario(
        "3",
        [invalid_contract, _review_content("PASSED")],
        _check_scenario_3,
    )
    model = _reviewer_model()
    print(f"OK #30 runs={run_1},{run_2},{run_3} review_requests=2,3,2 model={model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
