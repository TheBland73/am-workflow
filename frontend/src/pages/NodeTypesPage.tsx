import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { NodeType, NodeTypeField, NodeTypeInput, NodeTypeKind, NodeTypePort } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, Chip, Dot, Empty, IconButton, KV, PageHeader, Section, SearchBox } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import {
  filterNodeTypeRegistry,
  groupNodeTypes,
  nodeTypeGroup,
  nodeTypeLabel,
} from "../ui/mac/node-type-groups";
import { NodePreview } from "../ui/mac/graph/node-preview";
import "../ui/mac/node-types.css";

import { TypeSheet } from "./node-types/type-sheet";
import { SOURCE_LABEL, shortKind, type Notice } from "./node-types/shared";
/* 这一页只做一件事：把「节点类型」当成可编辑的模板来管。
 * 类型 = 声明（端口 + 配置字段 + UI 分组）+ 一个执行原语；流程里的节点只是引用它。
 * 内置类型来自后端 catalog，库里只是投影：改过的行会标「已自定义」，升级不覆盖。 */
/* ── 主页面 ────────────────────────────────────────────────────── */

export function NodeTypesPage() {
  const client = useQueryClient();
  const [keyword, setKeyword] = useState("");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [showDisabled, setShowDisabled] = useState(true);
  const [editTarget, setEditTarget] = useState<NodeType | "new" | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  const typesQuery = useQuery({
    queryKey: ["node-types", showDisabled],
    queryFn: () => api.nodeTypes({ includeDisabled: showDisabled }),
  });
  const paletteQuery = useQuery({ queryKey: ["node-type-palette"], queryFn: () => api.nodeTypePalette() });

  const types = typesQuery.data?.items ?? [];
  const executors = paletteQuery.data?.executors ?? [];
  const kinds = paletteQuery.data?.kinds ?? [];

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const refresh = () => {
    client.invalidateQueries({ queryKey: ["node-types"] });
    client.invalidateQueries({ queryKey: ["node-type-palette"] });
  };

  const create = useMutation({
    mutationFn: (body: NodeTypeInput) => api.createNodeType(body),
    onSuccess: (created) => {
      refresh();
      setEditTarget(null);
      setFormError(null);
      setSelectedKey(created.type_key);
      setNotice({ tone: "ok", text: `已创建 ${created.type_key}` });
    },
    onError: (error: Error) => setFormError(`创建失败：${error.message}`),
  });

  const save = useMutation({
    mutationFn: (vars: { key: string; body: NodeTypeInput }) =>
      api.updateNodeType(vars.key, {
        name: vars.body.name,
        kind: vars.body.kind,
        executor_key: vars.body.executor_key,
        description: vars.body.description,
        inputs: vars.body.inputs,
        outputs: vars.body.outputs,
        config: vars.body.config,
        ui: vars.body.ui,
      }),
    onSuccess: (saved) => {
      refresh();
      setEditTarget(null);
      setFormError(null);
      setNotice({ tone: "ok", text: `已保存 ${saved.type_key} · v${saved.version}` });
    },
    onError: (error: Error) => setFormError(`保存失败：${error.message}`),
  });

  const toggle = useMutation({
    mutationFn: (vars: { key: string; enabled: boolean }) =>
      api.updateNodeType(vars.key, { enabled: vars.enabled }),
    onSuccess: (saved) => {
      refresh();
      setNotice({ tone: "ok", text: saved.enabled ? `已启用 ${saved.type_key}` : `已停用 ${saved.type_key}` });
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `操作失败：${error.message}` }),
  });

  const remove = useMutation({
    mutationFn: (key: string) => api.deleteNodeType(key),
    onSuccess: () => {
      refresh();
      setSelectedKey(null);
      setNotice({ tone: "ok", text: "已删除" });
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `删除失败：${error.message}` }),
  });

  const rows = useMemo(() => filterNodeTypeRegistry(types, keyword), [types, keyword]);

  /* 分组顺序由 node-type-groups 统一：旧类型在前，八族按语义排。 */
  const groups = useMemo(() => groupNodeTypes(rows), [rows]);

  const selected = rows.find((type) => type.type_key === selectedKey) ?? rows[0] ?? null;
  const builtinCount = types.filter((type) => type.source === "builtin").length;
  const customCount = types.length - builtinCount;

  return (
    <Shell>
      <PageHeader
        title="节点类型"
        sub="编排里的节点不再是写死的任务，而是对「类型」的引用。类型声明端口、配置字段与执行原语；内置类型随代码升级，自建类型由你维护。"
        right={
          <div className="mc-prov-tools">
            <SearchBox value={keyword} onChange={setKeyword} placeholder="搜索名称 / type_key / 原语" width={200} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => {
                typesQuery.refetch();
                paletteQuery.refetch();
              }}
            />
            <Btn
              primary
              onClick={() => {
                setFormError(null);
                setEditTarget("new");
              }}
            >
              <Icon name="plus" size={11} />
              新建类型
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll">
          {typesQuery.isLoading ? (
            <div className="mc-nt-list">
              {[0, 1, 2, 3, 4].map((index) => (
                <div className="mc-prov-skel-row" key={index}>
                  <span className="mc-skel" style={{ height: 9, width: "46%" }} />
                  <span className="mc-skel" style={{ height: 9, width: 60 }} />
                </div>
              ))}
            </div>
          ) : typesQuery.isError ? (
            <div className="mc-prov-error">
              <Icon name="alert" size={15} />
              <div>
                <b>节点类型读取失败</b>
                <span>{(typesQuery.error as Error).message || "请求失败"}</span>
                <div>
                  <Btn onClick={() => typesQuery.refetch()}>重试</Btn>
                </div>
              </div>
            </div>
          ) : rows.length === 0 ? (
            <div className="mc-prov-emptywrap">
              <Empty
                icon="filter"
                title={types.length === 0 ? "还没有可用的类型" : "没有匹配的类型"}
                hint={types.length === 0 ? "重启服务会从内置目录重新投影一遍。" : "试试类型名、type_key 或执行原语。"}
              />
              <div className="mc-prov-emptyacts">
                <Btn onClick={() => (types.length === 0 ? typesQuery.refetch() : setKeyword(""))}>
                  {types.length === 0 ? "刷新" : "清空筛选"}
                </Btn>
              </div>
            </div>
          ) : (
            <div className="mc-nt-list">
              {groups.map(([group, items]) => (
                <div className="mc-nt-group" key={group}>
                  <div className="mc-nt-group-head">
                    <span>{group}</span>
                    <span className="mc-nt-group-count">{items.length}</span>
                  </div>
                  {items.map((type) => {
                    const on = type.type_key === selected?.type_key;
                    return (
                      <div
                        key={type.type_key}
                        className={`mc-nt-row${on ? " is-on" : ""}${type.enabled ? "" : " is-off"}`}
                        role="option"
                        aria-selected={on}
                        title={nodeTypeLabel(type)}
                        tabIndex={0}
                        onClick={() => setSelectedKey(type.type_key)}
                        onDoubleClick={() => {
                          setFormError(null);
                          setEditTarget(type);
                        }}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            setSelectedKey(type.type_key);
                          }
                        }}
                      >
                        {/* 行首的「设计 UI 预览卡」：纯展示、不吃点击，行本身的选中/双击/键盘行为不变。 */}
                        <NodePreview typeKey={type.type_key} name={type.name} />
                        <div className="mc-nt-main">
                          <div className="mc-nt-name">
                            {type.name}
                            <span className="mc-nt-key">（{type.type_key}）</span>
                          </div>
                          <div className="mc-nt-desc">{type.description || "（没有说明）"}</div>
                        </div>
                        <div className="mc-nt-tags">
                          <span className="mc-nt-chip">{type.executor_key}</span>
                          <span className={`mc-nt-chip${type.source === "user" ? " is-custom" : ""}`}>
                            {SOURCE_LABEL[type.source] ?? type.source}
                          </span>
                          {type.edited ? <span className="mc-nt-chip is-custom">已自定义</span> : null}
                          {type.enabled ? null : <span className="mc-nt-chip is-off">停用</span>}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          )}
        </div>

        {selected === null ? null : (
          <aside className="mc-inspector">
            {/* 详情区顶部先给一张放大的预览：这是这个类型在画布上的真实长相。 */}
            <div className="mc-nt-insp-preview">
              <NodePreview
                typeKey={selected.type_key}
                name={selected.name}
              />
            </div>
            <div className="mc-prov-insp-head">
              <Dot tone={selected.enabled ? "ok" : "stop"} />
              <b>{selected.name}</b>
            </div>
            <div className="mc-prov-dsub">{selected.type_key}</div>

            <div className="mc-prov-actions">
              <div className="mc-prov-actions-row">
                <Btn
                  primary
                  onClick={() => {
                    setFormError(null);
                    setEditTarget(selected);
                  }}
                >
                  编辑类型
                </Btn>
                <Btn onClick={() => toggle.mutate({ key: selected.type_key, enabled: !selected.enabled })}>
                  {selected.enabled ? "停用" : "启用"}
                </Btn>
              </div>
              <div className="mc-prov-actions-row">
                <Btn
                  disabled={selected.source === "builtin"}
                  onClick={() => {
                    if (selected.source === "builtin") return;
                    if (window.confirm(`删除 ${selected.type_key}？`)) remove.mutate(selected.type_key);
                  }}
                >
                  删除
                </Btn>
              </div>
              {selected.source === "builtin" ? (
                <div className="mc-nt-hintline">内置类型随代码升级，只能停用</div>
              ) : null}
            </div>

            <Section label="定义" />
            <KV
              k="类别"
              v={shortKind(kinds.find((kind) => kind.key === selected.kind)?.label ?? selected.kind)}
            />
            <KV k="执行原语" v={<span className="mc-num">{selected.executor_key}</span>} />
            <KV k="分组" v={nodeTypeGroup(selected)} />
            <KV k="来源" v={SOURCE_LABEL[selected.source] ?? selected.source} />
            <KV k="版本" v={<span className="mc-num">v{selected.version}</span>} />
            <KV
              k="状态"
              v={selected.enabled ? <Chip tone="ok">启用</Chip> : <Chip>停用</Chip>}
            />

            <Section label="端口" />
            <div className="mc-nt-portlist">
              {(selected.inputs ?? []).map((port) => (
                <span className="mc-nt-port" key={`in-${port.key}`} title={port.label}>
                  in: {port.key}
                </span>
              ))}
              {(selected.outputs ?? []).map((port) => (
                <span className="mc-nt-port" key={`out-${port.key}`} title={port.label}>
                  out: {port.key}
                </span>
              ))}
              {(selected.inputs ?? []).length + (selected.outputs ?? []).length === 0 ? (
                <span className="mc-faint">没有端口</span>
              ) : null}
            </div>

            <Section label="配置字段" />
            {selected.config.length === 0 ? (
              <div className="mc-faint">不需要参数</div>
            ) : (
              selected.config.map((field) => (
                <KV
                  key={field.key}
                  k={field.label || field.key}
                  v={
                    <span className="mc-num">
                      {field.key} · {field.type ?? "text"}
                      {field.required ? " · 必填" : ""}
                    </span>
                  }
                />
              ))
            )}

            <Section label="说明" />
            <div className="mc-faint">{selected.description || "还没有写说明。"}</div>
          </aside>
        )}
      </div>

      <div className="mc-prov-foot">
        <span>
          共 <b>{types.length}</b> 个类型 · 内置 <b>{builtinCount}</b> 个 · 自建 <b>{customCount}</b> 个 · 双击行可编辑
        </span>
        <span className="mc-prov-foot-right">
          <label className="mc-nt-flagline">
            <input
              type="checkbox"
              checked={showDisabled}
              onChange={(event) => setShowDisabled(event.target.checked)}
            />
            显示停用的类型
          </label>
          {notice ? <span className={notice.tone === "bad" ? "is-bad" : "is-ok"}>{notice.text}</span> : null}
        </span>
      </div>

      {editTarget ? (
        <TypeSheet
          target={editTarget}
          kinds={kinds}
          executors={executors}
          busy={create.isPending || save.isPending}
          error={formError}
          onClose={() => {
            setEditTarget(null);
            setFormError(null);
          }}
          onSubmit={(body) => {
            if (editTarget === "new") create.mutate(body);
            else save.mutate({ key: editTarget.type_key, body });
          }}
        />
      ) : null}
    </Shell>
  );
}
