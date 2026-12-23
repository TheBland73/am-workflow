// Independent, read-only runtime probes for ticket 108b (theme = light | dark).
//
// "contract" transpiles and executes the real TypeScript modules from the
// checkout (settings-contract, theme, settings-store) in isolated temp dirs.
// "ui" bundles the real AppearancePanel + PreferencesProvider with the
// checkout's esbuild and renders them under jsdom. Nothing in src/ is written.

import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const mode = argv[0];
const options = {};
for (let i = 1; i < argv.length; i += 1) {
  if (argv[i].startsWith('--')) {
    options[argv[i].slice(2)] = argv[i + 1];
    i += 1;
  }
}
const repo = path.resolve(options.repo || path.resolve(HERE, '..', '..'));
const tempDir = path.resolve(options.temp || path.join(repo, '.se', 'ctx', '108b', 'tmp'));
const resultPath = path.resolve(options.result || path.join(repo, '.se', 'ctx', '108b', 'result.json'));
const requireUi = createRequire(path.join(repo, 'src', 'ui', 'package.json'));
const requireDesktop = createRequire(path.join(repo, 'src', 'desktop', 'package.json'));
const requireHere = createRequire(import.meta.url);

const checks = [];
const notes = [];

function record(gate, name, passed, detail) {
  const item = { gate, name: String(name), passed: Boolean(passed), detail: String(detail) };
  checks.push(item);
  console.log(`${item.passed ? 'PASS' : 'FAIL'} [${gate}] ${item.name}: ${item.detail}`);
  return item.passed;
}

function info(message) {
  notes.push(String(message));
  console.log(`INFO ${message}`);
}

function errorText(error) {
  if (error instanceof Error) return `${error.name}: ${error.message}`;
  return String(error);
}

function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((key) => [key, canonical(value[key])]),
    );
  }
  return value;
}

function sameValue(actual, expected) {
  return JSON.stringify(canonical(actual)) === JSON.stringify(canonical(expected));
}

function show(value) {
  return JSON.stringify(value);
}

function loadTypescript() {
  for (const pkg of [requireDesktop, requireUi]) {
    try {
      return pkg('typescript');
    } catch {
      // try the next checkout package
    }
  }
  return null;
}

const ts = loadTypescript();
if (!ts) {
  record('B1-static', 'TypeScript compiler available in checkout', false, 'cannot resolve typescript from src/desktop or src/ui');
  record('B2-migration', 'contract probe prerequisite', false, 'missing dependency: typescript');
  record('B2-persist', 'contract probe prerequisite', false, 'missing dependency: typescript');
  record('B3-invalid', 'contract probe prerequisite', false, 'missing dependency: typescript');
}

function readSource(relative) {
  return fs.readFileSync(path.join(repo, relative), 'utf8');
}

function sourceFile(relative, scriptKind) {
  const text = readSource(relative);
  return {
    relative,
    text,
    sf: ts.createSourceFile(
      path.join(repo, relative),
      text,
      ts.ScriptTarget.Latest,
      true,
      scriptKind ?? ts.ScriptKind.TS,
    ),
  };
}

function lineOf(file, node) {
  const pos = file.sf.getLineAndCharacterOfPosition(node.getStart(file.sf));
  return `${file.relative}:${pos.line + 1}`;
}

function walk(node, callback) {
  if (!node) return;
  if (callback(node) === false) return;
  ts.forEachChild(node, (child) => walk(child, callback));
}

function unwrapExpression(node) {
  let current = node;
  while (
    current &&
    (ts.isParenthesizedExpression(current) ||
      ts.isAsExpression(current) ||
      ts.isSatisfiesExpression(current) ||
      ts.isTypeAssertionExpression(current) ||
      ts.isNonNullExpression(current))
  ) {
    current = current.expression;
  }
  return current;
}

function unwrapType(node) {
  let current = node;
  while (current && ts.isParenthesizedTypeNode(current)) current = current.type;
  return current;
}

function findVariable(file, name) {
  let found = null;
  walk(file.sf, (node) => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.name.text === name) {
      found = node;
      return false;
    }
    return undefined;
  });
  return found;
}

function findTypeAlias(file, name) {
  let found = null;
  walk(file.sf, (node) => {
    if (ts.isTypeAliasDeclaration(node) && node.name.text === name) {
      found = node;
      return false;
    }
    return undefined;
  });
  return found;
}

function createTsLoader() {
  const cache = new Map();
  function resolveFile(base) {
    const candidates = [
      base,
      `${base}.ts`,
      `${base}.tsx`,
      `${base}.mts`,
      `${base}.mjs`,
      `${base}.js`,
      `${base}.json`,
      path.join(base, 'index.ts'),
      path.join(base, 'index.tsx'),
    ];
    for (const candidate of candidates) {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    }
    return null;
  }
  function load(filePath) {
    if (cache.has(filePath)) return cache.get(filePath).exports;
    const ext = path.extname(filePath);
    if (ext === '.json') return JSON.parse(fs.readFileSync(filePath, 'utf8'));
    if (!['.ts', '.tsx', '.mts'].includes(ext)) {
      throw new Error(`probe loader accepts TypeScript only: ${filePath}`);
    }
    const source = fs.readFileSync(filePath, 'utf8');
    const output = ts.transpileModule(source, {
      fileName: filePath,
      reportDiagnostics: true,
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        esModuleInterop: true,
        jsx: ts.JsxEmit.ReactJSX,
      },
    });
    const errors = (output.diagnostics || []).filter(
      (item) => item.category === ts.DiagnosticCategory.Error,
    );
    if (errors.length) {
      throw new Error(
        `transpile diagnostics in ${filePath}: ${errors
          .map((item) => ts.flattenDiagnosticMessageText(item.messageText, ' '))
          .join('; ')}`,
      );
    }
    const moduleRecord = { exports: {} };
    cache.set(filePath, moduleRecord);
    function localRequire(specifier) {
      if (specifier.startsWith('node:')) return requireUi(specifier);
      if (specifier.startsWith('.')) {
        const base = path.resolve(path.dirname(filePath), specifier);
        const resolved = resolveFile(base);
        if (!resolved) {
          throw new Error(
            `probe loader could not resolve ${specifier} from ${path.relative(repo, filePath)}`,
          );
        }
        return load(resolved);
      }
      return requireUi(specifier);
    }
    try {
      const factory = new Function(
        'require',
        'module',
        'exports',
        '__filename',
        '__dirname',
        `${output.outputText}\n//# sourceURL=${fileURLToPath(
          new URL(`file:///${filePath.replaceAll('\\', '/')}`),
        )}`,
      );
      factory(localRequire, moduleRecord, moduleRecord.exports, filePath, path.dirname(filePath));
    } catch (error) {
      cache.delete(filePath);
      throw error;
    }
    return moduleRecord.exports;
  }
  return { load };
}

function parseResult(contract, input) {
  try {
    return { threw: false, value: contract.parseAppSettings(input) };
  } catch (error) {
    return { threw: true, error: errorText(error) };
  }
}

function resultAccepted(result) {
  return !result.threw && result.value && result.value.ok === true;
}

function resultIssues(result) {
  if (result.threw || !result.value || result.value.ok !== false) return null;
  return Array.isArray(result.value.issues) ? result.value.issues : null;
}

function hasIssue(issues, pattern) {
  return Array.isArray(issues) && issues.some((issue) => typeof issue === 'string' && pattern.test(issue));
}

const VALID_SCHEMA2_INPUTS = [
  { schemaVersion: 2, theme: 'light', uiScale: '90', reduceMotion: 'allow' },
  { schemaVersion: 2, theme: 'dark', uiScale: '120', reduceMotion: 'reduce' },
];

function staticChecks(contractFile, themeFile) {
  const versionVar = findVariable(contractFile, 'APP_SETTINGS_SCHEMA_VERSION');
  const versionInit = versionVar ? unwrapExpression(versionVar.initializer) : null;
  const versionOk = Boolean(versionInit && ts.isNumericLiteral(versionInit) && versionInit.text === '2');
  record(
    'B1-static',
    "settings-contract.ts APP_SETTINGS_SCHEMA_VERSION is literal 2",
    versionOk,
    versionInit ? `actual=${versionInit.getText(contractFile.sf)} line=${lineOf(contractFile, versionVar)}` : 'declaration missing',
  );

  const themesVar = findVariable(contractFile, 'APP_THEMES');
  const themesInit = themesVar ? unwrapExpression(themesVar.initializer) : null;
  let actualThemes = null;
  if (themesInit && ts.isArrayLiteralExpression(themesInit)) {
    actualThemes = themesInit.elements.map((element) =>
      ts.isStringLiteral(element) ? element.text : `<non-string:${element.getText(contractFile.sf)}>`,
    );
  }
  const themesOk =
    Array.isArray(actualThemes) &&
    actualThemes.length === 2 &&
    actualThemes[0] === 'light' &&
    actualThemes[1] === 'dark';
  record(
    'B1-static',
    "settings-contract.ts APP_THEMES is exactly ['light', 'dark'] with no 'system'",
    themesOk,
    actualThemes ? `actual=${show(actualThemes)} line=${lineOf(contractFile, themesVar)}` : 'APP_THEMES array literal missing',
  );

  const themeAlias = findTypeAlias(themeFile, 'ThemePreference');
  let themeMembers = null;
  if (themeAlias) {
    const aliasType = unwrapType(themeAlias.type);
    if (ts.isUnionTypeNode(aliasType)) {
      themeMembers = aliasType.types.map((member) => {
        const inner = unwrapType(member);
        return ts.isLiteralTypeNode(inner) && ts.isStringLiteral(inner.literal)
          ? inner.literal.text
          : `<non-string:${inner.getText(themeFile.sf)}>`;
      });
    } else if (ts.isLiteralTypeNode(aliasType) && ts.isStringLiteral(aliasType.literal)) {
      themeMembers = [aliasType.literal.text];
    }
  }
  const themeTypeOk =
    Array.isArray(themeMembers) &&
    themeMembers.length === 2 &&
    themeMembers.includes('light') &&
    themeMembers.includes('dark') &&
    !themeMembers.includes('system');
  record(
    'B1-static',
    "theme.ts ThemePreference is exactly 'light' | 'dark'",
    themeTypeOk,
    themeMembers ? `members=${show(themeMembers)} line=${lineOf(themeFile, themeAlias)}` : 'ThemePreference type alias missing or unsupported',
  );

  const matchMediaRefs = [];
  const colorSchemeQueries = [];
  walk(themeFile.sf, (node) => {
    if (ts.isIdentifier(node) && node.text === 'matchMedia') {
      matchMediaRefs.push(lineOf(themeFile, node));
    }
    if (ts.isStringLiteral(node) && /matchMedia/.test(node.text)) {
      matchMediaRefs.push(`${lineOf(themeFile, node)}(string)`);
    }
    if (ts.isStringLiteral(node) && /prefers-color-scheme/.test(node.text)) {
      colorSchemeQueries.push(`${lineOf(themeFile, node)} ${show(node.text)}`);
    }
    return undefined;
  });
  record(
    'B1-static',
    'theme.ts contains no matchMedia reference',
    matchMediaRefs.length === 0,
    matchMediaRefs.length ? `references=${show(matchMediaRefs)}` : 'references=0',
  );
  record(
    'B1-static',
    'theme.ts contains no prefers-color-scheme query literal',
    colorSchemeQueries.length === 0,
    colorSchemeQueries.length ? `references=${show(colorSchemeQueries)}` : 'references=0',
  );
}

async function contractProbe() {
  const loader = createTsLoader();
  const contractFile = sourceFile('src/shared/settings-contract.ts', ts.ScriptKind.TS);
  const themeFile = sourceFile('src/ui/src/shared/ui/theme.ts', ts.ScriptKind.TS);
  staticChecks(contractFile, themeFile);

  let contract = null;
  try {
    contract = loader.load(path.join(repo, 'src/shared/settings-contract.ts'));
    record('B1-static', 'settings-contract.ts transpiles and executes', true, 'loaded real source via TypeScript transpileModule');
  } catch (error) {
    record('B1-static', 'settings-contract.ts transpiles and executes', false, errorText(error));
    record('B2-migration', 'contract runtime prerequisite', false, `cannot load settings-contract.ts: ${errorText(error)}`);
    record('B3-invalid', 'contract runtime prerequisite', false, `cannot load settings-contract.ts: ${errorText(error)}`);
  }

  if (contract) {
    record(
      'B1-static',
      'runtime export APP_SETTINGS_SCHEMA_VERSION === 2',
      contract.APP_SETTINGS_SCHEMA_VERSION === 2,
      `actual=${show(contract.APP_SETTINGS_SCHEMA_VERSION)} typeof=${typeof contract.APP_SETTINGS_SCHEMA_VERSION}`,
    );
    record(
      'B1-static',
      "runtime export APP_THEMES deep-equals ['light', 'dark']",
      sameValue(contract.APP_THEMES, ['light', 'dark']),
      `actual=${show(contract.APP_THEMES)}`,
    );

    const defaultExpected = { schemaVersion: 2, theme: 'light', uiScale: '100', reduceMotion: 'system' };
    record(
      'B2-migration',
      'DEFAULT_APP_SETTINGS is schema v2 with theme light and persisted fields preserved',
      sameValue(contract.DEFAULT_APP_SETTINGS, defaultExpected),
      `actual=${show(contract.DEFAULT_APP_SETTINGS)} expected=${show(defaultExpected)}`,
    );

    // B2: legacy v1 migration and v1 light/dark upgrades.
    let legacyInput = { schemaVersion: 1, theme: 'system', uiScale: '110', reduceMotion: 'reduce' };
    let legacyExpected = { schemaVersion: 2, theme: 'light', uiScale: '110', reduceMotion: 'reduce' };
    let result = parseResult(contract, legacyInput);
    record(
      'B2-migration',
      'v1 system (uiScale 110 / reduceMotion reduce) migrates to v2 light preserving other fields',
      resultAccepted(result) && sameValue(result.value.settings, legacyExpected),
      `input=${show(legacyInput)} actual=${result.threw ? `threw ${result.error}` : show(result.value)} expected=${show(legacyExpected)}`,
    );

    // D-112: migration must not consult the OS preference.
    const hadWindow = Object.prototype.hasOwnProperty.call(globalThis, 'window');
    const oldWindow = globalThis.window;
    globalThis.window = { matchMedia: () => ({ matches: true, addEventListener() {}, removeEventListener() {} }) };
    try {
      legacyInput = { schemaVersion: 1, theme: 'system', uiScale: '100', reduceMotion: 'system' };
      legacyExpected = { schemaVersion: 2, theme: 'light', uiScale: '100', reduceMotion: 'system' };
      result = parseResult(contract, legacyInput);
      record(
        'B2-migration',
        'v1 system migration is deterministic (light) even when window.matchMedia reports dark',
        resultAccepted(result) && sameValue(result.value.settings, legacyExpected),
        `actual=${result.threw ? `threw ${result.error}` : show(result.value)} expected=${show(legacyExpected)}`,
      );
    } finally {
      if (hadWindow) globalThis.window = oldWindow;
      else delete globalThis.window;
    }

    const upgradeCases = [
      {
        name: 'v1 light upgrades to v2 without changing values',
        input: { schemaVersion: 1, theme: 'light', uiScale: '90', reduceMotion: 'allow' },
        expected: { schemaVersion: 2, theme: 'light', uiScale: '90', reduceMotion: 'allow' },
      },
      {
        name: 'v1 dark upgrades to v2 without changing values',
        input: { schemaVersion: 1, theme: 'dark', uiScale: '120', reduceMotion: 'reduce' },
        expected: { schemaVersion: 2, theme: 'dark', uiScale: '120', reduceMotion: 'reduce' },
      },
    ];
    for (const item of upgradeCases) {
      const parsed = parseResult(contract, item.input);
      record(
        'B2-migration',
        item.name,
        resultAccepted(parsed) && sameValue(parsed.value.settings, item.expected),
        `input=${show(item.input)} actual=${parsed.threw ? `threw ${parsed.error}` : show(parsed.value)}`,
      );
    }

    // B3: v2 rejects system, accepts only exact light/dark; v1 boundaries stay strict.
    const systemV2 = { schemaVersion: 2, theme: 'system', uiScale: '100', reduceMotion: 'reduce' };
    const systemResult = parseResult(contract, systemV2);
    const systemIssues = resultIssues(systemResult);
    record(
      'B3-invalid',
      "v2 theme='system' is rejected with a theme issue (not a schemaVersion issue)",
      Boolean(systemIssues) && hasIssue(systemIssues, /theme/i) && !hasIssue(systemIssues, /schemaVersion/i),
      `actual=${systemResult.threw ? `threw ${systemResult.error}` : show(systemResult.value)}`,
    );

    const badThemes = ['system', 'SYSTEM', 'System', ' system ', '', 'sepia', 'auto', null, 42, 'light ', 'dark\n', ['dark'], { theme: 'dark' }];
    const themeFailures = [];
    for (const theme of badThemes) {
      const input = { schemaVersion: 2, theme, uiScale: '100', reduceMotion: 'reduce' };
      const parsed = parseResult(contract, input);
      const issues = resultIssues(parsed);
      if (!issues || !hasIssue(issues, /theme/i)) {
        themeFailures.push({ theme, actual: parsed.threw ? `threw ${parsed.error}` : show(parsed.value) });
      }
    }
    record(
      'B3-invalid',
      'v2 rejects every non-contract theme value without coercion and reports theme issues',
      themeFailures.length === 0,
      themeFailures.length ? `failures=${show(themeFailures)}` : `rejected=${badThemes.length}`,
    );

    const acceptFailures = [];
    for (const input of VALID_SCHEMA2_INPUTS) {
      const parsed = parseResult(contract, input);
      if (!resultAccepted(parsed) || !sameValue(parsed.value.settings, input)) {
        acceptFailures.push({ input, actual: parsed.threw ? `threw ${parsed.error}` : show(parsed.value) });
      }
    }
    record(
      'B3-invalid',
      'v2 accepts exact light and dark and preserves all fields',
      acceptFailures.length === 0,
      acceptFailures.length ? `failures=${show(acceptFailures)}` : `accepted=${VALID_SCHEMA2_INPUTS.length}`,
    );

    const badV1Themes = ['sepia', 'SYSTEM', 'Dark', 'light ', ''];
    const v1ThemeFailures = [];
    for (const theme of badV1Themes) {
      const parsed = parseResult(contract, { schemaVersion: 1, theme, uiScale: '100', reduceMotion: 'reduce' });
      const issues = resultIssues(parsed);
      if (!issues || !hasIssue(issues, /theme/i)) {
        v1ThemeFailures.push({ theme, actual: parsed.threw ? `threw ${parsed.error}` : show(parsed.value) });
      }
    }
    record(
      'B3-invalid',
      'v1 rejects unknown themes with a theme issue while only system/light/dark migrate',
      v1ThemeFailures.length === 0,
      v1ThemeFailures.length ? `failures=${show(v1ThemeFailures)}` : `rejected=${badV1Themes.length}`,
    );

    const unknownVersions = [0, 3, '2', null, 2.5, -1];
    const versionFailures = [];
    for (const schemaVersion of unknownVersions) {
      const parsed = parseResult(contract, { schemaVersion, theme: 'dark', uiScale: '100', reduceMotion: 'reduce' });
      const issues = resultIssues(parsed);
      if (!issues || !hasIssue(issues, /schemaVersion/i)) {
        versionFailures.push({ schemaVersion, actual: parsed.threw ? `threw ${parsed.error}` : show(parsed.value) });
      }
    }
    record(
      'B3-invalid',
      'unknown schema versions are rejected with a schemaVersion issue',
      versionFailures.length === 0,
      versionFailures.length ? `failures=${show(versionFailures)}` : `rejected=${unknownVersions.length}`,
    );

    const strictCases = [
      { label: 'v2 unknown field', input: { ...VALID_SCHEMA2_INPUTS[0], extra: true }, issue: /extra/i },
      { label: 'v2 missing reduceMotion', input: { schemaVersion: 2, theme: 'dark', uiScale: '100' }, issue: /reduceMotion/i },
      { label: 'v1 unknown field', input: { schemaVersion: 1, theme: 'dark', uiScale: '100', reduceMotion: 'reduce', extra: 1 }, issue: /extra/i },
      { label: 'v2 invalid uiScale', input: { schemaVersion: 2, theme: 'dark', uiScale: '105', reduceMotion: 'reduce' }, issue: /uiScale/i },
      { label: 'v2 invalid reduceMotion', input: { schemaVersion: 2, theme: 'dark', uiScale: '100', reduceMotion: 'off' }, issue: /reduceMotion/i },
      { label: 'null input', input: null, issue: null },
      { label: 'array input', input: [], issue: null },
      { label: 'string input', input: 'dark', issue: null },
      { label: 'number input', input: 42, issue: null },
    ];
    const strictFailures = [];
    for (const item of strictCases) {
      const parsed = parseResult(contract, item.input);
      const issues = resultIssues(parsed);
      const ok = Boolean(issues) && (item.issue === null || hasIssue(issues, item.issue));
      if (!ok) {
        strictFailures.push({ label: item.label, actual: parsed.threw ? `threw ${parsed.error}` : show(parsed.value) });
      }
    }
    record(
      'B3-invalid',
      'strict allow-list, required fields and field domains remain enforced',
      strictFailures.length === 0,
      strictFailures.length ? `failures=${show(strictFailures)}` : `cases=${strictCases.length}`,
    );
  }

  // ---- theme.ts runtime behavior -------------------------------------------
  let theme = null;
  try {
    theme = loader.load(path.join(repo, 'src/ui/src/shared/ui/theme.ts'));
    record('B1-static', 'theme.ts transpiles and executes', true, 'loaded real theme.ts via TypeScript transpileModule');
  } catch (error) {
    record('B1-static', 'theme.ts transpiles and executes', false, errorText(error));
  }
  if (theme) {
    const hadWindow = Object.prototype.hasOwnProperty.call(globalThis, 'window');
    const oldWindow = globalThis.window;
    const mediaCalls = [];
    const media = {
      matches: true,
      addEventListener() {},
      removeEventListener() {},
      addListener() {},
      removeListener() {},
    };
    globalThis.window = {
      matchMedia(query) {
        mediaCalls.push(String(query));
        return media;
      },
    };
    try {
      let resolveDetail;
      let resolveOk = false;
      try {
        const light = typeof theme.resolveTheme === 'function' ? theme.resolveTheme('light', true) : '<missing>';
        const dark = typeof theme.resolveTheme === 'function' ? theme.resolveTheme('dark', false) : '<missing>';
        const system = typeof theme.resolveTheme === 'function' ? theme.resolveTheme('system', true) : '<missing>';
        resolveOk = light === 'light' && dark === 'dark' && system !== 'dark';
        resolveDetail = `light(prefersDark=true)=${show(light)} dark(prefersDark=false)=${show(dark)} system(prefersDark=true)=${show(system)}`;
      } catch (error) {
        resolveDetail = `threw ${errorText(error)}`;
      }
      record(
        'B1-static',
        'resolveTheme keeps explicit light/dark and never resolves system to dark',
        resolveOk,
        resolveDetail,
      );

      mediaCalls.length = 0;
      let applyDetail;
      let applyOk = false;
      try {
        const rootDark = { dataset: {}, style: {} };
        const disposeDark = theme.applyTheme('dark', rootDark);
        const rootLight = { dataset: {}, style: {} };
        const disposeLight = theme.applyTheme('light', rootLight);
        if (typeof disposeDark === 'function') disposeDark();
        if (typeof disposeLight === 'function') disposeLight();
        applyOk =
          rootDark.dataset.theme === 'dark' &&
          rootDark.dataset.themePreference === 'dark' &&
          rootDark.style.colorScheme === 'dark' &&
          rootLight.dataset.theme === 'light' &&
          rootLight.dataset.themePreference === 'light' &&
          rootLight.style.colorScheme === 'light' &&
          mediaCalls.length === 0;
        applyDetail = `dark=${show(rootDark)} light=${show(rootLight)} matchMediaCalls=${show(mediaCalls)}`;
      } catch (error) {
        applyDetail = `threw ${errorText(error)} matchMediaCalls=${show(mediaCalls)}`;
      }
      record(
        'B1-static',
        'applyTheme(light/dark) writes root attributes immediately and never calls window.matchMedia',
        applyOk,
        applyDetail,
      );
    } finally {
      if (hadWindow) globalThis.window = oldWindow;
      else delete globalThis.window;
    }
  }

  // ---- real settings-store persistence --------------------------------------
  let storeMod = null;
  try {
    storeMod = loader.load(path.join(repo, 'src/ui/server/settings-store.ts'));
    if (typeof storeMod.createSettingsStore !== 'function' || typeof storeMod.settingsFilePath !== 'function') {
      throw new Error('settings-store exports createSettingsStore/settingsFilePath missing');
    }
  } catch (error) {
    record('B2-persist', 'real settings-store module loads', false, errorText(error));
    record('B3-invalid', 'real settings-store module loads', false, errorText(error));
    storeMod = null;
  }

  if (storeMod) {
    // B2-persist: legacy v1 file on disk -> load migrated -> save schema v2 -> reload.
    try {
      const userDir = path.join(tempDir, 'persist-migrate');
      fs.mkdirSync(userDir, { recursive: true });
      const file = storeMod.settingsFilePath(userDir);
      const legacyRaw = { schemaVersion: 1, theme: 'system', uiScale: '120', reduceMotion: 'reduce' };
      const migrated = { schemaVersion: 2, theme: 'light', uiScale: '120', reduceMotion: 'reduce' };
      fs.writeFileSync(file, `${JSON.stringify(legacyRaw, null, 2)}\n`, 'utf8');
      const store = storeMod.createSettingsStore(file);
      const loaded = await store.load();
      const loadedExpected = { settings: migrated, status: 'saved', warning: null };
      record(
        'B2-persist',
        'real settings-store loads legacy v1 system file and exposes migrated v2 light snapshot',
        sameValue(loaded, loadedExpected),
        `file=${file} actual=${show(loaded)} expected=${show(loadedExpected)}`,
      );

      let saved = null;
      let saveError = null;
      try {
        saved = await store.save(loaded.settings);
      } catch (error) {
        saveError = errorText(error);
      }
      const diskAfterSave = (() => {
        try {
          return JSON.parse(fs.readFileSync(file, 'utf8'));
        } catch (error) {
          return { readError: errorText(error) };
        }
      })();
      const savedExpected = { settings: migrated, status: 'saved', warning: null };
      record(
        'B2-persist',
        'real settings-store explicit save writes schemaVersion 2 light and preserves other fields on disk',
        !saveError && sameValue(saved, savedExpected) && sameValue(diskAfterSave, migrated),
        `saveError=${show(saveError)} snapshot=${show(saved)} disk=${show(diskAfterSave)}`,
      );

      const reloadStore = storeMod.createSettingsStore(file);
      let reloaded = null;
      let reloadError = null;
      try {
        reloaded = await reloadStore.load();
      } catch (error) {
        reloadError = errorText(error);
      }
      record(
        'B2-persist',
        'saved migrated settings reload from disk as schemaVersion 2 light',
        !reloadError && sameValue(reloaded, loadedExpected),
        `reloadError=${show(reloadError)} actual=${show(reloaded)}`,
      );
      info(`B2-persist migrated file path: ${file}`);
    } catch (error) {
      record('B2-persist', 'legacy v1 persistence migration probe completes', false, errorText(error));
    }

    // B3-invalid store fallback: persisted v2 system file.
    try {
      const userDir = path.join(tempDir, 'persist-invalid-fallback');
      fs.mkdirSync(userDir, { recursive: true });
      const file = storeMod.settingsFilePath(userDir);
      const invalidRawText = `${JSON.stringify({ schemaVersion: 2, theme: 'system', uiScale: '110', reduceMotion: 'reduce' }, null, 2)}\n`;
      fs.writeFileSync(file, invalidRawText, 'utf8');
      const store = storeMod.createSettingsStore(file);
      const loaded = await store.load();
      const defaultsExpected = {
        settings: { schemaVersion: 2, theme: 'light', uiScale: '100', reduceMotion: 'system' },
        status: 'corrupt',
        warning: loaded && typeof loaded.warning === 'string' && loaded.warning.length > 0 ? loaded.warning : null,
      };
      const fileIntact = fs.readFileSync(file, 'utf8') === invalidRawText;
      record(
        'B3-invalid',
        'real settings-store falls back to default schema v2 light for persisted v2 system and leaves the file intact',
        sameValue(loaded, defaultsExpected) && fileIntact,
        `actual=${show(loaded)} fileIntact=${fileIntact} expected=${show(defaultsExpected)}`,
      );

      let saveErrorText = null;
      let recovered = null;
      try {
        recovered = await store.save({ schemaVersion: 2, theme: 'dark', uiScale: '110', reduceMotion: 'reduce' });
      } catch (error) {
        saveErrorText = errorText(error);
      }
      const recoveredExpected = { schemaVersion: 2, theme: 'dark', uiScale: '110', reduceMotion: 'reduce' };
      const diskAfterRecovery = (() => {
        try {
          return JSON.parse(fs.readFileSync(file, 'utf8'));
        } catch (error) {
          return { readError: errorText(error) };
        }
      })();
      record(
        'B3-invalid',
        'real settings-store recovers from corrupt v2 system fallback by saving valid v2 dark',
        !saveErrorText &&
          sameValue(recovered, { settings: recoveredExpected, status: 'saved', warning: null }) &&
          sameValue(diskAfterRecovery, recoveredExpected),
        `saveError=${show(saveErrorText)} snapshot=${show(recovered)} disk=${show(diskAfterRecovery)}`,
      );
    } catch (error) {
      record('B3-invalid', 'persisted v2 system fallback probe completes', false, errorText(error));
    }

    // B3-invalid store save rejection.
    try {
      const userDir = path.join(tempDir, 'persist-invalid-save');
      fs.mkdirSync(userDir, { recursive: true });
      const file = storeMod.settingsFilePath(userDir);
      const validRaw = `${JSON.stringify({ schemaVersion: 2, theme: 'dark', uiScale: '110', reduceMotion: 'reduce' }, null, 2)}\n`;
      fs.writeFileSync(file, validRaw, 'utf8');
      const store = storeMod.createSettingsStore(file);
      const loaded = await store.load();
      const beforeSnapshot = store.snapshot();
      let caught = null;
      try {
        await store.save({ schemaVersion: 2, theme: 'system', uiScale: '100', reduceMotion: 'reduce' });
      } catch (error) {
        caught = error;
      }
      const afterSnapshot = store.snapshot();
      const fileIntact = fs.readFileSync(file, 'utf8') === validRaw;
      const isValidationError =
        caught instanceof storeMod.SettingsValidationError &&
        caught.name === 'SettingsValidationError' &&
        Array.isArray(caught.issues) &&
        caught.issues.some((issue) => typeof issue === 'string' && /theme/i.test(issue));
      record(
        'B3-invalid',
        'real settings-store rejects saving v2 system with SettingsValidationError and leaves disk/snapshot untouched',
        loaded.status === 'saved' &&
          loaded.settings.theme === 'dark' &&
          isValidationError &&
          fileIntact &&
          sameValue(afterSnapshot, beforeSnapshot) &&
          afterSnapshot.settings.theme === 'dark',
        `loaded=${show(loaded)} caught=${caught ? `${caught.name}: ${caught.message}` : 'none'} issues=${caught && Array.isArray(caught.issues) ? show(caught.issues) : 'n/a'} fileIntact=${fileIntact} snapshot=${show(afterSnapshot)}`,
      );
    } catch (error) {
      record('B3-invalid', 'v2 system save rejection probe completes', false, errorText(error));
    }
  }
}

// ---------------------------------------------------------------------------
// Real React component probe (bundled from the actual checkout and run in jsdom)
// ---------------------------------------------------------------------------

const UI_ENTRY = `
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AppearancePanel } from "./src/modules/settings/AppearancePanel";
import { PreferencesProvider } from "./src/shell/preferences";

function makeClient(settings) {
  const snapshot = { settings, status: "saved", warning: null };
  return {
    async get() { return snapshot; },
    async save(next) { return { settings: next, status: "saved", warning: null }; },
  };
}

function settings(theme, uiScale = "100", reduceMotion = "allow") {
  return { schemaVersion: 2, theme, uiScale, reduceMotion };
}

function themeGroup() {
  return screen.getByRole("radiogroup", { name: "主题" });
}

function themeRadios() {
  return Array.from(themeGroup().querySelectorAll('input[type="radio"]'));
}

function describeRadios() {
  return themeRadios().map((input) => {
    const label = input.closest("label");
    return {
      value: input.value,
      label: (label?.querySelector("strong")?.textContent || "").trim(),
      text: (label?.textContent || "").replace(/\\s+/g, " ").trim(),
      checked: Boolean(input.checked),
    };
  });
}

function themeSegment() {
  const node = screen.getByTestId("effective-appearance");
  return (node.textContent || "").split("·")[0].trim();
}

function resetRoot() {
  const root = document.documentElement;
  for (const key of ["theme", "themePreference", "motion", "uiScale"]) delete root.dataset[key];
  root.removeAttribute("style");
}

export async function runProbe() {
  const results = [];
  const check = (name, passed, detail) => results.push({ name, passed: Boolean(passed), detail: String(detail) });
  try {
    // --- persisted light ---
    resetRoot();
    let view = render(
      React.createElement(PreferencesProvider, { client: makeClient(settings("light")) }, React.createElement(AppearancePanel)),
    );
    await screen.findByRole("radiogroup", { name: "主题" });
    await waitFor(() => {
      if (document.documentElement.dataset.theme !== "light") throw new Error("root theme not applied yet");
    });
    let radios = describeRadios();
    check(
      "real AppearancePanel renders exactly two theme radios with values light,dark",
      radios.length === 2 && radios[0].value === "light" && radios[1].value === "dark",
      JSON.stringify(radios),
    );
    check(
      "theme radio primary labels are exactly 浅色 and 深色",
      radios.length === 2 && radios[0].label === "浅色" && radios[1].label === "深色",
      JSON.stringify(radios.map((item) => ({ value: item.value, label: item.label }))),
    );
    check(
      "theme radiogroup has no system value and no 跟随系统 wording",
      radios.length > 0 && !radios.some((item) => /system|跟随系统|随系统/i.test(item.value + " " + item.label + " " + item.text)),
      JSON.stringify(radios),
    );
    check(
      "persisted light renders 当前生效：浅色 without a system suffix",
      themeSegment() === "当前生效：浅色",
      JSON.stringify(themeSegment()),
    );
    check(
      "persisted light checks 浅色 and applies light root dataset",
      radios.length >= 2 &&
        radios[0].checked === true &&
        radios[1].checked === false &&
        document.documentElement.dataset.theme === "light" &&
        document.documentElement.dataset.themePreference === "light",
      JSON.stringify({ radios: radios.map((item) => item.checked), dataset: { ...document.documentElement.dataset } }),
    );
    view.unmount();
    cleanup();

    // --- persisted dark ---
    resetRoot();
    view = render(
      React.createElement(PreferencesProvider, { client: makeClient(settings("dark", "120", "reduce")) }, React.createElement(AppearancePanel)),
    );
    await screen.findByRole("radiogroup", { name: "主题" });
    await waitFor(() => {
      if (document.documentElement.dataset.theme !== "dark") throw new Error("root dark theme not applied yet");
    });
    radios = describeRadios();
    check(
      "dark snapshot still renders exactly two theme radios with values light,dark",
      radios.length === 2 && radios[0].value === "light" && radios[1].value === "dark",
      JSON.stringify(radios),
    );
    check(
      "persisted dark renders 当前生效：深色 directly and checks 深色",
      themeSegment() === "当前生效：深色" &&
        radios.length >= 2 &&
        radios[1].checked === true &&
        radios[0].checked === false &&
        document.documentElement.dataset.theme === "dark" &&
        document.documentElement.dataset.themePreference === "dark",
      JSON.stringify({ segment: themeSegment(), radios: radios.map((item) => item.checked), dataset: { ...document.documentElement.dataset } }),
    );

    // --- real clicks switch light/dark without introducing system ---
    const lightInput = themeRadios().find((input) => input.value === "light");
    if (lightInput) fireEvent.click(lightInput);
    await waitFor(() => {
      if (document.documentElement.dataset.theme !== "light") throw new Error("root did not switch to light");
    });
    const afterLight = describeRadios();
    check(
      "clicking 浅色 switches preview to direct light theme",
      themeSegment() === "当前生效：浅色" &&
        afterLight.length === 2 &&
        afterLight[0].checked === true &&
        afterLight[1].checked === false &&
        document.documentElement.dataset.themePreference === "light",
      JSON.stringify({ segment: themeSegment(), radios: afterLight, dataset: { ...document.documentElement.dataset } }),
    );

    const darkInput = themeRadios().find((input) => input.value === "dark");
    if (darkInput) fireEvent.click(darkInput);
    await waitFor(() => {
      if (document.documentElement.dataset.theme !== "dark") throw new Error("root did not switch to dark");
    });
    const afterDark = describeRadios();
    check(
      "clicking 深色 switches preview back to direct dark theme",
      themeSegment() === "当前生效：深色" &&
        afterDark.length === 2 &&
        afterDark[1].checked === true &&
        afterDark[0].checked === false &&
        document.documentElement.dataset.themePreference === "dark",
      JSON.stringify({ segment: themeSegment(), radios: afterDark, dataset: { ...document.documentElement.dataset } }),
    );
    view.unmount();
    cleanup();
  } catch (error) {
    check("real AppearancePanel probe completes", false, error && error.stack ? error.stack : String(error));
  } finally {
    cleanup();
    resetRoot();
  }
  return results;
}
`;

function setGlobal(key, value) {
  try {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
  } catch {
    // leave non-configurable host globals alone
  }
}

async function uiProbe() {
  let esbuild;
  let JSDOM;
  try {
    esbuild = requireUi('esbuild');
  } catch (error) {
    record('B1-ui', 'esbuild available in src/ui node_modules', false, errorText(error));
    return;
  }
  try {
    ({ JSDOM } = requireUi('jsdom'));
  } catch (error) {
    record('B1-ui', 'jsdom available in src/ui node_modules', false, errorText(error));
    return;
  }

  fs.mkdirSync(tempDir, { recursive: true });
  const outfile = path.join(tempDir, 'ticket_108b_ui_bundle.cjs');
  try {
    await esbuild.build({
      stdin: {
        contents: UI_ENTRY,
        resolveDir: path.join(repo, 'src', 'ui'),
        sourcefile: 'ticket_108b_ui_probe.tsx',
        loader: 'tsx',
      },
      bundle: true,
      platform: 'node',
      format: 'cjs',
      outfile,
      jsx: 'automatic',
      loader: { '.css': 'empty' },
      define: { 'process.env.NODE_ENV': '"test"' },
      logLevel: 'silent',
    });
    record('B1-ui', 'UI probe bundle builds from real AppearancePanel/PreferencesProvider sources', true, `outfile=${outfile}`);
  } catch (error) {
    record('B1-ui', 'UI probe bundle builds from real AppearancePanel/PreferencesProvider sources', false, errorText(error));
    return;
  }

  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost/',
    pretendToBeVisual: true,
  });
  const win = dom.window;
  const overridden = [
    'window', 'self', 'document', 'navigator', 'location', 'HTMLElement', 'Element', 'Node', 'NodeList',
    'Text', 'Comment', 'DocumentFragment', 'Event', 'CustomEvent', 'MouseEvent', 'KeyboardEvent',
    'FocusEvent', 'InputEvent', 'UIEvent', 'WheelEvent', 'MutationObserver', 'getComputedStyle',
    'requestAnimationFrame', 'cancelAnimationFrame', 'localStorage', 'sessionStorage', 'DOMRect',
    'File', 'FileList', 'Blob', 'FormData', 'HTMLInputElement', 'HTMLTextAreaElement',
    'HTMLSelectElement', 'HTMLButtonElement', 'HTMLFormElement', 'HTMLAnchorElement',
    'HTMLLabelElement', 'HTMLFieldSetElement', 'HTMLDivElement', 'HTMLSpanElement',
    'HTMLParagraphElement', 'HTMLHeadingElement', 'HTMLSectionElement', 'SVGSVGElement',
    'SVGElement', 'DOMTokenList', 'CSSStyleDeclaration', 'Range', 'Selection', 'NodeFilter',
    'EventTarget', 'HTMLDocument',
  ];
  const savedDescriptors = new Map();
  for (const key of overridden) {
    savedDescriptors.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    let value;
    if (key === 'window' || key === 'self') value = win;
    else if (key === 'document') value = win.document;
    else if (key === 'navigator') value = win.navigator;
    else if (key === 'location') value = win.location;
    else if (key === 'getComputedStyle') value = win.getComputedStyle.bind(win);
    else if (key === 'requestAnimationFrame') value = typeof win.requestAnimationFrame === 'function' ? win.requestAnimationFrame.bind(win) : (cb) => setTimeout(() => cb(Date.now()), 16);
    else if (key === 'cancelAnimationFrame') value = typeof win.cancelAnimationFrame === 'function' ? win.cancelAnimationFrame.bind(win) : clearTimeout;
    else value = win[key];
    if (value !== undefined) setGlobal(key, value);
  }
  const previousAct = Object.getOwnPropertyDescriptor(globalThis, 'IS_REACT_ACT_ENVIRONMENT');
  setGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  let results = [];
  try {
    const bundle = requireHere(outfile);
    results = await bundle.runProbe();
    if (!Array.isArray(results)) throw new Error('UI probe returned no results array');
  } catch (error) {
    record('B1-ui', 'bundled AppearancePanel probe executes under jsdom', false, errorText(error));
  } finally {
    for (const [key, descriptor] of savedDescriptors.entries()) {
      try {
        if (descriptor === undefined) delete globalThis[key];
        else Object.defineProperty(globalThis, key, descriptor);
      } catch {
        // best-effort restore
      }
    }
    try {
      if (previousAct === undefined) delete globalThis.IS_REACT_ACT_ENVIRONMENT;
      else Object.defineProperty(globalThis, 'IS_REACT_ACT_ENVIRONMENT', previousAct);
    } catch {
      // best-effort restore
    }
    try {
      dom.window.close();
    } catch {
      // ignore jsdom cleanup failure
    }
  }
  for (const item of results) {
    record('B1-ui', item && item.name ? item.name : 'unnamed UI check', item && item.passed === true, item && item.detail !== undefined ? item.detail : '');
  }
  if (results.length === 0 && !checks.some((item) => item.gate === 'B1-ui' && !item.passed)) {
    record('B1-ui', 'UI probe produced component checks', false, 'no UI check results were returned');
  }
}

async function main() {
  try {
    fs.mkdirSync(tempDir, { recursive: true });
    if (mode === 'contract') {
      if (!ts) {
        // dependency failure checks were recorded at load time
      } else {
        await contractProbe();
      }
    } else if (mode === 'ui') {
      await uiProbe();
    } else {
      record('B1-static', 'probe mode recognized', false, `unknown mode ${show(mode)}`);
    }
  } catch (error) {
    record('B1-static', 'probe finished without unexpected error', false, errorText(error));
  }
  fs.mkdirSync(path.dirname(resultPath), { recursive: true });
  fs.writeFileSync(
    resultPath,
    `${JSON.stringify({ mode: mode || null, repo, checks, notes, generatedAt: new Date().toISOString() }, null, 2)}\n`,
    'utf8',
  );
  console.log(`INFO probe result written to ${resultPath} (${checks.length} checks, ${checks.filter((item) => !item.passed).length} failed)`);
}

await main();
