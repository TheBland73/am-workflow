/** 编辑抽屉：改名字、提示词、步数上限与默认模型。 */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { AgentTemplate, ModelEntry } from "../../api/types";
import { Shell } from "../../ui/mac/Shell";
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
} from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { MEETING_ROLE_OPTIONS, scopeLabel, intOr, useEscape } from "./shared";
import "../../ui/mac/providers.css";

export function EditSheet({
  template,
  models,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  template: AgentTemplate;
  models: ModelEntry[];
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (values: {
    system_prompt: string;
    max_steps: number;
    default_model_id: number | null;
    meta: { description?: string; meeting_roles?: string[] };
  }) => void;
}) {
  const [prompt, setPrompt] = useState(template.system_prompt);
  const [maxSteps, setMaxSteps] = useState(String(template.max_steps));
  const [modelId, setModelId] = useState(template.default_model_id === null ? "" : String(template.default_model_id));
  const [description, setDescription] = useState(String(template.meta?.description ?? ""));
  const [meetingRoles, setMeetingRoles] = useState<string[]>(template.meta?.meeting_roles ?? []);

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
        aria-label={`编辑角色 ${template.name}`}
        style={{ width: 640 }}
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit({
            system_prompt: prompt,
            max_steps: Math.min(64, Math.max(1, intOr(maxSteps, template.max_steps))),
            default_model_id: modelId === "" ? null : Number(modelId),
            meta: {
              ...(description.trim() ? { description: description.trim() } : {}),
              ...(meetingRoles.length ? { meeting_roles: meetingRoles } : {}),
            },
          });
        }}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{template.name}</div>
            <div className="mc-prov-sheet-sub">{template.role_key} · {scopeLabel(template.memory_scope)}</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">默认模型</span>
              <div className="mc-prov-selectwrap">
                <select
                  className="mc-field mc-prov-select"
                  value={modelId}
                  onChange={(event) => setModelId(event.target.value)}
                >
                  <option value="">不绑定 · 取第一个可用模型</option>
                  {models.map((model) => (
                    <option key={model.id} value={String(model.id)}>
                      {model.display_name || model.model_name}
                    </option>
                  ))}
                </select>
              </div>
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">最大步数</span>
              <input
                className="mc-field"
                type="number"
                min={1}
                max={64}
                value={maxSteps}
                onChange={(event) => setMaxSteps(event.target.value)}
              />
            </label>
          </div>

          <div className="mc-prov-block">
            <span className="mc-label">记忆作用域</span>
            <div className="mc-prov-facts">
              <span>{scopeLabel(template.memory_scope)}</span>
              <span className="is-off">只读 · 后端暂未开放修改</span>
            </div>
          </div>

          <label className="mc-prov-block">
            <span className="mc-label">简介</span>
            <input
              className="mc-field"
              value={description}
              placeholder="一句话说明这个角色干什么（列表里展示）"
              onChange={(event) => setDescription(event.target.value)}
            />
          </label>

          <div className="mc-prov-block">
            <span className="mc-label">能参加哪种组会</span>
            <div className="mc-roster-roles">
              {MEETING_ROLE_OPTIONS.map((option) => {
                const on = meetingRoles.includes(option.value);
                return (
                  <label key={option.value} className={`mc-chip-btn${on ? " is-on" : ""}`}>
                    <input
                      type="checkbox"
                      checked={on}
                      onChange={() =>
                        setMeetingRoles(
                          on
                            ? meetingRoles.filter((value) => value !== option.value)
                            : [...meetingRoles, option.value],
                        )
                      }
                    />
                    {option.label}
                  </label>
                );
              })}
            </div>
            <span className="mc-hint">不勾选表示不参加任何组会；讨论与评价分别对应讨论与多方评价。</span>
          </div>

          <label className="mc-prov-block">
            <span className="mc-label">系统提示词</span>
            <textarea
              className="mc-field mc-prov-textarea"
              value={prompt}
              spellCheck={false}
              onChange={(event) => setPrompt(event.target.value)}
            />
            <span className="mc-hint">{prompt.length} 字符 · 只写职责，不写平台规则。</span>
          </label>

          {error ? <div className="mc-sheet-err">{error}</div> : null}
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose} disabled={busy}>
            取消
          </Btn>
          <Btn primary type="submit" disabled={busy}>
            {busy ? "保存中…" : "保存"}
          </Btn>
        </div>
      </form>
    </div>
  );
}

