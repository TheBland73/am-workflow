#!/usr/bin/env python3
"""Independent verifier for ticket #94: run store scheduling, views and hook.

This script owns no production code. It generates Node/Vitest probes in a
private temporary directory and imports only the public barrel of
src/ui/src/core/run. The implementation's own tests are not trusted or named.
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
INDEX = (UI / "src" / "core" / "run" / "index.ts").resolve()
NODE = shutil.which("node")
ENV = {**os.environ, "NO_COLOR": "1", "FORCE_COLOR": "0", "CI": "1"}


def run(label: str, args: list[str], cwd: Path, timeout: int = 480) -> None:
    print(f"\n$ [{label}] {' '.join(args)}", flush=True)
    now = time.monotonic()
    p = subprocess.run(
        args,
        cwd=str(cwd),
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    text = (p.stdout or "") + (p.stderr or "")
    print(text, flush=True)
    print(f"[{label}] exit={p.returncode} elapsed={time.monotonic() - now:.1f}s", flush=True)
    if p.returncode != 0:
        raise SystemExit(f"VERIFY_94_FAILED: {label} exited {p.returncode}")


PROBE_94 = r"""
import assert from "node:assert/strict";
const api = await import(__INDEX_URL__);
const { RunStore, useRunStore, KNOWN_EVENT_NAMES } = api;
let checks = 0;
function check(cond, msg) { if (!cond) { console.error("FAIL: " + msg); process.exitCode = 1; throw new Error(msg); } checks++; }
function eq(actual, expected, msg) {
  if (actual !== expected) { console.error("FAIL: " + msg + " | actual=" + JSON.stringify(actual) + " expected=" + JSON.stringify(expected)); process.exitCode = 1; throw new Error(msg); }
  checks++;
}
function jsonEq(actual, expected, msg) {
  const a = JSON.stringify(actual), b = JSON.stringify(expected);
  if (a !== b) { console.error("FAIL: " + msg + " | actual=" + a + " expected=" + b); process.exitCode = 1; throw new Error(msg); }
  checks++;
}
function isObj(v) { return v !== null && typeof v === "object" && !Array.isArray(v); }
function deferred() { let resolve, reject; const promise = new Promise((res, rej) => { resolve = res; reject = rej; }); return { promise, resolve, reject }; }
async function flush(n = 60) { for (let i = 0; i < n; i++) await Promise.resolve(); }
const ok = (data) => ({ ok: true, data });
const fail = (kind, message = kind, extra = {}) => ({ ok: false, error: { kind, message, ...extra } });
const RUN_A = "run-A", RUN_B = "run-B", EVID = "eval-0001", ACCID = "acceptance-0001";
const PASS = Symbol("pass-through");

const GOAL = { goal_id: "goal-0001", title: "Ship with confidence", summary: "Independent fixture goal" };
const REQUEST = { request_id: "request-0001", goal: "ship", constraints: ["deterministic"] };
const DECISION = { decision_id: "decision-0001", outcome: "pass" };
const INPUT = { snapshot_id: "snapshot-0001", inputs: ["goal", "repository"] };
const REVIEWS = {
  requirement: { reviewer: "requirement", verdict: "pass", findings: [] },
  feasibility: { reviewer: "feasibility", verdict: "pass", findings: [] },
  delivery: { reviewer: "delivery", verdict: "pass", findings: [] },
};
function baseAcceptance(patch = {}) {
  return {
    acceptance_id: ACCID, acceptance_kind: "auto", evaluation_id: EVID,
    decision_id: "decision-0001", human_decision_id: null,
    proposal_revision_id: "revision-0001", proposal_hash: "sha256:abc123",
    proposal_path: "proposals/revision-0001.json", accepted_at: "2026-12-22T10:00:00Z",
    waived_blocking_findings: [], conditions: [], advisory_findings: [{ id: "finding-1", severity: "advisory" }],
    ...patch,
  };
}
function makeResources() {
  const e = "evaluations/" + EVID;
  return new Map([
    ["targets/goal.json", GOAL],
    [e + "/request.json", REQUEST], [e + "/decision.json", DECISION], [e + "/input-snapshot.json", INPUT],
    [e + "/reviews/requirement.json", REVIEWS.requirement],
    [e + "/reviews/feasibility.json", REVIEWS.feasibility],
    [e + "/reviews/delivery.json", REVIEWS.delivery],
    ["acceptances/" + ACCID + ".json", baseAcceptance()],
  ]);
}
function makeState(runId = RUN_A, seq = 5, pointerPatch = {}) {
  return {
    seq, run_id: runId, status: "running", tasks: [], tickets: [], running: [], queue: [], quarantine: [],
    evaluation: {
      current_evaluation_id: EVID, current_acceptance_id: ACCID, current_cycle_id: "cycle-0001",
      current_proposal_revision_id: "revision-0001", current_proposal_hash: "sha256:abc123",
      last_decision_id: "decision-0001", current_round: 1, revisions_used: 1, max_revisions: 3,
      waiting_human: false, human_decision_ids: [], budget_adjustments: [], ...pointerPatch,
    }, warnings: [],
  };
}
function makeGraph() { return {
  workflow: { nodes: [
    { id: "node-start", type: "start", label: "Start" },
    { id: "node-work", type: "execute", label: "Build", role: "coder" },
    { id: "node-end", type: "end", label: "Done" },
  ], edges: [{ from: "node-start", to: "node-work" }, { from: "node-work", to: "node-end" }] }, tasks: [],
}; }
function makeLayout() { return { viewport: { x: 12, y: 24, zoom: 1.25 }, nodes: { "node-start": { x: 0, y: 0 }, "node-work": { x: 100, y: 50 }, "node-end": { x: 240, y: 0 } } }; }
function makeResourcesFor(runId) {
  const m = makeResources();
  m.set("state.json", makeState(runId, 5)); m.set("graph.json", makeGraph()); m.set("layout.json", makeLayout());
  return m;
}
function makeHarness() {
  const calls = [];
  const behavior = {
    listRuns: async () => ok([]),
    getRun: async (runId) => ok({ run_id: runId, title: "Run " + runId, status: "running" }),
    getCapabilities: async (runId) => ok({ flags: { pause: true, cancel: true } }),
    readJson: async (runId, path) => { const m = makeResourcesFor(runId); return m.has(path) ? ok(structuredClone(m.get(path))) : fail("missing", "resource not found: " + path); },
    readEvents: async (runId, cursor) => ok({ text: "", nextCursor: { offset: cursor ? cursor.offset : 0 }, reset: false }),
    readText: async () => fail("missing", "unused"), listDirectory: async () => ok({ path: "", entries: [] }),
  };
  const port = {};
  for (const name of Object.keys(behavior)) port[name] = async (...args) => { calls.push({ method: name, args }); return await behavior[name](...args); };
  return { port, calls, behavior, count(method, runId) { return calls.filter(c => c.method === method && (runId === undefined || c.args[0] === runId)).length; } };
}
function interceptJson(h, fn) {
  const base = h.behavior.readJson;
  h.behavior.readJson = async (runId, path, opt) => { const r = await fn(runId, path, opt); return r === PASS ? await base(runId, path, opt) : r; };
}
function createClock() {
  let now = 0, nextId = 1; const timers = new Map();
  function setTimeout(fn, ms) { const id = nextId++; timers.set(id, { id, at: now + Math.max(0, Number(ms) || 0), fn }); return id; }
  function clearTimeout(id) { timers.delete(id); }
  function pending() { return [...timers.values()].sort((a, b) => a.at - b.at || a.id - b.id); }
  async function flush(rounds = 60) { for (let i = 0; i < rounds; i++) await Promise.resolve(); }
  async function advance(ms) {
    const target = now + ms;
    for (let guard = 0; ; guard++) {
      const due = pending().find(t => t.at <= target);
      if (!due) break;
      if (guard > 100) throw new Error("timer advance loop");
      timers.delete(due.id); now = due.at; due.fn(); await flush();
    }
    now = target; await flush();
  }
  return { now: () => now, setTimeout, clearTimeout, pending, flush, advance };
}

async function testBasicAndStoreContract() {
  const h = makeHarness();
  const store = new RunStore(h.port, { autoStart: false });
  const s0 = store.getSnapshot();
  eq(s0.runId, null, "initial snapshot runId null"); eq(s0.state.status, "idle", "initial state idle");
  check(store.getSnapshot() === s0, "getSnapshot returns same reference while unchanged");
  let notifications = 0; const unsub = store.subscribe(() => notifications++);
  store.openRun(RUN_A);
  const opened = store.getSnapshot();
  eq(opened.runId, RUN_A, "openRun switches runId"); eq(opened.generation, 1, "first open generation 1");
  eq(opened.state.status, "idle", "autoStart false leaves idle"); eq(opened.visible, true, "Node default visible true");
  check(notifications > 0, "subscribe notified on openRun");
  const p = store.refresh();
  const loading = store.getSnapshot();
  eq(loading.state.status, "loading", "refresh marks state loading");
  eq(loading.summary.status, "loading", "refresh marks summary loading"); eq(loading.graph.status, "loading", "refresh marks graph loading");
  eq(loading.layout.status, "loading", "refresh marks layout loading"); eq(loading.capabilities.status, "loading", "refresh marks capabilities loading");
  eq(loading.events.status, "loading", "refresh marks events loading"); eq(loading.evaluation.status, "loading", "refresh marks evaluation loading"); eq(loading.acceptance.status, "loading", "refresh marks acceptance loading");
  await p;
  const s = store.getSnapshot();
  check(s !== loading && s !== opened, "completed refresh publishes new snapshot");
  eq(s.state.status, "ready", "state ready"); eq(s.graph.status, "ready", "graph ready"); eq(s.layout.status, "ready", "layout ready");
  eq(s.summary.status, "ready", "summary ready"); eq(s.capabilities.status, "ready", "capabilities ready");
  eq(s.events.status, "ready", "events ready"); eq(s.evaluation.status, "ready", "evaluation aggregate ready"); eq(s.acceptance.status, "ready", "acceptance ready");
  eq(s.state.error, null, "state error cleared"); eq(s.evaluation.error, null, "evaluation error cleared"); eq(s.acceptance.error, null, "acceptance error cleared");
  eq(s.state.data.runId, RUN_A, "StateView runId"); eq(s.state.data.seq, 5, "StateView seq");
  const raw = s.state.raw; check(isObj(raw) && raw.seq === 5 && raw.evaluation.current_evaluation_id === EVID, "state raw retains exact source shape");
  jsonEq(s.summary.data, { run_id: RUN_A, title: "Run " + RUN_A, status: "running" }, "summary stores RunDetail payload");
  eq(s.graph.data.nodes.length, 3, "GraphView nodes projected"); eq(s.graph.data.nodes.find(n => n.id === "node-work").label, "Build", "GraphView label preserved");
  eq(s.layout.data.valid, true, "LayoutView valid"); eq(s.layout.data.nodes["node-work"].x, 100, "LayoutView coordinates");
  jsonEq(s.capabilities.capabilities, { flags: { pause: true, cancel: true } }, "capabilities flags retained");
  eq(s.state.source.path, "state.json", "state source path"); eq(s.state.source.source, "api", "state source api");
  eq(s.graph.source.path, "graph.json", "graph source path"); eq(s.layout.source.path, "layout.json", "layout source path");
  for (const key of ["state", "graph", "layout"]) { eq(s[key].source.runId, RUN_A, key + " source runId"); }
  eq(s.evaluation.evaluationId, EVID, "evaluationId from state pointer");
  jsonEq(s.evaluation.goal, GOAL, "evaluation goal loaded from targets/goal.json");
  eq(s.evaluation.goalSource.path, "targets/goal.json", "goalSource path"); eq(s.evaluation.goalSource.source, "api", "goalSource api");
  jsonEq(s.evaluation.request, REQUEST, "evaluation request loaded"); jsonEq(s.evaluation.decision, DECISION, "evaluation decision loaded"); jsonEq(s.evaluation.inputSnapshot, INPUT, "evaluation input snapshot loaded");
  jsonEq(s.evaluation.reviews.requirement, REVIEWS.requirement, "requirement review"); jsonEq(s.evaluation.reviews.feasibility, REVIEWS.feasibility, "feasibility review"); jsonEq(s.evaluation.reviews.delivery, REVIEWS.delivery, "delivery review");
  eq(s.evaluation.warnings.length, 0, "valid evaluation has no warnings");
  eq(s.acceptance.acceptanceId, ACCID, "acceptanceId from state pointer"); eq(s.acceptance.record.valid, true, "acceptance record valid"); eq(s.acceptance.record.acceptanceKind.value, "auto", "acceptance kind auto");
  eq(s.acceptance.record.acceptanceId, ACCID, "acceptance record id");
  eq(h.count("getRun", RUN_A), 1, "one getRun request"); eq(h.count("getCapabilities", RUN_A), 1, "one capabilities request"); eq(h.count("readEvents", RUN_A), 1, "one events request");
  eq(h.count("readText"), 0, "store never reads raw text itself"); eq(h.count("listDirectory"), 0, "store never lists directories"); eq(h.count("listRuns"), 0, "store does not enumerate runs");
  const jsonPaths = h.calls.filter(c => c.method === "readJson").map(c => c.args[1]).sort();
  const expectedPaths = [
    "acceptances/acceptance-0001.json", "evaluations/eval-0001/decision.json", "evaluations/eval-0001/input-snapshot.json", "evaluations/eval-0001/request.json",
    "evaluations/eval-0001/reviews/delivery.json", "evaluations/eval-0001/reviews/feasibility.json", "evaluations/eval-0001/reviews/requirement.json", "graph.json", "layout.json", "state.json", "targets/goal.json",
  ].sort();
  jsonEq(jsonPaths, expectedPaths, "exact JSON resource set read on first cycle");
  const stateCall = h.calls.find(c => c.method === "readJson" && c.args[1] === "state.json");
  check(stateCall.args[2] && stateCall.args[2].signal instanceof AbortSignal, "state read receives AbortSignal");
  const evCall = h.calls.find(c => c.method === "readEvents"); eq(evCall.args[1], null, "first events cursor null"); check(evCall.args[2] && evCall.args[2].signal instanceof AbortSignal, "events read receives AbortSignal");
  check(h.calls.find(c => c.method === "getRun").args[1].signal instanceof AbortSignal, "summary read receives AbortSignal");
  check(store.getSnapshot() === s, "steady snapshot stable");

  const before = s; const p2 = store.refresh(); await p2; const after = store.getSnapshot();
  check(after !== before, "second cycle publishes new snapshot"); eq(h.count("getRun", RUN_A), 2, "second cycle re-fetches summary"); eq(h.count("readEvents", RUN_A), 2, "second cycle re-fetches events");
  eq(after.state.error, null, "success clears prior errors");
  let listCount = 0; const off = store.subscribe(() => listCount++); store.setVisible(false); check(listCount > 0, "selected store subscriber notified on visibility snapshot change"); off(); const stopped = listCount; store.setVisible(true); eq(listCount, stopped, "unsubscribe stops notifications");

  // store.select is an optional public helper in ticket 94; selector behavior is exercised through useRunStore below.
  const nBefore = notifications; unsub(); await store.refresh(); eq(notifications, nBefore, "main unsubscribe works");
  store.dispose();
  check(checks > 30, "basic section actually exercised many assertions");
}

async function testStateOrderingAndFailureModes() {
  // State must complete before events and pointer resources start.
  {
    const h = makeHarness(); const dState = deferred(); const base = h.behavior.readJson;
    h.behavior.readJson = async (runId, path, opt) => path === "state.json" ? await dState.promise : await base(runId, path, opt);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); const p = store.refresh(); await flush(30);
    eq(store.getSnapshot().state.status, "loading", "state pending while loading");
    check(h.count("getRun") === 1 && h.count("getCapabilities") === 1, "summary and capabilities in flight in parallel");
    check(h.count("readJson") === 3, "state in flight plus graph/layout independent reads: " + h.calls.filter(c => c.method === "readJson").map(c => c.args[1]));
    eq(h.count("readEvents"), 0, "events not requested before state succeeds");
    check(!h.calls.some(c => c.method === "readJson" && (c.args[1].startsWith("evaluations/") || c.args[1].startsWith("acceptances/") || c.args[1] === "targets/goal.json")), "pointer resources not requested before state succeeds");
    dState.resolve(ok(makeState(RUN_A, 5))); await p;
    const s = store.getSnapshot(); eq(s.state.status, "ready", "delayed state becomes ready"); eq(h.count("readEvents"), 1, "events requested after state success"); eq(s.acceptance.status, "ready", "acceptance requested after state success"); store.dispose();
  }
  // state missing/bad JSON/transport errors disable dependent resources but not independent ones.
  for (const [desc, response, status, kind] of [
    ["state 404", fail("missing", "no state"), "missing", "missing"],
    ["state forbidden", fail("forbidden", "denied"), "forbidden", "forbidden"],
    ["state transport network", fail("network", "offline"), "request-error", "network"],
    ["state malformed result", fail("malformed", "bad json"), "parse-error", "malformed"],
    ["state non-object", ok([1, 2, 3]), "parse-error", "malformed"],
  ]) {
    const h = makeHarness(); interceptJson(h, (runId, path) => path === "state.json" ? response : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const s = store.getSnapshot();
    eq(s.state.status, status, desc + " state status"); eq(s.state.error && s.state.error.kind, kind, desc + " state error kind"); eq(s.state.data, null, desc + " state data null");
    if (desc === "state non-object") jsonEq(s.state.raw, [1, 2, 3], desc + " preserves bad raw for diagnosis");
    eq(s.events.status, "missing", desc + " events timeline missing"); eq(h.count("readEvents"), 0, desc + " events fetch suppressed");
    eq(s.evaluation.status, "missing", desc + " evaluation missing"); eq(s.acceptance.status, "missing", desc + " acceptance missing");
    eq(h.count("getRun"), 1, desc + " summary independent"); eq(s.summary.status, "ready", desc + " summary remains ready"); eq(s.graph.status, "ready", desc + " graph remains ready"); eq(s.layout.status, "ready", desc + " layout remains ready");
    check(!h.calls.some(c => c.method === "readJson" && (c.args[1].startsWith("evaluations/") || c.args[1].startsWith("acceptances/") || c.args[1] === "targets/goal.json")), desc + " no pointer resource reads");
    store.dispose();
  }
}

async function testFailureMatrixAndStale() {
  // Summary mapping.
  for (const [kind, expected] of [["missing", "missing"], ["forbidden", "forbidden"], ["network", "request-error"], ["timeout", "request-error"], ["http", "request-error"], ["invalid-response", "request-error"], ["malformed", "parse-error"]]) {
    const h = makeHarness(); h.behavior.getRun = async () => fail(kind, "summary " + kind, { status: 503, code: "E_TEST" });
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const s = store.getSnapshot();
    eq(s.summary.status, expected, "summary maps " + kind); eq(s.summary.data, null, "summary null on first failure " + kind); eq(s.summary.error && s.summary.error.kind, kind, "summary error kind " + kind);
    eq(s.state.status, "ready", "summary failure does not affect state " + kind); eq(s.events.status, "ready", "summary failure does not affect events " + kind); eq(s.evaluation.status, "ready", "summary failure does not affect evaluation " + kind); store.dispose();
  }
  // Fresh failures for state-independent slices.
  const freshCases = [
    ["graph 404", (h) => interceptJson(h, (r, p) => p === "graph.json" ? fail("missing") : PASS), s => s.graph, "missing", "missing", "graph"],
    ["graph forbidden", (h) => interceptJson(h, (r, p) => p === "graph.json" ? fail("forbidden") : PASS), s => s.graph, "forbidden", "forbidden", "graph"],
    ["graph network", (h) => interceptJson(h, (r, p) => p === "graph.json" ? fail("network") : PASS), s => s.graph, "request-error", "network", "graph"],
    ["graph malformed JSON", (h) => interceptJson(h, (r, p) => p === "graph.json" ? fail("malformed") : PASS), s => s.graph, "parse-error", "malformed", "graph"],
    ["layout malformed", (h) => interceptJson(h, (r, p) => p === "layout.json" ? fail("malformed") : PASS), s => s.layout, "parse-error", "malformed", "layout"],
    ["layout invalid", (h) => interceptJson(h, (r, p) => p === "layout.json" ? ok({ viewport: null, nodes: { "node-start": { x: 0, y: 0 } } }) : PASS), s => s.layout, "parse-error", "malformed", "layout"],
    ["layout forbidden", (h) => interceptJson(h, (r, p) => p === "layout.json" ? fail("forbidden") : PASS), s => s.layout, "forbidden", "forbidden", "layout"],
    ["capabilities network", (h) => { h.behavior.getCapabilities = async () => fail("network"); }, s => s.capabilities, "request-error", "network", "capabilities"],
    ["capabilities forbidden", (h) => { h.behavior.getCapabilities = async () => fail("forbidden"); }, s => s.capabilities, "forbidden", "forbidden", "capabilities"],
    ["capabilities missing", (h) => { h.behavior.getCapabilities = async () => fail("missing"); }, s => s.capabilities, "missing", "missing", "capabilities"],
    ["capabilities invalid shape", (h) => { h.behavior.getCapabilities = async () => ok({ flags: "nope" }); }, s => s.capabilities, "request-error", "invalid-response", "capabilities"],
  ];
  for (const [desc, mutate, pick, expectedStatus, expectedKind, key] of freshCases) {
    const h = makeHarness(); mutate(h); const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const s = store.getSnapshot(); const slice = pick(s);
    eq(slice.status, expectedStatus, desc + " status"); eq(slice.error && slice.error.kind, expectedKind, desc + " error kind");
    if (key === "graph") eq(slice.data, null, desc + " graph data null"); if (key === "layout") eq(slice.data, null, desc + " layout data null");
    if (key === "capabilities") jsonEq(slice.capabilities, { flags: {} }, desc + " unknown capabilities default closed"); eq(s.state.status, "ready", desc + " state independent");
    store.dispose();
  }

  {
    const h = makeHarness(); interceptJson(h, (r, p) => p === "graph.json" ? ok({ nodes: "not-an-array" }) : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const g = store.getSnapshot().graph;
    eq(g.status, "ready", "graph object with missing sections is safely projected, not fatal"); eq(g.error, null, "graph partial object has no fatal error"); check(g.data && g.data.warnings.length > 0, "graph partial object surfaces warnings"); check(g.data && g.data.nodes.length === 0, "graph partial object does not invent nodes"); store.dispose();
  }
  // Stale retention: last good data/source/view survives transport failure.
  async function staleCase(key, mutate, kind, verify) {
    const h = makeHarness(); const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const before = store.getSnapshot(); mutate(h); await store.refresh(); const after = store.getSnapshot();
    eq(after[key].status, kind === "invalid-response" || kind === "timeout" || kind === "network" || kind === "http" ? "stale" : "stale", key + " transport failure becomes stale " + kind);
    eq(after[key].error && after[key].error.kind, kind, key + " stale error kind"); await verify(before[key], after[key], before, after, store); store.dispose();
  }
  await staleCase("graph", h => interceptJson(h, (r, p) => p === "graph.json" ? fail("network") : PASS), "network", async (a, b) => { check(b.data === a.data, "graph stale retains same GraphView"); check(b.raw === a.raw, "graph stale retains same raw"); eq(b.source.path, "graph.json", "graph stale source keeps path"); eq(b.source.source, "cache", "graph stale source marks cache"); });
  await staleCase("layout", h => interceptJson(h, (r, p) => p === "layout.json" ? fail("timeout") : PASS), "timeout", async (a, b) => { check(b.data === a.data, "layout stale retains same LayoutView"); check(b.raw === a.raw, "layout stale retains raw"); eq(b.source.path, "layout.json", "layout stale source keeps path"); });
  await staleCase("summary", h => { h.behavior.getRun = async () => fail("invalid-response"); }, "invalid-response", async (a, b, before, after) => { check(b.data === a.data, "summary stale retains RunDetail"); eq(b.source && b.source.path, a.source && a.source.path, "summary stale source path retained"); eq(after.state.status, "ready", "summary stale does not poison state"); });
  await staleCase("capabilities", h => { h.behavior.getCapabilities = async () => fail("network"); }, "network", async (a, b) => { check(b.capabilities === a.capabilities, "capabilities stale retains same flags object"); jsonEq(b.capabilities.flags, { pause: true, cancel: true }, "capability flags still present"); });
  await staleCase("evaluation", h => interceptJson(h, (r, p) => p.endsWith("/reviews/delivery.json") ? fail("network") : PASS), "network", async (a, b) => { check(b.goal === a.goal, "evaluation stale keeps goal"); check(b.request === a.request, "evaluation stale keeps request"); check(b.reviews === a.reviews, "evaluation stale keeps reviews"); check(b.goalSource === a.goalSource, "evaluation stale keeps goalSource"); eq(b.evaluationId, EVID, "evaluation stale keeps evaluationId"); });
  await staleCase("acceptance", h => interceptJson(h, (r, p) => p === "acceptances/" + ACCID + ".json" ? fail("network") : PASS), "network", async (a, b) => { check(b.record === a.record, "acceptance stale retains same record"); eq(b.acceptanceId, ACCID, "acceptance stale keeps id"); });

  // 404 after good is authoritative missing, not stale. Forbidden clears data and is visible.
  {
    const h = makeHarness(); const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh();
    interceptJson(h, (r, p) => p === "graph.json" ? fail("missing") : p === "acceptances/" + ACCID + ".json" ? fail("forbidden") : PASS);
    await store.refresh(); const s = store.getSnapshot(); eq(s.graph.status, "missing", "graph 404 after good is missing"); eq(s.graph.data, null, "graph missing clears data"); eq(s.graph.error && s.graph.error.kind, "missing", "graph missing error");
    eq(s.acceptance.status, "forbidden", "acceptance forbidden after good is forbidden"); eq(s.acceptance.record, null, "acceptance forbidden clears record"); eq(s.acceptance.error && s.acceptance.error.kind, "forbidden", "acceptance forbidden error"); store.dispose();
  }
}

async function testEvaluationAndAcceptanceContracts() {
  // No pointer -> missing, zero resource reads.
  {
    const h = makeHarness(); interceptJson(h, (r, p) => p === "state.json" ? ok({ ...makeState(RUN_A, 5), evaluation: null }) : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const s = store.getSnapshot();
    eq(s.evaluation.status, "missing", "no evaluation pointer -> missing"); eq(s.acceptance.status, "missing", "no acceptance pointer -> missing");
    eq(s.evaluation.evaluationId, null, "missing evaluation id null"); eq(s.evaluation.goal, null, "missing evaluation goal null"); eq(s.acceptance.record, null, "missing acceptance record null"); eq(s.acceptance.acceptanceId, null, "missing acceptance id null");
    eq(h.calls.filter(c => c.method === "readJson").length, 3, "no pointer reads without pointers"); store.dispose();
  }
  // Invalid pointers must be skipped with warnings and must never become paths.
  for (const [eid, aid] of [["eval-1", "acceptance-0001/../x"], ["eval-00001", "acceptance-0001x"], ["../eval-0001", "acceptance-0001\n"], [42, "acceptance-1"]]) {
    const h = makeHarness(); const badPointer = { current_evaluation_id: eid, current_acceptance_id: aid };
    interceptJson(h, (r, p) => p === "state.json" ? ok(makeState(RUN_A, 5, badPointer)) : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const s = store.getSnapshot();
    eq(h.calls.filter(c => c.method === "readJson").length, 3, "invalid pointers cause no resource fetch " + String(eid) + "/" + String(aid));
    check(s.evaluation.warnings.length > 0, "invalid evaluation pointer warning eid=" + String(eid) + " aid=" + String(aid) + " status=" + s.evaluation.status + " stateEval=" + JSON.stringify(s.state.data && s.state.data.evaluation && {e:s.state.data.evaluation.currentEvaluationId,a:s.state.data.evaluation.currentAcceptanceId})); check(s.acceptance.warnings.length > 0, "invalid acceptance pointer warning eid=" + String(eid) + " aid=" + String(aid) + " status=" + s.acceptance.status);
    check(s.evaluation.status === "ready" || s.evaluation.status === "missing", "invalid eval pointer nonfatal"); check(s.acceptance.status === "missing" || s.acceptance.status === "ready", "invalid acceptance pointer nonfatal");
    eq(s.evaluation.goal, null, "invalid eval pointer leaves goal null"); eq(s.evaluation.request, null, "invalid eval pointer leaves request null"); eq(s.acceptance.record, null, "invalid acceptance pointer leaves record null");
    store.dispose();
  }
  // One missing eval resource: nonfatal, target/reviews become null, others remain.
  for (const [rel, field, group] of [["reviews/delivery.json", "delivery", "reviews"], ["request.json", "request", null]]) {
    const h = makeHarness(); interceptJson(h, (r, p) => p === "evaluations/" + EVID + "/" + rel ? fail("missing") : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const ev = store.getSnapshot().evaluation;
    eq(ev.status, "ready", "missing " + rel + " keeps aggregate ready"); eq(ev.evaluationId, EVID, "missing resource keeps evaluation id"); eq(ev.goal ? true : false, true, "missing resource keeps goal");
    if (group) { eq(ev.reviews[field], null, "missing " + rel + " becomes null"); check(ev.reviews.requirement && ev.reviews.feasibility, "other reviews still loaded"); }
    else { eq(ev.request, null, "missing request is null"); check(ev.decision && ev.inputSnapshot, "other request files still loaded"); }
    eq(store.getSnapshot().acceptance.status, "ready", "evaluation partial does not affect acceptance"); store.dispose();
  }
  // Malformed / wrongly shaped individual eval resource is isolated and warned.
  for (const bad of [fail("malformed", "bad json"), ok([1, 2, 3])]) {
    const h = makeHarness(); interceptJson(h, (r, p) => p === "evaluations/" + EVID + "/reviews/delivery.json" ? bad : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const ev = store.getSnapshot().evaluation;
    eq(ev.status, "ready", "malformed one eval resource keeps aggregate nonfatal ready"); eq(ev.reviews.delivery, null, "malformed review is not guessed"); check(ev.reviews.requirement && ev.reviews.feasibility, "other reviews survive malformed peer"); check(ev.warnings.length > 0, "malformed eval resource is warned"); store.dispose();
  }
  // Eval network/forbidden.
  {
    const h = makeHarness(); interceptJson(h, (r, p) => p.endsWith("/reviews/delivery.json") ? fail("network") : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); let s = store.getSnapshot(); eq(s.evaluation.status, "request-error", "eval transport without old data is request-error"); eq(s.evaluation.error && s.evaluation.error.kind, "network", "eval transport error kind"); eq(s.acceptance.status, "ready", "acceptance independent from eval transport"); store.dispose();
  }
  {
    const h = makeHarness(); interceptJson(h, (r, p) => p.endsWith("/reviews/delivery.json") ? fail("forbidden") : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); let s = store.getSnapshot(); eq(s.evaluation.status, "forbidden", "eval forbidden is forbidden"); eq(s.evaluation.error && s.evaluation.error.kind, "forbidden", "eval forbidden error kind"); eq(s.evaluation.goal, null, "eval forbidden exposes no goal"); store.dispose();
  }
  // Acceptance response mapping and projection gating.
  for (const [desc, response, expectedStatus, expectedKind, recordCheck] of [
    ["acceptance 404", fail("missing"), "missing", null, null],
    ["acceptance forbidden", fail("forbidden"), "forbidden", "forbidden", null],
    ["acceptance network", fail("network"), "request-error", "network", null],
    ["acceptance malformed JSON", fail("malformed"), "parse-error", "malformed", null],
    ["acceptance invalid shape", ok({ acceptance_id: ACCID, acceptance_kind: "auto" }), "parse-error", "malformed", (r) => { check(r !== null && isObj(r), "invalid acceptance keeps projected record"); eq(r.valid, false, "invalid acceptance record flagged invalid"); eq(r.acceptanceId, ACCID, "invalid acceptance preserves known id"); }],
    ["acceptance mismatched id", ok(baseAcceptance({ acceptance_id: "acceptance-0002" })), "parse-error", "malformed", (r) => { check(r !== null, "mismatch keeps projected record for diagnosis"); eq(r.acceptanceId, "acceptance-0002", "mismatch record preserves actual id"); }],
  ]) {
    const h = makeHarness(); interceptJson(h, (r, p) => p === "acceptances/" + ACCID + ".json" ? response : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const acc = store.getSnapshot().acceptance;
    eq(acc.status, expectedStatus, desc + " status"); eq(acc.error === null ? null : acc.error.kind, expectedKind, desc + " error kind");
    if (recordCheck) recordCheck(acc.record); else eq(acc.record, null, desc + " record null"); store.dispose();
  }
  // Valid human_waiver passes through the shared projection untouched.
  {
    const h = makeHarness(); const waiver = baseAcceptance({ acceptance_kind: "human_waiver", human_decision_id: "human-decision-0001", waived_blocking_findings: ["finding-0001"], conditions: ["documented waiver"] });
    interceptJson(h, (r, p) => p === "acceptances/" + ACCID + ".json" ? ok(waiver) : PASS);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const s = store.getSnapshot();
    eq(s.acceptance.status, "ready", "valid human_waiver ready"); eq(s.acceptance.record.valid, true, "valid human_waiver projection valid"); eq(s.acceptance.record.acceptanceKind.value, "human_waiver", "human_waiver kind"); eq(s.acceptance.record.humanDecisionId, "human-decision-0001", "human decision retained"); jsonEq(s.acceptance.record.waivedBlockingFindings, ["finding-0001"], "waived finding retained"); store.dispose();
  }
  // Acceptance 404 after successful load is missing, not stale.
  {
    const h = makeHarness(); const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); await store.refresh(); const good = store.getSnapshot().acceptance.record;
    interceptJson(h, (r, p) => p === "acceptances/" + ACCID + ".json" ? fail("missing") : PASS); await store.refresh(); const acc = store.getSnapshot().acceptance;
    eq(acc.status, "missing", "acceptance disappears after 404"); eq(acc.record, null, "acceptance cleared on 404"); check(good !== null, "precondition prior acceptance existed"); store.dispose();
  }
}

const EVENT_LINE = (seq, event, payload, runId = RUN_A) => JSON.stringify({ run_id: runId, seq, event, ...(payload === undefined ? {} : { payload }) });
async function testEvents() {
  eq(KNOWN_EVENT_NAMES instanceof Set, true, "KNOWN_EVENT_NAMES is exported Set");
  const expectedNames = ["run_started", "template_frozen", "task_created", "ticket_selected", "ticket_dispatched", "ticket_finished", "outcome_derived", "retry_scheduled", "quarantine_created", "adjudication_received", "human_accept", "merge_completed", "changelog_appended", "task_graph_sealed", "run_status_changed", "config_error", "startup_reconciled", "run_completed", "run_failed", "doc_status_changed", "goal_snapshot_frozen", "evaluation_round_started", "evaluation_review_completed", "evaluation_decision_recorded", "evaluation_author_revised", "evaluation_acceptance_recorded", "evaluation_human_decision_recorded", "evaluation_terminated"];
  eq(KNOWN_EVENT_NAMES.size, 28, "exactly 28 known events"); for (const n of expectedNames) check(KNOWN_EVENT_NAMES.has(n), "known event " + n); check(Object.isFrozen(KNOWN_EVENT_NAMES), "KNOWN_EVENT_NAMES frozen");
  let currentSeq = 5; const h = makeHarness(); const base = h.behavior.readJson;
  h.behavior.readJson = async (runId, path, opt) => path === "state.json" ? ok(makeState(runId, currentSeq)) : await base(runId, path, opt);
  const eventCalls = []; const scripts = [];
  h.behavior.readEvents = async (runId, cursor, opt) => { eventCalls.push({ runId, cursor: cursor ? { ...cursor } : null, signal: opt && opt.signal }); const fn = scripts.shift(); if (!fn) throw new Error("unexpected extra readEvents"); return fn(cursor); };
  const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A);
  const l1 = "   ", lBad = "not json", lZero = EVENT_LINE(0, "run_started"), l6 = EVENT_LINE(6, "run_started", { n: 6, mark: "first-6" }), l3 = EVENT_LINE(3, "task_created", { name: "three" }), lForeign = EVENT_LINE(4, "run_started", { who: "other" }, "run-other"), lUnknown = EVENT_LINE(4, "astrology"), l7 = EVENT_LINE(7, "run_started", { mark: "seven" }), lDup6 = EVENT_LINE(6, "run_started", { mark: "duplicate-6" }), l2 = EVENT_LINE(2, "run_failed", { code: "two" }), l5 = EVENT_LINE(5, "ticket_finished", { n: 5 }), l9 = EVENT_LINE(9, "run_completed", { mark: "nine" }), lNoSeq = JSON.stringify({ run_id: RUN_A, event: "run_started" }), lStrSeq = JSON.stringify({ run_id: RUN_A, seq: "10", event: "run_started" }), lBadEvent = JSON.stringify({ run_id: RUN_A, seq: 9, event: 123 }), lArr = "[1,2]";
  const lines1 = ["", lBad, lZero, l6, l3, lForeign, lUnknown, l7, lDup6, l2, l5, lBadEvent, lNoSeq, lStrSeq, lArr, "   "];
  scripts.push(() => ok({ text: lines1.join("\n"), nextCursor: { offset: 500 }, reset: false }));
  await store.refresh(); let s = store.getSnapshot(); let ev = s.events;
  eq(eventCalls.length, 1, "one events request first cycle"); eq(eventCalls[0].cursor, null, "initial cursor null"); eq(eventCalls[0].runId, RUN_A, "events run id"); check(eventCalls[0].signal instanceof AbortSignal, "events signal"); eq(eventCalls[0].signal.aborted, false, "events signal active");
  eq(ev.status, "ready", "events ready"); eq(ev.error, null, "events error null"); eq(ev.parseErrorCount, 6, "bad JSON/non-positive/non-string event/missing seq/non-object all parse errors"); eq(ev.rejectedCount, 2, "foreign run and unknown event rejected separately"); eq(ev.duplicateCount, 1, "duplicate seq discarded"); eq(ev.outOfOrderCount, 3, "out of order non-duplicate count"); eq(ev.resetCount, 0, "no reset yet");
  jsonEq(ev.confirmed.map(e => e.seq), [3, 2, 5], "confirmed seq<=state.seq keep arrival order (not sorted)"); jsonEq(ev.pending.map(e => e.seq), [6, 7], "pending seq>state.seq keep arrival order"); eq(ev.lastCursor.offset, 500, "cursor updated to nextCursor.offset");
  eq(ev.confirmed[0].rawLine, l3, "confirmed rawLine exact source line"); eq(ev.pending[0].rawLine, l6, "pending rawLine exact source line"); eq(ev.pending[0].raw.event, "run_started", "RunEvent.raw parsed event"); eq(ev.pending[0].raw.payload.mark, "first-6", "RunEvent.raw payload retained"); eq(ev.pending[0].rawLine === lDup6, false, "duplicate first arrival kept, later discarded");
  eq(ev.confirmed[0].raw.payload.name, "three", "parsed raw payload on confirmed event");
  // State advances to 7, incremental events 9 then duplicate 9.
  currentSeq = 7; scripts.push(() => ok({ text: l9 + "\n" + l9, nextCursor: { offset: 650 }, reset: false })); await store.refresh(); ev = store.getSnapshot().events;
  eq(eventCalls.length, 2, "second events read"); eq(eventCalls[1].cursor.offset, 500, "readEvents resumes from prior cursor.offset"); eq(eventCalls[1].cursor.offset, 500, "second cursor exact");
  jsonEq(ev.confirmed.map(e => e.seq), [6, 3, 7, 2, 5], "new confirmed events keep arrival order after state catches up (not sorted)"); jsonEq(ev.pending.map(e => e.seq), [9], "new event above new state stays pending"); eq(ev.duplicateCount, 2, "incremental duplicate increments"); eq(ev.outOfOrderCount, 3, "inorder new seq does not change outOfOrder"); eq(ev.lastCursor.offset, 650, "cursor advances to 650");
  // State rolls back to 4: nothing is dropped, confirmed beyond 4 moves back to pending in arrival order.
  currentSeq = 4; scripts.push(() => ok({ text: "", nextCursor: { offset: 660 }, reset: false })); await store.refresh(); ev = store.getSnapshot().events;
  eq(eventCalls.length, 3, "third events read"); eq(eventCalls[2].cursor.offset, 650, "third cursor from prior offset");
  jsonEq(ev.confirmed.map(e => e.seq), [3, 2], "rollback moves >state.seq out of confirmed"); jsonEq(ev.pending.map(e => e.seq), [6, 7, 5, 9], "rollback keeps all arrivals and moves high seq back to pending in arrival order (not loss, not sort)");
  eq(ev.duplicateCount, 2, "rollback does not change duplicate count"); eq(ev.outOfOrderCount, 3, "rollback does not invent outOfOrder"); eq(ev.lastCursor.offset, 660, "empty incremental batch still advances cursor");
  // Missing state.seq makes timeline unavailable, preserves ledger/counters, sends no events request.
  const seqBefore = currentSeq; currentSeq = null; await store.refresh(); s = store.getSnapshot(); ev = s.events;
  eq(eventCalls.length, 3, "no readEvents when state.seq unavailable"); eq(ev.status, "missing", "events unavailable when state seq missing"); check(ev.error && ev.error.kind === "missing", "events unavailable error kind missing"); check(ev.error && /seq/i.test(ev.error.message), "events unavailable error mentions seq");
  jsonEq(ev.confirmed, [], "unavailable timeline has no confirmed"); jsonEq(ev.pending, [], "unavailable timeline has no pending"); eq(ev.parseErrorCount, 6, "unavailable preserves parse count"); eq(ev.rejectedCount, 2, "unavailable preserves reject count"); eq(ev.duplicateCount, 2, "unavailable preserves duplicate count"); eq(ev.outOfOrderCount, 3, "unavailable preserves order count"); eq(ev.lastCursor.offset, 660, "unavailable preserves last cursor");
  if (seqBefore === 4) check(s.state.data && s.state.data.seq === null, "StateView seq null when schema null");
  // Next cycle with state seq 8 and reset full batch: clears ledger, counters cumulative, accepts repeated seq 3.
  currentSeq = 8; const r3 = EVENT_LINE(3, "task_created", { mark: "after-reset" }), r11 = EVENT_LINE(11, "run_completed", { mark: "eleven" }), rDup = EVENT_LINE(3, "task_created", { mark: "dup-after-reset" });
  scripts.push(() => ok({ text: [r3, r11, rDup].join("\n"), nextCursor: { offset: 900 }, reset: true })); await store.refresh(); ev = store.getSnapshot().events;
  eq(eventCalls.length, 4, "reset cycle reads events"); eq(eventCalls[3].cursor.offset, 660, "reset request resumes previous last cursor"); eq(ev.resetCount, 1, "reset counter incremented"); eq(ev.parseErrorCount, 6, "parse count cumulative across reset"); eq(ev.rejectedCount, 2, "reject count cumulative across reset"); eq(ev.duplicateCount, 3, "duplicate after reset increments"); eq(ev.outOfOrderCount, 3, "reset clears seen/order baseline");
  jsonEq(ev.confirmed.map(e => e.seq), [3], "reset clears old events and confirms new seq<=state.seq"); jsonEq(ev.pending.map(e => e.seq), [11], "reset pending new seq>state.seq"); eq(ev.confirmed[0].raw.payload.mark, "after-reset", "reset keeps first occurrence after clearing seen"); eq(ev.lastCursor.offset, 900, "reset cursor updated"); eq(ev.status, "ready", "events ready after reset"); store.dispose();

  // Network failure after good timeline -> stale preserves events/counters; forbidden/missing visible, never silent empty.
  const h2 = makeHarness(); let seq2 = 5; let mode = "good"; const b2 = h2.behavior.readJson; h2.behavior.readJson = async (runId, path, opt) => path === "state.json" ? ok(makeState(runId, seq2)) : await b2(runId, path, opt);
  h2.behavior.readEvents = async (runId, cursor, opt) => mode === "good" ? ok({ text: EVENT_LINE(3, "task_created") + "\n" + EVENT_LINE(6, "run_started"), nextCursor: { offset: 100 }, reset: false }) : fail(mode, "events " + mode);
  const store2 = new RunStore(h2.port, { autoStart: false }); store2.openRun(RUN_A); await store2.refresh(); let good = store2.getSnapshot().events; check(good.confirmed.length === 1 && good.pending.length === 1, "precondition events loaded");
  mode = "network"; await store2.refresh(); let stale = store2.getSnapshot().events; eq(stale.status, "stale", "events network after good is stale"); eq(stale.error && stale.error.kind, "network", "events stale error network"); jsonEq(stale.confirmed.map(e => e.seq), [3], "events stale retains confirmed"); jsonEq(stale.pending.map(e => e.seq), [6], "events stale retains pending"); eq(stale.lastCursor.offset, 100, "events stale retains cursor"); eq(stale.parseErrorCount, 0, "events stale retains counters");
  mode = "forbidden"; await store2.refresh(); let forb = store2.getSnapshot().events; eq(forb.status, "forbidden", "events forbidden visible"); eq(forb.error && forb.error.kind, "forbidden", "events forbidden error kind");
  mode = "missing"; await store2.refresh(); eq(store2.getSnapshot().events.status, "missing", "events 404 maps missing"); eq(store2.getSnapshot().events.error && store2.getSnapshot().events.error.kind, "missing", "events missing error kind");
  mode = "network"; await store2.refresh(); eq(store2.getSnapshot().events.status, "stale", "events network after retained ledger is stale (old good events still available)"); jsonEq(store2.getSnapshot().events.confirmed.map(e => e.seq), [3], "events stale after missing restores previously retained data"); store2.dispose();
}

async function testConcurrencyAndCancellation() {
  // Single-flight queue: multiple refresh calls during one cycle coalesce to one trailing cycle.
  {
    const h = makeHarness(); let runCalls = 0, release; h.behavior.getRun = async (runId, opt) => { runCalls++; if (runCalls === 1) return await new Promise(res => { release = () => res(ok({ run_id: runId, title: "delayed-first" })); }); return ok({ run_id: runId, title: "fresh-second" }); };
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); const p0 = store.refresh(); await flush(50); eq(runCalls, 1, "initial cycle in flight, no overlap"); eq(typeof release, "function", "first summary deferred");
    const p1 = store.refresh(), p2 = store.refresh(); await flush(30); eq(runCalls, 1, "refresh during running cycle does not launch concurrent cycle");
    eq(store.getSnapshot().summary.status, "loading", "summary still loading while its request is held"); eq(store.getSnapshot().state.status, "ready", "state slice publishes independently while summary request is still held");
    release(); await Promise.all([p0, p1, p2]); eq(runCalls, 2, "coalesced trailing refresh runs exactly once after first cycle"); eq(h.calls.filter(c => c.method === "readJson" && c.args[1] === "state.json").length, 2, "trailing cycle re-reads state once"); eq(h.count("readEvents"), 2, "trailing cycle re-reads events once"); eq(store.getSnapshot().summary.data.title, "fresh-second", "trailing refresh supplies latest data"); store.dispose();
  }
  // Switching run aborts old request; late old resolve and reject cannot touch new run.
  {
    const h = makeHarness(); const dState = deferred(), dRun = deferred(); const baseRun = h.behavior.getRun, base = h.behavior.readJson;
    h.behavior.getRun = async (runId, opt) => runId === RUN_A ? await dRun.promise : await baseRun(runId, opt);
    h.behavior.readJson = async (runId, path, opt) => runId === RUN_A && path === "state.json" ? await dState.promise : await base(runId, path, opt);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); const pA = store.refresh(); await flush(40);
    const callA = h.calls.find(c => c.method === "readJson" && c.args[1] === "state.json"); check(callA && callA.args[2].signal instanceof AbortSignal, "old request signal captured"); const sigA = callA.args[2].signal; eq(sigA.aborted, false, "old signal active before switch"); eq(store.getSnapshot().generation, 1, "gen A 1");
    store.openRun(RUN_B); const openedB = store.getSnapshot(); eq(openedB.runId, RUN_B, "switched run id"); eq(openedB.generation, 2, "switch increments generation"); eq(sigA.aborted, true, "switch aborts old request controller"); eq(openedB.state.status, "idle", "new run resets idle"); eq(openedB.state.data, null, "new run no old state data"); eq(openedB.graph.data, null, "new run no old graph data"); eq(openedB.summary.data, null, "new run no old summary"); eq(openedB.events.confirmed.length, 0, "new run no old events");
    await store.refresh(); const b = store.getSnapshot(); eq(b.state.status, "ready", "B loaded"); eq(b.state.data.runId, RUN_B, "B state run id"); eq(b.state.data.seq, 5, "B state seq"); eq(b.summary.data.title, "Run " + RUN_B, "B summary"); eq(b.state.source.runId, RUN_B, "B source run id");
    const callsBeforeLate = h.calls.length; dRun.resolve(ok({ run_id: RUN_A, title: "LATE-A" })); dState.resolve(ok({ ...makeState(RUN_A, 999), status: "failed" })); await flush(80); await pA;
    const after = store.getSnapshot(); eq(after.runId, RUN_B, "late old response does not switch displayed run"); eq(after.generation, 2, "late old response does not change generation"); eq(after.state.data.runId, RUN_B, "late old state not applied"); eq(after.state.data.seq, 5, "late old seq not applied"); eq(after.summary.data.title, "Run " + RUN_B, "late old summary not applied");
    eq(h.calls.slice(callsBeforeLate).filter(c => c.method === "readEvents" || c.method === "readJson").length, 0, "late old resolution starts no new dependent requests"); check(!h.calls.some(c => c.method === "readEvents" && c.args[0] === RUN_A), "events for A were never fetched after abort");
    store.dispose();
  }
  // Same run id reopened is a fresh generation and old response is rejected.
  {
    const h = makeHarness(); const ds = [deferred(), deferred()]; let stateIdx = 0; const base = h.behavior.readJson;
    h.behavior.readJson = async (runId, path, opt) => path === "state.json" ? await ds[Math.min(stateIdx++, 1)].promise : await base(runId, path, opt);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); const q1 = store.refresh(); await flush(30); const sig1 = h.calls.find(c => c.method === "readJson" && c.args[1] === "state.json").args[2].signal; eq(stateIdx, 1, "first same-run state pending");
    store.openRun(RUN_A); eq(store.getSnapshot().generation, 2, "same run reopen increments generation"); eq(sig1.aborted, true, "same run reopen aborts prior generation"); eq(store.getSnapshot().state.status, "idle", "same run reopen resets idle"); eq(store.getSnapshot().state.data, null, "same run reopen clears old data");
    const q2 = store.refresh(); await flush(30); eq(stateIdx, 2, "second same-run state called"); const sig2 = h.calls.filter(c => c.method === "readJson" && c.args[1] === "state.json")[1].args[2].signal; eq(sig2.aborted, false, "new generation signal active");
    ds[1].resolve(ok(makeState(RUN_A, 42))); await q2; eq(store.getSnapshot().state.data.seq, 42, "new generation state applied");
    ds[0].resolve(ok(makeState(RUN_A, 999))); await flush(80); await q1; const s = store.getSnapshot(); eq(s.generation, 2, "old generation ignored"); eq(s.state.data.seq, 42, "late old same-run seq ignored");
    store.dispose();
  }
  // closeRun and dispose cancel active requests, reset snapshot, and are idempotent.
  for (const how of ["closeRun", "dispose"]) {
    const h = makeHarness(); const d = deferred(); const base = h.behavior.readJson; h.behavior.readJson = async (runId, path, opt) => path === "state.json" ? await d.promise : await base(runId, path, opt);
    const store = new RunStore(h.port, { autoStart: false }); store.openRun(RUN_A); const p = store.refresh(); await flush(30); const sig = h.calls.find(c => c.method === "readJson" && c.args[1] === "state.json").args[2].signal; eq(sig.aborted, false, how + " precondition signal active");
    store[how](); eq(sig.aborted, true, how + " aborts in-flight request"); const closed = store.getSnapshot(); eq(closed.runId, null, how + " snapshot runId null"); eq(closed.state.status, "idle", how + " state idle"); eq(closed.state.data, null, how + " clears data"); eq(closed.events.confirmed.length, 0, how + " clears events");
    store[how](); d.resolve(ok(makeState(RUN_A, 5))); await flush(50); await p; eq(store.getSnapshot().runId, null, how + " late result does not reopen run"); eq(store.getSnapshot().state.status, "idle", how + " stays idle");
  }
  // No module-global singleton: two stores and two ports stay isolated.
  {
    const ha = makeHarness(), hb = makeHarness(); const sa = new RunStore(ha.port, { autoStart: false }), sb = new RunStore(hb.port, { autoStart: false });
    sa.openRun(RUN_A); sb.openRun(RUN_B); await Promise.all([sa.refresh(), sb.refresh()]);
    eq(sa.getSnapshot().runId, RUN_A, "store A run isolated"); eq(sb.getSnapshot().runId, RUN_B, "store B run isolated"); eq(sa.getSnapshot().state.data.runId, RUN_A, "store A data isolated"); eq(sb.getSnapshot().state.data.runId, RUN_B, "store B data isolated"); eq(ha.count("getRun", RUN_A), 1, "store A used port A only"); eq(hb.count("getRun", RUN_B), 1, "store B used port B only");
    sa.dispose(); await sb.refresh(); eq(sb.getSnapshot().state.status, "ready", "disposing one store does not affect another"); sb.dispose();
  }
}

async function testSchedulingBackoffAndVisibility() {
  const clock = createClock(); const h = makeHarness(); let failing = true;
  h.behavior.getRun = async (runId) => failing ? fail("network", "offline") : ok({ run_id: runId, title: "Run " + runId, status: "running" });
  const store = new RunStore(h.port, { autoStart: true, baseIntervalMs: 100, maxBackoffMs: 500, now: clock.now, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout });
  eq(clock.pending().length, 0, "no timer before first run"); store.openRun(RUN_A); await clock.flush(100);
  eq(h.count("getRun", RUN_A), 1, "openRun immediately starts first cycle"); eq(clock.now(), 0, "fake clock remains zero until advanced"); eq(clock.pending().length, 1, "failure schedules timer"); eq(clock.pending()[0].at, 100, "first transport failure waits baseIntervalMs");
  await clock.advance(99); eq(h.count("getRun", RUN_A), 1, "no polling before base delay"); await clock.advance(1); eq(h.count("getRun", RUN_A), 2, "second cycle at base delay"); eq(clock.now(), 100, "clock at 100"); eq(clock.pending().length, 1, "second failure schedules one timer"); eq(clock.pending()[0].at, 300, "second consecutive failure waits 200ms (now+200)");
  await clock.advance(200); eq(h.count("getRun", RUN_A), 3, "third cycle ran"); eq(clock.pending()[0].at, 700, "third consecutive failure waits 400ms"); await clock.advance(400); eq(h.count("getRun", RUN_A), 4, "fourth cycle ran"); eq(clock.pending()[0].at, 1200, "fourth consecutive failure capped at maxBackoffMs 500"); eq(clock.pending().length, 1, "only one next timer pending");
  // Missing/forbidden/parse data errors do not count as transport failure; set failing summary error malformed and observe reset.
  h.behavior.getRun = async (runId) => fail("malformed", "business parse issue");
  await clock.advance(500); eq(clock.now(), 1200, "clock reached capped cycle"); const callsAtReset = h.count("getRun", RUN_A); eq(callsAtReset, 5, "capped cycle ran at 1200"); eq(clock.pending().length, 1, "non-transport failure still schedules next poll"); eq(clock.pending()[0].at, 1300, "non-transport malformed summary resets backoff to base 100, not growth"); eq(store.getSnapshot().summary.status, "parse-error", "malformed business data does not count as transport");
  // Success also resets backoff; manual refresh does not wait for scheduled timer and remains single-flight.
  failing = false; h.behavior.getRun = async (runId) => ok({ run_id: runId, title: "Run " + runId, status: "running" });
  await clock.advance(100); eq(clock.now(), 1300, "base reset cycle at 1300"); eq(h.count("getRun", RUN_A), 6, "reset base cycle ran"); eq(clock.pending()[0].at, 1400, "success schedules next at now+base");
  await store.refresh(); eq(h.count("getRun", RUN_A), 7, "manual refresh runs immediately despite pending timer"); eq(clock.now(), 1300, "manual refresh did not advance fake clock"); eq(clock.pending().length, 1, "manual cycle leaves one pending timer"); eq(clock.pending()[0].at, 1400, "manual cycle schedules next at now+base");
  // Hidden pauses automatic polling; manual refresh still works and schedules none; visible again triggers immediate refresh.
  store.setVisible(false); eq(store.getSnapshot().visible, false, "setVisible false updates snapshot"); eq(clock.pending().length, 0, "hidden clears pending automatic timer"); await clock.advance(1000); eq(h.count("getRun", RUN_A), 7, "hidden suppresses automatic polling");
  await store.refresh(); eq(h.count("getRun", RUN_A), 8, "manual refresh allowed while hidden"); eq(clock.pending().length, 0, "hidden manual cycle schedules no timer"); await clock.advance(1000); eq(h.count("getRun", RUN_A), 8, "still no polling while hidden");
  store.setVisible(true); await clock.flush(100); eq(h.count("getRun", RUN_A), 9, "becoming visible immediately triggers refresh"); eq(clock.now(), 3300, "visible refresh runs at current fake time");
  check(clock.pending().length === 1 && clock.pending()[0].at === 3400, "visible refresh success schedules base timer"); store.setVisible(true); await clock.flush(30); eq(h.count("getRun", RUN_A), 9, "redundant visible true does not trigger extra refresh");
  store.dispose(); eq(clock.pending().length, 0, "dispose clears timer"); await clock.advance(2000); eq(h.count("getRun", RUN_A), 9, "disposed store never polls again");

  // Legacy real timers are not created when autoStart false; visibility source injected and unsubscribed on dispose.
  let callback = null, unsubscribed = 0, callsB = 0; const hb = makeHarness();
  hb.behavior.getRun = async (runId) => { callsB++; return ok({ run_id: runId, title: "manual " + runId }); };
  const sb = new RunStore(hb.port, { autoStart: false, setVisibilitySource: (cb) => { callback = cb; return () => { unsubscribed++; }; } });
  eq(typeof callback, "function", "visibility source registered"); sb.openRun(RUN_A); await clock.flush(50); eq(callsB, 0, "autoStart false does not auto start on openRun"); eq(clock.pending().length, 0, "autoStart false schedules no timers");
  callback(false); eq(sb.getSnapshot().visible, false, "visibility source callback forwards false"); await sb.refresh(); eq(callsB, 1, "autoStart false manual refresh works when hidden"); eq(clock.pending().length, 0, "autoStart false never schedules timer");
  callback(true); await clock.flush(80); eq(callsB, 1, "autoStart false does not auto refresh on visible"); eq(sb.getSnapshot().visible, true, "visibility source callback forwards true");
  sb.dispose(); eq(unsubscribed, 1, "dispose unsubscribes visibility source once"); callback(false); callback(true); await clock.flush(50); eq(callsB, 1, "late visibility callback after dispose is ignored"); eq(unsubscribed, 1, "dispose idempotent for visibility subscription");

  // Failed first cycle uses updated automatic delay sampled at cycle completion (no stale timer duplication).
  const c2 = createClock(); const h2 = makeHarness(); let failCount = 2; h2.behavior.getRun = async (runId) => failCount-- > 0 ? fail("timeout", "late") : ok({ run_id: runId, title: "recovered" });
  const s2 = new RunStore(h2.port, { autoStart: true, baseIntervalMs: 40, maxBackoffMs: 200, now: c2.now, setTimeout: c2.setTimeout, clearTimeout: c2.clearTimeout }); s2.openRun(RUN_A); await c2.flush(80);
  eq(c2.pending()[0].at, 40, "timeout failure counts as transport for backoff"); await c2.advance(40); eq(h2.count("getRun", RUN_A), 2, "second timeout at 40"); eq(c2.pending()[0].at, 120, "second timeout delay doubles 80ms"); await c2.advance(80); eq(h2.count("getRun", RUN_A), 3, "third cycle success at 120"); eq(c2.pending()[0].at, 160, "success after timeout reset to 40ms"); eq(s2.getSnapshot().summary.status, "ready", "recovered summary ready after timeouts"); s2.dispose();
}

await testBasicAndStoreContract();
await testStateOrderingAndFailureModes();
await testFailureMatrixAndStale();
await testEvaluationAndAcceptanceContracts();
await testEvents();
await testConcurrencyAndCancellation();
await testSchedulingBackoffAndVisibility();
requireTypeSurface();
function requireTypeSurface() { check(typeof useRunStore === "function", "useRunStore exported function"); }
console.log("[probe94] PASS independent store/scheduler/events checks=" + checks);
"""

REACT_94 = r"""
import React from "react";
import { describe, it, expect, afterEach } from "vitest";
import { render, cleanup, screen, act } from "@testing-library/react";
import { RunStore, useRunStore } from __INDEX_JSON__;

const ok = (data: any) => ({ ok: true as const, data });
const fail = (kind: any, message = kind) => ({ ok: false as const, error: { kind, message } } as any);
function deferred<T>() { let resolve!: (v: T) => void; const promise = new Promise<T>(r => { resolve = r; }); return { promise, resolve }; }
function makeHarness() {
  const calls: any[] = [];
  const behavior: any = {
    listRuns: async () => ok([]),
    getRun: async (runId: string) => ok({ run_id: runId, title: "Run " + runId, status: "running" }),
    getCapabilities: async () => ok({ flags: { pause: true } }),
    readJson: async (runId: string, path: string) => {
      if (path === "state.json") return ok({ seq: 5, run_id: runId, status: "running", tasks: [], tickets: [], evaluation: null });
      if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [] }, tasks: [] });
      if (path === "layout.json") return ok({ viewport: null, nodes: {} });
      return fail("missing", path);
    },
    readEvents: async () => ok({ text: "", nextCursor: { offset: 0 }, reset: false }),
    readText: async () => fail("missing"), listDirectory: async () => ok({ path: "", entries: [] }),
  };
  const port: any = {};
  for (const name of Object.keys(behavior)) port[name] = async (...args: any[]) => { calls.push({ method: name, args }); return await behavior[name](...args); };
  return { port, calls, behavior };
}
afterEach(() => cleanup());

function RunView({ store }: { store: RunStore }) {
  const snap = useRunStore(store);
  const label = `${snap.runId ?? "none"}|${snap.state.status}|${snap.state.data?.runId ?? "-"}|${String(snap.state.data?.seq ?? "-")}`;
  return <div data-testid="run-view">{label}</div>;
}
function StatusView({ store }: { store: RunStore }) {
  const status = useRunStore(store, (snap) => snap.state.status);
  return <div data-testid="status-view">{status}</div>;
}

describe("independent ticket 94 React hook probe", () => {
  it("switch to run B immediately displays only B and drops late A responses", async () => {
    const h = makeHarness();
    const dAState = deferred<any>(); const dARun = deferred<any>();
    const baseRead = h.behavior.readJson, baseRun = h.behavior.getRun;
    h.behavior.getRun = async (runId: string, opt: any) => runId === "run-A" ? await dARun.promise : await baseRun(runId, opt);
    h.behavior.readJson = async (runId: string, path: string, opt: any) => runId === "run-A" && path === "state.json" ? await dAState.promise : await baseRead(runId, path, opt);
    const store = new RunStore(h.port, { autoStart: false });
    render(<RunView store={store} />);
    expect(screen.getByTestId("run-view").textContent).toBe("none|idle|-|-");
    await act(async () => { store.openRun("run-A"); void store.refresh(); await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getByTestId("run-view").textContent).toBe("run-A|loading|-|-");
    await act(async () => { store.openRun("run-B"); await store.refresh(); });
    expect(screen.getByTestId("run-view").textContent).toBe("run-B|ready|run-B|5");
    await act(async () => {
      dARun.resolve(ok({ run_id: "run-A", title: "LATE A", status: "failed" }));
      dAState.resolve(ok({ seq: 999, run_id: "run-A", status: "failed", tasks: [], tickets: [], evaluation: null }));
      await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); await new Promise(r => setTimeout(r, 0));
    });
    expect(screen.getByTestId("run-view").textContent).toBe("run-B|ready|run-B|5");
    expect(h.calls.some((c: any) => c.method === "readEvents" && c.args[0] === "run-A")).toBe(false);
    store.dispose();
  });

  it("useRunStore selector subscribes to the store and rerenders with status changes", async () => {
    const h = makeHarness();
    const store = new RunStore(h.port, { autoStart: false });
    render(<StatusView store={store} />);
    expect(screen.getByTestId("status-view").textContent).toBe("idle");
    await act(async () => { store.openRun("run-A"); await store.refresh(); });
    expect(screen.getByTestId("status-view").textContent).toBe("ready");
    store.dispose();
  });
});
"""

TYPE_94 = r"""
import { RunStore, useRunStore } from __INDEX_JSON__;
import type { RunDataPort, RunDataRequestOptions, RunDataResult, RunSnapshot, RunSliceStatus, RunStoreOptions, DataSourceRef, RunEvent, StateSlice, GraphSlice, LayoutSlice, RunSummarySlice, EventsSlice, EvaluationSlice, AcceptanceSlice, RunCapabilitiesSlice } from __INDEX_JSON__;
declare const port: RunDataPort;
const options: RunStoreOptions = { autoStart: false, baseIntervalMs: 1000, maxBackoffMs: 30000, pageSize: 100, now: () => 0 };
const store = new RunStore(port, options);
const snap: RunSnapshot = store.getSnapshot();
const runId: string | null = snap.runId;
const status: RunSliceStatus = snap.state.status;
const ref: DataSourceRef | null = snap.state.source;
const event: RunEvent | undefined = snap.events.confirmed[0];
const s: StateSlice = snap.state; const g: GraphSlice = snap.graph; const l: LayoutSlice = snap.layout;
const sm: RunSummarySlice = snap.summary; const ev: EventsSlice = snap.events; const e: EvaluationSlice = snap.evaluation; const a: AcceptanceSlice = snap.acceptance; const c: RunCapabilitiesSlice = snap.capabilities;
const unsubscribe: () => void = store.subscribe(() => {});
function HookProbe() { const all: RunSnapshot = useRunStore(store); const one: RunSliceStatus = useRunStore(store, (value) => value.state.status); return all.runId === null && one === "idle" && runId === null && status === "idle" && ref === null && event === undefined && s === all.state && g === all.graph && l === all.layout && sm === all.summary && ev === all.events && e === all.evaluation && a === all.acceptance && c === all.capabilities ? null : null; }
void [unsubscribe, HookProbe];
"""


def main() -> int:
    print("#94 independent verify | repo=" + str(REPO) + " | node=" + str(NODE), flush=True)
    if not NODE:
        raise SystemExit("VERIFY_94_FAILED: node not found")
    for pth in [
        INDEX,
        UI / "node_modules/vitest/vitest.mjs",
        UI / "node_modules/vite/bin/vite.js",
        UI / "node_modules/typescript/bin/tsc",
    ]:
        if not pth.exists():
            raise SystemExit(f"VERIFY_94_FAILED: missing prerequisite {pth}")
    with tempfile.TemporaryDirectory(prefix="se-verify-94-") as td:
        tmp = Path(td)
        jr = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(tmp / "node_modules"), str(UI / "node_modules")],
            capture_output=True,
            text=True,
        )
        if jr.returncode != 0:
            raise SystemExit(
                "VERIFY_94_FAILED: cannot link dependencies for independent vitest probe: "
                + jr.stdout
                + jr.stderr
            )
        index_url = INDEX.as_uri()
        index_json = json.dumps(INDEX.as_posix())
        probe = tmp / "probe94.mjs"
        probe.write_text(PROBE_94.replace("__INDEX_URL__", json.dumps(index_url)), encoding="utf-8")
        run("probe94.mjs", [NODE, str(probe)], REPO, timeout=180)

        tsconfig = tmp / "tsconfig.probe94.json"
        tsconfig.write_text(
            json.dumps(
                {
                    "extends": str((UI / "tsconfig.json").resolve()).replace("\\", "/"),
                    "compilerOptions": {"noEmit": True, "incremental": False, "types": []},
                    "include": [str(tmp / "probe94-types.ts").replace("\\", "/")],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        (tmp / "probe94-types.ts").write_text(
            TYPE_94.replace("__INDEX_JSON__", index_json), encoding="utf-8"
        )
        run(
            "type-probe",
            [NODE, str(UI / "node_modules/typescript/bin/tsc"), "-p", str(tsconfig)],
            tmp,
            timeout=240,
        )

        (tmp / "probe94-react.test.tsx").write_text(
            REACT_94.replace("__INDEX_JSON__", index_json), encoding="utf-8"
        )
        vc = tmp / "vitest.probe94.config.mjs"
        vc.write_text(
            "export default {\n"
            "  root: " + json.dumps(tmp.as_posix()) + ",\n"
            "  esbuild: { jsx: 'automatic' },\n"
            "  test: { environment: 'jsdom', include: ['probe94-react.test.tsx'], testTimeout: 30000, hookTimeout: 30000 },\n"
            "};\n",
            encoding="utf-8",
        )
        run(
            "react-probe",
            [
                NODE,
                str(UI / "node_modules/vitest/vitest.mjs"),
                "run",
                "--config",
                str(vc),
                "--reporter",
                "verbose",
            ],
            tmp,
            timeout=240,
        )

        run(
            "ui-tsc",
            [
                NODE,
                str(UI / "node_modules/typescript/bin/tsc"),
                "--noEmit",
                "-p",
                str(UI / "tsconfig.json"),
            ],
            UI,
            timeout=240,
        )
        run(
            "ui-vitest",
            [NODE, str(UI / "node_modules/vitest/vitest.mjs"), "run", "--reporter", "dot"],
            UI,
            timeout=480,
        )
        run("ui-build", [NODE, str(UI / "node_modules/vite/bin/vite.js"), "build"], UI, timeout=480)
    print("\nVERIFY_94_OK independent ticket 94 verification passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
