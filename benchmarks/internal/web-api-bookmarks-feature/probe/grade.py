"""Grading probe for web-api-bookmarks-feature."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

WS = Path.cwd()
sys.path.insert(0, str(WS / "src"))


def _req(url: str, method: str = "GET", payload: Any = None) -> tuple[int, dict[str, Any]]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8")
        return exc.code, json.loads(body) if body else {}


def main() -> int:
    from bookmarks_api import create_server

    srv = create_server("127.0.0.1", 0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for bad_url in ("", "not-a-url", "ftp://example.com/file", "http://"):
            st, body = _req(
                f"{base}/bookmarks", "POST", {"url": bad_url, "title": "Bad", "tags": []}
            )
            assert st == 400, f"expected 400 for {bad_url!r}, got {st}: {body}"

        st1, b1 = _req(
            f"{base}/bookmarks",
            "POST",
            {"url": "https://python.org", "title": "Python", "tags": ["python", "docs"]},
        )
        assert st1 == 201
        st2, b2 = _req(
            f"{base}/bookmarks",
            "POST",
            {"url": "https://rust-lang.org", "title": "Rust", "tags": ["rust"]},
        )
        assert st2 == 201

        st_tag, filtered = _req(f"{base}/bookmarks?tag=python")
        assert st_tag == 200
        assert [item["id"] for item in filtered["bookmarks"]] == [b1["id"]]

        st_del, _ = _req(f"{base}/bookmarks/{b1['id']}", "DELETE")
        assert st_del == 200, f"expected 200 on DELETE, got {st_del}"

        st_del_again, _ = _req(f"{base}/bookmarks/{b1['id']}", "DELETE")
        assert st_del_again == 404, f"expected 404 on second DELETE, got {st_del_again}"

        st_list, remaining = _req(f"{base}/bookmarks")
        assert st_list == 200
        assert [item["id"] for item in remaining["bookmarks"]] == [b2["id"]]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
