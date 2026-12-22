import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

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

const WAIT = 1600;
const POLL = 25;

const LEGAL_NODE_TYPES = [
  "start",
  "end",
  "verify",
  "execute",
  "discussion",
  "evaluation",
  "gate",
  "review",
  "decision",
  "rework",
  "merge",
  "human",
] as const;

function baseState(runId: string, overrides: Record<string, unknown> = {}) {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [], ...overrides };
}

function graphDoc(
  nodes: Array<Record<string, unknown>>,
  edges: Array<Record<string, unknown>> = [],
  playbooks: Record<string, unknown> = {},
  tasks: Array<Record<string, unknown>> = [],
) {
  return { workflow: { nodes, edges, playbooks }, tasks };
}

function writeRunFiles(
  run: RunDir,
  graph: unknown | undefined,
  state: unknown,
  eventsText?: string,
) {
  if (graph !== undefined) writeJson(path.join(run.runDir, "graph.json"), graph);
  writeJson(path.join(run.runDir, "state.json"), state);
  if (eventsText !== undefined) writeText(path.join(run.runDir, "events.jsonl"), eventsText);
}

function eventLine(runId: string, seq: number, event: string, extra: Record<string, unknown> = {}) {
  return `${JSON.stringify({ seq, ts: "2026-12-19T10:00:00Z", run_id: runId, event, ...extra })}\n`;
}

async function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function findNode(id: string, timeout = WAIT): Promise<HTMLElement> {
  return findTestId(`graph-node-${id}`, timeout);
}

async function waitAttr(
  id: string,
  attr: string,
  expected: string,
  timeout = WAIT,
): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(
    () => {
      const element = screen.getByTestId(id);
      matched = element;
      expect(element.getAttribute(attr)).toBe(expected);
    },
    { timeout },
  );
  return matched as HTMLElement;
}

async function waitNodeCount(count: number, timeout = WAIT): Promise<HTMLElement[]> {
  let elements: HTMLElement[] = [];
  await waitFor(
    () => {
      elements = screen.getAllByTestId(/^graph-node-/);
      expect(elements).toHaveLength(count);
    },
    { timeout },
  );
  return elements;
}

function expectPoint(element: Element, x: number, y: number): void {
  const id = element.getAttribute("data-testid") ?? "element";
  const rawX = element.getAttribute("data-x");
  const rawY = element.getAttribute("data-y");
  expect(rawX, `${id} data-x`).not.toBeNull();
  expect(rawY, `${id} data-y`).not.toBeNull();
  const nx = Number(rawX);
  const ny = Number(rawY);
  expect(Number.isFinite(nx), `${id} data-x must be numeric`).toBe(true);
  expect(Number.isFinite(ny), `${id} data-y must be numeric`).toBe(true);
  expect(nx).toBeCloseTo(x, 5);
  expect(ny).toBeCloseTo(y, 5);
}

function parsePathEnd(element: Element): { x: number; y: number } {
  const id = element.getAttribute("data-testid") ?? "path";
  const d = element.getAttribute("d") ?? "";
  expect(d.length, `${id} path d`).toBeGreaterThan(0);
  const numbers = (d.match(/-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/g) ?? []).map(Number);
  expect(numbers.length, `${id} path coordinates`).toBeGreaterThanOrEqual(2);
  return { x: numbers[numbers.length - 2], y: numbers[numbers.length - 1] };
}

function expectPathEnd(element: Element, x: number, y: number): void {
  const end = parsePathEnd(element);
  expect(end.x).toBeCloseTo(x, 4);
  expect(end.y).toBeCloseTo(y, 4);
}

function edgePaths(): HTMLElement[] {
  return screen
    .getAllByTestId(/^edge-/)
    .filter((element) => !(element.getAttribute("data-testid") ?? "").startsWith("edge-label-"));
}

function expectEdge(
  element: Element,
  expected: {
    from: string;
    to: string;
    side: "left" | "right";
    shared: boolean;
    end?: [number, number];
  },
): void {
  const id = element.getAttribute("data-testid") ?? "edge";
  expect(element.tagName.toLowerCase(), `${id} tag`).toBe("path");
  expect(element.getAttribute("data-testid")).toBe(`edge-${expected.from}->${expected.to}`);
  expect(element.getAttribute("data-from")).toBe(expected.from);
  expect(element.getAttribute("data-to")).toBe(expected.to);
  expect(element.getAttribute("data-side")).toBe(expected.side);
  expect(element.getAttribute("data-style")).toBe("dashed");
  expect(element.getAttribute("data-shared")).toBe(expected.shared ? "true" : "false");
  if (expected.end) expectPathEnd(element, expected.end[0], expected.end[1]);
}

function nodeFill(element: Element): string {
  const candidates: Element[] = [
    ...Array.from(element.querySelectorAll("rect, polygon, path, circle")),
    element,
  ];
  for (const candidate of candidates) {
    const attr = candidate.getAttribute("fill");
    if (attr && attr !== "none" && attr !== "transparent") return attr;
    const inline = (candidate as unknown as { style?: { fill?: string } }).style?.fill;
    if (inline) return inline;
    const computed = window.getComputedStyle(candidate).fill;
    if (computed && computed !== "none" && computed !== "rgba(0, 0, 0, 0)") return computed;
  }
  return "";
}

function textPosition(element: Element): { x: number; y: number } {
  const rawX = element.getAttribute("x");
  const rawY = element.getAttribute("y");
  if (rawX !== null && rawY !== null) {
    const x = Number(rawX);
    const y = Number(rawY);
    if (Number.isFinite(x) && Number.isFinite(y)) return { x, y };
  }
  const transform = element.getAttribute("transform") ?? "";
  const match = transform.match(/translate\(\s*(-?[\d.]+)(?:[ ,]+(-?[\d.]+))?/);
  if (match) {
    return { x: Number(match[1]), y: match[2] === undefined ? 0 : Number(match[2]) };
  }
  throw new Error(
    `label ${element.getAttribute("data-testid")} has neither x/y nor translate transform`,
  );
}

function expectSolid(element: Element, nodeId: string, side: "left" | "right", port: [number, number]) {
  const id = `solid-${nodeId}-${side}`;
  expect(element.getAttribute("data-testid")).toBe(id);
  expect(element.tagName.toLowerCase()).toBe("path");
  expect(element.getAttribute("data-style")).toBe("solid");
  expect(element.getAttribute("data-shared")).toBe("true");
  expect(element.getAttribute("data-to")).toBe(nodeId);
  expect(element.getAttribute("data-side")).toBe(side);
  expectPathEnd(element, port[0], port[1]);
}

describe("graph shell, viewport and deterministic auto layout", () => {
  it("renders graph-svg inside graph-panel with default viewport, 4-column grid and graph order", async () => {
    const run = setupRun("se-ui-50a-layout-");
    const nodes = LEGAL_NODE_TYPES.slice(0, 6).map((type, index) => ({
      id: `N${index}`,
      type,
      label: `Node ${index}`,
    }));
    const edges = [
      { from: "N0", to: "N1" },
      { from: "N1", to: "N2" },
      { from: "N2", to: "N3" },
      { from: "N1", to: "N4" },
      { from: "N4", to: "N5" },
    ];
    writeRunFiles(run, graphDoc(nodes, edges), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("graph-panel");
    const svg = await findTestId("graph-svg");
    expect(svg.tagName.toLowerCase()).toBe("svg");
    const viewport = await findTestId("viewport");
    expect(viewport.tagName.toLowerCase()).toBe("g");
    expect(viewport.getAttribute("data-viewport-x")).toBe("0");
    expect(viewport.getAttribute("data-viewport-y")).toBe("0");
    expect(viewport.getAttribute("data-viewport-zoom")).toBe("1");
    expect(svg.contains(viewport)).toBe(true);

    const nodeElements = await waitNodeCount(nodes.length);
    const expectedCenters: Array<[number, number]> = [
      [120, 100],
      [340, 100],
      [560, 100],
      [780, 100],
      [120, 220],
      [340, 220],
    ];
    nodeElements.forEach((element, index) => {
      expect(element.tagName.toLowerCase()).toBe("g");
      expect(element.getAttribute("data-testid")).toBe(`graph-node-N${index}`);
      expect(element.getAttribute("data-node-type")).toBe(nodes[index].type);
      expect(element.getAttribute("data-status")).toBe("unknown");
      expect(element.getAttribute("data-selected")).toBe("false");
      expectPoint(element, expectedCenters[index][0], expectedCenters[index][1]);
      expect(element.textContent ?? "").toContain(`Node ${index}`);
      expect(svg.contains(element)).toBe(true);
    });

    await waitFor(
      () => {
        expect(edgePaths().map((element) => element.getAttribute("data-testid"))).toEqual(
          edges.map((edge) => `edge-${edge.from}->${edge.to}`),
        );
      },
      { timeout: WAIT },
    );
    edgePaths().forEach((element, index) => {
      expect(element.tagName.toLowerCase()).toBe("path");
      expect(element.getAttribute("data-from")).toBe(edges[index].from);
      expect(element.getAttribute("data-to")).toBe(edges[index].to);
      expect(element.getAttribute("data-style")).toBe("dashed");
      expect(svg.contains(element)).toBe(true);
    });
  });

  it("keeps graph-unavailable and does not crash when graph.json is missing", async () => {
    const run = setupRun("se-ui-50a-nograph-");
    writeRunFiles(run, undefined, baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("run-banner", "data-status", "running");
    const unavailable = await findTestId("graph-unavailable");
    expect(unavailable.textContent ?? "").toContain("graph unavailable");
    expect(screen.getByTestId("graph-panel")).toBeTruthy();
    expect(screen.getByTestId("app")).toBeTruthy();
  });

  it("renders empty nodes and edges without crashing", async () => {
    const run = setupRun("se-ui-50a-empty-");
    writeRunFiles(run, graphDoc([], []), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const svg = await findTestId("graph-svg");
    expect(screen.queryByTestId("graph-unavailable")).toBeNull();
    expect(svg.querySelectorAll('[data-testid^="graph-node-"]')).toHaveLength(0);
    expect(svg.querySelectorAll('[data-testid^="edge-"]')).toHaveLength(0);
    expect(screen.getByTestId("app")).toBeTruthy();
  });
});

describe("graph nodes: types, labels, roles and status badges", () => {
  it("renders all 12 legal node types, marks unknown types and distinguishes fills", async () => {
    const run = setupRun("se-ui-50a-types-");
    const nodes = [
      ...LEGAL_NODE_TYPES.map((type) => ({ id: `N_${type}`, type, label: `Type ${type}` })),
      { id: "N_mystery", type: "mystery", label: "Mystery" },
    ];
    writeRunFiles(run, graphDoc(nodes), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeCount(nodes.length);
    const knownFills: string[] = [];
    for (const type of LEGAL_NODE_TYPES) {
      const element = screen.getByTestId(`graph-node-N_${type}`);
      expect(element.getAttribute("data-node-type")).toBe(type);
      expect(element.textContent ?? "").toContain(`Type ${type}`);
      const fill = nodeFill(element);
      expect(fill, `visual fill for legal type ${type}`).not.toBe("");
      knownFills.push(fill);
    }

    const unknown = screen.getByTestId("graph-node-N_mystery");
    expect(unknown.getAttribute("data-node-type")).toBe("unknown");
    expect(unknown.textContent ?? "").toContain("Mystery");
    const unknownFill = nodeFill(unknown);
    expect(unknownFill).not.toBe("");
    for (const fill of knownFills) {
      expect(unknownFill, "unknown node fill must differ from every known type").not.toBe(fill);
    }
    expect(new Set(knownFills).size).toBeGreaterThanOrEqual(6);
  });

  it("falls back label to type then id and only shows valid RoleCode badges", async () => {
    const run = setupRun("se-ui-50a-labels-roles-");
    const nodes = [
      { id: "N_label", type: "execute", label: "JQA Audit" },
      { id: "N_type_only", type: "gate" },
      { id: "N_id_only" },
      { id: "N_role_ok1", type: "execute", label: "Role OK One", role: "evaluator" },
      { id: "N_role_ok2", type: "review", label: "Role OK Two", role: "planner" },
      { id: "N_role_bad1", type: "execute", label: "Role Bad One", role: "Alice" },
      { id: "N_role_bad2", type: "review", label: "Role Bad Two", role: "JQA Audit" },
    ];
    writeRunFiles(run, graphDoc(nodes), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeCount(nodes.length);
    const labelNode = screen.getByTestId("graph-node-N_label");
    expect(labelNode.getAttribute("data-node-type")).toBe("execute");
    expect(labelNode.textContent ?? "").toContain("JQA Audit");

    const typeNode = screen.getByTestId("graph-node-N_type_only");
    expect(typeNode.getAttribute("data-node-type")).toBe("gate");
    expect(typeNode.textContent ?? "").toContain("gate");

    const idNode = screen.getByTestId("graph-node-N_id_only");
    expect(idNode.getAttribute("data-node-type")).toBe("unknown");
    expect(idNode.textContent ?? "").toContain("N_id_only");

    expect(screen.getByTestId("graph-node-N_role_ok1").textContent ?? "").toContain("evaluator");
    expect(screen.getByTestId("graph-node-N_role_ok2").textContent ?? "").toContain("planner");

    expect(screen.getByTestId("graph-node-N_role_bad1").textContent ?? "").not.toContain("Alice");
    expect(screen.getByTestId("graph-node-N_role_bad2").textContent ?? "").not.toContain(
      "JQA Audit",
    );
    expect(document.body.textContent ?? "").not.toContain("Alice");
  });

  it("maps node status from state.tasks with all mapping rules, priority and unknown fallbacks", async () => {
    const run = setupRun("se-ui-50a-node-status-");
    const nodeIds = [
      "N_direct",
      "N_ticket",
      "N_entry",
      "N_playbook",
      "N_none",
      "N_invalid",
      "N_onlyticket",
      "N_p_run",
      "N_p_human",
      "N_p_waiting",
      "N_p_failed",
      "N_p_blocked",
      "N_p_ready",
      "N_p_todo",
      "N_p_done",
    ];
    const graph = graphDoc(
      nodeIds.map((id) => ({ id })),
      [],
      { "pb.one": { entry: "N_playbook", nodes: ["N_playbook"] } },
    );
    const tasks: Array<Record<string, unknown>> = [
      { id: "N_direct", status: "DONE" },
      { id: "T_ticket", status: "BLOCKED" },
      { id: "T_entry", status: "RUNNING", attempts: [{ attempt_no: 1, entry_node: "N_entry" }] },
      { id: "T_playbook", status: "READY", playbook: "pb.one" },
      { id: "N_invalid", status: "weird" },
      { id: "N_p_run", status: "DONE" },
      {
        id: "T_p_run_entry",
        status: "RUNNING",
        attempts: [{ attempt_no: 1, entry_node: "N_p_run" }],
      },
      { id: "T_p_run_ticket", status: "NEEDS_HUMAN" },
      { id: "N_p_human", status: "DONE" },
      {
        id: "T_p_human_entry",
        status: "NEEDS_HUMAN",
        attempts: [{ attempt_no: 1, entry_node: "N_p_human" }],
      },
      { id: "T_p_human_ticket", status: "FAILED" },
      { id: "N_p_waiting", status: "DONE" },
      {
        id: "T_p_waiting_entry",
        status: "WAITING_HUMAN",
        attempts: [{ attempt_no: 1, entry_node: "N_p_waiting" }],
      },
      { id: "N_p_failed", status: "DONE" },
      {
        id: "T_p_failed_entry",
        status: "FAILED",
        attempts: [{ attempt_no: 1, entry_node: "N_p_failed" }],
      },
      { id: "T_p_failed_ticket", status: "BLOCKED" },
      { id: "N_p_blocked", status: "DONE" },
      {
        id: "T_p_blocked_entry",
        status: "BLOCKED",
        attempts: [{ attempt_no: 1, entry_node: "N_p_blocked" }],
      },
      { id: "T_p_blocked_ticket", status: "READY" },
      { id: "N_p_ready", status: "DONE" },
      {
        id: "T_p_ready_entry",
        status: "READY",
        attempts: [{ attempt_no: 1, entry_node: "N_p_ready" }],
      },
      { id: "T_p_ready_ticket", status: "TODO" },
      { id: "N_p_todo", status: "DONE" },
      {
        id: "T_p_todo_entry",
        status: "TODO",
        attempts: [{ attempt_no: 1, entry_node: "N_p_todo" }],
      },
      { id: "N_p_done", status: "DONE" },
    ];
    const tickets = [
      { id: "TK_ticket", task_id: "T_ticket", node_id: "N_ticket", attempt_no: 1, status: "DONE" },
      {
        id: "TK_p_run",
        task_id: "T_p_run_ticket",
        node_id: "N_p_run",
        attempt_no: 1,
        status: "DONE",
      },
      {
        id: "TK_p_human",
        task_id: "T_p_human_ticket",
        node_id: "N_p_human",
        attempt_no: 1,
        status: "DONE",
      },
      {
        id: "TK_p_failed",
        task_id: "T_p_failed_ticket",
        node_id: "N_p_failed",
        attempt_no: 1,
        status: "DONE",
      },
      {
        id: "TK_p_blocked",
        task_id: "T_p_blocked_ticket",
        node_id: "N_p_blocked",
        attempt_no: 1,
        status: "DONE",
      },
      {
        id: "TK_p_ready",
        task_id: "T_p_ready_ticket",
        node_id: "N_p_ready",
        attempt_no: 1,
        status: "DONE",
      },
      {
        id: "TK_only",
        task_id: "T_missing",
        node_id: "N_onlyticket",
        attempt_no: 1,
        status: "RUNNING",
      },
    ];
    writeRunFiles(run, graph, baseState(run.runId, { tasks, tickets }));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeCount(nodeIds.length);
    const expectations: Array<[string, string]> = [
      ["N_direct", "DONE"],
      ["N_ticket", "BLOCKED"],
      ["N_entry", "RUNNING"],
      ["N_playbook", "READY"],
      ["N_none", "unknown"],
      ["N_invalid", "unknown"],
      ["N_onlyticket", "unknown"],
      ["N_p_run", "RUNNING"],
      ["N_p_human", "NEEDS_HUMAN"],
      ["N_p_waiting", "WAITING_HUMAN"],
      ["N_p_failed", "FAILED"],
      ["N_p_blocked", "BLOCKED"],
      ["N_p_ready", "READY"],
      ["N_p_todo", "TODO"],
      ["N_p_done", "DONE"],
    ];
    for (const [id, status] of expectations) {
      const element = screen.getByTestId(`graph-node-${id}`);
      await waitFor(() => expect(element.getAttribute("data-status")).toBe(status), {
        timeout: WAIT,
      });
      const text = element.textContent ?? "";
      if (status === "unknown") {
        expect(text, `${id} unknown status text`).toContain("—");
      } else {
        expect(text, `${id} status text`).toContain(status);
      }
    }

    expect(screen.getByTestId("graph-node-N_ticket").textContent ?? "").not.toContain("DONE");
    expect(screen.getByTestId("graph-node-N_invalid").textContent ?? "").toContain("未知状态值");
    expect(screen.getByTestId("graph-node-N_onlyticket").textContent ?? "").not.toContain(
      "RUNNING",
    );
    expect(screen.getByTestId("graph-node-N_p_run").textContent ?? "").not.toContain("DONE");
    expect(screen.getByTestId("graph-node-N_p_human").textContent ?? "").not.toContain("DONE");
  });

  it("selects a node on click and keeps graph.json read-only", async () => {
    const run = setupRun("se-ui-50a-select-");
    const graphPath = path.join(run.runDir, "graph.json");
    writeRunFiles(
      run,
      graphDoc([
        { id: "N_a", type: "start", label: "Alpha" },
        { id: "N_b", type: "end", label: "Beta" },
      ]),
      baseState(run.runId),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeCount(2);
    const before = fs.readFileSync(graphPath, "utf8");
    const nodeA = screen.getByTestId("graph-node-N_a");
    const nodeB = screen.getByTestId("graph-node-N_b");
    expect(nodeA.getAttribute("data-selected")).toBe("false");
    expect(nodeB.getAttribute("data-selected")).toBe("false");

    fireEvent.click(nodeA);
    await waitAttr("graph-node-N_a", "data-selected", "true");
    await waitAttr("graph-node-N_b", "data-selected", "false");

    fireEvent.click(nodeB);
    await waitAttr("graph-node-N_b", "data-selected", "true");
    await waitAttr("graph-node-N_a", "data-selected", "false");

    expect(fs.readFileSync(graphPath, "utf8")).toBe(before);
    await new Promise((resolve) => setTimeout(resolve, 80));
    expect(fs.readFileSync(graphPath, "utf8")).toBe(before);
  });

  it("updates node status from state.json polling and ignores events", async () => {
    const run = setupRun("se-ui-50a-poll-status-");
    const graph = graphDoc([{ id: "N_poll", type: "execute", label: "Polling Node" }]);
    const initial = baseState(run.runId, {
      seq: 2,
      tasks: [{ id: "N_poll", status: "READY" }],
    });
    writeRunFiles(
      run,
      graph,
      initial,
      eventLine(run.runId, 1, "ticket_finished", {
        task_id: "T_poll",
        ticket: "T_poll-a1-N_poll",
        node: "N_poll",
        status: "DONE",
        attempt: 1,
      }),
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const node = await findNode("N_poll");
    await waitFor(() => expect(node.getAttribute("data-status")).toBe("READY"), {
      timeout: WAIT,
    });
    expect(node.textContent ?? "").toContain("READY");
    await findTestId("event-1");
    expect(node.getAttribute("data-status")).toBe("READY");
    expect(node.textContent ?? "").not.toContain("DONE");

    writeJson(
      path.join(run.runDir, "state.json"),
      baseState(run.runId, {
        seq: 3,
        tasks: [{ id: "N_poll", status: "NEEDS_HUMAN" }],
      }),
    );
    await waitFor(() => expect(node.getAttribute("data-status")).toBe("NEEDS_HUMAN"), {
      timeout: WAIT,
    });
    expect(node.textContent ?? "").toContain("NEEDS_HUMAN");
    expect(node.textContent ?? "").not.toContain("DONE");
  });
});

describe("multi-in-edge geometry (spec §7)", () => {
  it("folds three left incoming edges at the median y into the left port and staggers labels", async () => {
    const run = setupRun("se-ui-50a-left-odd-");
    const nodes = [
      { id: "A", type: "start" },
      { id: "B", type: "execute" },
      { id: "F1", type: "gate" },
      { id: "F2", type: "gate" },
      { id: "F3", type: "gate" },
      { id: "F4", type: "gate" },
      { id: "T", type: "decision" },
      { id: "F5", type: "gate" },
      { id: "C", type: "review" },
    ];
    const edges = [
      { from: "A", to: "T", condition: "pass" },
      { from: "B", to: "T", condition: "fail" },
      { from: "C", to: "T" },
    ];
    writeRunFiles(run, graphDoc(nodes, edges), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const target = await findNode("T");
    expectPoint(target, 560, 220);
    await waitNodeCount(nodes.length);

    const port = await findTestId("port-T-left");
    expect(port.tagName.toLowerCase()).toBe("circle");
    expectPoint(port, 480, 220);
    expect(screen.queryByTestId("port-T-right")).toBeNull();

    const converge = await findTestId("converge-T-left");
    expect(converge.tagName.toLowerCase()).toBe("circle");
    // 来源中心 y = [100, 100, 340]，中位数 100；端口外 24px：480 - 24 = 456。
    expectPoint(converge, 456, 100);
    expect(screen.queryByTestId("converge-T-right")).toBeNull();

    const solid = await findTestId("solid-T-left");
    expectSolid(solid, "T", "left", [480, 220]);
    expect(screen.queryByTestId("solid-T-right")).toBeNull();

    const edgeExpectations: Array<[string, string, string, "left" | "right"]> = [
      ["A", "T", "pass", "left"],
      ["B", "T", "fail", "left"],
      ["C", "T", "", "left"],
    ];
    for (const [from, to, , side] of edgeExpectations) {
      const edge = await findTestId(`edge-${from}->${to}`);
      expectEdge(edge, { from, to, side, shared: true, end: [456, 100] });
    }

    const labelA = await findTestId("edge-label-A->T");
    const labelB = await findTestId("edge-label-B->T");
    expect(labelA.tagName.toLowerCase()).toBe("text");
    expect(labelB.tagName.toLowerCase()).toBe("text");
    expect((labelA.textContent ?? "").trim()).toBe("pass");
    expect((labelB.textContent ?? "").trim()).toBe("fail");
    const posA = textPosition(labelA);
    const posB = textPosition(labelB);
    expect(
      Math.abs(posA.x - posB.x) > 1e-6 || Math.abs(posA.y - posB.y) > 1e-6,
      "condition labels for the same target must not share the same x/y",
    ).toBe(true);
  });

  it("folds both sides independently with even-count medians", async () => {
    const run = setupRun("se-ui-50a-both-sides-");
    const nodes = [
      { id: "L1", type: "start" }, // index 0 -> (120, 100)
      { id: "F1", type: "gate" }, // index 1 -> (340, 100)
      { id: "T", type: "review" }, // index 2 -> (560, 100)
      { id: "R1", type: "start" }, // index 3 -> (780, 100)
      { id: "L2", type: "start" }, // index 4 -> (120, 220)
      { id: "F2", type: "gate" }, // index 5 -> (340, 220)
      { id: "F3", type: "gate" }, // index 6 -> (560, 220)
      { id: "F4", type: "gate" }, // index 7 -> (780, 220)
      { id: "F5", type: "gate" }, // index 8 -> (120, 340)
      { id: "F6", type: "gate" }, // index 9 -> (340, 340)
      { id: "F7", type: "gate" }, // index 10 -> (560, 340)
      { id: "R2", type: "start" }, // index 11 -> (780, 340)
    ];
    const edges = [
      { from: "L1", to: "T" },
      { from: "R1", to: "T" },
      { from: "L2", to: "T" },
      { from: "R2", to: "T" },
    ];
    writeRunFiles(run, graphDoc(nodes, edges), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const target = await findNode("T");
    expectPoint(target, 560, 100);
    await waitNodeCount(nodes.length);

    // 左侧端口 (480, 100)，来源 y=[100, 220] → 中位数 160，汇入点 (456, 160)。
    const portLeft = await findTestId("port-T-left");
    expectPoint(portLeft, 480, 100);
    const convergeLeft = await findTestId("converge-T-left");
    expectPoint(convergeLeft, 456, 160);
    expectSolid(await findTestId("solid-T-left"), "T", "left", [480, 100]);

    // 右侧端口 (640, 100)，来源 y=[100, 340] → 中位数 220，汇入点 (664, 220)。
    const portRight = await findTestId("port-T-right");
    expectPoint(portRight, 640, 100);
    const convergeRight = await findTestId("converge-T-right");
    expectPoint(convergeRight, 664, 220);
    expectSolid(await findTestId("solid-T-right"), "T", "right", [640, 100]);

    expect(screen.getAllByTestId(/^port-T-/)).toHaveLength(2);
    expect(screen.getAllByTestId(/^converge-T-/)).toHaveLength(2);
    expect(screen.getAllByTestId(/^solid-T-/)).toHaveLength(2);

    expectEdge(await findTestId("edge-L1->T"), {
      from: "L1",
      to: "T",
      side: "left",
      shared: true,
      end: [456, 160],
    });
    expectEdge(await findTestId("edge-L2->T"), {
      from: "L2",
      to: "T",
      side: "left",
      shared: true,
      end: [456, 160],
    });
    expectEdge(await findTestId("edge-R1->T"), {
      from: "R1",
      to: "T",
      side: "right",
      shared: true,
      end: [664, 220],
    });
    expectEdge(await findTestId("edge-R2->T"), {
      from: "R2",
      to: "T",
      side: "right",
      shared: true,
      end: [664, 220],
    });
  });

  it("uses dashed single edges for equal-x left defaults and single right edges without folding", async () => {
    const run = setupRun("se-ui-50a-single-sides-");
    const nodes = [
      { id: "F1", type: "gate" }, // 0 -> (120, 100)
      { id: "F2", type: "gate" }, // 1 -> (340, 100)
      { id: "S", type: "start" }, // 2 -> (560, 100)
      { id: "F3", type: "gate" }, // 3 -> (780, 100)
      { id: "T2", type: "review" }, // 4 -> (120, 220)
      { id: "F4", type: "gate" }, // 5 -> (340, 220)
      { id: "T", type: "review" }, // 6 -> (560, 220)
      { id: "R", type: "start" }, // 7 -> (780, 220)
    ];
    const edges = [
      { from: "S", to: "T" },
      { from: "R", to: "T2" },
    ];
    writeRunFiles(run, graphDoc(nodes, edges), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeCount(nodes.length);
    expectPoint(screen.getByTestId("graph-node-S"), 560, 100);
    expectPoint(screen.getByTestId("graph-node-T"), 560, 220);
    expectPoint(screen.getByTestId("graph-node-R"), 780, 220);
    expectPoint(screen.getByTestId("graph-node-T2"), 120, 220);

    // source.x === target.x → 默认左侧；单入边全虚线，无汇入点/实线。
    const portTLeft = await findTestId("port-T-left");
    expectPoint(portTLeft, 480, 220);
    expectEdge(await findTestId("edge-S->T"), {
      from: "S",
      to: "T",
      side: "left",
      shared: false,
      end: [480, 220],
    });
    expect(screen.queryByTestId("port-T-right")).toBeNull();
    expect(screen.queryByTestId("converge-T-left")).toBeNull();
    expect(screen.queryByTestId("converge-T-right")).toBeNull();
    expect(screen.queryByTestId("solid-T-left")).toBeNull();
    expect(screen.queryByTestId("solid-T-right")).toBeNull();

    // source.x > target.x → 右侧；单入边同样全虚线。
    const portT2Right = await findTestId("port-T2-right");
    expectPoint(portT2Right, 200, 220);
    expectEdge(await findTestId("edge-R->T2"), {
      from: "R",
      to: "T2",
      side: "right",
      shared: false,
      end: [200, 220],
    });
    expect(screen.queryByTestId("port-T2-left")).toBeNull();
    expect(screen.queryByTestId("converge-T2-left")).toBeNull();
    expect(screen.queryByTestId("converge-T2-right")).toBeNull();
    expect(screen.queryByTestId("solid-T2-left")).toBeNull();
    expect(screen.queryByTestId("solid-T2-right")).toBeNull();

    expect(screen.queryAllByTestId(/^converge-/)).toHaveLength(0);
    expect(screen.queryAllByTestId(/^solid-/)).toHaveLength(0);
    expect(screen.queryByTestId("port-S-left")).toBeNull();
    expect(screen.queryByTestId("port-R-left")).toBeNull();
  });

  it("renders self-loops separately outside folding and without ports", async () => {
    const run = setupRun("se-ui-50a-selfloop-");
    const nodes = [
      { id: "NL", type: "rework" }, // 0 -> (120, 100)
      { id: "L", type: "start" }, // 1 -> (340, 100)
      { id: "T", type: "review" }, // 2 -> (560, 100)
    ];
    const edges = [
      { from: "NL", to: "NL" },
      { from: "T", to: "T" },
      { from: "L", to: "T" },
    ];
    writeRunFiles(run, graphDoc(nodes, edges), baseState(run.runId));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeCount(nodes.length);

    const loopT = await findTestId("self-loop-T");
    expect(loopT.tagName.toLowerCase()).toBe("path");
    expect(loopT.getAttribute("data-kind")).toBe("self-loop");
    expect(loopT.getAttribute("data-style")).toBe("dashed");
    expect((loopT.getAttribute("d") ?? "").length).toBeGreaterThan(0);

    const loopNL = await findTestId("self-loop-NL");
    expect(loopNL.tagName.toLowerCase()).toBe("path");
    expect(loopNL.getAttribute("data-kind")).toBe("self-loop");
    expect(loopNL.getAttribute("data-style")).toBe("dashed");

    // 自环不参与折叠：T 的左侧只有 L 一条非自环入边，仍然直接虚线到端口。
    const portTLeft = await findTestId("port-T-left");
    expectPoint(portTLeft, 480, 100);
    expectEdge(await findTestId("edge-L->T"), {
      from: "L",
      to: "T",
      side: "left",
      shared: false,
      end: [480, 100],
    });
    expect(screen.queryByTestId("converge-T-left")).toBeNull();
    expect(screen.queryByTestId("solid-T-left")).toBeNull();
    expect(screen.queryByTestId("port-T-right")).toBeNull();

    // 只有自环的节点不应产生端口 / 汇入点 / 实线。
    for (const side of ["left", "right"]) {
      expect(screen.queryByTestId(`port-NL-${side}`)).toBeNull();
      expect(screen.queryByTestId(`converge-NL-${side}`)).toBeNull();
      expect(screen.queryByTestId(`solid-NL-${side}`)).toBeNull();
    }
  });
});
