import type { ModuleSurfaceProps } from "../core/registry";
import { Badge, Button } from "../shared/ui";

/** Development-only inspector contributions. */
export function RunInspector({ context }: ModuleSurfaceProps) {
  const inReports = context.location.viewId === "reports";
  return (
    <div className="demo-inspector">
      <div className="demo-inspector__status">
        <div className="demo-inspector__identity">
          <span className="demo-inspector__avatar">R</span>
          <div><strong>{inReports ? "报告档案" : "运行总览"}</strong><small>run-center / {context.location.viewId}</small></div>
        </div>
        <Badge tone="success">已连接</Badge>
      </div>
      <div className="demo-inspector__trace" aria-hidden="true">
        <span data-state="done" /><i /><span data-state="done" /><i /><span data-state="active" /><i /><span />
      </div>
      <div className="demo-inspector__stages" aria-hidden="true"><span>输入</span><span>分析</span><span>确认</span><span>归档</span></div>
      <dl className="demo-inspector__facts">
        <div><dt>演示运行</dt><dd>RUN-024 / UI 骨架验收</dd></div>
        <div><dt>当前阶段</dt><dd>等待确认</dd></div>
        <div><dt>证据条目</dt><dd>07 条 · 可回看</dd></div>
        <div><dt>能力上下文</dt><dd>{context.capabilities.has("run:read") ? "run:read 已激活" : "run:read 未激活"}</dd></div>
      </dl>
      <div className="demo-inspector__callout">
        <span>WHY IT MATTERS</span>
        <p>检查器与业务画布共享同一份宿主上下文，但独立渲染、独立恢复。</p>
      </div>
      <Button
        size="sm"
        variant="secondary"
        onClick={() => context.notify({ tone: "info", title: "检查器上下文", message: `当前位置：${context.location.moduleId} / ${context.location.viewId}；活跃标记 ${context.capabilities.active.length} 项。` })}
      >
        读取当前上下文
      </Button>
    </div>
  );
}

export function LibraryInspector({ context }: ModuleSurfaceProps) {
  return (
    <div className="demo-inspector">
      <div className="demo-inspector__status">
        <div className="demo-inspector__identity">
          <span className="demo-inspector__avatar demo-inspector__avatar--library">L</span>
          <div><strong>界面能力目录</strong><small>component-library / catalog</small></div>
        </div>
        <Badge tone="accent">共享层</Badge>
      </div>
      <dl className="demo-inspector__facts">
        <div><dt>组件来源</dt><dd>shared/ui 公开入口</dd></div>
        <div><dt>视觉语义</dt><dd>tokens.css · 浅色 / 深色</dd></div>
        <div><dt>命令数量</dt><dd>按需筛选当前可用命令</dd></div>
        <div><dt>能力上下文</dt><dd>{context.capabilities.active.join(" · ") || "未激活"}</dd></div>
      </dl>
      <div className="demo-inspector__callout">
        <span>BOUNDARY</span>
        <p>组件不知道模块的存在；应用壳也不知道业务模块的存在。两边只通过公开契约相遇。</p>
      </div>
      <Button
        size="sm"
        variant="secondary"
        onClick={() => context.notify({ tone: "success", title: "组件边界清晰", message: "应用壳、模块注册表与共享组件通过公开入口协作。" })}
      >
        确认边界
      </Button>
    </div>
  );
}
