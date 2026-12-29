import type { FlowDiagram } from "./diagram.ts";

/** Geometry of the simplified flow diagram: left-to-right columns, port-spread cubic edges and rounded orthogonal lanes. */
export interface DiagramPoint {
  readonly x: number;
  readonly y: number;
}

export interface DiagramLabel {
  readonly x: number;
  readonly y: number;
  readonly text: string;
  readonly width: number;
}

export interface DiagramRoute {
  readonly from: string;
  readonly to: string;
  readonly condition: string | null;
  readonly d: string;
  readonly back: boolean;
  readonly self: boolean;
  readonly label: DiagramLabel | null;
}

export interface DiagramLayout {
  readonly width: number;
  readonly height: number;
  readonly points: Readonly<Record<string, DiagramPoint>>;
  readonly routes: readonly DiagramRoute[];
}

export const DIAGRAM_NODE_WIDTH = 114;
export const DIAGRAM_NODE_HEIGHT = 60;
const COLUMN_GAP = 18;
const ROW_GAP = 18;
const PAD = 12;
const SELF_LOOP_CLEARANCE = 44;
const TOP_LANE_INNER = 18;
const TOP_LANE_GAP = 20;
const BACK_LANE_INNER = 26;
const BACK_LANE_GAP = 22;
const RISER_BASE = 7;
const RISER_STEP = 5;
const CORNER_RADIUS = 8;
const LABEL_HEIGHT = 16;

function clampNum(value: number, digits = 2): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function labelWidth(text: string): number {
  return Math.max(24, Math.round(text.length * 6.4 + 14));
}

/** Rounded orthogonal polyline: straight legs joined by quadratic corners. */
function roundedPath(points: readonly DiagramPoint[], radius: number): string {
  const clean: DiagramPoint[] = [];
  for (const point of points) {
    const last = clean[clean.length - 1];
    if (last !== undefined && Math.abs(last.x - point.x) < 0.01 && Math.abs(last.y - point.y) < 0.01) continue;
    clean.push({ x: clampNum(point.x), y: clampNum(point.y) });
  }
  if (clean.length === 0) return "";
  if (clean.length === 1) return `M ${clean[0]!.x} ${clean[0]!.y}`;
  if (clean.length === 2) return `M ${clean[0]!.x} ${clean[0]!.y} L ${clean[1]!.x} ${clean[1]!.y}`;
  const parts: string[] = [`M ${clean[0]!.x} ${clean[0]!.y}`];
  for (let i = 1; i < clean.length - 1; i += 1) {
    const prev = clean[i - 1]!;
    const cur = clean[i]!;
    const next = clean[i + 1]!;
    const inLen = Math.hypot(cur.x - prev.x, cur.y - prev.y);
    const outLen = Math.hypot(next.x - cur.x, next.y - cur.y);
    if (inLen < 0.01 || outLen < 0.01) continue;
    const r = Math.min(radius, inLen / 2, outLen / 2);
    const inX = cur.x - ((cur.x - prev.x) / inLen) * r;
    const inY = cur.y - ((cur.y - prev.y) / inLen) * r;
    const outX = cur.x + ((next.x - cur.x) / outLen) * r;
    const outY = cur.y + ((next.y - cur.y) / outLen) * r;
    parts.push(`L ${clampNum(inX)} ${clampNum(inY)}`);
    parts.push(`Q ${cur.x} ${cur.y} ${clampNum(outX)} ${clampNum(outY)}`);
  }
  const end = clean[clean.length - 1]!;
  parts.push(`L ${end.x} ${end.y}`);
  return parts.join(" ");
}

export function layoutDiagram(diagram: FlowDiagram): DiagramLayout {
  const ids = diagram.nodes.map((node) => node.id);
  const index = new Map(ids.map((id, i) => [id, i] as const));
  const edges = diagram.edges.filter((edge) => index.has(edge.from) && index.has(edge.to));
  const outgoing = new Map<number, Array<{ to: number; edgeIndex: number }>>();
  edges.forEach((edge, edgeIndex) => {
    const from = index.get(edge.from)!;
    const to = index.get(edge.to)!;
    if (from === to) return;
    const list = outgoing.get(from) ?? [];
    list.push({ to, edgeIndex });
    outgoing.set(from, list);
  });

  // Depth-first search marks feedback edges so ranking and drawing can stay acyclic.
  const color = new Array<number>(ids.length).fill(0);
  const backEdges = new Set<number>();
  const visit = (u: number): void => {
    color[u] = 1;
    for (const { to, edgeIndex } of outgoing.get(u) ?? []) {
      if (color[to] === 1) backEdges.add(edgeIndex);
      else if (color[to] === 0) visit(to);
    }
    color[u] = 2;
  };
  for (let i = 0; i < ids.length; i += 1) if (color[i] === 0) visit(i);

  // Longest-path ranks over the acyclic part.
  const rank = new Array<number>(ids.length).fill(0);
  const indegree = new Array<number>(ids.length).fill(0);
  edges.forEach((edge, edgeIndex) => {
    if (backEdges.has(edgeIndex)) return;
    const from = index.get(edge.from)!;
    const to = index.get(edge.to)!;
    if (from === to) return;
    indegree[to] += 1;
  });
  const ready: number[] = [];
  for (let i = 0; i < ids.length; i += 1) if (indegree[i] === 0) ready.push(i);
  while (ready.length > 0) {
    const u = ready.shift()!;
    for (const { to, edgeIndex } of outgoing.get(u) ?? []) {
      if (backEdges.has(edgeIndex)) continue;
      rank[to] = Math.max(rank[to], rank[u]! + 1);
      indegree[to] -= 1;
      if (indegree[to] === 0) ready.push(to);
    }
  }
  const maxRank = rank.reduce((max, value) => Math.max(max, value), 0);
  const columns: number[][] = Array.from({ length: maxRank + 1 }, () => []);
  for (let i = 0; i < ids.length; i += 1) columns[rank[i]!]!.push(i);

  // Initial stacked rows, then relax towards neighbour averages while keeping row order.
  const y = new Array<number>(ids.length).fill(0);
  const rowGap = DIAGRAM_NODE_HEIGHT + ROW_GAP;
  for (const column of columns) {
    column.forEach((nodeIndex, position) => {
      y[nodeIndex] = (position - (column.length - 1) / 2) * rowGap;
    });
  }
  const neighbours: number[][] = ids.map(() => []);
  edges.forEach((edge) => {
    const a = index.get(edge.from)!;
    const b = index.get(edge.to)!;
    if (a === b) return;
    neighbours[a]!.push(b);
    neighbours[b]!.push(a);
  });
  for (let iteration = 0; iteration < 8; iteration += 1) {
    for (const column of columns) {
      if (column.length < 2) {
        for (const nodeIndex of column) {
          const list = neighbours[nodeIndex]!;
          if (list.length > 0) {
            const average = list.reduce((sum, other) => sum + y[other]!, 0) / list.length;
            y[nodeIndex] = y[nodeIndex]! * 0.3 + average * 0.7;
          }
        }
        continue;
      }
      for (const nodeIndex of column) {
        const list = neighbours[nodeIndex]!;
        if (list.length === 0) continue;
        const average = list.reduce((sum, other) => sum + y[other]!, 0) / list.length;
        y[nodeIndex] = y[nodeIndex]! * 0.3 + average * 0.7;
      }
      for (let i = 1; i < column.length; i += 1) {
        y[column[i]!] = Math.max(y[column[i]!]!, y[column[i - 1]!]! + rowGap);
      }
      const mean = column.reduce((sum, nodeIndex) => sum + y[nodeIndex]!, 0) / column.length;
      for (const nodeIndex of column) y[nodeIndex] = y[nodeIndex]! - mean;
    }
  }

  const isBackEdge = (edgeIndex: number): boolean => {
    const edge = edges[edgeIndex]!;
    const from = index.get(edge.from)!;
    const to = index.get(edge.to)!;
    if (from === to) return false;
    return backEdges.has(edgeIndex) || rank[to]! <= rank[from]!;
  };
  const isSkipForward = (edgeIndex: number): boolean => {
    const edge = edges[edgeIndex]!;
    const from = index.get(edge.from)!;
    const to = index.get(edge.to)!;
    if (from === to || isBackEdge(edgeIndex)) return false;
    return rank[to]! > rank[from]! + 1;
  };

  // Classify every edge once so ranking, spacing and drawing share the same semantics.
  const edgeKind: Array<"self" | "back" | "top" | "adj"> = edges.map((edge, edgeIndex) => {
    const from = index.get(edge.from)!;
    const to = index.get(edge.to)!;
    if (from === to) return "self";
    if (isBackEdge(edgeIndex)) return "back";
    if (isSkipForward(edgeIndex)) return "top";
    return "adj";
  });
  const spanOf = (edgeIndex: number): number => {
    const edge = edges[edgeIndex]!;
    return rank[index.get(edge.to)!]! - rank[index.get(edge.from)!]!;
  };

  // Column gaps hold condition tags of adjacent edges and the vertical risers of skip edges.
  const gapAfter = new Array<number>(Math.max(0, maxRank)).fill(COLUMN_GAP);
  const risersByColumn = new Map<number, number>();
  edges.forEach((edge, edgeIndex) => {
    const from = index.get(edge.from)!;
    const kind = edgeKind[edgeIndex]!;
    const boundary = rank[from]!;
    if (boundary < 0 || boundary >= gapAfter.length) return;
    if (kind === "adj" && edge.condition !== null && edge.condition.trim().length > 0) {
      gapAfter[boundary] = Math.max(gapAfter[boundary]!, labelWidth(edge.condition) + 16);
    }
    if (kind === "top") risersByColumn.set(boundary, (risersByColumn.get(boundary) ?? 0) + 1);
  });
  risersByColumn.forEach((count, boundary) => {
    if (boundary >= 0 && boundary < gapAfter.length) {
      gapAfter[boundary] = Math.max(gapAfter[boundary]!, RISER_BASE + (count - 1) * RISER_STEP + 3);
    }
  });
  const columnX = new Array<number>(maxRank + 1).fill(0);
  for (let r = 1; r <= maxRank; r += 1) {
    columnX[r] = columnX[r - 1]! + DIAGRAM_NODE_WIDTH + gapAfter[r - 1]!;
  }

  // Skip-forward edges travel above the cards: shorter jumps hug the cards, longer jumps sit outside.
  const topEdges = edges.map((_, edgeIndex) => edgeIndex).filter((edgeIndex) => edgeKind[edgeIndex] === "top");
  topEdges.sort((a, b) => spanOf(a) - spanOf(b) || a - b);
  const topSlot = new Map<number, number>();
  topEdges.forEach((edgeIndex, slot) => topSlot.set(edgeIndex, slot));
  const topExtra = topEdges.length === 0 ? 0 : TOP_LANE_INNER + (topEdges.length - 1) * TOP_LANE_GAP;

  // Back edges travel below the cards on bottom lanes; the longest feedback takes the deepest lane.
  const backEdgesList = edges.map((_, edgeIndex) => edgeIndex).filter((edgeIndex) => edgeKind[edgeIndex] === "back");
  backEdgesList.sort((a, b) => (-spanOf(a)) - (-spanOf(b)) || a - b);
  const backSlot = new Map<number, number>();
  backEdgesList.forEach((edgeIndex, slot) => backSlot.set(edgeIndex, slot));

  const hasSelfLoop = edges.some((edge) => edge.from === edge.to);
  const minY = Math.min(...y.map((value) => value - DIAGRAM_NODE_HEIGHT / 2));
  const topShift = PAD + (hasSelfLoop ? SELF_LOOP_CLEARANCE : 0) + topExtra;
  const xOf = (nodeIndex: number): number => PAD + columnX[rank[nodeIndex]!]!;
  const yOf = (nodeIndex: number): number => y[nodeIndex]! - minY - DIAGRAM_NODE_HEIGHT / 2 + topShift;

  const points: Record<string, DiagramPoint> = {};
  let maxBottom = 0;
  ids.forEach((id, nodeIndex) => {
    const point = { x: clampNum(xOf(nodeIndex)), y: clampNum(yOf(nodeIndex)) };
    points[id] = point;
    maxBottom = Math.max(maxBottom, point.y + DIAGRAM_NODE_HEIGHT);
  });
  const width = Math.ceil(PAD * 2 + columnX[maxRank]! + DIAGRAM_NODE_WIDTH);
  const maxLane = backEdgesList.length === 0
    ? maxBottom
    : maxBottom + BACK_LANE_INNER + (backEdgesList.length - 1) * BACK_LANE_GAP;

  // Spread edge endpoints around each card side so fan-in and fan-out stay readable.
  const outRight = new Map<number, number[]>();
  const inLeft = new Map<number, number[]>();
  const topTargets = new Map<number, number[]>();
  const bottomSources = new Map<number, number[]>();
  const bottomTargets = new Map<number, number[]>();
  const pushTo = (map: Map<number, number[]>, key: number, value: number): void => {
    const list = map.get(key) ?? [];
    list.push(value);
    map.set(key, list);
  };
  edges.forEach((edge, edgeIndex) => {
    const kind = edgeKind[edgeIndex]!;
    if (kind === "self") return;
    const from = index.get(edge.from)!;
    const to = index.get(edge.to)!;
    if (kind === "adj") {
      pushTo(outRight, from, edgeIndex);
      pushTo(inLeft, to, edgeIndex);
    } else if (kind === "top") {
      pushTo(outRight, from, edgeIndex);
      pushTo(topTargets, to, edgeIndex);
    } else {
      pushTo(bottomSources, from, edgeIndex);
      pushTo(bottomTargets, to, edgeIndex);
    }
  });

  type EndPoint = { x: number; y: number };
  const sourcePort = new Map<number, EndPoint>();
  const targetPort = new Map<number, EndPoint>();
  outRight.forEach((list, nodeIndex) => {
    const node = points[ids[nodeIndex]!]!;
    list.sort((a, b) => {
      const ka = edgeKind[a]!;
      const kb = edgeKind[b]!;
      if (ka !== kb) return ka === "top" ? -1 : 1;
      const ea = edges[a]!;
      const eb = edges[b]!;
      if (ka === "top") {
        const ra = rank[index.get(ea.to)!]!;
        const rb = rank[index.get(eb.to)!]!;
        if (ra !== rb) return ra - rb;
      }
      const ya = points[ea.to]!.y;
      const yb = points[eb.to]!.y;
      if (ya !== yb) return ya - yb;
      return a - b;
    });
    list.forEach((edgeIndex, position) => {
      sourcePort.set(edgeIndex, {
        x: node.x + DIAGRAM_NODE_WIDTH,
        y: node.y + (DIAGRAM_NODE_HEIGHT * (position + 1)) / (list.length + 1),
      });
    });
  });
  inLeft.forEach((list, nodeIndex) => {
    const node = points[ids[nodeIndex]!]!;
    list.sort((a, b) => (sourcePort.get(a)!.y - sourcePort.get(b)!.y) || a - b);
    list.forEach((edgeIndex, position) => {
      targetPort.set(edgeIndex, {
        x: node.x,
        y: node.y + (DIAGRAM_NODE_HEIGHT * (position + 1)) / (list.length + 1),
      });
    });
  });
  // Top drop points: the nearest source enters the left-most port, so drop lines do not cross lanes.
  topTargets.forEach((list, nodeIndex) => {
    const node = points[ids[nodeIndex]!]!;
    list.sort((a, b) => {
      const ea = edges[a]!;
      const eb = edges[b]!;
      const ra = rank[index.get(ea.from)!]!;
      const rb = rank[index.get(eb.from)!]!;
      if (ra !== rb) return rb - ra;
      return (points[eb.from]!.x - points[ea.from]!.x) || a - b;
    });
    list.forEach((edgeIndex, position) => {
      targetPort.set(edgeIndex, {
        x: node.x + (DIAGRAM_NODE_WIDTH * (position + 1)) / (list.length + 1),
        y: node.y,
      });
    });
  });
  // Bottom feedback ports: longer feedback leaves further right and returns further left.
  bottomSources.forEach((list, nodeIndex) => {
    const node = points[ids[nodeIndex]!]!;
    list.sort((a, b) => {
      const ea = edges[a]!;
      const eb = edges[b]!;
      const sa = rank[nodeIndex]! - rank[index.get(ea.to)!]!;
      const sb = rank[nodeIndex]! - rank[index.get(eb.to)!]!;
      if (sa !== sb) return sa - sb;
      return (points[ea.to]!.x - points[eb.to]!.x) || a - b;
    });
    list.forEach((edgeIndex, position) => {
      sourcePort.set(edgeIndex, {
        x: node.x + (DIAGRAM_NODE_WIDTH * (position + 1)) / (list.length + 1),
        y: node.y + DIAGRAM_NODE_HEIGHT,
      });
    });
  });
  bottomTargets.forEach((list, nodeIndex) => {
    const node = points[ids[nodeIndex]!]!;
    list.sort((a, b) => {
      const ea = edges[a]!;
      const eb = edges[b]!;
      const xa = points[ea.from]!.x;
      const xb = points[eb.from]!.x;
      if (xa !== xb) return xb - xa;
      return a - b;
    });
    list.forEach((edgeIndex, position) => {
      targetPort.set(edgeIndex, {
        x: node.x + (DIAGRAM_NODE_WIDTH * (position + 1)) / (list.length + 1),
        y: node.y + DIAGRAM_NODE_HEIGHT,
      });
    });
  });

  // Each skip edge rises in its own narrow corridor right after its source card.
  const riserX = new Map<number, number>();
  const topBySource = new Map<number, number[]>();
  edges.forEach((edge, edgeIndex) => {
    if (edgeKind[edgeIndex] !== "top") return;
    pushTo(topBySource, index.get(edge.from)!, edgeIndex);
  });
  topBySource.forEach((list, nodeIndex) => {
    const node = points[ids[nodeIndex]!]!;
    list.sort((a, b) => (topSlot.get(b)! - topSlot.get(a)!) || a - b);
    list.forEach((edgeIndex, position) => {
      riserX.set(edgeIndex, node.x + DIAGRAM_NODE_WIDTH + RISER_BASE + position * RISER_STEP);
    });
  });

  const routes: DiagramRoute[] = [];
  const placedLabels: Array<{ x: number; y: number; width: number }> = [];
  const placeLabel = (label: { text: string; width: number; x: number; y: number } | null): DiagramLabel | null => {
    if (label === null) return null;
    let y = label.y;
    for (let attempt = 0; attempt < 8; attempt += 1) {
      const overlaps = placedLabels.some((other) =>
        Math.abs(other.x - label.x) < (other.width + label.width) / 2 + 3 && Math.abs(other.y - y) < LABEL_HEIGHT + 2);
      if (!overlaps) break;
      y += LABEL_HEIGHT + 3;
    }
    const placed = { ...label, y: clampNum(y) };
    placedLabels.push({ x: placed.x, y: placed.y, width: placed.width });
    return placed;
  };

  edges.forEach((edge, edgeIndex) => {
    const a = points[edge.from]!;
    const b = points[edge.to]!;
    const kind = edgeKind[edgeIndex]!;
    const raw = edge.condition !== null && edge.condition.length > 0
      ? { text: edge.condition, width: labelWidth(edge.condition) }
      : null;
    if (kind === "self") {
      const top = a.y;
      const xr = a.x + DIAGRAM_NODE_WIDTH * 0.7;
      const xl = a.x + DIAGRAM_NODE_WIDTH * 0.3;
      const loopTop = top - 26;
      const d = roundedPath([
        { x: xr, y: top }, { x: xr, y: loopTop }, { x: xl, y: loopTop }, { x: xl, y: top },
      ], CORNER_RADIUS);
      routes.push({
        from: edge.from, to: edge.to, condition: edge.condition, d, back: false, self: true,
        label: placeLabel(raw === null ? null : { ...raw, x: (xr + xl) / 2, y: loopTop }),
      });
      return;
    }
    const s = sourcePort.get(edgeIndex)!;
    const t = targetPort.get(edgeIndex)!;
    if (kind === "top") {
      const slot = topSlot.get(edgeIndex)!;
      const laneY = topShift - TOP_LANE_INNER - slot * TOP_LANE_GAP;
      const rx = riserX.get(edgeIndex)!;
      const d = roundedPath([
        s,
        { x: rx, y: s.y },
        { x: rx, y: laneY },
        { x: t.x, y: laneY },
        t,
      ], CORNER_RADIUS);
      routes.push({
        from: edge.from, to: edge.to, condition: edge.condition, d, back: false, self: false,
        label: placeLabel(raw === null ? null : { ...raw, x: (rx + t.x) / 2, y: laneY }),
      });
      return;
    }
    if (kind === "back") {
      const slot = backSlot.get(edgeIndex)!;
      const laneY = maxBottom + BACK_LANE_INNER + slot * BACK_LANE_GAP;
      const d = roundedPath([
        s,
        { x: s.x, y: laneY },
        { x: t.x, y: laneY },
        t,
      ], CORNER_RADIUS);
      routes.push({
        from: edge.from, to: edge.to, condition: edge.condition, d, back: true, self: false,
        label: placeLabel(raw === null ? null : { ...raw, x: (s.x + t.x) / 2, y: laneY }),
      });
      return;
    }
    const dx = Math.max(10, (t.x - s.x) * 0.5);
    const d = `M ${clampNum(s.x)} ${clampNum(s.y)} C ${clampNum(s.x + dx)} ${clampNum(s.y)}, ${clampNum(t.x - dx)} ${clampNum(t.y)}, ${clampNum(t.x)} ${clampNum(t.y)}`;
    routes.push({
      from: edge.from, to: edge.to, condition: edge.condition, d, back: false, self: false,
      label: placeLabel(raw === null ? null : { ...raw, x: (s.x + t.x) / 2, y: (s.y + t.y) / 2 }),
    });
  });

  const height = Math.ceil(maxLane + PAD);
  return { width, height, points, routes };
}

export type EdgeLabelTone = "pass" | "fail" | "neutral";

export function conditionTone(condition: string | null): EdgeLabelTone {
  if (condition === null) return "neutral";
  const value = condition.trim().toLowerCase();
  if (["pass", "passed", "ok", "confirmed", "ready", "done", "fixed", "success"].includes(value)) return "pass";
  if (["fail", "failed", "rejected", "revise", "retry", "rework", "blocked", "denied"].includes(value)) return "fail";
  return "neutral";
}
