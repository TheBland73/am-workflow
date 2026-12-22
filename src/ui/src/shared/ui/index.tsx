import { createElement, forwardRef, useId } from "react";
import type { ButtonHTMLAttributes, HTMLAttributes, MouseEventHandler, ReactNode } from "react";
import "./ui.css";

export { applyTheme, resolveTheme, systemPrefersDark } from "./theme";
export type { ResolvedTheme, ThemePreference } from "./theme";

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

function Spinner() {
  return <span className="se-ui-spinner" aria-hidden="true" />;
}

/* ---------------------------------- Button --------------------------------- */

export type ButtonVariant = "primary" | "secondary" | "quiet" | "danger";
export type ButtonSize = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  loadingText?: ReactNode;
  iconBefore?: ReactNode;
  iconAfter?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = "primary",
    size = "md",
    loading = false,
    loadingText,
    iconBefore,
    iconAfter,
    disabled = false,
    onClick,
    type = "button",
    className,
    children,
    ...rest
  },
  ref,
) {
  const inactive = disabled || loading;
  const handleClick: MouseEventHandler<HTMLButtonElement> = (event) => {
    if (inactive) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    onClick?.(event);
  };
  return (
    <button
      {...rest}
      ref={ref}
      type={type}
      className={cx("se-ui-button", `se-ui-button--${variant}`, `se-ui-button--${size}`, className)}
      disabled={inactive}
      aria-disabled={inactive || undefined}
      aria-busy={loading || undefined}
      data-loading={loading || undefined}
      onClick={handleClick}
    >
      {loading ? <Spinner /> : iconBefore ? <span className="se-ui-button__icon" aria-hidden="true">{iconBefore}</span> : null}
      <span className="se-ui-button__label">{loading && loadingText !== undefined ? loadingText : children}</span>
      {!loading && iconAfter ? <span className="se-ui-button__icon" aria-hidden="true">{iconAfter}</span> : null}
    </button>
  );
});

/* -------------------------------- IconButton ------------------------------- */

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label" | "children"> {
  label: string;
  icon: ReactNode;
  variant?: "quiet" | "secondary" | "danger";
  size?: ButtonSize;
  loading?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  {
    label,
    icon,
    variant = "quiet",
    size = "md",
    loading = false,
    disabled = false,
    onClick,
    type = "button",
    className,
    ...rest
  },
  ref,
) {
  const inactive = disabled || loading;
  const handleClick: MouseEventHandler<HTMLButtonElement> = (event) => {
    if (inactive) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    onClick?.(event);
  };
  return (
    <button
      {...rest}
      ref={ref}
      type={type}
      className={cx("se-ui-icon-button", `se-ui-icon-button--${variant}`, `se-ui-icon-button--${size}`, className)}
      aria-label={label}
      aria-disabled={inactive || undefined}
      aria-busy={loading || undefined}
      disabled={inactive}
      onClick={handleClick}
    >
      <span className="se-ui-icon-button__icon" aria-hidden="true">{loading ? <Spinner /> : icon}</span>
    </button>
  );
});

/* --------------------------------- ListRow --------------------------------- */

export interface ListRowProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "title"> {
  title: ReactNode;
  description?: ReactNode;
  leading?: ReactNode;
  trailing?: ReactNode;
  selected?: boolean;
}

function CheckGlyph() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M3.5 8.5 6.5 11.5 12.5 4.75" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export const ListRow = forwardRef<HTMLButtonElement, ListRowProps>(function ListRow(
  { title, description, leading, trailing, selected = false, disabled = false, type = "button", className, ...rest },
  ref,
) {
  return (
    <button
      {...rest}
      ref={ref}
      type={type}
      className={cx("se-ui-list-row", selected && "se-ui-list-row--selected", className)}
      aria-pressed={selected}
      disabled={disabled}
    >
      {leading ? <span className="se-ui-list-row__leading" aria-hidden="true">{leading}</span> : null}
      <span className="se-ui-list-row__body">
        <span className="se-ui-list-row__title">{title}</span>
        {description ? <span className="se-ui-list-row__description">{description}</span> : null}
      </span>
      {selected ? <span className="se-ui-list-row__check" aria-hidden="true"><CheckGlyph /></span> : null}
      {trailing ? <span className="se-ui-list-row__trailing">{trailing}</span> : null}
    </button>
  );
});

/* ---------------------------------- Section --------------------------------- */

export interface SectionProps extends Omit<HTMLAttributes<HTMLElement>, "title"> {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
  headingLevel?: 2 | 3 | 4 | 5 | 6;
  variant?: "surface" | "plain" | "translucent";
}

export const Section = forwardRef<HTMLElement, SectionProps>(function Section(
  { title, description, actions, icon, headingLevel = 2, variant = "surface", className, children, ...rest },
  ref,
) {
  const headingId = useId();
  const heading = createElement(`h${headingLevel}`, { id: headingId, className: "se-ui-section__title" }, title);
  return (
    <section
      {...rest}
      ref={ref}
      className={cx("se-ui-section", `se-ui-section--${variant}`, className)}
      aria-labelledby={headingId}
    >
      <header className="se-ui-section__header">
        {icon ? <span className="se-ui-section__icon" aria-hidden="true">{icon}</span> : null}
        <div className="se-ui-section__heading">
          {heading}
          {description ? <p className="se-ui-section__description">{description}</p> : null}
        </div>
        {actions ? <div className="se-ui-section__actions">{actions}</div> : null}
      </header>
      <div className="se-ui-section__content">{children}</div>
    </section>
  );
});

/* ----------------------------------- Badge ---------------------------------- */

export type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger";

export interface BadgeProps extends Omit<HTMLAttributes<HTMLSpanElement>, "children"> {
  tone?: BadgeTone;
  icon?: ReactNode;
  children: ReactNode;
}

const BADGE_GLYPH: Record<BadgeTone, string> = {
  neutral: "•",
  accent: "◆",
  success: "✓",
  warning: "!",
  danger: "×",
};

export const Badge = forwardRef<HTMLSpanElement, BadgeProps>(function Badge(
  { tone = "neutral", icon, className, children, ...rest },
  ref,
) {
  return (
    <span {...rest} ref={ref} className={cx("se-ui-badge", className)} data-tone={tone}>
      <span className="se-ui-badge__glyph" aria-hidden="true">{icon ?? BADGE_GLYPH[tone]}</span>
      <span className="se-ui-badge__label">{children}</span>
    </span>
  );
});

/* ---------------------------------- Callout --------------------------------- */

export type CalloutTone = "info" | "warning" | "error" | "success";

export interface CalloutProps extends Omit<HTMLAttributes<HTMLDivElement>, "title"> {
  tone?: CalloutTone;
  title?: ReactNode;
  action?: ReactNode;
}

const CALLOUT_GLYPH: Record<CalloutTone, string> = { info: "i", warning: "!", error: "×", success: "✓" };
const CALLOUT_ROLE: Record<CalloutTone, "note" | "status" | "alert"> = {
  info: "note",
  warning: "status",
  success: "status",
  error: "alert",
};

export const Callout = forwardRef<HTMLDivElement, CalloutProps>(function Callout(
  { tone = "info", title, action, className, children, ...rest },
  ref,
) {
  return (
    <div {...rest} ref={ref} className={cx("se-ui-callout", className)} data-tone={tone} role={CALLOUT_ROLE[tone]}>
      <span className="se-ui-callout__marker" aria-hidden="true">{CALLOUT_GLYPH[tone]}</span>
      <div className="se-ui-callout__body">
        {title ? <div className="se-ui-callout__title">{title}</div> : null}
        <div className="se-ui-callout__message">{children}</div>
      </div>
      {action ? <div className="se-ui-callout__action">{action}</div> : null}
    </div>
  );
});

/* -------------------------------- EmptyState -------------------------------- */

export interface EmptyStateProps extends Omit<HTMLAttributes<HTMLDivElement>, "title"> {
  title: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
  headingLevel?: 2 | 3 | 4 | 5 | 6;
}

function EmptyIllustration() {
  return (
    <svg className="se-ui-empty__art" viewBox="0 0 120 88" aria-hidden="true" focusable="false">
      <rect className="se-ui-empty__paper-back" x="38" y="7" width="56" height="66" rx="10" transform="rotate(5 66 40)" />
      <rect className="se-ui-empty__paper" x="24" y="14" width="58" height="66" rx="10" />
      <path className="se-ui-empty__line" d="M39 35h27M39 45h18" />
      <circle className="se-ui-empty__accent-disc" cx="89" cy="27" r="14" />
      <path className="se-ui-empty__accent-plus" d="M89 20v14M82 27h14" />
      <path className="se-ui-empty__spark" d="M22 17v6M19 20h6M102 52v7M98.5 55.5h7" />
    </svg>
  );
}

export const EmptyState = forwardRef<HTMLDivElement, EmptyStateProps>(function EmptyState(
  { title, description, icon, action, compact = false, headingLevel = 3, className, children, ...rest },
  ref,
) {
  const headingId = useId();
  const heading = createElement(`h${headingLevel}`, { id: headingId, className: "se-ui-empty__title" }, title);
  return (
    <div
      {...rest}
      ref={ref}
      className={cx("se-ui-empty", compact && "se-ui-empty--compact", className)}
      role="group"
      aria-labelledby={headingId}
    >
      <div className="se-ui-empty__visual">{icon ?? <EmptyIllustration />}</div>
      {heading}
      {description ? <p className="se-ui-empty__description">{description}</p> : null}
      {children ? <div className="se-ui-empty__extra">{children}</div> : null}
      {action ? <div className="se-ui-empty__action">{action}</div> : null}
    </div>
  );
});
