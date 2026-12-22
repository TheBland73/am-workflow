import { useState } from "react";
import type { ModuleSurfaceProps } from "../../core/registry";
import { Badge, Button, Callout, Section } from "../../shared/ui";

/** A local-only specimen: its counter lives and dies with this view. */
export default function AlphaView({ context }: ModuleSurfaceProps) {
  const [strokes, setStrokes] = useState(0);

  const recordStroke = () => {
    const next = strokes + 1;
    setStrokes(next);
    context.notify({
      tone: "info",
      title: `示例 Alpha：本地操作 #${next}`,
      message: "只在本视图计数，没有写入文件或发起请求。",
    });
  };

  return (
    <div data-sample-module="sample-alpha" style={{ display: "grid", gap: "var(--se-space-4)", maxWidth: "58rem" }}>
      <Section
        title="示例 Alpha"
        description="一张带计数器的样张，用来确认模块视图只在进入时按需加载。"
        actions={<Badge tone="accent">ALPHA · 01</Badge>}
        variant="surface"
      >
        <div style={{ display: "grid", gap: "var(--se-space-4)" }}>
          <div
            aria-hidden="true"
            style={{
              display: "flex",
              alignItems: "baseline",
              gap: "var(--se-space-3)",
              padding: "var(--se-space-5)",
              borderRadius: "var(--se-radius-md)",
              background: "var(--se-color-accent-soft)",
              border: "1px solid var(--se-color-accent-border)",
            }}
          >
            <span style={{ fontFamily: "var(--se-font-mono)", fontWeight: 700, letterSpacing: "var(--se-tracking-caps)", color: "var(--se-color-accent)" }}>A</span>
            <span style={{ color: "var(--se-color-text)" }}>从注册表出发，在同一外壳里打开第一份样张。</span>
          </div>
          <Callout tone="info" title="没有真实业务">
            本模块只读取宿主提供的上下文。点击按钮会更新本地计数并显示一则通知，新建模块不需要改动应用壳。
          </Callout>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "var(--se-space-3)" }}>
            <Button onClick={recordStroke}>记录一次 Alpha 操作</Button>
            <Button
              variant="secondary"
              onClick={() => context.navigate({ moduleId: "sample-beta", viewId: "sample-beta.home" })}
            >
              前往示例 Beta
            </Button>
            <span role="status" style={{ color: "var(--se-color-text-secondary)", fontVariantNumeric: "tabular-nums" }}>
              本视图本地计数：{strokes}
            </span>
          </div>
        </div>
      </Section>
    </div>
  );
}
