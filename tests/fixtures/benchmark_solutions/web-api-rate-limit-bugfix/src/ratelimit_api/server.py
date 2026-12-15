"""HTTP server protected by SlidingWindowLimiter."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .limiter import SlidingWindowLimiter


def create_server(
    *,
    limit: int = 3,
    window_s: float = 10.0,
    clock: Callable[[], float] = time.monotonic,
    host: str = "127.0.0.1",
    port: int = 0,
) -> ThreadingHTTPServer:
    limiter = SlidingWindowLimiter(limit, window_s, clock=clock)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path != "/ping":
                self._send(404, {"error": "not found"})
                return
            client = self.headers.get("X-Client-Id") or self.client_address[0]
            decision = limiter.allow(client)
            if not decision.allowed:
                retry = str(max(1, math.ceil(decision.retry_after_s)))
                self._send(429, {"error": "rate limit exceeded"}, {"Retry-After": retry})
                return
            self._send(200, {"ok": True, "remaining": decision.remaining})

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), Handler)
