import type { ReactNode } from "react";
import { Icon, type IconName } from "./icons";
import type { Tone } from "./run-format";

import { Crumbs } from "./crumbs";

export function PageHeader({
  eyebrow,
  title,
  facts,
  sub,
  right,
}: {
  eyebrow?: string;
  title: string;
  /** 标题下方的元信息带：状态、版本、更新时间等，可换行；与 sub 分工明确 */
  facts?: ReactNode;
  sub?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <header className="mc-head">
      <div className="mc-head-lead">
        {eyebrow ? <span className="mc-eyebrow">{eyebrow}</span> : null}
        {/* 位置面包屑跟在标题右侧：列表页只有两级时不渲染，详情页才出现 */}
        <div className="mc-title-row">
          <h1 className="mc-title">{title}</h1>
          <Crumbs />
        </div>
        {facts ? <div className="mc-head-facts">{facts}</div> : null}
        {sub ? <span className="mc-sub">{sub}</span> : null}
      </div>
      {right ? <div className="mc-head-right">{right}</div> : null}
    </header>
  );
}

export function Seg<T extends string>({
  items,
  value,
  onChange,
}: {
  items: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="mc-seg" role="tablist">
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          role="tab"
          aria-selected={item.value === value}
          className={`mc-seg-item${item.value === value ? " is-on" : ""}`}
          onClick={() => onChange(item.value)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

export function SearchBox({
  value,
  onChange,
  placeholder = "搜索",
  width = 200,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  width?: number;
}) {
  return (
    <label className="mc-search" style={{ width }}>
      <Icon name="search" size={13} />
      <input
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        aria-label={placeholder}
      />
    </label>
  );
}

export function IconButton({
  icon,
  label,
  onClick,
  disabled,
}: {
  icon: IconName;
  label: string;
  onClick?: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      className="mc-iconbtn"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
    >
      <Icon name={icon} size={14} />
    </button>
  );
}

export function Btn({
  children,
  primary,
  danger,
  onClick,
  disabled,
  type = "button",
}: {
  children: ReactNode;
  primary?: boolean;
  danger?: boolean;
  onClick?: () => void;
  disabled?: boolean;
  type?: "button" | "submit";
}) {
  return (
    <button
      type={type}
      className={`mc-btn${primary ? " is-primary" : ""}${danger ? " is-danger" : ""}`}
      onClick={onClick}
      disabled={disabled}
    >
      {children}
    </button>
  );
}

export function Dot({ tone }: { tone: Tone }) {
  return <span className={`mc-dot is-${tone}`} aria-hidden="true" />;
}

export function Chip({ tone, children }: { tone?: "on" | "ok" | "warn" | "bad"; children: ReactNode }) {
  return <span className={`mc-chip${tone ? ` is-${tone}` : ""}`}>{children}</span>;
}

export function Section({ label }: { label: string }) {
  return <div className="mc-section">{label}</div>;
}

export function KV({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="mc-kv">
      <span>{k}</span>
      <b>{v}</b>
    </div>
  );
}

export function Code({ children }: { children: ReactNode }) {
  return <div className="mc-code">{children}</div>;
}

export function Bar({ pct, tone }: { pct: number; tone?: Tone }) {
  const cls = tone && tone !== "idle" && tone !== "run" ? ` is-${tone === "bad" ? "bad" : tone}` : "";
  return (
    <div className={`mc-bar${cls}`} role="presentation">
      <i style={{ width: `${Math.max(0, Math.min(100, pct))}%` }} />
    </div>
  );
}

export function Divider() {
  return <div className="mc-divider" />;
}

/** 页面内的分段视图，样子按 macOS 窗口的标签栏做。 */
export function Tabs<T extends string>({
  items,
  value,
  onChange,
}: {
  items: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="mc-tabs" role="tablist">
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          role="tab"
          aria-selected={item.value === value}
          className={`mc-tab${item.value === value ? " is-on" : ""}`}
          onClick={() => onChange(item.value)}
        >
          {item.label}
          {typeof item.count === "number" ? <span className="mc-tab-count">{item.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

export function Empty({
  icon = "layers",
  title,
  hint,
  action,
}: {
  icon?: IconName;
  title: string;
  hint?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mc-empty">
      <span className="mc-empty-icon">
        <Icon name={icon} size={16} />
      </span>
      <b>{title}</b>
      {hint ? <span>{hint}</span> : null}
      {action ? <div style={{ marginTop: 10 }}>{action}</div> : null}
    </div>
  );
}
