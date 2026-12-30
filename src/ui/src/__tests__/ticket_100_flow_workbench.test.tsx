/**
 * #100 flow workbench: phased task sidebar, simplified node graph, detail below
 * the diagram, deep links, and truthful server-side layout writes.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createCapabilityContext, type ModuleContext } from "../core/registry";
import { runModules, workbenchRunModules } from "../modules";
import FlowView from "../modules/flow/FlowView";
import { FlowTaskSidebar, groupPhases, taskStageKey, taskStatusView } from "../modules/flow/FlowWorkspace";
import { parseFlowLocation, resolveSelection, buildFlowModel, type FlowTask } from "../modules/flow/model";
import { projectGraph, projectState, type EnumResult } from "../core/run/index.ts";
import { createStage4Run } from "../test-utils/stage4Fixture";
import type { RunDir } from "../test-utils/harness";
import { createAppService } from "../../server/app-service.ts";

const cleanups: Array<() => void | Promise<void>> = [];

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

function setupRun(options: { sealed?: boolean } = {}): RunDir {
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

async function openServer(run: RunDir): Promise<{ base: string }> {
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
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), base).toString();
    const { signal: _signal, ...requestInit } = init ?? {};
    const headers = new Headers(requestInit.headers);
    headers.set("Cookie", cookie);
    if (requestInit.method === "PUT") headers.set("Origin", base);
    return realFetch(url, { ...requestInit, headers });
  });
  return { base };
}

function openFlow(runId: string, query: string): void {
  window.history.replaceState(null, "", `/runs/${runId}?tab=flow.flow&${query}`);
  render(<FlowView context={context(runId)} />);
}

function knownTask(id: string, phase: string | null, status: EnumResult, deps: string[] = []): FlowTask {
  return { id, title: `任务 ${id}`, phase, kind: null, deps, allowedFiles: [], anchors: [], status, raw: {} };
}

function known(value: string, display: string): EnumResult {
  return { state: "known", value, raw: value, display };
}

describe("flow registration and pure URL/selection contract", () => {
  it("keeps the run aggregate exact and adds flow only to the production run workbench", () => {
    expect(runModules.map((module) => module.id)).toEqual(["run-overview", "evaluation", "evidence"]);
    expect(workbenchRunModules.map((module) => [module.id, module.scope, module.nav?.group])).toEqual([
      ["run-overview", "run", "run"],
      ["evaluation", "run", "run"],
      ["evidence", "run", "run"],
      ["flow", "run", "run"],
      ["usage", "run", "run"],
    ]);
  });

  it("parses legacy ticket/node links and resolves only current-run canonical ids", () => {
    expect(parseFlowLocation("?ticket=T2.2")).toMatchObject({ node: "ticket:T2.2", view: "graph" });
    expect(parseFlowLocation("?node=N_gate&view=tree")).toMatchObject({ node: "N_gate", view: "tree" });
    const model = { nodes: [{ id: "N_gate" }], tasks: [], tickets: [], attempts: [] };
    expect(resolveSelection(model as never, "N_gate")).toMatchObject({ status: "found", canonical: "N_gate", kind: "node" });
    expect(resolveSelection(model as never, "ghost")).toMatchObject({ status: "missing", canonical: null });
  });

  it("renders authoritative task status as visible text", () => {
    const graph = projectGraph({
      workflow: { nodes: [{ id: "N_gate", type: "gate", label: "Gate" }], edges: [] },
      tasks: [],
    });
    const state = projectState({ tasks: [{ id: "N_gate", status: "RUNNING" }], tickets: [] });
    const model = buildFlowModel(graph, state);
    expect(model.nodeStatuses.N_gate).toEqual({ text: "运行中（RUNNING）", known: true });
  });
});

describe("flow task sidebar", () => {
  const tasks: FlowTask[] = [
    knownTask("T1.2", "2", known("DONE", "完成"), ["T1.1"]),
    knownTask("T1.1", "1", known("DONE", "完成")),
    knownTask("T2.2", "2", known("TODO", "待办")),
    knownTask("T2.1", "1", known("RUNNING", "运行中")),
    knownTask("T3.1", null, known("FAILED", "失败")),
    knownTask("T4.1", "10", known("READY", "就绪")),
    knownTask("P-GOAL", "planning", known("DONE", "完成")),
    knownTask("P-SPEC", "planning", known("TODO", "待办")),
    knownTask("A-1", null, known("BLOCKED", "阻塞")),
  ];

  it("groups by recorded phase even when ids and phases disagree, then unphased last", () => {
    const groups = groupPhases(tasks);
    expect(groups.map((group) => group.phase)).toEqual(["1", "2", "3", "10", "planning", null]);
    expect(groups[0]!.tasks.map((task) => task.id)).toEqual(["T1.1", "T2.1"]);
    expect(groups[1]!.tasks.map((task) => task.id)).toEqual(["T1.2", "T2.2"]);
    expect(groups[4]!.tasks.map((task) => task.id)).toEqual(["P-GOAL", "P-SPEC"]);
    expect(groups[5]!.id).toBe("unphased");
    expect(groups[0]).toMatchObject({ done: 1, known: 2, total: 2 });
    expect(groups[1]).toMatchObject({ done: 1, known: 2, total: 2 });
    expect(taskStageKey(tasks[0]!)).toBe("2");
    expect(taskStageKey(tasks[4]!)).toBe("3");
    expect(taskStageKey(tasks[6]!)).toBe("planning");
    expect(taskStageKey(tasks[8]!)).toBeNull();
    expect(taskStatusView(undefined)).toMatchObject({ known: false, text: "未记录" });
    expect(taskStatusView({ state: "unrecognized", value: null, raw: "WEIRD", display: "未识别" }))
      .toMatchObject({ known: false, text: "未识别（WEIRD）" });
  });

  it("shows a Progress bar, keeps phases with active tasks open and reports task clicks", () => {
    const onSelect = vi.fn();
    render(<FlowTaskSidebar tasks={tasks} selectedTaskId={null} onSelect={onSelect} />);
    const sidebar = screen.getByRole("complementary", { name: "分阶段任务" });
    expect(within(sidebar).getByText("Progress")).toBeInTheDocument();
    expect(within(sidebar).getByText("33%")).toBeInTheDocument();
    expect(within(sidebar).getByRole("progressbar", { name: "任务完成进度" })).toHaveAttribute("aria-valuenow", "33");
    expect(within(sidebar).getByText(/3 \/ 9 任务/)).toBeInTheDocument();

    const phase1 = sidebar.querySelector('[data-phase="1"]') as HTMLElement;
    expect(within(phase1).getByRole("button", { name: /Phase 1/ })).toHaveAttribute("aria-expanded", "true");
    expect(within(phase1).getByRole("button", { name: /T2\.1/ })).toBeInTheDocument();
    const phase2 = sidebar.querySelector('[data-phase="2"]') as HTMLElement;
    const phase2Toggle = within(phase2).getByRole("button", { name: /Phase 2/ });
    expect(phase2Toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(phase2).queryByRole("button", { name: /T1\.2/ })).toBeNull();

    fireEvent.click(phase2Toggle);
    expect(phase2Toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(within(phase2).getByRole("button", { name: /T1\.2/ }));
    expect(onSelect).toHaveBeenCalledWith("T1.2");
    expect(within(phase2).getAllByText("完成").length).toBeGreaterThan(0);

    fireEvent.click(phase2Toggle);
    expect(phase2Toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("reveals the phase that contains a task selected from outside the sidebar", () => {
    const { rerender } = render(<FlowTaskSidebar tasks={tasks} selectedTaskId={null} onSelect={() => {}} />);
    const sidebar = screen.getByRole("complementary", { name: "分阶段任务" });
    expect(sidebar.querySelector('[data-phase="2"]')).toHaveClass("is-collapsed");
    rerender(<FlowTaskSidebar tasks={tasks} selectedTaskId="T1.2" onSelect={() => {}} />);
    expect(sidebar.querySelector('[data-phase="2"]')).not.toHaveClass("is-collapsed");
    expect(within(sidebar).getByRole("button", { name: /T1\.2/ })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("flow page with the real local service", () => {
  it("renders the phased sidebar beside a simplified graph without the old inspector or view controls", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "node=N_gate");
    expect(await screen.findByRole("button", { name: /节点 Gate，状态/ })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^节点 / })).toHaveLength(8);

    const sidebar = screen.getByRole("complementary", { name: "分阶段任务" });
    expect(within(sidebar).getByText("Progress")).toBeInTheDocument();
    expect(within(sidebar).getByText("25%")).toBeInTheDocument();
    expect(within(sidebar).getByText(/2 \/ 8 任务/)).toBeInTheDocument();
    const phase2 = sidebar.querySelector('[data-phase="coding"]') as HTMLElement;
    expect(phase2).not.toHaveClass("is-collapsed");
    expect(within(phase2).getByRole("button", { name: /Coding/ })).toBeInTheDocument();
    expect(within(phase2).getByRole("button", { name: /T2\.6/ })).toBeInTheDocument();
    const phase1 = sidebar.querySelector('[data-phase="planning"]') as HTMLElement;
    expect(phase1).toHaveClass("is-collapsed");
    expect(within(phase1).getByRole("button", { name: /Planning/ })).toBeInTheDocument();
    expect(within(phase1).queryByRole("button", { name: /T1\.1/ })).toBeNull();

    expect(document.querySelector(".flow-inspector")).toBeNull();
    expect(document.querySelector(".flow-tree-root")).toBeNull();
    expect(screen.queryByRole("button", { name: /适应视图|重置视图|调整排版/ })).toBeNull();
  });

  it("honors a node deep link, highlights the card and shows dependencies and tasks below the diagram", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "node=N_gate");
    const gate = await screen.findByRole("button", { name: /节点 Gate，状态/ });
    await waitFor(() => expect(gate).toHaveAttribute("aria-pressed", "true"));

    const panel = screen.getByRole("region", { name: "节点编排" });
    const frame = panel.querySelector(".flow-graph-frame") as HTMLElement;
    const detail = panel.querySelector(".flow-detail") as HTMLElement;
    expect(detail).not.toBeNull();
    const children = Array.from(panel.children);
    expect(children.indexOf(detail)).toBeGreaterThan(children.indexOf(frame));
    expect(detail.querySelector("h2")?.textContent).toContain("Gate");

    const deps = detail.querySelector('[data-detail-block="dependencies"]') as HTMLElement;
    expect(within(deps).getByText("依赖")).toBeInTheDocument();
    expect(within(deps).getByRole("button", { name: /Code/ })).toBeInTheDocument();
    expect(within(deps).getByRole("button", { name: /Plan/ })).toBeInTheDocument();
    expect(within(deps).getByText("ready")).toBeInTheDocument();

    const related = detail.querySelector('[data-detail-block="tasks"]') as HTMLElement;
    expect(within(related).getByText("对应任务")).toBeInTheDocument();
    expect(within(related).getByRole("button", { name: /T2\.2/ })).toBeInTheDocument();

    fireEvent.click(within(deps).getByRole("button", { name: /Code/ }));
    await waitFor(() => {
      expect(new URL(window.location.href).searchParams.get("node")).toBe("N_code");
      expect(screen.getByRole("button", { name: /节点 Code，状态/ })).toHaveAttribute("aria-pressed", "true");
    });
    expect((panel.querySelector(".flow-detail h2") as HTMLElement).textContent).toContain("Code");
    expect(within(panel.querySelector(".flow-detail") as HTMLElement).getByText("Fix")).toBeInTheDocument();
  });

  it("maps a deep link to a folded decision onto its visible card", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "node=N_dec");
    const review = await screen.findByRole("button", { name: /节点 Review，状态/ });
    await waitFor(() => expect(review).toHaveAttribute("aria-pressed", "true"));
    const detail = document.querySelector(".flow-detail") as HTMLElement;
    expect(detail.querySelector("h2")?.textContent).toContain("Review");
    const deps = detail.querySelector('[data-detail-block="dependencies"]') as HTMLElement;
    expect(within(deps).getByRole("button", { name: /Gate/ })).toBeInTheDocument();
    expect(within(deps).getByText("pass")).toBeInTheDocument();
    expect(document.querySelector('[data-edge-from="N_review"][data-edge-to="N_code"][data-edge-condition="revise"]')).not.toBeNull();
  });

  it("opens task detail below the diagram, expands its phase and lets the execution node be selected", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "node=T1.1");
    const detail = await waitFor(() => {
      const node = document.querySelector('.flow-detail[data-detail-kind="task"]') as HTMLElement | null;
      if (node === null) throw new Error("task detail not rendered yet");
      return node;
    });
    const sidebar = screen.getByRole("complementary", { name: "分阶段任务" });
    expect(sidebar.querySelector('[data-phase="planning"]')).not.toHaveClass("is-collapsed");
    expect(within(sidebar).getByRole("button", { name: /T1\.1/ })).toHaveAttribute("aria-pressed", "true");
    expect(detail.dataset.detailId).toBe("T1.1");
    expect(detail.querySelector(".flow-detail-eyebrow")?.textContent).toContain("Planning");

    const nodesBlock = detail.querySelector('[data-detail-block="nodes"]') as HTMLElement;
    const nodeChip = within(nodesBlock).getByRole("button", { name: /Plan/ });
    fireEvent.click(nodeChip);
    await waitFor(() => {
      expect(new URL(window.location.href).searchParams.get("node")).toBe("N_plan");
      expect(screen.getByRole("button", { name: /节点 Plan，状态/ })).toHaveAttribute("aria-pressed", "true");
    });
    const nodeDetail = document.querySelector('.flow-detail[data-detail-kind="node"]') as HTMLElement;
    expect(nodeDetail.querySelector("h2")?.textContent).toContain("Plan");
  });

  it("reports a missing reference explicitly without selecting a fallback object", async () => {
    const run = setupRun();
    await openServer(run);
    openFlow(run.runId, "node=not-in-this-run");
    const missing = await waitFor(() => {
      const node = document.querySelector('.flow-detail[data-detail-kind="missing"]') as HTMLElement | null;
      if (node === null) throw new Error("missing detail not rendered yet");
      return node;
    });
    expect(within(missing).getByText(/not-in-this-run/)).toBeInTheDocument();
    expect(document.querySelectorAll(".flow-node.is-selected")).toHaveLength(0);
  });

  it("keeps layout.json untouched when nodes are only selected, and rejects a layout write when manifest.json is corrupt", async () => {
    const run = setupRun();
    const { base } = await openServer(run);
    const layoutPath = path.join(run.runDir, "layout.json");
    const before = fs.readFileSync(layoutPath, "utf8");
    openFlow(run.runId, "node=N_gate");
    await screen.findByRole("button", { name: /节点 Gate，状态/ });
    fireEvent.click(screen.getByRole("button", { name: /节点 Plan，状态/ }));
    await waitFor(() => expect(new URL(window.location.href).searchParams.get("node")).toBe("N_plan"));
    expect(fs.readFileSync(layoutPath, "utf8")).toBe(before);

    fs.writeFileSync(path.join(run.runDir, "manifest.json"), "{broken", "utf8");
    const response = await fetch(`${base}/api/runs/${run.runId}/layout`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ viewport: { x: 0, y: 0, zoom: 1 }, nodes: {} }),
    });
    expect(response.ok).toBe(false);
    expect(response.status).toBe(500);
    expect(fs.readFileSync(layoutPath, "utf8")).toBe(before);
  });
});
