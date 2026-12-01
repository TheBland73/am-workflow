/** 节点类型域：内置类型、执行原语、字段与调色板。 */

export type NodeTypeKind = "exec" | "wait" | "fanout" | "subflow" | "control" | "group";

export interface NodeTypePort {
  key: string;
  label: string;
  type?: string;
  required?: boolean;
}

export interface NodeTypeField {
  key: string;
  label: string;
  type?: string;
  default?: unknown;
  required?: boolean;
  help?: string;
  options?: string[];
}

export interface NodeType {
  id: number;
  type_key: string;
  name: string;
  kind: NodeTypeKind;
  executor_key: string;
  description: string;
  inputs: NodeTypePort[];
  outputs: NodeTypePort[];
  config: NodeTypeField[];
  ui: Record<string, unknown>;
  source: "builtin" | "user" | string;
  enabled: boolean;
  version: number;
  edited: boolean;
  created_at: string | null;
}

export interface NodeTypeExecutor {
  key: string;
  label: string;
  desc: string;
}

export interface NodeTypeKindInfo {
  key: NodeTypeKind;
  label: string;
}

/** 调色板条目：只带渲染节点面板需要的最小字段。 */

/** 调色板条目：只带渲染节点面板需要的最小字段。 */
export interface NodeTypePaletteItem {
  type_key: string;
  name: string;
  kind: NodeTypeKind;
  description: string;
  source: string;
  icon?: string | null;
  color?: string | null;
}

export interface NodeTypePaletteGroup {
  group: string;
  items: NodeTypePaletteItem[];
}

export interface NodeTypePalette {
  groups: NodeTypePaletteGroup[];
  executors: NodeTypeExecutor[];
  kinds: NodeTypeKindInfo[];
}

export interface NodeTypeInput {
  type_key?: string;
  name: string;
  kind: NodeTypeKind;
  executor_key: string;
  description?: string;
  inputs?: NodeTypePort[];
  outputs?: NodeTypePort[];
  config?: NodeTypeField[];
  ui?: Record<string, unknown>;
}

/* ---------- Change Team Configuration ---------- */

/** 团队策略：同构（同一模型）/ 异构（同族不同模型）/ 跨供应商（按供应商轮转）。 */
