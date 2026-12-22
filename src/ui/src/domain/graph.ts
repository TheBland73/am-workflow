/** Pure graph geometry (spec-ui §6/§7): deterministic auto-layout, ports, convergences and node status. */

import { isNodeType, isRoleCode, isTaskStatus, type RoleCode, type TaskStatus } from "./status";
import { isPlainObject, type GraphDocument, type GraphNode, type RunState, type RunTask, type RunTicket } from "./types";

export const NODE_WIDTH = 160;
export const NODE_HEIGHT = 56;
export const PORT_HALF = 80;
const CONVERGE_GAP = 24;
const GRID_X = 120, GRID_Y = 100, GRID_DX = 220, GRID_DY = 120, GRID_COLS = 4;
const UNKNOWN_FILL = "#9ca3af";
const NODE_FILLS: Record<string, string> = {
  start: "#22c55e", end: "#64748b", verify: "#0ea5e9", execute: "#3b82f6", discussion: "#a855f7",
  evaluation: "#ec4899", gate: "#f59e0b", review: "#14b8a6", decision: "#ef4444", rework: "#f97316",
  merge: "#6366f1", human: "#84cc16",
};
const STATUS_PRIORITY: readonly TaskStatus[] = ["RUNNING", "NEEDS_HUMAN", "WAITING_HUMAN", "FAILED", "BLOCKED", "READY", "TODO", "DONE"];

export type Side = "left" | "right";
export interface NodePosition { x: number; y: number; }

/** Deterministic 4-column grid in graph.json node order (spec-ui §6 / PLAN §6.4). */
export function autoLayoutPositions(graph: GraphDocument | null): Record<string, NodePosition> {
  const rawNodes = Array.isArray(graph?.workflow?.nodes) ? graph!.workflow!.nodes! : [];
  const out: Record<string, NodePosition> = {};
  let index = 0;
  for (const raw of rawNodes) {
    if (!isPlainObject(raw)) continue;
    const node = raw as GraphNode;
    if (typeof node.id !== "string" || node.id === "") continue;
    out[node.id] = {
      x: GRID_X + (index % GRID_COLS) * GRID_DX,
      y: GRID_Y + Math.floor(index / GRID_COLS) * GRID_DY,
    };
    index += 1;
  }
  return out;
}

export interface GraphNodeView {
  id: string; type: string; label: string; role: RoleCode | null;
  status: string; statusKnown: boolean; statusText: string;
  x: number; y: number; fill: string;
}
export interface GraphEdgeView {
  index: number; from: string; to: string; side: Side; shared: boolean; selfLoop: boolean;
  path: string; label?: string; labelX?: number; labelY?: number;
}
export interface GraphPortView { nodeId: string; side: Side; x: number; y: number; }
export interface GraphConvergeView { nodeId: string; side: Side; x: number; y: number; }
export interface GraphSolidView { nodeId: string; side: Side; x1: number; y1: number; x2: number; y2: number; }
export interface GraphGeometry {
  nodes: GraphNodeView[]; edges: GraphEdgeView[]; ports: GraphPortView[];
  converges: GraphConvergeView[]; solids: GraphSolidView[];
}

function nodeStatus(
  nodeId: string, graph: GraphDocument, stateTasks: RunTask[], tickets: RunTicket[],
): { value: unknown; known: boolean } {
  const candidates: unknown[] = [];
  const playbooks = graph.workflow?.playbooks;
  for (const task of stateTasks) {
    if (!isPlainObject(task)) continue;
    let match = task.id === nodeId;
    if (!match) match = tickets.some((ticket) => isPlainObject(ticket) && ticket.node_id === nodeId && ticket.task_id === task.id);
    if (!match && Array.isArray(task.attempts)) {
      match = task.attempts.some((attempt) => isPlainObject(attempt) && attempt.entry_node === nodeId);
    }
    if (!match && typeof task.playbook === "string" && isPlainObject(playbooks)) {
      const playbook = (playbooks as Record<string, unknown>)[task.playbook];
      if (isPlainObject(playbook) && Array.isArray(playbook.nodes)) match = playbook.nodes.includes(nodeId);
    }
    if (match) candidates.push(task.status);
  }
  if (candidates.length === 0) return { value: undefined, known: false };
  const valid = candidates.filter((value): value is TaskStatus => isTaskStatus(value));
  for (const priority of STATUS_PRIORITY) {
    if (valid.includes(priority)) return { value: priority, known: true };
  }
  return { value: candidates.find((value) => value !== undefined), known: false };
}

function statusText(value: unknown, known: boolean): string {
  if (known) return String(value);
  return value !== undefined ? "— 未知状态值" : "—";
}

function boundary(sx: number, sy: number, ex: number, ey: number): { x: number; y: number } {
  const dx = ex - sx, dy = ey - sy;
  if (dx === 0 && dy === 0) return { x: sx, y: sy };
  const tx = dx === 0 ? Infinity : (NODE_WIDTH / 2) / Math.abs(dx);
  const ty = dy === 0 ? Infinity : (NODE_HEIGHT / 2) / Math.abs(dy);
  const k = Math.min(tx, ty);
  return { x: sx + dx * k, y: sy + dy * k };
}

interface PendingEdge {
  index: number; from: string; to: string; side: Side; selfLoop: boolean;
  source: { x: number; y: number }; end: { x: number; y: number }; condition?: string;
}

export function buildGraphGeometry(
  graph: GraphDocument | null,
  state: RunState | null,
  overridePositions?: Record<string, NodePosition> | null,
): GraphGeometry {
  const rawNodes = Array.isArray(graph?.workflow?.nodes) ? graph!.workflow!.nodes! : [];
  const rawEdges = Array.isArray(graph?.workflow?.edges) ? graph!.workflow!.edges! : [];
  const stateTasks: RunTask[] = Array.isArray(state?.tasks) ? state.tasks : [];
  const tickets: RunTicket[] = Array.isArray(state?.tickets) ? state.tickets : [];
  const auto = autoLayoutPositions(graph);
  const positions = new Map<string, { x: number; y: number }>();
  const nodes: GraphNodeView[] = [];
  for (const raw of rawNodes) {
    if (!isPlainObject(raw)) continue;
    const node = raw as GraphNode;
    if (typeof node.id !== "string" || node.id === "") continue;
    const autoPosition = auto[node.id] ?? { x: GRID_X, y: GRID_Y };
    const override = overridePositions?.[node.id];
    const placed = override && Number.isFinite(override.x) && Number.isFinite(override.y) ? override : autoPosition;
    const x = placed.x;
    const y = placed.y;
    const type = isNodeType(node.type) ? node.type : "unknown";
    const label = typeof node.label === "string" && node.label !== "" ? node.label
      : typeof node.type === "string" && node.type !== "" ? node.type : node.id;
    const role = isRoleCode(node.role) ? node.role : null;
    const status = nodeStatus(node.id, graph as GraphDocument, stateTasks, tickets);
    nodes.push({
      id: node.id, type, label, role, status: status.known ? String(status.value) : "unknown",
      statusKnown: status.known, statusText: statusText(status.value, status.known),
      x, y, fill: NODE_FILLS[type] ?? UNKNOWN_FILL,
    });
    positions.set(node.id, { x, y });
  }

  const incoming = new Map<string, { x: number; y: number }[]>();
  const pending: PendingEdge[] = [];
  rawEdges.forEach((raw, index) => {
    if (!isPlainObject(raw)) return;
    const from = raw.from, to = raw.to;
    if (typeof from !== "string" || typeof to !== "string") return;
    const source = positions.get(from), target = positions.get(to);
    if (!source || !target) return;
    if (from === to) {
      pending.push({ index, from, to, side: "right", selfLoop: true, source, end: source });
      return;
    }
    const side: Side = source.x < target.x ? "left" : source.x > target.x ? "right" : "left";
    const key = `${to}|${side}`;
    incoming.set(key, [...(incoming.get(key) ?? []), source]);
    pending.push({
      index, from, to, side, selfLoop: false, source, end: target,
      condition: typeof raw.condition === "string" && raw.condition !== "" ? raw.condition : undefined,
    });
  });

  const ports: GraphPortView[] = [];
  const converges: GraphConvergeView[] = [];
  const solids: GraphSolidView[] = [];
  const portMap = new Map<string, GraphPortView>();
  const convergeMap = new Map<string, GraphConvergeView>();
  for (const [key, sources] of incoming) {
    const [nodeId, sideRaw] = key.split("|");
    const side = sideRaw as Side;
    const target = positions.get(nodeId);
    if (!target) continue;
    const port: GraphPortView = {
      nodeId, side, x: target.x + (side === "left" ? -PORT_HALF : PORT_HALF), y: target.y,
    };
    ports.push(port);
    portMap.set(key, port);
    if (sources.length >= 2) {
      const ys = sources.map((source) => source.y).sort((a, b) => a - b);
      const median = ys.length % 2 === 1
        ? ys[(ys.length - 1) / 2] : (ys[ys.length / 2 - 1] + ys[ys.length / 2]) / 2;
      const converge: GraphConvergeView = {
        nodeId, side, x: port.x + (side === "left" ? -CONVERGE_GAP : CONVERGE_GAP), y: median,
      };
      converges.push(converge);
      convergeMap.set(key, converge);
      solids.push({ nodeId, side, x1: converge.x, y1: converge.y, x2: port.x, y2: port.y });
    }
  }

  const edges: GraphEdgeView[] = [];
  for (const edge of pending) {
    if (edge.selfLoop) {
      const { x, y } = edge.source;
      const path = `M ${x + PORT_HALF} ${y - 10} C ${x + PORT_HALF + 70} ${y - 60}, ${x + PORT_HALF + 70} ${y + 60}, ${x + PORT_HALF} ${y + 10}`;
      edges.push({ index: edge.index, from: edge.from, to: edge.to, side: edge.side, shared: false, selfLoop: true, path });
      continue;
    }
    const key = `${edge.to}|${edge.side}`;
    const shared = (incoming.get(key)?.length ?? 0) >= 2;
    const end = (shared ? convergeMap.get(key) : portMap.get(key)) ?? edge.end;
    const start = boundary(edge.source.x, edge.source.y, end.x, end.y);
    edges.push({
      index: edge.index, from: edge.from, to: edge.to, side: edge.side, shared, selfLoop: false,
      path: `M ${start.x} ${start.y} L ${end.x} ${end.y}`,
    });
  }

  const labelGroups = new Map<string, PendingEdge[]>();
  for (const edge of pending) {
    if (edge.selfLoop || !edge.condition) continue;
    const key = `${edge.to}|${edge.side}`;
    labelGroups.set(key, [...(labelGroups.get(key) ?? []), edge]);
  }
  for (const [key, group] of labelGroups) {
    const end = (group[0] ? (convergeMap.get(key) ?? portMap.get(key)) : undefined) ?? group[0].end;
    group.forEach((edge, position) => {
      const view = edges.find((item) => item.index === edge.index);
      if (!view) return;
      const start = boundary(edge.source.x, edge.source.y, end.x, end.y);
      const dx = end.x - start.x, dy = end.y - start.y;
      const length = Math.hypot(dx, dy) || 1;
      const offset = (position - (group.length - 1) / 2) * 16;
      view.label = edge.condition;
      view.labelX = start.x + dx * 0.45 + (-dy / length) * offset;
      view.labelY = start.y + dy * 0.45 + (dx / length) * offset;
    });
  }
  return { nodes, edges, ports, converges, solids };
}
