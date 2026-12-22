/** Pure phase -> task -> ticket projection built from graph.json and state.json. */
import type { GraphDocument, RunState, RunTask, RunTicket } from "./types";
export interface TreeTicket { id: string; status: unknown; attempt: number | undefined; }
export interface TreeAttempt { attempt_no: number; tickets: TreeTicket[]; }
export interface TreeTask {
  id: string; status: unknown; attempt: unknown; latest: TreeAttempt | null; history: TreeAttempt[];
}
export interface TreePhase { phase: string; tasks: TreeTask[]; done: number; total: number; }
const DASH = "—";
function numberOf(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}
function attemptTickets(ids: string[], attemptNo: number, ticketMap: Map<string, RunTicket>): TreeTicket[] {
  return ids.map((id) => {
    const ticket = ticketMap.get(id);
    return { id, status: ticket?.status, attempt: typeof ticket?.attempt_no === "number" ? ticket.attempt_no : attemptNo };
  });
}
function buildAttempts(task: RunTask | undefined, tickets: RunTicket[], ticketMap: Map<string, RunTicket>): TreeAttempt[] {
  const raw = Array.isArray(task?.attempts) ? task.attempts : [];
  if (raw.length > 0) {
    return raw.map((item, index) => {
      const entry = item as Record<string, unknown>;
      const attemptNo = numberOf(entry.attempt_no) ?? index + 1;
      const ids = Array.isArray(entry.ticket_ids)
        ? entry.ticket_ids.filter((value): value is string => typeof value === "string") : [];
      return { attempt_no: attemptNo, tickets: attemptTickets(ids, attemptNo, ticketMap) };
    });
  }
  if (!task) return [];
  const grouped = new Map<number, string[]>();
  for (const ticket of tickets) {
    if (ticket.task_id !== task.id) continue;
    const attemptNo = numberOf(ticket.attempt_no) ?? 1;
    grouped.set(attemptNo, [...(grouped.get(attemptNo) ?? []), ticket.id]);
  }
  return Array.from(grouped.entries()).sort((a, b) => a[0] - b[0])
    .map(([attemptNo, ids]) => ({ attempt_no: attemptNo, tickets: attemptTickets(ids, attemptNo, ticketMap) }));
}
function toTask(id: string, task: RunTask | undefined, tickets: RunTicket[], ticketMap: Map<string, RunTicket>): TreeTask {
  const attempts = buildAttempts(task, tickets, ticketMap);
  let latest: TreeAttempt | null = null;
  for (const attempt of attempts) if (latest === null || attempt.attempt_no > latest.attempt_no) latest = attempt;
  const history = latest ? attempts.filter((a) => a !== latest).sort((a, b) => a.attempt_no - b.attempt_no) : [];
  return { id, status: task?.status, attempt: task?.attempt, latest, history };
}
export function buildTree(graph: GraphDocument | null, state: RunState | null): TreePhase[] {
  const stateTasks: RunTask[] = Array.isArray(state?.tasks) ? state.tasks : [];
  const tickets: RunTicket[] = Array.isArray(state?.tickets) ? state.tickets : [];
  const ticketMap = new Map(tickets.map((ticket) => [ticket.id, ticket]));
  const phaseMap = new Map<string, string[]>();
  const order: string[] = [];
  const add = (phase: string, id: string) => {
    const ids = phaseMap.get(phase) ?? [];
    if (!phaseMap.has(phase)) { phaseMap.set(phase, ids); order.push(phase); }
    if (!ids.includes(id)) ids.push(id);
  };
  const graphTasks = Array.isArray(graph?.tasks) ? graph.tasks : [];
  if (graph) {
    for (const task of graphTasks) add(typeof task.phase === "string" && task.phase.length > 0 ? task.phase : DASH, task.id);
    for (const task of stateTasks) {
      if (!graphTasks.some((graphTask) => graphTask.id === task.id)) add(DASH, task.id);
    }
  } else {
    for (const task of stateTasks) add(DASH, task.id);
  }
  const stateById = new Map(stateTasks.map((task) => [task.id, task]));
  return order.map((phase) => {
    const tasks = (phaseMap.get(phase) ?? []).map((id) => toTask(id, stateById.get(id), tickets, ticketMap));
    return { phase, tasks, done: tasks.filter((task) => task.status === "DONE").length, total: tasks.length };
  });
}
