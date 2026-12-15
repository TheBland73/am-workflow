"""Normalize user and order CSV row mappings."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping


def normalize_users(rows: Iterable[Mapping[str, str]]) -> list[dict[str, str]]:
    """Normalize user CSV rows."""
    result: list[dict[str, str]] = []
    for row in rows:
        raw_name = str(row.get("name", "")).lstrip("\ufeff")
        clean_name = re.sub(r"\s+", " ", raw_name).strip()
        raw_email = str(row.get("email", "")).lstrip("\ufeff")
        clean_email = re.sub(r"\s+", "", raw_email).strip().lower()
        raw_city = str(row.get("city", "")).lstrip("\ufeff")
        clean_city = re.sub(r"\s+", " ", raw_city).strip()
        result.append({"name": clean_name, "email": clean_email, "city": clean_city})
    return result


def normalize_orders(rows: Iterable[Mapping[str, str]]) -> list[dict[str, str]]:
    """Normalize order CSV rows."""
    result: list[dict[str, str]] = []
    for row in rows:
        raw_sku = str(row.get("sku", "")).lstrip("\ufeff")
        clean_sku = re.sub(r"\s+", "", raw_sku).strip().lower()
        raw_customer = str(row.get("customer", "")).lstrip("\ufeff")
        clean_customer = re.sub(r"\s+", " ", raw_customer).strip()
        raw_note = str(row.get("note", "")).lstrip("\ufeff")
        clean_note = re.sub(r"\s+", " ", raw_note).strip()
        result.append({"sku": clean_sku, "customer": clean_customer, "note": clean_note})
    return result
