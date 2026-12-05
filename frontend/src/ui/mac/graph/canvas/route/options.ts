/**
 * 路由默认参数（spec §3.1 的默认值表）。
 *
 * 为什么单独一个文件：`types.ts` 是纯契约、不许有运行时值；把默认值塞进去会让
 * 「类型文件」被运行时 import，route → canvas 的循环依赖又回来了。默认值集中在这里，
 * 调用方只传要覆盖的那几项（`PlanCanvasProps.routing`）。
 */

import type { RouteOptions } from "./types";

/** 显式列出键名，不依赖 Object.keys 的遍历顺序（§8.1 的确定性要求） */
const OPTION_KEYS: readonly (keyof RouteOptions)[] = [
  "obstacleGap",
  "edgeGap",
  "laneMinGap",
  "laneMaxGap",
  "portMin",
  "portMax",
  "portStub",
  "bendCost",
  "crossNodeCost",
  "portCrowdCost",
  "laneCrowdCost",
  "directionPenalty",
  "detourFactor",
  "maxBends",
  "labelMinSpan",
  "cornerRadius",
  "selfLoopGap",
  "maxPortPairs",
  "reuseEpsilon",
];

export const DEFAULT_OPTIONS: RouteOptions = {
  obstacleGap: 12,
  edgeGap: 8,
  laneMinGap: 8,
  laneMaxGap: 18,
  /*
   * 端口沿边的可落点区间（相对边长）。原来 0.18/0.82：176 宽的边最远能偏离边中点 56px
   * （验收实测并行边最远偏离端口中心 36px），而卡片上只画了**一个**边中点圆点 ——
   * 三条边散在边上时看起来像是「从卡片中间冒出来」。
   * 收紧到 0.36/0.64：长边最大偏离 ≤24.6px、短边（72）≤10px，仍围着那个圆点；
   * 边长 0.28 的可用跨度按 PORT_CLASH=0.08（≈14px）还能排 3 个不打架的落点，
   * 再多的并行边由 portCrowdCost 推去别的边或换折向，而不是继续往外散。
   * 需要旧的宽散布：`<PlanCanvas routing={{ portMin: 0.18, portMax: 0.82 }} />`。
   */
  portMin: 0.36,
  portMax: 0.64,
  portStub: 12,
  bendCost: 14,
  /*
   * lead 定的值：spec §3.1 原写 260，实测（10×6 网格 90 条边）`crossed` 一条都不出现——
   * 260 / detourFactor 0.35 ≈ 743px 额外绕行才划算，紧凑布局里绕开一张卡只多走 100~150px。
   * 于是「节点被连线穿过时半透明」这条需求在真实数据上永远是死代码。
   * 55 / 0.35 ≈ 157px：宁可走直线、让被穿过的卡片自己变半透明，也不做无意义的绕行。
   * 想要旧的严格避障语义：`<PlanCanvas routing={{ crossNodeCost: 0 }} />`。
   */
  crossNodeCost: 55,
  portCrowdCost: 10,
  laneCrowdCost: 8,
  directionPenalty: 24,
  detourFactor: 0.35,
  maxBends: 10,
  labelMinSpan: 58,
  cornerRadius: 12,
  selfLoopGap: 28,
  maxPortPairs: 8,
  reuseEpsilon: 0.5,
};

/**
 * 合并局部覆盖。只认有限数字：NaN/Infinity 会把 A* 的启发值污染成 NaN，
 * 那种错误在画布上表现为「整张图没线」，排查成本极高，所以在入口就挡掉。
 */
export function resolveOptions(partial?: Partial<RouteOptions>): RouteOptions {
  if (!partial) return DEFAULT_OPTIONS;
  const out: RouteOptions = { ...DEFAULT_OPTIONS };
  for (const key of OPTION_KEYS) {
    const value = partial[key];
    if (typeof value === "number" && Number.isFinite(value)) out[key] = value;
  }
  /* 比例类参数越界会让端口跑到圆角外或反过来；夹住比让调用方背锅便宜 */
  out.portMin = Math.min(Math.max(out.portMin, 0), 0.5);
  out.portMax = Math.min(Math.max(out.portMax, out.portMin + 0.02), 1);
  out.laneMaxGap = Math.max(out.laneMaxGap, out.laneMinGap);
  out.maxPortPairs = Math.max(1, Math.round(out.maxPortPairs));
  out.maxBends = Math.max(2, Math.round(out.maxBends));
  return out;
}
