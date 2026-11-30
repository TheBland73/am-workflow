import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type {
  NodeRoleIssue,
  NodeRoleSlot,
  RoleCatalog,
  RoleFamily,
  RoleSpec,
  RoleTaskSlot,
} from "../../api/types";
import "./role-panel.css";
import { zhGroupLabel } from "./node-type-groups";

/* 目录接口虽然带了 *_label，但计划视图的旧响应可能没有，旧响应里也可能还是英文；这里留一份中文兜底。 */
const FAMILY_LABEL: Record<string, string> = {
  entrance: "入口与出口",
  plan: "规划",
  exec: "执行",
  control: "控制",
  judge: "判定",
  state: "状态与记忆",
  human: "人工",
  govern: "治理",
};

const CRITERIA_LABEL: Record<string, string> = {
  exit_code: "命令退出码",
  schema: "结构契约",
  ac: "验收条目",
  rules: "规则集",
  rubric: "评分表",
  trace: "编号追溯",
  state: "状态一致性",
  manual: "人工决定",
  none: "不做判定",
};

/** 后端旧标签是英文时按词表回译，保证面板里不出现英文判据名。 */
const CRITERIA_ALIAS: Record<string, string> = {
  "Exit Code": "命令退出码",
  "Schema Validation": "结构契约",
  "Acceptance Criteria": "验收条目",
  "Rule Set": "规则集",
  Rubric: "评分表",
  Traceability: "编号追溯",
  "State Consistency": "状态一致性",
  "Human Decision": "人工决定",
  "No Verdict": "不做判定",
};

const MOUNT_LABEL: Record<string, string> = {
  strict: "严格：不满足即拦",
  advisory: "建议：只记警告",
  forbidden: "禁止：不挂任务",
};

function familyMeta(catalog: RoleCatalog | undefined, key: string): RoleFamily | undefined {
  const families = catalog?.families;
  if (!families) return undefined;
  /* 当前后端返回数组；旧缓存/样例可能是 key→对象，两种都认。 */
  return Array.isArray(families) ? families.find((item) => item.key === key) : families[key];
}

function familyName(catalog: RoleCatalog | undefined, role: RoleSpec): string {
  return zhGroupLabel(
    familyMeta(catalog, role.family)?.label
      ?? role.family_label
      ?? FAMILY_LABEL[role.family]
      ?? role.family,
  );
}

function criteriaName(role: RoleSpec): string {
  const raw = role.criteria_label ?? CRITERIA_LABEL[role.criteria] ?? role.criteria;
  return CRITERIA_ALIAS[raw] ?? raw;
}

/** 槽定义有两种返回形状：新版嵌套 slot，旧版直接平铺。 */
function slotMeta(item: NodeRoleSlot): RoleTaskSlot {
  if (item.slot) return item.slot;
  return {
    slot_key: item.slot_key ?? "",
    label: item.label ?? "任务槽",
    desc: item.desc ?? "",
    required: item.required ?? false,
    multiple: item.multiple ?? true,
    role_keys: item.role_keys ?? [],
  };
}

function issueBlocking(issue: NodeRoleIssue): boolean {
  return issue.blocking ?? issue.severity === "blocking";
}

function issueSlot(issue: NodeRoleIssue): string {
  return issue.slot || issue.slot_key || "";
}

function taskRow(task: { task_uid: string; title: string; role_key?: string }) {
  return (
    <div className="rp-task" key={task.task_uid}>
      <code className="rp-task-uid">{task.task_uid}</code>
      <span className="rp-task-title">{task.title || "（无标题）"}</span>
      {task.role_key ? <span className="rp-task-role">{task.role_key}</span> : null}
    </div>
  );
}

export function RolePanel({
  planId,
  nodeUid,
  readOnly = false,
  roleKey,
  roleExplicit,
}: {
  planId: string;
  nodeUid: string;
  /** 只读模式：不显示换角色控件 */
  readOnly?: boolean;
  /** 节点当前角色（planNodes 里的 role_key） */
  roleKey?: string | null;
  /** role_key 是否显式覆盖；false 时选中「跟随类型默认」 */
  roleExplicit?: boolean;
}) {
  const queryClient = useQueryClient();

  const roleQuery = useQuery({
    queryKey: ["plan-node-role", planId, nodeUid],
    queryFn: () => api.planNodeRole(planId, nodeUid),
    enabled: Boolean(planId && nodeUid),
    retry: 1,
  });

  const catalogQuery = useQuery({
    queryKey: ["role-catalog"],
    queryFn: () => api.roleCatalog(),
    /* 角色是低频注册表数据，长 staleTime 避免每开一个抽屉都重新拉 */
    staleTime: 5 * 60_000,
  });

  const switchRole = useMutation({
    mutationFn: (next: string) => api.patchPlanNode(planId, nodeUid, { role_key: next }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["plan-node-role", planId, nodeUid] });
      void queryClient.invalidateQueries({ queryKey: ["plan-nodes", planId] });
    },
  });

  if (roleQuery.isPending) {
    return <div className="rp-state">正在读取节点角色…</div>;
  }
  if (roleQuery.isError || !roleQuery.data) {
    return (
      <div className="rp-state is-bad">
        角色读取失败：{(roleQuery.error as Error | null)?.message ?? "未知错误"}
      </div>
    );
  }

  const view = roleQuery.data;
  const role = view.role;
  const catalog = catalogQuery.data;
  const slots = view.slots ?? [];
  const issues = view.issues ?? [];
  const unassigned = view.unassigned ?? [];
  const blockingCount = Math.max(
    Number(view.blocking) || 0,
    issues.filter(issueBlocking).length,
  );

  /* 显式覆盖为空 → 选项停在「跟随类型默认」；拿不到 role_explicit 时退回有效角色。 */
  const currentRole = roleExplicit === false
    ? ""
    : (roleKey ?? view.node_role ?? role.role_key);

  const groups = new Map<string, RoleSpec[]>();
  for (const item of catalog?.roles ?? []) {
    const group = groups.get(item.family);
    if (group) group.push(item);
    else groups.set(item.family, [item]);
  }
  const currentKnown = (catalog?.roles ?? []).some((item) => item.role_key === currentRole);

  return (
    <div className="rp">
      <header className="rp-head">
        <div className="rp-title-row">
          <h3 className="rp-title">{role.name}</h3>
          <code className="rp-key">{role.role_key}</code>
          {role.blocking ? (
            <span className="rp-flag is-danger">阻塞主链</span>
          ) : (
            <span className="rp-flag">旁路</span>
          )}
        </div>
        <div className="rp-badges">
          <span className="rp-badge">{familyName(catalog, role)}</span>
          <span className="rp-badge" title={`判据 ${role.criteria}`}>
            判据 · {criteriaName(role)}
          </span>
          <span className="rp-badge" title={`挂载策略 ${view.mount_policy || role.mount_policy}`}>
            挂载 · {MOUNT_LABEL[view.mount_policy || role.mount_policy] ?? (view.mount_policy || role.mount_policy)}
          </span>
          <span className="rp-badge">任务 {view.task_count}</span>
          {blockingCount > 0 ? (
            <span className="rp-badge is-danger">{blockingCount} 个卡点</span>
          ) : null}
        </div>
      </header>

      {role.description?.trim() ? (
        <section className="rp-section">
          <span className="rp-kicker">角色说明</span>
          <p className="rp-prose">{role.description}</p>
        </section>
      ) : null}

      {role.logic?.trim() ? (
        <section className="rp-section">
          <span className="rp-kicker">判定逻辑</span>
          <p className="rp-prose">{role.logic}</p>
        </section>
      ) : null}

      {role.when?.trim() ? (
        <section className="rp-section">
          <span className="rp-kicker">何时使用</span>
          <p className="rp-prose">{role.when}</p>
        </section>
      ) : null}

      <section className="rp-section">
        <span className="rp-kicker">
          任务槽 <b>{slots.length}</b>
        </span>
        {slots.length === 0 ? (
          <p className="rp-empty">该角色不按槽位挂任务。</p>
        ) : (
          <div className="rp-slots">
            {slots.map((item, index) => {
              const meta = slotMeta(item);
              const tasks = item.tasks ?? [];
              const missing = meta.required && tasks.length === 0;
              return (
                <div
                  className={`rp-slot${missing ? " is-missing" : ""}`}
                  key={meta.slot_key || `slot-${index}`}
                >
                  <div className="rp-slot-head">
                    <b className="rp-slot-label">{meta.label}</b>
                    {meta.required ? (
                      <span className="rp-mark is-required">必填</span>
                    ) : (
                      <span className="rp-mark">可选</span>
                    )}
                    <span className="rp-mark">{meta.multiple ? "可多个" : "仅一个"}</span>
                    <span className="rp-slot-count">{tasks.length}</span>
                  </div>
                  {meta.desc ? <p className="rp-slot-desc">{meta.desc}</p> : null}
                  {tasks.length === 0 ? (
                    <div className="rp-slot-empty">
                      {missing ? "空 · 必填槽没有任务" : "空"}
                    </div>
                  ) : (
                    <div className="rp-tasks">{tasks.map(taskRow)}</div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="rp-section">
        <span className="rp-kicker">
          未挂载任务 <b>{unassigned.length}</b>
        </span>
        {unassigned.length === 0 ? (
          <p className="rp-empty">没有未挂载任务。</p>
        ) : (
          <div className="rp-unassigned">{unassigned.map(taskRow)}</div>
        )}
      </section>

      <section className="rp-section">
        <span className="rp-kicker">
          挂载问题 <b>{issues.length}</b>
          {blockingCount > 0 ? <span className="rp-kicker-danger">阻塞 {blockingCount}</span> : null}
        </span>
        {issues.length === 0 ? (
          <p className="rp-empty is-ok">没有挂载问题。</p>
        ) : (
          <div className="rp-issues">
            {issues.map((issue, index) => {
              const blocking = issueBlocking(issue);
              const slot = issueSlot(issue);
              return (
                <div
                  className={`rp-issue${blocking ? " is-blocking" : ""}`}
                  key={`${issue.code}-${slot}-${index}`}
                >
                  <div className="rp-issue-head">
                    <span className={`rp-mark${blocking ? " is-danger" : ""}`}>
                      {blocking ? "阻塞" : "提醒"}
                    </span>
                    <code className="rp-issue-code">{issue.code}</code>
                    {slot ? <span className="rp-issue-slot">槽 {slot}</span> : null}
                  </div>
                  <p className="rp-issue-msg">{issue.message}</p>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {!readOnly ? (
        <section className="rp-section rp-switch">
          <label className="rp-kicker" htmlFor={`rp-role-${nodeUid}`}>
            节点角色
          </label>
          <select
            id={`rp-role-${nodeUid}`}
            className="rp-select"
            value={currentRole}
            disabled={switchRole.isPending || catalogQuery.isError}
            onChange={(event) => switchRole.mutate(event.target.value)}
          >
            <option value="">跟随类型默认</option>
            {!catalog ? (
              <option value={currentRole}>{role.name}（目录加载中）</option>
            ) : null}
            {catalog && currentRole && !currentKnown ? (
              <option value={currentRole}>{role.name}（当前）</option>
            ) : null}
            {[...groups.entries()].map(([key, roles]) => (
              <optgroup
                key={key}
                label={zhGroupLabel(
                  familyMeta(catalog, key)?.label ?? roles[0]?.family_label ?? FAMILY_LABEL[key] ?? key,
                )}
              >
                {roles.map((item) => (
                  <option key={item.role_key} value={item.role_key}>
                    {item.name} · {item.role_key}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
          <p className="rp-hint">
            换角色只改这个位置要求的判据与任务槽，不换节点类型，也不动已挂任务。
          </p>
          {switchRole.isError ? (
            <div className="rp-error">
              换角色失败：{(switchRole.error as Error).message}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
