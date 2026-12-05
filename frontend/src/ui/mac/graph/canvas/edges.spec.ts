/**
 * 走线几何的契约测试（v2）。
 *
 * 【为什么改旧断言】旧版《edges.spec.ts》的 13 条里有 5 条把「比例常数」写死成了实现
 * 细节，v2 换成动态泳道 + 端口评分后它们必然失效，改法如下（逐条）：
 *
 * 1. 旧「正向四个折点」→ 折点数不再固定（端口 stub 会让它 ≥4），改为断言「正交 + 端点
 *    落在卡片边界 + 首末端口方向合理」。写死 4 会把 stub 长度当契约，那是视觉细节。
 * 2. 旧「竖段 x === qa.x - LANE_INSET(16)」→ LANE_INSET 是旧硬编码常量，v2 的泳道由
 *    `laneMinGap/laneMaxGap` 动态算，改为断言「竖段落在两列之间的空隙内」。
 * 3. 旧「扇出/扇入竖段 x 完全相同（共干）」→ v2 是「同侧出线 + 各占一条泳道」，两条线
 *    不再共线（否则会糊成一条 1px 的线），改为断言「同侧 + 端点不重合」。
 * 4. 旧「两条正向边间距正好 LANE_STEP(14)」→ 间距是动态的，改为 §3.5 的硬约束
 *    `≥ edgeGap - 0.5`（同一条泳道组内不许贴到糊）。
 * 5. 旧「回退走廊共用 y / 竖线间距 ≥6」→ 走廊由 A* 决定，「共用」不再是目标；保留
 *    「两条回退线不许重叠」的实质，值改成 edgeGap 口径。
 *
 * 新增：严格避障、有价穿越阈值两侧、增量复用、60 节点 90 边的耗时上限。
 */

import { describe, expect, it } from "vitest";
import type { PlanEdgeKind } from "../../../../api/types";
import { LABEL_MIN_SPAN, edgeKeyOf, edgeLook, pathMidpoint, previewPath, roundPath, routeEdges } from "./edges";
import { NODE_H, NODE_W } from "./layout";
import { pathLength, portNormal } from "./route/geometry";
import type { EdgeRoute, NodeRect, Point, RouteEdgeInput, RouteInput, RouteOptions, RouteOutput } from "./route/types";

const GAP = 8; // DEFAULT_OPTIONS.edgeGap
const node = (uid: string, x: number, y: number, w = NODE_W, h = NODE_H): NodeRect => ({ uid, x, y, w, h });
const edgeOf = (from: string, to: string, kind: PlanEdgeKind = "flow"): RouteEdgeInput => ({ key: edgeKeyOf(from, to, kind), from, to, kind });

function run(nodes: NodeRect[], edges: RouteEdgeInput[], options?: Partial<RouteOptions>, prev?: RouteOutput): RouteOutput {
  const input: RouteInput = { nodes, edges, dirty: new Set<string>() };
  if (options) input.options = options;
  if (prev) input.prev = prev.routes;
  return routeEdges(input);
}

function routeOf(out: RouteOutput, from: string, to: string, kind: PlanEdgeKind = "flow"): EdgeRoute {
  const r = out.routes.get(edgeKeyOf(from, to, kind));
  if (!r) throw new Error(`没有算出 ${from}->${to}`);
  return r;
}

/** 每段必须水平或垂直，且不能有零长段 */
function expectOrthogonal(points: Point[]): void {
  expect(points.length).toBeGreaterThanOrEqual(2);
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1];
    const b = points[i];
    const horiz = Math.abs(a.y - b.y) <= 0.51;
    const vert = Math.abs(a.x - b.x) <= 0.51;
    expect(horiz || vert).toBe(true);
    expect(Math.abs(a.x - b.x) + Math.abs(a.y - b.y)).toBeGreaterThan(0.5);
  }
}

const onBorder = (p: Point, n: NodeRect): boolean => {
  const onX = Math.abs(p.x - n.x) < 0.51 || Math.abs(p.x - (n.x + n.w)) < 0.51;
  const onY = Math.abs(p.y - n.y) < 0.51 || Math.abs(p.y - (n.y + n.h)) < 0.51;
  return (onX && p.y >= n.y - 0.51 && p.y <= n.y + n.h + 0.51) || (onY && p.x >= n.x - 0.51 && p.x <= n.x + n.w + 0.51);
};

/** 第一段是否沿端口外法线「往外」走；>0 表示真的从边界出去，而不是贴着卡片侧滑 */
function outward(r: EdgeRoute): number {
  const d = { x: r.points[1].x - r.points[0].x, y: r.points[1].y - r.points[0].y };
  const n = portNormal(r.ports.from);
  return d.x * n.x + d.y * n.y;
}

/** 最后一段是否「迎着」入端口的外法线走（即垂直扎进卡片） */
function inward(r: EdgeRoute): number {
  const last = r.points.length - 1;
  const d = { x: r.points[last - 1].x - r.points[last].x, y: r.points[last - 1].y - r.points[last].y };
  const n = portNormal(r.ports.to);
  return d.x * n.x + d.y * n.y;
}

interface VSeg {
  x: number;
  top: number;
  bottom: number;
}
function verticals(points: Point[]): VSeg[] {
  const out: VSeg[] = [];
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1];
    const b = points[i];
    if (Math.abs(a.x - b.x) <= 0.51) out.push({ x: a.x, top: Math.min(a.y, b.y), bottom: Math.max(a.y, b.y) });
  }
  return out;
}

describe("正向 / 反向 / 同列上下", () => {
  const a = node("a", 0, 0);
  const b = node("b", 400, 0);

  it("正向：右端口出、左端口进，端点落在卡片边界上", () => {
    const out = run([a, b], [edgeOf("a", "b")]);
    const r = routeOf(out, "a", "b");
    expectOrthogonal(r.points);
    expect(r.ports.from).toBe("right");
    expect(r.ports.to).toBe("left");
    expect(r.back).toBe(false);
    expect(onBorder(r.points[0], a)).toBe(true);
    expect(onBorder(r.points[r.points.length - 1], b)).toBe(true);
    expect(r.crossed).toEqual([]);
  });

  it("反向：标记为 back，仍然正交，且不从卡片正中间穿回去", () => {
    const out = run([a, b], [edgeOf("b", "a", "rework")]);
    const r = routeOf(out, "b", "a", "rework");
    expectOrthogonal(r.points);
    expect(r.back).toBe(true);
    expect(onBorder(r.points[0], b)).toBe(true);
    expect(onBorder(r.points[r.points.length - 1], a)).toBe(true);
    expect(r.crossed).toEqual([]);
  });

  it("同列上下：走两张卡之间的横穿，不甩到底部走廊（长度不爆炸）", () => {
    const c = node("c", 0, 200);
    const out = run([a, c], [edgeOf("a", "c")]);
    const r = routeOf(out, "a", "c");
    expectOrthogonal(r.points);
    expect(r.back).toBe(false);
    expect(onBorder(r.points[r.points.length - 1], c)).toBe(true);
    /* 目标就在正下方 200px：绕底部走廊会到 700+，这里必须明显更短 */
    expect(r.length).toBeLessThan(520);
    expect(r.crossed).toEqual([]);
  });
});

describe("自环 / 扇出 / 扇入", () => {
  it("自环：右侧出、右侧回（上下不再起线），4 点 3 折，不需要 A* 也不会穿自己", () => {
    const a = node("a", 0, 0);
    const out = run([a], [edgeOf("a", "a", "join")]);
    const r = routeOf(out, "a", "a", "join");
    expectOrthogonal(r.points);
    expect(r.ports.from).toBe("right");
    expect(r.ports.to).toBe("right");
    /* 两个端口必须错开，否则环会塌成 0 长（视觉上什么都没有） */
    expect(r.ports.fromOffset).not.toBe(r.ports.toOffset);
    expect(r.points.length).toBeGreaterThanOrEqual(4);
    expect(r.back).toBe(true);
    expect(r.crossed).toEqual([]);
  });

  it("扇出：同源三条线各自选端口，但都从边界垂直出线、端点不重合", () => {
    const a = node("a", 0, 100);
    const targets = [node("b", 400, 0), node("c", 400, 100), node("d", 400, 200)];
    const edges = targets.map((t) => edgeOf("a", t.uid, "parallel"));
    const out = run([a, ...targets], edges);
    const routes = targets.map((t) => routeOf(out, "a", t.uid, "parallel"));
    routes.forEach((r, i) => {
      expectOrthogonal(r.points);
      expect(onBorder(r.points[0], a)).toBe(true);
      /* 第一段必须沿端口外法线往外走（不许一出场就贴着卡片侧滑） */
      expect(outward(r)).toBeGreaterThan(0);
      expect(r.back).toBe(false);
      expect(r.crossed).toEqual([]);
      expect(onBorder(r.points[r.points.length - 1], targets[i])).toBe(true);
    });
    /* 三条线的出口点两两不重合 —— 这是 v2 对「共干」的表达：各占一个端口位 */
    const exits = routes.map((r) => `${Math.round(r.points[0].x * 10)},${Math.round(r.points[0].y * 10)}`);
    expect(new Set(exits).size).toBe(3);
  });

  it("扇入：三条线各自选端口，但都垂直进线、端点不重合", () => {
    const qa = node("qa", 400, 100);
    const sources = [node("s1", 0, 0), node("s2", 0, 100), node("s3", 0, 200)];
    const edges = sources.map((s) => edgeOf(s.uid, "qa"));
    const out = run([qa, ...sources], edges);
    const routes = sources.map((s) => routeOf(out, s.uid, "qa"));
    routes.forEach((r, i) => {
      expectOrthogonal(r.points);
      expect(inward(r)).toBeGreaterThan(0);
      expect(onBorder(r.points[0], sources[i])).toBe(true);
      expect(r.crossed).toEqual([]);
    });
    const entries = routes.map((r) => `${Math.round(r.points[r.points.length - 1].x * 10)},${Math.round(r.points[r.points.length - 1].y * 10)}`);
    expect(new Set(entries).size).toBe(3);
  });
});

describe("避障与有价穿越", () => {
  const a = node("a", 0, 0);
  const b = node("b", 400, 0);
  /* 挡在走廊中间、但上方还留得下一行走廊 —— A* 能绕开 */
  const wall = node("wall", 240, 20, 100, 30);
  const nodes = [a, b, wall];

  it("严格模式（detourFactor=0 关闭有价穿越）：crossed 必须为空", () => {
    const out = run(nodes, [edgeOf("a", "b")], { detourFactor: 0 });
    const r = routeOf(out, "a", "b");
    expectOrthogonal(r.points);
    expect(r.crossed).toEqual([]);
    /* 绕行真的存在：中线 y=36 的直线是 224，绕开必须离开这条走廊 */
    expect(r.length).toBeGreaterThan(224);
    expect(r.points.length).toBeGreaterThanOrEqual(4);
    expect(r.points.some((p) => Math.abs(p.y - 36) > 12)).toBe(true);
  });

  it("有价穿越阈值：crossNodeCost 大到不划算 → 不穿；小到划算 → 穿过去", () => {
    /* 同一份几何，只改 crossingCost，等于把阈值上下两侧各测一次（§3.3.1） */
    const avoid = run(nodes, [edgeOf("a", "b")], { crossNodeCost: 1e6 });
    const cross = run(nodes, [edgeOf("a", "b")], { crossNodeCost: 1 });
    const avoidRoute = routeOf(avoid, "a", "b");
    const crossRoute = routeOf(cross, "a", "b");
    expect(avoidRoute.crossed).toEqual([]);
    expect(crossRoute.crossed).toContain("wall");
    /* 穿越的收益必须体现在长度上，否则这条断言只是「换了个参数」 */
    expect(pathLength(crossRoute.points)).toBeLessThan(pathLength(avoidRoute.points));
  });

  it("走廊被整堵墙封死：必须穿过去，并且如实标注 crossed", () => {
    /* 用户口径：宁可让线穿过节点（卡片变半透明），也不能出现画不出来的线 */
    const blocked = [a, b, node("wall", 240, -40, 100, 168)];
    const out = run(blocked, [edgeOf("a", "b")], { detourFactor: 0, crossNodeCost: 1e6 });
    const r = routeOf(out, "a", "b");
    expectOrthogonal(r.points);
    expect(r.crossed).toEqual(["wall"]);
    expect(r.points.length).toBe(2);
    expect(r.points[0].y).toBeCloseTo(r.points[1].y, 1);
  });
});

describe("平行间距 / 标签 / 确定性", () => {
  it("同一段空隙里的两条线：平行段不重合（≥ edgeGap - 0.5）", () => {
    /* 两条线必须交换上下位置（X 形），竖段的 y 区间一定重叠 —— 否则断言是空转的 */
    const nodes = [node("a", 0, 0), node("b", 0, 200), node("c", 600, 0), node("d", 600, 200)];
    const out = run(nodes, [edgeOf("a", "d"), edgeOf("b", "c")]);
    const first = verticals(routeOf(out, "a", "d").points);
    const second = verticals(routeOf(out, "b", "c").points);
    let checked = 0;
    for (const v1 of first) {
      for (const v2 of second) {
        if (Math.min(v1.bottom, v2.bottom) - Math.max(v1.top, v2.top) <= 1) continue;
        checked += 1;
        expect(Math.abs(v1.x - v2.x)).toBeGreaterThanOrEqual(GAP - 0.5);
      }
    }
    expect(checked).toBeGreaterThan(0);
  });

  it("标签只落在 ≥ labelMinSpan 的水平段上（放不下就不给）", () => {
    const nodes = [node("a", 0, 0), node("b", 1200, 0), node("c", 1200, 200)];
    const out = run(nodes, [edgeOf("a", "b"), edgeOf("a", "c", "parallel")]);
    expect(out.routes.size).toBe(2);
    for (const r of out.routes.values()) {
      if (!r.label) continue;
      const row = r.points
        .slice(1)
        .map((p, i) => ({ a: r.points[i], b: p }))
        .filter((s) => Math.abs(s.a.y - s.b.y) <= 0.51 && Math.abs(s.a.y - r.label!.y) <= 0.51)
        .map((s) => ({ left: Math.min(s.a.x, s.b.x), right: Math.max(s.a.x, s.b.x) }))
        .find((s) => r.label!.x >= s.left - 0.51 && r.label!.x <= s.right + 0.51);
      expect(row).toBeTruthy();
      expect(row!.right - row!.left).toBeGreaterThanOrEqual(LABEL_MIN_SPAN - 0.51);
    }
    expect(routeOf(out, "a", "b").label).not.toBeNull();
  });

  it("确定性：同一份输入算两遍，逐点完全相等", () => {
    const nodes = [node("a", 0, 0), node("b", 400, 0), node("c", 400, 200), node("d", 0, 200)];
    const edges = [edgeOf("a", "b"), edgeOf("a", "c"), edgeOf("d", "c", "rework"), edgeOf("c", "a", "reject")];
    const first = run(nodes, edges);
    const second = run(nodes, edges);
    expect(second.stats.computed).toBe(first.stats.computed);
    for (const [key, r] of first.routes) {
      const again = second.routes.get(key);
      expect(again).toBeDefined();
      expect(again!.points).toEqual(r.points);
      expect(again!.ports).toEqual(r.ports);
      expect(again!.crossed).toEqual(r.crossed);
    }
  });
});

describe("增量复用", () => {
  it("dirty 为空 + prev 命中：reused>0、computed=0，且逐点相等", () => {
    const nodes = [node("a", 0, 0), node("b", 400, 0), node("c", 400, 200), node("d", 0, 200)];
    const edges = [edgeOf("a", "b"), edgeOf("a", "c"), edgeOf("d", "c", "rework")];
    const first = run(nodes, edges);
    const second = run(nodes, edges, undefined, first);
    expect(second.stats.reused).toBe(3);
    expect(second.stats.computed).toBe(0);
    for (const [key, r] of first.routes) expect(second.routes.get(key)!.points).toEqual(r.points);
  });

  it("节点动了就必须重算那条边，没动的保持复用", () => {
    const nodes = [node("a", 0, 0), node("b", 400, 0), node("c", 400, 200), node("d", 0, 200)];
    const edges = [edgeOf("a", "b"), edgeOf("d", "c", "rework")];
    const first = run(nodes, edges);
    const moved = [nodes[0], nodes[1], node("c", 400, 320), nodes[3]];
    const second = routeEdges({ nodes: moved, edges, prev: first.routes, dirty: new Set(["c"]) });
    expect(second.stats.computed).toBe(1);
    expect(second.stats.reused).toBe(1);
    expect(second.routes.get(edgeKeyOf("a", "b"))!.points).toEqual(first.routes.get(edgeKeyOf("a", "b"))!.points);
  });
});

describe("规模与渲染工具", () => {
  it("60 节点 90 边：整图重算的耗时上限 25ms（jsdom 放宽；真机实测约 6ms）", () => {
    const cols = 10;
    const rows = 6;
    const nodes: NodeRect[] = [];
    for (let r = 0; r < rows; r += 1) {
      for (let c = 0; c < cols; c += 1) nodes.push(node(`n${r}_${c}`, c * 300, r * 160));
    }
    const edges: RouteEdgeInput[] = [];
    for (let r = 0; r < rows; r += 1) {
      for (let c = 0; c < cols - 1; c += 1) edges.push(edgeOf(`n${r}_${c}`, `n${r}_${c + 1}`));
    }
    for (let c = 0; c < cols; c += 1) {
      for (let r = 0; r + 2 < rows; r += 1) {
        if (edges.length < 90) edges.push(edgeOf(`n${r}_${c}`, `n${r + 2}_${c}`, "parallel"));
      }
    }
    expect(nodes).toHaveLength(60);
    expect(edges).toHaveLength(90);

    /* 取 3 次里的最小：第一次含 jsdom 下的 JIT 冷启动（实测 28ms），测的是稳态预算；
       同时每单次都不许超过 60ms，防止「靠侥幸的一次」把回归盖住。 */
    const samples: number[] = [];
    let last = run(nodes, edges);
    for (let i = 0; i < 3; i += 1) {
      last = run(nodes, edges);
      samples.push(last.stats.ms);
    }
    expect(last.routes.size).toBe(90);
    expect(Math.min(...samples)).toBeLessThanOrEqual(25);
    expect(Math.max(...samples)).toBeLessThanOrEqual(60);
  });

  it("roundPath / previewPath / pathMidpoint / edgeLook 仍然可用（兼容层不许断）", () => {
    const pts = [
      { x: 0, y: 0 },
      { x: 100, y: 0 },
      { x: 100, y: 60 },
    ];
    expect(roundPath(pts)).toMatch(/^M 0 0 L .* Q /);
    expect(roundPath(pts, 0)).toBe("M 0 0 L 100 0 L 100 60");
    expect(previewPath({ x: 0, y: 0 }, { x: 100, y: 40 })).toMatch(/^M 0 0/);
    expect(pathMidpoint(pts)).toEqual({ x: 80, y: 0 });
    expect(edgeLook("flow", true).marker).toBe("critical");
    expect(edgeLook("rework", true).color).toBe("#d94f4f");
  });
});

/* P0-1 回归：`crossed` / `length` 从「当前矩形集合 × 当前路径」派生，任何一侧变了都要跟着变；
   三条测试都刻意把 `dirty` 传空，逼引擎只能靠「障碍快照比对」+「每帧重算派生值」自救。 */
describe("crossed 每帧派生（P0-1 回归）", () => {
  const A = node("A", 0, 0);
  const B = node("B", 600, 0);
  const far = node("C", 300, -320);
  const onLine = node("C", 300, 40); // 正好压在 A→B 的水平段 y=60 上
  const edges = [edgeOf("A", "B")];

  /** 独立实现「段 × 非端点矩形」相交，故意不复用引擎代码：断的是与渲染几何的一致性 */
  function hitsOf(points: Point[], exclude: string[], nodes: NodeRect[]): string[] {
    const hits: string[] = [];
    for (const n of nodes) {
      if (exclude.includes(n.uid)) continue;
      let hit = false;
      for (let i = 1; i < points.length && !hit; i += 1) {
        const a = points[i - 1];
        const b = points[i];
        hit =
          Math.abs(a.y - b.y) <= 0.51
            ? a.y > n.y && a.y < n.y + n.h && Math.max(a.x, b.x) > n.x && Math.min(a.x, b.x) < n.x + n.w
            : a.x > n.x && a.x < n.x + n.w && Math.max(a.y, b.y) > n.y && Math.min(a.y, b.y) < n.y + n.h;
      }
      if (hit) hits.push(n.uid);
    }
    return hits.sort();
  }

  it("单节点位移压到线上：几何不许复用，crossed 与真实穿卡一致（漏报回归）", () => {
    const first = run([A, B, far], edges);
    const r1 = routeOf(first, "A", "B");
    expect(r1.crossed).toEqual(hitsOf(r1.points, ["A", "B"], [A, B, far]));
    expect(r1.crossed).toEqual([]);
    const second = run([A, B, onLine], edges, undefined, first);
    const r2 = routeOf(second, "A", "B");
    /* 端点一动没动，但第三方矩形变了 → 必须重算，不能把旧几何原样端上来 */
    expect(second.stats.reused).toBe(0);
    expect(second.stats.computed).toBe(1);
    /* 不管引擎是绕开还是穿过去，报出来的集合都要和画出来的线一致 */
    expect(r2.crossed).toEqual(hitsOf(r2.points, ["A", "B"], [A, B, onLine]));
  });

  it("位移复原：crossed 立刻回到空，不留上一帧的误报", () => {
    const first = run([A, B, far], edges);
    const second = run([A, B, onLine], edges, undefined, first);
    expect(routeOf(second, "A", "B").crossed).toEqual(hitsOf(routeOf(second, "A", "B").points, ["A", "B"], [A, B, onLine]));
    const back = run([A, B, far], edges, undefined, second);
    expect(routeOf(back, "A", "B").crossed).toEqual([]);
    expect(back.stats.reused + back.stats.computed).toBe(1);
  });

  it("prev 里的 crossed/length 是脏的：输出必须被 points 重新覆盖", () => {
    const first = run([A, B, far], edges);
    const real = routeOf(first, "A", "B");
    const tampered = new Map<string, EdgeRoute>(first.routes);
    tampered.set(edgeKeyOf("A", "B", "flow"), { ...real, crossed: ["node:FAKE"], length: 9999 });
    const prev: RouteOutput = { routes: tampered, stats: first.stats };

    const out = run([A, B, far], edges, undefined, prev);
    const r = routeOf(out, "A", "B");
    expect(r.crossed).toEqual([]);
    expect(r.length).toBeCloseTo(real.length, 2);
    expect(r.points).toEqual(real.points);
    /* 几何确实走了复用分支 —— 反过来证明「复用 ≠ 复用派生值」 */
    expect(out.stats.reused).toBe(1);
  });
});
