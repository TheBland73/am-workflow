import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import type { Provider } from "../../api/types";
import { Btn, Dot, Empty } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";

/** 供应商清单：左栏的骨架屏、四态与行选择；数据与选中态由父页面传入。 */

/* ── 骨架 ──────────────────────────────────────────────────────── */

export function ProviderSkeleton() {
  return (
    <div aria-busy="true">
      {[0, 1, 2, 3, 4, 5].map((index) => (
        <div className="mc-prov-skel" key={index}>
          <span className="mc-skel mc-skel-h9 mc-skel-w68" />
          <span className="mc-skel mc-skel-h9 mc-skel-w46" />
          <span className="mc-skel mc-skel-h9 mc-skel-w18 mc-skel-end" />
        </div>
      ))}
    </div>
  );
}

export function ModelSkeleton() {
  return (
    <div aria-busy="true">
      {[0, 1, 2, 3].map((index) => (
        <div className="mc-prov-skel-row" key={index}>
          <span className="mc-skel mc-skel-h9 mc-skel-w56" />
          <span className="mc-skel mc-skel-h9 mc-skel-w44" />
          <span className="mc-skel mc-skel-h9 mc-skel-w32 mc-skel-end" />
          <span className="mc-skel mc-skel-h9 mc-skel-w32 mc-skel-end" />
        </div>
      ))}
    </div>
  );
}

/* ── 左栏清单 ──────────────────────────────────────────────────── */

export function ProviderList({
  loading,
  error,
  total,
  rows,
  selectedId,
  onSelect,
  onEdit,
  onRetry,
  onNew,
  onClearFilters,
  onKeyDown,
}: {
  loading: boolean;
  error: string | null;
  total: number;
  rows: Provider[];
  selectedId: number | null;
  onSelect: (providerId: number) => void;
  onEdit: (provider: Provider) => void;
  onRetry: () => void;
  onNew: () => void;
  onClearFilters: () => void;
  onKeyDown: (event: ReactKeyboardEvent<HTMLDivElement>) => void;
}) {
  return loading ? (
    <ProviderSkeleton />
  ) : error !== null ? (
    <div className="mc-prov-error">
      <Icon name="alert" size={15} />
      <div>
        <b>供应商读取失败</b>
        <span>{error}</span>
        <div>
          <Btn onClick={onRetry}>重试</Btn>
        </div>
      </div>
    </div>
  ) : total === 0 ? (
    <div className="mc-prov-emptywrap">
      <Empty
        icon="providers"
        title="还没有供应商"
        hint="先接入一个 OpenAI 兼容服务，或从预设一键创建。"
      />
      <div className="mc-prov-emptyacts">
        <Btn primary onClick={onNew}>
          新增供应商
        </Btn>
      </div>
    </div>
  ) : rows.length === 0 ? (
    <div className="mc-prov-emptywrap">
      <Empty
        icon="filter"
        title="没有匹配的供应商"
        hint="换关键词或把状态筛选切回「全部」。"
      />
      <div className="mc-prov-emptyacts">
        <Btn onClick={onClearFilters}>清空筛选</Btn>
      </div>
    </div>
  ) : (
    <div className="mc-prov-left-scroll">
      <div className="mc-prov-cols" aria-hidden="true">
        <span />
        <span>名称 / 类型</span>
        <span className="is-num">模型</span>
        <span />
      </div>
      <div className="mc-prov-rows" role="listbox" tabIndex={0} onKeyDown={onKeyDown}>
        {rows.map((provider) => {
          const on = provider.id === selectedId;
          return (
            <div
              role="option"
              aria-selected={on}
              key={provider.id}
              className={`mc-prov-row${on ? " is-on" : ""}`}
              onClick={() => onSelect(provider.id)}
              onDoubleClick={() => onEdit(provider)}
            >
              <span className="mc-prov-dotcell">
                <Dot tone={provider.enabled ? "ok" : "idle"} />
              </span>
              <span className="mc-prov-row-main">
                <span className="mc-prov-row-name">{provider.name}</span>
                <span className="mc-prov-row-type">{provider.protocol}</span>
              </span>
              <span className="mc-prov-num">{provider.models_count}</span>
              <span />
            </div>
          );
        })}
      </div>
    </div>
  );
}
