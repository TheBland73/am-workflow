import type { TimelineView } from "../../domain";

export function Timeline({ view }: { view: TimelineView }) {
  const count = (id: string, label: string, value: number) => (
    <div data-testid={id} data-count={String(value)}>{label}: {value}</div>
  );
  return (
    <section data-testid="timeline" className="se-timeline">
      {view.disabled ? <div data-testid="timeline-disabled">{view.disabled}</div> : null}
      <div data-testid="events-offset" data-offset={String(view.offset)}>offset: {view.offset}</div>
      {count("events-bad", "解析失败", view.bad)}
      {count("events-unknown", "未知事件", view.unknown)}
      {count("events-run-mismatch", "run_id 不匹配", view.runMismatch)}
      {count("events-duplicate", "重复事件", view.duplicate)}
      {count("events-unconfirmed", "未确认事件", view.unconfirmed.length)}
      {view.folded.length > 0 ? (
        <div data-testid="events-folded">
          {view.folded.map((event) => (
            <div
              key={`${event.seq}-${event.order}`}
              data-testid={`folded-event-${event.seq}`}
              data-seq={String(event.seq)}
              data-event={event.event}
            >
              {event.event} (seq {event.seq})
            </div>
          ))}
        </div>
      ) : null}
      {view.disabled === null && view.waiting ? <div data-testid="events-waiting">等待事件</div> : null}
      {view.disabled === null && view.empty ? <div data-testid="timeline-empty">no events</div> : null}
      {view.disabled === null ? (
        <ul className="se-events">
          {view.visible.map((event) => (
            <li
              key={`${event.seq}-${event.order}`}
              data-testid={`event-${event.seq}`}
              data-seq={String(event.seq)}
              data-event={event.event}
            >
              <span>{typeof event.ts === "string" && event.ts.length > 0 ? event.ts : "—"}</span>{" "}
              <span>{event.event}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
