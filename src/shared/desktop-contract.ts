import type { DiagnosticsBundle } from './diagnostics-contract';

export const DESKTOP_APP_INFO_CHANNEL = 'se-desktop:app-info' as const;
export const DESKTOP_PICK_FOLDER_CHANNEL = 'se-desktop:pick-folder' as const;
export const DESKTOP_SAVE_DIAGNOSTICS_CHANNEL = 'se-desktop:save-diagnostics' as const;
export const DESKTOP_TITLEBAR_THEME_CHANNEL = 'desktop:titlebar-theme' as const;
export const DESKTOP_BRIDGE_KEY = 'seDesktop' as const;
export const DESKTOP_DEV_SERVER_URL = 'http://127.0.0.1:5173/' as const;

export type DesktopPlatform = 'win32' | 'darwin' | 'linux' | 'other';
export type DesktopRuntimeMode = 'development' | 'production';
export type ShellStatus = 'ready';

export interface DesktopAppInfo {
  readonly name: string;
  readonly version: string;
  readonly platform: DesktopPlatform;
  readonly shellStatus: ShellStatus;
}

export interface TitleBarThemePayload {
  color: string;
  symbolColor: string;
}

export const TITLEBAR_OVERLAY_COLORS = {
  light: { color: '#f5f5f7', symbolColor: '#1d1d1f' },
  dark: { color: '#1c1c1e', symbolColor: '#f5f5f7' },
} as const;

export interface DesktopBridge {
  getAppInfo(): Promise<DesktopAppInfo>;
  /** Opens the system directory picker; returns a normalized path or null. */
  pickFolder(): Promise<string | null>;
  /** Synchronizes the native caption controls with the resolved UI theme. */
  setTitleBarTheme(payload: TitleBarThemePayload): Promise<void>;
  /** Opens the native save dialog and writes the validated, sanitized bundle to the chosen path. */
  saveDiagnosticBundle(bundle: DiagnosticsBundle): Promise<DesktopSaveDiagnosticsResult>;
}

export type DesktopSaveDiagnosticsResult =
  | { readonly status: 'saved'; readonly path: string }
  | { readonly status: 'canceled' }
  | { readonly status: 'failed'; readonly reason: string };

export function toDesktopPlatform(platform: string): DesktopPlatform {
  if (platform === 'win32' || platform === 'darwin' || platform === 'linux') {
    return platform;
  }
  return 'other';
}

const BASE_CSP_DIRECTIVES = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "font-src 'self'",
  "media-src 'none'",
  "object-src 'none'",
  "frame-src 'none'",
  "worker-src 'none'",
  "child-src 'none'",
  "manifest-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
] as const;

export function buildContentSecurityPolicy(mode: DesktopRuntimeMode): string {
  const connectSrc =
    mode === 'development'
      ? "connect-src 'self' ws://127.0.0.1:5173"
      : "connect-src 'none'";
  return [...BASE_CSP_DIRECTIVES, connectSrc].join('; ');
}
