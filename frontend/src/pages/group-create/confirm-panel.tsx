import type { AgentTemplate } from "../../api/types";
import { Btn } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { CLOSURE_RULES, LEVELS, type Draft } from "./model";

/** 确认页：参数摘要与背景材料编辑。 */

type ConfirmPanelProps = {
  draft: Draft;
  patch: (next: Partial<Draft>) => void;
  picked: AgentTemplate[];
};

export function ConfirmPanel({ draft, patch, picked }: ConfirmPanelProps) {
  const closureRule = CLOSURE_RULES.find((rule) => rule.value === draft.closureRule) ?? CLOSURE_RULES[0];
  const levelInfo = LEVELS.find((level) => level.value === draft.level) ?? LEVELS[1];

  return (
    <div className="mc-gw-panel">
      <h2 className="mc-gw-title">确认并开始组会</h2>
      <p className="mc-gw-lead">开始后按协议自动推进，仅在确认点暂停、等待你的裁决。</p>

      <div className="mc-gw-sum">
        <div className="mc-gw-sum-row">
          <span className="mc-gw-sum-k">议题</span>
          <span className="mc-gw-sum-v">{draft.idea.trim() || "（未填写）"}</span>
        </div>
        <div className="mc-gw-sum-row">
          <span className="mc-gw-sum-k">参会角色</span>
          <span className="mc-gw-sum-v">
            {picked.length ? picked.map((role) => role.name).join(" · ") : "（未选择）"}
          </span>
        </div>
        <div className="mc-gw-sum-row">
          <span className="mc-gw-sum-k">运行参数</span>
          <span className="mc-gw-sum-v mc-gw-chipset">
            <span className="mc-gw-chip">
              <i>轮次</i>
              {draft.roundsMax || "5"}
            </span>
            <span className="mc-gw-chip">
              <i>收敛</i>
              {closureRule.label}
            </span>
            <span className="mc-gw-chip">
              <i>评审</i>
              {draft.reviewersMin || "2"}–{draft.reviewersMax || "3"} 位
            </span>
            <span className="mc-gw-chip">
              <i>主持人代答</i>
              {draft.proxy ? "开" : "关"}
            </span>
            <span className="mc-gw-chip">
              <i>自动化</i>
              {levelInfo.value} {levelInfo.label.replace(/^L\d+\s*/, "")}
            </span>
            <span className="mc-gw-chip">
              <i>预算</i>
              {draft.budget ? `${draft.budget} tokens` : "默认上限"}
            </span>
          </span>
        </div>
      </div>

      <div className="mc-gw-mat">
        <div className="mc-gw-mat-head">
          <span>
            背景材料
            <span className="mc-gw-mat-tag">可选</span>
          </span>
          <Btn onClick={() => patch({ materials: [...draft.materials, { name: "", content: "" }] })}>
            <Icon name="plus" size={12} />
            添加材料
          </Btn>
        </div>
        {draft.materials.length === 0 ? (
          <span className="mc-gw-empty-line">
            可粘贴需求原文、接口文档或报错日志，作为全体参会角色的共同背景材料。
          </span>
        ) : (
          draft.materials.map((material, at) => (
            <div key={at} className="mc-gw-block">
              <div className="mc-gw-row">
                <input
                  className="mc-input"
                  placeholder="材料名（可留空）"
                  value={material.name ?? ""}
                  onChange={(event) => {
                    const next = [...draft.materials];
                    next[at] = { ...material, name: event.target.value };
                    patch({ materials: next });
                  }}
                />
                <Btn
                  danger
                  onClick={() =>
                    patch({ materials: draft.materials.filter((_, index2) => index2 !== at) })
                  }
                >
                  移除
                </Btn>
              </div>
              <textarea
                className="mc-gw-textarea"
                rows={4}
                placeholder="材料正文…"
                value={material.content}
                onChange={(event) => {
                  const next = [...draft.materials];
                  next[at] = { ...material, content: event.target.value };
                  patch({ materials: next });
                }}
              />
            </div>
          ))
        )}
      </div>
    </div>
  );
}
