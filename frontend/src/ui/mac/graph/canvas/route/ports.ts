/**
 * 端口对生成与评分（spec §3.3）。
 *
 * 为什么端口对要「先裁剪再路由」：16 个组合 × 每条边 × 每帧，是拖拽时最容易被忽略的
 * 常数项。这里用不含 A* 的下界 `bound` 先排序，再按 maxPortPairs 截断，router 那边就能
 * 靠「bound >= 当前最优分」安全早停（§3.3 的排序键），实测把端口搜索从 16 次降到 2~4 次。
 */

import type { NodeRect, Point, Port, PortPair, PortSide, RouteOptions } from "./types";
import { LINK_SIDES, SIDE_ORDER, centerOf, clamp, dist, portNormal, portOffsetFor, portPoint, round2 } from "./geometry";

/** 端口占用表：`${uid}:${side}` → 已用 offset 列表（§3.3 的拥挤惩罚与避让共用） */
export type PortUsage = Map<string, number[]>;

export function createPortUsage(): PortUsage {
  return new Map();
}

export function usageKey(uid: string, side: PortSide): string {
  return `${uid}:${side}`;
}

export function usedOffsets(usage: PortUsage, uid: string, side: PortSide): number[] {
  return usage.get(usageKey(uid, side)) ?? [];
}

export function registerPort(usage: PortUsage, uid: string, side: PortSide, offset: number): void {
  const k = usageKey(uid, side);
  const list = usage.get(k);
  if (list) list.push(round2(offset));
  else usage.set(k, [round2(offset)]);
}

/** 该边上已被占用的端口个数，就是 §3.3 里 portCrowd 的取值 */
export function crowdOf(usage: PortUsage, uid: string, side: PortSide): number {
  return usedOffsets(usage, uid, side).length;
}

/** 同一个端口上多个偏移的最小间距；低于它就视为「端点糊在一起」 */
const PORT_CLASH = 0.08;
/** 一次位移的步长（§3.3：位移 0.12） */
const PORT_SHIFT = 0.12;

/**
 * 端口偏移避让。
 *
 * 为什么只做有限次而不是搜索：偏移量的视觉目的在于「两个端点别叠在一起」，
 * 0.12 的位移已经足够把两个 12px 的箭头分开；无限寻优会让同一批端口在不同帧
 * 落到不同位置，拖拽时表现为端点抖动。
 */
function avoidCrowd(raw: number, used: readonly number[], opt: RouteOptions): number {
  if (used.length === 0) return raw;
  const clash = (v: number): boolean => used.some((u) => Math.abs(u - v) < PORT_CLASH);
  if (!clash(raw)) return raw;
  const up = clamp(raw + PORT_SHIFT, opt.portMin, opt.portMax);
  if (!clash(up)) return up;
  const down = clamp(raw - PORT_SHIFT, opt.portMin, opt.portMax);
  if (!clash(down)) return down;
  /* 都挤：取「离最近邻居最远」的那个，保证端点仍然分开而不是全部塌到夹边值 */
  let best = clash(raw) ? up : raw;
  let bestGap = -1;
  for (const v of [raw, up, down]) {
    let gap = Infinity;
    for (const u of used) gap = Math.min(gap, Math.abs(u - v));
    if (gap > bestGap + 1e-9) {
      bestGap = gap;
      best = v;
    }
  }
  return clamp(best, opt.portMin, opt.portMax);
}

export interface PortCandidate {
  /** 契约要求的端口对（PortPair 只存 side + offset，坐标在 from/to 里） */
  pair: PortPair;
  fromSide: PortSide;
  toSide: PortSide;
  /** 真实端口点（落在节点边框上） */
  from: Point;
  to: Point;
  /** 沿外法线外推一个 stub 之后的点；正交段从这里开始算起 */
  fromStub: Point;
  toStub: Point;
  /** 0/1/2：出边或入边方向与「指向对端」相悖的个数，乘以 directionPenalty */
  dirBad: number;
  /** 出端口所在边 + 入端口所在边上的已用端口数，乘以 portCrowdCost */
  crowd: number;
  /** 下界：stub 间距离 + 方向/拥挤惩罚；不含 A* 结果，可安全用于早停 */
  bound: number;
  outRank: number;
  inRank: number;
}

/** stub 至少要越过「视觉间隙」，否则拐点会藏在膨胀区里，看起来是贴着卡片折的 */
export function stubDistance(opt: RouteOptions): number {
  return Math.max(opt.portStub, opt.obstacleGap);
}

export function makePort(rect: NodeRect, side: PortSide, offset: number): Port {
  const p = portPoint(rect, side, offset);
  return { side, offset: round2(offset), x: round2(p.x), y: round2(p.y) };
}

export function stubOf(rect: NodeRect, side: PortSide, offset: number, opt: RouteOptions): Point {
  const p = portPoint(rect, side, offset);
  const n = portNormal(side);
  const d = stubDistance(opt);
  return { x: round2(p.x + n.x * d), y: round2(p.y + n.y * d) };
}

/**
 * 生成全部端口对并按 §3.3 的确定性排序键排好、截断。
 *
 * 传入 rect 而不是 uid：端口坐标要直接算出来，省得 router 再查一遍节点表。
 * 枚举范围是 `LINK_SIDES`（只有左右）：2×2 = 4 组，上下不再起线/落线。
 */
export function portCandidates(from: NodeRect, to: NodeRect, opt: RouteOptions, usage: PortUsage): PortCandidate[] {
  const fromCenter = centerOf(from);
  const toCenter = centerOf(to);
  const out: PortCandidate[] = [];
  for (const outSide of LINK_SIDES) {
    const rawFrom = portOffsetFor(from, outSide, toCenter, opt);
    const fromOffset = avoidCrowd(rawFrom, usedOffsets(usage, from.uid, outSide), opt);
    const outNormal = portNormal(outSide);
    const outBad = outNormal.x * (toCenter.x - fromCenter.x) + outNormal.y * (toCenter.y - fromCenter.y) < 0 ? 1 : 0;
    for (const inSide of LINK_SIDES) {
      const rawTo = portOffsetFor(to, inSide, fromCenter, opt);
      const toOffset = avoidCrowd(rawTo, usedOffsets(usage, to.uid, inSide), opt);
      const inNormal = portNormal(inSide);
      /* 入端口的法线朝外，要求它「朝向来源侧」，所以看点积的相反数 */
      const inBad = inNormal.x * (fromCenter.x - toCenter.x) + inNormal.y * (fromCenter.y - toCenter.y) < 0 ? 1 : 0;
      const dirBad = outBad + inBad;
      const crowd = crowdOf(usage, from.uid, outSide) + crowdOf(usage, to.uid, inSide);
      const fromPoint = portPoint(from, outSide, fromOffset);
      const toPoint = portPoint(to, inSide, toOffset);
      const d = stubDistance(opt);
      const fromStub = { x: fromPoint.x + outNormal.x * d, y: fromPoint.y + outNormal.y * d };
      const toStub = { x: toPoint.x + inNormal.x * d, y: toPoint.y + inNormal.y * d };
      out.push({
        pair: {
          from: outSide,
          to: inSide,
          fromOffset: round2(fromOffset),
          toOffset: round2(toOffset),
        },
        fromSide: outSide,
        toSide: inSide,
        from: { x: round2(fromPoint.x), y: round2(fromPoint.y) },
        to: { x: round2(toPoint.x), y: round2(toPoint.y) },
        fromStub: { x: round2(fromStub.x), y: round2(fromStub.y) },
        toStub: { x: round2(toStub.x), y: round2(toStub.y) },
        dirBad,
        crowd,
        bound: dist(fromStub, toStub) + dirBad * opt.directionPenalty + crowd * opt.portCrowdCost,
        outRank: SIDE_ORDER.indexOf(outSide),
        inRank: SIDE_ORDER.indexOf(inSide),
      });
    }
  }
  out.sort((a, b) => {
    if (Math.abs(a.bound - b.bound) > 1e-9) return a.bound - b.bound;
    if (a.outRank !== b.outRank) return a.outRank - b.outRank;
    if (a.inRank !== b.inRank) return a.inRank - b.inRank;
    if (Math.abs(a.pair.fromOffset - b.pair.fromOffset) > 1e-9) return a.pair.fromOffset - b.pair.fromOffset;
    return a.pair.toOffset - b.pair.toOffset;
  });
  return out.slice(0, Math.max(1, opt.maxPortPairs));
}

/**
 * 端口对的视觉分（§3.3 + §3.3.1）。
 * laneSoft 由调用方按「已提交平行段的软占用」算好传入，避免这里再持有一份冲突表。
 */
export function portPairScore(cand: PortCandidate, opt: RouteOptions, length: number, bends: number, crossingCost: number, laneSoft: number): number {
  const detour = Math.max(0, length - dist(cand.from, cand.to));
  return (
    length +
    bends * opt.bendCost +
    cand.crowd * opt.portCrowdCost +
    cand.dirBad * opt.directionPenalty +
    detour * opt.detourFactor +
    crossingCost +
    laneSoft
  );
}
