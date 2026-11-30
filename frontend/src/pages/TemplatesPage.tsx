import { useEffect, useMemo, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { AgentTemplate, ModelEntry } from "../api/types";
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
} from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import "../ui/mac/providers.css";

const SCOPE_LABEL: Record<string, string> = {
  agent: "L1 角色私有",
  session: "L0 本次会话",
  project: "L2 项目",
  global: "L3 平台",
};

type Notice = { tone: "ok" | "bad"; text: string };

/** 会议类型：与后端 meta.meeting_roles 的取值一致。 */
const MEETING_ROLE_OPTIONS = [
  { value: "discussion", label: "讨论" },
  { value: "review", label: "评审" },
];

function scopeLabel(scope: string): string {
  return SCOPE_LABEL[scope] ?? scope ?? "未标注";
}

function intOr(value: string, fallback: number): number {
  const parsed = Number(value.trim());
  return Number.isFinite(parsed) && value.trim() !== "" ? Math.trunc(parsed) : fallback;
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

function TemplateSkeleton() {
  return (
    <div aria-busy="true">
      {[0, 1, 2, 3, 4, 5].map((index) => (
        <div className="mc-prov-skel-row" key={index}>
          <span className="mc-skel" style={{ height: 9, width: "54%" }} />
          <span className="mc-skel" style={{ height: 9, width: 64 }} />
          <span className="mc-skel" style={{ height: 9, width: 20, justifySelf: "end" }} />
          <span className="mc-skel" style={{ height: 9, width: 70 }} />
        </div>
      ))}
    </div>
  );
}

/* ── 全文 ──────────────────────────────────────────────────────── */

function PromptSheet({ template, onClose }: { template: AgentTemplate; onClose: () => void }) {
  useEscape(onClose);
  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="mc-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={`${template.name} 的系统提示词`}
        style={{ width: 620 }}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{template.name} · 系统提示词</div>
            <div className="mc-prov-sheet-sub">{template.role_key} · {template.system_prompt.length} 字符</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          {template.system_prompt.trim().length === 0 ? (
            <div className="mc-faint">这个角色还没有写系统提示词。</div>
          ) : (
            <pre className="mc-prov-prompt-full">{template.system_prompt}</pre>
          )}
          <div className="mc-hint">
            系统提示词里只写这个角色的职责，平台规则由引擎统一注入。
          </div>
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose}>关闭</Btn>
        </div>
      </div>
    </div>
  );
}

/* ── 编辑 ──────────────────────────────────────────────────────── */

function EditSheet({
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
            <span className="mc-label">能参加哪种会议</span>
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
            <span className="mc-hint">不勾选表示不参加任何会议；讨论与评审分别对应讨论会与评审会。</span>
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

/* ── 新建 ──────────────────────────────────────────────────────── */

function CreateSheet({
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
            <span className="mc-label">能参加哪种会议</span>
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

/* ── 页面 ──────────────────────────────────────────────────────── */

export default function TemplatesPage() {
  const client = useQueryClient();
  const [keyword, setKeyword] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [editTarget, setEditTarget] = useState<AgentTemplate | null>(null);
  const [promptTarget, setPromptTarget] = useState<AgentTemplate | null>(null);
  const [creating, setCreating] = useState(false);

  const templatesQuery = useQuery({ queryKey: ["templates"], queryFn: api.templates });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: () => api.models() });

  const templates = templatesQuery.data?.items ?? [];
  const models = modelsQuery.data?.items ?? [];

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const save = useMutation({
    mutationFn: (vars: {
      id: number;
      body: {
        system_prompt: string;
        max_steps: number;
        default_model_id: number | null;
        meta?: { description?: string; meeting_roles?: string[] };
      };
    }) => api.patchTemplate(vars.id, vars.body),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["templates"] });
      setNotice({ tone: "ok", text: "已保存" });
      setEditTarget(null);
      setFormError(null);
    },
    onError: (error: Error) => setFormError(`保存失败：${error.message}`),
  });

  const create = useMutation({
    mutationFn: (values: {
      role_key: string;
      name: string;
      system_prompt: string;
      max_steps: number;
      default_model_id: number | null;
      meta: { description?: string; meeting_roles?: string[] };
    }) => api.createTemplate(values),
    onSuccess: (row) => {
      client.invalidateQueries({ queryKey: ["templates"] });
      setNotice({ tone: "ok", text: `已新建角色「${row.name}」` });
      setCreating(false);
      setFormError(null);
      setSelectedId(row.id);
    },
    onError: (error: Error) => setFormError(`新建失败：${error.message}`),
  });

  const remove = useMutation({
    mutationFn: (row: AgentTemplate) => api.deleteTemplate(row.id),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["templates"] });
      setNotice({ tone: "ok", text: "已删除自定义角色" });
      setEditTarget(null);
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `删除失败：${error.message}` }),
  });

  const rows = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    if (!kw) return templates;
    return templates.filter(
      (template) =>
        template.name.toLowerCase().includes(kw) ||
        template.role_key.toLowerCase().includes(kw) ||
        template.system_prompt.toLowerCase().includes(kw) ||
        template.tools_json.some((tool) => tool.toLowerCase().includes(kw)),
    );
  }, [templates, keyword]);

  const selected = rows.find((template) => template.id === selectedId) ?? rows[0] ?? null;
  const modelName = (id: number | null): string => {
    if (id === null) return "";
    const found = models.find((model) => model.id === id);
    return found ? found.display_name || found.model_name : `#${id}`;
  };

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    if (rows.length === 0) return;
    event.preventDefault();
    const current = rows.findIndex((template) => template.id === selected?.id);
    const step = event.key === "ArrowDown" ? 1 : -1;
    const next = current < 0 ? 0 : (current + step + rows.length) % rows.length;
    setSelectedId(rows[next].id);
  }

  const boundCount = templates.filter((template) => template.default_model_id !== null).length;

  return (
    <Shell>
      <PageHeader
        title="角色模板"
        sub="角色（谁）与模型（用哪个模型）解耦：模板绑定默认模型，运行时可覆盖。系统提示词里只写这个角色的职责，平台规则由引擎统一注入。"
        right={
          <div className="mc-prov-tools">
            <SearchBox value={keyword} onChange={setKeyword} placeholder="搜索角色 / 提示词 / 工具" width={200} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => {
                templatesQuery.refetch();
                modelsQuery.refetch();
              }}
            />
            <Btn
              primary
              onClick={() => {
                setFormError(null);
                setCreating(true);
              }}
            >
              新建角色
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll">
          {templatesQuery.isLoading ? (
            <TemplateSkeleton />
          ) : templatesQuery.isError ? (
            <div className="mc-prov-error">
              <Icon name="alert" size={15} />
              <div>
                <b>角色模板读取失败</b>
                <span>{(templatesQuery.error as Error).message || "请求失败"}</span>
                <div>
                  <Btn onClick={() => templatesQuery.refetch()}>重试</Btn>
                </div>
              </div>
            </div>
          ) : templates.length === 0 ? (
            <div className="mc-prov-emptywrap">
              <Empty
                icon="agents"
                title="还没有角色模板"
                hint="角色模板由后端初始化，可以刷新再试。"
              />
              <div className="mc-prov-emptyacts">
                <Btn onClick={() => templatesQuery.refetch()}>刷新</Btn>
              </div>
            </div>
          ) : rows.length === 0 ? (
            <div className="mc-prov-emptywrap">
              <Empty
                icon="filter"
                title="没有匹配的角色"
                hint="试试角色名、role_key、提示词正文或工具名。"
              />
              <div className="mc-prov-emptyacts">
                <Btn onClick={() => setKeyword("")}>清空筛选</Btn>
              </div>
            </div>
          ) : (
            <>
              <div className="mc-prov-tcols" aria-hidden="true">
                <span>角色</span>
                <span>提示词</span>
                <span className="is-num">步数</span>
                <span>默认模型</span>
                <span>工具</span>
                <span />
              </div>
              <div
                className="mc-prov-rows"
                role="listbox"
                tabIndex={0}
                onKeyDown={onKeyDown}
              >
                {rows.map((template) => {
                  const on = template.id === selected?.id;
                  return (
                    <div
                      role="option"
                      aria-selected={on}
                      key={template.id}
                      className={`mc-prov-trow${on ? " is-on" : ""}`}
                      onClick={() => setSelectedId(template.id)}
                      onDoubleClick={() => {
                        setFormError(null);
                        setEditTarget(template);
                      }}
                    >
                      <span className="mc-prov-tname">
                        {template.name}
                        <em>{template.role_key}</em>
                      </span>
                      <span className="mc-prov-tscope">{template.system_prompt.length} 字</span>
                      <span className="mc-prov-tsteps">{template.max_steps}</span>
                      <span className={`mc-prov-tmodel${template.default_model_id === null ? " is-off" : ""}`}>
                        {template.default_model_id === null ? "未绑定" : modelName(template.default_model_id)}
                      </span>
                      <span className="mc-prov-ttools">
                        {template.tools_json.length === 0 ? "—" : `${template.tools_json.length} 项`}
                      </span>
                      <span />
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>

        {selected === null ? null : (
          <aside className="mc-inspector">
            <div className="mc-prov-insp-head">
              <Dot tone="run" />
              <b>{selected.name}</b>
            </div>
            <div className="mc-prov-dsub">{selected.role_key}</div>

            <div className="mc-prov-actions">
              <div className="mc-prov-actions-row">
                <Btn
                  primary
                  onClick={() => {
                    setFormError(null);
                    setEditTarget(selected);
                  }}
                >
                  编辑角色
                </Btn>
                <Btn onClick={() => setPromptTarget(selected)}>看全文</Btn>
                <Btn
                  danger
                  disabled={selected.builtin !== false}
                  onClick={() => {
                    if (window.confirm(`删除自定义角色「${selected.name}」？`)) remove.mutate(selected);
                  }}
                >
                  删除
                </Btn>
              </div>
              {selected.builtin !== false ? (
                <div className="mc-prov-dsub">内置角色由代码播种，只能改不能删。</div>
              ) : null}
            </div>

            <Section label="绑定" />
            <KV k="默认模型" v={
              selected.default_model_id === null ? (
                <span className="mc-faint">未绑定 · 取第一个可用模型</span>
              ) : (
                <span>{modelName(selected.default_model_id)}</span>
              )
            } />
            <KV k="记忆作用域" v={scopeLabel(selected.memory_scope)} />
            <KV k="最大步数" v={<span className="mc-num">{selected.max_steps}</span>} />
            <KV
              k="会议角色"
              v={
                selected.meta?.meeting_roles?.length ? (
                  <span>{selected.meta.meeting_roles.map((role) => (role === "discussion" ? "讨论" : role === "review" ? "评审" : role)).join(" / ")}</span>
                ) : (
                  <span className="mc-faint">不参加</span>
                )
              }
            />
            {selected.meta?.description ? <KV k="简介" v={<span>{String(selected.meta?.description ?? "")}</span>} /> : null}

            <Section label="能力标签" />
            <div className="mc-prov-chipwrap">
              {selected.tools_json.length === 0 ? (
                <span className="mc-faint">未声明工具</span>
              ) : (
                selected.tools_json.map((tool) => (
                  <Chip key={tool} tone="on">
                    {tool}
                  </Chip>
                ))
              )}
            </div>

            <Section label="系统提示词" />
            {selected.system_prompt.trim().length === 0 ? (
              <div className="mc-faint">还没有写提示词。</div>
            ) : (
              <>
                <div
                  className="mc-prov-prompt"
                  role="button"
                  tabIndex={0}
                  onClick={() => setPromptTarget(selected)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      setPromptTarget(selected);
                    }
                  }}
                >
                  {selected.system_prompt}
                </div>
                <button
                  type="button"
                  className="mc-prov-quick"
                  onClick={() => setPromptTarget(selected)}
                >
                  <Icon name="right" size={11} />
                  展开全文
                </button>
              </>
            )}
          </aside>
        )}
      </div>

      <div className="mc-prov-foot">
        <span>
          共 <b>{templates.length}</b> 个角色 · 已绑定默认模型 <b>{boundCount}</b> 个 · 列表中 ↑↓ 切换，双击编辑
        </span>
        <span className="mc-prov-foot-right">
          {notice ? <span className={notice.tone === "bad" ? "is-bad" : "is-ok"}>{notice.text}</span> : null}
        </span>
      </div>

      {editTarget ? (
        <EditSheet
          template={editTarget}
          models={models}
          busy={save.isPending}
          error={formError}
          onClose={() => {
            setEditTarget(null);
            setFormError(null);
          }}
          onSubmit={(values) => save.mutate({ id: editTarget.id, body: values })}
        />
      ) : null}

      {creating ? (
        <CreateSheet
          models={models}
          busy={create.isPending}
          error={formError}
          onClose={() => {
            setCreating(false);
            setFormError(null);
          }}
          onSubmit={(values) => create.mutate(values)}
        />
      ) : null}

      {promptTarget ? (
        <PromptSheet template={promptTarget} onClose={() => setPromptTarget(null)} />
      ) : null}
    </Shell>
  );
}
