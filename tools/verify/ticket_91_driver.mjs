// Independent Chromium/CDP driver for tools/verify/ticket_91.py.
// Uses only Node's built-in WebSocket/fetch; no extra dependencies are installed.
import process from "node:process";

const config = JSON.parse(process.env.SE91_CDP_CONFIG || "{}");
if (!config.wsUrl) throw new Error("SE91_CDP_CONFIG.wsUrl is required");

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const ws = new WebSocket(config.wsUrl);
await new Promise((resolve, reject) => {
  ws.addEventListener("open", resolve, { once: true });
  ws.addEventListener("error", () => reject(new Error("CDP WebSocket error")), { once: true });
});

let nextId = 0;
const pending = new Map();
const listeners = new Map();
let tracker = null;

ws.addEventListener("message", (event) => {
  const message = JSON.parse(typeof event.data === "string" ? event.data : String(event.data));
  if (message.id !== undefined) {
    const waiter = pending.get(message.id);
    if (!waiter) return;
    pending.delete(message.id);
    clearTimeout(waiter.timer);
    if (message.error) waiter.reject(new Error(`${waiter.method}: ${message.error.message || JSON.stringify(message.error)}`));
    else waiter.resolve(message.result);
    return;
  }
  const handlers = listeners.get(message.method);
  if (handlers) for (const handler of handlers) handler(message.params || {});
});

function on(method, handler) {
  if (!listeners.has(method)) listeners.set(method, []);
  listeners.get(method).push(handler);
}

function send(method, params = {}, timeoutMs = 20000) {
  const id = ++nextId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`${method}: CDP timeout after ${timeoutMs}ms`));
    }, timeoutMs);
    pending.set(id, { resolve, reject, timer, method });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

function resetTracker() {
  tracker = {
    requests: [],
    byId: new Map(),
    topNavs: [],
    exceptions: [],
    consoleErrors: [],
    contextsCleared: 0,
  };
  return tracker;
}

on("Network.requestWillBeSent", (params) => {
  if (!tracker) return;
  const entry = {
    requestId: params.requestId,
    url: params.request.url,
    method: params.request.method,
    type: params.type || "Other",
    initiator: params.initiator?.type || null,
    status: null,
    mime: null,
    failed: false,
    errorText: null,
    finished: false,
  };
  tracker.requests.push(entry);
  tracker.byId.set(params.requestId, entry);
});
on("Network.responseReceived", (params) => {
  const entry = tracker?.byId.get(params.requestId);
  if (!entry) return;
  entry.status = params.response?.status ?? null;
  entry.mime = params.response?.mimeType ?? null;
  entry.fromDiskCache = Boolean(params.response?.fromDiskCache);
});
on("Network.loadingFailed", (params) => {
  const entry = tracker?.byId.get(params.requestId);
  if (!entry) return;
  entry.failed = true;
  entry.errorText = params.errorText || "loadingFailed";
});
on("Network.loadingFinished", (params) => {
  const entry = tracker?.byId.get(params.requestId);
  if (!entry) return;
  entry.finished = true;
});
on("Runtime.exceptionThrown", (params) => {
  if (!tracker) return;
  const details = params.exceptionDetails || {};
  tracker.exceptions.push({
    text: details.text || "",
    description: details.exception?.description || details.exception?.value || null,
    url: details.url || null,
    line: details.lineNumber ?? null,
    column: details.columnNumber ?? null,
  });
});
on("Runtime.consoleAPICalled", (params) => {
  if (!tracker || params.type !== "error") return;
  tracker.consoleErrors.push((params.args || []).map((arg) => arg.value ?? arg.description ?? "").join(" "));
});
on("Page.frameNavigated", (params) => {
  if (!tracker || params.frame?.parentId) return;
  tracker.topNavs.push({ url: params.frame?.url || "" });
});
on("Runtime.executionContextsCleared", () => {
  if (tracker) tracker.contextsCleared += 1;
});

async function evalValue(expression, timeoutMs = 8000) {
  const response = await send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
    userGesture: true,
  }, timeoutMs);
  if (response.exceptionDetails) {
    const details = response.exceptionDetails;
    throw new Error(`evaluate failed: ${details.text || details.exception?.description || "unknown"}`);
  }
  return response.result?.value;
}

async function waitValue(fn, predicate, timeoutMs = 8000, intervalMs = 100) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    try {
      const value = await fn();
      if (value !== null && value !== undefined) last = value;
      if (predicate(value)) return { ok: true, value };
    } catch {
      // Navigation can destroy the current execution context between polls.
    }
    await sleep(intervalMs);
  }
  return { ok: false, value: last };
}

async function clickPoint(point) {
  if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) throw new Error("click target has no usable coordinates");
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: point.x, y: point.y, button: "none", buttons: 0 });
  await sleep(25);
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x: point.x, y: point.y, button: "left", buttons: 1, clickCount: 1 });
  await sleep(35);
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: point.x, y: point.y, button: "left", buttons: 0, clickCount: 1 });
}

function rectExpression(elementExpression) {
  return `(() => {
    const el = ${elementExpression};
    if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return {
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
      label: (el.getAttribute("aria-label") || el.innerText || el.textContent || "").trim().slice(0, 120),
    };
  })()`;
}

async function clickElementExpression(elementExpression) {
  const point = await evalValue(rectExpression(elementExpression));
  if (!point) return null;
  await clickPoint(point);
  return point;
}

const navigationButtonExpression = (pattern) => `[...document.querySelectorAll('aside[aria-label="侧栏"] nav button')].find((el) => ((el.getAttribute("aria-label") || "") + " " + (el.innerText || "")).toLowerCase().includes(${JSON.stringify(pattern.toLowerCase())}))`;

async function clickNav(pattern) {
  const point = await evalValue(rectExpression(navigationButtonExpression(pattern)));
  if (!point) return null;
  await clickPoint(point);
  return point;
}

function readState() {
  return evalValue(`(() => {
    const shell = document.querySelector(".se-shell");
    if (!shell) return { shell: false, nav: [], sections: [], active: "", mainText: "", loading: false, alerts: [], toasts: [] };
    const aside = shell.querySelector('aside[aria-label="侧栏"]');
    const navButtons = aside ? [...aside.querySelectorAll("nav button")] : [];
    const nav = navButtons.map((button) => ({
      label: (button.getAttribute("aria-label") || button.innerText || "").trim(),
      active: button.getAttribute("aria-current") === "page",
    }));
    const sections = aside ? [...aside.querySelectorAll("nav section")].map((section) => ({
      heading: (section.querySelector("h2")?.textContent || "").trim(),
      labels: [...section.querySelectorAll("button")].map((button) => (button.getAttribute("aria-label") || button.innerText || "").trim()),
    })) : [];
    const main = shell.querySelector("#se-shell-main");
    const toasts = [...shell.querySelectorAll(".se-shell__toasts article")].map((article) => ({
      text: (article.innerText || article.textContent || "").trim(),
      title: (article.querySelector("strong")?.textContent || "").trim(),
      message: (article.querySelector("p")?.textContent || null),
      tone: article.getAttribute("data-tone"),
      role: article.getAttribute("role"),
    }));
    return {
      shell: true,
      topbar: Boolean(shell.querySelector(".se-shell__topbar")),
      inspector: Boolean(shell.querySelector("#se-shell-inspector")),
      nav,
      sections,
      active: (nav.find((entry) => entry.active)?.label) || "",
      mainText: main ? (main.innerText || main.textContent || "").trim().slice(0, 4000) : "",
      loading: Boolean(shell.querySelector(".se-shell__view-loading")),
      alerts: main ? [...main.querySelectorAll('[role="alert"]')].map((node) => (node.innerText || node.textContent || "").trim()) : [],
      toasts,
    };
  })()`);
}

function readPalette() {
  return evalValue(`(() => {
    const dialog = document.querySelector('.se-command[role="dialog"]');
    const input = document.querySelector("#se-command-input");
    if (!dialog && !input) return { open: false, inputValue: null, options: [], meta: "" };
    const options = [...document.querySelectorAll(".se-command__item")].map((item) => ({
      title: (item.querySelector(".se-command__item-title")?.textContent || "").trim(),
      source: (item.querySelector(".se-command__item-source")?.textContent || "").trim(),
      description: (item.querySelector(".se-command__item-description")?.textContent || "").trim(),
      text: (item.innerText || item.textContent || "").trim().slice(0, 500),
      selected: item.getAttribute("aria-selected"),
    }));
    return {
      open: Boolean(dialog && input),
      inputValue: input ? input.value : null,
      options,
      meta: (dialog?.querySelector(".se-command__meta")?.innerText || dialog?.querySelector(".se-command__meta")?.textContent || "").trim(),
    };
  })()`);
}

async function openPalette() {
  const trigger = await evalValue(rectExpression(`document.querySelector('[aria-label="打开命令面板"]')`));
  if (!trigger) return { open: false, inputValue: null, options: [], meta: "", triggerMissing: true };
  await clickPoint(trigger);
  const waited = await waitValue(readPalette, (palette) => palette?.open === true, 3000, 80);
  return waited.value || { open: false, inputValue: null, options: [], meta: "" };
}

async function executeQuery(query, alreadyOpen) {
  if (!alreadyOpen) await openPalette();
  const toastStateBefore = await readState();
  const toastBefore = toastStateBefore.toasts.length;
  const inputPoint = await evalValue(rectExpression(`document.querySelector("#se-command-input")`));
  if (!inputPoint) return { error: "command input missing", query, options: [], toastBefore, newToast: null };
  await clickPoint(inputPoint);
  await send("Input.insertText", { text: query });
  const listing = await waitValue(
    readPalette,
    (palette) => palette?.open === true && palette.inputValue === query,
    2500,
    70,
  );
  const palette = listing.value || await readPalette();
  const optionPoint = await evalValue(rectExpression(`document.querySelector('.se-command__item[role="option"]')`));
  if (optionPoint) await clickPoint(optionPoint);
  await waitValue(readPalette, (item) => item?.open === false, 2500, 70);
  const toastWait = await waitValue(readState, (state) => state?.toasts?.length > toastBefore, 3000, 80);
  await sleep(250);
  const after = toastWait.value || await readState();
  const afterPalette = await readPalette();
  return {
    error: null,
    query,
    inputValueAfter: palette?.inputValue ?? null,
    meta: palette?.meta ?? "",
    options: palette?.options || [],
    clickedOption: optionPoint,
    dialogClosedAfterExecute: afterPalette?.open === false,
    toastBefore,
    toastAfter: after.toasts.length,
    newToast: after.toasts.length > 0 ? after.toasts[after.toasts.length - 1] : null,
    mainTextAfter: after.mainText.slice(0, 300),
    activeAfter: after.active,
    alertsAfter: after.alerts,
  };
}

async function mainSnapshot() {
  return evalValue(`(() => {
    const main = document.querySelector("#se-shell-main");
    if (!main) return null;
    return JSON.stringify({
      text: main.innerText || main.textContent || "",
      form: [...main.querySelectorAll("input, select, textarea")].map((el) => [el.tagName, el.type, el.checked, el.value, el.getAttribute("aria-checked")]),
      pressed: [...main.querySelectorAll("[aria-pressed]")].map((el) => el.getAttribute("aria-pressed")),
    });
  })()`);
}

async function interactiveCandidates() {
  return evalValue(`(() => {
    const main = document.querySelector("#se-shell-main");
    if (!main) return [];
    const nodes = [...main.querySelectorAll('button, [role="button"], [role="checkbox"], [role="switch"], input, select, textarea')];
    return nodes.filter((el) => !el.disabled && el.getAttribute("aria-disabled") !== "true").map((el, index) => {
      const style = getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      return {
        index,
        tag: el.tagName.toLowerCase(),
        type: el.getAttribute("type") || "",
        label: (el.getAttribute("aria-label") || el.innerText || el.value || "").trim().slice(0, 120),
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2,
        visible: rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none" && rect.bottom > 0 && rect.top < innerHeight && rect.right > 0 && rect.left < innerWidth,
      };
    }).filter((candidate) => candidate.visible);
  })()`);
}

async function localInteraction() {
  const before = await readState();
  let tried = 0;
  const attempted = [];
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const candidates = await interactiveCandidates();
    if (!candidates.length) break;
    const candidate = candidates[0];
    tried += 1;
    attempted.push({ tag: candidate.tag, type: candidate.type, label: candidate.label });
    const beforeSnapshot = await mainSnapshot();
    await clickPoint({ x: candidate.x, y: candidate.y });
    const changed = await waitValue(mainSnapshot, (snapshot) => snapshot !== null && snapshot !== beforeSnapshot, 1800, 80);
    if (changed.ok) {
      await sleep(350);
      const after = await readState();
      return {
        changed: true,
        tried,
        attempted,
        candidate: { tag: candidate.tag, type: candidate.type, label: candidate.label },
        beforeText: before.mainText.slice(0, 400),
        afterText: after.mainText.slice(0, 400),
        activeBefore: before.active,
        activeAfter: after.active,
        alertsAfter: after.alerts,
        toastsBefore: before.toasts.length,
        toastsAfter: after.toasts.length,
      };
    }
  }
  const after = await readState();
  return {
    changed: false,
    tried,
    attempted,
    candidate: null,
    beforeText: before.mainText.slice(0, 400),
    afterText: after.mainText.slice(0, 400),
    activeBefore: before.active,
    activeAfter: after.active,
    alertsAfter: after.alerts,
    toastsBefore: before.toasts.length,
    toastsAfter: after.toasts.length,
  };
}

async function installMarker(marker) {
  return evalValue(`(() => {
    window.__verify91 = { marker: ${JSON.stringify(marker)}, doc: document, shell: document.querySelector(".se-shell") };
    return {
      perfNavCount: performance.getEntriesByType("navigation").length,
      href: location.href,
      shell: Boolean(window.__verify91.shell),
    };
  })()`);
}

async function checkMarker(marker) {
  return evalValue(`(() => {
    const saved = window.__verify91;
    const shell = document.querySelector(".se-shell");
    const entries = performance.getEntriesByType("navigation");
    return {
      present: Boolean(saved),
      markerMatch: Boolean(saved) && saved.marker === ${JSON.stringify(marker)},
      sameDocument: Boolean(saved) && saved.doc === document,
      sameShell: Boolean(saved) && Boolean(shell) && saved.shell === shell,
      perfNavCount: entries.length,
      href: location.href,
    };
  })()`);
}

function addCheck(checks, id, ok, detail) {
  checks.push({ id, ok: Boolean(ok), detail });
}

function labels(entries) {
  return (entries || []).map((entry) => entry.label);
}

function requestSummary(requests) {
  return (requests || []).map((entry) => ({
    url: entry.url,
    type: entry.type,
    method: entry.method,
    status: entry.status,
    mime: entry.mime,
    failed: entry.failed,
    finished: entry.finished,
    initiator: entry.initiator,
  }));
}

async function scenarioBuiltin() {
  const checks = [];
  const active = resetTracker();
  await send("Page.navigate", { url: config.builtinUrl });
  await sleep(250);
  const initialWait = await waitValue(
    readState,
    (state) => state?.shell === true && state.nav.length >= 2 && !state.loading,
    7000,
    120,
  );
  await sleep(650);
  const initial = initialWait.value || await readState();
  const initialEnd = active.requests.length;
  const marker = `v91-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const markerInstalled = await installMarker(marker);
  const baseline = {
    topNavs: active.topNavs.length,
    contextsCleared: active.contextsCleared,
    requests: active.requests.length,
  };

  addCheck(checks, "browser.builtin.shell_loaded", initial.shell === true && initialWait.ok, { waitOk: initialWait.ok, shell: initial.shell, loading: initial.loading });
  const initialLabels = labels(initial.nav);
  const nonEmptySections = (initial.sections || []).filter((section) => section.labels.length > 0);
  addCheck(
    checks,
    "browser.builtin.nav_two_in_library_order_alpha_beta",
    initialLabels.length === 2 && /Alpha$/.test(initialLabels[0] || "") && /Beta$/.test(initialLabels[1] || "")
      && nonEmptySections.length === 1 && /资源库/.test(nonEmptySections[0].heading)
      && nonEmptySections[0].labels.length === 2,
    { nav: initialLabels, sections: nonEmptySections },
  );
  addCheck(checks, "browser.builtin.initial_active_alpha_view", /Alpha$/.test(initial.active || "") && /ALPHA/.test(initial.mainText || "") && initial.alerts.length === 0, { active: initial.active, mainExcerpt: (initial.mainText || "").slice(0, 220), alerts: initial.alerts });
  addCheck(checks, "browser.builtin.marker_installed", Boolean(markerInstalled?.shell) && markerInstalled?.perfNavCount === 1, markerInstalled);

  const alphaLocal = await localInteraction();
  const alphaLocalCheck = await checkMarker(marker);
  const alphaLocalEnd = active.requests.length;
  addCheck(
    checks,
    "browser.builtin.alpha_local_interaction_state_changed",
    alphaLocal.changed && alphaLocal.activeAfter === alphaLocal.activeBefore && /Alpha$/.test(alphaLocal.activeAfter || "") && /ALPHA/.test(alphaLocal.afterText || "") && alphaLocal.alertsAfter.length === 0,
    alphaLocal,
  );
  addCheck(checks, "browser.builtin.alpha_local_same_document", alphaLocalCheck.sameDocument && alphaLocalCheck.sameShell && alphaLocalCheck.markerMatch, alphaLocalCheck);

  const betaStart = active.requests.length;
  const betaClick = await clickNav("beta");
  const betaWait = await waitValue(
    readState,
    (state) => state?.shell === true && /Beta$/.test(state.active || "") && !state.loading && /BETA/.test(state.mainText || ""),
    8000,
    100,
  );
  await sleep(650);
  const betaState = betaWait.value || await readState();
  const betaEnd = active.requests.length;
  const betaMarker = await checkMarker(marker);
  addCheck(checks, "browser.builtin.beta_nav_click_switches_view", Boolean(betaClick) && betaWait.ok && /Beta$/.test(betaState.active || "") && /BETA/.test(betaState.mainText || "") && !betaState.loading && betaState.alerts.length === 0 && betaState.mainText !== initial.mainText, { clicked: betaClick, waitOk: betaWait.ok, active: betaState.active, mainExcerpt: betaState.mainText.slice(0, 260), alerts: betaState.alerts });
  addCheck(checks, "browser.builtin.beta_switch_nav_still_two_in_order", labels(betaState.nav).length === 2 && /Alpha$/.test(labels(betaState.nav)[0] || "") && /Beta$/.test(labels(betaState.nav)[1] || ""), labels(betaState.nav));
  addCheck(checks, "browser.builtin.beta_switch_same_document", betaMarker.sameDocument && betaMarker.sameShell && betaMarker.markerMatch && betaMarker.perfNavCount === 1, betaMarker);

  const betaLocal = await localInteraction();
  const betaLocalMarker = await checkMarker(marker);
  const betaLocalEnd = active.requests.length;
  addCheck(
    checks,
    "browser.builtin.beta_local_interaction_state_changed",
    betaLocal.changed && betaLocal.activeAfter === betaLocal.activeBefore && /Beta$/.test(betaLocal.activeAfter || "") && /BETA/.test(betaLocal.afterText || "") && betaLocal.alertsAfter.length === 0,
    betaLocal,
  );
  addCheck(checks, "browser.builtin.beta_local_same_document", betaLocalMarker.sameDocument && betaLocalMarker.sameShell && betaLocalMarker.markerMatch, betaLocalMarker);

  const commandsStart = active.requests.length;
  const paletteInitial = await openPalette();
  addCheck(
    checks,
    "browser.builtin.palette_lists_two_commands_in_module_order",
    paletteInitial.open === true && paletteInitial.options.length === 2
      && /^sample-alpha\b/.test(paletteInitial.options[0]?.source || "") && /alpha/i.test(`${paletteInitial.options[0]?.title || ""} ${paletteInitial.options[0]?.text || ""}`)
      && /^sample-beta\b/.test(paletteInitial.options[1]?.source || "") && /beta/i.test(`${paletteInitial.options[1]?.title || ""} ${paletteInitial.options[1]?.text || ""}`),
    paletteInitial,
  );
  const alphaCommand = await executeQuery("Alpha", true);
  const betaCommand = await executeQuery("Beta", false);
  await sleep(350);
  const commandsEnd = active.requests.length;
  const finalState = await readState();
  const finalMarker = await checkMarker(marker);

  addCheck(
    checks,
    "browser.builtin.alpha_command_search_execute_notify",
    alphaCommand.error === null && alphaCommand.options.length === 1
      && /^sample-alpha\b/.test(alphaCommand.options[0]?.source || "")
      && /alpha/i.test(`${alphaCommand.options[0]?.title || ""} ${alphaCommand.options[0]?.text || ""}`)
      && alphaCommand.dialogClosedAfterExecute === true
      && alphaCommand.toastAfter === alphaCommand.toastBefore + 1
      && /alpha/i.test(alphaCommand.newToast?.text || ""),
    alphaCommand,
  );
  addCheck(
    checks,
    "browser.builtin.beta_command_search_execute_notify",
    betaCommand.error === null && betaCommand.options.length === 1
      && /^sample-beta\b/.test(betaCommand.options[0]?.source || "")
      && /beta/i.test(`${betaCommand.options[0]?.title || ""} ${betaCommand.options[0]?.text || ""}`)
      && betaCommand.dialogClosedAfterExecute === true
      && betaCommand.toastAfter === betaCommand.toastBefore + 1
      && /beta/i.test(betaCommand.newToast?.text || ""),
    betaCommand,
  );
  addCheck(
    checks,
    "browser.builtin.commands_keep_view_and_same_document",
    /Beta$/.test(finalState.active || "") && /BETA/.test(finalState.mainText || "") && finalMarker.sameDocument && finalMarker.sameShell && finalMarker.markerMatch && finalMarker.perfNavCount === 1,
    { active: finalState.active, mainExcerpt: finalState.mainText.slice(0, 180), marker: finalMarker, alerts: finalState.alerts },
  );
  addCheck(
    checks,
    "browser.builtin.single_top_level_navigation",
    active.topNavs.length === baseline.topNavs && finalMarker.perfNavCount === 1 && active.contextsCleared === baseline.contextsCleared,
    { topNavsBefore: baseline.topNavs, topNavsAfter: active.topNavs, contextsBefore: baseline.contextsCleared, contextsAfter: active.contextsCleared, topNavUrls: active.topNavs.map((item) => item.url), navigationEntryCount: finalMarker.perfNavCount },
  );
  addCheck(checks, "browser.builtin.no_runtime_exceptions", active.exceptions.length === 0, { exceptions: active.exceptions, consoleErrors: active.consoleErrors });

  return {
    checks,
    evidence: {
      url: config.builtinUrl,
      initial,
      alphaLocal,
      betaClick,
      betaState,
      betaLocal,
      paletteInitial,
      alphaCommand,
      betaCommand,
      finalState,
      markers: { installed: markerInstalled, alphaLocal: alphaLocalCheck, betaSwitch: betaMarker, betaLocal: betaLocalMarker, final: finalMarker },
      baseline,
      marks: { initialEnd, alphaLocalEnd, betaStart, betaEnd, betaLocalEnd, commandsStart, commandsEnd },
      requests: requestSummary(active.requests),
      topNavs: active.topNavs,
      exceptions: active.exceptions,
      consoleErrors: active.consoleErrors,
    },
  };
}

async function scenarioDefault() {
  const checks = [];
  const active = resetTracker();
  await send("Page.navigate", { url: config.previewUrl });
  await sleep(250);
  const wait = await waitValue(
    readState,
    (state) => state?.shell === true && state.nav.length >= 4 && !state.loading && /运行总览/.test(state.active || ""),
    10000,
    120,
  );
  await sleep(550);
  const initial = wait.value || await readState();
  const expectedSections = [
    { heading: "运行", labels: ["运行总览"] },
    { heading: "资源库", labels: ["界面能力目录", "实验工作台"] },
    { heading: "设置", labels: ["偏好与能力"] },
  ];
  const normalizedSections = (initial.sections || []).filter((section) => section.labels.length > 0).map((section) => ({ heading: section.heading, labels: section.labels }));
  const sectionsOk = JSON.stringify(normalizedSections) === JSON.stringify(expectedSections);
  const noSampleLabels = !labels(initial.nav).some((label) => /sample|alpha|beta|示例/i.test(label || ""));
  addCheck(checks, "browser.default.shell_and_fixture_initial_view", initial.shell === true && wait.ok && /运行总览/.test(initial.active || "") && /把每一次运行|运行总览/.test(initial.mainText || "") && initial.alerts.length === 0, { waitOk: wait.ok, active: initial.active, mainExcerpt: initial.mainText.slice(0, 200) });
  addCheck(checks, "browser.default.fixture_nav_four_entries_in_three_groups", sectionsOk && labels(initial.nav).length === 4 && noSampleLabels, { sections: normalizedSections, nav: labels(initial.nav) });

  const palette = await openPalette();
  const sourcePrefixes = (palette.options || []).map((option) => (option.source || "").split("·")[0].trim());
  addCheck(
    checks,
    "browser.default.palette_five_fixture_commands_no_samples",
    palette.open === true && palette.options.length === 5 && !sourcePrefixes.some((source) => /sample-alpha|sample-beta/i.test(source))
      && (palette.options || []).every((option) => !/sample-alpha|sample-beta|示例 Alpha|示例 Beta/i.test(option.text || "")),
    { options: palette.options, meta: palette.meta },
  );
  await send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
  const escapeWait = await waitValue(readPalette, (value) => value?.open === false, 2000, 80);
  const finalState = await readState();
  addCheck(checks, "browser.default.escape_closes_palette_view_stays_fixture", escapeWait.ok && /运行总览/.test(finalState.active || "") && finalState.alerts.length === 0, { closed: escapeWait.ok, active: finalState.active });
  addCheck(checks, "browser.default.no_runtime_exceptions", active.exceptions.length === 0, { exceptions: active.exceptions, consoleErrors: active.consoleErrors });
  return {
    checks,
    evidence: {
      url: config.previewUrl,
      initial,
      palette,
      finalState,
      requests: requestSummary(active.requests),
      exceptions: active.exceptions,
      consoleErrors: active.consoleErrors,
      topNavs: active.topNavs,
    },
  };
}

async function faultMode(mode) {
  const active = resetTracker();
  const url = `${config.harnessUrl}?fault=${mode}`;
  await send("Page.navigate", { url });
  await sleep(200);
  const ready = await waitValue(
    () => evalValue("Boolean(window.__verify91Harness && window.__verify91Harness.ready)"),
    (value) => value === true,
    10000,
    100,
  );
  const meta = await evalValue(`(() => {
    const h = window.__verify91Harness;
    return h ? { ready: h.ready, fault: h.fault, contract: h.contract, runtimeError: h.runtimeError, goodLazyFlags: h.goodLazyFlags } : null;
  })()`);
  if (mode === "none") {
    const wait = await waitValue(readState, (state) => state?.shell === true && labels(state.nav).length === 2 && !state.loading && /Alpha$/.test(state.active || "") && /ALPHA/.test(state.mainText || ""), 8000, 100);
    const initial = wait.value || await readState();
    const marker = `v91-fault-none-${Date.now()}`;
    const markerInstalled = await installMarker(marker);
    const betaClick = await clickNav("beta");
    const betaWait = await waitValue(readState, (state) => /Beta$/.test(state.active || "") && !state.loading && /BETA/.test(state.mainText || ""), 5000, 100);
    const betaState = betaWait.value || await readState();
    const betaMarker = await checkMarker(marker);
    const alphaClick = await clickNav("alpha");
    const alphaWait = await waitValue(readState, (state) => /Alpha$/.test(state.active || "") && !state.loading && /ALPHA/.test(state.mainText || ""), 5000, 100);
    const alphaAgain = alphaWait.value || await readState();
    const alphaMarker = await checkMarker(marker);
    return {
      mode, ready: ready.ok, meta, url,
      initial, betaClick, betaState, alphaClick, alphaAgain,
      afterSwitch: betaState, afterReturn: alphaAgain,
      markers: { installed: markerInstalled, beta: betaMarker, alphaAgain: alphaMarker, final: alphaMarker },
      requests: requestSummary(active.requests), exceptions: active.exceptions, consoleErrors: active.consoleErrors, topNavs: active.topNavs,
    };
  }
  const expectedGood = mode === "alpha" ? /BETA/ : /ALPHA/;
  const initialWait = await waitValue(
    readState,
    (state) => state?.shell === true && labels(state.nav).length === 2 && !state.loading && (
      mode === "alpha"
        ? state.alerts.some((text) => text.includes(`${mode === "alpha" ? "VERIFY91_INJECTED_FAULT_sample-alpha" : "VERIFY91_INJECTED_FAULT_sample-beta"}`))
        : /Alpha$/.test(state.active || "") && expectedGood.test(state.mainText || "")
    ),
    8000,
    100,
  );
  const initial = initialWait.value || await readState();
  const marker = `v91-fault-${mode}-${Date.now()}`;
  const markerInstalled = await installMarker(marker);
  let afterSwitch = null;
  let afterReturn = null;
  let afterFaultAgain = null;
  let switchClick = null;
  let returnClick = null;
  let againClick = null;
  if (mode === "alpha") {
    switchClick = await clickNav("beta");
    const switchWait = await waitValue(
      readState,
      (state) => /Beta$/.test(state.active || "") && !state.loading && /BETA/.test(state.mainText || "") && state.alerts.length === 0,
      7000,
      100,
    );
    afterSwitch = switchWait.value || await readState();
    returnClick = await clickNav("alpha");
    const returnWait = await waitValue(
      readState,
      (state) => /alpha/i.test(state.active || "") && !state.loading && state.alerts.some((text) => text.includes("VERIFY91_INJECTED_FAULT_sample-alpha")),
      7000,
      100,
    );
    afterReturn = returnWait.value || await readState();
    againClick = await clickNav("beta");
    const againWait = await waitValue(
      readState,
      (state) => /Beta$/.test(state.active || "") && !state.loading && /BETA/.test(state.mainText || "") && state.alerts.length === 0,
      7000,
      100,
    );
    afterFaultAgain = againWait.value || await readState();
  } else {
    switchClick = await clickNav("beta");
    const switchWait = await waitValue(
      readState,
      (state) => /beta/i.test(state.active || "") && !state.loading && state.alerts.some((text) => text.includes("VERIFY91_INJECTED_FAULT_sample-beta")),
      7000,
      100,
    );
    afterSwitch = switchWait.value || await readState();
    returnClick = await clickNav("alpha");
    const returnWait = await waitValue(
      readState,
      (state) => /Alpha$/.test(state.active || "") && !state.loading && /ALPHA/.test(state.mainText || "") && state.alerts.length === 0,
      7000,
      100,
    );
    afterReturn = returnWait.value || await readState();
  }
  const finalMarker = await checkMarker(marker);
  return {
    mode, ready: ready.ok, meta, url, initial,
    switchClick, afterSwitch,
    returnClick, afterReturn,
    againClick, afterFaultAgain,
    markers: { installed: markerInstalled, final: finalMarker },
    requests: requestSummary(active.requests), exceptions: active.exceptions, consoleErrors: active.consoleErrors, topNavs: active.topNavs,
  };
}

async function scenarioFaults() {
  const none = await faultMode("none");
  const alpha = await faultMode("alpha");
  const beta = await faultMode("beta");
  return { none, alpha, beta };
}

const result = { driverError: null, builtin: null, defaultPreview: null, faults: null, cdp: {} };

try {
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable", { maxPostDataSize: 1024 });
  await send("Network.setCacheDisabled", { cacheDisabled: true });
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  const version = await send("Browser.getVersion");
  result.cdp = { browser: version.product, protocolVersion: version.protocolVersion, userAgent: version.userAgent };
  result.builtin = await scenarioBuiltin();
  result.defaultPreview = await scenarioDefault();
  result.faults = await scenarioFaults();
} catch (error) {
  result.driverError = error instanceof Error ? `${error.message}\n${error.stack || ""}` : String(error);
} finally {
  try { ws.close(); } catch { /* ignore */ }
}

process.stdout.write(`\n@@V91_JSON_BEGIN@@\n${JSON.stringify(result)}\n@@V91_JSON_END@@\n`);
process.exit(0);
