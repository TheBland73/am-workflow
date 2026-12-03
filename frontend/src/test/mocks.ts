/**
 * 组件级用例的共享打桩层：API 替身 / QueryClient 包装 / 微任务冲刷 / 控制台噪声白名单。
 *
 * 为什么要有这个文件：
 * 1) `vi.mock("../../api/client")` 的工厂会被 vitest **提升**到 import 之前执行，工厂里
 *    只能引用 `vi.hoisted()` 里的东西，引用普通 import 会拿到未初始化的绑定。所以「把
 *    api 替身做成一个 import 进来就能用的常量」这条路是死的——这里只能导出**工厂**
 *    （apiStub）和一份用法注释，由各 spec 自己按 `vi.hoisted` 的姿势落地。
 * 2) 每个 spec 各自 `new QueryClient` 会让 retry / gcTime 慢慢漂移；收敛成 renderWithQuery，
 *    默认「不重试、不进缓存」，用例里的失败就是失败，不会安静地重试三次。
 * 3) antd 在 jsdom 下会打 `Warning: [antd: ...]`，jsdom 还会报 "Not implemented"；这些是
 *    环境噪声，不是被测行为坏了。白名单只放过已知噪声，其余照样让用例红。
 */

import { createElement } from "react";
import type { ReactElement, ReactNode } from "react";
import { act, render } from "@testing-library/react";
import type { RenderOptions, RenderResult } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, vi } from "vitest";

/* ────────────────────────── vi.mock 的用法（照抄） ──────────────────────────
 *
 * A. 需要逐例改返回值（最常用）——hoisted 里只能放字面量，所以先给空对象，再在
 *    beforeEach 里往 `h.api` 上挂 vi.fn()：
 *
 *      const h = vi.hoisted(() => ({ api: {} as Record<string, unknown> }));
 *      vi.mock("../../api/client", () => ({ api: h.api }));
 *
 * B. 只要求「不炸」、返回值无所谓——工厂里动态 import 本模块，绕开提升导致的初始化顺序：
 *
 *      vi.mock("../../api/client", async () => (await import("../test/mocks")).apiStub());
 *
 * C. 纯展示件根本不取数时，什么也不用 mock，直接 renderWithQuery(<X {...props} />)。
 *
 * 注意：`vi.mock` 必须写在 spec 的**顶层**（不能包进函数/条件里），否则不会被提升。
 * ─────────────────────────────────────────────────────────────────────────── */

/** `Record<string, unknown>` 只是入口类型；真正的 api 成员是 vi.fn()，按需 cast 成 Mock。 */
export interface ApiStub {
  api: Record<string, unknown>;
  subscribeRun: (...args: unknown[]) => () => void;
  subscribePlan: (...args: unknown[]) => () => void;
  ApiError: new (status: number, message: string) => Error;
}

/**
 * 深替身节点：任意属性都拿得到一个 vi.fn()，且同一个属性名返回同一个函数
 * （`api.getPlan === api.getPlan`，方便用例对它断言调用）。
 *
 * `then` 特意返回 undefined：否则 `await api.anything` 会把替身当成 thenable，
 * 等待一个永远不 resolve 的「promise」，用例直接挂死。
 * 函数自带的属性（mock / mockResolvedValue / name / length …）原样透传，别被吞掉。
 */
function deepNode(overrides: Record<string, unknown>): unknown {
  const children = new Map<string, unknown>();
  const fn = vi.fn();
  return new Proxy(fn, {
    get(target, prop, receiver) {
      if (typeof prop === "symbol") return Reflect.get(target, prop, receiver);
      if (prop === "then") return undefined;
      if (prop in target) return Reflect.get(target, prop, receiver);
      if (prop in overrides) return overrides[prop];
      if (!children.has(prop)) children.set(prop, deepNode({}));
      return children.get(prop);
    },
  });
}

/**
 * `api/client` 模块的替身工厂。
 *
 * 默认导出 `api`（深替身）+ `subscribeRun` / `subscribePlan`（返回一个空的退订函数，
 * 组件卸载时调用不会炸）+ `ApiError`。overrides 里除这三个固定名字以外的键都当作
 * `api` 的成员覆盖：`apiStub({ getPlan: vi.fn().mockResolvedValue(...) })`。
 */
export function apiStub(overrides: Record<string, unknown> = {}): ApiStub {
  const { api: apiOverrides, subscribeRun, subscribePlan, ApiError, ...methods } = overrides;
  const api = deepNode({
    ...((apiOverrides as Record<string, unknown> | undefined) ?? {}),
    ...methods,
  }) as Record<string, unknown>;

  return {
    api,
    subscribeRun: (subscribeRun as ApiStub["subscribeRun"]) ?? (() => () => {}),
    subscribePlan: (subscribePlan as ApiStub["subscribePlan"]) ?? (() => () => {}),
    ApiError:
      (ApiError as ApiStub["ApiError"]) ??
      (class extends Error {
        status: number;
        constructor(status: number, message: string) {
          super(message);
          this.status = status;
        }
      }),
  };
}

/**
 * 用例专用的 QueryClient：关掉重试（失败立刻暴露）、gcTime 归零（卸载即清缓存，
 * 同一文件里的用例互不串数据）。
 */
export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });
}

/**
 * 带 QueryClientProvider 的 render：组件内部直接 `useQuery` 时不用每个 spec 再抄一遍
 * provider。返回 RTL 的完整结果，外加注入的 client（断言缓存、手动 invalidate 用）。
 */
export function renderWithQuery(
  ui: ReactElement,
  options: Omit<RenderOptions, "wrapper"> & { client?: QueryClient } = {},
): RenderResult & { client: QueryClient } {
  const { client, ...rest } = options;
  const actual = client ?? makeQueryClient();
  const result = render(ui, {
    ...rest,
    wrapper: ({ children }: { children?: ReactNode }) =>
      createElement(QueryClientProvider, { client: actual }, children),
  });
  return { ...result, client: actual };
}

/**
 * 冲掉挂起的微任务与这一轮 React 更新（effect / promise 里的 setState 都落在 act 里）。
 * 多冲两层是因为「await 一次 → 再 await」的链在 React 18 里常见，冲一层容易只看半截。
 */
export async function flush(rounds = 2): Promise<void> {
  await act(async () => {
    for (let index = 0; index < rounds; index += 1) {
      await Promise.resolve();
    }
  });
}

/**
 * 已知的环境噪声：dev 期 antd 的警告、jsdom 没实现的滚动/画布、CSS 解析失败。
 * 只白名单这些**具体前缀**，别用 /warning/i 这类宽匹配——那会把被测代码自己的警告也放过去。
 */
export const CONSOLE_NOISE: readonly RegExp[] = [
  /Warning: \[antd: /,
  /Warning: \[antd-mobile: /,
  /not wrapped in act\(\.\.\.\)/i,
  /Error: Not implemented: window\.scrollTo/,
  /Error: Not implemented: HTMLCanvasElement\.prototype\.getContext/,
  /Could not parse CSS stylesheet/,
];

/** 这条 console.error 是不是可放过的环境噪声（自测里直接断言 true / false）。 */
export function isKnownNoise(message: string): boolean {
  return CONSOLE_NOISE.some((pattern) => pattern.test(message.trim()));
}

const captured: string[] = [];

function formatArgs(args: unknown[]): string {
  return args
    .map((arg) => {
      if (arg instanceof Error) return arg.stack ?? arg.message;
      if (typeof arg === "string") return arg;
      try {
        return JSON.stringify(arg);
      } catch {
        return String(arg);
      }
    })
    .join(" ");
}

/**
 * 接管 console.error 并记录（不打印），返回恢复函数。
 *
 * 为什么不用 `vi.spyOn` 后不管：vitest 的 `restoreMocks: true` 会在用例结束后兜底恢复，
 * 但记录数组是本模块的，必须由 `expectNoConsoleError()` 主动读走并清空，否则会串到下一条用例。
 */
export function captureConsoleError(): () => void {
  const spy = vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
    captured.push(formatArgs(args));
  });
  return () => spy.mockRestore();
}

/**
 * 断言上一条用例里没有出现「白名单之外」的 console.error，并把记录清空。
 * antd / jsdom 的已知噪声放过；真正的 React 警告、组件里手写的 console.error 会让用例红。
 */
export function expectNoConsoleError(): void {
  const unexpected = captured.filter((message) => !isKnownNoise(message));
  captured.length = 0;
  expect(
    unexpected,
    `console.error 出现未列入白名单的输出：\n${unexpected.join("\n")}`,
  ).toEqual([]);
}
