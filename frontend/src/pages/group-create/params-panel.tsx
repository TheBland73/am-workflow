import { CLOSURE_RULES, LEVELS, type Draft } from "./model";

/** 参数页：轮次、收敛规则、评审人数、预算与自动化级别。 */

type ParamsPanelProps = {
  draft: Draft;
  patch: (next: Partial<Draft>) => void;
};

export function ParamsPanel({ draft, patch }: ParamsPanelProps) {
  const closureRule = CLOSURE_RULES.find((rule) => rule.value === draft.closureRule) ?? CLOSURE_RULES[0];
  const levelInfo = LEVELS.find((level) => level.value === draft.level) ?? LEVELS[1];

  return (
    <div className="mc-gw-panel mc-gw-run">
      <h2 className="mc-gw-title">运行参数</h2>
      <p className="mc-gw-lead">以下参数仅作用于本次组会，默认值适用于多数场景。</p>

      <div className="mc-gw-set">
        <div className="mc-gw-set-cap">讨论</div>

        <div className="mc-gw-set-row">
          <span className="mc-gw-set-k">轮次上限</span>
          <span className="mc-gw-set-v">
            <input
              className="mc-gw-num"
              type="number"
              min={2}
              max={6}
              value={draft.roundsMax}
              onChange={(event) => patch({ roundsMax: event.target.value.replace(/[^\d]/g, "") })}
            />
            <span className="mc-gw-set-hint">2–6；到上限转「轮次用尽」确认点。</span>
          </span>
        </div>

        <div className="mc-gw-set-row">
          <span className="mc-gw-set-k">收敛规则</span>
          <span className="mc-gw-set-v">
            <span className="mc-gw-radio" role="radiogroup" aria-label="收敛规则">
              {CLOSURE_RULES.map((rule) => (
                <button
                  key={rule.value}
                  type="button"
                  role="radio"
                  aria-checked={draft.closureRule === rule.value}
                  className={draft.closureRule === rule.value ? "is-on" : ""}
                  onClick={() => patch({ closureRule: rule.value })}
                >
                  {rule.label}
                </button>
              ))}
            </span>
            <span className="mc-gw-set-hint">{closureRule.hint}</span>
          </span>
        </div>
      </div>

      <div className="mc-gw-set">
        <div className="mc-gw-set-cap">评审与预算</div>

        <div className="mc-gw-set-row">
          <span className="mc-gw-set-k">评审人数</span>
          <span className="mc-gw-set-v">
            <input
              className="mc-gw-num"
              type="number"
              min={1}
              max={5}
              value={draft.reviewersMin}
              onChange={(event) =>
                patch({ reviewersMin: event.target.value.replace(/[^\d]/g, "") })
              }
            />
            <span className="mc-gw-sep">–</span>
            <input
              className="mc-gw-num"
              type="number"
              min={1}
              max={5}
              value={draft.reviewersMax}
              onChange={(event) =>
                patch({ reviewersMax: event.target.value.replace(/[^\d]/g, "") })
              }
            />
            <span className="mc-gw-set-hint">1–5 位，跨家族评审形成交叉意见。</span>
          </span>
        </div>

        <div className="mc-gw-set-row">
          <span className="mc-gw-set-k">预算 token</span>
          <span className="mc-gw-set-v">
            <input
              className="mc-gw-num is-wide"
              type="number"
              min={0}
              step={1000}
              placeholder="默认上限"
              value={draft.budget}
              onChange={(event) => patch({ budget: event.target.value.replace(/[^\d]/g, "") })}
            />
            <span className="mc-gw-set-hint">留空取默认上限；超出即中止本次组会。</span>
          </span>
        </div>
      </div>

      <div className="mc-gw-set">
        <div className="mc-gw-set-cap">自动化</div>

        <div className="mc-gw-set-row">
          <span className="mc-gw-set-k">自动化级别</span>
          <span className="mc-gw-set-v">
            <span className="mc-gw-radio" role="radiogroup" aria-label="自动化级别">
              {LEVELS.map((level) => (
                <button
                  key={level.value}
                  type="button"
                  role="radio"
                  aria-checked={draft.level === level.value}
                  className={draft.level === level.value ? "is-on" : ""}
                  onClick={() => patch({ level: level.value })}
                  title={level.hint}
                >
                  {level.label.replace(/^L\d+\s*/, "")}
                </button>
              ))}
            </span>
            <span className="mc-gw-set-hint">
              {levelInfo.value} · {levelInfo.hint}
            </span>
          </span>
        </div>

        <div className="mc-gw-set-row">
          <span className="mc-gw-set-k">主持人代答</span>
          <span className="mc-gw-set-v">
            <button
              type="button"
              className={`mc-gw-toggle${draft.proxy ? " is-on" : ""}`}
              onClick={() => patch({ proxy: !draft.proxy })}
              aria-pressed={draft.proxy}
            >
              <span className="mc-gw-toggle-track">
                <i />
              </span>
              {draft.proxy ? "开" : "关"}
            </button>
            <span className="mc-gw-set-hint">澄清问题未获答复时记为假设，不阻塞流程。</span>
          </span>
        </div>
      </div>
    </div>
  );
}
