import type { RunSnapshot } from "../../core/run";

type Obj = Record<string, unknown>;
export type TodoKind = "task" | "task-failed" | "ticket" | "rerun" | "evaluation" | "runtime" | "failed" | "unspecified";
export type OptionValue = "accept" | "reject" | "retry" | "request_revision" | "terminate" | "retry_evaluation" | "resume" | "pause" | "rerun-ticket";

export interface TodoOption {
  readonly value: OptionValue;
  readonly label: string;
  readonly consequence: string;
  readonly risk: boolean;
  readonly requiresChanges: boolean;
  readonly changesLabel?: string;
}

export interface InterventionTodo {
  readonly id: string;
  readonly kind: TodoKind;
  readonly source: "tasks" | "tickets" | "state.evaluation" | "state";
  readonly targetId: string;
  readonly title: string;
  readonly reason: string;
  readonly facts: readonly string[];
  readonly options: readonly TodoOption[];
  readonly fingerprint: string;
  readonly info?: string;
  readonly evaluationId?: string;
}

function obj(value: unknown): Obj | null { return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Obj : null; }
function arr(value: unknown): readonly unknown[] { return Array.isArray(value) ? value : []; }
function str(value: unknown): string { return typeof value === "string" ? value : ""; }
function compact(value: unknown): string | null {
  if (value === undefined || value === null) return null;
  let rendered: string;
  try { rendered = typeof value === "string" ? value : JSON.stringify(value); } catch { return null; }
  const clean = rendered.replace(/\s+/g, " ").trim();
  return clean ? (clean.length > 180 ? `${clean.slice(0, 177)}…` : clean) : null;
}
function errorFact(task: Obj): string | null {
  for (const key of ["last_error", "error", "failure", "failure_reason", "reason", "quarantine"]) {
    const found = compact(task[key]);
    if (found) return `${key}：${found}`;
  }
  return null;
}
function ticketOf(raw: Obj): { id: string; ticketId: string; status: string } | null {
  const id = str(raw.task_id) || str(raw.id);
  const ticketId = str(raw.ticket_id) || str(raw.id);
  const status = str(raw.status);
  return id && ticketId && status ? { id, ticketId, status } : null;
}
function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

/**
 * Pure projection of the current authoritative snapshot. Historical accepted
 * records and terminal/sealed runs never produce actionable cards.
 */
export function projectTodos(snapshot: RunSnapshot): readonly InterventionTodo[] {
  const raw = obj(snapshot.state.raw);
  const summary = snapshot.summary.data;
  if (!snapshot.runId || snapshot.state.status !== "ready" || raw === null || summary?.sealed === true) return [];
  const runStatus = str(raw.status);
  if (runStatus === "completed" || runStatus === "sealed") return [];
  if (runStatus === "failed") return [{
    id: "failed:run", kind: "failed", source: "state", targetId: "run", title: "运行执行失败", reason: "运行状态为 failed",
    facts: ["运行已标记失败。本页不把失败包装成可在线重试成功；请查看工作流、时间线和失败记录。"],
    options: [], fingerprint: "failed:run", info: "失败运行没有可用的继续按钮；先核对失败原因和已有恢复入口。",
  }];
  const items: InterventionTodo[] = [];
  const tickets = arr(raw.tickets).map(obj).filter((v): v is Obj => v !== null).map(ticketOf).filter((v): v is NonNullable<typeof v> => v !== null);
  const tasks = arr(raw.tasks).map(obj).filter((v): v is Obj => v !== null);
  const evalRaw = obj(raw.evaluation);
  const evalStatus = str(evalRaw?.status) || snapshot.evaluation.status;
  const waiting = obj(evalRaw?.waiting_human);
  const evalReason = str(waiting?.reason);
  const evalId = str(waiting?.evaluation_id) || str(evalRaw?.evaluation_id) || snapshot.evaluation.evaluationId || "";
  const currentAcceptance = str(evalRaw?.current_acceptance_id);
  let actionableCount = 0;

  const evaluationWaiting = (evalStatus === "waiting_human" || evalStatus === "execution_failed") && evalId !== "";
  if (evaluationWaiting && Object.prototype.hasOwnProperty.call({ waiting_human: 1, execution_failed: 1 }, evalStatus)) {
    const failed = evalStatus === "execution_failed" || evalReason === "execution_failed";
    // Never attribute a still-displayed decision from another evaluation round to this wait.
    const currentEvaluation = snapshot.evaluation.status === "ready" && snapshot.evaluation.evaluationId === evalId;
    const decision = currentEvaluation ? snapshot.evaluation.decision : null;
    const decisionReady = snapshot.evaluation.status === "ready" && decision !== null;
    const blockers = decisionReady ? arr(decision.open_blocking_finding_ids).map(str).filter(Boolean) : [];
    const unknownBlockers = !decisionReady && !failed;
    const risk = !failed && (unknownBlockers || blockers.length > 0);
    const facts: string[] = [
      `评价：${evalId}；等待原因：${failed ? "评审执行失败（无质量结论）" : evalReason === "needs_human" ? "需负责人判断质量取舍" : "原因未记录"}`,
    ];
    if (failed) facts.push("评审执行未完成，不应接受或退回；重试评价不消耗质量修订预算，也不代表通过。");
    else {
      const outcome = str(decision?.outcome);
      const rule = str(decision?.rule_id);
      facts.push(`规则结论：${outcome || "尚未读取"}${rule ? `（${rule}）` : ""}`);
      facts.push(unknownBlockers ? "规则决定尚未完整读取；接受时先按存在未解决阻断项填写条件。" : blockers.length > 0 ? `未解决阻断项（${blockers.length}）：${blockers.join("、")}` : "已读取的决定未列出未解决阻断项。");
      const budget = obj(decision?.budget) ?? obj(evalRaw?.budget);
      if (budget) facts.push(`修订预算：上限 ${String(budget.max_revisions ?? "—")}，已用 ${String(budget.revisions_used ?? "—")}，记录余量 ${String(budget.revisions_remaining ?? "—")}`);
    }
    facts.push(currentAcceptance ? `当前已有接受指针：${currentAcceptance}；新决定须以正式记录核对是否被采纳。` : "当前没有接受指针；提交回执不等于接受记录。");
    const choices: TodoOption[] = failed ? [
      { value: "retry_evaluation", label: "重试评价", consequence: "重新执行评审，不消耗质量修订预算；不表示方案已经通过。", risk: false, requiresChanges: false },
      { value: "terminate", label: "终止评价", consequence: "结束本次评价流程，不会生成可行的修订机会；这不是普通取消。", risk: true, requiresChanges: false },
    ] : [
      { value: "accept", label: "接受当前方案", consequence: risk ? "接受仍有未解决阻断项或未知风险的方案，并留下必须坚持的下游条件；之后方案可进入下游。" : "接受当前方案作为后续依据；是否形成正式接受仍以编排器记录为准。", risk, requiresChanges: risk, changesLabel: "必须坚持的下游条件（每行一条）" },
      { value: "request_revision", label: "要求修订", consequence: "把具体修改要求交给作者，并追加相应的修订预算；不会自动通过方案。", risk: false, requiresChanges: true, changesLabel: "具体修改要求（每行一条）" },
      { value: "terminate", label: "终止评价", consequence: "让本次评价流程结束，不会继续自动修订；这不是普通取消。", risk: true, requiresChanges: false },
    ];
    if (evalReason !== "" || failed) actionableCount += 1;
    items.push({
      id: `evaluation:${evalId}`, kind: "evaluation", source: "state.evaluation", targetId: evalId,
      title: failed ? "评审执行失败，等待你重试或终止" : "评价等你作出取舍", evaluationId: evalId,
      reason: evalReason || (failed ? "execution_failed" : "原因未记录"),
      facts, options: evalReason === "" && !failed ? [] : choices,
      fingerprint: `evaluation:${evalId}:${evalStatus}:${evalReason}:${String(waiting?.round_no ?? "")}:${blockers.length}:${String(decisionReady)}`,
      info: evalReason === "" && !failed ? "等待原因未记录，先刷新或到评价档案核对，不猜测可用决定。" : undefined,
    });
  }

  for (const task of tasks) {
    const taskId = str(task.id) || str(task.task_id);
    const status = str(task.status);
    if (!taskId) continue;
    const associated = tickets.filter((t) => t.id === taskId);
    const ticketFacts = associated.map((t) => `票 ${t.ticketId}：${t.status}`);
    const recent = errorFact(task);
    if (status === "NEEDS_HUMAN") {
      // A P-EVALUATION task is handled by the current evaluation card, not by adjudicate.
      if (evaluationWaiting && (/^P[-_]?EVALUATION$/i.test(taskId) || str(task.kind) === "evaluation")) continue;
      const lastAttempt = obj(arr(task.attempts).at(-1));
      const outcome = str(lastAttempt?.outcome);
      const drift = outcome === "FAIL_DRIFT" || outcome === "FAILED_DRIFT";
      const facts = [`任务：${taskId}；来源状态：NEEDS_HUMAN`, ...ticketFacts];
      if (recent) facts.push(recent);
      if (arr(task.attempts).length > 0) facts.push(`已记录尝试：${arr(task.attempts).length} 次；请在工作流核对细节。`);
      if (outcome) facts.push(`上次尝试结果：${outcome}${drift ? "；隔离结果不允许人工接受，只能拒绝或重试。" : ""}`);
      const taskChoices: TodoOption[] = [
        { value: "accept", label: "人工接受任务结果", consequence: "接受该任务目前交回的结果并允许流程继续；不会把票改写成通过，也可能把隔离结果合入主线。此动作需要二次确认。", risk: true, requiresChanges: false },
        { value: "reject", label: "拒绝任务结果", consequence: "不按当前结果继续推进，任务将交由编排器按拒绝规则处理；此动作需要二次确认。", risk: true, requiresChanges: false },
        { value: "retry", label: "重试任务", consequence: "要求编排器重新尝试该任务；是否真的启动新尝试及是否产生新票，以正式状态为准。", risk: false, requiresChanges: false },
      ];
      const choices = taskChoices.filter((choice) => !(drift && choice.value === "accept"));
      actionableCount += 1;
      items.push({
        id: `task:${taskId}`, kind: "task", source: "tasks", targetId: taskId,
        title: `任务 ${taskId} 等待人工裁决`, reason: "任务处于 NEEDS_HUMAN",
        facts, options: choices, fingerprint: `task:${taskId}:${status}:${associated.map((t) => `${t.ticketId}/${t.status}`).join(",")}`,
      });
    } else if (status === "FAILED") {
      items.push({
        id: `task-failed:${taskId}`, kind: "task-failed", source: "tasks", targetId: taskId,
        title: `任务 ${taskId} 执行失败`, reason: recent || "任务状态为 FAILED，未记录错误摘要",
        facts: [`任务：${taskId}；来源状态：FAILED`, ...ticketFacts, ...(recent ? [recent] : [])],
        options: [], fingerprint: `task-failed:${taskId}:${status}`,
        info: "该状态没有直接人工裁决入口。请核对失败票、工作流与时间线；若存在可重跑票，从对应待办选择。",
      });
    }

    // Mirror the orchestrator's rerun gate instead of treating every historical FAILED ticket as current.
    const lastAttempt = obj(arr(task.attempts).at(-1));
    const used = count(task.attempt);
    const config = obj(raw.config);
    const configuredLimit = obj(config?.run)?.attempt_limit;
    const limit = count(task.retry_limit) ?? count(configuredLimit);
    const eligible = status !== "RUNNING" && status !== "DONE"
      && !associated.some((t) => t.status === "RUNNING")
      && str(lastAttempt?.outcome) !== "PASS"
      && used !== null && limit !== null && used < limit;
    if (eligible && associated.length > 0) {
      const anchor = associated[associated.length - 1];
      actionableCount += 1;
      items.push({
        id: `rerun:${taskId}`, kind: "rerun", source: "tickets", targetId: taskId,
        title: `任务 ${taskId} 可重跑`, reason: `最近票 ${anchor.ticketId} 状态为 ${anchor.status}`,
        facts: [
          `重跑矩阵按真实任务项 ${taskId} 下发；最近票 ${anchor.ticketId}（${anchor.status}）仅作证据锚点，命令不携带票 ID。`,
          ...ticketFacts,
          `任务状态：${status}；上次尝试结果：${str(lastAttempt?.outcome) || "未记录"}；重试预算：${used}/${limit}。`,
          "重跑不重置尝试预算，也不删除历史 attempts；新票编号与是否接受由编排器裁决。",
        ],
        options: [{ value: "rerun-ticket", label: `重跑任务 ${taskId}`, consequence: "按现有预算请求新票重新执行；不直接改票状态，不重置预算，不绕过队列，回执不代表已启动。", risk: false, requiresChanges: false }],
        fingerprint: `rerun:${taskId}:${status}:${used}:${limit}:${str(lastAttempt?.outcome)}:${associated.map((t) => `${t.ticketId}/${t.status}`).join(",")}`,
      });
    }
  }

  for (const ticket of tickets) {
    const parent = tasks.find((t) => (str(t.id) || str(t.task_id)) === ticket.id);
    if (ticket.status === "NEEDS_HUMAN") {
      if (str(parent?.status) === "NEEDS_HUMAN") continue;
      items.push({
        id: `ticket:${ticket.id}:${ticket.ticketId}`, kind: "ticket", source: "tickets", targetId: ticket.id,
        title: `票 ${ticket.ticketId} 等待人工处理`, reason: "票状态为 NEEDS_HUMAN",
        facts: [`任务：${ticket.id}；票：${ticket.ticketId}；来源：tickets`],
        options: [], fingerprint: `ticket:${ticket.id}:${ticket.ticketId}:${ticket.status}`,
        info: "当前只展示可追踪来源；人工决定入口按任务项提供。请打开所属任务上下文，不对票重复提交。",
      });
    }
  }

  if (runStatus === "running") {
    actionableCount += 1;
    items.push({
      id: "runtime:running", kind: "runtime", source: "state", targetId: "run", title: "运行仍在进行",
      reason: "运行状态为 running", facts: ["暂停只会在编排器消费命令后生效；已发出的回执不是暂停状态。"],
      options: [{ value: "pause", label: "请求暂停运行", consequence: "在下一个受控检查点暂停启动新工作；若勾选终止运行中票，当前票会被中断，需要二次确认。", risk: false, requiresChanges: false }],
      fingerprint: "runtime:running",
    });
  } else if (runStatus === "paused") {
    actionableCount += 1;
    items.push({
      id: "runtime:paused", kind: "runtime", source: "state", targetId: "run", title: "运行已暂停，等待你恢复",
      reason: "运行状态为 paused", facts: ["暂停期间不会自动继续；恢复请求提交后仍须等编排器消费并刷新正式状态。"],
      options: [{ value: "resume", label: "请求恢复运行", consequence: "让编排器从暂停处继续推进；尚未被消费时不会生效。", risk: false, requiresChanges: false }],
      fingerprint: "runtime:paused",
    });
  } else if (runStatus === "needs_human" && actionableCount === 0 && tasks.length === 0 && tickets.length === 0) {
    items.push({
      id: "unspecified:run", kind: "unspecified", source: "state", targetId: "run", title: "运行等待人工处理",
      reason: "运行状态为 needs_human，但当前权威状态未给出可操作目标", facts: ["未发现有效的任务 NEEDS_HUMAN 或当前评价等待项。"],
      options: [], fingerprint: "unspecified:run", info: "请刷新状态或到工作流、时间线核对；不会显示猜测目标的操作。",
    });
  }
  return items;
}
