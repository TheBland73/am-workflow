/** 会议式流程的中文名：阶段、确认点类型、议点状态、结论、判定者。
 *
 * 这些是纯映射，不依赖任何组件，页面和面板共用。判定者的取值口径以
 * 后端 `automation.checkpoints` 的校验规则为准（`CHECKPOINT_DECIDERS`）。
 */

export const MEETING_PHASE_LABEL: Record<string, string> = {
  // 三种协议共用
  prepare: "会前准备", intake: "接收上游", report: "写出报告",
  // 讨论
  clarify: "澄清", roster: "参会名单", positions: "立场", agenda: "议题",
  stances: "表态", exchange: "交锋", summary: "交锋摘要", restance: "重新表态",
  consensus: "轮次共识", reopen: "复议", draft: "成稿", check: "成稿复核",
  // 评审
  points: "评审要点", review: "逐条评审", merge: "汇总意见", respond: "作者回应",
  discuss: "会议讨论", verdict: "定夺", revise: "修订", verify: "验证修订",
  // 确认
  expect: "先写预期", fidelity: "忠实性核对", quality: "质量评审",
};

export const CHECKPOINT_LABEL: Record<string, string> = {
  clarify: "澄清",
  roster: "参会名单",
  consensus: "轮次共识",
  escalation: "轮次用尽",
  // 运行级配置里的工件确认点
  proposal: "方案确认",
  review: "评审裁决",
  requirement: "需求确认",
};

export const POINT_STATUS_LABEL: Record<string, string> = {
  open: "未了结",
  reopened: "复议中",
  agreed: "已一致",
  ruled: "已裁决",
  deferred: "待定",
  superseded: "已被取代",
};

export const VERDICT_LABEL: Record<string, string> = {
  accept: "接受",
  conditional: "有条件接受",
  return: "退回",
  pass: "通过",
  fail: "不通过",
};

export function phaseLabel(phase: string | null | undefined): string {
  if (!phase) return "—";
  return MEETING_PHASE_LABEL[phase] ?? phase;
}

export function checkpointLabel(kind: string | null | undefined): string {
  if (!kind) return "确认点";
  return CHECKPOINT_LABEL[kind] ?? kind;
}

export function statusLabel(status: string | null | undefined): string {
  if (!status) return "—";
  return POINT_STATUS_LABEL[status] ?? status;
}

export function verdictLabel(verdict: string | null | undefined): string {
  if (!verdict) return "—";
  return VERDICT_LABEL[verdict] ?? verdict;
}

/** 判定者：人工、模型名、程序、人工委托。 */
export function decidedByLabel(value: string | null | undefined): string {
  if (!value) return "—";
  if (value.startsWith("model:")) return value.slice("model:".length) || "模型";
  if (value === "human" || value === "user") return "人工";
  if (value === "user-delegated") return "人工委托";
  if (value === "program" || value === "proxy") return "程序";
  return value;
}

/** 裁决模型与全部参会者同一家族：决定照常生效，但要提示用户复核（详设 §5.3「异构默认」）。 */
export const SAME_FAMILY_HINT = "裁决模型与参会者同一家族，请复核";

/** 决定（门的 decision_json 或 checkpoint_decided 事件里的 decision）是否带同家族标注。 */
export function isSameFamilyDecision(decision: unknown): boolean {
  if (!decision || typeof decision !== "object") return false;
  const flagged = (value: unknown) =>
    !!value && typeof value === "object" &&
    (value as { heterogeneity?: unknown }).heterogeneity === "same_family";
  // 门上的决定把内容放在 data 下；事件里的 decision 是平铺的
  return flagged((decision as { data?: unknown }).data) || flagged(decision);
}

/** 确认点的判定者（运行级配置里的 automation.checkpoints）。 */
export const DECIDER_LABEL: Record<string, string> = {
  human: "人工",
  program: "程序",
  program_fallback: "程序（兜底让步）",
  proxy: "需求方代理",
  auto: "自动",
  model: "模型",
};

/** 每个确认点允许的判定者，与后端参数校验的规则一致。 */
export const CHECKPOINT_DECIDERS: Record<string, string[]> = {
  clarify: ["human", "proxy"],
  roster: ["human", "auto"],
  consensus: ["human", "program", "program_fallback"],
  proposal: ["human", "auto"],
  review: ["human", "model"],
  requirement: ["human", "model"],
};

export function deciderLabel(value: string | null | undefined): string {
  if (!value) return "—";
  return DECIDER_LABEL[value] ?? value;
}

/** 自动化级别：一句话说清「什么时候停下来等人」。 */
export const LEVEL_NAME: Record<string, string> = {
  L1: "全程人审",
  L2: "关键点人审（默认）",
  L3: "仅兜底",
};

export const LEVEL_TEXT: Record<string, string> = {
  L1: "每个确认点都停下来等人。",
  L2: "关键确认点等人，其余交给程序或模型。",
  L3: "只在失败或轮次用尽时找人。",
};

/** 参数分组的中文名，与模板 `params` 的第一层键一一对应。 */
export const PARAM_GROUP_LABEL: Record<string, string> = {
  discussion: "讨论", review: "评审", confirm: "需求确认", gates: "确认点", context: "上下文",
};

/** 「常用参数」里单列的项：改这几个就够，其余收在分组里。 */
export const COMMON_PARAMS: Array<[string, string]> = [
  ["discussion", "rounds_max"],
  ["discussion", "closure_rule"],
  ["discussion", "proxy_enabled"],
];
