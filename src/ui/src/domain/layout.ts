/** Pure layout.json parsing, merging, coordinate conversion and serialization (spec-ui §6). */

import type { NodePosition } from "./graph";
import { isPlainObject, type GraphDocument } from "./types";

export interface Viewport { x: number; y: number; zoom: number; }
export const DEFAULT_VIEWPORT: Viewport = { x: 0, y: 0, zoom: 1 };
export const MIN_ZOOM = 0.1;
export const MAX_ZOOM = 4;
const ZOOM_FACTOR = 1.25;

export function clampZoom(value: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}

export function zoomViewport(viewport: Viewport, direction: "in" | "out"): Viewport {
  const next = direction === "in" ? viewport.zoom * ZOOM_FACTOR : viewport.zoom / ZOOM_FACTOR;
  return { x: viewport.x, y: viewport.y, zoom: clampZoom(next) };
}

export function resetViewport(): Viewport {
  return { ...DEFAULT_VIEWPORT };
}

/** Screen-space drag delta converted to canvas coordinates using the current zoom. */
export function dragNodePosition(
  start: NodePosition, deltaX: number, deltaY: number, zoom: number,
): NodePosition {
  const safeZoom = Number.isFinite(zoom) && zoom > 0 ? zoom : 1;
  return { x: start.x + deltaX / safeZoom, y: start.y + deltaY / safeZoom };
}

/** Graph node ids in graph.json order; non-object / nameless nodes are skipped. */
export function graphNodeIds(graph: GraphDocument | null): string[] {
  const rawNodes = Array.isArray(graph?.workflow?.nodes) ? graph!.workflow!.nodes! : [];
  const ids: string[] = [];
  for (const raw of rawNodes) {
    if (!isPlainObject(raw)) continue;
    const id = raw.id;
    if (typeof id === "string" && id !== "") ids.push(id);
  }
  return ids;
}

function copyPositions(source: Record<string, NodePosition>, ids: readonly string[]): Record<string, NodePosition> {
  const out: Record<string, NodePosition> = {};
  for (const id of ids) {
    const position = source[id];
    out[id] = position ? { x: position.x, y: position.y } : { x: 0, y: 0 };
  }
  return out;
}

/** Keep coordinates for nodes still in graph; auto-layout new nodes; drop removed ones. */
export function mergePositions(
  previous: Record<string, NodePosition>,
  nodeIds: readonly string[],
  auto: Record<string, NodePosition>,
): Record<string, NodePosition> {
  const out: Record<string, NodePosition> = {};
  for (const id of nodeIds) {
    const kept = previous[id];
    if (kept && isFinite(kept.x) && isFinite(kept.y)) out[id] = { x: kept.x, y: kept.y };
    else out[id] = auto[id] ? { x: auto[id].x, y: auto[id].y } : { x: 0, y: 0 };
  }
  return out;
}

/** Full snapshot: viewport + every current graph node; unknown ids never leave the browser. */
export function serializeLayout(
  viewport: Viewport,
  positions: Record<string, NodePosition>,
  nodeIds: readonly string[],
): { viewport: Viewport; nodes: Record<string, NodePosition> } {
  const nodes: Record<string, NodePosition> = {};
  for (const id of nodeIds) {
    const position = positions[id];
    if (position && isFinite(position.x) && isFinite(position.y)) {
      nodes[id] = { x: position.x, y: position.y };
    }
  }
  return {
    viewport: { x: viewport.x, y: viewport.y, zoom: clampZoom(viewport.zoom) },
    nodes,
  };
}

export interface ParsedLayout {
  valid: boolean;
  present: boolean;
  warning: string | null;
  viewport: Viewport;
  positions: Record<string, NodePosition>;
}

const INVALID_LAYOUT_WARNING = "layout.json 无效，已使用自动布局";

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function parsePosition(value: unknown): NodePosition | null {
  if (!isPlainObject(value)) return null;
  if (Object.keys(value).some((key) => key !== "x" && key !== "y")) return null;
  if (!isFiniteNumber(value.x) || !isFiniteNumber(value.y)) return null;
  return { x: value.x, y: value.y };
}

/**
 * Parse layout.json text. Missing file → auto layout; invalid JSON / shape /
 * out-of-range zoom / non-numeric coordinates → whole file falls back to auto
 * layout; a missing node coordinate gets auto layout; unknown node ids are
 * ignored. Never writes.
 */
export function parseLayoutText(
  text: string | null,
  nodeIds: readonly string[],
  auto: Record<string, NodePosition>,
): ParsedLayout {
  const automatic = (valid: boolean, present: boolean, warning: string | null): ParsedLayout => ({
    valid,
    present,
    warning,
    viewport: { ...DEFAULT_VIEWPORT },
    positions: copyPositions(auto, nodeIds),
  });
  if (text === null) return automatic(true, false, null);
  let parsed: unknown;
  try {
    parsed = JSON.parse(text.charCodeAt(0) === 0xfeff ? text.slice(1) : text);
  } catch {
    return automatic(false, true, INVALID_LAYOUT_WARNING);
  }
  if (!isPlainObject(parsed)) return automatic(false, true, INVALID_LAYOUT_WARNING);
  const topKeys = Object.keys(parsed);
  if (topKeys.some((key) => key !== "viewport" && key !== "nodes")) {
    return automatic(false, true, INVALID_LAYOUT_WARNING);
  }
  let viewport: Viewport = { ...DEFAULT_VIEWPORT };
  if (parsed.viewport !== undefined) {
    const rawViewport = parsed.viewport;
    if (!isPlainObject(rawViewport)) return automatic(false, true, INVALID_LAYOUT_WARNING);
    if (Object.keys(rawViewport).some((key) => !["x", "y", "zoom"].includes(key))) {
      return automatic(false, true, INVALID_LAYOUT_WARNING);
    }
    if (!isFiniteNumber(rawViewport.x) || !isFiniteNumber(rawViewport.y) || !isFiniteNumber(rawViewport.zoom)) {
      return automatic(false, true, INVALID_LAYOUT_WARNING);
    }
    if (rawViewport.zoom < MIN_ZOOM || rawViewport.zoom > MAX_ZOOM) {
      return automatic(false, true, INVALID_LAYOUT_WARNING);
    }
    viewport = { x: rawViewport.x, y: rawViewport.y, zoom: rawViewport.zoom };
  }
  const rawNodes = parsed.nodes === undefined ? {} : parsed.nodes;
  if (!isPlainObject(rawNodes)) return automatic(false, true, INVALID_LAYOUT_WARNING);
  const positions: Record<string, NodePosition> = {};
  for (const id of nodeIds) {
    if (Object.prototype.hasOwnProperty.call(rawNodes, id)) {
      const position = parsePosition(rawNodes[id]);
      if (!position) return automatic(false, true, INVALID_LAYOUT_WARNING);
      positions[id] = position;
    } else {
      const fallback = auto[id];
      positions[id] = fallback ? { x: fallback.x, y: fallback.y } : { x: 0, y: 0 };
    }
  }
  return { valid: true, present: true, warning: null, viewport, positions };
}
