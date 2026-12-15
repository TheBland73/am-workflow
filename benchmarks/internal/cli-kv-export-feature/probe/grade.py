"""Grading probe for cli-kv-export-feature."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

WS = Path.cwd()


def _run(store: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WS / "src")
    return subprocess.run(
        [sys.executable, "-m", "kvstore.cli", "--store", str(store), *args],
        cwd=WS,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / "kv.json"
        for k, v in (
            ("Z_KEY", "last"),
            ("APP_NAME", "hello world"),
            ("APP_ENV", "prod"),
            ("APP_HOST", "127.0.0.1"),
            ("OTHER", "skip"),
        ):
            assert _run(store, "set", k, v).returncode == 0

        g = _run(store, "get", "APP_ENV")
        assert g.returncode == 0 and g.stdout.strip() == "prod"

        j_all = _run(store, "export", "--format", "json")
        assert j_all.returncode == 0, j_all.stderr
        parsed_all = json.loads(j_all.stdout)
        assert list(parsed_all.keys()) == ["APP_ENV", "APP_HOST", "APP_NAME", "OTHER", "Z_KEY"]

        j_pref = _run(store, "export", "--format", "json", "--prefix", "APP_")
        assert j_pref.returncode == 0, j_pref.stderr
        parsed_pref = json.loads(j_pref.stdout)
        assert list(parsed_pref.keys()) == ["APP_ENV", "APP_HOST", "APP_NAME"]
        assert parsed_pref == {
            "APP_ENV": "prod",
            "APP_HOST": "127.0.0.1",
            "APP_NAME": "hello world",
        }

        e_pref = _run(store, "export", "--format", "env", "--prefix", "APP_")
        assert e_pref.returncode == 0, e_pref.stderr
        lines = e_pref.stdout.strip().splitlines()
        assert lines == [
            "APP_ENV=prod",
            "APP_HOST=127.0.0.1",
            'APP_NAME="hello world"',
        ], f"unexpected env output: {lines}"

        bad = _run(store, "export", "--format", "toml")
        assert bad.returncode != 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
