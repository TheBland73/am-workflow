/**
 * Type-only surface for the Node built-ins reached by the existing page server
 * and its test harness. The locked UI dependency set has no Node type package;
 * this file adds no runtime code and does not widen the checked APIs beyond
 * the operations those files use.
 */
interface NodeDirent {
  name: string;
  isFile(): boolean;
  isDirectory(): boolean;
}

interface NodeStat {
  isFile(): boolean;
  isDirectory(): boolean;
  isSymbolicLink(): boolean;
  size: number;
}

interface NodeReadStream extends AsyncIterable<Uint8Array> {
  destroyed: boolean;
  on(event: string, listener: (...args: any[]) => void): this;
  once(event: string, listener: (...args: any[]) => void): this;
  off(event: string, listener: (...args: any[]) => void): this;
  destroy(error?: Error): this;
}

interface NodeFileHandle {
  writeFile(data: string | Uint8Array, encoding?: string): Promise<void>;
  sync(): Promise<void>;
  close(): Promise<void>;
}

interface NodeIncomingMessage extends AsyncIterable<Uint8Array> {
  method?: string;
  url?: string;
  headers: Record<string, string | undefined>;
  on(event: string, listener: (...args: any[]) => void): this;
  destroy(error?: Error): this;
  resume(): void;
}

interface NodeServerResponse {
  destroyed: boolean;
  headersSent: boolean;
  writeHead(status: number, headers?: Record<string, string>): this;
  end(body?: string | Uint8Array): this;
  once(event: string, listener: (...args: any[]) => void): this;
  destroy(error?: Error): this;
}

interface NodeServer {
  address(): { port: number } | string | null;
  listen(...args: any[]): this;
  close(callback?: () => void): this;
  on(event: string, listener: (...args: any[]) => void): this;
  off(event: string, listener: (...args: any[]) => void): this;
  once(event: string, listener: (...args: any[]) => void): this;
  readonly listening: boolean;
  closeAllConnections(): void;
}

interface NodeHash {
  update(data: string | Uint8Array, encoding?: string): this;
  digest(encoding: string): string;
}

declare class Buffer extends Uint8Array {
  static concat(chunks: readonly Uint8Array[], totalLength?: number): Buffer;
  static byteLength(data: string | Uint8Array, encoding?: string): number;
  toString(encoding?: string, start?: number, end?: number): string;
}

declare var process: {
  readonly pid: number;
  readonly argv: string[];
  readonly env: Record<string, string | undefined>;
  exit(code?: number): never;
};

declare namespace NodeJS {
  interface ErrnoException extends Error {
    code?: string;
  }
  type Timeout = any;
}

declare module "node:crypto" {
  export function randomUUID(): string;
  export function createHash(algorithm: string): NodeHash;
  export function randomBytes(size: number): { toString(encoding: string): string };
  export function timingSafeEqual(left: Uint8Array, right: Uint8Array): boolean;
}

declare module "node:fs" {
  export function existsSync(path: string): boolean;
  export function readFileSync(path: string, encoding?: string): any;
  export function readdirSync(path: string, options: { withFileTypes: true }): NodeDirent[];
  export function readdirSync(path: string, options?: string | { withFileTypes?: false }): string[];
  export function writeFileSync(path: string, data: string | Uint8Array, options?: string | object): void;
  export function appendFileSync(path: string, data: string | Uint8Array, options?: string | object): void;
  export function mkdirSync(path: string, options?: object): string | undefined;
  export function mkdtempSync(prefix: string): string;
  export function renameSync(oldPath: string, newPath: string): void;
  export function rmSync(path: string, options?: object): void;
  export function unlinkSync(path: string): void;
  export function createReadStream(path: string): NodeReadStream;
}

declare module "node:fs/promises" {
  export function mkdir(path: string, options?: object): Promise<string | undefined>;
  export function open(path: string, flags: string): Promise<NodeFileHandle>;
  export function readFile(path: string, encoding?: string): Promise<string>;
  export function writeFile(path: string, data: string | Uint8Array, options?: string | object): Promise<void>;
  export function appendFile(path: string, data: string | Uint8Array, options?: string | object): Promise<void>;
  export function mkdtemp(prefix: string): Promise<string>;
  export function rm(path: string, options?: object): Promise<void>;
  export function lstat(path: string): Promise<NodeStat>;
  export function readdir(path: string, options: { withFileTypes: true }): Promise<NodeDirent[]>;
  export function realpath(path: string): Promise<string>;
  export function rename(oldPath: string, newPath: string): Promise<void>;
  export function stat(path: string): Promise<NodeStat>;
  export function unlink(path: string): Promise<void>;
}

declare module "node:http" {
  export type IncomingMessage = NodeIncomingMessage;
  export type ServerResponse = NodeServerResponse;
  export type Server = NodeServer;
  export function createServer(handler: (req: NodeIncomingMessage, res: NodeServerResponse) => void): NodeServer;
}

declare module "node:path" {
  export function basename(path: string, suffix?: string): string;
  export function dirname(path: string): string;
  export function extname(path: string): string;
  export function isAbsolute(path: string): boolean;
  export function join(...paths: string[]): string;
  export function relative(from: string, to: string): string;
  export function resolve(...paths: string[]): string;
  export const sep: string;
}

declare module "node:stream" {
  export function pipeline(source: any, destination: any, callback?: (error?: Error | null) => void): any;
}

declare module "node:url" {
  export function fileURLToPath(url: string | URL): string;
  export function pathToFileURL(path: string): URL;
}

declare module "node:os" {
  export function tmpdir(): string;
}
