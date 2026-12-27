import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  capabilityReason,
  isModuleEnabled,
  listCommands,
  listNavigation,
  missingCapabilities,
  resolveView,
} from "../core/registry";
import type {
  CommandEntry,
  ModuleContext,
  NavigationGroup,
  NotificationInput,
  ShellNotification,
} from "../core/registry";
import { Badge, Button, EmptyState } from "../shared/ui";
import { BrandMark } from "./BrandMark";
import { CommandPalette } from "./CommandPalette";
import { ErrorBoundary } from "./ErrorBoundary";
import { HarnessRail } from "./HarnessRail";
import { Glyph } from "./icons";
import type { GlyphName } from "./icons";
import type { AppShellProps, ConnectedHarness } from "./types";
import { safeErrorText } from "../app/ErrorBoundary";
import "../styles/tokens.css";
import "./shell.css";

const GROUPS: readonly { id: NavigationGroup; title: string; caption: string; icon: GlyphName }[] = [
  { id: "run", title: "运行", caption: "RUN", icon: "play" },
  { id: "library", title: "资源库", caption: "LIBRARY", icon: "layers" },
  { id: "settings", title: "设置", caption: "SETTINGS", icon: "settings" },
];

const TONE_MARK: Record<ShellNotification["tone"], string> = {
  info: "i",
  success: "✓",
  warning: "!",
  error: "×",
};

const NO_HARNESSES: readonly ConnectedHarness[] = [];

function describeError(error: Error): string {
  return safeErrorText(error);
}

/** App shell: renders only host-supplied registry and context; never imports a feature module. */
export function AppShell({
  registry,
  navigation,
  capabilities,
  toolbar,
  subnav,
  sidebarAction,
  harnesses = NO_HARNESSES,
  appName = "Software Engine",
  subtitle = "模块工作台",
  defaultInspectorOpen = true,
}: AppShellProps) {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [inspectorOpen, setInspectorOpen] = useState(defaultInspectorOpen);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [notifications, setNotifications] = useState<ShellNotification[]>([]);
  const [notificationsOpen, setNotificationsOpen] = useState(true);
  const notificationSequence = useRef(0);
  const commandTrigger = useRef<HTMLButtonElement>(null);
  const wasPaletteOpen = useRef(false);
  const leaveGuard = useRef<(() => boolean) | null>(null);
  const registerLeaveGuard = useCallback((guard: (() => boolean) | null): void => {
    leaveGuard.current = guard;
  }, []);
  const guardedNavigate = useCallback((location: typeof navigation.location): void => {
    const guard = leaveGuard.current;
    if (guard !== null && !guard()) return;
    navigation.navigate(location);
  }, [navigation]);

  const notify = useCallback((input: NotificationInput): void => {
    notificationSequence.current += 1;
    const title = input.title.trim() || "来自模块的通知";
    setNotifications((current) => [...current, {
      id: `se-notification-${notificationSequence.current}`,
      tone: input.tone ?? "info",
      title,
      ...(input.message !== undefined ? { message: input.message } : {}),
    }]);
    setNotificationsOpen(true);
  }, []);

  const navigationEntries = useMemo(() => listNavigation(registry, capabilities), [registry, capabilities]);
  const commands = useMemo(() => listCommands(registry, capabilities), [registry, capabilities]);
  const enabledCount = useMemo(
    () => registry.modules.filter((module) => isModuleEnabled(module, capabilities)).length,
    [registry, capabilities],
  );
  const unavailableModules = useMemo(() => registry.modules
    .filter((module) => !isModuleEnabled(module, capabilities))
    .map((module) => ({
      id: module.id,
      title: module.title,
      missing: missingCapabilities(module, capabilities).map((marker) => ({
        marker,
        reason: capabilityReason(capabilities, marker),
      })),
    })), [registry, capabilities]);
  const context = useMemo<ModuleContext>(() => ({
    capabilities,
    location: navigation.location,
    navigate: guardedNavigate,
    registerLeaveGuard,
    notify,
  }), [capabilities, guardedNavigate, navigation.location, notify, registerLeaveGuard]);

  const closePalette = useCallback((): void => setPaletteOpen(false), []);
  const executeCommand = useCallback((entry: CommandEntry): void => {
    setPaletteOpen(false);
    void Promise.resolve()
      .then(() => entry.run(context))
      .catch((error: unknown) => {
        notify({
          tone: "error",
          title: "命令执行失败",
          message: error instanceof Error ? describeError(error) : String(error),
        });
      });
  }, [context, notify]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (wasPaletteOpen.current && !paletteOpen) commandTrigger.current?.focus();
    wasPaletteOpen.current = paletteOpen;
  }, [paletteOpen]);

  const resolution = resolveView(registry, navigation.location, capabilities);
  const locationKey = `${navigation.location.moduleId}:${navigation.location.viewId}`;
  const firstAvailable = navigationEntries[0];

  const renderViewFallback = (error: Error, retry: () => void): ReactNode => (
    <div className="se-shell__recovery" role="alert">
      <span className="se-shell__recovery-mark"><Glyph name="spark" size={24} /></span>
      <span className="se-shell__eyebrow">ISOLATED RECOVERY</span>
      <h1>这个视图暂时没有响应</h1>
      <p>应用壳仍在工作。可以重试当前视图，或从左侧切换到其他可用模块。</p>
      <code>{describeError(error)}</code>
      <Button variant="primary" onClick={retry}>重试当前视图</Button>
    </div>
  );

  const renderInspectorFallback = (error: Error, retry: () => void): ReactNode => (
    <div className="se-shell__inspector-error" role="alert">
      <strong>检查器内容未能显示</strong>
      <p>{describeError(error)}</p>
      <Button size="sm" variant="secondary" onClick={retry}>重试检查器</Button>
    </div>
  );

  return (
    <div className="se-shell" data-testid="app" data-sidebar-open={sidebarOpen} data-inspector-open={inspectorOpen}>
      <aside id="se-shell-sidebar" className="se-shell__sidebar" aria-label="侧栏">
        <div className="se-shell__brand">
          <BrandMark className="se-shell__brand-mark" />
          <span className="se-shell__brand-text">
            <strong>{appName}</strong>
            <small>{subtitle}</small>
          </span>
        </div>
        {sidebarAction ? (
          <button
            type="button"
            className="se-shell__sidebar-action"
            aria-label={sidebarAction.label}
            title={sidebarAction.title ?? (sidebarAction.detail ? `${sidebarAction.label}，${sidebarAction.detail}` : sidebarAction.label)}
            onClick={sidebarAction.onClick}
          >
            <span className="se-shell__sidebar-action-icon" aria-hidden="true"><Glyph name="chevronLeft" size={17} /></span>
            <span className="se-shell__sidebar-action-copy">
              <strong>{sidebarAction.label}</strong>
              {sidebarAction.detail ? <small>{sidebarAction.detail}</small> : null}
            </span>
          </button>
        ) : null}
        <div className="se-shell__rule" aria-hidden="true" />
        <nav className="se-shell__navigation" aria-label="主导航">
          {GROUPS.map((group) => {
            const entries = navigationEntries.filter((entry) => entry.group === group.id);
            if (entries.length === 0) return null;
            return (
              <section key={group.id} className="se-shell__group" aria-labelledby={`se-group-${group.id}`}>
                <div className="se-shell__group-heading">
                  <h2 id={`se-group-${group.id}`}>{group.title}</h2>
                  <span>{group.caption} / {String(entries.length).padStart(2, "0")}</span>
                </div>
                <div className="se-shell__group-list">
                  {entries.map((entry) => {
                    const active = navigation.location.moduleId === entry.moduleId && navigation.location.viewId === entry.viewId;
                    return (
                      <button
                        key={`${entry.moduleId}:${entry.viewId}`}
                        type="button"
                        className="se-shell__nav-item"
                        aria-label={entry.title}
                        aria-current={active ? "page" : undefined}
                        title={entry.title}
                        onClick={() => guardedNavigate({ moduleId: entry.moduleId, viewId: entry.viewId })}
                      >
                        <span className="se-shell__nav-icon" aria-hidden="true">{entry.icon ?? <Glyph name={group.icon} />}</span>
                        <span className="se-shell__nav-label">{entry.title}</span>
                        <span className="se-shell__nav-arrow" aria-hidden="true"><Glyph name="chevronRight" size={14} /></span>
                      </button>
                    );
                  })}
                </div>
              </section>
            );
          })}
          {navigationEntries.length === 0 ? (
            <div className="se-shell__sidebar-empty">
              <span className="se-shell__eyebrow">NO MODULES</span>
              <p>当前能力上下文下没有可用的导航视图。</p>
            </div>
          ) : null}
          {unavailableModules.length > 0 ? (
            <section className="se-shell__unavailable" aria-label="未启用的模块" data-testid="unavailable-modules">
              <h2>未启用</h2>
              <ul>
                {unavailableModules.map((module) => (
                  <li key={module.id} data-module-disabled={module.id}>
                    <strong>{module.title}</strong>
                    {module.missing.map((item) => (
                      <span key={item.marker} data-missing-capability={item.marker}>{item.marker}：{item.reason}</span>
                    ))}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </nav>
        <HarnessRail harnesses={harnesses} />
        <div className="se-shell__sidebar-foot">
          <div className="se-shell__readiness" title={`${registry.modules.length} 个已注册模块`}>
            <span className="se-shell__pulse" aria-hidden="true" />
            <span className="se-shell__brand-text">
              <strong>壳已就绪</strong>
              <small>{enabledCount} 个模块可用 · {registry.capabilities.length} 项能力声明</small>
            </span>
          </div>
          <button
            type="button"
            className="se-shell__rail-toggle"
            aria-label={sidebarOpen ? "折叠侧栏" : "展开侧栏"}
            aria-expanded={sidebarOpen}
            aria-controls="se-shell-sidebar"
            title={sidebarOpen ? "折叠侧栏" : "展开侧栏"}
            onClick={() => setSidebarOpen((open) => !open)}
          >
            <Glyph name={sidebarOpen ? "chevronLeft" : "chevronRight"} size={17} />
          </button>
        </div>
        <p className="se-shell__rail-caption" aria-hidden="true">NAV<br />IGATE</p>
      </aside>

      <div className="se-shell__workspace">
        <header className="se-shell__topbar">
          <div className="se-shell__toolbar-slot se-shell__toolbar-slot--leading">{toolbar?.leading}</div>
          <div className="se-shell__toolbar-slot se-shell__toolbar-slot--center">{toolbar?.center}</div>
          <div className="se-shell__toolbar-slot se-shell__toolbar-slot--trailing">{toolbar?.trailing}</div>
          <div className="se-shell__actions">
            <button
              ref={commandTrigger}
              type="button"
              className="se-shell__command-trigger"
              aria-label="打开命令面板"
              aria-haspopup="dialog"
              aria-expanded={paletteOpen}
              onClick={() => setPaletteOpen(true)}
            >
              <Glyph name="search" size={17} />
              <span>搜索或运行命令</span>
              <kbd>Ctrl K</kbd>
            </button>
            <button
              type="button"
              className="se-shell__tool-button"
              aria-label={notifications.length > 0 ? `通知，${notifications.length} 条` : "通知"}
              aria-expanded={notifications.length > 0 ? notificationsOpen : undefined}
              title="通知"
              disabled={notifications.length === 0}
              onClick={() => setNotificationsOpen((open) => !open)}
            >
              <Glyph name="bell" size={18} />
              {notifications.length > 0 ? <span className="se-shell__count">{notifications.length}</span> : null}
            </button>
            <span className="se-shell__actions-rule" aria-hidden="true" />
            <button
              type="button"
              className="se-shell__inspector-toggle"
              aria-label={inspectorOpen ? "折叠检查器" : "展开检查器"}
              aria-expanded={inspectorOpen}
              aria-controls="se-shell-inspector"
              onClick={() => setInspectorOpen((open) => !open)}
            >
              <Glyph name="inspector" size={18} />
              <span>检查器</span>
            </button>
          </div>
        </header>

        {subnav ? <div className="se-shell__subnav-slot">{subnav}</div> : null}
        <main id="se-shell-main" className="se-shell__canvas" tabIndex={-1}>
          {resolution.status === "available" ? (
            <ErrorBoundary key={locationKey} resetKey={locationKey} className="se-shell__view-boundary" renderFallback={renderViewFallback}>
              <Suspense fallback={
                <div className="se-shell__view-loading" role="status" aria-live="polite">
                  <span className="se-shell__loading-mark" aria-hidden="true"><Glyph name="layers" size={24} /></span>
                  <span className="se-shell__eyebrow">LOADING CONTRIBUTION</span>
                  <strong>正在加载「{resolution.view.title}」</strong>
                  <p>视图由模块按需提供，其余区域保持可用。</p>
                </div>
              }>
                <resolution.view.component context={context} />
              </Suspense>
            </ErrorBoundary>
          ) : resolution.status === "disabled" ? (
            <div className="se-shell__state" data-view-status="disabled">
              <EmptyState
                headingLevel={2}
                title="当前能力还没有开启"
                description={(
                  <span>
                    视图「{resolution.view.title}」需要以下能力；视图加载器保持休眠。
                    <span className="se-shell__missing-list">
                      {resolution.missing.map((marker) => (
                        <span key={marker}><code>{marker}</code>：{capabilityReason(capabilities, marker)}</span>
                      ))}
                    </span>
                  </span>
                )}
                action={firstAvailable ? <Button variant="secondary" onClick={() => guardedNavigate({ moduleId: firstAvailable.moduleId, viewId: firstAvailable.viewId })}>前往可用视图</Button> : undefined}
              />
            </div>
          ) : (
            <div className="se-shell__state" data-view-status="unknown">
              <EmptyState
                headingLevel={2}
                title="没有找到这个视图"
                description={<span>位置 <code>{navigation.location.moduleId} / {navigation.location.viewId}</code> 不在当前注册表中，或已被移除。没有贡献被加载。</span>}
                action={firstAvailable ? <Button variant="secondary" onClick={() => guardedNavigate({ moduleId: firstAvailable.moduleId, viewId: firstAvailable.viewId })}>回到第一个可用视图</Button> : undefined}
              />
            </div>
          )}
        </main>
      </div>

      {inspectorOpen ? (
        <aside id="se-shell-inspector" className="se-shell__inspector" aria-label="检查器">
          <header className="se-shell__inspector-head">
            <div>
              <span className="se-shell__eyebrow">INSPECTOR / CONTEXT</span>
              <h2>{resolution.status === "available" && resolution.inspector ? resolution.inspector.title : "检查器"}</h2>
            </div>
            <button type="button" className="se-shell__inspector-close" aria-label="折叠检查器" title="折叠检查器" onClick={() => setInspectorOpen(false)}>
              <Glyph name="x" size={17} />
            </button>
          </header>
          <div className="se-shell__inspector-body">
            {resolution.status === "available" ? (
              resolution.inspector ? (
                <ErrorBoundary resetKey={locationKey} className="se-shell__inspector-boundary" renderFallback={renderInspectorFallback}>
                  <Suspense fallback={<p className="se-shell__inspector-note" role="status">正在加载检查器…</p>}>
                    <resolution.inspector.component context={context} />
                  </Suspense>
                </ErrorBoundary>
              ) : (
                <div className="se-shell__inspector-empty">
                  <span className="se-shell__empty-glyph"><Glyph name="inspector" size={22} /></span>
                  <strong>此视图没有检查器</strong>
                  <p>模块「{resolution.module.title}」没有为当前视图声明可选检查器贡献，画布不会被占用。</p>
                </div>
              )
            ) : (
              <div className="se-shell__inspector-empty">
                <span className="se-shell__empty-glyph"><Glyph name="inspector" size={22} /></span>
                <strong>{resolution.status === "disabled" ? "检查器当前不可用" : "等待一个有效视图"}</strong>
                <p>{resolution.status === "disabled" ? "该模块所需的能力标记未全部开启，检查器贡献没有被实例化。" : "从左侧选择一个可用视图后，这里会显示对应模块的检查器贡献。"}</p>
              </div>
            )}
            <div className="se-shell__context-card">
              <div className="se-shell__context-title"><span>当前上下文</span><Badge tone={resolution.status === "available" ? "success" : "warning"}>{resolution.status === "available" ? "可用" : resolution.status === "disabled" ? "能力不足" : "未知位置"}</Badge></div>
              <dl>
                <div><dt>位置</dt><dd>{navigation.location.moduleId} / {navigation.location.viewId}</dd></div>
                <div><dt>能力</dt><dd>{capabilities.active.length > 0 ? capabilities.active.join(" · ") : "未激活"}</dd></div>
              </dl>
            </div>
          </div>
        </aside>
      ) : null}

      <div className="se-shell__toasts" aria-label="通知" aria-live="polite" data-empty={notifications.length === 0 || !notificationsOpen}>
        {notificationsOpen ? notifications.map((notification) => (
          <article key={notification.id} className="se-shell__toast" data-tone={notification.tone} role={notification.tone === "error" ? "alert" : "status"}>
            <span className="se-shell__toast-mark" aria-hidden="true">{TONE_MARK[notification.tone]}</span>
            <div className="se-shell__toast-body">
              <strong>{notification.title}</strong>
              {notification.message ? <p>{notification.message}</p> : null}
            </div>
            <button type="button" className="se-shell__toast-close" aria-label={`关闭通知：${notification.title}`} onClick={() => setNotifications((current) => current.filter((item) => item.id !== notification.id))}>
              <Glyph name="x" size={16} />
            </button>
          </article>
        )) : null}
      </div>

      {paletteOpen ? <CommandPalette commands={commands} onClose={closePalette} onExecute={executeCommand} /> : null}
    </div>
  );
}
