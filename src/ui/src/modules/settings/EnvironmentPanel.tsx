import { useCallback, useEffect, useState } from "react";
import type { EnvironmentCheck, EnvironmentSnapshot } from "../../../../shared/environment-contract.ts";
import { UNCHECKED_ENVIRONMENT } from "../../../../shared/environment-contract.ts";
import { Badge, Button, Callout, EmptyState } from "../../shared/ui";
import type { BadgeTone } from "../../shared/ui";
import { CAPABILITIES_CHANGED_EVENT, fetchEnvironment, startEnvironmentCheck } from "./api";

const GROUP_TITLES: Record<EnvironmentCheck["group"], { title: string; caption: string }> = {
  required: { title: "运行必备项", caption: "缺少或不可用会阻塞启动新运行" },
  optional: { title: "可选工具", caption: "影响部分工作流，但不会单独阻塞工作台" },
  credentials: { title: "模型凭证", caption: "只检查是否已配置，从不读取或显示密钥内容" },
};
const GROUP_ORDER: readonly EnvironmentCheck["group"][] = ["required", "optional", "credentials"];
const CHECK_TONE: Record<EnvironmentCheck["status"], BadgeTone> = { ready: "success", warning: "warning", fail: "danger", unknown: "neutral" };
const CHECK_LABEL: Record<EnvironmentCheck["status"], string> = { ready: "就绪", warning: "需留意", fail: "不可用", unknown: "未知" };

function messageOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : "无法读取环境检查结果。";
}

function formatTime(value: string | null): string {
  if (value === null) return "尚未检查";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN", { hour12: false });
}

function readinessView(snapshot: EnvironmentSnapshot): { tone: BadgeTone; badge: string; title: string; description: string } {
  if (snapshot.state === "unchecked") {
    return { tone: "neutral", badge: "尚未检查", title: "还没有检查这台电脑", description: "运行环境尚未探测。这里不会把未检查的项目显示为就绪；点击“开始检查”读取真实状态。" };
  }
  if (snapshot.state === "checking" || snapshot.readiness === "checking") {
    return { tone: "accent", badge: "检查中", title: "正在读取真实环境信息", description: "正在检查本机运行时、项目目录、回环端口与模型凭证。只做只读探测，不安装工具，也不修改配置。" };
  }
  switch (snapshot.readiness) {
    case "ready": return { tone: "success", badge: "就绪", title: "运行环境已就绪", description: "所有必备项都已就绪，可以在本机启动新的运行。" };
    case "warning": return { tone: "warning", badge: "有提醒", title: "可以继续，但有需要留意的项目", description: "必备项检查已完成，部分可选能力或模型凭证尚未就绪。请查看下方每项的说明。" };
    case "blocked": return { tone: "danger", badge: "存在阻塞项", title: "当前有必备项不可用", description: "请先处理下方标记为“不可用”的必备项，再重新检查。工作台仍可查看已有运行。" };
    case "unknown": return { tone: "neutral", badge: "结果未知", title: "仍有项目无法确认", description: "部分探测没有得出结论。请查看标记为未知的项目并重新检查；未知不会被当作就绪。" };
    default: return { tone: "neutral", badge: "尚未检查", title: "还没有检查这台电脑", description: "点击“开始检查”读取真实状态。" };
  }
}

function CheckRow({ check }: { check: EnvironmentCheck }) {
  const tone = CHECK_TONE[check.status];
  return (
    <li className="se-env-check" data-status={check.status}>
      <span className="se-env-check__mark" data-tone={tone} aria-hidden="true">{check.status === "ready" ? "✓" : check.status === "fail" ? "×" : check.status === "warning" ? "!" : "?"}</span>
      <div className="se-env-check__body">
        <div className="se-env-check__title">
          <strong>{check.label}</strong>
          <Badge tone={tone}>{CHECK_LABEL[check.status]}</Badge>
          {check.required ? <span className="se-env-check__req">必备</span> : null}
        </div>
        <p className="se-env-check__summary">{check.summary}</p>
        {check.detail ? <p className="se-env-check__detail">{check.detail}</p> : null}
        <dl className="se-env-check__meta">
          {check.version !== null ? <div><dt>版本</dt><dd>{check.version}</dd></div> : null}
          {check.location !== null ? <div><dt>位置</dt><dd><code>{check.location}</code></dd></div> : null}
          <div><dt>检查时间</dt><dd>{formatTime(check.checkedAt)}</dd></div>
        </dl>
        {check.hint !== null ? <p className="se-env-check__hint"><span>下一步</span>{check.hint}</p> : null}
      </div>
    </li>
  );
}

export function EnvironmentPanel() {
  const [snapshot, setSnapshot] = useState<EnvironmentSnapshot>(UNCHECKED_ENVIRONMENT);
  const [loadingInitial, setLoadingInitial] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  const refresh = useCallback(async () => {
    setActionError(null);
    try {
      const next = await fetchEnvironment();
      setSnapshot(next);
    } catch (error) {
      setActionError(messageOf(error));
    } finally {
      setLoadingInitial(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    if (snapshot.state !== "checking") return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const tick = async (): Promise<void> => {
      try {
        const next = await fetchEnvironment();
        if (!active) return;
        setSnapshot(next);
        if (next.state === "checking") {
          timer = setTimeout(() => { void tick(); }, 350);
        } else {
          window.dispatchEvent(new CustomEvent(CAPABILITIES_CHANGED_EVENT));
        }
      } catch (error) {
        if (!active) return;
        setActionError(`${messageOf(error)} 本次检查结果没有取回，请重新检查。`);
        setSnapshot((previous) => previous.state === "checking"
          ? Object.freeze({ ...previous, state: "checked", readiness: "unknown", checkedAt: new Date().toISOString() })
          : previous);
        window.dispatchEvent(new CustomEvent(CAPABILITIES_CHANGED_EVENT));
      }
    };
    timer = setTimeout(() => { void tick(); }, 300);
    return () => { active = false; if (timer !== null) clearTimeout(timer); };
  }, [snapshot.state, snapshot.startedAt]);

  const startCheck = useCallback(async () => {
    if (starting || snapshot.state === "checking") return;
    setStarting(true);
    setActionError(null);
    try {
      const next = await startEnvironmentCheck();
      setSnapshot(next);
      // A fast service may already have completed the check in the POST response.
      if (next.state !== "checking") window.dispatchEvent(new CustomEvent(CAPABILITIES_CHANGED_EVENT));
    } catch (error) {
      setActionError(messageOf(error));
    } finally {
      setStarting(false);
    }
  }, [snapshot.state, starting]);

  const view = readinessView(snapshot);
  const checking = snapshot.state === "checking" || starting;
  const checkedAt = snapshot.state === "checked" ? snapshot.checkedAt : null;
  const visibleChecks = snapshot.checks;

  return (
    <section id="settings-environment" className="se-settings__section" aria-labelledby="se-settings-environment-title">
      <header className="se-settings__section-head">
        <div>
          <span className="se-settings__eyebrow">ENVIRONMENT / 02</span>
          <h2 id="se-settings-environment-title">环境检查</h2>
          <p>在这台电脑上执行真实的只读探测。检查期间不显示上一次的结果，重复点击不会启动第二次检查。</p>
        </div>
        <div className="se-settings__head-state">
          <Button variant="primary" size="sm" loading={checking} loadingText="正在检查…" disabled={loadingInitial || checking} onClick={() => { void startCheck(); }}>
            {snapshot.state === "unchecked" ? "开始检查" : "重新检查"}
          </Button>
        </div>
      </header>

      {actionError !== null ? (
        <Callout tone="error" title="环境检查没有完成" action={<Button size="sm" variant="secondary" onClick={() => { void refresh(); }}>重新读取状态</Button>}>
          {actionError}
        </Callout>
      ) : null}

      <div className="se-env-summary" data-tone={view.tone} aria-live="polite">
        <span className="se-env-summary__glyph" aria-hidden="true">{snapshot.state === "checking" ? <span className="se-settings__spinner" /> : view.tone === "success" ? "✓" : view.tone === "danger" ? "×" : view.tone === "warning" ? "!" : "i"}</span>
        <div className="se-env-summary__text">
          <div className="se-env-summary__title"><h3>{view.title}</h3><Badge tone={view.tone}>{view.badge}</Badge></div>
          <p>{view.description}</p>
          <small>{snapshot.state === "checking" ? `开始于 ${formatTime(snapshot.startedAt)}` : checkedAt !== null ? `最近检查：${formatTime(checkedAt)}${snapshot.durationMs !== null ? ` · 用时 ${snapshot.durationMs} 毫秒` : ""}` : "结果将在这里汇总，并按必备项、可选工具和模型凭证分组显示。"}</small>
        </div>
      </div>

      {snapshot.state === "unchecked" && actionError === null ? (
        <EmptyState compact title="等待第一次检查" description="点击右上角“开始检查”，读取 Python、项目目录权限、本地端口、Git、uv 与模型凭证的真实状态。">
          <p className="se-settings__soft-note">阶段 3 才会提供内置工具安装向导；这里只给出下一步提示，不提供安装按钮。</p>
        </EmptyState>
      ) : null}

      {snapshot.state === "checking" ? (
        <div className="se-env-checking" role="status" aria-live="polite">
          <span className="se-settings__spinner" aria-hidden="true" />
          <div><strong>正在检查真实环境…</strong><span>单个探测超时后会标为“未知”，不会被当作通过。</span></div>
        </div>
      ) : null}

      {snapshot.state === "checked" ? (
        visibleChecks.length === 0 ? (
          <Callout tone="warning" title="没有取得任何检查结果">本次检查未返回可显示的项目，请重新检查。</Callout>
        ) : (
          <div className="se-env-groups">
            {GROUP_ORDER.map((group) => {
              const checks = visibleChecks.filter((check) => check.group === group);
              if (checks.length === 0) return null;
              const titleId = `se-env-group-${group}`;
              return (
                <section key={group} className="se-env-group" aria-labelledby={titleId}>
                  <header>
                    <div><h3 id={titleId}>{GROUP_TITLES[group].title}</h3><p>{GROUP_TITLES[group].caption}</p></div>
                    <span className="se-env-group__count">{checks.length} 项</span>
                  </header>
                  <ul className="se-env-checks" role="list">
                    {checks.map((check) => <CheckRow key={check.id} check={check} />)}
                  </ul>
                </section>
              );
            })}
          </div>
        )
      ) : null}
    </section>
  );
}
