import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type WheelEvent as ReactWheelEvent } from "react";
import type { FlowModel } from "./model.ts";
import { layoutGraph, nodeTone, NODE_HEIGHT, NODE_WIDTH, routeFallback, type GraphPoint, type RoutedEdge } from "./layout.ts";
import { routeEditedGraph } from "./dynamicRouting.ts";
import {
  clearLocalPresentation,
  readLocalPresentation,
  writeLocalPresentation,
  type LocalPresentation,
} from "./presentation.ts";

export interface GraphViewport {
  readonly x: number;
  readonly y: number;
  readonly zoom: number;
}

export type GraphNodePoint = GraphPoint;

export interface GraphCanvasProps {
  readonly model: FlowModel;
  readonly positions: Readonly<Record<string, GraphNodePoint>>;
  readonly selectedId: string | null;
  readonly initialViewport?: GraphViewport | null;
  readonly revealTick?: number;
  readonly readOnly?: boolean;
  readonly presentationKey?: string;
  readonly onSelect: (id: string) => void;
  readonly onMoveNode: (id: string, point: GraphNodePoint) => void;
  readonly onViewportChange?: (viewport: GraphViewport) => void;
}

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 2.5;

function clampZoom(value: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}

function finiteOr(value: number | undefined, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function clampCoord(value: number): number {
  return Math.min(4000, Math.max(0, value));
}

function short(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function savedPoint(point: GraphPoint | undefined): point is GraphPoint {
  return point !== undefined && Number.isFinite(point.x) && Number.isFinite(point.y);
}

function buildPoints(model: FlowModel, positions: Readonly<Record<string, GraphNodePoint>>, defaults: Readonly<Record<string, GraphPoint>>): Record<string, GraphPoint> {
  const result: Record<string, GraphPoint> = {};
  for (const node of model.nodes) {
    const saved = positions[node.id];
    result[node.id] = savedPoint(saved) ? saved : (defaults[node.id] ?? { x: 0, y: 0 });
  }
  return result;
}

function usesSavedCoordinates(model: FlowModel, positions: Readonly<Record<string, GraphNodePoint>>, defaults: Readonly<Record<string, GraphPoint>>): boolean {
  return model.nodes.some((node) => {
    const saved = positions[node.id];
    const base = defaults[node.id];
    return savedPoint(saved) && base !== undefined && (Math.abs(saved.x - base.x) > 0.01 || Math.abs(saved.y - base.y) > 0.01);
  });
}

interface DragState {
  readonly id: string;
  readonly pointerId: number;
  readonly startX: number;
  readonly startY: number;
  readonly originX: number;
  readonly originY: number;
  moved: boolean;
}

interface PanState {
  readonly pointerId: number;
  readonly lastX: number;
  readonly lastY: number;
}

export function GraphCanvas({ model, positions, selectedId, initialViewport, revealTick = 0, readOnly = false, presentationKey, onSelect, onMoveNode, onViewportChange }: GraphCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const layout = useMemo(() => layoutGraph(model), [model]);
  const scope = presentationKey ?? model.source;
  const [localLayout, setLocalLayout] = useState<LocalPresentation | null>(() => readLocalPresentation(scope, model, layout.nodes));
  const [localEdit, setLocalEdit] = useState(false);
  const [localNotice, setLocalNotice] = useState<string | null>(null);
  const effectivePositions = localLayout?.positions ?? positions;
  const restoredViewport = localLayout?.viewport ?? initialViewport;
  const initial: GraphViewport = {
    x: finiteOr(restoredViewport?.x, 0),
    y: finiteOr(restoredViewport?.y, 0),
    zoom: clampZoom(finiteOr(restoredViewport?.zoom, 1)),
  };
  const [viewport, setViewportState] = useState<GraphViewport>(initial);
  const viewportRef = useRef<GraphViewport>(initial);
  const dragRef = useRef<DragState | null>(null);
  const panRef = useRef<PanState | null>(null);
  const revealedTickRef = useRef(0);
  const autoFitDoneRef = useRef(restoredViewport !== null);

  const points = useMemo(() => buildPoints(model, effectivePositions, layout.nodes), [effectivePositions, layout.nodes, model]);
  const customized = useMemo(() => model.nodes.length > 0 && usesSavedCoordinates(model, effectivePositions, layout.nodes), [effectivePositions, layout.nodes, model.nodes]);
  const boardRoutes = layout.kind === "branch-board" && !customized;
  const canDrag = !readOnly || localEdit;
  const routes = useMemo<readonly RoutedEdge[]>(
    () => {
      if (boardRoutes) return layout.routes;
      if (layout.kind === "branch-board") return routeEditedGraph(model, points) ?? routeFallback(model, points);
      return routeFallback(model, points);
    },
    [boardRoutes, layout.kind, layout.routes, model, points],
  );
  const isolated = useMemo(() => {
    const linked = new Set<string>();
    for (const edge of model.edges) {
      linked.add(edge.from);
      linked.add(edge.to);
    }
    return new Set(model.nodes.filter((node) => !linked.has(node.id)).map((node) => node.id));
  }, [model.edges, model.nodes]);

  const setLocalViewport = (next: GraphViewport): void => {
    viewportRef.current = next;
    setViewportState(next);
  };

  const persistLocal = (nextPositions: Record<string, GraphNodePoint>, nextViewport: GraphViewport): void => {
    const result = writeLocalPresentation(scope, model, nextPositions, nextViewport);
    setLocalLayout(result.document);
    setLocalNotice(result.error);
  };

  const updateViewport = (next: GraphViewport): void => {
    setLocalViewport(next);
    onViewportChange?.(next);
    if (readOnly && (localEdit || localLayout !== null)) persistLocal(points, next);
  };

  const computeFit = (current: Readonly<Record<string, GraphPoint>> = points, includeBoard = boardRoutes): GraphViewport | null => {
    const nodes = model.nodes.filter((node) => current[node.id] !== undefined);
    if (nodes.length === 0) return null;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const node of nodes) {
      const p = current[node.id]!;
      minX = Math.min(minX, p.x);
      minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x + NODE_WIDTH);
      maxY = Math.max(maxY, p.y + NODE_HEIGHT);
    }
    // Board routes share edge rails outside the node bounds; fit the complete
    // drawing so shared buses and their arrowheads never sit under the frame.
    if (includeBoard) {
      minX = Math.min(minX, 0);
      minY = Math.min(minY, 0);
      maxX = Math.max(maxX, layout.width);
      maxY = Math.max(maxY, layout.height);
    }
    const rect = containerRef.current?.getBoundingClientRect();
    if (rect !== undefined && (rect.width <= 0 || rect.height <= 0)) return null;
    const width = Math.max(320, rect?.width ?? 900);
    const height = Math.max(260, rect?.height ?? 600);
    const padding = 22;
    // The zoom toolbar is painted over the SVG; keep the fitted drawing in
    // the unobstructed area below it instead of hiding the top rail or Start.
    const toolbarInset = 50;
    const bw = Math.max(1, maxX - minX);
    const bh = Math.max(1, maxY - minY);
    const availableWidth = Math.max(1, width - padding * 2);
    const availableHeight = Math.max(1, height - toolbarInset - padding);
    const zoom = clampZoom(Math.min(1.25, availableWidth / bw, availableHeight / bh));
    return {
      x: (width - bw * zoom) / 2 - minX * zoom,
      y: toolbarInset + (availableHeight - bh * zoom) / 2 - minY * zoom,
      zoom,
    };
  };

  // First paint with no saved viewport is fitted locally. A saved viewport is
  // authoritative; automatic fitting never writes layout state back to the run.
  useEffect(() => {
    if (initialViewport !== null || autoFitDoneRef.current) return;
    const element = containerRef.current;
    if (element === null) return;
    const fitIfReady = (): boolean => {
      if (autoFitDoneRef.current) return true;
      const next = computeFit();
      if (next === null) return false;
      autoFitDoneRef.current = true;
      setLocalViewport(next);
      return true;
    };
    if (fitIfReady()) return;
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (fitIfReady()) observer.disconnect();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [initialViewport, layout, model, points]);

  const zoomAround = (clientX: number, clientY: number, factor: number): void => {
    const current = viewportRef.current;
    const nextZoom = clampZoom(current.zoom * factor);
    if (nextZoom === current.zoom) return;
    const rect = containerRef.current?.getBoundingClientRect();
    const px = clientX - (rect?.left ?? 0);
    const py = clientY - (rect?.top ?? 0);
    const worldX = (px - current.x) / current.zoom;
    const worldY = (py - current.y) / current.zoom;
    updateViewport({ x: px - worldX * nextZoom, y: py - worldY * nextZoom, zoom: nextZoom });
  };

  const zoomCenter = (factor: number): void => {
    const rect = containerRef.current?.getBoundingClientRect();
    const cx = (rect?.left ?? 0) + (rect?.width ?? 900) / 2;
    const cy = (rect?.top ?? 0) + (rect?.height ?? 520) / 2;
    zoomAround(cx, cy, factor);
  };

  const fit = (): void => {
    const next = computeFit();
    if (next !== null) updateViewport(next);
  };

  const reset = (): void => updateViewport({ x: 0, y: 0, zoom: 1 });

  const moveNode = (id: string, point: GraphNodePoint): void => {
    if (!canDrag) return;
    if (!readOnly) onMoveNode(id, point);
    else persistLocal({ ...points, [id]: point }, viewportRef.current);
  };

  const toggleLocalEdit = (): void => {
    setLocalEdit((editing) => !editing);
  };

  const restoreDefaultLayout = (): void => {
    setLocalNotice(clearLocalPresentation(scope));
    setLocalLayout(null);
    const next = computeFit(buildPoints(model, {}, layout.nodes), layout.kind === "branch-board");
    autoFitDoneRef.current = next !== null;
    if (next !== null) {
      setLocalViewport(next);
      onViewportChange?.(next);
    }
  };

  useEffect(() => {
    if (revealTick <= 0 || selectedId === null || revealedTickRef.current === revealTick) return;
    if (!model.nodes.some((node) => node.id === selectedId)) return;
    const point = points[selectedId];
    if (point === undefined) return;
    const rect = containerRef.current?.getBoundingClientRect();
    const width = rect !== undefined && rect.width > 0 ? rect.width : 900;
    const height = rect !== undefined && rect.height > 0 ? rect.height : 520;
    const zoom = viewportRef.current.zoom;
    revealedTickRef.current = revealTick;
    updateViewport({
      x: width / 2 - (point.x + NODE_WIDTH / 2) * zoom,
      y: height / 2 - (point.y + NODE_HEIGHT / 2) * zoom,
      zoom,
    });
  }, [model.nodes, onViewportChange, points, revealTick, selectedId]);

  const onWheel = (event: ReactWheelEvent<SVGSVGElement>): void => {
    event.preventDefault();
    zoomAround(event.clientX, event.clientY, Math.exp(-event.deltaY * 0.0015));
  };

  const onBackgroundPointerDown = (event: ReactPointerEvent<SVGSVGElement>): void => {
    if (event.button !== 0) return;
    if ((event.target as Element).closest("[data-node-id]") !== null) return;
    panRef.current = { pointerId: event.pointerId, lastX: event.clientX, lastY: event.clientY };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const onBackgroundPointerMove = (event: ReactPointerEvent<SVGSVGElement>): void => {
    const pan = panRef.current;
    if (pan === null || pan.pointerId !== event.pointerId) return;
    const dx = event.clientX - pan.lastX;
    const dy = event.clientY - pan.lastY;
    panRef.current = { pointerId: pan.pointerId, lastX: event.clientX, lastY: event.clientY };
    const current = viewportRef.current;
    updateViewport({ x: current.x + dx, y: current.y + dy, zoom: current.zoom });
  };

  const endPan = (event: ReactPointerEvent<SVGSVGElement>): void => {
    if (panRef.current?.pointerId !== event.pointerId) return;
    panRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };

  const onNodePointerDown = (event: ReactPointerEvent<SVGGElement>, id: string): void => {
    if (event.button !== 0) return;
    event.stopPropagation();
    if (!canDrag) {
      event.currentTarget.focus({ preventScroll: true });
      onSelect(id);
      return;
    }
    const origin = points[id] ?? { x: 0, y: 0 };
    dragRef.current = {
      id, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY,
      originX: origin.x, originY: origin.y, moved: false,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    event.currentTarget.focus({ preventScroll: true });
  };

  const onNodePointerMove = (event: ReactPointerEvent<SVGGElement>): void => {
    const drag = dragRef.current;
    if (drag === null || drag.pointerId !== event.pointerId) return;
    let dx = (event.clientX - drag.startX) / viewportRef.current.zoom;
    let dy = (event.clientY - drag.startY) / viewportRef.current.zoom;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3) return;

    // Materialise a pending first-fit viewport only when a real drag begins so
    // subsequent pointer math and the persisted layout document agree.
    if (!autoFitDoneRef.current) {
      autoFitDoneRef.current = true;
      const fitted = computeFit();
      const base = fitted ?? viewportRef.current;
      if (fitted !== null) {
        setLocalViewport(fitted);
        dx = (event.clientX - drag.startX) / fitted.zoom;
        dy = (event.clientY - drag.startY) / fitted.zoom;
      }
      onViewportChange?.(base);
    }
    drag.moved = true;
    moveNode(drag.id, { x: clampCoord(drag.originX + dx), y: clampCoord(drag.originY + dy) });
  };

  const onNodePointerUp = (event: ReactPointerEvent<SVGGElement>, id: string): void => {
    const drag = dragRef.current;
    if (drag === null || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    if (!drag.moved) onSelect(id);
  };

  const onNodePointerCancel = (event: ReactPointerEvent<SVGGElement>): void => {
    const drag = dragRef.current;
    if (drag === null || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };

  const connected = useMemo(() => {
    const set = new Set<string>();
    if (selectedId === null) return set;
    for (const edge of model.edges) {
      if (edge.from === selectedId || edge.to === selectedId) {
        set.add(edge.from);
        set.add(edge.to);
      }
    }
    return set;
  }, [model.edges, selectedId]);

  return (
    <div className={`flow-graph${canDrag ? " is-flow-editable" : ""}${localEdit ? " is-local-editing" : ""}${localLayout !== null ? " has-local-layout" : ""}`} ref={containerRef}>
      <div className="flow-graph-toolbar" role="toolbar" aria-label="运行图视图控制">
        <button type="button" onClick={() => zoomCenter(1 / 1.2)} aria-label="缩小运行图">−</button>
        <span className="flow-graph-zoom" aria-label="当前缩放">{Math.round(viewport.zoom * 100)}%</span>
        <button type="button" onClick={() => zoomCenter(1.2)} aria-label="放大运行图">+</button>
        <button type="button" onClick={fit}>适应视图</button>
        <button type="button" onClick={reset}>重置视图</button>
        {readOnly ? (
          <>
            <button type="button" className={`flow-layout-toggle${localEdit ? " is-active" : ""}`} aria-pressed={localEdit} onClick={toggleLocalEdit}>{localEdit ? "完成排版" : "调整排版"}</button>
            {localEdit ? <button type="button" className="flow-layout-reset" disabled={localLayout === null} onClick={restoreDefaultLayout}>恢复默认</button> : null}
          </>
        ) : null}
        <span className="flow-edge-legend" aria-label="连线图例">
          <span><i className="is-dashed" aria-hidden="true" />单线</span>
          <span><i className="is-shared" aria-hidden="true" />合并</span>
        </span>
        <span className={`flow-graph-hint${localNotice !== null ? " is-warning" : ""}`} role="status" aria-live="polite">
          {localNotice ?? (!readOnly ? "滚轮缩放 · 拖动空白平移 · 拖动节点调整位置" : localEdit ? "拖动节点或方向键微调 · 仅保存在此浏览器" : localLayout !== null ? "本机排版已保存 · 可随时恢复默认" : "滚轮缩放 · 拖动空白平移 · 封存只读")}
        </span>
      </div>
      <svg
        className="flow-graph-svg"
        role="img"
        aria-label={`运行图，共 ${model.nodes.length} 个节点、${model.edges.length} 条边`}
        onWheel={onWheel}
        onPointerDown={onBackgroundPointerDown}
        onPointerMove={onBackgroundPointerMove}
        onPointerUp={endPan}
        onPointerCancel={endPan}
      >
        <defs>
          <pattern id="flow-dot-grid" width="22" height="22" patternUnits="userSpaceOnUse">
            <circle cx="1.5" cy="1.5" r="1.15" className="flow-grid-dot" />
          </pattern>
          <marker id="flow-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7.2" markerHeight="7.2" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className="flow-arrow-head" />
          </marker>
          <marker id="flow-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7.6" markerHeight="7.6" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className="flow-arrow-head flow-arrow-head--active" />
          </marker>
        </defs>
        <g transform={`translate(${viewport.x} ${viewport.y}) scale(${viewport.zoom})`}>
          <rect x="-5000" y="-5000" width="10000" height="10000" fill="url(#flow-dot-grid)" />
          <g className="flow-edges" aria-label="运行图边">
            {routes.map((route, index) => {
              const active = selectedId !== null && (route.from === selectedId || route.to === selectedId);
              const edge = model.edges[index];
              const condition = edge?.condition ?? null;
              const labelWidth = route.label?.width ?? 0;
              return (
                <g
                  key={`${route.from}->${route.to}:${index}`}
                  className={`flow-edge-group${active ? " is-active" : ""}${boardRoutes ? "" : " is-rerouted"}`}
                  data-edge-from={route.from}
                  data-edge-to={route.to}
                >
                  <title>{`${route.from} → ${route.to}${condition === null ? "" : ` · ${condition}`}`}</title>
                  {route.segments.map((part, partIndex) => (
                    <path
                      key={partIndex}
                      className={`flow-edge ${part.shared ? "is-shared" : "is-dashed"}${active ? " is-active" : ""}`}
                      d={part.d}
                      markerEnd={part.arrow ? `url(#${active ? "flow-arrow-active" : "flow-arrow"})` : undefined}
                    />
                  ))}
                  {route.label !== null && (
                    <g className={`flow-edge-label flow-edge-label--${route.label.tone}`} aria-hidden="true">
                      <rect x={route.label.x - labelWidth / 2} y={route.label.y - 7} width={labelWidth} height={14} rx={7} />
                      <text x={route.label.x} y={route.label.y} dy="0.34em" textAnchor="middle">{route.label.text}</text>
                    </g>
                  )}
                </g>
              );
            })}
          </g>
          <g className="flow-nodes" aria-label="运行图节点">
            {model.nodes.map((node) => {
              const p = points[node.id] ?? { x: 0, y: 0 };
              const selected = selectedId === node.id;
              const related = connected.has(node.id);
              const label = node.label.length > 0 ? node.label : node.id;
              const status = model.nodeStatuses[node.id] ?? { text: "未记录", known: false };
              const isOrphan = isolated.has(node.id);
              const tone = nodeTone(node);
              const classes = [
                "flow-node",
                `flow-node--${tone}`,
                selected ? "is-selected" : "",
                related ? "is-related" : "",
                isOrphan ? "is-orphan" : "",
                node.typeRecognized ? "" : "is-unrecognized",
              ].filter(Boolean).join(" ");
              return (
                <g
                  key={node.id}
                  data-node-id={node.id}
                  className={classes}
                  transform={`translate(${p.x} ${p.y})`}
                  tabIndex={0}
                  role="button"
                  aria-label={`节点 ${node.id}：${label}，类型 ${node.typeRecognized ? node.type : `未识别（${node.typeRaw ?? "缺失"}）`}，状态 ${status.text}`}
                  aria-pressed={selected}
                  onPointerDown={(event) => onNodePointerDown(event, node.id)}
                  onPointerMove={onNodePointerMove}
                  onPointerUp={(event) => onNodePointerUp(event, node.id)}
                  onPointerCancel={onNodePointerCancel}
                  onKeyDown={(event) => {
                    const dx = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
                    const dy = event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : 0;
                    const origin = points[node.id];
                    if (canDrag && (dx !== 0 || dy !== 0) && origin !== undefined) {
                      event.preventDefault();
                      const step = event.shiftKey ? 10 : 2;
                      moveNode(node.id, { x: clampCoord(origin.x + dx * step), y: clampCoord(origin.y + dy * step) });
                      return;
                    }
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      onSelect(node.id);
                    }
                  }}
                >
                  <title>{`${node.id} · ${label} · ${node.typeRecognized ? node.type : `未识别类型 ${node.typeRaw ?? "缺失"}`}${node.role === null ? "" : ` · ${node.role}`} · 状态 ${status.text}`}</title>
                  <rect className="flow-node-card" width={NODE_WIDTH} height={NODE_HEIGHT} rx={13} />
                  <rect className="flow-node-accent" width={3.5} height={NODE_HEIGHT - 20} x={1} y={10} rx={1.75} />
                  <text className="flow-node-title" x={12} y={22}>{short(label, isOrphan ? 16 : 21)}</text>
                  <text className="flow-node-meta" x={12} y={37}>{short(`${node.typeRecognized ? node.type : "未识别类型"} · ${node.role ?? "无角色"}`, 27)}</text>
                  <text className="flow-node-status" data-known={status.known} x={12} y={51}>{short(`状态：${status.text}`, 24)}</text>
                  {isOrphan && <text className="flow-node-orphan-tag" x={NODE_WIDTH - 11} y={20} textAnchor="end">未接入</text>}
                </g>
              );
            })}
          </g>
        </g>
      </svg>
    </div>
  );
}
