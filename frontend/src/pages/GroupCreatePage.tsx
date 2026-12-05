import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AgentTemplate, GroupCreateIn, SeatPreview } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, PageHeader } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import {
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

import {
  CLOSURE_RULES,
  EMPTY,
  EXAMPLES,
  LEVELS,
  SEAT_LABELS,
  STEPS,
  familyRank,
  groupCreateBody,
  joinable,
  seatBlockReason,
  seatFixCandidates,
  type Draft,
  type StepKey,
} from "./group-create/model";

export default function GroupCreatePage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<StepKey>("idea");
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [err, setErr] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  /** 最近一次成功的席位预览：请求失败时不清空，四格继续显示上一次读数。 */
  const [seatPreview, setSeatPreview] = useState<SeatPreview | null>(null);
  const draftRef = useRef(draft);
  draftRef.current = draft;
  /** 预览请求序号：后发的覆盖先发的，旧的迟到响应直接丢弃。 */
  const seatSeq = useRef(0);

  /** 席位体检：成员 / 评审人数 / 代理开关 / 等级变化后 300ms 打一次预览。
   *  失败静默——预览只做提示，本地不阻塞表单；成功才覆盖上一次读数。 */
  useEffect(() => {
    if (draft.members.length === 0) {
      seatSeq.current += 1;
      setSeatPreview(null);
      return;
    }
    const seq = ++seatSeq.current;
    const timer = window.setTimeout(() => {
      api
        .previewSeatPlan(groupCreateBody(draftRef.current))
        .then((data) => {
          if (seq === seatSeq.current) setSeatPreview(data);
        })
        .catch(() => {
          /* 静默：后端不可用时保留最后一次成功的 seats，表单照常可提交。 */
        });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [draft.members, draft.reviewersMin, draft.reviewersMax, draft.proxy, draft.level]);

  const templates = useQuery({
    queryKey: ["templates", "group-picker"],
    queryFn: api.templates,
    staleTime: 60_000,
  });

  /** 组员候选：能参加讨论会的角色 + 搜索词，按能力家族归组（家族顺序固定）。 */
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
      .sort((a, b) => familyRank(a.key) - familyRank(b.key) || a.key.localeCompare(b.key));
  }, [templates.data, query]);

  /** 铺成一维矩阵：家族只作角色卡上的标签，不再各起一节标题——13 个角色 12 个家族，
     一节一个标题会把整页撑出三屏，人反而看不全。 */
  const roles = useMemo(() => groups.flatMap((group) => group.items), [groups]);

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

  /** 参数页的分段控件与确认页的参数摘要共用：都把「值」翻成人能读的一句。 */
  const closureRule = CLOSURE_RULES.find((rule) => rule.value === draft.closureRule) ?? CLOSURE_RULES[0];
  const levelInfo = LEVELS.find((level) => level.value === draft.level) ?? LEVELS[1];

  const create = useMutation({
    mutationFn: (body: GroupCreateIn) => api.createGroupMeeting(body),
    onSuccess: (data) => navigate(`/group/${data.run_id}`, { replace: true }),
    onError: (error: Error) => setErr(error.message || "发起失败"),
  });

  const index = STEPS.findIndex((item) => item.key === step);
  const seats = seatPreview?.seats ?? [];
  const why = blocked();
  /** 确认页只拦硬条件：席位不足仍允许提交，由后端 400 给具体文案。 */
  const confirmWhy = blocked(true);
  /** 推进条上的原因：确认页不再把「席位不足」当拦路牌，改由按钮旁的 fineprint 提示。 */
  const footWhy = step === "confirm" ? confirmWhy : why;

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

  /** 一键把工程席拉进来：优先补预览点名缺的角色，没有 fix 时退回默认工程席。 */
  function addEngineering() {
    const available = new Set((templates.data?.items ?? []).map((item) => item.role_key));
    const fixes = seatFixCandidates(seatPreview?.plan.gaps, draft.members).filter((key) =>
      available.has(key),
    );
    if (!fixes.length) return;
    setDraft((prev) => ({
      ...prev,
      members: Array.from(new Set([...prev.members, ...fixes])),
    }));
    setErr(null);
  }

  function blocked(allowSeatGap = false): string | null {
    if (!draft.idea.trim()) return "先写一句想法，组会没有议题就开不起来。";
    if (draft.idea.trim().length < 8) return "想法太短了，多写两句：要解决什么、给谁用。";
    // 四格体检：讨论/评审凑不齐人就开不了场。预览还没回来（seats 为空）时不拦，
    // 避免首屏误报；确认页传 allowSeatGap，席位不足只提示、不锁提交按钮。
    if (!allowSeatGap) {
      const seat = seatBlockReason(seats);
      if (seat) return seat;
    }
    // 组员这一项只在离开第一步之后才拦。第一步就要人把组员选完，而选组员的界面
    // 在第二步，等于把人锁死在第一屏 —— 之前就是这么卡住的。
    if (step !== "idea" && draft.members.length < 1) return "至少选择一位参会角色，否则组会无法进入讨论阶段。";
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
      setErr("至少选择一位参会角色，否则组会无法进入讨论阶段。");
      setStep("members");
      return;
    }
    create.mutate(groupCreateBody(draft));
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
        <div className={`mc-scroll mc-gw${step === "members" ? " is-wide" : ""}`}>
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
            <div className="mc-gw-panel mc-gw-roster">
              <div className="mc-gw-roster-head">
                <h2 className="mc-gw-title">参会角色</h2>
                <span className="mc-gw-roster-count">
                  {picked.length} / {joinableCount} 已选
                </span>
              </div>
              <p className="mc-gw-lead">
                候选为「角色」页中标注可参加讨论会的模板，按能力家族相邻排列。建议选{" "}
                <span className="mc-gw-nowrap">3 至 5 位</span>
                ，覆盖产品、工程、测试三类视角；人数越多，耗时与费用越高。
              </p>

              <div className="mc-gw-roster-tools">
                <label className="mc-gw-search">
                  <Icon name="search" size={13} />
                  <input
                    value={query}
                    placeholder="按名称、标识、简介或标签检索，如 architect、测试"
                    onChange={(event) => setQuery(event.target.value)}
                  />
                  {query ? (
                    <button type="button" className="mc-gw-search-clear" onClick={() => setQuery("")}>
                      <Icon name="close" size={11} />
                    </button>
                  ) : null}
                </label>
                <button type="button" className="mc-gw-roster-act" onClick={addEngineering}>
                  <Icon name="plus" size={11} />
                  补齐工程角色
                </button>
              </div>

              {picked.length > 0 ? (
                <div className="mc-gw-picked">
                  <b>已选 {picked.length} 位</b>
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
                  <button
                    type="button"
                    className="mc-gw-roster-clear"
                    onClick={() => patch({ members: [] })}
                  >
                    清空
                  </button>
                </div>
              ) : null}

              {templates.isLoading ? (
                <span className="mc-gw-note">正在加载角色目录…</span>
              ) : templates.isError ? (
                <span className="mc-gw-err">角色目录加载失败：{(templates.error as Error).message}</span>
              ) : joinableCount === 0 ? (
                <span className="mc-gw-empty-line">
                  角色目录中没有可参与讨论会的模板：请在「角色」页将「能参加哪种组会」勾选「讨论」。
                </span>
              ) : roles.length === 0 ? (
                <span className="mc-gw-empty-line">无匹配角色，请调整检索关键词。</span>
              ) : (
                <div className="mc-gw-roster-grid">
                  {roles.map((template) => {
                    const on = draft.members.includes(template.role_key);
                    return (
                      <button
                        key={template.role_key}
                        type="button"
                        className={`mc-gw-member${on ? " is-on" : ""}`}
                        onClick={() => toggleMember(template.role_key)}
                        aria-pressed={on}
                        title={on ? "从名单中移除" : "加入名单"}
                      >
                        <span className="mc-gw-member-head">
                          <span className="mc-gw-member-name">{template.name}</span>
                          <span className="mc-gw-member-key">{template.role_key}</span>
                          <span className="mc-gw-member-mark">
                            {on ? <Icon name="check" size={9} /> : null}
                          </span>
                        </span>
                        <span className="mc-gw-member-desc">
                          {templateBrief(template) || "未填写简介"}
                        </span>
                        <span className="mc-gw-member-tags">
                          <span className="mc-gw-tag">{templateGroup(template)}</span>
                          {templateTags(template)
                            .slice(1)
                            .map((tag) => (
                              <span key={tag} className="mc-gw-tag is-muted">
                                {tag}
                              </span>
                            ))}
                          {template.builtin ? null : <span className="mc-gw-tag is-muted">自建</span>}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {seats.length > 0 ? (
                <div
                  className="mc-gw-picked mc-gw-seat-strip"
                  title={seatPreview?.hint}
                  aria-label="席位实时体检"
                  style={{
                    gap: 6,
                    padding: "6px 10px",
                    border: "1px solid var(--mc-sep)",
                    borderRadius: 8,
                    background: "var(--mc-bg-sunken)",
                  }}
                >
                  <b>席位</b>
                  {seats.map((seat) => (
                    <span
                      key={seat.seat}
                      className={`mc-gw-tag${seat.ok ? " is-muted" : ""}`}
                      title={`${seat.label || SEAT_LABELS[seat.seat]} ${seat.have}/${seat.need}${
                        seat.members.length ? ` · ${seat.members.join("、")}` : ""
                      }`}
                      style={
                        seat.ok
                          ? undefined
                          : {
                              color: "var(--mc-danger)",
                              background: "color-mix(in srgb, var(--mc-danger) 10%, transparent)",
                              boxShadow: "inset 0 0 0 1px var(--mc-danger)",
                            }
                      }
                    >
                      {seat.label || SEAT_LABELS[seat.seat]} {seat.have}/{seat.need}
                    </span>
                  ))}
                </div>
              ) : null}

              <p className="mc-gw-fineprint">
                {seatPreview?.hint ? `${seatPreview.hint} ` : null}
                未选工程角色时，讨论阶段缺少可行性判断，评审阶段也可能因评审人数不足而中止。
                {hiddenCount > 0
                  ? `另有 ${hiddenCount} 个角色模板未包含「讨论」，不参与组会；如需加入请在「角色」页调整。`
                  : null}
              </p>
            </div>
          ) : null}

          {step === "params" ? (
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
          ) : null}

          {step === "confirm" ? (
            <div className="mc-gw-panel">
              <h2 className="mc-gw-title">确认并开始组会</h2>
              <p className="mc-gw-lead">开始后按协议自动推进，仅在确认点暂停、等待你的裁决。</p>

              <div className="mc-gw-sum">
                <div className="mc-gw-sum-row">
                  <span className="mc-gw-sum-k">议题</span>
                  <span className="mc-gw-sum-v">{draft.idea.trim() || "（未填写）"}</span>
                </div>
                <div className="mc-gw-sum-row">
                  <span className="mc-gw-sum-k">参会角色</span>
                  <span className="mc-gw-sum-v">
                    {picked.length ? picked.map((role) => role.name).join(" · ") : "（未选择）"}
                  </span>
                </div>
                <div className="mc-gw-sum-row">
                  <span className="mc-gw-sum-k">运行参数</span>
                  <span className="mc-gw-sum-v mc-gw-chipset">
                    <span className="mc-gw-chip">
                      <i>轮次</i>
                      {draft.roundsMax || "5"}
                    </span>
                    <span className="mc-gw-chip">
                      <i>收敛</i>
                      {closureRule.label}
                    </span>
                    <span className="mc-gw-chip">
                      <i>评审</i>
                      {draft.reviewersMin || "2"}–{draft.reviewersMax || "3"} 位
                    </span>
                    <span className="mc-gw-chip">
                      <i>主持人代答</i>
                      {draft.proxy ? "开" : "关"}
                    </span>
                    <span className="mc-gw-chip">
                      <i>自动化</i>
                      {levelInfo.value} {levelInfo.label.replace(/^L\d+\s*/, "")}
                    </span>
                    <span className="mc-gw-chip">
                      <i>预算</i>
                      {draft.budget ? `${draft.budget} tokens` : "默认上限"}
                    </span>
                  </span>
                </div>
              </div>

              <div className="mc-gw-mat">
                <div className="mc-gw-mat-head">
                  <span>
                    背景材料
                    <span className="mc-gw-mat-tag">可选</span>
                  </span>
                  <Btn onClick={() => patch({ materials: [...draft.materials, { name: "", content: "" }] })}>
                    <Icon name="plus" size={12} />
                    添加材料
                  </Btn>
                </div>
                {draft.materials.length === 0 ? (
                  <span className="mc-gw-empty-line">
                    可粘贴需求原文、接口文档或报错日志，作为全体参会角色的共同背景材料。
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
          {footWhy ? <span className="mc-gw-reason">{footWhy}</span> : null}
          <span className="mc-gw-foot-right">
            {step === "confirm" && seatPreview && !seatPreview.ok && seatPreview.hint ? (
              <span
                className="mc-gw-fineprint"
                title={seatPreview.hint}
                style={{ maxWidth: 280, textAlign: "right" }}
              >
                {seatPreview.hint}
              </span>
            ) : null}
            {index > 0 ? (
              <Btn onClick={() => setStep(STEPS[index - 1].key)}>上一步</Btn>
            ) : (
              <span />
            )}
            {step === "confirm" ? (
              <Btn primary onClick={submit} disabled={create.isPending || Boolean(confirmWhy)}>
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
