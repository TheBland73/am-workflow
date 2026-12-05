/**
 * 连线层：箭头 marker、每条边的几何与命中区、中点标签、悬停出现的删除按钮、拖线预览。
 *
 * 几何全部来自路由引擎（`./route` 的 `routeEdges`）。这一层只做三件事：
 *   1) 把「位置/尺寸/边集」压成 1px 量化签名，交给 `useMemo` 决定要不要重算；
 *   2) 把上一帧结果留在 ref 里给引擎做增量复用（拖一张卡时只有相关边重算）；
 *   3) 把 `EdgeRoute.crossed` 的**静态并集**交回 PlanCanvas（节点 `.is-traversed`）。
 * 拖线预览是 hook 用「起点端口 → 指针」拼的便宜折线，不在这里重算路由。
 */

import { useEffect, useLayoutEffect, useMemo, useRef } from "react";
import type { Dispatch, MouseEvent as ReactMouseEvent, MutableRefObject, SetStateAction } from "react";
import type { PlanEdgeKind } from "../../../../api/types";
import { edgeKeyOf, edgeLook, roundPath } from "./edges";
import { sizeOf } from "./layout";
import { routeEdges } from "./route";
import type { EdgeRoute, NodeRect, RouteEdgeInput, RouteOptions } from "./route/types";
import type { CanvasEdge, CanvasLinkDraft, CanvasPerfFrame, EdgeRef, NodeSize, Point, View } from "./types";

/** 后端给的边标签是中文（并行 / 交付 / 校验…），线上药丸统一走英文，一张图不混两种语言 */
const EDGE_LABEL_EN: Record<string, string> = {
  并行: "Parallel",
  交付: "Deliver",
  校验: "Verify",
  裁决: "Review",
  通过: "Approve",
  驳回: "Reject",
  返工: "Rework",
  汇聚: "Join",
};

function labelOf(kind: PlanEdgeKind, label?: string | null): string {
  const raw = (label ?? "").trim();
  if (raw) return EDGE_LABEL_EN[raw] ?? raw;
  return kind === "flow" ? "" : kind.toUpperCase();
}

/** 药丸最多挂在最长的水平段中点上；引擎已经算好 label，这里只做兜底 */
function midOf(route: EdgeRoute): Point {
  if (route.label) return route.label;
  const points = route.points;
  return points.length > 0 ? points[Math.floor(points.length / 2)] : { x: 0, y: 0 };
}

export interface EdgeLayerProps {
  /** marker id 的去重种子（useId 清洗过）：同页多个画布不撞 id */
  uidSeed: string;
  nodes: { uid: string }[];
  edges: CanvasEdge[];
  hiddenKinds?: PlanEdgeKind[];
  /** 带拖拽覆盖的取坐标：正在拖的节点，它的边跟着手指走 */
  positionOf: (uid: string) => Point;
  /** 解析后的实测尺寸（缺实测回退 NODE_W/NODE_H） */
  sizes: Record<string, NodeSize>;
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
  link: CanvasLinkDraft | null;
  /** 路由参数覆盖；只影响展示 */
  routing?: Partial<RouteOptions>;
  /** 打开后把路由统计写进 window.__pcPerf */
  perfDebug?: boolean;
  /** 交互 hook 的 pointermove 计数（perfDebug 时写进快照） */
  pointerMoves?: MutableRefObject<number>;
  /** 静态 `crossed` 并集（节点 `.is-traversed` 的唯一来源） */
  onCrossedChange?: (crossed: ReadonlySet<string>) => void;
}

export function EdgeLayer({
  uidSeed,
  nodes,
  edges,
  hiddenKinds,
  positionOf,
  sizes,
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
  routing,
  perfDebug,
  pointerMoves,
  onCrossedChange,
}: EdgeLayerProps) {
  /* 回退边各自的走廊车道由引擎分配；这里只筛掉页头关掉的边类型 */
  const visible = useMemo(
    () => (hiddenKinds?.length ? edges.filter((edge) => !hiddenKinds.includes(edge.kind ?? "flow")) : edges),
    [edges, hiddenKinds],
  );

  /* 这一帧的节点矩形：位置读 positionOf（拖拽中读 draft），尺寸读实测 */
  const rects: NodeRect[] = nodes.map((node) => {
    const point = positionOf(node.uid);
    const measure = sizeOf(sizes, node.uid);
    return {
      uid: node.uid,
      x: Math.round(point.x),
      y: Math.round(point.y),
      w: Math.round(measure.w),
      h: Math.round(measure.h),
    };
  });

  /* 位置签名（1px 量化）+ 尺寸签名：拖一张卡只改一行，字符串比较就够了 */
  const rectKey = rects.map((rect) => `${rect.uid}:${rect.x},${rect.y},${rect.w},${rect.h}`).join("|");
  const edgeSig = visible
    .map((edge) => `${edgeKeyOf(edge.from, edge.to, edge.kind ?? "flow")}:${edge.kind ?? "flow"}:${edge.critical ? 1 : 0}`)
    .join("|");
  const optionsSig = routing ? JSON.stringify(routing) : "";

  /* dirty：本帧位置或尺寸变过的节点（引擎据此复用上一帧路线） */
  const prevRects = useRef(new Map<string, NodeRect>());
  const dirty = useMemo(() => {
    const changed = new Set<string>();
    const next = new Map<string, NodeRect>();
    for (const rect of rects) {
      next.set(rect.uid, rect);
      const before = prevRects.current.get(rect.uid);
      if (!before || before.x !== rect.x || before.y !== rect.y || before.w !== rect.w || before.h !== rect.h) {
        changed.add(rect.uid);
      }
    }
    prevRects.current = next;
    return changed;
    // rects 每帧都是新数组，签名才是稳定的比较口径
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rectKey]);

  /* 整张图一次算完走线：端口评分、正交可见性图、动态泳道、有价穿越都在引擎里 */
  const prevRoutes = useRef<ReadonlyMap<string, EdgeRoute>>(new Map());
  const routeOut = useMemo(() => {
    const input: RouteEdgeInput[] = visible.map((edge) => {
      const kind = edge.kind ?? "flow";
      return { key: edgeKeyOf(edge.from, edge.to, kind), from: edge.from, to: edge.to, kind, critical: edge.critical };
    });
    /* prev 是上一帧结果；引擎用 dirty 判断哪些边可以原样复用 */
    const out = routeEdges({ nodes: rects, edges: input, options: routing, prev: prevRoutes.current, dirty });
    prevRoutes.current = out.routes;
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rectKey, edgeSig, optionsSig, dirty]);

  /* 静态 crossed 并集：一条线穿过某节点，那张卡就变淡（.is-traversed） */
  const crossedStatic = useMemo(() => {
    const out = new Set<string>();
    for (const route of routeOut.routes.values()) {
      for (const uid of route.crossed) out.add(uid);
    }
    return out;
  }, [routeOut]);

  const lastCrossed = useRef<ReadonlySet<string> | null>(null);
  useEffect(() => {
    if (lastCrossed.current && lastCrossed.current.size === crossedStatic.size) {
      let same = true;
      for (const uid of crossedStatic) {
        if (!lastCrossed.current.has(uid)) {
          same = false;
          break;
        }
      }
      if (same) return;
    }
    lastCrossed.current = crossedStatic;
    onCrossedChange?.(crossedStatic);
  }, [crossedStatic, onCrossedChange]);

  /* perf：帧号 + 本次 stats + pointermove 次数，frames 最多留 120 条（§5.3） */
  const perfFrame = useRef(0);
  const perfFrames = useRef<CanvasPerfFrame[]>([]);
  useLayoutEffect(() => {
    if (!perfDebug) return;
    const stats = routeOut.stats;
    const frame = (perfFrame.current += 1);
    const frames = perfFrames.current;
    frames.push({ frame, routed: stats.computed, reused: stats.reused, ms: stats.ms });
    if (frames.length > 120) frames.splice(0, frames.length - 120);
    window.__pcPerf = {
      routing: stats,
      frame,
      pointerMoves: pointerMoves?.current ?? 0,
      frames,
    };
  }, [routeOut, perfDebug, pointerMoves]);

  /* 箭头：按颜色去重（critical 换金色，其它跟 kind 同色），marker 大小不随缩放变 */
  const markerColors = useMemo(() => {
    const list: string[] = [];
    for (const edge of visible) {
      const color = edgeLook(edge.kind ?? "flow", edge.critical).color;
      if (!list.includes(color)) list.push(color);
    }
    return list;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [edgeSig]);

  /* 视口裁剪：屏幕外的边不画，避免几十条长斜线横穿可视区 */
  const viewportBox = useMemo(() => {
    if (!size.w || !size.h) return null;
    const margin = 48;
    return {
      left: (-view.x - margin) / view.k,
      top: (-view.y - margin) / view.k,
      right: (size.w - view.x + margin) / view.k,
      bottom: (size.h - view.y + margin) / view.k,
    };
  }, [size.w, size.h, view.x, view.y, view.k]);

  return (
    <svg className="pc-edges" width="1" height="1" aria-hidden="true">
      <defs>
        {markerColors.map((color, index) => (
          <marker
            key={color}
            id={`pc-arrow-${uidSeed}-${index}`}
            viewBox="0 0 12 12"
            refX="11.4"
            refY="6"
            markerWidth="18"
            markerHeight="18"
            orient="auto"
            markerUnits="userSpaceOnUse"
          >
            <path d="M 1.1 1.9 L 11 6 L 1.1 10.1 z" fill={color} />
          </marker>
        ))}
      </defs>
      {visible.map((edge) => {
        const kind = edge.kind ?? "flow";
        const key = edgeKeyOf(edge.from, edge.to, kind);
        const route = routeOut.routes.get(key);
        if (!route) return null;
        const look = edgeLook(kind, edge.critical);
        const markerIndex = markerColors.indexOf(look.color);
        const path = roundPath(route.points);
        if (viewportBox) {
          const from = rects.find((rect) => rect.uid === edge.from);
          const to = rects.find((rect) => rect.uid === edge.to);
          const covers = (rect: NodeRect | undefined) =>
            Boolean(rect) &&
            rect!.x + rect!.w > viewportBox.left &&
            rect!.x < viewportBox.right &&
            rect!.y + rect!.h > viewportBox.top &&
            rect!.y < viewportBox.bottom;
          if (!covers(from) && !covers(to)) return null;
        }
        /* flow 是默认线型，没有标签就不挂药丸；其余 kind 给一个英文短名 */
        const label = labelOf(kind, edge.label);
        const pillW = label ? Math.max(26, label.length * 5.6 + 12) : 0;
        const mid = midOf(route);
        const active = edgeSel?.from === edge.from && edgeSel?.to === edge.to && edgeSel.kind === kind;
        const showKill = !readonly && canDelete && (active || hoverEdge === key);
        return (
          <g
            key={key}
            className={`pc-edge is-${kind}${edge.critical ? " is-critical" : ""}${active ? " is-on" : ""}${hoverEdge === key ? " is-hover" : ""}${route.crossed.length > 0 ? " is-crossing" : ""}`}
            data-kind={kind}
            data-crossed={route.crossed.length > 0 ? route.crossed.join(",") : undefined}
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
              markerEnd={markerIndex >= 0 ? `url(#pc-arrow-${uidSeed}-${markerIndex})` : undefined}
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
        <>
          <path className="pc-edge-temp" d={roundPath(link.preview, 8)} />
          {link.over ? (
            /* 落点候选端口：和节点 `.is-target` 描边一起给出「会连到哪」 */
            <circle
              className={`pc-edge-temp-port is-${link.overPort ?? "right"}`}
              cx={link.preview[link.preview.length - 1]?.x ?? 0}
              cy={link.preview[link.preview.length - 1]?.y ?? 0}
              r={4}
            />
          ) : null}
        </>
      ) : null}
    </svg>
  );
}
