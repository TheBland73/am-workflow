# spec · human 模板节点（v2 #146）

> 状态：定稿（2026-12-16）｜依据：D-111 / D-112 / D-113 / D-114；上游 [spec-orchestrator.md](spec-orchestrator.md) §4.1 / §4.2 / §4.7 / §4.9、[spec-ui.md](spec-ui.md) §1 / §3 / §5、[spec-runtime.md](spec-runtime.md) §4.4
> 术语以 [glossary.md](glossary.md) 为准：人工节点 G-102、运行状态（v2）G-103、任务状态（v2）G-104、人工节点请求 G-105、人工决定 G-106。

## 1. Problem Statement

v1 保留了节点类型词表里的 `human`，但默认模板不使用它；v1 的人工介入只有 `needs_human` 失败裁决与控制面的 `pause` / `resume` / `rerun-ticket` / `adjudicate`。流程模板无法声明“在这里必须由人同意、拒绝、补充信息或选择分支后 run 才能继续”，也无法让等待、超时、升级与裁决进入同一套事件、状态与 UI。

`human` 节点需要在不破坏旧 run 模板的前提下启用：让模板可以冻结人工审批语义，让 run 停在明确状态并可以通过控制文件或 UI 继续，同时与现有控制命令共享幂等与拒绝语义。

## 2. Solution

- 模板中的 `human` 节点是一个冻结在 `graph.json.workflow.nodes[]` 的节点，携带封闭 schema：审批类型、展示材料、允许操作、允许角色、超时策略与默认/升级路径。
- 默认关闭（`[human] enabled = false`）；未启用时生成的 workflow 与 v1 逐项一致，旧 run 的 `graph.json` 没有 human 字段时按原语义运行。
- 启用时由 `GraphBuilder` 在受支持的 playbook 位置插入并校验节点：
  - `coding.v1` / `test-code.v1`：插在 review 决策通过之后、merge 之前（`N_dec2` → `N_human_merge` → `N_merge`）；
  - `doc-proposal.v1` / `doc-requirement.v1` / `doc-spec.v1` / `doc-design.v1` / `doc-test.v1` / `task-plan.v1`：插在文档产物校验通过之后、end 之前。
  - 阶段 3.2 评价链的 `doc-goal.v1` 与 `evaluation.v1` 不在 human 模板节点支持列表内；`evaluation` 的人工介入由 `evaluation-decision` 负责。
- 运行时任务停在 `WAITING_HUMAN`；没有其他可派发工作时 run 为 `waiting_human`，独立分支继续运行。人工决定通过新的控制命令 `resolve-human`（approve / reject / supplement）或超时策略触发，结果写入 state 与 events 并驱动流程继续或终止。

## 3. Human 节点 schema

`graph.json.workflow.nodes[]` 中 `type == "human"` 的节点字段固定如下（未知字段启动期拒绝）：

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `id` | string | 是 | 安全路径组件 `[A-Za-z0-9._-]+`，不与已有节点冲突 |
| `type` | string | 是 | 固定 `"human"` |
| `label` | string | 是 | 非空展示名 |
| `approval_type` | string | 是 | 封闭三值 `approval` / `information` / `decision` |
| `materials` | string[] | 是 | 非空；封闭选择器 `diff` / `design_section` / `review` / `artifact:<name>.md`（`<name>` 为单级文件名） |
| `actions` | string[] | 是 | 非空、去重；子集 `approve` / `reject` / `supplement`；`information` 必须含 `supplement`，`approval` / `decision` 必须含 `approve` 或 `reject` |
| `allowed_roles` | string[] | 是 | 非空、去重；允许下达人工决定的角色名 |
| `timeout` | object | 否 | 缺省表示不超时；字段如下 |

`timeout` 字段：

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `seconds` | number | 是 | 正的有限数 |
| `on_timeout` | string | 是 | `default` 或 `escalate` |
| `default_action` | string | 是 | `approve` 或 `reject`；`escalate` 二次超时的收口动作 |
| `escalate_roles` | string[] | 条件 | `on_timeout == "escalate"` 时必填非空；升级时追加到 `allowed_roles`（原角色保留） |

### 3.1 `[human]` 配置与显式节点

`se.toml` 新增 `[human]` 配置节（见 spec-infra §1.3）：

```toml
[human]
enabled = false
playbooks = ["coding.v1", "test-code.v1"]
approval_type = "approval"
materials = ["diff", "design_section", "review"]
actions = ["approve", "reject", "supplement"]
allowed_roles = ["operator"]
timeout_s = 3600.0
on_timeout = "default"
default_action = "reject"
escalate_roles = ["lead"]
```

- `enabled = true` 时为 `playbooks` 中每个 playbook 生成节点：coding/test-code 共享 `N_human_merge`（共享 `N_dec2 → N_merge` 边，配置 `coding.v1` 或 `test-code.v1` 任一即为两个共享 playbook 同时插入同一个 `N_human_merge`），doc playbook 生成 `N_human_<slug>`（如 `doc-design.v1` → `N_human_design`）。
- `GraphBuilder(run_dir, human_nodes=[{"playbook": "...", "node": {...}}])` 支持显式 human 节点定义；不支持的 playbook（如 `discussion.v1`）、重复 playbook 定义或非法 schema 抛 `ValueError`，启动期失败不派任何票。
- 旧 run 模板兼容：默认配置下 `GraphBuilder` 产出的 `workflow.nodes` / `edges` / `playbooks` 与 v1 逐项一致；旧 `graph.json` 不含 human 字段时由同一份编排器按旧语义执行。

## 4. 状态、事件与持久化

### 4.1 状态

- 任务状态（G-104）扩展为 8 值：`TODO / READY / RUNNING / BLOCKED / DONE / FAILED / NEEDS_HUMAN / WAITING_HUMAN`。停在 human 节点的任务为 `WAITING_HUMAN`；其下游按依赖为 `BLOCKED`，独立任务继续运行。
- 运行状态（G-103）扩展为 6 值：`running / paused / waiting_human / needs_human / completed / failed`。优先级与判定：
  - `completed` / `failed` 终态优先；
  - 显式 `pause` 或双 `NEEDS_HUMAN` 的 `paused` 保持；
  - 有可派发工作时保持 `running`（即使另有任务在等待 human）；
  - 无可派发工作且存在 `NEEDS_HUMAN` 时为 `needs_human`；
  - 无可派发工作且至少一个 `WAITING_HUMAN` 时为 `waiting_human`。
- 票状态不扩展（仍 7 值）；human 节点不产生票。
- 尝试结果新增 `FAIL_HUMAN`（人工 reject 或超时默认 reject）；`WAITING_HUMAN` 不算尝试失败、不消耗下一次尝试，恢复后以 `PASS` / `FAIL_HUMAN` 记入 `tasks[].attempts[]`。

### 4.2 `state.json` 的 `human.requests[]`

顶层可选字段 `human` 仅在出现人工请求时写入；旧 run 缺失该字段按无请求处理。`state.human.requests[]` 同时保存 pending 与历史记录（只追加，不改写旧记录）：

```json
{
  "request_id": "T1.1-a1-N_human_merge",
  "task_id": "T1.1",
  "node_id": "N_human_merge",
  "attempt_no": 1,
  "ticket_id": "T1.1-a1-N_code",
  "approval_type": "approval",
  "label": "Human approval",
  "materials": [{"type": "diff", "ref": "diff", "content": "..."}],
  "actions": ["approve", "reject", "supplement"],
  "allowed_roles": ["operator"],
  "timeout": {"seconds": 3600, "on_timeout": "default", "default_action": "reject", "escalate_roles": ["lead"]},
  "status": "waiting",
  "requested_at": "2026-12-16T00:00:00Z",
  "deadline_at": "2026-12-16T01:00:00Z",
  "escalations": 0
}
```

- `status`：`waiting`（等待）→ `escalated`（升级后等待）或 `approved` / `rejected` / `supplemented`（人工决定）/ 超时默认收口后为对应决定状态。
- 决定后记录 `action`、`role`、`reason`、`decided_at`、`via`（`human` / `timeout`），可选 `actor`、`input`；超时收口记 `via="timeout"`、`role="timeout"`、`timed_out=true`。
- payload 中的展示材料 `content` 为冻结时快照；决定后保留历史供审计。

### 4.3 事件

| 事件 | 触发时机 | 字段（除共同信封） |
|---|---|---|
| `human_node_waiting` | 任务到达 human 节点并进入等待 | `request_id`、`task_id`、`node_id`、`attempt`、`ticket`、`approval_type`、`label`、`actions[]`、`allowed_roles[]`、`deadline_at?`、`materials[{type,ref}]` |
| `human_node_resolved` | 人工作出决定或超时默认动作收口 | `request_id`、`task_id`、`node_id`、`attempt`、`ticket`、`action`（approve/reject/supplement）、`role`、`reason`、`via`、可选 `actor`、`input`、`timed_out` |
| `human_node_timeout` | 到期触发默认动作或升级 | `request_id`、`task_id`、`node_id`、`attempt`、`ticket`、`action`（default/escalate）、`default_action?`、`seconds`、`escalations`、可选 `allowed_roles[]`、`deadline_at?` |

- 通知渠道不绑定具体服务：`human_node_waiting` / `human_node_timeout` 即服务无关的通知契约，UI 与外部订阅方只消费事件与 state。
- 事件只追加到 `events.jsonl`；状态只读 `state.json`（spec-ui §4）。

## 5. 人工决定控制命令 `resolve-human`

```json
{
  "type": "resolve-human",
  "task_id": "T1.1",
  "node_id": "N_human_merge",
  "action": "approve",
  "reason": "reviewed diff",
  "role": "operator",
  "actor": "alice",
  "input": "action=supplement 时必填"
}
```

| 字段 | 必填 | 校验 |
|---|---|---|
| `type` | 是 | 固定 `resolve-human` |
| `task_id` | 是 | 非空字符串（任务项 ID，非票 ID） |
| `node_id` | 是 | 非空字符串（`graph.json` human 节点 ID） |
| `action` | 是 | 封闭三值 `approve` / `reject` / `supplement` |
| `reason` | 是 | 非空字符串 |
| `role` | 是 | 非空字符串；必须在请求的 `allowed_roles` 内 |
| `input` | 条件 | `action=supplement` 时必填非空字符串；其他 action 若给出须为字符串 |
| `actor` | 否 | 非空字符串，仅作审计标签 |

- 语义拒绝码（沿用 `control/rejected/` + `<uuid>.reason.json`，被拒不占幂等键）：`INVALID_COMMAND`（解析失败、未知 task_id）、`TASK_RUNNING`（存在 RUNNING 票）、`NOT_WAITING_HUMAN`（无匹配 pending 请求或任务不是 `WAITING_HUMAN`）、`ACTION_NOT_ALLOWED`（action 不在节点 `actions`）、`ROLE_NOT_ALLOWED`（role 不在 `allowed_roles`）。
- 决定语义：
  - `approve`：继续流程（coding/test-code 完成 `--no-ff` merge、changelog 与下游解锁；doc 任务置 DONE 并解锁规划下游），记 `outcome_derived.outcome=PASS`；
  - `supplement`：记录 `input`（state 请求、事件、attempt 记录）并继续流程，效果同 approve 路径；
  - `reject`：丢弃 worktree/隔离现场，任务 `FAILED`、下游 `BLOCKED`、run `failed` 封存、`run_failed.phase = human_reject`，不产生 merge/changelog；规划阶段文档尚未 `approved` 时保持 `draft`，不产生冻结事件（D-061）。
- 边界：`pause` / `resume` 管调度开关，`rerun-ticket` 重跑任务尝试，`adjudicate` 只处理失败耗尽的 `NEEDS_HUMAN`；`resolve-human` 只处理模板 human 节点的 `WAITING_HUMAN`。停在 `WAITING_HUMAN` 的任务项不允许 `rerun-ticket`，按既有 `TASK_RUNNING` 拒绝，须先 `resolve-human`。四类旧命令的解析、幂等与拒绝码不变。
- 幂等/并发：沿用 `control/` 文件通道规则（`done/` 同名文件唯一幂等键、按文件名升序消费、重复待处理文件移除、`rejected/` 不占键）；并发多个 human 请求按 `(task_id, node_id)` 独立裁决；同一请求首个合法命令生效，后续进入 `rejected/` 并返回 `NOT_WAITING_HUMAN`。
- 权限沿用 D-084：控制面仅 loopback/同机信任，`role`/`actor` 为声明式校验与审计记录，不新增登录鉴权。

## 6. 超时策略、默认与升级路径

- 请求创建时计算并持久化 `deadline_at = requested_at + timeout.seconds`；不早于 deadline 触发。超时在常驻等待与调度 tick 中检查（`wait_for_control=True` 的等待循环、暂停等待与规划/编码调度循环），依赖 state 持久化时间而非进程内存。
- `on_timeout = "default"`：到期直接执行 `default_action`（`approve` 或 `reject`），发出 `human_node_timeout(action="default")`，随后以 `role="timeout"`、`via="timeout"` 发出 `human_node_resolved`；state 请求进入对应决定状态并保留 `timed_out=true`。
- `on_timeout = "escalate"`：首次到期发出 `human_node_timeout(action="escalate")`，将 `escalate_roles` 追加进 `allowed_roles`（原角色保留）、`escalations += 1`、请求状态 `escalated`、重置下一轮 `deadline_at`，任务保持 `WAITING_HUMAN`；升级角色可批准，非允许角色仍 `ROLE_NOT_ALLOWED`。
- 升级窗口再次到期（`escalations >= 1`）按 `default_action` 收口（`human_node_timeout(action="default")` + `human_node_resolved`）。
- `timeout` 缺省（显式 `human_nodes` 可省略）时 `deadline_at` 为 null，不产生超时事件。
- `reject` 超时收口立即封存 run（无需等待控制文件移动）；`approve` 收口按正常恢复路径更新 run 状态。

## 7. UI 与页面服务

- 页面服务 `POST /control` 接受并校验 `resolve-human`（spec-ui §5.2）：形状非法返回 `400 INVALID_BODY` 不落文件；幂等与封存门沿用现有规则（spec-ui §5.3 / G-69）。
- 前端轮询 `/data/state.json`、`/data/events.jsonl`、`/data/control/rejected/`：
  - 顶部显示 run 状态，`waiting_human` 明确显示“waiting for human”与 pending 数量；
  - 展示 pending human 请求的 `label` / `approval_type` / `attempt` / `deadline_at` / 超时策略与升级次数、`materials`（折叠展示 `content`）、允许操作；
  - 提供角色选择（来自 `allowed_roles`）、`actor`、`reason`、`input` 表单与 `approve` / `reject` / `supplement` 操作按钮，提交生成 UUIDv4 `Idempotency-Key` 写 `/control`，显示请求错误与 `control/rejected/` 的语义拒绝原因；
  - 展示已决定请求（action/role/reason/input/via）与 `human_node_waiting` / `human_node_resolved` / `human_node_timeout` 事件时间线（approve、reject、supplement、timeout、escalate 均可观察）。
- UI 仍不读 `state.json` 以外的状态源、不重算状态、不做 RPC；页面服务只做形状校验不做语义判断（D-074 / D-114）。

## 8. Testing Decisions

- 真实模板场景示例位于 [`examples/human-approval/`](../examples/human-approval/README.md)：`[human]` 合并前审批、同意/拒绝/补充信息 control 命令、超时升级与 UI 操作说明。
- 公开入口离线端到端验收：`tools/verify/ticket_146a.py`（schema/配置/图冻结/旧模板兼容/启动失败）、`ticket_146b.py`（coding 合并前等待、approve/reject/supplement、并发、角色、拒绝/幂等）、`ticket_146c.py`（规划文档挂点）、`ticket_146d.py`（超时默认/升级/二次收口）、`ticket_146e.py`（页面服务与 UI）、`ticket_146f.py`（文档/示例/集成）。
- 单元测试位于 `tests/unit/test_human_node.py`，只 import 包根公开 API，覆盖 schema 校验、配置/图冻结、等待/决定/超时与幂等语义。
- 不触发真实模型或真实 harness；超时用短 `timeout_s` + `tick_interval_ms` 复现，不依赖长等待。

## 9. Out of Scope

- 可视化流程编辑或在线修改 human 节点（#147）；
- 精确重跑某轮/某节点（#145）；
- 认证、RBAC 服务端权限体系、外部通知渠道绑定（只提供事件契约与声明式角色校验）；
- `discussion.v1` 的 human 节点挂点、非受支持 doc playbook 的位置（含 `doc-goal.v1`、`evaluation.v1`）；
- 对已封存 run 追加人工决定（封存后只读，G-35 / G-69）。

## 10. Decision Index

| 编号 | 决策 |
|---|---|
| D-111 | 启用 human 模板节点：opt-in `[human]` 配置与冻结 schema |
| D-112 | human 节点运行时状态、事件与持久化 |
| D-113 | 人工节点控制命令边界：新增 `resolve-human`，不扩展 `adjudicate` |
| D-114 | 页面服务接受 `resolve-human` 并展示等待人工态 |
