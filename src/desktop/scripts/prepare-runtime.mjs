// Assemble the self-contained Python runtime bundled as extraResources/runtime.
// Source of truth: this machine's CPython 3.13 base install + the repository
// virtualenv's runtime dependencies + src/se + roles. Development-only tools
// (mypy, ruff, pytest) are left out. Reproducible: deletes and rebuilds build/runtime.
import { cpSync, existsSync, mkdirSync, readdirSync, rmSync, statSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const desktopDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = resolve(desktopDir, '..', '..');
const buildDir = join(desktopDir, 'build');
const runtimeDir = join(buildDir, 'runtime');
const venvPython = join(repoRoot, '.venv', 'Scripts', 'python.exe');
if (!existsSync(venvPython)) throw new Error(`missing virtualenv Python: ${venvPython}`);

const probe = spawnSync(venvPython, ['-c', 'import sys; print(sys.base_prefix)'], { encoding: 'utf8' });
if (probe.status !== 0) throw new Error(`Python base-prefix probe failed: ${probe.stderr}`);
const base = probe.stdout.trim();
if (!existsSync(join(base, 'python.exe'))) throw new Error(`unexpected CPython base: ${base}`);

rmSync(runtimeDir, { recursive: true, force: true });
const pyDir = join(runtimeDir, 'python');
const backendDir = join(runtimeDir, 'backend');
mkdirSync(join(pyDir, 'Lib'), { recursive: true });
mkdirSync(join(runtimeDir, 'roles'), { recursive: true });
mkdirSync(backendDir, { recursive: true });

// 1. CPython core: executable, private DLLs, extension modules and stdlib.
for (const name of ['python.exe', 'pythonw.exe', 'python3.dll', 'python313.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt']) {
  const from = join(base, name);
  if (existsSync(from)) cpSync(from, join(pyDir, name));
}
cpSync(join(base, 'DLLs'), join(pyDir, 'DLLs'), { recursive: true });
const stdlibSkip = new Set(['site-packages', 'test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'venv', 'lib2to3', 'pydoc_data', '__pycache__']);
cpSync(join(base, 'Lib'), join(pyDir, 'Lib'), {
  recursive: true,
  filter: (src) => {
    const rel = src.slice(join(base, 'Lib').length);
    const head = rel.split(/[\\/]/).filter(Boolean)[0];
    if (head && stdlibSkip.has(head)) return false;
    return !src.endsWith('.pyc');
  },
});

// 2. Third-party runtime dependencies copied from the project virtualenv.
const venvSite = join(repoRoot, '.venv', 'Lib', 'site-packages');
const destSite = join(pyDir, 'Lib', 'site-packages');
mkdirSync(destSite, { recursive: true });
const devSkip = /^(mypy($|-)|mypyc($|-)|mypy_extensions|mypy_extensions-|librt($|-)|ruff($|-)|pytest($|-)|_pytest($|-)|pluggy($|-)|iniconfig($|-)|pygments($|-)|pathspec($|-)|se($|-)|types[-_]|-?_?editable)/i;
for (const entry of readdirSync(venvSite)) {
  if (entry === '__pycache__' || entry.endsWith('.pth') || devSkip.test(entry)) continue;
  if (entry.endsWith('.pyc')) continue;
  cpSync(join(venvSite, entry), join(destSite, entry), {
    recursive: true,
    filter: (src) => !src.endsWith('.pyc') && src.split(/[\\/]/).at(-1) !== '__pycache__',
  });
}

// 3. SE backend package, version metadata and role definitions.
const pyc = (src) => !src.endsWith('.pyc') && src.split(/[\\/]/).at(-1) !== '__pycache__';
cpSync(join(repoRoot, 'src', 'se'), join(backendDir, 'se'), { recursive: true, filter: pyc });
// importlib.metadata (used by the environment probe) reads installed distribution
// metadata next to the package; copying only the package left it reporting "missing".
const installedInfo = readdirSync(venvSite).find((name) => /^se-.*\.dist-info$/.test(name));
if (installedInfo === undefined) throw new Error(`missing installed se package metadata in ${venvSite}`);
const bundledInfo = join(backendDir, installedInfo);
mkdirSync(bundledInfo, { recursive: true });
for (const name of ['METADATA', 'WHEEL', 'entry_points.txt']) {
  const from = join(venvSite, installedInfo, name);
  if (existsSync(from)) cpSync(from, join(bundledInfo, name));
}
// se.__init__ reads parents[2]/pyproject.toml from runtime/backend/se/__init__.py.
cpSync(join(repoRoot, 'pyproject.toml'), join(runtimeDir, 'pyproject.toml'));
cpSync(join(repoRoot, 'roles'), join(runtimeDir, 'roles'), { recursive: true, filter: pyc });

function totalBytes(dir) {
  let sum = 0;
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    sum += st.isDirectory() ? totalBytes(full) : st.size;
  }
  return sum;
}
console.log(`[prepare-runtime] Python base: ${base}`);
console.log(`[prepare-runtime] bundled runtime: ${runtimeDir} (${(totalBytes(runtimeDir) / 1048576).toFixed(1)} MB)`);
