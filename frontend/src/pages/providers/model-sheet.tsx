import { useState } from "react";
import type { AgentTemplate, ModelEntry, Provider, RemoteModel } from "../../api/types";
import { Btn, IconButton, Section } from "../../ui/mac/kit";
import { NEW_MODEL, useEscape, type ModelFormValues } from "./format";

/** 模型条目的抽屉：新增/编辑、设为角色默认、从远程拉取。 */

/* ── 模型表单 ──────────────────────────────────────────────────── */

export function ModelSheet({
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
          kind: edit.kind ?? "http",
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
              <span className="mc-label">接入位</span>
              <select
                className="mc-field"
                value={values.kind}
                onChange={(event) =>
                  setValues((prev) => ({ ...prev, kind: event.target.value as "http" | "cli" }))
                }
              >
                <option value="http">http（供应商协议）</option>
                <option value="cli">cli（本地命令行）</option>
              </select>
            </label>
          </div>

          <div className="mc-prov-fields">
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

/* ── 标记「默认模型」= 绑定角色模板 ─────────────────────────────── */

export function DefaultSheet({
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

export function RemoteSheet({
  provider,
  localNames,
  items,
  pending,
  failed,
  errorMessage,
  fetching,
  busy,
  error,
  onClose,
  onRetry,
  onImport,
}: {
  provider: Provider;
  localNames: Set<string>;
  items: RemoteModel[];
  pending: boolean;
  failed: boolean;
  errorMessage: string;
  fetching: boolean;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onRetry: () => void;
  onImport: (names: string[]) => void;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  useEscape(onClose);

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

          {pending ? (
            <div className="mc-prov-discovery">读取远程模型列表…</div>
          ) : failed ? (
            <div className="mc-prov-discovery is-bad">
              <span>读取模型失败：{errorMessage || "请求失败"}</span>
              <Btn onClick={onRetry}>重试</Btn>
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
          <Btn onClick={onRetry} disabled={fetching}>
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
