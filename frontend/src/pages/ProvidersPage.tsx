import { useEffect, useMemo, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ModelEntry, Provider } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, IconButton, PageHeader, SearchBox, Seg } from "../ui/mac/kit";
import { clamp, readSize, writeSize, SplitHandle } from "../ui/mac/split";
import "../ui/mac/providers.css";

import {
  FILTERS,
  intOr,
  priceOrNull,
  type ModelFormValues,
  type Notice,
  type ProviderFormValues,
  type StatusFilter,
} from "./providers/format";
import { ProviderList } from "./providers/list";
import { ProviderDetailPane, type InlineDiscoveryProps } from "./providers/editor";
import { DefaultSheet, ModelSheet, RemoteSheet } from "./providers/model-sheet";
import { KeySheet, ProviderSheet } from "./providers/preset-sheet";

/* ── 页面 ──────────────────────────────────────────────────────── */

export default function ProvidersPage() {
  const client = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [keyword, setKeyword] = useState("");
  const [selectedProviderId, setSelectedProviderId] = useState<number | null>(null);
  const [selectedModelId, setSelectedModelId] = useState<number | null>(null);
  // 左栏宽度可拖，尺寸记在 localStorage
  const [leftW, setLeftW] = useState(() => readSize("am.prov.leftW", 296));
  const [notice, setNotice] = useState<Notice | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [providerSheet, setProviderSheet] = useState<{ edit: Provider | null } | null>(null);
  const [modelSheet, setModelSheet] = useState<{ providerId: number; edit: ModelEntry | null } | null>(null);
  const [keySheet, setKeySheet] = useState<Provider | null>(null);
  const [remoteSheet, setRemoteSheet] = useState<{ providerId: number } | null>(null);
  const [defaultSheet, setDefaultSheet] = useState<ModelEntry | null>(null);
  const [confirmProviderId, setConfirmProviderId] = useState<number | null>(null);
  const [confirmModelId, setConfirmModelId] = useState<number | null>(null);

  const providersQuery = useQuery({ queryKey: ["providers"], queryFn: api.providers });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: () => api.models() });
  const presetsQuery = useQuery({ queryKey: ["presets"], queryFn: api.presets });
  const templatesQuery = useQuery({ queryKey: ["templates"], queryFn: api.templates });

  const providers = providersQuery.data?.items ?? [];
  const allModels = modelsQuery.data?.items ?? [];
  const presets = presetsQuery.data?.presets ?? [];
  const templates = templatesQuery.data?.items ?? [];

  const refresh = () => {
    client.invalidateQueries({ queryKey: ["providers"] });
    client.invalidateQueries({ queryKey: ["models"] });
  };

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const test = useMutation({
    mutationFn: (vars: { providerId: number; modelId?: number }) =>
      api.testProvider(vars.providerId, vars.modelId),
    onSuccess: (result) => {
      const latency = typeof result.latency_ms === "number" ? `（${result.latency_ms} ms）` : "";
      setNotice({
        tone: result.ok ? "ok" : "bad",
        text: `${result.ok ? "连接正常" : "连接失败"}：${result.message || "无返回信息"}${latency}`,
      });
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `健康检查失败：${error.message}` }),
  });

  const saveProvider = useMutation({
    mutationFn: (vars: { id: number | null; body: Record<string, unknown> }) =>
      vars.id === null ? api.createProvider(vars.body) : api.patchProvider(vars.id, vars.body),
    onSuccess: (result, vars) => {
      refresh();
      const created = result.models_created ?? 0;
      setNotice({
        tone: "ok",
        text:
          vars.id === null
            ? created > 0
              ? `供应商已创建，已按预设写入 ${created} 个模型`
              : "供应商已创建"
            : "供应商已保存",
      });
      setProviderSheet(null);
      setFormError(null);
      setSelectedProviderId(result.id);
    },
    onError: (error: Error) => setFormError(`保存失败：${error.message}`),
  });

  const saveModel = useMutation({
    mutationFn: (vars: { id: number | null; body: Record<string, unknown> }) =>
      vars.id === null ? api.createModel(vars.body) : api.patchModel(vars.id, vars.body),
    onSuccess: (result, vars) => {
      refresh();
      setNotice({ tone: "ok", text: vars.id === null ? "模型已添加" : "模型已保存" });
      setModelSheet(null);
      setFormError(null);
      setSelectedModelId(result.id);
    },
    onError: (error: Error) => setFormError(`保存失败：${error.message}`),
  });

  const removeProvider = useMutation({
    mutationFn: (id: number) => api.deleteProvider(id),
    onSuccess: (_data, id) => {
      refresh();
      client.invalidateQueries({ queryKey: ["remote-models", id] });
      setNotice({ tone: "ok", text: "供应商及其模型已删除" });
      setConfirmProviderId(null);
      if (selectedProviderId === id) {
        setSelectedProviderId(null);
        setSelectedModelId(null);
      }
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `删除失败：${error.message}` }),
  });

  const removeModel = useMutation({
    mutationFn: (id: number) => api.deleteModel(id),
    onSuccess: () => {
      refresh();
      setNotice({ tone: "ok", text: "模型已删除" });
      setConfirmModelId(null);
      setSelectedModelId(null);
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `删除失败：${error.message}` }),
  });

  const importModels = useMutation({
    mutationFn: (vars: { providerId: number; names: string[] }) =>
      api.importModels(vars.providerId, vars.names),
    onSuccess: (result) => {
      refresh();
      setNotice({
        tone: "ok",
        text: `已导入 ${result.created.length} 个模型，跳过已存在的 ${result.skipped.length} 个`,
      });
      setRemoteSheet(null);
      setFormError(null);
    },
    onError: (error: Error) => setFormError(`导入失败：${error.message}`),
  });

  const bindTemplate = useMutation({
    mutationFn: (vars: { templateId: number; modelId: number | null }) =>
      api.patchTemplate(vars.templateId, { default_model_id: vars.modelId }),
    onSuccess: (_result, vars) => {
      client.invalidateQueries({ queryKey: ["templates"] });
      setNotice({
        tone: "ok",
        text: vars.modelId === null ? "已解除该角色的默认模型" : "已设为该角色的默认模型",
      });
      setFormError(null);
    },
    onError: (error: Error) => setFormError(`绑定失败：${error.message}`),
  });

  const rows = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return providers.filter((provider) => {
      const byStatus =
        statusFilter === "all" ? true : statusFilter === "on" ? provider.enabled : !provider.enabled;
      if (!byStatus) return false;
      if (!kw) return true;
      return (
        provider.name.toLowerCase().includes(kw) ||
        provider.protocol.toLowerCase().includes(kw) ||
        provider.base_url.toLowerCase().includes(kw)
      );
    });
  }, [providers, statusFilter, keyword]);

  const selectedProvider = rows.find((item) => item.id === selectedProviderId) ?? rows[0] ?? null;
  const providerModels = useMemo(
    () =>
      selectedProvider === null
        ? []
        : allModels.filter((model) => model.provider_id === selectedProvider.id),
    [allModels, selectedProvider],
  );
  const selectedModel = providerModels.find((model) => model.id === selectedModelId) ?? null;
  const remoteProviderId = remoteSheet === null ? null : remoteSheet.providerId;
  const localNames = useMemo(
    () =>
      new Set(
        allModels
          .filter((model) => model.provider_id === remoteProviderId)
          .map((model) => model.model_name),
      ),
    [allModels, remoteProviderId],
  );
  const remoteProvider = remoteProviderId === null
    ? null
    : providers.find((item) => item.id === remoteProviderId) ?? null;

  // 右侧「拉取模型」抽屉：只在抽屉打开时请求，等价于原先挂载即取数
  const remoteModelsQuery = useQuery({
    queryKey: ["remote-models", remoteProviderId],
    queryFn: () => api.remoteModels(remoteProviderId as number),
    enabled: remoteProvider !== null,
    retry: false,
    staleTime: 30_000,
  });
  const remoteItems = remoteModelsQuery.data?.items ?? [];
  const remoteErrorMessage = remoteModelsQuery.isError
    ? (remoteModelsQuery.error as Error).message || "请求失败"
    : "";

  // 空模型态的内联发现：等价于原先 InlineDiscovery 挂载时取数
  const inlineProviderId = selectedProvider === null ? null : selectedProvider.id;
  const inlineRemoteQuery = useQuery({
    queryKey: ["remote-models", inlineProviderId],
    queryFn: () => api.remoteModels(inlineProviderId as number),
    enabled:
      !modelsQuery.isLoading &&
      !modelsQuery.isError &&
      selectedProvider !== null &&
      providerModels.length === 0,
    retry: false,
    staleTime: 60_000,
  });
  const inlineItems = inlineRemoteQuery.data?.items ?? [];

  const importAllInline = useMutation({
    mutationFn: (vars: { providerId: number; names: string[] }) =>
      api.importModels(vars.providerId, vars.names),
    onSuccess: (result) => {
      setNotice({
        tone: "ok",
        text: `已导入 ${result.created.length} 个模型，跳过已存在的 ${result.skipped.length} 个`,
      });
      refresh();
    },
    onError: (error: Error) => setNotice({ tone: "bad", text: `导入失败：${error.message}` }),
  });

  const boundTemplates = selectedModel === null
    ? []
    : templates.filter((template) => template.default_model_id === selectedModel.id);

  const openProviderSheet = (edit: Provider | null) => {
    setFormError(null);
    setProviderSheet({ edit });
  };
  const openModelSheet = (providerId: number, edit: ModelEntry | null) => {
    setFormError(null);
    setModelSheet({ providerId, edit });
  };
  const openRemoteSheet = (providerId: number) => {
    setFormError(null);
    setRemoteSheet({ providerId });
  };

  function submitProvider(values: ProviderFormValues) {
    const editing = providerSheet ? providerSheet.edit : null;
    const body: Record<string, unknown> = {
      name: values.name.trim(),
      protocol: values.protocol,
      base_url: values.base_url.trim(),
      timeout_s: Math.max(1, intOr(values.timeout_s, 60)),
      max_concurrency: Math.max(1, intOr(values.max_concurrency, 2)),
      enabled: values.enabled,
    };
    if (values.api_key.trim()) body.api_key = values.api_key.trim();
    if (editing === null && values.preset_key) body.preset_key = values.preset_key;
    saveProvider.mutate({ id: editing === null ? null : editing.id, body });
  }

  function submitModel(values: ModelFormValues) {
    const body: Record<string, unknown> = {
      model_name: values.model_name.trim(),
      kind: values.kind,
      display_name: values.display_name.trim() || values.model_name.trim(),
      context_window: Math.max(1, intOr(values.context_window, 32000)),
      max_output_tokens: Math.max(1, intOr(values.max_output_tokens, 4096)),
      price_in: priceOrNull(values.price_in),
      price_out: priceOrNull(values.price_out),
      cap_tools: values.cap_tools,
      cap_json: values.cap_json,
      cap_vision: values.cap_vision,
      enabled: values.enabled,
    };
    if (modelSheet === null) return;
    if (modelSheet.edit === null) body.provider_id = modelSheet.providerId;
    saveModel.mutate({ id: modelSheet.edit === null ? null : modelSheet.edit.id, body });
  }

  function onProviderKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    if (rows.length === 0) return;
    event.preventDefault();
    const current = rows.findIndex((item) => item.id === selectedProvider?.id);
    const step = event.key === "ArrowDown" ? 1 : -1;
    const next = current < 0 ? 0 : (current + step + rows.length) % rows.length;
    setSelectedProviderId(rows[next].id);
    setConfirmProviderId(null);
  }

  function onModelKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    if (providerModels.length === 0) return;
    event.preventDefault();
    const current = providerModels.findIndex((item) => item.id === selectedModel?.id);
    const step = event.key === "ArrowDown" ? 1 : -1;
    const next = current < 0 ? 0 : (current + step + providerModels.length) % providerModels.length;
    setSelectedModelId(providerModels[next].id);
    setConfirmModelId(null);
  }

  const discovery: InlineDiscoveryProps = {
    items: inlineItems,
    pending: inlineRemoteQuery.isPending,
    failed: inlineRemoteQuery.isError,
    errorMessage: inlineRemoteQuery.isError
      ? (inlineRemoteQuery.error as Error).message || "请求失败"
      : "",
    importing: importAllInline.isPending,
    onRetry: () => inlineRemoteQuery.refetch(),
    onImportAll: (names) => {
      if (selectedProvider === null) return;
      importAllInline.mutate({ providerId: selectedProvider.id, names });
    },
    onOpenSheet: () => {
      if (selectedProvider === null) return;
      openRemoteSheet(selectedProvider.id);
    },
  };

  const clearFilters = () => {
    setKeyword("");
    setStatusFilter("all");
  };

  return (
    <Shell>
      <PageHeader
        title="供应商与模型"
        sub="供应商只描述「怎么连」，模型只描述「调什么、有什么能力」。密钥加密落盘，只显示是否已配置。"
        right={
          <div className="mc-prov-tools">
            <Seg items={FILTERS} value={statusFilter} onChange={setStatusFilter} />
            <SearchBox value={keyword} onChange={setKeyword} placeholder="搜索名称 / 协议 / 地址" width={190} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => {
                providersQuery.refetch();
                modelsQuery.refetch();
                presetsQuery.refetch();
                templatesQuery.refetch();
              }}
            />
            <Btn primary onClick={() => openProviderSheet(null)}>
              新增供应商
            </Btn>
          </div>
        }
      />

      <div className="mc-body">
        {/* 左栏：供应商清单 */}
        <div className="mc-prov-left" style={{ width: leftW }}>
          <ProviderList
            loading={providersQuery.isLoading}
            error={
              providersQuery.isError
                ? (providersQuery.error as Error).message || "请求失败"
                : null
            }
            total={providers.length}
            rows={rows}
            selectedId={selectedProvider === null ? null : selectedProvider.id}
            onSelect={(providerId) => {
              setSelectedProviderId(providerId);
              setConfirmProviderId(null);
              setConfirmModelId(null);
            }}
            onEdit={openProviderSheet}
            onRetry={() => providersQuery.refetch()}
            onNew={() => openProviderSheet(null)}
            onClearFilters={clearFilters}
            onKeyDown={onProviderKeyDown}
          />
        </div>

        {/* 右栏：供应商详情 + 模型清单 */}
        <SplitHandle
          orientation="v"
          label="调整供应商列表宽度"
          onDelta={(delta) =>
            setLeftW((current) => {
              const next = clamp(current + delta, 220, 460);
              writeSize("am.prov.leftW", next);
              return next;
            })
          }
        />

        <ProviderDetailPane
          providersLoading={providersQuery.isLoading}
          providersError={
            providersQuery.isError
              ? (providersQuery.error as Error).message || "请求失败"
              : null
          }
          onRetryProviders={() => providersQuery.refetch()}
          selectedProvider={selectedProvider}
          modelsLoading={modelsQuery.isLoading}
          modelsError={
            modelsQuery.isError
              ? (modelsQuery.error as Error).message || "请求失败"
              : null
          }
          onRetryModels={() => modelsQuery.refetch()}
          providerModels={providerModels}
          selectedModel={selectedModel}
          boundTemplates={boundTemplates}
          testPending={test.isPending}
          deleteProviderPending={removeProvider.isPending}
          deleteModelPending={removeModel.isPending}
          confirmProviderId={confirmProviderId}
          confirmModelId={confirmModelId}
          discovery={discovery}
          onTest={(providerId, modelId) => test.mutate({ providerId, modelId })}
          onEditProvider={openProviderSheet}
          onOpenKeySheet={setKeySheet}
          onDeleteProvider={(provider) => {
            if (confirmProviderId === provider.id) {
              removeProvider.mutate(provider.id);
              return;
            }
            setConfirmProviderId(provider.id);
            setConfirmModelId(null);
          }}
          onOpenRemoteSheet={openRemoteSheet}
          onNewModel={(providerId) => openModelSheet(providerId, null)}
          onEditModel={openModelSheet}
          onSelectModel={(modelId) => {
            setSelectedModelId(modelId);
            setConfirmModelId(null);
          }}
          onDeleteModel={(model) => {
            if (confirmModelId === model.id) {
              removeModel.mutate(model.id);
              return;
            }
            setConfirmModelId(model.id);
          }}
          onSetDefault={(model) => {
            setFormError(null);
            setDefaultSheet(model);
          }}
          onModelKeyDown={onModelKeyDown}
          onClearFilters={clearFilters}
        />
      </div>

      <div className="mc-prov-foot">
        <span>
          <b>{providers.length}</b> 个供应商 · <b>{allModels.length}</b> 个模型 · 选中模型可在右侧设为默认、↑↓ 切换、双击编辑
        </span>
        <span className="mc-prov-foot-right">
          {test.isPending ? <span>健康检查中…</span> : null}
          {notice ? <span className={notice.tone === "bad" ? "is-bad" : "is-ok"}>{notice.text}</span> : null}
        </span>
      </div>

      {providerSheet ? (
        <ProviderSheet
          edit={providerSheet.edit}
          presets={presets}
          busy={saveProvider.isPending}
          error={formError}
          onClose={() => {
            setProviderSheet(null);
            setFormError(null);
          }}
          onSubmit={submitProvider}
        />
      ) : null}

      {modelSheet ? (
        <ModelSheet
          edit={modelSheet.edit}
          busy={saveModel.isPending}
          error={formError}
          onClose={() => {
            setModelSheet(null);
            setFormError(null);
          }}
          onSubmit={submitModel}
        />
      ) : null}

      {keySheet ? (
        <KeySheet
          provider={keySheet}
          busy={saveProvider.isPending}
          error={formError}
          onClose={() => {
            setKeySheet(null);
            setFormError(null);
          }}
          onSubmit={(apiKey) =>
            saveProvider.mutate(
              { id: keySheet.id, body: { api_key: apiKey } },
              {
                onSuccess: () => {
                  setNotice({ tone: "ok", text: apiKey ? "密钥已保存" : "密钥已清空" });
                  setKeySheet(null);
                  setFormError(null);
                },
              },
            )
          }
        />
      ) : null}

      {remoteSheet && remoteProvider ? (
        <RemoteSheet
          provider={remoteProvider}
          localNames={localNames}
          items={remoteItems}
          pending={remoteModelsQuery.isPending}
          failed={remoteModelsQuery.isError}
          errorMessage={remoteErrorMessage}
          fetching={remoteModelsQuery.isFetching}
          busy={importModels.isPending}
          error={formError}
          onClose={() => {
            setRemoteSheet(null);
            setFormError(null);
          }}
          onRetry={() => remoteModelsQuery.refetch()}
          onImport={(names) => importModels.mutate({ providerId: remoteProvider.id, names })}
        />
      ) : null}

      {defaultSheet ? (
        <DefaultSheet
          model={defaultSheet}
          templates={templates}
          busyTemplateId={bindTemplate.isPending ? (bindTemplate.variables ? bindTemplate.variables.templateId : null) : null}
          error={formError}
          onClose={() => {
            setDefaultSheet(null);
            setFormError(null);
          }}
          onBind={(templateId, modelId) => bindTemplate.mutate({ templateId, modelId })}
        />
      ) : null}
    </Shell>
  );
}
