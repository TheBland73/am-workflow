/** 模型接入域：provider / model / preset / template / 运行配置 / 材料 */

import type {
  AgentTemplate,
  ModelEntry,
  Preset,
  Provider,
  RemoteModel,
  TestResult,
  MaterialIn,
  MaterialRecord,
  RunConfig,
  TemplateDefinition,
} from "../types";
import { request } from "./core";

export const providersApi = {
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

  /* ---------- 运行级配置与背景材料（会议参数从这里进去） ---------- */
  templateDefinition: (key: string) => request<TemplateDefinition>(`/templates/${key}`),
  runConfig: (runId: string) =>
    request<{ run_id: string; status: string; config: RunConfig; editable: boolean }>(
      `/runs/${runId}/config`,
    ),
  patchRunConfig: (runId: string, body: RunConfig) =>
    request<{ run_id: string; config: RunConfig }>(`/runs/${runId}/config`, {
      method: "PATCH", body: JSON.stringify(body),
    }),
  listMaterials: (runId: string) =>
    request<{ items: MaterialRecord[]; total_chars: number; max_chars: number }>(
      `/runs/${runId}/materials`,
    ),
  addMaterial: (runId: string, body: MaterialIn) =>
    request<MaterialRecord>(`/runs/${runId}/materials`, {
      method: "POST", body: JSON.stringify(body),
    }),
  readMaterial: (runId: string, name: string) =>
    request<{ name: string; content: string }>(
      `/runs/${runId}/materials/${encodeURIComponent(name)}`,
    ),

  templates: () => request<{ items: AgentTemplate[] }>("/agent-templates"),
  patchTemplate: (id: number, body: Record<string, unknown>) =>
    request<AgentTemplate>(`/agent-templates/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  createTemplate: (body: {
    role_key: string;
    name: string;
    system_prompt: string;
    tools_json?: string[];
    memory_scope?: string;
    max_steps?: number;
    default_model_id?: number | null;
    meta?: Record<string, unknown>;
  }) => request<AgentTemplate>("/agent-templates", { method: "POST", body: JSON.stringify(body) }),
  deleteTemplate: (id: number) => request<void>(`/agent-templates/${id}`, { method: "DELETE" }),

  /* ---------- 数据统计（ANALYTICS） ---------- */
  /** 六个接口共用同一个 `days` 参数，保证卡片、图表、列表的统计范围一致。 */
};
