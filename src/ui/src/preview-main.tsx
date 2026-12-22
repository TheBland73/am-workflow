import { StrictMode, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";
import {
  applyTheme,
  Badge,
  Button,
  Callout,
  EmptyState,
  IconButton,
  ListRow,
  Section,
} from "./shared/ui";
import type { BadgeTone, ThemePreference } from "./shared/ui";
import "./preview.css";

const ICONS = {
  arrowUpRight: (
    <>
      <path d="M7 17 17 7" />
      <path d="M8 7h9v9" />
    </>
  ),
  check: <path d="m5 12 4.5 4.5L19 7" />,
  layers: (
    <>
      <path d="m12 3 9 5-9 5-9-5 9-5Z" />
      <path d="m3 12 9 5 9-5" />
      <path d="m3 16 9 5 9-5" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="10" width="14" height="10" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3" />
    </>
  ),
  monitor: (
    <>
      <rect x="3" y="4" width="18" height="12" rx="2" />
      <path d="M8 20h8M12 16v4" />
    </>
  ),
  moon: <path d="M20 15.2A8.5 8.5 0 0 1 8.8 4a8.5 8.5 0 1 0 11.2 11.2Z" />,
  more: (
    <>
      <circle cx="5" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="12" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="19" cy="12" r="1" fill="currentColor" stroke="none" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m16 16 4.5 4.5" />
    </>
  ),
  sliders: (
    <>
      <path d="M4 7h8M16 7h4M4 17h3M11 17h9" />
      <circle cx="14" cy="7" r="2" />
      <circle cx="9" cy="17" r="2" />
    </>
  ),
  sparkles: (
    <>
      <path d="m12 3 1.5 4.5L18 9l-4.5 1.5L12 15l-1.5-4.5L6 9l4.5-1.5L12 3Z" />
      <path d="m19 15 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15Z" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
    </>
  ),
  trash: (
    <>
      <path d="M4 7h16M9 7V4h6v3M6.5 7l.8 13h9.4l.8-13M10 11v5M14 11v5" />
    </>
  ),
} as const satisfies Record<string, ReactNode>;

type IconName = keyof typeof ICONS;

function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {ICONS[name]}
    </svg>
  );
}

const THEME_OPTIONS: ReadonlyArray<{ value: ThemePreference; label: string; icon: IconName }> = [
  { value: "light", label: "浅色", icon: "sun" },
  { value: "system", label: "系统", icon: "monitor" },
  { value: "dark", label: "深色", icon: "moon" },
];

function initialTheme(): ThemePreference {
  const value = new URLSearchParams(window.location.search).get("theme");
  return value === "light" || value === "dark" || value === "system" ? value : "system";
}

interface QueueItem {
  id: string;
  title: string;
  description: string;
  icon: IconName;
  tone: BadgeTone;
  status: string;
  disabled?: boolean;
}

const QUEUE_ITEMS: readonly QueueItem[] = [
  {
    id: "audit",
    title: "可访问性审查",
    description: "7 个组件 · 刚刚更新",
    icon: "sliders",
    tone: "success",
    status: "通过",
  },
  {
    id: "snapshot",
    title: "主题变量快照",
    description: "等待可用的执行器",
    icon: "layers",
    tone: "warning",
    status: "排队",
  },
  {
    id: "archive",
    title: "历史报告归档",
    description: "只读记录 · 保留 30 天",
    icon: "lock",
    tone: "neutral",
    status: "已归档",
    disabled: true,
  },
];

const SWATCHES: ReadonlyArray<{ key: string; label: string }> = [
  { key: "canvas", label: "BG" },
  { key: "surface", label: "SURFACE" },
  { key: "text", label: "INK" },
  { key: "accent", label: "ACCENT" },
  { key: "success", label: "SUCCESS" },
  { key: "warning", label: "WARNING" },
  { key: "danger", label: "DANGER" },
];

function scrollToId(id: string) {
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  document.getElementById(id)?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
}

function FoundationPreview() {
  const [theme, setTheme] = useState<ThemePreference>(initialTheme);
  const [selected, setSelected] = useState("audit");

  useEffect(() => applyTheme(theme), [theme]);

  return (
    <div className="pv">
      <div className="pv__wash pv__wash--top" aria-hidden="true" />
      <div className="pv__wash pv__wash--bottom" aria-hidden="true" />

      <div className="pv__frame">
        <header className="pv-top">
          <a className="pv-brand" href="#top" aria-label="SE Interface System，回到顶部">
            <span className="pv-brand__mark" aria-hidden="true">SE</span>
            <span>
              <span className="pv-brand__name">Software Engine <i>/</i> Interface System</span>
              <span className="pv-brand__sub">DESIGN FOUNDATION · VOL. 01</span>
            </span>
          </a>

          <div className="pv-top__note" aria-hidden="true">
            <span className="pv-top__status"><span className="pv-top__dot" />DEV PREVIEW</span>
            <span>仅开发评审</span>
          </div>

          <div className="pv-theme" role="group" aria-label="预览外观">
            {THEME_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                className="pv-theme__btn"
                aria-pressed={theme === option.value}
                onClick={() => setTheme(option.value)}
              >
                <Icon name={option.icon} size={14} />
                <span>{option.label}</span>
              </button>
            ))}
          </div>
        </header>

        <main id="top">
          <section className="pv-hero" aria-labelledby="pv-hero-title">
            <div className="pv-hero__copy">
              <div className="pv-eyebrow">
                <span className="pv-eyebrow__index">01</span>
                <span>Interface Foundations</span>
                <span className="pv-eyebrow__line" aria-hidden="true" />
              </div>
              <h1 id="pv-hero-title" className="pv-hero__title">
                把复杂留给系统，<br />
                <span className="pv-hero__accent">把清晰交给人。</span>
              </h1>
              <p className="pv-hero__lede">
                <strong>七类基础组件，一套有语义的主题。</strong>
                让状态被看见，让操作有回应，让每一种界面都从容而清晰。
              </p>
              <div className="pv-hero__actions">
                <Button
                  size="lg"
                  iconAfter={<Icon name="arrowUpRight" />}
                  onClick={() => scrollToId("controls")}
                >
                  探索组件状态
                </Button>
                <Button
                  size="lg"
                  variant="secondary"
                  iconBefore={<Icon name={theme === "dark" ? "sun" : "moon"} />}
                  onClick={() => setTheme((current) => (current === "light" ? "dark" : "light"))}
                >
                  换个光线
                </Button>
              </div>
              <ul className="pv-hero__meta" aria-label="设计基础指标">
                <li><Icon name="check" size={13} />AA 文本对比度</li>
                <li><Icon name="check" size={13} />8 px 空间节律</li>
                <li><Icon name="check" size={13} />140 / 220 ms 动效</li>
              </ul>
            </div>

            <div className="pv-hero__art">
              <div className="pv-orbit" aria-hidden="true" />
              <Section
                className="pv-token-card"
                variant="translucent"
                title="语义，自有光。"
                description="同一组角色，在每一种光线下保持清晰。"
                icon={<Icon name="sparkles" />}
                actions={<Badge tone="accent">FOUNDATION 01</Badge>}
              >
                <div className="pv-palette" aria-label="语义色板">
                  {SWATCHES.map((swatch) => (
                    <div className="pv-swatch" key={swatch.key}>
                      <span className={`pv-swatch__disc pv-swatch__disc--${swatch.key}`} />
                      <span className="pv-swatch__name">{swatch.label}</span>
                    </div>
                  ))}
                </div>
                <div className="pv-type">
                  <span className="pv-type__sample" aria-hidden="true">Aa</span>
                  <div className="pv-type__copy">
                    <span className="pv-type__eyebrow">TYPE HIERARCHY</span>
                    <span className="pv-type__title">清晰，自有轻重。</span>
                  </div>
                  <span className="pv-type__detail">44 / 1.0</span>
                </div>
              </Section>
            </div>
          </section>

          <div className="pv-board" aria-label="基础组件陈列">
            <Section
              className="pv-span-7 pv-queue"
              title="运行队列"
              description="可选择的条目，一眼看清当前状态。"
              icon={<Icon name="layers" />}
              actions={
                <>
                  <IconButton
                    label="筛选运行队列"
                    icon={<Icon name="sliders" />}
                    variant="secondary"
                    size="sm"
                  />
                  <IconButton
                    label="更多队列操作"
                    icon={<Icon name="more" />}
                    variant="quiet"
                    size="sm"
                  />
                </>
              }
            >
              <div className="pv-queue__list">
                {QUEUE_ITEMS.map((item) => (
                  <ListRow
                    key={item.id}
                    title={item.title}
                    description={item.description}
                    leading={<Icon name={item.icon} />}
                    trailing={<Badge tone={item.tone}>{item.status}</Badge>}
                    selected={selected === item.id}
                    disabled={item.disabled}
                    onClick={() => setSelected(item.id)}
                  />
                ))}
              </div>
            </Section>

            <Section
              id="controls"
              className="pv-span-5 pv-controls"
              title="操作有回应"
              description="每个动作，都有清楚的分量与反馈。"
              icon={<Icon name="sliders" />}
            >
              <div className="pv-group">
                <div className="pv-group__label">BUTTON</div>
                <div className="pv-row">
                  <Button variant="primary">保存更改</Button>
                  <Button variant="secondary">预览</Button>
                  <Button variant="quiet">稍后</Button>
                  <Button variant="danger">停止运行</Button>
                </div>
                <div className="pv-row">
                  <Button variant="primary" loading loadingText="正在保存…">保存</Button>
                  <Button variant="secondary" disabled>已停用</Button>
                  <Button variant="quiet" disabled>稍后</Button>
                </div>
              </div>

              <div className="pv-group">
                <div className="pv-group__label">ICON BUTTON</div>
                <div className="pv-row">
                  <IconButton label="搜索运行" icon={<Icon name="search" />} variant="quiet" />
                  <IconButton
                    label="调整视图"
                    icon={<Icon name="sliders" />}
                    variant="secondary"
                  />
                  <IconButton label="删除草稿" icon={<Icon name="trash" />} variant="danger" />
                  <span className="pv-icon-hint">Tab 聚焦 · Enter 触发</span>
                </div>
              </div>

              <div className="pv-group">
                <div className="pv-group__label">BADGE</div>
                <div className="pv-row">
                  <Badge tone="neutral">草稿</Badge>
                  <Badge tone="accent">新建</Badge>
                  <Badge tone="success">通过</Badge>
                  <Badge tone="warning">等待</Badge>
                  <Badge tone="danger">失败</Badge>
                </div>
              </div>
            </Section>

            <Section
              className="pv-span-7 pv-feedback"
              title="反馈有轻重"
              description="从提示到警示，语气与层级随语境变化。"
              icon={<Icon name="plus" />}
              actions={<Badge tone="neutral">CALLOUT</Badge>}
            >
              <div className="pv-callouts">
                <Callout tone="info" title="语义主题已加载">
                  同一组变量，随环境切换。
                </Callout>
                <Callout tone="success" title="组件全部就绪">
                  七类基础组件均通过交互断言。
                </Callout>
                <Callout
                  tone="warning"
                  title="构建等待较久"
                  action={<Button size="sm" variant="secondary">查看</Button>}
                >
                  依赖缓存可能未命中，请查看日志。
                </Callout>
                <Callout tone="error" title="门禁未通过">
                  两项对比度检查仍需修复。
                </Callout>
              </div>
            </Section>

            <Section
              className="pv-span-5 pv-empty"
              title="留白，也有方向"
              description="空状态说清发生了什么，并把下一步放在手边。"
              icon={<Icon name="sparkles" />}
              actions={<Badge tone="neutral">EMPTY STATE</Badge>}
            >
              <EmptyState
                compact
                title="还没有运行记录"
                description="创建第一个运行，把清晰的步骤交给团队。"
                action={
                  <Button size="sm" iconBefore={<Icon name="plus" />}>
                    新建运行
                  </Button>
                }
              />
            </Section>
          </div>
        </main>

        <footer className="pv-footer">
          <span><span className="pv-footer__mark">SE / 01</span> · DEV-ONLY PREVIEW</span>
          <span>仅开发评审，不进入生产构建 · LIGHT / DARK</span>
        </footer>
      </div>
    </div>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Preview root element was not found.");

createRoot(root).render(
  <StrictMode>
    <FoundationPreview />
  </StrictMode>,
);
