import { useCallback, useEffect, useRef, useState } from "react";
import {
  autoLayoutPositions,
  buildGraphGeometry,
  DEFAULT_VIEWPORT,
  dragNodePosition,
  graphNodeIds,
  mergePositions,
  parseLayoutText,
  resetViewport,
  serializeLayout,
  zoomViewport,
  type GraphDocument,
  type NodePosition,
  type RunState,
  type Viewport,
} from "../../domain";
import { fetchLayoutText, putLayout } from "../../api";
import { useApiBase } from "../../state";

export interface GraphViewProps {
  graph: GraphDocument;
  state: RunState | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

type LayoutStatus = "idle" | "saved" | "error";

interface LayoutState {
  viewport: Viewport;
  positions: Record<string, NodePosition>;
}

interface DragState {
  nodeId: string;
  startX: number;
  startY: number;
  nodeStart: NodePosition;
  zoom: number;
}

const DEBOUNCE_MS = 300;

export function GraphView({ graph, state, selectedId, onSelect }: GraphViewProps) {
  const apiBase = useApiBase();
  const apiBaseRef = useRef(apiBase);
  apiBaseRef.current = apiBase;
  const runId = typeof state?.run_id === "string" ? state.run_id : "";

  const nodeIds = graphNodeIds(graph);
  const auto = autoLayoutPositions(graph);
  const nodeSignature = nodeIds.join("\u0000");
  const nodeIdsRef = useRef(nodeIds);
  nodeIdsRef.current = nodeIds;
  const autoRef = useRef(auto);
  autoRef.current = auto;

  const layoutRef = useRef<LayoutState>({
    viewport: { ...DEFAULT_VIEWPORT },
    positions: mergePositions({}, nodeIds, auto),
  });
  const [viewport, setViewport] = useState<Viewport>(layoutRef.current.viewport);
  const [positions, setPositions] = useState<Record<string, NodePosition>>(layoutRef.current.positions);
  const [status, setStatus] = useState<LayoutStatus>("idle");
  const [message, setMessage] = useState<string>("");
  const [loadWarning, setLoadWarning] = useState<string>("");

  const mountedRef = useRef(true);
  const interactedRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveSeqRef = useRef(0);
  const dragRef = useRef<DragState | null>(null);

  const saveNow = useCallback(async () => {
    const seq = ++saveSeqRef.current;
    const layout = serializeLayout(
      layoutRef.current.viewport,
      layoutRef.current.positions,
      nodeIdsRef.current,
    );
    const options = apiBaseRef.current ? { baseUrl: apiBaseRef.current } : {};
    const result = await putLayout(layout, options);
    if (!mountedRef.current || seq !== saveSeqRef.current) return;
    if (result.kind === "saved") {
      setStatus("saved");
      setMessage("");
      return;
    }
    const detail = result.code ?? (result.status !== null ? `HTTP ${result.status}` : "请求失败");
    setStatus("error");
    setMessage(`布局未保存（${detail}）`);
  }, []);

  const scheduleSave = useCallback(() => {
    if (timerRef.current !== null) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      void saveNow();
    }, DEBOUNCE_MS);
  }, [saveNow]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      dragRef.current = null;
    };
  }, []);

  // Load layout.json once per run; missing/invalid files fall back to auto layout
  // and never trigger a write until the user drags or zooms.
  useEffect(() => {
    let cancelled = false;
    const options = apiBase ? { baseUrl: apiBase } : {};
    void (async () => {
      let text: string | null = null;
      try {
        text = await fetchLayoutText(options);
      } catch {
        text = null;
      }
      if (cancelled || !mountedRef.current || interactedRef.current) return;
      const parsed = parseLayoutText(text, nodeIdsRef.current, autoRef.current);
      layoutRef.current = { viewport: parsed.viewport, positions: parsed.positions };
      setViewport(parsed.viewport);
      setPositions(parsed.positions);
      setLoadWarning(parsed.warning ?? "");
    })();
    return () => {
      cancelled = true;
    };
  }, [apiBase, runId]);

  // Graph node additions/removals: keep known coordinates, auto-layout new nodes.
  const signatureRef = useRef(nodeSignature);
  useEffect(() => {
    if (signatureRef.current === nodeSignature) return;
    signatureRef.current = nodeSignature;
    const merged = mergePositions(layoutRef.current.positions, nodeIdsRef.current, autoRef.current);
    layoutRef.current = { ...layoutRef.current, positions: merged };
    setPositions(merged);
  }, [nodeSignature]);

  // Window-level move/up listeners so drags keep tracking outside the node.
  useEffect(() => {
    const onMove = (event: MouseEvent) => {
      const drag = dragRef.current;
      if (!drag) return;
      const next = dragNodePosition(
        drag.nodeStart,
        event.clientX - drag.startX,
        event.clientY - drag.startY,
        drag.zoom,
      );
      const current = layoutRef.current;
      const merged = { ...current.positions, [drag.nodeId]: next };
      layoutRef.current = { ...current, positions: merged };
      setPositions(merged);
      scheduleSave();
    };
    const onUp = () => {
      dragRef.current = null;
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [scheduleSave]);

  const startDrag = (
    event: { clientX: number; clientY: number; button?: number; stopPropagation?: () => void },
    nodeId: string,
  ) => {
    if (typeof event.button === "number" && event.button !== 0) return;
    const nodeStart = layoutRef.current.positions[nodeId];
    if (!nodeStart) return;
    interactedRef.current = true;
    dragRef.current = {
      nodeId,
      startX: event.clientX,
      startY: event.clientY,
      nodeStart: { x: nodeStart.x, y: nodeStart.y },
      zoom: layoutRef.current.viewport.zoom,
    };
    event.stopPropagation?.();
  };

  const applyViewport = (next: Viewport) => {
    interactedRef.current = true;
    layoutRef.current = { ...layoutRef.current, viewport: next };
    setViewport(next);
    scheduleSave();
  };

  const zoomBy = (direction: "in" | "out") => {
    const current = layoutRef.current.viewport;
    const next = zoomViewport(current, direction);
    if (next.zoom === current.zoom) return;
    applyViewport(next);
  };

  const onResetView = () => {
    applyViewport(resetViewport());
  };

  const geometry = buildGraphGeometry(graph, state, positions);
  const statusText = status === "saved"
    ? "布局已保存"
    : status === "error"
      ? (message || "布局未保存")
      : (loadWarning || "布局未改动");

  return (
    <>
      <div className="se-graph-toolbar">
        <span data-testid="layout-status" data-status={status} className="se-badge">{statusText}</span>
        <button type="button" data-testid="zoom-in" onClick={() => zoomBy("in")}>放大</button>
        <button type="button" data-testid="zoom-out" onClick={() => zoomBy("out")}>缩小</button>
        <button type="button" data-testid="reset-view" onClick={onResetView}>重置视图</button>
      </div>
      <svg data-testid="graph-svg" className="se-graph" width="100%" height="600" role="img">
        <g
          data-testid="viewport"
          data-viewport-x={String(viewport.x)}
          data-viewport-y={String(viewport.y)}
          data-viewport-zoom={String(viewport.zoom)}
          transform={`translate(${viewport.x} ${viewport.y}) scale(${viewport.zoom})`}
        >
          {geometry.edges.map((edge) => edge.selfLoop ? (
            <path
              key={`edge-${edge.index}`}
              data-testid={`self-loop-${edge.from}`}
              data-kind="self-loop"
              data-style="dashed"
              d={edge.path}
              fill="none"
              stroke="#64748b"
              strokeDasharray="6 4"
            />
          ) : (
            <path
              key={`edge-${edge.index}`}
              data-testid={`edge-${edge.from}->${edge.to}`}
              data-from={edge.from}
              data-to={edge.to}
              data-side={edge.side}
              data-style="dashed"
              data-shared={edge.shared ? "true" : "false"}
              d={edge.path}
              fill="none"
              stroke="#64748b"
              strokeDasharray="6 4"
            />
          ))}
          {geometry.solids.map((solid) => (
            <path
              key={`solid-${solid.nodeId}-${solid.side}`}
              data-testid={`solid-${solid.nodeId}-${solid.side}`}
              data-style="solid"
              data-shared="true"
              data-to={solid.nodeId}
              data-side={solid.side}
              d={`M ${solid.x1} ${solid.y1} L ${solid.x2} ${solid.y2}`}
              fill="none"
              stroke="var(--se-color-border-strong)"
            />
          ))}
          {geometry.ports.map((port) => (
            <circle
              key={`port-${port.nodeId}-${port.side}`}
              data-testid={`port-${port.nodeId}-${port.side}`}
              data-x={String(port.x)}
              data-y={String(port.y)}
              cx={port.x}
              cy={port.y}
              r={4}
              fill="#ffffff"
              stroke="var(--se-color-border-strong)"
            />
          ))}
          {geometry.converges.map((converge) => (
            <circle
              key={`converge-${converge.nodeId}-${converge.side}`}
              data-testid={`converge-${converge.nodeId}-${converge.side}`}
              data-x={String(converge.x)}
              data-y={String(converge.y)}
              cx={converge.x}
              cy={converge.y}
              r={4}
              fill="var(--se-color-border-strong)"
            />
          ))}
          {geometry.edges.filter((edge) => !edge.selfLoop && typeof edge.label === "string").map((edge) => (
            <text
              key={`label-${edge.index}`}
              data-testid={`edge-label-${edge.from}->${edge.to}`}
              x={edge.labelX}
              y={edge.labelY}
              fontSize={11}
              fill="var(--se-color-text-secondary)"
            >
              {edge.label}
            </text>
          ))}
          {geometry.nodes.map((node) => (
            <g
              key={node.id}
              data-testid={`graph-node-${node.id}`}
              data-node-type={node.type}
              data-status={node.statusKnown ? node.status : "unknown"}
              data-selected={selectedId === node.id ? "true" : "false"}
              data-x={String(node.x)}
              data-y={String(node.y)}
              fill={node.fill}
              onMouseDown={(event) => startDrag(event, node.id)}
              onPointerDown={(event) => startDrag(event, node.id)}
              onClick={() => onSelect(node.id)}
              style={{ cursor: "pointer" }}
            >
              <rect
                x={node.x - 80}
                y={node.y - 28}
                width={160}
                height={56}
                rx={8}
                fill={node.fill}
                stroke={selectedId === node.id ? "#111827" : "var(--se-color-border-strong)"}
                strokeWidth={selectedId === node.id ? 3 : 1}
              />
              <text x={node.x} y={node.y - 6} textAnchor="middle" fontSize={12} fill="#0f172a">{node.label}</text>
              <text x={node.x} y={node.y + 12} textAnchor="middle" fontSize={11} fill="#0f172a">{node.statusText}</text>
              {node.role ? (
                <text x={node.x} y={node.y + 25} textAnchor="middle" fontSize={10} fill="#0f172a">{node.role}</text>
              ) : null}
            </g>
          ))}
        </g>
      </svg>
    </>
  );
}
