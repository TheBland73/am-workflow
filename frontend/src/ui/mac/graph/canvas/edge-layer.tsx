/**
 * 连线层：箭头 marker、每条边的几何与命中区、中点标签、悬停出现的删除按钮、拖线预览。
 *
 * 只做渲染与局部悬停态；几何全部来自 ./edges，回退边的车道在这里按 edges 顺序分配
 * （同一条 source→target 的多条回退边不会叠在一条线上）。
 */

import type { Dispatch, MouseEvent as ReactMouseEvent, SetStateAction } from "react";
import {
  MARKER_FILL,
  MARKERS,
  backPoints,
  edgeKeyOf,
  edgeLook,
  forwardPoints,
  ortho,
  pathMidpoint,
  roundPath,
} from "./edges";
import { NODE_H, NODE_W } from "./layout";
import type { CanvasEdge, EdgeRef, Point, View } from "./types";
import type { LinkDraft } from "./use-interactions";

export interface EdgeLayerProps {
  /** marker id 的去重种子（useId 清洗过）：同页多个画布不撞 id */
  uidSeed: string;
  edges: CanvasEdge[];
  hiddenKinds?: NonNullable<CanvasEdge["kind"]>[];
  /** 带拖拽覆盖的取坐标：正在拖的节点，它的边跟着手指走 */
  positionOf: (uid: string) => Point;
  pos: Record<string, Point>;
  view: View;
  size: { w: number; h: number };
  edgeSel: EdgeRef | null;
  hoverEdge: string | null;
  setHoverEdge: Dispatch<SetStateAction<string | null>>;
  readonly: boolean;
  /** 有 onEdgeDelete 才画中点删除按钮 */
  canDelete: boolean;
  onPick: (ref: EdgeRef, to: string) => void;
  onDelete: (ref: EdgeRef) => void;
  onContextMenu: (event: ReactMouseEvent<SVGPathElement>, edge: CanvasEdge) => void;
  link: LinkDraft | null;
}

export function EdgeLayer({
  uidSeed,
  edges,
  hiddenKinds,
  positionOf,
  pos,
  view,
  size,
  edgeSel,
  hoverEdge,
  setHoverEdge,
  readonly,
  canDelete,
  onPick,
  onDelete,
  onContextMenu,
  link,
}: EdgeLayerProps) {
  /* 回退边各自的走廊车道：多条回退边不会叠在同一条线上 */
  const backLanes = new Map<number, number>();
  let lane = 0;
  edges.forEach((edge, index) => {
    const kind = edge.kind ?? "flow";
    if (kind === "rework" || kind === "reject") {
      backLanes.set(index, lane);
      lane += 1;
    }
  });

  return (
    <svg className="pc-edges" width="1" height="1" aria-hidden="true">
      <defs>
        {/* 每种边一个箭头：颜色跟线走，粗细按 strokeWidth 缩放；
            markerUnits=userSpaceOnUse 时箭尖不随线宽变化，1.6 / 2.0 的线看起来一样利落 */}
        {MARKERS.map((marker) => (
          <marker
            key={marker}
            id={`pc-arrow-${uidSeed}-${marker}`}
            viewBox="0 0 10 10"
            refX="8.2"
            refY="5"
            markerWidth="7.5"
            markerHeight="7.5"
            orient="auto"
            markerUnits="userSpaceOnUse"
          >
            <path d="M 0 1 L 9 5 L 0 9 z" fill={MARKER_FILL[marker]} />
          </marker>
        ))}
      </defs>
      {edges.map((edge, edgeIndex) => {
        const kind = edge.kind ?? "flow";
        if (hiddenKinds?.includes(kind)) return null;
        const from = positionOf(edge.from);
        const to = positionOf(edge.to);
        if (!from || !to) return null;
        if (size.w > 0) {
          const margin = 48;
          const left = (-view.x - margin) / view.k;
          const top = (-view.y - margin) / view.k;
          const right = (size.w - view.x + margin) / view.k;
          const bottom = (size.h - view.y + margin) / view.k;
          const covers = (p: Point) =>
            p.x + NODE_W > left && p.x < right && p.y + NODE_H > top && p.y < bottom;
          if (!covers(from) || !covers(to)) return null;
        }
        const back = kind === "rework" || kind === "reject";
        const points = back
          ? backPoints(from, to, backLanes.get(edgeIndex) ?? 0)
          : forwardPoints(
              { x: from.x + NODE_W, y: from.y + NODE_H / 2 },
              { x: to.x, y: to.y + NODE_H / 2 },
              edgeIndex,
            );
        /* 回退边给更大的圆角：绕回来的一圈读起来是「回头」，而不是又一条折线 */
        const path = roundPath(points, back ? 16 : undefined);
        const look = edgeLook(kind, edge.critical);
        /* flow 是默认线型，不挂 pill（满屏 FLOW 会把图糊掉）；只有 label 或
           非默认 kind（返工/驳回/逻辑）才在线上标一个字，对应参考图的「logic」 */
        const label = (edge.label ?? "").trim() || (kind === "flow" ? "" : kind.toUpperCase());
        const pillW = label ? Math.max(26, label.length * 5.6 + 12) : 0;
        const mid = pathMidpoint(points);
        const key = edgeKeyOf(edge);
        const active = edgeSel?.from === edge.from && edgeSel?.to === edge.to && edgeSel.kind === kind;
        const showKill = !readonly && canDelete && (active || hoverEdge === key);
        return (
          <g
            key={key}
            className={`pc-edge is-${kind}${edge.critical ? " is-critical" : ""}${active ? " is-on" : ""}${hoverEdge === key ? " is-hover" : ""}`}
            data-kind={kind}
            onPointerEnter={() => setHoverEdge(key)}
            onPointerLeave={() => setHoverEdge((current) => (current === key ? null : current))}
          >
            <title>{edge.condition ? `${kind.toUpperCase()} · ${edge.condition}` : label}</title>
            <path
              className="pc-edge-hit"
              d={path}
              onPointerDown={(event) => {
                event.stopPropagation();
                onPick({ from: edge.from, to: edge.to, kind }, edge.to);
              }}
              onContextMenu={(event) => onContextMenu(event, edge)}
            />
            <path
              className="pc-edge-line"
              d={path}
              stroke={look.color}
              strokeWidth={look.width}
              strokeDasharray={look.dash}
              markerEnd={`url(#pc-arrow-${uidSeed}-${look.marker})`}
            />
            <g transform={`translate(${mid.x}, ${mid.y})`} pointerEvents="none">
              {label ? (
                <>
                  <rect
                    className="pc-edge-chip-bg"
                    x={-pillW / 2}
                    y={-7}
                    width={pillW}
                    height={14}
                    rx={7}
                    stroke={look.color}
                  />
                  <text className="pc-edge-chip" textAnchor="middle" y={3} fill={look.color}>
                    {label}
                  </text>
                </>
              ) : null}
            </g>
            {showKill ? (
              /* 边中点的删除按钮：悬停即出现，点一下即删（不用先选中再按 Delete） */
              <g
                className="pc-edge-kill"
                transform={`translate(${mid.x + pillW / 2 + 12}, ${mid.y})`}
                onPointerDown={(event) => {
                  event.stopPropagation();
                  event.preventDefault();
                }}
                onClick={(event) => {
                  event.stopPropagation();
                  onDelete({ from: edge.from, to: edge.to, kind });
                }}
              >
                <title>删除这条连线</title>
                <circle r={7.5} stroke={look.color} />
                <path d="M -2.6 -2.6 L 2.6 2.6 M 2.6 -2.6 L -2.6 2.6" stroke={look.color} />
              </g>
            ) : null}
          </g>
        );
      })}
      {link ? (
        <path
          className="pc-edge-temp"
          d={ortho(
            link.side === "out"
              ? { x: (pos[link.from]?.x ?? 0) + NODE_W, y: (pos[link.from]?.y ?? 0) + NODE_H / 2 }
              : { x: pos[link.from]?.x ?? 0, y: (pos[link.from]?.y ?? 0) + NODE_H / 2 },
            link.over
              ? {
                  x: link.side === "out" ? pos[link.over]?.x ?? 0 : (pos[link.over]?.x ?? 0) + NODE_W,
                  y: (pos[link.over]?.y ?? 0) + NODE_H / 2,
                }
              : link.cursor,
          )}
        />
      ) : null}
    </svg>
  );
}
