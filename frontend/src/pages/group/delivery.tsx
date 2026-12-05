import { Icon } from "../../ui/mac/icons";
import { Btn } from "../../ui/mac/kit";

/* ---------- 页尾只剩一块：交给编排 ---------- */

/** 任务图 → 编排图：把设计规格与任务拆解编译成可执行节点图。 */
export function HandoffCard({
  canHandoff,
  planId,
  busy,
  onOpenPlan,
  onHandoff,
}: {
  canHandoff: boolean;
  planId: string;
  busy: boolean;
  onOpenPlan: () => void;
  onHandoff: () => void;
}) {
  if (!canHandoff) return null;
  return (
    <section className="gp-sec gp-handoff">
      <div className="gp-sec-head">
        <div>
          <h2 className="gp-sec-title">交给编排</h2>
          <p className="gp-sec-note">
            {planId
              ? "已经编译成节点图，打开就能继续编辑、提交执行。"
              : "任务图已就绪：把它编译成可视化节点图，下一步就能逐节点执行。"}
          </p>
        </div>
        <div className="gp-sec-actions">
          {planId ? (
            <>
              <Btn primary onClick={onOpenPlan}>
                打开编排图
              </Btn>
              <Btn onClick={onHandoff} disabled={busy}>
                {busy ? "编译中…" : "重新编译"}
              </Btn>
            </>
          ) : (
            <Btn primary onClick={onHandoff} disabled={busy}>
              {busy ? "生成中…" : "生成编排图"}
            </Btn>
          )}
        </div>
      </div>
      <div className="gp-store">
        <div className="gp-store-path">
          <Icon name="layers" size={13} />
          <code>{planId ? `plan ${planId}` : "还没有生成编排图"}</code>
        </div>
        <div className="gp-store-empty">
          {planId
            ? "编排图里的节点来自这份任务图：每条任务一行，编译后自动补上开始 / 汇合 / 校验 / 交付。"
            : "生成后会自动跳到编排画布，标题就是这次的想法。"}
        </div>
      </div>
    </section>
  );
}

/* ---------- 页尾装配：只剩交接卡 ---------- */

/** 页面底部只有这一块：任务图就绪时给一口气交给编排的入口，否则什么都不占位。 */
export function PageFooter({
  canHandoff,
  planId,
  handoffBusy,
  onOpenPlan,
  onHandoff,
}: {
  canHandoff: boolean;
  planId: string;
  handoffBusy: boolean;
  onOpenPlan: () => void;
  onHandoff: () => void;
}) {
  return (
    <HandoffCard
      canHandoff={canHandoff}
      planId={planId}
      busy={handoffBusy}
      onOpenPlan={onOpenPlan}
      onHandoff={onHandoff}
    />
  );
}