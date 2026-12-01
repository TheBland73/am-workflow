/** 新建计划：粘贴文本 / 上传文件 / 引用已生成的工件。 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { useMutation } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Sheet } from "./sheet";
import { errorText } from "./format";
import { PlanSourceType } from "../../api/types";
import {
  Btn,
  Seg,
} from "../../ui/mac/kit";
import "../../ui/mac/plans.css";

/* ── 新建计划 ─────────────────────────────────────────────── */

const SOURCE_ITEMS: { value: PlanSourceType; label: string }[] = [
  { value: "text", label: "粘贴文本" },
  { value: "upload", label: "上传文件" },
  { value: "artifact", label: "需求工件" },
];

export function CreatePlanSheet({ onClose, onCreated }: { onClose: () => void; onCreated: (id: string) => void }) {
  const [productName, setProductName] = useState("");
  const [source, setSource] = useState<PlanSourceType>("text");
  const [designText, setDesignText] = useState("");
  const [sourceRef, setSourceRef] = useState("");
  const [fileName, setFileName] = useState("");

  const create = useMutation({
    mutationFn: () =>
      api.createPlan({
        product_name: productName.trim(),
        source_type: source,
        source_ref: sourceRef.trim() || undefined,
        design_text: designText,
      }),
    onSuccess: (detail) => onCreated(detail.plan.id),
  });

  const hasName = productName.trim().length > 0;
  const hasBody = designText.trim().length > 0;
  const hasRef = sourceRef.trim().length > 0;
  const canSubmit = hasName && (source === "artifact" ? hasRef : hasBody);

  async function readFile(file: File | null) {
    if (!file) return;
    const text = await file.text();
    setFileName(file.name);
    setDesignText(text);
    setSourceRef(file.name);
    create.reset();
  }

  return (
    <Sheet
      title="新建计划"
      sub="给一份设计规格，先拆成任务图；生成之后还能改。"
      wide
      onClose={onClose}
      footer={
        <>
          <Btn onClick={onClose}>取消</Btn>
          <Btn primary disabled={!canSubmit || create.isPending} onClick={() => create.mutate()}>
            {create.isPending ? "创建中…" : "创建并打开"}
          </Btn>
        </>
      }
    >
      <div className="mc-plans-sheet">
        <label className="mc-label" htmlFor="mc-plans-name">
          产品名
        </label>
        <input
          id="mc-plans-name"
          className={`mc-field${hasName ? "" : " is-invalid"}`}
          value={productName}
          onChange={(event) => setProductName(event.target.value)}
          placeholder="例如：团队周报机器人"
        />

        <div className="mc-plans-picker">
          <span className="mc-label">来源</span>
          <Seg items={SOURCE_ITEMS} value={source} onChange={(value) => setSource(value)} />
        </div>

        {source === "artifact" ? (
          <>
            <label className="mc-label" htmlFor="mc-plans-ref">
              工件引用
            </label>
            <input
              id="mc-plans-ref"
              className={`mc-field${hasRef ? "" : " is-invalid"}`}
              value={sourceRef}
              onChange={(event) => setSourceRef(event.target.value)}
              placeholder="run_id:requirement"
            />
            <small className="mc-plans-note">
              从已有运行里取需求工件，避免重复粘贴；拆分结果仍然落在这份新计划上。
            </small>
          </>
        ) : null}

        {source === "upload" ? (
          <div className="mc-plans-file">
            <label className="mc-btn" htmlFor="mc-plans-file">
              选择文件
            </label>
            <input
              id="mc-plans-file"
              className="mc-plans-fileinput"
              type="file"
              accept=".md,.markdown,.txt"
              onChange={(event) => {
                void readFile(event.target.files?.[0] ?? null);
              }}
            />
            <span>{fileName || "未选择文件"}</span>
            <small>支持 .md / .txt；读进正文后仍可编辑，确认无误再创建。</small>
          </div>
        ) : null}

        {source !== "artifact" ? (
          <>
            <label className="mc-label" htmlFor="mc-plans-design">
              设计规格正文
            </label>
            <textarea
              id="mc-plans-design"
              className={`mc-field${hasBody ? "" : " is-invalid"}`}
              value={designText}
              onChange={(event) => setDesignText(event.target.value)}
              placeholder="粘贴设计文档，或上传后再补几段背景"
              rows={10}
            />
          </>
        ) : null}

        {create.isError ? <div className="mc-confirm-error">{errorText(create.error)}</div> : null}
      </div>
    </Sheet>
  );
}

