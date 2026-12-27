import type { ConnectedHarness, HarnessBrand } from "./types";
import claudeWordmarkSlate from "./assets/claude-code-logo-slate.png";
import claudeWordmarkIvory from "./assets/claude-code-logo-ivory.png";
import claudeIcon from "./assets/claude-icon-rounded.svg";

interface HarnessMark {
  readonly light: string;
  readonly dark: string;
  readonly icon: string;
}

const HARNESS_MARKS: Record<HarnessBrand, HarnessMark> = {
  claude: {
    light: claudeWordmarkSlate,
    dark: claudeWordmarkIvory,
    icon: claudeIcon,
  },
};

export interface HarnessRailProps {
  readonly harnesses: readonly ConnectedHarness[];
}

/** Compact sidebar rail for external harnesses already connected by the host. */
export function HarnessRail({ harnesses }: HarnessRailProps) {
  if (harnesses.length === 0) return null;

  return (
    <section className="se-shell__harnesses" aria-labelledby="se-shell-harness-heading">
      <div className="se-shell__harness-head">
        <h2 id="se-shell-harness-heading">已接入 Harness</h2>
        <span className="se-shell__harness-count">{String(harnesses.length).padStart(2, "0")}</span>
      </div>
      <ul className="se-shell__harness-list" aria-label="已接入的外部 Harness">
        {harnesses.map((harness) => {
          const mark = HARNESS_MARKS[harness.brand];
          return (
            <li key={harness.id} className="se-shell__harness-item" title={`${harness.name} · 已接入`}>
              <span className="se-shell__harness-brand" role="img" aria-label={`${harness.name} 官方标志`}>
                <span className="se-shell__harness-icon" aria-hidden="true">
                  <img src={mark.icon} width={128} height={128} alt="" draggable={false} decoding="async" />
                </span>
                <span className="se-shell__harness-wordmark se-shell__harness-wordmark--light" aria-hidden="true">
                  <img src={mark.light} width={3638} height={500} alt="" draggable={false} decoding="async" />
                </span>
                <span className="se-shell__harness-wordmark se-shell__harness-wordmark--dark" aria-hidden="true">
                  <img src={mark.dark} width={3638} height={500} alt="" draggable={false} decoding="async" />
                </span>
              </span>
              <span className="se-shell__harness-status" aria-hidden="true" />
            </li>
          );
        })}
      </ul>
    </section>
  );
}
