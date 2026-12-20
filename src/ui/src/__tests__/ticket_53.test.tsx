import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  createRunDir,
  renderApp,
  startServer,
  writeJson,
  type RunDir,
  type StartedServer,
} from "../test-utils/harness";

type Disposer = () => void | Promise<void>;
let disposers: Disposer[] = [];

function track<T extends Disposer>(dispose: T): T {
  disposers.push(dispose);
  return dispose;
}

function setupOpenRun(prefix: string): RunDir {
  const run = createRunDir(prefix);
  track(run.cleanup);
  writeJson(path.join(run.runDir, "manifest.json"), { run_id: run.runId, sealed_at: null });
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
const WAIT = 3000;
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function minimalGraph(tasks: Array<{ id: string; phase?: string }> = []) {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks };
}

function writeCommon(run: RunDir, overrides: Record<string, unknown> = {}, graphTasks: Array<{ id: string; phase?: string }> = []) {
  writeJson(path.join(run.runDir, "state.json"), {
    run_id: run.runId,
    seq: 1,
    status: "running",
    tasks: [],
    tickets: [],
    ...overrides,
  });
  writeJson(path.join(run.runDir, "graph.json"), minimalGraph(graphTasks));
}

function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function waitText(id: string, text: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.textContent ?? "").toContain(text);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitEnabled(id: string, timeout = WAIT): Promise<void> {
  await waitFor(() => {
    expect((screen.getByTestId(id) as HTMLButtonElement).disabled).toBe(false);
  }, { timeout });
}

function setField(id: string, value: string): void {
  const el = screen.getByTestId(id);
  fireEvent.change(el, { target: { value } });
  if (el instanceof HTMLSelectElement) expect(el.value, id).toBe(value);
}

function setCheckbox(id: string, checked: boolean): void {
  const el = screen.getByTestId(id) as HTMLInputElement;
  expect(el.type, id).toBe("checkbox");
  if (el.checked !== checked) fireEvent.click(el);
  expect(el.checked, id).toBe(checked);
}

function clickSubmit(id: string): void {
  fireEvent.click(screen.getByTestId(id));
}

function jsonResponse(status: number, payload: unknown): Response {
  const body = JSON.stringify(payload);
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => body,
  } as unknown as Response;
}

function headerValue(headers: HeadersInit | undefined, name: string): string | null {
  if (!headers) return null;
  const wanted = name.toLowerCase();
  if (typeof Headers !== "undefined" && headers instanceof Headers) return headers.get(name);
  if (Array.isArray(headers)) {
    const pair = headers.find(([key]) => key.toLowerCase() === wanted);
    return pair ? pair[1] : null;
  }
  for (const [key, value] of Object.entries(headers as Record<string, string>)) {
    if (key.toLowerCase() === wanted) return value;
  }
  return null;
}

function urlOf(input: unknown): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return String((input as { url?: unknown } | null)?.url ?? input);
}

interface CapturedPost {
  url: string;
  key: string | null;
  contentType: string | null;
  rawBody: string;
  body: unknown;
}

interface SpyOptions {
  onPost?: (info: CapturedPost) => Response | Promise<Response> | null | undefined;
}

function installFetchSpy(options: SpyOptions = {}) {
  const posts: CapturedPost[] = [];
  const requests: Array<{ url: string; method: string }> = [];
  const realFetch = globalThis.fetch.bind(globalThis);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = urlOf(input);
    const method = (init?.method ?? "GET").toUpperCase();
    requests.push({ url, method });
    if (method === "POST" && new URL(url).pathname === "/control") {
      const rawBody = typeof init?.body === "string" ? init.body : "";
      const info: CapturedPost = {
        url,
        key: headerValue(init?.headers, "Idempotency-Key"),
        contentType: headerValue(init?.headers, "Content-Type"),
        rawBody,
        body: JSON.parse(rawBody),
      };
      posts.push(info);
      const custom = options.onPost?.(info);
      if (custom !== undefined && custom !== null) return custom;
    }
    return realFetch(input as RequestInfo, init);
  });
  return { posts, requests };
}

function controlFile(run: RunDir, key: string): string {
  return path.join(run.runDir, "control", `${key}.json`);
}

function pendingControlFiles(run: RunDir): Array<{ file: string; data: unknown }> {
  const dir = path.join(run.runDir, "control");
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith(".json"))
    .map((entry) => ({
      file: entry.name,
      data: JSON.parse(fs.readFileSync(path.join(dir, entry.name), "utf8")),
    }));
}

async function waitPosts(posts: CapturedPost[], count: number, timeout = WAIT): Promise<void> {
  await waitFor(() => expect(posts.length).toBeGreaterThanOrEqual(count), { timeout });
}

async function waitResult(
  id: string,
  kind: string,
  status: string,
  timeout = WAIT,
): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.getAttribute("data-kind"), id).toBe(kind);
    expect(matched.getAttribute("data-status"), id).toBe(status);
  }, { timeout });
  return matched as HTMLElement;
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

function assertPostHeaders(post: CapturedPost): void {
  expect(post.url.endsWith("/control")).toBe(true);
  expect(post.contentType).toBe("application/json");
  expect(post.key, "Idempotency-Key").toMatch(UUID_V4);
}

describe("intervention forms DOM contract (PLAN §4, spec-ui §5)", () => {
  it("renders all five forms with required fields, select options and buttons", async () => {
    const run = setupOpenRun("se-ui-53-dom-");
    writeCommon(run);
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const containers: Array<[string, string[], string]> = [
      ["control-pause", ["pause-kill-running"], "submit-pause"],
      ["control-resume", [], "submit-resume"],
      ["control-rerun", ["rerun-task-id"], "submit-rerun"],
      [
        "control-adjudicate",
        ["adjudicate-task-id", "adjudicate-decision", "adjudicate-reason"],
        "submit-adjudicate",
      ],
      [
        "control-eval-decision",
        [
          "eval-decision-evaluation-id",
          "eval-decision-choice",
          "eval-decision-reason",
          "eval-decision-required-changes",
        ],
        "submit-eval-decision",
      ],
    ];
    for (const [containerId, fields, buttonId] of containers) {
      const container = await findTestId(containerId);
      for (const fieldId of fields) {
        expect(within(container).getByTestId(fieldId), `${containerId}/${fieldId}`).toBeTruthy();
      }
      expect(within(container).getByTestId(buttonId)).toBeTruthy();
    }

    const kill = screen.getByTestId("pause-kill-running") as HTMLInputElement;
    expect(kill.tagName).toBe("INPUT");
    expect(kill.type).toBe("checkbox");
    expect(kill.checked).toBe(false);

    const adjSelect = screen.getByTestId("adjudicate-decision") as HTMLSelectElement;
    expect(adjSelect.tagName).toBe("SELECT");
    const adjOptions = Array.from(adjSelect.options).map((option) => option.value);
    expect(adjOptions).toEqual(expect.arrayContaining(["accept", "reject", "retry"]));

    const evalSelect = screen.getByTestId("eval-decision-choice") as HTMLSelectElement;
    expect(evalSelect.tagName).toBe("SELECT");
    const evalOptions = Array.from(evalSelect.options).map((option) => option.value);
    expect(evalOptions).toEqual(
      expect.arrayContaining(["accept", "request_revision", "terminate", "retry_evaluation"]),
    );

    const changes = screen.getByTestId("eval-decision-required-changes");
    expect(changes.tagName).toBe("TEXTAREA");
  });
});

describe("intervention submissions against real page server", () => {
  it("pause sends kill_running false/true/false to POST /control with fresh UUIDv4 keys and writes files", async () => {
    const run = setupOpenRun("se-ui-53-pause-");
    writeCommon(run);
    const spy = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-pause");

    clickSubmit("submit-pause");
    const result = await waitResult("pause-result", "submitted", "202");
    for (const phrase of ["已提交", "等待编排器消费", "尚未生效"]) {
      expect(result.textContent ?? "").toContain(phrase);
    }
    await waitPosts(spy.posts, 1);
    const first = spy.posts[0];
    assertPostHeaders(first);
    expect(first.body).toEqual({ type: "pause", kill_running: false });
    await waitFor(() => expect(fs.existsSync(controlFile(run, first.key as string))).toBe(true));
    expect(JSON.parse(fs.readFileSync(controlFile(run, first.key as string), "utf8"))).toEqual({
      type: "pause",
      kill_running: false,
    });

    await waitEnabled("submit-pause");
    setCheckbox("pause-kill-running", true);
    clickSubmit("submit-pause");
    await waitPosts(spy.posts, 2);
    const second = spy.posts[1];
    assertPostHeaders(second);
    expect(second.body).toEqual({ type: "pause", kill_running: true });
    await waitFor(() => expect(fs.existsSync(controlFile(run, second.key as string))).toBe(true));
    expect(JSON.parse(fs.readFileSync(controlFile(run, second.key as string), "utf8"))).toEqual({
      type: "pause",
      kill_running: true,
    });

    await waitEnabled("submit-pause");
    setCheckbox("pause-kill-running", false);
    clickSubmit("submit-pause");
    await waitPosts(spy.posts, 3);
    const third = spy.posts[2];
    assertPostHeaders(third);
    expect(third.body).toEqual({ type: "pause", kill_running: false });
    await waitFor(() => expect(fs.existsSync(controlFile(run, third.key as string))).toBe(true));

    const keys = spy.posts.map((post) => post.key);
    expect(new Set(keys).size).toBe(3);
    expect(pendingControlFiles(run)).toHaveLength(3);
  });

  it("resume, rerun-ticket and adjudicate send exact bodies and write control files", async () => {
    const run = setupOpenRun("se-ui-53-old-four-");
    writeCommon(run);
    const spy = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-rerun");

    setField("rerun-task-id", "T2.1");
    clickSubmit("submit-rerun");
    const rerunResult = await waitResult("rerun-result", "submitted", "202");
    expect(rerunResult.textContent ?? "").toContain("尚未生效");
    await waitPosts(spy.posts, 1);
    expect(spy.posts[0].body).toEqual({ type: "rerun-ticket", task_id: "T2.1" });

    await waitEnabled("submit-rerun");
    setField("adjudicate-task-id", "T4.2");
    setField("adjudicate-decision", "retry");
    setField("adjudicate-reason", "reviewed; retry once");
    clickSubmit("submit-adjudicate");
    await waitResult("adjudicate-result", "submitted", "202");
    await waitPosts(spy.posts, 2);
    expect(spy.posts[1].body).toEqual({
      type: "adjudicate",
      task_id: "T4.2",
      decision: "retry",
      reason: "reviewed; retry once",
    });

    await waitEnabled("submit-adjudicate");
    clickSubmit("submit-resume");
    await waitResult("resume-result", "submitted", "202");
    await waitPosts(spy.posts, 3);
    expect(spy.posts[2].body).toEqual({ type: "resume" });

    for (const post of spy.posts) {
      assertPostHeaders(post);
      const file = controlFile(run, post.key as string);
      await waitFor(() => expect(fs.existsSync(file), post.key as string).toBe(true));
      expect(JSON.parse(fs.readFileSync(file, "utf8"))).toEqual(post.body);
    }
    expect(spy.posts.map((post) => post.key).filter((key, i, arr) => arr.indexOf(key) === i)).toHaveLength(3);
  });

  it("evaluation-decision splits required_changes by line, trims/filters blanks and accepts []", async () => {
    const run = setupOpenRun("se-ui-53-eval-decision-");
    writeCommon(run);
    const spy = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-eval-decision");

    setField("eval-decision-evaluation-id", "eval-0001");
    setField("eval-decision-choice", "request_revision");
    setField("eval-decision-reason", "需要补充离线冲突验收项");
    setField(
      "eval-decision-required-changes",
      "  补充离线冲突验收项  \n\n 第二条要求 \n   \n",
    );
    clickSubmit("submit-eval-decision");
    const result = await waitResult("eval-decision-result", "submitted", "202");
    expect(result.textContent ?? "").toContain("已提交");
    expect(result.textContent ?? "").toContain("等待编排器消费");
    expect(result.textContent ?? "").toContain("尚未生效");
    await waitPosts(spy.posts, 1);

    const first = spy.posts[0];
    assertPostHeaders(first);
    expect(Object.keys(first.body as Record<string, unknown>).sort()).toEqual([
      "decision",
      "evaluation_id",
      "reason",
      "required_changes",
      "type",
    ]);
    expect(first.body).toEqual({
      type: "evaluation-decision",
      evaluation_id: "eval-0001",
      decision: "request_revision",
      reason: "需要补充离线冲突验收项",
      required_changes: ["补充离线冲突验收项", "第二条要求"],
    });
    const firstFile = controlFile(run, first.key as string);
    await waitFor(() => expect(fs.existsSync(firstFile)).toBe(true));
    expect(JSON.parse(fs.readFileSync(firstFile, "utf8"))).toEqual(first.body);

    await waitEnabled("submit-eval-decision");
    setField("eval-decision-evaluation-id", "eval-0002");
    setField("eval-decision-choice", "accept");
    setField("eval-decision-reason", "接受并有条件放行");
    setField("eval-decision-required-changes", "  \n   \n");
    clickSubmit("submit-eval-decision");
    await waitPosts(spy.posts, 2);
    const second = spy.posts[1];
    assertPostHeaders(second);
    expect(second.body).toEqual({
      type: "evaluation-decision",
      evaluation_id: "eval-0002",
      decision: "accept",
      reason: "接受并有条件放行",
      required_changes: [],
    });
    expect(second.key).not.toBe(first.key);
    const secondFile = controlFile(run, second.key as string);
    await waitFor(() => expect(fs.existsSync(secondFile)).toBe(true));
    expect(JSON.parse(fs.readFileSync(secondFile, "utf8"))).toEqual(second.body);
  });
});

describe("in-flight protection, responses and idempotency", () => {
  it("disables each submit button in flight, blocks duplicate clicks, then re-enables", async () => {
    const run = setupOpenRun("se-ui-53-inflight-");
    writeCommon(run);
    const deferred: Array<{ resolve: (response: Response) => void; info: CapturedPost }> = [];
    const spy = installFetchSpy({
      onPost: (info) =>
        new Promise<Response>((resolve) => {
          deferred.push({ resolve, info });
        }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-pause");

    const targets: Array<{ submit: string; result: string; prepare?: () => void }> = [
      { submit: "submit-pause", result: "pause-result" },
      { submit: "submit-resume", result: "resume-result" },
      {
        submit: "submit-rerun",
        result: "rerun-result",
        prepare: () => setField("rerun-task-id", "T2.1"),
      },
      {
        submit: "submit-adjudicate",
        result: "adjudicate-result",
        prepare: () => {
          setField("adjudicate-task-id", "T2.1");
          setField("adjudicate-decision", "accept");
          setField("adjudicate-reason", "ok");
        },
      },
      {
        submit: "submit-eval-decision",
        result: "eval-decision-result",
        prepare: () => {
          setField("eval-decision-evaluation-id", "eval-0001");
          setField("eval-decision-choice", "accept");
          setField("eval-decision-reason", "ok");
          setField("eval-decision-required-changes", "");
        },
      },
    ];

    for (let index = 0; index < targets.length; index += 1) {
      const target = targets[index];
      target.prepare?.();
      await waitEnabled(target.submit);
      clickSubmit(target.submit);
      await waitFor(() => expect(deferred.length).toBe(index + 1), { timeout: WAIT });
      await waitFor(() => {
        const button = screen.getByTestId(target.submit) as HTMLButtonElement;
        expect(button.disabled, `${target.submit} disabled in flight`).toBe(true);
      }, { timeout: WAIT });
      fireEvent.click(screen.getByTestId(target.submit));
      await sleep(40);
      expect(spy.posts.length, `${target.submit} duplicate click blocked`).toBe(index + 1);
      expect(deferred.length).toBe(index + 1);

      const { info } = deferred[index];
      deferred[index].resolve(jsonResponse(202, { ok: true, file: `${info.key}.json` }));
      await waitResult(target.result, "submitted", "202");
      await waitEnabled(target.submit);
      expect((screen.getByTestId(target.submit) as HTMLButtonElement).disabled).toBe(false);
    }
  });

  it("maps real server 200 already processed to processed with effect wording", async () => {
    const run = setupOpenRun("se-ui-53-processed-");
    writeCommon(run);
    const spy = installFetchSpy({
      onPost: (info) => {
        writeJson(
          path.join(run.runDir, "control", "done", `${info.key}.json`),
          info.body,
        );
        return undefined;
      },
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-resume");

    clickSubmit("submit-resume");
    const result = await waitResult("resume-result", "processed", "200");
    expect(result.textContent ?? "").toContain("已处理");
    expect(result.textContent ?? "").toContain("已生效");
    await waitPosts(spy.posts, 1);
    expect(spy.posts[0].key).toMatch(UUID_V4);
    expect(fs.existsSync(controlFile(run, spy.posts[0].key as string))).toBe(false);
    await waitEnabled("submit-resume");
  });

  it("maps real server 409 DUPLICATE_PENDING to duplicate_pending", async () => {
    const run = setupOpenRun("se-ui-53-duplicate-");
    writeCommon(run);
    const spy = installFetchSpy({
      onPost: (info) => {
        writeJson(controlFile(run, info.key as string), info.body);
        return undefined;
      },
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-rerun");

    setField("rerun-task-id", "T2.1");
    clickSubmit("submit-rerun");
    const result = await waitResult("rerun-result", "duplicate_pending", "409");
    expect(result.getAttribute("data-code")).toBe("DUPLICATE_PENDING");
    expect(result.textContent ?? "").toContain("尚未被消费");
    await waitPosts(spy.posts, 1);
    expect(pendingControlFiles(run)).toHaveLength(1);
    await waitEnabled("submit-rerun");
  });

  it("maps real 409 RUN_SEALED from sealed manifest to rejected with sealed wording", async () => {
    const run = setupOpenRun("se-ui-53-sealed-");
    writeCommon(run);
    writeJson(path.join(run.runDir, "manifest.json"), {
      run_id: run.runId,
      sealed_at: "2026-12-19T00:00:00Z",
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-eval-decision");

    setField("eval-decision-evaluation-id", "eval-0001");
    setField("eval-decision-choice", "terminate");
    setField("eval-decision-reason", "terminate run");
    setField("eval-decision-required-changes", "");
    clickSubmit("submit-eval-decision");
    const result = await waitResult("eval-decision-result", "rejected", "409");
    expect(result.getAttribute("data-code")).toBe("RUN_SEALED");
    expect(result.textContent ?? "").toContain("已封存");
    expect(pendingControlFiles(run)).toHaveLength(0);
    await waitEnabled("submit-eval-decision");
  });

  it("maps 400 INVALID_BODY and INVALID_IDEMPOTENCY_KEY to rejected", async () => {
    const run = setupOpenRun("se-ui-53-400-");
    writeCommon(run);
    let code = "INVALID_BODY";
    installFetchSpy({
      onPost: () =>
        jsonResponse(400, { ok: false, error: { code, message: `rejected ${code}` } }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-rerun");

    setField("rerun-task-id", "T2.1");
    clickSubmit("submit-rerun");
    const first = await waitResult("rerun-result", "rejected", "400");
    expect(first.getAttribute("data-code")).toBe("INVALID_BODY");
    await waitEnabled("submit-rerun");

    code = "INVALID_IDEMPOTENCY_KEY";
    clickSubmit("submit-resume");
    await waitResult("resume-result", "rejected", "400");
    await waitFor(() => {
      expect(screen.getByTestId("resume-result").getAttribute("data-code")).toBe(
        "INVALID_IDEMPOTENCY_KEY",
      );
    });
    expect(pendingControlFiles(run)).toHaveLength(0);
  });

  it("maps 500 WRITE_FAILED to failed", async () => {
    const run = setupOpenRun("se-ui-53-500-");
    writeCommon(run);
    installFetchSpy({
      onPost: () =>
        jsonResponse(500, {
          ok: false,
          error: { code: "WRITE_FAILED", message: "could not write control command" },
        }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-pause");

    clickSubmit("submit-pause");
    const result = await waitResult("pause-result", "failed", "500");
    expect(result.getAttribute("data-code")).toBe("WRITE_FAILED");
    await waitEnabled("submit-pause");
  });

  it("maps network failure on POST /control to error without blocking GETs", async () => {
    const run = setupOpenRun("se-ui-53-network-");
    writeCommon(run);
    installFetchSpy({
      onPost: () => Promise.reject(new TypeError("Failed to fetch")),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-resume");

    clickSubmit("submit-resume");
    let result: HTMLElement | undefined;
    await waitFor(() => {
      result = screen.getByTestId("resume-result");
      expect(result.getAttribute("data-kind")).toBe("error");
      const status = result.getAttribute("data-status");
      expect([null, "", "0"]).toContain(status);
    }, { timeout: WAIT });
    await waitEnabled("submit-resume");
  });

  it("submission does not imply effect: state.json and run banner only change after state refresh", async () => {
    const run = setupOpenRun("se-ui-53-no-effect-");
    writeCommon(
      run,
      {
        tasks: [
          {
            id: "T2.1",
            status: "RUNNING",
            attempt: 1,
            attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }],
          },
        ],
        tickets: [
          { id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "RUNNING" },
        ],
      },
      [{ id: "T2.1", phase: "coding" }],
    );
    const statePath = path.join(run.runDir, "state.json");
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("running");
      expect(screen.getByTestId("task-T2.1").getAttribute("data-status")).toBe("RUNNING");
    }, { timeout: WAIT });
    const before = fs.readFileSync(statePath, "utf8");

    clickSubmit("submit-pause");
    const result = await waitResult("pause-result", "submitted", "202");
    expect(result.textContent ?? "").toContain("尚未生效");
    await sleep(120);
    expect(fs.readFileSync(statePath, "utf8")).toBe(before);
    expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("running");
    expect(screen.getByTestId("task-T2.1").getAttribute("data-status")).toBe("RUNNING");

    writeJson(statePath, {
      run_id: run.runId,
      seq: 2,
      status: "paused",
      tasks: [
        {
          id: "T2.1",
          status: "DONE",
          attempt: 1,
          attempts: [{ attempt_no: 1, ticket_ids: ["T2.1-a1-N_code"] }],
        },
      ],
      tickets: [
        { id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, status: "DONE" },
      ],
    });
    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("paused");
      expect(screen.getByTestId("task-T2.1").getAttribute("data-status")).toBe("DONE");
    }, { timeout: WAIT });
  });

  it("refreshes rejected-panel promptly after submit even with a 1000ms poll interval", async () => {
    const run = setupOpenRun("se-ui-53-rejected-refresh-");
    writeCommon(run);
    const rejectedUuid = "abababab-abab-4bab-8bab-abababababab";
    installFetchSpy({
      onPost: (info) => {
        writeJson(
          path.join(run.runDir, "control", "rejected", `${rejectedUuid}.json`),
          info.body,
        );
        writeJson(
          path.join(run.runDir, "control", "rejected", `${rejectedUuid}.reason.json`),
          {
            code: "INVALID_COMMAND",
            message: "command was rejected",
            at: "2026-12-19T10:00:00Z",
          },
        );
        return undefined;
      },
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: 1000 });
    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("running");
    }, { timeout: WAIT });
    expect(screen.queryByTestId("rejected-panel")).toBeNull();
    await findTestId("control-pause");

    const started = Date.now();
    clickSubmit("submit-pause");
    const row = await screen.findByTestId(`rejected-${rejectedUuid}`, {}, { timeout: 800 });
    expect(Date.now() - started).toBeLessThan(900);
    expect(row.getAttribute("data-reason")).toBe("ok");
    const text = row.textContent ?? "";
    expect(text).toContain("pause");
    expect(text).toContain("INVALID_COMMAND");
    expect(text).toContain("command was rejected");
    expect(screen.getByTestId("rejected-panel")).toBeTruthy();
    await waitResult("pause-result", "submitted", "202");
  });
});

describe("read-only boundaries for interventions", () => {
  it("only uses whitelisted requests, keeps state untouched, and hides unknown chain-of-thought fields", async () => {
    const run = setupOpenRun("se-ui-53-boundaries-");
    writeCommon(run, { hidden_reasoning: "COT-SENTINEL-53" });
    const spy = installFetchSpy();
    const server = await startTrackedServer(run);
    const before = snapshotTree(run.runDir);
    renderApp(server.base, { pollIntervalMs: POLL });
    await findTestId("control-pause");
    await waitFor(() => {
      expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("running");
    }, { timeout: WAIT });
    expect(document.body.textContent ?? "").not.toContain("COT-SENTINEL-53");

    clickSubmit("submit-pause");
    await waitResult("pause-result", "submitted", "202");
    await waitPosts(spy.posts, 1);
    const key = spy.posts[0].key as string;
    await waitFor(() => expect(fs.existsSync(controlFile(run, key))).toBe(true));

    const allowedFiles = new Set([
      "state.json",
      "graph.json",
      "events.jsonl",
      "layout.json",
      "manifest.json",
    ]);
    const allowedDirs = [
      "artifacts",
      "logs",
      "quarantine",
      "targets",
      "evaluations",
      "acceptances",
      "control/rejected",
    ];
    for (const request of spy.requests) {
      const pathname = new URL(request.url).pathname;
      if (request.method === "POST") {
        expect(pathname, request.url).toBe("/control");
        continue;
      }
      expect(request.method, request.url).toBe("GET");
      expect(pathname.startsWith("/data/"), request.url).toBe(true);
      const rel = decodeURIComponent(pathname.slice("/data/".length)).replace(/\/+$/, "");
      const allowed =
        allowedFiles.has(rel) ||
        allowedDirs.some((dir) => rel === dir || rel.startsWith(`${dir}/`));
      expect(allowed, `request outside whitelist: ${pathname}`).toBe(true);
      expect(pathname).not.toContain("/project/");
      expect(pathname).not.toContain("/.se/");
      expect(pathname).not.toContain("/data/control/done");
    }

    const after = snapshotTree(run.runDir);
    for (const [file, content] of Object.entries(before)) {
      expect(after[file], file).toBe(content);
    }
    const added = Object.keys(after).filter((file) => !(file in before));
    expect(added).toEqual([`control/${key}.json`]);
  });
});
