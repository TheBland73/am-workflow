"""In-memory bookmarks HTTP server."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse


class BookmarkStore:
    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []
        self._next_id = 1

    def list_bookmarks(self, tag: str | None = None) -> list[dict[str, Any]]:
        if not tag:
            return list(self._items)
        return [item for item in self._items if tag in item["tags"]]

    def add(self, url: str, title: str, tags: list[str]) -> dict[str, Any]:
        item = {"id": str(self._next_id), "url": url, "title": title, "tags": list(tags)}
        self._next_id += 1
        self._items.append(item)
        return item

    def delete(self, bookmark_id: str) -> bool:
        for idx, item in enumerate(self._items):
            if item["id"] == bookmark_id:
                del self._items[idx]
                return True
        return False


def _is_valid_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    parsed = urlparse(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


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
            tags = parse_qs(parsed.query).get("tag")
            tag = tags[0] if tags else None
            self._send(200, {"bookmarks": store.list_bookmarks(tag=tag)})

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/bookmarks":
                self._send(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            url = data.get("url")
            if not _is_valid_url(url):
                self._send(400, {"error": "invalid url"})
                return
            title = str(data.get("title", ""))
            tags = [str(t) for t in data.get("tags", [])]
            self._send(201, store.add(str(url), title, tags))

        def do_DELETE(self) -> None:
            path = urlparse(self.path).path
            if not path.startswith("/bookmarks/"):
                self._send(404, {"error": "not found"})
                return
            bid = path.removeprefix("/bookmarks/")
            if not bid or "/" in bid or not store.delete(bid):
                self._send(404, {"error": "not found"})
                return
            self._send(200, {"deleted": bid})

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), Handler)
