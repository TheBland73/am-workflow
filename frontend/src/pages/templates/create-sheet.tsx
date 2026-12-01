/** 新建抽屉：从角色键与名称起一份新模板。 */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { ModelEntry } from "../../api/types";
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
import { MEETING_ROLE_OPTIONS, intOr, useEscape } from "./shared";
import "../../ui/mac/providers.css";

export function CreateSheet({
  models,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  models: ModelEntry[];
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (values: {
    role_key: string;
    name: string;
    system_prompt: string;
    max_steps: number;
    default_model_id: number | null;
    meta: { description?: string; meeting_roles?: string[] };
  }) => void;
}) {
  const [roleKey, setRoleKey] = useState("");
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [maxSteps, setMaxSteps] = useState("3");
  const [modelId, setModelId] = useState("");
  const [description, setDescription] = useState("");
  const [meetingRoles, setMeetingRoles] = useState<string[]>([]);

  useEscape(onClose);

  const key = roleKey.trim();
  const keyBad = key !== "" && !/^[a-z][a-z0-9_]+$/.test(key);
  const valid = key.length >= 2 && !keyBad && name.trim().length > 0 && prompt.trim().length > 0;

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
        aria-label="新建角色"
        style={{ width: 640 }}
        onSubmit={(event) => {
          event.preventDefault();
          if (!valid) return;
          onSubmit({
            role_key: key,
            name: name.trim(),
            system_prompt: prompt,
            max_steps: Math.min(64, Math.max(1, intOr(maxSteps, 3))),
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
            <div className="mc-sheet-title">新建角色</div>
            <div className="mc-prov-sheet-sub">自定义角色只影响你自己；内置角色不能删除。</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <div className="mc-prov-fields">
            <label className="mc-prov-block">
              <span className="mc-label">角色键</span>
              <input
                className={`mc-field${keyBad ? " is-invalid" : ""}`}
                value={roleKey}
                placeholder="小写字母开头，可含数字与下划线"
                onChange={(event) => setRoleKey(event.target.value)}
              />
              {keyBad ? <span className="mc-hint is-bad">只能用 a-z、0-9、_，且以字母开头。</span> : null}
            </label>
            <label className="mc-prov-block">
              <span className="mc-label">名称</span>
              <input
                className="mc-field"
                value={name}
                placeholder="例如：接口契约审查"
                onChange={(event) => setName(event.target.value)}
              />
            </label>
          </div>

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

          <label className="mc-prov-block">
            <span className="mc-label">简介</span>
            <input
              className="mc-field"
              value={description}
              placeholder="一句话说明这个角色干什么"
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
          </div>

          <label className="mc-prov-block">
            <span className="mc-label">系统提示词</span>
            <textarea
              className="mc-field mc-prov-textarea"
              value={prompt}
              spellCheck={false}
              placeholder="只写这个角色的职责，不写平台规则。"
              onChange={(event) => setPrompt(event.target.value)}
            />
            <span className="mc-hint">{prompt.length} 字符</span>
          </label>

          {error ? <div className="mc-sheet-err">{error}</div> : null}
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose} disabled={busy}>
            取消
          </Btn>
          <Btn primary type="submit" disabled={busy || !valid}>
            {busy ? "新建中…" : "新建角色"}
          </Btn>
        </div>
      </form>
    </div>
  );
}

