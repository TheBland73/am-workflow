/** 会议域：组会列表 / 明细 / 回合 / 纪要 / 干预 / 议题与决策点 */

import type {
  MeetingDetail,
  MeetingListResult,
  MeetingSummary,
  MeetingTurn,
  Participant,
  ParticipantIn,
} from "../types";
import { request } from "./core";

export const meetingsApi = {
  listMeetings: (runId: string) =>
    request<{ items: MeetingSummary[] }>(`/runs/${runId}/meetings`),
  /** 跨运行会议总览：不先知道 run 也能找到会议。 */
  listAllMeetings: (params: {
    status?: string;
    protocol?: string;
    runId?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const q = new URLSearchParams();
    if (params.status) q.set("status", params.status);
    if (params.protocol) q.set("protocol", params.protocol);
    if (params.runId) q.set("run_id", params.runId);
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const tail = q.toString();
    return request<MeetingListResult>(`/meetings${tail ? `?${tail}` : ""}`);
  },
  meetingDetail: (runId: string, meetingId: number) =>
    request<MeetingDetail>(`/runs/${runId}/meetings/${meetingId}`),
  meetingTurns: (runId: string, meetingId: number, sinceSeq = 0, limit = 200) =>
    request<{ items: MeetingTurn[]; last_seq: number }>(
      `/runs/${runId}/meetings/${meetingId}/turns?since_seq=${sinceSeq}&limit=${limit}`,
    ),
  meetingMinutes: (runId: string, meetingId: number) =>
    request<{ kind: string; version: number; body: string }>(
      `/runs/${runId}/meetings/${meetingId}/minutes`,
    ),
  /** 人手插话：下一轮会以 user 身份进入上下文；开会中才生效。 */
  intervene: (runId: string, meetingId: number, content: string) =>
    request<{ id: number; status: string }>(`/runs/${runId}/meetings/${meetingId}/intervene`, {
      method: "POST", body: JSON.stringify({ content }),
    }),
  replaceParticipants: (runId: string, meetingId: number, participants: ParticipantIn[]) =>
    request<{ meeting_id: number; participants: Participant[] }>(
      `/runs/${runId}/meetings/${meetingId}/participants`,
      { method: "PUT", body: JSON.stringify({ participants }) },
    ),
  patchIssue: (runId: string, meetingId: number, issueId: string, accepted: boolean) =>
    request<Record<string, unknown>>(
      `/runs/${runId}/meetings/${meetingId}/issues/${encodeURIComponent(issueId)}`,
      { method: "PATCH", body: JSON.stringify({ accepted }) },
    ),
  patchDecisionPoint: (
    runId: string,
    meetingId: number,
    pointId: number,
    body: { status?: string; conclusion?: string },
  ) =>
    request<Record<string, unknown>>(
      `/runs/${runId}/meetings/${meetingId}/decision-points/${pointId}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),

  /* ---------- 组会（一次组会 = 一次 run，template_key = "group_meeting"） ---------- */

  /** 组会列表：run 粒度，带四段进度、组员数、发言数与议题进度。 */
};
