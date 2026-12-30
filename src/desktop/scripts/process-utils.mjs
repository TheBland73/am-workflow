import { execFileSync, spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const packageRoot = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '..',
);

export function cleanInheritedEnvironment(extra = {}) {
  const env = { ...process.env, ...extra };
  delete env.ELECTRON_RUN_AS_NODE;
  delete env.NODE_ENV_ELECTRON_VITE;
  delete env.ELECTRON_RENDERER_URL;
  return env;
}

export function electronExecutable() {
  const require = createRequire(import.meta.url);
  return String(require('electron'));
}

export function requiresNoSandbox() {
  if (process.env.SE_DESKTOP_NO_SANDBOX === '1') return true;
  if (process.env.SE_DESKTOP_NO_SANDBOX === '0') return false;
  if (process.platform === 'win32') {
    try {
      const groups = execFileSync('whoami.exe', ['/groups'], {
        encoding: 'utf8',
        windowsHide: true,
      });
      return /S-1-16-(?:12288|16384)/.test(groups);
    } catch {
      return false;
    }
  }
  return typeof process.getuid === 'function' && process.getuid() === 0;
}

export function runChild(executable, args, options = {}) {
  return new Promise((resolveExit, rejectStart) => {
    const child = spawn(executable, args, {
      cwd: packageRoot,
      stdio: 'inherit',
      ...options,
    });
    const forward = (signal) => {
      if (!child.killed) {
        child.kill(signal);
      }
    };
    const onSigint = () => forward('SIGINT');
    const onSigterm = () => forward('SIGTERM');
    process.on('SIGINT', onSigint);
    process.on('SIGTERM', onSigterm);
    const cleanup = () => {
      process.off('SIGINT', onSigint);
      process.off('SIGTERM', onSigterm);
    };
    child.once('error', (error) => {
      cleanup();
      rejectStart(error);
    });
    child.once('exit', (code, signal) => {
      cleanup();
      resolveExit({ code, signal });
    });
  });
}
