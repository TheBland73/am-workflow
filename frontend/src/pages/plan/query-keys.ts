/** 计划页的缓存键表与逐条失效。
 *
 *  为什么单独一个文件：`KEY` 原本是 PlanPage.tsx 里的一个局部对象，靠 props 往下递给
 *  use-plan-mutations / use-plan-handlers。键表是这三个文件共用的词汇表，页面只是它的
 *  使用方——搬到这里以后，两个子 hook 直接 import，页面少传两个 prop，
 *  「键只拼一次」也从注释里的约定变成模块级事实。
 *
 *  红线：键名、元组元素与顺序一字不改（`["plan-nodes", id]` 这类内容直接决定
 *  react-query 的缓存命中），前缀键仍带 `All` 后缀。
 *
 *  `invalidate` 的 client 改成显式首参：它原本闭包捕获页面里的 `useQueryClient()`，
 *  搬出组件后没有闭包可捕，只有把 client 递进来这一条路。函数体与语义不变
 *  （逐条 void，不 await，入参顺序即发送顺序）。
 */

import type { QueryClient } from "@tanstack/react-query";

/** 失效键表：键只在这里拼一次，各 mutation 只挑自己要失效的那几条。
    前缀键与精确键各给一个工厂（名字带 All 的是前缀），手抄才是粒度写串的来源。 */
export const PlanKeys = {
  plan: (id: string) => ["plan", id] as const,
  plans: () => ["plans"] as const,
  /* ["plan-phases"] 扫所有计划的前缀，["plan-phases", id] 只扫本计划 */
  phasesAll: () => ["plan-phases"] as const,
  phases: (id: string) => ["plan-phases", id] as const,
  nodes: (id: string) => ["plan-nodes", id] as const,
  edges: (id: string) => ["plan-edges", id] as const,
  activityAll: () => ["plan-activity"] as const,
  snapshots: (id: string) => ["plan-snapshots", id] as const,
  nodeRole: (id: string, nodeUid: string) => ["plan-node-role", id, nodeUid] as const,
  taskVersions: (id: string) => ["task-versions", id] as const,
};

/** 键表的类型：子 hook 若要标注参数，用它而不是手抄一遍十个工厂。 */
export type PlanKeyTable = typeof PlanKeys;

/** 逐条失效：入参顺序即发送顺序，全 void，不串行等 Promise。 */
export function invalidate(
  client: QueryClient,
  ...keys: ReadonlyArray<readonly unknown[]>
): void {
  for (const queryKey of keys) void client.invalidateQueries({ queryKey });
}
