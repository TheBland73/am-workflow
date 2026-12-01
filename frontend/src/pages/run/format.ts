/** 运行页的取值文案与小工具：面板名、工件标签、节点语气、事件文字。 */
import type { Gate, Node, StreamEvent } from "../../api/types";

export type RunPane = "nodes" | "graph" | "events" | "review" | "artifacts" | "meetings" | "config" | "overview";

export const ARTIFACT_LABELS: Record<string, string> = {
  // discussion 现在由讨论会写（组会纪要），review 由多方评价写（评审与确认报告）
  idea: "想法", discussion: "组会纪要", proposal: "方案", review: "评审与确认报告",
  requirement: "需求", design: "设计", task: "任务", test: "测试", changelog: "交付日志",
};
export const ARTIFACT_KINDS = Object.keys(ARTIFACT_LABELS);
export const SEV_LABEL: Record<string, string> = { blocker: "阻塞", major: "重要", minor: "建议" };

export const NODE_LABEL: Record<string, string> = {
  pending: "等待", ready: "就绪", running: "运行中", done: "完成",
  failed: "失败", skipped: "跳过", waiting_human: "等待人工",
};

export function nodeTone(status: string): "idle" | "run" | "wait" | "ok" | "bad" | "stop" {
  if (status === "done") return "ok";
  if (status === "running") return "run";
  if (status === "waiting_human") return "wait";
  if (status === "failed") return "bad";
  if (status === "skipped") return "stop";
  return "idle";
}

/* 图谱按阶段（粗颗粒度）编排：uid 用前缀区分，避免和真实 node_key 撞名 */
export function plainText(text: string) {
  return text
    .replace(/```[a-z]*\n?([\s\S]*?)```/gi, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/^\s*[-*]\s+/gm, "· ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

export function durationText(start: string | null | undefined, end: string | null | undefined) {
  if (!start) return "—";
  const from = new Date(start).getTime();
  const to = end ? new Date(end).getTime() : Date.now();
  if (Number.isNaN(from) || Number.isNaN(to)) return "—";
  const sec = Math.max(0, Math.floor((to - from) / 1000));
  if (sec < 60) return `${sec} 秒`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分`;
  const hour = Math.floor(min / 60);
  if (hour < 24) return `${hour} 小时 ${min % 60} 分`;
  return `${Math.floor(hour / 24)} 天 ${hour % 24} 小时`;
}

export function eventText(event: StreamEvent) {
  const payload = event.payload ?? {};
  const key = String(payload.node_key ?? "");
  switch (event.type) {
    case "run_created": return "运行已创建";
    case "run_finished": return "运行完成";
    case "run_error": return `运行失败：${String(payload.message ?? "")}`;
    case "run_recovered": return "进程恢复，重新排队";
    case "phase_entered": return `进入阶段 ${String(payload.phase ?? "")}`;
    case "node_started": return `${key} 开始`;
    case "node_finished": return `${key} 完成`;
    case "node_failed": return `${key} 失败：${String(payload.message ?? "")}`;
    case "node_retried": return `${key} 已重试`;
    case "node_retry_scheduled": return `${key} 将在 ${String(payload.delay_s ?? "")}s 后重试（第 ${String(payload.next_attempt ?? "")} 次）`;
    case "nodes_reset": return `重置 ${Array.isArray(payload.nodes) ? payload.nodes.length : 0} 个节点`;
    case "gate_requested": return `等待审批：${key}`;
    case "gate_decided": return `审批 ${String(payload.action ?? "")}：${key}`;
    case "artifact_written": return `写入工件 ${String(payload.kind ?? "")} v${String(payload.version ?? "")}`;
    case "task_created": return `新增任务 ${String(payload.task_uid ?? "")}`;
    case "task_updated": return `更新任务 ${String(payload.task_uid ?? "")}`;
    case "node_tool_call": return `${key} 调用 ${String(payload.name ?? "")}`;
    case "node_tool_result": return `${key} 工具返回${payload.is_error ? "（错误）" : ""}`;
    case "memory_written": return `写入记忆 ${String(payload.subject ?? "")}`;
    default: return event.type;
  }
}

/** 门禁节点被打开时，沿依赖链标出会被暂停的下游节点。 */
export function heldKeys(nodes: Node[], gate: Gate | null) {
  const result = new Set<string>();
  const gateNode = nodes.find((node) => node.id === gate?.node_id);
  if (!gateNode) return result;
  const queue = nodes.filter((node) => node.deps.includes(gateNode.node_key));
  while (queue.length) {
    const node = queue.shift()!;
    if (result.has(node.node_key)) continue;
    if (node.status === "done" || node.status === "skipped") continue;
    result.add(node.node_key);
    for (const candidate of nodes) {
      if (candidate.deps.includes(node.node_key) && !result.has(candidate.node_key)) {
        queue.push(candidate);
      }
    }
  }
  return result;
}


