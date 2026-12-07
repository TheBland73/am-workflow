/** 运行级配置表单：自动化级别、逐确认点覆盖、会议参数、参会名单。
 *
 * 后端把「模板参数 → run.config_json → 会议节点 config_json["params"]」的搬运放在
 * `engine/params.py`，前端这里只负责产出 `RunConfig` 的形状：
 * `{ automation: { level, checkpoints }, params: {组: {参数: 值}}, rosters: {...} }`。
 *
 * 新建运行（RunsPanel）和运行中改配置（RunPage）共用同一个受控组件，避免两处口径走偏。
 */

import { COMMON_PARAMS, CHECKPOINT_DECIDERS, LEVEL_NAME, LEVEL_TEXT,
  PARAM_GROUP_LABEL, checkpointLabel, deciderLabel } from "./meeting-labels";
import { ParamItem } from "./param-field";
import type { ParamSpec, RunConfig, TemplateDefinition } from "../../api/types";

export type ConfigFormState = {
  level: string;
  checkpoints: Record<string, string>;
  params: Record<string, Record<string, unknown>>;
  rosterMode: "none" | "count" | "roles";
  rosterCount: string;
  rosterRoles: string[];
};

export function emptyConfigState(definition?: TemplateDefinition): ConfigFormState {
  const params: Record<string, Record<string, unknown>> = {};
  for (const [group, specs] of Object.entries(definition?.params ?? {})) {
    params[group] = {};
    for (const [key, spec] of Object.entries(specs)) params[group][key] = spec.default;
  }
  return { level: "L2", checkpoints: {}, params, rosterMode: "none", rosterCount: "", rosterRoles: [] };
}

export function configStateFrom(definition: TemplateDefinition | undefined, config: RunConfig | undefined): ConfigFormState {
  const state = emptyConfigState(definition);
  if (!config) return state;
  state.level = config.automation?.level ?? state.level;
  state.checkpoints = { ...(config.automation?.checkpoints ?? {}) };
  for (const [group, specs] of Object.entries(definition?.params ?? {})) {
    for (const key of Object.keys(specs)) {
      const value = config.params?.[group]?.[key];
      if (value !== undefined && value !== null) state.params[group][key] = value;
    }
  }
  const roster = config.rosters?.participants;
  if (roster?.role_keys?.length) {
    state.rosterMode = "roles";
    state.rosterRoles = [...roster.role_keys];
  } else if (typeof roster?.count === "number") {
    state.rosterMode = "count";
    state.rosterCount = String(roster.count);
  }
  return state;
}

/** 扁平表单状态 → 后端的 RunConfig。空值不写，让后端用它自己的默认。 */
export function configStateToRunConfig(state: ConfigFormState, definition?: TemplateDefinition): RunConfig {
  const config: RunConfig = {};
  const checkpoints: Record<string, string> = {};
  for (const [checkpoint, decider] of Object.entries(state.checkpoints)) {
    if (decider) checkpoints[checkpoint] = decider;
  }
  config.automation = { level: state.level || "L2", ...(Object.keys(checkpoints).length ? { checkpoints } : {}) };

  const params: Record<string, Record<string, unknown>> = {};
  for (const [group, specs] of Object.entries(definition?.params ?? {})) {
    for (const key of Object.keys(specs)) {
      const value = state.params[group]?.[key];
      if (value !== undefined && value !== null && value !== "") {
        params[group] = { ...(params[group] ?? {}), [key]: value };
      }
    }
  }

  // 固定人数要把人数范围同步成同一个值：名单替换按 params 的 min/max 校验，
  // 不合并的话「固定 1 人」的运行一改名单就会被 3–5 的默认范围拒绝。
  if (state.rosterMode === "count") {
    const count = Number(state.rosterCount);
    if (Number.isFinite(count) && count > 0) {
      params.discussion = { ...(params.discussion ?? {}), participants_min: count, participants_max: count };
    }
  }
  if (Object.keys(params).length) config.params = params;

  if (state.rosterMode === "count" && Number(state.rosterCount) > 0) {
    config.rosters = { participants: { count: Number(state.rosterCount) } };
  } else if (state.rosterMode === "roles" && state.rosterRoles.length) {
    config.rosters = { participants: { role_keys: state.rosterRoles } };
  }
  return config;
}

export function RunConfigForm({
  definition,
  state,
  onChange,
  disabled,
  rosterOptions,
}: {
  definition?: TemplateDefinition;
  state: ConfigFormState;
  onChange: (next: ConfigFormState) => void;
  disabled?: boolean;
  rosterOptions: Array<{ value: string; label: string }>;
}) {
  const levels = Object.keys(definition?.automation_levels ?? {}).length
    ? Object.keys(definition?.automation_levels ?? {})
    : ["L1", "L2", "L3"];

  function setParam(group: string, key: string, value: unknown) {
    onChange({ ...state, params: { ...state.params, [group]: { ...(state.params[group] ?? {}), [key]: value } } });
  }

  const common = COMMON_PARAMS.filter(([group, key]) => definition?.params?.[group]?.[key]);
  const groups = Object.entries(definition?.params ?? {})
    .map(([group, specs]) => ({
      group,
      items: Object.entries(specs).filter(
        ([key]) => !COMMON_PARAMS.some(([hitGroup, hitKey]) => hitGroup === group && hitKey === key),
      ) as Array<[string, ParamSpec]>,
    }))
    .filter((item) => item.items.length > 0);

  return (
    <div className={`mc-cfg${disabled ? " is-disabled" : ""}`}>
      <div className="mc-cfg-label">自动化级别</div>
      <div className="mc-level-row">
        {levels.map((level) => (
          <button
            key={level}
            type="button"
            disabled={disabled}
            className={`mc-level${state.level === level ? " is-on" : ""}`}
            onClick={() => onChange({ ...state, level })}
          >
            <span className="mc-level-name">{LEVEL_NAME[level] ?? level}</span>
            <span className="mc-level-text">{LEVEL_TEXT[level] ?? ""}</span>
          </button>
        ))}
      </div>
      {definition?.automation_levels?.[state.level] ? (
        <div className="mc-cfg-note">
          {Object.entries(definition.automation_levels[state.level])
            .map(([checkpoint, decider]) => `${checkpointLabel(checkpoint)}：${deciderLabel(decider)}`)
            .join("；")}
        </div>
      ) : null}

      <div className="mc-cfg-label">逐确认点覆盖</div>
      <div className="mc-cfg-grid">
        {Object.entries(CHECKPOINT_DECIDERS).map(([checkpoint, deciders]) => (
          <label key={checkpoint} className="mc-cfg-cell">
            <span className="mc-cfg-cell-label">{checkpointLabel(checkpoint)}</span>
            <select
              className="mc-field"
              disabled={disabled}
              value={state.checkpoints[checkpoint] ?? ""}
              onChange={(event) => {
                const next = { ...state.checkpoints };
                if (event.target.value) next[checkpoint] = event.target.value;
                else delete next[checkpoint];
                onChange({ ...state, checkpoints: next });
              }}
            >
              <option value="">跟随级别</option>
              {deciders.map((decider) => (
                <option key={decider} value={decider}>{deciderLabel(decider)}</option>
              ))}
            </select>
          </label>
        ))}
      </div>

      <div className="mc-cfg-label">参会名单</div>
      <div className="mc-roster-row">
        {([["none", "不指定（主持人在人数范围内定）"], ["count", "固定人数"], ["roles", "点名角色"]] as const).map(
          ([mode, text]) => (
            <button
              key={mode}
              type="button"
              disabled={disabled}
              className={`mc-chip-btn${state.rosterMode === mode ? " is-on" : ""}`}
              onClick={() => onChange({ ...state, rosterMode: mode })}
            >
              {text}
            </button>
          ),
        )}
      </div>
      {state.rosterMode === "count" ? (
        <input
          className="mc-field"
          type="number"
          min={1}
          disabled={disabled}
          value={state.rosterCount}
          placeholder="人数"
          onChange={(event) => onChange({ ...state, rosterCount: event.target.value.replace(/[^\d]/g, "") })}
        />
      ) : null}
      {state.rosterMode === "roles" ? (
        <div className="mc-roster-roles">
          {rosterOptions.length === 0 ? (
            <span className="mc-cfg-note">
              角色目录里没有能参加讨论会的角色：到「角色」页把「能参加哪种组会」勾上「讨论」。
            </span>
          ) : null}
          {rosterOptions.map((option) => {
            const on = state.rosterRoles.includes(option.value);
            return (
              <label key={option.value} className={`mc-chip-btn${on ? " is-on" : ""}`}>
                <input
                  type="checkbox"
                  checked={on}
                  disabled={disabled}
                  onChange={() =>
                    onChange({
                      ...state,
                      rosterRoles: on
                        ? state.rosterRoles.filter((value) => value !== option.value)
                        : [...state.rosterRoles, option.value],
                    })
                  }
                />
                {option.label}
              </label>
            );
          })}
        </div>
      ) : null}

      {common.length ? (
        <>
          <div className="mc-cfg-label">常用参数</div>
          <div className="mc-cfg-grid">
            {common.map(([group, key]) => (
              <ParamItem
                key={`${group}.${key}`}
                label={definition?.params[group][key].title || key}
                spec={definition!.params[group][key]}
                value={state.params[group]?.[key]}
                disabled={disabled}
                onChange={(value) => setParam(group, key, value)}
              />
            ))}
          </div>
        </>
      ) : null}

      {groups.map(({ group, items }) => (
        <details key={group} className="mc-cfg-group">
          <summary>
            {PARAM_GROUP_LABEL[group] ?? group}
            <span className="mc-cfg-count">{items.length}</span>
          </summary>
          <div className="mc-cfg-grid">
            {items.map(([key, spec]) => (
              <ParamItem
                key={`${group}.${key}`}
                label={spec.title || key}
                spec={spec}
                value={state.params[group]?.[key]}
                disabled={disabled}
                onChange={(value) => setParam(group, key, value)}
              />
            ))}
          </div>
        </details>
      ))}
    </div>
  );
}
