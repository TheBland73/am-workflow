import { useState } from "react";
import {
  displayStatus, isTaskStatus, isTicketStatus,
  type TreePhase, type TreeTask, type TreeTicket,
} from "../../domain";
export interface RunTreeProps {
  phases: TreePhase[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}
function TaskNode({ task, selectedId, onSelect }: { task: TreeTask; selectedId: string | null; onSelect: (id: string) => void }) {
  const [expanded, setExpanded] = useState(true);
  const [historyOpen, setHistoryOpen] = useState(false);
  const known = isTaskStatus(task.status);
  const statusAttr = known ? String(task.status) : "unknown";
  const statusText = displayStatus(task.status, isTaskStatus).text;
  const latestTickets = task.latest ? task.latest.tickets : [];
  const renderTicket = (ticket: TreeTicket) => {
    const ticketKnown = isTicketStatus(ticket.status);
    return (
      <li
        key={ticket.id}
        data-testid={`ticket-${ticket.id}`}
        data-status={ticketKnown ? String(ticket.status) : "unknown"}
        data-attempt={ticket.attempt === undefined ? "" : String(ticket.attempt)}
        data-selected={selectedId === ticket.id ? "true" : "false"}
        onClick={(event) => { event.stopPropagation(); onSelect(ticket.id); }}
      >
        {ticket.id} · {displayStatus(ticket.status, isTicketStatus).text}
        {!ticketKnown && ticket.status !== undefined ? " 未知状态值" : null}
      </li>
    );
  };
  return (
    <li
      data-testid={`task-${task.id}`}
      data-status={statusAttr}
      data-selected={selectedId === task.id ? "true" : "false"}
      onClick={() => onSelect(task.id)}
    >
      <div className="se-task-row">
        <button
          type="button"
          data-testid={`task-toggle-${task.id}`}
          aria-expanded={expanded}
          onClick={(event) => { event.stopPropagation(); setExpanded(!expanded); }}
        >
          {expanded ? "▾" : "▸"}
        </button>
        <span>{task.id}</span>
        <span>{statusText}</span>
        {!known && task.status !== undefined ? <span> 未知状态值</span> : null}
        {task.attempt !== undefined ? <span> attempt {String(task.attempt)}</span> : null}
        {task.history.length > 0 ? (
          <button
            type="button"
            data-testid={`history-toggle-${task.id}`}
            aria-expanded={historyOpen}
            onClick={(event) => { event.stopPropagation(); setHistoryOpen(!historyOpen); }}
          >
            历史
          </button>
        ) : null}
      </div>
      {expanded && latestTickets.length > 0 ? <ul className="se-tickets">{latestTickets.map(renderTicket)}</ul> : null}
      {historyOpen ? (
        <ul data-testid={`attempt-history-${task.id}`} className="se-attempt-history">
          {task.history.map((attempt) => (
            <li key={`attempt-${attempt.attempt_no}`}>
              <span>attempt {attempt.attempt_no}</span>
              <ul>{attempt.tickets.map(renderTicket)}</ul>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}
export function RunTree({ phases, selectedId, onSelect }: RunTreeProps) {
  return (
    <section data-testid="tree" className="se-tree">
      {phases.map((phase) => (
        <div key={phase.phase} data-testid={`phase-${phase.phase}`}>
          <div
            data-testid={`phase-progress-${phase.phase}`}
            data-done={String(phase.done)}
            data-total={String(phase.total)}
          >
            {phase.phase} {phase.done}/{phase.total}
          </div>
          <ul>
            {phase.tasks.map((task) => (
              <TaskNode key={task.id} task={task} selectedId={selectedId} onSelect={onSelect} />
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
