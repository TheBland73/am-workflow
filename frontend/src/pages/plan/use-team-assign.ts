import { useMemo } from "react";
import type { ModelCandidate, TeamAssignment, TeamDetail } from "../../api/types";

export interface UseTeamAssignOptions {
  /** 团队详情（含 assignments）；未加载或计划没有团队时传 undefined。 */
  detail: TeamDetail | undefined;
  /** 候选模型接口的原始返回；未加载时传 undefined。 */
  candidateData: { items: ModelCandidate[] } | undefined;
}

export interface TeamAssignApi {
  /** 团队分配行（详情未到时为空数组）。 */
  assignments: TeamAssignment[];
  /** 可绑定到节点的模型候选（接口未到时为空数组）。 */
  candidates: ModelCandidate[];
  /** model_id → 展示名：卡片 meta 与抽屉提示都只拿得到 id，名字从这里反查。 */
  modelLabelById: Map<number, string>;
  /** node_uid → 分配行：节点卡按 uid 取「谁在干、用哪个模型」。 */
  assignmentByNode: Map<string, TeamAssignment>;
}

/**
 * 团队分配的派生视图：只做「查询结果 → 画布要用的两张表」的换算，
 * 数据获取（useQuery）留在 PlanPage，hook 不请求、不缓存。
 */
export function useTeamAssign({ detail, candidateData }: UseTeamAssignOptions): TeamAssignApi {
  const assignments = useMemo(() => detail?.assignments ?? [], [detail]);
  const candidates = useMemo(() => candidateData?.items ?? [], [candidateData]);
  const modelLabelById = useMemo(() => {
    const map = new Map<number, string>();
    candidates.forEach((item) => map.set(item.model_id, item.display_name || item.model_name));
    return map;
  }, [candidates]);
  const assignmentByNode = useMemo(() => {
    const map = new Map<string, TeamAssignment>();
    assignments.forEach((item) => map.set(item.node_uid, item));
    return map;
  }, [assignments]);
  return { assignments, candidates, modelLabelById, assignmentByNode };
}
