import { createReadStream } from 'node:fs';
import { TextDecoder } from 'node:util';

/**
 * A state snapshot written after a long review can be far larger than the
 * bounded JSON files the app normally reads. The home page and run detail
 * only need a few fields from it. Read those fields incrementally so a valid
 * completed state is not downgraded to an unknown one merely because its
 * embedded review evidence is large.
 */

type TokenKind = 'string' | 'number' | 'literal' | 'punctuation';

interface Token {
  readonly kind: TokenKind;
  readonly value: string;
  readonly truncated: boolean;
}

const MAX_TOKEN_TEXT = 64 * 1024;
const PUNCTUATION = new Set(['{', '}', '[', ']', ':', ',']);
const SIMPLE_ESCAPES = new Set(['"', '\\', '/', 'b', 'f', 'n', 'r', 't']);
const HEX = /^[0-9a-fA-F]$/;

function isWhitespace(ch: string): boolean {
  return ch === ' ' || ch === '\n' || ch === '\r' || ch === '\t';
}

function invalidJson(): never {
  throw new Error('invalid JSON');
}

async function* decodedChunks(path: string): AsyncGenerator<string> {
  // The app's minimal Node type shim predates decode()'s streaming option.
  const decoder = new TextDecoder('utf-8') as unknown as {
    decode(input?: Uint8Array, options?: { stream?: boolean }): string;
  };
  let first = true;
  for await (const chunk of createReadStream(path)) {
    let text = decoder.decode(chunk as Buffer, { stream: true });
    if (first && text.length > 0) {
      if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
      first = false;
    }
    if (text.length > 0) yield text;
  }
  let tail = decoder.decode();
  if (first && tail.charCodeAt(0) === 0xfeff) tail = tail.slice(1);
  if (tail.length > 0) yield tail;
}

function parsedWord(raw: string): Token {
  JSON.parse(raw);
  const literal = raw === 'true' || raw === 'false' || raw === 'null';
  return { kind: literal ? 'literal' : 'number', value: raw, truncated: false };
}

async function* tokenizeJson(path: string): AsyncGenerator<Token> {
  let mode: 'normal' | 'string' | 'escape' | 'unicode' | 'word' = 'normal';
  let raw = '';
  let truncated = false;
  let unicodeDigits = 0;

  const retain = (ch: string): void => {
    if (raw.length < MAX_TOKEN_TEXT) raw += ch;
    else truncated = true;
  };

  for await (const text of decodedChunks(path)) {
    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i] as string;
      if (mode === 'string') {
        if (ch === '"') {
          const value = truncated ? raw : JSON.parse(`"${raw}"`) as string;
          yield { kind: 'string', value, truncated };
          mode = 'normal';
          raw = '';
          truncated = false;
        } else if (ch === '\\') {
          retain(ch);
          mode = 'escape';
        } else {
          if (ch < ' ') invalidJson();
          retain(ch);
        }
        continue;
      }
      if (mode === 'escape') {
        retain(ch);
        if (ch === 'u') {
          mode = 'unicode';
          unicodeDigits = 4;
        } else if (SIMPLE_ESCAPES.has(ch)) {
          mode = 'string';
        } else {
          invalidJson();
        }
        continue;
      }
      if (mode === 'unicode') {
        if (!HEX.test(ch)) invalidJson();
        retain(ch);
        unicodeDigits -= 1;
        if (unicodeDigits === 0) mode = 'string';
        continue;
      }
      if (mode === 'word') {
        if (!isWhitespace(ch) && !PUNCTUATION.has(ch)) {
          retain(ch);
          continue;
        }
        if (truncated) invalidJson();
        yield parsedWord(raw);
        mode = 'normal';
        raw = '';
        truncated = false;
        i -= 1;
        continue;
      }
      if (isWhitespace(ch)) continue;
      if (ch === '"') {
        mode = 'string';
        raw = '';
        truncated = false;
      } else if (PUNCTUATION.has(ch)) {
        yield { kind: 'punctuation', value: ch, truncated: false };
      } else {
        mode = 'word';
        raw = '';
        truncated = false;
        retain(ch);
      }
    }
  }

  if (mode === 'string' || mode === 'escape' || mode === 'unicode') invalidJson();
  if (mode === 'word') {
    if (truncated) invalidJson();
    yield parsedWord(raw);
  }
}

class TokenCursor {
  private pending: Token | undefined;
  private finished = false;
  private readonly tokens: AsyncGenerator<Token>;

  constructor(tokens: AsyncGenerator<Token>) {
    this.tokens = tokens;
  }

  async peek(): Promise<Token | undefined> {
    if (this.pending === undefined && !this.finished) {
      const next = await this.tokens.next();
      if (next.done) this.finished = true;
      else this.pending = next.value;
    }
    return this.pending;
  }

  async next(): Promise<Token | undefined> {
    const token = await this.peek();
    this.pending = undefined;
    return token;
  }
}

type Shape =
  | null
  | 'scalar'
  | { readonly fields: Readonly<Record<string, Shape>> }
  | { readonly items: Shape };

const STATUS_ITEM: Shape = { fields: { status: 'scalar' } };
const STATE_SUMMARY_SHAPE: Shape = {
  fields: {
    status: 'scalar',
    seq: 'scalar',
    created_at: 'scalar',
    updated_at: 'scalar',
    project_path: 'scalar',
    tasks: { items: STATUS_ITEM },
    tickets: { items: STATUS_ITEM },
    evaluation: { fields: { status: 'scalar', waiting_human: 'scalar' } },
  },
};

/**
 * Consumes every JSON value (so malformed/truncated files still yield null),
 * while materializing only the paths named by `shape`.
 */
async function parseValue(cursor: TokenCursor, shape: Shape): Promise<unknown> {
  const token = await cursor.next();
  if (token === undefined) return invalidJson();

  if (token.kind === 'punctuation' && token.value === '{') {
    const fields = shape !== null && typeof shape === 'object' && 'fields' in shape ? shape.fields : null;
    const out: Record<string, unknown> | null = fields === null ? null : {};
    let keyToken = await cursor.next();
    if (keyToken === undefined) return invalidJson();
    if (keyToken.kind === 'punctuation' && keyToken.value === '}') return out;
    while (true) {
      if (keyToken.kind !== 'string' || keyToken.truncated) return invalidJson();
      const key = keyToken.value;
      const colon = await cursor.next();
      if (colon === undefined || colon.kind !== 'punctuation' || colon.value !== ':') return invalidJson();
      const selected = fields !== null && Object.prototype.hasOwnProperty.call(fields, key);
      const value = await parseValue(cursor, selected ? fields[key] as Shape : null);
      if (out !== null && selected) out[key] = value;
      const delimiter = await cursor.next();
      if (delimiter === undefined) return invalidJson();
      if (delimiter.kind === 'punctuation' && delimiter.value === '}') return out;
      if (delimiter.kind !== 'punctuation' || delimiter.value !== ',') return invalidJson();
      keyToken = await cursor.next();
      if (keyToken === undefined) return invalidJson();
    }
  }

  if (token.kind === 'punctuation' && token.value === '[') {
    const hasItems = shape !== null && typeof shape === 'object' && 'items' in shape;
    const itemShape = hasItems ? shape.items : null;
    const out: unknown[] | null = hasItems ? [] : null;
    const first = await cursor.peek();
    if (first === undefined) return invalidJson();
    if (first.kind === 'punctuation' && first.value === ']') {
      await cursor.next();
      return out;
    }
    while (true) {
      const value = await parseValue(cursor, itemShape);
      if (out !== null) out.push(value);
      const delimiter = await cursor.next();
      if (delimiter === undefined) return invalidJson();
      if (delimiter.kind === 'punctuation' && delimiter.value === ']') return out;
      if (delimiter.kind !== 'punctuation' || delimiter.value !== ',') return invalidJson();
    }
  }

  if (token.kind === 'punctuation') return invalidJson();
  if (shape !== 'scalar') return undefined;
  if (token.truncated) return invalidJson();
  if (token.kind === 'string') return token.value;
  return JSON.parse(token.value) as unknown;
}

/** Returns only the state fields needed by list/detail metadata, or null if unreadable. */
export async function readRunStateSummary(path: string): Promise<Record<string, unknown> | null> {
  try {
    const cursor = new TokenCursor(tokenizeJson(path));
    const parsed = await parseValue(cursor, STATE_SUMMARY_SHAPE);
    if (await cursor.peek() !== undefined) return null;
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
}
