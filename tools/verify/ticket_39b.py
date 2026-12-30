#!/usr/bin/env python3
"""#39b 验收：讨论发言 response_to 校验、未收敛五字段与上游版本注入（D-098 独立编写）。

全程离线：经公开 CLI ``uv run --project <worktree> se run`` + loopback 假 OpenAI
兼容服务 + 假 claude harness 真实运行四个场景：

A. 首条 pm-R1 返回结构合法但 ``response_to=pm-R99``（不存在的发言 ID）-> 必须
   判无效发言（FAIL_CONTRACT 票、discussion.md 不落盘、P-DISCUSSION 不 DONE）；
   重试 attempt 2 的三条发言合法（risk 为空）收敛。断言 P-DISCUSSION DONE
   attempt=2、attempts=[FAIL_CONTRACT, PASS]、retry_scheduled(attempt=2)、
   discussion.md 只含 a2 轮三条合法发言、无 pm-R99/非法文本、run completed/sealed。
B. 每次讨论请求都返回非法发言（空 claim + 未知 response_to），重试上限 3 ->
   P-DISCUSSION NEEDS_HUMAN、3 次尝试均 FAIL_CONTRACT、讨论票状态
   [FAILED, FAILED, NEEDS_HUMAN]、retry_scheduled 2 次、run status needs_human、
   manifest.sealed_at 为 None、无 P-DISCUSSION quarantine、无下游文档。
C. 三轮角色每轮 risk 均非空且 stop=false、``[discussion] max_rounds = 1`` ->
   未收敛但正常完成。断言恰好 3 次讨论调用；``## open_questions`` 每条最终轮
   risk 一条且五字段完整非空、recheck_trigger 可判定、rechecker 在封闭词表；
   P-PROPOSAL / P-REQUIREMENT 用户 prompt 含最终 discussion.md 全文（含
   ``## open_questions`` 与风险文本）及 ``discussion@<final version>``；
   discussion.md frozen 且 version 合 D-069 哈希；doc_status_changed 含
   draft->approved 与 approved->frozen。
D. 把 C 的产物复制到临时 run 目录，经公开 ``se.runtime.PlanningExecutor.verify``：
   原样返回 0；删除 ``## open_questions`` 一节后返回非零。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

ROLES = ("pm", "architect", "planner")
ROUND = 1
DOWNSTREAM = ["proposal.md", "requirement.md", "spec.md", "design.md", "test.md", "task.md"]
PLACEHOLDER = "第 1 轮讨论开始：无上一轮记录。"
INVALID_ONCE_MARKER = "39B-INVALID-ONCE-39B"
RECHECKERS = {"human", "pm", "architect", "planner", "coder", "tester", "reviewer", "fixer"}
FIELDS = ("question", "positions", "default_choice", "recheck_trigger", "rechecker")
_BY_ARTIFACT = {item[1]: item for item in ticket_15e.PLANNING}
_FIELD_RE = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?(?:[-*+][ \t]+|\d+[.)][ \t]+)?"
    r"(?:\*\*|`+)?(question|positions|default_choice|recheck_trigger|rechecker)"
    r"(?:\*\*|`+)?[ \t]*[:：][ \t]*(.*)$"
)
_VAGUE = {"", "无", "暂无", "待定", "再看看", "视情况", "另行通知", "tbd", "todo", "n/a", "na"}
_VAGUE |= {"unknown", "placeholder", "...", "…", "-", "—", "null", "none"}


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n"), "缺少 frontmatter 起始行"
    end = text.find("\n---", 4)
    assert end != -1, "缺少 frontmatter 结束行"
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _body(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            close = end + len("\n---")
            if close < len(text) and text[close] == "\n":
                close += 1
            return text[close:].strip()
    return text.strip()


def _d069_version(text: str) -> str:
    lines = text.splitlines()
    normalized = "\n".join(line.rstrip() for line in lines if not line.startswith("version:"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]


def _document_for(artifact: str) -> str:
    _, _, doc_id, role, deps = _BY_ARTIFACT[artifact]
    return ticket_15e._document(artifact, doc_id, role, list(deps))


def _doc_artifact(system: str, index: int) -> str:
    for pattern in (
        r"artifact\s*必须等于\s*['\"]([A-Za-z0-9_.-]+\.md)['\"]",
        r"本轮只产出\s*([A-Za-z0-9_.-]+\.md)",
    ):
        match = re.search(pattern, system)
        if match and match.group(1) in DOWNSTREAM:
            return match.group(1)
    return DOWNSTREAM[min(index, len(DOWNSTREAM) - 1)]


def _is_discussion_request(schema: Any, system: str) -> bool:
    props = schema.get("properties") if isinstance(schema, dict) else None
    if isinstance(props, dict) and "claim" in props and "response_to" in props:
        return True
    return "【角色视角】" in system and "多智能体讨论" in system


def _discussion_role(system: str) -> str:
    match = re.search(r"【角色视角】(pm|architect|planner)", system)
    if match:
        return match.group(1)
    markers = {
        "pm": ("提案", "用户价值", "范围取舍"),
        "architect": ("可行性", "架构", "边界风险"),
        "planner": ("可执行性", "依赖顺序", "拆票代价"),
    }
    hits = [role for role, words in markers.items() if all(word in system for word in words)]
    return hits[0] if len(hits) == 1 else "unknown"


def _is_review_request(system: str, user: str) -> bool:
    combined = f"{system}\n{user}"
    if '"verdict"' in combined or "reviewer（审查者）" in system or "只读审查 diff" in system:
        return True
    return "verdict" in system and "rubric" in system


class FakeProvider:
    def __init__(self, tag: str, mode: str) -> None:
        self.tag, self.mode = tag, mode
        self.lock = threading.Lock()
        self.discussion_requests: list[dict[str, Any]] = []
        self.doc_requests: list[dict[str, Any]] = []
        self.review_requests: list[dict[str, Any]] = []
        self.goal_requests: list[dict[str, Any]] = []
        self.evaluator_requests: list[dict[str, Any]] = []
        self.author_requests: list[dict[str, Any]] = []
        ticket_15e.PROPOSAL_HASHES.clear()

    def discussion_request(self, role: str, system: str, user: str, schema: Any) -> dict[str, Any]:
        with self.lock:
            seq = len(self.discussion_requests) + 1
            prior = re.findall(r"(?m)^###\s+([a-z]+-R\d+)\s*$", user)
            round_match = re.search(r"(?m)^-\s*round:\s*(\d+)", user)
            round_no = int(round_match.group(1)) if round_match else 1
            if self.mode == "invalid_once" and seq == 1:
                payload = {
                    "claim": INVALID_ONCE_MARKER,
                    "evidence": [{"ref": "39B-ref-invalid", "quote": "invalid response_to"}],
                    "risk": "",
                    "response_to": "pm-R99",
                    "stop": False,
                }
                kind = "invalid_once"
            elif self.mode == "always_invalid":
                payload = {
                    "claim": "",
                    "evidence": [{"ref": "39B-ref-persistent", "quote": "empty claim"}],
                    "risk": "",
                    "response_to": "pm-R99",
                    "stop": False,
                }
                kind = "invalid_persistent"
            else:
                risk = f"39B-RISK-{role}-R{round_no}" if self.mode == "unconverged" else ""
                payload = {
                    "claim": f"39B-CLAIM-{role}-R{round_no}-req{seq}",
                    "evidence": [
                        {
                            "ref": f"39B-ref-{role}-R{round_no}-req{seq}",
                            "quote": f"39B-quote-{role}-R{round_no}-req{seq}",
                        }
                    ],
                    "risk": risk,
                    "response_to": prior[-1] if prior else None,
                    "stop": False,
                }
                kind = "valid"
            self.discussion_requests.append(
                {
                    "system": system,
                    "user": user,
                    "schema": schema,
                    "role": role,
                    "round": round_no,
                    "seq": seq,
                    "kind": kind,
                    "utterance_id": f"{role}-R{round_no}",
                    "payload": payload,
                }
            )
            return payload

    def doc_request(self, system: str, user: str, schema: Any) -> str:
        with self.lock:
            artifact = _doc_artifact(system, len(self.doc_requests))
            self.doc_requests.append(
                {"system": system, "user": user, "schema": schema, "artifact": artifact}
            )
            return artifact


def _handler_for(provider: FakeProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = json.loads(
                self.rfile.read(int(self.headers.get("content-length", "0"))).decode("utf-8")
            )
            messages = body.get("messages") or []
            system = messages[0].get("content", "") if messages else ""
            user = messages[1].get("content", "") if len(messages) > 1 else ""
            schema = ticket_15e._extract_schema(system)
            if ticket_15e._is_goal_schema(schema):
                with provider.lock:
                    provider.goal_requests.append(
                        {"system": system, "user": user, "schema": schema}
                    )
                idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
                payload = ticket_15e._goal_payload(
                    idea_match.group(1).strip() if idea_match else "39b discussion"
                )
            elif ticket_15e._is_evaluation_schema(schema):
                with provider.lock:
                    payload_eval = ticket_15e.review_payload(system, user)
                    provider.evaluator_requests.append(
                        {"system": system, "user": user, "schema": schema, "response": payload_eval}
                    )
                payload = payload_eval
            elif ticket_15e._is_author_schema(schema):
                with provider.lock:
                    payload_author = ticket_15e.author_payload(system, user)
                    provider.author_requests.append(
                        {"system": system, "user": user, "schema": schema}
                    )
                payload = payload_author
            elif _is_discussion_request(schema, system):
                payload = provider.discussion_request(
                    _discussion_role(system), system, user, schema
                )
            elif _is_review_request(system, user):
                with provider.lock:
                    provider.review_requests.append(
                        {"system": system, "user": user, "schema": schema}
                    )
                payload = {
                    "verdict": "PASSED",
                    "rubric": [
                        {
                            "item": "offline reviewer stub",
                            "status": "PASSED",
                            "evidence": "ticket_39b fake provider",
                        }
                    ],
                }
            else:
                artifact = provider.doc_request(system, user, schema)
                content = _document_for(artifact)
                ticket_15e.remember_proposal(artifact, content)
                payload = {"artifact": artifact, "content": content}
            reply = {
                "id": "chatcmpl-39b",
                "object": "chat.completion",
                "created": 0,
                "model": body.get("model") or "offline-39b-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(payload, ensure_ascii=False),
                        },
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


def _write_config(work: Path, base_url: str, cli: Path, extra_lines: list[str] | None) -> None:
    lines = [
        "[model]",
        'provider = "openai"',
        f"base_url = {json.dumps(base_url)}",
        'name = "offline-39b-model"',
        'api_key_env = "SE_FAKE_KEY"',
        "",
        "[harness]",
        'default = "claude"',
        f"claude_bin = {json.dumps(sys.executable)}",
        f"claude_args = [{json.dumps(str(cli))}]",
    ]
    if extra_lines:
        lines += ["", *extra_lines]
    (work / "se.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        SE_PROVIDER="1",
        SE_MODEL_PROVIDER="openai",
        SE_FAKE_KEY="offline",
        PYTHONIOENCODING="utf-8",
    )
    for stale in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(stale, None)
    return env


def _kill_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        import psutil
    except ImportError:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
            )
        else:
            proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        return
    root = None
    children: list[Any] = []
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


def _read_run(run_dir: Path, provider: FakeProvider, label: str) -> dict[str, Any]:
    artifacts_dir = run_dir / "artifacts"
    artifacts = (
        {p.name: p.read_text(encoding="utf-8") for p in sorted(artifacts_dir.glob("*.md"))}
        if artifacts_dir.is_dir()
        else {}
    )
    events = (
        [
            json.loads(line)
            for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if (run_dir / "events.jsonl").is_file()
        else []
    )
    return {
        "label": label,
        "run_id": run_dir.name,
        "run_dir": run_dir,
        "state": _read_json(run_dir / "state.json"),
        "manifest": _read_json(run_dir / "manifest.json"),
        "events": events,
        "artifacts": artifacts,
        "discussion_requests": [dict(item) for item in provider.discussion_requests],
        "doc_requests": [dict(item) for item in provider.doc_requests],
        "review_requests": [dict(item) for item in provider.review_requests],
        "goal_requests": [dict(item) for item in provider.goal_requests],
        "evaluator_requests": [dict(item) for item in provider.evaluator_requests],
        "author_requests": [dict(item) for item in provider.author_requests],
    }


def _wait_for_status(work: Path, proc: subprocess.Popen[Any], status: str, timeout: float) -> Path:
    deadline = time.time() + timeout
    runs = work / "runs"
    while time.time() < deadline:
        if runs.is_dir():
            for run_dir in sorted(runs.iterdir()):
                state_path = run_dir / "state.json"
                if not state_path.is_file():
                    continue
                try:
                    state = _read_json(state_path)
                except (OSError, ValueError):
                    continue
                if isinstance(state, dict) and state.get("status") == status:
                    return run_dir
        if proc.poll() is not None:
            break
        time.sleep(0.15)
    raise AssertionError(f"等待 run 进入 {status} 超时；proc rc={proc.poll()}")


def _run_scenario(
    uv: str,
    tag: str,
    label: str,
    *,
    mode: str,
    extra_lines: list[str] | None = None,
) -> dict[str, Any]:
    provider = FakeProvider(tag, mode)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        tmp = tempfile.TemporaryDirectory(prefix=f"se-verify-39b-{tag}-")
        work = Path(tmp.name)
        try:
            cli = work / "fake_cli.py"
            cli.write_text(ticket_15e.FAKE_CLI, encoding="utf-8")
            _write_config(work, base_url, cli, extra_lines)
            env = _env()
            cmd = [uv, "run", "--project", str(REPO), "se", "run", "--idea", f"39b {label}"]
            if mode == "always_invalid":
                out_log = work / "run.stdout.log"
                err_log = work / "run.stderr.log"
                with out_log.open("wb") as out_handle, err_log.open("wb") as err_handle:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=work,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=out_handle,
                        stderr=err_handle,
                    )
                try:
                    run_dir = _wait_for_status(work, proc, "needs_human", 150.0)
                finally:
                    _kill_tree(proc)
                result = _read_run(run_dir, provider, label)
                result["stdout"] = out_log.read_text(encoding="utf-8", errors="replace")
                result["stderr"] = err_log.read_text(encoding="utf-8", errors="replace")
                result["returncode"] = proc.returncode
                result["base_url"] = base_url
                return result
            proc = subprocess.run(
                cmd,
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
            _assert(
                proc.returncode == 0,
                f"#39b {label} se run 退出码 {proc.returncode}；"
                f"讨论调用 {len(provider.discussion_requests)} 次；"
                f"stderr 末尾：{proc.stderr.strip()[-700:]}",
            )
            stdout_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            run_id = stdout_lines[-1] if stdout_lines else ""
            _assert(
                bool(run_id), f"#39b {label} se run 未打印 run-id；stdout={proc.stdout[-300:]!r}"
            )
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"#39b {label} run 目录不存在：{run_dir}")
            result = _read_run(run_dir, provider, label)
            result["returncode"] = proc.returncode
            result["base_url"] = base_url
            return result
        finally:
            tmp.cleanup()
    finally:
        server.shutdown()
        server.server_close()


def _check_completed_and_docs(result: dict[str, Any]) -> None:
    label, state, manifest, artifacts = (
        result["label"],
        result["state"],
        result["manifest"],
        result["artifacts"],
    )
    _assert(
        state.get("status") == "completed",
        f"#39b {label} state.status={state.get('status')!r}，期望 completed",
    )
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#39b {label} manifest.sealed_at 为空：{sealed_at!r}",
    )
    _assert("discussion.md" in artifacts, f"#39b {label} 缺少 artifacts/discussion.md")
    for name in ("discussion.md", *DOWNSTREAM):
        _assert(
            name in artifacts and bool(artifacts[name].strip()),
            f"#39b {label} 缺少产物 {name}",
        )
        fields = _frontmatter(artifacts[name])
        _assert(
            fields.get("doc_status") == "frozen",
            f"#39b {label} {name} doc_status={fields.get('doc_status')!r}，期望 frozen",
        )


def _check_discussion_headings(
    result: dict[str, Any], expected: list[tuple[str, int]], where: str
) -> None:
    text = result["artifacts"]["discussion.md"]
    matches = list(re.finditer(r"^### (pm|architect|planner)-R(\d+)\s*$", text, re.M))
    actual = [(m.group(1), int(m.group(2))) for m in matches]
    _assert(
        actual == expected,
        f"#39b {result['label']} {where} 发言标题 {actual}，期望 {expected}",
    )


def _check_scenario_a(result: dict[str, Any]) -> None:
    label, state, events, requests = (
        result["label"],
        result["state"],
        result["events"],
        result["discussion_requests"],
    )
    _check_completed_and_docs(result)
    roles = [item["role"] for item in requests]
    _assert(
        len(requests) == 4 and roles == ["pm", "pm", "architect", "planner"],
        f"#39b {label} 讨论调用应为首轮非法 pm + attempt2 的 pm/architect/planner 共 4 次，"
        f"实际 {len(requests)} 次 roles={roles}",
    )
    first_request = requests[0]
    _assert(
        first_request["payload"].get("response_to") == "pm-R99",
        f"#39b {label} 首次请求 fake payload 异常：{first_request['payload']!r}",
    )
    _assert(
        PLACEHOLDER in requests[1]["user"],
        f"#39b {label} attempt 2 首条 pm 请求缺少占位文本 {PLACEHOLDER!r}",
    )
    task = next((t for t in state["tasks"] if t.get("id") == "P-DISCUSSION"), None)
    _assert(task is not None, f"#39b {label} state.tasks 缺少 P-DISCUSSION")
    _assert(
        task.get("status") == "DONE",
        f"#39b {label} P-DISCUSSION status={task.get('status')!r}，期望 DONE",
    )
    _assert(
        task.get("attempt") == 2,
        f"#39b {label} P-DISCUSSION attempt={task.get('attempt')!r}，期望 2",
    )
    attempts = task.get("attempts") or []
    outcomes = [item.get("outcome") for item in attempts]
    _assert(
        outcomes == ["FAIL_CONTRACT", "PASS"],
        f"#39b {label} P-DISCUSSION attempts outcomes={outcomes!r}，期望 ['FAIL_CONTRACT', 'PASS']",
    )
    tickets = [item for item in state.get("tickets", []) if item.get("kind") == "discussion"]
    _assert(
        len(tickets) == 4,
        f"#39b {label} 期望 4 张 discussion 票（a1 失败 1 张 + a2 成功 3 张），实际 "
        f"{len(tickets)} 张：{[t.get('id') for t in tickets]}",
    )
    first = tickets[0]
    _assert(
        first.get("attempt_no") == 1
        and first.get("role") == "pm"
        and first.get("round") == 1
        and str(first.get("id", "")).startswith("P-DISCUSSION-a1-"),
        f"#39b {label} 首张失败票字段异常：{first!r}",
    )
    _assert(
        first.get("status") == "FAILED",
        f"#39b {label} attempt 1 首张票 status={first.get('status')!r}，期望 FAILED",
    )
    retry_tickets = tickets[1:]
    expected_ids = [f"P-DISCUSSION-a2-{role}-R1" for role in ROLES]
    _assert(
        [t.get("id") for t in retry_tickets] == expected_ids,
        f"#39b {label} attempt 2 讨论票 ID 序列 {[t.get('id') for t in retry_tickets]}，"
        f"期望 {expected_ids}",
    )
    for ticket, role in zip(retry_tickets, ROLES):
        _assert(
            ticket.get("attempt_no") == 2
            and ticket.get("status") == "DONE"
            and ticket.get("utterance_id") == f"{role}-R1",
            f"#39b {label} attempt 2 票 {ticket.get('id')!r} 字段异常：{ticket!r}",
        )
    retries = [
        e
        for e in events
        if e.get("event") == "retry_scheduled" and e.get("task_id") == "P-DISCUSSION"
    ]
    _assert(
        len(retries) == 1 and retries[0].get("attempt") == 2,
        f"#39b {label} retry_scheduled 事件异常：{retries!r}",
    )
    _check_discussion_headings(
        result, [("pm", 1), ("architect", 1), ("planner", 1)], "discussion.md"
    )
    text = result["artifacts"]["discussion.md"]
    _assert(
        "pm-R99" not in text,
        f"#39b {label} 非法发言 response_to=pm-R99 不应写入 discussion.md",
    )
    _assert(
        INVALID_ONCE_MARKER not in text,
        f"#39b {label} 被拒的非法发言 claim 不应写入 discussion.md",
    )
    for request in requests[1:]:
        _assert(
            request["payload"]["claim"] in text,
            f"#39b {label} attempt 2 合法发言 {request['utterance_id']} 未写入 discussion.md",
        )
    open_head = re.search(r"(?m)^## open_questions\s*$", text)
    _assert(open_head is not None, f"#39b {label} discussion.md 缺少 ## open_questions")
    tail = text[open_head.end() :]
    _assert(
        any(line.strip() == "无" for line in tail.splitlines()),
        f"#39b {label} 收敛路径 ## open_questions 应写 无，实际：{tail.strip()!r}",
    )


def _check_scenario_b(result: dict[str, Any]) -> None:
    label, state, manifest, events = (
        result["label"],
        result["state"],
        result["manifest"],
        result["events"],
    )
    run_dir: Path = result["run_dir"]
    _assert(
        state.get("status") == "needs_human",
        f"#39b {label} state.status={state.get('status')!r}，期望 needs_human",
    )
    _assert(
        manifest.get("sealed_at") is None,
        f"#39b {label} 未封存 run 的 manifest.sealed_at 应为 None：{manifest.get('sealed_at')!r}",
    )
    task = next((t for t in state["tasks"] if t.get("id") == "P-DISCUSSION"), None)
    _assert(task is not None, f"#39b {label} state.tasks 缺少 P-DISCUSSION")
    _assert(
        task.get("status") == "NEEDS_HUMAN",
        f"#39b {label} P-DISCUSSION status={task.get('status')!r}，期望 NEEDS_HUMAN",
    )
    attempts = task.get("attempts") or []
    _assert(
        len(attempts) == 3 and [a.get("outcome") for a in attempts] == ["FAIL_CONTRACT"] * 3,
        f"#39b {label} P-DISCUSSION attempts={attempts!r}，期望 3 次 FAIL_CONTRACT",
    )
    tickets = [item for item in state.get("tickets", []) if item.get("kind") == "discussion"]
    statuses = [t.get("status") for t in tickets]
    _assert(
        len(tickets) == 3 and statuses == ["FAILED", "FAILED", "NEEDS_HUMAN"],
        f"#39b {label} 讨论票状态 {statuses!r}，期望 ['FAILED', 'FAILED', 'NEEDS_HUMAN']；"
        f"ids={[t.get('id') for t in tickets]}",
    )
    _assert(
        [t.get("attempt_no") for t in tickets] == [1, 2, 3]
        and all(t.get("role") == "pm" for t in tickets),
        f"#39b {label} 每次尝试应仅派发失败的 pm 首条发言票："
        f"{[(t.get('attempt_no'), t.get('role')) for t in tickets]}",
    )
    retries = [
        e
        for e in events
        if e.get("event") == "retry_scheduled" and e.get("task_id") == "P-DISCUSSION"
    ]
    _assert(
        len(retries) == 2 and [e.get("attempt") for e in retries] == [2, 3],
        f"#39b {label} retry_scheduled 次数/attempt 异常：{retries!r}",
    )
    _assert(
        not (run_dir / "quarantine" / "P-DISCUSSION").exists(),
        f"#39b {label} P-DISCUSSION 不应有 quarantine 目录",
    )
    quarantine = state.get("quarantine") or []
    _assert(
        not any(item.get("task_id") == "P-DISCUSSION" for item in quarantine),
        f"#39b {label} state.quarantine 不应记录 P-DISCUSSION：{quarantine!r}",
    )
    artifacts = result["artifacts"]
    for name in DOWNSTREAM:
        _assert(
            name not in artifacts,
            f"#39b {label} 讨论失败后不应产出下游文档 {name}",
        )
    if "discussion.md" in artifacts:
        fields = _frontmatter(artifacts["discussion.md"])
        _assert(
            fields.get("doc_status") != "frozen",
            f"#39b {label} 讨论失败后 discussion.md 不应 frozen",
        )
    _assert(
        not any(e.get("event") == "run_completed" and e.get("sealed") is True for e in events),
        f"#39b {label} 未完成 run 不应出现 sealed run_completed 事件",
    )


def _clean_value(raw: str) -> str:
    value = raw.strip()
    value = re.sub(r"^(?:[-*+]\s+|\d+[.)]\s+)", "", value).strip()
    value = value.strip("`*").strip().strip("\"'").strip()
    return value.rstrip("。.").strip()


def _is_vague(value: str) -> bool:
    low = value.strip().lower()
    if low in _VAGUE:
        return True
    return bool(
        re.fullmatch(
            r"(?:待定|再看看|视情况|另行通知|tbd|todo|n/?a|unknown|无|暂无|placeholder|\.{3}|…)[。.!！]*",
            low,
        )
    )


def _parse_open_questions(section: str, label: str) -> list[dict[str, str]]:
    markers = list(_FIELD_RE.finditer(section))
    questions = [m for m in markers if m.group(1).lower() == "question"]
    _assert(questions, f"#39b {label} ## open_questions 未找到 question 字段：{section[:400]!r}")
    entries: list[dict[str, str]] = []
    for index, q_marker in enumerate(questions):
        start = q_marker.start()
        end = questions[index + 1].start() if index + 1 < len(questions) else len(section)
        block = section[start:end]
        local = list(_FIELD_RE.finditer(block))
        values: dict[str, list[str]] = {field: [] for field in FIELDS}
        for pos, marker in enumerate(local):
            field = marker.group(1).lower()
            same = marker.group(2).strip()
            next_start = local[pos + 1].start() if pos + 1 < len(local) else len(block)
            continuation = block[marker.end() : next_start]
            cont_lines = [
                line.strip()
                for line in continuation.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
            if field == "positions":
                pieces = ([same] if same else []) + cont_lines
                values[field].append(_clean_value(" ".join(pieces)))
            elif same:
                values[field].append(_clean_value(same))
            elif cont_lines:
                values[field].append(_clean_value(cont_lines[0]))
            else:
                values[field].append("")
        entry: dict[str, str] = {}
        for field in FIELDS:
            items = values[field]
            _assert(
                len(items) == 1,
                f"#39b {label} open_question 第 {index + 1} 条字段 {field} 出现 {len(items)} 次"
                f"（应恰好 1 次）；block={block[:300]!r}",
            )
            entry[field] = items[0]
            _assert(
                bool(entry[field]) and not _is_vague(entry[field]),
                f"#39b {label} open_question 第 {index + 1} 条字段 {field} 为空或占位："
                f"{entry[field]!r}",
            )
        entries.append(entry)
    return entries


def _check_trigger(trigger: str, label: str, index: int) -> None:
    low = trigger.strip().lower()
    if _is_vague(trigger) or any(
        word in low for word in ("再看看", "待定", "视情况", "tbd", "todo")
    ):
        raise AssertionError(
            f"#39b {label} open_question {index + 1} recheck_trigger 含糊：{trigger!r}"
        )
    concrete = re.search(
        r"P-[A-Z]+|(?:TC|AC|REQ)-\d+|[\w./-]+\.(?:md|py|json|toml)\b|\bR\d+\b|\bP\d\b|"
        r"requirement|proposal|spec|design|test|task|discussion|"
        r"需求|提案|设计|验收|测试|任务|阶段|下一轮|复核",
        trigger,
        re.I,
    )
    _assert(
        concrete is not None,
        f"#39b {label} open_question {index + 1} recheck_trigger 缺少可判定触发锚点：{trigger!r}",
    )


def _check_scenario_c(result: dict[str, Any]) -> tuple[list[dict[str, str]], str]:
    label, _state, events, requests = (
        result["label"],
        result["state"],
        result["events"],
        result["discussion_requests"],
    )
    _check_completed_and_docs(result)
    _assert(
        len(requests) == 3,
        f"#39b {label} max_rounds=1 应恰好 3 次讨论调用，实际 {len(requests)} 次",
    )
    _assert(
        [item["role"] for item in requests] == list(ROLES),
        f"#39b {label} 讨论角色顺序异常：{[item['role'] for item in requests]}",
    )
    text = result["artifacts"]["discussion.md"]
    fields = _frontmatter(text)
    _assert(fields.get("type") == "discussion", f"#39b {label} type={fields.get('type')!r}")
    _assert(
        fields.get("author_role") == "orchestrator",
        f"#39b {label} author_role={fields.get('author_role')!r}",
    )
    _assert(
        fields.get("doc_status") == "frozen",
        f"#39b {label} doc_status={fields.get('doc_status')!r}，期望 frozen",
    )
    version = fields.get("version", "")
    _assert(
        version == _d069_version(text),
        f"#39b {label} discussion.md version={version!r} 与 D-069 哈希"
        f" {_d069_version(text)!r} 不一致",
    )
    _check_discussion_headings(
        result, [("pm", 1), ("architect", 1), ("planner", 1)], "discussion.md"
    )
    open_heads = list(re.finditer(r"^## open_questions\s*$", text, re.M))
    _assert(
        len(open_heads) == 1,
        f"#39b {label} discussion.md 应有且仅有 1 个 ## open_questions，实际 {len(open_heads)}",
    )
    _assert(
        not re.search(r"^## ", text[open_heads[0].end() :], re.M),
        f"#39b {label} ## open_questions 必须是最后一节",
    )
    section = text[open_heads[0].end() :]
    entries = _parse_open_questions(section, label)
    risks = [f"39B-RISK-{role}-R1" for role in ROLES]
    _assert(
        len(entries) == len(risks),
        f"#39b {label} open_questions 条目数 {len(entries)}，期望每条最终轮风险一条共 {len(risks)}",
    )
    for risk in risks:
        _assert(risk in section, f"#39b {label} open_questions 未涵盖最终轮风险 {risk!r}")
    for risk in risks:
        hits = sum(1 for entry in entries if risk in " ".join(entry.values()))
        _assert(
            hits == 1,
            f"#39b {label} 风险 {risk!r} 在 open_questions 中应恰好对应 1 条，实际 {hits}",
        )
    for index, entry in enumerate(entries):
        _check_trigger(entry["recheck_trigger"], label, index)
        _assert(
            entry["rechecker"] in RECHECKERS,
            f"#39b {label} open_question {index + 1} rechecker={entry['rechecker']!r} "
            f"不在 {sorted(RECHECKERS)}",
        )

    doc_artifacts = sorted(item["artifact"] for item in result["doc_requests"])
    _assert(
        doc_artifacts == sorted(DOWNSTREAM),
        f"#39b {label} 下游文档请求集合 {doc_artifacts}，期望 {sorted(DOWNSTREAM)}",
    )
    for item in result["doc_requests"]:
        schema = item.get("schema")
        props = schema.get("properties") if isinstance(schema, dict) else None
        _assert(
            isinstance(props, dict)
            and "artifact" in props
            and "content" in props
            and set(schema.get("required") or []) == {"artifact", "content"},
            f"#39b {label} 文档请求 {item['artifact']} 未携带 {{artifact, content}} schema：{schema!r}",
        )
    final_body = _body(text)
    proposal = [item for item in result["doc_requests"] if item["artifact"] == "proposal.md"]
    requirement = [item for item in result["doc_requests"] if item["artifact"] == "requirement.md"]
    _assert(
        len(proposal) == 1 and len(requirement) == 1,
        f"#39b {label} P-PROPOSAL/P-REQUIREMENT 请求数异常：{len(proposal)}/{len(requirement)}",
    )
    for item in (proposal[0], requirement[0]):
        artifact, user = item["artifact"], item["user"]
        _assert(
            final_body and final_body in user,
            f"#39b {label} {artifact} 请求 prompt 未包含最终 discussion.md 全文；"
            f"user 末尾：{user[-400:]!r}",
        )
        _assert(
            "## open_questions" in user,
            f"#39b {label} {artifact} 请求 prompt 未包含 ## open_questions",
        )
        for risk in risks:
            _assert(
                risk in user,
                f"#39b {label} {artifact} 请求 prompt 缺少最终轮风险文本 {risk!r}",
            )
        injected = re.findall(r"doc_id:\s*discussion\b[\s\S]*?\nversion:\s*([0-9a-f]{8})\b", user)
        _assert(
            bool(injected),
            f"#39b {label} {artifact} 请求 prompt 未包含注入的 discussion.md version 行；"
            f"user 末尾：{user[-500:]!r}",
        )
        label_ref = f"discussion@{injected[0]}"
        _assert(
            label_ref in user and f"version: {injected[0]}" in user,
            f"#39b {label} {artifact} 请求 prompt 缺少与注入 discussion.md 版本一致的上游标签 "
            f"{label_ref!r}；user 末尾：{user[-500:]!r}",
        )
    proposal_text = result["artifacts"]["proposal.md"]
    requirement_text = result["artifacts"]["requirement.md"]
    for heading in ("## Context", "## Proposed Solution"):
        _assert(
            heading in proposal_text,
            f"#39b {label} proposal.md 缺少固定小节 {heading!r}",
        )
    for heading in ("## 背景与目标", "## 核心用户故事"):
        _assert(
            heading in requirement_text,
            f"#39b {label} requirement.md 缺少固定小节 {heading!r}",
        )
    transitions = {
        (event.get("from"), event.get("to"))
        for event in events
        if event.get("event") == "doc_status_changed"
        and (
            event.get("artifact") in {"artifacts/discussion.md", "discussion.md"}
            or event.get("doc_id") == "discussion"
        )
    }
    _assert(
        ("draft", "approved") in transitions and ("approved", "frozen") in transitions,
        f"#39b {label} discussion.md 事件日志缺少 draft->approved 或 approved->frozen："
        f"{sorted(transitions)!r}",
    )
    return entries, text


def _verify_via_public_api(
    uv: str,
    artifacts: dict[str, str],
    mutate: Callable[[dict[str, str]], dict[str, str]] | None,
    label: str,
) -> int:
    with tempfile.TemporaryDirectory(prefix=f"se-verify-39b-{label}-") as tmp:
        run_dir = Path(tmp) / "run"
        listed = dict(artifacts)
        if mutate is not None:
            listed = mutate(listed)
        art_dir = run_dir / "artifacts"
        art_dir.mkdir(parents=True)
        for name, text in listed.items():
            (art_dir / name).write_text(text, encoding="utf-8")
        code = (
            "import sys; from pathlib import Path; from se.runtime import PlanningExecutor; "
            "print('VERIFY_CODE=' + str(PlanningExecutor.verify("
            "{'task_id': 'P-DISCUSSION'}, Path(sys.argv[1]))))"
        )
        proc = subprocess.run(
            [uv, "run", "--project", str(REPO), "python", "-c", code, str(run_dir)],
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        _assert(
            proc.returncode == 0,
            f"#39b {label} 公开 API PlanningExecutor.verify 调用失败 rc={proc.returncode}："
            f"{proc.stderr.strip()[-600:]}",
        )
        for line in proc.stdout.splitlines():
            if line.startswith("VERIFY_CODE="):
                return int(line.removeprefix("VERIFY_CODE=").strip())
    raise AssertionError(f"#39b {label} 未从公开 API 输出 VERIFY_CODE")


def _mutate_remove_open_questions(artifacts: dict[str, str]) -> dict[str, str]:
    text = artifacts["discussion.md"]
    mutated = re.sub(r"\n?^## open_questions\b.*\Z", "\n", text, flags=re.M | re.S)
    _assert(mutated != text, "#39b 变异失败：未能删除 discussion.md 的 ## open_questions")
    artifacts = dict(artifacts)
    artifacts["discussion.md"] = mutated
    return artifacts


def main() -> int:
    uv = shutil.which("uv")
    _assert(uv is not None, "#39b 找不到 uv，无法启动公开 CLI se run")
    a = _run_scenario(uv, "A", "invalid then retry", mode="invalid_once")
    _check_scenario_a(a)
    b = _run_scenario(uv, "B", "persistent invalid exhaustion", mode="always_invalid")
    _check_scenario_b(b)
    c = _run_scenario(
        uv,
        "C",
        "unconverged open questions",
        mode="unconverged",
        extra_lines=["[discussion]", "max_rounds = 1"],
    )
    entries, discussion_text = _check_scenario_c(c)
    originals = _verify_via_public_api(uv, c["artifacts"], None, "D-original")
    _assert(originals == 0, f"#39b D 原样产物 verify 返回 {originals}，期望 0")
    mutated = _verify_via_public_api(uv, c["artifacts"], _mutate_remove_open_questions, "D-missing")
    _assert(mutated != 0, f"#39b D 删除 ## open_questions 后 verify 返回 {mutated}，期望非零")
    for result in (a, b, c):
        _assert(
            result["base_url"].startswith("http://127.0.0.1:"),
            f"#39b {result['label']} 假 provider 未使用 loopback：{result['base_url']}",
        )
    print(
        "OK #39b response_to retry=A(4 calls, attempt=2); "
        "persistent invalid=B(3 attempts, needs_human/unsealed); "
        f"unconverged=C(3 calls, {len(entries)} open_questions, discussion@{_frontmatter(discussion_text)['version']}); "
        f"verify D original={originals} missing_open_questions={mutated}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
