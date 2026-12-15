"""e2e: G-70 本地页面服务（spec-infra §3.3 第 11 条 / spec-ui §2 / §5 / §6）。"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import threading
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

    def put(self, payload, headers=None) -> tuple[int, bytes]:
        merged = {"Content-Type": "application/json"}
        merged.update(headers or {})
        return self.request("PUT", "/layout", payload, merged)


@pytest.fixture()
def run_root(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    run = root / RUN_ID
    for relative in (
        "artifacts/review",
        "logs/T2.1-a1-N_code",
        "quarantine/T2.2",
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
        {
            "workflow": {
                "nodes": [
                    {"id": "N_code", "type": "role", "label": "Coder"},
                    {"id": "N_gate", "type": "gate", "label": "Gate"},
                ],
                "edges": [],
                "playbooks": {},
            },
            "tasks": [],
        },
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
    _write_json(
        run / "logs" / "T2.1-a1-N_code" / "result.json",
        {"ticket": "T2.1-a1-N_code", "status": "DONE"},
    )
    (run / "logs" / "T2.1-a1-N_code" / "stdout.log").write_text("ok\n", encoding="utf-8")
    (run / "quarantine" / "T2.2" / "note.txt").write_text("held\n", encoding="utf-8")
    # quarantine 下是整份 worktree：点文件必须被拒绝读取、也不得出现在列举结果里。
    (run / "artifacts" / ".secret").write_text("dot secret\n", encoding="utf-8")
    (run / "quarantine" / "T2.2" / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (run / "quarantine" / "T2.2" / ".git").mkdir()
    (run / "quarantine" / "T2.2" / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    _write_json(run / "control" / "rejected" / "bad.json", {"type": "pause"})
    _write_json(run / "control" / "rejected" / "bad.reason.json", {"code": "INVALID_COMMAND"})
    _write_json(run / "control" / "done" / f"{DONE_KEY}.json", {"type": "resume"})
    _write_json(run / "control" / f"{PENDING_KEY}.json", {"type": "resume"})
    (run / "project" / "secret.txt").write_text("top secret\n", encoding="utf-8")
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
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(base + "/data/state.json", timeout=0.5) as response:
                    if response.status == 200:
                        yield PageServer(base, process, run_root / RUN_ID)
                        return
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        if process.poll() is None:
            process.kill()
        stderr = process.communicate()[1]
        if "EADDRINUSE" not in stderr:
            pytest.fail(f"page server failed to start: {stderr}")
    pytest.fail(f"could not bind a free loopback port: {base}")


@pytest.fixture(autouse=True)
def _stop_page_server(page_server):
    yield
    process = page_server.process
    process.terminate()
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()


def test_static_and_data_read_whitelist(page_server: PageServer) -> None:
    status, body = page_server.get("/")
    assert status == 200 and b'id="root"' in body
    status, body = page_server.get("/data/state.json")
    assert status == 200 and json.loads(body)["run_id"] == RUN_ID
    status, body = page_server.get("/data/artifacts/spec.md")
    assert status == 200 and b"# spec" in body
    status, body = page_server.get("/data/logs/T2.1-a1-N_code/result.json")
    assert status == 200 and json.loads(body)["status"] == "DONE"
    status, body = page_server.get("/data/quarantine/T2.2/")
    assert status == 200 and json.loads(body)["entries"] == [{"name": "note.txt", "type": "file"}]
    quarantine_names = [entry["name"] for entry in json.loads(body)["entries"]]
    assert not any(name.startswith(".") for name in quarantine_names)
    status, body = page_server.get("/data/control/rejected/")
    names = {entry["name"] for entry in json.loads(body)["entries"]}
    assert status == 200 and {"bad.json", "bad.reason.json"} <= names

    forbidden = (
        "/data/project/secret.txt",
        f"/data/control/done/{DONE_KEY}.json",
        f"/data/control/{PENDING_KEY}.json",
        "/data/control/",
        "/data/%2e%2e%2fmanifest.json",
        "/data/control%2Fdone%2Fstate.json",
        "/data/artifacts/.secret",
        "/data/artifacts/%2esecret",
        "/data/quarantine/T2.2/.env",
        "/data/quarantine/T2.2/.git/config",
        "/data/quarantine/T2.2/.git/",
    )
    for path in forbidden:
        status, body = page_server.get(path)
        assert status == 403, path
        assert b"top secret" not in body, path


def test_control_writes_four_types_and_keeps_idempotency(page_server: PageServer) -> None:
    key = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    origin = {"Origin": page_server.base}
    status, body = page_server.post(
        {"type": "pause", "kill_running": True}, key=key, headers=origin
    )
    assert status == 202 and json.loads(body) == {"ok": True, "file": f"{key}.json"}
    assert json.loads(page_server.run_dir.joinpath("control", f"{key}.json").read_bytes()) == {
        "type": "pause",
        "kill_running": True,
    }
    status, body = page_server.post(
        {"type": "pause", "kill_running": True}, key=key, headers=origin
    )
    assert status == 409 and json.loads(body)["error"]["code"] == "DUPLICATE_PENDING"

    pending = page_server.run_dir / "control" / f"{key}.json"
    pending.replace(page_server.run_dir / "control" / "done" / f"{key}.json")
    status, body = page_server.post(
        {"type": "pause", "kill_running": True}, key=key, headers=origin
    )
    assert status == 200 and json.loads(body)["status"] == "already_processed"

    commands = {
        "resume": ({"type": "resume"}, {"type": "resume"}),
        "rerun": (
            {"type": "rerun-ticket", "task_id": "T2.1"},
            {"type": "rerun-ticket", "task_id": "T2.1"},
        ),
        "adjudicate": (
            {
                "type": "adjudicate",
                "task_id": "T2.1",
                "decision": "accept",
                "reason": "ok",
                "extra": 1,
            },
            {"type": "adjudicate", "task_id": "T2.1", "decision": "accept", "reason": "ok"},
        ),
        "resolve-human": (
            {
                "type": "resolve-human",
                "task_id": "T2.1",
                "node_id": "N_human_merge",
                "action": "supplement",
                "reason": "need info",
                "role": "operator",
                "input": "details",
                "actor": "alice",
                "extra": 1,
            },
            {
                "type": "resolve-human",
                "task_id": "T2.1",
                "node_id": "N_human_merge",
                "action": "supplement",
                "reason": "need info",
                "role": "operator",
                "input": "details",
                "actor": "alice",
            },
        ),
    }
    for name, (payload, expected) in commands.items():
        status, body = page_server.post(payload, key=str(uuid.uuid4()))
        assert status == 202, name
        filename = json.loads(body)["file"]
        assert json.loads((page_server.run_dir / "control" / filename).read_bytes()) == expected, (
            name
        )

    rejected_key = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    _write_json(
        page_server.run_dir / "control" / "rejected" / f"{rejected_key}.json", {"type": "pause"}
    )
    status, _ = page_server.post({"type": "resume"}, key=rejected_key)
    assert status == 202


def test_control_concurrent_same_key_writes_one_command(page_server: PageServer) -> None:
    key = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    origin = {"Origin": page_server.base}
    payload = {"type": "rerun-ticket", "task_id": "T2.1"}
    barrier = threading.Barrier(2)
    results: list[tuple[int, bytes]] = []
    lock = threading.Lock()

    def post() -> None:
        barrier.wait()
        status, body = page_server.post(payload, key=key, headers=origin)
        with lock:
            results.append((status, body))

    threads = [threading.Thread(target=post) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert sorted(status for status, _ in results) == [202, 409]
    written = list((page_server.run_dir / "control").glob(f"{key}.json"))
    assert len(written) == 1
    assert json.loads(written[0].read_bytes()) == payload


def test_control_rejects_invalid_requests(page_server: PageServer) -> None:
    run = page_server.run_dir
    before = {path.name for path in (run / "control").glob("*.json")}
    cases = (
        ({"type": "cancel"}, "INVALID_TYPE", {}),
        ({"task_id": "T2.1"}, "INVALID_TYPE", {}),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "maybe", "reason": "x"},
            "INVALID_BODY",
            {},
        ),
        (
            {"type": "adjudicate", "task_id": "T2.1", "decision": "retry", "reason": "  "},
            "INVALID_BODY",
            {},
        ),
        ({"type": "rerun-ticket"}, "INVALID_BODY", {}),
        (
            {
                "type": "resolve-human",
                "task_id": "T2.1",
                "node_id": "N_human_merge",
                "action": "maybe",
                "reason": "x",
                "role": "operator",
            },
            "INVALID_BODY",
            {},
        ),
        (
            {
                "type": "resolve-human",
                "task_id": "T2.1",
                "node_id": "N_human_merge",
                "action": "approve",
                "reason": "x",
            },
            "INVALID_BODY",
            {},
        ),
        (
            {
                "type": "resolve-human",
                "task_id": "T2.1",
                "node_id": "N_human_merge",
                "action": "supplement",
                "reason": "x",
                "role": "operator",
            },
            "INVALID_BODY",
            {},
        ),
        (
            {
                "type": "resolve-human",
                "task_id": "T2.1",
                "node_id": "N_human_merge",
                "action": "approve",
                "reason": "x",
                "role": "operator",
                "actor": 1,
            },
            "INVALID_BODY",
            {},
        ),
        ({"type": "pause", "kill_running": "yes"}, "INVALID_BODY", {}),
        ("{not json", "INVALID_BODY", {}),
        ({"type": "resume"}, "INVALID_BODY", {"Content-Type": "text/plain"}),
        ({"type": "resume"}, "INVALID_IDEMPOTENCY_KEY", {"Idempotency-Key": "not-a-uuid"}),
    )
    for payload, code, extra_headers in cases:
        headers = {"Idempotency-Key": str(uuid.uuid4()), **extra_headers}
        status, body = page_server.post(payload, headers=headers)
        assert status == 400, (payload, status, body)
        assert json.loads(body)["error"]["code"] == code, (payload, body)

    status, body = page_server.post({"type": "resume"})
    assert status == 400 and json.loads(body)["error"]["code"] == "INVALID_IDEMPOTENCY_KEY"
    status, body = page_server.post({"type": "resume"}, headers={"Origin": "http://evil.example"})
    assert status == 403 and json.loads(body)["error"]["code"] == "FORBIDDEN"
    status, _ = page_server.request("GET", "/control")
    assert status == 405
    assert {path.name for path in (run / "control").glob("*.json")} == before


def test_layout_write_validates_schema(page_server: PageServer) -> None:
    run = page_server.run_dir
    payload = {
        "viewport": {"x": 4, "y": 6, "zoom": 1.5},
        "nodes": {
            "N_code": {"x": 10, "y": 20},
            "N_gate": {"x": 30, "y": 40},
            "N_ghost": {"x": 0, "y": 0},
        },
    }
    status, body = page_server.put(payload)
    assert status == 204, body
    saved = _read_json(run / "layout.json")
    assert saved == {
        "viewport": {"x": 4, "y": 6, "zoom": 1.5},
        "nodes": {"N_code": {"x": 10, "y": 20}, "N_gate": {"x": 30, "y": 40}},
    }

    original = (run / "layout.json").read_bytes()
    invalid = (
        {**payload, "edges": []},
        {"viewport": {"x": 0, "y": 0, "zoom": 5}, "nodes": {}},
        {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {"N_code": {"x": "10", "y": 2}}},
        {
            "viewport": {"x": 0, "y": 0, "zoom": 1},
            "nodes": {"N_code": {"x": 1, "y": 2, "label": "x"}},
        },
        {"nodes": {}},
    )
    for body in invalid:
        status, response = page_server.put(body)
        assert status == 400, (body, status, response)
        assert (run / "layout.json").read_bytes() == original
    status, _ = page_server.request("GET", "/layout")
    assert status == 405


def test_seal_gate_blocks_writes_only(page_server: PageServer) -> None:
    run = page_server.run_dir
    _write_json(run / "manifest.json", {"run_id": RUN_ID, "sealed_at": "2026-12-12T00:00:00Z"})
    before = {path.name for path in (run / "control").glob("*.json")}
    status, body = page_server.post({"type": "pause"}, key=str(uuid.uuid4()))
    assert status == 409 and json.loads(body)["error"]["code"] == "RUN_SEALED"
    assert {path.name for path in (run / "control").glob("*.json")} == before
    original = (run / "layout.json").read_bytes()
    status, body = page_server.put({"viewport": {"x": 1, "y": 1, "zoom": 1}, "nodes": {}})
    assert status == 409 and json.loads(body)["error"]["code"] == "RUN_SEALED"
    assert (run / "layout.json").read_bytes() == original
    status, _ = page_server.get("/data/state.json")
    assert status == 200

    # Windows 工具常写出带 UTF-8 BOM 的 JSON；BOM 不得让封存门误判为未封存。
    (run / "manifest.json").write_bytes(
        b"\xef\xbb\xbf"
        + json.dumps({"run_id": RUN_ID, "sealed_at": "2026-12-12T00:00:00Z"}).encode("utf-8")
        + b"\n"
    )
    before = {path.name for path in (run / "control").glob("*.json")}
    status, body = page_server.post({"type": "pause"}, key=str(uuid.uuid4()))
    assert status == 409 and json.loads(body)["error"]["code"] == "RUN_SEALED"
    assert {path.name for path in (run / "control").glob("*.json")} == before


def test_write_endpoints_require_existing_run_manifest(page_server: PageServer) -> None:
    run = page_server.run_dir
    manifest = run / "manifest.json"
    parked = run / "manifest.parked"
    manifest.replace(parked)
    key = str(uuid.uuid4())
    try:
        status, body = page_server.post({"type": "resume"}, key=key)
        assert status == 404 and json.loads(body)["error"]["code"] == "NOT_FOUND"
        assert not (run / "control" / f"{key}.json").exists()
        status, body = page_server.put({"viewport": {"x": 1, "y": 1, "zoom": 1}, "nodes": {}})
        assert status == 404 and json.loads(body)["error"]["code"] == "NOT_FOUND"
    finally:
        parked.replace(manifest)
