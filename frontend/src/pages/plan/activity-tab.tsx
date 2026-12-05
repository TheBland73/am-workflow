/** 活动 tab：把变更日志按时间倒序摊开。
 *
 *  为什么单独一个文件：plan-body.tsx 只该做装配。这一块是纯展示（无 state、无查询），
 *  数据由 use-plan-data 的 changelogQuery 喂进来，出错也把错误文案交回页面统一渲染。
 */
import type { ChangeLogItem } from "../../api/types";
import { Empty } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { relTime } from "../../ui/mac/run-format";
import { stamp } from "./format";

export interface ActivityTabProps {
  items: readonly ChangeLogItem[];
  error: string | null;
  loading: boolean;
  runId: string | null;
}

/** kind → 中文标签：日志说的是「谁在动」，标签要让用户一眼看出是哪一层。 */
const KIND_TEXT: Record<string, string> = {
  plan: "计划",
  run: "运行",
  node: "节点",
  gate: "确认点",
  artifact: "产物",
  task: "任务",
  meeting: "会议",
};

/** action → 色调：只有「成了」和「砸了」上色，其余保持中性。 */
const TONE_OF: Record<string, "ok" | "bad" | undefined> = {
  finished: "ok",
  approved: "ok",
  committed: "ok",
  compiled: "ok",
  failed: "bad",
  rejected: "bad",
};

export function ActivityTab({ items, error, loading, runId }: ActivityTabProps) {
  if (error !== null) {
    return (
      <section className="mc-plan-sec">
        <div className="mc-plan-errbar">
          <Icon name="alert" size={13} />
          <span><b>变更日志</b>{error}</span>
        </div>
      </section>
    );
  }

  if (items.length === 0) {
    return (
      <section className="mc-plan-sec">
        <div className="mc-plan-empty">
          <Empty
            icon="clock"
            title={loading ? "正在读变更日志" : "还没有变更"}
            hint={loading ? "稍等一下，日志随编译与运行自己写。" : "编译、建运行、节点完成、门判定都会记在这里。"}
          />
        </div>
      </section>
    );
  }

  return (
    <section className="mc-plan-sec">
      <div className="mc-plan-sec-head">
        <b className="mc-plan-sec-title">变更日志</b>
        <span className="mc-plan-sec-note">
          {items.length} 条{runId ? ` · 运行 ${runId}` : ""}
        </span>
      </div>

      <ol className="mc-log-list">
        {items.map((item) => {
          const tone = TONE_OF[item.action];
          return (
            <li className={tone ? `mc-log-row is-${tone}` : "mc-log-row"} key={item.id}>
              <span className="mc-log-time" title={item.created_at ?? undefined}>
                {stamp(item.created_at)}
              </span>
              <span className="mc-log-kind">{KIND_TEXT[item.kind] ?? item.kind}</span>
              <span className="mc-log-main">
                <b className="mc-log-title">{item.title}</b>
                {item.detail ? <span className="mc-log-detail">{item.detail}</span> : null}
                <span className="mc-log-sub">
                  <code className="mc-log-action">{`${item.kind}/${item.action}`}</code>
                  {item.ref ? <span className="mc-log-ref">{item.ref}</span> : null}
                  {item.actor ? <span className="mc-log-actor">{item.actor}</span> : null}
                  <span className="mc-log-ago">{relTime(item.created_at)}</span>
                </span>
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
