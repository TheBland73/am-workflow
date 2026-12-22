#!/usr/bin/env python3
"""#39a 验收：P-DISCUSSION 多轮讨论由 DiscussionRunner 驱动（D-098 非实现方编写）。

全程离线，经公开 CLI ``uv run --project <worktree> se run`` + loopback 假 OpenAI
兼容服务 + 假 claude harness 真实跑三个场景，并断言：

A 收敛：risk 全空、stop=false -> 恰好 3 次讨论调用（pm/architect/planner），
  pm-R1 prompt 含占位 ``第 1 轮讨论开始：无上一轮记录。``，后续请求与票 prompt
  带已发言完整 transcript（claim/evidence/risk/response_to/stop 及发言 ID）；
  discussion.md 有 R1/3 条发言/open_questions=无；run completed/sealed、六份
  下游文档 frozen、P-DISCUSSION DONE attempt 1。
B stop：本轮 risk 全非空（规则 2 不命中），pm 与 planner stop=true -> 终止只在
  整轮 3 条发言后判定，恰好 3 次调用、无 R2；run completed/sealed。
C max_rounds：risk 全非空、stop=false，se.toml 写 ``[discussion] max_rounds = 2``
  -> 恰好 6 次调用（R1/R2 各 3）、无 R3；R1 追加保留；run completed/sealed。
D 每场景校验 graph.json 仍 33 节点/40 边无环 DAG、单 P-DISCUSSION 任务与
  discussion.v1 playbook；状态票与事件日志含 kind=discussion、role、
  round/utterance 标识、input_hash、direct executor、dispatched/finished 事件。

默认 ``discussion.max_rounds == 3`` 在末尾经公开 API ``se.load_config`` 的缺省
配置行为断言（C 验证 se.toml 覆盖为 2；两者合起来覆盖默认与覆盖）。HTTP 只连
127.0.0.1 假服务，不触达真实网络。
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

PLACEHOLDER = "第 1 轮讨论开始：无上一轮记录。"
ROLES = ("pm", "architect", "planner")
PLANNING_IDS = [
    "P-DISCUSSION",
    "P-GOAL",
    "P-PROPOSAL",
    "P-EVALUATION",
    "P-REQUIREMENT",
    "P-SPEC",
    "P-DESIGN",
    "P-TEST",
    "P-TASK",
]
DOWNSTREAM = ["proposal.md", "requirement.md", "spec.md", "design.md", "test.md", "task.md"]
_BY_ARTIFACT = {item[1]: item for item in ticket_15e.PLANNING}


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


def _document_for(artifact: str) -> str:
    _, _, doc_id, role, deps = _BY_ARTIFACT.get(artifact) or _BY_ARTIFACT["proposal.md"]
    return ticket_15e._document(artifact, doc_id, role, list(deps))


def _doc_artifact(system: str, index: int) -> str:
    for pattern in (
        r"artifact\s*必须等于\s*['\"]([A-Za-z0-9_.-]+\.md)['\"]",
        r"本轮只产出\s*([A-Za-z0-9_.-]+\.md)",
    ):
        match = re.search(pattern, system)
        if match and match.group(1) in _BY_ARTIFACT:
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
    def __init__(self, tag: str, *, risk: str, stop_roles: tuple[str, ...] = ()) -> None:
        self.tag, self.risk, self.stop_roles = tag, risk, set(stop_roles)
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
            round_no = len(self.discussion_requests) // 3 + 1
            if role == "pm":
                response_to = None if round_no == 1 else f"planner-R{round_no - 1}"
            elif role == "architect":
                response_to = f"pm-R{round_no}"
            else:
                response_to = f"architect-R{round_no}" if role == "planner" else None
            payload = {
                "claim": f"{self.tag}-{role}-R{round_no}-claim",
                "evidence": [
                    {
                        "ref": f"{self.tag}-{role}-R{round_no}-ref",
                        "quote": f"{self.tag}-{role}-R{round_no}-quote",
                    }
                ],
                "risk": "" if self.risk == "none" else f"{self.tag}-{role}-R{round_no}-risk",
                "response_to": response_to,
                "stop": role in self.stop_roles,
            }
            self.discussion_requests.append(
                {
                    "system": system,
                    "user": user,
                    "schema": schema,
                    "role": role,
                    "round": round_no,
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
                    idea_match.group(1).strip() if idea_match else "39a discussion"
                )
            elif ticket_15e._is_evaluation_schema(schema):
                with provider.lock:
                    payload_eval = ticket_15e.review_payload(system, user)
                    provider.evaluator_requests.append(
                        {
                            "system": system,
                            "user": user,
                            "schema": schema,
                            "seat": payload_eval["seat"],
                            "response": payload_eval,
                        }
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
                            "evidence": "ticket_39a fake provider",
                        }
                    ],
                }
            else:
                artifact = provider.doc_request(system, user, schema)
                content = _document_for(artifact)
                ticket_15e.remember_proposal(artifact, content)
                payload = {"artifact": artifact, "content": content}
            reply = {
                "id": "chatcmpl-39a",
                "object": "chat.completion",
                "created": 0,
                "model": body.get("model") or "offline-39a-model",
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


def _run_scenario(
    uv: str,
    tag: str,
    label: str,
    *,
    risk: str,
    stop_roles: tuple[str, ...] = (),
    extra_lines: list[str] | None = None,
) -> dict[str, Any]:
    provider = FakeProvider(tag, risk=risk, stop_roles=stop_roles)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix=f"se-verify-39a-{tag}-") as tmp:
            work = Path(tmp)
            cli = work / "fake_cli.py"
            cli.write_text(ticket_15e.FAKE_CLI, encoding="utf-8")
            lines = [
                "[model]",
                'provider = "openai"',
                f"base_url = {json.dumps(base_url)}",
                'name = "offline-39a-model"',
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
            env = os.environ.copy()
            env.update(
                SE_PROVIDER="1",
                SE_MODEL_PROVIDER="openai",
                SE_FAKE_KEY="offline-test-key",
                PYTHONIOENCODING="utf-8",
            )
            for stale in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                env.pop(stale, None)
            proc = subprocess.run(
                [uv, "run", "--project", str(REPO), "se", "run", "--idea", f"39a {label}"],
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
                f"#39a {label} se run 退出码 {proc.returncode}；讨论调用 {len(provider.discussion_requests)} 次；"
                f"stderr 末尾：{proc.stderr.strip()[-700:]}",
            )
            stdout_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            run_id = stdout_lines[-1] if stdout_lines else ""
            _assert(
                bool(run_id), f"#39a {label} se run 未打印 run-id；stdout={proc.stdout[-300:]!r}"
            )
            run_dir = work / "runs" / run_id
            _assert(run_dir.is_dir(), f"#39a {label} run 目录不存在：{run_dir}")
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
                "tag": tag,
                "run_id": run_id,
                "state": _read_json(run_dir / "state.json"),
                "manifest": _read_json(run_dir / "manifest.json"),
                "graph": _read_json(run_dir / "graph.json"),
                "events": events,
                "artifacts": artifacts,
                "discussion_requests": [dict(item) for item in provider.discussion_requests],
                "doc_requests": [dict(item) for item in provider.doc_requests],
                "review_requests": [dict(item) for item in provider.review_requests],
                "goal_requests": [dict(item) for item in provider.goal_requests],
                "evaluator_requests": [dict(item) for item in provider.evaluator_requests],
                "author_requests": [dict(item) for item in provider.author_requests],
                "base_url": base_url,
            }
    finally:
        server.shutdown()
        server.server_close()


def _check_completed_and_artifacts(result: dict[str, Any]) -> None:
    label, state, manifest, artifacts = (
        result["label"],
        result["state"],
        result["manifest"],
        result["artifacts"],
    )
    _assert(
        state.get("status") == "completed",
        f"#39a {label} state.status={state.get('status')!r}，期望 completed",
    )
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#39a {label} manifest.sealed_at 为空：{sealed_at!r}",
    )
    _assert("discussion.md" in artifacts, f"#39a {label} 缺少 artifacts/discussion.md")
    for name in DOWNSTREAM:
        _assert(
            name in artifacts and bool(artifacts[name].strip()), f"#39a {label} 缺少下游产物 {name}"
        )
        fields = _frontmatter(artifacts[name])
        _assert(
            fields.get("doc_status") == "frozen",
            f"#39a {label} {name} doc_status={fields.get('doc_status')!r}，期望 frozen",
        )
    completed = [event for event in result["events"] if event.get("event") == "run_completed"]
    _assert(
        bool(completed) and completed[-1].get("sealed") is True,
        f"#39a {label} 缺少 sealed run_completed 事件",
    )


def _assert_prior_transcript(
    text: str, prior: list[tuple[str, dict[str, Any]]], where: str
) -> None:
    for field in ("claim", "evidence", "risk", "response_to", "stop"):
        _assert(
            re.search(rf"(?<![A-Za-z0-9_]){field}(?![A-Za-z0-9_])", text) is not None,
            f"#39a {where} 缺少讨论字段 {field!r}",
        )
    for utterance_id, payload in prior:
        _assert(utterance_id in text, f"#39a {where} transcript 缺少已发言 ID {utterance_id!r}")
        _assert(payload["claim"] in text, f"#39a {where} transcript 缺少 {utterance_id} 的 claim")
        _assert(
            payload["risk"] == "" or payload["risk"] in text,
            f"#39a {where} transcript 缺少 {utterance_id} 的 risk",
        )
        for evidence in payload["evidence"]:
            _assert(
                evidence["ref"] in text,
                f"#39a {where} transcript 缺少 {utterance_id} 的 evidence.ref",
            )
            _assert(
                evidence["quote"] in text,
                f"#39a {where} transcript 缺少 {utterance_id} 的 evidence.quote",
            )
        response_to = payload["response_to"]
        if isinstance(response_to, str):
            _assert(
                response_to in text, f"#39a {where} transcript 缺少 {utterance_id} 的 response_to"
            )
        else:
            _assert(
                re.search(r"response_to[\"'`]?[ \t]*[:：][ \t]*null", text) is not None,
                f"#39a {where} transcript 缺少 {utterance_id} 的 response_to: null",
            )
        flag = "true" if payload["stop"] else "false"
        _assert(
            re.search(rf"stop[\"'`]?[ \t]*[:：][ \t]*{flag}", text) is not None,
            f"#39a {where} transcript 缺少 {utterance_id} 的 stop={flag}",
        )


def _check_discussion_requests(result: dict[str, Any], rounds: int) -> None:
    label, requests = result["label"], result["discussion_requests"]
    expected_roles = [role for _ in range(rounds) for role in ROLES]
    _assert(
        len(requests) == len(expected_roles),
        f"#39a {label} 期望 {len(expected_roles)} 次讨论模型调用（{rounds} 轮×3），实际 {len(requests)} 次；"
        f"roles={[item.get('role') for item in requests]}",
    )
    roles = [item["role"] for item in requests]
    _assert(roles == expected_roles, f"#39a {label} 讨论角色顺序 {roles}，期望 {expected_roles}")
    for index, item in enumerate(requests):
        schema = item.get("schema")
        props = schema.get("properties") if isinstance(schema, dict) else None
        _assert(
            isinstance(props, dict)
            and all(k in props for k in ("claim", "evidence", "risk", "response_to", "stop")),
            f"#39a {label} 第 {index + 1} 次讨论请求 system 未携带含 claim/evidence/risk/response_to/stop 的 JSON Schema：{schema!r}",
        )
    _assert(
        PLACEHOLDER in requests[0]["user"],
        f"#39a {label} 首条发言 pm-R1 的请求 prompt 缺少占位文本 {PLACEHOLDER!r}；user 开头：{requests[0]['user'][:240]!r}",
    )
    for index, item in enumerate(requests):
        combined = f"{item['system']}\n{item['user']}"
        prior = [(prev["utterance_id"], prev["payload"]) for prev in requests[:index]]
        if index > 0:
            _assert_prior_transcript(
                item["user"], prior, f"{label} 请求 {item['utterance_id']} prompt"
            )
        for future in requests[index:]:
            _assert(
                future["payload"]["claim"] not in combined,
                f"#39a {label} 请求 {item['utterance_id']} 不应包含尚未发言的 claim {future['utterance_id']!r}",
            )


def _field_value(block: str, field: str) -> str | None:
    match = re.search(
        rf"(?m)^[ \t]*[\"']?{field}[\"']?[ \t]*[:：][ \t]*(.*?)[ \t]*,?[ \t]*$", block
    )
    return None if match is None else match.group(1).strip().strip("\"'").strip()


def _check_tickets_and_events(result: dict[str, Any], rounds: int) -> None:
    label, state, events, requests = (
        result["label"],
        result["state"],
        result["events"],
        result["discussion_requests"],
    )
    expected_pairs = [(role, r) for r in range(1, rounds + 1) for role in ROLES]
    expected_ids = [f"P-DISCUSSION-a1-{role}-R{r}" for role, r in expected_pairs]
    tickets = [item for item in state.get("tickets", []) if item.get("kind") == "discussion"]
    _assert(
        len(tickets) == len(expected_ids),
        f"#39a {label} 期望 {len(expected_ids)} 张 kind=discussion 状态票，实际 {len(tickets)} 张；"
        f"ids={[item.get('id') for item in tickets]}",
    )
    ids = [item.get("id") for item in tickets]
    _assert(ids == expected_ids, f"#39a {label} 讨论票 ID/顺序 {ids}，期望 {expected_ids}")
    hashes: list[str] = []
    for ticket, (role, round_no), expected_id in zip(tickets, expected_pairs, expected_ids):
        context = f"{label} 票 {expected_id}"
        _assert(
            ticket.get("task_id") == "P-DISCUSSION",
            f"#39a {context} task_id={ticket.get('task_id')!r}",
        )
        _assert(
            ticket.get("role") == role, f"#39a {context} role={ticket.get('role')!r}，期望 {role}"
        )
        _assert(
            ticket.get("round") == round_no and type(ticket.get("round")) is int,
            f"#39a {context} round={ticket.get('round')!r}，期望 {round_no}",
        )
        _assert(
            ticket.get("utterance_id") == f"{role}-R{round_no}",
            f"#39a {context} utterance_id={ticket.get('utterance_id')!r}",
        )
        _assert(
            ticket.get("executor") == "direct",
            f"#39a {context} executor={ticket.get('executor')!r}",
        )
        _assert(
            ticket.get("attempt_no") == 1, f"#39a {context} attempt_no={ticket.get('attempt_no')!r}"
        )
        _assert(ticket.get("status") == "DONE", f"#39a {context} status={ticket.get('status')!r}")
        input_hash = ticket.get("input_hash")
        _assert(
            isinstance(input_hash, str) and bool(input_hash.strip()),
            f"#39a {context} input_hash 为空",
        )
        hashes.append(input_hash)
        prompt = ticket.get("prompt")
        _assert(isinstance(prompt, str) and bool(prompt.strip()), f"#39a {context} prompt 为空")
        index = expected_ids.index(expected_id)
        if index == 0:
            _assert(PLACEHOLDER in prompt, f"#39a {context} prompt 缺少占位文本 {PLACEHOLDER!r}")
        else:
            prior = [(item["utterance_id"], item["payload"]) for item in requests[:index]]
            _assert_prior_transcript(prompt, prior, f"{label} 票 {expected_id} prompt")
    _assert(len(set(hashes)) == len(hashes), f"#39a {label} 讨论票 input_hash 不唯一：{hashes}")

    dispatched = [
        e for e in events if e.get("event") == "ticket_dispatched" and e.get("kind") == "discussion"
    ]
    dispatched_ids = [e.get("ticket") for e in dispatched]
    _assert(
        dispatched_ids == expected_ids,
        f"#39a {label} 事件日志 kind=discussion 的 ticket_dispatched 顺序/ID {dispatched_ids}，期望 {expected_ids}",
    )
    for ticket, event, expected_id in zip(tickets, dispatched, expected_ids):
        context = f"{label} 事件 {expected_id}"
        _assert(
            event.get("task_id") == "P-DISCUSSION",
            f"#39a {context} task_id={event.get('task_id')!r}",
        )
        _assert(event.get("role") == ticket["role"], f"#39a {context} role={event.get('role')!r}")
        _assert(
            event.get("executor") == "direct", f"#39a {context} executor={event.get('executor')!r}"
        )
        _assert(
            event.get("input_hash") == ticket["input_hash"], f"#39a {context} input_hash 与票不一致"
        )
        if "round" in event:
            _assert(event["round"] == ticket["round"], f"#39a {context} round={event['round']!r}")
        else:
            _assert(
                expected_id.endswith(f"-R{ticket['round']}"), f"#39a {context} 事件缺少轮次标识"
            )
        if "utterance_id" in event:
            _assert(
                event["utterance_id"] == ticket["utterance_id"],
                f"#39a {context} utterance_id={event['utterance_id']!r}",
            )
        else:
            _assert(
                expected_id.endswith(f"-{ticket['utterance_id']}"),
                f"#39a {context} 事件缺少发言标识",
            )
        finished = [
            item
            for item in events
            if item.get("event") == "ticket_finished" and item.get("ticket") == expected_id
        ]
        _assert(
            len(finished) == 1, f"#39a {context} ticket_finished 事件数量 {len(finished)}，期望 1"
        )
        _assert(
            finished[0].get("status") == "DONE",
            f"#39a {context} ticket_finished status={finished[0].get('status')!r}",
        )


def _check_discussion_doc(result: dict[str, Any], rounds: int, *, converged: bool) -> None:
    label, text = result["label"], result["artifacts"]["discussion.md"]
    fields = _frontmatter(text)
    _assert(
        fields.get("type") == "discussion",
        f"#39a {label} discussion.md type={fields.get('type')!r}",
    )
    _assert(
        fields.get("author_role") == "orchestrator",
        f"#39a {label} discussion.md author_role={fields.get('author_role')!r}",
    )
    _assert(
        fields.get("doc_status") == "frozen",
        f"#39a {label} discussion.md doc_status={fields.get('doc_status')!r}，封存后应为 frozen",
    )
    round_heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"^## R(\d+)\s*$", text, re.M)]
    _assert(
        [r for _, r in round_heads] == list(range(1, rounds + 1)),
        f"#39a {label} discussion.md 的 ## R<round> 为 {[r for _, r in round_heads]}，期望 {list(range(1, rounds + 1))}",
    )
    open_heads = list(re.finditer(r"^## open_questions\s*$", text, re.M))
    _assert(
        len(open_heads) == 1,
        f"#39a {label} discussion.md 应有且仅有 1 个 ## open_questions，实际 {len(open_heads)}",
    )
    open_start = open_heads[0].start()
    _assert(
        not re.search(r"^## ", text[open_heads[0].end() :], re.M),
        f"#39a {label} ## open_questions 必须是最后一节",
    )
    speech_matches = list(re.finditer(r"^### (pm|architect|planner)-R(\d+)\s*$", text, re.M))
    expected_speeches = [(role, r) for r in range(1, rounds + 1) for role in ROLES]
    actual_speeches = [(m.group(1), int(m.group(2))) for m in speech_matches]
    _assert(
        actual_speeches == expected_speeches,
        f"#39a {label} discussion.md 发言标题 {actual_speeches}，期望 {expected_speeches}",
    )
    payload_by_utt = {req["utterance_id"]: req["payload"] for req in result["discussion_requests"]}
    for index, match in enumerate(speech_matches):
        role, round_no = match.group(1), int(match.group(2))
        utterance_id = f"{role}-R{round_no}"
        block = text[
            match.start() : (
                speech_matches[index + 1].start() if index + 1 < len(speech_matches) else open_start
            )
        ]
        _assert(
            match.start() < open_start,
            f"#39a {label} 发言 {utterance_id} 出现在 open_questions 之后",
        )
        active = max((pos, r) for pos, r in round_heads if pos < match.start())[1]
        _assert(
            active == round_no,
            f"#39a {label} 发言 {utterance_id} 位于 ## R{active} 而非 ## R{round_no}",
        )
        payload = payload_by_utt.get(utterance_id)
        _assert(payload is not None, f"#39a {label} discussion.md 出现未请求的发言 {utterance_id}")
        context = f"{label} discussion.md {utterance_id}"
        for field in ("claim", "evidence", "risk", "response_to", "stop"):
            _assert(
                re.search(rf"(?m)^[ \t]*[\"']?{field}[\"']?[ \t]*[:：]", block) is not None,
                f"#39a {context} 缺少固定字段 {field!r}",
            )
        _assert(
            _field_value(block, "claim") == payload["claim"],
            f"#39a {context} claim={_field_value(block, 'claim')!r}，期望 {payload['claim']!r}",
        )
        _assert(
            (_field_value(block, "risk") or "") == payload["risk"],
            f"#39a {context} risk 字段值不符：{_field_value(block, 'risk')!r}",
        )
        expected_response = payload["response_to"] if payload["response_to"] is not None else "null"
        _assert(
            _field_value(block, "response_to") == expected_response,
            f"#39a {context} response_to={_field_value(block, 'response_to')!r}，期望 {expected_response!r}",
        )
        _assert(
            (_field_value(block, "stop") or "").lower() == ("true" if payload["stop"] else "false"),
            f"#39a {context} stop={_field_value(block, 'stop')!r}，期望 {payload['stop']}",
        )
        for evidence in payload["evidence"]:
            _assert(
                evidence["ref"] in block, f"#39a {context} 缺少 evidence.ref {evidence['ref']!r}"
            )
            _assert(
                evidence["quote"] in block,
                f"#39a {context} 缺少 evidence.quote {evidence['quote']!r}",
            )
    if converged:
        tail = text[open_heads[0].end() :]
        _assert(
            any(line.strip() == "无" for line in tail.splitlines()),
            f"#39a {label} 收敛路径 ## open_questions 应写 无，实际：{tail.strip()!r}",
        )


def _check_graph_and_state_task(result: dict[str, Any]) -> None:
    label, graph, state = result["label"], result["graph"], result["state"]
    workflow = graph["workflow"]
    nodes, edges, playbooks = workflow["nodes"], workflow["edges"], workflow["playbooks"]
    node_ids = [node["id"] for node in nodes]
    _assert(len(node_ids) == len(set(node_ids)), f"#39a {label} graph 节点 id 重复")
    _assert(
        len(nodes) == 38 and len(edges) == 47,
        f"#39a {label} 外层图节点/边数 {len(nodes)}/{len(edges)}，期望 38/47",
    )
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    indegree = {node_id: 0 for node_id in node_ids}
    for edge in edges:
        src, dst = edge.get("from"), edge.get("to")
        _assert(
            src in adjacency and dst in adjacency, f"#39a {label} graph 边引用未知节点：{edge!r}"
        )
        _assert(src != dst, f"#39a {label} graph 出现自环：{edge!r}")
        adjacency[src].append(dst)
        indegree[dst] += 1
    queue = [node_id for node_id in node_ids if indegree[node_id] == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    _assert(visited == len(node_ids), f"#39a {label} graph.json 存在环，不是 DAG")
    playbook = playbooks.get("discussion.v1")
    _assert(
        playbook
        == {
            "entry": "N_discussion",
            "retry_entry": "N_discussion",
            "nodes": ["N_discussion", "N_discussion_verify"],
        },
        f"#39a {label} discussion.v1 playbook 变化：{playbook!r}",
    )
    discussion_nodes = [
        n
        for n in nodes
        if n["id"].startswith("N_discussion") or n.get("ticket_kind") == "discussion"
    ]
    _assert(
        [n["id"] for n in discussion_nodes] == ["N_discussion", "N_discussion_verify"],
        f"#39a {label} 讨论节点集合变化：{[n['id'] for n in discussion_nodes]}",
    )
    disc_node = discussion_nodes[0]
    _assert(
        disc_node.get("type") == "discussion" and disc_node.get("ticket_kind") == "discussion",
        f"#39a {label} N_discussion 节点类型变化：{disc_node!r}",
    )
    related_edges = [
        (e["from"], e["to"]) for e in edges if "discussion" in e["from"] or "discussion" in e["to"]
    ]
    _assert(
        related_edges
        == [
            ("N_start", "N_discussion"),
            ("N_discussion", "N_discussion_verify"),
            ("N_discussion_verify", "N_end"),
        ],
        f"#39a {label} 讨论相关边变化（不得新增回边/循环）：{related_edges}",
    )
    planning_tasks = [t for t in graph["tasks"] if t.get("phase") == "planning"]
    _assert(
        [t["id"] for t in planning_tasks] == PLANNING_IDS,
        f"#39a {label} 规划任务 ID 变化：{[t['id'] for t in planning_tasks]}",
    )
    disc_tasks = [t for t in planning_tasks if t["id"] == "P-DISCUSSION"]
    _assert(
        len(disc_tasks) == 1
        and disc_tasks[0].get("kind") == "discussion"
        and disc_tasks[0].get("playbook") == "discussion.v1",
        f"#39a {label} P-DISCUSSION 任务定义异常：{disc_tasks!r}",
    )
    state_task = next((t for t in state["tasks"] if t.get("id") == "P-DISCUSSION"), None)
    _assert(state_task is not None, f"#39a {label} state.tasks 缺少 P-DISCUSSION")
    _assert(
        state_task.get("status") == "DONE",
        f"#39a {label} state P-DISCUSSION status={state_task.get('status')!r}，期望 DONE",
    )
    _assert(
        state_task.get("attempt") == 1,
        f"#39a {label} state P-DISCUSSION attempt={state_task.get('attempt')!r}，期望 1",
    )
    attempts = state_task.get("attempts") or []
    _assert(
        len(attempts) == 1 and attempts[0].get("outcome") == "PASS",
        f"#39a {label} state P-DISCUSSION attempts 异常：{attempts!r}",
    )


def main() -> int:
    uv = shutil.which("uv")
    _assert(uv is not None, "#39a 找不到 uv，无法启动公开 CLI se run")
    scenarios = [
        ("A", "收敛", {"risk": "none", "stop_roles": ()}, 1, True),
        (
            "B",
            "stop 规则（pm+planner stop，整轮完成后终止）",
            {"risk": "all", "stop_roles": ("pm", "planner")},
            1,
            False,
        ),
        (
            "C",
            "max_rounds=2",
            {"risk": "all", "stop_roles": (), "extra_lines": ["[discussion]", "max_rounds = 2"]},
            2,
            False,
        ),
    ]
    summaries: list[str] = []
    for tag, label, options, rounds, converged in scenarios:
        result = _run_scenario(uv, tag, label, **options)
        _check_completed_and_artifacts(result)
        _check_discussion_requests(result, rounds)
        _check_tickets_and_events(result, rounds)
        _check_discussion_doc(result, rounds, converged=converged)
        _check_graph_and_state_task(result)
        doc_artifacts = sorted(item["artifact"] for item in result["doc_requests"])
        _assert(
            doc_artifacts == sorted(DOWNSTREAM),
            f"#39a {label} 下游文档请求集合 {doc_artifacts}，期望 {sorted(DOWNSTREAM)}",
        )
        _assert(len(result["goal_requests"]) == 1, f"#39a {label} P-GOAL 请求数异常")
        _assert(
            [item["seat"] for item in result["evaluator_requests"]]
            == ["requirement", "feasibility", "delivery"],
            f"#39a {label} 三席评审请求异常",
        )
        _assert(not result["author_requests"], f"#39a {label} 不应请求作者修订")
        _assert(
            result["base_url"].startswith("http://127.0.0.1:"),
            f"#39a {label} 假 provider 未使用 loopback：{result['base_url']}",
        )
        summaries.append(f"{tag}=calls:{len(result['discussion_requests'])},run:{result['run_id']}")
    api_check = subprocess.run(
        [
            uv,
            "run",
            "--project",
            str(REPO),
            "python",
            "-c",
            "from pathlib import Path; from se import load_config, run; "
            "cfg = load_config(Path('__no_such_39a_config__.toml')); "
            "assert cfg.discussion.max_rounds == 3, cfg.discussion.max_rounds; print('ok')",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    _assert(
        api_check.returncode == 0,
        f"#39a 公开 API 导入或默认 discussion.max_rounds=3 断言失败：{api_check.stderr.strip()[-600:]}",
    )
    print(
        "OK #39a DiscussionRunner rounds "
        + " ".join(summaries)
        + " tickets/events/discussion.md/graph(38/47 DAG)/frozen docs verified; default max_rounds=3"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
