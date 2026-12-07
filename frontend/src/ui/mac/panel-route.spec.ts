import { describe, expect, it } from "vitest";

import { activePanel } from "./nav";
import { isPanelKey, legacyPanelPath } from "./panel-route";

/**
 * P3-3 前端收敛的地址契约：旧地址只做兼容入口，一律折成画布上的 `?panel=`；
 * 侧栏高亮跟着「打开的是哪块面板」走，组会的三级（列表 / 详情 / 新建）共用一格。
 */
describe("legacyPanelPath", () => {
  it("把旧的顶层页面折成对应面板", () => {
    expect(legacyPanelPath("/plans")).toBe("/?panel=plans");
    expect(legacyPanelPath("/runs")).toBe("/?panel=runs");
    expect(legacyPanelPath("/group")).toBe("/?panel=groups");
    expect(legacyPanelPath("/group/new")).toBe("/?panel=group-new");
    expect(legacyPanelPath("/providers")).toBe("/?panel=providers");
    expect(legacyPanelPath("/templates")).toBe("/?panel=roles");
    expect(legacyPanelPath("/node-types")).toBe("/?panel=node-types");
    expect(legacyPanelPath("/analytics")).toBe("/?panel=analytics");
    expect(legacyPanelPath("/settings")).toBe("/?panel=storage");
  });

  it("组会详情把 run_id 带进 ?id=，段不占地址", () => {
    expect(legacyPanelPath("/group/run-42")).toBe("/?panel=group&id=run-42");
    expect(legacyPanelPath("/group/run-42/discussion")).toBe("/?panel=group&id=run-42");
  });

  it("尾斜杠先归一，陌生路径回画布", () => {
    expect(legacyPanelPath("/providers/")).toBe("/?panel=providers");
    expect(legacyPanelPath("/nowhere")).toBe("/");
    expect(legacyPanelPath("/")).toBe("/");
    expect(legacyPanelPath("")).toBe("/");
  });
});

describe("activePanel", () => {
  it("面板开着就高亮自己，组会三级归到一格", () => {
    expect(activePanel("/", "providers")).toBe("providers");
    expect(activePanel("/", "group-new")).toBe("groups");
    expect(activePanel("/", "group")).toBe("groups");
    expect(activePanel("/", "groups")).toBe("groups");
  });

  it("没开面板时按地址落到画布或检查器", () => {
    expect(activePanel("/", null)).toBe("plans");
    expect(activePanel("/plans/p1", null)).toBe("plans");
    expect(activePanel("/runs/r1", null)).toBe("runs");
    expect(activePanel("/nowhere", null)).toBeNull();
  });
});

describe("isPanelKey", () => {
  it("只认登记过的面板，其余当真值属于未知参数", () => {
    expect(isPanelKey("plans")).toBe(true);
    expect(isPanelKey("group-new")).toBe(true);
    expect(isPanelKey("settings")).toBe(false);
    expect(isPanelKey(null)).toBe(false);
  });
});
