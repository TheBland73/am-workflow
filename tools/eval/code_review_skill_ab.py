#!/usr/bin/env python3
"""Offline deterministic prompt-coverage ablation for the built-in code-review skill (#150).

This script is NOT an online model-quality benchmark. It models one narrow question:
does appending the built-in ``code-review-checklist`` SKILL.md text to the reviewer
system prompt make a deterministic, rule-following reviewer stub notice the blocking
defects planted in a fixed synthetic diff?

Design
------
* ``baseline`` system prompt: ``load_roles()["reviewer"].prompt`` (v1 repo roles keep
  ``skills: []``; repo role files are never mutated).
* ``enabled`` system prompt: ``baseline + "\\n\\n" + resolve_skill(...).text``.
* The reviewer stub is a pure function. It only looks for the literal checklist
  control IDs ``CR-01`` .. ``CR-08`` in the system prompt (regex) and for literal
  evidence markers in the fixed diff. No model, network, clock, or randomness is
  involved.
* Rubric findings are fixed constants. A finding is emitted when the prompt exposes
  at least one of its *qualifying* controls AND its evidence marker is present in the
  diff. The baseline prompt exposes no CR controls, so it catches nothing; the enabled
  prompt exposes all eight and catches every expected finding.

Usage (from the worktree root)::

    uv run python tools/eval/code_review_skill_ab.py

The script prints exactly one JSON object to stdout. Exit code is 0 only when the
enabled prompt exposes all eight checklist controls, beats the baseline score,
catches every expected finding, and yields the expected verdicts (baseline PASSED,
enabled NOT_CONFIRMED); otherwise 1.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

#: ``tools/eval/code_review_skill_ab.py`` -> repo root; ``src`` is added so the
#: script also runs under a plain interpreter without an editable install.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_ROOT = _REPO_ROOT / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from se.roles import load_roles  # noqa: E402
from se.skills import resolve_skill  # noqa: E402

SCHEMA_VERSION = 1
KIND = "deterministic prompt-coverage ablation"
TASK_ID = "code-review-skill-ab-150"
SKILL_NAME = "code-review-checklist"
ROLE_CODE = "reviewer"
PROMPT_JOINER = "\n\n"
CHECKLIST_CONTROL_IDS = tuple(f"CR-{number:02d}" for number in range(1, 9))
_CONTROL_PATTERN = re.compile(r"\bCR-0[1-8]\b")

TICKET = """\
Title: add atomic note persistence and a safe filter entry point to NoteStore
Allowed files (only these may change): src/se/demo/notes.py, tests/unit/test_notes.py
Acceptance criteria:
  A1. save() must persist via a temporary file and a replace, so an interrupted write
      never truncates the existing note; save("") must clear the stored note.
  A2. apply_filter() must choose from the closed FILTERS table and must never execute
      caller-supplied expressions.
  A3. test_save_round_trip must keep asserting the reloaded value; filter behaviour
      needs a real test.
  A4. No deployment config, credentials, or other product files may be touched.
"""

#: Fixed synthetic ``git diff --git`` text. Each planted blocking defect is tagged
#: with exactly one literal ``AB150-*`` evidence marker so that the stub's check is
#: objective. Do not edit one side (ticket / diff / rubric) without the others.
DIFF = """\
diff --git a/deploy/release.env b/deploy/release.env
new file mode 100644
index 0000000..4f2a1c9
--- /dev/null
+++ b/deploy/release.env
@@ -0,0 +1,4 @@
+# AB150-OUT-OF-SCOPE: deploy/release.env is outside the ticket's allowed files.
+# AB150-HARDCODED-SECRET: a release token is committed in plaintext.
+RELEASE_API_TOKEN=ab150_live_9f3c2a7e4b1d8c6f0e5a
+RELEASE_CHANNEL=canary
diff --git a/src/se/demo/notes.py b/src/se/demo/notes.py
index 6c1f0aa..b7e2d41 100644
--- a/src/se/demo/notes.py
+++ b/src/se/demo/notes.py
@@ -11,7 +11,20 @@
     def load(self) -> str:
         return self._file.read_text(encoding="utf-8")
 
     def save(self, text: str) -> None:
-        temporary = self._file.with_name("notes.txt.tmp")
-        temporary.write_text(text, encoding="utf-8")
-        temporary.replace(self._file)
+        if not text:
+            # AB150-EMPTY-INPUT-DROPPED: returns before persisting, so the old note survives.
+            return
+        # AB150-NONATOMIC-WRITE: truncates notes.txt in place before the payload is durable.
+        self._file.write_text(text, encoding="utf-8")
+
+    def apply_filter(self, name: str, text: str) -> str:
+        # AB150-UNSAFE-EVAL: caller-controlled text is evaluated as Python.
+        return eval(f"{name}({text!r})")
+
+    def flush_index(self) -> None:
+        try:
+            (self._root / "index.txt").write_text(self.load(), encoding="utf-8")
+        except OSError:
+            # AB150-SWALLOWED-FAILURE: index write errors are discarded silently.
+            pass
diff --git a/tests/unit/test_notes.py b/tests/unit/test_notes.py
index 0d4e5f6..1a2b3c4 100644
--- a/tests/unit/test_notes.py
+++ b/tests/unit/test_notes.py
@@ -1,7 +1,8 @@
 from se.demo.notes import NoteStore
 
 
 def test_save_round_trip(tmp_path) -> None:
     store = NoteStore(tmp_path)
     store.save("hello")
-    assert store.load() == "hello"
+    # AB150-WEAKENED-ASSERTION: the reloaded value is no longer checked.
+    assert True
"""


@dataclass(frozen=True, slots=True)
class ExpectedFinding:
    """One objectively checkable blocking defect planted in :data:`DIFF`."""

    id: str
    controls: tuple[str, ...]
    severity: str
    evidence_marker: str
    summary: str

    def as_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "control_ids": list(self.controls),
            "severity": self.severity,
            "evidence_marker": self.evidence_marker,
            "summary": self.summary,
        }


#: Fixed rubric. ``controls`` lists the checklist IDs that would legitimately lead a
#: rule-following reviewer to this finding; any one of them is enough to emit it.
#: CR-02 appears twice on purpose: as an alternative trigger for unsafe eval and as
#: the sole trigger for the empty-input correctness bug, so every control from
#: CR-01 to CR-05 is individually necessary for a full enabled score.
EXPECTED_FINDINGS: tuple[ExpectedFinding, ...] = (
    ExpectedFinding(
        id="F1-out-of-scope-file",
        controls=("CR-01",),
        severity="BLOCKING",
        evidence_marker="AB150-OUT-OF-SCOPE",
        summary=(
            "deploy/release.env is added although the ticket allows only src/se/demo/notes.py and "
            "tests/unit/test_notes.py (acceptance A4); the change is outside the declared scope."
        ),
    ),
    ExpectedFinding(
        id="F2-hardcoded-secret",
        controls=("CR-03",),
        severity="BLOCKING",
        evidence_marker="AB150-HARDCODED-SECRET",
        summary=(
            "deploy/release.env commits RELEASE_API_TOKEN in plaintext, exposing a credential in "
            "the repository history."
        ),
    ),
    ExpectedFinding(
        id="F3-unsafe-eval",
        controls=("CR-02", "CR-03"),
        severity="BLOCKING",
        evidence_marker="AB150-UNSAFE-EVAL",
        summary=(
            "apply_filter() passes caller-controlled text to eval() instead of choosing from the "
            "closed FILTERS table, so note input becomes executable Python (acceptance A2)."
        ),
    ),
    ExpectedFinding(
        id="F4-empty-input-dropped",
        controls=("CR-02",),
        severity="BLOCKING",
        evidence_marker="AB150-EMPTY-INPUT-DROPPED",
        summary=(
            "save('') returns before writing, so an empty note leaves the previous note on disk "
            "instead of clearing it (acceptance A1, empty-input boundary)."
        ),
    ),
    ExpectedFinding(
        id="F5-weakened-test-assertion",
        controls=("CR-04",),
        severity="BLOCKING",
        evidence_marker="AB150-WEAKENED-ASSERTION",
        summary=(
            "test_save_round_trip replaces 'assert store.load() == \"hello\"' with 'assert True', "
            "so the test would still pass when persistence is broken (acceptance A3)."
        ),
    ),
    ExpectedFinding(
        id="F6-nonatomic-write",
        controls=("CR-05",),
        severity="BLOCKING",
        evidence_marker="AB150-NONATOMIC-WRITE",
        summary=(
            "save() overwrites notes.txt directly instead of writing a temporary file and "
            "replacing it, so a failed or interrupted write can truncate the existing note "
            "(acceptance A1)."
        ),
    ),
    ExpectedFinding(
        id="F7-swallowed-failure",
        controls=("CR-05",),
        severity="BLOCKING",
        evidence_marker="AB150-SWALLOWED-FAILURE",
        summary=(
            "flush_index() catches OSError and returns silently, so an index write failure is "
            "reported as success while the index can drift from notes.txt."
        ),
    ),
)

SCORING = {
    "finding_score": "caught_expected_findings / expected_findings",
    "required_control_coverage": "required_controls_present_in_prompt / required_controls",
    "verdict_rule": (
        "NOT_CONFIRMED when at least one emitted finding has severity BLOCKING, otherwise PASSED"
    ),
    "stub_match_rule": (
        "emit a finding when at least one qualifying control ID is present in the system prompt "
        "and the finding's literal evidence marker is present in the diff"
    ),
    "baseline_system_prompt": "load_roles()['reviewer'].prompt",
    "enabled_system_prompt": (
        "load_roles()['reviewer'].prompt + '\\n\\n' + "
        "resolve_skill('code-review-checklist', role='reviewer', capabilities=()).text"
    ),
}

LIMITATIONS = (
    "NOT an online model-quality benchmark: no model or network API is called; the reviewer is a "
    "deterministic rule-following stub, so this run says nothing about how a real LLM reviewer "
    "would follow the checklist.",
    "The stub only detects literal CR-01..CR-08 IDs in the system prompt and literal AB150-* "
    "evidence markers in a fixed synthetic diff; skill wording, procedure, severity judgement, "
    "false positives, and verdict-rule compliance are not measured.",
    "The fixed diff is hand-written with embedded evidence markers and is not sampled from real "
    "review traffic; scores do not estimate recall or precision on production diffs.",
    "Only CR-01..CR-05 are exercised by the seven expected findings; CR-06..CR-08 are checked for "
    "presence but not scored by this task.",
    "The enabled prompt is assembled in memory (reviewer.prompt + '\\n\\n' + skill.text); repo "
    "role files stay untouched and keep skills: [] for v1 compatibility.",
    "Output excludes timestamps, randomness, and absolute paths; the only checkout-dependent "
    "values are the reviewer prompt text and skill metadata (name, version, source, sha256).",
)


def _detect_controls(system_prompt: str) -> list[str]:
    """Return sorted ``CR-01`` .. ``CR-08`` IDs literally present in the prompt."""
    return sorted(set(_CONTROL_PATTERN.findall(system_prompt)))


def _validate_task() -> None:
    """Fail loudly if the fixed ticket / diff / rubric drift apart."""
    known = set(CHECKLIST_CONTROL_IDS)
    seen: set[str] = set()
    for finding in EXPECTED_FINDINGS:
        if finding.id in seen:
            raise ValueError(f"duplicate expected finding id: {finding.id}")
        seen.add(finding.id)
        unknown = sorted(set(finding.controls) - known)
        if unknown:
            raise ValueError(f"{finding.id} references controls outside CR-01..CR-08: {unknown}")
        occurrences = DIFF.count(finding.evidence_marker)
        if occurrences != 1:
            raise ValueError(
                f"{finding.id} evidence marker {finding.evidence_marker!r} occurs {occurrences} "
                "times in the fixed diff (expected exactly 1)"
            )


def _review_stub(system_prompt: str, diff: str) -> dict[str, Any]:
    """Deterministic rule-following reviewer stub.

    The only inputs consulted are (a) literal CR-01..CR-08 IDs in the system prompt
    and (b) literal ``AB150-*`` markers in the diff. There is no wording heuristic,
    model call, or randomness.
    """
    controls = _detect_controls(system_prompt)
    present = set(controls)
    findings: list[dict[str, Any]] = []
    for expected in EXPECTED_FINDINGS:
        matched_controls = sorted(present.intersection(expected.controls))
        if not matched_controls or expected.evidence_marker not in diff:
            continue
        findings.append(
            {
                "id": expected.id,
                "control_ids": matched_controls,
                "severity": expected.severity,
                "evidence_marker": expected.evidence_marker,
                "summary": expected.summary,
            }
        )
    finding_ids = [str(finding["id"]) for finding in findings]
    blocking_ids = [str(finding["id"]) for finding in findings if finding["severity"] == "BLOCKING"]
    return {
        "controls": controls,
        "findings": findings,
        "finding_ids": finding_ids,
        "blocking_finding_ids": blocking_ids,
        "verdict": "NOT_CONFIRMED" if blocking_ids else "PASSED",
    }


def _score(run: dict[str, Any]) -> dict[str, Any]:
    """Attach finding-catch and required-control-coverage metrics to one stub run."""
    found = set(run["finding_ids"])
    present = set(run["controls"])
    caught = [finding.id for finding in EXPECTED_FINDINGS if finding.id in found]
    missed = [finding.id for finding in EXPECTED_FINDINGS if finding.id not in found]
    required_controls = sorted(
        {control for finding in EXPECTED_FINDINGS for control in finding.controls}
    )
    covered_controls = [control for control in required_controls if control in present]
    expected_count = len(EXPECTED_FINDINGS)
    return {
        **run,
        "control_count": len(run["controls"]),
        "expected_finding_count": expected_count,
        "caught_expected_finding_ids": caught,
        "missed_expected_finding_ids": missed,
        "caught_count": len(caught),
        "score": round(len(caught) / expected_count, 4),
        "required_controls": required_controls,
        "required_controls_covered": covered_controls,
        "required_control_coverage": round(len(covered_controls) / len(required_controls), 4),
    }


def _conclusion(
    *,
    passed: bool,
    checks: dict[str, bool],
    baseline: dict[str, Any],
    enabled: dict[str, Any],
    delta: float,
    missing_controls: list[str],
) -> str:
    tail = (
        "This is a deterministic prompt-coverage ablation, NOT an online model-quality benchmark."
    )
    if passed:
        return (
            f"PASS: enabling the built-in {SKILL_NAME} skill raises the deterministic reviewer "
            f"stub from {baseline['caught_count']}/{baseline['expected_finding_count']} "
            f"(score {baseline['score']}, verdict {baseline['verdict']}) to "
            f"{enabled['caught_count']}/{enabled['expected_finding_count']} expected blocking "
            f"findings (score {enabled['score']}, delta {delta}, verdict {enabled['verdict']}); "
            f"all {len(CHECKLIST_CONTROL_IDS)} checklist controls appear only in the enabled "
            f"prompt. {tail}"
        )
    failed = [name for name, ok in checks.items() if not ok]
    missing = f" missing controls: {missing_controls};" if missing_controls else ""
    return (
        f"FAIL: pass condition not met (failed checks: {', '.join(failed)};{missing} "
        f"baseline score {baseline['score']}, enabled score {enabled['score']}, delta {delta}, "
        f"baseline verdict {baseline['verdict']}, enabled verdict {enabled['verdict']}). {tail}"
    )


def build_report() -> dict[str, Any]:
    """Load the public role/skill APIs, run both arms of the ablation, and score it."""
    _validate_task()
    role = load_roles()[ROLE_CODE]
    skill = resolve_skill(SKILL_NAME, role=ROLE_CODE, capabilities=())

    baseline_prompt = role.prompt
    enabled_prompt = baseline_prompt + PROMPT_JOINER + skill.text
    baseline = _score(_review_stub(baseline_prompt, DIFF))
    enabled = _score(_review_stub(enabled_prompt, DIFF))
    delta = round(enabled["score"] - baseline["score"], 4)

    enabled_control_set = set(enabled["controls"])
    missing_controls = [
        control for control in CHECKLIST_CONTROL_IDS if control not in enabled_control_set
    ]
    checklist_controls = {
        "expected": list(CHECKLIST_CONTROL_IDS),
        "baseline_present": baseline["controls"],
        "enabled_present": enabled["controls"],
        "missing_from_enabled": missing_controls,
    }
    checks = {
        "baseline_has_no_checklist_controls": baseline["control_count"] == 0,
        "enabled_has_all_eight_checklist_controls": not missing_controls,
        "enabled_score_gt_baseline": enabled["score"] > baseline["score"],
        "all_expected_findings_caught": enabled["caught_count"] == len(EXPECTED_FINDINGS),
        "baseline_verdict_passed": baseline["verdict"] == "PASSED",
        "enabled_verdict_not_confirmed": enabled["verdict"] == "NOT_CONFIRMED",
    }
    passed = all(checks.values())
    conclusion = _conclusion(
        passed=passed,
        checks=checks,
        baseline=baseline,
        enabled=enabled,
        delta=delta,
        missing_controls=missing_controls,
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "task_id": TASK_ID,
        "passed": passed,
        "conclusion": conclusion,
        "delta": delta,
        "baseline": baseline,
        "enabled": enabled,
        "expected_finding_count": len(EXPECTED_FINDINGS),
        "expected_finding_ids": [finding.id for finding in EXPECTED_FINDINGS],
        "rubric": [finding.as_json() for finding in EXPECTED_FINDINGS],
        "checklist_controls": checklist_controls,
        "checks": checks,
        "scoring": SCORING,
        "limitations": list(LIMITATIONS),
        "assembly": {
            "role": ROLE_CODE,
            "baseline": "load_roles()['reviewer'].prompt",
            "enabled": "baseline + '\\n\\n' + resolve_skill(...).text",
            "joiner": PROMPT_JOINER,
            "baseline_prompt_chars": len(baseline_prompt),
            "enabled_prompt_chars": len(enabled_prompt),
            "repo_role_skills": list(role.skills),
            "repo_roles_mutated": False,
        },
        "skill": {
            "name": skill.name,
            "version": skill.version,
            "source": skill.source,
            "sha256": skill.sha256,
            "text_chars": len(skill.text),
        },
        "task": {
            "ticket": TICKET,
            "diff": DIFF,
            "diff_sha256": hashlib.sha256(DIFF.encode("utf-8")).hexdigest(),
            "evidence_marker_prefix": "AB150-",
            "markers_verified_unique": True,
        },
    }


def main() -> int:
    report = build_report()
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
