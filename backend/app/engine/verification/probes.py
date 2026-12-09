"""验收探针执行器：跑 ``specs/acceptance`` 里的命令，写 receipt，解析 junit（S13 · 02 C5）。

单进程短事务：命令在 ``session_scope()`` 之外跑，跑完只落一个 receipt 文件与该 AC 的
证据行；真正的判定交给 ``scores``（纯函数）。没有 receipt 一律 ``not_run``，不拿
编码者在总结里抄的字符串当证据。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from app import storage
from app.engine import acceptance
from app.engine.verification import junit

_NOT_RUN = "not_run"
_TAIL_CHARS = 4000
_RECEIPT_FIELDS = ("cmd", "cwd", "exit_code", "duration_ms", "ac_ids", "sha256")
# 风险维度只罚「越界/隔离」类拒绝；工具权限与危险命令属于配置问题，不重复计分。
_BOUNDARY_CODES = frozenset({
    "E_POLICY_DENIED", "E_PATH_ESCAPE", "E_PROTECTED_PATH", "E_ABS_PATH",
})


def _project_root(base_dir: Path | None) -> Path:
    return acceptance.repo_root(base_dir)


def receipt_dir(run_id: str) -> Path:
    return storage.run_dir(run_id) / "records" / "acceptance"


def _receipt_path(run_id: str, ac_id: str) -> Path:
    return receipt_dir(run_id) / f"{ac_id}.json"


def _case_sha(case: str, root: Path) -> tuple[str | None, bool]:
    """登记用例所在测试文件的当前 sha；文件不存在按不匹配处理。"""
    source = root / "backend" / acceptance.case_file(case)
    if not source.is_file():
        return None, True
    digest = acceptance.sha256_file(source)
    return digest, False


def _junit_target(cmd: list[str], directory: Path) -> tuple[list[str], Path | None]:
    """给 pytest 命令补 ``--junitxml``；已有则原样使用。"""
    for arg in cmd:
        if arg.startswith("--junitxml="):
            return cmd, Path(arg.split("=", 1)[1])
    if "pytest" not in cmd and "pytest" not in Path(cmd[0]).name:
        return cmd, None
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "junit.xml"
    return [*cmd, f"--junitxml={target}"], target


def run_probe(run_id: str, case: dict, *, base_dir: Path | None = None) -> dict:
    """执行一条 required AC 的探针并写 receipt（不管成败都写，失败也是证据）。"""
    root = _project_root(base_dir)
    probe = dict(case.get("probe") or {})
    ac_id = str(case.get("ac_id") or "AC")
    cmd = [str(item) for item in probe.get("cmd") or []]
    cwd = Path(str(probe.get("cwd") or "."))
    if not cwd.is_absolute():
        cwd = root / cwd
    timeout_s = int(probe.get("timeout_s") or 180)
    expect_exit = int(probe.get("expect_exit") or 0)
    junit_dir = receipt_dir(run_id) / ".junit" / ac_id
    cmd, junit_path = _junit_target(cmd, junit_dir)

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    started = time.monotonic()
    timed_out = False
    stdout = ""
    exit_code: int | None = None
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout_s, check=False, env=env,
        )
        exit_code = proc.returncode
        stdout = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        raw = exc.stdout or ""
        stdout = raw if isinstance(raw, str) else raw.decode("utf-8", errors="replace")
    except OSError as exc:
        stdout = f"探针无法执行：{exc}"
    duration_ms = int((time.monotonic() - started) * 1000)

    parsed = junit.parse_junit(junit_path) if junit_path is not None else {
        "ok": False, "collected": 0, "passed": 0, "failed": 0,
        "skipped": 0, "cases": {},
    }
    registered = [str(item.get("case")) for item in case.get("cases") or []
                  if item.get("case")]
    status = _tri_state(registered, exit_code, expect_exit, timed_out, parsed)
    sha = None
    if registered:
        sha, _missing = _case_sha(registered[0], root)
    receipt = {
        "ac_id": ac_id,
        "cmd": cmd,
        "cwd": probe.get("cwd") or ".",
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "ac_ids": [ac_id],
        "sha256": sha,
        "expected_exit": expect_exit,
        "timed_out": timed_out,
        "status": status,
        "collected": parsed["collected"],
        "passed": parsed["passed"],
        "failed": parsed["failed"],
        "skipped": parsed["skipped"],
        "stdout_tail": stdout[-_TAIL_CHARS:],
    }
    receipt["receipt_fields"] = [
        field for field in _RECEIPT_FIELDS
        if receipt.get(field) not in (None, "", [], {})
    ]
    _receipt_path(run_id, ac_id).parent.mkdir(parents=True, exist_ok=True)
    _receipt_path(run_id, ac_id).write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return receipt


def _tri_state(registered: list[str], exit_code: int | None, expect_exit: int,
               timed_out: bool, parsed: dict) -> str:
    if timed_out or exit_code is None:
        return _NOT_RUN
    if exit_code != expect_exit:
        return "failed"
    if not registered:
        return _NOT_RUN
    if not parsed.get("ok") or not parsed.get("collected"):
        return _NOT_RUN
    statuses = [junit.status_of(parsed, case) for case in registered]
    if any(status is None for status in statuses):
        return _NOT_RUN
    if any(status == junit.FAILED for status in statuses):
        return "failed"
    if any(status == junit.SKIPPED for status in statuses):
        return junit.SKIPPED
    return junit.PASSED


def read_receipt(run_id: str, ac_id: str) -> dict | None:
    path = _receipt_path(run_id, ac_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _boundary_denials(run_id: str) -> int:
    """统计该 run 的越界/写隔离拒绝次数（风险维度扣分依据）。

    读不到事件表（旧库 / 单测未建表）时按 0 计：证据收集不能因为计分辅助失败而中断。
    """
    if not run_id:
        return 0
    try:
        from app.db.base import session_scope
        from app.db.models import Event

        with session_scope() as session:
            payloads = [
                row.payload_json
                for row in session.query(Event)
                .filter(Event.run_id == run_id, Event.type == "tool_denied")
                .all()
            ]
    except Exception:  # 计分辅助降级，不打断探针
        return 0
    return sum(
        1 for payload in payloads
        if str((payload or {}).get("code") or "") in _BOUNDARY_CODES
    )


def collect_report(run_id: str, manifest: dict, *, base_dir: Path | None = None,
                   execute: bool = False) -> dict:
    """把清单里的每条 AC 变成一行判定材料；``execute=False`` 只读既有 receipt（shadow）。"""
    root = _project_root(base_dir)
    boundary_denials = _boundary_denials(run_id)
    rows: list[dict] = []
    for case in manifest.get("acceptance_cases") or []:
        if not isinstance(case, dict):
            continue
        ac_id = str(case.get("ac_id") or "")
        probe = dict(case.get("probe") or {})
        registered = [str(item.get("case")) for item in case.get("cases") or []
                      if isinstance(item, dict) and item.get("case")]
        receipt = run_probe(run_id, case, base_dir=base_dir) if execute else read_receipt(run_id, ac_id)
        sha_mismatch = False
        for item in case.get("cases") or []:
            name = str(item.get("case") or "")
            expected = str(item.get("sha256") or "")
            if not name:
                continue
            actual, missing = _case_sha(name, root)
            if missing or actual != expected:
                sha_mismatch = True
                break
        missing_registered: list[str] = []
        if execute and registered:
            parsed = junit.parse_junit(
                receipt_dir(run_id) / ".junit" / ac_id / "junit.xml")
            if parsed.get("ok"):
                missing_registered = [
                    name for name in registered
                    if junit.status_of(parsed, name) is None
                ]
        rows.append({
            "ac_id": ac_id,
            "required": bool(case.get("required")),
            "title": str(case.get("title") or ""),
            "mapped": bool(probe.get("cmd") and registered),
            "registered_cases": registered,
            "missing_registered": missing_registered,
            "probe": probe,
            "receipt": receipt,
            "status": str((receipt or {}).get("status") or _NOT_RUN),
            "exit_code": (receipt or {}).get("exit_code"),
            "expect_exit": int(probe.get("expect_exit") or 0),
            "runs": 1 if receipt else 0,
            "consistent": bool(receipt),
            "collected": int((receipt or {}).get("collected") or 0),
            "skipped": int((receipt or {}).get("skipped") or 0),
            "sha_mismatch": sha_mismatch,
            "counted_as_passed": False,
            # 风险是 run 级指标；挂到第一行，避免每条 AC 重复扣分。
            "policy_denied": boundary_denials if not rows else 0,
            "undeclared_deps": 0,
            "timeouts": 1 if (receipt or {}).get("timed_out") else 0,
        })
    return {"run_id": run_id, "execute": execute, "rows": rows}
