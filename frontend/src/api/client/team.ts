/** 团队域：团队配置 / 分配 / 家族默认 / 候选 / 异构度 */

import type {
  TeamConfig,
  TeamDetail,
  TeamAssignment,
  TeamStrategy,
  TeamFamily,
  FamilyDefault,
  TeamSummary,
  HeterogeneityReport,
  ModelCandidate,
} from "../types";
import { request } from "./core";

export const teamApi = {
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

  /* ---------- 会议（run 内节点实例） ---------- */

};
