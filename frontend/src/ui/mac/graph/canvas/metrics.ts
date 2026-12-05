/**
 * 节点上的数字格式化与运行态着色：token/耗时缩写、状态→色阶、徽标取值。
 */

import type { CanvasNode, RunNodeBadge } from "./types";

export function shortTokens(value: number): string {
  const n = Math.max(0, Math.round(value));
  if (n < 1000) return String(n);
  const trim = (x: number) => (x >= 100 ? String(Math.round(x)) : x.toFixed(1).replace(/\.0$/, ""));
  const k = n / 1000;
  /* 999_999 四舍五入后是 1000k：直接进位到 M，别让卡上出现「1000k」 */
  if (k < 999.5) return `${trim(k)}k`;
  return `${trim(n / 1_000_000)}M`;
}

/** 耗时：400 → 0.4s，12000 → 12s，80000 → 1m20s，3_900_000 → 1h5m。 */
export function shortMs(value: number): string {
  const ms = Math.max(0, Math.round(value));
  if (ms === 0) return "0s";
  if (ms < 1000) return `${(ms / 1000).toFixed(1).replace(/\.0$/, "")}s`;
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec}s`;
  const min = Math.floor(sec / 60);
  if (min < 60) return sec % 60 ? `${min}m${sec % 60}s` : `${min}m`;
  const hour = Math.floor(min / 60);
  return min % 60 ? `${hour}h${min % 60}m` : `${hour}h`;
}

export type RunTone = "run" | "ok" | "bad" | "wait" | "skip" | "idle";

export const RUN_LABEL: Record<string, string> = {
  pending: "排队中",
  ready: "就绪",
  running: "运行中",
  done: "完成",
  failed: "失败",
  skipped: "跳过",
  waiting_human: "等待人工",
};

/** 状态字符串 → 状态点的颜色语义。未知状态按灰点处理，不猜。 */
export function runTone(status: string): RunTone {
  switch (status.trim().toLowerCase()) {
    case "done":
    case "completed":
    case "succeeded":
    case "passed":
    case "ok":
      return "ok";
    case "running":
    case "in_progress":
    case "started":
      return "run";
    case "failed":
    case "error":
    case "timeout":
    case "bad":
      return "bad";
    case "waiting_human":
    case "waiting":
    case "waiting_rework":
    case "held":
      return "wait";
    case "skipped":
    case "canceled":
    case "stopped":
      return "skip";
    default:
      return "idle";
  }
}

/**
 * 反查某张卡这次运行的结果。键的优先级：画布 uid（PlanPage 的 `node:<node_uid>`）
 * → node_uid → 后端 task_uid → 卡上编号 → 展开列表里的第一条任务。
 * 一个都没命中就返回 null，调用方据此整行不渲染。
 */
export function badgeOf(node: CanvasNode, map?: Record<string, RunNodeBadge>): RunNodeBadge | null {
  if (!map) return null;
  const keys = [
    node.uid,
    node.uid.startsWith("node:") ? node.uid.slice("node:".length) : null,
    node.taskUid,
    node.badge,
    node.tasks?.[0]?.uid,
  ];
  for (const key of keys) {
    if (!key) continue;
    const hit = map[key];
    if (hit) return hit;
  }
  return null;
}

/**
 * 半透明叠加位签名（见 spec §7.2）：`t`=静态连线穿过、`x`=拖拽经过/候选落点、
 * `s`=连线源（保持不透明）。固定按 s < t < x 拼，等价于「取到就 push 再 sort」，
 * 但不分配数组 —— 这个函数每帧每张卡都要跑一次。
 */
export function overlaySignature(traversed: boolean, crossed: boolean, source: boolean): string {
  let out = "";
  if (source) out += "s";
  if (traversed) out += "t";
  if (crossed) out += "x";
  return out;
}
