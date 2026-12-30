import React from "react";
import { render } from "@testing-library/react";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { createPageServer } from "../../server/index";
import { App } from "../app";

export interface RunDir {
  runsDir: string;
  runId: string;
  runDir: string;
  cleanup: () => void;
}

/** 在系统临时目录建立独立 run 根与单个 run 目录；可用于真实 createPageServer。 */
export function createRunDir(prefix = "se-ui-48a-"): RunDir {
  const runsDir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  const runId = "20260101T000000000000Z-uitest";
  const runDir = path.join(runsDir, runId);
  fs.mkdirSync(runDir, { recursive: true });
  return {
    runsDir,
    runId,
    runDir,
    cleanup: () => {
      fs.rmSync(runsDir, { recursive: true, force: true });
    },
  };
}

export function writeJson(filePath: string, value: unknown): void {
  writeText(filePath, `${JSON.stringify(value, null, 2)}\n`);
}

export function writeText(filePath: string, text: string): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, text, "utf8");
}

export interface StartedServer {
  base: string;
  close: () => Promise<void>;
}

/** 用真实 page server 监听 127.0.0.1 随机端口（port: 0），返回 base URL 与关闭函数。 */
export async function startServer(runsDir: string, runId: string): Promise<StartedServer> {
  const app = createPageServer({ runsDir, runId, port: 0 });
  await app.start();
  const address = app.server.address();
  if (address === null || typeof address === "string") {
    throw new Error("page server did not expose a TCP port");
  }
  const base = `http://127.0.0.1:${address.port}`;
  return {
    base,
    close: async () => {
      const server = app.server as unknown as {
        closeAllConnections?: () => void;
      };
      const closing = app.close();
      server.closeAllConnections?.();
      await closing;
    },
  };
}

export interface RenderAppOptions {
  pollIntervalMs?: number;
}

/** 经公共入口 App 渲染；默认 20ms 轮询便于测试快速观察状态变化。 */
export function renderApp(base: string, options: RenderAppOptions = {}) {
  return render(<App apiBase={base} pollIntervalMs={options.pollIntervalMs ?? 20} />);
}

export interface DragPoint {
  clientX: number;
  clientY: number;
}

/** 以合成 MouseEvent 驱动拖拽 / 指针事件（bubbles: true）。 */
export function fireDrag(element: Element, type: string, point: DragPoint): boolean {
  const event = new MouseEvent(type, {
    bubbles: true,
    clientX: point.clientX,
    clientY: point.clientY,
  });
  return element.dispatchEvent(event);
}
