"""Normalize user and order CSV row mappings."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping


def _clean_text(value: object, *, compact: bool = False, lower: bool = False) -> str:
    raw = str(value).lstrip("\ufeff")
    cleaned = re.sub(r"\s+", "" if compact else " ", raw).strip()
    return cleaned.lower() if lower else cleaned


def normalize_users(rows: Iterable[Mapping[str, str]]) -> list[dict[str, str]]:
    """Normalize user CSV rows."""
    return [
        {
            "name": _clean_text(row.get("name", "")),
            "email": _clean_text(row.get("email", ""), compact=True, lower=True),
            "city": _clean_text(row.get("city", "")),
        }
        for row in rows
    ]


def normalize_orders(rows: Iterable[Mapping[str, str]]) -> list[dict[str, str]]:
    """Normalize order CSV rows."""
    return [
        {
            "sku": _clean_text(row.get("sku", ""), compact=True, lower=True),
            "customer": _clean_text(row.get("customer", "")),
            "note": _clean_text(row.get("note", "")),
        }
        for row in rows
    ]
