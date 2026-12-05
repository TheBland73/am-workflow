import { Fragment, memo, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Btn } from "./kit";
import { Icon } from "./icons";
import "./group.css";

/**
 * 组会讨论室：群聊式的发言流 + 输入条。
 *
 * 只认「一条发言」这一层结构，不认某一种接口的字段名：
 * - 组会页给的是 `GroupTurn`（`speaker`，带 tokens / phase）；
 * - 运行页的会议面板给的是 `MeetingTurn`（`speaker_name`），调用方映射后传进来。
 *
 * 群聊的三条视觉规矩：
 * 1. 别人说话靠左、白气泡；用户自己插话靠右、强调色气泡（`kind=user_intervention`，
 *    后端写下的 speaker 就是「用户」）。分清「谁在说」靠这一条，而不是靠头像颜色。
 * 2. 同一个人在同一轮里连续发言只显示一次头像与名字，气泡贴紧 —— 否则每句都重复
 *    「架构师 / 架构师」，读起来像表不像聊天。
 * 3. 轮次换行插一条分割线，裁决 / 纪要 / 议程这类流程事件居中成小条，不当成对话。
 *
 * 没传 `title` 与 `members` 时不画房间头（运行页的会议面板嵌在卡片里，标题在外面）。
 */

export type ChatTurn = {
  id: number | string;
  seq: number;
  round: number;
  phase?: string | null;
  kind: string;
  speaker: string;
  content: string;
  created_at?: string | null;
};

export type ChatStreamProps = {
  turns: ChatTurn[];
  /** 组会还在推进：底部显示「正在组织下一轮」的等待条。 */
  pending?: boolean;
  /** 当前正在发言的人，仅用于等待条文案。 */
  currentSpeaker?: string | null;
  /**
   * 传入即渲染底部插话框（组会页用）。不传则只读——运行页的会议面板自己有输入框。
   * 抛错会显示在输入框下方，输入内容保留。
   */
  onIntervene?: (text: string) => Promise<unknown> | void;
  /** 与「发送」并排的额外动作（组会页放「让主持人继续」）。 */
  composerExtra?: ReactNode;
  /**
   * 发言区的**最大**高度，数字按 px；不传则用 CSS 的 `min(560px, 62vh)`。
   *
   * 以前这里是固定高度：房间里只有三条发言也撑一个 520px 的空箱子，滚轮一进去
   * 就被吃掉。现在改成「随内容自然长，到上限才自己滚」，短会议就是一叠气泡。
   */
  height?: number | string;
  placeholder?: string;
  emptyText?: string;
  emptyHint?: string;
  /** 房间名，例如「讨论室」。给了才画房间头。 */
  title?: string;
  /** 房间副标题，例如协议名或「第 2 轮 · 交锋」。 */
  subtitle?: string;
  /** 在场组员（显示名），用于房间头的头像堆叠。 */
  members?: string[];
  /** 轮询中：房间头亮一个实时点。 */
  live?: boolean;
  /** 组会挂起在确认点上：锁输入条，避免「说了话却没人接」的错觉。 */
  composerLocked?: boolean;
  /** 锁定时的提示语，默认说明插话会在恢复后生效。 */
  composerLockedHint?: string;
  /** 没有可以说话的会议时整条输入区都不出现。 */
  showComposer?: boolean;
};

const KIND_LABEL: Record<string, string> = {
  proposal: "提案",
  critique: "质疑",
  question: "提问",
  answer: "回答",
  decision: "裁决",
  verdict: "结论",
  summary: "纪要",
  human: "插话",
  intervene: "插话",
  user_feedback: "插话",
  user_intervention: "插话",
  intervention_ack: "回应",
  speech: "发言",
  position: "立场",
  stance: "表态",
  restance: "复述",
  exchange: "交锋",
  exchange_summary: "交锋小结",
  proposal_check: "核对方案",
  author_revise: "方案修订",
  author_revise_fill: "方案补齐",
  roster_proposal: "名单提议",
  agenda: "议程",
  brief: "说明",
  note: "提示",
  system: "系统",
  // 讨论协议自己产出的那几种：不映射就会把英文 kind 直接摊在气泡上
  facilitator: "主持",
  facilitator_note: "主持提示",
  chair_note: "主席提示",
  roster: "名单",
  clarify: "澄清",
  prepare: "准备",
  review: "评审",
  report: "汇报",
  checkpoint: "检查点",
  deliver: "交付",
  error: "故障",
};

/** 流程事件：居中浅底，不参与「谁在跟谁说话」的观感。
 *  `error` 也走这条：一条模型调用失败的横幅居中显示，比让它冒充某个人的发言更诚实。 */
const SYSTEM_KINDS = new Set([
  "decision", "verdict", "summary", "system", "note", "agenda", "brief", "error",
]);

/** 用户的插话：右侧气泡。后端落库时 kind 是 user_intervention、speaker 是「用户」。 */
const SELF_KINDS = new Set(["user_intervention", "user_feedback", "human", "intervene"]);
const SELF_NAMES = new Set(["用户", "我", "你"]);

const PHASE_LABEL: Record<string, string> = {
  agenda: "议程",
  positions: "立场",
  stances: "表态",
  exchange: "交锋",
  restance: "复述",
  proposal: "方案",
  proposal_check: "核对方案",
  roster: "名单",
  clarify: "澄清",
  prepare: "准备",
  summary: "纪要",
  review: "评审",
};

/** 8 色固定色板：顺序即语义，新增颜色只能往后加。 */
const COLORS = 8;

/** 取色的缓存：一场组会里同一个名字 + 同一份名单反复取色，纯函数结果直接记住。
 *  键带名单指纹，换名单自然失效；上限一到整表清掉，长会话也不会无限长。 */
const colorCache = new Map<string, number>();

/** 同一个人在任何地方都同色：气泡头像与监视盘色点共用这一个取色器。
 *
 * 有名单（组会）时按席位顺序取色，主持人到末位依次换色，绝不会两人撞色；
 * 没有名单（运行页发言）才退回按名字散列——那时只有一两个发言人，撞色无所谓。
 * 席位从 2 号色开始，把 1 号蓝色留给「我」的强调气泡。 */
export function speakerColor(name: string, seated: string[] = []): number {
  const cacheKey = seated.length ? `${name}\u0000${seated.join("\u0001")}` : name;
  const cached = colorCache.get(cacheKey);
  if (cached !== undefined) return cached;
  const seat = seated.indexOf(name);
  let color: number;
  if (seat >= 0) {
    color = ((seat + 1) % COLORS) + 1;
  } else {
    let hash = 0;
    for (let index = 0; index < name.length; index += 1) {
      hash = (hash * 31 + name.charCodeAt(index)) % 100000;
    }
    color = (hash % COLORS) + 1;
  }
  if (colorCache.size > 512) colorCache.clear();
  colorCache.set(cacheKey, color);
  return color;
}

function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind ?? "发言";
}

function isSelf(turn: ChatTurn): boolean {
  return SELF_KINDS.has(turn.kind) || SELF_NAMES.has(turn.speaker);
}

/** 模型输出的 JSON 偶尔被截断成半截，parse 不了也得给人看：按 title/question 配对抽出来。 */
function clip(text: string, limit = 96): string {
  return text.length <= limit ? text : `${text.slice(0, limit)}…`;
}

function tidyLooseJson(text: string): string | null {
  if (!/"(title|question)"\s*:/.test(text)) return null;
  const pick = (key: string): string[] => {
    const out: string[] = [];
    const re = new RegExp(`"${key}"\\s*:\\s*"((?:[^"\\\\]|\\\\.)*)"`, "g");
    let hit = re.exec(text);
    while (hit) {
      out.push(hit[1].replace(/\\n/g, " ").replace(/\\"/g, '"').replace(/\\\\/g, "\\").trim());
      hit = re.exec(text);
    }
    return out;
  };
  const titles = pick("title");
  const questions = pick("question");
  const count = Math.max(titles.length, questions.length);
  if (!count) return null;
  const lines: string[] = [];
  for (let index = 0; index < Math.min(count, 6); index += 1) {
    const title = titles[index] ?? "";
    const question = questions[index] ?? "";
    const line = [title, question].filter(Boolean).join("：");
    if (line) lines.push(`${lines.length + 1}. ${clip(line)}`);
  }
  if (count > lines.length) lines.push(`…还有 ${count - lines.length} 条（右侧监视盘的未决议题里有全量）`);
  return lines.length ? `这一轮摆了 ${count} 件事：\n${lines.join("\n")}` : null;
}

/**
 * 有些发言（会议开场 / 议程 / 表态清单）的正文本身是一段 JSON：直接摊出来是一堵墙。
 * 能认出 brief / questions / 议题数组就摘成人话，认不出就把顶层标量拼成「键: 值」。
 */
function readable(content: string): string {
  const text = (content ?? "").trim();
  if (!text.startsWith("[") && !text.startsWith("{")) return tidyLooseJson(text) ?? text;
  try {
    const parsed = JSON.parse(text) as unknown;
    // 表态 / 议题清单：[{title, question, options, raised_by}, …]
    if (Array.isArray(parsed)) {
      const items = parsed
        .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
        .map((item) => {
          const title = typeof item.title === "string" ? item.title.trim() : "";
          const question = typeof item.question === "string" ? item.question.trim() : "";
          const options = Array.isArray(item.options) ? item.options.map((op) => String(op)) : [];
          const line = [title, question].filter(Boolean).join("：") || String(item);
          return options.length ? `${clip(line)}（可选：${options.join(" / ")}）` : clip(line);
        });
      if (items.length) {
        const shown = items.slice(0, 12);
        const rest = items.length - shown.length;
        return [
          `这一轮摆了 ${items.length} 件事：`,
          ...shown.map((item, index) => `${index + 1}. ${item}`),
          rest > 0 ? `…还有 ${rest} 件` : "",
        ]
          .filter(Boolean)
          .join("\n");
      }
    }
    const data = parsed as Record<string, unknown>;
    if (!data || typeof data !== "object") return text;
    const brief = typeof data.brief === "string" ? data.brief.trim() : "";
    const goal = typeof data.goal === "string" ? data.goal.trim() : "";
    const questions = Array.isArray(data.questions) ? data.questions.map((item) => String(item)) : [];
    if (brief || goal || questions.length) {
      const head = brief || goal;
      const tail = questions.length
        ? `还想先问清这几件事（${questions.length}）\n${questions
            .map((item, index) => `${index + 1}. ${item}`)
            .join("\n")}`
        : "";
      return [head, tail].filter(Boolean).join("\n\n");
    }
    const lines = Object.entries(data)
      .filter(([, value]) => ["string", "number", "boolean"].includes(typeof value))
      .map(([key, value]) => `${key}: ${String(value)}`);
    return lines.length ? lines.join("\n") : text;
  } catch {
    return tidyLooseJson(text) ?? text;
  }
}

function clock(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function ChatStreamView({
  turns,
  pending = false,
  currentSpeaker = null,
  onIntervene,
  composerExtra,
  height,
  placeholder = "以你的身份插一句：Enter 发送，Shift+Enter 换行",
  emptyText = "组会还没开始发言",
  emptyHint,
  title,
  subtitle,
  members = [],
  live = false,
  composerLocked = false,
  composerLockedHint = "先处理上面的确认点；插话会在恢复后生效",
  showComposer = true,
}: ChatStreamProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const atBottomRef = useRef(true);
  const seenCountRef = useRef(0);
  const [newCount, setNewCount] = useState(0);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  const scrollToBottom = (smooth = false) => {
    const node = scrollRef.current;
    if (!node) return;
    node.scrollTo({ top: node.scrollHeight, behavior: smooth ? "smooth" : "auto" });
    atBottomRef.current = true;
    setNewCount(0);
  };

  /** 上滑时不打断阅读：只累计新消息数，露出「有新消息」按钮。 */
  useEffect(() => {
    const node = scrollRef.current;
    if (!node) return;
    if (turns.length > seenCountRef.current) {
      if (atBottomRef.current) {
        node.scrollTop = node.scrollHeight;
        setNewCount(0);
      } else {
        setNewCount((count) => count + (turns.length - seenCountRef.current));
      }
    } else if (turns.length < seenCountRef.current) {
      node.scrollTop = node.scrollHeight;
      atBottomRef.current = true;
      setNewCount(0);
    }
    seenCountRef.current = turns.length;
  }, [turns.length]);

  useEffect(() => {
    const node = scrollRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, []);

  const onScroll = () => {
    const node = scrollRef.current;
    if (!node) return;
    const bottom = node.scrollHeight - node.scrollTop - node.clientHeight < 24;
    atBottomRef.current = bottom;
    if (bottom && newCount) setNewCount(0);
  };

  /** 发言人头像堆叠：最多 4 个，多出来的折成 +N。 */
  const heads = useMemo(() => members.slice(0, 4), [members]);
  const rest = members.length - heads.length;
  const showRoomHead = Boolean(title) || members.length > 0;

  const send = async () => {
    const text = draft.trim();
    if (!text || !onIntervene) return;
    setSending(true);
    setError("");
    try {
      await onIntervene(text);
      setDraft("");
      scrollToBottom();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="gcs">
      {showRoomHead ? (
        <header className="gcs-head">
          <div className="gcs-head-main">
            <span className="gcs-room">
              {live ? <i className="gcs-pulse" aria-hidden="true" /> : null}
              {title ?? "讨论室"}
            </span>
            {subtitle ? <span className="gcs-head-sub">{subtitle}</span> : null}
          </div>
          {members.length ? (
            <div className="gcs-head-folks" title={members.join("、")}>
              <span className="gcs-stack">
                {heads.map((name, index) => (
                  <span
                    key={`${name}-${index}`}
                    className={`gcs-mini gcs-c${speakerColor(name, members)}`}
                    style={{ zIndex: heads.length - index }}
                  >
                    {name.slice(0, 1)}
                  </span>
                ))}
                {rest > 0 ? <span className="gcs-mini is-rest">+{rest}</span> : null}
              </span>
              <span className="gcs-folks-note">{members.length} 人在场</span>
            </div>
          ) : null}
        </header>
      ) : null}

      {/* 发言区：内容短就贴着内容长，超过 max-height 才出现自己的滚动条；
          滚到底以后浏览器把滚轮接着往外交给 .gp-page（overscroll-behavior: auto），
          不会出现「滚到边界就卡住、必须把指针挪出这一块」的手感。 */}
      <div
        className="gcs-scroll"
        ref={scrollRef}
        onScroll={onScroll}
        style={height ? { maxHeight: typeof height === "number" ? `${height}px` : height } : undefined}
      >
        {turns.length === 0 ? (
          <div className="gcs-empty">
            <span className="gcs-empty-mark">
              <Icon name="layers" size={15} />
            </span>
            <b>{emptyText}</b>
            {emptyHint ? <span>{emptyHint}</span> : null}
          </div>
        ) : null}

        {turns.map((turn, index) => {
          const previous = index > 0 ? turns[index - 1] : null;
          const roundBreak = turn.round > 0 && (!previous || previous.round !== turn.round);
          const system = SYSTEM_KINDS.has(turn.kind);
          const self = isSelf(turn);
          const phase = turn.phase ? PHASE_LABEL[turn.phase] ?? turn.phase : "";
          // 同一人、同一轮、紧挨着的连续发言：不重复头像与名字，气泡贴紧
          const chained =
            !!previous &&
            !system &&
            !roundBreak &&
            previous.speaker === turn.speaker &&
            isSelf(previous) === self;
          return (
            <Fragment key={turn.id}>
              {roundBreak ? (
                <div className="gcs-round">
                  <span>
                    第 {turn.round} 轮
                    {phase ? ` · ${phase}` : ""}
                  </span>
                </div>
              ) : null}

              {system ? (
                <div className={`gcs-sys${turn.kind === "error" ? " is-error" : ""}`}>
                  <span className="gcs-sys-label">
                    {turn.speaker || "组会"} · {kindLabel(turn.kind)}
                  </span>
                  {readable(turn.content)}
                </div>
              ) : (
                <div
                  className={`gcs-row${self ? " is-self" : ""}${chained ? " is-chained" : ""}`}
                >
                  {self ? null : (
                    <span
                      className={`gcs-avatar gcs-c${speakerColor(turn.speaker, members)}${chained ? " is-ghost" : ""}`}
                      title={turn.speaker || "组员"}
                      aria-hidden={chained}
                    >
                      {chained ? "" : (turn.speaker || "?").slice(0, 1)}
                    </span>
                  )}
                  <div className="gcs-main">
                    {chained ? null : (
                      <div className="gcs-meta">
                        <span className="gcs-name">{self ? "我" : turn.speaker || "—"}</span>
                      </div>
                    )}
                    <div
                      className="gcs-bubble"
                      title={
                        [kindLabel(turn.kind), clock(turn.created_at), `#${turn.seq}`]
                          .filter(Boolean)
                          .join(" · ") || undefined
                      }
                    >
                      {readable(turn.content)}
                    </div>
                  </div>
                </div>
              )}
            </Fragment>
          );
        })}

        {pending ? (
          <div className="gcs-typing">
            <span className="gcs-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            {currentSpeaker ? `${currentSpeaker} 正在组织发言…` : "组会正在推进，等待下一条发言…"}
          </div>
        ) : null}
      </div>

      {newCount > 0 ? (
        <button type="button" className="gcs-jump" onClick={() => scrollToBottom(true)}>
          有新消息 ↓ <b>{newCount}</b>
        </button>
      ) : null}

      {onIntervene && showComposer ? (
        <form
          className="gcs-compose"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          <span className="gcs-me" aria-hidden="true">
            我
          </span>
          <div className="gcs-field">
            <textarea
              className="gcs-input"
              rows={2}
              value={draft}
              disabled={sending || composerLocked}
              placeholder={composerLocked ? composerLockedHint : placeholder}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                // 中文输入法组字时的回车不能当发送
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  void send();
                }
              }}
            />
            <div className="gcs-field-foot">
              <span className="gcs-hint">
                {composerLocked ? "处理完确认点后这里自动解锁" : "插话会在下一轮以你的身份进上下文"}
              </span>
              <div className="gcs-compose-actions">
                <Btn primary type="submit" disabled={sending || composerLocked || !draft.trim()}>
                  <Icon name="send" size={12} />
                  发送
                </Btn>
                {composerExtra}
              </div>
            </div>
          </div>
        </form>
      ) : null}

      {error ? <div className="gcs-error">{error}</div> : null}
    </div>
  );
}

/** 讨论流是页面上最重的一块：列表、头像取色、滚动都在这里，外层引用不变就别重渲染。 */
export const ChatStream = memo(ChatStreamView);
