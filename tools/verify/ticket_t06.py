"""Independent, fixture-driven verification for T06 acceptance hardening.

Run from the T06 worktree:
    uv run python tools/verify/ticket_t06.py

The script uses only the public ``se.acceptance`` API, creates isolated temporary
fake projects, and writes its raw transcript to the ticket evidence log.
"""

from __future__ import annotations

import json
import sys
import tempfile
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

sys.dont_write_bytecode = True
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

WORKTREE = Path(__file__).resolve().parents[2]
SRC = WORKTREE / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import se.acceptance as acceptance_module  # noqa: E402
from se.acceptance import (  # noqa: E402
    AcceptanceError,
    freeze_contract,
    revise_contract,
    run_acceptance,
    verify_contract,
)

PROJECT_ROOT = WORKTREE.parents[2]
LOG_PATH = PROJECT_ROOT / ".se" / "ctx" / "chain-hardening" / "T06" / "independent-verifier.log"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _runtime_probe(script: str, args: tuple[str, ...], expected: str) -> str:
    quoted = ", ".join(f"'{arg}'" for arg in args)
    code = (
        "import subprocess, sys; "
        f"r = subprocess.run([sys.executable, '{script}', {quoted}], "
        "capture_output=True, text=True); "
        "actual = r.stdout.strip(); print('actual=' + repr(actual)); "
        f"sys.exit(0 if r.returncode == 0 and actual == '{expected}' else 1)"
    )
    return f'python -c "{code}"'


STATIC_PEEK_PROBE = (
    'python -c "from pathlib import Path; '
    "assert 'int(args[1]) + int(args[2])' in Path('calc.py').read_text()\""
)
CALC_DEPLOY = "python deploy.py"
CALC_PROBE = _runtime_probe("calc.py", ("add", "2", "3"), "5")
CALC_SUM_LINE = "    print(int(args[1]) + int(args[2]))\n"
CALC_MUTATED_LINE = "    print(int(args[1]) - int(args[2]))\n"

CALC_SOURCE = """from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]
    if len(args) != 3 or args[0] != "add":
        print("usage: calc.py add A B", file=sys.stderr)
        return 2
    marker = Path("runtime.json")
    if not marker.is_file():
        print("not deployed", file=sys.stderr)
        return 3
    deployed = json.loads(marker.read_text(encoding="utf-8"))
    if deployed.get("version") != "calc-1":
        print("wrong deployment", file=sys.stderr)
        return 4
    print(int(args[1]) + int(args[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""

DEPLOY_CALC_SOURCE = """import json
from pathlib import Path

Path("runtime.json").write_text(
    json.dumps({"version": "calc-1"}), encoding="utf-8"
)
print("deployed calc-1")
"""

LEDGER_SOURCE = """from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--amount", type=int, required=True)
parser.add_argument("--fee", type=int, required=True)
parser.add_argument("--currency", required=True)
args = parser.parse_args()
marker = Path("ledger-deployed.json")
if not marker.is_file():
    print("not deployed", file=sys.stderr)
    raise SystemExit(3)
deployed = json.loads(marker.read_text(encoding="utf-8"))
if deployed.get("version") != "ledger-1":
    print("wrong deployment", file=sys.stderr)
    raise SystemExit(4)
net_cents = args.amount - args.fee
print(f"{args.currency.upper()} {net_cents / 100:.2f}")
"""

DEPLOY_LEDGER_SOURCE = """import json
from pathlib import Path

Path("ledger-deployed.json").write_text(
    json.dumps({"version": "ledger-1"}), encoding="utf-8"
)
print("deployed ledger-1")
"""

LEDGER_VERIFY_SOURCE = """from __future__ import annotations

import subprocess
import sys

result = subprocess.run(
    [sys.executable, "ledger.py", "--amount", "1250", "--fee", "30", "--currency", "usd"],
    capture_output=True,
    text=True,
)
actual = result.stdout.strip()
print(f"ledger probe observed: {actual!r}")
if result.returncode != 0:
    print(f"ledger exit code: {result.returncode}", file=sys.stderr)
    raise SystemExit(1)
raise SystemExit(0 if actual == "USD 12.20" else 1)
"""


def _case(
    tc_id: str,
    *,
    requirement: str = "REQ-01",
    preconditions: str = "独立临时工作树已部署",
    input_text: str = "向假项目 CLI 提供确定性输入",
    expected: str = "stdout 5",
    deploy_cmd: str = CALC_DEPLOY,
    probe_cmd: str = CALC_PROBE,
) -> str:
    return "\n".join(
        [
            f"### {tc_id}",
            "",
            f"requirement: {requirement}",
            f"preconditions: {preconditions}",
            f"input: {input_text}",
            f"expected: {expected}",
            f"deploy_cmd: {deploy_cmd}",
            f"probe_cmd: {probe_cmd}",
            "",
        ]
    )


@dataclass
class Fixture:
    run_dir: Path
    worktree: Path
    tasks: list[dict[str, Any]]


def _calc_fixture(
    base: Path,
    name: str,
    *,
    test_text: str | None = None,
    task_cases: list[str] | None = None,
) -> Fixture:
    root = base / name
    run_dir = root / "run"
    worktree = root / "worktree"
    _write(
        run_dir / "artifacts" / "test.md",
        test_text if test_text is not None else _case("TC-CALC-01"),
    )
    _write(worktree / "calc.py", CALC_SOURCE)
    _write(worktree / "deploy.py", DEPLOY_CALC_SOURCE)
    tasks = [
        {
            "id": "CALC-1",
            "kind": "coding",
            "anchors": {
                "design_section": "6",
                "test_cases": list(task_cases or ["TC-CALC-01"]),
            },
        }
    ]
    return Fixture(run_dir, worktree, tasks)


def _ledger_fixture(base: Path) -> tuple[Fixture, Path]:
    root = base / "ledger-protected"
    run_dir = root / "run"
    worktree = root / "worktree"
    project = root / "project"
    test_text = _case(
        "TC-LEDGER-01",
        requirement="REQ-LEDGER-01",
        expected="stdout USD 12.20",
        deploy_cmd="python deploy_ledger.py",
        probe_cmd="python tests/verify_ledger.py",
    )
    _write(run_dir / "artifacts" / "test.md", test_text)
    _write(worktree / "ledger.py", LEDGER_SOURCE)
    _write(worktree / "deploy_ledger.py", DEPLOY_LEDGER_SOURCE)
    _write(worktree / "tests" / "verify_ledger.py", LEDGER_VERIFY_SOURCE)
    _write(project / "tests" / "verify_ledger.py", LEDGER_VERIFY_SOURCE)
    tasks = [
        {
            "id": "LEDGER-1",
            "kind": "coding",
            "anchors": {"design_section": "6", "test_cases": ["TC-LEDGER-01"]},
        }
    ]
    return Fixture(run_dir, worktree, tasks), project


class Checks:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, condition: bool, message: str) -> None:
        if not condition:
            raise AssertionError(f"CHECK FAILED: {message}")
        self.passed += 1
        print(f"[PASS #{self.passed}] {message}")


def _expect_error(
    checks: Checks,
    label: str,
    call: Callable[[], Any],
    fragment: str,
) -> str:
    try:
        call()
    except AcceptanceError as exc:
        message = str(exc)
        print(f"RAW {label} -> AcceptanceError: {message}")
        checks.ok(fragment in message, f"{label} rejected with diagnostic containing {fragment!r}")
        return message
    raise AssertionError(f"{label}: expected AcceptanceError but call succeeded")


def _raw_verdict(label: str, verdict: dict[str, Any]) -> None:
    print(f"RAW {label}: {json.dumps(verdict, ensure_ascii=False, sort_keys=True)}")


def _evidence(run_dir: Path, verdict: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    item = verdict["items"][0]
    path = run_dir / item["evidence"]
    return path, json.loads(_read(path))


def run_checks(checks: Checks, base: Path) -> None:
    # ------------------------------------------------------------------
    print("\n=== 1. 非实现者冻结边界（calc 假项目）===")
    calc = _calc_fixture(base, "calc-core")
    contract_path = calc.run_dir / "acceptance" / "contract.json"
    revisions_path = calc.run_dir / "acceptance" / "revisions.jsonl"

    for role in ("coder", "fixer", "implementer"):
        _expect_error(
            checks,
            f"freeze(author={role})",
            lambda role=role: freeze_contract(calc.run_dir, calc.tasks, author=role),
            "must not author",
        )
    _expect_error(
        checks,
        "freeze(author=reviewer)",
        lambda: freeze_contract(calc.run_dir, calc.tasks, author="reviewer"),
        "only the non-implementing tester",
    )
    checks.ok(
        not contract_path.exists() and not revisions_path.exists(),
        "rejected freezes left no contract.json and no revision ledger",
    )

    contract, pointer = freeze_contract(calc.run_dir, calc.tasks, author="tester")
    print("RAW tester freeze pointer: " + json.dumps(pointer, ensure_ascii=False, sort_keys=True))
    print("RAW contract.json: " + json.dumps(contract, ensure_ascii=False, sort_keys=True))
    checks.ok(
        contract["frozen"] is True
        and contract["generated_by_role"] == "tester"
        and contract["source"] == "artifacts/test.md",
        "tester froze contract with frozen=true and generated_by_role=tester",
    )
    checks.ok(
        contract["items"][0]["verification_mode"] == "runtime"
        and len(contract["items"][0]["command_sha256"]) == 64,
        "TC is classified as runtime and carries a command SHA-256",
    )
    initial_audit = _read(revisions_path)
    print("RAW revisions.jsonl after freeze:\n" + initial_audit.rstrip())
    checks.ok(
        len(initial_audit.splitlines()) == 1 and '"author": "tester"' in initial_audit,
        "freeze wrote one tester-authored initial audit record",
    )

    frozen_contract_bytes = contract_path.read_bytes()
    frozen_test_bytes = (calc.run_dir / "artifacts" / "test.md").read_bytes()
    for role in ("coder", "fixer", "implementer"):
        _expect_error(
            checks,
            f"post-freeze freeze(author={role})",
            lambda role=role: freeze_contract(calc.run_dir, calc.tasks, author=role),
            "must not author",
        )
    checks.ok(
        contract_path.read_bytes() == frozen_contract_bytes
        and (calc.run_dir / "artifacts" / "test.md").read_bytes() == frozen_test_bytes,
        "post-freeze implementer attempts left contract and test.md byte-identical",
    )

    # ------------------------------------------------------------------
    print("\n=== 2. 真实探针全绿与原始证据（calc 假项目）===")
    ticket_1 = {"id": "CALC-1-a1-N_code", "attempt_no": 1, "worktree": str(calc.worktree)}
    green = run_acceptance(
        calc.run_dir, {"acceptance": pointer}, {"id": "CALC-1"}, ticket_1, timeout_s=30
    )
    _raw_verdict("green verdict", green)
    checks.ok(green["passed"] is True and green["reason"] is None, "real deploy+probe returns PASS")
    evidence_path, green_evidence = _evidence(calc.run_dir, green)
    print(
        "RAW green evidence.json: " + json.dumps(green_evidence, ensure_ascii=False, sort_keys=True)
    )
    checks.ok(
        evidence_path.is_file()
        and green_evidence["passed"] is True
        and green_evidence["exit_code"] == 0,
        "green verdict points to persisted passing evidence.json",
    )
    checks.ok(
        green_evidence["deploy_cmd"] == CALC_DEPLOY
        and green_evidence["probe_cmd"] == CALC_PROBE
        and green_evidence["recorded_by"].startswith("acceptance verifier"),
        "evidence records exact deploy/probe commands and independent verifier provenance",
    )
    runner = green_evidence["runner"]
    commands = runner["commands"]
    checks.ok(
        runner["status"] == "passed"
        and runner["exit_code"] == 0
        and [entry["stage"] for entry in commands] == ["deploy", "probe"]
        and all(entry["status"] == "passed" and entry["raw_exit_code"] == 0 for entry in commands),
        "runner executed deploy then probe, both with raw exit code 0",
    )
    probe_stdout_path = Path(commands[-1]["stdout_log"])
    probe_stdout = _read(probe_stdout_path)
    print("RAW green probe stdout.log:\n" + probe_stdout.rstrip())
    checks.ok(
        probe_stdout_path.is_file() and "actual='5'" in probe_stdout,
        "real probe log captured runtime stdout actual='5'",
    )

    # ------------------------------------------------------------------
    print("\n=== 3. 错误行为红 -> 还原绿（calc 假项目）===")
    original_calc = _read(calc.worktree / "calc.py")
    mutated_calc = original_calc.replace(CALC_SUM_LINE, CALC_MUTATED_LINE)
    checks.ok(mutated_calc != original_calc, "fixture mutation changed add to subtract")
    _write(calc.worktree / "calc.py", mutated_calc)
    ticket_2 = {"id": "CALC-1-a2-N_fix", "attempt_no": 2, "worktree": str(calc.worktree)}
    red = run_acceptance(
        calc.run_dir, {"acceptance": pointer}, {"id": "CALC-1"}, ticket_2, timeout_s=30
    )
    _raw_verdict("red verdict", red)
    checks.ok(
        red["passed"] is False and "TC-CALC-01" in red["reason"],
        "wrong production behavior makes the real probe red with TC id in reason",
    )
    red_evidence_path, red_evidence = _evidence(calc.run_dir, red)
    print("RAW red evidence.json: " + json.dumps(red_evidence, ensure_ascii=False, sort_keys=True))
    commands = red_evidence["runner"]["commands"]
    red_stdout = _read(Path(commands[-1]["stdout_log"]))
    print("RAW red probe stdout.log:\n" + red_stdout.rstrip())
    checks.ok(
        red_evidence_path.is_file()
        and red_evidence["passed"] is False
        and red_evidence["exit_code"] != 0
        and red_evidence["runner"]["status"] == "nonzero"
        and commands[-1]["raw_exit_code"] == 1,
        "red evidence persists nonzero probe exit code and runner status",
    )
    checks.ok(
        "actual='-1'" in red_stdout,
        "red raw stdout log records the wrong runtime output actual='-1'",
    )

    _write(calc.worktree / "calc.py", original_calc)
    ticket_3 = {"id": "CALC-1-a3-N_fix", "attempt_no": 3, "worktree": str(calc.worktree)}
    restored = run_acceptance(
        calc.run_dir, {"acceptance": pointer}, {"id": "CALC-1"}, ticket_3, timeout_s=30
    )
    _raw_verdict("restored verdict", restored)
    checks.ok(
        restored["passed"] is True and restored["evidence"] != red["evidence"],
        "restoring production behavior turns the same acceptance green with new evidence",
    )
    _, restored_evidence = _evidence(calc.run_dir, restored)
    restored_stdout = _read(Path(restored_evidence["runner"]["commands"][-1]["stdout_log"]))
    checks.ok("actual='5'" in restored_stdout, "restored probe log again captures actual='5'")

    # ------------------------------------------------------------------
    print("\n=== 4. 冻结 test.md 篡改拒绝与还原（calc 假项目）===")
    test_path = calc.run_dir / "artifacts" / "test.md"
    original_test = _read(test_path)
    tampered_test = _case(
        "TC-CALC-01",
        expected="源码包含加法表达式",
        probe_cmd=STATIC_PEEK_PROBE,
    )
    _write(test_path, tampered_test)
    _expect_error(
        checks,
        "verify_contract(test.md tampered)",
        lambda: verify_contract(calc.run_dir, {"acceptance": pointer}, worktree=calc.worktree),
        "frozen verification document changed",
    )
    ticket_99 = {"id": "CALC-1-a99-N_fix", "attempt_no": 99, "worktree": str(calc.worktree)}
    tampered_verdict = run_acceptance(
        calc.run_dir, {"acceptance": pointer}, {"id": "CALC-1"}, ticket_99, timeout_s=30
    )
    _raw_verdict("tampered test.md verdict", tampered_verdict)
    checks.ok(
        tampered_verdict["passed"] is False
        and "frozen verification document changed" in tampered_verdict["reason"]
        and "sha256 mismatch" in tampered_verdict["reason"],
        "implementation-side rewrite of frozen test.md is refused with sha256 mismatch",
    )
    checks.ok(
        not (calc.run_dir / "acceptance" / "evidence" / "CALC-1" / "a99").exists(),
        "refused test.md tamper wrote no evidence directory",
    )
    _write(test_path, original_test)
    checks.ok(
        verify_contract(calc.run_dir, {"acceptance": pointer}, worktree=calc.worktree) is not None,
        "restoring original test.md makes verify_contract pass again",
    )
    ticket_4 = {"id": "CALC-1-a4-N_fix", "attempt_no": 4, "worktree": str(calc.worktree)}
    after_restore = run_acceptance(
        calc.run_dir, {"acceptance": pointer}, {"id": "CALC-1"}, ticket_4, timeout_s=30
    )
    checks.ok(after_restore["passed"] is True, "restored frozen test.md runs green again")

    # ------------------------------------------------------------------
    print("\n=== 5. 静态/占位/漏项拒绝（独立负例夹具）===")
    static_fx = _calc_fixture(
        base,
        "neg-static",
        test_text=_case("TC-CALC-01", expected="源码包含加法表达式", probe_cmd=STATIC_PEEK_PROBE),
    )
    _expect_error(
        checks,
        "freeze(static inline source probe)",
        lambda: freeze_contract(static_fx.run_dir, static_fx.tasks, author="tester"),
        "static-only",
    )
    checks.ok(
        not (static_fx.run_dir / "acceptance" / "contract.json").exists()
        and not (static_fx.run_dir / "acceptance" / "revisions.jsonl").exists(),
        "static-only probe left no contract and no revision ledger",
    )

    for index, placeholder in enumerate(("代码已实现", "TODO fill real check"), start=1):
        placeholder_fx = _calc_fixture(
            base,
            f"neg-placeholder-{index}",
            test_text=_case("TC-CALC-01", expected=placeholder),
        )
        _expect_error(
            checks,
            f"freeze(placeholder expected={placeholder!r})",
            lambda fx=placeholder_fx: freeze_contract(fx.run_dir, fx.tasks, author="tester"),
            "placeholder or unprovable 'expected'",
        )
        checks.ok(
            not (placeholder_fx.run_dir / "acceptance" / "contract.json").exists(),
            f"placeholder expected {placeholder!r} left no contract",
        )

    unmapped_text = _case("TC-CALC-01") + "\n" + _case("TC-CALC-02", requirement="REQ-02")
    unmapped_fx = _calc_fixture(base, "neg-unmapped", test_text=unmapped_text)
    _expect_error(
        checks,
        "freeze(unmapped TC-CALC-02)",
        lambda: freeze_contract(unmapped_fx.run_dir, unmapped_fx.tasks, author="tester"),
        "unmapped TC items ['TC-CALC-02']",
    )
    checks.ok(
        not (unmapped_fx.run_dir / "acceptance" / "contract.json").exists(),
        "unmapped TC left no contract",
    )

    missing_text = _case("TC-CALC-01") + "\n### TC-CALC-02\n\nrequirement: REQ-02\n"
    missing_fx = _calc_fixture(
        base,
        "neg-missing-field",
        test_text=missing_text,
        task_cases=["TC-CALC-01", "TC-CALC-02"],
    )
    _expect_error(
        checks,
        "freeze(TC-CALC-02 missing fields)",
        lambda: freeze_contract(missing_fx.run_dir, missing_fx.tasks, author="tester"),
        "TC-CALC-02: missing acceptance field preconditions",
    )
    checks.ok(
        not (missing_fx.run_dir / "acceptance" / "contract.json").exists(),
        "missing acceptance field left no contract",
    )

    # ------------------------------------------------------------------
    print("\n=== 6. 受保护验证脚本篡改拒绝与还原（ledger 假项目）===")
    ledger, project = _ledger_fixture(base)
    ledger_contract, ledger_pointer = freeze_contract(
        ledger.run_dir, ledger.tasks, author="tester", project_root=project
    )
    print(
        "RAW protected_files: "
        + json.dumps(ledger_contract["protected_files"], ensure_ascii=False, sort_keys=True)
    )
    checks.ok(
        "tests/verify_ledger.py" in ledger_contract["protected_files"]
        and len(ledger_contract["protected_files"]["tests/verify_ledger.py"]) == 64,
        "freeze captured SHA-256 of the referenced tests/verify_ledger.py script",
    )

    ledger_script_path = ledger.worktree / "tests" / "verify_ledger.py"
    _write(ledger_script_path, "print('masked')\n")
    _expect_error(
        checks,
        "verify_contract(protected script tampered)",
        lambda: verify_contract(
            ledger.run_dir, {"acceptance": ledger_pointer}, worktree=ledger.worktree
        ),
        "frozen verification file changed by implementation: tests/verify_ledger.py",
    )
    ledger_ticket_1 = {
        "id": "LEDGER-1-a1-N_code",
        "attempt_no": 1,
        "worktree": str(ledger.worktree),
    }
    masked = run_acceptance(
        ledger.run_dir,
        {"acceptance": ledger_pointer},
        {"id": "LEDGER-1"},
        ledger_ticket_1,
        timeout_s=30,
    )
    _raw_verdict("tampered protected script verdict", masked)
    checks.ok(
        masked["passed"] is False
        and "frozen verification file changed by implementation: tests/verify_ledger.py"
        in masked["reason"],
        "tampered protected script is refused with its relative path",
    )
    checks.ok(
        not (ledger.run_dir / "acceptance" / "evidence" / "LEDGER-1" / "a1").exists(),
        "refused protected-script tamper wrote no evidence directory",
    )

    _write(ledger_script_path, LEDGER_VERIFY_SOURCE)
    ledger_ticket_2 = {
        "id": "LEDGER-1-a2-N_fix",
        "attempt_no": 2,
        "worktree": str(ledger.worktree),
    }
    ledger_green = run_acceptance(
        ledger.run_dir,
        {"acceptance": ledger_pointer},
        {"id": "LEDGER-1"},
        ledger_ticket_2,
        timeout_s=30,
    )
    _raw_verdict("restored protected script verdict", ledger_green)
    checks.ok(
        ledger_green["passed"] is True, "restoring protected script makes ledger acceptance green"
    )
    _, ledger_evidence = _evidence(ledger.run_dir, ledger_green)
    ledger_probe_log = _read(Path(ledger_evidence["runner"]["commands"][-1]["stdout_log"]))
    print("RAW ledger probe stdout.log:\n" + ledger_probe_log.rstrip())
    checks.ok(
        "ledger probe observed: 'USD 12.20'" in ledger_probe_log,
        "restored protected script produced real ledger runtime output",
    )

    # ------------------------------------------------------------------
    print("\n=== 7. 非 tester 修订拒绝与 tester 修订留痕（ledger 假项目）===")
    revised_expected = "stdout exact USD 12.20"
    revised_text = "# 需求澄清：输出必须精确为 USD 12.20（含币种与两位小数）\n" + _case(
        "TC-LEDGER-01",
        requirement="REQ-LEDGER-01",
        expected=revised_expected,
        deploy_cmd="python deploy_ledger.py",
        probe_cmd="python tests/verify_ledger.py",
    )
    before_bytes = {
        "test": (ledger.run_dir / "artifacts" / "test.md").read_bytes(),
        "contract": (ledger.run_dir / "acceptance" / "contract.json").read_bytes(),
        "revisions": (ledger.run_dir / "acceptance" / "revisions.jsonl").read_bytes(),
    }
    revision_reason = "需求澄清：输出必须精确包含币种和两位小数"
    for role in ("coder", "fixer", "implementer", "reviewer"):
        _expect_error(
            checks,
            f"revise_contract(revised_by={role})",
            lambda role=role: revise_contract(
                ledger.run_dir,
                {"acceptance": ledger_pointer},
                revised_text,
                revised_by=role,
                reason="尝试降低门槛",
                tasks=ledger.tasks,
                project_root=project,
            ),
            "must not revise",
        )
    checks.ok(
        (ledger.run_dir / "artifacts" / "test.md").read_bytes() == before_bytes["test"]
        and (ledger.run_dir / "acceptance" / "contract.json").read_bytes()
        == before_bytes["contract"]
        and (ledger.run_dir / "acceptance" / "revisions.jsonl").read_bytes()
        == before_bytes["revisions"],
        "rejected non-tester revisions left test.md, contract.json, revisions.jsonl unchanged",
    )

    revised_pointer = revise_contract(
        ledger.run_dir,
        {"acceptance": ledger_pointer},
        revised_text,
        revised_by="tester",
        reason=revision_reason,
        tasks=ledger.tasks,
        project_root=project,
    )
    print(
        "RAW tester revision pointer: "
        + json.dumps(revised_pointer, ensure_ascii=False, sort_keys=True)
    )
    checks.ok(
        revised_pointer["sha256"] != ledger_pointer["sha256"],
        "tester revision produced a new frozen contract SHA-256",
    )
    revised_contract = verify_contract(
        ledger.run_dir, {"acceptance": revised_pointer}, worktree=ledger.worktree
    )
    checks.ok(
        revised_contract["items"][0]["expected"] == revised_expected,
        "verify_contract accepts the tester revision and sees revised expected field",
    )
    _expect_error(
        checks,
        "verify_contract(stale pointer after revision)",
        lambda: verify_contract(
            ledger.run_dir, {"acceptance": ledger_pointer}, worktree=ledger.worktree
        ),
        "frozen acceptance contract sha256 mismatch",
    )

    audit_text = _read(ledger.run_dir / "acceptance" / "revisions.jsonl")
    print("RAW revisions.jsonl after tester revision:\n" + audit_text.rstrip())
    audit_records = [json.loads(line) for line in audit_text.splitlines() if line]
    checks.ok(
        len(audit_records) == 2,
        "revision ledger contains exactly the initial freeze plus one tester revision",
    )
    last_audit = audit_records[-1]
    checks.ok(
        audit_records[0]["revision"] == 1
        and audit_records[0]["author"] == "tester"
        and last_audit["revision"] == 2
        and last_audit["author"] == "tester"
        and last_audit["reason"] == revision_reason,
        "audit record preserves reviser role, revision number, and explicit reason",
    )
    checks.ok(
        last_audit["previous_sha256"] == ledger_pointer["sha256"]
        and last_audit["sha256"] == revised_pointer["sha256"]
        and "TC-LEDGER-01" in last_audit["changed_items"],
        "audit links previous/new contract SHA-256 and records changed TC id",
    )

    ledger_ticket_3 = {
        "id": "LEDGER-1-a3-N_fix",
        "attempt_no": 3,
        "worktree": str(ledger.worktree),
    }
    post_revision = run_acceptance(
        ledger.run_dir,
        {"acceptance": revised_pointer},
        {"id": "LEDGER-1"},
        ledger_ticket_3,
        timeout_s=30,
    )
    _raw_verdict("post-revision verdict", post_revision)
    checks.ok(
        post_revision["passed"] is True, "acceptance runs green with the revised tester pointer"
    )
    _, post_evidence = _evidence(ledger.run_dir, post_revision)
    checks.ok(
        post_evidence["expected"] == revised_expected,
        "post-revision evidence records the revised expected result",
    )


class _Tee:
    def __init__(self, primary: Any, mirror: Any) -> None:
        self._primary = primary
        self._mirror = mirror

    def write(self, data: str) -> int:
        self._primary.write(data)
        self._mirror.write(data)
        return len(data)

    def flush(self) -> None:
        self._primary.flush()
        self._mirror.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary, name)


def main() -> int:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("w", encoding="utf-8", newline="\n") as log:
        original_stdout = sys.stdout
        sys.stdout = _Tee(original_stdout, log)
        try:
            print("T06 independent acceptance verifier")
            print("REPRODUCE_COMMAND: uv run python tools/verify/ticket_t06.py")
            print(f"WORKTREE: {WORKTREE}")
            print(f"PYTHON: {sys.executable} ({sys.version.split()[0]})")
            acceptance_file = Path(acceptance_module.__file__).resolve()
            print(f"ACCEPTANCE_MODULE: {acceptance_file}")
            try:
                acceptance_file.relative_to((WORKTREE / "src").resolve())
            except ValueError as exc:
                raise RuntimeError(
                    f"se.acceptance loaded outside T06 worktree: {acceptance_file}"
                ) from exc
            print(f"LOG_PATH: {LOG_PATH}")

            checks = Checks()
            with tempfile.TemporaryDirectory(prefix="se-t06-verify-") as tmp_name:
                base = Path(tmp_name)
                print(f"TEMP_FIXTURES_ROOT: {base}")
                run_checks(checks, base)
            print("\n=== SUMMARY ===")
            print(f"RESULT: PASS ({checks.passed} checks)")
            print("VERIFIER_EXIT_CODE=0")
            return 0
        except Exception as exc:  # noqa: BLE001 - verifier must persist any failure
            traceback.print_exc(file=sys.stdout)
            print(f"RESULT: FAIL: {type(exc).__name__}: {exc}")
            print("VERIFIER_EXIT_CODE=1")
            return 1
        finally:
            sys.stdout.flush()
            sys.stdout = original_stdout


if __name__ == "__main__":
    raise SystemExit(main())
