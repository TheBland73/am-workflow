import {
  TITLEBAR_OVERLAY_COLORS,
  type DesktopBridge,
  type TitleBarThemePayload,
} from "../../../../shared/desktop-contract";

declare global {
  interface Window {
    readonly seDesktop?: DesktopBridge;
  }
}

export type ThemePreference = "light" | "dark";
export type ResolvedTheme = "light" | "dark";

export function resolveTheme(preference: ThemePreference): ResolvedTheme {
  return preference === "dark" ? "dark" : "light";
}

function syncTitleBarTheme(resolved: ResolvedTheme): void {
  if (typeof window === "undefined") return;
  const desktop = window.seDesktop;
  if (desktop === undefined || typeof desktop.setTitleBarTheme !== "function") return;
  const palette: TitleBarThemePayload = TITLEBAR_OVERLAY_COLORS[resolved];
  void desktop.setTitleBarTheme(palette).catch(() => undefined);
}

/**
 * Apply an explicit preference to one root. `data-theme` is the resolved
 * appearance; `data-theme-preference` preserves the user's choice. No system
 * preference is observed at runtime. The returned disposer is idempotent.
 */
export function applyTheme(preference: ThemePreference, root: HTMLElement = document.documentElement): () => void {
  const resolved = resolveTheme(preference);
  root.dataset.theme = resolved;
  root.dataset.themePreference = preference;
  root.style.colorScheme = resolved;
  syncTitleBarTheme(resolved);
  return () => undefined;
}
