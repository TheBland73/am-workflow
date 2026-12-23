import type { RunStatus, RunSummary } from "../../../../shared/app-contract";
import type { EnvironmentReadiness, EnvironmentSnapshot } from "../../../../shared/environment-contract";
import type { RuntimeCapabilities, SupervisionRecord, SupervisorNotice } from "../../../../shared/supervisor-contract";
import type { BadgeTone } from "../../shared/ui";

/** A result older than 30 minutes is shown as stale until the user checks again. */
export const HOME_STALE_AFTER_MS = 30 * 60 * 1000;
/** While the host check is running, poll at this cadence (matches the settings panel). */
export const HOME_CHECK_POLL_MS = 350;
/** Re-evaluate "fresh vs stale" without a reload so a sitting page cannot keep claiming fresh. */
export const HOME_CLOCK_TICK_MS = 30_000;

export const RUN_STATUS_LABEL: Record<RunStatus, string> = {
  running: "运行中",
  paused: "已暂停",
  needs_human: "等待人工处理",
  completed: "已完成",
  failed: "已失败",
  unknown: "未知状态",
};

export const RUN_STATUS_TONE: Record<RunStatus, BadgeTone> = {
  running: "accent",
  paused: "neutral",
  needs_human: "warning",
  completed: "success",
  failed: "danger",
  unknown: "neutral",
};

/** Parse a server timestamp; returns null when absent or not a valid instant. */
export function timestampMs(value: string | null | undefined): number | null {
  if (typeof value !== "string" || value.trim() === "") return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

/** Local wall-clock rendering of a valid timestamp; "—" when there is nothing valid to show. */
export function formatDateTime(value: string | null | undefined): string {
  const ms = timestampMs(value);
  if (ms === null) return "—";
  const date = new Date(ms);
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
}

/** Local clock (HH:mm:ss) for "last refreshed at" labels; "—" before any successful refresh. */
export function formatClock(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return "—";
  const date = new Date(ms);
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
}

export type RunTimeNote = { readonly kind: "valid" | "missing" | "invalid"; readonly text: string };

/** Explain how a run's last-activity time is shown; missing or unparseable values are never replaced by "now". */
export function describeRunTime(value: string | null): RunTimeNote {
  if (value === null) return { kind: "missing", text: "最后活动时间缺失" };
  const ms = timestampMs(value);
  if (ms === null) return { kind: "invalid", text: "最后活动时间无法解析" };
  return { kind: "valid", text: formatDateTime(value) };
}

function runSortTime(run: RunSummary): number | null {
  return timestampMs(run.updatedAt);
}

/**
 * Newest last-activity first. Runs with a missing or unparseable time keep their
 * server order after every timed run and are never given a fabricated timestamp.
 */
export function sortRuns(runs: readonly RunSummary[]): RunSummary[] {
  return runs
    .map((run, index) => ({ run, index, time: runSortTime(run) }))
    .sort((a, b) => {
      if (a.time !== null && b.time !== null) return b.time - a.time || a.index - b.index;
      if (a.time !== null) return -1;
      if (b.time !== null) return 1;
      return a.index - b.index;
    })
    .map((entry) => entry.run);
}

export type EnvironmentFreshness = "unchecked" | "checking" | "fresh" | "stale";

export interface EnvironmentSummary {
  readonly freshness: EnvironmentFreshness;
  readonly readiness: EnvironmentReadiness;
  readonly checkedAt: string | null;
  readonly checkedAtMs: number | null;
  /** Required checks that failed (these make readiness "blocked"). */
  readonly blocked: number;
  /** Any check reporting a warning. */
  readonly warnings: number;
  /** Any check whose outcome is unknown. */
  readonly unknowns: number;
  /** Why a checked result is stale; null while fresh, checking, unchecked or not yet old. */
  readonly staleReason: string | null;
  /** One plain-language next step for the current freshness. */
  readonly nextStep: string;
}

export const ENVIRONMENT_READINESS_LABEL: Record<EnvironmentReadiness, string> = {
  unchecked: "尚未检查",
  checking: "检查中",
  ready: "就绪",
  warning: "有提醒",
  blocked: "被阻断",
  unknown: "待确认",
};

export const ENVIRONMENT_READINESS_TONE: Record<EnvironmentReadiness, BadgeTone> = {
  unchecked: "neutral",
  checking: "accent",
  ready: "success",
  warning: "warning",
  blocked: "danger",
  unknown: "warning",
};

/** Derive freshness from the snapshot itself so a page reload cannot make an old result look new. */
export function deriveEnvironmentSummary(snapshot: EnvironmentSnapshot, nowMs: number): EnvironmentSummary {
  const checks = snapshot.checks;
  const blocked = checks.filter((check) => check.required && check.status === "fail").length;
  const warnings = checks.filter((check) => check.status === "warning").length;
  const unknowns = checks.filter((check) => check.status === "unknown").length;
  const checkedAtMs = timestampMs(snapshot.checkedAt);

  let freshness: EnvironmentFreshness;
  let staleReason: string | null = null;
  let nextStep: string;
  if (snapshot.state === "unchecked") {
    freshness = "unchecked";
    nextStep = "还没有检查过环境。先检查一次，才能知道这台机器目前是否具备启动条件。";
  } else if (snapshot.state === "checking") {
    freshness = "checking";
    nextStep = "正在检查本机环境，完成后这里会自动更新。";
  } else if (checkedAtMs === null) {
    freshness = "stale";
    staleReason = snapshot.checkedAt === null
      ? "这份检查结果缺少完成时间，无法确认是否仍然有效。"
      : "这份检查结果的完成时间无法解析，无法确认是否仍然有效。";
    nextStep = "请重新检查，获取最新结论。";
  } else if (nowMs - checkedAtMs >= HOME_STALE_AFTER_MS) {
    freshness = "stale";
    staleReason = `上次检查完成于 ${formatDateTime(snapshot.checkedAt)}，距今已超过 30 分钟，结果可能已经过时。`;
    nextStep = "请重新检查，获取最新结论。";
  } else {
    freshness = "fresh";
    nextStep =
      snapshot.readiness === "ready"
        ? "环境已满足启动条件，可以前往「新建运行」开始。"
        : snapshot.readiness === "warning"
          ? "必备条件已满足，但仍有提醒项；可以开始，建议先到环境检查查看细节。"
          : snapshot.readiness === "blocked"
            ? "必备条件没有通过，暂时不能开始；请到环境检查查看阻断项，修复后重新检查。"
            : "部分必备项的结果还不明确，请到环境检查查看细节，或重新检查确认。";
  }

  return { freshness, readiness: snapshot.readiness, checkedAt: snapshot.checkedAt, checkedAtMs, blocked, warnings, unknowns, staleReason, nextStep };
}

export const PROCESS_STATE_LABEL: Record<SupervisionRecord["processState"], string> = {
  starting: "正在启动",
  alive: "仍在运行",
  stopping: "正在停止",
  exited: "已退出",
  termination_failed: "停止失败",
};

export const ATTRIBUTION_LABEL: Record<SupervisionRecord["attribution"], string> = {
  pending: "归属确认中",
  confirmed: "已确认归属",
  unconfirmed: "未能确认归属",
};

export const NOTICE_KIND_LABEL: Record<SupervisorNotice["kind"], string> = {
  prior_run_alive: "上次运行仍在后台运行",
  prior_run_interrupted: "上次运行被中断",
  ownership_unconfirmed: "进程归属待确认",
};

export interface NoticeActions {
  /** Render "继续运行" only when the host advertises the capability and the notice names a run. */
  readonly showResume: boolean;
  /** Render "停止进程" only for actionable alive notices on a host that can stop processes. */
  readonly showStop: boolean;
  /** Read-only reasons and guidance shown next to the notice. */
  readonly notes: readonly string[];
}

/** Decide which recovery controls a notice may expose, using only server-declared capability and notice fields. */
export function resolveNoticeActions(
  notice: SupervisorNotice,
  capabilities: Pick<RuntimeCapabilities, "resumeExistingRun" | "terminateProcessTree">,
): NoticeActions {
  if (notice.kind !== "prior_run_alive" || !notice.actionable) {
    const notes =
      notice.kind === "prior_run_interrupted"
        ? ["这条提醒只作说明；需要继续未完成的任务时，请前往「新建运行」。"]
        : notice.kind === "ownership_unconfirmed"
          ? ["无法确认这个进程属于 SE，首页不提供继续或停止操作。"]
          : ["这条提醒不需要在这里处理。"];
    return { showResume: false, showStop: false, notes };
  }
  const notes: string[] = [];
  const showResume = capabilities.resumeExistingRun && notice.runId !== null;
  if (!capabilities.resumeExistingRun) notes.push("当前运行层未开放「继续已有运行」能力，这里只显示提醒。");
  else if (notice.runId === null) notes.push("提醒里缺少运行编号，暂时不能继续这次运行。");
  const showStop = capabilities.terminateProcessTree;
  if (!capabilities.terminateProcessTree) notes.push("当前运行层未开放停止进程能力。");
  return { showResume, showStop, notes };
}

/** Runtime capabilities are shown read-only so the user can see why a control is absent. */
export function capabilityLine(capabilities: Pick<RuntimeCapabilities, "resumeExistingRun" | "terminateProcessTree">): string {
  return `继续已有运行：${capabilities.resumeExistingRun ? "可用" : "未开放"} · 停止进程：${capabilities.terminateProcessTree ? "可用" : "未开放"}`;
}

/** Runs the home page can attribute to a human, split by how certain the authoritative summary is. */
export interface AttentionSummary {
  /** The host says this run waits for a person: needs_human status or its authoritative pending flag. */
  readonly waiting: readonly RunSummary[];
  /**
   * The host could not report a readable status and did not mark the run pending, so we cannot tell.
   * These are shown as "state unknown" and never counted as waiting humans.
   */
  readonly uncertain: readonly RunSummary[];
}

export function summarizeAttention(runs: readonly RunSummary[]): AttentionSummary {
  const waiting: RunSummary[] = [];
  const uncertain: RunSummary[] = [];
  for (const run of runs) {
    // The host computes `pending` from formal state: needs_human runs, tasks or tickets in
    // NEEDS_HUMAN, and evaluations waiting for a person. It is therefore confirmed evidence.
    if (run.pending || run.status === "needs_human") waiting.push(run);
    else if (run.status === "unknown") uncertain.push(run);
  }
  return { waiting, uncertain };
}
