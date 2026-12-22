#!/usr/bin/env python3
"""Offline fake Anthropic Messages endpoint for local demos.

Extracted from ``tools/verify/ticket_15.py`` so a manual walkthrough no longer
depends on a frozen verify script. Every ``POST /v1/messages`` is answered with
a Message envelope whose text is the deterministic payload produced by
``se.runtime.PlanningExecutor`` — the same reply the #15 acceptance test uses.
No network access and no real API key are involved.

Usage (terminal A, stays in the foreground)::

    uv run python tools/fake_provider.py --port 41998

Then in another terminal (PowerShell)::

    $env:SE_PROVIDER="1"
    $env:ANTHROPIC_BASE_URL="http://127.0.0.1:41998"
    $env:ANTHROPIC_API_KEY="test"
    uv run se run --idea "做一个待办清单"

The server prints ``listening`` once and one ``REQUEST ...`` line per received
call. Ctrl+C stops it and prints the request count.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from se.runtime import PlanningExecutor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REQUESTS: list[str] = []

#: 15e: planning prompts name their artifact in the system message.
_ARTIFACT_TASKS = {
    "discussion.md": "P-DISCUSSION",
    "proposal.md": "P-PROPOSAL",
    "requirement.md": "P-REQUIREMENT",
    "spec.md": "P-SPEC",
    "design.md": "P-DESIGN",
    "test.md": "P-TEST",
    "task.md": "P-TASK",
}


def _task_id(system: str, prompt: str) -> str:
    """Resolve the planning task from the 15e prompt, else the old ticket JSON."""
    match = re.search(r"本轮只产出 ([a-z-]+\.md)", system)
    if match is not None and match.group(1) in _ARTIFACT_TASKS:
        return _ARTIFACT_TASKS[match.group(1)]
    try:
        return str(json.loads(prompt)["task_id"])
    except (KeyError, TypeError, ValueError):
        return "?"


def _render_document(task_id: str) -> dict:
    """Use the official renderer so the fake reply satisfies doc_verify.

    The runtime adapter validates replies against the 15e
    ``{artifact, content}`` schema, so the legacy ``document`` key is renamed
    here instead of being forwarded verbatim.
    """
    with tempfile.TemporaryDirectory(prefix="se-fake-provider-") as tmp:
        outcome = PlanningExecutor().run({"task_id": task_id}, Path(tmp))
    payload = outcome["result"]["payload"]
    assert isinstance(payload, dict), outcome
    return {"artifact": payload["artifact"], "content": payload["document"]}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        system = str(body.get("system", ""))
        prompt = body["messages"][0]["content"]
        task_id = _task_id(system, prompt)
        line = f"REQUEST POST {self.path} task_id={task_id}"
        REQUESTS.append(line)
        print(line, flush=True)

        payload = _render_document(task_id)
        message = {
            "id": f"msg_fake_{len(REQUESTS)}",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        data = json.dumps(message, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线假 Anthropic Messages 提供方")
    parser.add_argument("--port", type=int, default=41998, help="监听端口（默认 41998）")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"listening on http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print(f"REQUESTS {len(REQUESTS)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
