import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, subscribeMeeting } from "../api/client";
import type {
  DecisionState,
  MeetingDetail,
  MeetingEvent,
  MeetingMessage,
  MeetingMetrics,
  MeetingParticipant,
  MeetingStatus,
  MetricBlock,
} from "../api/types";
import { Icon } from "../ui/mac/icons";
import { Shell } from "../ui/mac/Shell";
import { useCrumbs } from "../ui/mac/crumbs";
import { Btn, Chip, Dot, Empty, IconButton, KV, PageHeader, Section } from "../ui/mac/kit";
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

const DECISION_LABEL: Record<DecisionState["status"], string> = {
  proposed: "待裁决",
  accepted: "已采纳",
  rejected: "已否决",
  withdrawn: "已撤回",
};

const SPEAKER_LABEL: Record<MeetingMessage["speaker_type"], string> = {
  agent: "发言",
  host: "主持",
  human: "插话",
};

interface Stream {
  name: string;
  roleKey: string;
  text: string;
}

interface Notice {
  tone: "ok" | "bad" | "warn";
  text: string;
}

function tone(status: MeetingStatus): Tone {
  if (status === "running") return "run";
  if (status === "paused") return "wait";
  if (status === "finished") return "ok";
  if (status === "failed") return "bad";
  return "idle";
}

function decisionTone(status: DecisionState["status"]): "on" | "ok" | "warn" | "bad" {
  if (status === "accepted") return "ok";
  if (status === "rejected") return "bad";
  if (status === "withdrawn") return "warn";
  return "on";
}

function errorText(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "string" && error) return error;
  return "未知错误";
}

function iso(ts: string | null | undefined): string {
  if (!ts) return "";
  if (/[zZ]$/.test(ts) || /[+-]\d{2}:\d{2}$/.test(ts)) return ts;
  return `${ts}Z`;
}

function clock(ts: string | null | undefined): string {
  if (!ts) return "—";
  const when = new Date(iso(ts));
  if (Number.isNaN(when.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(when.getHours())}:${pad(when.getMinutes())}:${pad(when.getSeconds())}`;
}

function num(block: MetricBlock | undefined): number | null {
  if (!block) return null;
  return typeof block.value === "number" ? block.value : null;
}

function ratio(block: MetricBlock | undefined): number | null {
  if (!block) return null;
  return typeof block.ratio === "number" ? block.ratio : null;
}

function pct(block: MetricBlock | undefined): string {
  const value = num(block);
  return pctValue(value);
}

function pctValue(value: number | null | undefined): string {
  return typeof value === "number" ? `${Math.round(value * 100)}%` : "—";
}

function ratioPct(block: MetricBlock | undefined): string {
  const value = ratio(block);
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function summary(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat || "（空发言）";
}

function promptText(value: unknown): string {
  if (typeof value === "string") return value.trim() === "" ? "（空）" : value;
  if (value === null || value === undefined) return "（空）";
  return JSON.stringify(value, null, 2);
}

function download(filename: string, content: string) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function decisionActions(decision: DecisionState): Array<{ label: string; action: string }> {
  if (decision.status === "proposed") {
    return [
      { label: "采纳", action: "accept" },
      { label: "否决", action: "reject" },
    ];
  }
  if (decision.status === "accepted") {
    return decision.frozen
      ? [{ label: "解冻", action: "unfreeze" }]
      : [{ label: "冻结", action: "freeze" }];
  }
  return [{ label: "恢复", action: "restore" }];
}

export default function MeetingPage() {
  const params = useParams<{ meetingId?: string }>();
  const location = useLocation();
  // 这个页面由 App.tsx 直接按路径渲染，不在 <Route path="/meetings/:meetingId"> 里，
  // 所以 useParams 拿不到值时从 pathname 兜底解析。
  const meetingId =
    params.meetingId ?? location.pathname.match(/^\/meetings\/([^/]+)\/?$/)?.[1] ?? "";
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [stream, setStream] = useState<Stream | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [msgSheet, setMsgSheet] = useState<MeetingMessage | null>(null);
  const [finishMarkdown, setFinishMarkdown] = useState<string | null>(null);
  const [finishConfirm, setFinishConfirm] = useState(false);
  const [openDecision, setOpenDecision] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [nextSpeaker, setNextSpeaker] = useState("");
  const [addRole, setAddRole] = useState("");
  const [addModel, setAddModel] = useState("");
  const [evidenceId, setEvidenceId] = useState<number | null>(null);
  const [rewrite, setRewrite] = useState<{ id: number; content: string; note: string } | null>(null);

  const threadRef = useRef<HTMLDivElement | null>(null);
  const seen = useRef<Set<number>>(new Set());
  const lastPull = useRef(0);

  const query = useQuery({
    queryKey: ["meeting", meetingId],
    queryFn: () => api.getMeeting(meetingId),
    enabled: Boolean(meetingId),
    refetchInterval: (current) =>
      current.state.data?.meeting.status === "running" ? 3000 : false,
  });

  const templatesQuery = useQuery({ queryKey: ["templates"], queryFn: () => api.templates() });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: () => api.models() });

  const evidenceQuery = useQuery({
    queryKey: ["meeting-message", meetingId, evidenceId],
    queryFn: () => api.getMeetingMessage(meetingId, evidenceId ?? 0),
    enabled: Boolean(meetingId) && evidenceId !== null,
  });

  const detail: MeetingDetail | undefined = query.data;
  const meeting = detail?.meeting;
  /* 面包屑：组会 / <主题或 ID> */
  useCrumbs([{ label: meeting?.title?.trim() || meetingId }]);
  const metrics: MeetingMetrics | undefined = detail?.metrics;
  const participants = useMemo(() => detail?.participants ?? [], [detail]);
  const activeParticipants = useMemo(
    () => participants.filter((participant) => participant.status === "active"),
    [participants],
  );
  const closed = meeting?.status === "finished" || meeting?.status === "failed";

  const messages = useMemo(
    () => [...(detail?.messages ?? [])].sort((left, right) => left.seq - right.seq),
    [detail],
  );

  const lastAgentId = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].speaker_type !== "human") return messages[index].id;
    }
    return null;
  }, [messages]);

  const decisions = useMemo(
    () =>
      Object.values(detail?.state.decisions ?? {}).sort(
        (left, right) => (left.created_seq ?? 0) - (right.created_seq ?? 0),
      ),
    [detail],
  );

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

  const refresh = useCallback(() => {
    if (!meetingId) return;
    void queryClient.invalidateQueries({ queryKey: ["meeting", meetingId] });
  }, [queryClient, meetingId]);

  const pull = useCallback(() => {
    const now = Date.now();
    if (now - lastPull.current < 500) return;
    lastPull.current = now;
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!meetingId) return;
    seen.current = new Set<number>();
    const unsubscribe = subscribeMeeting(
      meetingId,
      (event: MeetingEvent) => {
        if (typeof event.seq === "number") {
          if (seen.current.has(event.seq)) return;
          seen.current.add(event.seq);
        }
        switch (event.type) {
          case "meeting_token": {
            const text = typeof event.payload.text === "string" ? event.payload.text : "";
            setStream((prev) => ({
              name: prev?.name ?? "…",
              roleKey: prev?.roleKey ?? "",
              text: (prev?.text ?? "") + text.replace(/\\n/g, "\n"),
            }));
            return;
          }
          case "turn_started": {
            setStream({
              name: typeof event.payload.speaker_name === "string" ? event.payload.speaker_name : "…",
              roleKey: typeof event.payload.role_key === "string" ? event.payload.role_key : "",
              text: "",
            });
            return;
          }
          case "message_finished":
          case "turn_failed":
            setStream(null);
            refresh();
            return;
          case "message_repair":
            setNotice({ tone: "warn", text: "本轮结构化补丁不合法，已自动重试一次。" });
            return;
          case "meeting_failed":
            setNotice({
              tone: "bad",
              text: typeof event.payload.error === "string" ? event.payload.error : "组会执行失败",
            });
            refresh();
            return;
          default:
            pull();
        }
      },
      0,
    );
    return () => {
      unsubscribe();
    };
  }, [meetingId, pull, refresh]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 7000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    const scroller = threadRef.current;
    if (!scroller) return;
    scroller.scrollTop = scroller.scrollHeight;
  }, [messages.length, stream?.text]);

  const start = useMutation({
    mutationFn: () => api.meetingStart(meetingId),
    onSuccess: () => refresh(),
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const resume = useMutation({
    mutationFn: () => api.meetingResume(meetingId),
    onSuccess: () => refresh(),
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const step = useMutation({
    mutationFn: () => api.meetingStep(meetingId),
    onSuccess: () => refresh(),
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const pause = useMutation({
    mutationFn: () => api.meetingPause(meetingId),
    onSuccess: () => refresh(),
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const finish = useMutation({
    mutationFn: () => api.meetingFinish(meetingId),
    onSuccess: (result) => {
      setFinishMarkdown(result.markdown);
      refresh();
    },
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const say = useMutation({
    mutationFn: (content: string) =>
      api.meetingSay(meetingId, {
        content,
        next_speaker: nextSpeaker || null,
        name: "你",
      }),
    onSuccess: () => {
      setDraft("");
      refresh();
      setNotice({
        tone: "ok",
        text: meeting?.status === "paused" ? "已记录，点「继续」让成员正面回应。" : "已插话，下一轮会带上。",
      });
    },
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const decide = useMutation({
    mutationFn: (input: { id: string; action: string }) =>
      api.meetingDecision(meetingId, input.id, input.action, ""),
    onSuccess: (result, input) => {
      queryClient.setQueryData<MeetingDetail | undefined>(["meeting", meetingId], (prev) =>
        prev ? { ...prev, metrics: result.metrics } : prev,
      );
      refresh();
      setNotice({
        tone: "ok",
        text: `${input.id} → ${DECISION_LABEL[result.decision.status]}${
          result.decision.frozen ? "（冻结）" : ""
        }`,
      });
    },
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const addParticipant = useMutation({
    mutationFn: () =>
      api.meetingAddParticipant(meetingId, {
        role_key: addRole,
        display_name: templateName.get(addRole) ?? addRole,
        model_id: addModel ? Number(addModel) : null,
      }),
    onSuccess: (participant: MeetingParticipant) => {
      setAddRole("");
      refresh();
      setNotice({ tone: "ok", text: `${participant.display_name} 已入会。` });
    },
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const removeParticipant = useMutation({
    mutationFn: (participantId: number) => api.meetingRemoveParticipant(meetingId, participantId),
    onSuccess: () => refresh(),
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const handoff = useMutation({
    mutationFn: () =>
      api.meetingHandoff(meetingId, { create_run: true, budget_tokens: 1200000, status: "approved" }),
    onSuccess: (result) => {
      refresh();
      setNotice({
        tone: "ok",
        text: result.created && result.run_id
          ? `已交接成运行 ${result.run_id}。`
          : "已写入组会结论工件（discussion）。",
      });
    },
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const rewriteMutation = useMutation({
    mutationFn: (input: { id: number; content: string; note: string }) =>
      api.meetingRewrite(meetingId, input.id, {
        content: input.content,
        note: input.note.trim() === "" ? undefined : input.note.trim(),
      }),
    onSuccess: () => {
      setRewrite(null);
      setMsgSheet(null);
      refresh();
      setNotice({ tone: "ok", text: "已按新的内容重说这条发言。" });
    },
    onError: (error) => setNotice({ tone: "bad", text: errorText(error) }),
  });

  const exportMarkdown = async () => {
    try {
      const result = await api.meetingExport(meetingId, "md");
      download(result.filename || "meeting.md", result.content);
      setNotice({ tone: "ok", text: `已导出 ${result.filename}` });
    } catch (error) {
      setNotice({ tone: "bad", text: errorText(error) });
    }
  };

  const onThreadKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (messages.length === 0) return;
      const at = messages.findIndex((message) => message.id === activeId);
      if (at < 0) {
        setActiveId(messages[0].id);
        return;
      }
      const next =
        event.key === "ArrowDown"
          ? Math.min(messages.length - 1, at + 1)
          : Math.max(0, at - 1);
      setActiveId(messages[next].id);
      return;
    }
    if (event.key === "Enter") {
      const target = messages.find((message) => message.id === activeId);
      if (!target) return;
      event.preventDefault();
      setMsgSheet(target);
    }
  };

  if (!meetingId) {
    return (
      <Shell>
        <PageHeader eyebrow="组会" title="缺少组会 ID" sub="路由参数缺失，回到列表重新进入。" />
        <div className="mc-body">
          <div className="mc-scroll">
            <div className="mc-meet-empty">
              <Empty
                icon="alert"
                title="无法定位这场组会"
                hint="地址里没有 meetingId，无法拉取快照。"
                action={
                  <Btn primary onClick={() => navigate("/meetings")}>
                    返回组会列表
                  </Btn>
                }
              />
            </div>
          </div>
        </div>
      </Shell>
    );
  }

  if (query.isLoading) {
    return (
      <Shell>
        <PageHeader eyebrow="组会" title="读取组会…" sub="正在拉取会中快照与发言" />
        <div className="mc-meet-split">
          <div className="mc-meet-pane">
            <div className="mc-pad">
              {Array.from({ length: 8 }).map((_, index) => (
                <div
                  className="mc-skel"
                  key={index}
                  style={{ height: 12, marginBottom: 12, width: `${90 - index * 6}%` }}
                />
              ))}
            </div>
          </div>
          <aside className="mc-inspector">
            {Array.from({ length: 5 }).map((_, index) => (
              <div
                className="mc-skel"
                key={index}
                style={{ height: 11, marginBottom: 11, width: `${86 - index * 8}%` }}
              />
            ))}
          </aside>
        </div>
      </Shell>
    );
  }

  if (query.isError || !detail || !meeting || !metrics) {
    return (
      <Shell>
        <PageHeader
          eyebrow="组会"
          title="组会读取失败"
          sub={query.isError ? errorText(query.error) : "没有拿到这场组会的快照。"}
          right={<IconButton icon="back" label="返回列表" onClick={() => navigate("/meetings")} />}
        />
        <div className="mc-body">
          <div className="mc-scroll">
            <div className="mc-meet-error">
              <Icon name="alert" size={15} />
              <div>
                <b>拉取不到这场组会</b>
                <span>{query.isError ? errorText(query.error) : "服务端没有返回快照。"}</span>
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
          </div>
        </div>
      </Shell>
    );
  }

  const speakerKey = meeting.pending_speaker || stream?.name || meeting.last_speaker || "";
  const speakerName = participants.find((participant) => participant.role_key === speakerKey)?.display_name
    ?? speakerKey;
  const currentSpeaker = speakerName || "—";
  const addable = templates.filter(
    (template) => !activeParticipants.some((participant) => participant.role_key === template.role_key),
  );
  const canAdd = Boolean(addRole) && !closed && activeParticipants.length < 8;

  return (
    <Shell>
      <PageHeader
        eyebrow={meeting.id.toUpperCase()}
        title={meeting.title?.trim() || "未命名组会"}
        sub={
          <span className="mc-meet-facts">
            <span>
              状态 <b>{STATUS_LABEL[meeting.status]}</b>
            </span>
            <span>
              阶段 <b>{STAGE_LABEL[meeting.stage] ?? meeting.stage}</b>
            </span>
            <span>
              轮次 <b>{meeting.turns_used}/{meeting.max_turns}</b>
            </span>
            <span>
              在会 <b>{activeParticipants.length}</b> 人
            </span>
            <span>
              发言 <b>{messages.length}</b> 条
            </span>
            <span>
              更新 <b>{relTime(iso(meeting.updated_at))}</b>
            </span>
          </span>
        }
        right={
          <div className="mc-meet-tools">
            <IconButton icon="back" label="返回列表" onClick={() => navigate("/meetings")} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => refresh()}
              disabled={query.isFetching}
            />
            <Btn
              primary
              onClick={() => (meeting.status === "draft" ? start.mutate() : resume.mutate())}
              disabled={
                meeting.status === "running" || closed || start.isPending || resume.isPending
              }
            >
              {meeting.status === "draft" ? "开始" : "继续"}
            </Btn>
            <Btn onClick={() => step.mutate()} disabled={closed || meeting.status === "draft" || step.isPending}>
              单步
            </Btn>
            <Btn
              onClick={() => pause.mutate()}
              disabled={meeting.status !== "running" || pause.isPending}
            >
              暂停
            </Btn>
            <Btn
              onClick={() => setFinishConfirm(true)}
              disabled={closed || meeting.status === "draft" || finish.isPending}
            >
              结束
            </Btn>
          </div>
        }
      />

      <div className="mc-meet-split">
        <div className="mc-meet-pane">
          {notice ? (
            <div className={`mc-meet-notice is-${notice.tone}`}>
              {notice.text}
            </div>
          ) : null}
          {meeting.error ? <div className="mc-meet-notice is-bad">{meeting.error}</div> : null}

          <div className="mc-meet-thread-head">
            <span className="mc-meet-thread-title">时间线 · 发言 {messages.length}</span>
            <span className="mc-meet-thread-title">
              当前阶段 {STAGE_LABEL[meeting.stage] ?? meeting.stage} · 发言者 {currentSpeaker}
            </span>
          </div>

          <div
            className="mc-meet-thread"
            ref={threadRef}
            role="listbox"
            aria-label="发言时间线"
            tabIndex={0}
            onKeyDown={onThreadKey}
          >
            {messages.length === 0 ? (
              <div className="mc-meet-empty">
                <Empty
                  icon="meetings"
                  title="还没有发言"
                  hint="点「开始」让第一位角色开口；也可以先在下面插话定调。"
                  action={
                    <Btn
                      primary
                      onClick={() => (meeting.status === "draft" ? start.mutate() : resume.mutate())}
                      disabled={meeting.status === "running" || closed}
                    >
                      开始发言
                    </Btn>
                  }
                />
              </div>
            ) : (
              <>
                <div className="mc-meet-line-cols" aria-hidden="true">
                  <span>角色</span>
                  <span>轮次</span>
                  <span>时间</span>
                  <span>内容</span>
                </div>
                {messages.map((message) => (
                  <button
                    type="button"
                    key={message.id}
                    className={`mc-meet-line${message.id === activeId ? " is-on" : ""}`}
                    role="option"
                    aria-selected={message.id === activeId}
                    onClick={() => {
                      setActiveId(message.id);
                      setMsgSheet(message);
                    }}
                  >
                    <span className="mc-meet-who">
                      <span>{message.speaker_name}</span>
                      {message.speaker_type === "human" ? (
                        <span className="mc-meet-role">你</span>
                      ) : message.speaker_type === "host" && message.speaker_name !== "主持" ? (
                        <span className="mc-meet-role">主持</span>
                      ) : null}
                    </span>
                    <span className="mc-meet-phase">T{message.turn}</span>
                    <span className="mc-meet-time">{clock(message.created_at)}</span>
                    <span className="mc-meet-text">{summary(message.content)}</span>
                  </button>
                ))}
              </>
            )}

            {stream ? (
              <div className="mc-meet-live">
                <div className="mc-meet-live-head">
                  <Dot tone="run" />
                  流式 · {stream.name}
                  {stream.roleKey ? ` · ${stream.roleKey}` : ""}
                </div>
                <div className="mc-meet-live-text">{stream.text || "…"}</div>
              </div>
            ) : null}
          </div>

          <div className="mc-meet-compose">
            <div className="mc-meet-compose-row">
              <span>下一发言</span>
              <select
                className="mc-meet-select"
                value={nextSpeaker}
                onChange={(event) => setNextSpeaker(event.target.value)}
                aria-label="下一位发言者"
              >
                <option value="">由主持安排</option>
                {activeParticipants.map((participant) => (
                  <option key={participant.id} value={participant.role_key}>
                    {participant.display_name}
                  </option>
                ))}
              </select>
            </div>
            <textarea
              className="mc-field"
              value={draft}
              maxLength={4000}
              disabled={closed}
              placeholder={closed ? "会议已结束，不能再插话" : "插话会作为最高优先级指令进入下一轮；⌘/Ctrl + ↵ 发送"}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                  event.preventDefault();
                  if (draft.trim().length > 0 && !say.isPending && !closed) say.mutate(draft.trim());
                }
              }}
            />
            <div className="mc-meet-compose-foot">
              <span>{draft.length} / 4000</span>
              <span style={{ display: "inline-flex", gap: 6 }}>
                <Btn
                  primary
                  onClick={() => say.mutate(draft.trim())}
                  disabled={draft.trim().length === 0 || say.isPending || closed}
                >
                  插话
                </Btn>
              </span>
            </div>
          </div>
        </div>

        <aside className="mc-inspector">
          <div className="mc-insp-head">
            <Dot tone={tone(meeting.status)} />
            <span>{STATUS_LABEL[meeting.status]}</span>
          </div>
          <div className="mc-mono" style={{ marginTop: 4, color: "var(--mc-label-3)" }}>
            {PRESET_LABEL[meeting.preset] ?? (meeting.preset || "自定义")} · {MODE_LABEL[meeting.mode] ?? meeting.mode}
            {" · #"}
            {meeting.state_seq}
          </div>

          <Section label="会议" />
          <KV k="阶段" v={STAGE_LABEL[meeting.stage] ?? meeting.stage} />
          <KV k="轮次" v={`${meeting.turns_used} / ${meeting.max_turns}`} />
          <KV k="当前发言" v={currentSpeaker} />
          <KV k="主持间隔" v={meeting.host_every === 0 ? "不分主持轮" : `每 ${meeting.host_every} 轮`} />
          <KV
            k="用量"
            v={
              <span className="mc-mono">
                {meeting.tokens_in + meeting.tokens_out} / {meeting.budget_tokens}
              </span>
            }
          />
          <KV k="创建" v={relTime(iso(meeting.created_at))} />
          <KV k="更新" v={relTime(iso(meeting.updated_at))} />
          {meeting.run_id ? <KV k="交接运行" v={<span className="mc-mono">{meeting.run_id}</span>} /> : null}

          <Section label={`参与者 · ${activeParticipants.length}`} />
          <ul className="mc-meet-people">
            {participants.map((participant) => (
              <li className="mc-meet-person" key={participant.id}>
                <span className="mc-meet-ava">{participant.seat}</span>
                <span>
                  <b>
                    {participant.display_name}
                    {participant.is_host ? <span className="mc-meet-role">主持</span> : null}
                    {participant.status === "left" ? <span className="mc-meet-role">离席</span> : null}
                  </b>
                  <small>{participant.role_key}</small>
                </span>
                <span className="mc-meet-person-meta">
                  {participant.speak_count} 次
                  {participant.status === "active" ? (
                    <Btn
                      onClick={() => removeParticipant.mutate(participant.id)}
                      disabled={
                        closed ||
                        activeParticipants.length <= 2 ||
                        removeParticipant.isPending
                      }
                    >
                      移出
                    </Btn>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>

          {activeParticipants.length < 8 && !closed ? (
            <div className="mc-meet-add">
              <div className="mc-meet-add-row">
                <select
                  className="mc-meet-select"
                  value={addRole}
                  onChange={(event) => setAddRole(event.target.value)}
                  aria-label="选择要加入的角色"
                >
                  <option value="">加角色…</option>
                  {addable.map((template) => (
                    <option key={template.role_key} value={template.role_key}>
                      {template.name}
                    </option>
                  ))}
                </select>
                <select
                  className="mc-meet-select"
                  value={addModel}
                  onChange={(event) => setAddModel(event.target.value)}
                  aria-label="选择模型"
                >
                  <option value="">默认模型</option>
                  {models.map((model) => (
                    <option key={model.id} value={model.id}>
                      {model.display_name || model.model_name}
                    </option>
                  ))}
                </select>
              </div>
              <Btn onClick={() => addParticipant.mutate()} disabled={!canAdd || addParticipant.isPending}>
                加入
              </Btn>
            </div>
          ) : null}

          <Section label={`决策 · ${decisions.length}`} />
          {decisions.length === 0 ? (
            <div className="mc-muted" style={{ fontSize: 11.5 }}>
              还没有提出决策。
            </div>
          ) : (
            decisions.map((decision) => (
              <div className="mc-meet-dec" key={decision.id}>
                <div className="mc-meet-dec-top">
                  <span>
                    {decision.id}
                    {decision.frozen ? " · 冻结" : ""}
                  </span>
                  <span className={decision.status === "accepted" ? "mc-ok-mark" : undefined}>
                    {decision.status === "accepted" ? <Icon name="checkCircle" size={13} /> : null}
                    <Chip tone={decisionTone(decision.status)}>{DECISION_LABEL[decision.status]}</Chip>
                  </span>
                </div>
                <div
                  className={`mc-meet-dec-text${openDecision === decision.id ? " is-open" : ""}`}
                  onClick={() =>
                    setOpenDecision(openDecision === decision.id ? null : decision.id)
                  }
                >
                  {decision.text}
                </div>
                {decision.rationale ? (
                  <p className="mc-meet-dec-rationale">{decision.rationale}</p>
                ) : null}
                <div className="mc-meet-dec-actions">
                  {decisionActions(decision).map((entry) => (
                    <Btn
                      key={entry.action}
                      onClick={() => decide.mutate({ id: decision.id, action: entry.action })}
                      disabled={decide.isPending}
                    >
                      {entry.label}
                    </Btn>
                  ))}
                </div>
              </div>
            ))
          )}

          <Section label="指标" />
          <KV k="收敛" v={pct(metrics.convergence)} />
          <KV k="覆盖" v={pct(metrics.coverage)} />
          <KV k="已定" v={ratioPct(metrics.settled)} />
          <KV k="压力" v={num(metrics.pressure) ?? "—"} />
          <KV k="波动" v={pct(metrics.volatility)} />
          <KV k="稳定性" v={pctValue(metrics.convergence.stability)} />
          <KV k="未决问题 / 分歧" v={`${num(metrics.questions) ?? 0} / ${num(metrics.conflicts) ?? 0}`} />
          {metrics.rejected_patches > 0 ? (
            <div className="mc-meet-notice is-bad" style={{ margin: "8px 0 0" }}>
              有 {metrics.rejected_patches} 次补丁被拒（结构化不合法）。
            </div>
          ) : null}

          <div className="mc-meet-insp-actions">
            <Btn
              onClick={() => {
                void exportMarkdown();
              }}
            >
              导出 Markdown
            </Btn>
            <Btn
              onClick={() => handoff.mutate()}
              disabled={
                handoff.isPending ||
                (meeting.status !== "finished" && meeting.status !== "paused")
              }
            >
              交接成运行
            </Btn>
          </div>
        </aside>
      </div>

      {msgSheet ? (
        <Sheet
          title={msgSheet.speaker_name}
          sub={`T${msgSheet.turn} · seq ${msgSheet.seq} · ${clock(msgSheet.created_at)} · ${
            SPEAKER_LABEL[msgSheet.speaker_type]
          }`}
          onClose={() => setMsgSheet(null)}
          footer={
            <>
              <Btn
                onClick={() => {
                  setEvidenceId(msgSheet.id);
                  setMsgSheet(null);
                }}
              >
                证据包
              </Btn>
              {msgSheet.id === lastAgentId && msgSheet.superseded_by === null ? (
                <Btn
                  onClick={() =>
                    setRewrite({ id: msgSheet.id, content: msgSheet.content, note: "" })
                  }
                >
                  编辑并重说
                </Btn>
              ) : null}
              <Btn onClick={() => setMsgSheet(null)}>关闭</Btn>
            </>
          }
        >
          <div className="mc-meet-msg-body">
            <div className="mc-meet-msg-meta">
              <span>{msgSheet.role_key}</span>
              <span>{msgSheet.model_name ?? "—"}</span>
              <span>tokens {msgSheet.tokens_in + msgSheet.tokens_out}</span>
              <span>{msgSheet.latency_ms === null ? "—" : `${msgSheet.latency_ms}ms`}</span>
              {msgSheet.structured_ok ? null : <span>结构化补丁不合法</span>}
            </div>
            <pre className="mc-meet-msg-text">{msgSheet.content || "（空发言）"}</pre>

            {msgSheet.patch.decisions?.length ? (
              <div className="mc-meet-chips">
                {msgSheet.patch.decisions.map((entry, index) => (
                  <Chip tone="on" key={`${entry.op}-${entry.id ?? index}`}>
                    {entry.op} {entry.id ?? ""}
                  </Chip>
                ))}
              </div>
            ) : null}

            {msgSheet.addresses.length > 0 ? (
              <p className="mc-meet-sheet-note">@ {msgSheet.addresses.join(" · ")}</p>
            ) : null}
            {msgSheet.notes ? <p className="mc-meet-sheet-note">{msgSheet.notes}</p> : null}
            {msgSheet.error ? (
              <p className="mc-meet-sheet-note" style={{ color: "var(--mc-danger)" }}>
                {msgSheet.error}
              </p>
            ) : null}
          </div>
        </Sheet>
      ) : null}

      {evidenceId !== null ? (
        <Sheet
          title="证据包"
          sub={`message ${evidenceId} · 原始提示与输出`}
          onClose={() => setEvidenceId(null)}
          footer={<Btn onClick={() => setEvidenceId(null)}>关闭</Btn>}
        >
          <div className="mc-meet-msg-body">
            {evidenceQuery.isLoading ? <p className="mc-meet-sheet-note">读取中…</p> : null}
            {evidenceQuery.isError ? (
              <p className="mc-meet-sheet-note" style={{ color: "var(--mc-danger)" }}>
                {errorText(evidenceQuery.error)}
              </p>
            ) : null}
            {evidenceQuery.data ? (
              <>
                <div className="mc-meet-msg-meta">
                  <span>{evidenceQuery.data.role_key}</span>
                  <span>
                    {evidenceQuery.data.prompt.model ?? evidenceQuery.data.model_name ?? "—"}
                  </span>
                  <span>
                    prompt{" "}
                    {evidenceQuery.data.prompt.estimated_tokens ??
                      evidenceQuery.data.prompt_tokens_est ??
                      "—"}
                  </span>
                  <span>温度 {evidenceQuery.data.temperature}</span>
                  <span>{evidenceQuery.data.structured_ok ? "结构化通过" : "结构化不合法"}</span>
                </div>
                <p className="mc-meet-sheet-note">SYSTEM</p>
                <pre className="mc-meet-msg-text">{promptText(evidenceQuery.data.prompt.system)}</pre>
                <p className="mc-meet-sheet-note">USER</p>
                <pre className="mc-meet-msg-text">{promptText(evidenceQuery.data.prompt.user)}</pre>
                <p className="mc-meet-sheet-note">RAW OUTPUT</p>
                <pre className="mc-meet-msg-text">
                  {evidenceQuery.data.raw_output ?? "（没有原始输出）"}
                </pre>
                <p className="mc-meet-sheet-note">PATCH</p>
                <pre className="mc-meet-msg-text">
                  {JSON.stringify(evidenceQuery.data.patch, null, 2)}
                </pre>
              </>
            ) : null}
          </div>
        </Sheet>
      ) : null}

      {rewrite ? (
        <Sheet
          title="编辑并重说"
          sub={`message ${rewrite.id} · 覆盖这条发言并让后续重新收敛`}
          onClose={() => setRewrite(null)}
          footer={
            <>
              <Btn onClick={() => setRewrite(null)}>取消</Btn>
              <Btn
                primary
                onClick={() => rewriteMutation.mutate(rewrite)}
                disabled={rewriteMutation.isPending || rewrite.content.trim().length === 0}
              >
                重说
              </Btn>
            </>
          }
        >
          <div className="mc-meet-msg-body">
            <div className="mc-meet-form">
              <label className="mc-label" htmlFor="mc-meet-rewrite">
                新的发言内容
              </label>
              <textarea
                id="mc-meet-rewrite"
                className="mc-field"
                rows={8}
                value={rewrite.content}
                onChange={(event) =>
                  setRewrite((prev) => (prev ? { ...prev, content: event.target.value } : prev))
                }
              />
              <label className="mc-label" htmlFor="mc-meet-rewrite-note">
                额外要求（可选）
              </label>
              <input
                id="mc-meet-rewrite-note"
                className="mc-field"
                value={rewrite.note}
                onChange={(event) =>
                  setRewrite((prev) => (prev ? { ...prev, note: event.target.value } : prev))
                }
                placeholder="例如：更短、直接给结论"
              />
            </div>
          </div>
        </Sheet>
      ) : null}

      {finishMarkdown !== null ? (
        <Sheet
          title="组会已结束"
          sub={`${meeting.id} · 结论 Markdown`}
          onClose={() => setFinishMarkdown(null)}
          footer={
            <>
              <Btn onClick={() => setFinishMarkdown(null)}>关闭</Btn>
              <Btn
                primary
                onClick={() => download(`${meeting.id}.md`, finishMarkdown)}
              >
                下载 .md
              </Btn>
            </>
          }
        >
          <div className="mc-meet-msg-body">
            <pre className="mc-meet-msg-text">{finishMarkdown || "（后端没有返回 Markdown）"}</pre>
          </div>
        </Sheet>
      ) : null}
      {finishConfirm ? (
        <Sheet
          title="结束这场组会"
          sub={`${meeting.id} · 当前第 ${meeting.turns_used} 轮`}
          onClose={() => setFinishConfirm(false)}
          footer={
            <>
              <Btn onClick={() => setFinishConfirm(false)}>取消</Btn>
              <Btn
                primary
                onClick={() => {
                  setFinishConfirm(false);
                  finish.mutate();
                }}
                disabled={finish.isPending}
              >
                结束并生成结论
              </Btn>
            </>
          }
        >
          <div className="mc-meet-msg-body">
            <p className="mc-meet-msg-text">
              结束后不再产生新发言，后端会生成结论 Markdown；之后可以导出 .md，或把结论交接成运行。
            </p>
          </div>
        </Sheet>
      ) : null}
    </Shell>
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
