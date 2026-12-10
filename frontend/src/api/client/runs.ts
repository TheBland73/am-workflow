/** 运行域：run / node / task / gate / artifact / review / 指标 */

import type {
  ArtifactRecord,
  Gate,
  GateActionBody,
  NodeActionResponse,
  NodeDetail,
  ResetNodeBody,
  RetryNodeBody,
  SkipNodeBody,
  Run,
  RunMetrics,
  RunReview,
  Snapshot,
  StreamEvent,
  Task,
  MaterialIn,
  RunConfig,
} from "../types";
import { request } from "./core";

export const runsApi = {
  health: () => request<{ ok: boolean; app: string }>("/health"),

  listRuns: () => request<{ items: Run[] }>("/runs"),
  createRun: (
    idea: string,
    templateKey = "sdlc_v1",
    budgetTokens?: number,
    config?: RunConfig,
    materials?: MaterialIn[],
  ) =>
    request<Snapshot>("/runs", {
      method: "POST",
      body: JSON.stringify({
        idea,
        template_key: templateKey,
        budget_tokens: budgetTokens,
        ...(config ? { config } : {}),
        ...(materials?.length ? { materials } : {}),
      }),
    }),
  getRun: (runId: string) => request<Snapshot>(`/runs/${runId}`),
  metrics: (runId: string) => request<RunMetrics>(`/runs/${runId}/metrics`),
  runReview: (runId: string) => request<RunReview>(`/runs/${runId}/review`),
  reworkReview: (runId: string, taskUids: string[], feedback?: string) =>
    request<Record<string, unknown>>(`/runs/${runId}/review/rework`, {
      method: "POST",
      body: JSON.stringify({ task_uids: taskUids, feedback: feedback ?? null }),
    }),
  stopRun: (runId: string) => request<{ id: string; status: string }>(`/runs/${runId}/stop`),

  /* 运行中改图前先暂停：暂停在节点边界生效，正在跑的那一批会跑完。 */
  pauseRun: (runId: string) =>
    request<{ id: string; status: string }>(`/runs/${runId}/pause`, { method: "POST" }),
  resumeRun: (runId: string) =>
    request<{ id: string; status: string }>(`/runs/${runId}/resume`, { method: "POST" }),

  history: (runId: string, since = 0) =>
    request<{ items: StreamEvent[] }>(`/runs/${runId}/events/history?since=${since}`),

  decideGate: (
    gateId: number,
    action: "approve" | "reject",
    body: {
      feedback?: string; target_node?: string; decided_by?: string;
      artifact_kind?: string; artifact_body?: string;
      /** 确认点的结构化决定（clarify=answers / consensus=option），落进 decision_json["data"]。 */
      data?: Record<string, unknown>;
    },
  ) => request<Record<string, unknown>>(`/gates/${gateId}/${action}`, {
    method: "POST", body: JSON.stringify(body),
  }),
  /** S13：12 个决策动作的统一入口；带 idempotency_key 时重复提交返回 replay。 */
  decideGateAction: (gateId: number, body: GateActionBody) =>
    request<Record<string, unknown>>(`/gates/${gateId}/decisions`, {
      method: "POST", body: JSON.stringify(body),
    }),
  reopenGate: (gateId: number) =>
    request<Record<string, unknown>>(`/gates/${gateId}/reopen`, { method: "POST" }),
  nudgeRun: (runId: string) =>
    request<{ id: string; nudged: boolean }>(`/runs/${runId}/nudge`, { method: "POST" }),
  setGateMode: (runId: string, mode: "auto" | "model" | "human") =>
    request<{ id: string; gate_mode: string }>(`/runs/${runId}/gate-mode`, {
      method: "POST", body: JSON.stringify({ mode }),
    }),
  runEvidence: (runId: string) =>
    request<Record<string, unknown>>(`/runs/${runId}/evidence`),
  gates: (runId: string) => request<{ items: Gate[] }>(`/gates?run_id=${runId}`),

  artifacts: (runId: string) =>
    request<{ items: ArtifactRecord[] }>(`/runs/${runId}/artifacts`),
  getArtifact: (runId: string, kind: string) =>
    request<{ kind: string; meta: Record<string, unknown>; body: string }>(
      `/runs/${runId}/artifacts/${kind}`,
    ),
  patchArtifact: (runId: string, kind: string, body: string, status = "reviewed") =>
    request<ArtifactRecord>(`/runs/${runId}/artifacts/${kind}`, {
      method: "PATCH", body: JSON.stringify({ body, status }),
    }),

  tasks: (runId: string) => request<{ items: Task[] }>(`/runs/${runId}/tasks`),
  createTask: (runId: string, body: Partial<Task> & { task_uid: string; title: string }) =>
    request<Task>(`/runs/${runId}/tasks`, { method: "POST", body: JSON.stringify(body) }),
  patchTask: (runId: string, uid: string, body: Partial<Task>) =>
    request<Task>(`/runs/${runId}/tasks/${uid}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteTask: (runId: string, uid: string) =>
    request<void>(`/runs/${runId}/tasks/${uid}`, { method: "DELETE" }),

  getNode: (nodeId: number, params?: { messages?: number; events?: number }) => {
    const query = new URLSearchParams();
    if (params?.messages != null) query.set("messages", String(params.messages));
    if (params?.events != null) query.set("events", String(params.events));
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return request<NodeDetail>(`/nodes/${nodeId}${suffix}`);
  },
  retryNode: (nodeId: number, body: RetryNodeBody = {}) =>
    request<NodeActionResponse>(`/nodes/${nodeId}/retry`, {
      method: "POST", body: JSON.stringify(body),
    }),
  resetNode: (nodeId: number, body: ResetNodeBody = {}) =>
    request<NodeActionResponse>(`/nodes/${nodeId}/reset`, {
      method: "POST", body: JSON.stringify(body),
    }),
  skipNode: (nodeId: number, body: SkipNodeBody = {}) =>
    request<NodeActionResponse>(`/nodes/${nodeId}/skip`, {
      method: "POST", body: JSON.stringify(body),
    }),
  injectFeedback: (nodeId: number, feedback: string) =>
    request<NodeActionResponse>(`/nodes/${nodeId}/feedback`, {
      method: "POST", body: JSON.stringify({ feedback }),
    }),

};
