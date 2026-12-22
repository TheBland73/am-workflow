import {
  cleanInheritedEnvironment,
  electronExecutable,
  packageRoot,
  requiresNoSandbox,
  runChild,
} from './process-utils.mjs';

const args = [
  ...(requiresNoSandbox() ? ['--no-sandbox'] : []),
  packageRoot,
  ...process.argv.slice(2),
];
const result = await runChild(
  electronExecutable(),
  args,
  { env: cleanInheritedEnvironment() },
);
if (result.signal !== null) {
  process.kill(process.pid, result.signal);
} else {
  process.exitCode = result.code ?? 1;
}
