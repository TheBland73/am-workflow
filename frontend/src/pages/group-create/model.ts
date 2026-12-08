import type { MaterialIn } from "../../api/types";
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

export const EXAMPLES = [
  "做一个内部工单系统：员工提单、主管审批、按 SLA 升级，支持附件与搜索。",
  "把现有报表导出改成异步任务：点一次生成，后台跑，完成后站内通知并可下载。",
  "给移动端加离线缓存：断网可看最近 20 条消息，恢复网络自动同步。",
];

/** 收敛规则：取值与 `templates/group_meeting.json` 的 `closure_rule.choices` 一致。 */
export const CLOSURE_RULES: { value: string; label: string; hint: string }[] = [
  { value: "unanimous", label: "全员同意", hint: "所有议题都没人反对才算收敛，最慢但结论最硬" },
  { value: "facilitator_rules", label: "多数同意", hint: "主持人按规则裁定收口，快一些，可能留下保留意见" },
  { value: "no_objection", label: "两轮无异议", hint: "连续两轮无人反对即收口，最省轮次，适合低风险想法" },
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
  closureRule: "no_objection",
  proxy: true,
  reviewersMin: "2",
  reviewersMax: "3",
  level: "L2",
  budget: "",
  materials: [],
};

/** 组员取自角色模板（`/agent-templates`，「角色」页那批），不是引擎的节点角色目录。
 *
 * 后端把名单写进 `rosters.participants.role_keys` 后只认角色模板：先查
 * `agent_templates` 是否存在，再按 `meta.meeting_roles` 判断能不能参加讨论会。
 * 以前这里读的是 `GET /roles`（55 条节点角色，一条一个节点类型），选出来的 key
 * 大多不是角色模板，开局就被后端 400 顶回来。候选口径统一收在 `meeting-roles.ts`。 */
export const joinable = suitsDiscussion;
