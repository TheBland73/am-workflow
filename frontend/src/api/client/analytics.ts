/** 分析域：概览 / 趋势 / 分布 / 用量 / 最近运行 / 失败榜 */

import type {
  AnalyticsDistribution,
  AnalyticsFailedRuns,
  AnalyticsOverview,
  AnalyticsRange,
  AnalyticsRecentRuns,
  AnalyticsTrends,
  AnalyticsUsage,
} from "../types";
import { request } from "./core";

export const analyticsApi = {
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
};
