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

describe("connectNodes", () => {
  it("只读时连不动", () => {
    const { view, mutate, notify } = setup({ readOnly: true });

    view.result.current.connectNodes("node:N1", "node:N2");

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).not.toHaveBeenCalled();
  });

  it("自己连自己不动作", () => {
    const { view, mutate } = setup();

    view.result.current.connectNodes("node:N1", "node:N1");

    expect(mutate).not.toHaveBeenCalled();
  });

  it("去掉 node: 前缀后按 flow 落库", () => {
    const { view, mutate } = setup();

    view.result.current.connectNodes("node:N1", "node:N2");

    expect(mutate).toHaveBeenCalledWith({ from: "N1", to: "N2", kind: "flow" });
  });

  it("同一对节点已有连线时只提示，不打后端", () => {
    const { view, mutate, notify } = setup({
      graphEdges: [{ id: "e1", from: "node:N1", to: "node:N2", kind: "flow" } as never],
    });

    view.result.current.connectNodes("node:N1", "node:N2");

    expect(mutate).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("bad", "N1 → N2 已经有连线了");
  });

  it("另一对节点可以连", () => {
    const { view, mutate } = setup({
      graphEdges: [{ id: "e1", from: "node:N1", to: "node:N2", kind: "flow" } as never],
    });

    view.result.current.connectNodes("node:N2", "node:N1");

    expect(mutate).toHaveBeenCalledWith({ from: "N2", to: "N1", kind: "flow" });
  });
});
