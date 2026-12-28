import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RunDataPort, RunDataResult, RunEvent, RunEventPage, RunSnapshot } from "../core/run";
import { TimelineView } from "../modules/evidence/TimelineView";

const RUN = "20261222T120000000000Z-evidence1";
const event = (seq: number, name: string, data: Record<string, unknown> = {}): RunEvent => {
  const raw = { event: name, seq, ts: "2026-12-22T12:00:00Z", ...data };
  return { seq, raw, rawLine: JSON.stringify(raw) };
};
const rawEvent = (seq: number, name: string, data: Record<string, unknown> = {}): RunEvent => {
  const raw = { event: name, seq, ...data };
  return { seq, raw, rawLine: JSON.stringify(raw) };
};
function snap(confirmed: readonly RunEvent[] = [], extra: Partial<RunSnapshot["events"]> = {}, generation = 1): RunSnapshot {
  return {
    runId: RUN, generation, visible: true, phase: "ready",
    events: {
      status: "ready", confirmed, pending: [], rejectedCount: 0, duplicateCount: 0, parseErrorCount: 0,
      outOfOrderCount: 0, resetCount: 0, lastCursor: { offset: 100 }, error: null,
      unknownConfirmed: [], unknownPending: [], unknownEventCount: 0, foreignRunCount: 0, ...extra,
    },
  } as unknown as RunSnapshot;
}
function page(text: string, nextBefore: number | null = null, reset = false): RunEventPage {
  const start = nextBefore ?? 0;
  return {
    path: "events.jsonl", kind: "event-page", text, byteLength: start + text.length,
    startOffset: start, endOffset: start + text.length, nextBefore, reset,
  };
}
const ok = (data: RunEventPage): RunDataResult<RunEventPage> => ({ ok: true, data });
function port(readEventPage: ReturnType<typeof vi.fn>): RunDataPort {
  return { readEventPage } as unknown as RunDataPort;
}
function at(search: string): void {
  window.history.replaceState(null, "", `/runs/${RUN}${search}`);
}

beforeEach(() => {
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { callback(0); return 1; });
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("#99 confirmed-only evidence timeline", () => {
  it("attributes only fields published on an event schema, not lookalike keys", async () => {
    const review = event(1, "evaluation_review_completed", {
      evaluation_id: "eval-0001", round_no: 1, task_id: "T-1", ticket: "TCK-001",
    });
    at("?tab=evidence");
    const read = vi.fn().mockResolvedValue(ok(page(review.rawLine)));
    render(<TimelineView port={port(read)} runId={RUN} snapshot={snap([review])} />);
    expect(await screen.findByTestId("timeline-event")).toHaveAttribute("data-seq", "1");
    expect(screen.queryByText("task · T-1")).not.toBeInTheDocument();
    expect(screen.queryByText("ticket · TCK-001")).not.toBeInTheDocument();
    expect(screen.getByTitle("定位评价轮次")).toBeInTheDocument();
    expect(screen.queryByTitle("在运行工作流中定位任务")).not.toBeInTheDocument();
    expect(screen.queryByTitle("在运行工作流中定位票")).not.toBeInTheDocument();
    fireEvent.change(screen.getByTestId("filter-task"), { target: { value: "T-1" } });
    expect(screen.queryByTestId("timeline-event")).not.toBeInTheDocument();
  });

  it("aligns only authoritative confirmed rows and keeps explicit counts, unknown raw JSON, and a missing timestamp", async () => {
    const first = event(1, "task_created", { task_id: "T-1" });
    delete (first.raw as Record<string, unknown>).ts;
    const unknown = rawEvent(2, "future_event", { note: "<img src=x onerror=window.__evidenceXss=1>" });
    const read = vi.fn().mockResolvedValue(ok(page([
      first.rawLine, first.rawLine, unknown.rawLine,
      event(3, "task_created", { task_id: "hidden-pending" }).rawLine,
      event(4, "task_created", { task_id: "hidden-unconfirmed" }).rawLine,
      "{broken", "not json at all",
    ].join("\n"))));
    const snapshot = snap([first], {
      pending: [event(3, "task_created", { task_id: "hidden-pending" })],
      unknownConfirmed: [unknown], unknownPending: [rawEvent(5, "another_future")], unknownEventCount: 2,
      duplicateCount: 1, parseErrorCount: 2, foreignRunCount: 1, outOfOrderCount: 1, lastCursor: { offset: 500 },
    });
    render(<TimelineView port={port(read)} runId={RUN} snapshot={snapshot} />);
    const rows = await screen.findAllByTestId("timeline-event");
    expect(rows.map((row) => row.getAttribute("data-seq"))).toEqual(["1", "2"]);
    expect(rows[0]).toHaveTextContent("任务创建");
    expect(rows[0]).toHaveTextContent("—");
    expect(rows[1]).toHaveAttribute("data-unknown", "true");
    expect(rows[1]).toHaveTextContent("未识别事件类型");
    expect(rows[1]!.querySelector(".timeline-row__event")).toHaveTextContent("future_event");
    expect(rows[1]!.querySelector("pre")?.textContent).toContain("<img src=x");
    expect(document.querySelector(".timeline-list img, .timeline-list script")).toBeNull();
    expect((window as unknown as { __evidenceXss?: number }).__evidenceXss).toBeUndefined();
    expect(screen.getByTestId("timeline-counts")).toHaveTextContent("未确认2");
    expect(screen.getByTestId("timeline-counts")).toHaveTextContent("坏行2");
    expect(screen.getByTestId("timeline-counts")).toHaveTextContent("重复1");
    expect(screen.getByTestId("timeline-counts")).toHaveTextContent("未识别类型2");
    expect(screen.getByTestId("timeline-counts")).toHaveTextContent("其他运行1");
    expect(screen.getByTestId("timeline-counts")).toHaveTextContent("乱序到达1");
    expect(screen.getByTestId("timeline-confirmation-status")).toHaveTextContent("有 2 条未确认事件");
    expect(screen.queryByText("hidden-pending")).not.toBeInTheDocument();
    expect(screen.getByText(/已载入 2 条已确认事件 · 当前显示 2 条/)).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith(RUN, expect.objectContaining({ signal: expect.any(AbortSignal) }));
  });

  it("hydrates URL-owned filters, preserves unrelated params, and clearing restores the unfiltered timeline", async () => {
    const first = event(1, "task_created", { task_id: "T-1", phase: "build" });
    const second = event(2, "task_created", { task_id: "T-2", phase: "review" });
    at("?tab=evidence&keep=1&task=T-1&q=build");
    const read = vi.fn().mockResolvedValue(ok(page(first.rawLine + "\n" + second.rawLine)));
    render(<TimelineView port={port(read)} runId={RUN} snapshot={snap([first, second])} />);
    expect(await screen.findByTestId("filter-task")).toHaveValue("T-1");
    expect(screen.getByTestId("filter-keyword")).toHaveValue("build");
    expect(screen.getAllByTestId("timeline-event").map((row) => row.getAttribute("data-seq"))).toEqual(["1"]);
    fireEvent.change(screen.getByTestId("filter-task"), { target: { value: "" } });
    expect(new URLSearchParams(window.location.search).get("task")).toBeNull();
    expect(new URLSearchParams(window.location.search).get("keep")).toBe("1");
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("evidence");
    expect(screen.getAllByTestId("timeline-event")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "清空筛选" }));
    expect(screen.getAllByTestId("timeline-event")).toHaveLength(2);
    expect(new URLSearchParams(window.location.search).get("q")).toBeNull();
    expect(new URLSearchParams(window.location.search).get("keep")).toBe("1");
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("evidence");
  });

  it("loads older pages for a deep-linked focus and reports a missing focus only after reaching the start", async () => {
    const newest = event(3, "task_created", { task_id: "T-NEW" });
    const target = event(2, "task_created", { task_id: "T-OLD" });
    at("?tab=evidence&focusKind=task&focusId=T-OLD");
    const read = vi.fn()
      .mockResolvedValueOnce(ok(page(newest.rawLine, 100)))
      .mockResolvedValueOnce(ok(page(target.rawLine, 50)));
    render(<TimelineView port={port(read)} runId={RUN} snapshot={snap([target, newest])} />);
    const focused = await waitFor(() => {
      const row = document.querySelector<HTMLElement>('[data-seq="2"]');
      expect(row).toHaveAttribute("data-focused", "true");
      return row!;
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(read.mock.calls[1]?.[1]).toEqual(expect.objectContaining({ before: 100 }));
    expect(screen.getByTestId("timeline-focus-status")).toHaveTextContent("已定位：任务 T-OLD");
    expect(focused).toHaveClass("is-focused");
    expect(HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();
    cleanup();
    at("?tab=evidence&focusKind=task&focusId=T-NEVER");
    const readOne = vi.fn().mockResolvedValue(ok(page(newest.rawLine)));
    render(<TimelineView port={port(readOne)} runId={RUN} snapshot={snap([newest])} />);
    const status = await screen.findByTestId("timeline-focus-status");
    await waitFor(() => expect(status).toHaveTextContent("时间线内没有找到任务 T-NEVER"));
    expect(readOne).toHaveBeenCalledTimes(1);
  });

  it("keeps loaded rows on an older-page error and restores pagination on retry", async () => {
    const first = event(1, "task_created", { task_id: "T-OLDER" });
    const second = event(2, "ticket_selected", { ticket: "ticket-2" });
    const read = vi.fn()
      .mockResolvedValueOnce(ok(page(second.rawLine, 100)))
      .mockRejectedValueOnce(new Error("offline fixture"))
      .mockResolvedValueOnce(ok(page(first.rawLine, 50)));
    render(<TimelineView port={port(read)} runId={RUN} snapshot={snap([first, second])} />);
    await screen.findByText("票选定");
    expect(screen.queryByText(/工单|票据/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "向历史载入更早一页" }));
    expect(await screen.findByText(/读取更早事件失败：offline fixture。已保留当前时间线/)).toBeInTheDocument();
    expect(screen.getAllByTestId("timeline-event").map((row) => row.getAttribute("data-seq"))).toEqual(["2"]);
    fireEvent.click(screen.getByRole("button", { name: "重试更早一页" }));
    await waitFor(() => expect(screen.getAllByTestId("timeline-event").map((row) => row.getAttribute("data-seq"))).toEqual(["1", "2"]));
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("does not steal a reader's scroll position when new events arrive and returns to latest on demand", async () => {
    const first = event(1, "task_created", { task_id: "T-1" });
    const second = event(2, "task_created", { task_id: "T-2" });
    const read = vi.fn()
      .mockResolvedValueOnce(ok(page(first.rawLine, 100)))
      .mockResolvedValueOnce(ok(page(second.rawLine, 100)));
    const view = render(<TimelineView port={port(read)} runId={RUN} snapshot={snap([first])} />);
    await screen.findAllByTestId("timeline-event");
    const scroller = screen.getByTestId("timeline-scroller");
    Object.defineProperty(scroller, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(scroller, "clientHeight", { configurable: true, value: 200 });
    scroller.scrollTop = 10;
    fireEvent.scroll(scroller);
    view.rerender(<TimelineView port={port(read)} runId={RUN} snapshot={snap([first, second], {}, 2)} />);
    const fresh = await screen.findByRole("button", { name: "↓ 1 条新事件，回到最新" });
    expect(read).toHaveBeenCalledTimes(2);
    expect(scroller.scrollTop).toBe(10);
    fireEvent.click(fresh);
    expect(scroller.scrollTop).toBe(1000);
    expect(screen.queryByRole("button", { name: /条新事件/ })).not.toBeInTheDocument();
  });
});
