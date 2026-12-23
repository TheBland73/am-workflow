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

export type ThemePreference = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const disposers = new WeakMap<HTMLElement, () => void>();
const DARK_QUERY = "(prefers-color-scheme: dark)";

/** Read the OS preference at call time; a missing matchMedia behaves like daylight. */
export function systemPrefersDark(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia(DARK_QUERY).matches
    : false;
}

export function resolveTheme(preference: ThemePreference, prefersDark = systemPrefersDark()): ResolvedTheme {
  if (preference === "system") return prefersDark ? "dark" : "light";
  return preference;
}

function syncTitleBarTheme(resolved: ResolvedTheme): void {
  if (typeof window === "undefined") return;
  const desktop = window.seDesktop;
  if (desktop === undefined || typeof desktop.setTitleBarTheme !== "function") return;
  const palette: TitleBarThemePayload = TITLEBAR_OVERLAY_COLORS[resolved];
  void desktop.setTitleBarTheme(palette).catch(() => undefined);
}

/**
 * Apply a preference to one root. `data-theme` is the resolved appearance;
 * `data-theme-preference` preserves the user's choice. The returned disposer
 * is idempotent. Applying again replaces the previous watcher on that root.
 */
export function applyTheme(preference: ThemePreference, root: HTMLElement = document.documentElement): () => void {
  disposers.get(root)?.();
  const query = typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia(DARK_QUERY)
    : null;

  const commit = (): void => {
    const resolved: ResolvedTheme = preference === "system"
      ? (query?.matches ? "dark" : "light")
      : preference;
    root.dataset.theme = resolved;
    root.dataset.themePreference = preference;
    root.style.colorScheme = resolved;
    syncTitleBarTheme(resolved);
  };

  commit();
  let onChange: (() => void) | null = null;
  if (preference === "system" && query) {
    onChange = commit;
    if (typeof query.addEventListener === "function") query.addEventListener("change", onChange);
    else query.addListener(onChange);
  }

  const dispose = (): void => {
    if (onChange && query) {
      if (typeof query.removeEventListener === "function") query.removeEventListener("change", onChange);
      else query.removeListener(onChange);
    }
    onChange = null;
    if (disposers.get(root) === dispose) disposers.delete(root);
  };
  disposers.set(root, dispose);
  return dispose;
}
