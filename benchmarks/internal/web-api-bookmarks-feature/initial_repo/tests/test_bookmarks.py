import json
import sys
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bookmarks_api import create_server  # noqa: E402


class TestBookmarksApi(unittest.TestCase):
    def test_create_and_list(self) -> None:
        srv = create_server("127.0.0.1", 0)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            port = srv.server_address[1]
            req = Request(
                f"http://127.0.0.1:{port}/bookmarks",
                data=json.dumps(
                    {"url": "https://example.com", "title": "Ex", "tags": ["ref"]}
                ).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 201)
            with urlopen(f"http://127.0.0.1:{port}/bookmarks", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(data["bookmarks"]), 1)
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
