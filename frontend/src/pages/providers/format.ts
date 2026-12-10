import { useEffect } from "react";
import type { ModelEntry } from "../../api/types";

/* ── 常量与局部类型 ────────────────────────────────────────────── */

export type StatusFilter = "all" | "on" | "off";
export type Notice = { tone: "ok" | "bad"; text: string };

export const PROTOCOLS = [
  { value: "openai_chat", label: "openai_chat（OpenAI 兼容）" },
  { value: "anthropic_messages", label: "anthropic_messages" },
  { value: "gemini_generate", label: "gemini_generate" },
  { value: "custom", label: "custom" },
];

export const FILTERS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "on", label: "启用" },
  { value: "off", label: "停用" },
];

export const NEW_PROVIDER = {
  name: "",
  protocol: "openai_chat",
  base_url: "",
  api_key: "",
  timeout_s: "60",
  max_concurrency: "2",
  enabled: true,
};

export const NEW_MODEL = {
  model_name: "",
  kind: "http" as "http" | "cli",
  display_name: "",
  context_window: "32000",
  max_output_tokens: "4096",
  price_in: "",
  price_out: "",
  cap_tools: true,
  cap_json: true,
  cap_vision: false,
  enabled: true,
};

export type ProviderFormValues = {
  name: string;
  protocol: string;
  base_url: string;
  api_key: string;
  timeout_s: string;
  max_concurrency: string;
  enabled: boolean;
  preset_key: string;
};

export type ModelFormValues = {
  model_name: string;
  kind: "http" | "cli";
  display_name: string;
  context_window: string;
  max_output_tokens: string;
  price_in: string;
  price_out: string;
  cap_tools: boolean;
  cap_json: boolean;
  cap_vision: boolean;
  enabled: boolean;
};

export function intOr(value: string, fallback: number): number {
  const parsed = Number(value.trim());
  return Number.isFinite(parsed) && value.trim() !== "" ? Math.trunc(parsed) : fallback;
}

export function priceOrNull(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

/** 模型能力标签：列表与检视器共用，顺序固定。 */
export function capsOf(model: ModelEntry): string[] {
  const caps: string[] = [];
  if (model.cap_tools) caps.push("工具");
  if (model.cap_json) caps.push("JSON");
  if (model.cap_vision) caps.push("视觉");
  return caps;
}

export function useEscape(onClose: () => void) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);
}
