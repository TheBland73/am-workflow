import { NODE_HEIGHT, NODE_WIDTH, makeLabel, routeOrthogonal } from "./layout.ts";
import type { GraphPoint, OrthogonalPath, RoutedEdge } from "./layout.ts";
import type { FlowModel } from "./model.ts";

const EPS = 0.5;
const RIGHT_RAIL_OFFSET = 14;
const PORT_INSET = 10;
const BRANCH_DROP = 11;
const LEFT_RAIL_OFFSET = 14;

interface NodeBox {
  readonly x0: number;
  readonly y0: number;
  readonly x1: number;
  readonly y1: number;
}

interface RouteContext {
  readonly points: Readonly<Record<string, GraphPoint>>;
  readonly boxes: ReadonlyMap<string, NodeBox>;
  readonly leftChannel: number;
  readonly rightChannel: number;
}

type FlowEdge = FlowModel["edges"][number];

function centerX(point: GraphPoint): number {
  return point.x + NODE_WIDTH / 2;
}

function centerY(point: GraphPoint): number {
  return point.y + NODE_HEIGHT / 2;
}

function verticalBlocked(ctx: RouteContext, skipA: string, skipB: string, x: number, y1: number, y2: number): boolean {
  const low = Math.min(y1, y2);
  const high = Math.max(y1, y2);
  for (const [id, box] of ctx.boxes) {
    if (id === skipA || id === skipB) continue;
    if (x > box.x0 + 1 && x < box.x1 - 1 && box.y1 > low + 1 && box.y0 < high - 1) return true;
  }
  return false;
}

function horizontalBlocked(ctx: RouteContext, skipA: string, skipB: string, y: number, x1: number, x2: number): boolean {
  const low = Math.min(x1, x2);
  const high = Math.max(x1, x2);
  for (const [id, box] of ctx.boxes) {
    if (id === skipA || id === skipB) continue;
    if (y > box.y0 + 1 && y < box.y1 - 1 && box.x1 > low + 1 && box.x0 < high - 1) return true;
  }
  return false;
}

function routeRight(edge: FlowEdge, source: GraphPoint, target: GraphPoint): OrthogonalPath {
  const sx = source.x + NODE_WIDTH;
  const sy = centerY(source);
  const tx = target.x;
  const ty = centerY(target);
  if (Math.abs(sy - ty) < EPS) {
    return { points: [{ x: sx, y: sy }, { x: tx, y: ty }], label: makeLabel(edge.condition ?? null, (sx + tx) / 2, sy - 8) };
  }
  const gap = tx - sx;
  const railX = sx + Math.min(PORT_INSET, Math.max(0, gap) / 3);
  const labelX = Math.min(tx - 18, (railX + tx) / 2);
  return {
    points: [{ x: sx, y: sy }, { x: railX, y: sy }, { x: railX, y: ty }, { x: tx, y: ty }],
    label: makeLabel(edge.condition ?? null, labelX, ty - 8),
  };
}

function routeLeft(ctx: RouteContext, edge: FlowEdge, source: GraphPoint, target: GraphPoint): OrthogonalPath {
  const sx = source.x;
  const sy = centerY(source);
  const tx = target.x;
  const ty = centerY(target);
  const railX = ctx.leftChannel;
  return {
    points: [{ x: sx, y: sy }, { x: railX, y: sy }, { x: railX, y: ty }, { x: tx, y: ty }],
    label: makeLabel(edge.condition ?? null, (railX + sx) / 2, sy - 8),
  };
}

function routeDownApproach(
  ctx: RouteContext,
  edge: FlowEdge,
  fromId: string,
  toId: string,
  source: GraphPoint,
  target: GraphPoint,
): OrthogonalPath | null {
  const sx = centerX(source);
  const tx = centerX(target);
  const start = source.y + NODE_HEIGHT;
  const finish = target.y;
  const laneY = finish - PORT_INSET;
  if (laneY <= start + 0.01) return null;
  if (verticalBlocked(ctx, fromId, toId, sx, start, laneY)) return null;
  if (horizontalBlocked(ctx, fromId, toId, laneY, sx, tx)) return null;
  if (verticalBlocked(ctx, fromId, toId, tx, laneY, finish)) return null;
  return {
    points: [{ x: sx, y: start }, { x: sx, y: laneY }, { x: tx, y: laneY }, { x: tx, y: finish }],
    label: makeLabel(edge.condition ?? null, sx - 40, (start + laneY) / 2),
  };
}

function routeDownDetour(
  ctx: RouteContext,
  edge: FlowEdge,
  fromId: string,
  toId: string,
  source: GraphPoint,
  target: GraphPoint,
): OrthogonalPath {
  const sx = centerX(source);
  const tx = centerX(target);
  const start = source.y + NODE_HEIGHT;
  const finish = target.y;
  const channel = ctx.rightChannel;
  const joinY = finish - PORT_INSET;
  const branchY = start + BRANCH_DROP;
  const bottomPath: GraphPoint[] = [
    { x: sx, y: start },
    { x: sx, y: branchY },
    { x: channel, y: branchY },
    { x: channel, y: joinY },
    { x: tx, y: joinY },
    { x: tx, y: finish },
  ];
  const bottomClear =
    branchY <= finish &&
    !verticalBlocked(ctx, fromId, toId, sx, start, branchY) &&
    !horizontalBlocked(ctx, fromId, toId, branchY, sx, channel) &&
    !verticalBlocked(ctx, fromId, toId, channel, branchY, joinY) &&
    !horizontalBlocked(ctx, fromId, toId, joinY, channel, tx) &&
    !verticalBlocked(ctx, fromId, toId, tx, joinY, finish);
  if (bottomClear) {
    return { points: bottomPath, label: makeLabel(edge.condition ?? null, channel - 46, branchY) };
  }
  const exitY = centerY(source);
  const rightPath: GraphPoint[] = [
    { x: source.x + NODE_WIDTH, y: exitY },
    { x: channel, y: exitY },
    { x: channel, y: joinY },
    { x: tx, y: joinY },
    { x: tx, y: finish },
  ];
  return { points: rightPath, label: makeLabel(edge.condition ?? null, channel - 46, joinY) };
}

function routeDown(
  ctx: RouteContext,
  edge: FlowEdge,
  fromId: string,
  toId: string,
  source: GraphPoint,
  target: GraphPoint,
): OrthogonalPath {
  const sx = centerX(source);
  const tx = centerX(target);
  const start = source.y + NODE_HEIGHT;
  const finish = target.y;
  if (Math.abs(sx - tx) < EPS && !verticalBlocked(ctx, fromId, toId, sx, start, finish)) {
    return { points: [{ x: sx, y: start }, { x: tx, y: finish }], label: makeLabel(edge.condition ?? null, sx - 40, (start + finish) / 2) };
  }
  return routeDownApproach(ctx, edge, fromId, toId, source, target) ?? routeDownDetour(ctx, edge, fromId, toId, source, target);
}

function routeUp(
  ctx: RouteContext,
  edge: FlowEdge,
  fromId: string,
  toId: string,
  source: GraphPoint,
  target: GraphPoint,
): OrthogonalPath {
  const sx = centerX(source);
  const tx = centerX(target);
  const start = source.y;
  const finish = target.y + NODE_HEIGHT;
  if (Math.abs(sx - tx) < EPS && !verticalBlocked(ctx, fromId, toId, sx, finish, start)) {
    return { points: [{ x: sx, y: start }, { x: tx, y: finish }], label: makeLabel(edge.condition ?? null, sx - 40, (start + finish) / 2) };
  }
  const laneY = finish + PORT_INSET;
  if (
    laneY < start - 0.01 &&
    !verticalBlocked(ctx, fromId, toId, sx, laneY, start) &&
    !horizontalBlocked(ctx, fromId, toId, laneY, sx, tx) &&
    !verticalBlocked(ctx, fromId, toId, tx, finish, laneY)
  ) {
    return {
      points: [{ x: sx, y: start }, { x: sx, y: laneY }, { x: tx, y: laneY }, { x: tx, y: finish }],
      label: makeLabel(edge.condition ?? null, sx - 40, (start + laneY) / 2),
    };
  }
  const channel = ctx.rightChannel;
  const branchY = start - BRANCH_DROP;
  const joinY = finish + PORT_INSET;
  return {
    points: [
      { x: sx, y: start },
      { x: sx, y: branchY },
      { x: channel, y: branchY },
      { x: channel, y: joinY },
      { x: tx, y: joinY },
      { x: tx, y: finish },
    ],
    label: makeLabel(edge.condition ?? null, channel - 46, branchY),
  };
}

function routeSelfLoop(source: GraphPoint): OrthogonalPath {
  const right = source.x + NODE_WIDTH;
  const cy = centerY(source);
  const loopX = right + 18;
  const loopY = source.y - 14;
  return {
    points: [
      { x: right, y: cy },
      { x: loopX, y: cy },
      { x: loopX, y: loopY },
      { x: centerX(source), y: loopY },
      { x: centerX(source), y: source.y },
    ],
    label: null,
  };
}

function routeOne(ctx: RouteContext, edge: FlowEdge): OrthogonalPath | null {
  const source = ctx.points[edge.from];
  const target = ctx.points[edge.to];
  if (source === undefined || target === undefined) return null;
  if (edge.from === edge.to) return routeSelfLoop(source);
  const rightGap = target.x - (source.x + NODE_WIDTH);
  const leftGap = source.x - (target.x + NODE_WIDTH);
  const downGap = target.y - (source.y + NODE_HEIGHT);
  const upGap = source.y - (target.y + NODE_HEIGHT);
  if (rightGap > EPS) return routeRight(edge, source, target);
  if (leftGap > EPS) return routeLeft(ctx, edge, source, target);
  if (downGap > EPS) return routeDown(ctx, edge, edge.from, edge.to, source, target);
  if (upGap > EPS) return routeUp(ctx, edge, edge.from, edge.to, source, target);
  // Overlapping cards have no free side: keep a valid route for the fallback layout.
  return routeRight(edge, source, target);
}

/** Orthogonal routes for a locally edited layout; keeps merge trunks and shared segments. */
export function routeEditedGraph(model: FlowModel, positions: Readonly<Record<string, GraphPoint>>): RoutedEdge[] | null {
  const points: Record<string, GraphPoint> = {};
  const boxes = new Map<string, NodeBox>();
  let minX = Infinity;
  let maxX = -Infinity;
  for (const node of model.nodes) {
    const point = positions[node.id];
    if (point === undefined || !Number.isFinite(point.x) || !Number.isFinite(point.y)) return null;
    const copy = { x: point.x, y: point.y };
    points[node.id] = copy;
    boxes.set(node.id, { x0: copy.x, y0: copy.y, x1: copy.x + NODE_WIDTH, y1: copy.y + NODE_HEIGHT });
    minX = Math.min(minX, copy.x);
    maxX = Math.max(maxX, copy.x + NODE_WIDTH);
  }
  if (!Number.isFinite(minX) || !Number.isFinite(maxX)) return null;
  const ctx: RouteContext = {
    points,
    boxes,
    leftChannel: minX - LEFT_RAIL_OFFSET,
    rightChannel: maxX + RIGHT_RAIL_OFFSET,
  };
  const paths: OrthogonalPath[] = [];
  for (const edge of model.edges) {
    const path = routeOne(ctx, edge);
    if (path === null) return null;
    paths.push(path);
  }
  return routeOrthogonal(model, paths);
}
