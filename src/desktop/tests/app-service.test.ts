import { request as httpRequest, type IncomingHttpHeaders } from 'node:http';
import { mkdtemp, mkdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
  APP_API_VERSION,
  APP_BOOTSTRAP_TICKET_TTL_MS,
  APP_SESSION_COOKIE,
  APP_SESSION_TTL_MS,
  APP_WRITE_BODY_LIMIT_BYTES,
  isAppInfo,
  isRunDataResult,
  isRunDetail,
  isRunsList,
  parseHumanCommand,
  parsePreflightRequest,
  parseStartRunRequest,
  parseStopRunRequest,
} from '@shared/app-contract';
import { createAppService, type AppServiceAddress, type AppServiceInstance } from '../../ui/server/app-service';

interface RawResponse { status: number; headers: IncomingHttpHeaders; body: string; json: Record<string, unknown> }

let root = '';
let runsDir = '';
let assetsDir = '';
let outsideDir = '';
let service: AppServiceInstance;
let address: AppServiceAddress;
let clock = 1_800_000_000_000;
let cookie = '';
const sandboxArgs = { appInfo: { name: 'SE', version: '0.1.0', platform: 'win32' as const } };
const longReviewName = `T${'a'.repeat(70)}.md`;

async function raw(path: string, init: { method?: string; headers?: Record<string, string>; body?: string | Buffer; port?: number } = {}): Promise<RawResponse> {
  return new Promise((done, reject) => {
    const headers = { ...init.headers };
    if (init.body !== undefined) headers['Content-Length'] = String(Buffer.byteLength(init.body));
    const req = httpRequest({ host: '127.0.0.1', port: init.port ?? address.port, path, method: init.method ?? 'GET', headers }, (res) => {
      const chunks: Buffer[] = [];
      res.on('data', (chunk: Buffer) => chunks.push(chunk));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let json: Record<string, unknown> = {};
        try { json = JSON.parse(text) as Record<string, unknown>; } catch { /* static HTML */ }
        done({ status: res.statusCode ?? 0, headers: res.headers, body: text, json });
      });
    });
    req.on('error', reject);
    if (init.body !== undefined) req.write(init.body);
    req.end();
  });
}

function apiHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return { Cookie: cookie, ...extra };
}

async function writeJson(path: string, value: unknown): Promise<void> {
  await mkdir(join(path, '..'), { recursive: true });
  await writeFile(path, JSON.stringify(value), 'utf8');
}

async function createRun(id: string): Promise<string> {
  const dir = join(runsDir, id);
  await mkdir(join(dir, 'artifacts', 'review'), { recursive: true });
  await mkdir(join(dir, 'logs', 'T1'), { recursive: true });
  await mkdir(join(dir, 'targets'), { recursive: true });
  await mkdir(join(dir, 'control', 'rejected'), { recursive: true });
  await mkdir(join(dir, 'evaluations', 'E-001', 'reviews'), { recursive: true });
  await mkdir(join(dir, 'quarantine', 'T1'), { recursive: true });
  await mkdir(join(dir, 'acceptances'), { recursive: true });
  await writeFile(join(dir, 'artifacts', 'proposal.md'), '# proposal\n', 'utf8');
  await writeFile(join(dir, 'artifacts', 'review', 'round-1.md'), '# review\n', 'utf8');
  await writeFile(join(dir, 'artifacts', 'review', longReviewName), '# long task review\n', 'utf8');
  await writeFile(join(dir, 'artifacts', 'unknown.txt'), 'hidden', 'utf8');
  await writeFile(join(dir, 'artifacts', '.env'), 'SECRET=hidden', 'utf8');
  await writeFile(join(dir, 'logs', 'T1', 'result.json'), '{"ok":true}', 'utf8');
  await writeFile(join(dir, 'logs', 'T1', 'worker.log'), 'log', 'utf8');
  await writeFile(join(dir, 'targets', 'goal.json'), '{"goal":"ship"}', 'utf8');
  await writeFile(join(dir, 'evaluations', 'E-001', 'plan.json'), '{"plan":true}', 'utf8');
  await writeFile(join(dir, 'evaluations', 'E-001', 'reviews', 'requirement.json'), '{"seat":"requirement"}', 'utf8');
  await writeFile(join(dir, 'evaluations', 'E-001', 'reviews', 'feasibility.json'), '{"seat":"feasibility"}', 'utf8');
  await writeFile(join(dir, 'evaluations', 'E-001', 'reviews', 'delivery.json'), '{"seat":"delivery"}', 'utf8');
  await writeFile(join(dir, 'evaluations', 'E-001', 'reviews', 'author-draft.json'), '{"private":true}', 'utf8');
  await writeFile(join(dir, 'evaluations', 'E-001', 'reviews', 'r1.json'), '{}', 'utf8');
  await writeFile(join(dir, 'quarantine', 'T1', 'attempt.log'), 'QUARANTINE-PRIVATE-CONTENT', 'utf8');
  await writeFile(join(dir, 'unknown.json'), '{"leak":true}', 'utf8');
  await writeJson(join(dir, 'manifest.json'), {
    idea: '受控桌面\n第二行', project_path: 'C:\\work\\demo-project', created_at: '2026-12-22T01:00:00Z',
    sealed_at: '2026-12-22T02:00:00Z', secret: 'do-not-return',
    roles: [{ role: 'coder', model: 'm1', executor: 'cli', prompt: 'private' }, { role: 'intruder', model: 'x' }, { role: 'pm' }],
    versions: { spec: '1.2', bad: 7 }, evaluation: { cycle_id: 'E-001', policy_version: 'p1', template_version: 't1', checklist_version: 'c1', max_revisions: 3, secret: true },
  });
  await writeJson(join(dir, 'state.json'), {
    seq: 7, status: 'needs_human', created_at: '2026-12-22T01:00:00Z', updated_at: '2026-12-22T03:00:00Z', secret: 'do-not-return',
    tasks: [{ status: 'DONE' }, { status: 'NEEDS_HUMAN' }], tickets: [{ status: 'DONE' }],
  });
  return dir;
}

describe('controlled local app service (V2-05)', () => {
  beforeAll(async () => {
    root = await mkdtemp(join(tmpdir(), 'se-app-service-'));
    runsDir = join(root, 'runs');
    assetsDir = join(root, 'dist');
    outsideDir = join(root, 'outside');
    await mkdir(runsDir, { recursive: true });
    await mkdir(join(assetsDir, 'assets'), { recursive: true });
    await mkdir(outsideDir, { recursive: true });
    await writeFile(join(assetsDir, 'index.html'), '<!doctype html><html><body><div id="root">真实应用壳</div><script type="module" src="/assets/app.js"></script></body></html>', 'utf8');
    await writeFile(join(assetsDir, 'assets', 'app.js'), 'globalThis.__app = true;', 'utf8');
    await writeFile(join(outsideDir, 'leak.md'), 'outside secret', 'utf8');
    await createRun('run-sealed');
    await createRun('run-open');
    await writeJson(join(runsDir, 'run-open', 'manifest.json'), { idea: '未封存运行', created_at: '2026-12-21T01:00:00Z' });
    await writeJson(join(runsDir, 'run-open', 'state.json'), { seq: 2, status: 'running', tasks: [], tickets: [] });
    await mkdir(join(runsDir, 'not-a-run'), { recursive: true });
    await writeFile(join(runsDir, 'loose.json'), '{}', 'utf8');
    await writeJson(join(runsDir, 'run-broken', 'state.json'), { status: 'mystery', tasks: 'oops' });
    await writeFile(join(runsDir, 'run-broken', 'state.json'), '{broken', 'utf8');
    await writeJson(join(runsDir, 'run-minimal', 'state.json'), { status: 'completed' });
    await writeJson(join(runsDir, 'run-rootpath', 'state.json'), { status: 'completed', project_path: '/' });
    await writeJson(join(runsDir, 'run-whitespace', 'state.json'), { status: 'completed', project_path: '/   ' });
    const outsideRun = join(outsideDir, 'linked-run');
    await mkdir(outsideRun, { recursive: true });
    await writeJson(join(outsideRun, 'state.json'), { status: 'completed' });
    await symlink(outsideRun, join(runsDir, 'run-linked'), process.platform === 'win32' ? 'junction' : 'dir');
    await mkdir(join(runsDir, 'run-linkfile', 'artifacts'), { recursive: true });
    await writeJson(join(runsDir, 'run-linkfile', 'state.json'), { status: 'running' });
    await symlink(outsideDir, join(runsDir, 'run-linkfile', 'artifacts', 'review'), process.platform === 'win32' ? 'junction' : 'dir');
    service = createAppService({ ...sandboxArgs, runsDir, assetsDir, secureCookies: true, now: () => clock });
    address = await service.start();
    const boot = await raw(new URL(address.bootstrapUrl).pathname + new URL(address.bootstrapUrl).search);
    expect(boot.status).toBe(303);
    const cookieHeader = String(boot.headers['set-cookie'] ?? '');
    expect(cookieHeader).toContain(`${APP_SESSION_COOKIE}=`);
    expect(cookieHeader).toContain('Secure');
    expect(cookieHeader).toContain('HttpOnly');
    expect(cookieHeader).toContain('SameSite=Strict');
    cookie = cookieHeader.split(';')[0] ?? '';
  });

  afterAll(async () => {
    await service?.close();
    if (root !== '') await rm(root, { recursive: true, force: true });
  });

  it('binds only 127.0.0.1 on a random high port and releases it on close', async () => {
    expect(address.origin).toBe(`http://127.0.0.1:${address.port}`);
    expect(address.port).toBeGreaterThan(0);
    expect(address.port).not.toBe(5173);
    expect(service.appInfo).toEqual({ ...sandboxArgs.appInfo, apiVersion: APP_API_VERSION });
    expect(Object.isFrozen(service.appInfo)).toBe(true);
    const other = createAppService({ ...sandboxArgs, runsDir, assetsDir, secureCookies: false });
    const second = await other.start();
    expect(second.port).not.toBe(address.port);
    const boot = await raw(new URL(second.bootstrapUrl).pathname + new URL(second.bootstrapUrl).search, { port: second.port });
    expect(String(boot.headers['set-cookie'])).not.toContain('Secure');
    await other.close();
    await expect(raw('/api/app/info', { port: second.port })).rejects.toThrow();
    await expect(other.start()).rejects.toThrow();
    await other.close();
    expect(APP_BOOTSTRAP_TICKET_TTL_MS).toBeLessThanOrEqual(60_000);
    expect(APP_SESSION_TTL_MS).toBeGreaterThan(APP_BOOTSTRAP_TICKET_TTL_MS);
    expect(APP_WRITE_BODY_LIMIT_BYTES).toBe(1024 * 1024);
  });

  it('rejects missing/expired/mutated/reused bootstrap tickets and keeps tokens server-side', async () => {
    const other = createAppService({ ...sandboxArgs, runsDir, assetsDir, secureCookies: true, now: () => clock });
    const addr = await other.start();
    try {
      const url = new URL(addr.bootstrapUrl);
      const ticket = url.searchParams.get('ticket') ?? '';
      expect(ticket.length).toBeGreaterThanOrEqual(40);
      expect((await raw('/bootstrap', { port: addr.port })).status).toBe(401);
      expect((await raw(`/bootstrap?ticket=${ticket.slice(0, -1)}x`, { port: addr.port })).status).toBe(401);
      expect((await raw(`/bootstrap?ticket=${ticket}`, { method: 'POST', port: addr.port })).status).toBe(403);
      const good = await raw(url.pathname + url.search, { port: addr.port });
      expect(good.status).toBe(303);
      expect(good.headers.location).toBe('/');
      expect(good.body).not.toContain(ticket);
      const setCookie = String(good.headers['set-cookie']);
      expect(setCookie).toMatch(/HttpOnly/);
      expect(setCookie).toMatch(/SameSite=Strict/);
      expect(setCookie).toMatch(/Secure/);
      expect(setCookie).not.toContain(ticket);
      const token = setCookie.split(';')[0]?.split('=')[1] ?? '';
      expect(token.length).toBeGreaterThanOrEqual(40);
      expect((await raw(url.pathname + url.search, { port: addr.port })).status).toBe(401);
      const replay = await raw(url.pathname + url.search, { port: addr.port });
      expect(replay.status).toBe(401);
      expect(replay.json).toMatchObject({ ok: false, error: { code: 'UNAUTHENTICATED' } });
      expect((await raw('/api/app/info', { port: addr.port, headers: { Cookie: `${APP_SESSION_COOKIE}=${token}x` } })).status).toBe(401);
    } finally { await other.close(); }
    const expiring = createAppService({ ...sandboxArgs, runsDir, assetsDir, secureCookies: false, now: () => clock });
    const addr2 = await expiring.start();
    try {
      const url = new URL(addr2.bootstrapUrl);
      clock += APP_BOOTSTRAP_TICKET_TTL_MS + 1;
      const expired = await raw(url.pathname + url.search, { port: addr2.port });
      expect(expired.status).toBe(401);
      expect(expired.json).toMatchObject({ ok: false, error: { code: 'SESSION_EXPIRED' } });
    } finally { await expiring.close(); }
  });

  it('expires sessions independently of the one-time ticket', async () => {
    let local = 1_000_000;
    const other = createAppService({ ...sandboxArgs, runsDir, assetsDir, secureCookies: true, sessionTtlMs: 5_000, now: () => local });
    const addr = await other.start();
    try {
      const url = new URL(addr.bootstrapUrl);
      const boot = await raw(url.pathname + url.search, { port: addr.port });
      const sessionCookie = String(boot.headers['set-cookie']).split(';')[0] ?? '';
      expect((await raw('/api/app/info', { port: addr.port, headers: { Cookie: sessionCookie } })).status).toBe(200);
      local += 6_000;
      const expired = await raw('/api/app/info', { port: addr.port, headers: { Cookie: sessionCookie } });
      expect(expired.status).toBe(401);
      expect(expired.json).toEqual({ ok: false, error: { code: 'SESSION_EXPIRED', message: 'session has expired' } });
    } finally { await other.close(); }
  });

  it('requires a session on every read/write API, rejects wrong Host, and emits no CORS headers', async () => {
    for (const path of ['/api/app/info', '/api/runs', '/api/runs/run-sealed', '/api/runs/run-sealed/data/state.json', '/api/runs/run-sealed/data/artifacts']) {
      const res = await raw(path);
      expect(res.status).toBe(401);
      expect(res.json).toMatchObject({ ok: false, error: { code: 'UNAUTHENTICATED' } });
      expect(res.headers['access-control-allow-origin']).toBeUndefined();
    }
    const unauthWrite = await raw('/api/runs/run-open/stop', { method: 'POST', headers: { Origin: 'https://evil.test', 'Content-Type': 'text/plain' }, body: 'x' });
    expect(unauthWrite.status).toBe(401);
    expect((await raw('/api/app/info', { headers: { Host: `localhost:${address.port}` } })).status).toBe(403);
    expect((await raw('/api/app/info', { headers: { Host: `evil.test:${address.port}` } })).status).toBe(403);
    expect((await raw('/api/app/info', { headers: { Host: `127.0.0.1:${address.port + 1}` } })).status).toBe(403);
    const good = await raw('/api/app/info', { headers: apiHeaders() });
    expect(good.status).toBe(200);
    expect(good.headers['access-control-allow-origin']).toBeUndefined();
    expect(good.headers['access-control-allow-credentials']).toBeUndefined();
    expect(good.json).toEqual({ ok: true, data: service.appInfo });
    expect(await service.appInfo).toEqual({ name: 'SE', version: '0.1.0', platform: 'win32', apiVersion: 1 });
  });

  it('guards writes with exact Origin, JSON media type, bounded bodies and rejects preflight', async () => {
    const base = { Cookie: cookie, Origin: 'https://evil.test', 'Content-Type': 'application/json' };
    const wrongOrigin = await raw('/api/runs/run-open/stop', { method: 'POST', headers: base, body: '{}' });
    expect(wrongOrigin.status).toBe(403);
    expect(wrongOrigin.json).toMatchObject({ ok: false, error: { code: 'FORBIDDEN' } });
    for (const origin of ['null', `https://127.0.0.1:${address.port}`, `http://localhost:${address.port}`, `${address.origin}/`, undefined]) {
      const headers: Record<string, string> = { Cookie: cookie, 'Content-Type': 'application/json' };
      if (origin !== undefined) headers.Origin = origin;
      const res = await raw('/api/runs/run-open/stop', { method: 'POST', headers, body: '{}' });
      expect(res.status).toBe(403);
    }
    const preflight = await raw('/api/runs/run-open/stop', { method: 'OPTIONS', headers: { Cookie: cookie, Origin: 'https://evil.test', 'Access-Control-Request-Method': 'POST' } });
    expect(preflight.status).toBe(403);
    expect(preflight.headers['access-control-allow-origin']).toBeUndefined();
    const preflightSame = await raw('/api/runs/run-open/stop', { method: 'OPTIONS', headers: apiHeaders({ Origin: address.origin }) });
    expect(preflightSame.status).toBe(403);
    const wrongType = await raw('/api/runs/run-open/stop', { method: 'POST', headers: apiHeaders({ Origin: address.origin, 'Content-Type': 'text/plain' }), body: '{}' });
    expect(wrongType.status).toBe(415);
    expect(wrongType.json).toMatchObject({ ok: false, error: { code: 'UNSUPPORTED_MEDIA_TYPE' } });
    const noType = await raw('/api/runs/run-open/stop', { method: 'POST', headers: apiHeaders({ Origin: address.origin }), body: '{}' });
    expect(noType.status).toBe(415);
    const badJson = await raw('/api/runs/run-open/stop', { method: 'POST', headers: apiHeaders({ Origin: address.origin, 'Content-Type': 'application/json; charset=utf-8' }), body: '{bad' });
    expect(badJson.status).toBe(400);
    expect(badJson.json).toMatchObject({ ok: false, error: { code: 'BAD_REQUEST' } });
    const tooBig = await raw('/api/runs/run-open/stop', { method: 'POST', headers: apiHeaders({ Origin: address.origin, 'Content-Type': 'application/json' }), body: Buffer.alloc(APP_WRITE_BODY_LIMIT_BYTES + 1, 0x20) });
    expect(tooBig.status).toBe(413);
    expect(tooBig.json).toMatchObject({ ok: false, error: { code: 'PAYLOAD_TOO_LARGE' } });
    const sealed = await raw('/api/runs/run-sealed/stop', { method: 'POST', headers: apiHeaders({ Origin: address.origin, 'Content-Type': 'application/json' }), body: '{"stop":true}' });
    expect(sealed.status).toBe(409);
    expect(sealed.json).toMatchObject({ ok: false, error: { code: 'RUN_SEALED' } });
    const open = await raw('/api/runs/run-open/stop', { method: 'POST', headers: apiHeaders({ Origin: address.origin, 'Content-Type': 'application/json' }), body: '{}' });
    expect(open.status).toBe(404);
    expect(open.json).toMatchObject({ ok: false, error: { code: 'NOT_FOUND' } });
    const del = await raw('/api/app/info', { method: 'DELETE', headers: apiHeaders({ Origin: address.origin, 'Content-Type': 'application/json' }), body: '{}' });
    expect(del.status).toBe(404);
  });

  it('lists only valid run directories with whitelisted summary fields', async () => {
    const res = await raw('/api/runs', { headers: apiHeaders() });
    expect(res.status).toBe(200);
    expect(isRunsList((res.json as { data: unknown }).data)).toBe(true);
    const runs = ((res.json as { data: { runs: Record<string, unknown>[] } }).data.runs);
    expect(runs.map((run) => run.runId)).toEqual(['run-whitespace', 'run-sealed', 'run-rootpath', 'run-open', 'run-minimal', 'run-linkfile', 'run-broken']);
    const sealed = runs.find((run) => run.runId === 'run-sealed');
    expect(sealed).toEqual({ projectName: '受控桌面', runId: 'run-sealed', status: 'needs_human', createdAt: '2026-12-22T01:00:00Z', updatedAt: '2026-12-22T03:00:00Z', pending: true });
    expect(runs.find((run) => run.runId === 'run-open')).toMatchObject({ projectName: '未封存运行', status: 'running', pending: false });
    expect(runs.find((run) => run.runId === 'run-broken')).toMatchObject({ status: 'unknown', createdAt: null, updatedAt: null, pending: false });
    expect(runs.find((run) => run.runId === 'run-minimal')).toMatchObject({ projectName: 'run-minimal', status: 'completed', pending: false });
    expect(runs.find((run) => run.runId === 'run-whitespace')).toMatchObject({ projectName: 'run-whitespace', status: 'completed', pending: false });
    expect(JSON.stringify(res.body)).not.toContain('do-not-return');
    expect((await raw('/api/runs/run-linked', { headers: apiHeaders() })).status).toBe(404);
  });

  it('returns whitelisted detail metadata and robustly handles absent snapshots', async () => {
    const res = await raw('/api/runs/run-sealed', { headers: apiHeaders() });
    expect(res.status).toBe(200);
    const detail = (res.json as { data: unknown }).data;
    expect(isRunDetail(detail)).toBe(true);
    expect(detail).toEqual({
      projectName: '受控桌面', runId: 'run-sealed', status: 'needs_human', createdAt: '2026-12-22T01:00:00Z', updatedAt: '2026-12-22T03:00:00Z', pending: true, sealed: true,
      manifest: {
        roles: [{ role: 'coder', model: 'm1', executor: 'cli' }, { role: 'pm', model: null, executor: null }],
        versions: { spec: '1.2' },
        evaluation: { cycleId: 'E-001', policyVersion: 'p1', templateVersion: 't1', checklistVersion: 'c1', maxRevisions: 3 },
      },
      state: { seq: 7, status: 'needs_human', taskCount: 2, ticketCount: 1, pendingCount: 1 },
    });
    expect(res.body).not.toContain('do-not-return');
    expect(res.body).not.toContain('intruder');
    const open = await raw('/api/runs/run-open', { headers: apiHeaders() });
    expect(open.json).toMatchObject({ ok: true, data: { sealed: false, manifest: { roles: [], versions: {}, evaluation: null }, state: { seq: 2, status: 'running', taskCount: 0, ticketCount: 0, pendingCount: 0 } } });
    const minimal = await raw('/api/runs/run-minimal', { headers: apiHeaders() });
    expect(minimal.json).toMatchObject({ ok: true, data: { sealed: false, manifest: null, state: { seq: null, status: 'completed', taskCount: 0, ticketCount: 0, pendingCount: 0 } } });
    const rootPath = await raw('/api/runs/run-rootpath', { headers: apiHeaders() });
    expect(rootPath.status).toBe(200);
    expect(rootPath.json).toMatchObject({ ok: true, data: { runId: 'run-rootpath', projectName: 'run-rootpath' } });
    expect((await raw('/api/runs/missing-run', { headers: apiHeaders() })).status).toBe(404);
    expect((await raw('/api/runs/not-a-run', { headers: apiHeaders() })).status).toBe(404);
    expect((await raw('/api/runs/bad%2Fid', { headers: apiHeaders() })).status).toBe(403);
    expect((await raw('/api/runs/..%2e', { headers: apiHeaders() })).status).toBeGreaterThanOrEqual(400);
    expect((await raw('/api/runs/run-sealed?extra=1', { headers: apiHeaders() })).status).toBe(200);
    expect((await raw('/api/nope', { headers: apiHeaders() })).status).toBe(404);
    expect((await raw('/api', { headers: apiHeaders() })).status).toBe(404);
  });

  it('whitelists directories and files, hides unknown entries and reads UTF-8 through validated contract', async () => {
    const rootListing = await raw('/api/runs/run-sealed/data/artifacts', { headers: apiHeaders() });
    expect(rootListing.status).toBe(200);
    expect(rootListing.json).toEqual({ ok: true, data: { path: 'artifacts', kind: 'directory', entries: [{ name: 'proposal.md', type: 'file' }, { name: 'review', type: 'dir' }] } });
    expect(isRunDataResult((rootListing.json as { data: unknown }).data)).toBe(true);
    const review = await raw('/api/runs/run-sealed/data/artifacts/review', { headers: apiHeaders() });
    expect(review.json).toMatchObject({ ok: true, data: { path: 'artifacts/review', kind: 'directory' } });
    expect((review.json as { data: { entries: Array<{ name: string; type: string }> } }).data.entries).toEqual(expect.arrayContaining([
      { name: 'round-1.md', type: 'file' }, { name: longReviewName, type: 'file' },
    ]));
    expect((await raw(`/api/runs/run-sealed/data/artifacts/review/${longReviewName}`, { headers: apiHeaders() })).status).toBe(200);
    const file = await raw('/api/runs/run-sealed/data/artifacts/proposal.md', { headers: apiHeaders() });
    expect(file.json).toEqual({ ok: true, data: { path: 'artifacts/proposal.md', kind: 'file', contentType: 'text/markdown; charset=utf-8', encoding: 'utf8', content: '# proposal\n' } });
    const json = await raw('/api/runs/run-sealed/data/logs/T1/result.json', { headers: apiHeaders() });
    expect(json.json).toMatchObject({ ok: true, data: { kind: 'file', contentType: 'application/json; charset=utf-8' } });
    expect((await raw('/api/runs/run-sealed/data/evaluations/E-001', { headers: apiHeaders() })).json).toMatchObject({ ok: true, data: { kind: 'directory', entries: [{ name: 'plan.json', type: 'file' }, { name: 'reviews', type: 'dir' }] } });
    expect((await raw('/api/runs/run-sealed/data/evaluations/E-001/reviews', { headers: apiHeaders() })).json).toEqual({
      ok: true, data: { path: 'evaluations/E-001/reviews', kind: 'directory', entries: [
        { name: 'delivery.json', type: 'file' }, { name: 'feasibility.json', type: 'file' }, { name: 'requirement.json', type: 'file' },
      ] },
    });
    for (const path of ['evaluations/E-001/reviews/author-draft.json', 'evaluations/E-001/reviews/r1.json']) {
      expect((await raw(`/api/runs/run-sealed/data/${path}`, { headers: apiHeaders() })).status).toBe(403);
    }
    expect((await raw('/api/runs/run-sealed/data/quarantine/T1', { headers: apiHeaders() })).json).toEqual({
      ok: true, data: { path: 'quarantine/T1', kind: 'directory', entries: [{ name: 'attempt.log', type: 'file' }] },
    });
    const quarantineFile = await raw('/api/runs/run-sealed/data/quarantine/T1/attempt.log', { headers: apiHeaders() });
    expect(quarantineFile.status).toBe(403);
    expect(quarantineFile.body).not.toContain('QUARANTINE-PRIVATE-CONTENT');
    for (const path of ['artifacts/unknown.txt', 'artifacts/.env', 'unknown.json', 'logs/T1/unknown.bin', 'evaluations/E-001/nope.md', 'control/rejected/not-a-uuid.json', '..', '../manifest.json', '%2e%2e/manifest.json', 'artifacts%2f..%2fmanifest.json', 'artifacts%5cproposal.md', '.git/config', 'targets/../../manifest.json']) {
      const res = await raw(`/api/runs/run-sealed/data/${path}`, { headers: apiHeaders() });
      expect([400, 403, 404], path).toContain(res.status);
      expect(res.json, path).toMatchObject({ ok: false });
      expect(res.body, path).not.toContain('do-not-return');
    }
    expect((await raw('/api/runs/run-sealed/data/artifacts/review/nope.md', { headers: apiHeaders() })).status).toBe(404);
    expect((await raw('/api/runs/missing-run/data/state.json', { headers: apiHeaders() })).status).toBe(404);
    expect((await raw('/api/app/info/extra', { headers: apiHeaders() })).status).toBe(404);
  });

  it('blocks symlink escapes for data, listings and run summaries', async () => {
    const res = await raw('/api/runs/run-linkfile/data/artifacts/review/leak.md', { headers: apiHeaders() });
    expect(res.status).toBe(403);
    expect(res.body).not.toContain('outside secret');
    expect((await raw('/api/runs/run-linkfile/data/artifacts/review', { headers: apiHeaders() })).status).toBe(403);
    const listing = await raw('/api/runs/run-linkfile/data/artifacts', { headers: apiHeaders() });
    expect(listing.status).toBe(200);
    expect(listing.json).toEqual({ ok: true, data: { path: 'artifacts', kind: 'directory', entries: [] } });
    expect((await raw('/api/runs/run-linked/data/state.json', { headers: apiHeaders() })).status).toBe(403);
    const linkedListing = await raw('/api/runs', { headers: apiHeaders() });
    expect(linkedListing.body).not.toContain('run-linked');
  });

  it('serves the built application shell with CSP and rejects static traversal', async () => {
    const index = await raw('/');
    expect(index.status).toBe(200);
    expect(index.body).toContain('真实应用壳');
    expect(index.headers['content-type']).toBe('text/html; charset=utf-8');
    const csp = String(index.headers['content-security-policy']);
    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("script-src 'self'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).not.toContain('unsafe-eval');
    expect(index.headers['x-content-type-options']).toBe('nosniff');
    expect(index.headers['x-frame-options']).toBe('DENY');
    expect(index.headers['access-control-allow-origin']).toBeUndefined();
    const script = await raw('/assets/app.js');
    expect(script.status).toBe(200);
    expect(script.headers['content-type']).toBe('text/javascript; charset=utf-8');
    const head = await raw('/', { method: 'HEAD' });
    expect(head.status).toBe(200);
    expect(head.body).toBe('');
    for (const path of ['/../outside/leak.md', '/%2e%2e/outside/leak.md', '/assets/../../outside/leak.md', '/assets%2f..%2f..%2foutside%2fleak.md', '/..%5coutside%5cleak.md', '/%00', '/missing.js']) {
      const res = await raw(path);
      expect([400, 403, 404], path).toContain(res.status);
      expect(res.body, path).not.toContain('outside secret');
    }
    expect((await raw('/', { method: 'POST', body: '{}' })).status).toBe(403);
  });

  it('validates the frozen shared contract at runtime without throwing on bad input', () => {
    expect(isAppInfo(service.appInfo)).toBe(true);
    expect(isAppInfo({ ...service.appInfo, apiVersion: 2 })).toBe(false);
    expect(isRunDetail({ projectName: 'x', runId: 'x', status: 'running', createdAt: null, updatedAt: null, pending: false })).toBe(false);
    expect(parsePreflightRequest({ projectPath: 'C:\\work\\demo' })).toEqual({ ok: true, value: { projectPath: 'C:\\work\\demo' } });
    expect(parsePreflightRequest({ projectPath: '  ' }).ok).toBe(false);
    expect(parsePreflightRequest({ projectPath: 'x', extra: 1 }).ok).toBe(false);
    expect(parseStartRunRequest({ projectPath: 'p', idea: 'i' })).toEqual({ ok: true, value: { projectPath: 'p', idea: 'i' } });
    expect(parseStartRunRequest({ projectPath: 'p' }).ok).toBe(false);
    expect(parseStopRunRequest({ runId: 'r1', force: true })).toEqual({ ok: true, value: { runId: 'r1', force: true } });
    expect(parseStopRunRequest({ runId: 'r1', force: 'yes' }).ok).toBe(false);
    expect(parseHumanCommand({ type: 'pause' })).toEqual({ ok: true, value: { type: 'pause', kill_running: false } });
    expect(parseHumanCommand({ type: 'resume' })).toEqual({ ok: true, value: { type: 'resume' } });
    expect(parseHumanCommand({ type: 'rerun-ticket', task_id: 'T1' })).toEqual({ ok: true, value: { type: 'rerun-ticket', task_id: 'T1' } });
    expect(parseHumanCommand({ type: 'adjudicate', task_id: 'T1', decision: 'retry', reason: 'again' }).ok).toBe(true);
    const evaluation = { type: 'evaluation-decision', evaluation_id: 'E1', decision: 'request_revision', reason: 'fix', required_changes: ['a'] };
    expect(parseHumanCommand(evaluation)).toEqual({ ok: true, value: evaluation });
    expect(parseHumanCommand({ type: 'unknown' })).toEqual({ ok: false, code: 'INVALID_TYPE' });
    expect(parseHumanCommand({ type: 'rerun-ticket', task_id: '' }).ok).toBe(false);
    expect(parseHumanCommand({ type: 'pause', kill_running: 'yes' }).ok).toBe(false);
  });
});
