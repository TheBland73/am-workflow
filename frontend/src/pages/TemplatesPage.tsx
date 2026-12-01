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

type Notice = { tone: "ok" | "bad"; text: string };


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

import { PromptSheet } from "./templates/prompt-sheet";
import { EditSheet } from "./templates/edit-sheet";
import { CreateSheet } from "./templates/create-sheet";
import { scopeLabel } from "./templates/shared";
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
              k="组会角色"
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
