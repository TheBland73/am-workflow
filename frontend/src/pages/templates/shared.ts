import { useEffect, type KeyboardEvent as ReactKeyboardEvent } from "react";

/** 模板页共享的小工具：作用域中文名、会议角色选项、整数兜底与 Esc 关闭。 */

export const SCOPE_LABEL: Record<string, string> = {
  agent: "L1 角色私有",
  session: "L0 本次会话",
  project: "L2 项目",
  global: "L3 平台",
};

export type Notice = { tone: "ok" | "bad"; text: string };

/** 组会类型：与后端 meta.meeting_roles 的取值一致。 */
export const MEETING_ROLE_OPTIONS = [
  { value: "discussion", label: "讨论" },
  { value: "review", label: "评审" },
];

export function scopeLabel(scope: string): string {
  return SCOPE_LABEL[scope] ?? scope ?? "未标注";
}

export function intOr(value: string, fallback: number): number {
  const parsed = Number(value.trim());
  return Number.isFinite(parsed) && value.trim() !== "" ? Math.trunc(parsed) : fallback;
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
