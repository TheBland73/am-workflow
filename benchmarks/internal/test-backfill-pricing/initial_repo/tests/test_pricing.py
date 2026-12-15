import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pricing import LineItem, calculate_total  # noqa: E402


class TestPricing(unittest.TestCase):
    def test_single_item_no_discount(self) -> None:
        self.assertEqual(calculate_total([LineItem(10.0, 2)]), 20.0)


if __name__ == "__main__":
    unittest.main()
