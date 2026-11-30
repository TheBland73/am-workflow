import { useMemo, useState } from "react";
import type { NodeType } from "../../api/types";
import { Btn } from "./kit";
import {
  filterNodeTypes,
  groupNodeTypes,
  nodeTypeGroup,
  nodeTypeLabel,
} from "./node-type-groups";
import "./node-type-picker.css";

/* 节点类型选择器：71 个类型平铺没法用，按 `ui.group` 家族分组、给一个搜索框。
 * 分组用原生 <optgroup>——键盘、读屏、系统菜单都是现成的，样式只换外壳。
 * 选项文本带 `家族 · 名称（type_key）`：同家族里「评审 / 流程评审」这种名字最容易撞。 */
export function NodeTypePicker({
  types,
  value,
  onChange,
  disabled = false,
  loading = false,
  error = null,
  label = "节点类型",
  placeholder = "选择类型…",
  hint,
}: {
  types: readonly NodeType[];
  value: string | null | undefined;
  onChange: (typeKey: string) => void;
  disabled?: boolean;
  loading?: boolean;
  error?: string | null;
  label?: string;
  placeholder?: string;
  hint?: string;
}) {
  const [keyword, setKeyword] = useState("");

  const filtered = useMemo(() => filterNodeTypes(types, keyword), [types, keyword]);
  const groups = useMemo(() => groupNodeTypes(filtered), [filtered]);
  const current = useMemo(
    () => types.find((type) => type.type_key === value) ?? null,
    [types, value],
  );
  /* 当前值被筛掉时仍要占一行，否则原生 select 会退成空白。 */
  const currentHidden = Boolean(
    current && !filtered.some((type) => type.type_key === current.type_key),
  );

  return (
    <section className="mc-ntp" aria-label={label}>
      <div className="mc-ntp-head">
        <span className="mc-ntp-label">{label}</span>
        <span className="mc-ntp-count">
          {filtered.length} / {types.length}
        </span>
      </div>

      <label className="mc-ntp-search">
        <input
          value={keyword}
          placeholder="搜索名称或 type_key"
          aria-label="搜索节点类型"
          disabled={disabled}
          onChange={(event) => setKeyword(event.target.value)}
        />
        {keyword ? (
          <button
            type="button"
            className="mc-ntp-clear"
            aria-label="清空搜索"
            onClick={() => setKeyword("")}
          >
            ×
          </button>
        ) : null}
      </label>

      {error ? (
        <p className="mc-ntp-error">类型读取失败：{error}</p>
      ) : loading ? (
        <p className="mc-ntp-hint">正在读取节点类型…</p>
      ) : filtered.length === 0 ? (
        <div className="mc-ntp-empty">
          <span>没有匹配的类型</span>
          <Btn onClick={() => setKeyword("")}>清空搜索</Btn>
        </div>
      ) : (
        <select
          className="mc-ntp-select"
          value={value ?? ""}
          disabled={disabled}
          onChange={(event) => {
            const next = event.target.value;
            setKeyword("");
            if (next) onChange(next);
          }}
        >
          <option value="">{placeholder}</option>
          {current && (currentHidden || !value) ? (
            <option value={current.type_key}>{nodeTypeLabel(current)}</option>
          ) : null}
          {groups.map(([group, items]) => (
            <optgroup key={group} label={group}>
              {items.map((type) => (
                <option key={type.type_key} value={type.type_key}>
                  {nodeTypeLabel(type)}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      )}

      {hint ? <p className="mc-ntp-hint">{hint}</p> : null}

      {current ? (
        <p className="mc-ntp-hint">
          <code className="mc-ntp-key">{current.type_key}</code>
          <span className="mc-ntp-sep">·</span>
          {nodeTypeGroup(current)}
          <span className="mc-ntp-sep">·</span>
          {current.description?.trim() || "没有说明"}
        </p>
      ) : null}
    </section>
  );
}
