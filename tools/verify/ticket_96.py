#!/usr/bin/env python3
"""Independent verifier for ticket #96: run overview health projection.

The real runtime probe imports only the public run-overview barrel for
`projectRunOverview`, builds snapshots through the public core/run `RunStore`,
and exercises legacy, evaluation, acceptance, degradation, event-alignment and
input-immutability behavior without reading implementation source as evidence.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
REPO = Path(os.environ.get("SE_VERIFY_REPO") or Path(__file__).resolve().parents[2]).resolve()
UI = REPO / "src" / "ui"
OVERVIEW_INDEX = (UI / "src" / "modules" / "run-overview" / "index.ts").resolve()
CORE_RUN_INDEX = (UI / "src" / "core" / "run" / "index.ts").resolve()
HEALTH_TEST = (UI / "src" / "modules" / "run-overview" / "health.test.ts").resolve()
NODE = shutil.which("node")
NPM = shutil.which("npm.cmd") if os.name == "nt" else shutil.which("npm")
if NPM is None:
    NPM = shutil.which("npm")
ENV = {**os.environ, "NO_COLOR": "1", "FORCE_COLOR": "0", "CI": "1", "PYTHONIOENCODING": "utf-8"}


def run(label: str, args: list[str], cwd: Path, timeout: int = 480) -> None:
    print(f"\n$ [{label}] {' '.join(args)}", flush=True)
    now = time.monotonic()
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    print((proc.stdout or "") + (proc.stderr or ""), flush=True)
    print(f"[{label}] exit={proc.returncode} elapsed={time.monotonic() - now:.1f}s", flush=True)
    if proc.returncode != 0:
        raise SystemExit(f"VERIFY_96_FAILED: {label} exited {proc.returncode}")


PROBE_96 = r"""
import assert from "node:assert/strict";
import { createHash } from "node:crypto";

const { projectRunOverview } = await import(__OVERVIEW_URL__);
const core = await import(__CORE_URL__);
const { RunStore, projectState, projectAcceptance } = core;

let checks = 0;
let storeSnapshots = 0;

function fail(message, detail) {
  console.error("FAIL: " + message + (detail === undefined ? "" : " | " + detail));
  throw new Error(message);
}
function check(condition, message, detail) {
  if (!condition) fail(message, detail);
  checks++;
}
function eq(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    fail(message, "actual=" + JSON.stringify(actual) + " expected=" + JSON.stringify(expected));
  }
  checks++;
}
function deepEq(actual, expected, message) {
  try {
    assert.deepStrictEqual(actual, expected);
  } catch {
    fail(message, "actual=" + JSON.stringify(actual) + " expected=" + JSON.stringify(expected));
  }
  checks++;
}
function contains(actual, needle, message) {
  check(
    typeof actual === "string" && actual.includes(needle),
    message,
    "actual=" + JSON.stringify(actual) + " missing=" + JSON.stringify(needle)
  );
}

function digest(value) {
  return createHash("sha256").update(JSON.stringify(value) ?? String(value)).digest("hex");
}
function deepFreeze(value, seen = new WeakSet()) {
  if (value === null || (typeof value !== "object" && typeof value !== "function") || seen.has(value)) return value;
  seen.add(value);
  for (const key of Reflect.ownKeys(value)) {
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    if (descriptor && "value" in descriptor) deepFreeze(descriptor.value, seen);
  }
  return Object.freeze(value);
}
function projectChecked(snapshot, manifest, label) {
  deepFreeze(snapshot);
  deepFreeze(manifest);
  const snapshotBefore = digest(snapshot);
  const manifestBefore = digest(manifest);
  const view = projectRunOverview(snapshot, manifest);
  eq(digest(snapshot), snapshotBefore, label + ": snapshot input byte-for-byte unchanged");
  eq(digest(manifest), manifestBefore, label + ": manifest input byte-for-byte unchanged");
  return view;
}

const RUN = "run-0096";
const EVAL_ID = "eval-0001";
const ACC_ID = "acceptance-0001";
const LEGACY_MANIFEST = Object.freeze({
  idea: "独立核验旧流程",
  evaluation: null,
  sealed_at: "2026-12-22T08:05:00Z",
});
const EVAL_META = Object.freeze({
  cycle_id: "cycle-0001",
  policy_version: "1",
  template_version: "1",
  checklist_version: "1",
  max_revisions: 3,
});
const EVAL_MANIFEST = Object.freeze({ idea: "独立核验评价流程", evaluation: EVAL_META });
const ACCEPTANCE_VALID = Object.freeze({
  acceptance_id: ACC_ID,
  acceptance_kind: "auto",
  evaluation_id: EVAL_ID,
  decision_id: "decision-0001",
  human_decision_id: null,
  proposal_revision_id: "revision-0001",
  proposal_hash: "sha256:abc123",
  proposal_path: "proposals/revision-0001.md",
  accepted_at: "2026-12-22T08:05:00Z",
  waived_blocking_findings: [],
  conditions: [],
  advisory_findings: [],
});

function detail(overrides = {}) {
  return {
    projectName: "独立核验工作台",
    runId: RUN,
    status: "completed",
    createdAt: "2026-12-22T08:00:00Z",
    updatedAt: "2026-12-22T08:06:00Z",
    pending: false,
    sealed: true,
    manifest: structuredClone(LEGACY_MANIFEST),
    state: { seq: 12, status: "completed", taskCount: 3, ticketCount: 1, pendingCount: 0 },
    ...overrides,
  };
}
function baseState(overrides = {}) {
  return {
    run_id: RUN,
    seq: 12,
    status: "completed",
    tasks: [
      { id: "P-DISCUSSION", status: "DONE" },
      { id: "P-REQUIREMENT", status: "DONE" },
      { id: "T1.1", status: "DONE" },
    ],
    tickets: [{ id: "T1.1-a1", task_id: "T1.1", status: "DONE" }],
    running: [],
    queue: [],
    quarantine: [],
    ...overrides,
  };
}
function evalDocs(idea = "可审计的评价目标") {
  return {
    "targets/goal.json": { idea },
    [`evaluations/${EVAL_ID}/request.json`]: {
      evaluation_id: EVAL_ID,
      round: 2,
      proposal_revision_id: "revision-0001",
    },
    [`evaluations/${EVAL_ID}/decision.json`]: {
      decision_id: "decision-0001",
      evaluation_id: EVAL_ID,
      outcome: "revise",
    },
    [`evaluations/${EVAL_ID}/input-snapshot.json`]: { snapshot_id: "snapshot-0001" },
    [`evaluations/${EVAL_ID}/reviews/requirement.json`]: { reviewer: "requirement", verdict: "pass" },
    [`evaluations/${EVAL_ID}/reviews/feasibility.json`]: { reviewer: "feasibility", verdict: "revise" },
    [`evaluations/${EVAL_ID}/reviews/delivery.json`]: { reviewer: "delivery", verdict: "pass" },
  };
}
function commonJson(state, options = {}) {
  const graph = options.graph !== undefined ? options.graph : {
    workflow: {
      nodes: [
        { id: "node-start", type: "start", label: "开始" },
        { id: "node-build", type: "execute", label: "实现", role: "coder" },
      ],
      edges: [{ from: "node-start", to: "node-build", condition: "always" }],
      playbooks: {},
    },
  };
  const layout = options.layout !== undefined ? options.layout : {
    viewport: { x: 12, y: 34, zoom: 1.25 },
    nodes: { "node-build": { x: 100, y: 200 } },
  };
  const files = { "state.json": state, "graph.json": graph, "layout.json": layout };
  if (options.evalDocs) Object.assign(files, evalDocs(options.idea));
  if (options.acceptance !== undefined) files[`acceptances/${ACC_ID}.json`] = options.acceptance;
  return files;
}
function evt(seq, event, extra = {}) {
  return JSON.stringify({
    seq,
    event,
    run_id: RUN,
    ts: "2026-12-22T08:00:" + String(seq).padStart(2, "0") + "Z",
    ...extra,
  });
}
function rawEvent(seq, event, extra = {}) {
  const raw = {
    seq,
    event,
    run_id: RUN,
    ts: "2026-12-22T08:00:" + String(seq).padStart(2, "0") + "Z",
    ...extra,
  };
  return { seq, raw, rawLine: JSON.stringify(raw) };
}
function failResult(kind, message) {
  return { ok: false, error: { kind, message } };
}
function jsonFailure(kind, message) {
  return { __fixtureFailure: true, error: { kind, message } };
}
function makeFixturePort(fixture) {
  return {
    async listRuns() {
      return { ok: true, data: [] };
    },
    async getRun(runId) {
      eqRunId(runId);
      if (fixture.summaryError) return fixture.summaryError;
      return { ok: true, data: structuredClone(fixture.summary) };
    },
    async getCapabilities(runId) {
      eqRunId(runId);
      return { ok: true, data: { flags: {} } };
    },
    async readText() {
      return failResult("forbidden", "readText not used by run-overview fixture");
    },
    async readJson(runId, path) {
      eqRunId(runId);
      const files = fixture.json ?? {};
      if (!Object.prototype.hasOwnProperty.call(files, path)) {
        return failResult("missing", path + " missing in verify fixture");
      }
      const entry = files[path];
      if (entry && entry.__fixtureFailure === true) {
        return { ok: false, error: structuredClone(entry.error) };
      }
      return { ok: true, data: structuredClone(entry) };
    },
    async listDirectory() {
      return { ok: true, data: { path: "", entries: [] } };
    },
    async readEvents(_runId, cursor) {
      if (fixture.eventsError) return fixture.eventsError;
      const text = fixture.eventsText ?? "";
      return { ok: true, data: { text, nextCursor: { offset: text.length }, reset: cursor === null } };
    },
  };
  function eqRunId(runId) {
    if (runId !== RUN) fail("fixture port received unexpected runId", String(runId));
  }
}
async function fixtureSnapshot(fixture) {
  const store = new RunStore(makeFixturePort(fixture), {
    autoStart: false,
    setVisibilitySource: () => () => {},
  });
  try {
    store.openRun(RUN);
    await store.refresh();
    const snapshot = store.getSnapshot();
    storeSnapshots++;
    return snapshot;
  } finally {
    store.dispose();
  }
}

function assertStageShape(view, label) {
  eq(view.stages.length, 5, label + ": five health stages");
  deepEq(view.stages.map((item) => item.id), ["discuss", "plan", "execute", "evaluate", "accept"], label + ": stage order");
  for (const item of view.stages) {
    eq(item.target.kind, "evidence", label + ": stage " + item.id + " target kind");
    eq(item.target.viewId, "overview", label + ": stage " + item.id + " target viewId");
    eq(item.target.anchor, "stage-" + item.id, label + ": stage " + item.id + " anchor");
    check(typeof item.summary === "string" && item.summary.length > 0, label + ": stage " + item.id + " summary visible");
    check(Array.isArray(item.evidence) && item.evidence.length > 0, label + ": stage " + item.id + " evidence visible");
  }
}
function expectStage(view, id, tone, status, label) {
  assertStageShape(view, label);
  const found = view.stages.find((item) => item.id === id);
  if (!found) fail(label + ": missing stage " + id, JSON.stringify(view.stages.map((item) => item.id)));
  eq(found.tone, tone, label + ": stage " + id + " tone");
  if (status !== undefined) eq(found.status, status, label + ": stage " + id + " status");
  return found;
}

eq(typeof projectRunOverview, "function", "run-overview barrel exports projectRunOverview");
eq(typeof RunStore, "function", "core/run barrel exports RunStore");
eq(typeof projectState, "function", "core/run barrel exports projectState");
eq(typeof projectAcceptance, "function", "core/run barrel exports projectAcceptance");

// 1. Real store-backed legacy completed/sealed flow.
const legacySnapshot = await fixtureSnapshot({
  summary: detail({ sealed: true, manifest: structuredClone(LEGACY_MANIFEST) }),
  json: commonJson(baseState()),
  eventsText: [evt(1, "run_started"), evt(2, "task_created"), evt(3, "run_completed")].join("\n") + "\n",
});
eq(legacySnapshot.runId, RUN, "legacy snapshot comes from real RunStore runId");
eq(legacySnapshot.summary.status, "ready", "legacy snapshot summary ready");
eq(legacySnapshot.state.status, "ready", "legacy snapshot state ready");
eq(legacySnapshot.events.status, "ready", "legacy snapshot events ready");
const legacyView = projectChecked(legacySnapshot, LEGACY_MANIFEST, "legacy completed sealed");
deepEq(legacyView.header.status, { known: true, raw: "completed", source: "state", text: "已完成" }, "legacy header status");
eq(legacyView.header.title, LEGACY_MANIFEST.idea, "legacy header title from manifest");
eq(legacyView.header.titleSource, "manifest", "legacy header title source");
eq(legacyView.header.projectName, "独立核验工作台", "legacy header project name from summary");
eq(legacyView.header.projectSource, "summary", "legacy header project source");
expectStage(legacyView, "discuss", "done", "已完成", "legacy completed sealed");
expectStage(legacyView, "plan", "done", "已完成", "legacy completed sealed");
expectStage(legacyView, "execute", "done", "已完成", "legacy completed sealed");
expectStage(legacyView, "evaluate", "not_applicable", "不适用", "legacy completed sealed");
const legacyAccept = expectStage(legacyView, "accept", "done", "已验收封存", "legacy completed sealed");
contains(legacyAccept.summary, "旧流程运行已完成并封存", "legacy accept summary describes sealed legacy completion");
eq(legacyView.evaluation.applicable, false, "legacy evaluation not applicable");
eq(legacyView.evaluation.available, false, "legacy evaluation detail unavailable");
eq(legacyView.evaluation.detailNote, "旧流程未启用评价", "legacy evaluation detail note");
eq(legacyView.tasks.total, 3, "legacy task total");
eq(legacyView.tasks.entries.find((item) => item.status === "DONE")?.count, 3, "legacy DONE task count");
deepEq(legacyView.tasks.unknown, [], "legacy task unknown list");
eq(legacyView.tickets.total, 1, "legacy ticket total");
eq(legacyView.tickets.entries.find((item) => item.status === "DONE")?.count, 1, "legacy DONE ticket count");
deepEq(legacyView.execution, { running: 0, queued: 0, quarantined: 0 }, "legacy execution counts");
eq(legacyView.attention, "none", "legacy attention none");
eq(legacyView.recentEvents.state, "ready", "legacy recent events ready");
eq(legacyView.recentEvents.cutoff, 12, "legacy recent events cutoff from state.seq");
deepEq(legacyView.recentEvents.items.map((item) => item.seq), [1, 2, 3], "legacy recent event seq order");
deepEq(legacyView.issues, [], "legacy overview has no degradation issues");

// 2. Evaluation enabled + waiting_human: round, revisions and valid unsealed acceptance.
const waitingState = baseState({
  seq: 64,
  status: "needs_human",
  tasks: [
    { id: "P-DISCUSSION", status: "DONE" },
    { id: "P-GOAL", status: "DONE" },
    { id: "P-PROPOSAL", status: "DONE" },
    { id: "P-REQUIREMENT", status: "DONE" },
    { id: "P-TASK", status: "DONE" },
    { id: "T1.1", status: "NEEDS_HUMAN" },
    { id: "T1.2", status: "BLOCKED" },
  ],
  tickets: [
    { id: "P-TASK-a1", task_id: "P-TASK", status: "FAILED" },
    { id: "P-TASK-a2", task_id: "P-TASK", status: "DONE" },
    { id: "T1.1-a1", task_id: "T1.1", status: "DONE" },
    { id: "T1.1-a2", task_id: "T1.1", status: "NEEDS_HUMAN" },
  ],
  quarantine: [{ ticket_id: "T-old" }],
  evaluation: {
    status: "waiting_human",
    cycle_id: "cycle-0001",
    current_evaluation_id: EVAL_ID,
    current_round: 2,
    revisions_used: 1,
    max_revisions: 2,
    current_acceptance_id: ACC_ID,
    last_decision_id: "decision-0001",
    waiting_human: { reason: "needs_human", decision_id: "decision-0001" },
  },
});
const waitingSnapshot = await fixtureSnapshot({
  summary: detail({ status: "needs_human", sealed: false, pending: true, manifest: structuredClone(EVAL_MANIFEST) }),
  json: commonJson(waitingState, { evalDocs: true, acceptance: ACCEPTANCE_VALID }),
  eventsText: [evt(64, "run_status_changed", { status: "needs_human" })].join("\n") + "\n",
});
eq(waitingSnapshot.evaluation.status, "ready", "waiting snapshot evaluation detail loaded by RunStore");
eq(waitingSnapshot.acceptance.status, "ready", "waiting snapshot acceptance record loaded by RunStore");
const waitingView = projectChecked(waitingSnapshot, EVAL_MANIFEST, "evaluation waiting_human unsealed");
deepEq(waitingView.header.status, { known: true, raw: "needs_human", source: "state", text: "等待人工处理" }, "waiting header status");
expectStage(waitingView, "discuss", "done", "已完成", "evaluation waiting_human unsealed");
expectStage(waitingView, "plan", "done", "已完成", "evaluation waiting_human unsealed");
const waitingExecute = expectStage(waitingView, "execute", "human", "等待人工处理", "evaluation waiting_human unsealed");
contains(waitingExecute.summary, "1 项等待人工", "waiting execute summary keeps human count");
contains(waitingExecute.summary, "1 项阻塞或失败", "waiting execute summary keeps blocked count");
contains(waitingExecute.summary, "1 项已隔离", "waiting execute summary keeps quarantine note");
const waitingEval = expectStage(waitingView, "evaluate", "human", "等待人工决定", "evaluation waiting_human unsealed");
contains(waitingEval.summary, "第 2 轮", "evaluation stage shows round 2");
contains(waitingEval.summary, "修订 1/2", "evaluation stage shows revisions 1/2");
contains(waitingEval.summary, "等待人工决定", "evaluation stage shows waiting_human display");
check(waitingEval.evidence.some((item) => item.source === "evaluation-view" || item.value.includes("waiting_human")), "evaluation stage exposes raw waiting_human evidence");
const waitingAccept = expectStage(waitingView, "accept", "active", "验收已记录，待封存", "evaluation waiting_human unsealed");
contains(waitingAccept.summary, "有效验收记录（auto）", "active acceptance summary names valid auto kind");
contains(waitingAccept.summary, "运行尚未封存", "active acceptance summary keeps unsealed state");
check(waitingAccept.evidence.some((item) => item.source === "验收记录" && item.value.includes("有效") && item.value.includes("auto")), "accept stage exposes valid acceptance record evidence");
eq(waitingView.evaluation.applicable, true, "waiting evaluation applicable");
eq(waitingView.evaluation.available, true, "waiting evaluation detail available");
eq(waitingView.evaluation.rawStatus, "waiting_human", "waiting evaluation rawStatus");
eq(waitingView.evaluation.round, 2, "waiting evaluation round");
eq(waitingView.evaluation.revisionsUsed, 1, "waiting evaluation revisions used");
eq(waitingView.evaluation.maxRevisions, 2, "waiting evaluation max revisions");
eq(waitingView.evaluation.sliceStatus, "ready", "waiting evaluation slice status");
eq(waitingView.evaluation.detailNote, "评价详情可用", "waiting evaluation detail note");
eq(waitingView.tasks.total, 7, "waiting task total");
eq(waitingView.tasks.entries.find((item) => item.status === "DONE")?.count, 5, "waiting historical + current DONE tasks counted");
deepEq(waitingView.tasks.unknown, [], "waiting task unknown empty");
eq(waitingView.tickets.total, 4, "waiting ticket total");
eq(waitingView.tickets.entries.find((item) => item.status === "FAILED")?.count, 1, "waiting historical failed ticket counted separately");
deepEq(waitingView.execution, { running: 0, queued: 0, quarantined: 1 }, "waiting execution counts");
eq(waitingView.attention, "attention", "waiting attention present");
deepEq(waitingView.attentionItems.map((item) => item.id), ["T1.1", "T1.2"], "waiting attention items do not promote historical failed ticket");
contains(waitingView.attentionText, "1 项隔离", "waiting attention text names quarantine");
contains(waitingView.attentionText, "T1.1 NEEDS_HUMAN", "waiting attention text names current human task");
contains(waitingView.attentionText, "评价 等待人工决定", "waiting attention text names evaluation wait");

// 3. Valid acceptance plus sealed summary is the only done success path exercised here.
const sealedState = baseState({
  seq: 70,
  status: "completed",
  tasks: [
    { id: "P-DISCUSSION", status: "DONE" },
    { id: "P-GOAL", status: "DONE" },
    { id: "P-PROPOSAL", status: "DONE" },
    { id: "P-REQUIREMENT", status: "DONE" },
    { id: "P-TASK", status: "DONE" },
    { id: "T1.1", status: "DONE" },
  ],
  tickets: [{ id: "T1.1-a1", task_id: "T1.1", status: "DONE" }],
  evaluation: {
    status: "accepted",
    cycle_id: "cycle-0001",
    current_evaluation_id: EVAL_ID,
    current_round: 1,
    revisions_used: 0,
    max_revisions: 2,
    current_acceptance_id: ACC_ID,
    last_decision_id: "decision-0001",
  },
});
const sealedSnapshot = await fixtureSnapshot({
  summary: detail({ status: "completed", sealed: true, pending: false, manifest: structuredClone(EVAL_MANIFEST) }),
  json: commonJson(sealedState, { evalDocs: true, acceptance: ACCEPTANCE_VALID }),
  eventsText: [evt(70, "run_completed")].join("\n") + "\n",
});
const sealedCloneForInvalid = structuredClone(sealedSnapshot);
eq(sealedSnapshot.acceptance.status, "ready", "sealed snapshot acceptance slice ready from real RunStore");
const sealedView = projectChecked(sealedSnapshot, EVAL_MANIFEST, "valid acceptance sealed done");
expectStage(sealedView, "discuss", "done", "已完成", "valid acceptance sealed done");
expectStage(sealedView, "plan", "done", "已完成", "valid acceptance sealed done");
expectStage(sealedView, "execute", "done", "已完成", "valid acceptance sealed done");
const sealedEval = expectStage(sealedView, "evaluate", "done", "已接受", "valid acceptance sealed done");
contains(sealedEval.summary, "第 1 轮", "sealed evaluation shows round");
contains(sealedEval.summary, "修订 0/2", "sealed evaluation shows revision counts");
const sealedAccept = expectStage(sealedView, "accept", "done", "已验收封存", "valid acceptance sealed done");
contains(sealedAccept.summary, "有效验收记录（auto）", "sealed acceptance names valid record");
contains(sealedAccept.summary, "运行已封存", "sealed acceptance summary says sealed");
eq(sealedView.evaluation.applicable, true, "sealed evaluation applicable");
eq(sealedView.evaluation.available, true, "sealed evaluation available");
eq(sealedView.evaluation.rawStatus, "accepted", "sealed evaluation rawStatus");
eq(sealedView.evaluation.round, 1, "sealed evaluation round");
eq(sealedView.evaluation.revisionsUsed, 0, "sealed evaluation revisions used");
eq(sealedView.evaluation.maxRevisions, 2, "sealed evaluation max revisions");
eq(sealedView.tasks.total, 6, "sealed task total");
eq(sealedView.tasks.entries.find((item) => item.status === "DONE")?.count, 6, "sealed DONE tasks");
eq(sealedView.tickets.total, 1, "sealed ticket total");
eq(sealedView.attention, "none", "sealed normal flow has no attention");
deepEq(sealedView.issues, [], "sealed normal flow has no issues");

// 4. Invalid / mismatched acceptance must remain unknown and never become done.
const invalidAcceptance = { ...ACCEPTANCE_VALID, proposal_hash: "" };
const invalidStoreSnapshot = await fixtureSnapshot({
  summary: detail({ status: "completed", sealed: true, pending: false, manifest: structuredClone(EVAL_MANIFEST) }),
  json: commonJson(sealedState, { evalDocs: true, acceptance: invalidAcceptance }),
  eventsText: [evt(70, "run_completed")].join("\n") + "\n",
});
eq(invalidStoreSnapshot.acceptance.status, "parse-error", "RunStore rejects invalid acceptance via real projection");
check(invalidStoreSnapshot.acceptance.record?.valid === false, "invalid acceptance record is marked invalid");
const invalidStoreView = projectChecked(invalidStoreSnapshot, EVAL_MANIFEST, "invalid acceptance from RunStore");
const invalidStoreAccept = expectStage(invalidStoreView, "accept", "unknown", "验收记录不可用", "invalid acceptance from RunStore");
check(invalidStoreAccept.tone !== "done", "invalid acceptance from RunStore must not be done");
contains(invalidStoreAccept.summary, "解析失败", "invalid store acceptance summary explains projection failure");
eq(invalidStoreView.attention, "unknown", "invalid store acceptance makes attention unknown");
check(
  invalidStoreView.issues.some((item) => item.source === "acceptance.json" && item.status === "parse-error" && item.message.includes("proposal_hash")),
  "invalid store acceptance leaves a visible issue"
);
eq(invalidStoreView.evaluation.rawStatus, "accepted", "invalid acceptance still shows evaluation detail raw status");

const invalidReadySnapshot = sealedCloneForInvalid;
const invalidReadyRecord = projectAcceptance(invalidAcceptance);
eq(invalidReadyRecord.valid, false, "independent invalid acceptance record is invalid");
invalidReadySnapshot.acceptance = {
  status: "ready", acceptanceId: ACC_ID, record: invalidReadyRecord, error: null, warnings: [],
};
const invalidReadyView = projectChecked(invalidReadySnapshot, EVAL_MANIFEST, "invalid acceptance ready-slice sealed=true");
const invalidReadyAccept = expectStage(invalidReadyView, "accept", "unknown", "验收记录无效", "invalid acceptance ready-slice sealed=true");
check(invalidReadyAccept.tone !== "done", "invalid acceptance ready slice must not become done");
contains(invalidReadyAccept.summary, "不据此判定验收成功", "invalid ready-slice summary refuses success");
contains(invalidReadyAccept.summary, "proposal_hash", "invalid ready-slice summary names missing field");
eq(invalidReadyView.attention, "unknown", "invalid ready-slice attention unknown");

const mismatchSnapshot = structuredClone(sealedCloneForInvalid);
const mismatchedRecord = projectAcceptance({ ...ACCEPTANCE_VALID, acceptance_id: "acceptance-9999" });
eq(mismatchedRecord.valid, true, "pointer-mismatch fixture record itself is valid");
mismatchSnapshot.acceptance = {
  status: "ready", acceptanceId: ACC_ID, record: mismatchedRecord, error: null, warnings: [],
};
const mismatchView = projectChecked(mismatchSnapshot, EVAL_MANIFEST, "acceptance pointer mismatch sealed=true");
const mismatchAccept = expectStage(mismatchView, "accept", "unknown", "验收记录无效", "acceptance pointer mismatch sealed=true");
contains(mismatchAccept.summary, "记录缺失、无效或与当前指针不一致", "mismatched acceptance pointer summary");
eq(mismatchView.attention, "unknown", "mismatched acceptance attention unknown");

// 5. Missing state cannot be rescued by a completed/sealed summary.
const missingStateJson = commonJson(baseState());
missingStateJson["state.json"] = jsonFailure("missing", "state.json 缺失（独立探针）");
const missingStateSnapshot = await fixtureSnapshot({
  summary: detail({ sealed: true, manifest: structuredClone(LEGACY_MANIFEST) }),
  json: missingStateJson,
});
eq(missingStateSnapshot.state.status, "missing", "RunStore records missing state");
eq(missingStateSnapshot.summary.status, "ready", "summary is still ready when state missing");
const missingStateView = projectChecked(missingStateSnapshot, LEGACY_MANIFEST, "missing state with completed sealed summary");
deepEq(
  missingStateView.header.status,
  { known: false, raw: "completed", source: "summary", text: "状态不可用（摘要：已完成）" },
  "missing state header uses summary only as unavailable fallback"
);
assertStageShape(missingStateView, "missing state with completed sealed summary");
for (const [id, tone, status] of [
  ["discuss", "unknown", "不可用"], ["plan", "unknown", "不可用"], ["execute", "unknown", "不可用"],
  ["evaluate", "unknown", "不可用"], ["accept", "unknown", "不可用"],
]) {
  const degraded = expectStage(missingStateView, id, tone, status, "missing state with completed sealed summary");
  contains(degraded.summary, "state.json 缺失", "missing state stage " + id + " explains state degradation");
}
eq(missingStateView.attention, "unknown", "missing state attention unknown");
eq(missingStateView.attentionText, "存在未识别或未就绪的状态，无法完整汇总", "missing state attention text");
deepEq(missingStateView.tasks, { total: null, entries: [], unknown: [] }, "missing state task tally unavailable not zero");
deepEq(missingStateView.tickets, { total: null, entries: [], unknown: [] }, "missing state ticket tally unavailable not zero");
deepEq(missingStateView.execution, { running: null, queued: null, quarantined: null }, "missing state execution unavailable not zero");
eq(missingStateView.recentEvents.state, "unavailable", "missing state recent events unavailable");
eq(missingStateView.recentEvents.cutoff, null, "missing state recent events cutoff null");
deepEq(missingStateView.recentEvents.items, [], "missing state hides events");
contains(missingStateView.recentEvents.note, "不展示", "missing state recent events explains hiding");
check(
  missingStateView.issues.some((item) => item.source === "state.json" && item.status === "missing" && item.message.includes("state.json 缺失（独立探针）")),
  "missing state leaves visible issue with underlying message"
);

// 6. Broken graph sidecar degrades visibly without taking down the overview.
const badGraphSnapshot = await fixtureSnapshot({
  summary: detail({ sealed: true, manifest: structuredClone(LEGACY_MANIFEST) }),
  json: commonJson(baseState(), { graph: jsonFailure("malformed", "graph.json 不是合法 JSON（独立探针）") }),
});
eq(badGraphSnapshot.graph.status, "parse-error", "RunStore records bad graph parse error");
eq(badGraphSnapshot.state.status, "ready", "state stays ready when graph is bad");
const badGraphView = projectChecked(badGraphSnapshot, LEGACY_MANIFEST, "bad graph sidecar");
expectStage(badGraphView, "discuss", "done", "已完成", "bad graph sidecar");
expectStage(badGraphView, "plan", "done", "已完成", "bad graph sidecar");
expectStage(badGraphView, "execute", "done", "已完成", "bad graph sidecar");
expectStage(badGraphView, "evaluate", "not_applicable", "不适用", "bad graph sidecar");
expectStage(badGraphView, "accept", "done", "已验收封存", "bad graph sidecar");
eq(badGraphView.recentEvents.state, "ready", "bad graph sidecar keeps recent events ready");
eq(badGraphView.tasks.total, 3, "bad graph sidecar keeps task tally");
eq(badGraphView.issues.length, 1, "bad graph sidecar emits one visible issue");
const graphIssue = badGraphView.issues[0];
eq(graphIssue.source, "graph.json", "bad graph issue source");
eq(graphIssue.status, "parse-error", "bad graph issue status");
contains(graphIssue.message, "解析失败", "bad graph issue message says parse failed");
contains(graphIssue.message, "graph.json 不是合法 JSON（独立探针）", "bad graph issue keeps underlying detail");
eq(graphIssue.message, "解析失败：graph.json 不是合法 JSON（独立探针）", "bad graph issue exact visible message");

// 7. Unknown enum literals survive verbatim in header, tallies and evaluation summary.
const unknownRaw = baseState({
  seq: 9,
  status: "mystery_status",
  tasks: [{ id: "T1.1", status: "PAUSED_SOMEDAY" }],
  tickets: [{ id: "T1.1-a1", task_id: "T1.1", status: "RUNNING_STRANGE" }],
  evaluation: {
    status: "future_evaluation_state",
    current_evaluation_id: EVAL_ID,
    current_round: 1,
    revisions_used: 0,
    max_revisions: 2,
    current_acceptance_id: null,
  },
});
const unknownSnapshot = await fixtureSnapshot({
  summary: detail({ status: "running", sealed: false, pending: true, manifest: structuredClone(EVAL_MANIFEST) }),
  json: commonJson(unknownRaw, { evalDocs: true }),
  eventsText: [evt(9, "run_status_changed", { status: "mystery_status" })].join("\n") + "\n",
});
const unknownView = projectChecked(unknownSnapshot, EVAL_MANIFEST, "unknown enum literal preservation");
deepEq(
  unknownView.header.status,
  { known: false, raw: "mystery_status", source: "state", text: "未识别：mystery_status" },
  "unknown run status keeps literal in header"
);
deepEq(unknownView.tasks.unknown, [{ raw: "PAUSED_SOMEDAY", count: 1 }], "unknown task enum literal tally");
deepEq(unknownView.tickets.unknown, [{ raw: "RUNNING_STRANGE", count: 1 }], "unknown ticket enum literal tally");
eq(unknownView.tasks.entries.find((item) => item.status === "DONE")?.count, 0, "unknown task is not counted as known DONE");
const unknownExecute = expectStage(unknownView, "execute", "unknown", "存在未识别状态", "unknown enum literal preservation");
contains(unknownExecute.summary, "PAUSED_SOMEDAY", "unknown execute summary keeps literal");
eq(unknownView.evaluation.rawStatus, "future_evaluation_state", "unknown evaluation rawStatus kept");
eq(unknownView.evaluation.applicable, true, "unknown evaluation still applicable because enabled");
eq(unknownView.evaluation.available, true, "evaluation details available even with unknown state enum");
eq(unknownView.evaluation.detailNote, "评价状态未识别", "unknown evaluation detail note");
const unknownEval = expectStage(unknownView, "evaluate", "unknown", "未识别", "unknown enum literal preservation");
contains(unknownEval.summary, "future_evaluation_state", "unknown evaluation stage keeps literal");
contains(unknownEval.summary, "未识别", "unknown evaluation stage says unrecognized");
eq(unknownView.attention, "unknown", "unknown enum attention unknown");

// 8. Missing evaluation detail is not treated as a successful evaluation.
const missingEvalRaw = baseState({
  seq: 11,
  status: "needs_human",
  tasks: [{ id: "T1.1", status: "DONE" }],
  tickets: [],
  evaluation: {
    status: "running",
    cycle_id: "cycle-0001",
    current_round: 1,
    current_acceptance_id: null,
  },
});
const missingEvalSnapshot = await fixtureSnapshot({
  summary: detail({ status: "needs_human", sealed: false, manifest: structuredClone(EVAL_MANIFEST) }),
  json: commonJson(missingEvalRaw),
});
eq(missingEvalSnapshot.evaluation.status, "missing", "RunStore records unavailable evaluation detail");
const missingEvalView = projectChecked(missingEvalSnapshot, EVAL_MANIFEST, "missing evaluation detail");
const missingEvalStage = expectStage(missingEvalView, "evaluate", "unknown", "评价详情不可用", "missing evaluation detail");
contains(missingEvalStage.summary, "详情缺失，不据此判定评价成功", "missing evaluation stage explains missing detail and refuses success inference");
contains(missingEvalStage.summary, "评价中", "missing evaluation stage preserves raw status display");
eq(missingEvalView.evaluation.applicable, true, "missing evaluation detail still reports enabled");
eq(missingEvalView.evaluation.available, false, "missing evaluation detail available false");
eq(missingEvalView.evaluation.rawStatus, "running", "missing evaluation keeps rawStatus");
eq(missingEvalView.evaluation.round, 1, "missing evaluation keeps round");
eq(missingEvalView.evaluation.sliceStatus, "missing", "missing evaluation sliceStatus missing");
eq(missingEvalView.evaluation.detailNote, "评价详情缺失", "missing evaluation detailNote");
eq(missingEvalView.attention, "unknown", "missing evaluation attention unknown");
check(
  missingEvalView.issues.some((item) => item.source === "evaluation.json" && item.status === "missing"),
  "missing evaluation detail leaves visible issue"
);
check(missingEvalStage.tone !== "done", "missing evaluation detail must not be done");

// 9. Missing / malformed tasks never become a fabricated zero tally.
const missingTasksState = { run_id: RUN, seq: 3, status: "running" };
const missingTasksSnapshot = await fixtureSnapshot({
  summary: detail({
    status: "running", sealed: false, pending: true, manifest: structuredClone(LEGACY_MANIFEST),
    state: { seq: 3, status: "running", taskCount: 0, ticketCount: 0, pendingCount: 0 },
  }),
  json: commonJson(missingTasksState),
});
const missingTasksView = projectChecked(missingTasksSnapshot, LEGACY_MANIFEST, "missing tasks no fabricated zero");
deepEq(missingTasksView.tasks, { total: null, entries: [], unknown: [] }, "missing tasks tally unavailable not zero");
deepEq(missingTasksView.tickets, { total: null, entries: [], unknown: [] }, "missing tickets tally unavailable not zero");
deepEq(missingTasksView.execution, { running: null, queued: null, quarantined: null }, "missing execution arrays unavailable not zero");
const missingTasksExecute = expectStage(missingTasksView, "execute", "unknown", "任务数据不可用", "missing tasks no fabricated zero");
contains(missingTasksExecute.summary, "缺失或结构不可用", "missing tasks execute summary explains unavailable");
contains(missingTasksExecute.summary, "不能当作空列表", "missing tasks execute summary refuses empty-list assumption");
expectStage(missingTasksView, "discuss", "unknown", "任务数据不可用", "missing tasks no fabricated zero");
expectStage(missingTasksView, "plan", "unknown", "任务数据不可用", "missing tasks no fabricated zero");
eq(missingTasksView.attention, "unknown", "missing tasks makes attention unknown");
check(missingTasksView.tasks.total !== 0, "missing tasks total is not fabricated zero");

const malformedTasksState = baseState({ seq: 4, status: "running", tasks: "not-an-array", tickets: [] });
const malformedTasksSnapshot = await fixtureSnapshot({
  summary: detail({
    status: "running", sealed: false, manifest: structuredClone(LEGACY_MANIFEST),
    state: { seq: 4, status: "running", taskCount: 0, ticketCount: 0, pendingCount: 0 },
  }),
  json: commonJson(malformedTasksState),
});
const malformedTasksView = projectChecked(malformedTasksSnapshot, LEGACY_MANIFEST, "malformed tasks no fabricated zero");
deepEq(malformedTasksView.tasks, { total: null, entries: [], unknown: [] }, "malformed tasks tally unavailable not zero");
eq(malformedTasksView.tickets.total, 0, "genuine empty tickets array stays zero");
deepEq(malformedTasksView.execution, { running: 0, queued: 0, quarantined: 0 }, "present empty execution arrays stay zero");
expectStage(malformedTasksView, "execute", "unknown", "任务数据不可用", "malformed tasks no fabricated zero");
check(
  malformedTasksView.issues.some((item) => item.source === "state.json" && item.message.includes("state.tasks 不是数组")),
  "malformed tasks shape leaves visible state projection issue"
);

// 10. Recent events: confirmed only, state.seq cutoff, arrival order, last five.
const eventState = baseState({ seq: 6, status: "running", tasks: [{ id: "T1.1", status: "RUNNING" }], tickets: [] });
const eventLines = [
  evt(1, "run_started"), evt(4, "run_status_changed", { status: "RUNNING" }),
  evt(2, "task_created", { task_id: "T1.1" }), evt(6, "ticket_selected", { ticket_id: "t-1" }),
  evt(3, "template_frozen"), evt(8, "run_completed"),
  evt(5, "run_status_changed", { status: "RUNNING" }), evt(9, "run_failed"),
];
const eventSnapshot = await fixtureSnapshot({
  summary: detail({ status: "running", sealed: false, pending: true, manifest: structuredClone(LEGACY_MANIFEST) }),
  json: commonJson(eventState),
  eventsText: eventLines.join("\n") + "\n",
});
deepEq(eventSnapshot.events.confirmed.map((item) => item.seq), [1, 4, 2, 6, 3, 5], "RunStore keeps confirmed arrival order <= seq");
deepEq(eventSnapshot.events.pending.map((item) => item.seq), [8, 9], "RunStore holds future events pending");
const eventView = projectChecked(eventSnapshot, LEGACY_MANIFEST, "recent aligned confirmed events");
eq(eventView.recentEvents.state, "ready", "aligned recent events ready");
eq(eventView.recentEvents.cutoff, 6, "aligned recent events cutoff");
deepEq(eventView.recentEvents.items.map((item) => item.seq), [4, 2, 6, 3, 5], "recent events are last five confirmed <= cutoff in arrival order");
eq(eventView.recentEvents.items.length, 5, "recent events exactly five");
const seq4Event = eventView.recentEvents.items.find((item) => item.seq === 4);
check(seq4Event !== undefined, "recent events retain seq 4");
eq(seq4Event.type, "run_status_changed", "recent event raw type");
eq(seq4Event.label, "运行状态变化", "recent event known label");
eq(seq4Event.ts, "2026-12-22T08:00:04Z", "recent event raw timestamp");
eq(seq4Event.detail, "status=RUNNING", "recent event detail projection");
contains(eventView.recentEvents.note, "只显示 seq ≤ 6 的最近 5 条已确认事件", "recent events note explains cutoff and window");
check(!eventView.recentEvents.items.some((item) => [1, 8, 9].includes(item.seq)), "oldest and beyond-cutoff events are excluded");

const directRecent = structuredClone(eventSnapshot);
directRecent.events = {
  ...directRecent.events,
  status: "ready",
  confirmed: [
    rawEvent(1, "run_started"), rawEvent(4, "run_status_changed", { status: "RUNNING" }),
    rawEvent(2, "future_event_96"), rawEvent(6, "ticket_selected", { ticket_id: "t-1" }),
    rawEvent(3, "template_frozen"), rawEvent(20, "run_completed"),
    rawEvent(5, "run_status_changed", { status: "RUNNING" }), rawEvent(9, "run_failed"),
  ],
  pending: [rawEvent(11, "run_started")],
  rejectedCount: 0, duplicateCount: 0, parseErrorCount: 0, outOfOrderCount: 0, resetCount: 0,
  lastCursor: { offset: 1 }, error: null,
};
const directRecentView = projectChecked(directRecent, LEGACY_MANIFEST, "recent cutoff filter and unknown event raw");
eq(directRecentView.recentEvents.state, "ready", "direct cutoff event view ready");
eq(directRecentView.recentEvents.cutoff, 6, "direct cutoff from authoritative state.seq");
deepEq(directRecentView.recentEvents.items.map((item) => item.seq), [4, 2, 6, 3, 5], "direct projection filters confirmed > cutoff and keeps last five arrival order");
const unknownEventItem = directRecentView.recentEvents.items.find((item) => item.seq === 2);
eq(unknownEventItem.type, "future_event_96", "unknown event raw type preserved");
eq(unknownEventItem.label, "未识别事件「future_event_96」", "unknown event raw literal preserved in label");
check(!directRecentView.recentEvents.items.some((item) => [1, 9, 11, 20].includes(item.seq)), "direct event view hides oldest, future and beyond-cutoff events");

const unalignedRaw = { ...eventState, seq: "six" };
const unalignedSnapshot = structuredClone(directRecent);
unalignedSnapshot.state = { status: "ready", data: projectState(unalignedRaw), raw: unalignedRaw, source: null, error: null };
const unalignedView = projectChecked(unalignedSnapshot, LEGACY_MANIFEST, "unaligned state seq hides events");
eq(unalignedView.recentEvents.state, "unavailable", "unaligned state seq recent events unavailable");
eq(unalignedView.recentEvents.cutoff, null, "unaligned state seq cutoff null");
deepEq(unalignedView.recentEvents.items, [], "unaligned state seq hides confirmed events");
contains(unalignedView.recentEvents.note, "权威 state.seq 不可用", "unaligned state seq note explains missing cutoff");
contains(unalignedView.recentEvents.note, "不展示未对齐事件", "unaligned state seq note explains hiding");
check(
  unalignedView.issues.some((item) => item.source === "state.json" && item.message.includes("state.seq")),
  "unaligned state seq leaves visible issue"
);

const noEventsSnapshot = structuredClone(directRecent);
noEventsSnapshot.events = {
  ...noEventsSnapshot.events,
  status: "missing",
  confirmed: [],
  pending: [],
  error: { kind: "missing", message: "events 缺失（独立探针）" },
};
const noEventsView = projectChecked(noEventsSnapshot, LEGACY_MANIFEST, "events slice missing hides events");
eq(noEventsView.recentEvents.state, "unavailable", "missing events slice recent events unavailable");
eq(noEventsView.recentEvents.cutoff, 6, "missing events slice keeps known cutoff metadata");
deepEq(noEventsView.recentEvents.items, [], "missing events slice hides events");
contains(noEventsView.recentEvents.note, "事件流缺失", "missing events note explains slice missing");
contains(noEventsView.recentEvents.note, "不展示未对齐事件", "missing events note explains hiding");

// 11. Missing summary leaves sealing unknown for both evaluation and legacy flows.
const missingSummaryEvalSnapshot = await fixtureSnapshot({
  summaryError: failResult("missing", "summary 缺失（独立探针）"),
  json: commonJson(sealedState, { evalDocs: true, acceptance: ACCEPTANCE_VALID }),
  eventsText: [evt(70, "run_completed")].join("\n") + "\n",
});
eq(missingSummaryEvalSnapshot.summary.status, "missing", "RunStore records missing summary");
eq(missingSummaryEvalSnapshot.acceptance.status, "ready", "valid acceptance still loaded when summary missing");
const missingSummaryEvalView = projectChecked(missingSummaryEvalSnapshot, EVAL_MANIFEST, "missing summary evaluation flow");
expectStage(missingSummaryEvalView, "evaluate", "done", "已接受", "missing summary evaluation flow");
const missingSummaryEvalAccept = expectStage(missingSummaryEvalView, "accept", "unknown", "封存状态不可用", "missing summary evaluation flow");
check(missingSummaryEvalAccept.tone !== "done", "missing summary evaluation acceptance must not become done");
contains(missingSummaryEvalAccept.summary, "验收记录有效（auto）", "missing summary acknowledges valid acceptance");
contains(missingSummaryEvalAccept.summary, "运行摘要不可用", "missing summary names unavailable summary");
contains(missingSummaryEvalAccept.summary, "无法确认是否已封存", "missing summary refuses sealing claim");
eq(missingSummaryEvalView.attention, "unknown", "missing summary evaluation attention unknown");
check(
  missingSummaryEvalView.issues.some((item) => item.source === "summary.json" && item.status === "missing" && item.message.includes("summary 缺失（独立探针）")),
  "missing summary leaves visible issue"
);

const missingSummaryLegacySnapshot = await fixtureSnapshot({
  summaryError: failResult("missing", "summary 缺失（独立探针）"),
  json: commonJson(baseState()),
});
eq(missingSummaryLegacySnapshot.summary.status, "missing", "legacy RunStore records missing summary");
const missingSummaryLegacyView = projectChecked(missingSummaryLegacySnapshot, LEGACY_MANIFEST, "missing summary legacy flow");
const missingSummaryLegacyAccept = expectStage(missingSummaryLegacyView, "accept", "unknown", "封存状态不可用", "missing summary legacy flow");
check(missingSummaryLegacyAccept.tone !== "done", "missing summary legacy acceptance must not become done");
contains(missingSummaryLegacyAccept.summary, "旧流程未启用评价", "missing summary legacy acknowledge old flow");
contains(missingSummaryLegacyAccept.summary, "运行摘要不可用", "missing summary legacy names unavailable summary");
contains(missingSummaryLegacyAccept.summary, "无法确认是否已验收封存", "missing summary legacy refuses sealing claim");
eq(missingSummaryLegacyView.attention, "unknown", "missing summary legacy attention unknown");

check(storeSnapshots >= 10, "probe built snapshots through real RunStore", String(storeSnapshots));
console.log("[probe96] PASS independent run-overview checks=" + checks + " realStoreSnapshots=" + storeSnapshots);
"""

TYPE_96 = r"""
import {
  projectRunOverview,
  type EvaluationSummary,
  type Evidence,
  type HealthStage,
  type HealthStatus,
  type HealthTone,
  type OverviewHeader,
  type OverviewIssue,
  type RecentEvent,
  type RecentEventsResult,
  type RunOverview,
  type StageId,
  type StageTarget,
  type StatusTally,
  type TallyEntry,
  type UnknownEntry,
  type WorkItem,
} from __OVERVIEW_JSON__;
import type {
  AcceptanceView,
  RunDataPort,
  RunDetail,
  RunSnapshot,
  StateSlice,
} from __CORE_JSON__;

declare const snapshot: RunSnapshot;
const view: RunOverview = projectRunOverview(snapshot, null);
const stageId: StageId = "accept";
const tone: HealthTone = "unknown";
const tones: readonly HealthTone[] = ["done", "active", "human", "blocked", "pending", "unknown", "not_applicable"];
const target: StageTarget = { kind: "evidence", viewId: "overview", anchor: "stage-accept", label: "查看依据", note: "只读依据" };
const evidence: Evidence = { source: "state.json", field: "state.evaluation", value: "缺失" };
const header: OverviewHeader = view.header;
const status: HealthStatus = header.status;
const stages: readonly HealthStage[] = view.stages;
const evaluation: EvaluationSummary = view.evaluation;
const recentEvents: RecentEventsResult = view.recentEvents;
const recent: readonly RecentEvent[] = recentEvents.items;
const tasks: StatusTally = view.tasks;
const entry: TallyEntry | undefined = tasks.entries[0];
const unknown: readonly UnknownEntry[] = tasks.unknown;
const item: WorkItem | undefined = view.attentionItems[0];
const issues: readonly OverviewIssue[] = view.issues;
const acceptStage: HealthStage | undefined = stages.find((item) => item.id === stageId);

declare const detail: RunDetail;
declare const state: StateSlice;
declare const acceptance: AcceptanceView;
declare const port: RunDataPort;
const snapshotPart: Pick<RunSnapshot, "state"> = { state };
const coreTypes: readonly [RunDetail, StateSlice, AcceptanceView, RunDataPort] = [detail, state, acceptance, port];

void [tone, tones, target, evidence, status, evaluation, recent, entry, unknown, item, issues, acceptStage, snapshotPart, coreTypes];

// @ts-expect-error snapshot is required
projectRunOverview();
// @ts-expect-error stage ids are closed
const invalidStageId: StageId = "not-a-stage";
void invalidStageId;
"""


def main() -> int:
    print(f"#96 independent verify | repo={REPO} | node={NODE} | npm={NPM}", flush=True)
    if not NODE:
        raise SystemExit("VERIFY_96_FAILED: node not found")
    if not NPM:
        raise SystemExit("VERIFY_96_FAILED: npm not found")
    prerequisites = [
        OVERVIEW_INDEX,
        CORE_RUN_INDEX,
        HEALTH_TEST,
        UI / "node_modules" / "vitest" / "vitest.mjs",
        UI / "node_modules" / "vite" / "bin" / "vite.js",
        UI / "node_modules" / "typescript" / "bin" / "tsc",
    ]
    for path in prerequisites:
        if not path.exists():
            raise SystemExit(f"VERIFY_96_FAILED: missing prerequisite {path}")

    with tempfile.TemporaryDirectory(prefix="se-verify-96-") as td:
        tmp = Path(td)
        probe = tmp / "probe96.mjs"
        probe.write_text(
            PROBE_96.replace("__OVERVIEW_URL__", json.dumps(OVERVIEW_INDEX.as_uri())).replace(
                "__CORE_URL__", json.dumps(CORE_RUN_INDEX.as_uri())
            ),
            encoding="utf-8",
        )
        run("probe96.mjs", [NODE, str(probe)], REPO, timeout=180)

        type_probe = tmp / "probe96-types.ts"
        type_probe.write_text(
            TYPE_96.replace("__OVERVIEW_JSON__", json.dumps(OVERVIEW_INDEX.as_posix())).replace(
                "__CORE_JSON__", json.dumps(CORE_RUN_INDEX.as_posix())
            ),
            encoding="utf-8",
        )
        tsconfig = tmp / "tsconfig.probe96.json"
        tsconfig.write_text(
            json.dumps(
                {
                    "extends": str((UI / "tsconfig.json").resolve()).replace("\\", "/"),
                    "compilerOptions": {"noEmit": True, "incremental": False, "types": []},
                    "include": [str(type_probe).replace("\\", "/")],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        run(
            "type-probe",
            [NODE, str(UI / "node_modules" / "typescript" / "bin" / "tsc"), "-p", str(tsconfig)],
            tmp,
            timeout=240,
        )
        run(
            "ui-tsc",
            [
                NODE,
                str(UI / "node_modules" / "typescript" / "bin" / "tsc"),
                "--noEmit",
                "-p",
                str(UI / "tsconfig.json"),
            ],
            UI,
            timeout=240,
        )
        run(
            "ui-vitest-focused",
            [
                NODE,
                str(UI / "node_modules" / "vitest" / "vitest.mjs"),
                "run",
                "src/modules/run-overview/health.test.ts",
                "--reporter=dot",
            ],
            UI,
            timeout=240,
        )
        run("ui-npm-build", [NPM, "--prefix", "src/ui", "run", "build"], REPO, timeout=480)

    print("\nVERIFY_96_OK independent ticket 96 verification passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
