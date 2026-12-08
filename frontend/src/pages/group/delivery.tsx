import type { RunStorage } from "../../api/storage";
import type { GroupDetail } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Btn, KV } from "../../ui/mac/kit";
import { bytesLabel } from "./shared";

/* ---------- 页尾两块：交给编排 / 存储与记录 ---------- */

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

/** 这条 run 的落点：目录、records 文件、一键导出。 */
export function StorageCard({
  store,
  preview,
  exporting,
  onExport,
  onReveal,
  onOpenRecord,
  onClosePreview,
}: {
  store: RunStorage | null;
  preview: { name: string; body: string } | null;
  exporting: boolean;
  onExport: () => void;
  onReveal: () => void;
  onOpenRecord: (name: string) => void;
  onClosePreview: () => void;
}) {
  return (
    <section className="gp-sec gp-store-card">
      <div className="gp-sec-head">
        <div>
          <h2 className="gp-sec-title">存储与记录</h2>
          <p className="gp-sec-note">
            {store
              ? `${store.records.length} 个记录文件 · 工件 ${store.artifacts.length} 个 · 共 ${bytesLabel(store.bytes)}`
              : "读取中…"}
          </p>
        </div>
        <div className="gp-sec-actions">
          <Btn onClick={onExport} disabled={exporting}>
            {exporting ? "导出中…" : "导出记录"}
          </Btn>
          <Btn onClick={onReveal}>
            <Icon name="open" size={13} />
            打开目录
          </Btn>
        </div>
      </div>
      <div className="gp-store">
        <div className="gp-store-path">
          <Icon name="file" size={13} />
          <code>{store?.dir ?? "—"}</code>
        </div>
        {store && store.records.length ? (
          <div className="gp-store-files">
            {store.records.map((item) => (
              <button
                key={item.name}
                type="button"
                className={`gp-store-file${preview?.name === item.name ? " is-open" : ""}`}
                onClick={() => onOpenRecord(item.name)}
              >
                {item.name}
                <span>{bytesLabel(item.bytes)}</span>
              </button>
            ))}
          </div>
        ) : (
          <div className="gp-store-empty">
            还没有记录文件。点「导出记录」把这场组会的发言和门账本写进 records/。
          </div>
        )}
        {preview ? (
          <>
            <div className="gp-store-path">
              <b>{preview.name}</b>
              <button type="button" className="st-link" onClick={onClosePreview}>
                收起
              </button>
            </div>
            <pre className="gp-record">{preview.body}</pre>
          </>
        ) : null}
      </div>
    </section>
  );
}

/* ---------- 页尾装配：交给编排 + 存储与记录 + 收敛度 ---------- */

/** 页面底部三块：能交接就先给交接卡，其次是磁盘落点，最后一行收敛度。 */
export function PageFooter({
  canHandoff,
  planId,
  handoffBusy,
  store,
  preview,
  exporting,
  convergence,
  onOpenPlan,
  onHandoff,
  onExport,
  onReveal,
  onOpenRecord,
  onClosePreview,
}: {
  canHandoff: boolean;
  planId: string;
  handoffBusy: boolean;
  store: RunStorage | null;
  preview: { name: string; body: string } | null;
  exporting: boolean;
  convergence: GroupDetail["convergence"];
  onOpenPlan: () => void;
  onHandoff: () => void;
  onExport: () => void;
  onReveal: () => void;
  onOpenRecord: (name: string) => void;
  onClosePreview: () => void;
}) {
  return (
    <>
      <HandoffCard
        canHandoff={canHandoff}
        planId={planId}
        busy={handoffBusy}
        onOpenPlan={onOpenPlan}
        onHandoff={onHandoff}
      />
      <StorageCard
        store={store}
        preview={preview}
        exporting={exporting}
        onExport={onExport}
        onReveal={onReveal}
        onOpenRecord={onOpenRecord}
        onClosePreview={onClosePreview}
      />
      <div className="gp-meta">
        <KV k="收敛度" v={`${convergence.agreed} / ${convergence.total}`} />
        <KV k="轮次" v={`${convergence.round} / ${convergence.max_rounds || "—"}`} />
        <KV k="协议" v={convergence.protocol || "—"} />
      </div>
    </>
  );
}