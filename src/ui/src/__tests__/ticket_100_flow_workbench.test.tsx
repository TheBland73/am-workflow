/**
 * #100 flow workbench: real page-server reads/writes, deep links, keyboard tree,
 * read-only seal behavior, and truthful layout save states.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createCapabilityContext, type ModuleContext } from "../core/registry";
import { builtInModules, runModules, workbenchRunModules } from "../modules";
import FlowView from "../modules/flow/FlowView";
import { GraphCanvas } from "../modules/flow/GraphCanvas";
import { TreeView } from "../modules/flow/TreeView";
import { buildFlowModel, buildInspector, parseFlowLocation, resolveSelection } from "../modules/flow/model";
import { projectGraph, projectState } from "../core/run/index.ts";
import { STAGE4_IDS, createStage4Run } from "../test-utils/stage4Fixture";
import type { RunDir } from "../test-utils/harness";
import { createAppService } from "../../server/app-service.ts";

const cleanups: Array<() => void | Promise<void>> = [];
const RUN = "20260101T000000000000Z-uitest";

afterEach(async () => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
});

function context(runId: string): ModuleContext {
  return {
    location: { moduleId: "flow", viewId: "flow.flow", runId },
    capabilities: createCapabilityContext(["run:read", "run:layout:write"]),
  } as unknown as ModuleContext;
}

function setupRun(options: { sealed?: boolean; interceptPut?: () => boolean } = {}) {
  const run: RunDir = createStage4Run("se-flow-100-");
  cleanups.push(run.cleanup);
  if (options.sealed === true) {
    const manifestPath = path.join(run.runDir, "manifest.json");
    const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8")) as Record<string, unknown>;
    manifest.sealed_at = "2026-12-22T12:00:00Z";
    fs.writeFileSync(manifestPath, JSON.stringify(manifest), "utf8");
  }
  return run;
}

async function openServer(run: RunDir, interceptPut?: () => boolean): Promise<{ base: string; puts: Array<Record<string, unknown>> }> {
  const service = createAppService({
    appInfo: { name: "flow-test", version: "0.0.0", platform: "win32" },
    runsDir: run.runsDir,
    assetsDir: path.join(run.runsDir, "dist"),
    secureCookies: false,
  });
  const server = await service.start();
  cleanups.push(() => service.close());
  const base = server.origin;
  const realFetch = globalThis.fetch.bind(globalThis);
  const boot = await realFetch(server.bootstrapUrl, { redirect: "manual" });
  const cookie = boot.headers.get("set-cookie")?.split(";")[0];
  if (cookie === undefined) throw new Error("local app service did not issue a session cookie");
  await boot.text();
  const puts: Array<Record<string, unknown>> = [];
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), base).toString();
    if (init?.method === "PUT") {
      if (interceptPut?.() === true) {
        return Promise.resolve(new Response(JSON.stringify({ ok: false, error: { code: "WRITE_FAILED", message: "磁盘暂时不可写" } }), {
          status: 503, headers: { "content-type": "application/json" },
        }));
      }
      puts.push(JSON.parse(String(init.body)) as Record<string, unknown>);
    }
    // jsdom's AbortSignal is not accepted by Node's undici fetch; this fixture only
    // exercises successful requests and explicit failures, so omit the signal.
    const { signal: _signal, ...requestInit } = init ?? {};
    const headers = new Headers(requestInit.headers);
    headers.set("Cookie", cookie);
    if (requestInit.method === "PUT") headers.set("Origin", base);
    return realFetch(url, { ...requestInit, headers });
  });
  return { base, puts };
}

function openFlow(runId: string, query: string): void {
  window.history.replaceState(null, "", `/runs/${runId}?tab=flow.flow&${query}`);
  render(<FlowView context={context(runId)} />);
}

function pointerCapturePolyfill(): void {
  const proto = Element.prototype as Element & {
    setPointerCapture?: (id: number) => void;
    releasePointerCapture?: (id: number) => void;
    hasPointerCapture?: (id: number) => boolean;
  };
  const held = new Set<number>();
  proto.setPointerCapture = (id: number) => { held.add(id); };
  proto.releasePointerCapture = (id: number) => { held.delete(id); };
  proto.hasPointerCapture = (id: number) => held.has(id);
}

function drag(node: Element, fromX = 20, toX = 70): void {
  fireEvent.pointerDown(node, { button: 0, pointerId: 7, clientX: fromX, clientY: 30 });
  fireEvent.pointerMove(node, { button: 0, pointerId: 7, clientX: toX, clientY: 55 });
  fireEvent.pointerUp(node, { button: 0, pointerId: 7, clientX: toX, clientY: 55 });
}

describe("#100 flow registration and pure URL/selection contract", () => {
  it("keeps the historical aggregates exact and adds flow only to the production run workbench", () => {
    expect(builtInModules.map((module) => module.id)).toEqual(["sample-alpha", "sample-beta"]);
    expect(runModules.map((module) => module.id)).toEqual(["run-overview", "evaluation", "evidence"]);
    expect(workbenchRunModules.map((module) => [module.id, module.scope, module.nav?.group])).toEqual([
      ["run-overview", "run", "run"],
      ["evaluation", "run", "run"],
      ["evidence", "run", "run"],
      ["flow", "run", "run"],
    ]);
  });

  it("parses legacy ticket/node links and resolves only current-run canonical ids", () => {
    expect(parseFlowLocation("?ticket=T2.2")).toMatchObject({ node: "ticket:T2.2", view: "graph" });
    expect(parseFlowLocation("?node=N_gate&view=tree")).toMatchObject({ node: "N_gate", view: "tree" });
    const model = { nodes: [{ id: "N_gate" }], tasks: [], tickets: [], attempts: [] };
    expect(resolveSelection(model as never, "N_gate")).toMatchObject({ status: "found", canonical: "N_gate", kind: "node" });
    expect(resolveSelection(model as never, "ghost")).toMatchObject({ status: "missing", canonical: null });
  });

  it("renders authoritative task status as visible text and accessible node state", () => {
    const graph = projectGraph({
      workflow: { nodes: [{ id: "N_gate", type: "gate", label: "Gate" }], edges: [] },
      tasks: [],
    });
    const state = projectState({ tasks: [{ id: "N_gate", status: "RUNNING" }], tickets: [] });
    const model = buildFlowModel(graph, state);
    expect(model.nodeStatuses.N_gate).toEqual({ text: "运行中（RUNNING）", known: true });
    render(<GraphCanvas model={model} positions={{}} selectedId={null} onSelect={() => {}} onMoveNode={() => {}} />);
    const node = screen.getByRole("button", { name: /节点 N_gate.*状态 运行中（RUNNING）/ });
    expect(within(node).getByText("状态：运行中（RUNNING）")).toBeInTheDocument();
  });

  it("keeps a visible original type for task, ticket and attempt inspector selections", () => {
    const graph = projectGraph({
      workflow: { nodes: [{ id: "N_gate", type: "gate", label: "Gate" }], edges: [] },
      tasks: [{ id: "T2.2", phase: "coding", kind: "coding", deps: [], allowed_files: [] }],
    });
    const state = projectState({
      tasks: [{
        id: "T2.2", status: "RUNNING",
        attempts: [{ attempt_no: 1, entry_node: "N_gate", ticket_ids: ["T2.2-a1-N_code"] }],
      }],
      tickets: [{
        id: "T2.2-a1-N_code", task_id: "T2.2", attempt_no: 1, node_id: "N_gate",
        kind: "coding", status: "RUNNING",
      }],
    });
    const model = buildFlowModel(graph, state);
    expect(buildInspector(model, state, "T2.2", "run-1")).toMatchObject({
      status: "found", kind: "task", typeRaw: "task", taskId: "T2.2", statusText: "运行中（RUNNING）",
    });
    expect(buildInspector(model, state, "ticket:T2.2-a1-N_code", "run-1")).toMatchObject({
      status: "found", kind: "ticket", typeRaw: "ticket",
    });
    expect(buildInspector(model, state, "attempt:T2.2:1:0", "run-1")).toMatchObject({
      status: "found", kind: "attempt", typeRaw: "attempt",
    });
  });
});

describe("#100 flow UI with the real local service", () => {
  it("renders authoritative graph data, honors a node deep link, and focuses the inspector", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "view=graph&node=N_gate");
    expect(await screen.findByRole("button", { name: /节点 N_gate/ })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^节点 / })).toHaveLength(9);
    await waitFor(() => expect(screen.getByRole("button", { name: /节点 N_gate/ })).toHaveAttribute("aria-pressed", "true"));
    const inspector = document.querySelector("aside.flow-inspector") as HTMLElement;
    await waitFor(() => expect(document.activeElement).toBe(inspector));
    expect(within(inspector).getByRole("heading", { name: "Gate" })).toBeInTheDocument();
    expect(within(inspector).getByText("N_gate")).toBeInTheDocument();
  });

  it("opens a ticket deep link in the structured tree, reveals its ancestors and never substitutes for an unknown id", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, `view=graph&node=${encodeURIComponent(STAGE4_IDS.runningTicket)}`);
    const tree = await screen.findByRole("tree");
    expect(new URL(window.location.href).searchParams.get("view")).toBe("tree");
    const selected = tree.querySelector('[aria-selected="true"]') as HTMLElement;
    expect(selected).not.toBeNull();
    expect(selected.textContent).toContain(STAGE4_IDS.runningTicket);
    expect(selected.closest("[hidden]")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(document.querySelector("aside.flow-inspector")));
  });

  it("preserves an explicit tree view with a selected graph node across refresh", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "view=tree&node=N_gate");
    const tree = await screen.findByRole("tree");
    await waitFor(() => {
      expect(new URL(window.location.href).searchParams.get("view")).toBe("tree");
      expect(within(document.querySelector("aside.flow-inspector") as HTMLElement).getByRole("heading", { name: "Gate" })).toBeInTheDocument();
    });
    expect(tree).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /节点 N_gate/ })).toBeNull();
  });

  it("reports a missing reference explicitly without selecting a fallback object", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "view=graph&node=not-in-this-run");
    expect(await screen.findByRole("heading", { name: "未找到节点" })).toBeInTheDocument();
    expect(within(document.querySelector("aside.flow-inspector") as HTMLElement).getByText("not-in-this-run")).toBeInTheDocument();
    expect(document.querySelectorAll('[aria-selected="true"], [aria-pressed="true"].flow-node')).toHaveLength(0);
  });

  it("saves only the presentation layout after a node drag and retries a failed write explicitly", async () => {
    pointerCapturePolyfill();
    const run = setupRun();
    let failFirst = true;
    const { puts } = await openServer(run, () => {
      if (!failFirst) return false;
      failFirst = false;
      return true;
    });
    const before = fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8");
    openFlow(run.runId, "view=graph&node=N_gate");
    const node = await screen.findByRole("button", { name: /节点 N_gate/ });
    drag(node);
    expect(await screen.findByRole("button", { name: "重试保存布局" })).toBeInTheDocument();
    expect(screen.getByText(/布局未保存/)).toBeInTheDocument();
    expect(fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8")).toBe(before);
    fireEvent.click(screen.getByRole("button", { name: "重试保存布局" }));
    await waitFor(() => expect(screen.getByText("布局：已保存")).toBeInTheDocument());
    expect(puts).toHaveLength(1);
    expect(Object.keys(puts[0]!).sort()).toEqual(["nodes", "viewport"]);
    const saved = JSON.parse(fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8")) as {
      viewport: Record<string, number>; nodes: Record<string, { x: number; y: number }>;
    };
    expect(Object.keys(saved).sort()).toEqual(["nodes", "viewport"]);
    expect(Object.keys(saved.nodes)).toHaveLength(9);
    expect(saved.nodes).toHaveProperty("N_gate");
    expect(saved.nodes.N_gate!.x).toBeGreaterThan(0);
  });

  it("a sealed run is visibly read-only and a drag never writes layout.json", async () => {
    pointerCapturePolyfill();
    const run = setupRun({ sealed: true });
    const { puts } = await openServer(run);
    const before = fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8");
    openFlow(run.runId, "view=graph&node=N_gate");
    const node = await screen.findByRole("button", { name: /节点 N_gate/ });
    expect(screen.getByText(/封存只读：节点拖动与布局保存已停用/)).toBeInTheDocument();
    drag(node);
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(puts).toHaveLength(0);
    expect(fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8")).toBe(before);
    expect(screen.queryByText("布局：已保存")).toBeNull();
  });

  it("refuses a server-side layout write when manifest.json is corrupt", async () => {
    const run = setupRun();
    const { base } = await openServer(run);
    const before = fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8");
    fs.writeFileSync(path.join(run.runDir, "manifest.json"), "{broken", "utf8");
    const response = await fetch(`${base}/api/runs/${run.runId}/layout`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: {} }),
    });
    expect(response.ok).toBe(false);
    expect(response.status).toBe(500);
    expect(fs.readFileSync(path.join(run.runDir, "layout.json"), "utf8")).toBe(before);
  });
});

describe("#100 structured tree keyboard interaction and shared selection", () => {
  it("uses one roving tab stop, supports arrow/Home/End/Enter, and expands ancestors for a selected leaf", () => {
    const onSelect = vi.fn();
    const tree = [{
      id: "group:tasks", label: "任务", children: [{
        id: "task:T1", label: "T1", selectId: "T1", children: [{
          id: "ticket:T1-a1", label: "票 T1-a1", selectId: "T1-a1", children: [
            { id: "attempt:T1-a1:1", label: "尝试 1", selectId: "T1-a1#1", children: [] },
          ],
        }],
      }],
    }];
    const { rerender } = render(<TreeView tree={tree} selectedCanonical={null} onSelect={onSelect} />);
    const root = screen.getByRole("tree");
    let rows = within(root).getAllByRole("treeitem");
    expect(rows).toHaveLength(4);
    expect(rows.filter((row) => row.tabIndex === 0)).toHaveLength(1);
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(rows[1]);
    fireEvent.keyDown(rows[1]!, { key: "End" });
    expect(document.activeElement).toBe(rows[3]);
    fireEvent.keyDown(rows[3]!, { key: "Enter" });
    expect(onSelect).toHaveBeenLastCalledWith("T1-a1#1");
    fireEvent.keyDown(rows[3]!, { key: "Home" });
    expect(document.activeElement).toBe(rows[0]);
    fireEvent.keyDown(rows[0]!, { key: "ArrowLeft" });
    expect(within(root).getAllByRole("treeitem")).toHaveLength(1);
    expect(screen.queryByText("尝试 1")).toBeNull();
    rerender(<TreeView tree={tree} selectedCanonical="T1-a1#1" onSelect={onSelect} />);
    rows = within(root).getAllByRole("treeitem");
    expect(rows).toHaveLength(4);
    const selected = root.querySelector('[aria-selected="true"]') as HTMLElement;
    expect(selected.textContent).toContain("尝试 1");
    expect(selected.tabIndex).toBe(0);
    expect(rows.filter((row) => row.tabIndex === 0)).toHaveLength(1);
  });
});
