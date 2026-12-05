/** 计划页的写操作集合：11 个 `useMutation` 集中在这里。
 *
 *  为什么搬出页面：PlanPage.tsx 的体量已经压到只剩父层回调、派生和 JSX，
 *  这些 mutation 的依赖面很窄——`planId`、缓存失效、提示条、几个页面 setter。
 *  搬出来以后，`onSuccess` 里的失效顺序与文案有了一个唯一的落点，
 *  页面那边只负责把 state setter 和刷新回调递进来。
 *
 *  红线：`selectedUid` / `draft` / `sheet` / `note` / `undoStack` 这些 state 的唯一实例
 *  必须留在 PlanPage.tsx，所以这里只收 setter 与回调，不自己持有任何页面状态，
 *  也不做任何派生。`PlanKeys` / `invalidate` 直接 import 同目录的 query-keys.ts，
 *  页面不再把它们当 props 递下来。
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { ApiError } from "../../api/client";
import type { NodeType, PlanEdgeKind } from "../../api/types";
import type { Point } from "../../ui/mac/graph/plan-canvas";
import { PlanKeys, invalidate } from "./query-keys";
import type { SheetKind } from "./sheet";

export interface UsePlanMutationsOptions {
  planId: string;
  /** 顶部提示条：文案是用户可见的，集中由页面维护，这里只负责调用的时机与顺序。 */
  notify: (tone: "ok" | "bad", text: string) => void;
  /** 计划相关 query 全量失效。 */
  refreshAll: () => void;
  /** 400ms 防抖后的图校验。 */
  scheduleValidate: () => void;
  resetGenText: () => void;
  setSelectedUid: (uid: string | null) => void;
  setSheet: (sheet: SheetKind) => void;
  setRestoreTarget: (version: number | null) => void;
  /** 覆盖式运行 id（URL `?run=`）：暂停/继续只对它生效。 */
  overlayRunId: string;
  /** `overlayQuery.refetch` 的转发：让 onSuccess 里的调用顺序与页面里逐字一致。 */
  refetchOverlay: () => void;
  /** 已启用的节点类型：把 `type_key` 翻成中文名做提示。 */
  nodeTypes: NodeType[];
  commitBudget: number;
  commitReview: boolean;
  commitAccept: boolean;
}

export function usePlanMutations({
  planId,
  notify,
  refreshAll,
  scheduleValidate,
  resetGenText,
  setSelectedUid,
  setSheet,
  setRestoreTarget,
  overlayRunId,
  refetchOverlay,
  nodeTypes,
  commitBudget,
  commitReview,
  commitAccept,
}: UsePlanMutationsOptions) {
  /* client 只用来做逐条失效：键表与 invalidate 都来自 query-keys.ts。 */
  const client = useQueryClient();

  /* 暂停/继续：暂停在节点边界生效，运行中的那批节点会先跑完。 */
  const pauseRun = useMutation({
    mutationFn: () => api.pauseRun(overlayRunId as string),
    onSuccess: () => {
      refetchOverlay();
      notify("ok", "已暂停：现在可以改图，改完点「继续运行」");
    },
    onError: (error: Error) => notify("bad", error.message),
  });
  const resumeRun = useMutation({
    mutationFn: () => api.resumeRun(overlayRunId as string),
    onSuccess: () => {
      refetchOverlay();
      notify("ok", "已继续运行");
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const saveLayout = useMutation({
    mutationFn: (positions: Record<string, Point>) => api.savePlanLayout(planId, positions),
    onError: (error: Error) => notify("bad", `布局保存失败：${error.message}`),
  });

  /* 图上新建一条连线：走编译边接口（带 kind）。RunPage 复用画布时只给 deps，
     但这里的目标是节点级编排，node:N1 → N1 的转换在页面的 connectNodes / onLinkResult
     里统一做。乐观上图也在那边：先塞缓存再落库，失败由调用点回滚这一条。 */
  const connectEdge = useMutation({
    mutationFn: (edge: { from: string; to: string; kind: PlanEdgeKind }) =>
      api.addPlanEdge(planId, { from_node: edge.from, to_node: edge.to, kind: edge.kind }),
    onSuccess: (_result, edge) => {
      notify("ok", `已建立 ${edge.kind.toUpperCase()} 连线 ${edge.from} → ${edge.to}`);
      invalidate(client, PlanKeys.edges(planId));
      refreshAll();
      scheduleValidate();
    },
    /* 409 = 同向线已经存在（乐观那条正好撞上后端的真实数据），400 = 端点不存在 /
       成环之类的校验失败。这两类错误的 detail 已经写清了原因，要原样落到提示条上，
       别换成一句笼统的「连线失败」——用户得知道该删哪根线、还是先补节点。 */
    onError: (error: Error, edge) => {
      const status = (error as Partial<ApiError>).status;
      const head = `${edge.from} → ${edge.to} 连线失败`;
      notify("bad", status ? `${head}（${status}）：${error.message}` : `${head}：${error.message}`);
    },
  });

  /* 换节点类型就是换 PATCH 的 type_key：后端会重算默认角色，
     显式指定过角色的节点不动（role_explicit），所以这里不碰 role_key。 */
  const switchNodeType = useMutation({
    mutationFn: (vars: { nodeUid: string; typeKey: string }) =>
      api.patchPlanNode(planId, vars.nodeUid, { type_key: vars.typeKey }),
    onSuccess: (_saved, vars) => {
      const type = nodeTypes.find((item) => item.type_key === vars.typeKey);
      notify("ok", `节点类型已切到 ${type?.name ?? vars.typeKey}`);
      invalidate(client, PlanKeys.nodes(planId), PlanKeys.nodeRole(planId, vars.nodeUid));
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", `换类型失败：${error.message}`),
  });

  const generate = useMutation({
    mutationFn: () => api.generatePlan(planId),
    onSuccess: () => {
      setSelectedUid(null);
      resetGenText();
      notify("ok", "已开始生成");
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* 「Compile」：把节点编排重新编译成非串行的图（扇出 / 汇合 / 返工 / 驳回）。
     force = 即使已经算过也重算：用户按这颗按钮就是想重排一次。 */
  const compileGraph = useMutation({
    mutationFn: () => api.compilePlan(planId, { force: true }),
    onSuccess: (result) => {
      notify("ok", `已编译图 · ${result.nodes} 个节点 / ${result.edges} 条边`);
      invalidate(client, PlanKeys.nodes(planId), PlanKeys.edges(planId), PlanKeys.plan(planId));
    },
    onError: (error: Error) => notify("bad", `编译失败：${error.message}`),
  });

  const cancel = useMutation({
    mutationFn: () => api.cancelPlan(planId),
    onSuccess: () => {
      notify("ok", "已取消生成");
      invalidate(client, PlanKeys.plan(planId));
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const archive = useMutation({
    mutationFn: () => api.archivePlan(planId),
    onSuccess: () => {
      notify("ok", "计划已归档");
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const restore = useMutation({
    mutationFn: (version: number) => api.restorePlanSnapshot(planId, version),
    onSuccess: (_data, version) => {
      setRestoreTarget(null);
      notify("ok", `已恢复到 v${version}`);
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const commit = useMutation({
    mutationFn: (mode: "save" | "run") => api.commitPlan(
      planId,
      mode,
      mode === "run" ? commitBudget : null,
      mode === "run" ? commitReview : false,
      mode === "run" ? commitAccept : false,
    ),
    onSuccess: (result, mode) => {
      setSheet("none");
      notify(
        "ok",
        mode === "run"
          ? `已提交并创建运行${result.run_id ? ` ${result.run_id}` : ""}`
          : "已保存为已提交计划",
      );
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  return {
    pauseRun,
    resumeRun,
    saveLayout,
    connectEdge,
    switchNodeType,
    generate,
    compileGraph,
    cancel,
    archive,
    restore,
    commit,
  };
}

export type PlanMutations = ReturnType<typeof usePlanMutations>;

/** 11 个写操作的类型：PlanBody 取 mutate/isPending，PlanPage 只取它需要的几个。 */
export type PlanActions = ReturnType<typeof usePlanMutations>;
