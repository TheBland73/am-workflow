#!/usr/bin/env python3
"""Independent verifier for ticket #95: HttpRunDataPort over the real app service.

The script imports the public run barrel and the controlled app service. It
builds a throw-away run directory under the OS temp folder, bootstraps a real
session cookie, and drives both the HTTP adapter and RunStore without relying
on any implementation test name or touching repository source files.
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
SERVER = (UI / "server" / "app-service.ts").resolve()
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
        raise SystemExit(f"VERIFY_95_FAILED: {label} exited {p.returncode}")


PROBE_95 = r"""
import assert from "node:assert/strict";
import * as fsp from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
const api = await import(__INDEX_URL__);
const { HttpRunDataPort, RunStore } = api;
const { createAppService } = await import(__SERVER_URL__);

let checks = 0;
function fail(msg, detail) { console.error("FAIL: " + msg + (detail === undefined ? "" : " | " + detail)); throw new Error(msg); }
function check(cond, msg, detail) { if (!cond) fail(msg, detail); checks++; }
function eq(actual, expected, msg) {
  if (!Object.is(actual, expected)) fail(msg, "actual=" + JSON.stringify(actual) + " expected=" + JSON.stringify(expected));
  checks++;
}
function deepEq(actual, expected, msg) {
  try { assert.deepStrictEqual(actual, expected); } catch { fail(msg, "actual=" + JSON.stringify(actual) + " expected=" + JSON.stringify(expected)); }
  checks++;
}
function jsonResponse(value, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { "content-type": "application/json" } });
}
function okEnvelope(data, status = 200) { return jsonResponse({ ok: true, data }, status); }
function errEnvelope(status, code, message) { return jsonResponse({ ok: false, error: { code, message } }, status); }
function filePayload(content, path = "state.json") { return { path, kind: "file", contentType: "text/plain", encoding: "utf8", content }; }
function dirPayload(path, entries = []) { return { path, kind: "directory", entries }; }
function errorResponse(status, body = "raw error body") { return new Response(body, { status }); }
function makePort(fetchImpl, extra = {}) { return new HttpRunDataPort({ baseUrl: "http://fixture.invalid///", fetchImpl, ...extra }); }
async function expectOk(promise, label) {
  let r;
  try { r = await promise; } catch (error) { fail(label + " unexpectedly threw", String(error)); }
  if (!r || r.ok !== true) fail(label + " expected ok result", JSON.stringify(r));
  checks++;
  return r.data;
}
async function expectFail(promise, kind, label) {
  let r;
  try { r = await promise; } catch (error) { fail(label + " rejected instead of returning a result", String(error)); }
  check(r && r.ok === false && r.error && typeof r.error === "object", label + " expected error result", JSON.stringify(r));
  eq(r.error.kind, kind, label + " error kind");
  check(typeof r.error.message === "string" && r.error.message.length > 0, label + " must carry a non-empty message", JSON.stringify(r.error));
  checks++;
  return r.error;
}

const BOM = "\uFEFF";
const RUN = "run-0001";
const EVID = "eval-0001";
const ACCID = "acceptance-0001";
const GOAL = { idea: "真实临时目标", constraints: ["离线", "只读"], priority: "normal" };
const REQUEST = { evaluation_id: EVID, round: 2, proposal_revision_id: "revision-0001", goal_ref: "targets/goal.json" };
const DECISION = { decision_id: "decision-0001", evaluation_id: EVID, outcome: "revise", findings: [{ id: "f-1" }] };
const INPUT = { snapshot_id: "snapshot-0001", captured_at: "2026-12-22T08:01:00Z", inputs: ["goal", "graph", "artifacts"] };
const REVIEWS = {
  requirement: { reviewer: "requirement", verdict: "pass", findings: [] },
  feasibility: { reviewer: "feasibility", verdict: "revise", findings: [{ id: "f-2", severity: "blocking" }] },
  delivery: { reviewer: "delivery", verdict: "pass", findings: [] },
};
const ACCEPTANCE = {
  acceptance_id: ACCID, acceptance_kind: "auto", evaluation_id: EVID, decision_id: "decision-0001",
  human_decision_id: null, proposal_revision_id: "revision-0001", proposal_hash: "sha256:abc123",
  proposal_path: "proposals/revision-0001.md", accepted_at: "2026-12-22T08:05:00Z",
  waived_blocking_findings: [], conditions: [], advisory_findings: [{ id: "finding-1", severity: "advisory" }],
  implementation_note: "kept in raw",
};
const MANIFEST = {
  idea: "独立真实端口验收", created_at: "2026-12-22T08:00:00Z",
  roles: [{ role: "coder", model: "fixture-model" }], versions: { ui: "v2-fixture" },
  evaluation: { cycle_id: "cycle-0001", policy_version: "1", template_version: "1", checklist_version: "1", max_revisions: 3 },
};
const STATE = {
  run_id: RUN, seq: 3, status: "needs_human", created_at: "2026-12-22T08:00:00Z", updated_at: "2026-12-22T08:02:00Z",
  tasks: [{ id: "T-1", status: "DONE" }, { id: "T-2", status: "NEEDS_HUMAN" }],
  tickets: [{ id: "ticket-1", status: "DONE" }, { id: "ticket-2", status: "NEEDS_HUMAN" }],
  evaluation: {
    status: "waiting_human", current_cycle_id: "cycle-0001", current_evaluation_id: EVID,
    current_proposal_revision_id: "revision-0001", current_proposal_hash: "sha256:abc123",
    current_acceptance_id: ACCID, last_decision_id: "decision-0001", current_round: 2,
    revisions_used: 1, max_revisions: 3, waiting_human: true,
    human_decision_ids: ["hd-0001"], budget_adjustments: [],
  },
};
const GRAPH = {
  workflow: {
    nodes: [{ id: "node-start", type: "start", label: "开始" }, { id: "node-build", type: "execute", label: "实现", role: "coder" }],
    edges: [{ from: "node-start", to: "node-build", condition: "always" }], playbooks: { build: { steps: 2 } },
  },
  tasks: [{ id: "T-1", title: "准备", phase: "build", kind: "coding", deps: [], allowed_files: ["src/a.ts"], anchors: ["A1"] }],
};
const LAYOUT = { viewport: { x: 12.5, y: 34, zoom: 1.25 }, nodes: { "node-start": { x: 1, y: 2 }, "node-build": { x: 100, y: 200 } } };
const LOG_TEXT = "line one\n第二行 😀\n";
const MALFORMED_TEXT = "{\n  \"truncated\": ";
const event1 = { seq: 1, event: "run_started", run_id: RUN, at: "2026-12-22T08:00:00Z" };
const event2 = { seq: 2, event: "ticket_selected", run_id: RUN, at: "2026-12-22T08:01:00Z", ticket_id: "ticket-1" };
const event3 = { seq: 3, event: "evaluation_round_started", run_id: RUN, at: "2026-12-22T08:02:00Z", evaluation_id: EVID, note: "真😀" };
const event4 = { seq: 4, event: "evaluation_review_completed", run_id: RUN, evaluation_id: EVID, seat: "requirement" };
const event5 = { seq: 5, event: "run_completed", run_id: RUN };
const initialEventsText = [event1, event2, event3].map((x) => JSON.stringify(x)).join("\n") + "\n";

async function fakeTransportProbes() {
  const calls = [];
  const router = async (input, init) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.endsWith("/api/runs")) return okEnvelope({ runs: [] });
    if (url.endsWith("/data/")) return okEnvelope(dirPayload("", []));
    if (url.includes("/data/logs/a%20b/run.txt")) return okEnvelope(filePayload("space ok", "logs/a b/run.txt"));
    throw new Error("unexpected fake URL " + url);
  };
  const p = makePort(router, { credentials: "include", timeoutMs: 600 });
  deepEq(await expectOk(p.listRuns(), "fake listRuns"), [], "fake listRuns data");
  eq(calls[0].url, "http://fixture.invalid/api/runs", "baseUrl trailing slashes normalized and list path exact");
  eq(calls[0].init.method, "GET", "listRuns uses GET");
  eq(new Headers(calls[0].init.headers).get("accept"), "application/json", "Accept header");
  eq(new Headers(calls[0].init.headers).get("cookie"), null, "adapter must not hand-write Cookie");
  eq(calls[0].init.credentials, "include", "explicit credentials forwarded");
  check(calls[0].init.signal instanceof AbortSignal, "request has AbortSignal");
  eq(calls[0].init.body, undefined, "read requests have no body");
  deepEq(await expectOk(p.listDirectory("run.1", ""), "fake root listDirectory"), { path: "", entries: [] }, "root directory result");
  eq(calls[1].url, "http://fixture.invalid/api/runs/run.1/data/", "root directory trailing /data/ URL");
  eq(await expectOk(p.readText("run.1", "logs/a b/run.txt"), "fake encoded readText"), "space ok", "readText content");
  eq(calls[2].url, "http://fixture.invalid/api/runs/run.1/data/logs/a%20b/run.txt", "path segment encoding");
  const beforeCapabilities = calls.length;
  deepEq(await expectOk(p.getCapabilities("run.1"), "fake getCapabilities"), { flags: {} }, "unknown capabilities default closed");
  eq(calls.length, beforeCapabilities, "getCapabilities must not invent a server endpoint");

  let guardedCalls = 0;
  const guarded = new HttpRunDataPort({ baseUrl: "http://fixture.invalid", fetchImpl: async () => { guardedCalls++; throw new Error("must not fetch"); } });
  const badRuns = ["", "../x", "a/b", "a b", ".hidden", "x".repeat(129), null, 3, new String("run.1")];
  for (const runId of badRuns) {
    const tag = "invalid runId " + String(runId);
    await expectFail(guarded.getRun(runId), "forbidden", tag + " getRun");
    await expectFail(guarded.readText(runId, "state.json"), "forbidden", tag + " readText");
    await expectFail(guarded.readJson(runId, "state.json"), "forbidden", tag + " readJson");
    await expectFail(guarded.listDirectory(runId, "targets"), "forbidden", tag + " listDirectory");
    await expectFail(guarded.readEvents(runId, null), "forbidden", tag + " readEvents");
    await expectFail(guarded.getCapabilities(runId), "forbidden", tag + " getCapabilities");
  }
  const badPaths = ["", "/abs", "../state.json", "state.json/../x", "unknown/x", ".hidden/x", "logs\\x", "logs//x", "logs/\0x", null, 3];
  for (const path of badPaths) {
    const tag = "invalid path " + String(path);
    await expectFail(guarded.readText("run.1", path), "forbidden", tag + " readText");
    await expectFail(guarded.readJson("run.1", path), "forbidden", tag + " readJson");
    if (path !== "") await expectFail(guarded.listDirectory("run.1", path), "forbidden", tag + " listDirectory");
  }
  eq(guardedCalls, 0, "all locally invalid requests must avoid fetch");

  const plain403 = errorResponse(403, "denied");
  const mapping = [
    ["404 envelope", async () => errEnvelope(404, "NOT_FOUND", "run missing"), "missing", { code: "NOT_FOUND", message: "run missing" }],
    ["401 envelope", async () => errEnvelope(401, "UNAUTHENTICATED", "login needed"), "forbidden", { code: "UNAUTHENTICATED", message: "login needed" }],
    ["403 envelope", async () => errEnvelope(403, "FORBIDDEN", "denied by policy"), "forbidden", { code: "FORBIDDEN", message: "denied by policy" }],
    ["403 plain", async () => plain403.clone(), "forbidden", {}],
    ["409 envelope", async () => errEnvelope(409, "RUN_SEALED", "sealed"), "http", { status: 409, code: "RUN_SEALED", message: "sealed" }],
    ["503 plain", async () => errorResponse(503, "upstream down"), "http", { status: 503 }],
    ["400 envelope", async () => errEnvelope(400, "BAD_REQUEST", "bad path"), "http", { status: 400, code: "BAD_REQUEST", message: "bad path" }],
    ["200 malformed JSON", async () => errorResponse(200, "{bad"), "invalid-response", {}],
    ["200 ok without data", async () => jsonResponse({ ok: true }), "invalid-response", {}],
    ["200 error envelope", async () => jsonResponse({ ok: false, error: { code: "NO", message: "logical" } }), "http", { status: 200, code: "NO", message: "logical" }],
    ["200 directory for readText", async () => okEnvelope(dirPayload("state.json")), "invalid-response", {}],
    ["200 non-string content", async () => okEnvelope({ path: "state.json", kind: "file", contentType: "text/plain", encoding: "utf8", content: 42 }), "invalid-response", {}],
    ["200 missing path field", async () => okEnvelope({ kind: "file", content: "x" }), "invalid-response", {}],
    ["204 empty body", async () => new Response(null, { status: 204 }), "invalid-response", {}],
    ["200 array envelope", async () => jsonResponse([1, 2, 3]), "invalid-response", {}],
  ];
  for (const [label, handler, kind, extra] of mapping) {
    const err = await expectFail(makePort(handler).readText("run.1", "state.json"), kind, label);
    if ("code" in extra) eq(err.code, extra.code, label + " code");
    if ("message" in extra) eq(err.message, extra.message, label + " message");
    if ("status" in extra) eq(err.status, extra.status, label + " status");
    if (Object.keys(extra).length === 0) check(typeof err.message === "string" && err.message.length > 0, label + " explanatory message");
  }
  await expectFail(makePort(async () => okEnvelope({ runs: [{ runId: "run.1" }] })).listRuns(), "invalid-response", "listRuns rejects incomplete RunSummary");
  await expectFail(makePort(async () => okEnvelope({ runId: "run.1" })).getRun("run.1"), "invalid-response", "getRun rejects incomplete RunDetail");
  await expectFail(makePort(async () => okEnvelope(filePayload("x", "state.json"))).listDirectory("run.1", "targets"), "invalid-response", "listDirectory rejects file envelope");
  await expectFail(makePort(async () => okEnvelope(dirPayload("events.jsonl"))).readEvents("run.1", null), "invalid-response", "readEvents rejects directory envelope");
  await expectFail(makePort(async () => okEnvelope(filePayload(BOM + "{oops", "state.json"))).readJson("run.1", "state.json"), "malformed", "readJson malformed BOM-prefixed JSON");
  deepEq(await expectOk(makePort(async () => okEnvelope(filePayload(BOM + "{\"x\":1}", "state.json"))).readJson("run.1", "state.json"), "readJson BOM strip"), { x: 1 }, "BOM JSON parses");

  const emptyEvents = makePort(async () => okEnvelope(filePayload("", "events.jsonl")));
  deepEq(await expectOk(emptyEvents.readEvents("run.1", null), "empty events null cursor"), { text: "", nextCursor: { offset: 0 }, reset: true }, "empty file resets to full");
  deepEq(await expectOk(emptyEvents.readEvents("run.1", { offset: 0 }), "empty events zero cursor"), { text: "", nextCursor: { offset: 0 }, reset: false }, "zero cursor on empty returns delta");

  const offline = makePort(async () => { throw new TypeError("offline-v95"); });
  const offlineErr = await expectFail(offline.listRuns(), "network", "fetch rejection maps network");
  check(offlineErr.message.includes("offline-v95"), "network message retains cause");
  const bodyBroken = makePort(async () => ({ ok: true, status: 200, text: async () => { throw new Error("body broken"); } }));
  const bodyErr = await expectFail(bodyBroken.readText("run.1", "state.json"), "network", "body read failure maps network");
  check(bodyErr.message.includes("body broken"), "body failure message retained");

  let timedSignal = null;
  const timed = makePort((_u, init) => { timedSignal = init.signal; return new Promise(() => {}); }, { timeoutMs: 30 });
  const started = Date.now();
  await expectFail(timed.listRuns(), "timeout", "hanging fetch reaches timeout even if fetch ignores the signal");
  check(Date.now() - started < 2000, "timeout returns promptly");
  check(timedSignal instanceof AbortSignal && timedSignal.aborted, "timeout aborts internal request signal");

  const delayed = makePort((_u, init) => new Promise((resolve) => {
    const timer = setTimeout(() => resolve(okEnvelope(filePayload("delayed ok", "state.json"))), 80);
    init.signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
  }), { timeoutMs: 30 });
  eq(await expectOk(delayed.readText("run.1", "state.json", { timeoutMs: 250 }), "per-request timeout override"), "delayed ok", "longer per-request timeout wins");

  let preAbortCalls = 0;
  const noCall = makePort(async () => { preAbortCalls++; return okEnvelope(filePayload("no")); });
  const pre = new AbortController();
  pre.abort();
  await expectFail(noCall.readText("run.1", "state.json", { signal: pre.signal }), "aborted", "pre-aborted caller");
  eq(preAbortCalls, 0, "pre-aborted caller never invokes fetch");
  const live = new AbortController();
  let liveSignal = null;
  const hanging = makePort((_u, init) => { liveSignal = init.signal; return new Promise(() => {}); }, { timeoutMs: 2000 });
  const pending = hanging.readText("run.1", "state.json", { signal: live.signal });
  live.abort();
  await expectFail(pending, "aborted", "caller abort while in flight");
  check(liveSignal instanceof AbortSignal && liveSignal.aborted, "caller abort aborts the request signal");

  const savedGlobal = globalThis.fetch;
  const defaultCalls = [];
  try {
    globalThis.fetch = async (input, init) => {
      defaultCalls.push({ url: String(input), init });
      return okEnvelope({ runs: [] });
    };
    const defaulted = new HttpRunDataPort({ baseUrl: "http://default.fetch.invalid/" });
    deepEq(await expectOk(defaulted.listRuns(), "default global fetch"), [], "default fetch list result");
    eq(defaultCalls.length, 1, "default fetch invokes globalThis.fetch");
    eq(defaultCalls[0].url, "http://default.fetch.invalid/api/runs", "default base normalized");
    eq(new Headers(defaultCalls[0].init.headers).get("accept"), "application/json", "default Accept");
    eq(new Headers(defaultCalls[0].init.headers).get("cookie"), null, "default request does not synthesize Cookie");
    eq(defaultCalls[0].init.credentials, "same-origin", "default credentials same-origin");
  } finally {
    globalThis.fetch = savedGlobal;
  }
}

let service = null;
let store = null;
let root = null;
try {
  await fakeTransportProbes();

  root = await fsp.mkdtemp(join(tmpdir(), "se-verify-95-"));
  const runsDir = join(root, "runs");
  const assetsDir = join(root, "assets");
  const runDir = join(runsDir, RUN);
  await fsp.mkdir(assetsDir, { recursive: true });
  const evaluateDir = "evaluations/" + EVID;
  const files = {
    "manifest.json": BOM + JSON.stringify(MANIFEST),
    "state.json": BOM + JSON.stringify(STATE),
    "graph.json": BOM + JSON.stringify(GRAPH),
    "layout.json": JSON.stringify(LAYOUT),
    "targets/goal.json": BOM + JSON.stringify(GOAL),
    [evaluateDir + "/request.json"]: JSON.stringify(REQUEST),
    [evaluateDir + "/decision.json"]: JSON.stringify(DECISION),
    [evaluateDir + "/input-snapshot.json"]: JSON.stringify(INPUT),
    [evaluateDir + "/reviews/requirement.json"]: JSON.stringify(REVIEWS.requirement),
    [evaluateDir + "/reviews/feasibility.json"]: JSON.stringify(REVIEWS.feasibility),
    [evaluateDir + "/reviews/delivery.json"]: JSON.stringify(REVIEWS.delivery),
    ["acceptances/" + ACCID + ".json"]: JSON.stringify(ACCEPTANCE),
    "logs/run-01/stdout.log": LOG_TEXT,
    "logs/run-01/result.json": MALFORMED_TEXT,
    "artifacts/proposal.md": "# proposal\n",
    "artifacts/review/reviewer.md": "# review\n",
    "artifacts/.hidden.txt": "never published",
    "artifacts/not-allowed.txt": "never published",
    "quarantine/hold.txt": "not published by the server",
    "events.jsonl": initialEventsText,
    ".hidden-root.txt": "never listed at root",
    "unknown-root.txt": "never listed at root",
  };
  for (const [relative, content] of Object.entries(files)) {
    const full = join(runDir, ...relative.split("/"));
    await fsp.mkdir(dirname(full), { recursive: true });
    await fsp.writeFile(full, content, "utf8");
  }

  service = createAppService({ appInfo: { name: "SE independent 95 verifier", version: "0.0.0", platform: "win32" }, runsDir, assetsDir, secureCookies: false });
  const address = await service.start();
  const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
  eq(boot.status, 303, "bootstrap ticket redirects once");
  const setCookie = boot.headers.get("set-cookie");
  check(typeof setCookie === "string" && setCookie.length > 0, "bootstrap issues a session cookie");
  const cookie = setCookie.split(";")[0];
  await boot.text();
  const origin = address.origin;
  const realFetch = globalThis.fetch.bind(globalThis);
  const netCalls = [];
  let adapterWroteCookie = false;
  const authedFetch = async (input, init) => {
    const headers = new Headers(init?.headers);
    if (headers.has("cookie")) adapterWroteCookie = true;
    netCalls.push({ url: String(input), method: init?.method, headers: Object.fromEntries(headers.entries()), credentials: init?.credentials, signalIsAbort: init?.signal instanceof AbortSignal });
    headers.set("Cookie", cookie);
    return realFetch(input, { ...init, headers });
  };
  const port = new HttpRunDataPort({ baseUrl: origin + "///", fetchImpl: authedFetch, timeoutMs: 5000 });

  const runs = await expectOk(port.listRuns(), "real listRuns");
  check(Array.isArray(runs), "real listRuns returns array");
  const listed = runs.find((item) => item.runId === RUN);
  check(listed !== undefined, "real listRuns includes fixture");
  eq(listed.projectName, "独立真实端口验收", "list summary reads manifest idea");
  eq(listed.status, "needs_human", "list summary reads state status");
  eq(listed.pending, true, "list summary detects human wait");
  const detail = await expectOk(port.getRun(RUN), "real getRun");
  eq(detail.runId, RUN, "detail runId");
  eq(detail.projectName, "独立真实端口验收", "detail projectName");
  eq(detail.status, "needs_human", "detail status");
  eq(detail.sealed, false, "detail not sealed");
  eq(detail.state.seq, 3, "detail state seq");
  eq(detail.state.taskCount, 2, "detail task count");
  eq(detail.state.ticketCount, 2, "detail ticket count");
  check(detail.manifest && Array.isArray(detail.manifest.roles) && detail.manifest.roles.some((x) => x.role === "coder"), "detail exposes manifest metadata");
  const beforeCap = netCalls.length;
  deepEq(await expectOk(port.getCapabilities(RUN), "real getCapabilities"), { flags: {} }, "real capabilities default closed");
  eq(netCalls.length, beforeCap, "real getCapabilities does not perform network I/O");

  eq(await expectOk(port.readText(RUN, "logs/run-01/stdout.log"), "real readText log"), LOG_TEXT, "real readText exact unicode log");
  deepEq(await expectOk(port.readJson(RUN, "state.json"), "real readJson state"), STATE, "real BOM state.json");
  deepEq(await expectOk(port.readJson(RUN, "manifest.json"), "real readJson manifest"), MANIFEST, "real BOM manifest.json");
  deepEq(await expectOk(port.readJson(RUN, "graph.json"), "real readJson graph"), GRAPH, "real BOM graph.json");
  deepEq(await expectOk(port.readJson(RUN, "layout.json"), "real readJson layout"), LAYOUT, "real layout.json");
  deepEq(await expectOk(port.readJson(RUN, "targets/goal.json"), "real readJson goal"), GOAL, "real BOM goal");
  deepEq(await expectOk(port.readJson(RUN, evaluateDir + "/request.json"), "real request"), REQUEST, "real request.json");
  deepEq(await expectOk(port.readJson(RUN, evaluateDir + "/decision.json"), "real decision"), DECISION, "real decision.json");
  deepEq(await expectOk(port.readJson(RUN, evaluateDir + "/input-snapshot.json"), "real input snapshot"), INPUT, "real input-snapshot.json");
  deepEq(await expectOk(port.readJson(RUN, evaluateDir + "/reviews/requirement.json"), "real requirement"), REVIEWS.requirement, "real requirement review");
  deepEq(await expectOk(port.readJson(RUN, evaluateDir + "/reviews/feasibility.json"), "real feasibility"), REVIEWS.feasibility, "real feasibility review");
  deepEq(await expectOk(port.readJson(RUN, evaluateDir + "/reviews/delivery.json"), "real delivery"), REVIEWS.delivery, "real delivery review");
  deepEq(await expectOk(port.readJson(RUN, "acceptances/" + ACCID + ".json"), "real acceptance"), ACCEPTANCE, "real acceptance record");
  eq(await expectOk(port.readText(RUN, "logs/run-01/result.json"), "real malformed raw text"), MALFORMED_TEXT, "malformed file bytes reach client before JSON parse");
  let malformed = await expectFail(port.readJson(RUN, "logs/run-01/result.json"), "malformed", "real malformed log JSON");
  check(malformed.message.length > 0, "malformed real error has message");
  const missing = await expectFail(port.readJson(RUN, "acceptances/acceptance-9999.json"), "missing", "real missing acceptance");
  eq(missing.code, "NOT_FOUND", "real missing preserves app error code");
  const realForbidden = await expectFail(port.readText(RUN, "quarantine/hold.txt"), "forbidden", "real server rejects unpublished quarantine file");
  eq(realForbidden.code, "FORBIDDEN", "real forbidden preserves app error code");
  await expectFail(port.readText(RUN, "targets"), "invalid-response", "real readText on directory payload");

  const targetDir = await expectOk(port.listDirectory(RUN, "targets"), "real list targets");
  eq(targetDir.path, "targets", "target listing path");
  deepEq(targetDir.entries, [{ name: "goal.json", type: "file" }], "target listing only published entries");
  const artifactDir = await expectOk(port.listDirectory(RUN, "artifacts"), "real list artifacts");
  eq(artifactDir.path, "artifacts", "artifact listing path");
  const artifacts = Object.fromEntries(artifactDir.entries.map((entry) => [entry.name, entry.type]));
  eq(artifacts["proposal.md"], "file", "artifacts publishes proposal.md");
  eq(artifacts["review"], "dir", "artifacts publishes review container");
  check(!("not-allowed.txt" in artifacts) && !(".hidden.txt" in artifacts), "app service filters non-published artifact entries");
  const rootListing = await expectOk(port.listDirectory(RUN, ""), "real root listDirectory");
  eq(rootListing.path, "", "real root listing path is empty");
  const rootEntries = Object.fromEntries(rootListing.entries.map((entry) => [entry.name, entry.type]));
  deepEq(
    rootEntries,
    {
      acceptances: "dir",
      artifacts: "dir",
      evaluations: "dir",
      "events.jsonl": "file",
      "graph.json": "file",
      "layout.json": "file",
      logs: "dir",
      "manifest.json": "file",
      quarantine: "dir",
      "state.json": "file",
      targets: "dir",
    },
    "real root listing returns only whitelisted published direct children"
  );
  eq(rootListing.entries.length, 11, "real root listing does not leak hidden or unknown files");

  const full = await expectOk(port.readEvents(RUN, null), "real full events");
  eq(full.reset, true, "null cursor requests full reset");
  eq(full.text, initialEventsText, "full events text exact");
  eq(full.nextCursor.offset, initialEventsText.length, "full cursor is UTF-16 length");
  check(initialEventsText.length !== Buffer.byteLength(initialEventsText, "utf8"), "fixture contains multibyte text so UTF-16 length differs from byte length");
  deepEq(await expectOk(port.readEvents(RUN, { offset: 0 }), "real zero cursor"), { text: initialEventsText, nextCursor: { offset: initialEventsText.length }, reset: false }, "zero cursor deltas from start");
  const emojiAt = initialEventsText.indexOf("😀");
  check(emojiAt > 0, "emoji present in real event file");
  const insideSurrogate = emojiAt + 1;
  const mid = await expectOk(port.readEvents(RUN, { offset: insideSurrogate }), "real UTF-16 slice");
  eq(mid.reset, false, "valid offset is delta");
  eq(mid.text, initialEventsText.slice(insideSurrogate), "delta slices UTF-16 code units");
  eq(mid.nextCursor.offset, initialEventsText.length, "delta cursor always updated length");
  for (const offset of [-1, initialEventsText.length + 1, 1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.MAX_SAFE_INTEGER + 1, "2"]) {
    deepEq(await expectOk(port.readEvents(RUN, { offset }), "real invalid cursor " + String(offset)),
      { text: initialEventsText, nextCursor: { offset: initialEventsText.length }, reset: true }, "invalid cursor resets to full text");
  }

  store = new RunStore(port, { autoStart: false });
  store.openRun(RUN);
  await store.refresh();
  const s1 = store.getSnapshot();
  for (const name of ["summary", "state", "graph", "layout", "events", "evaluation", "acceptance", "capabilities"]) {
    eq(s1[name].status, "ready", "real store initial " + name + " ready");
  }
  check(store.getSnapshot() === s1, "snapshot reference stable when unchanged");
  eq(s1.summary.data.runId, RUN, "summary slice carries RunDetail");
  eq(s1.state.data.seq, 3, "state view seq");
  eq(s1.state.data.runId, RUN, "state view runId");
  eq(s1.state.data.status.state, "known", "state status known enum");
  eq(s1.state.data.status.value, "needs_human", "state status value");
  deepEq(s1.state.data.raw, STATE, "state view retains raw parsed object");
  deepEq(s1.state.source, { runId: RUN, path: "state.json", source: "api" }, "state slice source identifies true fetch path");
  deepEq(s1.graph.source, { runId: RUN, path: "graph.json", source: "api" }, "graph slice source");
  deepEq(s1.layout.source, { runId: RUN, path: "layout.json", source: "api" }, "layout slice source");
  eq(s1.graph.data.nodes.find((node) => node.id === "node-build")?.role, "coder", "graph projection from HTTP graph");
  deepEq(s1.layout.data.viewport, { x: 12.5, y: 34, zoom: 1.25 }, "layout projection from HTTP layout");
  deepEq(s1.layout.data.nodes["node-build"], { x: 100, y: 200 }, "layout node coordinates");
  deepEq(s1.capabilities.capabilities, { flags: {} }, "real capabilities slice defaults closed");
  eq(s1.events.status, "ready", "events ready after state succeeded");
  deepEq(s1.events.confirmed.map((item) => item.seq), [1, 2, 3], "initial confirmed events from real HTTP");
  deepEq(s1.events.pending.map((item) => item.seq), [], "initial pending empty");
  eq(s1.events.resetCount, 1, "initial full reset counted");
  eq(s1.events.parseErrorCount, 0, "initial parse errors zero");
  eq(s1.events.rejectedCount, 0, "initial rejected zero");
  eq(s1.events.duplicateCount, 0, "initial duplicates zero");
  eq(s1.events.outOfOrderCount, 0, "initial out-of-order zero");
  eq(s1.events.lastCursor.offset, initialEventsText.length, "events cursor offset");
  eq(s1.events.confirmed[2].raw.event, "evaluation_round_started", "RunEvent raw keeps fields");
  eq(s1.evaluation.status, "ready", "evaluation resource slice ready");
  eq(s1.evaluation.evaluationId, EVID, "evaluation pointer from state");
  deepEq(s1.evaluation.goal, GOAL, "goal resource from real BOM JSON");
  deepEq(s1.evaluation.request, REQUEST, "request resource");
  deepEq(s1.evaluation.decision, DECISION, "decision resource");
  deepEq(s1.evaluation.inputSnapshot, INPUT, "input snapshot resource");
  deepEq(s1.evaluation.reviews, REVIEWS, "three review seats from real HTTP");
  eq(s1.acceptance.status, "ready", "acceptance ready");
  eq(s1.acceptance.acceptanceId, ACCID, "acceptance pointer from state");
  eq(s1.acceptance.record.valid, true, "acceptance record valid");
  eq(s1.acceptance.record.acceptanceId, ACCID, "acceptance view id");
  eq(s1.acceptance.record.acceptanceKind.state, "known", "acceptance kind known");
  eq(s1.acceptance.record.acceptanceKind.value, "auto", "acceptance kind auto");
  deepEq(s1.acceptance.record.raw, ACCEPTANCE, "acceptance view retains raw unmodified");

  const eventsPath = join(runDir, "events.jsonl");
  const statePath = join(runDir, "state.json");
  const writeState = async (next) => fsp.writeFile(statePath, BOM + JSON.stringify(next), "utf8");
  const event4Text = JSON.stringify(event4) + "\n";
  await fsp.appendFile(eventsPath, event4Text, "utf8");
  const state4 = { ...STATE, seq: 4, updated_at: "2026-12-22T08:04:00Z" };
  await writeState(state4);
  await store.refresh();
  const s2 = store.getSnapshot();
  check(s2 !== s1, "refresh with changed state replaces snapshot");
  eq(s2.state.status, "ready", "state ready after seq advance");
  eq(s2.state.data.seq, 4, "state seq 4 after HTTP refresh");
  deepEq(s2.state.data.raw, state4, "state raw updates with disk");
  deepEq(s2.events.confirmed.map((item) => item.seq), [1, 2, 3, 4], "delta event appended via real HTTP");
  deepEq(s2.events.pending.map((item) => item.seq), [], "no pending after seq4");
  eq(s2.events.resetCount, 1, "delta refresh does not reset");
  eq(s2.events.lastCursor.offset, initialEventsText.length + event4Text.length, "cursor advances by UTF-16 delta length");
  eq(s2.events.confirmed[3].raw.seat, "requirement", "delta event raw retained");

  const event5Text = JSON.stringify(event5) + "\n";
  await fsp.appendFile(eventsPath, event5Text, "utf8");
  await store.refresh();
  const s3 = store.getSnapshot();
  eq(s3.state.data.seq, 4, "state stays at 4 before next state update");
  deepEq(s3.events.confirmed.map((item) => item.seq), [1, 2, 3, 4], "seq5 beyond state stays unconfirmed");
  deepEq(s3.events.pending.map((item) => item.seq), [5], "seq5 pending arrives via HTTP delta");
  eq(s3.events.lastCursor.offset, initialEventsText.length + event4Text.length + event5Text.length, "pending event still advances cursor");
  const state5 = { ...state4, seq: 5, status: "completed", updated_at: "2026-12-22T08:06:00Z" };
  await writeState(state5);
  await store.refresh();
  const s4 = store.getSnapshot();
  eq(s4.state.data.seq, 5, "state seq 5 after refresh");
  deepEq(s4.events.confirmed.map((item) => item.seq), [1, 2, 3, 4, 5], "pending promoted when state seq catches up");
  deepEq(s4.events.pending.map((item) => item.seq), [], "pending empty after promotion");
  eq(s4.events.resetCount, 1, "promotion does not re-read full file");

  const noiseText =
    "\n{broken\n" +
    JSON.stringify({ seq: 6, event: "no_such_event_95", run_id: RUN }) + "\n" +
    JSON.stringify({ seq: 7, event: "run_failed", run_id: "run-9999" }) + "\n" +
    JSON.stringify({ seq: 8, event: "task_created", run_id: RUN, task_id: "T-9" }) + "\n" +
    JSON.stringify({ seq: 8, event: "task_created", run_id: RUN, task_id: "T-9-dup" }) + "\n" +
    JSON.stringify({ seq: 6, event: "config_error", run_id: RUN, message: "late but valid" }) + "\n";
  await fsp.appendFile(eventsPath, noiseText, "utf8");
  await store.refresh();
  const s5 = store.getSnapshot();
  eq(s5.state.data.seq, 5, "state remains 5 during noisy event refresh");
  deepEq(s5.events.confirmed.map((item) => item.seq), [1, 2, 3, 4, 5], "confirmed unchanged by noise");
  deepEq(s5.events.pending.map((item) => item.seq), [8, 6], "pending keeps arrival order, not numeric sort");
  eq(s5.events.resetCount, 1, "noise delta not reset");
  eq(s5.events.parseErrorCount, 1, "one malformed JSON line counted");
  eq(s5.events.rejectedCount, 2, "foreign run and unknown event skipped separately from parse errors");
  eq(s5.events.duplicateCount, 1, "duplicate sequence counted");
  eq(s5.events.outOfOrderCount, 1, "new lower-than-max sequence counted out of order");
  eq(s5.events.lastCursor.offset, initialEventsText.length + event4Text.length + event5Text.length + noiseText.length, "cursor covers noise bytes");
  const state6 = { ...state5, seq: 6, updated_at: "2026-12-22T08:07:00Z" };
  await writeState(state6);
  await store.refresh();
  const s6 = store.getSnapshot();
  eq(s6.state.data.seq, 6, "state seq advances to 6");
  deepEq(s6.events.confirmed.map((item) => item.seq), [1, 2, 3, 4, 5, 6], "out-of-order pending seq6 promoted without reordering earlier confirmed");
  deepEq(s6.events.pending.map((item) => item.seq), [8], "future seq8 remains pending");
  eq(s6.events.outOfOrderCount, 1, "promotion does not recount out-of-order");

  eq(adapterWroteCookie, false, "adapter never writes Cookie headers itself");
  check(netCalls.length >= 25, "real integration issued many HTTP reads");
  for (const call of netCalls) {
    eq(call.method, "GET", "every real network operation is GET");
    check(call.url.startsWith(origin + "/api/") && !call.url.includes(origin + "//"), "base URL normalized on every request: " + call.url);
    eq(call.credentials, "same-origin", "default credentials forwarded on every request");
    eq(call.signalIsAbort, true, "every real request carries an AbortSignal");
    eq(call.headers.accept, "application/json", "every real request has Accept JSON");
    check(!("cookie" in call.headers), "adapter request headers contain no Cookie before injected session wrapper");
  }
  const anonymous = await realFetch(origin + "/api/runs", { redirect: "manual" });
  eq(anonymous.status, 401, "unauthenticated controlled API rejects");
  await anonymous.text();
  const anonymousPort = new HttpRunDataPort({ baseUrl: origin });
  const anonymousError = await expectFail(anonymousPort.listRuns(), "forbidden", "real unauthenticated request through default fetch");
  eq(anonymousError.code, "UNAUTHENTICATED", "real 401 error envelope code preserved");
  eq(anonymousError.message, "a valid local session is required", "real 401 error envelope message preserved");

  store.closeRun();
  eq(store.getSnapshot().runId, null, "closeRun clears active run after real integration");
  store.dispose();
  store = null;
  await service.close();
  service = null;
  console.log("[probe95] PASS independent real HTTP/transport/store checks=" + checks);
} finally {
  if (store !== null) { try { store.dispose(); } catch { /* cleanup best effort */ } }
  if (service !== null) { try { await service.close(); } catch { /* cleanup best effort */ } }
  if (root !== null) { try { await fsp.rm(root, { recursive: true, force: true, maxRetries: 8, retryDelay: 80 }); } catch { /* OS temp cleanup best effort */ } }
}
"""

TYPE_95 = r"""
import {
  HttpRunDataPort,
  type HttpRunDataPortOptions,
  type RunCapabilities,
  type RunDataError,
  type RunDataPort,
  type RunDataResult,
  type RunDetail,
  type RunSummary,
  type DirectoryListing,
  type EventBatch,
} from __INDEX_JSON__;

const options: HttpRunDataPortOptions = {
  baseUrl: "http://fixture.invalid",
  fetchImpl: globalThis.fetch,
  timeoutMs: 1234,
  credentials: "include",
};
const http = new HttpRunDataPort(options);
const port: RunDataPort = http;
const runs: Promise<RunDataResult<readonly RunSummary[]>> = port.listRuns({
  signal: new AbortController().signal,
  timeoutMs: 50,
});
const detail: Promise<RunDataResult<RunDetail>> = port.getRun("run-0001");
const caps: Promise<RunDataResult<RunCapabilities>> = port.getCapabilities("run-0001");
const listing: Promise<RunDataResult<DirectoryListing>> = port.listDirectory("run-0001", "targets");
const events: Promise<RunDataResult<EventBatch>> = port.readEvents("run-0001", { offset: 0 }, { signal: new AbortController().signal });
const text: Promise<RunDataResult<string>> = port.readText("run-0001", "state.json");
const json: Promise<RunDataResult<unknown>> = port.readJson("run-0001", "state.json");
async function inspect(result: RunDataResult<RunDetail>): Promise<string | null> {
  if (result.ok) return result.data.runId;
  const error: RunDataError = result.error;
  return error.kind + (error.status === undefined ? "" : ":" + error.status);
}
void [runs, detail, caps, listing, events, text, json, inspect];

// @ts-expect-error baseUrl is required
new HttpRunDataPort({ fetchImpl: globalThis.fetch });
// @ts-expect-error timeoutMs must be numeric
new HttpRunDataPort({ baseUrl: "/", timeoutMs: "8000" });
// @ts-expect-error credentials must be RequestCredentials
const badCredentials: HttpRunDataPortOptions = { baseUrl: "/", credentials: "sometimes" };
void badCredentials;
"""


def main() -> int:
    print("#95 independent verify | repo=" + str(REPO) + " | node=" + str(NODE), flush=True)
    if not NODE:
        raise SystemExit("VERIFY_95_FAILED: node not found")
    for pth in [
        INDEX,
        SERVER,
        UI / "node_modules/vitest/vitest.mjs",
        UI / "node_modules/vite/bin/vite.js",
        UI / "node_modules/typescript/bin/tsc",
    ]:
        if not pth.exists():
            raise SystemExit(f"VERIFY_95_FAILED: missing prerequisite {pth}")
    with tempfile.TemporaryDirectory(prefix="se-verify-95-") as td:
        tmp = Path(td)
        probe = tmp / "probe95.mjs"
        probe.write_text(
            PROBE_95.replace("__INDEX_URL__", json.dumps(INDEX.as_uri())).replace(
                "__SERVER_URL__", json.dumps(SERVER.as_uri())
            ),
            encoding="utf-8",
        )
        run("probe95.mjs", [NODE, str(probe)], REPO, timeout=180)

        (tmp / "probe95-types.ts").write_text(
            TYPE_95.replace("__INDEX_JSON__", json.dumps(INDEX.as_posix())), encoding="utf-8"
        )
        tsconfig = tmp / "tsconfig.probe95.json"
        tsconfig.write_text(
            json.dumps(
                {
                    "extends": str((UI / "tsconfig.json").resolve()).replace("\\", "/"),
                    "compilerOptions": {"noEmit": True, "incremental": False, "types": []},
                    "include": [str(tmp / "probe95-types.ts").replace("\\", "/")],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        run(
            "type-probe",
            [NODE, str(UI / "node_modules/typescript/bin/tsc"), "-p", str(tsconfig)],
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
    print("\nVERIFY_95_OK independent ticket 95 verification passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
