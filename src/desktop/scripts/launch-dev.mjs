import { resolve } from 'node:path';
import {
  cleanInheritedEnvironment,
  packageRoot,
  requiresNoSandbox,
  runChild,
} from './process-utils.mjs';

const cli = resolve(packageRoot, 'node_modules/electron-vite/bin/electron-vite.js');
const env = cleanInheritedEnvironment();
delete env.NO_SANDBOX;
if (requiresNoSandbox()) {
  env.NO_SANDBOX = '1';
}
const result = await runChild(
  process.execPath,
  [cli, 'dev', ...process.argv.slice(2)],
  { env, stdio: 'inherit' },
);
if (result.signal !== null) {
  process.kill(process.pid, result.signal);
} else {
  process.exitCode = result.code ?? 1;
}
