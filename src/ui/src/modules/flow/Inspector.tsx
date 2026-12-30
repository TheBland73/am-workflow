import type { RefObject } from "react";
import type { EvidenceIntent, InspectorLink, InspectorModel } from "./model.ts";

export interface FlowInspectorProps {
  readonly inspector: InspectorModel;
  readonly jumpMessage: string | null;
  readonly asideRef?: RefObject<HTMLElement>;
  readonly onSelect: (id: string) => void;
  readonly onJumpEvidence: (intent: EvidenceIntent) => void;
}

function LinkList({ title, links, empty, onSelect }: {
  readonly title: string;
  readonly links: readonly InspectorLink[];
  readonly empty: string;
  readonly onSelect: (id: string) => void;
}) {
  return (
    <section className="flow-inspector-section">
      <h4>{title}</h4>
      {links.length === 0 ? <p className="flow-muted">{empty}</p> : (
        <div className="flow-link-list">
          {links.map((link) => (
            <button key={link.id} type="button" className="flow-link-button" onClick={() => onSelect(link.id)}>
              <span aria-hidden="true">→</span><code>{link.label}</code>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}

export function FlowInspector({ inspector, jumpMessage, asideRef, onSelect, onJumpEvidence }: FlowInspectorProps) {
  if (inspector.status === "none") {
    return (
      <aside ref={asideRef} tabIndex={-1} className="flow-inspector" aria-label="流程检查器">
        <div className="flow-inspector-empty">
          <span className="flow-kicker">INSPECTOR</span>
          <h3>选择一个流程对象</h3>
          <p>在图或树中选择节点、任务项、票或尝试，查看它的状态、依赖、尝试、审查合并信息与证据入口。</p>
        </div>
      </aside>
    );
  }
  if (inspector.status === "missing") {
    return (
      <aside ref={asideRef} tabIndex={-1} className="flow-inspector" aria-label="流程检查器">
        <div className="flow-inspector-empty flow-inspector-missing" role="status">
          <span className="flow-kicker">INSPECTOR / NOT FOUND</span>
          <h3>未找到节点</h3>
          <p>引用 <code>{inspector.requested}</code> 未在当前运行的节点、任务项、票或尝试中找到。检查器不会静默改选，也不会从旧运行或缓存中借用数据。</p>
        </div>
      </aside>
    );
  }
  return (
    <aside ref={asideRef} tabIndex={-1} className="flow-inspector" aria-label="流程检查器">
      <header className="flow-inspector-head">
        <span className="flow-kicker">INSPECTOR / {inspector.kind?.toUpperCase()}</span>
        <h3 title={inspector.title}>{inspector.title}</h3>
        <div className="flow-inspector-id"><span>{inspector.typeLabel}</span><code>{inspector.id}</code></div>
      </header>
      <dl className="flow-facts">
        <div>
          <dt>权威状态</dt>
          <dd><span className="flow-status-badge" data-known={inspector.statusKnown}>{inspector.statusText}</span></dd>
        </div>
        <div>
          <dt>角色</dt>
          <dd>{inspector.roleText}</dd>
        </div>
        <div>
          <dt>所属任务项</dt>
          <dd>{inspector.taskId === null ? "未关联" : (
            <button type="button" className="flow-inline-link" onClick={() => onSelect(inspector.taskId as string)}>{inspector.taskId}</button>
          )}</dd>
        </div>
        {inspector.kind === "node" && inspector.typeRaw !== null ? (
          <div><dt>类型原文</dt><dd><code>{inspector.typeRaw}</code></dd></div>
        ) : null}
      </dl>
      <LinkList title="依赖" links={inspector.dependencies} empty="未记录依赖。" onSelect={onSelect} />
      <LinkList title="被依赖" links={inspector.dependents} empty="未记录被依赖项。" onSelect={onSelect} />
      <section className="flow-inspector-section">
        <h4>尝试记录</h4>
        {inspector.attemptsMalformed ? <p className="flow-warning-inline">尝试记录格式无法识别；不推断尝试次数。</p> : null}
        {!inspector.attemptsRecorded && !inspector.attemptsMalformed ? <p className="flow-muted">未记录尝试。</p> : null}
        {inspector.attemptsRecorded && inspector.attempts.length === 0 ? <p className="flow-muted">尚无尝试记录。</p> : null}
        {inspector.attempts.length > 0 ? (
          <ol className="flow-attempt-list">
            {inspector.attempts.map((attempt, index) => (
              <li key={index}>
                <strong>尝试 #{attempt.attemptNo ?? "未记录"}</strong>
                <span>{attempt.outcome ?? "结果未记录"}</span>
                <small>
                  {attempt.startedAt ?? "开始时间未记录"} → {attempt.finishedAt ?? "结束时间未记录"}
                </small>
              </li>
            ))}
          </ol>
        ) : null}
      </section>
      <section className="flow-inspector-section">
        <h4>审查 / 合并</h4>
        {inspector.reviewMerge.length === 0 ? <p className="flow-muted">未记录审查或合并信息。</p> : (
          <dl className="flow-review-list">
            {inspector.reviewMerge.map((field) => (
              <div key={field.field}><dt>{field.field}</dt><dd>{field.value}</dd></div>
            ))}
          </dl>
        )}
      </section>
      <section className="flow-inspector-section">
        <h4>允许文件</h4>
        {!inspector.allowedFilesRecorded ? <p className="flow-muted">未记录 allowed_files。</p>
          : inspector.allowedFiles.length === 0 ? <p className="flow-muted">允许文件列表为空。</p>
          : <ul className="flow-file-list">{inspector.allowedFiles.map((file) => <li key={file}><code>{file}</code></li>)}</ul>}
      </section>
      <section className="flow-inspector-section flow-evidence-section">
        <div className="flow-evidence-head">
          <h4>证据与时间线</h4>
          {inspector.timelineIntent !== null ? (
            <button type="button" className="flow-evidence-jump" onClick={() => onJumpEvidence(inspector.timelineIntent as EvidenceIntent)}>
              跳转时间线
            </button>
          ) : null}
        </div>
        {inspector.evidence.length === 0 ? <p className="flow-muted">未记录独立证据项；仍可使用本项时间线入口。</p> : (
          <ul className="flow-evidence-list">
            {inspector.evidence.map((item, index) => (
              <li key={`${item.kind}-${item.ref ?? ""}-${index}`}>
                <span className="flow-evidence-kind">{item.kind}</span>
                <span>{item.label}</span>
                <button type="button" className="flow-inline-link" onClick={() => onJumpEvidence(item.intent)}>
                  查看 {item.kind} 时间线
                </button>
              </li>
            ))}
          </ul>
        )}
        {jumpMessage !== null ? <p className="flow-jump-message" role="status">{jumpMessage}</p> : null}
      </section>
    </aside>
  );
}
