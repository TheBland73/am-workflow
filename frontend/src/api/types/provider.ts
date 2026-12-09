/** 模型接入域：供应商、远端模型、连通性测试、模板与预设。 */

export interface Provider {
  id: number;
  name: string;
  protocol: string;
  base_url: string;
  api_key_masked: string;
  has_key: boolean;
  extra_headers: Record<string, string>;
  timeout_s: number;
  max_concurrency: number;
  enabled: boolean;
  models_count: number;
  models_created?: number;
}

export interface RemoteModel {
  id: string;
  owned_by: string;
  created: number;
}

export interface TestResult {
  ok: boolean;
  message: string;
  latency_ms?: number;
  reply?: string;
  models?: RemoteModel[];
}

export interface ModelEntry {
  id: number;
  provider_id: number;
  model_name: string;
  /** 接入位：http 走供应商协议；cli 起本地命令行进程（S18） */
  kind: "http" | "cli";
  display_name: string;
  context_window: number;
  max_output_tokens: number;
  cap_tools: boolean;
  cap_vision: boolean;
  cap_json: boolean;
  price_in: number | null;
  price_out: number | null;
  enabled: boolean;
}

export interface AgentTemplate {
  id: number;
  role_key: string;
  name: string;
  system_prompt: string;
  tools_json: string[];
  memory_scope: string;
  default_model_id: number | null;
  max_steps: number;
  /** 内置角色（由代码播种）不能删除；自定义角色的 builtin 为 false */
  builtin?: boolean;
  stop_condition?: string[];
  /** 会议元数据（后端 agent_templates.meta_json）：标了能参加哪种会议 */
  meta?: { meeting_roles?: string[]; [key: string]: unknown } | null;
}

export interface Preset {
  key: string;
  name: string;
  protocol: string;
  base_url: string;
  models: Array<{
    model_name: string;
    display_name: string;
    context_window: number;
    max_output_tokens: number;
    cap_tools?: boolean;
    cap_json?: boolean;
  }>;
}

/* ---------- 编排工作台（ORCH-01） ---------- */
