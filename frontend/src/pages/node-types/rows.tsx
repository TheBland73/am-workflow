import type { NodeTypeField, NodeTypePort } from "../../api/types";
import { Btn, IconButton } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";

/** 端口行与配置字段行编辑器：只吃数组与回调，不碰页面状态。 */

export function PortRows({
  label,
  rows,
  onChange,
}: {
  label: string;
  rows: NodeTypePort[];
  onChange: (rows: NodeTypePort[]) => void;
}) {
  return (
    <>
      <div className="mc-nt-subhead">
        <span>{label}</span>
        <Btn
          onClick={() =>
            onChange([...rows, { key: `p${rows.length + 1}`, label: "端口", type: "any", required: false }])
          }
        >
          <Icon name="plus" size={11} />
          添加端口
        </Btn>
      </div>
      {rows.length === 0 ? (
        <div className="mc-nt-hintline">没有端口：这个类型不与上下游交换数据。</div>
      ) : (
        <div className="mc-nt-rows">
          {rows.map((row, index) => (
            <div className="mc-nt-rowitem" key={`${label}-${index}`}>
              <input
                className="mc-nt-input"
                value={row.key}
                placeholder="key"
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, key: event.target.value };
                  onChange(next);
                }}
              />
              <input
                className="mc-nt-input"
                value={row.label}
                placeholder="显示名"
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, label: event.target.value };
                  onChange(next);
                }}
              />
              <select
                className="mc-nt-select"
                value={row.type ?? "any"}
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, type: event.target.value };
                  onChange(next);
                }}
              >
                {["any", "text", "json", "file", "number"].map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="mc-nt-del"
                aria-label={`删除端口 ${row.key}`}
                onClick={() => onChange(rows.filter((_, at) => at !== index))}
              >
                <Icon name="close" size={12} />
              </button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

export function FieldRows({
  rows,
  onChange,
}: {
  rows: NodeTypeField[];
  onChange: (rows: NodeTypeField[]) => void;
}) {
  return (
    <>
      <div className="mc-nt-subhead">
        <span>配置字段（选中节点后右侧表单按这个顺序渲染）</span>
        <Btn onClick={() => onChange([...rows, { key: "", label: "", type: "text", required: false }])}>
          <Icon name="plus" size={11} />
          添加字段
        </Btn>
      </div>
      {rows.length === 0 ? (
        <div className="mc-nt-hintline">没有配置字段：这个类型开箱即用，不需要参数。</div>
      ) : (
        <div className="mc-nt-rows is-field">
          {rows.map((row, index) => (
            <div className="mc-nt-rowitem" key={`field-${index}`}>
              <input
                className="mc-nt-input"
                value={row.key}
                placeholder="key"
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, key: event.target.value };
                  onChange(next);
                }}
              />
              <input
                className="mc-nt-input"
                value={row.label}
                placeholder="显示名"
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, label: event.target.value };
                  onChange(next);
                }}
              />
              <select
                className="mc-nt-select"
                value={row.type ?? "text"}
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, type: event.target.value };
                  onChange(next);
                }}
              >
                {["text", "textarea", "number", "boolean", "select", "json"].map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
              <input
                className="mc-nt-input"
                value={row.help ?? ""}
                placeholder="说明"
                onChange={(event) => {
                  const next = [...rows];
                  next[index] = { ...row, help: event.target.value };
                  onChange(next);
                }}
              />
              <button
                type="button"
                className="mc-nt-del"
                aria-label={`删除字段 ${row.key}`}
                onClick={() => onChange(rows.filter((_, at) => at !== index))}
              >
                <Icon name="close" size={12} />
              </button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

