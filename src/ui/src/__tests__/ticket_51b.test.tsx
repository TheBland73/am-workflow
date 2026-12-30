import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  createRunDir,
  renderApp,
  startServer,
  writeJson,
  writeText,
  type RunDir,
  type StartedServer,
} from "../test-utils/harness";

type Disposer = () => void | Promise<void>;
let disposers: Disposer[] = [];

function track<T extends Disposer>(dispose: T): T {
  disposers.push(dispose);
  return dispose;
}

function setupRun(prefix: string): RunDir {
  const run = createRunDir(prefix);
  track(run.cleanup);
  return run;
}

async function startTrackedServer(run: RunDir): Promise<StartedServer> {
  const server = await startServer(run.runsDir, run.runId);
  track(() => server.close());
  return server;
}

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  const pending = disposers;
  disposers = [];
  for (const dispose of pending.reverse()) {
    try {
      await dispose();
    } catch {
      // 清理尽力而为，不掩盖测试断言。
    }
  }
});

const POLL = 20;
const WAIT = 2000;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function minimalGraph(tasks: Array<{ id: string; phase?: string }> = []) {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks };
}

function baseState(runId: string, overrides: Record<string, unknown> = {}) {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [], ...overrides };
}

function writeCommon(run: RunDir, overrides: Record<string, unknown> = {}, graphTasks: Array<{ id: string; phase?: string }> = []) {
  writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, overrides));
  writeJson(path.join(run.runDir, "graph.json"), minimalGraph(graphTasks));
}

function frontmatter(fields: Record<string, string | string[]>, body = "# body\n"): string {
  const lines = ["---"];
  for (const [key, value] of Object.entries(fields)) {
    lines.push(Array.isArray(value) ? `${key}: [${value.join(", ")}]` : `${key}: ${value}`);
  }
  lines.push("---", "", body);
  return lines.join("\n");
}

function md(docStatus: string | undefined, type: string, body = "# body\n"): string {
  const fields: Record<string, string | string[]> = {
    doc_id: type,
    type,
    version: "a1b2c3d4",
    depends_on: [],
    author_role: "pm",
    created_at: "2026-12-19T10:00:00Z",
  };
  if (docStatus !== undefined) fields.doc_status = docStatus;
  return frontmatter(fields, body);
}

function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function waitAttr(id: string, attr: string, expected: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.getAttribute(attr)).toBe(expected);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitText(id: string, text: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.textContent ?? "").toContain(text);
  }, { timeout });
  return matched as HTMLElement;
}

interface FetchCall {
  url: string;
  method: string;
}

function errorResponse(status: number): Response {
  return {
    ok: false,
    status,
    text: async () => JSON.stringify({ ok: false, error: { code: "READ_FAILED", message: "stubbed failure" } }),
  } as unknown as Response;
}

function installFetchSpy(intercept?: (url: string) => Response | null): FetchCall[] {
  const calls: FetchCall[] = [];
  const realFetch = globalThis.fetch.bind(globalThis);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    calls.push({ url, method: (init?.method ?? "GET").toUpperCase() });
    const stub = intercept?.(url) ?? null;
    if (stub) return stub;
    return realFetch(input, init);
  });
  return calls;
}

function forbiddenEditControls(container: HTMLElement): number {
  return container.querySelectorAll("button, input, textarea, select").length;
}

function snapshotTree(root: string): Record<string, string> {
  const result: Record<string, string> = {};
  const walk = (dir: string, rel: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const next = rel ? `${rel}/${entry.name}` : entry.name;
      if (entry.isDirectory()) walk(full, next);
      else result[next] = fs.readFileSync(full, "utf8");
    }
  };
  walk(root, "");
  return result;
}

describe("changelog.ndjson panel (spec-ui §2.2, spec-doc-contracts §3.9)", () => {
  it("shows changelog-empty with not produced when changelog.ndjson is missing", async () => {
    const run = setupRun("se-ui-51b-changelog-missing-");
    writeCommon(run);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("changelog-panel");
    const empty = await waitText("changelog-empty", "not produced");
    expect(empty.textContent ?? "").toContain("not produced");
    expect(screen.queryAllByTestId(/^changelog-row-/)).toHaveLength(0);
  });

  it("shows changelog-empty with not produced when changelog.ndjson is empty", async () => {
    const run = setupRun("se-ui-51b-changelog-empty-");
    writeCommon(run);
    writeText(path.join(run.runDir, "artifacts", "changelog.ndjson"), "");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("changelog-panel");
    await waitText("changelog-empty", "not produced");
    expect(screen.queryAllByTestId(/^changelog-row-/)).toHaveLength(0);
  });

  it("renders changelog rows by seq/file order with key field values and no edit controls", async () => {
    const run = setupRun("se-ui-51b-changelog-rows-");
    writeCommon(run);
    const rows = [
      {
        seq: 1, ts: "2026-12-19T10:00:01Z", task_id: "T2.1", ticket_id: "T2.1-a1-N_code", attempt: 1,
        agent_role: "coder", status: "SUCCESS",
        files_modified: [{ path: "src/alpha.py", change: "created" }],
        reason: "TC-01", commit: "aaaa1111", source: "code",
      },
      {
        seq: 2, ts: "2026-12-19T10:00:02Z", task_id: "T2.2", ticket_id: "T2.2-a1-N_code", attempt: 1,
        agent_role: "fixer", status: "FIXED",
        files_modified: [{ path: "src/beta.py", change: "modified" }],
        reason: "TC-02", commit: "bbbb2222", source: "code",
      },
      {
        seq: 3, ts: "2026-12-19T10:00:03Z", task_id: "T2.3", ticket_id: "T2.3-a1-N_code", attempt: 2,
        agent_role: "orchestrator", status: "HUMAN_ACCEPT",
        files_modified: [{ path: "src/gamma.py", change: "deleted" }],
        reason: "TC-03", commit: "cccc3333", source: "code",
      },
    ];
    writeText(
      path.join(run.runDir, "artifacts", "changelog.ndjson"),
      `${rows.map((row) => JSON.stringify(row)).join("\n")}\n`,
    );

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const panel = await findTestId("changelog-panel");
    await findTestId("changelog-row-1");
    await findTestId("changelog-row-2");
    await findTestId("changelog-row-3");
    expect(screen.queryByTestId("changelog-empty")).toBeNull();

    const rendered = screen.getAllByTestId(/^changelog-row-\d+$/);
    expect(rendered.map((el) => el.getAttribute("data-testid"))).toEqual([
      "changelog-row-1", "changelog-row-2", "changelog-row-3",
    ]);
    const row1Text = rendered[0].textContent ?? "";
    expect(row1Text).toContain("T2.1");
    expect(row1Text).toContain("SUCCESS");
    expect(row1Text).toContain("aaaa1111");
    expect(row1Text).toContain("coder");
    expect(row1Text).toContain("TC-01");
    expect(row1Text).toContain("src/alpha.py");
    const row2Text = rendered[1].textContent ?? "";
    expect(row2Text).toContain("T2.2");
    expect(row2Text).toContain("FIXED");
    expect(row2Text).toContain("bbbb2222");
    const row3Text = rendered[2].textContent ?? "";
    expect(row3Text).toContain("T2.3");
    expect(row3Text).toContain("HUMAN_ACCEPT");
    expect(row3Text).toContain("cccc3333");

    expect(forbiddenEditControls(panel)).toBe(0);
    expect(within(panel).queryAllByRole("button")).toHaveLength(0);
  });
});

describe("artifacts panel (spec-ui §2.2, spec-doc-contracts §1-§3)", () => {
  const NINE = [
    "proposal.md", "requirement.md", "spec.md", "design.md", "task.md",
    "test.md", "discussion.md", "changelog.ndjson", "CHANGELOG.md",
  ];

  it("renders nine fixed artifacts, review files, doc_status badges, unknown-status warnings and ignores unknown files", async () => {
    const run = setupRun("se-ui-51b-artifacts-basic-");
    const calls = installFetchSpy();
    writeCommon(run, {
      tasks: [
        { id: "T2.1", status: "DONE", attempt: 1, attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }] },
        { id: "T2.2", status: "DONE", attempt: 1, attempts: [{ attempt_no: 1, ticket_ids: ["T2.2-a1-N_code"] }] },
      ],
      tickets: [
        { id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "DONE" },
        { id: "T2.2-a1-N_code", task_id: "T2.2", attempt_no: 1, status: "DONE" },
      ],
    }, [
      { id: "T2.1", phase: "coding" }, { id: "T2.2", phase: "coding" },
    ]);
    const artifacts = path.join(run.runDir, "artifacts");
    writeText(path.join(artifacts, "proposal.md"), md("draft", "proposal", "# Proposal\nPROPOSAL-BODY-MARKER\n"));
    writeText(path.join(artifacts, "requirement.md"), md("approved", "requirement"));
    writeText(path.join(artifacts, "spec.md"), md("frozen", "spec"));
    writeText(path.join(artifacts, "design.md"), md("archived", "design"));
    writeText(path.join(artifacts, "task.md"), md(undefined, "task"));
    // test.md / discussion.md intentionally missing.
    writeText(path.join(artifacts, "changelog.ndjson"), `${JSON.stringify({ seq: 1, task_id: "T2.1" })}\n`);
    writeText(path.join(artifacts, "CHANGELOG.md"), "# Changelog\n");
    writeText(path.join(artifacts, "review", "T2.1.md"), frontmatter({
      doc_id: "review-t2-1",
      type: "review",
      doc_status: "approved",
      version: "a1b2c3d4",
      depends_on: [],
      author_role: "reviewer",
      created_at: "2026-12-19T10:00:00Z",
      task_id: "T2.1",
      attempt: "1",
    }, "# Review\n"));
    // Unknown files / unknown subdirectories must neither render nor be read.
    writeText(path.join(artifacts, "other.md"), "IGNORED-ARTIFACT-SENTINEL");
    writeText(path.join(artifacts, "misc", "secret.md"), "IGNORED-SUBDIR-SENTINEL");
    writeText(path.join(artifacts, "review", "notes.txt"), "IGNORED-REVIEW-FILE-SENTINEL");
    writeText(path.join(artifacts, "review", "sub", "evil.md"), "IGNORED-REVIEW-SUBDIR-SENTINEL");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const panel = await findTestId("artifacts-panel");
    await findTestId("artifact-proposal.md");

    // 九类固定平铺文件名全部渲染，缺失的为 not produced。
    for (const name of NINE) {
      expect(screen.getByTestId(`artifact-${name}`), name).toBeTruthy();
    }
    const statusOf = (id: string) => screen.getByTestId(id).getAttribute("data-status");
    expect(statusOf("artifact-proposal.md")).toBe("produced");
    expect(statusOf("artifact-requirement.md")).toBe("produced");
    expect(statusOf("artifact-spec.md")).toBe("produced");
    expect(statusOf("artifact-design.md")).toBe("produced");
    expect(statusOf("artifact-task.md")).toBe("produced");
    expect(statusOf("artifact-test.md")).toBe("not produced");
    expect(statusOf("artifact-discussion.md")).toBe("not produced");
    expect(statusOf("artifact-changelog.ndjson")).toBe("produced");
    expect(statusOf("artifact-CHANGELOG.md")).toBe("produced");

    // doc_status 三态 + doc:<status> 徽章文本。
    const expectDocStatus = (id: string, status: string) => {
      const el = screen.getByTestId(id);
      expect(el.getAttribute("data-doc-status"), id).toBe(status);
      expect(el.textContent ?? "").toContain(`doc:${status}`);
    };
    expectDocStatus("artifact-proposal.md", "draft");
    expectDocStatus("artifact-requirement.md", "approved");
    expectDocStatus("artifact-spec.md", "frozen");

    // 非法值 / 缺字段 → unknown + — + 警告，不发明第四态。
    for (const id of ["artifact-design.md", "artifact-task.md"]) {
      const el = screen.getByTestId(id);
      expect(el.getAttribute("data-doc-status"), id).toBe("unknown");
      const text = el.textContent ?? "";
      expect(text, id).toContain("—");
      expect(text, id).toMatch(/未知|警告|warn|invalid|unknown|⚠/i);
      expect(text, id).not.toContain("doc:archived");
      expect(text, id).not.toContain("doc:in_review");
    }
    const allDocStatuses = Array.from(panel.querySelectorAll("[data-doc-status]"))
      .map((el) => el.getAttribute("data-doc-status"));
    expect(allDocStatuses.length).toBeGreaterThanOrEqual(6);
    for (const value of allDocStatuses) {
      expect(["draft", "approved", "frozen", "unknown"]).toContain(value);
    }

    // review/<task-id>.md：已存在 produced + doc_status；缺失的已知任务 not produced。
    const reviewProduced = await findTestId("artifact-review-T2.1");
    expect(reviewProduced.getAttribute("data-status")).toBe("produced");
    expect(reviewProduced.getAttribute("data-doc-status")).toBe("approved");
    expect(reviewProduced.textContent ?? "").toContain("doc:approved");
    const reviewMissing = await findTestId("artifact-review-T2.2");
    expect(reviewMissing.getAttribute("data-status")).toBe("not produced");

    // 未知文件 / 未知子目录被忽略，内容不得进入面板，也不得被请求。
    const text = panel.textContent ?? "";
    expect(text).not.toContain("IGNORED-ARTIFACT-SENTINEL");
    expect(text).not.toContain("IGNORED-SUBDIR-SENTINEL");
    expect(text).not.toContain("IGNORED-REVIEW-FILE-SENTINEL");
    expect(text).not.toContain("IGNORED-REVIEW-SUBDIR-SENTINEL");
    expect(screen.queryByTestId("artifact-other.md")).toBeNull();
    expect(screen.queryByTestId("artifact-review-notes")).toBeNull();
    expect(screen.queryByTestId("artifact-review-evil")).toBeNull();
    const requested = calls.map((call) => new URL(call.url).pathname);
    expect(requested.some((p) => p.includes("/data/artifacts/other.md"))).toBe(false);
    expect(requested.some((p) => p.includes("/data/artifacts/misc"))).toBe(false);
    expect(requested.some((p) => p.includes("/data/artifacts/review/notes.txt"))).toBe(false);
    expect(requested.some((p) => p.includes("/data/artifacts/review/sub"))).toBe(false);

    // proposal.md 仅作为只读副本展示，不出现“冻结方案真源 / 已接受”语义。
    expect(text).not.toMatch(/已接受|冻结方案真源|accepted\s+proposal/i);
    expect(forbiddenEditControls(panel)).toBe(0);
  });

  it("marks an unreadable artifact when its fetch fails with 500 and still renders the rest", async () => {
    const run = setupRun("se-ui-51b-artifacts-unreadable-");
    installFetchSpy((url) => {
      const pathname = new URL(url).pathname;
      return pathname === "/data/artifacts/spec.md" ? errorResponse(500) : null;
    });
    writeCommon(run);
    const artifacts = path.join(run.runDir, "artifacts");
    writeText(path.join(artifacts, "proposal.md"), md("draft", "proposal"));
    writeText(path.join(artifacts, "spec.md"), md("approved", "spec"));

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("artifacts-panel");
    const spec = await waitAttr("artifact-spec.md", "data-status", "unreadable");
    expect(spec.getAttribute("data-status")).toBe("unreadable");
    const proposal = await waitAttr("artifact-proposal.md", "data-status", "produced");
    expect(proposal.getAttribute("data-doc-status")).toBe("draft");
    expect(screen.getByTestId("artifact-requirement.md").getAttribute("data-status")).toBe("not produced");
  });
});

describe("manifest panel (spec-ui §2.2, §2.3)", () => {
  const ROLES = ["pm", "architect", "planner", "coder", "tester", "reviewer", "fixer", "evaluator"];

  it("renders whitelisted roles, versions and evaluation fields while skipping unknown roles", async () => {
    const run = setupRun("se-ui-51b-manifest-ok-");
    writeCommon(run);
    const roles = ROLES.map((role) => ({
      role,
      model: `${role}-model-v1`,
      executor: role === "pm" || role === "evaluator" ? "direct" : "cli",
    }));
    roles.push({ role: "ghost", model: "GHOST-MODEL-XYZ", executor: "cli" });
    writeJson(path.join(run.runDir, "manifest.json"), {
      roles,
      versions: { harness: "claude 2.1.341", git: "2.52.0" },
      evaluation: {
        cycle_id: "ecycle-0001",
        policy_version: "se-evaluation-policy-v1",
        template_version: "se.evaluation.report.v1",
        checklist_version: "se-evaluation-checks-v1",
        max_revisions: 2,
      },
    });

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const panel = await findTestId("manifest-panel");
    await findTestId("role-pm");
    for (const role of ROLES) {
      const row = screen.getByTestId(`role-${role}`);
      const expectedModel = `${role}-model-v1`;
      const expectedExecutor = role === "pm" || role === "evaluator" ? "direct" : "cli";
      expect(row.getAttribute("data-model"), role).toBe(expectedModel);
      expect(row.getAttribute("data-executor"), role).toBe(expectedExecutor);
      const text = row.textContent ?? "";
      expect(text).toContain(expectedModel);
      expect(text).toContain(expectedExecutor);
    }
    expect(screen.queryByTestId("role-ghost")).toBeNull();
    expect(panel.textContent ?? "").not.toContain("GHOST-MODEL-XYZ");

    const harness = await findTestId("version-harness");
    expect(harness.textContent ?? "").toContain("harness");
    expect(harness.textContent ?? "").toContain("claude 2.1.341");
    const git = await findTestId("version-git");
    expect(git.textContent ?? "").toContain("git");
    expect(git.textContent ?? "").toContain("2.52.0");

    const evaluationExpectations: Array<[string, string]> = [
      ["manifest-evaluation-cycle_id", "ecycle-0001"],
      ["manifest-evaluation-policy_version", "se-evaluation-policy-v1"],
      ["manifest-evaluation-template_version", "se.evaluation.report.v1"],
      ["manifest-evaluation-checklist_version", "se-evaluation-checks-v1"],
      ["manifest-evaluation-max_revisions", "2"],
    ];
    for (const [id, value] of evaluationExpectations) {
      const el = await findTestId(id);
      expect(el.textContent ?? "", id).toContain(value);
    }
    expect(screen.queryByTestId("manifest-unavailable")).toBeNull();
  });

  it("shows dashes for missing role model/executor, missing versions and missing evaluation fields", async () => {
    const run = setupRun("se-ui-51b-manifest-partial-");
    writeCommon(run);
    writeJson(path.join(run.runDir, "manifest.json"), {
      roles: [
        { role: "pm", model: "PM-MODEL-Z", executor: "direct" },
        { role: "coder", model: "CODER-MODEL-Z", executor: "cli" },
        { role: "fixer", executor: "cli" },
        { role: "evaluator", model: "EVALUATOR-MODEL-Z" },
      ],
      evaluation: { cycle_id: "ecycle-0009" },
    });

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("manifest-panel");
    const pm = await findTestId("role-pm");
    expect(pm.getAttribute("data-model")).toBe("PM-MODEL-Z");
    expect(pm.getAttribute("data-executor")).toBe("direct");
    const fixer = await findTestId("role-fixer");
    expect(fixer.textContent ?? "").toContain("—");
    expect(fixer.textContent ?? "").not.toContain("undefined");
    const evaluator = await findTestId("role-evaluator");
    expect(evaluator.textContent ?? "").toContain("—");
    expect(evaluator.textContent ?? "").not.toContain("undefined");

    // versions 整体缺失：不崩溃，无 version-* 行。
    await findTestId("manifest-evaluation-cycle_id");
    await sleep(80);
    expect(screen.queryAllByTestId(/^version-/)).toHaveLength(0);

    const cycle = await waitText("manifest-evaluation-cycle_id", "ecycle-0009");
    expect(cycle.textContent ?? "").toContain("ecycle-0009");
    for (const id of [
      "manifest-evaluation-policy_version",
      "manifest-evaluation-template_version",
      "manifest-evaluation-checklist_version",
      "manifest-evaluation-max_revisions",
    ]) {
      const el = await findTestId(id);
      expect(el.textContent ?? "", id).toContain("—");
    }
  });

  it("keeps all evaluation fields with dashes when evaluation is missing entirely", async () => {
    const run = setupRun("se-ui-51b-manifest-no-eval-");
    writeCommon(run);
    writeJson(path.join(run.runDir, "manifest.json"), { roles: [] });

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("manifest-panel");
    for (const id of [
      "manifest-evaluation-cycle_id",
      "manifest-evaluation-policy_version",
      "manifest-evaluation-template_version",
      "manifest-evaluation-checklist_version",
      "manifest-evaluation-max_revisions",
    ]) {
      const el = await findTestId(id);
      expect(el.textContent ?? "", id).toContain("—");
      expect(el.textContent ?? "", id).not.toContain("undefined");
    }
    expect(screen.queryAllByTestId(/^version-/)).toHaveLength(0);
    expect(screen.queryAllByTestId(/^role-/)).toHaveLength(0);
  });

  it("shows manifest-unavailable when manifest.json is missing", async () => {
    const run = setupRun("se-ui-51b-manifest-missing-");
    writeCommon(run);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const unavailable = await waitText("manifest-unavailable", "manifest unavailable");
    expect(unavailable.textContent ?? "").toContain("manifest unavailable");
    expect(screen.queryByTestId("role-pm")).toBeNull();
  });

  it("shows manifest-unavailable when manifest.json is invalid JSON", async () => {
    const run = setupRun("se-ui-51b-manifest-invalid-");
    writeCommon(run);
    writeText(path.join(run.runDir, "manifest.json"), "{ not valid manifest json");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const unavailable = await waitText("manifest-unavailable", "manifest unavailable");
    expect(unavailable.textContent ?? "").toContain("manifest unavailable");
    expect(screen.queryByTestId("manifest-evaluation-cycle_id")).toBeNull();
  });
});

describe("quarantine panel (spec-ui §2.2, §3.1)", () => {
  it("lists quarantine task directories and file names without parsing file contents", async () => {
    const run = setupRun("se-ui-51b-quarantine-list-");
    writeCommon(run);
    writeText(path.join(run.runDir, "quarantine", "T2.1", "attempt.log"), "SECRET-LOG-CONTENT");
    writeText(path.join(run.runDir, "quarantine", "T2.1", "notes.txt"), "SECRET-NOTES-CONTENT");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const panel = await findTestId("quarantine-panel");
    const entry = await findTestId("quarantine-T2.1");
    await waitFor(() => {
      const text = entry.textContent ?? "";
      expect(text).toContain("attempt.log");
      expect(text).toContain("notes.txt");
    }, { timeout: WAIT });
    const panelText = panel.textContent ?? "";
    expect(panelText).not.toContain("SECRET-LOG-CONTENT");
    expect(panelText).not.toContain("SECRET-NOTES-CONTENT");
    expect(panelText).not.toContain("quarantine unavailable");
  });

  it("shows NEEDS_HUMAN tasks even when quarantine directory is missing or empty", async () => {
    const run = setupRun("se-ui-51b-quarantine-needs-human-");
    writeCommon(run, {
      tasks: [
        { id: "T1.1", status: "NEEDS_HUMAN", attempt: 2, attempts: [] },
        { id: "T1.2", status: "DONE", attempt: 1, attempts: [] },
      ],
    }, [{ id: "T1.1", phase: "coding" }, { id: "T1.2", phase: "coding" }]);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("quarantine-panel");
    await findTestId("needs-human-T1.1");
    await sleep(80);
    expect(screen.queryByTestId("needs-human-T1.2")).toBeNull();

    // 空 quarantine 目录也仍保留面板与 NEEDS_HUMAN 条目。
    fs.mkdirSync(path.join(run.runDir, "quarantine"), { recursive: true });
    await sleep(120);
    await findTestId("quarantine-panel");
    await findTestId("needs-human-T1.1");
  });

  it("hides quarantine-panel when quarantine is missing or empty and no task is NEEDS_HUMAN", async () => {
    const run = setupRun("se-ui-51b-quarantine-hidden-");
    writeCommon(run, {
      tasks: [{ id: "T1.1", status: "NEEDS_HUMAN", attempt: 1, attempts: [] }],
    }, [{ id: "T1.1", phase: "coding" }]);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    // 先证明面板在 NEEDS_HUMAN 存在时可见（即便 quarantine 目录缺失）。
    await findTestId("quarantine-panel");
    await findTestId("needs-human-T1.1");

    // 任务不再是 NEEDS_HUMAN 且 quarantine 目录缺失 → 面板隐藏。
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, {
      tasks: [{ id: "T1.1", status: "DONE", attempt: 1, attempts: [] }],
    }));
    await waitFor(() => {
      expect(screen.queryByTestId("quarantine-panel")).toBeNull();
    }, { timeout: WAIT });

    // quarantine 目录存在但为空、无 NEEDS_HUMAN → 仍隐藏。
    fs.mkdirSync(path.join(run.runDir, "quarantine"), { recursive: true });
    await sleep(140);
    expect(screen.queryByTestId("quarantine-panel")).toBeNull();
  });

  it("renders quarantine unavailable when the quarantine path cannot be listed as a directory", async () => {
    const run = setupRun("se-ui-51b-quarantine-unreadable-");
    writeCommon(run);
    // 用常规文件替代 quarantine 目录：真实 server 会把文件内容当 200 返回，
    // 客户端目录列举解析失败，属于非 404 的不可读降级。
    writeText(path.join(run.runDir, "quarantine"), "not-a-directory-content");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const panel = await findTestId("quarantine-panel");
    await waitFor(() => {
      expect(panel.textContent ?? "").toContain("quarantine unavailable");
    }, { timeout: WAIT });
  });

  it("keeps NEEDS_HUMAN entries rendered alongside quarantine unavailable when quarantine is unreadable", async () => {
    const run = setupRun("se-ui-51b-quarantine-unreadable-needs-human-");
    writeCommon(run, {
      tasks: [{ id: "T9.1", status: "NEEDS_HUMAN", attempt: 2, attempts: [] }],
    }, [{ id: "T9.1", phase: "coding" }]);
    writeText(path.join(run.runDir, "quarantine"), "not-a-directory-content");

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("quarantine-panel");
    await waitText("quarantine-panel", "quarantine unavailable");
    await findTestId("needs-human-T9.1");
    const panel = screen.getByTestId("quarantine-panel");
    expect(panel.textContent ?? "").toContain("quarantine unavailable");
    expect(within(panel).getByTestId("needs-human-T9.1")).toBeTruthy();
  });

  it("refreshes quarantine entries and NEEDS_HUMAN tasks through polling", async () => {
    const run = setupRun("se-ui-51b-quarantine-refresh-");
    writeCommon(run);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "running");
    await sleep(100);
    expect(screen.queryByTestId("quarantine-panel")).toBeNull();

    // 新增 quarantine 任务目录 → 轮询后出现。
    writeText(path.join(run.runDir, "quarantine", "T3.1", "out.log"), "QUARANTINE-OUT");
    await findTestId("quarantine-T3.1");
    await findTestId("quarantine-panel");

    // 状态中出现 NEEDS_HUMAN 任务 → 轮询后出现。
    writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, {
      tasks: [{ id: "T2.1", status: "NEEDS_HUMAN", attempt: 3, attempts: [] }],
    }));
    await findTestId("needs-human-T2.1");
    await findTestId("quarantine-T3.1");
  });
});

describe("rejected commands panel (spec-ui §2.2, §5.4)", () => {
  const OK_UUID = "11111111-1111-4111-8111-111111111111";
  const MISSING_UUID = "22222222-2222-4222-8222-222222222222";
  const UNPARSED_UUID = "33333333-3333-4333-8333-333333333333";

  it("groups rejected commands into ok, missing and unparsed reasons with verbatim commands and no edit controls", async () => {
    const run = setupRun("se-ui-51b-rejected-groups-");
    writeCommon(run);
    const rejected = path.join(run.runDir, "control", "rejected");

    writeJson(path.join(rejected, `${OK_UUID}.json`), { type: "rerun-ticket", task_id: "T7.7" });
    writeJson(path.join(rejected, `${OK_UUID}.reason.json`), {
      code: "TASK_RUNNING",
      message: "T7.7 still has a RUNNING ticket",
      at: "2026-12-12T10:00:00Z",
    });
    writeText(
      path.join(rejected, `${MISSING_UUID}.json`),
      JSON.stringify({ type: "pause", kill_running: true }),
    );
    writeText(
      path.join(rejected, `${UNPARSED_UUID}.json`),
      JSON.stringify({ type: "adjudicate", task_id: "T8.8", decision: "retry", reason: "retry-please-42" }),
    );
    writeText(path.join(rejected, `${UNPARSED_UUID}.reason.json`), `{"code": "TASK_RUNNING", broken`);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const panel = await findTestId("rejected-panel");
    await findTestId(`rejected-${OK_UUID}`);
    await findTestId(`rejected-${MISSING_UUID}`);
    await findTestId(`rejected-${UNPARSED_UUID}`);
    await sleep(80);

    // 按 uuid 分组：三个 uuid 恰好三行（排除 rejected-panel 容器），.reason.json 不单独成行。
    expect(screen.getAllByTestId(/^rejected-(?!panel$)/)).toHaveLength(3);
    expect(screen.queryAllByTestId(/^rejected-.*reason/)).toHaveLength(0);

    const ok = screen.getByTestId(`rejected-${OK_UUID}`);
    expect(ok.getAttribute("data-reason")).toBe("ok");
    const okText = ok.textContent ?? "";
    expect(okText).toContain("rerun-ticket");
    expect(okText).toContain("T7.7");
    expect(okText).toContain("TASK_RUNNING");
    expect(okText).toContain("T7.7 still has a RUNNING ticket");
    expect(okText).toContain("2026-12-12T10:00:00Z");

    const missing = screen.getByTestId(`rejected-${MISSING_UUID}`);
    expect(missing.getAttribute("data-reason")).toBe("missing");
    const missingText = missing.textContent ?? "";
    expect(missingText).toContain("rejected (no reason)");
    expect(missingText).toContain("pause");
    expect(missingText).toContain("kill_running");

    const unparsed = screen.getByTestId(`rejected-${UNPARSED_UUID}`);
    expect(unparsed.getAttribute("data-reason")).toBe("unparsed");
    const unparsedText = unparsed.textContent ?? "";
    expect(unparsedText).toContain("adjudicate");
    expect(unparsedText).toContain("T8.8");
    expect(unparsedText).toContain("retry-please-42");
    expect(unparsedText).toContain(`{"code": "TASK_RUNNING", broken`);

    expect(forbiddenEditControls(panel)).toBe(0);
    expect(within(panel).queryAllByRole("button")).toHaveLength(0);
  });

  it("hides rejected-panel when control/rejected is missing or empty and refreshes after add/remove", async () => {
    const run = setupRun("se-ui-51b-rejected-refresh-");
    writeCommon(run);

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await waitAttr("run-banner", "data-status", "running");
    await sleep(100);
    expect(screen.queryByTestId("rejected-panel")).toBeNull();

    // 空目录仍隐藏。
    const rejectedDir = path.join(run.runDir, "control", "rejected");
    fs.mkdirSync(rejectedDir, { recursive: true });
    await sleep(140);
    expect(screen.queryByTestId("rejected-panel")).toBeNull();

    // 新增被拒文件 → 轮询后出现。
    const uuid = "44444444-4444-4444-8444-444444444444";
    const file = path.join(rejectedDir, `${uuid}.json`);
    writeText(file, JSON.stringify({ type: "resume" }));
    const row = await findTestId(`rejected-${uuid}`);
    expect(row.getAttribute("data-reason")).toBe("missing");
    expect(row.textContent ?? "").toContain("rejected (no reason)");
    expect(row.textContent ?? "").toContain("resume");

    // 删除文件 → 轮询后面板隐藏。
    fs.unlinkSync(file);
    await waitFor(() => {
      expect(screen.queryByTestId("rejected-panel")).toBeNull();
    }, { timeout: WAIT });
    expect(screen.queryByTestId(`rejected-${uuid}`)).toBeNull();
  });
});

describe("read-only panels", () => {
  it("only issues GET requests inside the read whitelist and never writes run files", async () => {
    const run = setupRun("se-ui-51b-readonly-");
    const uuid = "55555555-5555-4555-8555-555555555555";
    writeCommon(run, {
      tasks: [{ id: "T1.1", status: "NEEDS_HUMAN", attempt: 1, attempts: [] }],
    }, [{ id: "T1.1", phase: "coding" }]);
    writeJson(path.join(run.runDir, "manifest.json"), {
      roles: [{ role: "pm", model: "pm-model", executor: "direct" }],
      versions: { harness: "h1" },
      evaluation: { cycle_id: "ecycle-0001" },
    });
    writeText(path.join(run.runDir, "artifacts", "proposal.md"), md("draft", "proposal"));
    writeText(
      path.join(run.runDir, "artifacts", "changelog.ndjson"),
      `${JSON.stringify({
        seq: 1, ts: "2026-12-19T10:00:00Z", task_id: "T1.1", ticket_id: "T1.1-a1-N_code",
        attempt: 1, agent_role: "coder", status: "SUCCESS", files_modified: [], reason: "TC-01",
        commit: "deadbeef", source: "code",
      })}\n`,
    );
    writeText(path.join(run.runDir, "quarantine", "T1.1", "quarantine.log"), "q-log");
    writeJson(path.join(run.runDir, "control", "rejected", `${uuid}.json`), { type: "resume" });
    writeJson(path.join(run.runDir, "control", "rejected", `${uuid}.reason.json`), {
      code: "TASK_RUNNING", message: "still running",
    });

    const before = snapshotTree(run.runDir);
    const calls = installFetchSpy();

    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("changelog-row-1");
    await findTestId("artifacts-panel");
    await findTestId("role-pm");
    await findTestId("quarantine-T1.1");
    await findTestId("needs-human-T1.1");
    await findTestId(`rejected-${uuid}`);
    await findTestId("manifest-evaluation-cycle_id");
    await sleep(120);

    expect(calls.length).toBeGreaterThan(0);
    const allowedFiles = new Set(["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"]);
    const allowedDirs = [
      "artifacts", "logs", "quarantine", "targets", "evaluations", "acceptances", "control/rejected",
    ];
    for (const call of calls) {
      expect(call.method, call.url).toBe("GET");
      expect(call.url.startsWith(`${server.base}/data/`), call.url).toBe(true);
      const pathname = new URL(call.url).pathname;
      const rel = decodeURIComponent(pathname.slice("/data/".length)).replace(/\/+$/, "");
      const allowed = allowedFiles.has(rel) || allowedDirs.some((dir) => rel === dir || rel.startsWith(`${dir}/`));
      expect(allowed, `request outside whitelist: ${pathname}`).toBe(true);
      expect(pathname).not.toContain("/project/");
      expect(pathname).not.toContain("/.se/");
      expect(pathname).not.toContain("/data/control/done");
    }

    const after = snapshotTree(run.runDir);
    expect(after).toEqual(before);
  });
});
