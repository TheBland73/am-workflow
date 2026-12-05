/** `usePlanRefresh` 的用例：全量失效顺序、400ms 防抖、卸载撤销、连线查重。
 *
 *  这三件事原本挤在 PlanPage.tsx 里，共享一个 `validateTimer` ref。搬进 hook 后
 *  生命周期成了局部事实——用例要钉的正是这条：卸载之后不能再有一次
 *  `api.validatePlan`，也不能再落到已卸载的页面上 setState。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { createElement } from "react";

const hoisted = vi.hoisted(() => ({ validatePlan: vi.fn() }));

vi.mock("../../api/client", () => ({ api: { validatePlan: hoisted.validatePlan } }));

import { usePlanRefresh } from "./use-plan-queries";
import { PlanKeys } from "./query-keys";

function wrapper(client: QueryClient) {
  return ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
}

function setup(overrides: Partial<Parameters<typeof usePlanRefresh>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidateSpy = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
  const notify = vi.fn();
  const mutate = vi.fn();
  const options = {
    planId: "p1",
    readOnly: false,
    graphEdges: [],
    notify,
    getConnectEdge: () => ({ mutate }),
    ...overrides,
  };
  const view = renderHook(() => usePlanRefresh(options), { wrapper: wrapper(client) });
  return { view, client, invalidateSpy, notify, mutate };
}

beforeEach(() => {
  hoisted.validatePlan.mockReset().mockResolvedValue({});
});

afterEach(() => {
  vi.useRealTimers();
});

describe("refreshAll", () => {
  it("按固定顺序失效七条键", () => {
    const { view, invalidateSpy } = setup();

    view.result.current.refreshAll();

    expect(invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)).toEqual([
      PlanKeys.plan("p1"),
      PlanKeys.phasesAll(),
      PlanKeys.nodes("p1"),
      PlanKeys.activityAll(),
      PlanKeys.snapshots("p1"),
      PlanKeys.edges("p1"),
      PlanKeys.plans(),
    ]);
  });
});

describe("scheduleValidate", () => {
  it("400ms 内连续调用只发一次校验", async () => {
    vi.useFakeTimers();
    const { view } = setup();

    view.result.current.scheduleValidate();
    await vi.advanceTimersByTimeAsync(100);
    view.result.current.scheduleValidate();
    await vi.advanceTimersByTimeAsync(100);
    view.result.current.scheduleValidate();
    await vi.advanceTimersByTimeAsync(399);

    expect(hoisted.validatePlan).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(hoisted.validatePlan).toHaveBeenCalledTimes(1);
    expect(hoisted.validatePlan).toHaveBeenCalledWith("p1");
  });

  it("成功后失效 plan / phasesAll / activityAll 三条", async () => {
    vi.useFakeTimers();
    const { view, invalidateSpy } = setup();

    view.result.current.scheduleValidate();
    await vi.advanceTimersByTimeAsync(400);
    await vi.waitFor(() => expect(invalidateSpy).toHaveBeenCalledTimes(3));

    expect(invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)).toEqual([
      PlanKeys.plan("p1"),
      PlanKeys.phasesAll(),
      PlanKeys.activityAll(),
    ]);
  });

  it("失败走 notify(bad)，不失效任何键", async () => {
    vi.useFakeTimers();
    hoisted.validatePlan.mockRejectedValue(new Error("校验接口 500"));
    const { view, invalidateSpy, notify } = setup();

    view.result.current.scheduleValidate();
    await vi.advanceTimersByTimeAsync(400);
    await vi.waitFor(() => expect(notify).toHaveBeenCalledWith("bad", "校验接口 500"));

    expect(invalidateSpy).not.toHaveBeenCalled();
  });

  it("卸载后 pending 的那次校验不再发出", async () => {
    vi.useFakeTimers();
    const { view } = setup();

    view.result.current.scheduleValidate();
    view.unmount();
    await vi.advanceTimersByTimeAsync(1000);

    expect(hoisted.validatePlan).not.toHaveBeenCalled();
  });
});

describe("onLinkResult", () => {
  it("ok：先把线写进缓存再打接口", () => {
    const { view, client, mutate } = setup();
    client.setQueryData(["plan-edges", "p1"], {
      plan_id: "p1",
      total: 1,
      items: [{ from_node: "N0", to_node: "N1", kind: "flow", label: "", condition: "", order_index: 0 }],
    });

    view.result.current.onLinkResult({ from: "node:N1", to: "node:N2", ok: true, reason: "ok" });

    const edges = client.getQueryData<{ total: number; items: { from_node: string; to_node: string }[] }>(
      ["plan-edges", "p1"],
    );
    expect(edges?.total).toBe(2);
    expect(edges?.items.map((item) => [item.from_node, item.to_node])).toEqual([
      ["N0", "N1"],
      ["N1", "N2"],
    ]);
    expect(mutate.mock.calls[0][0]).toEqual({ from: "N1", to: "N2", kind: "flow" });
  });

  it("接口报错时把乐观那条抹掉", () => {
    const { view, client, mutate } = setup();
    const before = {
      plan_id: "p1",
      total: 1,
      items: [{ from_node: "N0", to_node: "N1", kind: "flow", label: "", condition: "", order_index: 0 }],
    };
    client.setQueryData(["plan-edges", "p1"], before);

    view.result.current.onLinkResult({ from: "node:N1", to: "node:N2", ok: true, reason: "ok" });
    const options = mutate.mock.calls[0][1] as { onError?: () => void };
    options.onError?.();

    expect(client.getQueryData(["plan-edges", "p1"])).toEqual(before);
  });

  it("缓存里已经有同向的线就不再塞第二条", () => {
    const { view, client, mutate } = setup();
    client.setQueryData(["plan-edges", "p1"], {
      plan_id: "p1",
      total: 1,
      items: [{ from_node: "N1", to_node: "N2", kind: "flow", label: "", condition: "", order_index: 0 }],
    });

    view.result.current.onLinkResult({ from: "node:N1", to: "node:N2", ok: true, reason: "ok" });

    const edges = client.getQueryData<{ total: number }>(["plan-edges", "p1"]);
    expect(edges?.total).toBe(1);
  });

  it("画布报的 reason 直接落到提示条，不打后端", () => {
    const { view, mutate, notify } = setup();

    view.result.current.onLinkResult({ from: "node:N1", to: "node:N2", ok: false, reason: "reverse" });

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "已有反向连线 N2 → N1，先删再连");
  });

  it("画布说 ok、但页面图里已有反向线：以页面复核为准", () => {
    const { view, mutate, notify } = setup({
      graphEdges: [{ id: "e1", from: "node:N2", to: "node:N1", kind: "flow" } as never],
    });

    view.result.current.onLinkResult({ from: "node:N1", to: "node:N2", ok: true, reason: "ok" });

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "已有反向连线 N2 → N1，先删再连");
  });
});

describe("connectNodes（deprecated 兼容壳）", () => {
  it("只读时只出只读提示，不打后端", () => {
    const { view, mutate, notify } = setup({ readOnly: true });

    view.result.current.connectNodes("node:N1", "node:N2");

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "只读画布，连线已忽略");
  });

  it("自己连自己只提示，不打后端", () => {
    const { view, mutate, notify } = setup();

    view.result.current.connectNodes("node:N1", "node:N1");

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "不能连自己：N1 到自己的连线已忽略");
  });

  it("去掉 node: 前缀后按 flow 落库", () => {
    const { view, mutate } = setup();

    view.result.current.connectNodes("node:N1", "node:N2");

    expect(mutate.mock.calls[0][0]).toEqual({ from: "N1", to: "N2", kind: "flow" });
  });

  it("同一对节点已有连线时只提示，不打后端", () => {
    const { view, mutate, notify } = setup({
      graphEdges: [{ id: "e1", from: "node:N1", to: "node:N2", kind: "flow" } as never],
    });

    view.result.current.connectNodes("node:N1", "node:N2");

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "已存在 N1 → N2 的连线，没有重复创建");
  });

  it("反向已有线时挡住，并说清先删哪根", () => {
    const { view, mutate, notify } = setup({
      graphEdges: [{ id: "e1", from: "node:N1", to: "node:N2", kind: "flow" } as never],
    });

    view.result.current.connectNodes("node:N2", "node:N1");

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "已有反向连线 N1 → N2，先删再连");
  });
});
