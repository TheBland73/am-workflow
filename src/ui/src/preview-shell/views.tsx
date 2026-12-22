import type { ModuleSurfaceProps } from "../core/registry";
import { Badge, Button } from "../shared/ui";

const RECENT_RUNS = [
  { id: "RUN-024", title: "界面骨架验收", meta: "刚刚 · 12 个步骤", status: "等待确认", tone: "warning" as const, mark: "024" },
  { id: "RUN-023", title: "注册表契约核对", meta: "14 分钟前 · 8 个步骤", status: "已通过", tone: "success" as const, mark: "023" },
  { id: "RUN-022", title: "架构边界检查", meta: "今天 10:32 · 6 个步骤", status: "已归档", tone: "neutral" as const, mark: "022" },
];

/** Development-only business views. None are imported by the production bundle. */
export function RunOverview({ context }: ModuleSurfaceProps) {
  return (
    <div className="demo-view">
      <section className="demo-hero">
        <div className="demo-hero__copy">
          <div className="demo-kicker"><span className="demo-kicker__dot" />RUN CENTER <span>/</span> 运行总览 <span className="demo-kicker__tag">DEV FIXTURE</span></div>
          <h1>把每一次运行，<br /><span>变成可回看的证据。</span></h1>
          <p className="demo-lede">从输入到归档，每一步都有清晰的上下文。现在，把操作放在手边，把判断留给人。</p>
          <div className="demo-actions">
            <Button iconBefore={<span aria-hidden="true">＋</span>} onClick={() => context.notify({ tone: "success", title: "运行草稿已创建", message: "演示运行 RUN-025 已进入准备队列，没有写入真实数据。" })}>新建运行</Button>
            <Button variant="secondary" onClick={() => context.notify({ tone: "info", title: "状态已同步", message: "当前视图是最新状态；这是由模块上下文发出的演示通知。" })}>检查运行状态</Button>
          </div>
          <div className="demo-proof">
            <span><i />本地演示数据</span>
            <span><i />公开入口渲染</span>
            <span><i />按需加载视图</span>
          </div>
        </div>
        <aside className="demo-run-card" aria-label="当前演示运行">
          <div className="demo-run-card__top"><span>RUN-024 / CURRENT</span><span className="demo-run-card__state">等待确认</span></div>
          <div className="demo-run-card__body">
            <span className="demo-run-card__label">运行前检查</span>
            <div className="demo-run-card__score"><strong>07</strong><span>/ 10<br />项证据已就绪</span></div>
            <progress max={10} value={7} aria-label="七项证据已就绪，共十项" />
          </div>
          <div className="demo-run-card__foot"><span>下一步：确认执行范围</span><span className="demo-run-card__arrow" aria-hidden="true">↗</span></div>
        </aside>
      </section>

      <section className="demo-metrics" aria-label="运行摘要">
        <article><span className="demo-mono">COMPLETED / 今日</span><div><strong>12</strong><Badge tone="success">+3</Badge></div><p>较昨日多完成 3 次运行</p></article>
        <article><span className="demo-mono">IN FLIGHT / 此刻</span><div><strong>02</strong><Badge tone="accent">运行中</Badge></div><p>都在等待可用的执行器</p></article>
        <article><span className="demo-mono">ATTENTION / 待处理</span><div><strong>01</strong><Badge tone="warning">待确认</Badge></div><p>需要人工确认执行范围</p></article>
      </section>

      <section className="demo-lower">
        <article className="demo-panel">
          <header className="demo-panel__head"><div><span className="demo-mono">RECENT RUNS</span><h2>最近运行</h2></div><button type="button" className="demo-text-button" onClick={() => context.navigate({ moduleId: "run-center", viewId: "reports" })}>全部报告 <span aria-hidden="true">→</span></button></header>
          <div className="demo-runs">
            {RECENT_RUNS.map((run) => (
              <div className="demo-run-row" key={run.id}>
                <span className="demo-run-row__mark">{run.mark}</span>
                <div className="demo-run-row__copy"><strong>{run.title}</strong><span>{run.id} · {run.meta}</span></div>
                <Badge tone={run.tone}>{run.status}</Badge>
              </div>
            ))}
          </div>
        </article>
        <aside className="demo-note">
          <span className="demo-mono">SHELL CHECKPOINT / 01</span>
          <h2>壳已就绪，<br />等模块入场。</h2>
          <p>左侧导航、顶部命令和右侧检查器，都只依赖宿主传入的上下文。</p>
          <ul>
            <li>分组导航与当前视图同步</li>
            <li>命令由公开注册表派生</li>
            <li>局部失败，不拖垮整个工作台</li>
          </ul>
        </aside>
      </section>
    </div>
  );
}

export function RunReports({ context }: ModuleSurfaceProps) {
  return (
    <div className="demo-view">
      <header className="demo-page-head">
        <div>
          <div className="demo-kicker"><span className="demo-kicker__dot" />RUN CENTER <span>/</span> REPORTS</div>
          <h1>报告档案</h1>
          <p className="demo-lede">每一次运行，都留下可以复查、比较和继续行动的上下文。</p>
        </div>
        <Button variant="secondary" onClick={() => context.navigate({ moduleId: "run-center", viewId: "overview" })}>← 返回运行总览</Button>
      </header>
      <section className="demo-report-grid">
        <article className="demo-feature-card demo-feature-card--accent">
          <span className="demo-mono">LATEST REPORT / 024</span>
          <h2>界面骨架验收</h2>
          <p>七项证据已就绪，三项等待确认。该报告通过命令面板的导航命令打开。</p>
          <div className="demo-feature-card__stats"><div><strong>08</strong><span>步骤</span></div><div><strong>01</strong><span>待确认</span></div><div><strong>14s</strong><span>用时</span></div></div>
          <Button variant="secondary" onClick={() => context.notify({ tone: "info", title: "报告已标记为已读", message: "RUN-024 的演示状态已更新。" })}>标记为已读</Button>
        </article>
        <div className="demo-stack">
          {RECENT_RUNS.slice(1).map((run) => (
            <article className="demo-report-card" key={run.id}>
              <div className="demo-report-card__top"><span className="demo-run-row__mark">{run.mark}</span><Badge tone={run.tone}>{run.status}</Badge></div>
              <h3>{run.title}</h3>
              <p>{run.id} · {run.meta}</p>
              <div className="demo-report-card__foot"><span>证据完整</span><span className="demo-mono">READ ONLY</span></div>
            </article>
          ))}
        </div>
      </section>
      <p className="demo-footnote"><span aria-hidden="true">i</span> 本页是可交互的本地演示视图，只展示应用壳的懒加载、导航和上下文，不代表真实运行数据。</p>
    </div>
  );
}

const CAPABILITIES = [
  { index: "01", title: "分组导航", copy: "运行、资源库、设置按宿主上下文动态形成；当前视图有明确标记。", tag: "NAVIGATION" },
  { index: "02", title: "按需视图", copy: "React.lazy 把重视图留到真正需要时加载，加载失败只发生在一个局部区域。", tag: "LAZY VIEWS" },
  { index: "03", title: "能力裁剪", copy: "同一个注册表，随宿主能力变化呈现不同导航、命令与可访问视图。", tag: "CAPABILITIES" },
  { index: "04", title: "命令面板", copy: "只列出当前可用命令，支持关键词和描述搜索，通过统一上下文执行。", tag: "COMMANDS" },
  { index: "05", title: "通知堆叠", copy: "模块只提交内容与语气；挂载、堆叠、关闭和读屏播报由应用壳负责。", tag: "FEEDBACK" },
  { index: "06", title: "检查器贡献", copy: "可选检查器与当前视图同行，由独立错误边界保护，可随时折叠。", tag: "INSPECTOR" },
];

export function LibraryView({ context }: ModuleSurfaceProps) {
  return (
    <div className="demo-view">
      <header className="demo-page-head">
        <div>
          <div className="demo-kicker"><span className="demo-kicker__dot" />LIBRARY <span>/</span> INTERFACE CAPABILITIES</div>
          <h1>界面能力目录</h1>
          <p className="demo-lede">六种应用壳能力，一套语义主题。组件之间保持边界，协作时保持清晰。</p>
        </div>
        <Button onClick={() => context.notify({ tone: "success", title: "目录已核对", message: "六项应用壳能力均通过公开注册表接入。" })}>核对能力目录</Button>
      </header>
      <section className="demo-capability-grid" aria-label="界面能力">
        {CAPABILITIES.map((capability) => (
          <article key={capability.index} className="demo-capability-card">
            <div className="demo-capability-card__top"><span className="demo-capability-card__index">{capability.index}</span><span className="demo-mono">{capability.tag}</span></div>
            <h2>{capability.title}</h2>
            <p>{capability.copy}</p>
            <span className="demo-capability-card__rule" aria-hidden="true" />
          </article>
        ))}
      </section>
      <aside className="demo-boundary"><span className="demo-mono">DESIGN BOUNDARY</span><p><strong>共享组件不懂业务，应用壳不懂模块内部。</strong>每一次连接都发生在明确的公开入口上，这让新模块可以独立加入，也可以独立回滚。</p></aside>
    </div>
  );
}

export function SettingsView({ context }: ModuleSurfaceProps) {
  const declared = [
    { id: "run:read", label: "运行读取", copy: "允许运行中心及其命令出现在工作台。" },
    { id: "library:read", label: "资源库读取", copy: "允许浏览界面能力目录与组件检查器。" },
    { id: "settings:read", label: "设置读取", copy: "允许查看偏好与当前能力上下文。" },
    { id: "beta:shell", label: "实验能力", copy: "允许加载实验工作台；关闭后视图会停在能力说明。" },
  ];
  return (
    <div className="demo-view">
      <header className="demo-page-head">
        <div>
          <div className="demo-kicker"><span className="demo-kicker__dot" />SETTINGS <span>/</span> PREFERENCES</div>
          <h1>偏好与能力</h1>
          <p className="demo-lede">外观由右上角控制；能力标记可在顶部工具栏逐一开关，变化立即反映到导航、命令和当前视图。</p>
        </div>
      </header>
      <div className="demo-settings-grid">
        <section className="demo-panel demo-settings-card">
          <span className="demo-mono">HOST CAPABILITIES</span>
          <h2>当前能力上下文</h2>
          <div className="demo-settings-list">
            {declared.map((capability) => {
              const active = context.capabilities.has(capability.id);
              return (
                <div className="demo-settings-row" key={capability.id} data-active={active}>
                  <span className="demo-settings-row__dot" aria-hidden="true" />
                  <div><strong>{capability.label}<code>{capability.id}</code></strong><p>{capability.copy}</p></div>
                  <Badge tone={active ? "success" : "neutral"}>{active ? "已激活" : "未激活"}</Badge>
                </div>
              );
            })}
          </div>
        </section>
        <aside className="demo-note demo-note--paper">
          <span className="demo-mono">TRY THE SHELL / 03 STEPS</span>
          <h2>试着手动开关一次。</h2>
          <ol>
            <li><span>1</span>点顶部「实验」关掉 beta:shell，观察导航减少。</li>
            <li><span>2</span>停留在当前页面再关掉它的读取能力，查看禁用说明。</li>
            <li><span>3</span>按 Ctrl K 搜索「说明能力」，从命令面板读取上下文。</li>
          </ol>
          <Button size="sm" variant="secondary" onClick={() => context.notify({ tone: "info", title: "当前能力上下文", message: context.capabilities.active.length > 0 ? `已激活：${context.capabilities.active.join("、")}` : "当前没有激活的能力标记。" })}>读取当前上下文</Button>
        </aside>
      </div>
    </div>
  );
}

export function FlightView({ context }: ModuleSurfaceProps) {
  return (
    <div className="demo-view">
      <section className="demo-flight">
        <div className="demo-flight__mark" aria-hidden="true">β</div>
        <span className="demo-mono">FLIGHT LAB / BETA:SHELL</span>
        <h1>实验工作台<br /><span>已经按需抵达。</span></h1>
        <p>只有宿主激活 <code>beta:shell</code> 时，这个视图才会进入导航、命令列表并被加载。关闭能力，它会立即从可用入口退出。</p>
        <div className="demo-actions">
          <Button onClick={() => context.notify({ tone: "warning", title: "实验回执已发送", message: "你刚刚从实验模块向全壳通知区域发送了一条警告。" })}>发送实验回执</Button>
          <Button variant="secondary" onClick={() => context.navigate({ moduleId: "component-library", viewId: "catalog" })}>查看界面能力目录 →</Button>
        </div>
        <div className="demo-flight__strip"><span><i />LAZY CHUNK</span><span><i />CAPABILITY GATED</span><span><i />INSPECTOR: NONE</span></div>
      </section>
    </div>
  );
}
