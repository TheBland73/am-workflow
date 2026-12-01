import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AgentTemplate, GroupCreateIn, MaterialIn } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, PageHeader } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { LEVEL_NAME, LEVEL_TEXT } from "../ui/mac/meeting-labels";
import {
  suitsDiscussion,
  templateBrief,
  templateGroup,
  templateHaystack,
  templateTags,
} from "../ui/mac/meeting-roles";
import "../ui/mac/group-wizard.css";

/**
 * 新建组会：想法 → 组员 → 参数 → 确认。
 *
 * 一次组会就是一个 run（`template_key="group_meeting"`），所以这里的四步只是
 * 把「想法 + 名单 + 参数 + 背景材料」攒成一个请求体，其余全部交给后端模板。
 * 逐步推进而不是一屏铺满，是因为组会成败基本取决于名单与轮次上限这两项，
 * 先让人把这两件事想清楚，比把七个字段一次性摊在眼前有效。
 */

type StepKey = "idea" | "members" | "params" | "confirm";

const STEPS: { key: StepKey; label: string; en: string }[] = [
  { key: "idea", label: "想法", en: "IDEA" },
  { key: "members", label: "组员", en: "MEMBERS" },
  { key: "params", label: "参数", en: "PARAMS" },
  { key: "confirm", label: "确认", en: "GO" },
];

/** 工程席：默认一键补进名单的三位。与后端 roles.py 的 role_key 一致。 */
const ENGINEERING_SEATS = ["dev", "design", "task_breaker"];

const EXAMPLES = [
  "做一个内部工单系统：员工提单、主管审批、按 SLA 升级，支持附件与搜索。",
  "把现有报表导出改成异步任务：点一次生成，后台跑，完成后站内通知并可下载。",
  "给移动端加离线缓存：断网可看最近 20 条消息，恢复网络自动同步。",
];

/** 收敛规则：取值与 `templates/group_meeting.json` 的 `closure_rule.choices` 一致。 */
const CLOSURE_RULES: { value: string; label: string; hint: string }[] = [
  { value: "unanimous", label: "全员同意", hint: "所有议题都没人反对才算收敛，最慢但结论最硬" },
  { value: "facilitator_rules", label: "多数同意", hint: "主持人按规则裁定收口，快一些，可能留下保留意见" },
  { value: "no_objection", label: "两轮无异议", hint: "连续两轮无人反对即收口，最省轮次，适合低风险想法" },
];

const LEVELS: { value: string; label: string; hint: string }[] = ["L1", "L2", "L3"].map((value) => ({
  value,
  label: `${value} ${LEVEL_NAME[value] ?? value}`,
  hint: LEVEL_TEXT[value] ?? "",
}));

type Draft = {
  idea: string;
  members: string[];
  roundsMax: string;
  closureRule: string;
  proxy: boolean;
  reviewersMin: string;
  reviewersMax: string;
  level: string;
  budget: string;
  materials: MaterialIn[];
};

const EMPTY: Draft = {
  idea: "",
  members: [],
  roundsMax: "5",
  closureRule: "unanimous",
  proxy: true,
  reviewersMin: "2",
  reviewersMax: "3",
  level: "L2",
  budget: "",
  materials: [],
};

/** 组员取自角色模板（`/agent-templates`，「角色」页那批），不是引擎的节点角色目录。
 *
 * 后端把名单写进 `rosters.participants.role_keys` 后只认角色模板：先查
 * `agent_templates` 是否存在，再按 `meta.meeting_roles` 判断能不能参加讨论会。
 * 以前这里读的是 `GET /roles`（55 条节点角色，一条一个节点类型），选出来的 key
 * 大多不是角色模板，开局就被后端 400 顶回来。候选口径统一收在 `meeting-roles.ts`。 */
const joinable = suitsDiscussion;

export default function GroupCreatePage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<StepKey>("idea");
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [err, setErr] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const templates = useQuery({
    queryKey: ["templates", "group-picker"],
    queryFn: api.templates,
    staleTime: 60_000,
  });

  /** 组员候选：能参加讨论会的角色 + 搜索词，按第一个标签分组，人多的一组靠前。 */
  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const list = (templates.data?.items ?? [])
      .filter(joinable)
      .filter((template) => !needle || templateHaystack(template).includes(needle));
    const map = new Map<string, AgentTemplate[]>();
    for (const template of list) {
      const key = templateGroup(template);
      const found = map.get(key);
      if (found) found.push(template);
      else map.set(key, [template]);
    }
    return [...map.entries()]
      .map(([key, items]) => ({ key, items }))
      .sort((a, b) => b.items.length - a.items.length || a.key.localeCompare(b.key));
  }, [templates.data, query]);

  /** 能当组员的角色总数：搜索没命中时用它区分「没有角色」与「没有匹配」。 */
  const joinableCount = useMemo(
    () => (templates.data?.items ?? []).filter(joinable).length,
    [templates.data],
  );

  /** 没勾「讨论」因而不进名单的角色数：解释「为什么主持人不在候选里」。 */
  const hiddenCount = (templates.data?.items ?? []).length - joinableCount;

  const picked = useMemo(
    () => (templates.data?.items ?? []).filter((template) => draft.members.includes(template.role_key)),
    [templates.data, draft.members],
  );

  const create = useMutation({
    mutationFn: (body: GroupCreateIn) => api.createGroupMeeting(body),
    onSuccess: (data) => navigate(`/group/${data.run_id}`, { replace: true }),
    onError: (error: Error) => setErr(error.message || "发起失败"),
  });

  const index = STEPS.findIndex((item) => item.key === step);
  const why = blocked();

  function patch(next: Partial<Draft>) {
    setDraft((prev) => ({ ...prev, ...next }));
    setErr(null);
  }

  function toggleMember(roleKey: string) {
    setDraft((prev) => {
      const has = prev.members.includes(roleKey);
      return {
        ...prev,
        members: has ? prev.members.filter((key) => key !== roleKey) : [...prev.members, roleKey],
      };
    });
    setErr(null);
  }

  /** 一键把工程席拉进来：讨论会里有人替「能不能做」说话，评审也更容易凑够人。 */
  function addEngineering() {
    const available = new Set((templates.data?.items ?? []).map((item) => item.role_key));
    const seats = ENGINEERING_SEATS.filter((key) => available.has(key));
    if (!seats.length) return;
    setDraft((prev) => ({
      ...prev,
      members: Array.from(new Set([...prev.members, ...seats])),
    }));
    setErr(null);
  }

  function blocked(): string | null {
    if (!draft.idea.trim()) return "先写一句想法，组会没有议题就开不起来。";
    if (draft.idea.trim().length < 8) return "想法太短了，多写两句：要解决什么、给谁用。";
    // 组员这一项只在离开第一步之后才拦。第一步就要人把组员选完，而选组员的界面
    // 在第二步，等于把人锁死在第一屏 —— 之前就是这么卡住的。
    if (step !== "idea" && draft.members.length < 1) return "至少选一位组员，否则没人发言。";
    return null;
  }

  function next() {
    const why = blocked();
    if (why) {
      setErr(why);
      return;
    }
    const at = Math.min(index + 1, STEPS.length - 1);
    setStep(STEPS[at].key);
  }

  function submit() {
    // 缺什么退回哪一步，别一律退回第一步 —— 那人得从头再走一遍。
    if (!draft.idea.trim() || draft.idea.trim().length < 8) {
      setErr("想法太短了，多写两句：要解决什么、给谁用。");
      setStep("idea");
      return;
    }
    if (draft.members.length < 1) {
      setErr("至少选一位组员，否则没人发言。");
      setStep("members");
      return;
    }
    const min = Math.min(5, Math.max(1, Number(draft.reviewersMin) || 2));
    const max = Math.min(5, Math.max(min, Number(draft.reviewersMax) || min));
    const rounds = Math.min(6, Math.max(2, Number(draft.roundsMax) || 5));
    const budget = Number(draft.budget);
    create.mutate({
      idea: draft.idea.trim(),
      members: draft.members.map((roleKey) => ({ role_key: roleKey })),
      params: {
        rounds_max: rounds,
        closure_rule: draft.closureRule,
        proxy_enabled: draft.proxy,
        reviewers_min: min,
        reviewers_max: max,
      },
      level: draft.level,
      materials: draft.materials.filter((item) => item.content.trim().length > 0),
      ...(Number.isFinite(budget) && budget > 0 ? { budget_tokens: budget } : {}),
    });
  }

  return (
    <Shell>
      <PageHeader
        eyebrow="新建组会"
        title="发起一场组会"
        sub="一个想法交给一组组员：讨论 → 方案 → 多方评价 → 需求。收敛后输出可确认的需求规格。"
        right={
          <Btn onClick={() => navigate("/group")}>
            <Icon name="back" size={13} />
            返回列表
          </Btn>
        }
      />

      <div className="mc-body">
        <div className="mc-scroll mc-gw">
          <div className="mc-gw-sheet">
            <div className="mc-gw-prog">
              {STEPS.map((item, at) => (
                <button
                  key={item.key}
                  type="button"
                  className={`mc-gw-seg${at === index ? " is-on" : ""}${at < index ? " is-done" : ""}`}
                  onClick={() => (at < index ? setStep(item.key) : next())}
                  disabled={at > index && Boolean(blocked())}
                  aria-current={at === index ? "step" : undefined}
                >
                  <span className="mc-gw-seg-bar" />
                  <span className="mc-gw-seg-name">
                    {at < index ? <Icon name="check" size={10} /> : <b>{at + 1}</b>}
                    {item.label}
                  </span>
                </button>
              ))}
            </div>

          {step === "idea" ? (
            <div className="mc-gw-panel">
              <h2 className="mc-gw-title">这次要解决什么问题？</h2>
              <p className="mc-gw-lead">
                写清「做什么、给谁用、什么算做完」。组员会围绕它讨论，评价也会以它为准绳。
              </p>
              <textarea
                className="mc-gw-textarea"
                value={draft.idea}
                placeholder="例：做一个内部工单系统，员工提单、主管审批、按 SLA 升级，支持附件与搜索。"
                onChange={(event) => patch({ idea: event.target.value })}
                rows={5}
              />
              <div className="mc-gw-examples">
                <span className="mc-gw-examples-label">不知道怎么写？点一个示例当草稿</span>
                {EXAMPLES.map((example, at) => (
                  <button
                    key={example}
                    type="button"
                    className="mc-gw-example"
                    onClick={() => patch({ idea: example })}
                  >
                    <span className="mc-gw-example-n">示例 {at + 1}</span>
                    <span className="mc-gw-example-text">{example}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {step === "members" ? (
            <div className="mc-gw-panel">
              <h2 className="mc-gw-title">谁来说话？</h2>
              <p className="mc-gw-lead">
                从「角色」里的角色模板挑人，按标签分组。建议 3–5 位，覆盖产品、研发、测试三种视角；
                人越多耗时线性增长，收益递减。只列「能参加哪种组会」勾了「讨论」的角色。
              </p>

              <div className="mc-gw-quick">
                <button type="button" className="mc-btn" onClick={addEngineering}>
                  + 工程席（dev / design / task_breaker）
                </button>
                <span className="mc-gw-quick-note">
                  不拉工程角色，讨论会里就没人替「能不能做」说话；评审也可能因为凑不出评审人而停下。
                </span>
              </div>

              <div className="mc-gw-picked">
                {picked.length === 0 ? (
                  <span className="mc-gw-empty-line">还没有组员</span>
                ) : (
                  <>
                    <b>{picked.length} 位</b>
                    {picked.map((template) => (
                      <button
                        key={template.role_key}
                        type="button"
                        className="mc-gw-tag"
                        onClick={() => toggleMember(template.role_key)}
                        title="点击移除"
                      >
                        {template.name}
                        <Icon name="close" size={9} />
                      </button>
                    ))}
                  </>
                )}
              </div>

              <label className="mc-gw-search">
                <Icon name="search" size={13} />
                <input
                  value={query}
                  placeholder="搜角色名、key、简介或标签，例如 architect、测试"
                  onChange={(event) => setQuery(event.target.value)}
                />
                {query ? (
                  <button type="button" className="mc-gw-search-clear" onClick={() => setQuery("")}>
                    <Icon name="close" size={11} />
                  </button>
                ) : null}
              </label>

              {templates.isLoading ? (
                <span className="mc-gw-note">正在取角色目录…</span>
              ) : templates.isError ? (
                <span className="mc-gw-err">角色目录取不到：{(templates.error as Error).message}</span>
              ) : joinableCount === 0 ? (
                <span className="mc-gw-empty-line">
                  角色目录里没有能参加讨论会的角色：到「角色」页把「能参加哪种组会」勾上「讨论」。
                </span>
              ) : groups.length === 0 ? (
                <span className="mc-gw-empty-line">没有匹配的角色，换个关键词试试。</span>
              ) : (
                groups.map((group) => (
                  <div key={group.key} className="mc-gw-group is-plain">
                    <div className="mc-gw-group-head">
                      {group.key}
                      <span>{group.items.length}</span>
                    </div>
                    <div className="mc-gw-members">
                      {group.items.map((template) => {
                        const on = draft.members.includes(template.role_key);
                        return (
                          <button
                            key={template.role_key}
                            type="button"
                            className={`mc-gw-member${on ? " is-on" : ""}`}
                            onClick={() => toggleMember(template.role_key)}
                          >
                            <span className="mc-gw-member-head">
                              <span className="mc-gw-member-name">{template.name}</span>
                              <span className="mc-gw-member-key">{template.role_key}</span>
                              {on ? <Icon name="check" size={11} /> : null}
                            </span>
                            <span className="mc-gw-member-desc">
                              {templateBrief(template) || "还没有写简介"}
                            </span>
                            <span className="mc-gw-member-tags">
                              {templateTags(template).map((tag) => (
                                <span key={tag} className="mc-gw-tag is-muted">
                                  {tag}
                                </span>
                              ))}
                              {template.builtin ? <span className="mc-gw-tag is-muted">内置</span> : null}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ))
              )}

              {hiddenCount > 0 ? (
                <span className="mc-gw-note">
                  另有 {hiddenCount} 个角色没勾「讨论」，不参与组会；要加人就到「角色」页改。
                </span>
              ) : null}
            </div>
          ) : null}

          {step === "params" ? (
            <div className="mc-gw-panel">
              <h2 className="mc-gw-title">让组会怎么开？</h2>
              <p className="mc-gw-lead">轮次上限决定「最多吵多久」，收敛规则决定「什么时候算谈拢」。</p>

              <div className="mc-gw-row">
                <span>讨论轮次上限</span>
                <input
                  className="mc-gw-num"
                  type="number"
                  min={2}
                  max={6}
                  value={draft.roundsMax}
                  onChange={(event) => patch({ roundsMax: event.target.value.replace(/[^\d]/g, "") })}
                />
                <span className="mc-gw-note">2–6 轮；到上限仍未一致会转成「轮次用尽」确认点</span>
              </div>

              <div className="mc-gw-group">
                <div className="mc-gw-group-head">收敛规则</div>
                <div className="mc-gw-choices">
                  {CLOSURE_RULES.map((rule) => (
                    <button
                      key={rule.value}
                      type="button"
                      className={`mc-gw-choice${draft.closureRule === rule.value ? " is-on" : ""}`}
                      onClick={() => patch({ closureRule: rule.value })}
                    >
                      <span>{rule.label}</span>
                      <span>{rule.hint}</span>
                      <span className="mc-gw-choice-key">{rule.value}</span>
                    </button>
                  ))}
                </div>
              </div>

              <div className="mc-gw-row">
                <span>有澄清问题时先让主持人代答</span>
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
                <span className="mc-gw-note">开启后未答的澄清问题记为假设，不阻塞组会</span>
              </div>

              <div className="mc-gw-row">
                <span>评价人数</span>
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
                <span className="mc-gw-note">至</span>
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
                <span className="mc-gw-note">位评审（1–5），多为不同家族以形成交叉意见</span>
              </div>

              <div className="mc-gw-row">
                <span>预算 token</span>
                <input
                  className="mc-gw-num"
                  type="number"
                  min={0}
                  step={1000}
                  placeholder="留空用默认"
                  value={draft.budget}
                  onChange={(event) => patch({ budget: event.target.value.replace(/[^\d]/g, "") })}
                />
                <span className="mc-gw-note">这一场组会最多烧多少 token；超了会被预算闸掐断</span>
              </div>

              <div className="mc-gw-group">
                <div className="mc-gw-group-head">自动化级别</div>
                <div className="mc-gw-choices">
                  {LEVELS.map((level) => (
                    <button
                      key={level.value}
                      type="button"
                      className={`mc-gw-choice${draft.level === level.value ? " is-on" : ""}`}
                      onClick={() => patch({ level: level.value })}
                    >
                      <span>{level.label}</span>
                      <span>{level.hint}</span>
                      <span className="mc-gw-choice-key">{level.value}</span>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : null}

          {step === "confirm" ? (
            <div className="mc-gw-panel">
              <h2 className="mc-gw-title">确认一下就开场</h2>
              <p className="mc-gw-lead">开场后组员会自己讨论，你只在确认点出现。</p>

              <div className="mc-gw-sum">
                <div className="mc-gw-sum-row">
                  <span className="mc-gw-sum-k">想法</span>
                  <span className="mc-gw-sum-v">{draft.idea.trim() || "（空）"}</span>
                </div>
                <div className="mc-gw-sum-row">
                  <span className="mc-gw-sum-k">组员</span>
                  <span className="mc-gw-sum-v">
                    {picked.length ? picked.map((role) => role.name).join(" · ") : "（未选）"}
                  </span>
                </div>
                <div className="mc-gw-sum-row">
                  <span className="mc-gw-sum-k">参数</span>
                  <span className="mc-gw-sum-v">
                    最多 {draft.roundsMax || "5"} 轮 ·{" "}
                    {CLOSURE_RULES.find((rule) => rule.value === draft.closureRule)?.label} · 评价{" "}
                    {draft.reviewersMin || "2"}–{draft.reviewersMax || "3"} 人 · 主持人代答
                    {draft.proxy ? "开" : "关"} · {draft.level} · 预算{" "}
                    {draft.budget ? `${draft.budget} tokens` : "默认"}
                  </span>
                </div>
              </div>

              <div className="mc-gw-mat">
                <div className="mc-gw-mat-head">
                  <span>背景材料（可选）</span>
                  <Btn onClick={() => patch({ materials: [...draft.materials, { name: "", content: "" }] })}>
                    <Icon name="plus" size={12} />
                    加一份
                  </Btn>
                </div>
                {draft.materials.length === 0 ? (
                  <span className="mc-gw-empty-line">
                    贴一段需求原文、接口文档或报错日志，组员会把它当共同背景。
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
          ) : null}

          {err ? (
            <div className="mc-gw-err">
              <Icon name="alert" size={13} />
              {err}
            </div>
          ) : null}
        <div className="mc-gw-foot">
          <span>
            {index + 1} / {STEPS.length} · {STEPS[index].label}
          </span>
          {why ? <span className="mc-gw-reason">{why}</span> : null}
          <span className="mc-gw-foot-right">
            {index > 0 ? (
              <Btn onClick={() => setStep(STEPS[index - 1].key)}>上一步</Btn>
            ) : (
              <span />
            )}
            {step === "confirm" ? (
              <Btn primary onClick={submit} disabled={create.isPending || Boolean(why)}>
                {create.isPending ? "正在开局…" : "开始组会"}
              </Btn>
            ) : (
              <Btn primary onClick={next} disabled={Boolean(why)}>
                下一步
              </Btn>
            )}
          </span>
        </div>
          </div>
        </div>
      </div>

    </Shell>
  );
}
