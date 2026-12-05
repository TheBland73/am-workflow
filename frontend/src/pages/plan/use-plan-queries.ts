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
 *  - `connectNodes` / `onLinkResult` 只做「判因 + 归一化 + 转调」，写库与 onSuccess 链
 *    （notify / invalidate / refreshAll / scheduleValidate）仍在 use-plan-mutations.ts，
 *    本 hook 不为了连线新建 api 调用；
 *  - `scheduleValidate` 保留 `api.validatePlan`：这一句原本就直连接口，搬的是位置不是契约。
 *
 *  新增的一层：连线成功后先把这条边塞进 `["plan-edges", planId]` 的缓存，再让接口去落库。
 *  以前要点「刷新」才看得见新线——乐观那一下才是「拖完立刻有线」的来源；接口失败时用
 *  连线前的快照盖回去，图上不会留一条假线。
 */

import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { PlanEdge, PlanEdgeKind, PlanEdges } from "../../api/types";
import type { CanvasEdge } from "../../ui/mac/graph/plan-canvas";
import type { CanvasLinkReason, CanvasLinkResult } from "../../ui/mac/graph/canvas/types";
import { PlanKeys, invalidate } from "./query-keys";

/** connectEdge mutation 的最小面：只要 mutate，不把整个 UseMutationResult 拖进来。 */
export interface ConnectEdgeMutation {
  mutate: (
    edge: { from: string; to: string; kind: PlanEdgeKind },
    /** 每次调用的回调：本 hook 靠它回滚乐观更新（mutation 自己的 onError 仍会跑）。 */
    options?: { onError?: (error: Error) => void },
  ) => void;
}

export interface UsePlanQueriesOptions {
  planId: string;
  readOnly: boolean;
  /** 当前图上的边：连线前先判因，同向 / 反向已有线就不再打后端（后端会 409）。 */
  graphEdges: CanvasEdge[];
  /** 顶部提示条：文案与 timer 都归父层，这里只决定何时提示。 */
  notify: (tone: "ok" | "bad", text: string) => void;
  /** 延迟取 mutation：connectEdge 由 use-plan-mutations 产出，而那个 hook 又要本 hook
      的 refreshAll / scheduleValidate，二者在创建顺序上成环。用 getter 在调用时取值
      打破这个环——连线是事件回调，取值时 mutation 早已就绪，行为与直接引用一致。 */
  getConnectEdge: () => ConnectEdgeMutation;
  /** 提示文案里怎么称呼两端：默认就是去掉 `node:` 前缀的 uid。 */
  labelOf?: (uid: string) => string;
}

const NODE_PREFIX = "node:";

/** 端点的三种写法统一成一种：画布给 `node:N1`，旧调用点可能只给 `N1`。 */
function bareUid(uid: string) {
  return uid.startsWith(NODE_PREFIX) ? uid.slice(NODE_PREFIX.length) : uid;
}

function canvasUid(uid: string) {
  return uid.startsWith(NODE_PREFIX) ? uid : `${NODE_PREFIX}${uid}`;
}

/* 连线被拒时的文案：一句话说清「为什么」和「下一步做什么」。
   画布给的 reason 与页面自己的复核共用这张表，同一种情况不会出现两套说法。 */
const LINK_HINT: Record<Exclude<CanvasLinkReason, "ok">, (from: string, to: string) => string> = {
  self: (from) => `不能连自己：${from} 到自己的连线已忽略`,
  duplicate: (from, to) => `已存在 ${from} → ${to} 的连线，没有重复创建`,
  reverse: (from, to) => `已有反向连线 ${to} → ${from}，先删再连`,
  readonly: () => "只读画布，连线已忽略",
};

export function usePlanRefresh({
  planId,
  readOnly,
  graphEdges,
  notify,
  getConnectEdge,
  labelOf = bareUid,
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

  /* 判因：只读 > 自连 > 同向重复 > 反向重复 > 可连。
     页面判一次是必须的——画布手里的边集合可能比缓存旧一帧（刚删掉的线还在它的
     crossed 数据里），那种情况下唯一可信的是当前渲染用的这份 graphEdges。 */
  function classify(from: string, to: string): CanvasLinkReason {
    if (readOnly) return "readonly";
    const fromUid = canvasUid(from);
    const toUid = canvasUid(to);
    if (fromUid === toUid) return "self";
    if (graphEdges.some((edge) => edge.from === fromUid && edge.to === toUid)) return "duplicate";
    if (graphEdges.some((edge) => edge.from === toUid && edge.to === fromUid)) return "reverse";
    return "ok";
  }

  /* 乐观上图：先把线放进 ["plan-edges", planId]，接口失败再用快照盖回去。 */
  function submitLink(from: string, to: string) {
    const fromNode = bareUid(from);
    const toNode = bareUid(to);
    const key = PlanKeys.edges(planId);
    const before = client.getQueryData<PlanEdges>(key);
    if (before) {
      const seen = before.items.some(
        (item) => item.from_node === fromNode && item.to_node === toNode && item.kind === "flow",
      );
      if (!seen) {
        /* label / condition 由后端编译时补，乐观这条先留空：
           空 label 不会画药丸，图上先只有一根线，不与真实数据打架。 */
        const optimistic: PlanEdge = {
          from_node: fromNode,
          to_node: toNode,
          kind: "flow",
          label: "",
          condition: "",
          order_index: 0,
        };
        client.setQueryData<PlanEdges>(key, {
          ...before,
          total: before.total + 1,
          items: [...before.items, optimistic],
        });
      }
    }
    getConnectEdge().mutate(
      { from: fromNode, to: toNode, kind: "flow" },
      {
        onError: () => {
          /* 回滚只认「连线前」那份快照：失败时把这条幽灵线抹掉，别留在图上骗人。
             没有快照说明缓存本来就没加载，不需要动。 */
          if (before) client.setQueryData<PlanEdges>(key, before);
        },
      },
    );
  }

  /* 画布的新入口：带 ok / reason。只有 ok 才写库，其余只出提示、不碰后端。 */
  function onLinkResult(result: CanvasLinkResult) {
    const { from, to } = result;
    /* 画布报「不行」就以它的为准（它刚看过实时几何与缓存）；
       画布报 ok 仍要在页面复核一次，防的就是上面说的旧一帧。 */
    const reason = result.reason === "ok" ? classify(from, to) : result.reason;
    if (reason === "ok") {
      submitLink(from, to);
      return;
    }
    notify("bad", LINK_HINT[reason](labelOf(from), labelOf(to)));
  }

  /** @deprecated 画布已改走 onLinkResult（带 reason 与 ok）；这个壳只为 RunPage 等
      还没升级的调用点保留，内部转成同一份 CanvasLinkResult，文案与判因完全一致。 */
  function connectNodes(from: string, to: string) {
    const reason = classify(from, to);
    onLinkResult({ from, to, ok: reason === "ok", reason });
  }

  return { refreshAll, scheduleValidate, connectNodes, onLinkResult };
}
