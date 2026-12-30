import { useMemo } from "react";
import type { FlowDiagram } from "./diagram.ts";
import {
  conditionTone,
  DIAGRAM_NODE_HEIGHT,
  DIAGRAM_NODE_WIDTH,
  layoutDiagram,
  type DiagramRoute,
} from "./diagramLayout.ts";

/** Kept for the legacy local-presentation type imports; the simplified diagram is not persisted. */
export interface GraphViewport {
  readonly x: number;
  readonly y: number;
  readonly zoom: number;
}
export type GraphNodePoint = { readonly x: number; readonly y: number };

export interface GraphCanvasProps {
  readonly diagram: FlowDiagram;
  readonly selectedId: string | null;
  readonly onSelect: (id: string) => void;
  /** Number of task-bound files per node, shown on the card and dimmed when unrelated. */
  readonly fileCounts?: Readonly<Record<string, number>>;
}

function truncate(text: string, max: number): string {
  const chars = Array.from(text);
  return chars.length <= max ? text : `${chars.slice(0, max - 1).join("")}…`;
}

function statusDotClass(statusText: string, known: boolean): string {
  if (!known) return "is-none";
  const value = statusText.toUpperCase();
  if (/完成|DONE|COMPLETED|SUCCEEDED/.test(value) && !/FAILED|失败/.test(value)) return "is-ok";
  if (/失败|FAILED|阻塞|BLOCKED/.test(value)) return "is-err";
  if (/等待|NEEDS_HUMAN|WAITING|HUMAN/.test(value)) return "is-warn";
  if (/运行中|RUNNING|进行中|IN_PROGRESS/.test(value)) return "is-run";
  return "is-none";
}

function arrowMarkers(): Array<{ id: string; className: string }> {
  return [
    { id: "flow-arrow-neutral", className: "flow-arrow flow-arrow--neutral" },
    { id: "flow-arrow-pass", className: "flow-arrow flow-arrow--pass" },
    { id: "flow-arrow-fail", className: "flow-arrow flow-arrow--fail" },
    { id: "flow-arrow-active", className: "flow-arrow flow-arrow--active" },
  ];
}

function routeMarker(route: DiagramRoute, active: boolean): string {
  if (active) return "url(#flow-arrow-active)";
  return `url(#flow-arrow-${conditionTone(route.condition)})`;
}

/**
 * Read-only simplified flow diagram: fits the container width, keeps every edge
 * labelled, and reports clicks/keyboard activation to the parent.
 */
export function GraphCanvas({ diagram, selectedId, onSelect, fileCounts }: GraphCanvasProps) {
  const layout = useMemo(() => layoutDiagram(diagram), [diagram]);
  const nodeById = useMemo(() => new Map(diagram.nodes.map((node) => [node.id, node] as const)), [diagram.nodes]);
  const related = useMemo(() => {
    const ids = new Set<string>();
    if (selectedId === null) return ids;
    for (const edge of diagram.edges) {
      if (edge.from === selectedId) ids.add(edge.to);
      if (edge.to === selectedId) ids.add(edge.from);
    }
    return ids;
  }, [diagram.edges, selectedId]);

  return (
    <svg
      className={selectedId === null ? "flow-graph" : "flow-graph has-selection"}
      viewBox={`0 0 ${layout.width} ${layout.height}`}
      width={layout.width}
      height={layout.height}
      preserveAspectRatio="xMidYMid meet"
      role="group"
      aria-label="流程节点图"
      data-node-count={diagram.nodes.length}
      data-edge-count={diagram.edges.length}
    >
      <defs>
        {arrowMarkers().map((marker) => (
          <marker
            key={marker.id}
            id={marker.id}
            className={marker.className}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto"
          >
            <path d="M 0 0.8 L 9 5 L 0 9.2 z" />
          </marker>
        ))}
      </defs>

      <g className="flow-edges">
        {layout.routes.map((route, index) => {
          const tone = conditionTone(route.condition);
          const active = selectedId !== null && (route.from === selectedId || route.to === selectedId);
          const muted = selectedId !== null && !active;
          const classes = [
            "flow-edge",
            `flow-edge--${tone}`,
            route.back ? "is-back" : "",
            route.self ? "is-self" : "",
            active ? "is-active" : "",
            muted ? "is-muted" : "",
          ].filter((value) => value.length > 0).join(" ");
          const label = route.label;
          return (
            <g
              key={`${route.from}->${route.to}->${route.condition ?? index}`}
              className={classes}
              data-edge-from={route.from}
              data-edge-to={route.to}
              data-edge-condition={route.condition ?? undefined}
              data-edge-back={route.back || route.self ? "true" : undefined}
            >
              <path className="flow-edge-line" d={route.d} markerEnd={routeMarker(route, active)} />
              {label === null ? null : (
                <g className="flow-edge-tag" transform={`translate(${label.x} ${label.y})`}>
                  <rect x={-label.width / 2} y={-9} width={label.width} height={18} rx={9} />
                  <text textAnchor="middle" dominantBaseline="central" y={0.5}>{truncate(label.text, 24)}</text>
                </g>
              )}
            </g>
          );
        })}
      </g>

      <g className="flow-nodes">
        {diagram.nodes.map((node) => {
          const point = layout.points[node.id];
          if (point === undefined) return null;
          const selected = node.id === selectedId;
          const classes = [
            "flow-node",
            `flow-node--${node.tone}`,
            selected ? "is-selected" : "",
            related.has(node.id) ? "is-related" : "",
            node.grouped ? "is-grouped" : "",
          ].filter((value) => value.length > 0).join(" ");
          const activate = (): void => onSelect(node.id);
          const fileCount = fileCounts?.[node.id] ?? 0;
          const statusText = fileCount > 0
            ? `${node.statusText} · ${fileCount} 文件`
            : node.statusText;
          return (
            <g
              key={node.id}
              className={classes}
              transform={`translate(${point.x} ${point.y})`}
              data-node-id={node.id}
              data-node-file-count={fileCount}
              role="button"
              tabIndex={0}
              aria-label={`节点 ${node.label}，状态 ${node.statusText}${fileCount > 0 ? `，${fileCount} 个相关文件` : ""}`}
              aria-pressed={selected}
              onClick={activate}
              onKeyDown={(event) => {
                if (event.key !== "Enter" && event.key !== " ") return;
                event.preventDefault();
                activate();
              }}
            >
              <title>{`${node.label} · ${node.meta} · ${node.statusText}${fileCount > 0 ? ` · ${fileCount} 个相关文件` : ""}`}</title>
              <rect className="flow-node-card" width={DIAGRAM_NODE_WIDTH} height={DIAGRAM_NODE_HEIGHT} rx={13} />
              <rect className="flow-node-accent" x={0} y={13} width={4} height={DIAGRAM_NODE_HEIGHT - 26} rx={2} />
              <text className="flow-node-title" x={14} y={22}>{truncate(node.label, 12)}</text>
              <text className="flow-node-meta" x={14} y={37}>{truncate(node.meta, 17)}</text>
              <circle
                className={`flow-node-dot ${statusDotClass(node.statusText, node.statusKnown)}`}
                cx={17}
                cy={49}
                r={3.2}
              />
              <text className="flow-node-status" x={25} y={49.5}>{truncate(statusText, 16)}</text>
            </g>
          );
        })}
      </g>
    </svg>
  );
}
