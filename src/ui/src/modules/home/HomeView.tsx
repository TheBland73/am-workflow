import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ModuleSurfaceProps } from "../../core/registry";
import type { RunsList } from "../../../../shared/app-contract";
import type { EnvironmentSnapshot } from "../../../../shared/environment-contract";
import type { RunsSourceSnapshot } from "../../../../shared/runs-source-contract";
import type { SupervisorNotice, SupervisorSnapshot } from "../../../../shared/supervisor-contract";
import { Badge, Button, Callout, EmptyState, Section } from "../../shared/ui";
import type { BadgeTone } from "../../shared/ui";
import { createHomeApi, describeFailure } from "./api";
import type { HomeApi } from "./api";
import {
  ENVIRONMENT_READINESS_LABEL,
  ENVIRONMENT_READINESS_TONE,
  HOME_CHECK_POLL_MS,
  HOME_CLOCK_TICK_MS,
  NOTICE_KIND_LABEL,
  PROCESS_STATE_LABEL,
  RUN_STATUS_LABEL,
  RUN_STATUS_TONE,
  ATTRIBUTION_LABEL,
  capabilityLine,
  describeRunTime,
  deriveEnvironmentSummary,
  formatClock,
  formatDateTime,
  resolveNoticeActions,
  sortRuns,
  summarizeAttention,
} from "./model";
import type { EnvironmentFreshness } from "./model";
import "./home.css";

/** Keep in sync with the settings module's broadcast; AppShell listens for it to reload capabilities. */
const CAPABILITIES_CHANGED_EVENT = "se:capabilities-changed";

const START_LOCATION = { moduleId: "app-start", viewId: "new" } as const;
const SETTINGS_LOCATION = { moduleId: "app-settings", viewId: "preferences" } as const;

const FRESHNESS_LABEL: Record<EnvironmentFreshness, string> = {
  unchecked: "尚未检查",
  checking: "正在检查",
  fresh: "结果有效",
  stale: "结果已过时",
};

const FRESHNESS_TONE: Record<EnvironmentFreshness, BadgeTone> = {
  unchecked: "neutral",
  checking: "accent",
  fresh: "success",
  stale: "warning",
};

const PROCESS_TONE: Record<SupervisorSnapshot["records"][number]["processState"], BadgeTone> = {
  starting: "accent",
  alive: "accent",
  stopping: "warning",
  exited: "neutral",
  termination_failed: "danger",
};

export interface HomeViewProps extends ModuleSurfaceProps {
  /** Test seam: inject a fake client; production always talks to the host HTTP API. */
  readonly api?: HomeApi;
}

interface ActionState {
  readonly key: string;
  readonly action: "resume" | "stop";
}

interface ActionMessage {
  readonly tone: "success" | "warning" | "error";
  readonly text: string;
}

function noticeKey(notice: SupervisorNotice): string {
  return `${notice.kind}:${notice.supervisionId}:${notice.runId ?? ""}`;
}

export default function HomeView({ context, api }: HomeViewProps) {
  const client = useMemo(() => api ?? createHomeApi(), [api]);

  const [nowMs, setNowMs] = useState(() => Date.now());
  const [lastRefreshedAt, setLastRefreshedAt] = useState<number | null>(null);
  const mountedRef = useRef(true);

  /* ------------------------------- Runs list ------------------------------- */
  const [runs, setRuns] = useState<RunsList | null>(null);
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsError, setRunsError] = useState<string | null>(null);
  const runsRequest = useRef(0);
  const [runsSource, setRunsSource] = useState<RunsSourceSnapshot | null>(null);
  const [runsSourceLoading, setRunsSourceLoading] = useState(true);
  const [runsSourceError, setRunsSourceError] = useState<string | null>(null);
  const [runsSourceBusy, setRunsSourceBusy] = useState<string | null>(null);
  const runsSourceRequest = useRef(0);

  /* ------------------------------ Environment ------------------------------ */
  const [env, setEnv] = useState<EnvironmentSnapshot | null>(null);
  const [envLoading, setEnvLoading] = useState(true);
  const [envBusy, setEnvBusy] = useState(false);
  const [envError, setEnvError] = useState<string | null>(null);
  const envRequest = useRef(0);
  /** Bumped after every poll that still sees "checking" so the timer re-arms even if the host returns an equal snapshot. */
  const [envPollTick, setEnvPollTick] = useState(0);

  /* ------------------------- Supervisor + recovery ------------------------- */
  const [supervisor, setSupervisor] = useState<SupervisorSnapshot | null>(null);
  const [supervisorLoaded, setSupervisorLoaded] = useState(false);
  const [supervisorLoading, setSupervisorLoading] = useState(true);
  const [supervisorError, setSupervisorError] = useState<string | null>(null);
  const supervisorRequest = useRef(0);
  const [actionState, setActionState] = useState<ActionState | null>(null);
  const [actionMessage, setActionMessage] = useState<ActionMessage | null>(null);
  /**
   * Notices the user closed in this page session. Deliberately component state only:
   * a restart shows the same persistent supervisor notices again, and the records stay visible.
   */
  const [dismissedNotices, setDismissedNotices] = useState<ReadonlySet<string>>(() => new Set());

  const loadRuns = useCallback(async () => {
    const token = ++runsRequest.current;
    setRunsLoading(true);
    setRunsError(null);
    try {
      const data = await client.runs();
      if (token !== runsRequest.current) return;
      setRuns(data);
      setLastRefreshedAt(Date.now());
    } catch (error) {
      if (token !== runsRequest.current) return;
      setRunsError(describeFailure(error, "运行记录没有取回，请稍后重试。"));
    } finally {
      if (token === runsRequest.current) setRunsLoading(false);
    }
  }, [client]);

  const loadRunsSource = useCallback(async () => {
    const token = ++runsSourceRequest.current;
    setRunsSourceLoading(true);
    setRunsSourceError(null);
    try {
      const data = await client.runsSource();
      if (token !== runsSourceRequest.current) return;
      setRunsSource(data);
    } catch (error) {
      if (token !== runsSourceRequest.current) return;
      setRunsSourceError(describeFailure(error, "运行记录来源没有取回，请稍后重试。"));
    } finally {
      if (token === runsSourceRequest.current) setRunsSourceLoading(false);
    }
  }, [client]);

  const commitRunsSource = useCallback(async (
    key: string,
    operation: () => Promise<RunsSourceSnapshot>,
  ) => {
    ++runsSourceRequest.current;
    setRunsSourceBusy(key);
    setRunsSourceError(null);
    try {
      const snapshot = await operation();
      if (!mountedRef.current) return;
      setRunsSource(snapshot);
      setRuns(null);
      setRunsError(null);
      await loadRuns();
    } catch (error) {
      if (mountedRef.current) {
        setRunsSourceError(describeFailure(error, "运行记录来源没有切换，请稍后重试。"));
      }
    } finally {
      if (mountedRef.current) setRunsSourceBusy(null);
    }
  }, [loadRuns]);

  const chooseRunsSource = useCallback(async () => {
    const pickFolder = (window as unknown as {
      readonly seDesktop?: { readonly pickFolder?: () => Promise<unknown> };
    }).seDesktop?.pickFolder;
    if (typeof pickFolder !== "function") {
      setRunsSourceError("当前页面没有接入桌面目录选择器，请在 SE 桌面应用中选择目录。");
      return;
    }
    let picked: unknown;
    try {
      picked = await pickFolder();
    } catch (error) {
      if (mountedRef.current) {
        setRunsSourceError(describeFailure(error, "目录选择器没有打开，请稍后重试。"));
      }
      return;
    }
    if (picked === null || picked === undefined) return;
    if (typeof picked !== "string" || picked.trim() === "") {
      setRunsSourceError("目录选择器没有返回有效的目录，请重新选择。");
      return;
    }
    await commitRunsSource("choose", () => client.selectRunsSource(picked));
  }, [client, commitRunsSource]);

  const restoreDefaultSource = useCallback(() => {
    void commitRunsSource("reset", () => client.resetRunsSource());
  }, [client, commitRunsSource]);

  const chooseRecentSource = useCallback((path: string, index: number) => {
    void commitRunsSource(`recent:${index}`, () => client.selectRunsSource(path));
  }, [client, commitRunsSource]);

  const loadEnvironment = useCallback(async () => {
    const token = ++envRequest.current;
    setEnvLoading(true);
    setEnvError(null);
    try {
      const data = await client.environment();
      if (token !== envRequest.current) return;
      setEnv(data);
      setNowMs(Date.now());
      setLastRefreshedAt(Date.now());
      if (data.state !== "checking") setEnvBusy(false);
    } catch (error) {
      if (token !== envRequest.current) return;
      setEnvError(describeFailure(error, "环境状态没有取回，请稍后重试。"));
    } finally {
      if (token === envRequest.current) setEnvLoading(false);
    }
  }, [client]);

  const loadSupervisor = useCallback(async () => {
    const token = ++supervisorRequest.current;
    setSupervisorLoading(true);
    setSupervisorError(null);
    try {
      const data = await client.supervisor();
      if (token !== supervisorRequest.current) return;
      setSupervisor(data);
      setSupervisorLoaded(true);
      setLastRefreshedAt(Date.now());
    } catch (error) {
      if (token !== supervisorRequest.current) return;
      setSupervisorError(describeFailure(error, "后台任务状态没有取回，请稍后重试。"));
    } finally {
      if (token === supervisorRequest.current) setSupervisorLoading(false);
    }
  }, [client]);

  /** One poll step while the host reports a running environment check. */
  const pollEnvironment = useCallback(async (token: number) => {
    try {
      const next = await client.environment();
      if (token !== envRequest.current) return;
      setEnv(next);
      setNowMs(Date.now());
      setLastRefreshedAt(Date.now());
      if (next.state !== "checking") {
        setEnvBusy(false);
        window.dispatchEvent(new CustomEvent(CAPABILITIES_CHANGED_EVENT));
      } else {
        setEnvPollTick((tick) => tick + 1);
      }
    } catch (error) {
      if (token !== envRequest.current) return;
      setEnv(null);
      setEnvBusy(false);
      setEnvError(`${describeFailure(error, "环境状态没有取回。")} 本次检查结果没有取回，请重新检查。`);
    }
  }, [client]);

  // Poll only while the displayed snapshot is genuinely "checking"; each new snapshot re-arms the timer.
  useEffect(() => {
    if (env === null || env.state !== "checking") return;
    const token = envRequest.current;
    const timer = setTimeout(() => {
      void pollEnvironment(token);
    }, HOME_CHECK_POLL_MS);
    return () => clearTimeout(timer);
  }, [env, envPollTick, pollEnvironment]);

  // Keep freshness honest on a page that stays open past the 30 minute boundary.
  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), HOME_CLOCK_TICK_MS);
    return () => clearInterval(timer);
  }, []);

  // Initial load: refresh all three regions independently so one failure never blanks the others.
  useEffect(() => {
    mountedRef.current = true;
    void loadRuns();
    void loadRunsSource();
    void loadEnvironment();
    void loadSupervisor();
    return () => {
      mountedRef.current = false;
      runsRequest.current += 1;
      runsSourceRequest.current += 1;
      envRequest.current += 1;
      supervisorRequest.current += 1;
    };
  }, [loadRuns, loadRunsSource, loadEnvironment, loadSupervisor]);

  const handleCheck = useCallback(async () => {
    const token = ++envRequest.current;
    setEnvError(null);
    setEnvBusy(true);
    try {
      const next = await client.checkEnvironment();
      if (token !== envRequest.current) return;
      setEnv(next);
      setNowMs(Date.now());
      setLastRefreshedAt(Date.now());
      if (next.state !== "checking") {
        setEnvBusy(false);
        window.dispatchEvent(new CustomEvent(CAPABILITIES_CHANGED_EVENT));
      }
    } catch (error) {
      if (token !== envRequest.current) return;
      setEnvBusy(false);
      setEnvError(describeFailure(error, "环境检查没有启动，请稍后重试。"));
    }
  }, [client]);

  const handleResume = useCallback(async (notice: SupervisorNotice, key: string) => {
    if (notice.runId === null) return;
    setActionState({ key, action: "resume" });
    setActionMessage(null);
    try {
      const result = await client.resume(notice.runId);
      if (!mountedRef.current) return;
      setActionMessage({
        tone: "success",
        text: result.detail.trim() === "" ? `已继续运行 ${result.runId}。` : `已继续运行 ${result.runId}。${result.detail}`,
      });
      await Promise.allSettled([loadSupervisor(), loadRuns()]);
    } catch (error) {
      if (!mountedRef.current) return;
      setActionMessage({ tone: "error", text: `继续运行没有成功：${describeFailure(error, "请稍后重试。")}` });
    } finally {
      if (mountedRef.current) setActionState(null);
    }
  }, [client, loadRuns, loadSupervisor]);

  const handleStop = useCallback(async (notice: SupervisorNotice, key: string) => {
    setActionState({ key, action: "stop" });
    setActionMessage(null);
    try {
      const result = await client.stop(notice.supervisionId, false);
      if (!mountedRef.current) return;
      setActionMessage(
        result.confirmed
          ? { tone: "success", text: `已停止进程 ${result.supervision.supervisionId}，并确认它已退出。` }
          : { tone: "warning", text: `已向进程 ${result.supervision.supervisionId} 发送停止请求，但还没有确认它已退出；请稍后刷新查看。` },
      );
      await Promise.allSettled([loadSupervisor(), loadRuns()]);
    } catch (error) {
      if (!mountedRef.current) return;
      setActionMessage({ tone: "error", text: `停止进程没有成功：${describeFailure(error, "请稍后重试。")}` });
    } finally {
      if (mountedRef.current) setActionState(null);
    }
  }, [client, loadRuns, loadSupervisor]);

  const refreshAll = useCallback(() => {
    setNowMs(Date.now());
    void Promise.allSettled([loadRuns(), loadRunsSource(), loadEnvironment(), loadSupervisor()]);
  }, [loadRuns, loadRunsSource, loadEnvironment, loadSupervisor]);

  const sortedRuns = useMemo(() => (runs === null ? [] : sortRuns(runs.runs)), [runs]);
  const attention = useMemo(() => summarizeAttention(runs?.runs ?? []), [runs]);
  const envSummary = useMemo(() => (env === null ? null : deriveEnvironmentSummary(env, nowMs)), [env, nowMs]);
  const visibleNotices = useMemo(
    () => (supervisor === null ? [] : supervisor.notices.filter((notice) => !dismissedNotices.has(noticeKey(notice)))),
    [supervisor, dismissedNotices],
  );

  const refreshing = runsLoading || runsSourceLoading || envLoading || supervisorLoading;
  const envChecking = envBusy || env?.state === "checking";
  const envButtonLabel = "检查环境";
  const dismissNotice = useCallback((key: string) => {
    setDismissedNotices((previous) => {
      const next = new Set(previous);
      next.add(key);
      return next;
    });
  }, []);

  return (
    <div className="se-home" data-testid="home-page">
      <header className="se-home__hero">
        <div className="se-home__hero-copy">
          <span className="se-home__eyebrow">HOME / 本机工作台</span>
          <h1>首页</h1>
          <p>这里汇总这台机器上的运行记录、环境状态和仍在后台的任务。信息全部来自本机服务，你可以直接查看详情、重新检查环境，或处理需要你决定的提醒。</p>
        </div>
        <div className="se-home__hero-actions">
          <div className="se-home__cta">
            <Button variant="primary" onClick={() => context.navigate(START_LOCATION)} data-testid="home-new-run">新建运行</Button>
            {envSummary?.freshness === "fresh" && envSummary.readiness === "blocked" ? (
              <span className="se-home__cta-note" data-testid="home-new-run-note">
                环境有 {envSummary.blocked} 项阻断，建议先处理再开始。
                <a className="se-home__inline-link" href="#home-environment">查看检查入口</a>
              </span>
            ) : null}
            {envSummary?.freshness === "stale" ? (
              <span className="se-home__cta-note" data-testid="home-new-run-note">
                环境结果已过时，当前是否可开始待确认。
                <a className="se-home__inline-link" href="#home-environment">去检查环境</a>
              </span>
            ) : null}
          </div>
          <span className="se-home__refreshed" data-testid="home-last-refreshed">最近刷新：{formatClock(lastRefreshedAt)}</span>
          <Button
            variant="secondary"
            iconBefore="↻"
            loading={refreshing || runsSourceBusy !== null}
            loadingText={runsSourceBusy !== null ? "切换中…" : "刷新中…"}
            disabled={runsSourceBusy !== null}
            onClick={refreshAll}
          >
            刷新
          </Button>
        </div>
      </header>

      <div className="se-home__stack">
        <Section
          id="home-runs"
          className="se-home__runs"
          title="运行记录"
          description="按最后活动时间从新到旧排列；时间缺失或无法解析的记录排在末尾，不猜测时间。"
          actions={runs !== null ? <Badge tone="neutral">{sortedRuns.length} 条记录</Badge> : undefined}
          data-testid="home-runs"
        >
          <div className="se-home__source" data-testid="home-runs-source">
            <div className="se-home__source-info">
              <div className="se-home__source-heading">
                <span className="se-home__source-label">当前记录目录</span>
                {runsSource !== null ? (
                  <Badge tone={runsSource.isDefault ? "neutral" : "accent"} data-testid="home-runs-source-kind">
                    {runsSource.isDefault ? "默认运行目录" : "已选目录"}
                  </Badge>
                ) : null}
              </div>
              {runsSource !== null ? (
                <code className="se-home__source-path" title={runsSource.currentPath} data-testid="home-runs-source-path">
                  {runsSource.currentPath}
                </code>
              ) : runsSourceLoading ? (
                <p className="se-home__source-hint" role="status">正在读取记录目录…</p>
              ) : (
                <p className="se-home__source-hint">记录目录信息尚未读取。</p>
              )}
              <p className="se-home__source-hint">可以选择项目目录（自动读取其中的 runs），也可以直接选择运行记录目录。</p>
            </div>
            <div className="se-home__source-actions">
              <Button
                size="sm"
                variant="secondary"
                loading={runsSourceBusy === "choose"}
                loadingText="正在读取…"
                disabled={runsSourceBusy !== null}
                onClick={() => void chooseRunsSource()}
                data-testid="home-runs-source-choose"
              >
                选择目录…
              </Button>
              {runsSource !== null && !runsSource.isDefault ? (
                <Button
                  size="sm"
                  variant="quiet"
                  loading={runsSourceBusy === "reset"}
                  loadingText="正在恢复…"
                  disabled={runsSourceBusy !== null}
                  onClick={restoreDefaultSource}
                  data-testid="home-runs-source-reset"
                >
                  恢复默认
                </Button>
              ) : null}
            </div>
            {runsSourceError !== null ? (
              <p className="se-home__source-error" role="alert" data-testid="home-runs-source-error">{runsSourceError}</p>
            ) : null}
            {runsSource !== null && runsSource.notice !== null ? (
              <p className="se-home__source-notice" role="status" data-testid="home-runs-source-notice">{runsSource.notice}</p>
            ) : null}
            {runsSource !== null && runsSource.recentPaths.length > 0 ? (
              <div className="se-home__source-recent">
                <span className="se-home__source-recent-label">最近目录</span>
                <div className="se-home__source-recent-list">
                  {runsSource.recentPaths.map((path, index) => (
                    <button
                      key={path}
                      type="button"
                      className="se-home__source-chip"
                      title={path}
                      disabled={runsSourceBusy !== null}
                      aria-busy={runsSourceBusy === `recent:${index}` || undefined}
                      onClick={() => chooseRecentSource(path, index)}
                      data-testid="home-runs-source-recent"
                    >
                      {path}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
          </div>

          {runsError !== null ? (
            <Callout
              tone="error"
              title="运行记录没有取回"
              data-testid="home-runs-error"
              action={<Button size="sm" variant="secondary" onClick={() => void loadRuns()}>重试</Button>}
            >
              {runsError}
            </Callout>
          ) : null}

          {runs === null && runsLoading ? (
            <p className="se-home__loading" role="status">正在读取运行记录…</p>
          ) : null}

          {runs !== null && sortedRuns.length === 0 ? (
            <EmptyState
              compact
              title={runsSource !== null && !runsSource.isDefault ? "这个目录里还没有运行记录" : "还没有运行记录"}
              description={runsSource !== null && !runsSource.isDefault
                ? "当前目录没有可显示的运行记录。请选择包含记录的项目或 runs 目录，也可以恢复默认目录。"
                : "开始一次新的运行后，它的状态和入口会出现在这里。"}
              action={runsSource !== null && !runsSource.isDefault
                ? <Button disabled={runsSourceBusy !== null} onClick={restoreDefaultSource}>恢复默认目录</Button>
                : <Button onClick={() => context.navigate(START_LOCATION)}>前往新建运行</Button>}
              data-testid="home-runs-empty"
            />
          ) : null}

          {runs !== null && sortedRuns.length > 0 ? (
            <ul className="se-home__run-list" aria-label="运行记录">
              {sortedRuns.map((run) => {
                const note = describeRunTime(run.updatedAt);
                return (
                  <li key={run.runId} className="se-home__run-row" data-testid="home-run-row" data-run-id={run.runId} data-status={run.status}>
                    <div className="se-home__run-main">
                      <div className="se-home__run-id-row">
                        <code className="se-home__run-id">{run.runId}</code>
                        <Badge tone={RUN_STATUS_TONE[run.status]} data-testid="home-run-status">{RUN_STATUS_LABEL[run.status]}</Badge>
            {run.pending && run.status !== "needs_human" ? <Badge tone="warning">等待人工处理</Badge> : null}
                      </div>
                      <span className="se-home__run-project">{run.projectName}</span>
                    </div>
                    <span className="se-home__run-time" data-time-kind={note.kind} data-testid="home-run-time">{note.text}</span>
                    <Button
                      variant="quiet"
                      size="sm"
                      onClick={() => context.navigate({ moduleId: "run-overview", viewId: "run-overview.overview", runId: run.runId })}
                    >
                      查看详情
                    </Button>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </Section>

        <Section
          id="home-attention"
          className="se-home__attention"
          title="需要我处理"
        description="只依据本机服务给出的运行状态与待处理标记汇总，包含任务、工单或评估中等待人工处理的记录；状态不明且没有待处理标记的，只提示进入运行查看，不猜测数量。"
          actions={
            runs !== null ? (
              <Badge tone={attention.waiting.length > 0 ? "danger" : attention.uncertain.length > 0 ? "warning" : "neutral"} data-testid="home-attention-count">
                {attention.waiting.length} 项待处理{attention.uncertain.length > 0 ? ` · ${attention.uncertain.length} 项待确认` : ""}
              </Badge>
            ) : undefined
          }
          data-testid="home-attention"
        >
          {runs === null && runsLoading ? (
            <p className="se-home__loading" role="status">正在汇总需要你处理的事项…</p>
          ) : null}

          {runs === null && !runsLoading ? (
            <p className="se-home__quiet" data-testid="home-attention-unknown">运行记录没有取回，暂时无法汇总需要你处理的事项；请先重试读取运行记录。</p>
          ) : null}

          {runs !== null ? (
            <div className="se-home__attention-body">
              {attention.waiting.length > 0 ? (
                <ul className="se-home__attention-list" aria-label="等待你处理的运行">
                  {attention.waiting.map((run) => (
                    <li key={run.runId} className="se-home__attention-row" data-testid="home-attention-row" data-run-id={run.runId}>
                      <div className="se-home__attention-main">
                        <code className="se-home__run-id">{run.runId}</code>
                        <span className="se-home__run-project">{run.projectName}</span>
                        <Badge tone="warning">等待人工处理</Badge>
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => context.navigate({ moduleId: "run-overview", viewId: "run-overview.overview", runId: run.runId })}
                      >
                        进入运行查看
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : null}

              {runs.runs.length === 0 ? (
                <p className="se-home__quiet" data-testid="home-attention-none">还没有运行记录，因此没有需要你处理的事项。</p>
              ) : attention.waiting.length === 0 ? (
                <p className="se-home__quiet" data-testid="home-attention-none">当前读取到的运行里，没有已确认等待你处理的记录。</p>
              ) : null}

              {attention.uncertain.length > 0 ? (
                <Callout tone="warning" title="有运行状态待确认" data-testid="home-attention-uncertain">
            <p className="se-home__attention-copy">以下运行的状态未知，也没有可确认的待处理标记，暂时无法可靠判断是否需要你处理；它们不计入上面的待处理数量，请进入运行查看确认。</p>
                  <ul className="se-home__attention-list" aria-label="状态待确认的运行">
                    {attention.uncertain.map((run) => (
                      <li key={run.runId} className="se-home__attention-row" data-testid="home-attention-row" data-run-id={run.runId} data-uncertain="true">
                        <div className="se-home__attention-main">
                          <code className="se-home__run-id">{run.runId}</code>
                          <span className="se-home__run-project">{run.projectName}</span>
              <Badge tone="neutral">状态未知</Badge>
                        </div>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => context.navigate({ moduleId: "run-overview", viewId: "run-overview.overview", runId: run.runId })}
                        >
                          进入运行查看
                        </Button>
                      </li>
                    ))}
                  </ul>
                </Callout>
              ) : null}
            </div>
          ) : null}
        </Section>

        <div className="se-home__columns">
          <Section
            id="home-environment"
            title="环境状态"
            description="来自本机最近一次环境检查。超过 30 分钟的结果会标旧，直到你重新检查。"
            actions={
              envSummary !== null ? (
                <Badge
                  tone={envSummary.freshness === "fresh" && envSummary.readiness === "blocked" ? "danger" : FRESHNESS_TONE[envSummary.freshness]}
                  data-testid="home-env-freshness"
                  data-freshness={envSummary.freshness}
                >
                  {FRESHNESS_LABEL[envSummary.freshness]}
                </Badge>
              ) : undefined
            }
            data-testid="home-environment"
          >
            {envError !== null ? (
              <Callout tone="error" title="环境检查没有完成" data-testid="home-env-error">{envError}</Callout>
            ) : null}

            {envLoading && env === null && envError === null ? (
              <p className="se-home__loading" role="status">正在读取环境状态…</p>
            ) : null}

            {env === null && !envLoading && envError === null ? (
              <p className="se-home__quiet">还没有可以显示的环境结果。</p>
            ) : null}

            {env !== null && envSummary !== null ? (
              <div className="se-home__env">
                {envSummary.freshness === "fresh" ? (
                  <>
                    <div className="se-home__env-verdict">
                      <Badge tone={ENVIRONMENT_READINESS_TONE[envSummary.readiness]} data-testid="home-env-readiness">
                        {ENVIRONMENT_READINESS_LABEL[envSummary.readiness]}
                      </Badge>
                      <span className="se-home__env-stats" data-testid="home-env-stats">
                        阻断项 {envSummary.blocked} · 提醒 {envSummary.warnings} · 待确认 {envSummary.unknowns}
                      </span>
                    </div>
                    <p className="se-home__meta">完成时间：{formatDateTime(envSummary.checkedAt)}</p>
                  </>
                ) : null}

                {envSummary.freshness === "stale" && envSummary.staleReason !== null ? (
                  <Callout tone="warning" title="这份结果已过时" data-testid="home-env-stale">
                    {envSummary.staleReason}
                  </Callout>
                ) : null}

                <p className="se-home__env-step" role={envSummary.freshness === "checking" ? "status" : undefined} data-testid="home-env-next-step">
                  {envSummary.nextStep}
                </p>
              </div>
            ) : null}

            <div className="se-home__actions">
              <Button
                variant={envSummary?.freshness === "fresh" ? "secondary" : "primary"}
                loading={envChecking || envLoading}
                loadingText={envChecking ? "检查中…" : "读取中…"}
                onClick={() => void handleCheck()}
                data-testid="home-env-check"
              >
                {envButtonLabel}
              </Button>
              <Button variant="quiet" size="sm" onClick={() => context.navigate(SETTINGS_LOCATION)}>
                查看环境检查明细
              </Button>
            </div>
          </Section>

          <Section
            id="home-supervisor"
            title="后台任务与恢复"
            description="这里只呈现本机运行层报告的后台进程与提醒；继续或停止都需要你明确点击。"
            actions={
              supervisor !== null ? (
                <Badge tone={visibleNotices.length > 0 ? "warning" : "neutral"}>
                  {supervisor.records.length} 个进程 · {visibleNotices.length} 条提醒
                </Badge>
              ) : undefined
            }
            data-testid="home-supervisor"
          >
            {supervisorError !== null ? (
              <Callout
                tone="error"
                title="后台任务状态没有取回"
                data-testid="home-supervisor-error"
                action={<Button size="sm" variant="secondary" onClick={() => void loadSupervisor()}>重试</Button>}
              >
                {supervisorError}
              </Callout>
            ) : null}

            {actionMessage !== null ? (
              <Callout tone={actionMessage.tone} data-testid="home-action-message">{actionMessage.text}</Callout>
            ) : null}

            {supervisorLoading && !supervisorLoaded ? (
              <p className="se-home__loading" role="status">正在读取后台进程状态…</p>
            ) : null}

            {supervisorLoaded && supervisor === null && supervisorError === null ? (
              <p className="se-home__quiet" data-testid="home-supervisor-empty">当前没有接入后台进程监控，也没有需要处理的运行提醒。</p>
            ) : null}

            {supervisor !== null ? (
              <div className="se-home__supervisor">
                <p className="se-home__capabilities" data-testid="home-capabilities">运行层能力 · {capabilityLine(supervisor.capabilities)}</p>

                {supervisor.records.length === 0 && visibleNotices.length === 0 ? (
                  <p className="se-home__quiet">
                    {supervisor.notices.length > 0
                      ? "没有正在跟踪的后台进程；提示已关闭，重新启动应用后会再次提醒。"
                      : "没有正在跟踪的后台进程，也没有需要处理的提醒。"}
                  </p>
                ) : null}

                {supervisor.records.length > 0 ? (
                  <ul className="se-home__process-list" aria-label="后台进程">
                    {supervisor.records.map((record) => (
                      <li key={record.supervisionId} className="se-home__process" data-testid="home-process-row">
                        <div className="se-home__process-head">
                          <code className="se-home__process-id">{record.supervisionId}</code>
                          <Badge tone={PROCESS_TONE[record.processState]}>{PROCESS_STATE_LABEL[record.processState]}</Badge>
                          <Badge tone="neutral">{ATTRIBUTION_LABEL[record.attribution]}</Badge>
                        </div>
                        <dl className="se-home__facts">
                          <div><dt>项目</dt><dd>{record.projectPath}</dd></div>
                          {record.runId !== null ? <div><dt>关联运行</dt><dd><code>{record.runId}</code></dd></div> : null}
                          <div>
                            <dt>正式状态</dt>
                            <dd>
                              {record.formalStatus !== null ? RUN_STATUS_LABEL[record.formalStatus] : "尚无正式记录"}
                              {record.formalUpdatedAt !== null ? ` · ${formatDateTime(record.formalUpdatedAt)}` : ""}
                            </dd>
                          </div>
                          {record.lastError !== null && record.lastError.trim() !== "" ? (
                            <div><dt>最近错误</dt><dd className="se-home__error-text">{record.lastError}</dd></div>
                          ) : null}
                        </dl>
                      </li>
                    ))}
                  </ul>
                ) : null}

                {visibleNotices.length > 0 ? (
                  <ul className="se-home__notice-list" aria-label="运行层提醒">
                    {visibleNotices.map((notice) => {
                      const key = noticeKey(notice);
                      const actions = resolveNoticeActions(notice, supervisor.capabilities);
                      const busy = actionState !== null && actionState.key === key;
                      const anyBusy = actionState !== null;
                      return (
                        <li key={key} className="se-home__notice" data-testid="home-notice" data-kind={notice.kind}>
                          <div className="se-home__notice-head">
                            <Badge tone={notice.actionable ? "warning" : "neutral"}>{NOTICE_KIND_LABEL[notice.kind]}</Badge>
                            <span className="se-home__notice-project">{notice.projectPath}</span>
                          </div>
                          <p className="se-home__notice-message">{notice.message}</p>
                          {notice.runId !== null ? <p className="se-home__hint">关联运行：<code>{notice.runId}</code></p> : null}
                          {actions.notes.map((note) => (
                            <p key={note} className="se-home__hint">{note}</p>
                          ))}
                          {actions.showResume || actions.showStop || notice.runId !== null ? (
                            <div className="se-home__notice-actions">
                              {notice.runId !== null ? (
                                <Button
                                  size="sm"
                                  variant="quiet"
                                  disabled={anyBusy}
                                  onClick={() => context.navigate({ moduleId: "run-overview", viewId: "run-overview.overview", runId: notice.runId as string })}
                                  data-testid="home-view-run"
                                >
                                  查看运行
                                </Button>
                              ) : null}
                              {actions.showResume ? (
                                <Button
                                  size="sm"
                                  loading={busy && actionState.action === "resume"}
                                  loadingText="正在继续…"
                                  disabled={anyBusy && !(busy && actionState.action === "resume")}
                                  onClick={() => void handleResume(notice, key)}
                                  data-testid="home-resume"
                                >
                                  继续运行
                                </Button>
                              ) : null}
                              {actions.showStop ? (
                                <Button
                                  size="sm"
                                  variant="danger"
                                  loading={busy && actionState.action === "stop"}
                                  loadingText="正在停止…"
                                  disabled={anyBusy && !(busy && actionState.action === "stop")}
                                  onClick={() => void handleStop(notice, key)}
                                  data-testid="home-stop"
                                >
                                  停止进程
                                </Button>
                              ) : null}
                            </div>
                          ) : null}
                          <div className="se-home__notice-footer">
                            <Button
                              size="sm"
                              variant="quiet"
                              disabled={busy}
                              onClick={() => dismissNotice(key)}
                              data-testid="home-notice-dismiss"
                            >
                              关闭提示
                            </Button>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                ) : null}
              </div>
            ) : null}
          </Section>
        </div>
      </div>
    </div>
  );
}
