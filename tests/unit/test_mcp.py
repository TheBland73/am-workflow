"""Offline tests for MCP config, governance, lifecycle and audit (Issue #143 / D-108)."""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import psutil
import pytest
import yaml

from se.mcp import (
    McpConfigError,
    McpCrashError,
    McpGateway,
    McpPermissionError,
    McpStartError,
    McpTimeoutError,
    McpToolError,
    McpVersionError,
    config_snapshot,
    parse_mcp_server,
    register_mcp_adapter,
    registered_mcp_adapters,
    resolve_tool_reference,
)
from se.roles import load_roles
from se.runtime import PlanningExecutor
from se.config import load_config
from se.orchestrator import Orchestrator

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
MOCK_SERVER = ROOT / "tests" / "fixtures" / "mock_mcp_server.py"
ROLES = ROOT / "roles"


def _server(mode: str = "normal", **overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "name": "mock",
        "transport": "stdio",
        "command": [sys.executable, str(MOCK_SERVER), "--mode", mode],
        "version": "1.0.0",
        "tools": [],
        "timeout_s": 1.0,
    }
    spec.update(overrides)
    return spec


def _roles_copy(tmp_path: Path) -> Path:
    target = tmp_path / "roles"
    shutil.copytree(ROLES, target)
    return target


def _role_data(role: str = "coder") -> dict[str, Any]:
    return yaml.safe_load((ROLES / role / "role.yaml").read_text(encoding="utf-8"))


def _write_role(
    target: Path,
    server: dict[str, Any] | None,
    *,
    role: str = "coder",
    capability: str | None = "mcp:mock",
    skills: list[str] | None = None,
) -> None:
    data = _role_data(role)
    capabilities = list(data.get("capabilities", []))
    if capability is not None and capability not in capabilities:
        capabilities.append(capability)
    data["capabilities"] = capabilities
    if server is not None:
        data["mcp"] = {"servers": [server]}
    if skills is not None:
        data["skills"] = skills
    path = target / role / "role.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _load_with_mcp(tmp_path: Path, server: dict[str, Any] | None = None) -> dict[str, Any]:
    target = _roles_copy(tmp_path)
    _write_role(target, server if server is not None else _server())
    return load_roles(root=target, default_harness="claude")


def _drain(gateway: McpGateway) -> list[dict[str, Any]]:
    return gateway.drain_events()


def _wait_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not psutil.pid_exists(pid):
            return True
        time.sleep(0.05)
    return not psutil.pid_exists(pid)


def _events_blob(events: list[dict[str, Any]]) -> str:
    return json.dumps(events, ensure_ascii=False)


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(item.get("event")) for item in events]


# --------------------------------------------------------------------------- config


def test_role_config_loads_mcp_and_snapshot_contains_no_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_TEST_SECRET", "super-secret-value")
    server = _server(env={"MOCK_TOKEN": "env:MCP_TEST_SECRET"})
    roles = _load_with_mcp(tmp_path, server)
    role = roles["coder"]
    assert len(role.mcp) == 1
    spec = role.mcp[0]
    assert spec.name == "mock"
    assert spec.version == "1.0.0"
    assert spec.env == (("MOCK_TOKEN", "MCP_TEST_SECRET"),)

    snapshot = config_snapshot(roles)
    assert snapshot["protocol_version"]
    assert snapshot["versions"] == {"mock": "1.0.0"}
    assert snapshot["roles"]["coder"] == ["mock"]
    assert snapshot["servers"][0]["env"] == {"MOCK_TOKEN": "env:MCP_TEST_SECRET"}
    assert "super-secret-value" not in json.dumps(snapshot, ensure_ascii=False)


def test_unknown_and_unauthorized_mcp_servers_are_rejected(tmp_path: Path) -> None:
    # capability names a server that is not configured
    target = _roles_copy(tmp_path / "a")
    _write_role(target, None, capability="mcp:ghost")
    with pytest.raises(ValueError, match="MCP"):
        load_roles(root=target, default_harness="claude")

    # server is configured but no mcp:<name> capability authorizes it
    target = _roles_copy(tmp_path / "b")
    _write_role(target, _server(), capability=None)
    with pytest.raises(ValueError, match="未授权"):
        load_roles(root=target, default_harness="claude")


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("transport", "http", "未注册"),
        ("version", "", "version"),
        ("env", {"KEY": "plain-secret"}, "env:"),
        ("command", [], "command"),
        ("timeout_s", 0, "timeout_s"),
        ("unknown", 1, "未知字段"),
    ],
)
def test_invalid_mcp_server_config_is_rejected(
    tmp_path: Path, field: str, value: Any, match: str
) -> None:
    server = _server()
    server[field] = value
    target = _roles_copy(tmp_path)
    _write_role(target, server)
    with pytest.raises(ValueError, match=match):
        load_roles(root=target, default_harness="claude")


def test_duplicate_server_names_are_rejected(tmp_path: Path) -> None:
    target = _roles_copy(tmp_path)
    data = _role_data("coder")
    data["capabilities"] = [*data["capabilities"], "mcp:mock"]
    data["mcp"] = {"servers": [_server(), _server()]}
    (target / "coder" / "role.yaml").write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="重复"):
        load_roles(root=target, default_harness="claude")


def test_skill_names_cannot_shadow_mcp_namespace(tmp_path: Path) -> None:
    target = _roles_copy(tmp_path)
    _write_role(target, _server(), skills=["mcp:mock.echo"])
    with pytest.raises(ValueError, match="skill"):
        load_roles(root=target, default_harness="claude")


def test_adapter_registration_is_explicit_and_persistent() -> None:
    assert "stdio" in registered_mcp_adapters()

    class _Dummy:
        pid = None

        def start(self) -> None:
            pass

        def list_tools(self) -> list[Any]:
            return []

        def call_tool(self, name: str, arguments: Any) -> dict[str, Any]:
            del name, arguments
            return {"content": []}

        def ping(self) -> None:
            pass

        def stop(self) -> None:
            pass

    register_mcp_adapter("dummy-test", lambda spec: _Dummy())
    assert "dummy-test" in registered_mcp_adapters()
    with pytest.raises(McpConfigError, match="已注册"):
        register_mcp_adapter("dummy-test", lambda spec: _Dummy())
    spec = parse_mcp_server(
        {
            "name": "mock",
            "transport": "dummy-test",
            "command": ["noop"],
            "version": "1.0.0",
        }
    )
    assert spec.transport == "dummy-test"


def test_tool_reference_priority_and_conflicts() -> None:
    mcp = ["mcp:a.echo", "mcp:b.echo", "mcp:a.Read"]
    assert resolve_tool_reference("mcp:a.echo", skills=("echo",), mcp_tools=mcp) == (
        "mcp",
        "mcp:a.echo",
    )
    assert resolve_tool_reference("echo", skills=("echo",), mcp_tools=mcp) == ("skill", "echo")
    assert resolve_tool_reference("Read", builtin_tools=("Read",), mcp_tools=mcp) == (
        "builtin",
        "Read",
    )
    with pytest.raises(McpConfigError, match="冲突"):
        resolve_tool_reference("echo", mcp_tools=["mcp:a.echo", "mcp:b.echo"])
    with pytest.raises(McpPermissionError):
        resolve_tool_reference("mcp:ghost.tool", mcp_tools=mcp)
    assert resolve_tool_reference("mcp:a.echo", mcp_tools=mcp) == ("mcp", "mcp:a.echo")


# --------------------------------------------------------------------------- gateway


def _gateway(tmp_path: Path, server: dict[str, Any] | None = None) -> McpGateway:
    roles = _load_with_mcp(tmp_path, server)
    return McpGateway(roles)


def test_gateway_discovers_and_calls_local_stdio_tools(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    try:
        status = gateway.start_all()
        assert status == {"mock": True}
        events = _drain(gateway)
        ids = [tool.id for tool in gateway.tools_for("coder")]
        assert "mcp:mock.echo" in ids and "mcp:mock.add" in ids
        assert "mcp_server_started" in _event_names(events)
        assert "mcp_tools_discovered" in _event_names(events)

        result = gateway.call_tool("coder", "mcp:mock.echo", {"text": "hello"})
        assert result.text == "hello"
        add = gateway.call_tool("coder", "add", {"a": 2, "b": 3})
        assert add.text == "5"
        call_events = _drain(gateway)
        called = [e for e in call_events if e["event"] == "mcp_tool_called"]
        assert called and all(item["ok"] for item in called)
        assert called[0]["argument_keys"] == ["text"]
        assert "hello" not in _events_blob(call_events)
    finally:
        gateway.stop_all()
    stop_events = _drain(gateway)
    assert "mcp_server_stopped" in _event_names(stop_events)


def test_role_allowlist_and_ticket_boundary_are_enforced(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path, _server(tools=["echo"]))
    try:
        gateway.start_all()
        _drain(gateway)
        with pytest.raises(McpPermissionError):
            gateway.call_tool("coder", "mcp:mock.fail")
        denied = _drain(gateway)
        assert "mcp_call_denied" in _event_names(denied)

        with pytest.raises(McpPermissionError):
            gateway.call_tool(
                "coder", "mcp:mock.echo", {"text": "x"}, ticket={"id": "T1", "mcp_tools": []}
            )
        denied = _drain(gateway)
        assert "mcp_call_denied" in _event_names(denied)

        result = gateway.call_tool(
            "coder",
            "mcp:mock.echo",
            {"text": "ok"},
            ticket={"id": "T1", "mcp_tools": ["mcp:mock.echo"]},
        )
        assert result.text == "ok"
        with pytest.raises(McpPermissionError):
            gateway.call_tool(
                "coder",
                "mcp:mock.echo",
                {"text": "x"},
                ticket={"id": "T2", "mcp_tools": ["mcp:mock.add"]},
            )
        denied = _drain(gateway)
        assert "mcp_call_denied" in _event_names(denied)

        with pytest.raises(McpPermissionError):
            gateway.call_tool("nobody", "mcp:mock.echo")
        assert "mcp_call_denied" in _event_names(_drain(gateway))
    finally:
        gateway.stop_all()


def test_secret_never_leaks_into_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "s3cr3t-token-value-143"
    monkeypatch.setenv("MCP_TEST_SECRET", secret)
    gateway = _gateway(tmp_path, _server(env={"MOCK_TOKEN": "env:MCP_TEST_SECRET"}))
    try:
        gateway.start_all()
        events = _drain(gateway)
        result = gateway.call_tool("coder", "mcp:mock.env_echo", {"name": "MOCK_TOKEN"})
        assert result.text == secret
        events.extend(_drain(gateway))
        with pytest.raises(McpCrashError):
            gateway.call_tool("coder", "mcp:mock.crash_with_secret")
        events.extend(_drain(gateway))
        assert secret not in _events_blob(events)
        snapshot_text = json.dumps(gateway.snapshot(), ensure_ascii=False)
        assert secret not in snapshot_text
    finally:
        gateway.stop_all()


def test_start_failure_and_version_lock_failure_do_not_hang(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path / "a", _server("fail_start"))
    started = time.monotonic()
    assert gateway.start_all() == {"mock": False}
    assert time.monotonic() - started < 5
    events = _drain(gateway)
    failed = next(e for e in events if e["event"] == "mcp_server_failed")
    assert failed["phase"] == "start"
    with pytest.raises(McpStartError):
        gateway.call_tool("coder", "mcp:mock.echo", {"text": "x"})
    assert "mcp_tool_failed" in _event_names(_drain(gateway))
    gateway.stop_all()

    gateway = _gateway(tmp_path / "b", _server("bad_version", version="1.0.0"))
    assert gateway.start_all() == {"mock": False}
    events = _drain(gateway)
    failed = next(e for e in events if e["event"] == "mcp_server_failed")
    assert failed["phase"] == "version"
    assert failed["error_kind"] == McpVersionError.__name__
    gateway.stop_all()


def test_start_timeout_returns_and_cleans_up(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path, _server("hang_init", timeout_s=0.3))
    started = time.monotonic()
    try:
        assert gateway.start_all() == {"mock": False}
        assert time.monotonic() - started < 5
        events = _drain(gateway)
        assert events and events[0]["event"] == "mcp_server_failed"
        assert events[0]["error_kind"] == McpTimeoutError.__name__
    finally:
        gateway.stop_all()


def test_tool_error_is_audited_and_server_stays_alive(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    try:
        gateway.start_all()
        _drain(gateway)
        with pytest.raises(McpToolError):
            gateway.call_tool("coder", "mcp:mock.fail")
        events = _drain(gateway)
        assert "mcp_tool_failed" in _event_names(events)
        assert any(e["event"] == "mcp_tool_called" and e["ok"] is False for e in events)
        assert gateway.health_check() == {"mock": True}
        assert gateway.call_tool("coder", "mcp:mock.echo", {"text": "alive"}).text == "alive"
    finally:
        gateway.stop_all()


def test_tool_timeout_kills_process_tree_and_is_audited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("MOCK_MCP_CHILD_PID_FILE", str(pid_file))
    gateway = _gateway(tmp_path / "roles", _server(timeout_s=0.5))
    try:
        gateway.start_all()
        events = _drain(gateway)
        server_pid = next(e["pid"] for e in events if e["event"] == "mcp_server_started")
        started = time.monotonic()
        with pytest.raises(McpTimeoutError):
            gateway.call_tool("coder", "mcp:mock.slow")
        assert time.monotonic() - started < 5
        events = _drain(gateway)
        names = _event_names(events)
        assert "mcp_server_timeout" in names
        assert "mcp_tool_failed" in names
        assert server_pid is not None
        assert _wait_gone(int(server_pid))
        child_pid = int(pid_file.read_text(encoding="utf-8")) if pid_file.is_file() else None
        if child_pid is not None:
            assert _wait_gone(child_pid)
        assert gateway.health_check() == {"mock": False}
    finally:
        gateway.stop_all()


def test_mid_call_crash_is_audited_and_reaped(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    try:
        gateway.start_all()
        events = _drain(gateway)
        server_pid = next(e["pid"] for e in events if e["event"] == "mcp_server_started")
        with pytest.raises(McpCrashError):
            gateway.call_tool("coder", "mcp:mock.crash")
        events = _drain(gateway)
        names = _event_names(events)
        assert "mcp_server_crashed" in names
        assert "mcp_tool_failed" in names
        assert server_pid is not None and _wait_gone(int(server_pid))
        assert gateway.health_check() == {"mock": False}
        with pytest.raises(McpStartError):
            gateway.call_tool("coder", "mcp:mock.echo", {"text": "after"})
    finally:
        gateway.stop_all()


def test_restart_after_crash(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    try:
        gateway.start_all()
        _drain(gateway)
        with pytest.raises(McpCrashError):
            gateway.call_tool("coder", "mcp:mock.crash")
        _drain(gateway)
        assert gateway.restart_server("mock") is True
        assert gateway.health_check() == {"mock": True}
        assert gateway.call_tool("coder", "mcp:mock.echo", {"text": "back"}).text == "back"
    finally:
        gateway.stop_all()


# --------------------------------------------------------------------------- orchestrator


class _HookExecutor:
    """Wraps PlanningExecutor and runs a one-shot hook on the first ticket."""

    def __init__(self, inner: PlanningExecutor, hook: Any) -> None:
        self._inner = inner
        self._hook = hook
        self.called = False

    def run(self, ticket: Any, run_dir: Path, *, on_start: Any = None) -> Any:
        if not self.called:
            self.called = True
            self._hook()
        return self._inner.run(ticket, run_dir, on_start=on_start)


def _run_events(run_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_orchestrator_snapshots_mcp_and_audits_tool_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "orchestrator-secret-143"
    monkeypatch.setenv("MCP_TEST_SECRET", secret)
    target = _roles_copy(tmp_path)
    _write_role(
        target,
        _server(tools=["echo"], env={"MOCK_TOKEN": "env:MCP_TEST_SECRET"}),
    )

    def hook() -> None:
        orchestrator.call_mcp_tool("coder", "mcp:mock.echo", {"text": "hi"})
        with pytest.raises(McpPermissionError):
            orchestrator.call_mcp_tool("coder", "mcp:mock.fail")

    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        roles_root=target,
        direct_executor=_HookExecutor(PlanningExecutor(), hook),
        doc_verify=PlanningExecutor.verify,
    )

    run_dir = orchestrator.run_to_completion("mcp run")
    events = _run_events(run_dir)
    names = _event_names(events)
    assert "mcp_server_started" in names
    assert "mcp_tools_discovered" in names
    assert "mcp_tool_called" in names
    assert "mcp_call_denied" in names
    assert "mcp_server_stopped" in names
    assert names[-2:] == ["run_status_changed", "run_completed"]
    assert secret not in _events_blob(events)

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sealed_at"]
    assert manifest["mcp"]["versions"] == {"mock": "1.0.0"}
    assert manifest["mcp"]["roles"] == {"coder": ["mock"]}
    assert manifest["mcp"]["servers"][0]["env"] == {"MOCK_TOKEN": "env:MCP_TEST_SECRET"}
    assert secret not in json.dumps(manifest, ensure_ascii=False)

    # Sealed runs are read-only: MCP calls are refused before writing anything.
    before = (run_dir / "events.jsonl").read_bytes()
    with pytest.raises(RuntimeError, match="封存"):
        orchestrator.call_mcp_tool("coder", "mcp:mock.echo", {"text": "late"})
    assert (run_dir / "events.jsonl").read_bytes() == before


def test_orchestrator_rejected_mcp_config_leaves_audit_event(tmp_path: Path) -> None:
    target = _roles_copy(tmp_path)
    _write_role(target, None, capability="mcp:ghost")
    orchestrator = Orchestrator(
        tmp_path / "runs",
        config=load_config(tmp_path / "missing.toml"),
        roles_root=target,
        direct_executor=PlanningExecutor(),
        doc_verify=PlanningExecutor.verify,
    )
    with pytest.raises(ValueError, match="MCP"):
        orchestrator.start("bad mcp")
    runs_dir = tmp_path / "runs"
    run_dirs = [path for path in runs_dir.iterdir() if path.is_dir()]
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    events = _run_events(run_dir)
    assert "mcp_config_rejected" in _event_names(events)
    assert "run_failed" in _event_names(events)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sealed_at"]


def test_resource_discovery_and_permission_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "resource-secret-143"
    monkeypatch.setenv("MCP_TEST_SECRET", secret)
    gateway = _gateway(
        tmp_path,
        _server(resources=["mock://echo"], env={"MOCK_TOKEN": "env:MCP_TEST_SECRET"}),
    )
    try:
        gateway.start_all()
        events = _drain(gateway)
        assert "mcp_resources_discovered" in _event_names(events)
        resources = gateway.resources_for("coder")
        assert [item.uri for item in resources] == ["mock://echo"]
        assert gateway.snapshot()["servers"][0]["resources"] == ["mock://echo"]

        result = gateway.read_resource("coder", "mock://echo")
        content = result.get("contents", [])
        assert isinstance(content, list)
        assert "mcp_resource_read" in _event_names(_drain(gateway))
        with pytest.raises(McpPermissionError):
            gateway.read_resource("coder", "mock://echo", ticket={"id": "T1", "mcp_resources": []})
        assert "mcp_call_denied" in _event_names(_drain(gateway))
        with pytest.raises(McpPermissionError):
            gateway.read_resource("coder", "mock://other")
        assert "mcp_call_denied" in _event_names(_drain(gateway))
        events = _drain(gateway)
        assert secret not in _events_blob(events)
    finally:
        gateway.stop_all()

    restricted = _gateway(tmp_path / "restricted", _server(resources=["mock://other"]))
    try:
        restricted.start_all()
        _drain(restricted)
        assert restricted.resources_for("coder") == []
        with pytest.raises(McpPermissionError):
            restricted.read_resource("coder", "mock://echo")
    finally:
        restricted.stop_all()
