import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AgentTemplate, GroupCreateIn, SeatPreview } from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { Btn, PageHeader } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { templateGroup, templateHaystack } from "../ui/mac/meeting-roles";
import "../ui/mac/group-wizard.css";

/**
 * 新建组会：想法 → 组员 → 参数 → 确认。
 *
 * 一次组会就是一个 run（`template_key="group_meeting"`），所以这里的四步只是
 * 把「想法 + 名单 + 参数 + 背景材料」攒成一个请求体，其余全部交给后端模板。
 * 逐步推进而不是一屏铺满，是因为组会成败基本取决于名单与轮次上限这两项，
 * 先让人把这两件事想清楚，比把七个字段一次性摊在眼前有效。
 */

import { ConfirmPanel } from "./group-create/confirm-panel";
import {
  EMPTY,
  EXAMPLES,
  STEPS,
  familyRank,
  groupCreateBody,
  joinable,
  seatBlockReason,
  seatFixCandidates,
  type Draft,
  type StepKey,
} from "./group-create/model";
import { ParamsPanel } from "./group-create/params-panel";
import { RosterPanel } from "./group-create/roster-panel";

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
            <RosterPanel
              draft={draft}
              query={query}
              setQuery={setQuery}
              patch={patch}
              toggleMember={toggleMember}
              addEngineering={addEngineering}
              picked={picked}
              roles={roles}
              joinableCount={joinableCount}
              hiddenCount={hiddenCount}
              templates={templates}
              seats={seats}
              seatPreview={seatPreview}
            />
          ) : null}

          {step === "params" ? (
            <ParamsPanel draft={draft} patch={patch} />
          ) : null}

          {step === "confirm" ? (
            <ConfirmPanel draft={draft} patch={patch} picked={picked} />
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
