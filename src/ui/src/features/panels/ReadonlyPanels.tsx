/** Read-only run panels: changelog, manifest, quarantine, rejected (spec-ui §2.2, §3.1, §5.4). */

import { useEffect, useState } from "react";
import { getDir, getText, type DirEntry } from "../../api";
import {
  changelogSummary,
  groupRejected,
  isPlainObject,
  MANIFEST_EVALUATION_FIELDS,
  manifestEvaluationValue,
  manifestRoleViews,
  manifestVersions,
  parseChangelog,
  stripBom,
  type ChangelogRow,
  type RunState,
} from "../../domain";
import { useApiBase, type DirStatus, type RunSnapshot } from "../../state";
import { ArtifactsPanel } from "./ArtifactsPanel";

function optionsFor(apiBase: string): { baseUrl?: string } {
  return apiBase ? { baseUrl: apiBase } : {};
}

function ChangelogPanel() {
  const apiBase = useApiBase();
  const [rows, setRows] = useState<ChangelogRow[] | null>(null);
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      let text = "";
      try {
        text = await getText("artifacts/changelog.ndjson", optionsFor(apiBase));
      } catch {
        text = "";
      }
      if (!cancelled) setRows(parseChangelog(text));
    })();
    return () => {
      cancelled = true;
    };
  }, [apiBase]);
  return (
    <section data-testid="changelog-panel" className="se-panel">
      <h3 className="se-panel-title">changelog</h3>
      {rows === null ? null : rows.length === 0 ? (
        <div data-testid="changelog-empty">not produced</div>
      ) : (
        <ul className="se-changelog">
          {rows.map((row) => (
            <li key={`${row.seq}-${row.line}`} data-testid={`changelog-row-${row.seq}`}>
              {changelogSummary(row.raw)}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ManifestPanel({ manifest }: { manifest: Record<string, unknown> | null }) {
  if (!manifest) {
    return (
      <section data-testid="manifest-panel" className="se-panel">
        <h3 className="se-panel-title">manifest</h3>
        <div data-testid="manifest-unavailable">manifest unavailable</div>
      </section>
    );
  }
  const roles = manifestRoleViews(manifest);
  const versions = manifestVersions(manifest);
  return (
    <section data-testid="manifest-panel" className="se-panel">
      <h3 className="se-panel-title">manifest</h3>
      {roles.map((role) => (
        <div
          key={role.role}
          data-testid={`role-${role.role}`}
          data-model={role.model}
          data-executor={role.executor}
        >
          {role.model} · {role.executor}
        </div>
      ))}
      {versions.map(([key, value]) => (
        <div key={key} data-testid={`version-${key}`}>{key}: {value}</div>
      ))}
      {MANIFEST_EVALUATION_FIELDS.map((field) => (
        <div key={field} data-testid={`manifest-evaluation-${field}`}>
          {field}: {manifestEvaluationValue(manifest, field)}
        </div>
      ))}
    </section>
  );
}

function QuarantinePanel({
  quarantine,
  status,
  state,
}: {
  quarantine: DirEntry[];
  status: DirStatus;
  state: RunState | null;
}) {
  const apiBase = useApiBase();
  const dirNames = quarantine.filter((entry) => entry.type === "dir").map((entry) => entry.name);
  const signature = dirNames.join("\u0000");
  const [filesByTask, setFilesByTask] = useState<Record<string, string[]>>({});

  useEffect(() => {
    if (dirNames.length === 0) {
      setFilesByTask({});
      return;
    }
    let cancelled = false;
    void (async () => {
      const next: Record<string, string[]> = {};
      for (const name of dirNames) {
        try {
          const entries = await getDir(`quarantine/${name}`, optionsFor(apiBase));
          next[name] = entries.filter((entry) => entry.type === "file").map((entry) => entry.name);
        } catch {
          next[name] = [];
        }
      }
      if (!cancelled) setFilesByTask(next);
    })();
    return () => {
      cancelled = true;
    };
    // signature captures dirNames content.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, apiBase]);

  const tasks: RunState["tasks"] = Array.isArray(state?.tasks) ? state.tasks : [];
  const needsHuman = tasks
    .filter((task) => isPlainObject(task) && task.status === "NEEDS_HUMAN" && typeof task.id === "string")
    .map((task) => String(task.id));

  if (status === "unreadable") {
    return (
      <section data-testid="quarantine-panel" className="se-panel">
        <h3 className="se-panel-title">quarantine</h3>
        <div className="se-warning">quarantine unavailable</div>
      </section>
    );
  }
  if (dirNames.length === 0 && needsHuman.length === 0) return null;
  return (
    <section data-testid="quarantine-panel" className="se-panel">
      <h3 className="se-panel-title">quarantine</h3>
      {needsHuman.map((id) => (
        <div key={`nh-${id}`} data-testid={`needs-human-${id}`}>NEEDS_HUMAN · {id}</div>
      ))}
      {dirNames.map((name) => (
        <div key={`q-${name}`} data-testid={`quarantine-${name}`}>
          {name}: {(filesByTask[name] ?? []).join(", ")}
        </div>
      ))}
    </section>
  );
}

interface RejectedRow {
  base: string;
  commandText: string;
  reasonKind: "ok" | "missing" | "unparsed";
  reasonRaw: string;
}

function RejectedPanel({ rejected }: { rejected: DirEntry[] }) {
  const apiBase = useApiBase();
  const groups = groupRejected(rejected);
  const signature = JSON.stringify(groups);
  const [rows, setRows] = useState<RejectedRow[]>([]);

  useEffect(() => {
    if (groups.length === 0) {
      setRows([]);
      return;
    }
    let cancelled = false;
    void (async () => {
      const options = optionsFor(apiBase);
      const next: RejectedRow[] = [];
      for (const group of groups) {
        let commandText = "";
        if (group.commandFile) {
          try {
            commandText = await getText(`control/rejected/${group.commandFile}`, options);
          } catch {
            commandText = "";
          }
        }
        let reasonKind: RejectedRow["reasonKind"] = "missing";
        let reasonRaw = "";
        if (group.reasonFile) {
          try {
            reasonRaw = await getText(`control/rejected/${group.reasonFile}`, options);
            reasonKind = isPlainObject(JSON.parse(stripBom(reasonRaw))) ? "ok" : "unparsed";
          } catch {
            reasonKind = "unparsed";
          }
        }
        next.push({ base: group.base, commandText, reasonKind, reasonRaw });
      }
      if (!cancelled) setRows(next);
    })();
    return () => {
      cancelled = true;
    };
    // signature captures groups content.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, apiBase]);

  const currentBases = new Set(groups.map((group) => group.base));
  const visible = rows.filter((row) => currentBases.has(row.base));
  if (visible.length === 0) return null;
  return (
    <section data-testid="rejected-panel" className="se-panel">
      <h3 className="se-panel-title">rejected commands</h3>
      {visible.map((row) => (
        <div key={row.base} data-testid={`rejected-${row.base}`} data-reason={row.reasonKind}>
          <div className="se-muted">{row.base}</div>
          <pre className="se-pre">{row.commandText}</pre>
          {row.reasonKind === "missing" ? (
            <div>rejected (no reason)</div>
          ) : (
            <pre className="se-pre">{row.reasonRaw}</pre>
          )}
        </div>
      ))}
    </section>
  );
}

export function ReadonlyPanels({ snapshot }: { snapshot: RunSnapshot }) {
  const state = snapshot.state;
  const taskIds: string[] = [];
  for (const task of Array.isArray(state?.tasks) ? state.tasks : []) {
    if (isPlainObject(task) && typeof task.id === "string" && !taskIds.includes(task.id)) {
      taskIds.push(task.id);
    }
  }
  return (
    <div className="se-readonly-panels">
      <ChangelogPanel />
      <ArtifactsPanel taskIds={taskIds} />
      <ManifestPanel manifest={snapshot.manifest} />
      <QuarantinePanel quarantine={snapshot.quarantine} status={snapshot.quarantineStatus} state={state} />
      <RejectedPanel rejected={snapshot.rejected} />
    </div>
  );
}
