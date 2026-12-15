import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pricing import LineItem, calculate_total  # noqa: E402


class TestPricing(unittest.TestCase):
    def test_single_item_no_discount(self) -> None:
        self.assertEqual(calculate_total([LineItem(10.0, 2)]), 20.0)

    def test_bulk_discount_boundary(self) -> None:
        self.assertEqual(calculate_total([LineItem(10.0, 9)]), 90.0)
        self.assertEqual(calculate_total([LineItem(10.0, 10)]), 90.0)

    def test_coupons_and_tax_order(self) -> None:
        self.assertEqual(calculate_total([LineItem(10.0, 10)], coupon="SAVE20", tax_rate=0.1), 79.2)
        self.assertEqual(calculate_total([LineItem(2.0, 1)], coupon="FLAT5", tax_rate=0.2), 0.0)
        self.assertEqual(calculate_total([LineItem(10.0, 1)], coupon="FLAT5", tax_rate=0.1), 5.5)

    def test_negative_inputs_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            calculate_total([LineItem(-1.0, 1)])
        with self.assertRaises(ValueError):
            calculate_total([LineItem(1.0, -1)])
        with self.assertRaises(ValueError):
            calculate_total([LineItem(1.0, 1)], tax_rate=-0.1)
        with self.assertRaises(ValueError):
            calculate_total([LineItem(1.0, 1)], coupon="NOPE")


if __name__ == "__main__":
    unittest.main()
