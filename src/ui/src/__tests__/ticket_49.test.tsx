import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import { App } from "../app";
import {
  createRunDir,
  renderApp,
  startServer,
  writeJson,
  writeText,
  type RunDir,
  type StartedServer,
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
    try {
      await dispose();
    } catch {
      // 清理尽力而为，不掩盖测试断言。
    }
  }
});

const WAIT = 1500;
const POLL = 25;

async function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function waitAttr(
  id: string,
  attr: string,
  expected: string,
  timeout = WAIT,
  index = 0,
): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(
    () => {
      const all = screen.getAllByTestId(id);
      matched = all[index];
      expect(matched, `element ${id}[${index}]`).toBeTruthy();
      expect(matched.getAttribute(attr)).toBe(expected);
    },
    { timeout },
  );
  return matched as HTMLElement;
}

async function waitText(id: string, text: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(
    () => {
      const all = screen.getAllByTestId(id);
      matched = all[0];
      expect(matched.textContent ?? "").toContain(text);
    },
    { timeout },
  );
  return matched as HTMLElement;
}

async function waitCounter(id: string, expected: string, timeout = WAIT): Promise<HTMLElement> {
  return waitAttr(id, "data-count", expected, timeout);
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function utf8Len(text: string): number {
  return new TextEncoder().encode(text).length;
}

function minimalGraph(tasks: Array<{ id: string; phase?: string }> = []) {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks };
}

function baseState(runId: string, overrides: Record<string, unknown> = {}) {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [], ...overrides };
}

function ev(
  runId: string,
  seq: number,
  event: string,
  extra: Record<string, unknown> = {},
): Record<string, unknown> {
  return { seq, ts: "2026-12-19T10:00:00Z", run_id: runId, event, ...extra };
}

function eventText(items: Array<Record<string, unknown> | string>): string {
  return items.map((item) => (typeof item === "string" ? item : JSON.stringify(item))).join("\n") + "\n";
}

function urlOf(input: unknown): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  const maybe = input as { url?: unknown } | null;
  return typeof maybe?.url === "string" ? maybe.url : String(input);
}

function fakeJsonResponse(status: number, body: unknown): Response {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: "",
    headers: { get: () => null },
    text: async () => text,
    json: async () => JSON.parse(text),
  } as unknown as Response;
}

const THE_28_EVENTS = [
  "run_started",
  "template_frozen",
  "task_created",
  "ticket_selected",
  "ticket_dispatched",
  "ticket_finished",
  "outcome_derived",
  "retry_scheduled",
  "quarantine_created",
  "adjudication_received",
  "human_accept",
  "merge_completed",
  "changelog_appended",
  "task_graph_sealed",
  "run_status_changed",
  "config_error",
  "startup_reconciled",
  "run_completed",
  "run_failed",
  "doc_status_changed",
  "goal_snapshot_frozen",
  "evaluation_round_started",
  "evaluation_review_completed",
  "evaluation_decision_recorded",
  "evaluation_author_revised",
  "evaluation_acceptance_recorded",
  "evaluation_human_decision_recorded",
  "evaluation_terminated",
] as const;

function treeFixture(runId: string) {
  const graph = {
    workflow: {
      nodes: [{ id: "N_code", type: "execute", label: "Code" }],
      edges: [],
      playbooks: {},
    },
    tasks: [
      { id: "T1.1", phase: "planning" },
      { id: "T2.1", phase: "coding" },
      { id: "T2.2", phase: "coding" },
      { id: "T3.1", phase: "testing" },
    ],
  };
  const state = {
    run_id: runId,
    seq: 6,
    status: "running",
    tasks: [
      {
        id: "T1.1",
        status: "DONE",
        attempt: 1,
        attempts: [{ attempt_no: 1, ticket_ids: ["T1.1-a1-N_doc"], outcome: "PASS" }],
      },
      {
        id: "T2.1",
        phase: "wrong-state-phase",
        status: "RUNNING",
        attempt: 2,
        attempts: [
          { attempt_no: 2, ticket_ids: ["T2.1-a2-N_code"] },
          { attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"], outcome: "FAIL_REVIEW" },
        ],
      },
      { id: "T2.2", status: "TODO", attempt: 0, attempts: [] },
      {
        id: "T3.1",
        status: "NEEDS_HUMAN",
        attempt: 3,
        attempts: [
          { attempt_no: 1, ticket_ids: ["T3.1-a1-N_test"] },
          { attempt_no: 2, ticket_ids: ["T3.1-a2-N_test"] },
          { attempt_no: 3, ticket_ids: ["T3.1-a3-N_test"] },
        ],
      },
    ],
    tickets: [
      { id: "T1.1-a1-N_doc", task_id: "T1.1", attempt_no: 1, status: "DONE" },
      { id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "FAILED" },
      { id: "T2.1-a2-N_code", task_id: "T2.1", attempt_no: 2, status: "RUNNING" },
      { id: "T3.1-a1-N_test", task_id: "T3.1", attempt_no: 1, status: "FAILED" },
      { id: "T3.1-a2-N_test", task_id: "T3.1", attempt_no: 2, status: "FAILED" },
      { id: "T3.1-a3-N_test", task_id: "T3.1", attempt_no: 3, status: "NEEDS_HUMAN" },
    ],
  };
  return { graph, state };
}

describe("polling, directories and default interval", () => {
  it("defaults pollIntervalMs to 1000ms when the prop is omitted", async () => {
    const calls: string[] = [];
    const stateBody = JSON.stringify(baseState("run-default-poll"));
    const graphBody = JSON.stringify(minimalGraph());
    const mock = vi.fn((input: unknown, init?: RequestInit) => {
      const url = urlOf(input);
      calls.push(url);
      const ok =
        url.includes("/data/state.json") ||
        url.includes("/data/graph.json") ||
        url.includes("/data/events.jsonl") ||
        url.includes("/data/control/rejected") ||
        url.includes("/data/quarantine");
      if (!ok) return Promise.resolve(fakeJsonResponse(404, { error: { code: "NOT_FOUND", message: "missing" } }));
      if (url.includes("/data/state.json")) return Promise.resolve(fakeJsonResponse(200, stateBody));
      if (url.includes("/data/graph.json")) return Promise.resolve(fakeJsonResponse(200, graphBody));
      if (url.includes("/data/events.jsonl")) return Promise.resolve(fakeJsonResponse(200, ""));
      return Promise.resolve(fakeJsonResponse(200, { entries: [] }));
    });
    vi.stubGlobal("fetch", mock);

    const { unmount } = render(<App apiBase="http://poll.invalid" />);
    await waitAttr("run-banner", "data-status", "running");
    await sleep(600);
    expect(calls.filter((u) => u.includes("/data/state.json"))).toHaveLength(1);
    await waitFor(
      () => expect(calls.filter((u) => u.includes("/data/state.json")).length).toBeGreaterThanOrEqual(2),
      { timeout: 2000 },
    );
    unmount();
  });

  it("polls state before events each round and refreshes rejected/quarantine directories", async () => {
    const run = setupRun("se-ui-49-poll-order-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
    writeText(path.join(run.runDir, "events.jsonl"), eventText([ev(run.runId, 1, "run_started")]));

    const calls: string[] = [];
    const realFetch = globalThis.fetch.bind(globalThis);
    vi.stubGlobal(
      "fetch",
      vi.fn((input: unknown, init?: RequestInit) => {
        calls.push(urlOf(input));
        return realFetch(input as RequestInfo, init);
      }),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: 30 });
    await findTestId("event-1");

    await waitFor(
      () => {
        expect(calls.filter((u) => u.includes("/data/state.json")).length).toBeGreaterThanOrEqual(3);
        expect(calls.filter((u) => u.includes("/data/events.jsonl")).length).toBeGreaterThanOrEqual(3);
        expect(calls.filter((u) => u.includes("/data/control/rejected")).length).toBeGreaterThanOrEqual(3);
        expect(calls.filter((u) => u.includes("/data/quarantine")).length).toBeGreaterThanOrEqual(3);
      },
      { timeout: WAIT },
    );

    const stateIdx = calls
      .map((url, index) => (url.includes("/data/state.json") ? index : -1))
      .filter((index) => index >= 0);
    const eventIdx = calls
      .map((url, index) => (url.includes("/data/events.jsonl") ? index : -1))
      .filter((index) => index >= 0);
    expect(stateIdx.length).toBeGreaterThanOrEqual(eventIdx.length);
    for (let i = 0; i < eventIdx.length; i += 1) {
      expect(stateIdx[i], `state request #${i} must precede events request #${i}`).toBeLessThan(eventIdx[i]);
    }
  });

  it("consumes events by byte offset and resets when the file shrinks", async () => {
    const run = setupRun("se-ui-49-offset-");
    const eventsPath = path.join(run.runDir, "events.jsonl");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
    const firstText = eventText([ev(run.runId, 1, "run_started")]);
    writeText(eventsPath, firstText);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("event-1");
    await waitAttr("events-offset", "data-offset", String(utf8Len(firstText)));

    const secondLine = `${JSON.stringify(ev(run.runId, 2, "template_frozen"))}\n`;
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 2 }));
    fs.appendFileSync(eventsPath, secondLine, "utf8");
    await findTestId("event-2");
    const grown = firstText + secondLine;
    await waitAttr("events-offset", "data-offset", String(utf8Len(grown)));

    const thirdText = eventText([
      ev(run.runId, 3, "task_created", { task_id: "T1.1", phase: "planning", kind: "doc", deps: [], playbook: "p" }),
    ]);
    const shrunk = utf8Len(thirdText);
    expect(shrunk).toBeLessThan(utf8Len(grown));
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 3 }));
    writeText(eventsPath, thirdText);
    await findTestId("event-3");
    await waitAttr("events-offset", "data-offset", String(shrunk));
  });
});

describe("events parsing, counters and ordering", () => {
  it("accepts all 28 event names and shows a dash when ts is missing", async () => {
    const run = setupRun("se-ui-49-events-28-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 28 }));
    const items = THE_28_EVENTS.map((event, index) => {
      const seq = index + 1;
      const item: Record<string, unknown> = { seq, run_id: run.runId, event };
      if (seq !== THE_28_EVENTS.length) item.ts = "2026-12-19T10:00:00Z";
      return item;
    });
    writeText(path.join(run.runDir, "events.jsonl"), eventText(items));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitFor(
      () => expect(screen.getAllByTestId(/^event-\d+$/)).toHaveLength(THE_28_EVENTS.length),
      { timeout: WAIT },
    );
    const rendered = screen.getAllByTestId(/^event-\d+$/);
    rendered.forEach((element, index) => {
      expect(element.getAttribute("data-seq")).toBe(String(index + 1));
      expect(element.getAttribute("data-event")).toBe(THE_28_EVENTS[index]);
    });
    expect(rendered[THE_28_EVENTS.length - 1].textContent ?? "").toContain("—");
  });

  it("counts bad lines, unknown events, run mismatches and exact duplicates; keeps same-seq different events", async () => {
    const run = setupRun("se-ui-49-events-counters-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 2 }));
    const duplicateLine = JSON.stringify(ev(run.runId, 2, "task_created"));
    const raw = [
      "{not valid json",
      JSON.stringify({ event: "run_started", run_id: run.runId }),
      JSON.stringify({ seq: 1, run_id: run.runId }),
      JSON.stringify(ev("another-run", 1, "run_started")),
      JSON.stringify(ev(run.runId, 1, "totally_unknown_event")),
      JSON.stringify(ev(run.runId, 2, "run_started", { marker: "a" })),
      JSON.stringify(ev(run.runId, 1, "template_frozen")),
      duplicateLine,
      duplicateLine,
    ];
    writeText(path.join(run.runDir, "events.jsonl"), `${raw.join("\n")}\n`);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitFor(
      () => {
        const seq2 = screen.getAllByTestId("event-2");
        expect(seq2).toHaveLength(2);
        expect(seq2.map((el) => el.getAttribute("data-event"))).toEqual(["run_started", "task_created"]);
      },
      { timeout: WAIT },
    );
    const rendered = screen.getAllByTestId(/^event-\d+$/);
    expect(rendered.map((el) => el.getAttribute("data-seq"))).toEqual(["1", "2", "2"]);
    expect(rendered.map((el) => el.getAttribute("data-event"))).toEqual([
      "template_frozen",
      "run_started",
      "task_created",
    ]);

    await waitCounter("events-bad", "3");
    await waitCounter("events-unknown", "1");
    await waitCounter("events-run-mismatch", "1");
    await waitCounter("events-duplicate", "1");
  });
});

describe("torn-read alignment (§4.2)", () => {
  it("shows unconfirmed events for event.seq > state.seq and promotes them when state catches up", async () => {
    const run = setupRun("se-ui-49-unconfirmed-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
    writeText(
      path.join(run.runDir, "events.jsonl"),
      eventText([ev(run.runId, 1, "run_started"), ev(run.runId, 2, "task_created")]),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("event-1");
    const unconfirmed = await waitCounter("events-unconfirmed", "1");
    expect(unconfirmed.textContent ?? "").toContain("未确认");
    expect(unconfirmed.textContent ?? "").toContain("1");
    expect(screen.queryByTestId("event-2")).toBeNull();

    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 2, status: "running" }));
    await findTestId("event-2");
    await waitFor(
      () => {
        const panel = screen.queryByTestId("events-unconfirmed");
        expect(panel === null || panel.getAttribute("data-count") === "0").toBe(true);
      },
      { timeout: WAIT },
    );
    const rendered = screen.getAllByTestId(/^event-\d+$/);
    expect(rendered.map((el) => el.getAttribute("data-seq"))).toEqual(["1", "2"]);
  });

  it("disables the timeline with seq unavailable when state.seq is missing", async () => {
    const run = setupRun("se-ui-49-no-seq-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), {
      run_id: run.runId,
      status: "running",
      tasks: [],
      tickets: [],
    });

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "running");
    await waitText("timeline-disabled", "seq unavailable");
  });

  it("folds conflicting ticket events while keeping ticket status from state", async () => {
    const run = setupRun("se-ui-49-conflict-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph([{ id: "T2.1", phase: "coding" }]));
    writeJson(
      path.join(run.runDir, "state.json"),
      baseState(run.runId, {
        seq: 1,
        tasks: [
          {
            id: "T2.1",
            status: "RUNNING",
            attempt: 1,
            attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }],
          },
        ],
        tickets: [{ id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "RUNNING" }],
      }),
    );
    writeText(
      path.join(run.runDir, "events.jsonl"),
      eventText([
        ev(run.runId, 1, "ticket_finished", {
          task_id: "T2.1",
          ticket: "T2.1-a1-N_code",
          node: "N_code",
          status: "DONE",
          attempt: 1,
        }),
      ]),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "RUNNING");
    await waitAttr("task-T2.1", "data-status", "RUNNING");
    const folded = await findTestId("events-folded");
    const foldedEvent = await within(folded).findByTestId("folded-event-1");
    expect(foldedEvent).toBeTruthy();
    expect(screen.queryByTestId("event-1")).toBeNull();
  });

  it("shows waiting-for-events when state.seq is ahead of the accepted events", async () => {
    const run = setupRun("se-ui-49-waiting-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph([{ id: "T2.1", phase: "coding" }]));
    writeJson(
      path.join(run.runDir, "state.json"),
      baseState(run.runId, {
        seq: 5,
        tasks: [
          {
            id: "T2.1",
            status: "DONE",
            attempt: 1,
            attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }],
          },
        ],
        tickets: [{ id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "DONE" }],
      }),
    );
    writeText(
      path.join(run.runDir, "events.jsonl"),
      eventText([
        ev(run.runId, 1, "run_started"),
        ev(run.runId, 2, "ticket_finished", {
          task_id: "T2.1",
          ticket: "T2.1-a1-N_code",
          node: "N_code",
          status: "DONE",
          attempt: 1,
        }),
      ]),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("task-T2.1", "data-status", "DONE");
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "DONE");
    await waitText("events-waiting", "等待事件");
    await findTestId("event-2");
  });

  it("shows timeline-empty with no events", async () => {
    const run = setupRun("se-ui-49-empty-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitText("timeline-empty", "no events");
  });
});

describe("top run banners", () => {
  it("shows all five legal run statuses from state and keeps run_id in the banner", async () => {
    const run = setupRun("se-ui-49-banner-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1, status: "running" }));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    const banner = await waitAttr("run-banner", "data-status", "running");
    expect(banner.textContent ?? "").toContain(run.runId);
    expect(banner.textContent ?? "").toContain("running");

    const statuses = ["paused", "needs_human", "completed", "failed"];
    for (let i = 0; i < statuses.length; i += 1) {
      const status = statuses[i];
      writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: i + 2, status }));
      await waitAttr("run-banner", "data-status", status);
      await waitText("run-banner", status);
    }
  });

  it("shows unknown run status as a dash plus warning", async () => {
    const run = setupRun("se-ui-49-banner-unknown-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { status: "mystery" }));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "unknown");
    const banner = await waitText("run-banner", "未知状态值");
    expect(banner.textContent ?? "").toContain("—");
    expect(banner.textContent ?? "").toContain(run.runId);
  });

  it("shows banner-sealed from a sealed manifest", async () => {
    const run = setupRun("se-ui-49-sealed-manifest-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
    writeJson(path.join(run.runDir, "manifest.json"), {
      run_id: run.runId,
      sealed_at: "2026-12-19T10:00:00Z",
    });

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("banner-sealed");
  });

  it("shows banner-sealed from a run_completed sealed=true event", async () => {
    const run = setupRun("se-ui-49-sealed-event-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1, status: "completed" }));
    writeJson(path.join(run.runDir, "manifest.json"), { run_id: run.runId, sealed_at: null });
    writeText(
      path.join(run.runDir, "events.jsonl"),
      eventText([
        ev(run.runId, 1, "run_completed", {
          completed_at: "2026-12-19T10:00:00Z",
          task_count: 0,
          changelog_path: "artifacts/changelog.ndjson",
          sealed: true,
        }),
      ]),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "completed");
    await findTestId("banner-sealed");
  });

  it("shows banner-reconciled from a startup_reconciled event", async () => {
    const run = setupRun("se-ui-49-reconciled-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
    writeText(
      path.join(run.runDir, "events.jsonl"),
      eventText([
        ev(run.runId, 1, "startup_reconciled", {
          interrupted_tickets: [],
          cleaned_worktrees: [],
          orphan_pids: [],
          quarantines: [],
          attempt_not_reset: 0,
        }),
      ]),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("banner-reconciled");
  });

  it("shows banner-error for config_error, run_failed and failed state", async () => {
    const cases: Array<{
      prefix: string;
      setup: (run: RunDir) => void;
    }> = [
      {
        prefix: "se-ui-49-error-config-",
        setup: (run) => {
          writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
          writeText(
            path.join(run.runDir, "events.jsonl"),
            eventText([
              ev(run.runId, 1, "config_error", { phase: "startup", code: "X", message: "boom" }),
            ]),
          );
        },
      },
      {
        prefix: "se-ui-49-error-failed-event-",
        setup: (run) => {
          writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, { seq: 1 }));
          writeText(
            path.join(run.runDir, "events.jsonl"),
            eventText([
              ev(run.runId, 1, "run_failed", {
                failed_at: "2026-12-19T10:00:00Z",
                reason: "boom",
                phase: "internal",
              }),
            ]),
          );
        },
      },
      {
        prefix: "se-ui-49-error-failed-state-",
        setup: (run) => {
          writeJson(
            path.join(run.runDir, "state.json"),
            baseState(run.runId, { seq: 1, status: "failed" }),
          );
        },
      },
    ];

    for (const item of cases) {
      const run = setupRun(item.prefix);
      writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
      item.setup(run);
      const server = await startTrackedServer(run);
      renderApp(server.base, { pollIntervalMs: POLL });
      await findTestId("banner-error");
      cleanup();
    }
  });
});

describe("left tree", () => {
  it("renders graph phases, task statuses and DONE progress from state", async () => {
    const run = setupRun("se-ui-49-tree-");
    const { graph, state } = treeFixture(run.runId);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("tree");
    for (const phase of ["planning", "coding", "testing"]) {
      await findTestId(`phase-${phase}`);
    }
    await waitAttr("phase-progress-planning", "data-done", "1");
    await waitAttr("phase-progress-planning", "data-total", "1");
    await waitAttr("phase-progress-coding", "data-done", "0");
    await waitAttr("phase-progress-coding", "data-total", "2");
    await waitAttr("phase-progress-testing", "data-done", "0");
    await waitAttr("phase-progress-testing", "data-total", "1");
    await waitAttr("task-T1.1", "data-status", "DONE");
    await waitAttr("task-T2.1", "data-status", "RUNNING");
    await waitAttr("task-T2.1", "data-selected", "false");
    await waitAttr("task-T2.2", "data-status", "TODO");
    await waitAttr("task-T3.1", "data-status", "NEEDS_HUMAN");
    expect(screen.queryByTestId("phase-wrong-state-phase")).toBeNull();
    await findTestId("task-toggle-T2.1");

    const updated = {
      ...state,
      seq: state.seq + 1,
      tasks: state.tasks.map((task) => (task.id === "T2.2" ? { ...task, status: "DONE" } : task)),
    };
    writeJson(path.join(run.runDir, "state.json"), updated);
    await waitAttr("phase-progress-coding", "data-done", "1");
    await waitAttr("phase-progress-coding", "data-total", "2");
    await waitAttr("task-T2.2", "data-status", "DONE");
  });

  it("shows latest attempt tickets by max attempt_no and expands history on toggle", async () => {
    const run = setupRun("se-ui-49-tree-latest-");
    const { graph, state } = treeFixture(run.runId);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("ticket-T2.1-a2-N_code", "data-status", "RUNNING");
    await waitAttr("ticket-T2.1-a2-N_code", "data-attempt", "2");
    await waitAttr("ticket-T2.1-a2-N_code", "data-selected", "false");
    await waitAttr("ticket-T3.1-a3-N_test", "data-status", "NEEDS_HUMAN");
    await waitAttr("ticket-T3.1-a3-N_test", "data-attempt", "3");
    await waitAttr("ticket-T1.1-a1-N_doc", "data-status", "DONE");
    await waitAttr("ticket-T1.1-a1-N_doc", "data-attempt", "1");

    expect(screen.queryByTestId("ticket-T2.1-a1-N_code")).toBeNull();
    expect(screen.queryByTestId("ticket-T3.1-a1-N_test")).toBeNull();
    expect(screen.queryByTestId("ticket-T3.1-a2-N_test")).toBeNull();
    expect(screen.queryByTestId("attempt-history-T2.1")).toBeNull();

    const toggle = await findTestId("history-toggle-T2.1");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    const history = await findTestId("attempt-history-T2.1");
    expect(history).toBeTruthy();
    await waitFor(() => expect(toggle.getAttribute("aria-expanded")).toBe("true"), { timeout: WAIT });
    const older = screen.getByTestId("ticket-T2.1-a1-N_code");
    expect(older.getAttribute("data-attempt")).toBe("1");
    expect(older.getAttribute("data-status")).toBe("FAILED");
    expect(screen.getByTestId("ticket-T2.1-a2-N_code")).toBeTruthy();
  });

  it("marks selected task and ticket after click", async () => {
    const run = setupRun("se-ui-49-tree-select-");
    const { graph, state } = treeFixture(run.runId);
    writeJson(path.join(run.runDir, "graph.json"), graph);
    writeJson(path.join(run.runDir, "state.json"), state);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    const task = await waitAttr("task-T2.1", "data-selected", "false");
    const ticket = await waitAttr("ticket-T2.1-a2-N_code", "data-selected", "false");

    fireEvent.click(task);
    await waitAttr("task-T2.1", "data-selected", "true");
    fireEvent.click(ticket);
    await waitAttr("ticket-T2.1-a2-N_code", "data-selected", "true");
  });

  it("updates task and ticket badges from state.json polling only", async () => {
    const run = setupRun("se-ui-49-tree-state-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph([{ id: "T2.1", phase: "coding" }]));
    const initial = baseState(run.runId, {
      seq: 1,
      tasks: [
        {
          id: "T2.1",
          status: "RUNNING",
          attempt: 1,
          attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }],
        },
      ],
      tickets: [{ id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "RUNNING" }],
    });
    writeJson(path.join(run.runDir, "state.json"), initial);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("task-T2.1", "data-status", "RUNNING");
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "RUNNING");

    const previous = initial as {
      tasks: Array<Record<string, unknown>>;
      tickets: Array<Record<string, unknown>>;
    };
    writeJson(path.join(run.runDir, "state.json"), {
      ...initial,
      seq: 2,
      tasks: [{ ...previous.tasks[0], status: "DONE" }],
      tickets: [{ ...previous.tickets[0], status: "DONE" }],
    });
    await waitAttr("task-T2.1", "data-status", "DONE");
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "DONE");
  });

  it("falls back to flat state tasks with a dash phase when graph.json is missing", async () => {
    const run = setupRun("se-ui-49-tree-nograph-");
    writeJson(
      path.join(run.runDir, "state.json"),
      baseState(run.runId, {
        seq: 4,
        tasks: [
          {
            id: "T2.1",
            status: "RUNNING",
            attempt: 1,
            attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }],
          },
        ],
        tickets: [{ id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "RUNNING" }],
      }),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    const tree = await findTestId("tree");
    await waitAttr("task-T2.1", "data-status", "RUNNING");
    await waitAttr("ticket-T2.1-a1-N_code", "data-status", "RUNNING");
    expect(tree.textContent ?? "").toContain("—");
  });

  it("still renders graph task structure with dash statuses when state.json is missing", async () => {
    const run = setupRun("se-ui-49-tree-nostate-");
    writeJson(
      path.join(run.runDir, "graph.json"),
      minimalGraph([
        { id: "T1.1", phase: "planning" },
        { id: "T2.1", phase: "coding" },
      ]),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "unavailable");
    const tree = await findTestId("tree");
    await findTestId("task-T1.1");
    await findTestId("task-T2.1");
    expect(tree.textContent ?? "").toContain("—");
  });
});

describe("degraded data", () => {
  it("disables timeline with state unavailable when state.json is missing", async () => {
    const run = setupRun("se-ui-49-no-state-");
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "unavailable");
    await waitText("run-banner", "state unavailable");
    await waitText("timeline-disabled", "state unavailable");
    expect(screen.queryByTestId("graph-unavailable")).toBeNull();
  });

  it("does not crash when both state.json and graph.json are missing", async () => {
    const run = setupRun("se-ui-49-bare-");
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("app");
    await waitAttr("run-banner", "data-status", "unavailable");
    await waitText("graph-unavailable", "graph unavailable");
    await waitText("timeline-disabled", "state unavailable");
  });
});
