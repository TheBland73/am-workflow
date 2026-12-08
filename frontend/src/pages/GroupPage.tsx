import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { message } from "antd";
import { useLocation, useNavigate } from "react-router-dom";

import { api, subscribeRun } from "../api/client";
import type { GroupDetail, GroupTurn, MeetingIssue, StreamEvent } from "../api/types";
import type { RunStorage } from "../api/storage";
import { Empty } from "../ui/mac/kit";
import { Shell } from "../ui/mac/Shell";
import { DiscussionSection } from "./group/discussion";
import { PageFooter } from "./group/delivery";
import type { GateDecide } from "./group/gates";
import { GroupHeader, GroupMissingPage } from "./group/header";
import { ThinkingStrip } from "./group/monitor";
import type { StageActions } from "./group/pipeline";
import { IdeaSection, StageArea, StepBar } from "./group/pipeline";
import type { StageKey, Thinking } from "./group/shared";
import {
  buildStageRows,
  collectOpenGates,
  downloadMarkdown,
  errorText,
  gateKind,
  gateVerb,
  handoffState,
  MEETING_EVENTS,
  MEETING_STREAM_TYPES,
  POLL_MS,
  QUICK_KINDS,
  resolveCurrentStage,
  resolveShownKey,
  runFlags,
  SECTION_LABEL,
  sectionClass,
  STAGE_ARTIFACT,
} from "./group/shared";
import { TodoBar } from "./group/todo";
import "../ui/mac/group.css";

/**
 * 组会详情页：一次组会 = 一次 run，页面把它摊成一条流水线。
 *
 *   想法 → 讨论（聊天室 + 监视盘）→ 建设方案 → 多方评价 → 需求规格 →（后端会继续加段）
 *
 * 分段是**模块化切换**而不是纵向堆五张卡：顶上步骤条 + 一次只摊当前这段（本地 state，
 * 地址仍是 /group/:id，不新增路由）。其余段在下方留标题行、步骤条上带状态点与待处理数，
 * 用户随时知道「内容收起来了，不是被删了」。
 *
 * 数据走两个接口：`GET /group-meetings/{run_id}`（聚合快照，负责流水线 / 收敛 /
 * 工件 / 门）与 `GET /group-meetings/{run_id}/turns?since_seq=`（增量发言）。
 * 实时靠两条腿：run 事件流（SSE，任意相关事件到就增量重取一次）
 * + 8000ms 兜底轮询（SSE 被代理吞掉时补漏），`document.hidden` 时都停手。
 *
 * 页面只留数据订阅、选中态与装配；按域的展示与纯函数在 ./group/ 下，
 * 接口调用全部留在本层，子模块只接 props 与回调。
 */

/* ---------- 页面 ---------- */

export default function GroupPage() {
  const location = useLocation();
  const navigate = useNavigate();

  // App.tsx 按 pathname 直接分发，不在 <Route> 里，useParams 拿不到参数。
  // 段不占地址：一次只摊一段，但地址仍是 /group/:id，切段走本地 state。
  const runId = useMemo(
    () => /^\/group\/([^/]+)(?:\/[a-z]+)?\/?$/.exec(location.pathname)?.[1] ?? "",
    [location.pathname],
  );

  const [detail, setDetail] = useState<GroupDetail | null>(null);
  const [turns, setTurns] = useState<GroupTurn[]>([]);
  const [proposalBody, setProposalBody] = useState("");
  const [requirementBody, setRequirementBody] = useState("");
  /** 设计 / 任务 / 交付这三段的正文，键是段 key。 */
  const [stageBodies, setStageBodies] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState<Thinking | null>(null);
  /** 用户手动点开的段；空串＝跟着引擎走。 */
  const [pickedStage, setPickedStage] = useState<StageKey>("");
  /** 这条 run 在磁盘上的落点（存储根 / run 目录 / records 文件）。 */
  const [store, setStore] = useState<RunStorage | null>(null);
  const [preview, setPreview] = useState<{ name: string; body: string } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [handoffBusy, setHandoffBusy] = useState(false);
  const [messageApi, holder] = message.useMessage();

  /** 页面的滚动容器是 .gp-page 自己（不是 window），切段要它回到顶部。 */
  const pageRef = useRef<HTMLDivElement | null>(null);
  const seqRef = useRef(0);
  const loadingRef = useRef(false);
  const queuedRef = useRef(false);
  const loadRef = useRef<(reset?: boolean) => void>(() => {});
  const lastGateRef = useRef("");

  const mergeTurns = useCallback((incoming: GroupTurn[]) => {
    if (!incoming.length) return;
    setTurns((prev) => {
      const seen = new Map<number, GroupTurn>();
      for (const turn of prev) seen.set(turn.id, turn);
      for (const turn of incoming) seen.set(turn.id, turn);
      return Array.from(seen.values()).sort((a, b) => a.seq - b.seq);
    });
  }, []);

  const load = useCallback(
    async (reset = false) => {
      if (!runId) return;
      if (loadingRef.current) {
        queuedRef.current = true;
        return;
      }
      loadingRef.current = true;
      try {
        const snapshot = await api.groupDetail(runId);
        setDetail(snapshot);
        setError("");
        if (reset) {
          seqRef.current = 0;
          setTurns([]);
        }
        const collected: GroupTurn[] = [];
        // 一次最多翻 12 页（2400 条），够覆盖一场组会
        for (let page = 0; page < 12; page += 1) {
          const batch = await api.groupTurns(runId, seqRef.current, 200);
          collected.push(...batch.items);
          if (batch.items.length) {
            // 游标在 setState 之外推进：下一次轮询抢在渲染之前也不会重复拉
            seqRef.current = batch.items.reduce(
              (max, turn) => Math.max(max, turn.seq),
              seqRef.current,
            );
          }
          if (batch.items.length < 200) break;
        }
        mergeTurns(collected);
      } catch (err) {
        setError(errorText(err));
      } finally {
        setLoading(false);
        loadingRef.current = false;
        if (queuedRef.current) {
          queuedRef.current = false;
          window.setTimeout(() => loadRef.current(false), 80);
        }
      }
    },
    [runId, mergeTurns],
  );

  loadRef.current = (reset = false) => void load(reset);

  /* 首屏进入 / 切换 run：清空增量游标后整份重取 */
  useEffect(() => {
    setLoading(true);
    void load(true);
  }, [load]);

  /* 这条 run 在磁盘上的落点：进入页面取一次，发言增加时刷新（记录是边聊边写的） */
  useEffect(() => {
    let alive = true;
    void api
      .groupStorage(runId)
      .then((next) => alive && setStore(next))
      .catch(() => alive && setStore(null));
    return () => {
      alive = false;
    };
  }, [runId, turns.length]);

  const exportRecords = async () => {
    setExporting(true);
    try {
      const next = await api.exportRecords(runId);
      setStore(next);
      setPreview(null);
      messageApi.success("组会记录已写到 records/");
    } catch (exc) {
      messageApi.error((exc as Error).message || "导出失败");
    } finally {
      setExporting(false);
    }
  };

  const openRecord = async (name: string) => {
    try {
      const file = await api.readRecord(runId, name);
      setPreview({ name: file.name, body: file.content });
    } catch (exc) {
      messageApi.error((exc as Error).message || "读不到这个文件");
    }
  };

  /** 任务图已经落地、可以交给编排器了；已经交接过的 run 也留着入口去打开编排图。 */
  const { planId, canHandoff } = handoffState(detail);

  const handoff = async () => {
    setHandoffBusy(true);
    try {
      const res = await api.groupPlan(runId);
      if (!res.compiled) throw new Error(res.error || "编排图没编译出来");
      messageApi.success(
        `已生成编排图：${res.nodes ?? 0} 个节点 / ${res.edges ?? 0} 条连线（任务 ${res.task_count} 条）`,
      );
      await load(true);
      window.setTimeout(() => navigate(`/plans/${res.plan_id}`), 500);
    } catch (exc) {
      messageApi.error((exc as Error).message || "交接失败");
    } finally {
      setHandoffBusy(false);
    }
  };

  const status = detail?.run.status ?? "pending";
  const { live, halted } = runFlags(status);
  /** 详情到手之前不建流：此时 status 还是占位 pending。 */
  const ready = detail !== null;

  /* 实时主路径：run 事件流，相关事件到就增量拉一次 */
  useEffect(() => {
    if (!runId || !ready || !live || halted) return undefined;
    const stop = subscribeRun(
      runId,
      (event: StreamEvent) => {
        if (event.type === "meeting_thinking") {
          // 心跳只更新状态条，不触发重拉：每 2 秒一次，重拉会把接口打满
          const data = (event.payload ?? {}) as Record<string, unknown>;
          setThinking({
            speaker: String(data.speaker ?? "组员"),
            call: String(data.call ?? ""),
            phase: String(data.phase ?? ""),
            round: Number(data.round ?? 0),
            elapsed_s: Number(data.elapsed_s ?? 0),
            at: Date.now(),
          });
          return;
        }
        if (event.type === "meeting_turn_started" || event.type === "meeting_turn_finished"
          || event.type === "meeting_finished") {
          setThinking(null);
        }
        if (!MEETING_EVENTS.has(event.type)) return;
        if (document.hidden) {
          queuedRef.current = true;
          return;
        }
        loadRef.current(false);
      },
      seqRef.current,
      MEETING_STREAM_TYPES,
    );
    return stop;
  }, [runId, ready, live, halted]);

  /* 心跳断流 6 秒就撤掉状态条：模型已经返回或调用已经断了，别让人盯着假的"正在思考" */
  useEffect(() => {
    if (!thinking) return undefined;
    const timer = window.setTimeout(() => setThinking(null), 6000);
    return () => window.clearTimeout(timer);
  }, [thinking]);

  /* 兜底轮询：SSE 不可用时补漏；页面切到后台就停手。
     waiting_human 也要继续轮询：模型自动裁决、别的页面处理门都不会经过本页的点击，
     停掉轮询会让一扇已被裁决的门永远留在界面上。 */
  useEffect(() => {
    if (!runId || !ready || !live) return undefined;
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      loadRef.current(false);
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [runId, ready, live]);

  const proposalArtifact = detail?.artifacts.find((item) => item.kind === "proposal") ?? null;
  const requirementArtifact = detail?.artifacts.find((item) => item.kind === "requirement") ?? null;

  /* 方案正文走工件口径，updated_at 变化重取 */
  useEffect(() => {
    if (!runId || !proposalArtifact) return;
    let alive = true;
    api
      .getArtifact(runId, "proposal")
      .then((res) => {
        if (alive) setProposalBody(res.body ?? "");
      })
      .catch(() => {
        if (alive) setProposalBody("");
      });
    return () => {
      alive = false;
    };
  }, [runId, proposalArtifact?.updated_at, proposalArtifact]);

  /* 需求正文：聚合接口给 null 时用工件兜底 */
  useEffect(() => {
    const inline = (detail?.requirement?.content ?? "").trim();
    if (inline) {
      setRequirementBody(inline);
      return;
    }
    if (!runId || !requirementArtifact) return;
    let alive = true;
    api
      .getArtifact(runId, "requirement")
      .then((res) => {
        if (alive) setRequirementBody(res.body ?? "");
      })
      .catch(() => {
        if (alive) setRequirementBody("");
      });
    return () => {
      alive = false;
    };
  }, [runId, detail?.requirement?.content, requirementArtifact]);

  /* 设计 / 任务 / 交付这几段也各有工件，取出来按 Markdown 摊开 */
  const stageArtifactAt = useMemo(() => {
    const map: Record<string, string | undefined> = {};
    for (const [stage, kind] of Object.entries(STAGE_ARTIFACT)) {
      map[stage] = detail?.artifacts.find((item) => item.kind === kind)?.updated_at;
    }
    return map;
  }, [detail?.artifacts]);

  useEffect(() => {
    if (!runId) return;
    let alive = true;
    const wanted = Object.entries(STAGE_ARTIFACT).filter(([stage]) => stageArtifactAt[stage]);
    if (!wanted.length) {
      setStageBodies({});
      return;
    }
    void Promise.all(
      wanted.map(async ([stage, kind]) => {
        try {
          const res = await api.getArtifact(runId, kind);
          return [stage, res.body ?? ""] as const;
        } catch {
          return [stage, ""] as const;
        }
      }),
    ).then((rows) => {
      if (alive) setStageBodies(Object.fromEntries(rows));
    });
    return () => {
      alive = false;
    };
  }, [runId, stageArtifactAt]);

  /**
   * 待处理确认点 = `detail.gates` ∪ `detail.meeting.checkpoints`，按 id 去重。
   * 合并时会议侧的条目（带 payload / kind）优先，工件型门仍来自 gates。
   */
  const openGates = useMemo(
    () => collectOpenGates(detail),
    [detail?.gates, detail?.meeting?.checkpoints],
  );

  /* 新来一项待办时递一句提示，避免用户在下拉着看消息时错过 */
  useEffect(() => {
    const signature = openGates.map((gate) => gate.id).join(",");
    if (signature && signature !== lastGateRef.current && lastGateRef.current) {
      messageApi.info(`来了新确认点：${gateVerb(openGates[0])}`);
    }
    lastGateRef.current = signature;
  }, [openGates, messageApi]);

  /* ---------- 分段：数据驱动 + 本地切换 ---------- */

  /* 换一场组会：回到「跟引擎走」，别把上一场点开的分段带过来 */
  useEffect(() => {
    setPickedStage("");
  }, [runId]);

  /** 后端没给 stages（老快照 / 刚建）时退成五段空壳，页面不至于一片空白。 */
  const stageRows = useMemo(() => buildStageRows(detail?.stages ?? []), [detail?.stages]);

  /** 引擎当前在哪一段：只用于步骤条高亮与「默认摊开哪一段」。 */
  const currentStage: StageKey = useMemo(
    () => resolveCurrentStage(detail?.stage, stageRows, proposalBody, requirementBody),
    [detail?.stage, proposalBody, requirementBody, stageRows],
  );

  /** 点过步骤条就听用户的；没点过就跟着引擎走（后端加段也自动生效）。 */
  const shownKey = useMemo(
    () => resolveShownKey(pickedStage, stageRows, currentStage),
    [pickedStage, stageRows, currentStage],
  );

  const labelOf = (key: StageKey) =>
    stageRows.find((row) => row.key === key)?.label ?? SECTION_LABEL[key] ?? key;

  /** 切段：换面板 + 回到顶部。停在上一次的滚动位置会让人以为页面跳飞了。 */
  const selectStage = useCallback((key: StageKey) => {
    setPickedStage(key);
    const node = pageRef.current;
    if (node) node.scrollTo({ top: 0, behavior: "auto" });
    else window.scrollTo({ top: 0 });
  }, []);

  const act = async (work: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    try {
      await work();
      if (done) messageApi.success(done);
      await load(false);
    } catch (err) {
      messageApi.error(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const quickGates = openGates.filter((gate) => QUICK_KINDS.has(gateKind(gate)));

  const quickConfirm = async () => {
    if (!quickGates.length) return;
    setBusy(true);
    try {
      for (const gate of quickGates) {
        await api.decideGate(gate.id, "approve", { feedback: "", data: {} });
      }
      messageApi.success(`已确认 ${quickGates.length} 项，组会继续往下走`);
      await load(false);
    } catch (err) {
      messageApi.error(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const removeGroup = async () => {
    const ok = window.confirm(
      "删除这场组会？\n\n会议记录、发言、确认点与产出工件都会一起删掉；由它生成的计划会保留。",
    );
    if (!ok) return;
    setBusy(true);
    try {
      await api.deleteGroupMeeting(runId);
      navigate("/group");
    } catch (err) {
      messageApi.error(errorText(err));
      setBusy(false);
    }
  };

  const meetingId = detail?.meeting?.meeting.id ?? detail?.meetings?.[0]?.id ?? null;

  const intervene = async (text: string) => {
    if (!meetingId) throw new Error("组会还没开场，暂时不能插话");
    await api.intervene(runId, meetingId, text);
  };

  const continueMeeting = () =>
    act(async () => {
      if (!meetingId) throw new Error("组会还没开场");
      await api.intervene(runId, meetingId, "请主持人继续推进组会");
    }, "已请主持人继续");

  const patchIssue = (issue: MeetingIssue, accepted: boolean) =>
    act(async () => {
      if (!meetingId) throw new Error("组会还没开场");
      await api.patchIssue(runId, meetingId, issue.id, accepted);
    }, accepted ? "已采纳这条意见" : "已驳回这条意见");

  const copyRequirement = async () => {
    const body = requirementBody.trim();
    if (!body) return;
    try {
      await navigator.clipboard.writeText(body);
      messageApi.success("需求规格已复制");
    } catch (err) {
      messageApi.error(errorText(err));
    }
  };

  const downloadRequirement = () =>
    downloadMarkdown(`requirement-${runId.slice(0, 6)}.md`, requirementBody.trim());

  /**
   * 工件型门的判定动作留在页面层：子模块只负责画卡，接口与重取都在这里。
   */
  const decideArtifactGate: GateDecide = async (gate, action, feedback) => {
    await api.decideGate(gate.id, action, {
      feedback,
      // 驳回要回哪一段：优先用后端在门上回填的 reject_target
      target_node: action === "reject" ? gate.reject_target ?? undefined : undefined,
    });
  };

  /** 各段的门用同一组动作：判定后重取快照、改名单跳运行页、子模块不碰接口。 */
  const gateActions: StageActions = {
    onGatesDone: () => void load(false),
    onEditRoster: () => navigate(`/runs/${runId}`),
    onDecideGate: decideArtifactGate,
  };

  if (!runId) return <GroupMissingPage holder={holder} />;

  /** 当前段在跑吗：stages 里对应项是 active，就说明引擎正在这一段干活。 */
  const stageActive = stageRows.some((row) => row.key === currentStage && row.state === "active");

  return (
    <Shell>
      <div className="gp-page" ref={pageRef}>
      {holder}
      <GroupHeader
        detail={detail} status={status} live={live} halted={halted}
        openGates={openGates} turns={turns.length} busy={busy}
        onBack={() => navigate("/group")} onRefresh={() => void load(true)} onRemove={() => void removeGroup()}
      />

      {error ? <div className="gp-error">{error}</div> : null}

      {!detail && loading ? (
        <Empty icon="clock" title="读取组会中…" hint="首次加载会顺带把已发生的发言全部取回。" />
      ) : null}

      {detail ? (
        <>
          <StepBar rows={stageRows} shownKey={shownKey} gates={openGates} onSelect={selectStage} />

          {/* 这一段正在发生什么：心跳优先，其次看引擎给的段落状态 */}
          <ThinkingStrip
            thinking={thinking} stageActive={stageActive}
            halted={halted} stageLabel={labelOf(currentStage)}
          />

          <TodoBar
            gates={openGates}
            quickCount={quickGates.length}
            busy={busy}
            onQuickConfirm={() => void quickConfirm()}
            onSelect={selectStage}
            labelOf={labelOf}
          />

          <IdeaSection
            detail={detail}
            shown={shownKey === "idea"}
            className={sectionClass(shownKey, "idea")}
            label={labelOf("idea")}
          />

          <DiscussionSection
            detail={detail}
            turns={turns}
            live={live}
            halted={halted}
            busy={busy}
            gates={openGates}
            shown={shownKey === "discuss"}
            className={sectionClass(shownKey, "discuss")}
            labelOf={labelOf}
            onIntervene={intervene}
            onContinue={() => void continueMeeting()}
            onSelectStage={selectStage}
            onGatesDone={gateActions.onGatesDone}
            onEditRoster={gateActions.onEditRoster}
            onDecideGate={gateActions.onDecideGate}
          />

          <StageArea
            detail={detail}
            stageRows={stageRows}
            stageBodies={stageBodies}
            shownKey={shownKey}
            proposalBody={proposalBody}
            requirementBody={requirementBody}
            gates={openGates}
            actions={gateActions}
            onSelectStage={selectStage}
            onCopy={() => void copyRequirement()}
            onDownload={downloadRequirement}
            onPatchIssue={patchIssue}
          />

          <PageFooter
            canHandoff={canHandoff}
            planId={planId}
            handoffBusy={handoffBusy}
            store={store}
            preview={preview}
            exporting={exporting}
            convergence={detail.convergence}
            onOpenPlan={() => navigate(`/plans/${planId}`)}
            onHandoff={() => void handoff()}
            onExport={() => void exportRecords()}
            onReveal={() => void api.revealPath(store?.dir).catch(() => undefined)}
            onOpenRecord={(name) => void openRecord(name)}
            onClosePreview={() => setPreview(null)}
          />
        </>
      ) : null}
      </div>
    </Shell>
  );
}
