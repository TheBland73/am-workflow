import { useEffect, useRef, useState } from 'react';
import type { PreflightCheck, PreflightResult, StartRunRequest } from '../../../../shared/app-contract.ts';
import type { ResumeExistingResult, SupervisionRecord, SupervisorSnapshot } from '../../../../shared/supervisor-contract.ts';
import { BrandMark } from '../../shell/BrandMark.tsx';
import { AppApiError } from '../../shell/preferences.tsx';
import {
  IDEA_MAX_LENGTH,
  createStartApi,
  newIdempotencyKey,
  readRecentProjects,
  rememberRecentProject,
  type RecentProject,
  type StartApi,
} from './api.ts';
import './start.css';

export interface StartViewContext {
  readonly registerLeaveGuard?: (guard: (() => boolean) | null) => void;
}

export interface StartWizardProps {
  readonly context?: StartViewContext;
  readonly api?: StartApi;
  readonly navigateToRun?: (runId: string) => void;
  readonly pollIntervalMs?: number;
}

type ConfirmState =
  | { readonly kind: 'start'; readonly key: string; readonly projectPath: string; readonly idea: string }
  | { readonly kind: 'resume'; readonly runId: string };

interface ConfirmError {
  readonly message: string;
  readonly uncertain: boolean;
}

type LaunchStateKind = 'polling' | 'missing' | 'auth-error' | 'unconfirmed';
interface LaunchState {
  readonly record: SupervisionRecord;
  readonly state: LaunchStateKind;
  readonly error: string | null;
}

const CATEGORY_LABEL: Record<PreflightCheck['category'], string> = {
  project: '项目',
  config: '配置',
  runtime: '运行环境',
  tools: '工具',
  output: '输出目录',
  supervisor: '运行层',
};

const LEVEL_LABEL: Record<PreflightCheck['level'], string> = {
  pass: '通过',
  warn: '注意',
  block: '阻塞',
};

function describeError(error: unknown): string {
  if (error instanceof AppApiError || error instanceof Error) return error.message;
  return '遇到了没有说明原因的错误，请重试。';
}

function isUncertain(error: unknown): boolean {
  return error instanceof AppApiError && error.status === 0;
}

function formatTime(value: string | null): string {
  if (value === null) return '时间未知';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false });
}

function defaultNavigateToRun(runId: string): void {
  window.location.assign(`/runs/${encodeURIComponent(runId)}`);
}

function hasDesktopFolderPicker(): boolean {
  const bridge = (window as unknown as { readonly seDesktop?: { pickFolder?: unknown } }).seDesktop;
  return typeof bridge?.pickFolder === 'function';
}

export function StartWizard({
  context,
  api: suppliedApi,
  navigateToRun = defaultNavigateToRun,
  pollIntervalMs = 1000,
}: StartWizardProps) {
  const apiRef = useRef<StartApi | null>(null);
  if (apiRef.current === null) apiRef.current = suppliedApi ?? createStartApi();
  const api = apiRef.current;
  const registerLeaveGuard = context?.registerLeaveGuard;

  const [project, setProject] = useState('');
  const [idea, setIdea] = useState('');
  const [recent, setRecent] = useState<RecentProject[]>(() => readRecentProjects());
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<PreflightResult | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [pickError, setPickError] = useState<string | null>(null);

  const [supervisor, setSupervisor] = useState<SupervisorSnapshot | null>(null);
  const [supervisorLoading, setSupervisorLoading] = useState(true);
  const [supervisorError, setSupervisorError] = useState<string | null>(null);

  const [confirm, setConfirm] = useState<ConfirmState | null>(null);
  const [confirmError, setConfirmError] = useState<ConfirmError | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [launch, setLaunch] = useState<LaunchState | null>(null);
  const [pollingId, setPollingId] = useState<string | null>(null);
  const [pollNonce, setPollNonce] = useState(0);

  const checkSequence = useRef(0);
  const refreshSequence = useRef(0);
  const submitLock = useRef(false);
  const navigated = useRef(false);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);

  const dirty = confirm !== null || project.trim() !== '' || idea.trim() !== '';
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  async function refreshSupervisor(): Promise<void> {
    const sequence = ++refreshSequence.current;
    setSupervisorLoading(true);
    setSupervisorError(null);
    try {
      const snapshot = await api.supervisor();
      if (sequence !== refreshSequence.current) return;
      setSupervisor(snapshot);
    } catch (error) {
      if (sequence !== refreshSequence.current) return;
      setSupervisorError(describeError(error));
    } finally {
      if (sequence === refreshSequence.current) setSupervisorLoading(false);
    }
  }

  useEffect(() => {
    void refreshSupervisor();
    // The API instance is stable for the lifetime of this view.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent): void => {
      if (navigated.current || !dirtyRef.current) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, []);

  useEffect(() => {
    if (!registerLeaveGuard) return undefined;
    registerLeaveGuard(() => {
      if (navigated.current || !dirtyRef.current) return true;
      return window.confirm('离开此页后，未提交的输入和确认进度将不会保留。确定离开吗？');
    });
    return () => registerLeaveGuard(null);
  }, [registerLeaveGuard]);

  useEffect(() => {
    if (confirm === null) return undefined;
    dialogRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape' && !submitting) {
        setConfirm(null);
        setConfirmError(null);
        return;
      }
      if (event.key === 'Tab') {
        const dialog = dialogRef.current;
        if (dialog === null) return;
        const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ));
        event.preventDefault();
        if (focusable.length === 0) {
          dialog.focus();
        } else if (event.shiftKey) {
          const index = focusable.indexOf(document.activeElement as HTMLElement);
          focusable[index <= 0 ? focusable.length - 1 : index - 1]?.focus();
        } else {
          const index = focusable.indexOf(document.activeElement as HTMLElement);
          focusable[index < 0 || index === focusable.length - 1 ? 0 : index + 1]?.focus();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [confirm, submitting]);

  useEffect(() => {
    if (confirm !== null) return;
    const returnTo = returnFocusRef.current;
    returnFocusRef.current = null;
    returnTo?.focus();
  }, [confirm]);

  function changeProject(next: string): void {
    checkSequence.current += 1;
    setProject(next);
    setResult(null);
    setCheckError(null);
    setPickError(null);
    setChecking(false);
  }

  async function checkProject(target: string = project): Promise<void> {
    const value = target.trim();
    if (value === '') {
      setCheckError('请先填写项目目录。');
      return;
    }
    const sequence = ++checkSequence.current;
    setChecking(true);
    setCheckError(null);
    setResult(null);
    void refreshSupervisor();
    try {
      const preflight = await api.preflight(value);
      if (sequence !== checkSequence.current) return;
      setResult(preflight);
    } catch (error) {
      if (sequence !== checkSequence.current) return;
      setCheckError(describeError(error));
    } finally {
      if (sequence === checkSequence.current) setChecking(false);
    }
  }

  async function pickFolder(): Promise<void> {
    setPickError(null);
    if (!hasDesktopFolderPicker()) {
      setPickError('目录选择器只在桌面应用里可用；请在下面直接输入或粘贴项目路径。');
      return;
    }
    setPicking(true);
    try {
      const bridge = (window as unknown as { readonly seDesktop: { pickFolder: () => Promise<string | null> } }).seDesktop;
      const chosen = await bridge.pickFolder();
      if (chosen !== null) changeProject(chosen);
    } catch (error) {
      setPickError(`没有选到目录：${describeError(error)}`);
    } finally {
      setPicking(false);
    }
  }

  function chooseRecent(item: RecentProject): void {
    changeProject(item.path);
    void checkProject(item.path);
  }

  const ideaTooLong = idea.length > IDEA_MAX_LENGTH;
  const canStart = result?.ready === true && !checking && !picking && !submitting && launch === null
    && idea.trim() !== '' && !ideaTooLong && confirm === null;

  function openStartConfirm(): void {
    if (!canStart) return;
    returnFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setConfirmError(null);
    setConfirm({ kind: 'start', key: newIdempotencyKey(), projectPath: project.trim(), idea: idea.trim() });
  }

  function openResumeConfirm(runId: string): void {
    returnFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setConfirmError(null);
    setConfirm({ kind: 'resume', runId });
  }

  function closeConfirm(): void {
    if (submitting) return;
    setConfirm(null);
    setConfirmError(null);
  }

  async function submitStart(current: Extract<ConfirmState, { kind: 'start' }>): Promise<void> {
    if (submitLock.current) return;
    submitLock.current = true;
    setSubmitting(true);
    setConfirmError(null);
    try {
      const request: StartRunRequest = { projectPath: current.projectPath, idea: current.idea };
      const response = await api.start(request, current.key);
      const record = response.supervision;
      setRecent(rememberRecentProject(current.projectPath));
      setConfirm(null);
      setConfirmError(null);
      setIdea('');
      if (record.attribution === 'confirmed' && record.runId !== null) {
        navigated.current = true;
        setLaunch(null);
        setPollingId(null);
        navigateToRun(record.runId);
        return;
      }
      if (record.attribution === 'unconfirmed') {
        setLaunch({ record, state: 'unconfirmed', error: null });
        setPollingId(null);
        return;
      }
      setLaunch({ record, state: 'polling', error: null });
      setPollingId(record.supervisionId);
    } catch (error) {
      setConfirmError({ message: describeError(error), uncertain: isUncertain(error) });
    } finally {
      submitLock.current = false;
      setSubmitting(false);
    }
  }

  async function submitResume(current: Extract<ConfirmState, { kind: 'resume' }>): Promise<void> {
    if (submitLock.current) return;
    submitLock.current = true;
    setSubmitting(true);
    setConfirmError(null);
    try {
      const response: ResumeExistingResult = await api.resume(current.runId);
      if (response.resumed !== true || response.runId !== current.runId) {
        setConfirmError({ message: '运行层没有确认这次继续运行的请求，还没有跳转，请重试。', uncertain: true });
        return;
      }
      setConfirm(null);
      navigated.current = true;
      setPollingId(null);
      navigateToRun(response.runId);
    } catch (error) {
      setConfirmError({ message: describeError(error), uncertain: isUncertain(error) });
    } finally {
      submitLock.current = false;
      setSubmitting(false);
    }
  }

  useEffect(() => {
    if (pollingId === null) return undefined;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let missingStreak = 0;

    const updateLaunch = (id: string, patch: Partial<LaunchState>): void => {
      setLaunch((previous) => previous !== null && previous.record.supervisionId === id ? { ...previous, ...patch } : previous);
    };

    const poll = async (): Promise<void> => {
      try {
        const snapshot = await api.supervisor();
        if (disposed) return;
        setSupervisor(snapshot);
        setSupervisorError(null);
        setSupervisorLoading(false);
        const record = snapshot.records.find((item) => item.supervisionId === pollingId);
        if (record === undefined) {
          missingStreak += 1;
          if (missingStreak >= 3) {
            updateLaunch(pollingId, { state: 'missing', error: '连续三次没有在运行层监督记录中找到这次启动。' });
            setPollingId(null);
            return;
          }
          updateLaunch(pollingId, { state: 'polling', error: '暂时没找到这次启动的监督记录，仍在等待运行层同步。' });
          timer = setTimeout(() => { void poll(); }, pollIntervalMs);
          return;
        }
        missingStreak = 0;
        if (record.attribution === 'confirmed' && record.runId !== null) {
          setPollingId(null);
          navigated.current = true;
          navigateToRun(record.runId);
          return;
        }
        if (record.attribution === 'unconfirmed') {
          setLaunch({ record, state: 'unconfirmed', error: null });
          setPollingId(null);
          return;
        }
        setLaunch({ record, state: 'polling', error: null });
        timer = setTimeout(() => { void poll(); }, pollIntervalMs);
      } catch (error) {
        if (disposed) return;
        const status = error instanceof AppApiError ? error.status : 0;
        if (status === 401 || status === 403) {
          updateLaunch(pollingId, { state: 'auth-error', error: describeError(error) });
          setPollingId(null);
          return;
        }
        if (status === 404) {
          updateLaunch(pollingId, { state: 'missing', error: describeError(error) });
          setPollingId(null);
          return;
        }
        updateLaunch(pollingId, { state: 'polling', error: `状态查询暂时失败：${describeError(error)}` });
          timer = setTimeout(() => { void poll(); }, pollIntervalMs);
      }
    };

    void poll();
    return () => {
      disposed = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [pollingId, pollNonce, pollIntervalMs, api, navigateToRun]);

  function retryStatus(): void {
    if (launch === null) return;
    setLaunch({ ...launch, state: 'polling', error: null });
    setPollingId(launch.record.supervisionId);
    setPollNonce((value) => value + 1);
  }

  function dismissUnconfirmed(): void {
    setPollingId(null);
    setLaunch(null);
  }

  const resumeExisting = supervisor?.capabilities.resumeExistingRun === true;
  const resumeList = result?.ready === true ? result.resumableRuns : [];

  return (
    <article className="start-wizard">
      <header className="start-head">
        <div>
          <p className="start-eyebrow">WORKBENCH / NEW RUN</p>
          <h1>准备一次新的运行</h1>
          <p className="start-lede">先确认这台机器接得住你的项目，再把想法交给运行层。每一步都会留下真实的检查结果。</p>
        </div>
        <BrandMark className="start-head-mark" />
      </header>

      <div className="start-stack">
        <section className="start-card" aria-labelledby="start-step-project">
          <div className="start-card-head">
            <span className="start-step-number">01</span>
            <div><h2 id="start-step-project">项目与想法</h2><p>选一个项目目录，写下这次想让它完成的事。</p></div>
          </div>

          <label className="start-label" htmlFor="start-project">项目目录</label>
          <div className="start-path-row">
            <input
              id="start-project"
              className="start-input start-path-input"
              value={project}
              onChange={(event) => changeProject(event.target.value)}
              placeholder="例如 D:\Project\SE"
              spellCheck={false}
              autoComplete="off"
              disabled={submitting}
            />
            <button
              type="button"
              className="start-button start-button-quiet"
              onClick={() => { void pickFolder(); }}
              disabled={picking || checking || submitting}
            >{picking ? '正在选择…' : '选择目录'}</button>
          </div>
          {pickError !== null && <p className="start-inline-error" role="alert">{pickError}</p>}

          {recent.length > 0 && (
            <div className="start-recent" aria-label="最近项目">
              <span className="start-meta-label">最近项目</span>
              <div className="start-recent-list">
                {recent.map((item) => (
                  <button
                    key={item.path}
                    type="button"
                    className="start-chip"
                    title={item.path}
                    onClick={() => chooseRecent(item)}
                    disabled={picking || checking || submitting}
                  >{item.label}</button>
                ))}
              </div>
            </div>
          )}

          <div className="start-check-row">
            <button
              type="button"
              className="start-button start-button-primary"
              onClick={() => { void checkProject(); }}
              disabled={project.trim() === '' || checking || picking || submitting}
            >{checking ? '正在检查…' : result === null ? '检查项目' : '重新检查'}</button>
            <span className="start-check-hint" role="status">
              {checking ? '正在读取运行环境、配置与输出位置…' : result === null ? '检查通过后才能开始运行。' : result.ready ? '前置检查已通过。' : '还有阻塞项，按提示处理后重新检查。'}
            </span>
          </div>
          {checkError !== null && (
            <p className="start-error-box" role="alert">
              <span>{checkError}</span>
              <button type="button" className="start-text-button" onClick={() => { void checkProject(); }} disabled={checking || submitting}>重试检查</button>
            </p>
          )}

          {result !== null && (
            <div className={`start-result ${result.ready ? 'is-ready' : 'is-blocked'}`} aria-live="polite">
              <div className="start-result-head">
                <div>
                  <strong>{result.ready ? '检查通过，可以开始' : '暂时不能开始'}</strong>
                  <p title={result.projectPath}>{result.projectPath}</p>
                </div>
                <time dateTime={result.checkedAt}>{formatTime(result.checkedAt)}</time>
              </div>
              <ul className="start-checks">
                {result.checks.map((check) => (
                  <li key={check.id} className={`start-check-item is-${check.level}`} data-level={check.level}>
                    <span className="start-level">{LEVEL_LABEL[check.level]}</span>
                    <div>
                      <strong>{CATEGORY_LABEL[check.category]} <span className="start-check-id">{check.id}</span></strong>
                      <p>{check.reason}</p>
                      {check.hint !== null && check.hint !== '' && <p className="start-hint">怎么处理：{check.hint}</p>}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <label className="start-label start-idea-label" htmlFor="start-idea">这次想做什么</label>
          <textarea
            id="start-idea"
            className="start-textarea"
            value={idea}
            onChange={(event) => setIdea(event.target.value)}
            rows={5}
            placeholder="用白话写下目标、约束和验收标准。越具体，运行层越容易做对。"
            disabled={submitting}
          />
          <div className="start-idea-foot">
            <span>你的想法会随确认请求一起交给运行层。</span>
            <span className={ideaTooLong ? 'start-counter is-over' : 'start-counter'}>{idea.length.toLocaleString('zh-CN')} / {IDEA_MAX_LENGTH.toLocaleString('zh-CN')}</span>
          </div>
          {ideaTooLong && <p className="start-inline-error" role="alert">已经超出 {(idea.length - IDEA_MAX_LENGTH).toLocaleString('zh-CN')} 个字符，删短一些才能开始。</p>}

          <div className="start-start-row">
            <button
              type="button"
              className="start-button start-button-solid"
              onClick={openStartConfirm}
              disabled={!canStart}
            >开始运行</button>
            <p>
              {launch !== null ? '有一次启动还在确认状态，先看下方进度。'
                : result?.ready !== true ? '先通过项目检查，才开始填写确认。'
                  : idea.trim() === '' ? '写下一句这次想做的事。'
                    : ideaTooLong ? '想法超过了字符上限。'
                      : '下一步会先请你确认项目和想法，不会立刻启动。'}
            </p>
          </div>
        </section>

        <section className="start-card start-resume-card" aria-labelledby="start-step-resume">
          <div className="start-card-head">
            <span className="start-step-number">02</span>
            <div><h2 id="start-step-resume">继续已有的运行</h2><p>接着已完成前期工作、还值得继续的运行往下走。</p></div>
          </div>
          {supervisorError !== null && (
            <p className="start-error-box" role="alert">
              <span>暂时读不到运行层能力：{supervisorError}</span>
              <button type="button" className="start-text-button" onClick={() => { void refreshSupervisor(); }} disabled={supervisorLoading}>重试</button>
            </p>
          )}
          {supervisor === null && supervisorLoading && <p className="start-muted">正在读取运行层能力…</p>}
          {supervisor !== null && !resumeExisting && (
            <div className="start-gate-note">
              <span className="start-gate-icon" aria-hidden="true">—</span>
              <p>当前运行层还没有提供「继续已有运行」的能力。这里先把入口收起来，等这项能力可用后再出现。</p>
            </div>
          )}
          {supervisor !== null && resumeExisting && (
            <div className="start-resume-body">
              {result === null && <p className="start-muted">先在上方检查一个项目，这里会列出该项目可以继续的运行。</p>}
              {result !== null && !result.ready && <p className="start-muted">这个项目当前有阻塞项，处理并通过检查后再继续已有运行。</p>}
              {result !== null && result.ready && result.resumableRuns.length === 0 && (
                <p className="start-muted">这个项目目前没有可以继续的未完成运行。</p>
              )}
              {result !== null && result.ready && result.resumableRuns.length > 0 && (
                <ul className="start-resume-list">
                  {result.resumableRuns.map((run) => (
                    <li key={run.runId}>
                      <div>
                        <code>{run.runId}</code>
                        <span className="start-run-status">{run.status}</span>
                        <small>更新于 {formatTime(run.updatedAt)}</small>
                      </div>
                      <button
                        type="button"
                        className="start-button start-button-quiet"
                        onClick={() => openResumeConfirm(run.runId)}
                        disabled={submitting || pollingId !== null || launch !== null || confirm !== null}
                      >继续运行</button>
                    </li>
                  ))}
                </ul>
              )}
              <p className="start-resume-foot">已完成、已封存或状态不明的运行不会出现在这里。</p>
            </div>
          )}
        </section>

        {launch !== null && (
          <section className={`start-launch is-${launch.state}`} aria-live="polite" data-state={launch.state}>
            <div className="start-launch-head">
              <span className="start-pulse" aria-hidden="true" />
              <div>
                <h2>{launch.state === 'unconfirmed' ? '运行层没能确认这次启动的归属' : launch.state === 'polling' && launch.error === null ? '正在确认这次运行' : launch.state === 'polling' ? '状态还没确认，正在重试' : launch.state === 'auth-error' ? '读取运行状态时被挡住了' : '暂时找不到这次启动的记录'}</h2>
                <p>{launch.error !== null ? launch.error + ' ' : ''}
                  {launch.state === 'polling' && (launch.error === null
                    ? '启动请求已经受理，运行层正在创建并接管这次运行。确认归属和正式状态之后，才算启动成功，也才会带你进入运行页。'
                    : '还没有确认启动成功；向导会自动重试，请先留在这里。')}
                  {launch.state === 'auth-error' && '这次启动还没有被当作成功。重新连接应用并确认访问权限后，可以再查询一次。'}
                  {launch.state === 'missing' && '缺少这份归属记录时，不会把你带进任何一个运行页。'}
                  {launch.state === 'unconfirmed' && `运行层给出的说明：${launch.record.attributionNote ?? '没有附加说明'}。为了避免打开错误的运行页，向导停在这里；这次启动没有跳转，也没有被当作成功。`}
                </p>
              </div>
            </div>
            <dl className="start-facts">
              <div><dt>监督记录</dt><dd><code>{launch.record.supervisionId}</code></dd></div>
              <div><dt>归属</dt><dd>{launch.record.attribution}</dd></div>
              <div><dt>进程</dt><dd>{launch.record.processState}</dd></div>
              <div><dt>正式状态</dt><dd>{launch.record.formalStatus ?? '尚未生成'}</dd></div>
              {launch.record.runId !== null && <div><dt>运行</dt><dd><code>{launch.record.runId}</code></dd></div>}
            </dl>
            <div className="start-launch-actions">
              {launch.state !== 'unconfirmed' && (launch.state !== 'polling' || launch.error !== null) && (
                <button type="button" className="start-button start-button-quiet" onClick={retryStatus}>重新查询</button>
              )}
              {launch.state === 'unconfirmed' && (
                <button type="button" className="start-button start-button-quiet" onClick={dismissUnconfirmed}>知道了，关闭提示</button>
              )}
            </div>
          </section>
        )}
      </div>

      {confirm !== null && (
        <div className="start-modal-backdrop">
          <div
            ref={dialogRef}
            className="start-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="start-confirm-title"
            tabIndex={-1}
          >
            {confirm.kind === 'start' ? (
              <>
                <p className="start-eyebrow">确认启动</p>
                <h2 id="start-confirm-title">现在开始这次新的运行？</h2>
                <p className="start-modal-lede">确认后会把下面的项目和想法交给运行层。启动可能需要一点时间，请看页面下方的进度，不要重复点。</p>
                <dl className="start-confirm-facts">
                  <div><dt>项目</dt><dd><code>{confirm.projectPath}</code></dd></div>
                  <div><dt>想法</dt><dd className="start-confirm-idea">{confirm.idea}</dd></div>
                </dl>
                {confirmError !== null && (
                  <p className="start-modal-error" role="alert">{confirmError.message}{' '}
                    {confirmError.uncertain ? '这次请求的结果还没确定；同一份确认重试时会沿用同一个请求编号，不会新建第二次启动。' : '这次没有启动成功，可以直接重试。'}</p>
                )}
                <div className="start-modal-actions">
                  <button type="button" className="start-button start-button-quiet" onClick={closeConfirm} disabled={submitting}>返回修改</button>
                  <button type="button" className="start-button start-button-solid" onClick={() => { void submitStart(confirm); }} disabled={submitting}>
                    {submitting ? '正在提交…' : confirmError !== null ? '重试本次启动' : '确认开始'}
                  </button>
                </div>
              </>
            ) : (
              <>
                <p className="start-eyebrow">确认续跑</p>
                <h2 id="start-confirm-title">继续这次已有的运行？</h2>
                <p className="start-modal-lede">继续后会接着这份运行已有的进度往下走，不会新建另一条运行。运行层会再核对它当前是否仍可继续。</p>
                <dl className="start-confirm-facts">
                  <div><dt>运行</dt><dd><code>{confirm.runId}</code></dd></div>
                  {result !== null && <div><dt>项目</dt><dd><code>{result.projectPath}</code></dd></div>}
                </dl>
                {confirmError !== null && (
                  <p className="start-modal-error" role="alert">{confirmError.message}{' '}
                    {confirmError.uncertain ? '结果还没确定，可以重试；也可以稍后到运行列表核对，别另开一条运行。' : '这次没有继续成功，可以直接重试。'}</p>
                )}
                <div className="start-modal-actions">
                  <button type="button" className="start-button start-button-quiet" onClick={closeConfirm} disabled={submitting}>先不继续</button>
                  <button type="button" className="start-button start-button-solid" onClick={() => { void submitResume(confirm); }} disabled={submitting}>
                    {submitting ? '正在确认…' : confirmError !== null ? '重试继续运行' : '确认继续'}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </article>
  );
}

export default function StartView({ context }: { readonly context?: StartViewContext }) {
  return <StartWizard context={context} />;
}
