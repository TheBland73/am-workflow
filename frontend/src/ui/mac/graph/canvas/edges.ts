/**
 * 边的视觉语言（**兼容层**）。
 *
 * 走线几何在 v2 已经整块搬到 `./route/*`：端口评分、正交可见性图 + A*、动态泳道、
 * 自环、有价穿越、增量复用都在那边（spec §3）。这个文件只剩两类东西：
 *
 * 1. **颜色 / 线宽 / 虚线 / 箭头** —— 这是语义配色，不是几何，跟路由算法无关，
 *    留在原地免得 plan-canvas / graph-tab 的 re-export 链断掉；
 * 2. **画 SVG 用的纯格式化函数**（`roundPath` / `previewPath` / `pathMidpoint`）——
 *    它们吃的是已经算好的折点，属于渲染层工具。
 *
 * 为什么保留旧导出名：`plan-canvas.tsx:53` 会 `export { EDGE_KINDS, EDGE_LOOK }`，
 * `pages/plan/graph-tab.tsx` 再从那里取 `EDGE_LOOK`；一次性改名会让三个文件同时炸，
 * 而它们属于别人的写域。这里做 re-export 是成本最低的隔离方式。
 */

import type { PlanEdgeKind } from "../../../../api/types";
import { DEFAULT_OPTIONS } from "./route/options";
import { labelAnchorOf } from "./route/geometry";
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

/** 每种边一套线型。虚线统一 6/5 的节奏，只有汇合线用点线区分；配色仍是语义色。 */
export const EDGE_LOOK: Record<PlanEdgeKind, EdgeLook> = {
  flow: { color: FLOW_INK, width: 1.6, marker: "flow" },
  parallel: { color: FLOW_INK, width: 1.6, dash: "6 5", marker: "parallel" },
  join: { color: FLOW_INK, width: 1.8, dash: "2 4", marker: "join" },
  rework: { color: "#d94f4f", width: 1.7, dash: "6 5", marker: "rework" },
  reject: { color: "#c8961e", width: 1.7, dash: "6 5", marker: "reject" },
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

/* 后端给的边标签是中文（并行 / 交付 / 校验 / 裁决 / 通过 / 驳回 / 返工），卡面已经是英文，
   线上的药丸跟着走英文，一张图上不再两种语言。用户自己改的标签原样显示。*/
const EDGE_LABEL_EN: Record<string, string> = {
  并行: "Parallel",
  交付: "Deliver",
  校验: "Verify",
  裁决: "Review",
  通过: "Approve",
  驳回: "Reject",
  返工: "Rework",
  汇合: "Join",
};

export function edgeLabelOf(kind: PlanEdgeKind, label?: string | null): string {
  const raw = (label ?? "").trim();
  if (raw) return EDGE_LABEL_EN[raw] ?? raw;
  return kind === "flow" ? "" : kind.toUpperCase();
}

/**
 * 边的稳定键：同一对节点可以并存多种 kind，删除 / 悬停 / 增量复用都要能分清。
 *
 * 两种调用形式都留：v2 的调用点（`edge-layer.tsx:122/149/245`）用的是
 * `(from, to, kind)`，因为它手里只有三个字段、没有整条 edge 对象；
 * 老代码还在传 edge 对象。键格式完全相同 `from->to->kind`，可以混用。
 */
export function edgeKeyOf(edge: CanvasEdge): string;
export function edgeKeyOf(from: string, to: string, kind?: PlanEdgeKind): string;
export function edgeKeyOf(edgeOrFrom: CanvasEdge | string, to?: string, kind?: PlanEdgeKind): string {
  if (typeof edgeOrFrom === "string") return `${edgeOrFrom}->${to ?? ""}->${kind ?? "flow"}`;
  return `${edgeOrFrom.from}->${edgeOrFrom.to}->${edgeOrFrom.kind ?? "flow"}`;
}

/* ---------- 旧几何常量（仅为兼容保留） ---------- */

/** 药丸至少要有这么长的水平段才画。单一来源在 RouteOptions.labelMinSpan。 */
export const LABEL_MIN_SPAN = DEFAULT_OPTIONS.labelMinSpan;
/** @deprecated v2 的泳道由 `route/lanes.ts` 动态计算，这里只留给旧断言/旧调用方 */
export const LANE_INSET = 16;
/** @deprecated 同上 */
export const LANE_STEP = 14;
/** @deprecated 同上 */
export const LANE_MIN = 5;
/** @deprecated 同上 */
export const LANE_CLEAR = 6;
/** @deprecated 同上 */
export const BACK_OFFSET = 34;
/** @deprecated 同上 */
export const BACK_GUTTER = 14;
/** @deprecated 同上 */
export const BACK_LANE_GAP = 14;
/** @deprecated 同上 */
export const STACK_STEP = 13;

/* ---------- 渲染用格式化 ---------- */

/** 拐角圆角半径：单一来源 RouteOptions.cornerRadius（默认 12） */
export const CORNER_R = DEFAULT_OPTIONS.cornerRadius;

/** 把折线折点倒成圆角：每个拐点用半径 r 的二次贝塞尔切角，
    r = min(radius, 进段/2, 出段/2)，所以密集小拐角也不会互相吃掉。 */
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

/** 拖线预览：一条最简的 H-V-H，跟着指针走，不进泳道也不并干。
    正式的拖拽预览走 `route/routePreview`（同一套端口与避障），这里只服务旧调用。 */
export function previewPath(from: Point, to: Point): string {
  const forward = to.x >= from.x + 28;
  const lane = forward ? (from.x + to.x) / 2 : from.x + 24;
  const dir = to.y >= from.y ? 1 : -1;
  const points: Point[] = forward
    ? [
        { x: from.x, y: from.y },
        { x: lane, y: from.y },
        { x: lane, y: to.y },
        { x: to.x, y: to.y },
      ]
    : [
        { x: from.x, y: from.y },
        { x: lane, y: from.y },
        { x: lane, y: from.y + dir * 28 },
        { x: to.x - 24, y: from.y + dir * 28 },
        { x: to.x - 24, y: to.y },
        { x: to.x, y: to.y },
      ];
  return roundPath(points);
}

/** 折线中点（按弧长）：删除按钮没有标签可依时用它定位 */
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
      const t = spans[i] > 0 ? Math.min(1, Math.max(0, walk / spans[i])) : 0;
      return {
        x: points[i].x + (points[i + 1].x - points[i].x) * t,
        y: points[i].y + (points[i + 1].y - points[i].y) * t,
      };
    }
    walk -= spans[i];
  }
  return points[points.length - 1];
}

/** 标签锚点：只落在够长的水平段上（竖线上挂药丸永远读不顺）。
    实现在 `route/geometry.labelAnchorOf`，这里只保留旧名字。 */
export function labelAnchor(points: Point[], minSpan = LABEL_MIN_SPAN): Point | null {
  return labelAnchorOf(points, minSpan);
}

/* ---------- v2 几何入口（re-export，老 import 路径继续可用） ---------- */

export { routeEdges, routePreview, normalizePoints } from "./route";
export type { EdgeRoute, PortPair, RouteEdgeInput, RouteInput, RouteOptions, RouteOutput, RouteStats } from "./route/types";
