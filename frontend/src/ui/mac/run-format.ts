import type { Run } from "../../api/types";

export const STATUS_LABEL: Record<Run["status"], string> = {
  created: "已创建",
  running: "运行中",
  paused: "已暂停",
  waiting_human: "等待人工",
  finished: "已完成",
  failed: "失败",
  stopped: "已停止",
};

export const PHASE_LABEL: Record<string, string> = {
  idea: "想法",
  discussion: "讨论",
  proposal: "方案",
  requirement: "需求",
  design: "设计",
  tasks: "任务分解",
  execution: "执行",
  delivery: "交付",
};

export type Tone = "idle" | "run" | "wait" | "ok" | "bad" | "stop";

export function statusTone(status: Run["status"]): Tone {
  switch (status) {
    case "running": return "run";
    case "paused": return "wait";
    case "waiting_human": return "wait";
    case "finished": return "ok";
    case "failed": return "bad";
    case "stopped": return "stop";
    default: return "idle";
  }
}

/** 节点状态 → 画布 tone。运行页与编排页的运行叠加层共用这一套口径。 */
export function nodeStatusTone(status: string): Tone {
  switch (status) {
    case "done": return "ok";
    case "running": return "run";
    case "waiting_human": return "wait";
    case "failed": return "bad";
    case "skipped": return "stop";
    default: return "idle";
  }
}

export function phaseLabel(phase: string | null | undefined): string {
  if (!phase) return "—";
  return PHASE_LABEL[phase] ?? phase;
}

export type Progress = { done: number; total: number; pct: number; known: boolean };

export function progress(run: Run): Progress {
  const total = run.nodes_total ?? 0;
  const done = run.nodes_done ?? 0;
  if (!total) return { done, total, pct: 0, known: false };
  return { done, total, pct: Math.min(100, Math.round((done / total) * 100)), known: true };
}

/** Relative time for rows; absolute is kept for the tooltip. */
export function relTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "—";
  const diff = Date.now() - then;
  if (diff < 45_000) return "刚刚";
  const min = Math.round(diff / 60_000);
  if (min < 60) return `${min} 分钟前`;
  const hour = Math.round(min / 60);
  if (hour < 24) return `${hour} 小时前`;
  const day = Math.round(hour / 24);
  if (day < 30) return `${day} 天前`;
  return `${Math.round(day / 30)} 个月前`;
}

/** 2026-11-27 15:04:12 —— 按浏览器本地时区格式化（后端给的是 UTC，带或不带时区都能吃）。 */
export function absTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso.replace("T", " ").slice(0, 19);
  const pad = (value: number) => String(value).padStart(2, "0");
  return (
    `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())} ` +
    `${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}`
  );
}

/** 毫秒 → 人话：18s / 2.0m / 3.4h / 3.4d。 */
export function spanText(ms: number | null | undefined): string {
  if (!ms || ms < 0) return "—";
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds.toFixed(seconds >= 10 ? 0 : 1)}s`;
  const minutes = seconds / 60;
  if (minutes < 60) return `${minutes.toFixed(1)}m`;
  const hours = minutes / 60;
  if (hours < 48) return `${hours.toFixed(1)}h`;
  return `${(hours / 24).toFixed(1)}d`;
}

/** 想法常常是整段 Markdown，标题只取第一行并去掉标记。 */
export function ideaTitle(idea: string | null | undefined): string {
  const first = (idea ?? "")
    .split("\n")
    .map((line) => line.trim())
    .find(Boolean) ?? "";
  const cleaned = first
    .replace(/^#{1,6}\s*/, "")
    .replace(/^[-*+]\s+/, "")
    .replace(/^>\s*/, "")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || "（无想法）";
}

export function tokens(value: number | null | undefined): string {
  if (!value) return "—";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value % 1_000_000 === 0 ? 0 : 1)}M`;
  if (value >= 1000) return `${Math.round(value / 1000)}k`;
  return String(value);
}
