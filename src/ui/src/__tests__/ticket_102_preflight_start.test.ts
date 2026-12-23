// @vitest-environment node
/**
 * #102 backend acceptance: real read-only preflight against a temporary project,
 * plus the authenticated start route's preflight gate and idempotent HTTP retries.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createAppService, type AppServiceInstance } from "../../server/app-service.ts";
import { createPreflightService } from "../../server/preflight-service.ts";
import type { RunSupervisorPort } from "../../server/run-supervisor.ts";
import type { PreflightResult, StartRunRequest } from "../../../shared/app-contract.ts";
import type { SupervisorSnapshot, SupervisorStartResult } from "../../../shared/supervisor-contract.ts";

const APP_ROOT = resolve(process.cwd(), "../..");
const roots: string[] = [];
const services: AppServiceInstance[] = [];

afterEach(async () => {
  for (const service of services.splice(0)) await service.close();
  for (const root of roots.splice(0)) await rm(root, { recursive: true, force: true });
});

async function tempRoot(): Promise<string> {
  const root = await mkdtemp(join(tmpdir(), "se-ticket102-"));
  roots.push(root);
  return root;
}

function record(processState: string, projectPath: string, runId: string | null, supervisionId = "sup-active") {
  return { supervisionId, projectPath, processState, runId };
}

function supervisorWith(records: readonly unknown[], startNewRun?: RunSupervisorPort["startNewRun"]): RunSupervisorPort {
  const snapshot = {
    capabilities: { startNewRun: true, resumeExistingRun: true },
    evidence: {},
    records,
    notices: [],
  } as unknown as SupervisorSnapshot;
  return {
    capabilities: snapshot.capabilities,
    evidence: snapshot.evidence,
    snapshot: () => snapshot,
    startNewRun: startNewRun ?? vi.fn(async () => ({ supervision: { supervisionId: "sup-new" } }) as unknown as SupervisorStartResult),
    stop: vi.fn(),
    pause: vi.fn(),
    resumeExistingRun: vi.fn(),
    shutdown: vi.fn(async () => undefined),
  } as unknown as RunSupervisorPort;
}

function readyPreflight(): PreflightResult {
  return {
    ready: true,
    projectPath: join(APP_ROOT, "project"),
    checkedAt: "2026-12-23T02:00:00.000Z",
    checks: [{ id: "project", category: "project", level: "pass", reason: "ok", hint: null }],
    resumableRuns: [],
  };
}

describe("#102 real project preflight", () => {
  it("loads real Python config, warns without config, rejects bad config and conflicts, and finds only genuinely resumable runs", async () => {
    const root = await tempRoot();
    const project = join(root, "demo-project");
    await mkdir(join(project, "runs"), { recursive: true });
    await writeFile(join(project, "se.toml"), "[paths]\nruns_dir = \"runs\"\n", "utf8");

    const runs = join(project, "runs");
    const write = async (runId: string, manifest: string | null, state: unknown) => {
      const dir = join(runs, runId);
      await mkdir(dir, { recursive: true });
      if (manifest !== null) await writeFile(join(dir, "manifest.json"), manifest, "utf8");
      if (state !== undefined) await writeFile(join(dir, "state.json"), JSON.stringify(state), "utf8");
    };
    await write("run-resume", "{}", { status: "paused", updated_at: "2026-12-22T10:00:00Z" });
    await write("run-active", "{}", { status: "running", updated_at: "2026-12-22T11:00:00Z" });
    await write("run-sealed", "{\"sealed_at\":\"2026-12-22T12:00:00Z\"}", { status: "running" });
    await write("run-done", "{}", { status: "completed" });
    await write("run-no-state", "{}", undefined);
    await write("run-bad-manifest", "{broken", { status: "running" });

    const records = [
      record("alive", join(root, "other-project"), "run-active", "sup-active"),
      record("exited", project, "run-done", "sup-old"),
    ];
    const service = createPreflightService({
      projectRoot: APP_ROOT,
      env: process.env,
      timeoutMs: 20_000,
      getSupervisor: () => supervisorWith(records),
    });

    const ready = await service.check(project);
    expect(ready.ready).toBe(true);
    expect(ready.projectPath).toBe(project);
    expect(Object.fromEntries(ready.checks.map((item) => [item.id, item.level]))).toMatchObject({
      project: "pass", runtime: "pass", config: "pass", output: "pass", supervisor: "pass",
    });
    expect(ready.resumableRuns).toEqual([{ runId: "run-resume", status: "paused", updatedAt: "2026-12-22T10:00:00Z" }]);

    const missingConfig = await service.check(join(root, "no-config"));
    expect(missingConfig.ready).toBe(false);
    expect(missingConfig.checks.find((item) => item.id === "project")?.level).toBe("block");

    await mkdir(join(root, "no-config"));
    const defaulted = await service.check(join(root, "no-config"));
    expect(defaulted.ready).toBe(true);
    expect(defaulted.checks.find((item) => item.id === "config")?.level).toBe("warn");
    expect(defaulted.checks.find((item) => item.id === "config")?.reason).toContain("默认配置");

    const broken = join(root, "broken-config");
    await mkdir(broken);
    await writeFile(join(broken, "se.toml"), "[model\nname = 'unterminated\n", "utf8");
    const invalid = await service.check(broken);
    expect(invalid.ready).toBe(false);
    expect(invalid.checks.find((item) => item.id === "config")?.level).toBe("block");
    expect(invalid.checks.find((item) => item.id === "runtime")?.level).toBe("pass");
    expect(invalid.checks.find((item) => item.id === "output")?.level).toBe("block");

    const fileNotDirectory = join(root, "plain-file.txt");
    await writeFile(fileNotDirectory, "not a project", "utf8");
    const invalidPath = await service.check(fileNotDirectory);
    expect(invalidPath.ready).toBe(false);
    expect(invalidPath.checks.find((item) => item.id === "project")?.reason).toContain("不是目录");

    const conflicted = createPreflightService({
      projectRoot: APP_ROOT,
      env: process.env,
      timeoutMs: 20_000,
      getSupervisor: () => supervisorWith([record("starting", project.toLowerCase(), null)]),
    });
    const blocked = await conflicted.check(project);
    expect(blocked.ready).toBe(false);
    expect(blocked.checks.find((item) => item.id === "supervisor")?.level).toBe("block");
    expect(blocked.checks.find((item) => item.id === "supervisor")?.reason).toContain("已有活动运行");
  }, 60_000);
});

describe("#102 controlled start route", () => {
  it("repeats preflight, rejects blocked starts, reuses one in-flight start per key and allows a new attempt after failure", async () => {
    const root = await tempRoot();
    const check = vi.fn(async () => readyPreflight());
    const startNewRun = vi.fn(async (_input: { projectPath: string; idea: string }) => ({ supervision: { supervisionId: "sup-1" } }) as unknown as SupervisorStartResult);
    const supervisor = supervisorWith([], startNewRun);
    const service = createAppService({
      appInfo: { name: "SE test", version: "0.0.0", platform: "win32" },
      runsDir: join(root, "runs"),
      assetsDir: join(root, "assets"),
      projectRoot: APP_ROOT,
      userDataDir: join(root, "user-data"),
      secureCookies: false,
      environmentService: { startCheck: () => ({ status: "idle" }), snapshot: () => ({ status: "idle" }) } as never,
      preflightService: { check },
      supervisor,
    });
    services.push(service);
    const address = await service.start();
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    const cookie = boot.headers.get("set-cookie")!.split(";")[0]!;
    await boot.text();
    const post = async (path: string, body: unknown, headers: Record<string, string> = {}) =>
      fetch(`${address.origin}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Origin: address.origin, Cookie: cookie, ...headers },
        body: JSON.stringify(body),
      });
    const input: StartRunRequest = { projectPath: join(APP_ROOT, "project"), idea: "real idea" };

    const blockedCheck = check;
    blockedCheck.mockResolvedValueOnce({
      ...readyPreflight(), ready: false,
      checks: [{ id: "config", category: "config", level: "block", reason: "配置加载失败", hint: null }],
    });
    const retryKey = "confirm-00000001";
    const blocked = await post("/api/supervisor/runs", input, { "Idempotency-Key": retryKey });
    expect(blocked.status).toBe(409);
    expect(await blocked.json()).toMatchObject({ ok: false, error: { code: "PREFLIGHT_BLOCKED", message: expect.stringContaining("配置加载失败") } });
    expect(startNewRun).not.toHaveBeenCalled();
    expect(check).toHaveBeenCalledWith(input.projectPath);

    // A rejected request releases its key so an explicit retry with the same confirmation can proceed.
    const retried = await post("/api/supervisor/runs", input, { "Idempotency-Key": retryKey });
    expect(retried.status).toBe(202);
    expect(await retried.json()).toMatchObject({ ok: true, data: { supervision: { supervisionId: "sup-1" } } });
    expect(startNewRun).toHaveBeenCalledTimes(1);

    let release!: (value: SupervisorStartResult) => void;
    const pending = new Promise<SupervisorStartResult>((done) => { release = done; });
    startNewRun.mockReturnValueOnce(pending);
    const key = "confirm-00000002";
    const first = post("/api/supervisor/runs", input, { "Idempotency-Key": key });
    const second = post("/api/supervisor/runs", input, { "Idempotency-Key": key });
    await vi.waitFor(() => expect(startNewRun).toHaveBeenCalledTimes(2));
    expect(check).toHaveBeenCalledTimes(3);
    release({ supervision: { supervisionId: "sup-shared" } } as unknown as SupervisorStartResult);
    const [left, right] = await Promise.all([first, second]);
    expect(left.status).toBe(202);
    expect(right.status).toBe(202);
    expect(await left.json()).toMatchObject({ ok: true, data: { supervision: { supervisionId: "sup-shared" } } });
    expect(await right.json()).toMatchObject({ ok: true, data: { supervision: { supervisionId: "sup-shared" } } });
    expect(startNewRun).toHaveBeenCalledTimes(2);

    const conflict = await post("/api/supervisor/runs", { ...input, idea: "different idea" }, { "Idempotency-Key": key });
    expect(conflict.status).toBe(409);
    expect(await conflict.json()).toMatchObject({ ok: false, error: { code: "CONFLICT" } });
    expect(startNewRun).toHaveBeenCalledTimes(2);
    expect(check).toHaveBeenCalledTimes(3);

    const malformed = await post("/api/supervisor/runs", input, { "Idempotency-Key": "short" });
    expect(malformed.status).toBe(400);
    expect(await malformed.json()).toMatchObject({ ok: false, error: { code: "BAD_REQUEST" } });
    expect(startNewRun).toHaveBeenCalledTimes(2);

    const noOrigin = await fetch(`${address.origin}/api/preflight`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: cookie },
      body: JSON.stringify({ projectPath: input.projectPath }),
    });
    expect(noOrigin.status).toBe(403);
    const preflight = await post("/api/preflight", { projectPath: input.projectPath });
    expect(preflight.status).toBe(200);
    expect(await preflight.json()).toMatchObject({ ok: true, data: { ready: true, projectPath: input.projectPath } });
    expect(check).toHaveBeenCalledWith(input.projectPath);
  });
});

describe("#102 start wizard browser entry", () => {
  it("serves the built app at /start without turning unrelated paths into a catch-all", async () => {
    const root = await tempRoot();
    const assetsDir = join(root, "dist");
    await mkdir(assetsDir, { recursive: true });
    await writeFile(join(assetsDir, "index.html"), "<!doctype html><title>SE start</title>", "utf8");
    const service = createAppService({
      appInfo: { name: "SE test", version: "0.0.0", platform: "win32" },
      runsDir: join(root, "runs"),
      assetsDir,
      projectRoot: APP_ROOT,
      userDataDir: join(root, "user-data"),
      secureCookies: false,
      environmentService: { startCheck: () => ({ status: "idle" }), snapshot: () => ({ status: "idle" }) } as never,
    });
    services.push(service);
    const address = await service.start();
    const boot = await fetch(address.bootstrapUrl, { redirect: "manual" });
    const cookie = boot.headers.get("set-cookie")!.split(";")[0]!;
    await boot.text();

    const start = await fetch(`${address.origin}/start`, { headers: { Cookie: cookie } });
    expect(start.status).toBe(200);
    expect(start.headers.get("content-type")).toContain("text/html");
    expect(await start.text()).toContain("<title>SE start</title>");

    const unrelated = await fetch(`${address.origin}/not-a-workbench-route`, { headers: { Cookie: cookie } });
    expect(unrelated.status).toBe(404);
    await unrelated.body?.cancel();
  });
});
