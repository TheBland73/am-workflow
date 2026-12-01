import { useState } from "react";
import type { NodeType, NodeTypeInput, NodeTypeKind } from "../../api/types";
import { Btn, IconButton } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { NodePreview } from "../../ui/mac/graph/node-preview";
import { FieldRows, PortRows } from "./rows";
import { draftOf, emptyDraft, useEscape } from "./shared";

/** 新建 / 编辑节点类型的抽屉。 */

export function TypeSheet({
  target,
  kinds,
  executors,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  target: NodeType | "new";
  kinds: { key: string; label: string }[];
  executors: { key: string; label: string; desc: string }[];
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (body: NodeTypeInput) => void;
}) {
  useEscape(onClose);
  const editing = target !== "new";
  const [draft, setDraft] = useState<NodeTypeInput>(() =>
    editing ? draftOf(target) : emptyDraft(kinds[0]?.key ?? "exec", executors[0]?.key ?? "prompt"),
  );

  const patch = (next: Partial<NodeTypeInput>) => setDraft((current) => ({ ...current, ...next }));

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="mc-sheet" role="dialog" aria-modal="true" aria-label={editing ? `编辑 ${draft.name}` : "新建节点类型"} style={{ width: 680 }}>
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{editing ? `编辑类型 · ${draft.type_key}` : "新建节点类型"}</div>
            <div className="mc-prov-sheet-sub">
              端口决定连线校验，配置字段决定右侧表单；执行逻辑由所选原语决定，类型本身不含代码。
            </div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          <div className="mc-nt-form">
            <div className="mc-nt-two">
              <div className="mc-nt-field">
                <label htmlFor="nt-name">名称</label>
                <input
                  id="nt-name"
                  className="mc-nt-input"
                  value={draft.name}
                  placeholder="例：安全扫描"
                  onChange={(event) => patch({ name: event.target.value })}
                />
              </div>
              <div className="mc-nt-field">
                <label htmlFor="nt-key">type_key</label>
                <input
                  id="nt-key"
                  className="mc-nt-input"
                  value={draft.type_key ?? ""}
                  placeholder="team.security_scan"
                  disabled={editing}
                  onChange={(event) => patch({ type_key: event.target.value })}
                />
              </div>
            </div>

            <div className="mc-nt-two">
              <div className="mc-nt-field">
                <label htmlFor="nt-kind">类别</label>
                <select
                  id="nt-kind"
                  className="mc-nt-select"
                  value={draft.kind}
                  onChange={(event) => patch({ kind: event.target.value as NodeTypeKind })}
                >
                  {kinds.map((kind) => (
                    <option key={kind.key} value={kind.key}>
                      {kind.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="mc-nt-field">
                <label htmlFor="nt-exec">执行原语</label>
                <select
                  id="nt-exec"
                  className="mc-nt-select"
                  value={draft.executor_key}
                  onChange={(event) => patch({ executor_key: event.target.value })}
                >
                  {executors.map((executor) => (
                    <option key={executor.key} value={executor.key}>
                      {executor.label} · {executor.key}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="mc-nt-hintline">
              {executors.find((executor) => executor.key === draft.executor_key)?.desc ?? ""}
            </div>

            <div className="mc-nt-two">
              <div className="mc-nt-field">
                <label htmlFor="nt-group">分组</label>
                <input
                  id="nt-group"
                  className="mc-nt-input"
                  value={String(draft.ui?.group ?? "")}
                  placeholder="入口与出口 / 规划 / 执行 / 控制 / 判定 / 人工 / 状态与记忆 / 治理"
                  onChange={(event) => patch({ ui: { ...(draft.ui ?? {}), group: event.target.value } })}
                />
              </div>
              <div className="mc-nt-field">
                <label htmlFor="nt-desc">说明</label>
                <input
                  id="nt-desc"
                  className="mc-nt-input"
                  value={draft.description ?? ""}
                  placeholder="一句话说清它做什么"
                  onChange={(event) => patch({ description: event.target.value })}
                />
              </div>
            </div>

            <PortRows label="输入端口" rows={draft.inputs ?? []} onChange={(rows) => patch({ inputs: rows })} />
            <PortRows label="输出端口" rows={draft.outputs ?? []} onChange={(rows) => patch({ outputs: rows })} />
            <FieldRows rows={draft.config ?? []} onChange={(rows) => patch({ config: rows })} />

            {error ? <div className="mc-prov-sheet-err">{error}</div> : null}
          </div>
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose}>取消</Btn>
          <Btn primary disabled={busy} onClick={() => onSubmit(draft)}>
            {busy ? "保存中…" : editing ? "保存" : "创建"}
          </Btn>
        </div>
      </div>
    </div>
  );
}

