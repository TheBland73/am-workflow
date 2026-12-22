/**
 * Run-workspace navigation vocabulary. Contributions exchange a cancellable
 * locate intent through the window; unknown targets stay explicit and never
 * mutate run data. Evidence owns only the query keys listed here.
 */
export type RunLocateTarget =
  | { readonly kind: "task"; readonly taskId: string }
  | { readonly kind: "ticket"; readonly ticketId: string }
  | { readonly kind: "event"; readonly seq: number }
  | { readonly kind: "node"; readonly nodeId: string }
  | { readonly kind: "evaluation"; readonly evaluationId?: string; readonly roundNo?: number }
  | { readonly kind: "log"; readonly ticketId: string; readonly file?: string };

export interface RunLocateDetail {
  readonly runId: string;
  readonly target: RunLocateTarget;
  /** Optional contribution hint; navigation never relies on it for authority. */
  readonly origin?: string;
}

export const RUN_LOCATE_EVENT = "se:run-locate";

/** Returns true only when a mounted contribution accepted the intent. */
export function requestRunLocate(detail: RunLocateDetail): boolean {
  if (typeof window === "undefined") return false;
  const intent = new CustomEvent<RunLocateDetail>(RUN_LOCATE_EVENT, { detail, cancelable: true });
  window.dispatchEvent(intent);
  return intent.defaultPrevented;
}

export function locateTargetKey(target: RunLocateTarget): string {
  switch (target.kind) {
    case "task": return `task:${target.taskId}`;
    case "ticket": return `ticket:${target.ticketId}`;
    case "event": return `event:${target.seq}`;
    case "node": return `node:${target.nodeId}`;
    case "log": return `log:${target.ticketId}${target.file ? `/${target.file}` : ""}`;
    case "evaluation": return `evaluation:${target.evaluationId ?? ""}${target.roundNo === undefined ? "" : `#${target.roundNo}`}`;
  }
}
