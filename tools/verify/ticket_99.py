#!/usr/bin/env python3
"""Ticket #99 independent verification: real app-service, real UI, real Chrome/CDP.

The script does not import implementation tests or call evidence module helpers.
It writes temporary read-only fixture runs under .se/ctx/99, boots the repository's
real app-service against them, serves the built UI through an observing/fault
injection gateway, and drives Chromium with real mouse/keyboard/CDP input.

Default: rebuild the UI, then run all browser + HTTP assertions.
--skip-build: reuse an existing dist build for a faster local re-run.
Screenshots are written to docs/evidence/ticket-99 (repo evidence convention).
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WORKTREE = ROOT
CTX = ROOT.parents[1] / "ctx" / "99"
UI = ROOT / "src" / "ui"
DIST = UI / "dist"
SHOTS = ROOT / "docs" / "evidence" / "ticket-99"
A = "run-99-evidence"
G = "run-99-growth"
TARGET = "99999999-4999-4999-8999-999999999999"

CHROME_CANDIDATES = [
    os.environ.get("TICKET_99_CHROME"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

checks = 0
failures: list[str] = []


def check(condition: object, message: str) -> None:
    global checks
    checks += 1
    if not condition:
        failures.append(message)


def must(condition: object, message: str) -> None:
    global checks
    checks += 1
    if not condition:
        raise AssertionError(message)


def sha_text(text: str) -> str:
    return (
        "sha256:"
        + hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()
    )


def sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)).replace("\\", "/"): sha_file(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def put_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def put_text(path: Path, text: str) -> None:
    put_bytes(path, text.encode("utf-8"))


def dump_json(path: Path, value: object) -> None:
    put_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def event(seq: int, name: str, run_id: str = A, **fields: object) -> dict[str, Any]:
    raw: dict[str, Any] = {"seq": seq, "event": name, "run_id": run_id}
    if not fields.get("__no_ts__"):
        raw["ts"] = fields.pop("ts", "2026-12-22T02:00:00.000Z")
    fields.pop("__no_ts__", None)
    raw.update(fields)
    return raw


def build_a(runs: Path) -> Path:
    run = runs / A
    run.mkdir(parents=True, exist_ok=True)
    target_text = "# 当前方案 r1\n\nEVAL-TARGET-MARKER-99。交付回滚步骤已补齐。\n"
    target_hash = sha_text(target_text)
    goal = {
        "goal_id": "goal-99",
        "version": "v1",
        "text": "GOAL-SNAPSHOT-99：可回看、可验证的时间线与证据。",
    }
    manifest = {
        "idea": "证据时间线独立验收夹具",
        "created_at": "2026-12-22T01:00:00.000Z",
        "project_path": r"C:\synthetic\ticket-99",
        "roles": [
            {"role": "coder", "model": "model-coder-99", "executor": "cli"},
            {"role": "tester", "model": "model-tester-99", "executor": "direct"},
        ],
        "versions": {"se-core": "9.9.9", "schema": "ticket-99"},
        "evaluation": {
            "enabled": True,
            "cycle_id": "cycle-99",
            "template_version": "se.evaluation.report.v1",
            "policy_version": "policy-v1",
            "max_revisions": 2,
        },
        "private_note": "MANIFEST_UNLISTED_SECRET_99",
    }
    state = {
        "run_id": A,
        "seq": 100,
        "status": "completed",
        "project_path": r"C:\synthetic\ticket-99",
        "created_at": "2026-12-22T01:00:00.000Z",
        "updated_at": "2026-12-22T04:00:00.000Z",
        "tasks": [{"id": "T-1", "status": "DONE"}, {"id": "T-99", "status": "DONE"}],
        "tickets": [{"id": "TCK-001", "task_id": "T-1", "status": "DONE"}],
        "running": [],
        "queue": [],
        "quarantine": ["T-1"],
        "evaluation": {
            "cycle_id": "cycle-99",
            "status": "accepted",
            "current_round": 1,
            "current_evaluation_id": "eval-0001",
            "current_acceptance_id": "acceptance-0001",
            "current_proposal_revision_id": "proposal-0001-r1",
            "current_proposal_hash": target_hash,
            "revisions_used": 1,
            "max_revisions": 2,
            "max_revisions_source": "state",
        },
    }
    dump_json(run / "manifest.json", manifest)
    dump_json(run / "state.json", state)
    dump_json(
        run / "graph.json",
        {"workflow": {"version": 1, "nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    dump_json(run / "layout.json", {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}})
    put_text(run / "private-secret.txt", "RUN_ROOT_SECRET_99\n")
    put_text(runs / "OUTSIDE_SECRET_99.txt", "OUTSIDE_SECRET_99\n")

    # Artifacts: three valid doc states, unknown and absent declarations, plus
    # an allowlisted review document and non-published siblings that must not list.
    put_text(
        run / "artifacts" / "proposal.md",
        "---\ndoc_status: approved\n---\n# 发布方案\n\n恶意测试原文（必须作为文本显示）：\n"
        "<script>window.__ev99Xss=(window.__ev99Xss||0)+1</script>\n"
        '<img src=x onerror="window.__ev99Xss=99">\n'
        '<a href="javascript:window.__ev99Xss=7">危险链接</a>\n',
    )
    put_text(
        run / "artifacts" / "requirement.md",
        "---\ndoc_status: draft\n---\n# 需求\n\nDraft 状态夹具。\n",
    )
    put_text(
        run / "artifacts" / "spec.md", "---\ndoc_status: frozen\n---\n# 规格\n\nFrozen 状态夹具。\n"
    )
    put_text(
        run / "artifacts" / "design.md",
        "---\ndoc_status: experimental\n---\n# 设计\n\n未知状态夹具。\n",
    )
    put_text(run / "artifacts" / "task.md", "# 任务\n\n无 front matter，应显示未声明。\n")
    put_text(
        run / "artifacts" / "review" / "security.md",
        "---\ndoc_status: frozen\n---\n# 安全复核\n\nREVIEW-DOC-99。\n",
    )
    put_text(run / "artifacts" / "secret-notes.txt", "ARTIFACT_NOT_PUBLISHED_99\n")
    put_text(run / "artifacts" / "evil.html", "ARTIFACT_HTML_NOT_PUBLISHED_99\n")

    # Logs: text, result.json, a >64KiB truncated preview, binary and invalid UTF-8.
    log_dir = run / "logs" / "TCK-001"
    dump_json(
        log_dir / "result.json", {"ticket": "TCK-001", "status": "done", "marker": "RESULT-JSON-99"}
    )
    put_text(log_dir / "run.log", "RUN-LOG-MARKER-99\n<script>window.__ev99Xss=123</script>\n")
    put_bytes(
        log_dir / "big.log", b"BIG_LOG_START_99\n" + b"A" * 70000 + b"\nTAIL_SHOULD_NOT_APPEAR_99\n"
    )
    put_bytes(log_dir / "blob.log", b"\x00\x01\x02PNG\xff\x00BINARY-SECRET-99")
    put_bytes(log_dir / "corrupt.txt", b"\xff\xfe\xfa\xff")

    # Quarantine is name-only even though the file exists.
    put_text(
        run / "quarantine" / "T-1" / "bad-artifact.txt",
        "QUARANTINE_CONTENT_MUST_NOT_BE_SERVED_99\n",
    )

    # Rejected command and its reason document.
    rej = run / "control" / "rejected"
    dump_json(
        rej / f"{TARGET}.json",
        {
            "command": "rm -rf /synthetic/UNIQUE-REJECTED-COMMAND-99",
            "reason_file": f"{TARGET}.reason.json",
        },
    )
    dump_json(
        rej / f"{TARGET}.reason.json", {"reason": "REJECTED-REASON-99 blocked by policy fixture"}
    )

    # Targets.
    dump_json(run / "targets" / "goal.json", goal)
    put_text(run / "targets" / "proposal-0001-r1.md", target_text)

    # Evaluation round material: enough real contract shapes for EvaluationView.
    base = run / "evaluations" / "eval-0001"
    dump_json(
        base / "request.json",
        {
            "schema_version": "se.evaluation.request.v1",
            "evaluation_id": "eval-0001",
            "cycle_id": "cycle-99",
            "round_no": 1,
            "proposal": {
                "revision_id": "proposal-0001-r1",
                "revision_no": 1,
                "content_hash": target_hash,
                "full_text": target_text,
            },
            "prior_blocking_findings": [],
            "template_version": "se.evaluation.report.v1",
        },
    )
    dump_json(
        base / "plan.json",
        {
            "schema_version": "se.evaluation.plan.v1",
            "plan_id": "evalplan-0001",
            "max_revisions": 2,
            "template_version": "se.evaluation.report.v1",
            "rule_version": "se-evaluation-rules.v1",
            "checklist_version": "checklist-core-v1",
        },
    )
    dump_json(
        base / "input-snapshot.json",
        {
            "round_no": 1,
            "proposal_hash": target_hash,
            "request_hash": sha_text("eval-0001/request"),
            "goal_hash": sha_text("ticket-99/goal"),
            "checklist_hash": sha_text("core-v1"),
        },
    )
    decision = {
        "decision_id": "evaldec-0001",
        "outcome": "pass",
        "rule_id": "rule-all-blocking-closed-99",
        "policy_version": "policy-v1",
        "next_action": {"type": "accept"},
        "reason_codes": ["all_blocking_resolved"],
        "open_blocking_finding_ids": [],
        "budget": {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
        "target": {"proposal_revision_id": "proposal-0001-r1", "content_hash": target_hash},
        "prior_finding_results": [],
    }
    dump_json(base / "decision.json", decision)
    dump_json(base / "revision-request.json", {"round_no": 1, "required_changes": []})
    dump_json(base / "author-response.json", {"round_no": 1, "summary": "EVAL-AUTHOR-RESPONSE-99"})
    for seat in ("requirement", "feasibility", "delivery"):
        dump_json(
            base / "reviews" / f"{seat}.json",
            {
                "review_id": f"eval-0001/{seat}/R1",
                "evaluation_id": "eval-0001",
                "seat": seat,
                "status": "complete",
                "findings": [],
                "prior_finding_reviews": [],
            },
        )
    put_text(
        base / "evaluation.md",
        "report_type: evaluation\nreport_version: se.evaluation.report.v1\nevaluation_id: eval-0001\ncycle_id: cycle-99\n\n"
        "# 多智能体评价报告\n\n## 规则结论\n\nEVAL-REPORT-CURRENT-99：本轮通过。\n",
    )
    acceptance = {
        "schema_version": "se.evaluation.acceptance_record.v1",
        "acceptance_id": "acceptance-0001",
        "cycle_id": "cycle-99",
        "evaluation_id": "eval-0001",
        "decision_id": "evaldec-0001",
        "acceptance_kind": "auto",
        "proposal_revision_id": "proposal-0001-r1",
        "proposal_hash": target_hash,
        "proposal_path": "targets/proposal-0001-r1.md",
        "accepted_at": "2026-12-22T12:00:00Z",
        "human_decision_id": None,
        "goal_ref": {
            "goal_id": "goal-99",
            "version": "v1",
            "content_hash": sha_text("ticket-99/goal"),
            "path": "targets/goal.json",
        },
        "waived_blocking_findings": [],
        "conditions": [],
        "advisory_findings": [],
    }
    dump_json(run / "acceptances" / "acceptance-0001.json", acceptance)

    # Real append-only timeline. Every JSONL line below feeds real RunStore ingestion;
    # the UI must distinguish confirmed, pending, malformed, duplicate and foreign rows.
    lines: list[str] = []
    pad = "p" * 430
    for seq in range(1, 95):
        if seq == 1:
            raw = event(
                seq,
                "run_started",
                project_path=r"C:\synthetic\ticket-99",
                max_concurrency=2,
                evidence_note=pad,
            )
        else:
            raw = event(
                seq,
                "changelog_appended",
                changelog_seq=seq,
                status="recorded",
                commit=f"c{seq:04d}",
                task_id="T-HISTORY",
                ticket="TCK-HIST",
                evidence_note=pad,
            )
        lines.append(j(raw))
    lines.append(
        j(
            event(
                95,
                "task_created",
                task_id="T-1",
                ticket="TCK-001",
                phase="build",
                kind="coding",
                playbook="se-default",
                node_id="node-build-99",
            )
        )
    )
    lines.append(
        j(
            event(
                96,
                "human_accept",
                __no_ts__=True,
                task_id="T-1",
                ticket="TCK-001",
                reason="人工接受，时间缺失",
                commit="abc999",
            )
        )
    )
    lines.append(
        j(
            event(
                97,
                "quarantine_created",
                task_id="T-1",
                attempt=2,
                outcome="failed",
                quarantine_path="quarantine/T-1/bad-artifact.txt",
            )
        )
    )
    lines.append(
        j(
            event(
                98,
                "evaluation_review_completed",
                evaluation_id="eval-0001",
                round_no=1,
                seat="delivery",
                review_id="review-99",
            )
        )
    )
    lines.append(
        j(
            event(
                99,
                "custom.evidence.probe",
                task_id="T-99",
                ticket="TCK-001",
                detail="UNKNOWN-RAW-MARKER-99 <script>window.__ev99Xss=(window.__ev99Xss||0)+1</script>"
                '<img src=x onerror="window.__ev99Xss=99">',
            )
        )
    )
    lines.append(
        j(
            event(
                100,
                "ticket_finished",
                task_id="T-1",
                ticket="TCK-001",
                status="DONE",
                attempt=2,
                exit_code=0,
                duration_ms=77,
                evidence_note="UNIQUE-KEYWORD-99",
            )
        )
    )
    # Above state.seq=100: must never enter the confirmed timeline.
    lines.append(
        j(
            event(
                101,
                "ticket_dispatched",
                task_id="T-1",
                ticket="TCK-001",
                attempt=3,
                executor="cli",
                pid=999,
                evidence_note="PENDING-ROW-101",
            )
        )
    )
    lines.append(
        j(
            event(
                102,
                "custom.pending.probe",
                task_id="T-1",
                ticket="TCK-001",
                detail="PENDING-RAW-102",
            )
        )
    )
    # Duplicate seq must be counted and ignored, malformed JSON/seq counted separately,
    # and foreign run rows rejected.
    lines.append(
        j(
            event(
                100,
                "run_failed",
                task_id="T-1",
                phase="duplicate",
                reason="DUPLICATE-ROW-MUST-NOT-APPEAR-99",
            )
        )
    )
    lines.append('{"seq":103,"event":')
    lines.append('{"seq":0,"event":"run_failed","run_id":"' + A + '","reason":"BAD-SEQ-ROW-99"}')
    lines.append(
        j(event(103, "run_started", run_id="run-someone-else", project_path="FOREIGN-RUN-ROW-99"))
    )
    put_text(run / "events.jsonl", "\n".join(lines) + "\n")
    return run


def build_g(runs: Path) -> Path:
    run = runs / G
    run.mkdir(parents=True, exist_ok=True)
    dump_json(
        run / "manifest.json",
        {
            "idea": "增量事件与分页夹具",
            "created_at": "2026-12-22T01:00:00.000Z",
            "project_path": r"C:\synthetic\growth-99",
        },
    )
    dump_json(
        run / "state.json",
        {
            "run_id": G,
            "seq": 120,
            "status": "running",
            "project_path": r"C:\synthetic\growth-99",
            "created_at": "2026-12-22T01:00:00.000Z",
            "updated_at": "2026-12-22T03:00:00.000Z",
            "tasks": [{"id": "T-GROW", "status": "DOING"}],
            "tickets": [{"id": "TCK-GROW", "task_id": "T-GROW", "status": "DOING"}],
            "running": [],
            "queue": [],
            "quarantine": [],
        },
    )
    dump_json(
        run / "graph.json",
        {"workflow": {"version": 1, "nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    dump_json(run / "layout.json", {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}})
    pad = "g" * 520
    rows: list[str] = []
    for seq in range(1, 121):
        if seq == 1:
            raw = event(
                seq,
                "run_started",
                run_id=G,
                project_path=r"C:\synthetic\growth-99",
                evidence_note=pad,
            )
        else:
            raw = event(
                seq,
                "changelog_appended",
                run_id=G,
                changelog_seq=seq,
                status="recorded",
                commit=f"g{seq:04d}",
                task_id="T-GROW",
                ticket="TCK-GROW",
                evidence_note=pad,
            )
        rows.append(j(raw))
    put_text(run / "events.jsonl", "\n".join(rows) + "\n")
    return run


SERVICE_JS = r"""
import { createAppService } from "./src/ui/server/app-service.ts";
const service = createAppService({
  appInfo: { name: "SE ticket99 independent verifier", version: "0.0.0", platform: process.platform },
  runsDir: process.env.T99_RUNS_DIR,
  assetsDir: process.env.T99_ASSETS_DIR,
  secureCookies: false,
});
const address = await service.start();
process.stdout.write("TICKET99_SERVICE=" + JSON.stringify(address) + "\n");
const stop = async () => { try { await service.close(); } finally { process.exit(0); } };
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
"""


class GatewayState:
    def __init__(self, port: int, log_path: Path) -> None:
        self.port = port
        self.log_file = log_path.open("a", encoding="utf-8")
        self.lock = threading.Lock()
        self.hits: list[dict[str, Any]] = []
        self.force_status = 0
        self.fail_older = False

    def record(self, item: dict[str, Any]) -> None:
        with self.lock:
            self.hits.append(item)
            self.log_file.write(json.dumps(item, ensure_ascii=False) + "\n")
            self.log_file.flush()


class GatewayHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: GatewayState

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _handle(self, method: str) -> None:
        state = self.state
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/__control":
            query = urllib.parse.parse_qs(parsed.query)
            with state.lock:
                if query.get("reset_hits") == ["1"]:
                    state.hits.clear()
                if "force_status" in query:
                    state.force_status = int(query["force_status"][0])
                if "fail_older" in query:
                    state.fail_older = query["fail_older"][0] == "1"
                payload = {
                    "hits": list(state.hits),
                    "force_status": state.force_status,
                    "fail_older": state.fail_older,
                }
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else None
        api = parsed.path.startswith("/api/")
        with state.lock:
            forced = int(state.force_status) if api else 0
            older_fault = (
                api
                and state.fail_older
                and parsed.path.endswith("/data/events.jsonl")
                and "view=event-page" in parsed.query
                and "before=" in parsed.query
            )
        upstream = http.client.HTTPConnection("127.0.0.1", state.port, timeout=35)
        status = 502
        headers: list[tuple[str, str]] = []
        response_body = (
            b'{"ok":false,"error":{"code":"INTERNAL_ERROR","message":"ticket99 gateway outage"}}'
        )
        try:
            if forced or older_fault:
                status = forced or 503
                headers = [("Content-Type", "application/json; charset=utf-8")]
            else:
                forwarded = {
                    k: v
                    for k, v in self.headers.items()
                    if k.lower()
                    not in {"host", "connection", "proxy-connection", "accept-encoding"}
                }
                forwarded["Host"] = f"127.0.0.1:{state.port}"
                forwarded["Accept-Encoding"] = "identity"
                upstream.request(method, self.path, body=body, headers=forwarded)
                response = upstream.getresponse()
                status = response.status
                response_body = response.read()
                headers = [
                    (k, v)
                    for k, v in response.getheaders()
                    if k.lower()
                    not in {"transfer-encoding", "connection", "content-length", "keep-alive"}
                ]
        finally:
            upstream.close()
        state.record(
            {
                "method": method,
                "path": self.path,
                "status": status,
                "api": api,
                "fault": "older" if older_fault else ("forced" if forced else ""),
            }
        )
        try:
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(response_body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(response_body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        self.close_connection = True

    def do_GET(self) -> None:
        self._handle("GET")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")


class Gateway(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: GatewayState) -> None:
        self.state = state
        GatewayHandler.state = state
        super().__init__(("127.0.0.1", 0), GatewayHandler)


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("未找到 Chromium；可设置 TICKET_99_CHROME")


def start_service(
    runs: Path, dist: Path, log_path: Path
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node 不在 PATH")
    env = os.environ.copy()
    env["T99_RUNS_DIR"] = str(runs)
    env["T99_ASSETS_DIR"] = str(dist)
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            [node, "--input-type=module", "-e", SERVICE_JS],
            cwd=str(WORKTREE),
            env=env,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        line = proc.stdout.readline()
    if not line.startswith("TICKET99_SERVICE="):
        raise RuntimeError(
            f"app-service 启动失败: {line!r}\n{log_path.read_text(encoding='utf-8', errors='replace')[-1600:]}"
        )
    return proc, json.loads(line[len("TICKET99_SERVICE=") :])


def start_gateway(
    upstream_port: int, log_path: Path
) -> tuple[Gateway, GatewayState, threading.Thread]:
    state = GatewayState(upstream_port, log_path)
    gateway = Gateway(state)
    thread = threading.Thread(
        target=gateway.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return gateway, state, thread


def http_get(port: int, path: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        raw = response.read()
        return {"status": response.status, "headers": response.getheaders(), "body": raw}
    finally:
        conn.close()


def obtain_cookie(port: int, bootstrap_url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(bootstrap_url)
    result = http_get(port, parsed.path + ("?" + parsed.query if parsed.query else ""))
    cookies = [value for key, value in result["headers"] if key.lower() == "set-cookie"]
    must(result["status"] == 303 and bool(cookies), f"bootstrap 经网关失败: {result['status']}")
    name, sep, value = cookies[0].split(";", 1)[0].partition("=")
    must(bool(sep and value), "bootstrap 未返回会话 Cookie")
    return name, value


def stop_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)


def ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def chrome_ws_url(profile: Path) -> str:
    port_file = profile / "DevToolsActivePort"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            if port_file.is_file():
                port = int(
                    port_file.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
                )
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                    targets = json.loads(response.read().decode("utf-8"))
                page = next(
                    (
                        x
                        for x in targets
                        if x.get("type") == "page" and x.get("webSocketDebuggerUrl")
                    ),
                    None,
                )
                if page:
                    return str(page["webSocketDebuggerUrl"])
        except Exception:
            pass
        time.sleep(0.12)
    raise RuntimeError("Chrome DevTools 未就绪")


def stop_chrome(profile: Path) -> None:
    marker = ps_quote(str(profile))
    script = (
        f"$p={marker}; Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like ('*' + $p + '*') } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )
    for _ in range(25):
        if not profile.exists():
            return
        try:
            shutil.rmtree(profile)
            return
        except OSError:
            time.sleep(0.15)


def launch_browser(chrome: str, node: str, profile: Path, evidence_dir: Path) -> str:
    launcher = evidence_dir / "launch_browser.mjs"
    launcher.write_text(
        "import { spawn } from 'node:child_process';\n"
        "const [exe, profile] = process.argv.slice(2);\n"
        "const args = ['--headless=new', '--do-not-de-elevate', '--no-sandbox', '--disable-gpu', '--no-first-run', '--no-default-browser-check',\n"
        "  '--disable-extensions', '--disable-background-networking', '--disable-component-update', '--disable-sync',\n"
        "  '--disable-crash-reporter', '--disable-breakpad', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--window-size=1280,1000', 'about:blank'];\n"
        "const child = spawn(exe, args, { detached: true, stdio: 'ignore', windowsHide: true });\n"
        "child.unref(); console.log(JSON.stringify({ pid: child.pid }));\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    launched = subprocess.run(
        [node, str(launcher), chrome, str(profile)],
        cwd=str(evidence_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if launched.returncode != 0 or '"pid"' not in (launched.stdout or ""):
        raise RuntimeError(
            f"Chromium 启动失败 rc={launched.returncode} out={launched.stdout!r} err={launched.stderr!r}"
        )
    return chrome_ws_url(profile)


CDP_DRIVER = r"""
import fs from 'node:fs';
import path from 'node:path';
const [origin, cookieName, cookieValue, evidenceDir, shotsDir, runsDir, A, G, TARGET] = process.argv.slice(2);
const ws = new WebSocket(process.env.T99_WS_URL);
await new Promise((resolve, reject) => { ws.onopen=resolve; ws.onerror=()=>reject(new Error('CDP websocket failed')); });
let seq=0; const pending=new Map(); const runtimeExceptions=[]; const consoleErrors=[];
ws.onmessage=(ev)=>{
  const m=JSON.parse(typeof ev.data==='string'?ev.data:Buffer.from(ev.data).toString('utf8'));
  if(m.id!==undefined){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);m.error?p.reject(new Error(`${p.method}: ${m.error.message}`)):p.resolve(m.result);return;}
  if(m.method==='Runtime.exceptionThrown'){const d=m.params?.exceptionDetails;runtimeExceptions.push(d?.exception?.description??d?.text??JSON.stringify(d));}
  if(m.method==='Runtime.consoleAPICalled'&&m.params?.type==='error'){consoleErrors.push((m.params.args??[]).map(a=>a.value??a.description??'').join(' ').slice(0,400));}
};
const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject,method});ws.send(JSON.stringify({id,method,params}));});
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
const PRE=`
const clean=s=>typeof s==='string'?s.replace(/\s+/g,' ').trim():null;
const q=(s,r)=> (r??document).querySelector(s);
const qa=(s,r)=>Array.from((r??document).querySelectorAll(s));
const txt=(el)=>clean(el?.textContent);
const rect=(el)=>{if(!el)return null;const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
`;
async function evaluate(body){
  const r=await send('Runtime.evaluate',{expression:`(()=>{${body}\n})()`,returnByValue:true,awaitPromise:true,userGesture:true});
  if(r.exceptionDetails)throw new Error('evaluate failed: '+(r.exceptionDetails.exception?.description??r.exceptionDetails.text));
  return r.result.value;
}
async function waitFor(expr,timeout=15000,interval=80){
  const end=Date.now()+timeout;let last=null;
  while(Date.now()<end){try{if(await evaluate(`return !!(${expr})`))return true;}catch(e){last=e;}await sleep(interval);}
  throw new Error('waitFor timeout: '+expr+(last?' / '+last.message:''));
}
async function control(query){
  const r=await fetch(origin+'/__control?'+query);if(!r.ok)throw new Error('control failed '+r.status);return r.json();
}
let nav=0;
async function navigate(pathName,selector,timeout=18000){
  const query=pathName.includes('?')?'&':'?'; nav+=1;
  await send('Page.navigate',{url:origin+pathName+query+'t99nav='+nav});
  if(selector)await waitFor(`!!document.querySelector(${JSON.stringify(selector)})`,timeout);
  await sleep(180);
}
async function reload(selector,timeout=18000){
  await send('Page.reload',{ignoreCache:true});
  if(selector)await waitFor(`!!document.querySelector(${JSON.stringify(selector)})`,timeout);
  await sleep(180);
}
async function shot(name){
  const res=await send('Page.captureScreenshot',{format:'png',fromSurface:true,captureBeyondViewport:false});
  fs.writeFileSync(path.join(shotsDir,name),Buffer.from(res.data,'base64'));return name;
}
async function point(selector,contains){
  const result=await evaluate(`const list=Array.from(document.querySelectorAll(${JSON.stringify(selector)})).filter(e=>!${JSON.stringify(contains??null)}||e.textContent.includes(${JSON.stringify(contains??'')}));const el=list[0];if(!el)return null;el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});const r=el.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};`);
  if(!result)throw new Error('click target not found: '+selector+' / '+contains);
  return result;
}
async function clickAt(pt){
  await sleep(120);
  await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:pt.x,y:pt.y});
  await send('Input.dispatchMouseEvent',{type:'mousePressed',x:pt.x,y:pt.y,button:'left',buttons:1,clickCount:1});
  await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:pt.x,y:pt.y,button:'left',buttons:0,clickCount:1});
  await sleep(180);
}
async function mouseClick(selector,contains){const pt=await point(selector,contains);await clickAt(pt);}
async function clickTheme(label){
  const wanted=label==='深色'?'dark':'light';
  // Activate the mounted theme button itself rather than a hit-tested screen point.
  // This follows the same browser DOM interaction used by ticket_101 and verifies
  // that the application's real theme handler updates the rendered document.
  const clicked=await evaluate(`const el=Array.from(document.querySelectorAll('.run-theme__option')).find(e=>e.textContent.includes(${JSON.stringify(label)}));if(!el)return false;el.click();return true;`);
  if(!clicked)throw new Error('theme button not found: '+label);
  await waitFor(`document.documentElement.dataset.theme===${JSON.stringify(wanted)}`,1800,60);
}
async function typeInto(selector,value){
  const pt=await point(selector,null);await clickAt(pt);
  await send('Input.dispatchKeyEvent',{type:'keyDown',key:'a',code:'KeyA',modifiers:2,windowsVirtualKeyCode:65});
  await send('Input.dispatchKeyEvent',{type:'keyUp',key:'a',code:'KeyA',modifiers:2,windowsVirtualKeyCode:65});
  if(value.length===0){
    await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Backspace',code:'Backspace',windowsVirtualKeyCode:8});
    await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Backspace',code:'Backspace',windowsVirtualKeyCode:8});
  }else{
    await send('Input.insertText',{text:value});
  }
  await sleep(220);
}
async function setSelect(selector,value){
  const ok=await evaluate(`const el=document.querySelector(${JSON.stringify(selector)});if(!el)return false;const setter=Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set;setter.call(el,${JSON.stringify(value)});el.dispatchEvent(new Event('change',{bubbles:true}));return true;`);
  if(!ok)throw new Error('select missing: '+selector);
  await sleep(240);
}
const TIMELINE=`
const clean=s=>typeof s==='string'?s.replace(/\\s+/g,' ').trim():null;
const q=(s,r)=> (r??document).querySelector(s);
const qa=(s,r)=>Array.from((r??document).querySelectorAll(s));
const txt=(el)=>clean(el?.textContent);
const rect=(el)=>{if(!el)return null;const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
const page=q('.evidence-page'), sc=q('[data-testid="timeline-scroller"]');
const sr=rect(sc);
const params=Object.fromEntries(new URLSearchParams(location.search));
const counts=Object.fromEntries(qa('[data-testid="timeline-counts"] > span').map(el=>[txt(el).replace(/\\s*\\d+$/,'').trim(),Number(q('b',el)?.textContent??NaN)]));
const pendingChip=qa('[data-testid="timeline-counts"] > span').find(el=>txt(el).startsWith('未确认'));
const confirmationEl=q('[data-testid="timeline-confirmation-status"]');
const canvasEl=q('.se-shell__canvas');
const isShown=(el)=>{
  if(!el)return false;
  const r=el.getBoundingClientRect(), c=(canvasEl??document.documentElement).getBoundingClientRect();
  const left=Math.max(0,c.left), top=Math.max(0,c.top), right=Math.min(innerWidth,c.right), bottom=Math.min(innerHeight,c.bottom);
  if(r.width<=0||r.height<=0||r.left<left-1||r.right>right+1||r.top<top-1||r.bottom>bottom+1)return false;
  const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
  return !!hit&&(hit===el||el.contains(hit)||hit.contains(el));
};
const rows=qa('[data-testid="timeline-event"]').map(el=>{
  const r=rect(el), t=q('.timeline-row__time',el), pre=q('details pre',el);
  return {seq:Number(el.dataset.seq),event:el.dataset.event,unknown:el.dataset.unknown==='true',focused:el.dataset.focused==='true',
    label:txt(q('.timeline-row__label',el)),summary:txt(q('.timeline-row__summary',el)),time:txt(t),dateTime:t?.getAttribute('datetime')??null,
    raw:pre?.textContent??'',actions:qa('.timeline-action',el).map(txt),rowText:txt(el),
    visibleInScroller:!!(sr&&r&&r.bottom>sr.top&&r.top<sr.bottom),rect:r};
});
return {url:location.href,pathname:location.pathname,search:location.search,params,
  pageView:page?.dataset.view??null,hasTimeline:!!q('.evidence-timeline'),hasFiles:!!q('.evidence-files'),
  subnavTabs:qa('.run-subnav__tab').map(b=>({id:b.dataset.moduleId,text:txt(b),active:b.dataset.active})),
  headerMeta:txt(q('.evidence-head__meta')),counts,
  confirmation:txt(q('[data-testid="timeline-confirmation-status"]')),
  unconfirmedNotice:{pendingText:txt(pendingChip),statusText:txt(confirmationEl),statusRole:confirmationEl?.getAttribute('role')??null,
    pendingVisible:isShown(pendingChip),statusVisible:isShown(confirmationEl),pendingRect:rect(pendingChip),statusRect:rect(confirmationEl),
    canvasRect:rect(canvasEl),viewport:{width:innerWidth,height:innerHeight}},
  filters:{task:q('[data-testid="filter-task"]')?.value??null,ticket:q('[data-testid="filter-ticket"]')?.value??null,event:q('[data-testid="filter-event"]')?.value??null,keyword:q('[data-testid="filter-keyword"]')?.value??null},
  focusStatus:txt(q('[data-testid="timeline-focus-status"]')),rows,
  seqs:rows.map(r=>r.seq),focused:rows.filter(r=>r.focused).map(r=>r.seq),
  scroller:sc?{scrollTop:sc.scrollTop,scrollHeight:sc.scrollHeight,clientHeight:sc.clientHeight,rect:rect(sc),bottomDistance:sc.scrollHeight-sc.scrollTop-sc.clientHeight}:null,
  footer:txt(q('.evidence-timeline__foot')),newButton:txt(q('.evidence-new-events')),
  alerts:qa('[role="alert"]').map(txt),bodyText:document.body.innerText,
  xss:window.__ev99Xss??null,injectedTags:qa('.evidence-timeline script,.evidence-timeline img,.evidence-timeline iframe').length,
  theme:document.documentElement.dataset.theme??null,bodyBg:getComputedStyle(document.body).backgroundColor,shellBg:getComputedStyle(q('.se-shell')).backgroundColor,
  heading:txt(q('.evidence-head h2')),headingVisible:isShown(q('.evidence-head h2')),
  toasts:qa('.se-shell__toast').map(txt),detailOpen:qa('.timeline-row__raw[open]').length};
`;
async function snapTimeline(){return evaluate(TIMELINE);}
const FILES=`
const clean=s=>typeof s==='string'?s.replace(/\\s+/g,' ').trim():null;
const q=(s,r)=> (r??document).querySelector(s);
const qa=(s,r)=>Array.from((r??document).querySelectorAll(s));
const txt=(el)=>clean(el?.textContent);
const page=q('.evidence-page');
const params=Object.fromEntries(new URLSearchParams(location.search));
const pre=q('[data-testid="preview-text"]');
return {url:location.href,pathname:location.pathname,search:location.search,params,pageView:page?.dataset.view??null,
  hasFiles:!!q('.evidence-files'),hasTimeline:!!q('.evidence-timeline'),
  activeCategory:qa('.evidence-category[aria-selected="true"]').map(txt),
  categories:qa('.evidence-category').map(el=>({text:txt(el),active:el.getAttribute('aria-selected')})),
  breadcrumbs:qa('.evidence-breadcrumb button').map(txt),
  entries:qa('[data-testid="file-entry"]').map(el=>({text:txt(el),pressed:el.getAttribute('aria-pressed')})),
  directories:qa('[data-testid="directory-entry"]').map(txt),
  quarantineNames:qa('[data-testid="quarantine-name"]').map(txt),
  fileButtons:qa('[data-testid="file-entry"]').length,
  previewPath:txt(q('.evidence-preview__head h3')),
  previewBadges:qa('.evidence-preview__badges .badge,.evidence-preview__badges .doc-badge').map(txt),
  docBadge:txt(q('[data-testid="doc-status-badge"]')),
  previewMeta:txt(q('.evidence-preview__meta')),
  previewNotice:txt(q('.evidence-notice')),
  previewHasText:!!pre,previewText:pre?.textContent??null,previewTextLength:pre?.textContent?.length??0,
  previewBody:txt(q('.evidence-preview')),
  previewAlerts:qa('.evidence-preview [role="alert"]').map(txt),
  directoryAlerts:qa('.evidence-browser [role="alert"]').map(txt),
  manifestSummary:txt(q('[data-testid="manifest-summary"]')),
  hasManifestButton:!!q('[data-testid="file-manifest"]'),
  workflowLink:txt(q('[data-testid="evidence-workflow-link"]')),
  bodyText:document.body.innerText,xss:window.__ev99Xss??null,
  injectedTags:qa('.evidence-preview script,.evidence-preview img,.evidence-preview iframe,.evidence-preview object,.evidence-preview embed').length,
  previewScriptLinks:qa('.evidence-preview a').map(a=>({text:txt(a),href:a.getAttribute('href')})),
  toasts:qa('.se-shell__toast').map(txt)};
`;
async function snapFiles(){return evaluate(FILES);}
async function waitPreview(pathName){
  await waitFor(`(()=>{const h=document.querySelector('.evidence-preview__head h3');return h&&h.textContent.includes(${JSON.stringify(pathName)})&&!document.querySelector('.evidence-preview [role="status"]')?.textContent?.includes('正在读取预览');})()`,12000,70);
  await sleep(200);
}
const result={screenshots:[],scenarioErrors:{},runtimeExceptions,consoleErrors,scenarios:{}};
async function scenario(name,fn){try{result.scenarios[name]=await fn();}catch(e){result.scenarioErrors[name]=String(e?.stack??e);}}
async function shotRecord(name){const x=await shot(name);result.screenshots.push(x);return x;}
const controls={};
await send('Page.enable');await send('Runtime.enable');await send('Network.enable');await send('Network.setCacheDisabled',{cacheDisabled:true});
const ck=await send('Network.setCookie',{name:cookieName,value:cookieValue,url:origin,path:'/'});
if(!ck.success)throw new Error('Network.setCookie failed');
try{
  await scenario('timelineLight',async()=>{
    await navigate('/runs/'+A+'?tab=evidence','.evidence-page[data-view="timeline"]');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="100"]')`,12000);
    await sleep(1100);
    await clickTheme('浅色');
    const snap=await snapTimeline();
    await shotRecord('99-timeline-light.png');
    return snap;
  });
  await scenario('timelineDark',async()=>{
    await clickTheme('深色');const snap=await snapTimeline();await shotRecord('99-timeline-dark.png');return snap;
  });
  await scenario('unconfirmedNotice',async()=>{
    await navigate('/runs/'+A+'?tab=evidence','.evidence-page[data-view="timeline"]');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="100"]')&&document.querySelector('[data-testid="timeline-confirmation-status"]')?.textContent?.includes('有 2 条未确认事件')`,12000,90);
    await clickTheme('浅色');
    // Evidence capture: enlarge only the real browser viewport so the page heading,
    // pending-count chip, and footer status remain visible together without scrolling
    // the heading out of view. Restore the normal viewport in finally for later scenarios.
    await send('Emulation.setDeviceMetricsOverride',{width:1256,height:1240,deviceScaleFactor:1,mobile:false});
    try{
      await evaluate(`const canvas=document.querySelector('.se-shell__canvas');if(!canvas)return false;canvas.scrollTop=0;window.scrollTo(0,0);return true;`);
      await sleep(500);
      await waitFor(`(()=>{const heading=document.querySelector('.evidence-head h2');const chip=Array.from(document.querySelectorAll('[data-testid="timeline-counts"] > span')).find(el=>el.textContent.trim().startsWith('未确认'));const status=document.querySelector('[data-testid="timeline-confirmation-status"]');if(!heading||!chip||!status)return false;const visible=(el)=>{const r=el.getBoundingClientRect();const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return r.width>0&&r.height>0&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight&&!!hit&&(hit===el||el.contains(hit)||hit.contains(el));};return visible(heading)&&visible(chip)&&visible(status);})()`,5000,80);
      const snap=await snapTimeline();
      await shotRecord('99-timeline-unconfirmed-notice.png');
      return snap;
    }finally{
      await send('Emulation.clearDeviceMetricsOverride');
      await sleep(450);
    }
  });
  await scenario('timelineReset',async()=>{await clickTheme('浅色');return await snapTimeline();});

  await scenario('filters',async()=>{
    await navigate('/runs/'+A+'?tab=evidence','.evidence-timeline');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="100"]')`,12000);await sleep(600);
    const baseline=await snapTimeline();
    await typeInto('[data-testid="filter-task"]','T-1');
    await waitFor(`new URLSearchParams(location.search).get('task')==='T-1'`);
    await sleep(250);
    const task=await snapTimeline();
    await typeInto('[data-testid="filter-keyword"]','UNIQUE-KEYWORD-99');
    await waitFor(`new URLSearchParams(location.search).get('q')==='UNIQUE-KEYWORD-99'`);
    await sleep(250);
    const keyword=await snapTimeline();
    await mouseClick('button','清空筛选');
    await waitFor(`!new URLSearchParams(location.search).has('task')&&!new URLSearchParams(location.search).has('q')`);
    await sleep(250);
    const cleared=await snapTimeline();
    await typeInto('[data-testid="filter-ticket"]','TCK-002');
    await waitFor(`new URLSearchParams(location.search).get('ticket')==='TCK-002'`);await sleep(250);
    const ticket=await snapTimeline();
    await mouseClick('button','清空筛选');
    await waitFor(`!new URLSearchParams(location.search).has('ticket')`);await sleep(200);
    await typeInto('[data-testid="filter-ticket"]','TCK-001');
    await waitFor(`new URLSearchParams(location.search).get('ticket')==='TCK-001'`);await sleep(250);
    const ticketAttributed=await snapTimeline();
    await mouseClick('button','清空筛选');
    await waitFor(`!new URLSearchParams(location.search).has('ticket')`);await sleep(200);
    await setSelect('[data-testid="filter-event"]','quarantine_created');
    await waitFor(`new URLSearchParams(location.search).get('type')==='quarantine_created'`);await sleep(250);
    const eventType=await snapTimeline();
    await mouseClick('button','清空筛选');
    await waitFor(`!new URLSearchParams(location.search).has('type')`);await sleep(200);
    await typeInto('[data-testid="filter-task"]','T-1');
    await waitFor(`new URLSearchParams(location.search).get('task')==='T-1'`);await sleep(180);
    await setSelect('[data-testid="filter-event"]','ticket_finished');
    await waitFor(`new URLSearchParams(location.search).get('type')==='ticket_finished'`);await sleep(250);
    const combined=await snapTimeline();
    await reload('.evidence-timeline');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="100"]')`,12000);await sleep(400);
    const restored=await snapTimeline();
    await mouseClick('button','清空筛选');
    await waitFor(`!new URLSearchParams(location.search).has('task')&&!new URLSearchParams(location.search).has('type')`);
    return {baseline,task,keyword,cleared,ticket,ticketAttributed,eventType,combined,restored};
  });

  await scenario('deepLinkFocus',async()=>{
    await navigate('/runs/'+A+'?tab=evidence&task=T-9&type=run_failed&q=NO_SUCH&focusKind=event&focusId=20','.evidence-timeline');
    await waitFor(`document.querySelector('[data-testid="timeline-focus-status"]')?.textContent?.includes('已定位：事件 #20')`,20000,120);
    await sleep(450);
    return await snapTimeline();
  });
  await scenario('missingFocus',async()=>{
    await navigate('/runs/'+A+'?tab=evidence&focusKind=event&focusId=9999','.evidence-timeline');
    await waitFor(`document.querySelector('[data-testid="timeline-focus-status"]')?.textContent?.includes('时间线内没有找到事件 #9999')`,25000,140);
    await sleep(350);
    return await snapTimeline();
  });
  await scenario('externalTicketLocate',async()=>{
    await navigate('/runs/'+A+'?tab=evidence&task=STALE&q=STALE','.evidence-timeline');
    await waitFor(`!!document.querySelector('.evidence-page[data-view="timeline"]')`,12000);await sleep(650);
    const dispatched=await evaluate(`const ev=new CustomEvent('se:run-locate',{cancelable:true,detail:{runId:${JSON.stringify(A)},target:{kind:'ticket',ticketId:'TCK-001'},origin:'workflow.verify'}});const ret=window.dispatchEvent(ev);return {ret,prevented:ev.defaultPrevented};`);
    await waitFor(`document.querySelector('[data-testid="timeline-focus-status"]')?.textContent?.includes('已定位：票据 TCK-001')`,8000);
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="100"][data-focused="true"]')`,8000);
    await sleep(400);
    return {...await snapTimeline(),dispatched};
  });

  await scenario('artifactsRoot',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files','.evidence-files');
    await waitFor(`!!document.querySelector('[data-testid="file-entry"]')`,12000);await sleep(250);
    return await snapFiles();
  });
  await scenario('proposalPreviewLight',async()=>{
    await clickTheme('浅色');
    await mouseClick('[data-testid="file-entry"]','proposal.md');
    await waitPreview('artifacts/proposal.md');
    const snap=await snapFiles();await shotRecord('99-evidence-artifact-light.png');return snap;
  });
  await scenario('proposalPreviewDark',async()=>{
    await clickTheme('深色');await sleep(260);
    const snap=await snapFiles();await shotRecord('99-evidence-artifact-dark.png');await clickTheme('浅色');return snap;
  });
  await scenario('reviewDirectory',async()=>{
    await mouseClick('button','产物文档');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="directory-entry"]')).find(e=>e.textContent.includes('review'))`);
    await mouseClick('[data-testid="directory-entry"]','review');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="file-entry"]')).find(e=>e.textContent.includes('security.md'))`);
    await sleep(180);return await snapFiles();
  });
  await scenario('docStatuses',async()=>{
    const out={};
    for(const name of ['requirement.md','spec.md','design.md','task.md']){
      await navigate('/runs/'+A+'?tab=evidence.files&dir=artifacts&file=artifacts/'+name,'.evidence-files');
      await waitPreview('artifacts/'+name);
      out[name]=await snapFiles();
    }
    return out;
  });
  await scenario('logsAndLarge',async()=>{const partial={};try{
    await navigate('/runs/'+A+'?tab=evidence.files','.evidence-files');
    await waitFor(`!!Array.from(document.querySelectorAll('.evidence-category')).find(e=>e.textContent.includes('执行日志'))`,8000);
    await mouseClick('.evidence-category','执行日志');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="directory-entry"]')).find(e=>e.textContent.includes('TCK-001'))`);await sleep(150);
    const root=await snapFiles();
    partial.root={params:root.params,entries:root.entries,directories:root.directories,alerts:root.directoryAlerts};
    await mouseClick('[data-testid="directory-entry"]','TCK-001');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="file-entry"]')).find(e=>e.textContent.includes('big.log'))`);await sleep(150);
    const dir=await snapFiles();
    partial.dir={params:dir.params,entries:dir.entries,directories:dir.directories,alerts:dir.directoryAlerts};
    await mouseClick('[data-testid="file-entry"]','result.json');await waitPreview('logs/TCK-001/result.json');
    const resultJson=await snapFiles();
    partial.resultJson={params:resultJson.params,entries:resultJson.entries,previewPath:resultJson.previewPath,alerts:resultJson.directoryAlerts};
    await mouseClick('[data-testid="file-entry"]','big.log');await waitFor(`document.querySelectorAll('[data-testid="preview-text"]').length===1&&!!document.querySelector('.evidence-notice.is-warning')`,12000);await sleep(250);
    const big=await snapFiles();
    partial.big={params:big.params,entries:big.entries,previewPath:big.previewPath,alerts:big.directoryAlerts,toasts:big.toasts};
    await mouseClick('[data-testid="file-entry"]','blob.log');await waitFor(`!!Array.from(document.querySelectorAll('.evidence-preview__meta div')).find(e=>e.textContent.includes('二进制'))`,12000);await sleep(200);
    const binary=await snapFiles();
    partial.binary={params:binary.params,entries:binary.entries,previewPath:binary.previewPath};
    await mouseClick('[data-testid="file-entry"]','corrupt.txt');await waitFor(`!!Array.from(document.querySelectorAll('.evidence-preview__meta div')).find(e=>e.textContent.includes('无法解码'))`,12000);await sleep(200);
    const corrupt=await snapFiles();
    partial.corrupt={params:corrupt.params,entries:corrupt.entries,previewPath:corrupt.previewPath};
    return {root,dir,resultJson,big,binary,corrupt};
    }catch(e){return {__partialError:String(e?.stack??e),partial};}
  });
  await scenario('missingPreview',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files&dir=artifacts&file=artifacts/test.md','.evidence-files');
    await waitFor(`!!document.querySelector('.evidence-preview [role="alert"]')`,12000);await sleep(220);
    return await snapFiles();
  });
  await scenario('quarantineCategory',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files&dir=quarantine','.evidence-files');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="directory-entry"]')).find(e=>e.textContent.includes('T-1'))`,12000);
    await mouseClick('[data-testid="directory-entry"]','T-1');
    await waitFor(`!!document.querySelector('[data-testid="quarantine-name"]')`,12000);await sleep(200);
    return await snapFiles();
  });
  await scenario('rejectedFiles',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files&dir=control/rejected','.evidence-files');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="file-entry"]')).find(e=>e.textContent.includes(${JSON.stringify(TARGET+'.json')}))`,12000);
    const list=await snapFiles();
    await mouseClick('[data-testid="file-entry"]',TARGET+'.json');await waitPreview(TARGET+'.json');
    const command=await snapFiles();
    await mouseClick('[data-testid="file-entry"]',TARGET+'.reason.json');await waitPreview(TARGET+'.reason.json');
    const reason=await snapFiles();
    return {list,command,reason};
  });
  await scenario('targetsAndEvaluations',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files','.evidence-files');
    await waitFor(`!!document.querySelector('.evidence-category')`,8000);
    await mouseClick('.evidence-category','目标与方案');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="file-entry"]')).find(e=>e.textContent.includes('goal.json'))`);await sleep(150);
    const targets=await snapFiles();
    await mouseClick('[data-testid="file-entry"]','goal.json');await waitPreview('targets/goal.json');
    const goal=await snapFiles();
    await mouseClick('.evidence-category','评价材料');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="directory-entry"]')).find(e=>e.textContent.includes('eval-0001'))`);await sleep(180);
    const evalRoot=await snapFiles();
    await mouseClick('[data-testid="directory-entry"]','eval-0001');
    await waitFor(`!!Array.from(document.querySelectorAll('[data-testid="file-entry"]')).find(e=>e.textContent.includes('evaluation.md'))`);await sleep(180);
    const evalDir=await snapFiles();
    await mouseClick('[data-testid="file-entry"]','evaluation.md');await waitPreview('evaluations/eval-0001/evaluation.md');
    const evalMd=await snapFiles();
    return {targets,goal,evalRoot,evalDir,evalMd};
  });
  await scenario('manifest',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files','.evidence-files');
    await waitFor(`!!document.querySelector('.evidence-category')`,8000);
    await mouseClick('.evidence-category','运行清单');
    await waitFor(`!!document.querySelector('[data-testid="file-manifest"]')`,8000);
    await mouseClick('[data-testid="file-manifest"]',null);
    await waitFor(`!!document.querySelector('[data-testid="manifest-summary"]')`,12000);await sleep(200);
    return await snapFiles();
  });
  await scenario('workflowReturn',async()=>{
    await navigate('/runs/'+A+'?tab=evidence.files&dir=logs/TCK-001&file=logs/TCK-001/result.json','.evidence-files');
    await waitPreview('logs/TCK-001/result.json');
    await mouseClick('[data-testid="evidence-workflow-link"] button','回到工作流');
    await waitFor(`!!document.querySelector('.flow-page .flow-inspector[aria-label="流程检查器"] .flow-facts dd')`,15000,90);
    const flow=await evaluate(`
      const clean=s=>typeof s==='string'?s.replace(/\\s+/g,' ').trim():null;
      const el=document.querySelector('.flow-inspector[aria-label="流程检查器"]');
      const r=el?.getBoundingClientRect();
      const facts={};
      for(const row of Array.from(document.querySelectorAll('.flow-inspector .flow-facts > div'))){
        const key=clean(row.querySelector('dt')?.textContent);
        if(key)facts[key]=clean(row.querySelector('dd')?.textContent);
      }
      return {present:!!el,presentInViewport:!!(el&&r.width>0&&r.height>0&&getComputedStyle(el).visibility!=='hidden'&&getComputedStyle(el).display!=='none'&&r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth),
        kicker:clean(document.querySelector('.flow-inspector .flow-kicker')?.textContent),title:clean(document.querySelector('.flow-inspector h3')?.textContent),
        identity:clean(document.querySelector('.flow-inspector .flow-inspector-id')?.textContent),facts,
        flowPage:!!document.querySelector('.flow-page'),evidencePage:!!document.querySelector('.evidence-page')};
    `);
    return {...await snapFiles(),timeline:await snapTimeline(),flow};
  });

  await scenario('taskUnavailable',async()=>{
    await navigate('/runs/'+A+'?tab=evidence','.evidence-timeline');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="95"]')`,12000);await sleep(400);
    const before=await snapTimeline();
    await mouseClick('[data-seq="95"] .timeline-action','定位任务 T-1');await sleep(650);
    return {before,after:await snapTimeline()};
  });
  await scenario('nodeUnavailable',async()=>{
    await navigate('/runs/'+A+'?tab=evidence','.evidence-timeline');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="95"]')`,12000);await sleep(400);
    const before=await snapTimeline();
    await mouseClick('[data-seq="95"] .timeline-action','定位节点 node-build-99');await sleep(650);
    return {before,after:await snapTimeline()};
  });
  await scenario('crossModuleEvaluation',async()=>{
    await navigate('/runs/'+A+'?tab=evidence','.evidence-timeline');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="98"]')`,12000);await sleep(350);
    await mouseClick('[data-seq="98"] .timeline-action','定位评价轮次');
    await waitFor(`new URLSearchParams(location.search).get('tab')==='evaluation'&&new URLSearchParams(location.search).get('evaluationId')==='eval-0001'`,12000);
    await waitFor(`(()=>{const page=document.querySelector('article.ev-page[aria-label="评价档案"]');if(!page||document.querySelector('.ev-loading'))return false;const glance=page.querySelector('#ev-glance');if(!glance)return false;const text=glance.textContent??'';const facts=Array.from(glance.querySelectorAll('.ev-glance__facts > div')).map(row=>[row.querySelector('dt')?.textContent?.trim(),row.querySelector('dd')?.textContent?.trim()]);const fact=(key)=>facts.find(pair=>pair[0]===key)?.[1]??'';return text.includes('eval-0001 是独立的评价快照')&&fact('正在阅读')==='eval-0001'&&fact('轮次')==='第 1 轮'&&fact('冻结修订')==='proposal-0001-r1';})()`,20000,90);
    await sleep(650);
    await clickTheme('浅色');
    await sleep(250);
    const out=await evaluate(`const page=document.querySelector('article.ev-page[aria-label="评价档案"]');const glance=page?.querySelector('#ev-glance');const facts=Object.fromEntries(Array.from(glance?.querySelectorAll('.ev-glance__facts > div')??[]).map(row=>[row.querySelector('dt')?.textContent?.trim()??'',row.querySelector('dd')?.textContent?.replace(/\\s+/g,' ').trim()??'']).filter(pair=>pair[0]));return {url:location.href,pathname:location.pathname,search:location.search,params:Object.fromEntries(new URLSearchParams(location.search)),evPage:!!page,loadingPage:!!document.querySelector('.ev-loading'),glanceText:glance?.textContent?.replace(/\\s+/g,' ').trim()??null,glanceFacts:facts,evidencePage:!!document.querySelector('.evidence-page'),bodyText:document.body.innerText.slice(0,6000),archive:document.querySelector('.ev-archive-note')?.textContent??null,alert:page?.querySelector('[role="alert"]')?.textContent??null,xss:window.__ev99Xss??null,subnav:Array.from(document.querySelectorAll('.run-subnav__tab')).map(b=>({id:b.dataset.moduleId,active:b.dataset.active})),theme:document.documentElement.dataset.theme??null,bodyBg:getComputedStyle(document.body).backgroundColor,shellBg:getComputedStyle(document.querySelector('.se-shell')).backgroundColor};`);
    if(out.evPage)await shotRecord('99-evaluation-jump-light.png');
    return out;
  });

  await scenario('growthInitial',async()=>{
    await navigate('/runs/'+G+'?tab=evidence','.evidence-timeline');
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="120"]')`,12000);await sleep(600);
    const snap=await snapTimeline();controls.gBefore={seqs:snap.seqs,count:snap.rows.length};return snap;
  });
  await scenario('paginationFailed',async()=>{
    await control('fail_older=1&force_status=0');
    await mouseClick('button','向历史载入更早一页');
    await waitFor(`!!Array.from(document.querySelectorAll('[role="alert"]')).find(e=>e.textContent.includes('读取更早事件失败'))`,12000,100);
    await sleep(350);
    const snap=await snapTimeline();await control('fail_older=0&force_status=0');return snap;
  });
  await scenario('paginationRetried',async()=>{
    await mouseClick('button','重试更早一页');
    await waitFor(`Array.from(document.querySelectorAll('[data-testid="timeline-event"]')).length>${controls.gBefore?.count??0}`,12000,100);
    await waitFor(`!Array.from(document.querySelectorAll('[role="alert"]')).find(e=>e.textContent.includes('读取更早事件失败'))`,5000);
    await sleep(280);return await snapTimeline();
  });
  await scenario('paginationAnchored',async()=>{
    await evaluate(`const sc=document.querySelector('[data-testid="timeline-scroller"]');sc.scrollTop=Math.min(140,Math.max(0,sc.scrollHeight-sc.clientHeight));return sc.scrollTop;`);
    await sleep(180);
    const before=await evaluate(`return (()=>{const clean=s=>typeof s==='string'?s.replace(/\\s+/g,' ').trim():null;const sc=document.querySelector('[data-testid="timeline-scroller"]');const sr=sc.getBoundingClientRect();const rows=Array.from(document.querySelectorAll('[data-testid="timeline-event"]'));const anchor=rows.find(el=>el.getBoundingClientRect().top>=sr.top-1)??rows[0];const r=anchor.getBoundingClientRect();return {seq:Number(anchor.dataset.seq),relTop:r.top-sr.top,scrollTop:sc.scrollTop,firstSeq:Number(rows[0].dataset.seq),count:rows.length};})()`);
    await evaluate(`const b=Array.from(document.querySelectorAll('button')).find(x=>x.textContent.includes('向历史载入更早一页'));if(!b)return false;b.click();return true;`);
    await waitFor(`document.querySelector('[data-testid="timeline-event"]')?.dataset.seq&&Number(document.querySelector('[data-testid="timeline-event"]').dataset.seq)<${before.firstSeq}`,15000,100);
    await sleep(350);
    const after=await snapTimeline();
    const anchor=after.rows.find(r=>r.seq===before.seq);
    const sr=after.scroller.rect;const relTop=anchor?anchor.rect.top-sr.top:null;
    return {before,after,anchorSeq:anchor?.seq??null,anchorRelTop:relTop,anchorDelta:relTop===null?null:Math.abs(relTop-before.relTop)};
  });
  await scenario('newEventNotFollowing',async()=>{
    await evaluate(`const sc=document.querySelector('[data-testid="timeline-scroller"]');sc.scrollTop=0;return sc.scrollTop;`);await sleep(360);
    const before=await snapTimeline();
    const LF=String.fromCharCode(10);
    fs.appendFileSync(path.join(runsDir,G,'events.jsonl'),JSON.stringify({seq:121,event:'ticket_finished',run_id:G,ts:'2026-12-22T03:10:00.000Z',task_id:'T-GROW',ticket:'TCK-GROW',status:'DONE',attempt:1,exit_code:0,duration_ms:42})+LF,'utf8');
    const statePath=path.join(runsDir,G,'state.json');const state=JSON.parse(fs.readFileSync(statePath,'utf8'));state.seq=121;state.updated_at='2026-12-22T03:10:00.000Z';const tmp=statePath+'.tmp';fs.writeFileSync(tmp,JSON.stringify(state,null,2)+LF,'utf8');fs.renameSync(tmp,statePath);
    await waitFor(`!!document.querySelector('[data-testid="timeline-event"][data-seq="121"]')`,25000,160);
    await waitFor(`!!document.querySelector('.evidence-new-events')`,5000,100);
    await sleep(350);
    return {before,after:await snapTimeline()};
  });
  await scenario('jumpedLatest',async()=>{
    await mouseClick('.evidence-new-events',null);
    await waitFor(`!document.querySelector('.evidence-new-events')`,6000,100);await sleep(380);
    return await snapTimeline();
  });
}catch(error){
  result.fatal=String(error?.stack??error);
}finally{
  try{result.finalRuntimeExceptions=runtimeExceptions;ws.close();}catch{}
}
process.stdout.write('TICKET99_RESULT='+JSON.stringify(result)+'\n');
setTimeout(()=>process.exit(0),80);
"""


def run_browser(
    origin: str,
    cookie_name: str,
    cookie_value: str,
    evidence_dir: Path,
    shots_dir: Path,
    runs: Path,
) -> dict[str, Any]:
    node = shutil.which("node")
    must(node is not None, "node 不在 PATH")
    chrome = find_chrome()
    profile = Path(tempfile.mkdtemp(prefix="t99-chrome-profile-"))
    driver = evidence_dir / "cdp_driver.mjs"
    driver.write_text(CDP_DRIVER, encoding="utf-8")
    try:
        ws_url = launch_browser(chrome, node, profile, evidence_dir)
        env = os.environ.copy()
        env["T99_WS_URL"] = ws_url
        proc = subprocess.run(
            [
                node,
                str(driver),
                origin,
                cookie_name,
                cookie_value,
                str(evidence_dir),
                str(shots_dir),
                str(runs),
                A,
                G,
                TARGET,
            ],
            cwd=str(evidence_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=260,
        )
        (evidence_dir / "browser-stdout.log").write_text(proc.stdout, encoding="utf-8")
        (evidence_dir / "browser-stderr.log").write_text(proc.stderr, encoding="utf-8")
        line = next(
            (item for item in proc.stdout.splitlines() if item.startswith("TICKET99_RESULT=")), None
        )
        if line is None:
            raise RuntimeError(f"CDP 驱动无结果 rc={proc.returncode}; stderr={proc.stderr[-1600:]}")
        raw = line[len("TICKET99_RESULT=") :]
        result = json.loads(raw)
        (evidence_dir / "browser-observations.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return result
    finally:
        stop_chrome(profile)


def has_text(value: object, needle: str) -> bool:
    return isinstance(value, str) and needle in value


def scenario(result: dict[str, Any], name: str) -> dict[str, Any]:
    value = result.get("scenarios", {}).get(name)
    check(
        isinstance(value, dict),
        f"场景 {name} 缺少观察；driverErrors={result.get('scenarioErrors', {}).get(name)}",
    )
    return value if isinstance(value, dict) else {}


def verify(
    result: dict[str, Any],
    hits: list[dict[str, Any]],
    runs: Path,
    before_a: dict[str, str],
    before_g: dict[str, str],
    direct: dict[str, Any],
) -> None:
    print("[verify] 独立断言真实浏览器观察、HTTP 轨迹与文件不变性")
    for name, err in result.get("scenarioErrors", {}).items():
        check(
            False, f"驱动场景 {name} 未完成: {err.splitlines()[0] if isinstance(err, str) else err}"
        )
    check(not result.get("fatal"), f"CDP 驱动致命错误: {result.get('fatal')}")
    check(
        not result.get("finalRuntimeExceptions") and not result.get("runtimeExceptions"),
        f"页面出现未捕获异常: {result.get('finalRuntimeExceptions') or result.get('runtimeExceptions')}",
    )
    print(
        f"[verify] console.error 记录 {len(result.get('consoleErrors') or [])} 条（仅诊断，不据此判红）"
    )

    # Registration, URL restore, confirmed-only timeline, counts, missing timestamps, raw unknown, no injection.
    light = scenario(result, "timelineLight")
    check(light.get("params", {}).get("tab") == "evidence", "模块入口 URL 未恢复 ?tab=evidence")
    check(
        light.get("pageView") == "timeline" and light.get("hasTimeline"),
        "证据模块默认时间线视图未注册/挂载",
    )
    sub = light.get("subnavTabs", [])
    check(
        sum(1 for t in sub if t.get("id") == "evidence") == 1,
        f"运行工作台 evidence 模块注册数量不为 1: {sub}",
    )
    check(
        any(t.get("id") == "evidence" and t.get("active") for t in sub),
        "运行内导航未把 evidence 标为当前模块",
    )
    check(not light.get("xss"), f"时间线恶意 HTML 执行了脚本: xss={light.get('xss')}")
    check(
        light.get("injectedTags") == 0, f"时间线原文被注入为 HTML 元素: {light.get('injectedTags')}"
    )
    counts = light.get("counts", {})
    for label, value in [
        ("未确认", 2),
        ("坏行", 2),
        ("重复", 1),
        ("未识别类型", 2),
        ("其他运行", 1),
    ]:
        check(
            counts.get(label) == value,
            f"时间线对齐计数 {label} 应为 {value}，实际 {counts.get(label)} ({counts})",
        )
    check(
        has_text(light.get("confirmation"), "有 2 条未确认事件"),
        f"时间线底部未明确显示未确认计数: {light.get('confirmation')!r}",
    )
    notice = scenario(result, "unconfirmedNotice")
    unconfirmed = notice.get("unconfirmedNotice", {})
    check(
        unconfirmed.get("pendingText") == "未确认2"
        and unconfirmed.get("statusText") == "有 2 条未确认事件"
        and unconfirmed.get("statusRole") == "status",
        f"未确认提示状态不明确或语义缺失: {unconfirmed}",
    )
    check(
        unconfirmed.get("pendingVisible") is True and unconfirmed.get("statusVisible") is True,
        f"未确认提示截图中计数/状态提示未实际显示在视口内: {unconfirmed}",
    )
    check(
        notice.get("theme") == "light"
        and notice.get("heading") == "事件时间线"
        and notice.get("headingVisible") is True,
        f"未确认提示截图未同时呈现浅色主题、完整标题与通知: theme={notice.get('theme')} heading={notice.get('heading')!r} shown={notice.get('headingVisible')}",
    )
    rows = light.get("rows", [])
    byseq = {r["seq"]: r for r in rows}
    for seq in (95, 96, 97, 98, 99, 100):
        check(seq in byseq, f"最新页缺少已确认事件 #{seq}; seqs={light.get('seqs')}")
    for seq in (101, 102, 103):
        check(seq not in byseq, f"未确认/外运行事件 #{seq} 被提前放进主时间线")
    body = light.get("bodyText", "")
    check(
        "PENDING-ROW-101" not in body and "PENDING-RAW-102" not in body,
        "未确认事件原文泄露进主时间线正文",
    )
    check("DUPLICATE-ROW-MUST-NOT-APPEAR-99" not in body, "重复 seq 行未被去重")
    check("FOREIGN-RUN-ROW-99" not in body, "其他 run 的事件行出现在时间线")
    r99 = byseq.get(99, {})
    check(
        r99.get("unknown") is True and has_text(r99.get("label"), "未识别事件类型"),
        f"未知事件未标记未识别类型: {r99.get('label')!r}",
    )
    check(
        "custom.evidence.probe" in (r99.get("rowText") or "")
        or r99.get("event") == "custom.evidence.probe",
        "未知事件原始 event 名称丢失",
    )
    check(
        "UNKNOWN-RAW-MARKER-99" in (r99.get("raw") or "")
        and "<script>window.__ev99Xss" in (r99.get("raw") or ""),
        "未知事件只读 JSON 未保留原始载荷/原文",
    )
    check(
        "保留原文" in (r99.get("summary") or "") and "未识别事件类型" in (r99.get("summary") or ""),
        f"未知事件摘要未说明保留原文: {r99.get('summary')!r}",
    )
    r96 = byseq.get(96, {})
    check(r96.get("time") == "—", f"缺失 ts 未显示 —，实际 {r96.get('time')!r}")
    check(r96.get("dateTime") is None, f"缺失 ts 时虚构了 datetime 属性: {r96.get('dateTime')!r}")
    check(
        r96.get("label") == "人工接受",
        f"已知事件 human_accept 的中文标题不正确: {r96.get('label')!r}",
    )
    check(
        "人工接受" in (r96.get("summary") or "") and "abc999" in (r96.get("summary") or ""),
        f"已知事件摘要缺字段: {r96.get('summary')!r}",
    )
    check(
        any("定位任务 T-1" in a for a in byseq.get(95, {}).get("actions", [])),
        "任务事件未提供真实定位入口",
    )
    check(
        any("定位评价轮次" in a and "eval-0001" in a for a in byseq.get(98, {}).get("actions", [])),
        "评价事件未提供定位入口",
    )
    check(
        any("查看工单日志 TCK-001" in a for a in byseq.get(100, {}).get("actions", [])),
        "工单事件未提供日志定位入口",
    )
    dark = scenario(result, "timelineDark")
    check(dark.get("theme") == "dark", f"时间线深色主题未生效: {dark.get('theme')}")
    check(
        light.get("theme") == "light" and light.get("bodyBg") != dark.get("bodyBg"),
        f"浅/深色计算背景未变化: {light.get('bodyBg')} / {dark.get('bodyBg')}",
    )

    f = scenario(result, "filters")
    base, task, keyword = f.get("baseline", {}), f.get("task", {}), f.get("keyword", {})
    check(
        base.get("seqs")
        and task.get("seqs")
        and len(task.get("seqs", [])) < len(base.get("seqs", [])),
        f"任务筛选未减少行数: {base.get('seqs')} -> {task.get('seqs')}",
    )
    check(
        task.get("filters", {}).get("task") == "T-1"
        and task.get("params", {}).get("task") == "T-1",
        "任务筛选未反映在控件与 URL",
    )
    check(
        98 not in task.get("seqs", [])
        and 97 in task.get("seqs", [])
        and 100 in task.get("seqs", []),
        f"任务精确筛选结果异常: {task.get('seqs')}",
    )
    check(
        task.get("seqs") == [95, 96, 97, 100],
        f"task=T-1 混入其他任务或未公开归属的事件: {task.get('seqs')}",
    )
    check(
        keyword.get("params", {}).get("q") == "UNIQUE-KEYWORD-99" and keyword.get("seqs") == [100],
        f"关键词筛选未精确命中原文行: {keyword.get('seqs')}",
    )
    check(
        task.get("headerMeta", "").find("仅当前已载入范围") >= 0
        if False
        else "仅当前已载入范围" in task.get("headerMeta", ""),
        f"筛选计数未声明仅为当前已载入范围: {task.get('headerMeta')!r}",
    )
    check(
        base.get("headerMeta", "").split("已载入", 1)[-1].split("条", 1)[0].strip()
        == task.get("headerMeta", "").split("已载入", 1)[-1].split("条", 1)[0].strip(),
        f"筛选后把展示数量当成了全局总数/改变了已载入数: {base.get('headerMeta')!r} -> {task.get('headerMeta')!r}",
    )
    cleared = f.get("cleared", {})
    check(
        not any(k in cleared.get("params", {}) for k in ("task", "ticket", "type", "q"))
        and cleared.get("seqs") == base.get("seqs"),
        "一键清空筛选未恢复全部已载入事件或未清理 URL",
    )
    check(
        all(
            cleared.get("filters", {}).get(k) == "" for k in ("task", "ticket", "event", "keyword")
        ),
        f"清空筛选后控件仍有值: {cleared.get('filters')}",
    )
    check(
        f.get("ticket", {}).get("params", {}).get("ticket") == "TCK-002"
        and f.get("ticket", {}).get("seqs") == [],
        f"未在事件公开字段声明的票据不应归因命中: {f.get('ticket', {}).get('seqs')}",
    )
    check(
        f.get("ticketAttributed", {}).get("params", {}).get("ticket") == "TCK-001"
        and f.get("ticketAttributed", {}).get("seqs") == [96, 100],
        f"公开字段归因的票据筛选异常: {f.get('ticketAttributed', {}).get('seqs')}",
    )
    check(
        f.get("eventType", {}).get("params", {}).get("type") == "quarantine_created"
        and f.get("eventType", {}).get("seqs") == [97],
        f"事件类型筛选异常: {f.get('eventType', {}).get('seqs')}",
    )
    restored = f.get("restored", {})
    check(
        restored.get("params", {}).get("task") == "T-1"
        and restored.get("params", {}).get("type") == "ticket_finished",
        f"刷新后筛选 URL 未保留: {restored.get('params')}",
    )
    check(
        restored.get("filters", {}).get("task") == "T-1"
        and restored.get("filters", {}).get("event") == "ticket_finished"
        and restored.get("seqs") == [100],
        f"刷新后未恢复筛选控件/结果: {restored.get('filters')} {restored.get('seqs')}",
    )

    deep = scenario(result, "deepLinkFocus")
    check(
        deep.get("params", {}).get("focusKind") == "event"
        and deep.get("params", {}).get("focusId") == "20",
        f"定位恢复参数缺失: {deep.get('params')}",
    )
    check(
        not any(k in deep.get("params", {}) for k in ("task", "type", "q")),
        f"定位意图未清除冲突筛选: {deep.get('params')}",
    )
    check(
        has_text(deep.get("focusStatus"), "已定位：事件 #20") and deep.get("focused") == [20],
        f"深链事件定位未命中/高亮: {deep.get('focusStatus')} {deep.get('focused')}",
    )
    row20 = next((r for r in deep.get("rows", []) if r["seq"] == 20), {})
    check(
        row20.get("visibleInScroller") is True,
        "自动翻回历史并定位事件 #20 后，目标行不在滚动视口内",
    )
    missing = scenario(result, "missingFocus")
    check(
        has_text(missing.get("focusStatus"), "时间线内没有找到事件 #9999"),
        f"定位失败静默或提示不明确: {missing.get('focusStatus')}",
    )
    check(missing.get("focused") == [], f"定位不存在事件时仍高亮其他行: {missing.get('focused')}")
    ext = scenario(result, "externalTicketLocate")
    check(
        ext.get("dispatched", {}).get("prevented") is True,
        f"外部票据定位意图未被共享事件接收: {ext.get('dispatched')}",
    )
    check(
        has_text(ext.get("focusStatus"), "已定位：票据 TCK-001（2 条关联事件）")
        and ext.get("focused") == [96, 100],
        f"外部票据定位未清除筛选并高亮: {ext.get('focusStatus')} {ext.get('focused')}",
    )
    check(
        ext.get("params", {}).get("focusKind") == "ticket"
        and ext.get("params", {}).get("focusId") == "TCK-001"
        and not any(k in ext.get("params", {}) for k in ("task", "q")),
        f"外部定位 URL 未恢复且未清冲突筛选: {ext.get('params')}",
    )

    # Evidence directory, whitelist, doc states, HTML safety, binary/large/missing/corrupt.
    root = scenario(result, "artifactsRoot")
    root_names = " ".join(e.get("text", "") for e in root.get("entries", []))
    for name in ("proposal.md", "requirement.md", "spec.md", "design.md", "task.md"):
        check(name in root_names, f"产物目录缺少白名单文件 {name}: {root.get('entries')}")
    check(
        "review" in " ".join(root.get("directories", [])),
        f"产物目录缺少 review 白名单子目录: {root.get('directories')}",
    )
    check(
        "secret-notes.txt" not in root_names
        and "evil.html" not in root_names
        and "secret-notes.txt" not in root.get("bodyText", ""),
        "产物目录展示了不在白名单内的任意文件",
    )
    check(
        not root.get("params", {}).get("dir") or root.get("params", {}).get("dir") == "artifacts",
        f"证据目录未以白名单根开始: {root.get('params')}",
    )
    prop = scenario(result, "proposalPreviewLight")
    check(
        prop.get("params", {}).get("file") == "artifacts/proposal.md"
        and prop.get("previewPath") == "artifacts/proposal.md",
        f"产物预览/URL 未恢复: {prop.get('params')} {prop.get('previewPath')}",
    )
    check(
        prop.get("docBadge") == "doc:approved",
        f"doc_status approved 未显示三态徽章: {prop.get('docBadge')!r}",
    )
    check(
        prop.get("previewHasText")
        and "<script>window.__ev99Xss" in (prop.get("previewText") or "")
        and "<img src=x onerror" in (prop.get("previewText") or ""),
        "恶意 HTML 原文未作为纯文本完整展示",
    )
    check(
        not prop.get("xss") and prop.get("injectedTags") == 0,
        f"恶意产物触发脚本/被解析成 DOM: xss={prop.get('xss')} tags={prop.get('injectedTags')}",
    )
    check(
        not prop.get("previewScriptLinks"),
        f"预览中产生可自动执行的链接: {prop.get('previewScriptLinks')}",
    )
    p_dark = scenario(result, "proposalPreviewDark")
    check(
        p_dark.get("xss") is None and prop.get("docBadge") == "doc:approved",
        "深色模式下预览语义或安全状态改变",
    )
    review = scenario(result, "reviewDirectory")
    check(
        "security.md" in " ".join(e.get("text", "") for e in review.get("entries", []))
        and any("review" in b for b in review.get("breadcrumbs", [])),
        f"产物 review 子目录不可浏览: {review.get('entries')} {review.get('breadcrumbs')}",
    )
    docs = scenario(result, "docStatuses")
    for name, expected in [
        ("requirement.md", "doc:draft"),
        ("spec.md", "doc:frozen"),
        ("design.md", "doc:未知状态"),
        ("task.md", "doc:未声明"),
    ]:
        got = docs.get(name, {}).get("docBadge")
        check(got == expected, f"{name} doc_status 应为 {expected}，实际 {got!r}")
        check(not docs.get(name, {}).get("xss"), f"{name} 预览执行了脚本")
    logs = scenario(result, "logsAndLarge")
    check(
        "TCK-001" in " ".join(logs.get("root", {}).get("directories", [])),
        f"执行日志未列出工单目录: {logs.get('root', {}).get('directories')}",
    )
    dir_names = " ".join(e.get("text", "") for e in logs.get("dir", {}).get("entries", []))
    for name in ("result.json", "run.log", "big.log", "blob.log", "corrupt.txt"):
        check(name in dir_names, f"日志目录未列出 {name}: {logs.get('dir', {}).get('entries')}")
    rj = logs.get("resultJson", {})
    check(
        rj.get("previewPath") == "logs/TCK-001/result.json"
        and "RESULT-JSON-99" in (rj.get("previewText") or ""),
        "工单 result.json 未只读预览",
    )
    big = logs.get("big", {})
    check(
        big.get("previewPath") == "logs/TCK-001/big.log" and big.get("previewHasText"),
        "大日志未进入文本预览",
    )
    check(
        has_text(big.get("previewNotice"), "预览已截断")
        and "65,536" in (big.get("previewNotice") or ""),
        f"超过 64KiB 未明确截断与上限: notice={big.get('previewNotice')!r}",
    )
    check(
        "预览已截断" in " ".join(big.get("previewBadges", [])),
        f"大日志缺少截断徽章: {big.get('previewBadges')}",
    )
    check(
        (big.get("previewText") or "").startswith("BIG_LOG_START_99\n")
        and len(big.get("previewText") or "") <= 65536,
        f"大日志前缀/字节上限异常: len={big.get('previewTextLength')}",
    )
    check(
        "TAIL_SHOULD_NOT_APPEAR_99" not in (big.get("bodyText") or ""),
        "大日志截断后仍把整个文件塞进 DOM",
    )
    b = logs.get("binary", {})
    check(
        b.get("previewPath") == "logs/TCK-001/blob.log" and not b.get("previewHasText"),
        "二进制文件不应展示文本正文",
    )
    check(
        "二进制文件，不展示内容" in (b.get("previewBody") or "")
        and "二进制" in (b.get("previewMeta") or ""),
        f"二进制降级说明缺失: {b.get('previewBody')!r}",
    )
    check("BINARY-SECRET-99" not in (b.get("bodyText") or ""), "二进制载荷泄露到页面")
    c = logs.get("corrupt", {})
    check(
        c.get("previewPath") == "logs/TCK-001/corrupt.txt" and not c.get("previewHasText"),
        "损坏 UTF-8 文件不应展示文本正文",
    )
    check(
        "无法按 UTF-8 解码" in (c.get("previewBody") or "")
        and "无法解码" in (c.get("previewMeta") or ""),
        f"不可解码降级说明缺失: {c.get('previewBody')!r}",
    )
    mp = scenario(result, "missingPreview")
    check(
        any("预览读取失败" in a for a in mp.get("previewAlerts", []))
        and any("证据尚不存在或文件缺失" in a for a in mp.get("previewAlerts", [])),
        f"缺失证据未明确报错: {mp.get('previewAlerts')}",
    )
    check(
        not mp.get("previewHasText") and mp.get("params", {}).get("file") == "artifacts/test.md",
        "缺失文件被伪装为空文件或 URL 未恢复",
    )
    q = scenario(result, "quarantineCategory")
    check(
        "隔离区" in " ".join(q.get("activeCategory", [])),
        f"未进入隔离区类别: {q.get('activeCategory')}",
    )
    check(
        any("bad-artifact.txt" in n for n in q.get("quarantineNames", []))
        and q.get("fileButtons") == 0,
        f"隔离区应只列只读文件名且无文件按钮: names={q.get('quarantineNames')} buttons={q.get('fileButtons')}",
    )
    check(
        "QUARANTINE_CONTENT_MUST_NOT_BE_SERVED_99" not in (q.get("bodyText") or "")
        and not q.get("previewPath"),
        "隔离区内容被读取/展示",
    )
    rej = scenario(result, "rejectedFiles")
    check(
        "UNIQUE-REJECTED-COMMAND-99" in (rej.get("command", {}).get("previewText") or "")
        and rej.get("command", {}).get("previewPath") == f"control/rejected/{TARGET}.json",
        f"被拒命令原文未只读显示: {rej.get('command', {}).get('previewPath')}",
    )
    check(
        "REJECTED-REASON-99" in (rej.get("reason", {}).get("previewText") or ""), "被拒原因未显示"
    )
    te = scenario(result, "targetsAndEvaluations")
    check(
        "GOAL-SNAPSHOT-99" in (te.get("goal", {}).get("previewText") or ""),
        "targets/goal.json 未预览",
    )
    check(
        "eval-0001" in " ".join(te.get("evalRoot", {}).get("directories", []))
        and any(
            "evaluation.md" in e.get("text", "") for e in te.get("evalDir", {}).get("entries", [])
        ),
        f"评价材料目录未列出 eval-0001/evaluation.md: {te.get('evalRoot', {}).get('directories')} {te.get('evalDir', {}).get('entries')}",
    )
    check(
        "EVAL-REPORT-CURRENT-99" in (te.get("evalMd", {}).get("previewText") or ""),
        "evaluation.md 预览缺少原文",
    )
    mf = scenario(result, "manifest")
    summary = mf.get("manifestSummary") or ""
    for needle in ("model-coder-99", "se-core", "9.9.9", "cycle-99"):
        check(needle in summary, f"运行清单只读摘要缺少 {needle}: {summary!r}")
    check(
        "MANIFEST_UNLISTED_SECRET_99" not in summary
        and "MANIFEST_UNLISTED_SECRET_99" not in (mf.get("bodyText") or ""),
        "manifest 摘要泄露了非固定字段原文",
    )
    check(mf.get("hasManifestButton") is True, "运行清单类别入口缺失")

    # Cross-module and explicit unavailable/landed behavior.
    wr = scenario(result, "workflowReturn")
    wr_tl, wr_flow = wr.get("timeline", {}), wr.get("flow", {})
    wr_params = wr.get("params", {})
    check(
        wr.get("pathname") == f"/runs/{A}"
        and wr_params.get("tab") == "flow"
        and wr_params.get("node") == "ticket:TCK-001"
        and wr_params.get("view") == "tree",
        f"证据工单回跳未以同路径 SPA query 恢复 flow 工单定位: url={wr.get('url')} params={wr_params}",
    )
    check(
        wr.get("hasFiles") is False
        and wr_tl.get("hasFiles") is False
        and wr_tl.get("hasTimeline") is False
        and wr_flow.get("flowPage") is True
        and wr_flow.get("evidencePage") is False,
        f"证据工单回跳未实际切换 flow 页面: files={wr.get('hasFiles')} tl={wr_tl.get('hasFiles')}/{wr_tl.get('hasTimeline')} flow={wr_flow}",
    )
    check(
        wr_flow.get("present") is True
        and wr_flow.get("presentInViewport") is True
        and wr_flow.get("kicker") == "INSPECTOR / TICKET"
        and "TCK-001" in (wr_flow.get("identity") or ""),
        f"flow 检查器未可见展示目标工单: {wr_flow}",
    )
    wr_facts = wr_flow.get("facts", {})
    check(
        wr_facts.get("权威状态") == "完成（DONE）" and wr_facts.get("所属任务项") == "T-1",
        f"flow 检查器未恢复 TCK-001 的 DONE/T-1 快照: {wr_facts}",
    )
    task_u = scenario(result, "taskUnavailable")
    ta = task_u.get("after", {})
    task_notice = "尚未接入" in " ".join(ta.get("toasts", [])) or "没有可接收" in " ".join(
        ta.get("toasts", [])
    )
    task_jump = ta.get("params", {}).get("tab") != "evidence" or ta.get("pathname") != f"/runs/{A}"
    check(
        task_notice or task_jump,
        f"时间线任务跳转既未真实跳转也无明确未接入说明: toasts={ta.get('toasts')} url={ta.get('url')}",
    )
    node_u = scenario(result, "nodeUnavailable")
    na = node_u.get("after", {})
    node_notice = "尚未接入" in " ".join(na.get("toasts", [])) or "没有可接收" in " ".join(
        na.get("toasts", [])
    )
    node_jump = na.get("params", {}).get("tab") != "evidence" or na.get("pathname") != f"/runs/{A}"
    check(
        node_notice or node_jump,
        f"时间线节点跳转既未真实跳转也无明确未接入说明: toasts={na.get('toasts')} url={na.get('url')}",
    )
    cm = scenario(result, "crossModuleEvaluation")
    check(
        cm.get("evPage") is True and cm.get("evidencePage") is False,
        f"evidence→evaluation.dossier 未真正切换模块: ev={cm.get('evPage')} evidence={cm.get('evidencePage')}",
    )
    check(
        cm.get("params", {}).get("tab") == "evaluation"
        and cm.get("params", {}).get("evaluationId") == "eval-0001"
        and cm.get("params", {}).get("round") == "1",
        f"跨模块定位 URL 未正确恢复评价轮次: {cm.get('params')}",
    )
    cm_facts = cm.get("glanceFacts", {})
    check(
        cm.get("loadingPage") is False
        and "eval-0001 是独立的评价快照" in (cm.get("glanceText") or "")
        and cm_facts.get("正在阅读") == "eval-0001"
        and cm_facts.get("轮次") == "第 1 轮"
        and cm_facts.get("冻结修订") == "proposal-0001-r1",
        f"跨模块跳转后评价目标轮次正文未加载完成: facts={cm_facts} loading={cm.get('loadingPage')} glance={cm.get('glanceText')!r}",
    )
    check(
        cm.get("pathname") == f"/runs/{A}" and not cm.get("alert"),
        f"跨模块跳转后评价路由或错误态异常: path={cm.get('pathname')} alert={cm.get('alert')!r}",
    )
    check(
        cm.get("theme") == "light"
        and cm.get("shellBg") == light.get("shellBg")
        and cm.get("shellBg") != dark.get("shellBg"),
        f"评价跨模块截图未真实切换到浅色主题: theme={cm.get('theme')} shellBg={cm.get('shellBg')} light={light.get('shellBg')} dark={dark.get('shellBg')}",
    )
    check(not cm.get("xss"), f"评价跳转过程触发恶意脚本标记: {cm.get('xss')!r}")

    # Pagination: failure keeps rows, retry recovers, history position anchors, new events don't steal scroll.
    gi = scenario(result, "growthInitial")
    check(
        len(gi.get("rows", [])) >= 1 and has_text(gi.get("confirmation"), "等待事件"),
        f"增量 run 初始时间线未就绪: count={len(gi.get('rows', []))} confirm={gi.get('confirmation')!r}",
    )
    pf = scenario(result, "paginationFailed")
    check(
        any("读取更早事件失败" in a and "保留当前时间线" in a for a in pf.get("alerts", [])),
        f"更早分页失败未保留内容并提示: {pf.get('alerts')}",
    )
    check(
        pf.get("seqs") == gi.get("seqs"),
        f"分页失败改变了已加载事件集合: before={len(gi.get('seqs', []))} after={len(pf.get('seqs', []))}",
    )
    check(
        any(
            h.get("status") == 503
            and "view=event-page" in h.get("path", "")
            and "before=" in h.get("path", "")
            for h in hits
        ),
        "未观察到真实更早页 503 故障（网关未命中分页请求）",
    )
    pr = scenario(result, "paginationRetried")
    check(
        len(pr.get("rows", [])) > len(gi.get("rows", []))
        and pr.get("seqs")
        and gi.get("seqs")
        and pr["seqs"][0] < gi["seqs"][0],
        f"重试后未追加更早事件: before={len(gi.get('rows', []))} after={len(pr.get('rows', []))}",
    )
    check(
        not any("读取更早事件失败" in a for a in pr.get("alerts", [])),
        f"重试成功后错误提示未消失: {pr.get('alerts')}",
    )
    pa = scenario(result, "paginationAnchored")
    check(
        pa.get("anchorSeq") == pa.get("before", {}).get("seq")
        and pa.get("anchorDelta") is not None
        and pa["anchorDelta"] <= 5,
        f"向历史加载一页后视口锚点漂移: before={pa.get('before')} delta={pa.get('anchorDelta')}",
    )
    check(
        pa.get("after", {}).get("seqs")
        and pa.get("before", {}).get("firstSeq")
        and pa["after"]["seqs"][0] < pa["before"]["firstSeq"],
        "锚点场景没有真正预置更早行",
    )
    nf = scenario(result, "newEventNotFollowing")
    nb, na2 = nf.get("before", {}), nf.get("after", {})
    check(
        121 in na2.get("seqs", []),
        f"增量确认事件 #121 未随真实刷新进入时间线: max={max(na2.get('seqs', [0]))}",
    )
    check(
        has_text(na2.get("newButton"), "条新事件") and has_text(na2.get("newButton"), "回到最新"),
        f"用户不在底部时未显示有新事件提示: {na2.get('newButton')!r}",
    )
    check(
        na2.get("scroller") and na2["scroller"]["scrollTop"] <= 5,
        f"新事件到来把用户滚动位置抢走了: {na2.get('scroller')}",
    )
    check(
        nb.get("scroller") and na2["scroller"]["bottomDistance"] > 100
        if na2.get("scroller")
        else False,
        "新事件后实际上处于底部，无法验证不抢滚动",
    )
    jl = scenario(result, "jumpedLatest")
    check(
        not jl.get("newButton") and jl.get("scroller") and jl["scroller"]["bottomDistance"] <= 60,
        f"点击有新事件/回到最新后未跳到最新底部: button={jl.get('newButton')!r} scroller={jl.get('scroller')}",
    )
    check(jl.get("seqs") and 121 in jl["seqs"], "回到最新后事件 #121 不在列表")

    # HTTP observation, direct API gates, and file immutability.
    check(
        not any(h.get("method") not in {"GET", "HEAD"} for h in hits),
        f"出现写入/非只读 HTTP 动词: {[h for h in hits if h.get('method') not in {'GET', 'HEAD'}]}",
    )
    check(
        any(
            h.get("status") == 200
            and "view=preview" in h.get("path", "")
            and "/data/artifacts/proposal.md" in h.get("path", "")
            for h in hits
        ),
        "没有观察到真实产物预览 GET 请求",
    )
    check(
        any(
            h.get("status") == 200
            and "view=preview" in h.get("path", "")
            and "big.log" in h.get("path", "")
            for h in hits
        ),
        "没有观察到真实大日志预览 GET 请求",
    )
    check(
        not any(
            h.get("status") == 200
            and "/data/quarantine/" in h.get("path", "")
            and "bad-artifact.txt" in h.get("path", "")
            for h in hits
        ),
        "浏览器/网关曾成功读取隔离区文件内容",
    )
    check(
        any(h.get("status") == 404 and "/data/artifacts/test.md" in h.get("path", "") for h in hits)
        or bool(direct.get("missing")),
        "缺失文件场景没有真实 404 读取",
    )
    for key, value in direct.items():
        check(value.get("ok") is True, f"直连 API 安全门禁失败 {key}: {value}")
    after_a = tree_hashes(runs / A)
    check(
        before_a == after_a,
        f"验收期间主运行目录被修改: changed={sorted(set(before_a.items()) ^ set(after_a.items()))[:6]}",
    )
    after_g = tree_hashes(runs / G)
    allowed_changed = {"state.json", "events.jsonl"}
    check(
        {k: v for k, v in before_g.items() if k not in allowed_changed}
        == {k: v for k, v in after_g.items() if k not in allowed_changed},
        "除验收脚本主动追加的 state/events 外，增量 run 目录发生了非预期变化",
    )
    check(
        set(after_g) == set(before_g),
        f"增量 run 出现/丢失了预期之外的文件: before={sorted(set(before_g) - set(after_g))} after={sorted(set(after_g) - set(before_g))}",
    )
    expected_shots = [
        "99-timeline-light.png",
        "99-timeline-dark.png",
        "99-timeline-unconfirmed-notice.png",
        "99-evidence-artifact-light.png",
        "99-evidence-artifact-dark.png",
        "99-evaluation-jump-light.png",
    ]
    for name in expected_shots:
        path = SHOTS / name
        check(path.is_file() and path.stat().st_size > 3000, f"截图缺失或过小: {path}")
    check(
        set(result.get("screenshots") or []) >= set(expected_shots),
        f"浏览器截图清单不完整: {result.get('screenshots')}",
    )


def run_ui_build(evidence_dir: Path) -> None:
    log_path = evidence_dir / "ui-build.log"
    started = time.time()
    # Windows npm is the npm.CMD launcher; CreateProcess needs its resolved executable path.
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    must(npm is not None, "找不到 npm/npm.cmd，不能构建真实 UI")
    proc = subprocess.run(
        [str(npm), "--prefix", "src/ui", "run", "build"],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    log_path.write_text(proc.stdout, encoding="utf-8")
    print(
        f"[gate] npm --prefix src/ui run build -> exit {proc.returncode} ({time.time() - started:.1f}s)"
    )
    must(proc.returncode == 0, f"UI 构建失败 exit={proc.returncode}；详见 {log_path}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="工单 #99 时间线与证据模块独立验收")
    parser.add_argument(
        "--skip-build", action="store_true", help="复用现有 dist，不重新构建 UI（默认会真实构建）"
    )
    args = parser.parse_args()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    evidence_dir = (CTX / f"verify-{stamp}").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=False)
    SHOTS.mkdir(parents=True, exist_ok=True)
    runs_dir = evidence_dir / "runs"
    meta: dict[str, str] = {
        "evidenceDir": str(evidence_dir),
        "screenshotsDir": str(SHOTS),
        "runsDir": str(runs_dir),
    }
    service_proc: subprocess.Popen[str] | None = None
    gateway: Gateway | None = None
    state: GatewayState | None = None
    thread: threading.Thread | None = None
    print(f"[ticket_99] worktree={WORKTREE}；证据目录={evidence_dir}；截图目录={SHOTS}")
    try:
        build_a(runs_dir)
        build_g(runs_dir)
        before_a = tree_hashes(runs_dir / A)
        before_g = tree_hashes(runs_dir / G)
        meta["fixtureFiles"] = str(len(before_a))
        if not args.skip_build:
            run_ui_build(evidence_dir)
        must((DIST / "index.html").is_file(), "UI 构建产物缺少 dist/index.html")
        service_proc, address = start_service(
            runs_dir, DIST, evidence_dir / "app-service.stderr.log"
        )
        upstream_origin = str(address["origin"])
        upstream_port = int(urllib.parse.urlsplit(upstream_origin).port or 0)
        gateway, state, thread = start_gateway(upstream_port, evidence_dir / "gateway-http.jsonl")
        port = int(gateway.server_address[1])
        origin = f"http://127.0.0.1:{port}"
        cookie_name, cookie_value = obtain_cookie(port, str(address["bootstrapUrl"]))
        meta.update(
            {
                "origin": origin,
                "upstreamOrigin": upstream_origin,
                "servicePid": str(service_proc.pid),
            }
        )
        print(
            f"[ticket_99] app-service pid={service_proc.pid} upstream={upstream_origin} gateway={origin}"
        )

        # Direct API negative gates with the real session cookie, independent of browser UI.
        cookie_header = {"Cookie": f"{cookie_name}={cookie_value}"}
        direct: dict[str, Any] = {}

        def denied(path: str, secret: str, name: str) -> None:
            res = http_get(port, path, cookie_header)
            direct[name] = {
                "status": res["status"],
                "ok": res["status"] in {403, 404} and secret.encode() not in res["body"],
            }

        denied(
            f"/api/runs/{A}/data/quarantine/T-1/bad-artifact.txt?view=preview",
            "QUARANTINE_CONTENT_MUST_NOT_BE_SERVED_99",
            "quarantine",
        )
        denied(
            f"/api/runs/{A}/data/private-secret.txt?view=preview",
            "RUN_ROOT_SECRET_99",
            "rootSecret",
        )
        denied(
            f"/api/runs/{A}/data/artifacts/%2e%2e/%2e%2e/OUTSIDE_SECRET_99.txt?view=preview",
            "OUTSIDE_SECRET_99",
            "traversal",
        )
        miss = http_get(port, f"/api/runs/{A}/data/artifacts/test.md?view=preview", cookie_header)
        direct["missing"] = {"status": miss["status"], "ok": miss["status"] == 404}

        result = run_browser(origin, cookie_name, cookie_value, evidence_dir, SHOTS, runs_dir)
        hits = list(state.hits) if state is not None else []
        verify(result, hits, runs_dir, before_a, before_g, direct)
        evidence_dir_plus = {**meta, "hits": len(hits), "checks": checks, "failures": failures}
        (evidence_dir / "summary.json").write_text(
            json.dumps(evidence_dir_plus, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if failures:
            for idx, message in enumerate(failures, 1):
                print(f"RED {idx}. {message}")
            print(
                f"FAIL #99 evidence verify: {len(failures)} failed / {checks} assertions; {len(hits)} HTTP observations; evidence={evidence_dir}"
            )
            return 1
        print(
            f"PASS #99 evidence verify: {checks} assertions; screenshots={len(result.get('screenshots', []))}; HTTP observations={len(hits)}; evidence={evidence_dir}"
        )
        print(
            "PASS scenarios: registration/URL, confirmed/unknown/edge counts, filters/restore, deep/external locate, all evidence categories, "
            "HTML safety, doc tri-state, truncation/binary/missing, real evaluation jump, pagination fault/retry/anchor, new-event non-steal, read-only zero writes."
        )
        return 0
    except Exception as error:
        details = {
            "checks": checks,
            "failures": failures + [f"HARNESS: {type(error).__name__}: {error}"],
            **meta,
        }
        try:
            (evidence_dir / "FAILURE.txt").write_text(traceback.format_exc(), encoding="utf-8")
            (evidence_dir / "summary.json").write_text(
                json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass
        print(
            f"FAIL #99 evidence verify after {checks} assertions: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        traceback.print_exc()
        print(f"[ticket_99] 保留证据目录: {evidence_dir}", file=sys.stderr)
        return 1
    finally:
        if gateway is not None:
            try:
                gateway.shutdown()
                gateway.server_close()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=2)
        if state is not None:
            try:
                state.log_file.close()
            except Exception:
                pass
        stop_process(service_proc)


if __name__ == "__main__":
    sys.exit(main())
