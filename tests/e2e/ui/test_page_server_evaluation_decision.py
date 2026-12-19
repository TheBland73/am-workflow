"""e2e: #53 interventions — evaluation-decision 严格形状校验与旧命令兼容（spec-ui §5 / spec-evaluation §7）。"""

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


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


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


def _eval_case(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "type": "evaluation-decision",
        "evaluation_id": "eval-0001",
        "decision": "accept",
        "reason": "reviewed with controlled risk",
        "required_changes": [],
    }
    payload.update(overrides)
    return payload


def test_evaluation_decision_accepts_all_decisions_and_normalizes_unknown_fields(
    page_server: PageServer,
) -> None:
    run = page_server.run_dir
    cases = (
        (
            {
                **_eval_case(),
                "unknown_extra": "DROP-ME",
                "waivers": [{"finding_id": "eval-0001/feasibility/F01"}],
            },
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0001",
                "decision": "accept",
                "reason": "reviewed with controlled risk",
                "required_changes": [],
            },
        ),
        (
            _eval_case(
                decision="request_revision",
                reason="  keep surrounding spaces  ",
                required_changes=["  保留前导空格  ", "第二条要求"],
                extra=1,
            ),
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0001",
                "decision": "request_revision",
                "reason": "  keep surrounding spaces  ",
                "required_changes": ["  保留前导空格  ", "第二条要求"],
            },
        ),
        (
            _eval_case(evaluation_id="eval-0002", decision="terminate", required_changes=[]),
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0002",
                "decision": "terminate",
                "reason": "reviewed with controlled risk",
                "required_changes": [],
            },
        ),
        (
            _eval_case(
                decision="retry_evaluation",
                required_changes=["重新运行评价"],
            ),
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0001",
                "decision": "retry_evaluation",
                "reason": "reviewed with controlled risk",
                "required_changes": ["重新运行评价"],
            },
        ),
    )
    for payload, expected in cases:
        key = str(uuid.uuid4())
        status, body = page_server.post(payload, key=key)
        assert status == 202, (payload, status, body)
        assert json.loads(body) == {"ok": True, "file": f"{key}.json"}, body
        written = run / "control" / f"{key}.json"
        assert written.is_file(), payload
        saved = _read_json(written)
        assert saved == expected, (payload, saved)
        assert sorted(saved) == [
            "decision",
            "evaluation_id",
            "reason",
            "required_changes",
            "type",
        ], payload


def test_evaluation_decision_rejects_invalid_shapes_without_writing(
    page_server: PageServer,
) -> None:
    run = page_server.run_dir
    before = {path.name for path in (run / "control").glob("*.json")}
    cases: tuple[tuple[object, str], ...] = (
        (_eval_case(evaluation_id=""), "INVALID_BODY"),
        (_eval_case(evaluation_id=123), "INVALID_BODY"),
        (_eval_case(evaluation_id=None), "INVALID_BODY"),
        (_eval_case(decision=""), "INVALID_BODY"),
        (_eval_case(decision="reject"), "INVALID_BODY"),
        (_eval_case(decision="maybe"), "INVALID_BODY"),
        (_eval_case(decision=2), "INVALID_BODY"),
        (_eval_case(reason=""), "INVALID_BODY"),
        (_eval_case(reason="   "), "INVALID_BODY"),
        (_eval_case(reason=7), "INVALID_BODY"),
        (_eval_case(required_changes="not-a-list"), "INVALID_BODY"),
        (_eval_case(required_changes={"a": 1}), "INVALID_BODY"),
        (_eval_case(required_changes=None), "INVALID_BODY"),
        (_eval_case(required_changes=["ok", 1]), "INVALID_BODY"),
        (_eval_case(required_changes=["ok", ""]), "INVALID_BODY"),
        (_eval_case(required_changes=["ok", "   "]), "INVALID_BODY"),
        ("{not json", "INVALID_BODY"),
        ([], "INVALID_BODY"),
        (["evaluation-decision"], "INVALID_BODY"),
        (None, "INVALID_BODY"),
        ({"type": "cancel", "evaluation_id": "eval-0001"}, "INVALID_TYPE"),
        ({"evaluation_id": "eval-0001", "decision": "accept"}, "INVALID_TYPE"),
    )
    for payload, code in cases:
        status, body = page_server.post(payload, key=str(uuid.uuid4()))
        assert status == 400, (payload, status, body)
        assert json.loads(body)["error"]["code"] == code, (payload, body)

    for missing_field in ("evaluation_id", "decision", "reason", "required_changes"):
        payload = _eval_case()
        payload.pop(missing_field)
        status, body = page_server.post(payload, key=str(uuid.uuid4()))
        assert status == 400, (missing_field, status, body)
        assert json.loads(body)["error"]["code"] == "INVALID_BODY", (missing_field, body)

    # 非法 evaluation-decision（含未知 type）不得落盘。
    after = {path.name for path in (run / "control").glob("*.json")}
    assert after == before, after - before


def test_evaluation_decision_idempotency_and_old_commands_compat(page_server: PageServer) -> None:
    run = page_server.run_dir
    key = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    payload = _eval_case(decision="request_revision", required_changes=["补充验收项"])
    status, body = page_server.post(payload, key=key)
    assert status == 202 and json.loads(body) == {"ok": True, "file": f"{key}.json"}

    status, body = page_server.post(payload, key=key)
    assert status == 409 and json.loads(body)["error"]["code"] == "DUPLICATE_PENDING"

    pending = run / "control" / f"{key}.json"
    pending.replace(run / "control" / "done" / f"{key}.json")
    status, body = page_server.post(payload, key=key)
    assert status == 200 and json.loads(body) == {
        "ok": True,
        "status": "already_processed",
    }
    assert not pending.exists()

    # control/rejected 中的同名文件不占幂等键，evaluation-decision 仍可重新提交。
    rejected_key = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    _write_json(run / "control" / "rejected" / f"{rejected_key}.json", payload)
    status, body = page_server.post(payload, key=rejected_key)
    assert status == 202 and json.loads(body) == {"ok": True, "file": f"{rejected_key}.json"}
    assert (run / "control" / f"{rejected_key}.json").is_file()

    old_cases = (
        ({"type": "pause"}, {"type": "pause", "kill_running": False}),
        ({"type": "pause", "kill_running": True}, {"type": "pause", "kill_running": True}),
        ({"type": "pause", "kill_running": False}, {"type": "pause", "kill_running": False}),
        ({"type": "resume", "ignored": "x"}, {"type": "resume"}),
        (
            {"type": "rerun-ticket", "task_id": "T2.1", "attempt": 9},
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
    )
    for old_payload, expected in old_cases:
        old_key = str(uuid.uuid4())
        status, body = page_server.post(old_payload, key=old_key)
        assert status == 202, (old_payload, status, body)
        assert json.loads(body) == {"ok": True, "file": f"{old_key}.json"}
        assert _read_json(run / "control" / f"{old_key}.json") == expected, old_payload

    # 旧四命令的 duplicate pending / processed 幂等语义保持不变。
    old_key = "ffffffff-ffff-4fff-8fff-ffffffffffff"
    status, _ = page_server.post({"type": "resume"}, key=old_key)
    assert status == 202
    status, body = page_server.post({"type": "resume"}, key=old_key)
    assert status == 409 and json.loads(body)["error"]["code"] == "DUPLICATE_PENDING"
    (run / "control" / f"{old_key}.json").replace(run / "control" / "done" / f"{old_key}.json")
    status, body = page_server.post({"type": "resume"}, key=old_key)
    assert status == 200 and json.loads(body) == {"ok": True, "status": "already_processed"}

    # 旧命令非法形状仍 400，未知 type 仍 INVALID_TYPE。
    for bad, code in (
        (
            {
                "type": "evaluation-decision",
                "evaluation_id": "eval-0001",
                "decision": "accept",
                "reason": "x",
            },
            "INVALID_BODY",
        ),
        ({"type": "rerun-ticket"}, "INVALID_BODY"),
        ({"type": "nope"}, "INVALID_TYPE"),
    ):
        status, body = page_server.post(bad, key=str(uuid.uuid4()))
        assert status == 400, (bad, status, body)
        assert json.loads(body)["error"]["code"] == code, (bad, body)
