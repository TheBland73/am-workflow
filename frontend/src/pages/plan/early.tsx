/** 计划页的三种整页早退态：缺 ID / 加载中 / 加载失败。 */
import { Shell } from "../../ui/mac/Shell";
import { Btn, Empty, IconButton, PageHeader } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";

export function MissingPlanId({ onBack }: { onBack: () => void }) {
  return (
    <Shell>
      <PageHeader eyebrow="计划" title="缺少计划 ID" sub="地址里没有 /plans/:planId" />
      <div className="mc-plan-body">
        <div className="mc-plan-left">
          <div className="mc-plan-sec">
            <Empty
              icon="plans"
              title="没有可打开的计划"
              hint="从计划列表进入，或检查地址栏。"
              action={<Btn onClick={onBack}>返回计划列表</Btn>}
            />
          </div>
        </div>
      </div>
      <div className="mc-plan-foot"><span>缺少计划 ID</span></div>
    </Shell>
  );
}

export function PlanLoading({ onRetry }: { onRetry: () => void }) {
  return (
    <Shell>
      <PageHeader
        title="加载计划…"
        facts={<span>读取任务与快照</span>}
        right={<IconButton icon="refresh" label="刷新" onClick={onRetry} />}
      />
      <div className="mc-plan-body">
        <div className="mc-plan-left">
          <div className="mc-plan-skel">
            {[0, 1, 2, 3, 4, 5].map((row) => (
              <div className="mc-plan-skel-row" key={row}>
                <span className="mc-skel mc-skel-h10" />
                <span className="mc-skel mc-skel-h10" />
                <span className="mc-skel mc-skel-h10" />
              </div>
            ))}
          </div>
        </div>
      </div>
      <div className="mc-plan-foot"><span>读取中…</span></div>
    </Shell>
  );
}

export function PlanFailed({
  planId, message, onRetry, onBack,
}: {
  planId: string;
  message: string;
  onRetry: () => void;
  onBack: () => void;
}) {
  return (
    <Shell>
      <PageHeader
        title="计划加载失败"
        facts={<span>GET /plans/{planId}</span>}
        right={<IconButton icon="back" label="返回计划列表" onClick={onBack} />}
      />
      <div className="mc-plan-body">
        <div className="mc-plan-left">
          <div className="mc-plan-sec">
            <div className="mc-plan-errbar">
              <Icon name="alert" size={13} />
              <span><b>错误</b>{message}</span>
            </div>
            <div className="mc-plan-insp-actions">
              <Btn primary onClick={onRetry}>重试</Btn>
              <Btn onClick={onBack}>返回列表</Btn>
            </div>
          </div>
        </div>
      </div>
      <div className="mc-plan-foot"><span>请求失败</span></div>
    </Shell>
  );
}
