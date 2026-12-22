import { useState } from "react";
import type { ModuleSurfaceProps } from "../../core/registry";
import { Badge, Button, Callout, Section } from "../../shared/ui";

/** A second local-only specimen with its own state and visual signature. */
export default function BetaView({ context }: ModuleSurfaceProps) {
  const [flipped, setFlipped] = useState(false);

  const flip = () => {
    const next = !flipped;
    setFlipped(next);
    context.notify({
      tone: "success",
      title: "示例 Beta：已切换样张提示",
      message: next ? "当前显示 B 面。" : "当前显示 A 面。",
    });
  };

  return (
    <div data-sample-module="sample-beta" style={{ display: "grid", gap: "var(--se-space-4)", maxWidth: "58rem" }}>
      <Section
        title="示例 Beta"
        description="另一份独立的样张：与 Alpha 没有导入关系，只共享宿主契约。"
        actions={<Badge tone="success">BETA · 02</Badge>}
        variant="surface"
      >
        <div style={{ display: "grid", gap: "var(--se-space-4)" }}>
          <div
            style={{
              display: "grid",
              gap: "var(--se-space-2)",
              padding: "var(--se-space-5)",
              borderRadius: "var(--se-radius-md)",
              background: "var(--se-color-success-soft)",
              border: "1px solid var(--se-color-success-border)",
            }}
          >
            <span style={{ fontFamily: "var(--se-font-mono)", fontWeight: 700, letterSpacing: "var(--se-tracking-caps)", color: "var(--se-color-success)" }}>BETA / {flipped ? "SIDE B" : "SIDE A"}</span>
            <span role="status" style={{ color: "var(--se-color-text)" }}>
              {flipped ? "B 面：换一个角度，扩展路径依然只需清单与模块目录。" : "A 面：这是 Beta 的初始状态，与 Alpha 的计数互不影响。"}
            </span>
          </div>
          <Callout tone="success" title="各自独立">
            Alpha 只显示自己的本地计数；Beta 只切换自己的 A/B 提示。这里不读取文件、不访问网络，也不修改全局状态。
          </Callout>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "var(--se-space-3)" }}>
            <Button variant="secondary" onClick={flip}>切换 Beta 样张提示</Button>
            <span style={{ color: "var(--se-color-text-secondary)" }}>当前面：{flipped ? "B" : "A"}</span>
          </div>
        </div>
      </Section>
    </div>
  );
}
