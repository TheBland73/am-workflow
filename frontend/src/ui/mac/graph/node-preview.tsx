/* 节点「设计 UI 预览卡」。
 *
 * 把画布上的一张节点卡缩到别的页面里，让人不打开编排也看得到这个类型长什么样。
 * 只借用 node-visual 的家族结论（accent / fill / ink / chip / icon）与画布的骨架：
 * 左上角家族图标 chip → 右上角大写类型小标 → 名称。
 * 卡片上不再放功能说明：说明留在列表与详情区的文字里，样张只负责「长什么样」。
 * 家族色是运行时对象（nodeVisual() 的返回值），class 拼不出来，所以颜色一律走内联 style；
 * 描边用 inset box-shadow，不占盒模型，尺寸才好精确到 56–64px。
 */
import type { CSSProperties } from "react";
import { Icon } from "../icons";
import { nodeVisual } from "./node-visual";

export function NodePreview({
  typeKey,
  name,
  compact = false,
}: {
  typeKey: string | null | undefined;
  name: string;
  /** 更挤的位置（窄侧栏 / 行内小尺寸）传 true；详情区用默认尺寸。 */
  compact?: boolean;
}) {
  const visual = nodeVisual(typeKey);
  const label = (name || typeKey || "未命名").trim();

  const shell: CSSProperties = {
    background: visual.fill,
    /* 1.25px 描边压 30% 家族色，和画布 .pc-node 的描边口径一致，但不进盒模型 */
    boxShadow: `inset 0 0 0 1.25px ${visual.ring}`,
    pointerEvents: "none",
  };

  return (
    <div className={`mc-nt-preview${compact ? " is-compact" : ""}`} style={shell} aria-hidden="true">
      <div className="mc-nt-preview-top">
        <span className="mc-nt-preview-chip" style={{ background: visual.chip, color: visual.accent }}>
          <Icon name={visual.icon} size={compact ? 9 : 11} />
        </span>
        <span className="mc-nt-preview-tag" style={{ color: visual.accent }}>
          {/* 和画布卡片同一口径：START / EXECNODE / VERIFYNODE / PASSNODE … */}
          {visual.tag}
        </span>
      </div>
      <div className="mc-nt-preview-name" style={{ color: visual.ink }}>
        {label}
      </div>
    </div>
  );
}
