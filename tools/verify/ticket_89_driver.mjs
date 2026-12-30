/**
 * #89 独立浏览器验收驱动：只走真实 Chromium 输入（鼠标/键盘）与可访问 DOM。
 * 输入：SE89_CDP_CONFIG 指向 { wsUrl, harnessUrl }。输出：@@V89_JSON_BEGIN@@ ... @@V89_JSON_END@@。
 */
import fs from "node:fs";

const cfg = JSON.parse(fs.readFileSync(process.env.SE89_CDP_CONFIG, "utf8"));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const out = {
  driverError: null,
  checks: [],
  exceptions: [],
  consoleErrors: [],
  evidence: {},
  browser: {},
};
const format = (value) => {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return text.length > 4500 ? `${text.slice(0, 4500)}…` : text;
};
function check(name, ok, detail = "") {
  out.checks.push({ name, ok: Boolean(ok), detail: format(detail) });
}
async function step(name, fn) {
  try {
    await fn();
  } catch (error) {
    check(name, false, `STEP ERROR: ${error?.stack || String(error)}`);
  }
}

const ws = new WebSocket(cfg.wsUrl);
await new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error("CDP WebSocket open timeout")), 15000);
  ws.addEventListener("open", () => { clearTimeout(timer); resolve(); });
  ws.addEventListener("error", () => { clearTimeout(timer); reject(new Error("CDP WebSocket error")); });
});
let seq = 0;
const pending = new Map();
ws.addEventListener("message", (event) => {
  let msg;
  try { msg = JSON.parse(String(event.data)); } catch (_) { return; }
  if (msg.id) {
    const p = pending.get(msg.id);
    if (!p) return;
    pending.delete(msg.id);
    p.clear();
    if (msg.error) p.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
    else p.resolve(msg.result || {});
    return;
  }
  if (msg.method === "Runtime.exceptionThrown") {
    const d = msg.params?.exceptionDetails || {};
    out.exceptions.push(String(d.exception?.description || d.text || "unknown exception").slice(0, 4000));
  }
  if (msg.method === "Runtime.consoleAPICalled" && msg.params?.type === "error") {
    const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? "").join(" ");
    out.consoleErrors.push(String(text).slice(0, 2000));
  }
});
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => {
      if (pending.delete(id)) reject(new Error(`CDP timeout: ${method}`));
    }, 30000);
    pending.set(id, {
      resolve,
      reject,
      clear: () => clearTimeout(timer),
    });
    try { ws.send(JSON.stringify({ id, method, params })); }
    catch (error) { pending.delete(id); clearTimeout(timer); reject(error); }
  });
}
async function evaluate(expression) {
  const result = await send("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
    userGesture: true,
  });
  if (result.exceptionDetails) {
    const d = result.exceptionDetails;
    throw new Error(d.exception?.description || d.text || "evaluation failed");
  }
  return result.result ? result.result.value : undefined;
}
async function waitFor(expression, timeout = 12000, interval = 60) {
  const deadline = Date.now() + timeout;
  let lastError = "";
  while (Date.now() < deadline) {
    try {
      const value = await evaluate(expression);
      if (value) return value;
    } catch (error) {
      lastError = String(error?.message || error);
    }
    await sleep(interval);
  }
  throw new Error(`waitFor timeout (${timeout}ms): ${expression}; lastError=${lastError}`);
}
const q = (expr) => `window.__verify89 && (${expr})`;
const exists = (selector) => `Boolean(document.querySelector(${JSON.stringify(selector)}))`;
const noExists = (selector) => `!document.querySelector(${JSON.stringify(selector)})`;
const hostIs = (moduleId, viewId) =>
  q(`window.__verify89.hostLocation.moduleId === ${JSON.stringify(moduleId)} && window.__verify89.hostLocation.viewId === ${JSON.stringify(viewId)}`);
const viewMarker = (view) => exists(`[data-verify-view="${view}"]`);
const inspectorMarker = (name) => exists(`[data-verify-inspector="${name}"]`);

async function getPoint(expr) {
  const info = await evaluate(`(() => {
    const el = ${expr};
    if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "center" });
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return {
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
      width: rect.width,
      height: rect.height,
      text: (el.innerText || el.getAttribute("aria-label") || "").trim().slice(0, 240),
      visible: rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden",
    };
  })()`);
  if (!info || !info.visible) throw new Error(`element missing or not visible: ${expr} => ${JSON.stringify(info)}`);
  if (info.x < 0 || info.y < 0 || info.x > 2000 || info.y > 1400) throw new Error(`element outside viewport: ${expr} => ${JSON.stringify(info)}`);
  return info;
}
async function clickPoint(x, y) {
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", pointerType: "mouse" });
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1, pointerType: "mouse" });
  await sleep(25);
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount: 1, pointerType: "mouse" });
  await sleep(50);
}
async function clickExpr(expr) {
  const point = await getPoint(expr);
  await clickPoint(point.x, point.y);
  return point;
}
async function clickSelector(selector) {
  return await clickExpr(`document.querySelector(${JSON.stringify(selector)})`);
}
function navButtonExpr(label) {
  return `(() => {
    const aside = document.querySelector('aside[aria-label="侧栏"]');
    if (!aside) return null;
    const wanted = ${JSON.stringify(label)};
    return [...aside.querySelectorAll('nav button')].find((button) => ((button.getAttribute('aria-label') || button.innerText || '').trim() === wanted)) || null;
  })()`;
}
async function clickNav(label) {
  return await clickExpr(navButtonExpr(label));
}
async function clickAction(action) {
  return await clickExpr(`document.querySelector('[data-verify-action=${JSON.stringify(action)}]')`);
}
async function pressKey(key, code, vk, modifiers = 0) {
  const base = { key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers };
  await send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...base });
  await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
  await sleep(80);
}
async function pressCtrlK() {
  await pressKey("k", "KeyK", 75, 2);
  await waitFor(exists('[role="dialog"]'));
}
async function pressEscape() {
  await pressKey("Escape", "Escape", 27, 0);
}
async function insertText(text) {
  await send("Input.insertText", { text });
  await sleep(120);
}
async function optionTexts() {
  return await evaluate(`(() => [...document.querySelectorAll('[role="dialog"] [role="option"]')].map((el) => (el.innerText || '').trim()))()`);
}
const ALL_TITLES = ["发布检查通知", "跳转到偏好设置", "快捷操作通知", "刷新素材索引", "清理素材缓存", "保存偏好设置", "受限操作"];
function optionTitle(text) {
  const firstLine = text.split(/\r?\n/).map((s) => s.trim()).find(Boolean) || text;
  return ALL_TITLES.find((title) => firstLine === title) || ALL_TITLES.find((title) => text.startsWith(title)) || firstLine.slice(0, 80);
}
async function optionTitles() {
  return (await optionTexts()).map(optionTitle);
}
async function clickFirstOption() {
  return await clickExpr(`document.querySelector('[role="dialog"] [role="option"]')`);
}
function toastCloseExpr(index) {
  return `(() => {
    const buttons = [...document.querySelectorAll('article button[aria-label^="关闭通知"]')].filter((button) => {
      const style = getComputedStyle(button);
      const rect = button.getBoundingClientRect();
      return style.display !== "none" && style.visibility !== "hidden" && rect.width > 0 && rect.height > 0;
    });
    return buttons[${index}] || null;
  })()`;
}
async function toastInfos() {
  return await evaluate(`(() => [...document.querySelectorAll('article')].filter((article) => article.querySelector('button[aria-label^="关闭通知"]')).map((article) => {
    const rect = article.getBoundingClientRect();
    const style = getComputedStyle(article);
    return {
      title: article.querySelector('strong')?.textContent?.trim() || '',
      message: article.querySelector('p')?.textContent?.trim() || '',
      closeLabel: article.querySelector('button[aria-label^="关闭通知"]')?.getAttribute('aria-label') || '',
      rect: { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height },
      visible: rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden',
    };
  }).sort((a, b) => a.rect.top - b.rect.top))()`);
}
async function closeFirstToast() {
  await clickExpr(toastCloseExpr(0));
  await waitFor(`document.querySelectorAll('article button[aria-label^="关闭通知"]').length === 0`);
}
async function mainSnapshot() {
  return await evaluate(`(() => {
    const q = window.__verify89 || {};
    const aside = document.querySelector('aside[aria-label="侧栏"]');
    const main = document.querySelector('#se-shell-main');
    const inspector = document.querySelector('aside[aria-label="检查器"]');
    const rect = (el) => el ? { width: el.getBoundingClientRect().width, height: el.getBoundingClientRect().height, left: el.getBoundingClientRect().left, right: el.getBoundingClientRect().right } : null;
    return {
      ready: q.ready === true,
      hostLocation: q.hostLocation || null,
      activeCaps: q.activeCaps || [],
      loaders: q.loaders || null,
      navigateCalls: q.navigateCalls || [],
      runs: q.runs || {},
      main: main ? { text: (main.innerText || '').trim().slice(0, 2500), status: main.querySelector('[data-view-status]')?.getAttribute('data-view-status') || null, alert: main.querySelector('[role="alert"]')?.innerText || null } : null,
      inspector: inspector ? { text: (inspector.innerText || '').trim().slice(0, 2000), alert: inspector.querySelector('[role="alert"]')?.innerText || null } : null,
      sidebarExists: Boolean(aside),
      sidebarRect: rect(aside),
      sidebarNavButtons: aside ? aside.querySelectorAll('nav button').length : 0,
      toggle: (() => { const b = document.querySelector('button[aria-controls="se-shell-sidebar"]'); return b ? { expanded: b.getAttribute('aria-expanded'), label: b.getAttribute('aria-label') } : null; })(),
      inspectorToggle: (() => { const b = document.querySelector('button[aria-controls="se-shell-inspector"]'); return b ? { expanded: b.getAttribute('aria-expanded'), label: b.getAttribute('aria-label') } : null; })(),
      bodyText: (document.body.innerText || '').slice(0, 5000),
    };
  })()`);
}
function contextOk(snapshot, surface, action) {
  return Boolean(
    snapshot &&
      snapshot.surface === surface &&
      snapshot.action === action &&
      snapshot.location?.moduleId === "content" &&
      snapshot.location?.viewId === "studio" &&
      Array.isArray(snapshot.capabilities) &&
      snapshot.capabilities.length === 1 &&
      snapshot.capabilities[0] === "verify:alpha" &&
      snapshot.hasAlpha === true &&
      snapshot.hasMissing === false,
  );
}

try {
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  await send("Page.navigate", { url: cfg.harnessUrl });
  await waitFor(`document.readyState === "complete" && window.__verify89 && window.__verify89.ready === true`);
  await waitFor(viewMarker("studio"));
  await waitFor(hostIs("content", "studio"));
  out.browser = await evaluate(`({ userAgent: navigator.userAgent, url: location.href, title: document.title, viewport: { width: innerWidth, height: innerHeight } })`);

  await step("registry.public_api_probe", async () => {
    const result = await evaluate("window.__verify89.runRegistryChecks()");
    out.evidence.registry = result;
    if (!result || !Array.isArray(result.checks)) throw new Error(`registry probe returned ${JSON.stringify(result)}`);
    for (const row of result.checks) check(`registry.${row.name}`, row.ok, row.detail);
    check("registry.probe_overall", result.ok === true, { passed: result.checks.filter((r) => r.ok).length, total: result.checks.length });
  });

  await step("browser.initial_shell_and_builtin_modules", async () => {
    const snapshot = await mainSnapshot();
    out.evidence.initial = snapshot;
    check(
      "shell.initial_real_mount_and_lazy_studio",
      snapshot.ready &&
        snapshot.loaders.studio === 1 &&
        snapshot.loaders.quick === 0 &&
        snapshot.loaders.library === 0 &&
        snapshot.loaders.locked === 0 &&
        snapshot.loaders.settings === 0 &&
        snapshot.loaders.renderfail === 0 &&
        snapshot.loaders.loadfail === 0 &&
        snapshot.loaders.inspectfail === 0 &&
        snapshot.sidebarExists &&
        snapshot.main.text.includes("创作工作台（独立验收夹具）"),
      { ready: snapshot.ready, loaders: snapshot.loaders, main: snapshot.main?.text?.slice(0, 240) },
    );
    const contextAttrs = await evaluate(`(() => {
      const view = document.querySelector('[data-verify-view="studio"]');
      return { location: view?.querySelector('[data-verify-location]')?.getAttribute('data-verify-location'), caps: view?.querySelector('[data-verify-capabilities]')?.getAttribute('data-verify-capabilities') };
    })()`);
    check("shell.view_receives_external_location_and_caps", contextAttrs.location === "content/studio" && contextAttrs.caps === "verify:alpha", contextAttrs);
    const groups = await evaluate(`(() => [...document.querySelectorAll('aside[aria-label="侧栏"] nav section')].map((section) => ({
      heading: section.querySelector('h2')?.textContent?.trim() || '',
      buttons: [...section.querySelectorAll('button')].map((b) => (b.getAttribute('aria-label') || b.innerText || '').trim()),
    })))()`);
    const expectedGroups = [
      { heading: "运行", buttons: ["创作工作台", "快捷入口", "渲染故障"] },
      { heading: "资源库", buttons: ["素材首页", "加载故障"] },
      { heading: "设置", buttons: ["偏好设置", "检查器故障"] },
    ];
    const activeLabel = await evaluate(`document.querySelector('aside[aria-label="侧栏"] nav button[aria-current="page"]')?.getAttribute('aria-label') || ''`);
    check("shell.navigation_groups_and_stable_order", JSON.stringify(groups) === JSON.stringify(expectedGroups) && activeLabel === "创作工作台", { groups, activeLabel });
    const builtIn = await evaluate("window.__verify89.builtIn");
    check("modules.index_aggregation_empty_or_two_test_modules", builtIn.isArray && (builtIn.length === 0 || builtIn.length === 2), builtIn);
  });

  await step("browser.sidebar_switches_real_views", async () => {
    await clickNav("快捷入口");
    await waitFor(hostIs("quick", "quick"));
    await waitFor(viewMarker("quick"));
    let snapshot = await mainSnapshot();
    const activeQuick = await evaluate(`document.querySelector('aside[aria-label="侧栏"] nav button[aria-current="page"]')?.getAttribute('aria-label') || ''`);
    check("shell.nav_click_switches_lazy_view_and_active_state", snapshot.loaders.quick === 1 && snapshot.loaders.studio === 1 && snapshot.main.text.includes("快捷入口（独立验收夹具）") && activeQuick === "快捷入口", { loaders: snapshot.loaders, activeQuick });
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
    snapshot = await mainSnapshot();
    check("shell.return_to_loaded_view_reuses_lazy_component", snapshot.loaders.studio === 1 && snapshot.loaders.quick === 1, snapshot.loaders);
  });

  await step("browser.sidebar_collapses_and_expands", async () => {
    const before = await mainSnapshot();
    check("sidebar.expanded_initially", before.sidebarRect.width > 180 && before.toggle?.expanded === "true", { width: before.sidebarRect.width, toggle: before.toggle });
    await clickSelector('button[aria-controls="se-shell-sidebar"]');
    await waitFor(`document.querySelector('button[aria-controls="se-shell-sidebar"]')?.getAttribute('aria-expanded') === 'false'`);
    await sleep(420);
    const collapsed = await mainSnapshot();
    check(
      "sidebar.collapse_keeps_navigation_available_in_rail",
      collapsed.sidebarExists &&
        collapsed.sidebarRect.width > 0 &&
        collapsed.sidebarRect.width < before.sidebarRect.width * 0.65 &&
        collapsed.toggle?.expanded === "false" &&
        collapsed.main.text.includes("创作工作台（独立验收夹具）"),
      { before: before.sidebarRect, collapsed: collapsed.sidebarRect, toggle: collapsed.toggle, label: collapsed.toggle?.label },
    );
    await clickSelector('button[aria-controls="se-shell-sidebar"]');
    await waitFor(`document.querySelector('button[aria-controls="se-shell-sidebar"]')?.getAttribute('aria-expanded') === 'true'`);
    await sleep(420);
    const expanded = await mainSnapshot();
    check("sidebar.expand_restores_width", expanded.toggle?.expanded === "true" && Math.abs(expanded.sidebarRect.width - before.sidebarRect.width) < 3, { before: before.sidebarRect, expanded: expanded.sidebarRect });
  });

  await step("browser.external_navigation_owner_and_lazy_suspense", async () => {
    await evaluate("window.__verify89.applyNavigation = false");
    const callsBefore = await evaluate("window.__verify89.navigateCalls.length");
    await clickNav("素材首页");
    await waitFor(q(`window.__verify89.navigateCalls.length === ${callsBefore + 1}`));
    await sleep(220);
    let snapshot = await mainSnapshot();
    check(
      "navigation.owned_by_external_host_not_shell",
      snapshot.hostLocation.moduleId === "content" &&
        snapshot.hostLocation.viewId === "studio" &&
        snapshot.loaders.library === 0 &&
        (await evaluate(viewMarker("studio"))) &&
        snapshot.main.text.includes("创作工作台（独立验收夹具）"),
      { requested: snapshot.navigateCalls.at(-1), hostLocation: snapshot.hostLocation, loaders: snapshot.loaders, main: snapshot.main.text.slice(0, 160) },
    );
    await evaluate("window.__verify89.applyNavigation = true");
    const callsBeforeReal = await evaluate("window.__verify89.navigateCalls.length");
    await clickNav("素材首页");
    await waitFor(q(`window.__verify89.navigateCalls.length === ${callsBeforeReal + 1}`));
    await waitFor(hostIs("library", "library"));
    await waitFor(q("window.__verify89.loaders.library === 1"));
    await waitFor(`document.querySelector('#se-shell-main')?.innerText.includes('正在加载')`);
    snapshot = await mainSnapshot();
    check(
      "lazy.loading_fallback_visible_while_loader_pending",
      snapshot.loaders.library === 1 &&
        snapshot.main.text.includes("正在加载") &&
        noExistsOnPage(snapshot, "素材首页（独立验收夹具）"),
      { loaders: snapshot.loaders, main: snapshot.main.text.slice(0, 300) },
    );
    await evaluate("window.__verify89.resolveLibrary()");
    await waitFor(viewMarker("library-home"));
    snapshot = await mainSnapshot();
    check(
      "lazy.pending_view_replaces_fallback_and_isolates_other_modules",
      snapshot.loaders.library === 1 &&
        snapshot.main.text.includes("素材首页（独立验收夹具）") &&
        snapshot.loaders.studio === 1 &&
        snapshot.sidebarExists,
      { loaders: snapshot.loaders, main: snapshot.main.text.slice(0, 220) },
    );
  });

  await step("browser.inspector_fallback_toggle_and_context", async () => {
    let snapshot = await mainSnapshot();
    check(
      "inspector.fallback_when_module_has_no_inspector",
      Boolean(snapshot.inspector) &&
        snapshot.inspector.text.includes("没有检查器") &&
        snapshot.inspector.alert === null &&
        !(await evaluate(inspectorMarker("studio"))),
      { inspectorText: snapshot.inspector?.text?.slice(0, 320) },
    );
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
    await waitFor(inspectorMarker("studio"));
    snapshot = await mainSnapshot();
    check(
      "inspector.shows_current_module_inspector_by_default",
      snapshot.inspector?.text.includes("内容检查器（独立验收夹具）") === true &&
        snapshot.inspectorToggle?.expanded === "true" &&
        snapshot.main.text.includes("创作工作台"),
      { inspectorToggle: snapshot.inspectorToggle, inspectorText: snapshot.inspector?.text?.slice(0, 240) },
    );
    await clickSelector('button[aria-controls="se-shell-inspector"]');
    await waitFor(noExists('aside[aria-label="检查器"]'));
    await waitFor(`document.querySelector('button[aria-controls="se-shell-inspector"]')?.getAttribute('aria-expanded') === 'false'`);
    snapshot = await mainSnapshot();
    check(
      "inspector.collapse_keeps_view_interactive_and_toggle_expands_again",
      snapshot.inspector === null && snapshot.inspectorToggle?.expanded === "false" && snapshot.main.text.includes("创作工作台（独立验收夹具）"),
      { toggle: snapshot.inspectorToggle, main: snapshot.main.text.slice(0, 160) },
    );
    await clickSelector('button[aria-controls="se-shell-inspector"]');
    await waitFor(inspectorMarker("studio"));
    snapshot = await mainSnapshot();
    check("inspector.expand_restores_same_contribution", snapshot.inspectorToggle?.expanded === "true" && snapshot.inspector?.text.includes("内容检查器（独立验收夹具）") === true, { toggle: snapshot.inspectorToggle });

    await clickAction("view-notify");
    await waitFor(`Array.from(document.querySelectorAll('article strong')).some((el) => el.textContent.trim() === '来自视图的通知')`);
    let surfaces = await evaluate("window.__verify89.surfaceContexts");
    check("context.view_notify_reaches_host_and_toast", contextOk(surfaces.at(-1), "view", "notify") && existsOnPage(await toastInfos(), "来自视图的通知"), surfaces.at(-1));
    await closeFirstToast();

    await clickAction("inspector-notify");
    await waitFor(`Array.from(document.querySelectorAll('article strong')).some((el) => el.textContent.trim() === '来自检查器的通知')`);
    surfaces = await evaluate("window.__verify89.surfaceContexts");
    check("context.inspector_notify_reaches_host_and_toast", contextOk(surfaces.at(-1), "inspector", "notify") && existsOnPage(await toastInfos(), "来自检查器的通知"), surfaces.at(-1));
    await closeFirstToast();

    await clickAction("view-navigate");
    await waitFor(hostIs("settings", "prefs"));
    await waitFor(viewMarker("settings-prefs"));
    surfaces = await evaluate("window.__verify89.surfaceContexts");
    snapshot = await mainSnapshot();
    check(
      "context.view_navigate_uses_external_navigation",
      contextOk(surfaces.at(-1), "view", "navigate") &&
        snapshot.main.text.includes("偏好设置（独立验收夹具）") &&
        snapshot.loaders.settings === 1,
      { snapshot: surfaces.at(-1), host: snapshot.hostLocation, loaders: snapshot.loaders },
    );
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
    await clickAction("inspector-navigate");
    await waitFor(hostIs("settings", "prefs"));
    await waitFor(viewMarker("settings-prefs"));
    surfaces = await evaluate("window.__verify89.surfaceContexts");
    check("context.inspector_navigate_uses_external_navigation", contextOk(surfaces.at(-1), "inspector", "navigate"), surfaces.at(-1));
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
    await waitFor(inspectorMarker("studio"));
  });

  await step("browser.toolbar_external_slots", async () => {
    const slots = await evaluate(`(() => ['leading', 'center', 'trailing'].map((id) => {
      const host = document.querySelector('[data-verify-slot-host="' + id + '"]');
      return { id, present: Boolean(host), text: host?.innerText?.trim() || '' };
    }))()`);
    check(
      "toolbar.three_slots_accept_external_fixture_content",
      slots.length === 3 && slots.every((slot, i) => slot.present && slot.text.includes(["外部工具 A", "外部工具 B", "外部工具 C"][i]) && slot.text.includes("0 次")),
      slots,
    );
    await clickSelector('[data-verify-slot="leading"]');
    await waitFor(`document.querySelector('[data-verify-slot="leading"]')?.innerText.includes('1 次')`);
    const after = await evaluate(`(() => ['leading', 'center', 'trailing'].map((id) => document.querySelector('[data-verify-slot="' + id + '"]')?.innerText?.trim() || ''))()`);
    check("toolbar.external_slot_click_mutates_host_state_only", after[0].includes("1 次") && after[1].includes("0 次") && after[2].includes("0 次"), after);
  });

  await step("browser.disabled_and_unknown_locations", async () => {
    await evaluate(`window.__verify89.setLocation({ moduleId: "disabled", viewId: "locked" })`);
    await waitFor(hostIs("disabled", "locked"));
    await waitFor(`Boolean(document.querySelector('#se-shell-main [data-view-status="disabled"]'))`);
    let snapshot = await mainSnapshot();
    const disabledNavButtons = await evaluate(`(() => { const aside = document.querySelector('aside[aria-label="侧栏"]'); return aside ? [...aside.querySelectorAll('nav button')].map((b) => (b.getAttribute('aria-label') || b.innerText || '').trim()) : []; })()`);
    check(
      "capability.disabled_location_shows_missing_capability_without_loading",
      snapshot.main.status === "disabled" &&
        snapshot.main.text.includes("verify:missing") &&
        snapshot.loaders.locked === 0 &&
        !(await evaluate(viewMarker("locked"))) &&
        !disabledNavButtons.includes("受限入口") &&
        snapshot.sidebarExists,
      { status: snapshot.main.status, text: snapshot.main.text.slice(0, 420), loaders: snapshot.loaders, disabledNavButtons },
    );
    const loadersBeforeUnknown = JSON.stringify(snapshot.loaders);
    await evaluate(`window.__verify89.setLocation({ moduleId: "ghost", viewId: "missing-view" })`);
    await waitFor(hostIs("ghost", "missing-view"));
    await waitFor(`Boolean(document.querySelector('#se-shell-main [data-view-status="unknown"]'))`);
    snapshot = await mainSnapshot();
    check(
      "location.unknown_shows_degraded_location_without_loading_any_view",
      snapshot.main.status === "unknown" &&
        snapshot.main.text.includes("ghost") &&
        snapshot.main.text.includes("missing-view") &&
        JSON.stringify(snapshot.loaders) === loadersBeforeUnknown &&
        snapshot.sidebarExists,
      { status: snapshot.main.status, text: snapshot.main.text.slice(0, 420), loaders: snapshot.loaders },
    );
    await evaluate(`window.__verify89.setLocation({ moduleId: "disabled", viewId: "locked" })`);
    await waitFor(`Boolean(document.querySelector('#se-shell-main [data-view-status="disabled"]'))`);
    await evaluate(`window.__verify89.setCaps(["verify:alpha", "verify:missing"])`);
    await waitFor(q(`window.__verify89.activeCaps.includes("verify:missing")`));
    await waitFor(viewMarker("locked"));
    snapshot = await mainSnapshot();
    const groupsWithMissing = await evaluate(`(() => [...document.querySelectorAll('aside[aria-label="侧栏"] nav section')].map((section) => ({ heading: section.querySelector('h2')?.textContent?.trim() || '', buttons: [...section.querySelectorAll('button')].map((b) => (b.getAttribute('aria-label') || b.innerText || '').trim()) })))()`);
    const runGroup = groupsWithMissing.find((g) => g.heading === "运行");
    check(
      "capability.enabling_marker_reveals_navigation_and_loads_disabled_view",
      snapshot.loaders.locked === 1 &&
        snapshot.main.text.includes("受限入口（能力开启后才加载）") &&
        JSON.stringify(runGroup?.buttons) === JSON.stringify(["创作工作台", "快捷入口", "受限入口", "渲染故障"]),
      { loaders: snapshot.loaders, runGroup, groups: groupsWithMissing },
    );
    await evaluate(`window.__verify89.setCaps(["verify:alpha"])`);
    await waitFor(q(`window.__verify89.activeCaps.length === 1`));
    await waitFor(`Boolean(document.querySelector('#se-shell-main [data-view-status="disabled"]'))`);
    snapshot = await mainSnapshot();
    check(
      "capability.disabling_marker_returns_to_degraded_state_without_reload",
      snapshot.main.status === "disabled" && snapshot.loaders.locked === 1 && !(await evaluate(viewMarker("locked"))),
      { status: snapshot.main.status, loaders: snapshot.loaders },
    );
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
  });

  await step("browser.command_palette_search_execute_and_context", async () => {
    await pressCtrlK();
    const focused = await evaluate(`({ role: document.activeElement?.getAttribute('role'), label: document.activeElement?.getAttribute('aria-label') })`);
    check("commands.ctrl_k_opens_palette_and_focuses_search", focused.role === "combobox" && focused.label === "搜索命令", focused);
    const initialTitles = await optionTitles();
    out.evidence.commandsInitial = { texts: await optionTexts(), titles: initialTitles };
    const expectedAvailable = ["发布检查通知", "跳转到偏好设置", "快捷操作通知", "刷新素材索引", "清理素材缓存", "保存偏好设置"];
    check(
      "commands.lists_only_capability_available_commands",
      initialTitles.length === expectedAvailable.length &&
        expectedAvailable.every((title) => initialTitles.includes(title)) &&
        !initialTitles.includes("受限操作"),
      { titles: initialTitles, raw: out.evidence.commandsInitial.texts },
    );
    await insertText("刷新素材");
    await waitFor(`document.querySelectorAll('[role="dialog"] [role="option"]').length === 1`);
    const filtered = await optionTitles();
    check("commands.search_filters_to_matching_command", filtered.length === 1 && filtered[0] === "刷新素材索引", filtered);
    await clickFirstOption();
    await waitFor(noExists('[role="dialog"]'));
    await waitFor(q(`window.__verify89.runs["library.refresh"] === 1`));
    let toasts = await toastInfos();
    let contexts = await evaluate("window.__verify89.commandContexts");
    let cmd = contexts.at(-1);
    check(
      "commands.mouse_execute_closes_palette_notifies_and_receives_context",
      toasts.length === 1 &&
        toasts[0].title === "索引已刷新" &&
        toasts[0].visible &&
        cmd?.command === "library.refresh" &&
        cmd?.location?.moduleId === "content" &&
        cmd?.location?.viewId === "studio" &&
        JSON.stringify(cmd?.capabilities) === JSON.stringify(["verify:alpha"]) &&
        cmd?.hasAlpha === true &&
        cmd?.hasMissing === false,
      { toasts, cmd },
    );
    await clickSelector('button[aria-haspopup="dialog"]');
    await waitFor(exists('[role="dialog"]'));
    await insertText("刷新素材");
    await waitFor(`document.querySelectorAll('[role="dialog"] [role="option"]').length === 1`);
    await clickFirstOption();
    await waitFor(noExists('[role="dialog"]'));
    await waitFor(q(`window.__verify89.runs["library.refresh"] === 2`));
    await waitFor(`document.querySelectorAll('article button[aria-label^="关闭通知"]').length === 2`);
    await sleep(420);
    toasts = await toastInfos();
    const ordered = [...toasts].sort((a, b) => a.rect.top - b.rect.top);
    const nonOverlap = ordered.length === 2 && ordered[0].rect.bottom <= ordered[1].rect.top + 1;
    check(
      "notifications.stack_two_visible_toasts_without_overlap",
      toasts.length === 2 &&
        toasts.every((t) => t.title === "索引已刷新" && t.visible && t.rect.width > 120 && t.rect.height > 20) &&
        new Set(toasts.map((t) => Math.round(t.rect.top))).size === 2 &&
        nonOverlap,
      toasts,
    );
    await clickExpr(toastCloseExpr(0));
    await waitFor(`document.querySelectorAll('article button[aria-label^="关闭通知"]').length === 1`);
    let remaining = await toastInfos();
    const runsAfterFirstClose = await evaluate("window.__verify89.runs");
    check("notifications.close_one_toast_keeps_the_other", remaining.length === 1 && remaining[0].title === "索引已刷新" && runsAfterFirstClose["library.refresh"] === 2, { remaining, runs: runsAfterFirstClose });
    await clickExpr(toastCloseExpr(0));
    await waitFor(`document.querySelectorAll('article button[aria-label^="关闭通知"]').length === 0`);
    remaining = await toastInfos();
    const runsAfterAllClose = await evaluate("window.__verify89.runs");
    check("notifications.close_remaining_toast_does_not_rerun_commands", remaining.length === 0 && runsAfterAllClose["library.refresh"] === 2, { remaining, runs: runsAfterAllClose });

    await pressCtrlK();
    await insertText("受限");
    await waitFor(`document.querySelectorAll('[role="dialog"] [role="option"]').length === 0`);
    const hiddenTitles = await optionTitles();
    const dialogText = await evaluate(`document.querySelector('[role="dialog"]')?.innerText || ""`);
    check("commands.disabled_command_not_listed_or_executable", hiddenTitles.length === 0 && !dialogText.includes("受限操作") && (await evaluate(`window.__verify89.runs["disabled.op"] === undefined`)), { titles: hiddenTitles, dialogText: dialogText.slice(0, 400) });
    await pressEscape();
    await waitFor(noExists('[role="dialog"]'));

    await pressCtrlK();
    await insertText("跳转到偏好");
    await waitFor(`document.querySelectorAll('[role="dialog"] [role="option"]').length === 1`);
    const jumpTitles = await optionTitles();
    check("commands.navigation_command_search_matches", jumpTitles.length === 1 && jumpTitles[0] === "跳转到偏好设置", jumpTitles);
    await clickFirstOption();
    await waitFor(noExists('[role="dialog"]'));
    await waitFor(hostIs("settings", "prefs"));
    await waitFor(viewMarker("settings-prefs"));
    contexts = await evaluate("window.__verify89.commandContexts");
    cmd = contexts.at(-1);
    toasts = await toastInfos();
    check(
      "commands.execute_can_drive_external_navigation_with_original_context",
      cmd?.command === "content.jump" &&
        cmd?.location?.moduleId === "content" &&
        cmd?.location?.viewId === "studio" &&
        JSON.stringify(cmd?.capabilities) === JSON.stringify(["verify:alpha"]) &&
        toasts.length === 0 &&
        (await evaluate(`window.__verify89.runs["content.jump"] === 1`)),
      { cmd, toasts },
    );
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
  });

  let normalRuntime = { consoleErrors: [], exceptions: [] };
  await step("browser.normal_phase_runtime_hygiene", async () => {
    normalRuntime = { consoleErrors: [...out.consoleErrors], exceptions: [...out.exceptions] };
    check("runtime.normal_interactions_have_no_console_errors_or_exceptions", normalRuntime.consoleErrors.length === 0 && normalRuntime.exceptions.length === 0, normalRuntime);
  });

  await step("browser.view_render_failure_is_isolated_and_retryable", async () => {
    await evaluate(`window.__verify89.renderFault = true`);
    await clickNav("渲染故障");
    await waitFor(hostIs("renderfail", "renderfail"));
    try {
      await waitFor(`document.querySelector('#se-shell-main [role="alert"]')?.innerText.includes('VERIFY89_RENDER_FAIL')`);
    } catch (error) {
      out.evidence.renderFailureDiagnostic = {
        main: await mainSnapshot(),
        q: await evaluate(`({ renderAttempts: window.__verify89.renderAttempts, inspectorAttempts: window.__verify89.inspectorAttempts, html: document.querySelector('#se-shell-main')?.innerHTML?.slice(0, 2200) })`),
        exceptions: out.exceptions,
        consoleErrors: out.consoleErrors,
      };
      throw error;
    }
    let snapshot = await mainSnapshot();
    let qstate = await evaluate(`({ renderAttempts: window.__verify89.renderAttempts, inspectorAttempts: window.__verify89.inspectorAttempts, loaders: window.__verify89.loaders })`);
    check(
      "errors.view_render_failure_local_to_canvas_shell_stays",
      snapshot.main.alert.includes("VERIFY89_RENDER_FAIL") &&
        qstate.renderAttempts >= 1 &&
        snapshot.sidebarExists &&
        snapshot.sidebarNavButtons >= 7 &&
        snapshot.toggle !== null,
      { qstate, mainAlert: snapshot.main.alert?.slice(0, 520), sidebarButtons: snapshot.sidebarNavButtons },
    );
    const attemptsBeforeRetry = qstate.renderAttempts;
    await evaluate(`window.__verify89.renderFault = false`);
    await clickExpr(`document.querySelector('#se-shell-main [role="alert"] button')`);
    await waitFor(viewMarker("render-recovered"));
    await waitFor(`window.__verify89.renderAttempts > ${attemptsBeforeRetry}`);
    snapshot = await mainSnapshot();
    qstate = await evaluate(`({ renderAttempts: window.__verify89.renderAttempts, loaders: window.__verify89.loaders })`);
    check(
      "errors.view_render_failure_can_be_retried_in_place",
      snapshot.main.alert === null && snapshot.main.text.includes("渲染故障在重试后恢复") && qstate.renderAttempts > attemptsBeforeRetry,
      { qstate, attemptsBeforeRetry, main: snapshot.main.text.slice(0, 220) },
    );
    await clickNav("素材首页");
    await waitFor(hostIs("library", "library"));
    await waitFor(viewMarker("library-home"));
    snapshot = await mainSnapshot();
    check("errors.other_modules_remain_usable_after_view_render_failure", snapshot.main.text.includes("素材首页（独立验收夹具）") && snapshot.loaders.library === 1 && snapshot.sidebarExists, { main: snapshot.main.text.slice(0, 180), loaders: snapshot.loaders });
  });

  await step("browser.lazy_import_failure_is_isolated", async () => {
    await clickNav("加载故障");
    await waitFor(hostIs("loadfail", "loadfail"));
    await waitFor(`document.querySelector('#se-shell-main [role="alert"]')?.innerText.includes('VERIFY89_LOAD_FAIL')`);
    let snapshot = await mainSnapshot();
    let qstate = await evaluate(`({ loaders: window.__verify89.loaders, exceptions: ${JSON.stringify(out.exceptions)} })`);
    check(
      "errors.lazy_import_rejection_caught_locally_without_pending_loader",
      snapshot.main.alert.includes("VERIFY89_LOAD_FAIL") && qstate.loaders.loadfail === 1 && snapshot.sidebarExists && snapshot.sidebarNavButtons >= 7,
      { loaders: qstate.loaders, mainAlert: snapshot.main.alert?.slice(0, 520), sidebarButtons: snapshot.sidebarNavButtons },
    );
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
    snapshot = await mainSnapshot();
    check("errors.shell_and_other_modules_work_after_lazy_failure", snapshot.main.alert === null && snapshot.main.text.includes("创作工作台（独立验收夹具）") && snapshot.sidebarExists, { main: snapshot.main.text.slice(0, 180) });
  });

  await step("browser.inspector_failure_is_isolated_and_retryable", async () => {
    await evaluate(`window.__verify89.inspectorFault = true`);
    await clickNav("检查器故障");
    await waitFor(hostIs("inspectfail", "inspectfail"));
    await waitFor(viewMarker("inspectfail-view"));
    try {
      await waitFor(`document.querySelector('#se-shell-inspector [role="alert"]')?.innerText.includes('VERIFY89_INSPECTOR_FAIL')`);
    } catch (error) {
      out.evidence.inspectorFailureDiagnostic = {
        main: await mainSnapshot(),
        q: await evaluate(`({ renderAttempts: window.__verify89.renderAttempts, inspectorAttempts: window.__verify89.inspectorAttempts, inspectorHtml: document.querySelector('#se-shell-inspector')?.innerHTML?.slice(0, 2200) })`),
        exceptions: out.exceptions,
        consoleErrors: out.consoleErrors,
      };
      throw error;
    }
    let snapshot = await mainSnapshot();
    let qstate = await evaluate(`({ renderAttempts: window.__verify89.renderAttempts, inspectorAttempts: window.__verify89.inspectorAttempts, loaders: window.__verify89.loaders })`);
    check(
      "errors.inspector_render_failure_keeps_view_and_shell_alive",
      snapshot.inspector?.alert?.includes("VERIFY89_INSPECTOR_FAIL") === true &&
        snapshot.main.text.includes("检查器故障时此视图保持可见") &&
        snapshot.main.alert === null &&
        qstate.inspectorAttempts >= 1 &&
        snapshot.sidebarExists,
      { qstate, inspectorAlert: snapshot.inspector?.alert?.slice(0, 520), main: snapshot.main.text.slice(0, 200) },
    );
    const inspectorAttemptsBeforeRetry = qstate.inspectorAttempts;
    await evaluate(`window.__verify89.inspectorFault = false`);
    await clickExpr(`document.querySelector('#se-shell-inspector [role="alert"] button')`);
    await waitFor(inspectorMarker("inspect-fail-recovered"));
    await waitFor(`window.__verify89.inspectorAttempts > ${inspectorAttemptsBeforeRetry}`);
    snapshot = await mainSnapshot();
    qstate = await evaluate(`({ inspectorAttempts: window.__verify89.inspectorAttempts })`);
    check(
      "errors.inspector_can_be_retried_without_remounting_view",
      snapshot.inspector?.alert === null &&
        snapshot.inspector?.text.includes("检查器在重试后恢复") === true &&
        snapshot.main.text.includes("检查器故障时此视图保持可见") &&
        qstate.inspectorAttempts > inspectorAttemptsBeforeRetry,
      { qstate, inspectorAttemptsBeforeRetry, inspector: snapshot.inspector?.text?.slice(0, 260), main: snapshot.main.text.slice(0, 160) },
    );
    await clickNav("创作工作台");
    await waitFor(hostIs("content", "studio"));
    await waitFor(viewMarker("studio"));
    await waitFor(inspectorMarker("studio"));
    snapshot = await mainSnapshot();
    check("errors.navigation_still_works_after_inspector_failure", snapshot.main.text.includes("创作工作台（独立验收夹具）") && snapshot.inspector?.text.includes("内容检查器（独立验收夹具）") === true && snapshot.sidebarNavButtons >= 7, { main: snapshot.main.text.slice(0, 140) });
  });

  await step("browser.final_state_and_error_audit", async () => {
    await sleep(350);
    const finalState = await evaluate(`(() => {
      const q = window.__verify89;
      return {
        hostLocation: q.hostLocation,
        activeCaps: q.activeCaps,
        loaders: q.loaders,
        runs: q.runs,
        navigateCalls: q.navigateCalls,
        renderAttempts: q.renderAttempts,
        inspectorAttempts: q.inspectorAttempts,
        surfaces: q.surfaceContexts,
        commandContexts: q.commandContexts,
        builtIn: q.builtIn,
        rootChildren: document.getElementById('root')?.children.length || 0,
        shellExists: Boolean(document.querySelector('.se-shell')),
        sidebarButtons: document.querySelectorAll('aside[aria-label="侧栏"] nav button').length,
        toasts: document.querySelectorAll('article button[aria-label^="关闭通知"]').length,
      };
    })()`);
    out.evidence.final = finalState;
    check(
      "browser.final_shell_alive_and_all_faults_recovered",
      finalState.rootChildren === 1 &&
        finalState.shellExists &&
        finalState.sidebarButtons === 7 &&
        finalState.toasts === 0 &&
        finalState.hostLocation.moduleId === "content" &&
        finalState.hostLocation.viewId === "studio" &&
        finalState.runs["library.refresh"] === 2 &&
        finalState.runs["content.jump"] === 1 &&
        finalState.runs["disabled.op"] === undefined,
      { rootChildren: finalState.rootChildren, shellExists: finalState.shellExists, sidebarButtons: finalState.sidebarButtons, toasts: finalState.toasts, host: finalState.hostLocation, runs: finalState.runs },
    );
    out.evidence.normalRuntime = normalRuntime;
    out.evidence.rawRuntimeAfterFaults = { consoleErrors: [...out.consoleErrors], exceptions: [...out.exceptions] };
    const expected = /VERIFY89_(RENDER|LOAD|INSPECTOR)_FAIL|Minified React error|The above error occurred|react-dom|Error: Uncaught/i;
    const unexpectedConsole = out.consoleErrors.filter((line) => !expected.test(line));
    const unexpectedExceptions = out.exceptions.filter((line) => !expected.test(line));
    check("runtime.only_synthetic_faults_logged_after_recovery", unexpectedConsole.length === 0 && unexpectedExceptions.length === 0, { unexpectedConsole, unexpectedExceptions, rawCounts: { console: out.consoleErrors.length, exceptions: out.exceptions.length } });
  });
} catch (error) {
  out.driverError = String(error?.stack || error);
  check("driver.fatal", false, out.driverError);
}

function noExistsOnPage(snapshot, text) {
  return !(snapshot.main?.text || "").includes(text);
}
function existsOnPage(toasts, title) {
  return Array.isArray(toasts) && toasts.some((toast) => toast.title === title);
}

try { ws.close(); } catch (_) {}
console.log(`@@V89_JSON_BEGIN@@${JSON.stringify(out)}@@V89_JSON_END@@`);
process.exit(0);
