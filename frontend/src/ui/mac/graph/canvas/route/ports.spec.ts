/**
 * 端口对评分（spec §3.3）的单元覆盖。
 *
 * 为什么这些断言要写成「差分」而不是绝对值：分数里含 `length`、`dist`、`laneSoft`
 * 三个跟几何强耦合的项，写死数字会把测试变成实现快照，改一个几何细节就全红。
 * 差分只锁「这一项该扣多少」，正是规格真正要求的部分。
 */

import { describe, expect, it } from "vitest";
import { createPortUsage, crowdOf, portCandidates, portPairScore, registerPort } from "./ports";
import { resolveOptions } from "./options";
import type { NodeRect } from "./types";

const OPT = resolveOptions();
const ALL = resolveOptions({ maxPortPairs: 16 });

const node = (uid: string, x: number, y: number, w = 180, h = 64): NodeRect => ({ uid, x, y, w, h });
/** 源在左、目标在右的基准场景 */
const SRC = node("src", 0, 0);
const DST = node("dst", 400, 0);

function candidates(from: NodeRect, to: NodeRect, usage = createPortUsage()) {
  return portCandidates(from, to, ALL, usage);
}

describe(" 端口对评分", () => {
  it("只有左右两侧的 4 个端口对，且按 bound / outRank / inRank 升序", () => {
    const list = candidates(SRC, DST);
    /* 上下不再起线/落线：2 出边 × 2 入边 */
    expect(list).toHaveLength(4);
    expect(list.map((c) => c.fromSide).sort()).toEqual(["left", "left", "right", "right"]);
    expect(list.map((c) => c.toSide).sort()).toEqual(["left", "left", "right", "right"]);
    for (let i = 1; i < list.length; i += 1) {
      const a = list[i - 1];
      const b = list[i];
      const cmp = a.bound - b.bound || a.outRank - b.outRank || a.inRank - b.inRank;
      expect(cmp).toBeLessThanOrEqual(1e-9);
    }
  });

  it("方向不合理必须扣分：dirBad 每 +1 恰好再加 directionPenalty（相对负分）", () => {
    const list = candidates(SRC, DST);
    const good = list.find((c) => c.dirBad === 0);
    const bad = list.find((c) => c.dirBad === 1);
    expect(good).toBeDefined();
    expect(bad).toBeDefined();
    if (!good || !bad) return;

    /* 右→左 是顺方向；左→左 是逆着目标跑，视觉上就是「先往后退再绕回来」 */
    expect(good.fromSide).toBe("right");
    expect(good.toSide).toBe("left");
    expect(bad.dirBad).toBeGreaterThan(good.dirBad);

    const score = (cand: typeof good, opt: typeof OPT) => portPairScore(cand, opt, 400, 2, 0, 0);
    /* 去掉惩罚项后的差分只含几何差（detour 受端口坐标影响），两者相减把几何差抵消掉 */
    const withPenalty = score(bad, OPT) - score(good, OPT);
    const withoutPenalty = score(bad, resolveOptions({ directionPenalty: 0 })) - score(good, resolveOptions({ directionPenalty: 0 }));
    expect(withPenalty - withoutPenalty).toBeCloseTo(OPT.directionPenalty, 6);
  });

  it("方向不合理的那一侧排不到第一：bound 最小的候选必须无 dirBad", () => {
    const list = candidates(SRC, DST);
    expect(list[0].dirBad).toBe(0);
    expect(list[0].fromSide).toBe("right");
    expect(list[0].toSide).toBe("left");
    /* 逆着目标跑的那一类一定排在后面 */
    const firstBad = list.findIndex((c) => c.dirBad > 0);
    expect(firstBad).toBeGreaterThan(0);
  });

  it("端口拥挤要降分：crowd 每 +1 加 portCrowdCost", () => {
    const base = candidates(SRC, DST)[0];
    const clean = portPairScore({ ...base, crowd: 0 }, OPT, 400, 2, 0, 0);
    const crowded = portPairScore({ ...base, crowd: 3 }, OPT, 400, 2, 0, 0);
    expect(crowded - clean).toBeCloseTo(3 * OPT.portCrowdCost, 6);
  });

  it("穿越/泳道软占用也进分数：同一条路径有价穿越比绕行更贵时就该被否掉", () => {
    const base = candidates(SRC, DST)[0];
    const plain = portPairScore(base, OPT, 400, 2, 0, 0);
    const crossing = portPairScore(base, OPT, 400, 2, OPT.crossNodeCost, 0);
    const lane = portPairScore(base, OPT, 400, 2, 0, OPT.laneCrowdCost);
    expect(crossing - plain).toBeCloseTo(OPT.crossNodeCost, 6);
    expect(lane - plain).toBeCloseTo(OPT.laneCrowdCost, 6);
  });
});

describe(" 端口占用与避让", () => {
  it("同一个端口被占过之后，新候选会把偏移推开（≥ PORT_CLASH）", () => {
    const usage = createPortUsage();
    const first = portCandidates(SRC, DST, ALL, usage).find((c) => c.fromSide === "right");
    expect(first).toBeDefined();
    if (!first) return;
    expect(crowdOf(usage, SRC.uid, "right")).toBe(0);

    registerPort(usage, SRC.uid, "right", first.pair.fromOffset);
    expect(crowdOf(usage, SRC.uid, "right")).toBe(1);

    const second = portCandidates(SRC, DST, ALL, usage).find((c) => c.fromSide === "right");
    expect(second).toBeDefined();
    if (!second) return;
    expect(Math.abs(second.pair.fromOffset - first.pair.fromOffset)).toBeGreaterThanOrEqual(0.08);
    /* 位移要留在 [portMin, portMax] 里，别跑到圆角外 */
    expect(second.pair.fromOffset).toBeGreaterThanOrEqual(OPT.portMin);
    expect(second.pair.fromOffset).toBeLessThanOrEqual(OPT.portMax);
  });

  it("拥挤度按端口分别统计：占满 from 端不影响 to 端", () => {
    const usage = createPortUsage();
    registerPort(usage, SRC.uid, "right", 0.5);
    registerPort(usage, SRC.uid, "right", 0.62);
    expect(crowdOf(usage, SRC.uid, "right")).toBe(2);
    expect(crowdOf(usage, DST.uid, "left")).toBe(0);
  });

  it("端口偏移被夹在 [portMin, portMax]，不会贴到圆角上", () => {
    for (const cand of candidates(SRC, DST)) {
      expect(cand.pair.fromOffset).toBeGreaterThanOrEqual(OPT.portMin - 1e-9);
      expect(cand.pair.fromOffset).toBeLessThanOrEqual(OPT.portMax + 1e-9);
      expect(cand.pair.toOffset).toBeGreaterThanOrEqual(OPT.portMin - 1e-9);
      expect(cand.pair.toOffset).toBeLessThanOrEqual(OPT.portMax + 1e-9);
    }
  });

  it("maxPortPairs 截断按 bound 从小到大，只留下界最小的那几个", () => {
    const few = portCandidates(SRC, DST, resolveOptions({ maxPortPairs: 2 }), createPortUsage());
    const many = portCandidates(SRC, DST, ALL, createPortUsage());
    expect(few).toHaveLength(2);
    expect(few.map((c) => c.bound)).toEqual(many.slice(0, 2).map((c) => c.bound));
  });
});
