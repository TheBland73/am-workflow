"""In-memory bookmarks HTTP server."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse


class BookmarkStore:
    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []
        self._next_id = 1

    def list_bookmarks(self) -> list[dict[str, Any]]:
        return list(self._items)

    def add(self, url: str, title: str, tags: list[str]) -> dict[str, Any]:
        item = {"id": str(self._next_id), "url": url, "title": title, "tags": list(tags)}
        self._next_id += 1
        self._items.append(item)
        return item


def create_server(host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    store = BookmarkStore()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/bookmarks":
                self._send(404, {"error": "not found"})
                return
            self._send(200, {"bookmarks": store.list_bookmarks()})

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/bookmarks":
                self._send(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            url = str(data.get("url", ""))
            title = str(data.get("title", ""))
            tags = [str(t) for t in data.get("tags", [])]
            item = store.add(url, title, tags)
            self._send(201, item)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), Handler)
