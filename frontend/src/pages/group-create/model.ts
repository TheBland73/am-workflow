import type { GroupCreateIn, MaterialIn, SeatCard, SeatGap, SeatKey } from "../../api/types";
import { LEVEL_NAME, LEVEL_TEXT } from "../../ui/mac/meeting-labels";
import { suitsDiscussion } from "../../ui/mac/meeting-roles";

/**
 * 新建组会向导的领域模型：步骤表、示例、收敛规则、级别、草稿结构与空草稿。
 *
 * 这些常量与类型都不带 React，抽出来是因为它们要跟后端模板（`templates/group_meeting.json`）
 * 和角色模板口径对齐——放在页面里改一次要翻 600 行，独立成模块更像个契约。
 */

export type StepKey = "idea" | "members" | "params" | "confirm";

export const STEPS: { key: StepKey; label: string; en: string }[] = [
  { key: "idea", label: "想法", en: "IDEA" },
  { key: "members", label: "组员", en: "MEMBERS" },
  { key: "params", label: "参数", en: "PARAMS" },
  { key: "confirm", label: "确认", en: "GO" },
];

/** 工程席：默认一键补进名单的三位。与后端 roles.py 的 role_key 一致。 */
export const ENGINEERING_SEATS = ["dev", "design", "task_breaker"];

/** 四格席位的中文名：后端 `label` 为空时兜底，键顺序即席位顺序。 */
export const SEAT_LABELS: Record<SeatKey, string> = {
  discussion: "讨论",
  review: "评审",
  checker: "核对",
  quality: "质量",
};

/** 组员候选的家族顺序：沿组会阶段从「判断值不值得做」走到「怎么交付」。
 *
 * 角色模板没有 family 字段，家族取第一个能力标签（`templateGroup`）。固定顺序
 * 让角色卡在矩阵里的位置不随人数变化而跳动——每次打开都是同一张表，便于肌肉记忆。 */
export const FAMILY_ORDER = [
  "产品",
  "设计",
  "技术",
  "开发",
  "质量",
  "安全",
  "运维",
  "业务",
  "需求",
  "任务",
  "评审",
  "交付",
];

/** 家族在 `FAMILY_ORDER` 里的位置；未登记的家族统一排在末尾。 */
export function familyRank(key: string): number {
  const at = FAMILY_ORDER.indexOf(key);
  return at === -1 ? FAMILY_ORDER.length : at;
}

export const EXAMPLES = [
  "做一个内部工单系统：员工提单、主管审批、按 SLA 升级，支持附件与搜索。",
  "把现有报表导出改成异步任务：点一次生成，后台跑，完成后站内通知并可下载。",
  "给移动端加离线缓存：断网可看最近 20 条消息，恢复网络自动同步。",
];

/** 收敛规则：取值与 `templates/group_meeting.json` 的 `closure_rule.choices` 一致。
 *
 * `hint` 只显示当前选中项的说明（分段控件下方一行），所以写成一句自足的判据，
 * 不依赖同组其他选项存在。 */
export const CLOSURE_RULES: { value: string; label: string; hint: string }[] = [
  { value: "unanimous", label: "全员同意", hint: "须全体无异议才算收敛；结论最稳，轮次消耗最大。" },
  { value: "facilitator_rules", label: "多数同意", hint: "主持人按规则裁定收敛；较快，可能保留少数意见。" },
  { value: "no_objection", label: "两轮无异议", hint: "连续两轮无人反对即收敛；最省轮次，适用于低风险议题。" },
];

export const LEVELS: { value: string; label: string; hint: string }[] = ["L1", "L2", "L3"].map((value) => ({
  value,
  label: `${value} ${LEVEL_NAME[value] ?? value}`,
  hint: LEVEL_TEXT[value] ?? "",
}));

export type Draft = {
  idea: string;
  members: string[];
  roundsMax: string;
  closureRule: string;
  proxy: boolean;
  reviewersMin: string;
  reviewersMax: string;
  level: string;
  budget: string;
  materials: MaterialIn[];
};

export const EMPTY: Draft = {
  idea: "",
  members: [],
  roundsMax: "5",
  closureRule: "unanimous",
  proxy: true,
  reviewersMin: "2",
  reviewersMax: "3",
  level: "L2",
  budget: "",
  materials: [],
};

/** 建会请求体：提交与席位预览共用，保证两次发送的名单/参数逐字一致。
 *
 * 表单里人数/轮次是字符串，后端要数字；这里收敛到与输入控件相同的上下界
 * （评审 1–5、轮次 2–6），留空取默认值。 */
export function groupCreateBody(source: Draft): GroupCreateIn {
  const min = Math.min(5, Math.max(1, Number(source.reviewersMin) || 2));
  const max = Math.min(5, Math.max(min, Number(source.reviewersMax) || min));
  const rounds = Math.min(6, Math.max(2, Number(source.roundsMax) || 5));
  const budget = Number(source.budget);
  return {
    idea: source.idea.trim(),
    members: source.members.map((roleKey) => ({ role_key: roleKey })),
    params: {
      rounds_max: rounds,
      closure_rule: source.closureRule,
      proxy_enabled: source.proxy,
      reviewers_min: min,
      reviewers_max: max,
    },
    level: source.level,
    materials: source.materials.filter((item) => item.content.trim().length > 0),
    ...(Number.isFinite(budget) && budget > 0 ? { budget_tokens: budget } : {}),
  };
}

/** 四席里会挡住下一步的两席：讨论席没人开不了会，评审席没人过不了评价段。
 *
 * 只看 `review` / `discussion`：核对与质量是确认点的补充席，缺人可以靠主持人
 * 代答兜住，提前拦只会让人在无关字段上反复补人。`seats` 还没拿到时返回 null，
 * 首屏不误报。 */
export function seatBlockReason(seats: SeatCard[] | null | undefined): string | null {
  for (const seat of seats ?? []) {
    if (seat.ok) continue;
    const lack = Math.max(1, seat.need - seat.have);
    if (seat.seat === "discussion") {
      return seat.have === 0
        ? "讨论席没有人：请至少选一位能参加讨论的角色。"
        : `讨论席还差 ${lack} 位：请补选能参加讨论的角色。`;
    }
    if (seat.seat === "review") {
      return seat.have === 0
        ? "评审席没有人：请补一位具备评审能力的工程角色。"
        : `评审席还差 ${lack} 位：请补选可参加评审的角色。`;
    }
  }
  return null;
}

/** 「补齐工程角色」的候选：优先用预览给出的 fix 角色键，没有 fix 时退回内置工程席。
 *
 * 只取 discussion/review 两席的 fix；已选角色过滤掉，避免点一次名单没变化。
 * 同一角色可能在两席的 fix 里重复，按出现顺序去重。 */
export function seatFixCandidates(
  gaps: SeatGap[] | null | undefined,
  selected: string[],
): string[] {
  const picked = new Set(selected);
  const fixes: string[] = [];
  for (const gap of gaps ?? []) {
    if (gap.seat !== "discussion" && gap.seat !== "review") continue;
    if (!Array.isArray(gap.fix)) continue;
    for (const key of gap.fix) {
      if (!picked.has(key) && !fixes.includes(key)) fixes.push(key);
    }
  }
  const pool = fixes.length ? fixes : ENGINEERING_SEATS;
  return pool.filter((key) => !picked.has(key));
}

/** 组员取自角色模板（`/agent-templates`，「角色」页那批），不是引擎的节点角色目录。
 *
 * 后端把名单写进 `rosters.participants.role_keys` 后只认角色模板：先查
 * `agent_templates` 是否存在，再按 `meta.meeting_roles` 判断能不能参加讨论会。
 * 以前这里读的是 `GET /roles`（55 条节点角色，一条一个节点类型），选出来的 key
 * 大多不是角色模板，开局就被后端 400 顶回来。候选口径统一收在 `meeting-roles.ts`。 */
export const joinable = suitsDiscussion;
