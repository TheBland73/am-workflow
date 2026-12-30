// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  KNOWN_EVENT_NAMES, RunStore, useRunStore, type RunCapabilities, type RunDataError, type RunDataPort,
  type RunDataRequestOptions, type RunDataResult, type RunDetail, type RunSummary,
} from "../core/run/index.ts";

const ok = <T,>(data: T): RunDataResult<T> => ({ ok: true, data });
const fail = (error: RunDataError): RunDataResult<never> => ({ ok: false, error });
const flush = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0));
const state = (runId: string, seq: number, evaluation?: Record<string, unknown>) => ({
  run_id: runId, seq, status: "running", tasks: [], tickets: [],
  evaluation: evaluation ?? { current_evaluation_id: null, current_acceptance_id: null },
});
const detail = (runId: string): RunDetail => ({ runId, title: runId } as unknown as RunDetail);

interface PortOverrides {
  getRun?: RunDataPort["getRun"]; getCapabilities?: RunDataPort["getCapabilities"];
  readJson?: RunDataPort["readJson"]; readEvents?: RunDataPort["readEvents"];
}
function makePort(over: PortOverrides = {}, runId = "run-1") {
  const files = new Map<string, unknown>([
    ["state.json", state(runId, 1)], ["graph.json", { workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] }],
    ["layout.json", { viewport: { x: 1, y: 2, zoom: 1 }, nodes: {} }],
  ]);
  const port = {
    listRuns: vi.fn(async () => ok<readonly RunSummary[]>([])),
    getRun: vi.fn(over.getRun ?? (async (id: string) => ok(detail(id)))),
    getCapabilities: vi.fn(over.getCapabilities ?? (async () => ok<RunCapabilities>({ flags: { "run.evaluation": true } }))),
    readJson: vi.fn(over.readJson ?? (async (id: string, path: string) =>
      path === "state.json" ? ok(state(id, 1)) : files.has(path) ? ok(files.get(path)) : fail({ kind: "missing", message: "not found" }))),
    readText: vi.fn(async () => ok("")),
    listDirectory: vi.fn(async () => ok({ path: "", entries: [] })),
    readEvents: vi.fn(over.readEvents ?? (async (_id: string, cursor: { offset: number } | null) =>
      ok({ text: "", nextCursor: { offset: cursor?.offset ?? 0 }, reset: cursor === null }))),
  } satisfies RunDataPort;
  return port;
}
const readyStore = async (port: RunDataPort, options = {}) => {
  const store = new RunStore(port, { autoStart: false, ...options });
  store.openRun("run-1");
  await store.refresh();
  return store;
};

describe("#94 RunStore truth loading", () => {
  it("loads summary, state, graph, layout, events and disabled-by-default capabilities through one port", async () => {
    const port = makePort();
    const store = await readyStore(port);
    const snap = store.getSnapshot();
    expect(snap.runId).toBe("run-1");
    expect(snap).toMatchObject({
      phase: "ready", summary: { status: "ready", data: { runId: "run-1" } }, state: { status: "ready", data: { runId: "run-1", seq: 1 } },
      graph: { status: "ready", data: { nodes: [], tasks: [] } }, layout: { status: "ready", data: { valid: true, viewport: { x: 1, y: 2, zoom: 1 } } },
      capabilities: { status: "ready", capabilities: { flags: { "run.evaluation": true } } },
      events: { status: "ready", resetCount: 1, lastCursor: { offset: 0 }, confirmed: [], pending: [], error: null },
      evaluation: { status: "missing", evaluationId: null }, acceptance: { status: "missing", acceptanceId: null, record: null },
    });
    expect(snap.state.source).toMatchObject({ runId: "run-1", path: "state.json" });
    expect(port.readJson).toHaveBeenCalledWith("run-1", "graph.json", expect.any(Object));
    expect(port.readEvents).toHaveBeenCalledWith("run-1", null, expect.any(Object));
    expect(port.listDirectory).not.toHaveBeenCalled();
  });

  it("keeps last good data on transport refresh failures, marks stale/cache, then clears on success", async () => {
    let failSummary: RunDataError | null = null;
    const port = makePort({ getRun: async (id) => failSummary === null ? ok(detail(id)) : fail(failSummary) });
    const store = await readyStore(port);
    const old = store.getSnapshot();
    failSummary = { kind: "timeout", message: "slow" };
    await store.refresh();
    const stale = store.getSnapshot();
    expect(stale.summary).toMatchObject({ status: "stale", data: old.summary.data, error: { kind: "timeout" }, source: { source: "cache", path: "api/runs/run-1" } });
    expect(stale.state).toEqual(old.state);
    expect(stale.state.data).toEqual(old.state.data);
    expect(stale.graph.data).toEqual(old.graph.data);
    expect(stale.phase).toBe("partial");
    failSummary = null;
    await store.refresh();
    expect(store.getSnapshot().summary).toMatchObject({ status: "ready", error: null, data: old.summary.data, source: { source: "api" } });
    expect(store.getSnapshot().phase).toBe("ready");
  });

  it("maps 404 / 403 / malformed / semantic-invalid slices and does not request events without parsed state", async () => {
    let stateMode: "missing" | "malformed" | "text" = "missing";
    const port = makePort({
      readJson: async (_id, path) => {
        if (path === "state.json") return stateMode === "missing" ? fail({ kind: "missing", message: "gone" })
          : stateMode === "malformed" ? fail({ kind: "malformed", message: "bad json" }) : ok("not an object");
        if (path === "graph.json") return fail({ kind: "forbidden", message: "no" });
        if (path === "layout.json") return ok({ viewport: { x: 0, y: 0, zoom: 99 }, nodes: {} });
        return fail({ kind: "missing", message: "no" });
      },
      getRun: async () => fail({ kind: "http", status: 503, message: "down" }),
      getCapabilities: async () => fail({ kind: "http", status: 500, message: "down" }),
    });
    const store = await readyStore(port);
    let snap = store.getSnapshot();
    expect(snap).toMatchObject({
      summary: { status: "request-error", data: null, error: { kind: "http", status: 503 } },
      state: { status: "missing", data: null, raw: null, error: { kind: "missing" } },
      graph: { status: "forbidden", data: null, error: { kind: "forbidden" } }, layout: { status: "parse-error", data: null },
      events: { status: "missing", confirmed: [], pending: [], error: { kind: "missing" } },
      evaluation: { status: "missing" }, acceptance: { status: "missing" },
    });
    expect(port.readEvents).not.toHaveBeenCalled();
    for (const mode of ["malformed", "text"] as const) {
      stateMode = mode;
      await store.refresh();
      snap = store.getSnapshot();
      expect(snap.state.status).toBe("parse-error");
      expect(snap.state.data).toBeNull();
      expect(snap.events.status).toBe("missing");
      expect(port.readEvents).not.toHaveBeenCalled();
    }
  });

  it("loads evaluation resources with safe pointers and validates acceptance without inventing pass", async () => {
    const acceptance = {
      acceptance_id: "acceptance-0001", evaluation_id: "eval-0002", decision_id: "evaldec-0002",
      proposal_revision_id: "proposal-0001-r2", proposal_hash: "sha256:abc", proposal_path: "targets/proposal-0001-r2.md",
      accepted_at: "2026-12-22T00:00:00Z", acceptance_kind: "auto", human_decision_id: null,
      waived_blocking_findings: [], conditions: [], advisory_findings: [],
    };
    const pointer = { current_evaluation_id: "eval-0002", current_acceptance_id: "acceptance-0001" };
    const evalDir = "evaluations/eval-0002";
    const responses: Record<string, RunDataResult<unknown>> = {
      "targets/goal.json": ok({ goal_id: "goal-0001" }), [`${evalDir}/request.json`]: ok({ round: 2 }),
      [`${evalDir}/decision.json`]: ok({ outcome: "pass" }), [`${evalDir}/input-snapshot.json`]: ok({ snapshot: true }),
      [`${evalDir}/reviews/requirement.json`]: ok({ seat: "requirement" }), [`${evalDir}/reviews/feasibility.json`]: fail({ kind: "missing", message: "gone" }),
      [`${evalDir}/reviews/delivery.json`]: fail({ kind: "malformed", message: "bad json" }), "acceptances/acceptance-0001.json": ok(acceptance),
    };
    const requested: string[] = [];
    const port = makePort({
      readJson: async (_id, path) => {
        requested.push(path);
        if (path === "state.json") return ok(state("run-1", 1, pointer));
        if (path.endsWith(".json") && path.startsWith("evaluations/") || path === "targets/goal.json") {
          return responses[path] ?? fail({ kind: "missing", message: "gone" });
        }
        if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] });
        if (path === "layout.json") return ok({ nodes: {} });
        return responses[path] ?? fail({ kind: "missing", message: "no" });
      },
    });
    const store = await readyStore(port);
    const snap = store.getSnapshot();
    expect(snap.evaluation).toMatchObject({
      status: "ready", evaluationId: "eval-0002", goal: { goal_id: "goal-0001" }, request: { round: 2 }, decision: { outcome: "pass" },
      inputSnapshot: { snapshot: true }, reviews: { requirement: { seat: "requirement" }, feasibility: null, delivery: null }, error: null,
      goalSource: { runId: "run-1", path: "targets/goal.json", source: "api" },
    });
    expect(snap.evaluation.warnings).toHaveLength(1);
    expect(snap.acceptance).toMatchObject({ status: "ready", acceptanceId: "acceptance-0001", record: { valid: true, acceptanceId: "acceptance-0001" }, error: null });
    expect(requested).toEqual(expect.arrayContaining(["targets/goal.json", `${evalDir}/request.json`, `${evalDir}/decision.json`,
      `${evalDir}/input-snapshot.json`, `${evalDir}/reviews/requirement.json`, `${evalDir}/reviews/feasibility.json`, `${evalDir}/reviews/delivery.json`]));
    expect(requested).not.toContain("evaluations/eval-0002/plan.json");
  });

  it("skips unsafe pointer paths entirely and reports a missing acceptance", async () => {
    const port = makePort({
      readJson: async (_id, path) => {
        if (path === "state.json") return ok(state("run-1", 1, { current_evaluation_id: "../escape", current_acceptance_id: "acceptance-../x" }));
        if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [] }, tasks: [] });
        if (path === "layout.json") return ok({ nodes: {} });
        return fail({ kind: "missing", message: "no" });
      },
    });
    const store = await readyStore(port);
    const snap = store.getSnapshot();
    expect(snap.evaluation).toMatchObject({ status: "ready", evaluationId: null, goal: null });
    expect(snap.evaluation.warnings.some((w) => w.includes("无效"))).toBe(true);
    expect(snap.acceptance.status).toBe("missing");
    expect(snap.acceptance.warnings.some((w) => w.includes("无效"))).toBe(true);
    expect(port.readJson).toHaveBeenCalledTimes(3);
    expect(port.readJson.mock.calls.some(([, path]) => path.includes("escape"))).toBe(false);
  });

  it("warns instead of coercing non-string evaluation pointers", async () => {
    const port = makePort({
      readJson: async (_id, path) => {
        if (path === "state.json") return ok(state("run-1", 1, { current_evaluation_id: 42, current_acceptance_id: ["acceptance-0001"] }));
        if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [] }, tasks: [] });
        if (path === "layout.json") return ok({ nodes: {} });
        return fail({ kind: "missing", message: "no" });
      },
    });
    const snap = (await readyStore(port)).getSnapshot();
    expect(snap.evaluation).toMatchObject({ status: "ready", evaluationId: null, request: null, warnings: [expect.stringContaining("42")] });
    expect(snap.acceptance).toMatchObject({ status: "missing", acceptanceId: null, record: null });
    expect(snap.acceptance.warnings).toHaveLength(1);
    expect(port.readJson).toHaveBeenCalledTimes(3);
  });

  it.each([
    ["forbidden", fail({ kind: "forbidden", message: "no" }), "forbidden"],
    ["request-error", fail({ kind: "timeout", message: "slow" }), "stale"],
    ["parse-error", ok({ acceptance_id: "bad" }), "parse-error"],
  ] as const)("classifies an acceptance refresh failure as %s", async (_label, next, status) => {
    let result: RunDataResult<unknown> = ok({
      acceptance_id: "acceptance-0001", evaluation_id: "eval-0001", decision_id: "evaldec-0001", proposal_revision_id: "proposal-0001-r1",
      proposal_hash: "sha256:abc", accepted_at: "2026-12-22T00:00:00Z", acceptance_kind: "auto", human_decision_id: null,
      waived_blocking_findings: [], conditions: [], advisory_findings: [],
    });
    const port = makePort({
      readJson: async (_id, path) => {
        if (path === "state.json") return ok(state("run-1", 1, { current_evaluation_id: null, current_acceptance_id: "acceptance-0001" }));
        if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [] }, tasks: [] });
        if (path === "layout.json") return ok({ nodes: {} });
        if (path === "acceptances/acceptance-0001.json") return result;
        return fail({ kind: "missing", message: "no" });
      },
    });
    const store = await readyStore(port);
    expect(store.getSnapshot().acceptance.status).toBe("ready");
    result = next;
    await store.refresh();
    const slice = store.getSnapshot().acceptance;
    expect(slice.status).toBe(status);
    if (status === "stale") { expect(slice.record).not.toBeNull(); expect(slice.error?.kind).toBe("timeout"); }
    if (status === "parse-error") { expect(slice.error?.kind).toBe("malformed"); expect(slice.record?.valid).toBe(false); }
  });
});

describe("#94 RunStore scheduling and event alignment", () => {
  it("single-flights requests, coalesces trailing refresh and discards late responses from an old generation", async () => {
    const pending = new Map<string, Array<{ resolve: (value: RunDataResult<RunDetail>) => void }>>();
    const port = makePort({
      getRun: (id) => new Promise((resolve) => {
        const queue = pending.get(id) ?? []; queue.push({ resolve }); pending.set(id, queue);
      }),
      readJson: async (id, path) => {
        if (path === "state.json") return ok(state(id, 1));
        if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [] }, tasks: [] });
        if (path === "layout.json") return ok({ nodes: {} });
        return fail({ kind: "missing", message: "no" });
      },
    });
    const store = new RunStore(port, { autoStart: false });
    store.openRun("old");
    const first = store.refresh();
    const second = store.refresh();
    const third = store.refresh();
    await flush();
    expect(port.getRun).toHaveBeenCalledTimes(1);
    pending.get("old")![0].resolve(ok(detail("old")));
    await flush();
    expect(port.getRun).toHaveBeenCalledTimes(2);
    expect(store.getSnapshot().summary.data?.runId).toBe("old");
    pending.get("old")![1].resolve(ok(detail("old-second")));
    await Promise.all([first, second, third]);
    expect(store.getSnapshot().summary.data?.runId).toBe("old-second");
    // Keep an old request unresolved, switch run, then deliver it late: it must not touch the new run.
    const oldCycle = store.refresh();
    await flush();
    store.openRun("new");
    const newCycle = store.refresh();
    await flush();
    const newRequest = pending.get("new")![0];
    expect(store.getSnapshot().runId).toBe("new");
    expect(store.getSnapshot().summary.data).toBeNull();
    const oldPending = pending.get("old")!;
    oldPending[oldPending.length - 1].resolve(ok(detail("stale-old")));
    await oldCycle;
    expect(store.getSnapshot().summary.data).toBeNull();
    newRequest.resolve(ok(detail("new")));
    await newCycle;
    expect(store.getSnapshot().summary.data?.runId).toBe("new");
  });

  it("aligns incremental events by seq without sorting, counts invalid/foreign/duplicate/out-of-order and handles reset", async () => {
    let seq = 2;
    const batches: Array<{ text: string; cursor: { offset: number }; reset: boolean }> = [];
    const cursors: Array<{ offset: number } | null> = [];
    const port = makePort({
      readEvents: async (_id, cursor) => {
        cursors.push(cursor);
        const batch = batches.shift() ?? { text: "", cursor: { offset: cursor?.offset ?? 0 }, reset: false };
        return ok({ text: batch.text, nextCursor: batch.cursor, reset: batch.reset });
      },
      readJson: async (_id, path) => {
        if (path === "state.json") return ok(state("run-1", seq));
        if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [] }, tasks: [] });
        if (path === "layout.json") return ok({ nodes: {} });
        return fail({ kind: "missing", message: "no" });
      },
    });
    const line = (n: number, event = "run_started", run = "run-1") => JSON.stringify({ seq: n, event, run_id: run, ts: `t${n}` });
    const firstText = ["", "{bad", JSON.stringify({ event: "run_started", run_id: "run-1" }), line(0), JSON.stringify({ seq: 1, event: 7, run_id: "run-1" }),
      line(2), line(2), line(1), line(4), line(3, "run_started", "other"), line(5, "not_an_event")].join("\n");
    batches.push({ text: firstText, cursor: { offset: 100 }, reset: false });
    const store = await readyStore(port);
    expect(KNOWN_EVENT_NAMES.size).toBe(28);
    let slice = store.getSnapshot().events;
    expect(slice).toMatchObject({ status: "ready", parseErrorCount: 4, rejectedCount: 2, duplicateCount: 1, outOfOrderCount: 1, resetCount: 0, lastCursor: { offset: 100 } });
    expect(slice.confirmed.map((event) => event.seq)).toEqual([2, 1]);
    expect(slice.pending.map((event) => event.seq)).toEqual([4]);
    expect(slice.confirmed[0]).toMatchObject({ seq: 2, raw: { seq: 2, event: "run_started", run_id: "run-1", ts: "t2" }, rawLine: line(2) });
    // Catch up: pending 4 becomes confirmed; a rollback moves seq 2/4 back to pending without dropping them.
    seq = 4; await store.refresh();
    slice = store.getSnapshot().events;
    expect(slice.confirmed.map((event) => event.seq)).toEqual([2, 1, 4]);
    expect(slice.pending).toEqual([]);
    seq = 1; await store.refresh();
    slice = store.getSnapshot().events;
    expect(slice.confirmed.map((event) => event.seq)).toEqual([1]);
    expect(slice.pending.map((event) => event.seq)).toEqual([2, 4]);
    // Full reset clears seen/confirmed/pending and reparses only the new snapshot; counters accumulate.
    batches.push({ text: [line(5), line(3), line(6), line(3)].join("\n"), cursor: { offset: 20 }, reset: true });
    seq = 3; await store.refresh();
    slice = store.getSnapshot().events;
    expect(cursors).toEqual([null, { offset: 100 }, { offset: 100 }, { offset: 100 }]);
    expect(slice).toMatchObject({ status: "ready", resetCount: 1, duplicateCount: 2, outOfOrderCount: 2, lastCursor: { offset: 20 } });
    expect(slice.confirmed.map((event) => event.seq)).toEqual([3]);
    expect(slice.pending.map((event) => event.seq)).toEqual([5, 6]);
    // Missing state.seq disables timeline classification but preserves counters and accepted events.
    seq = Number.NaN; await store.refresh();
    slice = store.getSnapshot().events;
    expect(slice).toMatchObject({ status: "missing", error: { kind: "missing", message: "state.seq unavailable" }, confirmed: [], pending: [], resetCount: 1, duplicateCount: 2 });
  });

  it("backs off exponentially on transport failures up to maxBackoffMs, resets on success and lets manual refresh bypass", async () => {
    const timers = new Map<number, { fn: () => void; ms: number }>();
    const delays: number[] = [];
    let id = 0;
    const scheduler = {
      setTimeout: (fn: () => void, ms: number) => { id++; timers.set(id, { fn, ms }); delays.push(ms); return id; },
      clearTimeout: (handle: number | object) => { timers.delete(handle as number); },
    };
    let failing = false;
    const port = makePort({
      getRun: async (runId) => { await flush(); return failing ? fail({ kind: "network", message: "offline" }) : ok(detail(runId)); },
    });
    const store = new RunStore(port, { autoStart: true, baseIntervalMs: 1000, maxBackoffMs: 4000, ...scheduler });
    store.openRun("run-1");
    await flush();
    expect(store.getSnapshot().summary.status).toBe("ready");
    expect(delays).toEqual([1000]);
    const fire = async () => {
      const entry = [...timers.entries()][0];
      expect(entry).toBeDefined();
      timers.delete(entry[0]);
      entry[1].fn();
      await flush(); await flush();
    };
    failing = true;
    await fire(); expect(store.getSnapshot().summary.status).toBe("stale");
    await fire();
    await fire();
    await fire();
    expect(delays).toEqual([1000, 1000, 2000, 4000, 4000]);
    // Manual refresh does not wait for backoff: it clears the pending timer and runs now.
    failing = false;
    await store.refresh();
    expect(store.getSnapshot().summary.status).toBe("ready");
    expect(delays[delays.length - 1]).toBe(1000);
    store.dispose();
    expect(timers.size).toBe(0);
  });

  it("pauses polling when hidden, refreshes immediately on restore, and settles/clears on close/dispose", async () => {
    const timers = new Map<number, { fn: () => void; ms: number }>();
    let id = 0;
    let visibilityCallback: ((visible: boolean) => void) | null = null;
    const unsubscribe = vi.fn();
    const port = makePort();
    const store = new RunStore(port, {
      baseIntervalMs: 1000,
      setTimeout: (fn, ms) => { id++; timers.set(id, { fn, ms }); return id; },
      clearTimeout: (handle) => { timers.delete(handle as number); },
      setVisibilitySource: (callback) => { visibilityCallback = callback; return unsubscribe; },
    });
    store.openRun("run-1");
    await flush();
    expect(store.getSnapshot().phase).toBe("ready");
    expect(timers.size).toBe(1);
    act(() => { visibilityCallback!(false); });
    expect(store.getSnapshot().visible).toBe(false);
    expect(store.getSnapshot().phase).toBe("hidden");
    expect(timers.size).toBe(0);
    const callsBefore = port.getRun.mock.calls.length;
    act(() => { visibilityCallback!(true); });
    await flush(); await flush();
    expect(port.getRun.mock.calls.length).toBe(callsBefore + 1);
    expect(store.getSnapshot().visible).toBe(true);
    const waiting = store.refresh();
    store.closeRun();
    await waiting;
    expect(store.getSnapshot()).toMatchObject({ runId: null, phase: "idle", state: { status: "idle", data: null }, summary: { status: "idle", data: null } });
    expect(timers.size).toBe(0);
    store.dispose();
    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });
});

describe("#94 useRunStore React binding", () => {
  it("renders the new run only after openRun and keeps selected values stable through getSnapshot identity", async () => {
    const port = makePort({}, "run-1");
    const store = new RunStore(port, { autoStart: false, setVisibilitySource: () => () => undefined });
    const hook = renderHook(() => useRunStore(store));
    expect(hook.result.current.phase).toBe("idle");
    act(() => { store.openRun("run-1"); });
    expect(hook.result.current.runId).toBe("run-1");
    expect(hook.result.current.state.data).toBeNull();
    await act(async () => { await store.refresh(); });
    expect(hook.result.current.state.data?.runId).toBe("run-1");
    const selected = renderHook(() => useRunStore(store, (snapshot) => snapshot.state.data?.runId ?? null));
    expect(selected.result.current).toBe("run-1");
    // The newly opened run resets truth immediately; no old-run name can leak into the UI.
    act(() => { store.openRun("run-2"); });
    expect(hook.result.current.runId).toBe("run-2");
    expect(hook.result.current.state.data).toBeNull();
    expect(selected.result.current).toBeNull();
    await act(async () => { await store.refresh(); });
    expect(hook.result.current.state.data?.runId).toBe("run-2");
    expect(selected.result.current).toBe("run-2");
    expect(store.getSnapshot()).toBe(store.getSnapshot());
    hook.unmount(); selected.unmount(); store.dispose();
  });
});
