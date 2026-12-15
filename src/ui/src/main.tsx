import React, { useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type Material = { type?: string; ref?: string; content?: string };
type TimeoutPolicy = {
  seconds?: number;
  on_timeout?: string;
  default_action?: string;
  escalate_roles?: string[];
};
type HumanRequest = {
  request_id?: string;
  task_id?: string;
  node_id?: string;
  attempt_no?: number;
  ticket_id?: string;
  approval_type?: string;
  label?: string;
  materials?: Material[];
  actions?: string[];
  allowed_roles?: string[];
  timeout?: TimeoutPolicy | null;
  status?: string;
  requested_at?: string;
  deadline_at?: string | null;
  escalations?: number;
  action?: string;
  role?: string;
  actor?: string;
  reason?: string;
  input?: string;
  decided_at?: string;
  via?: string;
};
type RunState = {
  run_id?: string;
  status?: string;
  tasks?: { id?: string; status?: string; kind?: string }[];
  human?: { requests?: HumanRequest[] };
};
type RunEvent = {
  seq?: number;
  event?: string;
  task_id?: string;
  node_id?: string;
  action?: string;
  default_action?: string;
  role?: string;
  reason?: string;
  input?: string;
  via?: string;
  request_id?: string;
};
type RejectedEntry = { name: string; code?: string; message?: string };

const PENDING = new Set(["waiting", "escalated"]);
const HUMAN_EVENTS = new Set(["human_node_waiting", "human_node_resolved", "human_node_timeout"]);

async function postControl(payload: Record<string, unknown>): Promise<string> {
  const key = crypto.randomUUID();
  const response = await fetch("/control", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": key },
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = (body as { error?: { code?: string; message?: string } }).error;
    return `${error?.code ?? response.status}: ${error?.message ?? "control failed"}`;
  }
  return "";
}

function HumanRequestCard({ request, onDone }: { request: HumanRequest; onDone: () => void }) {
  const roles = request.allowed_roles ?? [];
  const actions = request.actions ?? [];
  const [role, setRole] = useState(roles[0] ?? "");
  const [reason, setReason] = useState("");
  const [input, setInput] = useState("");
  const [actor, setActor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!roles.includes(role) && roles.length > 0) setRole(roles[0]);
  }, [roles, role]);

  async function submit(action: string) {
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
    const payload: Record<string, unknown> = {
      type: "resolve-human",
      task_id: request.task_id,
      node_id: request.node_id,
      action,
      reason,
      role,
    };
    if (action === "supplement") payload.input = input;
    if (actor.trim() !== "") payload.actor = actor;
    let failure = "";
    try {
      failure = await postControl(payload);
    } catch (caught) {
      failure = `request failed: ${caught instanceof Error ? caught.message : String(caught)}`;
    } finally {
      setBusy(false);
    }
    if (failure) {
      setError(failure);
      return;
    }
    setReason("");
    setInput("");
    onDone();
  }

  return (
    <section className="human-card">
      <h3>
        {request.label ?? request.node_id} · {request.task_id}{" "}
        <small>
          {request.approval_type} · {request.status}
        </small>
      </h3>
      <p>
        attempt {request.attempt_no} · ticket {request.ticket_id} · requested{" "}
        {request.requested_at ?? "—"} · deadline {request.deadline_at ?? "—"}
        {request.escalations ? ` · escalations ${request.escalations}` : ""}
        {request.timeout?.on_timeout ? ` · timeout ${request.timeout.on_timeout}` : ""}
        {request.timeout?.seconds ? ` (${request.timeout.seconds}s)` : ""}
      </p>
      <div>
        <strong>materials</strong>
        {(request.materials ?? []).map((material, index) => (
          <details key={`${material.type}-${index}`}>
            <summary>
              {material.type} {material.ref}
            </summary>
            <pre>{material.content || "(empty)"}</pre>
          </details>
        ))}
      </div>
      {PENDING.has(request.status ?? "") ? (
        <div className="human-form">
          <label>
            role
            <select value={role} onChange={(event) => setRole(event.target.value)}>
              {roles.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label>
            actor
            <input value={actor} onChange={(event) => setActor(event.target.value)} />
          </label>
          <label>
            reason
            <input value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
          <label>
            input
            <textarea value={input} onChange={(event) => setInput(event.target.value)} />
          </label>
          <div>
            {actions.map((action) => (
              <button key={action} disabled={busy} onClick={() => submit(action)}>
                {action}
              </button>
            ))}
          </div>
          {error ? <p className="error">{error}</p> : null}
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

function App() {
  const [state, setState] = useState<RunState | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [rejected, setRejected] = useState<RejectedEntry[]>([]);

  const load = useCallback(async () => {
    try {
      const response = await fetch("/data/state.json");
      setState(response.ok ? await response.json() : null);
    } catch {
      setState(null);
    }
    try {
      const response = await fetch("/data/events.jsonl");
      const text = response.ok ? await response.text() : "";
      const parsed = text
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean)
        .flatMap((line) => {
          try {
            return [JSON.parse(line) as RunEvent];
          } catch {
            return [];
          }
        });
      setEvents(parsed.filter((event) => HUMAN_EVENTS.has(event.event ?? "")).slice(-80));
    } catch {
      setEvents([]);
    }
    try {
      const response = await fetch("/data/control/rejected");
      const listing = response.ok ? await response.json() : { entries: [] };
      const names: string[] = (listing.entries ?? [])
        .map((entry: { name?: string }) => entry.name ?? "")
        .filter((name: string) => name.endsWith(".reason.json"));
      const items: RejectedEntry[] = [];
      for (const name of names.slice(-10)) {
        try {
          const reasonResponse = await fetch(`/data/control/rejected/${encodeURIComponent(name)}`);
          const data = reasonResponse.ok ? await reasonResponse.json() : {};
          items.push({
            name: name.replace(/\.reason\.json$/, ".json"),
            code: data.code,
            message: data.message,
          });
        } catch {
          items.push({ name: name.replace(/\.reason\.json$/, ".json") });
        }
      }
      setRejected(items.reverse());
    } catch {
      setRejected([]);
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 1000);
    return () => clearInterval(timer);
  }, [load]);

  const requests = state?.human?.requests ?? [];
  const pending = requests.filter((request) => PENDING.has(request.status ?? ""));
  const humanEvents = events;

  return (
    <main>
      <h1>SE run view</h1>
      <p>
        run: {state?.run_id ?? "—"} · status: {state?.status ?? "—"}
        {state?.status === "waiting_human" ? " — waiting for human" : ""} · pending human{" "}
        {pending.length}
      </p>
      <section>
        <h2>Tasks</h2>
        <ul>
          {(state?.tasks ?? []).map((task) => (
            <li key={task.id}>
              {task.id} <small>{task.kind}</small> — <strong>{task.status}</strong>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>Pending human nodes</h2>
        {pending.length === 0 ? <p>none</p> : null}
        {pending.map((request) => (
          <HumanRequestCard
            key={request.request_id ?? `${request.task_id}-${request.node_id}`}
            request={request}
            onDone={load}
          />
        ))}
      </section>
      <section>
        <h2>Human decisions</h2>
        <ul>
          {requests
            .filter((request) => !PENDING.has(request.status ?? ""))
            .map((request) => (
              <li key={request.request_id ?? `${request.task_id}-${request.node_id}`}>
                {request.task_id} · {request.node_id} · {request.status} ·{" "}
                {request.action ?? "—"} · role {request.role ?? "—"} · {request.reason ?? "—"}
                {request.input ? ` · input: ${request.input}` : ""}
                {request.via ? ` · via ${request.via}` : ""}
              </li>
            ))}
        </ul>
      </section>
      <section>
        <h2>Human events</h2>
        <ul>
          {humanEvents.map((event, index) => (
            <li key={`${event.seq}-${event.event}-${index}`}>
              #{event.seq} {event.event} {event.task_id ?? ""} {event.node_id ?? ""}{" "}
              {event.action ?? ""} {event.default_action ?? ""} {event.reason ?? ""}{" "}
              {event.input ? `input: ${event.input}` : ""}
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>Rejected commands</h2>
        {rejected.length === 0 ? <p>none</p> : null}
        <ul>
          {rejected.map((item) => (
            <li key={item.name}>
              {item.name} → {item.code ?? "rejected (no reason)"} {item.message ?? ""}
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
