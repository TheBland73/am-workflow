import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { GroupListItem } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, Chip, Dot, Empty, IconButton, PageHeader, SearchBox, Seg } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { STATUS_LABEL, ideaTitle, relTime, statusTone } from "../ui/mac/run-format";
import "../ui/mac/group-list.css";

/** 状态筛选：与后端 status 参数一一对应（组会列表是 run 粒度，取值就是 run 状态）。 */
type Filter = "all" | "running" | "waiting_human" | "finished" | "failed";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "running", label: "进行中" },
  { value: "waiting_human", label: "等确认" },
  { value: "finished", label: "已完成" },
  { value: "failed", label: "失败" },
];

const PAGE_SIZE = 24;

/** 卡片上的四段：讨论 → 方案 → 多方评价 → 需求。 */
const SEGMENTS: { label: string; reachedAt: number }[] = [
  { label: "讨论", reachedAt: 2 },
  { label: "方案", reachedAt: 3 },
  { label: "评价", reachedAt: 4 },
  { label: "需求", reachedAt: 5 },
];

const STAGE_ORDER = ["idea", "discuss", "proposal", "review", "requirement", "confirm", "done"];

const STAGE_TEXT: Record<string, string> = {
  idea: "想法",
  discuss: "讨论",
  proposal: "方案",
  review: "多方评价",
  requirement: "需求",
  confirm: "需求确认",
  done: "已收敛",
};

/** statusTone 的入参是 Run["status"] 联合，这里只借用它的口径，未知值落到 idle。 */
type KnownStatus = Parameters<typeof statusTone>[0];

function toneOf(status: string) {
  return statusTone(status as KnownStatus);
}

function statusLabel(status: string): string {
  return STATUS_LABEL[status as KnownStatus] ?? status;
}

function chipTone(status: string): "on" | "ok" | "warn" | "bad" | undefined {
  if (status === "running" || status === "created") return "on";
  if (status === "waiting_human") return "warn";
  if (status === "finished") return "ok";
  if (status === "failed") return "bad";
  return undefined;
}

function stageIndex(stage: string): number {
  const at = STAGE_ORDER.indexOf(stage);
  return at < 0 ? 0 : at;
}

export default function GroupListPage() {
  const navigate = useNavigate();
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [removing, setRemoving] = useState<string | null>(null);

  // 搜索防抖 300ms：组会是服务端过滤，逐字符打请求既费也不再必要。
  const debounced = useDebounced(query, 300);

  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [filter, debounced]);

  const list = useQuery({
    queryKey: ["group-meetings", filter, debounced, limit],
    queryFn: () =>
      api.listGroupMeetings({
        status: filter === "all" ? undefined : filter,
        q: debounced.trim() || undefined,
        limit,
        offset: 0,
      }),
    refetchInterval: 5000,
    retry: 1,
    // 换筛选时先留着上一页，避免整屏闪成骨架
    placeholderData: (previous) => previous,
  });

  const rows = list.data?.items ?? [];
  const total = list.data?.total ?? rows.length;
  const more = Math.max(0, total - rows.length);
  const searching = debounced.trim().length > 0 || filter !== "all";
  const moving = list.isFetching && !list.isLoading;

  const tally = useMemo(
    () => ({
      run: rows.filter((item) => item.status === "running").length,
      wait: rows.filter((item) => item.status === "waiting_human").length,
    }),
    [rows],
  );

  // N 新建：与运行页保持同一个快捷键。
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (event.key.toLowerCase() === "n") {
        event.preventDefault();
        navigate("/group/new");
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  function open(item: GroupListItem) {
    navigate(`/group/${item.run_id}`);
  }

  /** 删除：组会就是一次 run，删掉连组会记录与工件一起走，计划保留。 */
  async function remove(item: GroupListItem) {
    const ok = window.confirm(
      `删除这场组会？\n\n${ideaTitle(item.idea)}\n\n` +
        "组会记录、发言、议点、确认点与产出工件都会一起删掉；由它生成的计划会保留。",
    );
    if (!ok) return;
    setRemoving(item.run_id);
    try {
      await api.deleteGroupMeeting(item.run_id);
      await list.refetch();
    } catch (error) {
      window.alert((error as Error).message || "删除失败");
    } finally {
      setRemoving(null);
    }
  }

  return (
    <Shell>
      <PageHeader
        title="组会"
        sub="一个想法交给一组组员：讨论 → 方案 → 多方评价 → 需求；收敛到能确认的程度就把需求交出来。"
        right={
          <div className="mc-gl-tools">
            <Seg items={FILTERS} value={filter} onChange={setFilter} />
            <SearchBox
              value={query}
              onChange={setQuery}
              placeholder="搜索想法或 ID"
              width={188}
            />
            <IconButton
              icon="refresh"
              label={moving ? "正在刷新" : "刷新"}
              onClick={() => list.refetch()}
              disabled={list.isFetching}
            />
            <Btn primary onClick={() => navigate("/group/new")}>
              <Icon name="plus" size={13} />
              新建组会
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll">
          {list.isLoading ? (
            <SkeletonCards />
          ) : list.isError ? (
            <div className="mc-gl-err">
              <Icon name="alert" size={15} />
              <div>
                <b>拿不到组会列表</b>
                <span>
                  {(list.error as Error).message || "请求失败"} —— 检查后端是否在 8099 上运行，
                  然后重试。
                </span>
                <Btn onClick={() => list.refetch()}>重试</Btn>
              </div>
            </div>
          ) : rows.length === 0 ? (
            searching ? (
              <Empty
                icon="filter"
                title="没有匹配的组会"
                hint="换个状态，或者清空搜索词再找。"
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
              <Empty
                icon="meetings"
                title="还没有组会"
                hint="说一句想法，挑几位组员，他们会讨论、出方案、互相评价，最后收敛成能确认的需求。"
                action={
                  <Btn primary onClick={() => navigate("/group/new")}>
                    <Icon name="plus" size={13} />
                    新建组会
                  </Btn>
                }
              />
            )
          ) : (
            <div className="mc-gl-grid" role="list" aria-label="组会列表">
              {rows.map((item) => (
                <GroupCard
                key={item.run_id}
                item={item}
                onOpen={() => open(item)}
                onRemove={() => void remove(item)}
                removing={removing === item.run_id}
              />
              ))}
            </div>
          )}

          {rows.length > 0 && more > 0 ? (
            <div className="mc-gl-more">
              <Btn onClick={() => setLimit(limit + PAGE_SIZE)} disabled={list.isFetching}>
                {list.isFetching ? "加载中…" : "加载更多"}
              </Btn>
              <span>还有 {more} 场</span>
            </div>
          ) : null}
        </div>
      </div>

      <div className="mc-gl-foot">
        <span className="mc-gl-foot-dots">
          {list.isError ? (
            <span>未连接到后端</span>
          ) : (
            <>
              <span>
                {rows.length === total ? `${total} 场组会` : `已加载 ${rows.length} / ${total} 场`}
              </span>
              {tally.run ? (
                <span>
                  <Dot tone="run" />
                  {tally.run} 进行中
                </span>
              ) : null}
              {tally.wait ? (
                <span>
                  <Dot tone="wait" />
                  {tally.wait} 等确认
                </span>
              ) : null}
            </>
          )}
        </span>
        <span className="mc-gl-foot-right">
          <span className="mc-gl-keys">N 新建组会</span>
          <span>{moving ? "刷新中…" : list.isError ? "重试后再自动刷新" : "每 5 秒自动刷新"}</span>
        </span>
      </div>
    </Shell>
  );
}

function GroupCard({
  item,
  onOpen,
  onRemove,
  removing,
}: {
  item: GroupListItem;
  onOpen: () => void;
  onRemove: () => void;
  removing: boolean;
}) {
  const current = stageIndex(item.stage);
  const live = item.status === "running" || item.status === "waiting_human";

  return (
    <div
      role="link"
      tabIndex={0}
      className={`mc-gl-card${live ? " is-live" : ""}`}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onOpen();
        }
      }}
      title={item.run_id}
      aria-label={`${ideaTitle(item.idea)}，${statusLabel(item.status)}`}
    >
      <div className="mc-gl-card-top">
        <span className="mc-gl-stage">阶段 {STAGE_TEXT[item.stage] ?? item.stage}</span>
        <Chip tone={chipTone(item.status)}>{statusLabel(item.status)}</Chip>
        <button
          type="button"
          className="mc-gl-del"
          title="删除这场组会"
          aria-label="删除这场组会"
          disabled={removing}
          onClick={(event) => {
            // 卡片整块是「打开」的点击区，删除按钮不能顺手把它也触发一遍。
            event.stopPropagation();
            onRemove();
          }}
        >
          <Icon name="trash" size={13} />
        </button>
      </div>

      <h3 className="mc-gl-idea">{ideaTitle(item.idea)}</h3>

      <div className="mc-gl-steps">
        {SEGMENTS.map((segment) => {
          const state =
            current >= segment.reachedAt
              ? "is-done"
              : current === segment.reachedAt - 1
                ? item.status === "failed"
                  ? "is-active is-blocked"
                  : "is-active"
                : "";
          return (
            <span key={segment.label} className={`mc-gl-step ${state}`.trim()}>
              <i />
              {segment.label}
            </span>
          );
        })}
      </div>

      <div className="mc-gl-meta">
        <span>
          <b>{item.participants}</b> 位组员
        </span>
        <span>
          <b>{item.turns}</b> 条发言
        </span>
        <span>
          议题 <b>{item.points.agreed}</b>/{item.points.total || "—"}
        </span>
        <span className="mc-gl-time" title={item.created_at}>
          {relTime(item.created_at)}
        </span>
      </div>
    </div>
  );
}

function SkeletonCards() {
  return (
    <div className="mc-gl-skel" aria-busy="true" aria-label="正在加载">
      {[0, 1, 2, 3, 4, 5].map((index) => (
        <div key={index}>
          <span className="mc-skel" style={{ width: "32%", height: 9 }} />
          <span className="mc-skel" style={{ width: "88%", height: 12 }} />
          <span className="mc-skel" style={{ width: "62%", height: 12 }} />
          <span className="mc-skel" style={{ width: "54%", height: 8 }} />
        </div>
      ))}
    </div>
  );
}

function useDebounced<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}
