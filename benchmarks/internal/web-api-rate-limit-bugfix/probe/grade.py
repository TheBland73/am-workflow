"""Grading probe for web-api-rate-limit-bugfix."""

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


def _get(url: str, client_id: str) -> tuple[int, dict[str, str], dict[str, Any]]:
    req = Request(url, headers={"X-Client-Id": client_id})
    try:
        with urlopen(req, timeout=5) as resp:
            return (
                resp.status,
                {k.lower(): v for k, v in resp.headers.items()},
                json.loads(resp.read().decode("utf-8")),
            )
    except HTTPError as exc:
        return (
            exc.code,
            {k.lower(): v for k, v in exc.headers.items()},
            json.loads(exc.read().decode("utf-8")),
        )


def main() -> int:
    from ratelimit_api import SlidingWindowLimiter, create_server

    now = [100.0]
    lim = SlidingWindowLimiter(2, 10.0, clock=lambda: now[0])
    d1 = lim.allow("k1")
    d2 = lim.allow("k1")
    d3 = lim.allow("k1")
    assert d1.allowed and d1.remaining == 1
    assert d2.allowed and d2.remaining == 0
    assert not d3.allowed and d3.retry_after_s == 10.0, f"unexpected 3rd decision: {d3}"

    now[0] = 110.0
    d4 = lim.allow("k1")
    assert d4.allowed, "exact window expiry boundary should evict expired entry"

    srv = create_server(limit=2, window_s=5.0, clock=lambda: now[0], host="127.0.0.1", port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for expected_rem in (1, 0):
            st, _, body = _get(f"{base}/ping", "alice")
            assert st == 200 and body["remaining"] == expected_rem

        st3, hdrs3, _ = _get(f"{base}/ping", "alice")
        assert st3 == 429, f"expected 429 on limit exceeded, got {st3}"
        assert "retry-after" in hdrs3, f"missing Retry-After header: {hdrs3}"
        assert int(hdrs3["retry-after"]) >= 1

        st_bob, _, _ = _get(f"{base}/ping", "bob")
        assert st_bob == 200

        now[0] += 5.0
        st_after, _, _ = _get(f"{base}/ping", "alice")
        assert st_after == 200
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
