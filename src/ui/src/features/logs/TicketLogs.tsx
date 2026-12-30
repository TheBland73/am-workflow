/** Selected ticket logs panel (spec-ui §2.2 / §3.1): logs/<ticket>/result.json + *.log/*.txt. */

import { useEffect, useState } from "react";
import { getDir, getText } from "../../api";
import { useApiBase } from "../../state";

type ResultState =
  | { kind: "ok"; text: string }
  | { kind: "missing" }
  | { kind: "unparsed"; raw: string };

interface TicketLogsData {
  ticketId: string;
  result: ResultState;
  files: Array<{ name: string; text: string }>;
}

const SAFE_TICKET_ID = /^[A-Za-z0-9._-]+$/;

function safeTicketId(value: string | null): string | null {
  if (!value || value === "." || value === ".." || value.startsWith(".")) return null;
  return SAFE_TICKET_ID.test(value) ? value : null;
}

function isLogFile(name: string): boolean {
  if (name === "" || name.startsWith(".") || name.includes("/") || name.includes("\\")) return false;
  return name.endsWith(".log") || name.endsWith(".txt");
}

function stripBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

function parseResult(raw: string): ResultState {
  try {
    const parsed: unknown = JSON.parse(stripBom(raw));
    return { kind: "ok", text: JSON.stringify(parsed, null, 2) };
  } catch {
    return { kind: "unparsed", raw };
  }
}

export function TicketLogs({ ticketId }: { ticketId: string | null }) {
  const apiBase = useApiBase();
  const [data, setData] = useState<TicketLogsData | null>(null);

  useEffect(() => {
    const id = safeTicketId(ticketId);
    if (!id) {
      setData(null);
      return;
    }
    let cancelled = false;
    setData(null);
    const options = apiBase ? { baseUrl: apiBase } : {};
    void (async () => {
      let entries;
      try {
        entries = await getDir(`logs/${id}`, options);
      } catch {
        if (!cancelled) setData(null);
        return;
      }
      if (cancelled) return;
      const fileEntries = entries.filter((entry) => entry.type === "file");
      const logNames = fileEntries
        .map((entry) => entry.name)
        .filter(isLogFile)
        .sort((a, b) => a.localeCompare(b));
      const hasResult = fileEntries.some((entry) => entry.name === "result.json");
      if (!hasResult && logNames.length === 0) {
        setData(null);
        return;
      }
      let result: ResultState = { kind: "missing" };
      if (hasResult) {
        try {
          result = parseResult(await getText(`logs/${id}/result.json`, options));
        } catch {
          result = { kind: "missing" };
        }
      }
      const files: Array<{ name: string; text: string }> = [];
      for (const name of logNames) {
        if (cancelled) return;
        try {
          files.push({ name, text: await getText(`logs/${id}/${name}`, options) });
        } catch {
          // A file removed between listing and reading is skipped; the rest still render.
        }
      }
      if (cancelled) return;
      if (result.kind === "missing" && files.length === 0) {
        setData(null);
        return;
      }
      setData({ ticketId: id, result, files });
    })();
    return () => {
      cancelled = true;
    };
  }, [ticketId, apiBase]);

  if (!data || data.ticketId !== ticketId) return null;
  return (
    <section data-testid="ticket-logs" className="se-panel">
      <h3 className="se-panel-title">日志 · {data.ticketId}</h3>
      {data.result.kind === "ok" ? (
        <pre data-testid="result-json" className="se-pre">{data.result.text}</pre>
      ) : null}
      {data.result.kind === "unparsed" ? (
        <>
          <div data-testid="logs-unparsed" className="se-warning">unparsed: result.json 解析失败</div>
          <pre className="se-pre">{data.result.raw}</pre>
        </>
      ) : null}
      {data.files.map((file) => (
        <div key={file.name} className="se-log-file">
          <div className="se-muted">{file.name}</div>
          <pre data-testid={`log-file-${file.name}`} className="se-pre">{file.text}</pre>
        </div>
      ))}
    </section>
  );
}
