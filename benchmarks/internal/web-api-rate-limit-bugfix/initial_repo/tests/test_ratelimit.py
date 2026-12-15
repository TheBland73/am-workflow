import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ratelimit_api import SlidingWindowLimiter  # noqa: E402


class TestRateLimit(unittest.TestCase):
    def test_first_request_allowed(self) -> None:
        now = 100.0
        lim = SlidingWindowLimiter(2, 10.0, clock=lambda: now)
        res = lim.allow("c1")
        self.assertTrue(res.allowed)
        self.assertEqual(res.remaining, 1)


if __name__ == "__main__":
    unittest.main()
