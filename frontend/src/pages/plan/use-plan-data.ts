/** 计划页的数据层：15 个查询与它们的第一层派生。
 *
 *  为什么搬出页面：PlanPage.tsx 原来近一半行数是「取什么、什么时候取」——键、enabled、
 *  refetchInterval，以及紧跟其后的 plan / tasks / snapshot / 版本回看 / 运行叠加派生。
 *  这些与 JSX 无关，搬进 hook 后页面只剩装配与事件接线。
 *
 *  红线（与工单一致）：
 *  - 不持有页面 state：`selectedUid` / `draft` / `sheet` / `note` / `undoStack` 的唯一实例
 *    仍在 PlanPage.tsx；本 hook 只读 `sheet` / `tab` / `viewing` / `verUid` / `verPick`
 *    这些「查询开关」，唯一的写回是版本列表变化时的 `setVerPick`。
 *  - 键表仍是 ./query-keys.ts 的 PlanKeys，不在这里另立一套；失效顺序也还在父层。
 */

import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { PlanSnapshot, PlanTaskVersion } from "../../api/types";
import { useCrumbs } from "../../ui/mac/crumbs";
import type { ColumnTask, PlanTab } from "./columns";
import {
  buildRoleNames,
  buildRunBadges,
  buildRunNodeOf,
  errorUidSet,
  runToneMap,
  snapshotErrors,
  taskFingerprintOf,
} from "./derive";
import type { SheetKind } from "./sheet";
import { useTeamAssign } from "./use-team-assign";

export interface UsePlanDataOptions {
  planId: string;
  /** ?run=<runId>：非空时画布按运行状态染色。 */
  overlayRunId: string;
  /** 历史版本回看：非空时画布读该版快照（只读）。 */
  viewing: number | null;
  /** 任务版本浮层：verUid 打开，verPick 是选中那一版。 */
  verUid: string | null;
  verPick: number | null;
  /** 版本列表换了要回填选中版——写回仍走父层的 setter。 */
  setVerPick: (version: number | null) => void;
  /** 两个查询的开关读它们：节点抽屉打开才取类型表，画布 tab 才常开。 */
  sheet: SheetKind;
  tab: PlanTab;
}

export function usePlanData({
  planId, overlayRunId, viewing, verUid, verPick, setVerPick, sheet, tab,
}: UsePlanDataOptions) {
  const planQuery = useQuery({
    queryKey: ["plan", planId],
    queryFn: () => api.getPlan(planId),
    enabled: Boolean(planId),
    retry: 1,
    refetchInterval: (query) => {
      const status = query.state.data?.plan.status;
      return status === "generating" || status === "validating" ? 2000 : false;
    },
  });

  const detail = planQuery.data;
  const plan = detail?.plan;
  /* 面包屑：编排 / <计划名或 ID> / 运行 <runId>，运行态是叠加层，所以用运行段收尾。 */
  useCrumbs([
    { label: plan?.product_name?.trim() || planId, to: `/plans/${planId}` },
    ...(overlayRunId ? [{ label: `运行 ${overlayRunId}` }] : []),
  ]);
  const tasks = useMemo(() => detail?.tasks ?? [], [detail]);
  const snapshot = detail?.snapshot ?? null;
  const empty = tasks.length === 0;

  /* 历史版本只读回看：拿该版 tasks_json，画布据此重画，不碰任何规划数据。
     定义必须早于依赖它的派生值（past/viewTasks），否则 TS2448。 */
  const snapViewQuery = useQuery({
    queryKey: ["plan-snapshot-view", planId, viewing ?? 0],
    queryFn: () => api.planSnapshot(planId, viewing as number),
    enabled: Boolean(planId) && viewing != null,
    staleTime: 60_000,
  });
  const snapshotsQuery = useQuery({
    queryKey: ["plan-snapshots", planId],
    queryFn: () => api.planSnapshots(planId),
    enabled: Boolean(planId),
  });

  /* 任务版本历史：浮层打开才取，关掉即释放；列表和正文分两个 key，
     翻列表不会连锁重取正文（正文只认选中那一版）。 */
  const taskVersionsQuery = useQuery({
    queryKey: ["task-versions", planId, verUid ?? ""],
    queryFn: () => api.taskVersions(planId, verUid as string),
    enabled: Boolean(planId) && verUid != null,
  });
  const taskVersionQuery = useQuery({
    queryKey: ["task-version", planId, verUid ?? "", verPick ?? 0],
    queryFn: () => api.taskVersion(planId, verUid as string, verPick as number),
    enabled: Boolean(planId) && verUid != null && verPick != null,
  });
  /* 浮层里的「当前版」用它对比：任务可能刚被别处改过，用最新一次查询结果 */
  const verCurrent = useMemo(
    () => tasks.find((task) => task.task_uid === verUid) ?? null,
    [tasks, verUid],
  );
  const verItems: PlanTaskVersion[] = useMemo(
    () => taskVersionsQuery.data?.items ?? [],
    [taskVersionsQuery.data],
  );

  /* 历史被清空、或选中的版本已不存在时退回最新一版，避免右侧空一片 */
  useEffect(() => {
    if (verUid == null) return;
    if (verItems.length === 0) return;
    if (verPick != null && verItems.some((item) => item.version === verPick)) return;
    const fallback = verItems.find((item) => item.version === verCurrent?.version) ?? verItems[0];
    setVerPick(fallback.version);
  }, [verUid, verPick, verItems, verCurrent?.version, setVerPick]);

  /* 画布数据源：默认是当前编辑内容；viewing 非空时换成那一版快照里的任务。 */
  const past = viewing != null ? snapViewQuery.data ?? null : null;
  const viewSnapshot: PlanSnapshot | null = past ?? snapshot;
  const viewTasks: ColumnTask[] = past ? past.tasks : tasks;
  const readOnly = viewing != null;
  const errors = useMemo(() => snapshotErrors(viewSnapshot), [viewSnapshot]);
  const errorUids = useMemo(() => errorUidSet(errors), [errors]);
  const criticalPath = useMemo(() => viewSnapshot?.critical_path ?? [], [viewSnapshot]);
  const snapshotOk = viewSnapshot?.is_valid === true;

  /* 任务集合的内容指纹：标题或依赖变了也要重取，不能只看「数量 + 版本」，
     否则会出现 tab 写着 19 个任务、画布却还画着旧的 18 张卡。 */
  const taskFingerprint = useMemo(() => taskFingerprintOf(tasks), [tasks]);

  const phasesQuery = useQuery({
    queryKey: ["plan-phases", planId, snapshot?.version ?? 0, taskFingerprint],
    queryFn: () => api.planPhases(planId),
    enabled: Boolean(planId) && tasks.length > 0 && viewing == null,
  });

  const activityQuery = useQuery({
    queryKey: ["plan-activity", planId, snapshot?.version ?? 0],
    queryFn: () => api.planActivity(planId, 60),
    enabled: Boolean(planId),
  });

  /* 变更日志：计划侧（编译/校验/提交）与运行侧（节点完成/失败、门判定）是同一张表，
     所以这里同时带上 plan_id 与 run_id（plan.run_id 提交后才有），活动 tab 直接用。
     跟着运行状态轮询：跑着的时候用户最想看的就是「刚才那步写了什么」。 */
  const changelogQuery = useQuery({
    queryKey: ["plan-changelog", planId, plan?.run_id ?? ""],
    queryFn: () => api.changelogs({ planId, runId: plan?.run_id ?? undefined, limit: 200 }),
    enabled: Boolean(planId),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      const last = items[0]?.action;
      return last === "failed" || last === "finished" ? false : 5000;
    },
  });

  /* 运行叠加层：同一个对象、同一张画布，运行态只是多一层染色与一条状态带。
     结构编辑在运行态下不禁用（禁改属于下一迭代），但卡片颜色一律以运行状态为准。 */
  const overlayQuery = useQuery({
    queryKey: ["plan-overlay-run", overlayRunId],
    queryFn: () => api.getRun(overlayRunId),
    enabled: Boolean(overlayRunId),
    refetchInterval: (query) => {
      const status = query.state.data?.run.status;
      return status && ["created", "queued", "running", "waiting_human"].includes(status)
        ? 3000
        : false;
    },
  });
  const overlayRun = overlayQuery.data?.run ?? null;

  /* 运行叠加层：task_uid → 运行态 tone。dev_<uid> 节点的 config.task_uid 是唯一桥。
     同一个对象、同一张画布 —— 运行只是换了一套染色，不改结构。 */
  const runTone = useMemo(() => runToneMap(overlayQuery.data?.nodes), [overlayQuery.data]);

  /* 节点层：计划 → 节点 → 任务 → 任务版本。
     画布一列一个阶段，列里放该阶段的节点卡；节点由后端 plan_nodes 提供
     （按章节自动建、也可手建），任务通过 node_uid 挂上去。 */
  const nodeQuery = useQuery({
    queryKey: ["plan-nodes", planId, taskFingerprint],
    queryFn: () => api.planNodes(planId),
    enabled: Boolean(planId) && !readOnly,
    staleTime: 10_000,
  });
  const planNodes = nodeQuery.data?.items ?? [];

  /* 运行节点 ↔ 计划节点对位表：dev 节点自带 config.node_uid（提交时写进 config），
     其余按类型对位（QA 门 ↔ verify、交叉判定 ↔ review、验收门 ↔ gate_accept）。
     对不上的节点没有结果行 —— 编排行只画它真的跑过的东西。 */
  const runNodeOf = useMemo(
    () => buildRunNodeOf(overlayQuery.data?.nodes, planNodes),
    [overlayQuery.data, planNodes],
  );

  const runBadges = useMemo(
    () => buildRunBadges(runNodeOf, overlayQuery.data?.artifacts ?? []),
    [runNodeOf, overlayQuery.data],
  );

  /* 编译后的计划图：边自带 kind（flow / parallel / join / rework / reject / approve），
     端点用 node_uid 指代，加 `node:` 前缀才是画布 uid。 */
  const edgeQuery = useQuery({
    queryKey: ["plan-edges", planId],
    queryFn: () => api.planEdges(planId),
    enabled: Boolean(planId) && !readOnly,
    staleTime: 10_000,
  });
  const planEdges = edgeQuery.data?.items ?? [];

  /* 节点类型注册表：节点抽屉要它，画布的就地编辑也要它——只按抽屉开关，
     用户双击节点时下拉会是空的，所以图视图常开。 */
  const nodeTypesQuery = useQuery({
    queryKey: ["node-types", "enabled"],
    queryFn: () => api.nodeTypes(),
    enabled: Boolean(planId) && (sheet === "node" || (!readOnly && tab === "graph")),
    staleTime: 5 * 60_000,
  });

  /* 角色目录是低频注册表数据，长 staleTime 让计划页里的节点卡和抽屉共用一份缓存。 */
  const roleCatalogQuery = useQuery({
    queryKey: ["role-catalog"],
    queryFn: () => api.roleCatalog(),
    staleTime: 5 * 60_000,
  });
  const roleNames = useMemo(() => buildRoleNames(roleCatalogQuery.data?.roles), [roleCatalogQuery.data]);

  /* ---------------- 团队 / 节点分配 ----------------
     键与 TeamPage 共用：["teams"] 全量列表（这里只挑 plan_id 命中的那一份）、
     ["team", id] 详情、["team-heterogeneity", id] 体检、["team-candidates"] 候选。
     共用同一批键的好处是：用户去 /team 改完再回来，画布上的模型短名立刻是新值。 */
  const teamsQuery = useQuery({
    queryKey: ["teams"],
    queryFn: () => api.teamConfigs(),
    staleTime: 30_000,
  });
  const planTeam = useMemo(
    () => (teamsQuery.data?.items ?? []).find((item) => item.plan_id === planId) ?? null,
    [teamsQuery.data, planId],
  );
  const teamId = planTeam?.id ?? "";
  const teamDetailQuery = useQuery({
    queryKey: ["team", teamId],
    queryFn: () => api.getTeam(teamId),
    enabled: Boolean(teamId),
  });
  const candidatesQuery = useQuery({
    queryKey: ["team-candidates"],
    queryFn: () => api.teamCandidates(),
    staleTime: 60_000,
  });
  /* 分配派生（候选名表 / node_uid → assignment 对位表）进 useTeamAssign；
     四个查询仍留在本 hook：键与 TeamPage 共用，缓存不搬家。 */
  const team = useTeamAssign({
    detail: teamDetailQuery.data,
    candidateData: candidatesQuery.data,
  });

  const activityItems = activityQuery.data?.items ?? [];
  const changelogItems = changelogQuery.data?.items ?? [];
  const snapshotRows = snapshotsQuery.data?.items ?? [];

  return {
    planQuery,
    detail,
    plan,
    tasks,
    snapshot,
    empty,
    snapViewQuery,
    snapshotsQuery,
    taskVersionsQuery,
    taskVersionQuery,
    verCurrent,
    verItems,
    past,
    viewSnapshot,
    viewTasks,
    readOnly,
    errors,
    errorUids,
    criticalPath,
    snapshotOk,
    taskFingerprint,
    phasesQuery,
    activityQuery,
    overlayQuery,
    overlayRun,
    runTone,
    nodeQuery,
    planNodes,
    runNodeOf,
    runBadges,
    edgeQuery,
    planEdges,
    nodeTypesQuery,
    roleCatalogQuery,
    roleNames,
    team,
    activityItems,
    changelogQuery,
    changelogItems,
    snapshotRows,
  };
}

/** 页面数据层的类型：PlanBody 与 usePlanGraph 都按它取数，不再各自重复一遍形状。 */
export type PlanData = ReturnType<typeof usePlanData>;
