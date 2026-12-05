/**
 * 单条边的路由决策：端口对 → 正交候选 → A* → 有价穿越 → 自环 → 兜底 → 评分（§3.3–§3.5）。
 *
 * 为什么直线候选排在 A* 前面：绝大多数边是同排邻居或同列邻居，L/Z 形就已经最优；
 * 每条边都跑 A* 会让 90 条边吃掉几十毫秒，拖拽直接掉帧。A* 只留给「无论如何都绕不过去」
 * 的那少数边，而且只对启发值最好的几个端口对跑（§3.4 允许的早停剪枝只影响速度）。
 */

import type { EdgeRoute, NodeRect, Point, PortSide, RouteOptions } from "./types";
import {
  EPS,
  aabbOf,
  bendCount,
  centerOf,
  isOrthogonalPath,
  labelAnchorOf,
  pathLength,
  pointKey,
  portNormal,
  portOffsetFor,
  portPoint,
  round2,
  segment,
  segmentsOf,
  serializePath,
  simplify,
  type Rect,
  type Seg,
} from "./geometry";
import { astar, buildVisGraph, graphPathOf } from "./obstacles";
import { crossedBy, type GridIndex } from "./spatial";
import { portCandidates, portPairScore, type PortCandidate, type PortUsage } from "./ports";
import { stubDistance } from "./ports";
import type { SegmentStore } from "./lanes";

export interface RouterDeps {
  opt: RouteOptions;
  byUid: Map<string, number>;
  /** 膨胀矩形索引；A* 与严格校验统一用它 */
  obs: GridIndex;
  /** 实际矩形索引，只用于 crossed 统计与「贴边」判定 */
  act: GridIndex;
  uids: readonly string[];
  committed: SegmentStore;
  usage: PortUsage;
}

interface Choice {
  cand: PortCandidate;
  pts: Point[];
  score: number;
}

/** 泳道候选槽位：中点优先，然后按 edgeGap 向两侧展开；只保留走廊内部的槽 */
function slotValues(a: number, b: number, opt: RouteOptions): number[] {
  const lo = Math.min(a, b);
  const hi = Math.max(a, b);
  if (hi - lo <= opt.edgeGap) return [];
  const mid = (lo + hi) / 2;
  const out: number[] = [];
  for (let k = 0; k <= 3; k += 1) {
    const values = k === 0 ? [mid] : [mid + k * opt.edgeGap, mid - k * opt.edgeGap];
    for (const v of values) {
      if (v > lo + opt.edgeGap * 0.5 && v < hi - opt.edgeGap * 0.5) out.push(round2(v));
    }
  }
  return out;
}

/** 端口对的全部直线候选（L / Z / 两条折线），已拼成「端口点 → stub → 内部点 → 端口点」 */
function directPaths(cand: PortCandidate, opt: RouteOptions): Point[][] {
  const s = cand.fromStub;
  const g = cand.toStub;
  const seen = new Set<string>();
  const out: Point[][] = [];
  const push = (interior: Point[]): void => {
    const full = simplify([cand.from, ...interior, cand.to]);
    if (full.length < 2) return;
    const k = serializePath(full);
    if (seen.has(k)) return;
    seen.add(k);
    out.push(full);
  };
  push([s, { x: g.x, y: s.y }, g]);
  if (Math.abs(s.x - g.x) > EPS && Math.abs(s.y - g.y) > EPS) push([s, { x: s.x, y: g.y }, g]);
  for (const xm of slotValues(s.x, g.x, opt)) push([s, { x: xm, y: s.y }, { x: xm, y: g.y }, g]);
  for (const ym of slotValues(s.y, g.y, opt)) push([s, { x: s.x, y: ym }, { x: g.x, y: ym }, g]);
  return out;
}

/** 线段是否「贴着卡片边走」（与该边共线且投影重叠）；视觉上和穿卡一样糟 */
function grazesRect(seg: Seg, r: Rect): boolean {
  if (seg.dir === "h") {
    const minX = Math.min(seg.a.x, seg.b.x);
    const maxX = Math.max(seg.a.x, seg.b.x);
    if (minX >= r.x + r.w - EPS || maxX <= r.x + EPS) return false;
    return Math.abs(seg.a.y - r.y) <= 1 || Math.abs(seg.a.y - (r.y + r.h)) <= 1;
  }
  const minY = Math.min(seg.a.y, seg.b.y);
  const maxY = Math.max(seg.a.y, seg.b.y);
  if (minY >= r.y + r.h - EPS || maxY <= r.y + EPS) return false;
  return Math.abs(seg.a.x - r.x) <= 1 || Math.abs(seg.a.x - (r.x + r.w)) <= 1;
}

function grazesAny(seg: Seg, act: GridIndex): boolean {
  for (let i = 0; i < act.size; i += 1) {
    if (grazesRect(seg, act.rect(i))) return true;
  }
  return false;
}

/**
 * 候选路径校验。
 * 严格模式：逐段查膨胀矩形，首/末段放过两端自身下标；内部段还要过「已提交段平行间距」。
 * 宽松模式（有价穿越用）：只拒绝贴边，允许穿卡。
 */
function validatePath(pts: readonly Point[], cand: PortCandidate, deps: RouterDeps, allowCross: boolean, fromIdx: number, toIdx: number): boolean {
  if (pts.length < 2 || !isOrthogonalPath(pts)) return false;
  if (bendCount(pts) > deps.opt.maxBends) return false;
  const head = { x: pts[1].x - pts[0].x, y: pts[1].y - pts[0].y };
  const n0 = portNormal(cand.fromSide);
  if (head.x * n0.x + head.y * n0.y <= EPS) return false;
  const last = pts.length - 1;
  const tail = { x: pts[last - 1].x - pts[last].x, y: pts[last - 1].y - pts[last].y };
  const n1 = portNormal(cand.toSide);
  if (tail.x * n1.x + tail.y * n1.y <= EPS) return false;
  const segs = segmentsOf(pts);
  for (let i = 0; i < segs.length; i += 1) {
    const seg = segs[i];
    if (allowCross) {
      if (grazesAny(seg, deps.act)) return false;
      continue;
    }
    const skip: number[] = [];
    if (i === 0) skip.push(fromIdx);
    if (i === segs.length - 1) skip.push(toIdx);
    if (deps.obs.hit(seg.a, seg.b, skip) >= 0) return false;
    if (i > 0 && i < segs.length - 1 && deps.committed.conflict(seg)) return false;
  }
  return true;
}

function laneSoftOf(pts: readonly Point[], deps: RouterDeps): number {
  const segs = segmentsOf(pts);
  let total = 0;
  for (let i = 1; i < segs.length - 1; i += 1) total += deps.committed.soft(segs[i], deps.opt.laneMaxGap, deps.opt.laneCrowdCost);
  return total;
}

function scoreOf(pts: readonly Point[], cand: PortCandidate, deps: RouterDeps, crossed: number): number {
  const crossing = crossed * deps.opt.crossNodeCost;
  return portPairScore(cand, deps.opt, pathLength(pts), bendCount(pts), crossing, laneSoftOf(pts, deps));
}

/** §3.3 排序键：分数 → outSide → inSide → fromOffset → toOffset → 路径序列化 */
function betterChoice(a: Choice, b: Choice | null): boolean {
  if (!b) return true;
  if (Math.abs(a.score - b.score) > 1e-6) return a.score < b.score;
  if (a.cand.outRank !== b.cand.outRank) return a.cand.outRank < b.cand.outRank;
  if (a.cand.inRank !== b.cand.inRank) return a.cand.inRank < b.cand.inRank;
  if (Math.abs(a.cand.pair.fromOffset - b.cand.pair.fromOffset) > 1e-9) return a.cand.pair.fromOffset < b.cand.pair.fromOffset;
  if (Math.abs(a.cand.pair.toOffset - b.cand.pair.toOffset) > 1e-9) return a.cand.pair.toOffset < b.cand.pair.toOffset;
  return serializePath(a.pts) < serializePath(b.pts);
}

/** A* 兜底：stub 注入网格后跑一次带拐弯代价的最短路 */
function astarPath(cand: PortCandidate, deps: RouterDeps): Point[] | null {
  const stubs = [cand.fromStub, cand.toStub];
  const graph = buildVisGraph(stubs, aabbOf(stubs), deps.obs, deps.opt);
  const s = graph.key.get(pointKey(cand.fromStub));
  const g = graph.key.get(pointKey(cand.toStub));
  if (s === undefined || g === undefined) return null;
  const res = astar(graph, s, g, {
    bendCost: deps.opt.bendCost,
    extra: (v0: number, v1: number) => {
      const seg = segment(graph.pts[v0], graph.pts[v1], "astar");
      if (!seg) return Infinity;
      if (deps.committed.conflict(seg)) return Infinity;
      return deps.committed.soft(seg, deps.opt.laneMaxGap, deps.opt.laneCrowdCost);
    },
  });
  if (!res) return null;
  const mid = graphPathOf(graph, res.verts);
  if (!mid) return null;
  const pts = simplify([cand.from, ...mid, cand.to]);
  return pts.length >= 2 ? pts : null;
}

/**
 * 有价穿越（§3.3.1 逐字实现）。
 * 两个条件缺一不可：crossingCost < detourCost 且 directScore < strictScore。
 * 只满足前者会为了省路从卡片正中间划过去；只满足后者会在绕行很贵时仍然硬绕。
 */
function withCrossing(best: Choice, deps: RouterDeps, from: NodeRect, to: NodeRect, fromIdx: number, toIdx: number): Choice {
  const endpoints: string[] = [from.uid, to.uid];
  const strictLen = pathLength(best.pts);
  let direct: Choice | null = null;
  for (const pts of directPaths(best.cand, deps.opt)) {
    if (!validatePath(pts, best.cand, deps, true, fromIdx, toIdx)) continue;
    const crossed = crossedBy(pts, endpoints, deps.uids, deps.act).length;
    if (crossed === 0) continue;
    const choice: Choice = { cand: best.cand, pts, score: scoreOf(pts, best.cand, deps, crossed) };
    if (!direct || choice.score < direct.score - 1e-6) direct = choice;
  }
  if (!direct) return best;
  const crossedCount = crossedBy(direct.pts, endpoints, deps.uids, deps.act).length;
  const crossingCost = crossedCount * deps.opt.crossNodeCost;
  const detourCost = Math.max(0, strictLen - pathLength(direct.pts)) * deps.opt.detourFactor;
  return crossingCost < detourCost && direct.score < best.score ? direct : best;
}

/**
 * 自环（§3.7）：两端都落在右侧（上下不再起线/落线），用一条右侧外扩的竖直走廊绕回来。
 *
 * 为什么两个端口必须错开：同一侧同一 offset 会让出线点与回线点重合，`simplify` 之后
 * 整条环会塌成 0 长，画面上什么都看不到。这里取 `portMin` / `portMax` 两端——
 * 偏移范围本身就是 `[0.36, 0.64]`，正好给出卡片高度的 28% 作为可视开口。
 */
function selfLoopPath(node: NodeRect, opt: RouteOptions): { pts: Point[]; pair: PortCandidate["pair"] } {
  const outSide: PortSide = "right";
  const inSide: PortSide = "right";
  const offA = clamp01(opt.portMin, opt);
  const offB = clamp01(opt.portMax, opt);
  const p0 = portPoint(node, outSide, offA);
  const p1 = portPoint(node, inSide, offB);
  const g = stubDistance(opt) + opt.selfLoopGap / 2;
  const n1 = portNormal(outSide);
  /* 竖直走廊 x 只取一个值：出线与回线共墙，simplify 收成 4 点 3 折，永远不会斜段 */
  const xOut = p0.x + n1.x * g;
  const pts = simplify([p0, { x: xOut, y: p0.y }, { x: xOut, y: p1.y }, p1]);
  return { pts, pair: { from: outSide, to: inSide, fromOffset: round2(offA), toOffset: round2(offB) } };
}

function clamp01(v: number, opt: RouteOptions): number {
  return Math.min(Math.max(v, opt.portMin), opt.portMax);
}

/** 兜底（§3.8）：两端都接到右侧一条外墙走廊，保证正交且不穿自身节点 */
function fallbackPath(from: NodeRect, to: NodeRect, opt: RouteOptions): { pts: Point[]; pair: PortCandidate["pair"] } {
  const a = centerOf(from);
  const b = centerOf(to);
  const offA = portOffsetFor(from, "right", b, opt);
  const offB = portOffsetFor(to, "right", a, opt);
  const p0 = portPoint(from, "right", offA);
  const p1 = portPoint(to, "right", offB);
  const d = stubDistance(opt);
  const xm = round2(Math.max(from.x + from.w, to.x + to.w) + d + opt.laneMaxGap);
  const pts = simplify([p0, { x: p0.x + d, y: p0.y }, { x: xm, y: p0.y }, { x: xm, y: p1.y }, { x: p1.x + d, y: p1.y }, p1]);
  return {
    pts,
    pair: { from: "right", to: "right", fromOffset: round2(offA), toOffset: round2(offB) },
  };
}

function isBackEdge(from: NodeRect, to: NodeRect): boolean {
  const a = centerOf(from);
  const b = centerOf(to);
  if (b.x < a.x - EPS) return true;
  return Math.abs(b.x - a.x) <= EPS && b.y < a.y - EPS;
}

/** 让外部复用：back 判定与端口自检 */
export function backOf(from: NodeRect, to: NodeRect): boolean {
  return from.uid === to.uid ? true : isBackEdge(from, to);
}

export function portOnBorder(p: Point, node: NodeRect): boolean {
  const onX = Math.abs(p.x - node.x) <= EPS || Math.abs(p.x - (node.x + node.w)) <= EPS;
  const onY = Math.abs(p.y - node.y) <= EPS || Math.abs(p.y - (node.y + node.h)) <= EPS;
  return (onX && p.y >= node.y - EPS && p.y <= node.y + node.h + EPS) || (onY && p.x >= node.x - EPS && p.x <= node.x + node.w + EPS);
}

/** 把一条边接入占用表：内部段登记平行占用，两端端口登记拥挤度 */
function commit(route: EdgeRoute, deps: RouterDeps, fromUid: string, toUid: string): void {
  const pts = route.points;
  for (let i = 1; i < pts.length - 1; i += 1) {
    const s = segment(pts[i - 1], pts[i], route.key);
    if (s) deps.committed.add(s);
  }
  const k0 = portKey(fromUid, route.ports.from);
  deps.usage.set(k0, [...(deps.usage.get(k0) ?? []), route.ports.fromOffset]);
  const k1 = portKey(toUid, route.ports.to);
  deps.usage.set(k1, [...(deps.usage.get(k1) ?? []), route.ports.toOffset]);
}

function portKey(uid: string, side: PortSide): string {
  return `${uid}:${side}`;
}

function makeRoute(key: string, pts: Point[], pair: PortCandidate["pair"], deps: RouterDeps, from: NodeRect, to: NodeRect): EdgeRoute {
  return {
    key,
    points: pts,
    label: labelAnchorOf(pts, deps.opt.labelMinSpan),
    back: from.uid === to.uid ? true : isBackEdge(from, to),
    crossed: crossedBy(pts, [from.uid, to.uid], deps.uids, deps.act),
    ports: pair,
    length: round2(pathLength(pts)),
  };
}

/**
 * 一条边的完整决策。from/to 必须已在 deps.uids 里（index.ts 保证）。
 */
export function routeOne(from: NodeRect, to: NodeRect, key: string, deps: RouterDeps, fromIdx: number, toIdx: number): EdgeRoute {
  if (from.uid === to.uid) {
    const loop = selfLoopPath(from, deps.opt);
    const route = makeRoute(key, loop.pts, loop.pair, deps, from, to);
    commit(route, deps, from.uid, to.uid);
    return route;
  }
  const candidates = portCandidates(from, to, deps.opt, deps.usage);
  let best: Choice | null = null;
  const pending: PortCandidate[] = [];
  for (const cand of candidates) {
    if (best && cand.bound >= best.score - 1e-6) break;
    let local: Choice | null = null;
    for (const pts of directPaths(cand, deps.opt)) {
      if (!validatePath(pts, cand, deps, false, fromIdx, toIdx)) continue;
      const choice: Choice = { cand, pts, score: scoreOf(pts, cand, deps, 0) };
      if (!local || choice.score < local.score - 1e-6) local = choice;
    }
    if (local) {
      if (betterChoice(local, best)) best = local;
    } else {
      pending.push(cand);
    }
  }
  /* A* 只对最好的几个端口对跑；全失败才兜底（§3.4 的早停只影响速度） */
  if (!best) {
    for (const cand of pending.slice(0, 3)) {
      const pts = astarPath(cand, deps);
      if (!pts || !validatePath(pts, cand, deps, false, fromIdx, toIdx)) continue;
      const choice: Choice = { cand, pts, score: scoreOf(pts, cand, deps, 0) };
      if (betterChoice(choice, best)) best = choice;
      if (best && cand.bound >= best.score - 1e-6) break;
    }
  }
  if (best) {
    const chosen = withCrossing(best, deps, from, to, fromIdx, toIdx);
    const route = makeRoute(key, chosen.pts, chosen.cand.pair, deps, from, to);
    commit(route, deps, from.uid, to.uid);
    return route;
  }
  const fb = fallbackPath(from, to, deps.opt);
  const route = makeRoute(key, fb.pts, fb.pair, deps, from, to);
  commit(route, deps, from.uid, to.uid);
  return route;
}
