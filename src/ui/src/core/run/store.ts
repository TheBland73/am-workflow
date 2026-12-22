import { readEnum } from "./enums.ts";
import { alignLedger, emptyLedger, ingestEvents, type EventLedger, type RunEvent } from "./events.ts";
import { projectAcceptance, type AcceptanceView } from "./evaluation-view.ts";
import { projectGraph, type GraphView } from "./graph-view.ts";
import { projectLayout, type LayoutView } from "./layout-view.ts";
import { isPlainRecord } from "./paths.ts";
import { projectState, type StateView } from "./state-view.ts";
import type { EventBatch, EventCursor, RunCapabilities, RunDataError, RunDataPort, RunDataResult, RunDetail } from "./types.ts";
export type RunSliceStatus = "idle" | "loading" | "ready" | "missing" | "parse-error" | "forbidden" | "request-error" | "stale";
export interface DataSourceRef { readonly runId: string; readonly path: string; readonly source: "api" | "cache" }
export interface StateSlice { readonly status: RunSliceStatus; readonly data: StateView | null; readonly raw: unknown; readonly source: DataSourceRef | null; readonly error: RunDataError | null }
export interface GraphSlice { readonly status: RunSliceStatus; readonly data: GraphView | null; readonly raw: unknown; readonly source: DataSourceRef | null; readonly error: RunDataError | null }
export interface LayoutSlice { readonly status: RunSliceStatus; readonly data: LayoutView | null; readonly raw: unknown; readonly source: DataSourceRef | null; readonly error: RunDataError | null }
export interface RunSummarySlice { readonly status: RunSliceStatus; readonly data: RunDetail | null; readonly error: RunDataError | null; readonly source: DataSourceRef | null }
export interface RunCapabilitiesSlice { readonly status: RunSliceStatus; readonly capabilities: RunCapabilities; readonly error: RunDataError | null }
export interface EventsSlice {
  readonly status: RunSliceStatus; readonly confirmed: readonly RunEvent[]; readonly pending: readonly RunEvent[];
  readonly rejectedCount: number; readonly duplicateCount: number; readonly parseErrorCount: number;
  readonly outOfOrderCount: number; readonly resetCount: number; readonly lastCursor: EventCursor | null; readonly error: RunDataError | null;
  /** Well-formed lines whose event name is not in the published vocabulary. */
  readonly unknownConfirmed?: readonly RunEvent[]; readonly unknownPending?: readonly RunEvent[];
  readonly unknownEventCount?: number;
  readonly foreignRunCount?: number;
}
export interface EvaluationSlice {
  readonly status: RunSliceStatus; readonly evaluationId: string | null; readonly goal: Readonly<Record<string, unknown>> | null;
  readonly goalSource: DataSourceRef | null; readonly request: Readonly<Record<string, unknown>> | null;
  readonly decision: Readonly<Record<string, unknown>> | null; readonly inputSnapshot: Readonly<Record<string, unknown>> | null;
  readonly reviews: Readonly<Record<"requirement" | "feasibility" | "delivery", Readonly<Record<string, unknown>> | null>>;
  readonly error: RunDataError | null; readonly warnings: readonly string[];
}
export interface AcceptanceSlice { readonly status: RunSliceStatus; readonly acceptanceId: string | null; readonly record: AcceptanceView | null; readonly error: RunDataError | null; readonly warnings: readonly string[] }
export interface RunSnapshot {
  readonly runId: string | null; readonly generation: number; readonly visible: boolean;
  readonly phase: "idle" | "loading" | "ready" | "partial" | "hidden";
  readonly summary: RunSummarySlice; readonly state: StateSlice; readonly graph: GraphSlice; readonly layout: LayoutSlice;
  readonly events: EventsSlice; readonly evaluation: EvaluationSlice; readonly acceptance: AcceptanceSlice; readonly capabilities: RunCapabilitiesSlice;
}
export interface RunStoreOptions {
  readonly now?: () => number; readonly setTimeout?: (callback: () => void, ms: number) => number | object;
  readonly clearTimeout?: (handle: number | object) => void; readonly baseIntervalMs?: number;
  readonly maxBackoffMs?: number; readonly pageSize?: number; readonly autoStart?: boolean;
  readonly setVisibilitySource?: (callback: (visible: boolean) => void) => () => void;
}
export type SnapshotSelector<T> = (snapshot: RunSnapshot) => T;
export interface SelectedValue<T> { (): T; subscribe(listener: () => void): () => void }
const EMPTY_REVIEWS = Object.freeze({ requirement: null, feasibility: null, delivery: null });
const noError = (): null => null;
function summarySlice(status: RunSliceStatus): RunSummarySlice { return { status, data: null, error: noError(), source: null }; }
function stateSlice(status: RunSliceStatus): StateSlice { return { status, data: null, raw: null, source: null, error: null }; }
function graphSlice(status: RunSliceStatus): GraphSlice { return { status, data: null, raw: null, source: null, error: null }; }
function layoutSlice(status: RunSliceStatus): LayoutSlice { return { status, data: null, raw: null, source: null, error: null }; }
function capabilitiesSlice(status: RunSliceStatus): RunCapabilitiesSlice { return { status, capabilities: { flags: {} }, error: null }; }
function eventsSlice(status: RunSliceStatus, ledger: EventLedger, error: RunDataError | null = null): EventsSlice {
  return { status, confirmed: ledger.confirmed, pending: ledger.pending, rejectedCount: ledger.rejectedCount,
    duplicateCount: ledger.duplicateCount, parseErrorCount: ledger.parseErrorCount, outOfOrderCount: ledger.outOfOrderCount,
    resetCount: ledger.resetCount, lastCursor: ledger.lastCursor, error,
    unknownConfirmed: ledger.confirmedUnknown, unknownPending: ledger.pendingUnknown, unknownEventCount: ledger.unknownEvents.length,
    foreignRunCount: ledger.foreignRunCount };
}
function evaluationSlice(status: RunSliceStatus): EvaluationSlice {
  return { status, evaluationId: null, goal: null, goalSource: null, request: null, decision: null,
    inputSnapshot: null, reviews: EMPTY_REVIEWS, error: null, warnings: [] };
}
function acceptanceSlice(status: RunSliceStatus): AcceptanceSlice { return { status, acceptanceId: null, record: null, error: null, warnings: [] } }
function idleSnapshot(visible: boolean, generation: number): RunSnapshot {
  return { runId: null, generation, visible, phase: "idle", summary: summarySlice("idle"), state: stateSlice("idle"),
    graph: graphSlice("idle"), layout: layoutSlice("idle"), events: eventsSlice("idle", emptyLedger()),
    evaluation: evaluationSlice("idle"), acceptance: acceptanceSlice("idle"), capabilities: capabilitiesSlice("idle") };
}
function failure(kind: RunDataError["kind"], message: string, code?: string): RunDataError { return { kind, message, ...(code === undefined ? {} : { code }) }; }
function exceptional(error: unknown): RunDataError { return failure("network", error instanceof Error ? error.message : String(error)); }
function isTransport(error: RunDataError): boolean {
  return error.kind === "network" || error.kind === "timeout" || error.kind === "http" || error.kind === "invalid-response" || error.kind === "aborted";
}
function errorStatus(error: RunDataError): RunSliceStatus {
  return isTransport(error) ? "request-error" : error.kind === "missing" ? "missing" : error.kind === "forbidden" ? "forbidden" : "parse-error";
}
function phaseOf(snapshot: Omit<RunSnapshot, "phase">): RunSnapshot["phase"] {
  if (snapshot.runId === null) return "idle";
  if (!snapshot.visible) return "hidden";
  const slices = [snapshot.summary, snapshot.state, snapshot.graph, snapshot.layout, snapshot.events, snapshot.evaluation, snapshot.acceptance, snapshot.capabilities];
  if (slices.some((slice) => slice.status === "loading" || slice.status === "idle")) return "loading";
  return slices.some((slice) => slice.status === "request-error" || slice.status === "stale" || slice.status === "forbidden" || slice.status === "parse-error") ? "partial" : "ready";
}
interface CycleContext { transportFailed: boolean }
interface EvaluationData {
  goal: Readonly<Record<string, unknown>> | null; request: Readonly<Record<string, unknown>> | null;
  decision: Readonly<Record<string, unknown>> | null; inputSnapshot: Readonly<Record<string, unknown>> | null;
  reviews: { requirement: Readonly<Record<string, unknown>> | null; feasibility: Readonly<Record<string, unknown>> | null; delivery: Readonly<Record<string, unknown>> | null };
}
/** Per-instance observable state coordinator. All transport goes through the supplied read-only port. */
export class RunStore {
  private readonly port: RunDataPort;
  private readonly baseIntervalMs: number;
  private readonly maxBackoffMs: number;
  private readonly autoStart: boolean;
  private readonly setTimer: (callback: () => void, ms: number) => number | object;
  private readonly clearTimer: (handle: number | object) => void;
  private readonly listeners = new Set<() => void>();
  private readonly unsubscribeVisibility: () => void;
  private snapshot: RunSnapshot;
  private ledger: EventLedger = emptyLedger();
  private generation = 0;
  private running: Promise<void> | null = null;
  private controller: AbortController | null = null;
  private timer: number | object | null = null;
  private trailingRequested = false;
  private waiters: Array<() => void> = [];
  private consecutiveFailures = 0;
  private disposed = false;
  constructor(port: RunDataPort, options: RunStoreOptions = {}) {
    this.port = port;
    this.baseIntervalMs = options.baseIntervalMs ?? 1000;
    this.maxBackoffMs = options.maxBackoffMs ?? 30000;
    this.autoStart = options.autoStart ?? true;
    this.setTimer = options.setTimeout ?? ((callback, ms) => globalThis.setTimeout(callback, ms));
    this.clearTimer = options.clearTimeout ?? ((handle) => globalThis.clearTimeout(handle as ReturnType<typeof setTimeout>));
    const doc = typeof document === "undefined" ? null : document;
    const initialVisible = doc === null || doc.visibilityState !== "hidden";
    this.snapshot = idleSnapshot(initialVisible, 0);
    const subscribeVisibility = options.setVisibilitySource ?? ((callback: (visible: boolean) => void) => {
      if (doc === null) return () => undefined;
      const listener = (): void => callback(doc.visibilityState !== "hidden");
      doc.addEventListener("visibilitychange", listener);
      return () => doc.removeEventListener("visibilitychange", listener);
    });
    this.unsubscribeVisibility = subscribeVisibility((visible) => this.setVisible(visible));
  }
  readonly getSnapshot = (): RunSnapshot => this.snapshot;
  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  openRun(runId: string): void {
    if (this.disposed) return;
    this.cancelCurrent();
    this.generation++;
    this.ledger = emptyLedger();
    this.running = null;
    const loading = this.autoStart && this.snapshot.visible;
    const status: RunSliceStatus = loading ? "loading" : "idle";
    const next: RunSnapshot = {
      runId, generation: this.generation, visible: this.snapshot.visible, phase: "idle",
      summary: summarySlice(status), state: stateSlice(status), graph: graphSlice(status), layout: layoutSlice(status),
      events: eventsSlice(status, this.ledger), evaluation: evaluationSlice(status), acceptance: acceptanceSlice(status),
      capabilities: capabilitiesSlice(status),
    };
    this.publish(next);
    if (loading) void this.startCycle();
  }
  refresh(): Promise<void> {
    if (this.disposed || this.snapshot.runId === null) return Promise.resolve();
    if (this.running === null) return this.startCycle();
    this.trailingRequested = true;
    return new Promise<void>((resolve) => { this.waiters.push(resolve); });
  }
  closeRun(): void {
    if (this.snapshot.runId === null && this.running === null) return;
    this.cancelCurrent();
    this.generation++;
    this.running = null;
    this.ledger = emptyLedger();
    this.publish(idleSnapshot(this.snapshot.visible, this.generation));
  }
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.cancelCurrent();
    this.generation++;
    this.running = null;
    this.unsubscribeVisibility();
    this.listeners.clear();
    this.snapshot = idleSnapshot(this.snapshot.visible, this.generation);
  }
  setVisible(visible: boolean): void {
    if (this.disposed || visible === this.snapshot.visible) return;
    const wasVisible = this.snapshot.visible;
    this.publish({ ...this.snapshot, visible });
    if (!visible) {
      this.clearScheduled();
      return;
    }
    if (!wasVisible && this.autoStart && this.snapshot.runId !== null) void this.refresh();
  }
  private publish(next: RunSnapshot): void {
    const { phase: _ignored, ...withoutPhase } = next;
    const computed: RunSnapshot = { ...withoutPhase, phase: phaseOf(withoutPhase) };
    this.snapshot = computed;
    for (const listener of [...this.listeners]) listener();
  }
  private update(patch: Partial<RunSnapshot>): void { this.publish({ ...this.snapshot, ...patch }); }
  private cancelCurrent(): void {
    this.clearScheduled();
    this.controller?.abort();
    this.controller = null;
    this.trailingRequested = false;
    const waiters = this.waiters;
    this.waiters = [];
    for (const resolve of waiters) resolve();
  }
  private clearScheduled(): void {
    if (this.timer !== null) { this.clearTimer(this.timer); this.timer = null; }
  }
  private scheduleNext(): void {
    if (this.disposed || !this.autoStart || !this.snapshot.visible || this.snapshot.runId === null) return;
    this.clearScheduled();
    const exponent = Math.max(0, this.consecutiveFailures - 1);
    const delay = Math.min(this.baseIntervalMs * 2 ** exponent, this.maxBackoffMs);
    const generation = this.generation;
    this.timer = this.setTimer(() => {
      this.timer = null;
      if (this.disposed || generation !== this.generation || this.snapshot.runId === null || !this.snapshot.visible) return;
      if (this.running === null) void this.startCycle();
    }, delay);
  }
  private startCycle(): Promise<void> {
    this.clearScheduled();
    const generation = this.generation;
    const runId = this.snapshot.runId;
    if (runId === null || this.disposed) return Promise.resolve();
    const controller = new AbortController();
    this.controller = controller;
    const current = this.snapshot;
    this.update({
      summary: current.summary.status === "idle" ? { ...current.summary, status: "loading" } : current.summary,
      state: current.state.status === "idle" ? { ...current.state, status: "loading" } : current.state,
      graph: current.graph.status === "idle" ? { ...current.graph, status: "loading" } : current.graph,
      layout: current.layout.status === "idle" ? { ...current.layout, status: "loading" } : current.layout,
      capabilities: current.capabilities.status === "idle" ? { ...current.capabilities, status: "loading" } : current.capabilities,
      events: current.events.status === "idle" ? { ...current.events, status: "loading" } : current.events,
      evaluation: current.evaluation.status === "idle" ? { ...current.evaluation, status: "loading" } : current.evaluation,
      acceptance: current.acceptance.status === "idle" ? { ...current.acceptance, status: "loading" } : current.acceptance,
    });
    const context: CycleContext = { transportFailed: false };
    const cycle = this.runCycle(generation, runId, controller.signal, context)
      .catch(() => true)
      .then((failed) => { if (generation === this.generation) this.consecutiveFailures = failed ? this.consecutiveFailures + 1 : 0; });
    let tracked: Promise<void>;
    tracked = cycle.finally(() => {
      if (this.running !== tracked) return;
      this.running = null;
      this.controller = null;
      if (this.generation !== generation) return;
      if (this.trailingRequested && this.snapshot.runId !== null) {
        this.trailingRequested = false;
        const waiters = this.waiters;
        this.waiters = [];
        const trailing = this.startCycle();
        void trailing.then(() => { for (const resolve of waiters) resolve(); });
        return;
      }
      this.scheduleNext();
    });
    this.running = tracked;
    return tracked;
  }
  private async runCycle(generation: number, runId: string, signal: AbortSignal, context: CycleContext): Promise<boolean> {
    const allowed = (): boolean => !this.disposed && generation === this.generation && signal.aborted === false;
    const stateTask = this.loadState(runId, signal, context, allowed);
    const afterState = stateTask.then(() => this.loadAfterState(runId, signal, context, allowed));
    await Promise.all([
      this.loadSummary(runId, signal, context, allowed), stateTask,
      this.loadGraph(runId, signal, context, allowed), this.loadLayout(runId, signal, context, allowed),
      this.loadCapabilities(runId, signal, context, allowed), afterState,
    ]);
    return context.transportFailed;
  }
  private async getJson(runId: string, path: string, signal: AbortSignal): Promise<RunDataResult<unknown>> {
    try { return await this.port.readJson(runId, path, { signal }); } catch (error) { return { ok: false, error: exceptional(error) }; }
  }
  private async getSummary(runId: string, signal: AbortSignal): Promise<RunDataResult<RunDetail>> {
    try { return await this.port.getRun(runId, { signal }); } catch (error) { return { ok: false, error: exceptional(error) }; }
  }
  private async getCaps(runId: string, signal: AbortSignal): Promise<RunDataResult<RunCapabilities>> {
    try { return await this.port.getCapabilities(runId, { signal }); } catch (error) { return { ok: false, error: exceptional(error) }; }
  }
  private ref(runId: string, path: string, source: "api" | "cache" = "api"): DataSourceRef { return { runId, path, source }; }
  private noteError(context: CycleContext, error: RunDataError): void { if (isTransport(error)) context.transportFailed = true; }
  private staleRef(source: DataSourceRef | null): DataSourceRef | null { return source === null ? null : { ...source, source: "cache" }; }
  private failedSlice<K extends "summary" | "state" | "graph" | "layout">(current: RunSnapshot[K], error: RunDataError): RunSnapshot[K] {
    const hasData = current.data !== null;
    if (isTransport(error) && hasData) {
      return { ...current, status: "stale", error, source: this.staleRef(current.source) } as RunSnapshot[K];
    }
    const source = "source" in current ? (hasData ? this.staleRef(current.source) : null) : null;
    return { ...current, status: errorStatus(error), data: null, ...("raw" in current ? { raw: null } : {}), source, error } as RunSnapshot[K];
  }
  private async loadSummary(runId: string, signal: AbortSignal, context: CycleContext, allowed: () => boolean): Promise<void> {
    const result = await this.getSummary(runId, signal);
    if (!allowed()) return;
    const old = this.snapshot.summary;
    if (!result.ok) { this.noteError(context, result.error); this.update({ summary: this.failedSlice<"summary">(old, result.error) }); return; }
    if (!isPlainRecord(result.data)) {
      const error = failure("invalid-response", "summary 不是对象");
      this.noteError(context, error);
      this.update({ summary: this.failedSlice<"summary">(old, error) });
      return;
    }
    this.update({ summary: { status: "ready", data: result.data, error: null, source: this.ref(runId, `api/runs/${runId}`) } });
  }
  private async loadCapabilities(runId: string, signal: AbortSignal, context: CycleContext, allowed: () => boolean): Promise<void> {
    const result = await this.getCaps(runId, signal);
    if (!allowed()) return;
    const old = this.snapshot.capabilities;
    if (!result.ok) {
      this.noteError(context, result.error);
      if (isTransport(result.error) && old.status !== "idle" && old.status !== "loading") {
        this.update({ capabilities: { ...old, status: "stale", error: result.error } });
      } else this.update({ capabilities: { status: errorStatus(result.error), capabilities: { flags: {} }, error: result.error } });
      return;
    }
    if (!isPlainRecord(result.data) || !isPlainRecord(result.data.flags)) {
      const error = failure("invalid-response", "capabilities 形状无效");
      this.noteError(context, error);
      this.update({ capabilities: { ...old, status: old.status === "ready" || old.status === "stale" ? "stale" : "request-error", error } });
      return;
    }
    this.update({ capabilities: { status: "ready", capabilities: result.data, error: null } });
  }
  private async loadState(runId: string, signal: AbortSignal, context: CycleContext, allowed: () => boolean): Promise<void> {
    const result = await this.getJson(runId, "state.json", signal);
    if (!allowed()) return;
    const old = this.snapshot.state;
    if (!result.ok) { this.noteError(context, result.error); this.update({ state: this.failedSlice<"state">(old, result.error) }); return; }
    if (!isPlainRecord(result.data)) {
      const error = failure("malformed", "state.json 顶层不是对象");
      this.update({ state: { status: "parse-error", data: null, raw: result.data, source: null, error } });
      return;
    }
    const view = projectState(result.data);
    this.update({ state: { status: "ready", data: view, raw: result.data, source: this.ref(runId, "state.json"), error: null } });
  }
  private async loadGraph(runId: string, signal: AbortSignal, context: CycleContext, allowed: () => boolean): Promise<void> {
    const result = await this.getJson(runId, "graph.json", signal);
    if (!allowed()) return;
    const old = this.snapshot.graph;
    if (!result.ok) { this.noteError(context, result.error); this.update({ graph: this.failedSlice<"graph">(old, result.error) }); return; }
    if (!isPlainRecord(result.data)) {
      this.update({ graph: { status: "parse-error", data: null, raw: result.data, source: null, error: failure("malformed", "graph.json 顶层不是对象") } });
      return;
    }
    this.update({ graph: { status: "ready", data: projectGraph(result.data), raw: result.data, source: this.ref(runId, "graph.json"), error: null } });
  }
  private async loadLayout(runId: string, signal: AbortSignal, context: CycleContext, allowed: () => boolean): Promise<void> {
    const result = await this.getJson(runId, "layout.json", signal);
    if (!allowed()) return;
    const old = this.snapshot.layout;
    if (!result.ok) { this.noteError(context, result.error); this.update({ layout: this.failedSlice<"layout">(old, result.error) }); return; }
    if (!isPlainRecord(result.data)) {
      this.update({ layout: { status: "parse-error", data: null, raw: result.data, source: null, error: failure("malformed", "layout.json 顶层不是对象") } });
      return;
    }
    const view = projectLayout(result.data);
    if (!view.valid) {
      this.update({ layout: { status: "parse-error", data: null, raw: result.data, source: null, error: failure("malformed", view.warnings.join("; ")) } });
      return;
    }
    this.update({ layout: { status: "ready", data: view, raw: result.data, source: this.ref(runId, "layout.json"), error: null } });
  }
  private async loadAfterState(runId: string, signal: AbortSignal, context: CycleContext, allowed: () => boolean): Promise<void> {
    if (!allowed()) return;
    const state = this.snapshot.state;
    if (state.data === null) {
      const error = state.error ?? failure("missing", "state unavailable");
      this.update({ events: eventsSlice("missing", this.ledger, error), evaluation: evaluationSlice("missing"), acceptance: acceptanceSlice("missing") });
      return;
    }
    const seq = state.data.seq;
    if (seq === null) {
      this.ledger = alignLedger(this.ledger, null);
      const error = failure("missing", "state.seq unavailable");
      this.update({ events: eventsSlice("missing", this.ledger, error) });
    }
    const pointer = state.data.evaluation?.raw;
    const evalRaw: unknown = isPlainRecord(pointer) ? pointer.current_evaluation_id : undefined;
    const accRaw: unknown = isPlainRecord(pointer) ? pointer.current_acceptance_id : undefined;
    await Promise.all([
      seq === null ? Promise.resolve() : this.loadEvents(runId, seq, signal, allowed),
      this.loadEvaluation(runId, evalRaw, signal, context, allowed),
      this.loadAcceptance(runId, accRaw, signal, context, allowed),
    ]);
  }
  private async loadEvents(runId: string, seq: number, signal: AbortSignal, allowed: () => boolean): Promise<void> {
    let result: RunDataResult<EventBatch>;
    try { result = await this.port.readEvents(runId, this.ledger.lastCursor, { signal }); }
    catch (error) { result = { ok: false, error: exceptional(error) }; }
    if (!allowed()) return;
    if (!result.ok) {
      const error = result.error;
      const hasTimeline = this.ledger.lastCursor !== null || this.ledger.events.length > 0;
      const status: RunSliceStatus = error.kind === "missing" ? "missing" : error.kind === "forbidden" ? "forbidden"
        : isTransport(error) && hasTimeline ? "stale" : errorStatus(error);
      const aligned = alignLedger(this.ledger, seq);
      this.ledger = aligned;
      this.update({ events: eventsSlice(status, aligned, error) });
      return;
    }
    const batch = result.data;
    if (!isPlainRecord(batch) || typeof batch.text !== "string" || typeof batch.reset !== "boolean"
      || !isPlainRecord(batch.nextCursor) || typeof batch.nextCursor.offset !== "number"
      || !Number.isSafeInteger(batch.nextCursor.offset) || batch.nextCursor.offset < 0) {
      const aligned = alignLedger(this.ledger, seq);
      this.ledger = aligned;
      this.update({ events: eventsSlice(hasLedger(this.ledger) ? "stale" : "request-error", aligned, failure("invalid-response", "events batch 形状无效")) });
      return;
    }
    const next = { offset: batch.nextCursor.offset };
    this.ledger = alignLedger(ingestEvents(this.ledger, batch.text, runId, next, batch.reset), seq);
    this.update({ events: eventsSlice("ready", this.ledger, null) });
  }
  private async loadEvaluation(
    runId: string, rawId: unknown, signal: AbortSignal, context: CycleContext, allowed: () => boolean,
  ): Promise<void> {
    if (!allowed()) return;
    const old = this.snapshot.evaluation;
    if (rawId === undefined || rawId === null) {
      this.update({ evaluation: evaluationSlice("missing") });
      return;
    }
    if (typeof rawId !== "string" || !/^eval-\d{4}$/.test(rawId)) {
      this.update({ evaluation: { ...evaluationSlice("ready"), warnings: [`current_evaluation_id 无效，跳过读取：${String(rawId)}`] } });
      return;
    }
    const evaluationId = rawId;
    const base = `evaluations/${evaluationId}`;
    const definitions = [
      ["goal", "targets/goal.json"], ["request", `${base}/request.json`], ["decision", `${base}/decision.json`],
      ["inputSnapshot", `${base}/input-snapshot.json`], ["requirement", `${base}/reviews/requirement.json`],
      ["feasibility", `${base}/reviews/feasibility.json`], ["delivery", `${base}/reviews/delivery.json`],
    ] as const;
    const results = await Promise.all(definitions.map(async ([field, path]) => ({ field, path, result: await this.getJson(runId, path, signal) })));
    if (!allowed()) return;
    const data: EvaluationData = { goal: null, request: null, decision: null, inputSnapshot: null, reviews: { requirement: null, feasibility: null, delivery: null } };
    const warnings: string[] = [];
    let fatal: RunDataError | null = null;
    let forbidden: RunDataError | null = null;
    for (const { field, path, result } of results) {
      if (!result.ok) {
        if (result.error.kind === "forbidden") { forbidden ??= result.error; this.noteError(context, result.error); }
        else if (isTransport(result.error)) { fatal ??= result.error; this.noteError(context, result.error); }
        else if (result.error.kind === "malformed") warnings.push(`${path} 无法解析`);
        continue;
      }
      if (!isPlainRecord(result.data)) { warnings.push(`${path} 顶层不是对象`); continue; }
      if (field === "goal" || field === "request" || field === "decision" || field === "inputSnapshot") data[field] = result.data;
      else data.reviews[field] = result.data;
    }
    const goodOld = (old.status === "ready" || old.status === "stale") && old.evaluationId === evaluationId;
    if (forbidden !== null) {
      this.update({ evaluation: { ...evaluationSlice("forbidden"), evaluationId, error: forbidden, warnings } });
      return;
    }
    if (fatal !== null) {
      if (goodOld) { this.update({ evaluation: { ...old, status: "stale", error: fatal } }); return; }
      this.update({
        evaluation: {
          status: "request-error", evaluationId, ...data, goalSource: data.goal === null ? null : this.ref(runId, "targets/goal.json"),
          error: fatal, warnings,
        },
      });
      return;
    }
    this.update({
      evaluation: {
        status: "ready", evaluationId, ...data, goalSource: data.goal === null ? null : this.ref(runId, "targets/goal.json"),
        error: null, warnings,
      },
    });
  }
  private async loadAcceptance(
    runId: string, rawId: unknown, signal: AbortSignal, context: CycleContext, allowed: () => boolean,
  ): Promise<void> {
    if (!allowed()) return;
    const old = this.snapshot.acceptance;
    if (rawId === undefined || rawId === null) { this.update({ acceptance: acceptanceSlice("missing") }); return; }
    if (typeof rawId !== "string" || !/^acceptance-\d{4}$/.test(rawId)) {
      this.update({ acceptance: { ...acceptanceSlice("missing"), warnings: [`current_acceptance_id 无效，跳过读取：${String(rawId)}`] } });
      return;
    }
    const acceptanceId = rawId;
    const result = await this.getJson(runId, `acceptances/${acceptanceId}.json`, signal);
    if (!allowed()) return;
    if (!result.ok) {
      this.noteError(context, result.error);
      if (result.error.kind === "missing") {
        this.update({ acceptance: { status: "missing", acceptanceId, record: null, error: null, warnings: [] } });
      } else if (isTransport(result.error) && (old.status === "ready" || old.status === "stale") && old.acceptanceId === acceptanceId) {
        this.update({ acceptance: { ...old, status: "stale", error: result.error } });
      } else {
        this.update({ acceptance: { status: errorStatus(result.error), acceptanceId, record: null, error: result.error, warnings: [] } });
      }
      return;
    }
    const record = projectAcceptance(result.data);
    if (!record.valid || record.acceptanceId !== acceptanceId) {
      const reason = record.valid ? `acceptance_id 与 state 指针不一致：${record.acceptanceId ?? "—"}` : record.warnings.join("; ");
      this.update({ acceptance: { status: "parse-error", acceptanceId, record, error: failure("malformed", reason), warnings: record.warnings } });
      return;
    }
    this.update({ acceptance: { status: "ready", acceptanceId, record, error: null, warnings: [] } });
  }
}
function hasLedger(ledger: EventLedger): boolean { return ledger.lastCursor !== null || ledger.events.length > 0 || ledger.unknownEvents.length > 0; }
export type { RunEvent };
