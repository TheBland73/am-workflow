import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import type { AgentTemplate, ModelEntry, Provider, RemoteModel } from "../../api/types";
import { Btn, Chip, Dot, Empty, KV, Section } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { capsOf } from "./format";
import { ModelSkeleton } from "./list";

/** 右栏：供应商详情、模型表格与检视器；请求、选中态与动作都由父页面持有。 */

export type InlineDiscoveryProps = {
  items: RemoteModel[];
  pending: boolean;
  failed: boolean;
  errorMessage: string;
  importing: boolean;
  onRetry: () => void;
  onImportAll: (names: string[]) => void;
  onOpenSheet: () => void;
};

export function ProviderDetailPane({
  providersLoading,
  providersError,
  onRetryProviders,
  selectedProvider,
  modelsLoading,
  modelsError,
  onRetryModels,
  providerModels,
  selectedModel,
  boundTemplates,
  testPending,
  deleteProviderPending,
  deleteModelPending,
  confirmProviderId,
  confirmModelId,
  discovery,
  onTest,
  onEditProvider,
  onOpenKeySheet,
  onDeleteProvider,
  onOpenRemoteSheet,
  onNewModel,
  onEditModel,
  onSelectModel,
  onDeleteModel,
  onSetDefault,
  onModelKeyDown,
  onClearFilters,
}: {
  providersLoading: boolean;
  providersError: string | null;
  onRetryProviders: () => void;
  selectedProvider: Provider | null;
  modelsLoading: boolean;
  modelsError: string | null;
  onRetryModels: () => void;
  providerModels: ModelEntry[];
  selectedModel: ModelEntry | null;
  boundTemplates: AgentTemplate[];
  testPending: boolean;
  deleteProviderPending: boolean;
  deleteModelPending: boolean;
  confirmProviderId: number | null;
  confirmModelId: number | null;
  discovery: InlineDiscoveryProps;
  onTest: (providerId: number, modelId?: number) => void;
  onEditProvider: (provider: Provider) => void;
  onOpenKeySheet: (provider: Provider) => void;
  onDeleteProvider: (provider: Provider) => void;
  onOpenRemoteSheet: (providerId: number) => void;
  onNewModel: (providerId: number) => void;
  onEditModel: (providerId: number, model: ModelEntry) => void;
  onSelectModel: (modelId: number) => void;
  onDeleteModel: (model: ModelEntry) => void;
  onSetDefault: (model: ModelEntry) => void;
  onModelKeyDown: (event: ReactKeyboardEvent<HTMLDivElement>) => void;
  onClearFilters: () => void;
}) {
  return (
    <>
      <div className="mc-prov-detail">
        {providersLoading ? (
          <div className="mc-prov-skel-detail">
            <span className="mc-skel mc-skel-h14 mc-skel-w180 mc-skel-block-10" />
            <span className="mc-skel mc-skel-h9 mc-skel-w260 mc-skel-block-18" />
            <ModelSkeleton />
          </div>
        ) : providersError !== null ? (
          <div className="mc-prov-error mc-prov-error-page">
            <Icon name="alert" size={15} />
            <div>
              <b>供应商读取失败</b>
              <span>{providersError}</span>
              <div>
                <Btn onClick={onRetryProviders}>重试</Btn>
              </div>
            </div>
          </div>
        ) : selectedProvider === null ? (
          <div className="mc-prov-emptywrap">
            <Empty
              icon="filter"
              title="没有匹配的供应商"
              hint="左侧筛选把当前供应商排除了。"
            />
            <div className="mc-prov-emptyacts">
              <Btn onClick={onClearFilters}>清空筛选</Btn>
            </div>
          </div>
        ) : (
          <>
            <div className="mc-prov-dhead">
              <div className="mc-prov-dtitle">
                <div className="mc-prov-dname">
                  <b>{selectedProvider.name}</b>
                  <Chip tone={selectedProvider.enabled ? "ok" : "warn"}>
                    {selectedProvider.enabled ? "启用" : "停用"}
                  </Chip>
                </div>
                <div className="mc-prov-dsub">{selectedProvider.base_url}</div>
                <div className="mc-prov-facts">
                  <span>{selectedProvider.protocol}</span>
                  <span className={selectedProvider.has_key ? undefined : "is-off"}>
                    密钥 {selectedProvider.has_key ? "已配置" : "未配置"}
                  </span>
                  <span>超时 {selectedProvider.timeout_s}s</span>
                  <span>并发 {selectedProvider.max_concurrency}</span>
                  <span>模型 {providerModels.length}</span>
                </div>
              </div>
              <div className="mc-prov-acts">
                <Btn
                  onClick={() =>
                    onTest(
                      selectedProvider.id,
                      providerModels.find((model) => model.enabled)?.id,
                    )
                  }
                  disabled={testPending}
                >
                  <Icon name="bolt" size={12} />
                  {testPending ? "检查中…" : "健康检查"}
                </Btn>
                <Btn onClick={() => onEditProvider(selectedProvider)}>编辑</Btn>
                <Btn onClick={() => onOpenKeySheet(selectedProvider)}>保存密钥</Btn>
                <button
                  type="button"
                  className={`mc-btn${confirmProviderId === selectedProvider.id ? " is-danger" : ""}`}
                  onClick={() => onDeleteProvider(selectedProvider)}
                  disabled={deleteProviderPending}
                >
                  {confirmProviderId === selectedProvider.id ? "确认删除？" : "删除"}
                </button>
              </div>
            </div>

            <div className="mc-prov-mtools">
              <Section label={`模型 · ${providerModels.length}`} />
              <div className="mc-prov-tools">
                <Btn
                  onClick={() => onOpenRemoteSheet(selectedProvider.id)}
                  disabled={selectedProvider.protocol !== "openai_chat"}
                >
                  <Icon name="download" size={12} />
                  拉取模型
                </Btn>
                <Btn primary onClick={() => onNewModel(selectedProvider.id)}>
                  <Icon name="plus" size={12} />
                  新增模型
                </Btn>
              </div>
            </div>

            {modelsLoading ? (
              <ModelSkeleton />
            ) : modelsError !== null ? (
              <div className="mc-prov-error">
                <Icon name="alert" size={15} />
                <div>
                  <b>模型读取失败</b>
                  <span>{modelsError}</span>
                  <div>
                    <Btn onClick={onRetryModels}>重试</Btn>
                  </div>
                </div>
              </div>
            ) : providerModels.length === 0 ? (
              <div className="mc-prov-emptywrap">
                <Empty
                  icon="layers"
                  title="这个供应商还没有模型"
                  hint="可以拉取远程模型清单，或手动补齐上下文与能力参数。"
                />
                <div className="mc-prov-emptyacts">
                  <Btn primary onClick={() => onNewModel(selectedProvider.id)}>
                    新增模型
                  </Btn>
                  <Btn
                    onClick={() => onOpenRemoteSheet(selectedProvider.id)}
                    disabled={selectedProvider.protocol !== "openai_chat"}
                  >
                    拉取模型
                  </Btn>
                </div>
                <InlineDiscovery provider={selectedProvider} {...discovery} />
              </div>
            ) : (
              <div className="mc-prov-models" role="listbox" tabIndex={0} onKeyDown={onModelKeyDown}>
                <div className="mc-prov-mcols" aria-hidden="true">
                  <span>模型</span>
                  <span>显示名</span>
                  <span className="is-num">上下文</span>
                  <span className="is-num">输出</span>
                  <span>能力</span>
                </div>
                {providerModels.map((model) => {
                  const on = model.id === selectedModel?.id;
                  return (
                    <div
                      role="option"
                      aria-selected={on}
                      key={model.id}
                      className={`mc-prov-mrow${on ? " is-on" : ""}`}
                      onClick={() => onSelectModel(model.id)}
                      onDoubleClick={() => onEditModel(model.provider_id, model)}
                    >
                      <span className="mc-prov-model">{model.model_name}</span>
                      <span className="mc-prov-display">{model.display_name || "—"}</span>
                      <span className="mc-prov-num">{model.context_window}</span>
                      <span className="mc-prov-num">{model.max_output_tokens}</span>
                      <span className="mc-prov-capwrap">
                        {capsOf(model).length === 0 ? (
                          <span className="mc-faint">—</span>
                        ) : (
                          capsOf(model).map((cap) => (
                            <span className="mc-mono" key={cap}>
                              {cap}
                            </span>
                          ))
                        )}
                        {model.enabled ? null : <Chip tone="warn">停用</Chip>}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </div>

      {/* 检视器：选中的模型 */}
      {selectedModel === null ? null : (
        <aside className="mc-inspector">
          <div className="mc-prov-insp-head">
            <Dot tone={selectedModel.enabled ? "ok" : "idle"} />
            <b>{selectedModel.model_name}</b>
          </div>
          <div className="mc-prov-dsub">{selectedModel.display_name || "未设置显示名"}</div>

          <div className="mc-prov-actions">
            <div className="mc-prov-actions-row">
              <Btn
                onClick={() => onTest(selectedModel.provider_id, selectedModel.id)}
                disabled={testPending}
              >
                健康检查
              </Btn>
              <Btn onClick={() => onEditModel(selectedModel.provider_id, selectedModel)}>编辑</Btn>
            </div>
            <Btn primary onClick={() => onSetDefault(selectedModel)}>
              设为默认模型
            </Btn>
            <button
              type="button"
              className={`mc-btn${confirmModelId === selectedModel.id ? " is-danger" : ""}`}
              onClick={() => onDeleteModel(selectedModel)}
              disabled={deleteModelPending}
            >
              {confirmModelId === selectedModel.id ? "确认删除这个模型？" : "删除模型"}
            </button>
          </div>

          <Section label="参数" />
          <KV k="上下文窗口" v={<span className="mc-num">{selectedModel.context_window}</span>} />
          <KV k="最大输出" v={<span className="mc-num">{selectedModel.max_output_tokens}</span>} />
          <KV
            k="输入价"
            v={
              <span className="mc-num">
                {selectedModel.price_in === null ? "未设置" : selectedModel.price_in}
              </span>
            }
          />
          <KV
            k="输出价"
            v={
              <span className="mc-num">
                {selectedModel.price_out === null ? "未设置" : selectedModel.price_out}
              </span>
            }
          />

          <Section label="能力" />
          <div className="mc-prov-chipwrap">
            {capsOf(selectedModel).length === 0 ? (
              <span className="mc-faint">未声明任何能力</span>
            ) : (
              capsOf(selectedModel).map((cap) => (
                <Chip key={cap} tone="on">
                  {cap}
                </Chip>
              ))
            )}
          </div>

          <Section label="绑定的角色" />
          {boundTemplates.length === 0 ? (
            <div className="mc-faint">没有角色把它作为默认模型。</div>
          ) : (
            <div className="mc-prov-chipwrap">
              {boundTemplates.map((template) => (
                <Chip key={template.id} tone="ok">
                  {template.name}
                </Chip>
              ))}
            </div>
          )}
        </aside>
      )}
    </>
  );
}

/* ── 供应商下没有模型时的自动发现 ──────────────────────────────── */

export function InlineDiscovery({
  provider,
  items,
  pending,
  failed,
  errorMessage,
  importing,
  onRetry,
  onImportAll,
  onOpenSheet,
}: {
  provider: Provider;
  items: RemoteModel[];
  pending: boolean;
  failed: boolean;
  errorMessage: string;
  importing: boolean;
  onRetry: () => void;
  onImportAll: (names: string[]) => void;
  onOpenSheet: () => void;
}) {
  if (provider.protocol !== "openai_chat") {
    return <div className="mc-prov-discovery">该协议不支持自动读取模型，请手动新增。</div>;
  }
  if (pending) return <div className="mc-prov-discovery">正在读取该供应商的模型列表…</div>;
  if (failed) {
    return (
      <div className="mc-prov-discovery is-bad">
        <span>读取模型失败：{errorMessage || "请求失败"}</span>
        <Btn onClick={onRetry}>重试</Btn>
      </div>
    );
  }

  if (items.length === 0) {
    return <div className="mc-prov-discovery">供应商未返回任何模型，请点「新增模型」手动填写。</div>;
  }

  const names = items.slice(0, 6).map((item) => item.id).join("、");
  const rest = items.length > 6 ? ` 等 ${items.length} 个` : "";
  return (
    <div className="mc-prov-discovery">
      <span>
        远程读到 {names}
        {rest}
      </span>
      <Btn onClick={onOpenSheet} disabled={importing}>
        挑选导入
      </Btn>
      <Btn
        primary
        disabled={importing}
        onClick={() => onImportAll(items.map((item) => item.id))}
      >
        {importing ? "导入中…" : "全部导入"}
      </Btn>
    </div>
  );
}
