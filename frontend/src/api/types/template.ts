/** 工作流模板域：模板节点与模板定义。 */

import type { ParamSpec } from "./run";

export interface TemplateNode {
  key: string;
  type: string;
  name?: string;
  phase?: string;
  deps?: string[];
  config?: Record<string, unknown>;
}

/** 模板定义：节点、参数表、自动化等级预设、判据文本。 */

/** 模板定义：节点、参数表、自动化等级预设、判据文本。 */
export interface TemplateDefinition {
  key: string;
  name: string;
  phases: Array<{ key: string; name: string }>;
  params: Record<string, Record<string, ParamSpec>>;
  automation_levels: Record<string, Record<string, string>>;
  rubrics: Record<string, string>;
  nodes: TemplateNode[];
}

/** 运行级配置：自动化级别与逐确认点覆盖、会议参数、参会名单。 */
