/**
 * Runtime ticket terminology is fixed by the project glossary: a ticket is a
 * single executor call ("票"), while a task item ("任务项") owns task_id.
 * Keep UI copy from drifting back to the development-layer alias "工单".
 */
import { describe, expect, it } from "vitest";
import type { LocalReceiptLedger } from "../../../shared/local-receipts.ts";
import { EVIDENCE_CATEGORIES } from "../modules/evidence/model.ts";
import { projectLocal } from "../modules/interventions/history.ts";

const productionSources = import.meta.glob("../**/*.{ts,tsx}", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

describe("runtime ticket terminology", () => {
  it("uses 票 rather than the development-layer 工单 or the stray alias 票据 in production UI copy", () => {
    const entries = Object.entries(productionSources).filter(
      ([file]) => !file.includes("/__tests__/") && !/\.test\.[^/]+$/.test(file),
    );
    expect(entries.length).toBeGreaterThan(0);
    for (const [file, source] of entries) {
      expect(source, file).not.toMatch(/工单|票据/);
    }
  });

  it("labels ticket evidence as 票 and control-command task fields as 任务项", () => {
    const logs = EVIDENCE_CATEGORIES.find((category) => category.id === "logs");
    expect(logs?.note).toContain("按票归档");

    const ledger: LocalReceiptLedger = {
      runId: "run-terminology",
      source: "local_non_authoritative",
      readable: true,
      receipts: [{
        id: "receipt-1",
        runId: "run-terminology",
        actionKey: "00000000-0000-4000-8000-000000000001",
        action: {
          type: "rerun-ticket",
          taskId: "T1.4",
          evaluationId: null,
          decision: null,
          killRunning: null,
          reason: "operator requested rerun",
          requiredChanges: [],
        },
        outcome: "submitted",
        httpStatus: 202,
        code: null,
        message: "已写入命令文件",
        recordedAt: "2026-12-28T12:00:00Z",
      }],
      droppedCount: 0,
      limits: { perRun: 200, total: 2000 },
      message: null,
    };
    const [entry] = projectLocal(ledger, [], []);
    expect(entry?.title).toBe("重跑任务项 · 本机操作回执");
    expect(entry?.fields).toContainEqual({ label: "任务项", value: "T1.4" });
    expect(entry?.fields.map((field) => field.label)).not.toContain("工单");
  });
});
