/**
 * 边的视觉语言与走线几何：kind→线型/墨色/箭头，正向曲线与回绕折线、圆角路径。
 */

import type { PlanEdgeKind } from "../../../../api/types";
import { NODE_H, NODE_W, clamp } from "./layout";
import type { CanvasEdge, Point } from "./types";

export const EDGE_KINDS: PlanEdgeKind[] = ["flow", "parallel", "join", "rework", "reject", "approve"];

export interface EdgeLook {
  color: string;
  width: number;
  dash?: string;
  /** 箭头颜色：critical 的 flow/parallel/join 走琥珀，其余跟自己的 kind 同色 */
  marker: PlanEdgeKind | "critical";
}

export const FLOW_INK = "#8b87e8";
export const CRITICAL_INK = "#d8a44a";

/** 每种边一套线型。虚线节奏不同，缩到 60% 也能一眼分出「主干 / 并行 / 汇合 / 回退 / 驳回 / 通过」。 */
export const EDGE_LOOK: Record<PlanEdgeKind, EdgeLook> = {
  flow: { color: FLOW_INK, width: 1.6, marker: "flow" },
  parallel: { color: FLOW_INK, width: 1.6, dash: "6 4", marker: "parallel" },
  join: { color: FLOW_INK, width: 2, dash: "2 3", marker: "join" },
  rework: { color: "#d94f4f", width: 1.8, dash: "5 4", marker: "rework" },
  reject: { color: "#c8961e", width: 1.8, dash: "5 4", marker: "reject" },
  approve: { color: "#34a853", width: 1.8, marker: "approve" },
};

/** 关键路径的强调色只盖在结构边上：rework / reject / approve 的颜色本身是语义，不能被改掉 */
export function edgeLook(kind: PlanEdgeKind, critical?: boolean): EdgeLook {
  const base = EDGE_LOOK[kind];
  if (critical && (kind === "flow" || kind === "parallel" || kind === "join")) {
    return { ...base, color: CRITICAL_INK, width: base.width + 0.4, marker: "critical" };
  }
  return base;
}

export const MARKER_FILL: Record<EdgeLook["marker"], string> = {
  flow: FLOW_INK,
  parallel: FLOW_INK,
  join: FLOW_INK,
  rework: EDGE_LOOK.rework.color,
  reject: EDGE_LOOK.reject.color,
  approve: EDGE_LOOK.approve.color,
  critical: CRITICAL_INK,
};

export const MARKERS: EdgeLook["marker"][] = ["flow", "parallel", "join", "rework", "reject", "approve", "critical"];

/* 连线一律直角折线：出右侧 → 竖走 → 回到目标左侧。
   目标在源左侧（依赖回指）时，先向右让出一小段，再绕到源节点上下方的通道折回。
   这里只算折点，倒圆角交给 roundPath —— 两处分开，拖拽预览与成品线共用同一套拐点。*/
export function forwardPoints(from: Point, to: Point, seed = 0): Point[] {
  const { x: x1, y: y1 } = from;
  const { x: x2, y: y2 } = to;
  if (x2 >= x1 + 32) {
    // 竖段走两列之间的空隙（靠近目标列），横段只在行的中间穿行；多条边再按序号错开几像素
    const stagger = ((seed % 4) - 1.5) * 6;
    const gutter = x2 - 44 + stagger;
    const mid = Math.max(x1 + 22, Math.min(gutter, x2 - 18));
    return [
      { x: x1, y: y1 },
      { x: mid, y: y1 },
      { x: mid, y: y2 },
      { x: x2, y: y2 },
    ];
  }
  const out = x1 + 22;
  const lane = y2 > y1 ? y1 + NODE_H / 2 + 18 : y1 - NODE_H / 2 - 18;
  return [
    { x: x1, y: y1 },
    { x: out, y: y1 },
    { x: out, y: lane },
    { x: x2 - 22, y: lane },
    { x: x2 - 22, y: y2 },
    { x: x2, y: y2 },
  ];
}

/* 回退边（rework / reject）一律走卡片下方：底边出 → 左侧列间缝隙下落 → 走廊横穿 →
   目标左侧缝隙上抬 → 底边进。走廊取两端底边里更低的那条再 +28，所以不会横穿任何卡片；
   走廊本身可能从别的列的卡片下方经过，但那是空白区，视觉上仍是「绕过去」而不是「穿过去」。*/
export const BACK_STUB = 12;
export const BACK_LANE_GAP = 10;
/** 走廊离卡片底边的距离 */
export const BACK_OFFSET = 28;
/** 回退边在卡片左侧列间缝隙里下落 / 上抬的水平偏移 */
export const BACK_GUTTER = 14;

export function backPoints(from: Point, to: Point, lane = 0): Point[] {
  const start = { x: from.x + NODE_W / 2, y: from.y + NODE_H };
  const end = { x: to.x + NODE_W / 2, y: to.y + NODE_H };
  const dropX = from.x - BACK_GUTTER;
  const riseX = to.x - BACK_GUTTER;
  const corridor = Math.max(start.y, end.y) + BACK_OFFSET + lane * BACK_LANE_GAP;
  return [
    start,
    { x: start.x, y: start.y + BACK_STUB },
    { x: dropX, y: start.y + BACK_STUB },
    { x: dropX, y: corridor },
    { x: riseX, y: corridor },
    { x: riseX, y: end.y + BACK_STUB },
    { x: end.x, y: end.y + BACK_STUB },
    end,
  ];
}

/** 折线中点（按弧长）：标签药丸压在线上，长边短边都不会跑到线外 */
export function pathMidpoint(points: Point[]): Point {
  if (points.length === 0) return { x: 0, y: 0 };
  if (points.length === 1) return points[0];
  const spans: number[] = [];
  let total = 0;
  for (let i = 1; i < points.length; i += 1) {
    const span = Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y);
    spans.push(span);
    total += span;
  }
  let walk = total / 2;
  for (let i = 0; i < spans.length; i += 1) {
    if (walk <= spans[i] || i === spans.length - 1) {
      const t = spans[i] > 0 ? clamp(walk / spans[i], 0, 1) : 0;
      return {
        x: points[i].x + (points[i + 1].x - points[i].x) * t,
        y: points[i].y + (points[i + 1].y - points[i].y) * t,
      };
    }
    walk -= spans[i];
  }
  return points[points.length - 1];
}

/** 拐角圆角半径；实际取值再按相邻段长收敛，短线段不会被弧掉 */
export const CORNER_R = 8;

/** 把折线折点倒成圆角：每个拐点用半径 r 的二次贝塞尔切角，
    r = min(CORNER_R, 进段/2, 出段/2)，所以密集小拐角也不会互相吃掉。 */
export function roundPath(points: Point[], radius = CORNER_R): string {
  if (points.length < 2) return "";
  const n = (value: number) => Math.round(value * 100) / 100;
  let d = `M ${n(points[0].x)} ${n(points[0].y)}`;
  for (let i = 1; i < points.length - 1; i += 1) {
    const prev = points[i - 1];
    const corner = points[i];
    const next = points[i + 1];
    const inLen = Math.hypot(corner.x - prev.x, corner.y - prev.y);
    const outLen = Math.hypot(next.x - corner.x, next.y - corner.y);
    if (!inLen || !outLen) continue;
    const r = Math.min(radius, inLen / 2, outLen / 2);
    if (r < 0.5) {
      d += ` L ${n(corner.x)} ${n(corner.y)}`;
      continue;
    }
    const enter = {
      x: corner.x + ((prev.x - corner.x) / inLen) * r,
      y: corner.y + ((prev.y - corner.y) / inLen) * r,
    };
    const exit = {
      x: corner.x + ((next.x - corner.x) / outLen) * r,
      y: corner.y + ((next.y - corner.y) / outLen) * r,
    };
    d += ` L ${n(enter.x)} ${n(enter.y)} Q ${n(corner.x)} ${n(corner.y)} ${n(exit.x)} ${n(exit.y)}`;
  }
  const last = points[points.length - 1];
  return `${d} L ${n(last.x)} ${n(last.y)}`;
}

export function ortho(from: Point, to: Point, seed = 0): string {
  return roundPath(forwardPoints(from, to, seed));
}

/** 边的稳定键：同一对节点可以并存多种 kind，删除/悬停都要能分清。 */
export function edgeKeyOf(edge: CanvasEdge): string {
  return `${edge.from}->${edge.to}->${edge.kind ?? "flow"}`;
}
