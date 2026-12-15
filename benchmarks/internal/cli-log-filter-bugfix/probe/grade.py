"""Grading probe for cli-log-filter-bugfix."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

WS = Path.cwd()
SAMPLE = "\n".join(
    [
        "2026-12-01T09:59:59Z error before boundary",
        "2026-12-01T10:00:00Z ERROR exact boundary",
        "2026-12-01T10:00:01Z info after boundary",
        "2026-12-01T10:05:00Z error mixed case",
    ]
)


def _run(log_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WS / "src")
    return subprocess.run(
        [sys.executable, "-m", "logfilter.cli", str(log_path), *args],
        cwd=WS,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        log_path = Path(tmp) / "app.log"
        log_path.write_text(SAMPLE + "\n", encoding="utf-8")

        res_all = _run(log_path)
        assert res_all.returncode == 0, res_all.stderr
        assert len(res_all.stdout.strip().splitlines()) == 4

        res_lvl = _run(log_path, "--level", "error")
        assert res_lvl.returncode == 0, res_lvl.stderr
        lines = res_lvl.stdout.strip().splitlines()
        assert len(lines) == 3, f"expected 3 case-insensitive error lines, got {lines}"

        res_since = _run(log_path, "--since", "2026-12-01T10:00:00Z", "--level", "ERROR")
        assert res_since.returncode == 0, res_since.stderr
        since_lines = res_since.stdout.strip().splitlines()
        assert since_lines == [
            "2026-12-01T10:00:00Z ERROR exact boundary",
            "2026-12-01T10:05:00Z error mixed case",
        ], f"unexpected --since boundary output: {since_lines}"

        res_bad = _run(log_path, "--since", "not-a-timestamp")
        assert res_bad.returncode == 2, f"expected exit code 2, got {res_bad.returncode}"
        assert res_bad.stderr.strip(), "expected error message on stderr"
        assert "Traceback" not in res_bad.stderr
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
