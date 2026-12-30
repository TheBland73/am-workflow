/** Fixed role catalog exposed by the local settings surface. */
export const ROLE_FILES = ["role.yaml", "prompt.md", "output.schema.json"] as const;
export type RoleFile = (typeof ROLE_FILES)[number];

export const ROLE_DEFINITIONS = [
  { code: "pm", name: "产品经理" },
  { code: "architect", name: "架构师" },
  { code: "planner", name: "计划者" },
  { code: "coder", name: "编码者" },
  { code: "tester", name: "测试" },
  { code: "reviewer", name: "审查者" },
  { code: "fixer", name: "修复者" },
  { code: "evaluator", name: "评估者" },
] as const;

export type RoleCode = (typeof ROLE_DEFINITIONS)[number]["code"];

export interface RoleFileContent {
  readonly name: RoleFile;
  readonly content: string;
}

export interface RoleEntry {
  readonly code: RoleCode;
  readonly name: string;
  readonly files: readonly RoleFileContent[];
}

export interface RolesCatalog {
  readonly roles: readonly RoleEntry[];
}
