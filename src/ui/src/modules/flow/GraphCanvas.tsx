import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type WheelEvent as ReactWheelEvent } from "react";
import type { FlowModel } from "./model.ts";

export interface GraphViewport {
  readonly x: number;
  readonly y: number;
  readonly zoom: number;
}

export interface GraphNodePoint {
  readonly x: number;
  readonly y: number;
}

export interface GraphCanvasProps {
  readonly model: FlowModel;
  readonly positions: Readonly<Record<string, GraphNodePoint>>;
  readonly selectedId: string | null;
  readonly initialViewport?: GraphViewport | null;
  readonly revealTick?: number;
  readonly readOnly?: boolean;
  readonly onSelect: (id: string) => void;
  readonly onMoveNode: (id: string, point: GraphNodePoint) => void;
  readonly onViewportChange?: (viewport: GraphViewport) => void;
}

const NODE_WIDTH = 184;
const NODE_HEIGHT = 68;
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

function short(text: string, max = 21): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function pointFor(model: FlowModel, positions: Readonly<Record<string, GraphNodePoint>>, id: string): GraphNodePoint {
  const saved = positions[id];
  if (saved !== undefined && Number.isFinite(saved.x) && Number.isFinite(saved.y)) return saved;
  const index = Math.max(0, model.nodes.findIndex((node) => node.id === id));
  return { x: 48 + (index % 4) * 212, y: 42 + Math.floor(index / 4) * 112 };
}

function edgePath(source: GraphNodePoint, target: GraphNodePoint): string {
  const sx = source.x + NODE_WIDTH;
  const sy = source.y + NODE_HEIGHT / 2;
  const tx = target.x;
  const ty = target.y + NODE_HEIGHT / 2;
  if (tx >= sx) {
    const dx = Math.max(42, (tx - sx) * 0.45);
    return `M ${sx} ${sy} C ${sx + dx} ${sy}, ${tx - dx} ${ty}, ${tx} ${ty}`;
  }
  const bend = 86;
  return `M ${sx} ${sy} C ${sx + bend} ${sy}, ${tx - bend} ${ty}, ${tx} ${ty}`;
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

export function GraphCanvas({ model, positions, selectedId, initialViewport, revealTick = 0, readOnly = false, onSelect, onMoveNode, onViewportChange }: GraphCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const initial: GraphViewport = {
    x: finiteOr(initialViewport?.x, 0),
    y: finiteOr(initialViewport?.y, 0),
    zoom: clampZoom(finiteOr(initialViewport?.zoom, 1)),
  };
  const [viewport, setViewportState] = useState<GraphViewport>(initial);
  const viewportRef = useRef<GraphViewport>(initial);
  const dragRef = useRef<DragState | null>(null);
  const panRef = useRef<PanState | null>(null);
  const revealedTickRef = useRef(0);

  const updateViewport = (next: GraphViewport): void => {
    viewportRef.current = next;
    setViewportState(next);
    onViewportChange?.(next);
  };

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
    if (model.nodes.length === 0) return;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const node of model.nodes) {
      const p = pointFor(model, positions, node.id);
      minX = Math.min(minX, p.x);
      minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x + NODE_WIDTH);
      maxY = Math.max(maxY, p.y + NODE_HEIGHT);
    }
    const rect = containerRef.current?.getBoundingClientRect();
    const width = Math.max(320, rect?.width ?? 900);
    const height = Math.max(260, rect?.height ?? 520);
    const padding = 44;
    const bw = Math.max(1, maxX - minX);
    const bh = Math.max(1, maxY - minY);
    const zoom = clampZoom(Math.min(1.5, (width - padding * 2) / bw, (height - padding * 2) / bh));
    const x = (width - bw * zoom) / 2 - minX * zoom;
    const y = (height - bh * zoom) / 2 - minY * zoom;
    updateViewport({ x, y, zoom });
  };

  const reset = (): void => updateViewport({ x: 0, y: 0, zoom: 1 });

  useEffect(() => {
    if (revealTick <= 0 || selectedId === null || revealedTickRef.current === revealTick) return;
    if (!model.nodes.some((node) => node.id === selectedId)) return;
    const point = pointFor(model, positions, selectedId);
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
  }, [model, onViewportChange, positions, revealTick, selectedId]);

  const onWheel = (event: ReactWheelEvent<SVGSVGElement>): void => {
    event.preventDefault();
    const factor = Math.exp(-event.deltaY * 0.0015);
    zoomAround(event.clientX, event.clientY, factor);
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
    if (readOnly) {
      event.currentTarget.focus({ preventScroll: true });
      onSelect(id);
      return;
    }
    const origin = pointFor(model, positions, id);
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
    const dx = (event.clientX - drag.startX) / viewportRef.current.zoom;
    const dy = (event.clientY - drag.startY) / viewportRef.current.zoom;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3) return;
    drag.moved = true;
    onMoveNode(drag.id, { x: clampCoord(drag.originX + dx), y: clampCoord(drag.originY + dy) });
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
    <div className="flow-graph" ref={containerRef}>
      <div className="flow-graph-toolbar" role="toolbar" aria-label="运行图视图控制">
        <button type="button" onClick={() => zoomCenter(1 / 1.2)} aria-label="缩小运行图">−</button>
        <span className="flow-graph-zoom" aria-label="当前缩放">{Math.round(viewport.zoom * 100)}%</span>
        <button type="button" onClick={() => zoomCenter(1.2)} aria-label="放大运行图">+</button>
        <button type="button" onClick={fit}>适应视图</button>
        <button type="button" onClick={reset}>重置视图</button>
        <span className="flow-graph-hint">滚轮缩放 · 拖动空白平移{readOnly ? " · 封存只读" : " · 拖动节点调整位置"}</span>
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
            <circle cx="1.5" cy="1.5" r="1.2" className="flow-grid-dot" />
          </pattern>
          <marker id="flow-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className="flow-arrow-head" />
          </marker>
        </defs>
        <g transform={`translate(${viewport.x} ${viewport.y}) scale(${viewport.zoom})`}>
          <rect x="-5000" y="-5000" width="10000" height="10000" fill="url(#flow-dot-grid)" />
          <g className="flow-edges" aria-label="运行图边">
            {model.edges.map((edge, index) => {
              const from = pointFor(model, positions, edge.from);
              const to = pointFor(model, positions, edge.to);
              const active = selectedId !== null && (edge.from === selectedId || edge.to === selectedId);
              return (
                <g key={`${edge.from}->${edge.to}:${index}`} data-edge-from={edge.from} data-edge-to={edge.to}>
                  <path
                    className={`flow-edge${active ? " is-active" : ""}`}
                    d={edgePath(from, to)}
                    markerEnd="url(#flow-arrow)"
                  >
                    <title>{`${edge.from} → ${edge.to}${edge.condition === null ? "" : ` · ${edge.condition}`}`}</title>
                  </path>
                </g>
              );
            })}
          </g>
          <g className="flow-nodes" aria-label="运行图节点">
            {model.nodes.map((node) => {
              const p = pointFor(model, positions, node.id);
              const selected = selectedId === node.id;
              const related = connected.has(node.id);
              const label = node.label.length > 0 ? node.label : node.id;
              const status = model.nodeStatuses[node.id] ?? { text: "未记录", known: false };
              return (
                <g
                  key={node.id}
                  data-node-id={node.id}
                  className={`flow-node${selected ? " is-selected" : ""}${related ? " is-related" : ""}${node.typeRecognized ? "" : " is-unrecognized"}`}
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
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      onSelect(node.id);
                    }
                  }}
                >
                  <title>{`${node.id} · ${label} · ${node.typeRecognized ? node.type : `未识别类型 ${node.typeRaw ?? "缺失"}`}${node.role === null ? "" : ` · ${node.role}`} · 状态 ${status.text}`}</title>
                  <rect width={NODE_WIDTH} height={NODE_HEIGHT} rx={11} />
                  <rect className="flow-node-accent" width={5} height={NODE_HEIGHT - 16} x={0} y={8} rx={2.5} />
                  <text className="flow-node-title" x={16} y={26}>{short(label)}</text>
                  <text className="flow-node-meta" x={16} y={48}>{short(`${node.typeRecognized ? node.type : "未识别类型"} · ${node.role ?? "无角色"}`, 26)}</text>
                  <text className="flow-node-status" data-known={status.known} x={16} y={62}>{short(`状态：${status.text}`, 27)}</text>
                </g>
              );
            })}
          </g>
        </g>
      </svg>
    </div>
  );
}
