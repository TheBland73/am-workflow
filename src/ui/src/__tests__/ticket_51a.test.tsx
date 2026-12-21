import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  createRunDir, renderApp, startServer, writeJson, writeText,
  type RunDir, type StartedServer,
} from "../test-utils/harness";

type Disposer = () => void | Promise<void>;
let disposers: Disposer[] = [];

function track<T extends Disposer>(dispose: T): T {
  disposers.push(dispose);
  return dispose;
}

function setupRun(prefix: string): RunDir {
  const run = createRunDir(prefix);
  track(run.cleanup);
  return run;
}

async function startTrackedServer(run: RunDir): Promise<StartedServer> {
  const server = await startServer(run.runsDir, run.runId);
  track(() => server.close());
  return server;
}

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  const pending = disposers;
  disposers = [];
  for (const dispose of pending.reverse()) {
    try { await dispose(); } catch { /* 清理尽力而为，不掩盖测试断言。 */ }
  }
});

const POLL = 20;
const WAIT = 2000;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const utf8Len = (text: string) => new TextEncoder().encode(text).length;

function minimalGraph(tasks: Array<{ id: string; phase?: string }> = []) {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks };
}

function baseState(runId: string, overrides: Record<string, unknown> = {}) {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [], ...overrides };
}

function ev(runId: string, seq: number, event: string, extra: Record<string, unknown> = {}) {
  return { seq, ts: "2026-12-19T10:00:00Z", run_id: runId, event, ...extra };
}

function eventText(items: Array<Record<string, unknown> | string>): string {
  return items.map((item) => (typeof item === "string" ? item : JSON.stringify(item))).join("\n") + "\n";
}

function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function waitAttr(id: string, attr: string, expected: string, timeout = WAIT) {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.getAttribute(attr)).toBe(expected);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitText(id: string, text: string, timeout = WAIT) {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.textContent ?? "").toContain(text);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitCounter(id: string, expected: string, timeout = WAIT) {
  return waitAttr(id, "data-count", expected, timeout);
}

async function waitUnconfirmedSettled(): Promise<void> {
  await waitFor(() => {
    const el = screen.queryByTestId("events-unconfirmed");
    expect(el === null || el.getAttribute("data-count") === "0").toBe(true);
  }, { timeout: WAIT });
}

function ticketLogsState(runId: string, ticketIds: string[]) {
  const tasks = ticketIds.map((_, i) => ({
    id: `T${i + 1}.1`, status: "DONE", attempt: 1,
    attempts: [{ attempt_no: 1, ticket_ids: [ticketIds[i]] }],
  }));
  const tickets = ticketIds.map((id, i) => ({
    id, task_id: `T${i + 1}.1`, attempt_no: 1, status: "DONE",
  }));
  return {
    graph: minimalGraph(ticketIds.map((_, i) => ({ id: `T${i + 1}.1`, phase: "coding" }))),
    state: baseState(runId, { seq: 1, tasks, tickets }),
  };
}

async function selectTicket(ticketId: string): Promise<void> {
  const ticket = await waitAttr(`ticket-${ticketId}`, "data-status", "DONE");
  fireEvent.click(ticket);
  await waitAttr(`ticket-${ticketId}`, "data-selected", "true");
}

describe("event timeline (spec-ui §2.2, §4.2)", () => {
  it("renders confirmed events by seq then file order, keeps same-seq events, dash ts and offset", async () => {
    const run = setupRun("se-ui-51a-tl-order-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 3 }));
    const line1 = JSON.stringify(ev(run.runId, 3, "run_started", { ts: "2026-12-19T10:00:03Z" }));
    const line2 = JSON.stringify(ev(run.runId, 1, "template_frozen", { ts: "2026-12-19T10:00:01Z" }));
    const line3 = JSON.stringify(ev(run.runId, 2, "task_created", { ts: "2026-12-19T10:00:02Z", marker: "first" }));
    const line4 = JSON.stringify({ seq: 2, run_id: run.runId, event: "ticket_selected", marker: "second" });
    const line5 = line3; // 完整重复记录：只计数不重复渲染
    const line6 = JSON.stringify(ev(run.runId, 4, "ticket_dispatched", { ticket: "T2.1-a1-N_code" }));
    const raw = [line1, line2, line3, line4, line5, line6].join("\n") + "\n";
    writeText(path.join(run.runDir, "events.jsonl"), raw);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitFor(() => expect(screen.getAllByTestId(/^event-\d+$/)).toHaveLength(4), { timeout: WAIT });

    const items = screen.getAllByTestId(/^event-\d+$/);
    expect(items.map((el) => el.tagName.toLowerCase())).toEqual(["li", "li", "li", "li"]);
    expect(items.map((el) => [el.getAttribute("data-seq"), el.getAttribute("data-event")])).toEqual([
      ["1", "template_frozen"], ["2", "task_created"], ["2", "ticket_selected"], ["3", "run_started"],
    ]);
    const seq2 = screen.getAllByTestId("event-2");
    expect(seq2).toHaveLength(2);
    expect(seq2[0].textContent ?? "").toContain("2026-12-19T10:00:02Z");
    expect(seq2[1].textContent ?? "").toContain("—");
    expect(seq2[1].textContent ?? "").not.toContain("undefined");
    expect(items[0].textContent ?? "").toContain("2026-12-19T10:00:01Z");

    expect(screen.queryByTestId("event-4")).toBeNull();
    const unconfirmed = await waitCounter("events-unconfirmed", "1");
    expect(unconfirmed.textContent ?? "").toContain("未确认");
    expect(unconfirmed.textContent ?? "").toContain("1");
    await waitCounter("events-duplicate", "1");
    await waitAttr("events-offset", "data-offset", String(utf8Len(raw)));
    expect(screen.queryByTestId("events-waiting")).toBeNull();
    expect(screen.queryByTestId("timeline-empty")).toBeNull();
  });

  it("counts bad lines, unknown events, run mismatches and exact duplicates out of the timeline", async () => {
    const run = setupRun("se-ui-51a-tl-counters-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 2 }));
    const duplicateLine = JSON.stringify(ev(run.runId, 1, "run_started", { marker: "keep" }));
    const rawItems: string[] = [
      "{not valid json",
      JSON.stringify({ event: "run_started", run_id: run.runId }),
      JSON.stringify({ seq: 1, run_id: run.runId }),
      JSON.stringify(ev("another-run", 1, "run_started")),
      JSON.stringify(ev(run.runId, 1, "totally_unknown_event")),
      duplicateLine,
      duplicateLine,
      JSON.stringify(ev(run.runId, 2, "task_created", {
        task_id: "T1.1", phase: "planning", kind: "doc", deps: [], playbook: "p",
      })),
    ];
    const raw = `${rawItems.join("\n")}\n`;
    writeText(path.join(run.runDir, "events.jsonl"), raw);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitFor(() => expect(screen.getAllByTestId(/^event-\d+$/)).toHaveLength(2), { timeout: WAIT });
    const rendered = screen.getAllByTestId(/^event-\d+$/);
    expect(rendered.map((el) => [el.getAttribute("data-seq"), el.getAttribute("data-event")])).toEqual([
      ["1", "run_started"], ["2", "task_created"],
    ]);
    await waitCounter("events-bad", "3");
    await waitCounter("events-unknown", "1");
    await waitCounter("events-run-mismatch", "1");
    await waitCounter("events-duplicate", "1");
    await waitAttr("events-offset", "data-offset", String(utf8Len(raw)));
    const timelineText = screen.getByTestId("timeline").textContent ?? "";
    expect(timelineText).not.toContain("totally_unknown_event");
    expect(timelineText).not.toContain("another-run");
  });

  it("shows unconfirmed count for seq > state.seq and promotes events after state catches up", async () => {
    const run = setupRun("se-ui-51a-tl-unconfirmed-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
    writeText(path.join(run.runDir, "events.jsonl"), eventText([
      ev(run.runId, 1, "run_started"), ev(run.runId, 2, "task_created", { task_id: "T1.1" }),
    ]));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("event-1");
    const unconfirmed = await waitCounter("events-unconfirmed", "1");
    expect(unconfirmed.textContent ?? "").toContain("未确认");
    expect(unconfirmed.textContent ?? "").toContain("1");
    expect(screen.queryByTestId("event-2")).toBeNull();

    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 2 }));
    await findTestId("event-2");
    await waitUnconfirmedSettled();
    expect(screen.getAllByTestId(/^event-\d+$/).map((el) => el.getAttribute("data-seq"))).toEqual(["1", "2"]);
  });

  it("folds conflicting ticket_finished events without rendering them in the main list", async () => {
    const run = setupRun("se-ui-51a-tl-folded-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph([
      { id: "T2.1", phase: "coding" }, { id: "T2.2", phase: "coding" },
    ]));
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, {
      seq: 1,
      tasks: [
        { id: "T2.1", status: "RUNNING", attempt: 1, attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }] },
        { id: "T2.2", status: "DONE", attempt: 1, attempts: [{ attempt_no: 1, ticket_ids: ["T2.2-a1-N_code"] }] },
      ],
      tickets: [
        { id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "RUNNING" },
        { id: "T2.2-a1-N_code", task_id: "T2.2", attempt_no: 1, status: "DONE" },
      ],
    }));
    writeText(path.join(run.runDir, "events.jsonl"), eventText([
      ev(run.runId, 1, "run_started"),
      ev(run.runId, 1, "ticket_finished", {
        task_id: "T2.1", ticket: "T2.1-a1-N_code", node: "N_code", status: "DONE", attempt: 1,
      }),
      ev(run.runId, 1, "ticket_finished", {
        task_id: "T2.2", ticket: "T2.2-a1-N_code", node: "N_code", status: "DONE", attempt: 1,
      }),
    ]));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "RUNNING");
    await waitAttr("task-T2.1", "data-status", "RUNNING");
    await waitAttr("ticket-T2.2-a1-N_code", "data-status", "DONE");

    const folded = await findTestId("events-folded");
    const foldedEvent = await within(folded).findByTestId("folded-event-1", {}, { timeout: WAIT });
    expect(foldedEvent.getAttribute("data-event")).toBe("ticket_finished");
    expect(within(folded).getAllByTestId("folded-event-1")).toHaveLength(1);

    const mainEvents = screen.getAllByTestId("event-1");
    expect(mainEvents).toHaveLength(2);
    expect(mainEvents.map((el) => el.getAttribute("data-event"))).toEqual(["run_started", "ticket_finished"]);
    expect(screen.queryByTestId("event-2")).toBeNull();
  });

  it("shows events-waiting when state.seq is ahead of the accepted events", async () => {
    const run = setupRun("se-ui-51a-tl-waiting-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph([{ id: "T2.1", phase: "coding" }]));
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, {
      seq: 5,
      tasks: [{ id: "T2.1", status: "DONE", attempt: 1, attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }] }],
      tickets: [{ id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "DONE" }],
    }));
    writeText(path.join(run.runDir, "events.jsonl"), eventText([
      ev(run.runId, 1, "run_started"),
      ev(run.runId, 2, "ticket_finished", {
        task_id: "T2.1", ticket: "T2.1-a1-N_code", node: "N_code", status: "DONE", attempt: 1,
      }),
    ]));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("task-T2.1", "data-status", "DONE");
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "DONE");
    await waitText("events-waiting", "等待事件");
    await findTestId("event-2");
    await waitUnconfirmedSettled();
    expect(screen.queryByTestId("timeline-empty")).toBeNull();
  });

  it("shows timeline-empty with no events", async () => {
    const run = setupRun("se-ui-51a-tl-empty-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitText("timeline-empty", "no events");
    expect(screen.queryAllByTestId(/^event-\d+$/)).toHaveLength(0);
    await waitAttr("events-offset", "data-offset", "0");
  });

  it("disables the timeline with state unavailable when state.json is missing", async () => {
    const run = setupRun("se-ui-51a-tl-nostate-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeText(path.join(run.runDir, "events.jsonl"), eventText([ev(run.runId, 1, "run_started")]));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitText("timeline-disabled", "state unavailable");
    expect(screen.queryAllByTestId(/^event-\d+$/)).toHaveLength(0);
  });

  it("disables the timeline with seq unavailable when state.seq is missing", async () => {
    const run = setupRun("se-ui-51a-tl-noseq-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), {
      run_id: run.runId, status: "running", tasks: [], tickets: [],
    });
    writeText(path.join(run.runDir, "events.jsonl"), eventText([ev(run.runId, 1, "run_started")]));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "running");
    await waitText("timeline-disabled", "seq unavailable");
    expect(screen.queryAllByTestId(/^event-\d+$/)).toHaveLength(0);
  });
});

describe("selected ticket logs (spec-ui §2.2, §3.1)", () => {
  it("renders parsed result.json, raw .log/.txt files and ignores other files for the selected ticket", async () => {
    const run = setupRun("se-ui-51a-logs-basic-");
    const ticketId = "T1.1-a1-N_code";
    const { graph, state } = ticketLogsState(run.runId, [ticketId]);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);
    const logDir = path.join(run.runDir, "logs", ticketId);
    writeJson(path.join(logDir, "result.json"), {
      status: "DONE", exit_code: 0, duration_ms: 12345, summary: "all green checks",
    });
    writeText(path.join(logDir, "worker.log"), "ALPHA-LOG-1\nBETA-LOG-2");
    writeText(path.join(logDir, "trace.txt"), "TXT-TRACE-LINE-42");
    writeText(path.join(logDir, "notes.md"), "IGNORED-MARKDOWN-CONTENT");
    writeText(path.join(logDir, "data.bin"), "IGNORED-BINARY-CONTENT");
    writeText(path.join(run.runDir, "logs", "root.log"), "IGNORED-ROOT-CONTENT");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await selectTicket(ticketId);

    const logs = await findTestId("ticket-logs");
    const resultJson = await findTestId("result-json");
    expect(resultJson.textContent ?? "").toContain("all green checks");
    expect(resultJson.textContent ?? "").toContain("DONE");
    expect(resultJson.textContent ?? "").toContain("12345");
    const workerLog = await findTestId("log-file-worker.log");
    expect((workerLog.textContent ?? "").replace(/\r\n/g, "\n")).toContain("ALPHA-LOG-1\nBETA-LOG-2");
    const traceTxt = await findTestId("log-file-trace.txt");
    expect(traceTxt.textContent ?? "").toContain("TXT-TRACE-LINE-42");

    expect(screen.queryByTestId("logs-unparsed")).toBeNull();
    expect(screen.queryByTestId("log-file-notes.md")).toBeNull();
    expect(screen.queryByTestId("log-file-data.bin")).toBeNull();
    expect(screen.queryByTestId("log-file-root.log")).toBeNull();
    const allText = logs.textContent ?? "";
    expect(allText).not.toContain("IGNORED-MARKDOWN-CONTENT");
    expect(allText).not.toContain("IGNORED-BINARY-CONTENT");
    expect(allText).not.toContain("IGNORED-ROOT-CONTENT");
  });

  it("shows log files without result-json when result.json is missing", async () => {
    const run = setupRun("se-ui-51a-logs-no-result-");
    const ticketId = "T1.1-a1-N_code";
    const { graph, state } = ticketLogsState(run.runId, [ticketId]);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);
    writeText(path.join(run.runDir, "logs", ticketId, "app.log"), "MISSING-RESULT-LOG-LINE");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await selectTicket(ticketId);

    await findTestId("ticket-logs");
    const logFile = await findTestId("log-file-app.log");
    expect(logFile.textContent ?? "").toContain("MISSING-RESULT-LOG-LINE");
    expect(screen.queryByTestId("result-json")).toBeNull();
    expect(screen.queryByTestId("logs-unparsed")).toBeNull();
  });

  it("renders invalid result.json verbatim with logs-unparsed", async () => {
    const run = setupRun("se-ui-51a-logs-invalid-result-");
    const ticketId = "T1.1-a1-N_code";
    const { graph, state } = ticketLogsState(run.runId, [ticketId]);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);
    const logDir = path.join(run.runDir, "logs", ticketId);
    writeText(path.join(logDir, "result.json"), "{ broken result json");
    writeText(path.join(logDir, "run.log"), "RUN-LOG-LINE");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await selectTicket(ticketId);

    const logs = await findTestId("ticket-logs");
    const unparsed = await findTestId("logs-unparsed");
    expect(unparsed.textContent ?? "").toContain("unparsed");
    expect(logs.textContent ?? "").toContain("{ broken result json");
    const logFile = await findTestId("log-file-run.log");
    expect(logFile.textContent ?? "").toContain("RUN-LOG-LINE");
  });

  it("hides ticket-logs without selection, on task selection, and for missing/empty/no-usable dirs; switching hides old logs", async () => {
    const run = setupRun("se-ui-51a-logs-visibility-");
    const loggedTicket = "T1.1-a1-N_code";
    const noDirTicket = "T2.1-a1-N_code";
    const emptyDirTicket = "T3.1-a1-N_code";
    const ignoredOnlyTicket = "T4.1-a1-N_code";
    const { graph, state } = ticketLogsState(run.runId, [
      loggedTicket, noDirTicket, emptyDirTicket, ignoredOnlyTicket,
    ]);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);
    writeText(path.join(run.runDir, "logs", loggedTicket, "ok.log"), "T1-LOG-CONTENT");
    fs.mkdirSync(path.join(run.runDir, "logs", emptyDirTicket), { recursive: true });
    writeText(path.join(run.runDir, "logs", ignoredOnlyTicket, "README.md"), "IGNORED-ONLY-CONTENT");
    writeText(path.join(run.runDir, "logs", "root.log"), "ROOT-DECOY-CONTENT");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr(`ticket-${loggedTicket}`, "data-status", "DONE");

    // 未选中任何票：不渲染日志面板。
    await sleep(80);
    expect(screen.queryByTestId("ticket-logs")).toBeNull();

    // 选中任务项（非票）：不渲染日志面板。
    fireEvent.click(screen.getByTestId("task-T1.1"));
    await waitAttr("task-T1.1", "data-selected", "true");
    await sleep(80);
    expect(screen.queryByTestId("ticket-logs")).toBeNull();

    // 选中带日志的票：出现日志与文件。
    await selectTicket(loggedTicket);
    await findTestId("ticket-logs");
    const okLog = await findTestId("log-file-ok.log");
    expect(okLog.textContent ?? "").toContain("T1-LOG-CONTENT");
    expect(screen.queryByTestId("log-file-root.log")).toBeNull();

    // 切到无日志目录的票：旧日志隐藏，面板不渲染。
    await selectTicket(noDirTicket);
    await waitFor(() => {
      expect(screen.queryByTestId("ticket-logs")).toBeNull();
      expect(screen.queryByTestId("log-file-ok.log")).toBeNull();
    }, { timeout: WAIT });

    // 切到空目录 / 只有被忽略文件的目录：无可展示日志，不渲染。
    await selectTicket(emptyDirTicket);
    await sleep(120);
    expect(screen.queryByTestId("ticket-logs")).toBeNull();
    await selectTicket(ignoredOnlyTicket);
    await sleep(120);
    expect(screen.queryByTestId("ticket-logs")).toBeNull();
    expect(screen.queryByTestId("log-file-README.md")).toBeNull();

    // 切回有日志的票：旧日志重新出现且不含其他目录内容。
    await selectTicket(loggedTicket);
    await findTestId("ticket-logs");
    const again = await findTestId("log-file-ok.log");
    expect(again.textContent ?? "").toContain("T1-LOG-CONTENT");
    const text = screen.getByTestId("ticket-logs").textContent ?? "";
    expect(text).not.toContain("IGNORED-ONLY-CONTENT");
    expect(text).not.toContain("ROOT-DECOY-CONTENT");
  });
});
