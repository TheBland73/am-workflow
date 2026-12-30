import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GraphCanvas } from "../modules/flow/GraphCanvas";
import {
  buildFlowDiagram,
  diagramDependencies,
  diagramNodesForTask,
  diagramNodeIdFor,
} from "../modules/flow/diagram";
import { DIAGRAM_NODE_HEIGHT, DIAGRAM_NODE_WIDTH, layoutDiagram } from "../modules/flow/diagramLayout";
import type { FlowDiagram } from "../modules/flow/diagram";
import type { FlowModel, FlowTask, FlowTicket } from "../modules/flow/model";
import type { GraphEdgeView, GraphNodeView } from "../core/run/graph-view";

afterEach(cleanup);

function node(id: string, type: string, label: string = id, role: string | null = null): GraphNodeView {
  return { id, type, typeRaw: type, typeRecognized: true, label, role, ticketKind: null, raw: {} };
}

function edge(from: string, to: string, condition: string | null = null): GraphEdgeView {
  return { from, to, condition, raw: {} };
}

function task(id: string, phase: string | null, title: string = id): FlowTask {
  return {
    id, title, phase, kind: null, deps: [], allowedFiles: [], anchors: [],
    status: { state: "known", value: "DONE", raw: "DONE", display: "完成" }, raw: {},
  };
}

const LANES = ["Discussion", "Goal", "Proposal", "Evaluation", "Requirement", "Spec", "Design", "Test", "Task"];
/** Mirrors the real workflow: nine verify→execute→verify planning lanes, a two-branch spine and two loose nodes. */
function workflowModel(): FlowModel {
  const nodes: GraphNodeView[] = [node("N_start", "start", "Start"), node("N_end", "end", "End")];
  const edges: GraphEdgeView[] = [];
  const tasks: FlowTask[] = [];
  const tickets: FlowTicket[] = [];
  LANES.forEach((lane, index) => {
    const key = `lane-${index}`;
    nodes.push(node(`${key}-pre`, "verify", `${lane} precheck`));
    nodes.push(node(`${key}-exec`, "execute", lane));
    nodes.push(node(`${key}-audit`, "verify", `${lane} audit`));
    edges.push(edge("N_start", `${key}-pre`), edge(`${key}-pre`, `${key}-exec`));
    edges.push(edge(`${key}-exec`, `${key}-audit`), edge(`${key}-audit`, "N_end"));
    const id = `P-${lane.toUpperCase()}`;
    tasks.push(task(id, "planning", `${lane} round`));
    tickets.push({
      id: `ticket-${index}`, taskId: id, attemptNo: 1, nodeId: `${key}-exec`, role: null, executor: null,
      kind: "attempt", status: { state: "known", value: "DONE", raw: "DONE", display: "完成" }, raw: {},
    });
  });
  nodes.push(
    node("N_cv", "verify", "Code check"),
    node("N_code", "execute", "Code", "coder"),
    node("N_caudit", "verify", "Code audit"),
    node("N_tcv", "verify", "Code test check"),
    node("N_code_test", "execute", "Code test", "coder"),
    node("N_gate", "gate", "Gate"),
    node("N_dec1", "decision", "Decide"),
    node("N_review", "review", "Reviewer", "reviewer"),
    node("N_dec2", "decision", "Decide again"),
    node("N_merge", "merge", "Merge"),
    node("N_loose_a", "rework", "Loose A"),
    node("N_loose_b", "rework", "Loose B"),
  );
  edges.push(
    edge("N_start", "N_cv"), edge("N_cv", "N_code"), edge("N_code", "N_caudit"), edge("N_caudit", "N_gate"),
    edge("N_start", "N_tcv"), edge("N_tcv", "N_code_test"), edge("N_code_test", "N_gate"),
    edge("N_gate", "N_dec1"), edge("N_dec1", "N_review", "pass"), edge("N_dec1", "N_end", "fail"),
    edge("N_review", "N_dec2"), edge("N_dec2", "N_merge", "pass"), edge("N_dec2", "N_end", "fail"),
    edge("N_merge", "N_end"),
  );
  return {
    source: "graph", nodes, edges, nodeStatuses: {}, tasks, tickets, attempts: [], tree: [],
    counts: { nodes: nodes.length, edges: edges.length, tasks: tasks.length, tickets: tickets.length, attempts: 0 },
    warnings: [],
  };
}

function diagramOf(model: FlowModel): FlowDiagram {
  return buildFlowDiagram(model);
}

describe("flow diagram projection", () => {
  it("folds verify chains, single-entry decisions, parallel planning siblings and loose nodes", () => {
    const model = workflowModel();
    expect(model.counts.nodes).toBe(41);
    const diagram = diagramOf(model);
    expect(diagram.nodes).toHaveLength(8);
    expect(diagram.edges).toHaveLength(11);
    const labels = diagram.nodes.map((item) => item.label);
    expect(labels).toEqual(expect.arrayContaining(["Start", "End", "Planning", "Code", "Code test", "Gate", "Reviewer", "Merge"]));
    const planning = diagram.nodes.find((item) => item.label === "Planning")!;
    expect(planning.grouped).toBe(true);
    expect(planning.meta).toBe("9 个并行节点");
    expect(planning.taskIds).toEqual(LANES.map((lane) => `P-${lane.toUpperCase()}`));
    expect(planning.rawIds).toContain("lane-0-pre");
    expect(planning.rawIds).toContain("lane-0-audit");
    expect(labels).not.toContain("Decide");
    expect(labels).not.toContain("Loose A");
    expect(labels).not.toContain("Code check");

    const pair = (fromLabel: string, toLabel: string) => {
      const source = diagram.nodes.find((entry) => entry.label === fromLabel)!;
      const target = diagram.nodes.find((entry) => entry.label === toLabel)!;
      return diagram.edges.filter((item) => item.from === source.id && item.to === target.id);
    };
    expect(pair("Gate", "Reviewer").map((item) => item.condition)).toEqual(["pass"]);
    expect(pair("Gate", "End").map((item) => item.condition)).toEqual(["fail"]);
    expect(pair("Reviewer", "End").map((item) => item.condition)).toEqual(["fail"]);
    expect(pair("Reviewer", "Merge").map((item) => item.condition)).toEqual(["pass"]);
    expect(pair("Merge", "End").map((item) => item.condition)).toEqual([null]);
    expect(pair("Start", "Planning")).toHaveLength(1);
    expect(pair("Code", "Gate")).toHaveLength(1);
  });

  it("names a group by its common role when tasks carry no single phase, and keeps edgeless graphs intact", () => {
    const model = workflowModel();
    const diagram = diagramOf({ ...model, tasks: model.tasks.map((item) => ({ ...item, phase: null })) });
    const planning = diagram.nodes.find((item) => item.grouped)!;
    expect(planning.label).toBe("并行节点 ×9");

    const loose = workflowModel();
    const unfiltered = diagramOf({ ...loose, edges: [] });
    expect(unfiltered.nodes.map((item) => item.id)).toEqual(expect.arrayContaining(["N_loose_a", "N_loose_b", "lane-0-exec"]));
    expect(unfiltered.edges).toEqual([]);
  });

  it("resolves raw ids to cards, aggregates statuses and lists dependencies with conditions", () => {
    const model = workflowModel();
    const nodeStatuses: Record<string, { text: string; known: boolean }> = Object.fromEntries(
      model.nodes.map((item) => [item.id, { text: "已完成（DONE）", known: true }] as const),
    );
    nodeStatuses.N_gate = { text: "运行中（RUNNING）", known: true };
    const diagram = diagramOf({ ...model, nodeStatuses });
    const planning = diagram.nodes.find((item) => item.grouped)!;
    expect(planning.statusKnown).toBe(true);
    expect(planning.statusText).toBe("已完成（DONE）");

    expect(diagramNodeIdFor(diagram, "lane-0-pre")).toBe(planning.id);
    expect(diagramNodeIdFor(diagram, "N_dec1")).toBe("N_gate");
    expect(diagramNodeIdFor(diagram, "N_dec2")).toBe("N_review");
    expect(diagramNodeIdFor(diagram, "N_loose_a")).toBeNull();
    expect(diagramNodeIdFor(diagram, "nope")).toBeNull();

    const intoEnd = diagramDependencies(diagram, "N_end");
    expect(intoEnd.find((item) => item.label === "Gate")).toMatchObject({ condition: "fail" });
    expect(intoEnd.find((item) => item.label === "Reviewer")).toMatchObject({ condition: "fail" });
    expect(intoEnd.find((item) => item.label === "Merge")).toMatchObject({ condition: null });
    expect(diagramDependencies(diagram, "N_merge")).toEqual([{ id: "N_review", label: "Reviewer", condition: "pass" }]);

    expect(diagramNodesForTask(diagram, "P-SPEC").map((item) => item.id)).toEqual([planning.id]);
    expect(diagramNodesForTask(diagram, "missing")).toEqual([]);
  });

  it("replaces a missing node status with task completion and relation counts", () => {
    const model = workflowModel();
    const withoutStatus = (item: FlowTask): FlowTask => {
      const { status: _dropped, ...rest } = item;
      return rest;
    };
    const tasks = model.tasks.map((item, index) => {
      if (index === 0) {
        return { ...item, status: { state: "known", value: "RUNNING", raw: "RUNNING", display: "运行中" } as const };
      }
      if (index === 1) return withoutStatus(item);
      return item;
    });
    const diagram = diagramOf({ ...model, tasks });
    const byLabel = (label: string) => diagram.nodes.find((item) => item.label === label)!;
    const planning = byLabel("Planning");
    expect(planning.statusKnown).toBe(false);
    expect(planning.statusText).toBe("7/9 完成");
    expect(byLabel("Code").statusText).toBe("上游 1 · 下游 1");
    expect(byLabel("Code test").statusText).toBe("上游 1 · 下游 1");
    expect(byLabel("Gate").statusText).toBe("上游 2 · 下游 2");
    expect(byLabel("Reviewer").statusText).toBe("上游 1 · 下游 2");
    expect(byLabel("Merge").statusText).toBe("上游 1 · 下游 1");
    expect(byLabel("Start").statusText).toBe("上游 0 · 下游 3");
    expect(byLabel("End").statusText).toBe("上游 4 · 下游 0");
    expect(diagram.nodes.every((item) => item.statusText !== "未记录")).toBe(true);

    const unknownTasks = diagramOf({
      ...model,
      tasks: tasks.map((item) => withoutStatus(item)),
    });
    expect(unknownTasks.nodes.find((item) => item.label === "Planning")!.statusText).toBe("任务 9 项");

    const recorded = diagramOf({
      ...model,
      nodeStatuses: { N_gate: { text: "运行中（RUNNING）", known: true } },
    });
    expect(recorded.nodes.find((item) => item.label === "Gate")).toMatchObject({
      statusKnown: true,
      statusText: "运行中（RUNNING）",
    });

    const view = render(
      <GraphCanvas diagram={diagram} selectedId={null} onSelect={() => {}} fileCounts={{ [planning.id]: 9 }} />,
    );
    expect(view.container.textContent).toContain("7/9 完成 · 9 文件");
    expect(view.container.textContent).not.toContain("未记录");
  });

  it("lays cards out in columns without overlap and routes every edge with its condition", () => {
    const diagram = diagramOf(workflowModel());
    const layout = layoutDiagram(diagram);
    const points = Object.values(layout.points);
    expect(points).toHaveLength(diagram.nodes.length);
    expect(new Set(points.map((point) => `${point.x}:${point.y}`)).size).toBe(points.length);
    for (const point of points) {
      expect(point.x).toBeGreaterThanOrEqual(0);
      expect(point.y).toBeGreaterThanOrEqual(0);
      expect(point.x + DIAGRAM_NODE_WIDTH).toBeLessThanOrEqual(layout.width);
      expect(point.y + DIAGRAM_NODE_HEIGHT).toBeLessThanOrEqual(layout.height);
    }
    for (let i = 0; i < points.length; i += 1) {
      for (let j = i + 1; j < points.length; j += 1) {
        const a = points[i]!;
        const b = points[j]!;
        const overlap = Math.abs(a.x - b.x) < DIAGRAM_NODE_WIDTH && Math.abs(a.y - b.y) < DIAGRAM_NODE_HEIGHT;
        expect(overlap).toBe(false);
      }
    }
    expect(layout.routes).toHaveLength(diagram.edges.length);
    for (const route of layout.routes) {
      expect(route.d).toMatch(/^M /);
      expect(route.d).toMatch(/^[MLQC0-9., -]+$/);
      if (route.back || route.self || route.d.includes(" L ")) expect(route.d).toContain(" Q ");
      const source = layout.points[route.from]!;
      const target = layout.points[route.to]!;
      const isFeedback = target.x <= source.x;
      expect(route.back).toBe(isFeedback && !route.self);
      if (route.condition !== null) expect(route.label?.text).toBe(route.condition);
    }
    const ordered = layout.routes.find((route) => route.condition === "pass" && !route.self);
    expect(ordered?.label?.text).toBe("pass");
  });

  it("spreads fan-out ports, keeps lanes outside cards, and leaves no label overlapping another", () => {
    const diagram = diagramOf(workflowModel());
    const layout = layoutDiagram(diagram);
    const start = diagram.nodes.find((item) => item.id === "N_start")!;
    const fanOut = layout.routes.filter((route) => route.from === start.id);
    expect(fanOut.length).toBeGreaterThan(1);
    const exitYs = fanOut.map((route) => Number(route.d.match(/^M [\d.]+ ([\d.]+)/)?.[1]));
    expect(new Set(exitYs).size).toBe(fanOut.length);

    const topCard = Math.min(...Object.values(layout.points).map((point) => point.y));
    const bottomCard = Math.max(...Object.values(layout.points).map((point) => point.y + DIAGRAM_NODE_HEIGHT));
    for (const route of layout.routes) {
      if (route.label === null) continue;
      if (route.self) {
        expect(route.label.y).toBeLessThan(layout.points[route.from]!.y);
      } else if (route.back) {
        expect(route.label.y).toBeGreaterThan(bottomCard);
      } else if (route.d.includes(" L ")) {
        expect(route.label.y).toBeLessThan(topCard);
      }
    }
    const labels = layout.routes.flatMap((route) => (route.label === null ? [] : [route.label]));
    for (let i = 0; i < labels.length; i += 1) {
      for (let j = i + 1; j < labels.length; j += 1) {
        const a = labels[i]!;
        const b = labels[j]!;
        const overlapX = Math.abs(a.x - b.x) < (a.width + b.width) / 2;
        const overlapY = Math.abs(a.y - b.y) < 16;
        expect(overlapX && overlapY).toBe(false);
      }
    }
    for (const route of layout.routes) {
      if (route.label === null || route.self || route.back || !route.d.includes(" L ")) continue;
      expect(route.label.y).toBeLessThan(topCard);
    }
  });

  it("marks feedback and self edges so they are drawn outside the forward columns", () => {
    const base = diagramOf(workflowModel());
    const start = base.nodes.find((item) => item.id === "N_start")!;
    const code = base.nodes.find((item) => item.id === "N_code")!;
    const diagram: FlowDiagram = {
      nodes: base.nodes.filter((item) => item.id === "N_start" || item.id === "N_code" || item.id === "N_gate"),
      edges: [
        { from: start.id, to: code.id, condition: null },
        { from: code.id, to: "N_gate", condition: null },
        { from: "N_gate", to: code.id, condition: "retry" },
        { from: code.id, to: code.id, condition: "loop" },
      ],
      alias: base.alias,
    };
    const layout = layoutDiagram(diagram);
    const retry = layout.routes.find((route) => route.condition === "retry")!;
    expect(retry.back).toBe(true);
    expect(retry.self).toBe(false);
    const loop = layout.routes.find((route) => route.condition === "loop")!;
    expect(loop.self).toBe(true);
    expect(loop.back).toBe(false);
    const codePoint = layout.points[code.id]!;
    expect(codePoint.x).toBeGreaterThan(layout.points[start.id]!.x);
    expect(codePoint.x).toBeLessThan(layout.points.N_gate!.x);
  });
});

describe("simplified graph canvas", () => {
  it("renders one card per diagram node, labelled edges, and reports clicks and keyboard activation", () => {
    const diagram = diagramOf(workflowModel());
    const onSelect = vi.fn();
    const { container, getByRole } = render(<GraphCanvas diagram={diagram} selectedId={null} onSelect={onSelect} />);
    expect(container.querySelectorAll(".flow-node")).toHaveLength(8);
    expect(container.querySelectorAll(".flow-edge")).toHaveLength(11);
    expect(container.querySelectorAll("button")).toHaveLength(0);
    expect(container.querySelector("svg")?.getAttribute("data-node-count")).toBe("8");
    expect(container.querySelector(".flow-edge-tag")?.textContent).toBe("pass");

    const planning = diagram.nodes.find((item) => item.grouped)!;
    const card = container.querySelector(`[data-node-id="${planning.id}"]`)!;
    fireEvent.click(card);
    expect(onSelect).toHaveBeenCalledWith(planning.id);
    fireEvent.keyDown(card, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledTimes(2);
    expect(getByRole("group", { name: "流程节点图" })).toBeInTheDocument();

    cleanup();
    const selected = render(<GraphCanvas diagram={diagram} selectedId={planning.id} onSelect={onSelect} />);
    expect(selected.container.querySelectorAll(".flow-node.is-selected")).toHaveLength(1);
    expect(selected.container.querySelectorAll(".flow-edge.is-active").length).toBeGreaterThan(0);
    expect(selected.container.querySelectorAll(".flow-edge.is-muted").length).toBeGreaterThan(0);
    expect(selected.container.querySelectorAll(".flow-node.is-related").length).toBeGreaterThan(0);

    cleanup();
    const withFiles = render(
      <GraphCanvas diagram={diagram} selectedId={null} onSelect={onSelect} fileCounts={{ [planning.id]: 3 }} />,
    );
    const planningCard = withFiles.container.querySelector(`[data-node-id="${planning.id}"]`)!;
    expect(planningCard.getAttribute("data-node-file-count")).toBe("3");
    expect(planningCard.querySelector(".flow-node-status")?.textContent).toContain("3 文件");
  });
});
