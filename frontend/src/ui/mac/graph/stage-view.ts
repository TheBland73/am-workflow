/* 阶段视图：把「一个阶段一张卡」的推导逻辑收在一处。
   编排页（PlanPage 的「工作流监视」）与运行页（RunPage 的「图谱」）共用：
   差别只在成员状态的来源，聚合口径（bad → wait → 全部落完 → 进行中 → 中性）必须一致，
   否则同一个阶段在两个页面会显示成两种颜色。 */
import type { CanvasEdge, CanvasNode, NodeTone } from "./plan-canvas";

const STAGE_PREFIX = "stage:";

export function stageUid(stageKey: string): string {
  return `${STAGE_PREFIX}${stageKey}`;
}

export function stageKeyOf(uid: string): string | null {
  return uid.startsWith(STAGE_PREFIX) ? uid.slice(STAGE_PREFIX.length) : null;
}

/** 成员节点的归一化状态；调用方负责把各自的原始状态映射到这里 */
export type MemberTone = Exclude<NodeTone, "stop">;

export interface StageCell {
  /** 阶段标识：编排侧是章节 key，运行侧是 phase 名 */
  key: string;
  /** 1 起的序号，卡上显示「阶段 N」 */
  index: number;
  /** 卡面标题（章节名自带「4 CLI」这类序号会去掉） */
  title: string;
  /** 悬停提示用的全名 */
  subtitle?: string;
  /** 覆盖默认的「阶段 N」徽标 */
  badge?: string;
  /** 成员状态，长度即成员数 */
  tones: MemberTone[];
  done: number;
  total: number;
  /** 运行侧：run.current_phase 命中该阶段 */
  here?: boolean;
}

/** 阶段名去掉自带序号，避免与卡上的「阶段 N」两个编号打架 */
export function stripSectionIndex(title: string): string {
  return title.replace(/^\s*\d+[.、,:：\s]+/, "").trim();
}

export function stageTone(cell: StageCell): MemberTone {
  const bad = cell.tones.includes("bad");
  const wait = cell.tones.includes("wait");
  const run = cell.tones.includes("run") || Boolean(cell.here);
  const settled = cell.total > 0 && cell.done === cell.total;
  /* 完成是事实：整个阶段都落完了就显示绿，不因为 run 停在最后阶段而显示成进行中 */
  if (bad) return "bad";
  if (wait) return "wait";
  if (settled) return "ok";
  if (run) return "run";
  return "idle";
}

export function stageNodes(
  cells: StageCell[],
  options: { unit: string; emptyLabel?: string },
): CanvasNode[] {
  const { unit, emptyLabel = `无${unit}` } = options;
  return cells.map((cell) => {
    const title = stripSectionIndex(cell.title) || `阶段 ${cell.index}`;
    return {
      uid: stageUid(cell.key),
      title,
      meta: cell.total === 0 ? emptyLabel : `${cell.done}/${cell.total} ${unit}`,
      badge: cell.badge ?? `阶段 ${cell.index}`,
      phase: cell.key,
      phaseTitle: cell.subtitle ?? cell.title,
      phaseIndex: cell.index,
      tone: stageTone(cell),
      /* 阶段卡是「计划里的一个阶段」，家族固定为 plan：两个页面颜色一致 */
      typeKey: "plan.stage",
    };
  });
}

/** 阶段间依赖由成员依赖推导：跨阶段才有边，同阶段内部折叠掉 */
export function stageEdges(
  members: Array<{ uid: string; stage: string; deps: readonly string[] }>,
): CanvasEdge[] {
  const stageOfStage = new Map<string, string>();
  for (const member of members) stageOfStage.set(member.uid, member.stage);
  const seen = new Set<string>();
  const edges: CanvasEdge[] = [];
  for (const member of members) {
    for (const dep of member.deps) {
      const from = stageOfStage.get(dep);
      if (!from || from === member.stage) continue;
      const key = `${from}->${member.stage}`;
      if (seen.has(key)) continue;
      seen.add(key);
      edges.push({ from: stageUid(from), to: stageUid(member.stage) });
    }
  }
  return edges;
}
