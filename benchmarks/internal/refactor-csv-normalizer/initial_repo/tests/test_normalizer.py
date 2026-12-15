import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from csvnorm import normalize_orders, normalize_users  # noqa: E402


class TestNormalizer(unittest.TestCase):
    def test_normalize_users(self) -> None:
        out = normalize_users(
            [{"name": "\ufeff  Alice   Lee ", "email": " Alice@EX.com ", "city": " New   York "}]
        )
        self.assertEqual(out, [{"name": "Alice Lee", "email": "alice@ex.com", "city": "New York"}])

    def test_normalize_orders(self) -> None:
        out = normalize_orders(
            [{"sku": "\ufeff SKU- 01 ", "customer": "  Bob   Wu ", "note": " rush   ship "}]
        )
        self.assertEqual(out, [{"sku": "sku-01", "customer": "Bob Wu", "note": "rush ship"}])


if __name__ == "__main__":
    unittest.main()
