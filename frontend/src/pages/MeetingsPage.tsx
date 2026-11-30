import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { api } from "../api/client";
import type { MeetingListRow } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, Chip, Empty, PageHeader, Seg } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import "../ui/mac/meeting-list.css";

const PROTOCOL_LABEL: Record<string, string> = {
  discussion: "讨论",
  review: "评审",
  confirm: "确认",
};

const STATUS_LABEL: Record<string, string> = {
  active: "进行中",
  suspended: "已挂起",
  waiting_rework: "待返工",
  completed: "已完成",
  abandoned: "已放弃",
};

const PROTOCOL_ITEMS = [
  { value: "all", label: "全部协议" },
  { value: "discussion", label: "讨论" },
  { value: "review", label: "评审" },
  { value: "confirm", label: "确认" },
];

const STATUS_ITEMS = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "进行中" },
  { value: "suspended", label: "已挂起" },
  { value: "waiting_rework", label: "待返工" },
  { value: "completed", label: "已完成" },
];

const PAGE = 50;

/** 会议没有「标题」字段：用节点键 + 协议 + 轮次拼出来，避免每行都长得一样。 */
function meetingTitle(row: MeetingListRow): string {
  const protocol = PROTOCOL_LABEL[row.protocol] ?? row.protocol;
  return row.round > 0 ? `${protocol} 第 ${row.round} 轮` : protocol;
}

function fmtStamp(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function statusTone(status: string): "on" | "ok" | "warn" | "bad" | undefined {
  if (status === "active") return "on";
  if (status === "completed") return "ok";
  if (status === "suspended") return "warn";
  if (status === "waiting_rework") return "warn";
  if (status === "abandoned") return "bad";
  return undefined;
}

/**
 * 会议总览：所有运行里的会议节点实例都在这一页。
 *
 * 会议本身属于某个 run（是节点实例而非独立实体），但「这段时间开了哪些会、哪些卡住了」
 * 需要一个不依赖 run_id 的入口，所以这里按时间倒序列出，点一行跳进对应运行的会议面板。
 */
export default function MeetingsPage() {
  const navigate = useNavigate();
  const [protocol, setProtocol] = useState("all");
  const [status, setStatus] = useState("all");
  const [limit, setLimit] = useState(PAGE);

  const query = useQuery({
    queryKey: ["meetings-overview", protocol, status, limit],
    queryFn: () =>
      api.listAllMeetings({
        protocol: protocol === "all" ? undefined : protocol,
        status: status === "all" ? undefined : status,
        limit,
      }),
  });

  const rows = query.data?.items ?? [];
  const total = query.data?.total ?? 0;
  const more = Math.max(0, total - rows.length);

  function open(row: MeetingListRow) {
    // RunPage 会读 ?pane=meetings 直接停在会议面板
    navigate(`/runs/${row.run_id}?pane=meetings`);
  }

  return (
    <Shell>
      <PageHeader
        eyebrow="MEETINGS"
        title="会议"
        facts={
          query.data ? (
            <>
              <span>{total} 场</span>
              <span>已显示 {rows.length}</span>
            </>
          ) : (
            <span>跨运行总览</span>
          )
        }
        sub="会议是 run 里的节点实例，不是独立对象：这里按时间倒序列出所有讨论 / 评审 / 确认会议，点一行进入它所在运行的会议面板。"
        right={
          <Btn onClick={() => query.refetch()} disabled={query.isFetching}>
            <Icon name="refresh" size={13} />
            {query.isFetching ? "刷新中" : "刷新"}
          </Btn>
        }
      />

      <div className="ml-page">
        <div className="ml-filters">
          <Seg items={PROTOCOL_ITEMS} value={protocol} onChange={setProtocol} />
          <Seg items={STATUS_ITEMS} value={status} onChange={setStatus} />
        </div>

        {query.error ? (
          <div className="ml-err">
            {query.error instanceof Error ? query.error.message : String(query.error)}
            <Btn onClick={() => query.refetch()}>重试</Btn>
          </div>
        ) : null}

        {rows.length === 0 && !query.isLoading ? (
          <Empty
            icon="meetings"
            title="还没有会议"
            hint="模板里放一个 meeting.protocol 类型的节点（讨论 / 评审 / 确认），运行到它时就会出现在这里。"
          />
        ) : null}

        {rows.length > 0 ? (
          <div className="ml-table">
            <div className="ml-row ml-head">
              <span>时间</span>
              <span>会议</span>
              <span>状态</span>
              <span>阶段 / 轮次</span>
              <span>节点</span>
              <span>所在运行</span>
            </div>
            {rows.map((row) => (
              <button
                key={row.id}
                type="button"
                className="ml-row"
                onClick={() => open(row)}
                title={`进入运行 ${row.run_id} 的会议面板`}
              >
                <span className="ml-mono">{fmtStamp(row.created_at)}</span>
                <span className="ml-name">
                  <b>{meetingTitle(row)}</b>
                </span>
                <span>
                  <Chip tone={statusTone(row.status)}>
                    {STATUS_LABEL[row.status] ?? row.status}
                  </Chip>
                </span>
                <span className="ml-mono">
                  {row.phase || "—"}
                  {row.round > 0 ? ` · R${row.round}` : ""}
                </span>
                <span className="ml-mono">{row.node_key}</span>
                <span className="ml-run">
                  <span className="ml-idea">{row.run_idea || "—"}</span>
                  <span className="ml-mono ml-run-status">{row.run_status}</span>
                </span>
              </button>
            ))}
          </div>
        ) : null}

        {more > 0 ? (
          <Btn onClick={() => setLimit(limit + PAGE)} disabled={query.isFetching}>
            加载更多（还有 {more} 场）
          </Btn>
        ) : null}
      </div>
    </Shell>
  );
}
