"""#40 stage3 e2e 共享离线夹具与通用断言（由 Verify Author 独立编写）。

提供 loopback 假 OpenAI 兼容 provider（识别 discussion/doc/review 请求并记录）、
假 claude harness、临时工作区配置与场景运行器，以及阶段 3 端到端通用断言。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_15e  # noqa: E402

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
PLACEHOLDER = "第 1 轮讨论开始：无上一轮记录。"
INVALID_MARKER = "40-INVALID-ONCE-MARKER"
APP_MARKER = "APP_40_STAGE3_E2E"
RECHECKERS = {"human", "pm", "architect", "planner", "coder", "tester", "reviewer", "fixer"}
FIELDS = ("question", "positions", "default_choice", "recheck_trigger", "rechecker")
DISC_FIELDS = ("claim", "evidence", "risk", "response_to", "stop")
_BY_ARTIFACT = {item[1]: item for item in ticket_15e.PLANNING}
_FIELD_RE = re.compile(
    r"(?m)^\s*(?:[-*+]\s+)?(question|positions|default_choice|recheck_trigger|rechecker)"
    r"\s*[:：]\s*(.*)$"
)
_VAGUE = set(
    "无 暂无 待定 再看看 视情况 另行通知 tbd todo n/a na none null unknown placeholder ... … - —".split()
)
_VAGUE.add("")

FAKE_CLI = f"""
import json
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("# {APP_MARKER}\\nprint('ok')\\n", encoding="utf-8")
envelope = {{
    "files_modified": [{{"path": "src/app.py", "change": "created"}}],
    "evidence": [{{"type": "artifact", "ref": "src/app.py", "summary": "created app"}}],
    "payload": {{}},
    "self_report": "40 fake claude",
}}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
raise SystemExit(0)
"""


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _frontmatter(text: str) -> dict[str, str]:
    _assert(text.startswith("---\n"), "缺少 frontmatter 起始行")
    end = text.find("\n---", 4)
    _assert(end != -1, "缺少 frontmatter 结束行")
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
            return text[close + 1 if text[close : close + 1] == "\n" else close :].strip()
    return text.strip()


def _d069_version(text: str) -> str:
    norm = "\n".join(line.rstrip() for line in text.splitlines() if not line.startswith("version:"))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]


def _document_for(artifact: str) -> str:
    _, _, doc_id, role, deps = _BY_ARTIFACT[artifact]
    return ticket_15e._document(artifact, doc_id, role, list(deps))


def _extract_schema(system: str) -> dict[str, Any] | None:
    decoder, index, found = json.JSONDecoder(), 0, None
    while (pos := system.find("{", index)) != -1:
        try:
            value, end = decoder.raw_decode(system[pos:])
        except ValueError:
            index = pos + 1
            continue
        if isinstance(value, dict) and "properties" in value:
            found = value
        index = pos + max(end, 1)
    return found


def _request_kind(schema: Any, system: str, user: str) -> str:
    props = schema.get("properties") if isinstance(schema, dict) else None
    keys = set(props) if isinstance(props, dict) else set()
    if set(DISC_FIELDS) <= keys:
        return "discussion"
    if {"verdict", "rubric"} <= keys:
        return "review"
    if {"confirmed_goals", "decision_criteria"} <= keys or {"goal_id", "confirmed_goals"} <= keys:
        return "goal"
    if {"review_id", "seat", "findings", "prior_finding_reviews"} <= keys:
        return "evaluation"
    if {"proposal_content", "author_response"} <= keys:
        return "author"
    if {"artifact", "content"} <= keys:
        return "doc"
    if "【角色视角】" in system and "讨论" in system:
        return "discussion"
    return "review" if "reviewer（审查者）" in system or "只读审查 diff" in system else "doc"


def _discussion_role(system: str) -> str:
    match = re.search(r"【角色视角】(pm|architect|planner)", system)
    if match:
        return match.group(1)
    markers = {"pm": ("提案", "用户价值", "范围取舍"), "architect": ("可行性", "架构", "边界风险")}
    hits = [r for r, words in markers.items() if all(w in system for w in words)]
    if "可执行性" in system and "依赖顺序" in system and "拆票代价" in system:
        hits.append("planner")
    return hits[0] if len(hits) == 1 else "unknown"


def _discussion_round(user: str) -> int:
    match = re.search(r"(?m)^-\s*round:\s*(\d+)", user) or re.search(
        r"-(?:pm|architect|planner)-R(\d+)\b", user
    )
    return int(match.group(1)) if match else 1


def _doc_artifact(system: str, user: str, index: int) -> str:
    text, allowed = f"{system}\n{user}", set(DOWNSTREAM) | {"discussion.md"}
    patterns = (
        r"artifact\s*必须等于\s*['\"]([A-Za-z0-9_.-]+\.md)['\"]",
        r"本轮只产出\s*([A-Za-z0-9_.-]+\.md)",
        r"请产出\s*([A-Za-z0-9_.-]+\.md)",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match and match.group(1) in allowed:
            return match.group(1)
    return DOWNSTREAM[min(index, len(DOWNSTREAM) - 1)]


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

    def _speech(self, role: str, round_no: int, user: str, seq: int) -> tuple[dict[str, Any], str]:
        if self.mode == "invalid_once" and seq == 1:
            return {
                "claim": INVALID_MARKER,
                "evidence": [{"ref": "40-ref-invalid", "quote": "invalid response_to"}],
                "risk": "",
                "response_to": "pm-R99",
                "stop": False,
            }, "invalid_once"
        if self.mode == "always_invalid":
            return {
                "claim": "",
                "evidence": [],
                "risk": "",
                "response_to": None,
                "stop": False,
            }, "invalid"
        prior = re.findall(r"(?m)^###\s+([a-z]+-R\d+)\s*$", user)
        if self.mode in {"converge", "invalid_once"}:
            risk = ""
        elif self.mode == "stop":
            risk = f"40S-RISK-{role}-R{round_no}"
        else:
            risk = f"40M-RISK-{role}-R{round_no}"
        payload = {
            "claim": f"{self.tag}-CLAIM-{role}-R{round_no}-{seq}",
            "evidence": [
                {"ref": f"{self.tag}-r-{role}-{seq}", "quote": f"{self.tag}-q-{role}-{seq}"}
            ],
            "risk": risk,
            "response_to": prior[-1] if prior else None,
            "stop": self.mode == "stop" and role == "planner",
        }
        return payload, "valid"

    def handle(self, body: dict[str, Any]) -> str:
        messages = body.get("messages") or []
        system = messages[0].get("content", "") if messages else ""
        user = messages[1].get("content", "") if len(messages) > 1 else ""
        schema = _extract_schema(system)
        kind = _request_kind(schema, system, user)
        if kind == "discussion":
            with self.lock:
                seq = len(self.discussion_requests) + 1
                role, round_no = _discussion_role(system), _discussion_round(user)
                payload, payload_kind = self._speech(role, round_no, user, seq)
                self.discussion_requests.append(
                    {
                        "system": system,
                        "user": user,
                        "schema": schema,
                        "role": role,
                        "round": round_no,
                        "seq": seq,
                        "kind": payload_kind,
                        "utterance_id": f"{role}-R{round_no}",
                        "payload": payload,
                    }
                )
        elif kind == "review":
            with self.lock:
                self.review_requests.append({"system": system, "user": user, "schema": schema})
            payload = {
                "verdict": "PASSED",
                "rubric": [{"item": "40-stage3-e2e", "status": "PASSED", "evidence": "offline"}],
            }
        elif kind == "goal":
            with self.lock:
                self.goal_requests.append({"system": system, "user": user, "schema": schema})
            idea_match = re.search(r"一句话想法[：:]\s*(.+)", user)
            payload = ticket_15e._goal_payload(
                idea_match.group(1).strip() if idea_match else "40 stage3 e2e"
            )
        elif kind == "evaluation":
            with self.lock:
                response = ticket_15e.review_payload(system, user)
                self.evaluator_requests.append(
                    {
                        "system": system,
                        "user": user,
                        "schema": schema,
                        "seat": response["seat"],
                        "evaluation_id": response["evaluation_id"],
                        "round_no": response["round_no"],
                        "response": response,
                    }
                )
                payload = response
        elif kind == "author":
            with self.lock:
                response = ticket_15e.author_payload(system, user)
                self.author_requests.append(
                    {"system": system, "user": user, "schema": schema, "response": response}
                )
                payload = response
        else:
            with self.lock:
                artifact = _doc_artifact(system, user, len(self.doc_requests))
                content = _document_for(artifact)
                ticket_15e.remember_proposal(artifact, content)
                self.doc_requests.append(
                    {
                        "system": system,
                        "user": user,
                        "schema": schema,
                        "artifact": artifact,
                        "content": content,
                    }
                )
            payload = {"artifact": artifact, "content": content}
        reply = {
            "id": "chatcmpl-40",
            "object": "chat.completion",
            "created": 0,
            "model": body.get("model") or "offline-40-model",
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
        return json.dumps(reply, ensure_ascii=False)


def _handler_for(provider: FakeProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("content-length", "0"))
            data = provider.handle(json.loads(self.rfile.read(length).decode("utf-8"))).encode(
                "utf-8"
            )
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    return Handler


def _write_config(work: Path, base_url: str, cli: Path, extra: list[str] | None) -> None:
    lines = [
        "[model]",
        'provider = "openai"',
        f"base_url = {json.dumps(base_url)}",
        'name = "offline-40-model"',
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
        f"claude_args = [{json.dumps(str(cli))}]",
        "",
        "[timeouts]",
        "coding_s = 120",
        "probe_s = 60",
    ]
    if extra:
        lines += ["", *extra]
    (work / "se.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(SE_PROVIDER="1", SE_MODEL_PROVIDER="openai", SE_FAKE_KEY="offline")
    env["PYTHONIOENCODING"] = "utf-8"
    for stale in (
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
    ):
        env.pop(stale, None)
    env.pop("DEEPSEEK_API_KEY", None)
    return env


def _kill_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        import psutil

        root = psutil.Process(proc.pid)
        children = root.children(recursive=True)
        for item in [*children, root]:
            try:
                item.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs([root, *children], timeout=3)
        for item in alive:
            try:
                item.kill()
            except psutil.Error:
                pass
    except ImportError:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _wait_status(work: Path, proc: subprocess.Popen[Any], status: str, timeout: float) -> Path:
    deadline, runs = time.time() + timeout, work / "runs"
    while time.time() < deadline:
        for run_dir in sorted(runs.iterdir()) if runs.is_dir() else []:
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
        time.sleep(0.1)
    raise AssertionError(f"#40 等待 run 进入 {status} 超时；proc rc={proc.poll()}")


def _read_run(run_dir: Path, provider: FakeProvider, work: Path) -> dict[str, Any]:
    artifacts_dir = run_dir / "artifacts"
    artifacts = (
        {p.name: p.read_text(encoding="utf-8") for p in sorted(artifacts_dir.glob("*.md"))}
        if artifacts_dir.is_dir()
        else {}
    )
    events = [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    project = run_dir / "project"
    show = subprocess.run(
        ["git", "-C", str(project), "show", "main:src/app.py"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    worktrees = subprocess.run(
        ["git", "-C", str(project), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    root = work / ".se" / "worktrees" / run_dir.name
    leftovers = sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.exists() else []
    qdir = run_dir / "quarantine"
    targets_dir = run_dir / "targets"
    targets = (
        {
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(targets_dir.iterdir())
            if path.is_file()
        }
        if targets_dir.is_dir()
        else {}
    )
    evaluation_files: dict[str, str] = {}
    evaluations_dir = run_dir / "evaluations"
    if evaluations_dir.is_dir():
        for path in sorted(evaluations_dir.rglob("*")):
            if path.is_file():
                evaluation_files[path.relative_to(evaluations_dir).as_posix()] = path.read_text(
                    encoding="utf-8"
                )
    acceptances_dir = run_dir / "acceptances"
    acceptances = (
        {
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(acceptances_dir.iterdir())
            if path.is_file()
        }
        if acceptances_dir.is_dir()
        else {}
    )
    return {
        "run_id": run_dir.name,
        "run_dir": run_dir,
        "targets": targets,
        "evaluation_files": evaluation_files,
        "acceptance_files": acceptances,
        "state": _read_json(run_dir / "state.json"),
        "manifest": _read_json(run_dir / "manifest.json"),
        "graph": _read_json(run_dir / "graph.json"),
        "events": events,
        "artifacts": artifacts,
        "discussion_requests": [dict(i) for i in provider.discussion_requests],
        "doc_requests": [dict(i) for i in provider.doc_requests],
        "review_requests": [dict(i) for i in provider.review_requests],
        "goal_requests": [dict(i) for i in provider.goal_requests],
        "evaluator_requests": [dict(i) for i in provider.evaluator_requests],
        "author_requests": [dict(i) for i in provider.author_requests],
        "project_show_rc": show.returncode,
        "project_app": show.stdout if show.returncode == 0 else None,
        "worktree_entries": [
            line.removeprefix("worktree ")
            for line in worktrees.stdout.splitlines()
            if line.startswith("worktree ")
        ],
        "worktree_leftovers": leftovers,
        "quarantine_entries": sorted(p.name for p in qdir.iterdir()) if qdir.is_dir() else [],
    }


def _run_scenario(
    uv: str,
    tag: str,
    label: str,
    *,
    mode: str,
    expect_status: str,
    extra: list[str] | None = None,
) -> dict[str, Any]:
    provider = FakeProvider(tag, mode)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(provider))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix=f"se-verify-40-{tag}-") as tmp:
            work = Path(tmp)
            cli = work / "fake_cli.py"
            cli.write_text(FAKE_CLI, encoding="utf-8")
            _write_config(work, base_url, cli, extra)
            env = _env()
            cmd = [uv, "run", "--project", str(REPO), "se", "run", "--idea", f"40 {label}"]
            if expect_status == "needs_human":
                out_log, err_log = work / "run.stdout", work / "run.stderr"
                with out_log.open("wb") as out_h, err_log.open("wb") as err_h:
                    proc = subprocess.Popen(
                        cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=out_h, stderr=err_h
                    )
                    try:
                        run_dir = _wait_status(work, proc, "needs_human", 120.0)
                    finally:
                        _kill_tree(proc)
                result = _read_run(run_dir, provider, work)
                result["stderr"] = err_log.read_text(encoding="utf-8", errors="replace")
            else:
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
                    f"#40 {label} rc={proc.returncode} calls={len(provider.discussion_requests)} "
                    f"stderr={proc.stderr.strip()[-800:]}",
                )
                lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
                run_id = lines[-1] if lines else ""
                _assert(bool(run_id), f"#40 {label} 未打印 run-id；stdout={proc.stdout!r}")
                run_dir = work / "runs" / run_id
                _assert(run_dir.is_dir(), f"#40 {label} run 目录不存在：{run_dir}")
                result = _read_run(run_dir, provider, work)
                result["stderr"] = proc.stderr
            result.update(label=label, tag=tag, base_url=base_url)
            _assert(
                base_url.startswith("http://127.0.0.1:"), f"#40 {label} 非 loopback：{base_url}"
            )
            return result
    finally:
        server.shutdown()
        server.server_close()


def _check_graph(result: dict[str, Any], *, completed: bool) -> None:
    label, graph = result["label"], result["graph"]
    workflow = graph["workflow"]
    nodes, edges, playbooks = workflow["nodes"], workflow["edges"], workflow["playbooks"]
    ids = [node["id"] for node in nodes]
    _assert(
        len(nodes) == 38 and len(edges) == 47 and len(ids) == len(set(ids)),
        f"#40 {label} DAG 38/47 变化：{len(nodes)}/{len(edges)}",
    )
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in ids}
    indegree = {node_id: 0 for node_id in ids}
    for edge in edges:
        src, dst = edge.get("from"), edge.get("to")
        _assert(
            src in adjacency and dst in adjacency and src != dst, f"#40 {label} 边异常：{edge!r}"
        )
        adjacency[src].append(dst)
        indegree[dst] += 1
    queue = [node_id for node_id in ids if indegree[node_id] == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    _assert(visited == len(ids), f"#40 {label} graph 存在环")
    playbook = playbooks.get("discussion.v1")
    expected_playbook = {
        "entry": "N_discussion",
        "retry_entry": "N_discussion",
        "nodes": ["N_discussion", "N_discussion_verify"],
    }
    _assert(playbook == expected_playbook, f"#40 {label} playbook 变化：{playbook!r}")
    disc_nodes = [
        n
        for n in nodes
        if n["id"].startswith("N_discussion") or n.get("ticket_kind") == "discussion"
    ]
    _assert(
        [n["id"] for n in disc_nodes] == ["N_discussion", "N_discussion_verify"]
        and disc_nodes[0].get("type") == "discussion"
        and disc_nodes[0].get("ticket_kind") == "discussion",
        f"#40 {label} 讨论节点变化",
    )
    related = [(e["from"], e["to"]) for e in edges if "discussion" in e["from"] + e["to"]]
    expected_edges = [
        ("N_start", "N_discussion"),
        ("N_discussion", "N_discussion_verify"),
        ("N_discussion_verify", "N_end"),
    ]
    _assert(related == expected_edges, f"#40 {label} 讨论边变化（不得新增回边）：{related}")
    tasks = graph["tasks"]
    _assert(
        playbooks.get("evaluation.v1")
        == {
            "entry": "N_evaluation",
            "retry_entry": "N_evaluation",
            "nodes": ["N_evaluation", "N_evaluation_verify"],
        },
        f"#40 {label} evaluation.v1 playbook 变化",
    )
    eval_node = next((n for n in nodes if n.get("id") == "N_evaluation"), None)
    _assert(
        eval_node is not None
        and eval_node.get("type") == "evaluation"
        and eval_node.get("label") == "Evaluation",
        f"#40 {label} evaluation 节点变化：{eval_node!r}",
    )
    _assert(
        set((playbooks.get("doc-goal.v1") or {}).get("nodes") or [])
        == {"N_goal_verify", "N_goal_execute", "N_goal_audit"},
        f"#40 {label} doc-goal.v1 playbook 变化",
    )
    planning = [t for t in tasks if t.get("phase") == "planning"]
    _assert([t["id"] for t in planning] == PLANNING_IDS, f"#40 {label} 规划任务 ID 变化")
    disc_tasks = [t for t in planning if t["id"] == "P-DISCUSSION"]
    _assert(
        len(disc_tasks) == 1
        and disc_tasks[0].get("kind") == "discussion"
        and disc_tasks[0].get("playbook") == "discussion.v1",
        f"#40 {label} P-DISCUSSION 任务异常",
    )
    sealed_at = graph.get("task_graph_sealed_at")
    if completed:
        t11 = [t for t in tasks if t.get("id") == "T1.1"]
        _assert(
            isinstance(sealed_at, str)
            and sealed_at.strip()
            and len(t11) == 1
            and t11[0].get("kind") == "coding"
            and "src/app.py" in (t11[0].get("allowed_files") or [])
            and len(tasks) == 10,
            f"#40 {label} 封存图 T1.1/任务数异常：{t11!r} total={len(tasks)}",
        )
    else:
        _assert(sealed_at is None, f"#40 {label} 未完成时 task_graph_sealed_at={sealed_at!r}")


def _check_requests(result: dict[str, Any], roles: list[str], *, doc_check: bool = True) -> None:
    label, requests = result["label"], result["discussion_requests"]
    actual_roles = [i["role"] for i in requests]
    _assert(
        actual_roles == roles,
        f"#40 {label} 期望 {len(roles)} 次讨论调用 roles={roles}，实际 {len(requests)} 次 roles={actual_roles}",
    )
    for index, item in enumerate(requests):
        schema = item.get("schema")
        props = schema.get("properties") if isinstance(schema, dict) else None
        required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
        _assert(
            isinstance(props, dict)
            and set(DISC_FIELDS) <= set(props)
            and required == set(DISC_FIELDS),
            f"#40 {label} 第 {index + 1} 次讨论 schema 异常",
        )
    if not doc_check:
        return
    docs = result["doc_requests"]
    artifacts = [i["artifact"] for i in docs]
    _assert(sorted(artifacts) == sorted(DOWNSTREAM), f"#40 {label} 文档请求 {artifacts} 异常")
    _assert(len(result["goal_requests"]) == 1, f"#40 {label} P-GOAL 请求数异常")
    _assert(
        [item["seat"] for item in result["evaluator_requests"]]
        == ["requirement", "feasibility", "delivery"],
        f"#40 {label} 三席评审请求顺序异常",
    )
    _assert(not result["author_requests"], f"#40 {label} 首轮通过不应请求作者修订")
    for item in docs:
        schema = item.get("schema")
        props = schema.get("properties") if isinstance(schema, dict) else None
        required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
        _assert(
            isinstance(props, dict)
            and "artifact" in props
            and "content" in props
            and required == {"artifact", "content"},
            f"#40 {label} 文档 {item['artifact']} schema 异常",
        )


def _is_vague(value: str) -> bool:
    low = value.strip().lower()
    vague = r"(?:待定|再看看|视情况|另行通知|tbd|todo|n/?a|unknown|无|暂无|placeholder|\.{3}|…)"
    return low in _VAGUE or bool(re.fullmatch(vague + r"[。.!！]*", low))


def _parse_open_questions(section: str, label: str) -> list[dict[str, str]]:
    parts = re.split(r"(?m)^(?=\s*(?:[-*+]\s+)?question\s*[:：])", section)
    entries: list[dict[str, str]] = []
    for part in parts:
        if not re.search(r"(?m)^\s*(?:[-*+]\s+)?question\s*[:：]", part):
            continue
        values: dict[str, list[str]] = {field: [] for field in FIELDS}
        current: str | None = None
        for line in part.splitlines():
            match = _FIELD_RE.match(line)
            if match:
                current = match.group(1)
                values[current].append(match.group(2).strip())
            elif current and line.strip() and line[:1].isspace():
                values[current][-1] = (values[current][-1] + " " + line.strip()).strip()
        entry: dict[str, str] = {}
        for field in FIELDS:
            _assert(
                len(values[field]) == 1,
                f"#40 {label} open_question {field} 次数异常：{part[:160]!r}",
            )
            entry[field] = values[field][0].strip().strip("`*").strip().rstrip("。.").strip()
            _assert(
                entry[field] and not _is_vague(entry[field]),
                f"#40 {label} open_question {field} 空/含糊：{entry[field]!r}",
            )
        trigger = entry["recheck_trigger"]
        concrete = re.search(
            r"P-[A-Z]+|(?:TC|AC|REQ)-\d+|[\w./-]+\.(?:md|py|json|toml)\b|\bR\d+\b|"
            r"requirement|proposal|discussion|需求|验收|复核",
            trigger,
            re.I,
        )
        _assert(concrete is not None, f"#40 {label} recheck_trigger 不具体：{trigger!r}")
        _assert(
            entry["rechecker"] in RECHECKERS, f"#40 {label} rechecker 越界：{entry['rechecker']!r}"
        )
        entries.append(entry)
    return entries


def _check_open_questions(
    result: dict[str, Any], expected_risks: list[str], arg: str
) -> list[dict[str, str]]:
    label, text = result["label"], result["artifacts"]["discussion.md"]
    heads = list(re.finditer(r"(?m)^## open_questions\s*$", text))
    _assert(len(heads) == 1, f"#40 {label} {arg} 应恰有 1 个 ## open_questions")
    _assert(not re.search(r"(?m)^## ", text[heads[0].end() :]), f"#40 {label} {arg} 非最后一节")
    section = text[heads[0].end() :]
    if not expected_risks:
        _assert(
            any(line.strip() == "无" for line in section.splitlines()), f"#40 {label} {arg} 应写 无"
        )
        return []
    entries = _parse_open_questions(section, f"{label} {arg}")
    _assert(
        len(entries) == len(expected_risks),
        f"#40 {label} {arg} open_questions 条目数 {len(entries)}",
    )
    for risk in expected_risks:
        hits = sum(1 for entry in entries if risk in " ".join(entry.values()))
        _assert(hits == 1, f"#40 {label} {arg} 风险 {risk!r} 对应 {hits} 条 open_question")
    return entries


def _check_downstream_prompts(result: dict[str, Any], expected_risks: list[str], arg: str) -> None:
    label, text = result["label"], result["artifacts"]["discussion.md"]
    body = _body(text)
    proposal = [i for i in result["doc_requests"] if i["artifact"] == "proposal.md"]
    requirement = [i for i in result["doc_requests"] if i["artifact"] == "requirement.md"]
    _assert(len(proposal) == 1 and len(requirement) == 1, f"#40 {label} {arg} 提案/需求请求数异常")
    for item in (proposal[0], requirement[0]):
        artifact, user = item["artifact"], item["user"]
        _assert(body and body in user, f"#40 {label} {arg} {artifact} 未含最终 discussion.md 全文")
        _assert("## open_questions" in user, f"#40 {label} {arg} {artifact} 缺 open_questions")
        for risk in expected_risks:
            _assert(risk in user, f"#40 {label} {arg} {artifact} 缺最终风险 {risk!r}")
        match = re.search(r"---\s*discussion@([0-9a-f]{8})\s*---", user)
        _assert(match is not None, f"#40 {label} {arg} {artifact} 缺 discussion@<version>")
        version = match.group(1)
        _assert(
            re.search(rf"doc_id:\s*discussion\b[\s\S]*?\nversion:\s*{version}\b", user),
            f"#40 {label} {arg} {artifact} 标签 discussion@{version} 与注入版本不一致",
        )


def _check_docs(result: dict[str, Any]) -> None:
    label, artifacts = result["label"], result["artifacts"]
    for name in ("discussion.md", *DOWNSTREAM):
        _assert(name in artifacts and artifacts[name].strip(), f"#40 {label} 缺少 {name}")
        _assert(
            _frontmatter(artifacts[name]).get("doc_status") == "frozen",
            f"#40 {label} {name} 未 frozen",
        )
    disc = _frontmatter(artifacts["discussion.md"])
    _assert(
        disc.get("type") == "discussion" and disc.get("author_role") == "orchestrator",
        f"#40 {label} discussion.md frontmatter 异常",
    )
    actual = _d069_version(artifacts["discussion.md"])
    _assert(
        disc.get("version") == actual,
        f"#40 {label} discussion version={disc.get('version')!r} want {actual}",
    )
    for name in DOWNSTREAM:
        for heading in ticket_15e.BODIES[name].splitlines():
            if heading.startswith(("## ", "### ")):
                _assert(heading in artifacts[name], f"#40 {label} {name} 缺 {heading!r}")
    for heading in ("## Context", "## Proposed Solution", "## ROI", "## 决策依据"):
        _assert(heading in artifacts["proposal.md"], f"#40 {label} proposal.md 缺 {heading}")
    for heading in ("## 背景与目标", "## 核心用户故事", "## Out of Scope", "## 验收标准"):
        _assert(heading in artifacts["requirement.md"], f"#40 {label} requirement.md 缺 {heading}")


def _check_headings(result: dict[str, Any], rounds: list[int]) -> None:
    text, label = result["artifacts"]["discussion.md"], result["label"]
    actual_rounds = [int(m.group(1)) for m in re.finditer(r"(?m)^## R(\d+)\s*$", text)]
    _assert(actual_rounds == rounds, f"#40 {label} 轮次标题 {actual_rounds}，期望 {rounds}")
    speeches = [
        (m.group(1), int(m.group(2)))
        for m in re.finditer(r"(?m)^### (pm|architect|planner)-R(\d+)\s*$", text)
    ]
    expected = [(role, r) for r in rounds for role in ROLES]
    _assert(
        speeches == expected and len(speeches) == len(set(speeches)),
        f"#40 {label} 发言标题 {speeches}",
    )


def _check_completed_state(result: dict[str, Any]) -> None:
    label, state, manifest, events = (
        result["label"],
        result["state"],
        result["manifest"],
        result["events"],
    )
    _assert(state.get("status") == "completed", f"#40 {label} status={state.get('status')!r}")
    sealed_at = manifest.get("sealed_at")
    _assert(
        isinstance(sealed_at, str) and bool(sealed_at.strip()),
        f"#40 {label} sealed_at={sealed_at!r}",
    )
    completed = [e for e in events if e.get("event") == "run_completed"]
    _assert(
        len(completed) == 1
        and completed[0].get("sealed") is True
        and completed[0].get("sealed_at") == sealed_at,
        f"#40 {label} run_completed/sealed_at 事件不一致",
    )
    _assert(not any(e.get("event") == "run_failed" for e in events), f"#40 {label} 出现 run_failed")
    _assert(
        any(e.get("event") == "run_status_changed" and e.get("to") == "completed" for e in events),
        f"#40 {label} 缺 completed 事件",
    )
    tasks = state.get("tasks") or []
    expected_ids = [*PLANNING_IDS, "T1.1"]
    _assert(
        [t.get("id") for t in tasks] == expected_ids,
        f"#40 {label} tasks={[t.get('id') for t in tasks]}",
    )
    bad_tasks = [(t.get("id"), t.get("status")) for t in tasks if t.get("status") != "DONE"]
    _assert(not bad_tasks, f"#40 {label} 非 DONE 任务：{bad_tasks}")
    tickets = state.get("tickets") or []
    expected_total = len(result["discussion_requests"]) + 12
    _assert(len(tickets) == expected_total, f"#40 {label} 票数 {len(tickets)} != {expected_total}")
    allow_failed = result["tag"] == "4"
    bad = [
        t.get("id")
        for t in tickets
        if t.get("status") != "DONE" and not (allow_failed and t.get("status") == "FAILED")
    ]
    _assert(not bad, f"#40 {label} 异常状态票：{bad}")
    failed = [t for t in tickets if t.get("status") == "FAILED"]
    _assert(len(failed) == (1 if allow_failed else 0), f"#40 {label} FAILED 票数 {len(failed)}")
    _assert(
        any(t.get("kind") == "coding" and t.get("task_id") == "T1.1" for t in tickets),
        f"#40 {label} 缺 T1.1 票",
    )
    _assert(
        not state.get("running") and not state.get("queue"), f"#40 {label} running/queue 未清空"
    )
    _assert(
        any(e.get("event") == "task_graph_sealed" for e in events),
        f"#40 {label} 缺 task_graph_sealed",
    )
    transitions = {
        (e.get("doc_id"), e.get("from"), e.get("to"))
        for e in events
        if e.get("event") == "doc_status_changed"
    }
    for doc_id in ("discussion", "proposal", "requirement", "spec", "design", "test", "task"):
        _assert(
            (doc_id, "draft", "approved") in transitions
            and (doc_id, "approved", "frozen") in transitions,
            f"#40 {label} {doc_id} 缺 draft->approved->frozen",
        )
    _assert(
        result["project_show_rc"] == 0
        and isinstance(result["project_app"], str)
        and APP_MARKER in result["project_app"],
        f"#40 {label} project/main 缺 src/app.py 标记：{result['project_app']!r}",
    )
    _assert(
        not result["worktree_leftovers"],
        f"#40 {label} 遗留 worktree：{result['worktree_leftovers']}",
    )
    _assert(
        len(result["worktree_entries"]) == 1,
        f"#40 {label} worktree 记录未清理：{result['worktree_entries']}",
    )
    _assert(
        not any(entry.get("task_id") == "P-DISCUSSION" for entry in state.get("quarantine") or []),
        f"#40 {label} P-DISCUSSION 不应进 quarantine",
    )


def _check_evaluation_artifacts(result: dict[str, Any]) -> None:
    label, state, manifest = result["label"], result["state"], result["manifest"]
    targets = result.get("targets") or {}
    evaluation_files = result.get("evaluation_files") or {}
    acceptance_files = result.get("acceptance_files") or {}
    _assert("goal.json" in targets, f"#40 {label} 缺少 targets/goal.json")
    goal = json.loads(targets["goal.json"])
    _assert(
        goal.get("schema_version") == "se.evaluation.goal.v1"
        and any(item.get("id") == "DC-01" for item in goal.get("decision_criteria") or [])
        and any(item.get("id") == "CON-01" for item in goal.get("constraints") or []),
        f"#40 {label} goal.json 锚点异常",
    )
    _assert(
        "proposal-0001-r1.md" in targets,
        f"#40 {label} 缺少 targets/proposal-0001-r1.md",
    )
    for name in (
        "eval-0001/plan.json",
        "eval-0001/request.json",
        "eval-0001/input-snapshot.json",
        "eval-0001/decision.json",
        "eval-0001/evaluation.md",
    ):
        _assert(name in evaluation_files, f"#40 {label} 缺少 {name}")
    for seat in ("requirement", "feasibility", "delivery"):
        _assert(
            f"eval-0001/reviews/{seat}.json" in evaluation_files,
            f"#40 {label} 缺少 {seat} 评审",
        )
    decision = json.loads(evaluation_files["eval-0001/decision.json"])
    _assert(
        decision.get("outcome") == "pass" and decision.get("rule_id") == "R4",
        f"#40 {label} decision 异常：{decision.get('outcome')!r}",
    )
    acceptance = json.loads(acceptance_files.get("acceptance-0001.json") or "{}")
    _assert(
        acceptance.get("acceptance_kind") == "auto"
        and acceptance.get("proposal_revision_id") == "proposal-0001-r1",
        f"#40 {label} acceptance 异常",
    )
    report = evaluation_files["eval-0001/evaluation.md"]
    _assert(
        report.startswith(
            "report_type: evaluation\nreport_version: se.evaluation.report.v1\n"
            "evaluation_id: eval-0001\n\n# 多智能体评价报告\n"
        ),
        f"#40 {label} evaluation.md 模板头异常",
    )
    evaluation_state = state.get("evaluation") or {}
    _assert(
        evaluation_state.get("status") == "accepted"
        and evaluation_state.get("current_acceptance_id") == "acceptance-0001"
        and evaluation_state.get("current_evaluation_id") == "eval-0001",
        f"#40 {label} state.evaluation 异常：{evaluation_state!r}",
    )
    _assert(
        (manifest.get("evaluation") or {}).get("max_revisions") == 2,
        f"#40 {label} manifest.evaluation 异常",
    )
    _assert(
        any(
            item.get("task_id") == "P-REQUIREMENT" and item.get("kind") == "doc"
            for item in state.get("tickets") or []
        ),
        f"#40 {label} 缺少 P-REQUIREMENT 文档票",
    )


def _base_checks(result: dict[str, Any]) -> None:
    _check_completed_state(result)
    _check_graph(result, completed=True)
    _check_docs(result)
    _check_evaluation_artifacts(result)
