import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { MeetingListItem, MeetingStatus, MetricBlock } from "../api/types";
import { Icon } from "../ui/mac/icons";
import { Shell } from "../ui/mac/Shell";
import { Btn, Dot, Empty, IconButton, KV, PageHeader, SearchBox, Section, Seg } from "../ui/mac/kit";
import { relTime, type Tone } from "../ui/mac/run-format";
import "../ui/mac/meetings.css";

const STATUS_LABEL: Record<MeetingStatus, string> = {
  draft: "草稿",
  running: "进行中",
  paused: "已暂停",
  finished: "已结束",
  failed: "失败",
};

const STAGE_LABEL: Record<string, string> = {
  opening: "开场",
  explore: "发散",
  debate: "争论",
  converge: "收敛",
  closed: "收口",
};

const PRESET_LABEL: Record<string, string> = {
  small: "三人小组",
  standard: "标准组",
  large: "大会",
};

const MODE_LABEL: Record<string, string> = {
  converge: "收敛模式",
  explore: "发散模式",
  review: "评审模式",
};

// 列表页拿不到参与者表，用角色键兜底成中文
const ROLE_NAME: Record<string, string> = {
  discuss_pro: "主张",
  discuss_con: "质疑",
  discuss_mod: "主持",
  pm: "产品经理",
  arch: "方案架构师",
  req: "需求分析师",
  design: "系统设计师",
  planner: "任务分解器",
  review: "评审员",
  dev: "开发",
  qa: "测试",
};

type Filter = "all" | "live" | "paused" | "done";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "live", label: "进行中" },
  { value: "paused", label: "已暂停" },
  { value: "done", label: "已结束" },
];

const STATUS_ORDER: MeetingStatus[] = ["running", "paused", "draft", "finished", "failed"];

function tone(status: MeetingStatus): Tone {
  if (status === "running") return "run";
  if (status === "paused") return "wait";
  if (status === "finished") return "ok";
  if (status === "failed") return "bad";
  return "idle";
}

function iso(ts: string | null | undefined): string {
  if (!ts) return "";
  if (/[zZ]$/.test(ts) || /[+-]\d{2}:\d{2}$/.test(ts)) return ts;
  return `${ts}Z`;
}

function ms(ts: string | null | undefined): number {
  const value = new Date(iso(ts)).getTime();
  return Number.isNaN(value) ? 0 : value;
}

function stamp(ts: string | null | undefined): string {
  if (!ts) return "—";
  const when = new Date(iso(ts));
  if (Number.isNaN(when.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(when.getMonth() + 1)}-${pad(when.getDate())} ${pad(when.getHours())}:${pad(when.getMinutes())}`;
}

function titleOf(meeting: MeetingListItem): string {
  const title = meeting.title?.trim();
  if (title) return title;
  const line = meeting.idea.split("\n").map((part) => part.trim()).find(Boolean) ?? "";
  return line || "未命名组会";
}

function num(block: MetricBlock | undefined): number | null {
  if (!block) return null;
  const value = block.value;
  return typeof value === "number" ? value : null;
}

function ratio(block: MetricBlock | undefined): number | null {
  if (!block) return null;
  const value = block.ratio;
  return typeof value === "number" ? value : null;
}

function pct(block: MetricBlock | undefined): string {
  const value = num(block);
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function ratioPct(block: MetricBlock | undefined): string {
  const value = ratio(block);
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function matches(meeting: MeetingListItem, term: string): boolean {
  const needle = term.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [
    meeting.title,
    meeting.idea,
    meeting.id,
    meeting.preset,
    meeting.mode,
    STATUS_LABEL[meeting.status],
    STAGE_LABEL[meeting.stage] ?? meeting.stage,
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(needle);
}

function inFilter(meeting: MeetingListItem, filter: Filter): boolean {
  if (filter === "all") return true;
  if (filter === "live") return meeting.status === "running";
  if (filter === "paused") return meeting.status === "paused";
  return meeting.status === "finished" || meeting.status === "failed";
}

function errorText(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "string" && error) return error;
  return "未知错误";
}

export default function MeetingsPage() {
  const navigate = useNavigate();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [term, setTerm] = useState("");
  const [creating, setCreating] = useState(false);
  const [ideaSheet, setIdeaSheet] = useState(false);
  const listRef = useRef<HTMLDivElement | null>(null);

  const query = useQuery({
    queryKey: ["meetings"],
    queryFn: () => api.meetings(50),
    refetchInterval: 5000,
  });

  const items = useMemo(() => query.data?.items ?? [], [query.data]);

  const sorted = useMemo(
    () => [...items].sort((left, right) => ms(right.updated_at) - ms(left.updated_at)),
    [items],
  );

  const filtered = useMemo(
    () => sorted.filter((meeting) => inFilter(meeting, filter) && matches(meeting, term)),
    [sorted, filter, term],
  );

  const selected = useMemo(
    () => filtered.find((meeting) => meeting.id === selectedId) ?? null,
    [filtered, selectedId],
  );

  useEffect(() => {
    if (filtered.length === 0) {
      setSelectedId(null);
      return;
    }
    if (!selectedId || !filtered.some((meeting) => meeting.id === selectedId)) {
      setSelectedId(filtered[0].id);
    }
  }, [filtered, selectedId]);

  const counts = useMemo(() => {
    const table = new Map<MeetingStatus, number>();
    filtered.forEach((meeting) => {
      table.set(meeting.status, (table.get(meeting.status) ?? 0) + 1);
    });
    return table;
  }, [filtered]);

  const open = (id: string) => {
    navigate(`/meetings/${id}`);
  };

  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length === 0) return;
      const at = filtered.findIndex((meeting) => meeting.id === selectedId);
      if (at < 0) {
        setSelectedId(filtered[0].id);
        return;
      }
      const next =
        event.key === "ArrowDown"
          ? Math.min(filtered.length - 1, at + 1)
          : Math.max(0, at - 1);
      setSelectedId(filtered[next].id);
      return;
    }
    if (event.key === "Enter") {
      if (!selected) return;
      event.preventDefault();
      open(selected.id);
      return;
    }
    if (event.key === "r" || event.key === "R") {
      event.preventDefault();
      void query.refetch();
    }
  };

  return (
    <Shell>
      <PageHeader
        title="组会"
        sub="多角色就一个议题开会：可实时插话、裁决决策、把结论交接成一次运行。"
        right={
          <div className="mc-meet-tools">
            <Seg items={FILTERS} value={filter} onChange={(value) => setFilter(value)} />
            <SearchBox value={term} onChange={setTerm} placeholder="搜索议题、状态、预设" width={200} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => {
                void query.refetch();
              }}
              disabled={query.isFetching}
            />
            <Btn primary onClick={() => setCreating(true)}>
              <Icon name="plus" size={13} />
              新建组会
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll">
          {query.isLoading ? (
            <div aria-busy="true">
              {Array.from({ length: 8 }).map((_, index) => (
                <div className="mc-meet-skel" key={index}>
                  <span />
                  <span
                    className="mc-skel"
                    style={{ height: 11, width: `${92 - index * 7}%`, borderRadius: 2 }}
                  />
                  <span />
                  <span />
                  <span />
                  <span />
                </div>
              ))}
            </div>
          ) : query.isError ? (
            <div className="mc-meet-error">
              <Icon name="alert" size={15} />
              <div>
                <b>组会列表读取失败</b>
                <span>{errorText(query.error)}</span>
                <div>
                  <Btn
                    onClick={() => {
                      void query.refetch();
                    }}
                  >
                    重试
                  </Btn>
                </div>
              </div>
            </div>
          ) : items.length === 0 ? (
            <div className="mc-meet-empty">
              <Empty
                icon="meetings"
                title="还没有组会"
                hint="给一个议题、选几位角色，就能开一场多角色讨论。"
                action={
                  <Btn primary onClick={() => setCreating(true)}>
                    新建组会
                  </Btn>
                }
              />
            </div>
          ) : filtered.length === 0 ? (
            <div className="mc-meet-empty">
              <Empty
                icon="filter"
                title="没有匹配的组会"
                hint={
                  term.trim()
                    ? `关键词「${term.trim()}」在 ${items.length} 场组会里没有命中。`
                    : "当前筛选条件下没有组会。"
                }
                action={
                  <Btn
                    onClick={() => {
                      setTerm("");
                      setFilter("all");
                    }}
                  >
                    清空筛选
                  </Btn>
                }
              />
            </div>
          ) : (
            <>
              <div className="mc-meet-cols" aria-hidden="true">
                <span />
                <span>议题</span>
                <span>状态</span>
                <span>在会</span>
                <span>轮次</span>
                <span>更新</span>
              </div>
              <div
                className="mc-meet-list"
                role="listbox"
                aria-label="组会列表"
                tabIndex={0}
                ref={listRef}
                onKeyDown={onKeyDown}
              >
                {filtered.map((meeting) => (
                  <button
                    type="button"
                    key={meeting.id}
                    id={`mc-meet-row-${meeting.id}`}
                    className={`mc-meet-row${meeting.id === selectedId ? " is-on" : ""}`}
                    role="option"
                    aria-selected={meeting.id === selectedId}
                    onClick={() => setSelectedId(meeting.id)}
                    onDoubleClick={() => open(meeting.id)}
                  >
                    <Dot tone={tone(meeting.status)} />
                    <span className="mc-meet-title">{titleOf(meeting)}</span>
                    <span className="mc-meet-st">{STATUS_LABEL[meeting.status]}</span>
                    <span className="mc-meet-num">{meeting.participants}</span>
                    <span className="mc-meet-num">
                      {meeting.turns_used}/{meeting.max_turns}
                    </span>
                    <span className="mc-meet-when">{stamp(meeting.updated_at)}</span>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>

        <aside className="mc-inspector">
          {selected ? (
            <>
              <div className="mc-insp-head">
                <Dot tone={tone(selected.status)} />
                <span>{titleOf(selected)}</span>
              </div>
              <div className="mc-mono" style={{ marginTop: 4, color: "var(--mc-label-3)" }}>
                {selected.id} · {PRESET_LABEL[selected.preset] ?? (selected.preset || "自定义")} · {MODE_LABEL[selected.mode] ?? selected.mode}
              </div>

              <div className="mc-meet-insp-actions">
                <Btn primary onClick={() => open(selected.id)}>
                  进入会中
                </Btn>
                <Btn onClick={() => setIdeaSheet(true)}>看议题</Btn>
              </div>

              <Section label="概览" />
              <KV k="状态" v={STATUS_LABEL[selected.status]} />
              <KV k="阶段" v={STAGE_LABEL[selected.stage] ?? selected.stage} />
              <KV k="参与者" v={`${selected.participants} 人`} />
              <KV k="轮次" v={`${selected.turns_used} / ${selected.max_turns}`} />
              <KV k="消息" v={`${selected.messages} 条`} />
              <KV k="当前发言" v={ROLE_NAME[selected.pending_speaker || selected.last_speaker || ""] ?? (selected.pending_speaker || selected.last_speaker || "—")} />
              <KV k="创建" v={stamp(selected.created_at)} />
              <KV k="更新" v={relTime(iso(selected.updated_at))} />
              {selected.run_id ? <KV k="交接运行" v={<span className="mc-mono">{selected.run_id}</span>} /> : null}

              <Section label="指标" />
              <KV k="收敛" v={pct(selected.metrics.convergence)} />
              <KV k="覆盖" v={pct(selected.metrics.coverage)} />
              <KV k="已定" v={ratioPct(selected.metrics.settled)} />
              <KV k="压力" v={num(selected.metrics.pressure) ?? "—"} />
              <KV k="波动" v={pct(selected.metrics.volatility)} />
              <KV k="决策 / 问题" v={`${num(selected.metrics.decisions) ?? 0} / ${num(selected.metrics.questions) ?? 0}`} />

              {selected.error ? (
                <div className="mc-meet-notice is-bad" style={{ margin: "10px 0 0" }}>
                  {selected.error}
                </div>
              ) : null}
            </>
          ) : (
            <div className="mc-muted" style={{ padding: "4px 0" }}>
              选中一场组会看概览。
            </div>
          )}
        </aside>
      </div>

      <div className="mc-meet-foot">
        <div className="mc-meet-foot-dots">
          <span>
            {filtered.length} / {items.length} 场
          </span>
          {STATUS_ORDER.filter((status) => (counts.get(status) ?? 0) > 0).map((status) => (
            <span key={status}>
              <Dot tone={tone(status)} />
              {STATUS_LABEL[status]} {counts.get(status)}
            </span>
          ))}
        </div>
        <div className="mc-meet-foot-right">
          <span className="mc-meet-keys">↑↓ 选择 · ↵ 进入 · R 刷新</span>
          <span>每 5 秒自动刷新</span>
        </div>
      </div>

      {creating ? <CreateSheet onClose={() => setCreating(false)} onCreated={(id) => open(id)} /> : null}

      {ideaSheet && selected ? (
        <Sheet
          title={titleOf(selected)}
          sub={`${selected.id} · 议题`}
          onClose={() => setIdeaSheet(false)}
          footer={
            <>
              <Btn onClick={() => setIdeaSheet(false)}>关闭</Btn>
              <Btn primary onClick={() => open(selected.id)}>
                进入会中
              </Btn>
            </>
          }
        >
          <div className="mc-meet-msg-body">
            <pre className="mc-meet-msg-text">{selected.idea || "（无议题正文）"}</pre>
          </div>
        </Sheet>
      ) : null}
    </Shell>
  );
}

/* ── 新建组会 ─────────────────────────────────────────────── */

function CreateSheet({ onClose, onCreated }: { onClose: () => void; onCreated: (id: string) => void }) {
  const queryClient = useQueryClient();
  const [idea, setIdea] = useState("");
  const [title, setTitle] = useState("");
  const [presetKey, setPresetKey] = useState("");
  const [roles, setRoles] = useState<string[]>([]);
  const [modelId, setModelId] = useState("");
  const [maxTurns, setMaxTurns] = useState(12);
  const [budget, setBudget] = useState(400000);
  const [hostEvery, setHostEvery] = useState(3);
  const applied = useRef<string | null>(null);

  const presetsQuery = useQuery({ queryKey: ["meeting-presets"], queryFn: () => api.meetingPresets() });
  const templatesQuery = useQuery({ queryKey: ["templates"], queryFn: () => api.templates() });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: () => api.models() });

  const presets = useMemo(() => presetsQuery.data?.items ?? [], [presetsQuery.data]);
  const templates = useMemo(() => templatesQuery.data?.items ?? [], [templatesQuery.data]);
  const models = useMemo(
    () => (modelsQuery.data?.items ?? []).filter((entry) => entry.enabled),
    [modelsQuery.data],
  );
  const templateName = useMemo(() => {
    const table = new Map<string, string>();
    templates.forEach((template) => table.set(template.role_key, template.name));
    return table;
  }, [templates]);

  useEffect(() => {
    if (presets.length === 0) return;
    const active = presets.find((preset) => preset.key === presetKey) ?? presets[0];
    if (applied.current === active.key) return;
    applied.current = active.key;
    setPresetKey(active.key);
    setRoles(active.roles.slice(0, 6));
    setMaxTurns(active.max_turns);
    setBudget(active.budget_tokens);
    setHostEvery(active.host_every);
  }, [presets, presetKey]);

  const preset = presets.find((entry) => entry.key === presetKey);

  const toggleRole = (roleKey: string) => {
    setRoles((current) => {
      if (current.includes(roleKey)) return current.filter((entry) => entry !== roleKey);
      if (current.length >= 8) return current;
      return [...current, roleKey];
    });
  };

  const create = useMutation({
    mutationFn: () =>
      api.createMeeting({
        idea: idea.trim(),
        title: title.trim() || undefined,
        preset: presetKey || undefined,
        mode: preset?.mode ?? "hybrid",
        max_turns: maxTurns,
        budget_tokens: budget,
        host_every: hostEvery,
        participants: roles.map((roleKey) => ({
          role_key: roleKey,
          display_name: templateName.get(roleKey) ?? roleKey,
          model_id: modelId ? Number(modelId) : undefined,
          is_host: roleKey.endsWith("_mod"),
        })),
      }),
    onSuccess: (detail) => {
      void queryClient.invalidateQueries({ queryKey: ["meetings"] });
      onClose();
      onCreated(detail.meeting.id);
    },
  });

  const canSubmit = idea.trim().length >= 2 && roles.length >= 2 && !create.isPending;

  return (
    <Sheet
      title="新建组会"
      sub="选预设、勾角色，创建后直接进入会中页。"
      onClose={onClose}
      footer={
        <>
          <Btn onClick={onClose}>取消</Btn>
          <Btn primary type="submit" disabled={!canSubmit} onClick={() => create.mutate()}>
            {create.isPending ? "创建中…" : "创建并进入"}
          </Btn>
        </>
      }
    >
      <div className="mc-meet-form">
        <label className="mc-label" htmlFor="mc-meet-idea">
          议题
        </label>
        <textarea
          id="mc-meet-idea"
          className={`mc-field${idea.trim().length === 0 ? " is-invalid" : ""}`}
          value={idea}
          onChange={(event) => setIdea(event.target.value)}
          placeholder="要讨论什么、希望产出什么结论"
          rows={4}
        />

        <label className="mc-label" htmlFor="mc-meet-title">
          标题（可选）
        </label>
        <input
          id="mc-meet-title"
          className="mc-field"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder="默认取议题首行"
        />

        <div className="mc-meet-form-row">
          <div>
            <label className="mc-label" htmlFor="mc-meet-preset">
              预设
            </label>
            <select
              id="mc-meet-preset"
              className="mc-meet-select"
              value={presetKey}
              onChange={(event) => setPresetKey(event.target.value)}
            >
              {presetKey === "" ? <option value="">载入中…</option> : null}
              {presets.map((entry) => (
                <option key={entry.key} value={entry.key}>
                  {entry.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mc-label" htmlFor="mc-meet-model">
              模型
            </label>
            <select
              id="mc-meet-model"
              className="mc-meet-select"
              value={modelId}
              onChange={(event) => setModelId(event.target.value)}
            >
              <option value="">默认</option>
              {models.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.display_name || entry.model_name}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <div className="mc-label">
            参与角色 · {roles.length} / 8
            {roles.length < 2 ? <span className="mc-hint is-bad"> 至少 2 位</span> : null}
          </div>
          <div className="mc-meet-roles">
            {(preset?.roles ?? []).map((roleKey) => (
              <label className="mc-meet-check" key={roleKey}>
                <input
                  type="checkbox"
                  checked={roles.includes(roleKey)}
                  onChange={() => toggleRole(roleKey)}
                />
                <span>{templateName.get(roleKey) ?? roleKey}</span>
              </label>
            ))}
          </div>
        </div>

        <div className="mc-meet-form-row">
          <div>
            <label className="mc-label" htmlFor="mc-meet-turns">
              轮次上限
            </label>
            <input
              id="mc-meet-turns"
              className="mc-field"
              type="number"
              min={4}
              max={60}
              value={maxTurns}
              onChange={(event) => setMaxTurns(Number(event.target.value) || 12)}
            />
          </div>
          <div>
            <label className="mc-label" htmlFor="mc-meet-host">
              主持间隔
            </label>
            <input
              id="mc-meet-host"
              className="mc-field"
              type="number"
              min={0}
              max={12}
              value={hostEvery}
              onChange={(event) => setHostEvery(Number(event.target.value) || 0)}
            />
          </div>
        </div>

        <div>
          <label className="mc-label" htmlFor="mc-meet-budget">
            预算 tokens
          </label>
          <input
            id="mc-meet-budget"
            className="mc-field"
            type="number"
            min={20000}
            max={5000000}
            step={20000}
            value={budget}
            onChange={(event) => setBudget(Number(event.target.value) || 400000)}
          />
        </div>

        {models.length === 0 ? (
          <div className="mc-hint">供应商里还没有启用模型，将使用后端默认模型。</div>
        ) : null}

        {create.isError ? <div className="mc-sheet-err">{errorText(create.error)}</div> : null}
      </div>
    </Sheet>
  );
}

/* ── 弹层 ─────────────────────────────────────────────────── */

function Sheet({
  title,
  sub,
  onClose,
  children,
  footer,
}: {
  title: string;
  sub?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="mc-scrim" onMouseDown={onClose}>
      <div
        className="mc-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{title}</div>
            {sub ? <div className="mc-meet-sheet-sub">{sub}</div> : null}
          </div>
          <button type="button" className="mc-iconbtn" onClick={onClose} aria-label="关闭">
            <Icon name="close" />
          </button>
        </div>
        <div className="mc-meet-sheet-body">{children}</div>
        {footer ? <div className="mc-sheet-foot">{footer}</div> : null}
      </div>
    </div>
  );
}
