import { describe, expect, it } from "vitest";

import { activePanel } from "./nav";
import { isPanelKey, legacyPanelPath } from "./panel-route";

/**
 * P3-3 前端收敛的地址契约：旧地址只做兼容入口，一律折成画布上的 `?panel=`；
 * 侧栏高亮跟着「打开的是哪块面板」走。组会已随 D6 下线，旧 `/group*` 路径回画布。
 */
describe("legacyPanelPath", () => {
  it("把旧的顶层页面折成对应面板", () => {
    expect(legacyPanelPath("/plans")).toBe("/?panel=plans");
    expect(legacyPanelPath("/runs")).toBe("/?panel=runs");
    expect(legacyPanelPath("/group")).toBe("/");
    expect(legacyPanelPath("/providers")).toBe("/?panel=providers");
    expect(legacyPanelPath("/templates")).toBe("/?panel=roles");
    expect(legacyPanelPath("/node-types")).toBe("/?panel=node-types");
    expect(legacyPanelPath("/analytics")).toBe("/?panel=analytics");
    expect(legacyPanelPath("/settings")).toBe("/?panel=storage");
  });

  it("旧的组会路径不再有面板：一律回画布（D6，讨论是运行里的节点）", () => {
    expect(legacyPanelPath("/group/run-42")).toBe("/");
    expect(legacyPanelPath("/group/run-42/discussion")).toBe("/");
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
    expect(isPanelKey("settings")).toBe(false);
    expect(isPanelKey(null)).toBe(false);
  });
});
