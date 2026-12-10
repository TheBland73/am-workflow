/** 计划页的真实浏览器 e2e：侧栏、列表、搜索、筛选、选中详情与新建弹层。
 *
 * 后端接口在浏览器侧用固定夹具拦截（`page.route`），所以用例不依赖数据库、
 * 端口或模型供应商；驱动的是真实 React 应用、路由与 DOM 事件。
 * 纯函数与组件级用例仍在 `frontend/src` 下的 vitest 里，不在这里重复。 */

import { expect, test, type Page } from "@playwright/test";

const PLANS = [
  {
    id: "PLAN-001",
    product_name: "待办清单",
    source_type: "text",
    status: "valid",
    error: null,
    run_id: null,
    task_count: 12,
    metrics: { wave_count: 3, max_parallel: 4, critical_path_tasks: 2, critical_path_points: 5, total_points: 13 },
    updated_at: "2026-12-01T10:00:00Z",
  },
  {
    id: "PLAN-002",
    product_name: "数据看板",
    source_type: "upload",
    status: "archived",
    error: null,
    run_id: null,
    task_count: 7,
    metrics: { wave_count: 2, max_parallel: 2, critical_path_tasks: 1, critical_path_points: 3, total_points: 6 },
    updated_at: "2026-12-02T10:00:00Z",
  },
];

const TEAM = [
  {
    team_id: "team-1",
    plan_id: "PLAN-001",
    name: "默认团队",
    strategy: "manual",
    assignment_count: 3,
    judge_nodes: 1,
    distinct_models: 2,
    score: 80,
    ok: true,
  },
];

function json(body: unknown, status = 200) {
  return { status, contentType: "application/json", body: JSON.stringify(body) };
}

async function stubBackend(page: Page) {
  await page.route("**/__gw/**", (route) => route.fulfill({ status: 204 }));
  // 用 pathname 判定，不能用 `**/api/**`：它会把 `/src/api/client/*.ts`
  // 这些 Vite 模块也拦下来，页面直接白屏。
  await page.route((url) => url.pathname.startsWith("/api/"), async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, "");

    if (request.method() === "GET" && path === "/plans") {
      return route.fulfill(json({ items: PLANS }));
    }
    if (request.method() === "GET" && path === "/team/summaries") {
      return route.fulfill(json({ items: TEAM }));
    }
    if (request.method() === "GET" && /^\/plans\/[^/]+\/snapshots$/.test(path)) {
      return route.fulfill(json({ items: [] }));
    }
    if (request.method() === "POST" && path === "/plans") {
      return route.fulfill(json({ plan: { id: "PLAN-003" } }, 201));
    }
    return route.fulfill({ status: 204 });
  });
}

test.beforeEach(async ({ page }) => {
  await stubBackend(page);
});

test("侧栏与计划列表在真实浏览器里渲染", async ({ page }) => {
  await page.goto("/plans");

  await expect(page.getByRole("heading", { name: "计划", exact: true })).toBeVisible();
  const rail = page.getByRole("complementary", { name: "侧栏" });
  await expect(rail.getByRole("link", { name: /组会/ })).toBeVisible();
  await expect(rail.getByRole("link", { name: /编排/ })).toBeVisible();

  await expect(page.getByRole("option", { name: /PLAN-001/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /PLAN-002/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /PLAN-001/ })).toContainText("已校验");
  await expect(page.getByRole("option", { name: /PLAN-002/ })).toContainText("已归档");
});

test("搜索与状态筛选是真实的浏览器交互", async ({ page }) => {
  await page.goto("/plans");
  const search = page.getByRole("textbox", { name: "搜索产品、编号、状态" });

  await search.fill("看板");
  await expect(page.getByRole("option", { name: /PLAN-002/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /PLAN-001/ })).toHaveCount(0);

  await search.fill("");
  await expect(page.getByRole("option", { name: /PLAN-001/ })).toBeVisible();

  await page.getByRole("tab", { name: "已归档" }).click();
  await expect(page.getByRole("option", { name: /PLAN-002/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /PLAN-001/ })).toHaveCount(0);

  await page.getByRole("tab", { name: "全部" }).click();
  await expect(page.getByRole("option", { name: /PLAN-001/ })).toBeVisible();
});

test("选中行更新检查器，新建计划弹层可开可关", async ({ page }) => {
  await page.goto("/plans");
  const inspector = page.locator(".mc-inspector");

  await expect(inspector).toContainText("数据看板");
  await page.getByRole("option", { name: /PLAN-001/ }).click();
  await expect(inspector).toContainText("待办清单");
  await expect(inspector).toContainText("PLAN-001 · 粘贴 · 已校验");

  await page.getByRole("button", { name: "新建计划" }).click();
  const dialog = page.getByRole("dialog", { name: "新建计划" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByPlaceholder("例如：团队周报机器人")).toBeVisible();

  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});
