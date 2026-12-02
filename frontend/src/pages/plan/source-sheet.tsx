/** 「设计来源」抽屉：来源元信息 + 章节索引 + 设计原文。 */
import type { PlanHeader } from "../../api/types";
import { Btn, KV } from "../../ui/mac/kit";
import { Sheet } from "./sheet";
import { SOURCE_LABEL, STATUS_LABEL } from "./format";

export interface SourceSheetProps {
  plan: PlanHeader;
  onClose: () => void;
}

export function SourceSheet({ plan, onClose }: SourceSheetProps) {
  return (
    <Sheet
      title="设计来源"
      sub={SOURCE_LABEL[plan.source_type] ?? plan.source_type}
      wide
      onClose={onClose}
      footer={<Btn onClick={onClose}>关闭</Btn>}
    >
      <KV k="来源" v={plan.source_ref || "手动粘贴"} />
      <KV k="模型" v={plan.model_name || "未分配"} />
      <KV k="章节" v={`${plan.sections.length} 节`} />
      <KV k="状态" v={STATUS_LABEL[plan.status]} />

      <span className="mc-plan-kicker">章节索引</span>
      {plan.sections.length === 0 ? (
        <p className="mc-plan-desc">未识别到章节。</p>
      ) : (
        plan.sections.map((section) => (
          <div className="mc-plan-section-row is-on" key={`${section.line}-${section.key}`}>
            <span className="mc-plan-section-line">{String(section.line).padStart(3, "0")}</span>
            <span className="mc-plan-section-title">{"·".repeat(Math.max(0, section.level - 1))} {section.title}</span>
            <span className="mc-plan-section-count">L{section.level}</span>
          </div>
        ))
      )}

      <span className="mc-plan-kicker">设计原文</span>
      <pre className="mc-plan-pre">{plan.design_text || "—"}</pre>

      {plan.raw_output ? (
        <>
          <span className="mc-plan-kicker">PM 原始输出</span>
          <pre className="mc-plan-pre">{plan.raw_output}</pre>
        </>
      ) : null}
    </Sheet>
  );
}
