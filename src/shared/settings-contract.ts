/** Versioned user preferences. Stored only in the application data directory. */
export const APP_SETTINGS_SCHEMA_VERSION = 2 as const;

export const APP_THEMES = ['light', 'dark'] as const;
export type AppTheme = (typeof APP_THEMES)[number];

/** Schema v1 stored an explicit follow-system choice; only those legacy files may contain it. */
const LEGACY_V1_THEMES = ['system', 'light', 'dark'] as const;

export const APP_UI_SCALES = ['90', '100', '110', '120'] as const;
export type AppUiScale = (typeof APP_UI_SCALES)[number];

export const APP_MOTION_PREFERENCES = ['system', 'reduce', 'allow'] as const;
export type AppMotionPreference = (typeof APP_MOTION_PREFERENCES)[number];

export interface AppSettings {
  readonly schemaVersion: typeof APP_SETTINGS_SCHEMA_VERSION;
  readonly theme: AppTheme;
  readonly uiScale: AppUiScale;
  readonly reduceMotion: AppMotionPreference;
}

export const DEFAULT_APP_SETTINGS: AppSettings = Object.freeze({
  schemaVersion: APP_SETTINGS_SCHEMA_VERSION,
  theme: 'light',
  uiScale: '100',
  reduceMotion: 'system',
});

export type SettingsStatus = 'saved' | 'defaults' | 'corrupt';

export interface SettingsSnapshot {
  readonly settings: AppSettings;
  /** saved = loaded from disk; defaults = file absent; corrupt = fell back to defaults. */
  readonly status: SettingsStatus;
  readonly warning: string | null;
}

export type ParseSettingsResult =
  | { readonly ok: true; readonly settings: AppSettings }
  | { readonly ok: false; readonly issues: readonly string[] };

const KNOWN_KEYS = ['schemaVersion', 'theme', 'uiScale', 'reduceMotion'] as const;

/** Strict allow-list parser: unknown fields and out-of-range values are rejected, never coerced. */
export function parseAppSettings(input: unknown): ParseSettingsResult {
  if (typeof input !== 'object' || input === null || Array.isArray(input)) {
    return { ok: false, issues: ['设置必须是一个对象'] };
  }
  const record = input as Record<string, unknown>;
  const issues: string[] = [];
  for (const key of Object.keys(record)) {
    if (!(KNOWN_KEYS as readonly string[]).includes(key)) issues.push(`不允许的字段：${key}`);
  }
  for (const key of KNOWN_KEYS) {
    if (!(key in record)) issues.push(`缺少字段：${key}`);
  }
  const legacyV1 = record.schemaVersion === 1;
  if (record.schemaVersion !== APP_SETTINGS_SCHEMA_VERSION && !legacyV1) {
    issues.push(`schemaVersion 必须为 ${APP_SETTINGS_SCHEMA_VERSION}`);
  }
  const allowedThemes: readonly string[] = legacyV1 ? LEGACY_V1_THEMES : APP_THEMES;
  if (typeof record.theme !== 'string' || !allowedThemes.includes(record.theme)) {
    issues.push(`theme 必须是 ${allowedThemes.join(' / ')} 之一`);
  }
  if (typeof record.uiScale !== 'string' || !(APP_UI_SCALES as readonly string[]).includes(record.uiScale)) {
    issues.push(`uiScale 必须是 ${APP_UI_SCALES.join(' / ')} 之一`);
  }
  if (typeof record.reduceMotion !== 'string' || !(APP_MOTION_PREFERENCES as readonly string[]).includes(record.reduceMotion)) {
    issues.push(`reduceMotion 必须是 ${APP_MOTION_PREFERENCES.join(' / ')} 之一`);
  }
  if (issues.length > 0) return { ok: false, issues };
  const theme: AppTheme = legacyV1 && record.theme === 'system' ? 'light' : record.theme as AppTheme;
  return {
    ok: true,
    settings: {
      schemaVersion: APP_SETTINGS_SCHEMA_VERSION,
      theme,
      uiScale: record.uiScale as AppUiScale,
      reduceMotion: record.reduceMotion as AppMotionPreference,
    },
  };
}

export function appSettingsEqual(left: AppSettings, right: AppSettings): boolean {
  return left.schemaVersion === right.schemaVersion
    && left.theme === right.theme
    && left.uiScale === right.uiScale
    && left.reduceMotion === right.reduceMotion;
}
