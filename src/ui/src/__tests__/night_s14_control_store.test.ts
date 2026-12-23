// @vitest-environment node
import { afterEach, describe, expect, it } from "vitest";
import { mkdir, mkdtemp, readFile, readdir, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { submitControl } from "../../server/control-store.ts";
import { HttpControlPort, newControlKey, readControlRejection, type InterventionCommand } from "../core/control";
import { createAppService, type AppServiceInstance } from "../../server/app-service.ts";

const roots: string[] = [];
afterEach(async () => { for (const root of roots.splice(0)) await rm(root, { recursive: true, force: true }); });
const RUN = "20261222T120000000000Z-night14";
const KEY = "8df0dc8f-6e36-4a9c-9d3e-32a6b73be528";

async function fixture(sealed = false) {
  const root = await mkdtemp(join(tmpdir(), "se-night14-")); roots.push(root);
  const runs = join(root, "runs"); const run = join(runs, RUN);
  await mkdir(run, { recursive: true }); await mkdir(join(root, "assets"), { recursive: true });
  await writeFile(join(run, "manifest.json"), JSON.stringify(sealed ? { sealed_at: "2026-12-22T12:00:00Z" } : { run_id: RUN }));
  await writeFile(join(run, "state.json"), JSON.stringify({ run_id: RUN, status: "running", tasks: [] }));
  return { root, runs, run };
}
const pause = { type: "pause", kill_running: false } as const;
const all = [
  pause, { type: "resume" }, { type: "rerun-ticket", task_id: "T1" },
  { type: "adjudicate", task_id: "T1", decision: "retry", reason: "再试一次" },
  { type: "evaluation-decision", evaluation_id: "eval-0002", decision: "accept", reason: "接受风险", required_changes: ["保留条件"] },
];

describe("step14 control queue durability", () => {
  it("accepts all five shapes into complete private-temp-free pending commands", async () => {
    const { runs, run } = await fixture();
    for (const command of all) {
      const key = newKey(); const result = await submitControl(runs, RUN, key, command);
      expect(result.status).toBe(202);
      const text = await readFile(join(run, "control", `${key}.json`), "utf8");
      expect(JSON.parse(text)).toEqual(command);
      expect(text.endsWith("\n")).toBe(true);
    }
    expect((await readdir(join(run, "control"), { withFileTypes: true })).map((entry) => entry.name).filter((name) => name.endsWith(".tmp"))).toEqual([]);
  });
  it("keeps duplicate pending intact, promotes done idempotently, and frees rejected keys", async () => {
    const { runs, run } = await fixture();
    const key = newKey(); const body = { type: "resume" };
    expect((await submitControl(runs, RUN, key, body)).status).toBe(202);
    await writeFile(join(run, "control", `${key}.json`), JSON.stringify({ ...body, first: true }));
    const duplicate = await submitControl(runs, RUN, key, body);
    expect(duplicate).toMatchObject({ status: 409, body: { error: { code: "DUPLICATE_PENDING" } } });
    expect(JSON.parse(await readFile(join(run, "control", `${key}.json`), "utf8"))).toEqual({ ...body, first: true });
    await mkdir(join(run, "control", "done"), { recursive: true });
    await rename(join(run, "control", `${key}.json`), join(run, "control", "done", `${key}.json`));
    expect(await submitControl(runs, RUN, key, body)).toMatchObject({ status: 200, body: { status: "already_processed" } });
    const rejected = newKey();
    await mkdir(join(run, "control", "rejected"), { recursive: true });
    await writeFile(join(run, "control", "rejected", `${rejected}.reason.json`), JSON.stringify({ code: "BAD_SHAPE" }));
    expect((await submitControl(runs, RUN, rejected, body)).status).toBe(202);
    expect(JSON.parse(await readFile(join(run, "control", `${rejected}.json`), "utf8"))).toEqual(body);
  });
  it("rejects invalid keys/shapes and sealed runs without creating files", async () => {
    const { runs, run } = await fixture();
    for (const bad of [{ type: "pause", kill_running: "yes" }, { type: "rerun-ticket" }, { type: "adjudicate", task_id: "T1", decision: "accept" }, { type: "unknown" }]) {
      expect((await submitControl(runs, RUN, "not-a-key", bad)).status).toBe(400);
      expect((await submitControl(runs, RUN, newKey(), bad)).status).toBe(400);
    }
    expect((await submitControl(runs, RUN, KEY, pause)).status).toBe(202);
    const sealed = await fixture(true);
    const blocked = await submitControl(sealed.runs, RUN, KEY, pause);
    expect(blocked).toMatchObject({ status: 409, body: { error: { code: "RUN_SEALED" } } });
    await expect(readdir(join(sealed.run, "control"), { withFileTypes: true })).rejects.toMatchObject({ code: "ENOENT" });
    expect((await submitControl(runs, "missing-run", KEY, pause)).status).toBe(404);
    expect((await readdir(join(run, "control"), { withFileTypes: true })).map((entry) => entry.name).filter((name) => name.endsWith(".tmp"))).toEqual([]);
  });
  it("serializes same-key double click to one write and one duplicate", async () => {
    const { runs } = await fixture();
    const [a, b] = await Promise.all([submitControl(runs, RUN, KEY, pause), submitControl(runs, RUN, KEY, pause)]);
    expect([a.status, b.status].sort()).toEqual([202, 409]);
  });
});
function newKey() { return newKeyForTest(); }
function newKeyForTest() { return newControlKey(); }

describe("step14 HTTP client and rejection preview", () => {
  it("maps 202/200/409/400/403/500/network without inventing success", async () => {
    const key = newControlKey(); expect(key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    const calls: Array<{ status: number; body: unknown }> = [
      { status: 202, body: { ok: true, file: `${key}.json` } }, { status: 200, body: { ok: true, status: "already_processed" } },
      { status: 409, body: { ok: false, error: { code: "DUPLICATE_PENDING", message: "pending" } } }, { status: 409, body: { ok: false, error: { code: "RUN_SEALED", message: "sealed" } } },
      { status: 400, body: { ok: false, error: { code: "INVALID_COMMAND", message: "bad" } } }, { status: 403, body: { ok: false, error: { code: "FORBIDDEN", message: "no" } } }, { status: 500, body: { ok: false, error: { code: "WRITE_FAILED", message: "disk" } } },
    ];
    for (const item of calls) {
      const port = new HttpControlPort({ fetcher: async () => new Response(JSON.stringify(item.body), { status: item.status }) });
      const result = await port.submit(RUN, pause, key);
      expect(result.status).toBe(item.status);
      if (item.status === 202) expect(result).toMatchObject({ kind: "submitted", file: `${key}.json` });
      if (item.status === 200) expect(result.kind).toBe("processed");
      if (item.status === 409) expect(result.kind).toBe((item.body as { error: { code: string } }).error.code === "DUPLICATE_PENDING" ? "duplicate_pending" : "sealed");
      if (item.status === 400 || item.status === 403) expect(result.kind).toBe("rejected");
      if (item.status === 500) expect(result.kind).toBe("failed");
    }
    const offline = new HttpControlPort({ fetcher: async () => { throw new Error("offline"); } });
    expect((await offline.submit(RUN, pause, key)).kind).toBe("network");
  });
  it("reads the actual app-service preview envelope and direct rejection records", async () => {
    const key = newControlKey();
    const preview = new Response(JSON.stringify({ ok: true, data: { kind: "file", encoding: "utf8", content: JSON.stringify({ code: "STALE_TARGET", message: "target changed" }) } }), { status: 200 });
    expect(await readControlRejection(RUN, key, { fetcher: async () => preview })).toEqual({ code: "STALE_TARGET", message: "target changed" });
    const direct = new Response(JSON.stringify({ code: "BAD_REASON", message: "empty" }), { status: 200 });
    expect(await readControlRejection(RUN, key, { fetcher: async () => direct })).toEqual({ code: "BAD_REASON", message: "empty" });
    expect(await readControlRejection(RUN, key, { fetcher: async () => new Response("", { status: 404 }) })).toBeNull();
  });
  it("reaches the real app service over loopback with session and reads its rejection envelope", async () => {
    const { root, runs, run } = await fixture(); const services: AppServiceInstance[] = [];
    try {
      const service = createAppService({ appInfo: { name: "night14", version: "0.0.0", platform: "win32" }, runsDir: runs, assetsDir: join(root, "assets"), secureCookies: false });
      services.push(service); const address = await service.start();
      const boot = await fetch(address.bootstrapUrl, { redirect: "manual" }); const cookie = boot.headers.get("set-cookie")?.split(";")[0]; await boot.text(); expect(cookie).toBeTruthy();
      const fetcher: typeof fetch = (input, init) => { const headers = new Headers(init?.headers); headers.set("Cookie", cookie!); headers.set("Origin", address.origin); return fetch(input, { ...init, headers }); };
      const key = newControlKey(); const port = new HttpControlPort({ baseUrl: address.origin, fetcher });
      expect(await port.submit(RUN, pause, key)).toMatchObject({ kind: "submitted", status: 202 });
      expect(JSON.parse(await readFile(join(run, "control", `${key}.json`), "utf8"))).toEqual(pause);
      expect(await port.submit(RUN, pause, key)).toMatchObject({ kind: "duplicate_pending", status: 409, code: "DUPLICATE_PENDING" });
      expect(JSON.parse(await readFile(join(run, "control", `${key}.json`), "utf8"))).toEqual(pause);
      await mkdir(join(run, "control", "done"), { recursive: true });
      await rename(join(run, "control", `${key}.json`), join(run, "control", "done", `${key}.json`));
      expect(await port.submit(RUN, pause, key)).toMatchObject({ kind: "processed", status: 200 });
      const bad = { type: "pause", kill_running: "yes" } as unknown as InterventionCommand;
      expect(await port.submit(RUN, bad, newControlKey())).toMatchObject({ kind: "rejected", status: 400 });
      expect((await readdir(join(run, "control"), { withFileTypes: true })).map((entry) => entry.name).filter((name) => name.endsWith(".json"))).toEqual([]);
      const sealedRun = "20261222T120000000000Z-sealed14";
      await mkdir(join(runs, sealedRun), { recursive: true });
      await writeFile(join(runs, sealedRun, "manifest.json"), JSON.stringify({ sealed_at: "2026-12-22T12:00:00Z" }));
      expect(await port.submit(sealedRun, pause, newControlKey())).toMatchObject({ kind: "sealed", status: 409, code: "RUN_SEALED" });
      await expect(readdir(join(runs, sealedRun, "control"), { withFileTypes: true })).rejects.toMatchObject({ code: "ENOENT" });
      const rejectedKey = newControlKey(); await mkdir(join(run, "control", "rejected"), { recursive: true });
      await writeFile(join(run, "control", "rejected", `${rejectedKey}.reason.json`), JSON.stringify({ code: "ORCH_REJECTED", message: "no longer valid" }));
      expect(await readControlRejection(RUN, rejectedKey, { baseUrl: address.origin, fetcher })).toEqual({ code: "ORCH_REJECTED", message: "no longer valid" });
    } finally { for (const service of services) await service.close(); }
  });
});
