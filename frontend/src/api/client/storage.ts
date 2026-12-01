/** 存储域：存储信息 / 设置 / 重置 / 打开目录 / 组会存储与记录 / 人工门委派 */

import type { RunStorage, StorageInfo } from "../storage";
import { request } from "./core";

export const storageApi = {
  getStorage: () => request<StorageInfo>("/storage"),
  /** 改根目录；migrate=true 时把现有 run 文件夹搬过去（同名跳过）。 */
  putStorage: (root: string, migrate = false) =>
    request<StorageInfo>("/storage", {
      method: "PUT", body: JSON.stringify({ root, migrate }),
    }),
  resetStorage: () => request<StorageInfo>("/storage/reset", { method: "POST" }),
  /** 在资源管理器里打开目录（只允许存储目录内部）。 */
  revealPath: (path?: string) =>
    request<{ opened: boolean; path: string }>("/storage/reveal", {
      method: "POST", body: JSON.stringify({ path: path ?? null }),
    }),
  /** 单条 run 的落盘情况：目录、工件文件、组会记录文件。 */
  groupStorage: (runId: string) => request<RunStorage>(`/group-meetings/${runId}/storage`),
  /** 把组会的任务图交接成一条编排计划（幂等，已有就复用并重新编译）。 */
  exportRecords: (runId: string) =>
    request<RunStorage & { changed: string[] }>(`/group-meetings/${runId}/records/export`, {
      method: "POST",
    }),
  readRecord: (runId: string, name: string) =>
    request<{ name: string; path: string; content: string }>(
      `/group-meetings/${runId}/records/${encodeURIComponent(name)}`,
    ),

  /* ---------- 人工确认点 ---------- */

  /** 把判定交给模型：delegate 后由 judge 给结论，人不必逐条点。 */
  delegateGate: (gateId: number) =>
    request<{ delegated: boolean; gate_id: number; to: string | null }>(
      `/gates/${gateId}/delegate`,
      { method: "POST" },
    ),
};
