/** 「编辑任务」抽屉：标题/描述/章节/依赖/验收/角色/工作量/优先级/改动说明。 */
import type { PlanSection, PlanTask, TaskEffort, TaskPriority, TaskRole } from "../../api/types";
import { Btn } from "../../ui/mac/kit";
import { Sheet } from "./sheet";
import { EFFORTS, EFFORT_LABEL, PRIORITIES, ROLES, ROLE_LABEL } from "./format";
import type { Draft } from "./version";

export interface TaskSheetProps {
  task: PlanTask;
  draft: Draft;
  sections: PlanSection[];
  tasks: PlanTask[];
  busy: string | null;
  locked: boolean;
  confirmDelete: boolean;
  onDraft: (draft: Draft) => void;
  onConfirmDelete: () => void;
  onDelete: () => void;
  onSave: () => void;
  onClose: () => void;
}

export function TaskSheet({
  task, draft, sections, tasks, busy, locked, confirmDelete,
  onDraft, onConfirmDelete, onDelete, onSave, onClose,
}: TaskSheetProps) {
  return (
    <Sheet
      title="编辑任务"
      sub={`${task.task_uid} · 当前 v${task.version_label}`}
      wide
      side
      onClose={onClose}
      footer={(
        <>
          <button
            type="button"
            className="mc-plan-danger"
            onClick={() => {
              if (confirmDelete) onDelete();
              else onConfirmDelete();
            }}
            disabled={busy === "delete" || locked}
          >
            {busy === "delete"
              ? "删除中…"
              : confirmDelete ? `确认删除 ${task.task_uid}` : "删除任务"}
          </button>
          <span className="mc-plan-grow" />
          <Btn onClick={onClose}>
            取消
          </Btn>
          <Btn primary onClick={onSave} disabled={busy === "save" || locked}>
            {busy === "save" ? "保存中…" : "保存并校验"}
          </Btn>
        </>
      )}
    >
      <div className="mc-plan-form">
        <div className="mc-plan-form-row">
          <span className="mc-plan-form-label">标题</span>
          <input
            className="mc-plan-input"
            value={draft.title}
            maxLength={40}
            onChange={(event) => onDraft({ ...draft, title: event.target.value })}
            placeholder="6–40 字，说清楚交付物"
          />
        </div>

        <div className="mc-plan-form-row is-top">
          <span className="mc-plan-form-label">描述</span>
          <textarea
            className="mc-plan-textarea"
            value={draft.description}
            onChange={(event) => onDraft({ ...draft, description: event.target.value })}
            placeholder="任务范围、输入输出、边界"
          />
        </div>

        <div className="mc-plan-form-row">
          <span className="mc-plan-form-label">设计章节</span>
          <select
            className="mc-plan-select"
            value={draft.section}
            onChange={(event) => onDraft({ ...draft, section: event.target.value })}
          >
            <option value="">（未指定）</option>
            {sections.map((section) => (
              <option key={`${section.line}-${section.key}`} value={section.title}>
                {String(section.line).padStart(3, "0")} · {section.title}
              </option>
            ))}
          </select>
        </div>

        <div className="mc-plan-form-row is-top">
          <span className="mc-plan-form-label">依赖</span>
          <div>
            {draft.deps.length === 0 ? (
              <p className="mc-plan-desc">无依赖，可并行。</p>
            ) : (
              <div className="mc-plan-chips">
                {draft.deps.map((dep) => (
                  <button
                    key={dep}
                    type="button"
                    className="mc-plan-chip"
                    onClick={() => onDraft({
                      ...draft,
                      deps: draft.deps.filter((item) => item !== dep),
                    })}
                    title="移除"
                  >
                    {dep} <span>×</span>
                  </button>
                ))}
              </div>
            )}
            <select
              className="mc-plan-select mc-plan-mt6"
              value=""
              onChange={(event) => {
                const uid = event.target.value;
                if (!uid || draft.deps.includes(uid)) return;
                onDraft({ ...draft, deps: [...draft.deps, uid] });
              }}
            >
              <option value="">+ 选择前置任务…</option>
              {tasks
                .filter((item) => item.task_uid !== task.task_uid && !draft.deps.includes(item.task_uid))
                .map((item) => (
                  <option key={item.task_uid} value={item.task_uid}>
                    {item.task_uid} · {item.title}
                  </option>
                ))}
            </select>
          </div>
        </div>

        <div className="mc-plan-form-row is-top">
          <span className="mc-plan-form-label">验收标准</span>
          <textarea
            className="mc-plan-textarea"
            value={draft.acceptance}
            onChange={(event) => onDraft({ ...draft, acceptance: event.target.value })}
            placeholder="一行一条"
          />
        </div>

        <div className="mc-plan-form-grid">
          <label>
            <span className="mc-plan-form-label">角色</span>
            <select
              className="mc-plan-select"
              value={draft.role}
              onChange={(event) =>
                onDraft({ ...draft, role: event.target.value as TaskRole })
              }
            >
              {ROLES.map((role) => (
                <option key={role} value={role}>{ROLE_LABEL[role]}</option>
              ))}
            </select>
          </label>
          <label>
            <span className="mc-plan-form-label">工作量</span>
            <select
              className="mc-plan-select"
              value={draft.effort}
              onChange={(event) => onDraft({ ...draft, effort: event.target.value as TaskEffort })}
            >
              {EFFORTS.map((effort) => (
                <option key={effort} value={effort}>
                  {EFFORT_LABEL[effort]}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="mc-plan-form-label">优先级</span>
            <select
              className="mc-plan-select"
              value={draft.priority}
              onChange={(event) => onDraft({ ...draft, priority: event.target.value as TaskPriority })}
            >
              {PRIORITIES.map((priority) => (
                <option key={priority} value={priority}>{priority}</option>
              ))}
            </select>
          </label>
        </div>

        <div className="mc-plan-form-row">
          <span className="mc-plan-form-label">改动说明</span>
          <input
            className="mc-plan-input"
            value={draft.note}
            maxLength={60}
            onChange={(event) => onDraft({ ...draft, note: event.target.value })}
            placeholder="这次改了什么（可选）"
          />
        </div>

        <p className="mc-plan-build">
          dep 变更会重算波次与关键路径，保存后自动校验。
        </p>
      </div>
    </Sheet>
  );
}
