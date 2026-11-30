import type {
  AgentTemplate, ArtifactRecord, Gate, Meeting, MeetingDetail, MeetingDiff, MeetingEvent,
  MeetingGraph, MeetingListItem,
  MeetingMessage, MeetingMessageDetail, MeetingMetrics, MeetingParticipant, MeetingPreset,
  DecisionState, ModelEntry, PlanActivity,
  NodeActionResponse, NodeDetail, ResetNodeBody, RetryNodeBody, SkipNodeBody,
  AnalyticsDistribution, AnalyticsFailedRuns, AnalyticsOverview, AnalyticsRange,
  AnalyticsRecentRuns, AnalyticsTrends, AnalyticsUsage,
  NodeType, NodeTypeInput, NodeTypePalette,
  PlanDetail, PlanEdge, PlanEdgeKind, PlanEdges, PlanEvent, PlanListItem, PlanPhases,
  PlanPoint, PlanSnapshotDetail, PlanTask,
  PlanNode, PlanNodes, PlanTaskVersionDetail, PlanTaskVersions, Preset, Provider, RemoteModel,
  NodeRoleView, RoleCatalog,
  Run, RunMetrics, RunReview, Snapshot, StreamEvent, Task, TestResult,
  TeamConfig, TeamDetail, TeamAssignment, TeamStrategy, TeamFamily, FamilyDefault, TeamSummary,
  HeterogeneityReport, ModelCandidate,
} from "./types";

const BASE = import.meta.env.VITE_API_BASE || "/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  if (init.body) headers["Content-Type"] = "application/json";
  const resp = await fetch(`${BASE}${path}`, { ...init, headers });
  if (resp.status === 204) return undefined as T;
  const text = await resp.text();
  let data: unknown = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!resp.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    const nested = detail && typeof detail === "object"
      ? (detail as { message?: unknown; code?: unknown })
      : null;
    const message = typeof detail === "string"
      ? detail
      : typeof nested?.message === "string"
        ? nested.message
        : text || resp.statusText;
    throw new ApiError(resp.status, message);
  }
  return data as T;
}

export const api = {
  health: () => request<{ ok: boolean; app: string }>("/health"),

  listRuns: () => request<{ items: Run[] }>("/runs"),
  createRun: (idea: string, templateKey = "sdlc_v1", budgetTokens?: number) =>
    request<Snapshot>("/runs", {
      method: "POST",
      body: JSON.stringify({ idea, template_key: templateKey, budget_tokens: budgetTokens }),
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

  history: (runId: string, since = 0) =>
    request<{ items: StreamEvent[] }>(`/runs/${runId}/events/history?since=${since}`),

  decideGate: (
    gateId: number,
    action: "approve" | "reject",
    body: {
      feedback?: string; target_node?: string; decided_by?: string;
      artifact_kind?: string; artifact_body?: string;
    },
  ) => request<Record<string, unknown>>(`/gates/${gateId}/${action}`, {
    method: "POST", body: JSON.stringify(body),
  }),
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

  presets: () => request<{ presets: Preset[] }>("/presets"),
  providers: () => request<{ items: Provider[] }>("/providers"),
  createProvider: (body: Record<string, unknown>) =>
    request<Provider>("/providers", { method: "POST", body: JSON.stringify(body) }),
  patchProvider: (id: number, body: Record<string, unknown>) =>
    request<Provider>(`/providers/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteProvider: (id: number) =>
    request<void>(`/providers/${id}`, { method: "DELETE" }),
  testProvider: (id: number, modelId?: number) =>
    request<TestResult>(
      `/providers/${id}/test${modelId ? `?model_id=${modelId}` : ""}`,
      { method: "POST" },
    ),
  remoteModels: (providerId: number) =>
    request<{ items: RemoteModel[]; count: number }>(`/providers/${providerId}/models`),
  importModels: (providerId: number, models: string[]) =>
    request<{ created: Array<{ id: number; model_name: string }>; skipped: string[] }>(
      `/providers/${providerId}/models/import`,
      { method: "POST", body: JSON.stringify({ models }) },
    ),

  models: (providerId?: number) =>
    request<{ items: ModelEntry[] }>(`/models${providerId ? `?provider_id=${providerId}` : ""}`),
  createModel: (body: Record<string, unknown>) =>
    request<ModelEntry>("/models", { method: "POST", body: JSON.stringify(body) }),
  patchModel: (id: number, body: Record<string, unknown>) =>
    request<ModelEntry>(`/models/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteModel: (id: number) => request<void>(`/models/${id}`, { method: "DELETE" }),

  templates: () => request<{ items: AgentTemplate[] }>("/agent-templates"),
  patchTemplate: (id: number, body: Record<string, unknown>) =>
    request<AgentTemplate>(`/agent-templates/${id}`, { method: "PATCH", body: JSON.stringify(body) }),

  /* ---------- 数据统计（ANALYTICS） ---------- */
  /** 六个接口共用同一个 `days` 参数，保证卡片、图表、列表的统计范围一致。 */
  analyticsOverview: (range: AnalyticsRange) =>
    request<AnalyticsOverview>(`/analytics/overview?days=${range}`),
  analyticsTrends: (range: AnalyticsRange) =>
    request<AnalyticsTrends>(`/analytics/trends?days=${range}`),
  analyticsDistribution: (range: AnalyticsRange) =>
    request<AnalyticsDistribution>(`/analytics/status-distribution?days=${range}`),
  analyticsUsage: (range: AnalyticsRange) =>
    request<AnalyticsUsage>(`/analytics/usage?days=${range}`),
  analyticsRecentRuns: (range: AnalyticsRange, status?: string | null, limit = 10) =>
    request<AnalyticsRecentRuns>(
      `/analytics/recent-runs?days=${range}&limit=${limit}${status ? `&status=${status}` : ""}`,
    ),
  analyticsFailedRuns: (range: AnalyticsRange, limit = 10) =>
    request<AnalyticsFailedRuns>(`/analytics/failed-runs?days=${range}&limit=${limit}`),

  /* ---------- 编排工作台（ORCH-01） ---------- */
  plans: (status?: string) =>
    request<{ items: PlanListItem[] }>(`/plans${status ? `?status=${status}` : ""}`),
  createPlan: (body: {
    product_name: string; source_type: "text" | "upload" | "artifact";
    source_ref?: string; design_text?: string;
  }) => request<PlanDetail>("/plans", { method: "POST", body: JSON.stringify(body) }),
  getPlan: (planId: string) => request<PlanDetail>(`/plans/${planId}`),
  deletePlan: (planId: string) =>
    request<{
      id: string;
      deleted: { task_versions: number; tasks: number; nodes: number; snapshots: number };
      detached_runs: string[];
    }>(`/plans/${planId}`, { method: "DELETE" }),
  generatePlan: (planId: string) =>
    request<{ id: string; status: string }>(`/plans/${planId}/generate`, { method: "POST" }),
  cancelPlan: (planId: string) =>
    request<PlanDetail>(`/plans/${planId}/cancel`, { method: "POST" }),
  validatePlan: (planId: string) =>
    request<PlanDetail>(`/plans/${planId}/validate`, { method: "POST" }),
  patchPlanTask: (planId: string, uid: string, body: Record<string, unknown>) =>
    request<PlanTask>(`/plans/${planId}/tasks/${uid}`, {
      method: "PATCH", body: JSON.stringify(body),
    }),
  createPlanTask: (planId: string, body: Record<string, unknown>) =>
    request<PlanTask>(`/plans/${planId}/tasks`, { method: "POST", body: JSON.stringify(body) }),
  deletePlanTask: (planId: string, uid: string) =>
    request<{ removed_from: string[] }>(`/plans/${planId}/tasks/${uid}`, { method: "DELETE" }),
  savePlanLayout: (planId: string, positions: Record<string, PlanPoint>) =>
    request<{ plan_id: string; positions: Record<string, PlanPoint> }>(
      `/plans/${planId}/layout`,
      { method: "PATCH", body: JSON.stringify({ positions }) },
    ),
  addPlanDep: (planId: string, source: string, target: string) =>
    request<{ task: PlanTask; source: string; target: string }>(`/plans/${planId}/deps`, {
      method: "POST", body: JSON.stringify({ source, target }),
    }),
  removePlanDep: (planId: string, source: string, target: string) =>
    request<{ task: PlanTask; source: string; target: string }>(
      `/plans/${planId}/deps?source=${encodeURIComponent(source)}&target=${encodeURIComponent(target)}`,
      { method: "DELETE" },
    ),
  commitPlan: (
    planId: string,
    mode: "save" | "run",
    budgetTokens?: number | null,
    review = true,
    acceptGate = true,
  ) =>
    request<{ plan: PlanDetail["plan"]; run_id?: string | null; run?: Run | null }>(
      `/plans/${planId}/commit`,
      {
        method: "POST",
        body: JSON.stringify({
          mode,
          budget_tokens: budgetTokens ?? null,
          review,
          accept_gate: acceptGate,
        }),
      },
    ),
  archivePlan: (planId: string) =>
    request<PlanDetail>(`/plans/${planId}/archive`, { method: "POST" }),
  planSnapshots: (planId: string) =>
    request<{ items: Array<{ version: number; metrics: Record<string, number>; is_valid: boolean; validation: unknown; created_at: string | null }> }>(
      `/plans/${planId}/snapshots`,
    ),
  planSnapshot: (planId: string, version: number) =>
    request<PlanSnapshotDetail>(`/plans/${planId}/snapshots/${version}`),
  planNodes: (planId: string) => request<PlanNodes>(`/plans/${planId}/nodes`),
  createPlanNode: (planId: string, body: { name?: string; type_key?: string }) =>
    request<PlanNode>(`/plans/${planId}/nodes`, { method: "POST", body: JSON.stringify(body) }),
  patchPlanNode: (
    planId: string,
    nodeUid: string,
    body: {
      name?: string;
      type_key?: string;
      order_index?: number;
      x?: number | null;
      y?: number | null;
      /** 空字符串表示清空覆盖，回到类型默认 */
      role_key?: string | null;
    },
  ) =>
    request<PlanNode>(`/plans/${planId}/nodes/${nodeUid}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  roleCatalog: () => request<RoleCatalog>("/roles"),
  planNodeRole: (planId: string, nodeUid: string) =>
    request<NodeRoleView>(`/plans/${planId}/roles/${nodeUid}`),
  deletePlanNode: (planId: string, nodeUid: string) =>
    request<void>(`/plans/${planId}/nodes/${nodeUid}`, { method: "DELETE" }),
  taskVersions: (planId: string, taskUid: string) =>
    request<PlanTaskVersions>(`/plans/${planId}/tasks/${taskUid}/versions`),
  taskVersion: (planId: string, taskUid: string, version: number) =>
    request<PlanTaskVersionDetail>(`/plans/${planId}/tasks/${taskUid}/versions/${version}`),
  restorePlanSnapshot: (planId: string, version: number) =>
    request<PlanDetail>(`/plans/${planId}/restore/${version}`, { method: "POST" }),
  planPhases: (planId: string) => request<PlanPhases>(`/plans/${planId}/phases`),
  planActivity: (planId: string, limit = 50) =>
    request<PlanActivity>(`/plans/${planId}/activity?limit=${limit}`),

  /* ---------- 编排连线 / 自动编排 ---------- */
  planEdges: (planId: string) => request<PlanEdges>(`/plans/${planId}/edges`),
  addPlanEdge: (
    planId: string,
    body: { from_node: string; to_node: string; kind?: PlanEdgeKind; label?: string; condition?: string },
  ) => request<PlanEdge>(`/plans/${planId}/edges`, { method: "POST", body: JSON.stringify(body) }),
  removePlanEdge: (planId: string, from: string, to: string, kind: string) =>
    request<{ removed: number }>(
      `/plans/${planId}/edges?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}&kind=${encodeURIComponent(kind)}`,
      { method: "DELETE" },
    ),
  /** 从设计规格 + 任务生成初步节点编排与连线（非串行：扇出/汇聚/返工/驳回）。 */
  compilePlan: (planId: string, body: { force?: boolean; layout?: boolean } = {}) =>
    request<{ plan_id: string; nodes: number; edges: number; kinds: Record<string, number> }>(
      `/plans/${planId}/compile`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  /* ---------- Change Team Configuration（按计划隔离，面板打开即用） ---------- */
  /** 计划级入口：没有配置就地建一份，返回体与 GET /configs/{id} 同形。 */
  teamOfPlan: (planId: string) => request<TeamDetail>(`/team/plan/${planId}`),
  teamConfigs: (planId?: string) =>
    request<{ items: TeamConfig[] }>(`/team/configs${planId ? `?plan_id=${planId}` : ""}`),
  createTeam: (body: { name: string; description?: string; plan_id?: string | null; strategy?: TeamStrategy; is_default?: boolean }) =>
    request<TeamDetail>("/team/configs", { method: "POST", body: JSON.stringify(body) }),
  getTeam: (teamId: string) => request<TeamDetail>(`/team/configs/${teamId}`),
  patchTeam: (teamId: string, body: Partial<Pick<TeamConfig, "name" | "description" | "strategy" | "is_default" | "plan_id" | "default_model_id" | "default_fallback_model_id">>) =>
    request<TeamDetail>(`/team/configs/${teamId}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteTeam: (teamId: string) => request<void>(`/team/configs/${teamId}`, { method: "DELETE" }),
  teamCandidates: () => request<{ items: ModelCandidate[] }>("/team/candidates"),
  /** 角色族默认模型（judge/exec/plan）；传空对象表示清空继承。 */
  putTeamFamilyDefaults: (teamId: string, items: Partial<Record<TeamFamily, FamilyDefault>>) =>
    request<{ items: Partial<Record<TeamFamily, FamilyDefault>> }>(
      `/team/configs/${teamId}/family-defaults`,
      { method: "PUT", body: JSON.stringify({ items }) },
    ),
  /** 从另一份计划配置复制策略/默认/族默认 + 逐节点覆盖。 */
  copyTeamFrom: (teamId: string, sourceTeamId: string) =>
    request<TeamDetail & { copied: number; skipped: number }>(`/team/configs/${teamId}/copy-from`, {
      method: "POST",
      body: JSON.stringify({ source_team_id: sourceTeamId }),
    }),
  /** 计划列表用的小结：判定节点数、有效模型数、体检分。 */
  teamSummaries: (planIds: string[]) =>
    request<{ items: TeamSummary[] }>(`/team/summaries?plan_ids=${encodeURIComponent(planIds.join(","))}`),
  /** 角色实例化：按策略把 team 里的模型/资源铺到计划的每个节点上。 */
  instantiateTeam: (teamId: string, body: { plan_id: string; strategy?: TeamStrategy; overwrite?: boolean }) =>
    request<{ team_id: string; created: number; updated: number; kept: number; items: TeamAssignment[] }>(
      `/team/configs/${teamId}/instantiate`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  putTeamAssignments: (teamId: string, items: Array<Partial<TeamAssignment> & { node_uid: string }>) =>
    request<{ items: TeamAssignment[] }>(`/team/configs/${teamId}/assignments`, {
      method: "PUT",
      body: JSON.stringify({ items }),
    }),
  deleteTeamAssignment: (teamId: string, assignmentId: number) =>
    request<void>(`/team/configs/${teamId}/assignments/${assignmentId}`, { method: "DELETE" }),
  /** 异构模型防御体检：同族是否共用模型、供应商是否单一、判定节点是否缺模型。 */
  teamHeterogeneity: (teamId: string) =>
    request<HeterogeneityReport>(`/team/configs/${teamId}/heterogeneity`),
  /** 把团队配置写进 run 节点（config_json.team），执行时按节点绑定的模型跑。 */
  applyTeam: (teamId: string, body: { plan_id?: string; run_id?: string }) =>
    request<{ team_id: string; applied: number; target: string }>(
      `/team/configs/${teamId}/apply`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  /* ---------- 组会 ---------- */
  meetingPresets: () =>
    request<{ items: MeetingPreset[] }>("/meeting-presets"),
  meetings: (limit = 50) =>
    request<{ items: MeetingListItem[] }>(`/meetings?limit=${limit}`),
  createMeeting: (body: {
    idea: string; title?: string; preset?: string;
    participants: Array<{ role_key: string; display_name?: string; model_id?: number | null; persona?: string; is_host?: boolean }>;
    max_turns?: number; budget_tokens?: number; host_every?: number; mode?: string;
  }) => request<MeetingDetail>("/meetings", { method: "POST", body: JSON.stringify(body) }),
  getMeeting: (id: string) => request<MeetingDetail>(`/meetings/${id}`),
  getMeetingMessage: (id: string, messageId: number) =>
    request<MeetingMessageDetail>(`/meetings/${id}/messages/${messageId}`),
  meetingHistory: (id: string, since = 0) =>
    request<{ items: MeetingEvent[] }>(`/meetings/${id}/events/history?since=${since}`),
  meetingStart: (id: string) =>
    request<Meeting>(`/meetings/${id}/start`, { method: "POST" }),
  meetingResume: (id: string) =>
    request<Meeting>(`/meetings/${id}/resume`, { method: "POST" }),
  meetingStep: (id: string) =>
    request<Meeting>(`/meetings/${id}/step`, { method: "POST" }),
  meetingPause: (id: string) =>
    request<Meeting>(`/meetings/${id}/pause`, { method: "POST" }),
  meetingFinish: (id: string) =>
    request<{ meeting: Meeting; markdown: string }>(`/meetings/${id}/finish`, { method: "POST" }),
  meetingSay: (id: string, body: { content: string; mentions?: string[]; next_speaker?: string | null; name?: string }) =>
    request<MeetingMessage>(`/meetings/${id}/messages`, {
      method: "POST", body: JSON.stringify(body),
    }),
  meetingRewrite: (id: string, messageId: number, body: { content?: string; note?: string }) =>
    request<{ rewrite: { role_key: string }; turn: Record<string, unknown> }>(
      `/meetings/${id}/messages/${messageId}/rewrite`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  meetingSpeaker: (id: string, roleKey: string) =>
    request<{ pending_speaker: string | null }>(`/meetings/${id}/speaker`, {
      method: "POST", body: JSON.stringify({ role_key: roleKey }),
    }),
  meetingDecision: (id: string, decisionId: string, action: string, note = "") =>
    request<{ decision: DecisionState; metrics: MeetingMetrics }>(
      `/meetings/${id}/decisions/${decisionId}`,
      { method: "POST", body: JSON.stringify({ action, note }) },
    ),
  meetingAddParticipant: (id: string, body: { role_key: string; display_name?: string; model_id?: number | null; persona?: string }) =>
    request<MeetingParticipant>(`/meetings/${id}/participants`, {
      method: "POST", body: JSON.stringify(body),
    }),
  meetingRemoveParticipant: (id: string, participantId: number) =>
    request<MeetingParticipant>(`/meetings/${id}/participants/${participantId}`, { method: "DELETE" }),
  meetingExport: (id: string, fmt: "md" | "json" = "md") =>
    request<{ format: string; filename: string; content: string }>(`/meetings/${id}/export?fmt=${fmt}`),
  meetingGraph: (id: string) => request<MeetingGraph>(`/meetings/${id}/graph`),
  meetingDiff: (id: string, from: number, to: number) =>
    request<MeetingDiff>(`/meetings/${id}/diff?from_seq=${from}&to_seq=${to}`),
  meetingHandoff: (id: string, body: { run_id?: string | null; create_run?: boolean; budget_tokens?: number | null; status?: string }) =>
    request<{ run_id: string | null; artifact: unknown; created: boolean }>(
      `/meetings/${id}/handoff`, { method: "POST", body: JSON.stringify(body) },
    ),

  nodeTypes: (params?: { kind?: string; includeDisabled?: boolean }) => {
    const query = new URLSearchParams();
    if (params?.kind) query.set("kind", params.kind);
    if (params?.includeDisabled) query.set("include_disabled", "true");
    const suffix = query.toString() ? `?${query}` : "";
    return request<{ items: NodeType[] }>(`/node-types${suffix}`);
  },
  nodeTypePalette: () => request<NodeTypePalette>("/node-types/palette"),
  nodeTypeDetail: (typeKey: string) => request<NodeType>(`/node-types/${typeKey}`),
  createNodeType: (body: NodeTypeInput) =>
    request<NodeType>("/node-types", { method: "POST", body: JSON.stringify(body) }),
  updateNodeType: (typeKey: string, body: Partial<NodeTypeInput> & { enabled?: boolean }) =>
    request<NodeType>(`/node-types/${typeKey}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteNodeType: (typeKey: string) =>
    request<void>(`/node-types/${typeKey}`, { method: "DELETE" }),
};

/** 订阅 run 的 SSE；返回取消订阅函数。事件类型逐个注册（后端用的是命名事件）。 */
export function subscribeRun(
  runId: string,
  onEvent: (event: StreamEvent) => void,
  since = 0,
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

/** 订阅组会事件：逐条发言、流式 token、指标更新、状态迁移都在这里。 */
export function subscribeMeeting(
  meetingId: string,
  onEvent: (event: MeetingEvent) => void,
  since = 0,
): () => void {
  const source = new EventSource(`${BASE}/meetings/${meetingId}/events?since=${since}`);
  const types = [
    "meeting_created", "meeting_running", "meeting_paused", "meeting_finished", "meeting_failed",
    "turn_started", "meeting_token", "message_finished", "message_repair", "message_rewritten",
    "metrics_updated", "stage_changed", "decision_decided", "participant_joined", "participant_left",
    "human_message", "speaker_queued", "handoff", "turn_failed",
  ];
  const handler = (raw: MessageEvent) => {
    try {
      onEvent(JSON.parse(raw.data) as MeetingEvent);
    } catch {
      // 忽略非法帧
    }
  };
  types.forEach((type) => source.addEventListener(type, handler as EventListener));
  return () => source.close();
}
