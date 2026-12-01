/** 节点类型域：类型列表 / 调色板 / 详情 / 增删改 */

import type {
  NodeType,
  NodeTypeInput,
  NodeTypePalette,
} from "../types";
import { request } from "./core";

export const nodeTypesApi = {
  nodeTypes: (params?: { kind?: string; includeDisabled?: boolean }) => {
    const query = new URLSearchParams();
    if (params?.kind) query.set("kind", params.kind);
    if (params?.includeDisabled) query.set("include_disabled", "true");
    const suffix = query.toString() ? `?${query}` : "";
    return request<{ items: NodeType[] }>(`/node-types${suffix}`);
  },
  nodeTypePalette: () => request<NodeTypePalette>("/node-types/palette"),
  nodeTypeDetail: (typeKey: string) => request<NodeType>(`/node-types/${typeKey}`),
  createNodeType: (body: NodeTypeInput) =>
    request<NodeType>("/node-types", { method: "POST", body: JSON.stringify(body) }),
  updateNodeType: (typeKey: string, body: Partial<NodeTypeInput> & { enabled?: boolean }) =>
    request<NodeType>(`/node-types/${typeKey}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteNodeType: (typeKey: string) =>
    request<void>(`/node-types/${typeKey}`, { method: "DELETE" }),
};
