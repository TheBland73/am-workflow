import { isPlainRecord } from "./paths.ts";

export interface LayoutViewport {
  readonly x: number;
  readonly y: number;
  readonly zoom: number;
}

export interface LayoutPoint {
  readonly x: number;
  readonly y: number;
}

export interface LayoutView {
  readonly valid: boolean;
  readonly viewport: LayoutViewport | null;
  readonly nodes: Readonly<Record<string, LayoutPoint>>;
  readonly ignoredNodeIds: readonly string[];
  readonly warnings: readonly string[];
}

function invalid(reason: string): LayoutView {
  return { valid: false, viewport: null, nodes: {}, ignoredNodeIds: [], warnings: [reason] };
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * Validates layout.json §6 as a whole. Foreign top-level keys, bad coordinates
 * or out-of-range zoom invalidate everything; callers keep their previous
 * accepted layout. The input is never modified.
 */
export function projectLayout(raw: unknown, graphNodeIds?: readonly string[] | null): LayoutView {
  if (!isPlainRecord(raw)) return invalid("layout 不是普通对象");
  for (const key of Object.keys(raw)) {
    if (key !== "viewport" && key !== "nodes") return invalid(`layout 含未知顶层键：${key}`);
  }
  let viewport: LayoutViewport | null = null;
  if (raw.viewport !== undefined) {
    const candidate = raw.viewport;
    if (!isPlainRecord(candidate)) return invalid("layout.viewport 不是对象");
    const { x, y, zoom } = candidate;
    if (!finite(x) || !finite(y) || !finite(zoom) || zoom < 0.1 || zoom > 4) {
      return invalid("layout.viewport 坐标或缩放超出范围");
    }
    viewport = { x, y, zoom };
  }
  const nodes: Record<string, LayoutPoint> = {};
  const ignoredNodeIds: string[] = [];
  if (raw.nodes !== undefined) {
    if (!isPlainRecord(raw.nodes)) return invalid("layout.nodes 不是对象");
    const known = graphNodeIds === undefined || graphNodeIds === null ? null : new Set(graphNodeIds);
    for (const [id, candidate] of Object.entries(raw.nodes)) {
      if (!isPlainRecord(candidate) || !finite(candidate.x) || !finite(candidate.y)) {
        return invalid(`layout.nodes[${id}] 坐标无效`);
      }
      if (known !== null && !known.has(id)) { ignoredNodeIds.push(id); continue; }
      Object.defineProperty(nodes, id, { value: { x: candidate.x, y: candidate.y }, enumerable: true, writable: false, configurable: false });
    }
  }
  return { valid: true, viewport, nodes, ignoredNodeIds, warnings: [] };
}
