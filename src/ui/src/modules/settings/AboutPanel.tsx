import { useCallback, useEffect, useState } from "react";
import type { DesktopBridge } from "../../../../shared/desktop-contract.ts";
import type { DiagnosticsAbout } from "../../../../shared/diagnostics-contract.ts";
import { Badge, Button, Callout } from "../../shared/ui";
import { fetchAbout, fetchDiagnosticsBundle } from "./api";

type ExportResult =
  | { kind: "idle" }
  | { kind: "exporting" }
  | { kind: "saved"; path: string }
  | { kind: "canceled" }
  | { kind: "failed"; reason: string };

function messageOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : "操作没有完成，请重试。";
}

function desktopBridge(): Partial<DesktopBridge> | undefined {
  return (window as unknown as { readonly seDesktop?: Partial<DesktopBridge> }).seDesktop;
}

function channelLabel(channel: string): string {
  if (channel === "production") return "正式构建";
  if (channel === "development") return "开发构建";
  return channel;
}

export function AboutPanel() {
  const [about, setAbout] = useState<DiagnosticsAbout | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [exportResult, setExportResult] = useState<ExportResult>({ kind: "idle" });

  const loadAbout = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      setAbout(await fetchAbout());
    } catch (error) {
      setLoadError(messageOf(error));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadAbout(); }, [loadAbout]);

  const exportBundle = useCallback(async () => {
    if (exportResult.kind === "exporting") return;
    const bridge = desktopBridge();
    if (typeof bridge?.saveDiagnosticBundle !== "function") {
      setExportResult({ kind: "failed", reason: "当前环境没有桌面保存桥，请在桌面应用（Electron）中导出脱敏诊断包。" });
      return;
    }
    setExportResult({ kind: "exporting" });
    try {
      const bundle = await fetchDiagnosticsBundle();
      const result = await bridge.saveDiagnosticBundle(bundle);
      if (result.status === "saved") setExportResult({ kind: "saved", path: result.path });
      else if (result.status === "canceled") setExportResult({ kind: "canceled" });
      else setExportResult({ kind: "failed", reason: result.reason });
    } catch (error) {
      setExportResult({ kind: "failed", reason: messageOf(error) });
    }
  }, [exportResult.kind]);

  const desktop = desktopBridge();

  return (
    <section id="settings-about" className="se-settings__section" aria-labelledby="se-settings-about-title">
      <header className="se-settings__section-head">
        <div>
          <span className="se-settings__eyebrow">ABOUT & DIAGNOSTICS / 03</span>
          <h2 id="se-settings-about-title">关于与诊断</h2>
          <p>这里显示的版本与运行时信息来自当前正在运行的应用，不混用浏览器 User-Agent 推断。诊断包只在本机导出，不会上传。</p>
        </div>
        <div className="se-settings__head-state"><Badge tone="neutral">本机信息</Badge></div>
      </header>

      <div className="se-about-block">
        <h3>应用与运行时</h3>
        {loading ? <p className="se-settings__soft-note" role="status">正在读取应用信息…</p> : null}
        {loadError !== null ? (
          <Callout tone="error" title="未能读取应用信息" action={<Button size="sm" variant="secondary" onClick={() => { void loadAbout(); }}>重试</Button>}>{loadError}</Callout>
        ) : null}
        {about !== null && !loading ? (
          <dl className="se-about-grid">
            <div className="se-about-grid__item se-about-grid__item--wide">
              <dt>应用</dt>
              <dd><strong>{about.name}</strong> <span className="se-about-version">v{about.version}</span></dd>
            </div>
            <div className="se-about-grid__item">
              <dt>构建通道</dt>
              <dd>{channelLabel(about.buildChannel)} <code>{about.buildChannel}</code></dd>
            </div>
            <div className="se-about-grid__item">
              <dt>运行平台</dt>
              <dd><code>{about.platform}</code></dd>
            </div>
            <div className="se-about-grid__item">
              <dt>Electron</dt>
              <dd>{about.runtime.electron !== null ? <code>{about.runtime.electron}</code> : <span className="se-settings__muted">不在 Electron 中（浏览器预览）</span>}</dd>
            </div>
            <div className="se-about-grid__item">
              <dt>Chromium</dt>
              <dd>{about.runtime.chromium !== null ? <code>{about.runtime.chromium}</code> : <span className="se-settings__muted">不在 Electron 中（浏览器预览）</span>}</dd>
            </div>
            <div className="se-about-grid__item">
              <dt>Node.js <span className="se-settings__muted">（本机服务）</span></dt>
              <dd><code>{about.runtime.node}</code></dd>
            </div>
            <div className="se-about-grid__item se-about-grid__item--path">
              <dt>应用数据目录</dt>
              <dd>{about.dataDir !== null ? <code>{about.dataDir}</code> : <span className="se-settings__muted">当前服务未配置应用数据目录</span>}</dd>
            </div>
            <div className="se-about-grid__item se-about-grid__item--path">
              <dt>日志目录</dt>
              <dd>{about.logDir !== null ? <code>{about.logDir}</code> : <span className="se-settings__muted">尚未配置日志目录</span>}</dd>
            </div>
          </dl>
        ) : null}
      </div>

      <div className="se-diagnostics">
        <div className="se-diagnostics__head">
          <div>
            <h3>脱敏诊断包</h3>
            <p>点击后在桌面应用中选择保存位置，由本机原生保存对话框写入一个 JSON 文件。取消对话框不会写入文件；内容不会发送到任何服务器。</p>
          </div>
          <Button variant="primary" loading={exportResult.kind === "exporting"} loadingText="正在生成…" onClick={() => { void exportBundle(); }}>
            导出脱敏诊断包
          </Button>
        </div>

        <div className="se-diagnostics__policy">
          <div>
            <h4><Badge tone="success">仅包含</Badge></h4>
            <ul>
              <li>应用名称、版本、构建通道与平台</li>
              <li>Electron、Chromium、Node.js 与桌面端自报的运行时版本</li>
              <li>应用数据目录与日志目录（用户名已替换）</li>
              <li>环境检查摘要、能力启用状态</li>
              <li>最近最多 20 条错误摘要（已脱敏并截断）</li>
            </ul>
          </div>
          <div>
            <h4><Badge tone="neutral">不会包含</Badge></h4>
            <ul>
              <li>API 密钥、令牌、密码或任何环境变量的值</li>
              <li>完整配置文件内容或模型凭证</li>
              <li>运行记录、任务内容、输入文本或提示词</li>
              <li>对话历史和浏览内容</li>
              <li>任何自动上传行为</li>
            </ul>
          </div>
        </div>
        {desktop?.saveDiagnosticBundle === undefined ? (
          <p className="se-settings__soft-note">当前是浏览器预览环境，没有桌面保存桥；导出按钮会在点击后说明原因，不会下载或伪造文件。请在 Electron 桌面应用中导出。</p>
        ) : null}

        {exportResult.kind === "saved" ? (
          <Callout tone="success" title="诊断包已导出">
            <span>已保存到：</span><code className="se-diagnostics__path">{exportResult.path}</code>
            <span> 文件仅包含上方列出的脱敏字段。</span>
          </Callout>
        ) : null}
        {exportResult.kind === "canceled" ? <Callout tone="info" title="已取消导出">没有写入任何文件。</Callout> : null}
        {exportResult.kind === "failed" ? <Callout tone="error" title="导出失败">{exportResult.reason}</Callout> : null}
      </div>
    </section>
  );
}
