import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kvstore.cli import main  # noqa: E402


class TestKvStore(unittest.TestCase):
    def test_set_and_get(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = str(Path(tmp) / "store.json")
            self.assertEqual(main(["--store", store, "set", "APP_PORT", "8080"]), 0)
            self.assertEqual(main(["--store", store, "get", "APP_PORT"]), 0)


if __name__ == "__main__":
    unittest.main()
