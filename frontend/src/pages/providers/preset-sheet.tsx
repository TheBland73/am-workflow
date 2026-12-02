import { useState } from "react";
import type { Preset, Provider } from "../../api/types";
import { Btn, IconButton } from "../../ui/mac/kit";
import { NEW_PROVIDER, PROTOCOLS, useEscape, type ProviderFormValues } from "./format";

/** 供应商级表单：新建/编辑（可从预设填充）与密钥保存。 */

/* ── 供应商表单 ────────────────────────────────────────────────── */

export function ProviderSheet({
  edit,
  presets,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  edit: Provider | null;
  presets: Preset[];
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (values: ProviderFormValues) => void;
}) {
  const [values, setValues] = useState<ProviderFormValues>(() =>
    edit
      ? {
          name: edit.name,
          protocol: edit.protocol,
          base_url: edit.base_url,
          api_key: "",
          timeout_s: String(edit.timeout_s),
          max_concurrency: String(edit.max_concurrency),
          enabled: edit.enabled,
          preset_key: "",
        }
      : { ...NEW_PROVIDER, preset_key: "" },
  );
  const [touched, setTouched] = useState(false);

  useEscape(onClose);

  const nameOk = values.name.trim().length > 0;
  const baseOk = values.base_url.trim().length > 0;

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <form
        className="mc-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={edit ? "编辑供应商" : "新增供应商"}
        onSubmit={(event) => {
          event.preventDefault();
          setTouched(true);
          if (!nameOk || !baseOk) return;
          onSubmit(values);
        }}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{edit ? "编辑供应商" : "新增供应商"}</div>
            <div className="mc-prov-sheet-sub">{edit ? edit.name : "只描述「怎么连」，密钥单独保存"}</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          {!edit && presets.length > 0 ? (
            <div className="mc-prov-block">
              <div className="mc-label">从预设填充</div>
              <div className="mc-prov-selectwrap">
                <select
                  className="mc-field mc-prov-select"
                  value={values.preset_key}
                  onChange={(event) => {
                    const key = event.target.value;
                    const preset = presets.find((item) => item.key === key);
                    setValues((prev) =>
                      preset
                        ? {
                            ...prev,
                            preset_key: key,
                            name: preset.name,
                            protocol: preset.protocol,
                            base_url: preset.base_url,
                          }
                        : { ...prev, preset_key: key },
                    );
                  }}
                >
                  <option value="">不套用预设</option>
                  {presets.map((preset) => (
                    <option key={preset.key} value={preset.key}>
                      {preset.name} · {preset.protocol}
                    </option>
                  ))}
                </select>
              </div>
              <div className="mc-hint">创建后会把该预设的模型清单一并写入，已有同名模型不覆盖。</div>
            </div>
          ) : null}

          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">名称</span>
              <input
                className={`mc-field${touched && !nameOk ? " is-invalid" : ""}`}
                value={values.name}
                placeholder="例如 本地 vLLM"
                onChange={(event) => setValues((prev) => ({ ...prev, name: event.target.value }))}
              />
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">协议</span>
              <div className="mc-prov-selectwrap">
                <select
                  className="mc-field mc-prov-select"
                  value={values.protocol}
                  onChange={(event) => setValues((prev) => ({ ...prev, protocol: event.target.value }))}
                >
                  {PROTOCOLS.map((protocol) => (
                    <option key={protocol.value} value={protocol.value}>
                      {protocol.label}
                    </option>
                  ))}
                </select>
              </div>
            </label>
          </div>

          <label className="mc-prov-block">
            <span className="mc-label">Base URL</span>
            <input
              className={`mc-field${touched && !baseOk ? " is-invalid" : ""}`}
              value={values.base_url}
              placeholder="https://api.openai.com/v1"
              onChange={(event) => setValues((prev) => ({ ...prev, base_url: event.target.value }))}
            />
            <span className={`mc-hint${touched && !baseOk ? " is-bad" : ""}`}>
              OpenAI 兼容服务请写到 /v1。
            </span>
          </label>

          {!edit ? (
            <label className="mc-prov-block">
              <span className="mc-label">密钥</span>
              <input
                className="mc-field"
                type="password"
                value={values.api_key}
                placeholder="可留空，创建后单独保存"
                autoComplete="off"
                onChange={(event) => setValues((prev) => ({ ...prev, api_key: event.target.value }))}
              />
              <span className="mc-hint">保存后只显示「已配置」，不再回显原文。</span>
            </label>
          ) : null}

          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">超时（秒）</span>
              <input
                className="mc-field"
                type="number"
                min={1}
                max={600}
                value={values.timeout_s}
                onChange={(event) => setValues((prev) => ({ ...prev, timeout_s: event.target.value }))}
              />
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">最大并发</span>
              <input
                className="mc-field"
                type="number"
                min={1}
                max={64}
                value={values.max_concurrency}
                onChange={(event) => setValues((prev) => ({ ...prev, max_concurrency: event.target.value }))}
              />
            </label>
          </div>

          <div className="mc-prov-switchrow">
            <span>启用该供应商</span>
            <button
              type="button"
              role="switch"
              aria-checked={values.enabled}
              aria-label="启用该供应商"
              className={`mc-prov-toggle${values.enabled ? " is-on" : ""}`}
              onClick={() => setValues((prev) => ({ ...prev, enabled: !prev.enabled }))}
            />
          </div>

          {error ? <div className="mc-sheet-err">{error}</div> : null}
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose} disabled={busy}>
            取消
          </Btn>
          <Btn primary type="submit" disabled={busy}>
            {busy ? "保存中…" : edit ? "保存" : "创建"}
          </Btn>
        </div>
      </form>
    </div>
  );
}

/* ── 密钥 ──────────────────────────────────────────────────────── */

export function KeySheet({
  provider,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  provider: Provider;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (apiKey: string) => void;
}) {
  const [apiKey, setApiKey] = useState("");
  useEscape(onClose);

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <form
        className="mc-sheet"
        role="dialog"
        aria-modal="true"
        aria-label="保存密钥"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit(apiKey.trim());
        }}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">保存密钥</div>
            <div className="mc-prov-sheet-sub">
              {provider.name} · {provider.has_key ? "已配置" : "未配置"}
            </div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <label className="mc-prov-block">
            <span className="mc-label">API Key</span>
            <input
              className="mc-field"
              type="password"
              value={apiKey}
              placeholder={provider.has_key ? "输入新密钥以覆盖" : "输入密钥"}
              autoComplete="off"
              autoFocus
              onChange={(event) => setApiKey(event.target.value)}
            />
            <span className="mc-hint">
              密钥经 Fernet 加密落盘，界面只显示是否已配置。
            </span>
          </label>
          {error ? <div className="mc-sheet-err">{error}</div> : null}
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={() => onSubmit("")} disabled={busy || !provider.has_key}>
            清空密钥
          </Btn>
          <Btn primary type="submit" disabled={busy || apiKey.trim().length === 0}>
            {busy ? "保存中…" : "保存"}
          </Btn>
        </div>
      </form>
    </div>
  );
}
