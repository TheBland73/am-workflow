import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { GraphCanvas } from "../modules/flow/GraphCanvas";
import { routeEditedGraph } from "../modules/flow/dynamicRouting";
import { layoutGraph } from "../modules/flow/layout";
import type { FlowModel } from "../modules/flow/model";
import type { GraphEdgeView, GraphNodeView } from "../core/run/graph-view";

afterEach(cleanup);

function node(id: string, type: string): GraphNodeView {
  return { id, type, typeRaw: type, typeRecognized: true, label: id, role: null, ticketKind: null, raw: {} };
}

function edge(from: string, to: string, condition: string | null = null): GraphEdgeView {
  return { from, to, condition, raw: {} };
}

/** The branch-board topology: nine parallel lanes, one convergent control spine, two loose nodes. */
function boardModel(): FlowModel {
  const nodes: GraphNodeView[] = [node("Start", "start"), node("End", "end")];
  const edges: GraphEdgeView[] = [];
  const laneSizes = [2, 3, 3, 3, 3, 3, 3, 3, 2];
  laneSizes.forEach((size, lane) => {
    let previous = "Start";
    for (let step = 0; step < size; step += 1) {
      const id = `lane-${lane}-${step}`;
      nodes.push(node(id, step === 0 ? "verify" : "execute"));
      edges.push(edge(previous, id));
      previous = id;
    }
    edges.push(edge(previous, "End"));
  });
  for (const id of ["Cv", "Code", "Tcv", "TestCode", "Gate", "Decide", "Review", "Decide2", "Merge"]) {
    nodes.push(node(id, id === "Gate" || id.startsWith("Decide") ? "decision" : "execute"));
  }
  for (const id of ["LooseA", "LooseB"]) nodes.push(node(id, "rework"));
  edges.push(
    edge("Start", "Cv"), edge("Cv", "Code"), edge("Start", "Tcv"), edge("Tcv", "TestCode"),
    edge("Code", "Gate"), edge("TestCode", "Gate"), edge("Gate", "Decide"),
    edge("Decide", "Review", "PASS"), edge("Decide", "End", "FAIL"), edge("Review", "Decide2"),
    edge("Decide2", "Merge", "PASS"), edge("Decide2", "End", "FAIL"), edge("Merge", "End"),
  );
  return {
    source: "graph", nodes, edges, nodeStatuses: {}, tasks: [], tickets: [], attempts: [], tree: [],
    counts: { nodes: nodes.length, edges: edges.length, tasks: 0, tickets: 0, attempts: 0 }, warnings: [],
  };
}

describe("flow graph layout", () => {
  it("draws every authoritative edge once, marks shared trunks solid and single segments dashed", () => {
    const model = boardModel();
    expect(model).toMatchObject({ counts: { nodes: 38, edges: 47 } });
    const layout = layoutGraph(model);
    expect(layout.kind).toBe("branch-board");
    expect(Object.keys(layout.nodes)).toHaveLength(38);
    expect(new Set(Object.values(layout.nodes).map((point) => `${point.x}:${point.y}`)).size).toBe(38);
    expect(layout.routes.map((route) => `${route.from}->${route.to}`).sort())
      .toEqual(model.edges.map((item) => `${item.from}->${item.to}`).sort());
    const segments = layout.routes.flatMap((route) => route.segments);
    expect(segments.length).toBeGreaterThan(model.edges.length);
    expect(segments.some((segment) => segment.shared)).toBe(true);
    expect(segments.some((segment) => !segment.shared)).toBe(true);
    for (const route of layout.routes) expect(route.segments.filter((segment) => segment.arrow)).toHaveLength(1);
    expect(layout.routes.find((route) => route.from === "Decide" && route.to === "Review")?.label?.text).toBe("PASS");
  });

  it("renders the routed board with distinct solid and dashed strokes", () => {
    const { container } = render(
      <GraphCanvas model={boardModel()} positions={{}} selectedId={null} onSelect={() => {}} onMoveNode={() => {}} />,
    );
    expect(container.querySelectorAll(".flow-node")).toHaveLength(38);
    expect(container.querySelectorAll(".flow-edge-group")).toHaveLength(47);
    expect(container.querySelectorAll(".flow-edge.is-shared").length).toBeGreaterThan(0);
    expect(container.querySelectorAll(".flow-edge.is-dashed").length).toBeGreaterThan(0);
    expect(container.querySelector(".flow-edge-legend")?.textContent).toContain("单线");
    expect(container.querySelector(".flow-edge-legend")?.textContent).toContain("合并");
  });

  it("reroutes an edited board orthogonally while keeping shared trunks", () => {
    const model = boardModel();
    const layout = layoutGraph(model);
    const origin = layout.nodes["lane-0-0"]!;
    const routes = routeEditedGraph(model, {
      ...layout.nodes,
      "lane-0-0": { x: origin.x + 16, y: origin.y + 34 },
    });
    expect(routes).not.toBeNull();
    expect(routes).toHaveLength(model.edges.length);
    const segments = routes!.flatMap((route) => route.segments);
    expect(segments.some((segment) => segment.shared)).toBe(true);
    expect(segments.some((segment) => !segment.shared)).toBe(true);
    for (const segment of segments) {
      expect(segment.d).toMatch(/^M /);
      expect(segment.d).not.toMatch(/[CQAST]/);
    }
  });

  it("keeps a generic layered fallback for graphs that do not match the board topology", () => {
    const nodes = [node("Start", "start"), node("Middle", "execute"), node("End", "end")];
    const edges = [edge("Start", "Middle"), edge("Middle", "End")];
    const model: FlowModel = {
      source: "graph", nodes, edges, nodeStatuses: {}, tasks: [], tickets: [], attempts: [], tree: [],
      counts: { nodes: 3, edges: 2, tasks: 0, tickets: 0, attempts: 0 }, warnings: [],
    };
    const layout = layoutGraph(model);
    expect(layout.kind).toBe("layered");
    expect(layout.nodes.Start!.x).toBeLessThan(layout.nodes.Middle!.x);
    expect(layout.nodes.Middle!.x).toBeLessThan(layout.nodes.End!.x);
    expect(layout.routes).toHaveLength(2);
    expect(layout.routes.map((route) => `${route.from}->${route.to}`)).toEqual(["Start->Middle", "Middle->End"]);
  });
});
