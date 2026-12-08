/** SSE 订阅：运行与计划的事件流。 */

import type { PlanEvent, StreamEvent } from "../types";
import { BASE } from "./core";

export function subscribeRun(
  runId: string,
  onEvent: (event: StreamEvent) => void,
  since = 0,
  /** 额外要监听的事件名（会议类事件不在基础清单里，由订阅方按需追加）。 */
  extraTypes: string[] = [],
): () => void {
  const source = new EventSource(`${BASE}/runs/${runId}/events?since=${since}`);
  const types = [
    "run_created", "run_finished", "run_error", "run_stopped", "run_recovered",
    "phase_entered", "node_started", "node_finished", "node_failed", "node_log",
    "node_token", "node_tool_call", "node_tool_result", "node_retried", "node_retry_scheduled", "nodes_reset",
    "artifact_written", "task_created", "task_updated", "gate_requested", "gate_decided",
    "memory_written",
  ];
  const handler = (raw: MessageEvent) => {
    try {
      const event = JSON.parse(raw.data) as StreamEvent;
      onEvent(event);
      // The server closes a run stream after a terminal event. Without this,
      // EventSource reconnects to a closed stream forever and replays the whole
      // run history every few seconds.
      if (event.type === "run_finished" || event.type === "run_error" || event.type === "run_stopped") {
        source.close();
      }
    } catch {
      // 忽略非法帧
    }
  };
  types.forEach((type) => source.addEventListener(type, handler as EventListener));
  extraTypes.forEach((type) => source.addEventListener(type, handler as EventListener));
  source.onerror = () => {
    // EventSource 自带重连；后端关闭终态连接后浏览器会重试，这里不主动报错。
  };
  return () => source.close();
}

/** 订阅 plan 生成事件（plan_token / plan_generated / plan_failed）。 */
export function subscribePlan(
  planId: string,
  onEvent: (event: PlanEvent) => void,
): () => void {
  const source = new EventSource(`${BASE}/plans/${planId}/events`);
  const handler = (raw: MessageEvent) => {
    try {
      onEvent(JSON.parse(raw.data) as PlanEvent);
    } catch {
      // 忽略非法帧
    }
  };
  ["plan_token", "plan_generated", "plan_failed"].forEach((type) =>
    source.addEventListener(type, handler as EventListener),
  );
  return () => source.close();
}

