import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from logfilter.cli import filter_lines  # noqa: E402


class TestLogFilter(unittest.TestCase):
    def test_unfiltered_lines_preserved(self) -> None:
        sample = [
            "2026-12-01T10:00:00Z INFO started",
            "2026-12-01T10:01:00Z ERROR failed",
        ]
        self.assertEqual(filter_lines(sample), sample)


if __name__ == "__main__":
    unittest.main()
