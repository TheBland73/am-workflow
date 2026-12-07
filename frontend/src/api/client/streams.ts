/** SSE 订阅：一个入口，主体是 run 或 plan（D5 ｜ ADR-0010）。
 *
 * 后端只有 `/streams/{subject}/{id}` 一个 SSE 路由；两侧信封同形、游标同语义
 * （`?since=` 或浏览器带回来的 `Last-Event-ID`），所以前端只留一套连接/收尾逻辑。
 * `subscribeRun` / `subscribePlan` 是同一实现的薄包装，方便调用点按主体取名。
 */

import type { PlanEvent, StreamEvent } from "../types";
import { BASE } from "./core";

export type StreamSubject = "run" | "plan";

/** run 侧基础事件清单（会议类事件不在其中，由订阅方经 extraTypes 追加）。 */
const RUN_TYPES = [
  "run_created", "run_finished", "run_error", "run_stopped", "run_recovered",
  "phase_entered", "node_started", "node_finished", "node_failed", "node_log",
  "node_token", "node_token_summary", "node_tool_call", "node_tool_result",
  "node_retried", "node_retry_scheduled", "nodes_reset",
  "artifact_written", "task_created", "task_updated", "gate_requested", "gate_decided",
  "memory_written",
];

const PLAN_TYPES = ["plan_token", "plan_generated", "plan_failed"];

const TERMINAL: Record<StreamSubject, readonly string[]> = {
  run: ["run_finished", "run_error", "run_stopped"],
  plan: ["plan_generated", "plan_failed"],
};

interface StreamOptions {
  since?: number;
  /** 追加要监听的事件名。 */
  extraTypes?: string[];
  /** 覆盖缺省清单（一般不用）。 */
  types?: string[];
}

export function subscribeStream<T extends { type: string }>(
  subject: StreamSubject,
  subjectId: string,
  onEvent: (event: T) => void,
  { since = 0, extraTypes = [], types }: StreamOptions = {},
): () => void {
  const source = new EventSource(`${BASE}/streams/${subject}/${subjectId}?since=${since}`);
  const handler = (raw: MessageEvent) => {
    try {
      const event = JSON.parse(raw.data) as T;
      onEvent(event);
      // 后端在终态事件后关闭连接。不在这里主动 close，EventSource 会每几秒
      // 重连一次、把整场历史反复重放一遍。
      if (TERMINAL[subject].includes(event.type)) {
        source.close();
      }
    } catch {
      // 忽略非法帧
    }
  };
  const names = types ?? (subject === "run" ? RUN_TYPES : PLAN_TYPES);
  [...names, ...extraTypes].forEach((type) =>
    source.addEventListener(type, handler as EventListener),
  );
  source.onerror = () => {
    // EventSource 自带重连；终态收尾由上面的 close 负责，这里不主动报错。
  };
  return () => source.close();
}

export function subscribeRun(
  runId: string,
  onEvent: (event: StreamEvent) => void,
  since = 0,
  /** 额外要监听的事件名（会议类事件不在基础清单里，由订阅方按需追加）。 */
  extraTypes: string[] = [],
): () => void {
  return subscribeStream<StreamEvent>("run", runId, onEvent, { since, extraTypes });
}

/** 订阅 plan 生成事件（plan_token / plan_generated / plan_failed）。 */
export function subscribePlan(
  planId: string,
  onEvent: (event: PlanEvent) => void,
  since = 0,
): () => void {
  return subscribeStream<PlanEvent>("plan", planId, onEvent, { since });
}
