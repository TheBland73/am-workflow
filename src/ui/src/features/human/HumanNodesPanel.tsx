/** Human template node waiting/decision panel (v2 #146, D-112/D-114). */
import { useEffect, useState } from "react";
import { newIdempotencyKey, postControl, type ControlCommand } from "../../api";
import type { HumanMaterial, HumanRequest, ParsedEvent, RunState } from "../../domain";
import { useApiBase } from "../../state";

const PENDING = new Set(["waiting", "escalated"]);
const HUMAN_EVENTS = new Set(["human_node_waiting", "human_node_resolved", "human_node_timeout"]);

function requestKey(request: HumanRequest, index: number): string {
  return request.request_id ?? `${request.task_id ?? "task"}-${request.node_id ?? "node"}-${index}`;
}

function HumanRequestCard({
  request,
  index,
  onSubmitted,
}: {
  request: HumanRequest;
  index: number;
  onSubmitted?: () => void;
}) {
  const apiBase = useApiBase();
  const roles = Array.isArray(request.allowed_roles)
    ? request.allowed_roles.filter((item): item is string => typeof item === "string")
    : [];
  const actions = Array.isArray(request.actions)
    ? request.actions.filter((item): item is string => typeof item === "string")
    : [];
  const materials = (Array.isArray(request.materials) ? request.materials : []).filter(
    (item): item is HumanMaterial => typeof item === "object" && item !== null,
  );
  const [role, setRole] = useState(roles[0] ?? "");
  const [reason, setReason] = useState("");
  const [input, setInput] = useState("");
  const [actor, setActor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (roles.length > 0 && !roles.includes(role)) setRole(roles[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roles.join("\u0000")]);

  const submit = async (action: string) => {
    if (busy) return;
    if (reason.trim() === "") {
      setError("reason 必填");
      return;
    }
    if (action === "supplement" && input.trim() === "") {
      setError("supplement 需要填写 input");
      return;
    }
    if (role.trim() === "") {
      setError("role 必填");
      return;
    }
    setBusy(true);
    setError("");
    const command: Extract<ControlCommand, { type: "resolve-human" }> = {
      type: "resolve-human",
      task_id: request.task_id ?? "",
      node_id: request.node_id ?? "",
      action: action as "approve" | "reject" | "supplement",
      reason,
      role,
    };
    if (action === "supplement") command.input = input;
    if (actor.trim() !== "") command.actor = actor;
    try {
      const options = {
        ...(apiBase ? { baseUrl: apiBase } : {}),
        idempotencyKey: newIdempotencyKey(),
      };
      const result = await postControl(command, options);
      if (!result.ok) {
        setError(`${result.code ?? result.kind}: ${result.message ?? "resolve-human failed"}`);
        return;
      }
    } catch (caught) {
      setError(`request failed: ${caught instanceof Error ? caught.message : String(caught)}`);
      return;
    } finally {
      setBusy(false);
    }
    setReason("");
    setInput("");
    onSubmitted?.();
  };

  return (
    <section
      data-testid={`human-card-${requestKey(request, index)}`}
      className="se-panel se-human-card"
    >
      <h3 className="se-panel-title">
        {request.label ?? request.node_id} · {request.task_id}{" "}
        <small>
          {request.approval_type} · {request.status}
        </small>
      </h3>
      <p>
        node {request.node_id} · attempt {request.attempt_no} · ticket {request.ticket_id} · requested{" "}
        {request.requested_at ?? "—"} · deadline {request.deadline_at ?? "—"}
        {request.escalations ? ` · escalations ${request.escalations}` : ""}
        {request.timeout?.on_timeout ? ` · timeout ${request.timeout.on_timeout}` : ""}
        {request.timeout?.seconds ? ` (${request.timeout.seconds}s)` : ""}
      </p>
      <div>
        <strong>materials</strong>
        {materials.length === 0 ? <p>none</p> : null}
        {materials.map((material, materialIndex) => (
          <details key={`${material.type}-${materialIndex}`}>
            <summary>
              {material.type} {material.ref}
            </summary>
            <pre>{typeof material.content === "string" && material.content ? material.content : "(empty)"}</pre>
          </details>
        ))}
      </div>
      {PENDING.has(request.status ?? "") ? (
        <div className="se-human-form">
          <label>
            role
            <select
              data-testid="human-role"
              value={role}
              onChange={(event) => setRole(event.target.value)}
            >
              {roles.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label>
            actor
            <input
              data-testid="human-actor"
              value={actor}
              onChange={(event) => setActor(event.target.value)}
            />
          </label>
          <label>
            reason
            <input
              data-testid="human-reason"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <label>
            input
            <textarea
              data-testid="human-input"
              value={input}
              onChange={(event) => setInput(event.target.value)}
            />
          </label>
          <div>
            {actions.map((action) => (
              <button
                key={action}
                type="button"
                data-testid={`human-action-${action}`}
                disabled={busy}
                onClick={() => void submit(action)}
              >
                {action}
              </button>
            ))}
          </div>
          {error ? (
            <p data-testid="human-error" className="error">
              {error}
            </p>
          ) : null}
        </div>
      ) : (
        <p>
          decision: {request.action ?? request.status} · role {request.role ?? "—"} · reason{" "}
          {request.reason ?? "—"}
          {request.input ? ` · input ${request.input}` : ""}
          {request.via ? ` · via ${request.via}` : ""}
        </p>
      )}
    </section>
  );
}

export function HumanNodesPanel({
  state,
  events,
  onSubmitted,
}: {
  state: RunState | null;
  events: ParsedEvent[];
  onSubmitted?: () => void;
}) {
  const rawRequests = state?.human?.requests;
  const requests = Array.isArray(rawRequests)
    ? rawRequests.filter((item): item is HumanRequest => typeof item === "object" && item !== null)
    : [];
  const pending = requests.filter((request) => PENDING.has(request.status ?? ""));
  const resolved = requests.filter((request) => !PENDING.has(request.status ?? ""));
  const humanEvents = events.filter((event) => HUMAN_EVENTS.has(event.event));
  const waiting = state?.status === "waiting_human";
  return (
    <section data-testid="human-nodes-panel" className="se-panel se-human-nodes">
      <h3 className="se-panel-title">Pending human nodes</h3>
      {waiting ? (
        <p data-testid="human-waiting">
          run status: waiting_human — waiting for human · pending: {pending.length}
        </p>
      ) : null}
      {pending.length === 0 ? <p>none</p> : null}
      {pending.map((request, index) => (
        <HumanRequestCard
          key={requestKey(request, index)}
          request={request}
          index={index}
          onSubmitted={onSubmitted}
        />
      ))}
      <h3 className="se-panel-title">Human decisions</h3>
      {resolved.length === 0 ? (
        <p>none</p>
      ) : (
        <ul>
          {resolved.map((request, index) => (
            <li key={requestKey(request, index)}>
              {request.task_id} · {request.node_id} · {request.status} · {request.action ?? "—"} ·
              role {request.role ?? "—"} · {request.reason ?? "—"}
              {request.input ? ` · input: ${request.input}` : ""}
              {request.via ? ` · via ${request.via}` : ""}
            </li>
          ))}
        </ul>
      )}
      <h3 className="se-panel-title">Human events</h3>
      {humanEvents.length === 0 ? (
        <p>none</p>
      ) : (
        <ul>
          {humanEvents.map((event) => (
            <li key={`${event.seq}-${event.order}`} data-event={event.event}>
              #{event.seq} {event.event} {String(event.task_id ?? "")} {String(event.node_id ?? "")}{" "}
              {String(event.action ?? "")} {String(event.default_action ?? "")}{" "}
              {String(event.reason ?? "")}
              {event.input ? ` input: ${String(event.input)}` : ""}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
