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
  setEncoding(encoding: string): this;
  resume(): this;
  on(event: string, listener: (...args: any[]) => void): this;
  once(event: string, listener: (...args: any[]) => void): this;
  off(event: string, listener: (...args: any[]) => void): this;
  destroy(error?: Error): this;
}

interface NodeWritable {
  write(data: string): boolean;
  end(): void;
}

interface NodeFileHandle {
  writeFile(data: string | Uint8Array, encoding?: string): Promise<void>;
  read(buffer: Uint8Array, offset: number, length: number, position: number): Promise<{ bytesRead: number }>;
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
  static alloc(size: number): Buffer;
  static concat(chunks: readonly Uint8Array[], totalLength?: number): Buffer;
  static byteLength(data: string | Uint8Array, encoding?: string): number;
  static from(value: string | Uint8Array, encoding?: string): Buffer;
  toString(encoding?: string, start?: number, end?: number): string;
}

declare var process: {
  readonly pid: number;
  readonly argv: string[];
  readonly env: NodeJS.ProcessEnv;
  readonly platform: NodeJS.Platform;
  readonly versions: {
    readonly electron?: string;
    readonly chrome?: string;
    readonly node: string;
  };
  cwd(): string;
  kill(pid: number, signal?: NodeJS.Signals | number): boolean;
  exit(code?: number): never;
};

declare namespace NodeJS {
  interface ErrnoException extends Error {
    code?: string;
  }
  type ProcessEnv = Record<string, string | undefined>;
  type Platform = 'aix' | 'android' | 'darwin' | 'freebsd' | 'haiku' | 'linux' | 'openbsd' | 'sunos' | 'win32' | 'cygwin' | 'netbsd';
  type Signals = 'SIGABRT' | 'SIGALRM' | 'SIGBUS' | 'SIGCHLD' | 'SIGCONT' | 'SIGFPE' | 'SIGHUP' | 'SIGILL' | 'SIGINT' | 'SIGKILL' | 'SIGPIPE' | 'SIGPOLL' | 'SIGPROF' | 'SIGPWR' | 'SIGQUIT' | 'SIGSEGV' | 'SIGSTKFLT' | 'SIGSTOP' | 'SIGSYS' | 'SIGTERM' | 'SIGTRAP' | 'SIGTSTP' | 'SIGTTIN' | 'SIGTTOU' | 'SIGURG' | 'SIGUSR1' | 'SIGUSR2' | 'SIGVTALRM' | 'SIGWINCH' | 'SIGXCPU' | 'SIGXFSZ';
  type Timeout = any;
}

declare module "node:crypto" {
  export function randomUUID(): string;
  export function createHash(algorithm: string): NodeHash;
  export function randomBytes(size: number): { toString(encoding: string): string };
  export function timingSafeEqual(left: Uint8Array, right: Uint8Array): boolean;
}

declare module "node:fs" {
  export const constants: { readonly R_OK: number; readonly W_OK: number; readonly X_OK: number };
  export function existsSync(path: string): boolean;
  export function readFileSync(path: string, encoding: string): string;
  export function readFileSync(path: string): any;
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
  export type FileHandle = NodeFileHandle;
  export function mkdir(path: string, options?: object): Promise<string | undefined>;
  export function open(path: string, flags: string, mode?: number): Promise<NodeFileHandle>;
  export function readFile(path: string, encoding?: string): Promise<string>;
  export function writeFile(path: string, data: string | Uint8Array, options?: string | object): Promise<void>;
  export function appendFile(path: string, data: string | Uint8Array, options?: string | object): Promise<void>;
  export function mkdtemp(prefix: string): Promise<string>;
  export function rm(path: string, options?: object): Promise<void>;
  export function lstat(path: string): Promise<NodeStat>;
  export function readdir(path: string, options: { withFileTypes: true }): Promise<NodeDirent[]>;
  export function realpath(path: string): Promise<string>;
  export function rename(oldPath: string, newPath: string): Promise<void>;
  export function link(existingPath: string, newPath: string): Promise<void>;
  export function stat(path: string): Promise<NodeStat>;
  export function access(path: string, mode?: number): Promise<void>;
  export function unlink(path: string): Promise<void>;
}

declare module "node:child_process" {
  export interface ChildProcess {
    readonly pid?: number;
    readonly stdin: NodeWritable | null;
    readonly stdout: NodeReadStream | null;
    readonly stderr: NodeReadStream | null;
    readonly exitCode: number | null;
    kill(signal?: NodeJS.Signals | number): boolean;
    once(event: 'exit', listener: (code: number | null, signal: NodeJS.Signals | null) => void): this;
    once(event: 'close', listener: (code: number | null, signal: NodeJS.Signals | null) => void): this;
    once(event: 'error', listener: (error: Error) => void): this;
  }
  export interface ExecFileOptions {
    cwd?: string;
    env?: NodeJS.ProcessEnv;
    timeout?: number;
    windowsHide?: boolean;
    maxBuffer?: number;
    encoding?: string;
  }
  export interface ExecFileException extends Error {
    code?: number | string | null;
  }
  export function execFile(
    executable: string,
    args: readonly string[],
    options: ExecFileOptions,
    callback: (error: ExecFileException | null, stdout: string, stderr: string) => void,
  ): unknown;
  export interface SpawnOptions {
    cwd?: string;
    env?: NodeJS.ProcessEnv;
    shell?: boolean;
    windowsHide?: boolean;
    detached?: boolean;
    stdio?: readonly ('ignore' | 'pipe' | 'inherit')[];
  }
  export function spawn(command: string, args: readonly string[], options: SpawnOptions): ChildProcess;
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

declare module "node:util" {
  export class TextDecoder {
    constructor(label?: string, options?: { fatal?: boolean; ignoreBOM?: boolean });
    decode(input?: Uint8Array): string;
  }
}

declare module "node:url" {
  export function fileURLToPath(url: string | URL): string;
  export function pathToFileURL(path: string): URL;
}

declare module "node:os" {
  export function tmpdir(): string;
  export function arch(): string;
  export function platform(): NodeJS.Platform;
  export function release(): string;
}

declare module "node:net" {
  export function createServer(listener?: (socket: any) => void): NodeServer;
}
