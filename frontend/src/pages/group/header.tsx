import type { ReactNode } from "react";

import type { Gate, GroupDetail } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Btn, Chip, Empty, PageHeader } from "../../ui/mac/kit";
import { Shell } from "../../ui/mac/Shell";
import { ideaTitle } from "../../ui/mac/run-format";
import { statusLabel, waitingBadge } from "./shared";

/* ---------- 页头：状态徽标 / 元信息 / 三个动作 ---------- */

/** 组会详情页的页头。数据只读，动作通过回调交回页面层。 */
export function GroupHeader({
  detail,
  status,
  live,
  halted,
  openGates,
  dir,
  busy,
  onBack,
  onRefresh,
  onReveal,
  onRemove,
}: {
  detail: GroupDetail | null;
  status: string;
  live: boolean;
  halted: boolean;
  openGates: Gate[];
  /** 这条 run 的落盘目录：标题下只留这一行信息。 */
  dir: string;
  busy: boolean;
  onBack: () => void;
  onRefresh: () => void;
  onReveal: () => void;
  onRemove: () => void;
}) {
  const title = detail ? ideaTitle(detail.run.idea) : "组会";
  const participants = (detail?.meeting?.participants ?? []).filter(
    (item) => item.status !== "removed",
  ).length;

  return (
    <PageHeader
      eyebrow="组会"
      title={title}
      facts={
        <>
          <Chip tone={detail?.run.status === "failed" ? "bad" : halted ? "warn" : live ? "on" : "ok"}>
            {openGates.length ? waitingBadge(openGates) : statusLabel(status)}
          </Chip>
          <span className="mc-faint">第 {detail?.convergence.round ?? 0} 轮</span>
          <span className="mc-faint">{participants} 位组员</span>
          {openGates.length ? <Chip tone="warn">{openGates.length} 个确认点待处理</Chip> : null}
        </>
      }
      sub={
        dir ? (
          <button type="button" className="gp-dir" onClick={onReveal} title="在资源管理器里打开这一场的落盘目录">
            <Icon name="open" size={11} />
            <code>{dir}</code>
          </button>
        ) : detail ? (
          "正在读取落盘目录…"
        ) : (
          "正在读取组会…"
        )
      }
      right={
        <>
          <Btn onClick={onBack}>
            <Icon name="back" size={13} /> 返回列表
          </Btn>
          <Btn onClick={onRefresh} disabled={busy}>
            <Icon name="refresh" size={13} /> 刷新
          </Btn>
          <Btn danger onClick={onRemove} disabled={busy}>
            <Icon name="trash" size={13} /> 删除
          </Btn>
        </>
      }
    />
  );
}

/* ---------- 地址里没有组会编号：整页空态 ---------- */

/** 地址里拿不到 runId 时的整页兜底；保持与正常页同一层 Shell 与留白。 */
export function GroupMissingPage({ holder }: { holder: ReactNode }) {
  return (
    <Shell>
      <div className="gp-page">
        {holder}
        <PageHeader eyebrow="组会" title="组会" sub="地址里没有可直接使用的组会编号" />
        <Empty icon="alert" title="找不到这次组会" hint="回到组会列表，重开一条记录。" />
      </div>
    </Shell>
  );
}