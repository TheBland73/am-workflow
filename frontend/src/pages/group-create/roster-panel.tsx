import type { AgentTemplate, SeatCard, SeatPreview } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { templateBrief, templateGroup, templateTags } from "../../ui/mac/meeting-roles";
import { SEAT_LABELS, type Draft } from "./model";

/** 组员页：检索、候选角色矩阵、已选名单与四格席位体检。 */

type TemplatesQuery = {
  data?: { items: AgentTemplate[] };
  isLoading: boolean;
  isError: boolean;
  error: unknown;
};

type RosterPanelProps = {
  draft: Draft;
  query: string;
  setQuery: (value: string) => void;
  patch: (next: Partial<Draft>) => void;
  toggleMember: (roleKey: string) => void;
  addEngineering: () => void;
  picked: AgentTemplate[];
  roles: AgentTemplate[];
  joinableCount: number;
  hiddenCount: number;
  templates: TemplatesQuery;
  seats: SeatCard[];
  seatPreview: SeatPreview | null;
};

export function RosterPanel({
  draft,
  query,
  setQuery,
  patch,
  toggleMember,
  addEngineering,
  picked,
  roles,
  joinableCount,
  hiddenCount,
  templates,
  seats,
  seatPreview,
}: RosterPanelProps) {
  return (
    <div className="mc-gw-panel mc-gw-roster">
      <div className="mc-gw-roster-head">
        <h2 className="mc-gw-title">参会角色</h2>
        <span className="mc-gw-roster-count">
          {picked.length} / {joinableCount} 已选
        </span>
      </div>
      <p className="mc-gw-lead">
        候选为「角色」页中标注可参加讨论会的模板，按能力家族相邻排列。建议选{" "}
        <span className="mc-gw-nowrap">3 至 5 位</span>
        ，覆盖产品、工程、测试三类视角；人数越多，耗时与费用越高。
      </p>

      <div className="mc-gw-roster-tools">
        <label className="mc-gw-search">
          <Icon name="search" size={13} />
          <input
            value={query}
            placeholder="按名称、标识、简介或标签检索，如 architect、测试"
            onChange={(event) => setQuery(event.target.value)}
          />
          {query ? (
            <button type="button" className="mc-gw-search-clear" onClick={() => setQuery("")}>
              <Icon name="close" size={11} />
            </button>
          ) : null}
        </label>
        <button type="button" className="mc-gw-roster-act" onClick={addEngineering}>
          <Icon name="plus" size={11} />
          补齐工程角色
        </button>
      </div>

      {picked.length > 0 ? (
        <div className="mc-gw-picked">
          <b>已选 {picked.length} 位</b>
          {picked.map((template) => (
            <button
              key={template.role_key}
              type="button"
              className="mc-gw-tag"
              onClick={() => toggleMember(template.role_key)}
              title="点击移除"
            >
              {template.name}
              <Icon name="close" size={9} />
            </button>
          ))}
          <button
            type="button"
            className="mc-gw-roster-clear"
            onClick={() => patch({ members: [] })}
          >
            清空
          </button>
        </div>
      ) : null}

      {templates.isLoading ? (
        <span className="mc-gw-note">正在加载角色目录…</span>
      ) : templates.isError ? (
        <span className="mc-gw-err">角色目录加载失败：{(templates.error as Error).message}</span>
      ) : joinableCount === 0 ? (
        <span className="mc-gw-empty-line">
          角色目录中没有可参与讨论会的模板：请在「角色」页将「能参加哪种组会」勾选「讨论」。
        </span>
      ) : roles.length === 0 ? (
        <span className="mc-gw-empty-line">无匹配角色，请调整检索关键词。</span>
      ) : (
        <div className="mc-gw-roster-grid">
          {roles.map((template) => {
            const on = draft.members.includes(template.role_key);
            return (
              <button
                key={template.role_key}
                type="button"
                className={`mc-gw-member${on ? " is-on" : ""}`}
                onClick={() => toggleMember(template.role_key)}
                aria-pressed={on}
                title={on ? "从名单中移除" : "加入名单"}
              >
                <span className="mc-gw-member-head">
                  <span className="mc-gw-member-name">{template.name}</span>
                  <span className="mc-gw-member-key">{template.role_key}</span>
                  <span className="mc-gw-member-mark">
                    {on ? <Icon name="check" size={9} /> : null}
                  </span>
                </span>
                <span className="mc-gw-member-desc">
                  {templateBrief(template) || "未填写简介"}
                </span>
                <span className="mc-gw-member-tags">
                  <span className="mc-gw-tag">{templateGroup(template)}</span>
                  {templateTags(template)
                    .slice(1)
                    .map((tag) => (
                      <span key={tag} className="mc-gw-tag is-muted">
                        {tag}
                      </span>
                    ))}
                  {template.builtin ? null : <span className="mc-gw-tag is-muted">自建</span>}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {seats.length > 0 ? (
        <div
          className="mc-gw-picked mc-gw-seat-strip"
          title={seatPreview?.hint}
          aria-label="席位实时体检"
          style={{
            gap: 6,
            padding: "6px 10px",
            border: "1px solid var(--mc-sep)",
            borderRadius: 8,
            background: "var(--mc-bg-sunken)",
          }}
        >
          <b>席位</b>
          {seats.map((seat) => (
            <span
              key={seat.seat}
              className={`mc-gw-tag${seat.ok ? " is-muted" : ""}`}
              title={`${seat.label || SEAT_LABELS[seat.seat]} ${seat.have}/${seat.need}${
                seat.members.length ? ` · ${seat.members.join("、")}` : ""
              }`}
              style={
                seat.ok
                  ? undefined
                  : {
                      color: "var(--mc-danger)",
                      background: "color-mix(in srgb, var(--mc-danger) 10%, transparent)",
                      boxShadow: "inset 0 0 0 1px var(--mc-danger)",
                    }
              }
            >
              {seat.label || SEAT_LABELS[seat.seat]} {seat.have}/{seat.need}
            </span>
          ))}
        </div>
      ) : null}

      <p className="mc-gw-fineprint">
        {seatPreview?.hint ? `${seatPreview.hint} ` : null}
        未选工程角色时，讨论阶段缺少可行性判断，评审阶段也可能因评审人数不足而中止。
        {hiddenCount > 0
          ? `另有 ${hiddenCount} 个角色模板未包含「讨论」，不参与组会；如需加入请在「角色」页调整。`
          : null}
      </p>
    </div>
  );
}
