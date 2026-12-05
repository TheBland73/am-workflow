/** 计划域：计划 CRUD / 生成 / 任务 / 节点 / 边 / 相位 / 快照 / 活动 */

import type {
  PlanActivity,
  PlanDetail,
  PlanEdge,
  PlanEdgeKind,
  PlanEdges,
  PlanListItem,
  PlanPhases,
  PlanPoint,
  PlanSnapshotDetail,
  PlanTask,
  PlanNode,
  PlanNodes,
  PlanTaskVersionDetail,
  ChangeLogs,
  PlanTaskVersions,
  NodeRoleView,
  RoleCatalog,
  Run,
} from "../types";
import { request } from "./core";

export const plansApi = {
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
      /** 节点的一句话说明（画布就地编辑写回） */
      description?: string | null;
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
  /* 变更日志：计划维度（编译/校验/提交）与运行维度（节点/门）是同一张表。 */
  changelogs: (params: { planId?: string; runId?: string; limit?: number }) => {
    const query = new URLSearchParams();
    if (params.planId) query.set("plan_id", params.planId);
    if (params.runId) query.set("run_id", params.runId);
    query.set("limit", String(params.limit ?? 100));
    return request<ChangeLogs>(`/changelogs?${query.toString()}`);
  },

  /* ---------- 编排连线 / 自动编排 ---------- */
  planEdges: (planId: string) => request<PlanEdges>(`/plans/${planId}/edges`),
  addPlanEdge: (
    planId: string,
    body: { from_node: string; to_node: string; kind?: PlanEdgeKind; label?: string; condition?: string },
  ) => request<PlanEdge>(`/plans/${planId}/edges`, { method: "POST", body: JSON.stringify(body) }),
  removePlanEdge: (planId: string, from: string, to: string, kind?: string) =>
    request<{ removed: number }>(
      `/plans/${planId}/edges?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}${
        kind ? `&kind=${encodeURIComponent(kind)}` : ""
      }`,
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
};
