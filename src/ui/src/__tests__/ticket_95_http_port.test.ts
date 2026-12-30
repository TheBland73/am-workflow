// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";
import { appendFile, mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createAppService, type AppServiceInstance } from "../../server/app-service.ts";
import { HttpRunDataPort, RunStore } from "../core/run/index.ts";

const tempRoots: string[] = [];
const services: AppServiceInstance[] = [];
afterEach(async () => {
  for (const service of services.splice(0)) await service.close();
  for (const root of tempRoots.splice(0)) await rm(root, { recursive: true, force: true });
});

const json = (value: unknown): string => JSON.stringify(value);
const envelope = (value: unknown, status = 200): Response =>
  new Response(json({ ok: true, data: value }), { status, headers: { "Content-Type": "application/json" } });
const file = (content: string, path = "logs/run-01/anything.txt") => envelope({ path, kind: "file", contentType: "text/plain", encoding: "utf8", content });

describe("HttpRunDataPort against the real controlled app service", () => {
  it("bootstraps a session, reads published run files, aligns events and feeds RunStore", async () => {
    const root = await mkdtemp(join(tmpdir(), "se-ticket95-"));
    tempRoots.push(root);
    const runsDir = join(root, "runs");
    const assetsDir = join(root, "assets");
    const runId = "run-0001";
    const runDir = join(runsDir, runId);
    for (const directory of [
      "targets", "acceptances", "logs/run-01", "evaluations/eval-0001/reviews",
    ]) await mkdir(join(runDir, directory), { recursive: true });
    await mkdir(assetsDir, { recursive: true });
    const state = { run_id: runId, seq: 2, status: "running", tasks: [], tickets: [],
      evaluation: { status: "pending", current_evaluation_id: "eval-0001", current_acceptance_id: "acceptance-0001" } };
    const files: Record<string, string> = {
      "manifest.json": json({ idea: "真实端口验证", created_at: "2026-12-22T08:00:00Z" }),
      "state.json": "\ufeff" + json(state),
      "graph.json": json({ workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] }),
      "layout.json": json({ viewport: { x: 1, y: 2, zoom: 1 }, nodes: {} }),
      "targets/goal.json": "\ufeff" + json({ idea: "真实目标", constraints: ["离线"] }),
      "evaluations/eval-0001/request.json": json({ evaluation_id: "eval-0001", round: 1 }),
      "evaluations/eval-0001/decision.json": json({ decision_id: "decision-0001", outcome: "accept" }),
      "evaluations/eval-0001/input-snapshot.json": json({ snapshot: true }),
      "evaluations/eval-0001/reviews/requirement.json": json({ verdict: "pass" }),
      "acceptances/acceptance-0001.json": json({ acceptance_id: "acceptance-0001", evaluation_id: "eval-0001",
        decision_id: "decision-0001", proposal_revision_id: "rev-1", proposal_hash: "hash-1", acceptance_kind: "auto",
        accepted_at: "2026-12-22T08:00:00Z", waived_blocking_findings: [], conditions: [], advisory_findings: [] }),
      "logs/run-01/result.json": "{坏的 JSON",
    };
    for (const [relative, content] of Object.entries(files)) await writeFile(join(runDir, relative), content, "utf8");
    await writeFile(join(runDir, "private.txt"), "must not be listed", "utf8");
    await writeFile(join(runDir, ".hidden"), "must not be listed", "utf8");
    const first = { seq: 1, event: "run_started", run_id: runId, at: "t1" };
    const second = { seq: 2, event: "ticket_selected", run_id: runId, at: "t2" };
    const third = { seq: 3, event: "run_completed", run_id: runId, at: "t3" };
    await writeFile(join(runDir, "events.jsonl"), `${json(first)}\n${json(second)}\n`, "utf8");
    const service = createAppService({ appInfo: { name: "SE test", version: "0.0.0", platform: "win32" }, runsDir, assetsDir, secureCookies: false });
    services.push(service);
    const address = await service.start();
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    expect(boot.status).toBe(303);
    const setCookie = boot.headers.get("set-cookie");
    expect(setCookie).toBeTruthy();
    const cookie = setCookie!.split(";")[0]!;
    await boot.text();
    let calls = 0;
    const authedFetch: typeof fetch = async (input, init) => {
      calls++;
      const headers = new Headers(init?.headers);
      headers.set("Cookie", cookie);
      return fetch(input, { ...init, headers });
    };
    const port = new HttpRunDataPort({ baseUrl: `${address.origin}/`, fetchImpl: authedFetch, timeoutMs: 5000 });
    const runs = await port.listRuns();
    expect(runs).toMatchObject({ ok: true, data: [{ runId, projectName: "真实端口验证", status: "running" }] });
    const detail = await port.getRun(runId);
    expect(detail).toMatchObject({ ok: true, data: { runId, sealed: false, state: { seq: 2, status: "running" } } });
    expect(await port.readJson(runId, "state.json")).toEqual({ ok: true, data: state });
    expect(await port.readJson(runId, "graph.json")).toMatchObject({ ok: true, data: { tasks: [] } });
    expect(await port.readJson(runId, "layout.json")).toMatchObject({ ok: true, data: { nodes: {} } });
    expect(await port.readJson(runId, "targets/goal.json")).toEqual({ ok: true, data: { idea: "真实目标", constraints: ["离线"] } });
    expect(await port.readJson(runId, "logs/run-01/result.json")).toMatchObject({ ok: false, error: { kind: "malformed" } });
    expect(await port.readJson(runId, "acceptances/acceptance-9999.json")).toMatchObject({ ok: false, error: { kind: "missing" } });
    expect(await port.listDirectory(runId, "targets")).toMatchObject({ ok: true, data: { entries: [{ name: "goal.json", type: "file" }] } });
    expect(await port.listDirectory(runId, "")).toEqual({ ok: true, data: { path: "", entries: [
      { name: "acceptances", type: "dir" }, { name: "evaluations", type: "dir" }, { name: "events.jsonl", type: "file" },
      { name: "graph.json", type: "file" }, { name: "layout.json", type: "file" }, { name: "logs", type: "dir" },
      { name: "manifest.json", type: "file" }, { name: "state.json", type: "file" }, { name: "targets", type: "dir" },
    ] } });
    expect(await port.getCapabilities(runId)).toEqual({ ok: true, data: { flags: {} } });
    const beforeInvalid = calls;
    expect(await port.readText(runId, "../manifest.json")).toMatchObject({ ok: false, error: { kind: "forbidden" } });
    expect(await port.getRun("bad/id")).toMatchObject({ ok: false, error: { kind: "forbidden" } });
    expect(await port.listDirectory(runId, "/etc")).toMatchObject({ ok: false, error: { kind: "forbidden" } });
    expect(calls).toBe(beforeInvalid);
    const full = await port.readEvents(runId, null);
    expect(full.ok).toBe(true);
    if (!full.ok) throw new Error("expected full events");
    expect(full.data.reset).toBe(true);
    expect(full.data.text.split("\n").filter(Boolean)).toHaveLength(2);
    expect(full.data.nextCursor.offset).toBe(full.data.text.length);
    await appendFile(join(runDir, "events.jsonl"), `${json(third)}\n`, "utf8");
    const delta = await port.readEvents(runId, full.data.nextCursor);
    expect(delta.ok).toBe(true);
    if (!delta.ok) throw new Error("expected delta events");
    expect(delta.data.reset).toBe(false);
    expect(delta.data.text).toBe(`${json(third)}\n`);
    expect(delta.data.nextCursor.offset).toBe(full.data.text.length + delta.data.text.length);
    const store = new RunStore(port, { autoStart: false });
    store.openRun(runId);
    await store.refresh();
    const snapshot = store.getSnapshot();
    expect(snapshot.summary.status).toBe("ready");
    expect(snapshot.state.status).toBe("ready");
    expect(snapshot.state.data?.seq).toBe(2);
    expect(snapshot.state.data?.evaluation?.currentEvaluationId).toBe("eval-0001");
    expect(snapshot.graph.status).toBe("ready");
    expect(snapshot.layout.status).toBe("ready");
    expect(snapshot.capabilities).toMatchObject({ status: "ready", capabilities: { flags: {} } });
    expect(snapshot.events.status).toBe("ready");
    expect(snapshot.events.confirmed.map((event) => event.seq)).toEqual([1, 2]);
    expect(snapshot.events.pending.map((event) => event.seq)).toEqual([3]);
    expect(snapshot.events.resetCount).toBe(1);
    expect(snapshot.evaluation.status).toBe("ready");
    expect(snapshot.evaluation.goal).toEqual({ idea: "真实目标", constraints: ["离线"] });
    expect(snapshot.evaluation.request).toMatchObject({ round: 1 });
    expect(snapshot.evaluation.decision).toMatchObject({ outcome: "accept" });
    expect(snapshot.evaluation.inputSnapshot).toEqual({ snapshot: true });
    expect(snapshot.evaluation.reviews.requirement).toEqual({ verdict: "pass" });
    expect(snapshot.evaluation.reviews.feasibility).toBeNull();
    expect(snapshot.evaluation.reviews.delivery).toBeNull();
    expect(snapshot.acceptance.status).toBe("ready");
    expect(snapshot.acceptance.record?.valid).toBe(true);
    expect(snapshot.acceptance.record?.acceptanceId).toBe("acceptance-0001");
    store.closeRun();
    store.dispose();
  });
});

describe("HttpRunDataPort transport and guards", () => {
  it("normalizes baseUrl, encodes segments, permits the root directory and never fetches for invalid ids or capabilities", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fake: typeof fetch = async (input, init) => {
      calls.push({ url: String(input), init });
      const url = String(input);
      if (url.includes("/data/")) {
        return envelope(url.endsWith("/data/")
          ? { path: "", kind: "directory", entries: [] }
          : { path: "logs/a b/run.txt", kind: "file", contentType: "text/plain", encoding: "utf8", content: "ok" });
      }
      return envelope({ runs: [] });
    };
    const port = new HttpRunDataPort({ baseUrl: "http://fixture.local///", fetchImpl: fake, credentials: "include", timeoutMs: 500 });
    expect(await port.listRuns()).toEqual({ ok: true, data: [] });
    expect(calls[0]).toMatchObject({ url: "http://fixture.local/api/runs", init: { method: "GET", credentials: "include", headers: { Accept: "application/json" } } });
    expect(calls[0]!.init?.signal).toBeInstanceOf(AbortSignal);
    expect(await port.listDirectory("run.1", "")).toEqual({ ok: true, data: { path: "", entries: [] } });
    expect(calls[1]!.url).toBe("http://fixture.local/api/runs/run.1/data/");
    expect(await port.readText("run.1", "logs/a b/run.txt")).toEqual({ ok: true, data: "ok" });
    expect(calls[2]!.url).toBe("http://fixture.local/api/runs/run.1/data/logs/a%20b/run.txt");
    const count = calls.length;
    for (const runId of ["", "../x", "a/b", "a b", null, 3]) {
      expect(await port.getRun(runId as string)).toMatchObject({ ok: false, error: { kind: "forbidden" } });
      expect(await port.readText(runId as string, "state.json")).toMatchObject({ ok: false, error: { kind: "forbidden" } });
      expect(await port.getCapabilities(runId as string)).toMatchObject({ ok: false, error: { kind: "forbidden" } });
      expect(await port.listDirectory(runId as string, "")).toMatchObject({ ok: false, error: { kind: "forbidden" } });
      expect(await port.readEvents(runId as string, null)).toMatchObject({ ok: false, error: { kind: "forbidden" } });
    }
    for (const path of ["", "/abs", "../state.json", "state.json/../x", "unknown/x", ".hidden/x", "logs\\x", "logs//x", "logs/\0x", null]) {
      expect(await port.readText("run.1", path as string)).toMatchObject({ ok: false, error: { kind: "forbidden" } });
      expect(await port.readJson("run.1", path as string)).toMatchObject({ ok: false, error: { kind: "forbidden" } });
    }
    expect(calls.length).toBe(count);
    expect(await port.getCapabilities("run.1")).toEqual({ ok: true, data: { flags: {} } });
    expect(calls.length).toBe(count);
  });

  it("maps statuses, malformed envelopes, malformed file JSON, network errors and timeouts", async () => {
    const errorBody = (status: number, code: string, message: string): Response => new Response(json({ ok: false, error: { code, message } }), { status });
    const cases: Array<[() => Response, string, Record<string, unknown>]> = [
      [() => errorBody(404, "NOT_FOUND", "run missing"), "missing", { code: "NOT_FOUND", message: "run missing" }],
      [() => errorBody(401, "UNAUTHENTICATED", "login needed"), "forbidden", { code: "UNAUTHENTICATED", message: "login needed" }],
      [() => new Response("denied", { status: 403 }), "forbidden", { message: "HTTP 403" }],
      [() => errorBody(409, "RUN_SEALED", "sealed"), "http", { status: 409, code: "RUN_SEALED", message: "sealed" }],
      [() => new Response("upstream down", { status: 503 }), "http", { status: 503, message: "HTTP 503" }],
      [() => new Response("{bad", { status: 200 }), "invalid-response", {}],
      [() => new Response(json({ ok: true }), { status: 200 }), "invalid-response", {}],
      [() => new Response(json({ ok: false, error: { code: "NO", message: "x" } }), { status: 200 }), "http", { status: 200, code: "NO" }],
    ];
    for (const [make, kind, shape] of cases) {
      const port = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: vi.fn(async () => make()) });
      const result = await port.readText("run.1", "state.json");
      expect(result.ok).toBe(false);
      if (!result.ok) expect(result.error).toMatchObject({ kind, ...shape });
    }
    const wrongFile = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => envelope({ path: "logs", kind: "directory", entries: [] }) });
    expect(await wrongFile.readText("run.1", "logs")).toMatchObject({ ok: false, error: { kind: "invalid-response" } });
    expect(await wrongFile.listDirectory("run.1", "logs")).toEqual({ ok: true, data: { path: "logs", entries: [] } });
    const wrongDirectory = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => file("text", "state.json") });
    expect(await wrongDirectory.listDirectory("run.1", "logs")).toMatchObject({ ok: false, error: { kind: "invalid-response" } });
    const wrongList = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => envelope({ runs: [{ runId: "run.1" }] }) });
    expect(await wrongList.listRuns()).toMatchObject({ ok: false, error: { kind: "invalid-response" } });
    const wrongDetail = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => envelope({ runId: "run.1" }) });
    expect(await wrongDetail.getRun("run.1")).toMatchObject({ ok: false, error: { kind: "invalid-response" } });
    const malformed = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => file("{oops", "state.json") });
    expect(await malformed.readJson("run.1", "state.json")).toMatchObject({ ok: false, error: { kind: "malformed" } });
    const bom = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => file("\ufeff{\"x\":1}", "state.json") });
    expect(await bom.readJson("run.1", "state.json")).toEqual({ ok: true, data: { x: 1 } });
    const network = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: vi.fn(async () => { throw new TypeError("offline"); }) });
    expect(await network.listRuns()).toMatchObject({ ok: false, error: { kind: "network", message: "offline" } });
    const timeout = new HttpRunDataPort({ baseUrl: "http://fixture.local", timeoutMs: 20, fetchImpl: () => new Promise<Response>(() => undefined) });
    expect(await timeout.listRuns()).toMatchObject({ ok: false, error: { kind: "timeout" } });
    const noFetch = vi.fn<typeof fetch>();
    const preAborted = new AbortController();
    preAborted.abort();
    expect(await new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: noFetch }).listRuns({ signal: preAborted.signal }))
      .toMatchObject({ ok: false, error: { kind: "aborted" } });
    expect(noFetch).not.toHaveBeenCalled();
    const controller = new AbortController();
    const hanging: typeof fetch = (_input, init) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true });
    });
    const pending = new HttpRunDataPort({ baseUrl: "http://fixture.local", timeoutMs: 1000, fetchImpl: hanging }).listRuns({ signal: controller.signal });
    controller.abort();
    expect(await pending).toMatchObject({ ok: false, error: { kind: "aborted" } });
  });

  it("reads event snapshots and deltas using UTF-16 offsets and resets invalid cursors", async () => {
    const text = "a😀b\n";
    const fake: typeof fetch = async () => file(text, "events.jsonl");
    const port = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: fake });
    const length = 5;
    expect(await port.readEvents("run.1", null)).toEqual({ ok: true, data: { reset: true, text, nextCursor: { offset: length } } });
    expect(await port.readEvents("run.1", { offset: 3 })).toEqual({ ok: true, data: { reset: false, text: "b\n", nextCursor: { offset: length } } });
    expect(await port.readEvents("run.1", { offset: 0 })).toEqual({ ok: true, data: { reset: false, text, nextCursor: { offset: length } } });
    for (const offset of [-1, 6, 1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.MAX_SAFE_INTEGER + 1, "2" as unknown as number]) {
      expect(await port.readEvents("run.1", { offset })).toEqual({ ok: true, data: { reset: true, text, nextCursor: { offset: length } } });
    }
    const empty = new HttpRunDataPort({ baseUrl: "http://fixture.local", fetchImpl: async () => file("", "events.jsonl") });
    expect(await empty.readEvents("run.1", null)).toEqual({ ok: true, data: { reset: true, text: "", nextCursor: { offset: 0 } } });
    expect(await empty.readEvents("run.1", { offset: 0 })).toEqual({ ok: true, data: { reset: false, text: "", nextCursor: { offset: 0 } } });
  });
});
