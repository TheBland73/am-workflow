/**
 * 小地图：总览整张图，点/拖一下把视口挪过去。
 *
 * 视口框的换算（miniPanel）在 use-viewport 里算，这里只落 DOM 与指针捕获。
 */

import type { MutableRefObject, PointerEvent as ReactPointerEvent } from "react";
import { NODE_H, NODE_W } from "./layout";
import type { CanvasNode, Point } from "./types";
import type { MiniPanel } from "./use-viewport";

export interface MinimapProps {
  nodes: CanvasNode[];
  pos: Record<string, Point>;
  /** 世界包围盒：小地图按它归一化 */
  bounds: { minX: number; minY: number };
  panel: MiniPanel;
  svgRef: MutableRefObject<SVGSVGElement | null>;
  pressing: MutableRefObject<boolean>;
  onJump: (event: ReactPointerEvent<SVGSVGElement>) => void;
  onClose: () => void;
}

export function Minimap({ nodes, pos, bounds, panel, svgRef, pressing, onJump, onClose }: MinimapProps) {
  return (
    <div className="pc-mini" data-ui>
      <div className="pc-mini-head">
        <span>总览</span>
        <button type="button" className="pc-mini-close" aria-label="关闭小地图" onClick={onClose}>
          ×
        </button>
      </div>
      <svg
        ref={svgRef}
        className="pc-mini-map"
        width={panel.w}
        height={panel.h}
        viewBox={`0 0 ${panel.w} ${panel.h}`}
        role="presentation"
        onPointerDown={(event) => {
          // 别让画布的平移/框选接住这串指针事件
          event.stopPropagation();
          event.preventDefault();
          pressing.current = true;
          event.currentTarget.setPointerCapture(event.pointerId);
          onJump(event);
        }}
        onPointerMove={(event) => {
          if (!pressing.current) return;
          event.stopPropagation();
          onJump(event);
        }}
        onPointerUp={(event) => {
          pressing.current = false;
          if (event.currentTarget.hasPointerCapture(event.pointerId)) {
            event.currentTarget.releasePointerCapture(event.pointerId);
          }
        }}
        onPointerCancel={() => {
          pressing.current = false;
        }}
      >
        <rect className="pc-mini-bg" x={0} y={0} width={panel.w} height={panel.h} rx={5} />
        {nodes.map((node) => {
          const point = pos[node.uid];
          if (!point) return null;
          return (
            <rect
              key={node.uid}
              className={`pc-mini-node is-${node.tone}`}
              x={(point.x - bounds.minX) * panel.k}
              y={(point.y - bounds.minY) * panel.k}
              width={Math.max(NODE_W * panel.k, 3)}
              height={Math.max(NODE_H * panel.k, 2)}
              rx={1.5}
            />
          );
        })}
        <rect
          className="pc-mini-view"
          x={(panel.view.x - bounds.minX) * panel.k}
          y={(panel.view.y - bounds.minY) * panel.k}
          width={Math.max(panel.view.w * panel.k, 8)}
          height={Math.max(panel.view.h * panel.k, 8)}
          rx={3}
        />
      </svg>
    </div>
  );
}
