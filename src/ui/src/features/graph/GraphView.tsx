import { buildGraphGeometry } from "../../domain";
import type { GraphDocument, RunState } from "../../domain";

export interface GraphViewProps {
  graph: GraphDocument;
  state: RunState | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

export function GraphView({ graph, state, selectedId, onSelect }: GraphViewProps) {
  const geometry = buildGraphGeometry(graph, state);
  return (
    <svg data-testid="graph-svg" className="se-graph" width="100%" height="600" role="img">
      <g data-testid="viewport" data-viewport-x="0" data-viewport-y="0" data-viewport-zoom="1">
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
            stroke="#334155"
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
            stroke="#334155"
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
            fill="#334155"
          />
        ))}
        {geometry.edges.filter((edge) => !edge.selfLoop && typeof edge.label === "string").map((edge) => (
          <text
            key={`label-${edge.index}`}
            data-testid={`edge-label-${edge.from}->${edge.to}`}
            x={edge.labelX}
            y={edge.labelY}
            fontSize={11}
            fill="#334155"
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
              stroke={selectedId === node.id ? "#111827" : "#334155"}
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
  );
}
