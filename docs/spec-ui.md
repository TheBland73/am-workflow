# spec · UI（F 域）

> 状态：定稿（2026-12-12）；阶段 3.2 评价数据展示契约扩展（2026-12-19，D-105 ~ D-109；该阶段未改 UI，阶段 4 才接评价页面/表单）；2026-12-30 集成 #157 用量模块（D-127 ~ D-132，现行 UI 为 run 工作台模块）｜ 依据：D-001 / D-003 / D-013 / D-015 / D-019 / D-022 / D-043 / D-046 / D-057 / D-061 / D-064 / D-070 / D-072 / D-073 / D-074 / D-075 / D-105 ~ D-109 / D-127 ~ D-132
> 上游：[spec-orchestrator.md](spec-orchestrator.md) §4.1 §4.2 §4.7 §4.9、[spec-runtime.md](spec-runtime.md) §4.2 §4.4 §4.7、[spec-doc-contracts.md](spec-doc-contracts.md)、[spec-evaluation.md](spec-evaluation.md)、[glossary.md](glossary.md) G-56 ~ G-127
> 硬边界：界面不写 `state.json`、不改 `graph.json`、不改流程、不在前端重算任何状态、不做可视化编程。阶段 3.2 只规定评价记录与事件的只读数据契约，当时未改 UI；评价页面展示、决策包表单与 `POST /control` 的 `evaluation-decision` 形状校验仍不由本规格提前实现。现行工作台已有独立 run 模块（含 #157 只读 usage 面板，§8 / D-132），但不改变评价人工决定的文件通道与只读边界。

## 1. 事件表

### 1.1 共同信封

`events.jsonl` 一行一个 JSON；每条事件至少含：

```json
{"seq": 42, "ts": "2026-12-12T10:00:00Z", "run_id": "<run-id>", "event": "<event-name>"}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `seq` | integer ≥ 1 | 是 | 与 `state.json.seq` 同源；每次原子写 state 递增一次（D-070） |
| `ts` | ISO-8601 | 是 | 事件追加时间；只用于时间线排序与展示，不参与判定 |
| `run_id` | string | 是 | 必须与当前 run 目录一致；不一致的事件丢弃并计数 |
| `event` | string | 是 | 取值见 §1.2；未知事件名丢弃并计数 |
| `task_id` | string | 否 | 任务项 ID（`T2.1` 形态） |
| `ticket` | string | 否 | 票 ID（`<task-id>-a<attempt>-<node-id>` 形态）；只作为展示与日志定位 |
| `attempt` | integer ≥ 1 | 否 | 尝试号 |
| `node` | string | 否 | `graph.json` 节点 ID |

- 事件专属字段见 §1.2；未列字段一律忽略，不报错。
- `changelog_seq` 是 changelog 行号，不是事件 `seq`；两者不得混用。
- 缺 `seq`、缺 `event`、JSON 解析失败的行：跳过并计入“事件解析失败”计数，不进入时间线。
- 事件只驱动时间线、日志与高亮；**不得用事件改写任何状态**。状态只读 `state.json`。

### 1.2 28 个事件

| # | 事件 | 触发时机 | 字段（除共同信封） | 界面拿它做什么 |
|---:|---|---|---|---|
| 1 | `run_started` | 编排器通过启动校验，run 开始调度前 | `project_path`、`max_concurrency`、`template_frozen_at?`、`evaluation?` | 顶部进入 `running`；初始化时间线；触发首次读取 `graph.json` / `state.json` |
| 2 | `template_frozen` | 流程模板与规划任务项冻结后 | `template_frozen_at`、`node_count`、`edge_count`、`planning_task_ids[]` | 右图首次可画；左树建立规划阶段分组；标记“模板已冻结” |
| 3 | `task_created` | 任务项被创建（规划期或 `task.md` 校验后追加） | `task_id`、`phase`、`kind`、`deps[]`、`playbook` | 左树插入任务项；更新 phase 进度分母；追加时间线 |
| 4 | `ticket_selected` | 调度器从 ready 集选出下一张票 | `task_id`、`ticket`、`node`、`kind`、`role`、`executor`、`reason` | 高亮“已选待派发”；展示确定性选票理由 |
| 5 | `ticket_dispatched` | 子进程启动（`direct` 票 pid 为 null，D-092） | `task_id`、`ticket`、`node`、`kind`、`role`、`executor`、`attempt`、`pid`、`input_hash`、`worktree?` | 票进入 `RUNNING`；任务进入 `RUNNING`；日志面板绑定 `logs/<ticket>/` |
| 6 | `ticket_finished` | 子进程结束、结果回收完成 | `task_id`、`ticket`、`node`、`status`（7 值）、`attempt`、`exit_code?`、`duration_ms?`、`error?`、`provider_error?` | 票状态落定；日志面板显示退出码 / 耗时；失败时展开错误（provider_error 保留 kind/status_code/message/attempts/finish_reason） |
| 7 | `outcome_derived` | 本次尝试的 `outcome` 算出后 | `task_id`、`attempt`、`outcome`（9 值，含阶段 3.2 新增的 `NEEDS_HUMAN`）、`ticket?`、`reason?` | 任务状态刷新；尝试历史写入一条；显示门 / 审查 / 契约结论 |
| 8 | `retry_scheduled` | 还有预算、安排下一次尝试 | `task_id`、`attempt`（下一次）、`reason`、`retry_limit` | 左树显示 attempt `n/N`；时间线标记“将重试” |
| 9 | `quarantine_created` | 尝试耗尽，最后一次失败 worktree 转入隔离区 | `task_id`、`attempt`、`quarantine_path`、`outcome` | 任务进入 `NEEDS_HUMAN`；隔离区面板出现条目 |
| 10 | `adjudication_received` | 编排器消费到 `adjudicate` 命令 | `task_id`、`decision`（accept/reject/retry）、`reason`、`command_file` | 裁决面板显示“已收到”；时间线记录人工动作 |
| 11 | `human_accept` | `accept` 实际生效并合并 / 接受 | `task_id`、`attempt`、`ticket?`、`commit?`、`merged`、`reason` | 任务 `DONE`；显示 `human_accept` 标记；编码票 changelog 高亮（文档票 `merged=false`、无 `commit`、不写 changelog） |
| 12 | `merge_completed` | rebase / merge 完成 | `task_id`、`ticket`、`attempt`、`commit`、`files_modified[]`、`human_accept` | 右图对应任务完成；changelog 追加；显示合并提交 |
| 13 | `changelog_appended` | 一条 changelog 写入 `changelog.ndjson` | `task_id`、`ticket`、`attempt`、`changelog_seq`、`commit`、`status`（SUCCESS/FAILED/FIXED/ROLLBACK/HUMAN_ACCEPT）、`files_modified[]` | 底部 changelog 面板追加一行；任务详情可跳转 |
| 14 | `task_graph_sealed` | `task.md` 校验通过、coding / test-code 任务项追加后 | `task_graph_sealed_at`、`task_count`、`coding_task_count`、`test_code_task_count` | 左树停止新增任务；显示“任务区已封存”；右图标记冻结 |
| 15 | `run_status_changed` | run 状态变化 | `from`、`to`（5 值）、`reason`、`needs_human_count` | 顶部状态横幅切换；暂停 / 恢复按钮可用性切换 |
| 16 | `config_error` | 启动校验或派发时输入拼装失败 | `phase`（`startup` / `dispatch`）、`code`、`message`、`task_id?`、`ticket?`、`path?` | 启动期：顶部 `failed` + 错误面板；派发期：任务 `NEEDS_HUMAN` + 错误卡片（含 `ACCEPTANCE_INVALID`） |
| 17 | `startup_reconciled` | 启动对账完成 | `interrupted_tickets[]`、`cleaned_worktrees[]`、`orphan_pids[]`、`quarantines[]`、`attempt_not_reset` | 顶部显示“已恢复”横幅；时间线列出中断票；隔离区刷新 |
| 18 | `run_completed` | 全部任务 `DONE` + changelog 生成 + 封存完成 | `completed_at`、`task_count`、`changelog_path`、`sealed` | 顶部 `completed`；禁用干预；显示封存标记 |
| 19 | `run_failed` | 人工 reject / 人工 terminate / 不可恢复错误 | `failed_at`、`reason`、`phase`（startup/config/validation/internal/human_reject/human_terminate）、`task_id?`、`ticket?` | 顶部 `failed`；错误面板；禁用干预（除查看） |
| 20 | `doc_status_changed` | 编排器按 D-061 推进文档 `doc_status` | `artifact`（`artifacts/` 相对路径）、`doc_id`、`from`、`to`（`draft` / `approved` / `frozen`） | 更新文档徽章（`doc:approved` / `doc:frozen`）；时间线追加一条状态推进记录；不改变票 / 任务 / run 状态 |
| 21 | `goal_snapshot_frozen` | `P-GOAL` 成功冻结 `targets/goal.json` | `goal_id`、`version`、`content_hash`、`path` | 时间线标记目标已冻结；评价面板显示目标版本 |
| 22 | `evaluation_round_started` | 评价轮次写入 `request.json` / `input-snapshot.json` | `evaluation_id`、`cycle_id`、`round_no`、`proposal_revision_id`、`proposal_hash` | 评价面板/时间线新增一轮；显示评审方案修订 |
| 23 | `evaluation_review_completed` | 某席位有效评审保存为 `reviews/<seat>.json` | `evaluation_id`、`round_no`、`seat`、`review_id`、`review_hash` | 三席评审卡逐张标记完成；显示意见数 |
| 24 | `evaluation_decision_recorded` | 本轮 `decision.json` 写入 | `evaluation_id`、`round_no`、`decision_id`、`outcome`（pass/revise/needs_human）、`rule_id`、`reason_codes[]` | 显示规则决定卡、触发原因与下一步；刷新 `state.evaluation` |
| 25 | `evaluation_author_revised` | 作者产出新修订快照 `targets/proposal-0001-rN.md` | `evaluation_id`、`round_no`、`proposal_revision_id`、`proposal_hash`、`parent_revision_id` | 时间线追加新修订；刷新当前方案版本 |
| 26 | `evaluation_acceptance_recorded` | `acceptances/acceptance-NNNN.json` 写入 | `acceptance_id`、`evaluation_id`、`decision_id`、`human_decision_id`、`proposal_revision_id`、`proposal_hash`、`acceptance_kind` | 显示接受记录/条件/豁免；标出下游允许使用的版本 |
| 27 | `evaluation_human_decision_recorded` | 消费到有效 `evaluation-decision` 并写 `HumanDecision` | `human_decision_id`、`evaluation_id`、`decision`（accept/request_revision/terminate/retry_evaluation）、`reason`、`command_file` | 决策包显示人工决定；时间线记录人工动作；不覆盖自动决定 |
| 28 | `evaluation_terminated` | 人决定 `terminate` 生效 | `evaluation_id`、`human_decision_id`、`reason` | 评价时间线标记终止；保留下游阻塞与全部历史 |

- 阶段 3.2 只新增事件行与字段，v1 不改 UI；阶段 4 页面才渲染上述评价事件与评价面板。

> **usage 观测不新增事件（#157 / D-127）**：tool / token / 成本 / 延迟记在旁路账本 `runs/<run-id>/usage.jsonl` 与 `usage.json`（`usage-record/1` / `usage-summary/1`），**不进 `events.jsonl`、`state.json` 或 `manifest.json`**，既有事件表（main 现 28 条）不变。UI 用量与成本面板只读 `usage.json`（见 §8）；契约全文见 [usage-observability.md](usage-observability.md)。

## 2. 读取契约

### 2.1 允许读取的路径

只允许读取：

```text
runs/<run-id>/state.json
runs/<run-id>/graph.json
runs/<run-id>/events.jsonl
runs/<run-id>/layout.json
runs/<run-id>/manifest.json
runs/<run-id>/usage.json
runs/<run-id>/usage.jsonl
runs/<run-id>/artifacts/
runs/<run-id>/logs/
runs/<run-id>/quarantine/
runs/<run-id>/control/rejected/
runs/<run-id>/targets/          # 阶段 3.2 起：只读评价冻结快照（goal.json / proposal-0001-rN.md）
runs/<run-id>/evaluations/      # 阶段 3.2 起：只读评价记录（plan/request/input-snapshot/reviews/decision/evaluation.md/...）
runs/<run-id>/acceptances/      # 阶段 3.2 起：只读接受记录（acceptance-NNNN.json）
```

- `targets/`、`evaluations/`、`acceptances/` 是**只读展示来源**（允许读取/展示）；v1 不改 UI/页面，阶段 4 才实现评价面板与决策包表单；页面不得写入这些目录，也不得从事件重放猜正式决定。
- **读清单之外的路径一律不碰**：`project/`、`.se/`、`control/done/`、`control/` 根下的待处理命令、`artifacts/` 之外未列出的目录、评价目录中未列出的文件等，均不得请求、列举或推断。`artifacts/proposal.md` 只作为当前可读副本展示，不当作冻结方案真源。

### 2.2 逐文件降级规则

| 文件 | 读什么 | 文件缺失 | 字段缺失 / 非法 |
|---|---|---|---|
| `state.json` | `run_id`、`seq`、`status`、`tasks[]`、`tickets[]`、`running`、`queue`、`quarantine`、`evaluation`（评价进度/指针/预算，见 `spec-orchestrator.md` §4.1） | 顶部显示 `state unavailable`；右图 / 左树可画结构，但所有状态显示 `—`；时间线禁用；不推导 | 缺 `seq` → 时间线禁用；缺 `tasks[]` / `tickets[]` → 对应栏为空；缺 `evaluation` → 评价面板显示 unavailable，其他栏照常；评价状态/值不在封闭集合 → 显示 `—`，不映射到近似值 |
| `graph.json` | `workflow.nodes[]`（`id` / `type` / `label` / `role?` / `ticket_kind?`）、`workflow.edges[]`（`from` / `to` / `condition?`）、`workflow.playbooks`、`tasks[]`（`id` / `phase` / `kind` / `deps` / `allowed_files` / `anchors`）、`template_frozen_at`、`task_graph_sealed_at` | 右图显示 `graph unavailable`；左树退化为 `state.tasks[]` 平铺，phase 显示 `—` | 缺 `label` → 用 `type` 或 `id`；缺 `role` → 不显示角色徽章；未知 `type` → 灰色 `unknown`，不改数据；缺 `edges` → 只画节点 |
| `events.jsonl` | 每行 JSON；按 §1 解析 | 时间线显示 `no events`；不影响状态 | 行解析失败 / 缺 `seq` / 缺 `event` / `run_id` 不匹配 → 跳过并计数；缺 `ts` → 时间显示 `—` |
| `layout.json` | `viewport`、`nodes`（节点 ID → `{x, y}`） | 全部节点自动布局；不自动写盘，直到用户拖动 / 缩放 | 缺 `viewport` → 默认 fit view；缺某节点坐标 → 该节点自动布局；坐标非数字 / JSON 非法 → 该文件视为缺失并提示；未知节点 ID 忽略渲染 |
| `manifest.json` | `roles[]` 每项 `role`、`model`、`executor`；`versions.*`；`evaluation`（策略/模板/检查表版本与 `max_revisions`，阶段 3.2） | 角色 / 版本面板显示 `manifest unavailable`；不影响图与状态 | 缺 `roles` → 角色表空；缺 `model` / `executor` → `—`；未知 `role` 代码 → 跳过该行；`versions` 缺失 → 版本表空；`evaluation` 缺失 → 评价面板版本信息显示 `—`（不回读 `se.toml`）。字段名固定，见 §2.3 |
| `usage.json` | `usage-summary/1`：`totals`、`by_executor`、`by_ticket`、`degraded`、`retention`（D-129） | 用量面板显示「无 usage 记录」（旧 run / `usage.enabled=false` / 尚未执行）；不影响 run 状态展示 | JSON 非法 / envelope 形状错误 / 字段缺失 → 仅用量面板降级并可重试，其余视图照常；`cost.usd=null` 显示「未上报」、`cost_complete=false` 显示「不完整」 |
| `usage.jsonl` | `usage-record/1` 逐行（只读导出 / 查询；usage run 模块不直接读取或自行聚合） | 不影响 usage 面板；面板仍只读 `usage.json` | 坏行由后端 `load_usage` 跳过；不经前端重算合计（合计只取 `usage.json`） |
| `artifacts/` | 九类产物 + `review/<task-id>.md`；frontmatter 的 `doc_status` / `version` / `type` / `doc_id` / `created_at` / `depends_on`。`proposal.md` 仅当前可读副本 | 对应产物显示 `not produced`；不创建占位文件 | 缺 `doc_status` → `—`；`doc_status` 不在 `draft/approved/frozen` → `—` + 警告，**不发明第四态**；未知文件 / 未知子目录不读取；不得把 `proposal.md` 当冻结方案真源 |
| `targets/` | `goal.json`（`GoalSnapshot`）；`proposal-<id>-r<N>.md` 冻结快照及其哈希 | 对应目标/方案显示 `not produced`；不创建占位文件 | 缺文件 → `—`；JSON/哈希非法 → 显示 `unreadable`，不推测内容；未知文件不读取；只读 |
| `evaluations/` | `evaluations/<eval-id>/` 下 `plan.json`、`request.json`、`input-snapshot.json`、`reviews/<seat>.json`、`decision.json`、`evaluation.md`、`revision-request.json`、`author-response.json`、`human-decisions/hd-NNNN.json|md` | 评价节点显示 `not evaluated`；不创建占位文件 | 缺某文件 → 对应卡片显示 `—`，不补造结论；`decision.json` 缺失不解释为通过；未知文件 / 未知子目录（含临时 `author-draft.json`）不读取；报告模板版本不符 → 显示错误提示，不改写报告 |
| `acceptances/` | `acceptance-NNNN.json`（`AcceptanceRecord`：`acceptance_kind`、`proposal_revision_id`、`proposal_hash`、`waived_blocking_findings`、`conditions`、`advisory_findings`） | 显示“尚无接受记录”；不创建占位文件 | 缺字段 / JSON 非法 → 显示 `unreadable`；哈希与 `targets/` 快照不一致 → 标记失效/不可消费，不展示为已接受；未知文件不读取 |
| `logs/` | `logs/<ticket>/result.json`；同目录下的 `*.log` / `*.txt` | 选中票无日志 → 隐藏日志标签页 | `result.json` 缺失 → 显示原始日志；解析失败 → 原样展示并标 `unparsed`；不假设其他固定文件名 |
| `quarantine/` | `quarantine/<task-id>/` 目录存在性；文件列表 | 隐藏隔离区面板 | 目录不可读 → 显示 `quarantine unavailable`；文件内容不解析，只列文件名 |
| `control/rejected/` | `<uuid>.json`、`<uuid>.reason.json`（若存在） | 隐藏“被拒”面板 | 缺 reason → 显示 `rejected (no reason)`；reason 解析失败 → 原样展示 |

### 2.3 manifest 字段冻结

界面只读以下字段，字段名写死：

```json
{
  "roles": [
    {"role": "pm", "model": "claude-sonnet-5-5", "executor": "direct"},
    {"role": "evaluator", "model": "claude-opus-5-5", "executor": "direct"},
    {"role": "coder", "model": "claude-opus-5-5", "executor": "cli"}
  ],
  "versions": {
    "harness": "claude 2.1.341",
    "git": "2.52.0"
  },
  "evaluation": {
    "cycle_id": "ecycle-0001",
    "policy_version": "se-evaluation-policy-v1",
    "template_version": "se.evaluation.report.v1",
    "checklist_version": "se-evaluation-checks-v1",
    "max_revisions": 2
  }
}
```

- 展示值只读 `model` 与 `executor`；`role` 仅作行键与八角色校验，不作为展示内容。
- `roles[]`：`role` 必须是八个角色代码之一（`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`）；`model` 为展示字符串；`executor` ∈ `cli` / `direct`。
- `versions`：对象；界面逐项显示键与值，不解释语义。
- `evaluation`（阶段 3.2）：对象；只读展示 `cycle_id` / `policy_version` / `template_version` / `checklist_version` / `max_revisions`；字段缺失显示 `—`，不推断。
- 字段名 `roles` / `role` / `model` / `executor` / `versions` / `evaluation` 冻结；G 域以后只许加字段，不许改名（D-075）。
- 缺字段一律显示 `—`，不推断、不回读 `roles/` 目录、不读 `role.yaml`。

## 3. 视图结构

### 3.1 总体布局

```text
┌─────────────────────────────────────────────────────────────┐
│ 顶部：run 状态（G-57） + run_id + 封存 / 恢复 / 错误横幅      │
├───────────────┬─────────────────────────────────────────────┤
│ 左树           │ 右图：graph.json workflow，只读              │
│ phase → 任务   │ 节点类型上色；任务状态徽章；点击高亮          │
│   → 票         │                                             │
├───────────────┴─────────────────────────────────────────────┤
│ 底部：events.jsonl 时间线 + 选中票日志 + changelog            │
├─────────────────────────────────────────────────────────────┤
│ 隔离区与裁决面板（NEEDS_HUMAN / quarantine）                  │
│ 产物面板（artifacts/ + doc: 三态）                            │
│ 被拒命令面板（control/rejected/）                             │
└─────────────────────────────────────────────────────────────┘
```

- **左树**：`phase → 任务项 → 票` 三级。phase 来自 `graph.tasks[].phase`；任务状态来自 `state.tasks[].status`；票状态来自 `state.tickets[].status`。任务项展开后显示最新一次尝试的票链，历史尝试可展开但默认折叠。
- **右图**：只读渲染 `graph.json.workflow`；节点 `label` 原样显示（可以是 `JQA Audit` / `Evaluation` 这类岗位 / 动作文案），**不显示 agent 个体名**。`role` 只能是八个角色代码之一（`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`），只用于校验与徽章；`type: evaluation` 节点按 `spec-orchestrator.md` §4.2 渲染，工具节点不填 `role`，不得把 `JQA Audit` 写进 `role`。图上只叠加任务状态徽章，票状态不画在图上。不提供节点 / 边编辑、不提供节点拖入图、不重排节点顺序。
- **底部日志**：`events.jsonl` 时间线（按 `seq` 排序，只显示已确认事件）+ 当前选中票的 `logs/<ticket>/`。支持按 offset 往回翻看，不做状态重演。
- **隔离区与裁决面板**：只读展示 `quarantine/<task-id>/` 与 `NEEDS_HUMAN` 任务；提供 `adjudicate` 的 `accept` / `reject` / `retry` 表单，提交走 §5。
- **产物面板**：只读展示 `artifacts/` 九类与 `review/<task-id>.md`；文档状态显示为 `doc:` 三态。
- **被拒命令面板**：只读展示 `control/rejected/` 与原因。
- **不做可视化编程**：不提供流程编辑、节点 / 边编辑、状态手工修改、prompt 修改、手动勾选、强制 merge。

### 3.2 状态分栏（封闭集合，不得混用）

| 状态 | 显示栏位 | 字段映射 | 封闭枚举 | 不得混用 |
|---|---|---|---|---|
| run 状态 | 顶部横幅 | `state.status` | `running` / `paused` / `needs_human` / `completed` / `failed`（5） | 不用于任务 / 票 / 文档 / 评价徽章 |
| 任务状态 | 左树任务行；右图节点徽章（同字段只读镜像） | `state.tasks[].status` | `TODO` / `READY` / `RUNNING` / `BLOCKED` / `DONE` / `FAILED` / `NEEDS_HUMAN`（7） | 不用于票详情、不用于文档 / 评价 |
| 票状态 | 任务详情 / 底部日志 | `state.tickets[].status` | `QUEUED` / `RUNNING` / `DONE` / `FAILED` / `FAILED_DRIFT` / `INTERRUPTED` / `NEEDS_HUMAN`（7） | 不用于左树任务行、不用于顶部 / 评价 |
| 文档状态 | 产物面板 | `artifacts/**.md` frontmatter `doc_status`，显示时加 `doc:` 前缀 | `doc:draft` / `doc:approved` / `doc:frozen`（3） | 不参与 run / 任务 / 票 / 评价判定 |
| 评价状态（阶段 3.2，只读；阶段 4 展示） | 评价面板（未来） | `state.evaluation.status` | `pending` / `running` / `waiting_human` / `accepted` / `terminated` / `execution_failed`（6） | 不替代 run / 任务 / 票 / 文档状态 |
| 评价决定结果（阶段 3.2，只读；阶段 4 展示） | 规则决定卡（未来） | `evaluations/<eval-id>/decision.json` 的 `outcome` | `pass` / `revise` / `needs_human`（3；显示为“通过”/“退回修改”/“等待人工决定”） | 不当作 run / 任务状态；不被人工决定覆盖 |
| 人工决定类型（阶段 3.2，只读；阶段 4 展示） | 决策包 / 时间线（未来） | `human-decisions/hd-NNNN.json` 的 `decision` | `accept` / `request_revision` / `terminate` / `retry_evaluation`（4） | 不替代自动决定或 `adjudicate` 枚举 |

- 未知值一律显示 `—`，并附“未知状态值”警告；不得映射到近似值，不得创造第五种 / 第七种状态。
- phase 进度条只是展示聚合：`DONE 任务数 / 任务总数`；不是状态，不写盘、不回写。
- 评价相关命名空间独立于既有 run / 任务 / 票 / 文档状态，不得混用；阶段 3.2 只锁定枚举与只读来源，v1 不改 UI/页面。

### 3.3 评价展示数据要求（阶段 4 实现，v1 不改 UI）

阶段 4 页面必须仅凭 `state.json.evaluation`、评价事件与只读 `targets/` / `evaluations/` / `acceptances/` 回答以下问题，不能靠翻原始长日志或重新问模型：

1. **运行总览评价节点**：当前方案修订、评价轮次、进度与结果；结果旁给一句原因（如“有 1 条必须修改问题”“需要你决定采用哪种范围”“评审执行失败，方案尚未被评价”）；建议与警告分开，不显示评分或红色质量百分比。
2. **一次评价详情**：
   - 顶部事实：原始目标版本（`GoalSnapshot` 版本与哈希）、方案版本与哈希、评价计划/规则/检查表/模板版本、第几轮、剩余修改次数；
   - 三张评审卡：分别对应 `requirement` / `feasibility` / `delivery`（固定顺序，不按返回时间重排）；读 `reviews/<seat>.json`，展示运行状态与意见数，可展开阻断项/建议项（`Finding` 的 `severity`/`kind`/`category`/`target`/`claim`/`evidence`/`rationale`/`missing_material`/`required_change`/`affected_goal_or_rule`/`status`）；材料缺失类问题显示“需要补充什么”，不伪造原文跳转；
   - 规则决定卡：读 `decision.json`，显示 `outcome`（固定中文三种显示）、`rule_id`、`reason_codes` 与仍打开的阻断项；可用“来自 1 条需求意见、1 条技术意见”作计数说明，不显示支持票/反对票或共识度百分比；
   - 本轮复盘：读 `prior_finding_results` 与 `prior_finding_reviews`，显示上一轮哪些问题已解决/撤回/仍未解决、本轮新增哪些；相同主题可归组显示，但保留原始来源，不删除原始意见；修改次数读 `budget` 与 `human-decisions/`/`budget_adjustments`。
3. **整个评价周期时间线**：按顺序展示 `方案 r1 → 评价 E1 → 修改要求 → 作者回应 → 方案 r2 → 评价 E2 → 人工决定 → 接受记录`；点击任意节点回到当时冻结的 `targets/` / `evaluations/` / `human-decisions/` 版本，旧页面与旧意见不因新版本生成而改变。
4. **决策包与人工决定**：`waiting_human` 节点展示 `evaluation.md`/`decision.json`/人工决定报告，说明为什么停下、选择及后果、建议及其身份、接受风险与条件；人工决定后同时显示原自动决定与 `HumanDecision`，标明豁免项与下游约束。阶段 3.2/#46 由操作员/测试/人直接写 `control/<uuid>.json` 文件通道；**v1 不改 UI，也不修改 `src/ui` 页面服务**；阶段 4 才实现 `evaluation-decision` 表单与 `POST /control` 校验。
5. **接受记录**：读 `acceptances/acceptance-NNNN.json` 展示被接受的方案版本、`acceptance_kind`（自动 / 人工 / 人工豁免）、豁免问题与风险、下游条件与建议项；`P-REQUIREMENT` 是否解锁只以有效 `AcceptanceRecord` 为准。
6. **禁止展示**：共识度/票数伪装的百分比、模型隐藏思维链、以生成长度或发言次数作通过依据、将按钮状态当已生效决定（以保存成功的记录与 `state.json` 为准）。页面不调用评审模型决定通过与否，不重算规则结果。
7. **报告展示**：`evaluation.md` 按 `se.evaluation.report.v1` 原文渲染；模板版本与运行冻结版本不一致时显示错误提示，不改写报告；人工决定报告 `hd-NNNN.md` 固定标题与五节。

## 4. 时间对齐

### 4.1 轮询顺序

1. 每 1000ms 读取 `state.json`；成功后再读取 `events.jsonl` 的新增字节（记录上次 offset）。
2. 先应用 `state.json`，再应用 `events.jsonl` 中 `seq <= state.seq` 的事件。
3. 事件只进入时间线 / 日志 / 高亮；**任何状态字段只从 `state.json` 取**。
4. 每轮同时刷新 `control/rejected/` 与 `quarantine/` 目录列表；页面刷新后从磁盘重新读 state，并将 events offset 重置为 0 后重扫，不依赖内存。

### 4.2 撕裂处理

| 情况 | 以谁为准 | 界面表现 |
|---|---|---|
| `event.seq > state.seq` | `state.json` | 事件暂不显示，时间线底部显示“有 N 条未确认事件”；轮询到 state 追平后再显示 |
| `state.seq` 缺失 | `state.json` | 时间线禁用并显示 `seq unavailable`；状态仍按 state 显示 |
| 事件说票 `DONE`，state 说 `RUNNING` | `state.json` | 票徽章保持 `RUNNING`；该事件折叠到“未确认”区，不改变状态 |
| state 已 `DONE`，对应事件尚未出现 | `state.json` | 状态先显示 `DONE`；时间线显示“等待事件”；事件到达后插入对应位置 |
| 事件 `seq` 重复 | 先到者 | 后续同 `seq` 事件只做去重计数，不重复渲染 |
| 事件行解析失败 | `state.json` | 跳过该行，时间线显示解析失败计数 |

- **state 是唯一裁决者**；events 永远不能覆盖 state。
- 不允许根据事件序列重建状态，也不允许把事件当作恢复源。
- 时间线只按 `seq` 与 `ts` 展示；同 `seq` 内按文件行序。

## 5. 干预

### 5.1 路由约定

```http
POST /control HTTP/1.1
Host: 127.0.0.1:4173
Content-Type: application/json
Idempotency-Key: <uuid-v4>
```

- 只接受 `POST`；其他方法 `405`。
- 只接受 `Content-Type: application/json`；否则 `400 INVALID_BODY`。
- `Idempotency-Key` 必填，必须是 UUIDv4；缺失或格式非法 → `400 INVALID_IDEMPOTENCY_KEY`。
- 本地服务校验通过后，原子写 `runs/<run-id>/control/<uuid>.json`（temp + rename）。
- 服务端不调用编排器、不读 `state.json`、不做语义判断；编排器仍只轮询 `control/`。
- 只允许 loopback；拒绝非 `127.0.0.1` 的 `Origin`（若请求带 `Origin`）。

### 5.2 命令的确切 JSON

```json
{"type":"pause","kill_running":false}
```

```json
{"type":"resume"}
```

```json
{"type":"rerun-ticket","task_id":"T2.1"}
```

```json
{"type":"adjudicate","task_id":"T2.1","decision":"accept","reason":"reviewed quarantine; human accept"}
```

> **未来契约（阶段 4 / 操作员文件通道）**：以下 `evaluation-decision` 形状从阶段 3.2/#46 起由操作员/测试/人直接写 `runs/<run-id>/control/<uuid>.json` 使用（不经过页面服务，**v1 不修改 `src/ui`**）；阶段 4 才在页面服务 `POST /control` 中增加该类型的 body 形状校验与表单。当前 UI 服务不声称接受该类型。

```json
{"type":"evaluation-decision","evaluation_id":"eval-0001","decision":"accept","reason":"reviewed with controlled risk","required_changes":["需求阶段把离线冲突行为列为显式验收项"]}
```

| `type` | 必填字段 | 可选字段 | 校验 |
|---|---|---|---|
| `pause` | `type` | `kill_running`（boolean，默认 `false`） | `kill_running` 非 boolean → `400 INVALID_BODY` |
| `resume` | `type` | — | 多余字段忽略 |
| `rerun-ticket` | `type`、`task_id` | — | `task_id` 必须是非空字符串；`attempt` 等未识别字段忽略（轮次由编排器计算） |
| `adjudicate` | `type`、`task_id`、`decision`、`reason` | — | `decision` ∈ `accept` / `reject` / `retry`；`reason` 非空字符串 |
| `evaluation-decision`（阶段 4 的 `POST /control` 契约；阶段 3.2/#46 直接写 `control/<uuid>.json`，不修改 `src/ui`） | `type`、`evaluation_id`、`decision`、`reason`、`required_changes` | — | `evaluation_id` 非空字符串；`decision` ∈ `accept` / `request_revision` / `terminate` / `retry_evaluation`；`reason` 非空字符串；`required_changes` 必须是 list 且元素为非空字符串（允许 `[]`）；阶段 4 服务端校验缺失/类型错 → `400 INVALID_BODY` |

- 未知 `type` / 缺失 `type` → `400 INVALID_TYPE`，不落文件。
- JSON 解析失败 / 必填字段缺失 / 类型错误 → `400 INVALID_BODY`，不落文件。
- 未知字段忽略（与编排器一致），但不会写入额外字段的语义。
- `evaluation-decision` 是阶段 3.2 新增的独立命令类型，**不复用** `adjudicate` 枚举；其命令 JSON 形状与编排器语义从阶段 3.2/#46 起生效，但**阶段 3.2 不实现页面表单、不修改 `src/ui` 页面服务**——操作员/测试/人直接按上述形状写 `runs/<run-id>/control/<uuid>.json`。阶段 4 才在页面服务为 `evaluation-decision` 增加 `POST /control` body 形状校验、表单项与幂等响应；v1 不得声称当前 UI 服务已接受该类型。

### 5.3 响应与幂等

| 情况 | HTTP | 响应体 |
|---|---|---|
| 写入成功 | `202` | `{"ok":true,"file":"<uuid>.json"}` |
| 同 key 已在 `control/done/` | `200` | `{"ok":true,"status":"already_processed"}` |
| 同 key 已在 `control/` 待处理 | `409` | `{"ok":false,"error":{"code":"DUPLICATE_PENDING","message":"..."}}` |
| 非法 type / body / key | `400` | `{"ok":false,"error":{"code":"INVALID_TYPE|INVALID_BODY|INVALID_IDEMPOTENCY_KEY","message":"..."}}` |
| 写盘失败 | `500` | `{"ok":false,"error":{"code":"WRITE_FAILED","message":"..."}}` |

- 幂等键 = `control/done/` 中的文件名；`control/rejected/` 中的文件**不占**幂等键。
- 同一 key 在 `control/` 待处理 → `409`，界面提示“命令尚未被消费”。
- 同一 key 在 `control/rejected/` → 允许重新提交；服务端重新写 `control/<uuid>.json`。
- 界面每次用户动作生成一个新 UUID；按钮在请求中禁用，防重复点击。

### 5.4 被拒反馈

编排器语义拒绝时，把原命令移入 `control/rejected/<uuid>.json`，并写同 key 原因：

```json
{"code":"TASK_RUNNING","message":"T2.1 still has a RUNNING ticket","at":"2026-12-12T10:00:00Z"}
```

文件名：`control/rejected/<uuid>.reason.json`。常见 `code`：

| code | 含义 |
|---|---|
| `TASK_RUNNING` | 目标任务项仍有 `RUNNING` 票，拒绝重跑 / 裁决 |
| `TASK_DONE` | 目标任务项已 `DONE`，拒绝重跑 |
| `NOT_NEEDS_HUMAN` | `adjudicate` 目标任务项不是 `NEEDS_HUMAN` |
| `FAILED_DRIFT_ACCEPT` | `FAILED_DRIFT` 隔离区不允许 `accept` |
| `MERGE_FAILED` | `adjudicate accept` 合入隔离区失败（如冲突）；任务保持 `NEEDS_HUMAN`、隔离区保留、run 不封存，可在修复后重新提交（被拒不占幂等键） |
| `DOC_VALIDATION_FAILED` | 文档 / 讨论票 `adjudicate accept` 时最后产物未通过 C 校验；任务保持 `NEEDS_HUMAN`、state / events / changelog 不变，修复产物后可用同一文件名重新提交 |
| `BUDGET_EXHAUSTED` | `rerun-ticket` 目标任务项当前预算已耗尽，只能 `adjudicate retry` |
| `INVALID_COMMAND` | 编排器侧解析失败（含 `evaluation-decision` 缺字段/非法 decision/空 reason/`required_changes` 非法） |
| `EVALUATION_NOT_FOUND` | `evaluation-decision` 的目标 `evaluations/<id>/` 或 `state.evaluation` 当前评价不存在 |
| `EVALUATION_NOT_WAITING_HUMAN` | `state.evaluation.waiting_human` 为空或 evaluation_id 不同（已接受、已终止或正在运行） |
| `EVALUATION_NOT_EXECUTION_FAILED` | 质量型 `needs_human`（有 `decision.json` outcome `needs_human`）上提交 `retry_evaluation` |
| `EVALUATION_INCOMPLETE` | `execution_failed`（无质量型 `decision.json`）上提交 `accept` 或 `request_revision` |
| `REQUEST_CHANGES_REQUIRED` | `evaluation-decision` 的 `request_revision` 未给出非空 `required_changes` |
| `ACCEPT_CONDITIONS_REQUIRED` | `evaluation-decision` 的 `accept` 面对仍 open 的阻断项却未指定 `required_changes`（带风险放行必须写条件） |

- 界面只读 `control/rejected/`，按 `uuid` 分组显示原命令与原因；缺原因文件显示 `rejected (no reason)`。
- 界面不删除、不改写 `control/rejected/` 中的任何文件。
- 上表评价拒绝码由**编排器**在消费 `control/` 中的 `evaluation-decision` 命令时产生（阶段 3.2/#46 由直接写文件通道触发）；阶段 3.2 不修改 `src/ui`，UI 页面服务对 `evaluation-decision` 的 `POST /control` 校验与表单展示留到阶段 4。

## 6. `layout.json` schema

### 6.1 最小形状

`layout.json` 是布局唯一真源，只允许两个顶层键：

```json
{
  "viewport": {"x": 0, "y": 0, "zoom": 1},
  "nodes": {
    "N_code": {"x": 120, "y": 80},
    "N_gate": {"x": 360, "y": 80}
  }
}
```

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `viewport.x` | number | 是 | 画布平移 X |
| `viewport.y` | number | 是 | 画布平移 Y |
| `viewport.zoom` | number | 是 | `0.1 ≤ zoom ≤ 4` |
| `nodes` | object | 是 | 键为 `graph.json` 节点 ID；值为 `{x, y}`，均为 number |

- 不得出现 `edges`、`label`、`role`、`status`、`order`、`phase` 等字段；写盘时服务端拒绝未知顶层键。
- 不得新增节点 ID；节点集合以 `graph.json` 为准。`layout.json` 中出现但 graph 中不存在的 ID，读取时忽略，写盘时丢弃。
- 不得改变节点顺序（对象键顺序不参与渲染）；渲染顺序由 `graph.json.nodes[]` 决定。

### 6.2 写盘时机与路由

```http
PUT /layout HTTP/1.1
Host: 127.0.0.1:4173
Content-Type: application/json
```

- 拖动节点、缩放画布后**防抖 300ms**；防抖窗口内多次变化只写最后一次。
- 写盘为全量快照：`viewport` + 当前 `graph.json` 中每个节点的 `{x, y}`。
- 成功返回 `204`；schema 非法（未知顶层键、坐标非数字、zoom 越界）返回 `400`；写盘失败返回 `500`。
- 服务端原子写：同目录临时文件 + rename；失败时界面保留内存坐标并提示“布局未保存”。
- 页面加载时先读 `layout.json`；文件缺失 / 非法 → 自动布局，不立即写盘，直到用户产生第一次拖动 / 缩放。
- 新生成节点没有坐标 → 自动布局；下一次写盘时纳入全量快照。
- 不写 `localStorage`，不做导出 / 回导；磁盘是唯一持久化位置（D-073）。

### 6.3 与 `graph.json` 的隔离边界

| 项 | `graph.json` | `layout.json` |
|---|---|---|
| 写者 | 编排器（两段式冻结） | F 本地页面服务（`PUT /layout`） |
| 内容 | 节点、边、任务项、冻结元数据 | 仅 viewport + 节点坐标 |
| 读调度 | 编排器读 | 编排器从不读 |
| UI 权限 | 只读 | 读写坐标 |
| 变更影响 | 改变流程 / 任务 | 只改变屏幕位置 |

- `layout.json` 不得携带任何流程、状态、角色、边信息；`graph.json` 不得携带坐标。
- 拖拽只改 `layout.json`，不产生 `graph.json` 写入；编排器不因布局变化重排调度。
- 节点新增 / 删除只由 `graph.json` 决定；布局层不得增删节点。

## 7. 多入边画法

### 7.1 数据与视觉分离

- `graph.json.workflow.edges[]` 是逻辑边，入度不受限制；**不改 `edges` 数据、不增删边、不改变 `from` / `to` / `condition`**。
- 视觉层只做折叠：每个节点左右两个进入方向各只画**一个进入端口**；多条逻辑边共享该端口。
- 出边不折叠：一个节点可以有多条出边（如 `decision` 的 `pass` / `fail`），分别画。

### 7.2 折叠规则

1. 取节点 `n` 的全部入边 `E_in = edges.filter(e => e.to === n.id)`。
2. 按来源节点中心 `source.x` 与目标节点中心 `target.x` 分侧：
   - `source.x < target.x` → 左侧进入；
   - `source.x > target.x` → 右侧进入；
   - `source.x === target.x` → 左侧进入（默认）。
3. 每侧最多一个端口：
   - `E_in` 在该侧为 0：不画端口；
   - 为 1：该边从来源到端口全程虚线；
   - ≥ 2：在该侧端口外固定间距 `24px` 处取一个**汇入点**（左侧 `port.x - 24`，右侧 `port.x + 24`，`y` 取入边来源中心 `y` 的中位数）；所有该侧入边先虚线连到汇入点，汇入点到端口画**一条实线段**。
4. 实线段是共享的，不表示任何单条边的 `condition`；`pass` / `fail` 标签保留在各自汇入前的虚线段上，沿路径错开，避免重叠。
5. 两侧都有入边时，左右各一个汇入点、各一条实线段；两侧互不影响。
6. 单入边不产生实线段；全程虚线。
7. 拖拽节点后重新计算端口与汇入点；`edges` 数据不变。

```text
A ─ ─ ─ ┐
B ─ ─ ─ ┼──●━━━━━━▣ node
C ─ ─ ─ ┘  汇入点   实线段
          （虚线）  （多边共享）
```

- 节点左右各只有一个进入端口；不能因为多入边增加第二个左端口或第二个右端口。
- 如果一条边两侧都不满足（例如同一坐标），默认按左侧处理；不新增第三种进入方向。
- 自环 / 异常边不折叠，画在端口外侧虚线回路；不修改数据。
- 所有折叠只发生在渲染层；`edges` 数组、节点顺序、状态字段均不变。


## 8. 用量与成本面板（#157 / D-127 ~ D-132）

- 装配：独立 run 作用域模块 `src/ui/src/modules/usage/`（manifest `id=usage`、view `usage.cost`、`order=40`、`requires=["run:read"]`）注册到 `src/ui/src/modules/index.ts` 的 `workbenchRunModules`；`runModules` 保持三模块契约，当前 `RunWorkbench` / `AppShell` 懒加载它，`src/ui/src/main.tsx` 仅保持 main 壳入口，不再有旧单文件 usage 页路由。
- 数据源：由 `HttpRunDataPort` 只读 `GET /api/runs/<runId>/data/usage.json`，先验证 `{ok:true,data}` 且 `data.kind=="file"`，再读其中的 `usage-summary/1` 内容；它是唯一聚合来源，前端不读取 `usage.jsonl`、不自行聚合、不重算合计（D-129 / G-122）。服务端 `run-access.ts` 的 `DATA_FILES` 与前端 `core/run/paths.ts` 的 `RUN_DATA_TOP_FILES` 都包含 `usage.json` / `usage.jsonl`；旧只读 `/data/usage.json`、`/data/usage.jsonl` 保留兼容，但新面板走 run-data 端口。
- 展示：总 tokens（`input` / `output` / `cache_read` / `cache_write` / `total`）、成本 USD 与完整性（`cost.usd=null` →「未上报」；`cost_complete=false` →「不完整」，**不得把未上报显示为 0**）、`requests`、`tool_calls.total/errors`、`duration_ms`、`records` / `reported_records` / `unavailable_records`、`degraded` 票、`retention.days/expires_at`、`by_executor` 与 `by_ticket` 简表。
- 降级：`usage.json` 缺失（旧 run / `usage.enabled=false` / 未执行）→ 显示「无 usage 记录」，**不影响** run 状态 / 图 / 左树 / 日志显示；JSON 损坏、envelope 形状错误、**合法 JSON 但字段缺失 / 类型错误**、读取失败或非法 run ID → 面板内降级提示与重试（形状守卫 / 装载状态 `src/ui/src/usage.js`；渲染由模块内 `UsageBoundary` 隔离），其余视图照常；前端不因 usage 数据抛错卸载 root。
- 边界：只读；不写 `state.json`、不新增事件 / 时间线条目、不参与调度或判定；`usage.json` 不是状态真源（状态仍只认 `state.json`）。页面服务 / app-service 的其余路径白名单、穿越、点文件、封存门规则不变。
- 契约、来源、脱敏、保留与最终接线详情：[usage-observability.md](usage-observability.md) §6。
