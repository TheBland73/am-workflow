import type { FlowModel } from "./model.ts";

export interface GraphPoint {
  readonly x: number;
  readonly y: number;
}

export interface LayoutLabel {
  readonly text: string;
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly tone: "pass" | "fail" | "neutral";
}

export interface RoutedSegment {
  readonly d: string;
  readonly shared: boolean;
  readonly arrow: boolean;
}

export interface RoutedEdge {
  readonly from: string;
  readonly to: string;
  readonly index: number;
  readonly segments: readonly RoutedSegment[];
  readonly label: LayoutLabel | null;
}

export interface OrthogonalPath {
  readonly points: readonly GraphPoint[];
  readonly label: LayoutLabel | null;
  readonly arrow?: boolean;
}

export interface GraphLayout {
  readonly kind: "branch-board" | "layered" | "grid";
  readonly width: number;
  readonly height: number;
  readonly nodes: Readonly<Record<string, GraphPoint>>;
  readonly routes: readonly RoutedEdge[];
}

export const NODE_WIDTH = 156;
export const NODE_HEIGHT = 60;
export const NODE_TYPE_TONES = ["entry", "execute", "verify", "decision", "discussion", "rework", "unknown"] as const;
export type NodeTone = (typeof NODE_TYPE_TONES)[number];

/** Presentation-only classification: graph semantics stay untouched. */
export function nodeTone(node: FlowModel["nodes"][number]): NodeTone {
  if (!node.typeRecognized) return "unknown";
  switch (node.type) {
    case "start":
    case "end":
    case "merge":
      return "entry";
    case "execute":
      return "execute";
    case "verify":
    case "review":
      return "verify";
    case "gate":
    case "decision":
      return "decision";
    case "discussion":
    case "evaluation":
      return "discussion";
    case "rework":
      return "rework";
    default:
      return "unknown";
  }
}

type FlowEdge = FlowModel["edges"][number];
type EdgeMap = Map<string, FlowEdge[]>;

interface BoardRoute {
  readonly from: string;
  readonly to: string;
  readonly index: number;
  readonly segments: RawSegment[];
  readonly label: LayoutLabel | null;
}

interface RawSegment {
  readonly from: GraphPoint;
  readonly to: GraphPoint;
  readonly arrow: boolean;
}

interface EdgePiece {
  readonly from: number;
  readonly to: number;
  readonly shared: boolean;
  readonly arrow: boolean;
}

interface BoardPlan {
  readonly nodes: Record<string, GraphPoint>;
  readonly routes: RawSegment[][];
  readonly labels: (LayoutLabel | null)[];
}

interface ControlRoles {
  readonly entryA: string;
  readonly entryB: string;
  readonly chainA: readonly string[];
  readonly chainB: readonly string[];
  readonly gate: string;
  readonly firstDecision: string;
  readonly review: string;
  readonly secondDecision: string;
  readonly merge: string;
}

interface LayoutMetrics {
  readonly colX: (column: number) => number;
  readonly rowY: (row: number) => number;
  readonly startStemX: number;
  readonly leftRailX: number;
  readonly topBusY: number;
  readonly outputRailX: number;
  readonly outputJoinY: number;
  readonly endCenterX: number;
  readonly rightRailX: number;
  readonly codingSideX: number;
}

const GRID_X = 24;
const GRID_Y = 104;
const ROW_PITCH = 68;
const START_Y = 18;
const START_STEM_X = 534;
const TOP_BUS_Y = 88;
const LEFT_RAIL_X = 10;
const OUTPUT_RAIL_X = 522;
const END_Y = 696;
const OUTPUT_JOIN_Y = 686;
const RIGHT_RAIL_X = 884;
const GATE_Y = 252;
const FIRST_DECISION_Y = 334;
const REVIEW_Y = 416;
const SECOND_DECISION_Y = 498;
const MERGE_Y = 580;
const WORLD_WIDTH = 896;
const WORLD_HEIGHT = 780;

/** Presentation-only grid: three phase columns, then a two-column control track. */
const COLUMN_X = [24, 192, 360, 546, 714] as const;

/** Left region: nine Start→End lanes. Right region: coding arms over a vertical control spine. */
const metrics: LayoutMetrics = {
  colX: (column) => COLUMN_X[column] ?? GRID_X,
  rowY: (row) => GRID_Y + row * ROW_PITCH,
  startStemX: START_STEM_X,
  leftRailX: LEFT_RAIL_X,
  topBusY: TOP_BUS_Y,
  outputRailX: OUTPUT_RAIL_X,
  outputJoinY: OUTPUT_JOIN_Y,
  endCenterX: COLUMN_X[4] + NODE_WIDTH / 2,
  rightRailX: RIGHT_RAIL_X,
  codingSideX: COLUMN_X[4] + NODE_WIDTH + 14,
};

function segment(x1: number, y1: number, x2: number, y2: number, arrow = false): RawSegment {
  return { from: { x: x1, y: y1 }, to: { x: x2, y: y2 }, arrow };
}

function line(points: readonly GraphPoint[], arrow = true): RawSegment[] {
  const result: RawSegment[] = [];
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1]!;
    const b = points[i]!;
    if (Math.abs(a.x - b.x) + Math.abs(a.y - b.y) < 0.01) continue;
    result.push({ from: a, to: b, arrow: false });
  }
  const last = result[result.length - 1];
  if (last !== undefined && arrow) result[result.length - 1] = { ...last, arrow: true };
  return result;
}

function conditionTone(condition: string): LayoutLabel["tone"] {
  const value = condition.trim().toLowerCase();
  if (/fail|error|reject|deny|block|失败|拒绝|驳回|不通过/.test(value)) return "fail";
  if (/pass|ok|success|approv|done|通过|成功/.test(value)) return "pass";
  return "neutral";
}

export function makeLabel(condition: string | null, x: number, y: number): LayoutLabel | null {
  if (condition === null || condition.trim() === "") return null;
  const text = condition.trim().toUpperCase();
  return { text, x, y, width: Math.max(32, Array.from(text).length * 5.8 + 14), tone: conditionTone(condition) };
}

function edgeMaps(model: FlowModel): { outgoing: EdgeMap; incoming: EdgeMap; byId: Map<string, FlowModel["nodes"][number]> } {
  const outgoing: EdgeMap = new Map();
  const incoming: EdgeMap = new Map();
  const byId = new Map(model.nodes.map((node) => [node.id, node]));
  for (const edge of model.edges) {
    outgoing.set(edge.from, [...(outgoing.get(edge.from) ?? []), edge]);
    incoming.set(edge.to, [...(incoming.get(edge.to) ?? []), edge]);
  }
  return { outgoing, incoming, byId };
}

function simpleChainFrom(first: string, startId: string, endId: string, outgoing: EdgeMap, incoming: EdgeMap, known: ReadonlySet<string>): string[] | null {
  if (!known.has(first) || first === startId || first === endId) return null;
  if ((incoming.get(first) ?? []).length !== 1) return null;
  const chain: string[] = [];
  let current = first;
  for (let guard = 0; guard < 4; guard += 1) {
    if (current === endId || current === startId || !known.has(current) || chain.includes(current) || chain.length >= 3) return null;
    chain.push(current);
    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) return null;
    const next = nextEdges[0]!.to;
    if (next === endId) return chain.length >= 2 ? chain : null;
    if (!known.has(next) || (incoming.get(next) ?? []).length !== 1) return null;
    current = next;
  }
  return null;
}

function controlArm(entry: string, endId: string, outgoing: EdgeMap, incoming: EdgeMap, known: ReadonlySet<string>): { chain: string[]; join: string } | null {
  const chain: string[] = [];
  let current = entry;
  for (let guard = 0; guard < 4; guard += 1) {
    if (!known.has(current) || chain.includes(current) || current === endId || chain.length >= 3) return null;
    chain.push(current);
    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) return null;
    const next = nextEdges[0]!.to;
    if (next === endId) return null;
    if ((incoming.get(next) ?? []).length > 1) return { chain, join: next };
    if (!known.has(next) || (incoming.get(next) ?? []).length !== 1) return null;
    current = next;
  }
  return null;
}

function classifyControl(model: FlowModel, simpleNodes: ReadonlySet<string>, startId: string, endId: string): { roles: ControlRoles; chainA: string[]; chainB: string[]; orphans: string[] } | null {
  const { outgoing, incoming, byId } = edgeMaps(model);
  const known = new Set(byId.keys());
  const startTargets = (outgoing.get(startId) ?? []).map((edge) => edge.to);
  const controlEntries = startTargets.filter((id) => !simpleNodes.has(id));
  if (controlEntries.length !== 2 || new Set(controlEntries).size !== 2) return null;
  const armA = controlArm(controlEntries[0]!, endId, outgoing, incoming, known);
  const armB = controlArm(controlEntries[1]!, endId, outgoing, incoming, known);
  if (armA === null || armB === null || armA.chain.length !== 2 || armB.chain.length !== 2 || armA.join !== armB.join) return null;
  const gate = armA.join;
  const gateOut = outgoing.get(gate) ?? [];
  if (gateOut.length !== 1) return null;
  const firstDecision = gateOut[0]!.to;
  if (!known.has(firstDecision) || firstDecision === endId || simpleNodes.has(firstDecision)) return null;
  const firstLeaves = outgoing.get(firstDecision) ?? [];
  if (firstLeaves.length !== 2) return null;
  const firstFail = firstLeaves.filter((edge) => edge.to === endId);
  const firstPass = firstLeaves.filter((edge) => edge.to !== endId);
  if (firstFail.length !== 1 || firstPass.length !== 1) return null;
  const review = firstPass[0]!.to;
  const reviewOut = outgoing.get(review) ?? [];
  if (reviewOut.length !== 1) return null;
  const secondDecision = reviewOut[0]!.to;
  if (!known.has(secondDecision) || secondDecision === endId || simpleNodes.has(secondDecision)) return null;
  const secondLeaves = outgoing.get(secondDecision) ?? [];
  if (secondLeaves.length !== 2) return null;
  const secondFail = secondLeaves.filter((edge) => edge.to === endId);
  const secondPass = secondLeaves.filter((edge) => edge.to !== endId);
  if (secondFail.length !== 1 || secondPass.length !== 1) return null;
  const merge = secondPass[0]!.to;
  if (!known.has(merge) || merge === endId) return null;
  const mergeOut = outgoing.get(merge) ?? [];
  if (mergeOut.length !== 1 || mergeOut[0]!.to !== endId) return null;
  const controlNodes = [armA.chain[0]!, armA.chain[1]!, armB.chain[0]!, armB.chain[1]!, gate, firstDecision, review, secondDecision, merge];
  if (new Set(controlNodes).size !== controlNodes.length || controlNodes.some((id) => id === endId || simpleNodes.has(id))) return null;
  const linked = new Set([startId, endId, ...simpleNodes, ...controlNodes]);
  const orphans: string[] = [];
  for (const node of model.nodes) {
    if (linked.has(node.id)) continue;
    const degree = (outgoing.get(node.id)?.length ?? 0) + (incoming.get(node.id)?.length ?? 0);
    if (degree !== 0 || orphans.length >= 2) return null;
    orphans.push(node.id);
  }
  const roles: ControlRoles = {
    entryA: armA.chain[0]!, entryB: armB.chain[0]!, chainA: armA.chain, chainB: armB.chain,
    gate, firstDecision, review, secondDecision, merge,
  };
  return { roles, chainA: [...armA.chain], chainB: [...armB.chain], orphans };
}

function validateExpectedEdges(model: FlowModel, startId: string, endId: string, chains: readonly (readonly string[])[], control: ControlRoles): boolean {
  const expected = new Set<string>();
  const pair = (from: string, to: string): void => { expected.add(`${from}\u0000${to}`); };
  for (const chain of chains) {
    pair(startId, chain[0]!);
    for (let i = 1; i < chain.length; i += 1) pair(chain[i - 1]!, chain[i]!);
    pair(chain[chain.length - 1]!, endId);
  }
  pair(startId, control.entryA);
  pair(startId, control.entryB);
  pair(control.chainA[0]!, control.chainA[1]!);
  pair(control.chainB[0]!, control.chainB[1]!);
  pair(control.chainA[1]!, control.gate);
  pair(control.chainB[1]!, control.gate);
  pair(control.gate, control.firstDecision);
  pair(control.firstDecision, control.review);
  pair(control.firstDecision, endId);
  pair(control.review, control.secondDecision);
  pair(control.secondDecision, control.merge);
  pair(control.secondDecision, endId);
  pair(control.merge, endId);
  if (model.edges.length !== expected.size) return false;
  const seen = new Set<string>();
  for (const edge of model.edges) {
    const key = `${edge.from}\u0000${edge.to}`;
    if (!expected.has(key) || seen.has(key)) return false;
    seen.add(key);
  }
  return seen.size === expected.size;
}

function makeBoardPlan(model: FlowModel): BoardPlan | null {
  if (model.nodes.length === 0) return null;
  const { outgoing, incoming, byId } = edgeMaps(model);
  if (byId.size !== model.nodes.length) return null;
  if (model.edges.some((edge) => !byId.has(edge.from) || !byId.has(edge.to))) return null;
  const starts = model.nodes.filter((node) => node.type === "start");
  const ends = model.nodes.filter((node) => node.type === "end");
  if (starts.length !== 1 || ends.length !== 1 || starts[0]!.id === ends[0]!.id) return null;
  const startId = starts[0]!.id;
  const endId = ends[0]!.id;
  const known = new Set(byId.keys());
  const startTargets = (outgoing.get(startId) ?? []).map((edge) => edge.to);
  if (new Set(startTargets).size !== startTargets.length || startTargets.length < 1) return null;
  const chains: string[][] = [];
  const simpleNodes = new Set<string>();
  for (const first of startTargets) {
    const chain = simpleChainFrom(first, startId, endId, outgoing, incoming, known);
    if (chain === null) continue;
    if (chain.some((id) => simpleNodes.has(id))) return null;
    chains.push(chain);
    for (const id of chain) simpleNodes.add(id);
  }
  if (chains.length !== 9) return null;
  const control = classifyControl(model, simpleNodes, startId, endId);
  if (control === null) return null;
  const { roles, orphans } = control;
  if (!validateExpectedEdges(model, startId, endId, chains, roles)) return null;

  const nodes: Record<string, GraphPoint> = {};
  const laneOf = new Map<string, { chain: readonly string[]; row: number; index: number }>();
  chains.forEach((chain, row) => {
    chain.forEach((id, index) => {
      nodes[id] = { x: metrics.colX(index), y: metrics.rowY(row) };
      laneOf.set(id, { chain, row, index });
    });
  });
  nodes[startId] = { x: metrics.startStemX - NODE_WIDTH / 2, y: START_Y };
  nodes[endId] = { x: metrics.colX(4), y: END_Y };
  nodes[roles.chainA[0]!] = { x: metrics.colX(3), y: metrics.rowY(0) };
  nodes[roles.chainA[1]!] = { x: metrics.colX(4), y: metrics.rowY(0) };
  nodes[roles.chainB[0]!] = { x: metrics.colX(3), y: metrics.rowY(1) };
  nodes[roles.chainB[1]!] = { x: metrics.colX(4), y: metrics.rowY(1) };
  nodes[roles.gate] = { x: metrics.colX(4), y: GATE_Y };
  nodes[roles.firstDecision] = { x: metrics.colX(4), y: FIRST_DECISION_Y };
  nodes[roles.review] = { x: metrics.colX(4), y: REVIEW_Y };
  nodes[roles.secondDecision] = { x: metrics.colX(4), y: SECOND_DECISION_Y };
  nodes[roles.merge] = { x: metrics.colX(4), y: MERGE_Y };
  orphans.forEach((id, index) => { nodes[id] = { x: metrics.colX(3), y: REVIEW_Y + index * 72 }; });
  if (Object.keys(nodes).length !== model.nodes.length) return null;

  const centerY = (id: string): number => nodes[id]!.y + NODE_HEIGHT / 2;
  const centerX = (id: string): number => nodes[id]!.x + NODE_WIDTH / 2;
  const rightEdge = (id: string): number => nodes[id]!.x + NODE_WIDTH;
  const leftEdge = (id: string): number => nodes[id]!.x;
  const bottom = (id: string): number => nodes[id]!.y + NODE_HEIGHT;
  const sink = (fromId: string): RawSegment[] => {
    const y = centerY(fromId);
    return line([
      { x: rightEdge(fromId), y }, { x: metrics.outputRailX, y },
      { x: metrics.outputRailX, y: metrics.outputJoinY },
      { x: metrics.endCenterX, y: metrics.outputJoinY }, { x: metrics.endCenterX, y: nodes[endId]!.y },
    ]);
  };
  const routes: RawSegment[][] = [];
  const labels: (LayoutLabel | null)[] = [];
  const fixedRoutes = new Map<string, { raw: RawSegment[]; label: LayoutLabel | null }>();
  const addFixed = (from: string, to: string, raw: RawSegment[], label: LayoutLabel | null = null): void => {
    fixedRoutes.set(`${from}\u0000${to}`, { raw, label });
  };

  // Start: one bottom outlet feeds a shared left bus, a shared control stem, then dashed drops.
  for (const [id, lane] of laneOf) {
    if (lane.index !== 0) continue;
    addFixed(startId, id, line([
      { x: metrics.startStemX, y: bottom(startId) }, { x: metrics.startStemX, y: metrics.topBusY },
      { x: metrics.leftRailX, y: metrics.topBusY }, { x: metrics.leftRailX, y: centerY(id) },
      { x: leftEdge(id), y: centerY(id) },
    ]));
  }
  for (const id of [roles.entryA, roles.entryB]) {
    addFixed(startId, id, line([
      { x: metrics.startStemX, y: bottom(startId) }, { x: metrics.startStemX, y: centerY(id) },
      { x: leftEdge(id), y: centerY(id) },
    ]));
  }
  // Simple lanes: straight dashed links; each last node drains into the shared bottom collector.
  for (const lane of laneOf.values()) {
    const fromId = lane.chain[lane.index]!;
    if (lane.index < lane.chain.length - 1) {
      const toId = lane.chain[lane.index + 1]!;
      addFixed(fromId, toId, line([{ x: rightEdge(fromId), y: centerY(fromId) }, { x: leftEdge(toId), y: centerY(fromId) }]));
    } else {
      addFixed(fromId, endId, sink(fromId));
    }
  }

  const [cv, code] = roles.chainA;
  const [tcv, testCode] = roles.chainB;
  addFixed(cv!, code!, line([{ x: rightEdge(cv!), y: centerY(cv!) }, { x: leftEdge(code!), y: centerY(cv!) }]));
  addFixed(tcv!, testCode!, line([{ x: rightEdge(tcv!), y: centerY(tcv!) }, { x: leftEdge(testCode!), y: centerY(tcv!) }]));

  // Coding arms: both verifiers feed the one top inlet of the vertical control spine.
  const gateJoinY = nodes[roles.gate]!.y - 10;
  addFixed(code!, roles.gate, line([
    { x: rightEdge(code!), y: centerY(code!) }, { x: metrics.codingSideX, y: centerY(code!) },
    { x: metrics.codingSideX, y: gateJoinY }, { x: centerX(roles.gate), y: gateJoinY },
    { x: centerX(roles.gate), y: nodes[roles.gate]!.y },
  ]));
  addFixed(testCode!, roles.gate, line([
    { x: centerX(testCode!), y: bottom(testCode!) }, { x: centerX(roles.gate), y: nodes[roles.gate]!.y },
  ]));
  addFixed(roles.gate, roles.firstDecision, line([
    { x: centerX(roles.gate), y: bottom(roles.gate) },
    { x: centerX(roles.firstDecision), y: nodes[roles.firstDecision]!.y },
  ]));

  const firstBranchY = (bottom(roles.firstDecision) + nodes[roles.review]!.y) / 2;
  addFixed(roles.firstDecision, roles.review, line([
    { x: centerX(roles.firstDecision), y: bottom(roles.firstDecision) },
    { x: centerX(roles.review), y: nodes[roles.review]!.y },
  ]), makeLabel(model.edges.find((edge) => edge.from === roles.firstDecision && edge.to === roles.review)?.condition ?? null, 752, firstBranchY));
  addFixed(roles.firstDecision, endId, line([
    { x: centerX(roles.firstDecision), y: bottom(roles.firstDecision) },
    { x: centerX(roles.firstDecision), y: firstBranchY },
    { x: metrics.rightRailX, y: firstBranchY }, { x: metrics.rightRailX, y: metrics.outputJoinY },
    { x: metrics.endCenterX, y: metrics.outputJoinY }, { x: metrics.endCenterX, y: nodes[endId]!.y },
  ]), makeLabel(model.edges.find((edge) => edge.from === roles.firstDecision && edge.to === endId)?.condition ?? null, 838, firstBranchY));

  addFixed(roles.review, roles.secondDecision, line([
    { x: centerX(roles.review), y: bottom(roles.review) },
    { x: centerX(roles.secondDecision), y: nodes[roles.secondDecision]!.y },
  ]));

  const secondBranchY = (bottom(roles.secondDecision) + nodes[roles.merge]!.y) / 2;
  addFixed(roles.secondDecision, roles.merge, line([
    { x: centerX(roles.secondDecision), y: bottom(roles.secondDecision) },
    { x: centerX(roles.merge), y: nodes[roles.merge]!.y },
  ]), makeLabel(model.edges.find((edge) => edge.from === roles.secondDecision && edge.to === roles.merge)?.condition ?? null, 752, secondBranchY));
  addFixed(roles.secondDecision, endId, line([
    { x: centerX(roles.secondDecision), y: bottom(roles.secondDecision) },
    { x: centerX(roles.secondDecision), y: secondBranchY },
    { x: metrics.rightRailX, y: secondBranchY }, { x: metrics.rightRailX, y: metrics.outputJoinY },
    { x: metrics.endCenterX, y: metrics.outputJoinY }, { x: metrics.endCenterX, y: nodes[endId]!.y },
  ]), makeLabel(model.edges.find((edge) => edge.from === roles.secondDecision && edge.to === endId)?.condition ?? null, 838, secondBranchY));

  addFixed(roles.merge, endId, line([
    { x: centerX(roles.merge), y: bottom(roles.merge) },
    { x: centerX(roles.merge), y: nodes[endId]!.y },
  ]));

  for (let index = 0; index < model.edges.length; index += 1) {
    const edge = model.edges[index]!;
    const fixed = fixedRoutes.get(`${edge.from}\u0000${edge.to}`);
    if (fixed === undefined) return null;
    const raw = fixed.raw;
    if (raw.length === 0) return null;
    routes.push(raw);
    labels.push(fixed.label);
  }
  return { nodes, routes, labels };
}

function routeBoard(model: FlowModel, plan: BoardPlan): RoutedEdge[] | null {
  if (plan.routes.length !== model.edges.length) return null;
  interface Flat {
    readonly route: number;
    readonly axis: "h" | "v";
    readonly pos: number;
    readonly start: number;
    readonly end: number;
    readonly dir: 1 | -1;
    readonly arrow: boolean;
  }
  const flats: Flat[] = [];
  plan.routes.forEach((rawSegments, route) => {
    rawSegments.forEach((raw, rawIndex) => {
      const dx = raw.to.x - raw.from.x;
      const dy = raw.to.y - raw.from.y;
      if (Math.abs(dx) > 0.01 && Math.abs(dy) > 0.01) return;
      if (Math.abs(dx) < 0.01 && Math.abs(dy) < 0.01) return;
      const horizontal = Math.abs(dx) >= Math.abs(dy);
      const a = horizontal ? Math.min(raw.from.x, raw.to.x) : Math.min(raw.from.y, raw.to.y);
      const b = horizontal ? Math.max(raw.from.x, raw.to.x) : Math.max(raw.from.y, raw.to.y);
      const dir: 1 | -1 = (horizontal ? dx : dy) >= 0 ? 1 : -1;
      flats.push({
        route, axis: horizontal ? "h" : "v", pos: horizontal ? raw.from.y : raw.from.x,
        start: a, end: b, dir, arrow: raw.arrow && rawIndex === rawSegments.length - 1,
      });
    });
  });
  if (flats.some((flat) => flat.axis === "h" && !Number.isFinite(flat.pos))) return null;
  const groups = new Map<string, Flat[]>();
  for (const flat of flats) {
    const key = `${flat.axis}:${flat.pos.toFixed(2)}:${flat.dir}`;
    groups.set(key, [...(groups.get(key) ?? []), flat]);
  }
  const epsilon = 0.01;
  const piecesPerRoute: { axis: Flat["axis"]; pos: number; dir: 1 | -1; from: number; to: number; shared: boolean; arrow: boolean }[][] = plan.routes.map(() => []);
  for (const flat of flats) {
    const mates = groups.get(`${flat.axis}:${flat.pos.toFixed(2)}:${flat.dir}`) ?? [];
    const cuts = new Set<number>([flat.start, flat.end]);
    for (const mate of mates) {
      if (mate.start > flat.start + epsilon && mate.start < flat.end - epsilon) cuts.add(mate.start);
      if (mate.end > flat.start + epsilon && mate.end < flat.end - epsilon) cuts.add(mate.end);
    }
    const sorted = [...cuts].sort((a, b) => a - b);
    const intervals: [number, number][] = [];
    for (let i = 1; i < sorted.length; i += 1) {
      const lo = sorted[i - 1]!;
      const hi = sorted[i]!;
      if (hi - lo > epsilon) intervals.push([lo, hi]);
    }
    if (flat.dir < 0) intervals.reverse();
    const target = piecesPerRoute[flat.route]!;
    for (const [lo, hi] of intervals) {
      const mid = (lo + hi) / 2;
      const cover = new Set<Flat>();
      for (const mate of mates) if (mate.start < mid && mate.end > mid) cover.add(mate);
      const from = flat.dir > 0 ? lo : hi;
      const to = flat.dir > 0 ? hi : lo;
      const arrow = flat.arrow && Math.abs((flat.dir > 0 ? hi : lo) - (flat.dir > 0 ? flat.end : flat.start)) < epsilon;
      const previous = target[target.length - 1];
      if (previous !== undefined && previous.axis === flat.axis && previous.pos === flat.pos && previous.dir === flat.dir && previous.shared === (cover.size >= 2) && !previous.arrow && Math.abs(previous.to - from) < epsilon) {
        target[target.length - 1] = { ...previous, to, arrow };
      } else {
        target.push({ axis: flat.axis, pos: flat.pos, dir: flat.dir, from, to, shared: cover.size >= 2, arrow });
      }
    }
  }
  const num = (value: number): string => (Number.isInteger(value) ? String(value) : value.toFixed(1));
  return model.edges.map((edge, index) => {
    const pieces = piecesPerRoute[index] ?? [];
    const segments: RoutedSegment[] = pieces.map((piece) => ({
      shared: piece.shared,
      arrow: piece.arrow,
      d: piece.axis === "h"
        ? `M ${num(piece.from)} ${num(piece.pos)} L ${num(piece.to)} ${num(piece.pos)}`
        : `M ${num(piece.pos)} ${num(piece.from)} L ${num(piece.pos)} ${num(piece.to)}`,
    }));
    return { from: edge.from, to: edge.to, index, segments, label: plan.labels[index] ?? null };
  });
}

function fallbackPlacements(model: FlowModel): { kind: "layered" | "grid"; nodes: Record<string, GraphPoint>; width: number; height: number } {
  const ids = model.nodes.map((node) => node.id);
  const known = new Set(ids);
  const outgoing = new Map<string, string[]>();
  const indegree = new Map<string, number>(ids.map((id) => [id, 0]));
  for (const edge of model.edges) {
    if (!known.has(edge.from) || !known.has(edge.to)) continue;
    outgoing.set(edge.from, [...(outgoing.get(edge.from) ?? []), edge.to]);
    indegree.set(edge.to, (indegree.get(edge.to) ?? 0) + 1);
  }
  const queue = ids.filter((id) => (indegree.get(id) ?? 0) === 0);
  const order: string[] = [];
  const degrees = new Map(indegree);
  while (queue.length > 0) {
    const id = queue.shift()!;
    order.push(id);
    for (const next of outgoing.get(id) ?? []) {
      const remaining = (degrees.get(next) ?? 0) - 1;
      degrees.set(next, remaining);
      if (remaining === 0) queue.push(next);
    }
  }
  if (order.length === ids.length && ids.length > 0) {
    const rank = new Map<string, number>(ids.map((id) => [id, 0]));
    for (const id of order) for (const next of outgoing.get(id) ?? []) rank.set(next, Math.max(rank.get(next) ?? 0, (rank.get(id) ?? 0) + 1));
    const perRank = new Map<number, number>();
    const nodes: Record<string, GraphPoint> = {};
    for (const id of ids) {
      const col = rank.get(id) ?? 0;
      const row = perRank.get(col) ?? 0;
      perRank.set(col, row + 1);
      nodes[id] = { x: 44 + col * 216, y: 44 + row * 92 };
    }
    return { kind: "layered", nodes, width: Math.max(720, 44 + (Math.max(...rank.values()) + 1) * 216), height: Math.max(420, 44 + Math.max(...perRank.values()) * 92) };
  }
  const nodes: Record<string, GraphPoint> = {};
  ids.forEach((id, index) => { nodes[id] = { x: 44 + (index % 4) * 204, y: 44 + Math.floor(index / 4) * 96 }; });
  return { kind: "grid", nodes, width: Math.max(720, 44 + Math.min(4, Math.max(1, ids.length)) * 204), height: Math.max(420, 44 + Math.ceil(ids.length / 4) * 96) };
}

function cubicRoute(edge: FlowEdge, index: number, source: GraphPoint, target: GraphPoint): RoutedEdge {
  if (edge.from === edge.to) {
    const x = source.x + NODE_WIDTH;
    const y = source.y;
    const d = `M ${x - 8} ${y + 12} C ${x + 44} ${y - 22}, ${x + 44} ${y + NODE_HEIGHT + 22}, ${x - 8} ${y + NODE_HEIGHT - 12}`;
    return { from: edge.from, to: edge.to, index, segments: [simpleSegment(d, true)], label: makeLabel(edge.condition, x + 38, y + 2) };
  }
  const sx = source.x + NODE_WIDTH;
  const sy = source.y + NODE_HEIGHT / 2;
  const tx = target.x;
  const ty = target.y + NODE_HEIGHT / 2;
  const forward = tx >= sx;
  const dx = forward ? Math.max(38, (tx - sx) * 0.45) : 64;
  const c1x = sx + dx;
  const c2x = tx - dx;
  const d = `M ${sx} ${sy} C ${c1x} ${sy}, ${c2x} ${ty}, ${tx} ${ty}`;
  const mx = 0.125 * sx + 0.375 * c1x + 0.375 * c2x + 0.125 * tx;
  return { from: edge.from, to: edge.to, index, segments: [simpleSegment(d, true)], label: makeLabel(edge.condition, mx, sy - 8) };
}

function simpleSegment(d: string, arrow: boolean): RoutedSegment {
  return { d, shared: false, arrow };
}

/** Generic edge router for dragged nodes and other graph shapes; preserves every real edge. */
export function routeFallback(model: FlowModel, points: Readonly<Record<string, GraphPoint>>): readonly RoutedEdge[] {
  return model.edges.map((edge, index) => cubicRoute(edge, index, points[edge.from] ?? { x: 0, y: 0 }, points[edge.to] ?? { x: 0, y: 0 }));
}

/** Flatten arbitrary orthogonal paths into single, merged, and shared edge pieces. */
export function routeOrthogonal(model: FlowModel, paths: readonly OrthogonalPath[]): RoutedEdge[] | null {
  if (paths.length !== model.edges.length) return null;
  const routes: RawSegment[][] = [];
  const labels: (LayoutLabel | null)[] = [];
  for (const path of paths) {
    if (path.points.length < 2) return null;
    const raw = line(path.points, path.arrow ?? true);
    if (raw.length === 0) return null;
    routes.push(raw);
    labels.push(path.label);
  }
  return routeBoard(model, { nodes: {}, routes, labels });
}

export function layoutGraph(model: FlowModel): GraphLayout {
  const plan = makeBoardPlan(model);
  if (plan !== null) {
    const routes = routeBoard(model, plan);
    if (routes !== null) return { kind: "branch-board", width: WORLD_WIDTH, height: WORLD_HEIGHT, nodes: plan.nodes, routes };
  }
  const fallback = fallbackPlacements(model);
  return { kind: fallback.kind, width: fallback.width, height: fallback.height, nodes: fallback.nodes, routes: routeFallback(model, fallback.nodes) };
}
