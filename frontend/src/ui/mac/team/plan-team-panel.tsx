import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { InputNumber, Select } from "antd";
import { api } from "../../../api/client";
import type {
  FamilyDefault,
  HeterogeneityFinding,
  TeamAssignment,
  TeamFamily,
  TeamStrategy,
} from "../../../api/types";
import { Chip, Dot, IconButton } from "../kit";
import "../../mac/team.css";
import "./plan-team-panel.css";

/* ── 词表 ─────────────────────────────────────────────────────────────── */

const STRATEGY_ITEMS: { value: TeamStrategy; label: string }[] = [
  { value: "homogeneous", label: "同构" },
  { value: "heterogeneous", label: "异构" },
  { value: "vendor-diverse", label: "跨供应商" },
];

const STRATEGY_HELP: Record<TeamStrategy, string> = {
  homogeneous: "所有角色共用一个模型，最省事也最容易被同一个盲点骗过。",
  heterogeneous: "同一家族内的角色尽量落在不同模型上，判定更容易互相纠错。",
  "vendor-diverse": "跨供应商轮换，连供应商级故障也不会一起倒。",
};

const FAMILY_LABEL: Record<string, string> = {
  entrance: "入口",
  plan: "规划",
  exec: "执行",
  control: "控制",
  judge: "判定",
  state: "状态",
  human: "人工",
  govern: "治理",
};

const FAMILY_DEFAULTS: { key: TeamFamily; label: string; hint: string }[] = [
  { key: "judge", label: "判定族", hint: "评审、门禁、复核类节点" },
  { key: "exec", label: "执行族", hint: "开发、集成、交付类节点" },
  { key: "plan", label: "规划族", hint: "方案、需求、设计、拆解类节点" },
];

const SEVERITY_TONE: Record<HeterogeneityFinding["severity"], "bad" | "wait" | "run"> = {
  error: "bad",
  warn: "wait",
  info: "run",
};

const SEVERITY_LABEL: Record<HeterogeneityFinding["severity"], string> = {
  error: "错误",
  warn: "警告",
  info: "提示",
};

/* 后端 findings 的 message 是英文，code 才是稳定契约：按下发的 code 出中文。 */
const FINDING_TEXT: Record<string, (finding: HeterogeneityFinding) => string> = {
  "HET-NO-JUDGE": () => "还没有判定节点，异构防御没有真正生效。",
  "HET-THIN-JUDGE": () => "只有一个判定节点，交叉复核至少要两个独立托管的判定者。",
  "HET-MISSING-MODEL": () => "有判定节点既没绑定模型也没继承到默认模型。",
  "HET-SHARED-MODEL": (finding) => {
    const at = /#(\d+)/.exec(finding.message);
    return at ? `多个判定节点共用模型 #${at[1]}，同一个盲点会被确认两次。` : "多个判定节点共用同一模型。";
  },
  "HET-SINGLE-VENDOR": () => "判定节点全部来自同一个供应商，一次故障会带偏所有裁定。",
  "HET-NO-FALLBACK": () => "有判定节点没有备选模型，供应商故障时没有退路。",
};

function findingText(finding: HeterogeneityFinding): string {
  return FINDING_TEXT[finding.code]?.(finding) ?? finding.message;
}

function shortModel(name: string | null, display: string | null): string {
  const text = display?.trim() || name?.trim() || "未绑模型";
  return text.length > 22 ? `${text.slice(0, 21)}…` : text;
}

/* ── 组件 ─────────────────────────────────────────────────────────────── */

export interface PlanTeamPanelProps {
  planId: string;
  planName: string;
  /** 只读：已提交/归档/回看快照时不允许改配置。 */
  readOnly?: boolean;
  /** 画布上点中的节点：面板据此高亮并滚到那一行。 */
  targetUid?: string | null;
  onTargetChange?: (nodeUid: string | null) => void;
  onClose: () => void;
  onNotice?: (tone: "ok" | "bad", text: string) => void;
}

export function PlanTeamPanel({
  planId,
  planName,
  readOnly = false,
  targetUid,
  onTargetChange,
  onClose,
  onNotice,
}: PlanTeamPanelProps) {
  const client = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [busyUid, setBusyUid] = useState<string | null>(null);

  const teamQuery = useQuery({
    queryKey: ["team-plan", planId],
    queryFn: () => api.teamOfPlan(planId),
    staleTime: 5_000,
  });
  const candidates = useQuery({ queryKey: ["team-candidates"], queryFn: api.teamCandidates, staleTime: 30_000 });
  const teams = useQuery({ queryKey: ["team-configs"], queryFn: () => api.teamConfigs(), staleTime: 10_000 });

  const team = teamQuery.data ?? null;
  const teamId = team?.id ?? null;
  const report = team?.heterogeneity ?? null;

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  const groups = useMemo(() => {
    const byProvider = new Map<string, { label: string; options: { value: number; label: string }[] }>();
    for (const item of candidates.data?.items ?? []) {
      const key = item.provider_name || "未命名供应商";
      if (!byProvider.has(key)) byProvider.set(key, { label: key, options: [] });
      byProvider.get(key)!.options.push({
        value: item.model_id,
        label: shortModel(item.model_name, item.display_name),
      });
    }
    return [...byProvider.values()];
  }, [candidates.data]);

  const modelLabel = useMemo(() => {
    const map = new Map<number, string>();
    for (const item of candidates.data?.items ?? []) {
      map.set(item.model_id, shortModel(item.model_name, item.display_name));
    }
    return map;
  }, [candidates.data]);

  const copySources = useMemo(
    () => (teams.data?.items ?? []).filter((item) => item.plan_id && item.plan_id !== planId),
    [teams.data, planId],
  );

  function reload() {
    void client.invalidateQueries({ queryKey: ["team-plan", planId] });
    void client.invalidateQueries({ queryKey: ["team-summaries"] });
  }

  function toast(tone: "ok" | "bad", text: string) {
    setError(tone === "bad" ? text : null);
    onNotice?.(tone, text);
  }

  const saveAssignment = useMutation({
    mutationFn: async (input: { nodeUid: string; patch: Partial<TeamAssignment> & { model_id?: number | null } }) => {
      if (!teamId) throw new Error("团队还没就绪");
      return api.putTeamAssignments(teamId, [
        {
          node_uid: input.nodeUid,
          model_id: input.patch.model_id ?? null,
          fallback_model_id: input.patch.fallback_model_id ?? null,
          concurrency: input.patch.concurrency,
          timeout_s: input.patch.timeout_s,
          budget_tokens: input.patch.budget_tokens,
          temperature: input.patch.temperature,
        },
      ]);
    },
    onMutate: (input) => setBusyUid(input.nodeUid),
    onSuccess: (_data, input) => {
      reload();
      toast("ok", `${input.nodeUid} 已更新`);
    },
    onError: (error: Error) => toast("bad", error.message),
    onSettled: () => setBusyUid(null),
  });

  const saveTeam = useMutation({
    mutationFn: async (input: { strategy?: TeamStrategy; default_model_id?: number | null }) => {
      if (!teamId) throw new Error("团队还没就绪");
      return api.patchTeam(teamId, input);
    },
    onSuccess: () => {
      reload();
      toast("ok", "团队默认已更新");
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const saveFamily = useMutation({
    mutationFn: async (items: Partial<Record<TeamFamily, FamilyDefault>>) => {
      if (!teamId) throw new Error("团队还没就绪");
      return api.putTeamFamilyDefaults(teamId, items);
    },
    onSuccess: () => {
      reload();
      toast("ok", "族默认已更新");
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const restructure = useMutation({
    mutationFn: async (strategy: TeamStrategy) => {
      if (!teamId) throw new Error("团队还没就绪");
      return api.instantiateTeam(teamId, { plan_id: planId, strategy, overwrite: true });
    },
    onSuccess: (result) => {
      reload();
      toast("ok", `已重排：新建 ${result.created} / 更新 ${result.updated} / 保留覆盖 ${result.kept}`);
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const copyFrom = useMutation({
    mutationFn: async (sourceId: string) => {
      if (!teamId) throw new Error("团队还没就绪");
      return api.copyTeamFrom(teamId, sourceId);
    },
    onSuccess: (result) => {
      reload();
      toast("ok", `已复制（覆盖 ${result.copied}，跳过 ${result.skipped}）`);
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  /* 换绑：横幅删掉后，这里是唯一能把已有团队挂到本计划 / 从别的计划挪过来的地方。
     先解绑旧的再绑新的，中途失败只会落成"暂时没有团队"，重选一次即可恢复。 */
  const bindTeam = useMutation({
    mutationFn: async (nextTeamId: string) => {
      if (nextTeamId === teamId) return;
      if (teamId) await api.patchTeam(teamId, { plan_id: null });
      await api.patchTeam(nextTeamId, { plan_id: planId });
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["team-configs"] });
      void client.invalidateQueries({ queryKey: ["team-configs", "all"] });
      void client.invalidateQueries({ queryKey: ["team-summaries"] });
      reload();
      toast("ok", "已换绑团队");
    },
    onError: (error: Error) => toast("bad", error.message),
  });

  const assignments = team?.assignments ?? [];
  const disabled = readOnly || !teamId;
  const teamOptions = (teams.data?.items ?? []).map((item) => ({
    value: item.id,
    label: item.plan_id && item.plan_id !== planId ? `${item.name} · 已绑其它计划` : item.name,
  }));

  return (
    <div className="mc-pteam" role="dialog" aria-modal="true" aria-label="团队配置">
      <div className="mc-pteam-scrim" onClick={onClose} />

      <div className="mc-pteam-panel">
        <header className="mc-pteam-head">
          <div className="mc-pteam-head-main">
            <div className="mc-pteam-title">
              团队配置
              <span className="mc-pteam-sub">为这个编排里的每个节点分配模型与资源</span>
            </div>
            <div className="mc-pteam-meta">
              <span className="mc-pteam-plan">{planName}</span>
              {readOnly ? <Chip tone="warn">只读</Chip> : null}
              {report ? (
                <span className={`mc-pteam-score ${report.ok ? "is-ok" : "is-bad"}`}>
                  <Dot tone={report.ok ? "ok" : "bad"} />
                  异构 {report.score}
                </span>
              ) : null}
            </div>
          </div>
          <div className="mc-pteam-head-acts">
            <Select
              size="small"
              className="mc-pteam-bind"
              placeholder="选择团队"
              value={teamId}
              disabled={readOnly || bindTeam.isPending || teams.isPending}
              onChange={(value) => {
                if (value) bindTeam.mutate(String(value));
              }}
              options={teamOptions}
            />
            {copySources.length > 0 ? (
              <Select
                size="small"
                className="mc-pteam-copy"
                placeholder="从其它计划复制"
                value={null}
                disabled={disabled || copyFrom.isPending}
                onChange={(value) => copyFrom.mutate(String(value))}
                options={copySources.map((item) => ({ value: item.plan_id as string, label: item.name }))}
              />
            ) : null}
            <button
              type="button"
              className="mc-btn"
              onClick={() => restructure.mutate((team?.strategy ?? "heterogeneous") as TeamStrategy)}
              disabled={disabled || restructure.isPending}
            >
              按策略重排
            </button>
            <IconButton icon="close" label="关闭（Esc）" onClick={onClose} />
          </div>
        </header>

        {error ? (
          <div className="mc-pteam-err" role="alert">
            {error}
            <button type="button" className="mc-btn is-ghost" onClick={() => setError(null)}>
              知道了
            </button>
          </div>
        ) : null}

        <div className="mc-pteam-body">
          <section className="mc-pteam-left" aria-label="节点分配">
            <div className="mc-pteam-toolbar">
              <span className="mc-pteam-label">策略</span>
              <div className="mc-seg" role="tablist" aria-label="模型策略">
                {STRATEGY_ITEMS.map((item) => (
                  <button
                    key={item.value}
                    type="button"
                    role="tab"
                    aria-selected={(team?.strategy ?? "heterogeneous") === item.value}
                    className={`mc-seg-item ${(team?.strategy ?? "heterogeneous") === item.value ? "is-on" : ""}`}
                    disabled={disabled || saveTeam.isPending}
                    onClick={() => saveTeam.mutate({ strategy: item.value })}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              <span className="mc-pteam-hint">{STRATEGY_HELP[(team?.strategy ?? "heterogeneous") as TeamStrategy]}</span>
              <span className="mc-pteam-spacer" />
              <span className="mc-pteam-label">计划默认</span>
              <Select
                size="small"
                className="mc-pteam-model"
                value={team?.default_model_id ?? undefined}
                placeholder="未设置"
                allowClear
                disabled={disabled || saveTeam.isPending}
                onChange={(value) => saveTeam.mutate({ default_model_id: value ?? null })}
                options={groups}
              />
            </div>

            <div className="mc-pteam-tablewrap">
              <table className="mc-pteam-table">
                <thead>
                  <tr>
                    <th scope="col">节点</th>
                    <th scope="col">模型</th>
                    <th scope="col">兜底</th>
                    <th scope="col">并发</th>
                    <th scope="col">超时</th>
                    <th scope="col">预算</th>
                    <th scope="col">温度</th>
                    <th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {assignments.map((item) => {
                    const on = item.node_uid === targetUid;
                    return (
                      <tr
                        key={item.node_uid}
                        className={on ? "is-on" : ""}
                        onClick={() => onTargetChange?.(item.node_uid)}
                      >
                        <td>
                          <div className="mc-pteam-node">
                            <span className="mc-pteam-node-name">{item.node_name || item.node_uid}</span>
                            <span className="mc-pteam-node-meta">
                              <span className="mc-pteam-fam">{FAMILY_LABEL[item.family] ?? item.family}</span>
                              <code>{item.type_key || item.node_uid}</code>
                              {item.pinned ? (
                                <span className="mc-pteam-pin" title="人工覆盖：改策略不会动它">
                                  已固定
                                </span>
                              ) : null}
                              {busyUid === item.node_uid ? <span className="mc-pteam-saving">保存中…</span> : null}
                            </span>
                          </div>
                        </td>
                        <td>
                          <Select
                            size="small"
                            className="mc-pteam-model"
                            value={item.model_id ?? undefined}
                            placeholder="继承"
                            disabled={disabled}
                            onChange={(value) =>
                              saveAssignment.mutate({ nodeUid: item.node_uid, patch: { model_id: value ?? null } })
                            }
                            options={groups}
                          />
                          <div className="mc-pteam-effective">
                            {item.model_id == null ? "按族/计划默认" : modelLabel.get(item.model_id) ?? ""}
                          </div>
                        </td>
                        <td>
                          <Select
                            size="small"
                            className="mc-pteam-model is-short"
                            value={item.fallback_model_id ?? undefined}
                            placeholder="无"
                            allowClear
                            disabled={disabled}
                            onChange={(value) =>
                              saveAssignment.mutate({
                                nodeUid: item.node_uid,
                                patch: { fallback_model_id: value ?? null },
                              })
                            }
                            options={groups}
                          />
                        </td>
                        <td>
                          <InputNumber
                            size="small"
                            min={1}
                            max={8}
                            value={item.concurrency}
                            disabled={disabled}
                            onChange={(value) =>
                              saveAssignment.mutate({
                                nodeUid: item.node_uid,
                                patch: { concurrency: Number(value ?? 1) },
                              })
                            }
                          />
                        </td>
                        <td>
                          <InputNumber
                            size="small"
                            min={10}
                            max={7200}
                            step={30}
                            value={item.timeout_s}
                            disabled={disabled}
                            onChange={(value) =>
                              saveAssignment.mutate({
                                nodeUid: item.node_uid,
                                patch: { timeout_s: Number(value ?? 900) },
                              })
                            }
                          />
                        </td>
                        <td>
                          <InputNumber
                            size="small"
                            min={0}
                            step={10000}
                            value={item.budget_tokens}
                            disabled={disabled}
                            onChange={(value) =>
                              saveAssignment.mutate({
                                nodeUid: item.node_uid,
                                patch: { budget_tokens: Number(value ?? 0) },
                              })
                            }
                          />
                        </td>
                        <td>
                          <InputNumber
                            size="small"
                            min={0}
                            max={2}
                            step={0.1}
                            value={item.temperature}
                            disabled={disabled}
                            onChange={(value) =>
                              saveAssignment.mutate({
                                nodeUid: item.node_uid,
                                patch: { temperature: Number(value ?? 0.2) },
                              })
                            }
                          />
                        </td>
                        <td>
                          <button
                            type="button"
                            className="mc-btn is-ghost"
                            disabled={disabled || item.model_id == null}
                            onClick={(event) => {
                              event.stopPropagation();
                              saveAssignment.mutate({ nodeUid: item.node_uid, patch: { model_id: null } });
                            }}
                          >
                            恢复继承
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {!assignments.length ? (
                    <tr>
                      <td colSpan={8} className="mc-pteam-empty">
                        这里还没有节点。先在上方画布编译或添加节点，再回来分配。
                      </td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </div>

            <div className="mc-pteam-families">
              <div className="mc-pteam-families-title">
                族默认
                <span>节点没写模型时按这里继承，逐节点覆盖始终优先</span>
              </div>
              {FAMILY_DEFAULTS.map((family) => {
                const current = team?.family_defaults?.[family.key] ?? { model_id: null, fallback_model_id: null };
                return (
                  <div className="mc-pteam-family" key={family.key}>
                    <div className="mc-pteam-family-name">
                      <b>{family.label}</b>
                      <span>{family.hint}</span>
                    </div>
                    <Select
                      size="small"
                      className="mc-pteam-model"
                      value={current.model_id ?? undefined}
                      placeholder="继承计划默认"
                      allowClear
                      disabled={disabled}
                      onChange={(value) =>
                        saveFamily.mutate({
                          ...Object.fromEntries(
                            FAMILY_DEFAULTS.map((item) => [
                              item.key,
                              team?.family_defaults?.[item.key] ?? { model_id: null, fallback_model_id: null },
                            ]),
                          ),
                          [family.key]: { ...current, model_id: value ?? null },
                        })
                      }
                      options={groups}
                    />
                    <Select
                      size="small"
                      className="mc-pteam-model is-short"
                      value={current.fallback_model_id ?? undefined}
                      placeholder="无兜底"
                      allowClear
                      disabled={disabled}
                      onChange={(value) =>
                        saveFamily.mutate({
                          ...Object.fromEntries(
                            FAMILY_DEFAULTS.map((item) => [
                              item.key,
                              team?.family_defaults?.[item.key] ?? { model_id: null, fallback_model_id: null },
                            ]),
                          ),
                          [family.key]: { ...current, fallback_model_id: value ?? null },
                        })
                      }
                      options={groups}
                    />
                  </div>
                );
              })}
            </div>
          </section>

          <aside className="mc-pteam-right" aria-label="异构体检">
            <div className={`mc-team-health ${report ? (report.ok ? "" : "is-bad") : "is-warn"}`}>
              <div className="mc-team-scorenum">
                <b>{report?.score ?? "—"}</b>
                <span>/100</span>
              </div>
              <div className="mc-team-scorelabel">异构模型防御</div>
              <div className="mc-team-stats">
                <div className="mc-team-stat">
                  <b>{report?.judge_nodes ?? 0}</b>
                  <span>判定节点</span>
                </div>
                <div className="mc-team-stat">
                  <b>{report?.distinct_models ?? 0}</b>
                  <span>不同模型</span>
                </div>
                <div className="mc-team-stat">
                  <b>{report?.distinct_providers ?? 0}</b>
                  <span>供应商</span>
                </div>
              </div>
              <div className="mc-team-findings">
                {(report?.findings ?? []).map((finding) => (
                  <div className="mc-team-finding" key={`${finding.code}-${finding.nodes.join("-")}`}>
                    <span className={`mc-team-sev is-${SEVERITY_TONE[finding.severity]}`}>
                      {SEVERITY_LABEL[finding.severity]}
                    </span>
                    <div>
                      <div className="mc-team-fcode">{finding.code}</div>
                      <div className="mc-team-fmsg">{findingText(finding)}</div>
                      {finding.nodes.length ? (
                        <div className="mc-team-nodes">
                          {finding.nodes.map((uid) => (
                            <button
                              type="button"
                              className="mc-team-nodechip"
                              key={uid}
                              onClick={() => onTargetChange?.(uid)}
                            >
                              {uid}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  </div>
                ))}
                {report && !report.findings.length ? (
                  <div className="mc-team-finding">
                    <span className="mc-team-sev is-run">通过</span>
                    <div>
                      <div className="mc-team-fmsg">判定节点已经分散在多个模型/供应商上。</div>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
            <p className="mc-pteam-note">
              运行启动时会把当前配置快照进节点；之后的改动不影响已开始的运行。判定族（judge）决定异构分数，开发节点同模型不算缺陷。
            </p>
          </aside>
        </div>
      </div>
    </div>
  );
}
