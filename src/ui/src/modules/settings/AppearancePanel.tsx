import { useEffect, useState } from "react";
import { Badge, Button, Callout, resolveTheme } from "../../shared/ui";
import { usePreferences } from "../../shell/preferences";
import type { AppMotionPreference, AppSettings, AppTheme, AppUiScale } from "../../../../shared/settings-contract";

const MOTION_QUERY = "(prefers-reduced-motion: reduce)";

function systemReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia(MOTION_QUERY).matches;
}

/** Re-render the effective-value summary when the OS changes either media preference. */
function useSystemMediaRevision(): number {
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const onChange = (): void => setRevision((value) => value + 1);
    const lists = [window.matchMedia("(prefers-color-scheme: dark)"), window.matchMedia(MOTION_QUERY)];
    for (const list of lists) {
      if (typeof list.addEventListener === "function") list.addEventListener("change", onChange);
      else list.addListener(onChange);
    }
    return () => {
      for (const list of lists) {
        if (typeof list.removeEventListener === "function") list.removeEventListener("change", onChange);
        else list.removeListener(onChange);
      }
    };
  }, []);
  return revision;
}

const THEME_OPTIONS: readonly { value: AppTheme; label: string; hint: string; glyph: string }[] = [
  { value: "system", label: "跟随系统", hint: "随 Windows 的浅色或深色设置自动切换。", glyph: "◐" },
  { value: "light", label: "浅色", hint: "始终使用暖白纸面与深色文字。", glyph: "☀" },
  { value: "dark", label: "深色", hint: "始终使用深色工作台，适合夜间环境。", glyph: "☾" },
];

const SCALE_OPTIONS: readonly { value: AppUiScale; label: string; hint: string }[] = [
  { value: "90", label: "紧凑", hint: "90% · 一屏容纳更多信息" },
  { value: "100", label: "标准", hint: "100% · 默认字号与间距" },
  { value: "110", label: "宽松", hint: "110% · 更舒展的阅读体验" },
  { value: "120", label: "特大", hint: "120% · 更易辨认的文字" },
];

const MOTION_OPTIONS: readonly { value: AppMotionPreference; label: string; hint: string }[] = [
  { value: "system", label: "跟随系统", hint: "遵循操作系统的动态效果设置。" },
  { value: "reduce", label: "减少动态效果", hint: "几乎关闭过渡与动画，只保留即时状态变化。" },
  { value: "allow", label: "允许动态效果", hint: "即使系统设置为减少动态效果，也播放界面过渡。" },
];

export function AppearancePanel() {
  const preferences = usePreferences();
  const { draft, snapshot, loadState, loadError, saving, dirty, saveError, savedNotice } = preferences;
  const loading = loadState === "loading";
  const corrupt = snapshot.status === "corrupt";
  const controlsDisabled = loading || saving || loadState === "error";
  const canSave = !loading && !saving && (dirty || corrupt);
  useSystemMediaRevision();
  const effectiveTheme = resolveTheme(draft.theme);
  const effectiveMotion = draft.reduceMotion === "reduce"
    || (draft.reduceMotion === "system" && systemReducedMotion());

  return (
    <section id="settings-appearance" className="se-settings__section" aria-labelledby="se-settings-appearance-title">
      <header className="se-settings__section-head">
        <div>
          <span className="se-settings__eyebrow">PREFERENCES / 01</span>
          <h2 id="se-settings-appearance-title">外观与交互</h2>
          <p>点选后立即在这台设备上预览。预览不是保存：确认满意后，点击“保存设置”才会写入本机。</p>
          <p className="se-settings__effective" data-testid="effective-appearance">
            当前生效：{effectiveTheme === "dark" ? "深色" : "浅色"}
            {draft.theme === "system" ? "（跟随系统）" : ""} · 缩放 {draft.uiScale}% · {effectiveMotion ? "减少动态效果" : "允许动态效果"}
            {draft.reduceMotion === "system" ? "（跟随系统）" : ""}
          </p>
        </div>
        <div className="se-settings__head-state" aria-live="polite">
          {loading ? <Badge tone="neutral">正在读取</Badge> : dirty ? <Badge tone="warning">有未保存的更改</Badge> : corrupt ? <Badge tone="warning">文件损坏</Badge> : <Badge tone="success">已同步</Badge>}
        </div>
      </header>

      {loadError !== null ? (
        <Callout tone="error" title="未能读取已保存的设置" action={<Button size="sm" variant="secondary" onClick={preferences.reload}>重新读取</Button>}>
          {loadError} 当前先显示默认值；修复连接后可以重新读取。
        </Callout>
      ) : null}

      {corrupt ? (
        <Callout tone="warning" title="已保存的设置文件无法解析，原文件仍然保留">
          {snapshot.warning ?? "文件内容不符合当前版本的设置格式。"} 现在显示的是默认值。继续修改并点击“确认覆盖并保存”会用新设置替换损坏的文件；不保存则不会改动它。
        </Callout>
      ) : null}

      {snapshot.status === "defaults" && loadState === "ready" && !dirty ? (
        <p className="se-settings__soft-note">还没有保存过个人偏好，当前显示的是默认外观。</p>
      ) : null}

      <div className="se-settings__controls" aria-busy={loading || saving}>
        <fieldset className="se-settings__group" disabled={controlsDisabled}>
        <legend className="se-settings__legend">主题</legend>
        <div className="se-settings__choice-grid se-settings__choice-grid--three" role="radiogroup" aria-label="主题">
          {THEME_OPTIONS.map((option) => (
            <label key={option.value} className="se-settings__choice" data-selected={draft.theme === option.value}>
              <input type="radio" name="settings-theme" value={option.value} checked={draft.theme === option.value}
                onChange={() => preferences.setDraft({ theme: option.value })} />
              <span className="se-settings__choice-glyph" aria-hidden="true">{option.glyph}</span>
              <span className="se-settings__choice-text">
                <strong>{option.label}</strong>
                <small>{option.hint}</small>
              </span>
              <span className="se-settings__choice-mark" aria-hidden="true" />
            </label>
          ))}
        </div>

        </fieldset>
        <fieldset className="se-settings__group" disabled={controlsDisabled}>
        <legend className="se-settings__legend">界面与文字缩放</legend>
        <div className="se-settings__choice-grid se-settings__choice-grid--four" role="radiogroup" aria-label="界面与文字缩放">
          {SCALE_OPTIONS.map((option) => (
            <label key={option.value} className="se-settings__choice se-settings__choice--scale" data-selected={draft.uiScale === option.value}>
              <input type="radio" name="settings-scale" value={option.value} checked={draft.uiScale === option.value}
                onChange={() => preferences.setDraft({ uiScale: option.value })} />
              <span className="se-settings__scale-sample" aria-hidden="true" data-scale={option.value}>Aa</span>
              <span className="se-settings__choice-text">
                <strong>{option.label} <span className="se-settings__mono">{option.value}%</span></strong>
                <small>{option.hint.split(" · ")[1]}</small>
              </span>
              <span className="se-settings__choice-mark" aria-hidden="true" />
            </label>
          ))}
        </div>
        <p className="se-settings__field-hint">缩放作用于整个工作台的文字、控件与留白，不会改变窗口大小。</p>

        </fieldset>
        <fieldset className="se-settings__group" disabled={controlsDisabled}>
        <legend className="se-settings__legend">动态效果</legend>
        <div className="se-settings__choice-grid se-settings__choice-grid--three" role="radiogroup" aria-label="动态效果">
          {MOTION_OPTIONS.map((option) => (
            <label key={option.value} className="se-settings__choice" data-selected={draft.reduceMotion === option.value}>
              <input type="radio" name="settings-motion" value={option.value} checked={draft.reduceMotion === option.value}
                onChange={() => preferences.setDraft({ reduceMotion: option.value })} />
              <span className="se-settings__choice-text">
                <strong>{option.label}</strong>
                <small>{option.hint}</small>
              </span>
              <span className="se-settings__choice-mark" aria-hidden="true" />
            </label>
          ))}
        </div>
        </fieldset>
      </div>

      {saveError !== null ? <Callout tone="error" title="设置没有保存">{saveError} 正在预览的选项仍保留在本次窗口中，可以修正后重试。</Callout> : null}
      {savedNotice !== null && !dirty && saveError === null ? <Callout tone="success" title="保存成功">{savedNotice}</Callout> : null}
      {dirty && savedNotice === null ? (
        <Callout tone="info" title="当前正在预览未保存的设置">
          外观已经立即生效，但关闭应用后不会保留这次修改，除非点击“保存设置”。
        </Callout>
      ) : null}
      {dirty && savedNotice !== null ? (
        <p className="se-settings__soft-note" role="status">{savedNotice}</p>
      ) : null}

      <footer className="se-settings__actions">
        <div className="se-settings__actions-main">
          <Button variant="primary" loading={saving} loadingText="正在保存…" disabled={!canSave} onClick={() => { void preferences.save(); }}>
            {corrupt ? "确认覆盖并保存" : "保存设置"}
          </Button>
          <Button variant="secondary" disabled={!dirty || saving || loading} onClick={preferences.undo}>撤销更改</Button>
          <Button variant="quiet" disabled={loading || saving || loadState === "error"} onClick={preferences.restoreDefaults}>恢复默认值</Button>
        </div>
        <p className="se-settings__actions-note">
          {saving ? "正在写入本机设置文件…" : dirty ? "有尚未保存的更改。" : corrupt ? "保存前可先点选想要的选项；原文件在保存前保持不变。" : "当前显示与已保存的设置一致。"}
        </p>
      </footer>
    </section>
  );
}

export function describeAppearance(settings: AppSettings): string {
  return `主题 ${settings.theme}，缩放 ${settings.uiScale}%，动态效果 ${settings.reduceMotion}`;
}
