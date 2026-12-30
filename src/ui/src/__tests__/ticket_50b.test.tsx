import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  createRunDir,
  fireDrag,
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

/** PUT /layout requires an existing open manifest.json (seal guard in page server). */
function setupOpenRun(prefix: string): RunDir {
  const run = setupRun(prefix);
  writeJson(path.join(run.runDir, "manifest.json"), { roles: [], versions: {} });
  return run;
}

async function startTrackedServer(run: RunDir): Promise<StartedServer> {
  const server = await startServer(run.runsDir, run.runId);
  track(() => server.close());
  return server;
}

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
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

const POLL = 20;
const WAIT = 2000;
const NO_WRITE_WAIT = 560;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function graphDoc(
  nodes: Array<Record<string, unknown>>,
  edges: Array<Record<string, unknown>> = [],
) {
  return { workflow: { nodes, edges, playbooks: {} }, tasks: [] };
}

function baseState(runId: string) {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [] };
}

function writeCommon(run: RunDir, graph: unknown): void {
  writeJson(path.join(run.runDir, "state.json"), baseState(run.runId));
  writeJson(path.join(run.runDir, "graph.json"), graph);
}

function layoutPath(run: RunDir): string {
  return path.join(run.runDir, "layout.json");
}

interface LayoutShape {
  viewport: { x: number; y: number; zoom: number };
  nodes: Record<string, { x: number; y: number }>;
}

async function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

function numericAttr(element: Element, attr: string): number {
  const id = element.getAttribute("data-testid") ?? "element";
  const raw = element.getAttribute(attr);
  expect(raw, `${id} ${attr}`).not.toBeNull();
  const value = Number(raw);
  expect(Number.isFinite(value), `${id} ${attr} must be numeric`).toBe(true);
  return value;
}

function readViewport(): { x: number; y: number; zoom: number } {
  const element = screen.getByTestId("viewport");
  return {
    x: numericAttr(element, "data-viewport-x"),
    y: numericAttr(element, "data-viewport-y"),
    zoom: numericAttr(element, "data-viewport-zoom"),
  };
}

async function waitViewport(
  expected: Partial<{ x: number; y: number; zoom: number }>,
  timeout = WAIT,
): Promise<void> {
  await waitFor(
    () => {
      const actual = readViewport();
      if (expected.x !== undefined) expect(actual.x).toBeCloseTo(expected.x, 5);
      if (expected.y !== undefined) expect(actual.y).toBeCloseTo(expected.y, 5);
      if (expected.zoom !== undefined) expect(actual.zoom).toBeCloseTo(expected.zoom, 5);
    },
    { timeout },
  );
}

function expectPoint(element: Element, x: number, y: number): void {
  const id = element.getAttribute("data-testid") ?? "element";
  expect(numericAttr(element, "data-x"), `${id} data-x`).toBeCloseTo(x, 5);
  expect(numericAttr(element, "data-y"), `${id} data-y`).toBeCloseTo(y, 5);
}

async function waitNodeAt(id: string, x: number, y: number, timeout = WAIT): Promise<HTMLElement> {
  let element: HTMLElement | undefined;
  await waitFor(
    () => {
      element = screen.getByTestId(`graph-node-${id}`);
      expectPoint(element, x, y);
    },
    { timeout },
  );
  return element as HTMLElement;
}

async function waitPointAt(
  testId: string,
  x: number,
  y: number,
  timeout = WAIT,
): Promise<HTMLElement> {
  let element: HTMLElement | undefined;
  await waitFor(
    () => {
      element = screen.getByTestId(testId);
      expectPoint(element, x, y);
    },
    { timeout },
  );
  return element as HTMLElement;
}

async function waitLayoutStatus(
  status: "saved" | "error" | "idle",
  timeout = WAIT,
): Promise<HTMLElement> {
  let element: HTMLElement | undefined;
  await waitFor(
    () => {
      element = screen.getByTestId("layout-status");
      expect(element.getAttribute("data-status")).toBe(status);
    },
    { timeout },
  );
  return element as HTMLElement;
}

async function expectLayoutStatusNotSaved(): Promise<HTMLElement> {
  const element = await findTestId("layout-status");
  expect(["idle", "error"]).toContain(element.getAttribute("data-status"));
  expect(element.getAttribute("data-status")).not.toBe("saved");
  return element;
}

async function waitLayoutFile(
  run: RunDir,
  check: (layout: LayoutShape) => void,
  timeout = WAIT,
): Promise<LayoutShape> {
  let parsed: LayoutShape | undefined;
  await waitFor(
    () => {
      const file = layoutPath(run);
      expect(fs.existsSync(file), "layout.json must exist").toBe(true);
      parsed = JSON.parse(fs.readFileSync(file, "utf8")) as LayoutShape;
      check(parsed);
    },
    { timeout },
  );
  return parsed as LayoutShape;
}

async function dragNode(
  nodeId: string,
  start: { clientX: number; clientY: number },
  moves: Array<{ clientX: number; clientY: number }>,
): Promise<void> {
  expect(moves.length, "drag needs at least 2 mousemove events").toBeGreaterThanOrEqual(2);
  await act(async () => {
    fireDrag(screen.getByTestId(`graph-node-${nodeId}`), "mousedown", start);
  });
  for (const point of moves) {
    await act(async () => {
      fireDrag(screen.getByTestId(`graph-node-${nodeId}`), "mousemove", point);
    });
  }
  const last = moves[moves.length - 1];
  await act(async () => {
    fireDrag(screen.getByTestId(`graph-node-${nodeId}`), "mouseup", last);
  });
}

function urlOf(input: unknown): string {
  if (typeof input === "string") return input;
  if (typeof URL !== "undefined" && input instanceof URL) return input.toString();
  if (typeof Request !== "undefined" && input instanceof Request) return input.url;
  return String(input);
}

function fakeJsonResponse(status: number, body: unknown): Response {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: "",
    headers: {
      get: (name: string) => (name.toLowerCase() === "content-type" ? "application/json" : null),
    },
    json: async () => body,
    text: async () => text,
  } as unknown as Response;
}

interface PutCall {
  url: string;
  body: unknown;
  status: number | null;
}

function stubFetch(options: { putResponse?: (body: unknown) => Response } = {}): PutCall[] {
  const realFetch = globalThis.fetch.bind(globalThis);
  const puts: PutCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown, init?: RequestInit): Promise<Response> => {
      const url = urlOf(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "PUT" && url.endsWith("/layout")) {
        let body: unknown = undefined;
        if (typeof init?.body === "string") {
          try {
            body = JSON.parse(init.body);
          } catch {
            body = init.body;
          }
        }
        const call: PutCall = { url, body, status: null };
        puts.push(call);
        const stub = options.putResponse?.(body);
        if (stub) {
          call.status = stub.status;
          return stub;
        }
        const response = await realFetch(input as RequestInfo, init);
        call.status = response.status;
        return response;
      }
      return realFetch(input as RequestInfo, init);
    }),
  );
  return puts;
}

function pathNumbers(element: Element): number[] {
  const id = element.getAttribute("data-testid") ?? "path";
  const d = element.getAttribute("d") ?? "";
  expect(d.length, `${id} path d`).toBeGreaterThan(0);
  return (d.match(/-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/g) ?? []).map(Number);
}

function expectPathEnd(element: Element, x: number, y: number): void {
  const numbers = pathNumbers(element);
  expect(numbers.length, "path needs at least 4 numbers").toBeGreaterThanOrEqual(4);
  expect(numbers[numbers.length - 2]).toBeCloseTo(x, 4);
  expect(numbers[numbers.length - 1]).toBeCloseTo(y, 4);
}

async function waitPathEnd(testId: string, x: number, y: number): Promise<void> {
  await waitFor(() => expectPathEnd(screen.getByTestId(testId), x, y), { timeout: WAIT });
}

async function waitSolid(
  testId: string,
  sx: number,
  sy: number,
  ex: number,
  ey: number,
): Promise<void> {
  await waitFor(
    () => {
      const element = screen.getByTestId(testId);
      expect(element.getAttribute("data-style")).toBe("solid");
      expect(element.getAttribute("data-shared")).toBe("true");
      const numbers = pathNumbers(element);
      expect(numbers.length).toBeGreaterThanOrEqual(4);
      expect(numbers[0]).toBeCloseTo(sx, 4);
      expect(numbers[1]).toBeCloseTo(sy, 4);
      expect(numbers[numbers.length - 2]).toBeCloseTo(ex, 4);
      expect(numbers[numbers.length - 1]).toBeCloseTo(ey, 4);
    },
    { timeout: WAIT },
  );
}

/** 非法 layout.json 必须整体回退：自动布局 + 默认 viewport + 不写盘。 */
async function assertInvalidLayoutFallsBack(
  prefix: string,
  layoutContent: string,
): Promise<void> {
  const run = setupOpenRun(prefix);
  writeCommon(
    run,
    graphDoc([
      { id: "N0", type: "start" },
      { id: "N1", type: "execute" },
      { id: "N2", type: "end" },
    ]),
  );
  writeText(layoutPath(run), layoutContent);
  const puts = stubFetch();
  const server = await startTrackedServer(run);
  const view = renderApp(server.base, { pollIntervalMs: POLL });
  try {
    await expectLayoutStatusNotSaved();
    await waitNodeAt("N0", 120, 100);
    await waitNodeAt("N1", 340, 100);
    await waitNodeAt("N2", 560, 100);
    await waitViewport({ x: 0, y: 0, zoom: 1 });
    await sleep(NO_WRITE_WAIT);
    expect(fs.readFileSync(layoutPath(run), "utf8")).toBe(layoutContent);
    expect(puts, "invalid layout must not trigger a save").toHaveLength(0);
  } finally {
    view.unmount();
    vi.unstubAllGlobals();
  }
}

async function exerciseSaveFailure(options: {
  prefix: string;
  prepareRun: (run: RunDir) => void;
  stubPut?: () => void;
}): Promise<void> {
  const run = setupOpenRun(options.prefix);
  writeCommon(run, graphDoc([{ id: "N0", type: "start" }, { id: "N1", type: "end" }]));
  options.prepareRun(run);
  options.stubPut?.();
  const server = await startTrackedServer(run);
  const view = renderApp(server.base, { pollIntervalMs: POLL });
  try {
    await waitNodeAt("N0", 120, 100);
    await dragNode("N0", { clientX: 100, clientY: 100 }, [
      { clientX: 110, clientY: 105 },
      { clientX: 120, clientY: 110 },
    ]);
    await waitNodeAt("N0", 140, 110);
    const status = await waitLayoutStatus("error");
    expect(status.textContent ?? "", "layout-status must show 布局未保存").toContain(
      "布局未保存",
    );
    // 保存失败后内存坐标不得回退。
    await waitNodeAt("N0", 140, 110);
    expect(fs.existsSync(layoutPath(run)), "failed save must not create layout.json").toBe(false);
  } finally {
    view.unmount();
    vi.unstubAllGlobals();
  }
}

describe("layout.json reading", () => {
  it("uses automatic layout and saves nothing when layout.json is missing", async () => {
    const run = setupOpenRun("se-ui-50b-missing-");
    writeCommon(
      run,
      graphDoc(
        Array.from({ length: 5 }, (_, index) => ({
          id: `N${index}`,
          type: "execute",
          label: `Node ${index}`,
        })),
      ),
    );
    const puts = stubFetch();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitLayoutStatus("idle");
    await waitViewport({ x: 0, y: 0, zoom: 1 });
    const expected: Array<[string, number, number]> = [
      ["N0", 120, 100],
      ["N1", 340, 100],
      ["N2", 560, 100],
      ["N3", 780, 100],
      ["N4", 120, 220],
    ];
    for (const [id, x, y] of expected) await waitNodeAt(id, x, y);

    await sleep(NO_WRITE_WAIT);
    expect(fs.existsSync(layoutPath(run)), "layout.json must not be created on load").toBe(false);
    expect(puts, "no PUT /layout before a user action").toHaveLength(0);
    expect(screen.getByTestId("layout-status").getAttribute("data-status")).toBe("idle");
  });

  it("falls back to automatic layout for invalid layout.json variants and never rewrites them", async () => {
    const common = { viewport: { x: 10, y: 20, zoom: 1.5 } };
    const fileNodes = {
      N0: { x: 300, y: 210 },
      N1: { x: 500, y: 260 },
      N2: { x: 700, y: 310 },
    };
    const scenarios: Array<[string, string]> = [
      ["se-ui-50b-bad-json-", "{ not valid json\n"],
      [
        "se-ui-50b-nonnumeric-",
        `${JSON.stringify({ ...common, nodes: { N0: { x: "300", y: 210 }, N1: { x: 500, y: 260 } } })}\n`,
      ],
      [
        "se-ui-50b-zoom-high-",
        `${JSON.stringify({ viewport: { x: 10, y: 20, zoom: 5 }, nodes: fileNodes })}\n`,
      ],
      [
        "se-ui-50b-zoom-low-",
        `${JSON.stringify({ viewport: { x: 10, y: 20, zoom: 0.05 }, nodes: fileNodes })}\n`,
      ],
      [
        "se-ui-50b-bad-viewport-",
        `${JSON.stringify({ viewport: { x: "oops", y: 0, zoom: 1 }, nodes: fileNodes })}\n`,
      ],
    ];
    for (const [prefix, content] of scenarios) {
      await assertInvalidLayoutFallsBack(prefix, content);
    }
  });

  it("applies a valid viewport and known node coordinates without auto-saving", async () => {
    const run = setupOpenRun("se-ui-50b-valid-");
    writeCommon(
      run,
      graphDoc([
        { id: "N0", type: "start" },
        { id: "N1", type: "execute" },
        { id: "N2", type: "end" },
      ]),
    );
    const raw = `${JSON.stringify(
      {
        viewport: { x: 35, y: -12, zoom: 2 },
        nodes: {
          N0: { x: 300, y: 210 },
          N1: { x: 500, y: 260 },
          N2: { x: 700, y: 310 },
        },
      },
      null,
      2,
    )}\n`;
    writeText(layoutPath(run), raw);
    const puts = stubFetch();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitLayoutStatus("idle");
    await waitViewport({ x: 35, y: -12, zoom: 2 });
    const viewport = screen.getByTestId("viewport");
    expect(viewport.tagName.toLowerCase()).toBe("g");
    await waitNodeAt("N0", 300, 210);
    await waitNodeAt("N1", 500, 260);
    await waitNodeAt("N2", 700, 310);
    expect(viewport.contains(screen.getByTestId("graph-node-N0"))).toBe(true);

    await sleep(NO_WRITE_WAIT);
    expect(fs.readFileSync(layoutPath(run), "utf8")).toBe(raw);
    expect(puts).toHaveLength(0);
  });

  it("auto-lays out nodes missing coordinates, ignores unknown IDs and drops them on save", async () => {
    const run = setupOpenRun("se-ui-50b-partial-");
    writeCommon(
      run,
      graphDoc([
        { id: "N0", type: "start" },
        { id: "N1", type: "execute" },
        { id: "N2", type: "end" },
      ]),
    );
    writeText(
      layoutPath(run),
      `${JSON.stringify({
        viewport: { x: 5, y: 6, zoom: 1 },
        nodes: {
          N0: { x: 300, y: 210 },
          N2: { x: 700, y: 310 },
          GHOST: { x: 50, y: 60 },
        },
      })}\n`,
    );
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitViewport({ x: 5, y: 6, zoom: 1 });
    await waitNodeAt("N0", 300, 210);
    await waitNodeAt("N1", 340, 100);
    await waitNodeAt("N2", 700, 310);
    expect(screen.queryByTestId("graph-node-GHOST")).toBeNull();
    expect(screen.queryAllByTestId(/^graph-node-/).map((el) => el.getAttribute("data-testid"))).toEqual([
      "graph-node-N0",
      "graph-node-N1",
      "graph-node-N2",
    ]);

    await dragNode("N0", { clientX: 100, clientY: 100 }, [
      { clientX: 110, clientY: 115 },
      { clientX: 120, clientY: 130 },
    ]);
    await waitNodeAt("N0", 320, 240);
    await waitLayoutStatus("saved");
    const written = await waitLayoutFile(run, (layout) => {
      expect(Object.keys(layout).sort()).toEqual(["nodes", "viewport"]);
      expect(Object.keys(layout.nodes).sort()).toEqual(["N0", "N1", "N2"]);
      expect(layout.nodes.N0.x).toBeCloseTo(320, 5);
      expect(layout.nodes.N0.y).toBeCloseTo(240, 5);
      expect(layout.nodes.N1.x).toBeCloseTo(340, 5);
      expect(layout.nodes.N1.y).toBeCloseTo(100, 5);
      expect(layout.nodes.N2.x).toBeCloseTo(700, 5);
      expect(layout.nodes.N2.y).toBeCloseTo(310, 5);
      expect(layout.viewport).toEqual({ x: 5, y: 6, zoom: 1 });
    });
    expect("GHOST" in written.nodes).toBe(false);
  });
});

describe("drag, zoom and geometry updates", () => {
  it("moves a dragged node by the client delta at zoom 1 and saves a 204 snapshot", async () => {
    const run = setupOpenRun("se-ui-50b-drag-zoom1-");
    writeCommon(run, graphDoc([{ id: "N0", type: "start" }, { id: "N1", type: "end" }]));
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitLayoutStatus("idle");
    await waitNodeAt("N0", 120, 100);
    await waitNodeAt("N1", 340, 100);
    await dragNode("N0", { clientX: 100, clientY: 100 }, [
      { clientX: 150, clientY: 120 },
      { clientX: 200, clientY: 140 },
    ]);
    await waitNodeAt("N0", 220, 140);
    await waitNodeAt("N1", 340, 100);
    await waitLayoutStatus("saved");
    await waitLayoutFile(run, (layout) => {
      expect(layout).toEqual({
        viewport: { x: 0, y: 0, zoom: 1 },
        nodes: { N0: { x: 220, y: 140 }, N1: { x: 340, y: 100 } },
      });
    });
  });

  it("divides the drag delta by viewport zoom (zoom 2 moves 100px client by 50)", async () => {
    const run = setupOpenRun("se-ui-50b-drag-zoom2-");
    writeCommon(run, graphDoc([{ id: "N0", type: "start" }, { id: "N1", type: "end" }]));
    writeText(
      layoutPath(run),
      `${JSON.stringify({
        viewport: { x: 10, y: 20, zoom: 2 },
        nodes: { N0: { x: 300, y: 200 }, N1: { x: 600, y: 200 } },
      })}\n`,
    );
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitViewport({ x: 10, y: 20, zoom: 2 });
    await waitNodeAt("N0", 300, 200);
    await dragNode("N0", { clientX: 100, clientY: 100 }, [
      { clientX: 150, clientY: 120 },
      { clientX: 200, clientY: 140 },
    ]);
    await waitNodeAt("N0", 350, 220);
    await waitViewport({ x: 10, y: 20, zoom: 2 });
    await waitLayoutStatus("saved");
    await waitLayoutFile(run, (layout) => {
      expect(layout).toEqual({
        viewport: { x: 10, y: 20, zoom: 2 },
        nodes: { N0: { x: 350, y: 220 }, N1: { x: 600, y: 200 } },
      });
    });
  });

  it("recomputes ports, convergences and edges after dragging nodes", async () => {
    const run = setupOpenRun("se-ui-50b-geometry-");
    writeCommon(
      run,
      graphDoc(
        [
          { id: "A", type: "start" },
          { id: "B", type: "start" },
          { id: "T", type: "review" },
        ],
        [
          { from: "A", to: "T" },
          { from: "B", to: "T" },
        ],
      ),
    );
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitNodeAt("A", 120, 100);
    await waitNodeAt("T", 560, 100);
    await waitPointAt("port-T-left", 480, 100);
    await waitPointAt("converge-T-left", 456, 100);
    await waitSolid("solid-T-left", 456, 100, 480, 100);
    await waitPathEnd("edge-A->T", 456, 100);
    await waitPathEnd("edge-B->T", 456, 100);

    // 拖 A 下移 200：来源 y=[300,100] → 中位数 200，端口不动、汇入点重算。
    await dragNode("A", { clientX: 100, clientY: 100 }, [
      { clientX: 100, clientY: 200 },
      { clientX: 100, clientY: 300 },
    ]);
    await waitNodeAt("A", 120, 300);
    await waitPointAt("port-T-left", 480, 100);
    await waitPointAt("converge-T-left", 456, 200);
    await waitSolid("solid-T-left", 456, 200, 480, 100);
    await waitPathEnd("edge-A->T", 456, 200);
    await waitPathEnd("edge-B->T", 456, 200);

    // 拖 T 右移 100：端口与汇入点整体右移，仍在左侧。
    await dragNode("T", { clientX: 100, clientY: 100 }, [
      { clientX: 150, clientY: 100 },
      { clientX: 200, clientY: 100 },
    ]);
    await waitNodeAt("T", 660, 100);
    await waitPointAt("port-T-left", 580, 100);
    await waitPointAt("converge-T-left", 556, 200);
    await waitSolid("solid-T-left", 556, 200, 580, 100);
    await waitPathEnd("edge-A->T", 556, 200);
    await waitPathEnd("edge-B->T", 556, 200);
    expect(screen.queryByTestId("port-T-right")).toBeNull();
    expect(screen.queryByTestId("converge-T-right")).toBeNull();
  });

  it("zooms monotonically within 0.1..4, resets view and saves both zoom and reset", async () => {
    const run = setupOpenRun("se-ui-50b-zoom-");
    writeCommon(run, graphDoc([{ id: "N0", type: "start" }, { id: "N1", type: "end" }]));
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitLayoutStatus("idle");
    await waitNodeAt("N0", 120, 100);
    await waitViewport({ x: 0, y: 0, zoom: 1 });

    let z1 = 1;
    fireEvent.click(screen.getByTestId("zoom-in"));
    await waitFor(
      () => {
        const zoom = readViewport().zoom;
        expect(zoom).toBeGreaterThan(1);
        z1 = zoom;
      },
      { timeout: WAIT },
    );
    let z2 = z1;
    fireEvent.click(screen.getByTestId("zoom-in"));
    await waitFor(
      () => {
        const zoom = readViewport().zoom;
        expect(zoom).toBeGreaterThan(z1);
        z2 = zoom;
      },
      { timeout: WAIT },
    );
    fireEvent.click(screen.getByTestId("zoom-out"));
    await waitFor(() => expect(readViewport().zoom).toBeLessThan(z2), { timeout: WAIT });

    // 连续缩放夹紧在 4 与 0.1，并结合磁盘验证缩放保存与 data-viewport-* 一致。
    for (let index = 0; index < 200; index += 1) fireEvent.click(screen.getByTestId("zoom-in"));
    await waitViewport({ zoom: 4 });
    const high = await waitLayoutFile(run, (layout) => {
      expect(layout.viewport.zoom).toBeCloseTo(4, 5);
      expect(layout.viewport.zoom).toBeLessThanOrEqual(4);
    });
    expect(readViewport()).toEqual({
      x: high.viewport.x,
      y: high.viewport.y,
      zoom: high.viewport.zoom,
    });
    await waitLayoutStatus("saved");

    for (let index = 0; index < 200; index += 1) fireEvent.click(screen.getByTestId("zoom-out"));
    await waitViewport({ zoom: 0.1 });
    const low = await waitLayoutFile(run, (layout) => {
      expect(layout.viewport.zoom).toBeCloseTo(0.1, 5);
      expect(layout.viewport.zoom).toBeGreaterThanOrEqual(0.1);
    });
    expect(readViewport()).toEqual({
      x: low.viewport.x,
      y: low.viewport.y,
      zoom: low.viewport.zoom,
    });

    fireEvent.click(screen.getByTestId("reset-view"));
    await waitViewport({ x: 0, y: 0, zoom: 1 });
    const reset = await waitLayoutFile(run, (layout) => {
      expect(layout.viewport).toEqual({ x: 0, y: 0, zoom: 1 });
      expect(layout.nodes.N0).toEqual({ x: 120, y: 100 });
      expect(layout.nodes.N1).toEqual({ x: 340, y: 100 });
    });
    expect(readViewport()).toEqual(reset.viewport);
    await waitLayoutStatus("saved");
  });

  it("debounces 300ms into a single full PUT whose body has only viewport and graph nodes", async () => {
    const run = setupOpenRun("se-ui-50b-debounce-");
    writeCommon(
      run,
      graphDoc([
        { id: "N0", type: "start" },
        { id: "N1", type: "execute" },
        { id: "N2", type: "end" },
      ]),
    );
    writeText(
      layoutPath(run),
      `${JSON.stringify({
        viewport: { x: 1, y: 2, zoom: 1 },
        nodes: {
          N0: { x: 300, y: 200 },
          N1: { x: 400, y: 200 },
          N2: { x: 500, y: 200 },
          GHOST: { x: 50, y: 60 },
        },
      })}\n`,
    );
    const puts = stubFetch();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitViewport({ x: 1, y: 2, zoom: 1 });
    await waitNodeAt("N0", 300, 200);
    await waitNodeAt("N1", 400, 200);
    await waitNodeAt("N2", 500, 200);

    const moves = [
      { clientX: 110, clientY: 100 },
      { clientX: 120, clientY: 100 },
    ];
    await dragNode("N0", { clientX: 100, clientY: 100 }, moves);
    await dragNode("N1", { clientX: 100, clientY: 100 }, moves);
    await dragNode("N2", { clientX: 100, clientY: 100 }, moves);
    await waitNodeAt("N0", 320, 200);
    await waitNodeAt("N1", 420, 200);
    await waitNodeAt("N2", 520, 200);
    await waitLayoutStatus("saved");
    await waitFor(() => expect(puts.length).toBeGreaterThanOrEqual(1), { timeout: WAIT });
    await sleep(350);
    expect(puts, "multiple changes inside 300ms debounce must yield one PUT").toHaveLength(1);
    expect(puts[0].status).toBe(204);

    const body = puts[0].body as LayoutShape;
    expect(Object.keys(body).sort()).toEqual(["nodes", "viewport"]);
    expect(body.viewport).toEqual({ x: 1, y: 2, zoom: 1 });
    expect(Object.keys(body.nodes).sort()).toEqual(["N0", "N1", "N2"]);
    expect(body.nodes).toEqual({
      N0: { x: 320, y: 200 },
      N1: { x: 420, y: 200 },
      N2: { x: 520, y: 200 },
    });
    expect("GHOST" in body.nodes).toBe(false);
    const disk = await waitLayoutFile(run, (layout) => expect(layout).toEqual(body));
    expect(disk).toEqual(body);
  });
});

describe("save failure handling and isolation", () => {
  it("reports 布局未保存 and keeps memory coordinates for 400, real 409 and real 500", async () => {
    // 400：仅拦截 PUT /layout，其余请求仍走真实 server。
    await exerciseSaveFailure({
      prefix: "se-ui-50b-400-",
      prepareRun: () => {},
      stubPut: () => {
        stubFetch({
          putResponse: () =>
            fakeJsonResponse(400, {
              ok: false,
              error: { code: "INVALID_BODY", message: "layout does not match spec-ui §6" },
            }),
        });
      },
    });
    // 409：真实写 manifest.json.sealed_at，由真实 page server 返回 RUN_SEALED。
    await exerciseSaveFailure({
      prefix: "se-ui-50b-409-",
      prepareRun: (run) => {
        writeJson(path.join(run.runDir, "manifest.json"), {
          run_id: run.runId,
          sealed_at: "2026-12-19T10:00:00Z",
        });
      },
    });
    // 500：破坏 manifest.json 让真实 server 的写前门返回 500 MANIFEST_UNREADABLE。
    await exerciseSaveFailure({
      prefix: "se-ui-50b-500-",
      prepareRun: (run) => {
        writeText(path.join(run.runDir, "manifest.json"), "{ broken manifest\n");
      },
    });
  });

  it("never writes localStorage and keeps graph.json byte-identical across drag, zoom, reset and saves", async () => {
    const run = setupOpenRun("se-ui-50b-isolation-");
    const graphPath = path.join(run.runDir, "graph.json");
    writeCommon(
      run,
      graphDoc(
        [{ id: "N0", type: "start" }, { id: "N1", type: "end" }],
        [{ from: "N0", to: "N1" }],
      ),
    );
    const graphBefore = fs.readFileSync(graphPath, "utf8");
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const puts = stubFetch();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitLayoutStatus("idle");
    await waitNodeAt("N0", 120, 100);

    await dragNode("N0", { clientX: 100, clientY: 100 }, [
      { clientX: 120, clientY: 110 },
      { clientX: 140, clientY: 120 },
    ]);
    await waitNodeAt("N0", 160, 120);
    await waitFor(() => expect(puts.length).toBeGreaterThanOrEqual(1), { timeout: WAIT });
    await waitLayoutFile(run, (layout) => {
      expect(layout.nodes.N0).toEqual({ x: 160, y: 120 });
    });
    await waitLayoutStatus("saved");

    fireEvent.click(screen.getByTestId("zoom-in"));
    await waitFor(() => expect(readViewport().zoom).toBeGreaterThan(1), { timeout: WAIT });
    await waitFor(() => expect(puts.length).toBeGreaterThanOrEqual(2), { timeout: WAIT });
    await waitLayoutFile(run, (layout) => {
      expect(layout.viewport.zoom).toBeGreaterThan(1);
    });
    await waitLayoutStatus("saved");

    fireEvent.click(screen.getByTestId("reset-view"));
    await waitViewport({ x: 0, y: 0, zoom: 1 });
    await waitFor(() => expect(puts.length).toBeGreaterThanOrEqual(3), { timeout: WAIT });
    await waitLayoutFile(run, (layout) => {
      expect(layout.viewport).toEqual({ x: 0, y: 0, zoom: 1 });
      expect(layout.nodes.N0).toEqual({ x: 160, y: 120 });
    });
    await waitLayoutStatus("saved");

    expect(setItemSpy, "localStorage.setItem must never be called").not.toHaveBeenCalled();
    expect(fs.readFileSync(graphPath, "utf8")).toBe(graphBefore);
    await sleep(80);
    expect(fs.readFileSync(graphPath, "utf8")).toBe(graphBefore);
  });
});
