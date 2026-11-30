import type { NodeType } from "../../api/types";

/* 节点家族：中文是唯一口径，前端只负责排序与渲染。排序按语义，不按字母：
 * 旧分组在前，然后 入口与出口 → 规划 → 执行 → 控制 → 判定 → 人工 → 状态与记忆 → 治理。
 * `ui.group` 里可能还是旧英文家族名（旧后端/旧缓存），统一在 nodeTypeGroup 归一成中文。 */
export const NODE_FAMILY_ORDER = [
  "入口与出口",
  "规划",
  "执行",
  "控制",
  "判定",
  "人工",
  "状态与记忆",
  "治理",
] as const;

/** 旧分组的稳定顺序；没列到的排在它们之后。 */
const LEGACY_GROUP_ORDER = ["基础", "通用", "验收", "集成", "编排", "其他"];

/** 旧英文家族/分组名 → 中文；只做展示归一，键与 type_key 一概不动。键一律小写比较。 */
const GROUP_ALIAS: Record<string, string> = {
  "entry & exit": "入口与出口",
  "entry/exit": "入口与出口",
  entrance: "入口与出口",
  planning: "规划",
  plan: "规划",
  execution: "执行",
  exec: "执行",
  control: "控制",
  evaluation: "判定",
  verification: "判定",
  judge: "判定",
  human: "人工",
  "state & memory": "状态与记忆",
  state: "状态与记忆",
  governance: "治理",
  govern: "治理",
  basic: "基础",
  generic: "通用",
  acceptance: "验收",
  integration: "集成",
  orchestration: "编排",
  other: "其他",
};

/** 分组名归一：英文旧名转中文，未知值原样保留。 */
export function zhGroupLabel(raw: string): string {
  const key = raw.trim();
  return GROUP_ALIAS[key.toLowerCase()] ?? key;
}

/** The picker needs only these three fields; registry rows and palette entries both fit. */
export type NodeTypeLike = {
  type_key: string;
  name: string;
  ui?: Record<string, unknown> | null;
};

/** Read the family name from `ui.group`; missing/blank falls back to 「其他」 instead of dropping the type. */
export function nodeTypeGroup(type: NodeTypeLike): string {
  const group = type.ui?.group;
  const raw = typeof group === "string" && group.trim() ? group.trim() : "其他";
  return zhGroupLabel(raw);
}

function familyRank(group: string): number {
  const at = (NODE_FAMILY_ORDER as readonly string[]).indexOf(group);
  return at < 0 ? -1 : at;
}

function legacyRank(group: string): number {
  const at = LEGACY_GROUP_ORDER.indexOf(group);
  return at < 0 ? LEGACY_GROUP_ORDER.length : at;
}

/** Group comparator: legacy groups (rank -1) always precede the eight families. */
export function compareNodeGroups(a: string, b: string): number {
  const fa = familyRank(a);
  const fb = familyRank(b);
  if (fa !== fb) return fa - fb;
  if (fa < 0) {
    const la = legacyRank(a);
    const lb = legacyRank(b);
    if (la !== lb) return la - lb;
    return a.localeCompare(b, "en");
  }
  return 0;
}

/** Group and sort; within a group the backend order is preserved (catalog order is meaningful). */
export function groupNodeTypes<T extends NodeTypeLike>(types: readonly T[]): Array<[string, T[]]> {
  const map = new Map<string, T[]>();
  for (const type of types) {
    const group = nodeTypeGroup(type);
    const bucket = map.get(group);
    if (bucket) bucket.push(type);
    else map.set(group, [type]);
  }
  return [...map.entries()].sort((a, b) => compareNodeGroups(a[0], b[0]));
}

/** Search matches type_key or name substrings, case-insensitive. */
export function matchesNodeType(type: NodeTypeLike, keyword: string): boolean {
  const kw = keyword.trim().toLowerCase();
  if (!kw) return true;
  return type.type_key.toLowerCase().includes(kw) || type.name.toLowerCase().includes(kw);
}

export function filterNodeTypes<T extends NodeTypeLike>(types: readonly T[], keyword: string): T[] {
  if (!keyword.trim()) return [...types];
  return types.filter((type) => matchesNodeType(type, keyword));
}

/** Option text: family · name (type_key). Names collide inside a family; the key is the identity. */
export function nodeTypeLabel(type: NodeTypeLike): string {
  return `${nodeTypeGroup(type)} · ${type.name} (${type.type_key})`;
}

/** Registry search is wider: operators look up types by description or executor. */
export function filterNodeTypeRegistry(types: readonly NodeType[], keyword: string): NodeType[] {
  const kw = keyword.trim().toLowerCase();
  if (!kw) return [...types];
  return types.filter(
    (type) =>
      type.name.toLowerCase().includes(kw) ||
      type.type_key.toLowerCase().includes(kw) ||
      type.description.toLowerCase().includes(kw) ||
      type.executor_key.toLowerCase().includes(kw),
  );
}
