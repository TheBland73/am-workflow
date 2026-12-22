import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  DECISION_OUTCOMES,
  DOC_STATUSES,
  EVALUATION_STATUSES,
  HUMAN_DECISIONS,
  NODE_TYPES,
  ROLE_CODES,
  RUN_STATUSES,
  SEAT_LABELS,
  SEAT_ORDER,
  TASK_STATUSES,
  TICKET_STATUSES,
  displayStatus,
  isDecisionOutcome,
  isDocStatus,
  isEvaluationStatus,
  isHumanDecision,
  isNodeType,
  isRoleCode,
  isRunStatus,
  isSeat,
  isTaskStatus,
  isTicketStatus,
  isValidUuidV4,
} from "../domain";
import {
  ApiError,
  fetchLayoutText,
  getDir,
  getJson,
  getText,
  newIdempotencyKey,
  postControl,
  putLayout,
  type ControlCommand,
} from "../api";
import {
  createRunDir,
  renderApp,
  startServer,
  writeJson,
  writeText,
  type RunDir,
  type StartedServer,
} from "../test-utils/harness";

const UUID_V4_LOWER = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

type Disposer = () => void | Promise<void>;
let disposers: Disposer[] = [];

function track<T extends Disposer>(dispose: T): T {
  disposers.push(dispose);
  return dispose;
}

async function startTrackedServer(run: RunDir): Promise<StartedServer> {
  const server = await startServer(run.runsDir, run.runId);
  track(() => server.close());
  return server;
}

function setupOpenRun(prefix: string): RunDir {
  const run = createRunDir(prefix);
  track(run.cleanup);
  writeJson(path.join(run.runDir, "manifest.json"), { run_id: run.runId, sealed_at: null });
  return run;
}

function minimalGraph() {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] };
}

async function captureError(action: () => Promise<unknown>): Promise<unknown> {
  try {
    await action();
  } catch (error) {
    return error;
  }
  throw new Error("expected promise to reject");
}

function expectApiError(error: unknown): ApiError {
  expect(error).toBeInstanceOf(Error);
  expect(error).toBeInstanceOf(ApiError);
  return error as ApiError;
}

function expectExactEnum(
  actual: Iterable<string>,
  expected: readonly string[],
  label: string,
): void {
  const items = Array.from(actual);
  expect(items, `${label} length`).toHaveLength(expected.length);
  expect(items, `${label} unique`).toHaveLength(new Set(items).size);
  expect(new Set(items), `${label} members`).toEqual(new Set(expected));
}

function fakeJsonResponse(status: number, body: unknown): Response {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: "",
    headers: {
      get: (name: string) => (name.toLowerCase() === "content-type" ? "application/json" : null),
    },
    json: async () => body,
    text: async () => text,
  } as unknown as Response;
}

afterEach(async () => {
  cleanup();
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

describe("App shell and degraded data states", () => {
  it("renders running banner from real page server and healthy graph", async () => {
    const run = setupOpenRun("se-ui-48a-basic-");
    writeJson(path.join(run.runDir, "state.json"), {
      run_id: run.runId,
      seq: 1,
      status: "running",
      tasks: [],
      tickets: [],
    });
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    const server = await startTrackedServer(run);

    renderApp(server.base);
    await screen.findByTestId("app");
    await screen.findByTestId("run-banner");
    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("running");
    });
    const bannerText = screen.getByTestId("run-banner").textContent ?? "";
    expect(bannerText).toContain(run.runId);
    expect(bannerText).toContain("running");

    // 等一个以上轮询周期，确认健康 graph.json 不会渲染降级占位。
    await new Promise((resolve) => setTimeout(resolve, 80));
    expect(screen.queryByTestId("graph-unavailable")).toBeNull();
  });

  it("shows state unavailable and graph unavailable when files are missing", async () => {
    const run = setupOpenRun("se-ui-48a-degraded-");
    const server = await startTrackedServer(run);

    renderApp(server.base);
    await screen.findByTestId("app");
    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("unavailable");
    });
    expect(screen.getByTestId("run-banner").textContent).toContain("state unavailable");
    const graph = await screen.findByTestId("graph-unavailable");
    expect(graph.textContent).toContain("graph unavailable");
  });

  it("shows unknown run status with dash warning while keeping run_id", async () => {
    const run = setupOpenRun("se-ui-48a-unknown-");
    writeJson(path.join(run.runDir, "state.json"), {
      run_id: run.runId,
      seq: 1,
      status: "mystery",
      tasks: [],
      tickets: [],
    });
    writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
    const server = await startTrackedServer(run);

    renderApp(server.base);
    await screen.findByTestId("app");
    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("unknown");
    });
    const bannerText = screen.getByTestId("run-banner").textContent ?? "";
    expect(bannerText).toContain("—");
    expect(bannerText).toContain("未知状态值");
    expect(bannerText).toContain(run.runId);
  });
});

describe("domain enums, guards and display helpers", () => {
  it("exports exact closed status/value sets and guards", () => {
    expectExactEnum(
      RUN_STATUSES,
      ["running", "paused", "waiting_human", "needs_human", "completed", "failed"],
      "RUN_STATUSES",
    );
    expectExactEnum(
      TASK_STATUSES,
      ["TODO", "READY", "RUNNING", "BLOCKED", "DONE", "FAILED", "NEEDS_HUMAN", "WAITING_HUMAN"],
      "TASK_STATUSES",
    );
    expectExactEnum(
      TICKET_STATUSES,
      ["QUEUED", "RUNNING", "DONE", "FAILED", "FAILED_DRIFT", "INTERRUPTED", "NEEDS_HUMAN"],
      "TICKET_STATUSES",
    );
    expectExactEnum(DOC_STATUSES, ["draft", "approved", "frozen"], "DOC_STATUSES");
    expectExactEnum(
      EVALUATION_STATUSES,
      ["pending", "running", "waiting_human", "accepted", "terminated", "execution_failed"],
      "EVALUATION_STATUSES",
    );
    expectExactEnum(DECISION_OUTCOMES, ["pass", "revise", "needs_human"], "DECISION_OUTCOMES");
    expectExactEnum(
      HUMAN_DECISIONS,
      ["accept", "request_revision", "terminate", "retry_evaluation"],
      "HUMAN_DECISIONS",
    );
    expectExactEnum(
      ROLE_CODES,
      ["pm", "architect", "planner", "coder", "tester", "reviewer", "fixer", "evaluator"],
      "ROLE_CODES",
    );
    expectExactEnum(
      NODE_TYPES,
      [
        "start",
        "end",
        "verify",
        "execute",
        "discussion",
        "evaluation",
        "gate",
        "review",
        "decision",
        "rework",
        "merge",
        "human",
      ],
      "NODE_TYPES",
    );
    expect(Array.from(SEAT_ORDER)).toEqual(["requirement", "feasibility", "delivery"]);

    const guardCases: Array<{
      name: string;
      values: Iterable<string>;
      guard: (value: string) => boolean;
    }> = [
      { name: "isRunStatus", values: RUN_STATUSES, guard: isRunStatus },
      { name: "isTaskStatus", values: TASK_STATUSES, guard: isTaskStatus },
      { name: "isTicketStatus", values: TICKET_STATUSES, guard: isTicketStatus },
      { name: "isDocStatus", values: DOC_STATUSES, guard: isDocStatus },
      { name: "isEvaluationStatus", values: EVALUATION_STATUSES, guard: isEvaluationStatus },
      { name: "isDecisionOutcome", values: DECISION_OUTCOMES, guard: isDecisionOutcome },
      { name: "isHumanDecision", values: HUMAN_DECISIONS, guard: isHumanDecision },
      { name: "isRoleCode", values: ROLE_CODES, guard: isRoleCode },
      { name: "isNodeType", values: NODE_TYPES, guard: isNodeType },
      { name: "isSeat", values: SEAT_ORDER, guard: isSeat },
    ];
    for (const { name, values, guard } of guardCases) {
      for (const value of values) {
        expect(guard(value), `${name} accepts ${value}`).toBe(true);
      }
      expect(guard("__not_a_member__"), `${name} rejects unknown`).toBe(false);
      expect(guard(""), `${name} rejects empty`).toBe(false);
    }
    expect(isRunStatus("DONE")).toBe(false);
    expect(isTaskStatus("running")).toBe(false);
    expect(isTicketStatus("READY")).toBe(false);
    expect(isDocStatus("frozen ")).toBe(false);
    expect(isEvaluationStatus("pass")).toBe(false);
    expect(isDecisionOutcome("accepted")).toBe(false);
    expect(isHumanDecision("reject")).toBe(false);
    expect(isRoleCode("Coder")).toBe(false);
    expect(isNodeType("role")).toBe(false);
    expect(isSeat("Requirement")).toBe(false);

    const labels = SEAT_LABELS as unknown;
    const labelOf = (seat: string) =>
      labels instanceof Map
        ? (labels.get(seat) as string | undefined)
        : (labels as Record<string, string | undefined>)[seat];
    expect(labelOf("requirement")).toBe("需求与范围");
    expect(labelOf("feasibility")).toBe("技术可行性与风险");
    expect(labelOf("delivery")).toBe("交付与验证");
    if (!(labels instanceof Map)) {
      expect(Object.keys(labels as Record<string, string>).sort()).toEqual([
        "delivery",
        "feasibility",
        "requirement",
      ]);
    }
  });

  it("displayStatus and isValidUuidV4 follow contract", () => {
    expect(displayStatus("running", isRunStatus)).toEqual({
      text: "running",
      known: true,
      warning: null,
    });
    expect(displayStatus("DONE", isTaskStatus)).toEqual({
      text: "DONE",
      known: true,
      warning: null,
    });
    expect(displayStatus("x", isRunStatus)).toEqual({
      text: "—",
      known: false,
      warning: "未知状态值",
    });
    expect(displayStatus("mystery", isTicketStatus)).toEqual({
      text: "—",
      known: false,
      warning: "未知状态值",
    });

    const generated =
      typeof globalThis.crypto?.randomUUID === "function"
        ? globalThis.crypto.randomUUID()
        : "3f2504e0-4f89-41d3-9a0c-0305e82c3301";
    expect(isValidUuidV4(generated)).toBe(true);
    expect(isValidUuidV4("nope")).toBe(false);
    expect(isValidUuidV4("")).toBe(false);
    expect(isValidUuidV4("11111111-1111-1111-8111-111111111111")).toBe(false);
    expect(isValidUuidV4("11111111-1111-4111-1111-111111111111")).toBe(false);
  });

  it("ControlCommand accepts all five command shapes", () => {
    const shapes: ControlCommand[] = [
      { type: "pause" },
      { type: "pause", kill_running: true },
      { type: "resume" },
      { type: "rerun-ticket", task_id: "T2.1" },
      { type: "adjudicate", task_id: "T2.1", decision: "accept", reason: "reviewed" },
      {
        type: "evaluation-decision",
        evaluation_id: "eval-0001",
        decision: "accept",
        reason: "reviewed",
        required_changes: ["补充离线冲突验收项"],
      },
    ];
    expect(shapes.map((shape) => shape.type)).toEqual([
      "pause",
      "pause",
      "resume",
      "rerun-ticket",
      "adjudicate",
      "evaluation-decision",
    ]);
  });
});

describe("api client against real page server", () => {
  it("reads data, lists directories, fetches layout and surfaces HTTP/parse errors", async () => {
    const run = setupOpenRun("se-ui-48a-api-read-");
    writeJson(path.join(run.runDir, "state.json"), {
      run_id: run.runId,
      seq: 1,
      status: "running",
      tasks: [],
      tickets: [],
    });
    writeText(path.join(run.runDir, "artifacts", "bad.md"), "this is not json {");
    writeText(path.join(run.runDir, "quarantine", "T2.1", "note.txt"), "quarantined\n");
    writeText(path.join(run.runDir, "quarantine", "readme.txt"), "readme\n");
    const server = await startTrackedServer(run);
    const options = { baseUrl: server.base };

    const text = await getText("state.json", options);
    expect(JSON.parse(text)).toMatchObject({ run_id: run.runId, status: "running" });
    const state = await getJson<{ run_id: string; status: string }>("state.json", options);
    expect(state.run_id).toBe(run.runId);
    expect(state.status).toBe("running");

    const missingErr = expectApiError(await captureError(() => getText("events.jsonl", options)));
    expect(missingErr.kind).toBe("http");
    expect(missingErr.status).toBe(404);
    expect(missingErr.code).toBe("NOT_FOUND");

    // 非白名单路径由真实服务端返回 403，错误归一仍需保留 status/code。
    const forbiddenErr = expectApiError(
      await captureError(() => getText("missing.json", options)),
    );
    expect(forbiddenErr.kind).toBe("http");
    expect(forbiddenErr.status).toBe(403);
    expect(forbiddenErr.code).toBe("FORBIDDEN");

    const parseErr = expectApiError(
      await captureError(() => getJson("artifacts/bad.md", options)),
    );
    expect(parseErr.kind).toBe("parse");

    const entries = await getDir("quarantine", options);
    expect(entries).toHaveLength(2);
    expect(entries).toEqual(
      expect.arrayContaining([
        { name: "T2.1", type: "dir" },
        { name: "readme.txt", type: "file" },
      ]),
    );
    expect(await getDir("quarantine/", options)).toEqual(entries);

    expect(await fetchLayoutText(options)).toBeNull();
    const rawLayout = '{"viewport":{"x":1,"y":2,"zoom":1},"nodes":{}}\n';
    writeText(path.join(run.runDir, "layout.json"), rawLayout);
    expect(await fetchLayoutText(options)).toBe(rawLayout);
  });

  it("putLayout saves normalized layout, rejects invalid bodies and sealed runs", async () => {
    const run = setupOpenRun("se-ui-48a-layout-");
    writeJson(path.join(run.runDir, "graph.json"), {
      workflow: {
        nodes: [{ id: "N_a", type: "start", label: "Start" }],
        edges: [],
        playbooks: {},
      },
      tasks: [],
    });
    const server = await startTrackedServer(run);
    const options = { baseUrl: server.base };
    const layoutPath = path.join(run.runDir, "layout.json");

    const validLayout = {
      viewport: { x: 10, y: 20, zoom: 1.5 },
      nodes: { N_a: { x: 100, y: 200 }, N_unknown: { x: 7, y: 8 } },
    };
    const saved = await putLayout(validLayout, options);
    expect(saved.kind).toBe("saved");
    expect(saved.status).toBe(204);
    const written = JSON.parse(fs.readFileSync(layoutPath, "utf8"));
    expect(written).toEqual({
      viewport: { x: 10, y: 20, zoom: 1.5 },
      nodes: { N_a: { x: 100, y: 200 } },
    });
    expect(JSON.parse((await fetchLayoutText(options)) ?? "null")).toEqual(written);

    const beforeInvalid = fs.readFileSync(layoutPath, "utf8");
    const extraTopKey = { viewport: { x: 0, y: 0, zoom: 1 }, nodes: {}, edges: [] };
    const invalidExtra = await putLayout(extraTopKey, options);
    expect(invalidExtra.kind).toBe("invalid");
    expect(invalidExtra.status).toBe(400);
    expect(fs.readFileSync(layoutPath, "utf8")).toBe(beforeInvalid);

    const badZoom = { viewport: { x: 0, y: 0, zoom: 5 }, nodes: {} };
    const invalidZoom = await putLayout(badZoom, options);
    expect(invalidZoom.kind).toBe("invalid");
    expect(invalidZoom.status).toBe(400);
    expect(fs.readFileSync(layoutPath, "utf8")).toBe(beforeInvalid);

    writeJson(path.join(run.runDir, "manifest.json"), {
      run_id: run.runId,
      sealed_at: "2026-12-19T00:00:00Z",
    });
    const sealed = await putLayout(validLayout, options);
    expect(sealed.kind).toBe("sealed");
    expect(sealed.status).toBe(409);
    expect(sealed.code).toBe("RUN_SEALED");
    expect(fs.readFileSync(layoutPath, "utf8")).toBe(beforeInvalid);
  });
});

describe("api error normalization via stubbed global fetch", () => {
  it("maps timeoutMS abort to ApiError kind timeout", async () => {
    const fetchMock = vi.fn((_input: unknown, init?: RequestInit) => {
      return new Promise<Response>((_resolve, reject) => {
        const abort = () => {
          const error = new Error("The operation was aborted.");
          error.name = "AbortError";
          reject(error);
        };
        const signal = init?.signal;
        if (signal) {
          if (signal.aborted) abort();
          else signal.addEventListener("abort", abort, { once: true });
        }
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const err = expectApiError(
      await captureError(() =>
        getText("state.json", { baseUrl: "http://127.0.0.1:1", timeoutMs: 20 }),
      ),
    );
    expect(err.kind).toBe("timeout");
    expect(err.status).toBeNull();
    expect(err.code).toBeNull();
    expect(fetchMock).toHaveBeenCalled();
  });

  it("maps rejected fetch to ApiError kind network", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new TypeError("net"))),
    );
    const err = expectApiError(
      await captureError(() => getJson("state.json", { baseUrl: "http://127.0.0.1:1" })),
    );
    expect(err.kind).toBe("network");
    expect(err.status).toBeNull();
    expect(err.code).toBeNull();
  });

  it("maps postControl 500 JSON response to kind failed without throwing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        fakeJsonResponse(500, {
          ok: false,
          error: { code: "WRITE_FAILED", message: "disk full" },
        }),
      ),
    );
    const result = await postControl({ type: "resume" }, { baseUrl: "http://127.0.0.1:1" });
    expect(result.kind).toBe("failed");
    expect(result.ok).toBe(false);
    expect(result.status).toBe(500);
    expect(result.code).toBe("WRITE_FAILED");
  });
});

describe("postControl against real page server", () => {
  it("submits pause, reports duplicate pending then processed after done", async () => {
    const run = setupOpenRun("se-ui-48a-control-");
    const server = await startTrackedServer(run);
    const options = { baseUrl: server.base };

    const key = newIdempotencyKey();
    expect(newIdempotencyKey()).not.toBe(key);
    expect(key).toMatch(UUID_V4_LOWER);
    expect(isValidUuidV4(key)).toBe(true);

    const pause: ControlCommand = { type: "pause" };
    const submitted = await postControl(pause, { ...options, idempotencyKey: key });
    expect(submitted.kind).toBe("submitted");
    expect(submitted.ok).toBe(true);
    expect(submitted.status).toBe(202);
    expect(submitted.file).toBe(`${key}.json`);
    const pendingPath = path.join(run.runDir, "control", `${key}.json`);
    expect(JSON.parse(fs.readFileSync(pendingPath, "utf8"))).toEqual({
      type: "pause",
      kill_running: false,
    });

    const duplicate = await postControl(pause, { ...options, idempotencyKey: key });
    expect(duplicate.kind).toBe("duplicate_pending");
    expect(duplicate.ok).toBe(false);
    expect(duplicate.status).toBe(409);
    expect(duplicate.code).toBe("DUPLICATE_PENDING");

    const donePath = path.join(run.runDir, "control", "done", `${key}.json`);
    fs.mkdirSync(path.dirname(donePath), { recursive: true });
    fs.renameSync(pendingPath, donePath);
    const processed = await postControl(pause, { ...options, idempotencyKey: key });
    expect(processed.kind).toBe("processed");
    expect(processed.ok).toBe(true);
    expect(processed.status).toBe(200);

    // 未显式给 key 时客户端自行生成新 UUIDv4。
    const autoKeyed = await postControl({ type: "resume" }, options);
    expect(autoKeyed.kind).toBe("submitted");
    expect(autoKeyed.status).toBe(202);
    expect(autoKeyed.file).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.json$/,
    );
    expect(fs.existsSync(path.join(run.runDir, "control", autoKeyed.file as string))).toBe(true);
  });

  it("maps invalid rerun-ticket body to rejected INVALID_BODY", async () => {
    const run = setupOpenRun("se-ui-48a-control-invalid-");
    const server = await startTrackedServer(run);
    const rejected = await postControl(
      { type: "rerun-ticket", task_id: "" },
      { baseUrl: server.base },
    );
    expect(rejected.kind).toBe("rejected");
    expect(rejected.ok).toBe(false);
    expect(rejected.status).toBe(400);
    expect(rejected.code).toBe("INVALID_BODY");
  });

  it("maps sealed manifest to sealed RUN_SEALED", async () => {
    const run = setupOpenRun("se-ui-48a-control-sealed-");
    writeJson(path.join(run.runDir, "manifest.json"), {
      run_id: run.runId,
      sealed_at: "2026-12-19T00:00:00Z",
    });
    const server = await startTrackedServer(run);
    const result = await postControl({ type: "resume" }, { baseUrl: server.base });
    expect(result.kind).toBe("sealed");
    expect(result.ok).toBe(false);
    expect(result.status).toBe(409);
    expect(result.code).toBe("RUN_SEALED");
  });
});
