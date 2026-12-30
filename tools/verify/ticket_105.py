#!/usr/bin/env python3
"""Independent black-box acceptance verifier for ticket #105.

This script deliberately imports no implementation module.  It starts the real
app-service with a temporary application data directory, drives its HTTP API,
then drives the built UI in a real Chromium process over the Chrome DevTools
Protocol.  Synthetic run directories live under --evidence-dir, never in the
product repository's run area.

Run the complete independent acceptance:
    python tools/verify/ticket_105.py --evidence-dir .se/verify-105/acceptance
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WORKTREE = Path(__file__).resolve().parents[2]
UV4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)
CHECKS: list[dict[str, Any]] = []
REPORT: list[dict[str, Any]] = []


class VerifyFailure(AssertionError):
    pass


def note(name: str, **values: Any) -> None:
    item = {"scenario": name, **values}
    REPORT.append(item)
    print("VERIFY105 " + json.dumps(item, ensure_ascii=False), flush=True)


def check(condition: Any, label: str, detail: Any = "") -> None:
    item = {"ok": bool(condition), "label": label}
    if detail != "":
        item["detail"] = detail if isinstance(detail, str) else repr(detail)
    CHECKS.append(item)
    if not condition:
        raise VerifyFailure(label + (f": {detail}" if detail != "" else ""))


def dump(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline=""
    )


def write_json(path: Path, value: object) -> None:
    dump(path, value)


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8", newline="")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def new_key() -> str:
    return str(uuid.uuid4())


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def tree_state(root: Path, *, exclude: tuple[str, ...] = ()) -> dict[str, str]:
    rows: dict[str, str] = {}
    if not root.exists():
        return rows
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(rel == prefix or rel.startswith(prefix + "/") for prefix in exclude):
            continue
        rows[rel] = sha_bytes(path.read_bytes())
    return rows


def changed_paths(before: dict[str, str], after: dict[str, str]) -> dict[str, list[str]]:
    return {
        "added": sorted(k for k in after if k not in before),
        "removed": sorted(k for k in before if k not in after),
        "modified": sorted(k for k in before if k in after and before[k] != after[k]),
    }


# ---------------------------------------------------------------------------
# Real app-service process
# ---------------------------------------------------------------------------
SERVICE_JS = r"""
import { createAppService } from "./src/ui/server/app-service.ts";
const service = createAppService({
  appInfo: { name: "SE ticket105 independent verifier", version: "0.0.0", platform: process.platform },
  runsDir: process.env.T105_RUNS_DIR,
  assetsDir: process.env.T105_ASSETS_DIR,
  userDataDir: process.env.T105_USER_DATA_DIR,
  secureCookies: false,
});
const address = await service.start();
process.stdout.write("TICKET105_SERVICE=" + JSON.stringify(address) + "\n");
const stop = async () => { try { await service.close(); } finally { process.exit(0); } };
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
"""


class AppService:
    def __init__(
        self, worktree: Path, runs: Path, assets: Path, user_data: Path, evidence: Path, label: str
    ):
        self.worktree = worktree
        self.runs = runs
        self.assets = assets
        self.user_data = user_data
        self.evidence = evidence
        self.label = label
        self.proc: subprocess.Popen[str] | None = None
        self.address: dict[str, Any] | None = None
        self.origin = ""
        self.port = 0
        self.cookie_name = ""
        self.cookie_value = ""
        self.request_log: list[dict[str, Any]] = []

    def start(self) -> None:
        node = shutil.which("node")
        if not node:
            raise RuntimeError("node is not on PATH")
        log_path = self.evidence / f"app-service-{self.label}.stderr.log"
        env = os.environ.copy()
        env.update(
            {
                "T105_RUNS_DIR": str(self.runs),
                "T105_ASSETS_DIR": str(self.assets),
                "T105_USER_DATA_DIR": str(self.user_data),
            }
        )
        with log_path.open("wb") as log:
            self.proc = subprocess.Popen(
                [node, "--input-type=module", "-e", SERVICE_JS],
                cwd=str(self.worktree),
                env=env,
                stdout=subprocess.PIPE,
                stderr=log,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            assert self.proc.stdout is not None
            line = self.proc.stdout.readline()
        if not line.startswith("TICKET105_SERVICE="):
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise RuntimeError(f"app-service failed to start: {line!r}\n{tail}")
        self.address = json.loads(line[len("TICKET105_SERVICE=") :])
        self.origin = str(self.address["origin"])
        self.port = int(self.address["port"])
        self.bootstrap()

    def bootstrap(self) -> None:
        assert self.address is not None
        parsed = urllib.parse.urlsplit(str(self.address["bootstrapUrl"]))
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        result = self.raw("GET", path, add_cookie=False, add_origin=False)
        cookie_headers = [v for k, v in result["headers"] if k.lower() == "set-cookie"]
        check(
            result["status"] == 303 and cookie_headers,
            f"{self.label}: bootstrap ticket issues a redirect and local session cookie",
            result["status"],
        )
        raw_cookie = cookie_headers[0].split(";", 1)[0]
        self.cookie_name, self.cookie_value = raw_cookie.split("=", 1)

    def stop(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.proc.stdout.close()
        self.proc = None

    def raw(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        add_cookie: bool = True,
        add_origin: bool = False,
        content_type: bool = False,
        origin: str | None = None,
    ) -> dict[str, Any]:
        sent: dict[str, str] = {}
        if headers:
            sent.update(headers)
        if add_cookie:
            sent["Cookie"] = f"{self.cookie_name}={self.cookie_value}"
        if add_origin:
            sent["Origin"] = self.origin if origin is None else origin
        if content_type:
            sent["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(method, path, body=body, headers=sent)
            response = conn.getresponse()
            data = response.read()
            return {
                "status": response.status,
                "headers": response.getheaders(),
                "body": data,
                "text": data.decode("utf-8", errors="replace"),
            }
        finally:
            conn.close()

    def api(
        self,
        method: str,
        path: str,
        payload: Any = ...,
        *,
        key: str | None = None,
        action_key: str | None = None,
        add_cookie: bool = True,
        add_origin: bool = True,
        origin: str | None = None,
        content_type: bool | None = None,
        extra_headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> dict[str, Any]:
        body = raw_body
        if payload is not ... and raw_body is None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers: dict[str, str] = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if content_type is False:
            headers.pop("Content-Type", None)
        if content_type is True:
            headers["Content-Type"] = "application/json"
        if action_key is None and key is not None:
            action_key = key
        if action_key is not None:
            headers["Idempotency-Key"] = action_key
        if extra_headers:
            headers.update(extra_headers)
        result = self.raw(
            method,
            path,
            body=body,
            headers=headers,
            add_cookie=add_cookie,
            add_origin=add_origin,
            origin=origin,
        )
        parsed: Any = None
        try:
            parsed = json.loads(result["text"])
        except Exception:
            parsed = None
        result["json"] = parsed
        # Never write live cookies or supplied authorization headers into evidence.
        safe_path = path.split("?", 1)[0]
        self.request_log.append(
            {
                "method": method,
                "path": safe_path,
                "status": result["status"],
                "json": parsed if parsed is not None else result["text"][:500],
            }
        )
        return result

    def receipt_ledger(self, run_id: str) -> dict[str, Any]:
        response = self.api("GET", f"/api/runs/{run_id}/receipts")
        check(
            response["status"] == 200
            and isinstance(response["json"], dict)
            and response["json"].get("ok") is True,
            f"local receipt ledger GET succeeds for {run_id}",
            response,
        )
        data = response["json"]["data"]
        check(data.get("runId") == run_id, f"receipt ledger is scoped to {run_id}", data)
        return data


def control_headers(key: str | None) -> dict[str, str]:
    return {} if key is None else {"Idempotency-Key": key}


def command_for(kind: str) -> dict[str, Any]:
    if kind == "pause":
        return {"type": "pause", "kill_running": False}
    if kind == "pause_kill":
        return {"type": "pause", "kill_running": True}
    if kind == "resume":
        return {"type": "resume"}
    if kind == "rerun":
        return {"type": "rerun-ticket", "task_id": "T-105"}
    if kind == "adjudicate":
        return {
            "type": "adjudicate",
            "task_id": "T-105",
            "decision": "reject",
            "reason": "证据尚未满足验收条件",
        }
    if kind == "evaluation":
        return {
            "type": "evaluation-decision",
            "evaluation_id": "eval-1050",
            "decision": "request_revision",
            "reason": "请补齐正式记录的关联证据",
            "required_changes": ["补齐黑盒验收证据", "保留旧评审记录"],
        }
    raise ValueError(kind)


def base_state(
    run_id: str,
    status: str,
    *,
    tasks: list[dict[str, Any]] | None = None,
    tickets: list[dict[str, Any]] | None = None,
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "run_id": run_id,
        "seq": 7,
        "status": status,
        "project_path": "C:/synthetic/ticket-105",
        "created_at": "2026-12-23T01:00:00.000Z",
        "updated_at": "2026-12-23T04:00:00.000Z",
        "tasks": tasks or [],
        "tickets": tickets or [],
        "running": [],
        "queue": [],
        "quarantine": [],
    }
    if evaluation is not None:
        state["evaluation"] = evaluation
    return state


def new_run(
    runs: Path,
    run_id: str,
    state: dict[str, Any],
    *,
    sealed_at: str | None = None,
    manifest_extra: dict[str, Any] | None = None,
) -> Path:
    run = runs / run_id
    manifest: dict[str, Any] = {
        "idea": f"独立验收合成夹具 {run_id}",
        "created_at": "2026-12-23T01:00:00.000Z",
        "project_path": "C:/synthetic/ticket-105",
    }
    if sealed_at is not None:
        manifest["sealed_at"] = sealed_at
    if manifest_extra:
        manifest.update(manifest_extra)
    write_json(run / "manifest.json", manifest)
    write_json(run / "state.json", state)
    write_json(
        run / "graph.json",
        {"workflow": {"version": 1, "nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    write_json(run / "layout.json", {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}})
    write_text(
        run / "events.jsonl",
        json.dumps(
            {
                "seq": 1,
                "event": "run_started",
                "run_id": run_id,
                "ts": "2026-12-23T01:00:01.000Z",
            },
            ensure_ascii=False,
        )
        + "\n",
    )
    return run


# ---------------------------------------------------------------------------
# HTTP / persistence / control boundary checks
# ---------------------------------------------------------------------------
def http_checks(service: AppService, runs: Path, user_data: Path, evidence: Path) -> dict[str, Any]:
    scenarios: dict[str, Any] = {}
    store_dir = user_data / "local-receipts"

    # Unauthorised reads/clears never disclose or erase local receipts.
    seeded = service.api(
        "POST", "/api/runs/run-105-api/control", command_for("resume"), key=new_key()
    )
    check(
        seeded["status"] == 202 and seeded["json"] and seeded["json"].get("ok") is True,
        "HTTP: first valid control command is queued with 202",
        seeded,
    )
    ledger = service.receipt_ledger("run-105-api")
    check(
        len(ledger["receipts"]) >= 1, "HTTP: a 202 attempt is persisted application-locally", ledger
    )
    for method, path, payload in [
        ("GET", "/api/runs/run-105-api/receipts", ...),
        ("DELETE", "/api/runs/run-105-api/receipts", ...),
        ("POST", "/api/runs/run-105-api/receipts", {"outcome": "network_failure"}),
    ]:
        response = service.api(method, path, payload, add_cookie=False)
        check(
            response["status"] == 401 and response["json"]["error"]["code"] == "UNAUTHENTICATED",
            f"HTTP: unauthenticated {method} receipts is refused",
            response,
        )
    check(
        len(service.receipt_ledger("run-105-api")["receipts"]) == len(ledger["receipts"]),
        "HTTP: unauthorised calls neither append nor clear receipts",
    )

    # Rich command projection, local-only storage, and secret exclusion.
    cases = [
        ("pause", "pause", None, None, None, None),
        ("pause_kill", "pause", None, None, None, None),
        ("resume", "resume", None, None, None, None),
        ("rerun", "rerun-ticket", "T-105", None, None, None),
        ("adjudicate", "adjudicate", "T-105", None, "reject", None),
        (
            "evaluation",
            "evaluation-decision",
            None,
            "eval-1050",
            "request_revision",
            ["补齐黑盒验收证据", "保留旧评审记录"],
        ),
    ]
    secret_header = "Bearer T105_SECRET_HEADER_NEVER_PERSIST_9c1e"
    secret_cookie = f"T105_SECRET_COOKIE_NEVER_PERSIST_{service.cookie_value[:18]}"
    first_key = ""
    for index, (kind, expected_type, task_id, eval_id, decision, changes) in enumerate(cases):
        key = new_key()
        if index == 0:
            first_key = key
        command = command_for(kind)
        command.update({"extra_secret": f"T105_SECRET_EXTRA_{index}"})
        response = service.api(
            "POST",
            "/api/runs/run-105-api/control",
            command,
            key=key,
            extra_headers={"Authorization": secret_header, "X-T105-Secret": secret_cookie},
        )
        check(
            response["status"] == 202
            and response["json"].get("ok") is True
            and response["json"].get("file") == f"{key}.json",
            f"HTTP: {kind} command accepted and queued under its idempotency key",
            response,
        )
        queued_file = runs / "run-105-api" / "control" / f"{key}.json"
        check(queued_file.is_file(), f"HTTP: {kind} command file exists in the run control queue")
        ledger = service.receipt_ledger("run-105-api")
        item = ledger["receipts"][-1]
        check(
            ledger.get("source") == "local_non_authoritative" and ledger.get("readable") is True,
            f"HTTP: receipt ledger labels {kind} as local non-authoritative evidence",
            ledger.get("source"),
        )
        check(
            item["outcome"] == "submitted"
            and item["httpStatus"] == 202
            and item["actionKey"] == key,
            f"HTTP: {kind} receipt records submitted/202 and exact action key",
            item,
        )
        action = item["action"]
        check(
            action["type"] == expected_type
            and action["taskId"] == task_id
            and action["evaluationId"] == eval_id
            and action["decision"] == decision,
            f"HTTP: {kind} command summary is projected without inventing fields",
            action,
        )
        if kind == "pause_kill":
            check(
                action.get("killRunning") is True,
                "HTTP: pause receipt preserves kill_running=true",
                action,
            )
        if kind == "evaluation":
            check(
                action.get("requiredChanges") == changes,
                "HTTP: evaluation receipt preserves bounded required_changes",
                action,
            )
        if kind == "adjudicate":
            check(
                action.get("reason") == command["reason"],
                "HTTP: adjudication receipt preserves its reason",
                action,
            )

    local_file = store_dir / "run-105-api.json"
    check(
        local_file.is_file(), "HTTP: receipts are stored under the supplied application userDataDir"
    )
    raw_local = local_file.read_text(encoding="utf-8")
    check(
        "T105_SECRET_HEADER" not in raw_local
        and "T105_SECRET_COOKIE" not in raw_local
        and "T105_SECRET_EXTRA" not in raw_local
        and service.cookie_value not in raw_local,
        "HTTP: local persistence excludes session, authorization header and arbitrary raw body secrets",
    )
    stored_ledger = json.loads(raw_local)
    for row in stored_ledger["receipts"]:
        check(
            set(row.keys())
            <= {
                "id",
                "runId",
                "actionKey",
                "action",
                "outcome",
                "httpStatus",
                "code",
                "message",
                "recordedAt",
            },
            "HTTP: persisted receipt contains only the closed receipt schema",
            row.keys(),
        )
    run_files = tree_state(runs / "run-105-api", exclude=("control",))
    check(
        not any("receipt" in name.lower() for name in run_files),
        "HTTP: no receipt artifact is written inside the run directory",
        list(run_files),
    )

    # 202, then the orchestrator moves the file to control/done; retry is 200,
    # while an unprocessed pending key is a local 409 duplicate.
    done_dir = runs / "run-105-api" / "control" / "done"
    done_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(
        str(runs / "run-105-api" / "control" / f"{first_key}.json"),
        str(done_dir / f"{first_key}.json"),
    )
    processed = service.api(
        "POST", "/api/runs/run-105-api/control", command_for("resume"), key=first_key
    )
    check(
        processed["status"] == 200
        and processed["json"].get("ok") is True
        and processed["json"].get("status") == "already_processed",
        "HTTP: retry after orchestrator consumed the key returns 200 already_processed",
        processed,
    )
    item = service.receipt_ledger("run-105-api")["receipts"][-1]
    check(
        item["outcome"] == "processed"
        and item["httpStatus"] == 200
        and item["actionKey"] == first_key,
        "HTTP: processed retry is recorded distinctly from submitted",
        item,
    )

    duplicate_key = new_key()
    first_pending = service.api(
        "POST", "/api/runs/run-105-api/control", command_for("pause"), key=duplicate_key
    )
    check(
        first_pending["status"] == 202,
        "HTTP: duplicate scenario first queues a pending key",
        first_pending,
    )
    duplicate = service.api(
        "POST", "/api/runs/run-105-api/control", command_for("pause"), key=duplicate_key
    )
    check(
        duplicate["status"] == 409
        and duplicate["json"]["ok"] is False
        and duplicate["json"]["error"]["code"] == "DUPLICATE_PENDING",
        "HTTP: same pending key returns 409 DUPLICATE_PENDING",
        duplicate,
    )
    item = service.receipt_ledger("run-105-api")["receipts"][-1]
    check(
        item["outcome"] == "duplicate_pending"
        and item["httpStatus"] == 409
        and item["code"] == "DUPLICATE_PENDING"
        and item["actionKey"] == duplicate_key,
        "HTTP: pending duplicate is recorded as duplicate_pending, not processed",
        item,
    )
    check(
        json.loads(
            (runs / "run-105-api" / "control" / f"{duplicate_key}.json").read_text(encoding="utf-8")
        )
        == command_for("pause"),
        "HTTP: duplicate attempt leaves original queued command bytes/semantics intact",
    )

    # Service rejection (400) with valid JSON/Origin/session. Invalid transport
    # requests rejected before store.recordControl cannot create a receipt.
    before_bad = len(service.receipt_ledger("run-105-api")["receipts"])
    missing_key = service.api(
        "POST", "/api/runs/run-105-api/control", command_for("pause"), key=None
    )
    check(
        missing_key["status"] == 400
        and missing_key["json"]["error"]["code"] == "INVALID_IDEMPOTENCY_KEY",
        "HTTP: missing idempotency key is a service 400",
        missing_key,
    )
    ledger = service.receipt_ledger("run-105-api")
    check(
        len(ledger["receipts"]) == before_bad + 1
        and ledger["receipts"][-1]["outcome"] == "rejected_by_service"
        and ledger["receipts"][-1]["httpStatus"] == 400
        and ledger["receipts"][-1]["actionKey"] is None,
        "HTTP: service 400 is stored as rejected_by_service and does not invent a key",
        ledger["receipts"][-1],
    )
    invalid_key = new_key()
    invalid = service.api(
        "POST", "/api/runs/run-105-api/control", {"type": "bogus"}, key=invalid_key
    )
    check(
        invalid["status"] == 400 and invalid["json"]["ok"] is False,
        "HTTP: semantically unknown command shape is rejected with 400",
        invalid,
    )
    item = service.receipt_ledger("run-105-api")["receipts"][-1]
    check(
        item["outcome"] == "rejected_by_service"
        and item["httpStatus"] == 400
        and item["actionKey"] == invalid_key
        and item["action"]["type"] == "unknown",
        "HTTP: malformed command rejection records bounded unknown action and service code",
        item,
    )
    check(
        not (runs / "run-105-api" / "control" / f"{invalid_key}.json").exists(),
        "HTTP: rejected malformed command does not enter control queue",
    )

    wrong_origin = service.api(
        "POST",
        "/api/runs/run-105-api/control",
        command_for("pause"),
        key=new_key(),
        origin="http://127.0.0.1:1",
    )
    check(
        wrong_origin["status"] == 403 and wrong_origin["json"]["error"]["code"] == "FORBIDDEN",
        "HTTP: cross-origin control write is rejected 403 before queue access",
        wrong_origin,
    )
    wrong_delete = service.api(
        "DELETE", "/api/runs/run-105-api/receipts", origin="http://127.0.0.1:1"
    )
    check(
        wrong_delete["status"] == 403,
        "HTTP: cross-origin local clear is rejected 403",
        wrong_delete,
    )
    check(
        service.receipt_ledger("run-105-api")["receipts"][-1]["actionKey"] == invalid_key,
        "HTTP: rejected cross-origin attempts do not trash or append receipts",
    )
    boundary(scenarios, service, runs)

    # Sealed run: every command is refused, including valid resume/pause and a
    # retry, while the local receipt itself is still available.
    sealed_run = runs / "run-105-sealed"
    sealed_before = tree_state(sealed_run)
    for index in range(2):
        key = new_key()
        sealed = service.api(
            "POST", "/api/runs/run-105-sealed/control", command_for("pause"), key=key
        )
        check(
            sealed["status"] == 409 and sealed["json"]["error"]["code"] == "RUN_SEALED",
            f"HTTP: sealed control attempt {index + 1} returns 409 RUN_SEALED",
            sealed,
        )
        item = service.receipt_ledger("run-105-sealed")["receipts"][-1]
        check(
            item["outcome"] == "sealed" and item["httpStatus"] == 409 and item["actionKey"] == key,
            "HTTP: sealed refusal is recorded as sealed/409",
            item,
        )
    check(
        tree_state(sealed_run) == sealed_before,
        "HTTP: refused sealed writes leave every run file unchanged",
    )
    check(
        not (sealed_run / "control").exists(),
        "HTTP: sealed refusal creates no control directory or command",
    )

    # A real service failure (500: manifest unreadable) is recorded as failed,
    # not submitted, and creates no command.
    fault_run = runs / "run-105-fault"
    fault_key = new_key()
    (fault_run / "manifest.json").write_text("{broken manifest", encoding="utf-8")
    fault_before = tree_state(fault_run)
    fault = service.api(
        "POST", "/api/runs/run-105-fault/control", command_for("pause"), key=fault_key
    )
    scenarios["fault_response"] = {"status": fault["status"], "json": fault["json"]}
    check(
        fault["status"] == 500
        and fault["json"]
        and fault["json"].get("ok") is False
        and fault["json"]["error"]["code"] == "MANIFEST_UNREADABLE",
        "HTTP: real service failure returns a 5xx envelope",
        fault,
    )
    item = service.receipt_ledger("run-105-fault")["receipts"][-1]
    check(
        item["outcome"] == "failed"
        and item["httpStatus"] == fault["status"]
        and item["actionKey"] == fault_key
        and isinstance(item["code"], str)
        and item["code"],
        "HTTP: 5xx submission failure is stored as failed with HTTP status and service code",
        item,
    )
    fault_after = tree_state(fault_run)
    unexpected = {k: v for k, v in changed_paths(fault_before, fault_after).items() if v}
    check(
        not unexpected and not (fault_run / "control").exists(),
        "HTTP: forced service failure creates no partial command or evidence file",
        unexpected,
    )

    # Browser-observed network failure endpoint accepts only its closed shape.
    net_key = new_key()
    net_action = {"type": "resume"}
    net = service.api(
        "POST",
        "/api/runs/run-105-network/receipts",
        {
            "outcome": "network_failure",
            "code": "NETWORK_ERROR",
            "actionKey": net_key,
            "action": net_action,
        },
    )
    check(
        net["status"] == 201
        and net["json"]["ok"] is True
        and net["json"]["data"]["outcome"] == "network_failure"
        and net["json"]["data"]["httpStatus"] is None,
        "HTTP: browser-observed network failure is accepted for local persistence",
        net,
    )
    invalid_net = service.api(
        "POST",
        "/api/runs/run-105-network/receipts",
        {"outcome": "submitted", "httpStatus": 202},
        key=new_key(),
    )
    check(
        invalid_net["status"] == 400,
        "HTTP: local network-failure endpoint cannot fabricate submitted/processed outcomes",
        invalid_net,
    )
    for bad_path in ["/api/runs/..%2Fescape/receipts", "/api/runs/bad%2Fid/receipts"]:
        bad = service.api("GET", bad_path)
        check(
            bad["status"] in (400, 403, 404),
            f"HTTP: invalid run id in {bad_path} cannot select another local store",
            bad,
        )
    for bad_method in ["PUT", "PATCH"]:
        bad = service.api(bad_method, "/api/runs/run-105-api/receipts", {})
        check(
            bad["status"] in (400, 404, 405),
            f"HTTP: unsupported {bad_method} on local receipts is refused",
            bad,
        )

    # Clear one run only; other local ledgers and both runs' formal files stay.
    other_before = (
        (store_dir / "run-105-other.json").read_bytes()
        if (store_dir / "run-105-other.json").exists()
        else b""
    )
    other_seed = service.api(
        "POST", "/api/runs/run-105-other/control", command_for("resume"), key=new_key()
    )
    check(
        other_seed["status"] == 202,
        "HTTP: a second run has its own queued command and receipts",
        other_seed,
    )
    other_before = (store_dir / "run-105-other.json").read_bytes()
    run_a_before = tree_state(runs / "run-105-api")
    run_b_before = tree_state(runs / "run-105-other")
    count_a = len(service.receipt_ledger("run-105-api")["receipts"])
    cleared = service.api("DELETE", "/api/runs/run-105-api/receipts")
    check(
        cleared["status"] == 200
        and cleared["json"]["ok"] is True
        and cleared["json"]["data"]["cleared"] >= count_a,
        "HTTP: explicit local clear removes the selected run's receipts",
        cleared,
    )
    check(
        service.receipt_ledger("run-105-api")["receipts"] == [],
        "HTTP: cleared run's local ledger is empty",
    )
    check(
        (store_dir / "run-105-other.json").read_bytes() == other_before,
        "HTTP: clearing one run leaves another run's local receipt bytes untouched",
    )
    check(
        tree_state(runs / "run-105-api") == run_a_before
        and tree_state(runs / "run-105-other") == run_b_before,
        "HTTP: clearing local receipts leaves formal run files, queued command and other run untouched",
    )

    # Damage is local: read reports it without changing bytes, fresh queued
    # commands still work, and no silent overwrite destroys the damaged file.
    damaged = service.api(
        "POST", "/api/runs/run-105-other/control", command_for("pause"), key=new_key()
    )
    check(
        damaged["status"] == 202,
        "HTTP: command still queues for run with later damaged local store",
        damaged,
    )
    damaged_file = store_dir / "run-105-other.json"
    damaged_bytes = b'{"runId":"run-105-other","source":"broken"\n'
    damaged_file.write_bytes(damaged_bytes)
    other_files_before = tree_state(runs / "run-105-other", exclude=("control",))
    bad_ledger = service.receipt_ledger("run-105-other")
    check(
        bad_ledger["readable"] is False
        and bad_ledger["receipts"] == []
        and isinstance(bad_ledger.get("message"), str)
        and bad_ledger["message"] != "",
        "HTTP: malformed local ledger reports unreadable and empty rather than throwing",
        bad_ledger,
    )
    check(
        damaged_file.read_bytes() == damaged_bytes,
        "HTTP: reading damaged receipts preserves corrupt bytes",
    )
    still_queues = service.api(
        "POST", "/api/runs/run-105-other/control", command_for("pause"), key=new_key()
    )
    check(
        still_queues["status"] == 202,
        "HTTP: damaged local receipts do not block new control queueing",
        still_queues,
    )
    check(
        damaged_file.read_bytes() == damaged_bytes,
        "HTTP: new attempts do not silently overwrite a damaged local ledger",
    )
    check(
        tree_state(runs / "run-105-other", exclude=("control",)) == other_files_before,
        "HTTP: damaged app-local store has no effect on formal run files",
    )
    z = service.api("DELETE", "/api/runs/run-105-other/receipts")
    check(
        z["status"] == 200
        and z["json"]["data"]["cleared"] == 0
        and "损坏" in z["json"]["data"]["message"],
        "HTTP: explicit clear is the only operation that removes a damaged local ledger",
        z,
    )
    check(
        not damaged_file.exists() and service.receipt_ledger("run-105-other")["receipts"] == [],
        "HTTP: damaged ledger clears to an empty readable state",
    )

    # Missing run directory is handled as empty local receipts, not recreated.
    missing = service.receipt_ledger("run-105-absent")
    check(
        missing["receipts"] == [] and missing["readable"] is True,
        "HTTP: missing run with no receipts returns empty ledger",
    )
    check(
        not (runs / "run-105-absent").exists(),
        "HTTP: reading receipts never recreates a missing run directory",
    )

    # Concurrent submissions: the local ledger is an append-only serialization
    # point.  Distinct pending keys all survive; racing copies of one key have
    # exactly one queue winner and every loser is recorded as duplicate_pending.
    race_key = new_key()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        replies = list(
            pool.map(
                lambda _: service.api(
                    "POST",
                    "/api/runs/run-105-concurrent/control",
                    command_for("pause"),
                    key=race_key,
                ),
                range(8),
            )
        )
    statuses = sorted(reply["status"] for reply in replies)
    check(
        statuses == [202, 409, 409, 409, 409, 409, 409, 409],
        "HTTP: eight racing submissions of one key produce one 202 and seven 409s",
        statuses,
    )
    race_ledger = service.receipt_ledger("run-105-concurrent")
    race_outcomes = sorted(item["outcome"] for item in race_ledger["receipts"])
    check(
        race_outcomes == ["duplicate_pending"] * 7 + ["submitted"],
        "HTTP: every racing submission is represented in the serialized local ledger",
        race_outcomes,
    )
    check(
        len(list((runs / "run-105-concurrent" / "control").glob(f"{race_key}.json"))) == 1,
        "HTTP: racing same-key submissions leave exactly one queued command",
    )
    distinct = [new_key() for _ in range(9)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
        replies = list(
            pool.map(
                lambda key: service.api(
                    "POST", "/api/runs/run-105-concurrent/control", command_for("resume"), key=key
                ),
                distinct,
            )
        )
    check(
        all(reply["status"] == 202 for reply in replies),
        "HTTP: nine concurrent distinct commands are all accepted",
        [r["status"] for r in replies],
    )
    final_race = service.receipt_ledger("run-105-concurrent")
    check(
        len(final_race["receipts"]) == 17
        and {item["actionKey"] for item in final_race["receipts"][-9:]} == set(distinct),
        "HTTP: concurrent distinct appends are not lost",
        [i["actionKey"] for i in final_race["receipts"]],
    )
    check(
        all(
            (runs / "run-105-concurrent" / "control" / f"{key}.json").is_file() for key in distinct
        ),
        "HTTP: every accepted concurrent command has its own queued file",
    )

    dump(evidence / "http-log.json", {"requests": service.request_log, "scenarios": scenarios})
    return scenarios


def boundary(scenarios: dict[str, Any], service: AppService, runs: Path) -> None:
    """Black-box service protections that must hold even when UI controls are bypassed."""
    run = runs / "run-105-boundary"
    original = tree_state(run)
    valid_layout = {
        "viewport": {"x": 120, "y": -40, "zoom": 1.25},
        "nodes": {"ghost-not-in-graph": {"x": 9, "y": 8}},
    }
    accepted = service.api("PUT", "/api/runs/run-105-boundary/layout", valid_layout)
    check(
        accepted["status"] == 204,
        "boundary: valid layout PUT on an open run succeeds with 204",
        accepted,
    )
    written = read_json(run / "layout.json")
    check(
        written == {"viewport": valid_layout["viewport"], "nodes": {}},
        "boundary: server-validated layout preserves viewport and discards unknown graph nodes",
        written,
    )
    changed = changed_paths(original, tree_state(run))
    check(
        changed == {"added": [], "removed": [], "modified": ["layout.json"]},
        "boundary: layout write changes only layout.json and leaves evidence/state/graph untouched",
        changed,
    )

    after_layout = tree_state(run)
    unauthenticated = service.api(
        "PUT", "/api/runs/run-105-boundary/layout", valid_layout, add_cookie=False
    )
    check(
        unauthenticated["status"] == 401,
        "boundary: unauthenticated layout PUT is refused",
        unauthenticated,
    )
    wrong_origin = service.api(
        "PUT", "/api/runs/run-105-boundary/layout", valid_layout, origin="http://127.0.0.1:1"
    )
    check(
        wrong_origin["status"] == 403, "boundary: cross-origin layout PUT is refused", wrong_origin
    )
    plain = service.api(
        "PUT",
        "/api/runs/run-105-boundary/layout",
        valid_layout,
        extra_headers={"Content-Type": "text/plain"},
    )
    check(plain["status"] == 415, "boundary: non-JSON layout write is refused with 415", plain)
    bad_json = service.api("PUT", "/api/runs/run-105-boundary/layout", ..., raw_body=b"{not-json")
    check(
        bad_json["status"] == 400, "boundary: malformed layout JSON is refused with 400", bad_json
    )
    invalid = service.api(
        "PUT",
        "/api/runs/run-105-boundary/layout",
        {"viewport": {"x": 0, "y": 0, "zoom": 99}, "nodes": {}},
    )
    check(invalid["status"] == 400, "boundary: invalid layout payload is refused with 400", invalid)
    extra = service.api("PUT", "/api/runs/run-105-boundary/layout", {**valid_layout, "force": True})
    check(
        extra["status"] == 400, "boundary: unknown top-level layout write fields are refused", extra
    )
    wrong_method = service.api("POST", "/api/runs/run-105-boundary/layout", valid_layout)
    check(
        wrong_method["status"] in (404, 405),
        "boundary: non-PUT layout write method is refused",
        wrong_method,
    )
    state_write = service.api(
        "PUT",
        "/api/runs/run-105-boundary/state",
        {
            "run_id": "run-105-boundary",
            "status": "completed",
        },
    )
    check(
        state_write["status"] in (403, 404, 405),
        "boundary: no API write channel exists for immutable state.json",
        state_write,
    )
    manifest_write = service.api("POST", "/api/runs/run-105-boundary/manifest", {"sealed_at": None})
    check(
        manifest_write["status"] in (403, 404, 405),
        "boundary: no API write channel exists for manifest/formal evidence",
        manifest_write,
    )
    check(
        tree_state(run) == after_layout,
        "boundary: every refused layout/formal write leaves all run bytes unchanged",
    )

    sealed_before = tree_state(runs / "run-105-sealed")
    sealed_layout = service.api("PUT", "/api/runs/run-105-sealed/layout", valid_layout)
    check(
        sealed_layout["status"] == 409 and sealed_layout["json"]["error"]["code"] == "RUN_SEALED",
        "boundary: sealed run layout PUT is refused by the service with RUN_SEALED",
        sealed_layout,
    )
    sealed_post = service.api("POST", "/api/runs/run-105-sealed/layout", valid_layout)
    check(
        sealed_post["status"] == 409 and sealed_post["json"]["error"]["code"] == "RUN_SEALED",
        "boundary: sealed run rejects layout POST before method handling",
        sealed_post,
    )
    check(
        tree_state(runs / "run-105-sealed") == sealed_before,
        "boundary: sealed layout attempts leave sealed run byte-identical",
    )

    # Whitelist traversal and non-published adjacent files never leak content.
    sentinel = "T105_SECRET_FORMAL_SENTINEL"
    (run / "secret.txt").write_text(sentinel, encoding="utf-8")
    done_dir = run / "control" / "done"
    done_dir.mkdir(parents=True, exist_ok=True)
    (done_dir / f"{new_key()}.json").write_text(
        json.dumps({"sentinel": sentinel}), encoding="utf-8"
    )
    (run / "state.json").write_text(
        (run / "state.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    rejected = run / "control" / "rejected"
    rejected.mkdir(parents=True, exist_ok=True)
    (rejected / "not-a-uuid.json").write_text(sentinel, encoding="utf-8")
    for label, path, allowed in [
        ("raw dot-dot", "/api/runs/run-105-boundary/data/../secret.txt", (400, 403, 404)),
        (
            "encoded slash traversal",
            "/api/runs/run-105-boundary/data/%2e%2e%2fsecret.txt",
            (400, 403, 404),
        ),
        (
            "encoded backslash traversal",
            "/api/runs/run-105-boundary/data/..%5csecret.txt",
            (400, 403, 404),
        ),
        ("control done", "/api/runs/run-105-boundary/data/control/done/x.json", (400, 403, 404)),
        ("control root", "/api/runs/run-105-boundary/data/control/", (400, 403, 404)),
        (
            "non-uuid rejected",
            "/api/runs/run-105-boundary/data/control/rejected/not-a-uuid.json",
            (400, 403, 404),
        ),
        (
            "unpublished adjacent file",
            "/api/runs/run-105-boundary/data/secret.txt",
            (400, 403, 404),
        ),
        (
            "encoded dot-dot direct",
            "/api/runs/run-105-boundary/data/%2e%2e/secret.txt",
            (400, 403, 404),
        ),
    ]:
        response = service.raw("GET", path)
        check(
            response["status"] in allowed
            and sentinel not in response["text"]
            and b"sentinel" not in response["body"],
            f"boundary: whitelist refuses {label} without disclosure",
            response["status"],
        )
    # A published rejected command remains readable under the single-file rule.
    public_id = new_key()
    public_body = {"ok": True, "type": "pause", "kill_running": False}
    public_reason = {"code": "STALE_STATE", "message": "状态已变化"}
    (rejected / f"{public_id}.json").write_text(json.dumps(public_body), encoding="utf-8")
    (rejected / f"{public_id}.reason.json").write_text(json.dumps(public_reason), encoding="utf-8")
    for suffix, expected in [(".json", public_body), (".reason.json", public_reason)]:
        response = service.api(
            "GET", f"/api/runs/run-105-boundary/data/control/rejected/{public_id}{suffix}"
        )
        check(
            response["status"] == 200 and response["json"] and response["json"]["ok"] is True,
            f"boundary: published rejected command{suffix} remains readable",
            response["status"],
        )
    # Restore the snapshot used by later global-cap counting: only the original
    # run files remain, and the extra control test directory is harmless.
    (run / "secret.txt").unlink()
    shutil.rmtree(run / "control")
    scenarios["boundary"] = {
        "layoutOnlyChanged": True,
        "sealedLayoutStatus": sealed_layout["status"],
        "stateWriteStatus": state_write["status"],
    }


def restart_checks(
    old_cookie: tuple[str, str],
    runs: Path,
    user_data: Path,
    evidence: Path,
    expected_sealed: list[dict[str, Any]],
) -> dict[str, Any]:
    """Service restart with the same application userDataDir, fresh in-memory auth."""
    service = AppService(
        WORKTREE, runs, WORKTREE / "src" / "ui" / "dist", user_data, evidence, "restarted"
    )
    # The actual assets path is the freshly staged build; caller replaces it.
    service.assets = Path((evidence / "ui-assets-path.txt").read_text(encoding="utf-8").strip())
    try:
        service.start()
        old_name, old_value = old_cookie
        rejected = service.raw(
            "GET",
            "/api/runs/run-105-sealed/receipts",
            headers={"Cookie": f"{old_name}={old_value}"},
            add_cookie=False,
        )
        check(
            rejected["status"] == 401,
            "restart: a pre-restart session cannot read local receipts",
            rejected["status"],
        )
        sealed = service.receipt_ledger("run-105-sealed")
        check(
            len(expected_sealed) >= 2
            and len(sealed["receipts"]) == len(expected_sealed)
            and [r["id"] for r in sealed["receipts"]] == [r["id"] for r in expected_sealed]
            and [r["outcome"] for r in sealed["receipts"]] == ["sealed"] * len(expected_sealed),
            "restart: sealed-run local receipts survive with identities and outcomes",
            sealed["receipts"],
        )
        network = service.receipt_ledger("run-105-network")
        check(
            len(network["receipts"]) == 1
            and network["receipts"][0]["outcome"] == "network_failure"
            and network["receipts"][0]["httpStatus"] is None,
            "restart: browser network-failure receipt survives with unknown HTTP status",
            network["receipts"],
        )
        fault = service.receipt_ledger("run-105-fault")
        check(
            len(fault["receipts"]) == 1 and fault["receipts"][0]["outcome"] == "failed",
            "restart: 500-failure receipt survives",
            fault["receipts"],
        )
        check(
            service.receipt_ledger("run-105-api")["receipts"] == [],
            "restart: explicitly cleared receipts stay cleared",
        )
        recorded = [
            r["recordedAt"] for r in sealed["receipts"] + network["receipts"] + fault["receipts"]
        ]
        check(
            all(isinstance(stamp, str) and stamp.endswith("Z") for stamp in recorded),
            "restart: persisted receipts retain UTC recordedAt timestamps",
            recorded,
        )
        dump(evidence / "restart-log.json", service.request_log)
        return {
            "sealed": len(sealed["receipts"]),
            "network": len(network["receipts"]),
            "fault": len(fault["receipts"]),
        }
    finally:
        service.stop()


def limits_checks(
    service: AppService, runs: Path, user_data: Path, evidence: Path
) -> dict[str, Any]:
    """Drive real HTTP writes until both the per-run and total caps evict records."""
    store_dir = user_data / "local-receipts"
    bound = "run-105-bound"
    if (service.runs / bound).exists():
        shutil.rmtree(service.runs / bound)
    new_run(service.runs, bound, base_state(bound, "paused"))
    started = time.time()
    first_ids: list[str] = []
    for index in range(200):
        key = new_key()
        reply = service.api("POST", f"/api/runs/{bound}/control", command_for("resume"), key=key)
        if reply["status"] != 202:
            raise VerifyFailure(
                f"per-run cap setup write {index + 1} returned {reply['status']}: {reply['text'][:500]}"
            )
    at_cap = service.receipt_ledger(bound)
    check(
        len(at_cap["receipts"]) == 200
        and at_cap["droppedCount"] == 0
        and at_cap["limits"] == {"perRun": 200, "total": 2000},
        "limits: exactly 200 receipts are retained for one run without reported drops",
        {
            "count": len(at_cap["receipts"]),
            "dropped": at_cap["droppedCount"],
            "limits": at_cap["limits"],
        },
    )
    first_ids = [row["id"] for row in at_cap["receipts"]]
    check(
        len(set(first_ids)) == 200 and len({r["actionKey"] for r in at_cap["receipts"]}) == 200,
        "limits: retained per-run receipts and action keys are unique",
    )
    extra_keys: list[str] = []
    for index in range(3):
        key = new_key()
        extra_keys.append(key)
        reply = service.api("POST", f"/api/runs/{bound}/control", command_for("resume"), key=key)
        check(
            reply["status"] == 202,
            f"limits: write {201 + index} past per-run cap is still queued",
            reply["status"],
        )
    bounded = service.receipt_ledger(bound)
    bounded_ids = [row["id"] for row in bounded["receipts"]]
    check(
        len(bounded["receipts"]) == 200 and len(set(bounded_ids)) == 200,
        "limits: per-run ledger stays at 200 entries after overflow",
        len(bounded["receipts"]),
    )
    check(
        bounded["droppedCount"] == 3,
        "limits: every per-run overflow increments droppedCount",
        bounded["droppedCount"],
    )
    check(
        not (set(first_ids[:3]) & set(bounded_ids)) and set(first_ids[3:]) <= set(bounded_ids),
        "limits: oldest receipts are evicted, newest 197 of the first 200 remain",
    )
    check(
        [row["actionKey"] for row in bounded["receipts"][-3:]] == extra_keys,
        "limits: newest three overflow receipts are retained in append order",
        extra_keys,
    )
    before_read = (store_dir / f"{bound}.json").read_bytes()
    service.receipt_ledger(bound)
    check(
        (store_dir / f"{bound}.json").read_bytes() == before_read,
        "limits: reading a bounded ledger doesn't rewrite or churn it",
    )

    bulk_started = time.time()
    # Existing valid receipt files from the functional scenarios contribute
    # entries too; nine further runs x 200 crosses the 2000 total cap.
    for batch in range(1, 10):
        run_id = f"run-105-bulk-{batch:02d}"
        if (service.runs / run_id).exists():
            shutil.rmtree(service.runs / run_id)
        new_run(service.runs, run_id, base_state(run_id, "paused"))
        failures: list[int] = []
        keys: list[str] = []
        for _ in range(200):
            key = new_key()
            keys.append(key)
            reply = service.api(
                "POST", f"/api/runs/{run_id}/control", command_for("resume"), key=key
            )
            if reply["status"] != 202:
                failures.append(reply["status"])
        check(
            not failures,
            f"limits: bulk run {batch:02d} accepts all 200 real control writes",
            failures[:8],
        )
        rows = service.receipt_ledger(run_id)
        check(
            len(rows["receipts"]) <= 200,
            f"limits: bulk run {batch:02d} respects its per-run bound",
            len(rows["receipts"]),
        )
        note(
            "limits-batch",
            batch=batch,
            count=len(rows["receipts"]),
            dropped=rows["droppedCount"],
            elapsed=round(time.time() - bulk_started, 1),
        )

    files = sorted(store_dir.glob("*.json"))
    total = 0
    dropped_total = 0
    per_run: dict[str, dict[str, int]] = {}
    for path in files:
        raw = json.loads(path.read_text(encoding="utf-8"))
        count = len(raw["receipts"])
        total += count
        dropped_total += raw["droppedCount"]
        per_run[raw["runId"]] = {"retained": count, "dropped": raw["droppedCount"]}
        check(
            count <= 200,
            f"limits: every persisted {raw['runId']} ledger is within per-run bound",
            count,
        )
    check(
        total == 2000,
        "limits: the real application-local store retains at most and exactly 2000 receipts",
        total,
    )
    check(
        dropped_total >= 4,
        "limits: global overflow is accounted for in droppedCount rather than silently lost",
        dropped_total,
    )
    last_run = sorted(k for k in per_run if k.startswith("run-105-bulk-"))[-1]
    final_key = new_key()
    after_cap = service.api(
        "POST", f"/api/runs/{last_run}/control", command_for("pause"), key=final_key
    )
    check(
        after_cap["status"] == 202,
        "limits: a new command is still accepted after reaching the total cap",
        after_cap,
    )
    final_ledger = service.receipt_ledger(last_run)
    check(
        any(
            row["actionKey"] == final_key and row["outcome"] == "submitted"
            for row in final_ledger["receipts"]
        ),
        "limits: newest command's receipt survives total-cap eviction",
    )
    all_after = [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted(store_dir.glob("*.json"))
    ]
    check(
        sum(len(row["receipts"]) for row in all_after) == 2000
        and sum(row["droppedCount"] for row in all_after) == dropped_total + 1,
        "limits: each post-cap append evicts exactly one oldest receipt globally",
    )
    report = {
        "seconds": round(time.time() - started, 2),
        "bulkSeconds": round(time.time() - bulk_started, 2),
        "total": total,
        "droppedTotal": dropped_total,
        "ledgers": per_run,
    }
    dump(evidence / "limits-summary.json", report)
    note("limits-summary", **report)
    return report


# ---------------------------------------------------------------------------
# Base fixtures
# ---------------------------------------------------------------------------
def build_base_fixtures(runs: Path) -> None:
    if runs.exists():
        shutil.rmtree(runs)
    runs.mkdir(parents=True, exist_ok=True)
    new_run(runs, "run-105-api", base_state("run-105-api", "paused"))
    new_run(runs, "run-105-other", base_state("run-105-other", "paused"))
    new_run(runs, "run-105-network", base_state("run-105-network", "running"))
    new_run(runs, "run-105-fault", base_state("run-105-fault", "paused"))
    new_run(runs, "run-105-concurrent", base_state("run-105-concurrent", "paused"))
    new_run(runs, "run-105-boundary", base_state("run-105-boundary", "paused"))
    new_run(
        runs,
        "run-105-sealed",
        base_state("run-105-sealed", "paused"),
        sealed_at="2026-12-23T05:00:00.000Z",
    )


# ---------------------------------------------------------------------------
# UI artifact from the current worktree, built with dependencies already in
# the repository checkout.  Some linked worktrees have no node_modules link;
# in that case a staged copy under the evidence directory is used so the
# verifier never writes dependency/config files into the product worktree.
# ---------------------------------------------------------------------------
def prepare_ui(worktree: Path, evidence: Path) -> Path:
    source = worktree / "src" / "ui"
    source_manifest = {
        Path(p).relative_to(worktree).as_posix(): sha_bytes(Path(p).read_bytes())
        for p in sorted(source.rglob("*"))
        if p.is_file()
        and not any(
            part
            in {"node_modules", "dist", "screenshots", ".preview-build", ".shell-preview-build"}
            for part in p.relative_to(source).parts
        )
        and p.suffix != ".log"
    }
    dump(evidence / "ui-source-manifest.json", source_manifest)
    if True:
        # Always stage: acceptance must not write dist or config into the worktree.
        staged_root = evidence / "ui-build-src"
        staged = staged_root / "src" / "ui"
        if staged_root.exists():
            shutil.rmtree(staged_root)

        def ignore(_directory: str, names: list[str]) -> set[str]:
            return {
                name
                for name in names
                if name
                in {"node_modules", "dist", "screenshots", ".preview-build", ".shell-preview-build"}
            }

        shutil.copytree(source, staged, ignore=ignore)
        # UI's own TS imports reach sibling source folders such as ../../../shared.
        for sibling in ("shared",):
            shutil.copytree(
                worktree / "src" / sibling, staged_root / "src" / sibling, ignore=ignore
            )
        dependency_candidates = [
            worktree.parent.parent.parent / "src" / "ui" / "node_modules",
            worktree / "src" / "ui" / "node_modules",
            evidence.parent / "src" / "ui" / "node_modules",
        ]
        deps = next((p for p in dependency_candidates if p.is_dir()), None)
        if deps is None:
            raise RuntimeError("no existing checkout node_modules available to build src/ui")
        link = staged / "node_modules"
        if os.name == "nt":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(deps)],
                check=True,
                capture_output=True,
                text=True,
            )
        else:
            link.symlink_to(deps, target_is_directory=True)
        build_dir = staged
        vite = staged / "node_modules" / "vite" / "bin" / "vite.js"
        node = shutil.which("node") or os.environ.get("DSH_NODE_EXECUTABLE")
        if node and os.name == "nt" and Path(node).suffix.lower() != ".exe":
            exe = Path(node + ".exe")
            node = str(exe) if exe.is_file() else node
        if not node or not vite.is_file():
            raise RuntimeError("existing vite dependency unavailable for staged UI build")
        command = [node, str(vite), "build"]
    with (evidence / "ui-build.log").open("wb") as log:
        completed = subprocess.run(
            command, cwd=str(build_dir), stdout=log, stderr=subprocess.STDOUT
        )
    if completed.returncode != 0:
        tail = (evidence / "ui-build.log").read_text(encoding="utf-8", errors="replace")[-3000:]
        raise RuntimeError(f"current worktree UI build failed ({completed.returncode}):\n{tail}")
    assets = build_dir / "dist"
    if not (assets / "index.html").is_file():
        raise RuntimeError(f"UI build produced no index.html at {assets}")
    (evidence / "ui-assets-path.txt").write_text(str(assets) + "\n", encoding="utf-8")
    return assets


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Independent black-box verifier for ticket #105")
    parser.add_argument("--evidence-dir", type=Path, default=None)
    parser.add_argument(
        "--http-only", action="store_true", help="development only: skip browser layer"
    )
    parser.add_argument("--ui-only", action="store_true", help="development only: skip HTTP layer")
    parser.add_argument(
        "--skip-limits",
        action="store_true",
        help="development only: do not run the 2000-entry cap stress",
    )
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    evidence = (args.evidence_dir or (WORKTREE / ".se" / "verify-105" / f"run-{stamp}")).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    stale_failure = evidence / "failure.txt"
    if stale_failure.exists():
        stale_failure.unlink()
    runs = evidence / "runs"
    user_data = evidence / "user-data"
    if user_data.exists():
        shutil.rmtree(user_data)
    started = time.time()
    service: AppService | None = None
    result: dict[str, Any] = {}
    exit_code = 1
    error = ""
    try:
        note("start", worktree=str(WORKTREE), evidence=str(evidence))
        build_base_fixtures(runs)
        assets = prepare_ui(WORKTREE, evidence)
        check(
            (assets / "index.html").is_file(),
            "fresh built UI assets exist before browser/service verification",
            assets,
        )
        service = AppService(WORKTREE, runs, assets, user_data, evidence, "initial")
        service.start()
        if not args.ui_only:
            result["http"] = http_checks(service, runs, user_data, evidence)
        if not args.http_only:
            # Sibling verifier module: it imports no product implementation.
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from ticket_105_ui import run_browser_checks

            result["browser"] = run_browser_checks(
                worktree=WORKTREE,
                service=service,
                runs=runs,
                evidence=evidence,
                check=check,
                note=note,
                write_json=write_json,
                new_run=new_run,
                base_state=base_state,
                read_json=read_json,
                tree_state=tree_state,
                new_key=new_key,
            )
        if not args.ui_only and not args.http_only and not result:
            raise RuntimeError("no checks selected")
        if not args.skip_limits:
            check(service is not None, "service is available before restart persistence checks")
            assert service is not None
            old_cookie = (service.cookie_name, service.cookie_value)
            expected_sealed = service.receipt_ledger("run-105-sealed")["receipts"]
            service.stop()
            result["restart"] = restart_checks(
                old_cookie, runs, user_data, evidence, expected_sealed
            )
            service = AppService(
                WORKTREE,
                runs,
                Path((evidence / "ui-assets-path.txt").read_text(encoding="utf-8").strip()),
                user_data,
                evidence,
                "limits",
            )
            service.start()
            result["limits"] = limits_checks(service, runs, user_data, evidence)
        exit_code = 0
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        trace = traceback.format_exc()
        (evidence / "failure.txt").write_text(error + "\n" + trace, encoding="utf-8")
        print("TICKET105 FAIL " + error, file=sys.stderr, flush=True)
        print(trace, file=sys.stderr, flush=True)
    finally:
        if service is not None:
            dump(evidence / "initial-http-log.json", service.request_log)
            service.stop()
        dump(
            evidence / "verification-summary.json",
            {
                "ok": exit_code == 0,
                "error": error,
                "checks": CHECKS,
                "seconds": round(time.time() - started, 2),
                "report": REPORT,
                "result": result,
            },
        )
        passed = sum(1 for c in CHECKS if c["ok"])
        print(
            f"TICKET105 {'PASS' if exit_code == 0 else 'FAIL'} assertions={passed}/{len(CHECKS)} seconds={round(time.time() - started, 2)} evidence={evidence}",
            flush=True,
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
