/* Node visual families.
 *
 * A node carries two identities at once:
 *   - family: what kind of thing it is (exec / judge / control / human ...) → card colour, glyph, tag
 *   - tone:   where it stands right now (idle / run / ok ...)              → status dot + rail
 *
 * Everything family-related is resolved here so the canvas only applies the result and the
 * plan page legend can read the same table. Colours stay calm: pale fill + one accent stroke.
 */
import type { IconName } from "../icons";

/** Family keys mirror the backend role families, plus `fallback` for unknown type keys. */
export type NodeFamily =
  | "entrance"
  | "exec"
  | "judge"
  | "control"
  | "human"
  | "state"
  | "gov"
  | "plan"
  | "fallback";

export interface FamilyStyle {
  /** Stroke, glyph chip and tag colour. */
  accent: string;
  /** Card fill (pale tint of the accent). */
  fill: string;
  /** Title colour. */
  ink: string;
  icon: IconName;
  /** Tiny uppercase type tag, e.g. `VERIFYNODE`. */
  tag: string;
}

/** Legend / ordering helper: the reference card order, fallback last. */
export const FAMILY_ORDER: NodeFamily[] = [
  "entrance",
  "exec",
  "judge",
  "control",
  "human",
  "state",
  "gov",
  "plan",
  "fallback",
];

export const FAMILY_STYLE: Record<NodeFamily, FamilyStyle> = {
  entrance: { accent: "#5b57d1", fill: "#ececfb", ink: "#3f3b9e", icon: "right", tag: "ENTRY" },
  exec: { accent: "#6a5ae0", fill: "#efeefb", ink: "#4a3cb8", icon: "bolt", tag: "EXECNODE" },
  judge: { accent: "#c8961e", fill: "#fdf5df", ink: "#7d5c07", icon: "checkCircle", tag: "VERIFYNODE" },
  control: { accent: "#0f9b8e", fill: "#e6f6f4", ink: "#0a675f", icon: "branch", tag: "PASSNODE" },
  human: { accent: "#d1477a", fill: "#fdeaf1", ink: "#8e2a51", icon: "agents", tag: "APPROVAL" },
  state: { accent: "#5c6b8a", fill: "#eef1f7", ink: "#3c4762", icon: "layers", tag: "STATE" },
  gov: { accent: "#8a5cf6", fill: "#f2ecfe", ink: "#5a34b5", icon: "gear", tag: "GOVERN" },
  plan: { accent: "#2f6fe4", fill: "#e8f0fe", ink: "#1c4a9e", icon: "plans", tag: "PLANNODE" },
  fallback: { accent: "#6b7280", fill: "#f1f2f4", ink: "#424b57", icon: "circle", tag: "NODE" },
};

/** Type keys that break the prefix rule (a verify node that only runs a command is exec). */
const EXACT_FAMILY: Record<string, NodeFamily> = {
  "agent.task": "exec",
  "agent.review": "judge",
  "agent.pm": "plan",
  "agent.design": "plan",
  "verify.command": "exec",
};

/** Type keys with a more specific tag than the family default. */
const EXACT_TAG: Record<string, string> = {
  "agent.task": "EXECNODE",
  "agent.review": "VERIFYNODE",
  "verify.command": "VERIFY",
  "entry.start": "START",
  "entry.end": "END",
  "entry.intake": "ENTRY",
  "human.approval": "APPROVAL",
};

/** First type-key segment → family. Also used for bare role keys (dev / review / qa ...). */
const SEGMENT_FAMILY: Record<string, NodeFamily> = {
  entrance: "entrance",
  entry: "entrance",
  intake: "entrance",
  start: "entrance",
  end: "entrance",
  exec: "exec",
  run: "exec",
  agent: "exec",
  task: "exec",
  dev: "exec",
  worker: "exec",
  code: "exec",
  ops: "exec",
  judge: "judge",
  review: "judge",
  verify: "judge",
  test: "judge",
  qa: "judge",
  audit: "judge",
  check: "judge",
  grade: "judge",
  control: "control",
  gate: "control",
  route: "control",
  router: "control",
  parallel: "control",
  fanout: "control",
  join: "control",
  merge: "control",
  pass: "control",
  switch: "control",
  human: "human",
  approval: "human",
  approve: "human",
  decide: "human",
  signoff: "human",
  state: "state",
  store: "state",
  memory: "state",
  artifact: "state",
  wait: "state",
  checkpoint: "state",
  gov: "gov",
  govern: "gov",
  governance: "gov",
  policy: "gov",
  guard: "gov",
  compliance: "gov",
  plan: "plan",
  planning: "plan",
  design: "plan",
  pm: "plan",
  product: "plan",
  section: "plan",
  spec: "plan",
};

function head(tag: string): string {
  return tag.split(/[.:/_-]/)[0] ?? "";
}

function familyFromKey(key: string | null | undefined): NodeFamily | null {
  const raw = (key ?? "").trim().toLowerCase();
  if (!raw) return null;
  const exact = EXACT_FAMILY[raw];
  if (exact) return exact;
  const segment = SEGMENT_FAMILY[head(raw)];
  return segment ?? null;
}

/** Resolve a node to its visual family; type key wins, role key is the fallback hint. */
export function nodeFamily(typeKey?: string | null, roleKey?: string | null): NodeFamily {
  return familyFromKey(typeKey) ?? familyFromKey(roleKey) ?? "fallback";
}

function tagOf(family: NodeFamily, typeKey?: string | null): string {
  const raw = (typeKey ?? "").trim().toLowerCase();
  if (raw && EXACT_TAG[raw]) return EXACT_TAG[raw];
  if (family !== "fallback") return FAMILY_STYLE[family].tag;
  /* Unknown type keys still get a readable tag from their own namespace: `gate.x` → GATE. */
  const segment = head(raw);
  return segment ? segment.toUpperCase() : "NODE";
}

/* 节点默认名是中文类型名（开始 / 开发 / 校验 / 复核 / 验收门 / 结束，见
 * backend/app/engine/plan_graph.py），而卡片顶部的类型标签已经是英文（VERIFYNODE…）。
 * 一张卡上英中混排不好看，所以卡面把「默认名」换成对应英文短标题；用户自己改过的名字
 * 字典里查不到，原样显示 —— 改名不会被这张表吃掉。中文原名留在悬停提示里。 */
const DEFAULT_NAME_EN: Record<string, string> = {
  开始: "Start",
  结束: "End",
  开发: "Develop",
  校验: "Verify",
  复核: "Review",
  验收门: "Approval",
  设计: "Design",
  测试: "Test",
  汇总: "Merge",
};

/** Card title: default type names turn English, everything the user named stays put. */
export function displayName(name?: string | null): string {
  const raw = (name ?? "").trim();
  if (!raw) return "";
  const exact = DEFAULT_NAME_EN[raw];
  if (exact) return exact;
  for (const [cn, en] of Object.entries(DEFAULT_NAME_EN)) {
    /* 分组节点带后缀（`校验· QA Gate` / `开发（前端）`）：只换前缀，后缀原样留着 */
    const rest = raw.slice(cn.length);
    if (raw.startsWith(cn) && /^[·\s(（]/.test(rest)) return en + rest;
  }
  return raw;
}

/** `#rrggbb` + alpha → an rgba() string the card can drop straight into a CSS variable. */
function rgba(hex: string, alpha: number): string {
  const value = hex.replace("#", "");
  if (value.length !== 6) return hex;
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export interface NodeVisual extends FamilyStyle {
  family: NodeFamily;
  /** Glyph chip backing: the accent at 12%. */
  chip: string;
  /** Hover / drop-target ring: the accent at 30%. */
  ring: string;
}

export function nodeVisual(typeKey?: string | null, roleKey?: string | null): NodeVisual {
  const family = nodeFamily(typeKey, roleKey);
  const style = FAMILY_STYLE[family];
  return {
    ...style,
    family,
    tag: tagOf(family, typeKey),
    chip: rgba(style.accent, 0.12),
    ring: rgba(style.accent, 0.3),
  };
}
