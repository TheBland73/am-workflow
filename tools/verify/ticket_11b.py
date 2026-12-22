#!/usr/bin/env python3
"""#11b 验收：门探针的 cwd 与判定语义。

运行：uv run python tools/verify/ticket_11b.py
验收口径见 BACKLOG.json #11b：coding 票的门在干净 worktree 内执行，
探针只能查该 worktree 里真实存在的产物（spec-orchestrator §4.5 第 5 步）。

未实现时必须是以 AssertionError 失败，不得是语法错误。
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_IMPORT_ERROR: Exception | None = None
try:
    from se.config import load_config
    from se.orchestrator import Orchestrator
    from se.probe import ProbeRunner
    from se.runtime import PlanningExecutor
except Exception as exc:  # noqa: BLE001 - 未实现时统一转成断言失败
    _IMPORT_ERROR = exc
    load_config = None
    Orchestrator = None
    ProbeRunner = None
    PlanningExecutor = None

assert None not in (load_config, Orchestrator, ProbeRunner, PlanningExecutor), (
    f"#11b 未实现：公开入口不可用：{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}"
)
# 断言：公开入口可从包根导入；依据：acceptance 1 / 4

TC = "TC-01"
TICKET_BASE: dict[str, Any] = {
    "task_id": "T1.1",
    "attempt_no": 1,
    "node_id": "N_code",
    "kind": "coding",
    "role": "coder",
    "executor": "cli",
    "anchors": {"test_cases": [TC]},
}
ENVELOPE: dict[str, Any] = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "diff", "ref": "src/app.py", "summary": "created app"}],
    "payload": {"summary": "stub"},
    "self_report": "stub",
}

#: The ticket's real artifact: T1.1's ``allowed-files`` entry (see P-TASK).
SOURCE_PROBE = "import pathlib, sys; sys.exit(0 if pathlib.Path('src/app.py').is_file() else 1)"
#: The counterexample probe: ``state.json`` lives in the run dir, never a worktree.
STATE_PROBE = "import pathlib, sys; sys.exit(0 if pathlib.Path('state.json').is_file() else 1)"
#: Deploy marker proves which directory the gate actually ran in.
MARKER_DEPLOY = (
    "import pathlib; pathlib.Path('gate-marker.txt').write_text('ran', encoding='utf-8')"
)


class _EnvelopeExecutor:
    """Return a valid envelope; the verdict under test comes from the gate."""

    def run(self, ticket: Mapping[str, Any], run_dir: Path) -> Mapping[str, Any]:
        del ticket, run_dir
        return {"returncode": 0, "pid": None, "result": dict(ENVELOPE)}


def _command(code: str) -> str:
    return f'"{sys.executable}" -c "{code}"'


def _write_test_md(run_dir: Path, *, deploy: str, probe: str) -> None:
    artifacts = run_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "test.md").write_text(
        "### TC-01\n\n"
        "requirement: REQ-01\n"
        "preconditions: none\n"
        "input: none\n"
        "expected: observable\n"
        f"deploy_cmd: {deploy}\n"
        f"probe_cmd: {probe}\n",
        encoding="utf-8",
    )


def _start_run(tmp: Path, worktree: Path) -> tuple[Any, Path]:
    """Seed one coding ticket whose gate belongs to ``worktree``."""
    orchestrator = Orchestrator(
        tmp / "runs",
        config=load_config(tmp / "missing.toml"),
        executor=_EnvelopeExecutor(),
        probe=ProbeRunner(),
    )
    ticket = dict(TICKET_BASE, id="T1.1-a1-N_code", worktree=str(worktree))
    return orchestrator, orchestrator.start("gate-probe", tickets=[ticket])


def _outcome(run_dir: Path) -> str:
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    return str(state["tasks"][0]["attempts"][0]["outcome"])


def _counterexamples() -> None:
    """Reproduce both failure modes with real subprocesses (acceptance 2 / 3)."""
    root = Path(tempfile.mkdtemp(prefix="se-verify-11b-cx-"))
    run_dir, worktree = root / "run", root / "worktree"
    (run_dir / "artifacts").mkdir(parents=True)
    worktree.mkdir()
    # state.json exists in the run dir from run start: the vacuous-truth source.
    (run_dir / "state.json").write_text("{}", encoding="utf-8")
    _write_test_md(run_dir, deploy=_command("raise SystemExit(0)"), probe=_command(STATE_PROBE))
    ticket = {"id": "T1.1-a1-N_gate", "task_id": "T1.1", "anchors": {"test_cases": [TC]}}

    in_worktree = ProbeRunner(timeout_s=30.0, cwd=worktree).run(ticket, run_dir)
    assert in_worktree != 0, (
        f"反例一未复现：state.json 探针在 worktree 内返回 {in_worktree}，期望非 0"
    )
    # 断言：`Path('state.json').is_file()` 在 worktree 内恒假；依据：acceptance 2

    in_run_dir = ProbeRunner(timeout_s=30.0).run(ticket, run_dir)
    assert in_run_dir == 0, (
        f"反例二未复现：state.json 探针在 run 目录返回 {in_run_dir}，期望 0（恒真）"
    )
    # 断言：退回 run 目录时 state.json 探针恒真；依据：acceptance 3


def _planning_no_longer_emits_the_old_probe() -> None:
    """The generated test.md must target the ticket's real artifact (acceptance 2)."""
    root = Path(tempfile.mkdtemp(prefix="se-verify-11b-plan-"))
    document = PlanningExecutor().run({"task_id": "P-TEST"}, root)["result"]["payload"]["document"]
    probe_line = next(
        (line for line in document.splitlines() if line.startswith("probe_cmd:")), None
    )
    assert probe_line is not None, "P-TEST 未生成 probe_cmd"
    assert "state.json" not in probe_line, f"P-TEST 仍生成 state.json 探针：{probe_line}"
    assert "src/app.py" in probe_line, f"P-TEST 探针未绑定真实产物：{probe_line}"
    # 断言：规划模板不再生成反例一探针，改查 worktree 真实产物；依据：acceptance 2 / 4

    task_document = PlanningExecutor().run({"task_id": "P-TASK"}, root)["result"]["payload"][
        "document"
    ]
    assert "allowed-files: src/app.py" in task_document, "P-TASK 的白名单与探针所指产物不一致"
    # 断言：探针检查的文件确在该票白名单内；依据：acceptance 4


def _gate_runs_in_the_worktree() -> None:
    """Missing artifact -> FAIL_GATE; present artifact -> PASS (acceptance 1 / 4)."""
    missing_root = Path(tempfile.mkdtemp(prefix="se-verify-11b-missing-"))
    missing_worktree = missing_root / "worktree"
    missing_worktree.mkdir()
    orchestrator, run_dir = _start_run(missing_root, missing_worktree)
    _write_test_md(run_dir, deploy=_command(MARKER_DEPLOY), probe=_command(SOURCE_PROBE))
    missing = orchestrator.run_once()
    assert missing is not None, "run_once 未返回结果"
    assert missing["status"] == "DONE", f"票状态 {missing['status']}，期望 DONE"
    assert missing["error"] == "probe exit 1", (
        f"探针失败原因 {missing['error']!r}，期望 'probe exit 1'"
    )
    assert _outcome(run_dir) == "FAIL_GATE", f"尝试结果 {_outcome(run_dir)}，期望 FAIL_GATE"
    # 断言：worktree 中产物缺失时门失败；依据：acceptance 4

    # state.json 在 run 目录存在；若探针退回 run 目录就会恒真，因此这里失败同时
    # 证明门没有在 run 目录执行、也没有因恒真而通过。
    assert (run_dir / "state.json").is_file(), "run 目录缺少 state.json，反例二失去意义"
    assert (missing_worktree / "gate-marker.txt").is_file(), "deploy_cmd 未在 worktree 内执行"
    assert not (run_dir / "gate-marker.txt").exists(), "deploy_cmd 在 run 目录执行了"
    # 断言：探针的 cwd 是 worktree、不在 run 目录执行；依据：acceptance 3

    present_root = Path(tempfile.mkdtemp(prefix="se-verify-11b-present-"))
    present_worktree = present_root / "worktree"
    (present_worktree / "src").mkdir(parents=True)
    (present_worktree / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    orchestrator, run_dir = _start_run(present_root, present_worktree)
    _write_test_md(run_dir, deploy=_command(MARKER_DEPLOY), probe=_command(SOURCE_PROBE))
    present = orchestrator.run_once()
    assert present is not None, "run_once 未返回结果"
    assert present["status"] == "DONE", f"票状态 {present['status']}，期望 DONE"
    assert present["error"] is None, f"门意外失败：{present['error']!r}"
    assert _outcome(run_dir) == "PASS", f"尝试结果 {_outcome(run_dir)}，期望 PASS"
    # 断言：worktree 中产物存在时门通过；依据：acceptance 4

    assert (present_worktree / "gate-marker.txt").is_file(), "deploy_cmd 未在 worktree 内执行"
    assert not (run_dir / "gate-marker.txt").exists(), "deploy_cmd 在 run 目录执行了"
    # 断言：门在 worktree 内执行；依据：acceptance 1


def _missing_worktree_fails_closed() -> None:
    """A coding gate with no worktree must not fall back to the run directory.

    The injected probe defaults to the run directory, where ``state.json`` exists
    from run start.  Falling back would make counterexample two real again, so a
    coding ticket without a declared worktree has to fail the gate before any
    command runs (acceptance 3).
    """
    root = Path(tempfile.mkdtemp(prefix="se-verify-11b-nowt-"))
    orchestrator = Orchestrator(
        root / "runs",
        config=load_config(root / "missing.toml"),
        executor=_EnvelopeExecutor(),
        probe=ProbeRunner(),
    )
    run_dir = orchestrator.start(
        "gate-probe-no-worktree", tickets=[dict(TICKET_BASE, id="T1.1-a1-N_nowt")]
    )
    # The state.json probe is the one that would pass vacuously in the run dir.
    _write_test_md(run_dir, deploy=_command(MARKER_DEPLOY), probe=_command(STATE_PROBE))
    result = orchestrator.run_once()
    assert result is not None, "run_once 未返回结果"
    assert result["status"] == "DONE", f"票状态 {result['status']}，期望 DONE"
    assert result["error"] == "probe exit 1", f"无 worktree 的门未 fail-closed：{result['error']!r}"
    assert _outcome(run_dir) == "FAIL_GATE", f"尝试结果 {_outcome(run_dir)}，期望 FAIL_GATE"
    # state.json 在 run 目录存在；若实现回退到 run 目录，这个探针会恒真通过。
    assert (run_dir / "state.json").is_file(), "run 目录缺少 state.json，反例二失去意义"
    assert not (run_dir / "gate-marker.txt").exists(), "无 worktree 时 deploy_cmd 仍在 run 目录执行"
    # 断言：coding 票无 worktree 时门 fail-closed，不回退 run 目录；依据：acceptance 3


def main() -> int:
    _counterexamples()
    _planning_no_longer_emits_the_old_probe()
    _gate_runs_in_the_worktree()
    _missing_worktree_fails_closed()
    print("OK FAIL_GATE PASS worktree-not-run-dir fail-closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
