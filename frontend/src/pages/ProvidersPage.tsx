import { useEffect, useMemo, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { AgentTemplate, ModelEntry, Preset, Provider } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import {
  Btn,
  Chip,
  Dot,
  Empty,
  IconButton,
  KV,
  PageHeader,
  SearchBox,
  Section,
  Seg,
} from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { clamp, readSize, writeSize, SplitHandle } from "../ui/mac/split";
import "../ui/mac/providers.css";

/* ── 常量与局部类型 ────────────────────────────────────────────── */

type StatusFilter = "all" | "on" | "off";
type Notice = { tone: "ok" | "bad"; text: string };

const PROTOCOLS = [
  { value: "openai_chat", label: "openai_chat（OpenAI 兼容）" },
  { value: "anthropic_messages", label: "anthropic_messages" },
  { value: "gemini_generate", label: "gemini_generate" },
  { value: "custom", label: "custom" },
];

const FILTERS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "on", label: "启用" },
  { value: "off", label: "停用" },
];

const NEW_PROVIDER = {
  name: "",
  protocol: "openai_chat",
  base_url: "",
  api_key: "",
  timeout_s: "60",
  max_concurrency: "2",
  enabled: true,
};

const NEW_MODEL = {
  model_name: "",
  display_name: "",
  context_window: "32000",
  max_output_tokens: "4096",
  price_in: "",
  price_out: "",
  cap_tools: true,
  cap_json: true,
  cap_vision: false,
  enabled: true,
};

type ProviderFormValues = {
  name: string;
  protocol: string;
  base_url: string;
  api_key: string;
  timeout_s: string;
  max_concurrency: string;
  enabled: boolean;
  preset_key: string;
};

type ModelFormValues = {
  model_name: string;
  display_name: string;
  context_window: string;
  max_output_tokens: string;
  price_in: string;
  price_out: string;
  cap_tools: boolean;
  cap_json: boolean;
  cap_vision: boolean;
  enabled: boolean;
};

function intOr(value: string, fallback: number): number {
  const parsed = Number(value.trim());
  return Number.isFinite(parsed) && value.trim() !== "" ? Math.trunc(parsed) : fallback;
}

function priceOrNull(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function useEscape(onClose: () => void) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);
}

/* ── 骨架 ──────────────────────────────────────────────────────── */

function ProviderSkeleton() {
  return (
    <div aria-busy="true">
      {[0, 1, 2, 3, 4, 5].map((index) => (
        <div className="mc-prov-skel" key={index}>
          <span className="mc-skel" style={{ height: 9, width: "68%" }} />
          <span className="mc-skel" style={{ height: 9, width: 46 }} />
          <span className="mc-skel" style={{ height: 9, width: 18, justifySelf: "end" }} />
        </div>
      ))}
    </div>
  );
}

function ModelSkeleton() {
  return (
    <div aria-busy="true">
      {[0, 1, 2, 3].map((index) => (
        <div className="mc-prov-skel-row" key={index}>
          <span className="mc-skel" style={{ height: 9, width: "56%" }} />
          <span className="mc-skel" style={{ height: 9, width: "44%" }} />
          <span className="mc-skel" style={{ height: 9, width: 32, justifySelf: "end" }} />
          <span className="mc-skel" style={{ height: 9, width: 32, justifySelf: "end" }} />
        </div>
      ))}
    </div>
  );
}

/* ── 供应商表单 ────────────────────────────────────────────────── */

function ProviderSheet({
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

/* ── 模型表单 ──────────────────────────────────────────────────── */

function ModelSheet({
  edit,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  edit: ModelEntry | null;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (values: ModelFormValues) => void;
}) {
  const [values, setValues] = useState<ModelFormValues>(() =>
    edit
      ? {
          model_name: edit.model_name,
          display_name: edit.display_name,
          context_window: String(edit.context_window),
          max_output_tokens: String(edit.max_output_tokens),
          price_in: edit.price_in === null ? "" : String(edit.price_in),
          price_out: edit.price_out === null ? "" : String(edit.price_out),
          cap_tools: edit.cap_tools,
          cap_json: edit.cap_json,
          cap_vision: edit.cap_vision,
          enabled: edit.enabled,
        }
      : { ...NEW_MODEL },
  );
  const [touched, setTouched] = useState(false);

  useEscape(onClose);

  const nameOk = values.model_name.trim().length > 0;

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
        aria-label={edit ? "编辑模型" : "新增模型"}
        onSubmit={(event) => {
          event.preventDefault();
          setTouched(true);
          if (!nameOk) return;
          onSubmit(values);
        }}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{edit ? "编辑模型" : "新增模型"}</div>
            <div className="mc-prov-sheet-sub">{edit ? edit.model_name : "只描述「调什么、有什么能力」"}</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">模型名</span>
              <input
                className={`mc-field${touched && !nameOk ? " is-invalid" : ""}`}
                value={values.model_name}
                placeholder="gpt-4o-mini"
                onChange={(event) => setValues((prev) => ({ ...prev, model_name: event.target.value }))}
              />
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">显示名</span>
              <input
                className="mc-field"
                value={values.display_name}
                placeholder="留空则用模型名"
                onChange={(event) => setValues((prev) => ({ ...prev, display_name: event.target.value }))}
              />
            </label>
          </div>

          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">上下文窗口</span>
              <input
                className="mc-field"
                type="number"
                min={1}
                value={values.context_window}
                onChange={(event) => setValues((prev) => ({ ...prev, context_window: event.target.value }))}
              />
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">最大输出</span>
              <input
                className="mc-field"
                type="number"
                min={1}
                value={values.max_output_tokens}
                onChange={(event) => setValues((prev) => ({ ...prev, max_output_tokens: event.target.value }))}
              />
            </label>
          </div>

          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">输入价 / 千 token</span>
              <input
                className="mc-field"
                inputMode="decimal"
                value={values.price_in}
                placeholder="不填则不参与计价"
                onChange={(event) => setValues((prev) => ({ ...prev, price_in: event.target.value }))}
              />
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">输出价 / 千 token</span>
              <input
                className="mc-field"
                inputMode="decimal"
                value={values.price_out}
                placeholder="不填则不参与计价"
                onChange={(event) => setValues((prev) => ({ ...prev, price_out: event.target.value }))}
              />
            </label>
          </div>

          <Section label="能力" />
          <div className="mc-prov-switchrow">
            <span>工具调用</span>
            <button
              type="button"
              role="switch"
              aria-checked={values.cap_tools}
              aria-label="工具调用"
              className={`mc-prov-toggle${values.cap_tools ? " is-on" : ""}`}
              onClick={() => setValues((prev) => ({ ...prev, cap_tools: !prev.cap_tools }))}
            />
          </div>
          <div className="mc-prov-switchrow">
            <span>结构化输出</span>
            <button
              type="button"
              role="switch"
              aria-checked={values.cap_json}
              aria-label="结构化输出"
              className={`mc-prov-toggle${values.cap_json ? " is-on" : ""}`}
              onClick={() => setValues((prev) => ({ ...prev, cap_json: !prev.cap_json }))}
            />
          </div>
          <div className="mc-prov-switchrow">
            <span>视觉输入</span>
            <button
              type="button"
              role="switch"
              aria-checked={values.cap_vision}
              aria-label="视觉输入"
              className={`mc-prov-toggle${values.cap_vision ? " is-on" : ""}`}
              onClick={() => setValues((prev) => ({ ...prev, cap_vision: !prev.cap_vision }))}
            />
          </div>
          <div className="mc-prov-switchrow">
            <span>启用该模型</span>
            <button
              type="button"
              role="switch"
              aria-checked={values.enabled}
              aria-label="启用该模型"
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
            {busy ? "保存中…" : edit ? "保存" : "添加"}
          </Btn>
        </div>
      </form>
    </div>
  );
}

/* ── 密钥 ──────────────────────────────────────────────────────── */

function KeySheet({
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

/* ── 标记「默认模型」= 绑定角色模板 ─────────────────────────────── */

function DefaultSheet({
  model,
  templates,
  busyTemplateId,
  error,
  onClose,
  onBind,
}: {
  model: ModelEntry;
  templates: AgentTemplate[];
  busyTemplateId: number | null;
  error: string | null;
  onClose: () => void;
  onBind: (templateId: number, modelId: number | null) => void;
}) {
  useEscape(onClose);
  const nameOf = (id: number | null): string => {
    if (id === null) return "";
    const found = templates.find((item) => item.id === id);
    return found ? found.name : `#${id}`;
  };

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="mc-sheet" role="dialog" aria-modal="true" aria-label="设为默认模型">
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">设为角色默认模型</div>
            <div className="mc-prov-sheet-sub">{model.model_name} · 运行时优先使用</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <div className="mc-hint">
            供应商与模型本身没有「默认」字段：默认是挂在角色模板（default_model_id）上的，绑哪个角色就改哪个。
          </div>
          {templates.length === 0 ? (
            <div className="mc-prov-list">
              <div className="mc-prov-pick is-off">
                <span className="mc-prov-pick-name">还没有角色模板</span>
              </div>
            </div>
          ) : (
            <div className="mc-prov-list">
              {templates.map((template) => {
                const bound = template.default_model_id === model.id;
                const other = template.default_model_id !== null && !bound;
                return (
                  <div className={`mc-prov-pick${bound ? " is-on" : ""}`} key={template.id}>
                    <span className="mc-prov-pick-name">{template.name}</span>
                    <span className="mc-prov-pick-meta">
                      {other ? `现绑 ${nameOf(template.default_model_id)}` : template.role_key}
                    </span>
                    <Btn
                      onClick={() => onBind(template.id, bound ? null : model.id)}
                      disabled={busyTemplateId !== null}
                    >
                      {bound ? "解除" : "设为默认"}
                    </Btn>
                  </div>
                );
              })}
            </div>
          )}
          {error ? <div className="mc-sheet-err">{error}</div> : null}
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose}>关闭</Btn>
        </div>
      </div>
    </div>
  );
}

/* ── 拉取远程模型 ──────────────────────────────────────────────── */

function RemoteSheet({
  provider,
  localNames,
  busy,
  error,
  onClose,
  onImport,
}: {
  provider: Provider;
  localNames: Set<string>;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onImport: (names: string[]) => void;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  useEscape(onClose);

  const remote = useQuery({
    queryKey: ["remote-models", provider.id],
    queryFn: () => api.remoteModels(provider.id),
    retry: false,
    staleTime: 30_000,
  });

  const items = remote.data?.items ?? [];
  const newOnes = items.filter((item) => !localNames.has(item.id)).map((item) => item.id);
  const toggle = (id: string) => {
    setPicked((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));
  };

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="mc-sheet" role="dialog" aria-modal="true" aria-label="拉取模型">
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">拉取模型</div>
            <div className="mc-prov-sheet-sub">{provider.base_url}</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <div className="mc-hint">已存在的同名模型自动跳过，不会覆盖你改过的能力参数。</div>

          {remote.isPending ? (
            <div className="mc-prov-discovery">读取远程模型列表…</div>
          ) : remote.isError ? (
            <div className="mc-prov-discovery is-bad">
              <span>读取模型失败：{(remote.error as Error).message || "请求失败"}</span>
              <Btn onClick={() => remote.refetch()}>重试</Btn>
            </div>
          ) : items.length === 0 ? (
            <div className="mc-prov-discovery">供应商未返回任何模型，请点「新增模型」手动填写。</div>
          ) : (
            <div className="mc-prov-list">
              {items.map((item) => {
                const exists = localNames.has(item.id);
                const on = picked.includes(item.id);
                return (
                  <label className={`mc-prov-pick${exists ? " is-off" : on ? " is-on" : ""}`} key={item.id}>
                    <input
                      type="checkbox"
                      checked={exists || on}
                      disabled={exists}
                      onChange={() => toggle(item.id)}
                    />
                    <span className="mc-prov-pick-name">{item.id}</span>
                    <span className="mc-prov-pick-meta">{exists ? "已存在" : item.owned_by || "—"}</span>
                  </label>
                );
              })}
            </div>
          )}

          {error ? <div className="mc-sheet-err">{error}</div> : null}
        </div>

        <div className="mc-sheet-foot">
          <Btn
            onClick={() => {
              setPicked(newOnes);
            }}
            disabled={newOnes.length === 0}
          >
            全选可导入（{newOnes.length}）
          </Btn>
          <Btn onClick={() => remote.refetch()} disabled={remote.isFetching}>
            重新拉取
          </Btn>
          <Btn primary onClick={() => onImport(picked)} disabled={busy || picked.length === 0}>
            {busy ? "导入中…" : `导入选中（${picked.length}）`}
          </Btn>
        </div>
      </div>
    </div>
  );
}

/* ── 供应商下没有模型时的自动发现 ──────────────────────────────── */

function InlineDiscovery({
  provider,
  onImported,
  onOpenSheet,
  onNotice,
}: {
  provider: Provider;
  onImported: () => void;
  onOpenSheet: () => void;
  onNotice: (notice: Notice) => void;
}) {
  const remote = useQuery({
    queryKey: ["remote-models", provider.id],
    queryFn: () => api.remoteModels(provider.id),
    retry: false,
    staleTime: 60_000,
  });
  const importAll = useMutation({
    mutationFn: (names: string[]) => api.importModels(provider.id, names),
    onSuccess: (result) => {
      onNotice({
        tone: "ok",
        text: `已导入 ${result.created.length} 个模型，跳过已存在的 ${result.skipped.length} 个`,
      });
      onImported();
    },
    onError: (error: Error) => onNotice({ tone: "bad", text: `导入失败：${error.message}` }),
  });

  if (provider.protocol !== "openai_chat") {
    return <div className="mc-prov-discovery">该协议不支持自动读取模型，请手动新增。</div>;
  }
  if (remote.isPending) return <div className="mc-prov-discovery">正在读取该供应商的模型列表…</div>;
  if (remote.isError) {
    return (
      <div className="mc-prov-discovery is-bad">
        <span>读取模型失败：{(remote.error as Error).message || "请求失败"}</span>
        <Btn onClick={() => remote.refetch()}>重试</Btn>
      </div>
    );
  }

  const items = remote.data?.items ?? [];
  if (items.length === 0) {
    return <div className="mc-prov-discovery">供应商未返回任何模型，请点「新增模型」手动填写。</div>;
  }

  const names = items.slice(0, 6).map((item) => item.id).join("、");
  const rest = items.length > 6 ? ` 等 ${items.length} 个` : "";
  return (
    <div className="mc-prov-discovery">
      <span>
        远程读到 {names}
        {rest}
      </span>
      <Btn onClick={onOpenSheet} disabled={importAll.isPending}>
        挑选导入
      </Btn>
      <Btn
        primary
        disabled={importAll.isPending}
        onClick={() => importAll.mutate(items.map((item) => item.id))}
      >
        {importAll.isPending ? "导入中…" : "全部导入"}
      </Btn>
    </div>
  );
}

/* ── 页面 ──────────────────────────────────────────────────────── */

export default function ProvidersPage() {
  const client = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [keyword, setKeyword] = useState("");
  const [selectedProviderId, setSelectedProviderId] = useState<number | null>(null);
  const [selectedModelId, setSelectedModelId] = useState<number | null>(null);
  // 左栏宽度可拖，尺寸记在 localStorage
  const [leftW, setLeftW] = useState(() => readSize("am.prov.leftW", 296));
  const [notice, setNotice] = useState<Notice | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [providerSheet, setProviderSheet] = useState<{ edit: Provider | null } | null>(null);
  const [modelSheet, setModelSheet] = useState<{ providerId: number; edit: ModelEntry | null } | null>(null);
  const [keySheet, setKeySheet] = useState<Provider | null>(null);
  const [remoteSheet, setRemoteSheet] = useState<{ providerId: number } | null>(null);
  const [defaultSheet, setDefaultSheet] = useState<ModelEntry | null>(null);
  const [confirmProviderId, setConfirmProviderId] = useState<number | null>(null);
  const [confirmModelId, setConfirmModelId] = useState<number | null>(null);

  const providersQuery = useQuery({ queryKey: ["providers"], queryFn: api.providers });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: () => api.models() });
  const presetsQuery = useQuery({ queryKey: ["presets"], queryFn: api.presets });
  const templatesQuery = useQuery({ queryKey: ["templates"], queryFn: api.templates });

  const providers = providersQuery.data?.items ?? [];
  const allModels = modelsQuery.data?.items ?? [];
  const presets = presetsQuery.data?.presets ?? [];
  const templates = templatesQuery.data?.items ?? [];

  const refresh = () => {
    client.invalidateQueries({ queryKey: ["providers"] });
    client.invalidateQueries({ queryKey: ["models"] });
  };

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const test = useMutation({
    mutationFn: (vars: { providerId: number; modelId?: number }) =>
      api.testProvider(vars.providerId, vars.modelId),
    onSuccess: (result) => {
      const latency = typeof result.latency_ms === "number" ? `（${result.latency_ms} ms）` : "";
      setNotice({
        tone: result.ok ? "ok" : "bad",
        text: `${result.ok ? "连接正常" : "连接失败"}：${result.message || "无返回信息"}${latency}`,
      });
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `健康检查失败：${error.message}` }),
  });

  const saveProvider = useMutation({
    mutationFn: (vars: { id: number | null; body: Record<string, unknown> }) =>
      vars.id === null ? api.createProvider(vars.body) : api.patchProvider(vars.id, vars.body),
    onSuccess: (result, vars) => {
      refresh();
      const created = result.models_created ?? 0;
      setNotice({
        tone: "ok",
        text:
          vars.id === null
            ? created > 0
              ? `供应商已创建，已按预设写入 ${created} 个模型`
              : "供应商已创建"
            : "供应商已保存",
      });
      setProviderSheet(null);
      setFormError(null);
      setSelectedProviderId(result.id);
    },
    onError: (error: Error) => setFormError(`保存失败：${error.message}`),
  });

  const saveModel = useMutation({
    mutationFn: (vars: { id: number | null; body: Record<string, unknown> }) =>
      vars.id === null ? api.createModel(vars.body) : api.patchModel(vars.id, vars.body),
    onSuccess: (result, vars) => {
      refresh();
      setNotice({ tone: "ok", text: vars.id === null ? "模型已添加" : "模型已保存" });
      setModelSheet(null);
      setFormError(null);
      setSelectedModelId(result.id);
    },
    onError: (error: Error) => setFormError(`保存失败：${error.message}`),
  });

  const removeProvider = useMutation({
    mutationFn: (id: number) => api.deleteProvider(id),
    onSuccess: (_data, id) => {
      refresh();
      client.invalidateQueries({ queryKey: ["remote-models", id] });
      setNotice({ tone: "ok", text: "供应商及其模型已删除" });
      setConfirmProviderId(null);
      if (selectedProviderId === id) {
        setSelectedProviderId(null);
        setSelectedModelId(null);
      }
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `删除失败：${error.message}` }),
  });

  const removeModel = useMutation({
    mutationFn: (id: number) => api.deleteModel(id),
    onSuccess: () => {
      refresh();
      setNotice({ tone: "ok", text: "模型已删除" });
      setConfirmModelId(null);
      setSelectedModelId(null);
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `删除失败：${error.message}` }),
  });

  const importModels = useMutation({
    mutationFn: (vars: { providerId: number; names: string[] }) =>
      api.importModels(vars.providerId, vars.names),
    onSuccess: (result) => {
      refresh();
      setNotice({
        tone: "ok",
        text: `已导入 ${result.created.length} 个模型，跳过已存在的 ${result.skipped.length} 个`,
      });
      setRemoteSheet(null);
      setFormError(null);
    },
    onError: (error: Error) => setFormError(`导入失败：${error.message}`),
  });

  const bindTemplate = useMutation({
    mutationFn: (vars: { templateId: number; modelId: number | null }) =>
      api.patchTemplate(vars.templateId, { default_model_id: vars.modelId }),
    onSuccess: (_result, vars) => {
      client.invalidateQueries({ queryKey: ["templates"] });
      setNotice({
        tone: "ok",
        text: vars.modelId === null ? "已解除该角色的默认模型" : "已设为该角色的默认模型",
      });
      setFormError(null);
    },
    onError: (error: Error) => setFormError(`绑定失败：${error.message}`),
  });

  const rows = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return providers.filter((provider) => {
      const byStatus =
        statusFilter === "all" ? true : statusFilter === "on" ? provider.enabled : !provider.enabled;
      if (!byStatus) return false;
      if (!kw) return true;
      return (
        provider.name.toLowerCase().includes(kw) ||
        provider.protocol.toLowerCase().includes(kw) ||
        provider.base_url.toLowerCase().includes(kw)
      );
    });
  }, [providers, statusFilter, keyword]);

  const selectedProvider = rows.find((item) => item.id === selectedProviderId) ?? rows[0] ?? null;
  const providerModels = useMemo(
    () =>
      selectedProvider === null
        ? []
        : allModels.filter((model) => model.provider_id === selectedProvider.id),
    [allModels, selectedProvider],
  );
  const selectedModel = providerModels.find((model) => model.id === selectedModelId) ?? null;
  const remoteProviderId = remoteSheet === null ? null : remoteSheet.providerId;
  const localNames = useMemo(
    () =>
      new Set(
        allModels
          .filter((model) => model.provider_id === remoteProviderId)
          .map((model) => model.model_name),
      ),
    [allModels, remoteProviderId],
  );
  const remoteProvider = remoteProviderId === null
    ? null
    : providers.find((item) => item.id === remoteProviderId) ?? null;

  const busy =
    saveProvider.isPending || saveModel.isPending || removeProvider.isPending || removeModel.isPending;

  const openProviderSheet = (edit: Provider | null) => {
    setFormError(null);
    setProviderSheet({ edit });
  };
  const openModelSheet = (providerId: number, edit: ModelEntry | null) => {
    setFormError(null);
    setModelSheet({ providerId, edit });
  };
  const openRemoteSheet = (providerId: number) => {
    setFormError(null);
    setRemoteSheet({ providerId });
  };

  function submitProvider(values: ProviderFormValues) {
    const editing = providerSheet ? providerSheet.edit : null;
    const body: Record<string, unknown> = {
      name: values.name.trim(),
      protocol: values.protocol,
      base_url: values.base_url.trim(),
      timeout_s: Math.max(1, intOr(values.timeout_s, 60)),
      max_concurrency: Math.max(1, intOr(values.max_concurrency, 2)),
      enabled: values.enabled,
    };
    if (values.api_key.trim()) body.api_key = values.api_key.trim();
    if (editing === null && values.preset_key) body.preset_key = values.preset_key;
    saveProvider.mutate({ id: editing === null ? null : editing.id, body });
  }

  function submitModel(values: ModelFormValues) {
    const body: Record<string, unknown> = {
      model_name: values.model_name.trim(),
      display_name: values.display_name.trim() || values.model_name.trim(),
      context_window: Math.max(1, intOr(values.context_window, 32000)),
      max_output_tokens: Math.max(1, intOr(values.max_output_tokens, 4096)),
      price_in: priceOrNull(values.price_in),
      price_out: priceOrNull(values.price_out),
      cap_tools: values.cap_tools,
      cap_json: values.cap_json,
      cap_vision: values.cap_vision,
      enabled: values.enabled,
    };
    if (modelSheet === null) return;
    if (modelSheet.edit === null) body.provider_id = modelSheet.providerId;
    saveModel.mutate({ id: modelSheet.edit === null ? null : modelSheet.edit.id, body });
  }

  function onProviderKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    if (rows.length === 0) return;
    event.preventDefault();
    const current = rows.findIndex((item) => item.id === selectedProvider?.id);
    const step = event.key === "ArrowDown" ? 1 : -1;
    const next = current < 0 ? 0 : (current + step + rows.length) % rows.length;
    setSelectedProviderId(rows[next].id);
    setConfirmProviderId(null);
  }

  function onModelKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    if (providerModels.length === 0) return;
    event.preventDefault();
    const current = providerModels.findIndex((item) => item.id === selectedModel?.id);
    const step = event.key === "ArrowDown" ? 1 : -1;
    const next = current < 0 ? 0 : (current + step + providerModels.length) % providerModels.length;
    setSelectedModelId(providerModels[next].id);
    setConfirmModelId(null);
  }

  const capsOf = (model: ModelEntry): string[] => {
    const caps: string[] = [];
    if (model.cap_tools) caps.push("工具");
    if (model.cap_json) caps.push("JSON");
    if (model.cap_vision) caps.push("视觉");
    return caps;
  };

  const boundTemplates = selectedModel === null
    ? []
    : templates.filter((template) => template.default_model_id === selectedModel.id);

  return (
    <Shell>
      <PageHeader
        title="供应商与模型"
        sub="供应商只描述「怎么连」，模型只描述「调什么、有什么能力」。密钥加密落盘，只显示是否已配置。"
        right={
          <div className="mc-prov-tools">
            <Seg items={FILTERS} value={statusFilter} onChange={setStatusFilter} />
            <SearchBox value={keyword} onChange={setKeyword} placeholder="搜索名称 / 协议 / 地址" width={190} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => {
                providersQuery.refetch();
                modelsQuery.refetch();
                presetsQuery.refetch();
                templatesQuery.refetch();
              }}
            />
            <Btn primary onClick={() => openProviderSheet(null)}>
              新增供应商
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        {/* 左栏：供应商清单 */}
        <div className="mc-prov-left" style={{ width: leftW }}>
          {providersQuery.isLoading ? (
            <ProviderSkeleton />
          ) : providersQuery.isError ? (
            <div className="mc-prov-error">
              <Icon name="alert" size={15} />
              <div>
                <b>供应商读取失败</b>
                <span>{(providersQuery.error as Error).message || "请求失败"}</span>
                <div>
                  <Btn onClick={() => providersQuery.refetch()}>重试</Btn>
                </div>
              </div>
            </div>
          ) : providers.length === 0 ? (
            <div className="mc-prov-emptywrap">
              <Empty
                icon="providers"
                title="还没有供应商"
                hint="先接入一个 OpenAI 兼容服务，或从预设一键创建。"
              />
              <div className="mc-prov-emptyacts">
                <Btn primary onClick={() => openProviderSheet(null)}>
                  新增供应商
                </Btn>
              </div>
            </div>
          ) : rows.length === 0 ? (
            <div className="mc-prov-emptywrap">
              <Empty
                icon="filter"
                title="没有匹配的供应商"
                hint="换关键词或把状态筛选切回「全部」。"
              />
              <div className="mc-prov-emptyacts">
                <Btn
                  onClick={() => {
                    setKeyword("");
                    setStatusFilter("all");
                  }}
                >
                  清空筛选
                </Btn>
              </div>
            </div>
          ) : (
            <div className="mc-prov-left-scroll">
              <div className="mc-prov-cols" aria-hidden="true">
                <span />
                <span>名称 / 类型</span>
                <span className="is-num">模型</span>
                <span />
              </div>
              <div className="mc-prov-rows" role="listbox" tabIndex={0} onKeyDown={onProviderKeyDown}>
                {rows.map((provider) => {
                  const on = provider.id === selectedProvider?.id;
                  return (
                    <div
                      role="option"
                      aria-selected={on}
                      key={provider.id}
                      className={`mc-prov-row${on ? " is-on" : ""}`}
                      onClick={() => {
                        setSelectedProviderId(provider.id);
                        setConfirmProviderId(null);
                        setConfirmModelId(null);
                      }}
                      onDoubleClick={() => openProviderSheet(provider)}
                    >
                      <span className="mc-prov-dotcell">
                        <Dot tone={provider.enabled ? "ok" : "idle"} />
                      </span>
                      <span className="mc-prov-row-main">
                        <span className="mc-prov-row-name">{provider.name}</span>
                        <span className="mc-prov-row-type">{provider.protocol}</span>
                      </span>
                      <span className="mc-prov-num">{provider.models_count}</span>
                      <span />
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* 右栏：供应商详情 + 模型清单 */}
        <SplitHandle
          orientation="v"
          label="调整供应商列表宽度"
          onDelta={(delta) =>
            setLeftW((current) => {
              const next = clamp(current + delta, 220, 460);
              writeSize("am.prov.leftW", next);
              return next;
            })
          }
        />

        <div className="mc-prov-detail">
          {providersQuery.isLoading ? (
            <div style={{ padding: "12px 14px" }}>
              <span className="mc-skel" style={{ height: 14, width: 180, display: "block", marginBottom: 10 }} />
              <span className="mc-skel" style={{ height: 9, width: 260, display: "block", marginBottom: 18 }} />
              <ModelSkeleton />
            </div>
          ) : providersQuery.isError ? (
            <div className="mc-prov-error mc-prov-error-page">
              <Icon name="alert" size={15} />
              <div>
                <b>供应商读取失败</b>
                <span>{(providersQuery.error as Error).message || "请求失败"}</span>
                <div>
                  <Btn onClick={() => providersQuery.refetch()}>重试</Btn>
                </div>
              </div>
            </div>
          ) : selectedProvider === null ? (
            <div className="mc-prov-emptywrap">
              <Empty
                icon="filter"
                title="没有匹配的供应商"
                hint="左侧筛选把当前供应商排除了。"
              />
              <div className="mc-prov-emptyacts">
                <Btn
                  onClick={() => {
                    setKeyword("");
                    setStatusFilter("all");
                  }}
                >
                  清空筛选
                </Btn>
              </div>
            </div>
          ) : (
            <>
              <div className="mc-prov-dhead">
                <div className="mc-prov-dtitle">
                  <div className="mc-prov-dname">
                    <b>{selectedProvider.name}</b>
                    <Chip tone={selectedProvider.enabled ? "ok" : "warn"}>
                      {selectedProvider.enabled ? "启用" : "停用"}
                    </Chip>
                  </div>
                  <div className="mc-prov-dsub">{selectedProvider.base_url}</div>
                  <div className="mc-prov-facts">
                    <span>{selectedProvider.protocol}</span>
                    <span className={selectedProvider.has_key ? undefined : "is-off"}>
                      密钥 {selectedProvider.has_key ? "已配置" : "未配置"}
                    </span>
                    <span>超时 {selectedProvider.timeout_s}s</span>
                    <span>并发 {selectedProvider.max_concurrency}</span>
                    <span>模型 {providerModels.length}</span>
                  </div>
                </div>
                <div className="mc-prov-acts">
                  <Btn
                    onClick={() =>
                      test.mutate({
                        providerId: selectedProvider.id,
                        modelId: providerModels.find((model) => model.enabled)?.id,
                      })
                    }
                    disabled={test.isPending}
                  >
                    <Icon name="bolt" size={12} />
                    {test.isPending ? "检查中…" : "健康检查"}
                  </Btn>
                  <Btn onClick={() => openProviderSheet(selectedProvider)}>编辑</Btn>
                  <Btn onClick={() => setKeySheet(selectedProvider)}>
                    保存密钥
                  </Btn>
                  <button
                    type="button"
                    className={`mc-btn${confirmProviderId === selectedProvider.id ? " is-danger" : ""}`}
                    onClick={() => {
                      if (confirmProviderId === selectedProvider.id) {
                        removeProvider.mutate(selectedProvider.id);
                        return;
                      }
                      setConfirmProviderId(selectedProvider.id);
                      setConfirmModelId(null);
                    }}
                    disabled={removeProvider.isPending}
                  >
                    {confirmProviderId === selectedProvider.id ? "确认删除？" : "删除"}
                  </button>
                </div>
              </div>

              <div className="mc-prov-mtools">
                <Section label={`模型 · ${providerModels.length}`} />
                <div className="mc-prov-tools">
                  <Btn
                    onClick={() => openRemoteSheet(selectedProvider.id)}
                    disabled={selectedProvider.protocol !== "openai_chat"}
                  >
                    <Icon name="download" size={12} />
                    拉取模型
                  </Btn>
                  <Btn primary onClick={() => openModelSheet(selectedProvider.id, null)}>
                    <Icon name="plus" size={12} />
                    新增模型
                  </Btn>
                </div>
              </div>

              {modelsQuery.isLoading ? (
                <ModelSkeleton />
              ) : modelsQuery.isError ? (
                <div className="mc-prov-error">
                  <Icon name="alert" size={15} />
                  <div>
                    <b>模型读取失败</b>
                    <span>{(modelsQuery.error as Error).message || "请求失败"}</span>
                    <div>
                      <Btn onClick={() => modelsQuery.refetch()}>重试</Btn>
                    </div>
                  </div>
                </div>
              ) : providerModels.length === 0 ? (
                <div className="mc-prov-emptywrap">
                  <Empty
                    icon="layers"
                    title="这个供应商还没有模型"
                    hint="可以拉取远程模型清单，或手动补齐上下文与能力参数。"
                  />
                  <div className="mc-prov-emptyacts">
                    <Btn primary onClick={() => openModelSheet(selectedProvider.id, null)}>
                      新增模型
                    </Btn>
                    <Btn
                      onClick={() => openRemoteSheet(selectedProvider.id)}
                      disabled={selectedProvider.protocol !== "openai_chat"}
                    >
                      拉取模型
                    </Btn>
                  </div>
                  <InlineDiscovery
                    provider={selectedProvider}
                    onImported={refresh}
                    onOpenSheet={() => openRemoteSheet(selectedProvider.id)}
                    onNotice={setNotice}
                  />
                </div>
              ) : (
                <div className="mc-prov-models" role="listbox" tabIndex={0} onKeyDown={onModelKeyDown}>
                  <div className="mc-prov-mcols" aria-hidden="true">
                    <span>模型</span>
                    <span>显示名</span>
                    <span className="is-num">上下文</span>
                    <span className="is-num">输出</span>
                    <span>能力</span>
                  </div>
                  {providerModels.map((model) => {
                    const on = model.id === selectedModel?.id;
                    return (
                      <div
                        role="option"
                        aria-selected={on}
                        key={model.id}
                        className={`mc-prov-mrow${on ? " is-on" : ""}`}
                        onClick={() => {
                          setSelectedModelId(model.id);
                          setConfirmModelId(null);
                        }}
                        onDoubleClick={() => openModelSheet(model.provider_id, model)}
                      >
                        <span className="mc-prov-model">{model.model_name}</span>
                        <span className="mc-prov-display">{model.display_name || "—"}</span>
                        <span className="mc-prov-num">{model.context_window}</span>
                        <span className="mc-prov-num">{model.max_output_tokens}</span>
                        <span className="mc-prov-capwrap">
                          {capsOf(model).length === 0 ? (
                            <span className="mc-faint">—</span>
                          ) : (
                            capsOf(model).map((cap) => (
                              <span className="mc-mono" key={cap}>
                                {cap}
                              </span>
                            ))
                          )}
                          {model.enabled ? null : <Chip tone="warn">停用</Chip>}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          )}
        </div>

        {/* 检视器：选中的模型 */}
        {selectedModel === null ? null : (
          <aside className="mc-inspector">
            <div className="mc-prov-insp-head">
              <Dot tone={selectedModel.enabled ? "ok" : "idle"} />
              <b>{selectedModel.model_name}</b>
            </div>
            <div className="mc-prov-dsub">{selectedModel.display_name || "未设置显示名"}</div>

            <div className="mc-prov-actions">
              <div className="mc-prov-actions-row">
                <Btn
                  onClick={() =>
                    test.mutate({ providerId: selectedModel.provider_id, modelId: selectedModel.id })
                  }
                  disabled={test.isPending}
                >
                  健康检查
                </Btn>
                <Btn onClick={() => openModelSheet(selectedModel.provider_id, selectedModel)}>编辑</Btn>
              </div>
              <Btn
                primary
                onClick={() => {
                  setFormError(null);
                  setDefaultSheet(selectedModel);
                }}
              >
                设为默认模型
              </Btn>
              <button
                type="button"
                className={`mc-btn${confirmModelId === selectedModel.id ? " is-danger" : ""}`}
                onClick={() => {
                  if (confirmModelId === selectedModel.id) {
                    removeModel.mutate(selectedModel.id);
                    return;
                  }
                  setConfirmModelId(selectedModel.id);
                }}
                disabled={removeModel.isPending}
              >
                {confirmModelId === selectedModel.id ? "确认删除这个模型？" : "删除模型"}
              </button>
            </div>

            <Section label="参数" />
            <KV k="上下文窗口" v={<span className="mc-num">{selectedModel.context_window}</span>} />
            <KV k="最大输出" v={<span className="mc-num">{selectedModel.max_output_tokens}</span>} />
            <KV
              k="输入价"
              v={
                <span className="mc-num">
                  {selectedModel.price_in === null ? "未设置" : selectedModel.price_in}
                </span>
              }
            />
            <KV
              k="输出价"
              v={
                <span className="mc-num">
                  {selectedModel.price_out === null ? "未设置" : selectedModel.price_out}
                </span>
              }
            />

            <Section label="能力" />
            <div className="mc-prov-chipwrap">
              {capsOf(selectedModel).length === 0 ? (
                <span className="mc-faint">未声明任何能力</span>
              ) : (
                capsOf(selectedModel).map((cap) => (
                  <Chip key={cap} tone="on">
                    {cap}
                  </Chip>
                ))
              )}
            </div>

            <Section label="绑定的角色" />
            {boundTemplates.length === 0 ? (
              <div className="mc-faint">没有角色把它作为默认模型。</div>
            ) : (
              <div className="mc-prov-chipwrap">
                {boundTemplates.map((template) => (
                  <Chip key={template.id} tone="ok">
                    {template.name}
                  </Chip>
                ))}
              </div>
            )}
          </aside>
        )}
      </div>

      <div className="mc-prov-foot">
        <span>
          <b>{providers.length}</b> 个供应商 · <b>{allModels.length}</b> 个模型 · 选中模型可在右侧设为默认、↑↓ 切换、双击编辑
        </span>
        <span className="mc-prov-foot-right">
          {test.isPending ? <span>健康检查中…</span> : null}
          {notice ? <span className={notice.tone === "bad" ? "is-bad" : "is-ok"}>{notice.text}</span> : null}
        </span>
      </div>

      {providerSheet ? (
        <ProviderSheet
          edit={providerSheet.edit}
          presets={presets}
          busy={saveProvider.isPending}
          error={formError}
          onClose={() => {
            setProviderSheet(null);
            setFormError(null);
          }}
          onSubmit={submitProvider}
        />
      ) : null}

      {modelSheet ? (
        <ModelSheet
          edit={modelSheet.edit}
          busy={saveModel.isPending}
          error={formError}
          onClose={() => {
            setModelSheet(null);
            setFormError(null);
          }}
          onSubmit={submitModel}
        />
      ) : null}

      {keySheet ? (
        <KeySheet
          provider={keySheet}
          busy={saveProvider.isPending}
          error={formError}
          onClose={() => {
            setKeySheet(null);
            setFormError(null);
          }}
          onSubmit={(apiKey) =>
            saveProvider.mutate(
              { id: keySheet.id, body: { api_key: apiKey } },
              {
                onSuccess: () => {
                  setNotice({ tone: "ok", text: apiKey ? "密钥已保存" : "密钥已清空" });
                  setKeySheet(null);
                  setFormError(null);
                },
              },
            )
          }
        />
      ) : null}

      {remoteSheet && remoteProvider ? (
        <RemoteSheet
          provider={remoteProvider}
          localNames={localNames}
          busy={importModels.isPending}
          error={formError}
          onClose={() => {
            setRemoteSheet(null);
            setFormError(null);
          }}
          onImport={(names) => importModels.mutate({ providerId: remoteProvider.id, names })}
        />
      ) : null}

      {defaultSheet ? (
        <DefaultSheet
          model={defaultSheet}
          templates={templates}
          busyTemplateId={bindTemplate.isPending ? (bindTemplate.variables ? bindTemplate.variables.templateId : null) : null}
          error={formError}
          onClose={() => {
            setDefaultSheet(null);
            setFormError(null);
          }}
          onBind={(templateId, modelId) => bindTemplate.mutate({ templateId, modelId })}
        />
      ) : null}
    </Shell>
  );
}
