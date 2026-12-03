/**
 * `test/mocks.ts` 的自测：这个模块是后面所有组件用例的地基，地基坏了要在这里先红。
 * 只断言「注入 / 冲刷 / 替身 / 噪声白名单」四件事，不牵扯任何业务组件。
 */

import { useEffect, useState } from "react";
import { screen } from "@testing-library/react";
import { QueryClient, useQueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import {
  apiStub,
  captureConsoleError,
  expectNoConsoleError,
  flush,
  isKnownNoise,
  makeQueryClient,
  renderWithQuery,
} from "./mocks";

/** 把组件里拿到的 client 记下来，用来断言注入的是不是同一个实例。 */
function ClientProbe({ seen }: { seen: QueryClient[] }) {
  seen.push(useQueryClient());
  return <span>probe</span>;
}

describe("renderWithQuery", () => {
  it("把同一个 client 注入组件树，默认不重试也不留缓存", () => {
    const seen: QueryClient[] = [];
    const { client } = renderWithQuery(<ClientProbe seen={seen} />);

    expect(seen).toHaveLength(1);
    expect(seen[0]).toBe(client);
    // 重试会让「失败」在用例里变成三次尝试后的失败，噪声大、定位慢；gcTime:0 避免同文件用例串数据。
    expect(client.getDefaultOptions().queries?.retry).toBe(false);
    expect(client.getDefaultOptions().queries?.gcTime).toBe(0);
    expect(client.getDefaultOptions().mutations?.retry).toBe(false);
  });

  it("传入 client 时原样使用，不再另建", () => {
    const mine = makeQueryClient();
    const seen: QueryClient[] = [];
    const { client } = renderWithQuery(<ClientProbe seen={seen} />, { client: mine });

    expect(client).toBe(mine);
    expect(seen[0]).toBe(mine);
  });
});

describe("flush", () => {
  it("把挂起的微任务跑完，之后才能看到副作用", async () => {
    let ticked = false;
    void Promise.resolve().then(() => {
      ticked = true;
    });
    expect(ticked).toBe(false);

    await flush();

    expect(ticked).toBe(true);
  });

  it("多级 then 链也能冲干净（rounds 可调）", async () => {
    const order: string[] = [];
    void Promise.resolve()
      .then(() => order.push("第一层"))
      .then(() => order.push("第二层"))
      .then(() => order.push("第三层"));
    expect(order).toEqual([]);

    await flush(4);

    expect(order).toEqual(["第一层", "第二层", "第三层"]);
  });

  it("effect 里排的异步 setState 会落到 DOM 上", async () => {
    function Probe() {
      const [text, setText] = useState("未就绪");
      useEffect(() => {
        void Promise.resolve().then(() => setText("就绪"));
      }, []);
      return <b>{text}</b>;
    }

    renderWithQuery(<Probe />);
    expect(screen.getByText("未就绪")).toBeInTheDocument();

    await flush();

    expect(screen.getByText("就绪")).toBeInTheDocument();
  });
});

describe("apiStub", () => {
  it("深替身：同键返回同一函数、异键互不相等、then 不是 thenable", () => {
    const { api } = apiStub();
    // 逐例挂返回值时靠的是「同一个键始终是同一个 mock」，这里先把这个前提钉住。
    expect(api.listPlans).toBe(api.listPlans);
    expect(api.listPlans).not.toBe(api.getTasks);
    expect(typeof (api.getPlan as { mock?: unknown }).mock).toBe("object");
    // 少了这一条，`await api.anything` 会把替身当 thenable，用例直接挂死而不是报错。
    expect(api.then).toBeUndefined();
  });

  it("overrides 直接顶掉默认成员，三个固定导出各就各位", () => {
    const stub = apiStub({
      getPlan: () => "自定义计划",
      subscribeRun: () => () => {},
    });

    expect((stub.api.getPlan as () => string)()).toBe("自定义计划");
    // 默认退订函数要能安全调用，否则组件卸载就会炸在 cleanup 里。
    expect(stub.subscribeRun()).toBeTypeOf("function");
    expect(stub.subscribePlan("plan:1", () => {})).toBeTypeOf("function");

    const error = new stub.ApiError(404, "计划不存在");
    expect(error).toBeInstanceOf(Error);
    expect(error.message).toBe("计划不存在");
    expect((error as Error & { status: number }).status).toBe(404);
  });
});

describe("console 噪声白名单", () => {
  it("已知噪声返回 true，未知输出返回 false", () => {
    expect(isKnownNoise("Warning: [antd: Alert] `message` is deprecated.")).toBe(true);
    expect(isKnownNoise("Error: Not implemented: window.scrollTo")).toBe(true);
    // 这两种必须放过：React 的 key 警告、组件自己打的错误，都是真问题。
    expect(isKnownNoise('Warning: Each child in a list should have a unique "key" prop.')).toBe(false);
    expect(isKnownNoise("组会接口挂了")).toBe(false);
  });

  it("captureConsoleError 之后，噪声不抛、真错误让断言失败并清空缓冲", () => {
    const restore = captureConsoleError();
    try {
      console.error("Warning: [antd: message] 这是 antd 的开发期警告");
      expectNoConsoleError();

      console.error("Error: 组会接口挂了");
      expect(() => expectNoConsoleError()).toThrow(/未列入白名单/);
    } finally {
      restore();
    }
  });
});
