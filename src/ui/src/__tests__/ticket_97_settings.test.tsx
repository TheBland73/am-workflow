/// <reference types="vite/client" />
/** #97 settings, environment checks and allow-listed diagnostics at public boundaries. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { mkdtemp, readFile, rm, writeFile, mkdir } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { parseAppSettings, DEFAULT_APP_SETTINGS, type AppSettings } from "../../../shared/settings-contract";
import { isDiagnosticsBundle, DIAGNOSTICS_TOP_LEVEL_KEYS, type DiagnosticsAbout, type DiagnosticsBundle } from "../../../shared/diagnostics-contract";
import { createSettingsStore, settingsFilePath, SettingsValidationError } from "../../server/settings-store";
import { createDiagnosticsExporter, createErrorLog, sanitizeText } from "../../server/diagnostics";
import { createEnvironmentService, createSystemEnvironmentProbes, type EnvironmentProbe, type ProbeOutcome } from "../../server/environment-service";
import { ENVIRONMENT_CHECK_IDS, type EnvironmentCheckId } from "../../../shared/environment-contract";

const roots: string[] = [];
async function tempRoot(): Promise<string> {
  const root = await mkdtemp(join(tmpdir(), "se-settings-96-"));
  roots.push(root);
  return root;
}
afterEach(async () => {
  vi.restoreAllMocks();
  for (const root of roots.splice(0)) await rm(root, { recursive: true, force: true });
});

const valid: AppSettings = { schemaVersion: 2, theme: "dark", uiScale: "120", reduceMotion: "reduce" };

describe("#97 preferences contract and controlled storage", () => {
  it("defaults missing files, persists a legal save across store instances and rejects unknown or out-of-range input without writing", async () => {
    const dir = await tempRoot();
    const file = settingsFilePath(dir);
    const first = createSettingsStore(file);
    expect(await first.load()).toEqual({ settings: DEFAULT_APP_SETTINGS, status: "defaults", warning: null });
    expect((await first.save(valid)).status).toBe("saved");
    expect(JSON.parse(await readFile(file, "utf8"))).toEqual(valid);
    const reopened = createSettingsStore(file);
    expect(await reopened.load()).toEqual({ settings: valid, status: "saved", warning: null });
    const before = await readFile(file, "utf8");
    for (const bad of [
      { ...valid, extra: true },
      { ...valid, theme: "neon" },
      { ...valid, uiScale: "125" },
      { ...valid, reduceMotion: true },
      { ...valid, schemaVersion: 3 },
      { ...valid, theme: "system" },
      { ...valid, uiScale: 120 },
      { theme: "light", uiScale: "100", reduceMotion: "system" },
      null, [], "dark",
    ]) {
      await expect(reopened.save(bad)).rejects.toBeInstanceOf(SettingsValidationError);
      expect(parseAppSettings(bad).ok).toBe(false);
      expect(await readFile(file, "utf8")).toBe(before);
    }
    expect(reopened.snapshot().settings).toEqual(valid);
  });

  it("keeps corrupt bytes untouched on load and only overwrites after an explicit valid save", async () => {
    const dir = await tempRoot();
    const file = settingsFilePath(dir);
    const corrupt = "{ not json\n";
    await writeFile(file, corrupt, "utf8");
    const store = createSettingsStore(file);
    const fallback = await store.load();
    expect(fallback.status).toBe("corrupt");
    expect(fallback.settings).toEqual(DEFAULT_APP_SETTINGS);
    expect(fallback.warning).toContain("未被修改");
    expect(await readFile(file, "utf8")).toBe(corrupt);
    await expect(store.save({ ...valid, unknown: "x" })).rejects.toBeInstanceOf(SettingsValidationError);
    expect(await readFile(file, "utf8")).toBe(corrupt);
    expect(await store.save({ ...DEFAULT_APP_SETTINGS })).toMatchObject({ status: "saved", warning: null });
    expect(await readFile(file, "utf8")).not.toBe(corrupt);
  });

  it("serializes concurrent saves so the last accepted value is the persisted value", async () => {
    const dir = await tempRoot();
    await mkdir(dir, { recursive: true });
    const file = settingsFilePath(dir);
    const store = createSettingsStore(file);
    const values = [
      { ...valid, theme: "light" as const },
      { ...valid, theme: "dark" as const, uiScale: "110" as const },
      { ...valid, theme: "light" as const, uiScale: "120" as const },
    ];
    await Promise.all(values.map((value) => store.save(value)));
    const accepted = values[values.length - 1];
    expect(JSON.parse(await readFile(file, "utf8"))).toEqual(accepted);
    expect((await createSettingsStore(file).load()).settings).toEqual(accepted);
  });

  it("migrates legacy v1 settings on read and rejects invalid v2 themes without rewriting files", async () => {
    expect(parseAppSettings({ schemaVersion: 1, theme: "system", uiScale: "110", reduceMotion: "allow" })).toEqual({
      ok: true,
      settings: { schemaVersion: 2, theme: "light", uiScale: "110", reduceMotion: "allow" },
    });
    expect(parseAppSettings({ schemaVersion: 1, theme: "light", uiScale: "90", reduceMotion: "system" })).toEqual({
      ok: true,
      settings: { schemaVersion: 2, theme: "light", uiScale: "90", reduceMotion: "system" },
    });
    expect(parseAppSettings({ schemaVersion: 1, theme: "dark", uiScale: "120", reduceMotion: "reduce" })).toEqual({
      ok: true,
      settings: { schemaVersion: 2, theme: "dark", uiScale: "120", reduceMotion: "reduce" },
    });
    const rejectedV2 = parseAppSettings({ schemaVersion: 2, theme: "system", uiScale: "100", reduceMotion: "system" });
    expect(rejectedV2.ok).toBe(false);
    if (!rejectedV2.ok) {
      expect(rejectedV2.issues.join(" ")).toMatch(/theme/i);
      expect(rejectedV2.issues.join(" ")).not.toMatch(/schemaVersion/i);
    }

    const dir = await tempRoot();
    const file = settingsFilePath(dir);
    const legacy = JSON.stringify({ schemaVersion: 1, theme: "system", uiScale: "110", reduceMotion: "allow" });
    await writeFile(file, legacy, "utf8");
    const migrated = await createSettingsStore(file).load();
    expect(migrated).toEqual({
      settings: { schemaVersion: 2, theme: "light", uiScale: "110", reduceMotion: "allow" },
      status: "saved",
      warning: null,
    });

    const invalidV2 = JSON.stringify({ schemaVersion: 2, theme: "system", uiScale: "110", reduceMotion: "allow" });
    await writeFile(file, invalidV2, "utf8");
    const store = createSettingsStore(file);
    const fallback = await store.load();
    expect(fallback.status).toBe("corrupt");
    expect(fallback.settings).toEqual(DEFAULT_APP_SETTINGS);
    await expect(store.save({ schemaVersion: 2, theme: "system", uiScale: "110", reduceMotion: "allow" } as unknown as AppSettings))
      .rejects.toBeInstanceOf(SettingsValidationError);
    expect(await readFile(file, "utf8")).toBe(invalidV2);
  });
});

describe("#97 environment checks, monotonic capability and refresh", () => {
  function outcomes(overrides: Partial<Record<EnvironmentCheckId, () => Promise<ProbeOutcome>>> = {}) {
    const calls: EnvironmentCheckId[] = [];
    const probes = {} as Record<EnvironmentCheckId, EnvironmentProbe>;
    for (const id of ENVIRONMENT_CHECK_IDS) {
      const outcome = id === "os-architecture" || id === "python-runtime" || id === "project-access" || id === "loopback-port"
        ? { status: "ready" as const, summary: id + " ok" }
        : { status: "warning" as const, summary: id + " optional missing" };
      const override = overrides[id];
      probes[id] = override ?? (async () => { calls.push(id); return outcome; });
    }
    return { probes, calls };
  }

  it("reports unchecked before probing, keeps optional warnings non-blocking, and gates run:start on a complete ready check", async () => {
    const { probes } = outcomes();
    let hostEnabled = true;
    const service = createEnvironmentService({
      projectRoot: "C:/fixture",
      now: () => 1000,
      probes,
      hostCapabilities: () => [{ id: "run:start", label: "启动", active: hostEnabled, detail: "host" }],
    });
    expect(service.snapshot()).toMatchObject({ state: "unchecked", readiness: "unchecked", checks: [] });
    expect(service.capabilities().find((item) => item.id === "run:start")?.active).toBe(false);
    service.startCheck();
    const done = await service.whenIdle();
    expect(done.state).toBe("checked");
    expect(done.readiness).toBe("ready");
    expect(done.checkedAt).not.toBeNull();
    expect(done.checks.map((check) => check.id)).toEqual([...ENVIRONMENT_CHECK_IDS]);
    expect(done.checks.find((check) => check.id === "git")).toMatchObject({ required: false, status: "warning" });
    expect(done.checks.find((check) => check.id === "model-credential")).toMatchObject({ group: "credentials", status: "warning" });
    expect(service.capabilities().find((item) => item.id === "run:start")?.active).toBe(true);
    hostEnabled = false;
    expect(service.capabilities().find((item) => item.id === "run:start")?.active).toBe(false);
  });

  it("matches the CLI's truthy SE_PROVIDER spellings when deciding whether the credential is required", async () => {
    const root = await tempRoot();
    await writeFile(join(root, "se.toml"), "[model]\napi_key_env = \"SE_TEST_PROVIDER_KEY\"\n", "utf8");
    for (const value of ["1", "true", "TRUE", " yes ", "On"]) {
      const probes = createSystemEnvironmentProbes({ projectRoot: root, env: { SE_PROVIDER: value }, platform: "win32", arch: "x64" });
      expect(await probes["model-credential"]()).toMatchObject({ required: true, status: "fail" });
    }
    for (const value of ["0", "false", "off", "", "  "]) {
      const probes = createSystemEnvironmentProbes({ projectRoot: root, env: { SE_PROVIDER: value }, platform: "win32", arch: "x64" });
      expect(await probes["model-credential"]()).toMatchObject({ required: false, status: "warning" });
    }
    const configured = createSystemEnvironmentProbes({ projectRoot: root, env: { SE_PROVIDER: "yes", SE_TEST_PROVIDER_KEY: "fixture-value" }, platform: "win32", arch: "x64" });
    expect(await configured["model-credential"]()).toMatchObject({ required: true, status: "ready" });
  });

  it("maps missing required probes to blocked, thrown probes to unknown, optional failures to warning and explicit unknown to unknown", async () => {
    const missing = outcomes({ "python-runtime": async () => ({ status: "fail", summary: "missing python" }) });
    const blocked = createEnvironmentService({ projectRoot: "C:/fixture", probes: missing.probes });
    blocked.startCheck();
    expect((await blocked.whenIdle()).readiness).toBe("blocked");
    const thrown = outcomes({ "git": async () => { throw new Error("optional crashed"); } });
    const optional = createEnvironmentService({ projectRoot: "C:/fixture", probes: thrown.probes });
    optional.startCheck();
    const result = await optional.whenIdle();
    expect(result.readiness).toBe("ready");
    expect(result.checks.find((check) => check.id === "git")?.status).toBe("unknown");
    const explicit = outcomes({ "os-architecture": async () => ({ status: "unknown", summary: "cannot tell" }) });
    const unknown = createEnvironmentService({ projectRoot: "C:/fixture", probes: explicit.probes });
    unknown.startCheck();
    expect((await unknown.whenIdle()).readiness).toBe("unknown");
  });

  it("times out a hung probe as unknown and never leaks its late completion into a later snapshot", async () => {
    let release!: (value: ProbeOutcome) => void;
    const late = outcomes({ "os-architecture": () => new Promise<ProbeOutcome>((resolve) => { release = resolve; }) });
    const service = createEnvironmentService({ projectRoot: "C:/fixture", timeoutMs: 15, probes: late.probes, now: () => 500 });
    service.startCheck();
    const timedOut = await service.whenIdle();
    const check = timedOut.checks.find((item) => item.id === "os-architecture");
    expect(check?.status).toBe("unknown");
    expect(check?.summary).toContain("超时");
    expect(timedOut.readiness).toBe("unknown");
    release({ status: "ready", summary: "late value" });
    expect((await service.whenIdle()).checks.find((item) => item.id === "os-architecture")?.summary).toBe("检查超时");
  });

  it("returns checking immediately, deduplicates concurrent rechecks, then permits a fresh check after settlement", async () => {
    let release!: (value: ProbeOutcome) => void;
    const { probes, calls } = outcomes({ "os-architecture": () => new Promise<ProbeOutcome>((resolve) => { release = resolve; }) });
    const service = createEnvironmentService({ projectRoot: "C:/fixture", probes });
    const first = service.startCheck();
    expect(first.state).toBe("checking");
    expect(first.checks).toEqual([]);
    const second = service.startCheck();
    const third = service.startCheck();
    expect(second).toBe(first);
    expect(third).toBe(first);
    release({ status: "ready", summary: "os ready" });
    const finished = await service.whenIdle();
    expect(finished.state).toBe("checked");
    expect(calls.filter((id) => id === "os-architecture")).toHaveLength(0);
    expect(calls.filter((id) => id === "git")).toHaveLength(1);
    const again = service.startCheck();
    expect(again.state).toBe("checking");
    release({ status: "ready", summary: "os ready again" });
    expect((await service.whenIdle()).checks.find((item) => item.id === "os-architecture")?.summary).toBe("os ready again");
    expect(calls.filter((id) => id === "git")).toHaveLength(2);
  });
});

describe("#97 diagnostics export is allow-listed and sanitized", () => {
  const about: DiagnosticsAbout = {
    name: "SE", version: "0.1.0", platform: "win32", buildChannel: "test",
    runtime: { electron: "45", chromium: "146", node: "24" },
    dataDir: "C:\\Users\\Alice\\AppData\\SE", logDir: "C:\\Users\\Alice\\AppData\\SE\\logs",
  };

  it("redacts keys, tokens, credentials and user-home paths while preserving useful structure", () => {
    const text = sanitizeText(
      "sk-proj-ABCDEFGHIJKLMNOP ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 AKIAABCDEFGHIJKLMNOP "
      + "Bearer abcdefghijklmnop https://user:pass@example.test/x api_key=topsecretvalue "
      + "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuvwxyz "
      + "C:\\Users\\Alice\\project\\a.txt /home/bob/private and C:\\Users\\Carol\\Desktop",
      { homeDir: "C:\\Users\\Alice" },
    );
    for (const secret of ["ABCDEFGHIJKLMNOP", "ghp_", "AKIAABCDEFGHIJKLMNOP", "abcdefghijklmnop", "topsecretvalue", "eyJhbGci", "Alice", "bob", "Carol"]) {
      expect(text).not.toContain(secret);
    }
    expect(text).toContain("<USER_HOME>");
    expect(text).toContain("[REDACTED_KEY]");
    expect(text).toContain("[REDACTED_TOKEN]");
    expect(text).toContain("[REDACTED_CREDENTIALS]@example.test");
    expect(text).toContain("api_key=[REDACTED]");
  });

  it("redacts credential-shaped JSON fields and arbitrary shell or JSON environment assignments", () => {
    const text = sanitizeText(
      '{"password":"hunter-two","DEEPSEEK_API_KEY":"deepseek-value","SAFE_FIELD":"kept-secret","nested":{"x":1}} '
      + "export DATABASE_URL=postgres://user:pw@localhost/db; RAILWAY_TOKEN='railway-value' SAFE=plain-value "
      + "password: 'single-quoted' token=inline-value",
    );
    for (const secret of ["hunter-two", "deepseek-value", "kept-secret", "postgres://user:pw@localhost/db", "railway-value", "plain-value", "single-quoted", "inline-value"]) {
      expect(text).not.toContain(secret);
    }
    expect(text).toContain('"DEEPSEEK_API_KEY":"[REDACTED_ENV]"');
    expect(text).toContain('"SAFE_FIELD":"[REDACTED_ENV]"');
    expect(text).toContain("DATABASE_URL=[REDACTED_ENV]");
    expect(text).toContain("RAILWAY_TOKEN=[REDACTED_ENV]");
    expect(text).toContain("token=[REDACTED]");
    expect(text).toContain('"nested":{"x":1}');
  });

  it("emits only the documented top-level keys, sanitizes nested fields and caps the recent error ring", () => {
    const errors = createErrorLog({ limit: 3, now: () => 1700000000000 });
    for (const value of ["first sk-ABCDEFGHIJKLMNOP", "second token=topsecret", "third C:\\Users\\Alice\\x", "fourth Bearer abcdefghijkl"]) errors.record("scope", new Error(value));
    // Typos in a source object are not smuggled through the exporter.
    const environment = {
      state: "checked", readiness: "blocked", checkedAt: "2026-12-22T00:00:00Z", startedAt: null, durationMs: 12,
      checks: [{ id: "python-runtime", label: "Python", group: "required", required: true, status: "fail", summary: "missing at C:\\Users\\Alice\\python", detail: "sk-ABCDEFGHIJKLMNOP", version: null, location: "C:\\Users\\Alice\\python", hint: "set it", checkedAt: "2026-12-22T00:00:00Z", rawEnv: { SECRET: "do-not-export" } }],
      rawOutput: "do-not-export",
    } as never;
    const exporter = createDiagnosticsExporter({
      about: () => about,
      environment: () => environment,
      capabilities: () => [{ id: "settings:read", label: "设置", active: true, detail: "token=do-not-export" }, { id: "run:start", label: "启动", active: false, detail: "已检查" }],
      errors, homeDir: "C:\\Users\\Alice", now: () => 1700000001000,
    });
    const bundle = exporter.exportBundle();
    expect(Object.keys(bundle)).toEqual([...DIAGNOSTICS_TOP_LEVEL_KEYS]);
    expect(isDiagnosticsBundle(bundle)).toBe(true);
    const json = JSON.stringify(bundle);
    for (const secret of ["sk-ABCDEFGHIJKLMNOP", "topsecret", "abcdefghijkl", "Alice", "do-not-export", "rawEnv", "rawOutput", "SECRET"]) expect(json).not.toContain(secret);
    expect(bundle.recentErrors).toHaveLength(3);
    expect(bundle.recentErrors.map((entry) => entry.message)).toEqual(expect.arrayContaining([expect.stringContaining("second"), expect.stringContaining("third"), expect.stringContaining("fourth")]));
    expect(bundle.recentErrors[0]?.message).not.toContain("first");
    expect(bundle.about.version).toBe("0.1.0");
    expect(bundle.environment.checks[0]?.location).toContain("<USER_HOME>");
    expect(bundle.capabilities.find((item) => item.id === "settings:read")?.detail).toContain("[REDACTED]");
  });

  it("rejects a foreign document larger than the diagnostics size guard", () => {
    const huge = "x".repeat(300 * 1024);
    expect(isDiagnosticsBundle({ schemaVersion: 1, generatedAt: "x", about: { name: huge }, environment: {}, capabilities: [], recentErrors: [] } as unknown as DiagnosticsBundle)).toBe(false);
    const validBundle: DiagnosticsBundle = {
      schemaVersion: 1,
      generatedAt: "2026-12-22T00:00:00.000Z",
      about,
      environment: { state: "unchecked", readiness: "unchecked", checkedAt: null, startedAt: null, durationMs: null, checks: [] },
      capabilities: [{ id: "settings:read", label: "设置", active: true, detail: "可读取" }],
      recentErrors: [{ at: "2026-12-22T00:00:00.000Z", scope: "scope", message: "message" }],
    };
    expect(isDiagnosticsBundle(validBundle)).toBe(true);
    expect(isDiagnosticsBundle({ ...validBundle, about: { ...validBundle.about, name: huge } })).toBe(false);
    expect(isDiagnosticsBundle({ schemaVersion: 1, generatedAt: "x", about: {}, environment: {}, capabilities: [], recentErrors: [], unexpected: true } as unknown as DiagnosticsBundle)).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, about: { ...validBundle.about, extra: true } })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, environment: { ...validBundle.environment, extra: true } })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, capabilities: [{ ...validBundle.capabilities[0], extra: true }] })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, recentErrors: [{ ...validBundle.recentErrors[0], extra: true }] })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, capabilities: [{ id: "x", label: "x", active: "yes", detail: "x" }] })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, capabilities: Array.from({ length: 49 }, (_, i) => ({ id: `c${i}`, label: "x", active: true, detail: "x" })) })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, recentErrors: Array.from({ length: 21 }, () => validBundle.recentErrors[0]) })).toBe(false);
    expect(isDiagnosticsBundle({ ...validBundle, environment: { ...validBundle.environment, state: "checking", readiness: "ready", checks: [{ id: "unknown" }] } })).toBe(false);
  });
});
