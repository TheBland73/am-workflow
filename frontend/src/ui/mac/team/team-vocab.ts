import type { HeterogeneityFinding, TeamFamily, TeamStrategy } from "../../../api/types";

/** 团队面板的词表：策略、家族、严重度与 findings 的中文化。 */

export const STRATEGY_ITEMS: { value: TeamStrategy; label: string }[] = [
  { value: "homogeneous", label: "同构" },
  { value: "heterogeneous", label: "异构" },
  { value: "vendor-diverse", label: "跨供应商" },
];

export const STRATEGY_HELP: Record<TeamStrategy, string> = {
  homogeneous: "所有角色共用一个模型，最省事也最容易被同一个盲点骗过。",
  heterogeneous: "同一家族内的角色尽量落在不同模型上，判定更容易互相纠错。",
  "vendor-diverse": "跨供应商轮换，连供应商级故障也不会一起倒。",
};

export const FAMILY_LABEL: Record<string, string> = {
  entrance: "入口",
  plan: "规划",
  exec: "执行",
  control: "控制",
  judge: "判定",
  state: "状态",
  human: "人工",
  govern: "治理",
};

export const FAMILY_DEFAULTS: { key: TeamFamily; label: string; hint: string }[] = [
  { key: "judge", label: "判定族", hint: "评审、门禁、复核类节点" },
  { key: "exec", label: "执行族", hint: "开发、集成、交付类节点" },
  { key: "plan", label: "规划族", hint: "方案、需求、设计、拆解类节点" },
];

export const SEVERITY_TONE: Record<HeterogeneityFinding["severity"], "bad" | "wait" | "run"> = {
  error: "bad",
  warn: "wait",
  info: "run",
};

export const SEVERITY_LABEL: Record<HeterogeneityFinding["severity"], string> = {
  error: "错误",
  warn: "警告",
  info: "提示",
};

/* 后端 findings 的 message 是英文，code 才是稳定契约：按下发的 code 出中文。 */
const FINDING_TEXT: Record<string, (finding: HeterogeneityFinding) => string> = {
  "HET-NO-JUDGE": () => "还没有判定节点，异构防御没有真正生效。",
  "HET-THIN-JUDGE": () => "只有一个判定节点，交叉复核至少要两个独立托管的判定者。",
  "HET-MISSING-MODEL": () => "有判定节点既没绑定模型也没继承到默认模型。",
  "HET-SHARED-MODEL": (finding) => {
    const at = /#(\d+)/.exec(finding.message);
    return at ? `多个判定节点共用模型 #${at[1]}，同一个盲点会被确认两次。` : "多个判定节点共用同一模型。";
  },
  "HET-SINGLE-VENDOR": () => "判定节点全部来自同一个供应商，一次故障会带偏所有裁定。",
  "HET-NO-FALLBACK": () => "有判定节点没有备选模型，供应商故障时没有退路。",
};

export function findingText(finding: HeterogeneityFinding): string {
  return FINDING_TEXT[finding.code]?.(finding) ?? finding.message;
}

export function shortModel(name: string | null, display: string | null): string {
  const text = display?.trim() || name?.trim() || "未绑模型";
  return text.length > 22 ? `${text.slice(0, 21)}…` : text;
}
