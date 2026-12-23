import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  APP_MOTION_PREFERENCES,
  APP_SETTINGS_SCHEMA_VERSION,
  APP_THEMES,
  APP_UI_SCALES,
  DEFAULT_APP_SETTINGS,
  appSettingsEqual,
  parseAppSettings,
  type AppSettings,
  type SettingsSnapshot,
} from "../../../shared/settings-contract";
import { applyTheme, resolveTheme, type ResolvedTheme, type ThemePreference } from "../shared/ui";

export interface PreferencesClient {
  get(): Promise<SettingsSnapshot>;
  save(settings: AppSettings): Promise<SettingsSnapshot>;
}

interface ApiEnvelope<T> {
  ok?: boolean;
  data?: T;
  error?: { code?: string; message?: string };
}

/** Typed failure for API envelopes; the settings UI shows the message verbatim. */
export class AppApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  constructor(message: string, status: number, code: string | null = null) {
    super(message);
    this.name = "AppApiError";
    this.status = status;
    this.code = code;
  }
}

export async function apiRequest<T>(path: string, init: RequestInit = {}, timeoutMs = 12_000): Promise<T> {
  let response: Response;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    response = await Promise.race([
      fetch(path, {
        credentials: "same-origin",
        cache: "no-store",
        ...init,
        headers: { Accept: "application/json", ...(init.headers ?? {}) },
      }),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new AppApiError("本机应用服务响应超时，结果暂不确定，请重试。", 0, "TIMEOUT")), timeoutMs);
      }),
    ]);
  } catch (error) {
    if (error instanceof AppApiError) throw error;
    throw new AppApiError("无法连接本机应用服务，请确认应用仍在运行后重试。", 0);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
  let payload: ApiEnvelope<T> | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<T>;
  } catch {
    payload = null;
  }
  if (!response.ok || payload === null || payload.ok !== true || payload.data === undefined) {
    const message = payload?.error?.message ?? `本机应用服务返回了错误（HTTP ${response.status}）。`;
    throw new AppApiError(message, response.status, payload?.error?.code ?? null);
  }
  return payload.data;
}

export function parseSettingsSnapshot(value: unknown): SettingsSnapshot {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("设置响应格式无效");
  const record = value as Record<string, unknown>;
  const parsed = parseAppSettings(record.settings);
  if (!parsed.ok) throw new Error(parsed.issues.join("；") || "设置内容无效");
  if (record.status !== "saved" && record.status !== "defaults" && record.status !== "corrupt") throw new Error("设置状态无效");
  if (record.warning !== null && typeof record.warning !== "string") throw new Error("设置警告字段无效");
  return Object.freeze({ settings: parsed.settings, status: record.status, warning: record.warning });
}

export function createHttpPreferencesClient(): PreferencesClient {
  return {
    async get(): Promise<SettingsSnapshot> {
      return parseSettingsSnapshot(await apiRequest<unknown>("/api/settings"));
    },
    async save(settings: AppSettings): Promise<SettingsSnapshot> {
      return parseSettingsSnapshot(await apiRequest<unknown>("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(settings),
      }));
    },
  };
}

/** In-memory client used by previews and component tests; never touches the network. */
export function createMemoryPreferencesClient(initial: SettingsSnapshot = { settings: DEFAULT_APP_SETTINGS, status: "defaults", warning: null }): PreferencesClient {
  let current = initial;
  return {
    async get() { return current; },
    async save(settings: AppSettings) {
      const parsed = parseAppSettings(settings);
      if (!parsed.ok) throw new Error(parsed.issues.join("；"));
      current = { settings: parsed.settings, status: "saved", warning: null };
      return current;
    },
  };
}

export interface AppliedAppearance {
  readonly resolvedTheme: ResolvedTheme;
  readonly uiScale: string;
  readonly reduceMotion: AppSettings["reduceMotion"];
}

/**
 * Apply a candidate preference immediately to the document root. Does not save.
 * The returned disposer restores theme watchers (called before the next apply).
 */
export function applyAppearance(settings: AppSettings, root: HTMLElement = document.documentElement): () => void {
  const disposeTheme = applyTheme(settings.theme, root);
  root.style.fontSize = `${settings.uiScale}%`;
  root.dataset.motion = settings.reduceMotion;
  root.dataset.uiScale = settings.uiScale;
  return disposeTheme;
}

export function currentAppearance(settings: AppSettings): AppliedAppearance {
  return { resolvedTheme: resolveTheme(settings.theme), uiScale: settings.uiScale, reduceMotion: settings.reduceMotion };
}

export type PreferencesLoadState = "loading" | "ready" | "error";

export interface PreferencesContextValue {
  readonly loadState: PreferencesLoadState;
  readonly loadError: string | null;
  readonly snapshot: SettingsSnapshot;
  /** Candidate values shown immediately in the UI; not necessarily persisted. */
  readonly draft: AppSettings;
  readonly dirty: boolean;
  readonly saving: boolean;
  readonly saveError: string | null;
  readonly savedNotice: string | null;
  readonly themeOptions: typeof APP_THEMES;
  readonly scaleOptions: typeof APP_UI_SCALES;
  readonly motionOptions: typeof APP_MOTION_PREFERENCES;
  setDraft(patch: Partial<AppSettings>): void;
  save(): Promise<boolean>;
  /** Revert the live preview to the last loaded/persisted snapshot. */
  undo(): void;
  /** Preview defaults immediately; persisted only after explicit save. */
  restoreDefaults(): void;
  reload(): void;
}

const PreferencesContext = createContext<PreferencesContextValue | null>(null);

export function PreferencesProvider({ client, children }: { client: PreferencesClient; children: ReactNode }) {
  const [loadState, setLoadState] = useState<PreferencesLoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<SettingsSnapshot>({ settings: DEFAULT_APP_SETTINGS, status: "defaults", warning: null });
  const [draft, setDraftState] = useState<AppSettings>(DEFAULT_APP_SETTINGS);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const mounted = useRef(true);
  const saveInFlight = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setLoadState("loading");
    setLoadError(null);
    setSavedNotice(null);
    setSaveError(null);
    void client.get().then(
      (loaded) => {
        if (!active) return;
        setSnapshot(loaded);
        setDraftState(loaded.settings);
        setLoadState("ready");
      },
      (error: unknown) => {
        if (!active) return;
        setSnapshot({ settings: DEFAULT_APP_SETTINGS, status: "defaults", warning: null });
        setDraftState(DEFAULT_APP_SETTINGS);
        setLoadError(error instanceof Error && error.message ? error.message : "无法读取已保存的设置。");
        setLoadState("error");
      },
    );
    return () => { active = false; };
  }, [client, reloadToken]);

  useEffect(() => {
    const dispose = applyAppearance(draft);
    return dispose;
  }, [draft]);

  const dirty = !appSettingsEqual(draft, snapshot.settings);

  const setDraft = useCallback((patch: Partial<AppSettings>) => {
    setDraftState((previous) => {
      const candidate: AppSettings = {
        schemaVersion: APP_SETTINGS_SCHEMA_VERSION,
        theme: patch.theme ?? previous.theme,
        uiScale: patch.uiScale ?? previous.uiScale,
        reduceMotion: patch.reduceMotion ?? previous.reduceMotion,
      };
      return candidate;
    });
    setSavedNotice(null);
    setSaveError(null);
  }, []);

  const save = useCallback(async (): Promise<boolean> => {
    if (saveInFlight.current) return false;
    saveInFlight.current = true;
    setSaving(true);
    setSaveError(null);
    setSavedNotice(null);
    try {
      const saved = await client.save(draft);
      if (mounted.current) {
        setSnapshot(saved);
        setDraftState(saved.settings);
        setLoadState("ready");
        setLoadError(null);
        setSavedNotice(saved.status === "corrupt" ? "设置已保存，损坏的旧文件已被替换。" : "设置已保存到本机应用数据目录。");
      }
      return true;
    } catch (error) {
      if (mounted.current) setSaveError(error instanceof Error && error.message ? error.message : "设置未能保存，请重试。");
      return false;
    } finally {
      saveInFlight.current = false;
      if (mounted.current) setSaving(false);
    }
  }, [client, draft]);

  const undo = useCallback(() => {
    setDraftState(snapshot.settings);
    setSaveError(null);
    setSavedNotice(null);
  }, [snapshot.settings]);

  const restoreDefaults = useCallback(() => {
    setDraftState(DEFAULT_APP_SETTINGS);
    setSaveError(null);
    // Restoring defaults is only a live preview. The saved-success notice must not be reused here.
    setSavedNotice(null);
  }, []);

  const reload = useCallback(() => setReloadToken((value) => value + 1), []);

  const value = useMemo<PreferencesContextValue>(() => ({
    loadState, loadError, snapshot, draft, dirty, saving, saveError, savedNotice,
    themeOptions: APP_THEMES, scaleOptions: APP_UI_SCALES, motionOptions: APP_MOTION_PREFERENCES,
    setDraft, save, undo, restoreDefaults, reload,
  }), [loadState, loadError, snapshot, draft, dirty, saving, saveError, savedNotice, setDraft, save, undo, restoreDefaults, reload]);

  return <PreferencesContext.Provider value={value}>{children}</PreferencesContext.Provider>;
}

export function usePreferences(): PreferencesContextValue {
  const value = useContext(PreferencesContext);
  if (value === null) throw new Error("PreferencesProvider 未挂载：设置能力只在应用壳内可用。");
  return value;
}
