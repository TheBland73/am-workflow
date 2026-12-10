"""``AM_CLI_ROUTES`` 端到端：真实 run/node/attempt 走 ``run_agent``，CLI 子进程与 HTTP 回退各一次。

``test_cli_adapter.py`` 只在进程内直接构造 ``ModelInfo`` 验适配器；``e2e_demo.py`` 的
mock 供应商走 HTTP，所以灰度矩阵里的 ``AM_CLI_ROUTES`` 一直标「不覆盖（mock 走 HTTP）」。

这里补上这一层：模型条目以 ``kind="cli"`` 落库，``run_agent`` 真正消费它跑一次尝试——
开关为 ``1``（默认）时调用配置的真实 CLI 子进程（脚本写标记文件并回逐行 JSON）；
开关为 ``0`` 时同一模型退回供应商的 HTTP 协议，向本地 mock 端点发真实请求，
不启动 CLI 子进程。
"""
from __future__ import annotations

import asyncio
import json
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from app.config import settings
from app.db.base import init_db, session_scope
from app.db.models import (
    ModelEntry,
    Node,
    NodeAttempt,
    ProviderConfig,
    Run,
    Workflow,
    new_run_id,
)
from app.engine.agent_loop import run_agent
from app.engine.templates import seed_defaults
from app.llm.pool import pool

CLI_REPLY = "cli-route-ok"
HTTP_REPLY = "http-route-ok"
PROMPT = "用一句话证明路由生效"


class _ChatHandler(BaseHTTPRequestHandler):
    """最小 OpenAI 兼容端点：只回一条非流式 completion，并记录被请求的路径。"""

    paths: ClassVar[list[str]] = []

    def do_POST(self) -> None:
        self.__class__.paths.append(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        usage = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
        if payload.get("stream"):
            frames = [
                {"choices": [{"index": 0, "delta": {"content": HTTP_REPLY},
                              "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                 "usage": usage},
            ]
            body = "".join(f"data: {json.dumps(item)}\n\n" for item in frames)
            body += "data: [DONE]\n\n"
            content_type = "text/event-stream"
        else:
            body = json.dumps({
                "id": "mock-1",
                "object": "chat.completion",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": HTTP_REPLY},
                    "finish_reason": "stop",
                }],
                "usage": usage,
            })
            content_type = "application/json"
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def http_provider():
    _ChatHandler.paths = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _cli_script(tmp_path: Path) -> tuple[Path, Path]:
    """受控 CLI：读一行请求 JSON，写标记文件，再按线协议回文本与用量。"""
    script = tmp_path / "fake_cli.py"
    marker = tmp_path / "cli-called.txt"
    script.write_text(textwrap.dedent(f"""
        import json, sys
        request = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
        with open(sys.argv[1], "w", encoding="utf-8") as fh:
            fh.write(request["messages"][-1]["content"])
        print(json.dumps({{"type": "text_delta", "text": "{CLI_REPLY}"}}), flush=True)
        print(json.dumps({{"type": "usage",
                          "usage": {{"input_tokens": 6, "output_tokens": 2}}}}), flush=True)
        print(json.dumps({{"type": "done",
                          "message": {{"role": "assistant", "content": "{CLI_REPLY}"}}}}),
              flush=True)
    """), encoding="utf-8")
    return script, marker


def _setup(base_url: str, tmp_path: Path) -> tuple[str, int, int, int]:
    init_db()
    seed_defaults()
    script, marker = _cli_script(tmp_path)
    with session_scope() as s:
        provider = ProviderConfig(name=f"cli-routes-{new_run_id()}", protocol="openai_chat",
                                  base_url=base_url, timeout_s=10)
        s.add(provider)
        s.flush()
        model = ModelEntry(
            provider_id=provider.id, kind="cli",
            model_name=json.dumps([sys.executable, str(script), str(marker)]),
            display_name="fake-cli",
        )
        s.add(model)
        workflow = s.query(Workflow).first()
        run = Run(id=new_run_id(), workflow_id=workflow.id, status="running",
                  budget_tokens=1_000_000)
        s.add(run)
        s.flush()
        node = Node(node_key="dev_cli", type="AGENT", name="cli route", run_id=run.id,
                    status="running")
        s.add(node)
        s.flush()
        attempt = NodeAttempt(node_id=node.id, attempt_no=1, status="running")
        s.add(attempt)
        s.flush()
        return run.id, node.id, attempt.id, model.id


def _call(run_id: str, node_id: int, attempt_id: int, model_id: int) -> str:
    result = asyncio.run(run_agent(
        run_id=run_id, node_id=node_id, attempt_id=attempt_id,
        model=pool.load_model(model_id),
        system_prompt="你是测试角色。", user_prompt=PROMPT, toolbox=None,
        max_steps=1, quiet=True,
    ))
    return result.content


def test_cli_routes_on_runs_configured_cli_process(monkeypatch, tmp_path, http_provider) -> None:
    """``AM_CLI_ROUTES=1``：模型条目的 CLI 命令真被拉起，HTTP 端点一次都没被访问。"""
    monkeypatch.setattr(settings, "cli_routes", True)
    monkeypatch.setattr(settings, "model_allowlist_strict", False)
    run_id, node_id, attempt_id, model_id = _setup(http_provider, tmp_path)
    marker = tmp_path / "cli-called.txt"

    assert _call(run_id, node_id, attempt_id, model_id) == CLI_REPLY
    assert marker.exists(), "开关为 1 时没有拉起配置的 CLI 子进程"
    assert marker.read_text(encoding="utf-8").strip(), "CLI 没有收到请求 JSON"
    assert not _ChatHandler.paths, "开关为 1 时不该走供应商 HTTP"
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        assert (row.tokens_in, row.tokens_out) == (6, 2)


def test_cli_routes_off_falls_back_to_provider_http(monkeypatch, tmp_path, http_provider) -> None:
    """``AM_CLI_ROUTES=0``：同一模型退回供应商 HTTP 协议，CLI 子进程不被启动。"""
    monkeypatch.setattr(settings, "cli_routes", False)
    monkeypatch.setattr(settings, "model_allowlist_strict", False)
    run_id, node_id, attempt_id, model_id = _setup(http_provider, tmp_path)
    marker = tmp_path / "cli-called.txt"

    assert _call(run_id, node_id, attempt_id, model_id) == HTTP_REPLY
    assert not marker.exists(), "开关为 0 时 CLI 子进程不应被启动"
    assert _ChatHandler.paths == ["/v1/chat/completions"]
    with session_scope() as s:
        row = s.get(NodeAttempt, attempt_id)
        assert (row.tokens_in, row.tokens_out) == (5, 3)
