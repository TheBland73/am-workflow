/** Read-only artifacts panel (spec-ui §2.2 / spec-doc-contracts §1-§3). */

import { useEffect, useState } from "react";
import { getDir, getText } from "../../api";
import { DOC_STATUS_WARNING, NINE_ARTIFACTS, parseDocStatus, type DocStatus } from "../../domain";
import { useApiBase } from "../../state";

type ArtifactStatus = "produced" | "not produced" | "unreadable";

interface ArtifactRow {
  testId: string;
  label: string;
  status: ArtifactStatus;
  docStatus: DocStatus | null;
}

export function ArtifactsPanel({ taskIds }: { taskIds: string[] }) {
  const apiBase = useApiBase();
  const taskSignature = taskIds.join("\u0000");
  const [rows, setRows] = useState<ArtifactRow[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    const options = apiBase ? { baseUrl: apiBase } : {};
    void (async () => {
      let listing: Awaited<ReturnType<typeof getDir>> = [];
      try {
        listing = await getDir("artifacts", options);
      } catch {
        listing = [];
      }
      const flat = new Set(
        listing
          .filter((entry) => entry.type === "file" && (NINE_ARTIFACTS as readonly string[]).includes(entry.name))
          .map((entry) => entry.name),
      );
      if (cancelled) return;
      let reviewFiles = new Set<string>();
      if (listing.some((entry) => entry.type === "dir" && entry.name === "review")) {
        try {
          const reviewListing = await getDir("artifacts/review", options);
          reviewFiles = new Set(reviewListing.filter((entry) => entry.type === "file").map((entry) => entry.name));
        } catch {
          reviewFiles = new Set();
        }
      }
      if (cancelled) return;
      const readOne = async (testId: string, label: string, path: string, exists: boolean): Promise<ArtifactRow> => {
        if (!exists) return { testId, label, status: "not produced", docStatus: null };
        try {
          const text = await getText(path, options);
          return { testId, label, status: "produced", docStatus: parseDocStatus(text) };
        } catch {
          return { testId, label, status: "unreadable", docStatus: null };
        }
      };
      const next: ArtifactRow[] = [];
      for (const name of NINE_ARTIFACTS) {
        if (cancelled) return;
        next.push(await readOne(`artifact-${name}`, name, `artifacts/${name}`, flat.has(name)));
      }
      for (const id of taskIds) {
        if (cancelled) return;
        next.push(await readOne(`artifact-review-${id}`, `review/${id}.md`, `artifacts/review/${id}.md`, reviewFiles.has(`${id}.md`)));
      }
      if (!cancelled) setRows(next);
    })();
    return () => {
      cancelled = true;
    };
    // taskSignature captures taskIds content; taskIds array identity changes per render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase, taskSignature]);

  return (
    <section data-testid="artifacts-panel" className="se-panel">
      <h3 className="se-panel-title">artifacts</h3>
      {rows === null ? null : rows.map((row) => (
        <div
          key={row.testId}
          data-testid={row.testId}
          data-status={row.status}
          data-doc-status={row.docStatus ?? "unknown"}
          className="se-artifact-row"
        >
          <span>{row.label}</span> <span className="se-badge">{row.status}</span>{" "}
          {row.docStatus ? (
            <span className="se-badge">doc:{row.docStatus}</span>
          ) : (
            <>
              <span className="se-badge">—</span>
              <span className="se-warning">{DOC_STATUS_WARNING}</span>
            </>
          )}
        </div>
      ))}
    </section>
  );
}
