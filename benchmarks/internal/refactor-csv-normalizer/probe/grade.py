"""Grading probe for refactor-csv-normalizer (behavior + AST structure)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

WS = Path.cwd()
sys.path.insert(0, str(WS / "src"))


def _called_names(fn: ast.FunctionDef) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


def main() -> int:
    test_res = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=WS,
        capture_output=True,
        text=True,
        check=False,
    )
    assert test_res.returncode == 0, test_res.stdout + test_res.stderr

    from csvnorm import normalize_orders, normalize_users

    assert normalize_users([{"name": "\ufeff  A  B ", "email": " A@B.COM ", "city": " X  Y "}]) == [
        {"name": "A B", "email": "a@b.com", "city": "X Y"}
    ]
    assert normalize_orders([{"sku": " AB  1 ", "customer": "\ufeff C  D ", "note": " N "}]) == [
        {"sku": "ab1", "customer": "C D", "note": "N"}
    ]

    src_path = WS / "src" / "csvnorm" / "normalizer.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert "normalize_users" in funcs and "normalize_orders" in funcs

    helpers = set(funcs) - {"normalize_users", "normalize_orders"}
    assert helpers, "expected at least one extracted helper function in normalizer.py"

    u_calls = _called_names(funcs["normalize_users"])
    o_calls = _called_names(funcs["normalize_orders"])
    shared = (u_calls & o_calls) & helpers
    assert shared, (
        f"expected normalize_users and normalize_orders to share a helper in {sorted(helpers)}"
    )

    for name in ("normalize_users", "normalize_orders"):
        calls = _called_names(funcs[name])
        assert "sub" not in calls, (
            f"{name} still embeds re.sub directly instead of delegating to helper"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
