"""e2e: #48b 页面服务只读白名单与控制命令兼容（spec-ui §2.1 / §2.2 / §5）。"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

UI_DIR = Path(__file__).resolve().parents[3] / "src" / "ui"
SERVER = UI_DIR / "server" / "index.ts"
RUN_ID = "20260101T000000000000Z-deadbeef"
DONE_KEY = "11111111-1111-4111-8111-111111111111"
PENDING_KEY = "22222222-2222-4222-8222-222222222222"

GOAL = {"goal_id": "goal-0001", "version": 1, "content_hash": "sha256:goal"}
PLAN = {
    "evaluation_id": "eval-0001",
    "round_no": 1,
    "seats": ["requirement", "feasibility", "delivery"],
}
ACCEPTANCE = {
    "acceptance_id": "acceptance-0001",
    "acceptance_kind": "auto",
    "proposal_revision_id": "proposal-0001-r1",
}


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _node_command() -> list[str]:
    node = shutil.which("node")
    if node is None:
        pytest.fail("node executable is required for page server e2e; do not skip the gate")
    version = subprocess.run(
        [node, "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    match = re.fullmatch(r"v(\d+)\.(\d+)\.\d+", version)
    if match is None:
        pytest.fail(f"unrecognised node version: {version}")
    major, minor = int(match.group(1)), int(match.group(2))
    if major < 22 or (major == 22 and minor < 6):
        pytest.fail("node >= 22.6 is required for TypeScript type stripping")
    command = [node]
    if (major == 22 and minor < 18) or (major == 23 and minor < 6):
        command.append("--experimental-strip-types")
    return command


class PageServer:
    def __init__(self, base: str, process: subprocess.Popen[str], run_dir: Path) -> None:
        self.base = base
        self.process = process
        self.run_dir = run_dir

    def request(self, method: str, path: str, body=None, headers=None) -> tuple[int, bytes]:
        payload = None
        if body is not None:
            payload = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, data=payload, method=method, headers=headers or {}
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def get(self, path: str) -> tuple[int, bytes]:
        return self.request("GET", path)

    def post(self, payload, key: str | None = None, headers=None) -> tuple[int, bytes]:
        merged = {"Content-Type": "application/json"}
        if key is not None:
            merged["Idempotency-Key"] = key
        merged.update(headers or {})
        return self.request("POST", "/control", payload, merged)


@pytest.fixture()
def run_root(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    run = root / RUN_ID
    for relative in (
        "artifacts",
        "logs",
        "quarantine",
        "control/done",
        "control/rejected",
        "project",
        ".se",
        "targets",
        "evaluations/eval-0001/reviews",
        "acceptances",
        "unknown",
    ):
        (run / relative).mkdir(parents=True, exist_ok=True)
    _write_json(run / "manifest.json", {"run_id": RUN_ID, "sealed_at": None})
    _write_json(
        run / "state.json",
        {"run_id": RUN_ID, "seq": 1, "status": "running", "tasks": [], "tickets": []},
    )
    _write_json(
        run / "graph.json",
        {"workflow": {"nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    _write_json(run / "layout.json", {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}})
    (run / "events.jsonl").write_text(
        json.dumps(
            {"seq": 1, "ts": "2026-01-01T00:00:00Z", "run_id": RUN_ID, "event": "run_started"}
        )
        + "\n",
        encoding="utf-8",
    )
    (run / "artifacts" / "spec.md").write_text("# spec\n", encoding="utf-8")

    _write_json(run / "targets" / "goal.json", GOAL)
    (run / "targets" / "proposal-0001-r1.md").write_text("# proposal\n", encoding="utf-8")
    (run / "targets" / ".hidden").write_text("HIDDEN_TARGET_SECRET\n", encoding="utf-8")

    _write_json(run / "evaluations" / "eval-0001" / "plan.json", PLAN)
    (run / "evaluations" / "eval-0001" / "evaluation.md").write_text(
        "# evaluation\n", encoding="utf-8"
    )
    _write_json(
        run / "evaluations" / "eval-0001" / "reviews" / "requirement.json",
        {"seat": "requirement", "review_id": "review-0001"},
    )
    (run / "evaluations" / "eval-0001" / ".hidden").write_text(
        "HIDDEN_EVAL_SECRET\n", encoding="utf-8"
    )

    _write_json(run / "acceptances" / "acceptance-0001.json", ACCEPTANCE)
    (run / "acceptances" / ".hidden").write_text("HIDDEN_ACCEPT_SECRET\n", encoding="utf-8")

    (run / "project" / "secret.txt").write_text("TOP_SECRET_PROJECT\n", encoding="utf-8")
    _write_json(run / ".se" / "config.json", {"secret": "TOP_SECRET_SE"})
    (run / "unknown" / "file.txt").write_text("UNKNOWN_DIR_SECRET\n", encoding="utf-8")
    _write_json(run / "control" / "done" / f"{DONE_KEY}.json", {"type": "resume"})
    _write_json(run / "control" / f"{PENDING_KEY}.json", {"type": "resume"})
    _write_json(run / "control" / "rejected" / "bad.json", {"type": "pause"})
    return root


@pytest.fixture()
def page_server(run_root: Path):
    if not (UI_DIR / "dist" / "index.html").is_file():
        pytest.fail("missing src/ui/dist; run `npm --prefix src/ui run build` first")
    process: subprocess.Popen[str] | None = None
    base = ""
    for _ in range(3):
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(
            _node_command()
            + [str(SERVER), "--run", RUN_ID, "--runs-dir", str(run_root), "--port", str(port)],
            cwd=str(UI_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        deadline = time.monotonic() + 20
        ready = False
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(base + "/data/state.json", timeout=0.5) as response:
                    if response.status == 200:
                        ready = True
                        break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        if ready:
            break
        stderr = process.communicate()[1]
        if "EADDRINUSE" not in stderr:
            pytest.fail(f"page server failed to start: {stderr}")
        process = None
    if process is None:
        pytest.fail(f"could not bind a free loopback port: {base}")
    try:
        yield PageServer(base, process, run_root / RUN_ID)
    finally:
        process.terminate()
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()


def test_whitelist_allows_targets_evaluations_acceptances(page_server: PageServer) -> None:
    status, body = page_server.get("/data/targets/")
    assert status == 200, body
    entries = json.loads(body)["entries"]
    assert {"name": "goal.json", "type": "file"} in entries
    assert {"name": "proposal-0001-r1.md", "type": "file"} in entries
    assert all(not entry["name"].startswith(".") for entry in entries), entries
    status, body = page_server.get("/data/targets/goal.json")
    assert status == 200 and json.loads(body) == GOAL
    status, body = page_server.get("/data/targets/proposal-0001-r1.md")
    assert status == 200 and body == b"# proposal\n"

    status, body = page_server.get("/data/evaluations/")
    assert status == 200, body
    assert json.loads(body)["entries"] == [{"name": "eval-0001", "type": "dir"}]
    status, body = page_server.get("/data/evaluations/eval-0001/")
    assert status == 200, body
    entries = json.loads(body)["entries"]
    assert {"name": "plan.json", "type": "file"} in entries
    assert {"name": "evaluation.md", "type": "file"} in entries
    assert {"name": "reviews", "type": "dir"} in entries
    assert all(not entry["name"].startswith(".") for entry in entries), entries
    status, body = page_server.get("/data/evaluations/eval-0001/plan.json")
    assert status == 200 and json.loads(body) == PLAN
    status, body = page_server.get("/data/evaluations/eval-0001/evaluation.md")
    assert status == 200 and body == b"# evaluation\n"
    status, body = page_server.get("/data/evaluations/eval-0001/reviews/requirement.json")
    assert status == 200 and json.loads(body)["seat"] == "requirement"

    status, body = page_server.get("/data/acceptances/")
    assert status == 200, body
    entries = json.loads(body)["entries"]
    assert {"name": "acceptance-0001.json", "type": "file"} in entries
    assert all(not entry["name"].startswith(".") for entry in entries), entries
    status, body = page_server.get("/data/acceptances/acceptance-0001.json")
    assert status == 200 and json.loads(body) == ACCEPTANCE


def test_whitelist_still_rejects_protected_and_unknown_paths(page_server: PageServer) -> None:
    forbidden = (
        "/data/project/secret.txt",
        "/data/project/",
        "/data/.se/config.json",
        f"/data/control/done/{DONE_KEY}.json",
        f"/data/control/{PENDING_KEY}.json",
        "/data/control/",
        "/data/targets/.hidden",
        "/data/evaluations/eval-0001/.hidden",
        "/data/acceptances/.hidden",
        "/data/unknown/file.txt",
        "/data/unknown/",
        "/data/%2e%2e%2fmanifest.json",
        "/data/targets/%2e%2e%2f%2e%2e%2fproject%2fsecret.txt",
        "/data/targets%2f..%2f..%2fproject%2fsecret.txt",
        "/data/targets%5c..%5cproject%5csecret.txt",
        f"/data/control%2Fdone%2F{DONE_KEY}.json",
    )
    leaks = (
        b"TOP_SECRET_PROJECT",
        b"TOP_SECRET_SE",
        b"HIDDEN_TARGET_SECRET",
        b"HIDDEN_EVAL_SECRET",
        b"HIDDEN_ACCEPT_SECRET",
        b"UNKNOWN_DIR_SECRET",
    )
    for path in forbidden:
        status, body = page_server.get(path)
        assert status == 403, (path, status, body)
        assert json.loads(body)["error"]["code"] == "FORBIDDEN", (path, body)
        assert not any(marker in body for marker in leaks), (path, body)


def test_control_four_command_types_still_accepted(page_server: PageServer) -> None:
    run_dir = page_server.run_dir
    cases = (
        ({"type": "pause"}, {"type": "pause", "kill_running": False}),
        ({"type": "pause", "kill_running": True}, {"type": "pause", "kill_running": True}),
        ({"type": "resume"}, {"type": "resume"}),
        (
            {"type": "rerun-ticket", "task_id": "T2.1"},
            {"type": "rerun-ticket", "task_id": "T2.1"},
        ),
        (
            {
                "type": "adjudicate",
                "task_id": "T2.1",
                "decision": "accept",
                "reason": "ok",
                "extra": 1,
            },
            {"type": "adjudicate", "task_id": "T2.1", "decision": "accept", "reason": "ok"},
        ),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "reject", "reason": "no"},
            {"type": "adjudicate", "task_id": "T2.1", "decision": "reject", "reason": "no"},
        ),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "retry", "reason": "again"},
            {"type": "adjudicate", "task_id": "T2.1", "decision": "retry", "reason": "again"},
        ),
    )
    for payload, expected in cases:
        key = str(uuid.uuid4())
        status, body = page_server.post(payload, key=key)
        assert status == 202, (payload, status, body)
        assert json.loads(body) == {"ok": True, "file": f"{key}.json"}, (payload, body)
        written = run_dir / "control" / f"{key}.json"
        assert written.is_file(), payload
        assert json.loads(written.read_bytes()) == expected, payload


def test_control_still_rejects_invalid_commands(page_server: PageServer) -> None:
    run_dir = page_server.run_dir
    before = {path.name for path in (run_dir / "control").glob("*.json")}
    cases = (
        ({"type": "cancel"}, "INVALID_TYPE"),
        ({"task_id": "T2.1"}, "INVALID_TYPE"),
        ({}, "INVALID_TYPE"),
        (["resume"], "INVALID_BODY"),
        ({"type": "pause", "kill_running": "yes"}, "INVALID_BODY"),
        ({"type": "pause", "kill_running": 1}, "INVALID_BODY"),
        ({"type": "rerun-ticket"}, "INVALID_BODY"),
        ({"type": "rerun-ticket", "task_id": ""}, "INVALID_BODY"),
        ({"type": "rerun-ticket", "task_id": 42}, "INVALID_BODY"),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "maybe", "reason": "x"},
            "INVALID_BODY",
        ),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "accept", "reason": ""},
            "INVALID_BODY",
        ),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "retry", "reason": "   "},
            "INVALID_BODY",
        ),
        ({"type": "adjudicate", "task_id": "T2.1", "decision": "reject"}, "INVALID_BODY"),
    )
    for payload, code in cases:
        status, body = page_server.post(payload, key=str(uuid.uuid4()))
        assert status == 400, (payload, status, body)
        assert json.loads(body)["error"]["code"] == code, (payload, body)
    status, body = page_server.post("{not json", key=str(uuid.uuid4()))
    assert status == 400 and json.loads(body)["error"]["code"] == "INVALID_BODY"
    status, body = page_server.post({"type": "resume"})
    assert status == 400 and json.loads(body)["error"]["code"] == "INVALID_IDEMPOTENCY_KEY"
    status, body = page_server.post({"type": "resume"}, key="not-a-uuid")
    assert status == 400 and json.loads(body)["error"]["code"] == "INVALID_IDEMPOTENCY_KEY"
    status, body = page_server.post(
        {"type": "resume"},
        key=str(uuid.uuid4()),
        headers={"Content-Type": "text/plain"},
    )
    assert status == 400 and json.loads(body)["error"]["code"] == "INVALID_BODY"
    assert {path.name for path in (run_dir / "control").glob("*.json")} == before
