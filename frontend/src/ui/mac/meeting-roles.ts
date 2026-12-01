/** 组会名单的「角色」口径：谁有资格当组员、卡片上显示什么。
 *
 * 组会的组员最终落成 `rosters.participants.role_keys`，后端只认**角色模板**
 * （`agent_templates`，也就是侧栏「角色」页那批），不认引擎的节点角色目录
 * （`GET /roles` 那 55 条 `RoleSpec`，一条对应一个节点类型）。后端两处把关：
 *
 * - `api/runs.py::_roster_errors` —— 角色模板不存在 → 「角色模板不存在：key」；
 * - 同一处再按 `engine/templates.py::role_suits_meeting` 判断能不能参加讨论会。
 *
 * 所以前端的候选必须与 `role_suits_meeting` 逐字同口径：没标 `meeting_roles`
 * 表示不限；标了就必须包含 `discussion`；标坏了（非数组，比如被 PATCH 成字符串）
 * 按「不适合」处理 —— 不做子串匹配，别自己发明宽松规则。
 */
import type { AgentTemplate } from "../../api/types";

/** 组员 = 讨论会的参会者，判据用 discussion（评审者用 review）。 */
export const DISCUSSION_ROLE = "discussion";

/** 这个角色模板能不能进组会当组员。与后端 `role_suits_meeting(..., "discussion")` 一致。 */
export function suitsDiscussion(template: AgentTemplate): boolean {
  const roles = template.meta?.meeting_roles;
  if (roles === undefined || roles === null) return true;
  return Array.isArray(roles) && roles.includes(DISCUSSION_ROLE);
}

/** 角色的能力标签（`meta.tags`）；脏数据一律当没有标签，卡片上不显示空气泡。 */
export function templateTags(template: AgentTemplate): string[] {
  const tags = template.meta?.tags;
  if (!Array.isArray(tags)) return [];
  return tags.filter((tag): tag is string => typeof tag === "string" && tag.trim().length > 0);
}

/** 分组键：角色模板没有 family 字段，按第一个标签归组；没标签的归「其他」。 */
export function templateGroup(template: AgentTemplate): string {
  return templateTags(template)[0] ?? "其他";
}

/** 一句话简介：优先 `meta.description`，其次系统提示词第一行（去掉 Markdown 记号）。 */
export function templateBrief(template: AgentTemplate): string {
  const desc = template.meta?.description;
  if (typeof desc === "string" && desc.trim()) return desc.trim();
  const first = template.system_prompt
    .split("\n")
    .map((line) => line.replace(/^[#>*\-\s]+/, "").trim())
    .find((line) => line.length > 0);
  return (first ?? "").slice(0, 90);
}

/** 搜索用的整行文本：名称、key、简介、标签一起匹配，别让人记 key 才能找到人。 */
export function templateHaystack(template: AgentTemplate): string {
  return [template.name, template.role_key, templateBrief(template), ...templateTags(template)]
    .join(" ")
    .toLowerCase();
}
