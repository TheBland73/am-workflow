/** Loose read-only views of run records; the UI never writes state/graph. */

export interface RunAttempt {
  attempt_no?: number; entry_node?: string; ticket_ids?: string[]; outcome?: string;
  started_at?: string; finished_at?: string; quarantine?: unknown; [key: string]: unknown;
}

export interface RunTask {
  id: string; phase?: string; kind?: string; status?: string; attempt?: number; attempts?: RunAttempt[];
  playbook?: string; deps?: string[]; quarantine?: unknown; human_accept?: unknown; retry_reasons?: unknown;
  evaluation_acceptance_id?: string | null; evaluation_terminated?: boolean; evaluation_waiting?: string | null;
  [key: string]: unknown;
}

export interface RunTicket {
  id: string; task_id?: string; attempt_no?: number; node_id?: string; kind?: string; role?: string;
  executor?: string; status?: string; input_hash?: string; worktree?: string; evidence?: unknown; error?: unknown;
  evaluation_id?: string; round_no?: number; evaluation_seat?: string; response_kind?: string; technical_try?: number;
  [key: string]: unknown;
}

export interface EvaluationProgress {
  cycle_id?: string; status?: string; current_round?: number; current_evaluation_id?: string | null;
  current_proposal_revision_id?: string | null; current_proposal_hash?: string | null;
  revisions_used?: number; max_revisions?: number; last_decision_id?: string | null;
  current_acceptance_id?: string | null; waiting_human?: Record<string, unknown> | null;
  human_decision_ids?: string[]; budget_adjustments?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface HumanMaterial {
  type?: string; ref?: string; content?: string;
}
export interface HumanTimeoutPolicy {
  seconds?: number; on_timeout?: string; default_action?: string; escalate_roles?: string[];
}
export interface HumanRequest {
  request_id?: string; task_id?: string; node_id?: string; attempt_no?: number; ticket_id?: string;
  approval_type?: string; label?: string; materials?: HumanMaterial[]; actions?: string[];
  allowed_roles?: string[]; timeout?: HumanTimeoutPolicy | null; status?: string;
  requested_at?: string; deadline_at?: string | null; escalations?: number; action?: string;
  role?: string; actor?: string; reason?: string; input?: string; decided_at?: string; via?: string;
  [key: string]: unknown;
}
export interface HumanState {
  requests?: HumanRequest[];
  [key: string]: unknown;
}

export interface RunState {
  run_id?: string; seq?: number; status?: string; project_path?: string; graph_ref?: unknown;
  config?: unknown; versions?: Record<string, unknown>; tasks?: RunTask[]; tickets?: RunTicket[];
  running?: unknown; queue?: unknown; quarantine?: unknown; evaluation?: EvaluationProgress | null; human?: HumanState | null;
  [key: string]: unknown;
}

export interface GraphNode { id: string; type?: string; label?: string; role?: string; ticket_kind?: string; [key: string]: unknown; }
export interface GraphEdge { from: string; to: string; condition?: string; [key: string]: unknown; }
export interface GraphPlaybook { entry?: string; retry_entry?: string; nodes?: string[]; [key: string]: unknown; }
export interface GraphWorkflow { nodes?: GraphNode[]; edges?: GraphEdge[]; playbooks?: Record<string, GraphPlaybook>; [key: string]: unknown; }
export interface GraphTask { id: string; phase?: string; kind?: string; playbook?: string; deps?: string[]; [key: string]: unknown; }
export interface GraphDocument {
  workflow?: GraphWorkflow; tasks?: GraphTask[]; template_frozen_at?: string | null;
  task_graph_sealed_at?: string | null; [key: string]: unknown;
}

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
