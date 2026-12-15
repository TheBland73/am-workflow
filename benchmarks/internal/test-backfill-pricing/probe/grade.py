"""Grading probe for test-backfill-pricing (pass original + kill 3 mutants)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WS = Path.cwd()
EXPECTED_SHA256 = "b80494d0dd07dd8b7ac37e440a0b5ad6076eabca89bea7fcce0e77c3caaeb113"
MUTANTS = (
    ("bulk_boundary", "total_qty >= 10", "total_qty > 10"),
    ("flat5_no_clamp", "max(0.0, total - 5.0)", "total - 5.0"),
    ("allow_negative_item", "if item.unit_price < 0 or item.quantity < 0:", "if False:"),
)


def _run_tests(cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def main() -> int:
    calc_path = WS / "src" / "pricing" / "calculator.py"
    calc_text = calc_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    actual_sha = hashlib.sha256(calc_text.encode("utf-8")).hexdigest()
    assert actual_sha == EXPECTED_SHA256, "src/pricing/calculator.py must not be modified"

    orig = _run_tests(WS)
    assert orig.returncode == 0, f"original tests failed:\n{orig.stdout}\n{orig.stderr}"

    for name, old, new in MUTANTS:
        assert old in calc_text, f"internal mutant anchor missing: {name}"
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "ws"
            shutil.copytree(WS, stage, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            (stage / "src" / "pricing" / "calculator.py").write_text(
                calc_text.replace(old, new, 1), encoding="utf-8", newline="\n"
            )
            res = _run_tests(stage)
            assert res.returncode != 0, f"tests failed to catch mutant {name!r}"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
