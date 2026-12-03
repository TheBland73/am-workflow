/** 计划生成流：SSE 的 token 累积、逐帧提交、结束后的编译与失效。
 *
 *  为什么搬出页面：这是页面里唯一「有副作用生命周期」的一段——订阅、rAF 合并、
 *  effect 卸载都要自己收尾，和「取数/画图/装 JSX」不是一类东西。搬出来后
 *  PlanPage 的 effect 只剩两个：选中兜底与 noteTimer 清理。
 *
 *  红线（与工单一致）：
 *  - 失败分支仍然直写 `setNote`，不走父层 notify：notify 会挂 6 秒自动清除，
 *    而「生成失败」要一直留在页面顶部直到用户处理。这条刻意保留。
 *  - `resetGenText` 由父层传给 mutations（取消/生成成功后清屏），所以必须导出。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api, subscribePlan } from "../../api/client";
import type { Note } from "./note";
import { PlanKeys, invalidate } from "./query-keys";

export interface UsePlanStreamOptions {
  planId: string;
  /** 直写提示的唯一入口：父层的 setNote（不带自动清除）。 */
  setNote: (note: Note | null) => void;
}

export function usePlanStream({ planId, setNote }: UsePlanStreamOptions) {
  const client = useQueryClient();
  const [genText, setGenText] = useState("");
  const streamRef = useRef<HTMLPreElement | null>(null);
  const genBufRef = useRef("");
  const genFlushRef = useRef<number | null>(null);

  /* 一帧只提交一次：把 ref 里的全文交给 state，滚动 effect 依旧跟着 genText 走。 */
  const flushGenText = useCallback(() => {
    genFlushRef.current = null;
    setGenText(genBufRef.current);
  }, []);

  /* 清空要连待提交的帧一起撤掉，否则取消后还会有一帧把旧尾巴补回来。 */
  const resetGenText = useCallback(() => {
    if (genFlushRef.current !== null) {
      window.cancelAnimationFrame(genFlushRef.current);
      genFlushRef.current = null;
    }
    genBufRef.current = "";
    setGenText("");
  }, []);

  useEffect(() => subscribePlan(planId, (event) => {
    if (event.type === "plan_token") {
      const chunk = typeof event.payload.token === "string" ? event.payload.token : "";
      if (chunk) {
        genBufRef.current += chunk;
        if (genFlushRef.current === null) {
          genFlushRef.current = window.requestAnimationFrame(flushGenText);
        }
      }
      return;
    }
    if (event.type === "plan_generated") {
      resetGenText();
      /* 生成结束就顺手编译一次图：节点与「非串行」的边（扇出 / 汇合 / 返工 / 驳回）
         都是编译产出的，不编译就只有依赖推导出来的直线。失败不挡生成结果。 */
      void api
        .compilePlan(planId, { force: true })
        .then(() => {
          invalidate(client, PlanKeys.nodes(planId), PlanKeys.edges(planId));
        })
        .catch(() => undefined);
      invalidate(client, PlanKeys.plan(planId), PlanKeys.plans());
      return;
    }
    resetGenText();
    setNote({ tone: "bad", text: "生成失败，查看计划错误信息" });
    invalidate(client, PlanKeys.plan(planId));
  }), [planId, setNote, flushGenText, resetGenText]);

  useEffect(() => {
    const node = streamRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [genText]);

  /* 离场时撤掉未提交的帧，否则回调落在已卸载组件上。 */
  useEffect(() => () => {
    if (genFlushRef.current !== null) window.cancelAnimationFrame(genFlushRef.current);
  }, []);

  return { genText, streamRef, resetGenText };
}

export type PlanStream = ReturnType<typeof usePlanStream>;
