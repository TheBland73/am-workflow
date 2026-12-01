/** 运行页的「参数」面板：读运行级配置、改完保存；下方是背景材料的增删查。
 *
 * 后端只允许在运行开始前或有确认点挂起时改配置（`EDITABLE_RUN_STATUSES`），
 * 所以 `editable=false` 时整块置为只读，并说明为什么不能改。
 */

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Btn, Empty, Section } from "./kit";
import { suitsDiscussion } from "./meeting-roles";
import {
  RunConfigForm,
  configStateFrom,
  configStateToRunConfig,
  emptyConfigState,
  type ConfigFormState,
} from "./run-config-form";

export function RunConfigPane({ runId, templateKey }: { runId: string; templateKey?: string }) {
  const client = useQueryClient();
  const definition = useQuery({
    queryKey: ["template", templateKey],
    queryFn: () => api.templateDefinition(templateKey as string),
    enabled: !!templateKey,
  });
  const config = useQuery({ queryKey: ["run-config", runId], queryFn: () => api.runConfig(runId) });
  const materials = useQuery({ queryKey: ["materials", runId], queryFn: () => api.listMaterials(runId) });
  const templates = useQuery({ queryKey: ["templates"], queryFn: api.templates });

  const [state, setState] = useState<ConfigFormState>(() => emptyConfigState());
  const [dirty, setDirty] = useState(false);
  const seeded = useRef("");
  const [draft, setDraft] = useState({ name: "", content: "" });
  const [openMaterial, setOpenMaterial] = useState<{ name: string; content: string } | null>(null);

  useEffect(() => {
    if (!config.data || !definition.data) return;
    const signature = `${config.data.run_id}:${JSON.stringify(config.data.config ?? {})}`;
    if (seeded.current === signature) return;
    setState(configStateFrom(definition.data, config.data.config));
    seeded.current = signature;
    setDirty(false);
  }, [config.data, definition.data]);

  const save = useMutation({
    mutationFn: () => api.patchRunConfig(runId, configStateToRunConfig(state, definition.data)),
    onSuccess: (payload) => {
      seeded.current = `${payload.run_id}:${JSON.stringify(payload.config ?? {})}`;
      setDirty(false);
      client.invalidateQueries({ queryKey: ["run-config", runId] });
      client.invalidateQueries({ queryKey: ["snapshot", runId] });
    },
  });

  const addMaterial = useMutation({
    mutationFn: () =>
      api.addMaterial(runId, {
        ...(draft.name.trim() ? { name: draft.name.trim() } : {}),
        content: draft.content.trim(),
      }),
    onSuccess: () => {
      setDraft({ name: "", content: "" });
      client.invalidateQueries({ queryKey: ["materials", runId] });
    },
  });

  const editable = config.data?.editable ?? false;
  const chars = draft.content.trim().length;
  const overLimit = !!materials.data && materials.data.total_chars + chars > materials.data.max_chars;

  if (config.isError) {
    return <Empty title="读不到运行级配置" hint={(config.error as Error).message} />;
  }

  return (
    <div className="mc-cfg-pane">
      <div className="mc-sec-head">
        <span className="mc-sec-title">参数</span>
        <span className="mc-sec-note">
          {editable
            ? "改动只写进还没开始的会议节点；已经开过会的节点沿用它开始时的参数。"
            : "运行已开始且没有挂起的确认点，配置当前只读。"}
        </span>
      </div>

      <RunConfigForm
        definition={definition.data}
        state={state}
        disabled={!editable || save.isPending}
        onChange={(next) => {
          setState(next);
          setDirty(true);
        }}
        rosterOptions={(templates.data?.items ?? [])
          .filter(suitsDiscussion)
          .map((template) => ({
            value: template.role_key,
            label: `${template.name}（${template.role_key}）`,
          }))}
      />

      <div className="mc-cfg-actions">
        <Btn primary disabled={!editable || !dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "保存中…" : "保存参数"}
        </Btn>
        {dirty ? <span className="mc-hint">有未保存的改动</span> : null}
        {save.isError ? <span className="mc-hint is-bad">{(save.error as Error).message}</span> : null}
      </div>

      <Section label="背景材料" />
      <div className="mc-hint" style={{ marginBottom: 8 }}>
        {materials.data
          ? `${materials.data.items.length} 份 · ${materials.data.total_chars} / ${materials.data.max_chars} 字`
          : "—"}
      </div>
      {(materials.data?.items ?? []).map((item) => (
        <button
          key={item.name}
          type="button"
          className="mc-mat-row"
          onClick={async () => {
            const payload = await api.readMaterial(runId, item.name);
            setOpenMaterial(payload);
          }}
        >
          <span className="mc-mat-name">{item.name}</span>
          <span className="mc-mat-chars">{item.chars} 字</span>
        </button>
      ))}
      {openMaterial ? (
        <div className="mc-mat-view">
          <div className="mc-mat-view-head">
            <span>{openMaterial.name}</span>
            <Btn onClick={() => setOpenMaterial(null)}>收起</Btn>
          </div>
          <pre>{openMaterial.content}</pre>
        </div>
      ) : null}

      <div className="mc-mat">
        <div className="mc-mat-head">
          <input
            className="mc-field"
            value={draft.name}
            placeholder="材料名（可留空，后端自动编号）"
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          />
          <Btn
            disabled={!chars || overLimit || addMaterial.isPending}
            onClick={() => addMaterial.mutate()}
          >
            {addMaterial.isPending ? "上传中…" : "添加"}
          </Btn>
        </div>
        <textarea
          className="mc-field"
          rows={4}
          value={draft.content}
          placeholder="粘需求原文、接口文档或报错日志；会议会把它当背景材料。"
          onChange={(event) => setDraft({ ...draft, content: event.target.value })}
        />
        <div className={`mc-hint${overLimit ? " is-bad" : ""}`}>
          {overLimit ? "超出材料总字数上限" : `${chars} 字`}
        </div>
        {addMaterial.isError ? (
          <div className="mc-hint is-bad">{(addMaterial.error as Error).message}</div>
        ) : null}
      </div>
    </div>
  );
}
