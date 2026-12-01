/** 人工门的决策卡片：通过 / 打回 / 重做一次。 */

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
    setTarget("");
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
          <Btn primary disabled={busy} onClick={() => submit("approve")}>通过</Btn>
          <Btn
            type="button"
            disabled={busy || !feedback.trim() || !target}
            onClick={() => submit("reject")}
          >
            驳回
          </Btn>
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


