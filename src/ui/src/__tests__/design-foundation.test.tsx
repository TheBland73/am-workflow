import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  applyTheme,
  Badge,
  Button,
  Callout,
  EmptyState,
  IconButton,
  ListRow,
  resolveTheme,
  Section,
  systemPrefersDark,
} from "../shared/ui";

const originalMatchMedia = Object.getOwnPropertyDescriptor(window, "matchMedia");

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  document.documentElement.removeAttribute("data-theme");
  document.documentElement.removeAttribute("data-theme-preference");
  document.documentElement.style.removeProperty("color-scheme");
  if (originalMatchMedia) Object.defineProperty(window, "matchMedia", originalMatchMedia);
  else Reflect.deleteProperty(window, "matchMedia");
});

function installMedia(initiallyDark: boolean) {
  let dark = initiallyDark;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const query = {
    get matches() { return dark; },
    media: "(prefers-color-scheme: dark)",
    onchange: null,
    addEventListener: vi.fn((type: string, listener: (event: MediaQueryListEvent) => void) => {
      if (type === "change") listeners.add(listener);
    }),
    removeEventListener: vi.fn((type: string, listener: (event: MediaQueryListEvent) => void) => {
      if (type === "change") listeners.delete(listener);
    }),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(() => true),
  };
  const matchMedia = vi.fn(() => query as unknown as MediaQueryList);
  Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: matchMedia });
  return {
    query,
    matchMedia,
    listeners,
    setDark(next: boolean) {
      dark = next;
      for (const listener of [...listeners]) {
        listener({ matches: next, media: query.media } as MediaQueryListEvent);
      }
    },
  };
}

describe("语义主题", () => {
  it("resolves explicit choices and follows the supplied system preference", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
    expect(systemPrefersDark()).toBe(false);
  });

  it("writes root attributes immediately and follows system changes until disposed", () => {
    const media = installMedia(true);
    const root = document.createElement("div");
    const dispose = applyTheme("system", root);

    expect(media.matchMedia).toHaveBeenCalledWith("(prefers-color-scheme: dark)");
    expect(root.dataset.theme).toBe("dark");
    expect(root.dataset.themePreference).toBe("system");
    expect(root.style.colorScheme).toBe("dark");

    media.setDark(false);
    expect(root.dataset.theme).toBe("light");
    expect(root.style.colorScheme).toBe("light");

    dispose();
    media.setDark(true);
    expect(root.dataset.theme).toBe("light");
    expect(media.listeners.size).toBe(0);
    expect(() => dispose()).not.toThrow();
  });

  it("manual overrides detach the system watcher and stale disposers are harmless", () => {
    const media = installMedia(false);
    const root = document.createElement("div");
    const disposeSystem = applyTheme("system", root);
    expect(media.listeners.size).toBe(1);

    const disposeDark = applyTheme("dark", root);
    expect(media.listeners.size).toBe(0);
    expect(root.dataset.theme).toBe("dark");
    expect(root.dataset.themePreference).toBe("dark");
    expect(root.style.colorScheme).toBe("dark");

    disposeSystem();
    expect(root.dataset.theme).toBe("dark");
    disposeDark();
    const disposeLight = applyTheme("light", root);
    expect(root.dataset.theme).toBe("light");
    expect(root.dataset.themePreference).toBe("light");
    expect(root.style.colorScheme).toBe("light");
    disposeLight();
  });
});

describe("Button 与 IconButton", () => {
  it("renders every button variant and size with a safe native type by default", () => {
    const variants = ["primary", "secondary", "quiet", "danger"] as const;
    const sizes = ["sm", "md", "lg"] as const;
    const { rerender } = render(<Button>保存</Button>);
    const button = screen.getByRole("button", { name: "保存" });
    expect(button).toHaveAttribute("type", "button");
    expect(button).toHaveClass("se-ui-button", "se-ui-button--primary", "se-ui-button--md");

    for (const variant of variants) {
      for (const size of sizes) {
        rerender(<Button variant={variant} size={size}>{variant}</Button>);
        expect(screen.getByRole("button", { name: variant })).toHaveClass(
          `se-ui-button--${variant}`,
          `se-ui-button--${size}`,
        );
      }
    }
  });

  it("activates with pointer and keyboard, but a disabled button never invokes its handler", async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const { rerender } = render(<Button onClick={onClick}>预览</Button>);
    const button = screen.getByRole("button", { name: "预览" });

    await user.tab();
    expect(button).toHaveFocus();
    await user.keyboard("{Enter}");
    await user.click(button);
    expect(onClick).toHaveBeenCalledTimes(2);

    rerender(<Button disabled onClick={onClick}>预览</Button>);
    const disabled = screen.getByRole("button", { name: "预览" });
    expect(disabled).toBeDisabled();
    expect(disabled).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(disabled);
    await user.click(disabled);
    await user.keyboard("{Enter}");
    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it("shows loading feedback and ignores repeated activation while loading", async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const { rerender } = render(<Button onClick={onClick}>保存</Button>);

    await user.click(screen.getByRole("button", { name: "保存" }));
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(<Button loading loadingText="正在保存…" onClick={onClick}>保存</Button>);
    const loading = screen.getByRole("button", { name: "正在保存…" });
    expect(loading).toBeDisabled();
    expect(loading).toHaveAttribute("aria-busy", "true");
    expect(loading).toHaveAttribute("aria-disabled", "true");
    expect(loading).toHaveAttribute("data-loading", "true");
    expect(loading.querySelector(".se-ui-spinner")).toHaveAttribute("aria-hidden", "true");

    fireEvent.click(loading);
    fireEvent.click(loading);
    await user.click(loading);
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(<Button loading onClick={onClick}>保存</Button>);
    expect(screen.getByRole("button", { name: "保存" })).toHaveAttribute("aria-busy", "true");
  });

  it("gives IconButton a readable name, keyboard activation, and the same inactivity guards", async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const icon = <svg data-testid="trash-icon" />;
    const { rerender } = render(<IconButton label="删除草稿" icon={icon} variant="danger" onClick={onClick} />);
    const button = screen.getByRole("button", { name: "删除草稿" });
    expect(button).toHaveAccessibleName("删除草稿");
    expect(button).toHaveClass("se-ui-icon-button--danger");
    expect(screen.getByTestId("trash-icon")).toBeInTheDocument();

    await user.tab();
    expect(button).toHaveFocus();
    await user.keyboard("{Enter}");
    await user.click(button);
    expect(onClick).toHaveBeenCalledTimes(2);

    rerender(<IconButton label="删除草稿" icon={icon} loading onClick={onClick} />);
    const loading = screen.getByRole("button", { name: "删除草稿" });
    expect(loading).toBeDisabled();
    expect(loading).toHaveAttribute("aria-busy", "true");
    expect(loading).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(loading);
    await user.keyboard("{Enter}");
    expect(onClick).toHaveBeenCalledTimes(2);
    expect(loading.querySelector(".se-ui-spinner")).toHaveAttribute("aria-hidden", "true");
  });
});

describe("ListRow", () => {
  it("exposes selection through aria-pressed and renders leading, body, check, and trailing slots", () => {
    const { rerender } = render(
      <ListRow
        title="可访问性审查"
        description="刚刚更新"
        leading={<span data-testid="leading">L</span>}
        trailing={<span data-testid="trailing">T</span>}
      />,
    );
    const row = screen.getByRole("button", { name: /可访问性审查/ });
    expect(row).toHaveAttribute("aria-pressed", "false");
    expect(row).not.toHaveClass("se-ui-list-row--selected");
    expect(screen.getByTestId("leading").parentElement).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByTestId("trailing").parentElement?.parentElement).toBe(row);
    expect(row.querySelector(".se-ui-list-row__check")).toBeNull();

    rerender(
      <ListRow
        title="可访问性审查"
        description="刚刚更新"
        leading={<span data-testid="leading">L</span>}
        trailing={<span data-testid="trailing">T</span>}
        selected
      />,
    );
    expect(row).toHaveAttribute("aria-pressed", "true");
    expect(row).toHaveClass("se-ui-list-row--selected");
    expect(row.querySelector(".se-ui-list-row__check svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("supports pointer and keyboard activation while disabled rows ignore input", async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const { rerender } = render(<ListRow title="主题变量快照" onClick={onClick} />);
    const row = screen.getByRole("button", { name: "主题变量快照" });

    await user.tab();
    expect(row).toHaveFocus();
    await user.keyboard("{Enter}");
    await user.click(row);
    expect(onClick).toHaveBeenCalledTimes(2);

    rerender(<ListRow title="主题变量快照" disabled onClick={onClick} />);
    const disabled = screen.getByRole("button", { name: "主题变量快照" });
    expect(disabled).toBeDisabled();
    fireEvent.click(disabled);
    await user.click(disabled);
    await user.keyboard("{Enter}");
    expect(onClick).toHaveBeenCalledTimes(2);
  });
});

describe("Section", () => {
  it("connects its heading to a named region and exposes description, actions, icon, and variant", () => {
    render(
      <Section
        title="运行队列"
        description="一眼看清当前状态。"
        icon={<span data-testid="section-icon">◆</span>}
        actions={<button type="button">更多</button>}
        variant="translucent"
      >
        <p>内容区域</p>
      </Section>,
    );
    const region = screen.getByRole("region", { name: "运行队列" });
    expect(region).toHaveClass("se-ui-section", "se-ui-section--translucent");
    expect(screen.getByRole("heading", { name: "运行队列", level: 2 })).toBeInTheDocument();
    expect(screen.getByText("一眼看清当前状态。")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "更多" })).toBeInTheDocument();
    expect(screen.getByTestId("section-icon").parentElement).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByText("内容区域").closest(".se-ui-section__content")).toBeInTheDocument();
  });

  it("honors headingLevel and the plain variant", () => {
    render(
      <Section title="分层标题" headingLevel={4} variant="plain">
        正文
      </Section>,
    );
    expect(screen.getByRole("heading", { name: "分层标题", level: 4 })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "分层标题" })).toHaveClass("se-ui-section--plain");
  });
});

describe("Badge", () => {
  it("uses distinct non-color glyphs plus visible text for all five tones", () => {
    const tones = [
      { tone: "neutral", label: "草稿", glyph: "•" },
      { tone: "accent", label: "新建", glyph: "◆" },
      { tone: "success", label: "通过", glyph: "✓" },
      { tone: "warning", label: "等待", glyph: "!" },
      { tone: "danger", label: "失败", glyph: "×" },
    ] as const;
    render(
      <div>
        {tones.map(({ tone, label }) => <Badge key={tone} tone={tone}>{label}</Badge>)}
      </div>,
    );
    for (const { tone, label, glyph } of tones) {
      const badge = screen.getByText(label).closest(".se-ui-badge");
      expect(badge).toHaveAttribute("data-tone", tone);
      const marker = badge?.querySelector(".se-ui-badge__glyph");
      expect(marker).toHaveAttribute("aria-hidden", "true");
      expect(marker).toHaveTextContent(glyph);
    }
  });

  it("accepts a custom decorative icon while keeping the text label", () => {
    render(<Badge tone="success" icon={<span data-testid="custom-badge-icon">★</span>}>已完成</Badge>);
    expect(screen.getByText("已完成")).toBeInTheDocument();
    expect(screen.getByTestId("custom-badge-icon").parentElement).toHaveAttribute("aria-hidden", "true");
  });
});

describe("Callout", () => {
  it("maps every tone to its semantic role and keeps message, title, marker, and optional action separate", async () => {
    const user = userEvent.setup();
    const onAction = vi.fn();
    render(
      <>
        <Callout tone="info" title="提示标题">信息说明</Callout>
        <Callout tone="success" title="成功标题">成功说明</Callout>
        <Callout
          tone="warning"
          title="警告标题"
          action={<Button size="sm" variant="secondary" onClick={onAction}>重试</Button>}
        >
          警告说明
        </Callout>
        <Callout tone="error" title="错误标题">错误说明</Callout>
      </>,
    );

    expect(screen.getByRole("note")).toHaveAttribute("data-tone", "info");
    expect(screen.getByRole("alert")).toHaveAttribute("data-tone", "error");
    const statuses = screen.getAllByRole("status");
    expect(statuses).toHaveLength(2);
    expect(statuses.map((node) => node.getAttribute("data-tone"))).toEqual(["success", "warning"]);
    for (const marker of document.querySelectorAll(".se-ui-callout__marker")) {
      expect(marker).toHaveAttribute("aria-hidden", "true");
      expect(marker.textContent).not.toBe("");
    }
    expect(screen.getByText("警告说明").closest(".se-ui-callout__message")).toBeInTheDocument();
    expect(screen.getByText("警告标题")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(onAction).toHaveBeenCalledTimes(1);
  });
});

describe("EmptyState", () => {
  it("announces its title, explains the empty state, and wires an optional primary action", async () => {
    const user = userEvent.setup();
    const onCreate = vi.fn();
    render(
      <EmptyState
        title="还没有运行记录"
        description="创建第一个运行。"
        compact
        action={<Button onClick={onCreate}>新建运行</Button>}
      />,
    );
    const group = screen.getByRole("group", { name: "还没有运行记录" });
    expect(group).toHaveClass("se-ui-empty--compact");
    expect(screen.getByRole("heading", { name: "还没有运行记录", level: 3 })).toBeInTheDocument();
    expect(screen.getByText("创建第一个运行。")).toBeInTheDocument();
    expect(group.querySelector(".se-ui-empty__art")).toHaveAttribute("aria-hidden", "true");

    const action = screen.getByRole("button", { name: "新建运行" });
    await user.click(action);
    expect(onCreate).toHaveBeenCalledTimes(1);
  });

  it("allows a custom icon, heading level, and no action", () => {
    render(
      <EmptyState
        title="暂无结果"
        icon={<span data-testid="empty-icon">＋</span>}
        headingLevel={2}
      >
        <span>附加说明</span>
      </EmptyState>,
    );
    expect(screen.getByRole("group", { name: "暂无结果" })).not.toHaveClass("se-ui-empty--compact");
    expect(screen.getByRole("heading", { name: "暂无结果", level: 2 })).toBeInTheDocument();
    expect(screen.getByTestId("empty-icon")).toBeInTheDocument();
    expect(screen.getByText("附加说明").closest(".se-ui-empty__extra")).toBeInTheDocument();
  });
});
