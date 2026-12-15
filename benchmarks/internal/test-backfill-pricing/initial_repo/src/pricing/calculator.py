"""Order pricing calculator with bulk discounts, coupons, and tax."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable


@dataclasses.dataclass(frozen=True, slots=True)
class LineItem:
    unit_price: float
    quantity: int


def calculate_total(
    items: Iterable[LineItem],
    *,
    coupon: str | None = None,
    tax_rate: float = 0.0,
) -> float:
    """Compute final rounded total after bulk discount, coupon, and tax."""
    if tax_rate < 0:
        raise ValueError("tax_rate must be non-negative")
    subtotal = 0.0
    total_qty = 0
    for item in items:
        if item.unit_price < 0 or item.quantity < 0:
            raise ValueError("unit_price and quantity must be non-negative")
        subtotal += item.unit_price * item.quantity
        total_qty += item.quantity

    total = subtotal * 0.9 if total_qty >= 10 else subtotal
    if coupon == "SAVE20":
        total *= 0.8
    elif coupon == "FLAT5":
        total = max(0.0, total - 5.0)
    elif coupon is not None:
        raise ValueError(f"unknown coupon: {coupon}")
    return round(total * (1.0 + tax_rate), 2)
