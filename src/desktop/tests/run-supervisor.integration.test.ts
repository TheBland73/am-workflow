import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { createNodeSeRuntimeAdapter, spawnTreeProcess } from '../../ui/server/run-supervisor.ts';

const roots: string[] = [];
const temp = (): string => { const path = mkdtempSync(join(tmpdir(), 'se-tree-')); roots.push(path); return path; };
const sleep = (ms: number): Promise<void> => new Promise((done) => setTimeout(done, ms));
afterEach(() => { for (const path of roots.splice(0)) rmSync(path, { recursive: true, force: true }); });

describe('real Node adapter probes', () => {
  it('finishes a short-lived process and observes its actual exit', async () => {
    const root = temp();
    const handle = await spawnTreeProcess(process.execPath, ['-e', 'setTimeout(() => process.exit(7), 40)'], { cwd: root });
    try {
      const exit = await handle.exit;
      expect(exit.code).toBe(7);
      const alive = await handle.treeAlive();
      const afterExit = await handle.terminateTree();
      expect(alive).toBe(false);
      expect(afterExit).toMatchObject({ confirmed: true });
      expect(afterExit.detail).toContain('active=0');
    } finally { handle.close(); }
  }, 25_000);

  it('terminates a real parent and its child as one verified tree', async () => {
    const root = temp();
    const childPidFile = join(root, 'child.pid');
    const script = [
      "const fs = require('node:fs');",
      "const { spawn } = require('node:child_process');",
      `const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });`,
      `fs.writeFileSync(${JSON.stringify(childPidFile)}, String(child.pid));`,
      'setInterval(() => {}, 1000);',
    ].join(' ');
    const handle = await spawnTreeProcess(process.execPath, ['-e', script], { cwd: root });
    let childPid = 0;
    try {
      for (let attempt = 0; attempt < 100 && !existsSync(childPidFile); attempt += 1) await sleep(20);
      expect(existsSync(childPidFile)).toBe(true);
      childPid = Number(readFileSync(childPidFile, 'utf8'));
      expect(childPid).toBeGreaterThan(0);
      expect(await handle.treeAlive()).toBe(true);
      const result = await handle.terminateTree();
      expect(result.confirmed).toBe(true);
      expect(result.detail).toContain('active=0');
      expect(await handle.treeAlive()).toBe(false);
      let childGone = false;
      for (let attempt = 0; attempt < 30; attempt += 1) {
        try { process.kill(childPid, 0); } catch { childGone = true; break; }
        await sleep(30);
      }
      expect(childGone).toBe(true);
    } finally {
      handle.close();
      if (childPid > 0) { try { process.kill(childPid); } catch { /* already dead */ } }
    }
  }, 25_000);

  it('probes the installed Python CLI and advertises only observed capabilities', async () => {
    const adapter = await createNodeSeRuntimeAdapter({ cwd: resolve(import.meta.dirname, '../../..') });
    expect(adapter.capabilities).toEqual({
      startNewRun: true,
      resumeExistingRun: false,
      submitControlledCommand: false,
      terminateProcessTree: true,
    });
    expect(adapter.evidence.adapter).toBe('python-se-cli');
    expect(adapter.evidence.detail).toContain('resume/continue-run absent');
    await adapter.close();
  }, 25_000);
});
