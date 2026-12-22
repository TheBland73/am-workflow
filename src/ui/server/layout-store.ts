/**
 * Controlled, durable layout writer for the local application service.
 * The client owns presentation only; the server re-reads the graph, validates
 * the complete payload and re-checks the seal immediately before replacement.
 */
import { randomBytes } from 'node:crypto';
import * as fsp from 'node:fs/promises';
import { basename, dirname, join, resolve } from 'node:path';
import { isPlainObject } from '../../shared/app-contract.ts';
import { errorCode, readSealState, stripBom } from './run-access.ts';

export interface LayoutPosition {
  readonly x: number;
  readonly y: number;
}

export interface LayoutDocument {
  readonly viewport: { readonly x: number; readonly y: number; readonly zoom: number };
  readonly nodes: Readonly<Record<string, LayoutPosition>>;
}

export type LayoutWriteFailure = 'INVALID' | 'SEALED' | 'UNAVAILABLE' | 'WRITE_FAILED';

export class LayoutWriteError extends Error {
  readonly code: LayoutWriteFailure;

  constructor(code: LayoutWriteFailure, message: string) {
    super(message);
    this.name = 'LayoutWriteError';
    this.code = code;
  }
}

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/** Strict §6 payload validation: only viewport + nodes; unknown graph nodes are discarded. */
export function validateLayoutPayload(body: unknown, nodeIds: ReadonlySet<string>): LayoutDocument | null {
  if (!isPlainObject(body)) return null;
  const keys = Object.keys(body);
  if (keys.length !== 2 || !('viewport' in body) || !('nodes' in body)) return null;
  const viewport = body.viewport;
  if (!isPlainObject(viewport) || Object.keys(viewport).some((key) => key !== 'x' && key !== 'y' && key !== 'zoom')) return null;
  const { x, y, zoom } = viewport;
  if (!finite(x) || !finite(y) || !finite(zoom) || zoom < 0.1 || zoom > 4 || !isPlainObject(body.nodes)) return null;
  const nodes: Record<string, LayoutPosition> = {};
  for (const [id, position] of Object.entries(body.nodes)) {
    if (!nodeIds.has(id)) continue;
    if (!isPlainObject(position) || Object.keys(position).some((key) => key !== 'x' && key !== 'y')
      || !finite(position.x) || !finite(position.y)) return null;
    nodes[id] = { x: position.x, y: position.y };
  }
  return { viewport: { x, y, zoom }, nodes };
}

/** Read the graph's authoritative node ids. A missing or malformed graph is not writable. */
export function graphNodeIds(raw: unknown): Set<string> | null {
  if (!isPlainObject(raw) || !isPlainObject(raw.workflow) || !Array.isArray(raw.workflow.nodes)) return null;
  const ids = new Set<string>();
  for (const node of raw.workflow.nodes) {
    if (!isPlainObject(node) || typeof node.id !== 'string' || node.id.length === 0) return null;
    ids.add(node.id);
  }
  return ids;
}

const writeLocks = new Map<string, Promise<void>>();

function withWriteLock<T>(key: string, task: () => Promise<T>): Promise<T> {
  const previous = writeLocks.get(key) ?? Promise.resolve();
  const run = previous.then(task, task);
  const settled = run.then(() => undefined, () => undefined);
  writeLocks.set(key, settled);
  return run.finally(() => {
    if (writeLocks.get(key) === settled) writeLocks.delete(key);
  });
}

async function writeAtomic(target: string, text: string, beforeRename: () => Promise<void>): Promise<void> {
  const temp = join(dirname(target), `.${basename(target)}.${process.pid}.${randomBytes(8).toString('hex')}.tmp`);
  for (let attempt = 0; ; attempt += 1) {
    try {
      const handle = await fsp.open(temp, 'w');
      try {
        await handle.writeFile(text, 'utf8');
        await handle.sync();
      } finally {
        await handle.close();
      }
      await beforeRename();
      await fsp.rename(temp, target);
      return;
    } catch (error) {
      await fsp.unlink(temp).catch(() => undefined);
      const transient = ['EPERM', 'EACCES', 'EBUSY'].includes(errorCode(error) ?? '');
      if (!transient || attempt >= 5) throw error;
      await new Promise<void>((done) => setTimeout(done, 10 * 2 ** attempt));
    }
  }
}

async function assertOpen(runDir: string): Promise<void> {
  const seal = await readSealState(runDir).catch(() => ({ kind: 'invalid' as const }));
  if (seal.kind === 'sealed') throw new LayoutWriteError('SEALED', 'run is sealed and read-only');
  if (seal.kind !== 'open') {
    throw new LayoutWriteError('UNAVAILABLE', 'run manifest is missing or invalid; layout writes require an open run');
  }
}

/**
 * Serialize writes per layout.json, validate against graph.json under the lock,
 * then replace atomically. A seal appearing before rename wins over the write.
 */
export async function writeRunLayout(runsDir: string, runId: string, body: unknown): Promise<void> {
  const runDir = resolve(runsDir, runId);
  const target = join(runDir, 'layout.json');
  return withWriteLock(target, async () => {
    await assertOpen(runDir);
    let raw: unknown;
    try {
      raw = JSON.parse(stripBom(await fsp.readFile(join(runDir, 'graph.json'), 'utf8'))) as unknown;
    } catch {
      throw new LayoutWriteError('UNAVAILABLE', 'graph.json is unavailable');
    }
    const ids = graphNodeIds(raw);
    if (ids === null) throw new LayoutWriteError('UNAVAILABLE', 'graph.json has no valid workflow nodes');
    const layout = validateLayoutPayload(body, ids);
    if (layout === null) throw new LayoutWriteError('INVALID', 'layout payload does not match the viewport + nodes contract');
    const text = `${JSON.stringify(layout, null, 2)}\n`;
    try {
      await writeAtomic(target, text, () => assertOpen(runDir));
    } catch (error) {
      if (error instanceof LayoutWriteError) throw error;
      throw new LayoutWriteError('WRITE_FAILED', 'could not write layout.json');
    }
  });
}
