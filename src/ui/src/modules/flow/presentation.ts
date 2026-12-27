import type { GraphNodePoint, GraphViewport } from "./GraphCanvas.tsx";
import type { FlowModel } from "./model.ts";

export interface LocalPresentation {
  readonly version: 1;
  readonly fingerprint: string;
  readonly positions: Readonly<Record<string, GraphNodePoint>>;
  readonly viewport: GraphViewport;
}

export interface LocalPresentationWrite {
  readonly document: LocalPresentation;
  readonly error: string | null;
}

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 2.5;

export function presentationStorageKey(scope: string): string {
  return `se.flow.presentation.v1:${scope}`;
}

export function presentationFingerprint(model: FlowModel): string {
  const signature = JSON.stringify({
    nodes: model.nodes.map((node) => [node.id, node.type, node.typeRaw ?? null, node.role ?? null, node.label]),
    edges: model.edges.map((edge) => [edge.from, edge.to, edge.condition ?? null]),
  });
  let hash = 2166136261;
  for (let index = 0; index < signature.length; index += 1) {
    hash = Math.imul(hash ^ signature.charCodeAt(index), 16777619);
  }
  return `v1-${model.nodes.length}-${model.edges.length}-${(hash >>> 0).toString(36)}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function finiteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function readLocalPresentation(
  scope: string,
  model: FlowModel,
  defaults: Readonly<Record<string, GraphNodePoint>>,
): LocalPresentation | null {
  if (typeof window === "undefined") return null;
  let raw: string | null;
  try {
    raw = window.localStorage.getItem(presentationStorageKey(scope));
  } catch {
    return null;
  }
  if (raw === null) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw) as unknown;
  } catch {
    return null;
  }
  const fingerprint = presentationFingerprint(model);
  if (!isRecord(parsed) || parsed.version !== 1 || parsed.fingerprint !== fingerprint || !isRecord(parsed.positions)) {
    return null;
  }
  const viewport = parsed.viewport;
  if (
    !isRecord(viewport) || !finiteNumber(viewport.x) || !finiteNumber(viewport.y) || !finiteNumber(viewport.zoom)
    || viewport.zoom < MIN_ZOOM || viewport.zoom > MAX_ZOOM
  ) {
    return null;
  }
  const positions: Record<string, GraphNodePoint> = {};
  for (const node of model.nodes) {
    const point = parsed.positions[node.id];
    if (!isRecord(point) || !finiteNumber(point.x) || !finiteNumber(point.y)) return null;
    positions[node.id] = { x: point.x, y: point.y };
  }
  return {
    version: 1,
    fingerprint,
    positions,
    viewport: { x: viewport.x, y: viewport.y, zoom: viewport.zoom },
  };
}

export function writeLocalPresentation(
  scope: string,
  model: FlowModel,
  positions: Readonly<Record<string, GraphNodePoint>>,
  viewport: GraphViewport,
): LocalPresentationWrite {
  const fingerprint = presentationFingerprint(model);
  const positionsCopy: Record<string, GraphNodePoint> = {};
  for (const node of model.nodes) {
    const point = positions[node.id];
    if (point !== undefined && finiteNumber(point.x) && finiteNumber(point.y)) {
      positionsCopy[node.id] = { x: point.x, y: point.y };
    }
  }
  const document: LocalPresentation = {
    version: 1,
    fingerprint,
    positions: positionsCopy,
    viewport: { x: viewport.x, y: viewport.y, zoom: viewport.zoom },
  };
  if (typeof window === "undefined") {
    return { document, error: "当前环境没有浏览器本地存储，本次排版仅在当前页面有效。" };
  }
  try {
    window.localStorage.setItem(
      presentationStorageKey(scope),
      JSON.stringify({ ...document, positions: positionsCopy }),
    );
    return { document, error: null };
  } catch {
    return { document, error: "浏览器未允许写入本地存储，本次排版仅在当前页面有效。" };
  }
}

export function clearLocalPresentation(scope: string): string | null {
  if (typeof window === "undefined") return "当前环境没有浏览器本地存储，无法清除已保存的排版。";
  try {
    window.localStorage.removeItem(presentationStorageKey(scope));
    return null;
  } catch {
    return "浏览器未允许清除本地存储，本次已恢复默认布局，刷新后旧布局可能再次出现。";
  }
}
