/**
 * 已提交线段的占用表 + 动态泳道归位（spec §3.6）。
 *
 * 为什么需要「已提交段」这张表：正交路由最大的视觉噪音不是线穿过卡片（那是硬约束），
 * 而是两条线平行贴在一起——它们各自合法，叠起来就像一条粗线。间距约束必须在生成时
 * 就参与决策，事后修补既慢又会把已经算好的拐点推歪。
 */

import type { Point, RouteOptions } from "./types";
import {
  EPS,
  bendCount,
  clamp,
  isOrthogonalPath,
  overlapLength,
  parallelGap,
  pathSelfIntersects,
  round2,
  segment,
  segmentsOf,
  simplify,
  type Rect,
  type Seg,
} from "./geometry";

/** 桶宽；比 laneMaxGap 大，保证一次查询 ±1 桶就能覆盖一个 gap 内的所有邻居 */
const BUCKET = 32;

/**
 * 正交线段占用表。按「线段所在的那条平行线」分桶：
 * 水平段按 y、竖直段按 x，所以查询平行间距只需要看相邻的几个桶。
 */
export class SegmentStore {
  private readonly h = new Map<number, Seg[]>();
  private readonly v = new Map<number, Seg[]>();

  constructor(readonly gap: number) {}

  add(s: Seg): void {
    const map = s.dir === "h" ? this.h : this.v;
    const k = this.bucketOf(s);
    const list = map.get(k);
    if (list) list.push(s);
    else map.set(k, [s]);
  }

  removeOwner(owner: string): void {
    for (const map of [this.h, this.v]) {
      for (const k of [...map.keys()]) {
        const list = map.get(k) as Seg[];
        const next = list.filter((s) => s.owner !== owner);
        if (next.length === list.length) continue;
        if (next.length > 0) map.set(k, next);
        else map.delete(k);
      }
    }
  }

  /** 是否存在「平行且重叠、间距不足 gap」的已提交段 */
  conflict(s: Seg, skipOwner?: string): boolean {
    for (const other of this.near(s)) {
      if (skipOwner !== undefined && other.owner === skipOwner) continue;
      if (overlapLength(s, other) <= EPS) continue;
      if (parallelGap(s, other) < this.gap - EPS) return true;
    }
    return false;
  }

  /** 软代价：间距在 [gap, laneMaxGap) 之间的邻居每个计入 laneCrowdCost */
  soft(s: Seg, laneMaxGap: number, cost: number, skipOwner?: string): number {
    let total = 0;
    for (const other of this.near(s)) {
      if (skipOwner !== undefined && other.owner === skipOwner) continue;
      if (overlapLength(s, other) <= EPS) continue;
      const g = parallelGap(s, other);
      if (g < laneMaxGap - EPS) total += cost;
    }
    return total;
  }

  /** 最近的同向重叠邻居，用于泳道归位判断「往哪边让」 */
  nearest(s: Seg, skipOwner: string): { seg: Seg; gap: number } | null {
    let best: Seg | null = null;
    let bestGap = Infinity;
    for (const other of this.near(s)) {
      if (other.owner === skipOwner) continue;
      if (overlapLength(s, other) <= EPS) continue;
      const g = parallelGap(s, other);
      if (g < bestGap - 1e-9) {
        bestGap = g;
        best = other;
      }
    }
    return best ? { seg: best, gap: bestGap } : null;
  }

  private bucketOf(s: Seg): number {
    return Math.round((s.dir === "h" ? s.a.y : s.a.x) / BUCKET);
  }

  private near(s: Seg): Seg[] {
    const map = s.dir === "h" ? this.h : this.v;
    const b = this.bucketOf(s);
    /* 邻居最多偏 laneMaxGap（≤18）再留一桶余量，所以 ±1 桶足够；取不到就 ±2 兜住极值 */
    const out: Seg[] = [];
    for (let d = -2; d <= 2; d += 1) {
      const list = map.get(b + d);
      if (list) out.push(...list);
    }
    return out;
  }
}

export interface LanePlan {
  key: string;
  points: Point[];
  /** 复用的路线不参与归位：每帧再推一次会让端点抖动，也会破坏「逐点相等」 */
  locked: boolean;
}

function midCoord(s: Seg | null, axis: "h" | "v"): number | null {
  if (!s) return null;
  return axis === "h" ? (s.a.x + s.b.x) / 2 : (s.a.y + s.b.y) / 2;
}

/**
 * 归位意图（§3.6）：优先「离开最近的平行邻居」，其次「靠近相邻两段中点连线的位置」。
 *
 * 为什么把 spec 的中点规则降成次选：中点规则在长走廊里会给出一个 200px 的位移，
 * 被 laneMaxGap 夹回 18px 之后方向还可能是错的（把两段推得更近）。而真正的视觉
 * 目标只有一个——把间距补到 edgeGap——所以以它为主、中点提示为辅。
 */
function desiredShift(seg: Seg, plan: LanePlan, j: number, store: SegmentStore, opt: RouteOptions): number {
  const nearest = store.nearest(seg, plan.key);
  if (nearest && nearest.gap < opt.edgeGap - EPS) {
    const self = seg.dir === "h" ? seg.a.y : seg.a.x;
    const other = seg.dir === "h" ? nearest.seg.a.y : nearest.seg.a.x;
    const sign = self >= other ? 1 : -1;
    const need = clamp(opt.edgeGap - nearest.gap + 0.5, opt.laneMinGap, opt.laneMaxGap);
    return round2(sign * need);
  }
  const prev = j > 0 ? segment(plan.points[j - 1], plan.points[j]) : null;
  const next = j + 2 < plan.points.length ? segment(plan.points[j + 1], plan.points[j + 2]) : null;
  const a = midCoord(prev, seg.dir);
  const b = midCoord(next, seg.dir);
  if (a === null && b === null) return 0;
  const target = a === null ? (b as number) : b === null ? a : (a + b) / 2;
  const cur = seg.dir === "h" ? seg.a.y : seg.a.x;
  const delta = clamp(target - cur, -opt.laneMaxGap, opt.laneMaxGap);
  if (Math.abs(delta) < opt.laneMinGap) return 0;
  return round2(delta);
}

/** 平移第 j 段（points[j] → points[j+1]），返回化简后的新路径；任何约束不满足返回 null */
function shiftSegment(plan: LanePlan, j: number, delta: number, store: SegmentStore, obstacles: readonly Rect[], opt: RouteOptions): Point[] | null {
  const pts = plan.points.map((p) => ({ x: p.x, y: p.y }));
  const vertical = Math.abs(pts[j].x - pts[j + 1].x) <= EPS;
  for (const k of [j, j + 1]) {
    if (vertical) pts[k].x = round2(pts[k].x + delta);
    else pts[k].y = round2(pts[k].y + delta);
  }
  const next = simplify(pts);
  if (next.length < 2 || next.length !== pts.length) return null;
  if (!isOrthogonalPath(next)) return null;
  if (bendCount(next) > opt.maxBends) return null;
  if (pathSelfIntersects(next)) return null;
  const segs = segmentsOf(next, plan.key);
  for (let i = 1; i < segs.length - 1; i += 1) {
    for (const r of obstacles) {
      const s = segs[i];
      if (segment(s.a, s.b) == null) continue;
      if (Math.min(s.a.x, s.b.x) >= r.x + r.w - EPS || Math.max(s.a.x, s.b.x) <= r.x + EPS) continue;
      if (Math.min(s.a.y, s.b.y) >= r.y + r.h - EPS || Math.max(s.a.y, s.b.y) <= r.y + EPS) continue;
      return null;
    }
    if (store.conflict(segs[i], plan.key)) return null;
  }
  return next;
}

/**
 * 动态泳道归位（§3.6）：按 key 升序稳定处理，每条路线的每段最多尝试一次位移。
 * 就地改写 plan.points，调用方随后重算标签锚点。
 */
export function normalizeLanes(plans: LanePlan[], opt: RouteOptions, obstacles: readonly Rect[]): void {
  const store = new SegmentStore(opt.edgeGap);
  for (const p of plans) for (const s of segmentsOf(p.points, p.key)) store.add(s);
  const ordered = [...plans].sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  for (const plan of ordered) {
    if (plan.locked) continue;
    let guard = 0;
    for (let moved = true; moved && guard < 6; guard += 1) {
      moved = false;
      for (let j = 1; j <= plan.points.length - 3; j += 1) {
        const seg = segment(plan.points[j], plan.points[j + 1], plan.key);
        if (!seg) continue;
        const delta = desiredShift(seg, plan, j, store, opt);
        if (Math.abs(delta) <= EPS) continue;
        const shifted = shiftSegment(plan, j, delta, store, obstacles, opt);
        if (!shifted) continue;
        store.removeOwner(plan.key);
        plan.points.splice(0, plan.points.length, ...shifted);
        for (const s of segmentsOf(plan.points, plan.key)) store.add(s);
        moved = true;
        break;
      }
    }
  }
}
