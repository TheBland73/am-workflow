/** 键表与失效函数的用例。
 *
 *  这两个东西决定「改完一个节点，到底哪些缓存会重取」。键名写错就静默不刷新——
 *  页面上表现为"数据不更新"，而 TS 完全看不出来，所以只能靠用例钉住字面量。
 */

import { describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { PlanKeys, invalidate } from "./query-keys";

describe("PlanKeys", () => {
  it("精确键带 id，前缀键不带", () => {
    expect(PlanKeys.plan("p1")).toEqual(["plan", "p1"]);
    expect(PlanKeys.plans()).toEqual(["plans"]);
    expect(PlanKeys.phasesAll()).toEqual(["plan-phases"]);
    expect(PlanKeys.phases("p1")).toEqual(["plan-phases", "p1"]);
    expect(PlanKeys.nodes("p1")).toEqual(["plan-nodes", "p1"]);
    expect(PlanKeys.edges("p1")).toEqual(["plan-edges", "p1"]);
    expect(PlanKeys.activityAll()).toEqual(["plan-activity"]);
    expect(PlanKeys.snapshots("p1")).toEqual(["plan-snapshots", "p1"]);
    expect(PlanKeys.taskVersions("p1")).toEqual(["task-versions", "p1"]);
  });

  it("节点角色键是三段：[前缀, 计划, 节点]", () => {
    expect(PlanKeys.nodeRole("p1", "N3")).toEqual(["plan-node-role", "p1", "N3"]);
  });

  it("前缀键是精确键的前缀（react-query 按前缀匹配）", () => {
    const cases: ReadonlyArray<readonly [readonly unknown[], readonly unknown[]]> = [
      [PlanKeys.phasesAll(), PlanKeys.phases("p1")],
      [PlanKeys.phasesAll(), PlanKeys.phasesAll()],
    ];
    for (const [prefix, exact] of cases) {
      expect(exact.slice(0, prefix.length)).toEqual([...prefix]);
    }
  });
});

describe("invalidate", () => {
  it("逐条失效，入参顺序即发送顺序", () => {
    const client = new QueryClient();
    const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);

    invalidate(client, PlanKeys.plan("p1"), PlanKeys.nodes("p1"), PlanKeys.plans());

    expect(spy).toHaveBeenCalledTimes(3);
    expect(spy.mock.calls.map((call) => call[0]?.queryKey)).toEqual([
      ["plan", "p1"],
      ["plan-nodes", "p1"],
      ["plans"],
    ]);
  });

  it("不 await：调用即返回，不等 Promise 落地", () => {
    const client = new QueryClient();
    const pending = new Promise<void>(() => {});
    vi.spyOn(client, "invalidateQueries").mockReturnValue(pending);

    expect(() => invalidate(client, PlanKeys.plans())).not.toThrow();
  });

  it("空入参不发任何请求", () => {
    const client = new QueryClient();
    const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);

    invalidate(client);

    expect(spy).not.toHaveBeenCalled();
  });
});
