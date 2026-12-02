import type {
  PlanPhase,
  PlanSnapshot,
  PlanTask,
  TaskEffort,
  TaskPriority,
  TaskRole,
} from "../../api/types";
import type { Tone } from "../../ui/mac/run-format";

/** 顶部四个视图：明细与活动先留接口，监视看阶段，图表看任务 */
export type PlanTab = "tasks" | "flow" | "activity" | "graph";

export interface GraphTask {
  uid: string;
  title: string;
  role: TaskRole;
  effort: TaskEffort;
  priority: TaskPriority;
  deps: string[];
  critical: boolean;
  tone: Tone;
}

export type TaskSeed = Omit<GraphTask, "tone">;

export interface GraphColumn {
  key: string;
  index: number;
  title: string;
  tasks: GraphTask[];
}

/** 画布只关心这几个字段：当前编辑中的任务与历史快照里的任务都能喂进来。 */
export type ColumnTask = Pick<PlanTask, "task_uid" | "title" | "deps" | "role_key" | "effort" | "priority"> & {
  order_index?: number;
};

export function buildColumns(
  phases: PlanPhase[] | undefined,
  tasks: ColumnTask[],
  snapshot: PlanSnapshot | null,
  toneOf: (uid: string) => Tone,
): GraphColumn[] {
  const criticalPath = new Set(snapshot?.critical_path ?? []);
  const seeds = (list: TaskSeed[]): GraphTask[] =>
    list.map((seed) => ({ ...seed, tone: toneOf(seed.uid) }));

  if (phases && phases.length > 0) {
    const usable = phases.filter((phase) => phase.tasks.length > 0);
    if (usable.length > 0) {
      return usable.map((phase) => ({
        key: `${phase.index}-${phase.key}`,
        index: phase.index,
        title: phase.title,
        tasks: seeds(phase.tasks.map((task) => ({
          uid: task.uid,
          title: task.title,
          role: task.role,
          effort: task.effort,
          priority: task.priority,
          deps: task.deps,
          critical: task.critical,
        }))),
      }));
    }
  }

  if (tasks.length === 0) return [];

  const waveOf = new Map<string, number>();
  Object.entries(snapshot?.waves ?? {}).forEach(([wave, members]) => {
    (members ?? []).forEach((uid) => waveOf.set(uid, Number(wave) || 1));
  });

  const ordered = tasks.slice().sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0));

  if (waveOf.size > 0) {
    const waves = Array.from(new Set(tasks.map((task) => waveOf.get(task.task_uid) ?? 1)))
      .sort((a, b) => a - b);
    return waves.map((wave) => ({
      key: `wave-${wave}`,
      index: wave,
      title: `WAVE ${String(wave).padStart(2, "0")}`,
      tasks: seeds(
        ordered
          .filter((task) => (waveOf.get(task.task_uid) ?? 1) === wave)
          .map((task) => ({
            uid: task.task_uid,
            title: task.title,
            role: task.role_key,
            effort: task.effort,
            priority: task.priority,
            deps: task.deps,
            critical: criticalPath.has(task.task_uid),
          })),
      ),
    }));
  }

  return [{
    key: "all",
    index: 1,
    title: "TASKS",
    tasks: seeds(ordered.map((task) => ({
      uid: task.task_uid,
      title: task.title,
      role: task.role_key,
      effort: task.effort,
      priority: task.priority,
      deps: task.deps,
      critical: criticalPath.has(task.task_uid),
    }))),
  }];
}
