/** 全文抽屉：只读展示一份角色模板的系统提示词。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { AgentTemplate } from "../../api/types";
import { Shell } from "../../ui/mac/Shell";
import {
  Btn,
  Chip,
  Dot,
  Empty,
  IconButton,
  KV,
  PageHeader,
  SearchBox,
  Section,
} from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import "../../ui/mac/providers.css";

import { useEscape } from "./shared";

export function PromptSheet({ template, onClose }: { template: AgentTemplate; onClose: () => void }) {
  useEscape(onClose);
  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="mc-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={`${template.name} 的系统提示词`}
        style={{ width: 620 }}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{template.name} · 系统提示词</div>
            <div className="mc-prov-sheet-sub">{template.role_key} · {template.system_prompt.length} 字符</div>
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>

        <div className="mc-prov-sheet-body">
          {template.system_prompt.trim().length === 0 ? (
            <div className="mc-faint">这个角色还没有写系统提示词。</div>
          ) : (
            <pre className="mc-prov-prompt-full">{template.system_prompt}</pre>
          )}
          <div className="mc-hint">
            系统提示词里只写这个角色的职责，平台规则由引擎统一注入。
          </div>
        </div>

        <div className="mc-sheet-foot">
          <Btn onClick={onClose}>关闭</Btn>
        </div>
      </div>
    </div>
  );
}

