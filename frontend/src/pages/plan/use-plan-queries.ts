/** 计划页的刷新链：全量失效 / 防抖校验 / 画布连线。
 *
 *  为什么搬出页面：这三件事原本挤在 PlanPage.tsx 的 mutation 段里，共享一个
 *  `validateTimer` ref。那个 ref 的清理只能靠父层末尾那个「大扫除」effect 顺手带上，
 *  少写一行就是「卸载后 setState」。搬进 hook 后 timer 的生命周期与它自己的
 *  cleanup 同处一地，页面不必再知道有这么个 ref。
 *
 *  红线：
 *  - 不持有任何页面 state：`selectedUid` / `draft` / `sheet` / `note` / `locked` /
 *    `undoStack` 的唯一实例仍在 PlanPage.tsx；
 *  - `notify` 仍由父层持有（它管着 `note` state 与 `noteTimer`），按参数传入；
 *  - `connectNodes` 只做「查重 + 归一化 + 转调」，写库与 onSuccess 链
 *    （notify / invalidate / refreshAll / scheduleValidate）仍在 use-plan-mutations.ts，
 *    本 hook 不为了连线新建 api 调用；
 *  - `scheduleValidate` 保留 `api.validatePlan`：这一句原本就直连接口，搬的是位置不是契约。
 */

import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { PlanEdgeKind } from "../../api/types";
import type { CanvasEdge } from "../../ui/mac/graph/plan-canvas";
import { PlanKeys, invalidate } from "./query-keys";

/** connectEdge mutation 的最小面：只要 mutate，不把整个 UseMutationResult 拖进来。 */
export interface ConnectEdgeMutation {
  mutate: (edge: { from: string; to: string; kind: PlanEdgeKind }) => void;
}

export interface UsePlanQueriesOptions {
  planId: string;
  readOnly: boolean;
  /** 当前图上的边：连线前先查重，同一对节点已有线就不再打后端（会 409）。 */
  graphEdges: CanvasEdge[];
  /** 顶部提示条：文案与 timer 都归父层，这里只决定何时提示。 */
  notify: (tone: "ok" | "bad", text: string) => void;
  /** 延迟取 mutation：connectEdge 由 use-plan-mutations 产出，而那个 hook 又要本 hook
      的 refreshAll / scheduleValidate，二者在创建顺序上成环。用 getter 在调用时取值
      打破这个环——连线是事件回调，取值时 mutation 早已就绪，行为与直接引用一致。 */
  getConnectEdge: () => ConnectEdgeMutation;
}

export function usePlanRefresh({
  planId,
  readOnly,
  graphEdges,
  notify,
  getConnectEdge,
}: UsePlanQueriesOptions) {
  const client = useQueryClient();
  const validateTimer = useRef<number | null>(null);

  /* 防抖中的那次校验跟着组件一起走：卸载即撤销，回调不会再落到已卸载的页面上。 */
  useEffect(() => () => {
    if (validateTimer.current) window.clearTimeout(validateTimer.current);
  }, []);

  /* 全量失效：顺序与页面里原来那串一致（plan → phases → nodes → activity → snapshots → edges → plans）。 */
  function refreshAll() {
    invalidate(
      client,
      PlanKeys.plan(planId),
      PlanKeys.phasesAll(),
      PlanKeys.nodes(planId),
      PlanKeys.activityAll(),
      PlanKeys.snapshots(planId),
      PlanKeys.edges(planId),
      PlanKeys.plans(),
    );
  }

  /* 400ms 防抖：连续改图只在最后一次落定后校验一次。 */
  function scheduleValidate() {
    if (validateTimer.current) window.clearTimeout(validateTimer.current);
    validateTimer.current = window.setTimeout(async () => {
      try {
        await api.validatePlan(planId);
        invalidate(client, PlanKeys.plan(planId), PlanKeys.phasesAll(), PlanKeys.activityAll());
      } catch (error) {
        notify("bad", (error as Error).message);
      }
    }, 400);
  }

  /* 画布上把 A 的把手拖到 B：节点 uid 去掉 node: 前缀再落库，
     同一对节点已经有线就不重复建（后端会回 409）。 */
  function connectNodes(from: string, to: string) {
    if (readOnly || from === to) return;
    const fromNode = from.startsWith("node:") ? from.slice(5) : from;
    const toNode = to.startsWith("node:") ? to.slice(5) : to;
    const exists = graphEdges.some((edge) => edge.from === from && edge.to === to);
    if (exists) {
      notify("bad", `${fromNode} → ${toNode} 已经有连线了`);
      return;
    }
    getConnectEdge().mutate({ from: fromNode, to: toNode, kind: "flow" });
  }

  return { refreshAll, scheduleValidate, connectNodes };
}
