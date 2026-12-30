import { describe, expect, it } from "vitest";
import {
  isAllowedRunDataPath,
  isValidRunId,
  parseRunJson,
  RUN_DATA_DIRECTORIES,
  RUN_DATA_TOP_FILES,
  stripRunDataBom,
  type RunDataPort,
  type RunDataResult,
} from "../core/run/index.ts";

describe("#92 RunDataPort contract and safe paths", () => {
  it("allows only the published files and their directories", () => {
    for (const path of ["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"]) {
      expect(isAllowedRunDataPath(path)).toBe(true);
      expect(RUN_DATA_TOP_FILES.has(path)).toBe(true);
    }
    for (const path of [
      "artifacts",
      "artifacts/review/T1.1.md",
      "evaluations/eval-0001/request.json",
      "evaluations/eval-0001/reviews/requirement.json",
      "acceptances/acceptance-0001.json",
      "targets/goal.json",
      "logs/ticket-a/result.json",
      "control/rejected",
      "control/rejected/id.reason.json",
    ]) {
      expect(isAllowedRunDataPath(path), path).toBe(true);
    }
    expect(Object.isFrozen(RUN_DATA_DIRECTORIES)).toBe(true);
  });

  it.each([
    "",
    "/state.json",
    "state.json/",
    "STATE.JSON",
    "state.json ",
    "../state.json",
    "state.json/..",
    "./state.json",
    "artifacts/../state.json",
    "artifacts\\review\\a.md",
    "artifacts//a.md",
    "artifacts/./a.md",
    "artifacts/.secret",
    "control",
    "control/command.json",
    "control/done/x.json",
    "project/state.json",
    ".se/config.json",
    "quarantine/a\0b",
    "unknown.json",
    "artifacts/",
    null,
    undefined,
    42,
  ])("rejects unsafe or unpublished path %j", (path) => {
    expect(isAllowedRunDataPath(path)).toBe(false);
  });

  it("uses the shared run id grammar", () => {
    expect(isValidRunId("20261222T171936000000Z-abcdef12")).toBe(true);
    expect(isValidRunId("run_A.1-2")).toBe(true);
    for (const id of ["", "../run", "a/b", ".hidden", "-start", "a\\b", "a".repeat(129), null]) {
      expect(isValidRunId(id), String(id)).toBe(false);
    }
  });

  it("parses JSON after stripping one UTF-8 BOM and reports malformed input", () => {
    expect(stripRunDataBom("\ufeff{\"ok\":true}")).toBe("{\"ok\":true}");
    expect(stripRunDataBom("plain")).toBe("plain");
    expect(parseRunJson("\ufeff{\"任务\":1}")).toEqual({ ok: true, value: { 任务: 1 } });
    const broken = parseRunJson("{broken");
    expect(broken.ok).toBe(false);
    if (!broken.ok) {
      expect(broken.error.kind).toBe("malformed");
      expect(broken.error.message.length).toBeGreaterThan(0);
    }
  });

  it("has a seven-method read-only port and discriminated results", async () => {
    const port: RunDataPort = {
      listRuns: async () => ({ ok: true, data: [] }),
      getRun: async () => ({ ok: false, error: { kind: "missing", message: "gone" } }),
      getCapabilities: async () => ({ ok: true, data: { flags: {} } }),
      readText: async () => ({ ok: true, data: "" }),
      readJson: async () => ({ ok: true, data: {} }),
      listDirectory: async () => ({ ok: true, data: { path: "artifacts", entries: [] } }),
      readEvents: async () => ({ ok: true, data: { text: "", nextCursor: { offset: 0 }, reset: false } }),
    };
    const result: RunDataResult<unknown> = await port.getRun("missing-run");
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error.kind).toBe("missing");
    expect((await port.readEvents("r", null)).ok).toBe(true);
  });
});
