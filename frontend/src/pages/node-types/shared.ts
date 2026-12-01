import { useEffect } from "react";
import type { NodeType, NodeTypeInput, NodeTypeKind } from "../../api/types";

/** 节点类型页共用的小工具：提示条类型、来源标签、草稿构造与 Esc 关闭。 */

export type Notice = { tone: "ok" | "bad"; text: string };

export const SOURCE_LABEL: Record<string, string> = { builtin: "内置", user: "自建" };

/** palette 里的类别 label 带解释括号，列表里只留前半段。 */
export function shortKind(label: string): string {
  return label.split("（")[0];
}

export function emptyDraft(kind: string, executor: string): NodeTypeInput {
  return {
    type_key: "",
    name: "",
    kind: kind as NodeTypeKind,
    executor_key: executor,
    description: "",
    inputs: [{ key: "in", label: "输入", type: "any", required: false }],
    outputs: [{ key: "out", label: "输出", type: "any", required: false }],
    config: [],
    ui: { group: "执行" },
  };
}

export function draftOf(type: NodeType): NodeTypeInput {
  return {
    type_key: type.type_key,
    name: type.name,
    kind: type.kind,
    executor_key: type.executor_key,
    description: type.description,
    inputs: type.inputs.map((port) => ({ ...port })),
    outputs: type.outputs.map((port) => ({ ...port })),
    config: type.config.map((field) => ({ ...field })),
    ui: { ...type.ui },
  };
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

