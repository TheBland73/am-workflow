#!/usr/bin/env python3
"""#146e 验收：页面服务 resolve-human 与等待人工 UI。

独立 verify-author 编写（D-098），离线、确定性、可重复；只经真实文件、真实
HTTP 与真实命令验收，不 import ``se`` 内部实现：
1. 先做实现存在性断言（在 origin/main 上初始红必须是 AssertionError）：
   ``src/ui/src/features/human/HumanNodesPanel.tsx`` 含等待人工 UI 关键能力，
   ``src/ui/server/control.ts`` 校验 ``resolve-human``，e2e 测试覆盖
   resolve-human 合法/非法/幂等/封存门。
2. 构造临时 run 目录并启动真实页面服务（node server/index.ts）：
   - GET /data/state.json、/data/events.jsonl、/data/control/rejected/ 可读且含 human 数据；
   - POST /control 合法 approve（丢弃未知字段）/supplement（含 input/actor）/reject
     均 202 且落盘规范化；非法 resolve-human 均 400 INVALID_BODY 不落盘；幂等
     pending 409 / done 200 / rejected 可重提、同 key 并发一 202 一 409；封存门
     409 RUN_SEALED 不落盘；现有四类命令校验与写入不变。
3. ``npm --prefix src/ui run build`` 成功且构建产物包含等待人工 UI 关键文案/标识。
4. ``uv run pytest -q tests/e2e/ui/test_page_server.py`` 退出 0。

成功打印 ``OK #146e ...`` 并退出 0；失败抛 AssertionError。
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
UI_DIR = REPO / "src" / "ui"
RUN_ID = "20261216T000000000000Z-146e"
REJECTED_KEY = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _require_text(path: Path, label: str) -> str:
    _assert(path.is_file(), f"#146e {label} 不存在：{path}")
    return path.read_text(encoding="utf-8")


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _assert(path.is_file(), f"#146e {label} 文件不存在：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AssertionError(f"#146e {label} 不是合法 JSON：{path}：{exc}") from None
    _assert(isinstance(data, dict), f"#146e {label} 不是 JSON 对象：{path}：{data!r}")
    assert isinstance(data, dict)
    return data


def _check_implementation_present() -> None:
    """实现存在性断言放在最前面，确保未实现的基线（origin/main）初始红是 AssertionError。"""
    ui_sources = sorted(
        path
        for path in (REPO / "src" / "ui" / "src").rglob("*")
        if path.suffix in {".ts", ".tsx"} and path.is_file()
    )
    _assert(bool(ui_sources), "#146e 找不到 src/ui/src 前端源码文件")
    frontend = chr(10).join(path.read_text(encoding="utf-8") for path in ui_sources)
    human_panel = _require_text(
        UI_DIR / "src" / "features" / "human" / "HumanNodesPanel.tsx",
        "等待人工面板 HumanNodesPanel.tsx",
    )
    # approve/reject 按钮由 state.human.requests[].actions 数据驱动渲染；supplement 的
    # input 表单在源码中显式处理。因此这里断言数据驱动动作渲染 + 关键能力/文案均存在。
    for token in (
        "waiting_human",
        "waiting for human",
        "Pending human nodes",
        "resolve-human",
        "actions",
        "allowed_roles",
        "supplement",
        "human_node_timeout",
        "human_node_waiting",
        "human_node_resolved",
        "role",
        "reason",
        "input",
    ):
        _assert(
            token in human_panel,
            f"#146e HumanNodesPanel.tsx 缺少等待人工 UI 关键能力/文案：{token!r}",
        )
    for token in ("/control", "Idempotency-Key", "rejected commands"):
        _assert(
            token in frontend,
            f"#146e src/ui/src 缺少等待人工 UI 关联能力/文案：{token!r}",
        )

    server_ts = _require_text(UI_DIR / "server" / "control.ts", "页面服务 control.ts")
    server_ts += chr(10) + _require_text(UI_DIR / "server" / "index.ts", "页面服务 index.ts")
    for token in (
        "resolve-human",
        "node_id",
        "action",
        "approve",
        "reject",
        "supplement",
        "reason",
        "role",
        "input",
        "actor",
    ):
        _assert(
            token in server_ts,
            f"#146e src/ui/server 缺少 resolve-human 校验关键字段/动作：{token!r}",
        )

    test_py = _require_text(
        REPO / "tests" / "e2e" / "ui" / "test_page_server.py", "e2e 页面服务测试"
    )
    for token in (
        "resolve-human",
        "INVALID_BODY",
        "DUPLICATE_PENDING",
        "already_processed",
        "RUN_SEALED",
    ):
        _assert(
            token in test_py,
            f"#146e tests/e2e/ui/test_page_server.py 未覆盖 resolve-human 关键场景：{token!r}",
        )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _node_command() -> list[str]:
    node = shutil.which("node")
    _assert(node is not None, "#146e 找不到 node 可执行文件（需要 node >= 22.6）")
    assert node is not None
    try:
        result = subprocess.run(
            [node, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AssertionError(f"#146e 无法执行 node --version：{exc}") from None
    _assert(
        result.returncode == 0,
        f"#146e node --version 失败 rc={result.returncode}：{result.stderr!r}",
    )
    version = result.stdout.strip()
    match = re.fullmatch(r"v(\d+)\.(\d+)\.\d+", version)
    _assert(match is not None, f"#146e 无法识别 node 版本：{version!r}")
    assert match is not None
    major, minor = int(match.group(1)), int(match.group(2))
    _assert(
        major > 22 or (major == 22 and minor >= 6),
        f"#146e node 版本过低（需要 >= 22.6 以支持 TypeScript type stripping）：{version}",
    )
    command = [node]
    if (major == 22 and minor < 18) or (major == 23 and minor < 6):
        command.append("--experimental-strip-types")
    return command


def _http_request(
    base: str, method: str, path: str, body: object = None, headers: dict[str, str] | None = None
) -> tuple[int, bytes]:
    payload: bytes | None = None
    if body is not None:
        payload = (
            body.encode("utf-8")
            if isinstance(body, str)
            else json.dumps(body, ensure_ascii=False).encode("utf-8")
        )
    request = urllib.request.Request(
        base + path, data=payload, method=method, headers=headers or {}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AssertionError(f"#146e HTTP {method} {path} 请求失败：{exc}") from None


def _post_control(
    base: str, payload: object, key: str | None = None, headers: dict[str, str] | None = None
) -> tuple[int, bytes]:
    merged = {"Content-Type": "application/json"}
    if key is not None:
        merged["Idempotency-Key"] = key
    merged.update(headers or {})
    return _http_request(base, "POST", "/control", payload, merged)


def _parse_body(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise AssertionError(f"#146e {label} 响应不是合法 UTF-8 JSON：{raw[:400]!r}") from None


def _assert_error(
    status: int, raw: bytes, expected_status: int, expected_code: str, label: str
) -> dict[str, Any]:
    _assert(
        status == expected_status,
        f"#146e {label}：HTTP {status}，期望 {expected_status}；body={raw[:400]!r}",
    )
    data = _parse_body(raw, label)
    _assert(
        isinstance(data, dict),
        f"#146e {label}：响应不是 JSON 对象：{data!r}",
    )
    error = data.get("error")
    _assert(
        isinstance(error, dict) and error.get("code") == expected_code,
        f"#146e {label}：error.code={error.get('code') if isinstance(error, dict) else error!r}，"
        f"期望 {expected_code!r}；body={data!r}",
    )
    _assert(
        isinstance(error.get("message"), str) and bool(error["message"].strip()),
        f"#146e {label}：error.message 为空或非字符串：{error!r}",
    )
    return data


def _probe_ready(base: str) -> int | None:
    try:
        with urllib.request.urlopen(base + "/data/state.json", timeout=0.5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception:
        return None


def _stop_server(process: subprocess.Popen[str] | None) -> None:
    if process is None:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    try:
        process.communicate(timeout=5)
    except Exception:
        pass


def _start_page_server(runs_dir: Path) -> tuple[str, subprocess.Popen[str]]:
    node_command = _node_command()
    last_detail = ""
    for _attempt in range(3):
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(
            node_command
            + [
                str(UI_DIR / "server" / "index.ts"),
                "--run",
                RUN_ID,
                "--runs-dir",
                str(runs_dir),
                "--port",
                str(port),
            ],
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
            if _probe_ready(base) == 200:
                return base, process
            time.sleep(0.1)
        _stop_server(process)
        try:
            stdout, stderr = process.communicate(timeout=5)
        except Exception:
            stdout, stderr = "", ""
        last_detail = f"rc={process.returncode}\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}"
        if "EADDRINUSE" not in (stderr or ""):
            raise AssertionError(f"#146e 页面服务启动失败：{last_detail}")
    raise AssertionError(f"#146e 无法为页面服务绑定空闲 loopback 端口：{last_detail}")


def _prepare_run(runs_dir: Path) -> Path:
    run = runs_dir / RUN_ID
    for relative in ("control/done", "control/rejected", "artifacts", "logs", "quarantine"):
        (run / relative).mkdir(parents=True, exist_ok=True)
    _write_json(run / "manifest.json", {"run_id": RUN_ID, "sealed_at": None})

    pending_request = {
        "request_id": "req-pending-1",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "attempt_no": 1,
        "ticket_id": "T1.1-a1-N_human_merge",
        "approval_type": "merge",
        "label": "Merge approval",
        "materials": [
            {
                "type": "diff",
                "ref": "artifacts/diff.patch",
                "content": "diff --git a/app.py b/app.py\n+ok\n",
            }
        ],
        "actions": ["approve", "reject", "supplement"],
        "allowed_roles": ["operator", "lead"],
        "timeout": {
            "seconds": 3600,
            "on_timeout": "escalate",
            "default_action": "approve",
            "escalate_roles": ["lead"],
        },
        "status": "waiting",
        "requested_at": "2026-12-16T00:00:00Z",
        "deadline_at": "2026-12-16T01:00:00Z",
        "escalations": 0,
    }
    resolved_request = {
        "request_id": "req-resolved-1",
        "task_id": "T2.1",
        "node_id": "N_human_doc",
        "attempt_no": 1,
        "ticket_id": "T2.1-a1-N_human_doc",
        "approval_type": "doc",
        "label": "Document approval",
        "materials": [],
        "actions": ["approve", "reject", "supplement"],
        "allowed_roles": ["operator"],
        "status": "approved",
        "action": "approve",
        "role": "operator",
        "actor": "alice",
        "reason": "looks good",
        "input": "extra context",
        "decided_at": "2026-12-16T00:10:00Z",
        "via": "control",
    }
    _write_json(
        run / "state.json",
        {
            "run_id": RUN_ID,
            "seq": 4,
            "status": "waiting_human",
            "tasks": [
                {"id": "T1.1", "status": "WAITING_HUMAN", "kind": "coding", "attempt": 1},
                {"id": "T2.1", "status": "DONE", "kind": "coding", "attempt": 1},
            ],
            "tickets": [],
            "human": {"requests": [pending_request, resolved_request]},
        },
    )
    events = [
        {
            "seq": 1,
            "ts": "2026-12-16T00:00:00Z",
            "run_id": RUN_ID,
            "event": "run_started",
        },
        {
            "seq": 2,
            "ts": "2026-12-16T00:00:01Z",
            "run_id": RUN_ID,
            "event": "human_node_waiting",
            "request_id": "req-pending-1",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "attempt": 1,
            "ticket": "T1.1-a1-N_human_merge",
            "approval_type": "merge",
            "label": "Merge approval",
            "actions": ["approve", "reject", "supplement"],
            "allowed_roles": ["operator", "lead"],
        },
        {
            "seq": 3,
            "ts": "2026-12-16T01:00:02Z",
            "run_id": RUN_ID,
            "event": "human_node_timeout",
            "request_id": "req-timeout-1",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "escalate",
            "default_action": "approve",
            "seconds": 3600,
            "reason": "deadline exceeded",
        },
        {
            "seq": 4,
            "ts": "2026-12-16T00:10:00Z",
            "run_id": RUN_ID,
            "event": "human_node_resolved",
            "request_id": "req-resolved-1",
            "task_id": "T2.1",
            "node_id": "N_human_doc",
            "action": "approve",
            "role": "operator",
            "actor": "alice",
            "reason": "looks good",
            "via": "control",
        },
    ]
    (run / "events.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in events) + "\n",
        encoding="utf-8",
    )
    _write_json(
        run / "control" / "rejected" / f"{REJECTED_KEY}.json",
        {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "deploy",
            "reason": "bad action",
            "role": "operator",
        },
    )
    _write_json(
        run / "control" / "rejected" / f"{REJECTED_KEY}.reason.json",
        {
            "code": "ACTION_NOT_ALLOWED",
            "message": "action 'deploy' is not allowed for T1.1/N_human_merge",
            "at": "2026-12-16T00:05:00Z",
        },
    )
    return run


def _check_data_endpoints(base: str) -> None:
    status, raw = _http_request(base, "GET", "/data/state.json")
    _assert(status == 200, f"#146e GET /data/state.json 状态 {status}，期望 200")
    state = _parse_body(raw, "GET /data/state.json")
    _assert(isinstance(state, dict), f"#146e /data/state.json 不是 JSON 对象：{state!r}")
    _assert(
        state.get("run_id") == RUN_ID and state.get("status") == "waiting_human",
        f"#146e /data/state.json 缺少 run_id/waiting_human：{state.get('run_id')!r}/{state.get('status')!r}",
    )
    tasks = state.get("tasks")
    _assert(
        isinstance(tasks, list)
        and any(
            isinstance(item, dict)
            and item.get("id") == "T1.1"
            and item.get("status") == "WAITING_HUMAN"
            for item in tasks
        ),
        f"#146e /data/state.json 未包含 WAITING_HUMAN 任务：{tasks!r}",
    )
    human = state.get("human")
    _assert(isinstance(human, dict), f"#146e /data/state.json 缺少 human 对象：{human!r}")
    requests = human.get("requests") if isinstance(human, dict) else None
    _assert(
        isinstance(requests, list) and len(requests) >= 2,
        f"#146e /data/state.json human.requests 应含 pending 与 resolved 记录：{requests!r}",
    )
    assert isinstance(requests, list)
    pending = [
        item for item in requests if isinstance(item, dict) and item.get("status") == "waiting"
    ]
    resolved = [
        item for item in requests if isinstance(item, dict) and item.get("status") == "approved"
    ]
    _assert(
        len(pending) == 1 and len(resolved) == 1,
        f"#146e /data/state.json human.requests 状态分布异常：{requests!r}",
    )
    _assert(
        pending[0].get("task_id") == "T1.1"
        and pending[0].get("node_id") == "N_human_merge"
        and "approve" in (pending[0].get("actions") or [])
        and "operator" in (pending[0].get("allowed_roles") or [])
        and pending[0].get("materials"),
        f"#146e /data/state.json pending 请求缺少材料/动作/角色：{pending[0]!r}",
    )
    _assert(
        resolved[0].get("action") == "approve" and resolved[0].get("role") == "operator",
        f"#146e /data/state.json resolved 请求缺少 action/role：{resolved[0]!r}",
    )
    state_text = raw.decode("utf-8", errors="replace")
    _assert(
        "N_human_merge" in state_text and "waiting_human" in state_text,
        "#146e GET /data/state.json 响应内容缺少 human 数据",
    )

    status, raw = _http_request(base, "GET", "/data/events.jsonl")
    _assert(status == 200, f"#146e GET /data/events.jsonl 状态 {status}，期望 200")
    events_text = raw.decode("utf-8", errors="replace")
    for event_name in ("human_node_waiting", "human_node_resolved", "human_node_timeout"):
        _assert(
            event_name in events_text,
            f"#146e GET /data/events.jsonl 缺少事件 {event_name}",
        )
    parsed_events: list[dict[str, Any]] = []
    for line in events_text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            raise AssertionError(f"#146e /data/events.jsonl 含非法 JSON 行：{line!r}") from None
        if isinstance(item, dict):
            parsed_events.append(item)
    names = {item.get("event") for item in parsed_events}
    _assert(
        {"human_node_waiting", "human_node_resolved", "human_node_timeout"} <= names,
        f"#146e /data/events.jsonl 事件集合缺少 human 事件：{sorted(str(name) for name in names)!r}",
    )

    status, raw = _http_request(base, "GET", "/data/control/rejected/")
    _assert(status == 200, f"#146e GET /data/control/rejected/ 状态 {status}，期望 200")
    listing = _parse_body(raw, "GET /data/control/rejected/")
    _assert(isinstance(listing, dict), f"#146e /data/control/rejected/ 响应不是对象：{listing!r}")
    entries = listing.get("entries")
    _assert(isinstance(entries, list), f"#146e /data/control/rejected/ 缺少 entries：{listing!r}")
    names = {
        entry.get("name") for entry in entries if isinstance(entry, dict) and entry.get("name")
    }
    _assert(
        {f"{REJECTED_KEY}.json", f"{REJECTED_KEY}.reason.json"} <= names,
        f"#146e GET /data/control/rejected/ 未列出被拒命令与 reason：{sorted(names)!r}",
    )
    status, raw = _http_request(base, "GET", f"/data/control/rejected/{REJECTED_KEY}.reason.json")
    _assert(status == 200, f"#146e GET 被拒 reason 状态 {status}，期望 200")
    reason = _parse_body(raw, "GET rejected reason")
    _assert(
        isinstance(reason, dict)
        and reason.get("code") == "ACTION_NOT_ALLOWED"
        and isinstance(reason.get("message"), str)
        and bool(reason["message"].strip()),
        f"#146e 被拒 reason 内容异常：{reason!r}",
    )
    status, raw = _http_request(base, "GET", f"/data/control/rejected/{REJECTED_KEY}.json")
    _assert(status == 200, f"#146e GET 被拒命令状态 {status}，期望 200")
    rejected_cmd = _parse_body(raw, "GET rejected command")
    _assert(
        isinstance(rejected_cmd, dict) and rejected_cmd.get("type") == "resolve-human",
        f"#146e 被拒命令内容异常：{rejected_cmd!r}",
    )


def _exercise_control(base: str, run: Path) -> None:
    control = run / "control"

    base_command = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": "approve",
        "reason": "ok",
        "role": "operator",
    }

    def assert_saved(key: str, expected: dict[str, Any], label: str) -> None:
        saved_path = control / f"{key}.json"
        _assert(saved_path.is_file(), f"#146e {label}：命令未落盘 {saved_path}")
        saved = _read_json(saved_path, f"{label} 落盘命令")
        _assert(
            saved == expected,
            f"#146e {label}：落盘内容未规范化；实际={saved!r}，期望={expected!r}",
        )

    # 1. 合法 approve（含未知字段）-> 202，未知字段丢弃。
    approve_key = str(uuid.uuid4())
    approve_payload = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": "approve",
        "reason": "reviewed diff",
        "role": "operator",
        "unknown_field": "drop me",
        "extra": {"nested": 1},
    }
    status, raw = _post_control(base, approve_payload, approve_key)
    _assert(
        status == 202,
        f"#146e 合法 approve resolve-human：HTTP {status}，期望 202；body={raw[:400]!r}",
    )
    response = _parse_body(raw, "approve 202")
    _assert(
        isinstance(response, dict)
        and response.get("ok") is True
        and response.get("file") == f"{approve_key}.json",
        f"#146e 合法 approve 响应异常：{response!r}",
    )
    assert_saved(
        approve_key,
        {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "reviewed diff",
            "role": "operator",
        },
        "approve",
    )

    # 2. 合法 supplement（含 input 与 actor）-> 202。
    supplement_key = str(uuid.uuid4())
    supplement_payload = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": "supplement",
        "reason": "need more info",
        "role": "lead",
        "input": "please attach benchmark output",
        "actor": "alice",
        "ignored": 42,
    }
    status, raw = _post_control(base, supplement_payload, supplement_key)
    _assert(
        status == 202,
        f"#146e 合法 supplement resolve-human：HTTP {status}，期望 202；body={raw[:400]!r}",
    )
    assert_saved(
        supplement_key,
        {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "supplement",
            "reason": "need more info",
            "role": "lead",
            "input": "please attach benchmark output",
            "actor": "alice",
        },
        "supplement",
    )

    # 3. 合法 reject -> 202。
    reject_key = str(uuid.uuid4())
    reject_payload = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": "reject",
        "reason": "not acceptable",
        "role": "operator",
    }
    status, raw = _post_control(base, reject_payload, reject_key)
    _assert(
        status == 202,
        f"#146e 合法 reject resolve-human：HTTP {status}，期望 202；body={raw[:400]!r}",
    )
    assert_saved(
        reject_key,
        {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "reject",
            "reason": "not acceptable",
            "role": "operator",
        },
        "reject",
    )

    # 4. 非法 resolve-human 请求 -> 400 INVALID_BODY 且不落盘。
    invalid_cases: list[tuple[str, dict[str, Any]]] = [
        ("未知 action", {**base_command, "action": "maybe"}),
        ("缺少 node_id", {k: v for k, v in base_command.items() if k != "node_id"}),
        ("缺少 role", {k: v for k, v in base_command.items() if k != "role"}),
        ("空 reason", {**base_command, "reason": ""}),
        ("空白 reason", {**base_command, "reason": "   "}),
        ("supplement 缺少 input", {**base_command, "action": "supplement"}),
        ("supplement 空白 input", {**base_command, "action": "supplement", "input": "   "}),
        ("actor 非字符串", {**base_command, "actor": 123}),
        ("task_id 为空", {**base_command, "task_id": ""}),
    ]
    before = {path.name for path in control.glob("*.json")}
    for label, payload in invalid_cases:
        key = str(uuid.uuid4())
        status, raw = _post_control(base, payload, key)
        _assert_error(status, raw, 400, "INVALID_BODY", f"非法 resolve-human（{label}）")
        _assert(
            not (control / f"{key}.json").exists(),
            f"#146e 非法 resolve-human（{label}）不应落盘：{control / f'{key}.json'}",
        )
    after = {path.name for path in control.glob("*.json")}
    _assert(
        after == before,
        f"#146e 非法 resolve-human 请求产生了额外落盘：{sorted(after - before)!r}",
    )

    # 5. 幂等：pending 409；done 同名 200 already_processed；rejected 可重提 202。
    idem_key = str(uuid.uuid4())
    idem_payload = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": "approve",
        "reason": "idempotency check",
        "role": "operator",
    }
    status, raw = _post_control(base, idem_payload, idem_key)
    _assert(
        status == 202,
        f"#146e 幂等用例首次提交 resolve-human：HTTP {status}，期望 202；body={raw[:400]!r}",
    )
    pending_path = control / f"{idem_key}.json"
    _assert(pending_path.is_file(), f"#146e 幂等用例首次命令未落盘：{pending_path}")
    status, raw = _post_control(base, idem_payload, idem_key)
    _assert_error(status, raw, 409, "DUPLICATE_PENDING", "同 key pending 再次 POST")
    _assert(
        _read_json(pending_path, "幂等 pending 命令") == idem_payload,
        "#146e 同 key pending 重复 POST 改写了原命令文件",
    )

    done_path = control / "done" / f"{idem_key}.json"
    done_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.replace(done_path)
    status, raw = _post_control(base, idem_payload, idem_key)
    _assert(
        status == 200,
        f"#146e 同 key 已在 control/done/ 再次 POST：HTTP {status}，期望 200；body={raw[:400]!r}",
    )
    response = _parse_body(raw, "done 幂等响应")
    _assert(
        isinstance(response, dict)
        and response.get("ok") is True
        and response.get("status") == "already_processed",
        f"#146e done 幂等响应异常：{response!r}",
    )
    _assert(not pending_path.exists(), "#146e done 幂等再次 POST 不应重新创建 pending 文件")

    resubmit_key = str(uuid.uuid4())
    rejected_path = control / "rejected" / f"{resubmit_key}.json"
    _write_json(
        rejected_path,
        {
            "type": "resolve-human",
            "task_id": "T1.1",
            "node_id": "N_human_merge",
            "action": "approve",
            "reason": "stale",
            "role": "operator",
        },
    )
    _write_json(
        control / "rejected" / f"{resubmit_key}.reason.json",
        {
            "code": "NOT_WAITING_HUMAN",
            "message": "no pending human request",
            "at": "2026-12-16T00:08:00Z",
        },
    )
    resubmit_payload = {**base_command, "reason": "resubmitted after rejection"}
    status, raw = _post_control(base, resubmit_payload, resubmit_key)
    _assert(
        status == 202,
        f"#146e control/rejected/ 同名 key 重提 resolve-human：HTTP {status}，期望 202；"
        f"body={raw[:400]!r}",
    )
    assert_saved(resubmit_key, resubmit_payload, "rejected 重提")

    # 6. 同 key 并发两个 POST：一个 202，一个 409 DUPLICATE_PENDING。
    concurrent_key = str(uuid.uuid4())
    concurrent_payload = {
        "type": "resolve-human",
        "task_id": "T1.1",
        "node_id": "N_human_merge",
        "action": "reject",
        "reason": "concurrent",
        "role": "operator",
    }
    barrier = threading.Barrier(2)
    results: list[tuple[int, bytes]] = []
    results_lock = threading.Lock()

    def concurrent_post() -> None:
        try:
            barrier.wait(timeout=10)
            outcome = _post_control(base, concurrent_payload, concurrent_key)
        except Exception as exc:  # pragma: no cover - 汇总进断言信息
            outcome = (-1, str(exc).encode("utf-8"))
        with results_lock:
            results.append(outcome)

    threads = [threading.Thread(target=concurrent_post) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    _assert(
        not any(thread.is_alive() for thread in threads) and len(results) == 2,
        f"#146e 同 key 并发 POST 未正常完成：{results!r}",
    )
    statuses = sorted(status for status, _ in results)
    _assert(
        statuses == [202, 409],
        f"#146e 同 key 并发 POST 状态应为 [202, 409]，实际 {statuses!r}；body={results!r}",
    )
    for status, raw in results:
        if status == 409:
            _assert_error(status, raw, 409, "DUPLICATE_PENDING", "并发同 key 409")
    concurrent_files = list(control.glob(f"{concurrent_key}.json"))
    _assert(
        len(concurrent_files) == 1,
        f"#146e 同 key 并发 POST 应只产生一个命令文件：{[p.name for p in concurrent_files]!r}",
    )
    assert_saved(concurrent_key, concurrent_payload, "并发同 key")

    # 7. 已封存 manifest -> 409 RUN_SEALED 不落盘。
    _write_json(
        run / "manifest.json",
        {"run_id": RUN_ID, "sealed_at": "2026-12-16T00:00:00Z"},
    )
    sealed_key = str(uuid.uuid4())
    status, raw = _post_control(base, base_command, sealed_key)
    _assert_error(status, raw, 409, "RUN_SEALED", "已封存 run 提交 resolve-human")
    _assert(
        not (control / f"{sealed_key}.json").exists(),
        f"#146e 已封存 run 的 resolve-human 不应落盘：{control / f'{sealed_key}.json'}",
    )
    _write_json(run / "manifest.json", {"run_id": RUN_ID, "sealed_at": None})

    # 8. 现有四类命令仍 202 且规范化写入；非法形状仍 400 INVALID_BODY。
    existing_cases: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
        (
            "pause",
            {"type": "pause", "kill_running": False, "extra": "drop"},
            {"type": "pause", "kill_running": False},
        ),
        (
            "resume",
            {"type": "resume", "extra": "drop"},
            {"type": "resume"},
        ),
        (
            "rerun-ticket",
            {"type": "rerun-ticket", "task_id": "T2.1"},
            {"type": "rerun-ticket", "task_id": "T2.1"},
        ),
        (
            "adjudicate",
            {
                "type": "adjudicate",
                "task_id": "T2.1",
                "decision": "accept",
                "reason": "reviewed",
                "extra": 1,
            },
            {
                "type": "adjudicate",
                "task_id": "T2.1",
                "decision": "accept",
                "reason": "reviewed",
            },
        ),
    ]
    for label, payload, expected in existing_cases:
        key = str(uuid.uuid4())
        status, raw = _post_control(base, payload, key)
        _assert(
            status == 202,
            f"#146e 回归：现有命令 {label} HTTP {status}，期望 202；body={raw[:400]!r}",
        )
        assert_saved(key, expected, f"回归 {label}")

    invalid_existing: list[tuple[str, dict[str, Any], str]] = [
        ("pause kill_running 非布尔", {"type": "pause", "kill_running": "yes"}, "INVALID_BODY"),
        (
            "adjudicate 非法 decision",
            {"type": "adjudicate", "task_id": "T2.1", "decision": "maybe", "reason": "x"},
            "INVALID_BODY",
        ),
        ("rerun-ticket 缺 task_id", {"type": "rerun-ticket"}, "INVALID_BODY"),
        ("未知 type", {"type": "cancel"}, "INVALID_TYPE"),
    ]
    before_invalid = {path.name for path in control.glob("*.json")}
    for label, payload, code in invalid_existing:
        key = str(uuid.uuid4())
        status, raw = _post_control(base, payload, key)
        _assert_error(status, raw, 400, code, f"回归非法命令（{label}）")
        _assert(
            not (control / f"{key}.json").exists(),
            f"#146e 回归非法命令（{label}）不应落盘：{control / f'{key}.json'}",
        )
    after_invalid = {path.name for path in control.glob("*.json")}
    _assert(
        after_invalid == before_invalid,
        f"#146e 回归非法命令产生了额外落盘：{sorted(after_invalid - before_invalid)!r}",
    )


def _run_build() -> int:
    npm = shutil.which("npm")
    _assert(npm is not None, "#146e 找不到 npm 可执行文件")
    assert npm is not None
    try:
        process = subprocess.run(
            [npm, "--prefix", str(UI_DIR), "run", "build"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"#146e npm --prefix src/ui run build 超时（180s）：{exc}") from None
    except OSError as exc:
        raise AssertionError(f"#146e 无法执行 npm build：{exc}") from None
    _assert(
        process.returncode == 0,
        f"#146e npm --prefix src/ui run build 失败 rc={process.returncode}\n"
        f"STDOUT:\n{process.stdout}\nSTDERR:\n{process.stderr}",
    )
    assets_dir = UI_DIR / "dist" / "assets"
    assets = sorted(assets_dir.glob("*.js"))
    _assert(
        bool(assets),
        f"#146e 构建成功但缺少 JS 产物：{assets_dir}/*.js",
    )
    bundle = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in assets)
    for token in (
        "waiting for human",
        "Pending human nodes",
        "resolve-human",
        "supplement",
        "human_node_timeout",
        "rejected commands",
        "waiting_human",
        "Idempotency-Key",
        "/control",
    ):
        _assert(
            token in bundle,
            f"#146e 构建产物 src/ui/dist/assets/*.js 缺少等待人工 UI 关键文案/标识：{token!r}",
        )
    return len(assets)


def _run_pytest() -> str:
    uv = shutil.which("uv")
    _assert(uv is not None, "#146e 找不到 uv 可执行文件")
    assert uv is not None
    try:
        process = subprocess.run(
            [uv, "run", "pytest", "-q", "tests/e2e/ui/test_page_server.py"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(
            f"#146e uv run pytest -q tests/e2e/ui/test_page_server.py 超时（300s）：{exc}"
        ) from None
    except OSError as exc:
        raise AssertionError(f"#146e 无法执行 uv run pytest：{exc}") from None
    _assert(
        process.returncode == 0,
        f"#146e uv run pytest -q tests/e2e/ui/test_page_server.py 退出码 "
        f"{process.returncode}\nSTDOUT:\n{process.stdout}\nSTDERR:\n{process.stderr}",
    )
    lines = [line.strip() for line in process.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def main() -> int:
    _check_implementation_present()
    root = Path(tempfile.mkdtemp(prefix="se-verify-146e-"))
    runs_dir = root / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    process: subprocess.Popen[str] | None = None
    try:
        run = _prepare_run(runs_dir)
        base, process = _start_page_server(runs_dir)
        try:
            _check_data_endpoints(base)
            _exercise_control(base, run)
        finally:
            _stop_server(process)
            process = None
        asset_count = _run_build()
        pytest_summary = _run_pytest()
        print(
            f"OK #146e resolve-human + waiting-human UI "
            f"(assets={asset_count}, pytest={pytest_summary or 'passed'})"
        )
        return 0
    finally:
        _stop_server(process)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
