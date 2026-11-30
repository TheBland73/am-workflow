/** 模板参数控件。
 *
 * 模板定义（`GET /api/templates/{key}`）把参数声明成 `ParamSpec`：类型、默认值、
 * 硬上下限、可选值、一句 hint。这里只负责把声明渲染成能改的控件——mac 版没有
 * antd，所以用原生控件配 `.mc-field`，和站里其它输入同一个视觉。
 */

import type { ParamSpec } from "../../api/types";

export function ParamField({
  spec,
  value,
  onChange,
  disabled,
}: {
  spec: ParamSpec;
  value: unknown;
  onChange: (next: unknown) => void;
  disabled?: boolean;
}) {
  if (spec.type === "bool") {
    const on = value === true;
    return (
      <label className={`mc-toggle${on ? " is-on" : ""}${disabled ? " is-disabled" : ""}`}>
        <input
          type="checkbox"
          checked={on}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span className="mc-toggle-track" aria-hidden>
          <span className="mc-toggle-dot" />
        </span>
        <span className="mc-toggle-text">{on ? "开" : "关"}</span>
      </label>
    );
  }

  if (spec.choices?.length) {
    return (
      <select
        className="mc-field"
        value={value === undefined || value === null ? "" : String(value)}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      >
        {spec.choices.map((choice) => (
          <option key={choice} value={choice}>{choice}</option>
        ))}
      </select>
    );
  }

  if (spec.type === "int" || spec.type === "float") {
    return (
      <input
        className="mc-field"
        type="number"
        inputMode={spec.type === "int" ? "numeric" : "decimal"}
        min={spec.min}
        max={spec.max}
        step={spec.type === "float" ? 0.05 : 1}
        value={value === undefined || value === null ? "" : String(value)}
        disabled={disabled}
        onChange={(event) => {
          const raw = event.target.value;
          if (raw === "") {
            onChange(undefined);
            return;
          }
          const parsed = Number(raw);
          onChange(Number.isFinite(parsed) ? parsed : spec.default);
        }}
      />
    );
  }

  return (
    <input
      className="mc-field"
      value={value === undefined || value === null ? "" : String(value)}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

/** 一个参数 = 名字 + 类型徽标 + 控件 + hint（后端给的或调用方补的）。 */
export function ParamItem({
  label,
  spec,
  hint,
  value,
  onChange,
  disabled,
}: {
  label: string;
  spec: ParamSpec;
  hint?: string;
  value: unknown;
  onChange: (next: unknown) => void;
  disabled?: boolean;
}) {
  const title = spec.title || label;
  const bounds = spec.type === "int" || spec.type === "float"
    ? [spec.min !== undefined ? `最小 ${spec.min}` : "", spec.max !== undefined ? `最大 ${spec.max}` : ""]
        .filter(Boolean)
        .join(" · ")
    : "";
  return (
    <div className={`mc-param${disabled ? " is-disabled" : ""}`}>
      <div className="mc-param-head">
        <span className="mc-param-label" title={label}>{title}</span>
        <span className="mc-param-type">{spec.type}</span>
      </div>
      <ParamField spec={spec} value={value} onChange={onChange} disabled={disabled} />
      {spec.recommend ? <div className="mc-param-recommend">建议 {spec.recommend}</div> : null}
      {bounds ? <div className="mc-param-recommend">{bounds}</div> : null}
      {hint ?? spec.hint ? <div className="mc-param-hint">{hint ?? spec.hint}</div> : null}
    </div>
  );
}
