/** 组会驾驶舱域：列表 / 创建 / 明细 / 回合 / 删除 / 计划 */

import type {
  GroupCreateIn,
  GroupDetail,
  GroupListItem,
  GroupTurn,
  SeatPreview,
} from "../types";
import { request } from "./core";

export const groupsApi = {
  listGroupMeetings: (params: {
    status?: string;
    q?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.q) query.set("q", params.q);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const tail = query.toString();
    return request<{ items: GroupListItem[]; total: number }>(
      `/group-meetings${tail ? `?${tail}` : ""}`,
    );
  },
  /** 发起组会：idea + 组员 + 参数交给后端组装 run 的 config。 */
  createGroupMeeting: (body: GroupCreateIn) =>
    request<{ run_id: string; stage: string; meeting_id: number | null }>("/group-meetings", {
      method: "POST", body: JSON.stringify(body),
    }),
  /** 席位预览：与建会同一份请求体，只算四席够不够，不落库、不建 run。 */
  previewSeatPlan: (body: GroupCreateIn) =>
    request<SeatPreview>("/group-meetings/seat-plan/preview", {
      method: "POST", body: JSON.stringify(body),
    }),
  /** 组会详情聚合：run + 六段流水线 + 会议 + 收敛度 + 门 + 工件。 */
  groupDetail: (runId: string) => request<GroupDetail>(`/group-meetings/${runId}`),
  groupTurns: (runId: string, sinceSeq = 0, limit = 200) =>
    request<{
      meeting_id: number | null;
      status: string;
      round: number;
      items: GroupTurn[];
    }>(`/group-meetings/${runId}/turns?since_seq=${sinceSeq}&limit=${limit}`),
  /** 删掉一场组会：会议、发言、议点、确认点、工件与磁盘目录一起走；计划只解绑不删。 */
  deleteGroupMeeting: (runId: string) =>
    request<{ deleted: boolean; run_id: string; removed: Record<string, number> }>(
      `/group-meetings/${runId}`,
      { method: "DELETE" },
    ),

  /* ---------- 存储目录与组会记录 ---------- */

  /** 存储根目录：所有 run 的工件/记录/工作区都落在它下面。 */
  groupPlan: (runId: string) =>
    request<{ plan_id: string; created: boolean; task_count: number; compiled: boolean; nodes?: number; edges?: number; kinds?: Record<string, number>; error?: string }>(
      `/group-meetings/${runId}/plan`,
      { method: "POST" },
    ),
  /** 强制把组会记录重算写盘（平时发言/门决定后会自动写）。 */
};
