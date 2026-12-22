import {
  projectAcceptance, projectState,
  type AcceptanceSlice, type EvaluationSlice, type EventsSlice, type GraphSlice, type RunDetail, type RunEvent,
  type RunSnapshot, type RunSummarySlice, type StateSlice, type StateView,
} from "../../core/run/index.ts";
import { projectRunOverview, type RunOverview, type StageId } from "./index.ts";

const RUN = "20261222T120000000000Z-test0001";
const IDENTITY = { roles: [], versions: {} };
function detail(overrides: Partial<RunDetail> = {}): RunDetail {
  return { projectName: "Atlas Workspace", runId: RUN, status: "completed", createdAt: "2026-12-22T12:00:00Z",
    updatedAt: "2026-12-22T12:05:00Z", pending: false, sealed: true, manifest: { ...IDENTITY, evaluation: null },
    state: { seq: 12, status: "completed", taskCount: 3, ticketCount: 1, pendingCount: 0 }, ...overrides };
}
function event(seq: number, name = "run_status_changed"): RunEvent {
  const raw = { seq, event: name, ts: `2026-12-22T12:00:${String(seq).padStart(2, "0")}Z`, status: "DONE" };
  return { seq, raw, rawLine: JSON.stringify(raw) };
}
function readyEvents(confirmed: readonly RunEvent[], overrides: Partial<EventsSlice> = {}): EventsSlice {
  return { status: "ready", confirmed, pending: [], rejectedCount: 0, duplicateCount: 0, parseErrorCount: 0,
    outOfOrderCount: 0, resetCount: 0, lastCursor: null, error: null, ...overrides };
}
function readyEval(overrides: Partial<EvaluationSlice> = {}): EvaluationSlice {
  return { status: "ready", evaluationId: "eval-0002", goal: { idea: "可审计的运行工作台" }, goalSource: null,
    request: null, decision: null, inputSnapshot: null, reviews: { requirement: null, feasibility: null, delivery: null },
    error: null, warnings: [], ...overrides };
}
const ACCEPTANCE_RAW = { acceptance_id: "acceptance-1", acceptance_kind: "auto", evaluation_id: "eval-0002",
  decision_id: "evaldec-0002", proposal_revision_id: "rev-1", proposal_hash: "sha256:abc", accepted_at: "2026-12-22T12:04:00Z",
  waived_blocking_findings: [], conditions: [], advisory_findings: [] };
function readyAcceptance(pointer = "acceptance-1", raw: unknown = ACCEPTANCE_RAW): AcceptanceSlice {
  return { status: "ready", acceptanceId: pointer, record: projectAcceptance(raw), error: null, warnings: [] };
}
function stateSlice(raw: unknown): StateSlice {
  return { status: "ready", data: projectState(raw), raw, source: null, error: null };
}
function baseSnapshot(overrides: Partial<RunSnapshot> = {}): RunSnapshot {
  const raw = { run_id: RUN, seq: 12, status: "completed", running: [], queue: [], quarantine: [],
    tasks: [{ id: "P-DISCUSSION", status: "DONE" }, { id: "P-REQUIREMENT", status: "DONE" }, { id: "T1.1", status: "DONE" }],
    tickets: [{ id: "T1.1-a1", task_id: "T1.1", status: "DONE" }] };
  return { runId: RUN, generation: 1, visible: true, phase: "ready",
    summary: { status: "ready", data: detail(), error: null, source: null }, state: stateSlice(raw),
    graph: { status: "ready", data: null, raw: { nodes: [], edges: [] }, source: null, error: null },
    layout: { status: "ready", data: null, raw: {}, source: null, error: null }, events: readyEvents([]),
    evaluation: { status: "idle", evaluationId: null, goal: null, goalSource: null, request: null, decision: null,
      inputSnapshot: null, reviews: { requirement: null, feasibility: null, delivery: null }, error: null, warnings: [] },
    acceptance: { status: "idle", acceptanceId: null, record: null, error: null, warnings: [] },
    capabilities: { status: "ready", capabilities: { flags: {} }, error: null }, ...overrides };
}
function stage(view: RunOverview, id: StageId) { return view.stages.find((item) => item.id === id)!; }
const LEGACY_MANIFEST = { idea: "把运行真相同步给团队", evaluation: null, sealed_at: "2026-12-22T12:05:00Z" };

describe("run overview health projection", () => {
  it("projects a legacy completed run and only aligned confirmed events without mutating input", () => {
    const confirmed = [event(1), event(2, "run_started"), event(3), event(4), event(5), event(6), event(7), event(8), event(20), event(9)];
    const snapshot = baseSnapshot({ events: readyEvents(confirmed, { pending: [event(11)] }) });
    const frozenBefore = JSON.stringify(snapshot), manifestBefore = JSON.stringify(LEGACY_MANIFEST);
    const view = projectRunOverview(snapshot, LEGACY_MANIFEST);
    expect(view.header).toMatchObject({ projectName: "Atlas Workspace", title: "把运行真相同步给团队", titleSource: "manifest" });
    expect(view.header.status).toMatchObject({ known: true, raw: "completed", text: "已完成", source: "state" });
    expect(view.stages.map((item) => [item.id, item.tone])).toEqual([
      ["discuss", "done"], ["plan", "done"], ["execute", "done"], ["evaluate", "not_applicable"], ["accept", "done"],
    ]);
    expect(view.tasks).toMatchObject({ total: 3, unknown: [] });
    expect(view.tasks.entries.find((item) => item.status === "DONE")?.count).toBe(3);
    expect(view.tickets.total).toBe(1);
    expect(view.attention).toBe("none");
    expect(view.evaluation).toMatchObject({ applicable: false, available: false, detailNote: "旧流程未启用评价" });
    expect(view.recentEvents.state).toBe("ready");
    expect(view.recentEvents.cutoff).toBe(12);
    expect(view.recentEvents.items.map((item) => item.seq)).toEqual([4, 5, 6, 7, 8, 9].slice(-5));
    expect(view.recentEvents.items.some((item) => item.seq === 20 || item.seq === 11)).toBe(false);
    expect(view.issues).toEqual([]);
    expect(JSON.stringify(snapshot)).toBe(frozenBefore);
    expect(JSON.stringify(LEGACY_MANIFEST)).toBe(manifestBefore);
    for (const item of view.stages) {
      expect(item.target).toMatchObject({ kind: "evidence", viewId: "overview", anchor: `stage-${item.id}` });
      expect(item.evidence.length).toBeGreaterThan(0);
    }
  });

  it("shows the real evaluation waiting shape without promoting historical failed tickets", () => {
    const tasks = [{ id: "P-DISCUSSION", status: "DONE" }, { id: "P-GOAL", status: "DONE" }, { id: "P-PROPOSAL", status: "DONE" },
      { id: "P-REQUIREMENT", status: "DONE" }, { id: "P-TASK", status: "DONE" }, { id: "T1.1", status: "NEEDS_HUMAN" }, { id: "T1.2", status: "BLOCKED" }];
    const tickets = [{ id: "P-TASK-a1", task_id: "P-TASK", status: "FAILED" }, { id: "P-TASK-a2", task_id: "P-TASK", status: "DONE" },
      { id: "T1.1-a1", task_id: "T1.1", status: "DONE" }, { id: "T1.1-a2", task_id: "T1.1", status: "NEEDS_HUMAN" }];
    const evaluation = { status: "waiting_human", cycle_id: "cycle-1", current_evaluation_id: "eval-0002", current_round: 2,
      revisions_used: 1, max_revisions: 2, current_acceptance_id: "acceptance-1", last_decision_id: "evaldec-0002",
      waiting_human: { reason: "needs_human", decision_id: "evaldec-0002" } };
    const raw = { run_id: RUN, seq: 64, status: "needs_human", tasks, tickets, running: [], queue: [], quarantine: [{ ticket_id: "T-old" }], evaluation };
    const evalMetadata = { cycleId: "cycle-1", policyVersion: "1", templateVersion: "1", checklistVersion: "1", maxRevisions: 2 };
    const snapshot = baseSnapshot({
      summary: { status: "ready", data: detail({ status: "needs_human", sealed: false, manifest: { ...IDENTITY, evaluation: evalMetadata } }), error: null, source: null },
      state: stateSlice(raw), evaluation: readyEval(), acceptance: readyAcceptance(), events: readyEvents([event(64, "run_status_changed")]),
    });
    const view = projectRunOverview(snapshot, { idea: "原始产品想法", evaluation: { max_revisions: 2 } });
    expect(view.header.status.text).toBe("等待人工处理");
    expect(view.header.title).toBe("原始产品想法");
    expect(stage(view, "discuss").tone).toBe("done");
    expect(stage(view, "plan").tone).toBe("done");
    expect(stage(view, "execute")).toMatchObject({ tone: "human", status: "等待人工处理" });
    expect(stage(view, "execute").summary).toContain("1 项等待人工");
    expect(stage(view, "execute").summary).toContain("1 项阻塞或失败");
    expect(stage(view, "evaluate")).toMatchObject({ tone: "human", status: "等待人工决定" });
    expect(stage(view, "evaluate").summary).toContain("第 2 轮");
    expect(stage(view, "evaluate").summary).toContain("修订 1/2");
    expect(stage(view, "accept")).toMatchObject({ tone: "active", status: "验收已记录，待封存" });
    expect(view.evaluation).toMatchObject({ applicable: true, available: true, rawStatus: "waiting_human", round: 2, revisionsUsed: 1, maxRevisions: 2 });
    expect(view.tasks.entries.find((item) => item.status === "DONE")?.count).toBe(5);
    expect(view.tickets.entries.find((item) => item.status === "FAILED")?.count).toBe(1);
    expect(view.execution).toEqual({ running: 0, queued: 0, quarantined: 1 });
    expect(view.attention).toBe("attention");
    expect(view.attentionItems.map((item) => item.id)).toEqual(["T1.1", "T1.2"]);
    expect(view.attentionItems.some((item) => /P-TASK-a1/.test(item.id))).toBe(false);
    expect(view.attentionText).toContain("1 项隔离");
    expect(stage(view, "execute").summary).toContain("1 项已隔离");
  });

  it("distinguishes configured evaluation not started from legacy runs", () => {
    const evaluationMetadata = { cycleId: "cycle-1", policyVersion: "1", templateVersion: "1", checklistVersion: "1", maxRevisions: 2 };
    const raw = { run_id: RUN, seq: 4, status: "running", tasks: [], tickets: [], running: [], queue: [], quarantine: [] };
    const snapshot = baseSnapshot({
      summary: { status: "ready", data: detail({ status: "running", sealed: false, pending: true, manifest: { ...IDENTITY, evaluation: evaluationMetadata } }), error: null, source: null },
      state: stateSlice(raw),
    });
    const view = projectRunOverview(snapshot);
    expect(stage(view, "evaluate")).toMatchObject({ tone: "pending", status: "待评价" });
    expect(stage(view, "accept")).toMatchObject({ tone: "pending", status: "尚未验收" });
    expect(view.evaluation.applicable).toBe(true);
    expect(stage(view, "execute")).toMatchObject({ tone: "pending", status: "尚无执行任务" });
    expect(view.attention).toBe("none");
  });

  it("keeps valid acceptance distinct from sealing and never accepts an invalid record", () => {
    const raw = { run_id: RUN, seq: 30, status: "completed", tasks: [{ id: "T1.1", status: "DONE" }], tickets: [], running: [], queue: [], quarantine: [],
      evaluation: { status: "accepted", current_round: 1, revisions_used: 0, max_revisions: 2, current_acceptance_id: "acceptance-1" } };
    const base = baseSnapshot({ state: stateSlice(raw), evaluation: readyEval({ evaluationId: "acceptance-1" }), acceptance: readyAcceptance(),
      summary: { status: "ready", data: detail({ sealed: false }), error: null, source: null } });
    const open = projectRunOverview(base);
    expect(stage(open, "evaluate")).toMatchObject({ tone: "done", status: "已接受" });
    expect(stage(open, "accept")).toMatchObject({ tone: "active", status: "验收已记录，待封存" });
    const sealed = projectRunOverview({ ...base, summary: { ...base.summary, data: detail({ status: "completed", sealed: true }) } });
    expect(stage(sealed, "accept")).toMatchObject({ tone: "done", status: "已验收封存" });
    const invalidRecord = projectAcceptance({ ...ACCEPTANCE_RAW, proposal_hash: "" });
    const invalid = projectRunOverview({ ...base, acceptance: { status: "ready", acceptanceId: "acceptance-1", record: invalidRecord, error: null, warnings: [] } });
    expect(stage(invalid, "accept")).toMatchObject({ tone: "unknown", status: "验收记录无效" });
    expect(stage(invalid, "accept").tone).not.toBe("done");
    expect(invalid.attention).toBe("unknown");
    const noSummary = projectRunOverview({ ...base, summary: { status: "missing", data: null, error: null, source: null } }, null);
    expect(stage(noSummary, "accept")).toMatchObject({ tone: "unknown", status: "封存状态不可用" });
    expect(noSummary.attention).toBe("unknown");
  });

  it("degrades missing state and bad graphs without inventing progress or success", () => {
    const snapshot = baseSnapshot({
      state: { status: "missing", data: null, raw: null, source: null, error: null },
      graph: { status: "parse-error" as GraphSlice["status"], data: null, raw: null, source: null, error: { kind: "malformed", message: "graph 不是合法 JSON" } },
      summary: { status: "ready", data: detail({ status: "completed", sealed: true }), error: null, source: null },
    });
    const view = projectRunOverview(snapshot, null);
    expect(view.header.status).toMatchObject({ known: false, source: "summary", text: "状态不可用（摘要：已完成）" });
    expect(view.stages).toHaveLength(5);
    expect(view.stages.every((item) => item.tone === "unknown" && item.status === "不可用")).toBe(true);
    expect(view.attention).toBe("unknown");
    expect(view.tasks).toEqual({ total: null, entries: [], unknown: [] });
    expect(view.recentEvents.state).toBe("unavailable");
    expect(view.issues.map((item) => item.source)).toEqual(expect.arrayContaining(["state.json", "graph.json"]));

    const badGraph = projectRunOverview(baseSnapshot({ graph: snapshot.graph }), LEGACY_MANIFEST);
    expect(stage(badGraph, "accept").tone).toBe("done");
    expect(badGraph.issues).toEqual([expect.objectContaining({ source: "graph.json", status: "parse-error" })]);
    expect(badGraph.issues[0].message).toContain("graph 不是合法 JSON");
  });

  it("preserves unknown enum text and treats unavailable evaluation detail as unknown", () => {
    const raw = { run_id: RUN, seq: 9, status: "mystery", tasks: [{ id: "T1.1", status: "PAUSED_SOMEDAY" }],
      tickets: [{ id: "T1.1-a1", status: "RUNNING" }], running: [], queue: [], quarantine: [] };
    const view = projectRunOverview(baseSnapshot({ state: stateSlice(raw) }), null);
    expect(view.header.status).toMatchObject({ known: false, raw: "mystery", text: "未识别：mystery" });
    expect(stage(view, "execute")).toMatchObject({ tone: "unknown", status: "存在未识别状态" });
    expect(stage(view, "execute").summary).toContain("PAUSED_SOMEDAY");
    expect(view.tasks.unknown).toEqual([{ raw: "PAUSED_SOMEDAY", count: 1 }]);
    expect(view.attention).toBe("unknown");
    expect(view.activeItems).toEqual([{ kind: "工单", id: "T1.1-a1", status: "RUNNING" }]);

    const evaluating = { ...raw, status: "needs_human", tasks: [{ id: "T1.1", status: "DONE" }],
      evaluation: { status: "running", current_round: 1, current_acceptance_id: null } };
    const unavailable = baseSnapshot({ state: stateSlice(evaluating),
      evaluation: { ...readyEval(), status: "missing" } });
    const degraded = projectRunOverview(unavailable, { evaluation: { max_revisions: 2 } });
    expect(stage(degraded, "evaluate")).toMatchObject({ tone: "unknown", status: "评价详情不可用" });
    expect(stage(degraded, "evaluate").summary).toContain("缺失");
    expect(degraded.evaluation.available).toBe(false);
    expect(degraded.attention).toBe("unknown");
    expect(degraded.issues).toEqual([expect.objectContaining({ source: "evaluation.json", status: "missing" })]);
  });

  it("does not turn malformed or missing arrays into zero counts", () => {
    const raw = { run_id: RUN, seq: 1, status: "running", tasks: "not-an-array", tickets: [] };
    const view = projectRunOverview(baseSnapshot({ state: stateSlice(raw) }), null);
    expect(view.tasks).toEqual({ total: null, entries: [], unknown: [] });
    expect(stage(view, "execute")).toMatchObject({ tone: "unknown", status: "任务数据不可用" });
    expect(view.execution).toEqual({ running: null, queued: null, quarantined: null });
    expect(view.attention).toBe("unknown");
    expect(view.issues.some((item) => item.source === "state.json" && item.message.includes("不是数组"))).toBe(true);
  });

  it("keeps recent events alignment, malformed-line diagnostics and title fallback honest", () => {
    const raw = { run_id: RUN, seq: 5, status: "completed", tasks: [], tickets: [], running: [], queue: [], quarantine: [], evaluation: { status: "pending" } };
    const events = readyEvents([event(6), event(2), event(1), event(3), event(4), event(5), event(9)], { parseErrorCount: 2 });
    const snapshot = baseSnapshot({ state: stateSlice(raw), events, evaluation: readyEval(),
      summary: { ...baseSnapshot().summary, data: detail({ projectName: "Atlas", manifest: null }) } });
    const view = projectRunOverview(snapshot, null);
    expect(view.header.title).toBe("可审计的运行工作台");
    expect(view.header.titleSource).toBe("evaluation");
    expect(view.recentEvents.items.map((item) => item.seq)).toEqual([2, 1, 3, 4, 5]);
    expect(view.recentEvents.items[0].label).toBe("运行状态变化");
    expect(view.recentEvents.items[0].detail).toBe("status=DONE");
    expect(view.issues).toEqual([expect.objectContaining({ source: "events.jsonl", status: "ready" })]);
    expect(view.issues[0].message).toContain("2 条");
    const unknownCutoff = projectRunOverview({ ...snapshot, state: stateSlice({ ...raw, seq: "five" }) }, null);
    expect(unknownCutoff.recentEvents).toMatchObject({ state: "unavailable", cutoff: null, items: [] });
    expect(unknownCutoff.issues.some((item) => item.message.includes("state.seq"))).toBe(true);
  });
});
