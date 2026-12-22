/**
 * 控制命令形状校验（spec-ui §2.2 / §5）。
 * 只做纯校验与规范化，不做 I/O；由 server/index.ts 的 POST /control 调用。
 */

export function plainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 校验并规范化控制命令；不接受时返回 { code }，接受时返回 { command }。 */
export function validateControl(body) {
  if (!plainObject(body)) return { code: "INVALID_BODY" };
  const type = body.type;
  if (!["pause", "resume", "rerun-ticket", "adjudicate", "evaluation-decision", "resolve-human"].includes(type)) {
    return { code: "INVALID_TYPE" };
  }
  if (type === "pause") {
    const killRunning = body.kill_running === undefined ? false : body.kill_running;
    if (typeof killRunning !== "boolean") return { code: "INVALID_BODY" };
    return { command: { type, kill_running: killRunning } };
  }
  if (type === "resume") return { command: { type } };
  if (type === "resolve-human") {
    if (typeof body.task_id !== "string" || body.task_id.trim() === "") return { code: "INVALID_BODY" };
    if (typeof body.node_id !== "string" || body.node_id.trim() === "") return { code: "INVALID_BODY" };
    if (!["approve", "reject", "supplement"].includes(body.action)) return { code: "INVALID_BODY" };
    if (typeof body.reason !== "string" || body.reason.trim() === "") return { code: "INVALID_BODY" };
    if (typeof body.role !== "string" || body.role.trim() === "") return { code: "INVALID_BODY" };
    const command: Record<string, unknown> = {
      type,
      task_id: body.task_id,
      node_id: body.node_id,
      action: body.action,
      reason: body.reason,
      role: body.role,
    };
    if (body.action === "supplement") {
      if (typeof body.input !== "string" || body.input.trim() === "") return { code: "INVALID_BODY" };
      command.input = body.input;
    } else if (body.input !== undefined && typeof body.input !== "string") {
      return { code: "INVALID_BODY" };
    }
    if (body.actor !== undefined) {
      if (typeof body.actor !== "string" || body.actor.trim() === "") return { code: "INVALID_BODY" };
      command.actor = body.actor;
    }
    return { command };
  }
  if (type === "evaluation-decision") {
    if (typeof body.evaluation_id !== "string" || body.evaluation_id.trim() === "") return { code: "INVALID_BODY" };
    if (!["accept", "request_revision", "terminate", "retry_evaluation"].includes(body.decision)) {
      return { code: "INVALID_BODY" };
    }
    if (typeof body.reason !== "string" || body.reason.trim() === "") return { code: "INVALID_BODY" };
    const required = body.required_changes;
    if (!Array.isArray(required) || required.some((item) => typeof item !== "string" || item.trim() === "")) {
      return { code: "INVALID_BODY" };
    }
    return {
      command: {
        type,
        evaluation_id: body.evaluation_id,
        decision: body.decision,
        reason: body.reason,
        required_changes: required,
      },
    };
  }
  if (typeof body.task_id !== "string" || body.task_id === "") return { code: "INVALID_BODY" };
  if (type === "rerun-ticket") return { command: { type, task_id: body.task_id } };
  if (!["accept", "reject", "retry"].includes(body.decision)) return { code: "INVALID_BODY" };
  if (typeof body.reason !== "string" || body.reason.trim() === "") return { code: "INVALID_BODY" };
  return { command: { type, task_id: body.task_id, decision: body.decision, reason: body.reason } };
}
