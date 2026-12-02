/** `pages/plan/derive.ts` 的纯函数：进度、运行节点数、预算边界、指纹与布局合并。
 *
 *  这些都是页面里「输入 → 视图模型」的计算，原来埋在 useMemo 里没法单测；
 *  钉住边界，才敢让页面只留一行调用。
 */

import { describe, expect, it } from "vitest";

import type { PlanValidationError } from "../../api/types";
import type { GraphColumn, GraphTask } from "./columns";
import { LAYOUT_STAMP_KEY, LAYOUT_VERSION } from "./format";
import {
  budgetValid,
  errorMessage,
  errorUidSet,
  mergeLayout,
  pendingGateHint,
  progressOf,
  runNodeCount,
  taskFingerprintOf,
} from "./derive";

const task = (uid: string, tone: GraphTask["tone"]): GraphTask => ({
  uid,
  title: uid,
  role: "dev",
  effort: "M",
  priority: "P1",
  deps: [],
  critical: false,
  tone,
});

const column = (key: string, tasks: GraphTask[]): GraphColumn => ({
  key,
  index: 0,
  title: key,
  tasks,
});

describe("progressOf", () => {
  it("没有任务时进度是 0，不除零", () => {
    expect(progressOf([])).toEqual({ doneCount: 0, total: 0, donePct: 0 });
  });

  it("只把 tone 为 ok 的任务算完成，跨列汇总", () => {
    const columns = [column("a", [task("t1", "ok"), task("t2", "bad")]), column("b", [task("t3", "ok")])];
    expect(progressOf(columns)).toEqual({ doneCount: 2, total: 3, donePct: 67 });
  });
});

describe("runNodeCount", () => {
  it("每条任务一个 dev 节点，外加计划节点", () => {
    expect(runNodeCount(0, false, false)).toBe(1);
    expect(runNodeCount(5, false, false)).toBe(6);
  });

  it("两个门各算一个节点", () => {
    expect(runNodeCount(5, true, true)).toBe(8);
  });
});

describe("budgetValid", () => {
  it("10k 到 20M 是闭区间", () => {
    expect(budgetValid(10_000)).toBe(true);
    expect(budgetValid(20_000_000)).toBe(true);
  });

  it("越界与小数值都不算", () => {
    expect(budgetValid(9_999)).toBe(false);
    expect(budgetValid(20_000_001)).toBe(false);
    expect(budgetValid(0)).toBe(false);
  });
});

describe("taskFingerprintOf", () => {
  it("标题或依赖变了指纹就变", () => {
    const base = [{ task_uid: "t1", title: "A", deps: ["x"] }];
    const renamed = [{ task_uid: "t1", title: "B", deps: ["x"] }];
    const rewired = [{ task_uid: "t1", title: "A", deps: ["y"] }];
    expect(taskFingerprintOf(base)).not.toBe(taskFingerprintOf(renamed));
    expect(taskFingerprintOf(base)).not.toBe(taskFingerprintOf(rewired));
  });

  it("空列表给出空串", () => {
    expect(taskFingerprintOf([])).toBe("");
  });
});

describe("errorUidSet / errorMessage", () => {
  it("只收带 task_uid 的校验错误", () => {
    const errors: PlanValidationError[] = [
      { code: "missing_acceptance", message: "缺验收", task_uid: "t1" },
      { code: "empty_phase", message: "计划级问题", task_uid: null },
    ];
    expect([...errorUidSet(errors)]).toEqual(["t1"]);
  });

  it("非 Error 的查询错误按「没有」处理", () => {
    expect(errorMessage(new Error("boom"))).toBe("boom");
    expect(errorMessage(null)).toBe(null);
    expect(errorMessage("boom")).toBe(null);
  });
});

describe("mergeLayout", () => {
  it("没有版本标记的老布局一律丢掉", () => {
    expect(mergeLayout({ t1: { x: 1, y: 2 } }, {})).toEqual({});
  });

  it("草稿覆盖在服务端坐标之上，标记键不外泄", () => {
    const saved = { t1: { x: 1, y: 2 }, [LAYOUT_STAMP_KEY]: { x: LAYOUT_VERSION, y: 0 } };
    expect(mergeLayout(saved, { t2: { x: 9, y: 9 } })).toEqual({
      t1: { x: 1, y: 2 },
      t2: { x: 9, y: 9 },
    });
  });
});

describe("pendingGateHint", () => {
  const node = { id: 7 };

  it("只认当前节点上 pending 的门", () => {
    const gates = [
      { node_id: 7, status: "approved", title: "已过", description: null },
      { node_id: 7, status: "pending", title: "等你确认", description: null },
      { node_id: 8, status: "pending", title: "别的节点", description: null },
    ];
    expect(pendingGateHint(gates, node)).toBe("等你确认");
  });

  it("门没有标题时退回说明，再没有就是 null", () => {
    expect(pendingGateHint([{ node_id: 7, status: "pending", title: null, description: "说明" }], node)).toBe("说明");
    expect(pendingGateHint([{ node_id: 7, status: "pending", title: null, description: null }], node)).toBe(null);
    expect(pendingGateHint(undefined, node)).toBe(null);
  });
});
