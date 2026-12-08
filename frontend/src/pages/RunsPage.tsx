import {
  useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Run } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import {
  Bar, Btn, Chip, Code, Divider, Dot, Empty, IconButton, KV, PageHeader, SearchBox,
  Section, Seg,
} from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import {
  RunConfigForm,
  configStateFrom as configStateFromDefaults,
  configStateToRunConfig,
  emptyConfigState,
} from "../ui/mac/run-config-form";
import {
  STATUS_LABEL, absTime, ideaTitle, phaseLabel, progress, relTime, statusTone, tokens,
} from "../ui/mac/run-format";
import { suitsDiscussion } from "../ui/mac/meeting-roles";
import "../ui/mac/runs.css";

type Filter = "all" | "active" | "human";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "active", label: "进行中" },
  { value: "human", label: "待人工" },
];

export default function RunsPage() {
  const navigate = useNavigate();
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sheet, setSheet] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);

  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: api.listRuns,
    refetchInterval: 4000,
    retry: 1,
  });

  const all = runs.data?.items ?? [];

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return all.filter((run) => {
      if (filter === "active" && run.status !== "running") return false;
      if (filter === "human" && run.status !== "waiting_human") return false;
      if (!needle) return true;
      return (
        run.id.toLowerCase().includes(needle) ||
        (run.idea ?? "").toLowerCase().includes(needle)
      );
    });
  }, [all, filter, query]);

  const selected = rows.find((run) => run.id === selectedId) ?? rows[0] ?? null;

  const tally = useMemo(
    () => ({
      run: all.filter((run) => run.status === "running").length,
      wait: all.filter((run) => run.status === "waiting_human").length,
      bad: all.filter((run) => run.status === "failed").length,
    }),
    [all],
  );

  const moving = runs.isFetching && !runs.isLoading;

  /* 编排产生的运行回到编排页看（同一张画布 + 运行叠加层）；
     模板直跑的运行没有编排来源，仍回到运行详情。 */
  function openRun(run: Run) {
    if (run.plan_id) navigate(`/plans/${run.plan_id}?run=${run.id}`);
    else navigate(`/runs/${run.id}`);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!rows.length) return;
      event.preventDefault();
      const index = Math.max(0, rows.findIndex((run) => run.id === selected?.id));
      const next = event.key === "ArrowDown"
        ? Math.min(rows.length - 1, index + 1)
        : Math.max(0, index - 1);
      setSelectedId(rows[next].id);
      return;
    }
    if (event.key === "Enter" && selected) {
      event.preventDefault();
      openRun(selected);
      return;
    }
    if (event.key.toLowerCase() === "n") {
      event.preventDefault();
      setSheet(true);
    }
  }

  return (
    <Shell>
      <PageHeader
        title="运行"
        sub="想法进入固定 SDLC 模板：讨论 → 方案 → 需求 → 设计 → 任务 → 并行开发 → 交付"
        right={
          <div className="mc-runs-tools">
            <Seg items={FILTERS} value={filter} onChange={setFilter} />
            <SearchBox value={query} onChange={setQuery} placeholder="搜索想法或 ID" width={188} />
            <IconButton
              icon="refresh"
              label={moving ? "正在刷新" : "刷新"}
              onClick={() => runs.refetch()}
              disabled={runs.isFetching}
            />
            <Btn primary onClick={() => setSheet(true)}>
              <Icon name="plus" size={13} />
              新建运行
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll" ref={listRef}>
          {runs.isLoading ? (
            <SkeletonRows />
          ) : runs.isError ? (
            <div className="mc-runs-error">
              <Icon name="alert" size={15} />
              <div>
                <b>拿不到运行列表</b>
                <span>
                  {(runs.error as Error).message || "请求失败"} —— 检查后端是否在
                  8099 上运行，然后重试。
                </span>
                <div>
                  <Btn onClick={() => runs.refetch()}>重试</Btn>
                </div>
              </div>
            </div>
          ) : all.length === 0 ? (
            <Empty
              icon="runs"
              title="还没有运行"
              hint="把一个想法交给 SDLC 模板，八个阶段会自动跑完，中途需要人决策时会停下来。"
              action={
                <Btn primary onClick={() => setSheet(true)}>
                  <Icon name="plus" size={13} />
                  新建运行
                </Btn>
              }
            />
          ) : rows.length === 0 ? (
            <Empty
              icon="filter"
              title="没有匹配的运行"
              hint="换个筛选条件，或者清空搜索词。"
              action={
                <Btn
                  onClick={() => {
                    setQuery("");
                    setFilter("all");
                  }}
                >
                  清空筛选
                </Btn>
              }
            />
          ) : (
            <>
              <div className="mc-runs-cols" aria-hidden="true">
                <span />
                <span>ID</span>
                <span>想法</span>
                <span>阶段</span>
                <span>进度</span>
                <span style={{ textAlign: "right" }}>创建</span>
              </div>
              <div
                className="mc-run-list"
                role="listbox"
                aria-label="运行列表"
                tabIndex={0}
                onKeyDown={onKeyDown}
              >
                {rows.map((run) => (
                  <RunRow
                    key={run.id}
                    run={run}
                    on={run.id === selected?.id}
                    onSelect={() => setSelectedId(run.id)}
                    onOpen={() => openRun(run)}
                  />
                ))}
              </div>
            </>
          )}
        </div>

        {selected ? <Inspector run={selected} onOpen={() => openRun(selected)} /> : null}
      </div>

      <div className="mc-runs-foot">
        <span className="mc-runs-foot-dots">
          {runs.isError ? (
            <span>未连接到后端</span>
          ) : (
            <>
              <span>{rows.length === all.length ? `${all.length} 个运行` : `${rows.length} / ${all.length} 个运行`}</span>
              {tally.run ? <span><Dot tone="run" />{tally.run} 进行中</span> : null}
              {tally.wait ? <span><Dot tone="wait" />{tally.wait} 待人工</span> : null}
              {tally.bad ? <span><Dot tone="bad" />{tally.bad} 失败</span> : null}
            </>
          )}
        </span>
        <span className="mc-runs-foot-right">
          <span className="mc-foot-keys">↑↓ 选择 · ↵ 打开 · N 新建</span>
          <span>{runs.isError ? "重试后再自动刷新" : moving ? "刷新中…" : "每 4 秒自动刷新"}</span>
        </span>
      </div>

      {sheet ? (
        <CreateSheet
          onClose={() => setSheet(false)}
          onCreated={(run) => navigate(`/runs/${run.id}`)}
        />
      ) : null}
    </Shell>
  );
}

function RunRow({
  run,
  on,
  onSelect,
  onOpen,
}: {
  run: Run;
  on: boolean;
  onSelect: () => void;
  onOpen: () => void;
}) {
  const p = progress(run);
  return (
    <div
      role="option"
      aria-selected={on}
      className={`mc-run-row${on ? " is-on" : ""}`}
      onClick={onSelect}
      onDoubleClick={onOpen}
    >
      <Dot tone={statusTone(run.status)} />
      <span className="mc-mono" title={run.id}>{shortId(run.id)}</span>
      <span className="mc-run-idea" title={run.idea}>{ideaTitle(run.idea) || "（空想法）"}</span>
      <span className="mc-run-phase">{phaseLabel(run.current_phase)}</span>
      <span className="mc-run-progress">
        <Bar pct={p.pct} tone={statusTone(run.status)} />
        <span className="mc-run-count" title={p.known ? `${p.done} / ${p.total} 节点` : "节点数未知"}>
          {p.known ? `${p.done}/${p.total}` : "—"}
        </span>
      </span>
      <span className="mc-run-when" title={absTime(run.created_at)}>{relTime(run.created_at)}</span>
    </div>
  );
}

function Inspector({ run, onOpen }: { run: Run; onOpen: () => void }) {
  const p = progress(run);
  const tone = statusTone(run.status);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const id = window.setTimeout(() => setCopied(false), 1400);
    return () => window.clearTimeout(id);
  }, [copied]);

  async function copyId() {
    try {
      await navigator.clipboard.writeText(run.id);
      setCopied(true);
    } catch {
      /* clipboard may be blocked; the ID is visible anyway */
    }
  }

  return (
    <aside className="mc-inspector" aria-label="选中运行">
      <div className="mc-insp-head">
        <Dot tone={tone} />
        {STATUS_LABEL[run.status] ?? run.status}
        {run.status === "waiting_human" ? <Chip tone="warn">需要你</Chip> : null}
      </div>

      <Section label="概览" />
      <KV k="ID" v={<span className="mc-mono">{run.id}</span>} />
      <KV k="阶段" v={phaseLabel(run.current_phase)} />
      <KV
        k="进度"
        v={p.known ? `${p.done} / ${p.total} · ${p.pct}%` : "—"}
      />
      <KV
        k="预算"
        v={run.budget_tokens > 0
          ? <span className="mc-num">{tokens(run.budget_tokens)} tokens</span>
          : <span className="mc-muted">已用尽</span>}
      />
      <KV k="创建" v={<span title={absTime(run.created_at)}>{relTime(run.created_at)}</span>} />
      <KV k="完成" v={run.finished_at ? relTime(run.finished_at) : "—"} />

      <Section label="想法" />
      <div className="mc-idea-body" title={run.idea}>{ideaTitle(run.idea) || "（空想法）"}</div>

      {run.error ? (
        <>
          <Section label="错误" />
          <Code>{run.error}</Code>
        </>
      ) : null}

      <Divider />
      <div className="mc-insp-actions">
        <Btn primary onClick={onOpen}>
          <Icon name="open" size={13} />
          打开运行
        </Btn>
        <IconButton
          icon={copied ? "check" : "copy"}
          label={copied ? "已复制" : "复制 ID"}
          onClick={copyId}
        />
      </div>
    </aside>
  );
}

function SkeletonRows() {
  return (
    <div aria-busy="true" aria-label="正在加载">
      {[0, 1, 2, 3].map((index) => (
        <div className="mc-run-skel" key={index}>
          <span className="mc-skel" style={{ width: 7, height: 7, borderRadius: "50%" }} />
          <span className="mc-skel" style={{ width: 82, height: 9 }} />
          <span className="mc-skel" style={{ flex: 1, height: 9 }} />
          <span className="mc-skel" style={{ width: 54, height: 9 }} />
        </div>
      ))}
    </div>
  );
}

function CreateSheet({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (run: Run) => void;
}) {
  const client = useQueryClient();
  const [idea, setIdea] = useState("");
  const [budget, setBudget] = useState("200000");
  const [materials, setMaterials] = useState<Array<{ name: string; content: string }>>([]);
  const definition = useQuery({ queryKey: ["template", "sdlc_v1"], queryFn: () => api.templateDefinition("sdlc_v1") });
  const templates = useQuery({ queryKey: ["templates"], queryFn: api.templates });
  const [config, setConfig] = useState(() => emptyConfigState());

  // 模板到手后把默认值灌进来一次：用户已经改过的项不覆盖。
  const seeded = useRef(false);
  useEffect(() => {
    if (seeded.current || !definition.data) return;
    setConfig(configStateFromDefaults(definition.data, undefined));
    seeded.current = true;
  }, [definition.data]);
  const field = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    field.current?.focus();
  }, []);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const create = useMutation({
    mutationFn: () => api.createRun(
      idea.trim(),
      "sdlc_v1",
      budgetNumber(budget),
      configStateToRunConfig(config, definition.data),
      materials
        .map((item) => ({ name: item.name.trim(), content: item.content.trim() }))
        .filter((item) => item.content)
        .map((item) => (item.name ? item : { content: item.content })),
    ),
    onSuccess: (snapshot) => {
      client.invalidateQueries({ queryKey: ["runs"] });
      onCreated(snapshot.run);
    },
  });

  const trimmed = idea.trim();
  const budgetNum = budgetNumber(budget);
  const budgetBad = budget.trim() !== "" && (budgetNum === undefined || budgetNum <= 0);
  const valid = trimmed.length >= 10 && !budgetBad;

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <form
        className="mc-sheet is-wide"
        onSubmit={(event) => {
          event.preventDefault();
          if (valid && !create.isPending) create.mutate();
        }}
      >
        <div className="mc-sheet-head">
          <div>
            <h2 className="mc-sheet-title">新建运行</h2>
            <div className="mc-sub">固定流程模板</div>
          </div>
          <button type="button" className="mc-iconbtn" onClick={onClose} aria-label="关闭">
            <Icon name="close" size={14} />
          </button>
        </div>

        <label className="mc-label" htmlFor="mc-idea">想法</label>
        <textarea
          id="mc-idea"
          ref={field}
          className={`mc-field${trimmed.length > 0 && trimmed.length < 10 ? " is-invalid" : ""}`}
          rows={5}
          value={idea}
          placeholder="例如：把周报自动汇总成一份带图表的 Markdown，发给项目群。"
          onChange={(event) => setIdea(event.target.value)}
        />
        <div className={`mc-hint${trimmed.length > 0 && trimmed.length < 10 ? " is-bad" : ""}`}>
          {trimmed.length === 0
            ? "至少 10 个字：说清目标、对象和产出。"
            : trimmed.length < 10
              ? `还差 ${10 - trimmed.length} 个字。`
              : `${trimmed.length} 字`}
        </div>

        <label className="mc-label" htmlFor="mc-budget" style={{ marginTop: 12 }}>
          预算（tokens，可留空）
        </label>
        <input
          id="mc-budget"
          className={`mc-field${budgetBad ? " is-invalid" : ""}`}
          inputMode="numeric"
          value={budget}
          onChange={(event) => setBudget(event.target.value.replace(/[^\d]/g, ""))}
          placeholder="200000"
        />
        {budgetBad ? <div className="mc-hint is-bad">填一个正整数，或留空用默认预算。</div> : null}

        <div className="mc-cfg-wrap">
          <RunConfigForm
            definition={definition.data}
            state={config}
            onChange={setConfig}
            rosterOptions={(templates.data?.items ?? [])
              .filter(suitsDiscussion)
              .map((template) => ({
                value: template.role_key,
                label: `${template.name}（${template.role_key}）`,
              }))}
          />

          <div className="mc-cfg-label">背景材料</div>
          {materials.map((item, index) => (
            <div key={index} className="mc-mat">
              <div className="mc-mat-head">
                <input
                  className="mc-field"
                  value={item.name}
                  placeholder="材料名（可留空）"
                  onChange={(event) => {
                    const next = [...materials];
                    next[index] = { ...next[index], name: event.target.value };
                    setMaterials(next);
                  }}
                />
                <Btn onClick={() => setMaterials(materials.filter((_, hit) => hit !== index))}>移除</Btn>
              </div>
              <textarea
                className="mc-field"
                rows={3}
                value={item.content}
                placeholder="粘一段需求原文、接口文档或报错日志，组会会把它当背景材料。"
                onChange={(event) => {
                  const next = [...materials];
                  next[index] = { ...next[index], content: event.target.value };
                  setMaterials(next);
                }}
              />
              <div className="mc-hint">{item.content.length} 字</div>
            </div>
          ))}
          <Btn onClick={() => setMaterials([...materials, { name: "", content: "" }])}>+ 加一份材料</Btn>
        </div>

        {create.isError ? (
          <div className="mc-sheet-err">
            <Icon name="alert" size={14} />
            <span>{(create.error as Error).message || "创建失败"}</span>
          </div>
        ) : null}

        <div className="mc-sheet-foot">
          <Btn onClick={onClose}>取消</Btn>
          <Btn primary type="submit" disabled={!valid || create.isPending}>
            {create.isPending ? "创建中…" : "创建并进入"}
          </Btn>
        </div>
      </form>
    </div>
  );
}

function budgetNumber(value: string): number | undefined {
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined;
}

/** 后端 ID 带 run_/r 前缀时压掉它，全窄屏也放得下。 */
function shortId(id: string): string {
  const bare = id.replace(/^(run_|r)/, "");
  return bare.length > 10 ? bare.slice(0, 10) : bare;
}
