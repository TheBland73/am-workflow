// Independent, read-only probes for ticket 107b.
//
// "static" parses TypeScript syntax and executes the pure shared contract and
// window-options modules from the checkout. "bridge" executes the real preload
// and theme modules with only Electron/contextBridge/DOM boundaries mocked.
// No production module is copied or rewritten, and no dependency is imported
// from the probe directory. Evidence is written only to --result.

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
const resultPath = path.resolve(options.result || path.join(repo, '.se', 'ctx', '107b', `${mode || 'probe'}-result.json`));
const requireFromDesktop = createRequire(path.join(repo, 'src', 'desktop', 'package.json'));
const ts = requireFromDesktop('typescript');
const EXPECTED_CHANNEL = 'desktop:titlebar-theme';
const REQUIRED_TITLEBAR_OVERLAY_COLORS = {
  light: { color: '#f5f5f7', symbolColor: '#1d1d1f' },
  dark: { color: '#1c1c1e', symbolColor: '#f5f5f7' },
};
const checks = [];
const notes = [];

function record(gate, name, passed, detail) {
  const item = { gate, name, passed: Boolean(passed), detail: String(detail) };
  checks.push(item);
  console.log(`${item.passed ? 'PASS' : 'FAIL'} [${gate}] ${name}: ${item.detail}`);
  return item.passed;
}

function info(message) {
  notes.push(String(message));
  console.log(`INFO ${message}`);
}

function readSource(relative) {
  return fs.readFileSync(path.join(repo, relative), 'utf8');
}

function sourceFile(relative) {
  const text = readSource(relative);
  return {
    relative,
    text,
    sf: ts.createSourceFile(path.join(repo, relative), text, ts.ScriptTarget.Latest, true, relative.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS),
  };
}

function location(file, node) {
  const pos = file.sf.getLineAndCharacterOfPosition(node.getStart(file.sf));
  return `${file.relative}:${pos.line + 1}`;
}

function walk(node, callback) {
  if (!node) return;
  const descend = callback(node);
  if (descend === false) return;
  ts.forEachChild(node, (child) => walk(child, callback));
}

function unwrap(node) {
  let current = node;
  while (current) {
    if (ts.isParenthesizedExpression(current) || ts.isAsExpression(current) || ts.isSatisfiesExpression(current) || ts.isTypeAssertionExpression(current) || ts.isNonNullExpression(current)) {
      current = current.expression;
    } else {
      break;
    }
  }
  return current;
}

function compact(text) {
  return text.replace(/\s+/g, ' ').trim();
}

function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stable(value[key])]));
  }
  return value;
}

function sameValue(actual, expected) {
  return JSON.stringify(stable(actual)) === JSON.stringify(stable(expected));
}

function validColor(value) {
  if (typeof value !== 'string' || value.trim() === '') return false;
  const color = value.trim();
  if (/^#[0-9a-f]{3,4}([0-9a-f]{2}){0,2}$/i.test(color)) return true;
  if (/^rgba?\(\s*[\d.]+(?:\s*[,\s]\s*[\d.]+){2,3}\s*\)$/i.test(color)) return true;
  return /^[a-z]+$/i.test(color);
}

function colorEquivalent(left, right) {
  return typeof left === 'string' && typeof right === 'string' && left.trim().toLowerCase() === right.trim().toLowerCase();
}

function parseColor(value) {
  const color = String(value).trim().toLowerCase();
  if (color.startsWith('#')) {
    const digits = color.slice(1);
    if (digits.length === 3 || digits.length === 4) return digits.slice(0, 3).split('').map((char) => Number.parseInt(char + char, 16));
    if (digits.length === 6 || digits.length === 8) return [0, 2, 4].map((index) => Number.parseInt(digits.slice(index, index + 2), 16));
  }
  const rgb = color.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/);
  if (rgb) return rgb.slice(1, 4).map((part) => Math.round(Number(part)));
  const named = { black: [0, 0, 0], white: [255, 255, 255], transparent: [0, 0, 0] }[color];
  return named || null;
}

// Small CommonJS loader for the checkout's TypeScript modules. It resolves only
// repo-relative .ts modules and uses mocks named by Node built-in module names.
function createTsLoader() {
  const cache = new Map();
  function resolveFile(base) {
    const candidates = [base, `${base}.ts`, `${base}.tsx`, `${base}.mts`, `${base}.mjs`, `${base}.js`, `${base}.json`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')];
    for (const candidate of candidates) {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    }
    return null;
  }
  function load(filePath, mocks = {}) {
    if (cache.has(filePath)) return cache.get(filePath).exports;
    const ext = path.extname(filePath);
    if (ext === '.json') return JSON.parse(fs.readFileSync(filePath, 'utf8'));
    if (!['.ts', '.tsx', '.mts'].includes(ext)) throw new Error(`probe loader accepts TypeScript only: ${filePath}`);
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
    const errors = (output.diagnostics || []).filter((item) => item.category === ts.DiagnosticCategory.Error);
    if (errors.length) throw new Error(`transpile diagnostics in ${filePath}: ${errors.map((item) => ts.flattenDiagnosticMessageText(item.messageText, ' ')).join('; ')}`);
    const moduleRecord = { exports: {} };
    cache.set(filePath, moduleRecord);
    function localRequire(specifier) {
      if (Object.hasOwn(mocks, specifier)) return mocks[specifier];
      if (specifier.startsWith('node:')) return requireFromDesktop(specifier);
      let base = null;
      if (specifier.startsWith('@shared/')) base = path.join(repo, 'src', 'shared', specifier.slice('@shared/'.length));
      else if (specifier.startsWith('.')) base = path.resolve(path.dirname(filePath), specifier);
      if (base) {
        const resolved = resolveFile(base);
        if (!resolved) throw new Error(`probe loader could not resolve ${specifier} from ${path.relative(repo, filePath)}`);
        return load(resolved, mocks);
      }
      // Non-TypeScript libraries are outside the pure modules under probe.
      return requireFromDesktop(specifier);
    }
    try {
      const factory = new Function('require', 'module', 'exports', '__filename', '__dirname', `${output.outputText}\n//# sourceURL=${fileURLToPath(new URL(`file:///${filePath.replaceAll('\\', '/')}`))}`);
      factory(localRequire, moduleRecord, moduleRecord.exports, filePath, path.dirname(filePath));
    } catch (error) {
      cache.delete(filePath);
      throw error;
    }
    return moduleRecord.exports;
  }
  return { load };
}

function exportedValue(moduleObject, name) {
  return moduleObject && Object.hasOwn(moduleObject, name) ? moduleObject[name] : undefined;
}

function typePropertyName(member) {
  if (!ts.isPropertySignature(member) || !member.name) return null;
  if (ts.isIdentifier(member.name) || ts.isStringLiteral(member.name)) return member.name.text;
  return null;
}

function describePayloadType(typeNode, file, seen = new Set()) {
  if (!typeNode) return { ok: false, why: 'missing type node' };
  if (ts.isParenthesizedTypeNode(typeNode)) return describePayloadType(typeNode.type, file, seen);
  if (ts.isTypeOperatorNode(typeNode) && typeNode.operator === ts.SyntaxKind.ReadonlyKeyword) return describePayloadType(typeNode.type, file, seen);
  if (ts.isTypeLiteralNode(typeNode)) {
    const properties = {};
    for (const member of typeNode.members) {
      const name = typePropertyName(member);
      if (!name) return { ok: false, why: `non-property member ${compact(member.getText(file.sf))}` };
      if (member.questionToken) return { ok: false, why: `${name} is optional` };
      const typeText = compact(member.type?.getText(file.sf) || '');
      if (typeText !== 'string') return { ok: false, why: `${name} has type ${typeText}, expected string` };
      properties[name] = typeText;
    }
    return { ok: true, properties };
  }
  if (ts.isTypeReferenceNode(typeNode) && ts.isIdentifier(typeNode.typeName)) {
    const name = typeNode.typeName.text;
    if (seen.has(name)) return { ok: false, why: `cyclic payload alias ${name}` };
    seen.add(name);
    const declarations = [];
    walk(file.sf, (node) => {
      if (ts.isTypeAliasDeclaration(node) && node.name.text === name) declarations.push(node.type);
      if (ts.isInterfaceDeclaration(node) && node.name.text === name) declarations.push(node);
    });
    if (declarations.length === 0) return { ok: false, why: `payload type ${name} is not declared in ${file.relative}` };
    const declaration = declarations[0];
    if (ts.isInterfaceDeclaration(declaration)) {
      if (declaration.heritageClauses?.length) return { ok: false, why: `payload interface ${name} has heritage clauses the probe does not resolve` };
      return describePayloadType(ts.factory.createTypeLiteralNode(declaration.members), file, seen);
    }
    return describePayloadType(declaration, file, seen);
  }
  return { ok: false, why: `unsupported payload type syntax: ${compact(typeNode.getText(file.sf))}` };
}

function staticProbe() {
  const loader = createTsLoader();
  const contractModule = loader.load(path.join(repo, 'src', 'shared', 'desktop-contract.ts'));
  const contractFile = sourceFile('src/shared/desktop-contract.ts');
  const channelExports = Object.entries(contractModule).filter(([, value]) => value === EXPECTED_CHANNEL).map(([key]) => key);
  const channelNames = new Set(channelExports);

  record('B1-static', 'shared contract exports titlebar channel', channelExports.length > 0, `expected value ${JSON.stringify(EXPECTED_CHANNEL)}; exports=${JSON.stringify(channelExports)}`);

  const colors = exportedValue(contractModule, 'TITLEBAR_OVERLAY_COLORS');
  const shapeOk = colors && typeof colors === 'object' && !Array.isArray(colors) && Object.keys(colors).length === 2 && colors.light && colors.dark
    && Object.keys(colors.light).sort().join(',') === 'color,symbolColor' && Object.keys(colors.dark).sort().join(',') === 'color,symbolColor'
    && validColor(colors.light.color) && validColor(colors.light.symbolColor) && validColor(colors.dark.color) && validColor(colors.dark.symbolColor)
    && !colorEquivalent(colors.light.color, colors.light.symbolColor) && !colorEquivalent(colors.dark.color, colors.dark.symbolColor);
  record('B1-static', 'TITLEBAR_OVERLAY_COLORS runtime shape and color syntax', shapeOk, `actual=${JSON.stringify(colors)}`);
  if (shapeOk) {
    const required = REQUIRED_TITLEBAR_OVERLAY_COLORS;
    const exactLight = colorEquivalent(colors.light.color, required.light.color) && colorEquivalent(colors.light.symbolColor, required.light.symbolColor);
    const exactDark = colorEquivalent(colors.dark.color, required.dark.color) && colorEquivalent(colors.dark.symbolColor, required.dark.symbolColor);
    const darkDiffers = !colorEquivalent(colors.light.color, colors.dark.color) && !colorEquivalent(colors.light.symbolColor, colors.dark.symbolColor);
    const rgbLight = parseColor(colors.light.color);
    const rgbDark = parseColor(colors.dark.color);
    const rgbLightSymbol = parseColor(colors.light.symbolColor);
    const rgbDarkSymbol = parseColor(colors.dark.symbolColor);
    record('B2-bridge', 'contract overlay palette matches the required 108a light and dark four colors exactly', exactLight && exactDark && darkDiffers && rgbLight && rgbDark && rgbLightSymbol && rgbDarkSymbol, `light=${JSON.stringify(colors.light)} dark=${JSON.stringify(colors.dark)} required=${JSON.stringify(required)} exactLight=${exactLight} exactDark=${exactDark} distinctLightDark=${darkDiffers} rgbParsed=${Boolean(rgbLight && rgbDark && rgbLightSymbol && rgbDarkSymbol)}`);
  } else {
    record('B2-bridge', 'contract overlay palette matches the required 108a light and dark four colors exactly', false, `palette unavailable because TITLEBAR_OVERLAY_COLORS is absent or malformed; required=${JSON.stringify(REQUIRED_TITLEBAR_OVERLAY_COLORS)}`);
  }

  let bridgeInterface = null;
  walk(contractFile.sf, (node) => {
    if (ts.isInterfaceDeclaration(node) && node.name.text === 'DesktopBridge') bridgeInterface = node;
  });
  let themeMethod = null;
  if (bridgeInterface) {
    for (const member of bridgeInterface.members) {
      if (ts.isMethodSignature(member) && member.name?.getText(contractFile.sf) === 'setTitleBarTheme') themeMethod = member;
      if (ts.isPropertySignature(member) && member.name?.getText(contractFile.sf) === 'setTitleBarTheme' && member.type && ts.isFunctionTypeNode(member.type)) themeMethod = member.type;
    }
  }
  const themeMethodParams = themeMethod?.parameters || [];
  const payloadDescription = themeMethodParams.length === 1 ? describePayloadType(themeMethodParams[0].type, contractFile) : { ok: false, why: `expected exactly one payload parameter, found ${themeMethodParams.length}` };
  const payloadFields = payloadDescription.ok ? Object.keys(payloadDescription.properties).sort() : [];
  const payloadOk = payloadDescription.ok && payloadFields.join(',') === 'color,symbolColor' && !themeMethodParams[0].questionToken && !themeMethodParams[0].dotDotDotToken;
  record('B1-static', 'DesktopBridge.setTitleBarTheme has typed {color:string,symbolColor:string} payload', Boolean(themeMethod) && payloadOk, themeMethod ? `${location(contractFile, themeMethod)} ${compact(themeMethod.getText(contractFile.sf))}; resolved=${JSON.stringify(payloadDescription)}` : `DesktopBridge.setTitleBarTheme missing in ${bridgeInterface ? location(contractFile, bridgeInterface) : `${contractFile.relative}:1`}`);

  // Resolve the real pure window-options module and call its default path.
  let windowOptionsModule = null;
  let windowOptionsError = '';
  try {
    windowOptionsModule = loader.load(path.join(repo, 'src', 'desktop', 'src', 'main', 'window-options.ts'));
  } catch (error) {
    windowOptionsError = error.message;
  }
  let defaultOptions = null;
  try {
    if (typeof windowOptionsModule?.buildWindowOptions !== 'function') throw new Error('buildWindowOptions export missing');
    defaultOptions = windowOptionsModule.buildWindowOptions(path.join(repo, 'src', 'desktop', 'out', 'preload', 'index.mjs'), false);
  } catch (error) {
    windowOptionsError = error.message;
  }
  const defaultOverlay = defaultOptions?.titleBarOverlay;
  const defaultLight = Boolean(shapeOk && defaultOverlay && colorEquivalent(defaultOverlay.color, colors.light.color) && colorEquivalent(defaultOverlay.symbolColor, colors.light.symbolColor));
  record('B1-static', 'window creation default overlay uses contract light colors', defaultLight, defaultLight ? `buildWindowOptions(preload, false).titleBarOverlay=${JSON.stringify(defaultOverlay)}` : `error=${windowOptionsError || 'none'} actual=${JSON.stringify(defaultOverlay)} expectedLight=${JSON.stringify(colors?.light)}`);

  return { contractModule, channelExports, colors, static: { defaultOverlay } };
}

function importBindings(file, exportedNames) {
  const localNames = new Set(exportedNames);
  const namespaces = new Set();
  walk(file.sf, (node) => {
    if (!ts.isImportDeclaration(node) || !ts.isStringLiteral(node.moduleSpecifier)) return;
    const moduleText = node.moduleSpecifier.text;
    if (!moduleText.includes('desktop-contract') && moduleText !== '@shared/desktop-contract') return;
    const bindings = node.importClause?.namedBindings;
    if (bindings && ts.isNamespaceImport(bindings)) namespaces.add(bindings.name.text);
    if (bindings && ts.isNamedImports(bindings)) {
      for (const element of bindings.elements) {
        if (exportedNames.includes((element.propertyName || element.name).text)) localNames.add(element.name.text);
      }
    }
  });
  return { localNames, namespaces };
}

function isChannelExpression(node, channelExports, bindings, sf) {
  const value = unwrap(node);
  if (!value) return false;
  if (ts.isStringLiteralLike(value)) return value.text === EXPECTED_CHANNEL;
  if (ts.isIdentifier(value)) return bindings.localNames.has(value.text) || channelExports.includes(value.text);
  if (ts.isPropertyAccessExpression(value) && channelExports.includes(value.name.text)) {
    const receiver = value.expression;
    return ts.isIdentifier(receiver) && bindings.namespaces.has(receiver.text);
  }
  return false;
}

function collectLocalFunctions(sf) {
  const functions = new Map();
  walk(sf, (node) => {
    if (ts.isFunctionDeclaration(node) && node.name && node.body) functions.set(node.name.text, node);
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      const init = unwrap(node.initializer);
      if (init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init))) functions.set(node.name.text, init);
    }
  });
  return functions;
}

function resolveHandlerExpression(node, functions) {
  const value = unwrap(node);
  if (!value) return null;
  if (ts.isArrowFunction(value) || ts.isFunctionExpression(value)) return value;
  if (ts.isIdentifier(value)) return functions.get(value.text) || null;
  return null;
}

function textOf(node, sf) {
  return compact(unwrap(node).getText(sf).replace(/\?\./g, '.'));
}

// Returns polarity +1 only when the expression is guaranteed true for a
// foreign sender and false for the window's own webContents. -1 is the exact
// inverse, 0 is unknown. This rejects reversed guards such as
// `if (event.sender === win.webContents) return` and partial `&&` checks.
function guardPolarity(node, senderName, sf, functions, seen = new Set()) {
  const value = unwrap(node);
  if (!value) return { polarity: 0, windows: new Set() };
  if (ts.isPrefixUnaryExpression(value) && value.operator === ts.SyntaxKind.ExclamationToken) {
    const inner = guardPolarity(value.operand, senderName, sf, functions, seen);
    return { polarity: inner.polarity === 0 ? 0 : -inner.polarity, windows: inner.windows };
  }
  if (ts.isBinaryExpression(value)) {
    const token = value.operatorToken.kind;
    if ([ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken].includes(token)) {
      const left = guardPolarity(value.left, senderName, sf, functions, seen);
      const right = guardPolarity(value.right, senderName, sf, functions, seen);
      const windows = new Set([...left.windows, ...right.windows]);
      if (left.polarity !== 0 && left.polarity === right.polarity) return { polarity: left.polarity, windows };
      return { polarity: 0, windows };
    }
    if ([ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken].includes(token)) {
      const senderPattern = new RegExp(`^${senderName}\\.sender(?:\\.id)?$`);
      for (const [senderText, windowText] of [[textOf(value.left, sf), textOf(value.right, sf)], [textOf(value.right, sf), textOf(value.left, sf)]]) {
        const content = windowText.match(/^(.+?)\.webContents$/);
        if (senderPattern.test(senderText) && content) {
          const inverse = token === ts.SyntaxKind.ExclamationEqualsEqualsToken || token === ts.SyntaxKind.ExclamationEqualsToken;
          return { polarity: inverse ? 1 : -1, windows: new Set([content[1]]) };
        }
      }
    }
    return { polarity: 0, windows: new Set() };
  }
  if (ts.isCallExpression(value)) {
    const callee = unwrap(value.expression);
    if (!ts.isIdentifier(callee)) return { polarity: 0, windows: new Set() };
    const helper = functions.get(callee.text);
    if (!helper || seen.has(helper)) return { polarity: 0, windows: new Set() };
    const argumentIndex = value.arguments.findIndex((argument) => textOf(argument, sf) === senderName);
    const parameter = argumentIndex >= 0 ? helper.parameters[argumentIndex] : null;
    if (!parameter || !ts.isIdentifier(parameter.name)) return { polarity: 0, windows: new Set() };
    const nestedSeen = new Set([...seen, helper]);
    const outcomes = [];
    const windows = new Set();
    walk(helper.body, (inner) => {
      if (!ts.isReturnStatement(inner) || !inner.expression) return;
      const outcome = guardPolarity(inner.expression, parameter.name.text, sf, functions, nestedSeen);
      outcomes.push(outcome.polarity);
      for (const item of outcome.windows) windows.add(item);
    });
    const polarity = outcomes.length > 0 && outcomes.every((item) => item !== 0 && item === outcomes[0]) ? outcomes[0] : 0;
    return { polarity, windows };
  }
  return { polarity: 0, windows: new Set() };
}

function statementExits(statement) {
  if (!statement) return false;
  if (ts.isReturnStatement(statement) || ts.isThrowStatement(statement)) return true;
  if (ts.isBlock(statement)) return statement.statements.some((item) => ts.isReturnStatement(item) || ts.isThrowStatement(item));
  return false;
}

function mainProbe(channelExports) {
  const mainFile = sourceFile('src/desktop/src/main/index.ts');
  const bindings = importBindings(mainFile, channelExports);
  const functions = collectLocalFunctions(mainFile.sf);
  const candidates = [];
  walk(mainFile.sf, (node) => {
    if (!ts.isCallExpression(node)) return;
    const callee = unwrap(node.expression);
    if (!ts.isPropertyAccessExpression(callee) || callee.name.text !== 'handle') return;
    const receiver = unwrap(callee.expression);
    if (!ts.isIdentifier(receiver) || receiver.text !== 'ipcMain') return;
    if (!isChannelExpression(node.arguments[0], channelExports, bindings, mainFile.sf)) return;
    const handler = resolveHandlerExpression(node.arguments[1], functions);
    if (!handler) return;
    const eventName = handler.parameters[0]?.name && ts.isIdentifier(handler.parameters[0].name) ? handler.parameters[0].name.text : null;
    const overlayCalls = [];
    walk(handler.body, (inner) => {
      if (ts.isCallExpression(inner)) {
        const innerCallee = unwrap(inner.expression);
        if (ts.isPropertyAccessExpression(innerCallee) && innerCallee.name.text === 'setTitleBarOverlay') overlayCalls.push(inner);
      }
    });
    candidates.push({ registration: node, handler, eventName, overlayCalls });
  });
  if (candidates.length === 0) {
    record('B1-static', 'main registers ipcMain.handle for titlebar channel', false, `no ipcMain.handle(${EXPECTED_CHANNEL}, handler) found in ${mainFile.relative}`);
    record('B1-static', 'main handler validates trusted sender before updating current window overlay', false, 'handler registration missing');
    return;
  }
  const selected = candidates.find((item) => item.overlayCalls.length > 0) || candidates[0];
  record('B1-static', 'main registers ipcMain.handle for titlebar channel', true, `${location(mainFile, selected.registration)} ${compact(selected.registration.getText(mainFile.sf)).slice(0, 280)}`);
  if (!selected.eventName) {
    record('B1-static', 'main handler validates trusted sender before updating current window overlay', false, `${location(mainFile, selected.handler)} first handler parameter is not an identifier`);
    return;
  }
  if (selected.overlayCalls.length === 0) {
    record('B1-static', 'main handler validates trusted sender before updating current window overlay', false, `${location(mainFile, selected.handler)} handler never calls setTitleBarOverlay`);
    return;
  }
  const guards = [];
  walk(selected.handler.body, (node) => {
    if (!ts.isIfStatement(node) || !statementExits(node.thenStatement)) return;
    const outcome = guardPolarity(node.expression, selected.eventName, mainFile.sf, functions);
    if (outcome.polarity === 1) guards.push({ statement: node, windows: outcome.windows });
  });

  let accepted = null;
  for (const call of selected.overlayCalls) {
    const callee = unwrap(call.expression);
    const receiver = textOf(callee.expression, mainFile.sf);
    const before = guards.filter((guard) => guard.statement.getStart(mainFile.sf) < call.getStart(mainFile.sf));
    const matching = before.find((guard) => [...guard.windows].some((windowExpression) => receiver === windowExpression || receiver.startsWith(`${windowExpression}.`) || receiver === `get${windowExpression[0]?.toUpperCase() || ''}${windowExpression.slice(1)}()`));
    const senderBound = receiver.includes('fromWebContents(') && receiver.includes(`${selected.eventName}.sender`);
    if (matching || senderBound) {
      accepted = { call, receiver, guard: matching || null, senderBound };
      break;
    }
  }
  const guardDescriptions = guards.map((guard) => `${location(mainFile, guard.statement)} ${compact(guard.statement.getText(mainFile.sf)).slice(0, 220)}`);
  const overlayDescriptions = selected.overlayCalls.map((call) => `${location(mainFile, call)} receiver=${textOf(unwrap(call.expression).expression, mainFile.sf)} args=${compact((call.arguments[0]?.getText(mainFile.sf) || '')).slice(0, 200)}`);
  record('B1-static', 'main handler validates trusted sender before updating current window overlay', Boolean(accepted), accepted ? `overlayCall=${overlayDescriptions.find((item) => item.startsWith(location(mainFile, accepted.call) + ' ')) || overlayDescriptions[0]}; guard=${accepted.guard ? location(mainFile, accepted.guard.statement) + ' ' + compact(accepted.guard.statement.getText(mainFile.sf)).slice(0, 200) : 'BrowserWindow.fromWebContents(event.sender)'}` : `guards=${JSON.stringify(guardDescriptions)} overlayCalls=${JSON.stringify(overlayDescriptions)} event=${selected.eventName}`);
  if (accepted) {
    const argsText = compact(accepted.call.arguments.map((argument) => argument.getText(mainFile.sf)).join(', '));
    const payloadParam = selected.handler.parameters[1];
    const payloadName = payloadParam?.name && ts.isIdentifier(payloadParam.name) ? payloadParam.name.text : null;
    const destructuredPayload = payloadParam?.name && ts.isObjectBindingPattern(payloadParam.name)
      && ['color', 'symbolColor'].every((name) => payloadParam.name.elements.some((element) => (element.propertyName || element.name).getText(mainFile.sf) === name));
    const explicitColors = /\bcolor\s*:/.test(argsText) && /\bsymbolColor\s*:/.test(argsText);
    const forwardsPayload = Boolean(payloadName) && (argsText === payloadName || argsText.startsWith(`${payloadName}.`) || argsText === `{...${payloadName}}`);
    const forwardsDestructured = Boolean(destructuredPayload) && /^\s*\{\s*(?:color\s*,\s*symbolColor|symbolColor\s*,\s*color)\s*\}$/.test(argsText);
    const payloadFlows = explicitColors || forwardsPayload || forwardsDestructured;
    record('B1-static', 'main setTitleBarOverlay receives the theme payload colors', payloadFlows, `${location(mainFile, accepted.call)} ${compact(accepted.call.getText(mainFile.sf)).slice(0, 320)}`);
  } else {
    record('B1-static', 'main setTitleBarOverlay receives the theme payload colors', false, 'no validated overlay call to inspect');
  }
}

function themeStaticProbe(channelExports, bridgeKey) {
  const themeFile = sourceFile('src/ui/src/shared/ui/theme.ts');
  const calls = [];
  walk(themeFile.sf, (node) => {
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && node.expression.name.text === 'setTitleBarTheme') calls.push(node);
  });
  // The executed bridge probe below is the semantic gate. This source check
  // additionally rejects the common wrong literal even if a fallback also
  // calls the real bridge.
  const wrongLiteral = calls.filter((call) => {
    let receiver = unwrap(call.expression.expression);
    if (ts.isPropertyAccessExpression(receiver) && receiver.name.text === 'desktop' && ts.isIdentifier(receiver.expression) && ['window', 'globalThis', 'self'].includes(receiver.expression.text)) return true;
    return /^(?:window|globalThis|self)\s*(?:\.\s*desktop|\[\s*["']desktop["']\s*\])/.test(textOf(receiver, themeFile.sf));
  }).map((call) => `${location(themeFile, call)} ${compact(call.getText(themeFile.sf)).slice(0, 220)}`);
  record('B1-static', 'theme.ts calls optional titlebar bridge on the real key, never literal window.desktop', calls.length > 0 && wrongLiteral.length === 0, `${calls.length ? calls.map((call) => `${location(themeFile, call)} ${compact(call.getText(themeFile.sf)).slice(0, 220)}`).join(' | ') : `no .setTitleBarTheme(...) call in ${themeFile.relative}; expected real bridge key ${JSON.stringify(bridgeKey)}`}${wrongLiteral.length ? `; forbidden literal ${JSON.stringify(wrongLiteral)}` : ''}`);
  info(`static theme call sites=${calls.length}; contract channel exports=${JSON.stringify(channelExports)}`);
}

async function bridgeProbe(contractModule, channelExports, colors) {
  const bridgeKey = exportedValue(contractModule, 'DESKTOP_BRIDGE_KEY');
  record('B1-static', 'shared contract exposes the real preload bridge key', bridgeKey === 'seDesktop', `DESKTOP_BRIDGE_KEY=${JSON.stringify(bridgeKey)}`);
  const loader = createTsLoader();
  const exposed = [];
  const invoked = [];
  let datasetAtInvoke = null;
  let activeRoot = null;
  const electronMock = {
    contextBridge: {
      exposeInMainWorld(key, api) {
        exposed.push({ key, api });
      },
    },
    ipcRenderer: {
      invoke(channel, ...args) {
        invoked.push({ channel, args });
        datasetAtInvoke = activeRoot ? { ...activeRoot.dataset } : null;
        return Promise.resolve(undefined);
      },
      send() { throw new Error('titlebar bridge unexpectedly used ipcRenderer.send instead of invoke'); },
      on() {},
      once() {},
      removeListener() {},
    },
  };
  let preloadModule = null;
  let preloadError = '';
  try {
    preloadModule = loader.load(path.join(repo, 'src', 'desktop', 'src', 'preload', 'index.ts'), { electron: electronMock });
  } catch (error) {
    preloadError = error.stack || error.message;
  }
  const exposure = exposed[0];
  const api = exposure?.api;
  const keys = api && typeof api === 'object' ? Object.keys(api).sort() : [];
  const whitelistShape = exposed.length === 1 && exposure.key === bridgeKey && api && typeof api === 'object'
    && ['getAppInfo', 'pickFolder', 'setTitleBarTheme'].every((key) => typeof api[key] === 'function')
    && keys.every((key) => typeof api[key] === 'function')
    && !keys.some((key) => /ipc|require|process|electron/i.test(key));
  record('B1-static', 'preload contextBridge whitelist exposes callable setTitleBarTheme', whitelistShape, preloadError ? `preload load error: ${preloadError}` : `exposures=${exposed.length} key=${JSON.stringify(exposure?.key)} methods=${JSON.stringify(keys)}`);

  let invocationOk = false;
  let invocationDetail = '';
  if (typeof api?.setTitleBarTheme === 'function') {
    try {
      activeRoot = { dataset: { marker: 'before' }, style: {} };
      await api.setTitleBarTheme({ color: '#123456', symbolColor: '#abcdef' });
      await Promise.resolve();
      invocationOk = invoked.length === 1 && invoked[0].channel === EXPECTED_CHANNEL && sameValue(invoked[0].args, [{ color: '#123456', symbolColor: '#abcdef' }]);
      invocationDetail = `bridge method invoked ipcRenderer; calls=${JSON.stringify(invoked)}`;
    } catch (error) {
      invocationDetail = `bridge method threw: ${error.message}`;
    }
  } else {
    invocationDetail = preloadError || `preload exposed methods ${JSON.stringify(keys)} (no setTitleBarTheme)`;
  }
  record('B1-static', 'preload setTitleBarTheme forwards payload on desktop:titlebar-theme', invocationOk, invocationDetail);

  let themeModule = null;
  let themeLoadError = '';
  try {
    themeModule = loader.load(path.join(repo, 'src/ui/src/shared/ui/theme.ts'));
  } catch (error) {
    themeLoadError = error.stack || error.message;
  }
  const hadWindow = Object.hasOwn(globalThis, 'window');
  const hadDocument = Object.hasOwn(globalThis, 'document');
  const oldWindow = globalThis.window;
  const oldDocument = globalThis.document;
  function makeRoot() {
    return { dataset: {}, style: {} };
  }
  function makeNoBridgeWindow() {
    const listeners = new Map();
    const windowObject = {
      matchMedia() {
        return {
          matches: true,
          addEventListener(type, callback) { listeners.set(type, callback); },
          removeEventListener(type) { listeners.delete(type); },
        };
      },
    };
    return { windowObject, listeners };
  }
  try {
    if (!themeModule || typeof themeModule.applyTheme !== 'function') throw new Error(themeLoadError || 'applyTheme export missing');
    // B2: no window.desktop (and no seDesktop). The browser facade still runs.
    const { windowObject, listeners } = makeNoBridgeWindow();
    globalThis.window = windowObject;
    const root = makeRoot();
    globalThis.document = { documentElement: root };
    let noBridgeError = '';
    try {
      const disposeLight = themeModule.applyTheme('light', root);
      const afterLight = { dataset: { ...root.dataset }, colorScheme: root.style.colorScheme };
      const disposeDark = themeModule.applyTheme('dark', root);
      const afterDark = { dataset: { ...root.dataset }, colorScheme: root.style.colorScheme };
      const disposeSystem = themeModule.applyTheme('system', root);
      const afterSystem = { dataset: { ...root.dataset }, colorScheme: root.style.colorScheme };
      const onChange = listeners.get('change');
      if (typeof onChange === 'function') onChange();
      if (typeof disposeDark === 'function') disposeDark();
      if (typeof disposeSystem === 'function') disposeSystem();
      if (typeof disposeLight === 'function') disposeLight();
      const noBridgeOk = afterLight.dataset.theme === 'light' && afterLight.dataset.themePreference === 'light' && afterLight.colorScheme === 'light'
        && afterDark.dataset.theme === 'dark' && afterDark.dataset.themePreference === 'dark' && afterDark.colorScheme === 'dark'
        && afterSystem.dataset.theme === 'dark' && afterSystem.dataset.themePreference === 'system' && afterSystem.colorScheme === 'dark';
      record('B2-web', 'applyTheme without window.desktop updates dataset silently', noBridgeOk, `light=${JSON.stringify(afterLight)} dark=${JSON.stringify(afterDark)} system(dark media)=${JSON.stringify(afterSystem)} thrown=none`);
    } catch (error) {
      noBridgeError = error.stack || error.message;
      record('B2-web', 'applyTheme without window.desktop updates dataset silently', false, `threw=${noBridgeError}`);
    }

    const realKey = typeof bridgeKey === 'string' ? bridgeKey : 'seDesktop';
    invoked.length = 0;
    datasetAtInvoke = null;
    const bridgeWindow = { ...windowObject, [realKey]: api };
    globalThis.window = bridgeWindow;
    const bridgeRoot = makeRoot();
    activeRoot = bridgeRoot;
    globalThis.document = { documentElement: bridgeRoot };
    let syncError = '';
    try {
      if (typeof api?.setTitleBarTheme !== 'function') throw new Error(`real preload bridge window.${realKey}.setTitleBarTheme is missing`);
      const disposeLight = themeModule.applyTheme('light', bridgeRoot);
      await Promise.resolve();
      const first = invoked[0] ? { channel: invoked[0].channel, payload: invoked[0].args[0], dataset: datasetAtInvoke } : null;
      const disposeDark = themeModule.applyTheme('dark', bridgeRoot);
      await Promise.resolve();
      const second = invoked[1] ? { channel: invoked[1].channel, payload: invoked[1].args[0], dataset: datasetAtInvoke } : null;
      if (typeof disposeDark === 'function') disposeDark();
      if (typeof disposeLight === 'function') disposeLight();
      const expectedLight = { color: colors?.light?.color, symbolColor: colors?.light?.symbolColor };
      const expectedDark = { color: colors?.dark?.color, symbolColor: colors?.dark?.symbolColor };
      const lightOk = first && first.channel === EXPECTED_CHANNEL && sameValue(first.payload, expectedLight) && first.dataset?.theme === 'light';
      const darkOk = second && second.channel === EXPECTED_CHANNEL && sameValue(second.payload, expectedDark) && second.dataset?.theme === 'dark';
      const callsCountOk = invoked.length === 2;
      record('B2-bridge', 'applyTheme light then dark through real preload bridge invokes contract payload after dataset write', Boolean(lightOk && darkOk && callsCountOk), `realKey=window.${realKey} expectedLight=${JSON.stringify(expectedLight)} expectedDark=${JSON.stringify(expectedDark)} invocations=${invoked.length} first=${JSON.stringify(first)} second=${JSON.stringify(second)}`);
    } catch (error) {
      syncError = error.stack || error.message;
      record('B2-bridge', 'applyTheme light then dark through real preload bridge invokes contract payload after dataset write', false, `error=${syncError}; exposedMethods=${JSON.stringify(keys)} invocations=${JSON.stringify(invoked)} datasetTheme=${bridgeRoot.dataset.theme ?? '<unset>'}`);
    }
  } catch (error) {
    const detail = error.stack || error.message;
    if (!checks.some((item) => item.gate === 'B2-web')) record('B2-web', 'applyTheme without window.desktop updates dataset silently', false, `theme module unavailable: ${detail}`);
    if (!checks.some((item) => item.gate === 'B2-bridge')) record('B2-bridge', 'applyTheme light then dark through real preload bridge invokes contract payload after dataset write', false, `theme module unavailable: ${detail}`);
  } finally {
    activeRoot = null;
    if (hadWindow) globalThis.window = oldWindow;
    else delete globalThis.window;
    if (hadDocument) globalThis.document = oldDocument;
    else delete globalThis.document;
  }
}

async function main() {
  let exitCode = 1;
  let result = { mode, checks, notes, artifacts: {} };
  try {
    let contractModule = null;
    let channelExports = [];
    let colors = null;
    if (mode === 'static' || mode === 'bridge') {
      try {
        const staticResult = staticProbe();
        contractModule = staticResult.contractModule;
        channelExports = staticResult.channelExports;
        colors = staticResult.colors;
        result.artifacts.colors = colors || null;
        result.artifacts.channelExports = channelExports;
      } catch (error) {
        record('B1-static', 'shared contract is executable for semantic checks', false, `load error: ${error.stack || error.message}`);
        if (mode === 'bridge') {
          record('B2-web', 'applyTheme without window.desktop updates dataset silently', false, 'contract/theme prerequisite could not be loaded');
          record('B2-bridge', 'applyTheme light then dark through real preload bridge invokes contract payload after dataset write', false, 'contract/preload prerequisite could not be loaded');
        }
      }
      if (mode === 'static') {
        if (contractModule) {
          mainProbe(channelExports);
          const bridgeKey = exportedValue(contractModule, 'DESKTOP_BRIDGE_KEY');
          themeStaticProbe(channelExports, bridgeKey);
        } else {
          record('B1-static', 'main registers ipcMain.handle for titlebar channel', false, 'contract prerequisite unavailable');
          record('B1-static', 'main handler validates trusted sender before updating current window overlay', false, 'contract prerequisite unavailable');
        }
      } else if (contractModule) {
        await bridgeProbe(contractModule, channelExports, colors);
      }
    } else {
      throw new Error(`unknown probe mode ${JSON.stringify(mode)}; expected static or bridge`);
    }
    exitCode = checks.length > 0 && checks.every((item) => item.passed) ? 0 : 1;
  } catch (error) {
    record('probe', 'probe completed without unexpected exception', false, error.stack || error.message);
    exitCode = 1;
  }
  result = { ...result, ok: exitCode === 0, checks, notes };
  fs.mkdirSync(path.dirname(resultPath), { recursive: true });
  fs.writeFileSync(resultPath, `${JSON.stringify(result, null, 2)}\n`, 'utf8');
  console.log(`PROBE_RESULT ${JSON.stringify({ mode, ok: result.ok, passed: checks.filter((item) => item.passed).length, failed: checks.filter((item) => !item.passed).length, result: resultPath })}`);
  process.exitCode = exitCode;
}

await main();
