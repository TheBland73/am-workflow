/** 人工门的决策卡片：按门上的 requested_actions 白名单渲染决策动作。 */

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { message } from "antd";
import { api } from "../../api/client";
import type {
  ArtifactRecord, Gate, Node, NodeDetail, RunMetrics, RunReview, Snapshot, StreamEvent,
} from "../../api/types";
import { Btn } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import {
  STATUS_LABEL, absTime, ideaTitle, phaseLabel, relTime, spanText, statusTone, tokens,
} from "../../ui/mac/run-format";
import {
  stageEdges as buildStageEdges,
  stageKeyOf,
  stageNodes as buildStageNodes,
  stageUid,
  type MemberTone,
  type StageCell,
} from "../../ui/mac/graph/stage-view";
import { durationText, plainText } from "./format";
import { Sheet } from "./sheet";

/** 12 个决策动作的中文标签（后端见 engine/gate_actions.py）；未列出的动作原样显示。 */
const ACTION_LABEL: Record<string, string> = {
  approve: "通过",
  edit_and_approve: "编辑后通过",
  reject: "驳回",
  delegate: "交给后台判定",
  waive: "豁免",
  accept_risk: "接受风险",
  request_evidence: "要求补证据",
  retry_node: "重试本节点",
  rewind_checkpoint: "回到检查点",
  escalate: "升级",
  abort: "中止运行",
  noop_ack: "已阅",
};

/** 旧门没有 requested_actions 时的兼容白名单。 */
const DEFAULT_ACTIONS = ["approve", "reject"];

/** 与 backend ActionSpec.requires_target 对齐：这些动作必须带 target_node。 */
const NEEDS_TARGET = new Set(["reject", "rewind_checkpoint"]);


export function GateCard({
  snapshot, gate, heldCount, onDecided,
}: {
  snapshot: Snapshot;
  gate: Gate | null;
  heldCount: number;
  onDecided: () => void;
}) {
  const client = useQueryClient();
  const [messageApi, holder] = message.useMessage();
  const [feedback, setFeedback] = useState("");
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState("");
  const [original, setOriginal] = useState("");

  const node = snapshot.nodes.find((item) => item.id === gate?.node_id);
  const kind = String(gate?.artifact ?? node?.config?.artifact ?? "");
  const escalation = Boolean(node?.config?.escalation);
  const title = plainText(String(gate?.title ?? node?.config?.title ?? node?.name ?? "人工审批"));
  const description = String(gate?.description ?? node?.config?.description ?? "");

  useEffect(() => {
    setFeedback("");
    // 后端在门上回填了建议目标（reject_target）时直接选中，驳回/回检查点无需再手选。
    setTarget(String(gate?.reject_target ?? ""));
    setEditing(false);
    if (!gate || !kind) {
      setBody("");
      setOriginal("");
      return;
    }
    api.getArtifact(snapshot.run.id, kind)
      .then((detail) => {
        setBody(detail.body);
        setOriginal(detail.body);
      })
      .catch(() => {
        setBody("");
        setOriginal("");
      });
  }, [gate?.id, kind, snapshot.run.id]);

  const artifact = snapshot.artifacts.find((item) => item.kind === kind && item.status === "active");
  const waited = gate?.created_at ? durationText(gate.created_at, null) : "—";

  const submit = async (action: "approve" | "reject") => {
    if (!gate) return;
    if (action === "reject" && (!feedback.trim() || !target)) {
      messageApi.warning("驳回需要填写意见并指定重做节点");
      return;
    }
    setBusy(true);
    try {
      await api.decideGate(gate.id, action, {
        feedback: feedback.trim() || undefined,
        target_node: action === "reject" ? target : undefined,
        decided_by: "user",
        artifact_kind: action === "approve" && body !== original && kind ? kind : undefined,
        artifact_body: action === "approve" && body !== original && kind ? body : undefined,
      });
      messageApi.success(action === "approve" ? "已通过" : "已驳回，相关节点将重做");
      onDecided();
      client.invalidateQueries({ queryKey: ["snapshot", snapshot.run.id] });
    } catch (error) {
      messageApi.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  /** 非 approve/reject 的动作统一走 /gates/{id}/decisions。 */
  const submitAction = async (action: string) => {
    if (!gate) return;
    if (NEEDS_TARGET.has(action) && !target) {
      messageApi.warning("该动作需要先指定目标节点");
      return;
    }
    setBusy(true);
    try {
      await api.decideGateAction(gate.id, {
        action,
        feedback: feedback.trim() || undefined,
        target_node: NEEDS_TARGET.has(action) && target ? target : undefined,
        decided_by: "user",
        artifact_kind: action === "edit_and_approve" && body !== original && kind ? kind : undefined,
        artifact_body: action === "edit_and_approve" && body !== original && kind ? body : undefined,
      });
      messageApi.success(`${ACTION_LABEL[action] ?? action}已提交`);
      onDecided();
      client.invalidateQueries({ queryKey: ["snapshot", snapshot.run.id] });
    } catch (error) {
      messageApi.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!gate || !node) {
    const last = snapshot.gates[0];
    return (
      <section className="mc-side-sec">
        {holder}
        <div className="mc-side-title">当前门</div>
        <p className="mc-gate-desc">
          {last ? (
            <>
              最近一次：{last.node_key} ·{" "}
              {last.status === "approved" ? (
                <span className="mc-ok-mark">
                  <Icon name="checkCircle" size={13} />
                  已通过
                </span>
              ) : last.status === "rejected" ? (
                "已驳回"
              ) : (
                last.status
              )}
            </>
          ) : (
            "当前没有待审批的人工门。"
          )}
          <br />
          运行走到人工门时，裁决卡会出现在这里。
        </p>
      </section>
    );
  }

  const gateNo = snapshot.nodes.filter((item) => item.type === "HUMAN_GATE").findIndex((item) => item.id === node.id) + 1;
  const requested = gate.requested_actions?.length ? gate.requested_actions : DEFAULT_ACTIONS;

  return (
    <section className="mc-side-sec">
      {holder}
      <div className="mc-side-title mc-gate-title">
        <span className="mc-gate-name">{title}</span>
        <span className="mc-eyebrow">门禁 {String(gateNo).padStart(2, "0")}</span>
      </div>

      {escalation ? (
        <p className="mc-notice">
          {String(node.config.feedback ?? "该节点自动重试已达上限，已升级为人工决策。")}
        </p>
      ) : null}
      {description ? <p className="mc-gate-desc">{plainText(description)}</p> : null}

      <div className="mc-gate-art">
        <span>{kind ? `${kind}.md` : "无关联工件"}</span>
        <b>{artifact ? `v${artifact.version}` : "—"}</b>
      </div>
      {kind ? (
        <button type="button" className="mc-link" onClick={() => setEditing(true)}>
          {body !== original ? "已改工件 · 继续编辑" : "编辑工件"}
        </button>
      ) : null}

      <div className="mc-gate-form" style={{ marginTop: 10 }}>
        <textarea
          className="mc-field mc-field-area"
          rows={3}
          placeholder="裁决意见：驳回时必须填写"
          value={feedback}
          onChange={(event) => setFeedback(event.target.value)}
        />
        <select
          className="mc-select"
          value={target}
          onChange={(event) => setTarget(event.target.value)}
          aria-label="驳回后重做的节点"
        >
          <option value="">驳回后重做节点（驳回必选）</option>
          {snapshot.nodes
            .filter((item) => item.id !== gate.node_id)
            .map((item) => (
              <option key={item.id} value={item.node_key}>{item.name}（{item.node_key}）</option>
            ))}
        </select>
        <div className="mc-gate-actions">
          {requested.map((action) => {
            if (action === "approve") {
              return (
                <Btn key={action} primary disabled={busy} onClick={() => submit("approve")}>
                  通过
                </Btn>
              );
            }
            if (action === "reject") {
              return (
                <Btn
                  key={action}
                  disabled={busy || !feedback.trim() || !target}
                  onClick={() => submit("reject")}
                >
                  驳回
                </Btn>
              );
            }
            return (
              <Btn
                key={action}
                disabled={busy || (NEEDS_TARGET.has(action) && !target)}
                onClick={() => submitAction(action)}
              >
                {ACTION_LABEL[action] ?? action}
              </Btn>
            );
          })}
        </div>
      </div>

      <p className="mc-gate-desc" style={{ marginTop: 10, marginBottom: 0, fontSize: 11 }}>
        已等待 {waited} · 下游 {heldCount} 个节点暂停
      </p>

      {editing ? (
        <Sheet
          title={`编辑 ${kind}.md`}
          sub="通过时作为新版本写入，并标记 approved"
          onClose={() => setEditing(false)}
          wide
          footer={<Btn primary onClick={() => setEditing(false)}>完成编辑</Btn>}
        >
          <div className="mc-sheet-body">
            <textarea
              className="mc-editor"
              value={body}
              onChange={(event) => setBody(event.target.value)}
            />
          </div>
        </Sheet>
      ) : null}
    </section>
  );
}


