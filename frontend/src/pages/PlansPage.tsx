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
import type { PlanListItem, PlanSourceType, PlanStatus } from "../api/types";
import { Icon } from "../ui/mac/icons";
import { Shell } from "../ui/mac/Shell";
import { Btn, Chip, Dot, Empty, IconButton, KV, PageHeader, SearchBox, Section, Seg } from "../ui/mac/kit";
import { absTime, relTime, type Tone } from "../ui/mac/run-format";
import { ConfirmSheet } from "../ui/mac/confirm";
import "../ui/mac/plans.css";

import { CreatePlanSheet } from "./plans/create-plan-sheet";
import { errorText } from "./plans/format";

const STATUS_LABEL: Record<PlanStatus, string> = {
  draft: "草稿",
  generating: "生成中",
  generated: "已生成",
  validating: "校验中",
  valid: "已校验",
  invalid: "校验未过",
  editing: "编辑中",
  committed: "已提交",
  archived: "已归档",
  failed: "失败",
};

/** 状态条上的排序：把「还要动手的」排前面，归档垫底。 */
const STATUS_ORDER: PlanStatus[] = [
  "editing",
  "validating",
  "generating",
  "invalid",
  "valid",
  "generated",
  "draft",
  "committed",
  "archived",
  "failed",
];

const SOURCE_LABEL: Record<PlanSourceType, string> = {
  artifact: "需求工件",
  upload: "上传",
  text: "粘贴",
};

/** 这两态下后端会拒删（plan_busy），按钮直接灰掉比让用户点了再报错好。 */
const BUSY: PlanStatus[] = ["generating", "validating"];

const ROLE_NAME: Record<string, string> = {
  dev: "开发",
  test: "测试",
  design: "设计",
  pm: "产品",
  review: "评审",
  ops: "运维",
};

type Filter = "all" | "live" | "ready" | "archived";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "live", label: "进行中" },
  { value: "ready", label: "待提交" },
  { value: "archived", label: "已归档" },
];

function planTone(status: PlanStatus): Tone {
  if (BUSY.includes(status) || status === "editing") return "run";
  if (status === "valid" || status === "committed") return "ok";
  if (status === "invalid" || status === "failed") return "bad";
  if (status === "archived") return "stop";
  return "idle";
}

function inFilter(plan: PlanListItem, filter: Filter): boolean {
  if (filter === "all") return true;
  if (filter === "live") return BUSY.includes(plan.status) || plan.status === "editing";
  if (filter === "ready") return plan.status === "valid" || plan.status === "generated" || plan.status === "draft";
  return plan.status === "archived";
}

function matches(plan: PlanListItem, term: string): boolean {
  if (!term) return true;
  const needle = term.trim().toLowerCase();
  return (
    plan.id.toLowerCase().includes(needle) ||
    plan.product_name.toLowerCase().includes(needle) ||
    STATUS_LABEL[plan.status].includes(needle) ||
    SOURCE_LABEL[plan.source_type].includes(needle)
  );
}

function stamp(ts: string | null | undefined): string {
  if (!ts) return "—";
  return relTime(ts);
}
function num(value: number | undefined): string {
  return typeof value === "number" ? String(value) : "—";
}

export default function PlansPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<Filter>("all");
  const [term, setTerm] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  const query = useQuery({
    queryKey: ["plans"],
    queryFn: () => api.plans(),
    refetchInterval: 5000,
  });

  const items = useMemo(() => query.data?.items ?? [], [query.data]);

  /* 行尾「团队」列：一次取全部小结，避免每个计划各发一次请求 */
  const teamsQuery = useQuery({
    queryKey: ["team-summaries", items.map((plan) => plan.id).join(",")],
    queryFn: () => api.teamSummaries(items.map((plan) => plan.id)),
    enabled: items.length > 0,
    staleTime: 15_000,
  });

  const teamsByPlan = useMemo(() => {
    const map = new Map<string, { judge_nodes: number; score: number; ok: boolean; assignment_count: number }>();
    for (const row of teamsQuery.data?.items ?? []) {
      if (row.plan_id) map.set(row.plan_id, row);
    }
    return map;
  }, [teamsQuery.data]);

  function teamOf(planId: string): string {
    const row = teamsByPlan.get(planId);
    if (!row) return "未配置";
    return `判定 ${row.judge_nodes} · 异构 ${row.score}`;
  }

  function teamHint(planId: string): string {
    const row = teamsByPlan.get(planId);
    if (!row) return "打开编排工作台后点「团队配置」即可分配模型";
    return `${row.assignment_count} 个节点已分配，异构评分 ${row.score}${row.ok ? "" : "（有错误项）"}`;
  }

  const filtered = useMemo(() => {
    const rows = items.filter((plan) => inFilter(plan, filter) && matches(plan, term));
    return rows.sort((a, b) => {
      const left = a.updated_at ? Date.parse(a.updated_at) : 0;
      const right = b.updated_at ? Date.parse(b.updated_at) : 0;
      return right - left;
    });
  }, [items, filter, term]);

  const selected = useMemo(
    () => items.find((plan) => plan.id === selectedId) ?? null,
    [items, selectedId],
  );

  /* 选中项被筛掉了就跟着筛掉，否则右侧会显示一行看不见的详情 */
  useEffect(() => {
    if (!selectedId) return;
    if (filtered.some((plan) => plan.id === selectedId)) return;
    setSelectedId(filtered[0]?.id ?? null);
  }, [filtered, selectedId]);

  useEffect(() => {
    if (!selectedId && filtered.length > 0) setSelectedId(filtered[0].id);
  }, [filtered, selectedId]);

  const snapshots = useQuery({
    queryKey: ["plan-snapshots", selectedId],
    queryFn: () => api.planSnapshots(selectedId as string),
    enabled: Boolean(selectedId),
    staleTime: 10_000,
  });

  const remove = useMutation({
    mutationFn: (planId: string) => api.deletePlan(planId),
    onSuccess: (data) => {
      queryClient.removeQueries({ queryKey: ["plan-snapshots", data.id] });
      queryClient.removeQueries({ queryKey: ["plan", data.id] });
      queryClient.removeQueries({ queryKey: ["plan-nodes", data.id] });
      setConfirming(false);
      setDeleteError(null);
      setSelectedId((current) => (current === data.id ? null : current));
      void queryClient.invalidateQueries({ queryKey: ["plans"] });
    },
    onError: (error) => setDeleteError(errorText(error)),
  });

  function open(planId: string) {
    navigate(`/plans/${planId}`);
  }

  function askDelete(plan: PlanListItem) {
    setSelectedId(plan.id);
    setDeleteError(null);
    setConfirming(true);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (filtered.length === 0) return;
    const index = filtered.findIndex((plan) => plan.id === selectedId);

    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const delta = event.key === "ArrowDown" ? 1 : -1;
      const next = Math.max(0, Math.min(filtered.length - 1, (index < 0 ? 0 : index) + delta));
      const plan = filtered[next];
      setSelectedId(plan.id);
      document.getElementById(`mc-plans-row-${plan.id}`)?.scrollIntoView({ block: "nearest" });
      return;
    }
    if (event.key === "Enter" && selected) {
      event.preventDefault();
      open(selected.id);
      return;
    }
    if ((event.key === "Delete" || event.key === "Backspace") && selected) {
      event.preventDefault();
      askDelete(selected);
      return;
    }
    if (event.key === "r" || event.key === "R") {
      event.preventDefault();
      void query.refetch();
    }
  }

  const counts = useMemo(() => {
    const map = new Map<PlanStatus, number>();
    for (const plan of items) map.set(plan.status, (map.get(plan.status) ?? 0) + 1);
    return map;
  }, [items]);

  const latestSnapshot = snapshots.data?.items?.[0] ?? null;
  const busy = selected ? BUSY.includes(selected.status) : false;

  return (
    <Shell>
      <PageHeader
        title="计划"
        sub="把设计规格拆成带依赖的任务图：先在这里成型，再提交成一次运行。"
        right={
          <div className="mc-plans-tools">
            <Seg items={FILTERS} value={filter} onChange={(value) => setFilter(value)} />
            <SearchBox value={term} onChange={setTerm} placeholder="搜索产品、编号、状态" width={200} />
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
              新建计划
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll">
          {query.isLoading ? (
            <div aria-busy="true">
              {Array.from({ length: 8 }).map((_, index) => (
                <div className="mc-plans-skel" key={index}>
                  <span className="mc-skel" style={{ height: 11, width: 62, borderRadius: 2 }} />
                  <span className="mc-skel" style={{ height: 11, width: `${88 - index * 8}%`, borderRadius: 2 }} />
                  <span />
                  <span />
                  <span />
                  <span className="mc-skel" style={{ height: 11, width: 54, borderRadius: 2 }} />
                  <span />
                </div>
              ))}
            </div>
          ) : query.isError ? (
            <div className="mc-plans-error">
              <Icon name="alert" size={15} />
              <div>
                <b>计划列表读取失败</b>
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
            <div style={{ padding: "48px 16px" }}>
              <Empty
                icon="plans"
                title="还没有计划"
                hint="贴一份设计规格或上传文档，先拆成任务图，再决定怎么跑。"
                action={
                  <Btn primary onClick={() => setCreating(true)}>
                    新建计划
                  </Btn>
                }
              />
            </div>
          ) : filtered.length === 0 ? (
            <div style={{ padding: "48px 16px" }}>
              <Empty
                icon="filter"
                title="没有匹配的计划"
                hint={
                  term.trim()
                    ? `关键词「${term.trim()}」在 ${items.length} 份计划里没有命中。`
                    : "当前筛选条件下没有计划。"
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
              <div className="mc-plans-cols" aria-hidden="true">
                <span>计划</span>
                <span>产品</span>
                <span>来源</span>
                <span className="mc-plans-num">任务</span>
                <span>波次</span>
                <span>团队</span>
                <span>状态</span>
                <span>更新</span>
              </div>
              <div
                className="mc-plans-list"
                role="listbox"
                aria-label="计划列表"
                tabIndex={0}
                ref={listRef}
                onKeyDown={onKeyDown}
              >
                {filtered.map((plan) => (
                  <button
                    type="button"
                    key={plan.id}
                    id={`mc-plans-row-${plan.id}`}
                    className={`mc-plans-row${plan.id === selectedId ? " is-on" : ""}`}
                    role="option"
                    aria-selected={plan.id === selectedId}
                    onClick={() => setSelectedId(plan.id)}
                    onDoubleClick={() => open(plan.id)}
                  >
                    <span className="mc-plans-id">{plan.id}</span>
                    <span className="mc-plans-name">{plan.product_name || "未命名产品"}</span>
                    <span className="mc-plans-src">{SOURCE_LABEL[plan.source_type]}</span>
                    <span className="mc-plans-count mc-plans-num">{plan.task_count}</span>
                    <span className="mc-plans-wave">
                      {num(plan.metrics.wave_count)} 波 / {num(plan.metrics.max_parallel)} 并行
                    </span>
                    <span className="mc-plans-team" title={teamHint(plan.id)}>
                      {teamOf(plan.id)}
                    </span>
                    <span className="mc-plans-status">
                      <Dot tone={planTone(plan.status)} />
                      {STATUS_LABEL[plan.status]}
                    </span>
                    <span className="mc-plans-when" title={absTime(plan.updated_at)}>
                      {stamp(plan.updated_at)}
                    </span>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>

        <aside className="mc-inspector">
          {selected ? (
            <>
              <div className="mc-plans-insp-head">
                <Dot tone={planTone(selected.status)} />
                <span>{selected.product_name || "未命名产品"}</span>
              </div>
              <div className="mc-mono" style={{ marginTop: 4, color: "var(--mc-label-3)" }}>
                {selected.id} · {SOURCE_LABEL[selected.source_type]} · {STATUS_LABEL[selected.status]}
              </div>

              <div className="mc-plans-actions">
                <Btn primary onClick={() => open(selected.id)}>
                  打开计划
                </Btn>
                <Btn danger onClick={() => askDelete(selected)}>
                  <Icon name="trash" size={13} />
                  删除
                </Btn>
              </div>

              <Section label="概览" />
              <KV k="任务" v={`${selected.task_count} 条`} />
              <KV k="波次" v={num(selected.metrics.wave_count)} />
              <KV k="最大并行" v={num(selected.metrics.max_parallel)} />
              <KV k="关键路径" v={`${num(selected.metrics.critical_path_tasks)} 任务 / ${num(selected.metrics.critical_path_points)} 点`} />
              <KV k="总点数" v={num(selected.metrics.total_points)} />
              <KV k="创建" v={absTime(selected.updated_at)} />
              <KV k="更新" v={stamp(selected.updated_at)} />
              {selected.run_id ? (
                <KV
                  k="关联运行"
                  v={
                    <button
                      type="button"
                      className="mc-crumb"
                      onClick={() => navigate(`/runs/${selected.run_id}`)}
                    >
                      {selected.run_id}
                    </button>
                  }
                />
              ) : null}

              {selected.metrics.role_distribution && Object.keys(selected.metrics.role_distribution).length > 0 ? (
                <>
                  <Section label="角色分布" />
                  <div className="mc-plans-roles">
                    {Object.entries(selected.metrics.role_distribution).map(([role, count]) => (
                      <Chip key={role}>
                        {ROLE_NAME[role] ?? role}
                        <span className="mc-plans-role-count">{count}</span>
                      </Chip>
                    ))}
                  </div>
                </>
              ) : null}

              <Section label="最新快照" />
              {snapshots.isLoading ? (
                <div className="mc-plans-snap-skel" aria-busy="true">
                  <span className="mc-skel" style={{ height: 11, width: 90, borderRadius: 2 }} />
                </div>
              ) : latestSnapshot ? (
                <>
                  <KV k="版本" v={`v${latestSnapshot.version}`} />
                  <KV
                    k="校验"
                    v={
                      latestSnapshot.is_valid ? (
                        <Chip tone="ok">通过</Chip>
                      ) : (
                        <Chip tone="bad">未通过</Chip>
                      )
                    }
                  />
                  <KV k="生成于" v={absTime(latestSnapshot.created_at)} />
                </>
              ) : (
                <div className="mc-plans-note">还没有快照——生成任务图之后才会有。</div>
              )}

              {selected.error ? (
                <div className="mc-plans-error" style={{ margin: "10px 0 0" }}>
                  <Icon name="alert" size={15} />
                  <div>
                    <b>计划报错</b>
                    <span>{selected.error}</span>
                  </div>
                </div>
              ) : null}

              <div className="mc-plans-note" style={{ marginTop: 12 }}>
                删除只清掉这份计划本身（任务、节点坐标、任务版本、快照）。已经跑起来或跑完的运行记录会保留，只是不再挂在这份计划下。
              </div>
            </>
          ) : (
            <div className="mc-muted" style={{ padding: "4px 0" }}>
              选中一份计划看概览。
            </div>
          )}
        </aside>
      </div>

      <div className="mc-plans-foot">
        <div className="mc-plans-foot-left">
          <span>
            {filtered.length} / {items.length} 份
          </span>
          {STATUS_ORDER.filter((status) => (counts.get(status) ?? 0) > 0).map((status) => (
            <span key={status}>
              <Dot tone={planTone(status)} />
              {STATUS_LABEL[status]} {counts.get(status)}
            </span>
          ))}
        </div>
        <div className="mc-plans-foot-right">
          <span className="mc-plans-keys">↑↓ 选择 · ↵ 打开 · ⌫ 删除 · R 刷新</span>
          <span>每 5 秒自动刷新</span>
        </div>
      </div>

      {creating ? <CreatePlanSheet onClose={() => setCreating(false)} onCreated={(id) => open(id)} /> : null}

      {confirming && selected ? (
        <ConfirmSheet
          title="删除计划"
          sub={<span className="mc-mono">{selected.id}</span>}
          confirmLabel="永久删除"
          pendingLabel="删除中…"
          pending={remove.isPending}
          error={deleteError}
          onCancel={() => {
            if (remove.isPending) return;
            setConfirming(false);
            setDeleteError(null);
          }}
          onConfirm={() => {
            if (busy) {
              setDeleteError(`这份计划正在${STATUS_LABEL[selected.status]}，先取消生成或校验再删。`);
              return;
            }
            remove.mutate(selected.id);
          }}
        >
          <div className="mc-confirm-lead">
            「{selected.product_name || selected.id}」会从工作台移除，并连带删除它的任务与快照。
          </div>
          <ul className="mc-confirm-list">
            <li>
              任务 {selected.task_count} 条 · 波次 {num(selected.metrics.wave_count)} · 快照{" "}
              {snapshots.data ? snapshots.data.items.length : "—"} 个
            </li>
            <li>任务版本与节点坐标一并清掉，画布布局不会留下</li>
            <li>
              {selected.run_id
                ? `已关联的运行 ${selected.run_id} 会保留，只解除关联`
                : "已经跑过的运行记录不受影响"}
            </li>
            <li>删除后无法恢复</li>
          </ul>
          {busy ? (
            <div className="mc-confirm-note">
              正在{STATUS_LABEL[selected.status]}的计划删不掉：先在工作台上取消，再回来删。
            </div>
          ) : null}
        </ConfirmSheet>
      ) : null}
    </Shell>
  );
}

