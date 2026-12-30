import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RunDataPort, RunDataPreview, RunDataResult, RunEvent, RunSnapshot } from "../core/run";
import type { EvaluationBundle, EvaluationLedger, JsonObject, Resource } from "../modules/evaluation";
import { EvaluationScreen, EVALUATION_RECENT_ROUNDS } from "../modules/evaluation/EvaluationView";
import { TimelineView, TIMELINE_RENDER_LIMIT } from "../modules/evidence/TimelineView";
import { FilesView } from "../modules/evidence/FilesView";
import { projectTodos } from "../modules/interventions";

const RUN = "20261223T120000000000Z-scale106";
const ok = <T,>(data: T, path = "fixture.json"): Resource<T> => ({ path, state: "ok", data });
const good = <T,>(data: T): RunDataResult<T> => ({ ok: true, data });

const timelineEvent = (seq: number): RunEvent => {
  const raw = { event: "task_created", seq, ts: "2026-12-23T12:00:00Z", task_id: `T-${seq % 300}`, payload: { seq, note: "x".repeat(40) } };
  return { seq, raw, rawLine: JSON.stringify(raw) };
};

function timelineSnapshot(confirmed: readonly RunEvent[]): RunSnapshot {
  return {
    runId: RUN, generation: 1, visible: true, phase: "ready",
    events: {
      status: "ready", confirmed, pending: [], rejectedCount: 0, duplicateCount: 0, parseErrorCount: 0,
      outOfOrderCount: 0, resetCount: 0, lastCursor: { offset: 1 }, error: null,
      unknownConfirmed: [], unknownPending: [], unknownEventCount: 0, foreignRunCount: 0,
    },
  } as unknown as RunSnapshot;
}

function preview(path: string, text: string, extra: Partial<RunDataPreview>): RunDataPreview {
  const bytesRead = new TextEncoder().encode(text).length;
  return {
    path, kind: "preview", contentType: "text/plain; charset=utf-8", byteLength: extra.byteLength ?? bytesRead,
    bytesRead, limitBytes: 65_536, state: "text", text, truncated: false, ...extra,
  };
}

function roundBundle(index: number): EvaluationBundle {
  const id = `eval-${String(index + 1).padStart(4, "0")}`;
  const rev = `proposal-0001-r${String(index + 1)}`;
  return {
    id,
    request: ok({ evaluation_id: id, round_no: index + 1, cycle_id: "ecycle-scale", proposal: { revision_id: rev } }),
    plan: ok({ plan_id: "evalplan-scale", max_revisions: 120, template_version: "se.evaluation.report.v1" }),
    inputSnapshot: ok({ round_no: index + 1 }),
    decision: ok({ decision_id: `evaldec-${index + 1}`, outcome: "pass", next_action: { type: "accept" }, open_blocking_finding_ids: [] }),
    report: ok(`# 第 ${index + 1} 轮报告\n\n只读规模夹具。`),
    revisionRequest: ok({}),
    authorResponse: ok({}),
    reviews: {
      requirement: ok({ seat: "requirement", status: "complete", findings: [] }),
      feasibility: ok({ seat: "feasibility", status: "complete", findings: [] }),
      delivery: ok({ seat: "delivery", status: "complete", findings: [] }),
    },
    targetPath: null,
    target: null,
    humanDecisions: [],
  };
}

function evaluationLedger(count: number): EvaluationLedger {
  const evaluations = Array.from({ length: count }, (_, index) => roundBundle(index));
  return {
    state: ok({ status: "accepted", cycle_id: "ecycle-scale", current_evaluation_id: evaluations.at(-1)!.id, current_round: count }),
    manifest: ok({ evaluation: { template_version: "se.evaluation.report.v1" } }),
    evaluations,
    acceptances: [],
    notices: [],
  };
}

beforeEach(() => {
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { callback(0); return 1; });
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
  window.history.replaceState(null, "", "/");
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("#106 scale and bounded workbench surfaces", () => {
  it("keeps 3000 confirmed events to a 200-row DOM window and pages through older/newer windows", async () => {
    const events = Array.from({ length: 3000 }, (_, index) => timelineEvent(index + 1));
    const started = performance.now();
    const view = render(<TimelineView port={{} as RunDataPort} runId={RUN} snapshot={timelineSnapshot(events)} />);
    const rows = await screen.findAllByTestId("timeline-event");
    expect(TIMELINE_RENDER_LIMIT).toBe(200);
    expect(rows).toHaveLength(TIMELINE_RENDER_LIMIT);
    expect(rows[0]).toHaveAttribute("data-seq", "2801");
    expect(rows.at(-1)).toHaveAttribute("data-seq", "3000");
    const controls = screen.getByTestId("timeline-window-controls");
    const newer = within(controls).getByRole("button", { name: "显示更新 200 条" });
    const older = within(controls).getByRole("button", { name: "显示更早 200 条" });
    expect(newer).toBeDisabled();
    expect(older).toBeEnabled();
    fireEvent.click(older);
    expect(screen.getAllByTestId("timeline-event").map((row) => row.getAttribute("data-seq"))).toEqual(
      Array.from({ length: 200 }, (_, index) => String(2601 + index)),
    );
    expect(newer).toBeEnabled();
    fireEvent.click(newer);
    expect(screen.getAllByTestId("timeline-event")[0]).toHaveAttribute("data-seq", "2801");
    expect(older).toBeEnabled();
    expect(screen.getByText(/已载入 3000 条已确认事件 · 当前显示 200 条 \/ 已筛出 3000 条/)).toBeInTheDocument();
    // A much larger headroom than the observed CI cost: this asserts bounded rendering work, not a machine SLA.
    expect(performance.now() - started).toBeLessThan(10_000);
    view.unmount();
  });

  it("projects hundreds of task/ticket interventions without dropping any of the 300 tasks", () => {
    const tasks = Array.from({ length: 300 }, (_, index) => ({
      id: `T-${index + 1}`, status: "NEEDS_HUMAN", attempt: 1, retry_limit: 3, last_error: "needs human", attempts: [{ outcome: "FAIL_EVAL" }],
    }));
    const tickets = tasks.map((task, index) => ({ ticket_id: `TCK-${index + 1}`, task_id: task.id, status: "NEEDS_HUMAN" }));
    const snapshot = {
      runId: RUN, generation: 1, visible: true, phase: "ready", summary: { status: "ready", data: { sealed: false } },
      state: { status: "ready", raw: { status: "needs_human", tasks, tickets }, data: null, source: null, error: null },
      evaluation: { status: "idle", evaluationId: null, decision: null },
    } as unknown as RunSnapshot;
    const started = performance.now();
    const todos = projectTodos(snapshot);
    expect(todos.filter((todo) => todo.kind === "task")).toHaveLength(300);
    expect(todos.filter((todo) => todo.id.startsWith("task:"))).toHaveLength(300);
    expect(new Set(todos.map((todo) => todo.id)).size).toBe(todos.length);
    expect(performance.now() - started).toBeLessThan(3000);
  });

  it("shows only the bounded 64 KiB prefix of a much larger log and marks the preview truncated", async () => {
    const prefix = "A".repeat(65_536);
    const readFilePreview = vi.fn().mockResolvedValue(good(preview("artifacts/build.log", prefix, { bytesRead: 65_536, byteLength: 4_000_000, truncated: true })));
    const port = {
      listDirectory: vi.fn().mockResolvedValue(good({ path: "artifacts", entries: [{ name: "build.log", type: "file" }] })),
      readFilePreview,
    } as unknown as RunDataPort;
    window.history.replaceState(null, "", `/runs/${RUN}?tab=evidence&file=artifacts/build.log&dir=artifacts`);
    render(<FilesView port={port} runId={RUN} snapshot={{} as RunSnapshot} />);
    const pre = await screen.findByTestId("preview-text");
    expect(pre.textContent).toHaveLength(65_536);
    expect(screen.getByText("预览已截断")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("只显示文件开头 65,536 / 4,000,000 字节");
    expect(readFilePreview).toHaveBeenCalledTimes(1);
  });

  it("folds earlier evaluation rounds out of the DOM for 120 rounds and unfolds them on demand", () => {
    const ledger = evaluationLedger(120);
    render(<EvaluationScreen ledger={ledger} runId={RUN} />);
    const nav = screen.getByRole("navigation", { name: "评价轮次" });
    expect(EVALUATION_RECENT_ROUNDS).toBe(24);
    expect(within(nav).getAllByRole("link")).toHaveLength(24);
    expect(within(nav).getByText("eval-0120")).toBeInTheDocument();
    expect(within(nav).queryByText("eval-0001")).not.toBeInTheDocument();
    const details = nav.querySelector("details.ev-rounds__older") as HTMLDetailsElement;
    expect(details).not.toBeNull();
    const summary = within(details).getByText(/更早 96 轮评价已折叠/);
    expect(details.open).toBe(false);
    fireEvent.click(summary);
    if (!details.open) details.open = true;
    fireEvent(details, new Event("toggle"));
    expect(details.open).toBe(true);
    expect(within(nav).getAllByRole("link")).toHaveLength(120);
    expect(within(nav).getByText("eval-0001")).toBeInTheDocument();
    expect(within(nav).getAllByRole("link").map((link) => link.getAttribute("href"))[0]).toContain("evaluationId=eval-0001&round=1");
    fireEvent.click(summary);
    if (details.open) details.open = false;
    fireEvent(details, new Event("toggle"));
    expect(within(nav).getAllByRole("link")).toHaveLength(24);
    expect(within(nav).queryByText("eval-0001")).not.toBeInTheDocument();
  });
});
