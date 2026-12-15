"""Deterministic fake CLI executor and fake probe (G-03, G-33); stdlib only."""

from __future__ import annotations
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def _spawn_grandchild(seconds: object) -> subprocess.Popen[bytes] | None:
    sleep_s = float(seconds or 0)
    if sleep_s <= 0:
        return None
    return subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({sleep_s})"])


def _write_pids(path: Path, child: subprocess.Popen[bytes] | None) -> None:
    body = {"pid": os.getpid(), "children": [child.pid] if child else []}
    path.write_text(json.dumps(body) + "\n", encoding="utf-8")


def _sleep(seconds: object) -> None:
    sleep_s = float(seconds or 0)
    if sleep_s > 0:
        time.sleep(sleep_s)


def main(argv: list[str]) -> int:
    scenario_path = Path(argv[2] if argv[0] == "ticket" else argv[1])
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    settings = scenario.get("ticket", {})
    if argv[0] == "probe":
        child = _spawn_grandchild(settings.get("probe_grandchild_sleep_s", 0))
        _write_pids(scenario_path.with_suffix(f".{argv[2]}.probe-pids.json"), child)
        _sleep(settings.get("probe_sleep_s", 0))
        exit_code = int(settings.get("probe_exit_code", 0))
        print(f"fake probe {argv[2]}: exit {exit_code}")
        return exit_code
    request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    envelope = scenario.get("responses", {}).get(request["key"])
    if envelope is None:
        return 2
    result_path = Path(request["result_path"])
    result_path.parent.mkdir(parents=True, exist_ok=True)
    child = _spawn_grandchild(settings.get("grandchild_sleep_s", 0))
    _write_pids(result_path.with_suffix(".pids.json"), child)
    _sleep(settings.get("sleep_s", 0))
    body = {"ticket": request["ticket"], "pid": os.getpid(), "envelope": envelope}
    result_path.write_text(json.dumps(body, ensure_ascii=False) + "\n", encoding="utf-8")
    return int(settings.get("exit_code", 0))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
