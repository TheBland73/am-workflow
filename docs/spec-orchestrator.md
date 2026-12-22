# spec · 编排器（D 域）

> 状态：定稿（2026-12-11）；阶段 3.2 评价门集成扩展（2026-12-19，D-105 ~ D-109）；v2 human 模板节点扩展（2026-12-16，D-111 ~ D-114）｜ 依据：`DECISIONS.md` D-042 ~ D-059、D-105 ~ D-109、D-111 ~ D-114；上游 [B-runtime.md](B-runtime.md) / [E-execution.md](E-execution.md) / [spec-evaluation.md](spec-evaluation.md)；下游 F / C
> 本文件只写已拍板的内容。未定项集中在最后一节，不作推测。
> 术语以 [glossary.md](glossary.md) 为准：任务项 G-49、票 G-50、流程模板 G-51、剧本 G-52、尝试 G-53、隔离区 G-54；评价术语 G-83 ~ G-100；human 模板节点术语 G-102 ~ G-106。

## 1. Problem Statement

系统需要一层**纯代码的编排器**，把已经冻结的计划变成可执行、可验收、可恢复的工作：什么时候哪张票能跑、它只能碰哪些文件、它到底算不算完成、失败后回到哪个干净状态、崩溃后怎么接着跑、人什么时候必须介入。

没有这一层，B 域的执行器不知道被谁派发，E 域的角色不知道拿到什么输入，F 域的界面没有稳定状态可画，C 域的产物也没有人按依赖消费。更糟的是，每个任务会各自发明一套“怎么算完成”，agent 的自述会重新混进判定链。

D 域必须回答的不是“图长什么样”这一个问题，而是图、状态、调度、返工、熔断、人工介入五件事如何咬合成一台可复现的机器。

## 2. Solution

**一个 run 一个编排器进程**，纯代码，不含 LLM：

- **两层模型**：任务项（业务 / 验收 / 回滚单位）按剧本展开成票链；票是一次执行器调用（`cli` 类为子进程，`direct` 类在进程内，D-092）。
- **图由代码生成**：`graph.json` 从代码内置的固定流程模板生成，分两段冻结——run 初始化冻结模板与规划任务项，`task.md` 校验通过后一次性追加 coding 任务项并封存任务区。
- **规划主链（阶段 3.2）**：9 个规划任务项 `P-DISCUSSION → P-GOAL → P-PROPOSAL → P-EVALUATION → P-REQUIREMENT → P-SPEC → {P-DESIGN, P-TEST} → P-TASK`；`P-GOAL` 冻结 `targets/goal.json`，`P-EVALUATION` 是原子评价子流程，`P-REQUIREMENT` 只在存在有效 `AcceptanceRecord` 时解锁（详见 [spec-evaluation.md](spec-evaluation.md) §6）。
- **确定性调度**：只看依赖、3 个编码槽、`allowed_files` 互斥和文档票限流；不按 phase 设屏障，不让 LLM 选票。
- **客观判定**：只认退出码、`git diff`、探针、schema 与 C 域写入校验；票状态由编排器派生，agent 自述只进日志。
- **干净返工**：每次失败丢弃 worktree 从 `main` 重来；每任务项最多 3 次；最后一次失败进只读隔离区等人工裁决。
- **运行中唯一强制 HITL** 是 `needs_human` 裁决（含评价质量交人 / 评价执行失败，由 `evaluation-decision` 处理）；不设 proposal 审批、不设合并前审批。v2 起模板可显式启用 `human` 节点（opt-in，默认模板不启用，见 [spec-human-nodes.md](spec-human-nodes.md)）。
- **持久化**：`state.json` 是唯一可写状态真源（新增顶层 `evaluation` 进度对象）；`events.jsonl` 只追加审计；`layout.json` 由 F 本地页面服务防抖写盘，编排器从不读它做调度（D-073）。评价正式记录落 `targets/`、`evaluations/`、`acceptances/`，不藏在 Markdown 或 model 日志里。

## 3. User Stories

1. 作为编排器，我想要把 `task.md` 的每一行解析成一个任务项，以便依赖、白名单、验收与回滚都挂在一个业务单位上。
2. 作为编排器，我想要一张票严格等于一次执行器调用，以便 `cli` 类票的“一票一子进程”在实现里仍然成立（`direct` 类在进程内，D-092）。
3. 作为运维者，我想要 `graph.json` 由代码生成，以便同一份输入每次产出同一张图。
4. 作为审计者，我想要流程模板在 run 初始化时冻结，以便以后升级模板不会改变旧 run 的语义。
5. 作为规划者，我想要规划阶段的任务项在 run 初始化时就进入图，以便讨论和文档产出与后续编码在同一个 run 里被观测。
6. 作为编排器，我想要在 `task.md` 校验通过后只追加一次 coding 任务项，以便任务区可以被封存。
7. 作为图的使用者，我想要节点类型是封闭词表，以便 F 上色和编排器路由都不需要猜。
8. 作为角色配置维护者，我想要节点不携带模型 / 执行器 / 输入 / 输出，以便 `role.yaml` 仍然是装备的唯一来源。
9. 作为 Planner，我想要在 `task.md` 里写 `allowed-files`，以便白名单是显式、可审计的。
10. 作为漂移检查器，我想要编码票缺 `allowed-files` 就拒绝启动，以便没有边界的票根本不跑。
11. 作为操作员，我想要规划剧本依次产出讨论、proposal、requirement、spec、design、test、task，以便每个阶段都可见。
12. 作为 Architect，我想要 `design` 在 `spec` 之后与 `test` 并行，以便两个独立角色不必互相等待。
13. 作为 Planner，我想要 `task` 同时等待 `design` 与 `test`，以便 `task.md` 能引用设计章节和测试用例。
14. 作为 PM，我想要每次 run 都产出 proposal，以便即使没有审批闸门，讨论也有一个综合落点。
15. 作为讨论参与者，我想要讨论是一个原子子剧本，以便外层图始终是 DAG。
16. 作为调度器，我想要任务项就绪只看依赖，以便 phase 标签不会制造隐藏屏障。
17. 作为调度器，我想要按 phase、`task.md` 顺序、票序进行确定性排序，以便 run 可复现。
18. 作为调度器，我想要编码票只在 `allowed_files` 不相交时准入，以便并行不会互相踩踏。
19. 作为调度器，我想要文档票不占编码槽，以便文档阶段能快速推进。
20. 作为操作员，我想要 ready 集为空但仍有未终结任务时转入 `needs_human`，以便依赖环不会被悄悄忽略。
21. 作为计划的所有者，我想要运行时不拆任务项，以便封存的计划就是计划。
22. 作为成本控制者，我想要每个任务项最多 3 次尝试，以便一张坏票不能无限烧 token。
23. 作为调度器，我想要门不单独计次，以便尝试计数只有一处。
24. 作为操作员，我想要单个 `NEEDS_HUMAN` 只阻塞它的下游，以便独立分支继续跑。
25. 作为操作员，我想要同时 2 个 `NEEDS_HUMAN` 时暂停整个 run，以便系统性问题尽早停下。
26. 作为执行器，我想要每次失败都从干净 worktree 重来，以便错误编辑不会层层叠加。
27. 作为 Fixer，我想要输入里有 `prior_diff` 与 `prior_evidence`，以便我知道上一轮试过什么。
28. 作为 Fixer，我想要角色声明的 `design_section` / `test_cases` 仍然在输入里，以便我修的是预期行为，不是只让报错消失。
29. 作为操作员，我想要最后一次失败的 worktree 被隔离保留，以便我有东西可看、可接受。
30. 作为人工裁决者，我想要 `accept` 能合并隔离区的编码成果且不重跑探针，以便我的覆盖真正生效并被记录。
31. 作为人工裁决者，我想要 `accept` 对 `FAILED_DRIFT` 无效，以便文件边界不能被人覆盖。
32. 作为人工裁决者，我想要 `reject` 让任务失败、run 失败，以便被拒绝的交付物不会被报告为完成。
33. 作为人工裁决者，我想要 `retry` 把 attempt 归零并重新开始，以便我的介入买到完整的重试预算。
34. 作为审计者，我想要 `human_accept` 写进状态与事件（编码票另进 changelog；文档票按例外不写 changelog），以便覆盖是可见的。
35. 作为操作员，我想要运行中唯一强制 HITL 是 `needs_human`，以便无人值守的 run 也能跑完。
36. 作为操作员，我想要没有 proposal 审批与合并前审批，以便 3 槽并行和自动 merge 不被串行化。
37. 作为操作员，我想要其他分支还能派票时 run 保持 `running`，以便界面显示编排器实际在做什么。
38. 作为操作员，我想要没有可派发工作且仍有 `NEEDS_HUMAN` 时 run 才是 `needs_human`，以便我知道什么时候必须介入。
39. 作为操作员，我想要 `completed` 只在全部任务 `DONE` + changelog 生成 + 已封存时出现，以便 `completed` 等于可验收。
40. 作为操作员，我想要人工 `reject` 或不可恢复错误把 run 置 `failed`，以便失败不会被隐藏。
41. 作为操作员，我想要启动校验错误在任何票派发前就 `failed`，以便坏配置不浪费一次 run。
42. 作为操作员，我想要派发时配置错误把任务置 `NEEDS_HUMAN` 且不消耗 attempt，以便重试预算留给 agent 的工作。
43. 作为审计者，我想要任务状态由票链和依赖派生，以便只存一份执行状态。
44. 作为 UI，我想要票、任务、文档状态各用独立命名空间，以便我永远不会跨层比较字符串。
45. 作为 UI，我想要 `graph.json`、`state.json`、`layout.json` 各有独立写者，以便渲染永远不会改动计划。
46. 作为测试者，我想要假 harness 与假 provider 能驱动完整 run，以便离线验证外部行为。
47. 作为测试者，我想要四个决策表以纯函数单测，以便就绪、尝试、状态派生和 `allowed_files` 匹配都是精确的。
48. 作为维护者，我想要编排器只依赖 B 域的四个端口，以便 Git 与 tracker 实现保持可替换。
49. 作为 v2 迁移者，我想要调度与图生成都不含 LLM，以便上 GitHub 分布式只换 adapter。
50. 作为操作员，我想要选票、派发、判定、返工、隔离、裁决、封存都有事件，以便 run 不是黑箱。

## 4. Implementation Decisions

### 4.1 两层模型：任务项、尝试、票

| 层 | 是什么 | 持久化 | 状态 |
|---|---|---|---|
| **任务项** | `task.md` 的一行，或一个文档阶段产物；业务 / 验收 / 回滚单位 | `state.json.tasks[]` | 编排器派生后写入 `tasks[].status`（D-046；A7） |
| **尝试** | 一个任务项完整走一遍剧本的一次执行；聚合这一轮的票与工具节点 | `state.json.tasks[].attempts[]` | `outcome`（见下表） |
| **票** | 一次执行器调用及其完整输入输出（`cli` 类子进程 / `direct` 类进程内，D-092） | `state.json.tickets[]` | 7 值（D-046） |

- 任务项按 `playbook` 展开成票链；**同一次尝试内**按剧本顺序串行执行票与工具节点。
- 一张票只对应一个执行器调用；`role`、`executor`、`ticket_kind` 在派发时确定。
- 票 ID 规则：`<task-id>-a<attempt>-<node-id>`，例如 `T2.1-a1-N_code`；同一任务项的不同尝试不复用票 ID（`attempt_no = len(attempts) + 1` 单调递增）。
- 任务项结构性字段（进 `graph.json.tasks[]`）：`id`、`phase`、`kind`、`playbook`、`deps`、`allowed_files`、`anchors`、`retry_limit`。
- 任务项运行时字段（只进 `state.json.tasks[]`）：`attempt`（当前预算轮已用次数）、`attempts[]`、`quarantine?`、`human_accept?`、`retry_reasons?`、`status`（编排器派生视图）；`P-EVALUATION` 另含显式评价标记：`evaluation_acceptance_id`（`acceptance-NNNN` 或 null；自动/人工接受后写入并保留）、`evaluation_terminated`（bool，默认 false；人终止后置 true）、`evaluation_waiting`（`"needs_human"` / `"execution_failed"` / null；等待人工或技术耗尽时非空，人工继续后清空）。标记与 `state.evaluation` 同步写入，作为重新派生任务状态的持久依据。
- 尝试字段：`attempt_no`、`entry_node`、`ticket_ids[]`、`outcome`、`started_at`、`finished_at`、`quarantine?`。
- 票字段：`id`、`task_id`、`attempt_no`、`node_id`、`kind`、`role`、`executor`、`status`、`input_hash`、`worktree?`、`evidence`、`error?`、`provider_error?`（仅 `direct` 模型调用 provider 失败时，字段为 `kind` / `status_code` / `message` / `attempts` / `finish_reason`）。

**尝试结果（`outcome`）**

| 值 | 触发 |
|---|---|
| `PASS` | 剧本所有必需节点成功；编码票已合并，文档票已校验落盘，讨论产物合格 |
| `FAIL_GATE` | 门里有探针失败 |
| `FAIL_REVIEW` | Reviewer 载荷判定 `NOT_CONFIRMED`（Reviewer 票本身可以 `DONE`） |
| `FAIL_CONTRACT` | 票超时 / 退出码非 0 / 信封或 payload schema 失败 / 文档 C 校验失败 |
| `FAIL_DRIFT` | `git diff --name-only` 超出 `allowed_files` |
| `FAIL_INTERRUPTED` | 票在启动对账时，或因 `pause(kill_running:true)` 中止运行中的编码 CLI 子进程树时变 `INTERRUPTED` |
| `CONFIG_ERROR` | 派发时输入拼装失败；**不消耗 attempt** |
| `MERGE_CONFLICT` | 合并 / rebase 冲突；**不消耗 attempt**，直接 `NEEDS_HUMAN` |
| `FAIL_HUMAN` | 模板 human 节点被人工 `reject` 或超时默认 `reject`（v2，D-112；见 spec-human-nodes §4） |
| `NEEDS_HUMAN` | 仅用于 `P-EVALUATION`：评价周期完成且 `Decision.outcome = needs_human`（质量型交人），等待 `evaluation-decision`；任务状态 `NEEDS_HUMAN`，不安排自动重试（阶段 3.2 由 8 值扩为 9 值）。**技术失败/执行不完整不使用该 outcome**——它们用 `FAIL_CONTRACT`；耗尽时任务 `NEEDS_HUMAN` 且 `state.evaluation.status = execution_failed` |

**票状态语义（7 值封闭集合，D-046）**

| 值 | 语义 |
|---|---|
| `QUEUED` | 已创建，尚未派发 |
| `RUNNING` | 执行器运行中（`cli` 子进程存活 / `direct` 调用进行中，D-092） |
| `DONE` | 执行器返回了合法信封与 payload；编码票的 diff 在 `allowed_files` 内 |
| `FAILED` | 超时、退出码非 0、信封 / payload schema 失败，或文档票 C 校验失败 |
| `FAILED_DRIFT` | diff 越出 `allowed_files` |
| `INTERRUPTED` | 崩溃重启时，或运行中消费 `pause(kill_running:true)` 时由 `RUNNING` 转入；计入一次尝试（D-059），不跑探针 / 审查 / 合并 |
| `NEEDS_HUMAN` | 任务项耗尽尝试时，拥有隔离区 worktree 的执行票（编码 / 测试代码）或最后一次失败的文档票置此状态，等人工裁决 |

> 探针失败不是票状态，而是尝试结果 `FAIL_GATE`。票状态只描述“这一次执行器调用及其契约”，不描述“整轮是否通过”。这细化了 `spec-runtime.md` 的派生状态表：那张表把整轮判定写进了票状态，本 spec 把整轮判定上移到尝试层。

**任务状态派生（编排器派生，写入 `state.json.tasks[].status`）**

按以下顺序判定（`P-EVALUATION` 的显式标记优先，且派生结果必须对重新派生稳定）：

1. `FAILED`：人工 `reject`，任务终结；或 `P-EVALUATION` 的 `evaluation_terminated == true`（人 `terminate` 为终态，优先于陈旧等待标记）。
2. `DONE`：普通任务最后一次尝试 `outcome = PASS`；或 `P-EVALUATION` 的 `evaluation_acceptance_id` 非空（自动通过或人工 `accept` 写入并保留，即使最后一次尝试 `outcome` 曾为 `NEEDS_HUMAN` 也稳定为 `DONE`）。
3. `NEEDS_HUMAN`：`P-EVALUATION` 的 `evaluation_waiting` 非空（`"needs_human"` 质量型交人，或 `"execution_failed"` 技术重试耗尽）；普通任务最后一次尝试 `outcome` 为耗尽后的失败；或派发时发生 `CONFIG_ERROR` 或 `ACCEPTANCE_INVALID`，或存在隔离区。
4. `BLOCKED`：任一依赖为 `FAILED` / `NEEDS_HUMAN` / `BLOCKED`，且本任务不能继续。
5. `RUNNING`：最后一次尝试有 `RUNNING` 票，或门 / 审查 / 合并节点正在执行。
6. `WAITING_HUMAN`：任务停在模板 `human` 节点等待人工决定（v2，D-112；见 spec-human-nodes §4.1）。
7. `READY`：依赖全部 `DONE`，没有进行中的尝试；普通任务还需 `attempt < retry_limit`；`P-EVALUATION` 在 `evaluation_waiting == null`、无终态/接受标记且无进行中尝试时即为 `READY`（包括首次待评价，以及人工 `request_revision` / `retry_evaluation` 清空等待标记之后）。
8. `TODO`：依赖尚未全部 `DONE`，但没有终结失败的依赖。

> `P-EVALUATION` 的人工决定写入标记：`accept` 写 `evaluation_acceptance_id` 并清空 `evaluation_waiting`（派生 `DONE`）；`terminate` 置 `evaluation_terminated = true` 并清空 `evaluation_waiting`（派生 `FAILED`）；`request_revision` / `retry_evaluation` 清空 `evaluation_waiting`（派生 `READY`；`retry_evaluation` 另将 `attempt` 归零）；runner 返回质量型 `needs_human` 写 `evaluation_waiting = "needs_human"`；技术 `FAIL_CONTRACT` 重试耗尽写 `evaluation_waiting = "execution_failed"`；自动 `PASS` 建立接受记录时同步写 `evaluation_acceptance_id`。因此重新派生不会把人工 `accept`/`terminate`/`request_revision`/`retry_evaluation` 的结果错误覆盖回 `NEEDS_HUMAN` 或 `DONE`。
>
> 派生规则必须是纯函数、可单测。票链与上述显式任务标记是唯一持久化执行状态；`tasks[].status` 只是编排器每次原子写 `state.json` 时写入的派生视图，F 只读，启动对账 / 恢复时重新派生并覆盖。禁止把 `tasks[].status` 当第二真源，禁止外部写。

**run 状态派生**

| 值 | 条件 |
|---|---|
| `paused` | 人工 `pause`，或同时 2 个任务项 `NEEDS_HUMAN` 触发全局停派 |
| `completed` | 所有任务项 `DONE` + changelog 已生成 + 目录已封存 |
| `failed` | 人工 `reject`，或不可恢复的启动 / 配置 / 校验 / 内部错误 |
| `needs_human` | 没有可派发工作，且至少 1 个任务项 `NEEDS_HUMAN` |
| `waiting_human` | 没有可派发工作，无 `NEEDS_HUMAN`，且至少 1 个任务项 `WAITING_HUMAN`（v2，D-112） |
| `running` | 其余情况（包括仍有独立分支可跑） |

优先级：`completed` / `failed` 终态优先；其次 `paused`；其次 `needs_human`；其次 `waiting_human`；否则 `running`。`paused` 不自动恢复：人工处理完裁决后要显式 `resume`。

**`state.json` 形状（本节是唯一定义处，A9）**

- 顶层字段：`run_id`、`seq`、`status`、`project_path`、`graph_ref`、`config`、`versions`、`tasks[]`、`tickets[]`、`running`、`queue`、`quarantine`、`evaluation`、可选 `human`（v2）。
- `seq`：单调递增整数，从 1 开始；每次原子写 `state.json` 递增一次。`events.jsonl` 每行带同源 `seq`（D-070）。
- `tasks[]`：结构字段见 §4.1 上方；运行时字段 `attempt`、`attempts[]`、`quarantine?`、`human_accept?`（`adjudicate accept` 生效后的标记）、`retry_reasons?`（人工 `adjudicate retry` 理由，注入后续 `prior_evidence`），以及编排器派生并写入的 `status`（G-104 的 8 值，v2 含 `WAITING_HUMAN`）；`P-EVALUATION` 另含 `evaluation_acceptance_id`（`acceptance-NNNN` 或 null）、`evaluation_terminated`（bool）、`evaluation_waiting`（`"needs_human"` / `"execution_failed"` / null），用于稳定重派生任务状态（§4.1 派生规则）。
- `human?`：v2 可选顶层字段 `human.requests[]`，记录模板 human 节点的 pending 与历史请求（G-105；形状见 [spec-human-nodes.md](spec-human-nodes.md) §4.2）；旧 run 缺失该字段按无请求处理。
- `tickets[]`：`id`、`task_id`、`attempt_no`、`node_id`、`kind`、`role`、`executor`、`status`（7 值）、`input_hash`、`worktree?`、`evidence`、`error?`；评价相关票另含评价字段（`evaluation_id` / `round_no` / `evaluation_seat?` / `response_kind` / `technical_try?`）。
- `evaluation`：新增顶层评价周期进度对象（指针与预算，不复制正式评审内容），字段固定：
  `cycle_id`（`ecycle-0001`）、`status`（`pending` / `running` / `waiting_human` / `accepted` / `terminated` / `execution_failed`）、`current_round`（int）、`current_evaluation_id`（`eval-NNNN` 或 null）、`current_proposal_revision_id`（`proposal-0001-rN` 或 null）、`current_proposal_hash`（`sha256:...` 或 null）、`revisions_used`（int）、`max_revisions`（int，来自 `config.evaluation.max_revisions`，默认 2）、`last_decision_id`（`evaldec-NNNN` 或 null）、`current_acceptance_id`（`acceptance-NNNN` 或 null）、`waiting_human`（null 或 `{evaluation_id, round_no, reason: "needs_human"|"execution_failed", reason_codes[], decision_id, proposal_revision_id, proposal_hash}`）、`human_decision_ids[]`、`budget_adjustments[]`（每项 `{human_decision_id, extra_revisions: 1, evaluation_id, at}`）。
- `state.json` 的进度与决定/接受 ID 必须指向存在且一致的记录；缺失或损坏不得被解释为通过。评价正式内容读 `targets/`、`evaluations/`、`acceptances/`，`state.json.evaluation` 只是进度/指针/预算视图。
- `spec-runtime.md` §4.7 只是示例；两处不一致时以本节为准。

### 4.2 `graph.json`：生成、冻结与 schema

**生成**：编排器启动 run 时，从代码内置的固定流程模板复制出 `workflow`，并实例化规划阶段的任务项；不调用任何 LLM。

**两段式冻结**：
1. run 初始化：写入 `workflow` + 规划任务项，记 `template_frozen_at`。
2. `task.md` 通过校验后：解析 coding / test-code 任务项，一次性原子追加到 `tasks[]`，记 `task_graph_sealed_at`。
3. 封存后再试图增加任务项是**致命错误**：run `failed`，事件记录违规。

**写权限**：`graph.json` 只由编排器写，采用 temp + rename 原子替换；`layout.json` 只由 F 本地页面服务写（拖动 / 缩放防抖 300ms），编排器从不读 `layout.json` 做调度；F 不改 `graph.json`（D-073）。

**决策性 schema 摘要**（字段名与层级是决定，具体实现可等价替换）：

```json
{
  "workflow": {
    "nodes": [
      {"id": "N_code", "type": "execute", "label": "Coder", "role": "coder", "ticket_kind": "coding"},
      {"id": "N_fix", "type": "rework", "label": "Fixer", "role": "fixer", "ticket_kind": "coding"},
      {"id": "N_gate", "type": "gate", "label": "Gate"},
      {"id": "N_review", "type": "review", "label": "Reviewer", "role": "reviewer", "ticket_kind": "doc"}
    ],
    "edges": [
      {"from": "N_gate", "to": "N_dec1"},
      {"from": "N_dec1", "to": "N_review", "condition": "pass"},
      {"from": "N_dec1", "to": "N_end_fail", "condition": "fail"}
    ],
    "playbooks": {
      "coding.v1": {"entry": "N_verify", "retry_entry": "N_fix", "nodes": ["N_verify", "N_code", "N_fix", "N_gate", "N_dec1", "N_review", "N_dec2", "N_merge"]}
    }
  },
  "tasks": [
    {"id": "T2.1", "phase": "P2", "kind": "coding", "playbook": "coding.v1",
     "deps": ["T2.0"], "allowed_files": ["src/memory.py"],
     "anchors": {"design_section": "1.2", "test_cases": ["TC-01"]}, "retry_limit": 3}
  ],
  "template_frozen_at": "<ISO8601>",
  "task_graph_sealed_at": null
}
```

**节点类型（封闭词表）**

| `type` | 产生票 | `role` | `ticket_kind` | 语义 |
|---|---|---|---|---|
| `start` | 否 | — | — | 剧本起点 |
| `end` | 否 | — | — | 剧本终点（成功 / 失败共用） |
| `verify` | 否 | — | — | 输入切片 / 配置校验，或产物 schema / C 写入校验 |
| `execute` | 是 | 是 | `coding` / `test-code` / `doc` | 派主角色 |
| `discussion` | 是（多张） | — | `discussion` | 原子 `DiscussionRunner`，内部按轮派票 |
| `evaluation` | 是（多张） | 子流程定（`evaluator` / `pm`） | `doc` | 原子 `EvaluationRunner` 评价子流程；内部按轮派三席评审票、作者修订票；阶段 3.2 新增（D-109） |
| `gate` | 否 | — | — | 运行 `test.md` 的探针命令 |
| `review` | 是 | `reviewer` | `doc` | Rubric 审查 |
| `decision` | 否 | — | — | 按 `pass` / `fail` 路由 |
| `rework` | 是 | `fixer` | `coding` / `test-code` | 返工入口 |
| `merge` | 否 | — | — | rebase / merge；冲突 → `NEEDS_HUMAN` |
| `human` | 否 | — | — | v2 启用（opt-in，D-111）：停在 `WAITING_HUMAN` 等人工决定；schema 与挂点见 [spec-human-nodes.md](spec-human-nodes.md) §2-§3 |

`edges` 的 `condition` 只取 `pass` / `fail`；没有条件的边表示无条件流转。`edges` 是数据边，不限制入度；F 按 L327-328 做视觉折叠（多边先相交、相交段实线），只改画法、不改 `edges` 数据。`playbooks` 声明 `entry` 与 `retry_entry`，返工不靠回边，靠编排器在新尝试中从 `retry_entry` 进入，因此外层图始终无环。

**剧本与规划任务项**

| 剧本 | 角色 | 路径 | 用于 |
|---|---|---|---|
| `discussion.v1` | — | `start → discussion → verify → end` | 讨论 |
| `doc-goal.v1` | `pm` | `N_start → N_goal_verify → N_goal_execute → N_goal_audit → N_end`（3 节点：verify / execute(`label: "Goal"`) / verify） | 目标快照 `goal.json`（`P-GOAL`） |
| `doc-proposal.v1` | `pm` | `start → verify → execute → verify → end` | proposal |
| `evaluation.v1` | 子流程（`evaluator` / `pm`） | `N_start → N_evaluation → N_evaluation_verify → N_end`（`N_evaluation` 为 `type: evaluation`, `label: "Evaluation"`；`entry: N_evaluation`, `retry_entry: N_evaluation`, `nodes: [N_evaluation, N_evaluation_verify]`） | 评价门（`P-EVALUATION`） |
| `doc-requirement.v1` | `pm` | 同上 | requirement |
| `doc-spec.v1` | `pm` | 同上 | spec |
| `doc-design.v1` | `architect` | 同上 | design |
| `doc-test.v1` | `tester` | 同上 | test.md |
| `task-plan.v1` | `planner` | 同上 | task.md |
| `coding.v1` | `coder` / `fixer` / `reviewer` | `start → verify → execute → gate → decision → review → decision → merge → end` | 普通编码票 |
| `test-code.v1` | 同 `coding.v1` | 同上，额外注入 `test_cases` | 测试代码票 |

规划任务项在 run 初始化时创建（阶段 3.2 起为 9 项；外层图保持 DAG，不引入回边）：

| 任务项 | 剧本 / 类型 | 依赖 |
|---|---|---|
| `P-DISCUSSION` | `discussion.v1` | `[]` |
| `P-GOAL` | `doc-goal.v1` | `[P-DISCUSSION]` |
| `P-PROPOSAL` | `doc-proposal.v1` | `[P-GOAL]` |
| `P-EVALUATION` | `evaluation.v1` | `[P-PROPOSAL]` |
| `P-REQUIREMENT` | `doc-requirement.v1` | `[P-EVALUATION]` |
| `P-SPEC` | `doc-spec.v1` | `[P-REQUIREMENT]` |
| `P-DESIGN` | `doc-design.v1` | `[P-SPEC]` |
| `P-TEST` | `doc-test.v1` | `[P-SPEC]` |
| `P-TASK` | `task-plan.v1` | `[P-DESIGN, P-TEST]` |

`P-TASK` 完成且 `task.md` 通过 C 域校验后，解析 coding / test-code 任务项，追加并封存任务区。`P-TEST` 必须在 `P-TASK` 之前完成，保证 `task.md` 能引用稳定 TC ID（D-049）。

### 4.2.1 `P-GOAL` / `P-EVALUATION` / `P-REQUIREMENT` 评价门集成

- **`P-GOAL`**：派发 `pm`（`direct`）票 `id = f"P-GOAL-a{attempt_no}-N_goal_execute"`、`node_id = N_goal_execute`，挂载 `goal_request(idea, run_dir=run_dir)`、`response_kind = "goal"` 与 `GOAL_OUTPUT_SCHEMA`；校验信封 `files_modified == []`、`evidence` 非空、payload 通过 `validate_record("goal_snapshot", payload)`；成功调用 `freeze_goal_snapshot(run_dir, payload)` 原子冻结 `targets/goal.json`（含 `DC-01` / `CON-01` 等稳定锚点），失败按现有规划重试；成功后任务 `DONE` 并追加 `goal_snapshot_frozen`。`P-PROPOSAL` 的 prompt 必须注入目标快照内容与哈希。
- **`P-EVALUATION` 原子子流程**：图节点 `N_evaluation`（`type: evaluation`）不直接产单张票；由 `EvaluationRunner` 在任务内管理“评价—修订—再评价”有限子过程：
  - 三席 `requirement` / `feasibility` / `delivery` 为三次独立调用、独立上下文、同轮彼此不可见；每张评审票 `id = f"P-EVALUATION-a{attempt_no}-{evaluation_id}-{seat}-try{try_no}"`、`kind: doc`、`role: evaluator`、`executor: direct`、`node_id: N_evaluation`、`response_kind: evaluation_review`；作者修订票 `id = f"P-EVALUATION-a{attempt_no}-{evaluation_id}-author-r{new_revision_no}"`、`role: pm`、`response_kind: evaluation_revision`。
  - 成功票 `DONE`，无效/失败票 `FAILED`（`FAIL_CONTRACT`）；dispatch 回调在调用 `_dispatch` 前用 `validate_review_against_request` / payload 校验结果，确保无效评审不落正式记录。运行器返回：`PASS`（已接受）→ 尝试 `PASS`、任务 `DONE`，同步写 `task.evaluation_acceptance_id` 与 `state.evaluation.current_acceptance_id`；`NEEDS_HUMAN`（质量型 `needs_human`）→ 尝试 `NEEDS_HUMAN`、任务 `NEEDS_HUMAN`、`task.evaluation_waiting = "needs_human"`、`state.evaluation.waiting_human` 写入、run 按状态机进入 `needs_human`（双 `NEEDS_HUMAN` → `paused`）；`FAIL_CONTRACT`（技术失败/不完整）→ 尝试 `FAIL_CONTRACT`，预算未耗尽时写 `retry_scheduled` 并重试，耗尽时任务 `NEEDS_HUMAN`、`task.evaluation_waiting = "execution_failed"`、`state.evaluation.status = execution_failed`、`waiting_human.reason = execution_failed`（**不把技术失败记为尝试 outcome `NEEDS_HUMAN`**）；`PAUSED` → 任务保持 READY，停止本轮派发。技术重试使用现有任务 attempt 预算，**不消耗** `max_revisions` 业务修改预算。`P-EVALUATION` 任务创建时评价标记默认 `evaluation_acceptance_id = null`、`evaluation_terminated = false`、`evaluation_waiting = null`。
  - 每轮 `request.json` / `input-snapshot.json` 写入时追加 `evaluation_round_started`；每席评审保存追加 `evaluation_review_completed`；`decision.json` 写入追加 `evaluation_decision_recorded`；新修订快照写入追加 `evaluation_author_revised`；接受记录写入追加 `evaluation_acceptance_recorded`；人工决定追加 `evaluation_human_decision_recorded`；终止追加 `evaluation_terminated`（字段见 [spec-evaluation.md](spec-evaluation.md) §6.6）。
  - 评价任务不创建编码 worktree；`artifacts/proposal.md` 仅作为当前可读副本同步，冻结真源在 `targets/proposal-0001-rN.md`。
- **`P-REQUIREMENT` 的 `AcceptanceRecord` 门控**：
  - **只有有效 `AcceptanceRecord` 才解锁 `P-REQUIREMENT`**；没有接受记录、只有方案文件或只有两份评审都不解锁；`P-REQUIREMENT` 依赖 `P-EVALUATION` 完成，且派发前必须调用 `resolve_accepted_proposal(run_dir)` 校验接受记录的版本/哈希与当前最新冻结快照一致（接受记录的 `proposal_revision_id` / `proposal_hash` 必须等于 `targets/proposal-0001-r*.md` 中最大 `revision_no` 的修订；若存在更新修订如 r2 而接受记录仍指向 r1，视为过期接受记录）。
  - 派发前若 `resolve_accepted_proposal` 抛 `EvaluationContractError`（含缺失、过期接受记录、哈希/版本不符、损坏），或 `state.evaluation.current_acceptance_id` 缺失/不匹配、`current_proposal_revision_id`/`current_proposal_hash` 与最新快照或接受记录不符：任务置 `NEEDS_HUMAN`，追加 `config_error` 事件（`phase: "dispatch"`, `code: "ACCEPTANCE_INVALID"`, `message`），**不创建票**，flow 返回 `needs_human`；**禁止**绕过此门直接派发需求票。
  - 需求输入必须携带被接受的 proposal 版本（`proposal_revision_id`、`proposal_hash`、冻结快照全文）与 `AcceptanceRecord` canonical JSON（含 `acceptance_kind`、条件、豁免与建议项）；下游记录显示实际被接受的修订（如 r2）与完整历史，旧 r1 评审仍可读。
- **manifest / seal**：运行开始后冻结 `manifest.evaluation = {cycle_id, policy_version, template_version, checklist_version, max_revisions}`；`targets/`、`evaluations/`、`acceptances/` 为合法运行级目录且写入不可变；封存时 `sealed_at` 最后写入，封存后不再接受评价写入；`se gc` 只删完整 sealed run（含新目录）。
- **兼容禁令**：不得为旧格式保留跳过 `P-EVALUATION` 或跳过 `AcceptanceRecord` 门控的兼容分支。
- **调度接线**：`_run_planning_flow` 的 pending dispatch 按任务分派——`P-GOAL` → `_run_goal_task`，`P-EVALUATION` → `_run_evaluation_task`（内部构造 `EvaluationRunner` 并包装 dispatch 回调），`P-DISCUSSION` 沿用现有讨论运行器，其余规划任务沿用 `_run_planning_task`；9 个规划任务项在 run 初始化时创建并写入 `state.tasks[]`。

### 4.3 白名单与锚点

- `task.md` 的行内元数据必须含 `allowed-files`（逗号分隔的路径 / glob）；编排器原样解析成任务项的 `allowed_files`。
- coding / test-code 任务项缺 `allowed-files` 或为空 → `task.md` 校验失败 → run `failed`（D-045、D-058）。
- `allowed_files` 在 coding / test-code 票中强制注入，角色配置不能关闭；漂移检查用 `git diff --name-only` 与它逐项匹配，glob 按路径匹配规则展开。
- `anchors.design_section` 用于抽 `design_section` 切片；`anchors.test_cases` 用于抽 `test_cases` 切片，**同时**供门节点解析探针命令。
- 普通编码票不把 `test_cases` 注入 Coder 的输入（D-038），但门仍然读 `test.md` 跑探针；测试代码票才把 `test_cases` 注入 Coder。
- `scope` 只是人读标签，不参与白名单或调度。

### 4.4 调度

**就绪任务项**：所有 `deps` 为 `DONE`，且任务状态派生为 `READY`。

**顺序**：全局按 `(phase 顺序, task.md 顺序, 票序)` 升序；`phase` 顺序 = `planning` 第 0，之后按 `task.md` 中首次出现的顺序。`phase` 只是排序分组键，不是依赖或屏障。同一任务项内严格按剧本顺序，不并发。规划阶段 `phase = planning`；coding 任务项的 phase 来自 `task.md` 分组。

**准入**：
- 编码 / 测试代码票：最多 `max_concurrency`（默认 3）张同时 `RUNNING`；准入前与本轮所有运行中编码票的 `allowed_files` 求交集，非空则排队。
- 文档 / 讨论 / 审查票：不占编码槽，只受 `ModelProvider` 限流（默认不设硬上限，可配置）；评价三席评审票与作者修订票同属 `doc` / `direct`，不占编码槽。
- 隔离区中的任务项继续持有其 `allowed_files` 预留，直到裁决结束。

**调度 tick**（每个 tick 顺序执行）：

1. 消费 `control/` 命令；若处于 `pause` / 全局 `paused`，只处理控制命令，不派发新票。
2. 从 `state.json` 派生任务状态。
3. 计算 ready 任务项与下一张待派发票。
4. 按准入规则选出本轮可派发的票。
5. 对每张票：拼装输入包 → 校验配置 → 起子进程（`direct` 类在进程内执行）→ 记录事件 → 写 `state.json`。
6. 回收已结束的票：校验输出 / diff / 探针 / 审查 / 合并，算出尝试结果。
7. 失败且还有预算 → 安排下一次尝试；耗尽 → 隔离 + `NEEDS_HUMAN`。
8. 成功 → 任务 `DONE`，解锁下游；编码票在合并后生成 changelog。
9. 评估全局双杀与 run 状态。
10. 原子写 `state.json`。

**ready 集为空但仍有非终态任务项** → 判依赖环或配置错误 → `needs_human`（D-047、D-058）。

### 4.5 派发与尝试生命周期

**编码 / 测试代码尝试**：

1. 尝试开始，`attempt_no` 递增（D-059 的“派发即计数”）；从 `main` 拉干净 worktree。
2. 拼装输入包（E 域 `InputAssembler`）：
   - 首次：`ticket` + `design_section`（+ `test_cases`，仅 test-code）。
   - 返工：上述切片 + `prior_diff` + `prior_evidence`（D-055）；人工 retry 的理由也进 `prior_evidence`。
3. 派 `execute` 票（`coder`；返工派 `rework` 票，`fixer`），cwd 固定在 worktree。
4. 回收：
   - 运行中消费 `pause(kill_running:true)` 且编码 CLI 子进程树仍存活 → 终止整棵子进程树（父/子/孙，Windows job object 与 POSIX process group；不得误杀编排器/宿主），票 `INTERRUPTED`，尝试 `FAIL_INTERRUPTED`；已派发尝试计入预算且不回退；不跑探针 / 漂移 / 审查 / 合并；清空 `state.running`。预算未耗尽 → 回收/删除原 worktree 并重新入队，`resume` 后以剩余预算重试；预算耗尽 → 任务 `NEEDS_HUMAN`，worktree 按 §4.6 隔离规则转入 `quarantine/<task-id>`，不安排下一次尝试，`resume` 不自动重试。若子进程已正常结束（到达完成边界）才消费到该命令，则按正常完成 `DONE`，不得误判 `INTERRUPTED`。
   - 超时 / 退出码非 0 / 信封或 payload schema 失败 → 票 `FAILED`，尝试 `FAIL_CONTRACT`。
   - `git diff --name-only` 越出 `allowed_files` → 票 `FAILED_DRIFT`，尝试 `FAIL_DRIFT`。
   - 否则票 `DONE`。
5. 门：在同一 worktree 跑 `test.md` 中该任务 TC 的 `deploy_cmd` / `probe_cmd`；任一非 0 → 尝试 `FAIL_GATE`。
6. 审查：门通过后派 `review` 票（`doc` / `reviewer`），输入含 `diff` 与 `design_section`；payload 判定 `NOT_CONFIRMED` → 尝试 `FAIL_REVIEW`；review 票本身超时 / 退出码非 0 / schema 失败 → 尝试 `FAIL_CONTRACT`；否则通过。
7. 合并：若 `project/main` 已前进，rebase 到最新 `main` 并重跑探针（D-020）；冲突或重跑失败 → `MERGE_CONFLICT` → `NEEDS_HUMAN`，**不消耗 attempt**；全绿则 `git merge --no-ff`。
8. 合并成功后由代码从 `git diff` 生成 changelog 条目并追加；尝试 `PASS`，任务 `DONE`。

**文档 / 讨论尝试**：

1. 不开 worktree，不产生 git 改动。
2. 派 `execute` 票（`doc` / 对应角色）或由 `DiscussionRunner` 逐轮派 `discussion` 票。
3. 校验信封 → payload schema →（文档票）C 域写入校验；任一失败 → 票 `FAILED`，尝试 `FAIL_CONTRACT`（C 校验失败不按 `FAIL_GATE` 处理）。
4. 全部通过 → 编排器原子写入 `artifacts/`；讨论产物缺 `open_questions` 一节即不合格。
5. 尝试 `PASS`，任务 `DONE`。
6. 失败且当前预算轮尚有尝试额度 → 记录 `retry_scheduled`（`attempt` 为下一尝试编号，`retry_limit` 为任务上限），保留 `attempts[]` 历史并派下一张规划票；耗尽 → 任务与最后一张失败票 `NEEDS_HUMAN`（更早失败票 `FAILED`），不创建隔离区 / worktree，不抛错也不置 run `failed`；独立规划分支继续运行，全部可派发分支结束后 run 进入 `needs_human`（双 `NEEDS_HUMAN` 则 `paused`）且不封存，常驻模式等待裁决。人工 `retry` 后 `attempt` 归零、旧 `attempts[]` 原样保留，下一 `attempt_no = len(attempts) + 1`，新规划票以带人工理由的 `prior_evidence` 重新尝试。

**门 / 审查 / 合并不是票**：它们没有独立的执行器调用，结果记在尝试记录与事件里。`review` 是票，因为 Review 是一次模型调用；`gate` 和 `merge` 是工具节点，不是票。

**`P-GOAL` / `P-EVALUATION` 尝试**：

- `P-GOAL` 按文档票尝试执行（`pm` / `direct`），成功后冻结 `targets/goal.json`，任务 `DONE`；失败走现有规划尝试重试与耗尽 `NEEDS_HUMAN`。
- `P-EVALUATION` 尝试由 `EvaluationRunner` 封装；一次尝试可能跨越“评价 r1 → 修改要求 → r2 → 评价 r2”的多轮与多次票，但外层只记一个任务尝试与一个 `outcome`（`PASS` / `NEEDS_HUMAN` / `FAIL_CONTRACT`）。技术失败 `FAIL_CONTRACT` 消耗当前尝试预算并 `retry_scheduled`；耗尽后任务与最后失败票 `NEEDS_HUMAN`，`task.evaluation_waiting = "execution_failed"`，`state.evaluation.status = execution_failed`，无质量型 `decision.json`；下游不启动，等待 `evaluation-decision`（`retry_evaluation` 清空 `evaluation_waiting`、归零 attempt 并保留旧 attempts/tickets，任务重新 `READY`）。质量型 `needs_human` 尝试 `outcome = NEEDS_HUMAN`（仅此情况；技术完整失败仍为 `FAIL_CONTRACT`），不 `retry_scheduled`，写 `task.evaluation_waiting = "needs_human"`，等着人工 `accept` / `request_revision` / `terminate`：`accept` 写 `evaluation_acceptance_id` 并清空 `evaluation_waiting` → `DONE`；`terminate` 置 `evaluation_terminated = true` 并清空 `evaluation_waiting` → `FAILED`；`request_revision` 清空 `evaluation_waiting`、追加 1 次预算 → `READY`，下次尝试继续作者修订。显式标记与派生规则见 §4.1；所有评价 dispatch 均落成 `state.tickets[]` 中可审计票（`node_id = N_evaluation`）。

### 4.6 返工、熔断与隔离区

- **干净重写**：每次失败丢弃 worktree / 分支 / 本次 diff；下一次尝试从当前 `main` 重新拉。`prior_diff` / `prior_evidence` 只作参考（D-052）。
- **尝试上限**：每任务项 3 次（1 次初始 + 2 次返工，可配置）；门 / 探针不单独计次；配置错误不消耗；超时算一次失败；`INTERRUPTED` 算一次失败（D-053、D-059）。`pause(kill_running:true)` 中断的尝试同样计入一次：未耗尽时任务重新入队、暂停期间等待 `resume` 后重试；耗尽时任务 `NEEDS_HUMAN` 且不发 `retry_scheduled`。
- **局部阻塞**：单个 `NEEDS_HUMAN` 只阻塞该任务项及其下游；其他独立分支继续跑。
- **全局双杀**：同时 2 个任务项 `NEEDS_HUMAN` → run `paused`，停止派发新票；运行中的票跑完；人工裁决后需显式 `resume`。
- **隔离区**：耗尽尝试后，最后一次失败的 worktree 转为只读 `quarantine/<task-id>`，继续持有 `allowed_files` 预留，直到裁决结束；拥有该 worktree 的执行票（或最后一次失败的文档票）状态记 `NEEDS_HUMAN`（D-056）。文档 / 讨论票没有 worktree，耗尽后不创建隔离区，仅将任务与最后失败票置 `NEEDS_HUMAN`。

### 4.7 人工裁决与 run 状态

**唯一强制 HITL**：`needs_human` 裁决。不设 proposal 审批、不设合并前审批（D-054）。v2 起模板可显式声明 `human` 节点作为流程步骤（D-111~D-114，见 [spec-human-nodes.md](spec-human-nodes.md)），默认模板不启用。

**控制命令**（沿用 B 域文件通道，D-019）：

| 命令 | D 域语义 |
|---|---|
| `pause` | 停止派发新票；运行中的票默认跑完；`kill_running: true` 在编码 CLI 子进程运行中消费时终止整棵子进程树并中断当前尝试（即使 run 已 `paused` 也生效）；无 `RUNNING` 票时等价普通 `pause` |
| `resume` | 恢复派发；全局双杀暂停后也必须显式 resume |
| `rerun-ticket` | 字段 `task_id`（任务项 ID，不是票 ID）；轮次由编排器按 `已有 attempts 数量 + 1` 计算；任务项已 `DONE`、存在 `RUNNING` 票或停在 `WAITING_HUMAN`（待决人工节点）时拒绝（分别 `TASK_DONE` / `TASK_RUNNING`），文件移入 `control/rejected/`，不占幂等键；同一任务项同一时刻只允许一个活跃票；不重置 attempt，预算耗尽时只能用 `adjudicate retry` |
| `adjudicate` | `task_id` + `decision`（`accept` / `reject` / `retry`）+ 非空 `reason`，只对 `NEEDS_HUMAN` 任务项有效；未知字段忽略 |
| `resolve-human` | v2：`task_id` + `node_id` + `action`（`approve` / `reject` / `supplement`）+ 非空 `reason` + `role`（+ `supplement` 时非空 `input`，可选 `actor`），只对 `WAITING_HUMAN` 模板人工节点请求有效；拒绝码与幂等规则见 [spec-human-nodes.md](spec-human-nodes.md) §5 |
| `evaluation-decision` | `evaluation_id` + `decision`（`accept` / `request_revision` / `terminate` / `retry_evaluation`）+ 非空 `reason` + `required_changes`（非空字符串列表，可为 `[]`）；只对 `state.evaluation.waiting_human` 对应评价有效；字段、拒绝码与四类效果见 [spec-evaluation.md](spec-evaluation.md) §7；不改 `adjudicate` 枚举与语义 |

**裁决语义**：

- **前置校验与拒绝码**：解析层非法（缺字段 / 未知 decision / 空 reason / 未知 type）→ `INVALID_COMMAND`；目标存在 `RUNNING` 票 → `TASK_RUNNING`；目标不是 `NEEDS_HUMAN` → `NOT_NEEDS_HUMAN`；最后一次尝试为 `FAILED_DRIFT` 且 `decision = accept` → `FAILED_DRIFT_ACCEPT`；文档 / 讨论票 `accept` 时最后产物未通过 C 校验 → `DOC_VALIDATION_FAILED`（校验先于任何 state / events / changelog 变更，任务保持 `NEEDS_HUMAN`）；合并失败 → `MERGE_FAILED`。所有拒绝都写 `control/rejected/<uuid>.reason.json`，不占幂等键，不写 `adjudication_received`；前置校验拒绝不改变任务 / run / 隔离区；accept 合并失败按下一项保留可恢复隔离区。
- `accept`：编码票先把隔离区当前全部改动提交为可合并提交（若隔离区已因前一次失败的 accept 提交过则为干净工作树，复用其 `HEAD`；隔离区无任何新改动 / `HEAD` 仍在 base 上时拒绝为 `MERGE_FAILED`，不伪造合并），再以 `--no-ff` 合入当前 `main`，**不重跑探针**（人工覆盖）；任务 `DONE`、下游解锁、隔离区保留；事件 `adjudication_received`、`human_accept`（`merged=true`）、`merge_completed`（`human_accept=true`）、`changelog_appended`（`status=HUMAN_ACCEPT`），状态记 `human_accept`。合并失败（冲突等）可能在隔离区留下已提交 `HEAD`，但保留 `NEEDS_HUMAN`、隔离区与未封存 run，修复后可用同一文件名重新提交 accept。`FAILED_DRIFT` 的隔离区**不允许** accept，只能 retry / reject。文档 / 讨论票 `accept` 例外：先读取磁盘上最后产物做 C 校验，通过后才生效——任务 `DONE`、下游（规划与编码）解锁、拥有票置 `DONE`（其余陈旧 `NEEDS_HUMAN` 票转 `FAILED`）、状态记 `human_accept`；事件 `adjudication_received`、`human_accept`（`merged=false`，无 `commit`）与恢复非 `paused` 时的 `run_status_changed`；按用户确认文档票**不产生 commit、不写 changelog，也不发 `merge_completed` / `changelog_appended`**。
- `reject`：丢弃隔离区（文档票无隔离区可丢），任务 `FAILED`，下游（规划与编码）`BLOCKED`，run `failed`，事件 `run_failed` 的 `phase = human_reject`，按终态规则封存并让常驻进程退出；`reject` 为终态，优先于 `paused`；若 `reject` 在另一独立票 `RUNNING` 窗口被消费，先终止该票整棵子进程树，再中止当前票为 `FAILED`、清空 `state.running`、删除其 worktree，不再跑探针 / 审查 / 合并 / 写 changelog，子进程树死亡与清理完成后才移入 `control/done/` 并封存（封存后无写入）；改输入只能新开 run（`task.md` 只读，D-018）。
- `retry`：丢弃隔离区，`task.attempt` 归零，`tasks[].attempts[]` 旧历史原样保留，下一次 `attempt_no = len(attempts) + 1`；从当前 `main` 重开干净票（文档票重开新的规划票），人工理由作为附加说明注入新轮 `prior_evidence`；成功后正常合并 `DONE`，再次耗尽则再次 `NEEDS_HUMAN` 并重建隔离区（文档票不再创建隔离区）。
- 裁决 resolving 一个任务项时不得留下陈旧的 `NEEDS_HUMAN` 票：`retry` / `reject` 将旧 `NEEDS_HUMAN` 票转为 `FAILED`；`accept` 将拥有票置 `DONE`（其余陈旧 `NEEDS_HUMAN` 票转 `FAILED`）。
- **评价命令兼容（阶段 3.2）**：`evaluation-decision` 复用同一命令文件通道、`control/done/`、`control/rejected/`、`<uuid>.reason.json` 与幂等键，但不复用 `adjudicate` 的 `accept|reject|retry` 枚举；质量型 `needs_human` 的 `P-EVALUATION` 任务计入“两个 `NEEDS_HUMAN` → `paused`”；`paused` 下评价命令仍可更新任务/评价状态与保存记录，但不把 run 切回 `running`、不派发新票，需显式 `resume`；`terminate` 的 `failed` 优先于 `paused`；旧 `pause` / `resume` / `rerun-ticket` / `adjudicate` 语义不变（详见 [spec-evaluation.md](spec-evaluation.md) §7.4）。人工决定必须同步更新 `P-EVALUATION` 显式标记以保证重新派生稳定：`accept` 写 `evaluation_acceptance_id`、清 `evaluation_waiting`；`terminate` 置 `evaluation_terminated = true`、清 `evaluation_waiting`；`request_revision` / `retry_evaluation` 清 `evaluation_waiting`（`retry_evaluation` 另置 `attempt = 0`）；`evaluation_terminated` / `evaluation_acceptance_id` 不被后续重派生覆盖。
- **与暂停的关系**：非 `paused` 时单任务裁决若使任务可派发则恢复 `running` 并重入调度；显式 `pause` 或双 `NEEDS_HUMAN` 全局 `paused` 条件下，裁决只更新任务状态 / 隔离区 / changelog，不派发新票、不解除 `paused`，必须显式 `resume` 后才继续派发。

**命令文件处理**：
- 编排器只扫描 `control/` 直接子级 `*.json`，按文件名升序处理；处理完成 → `control/done/`；请求被拒 → `control/rejected/`，并写 `control/rejected/<uuid>.reason.json`（`{code, message, at}`，字段见 [spec-ui.md](spec-ui.md) §5.4）。编排器侧解析失败统一使用 `INVALID_COMMAND`。
- 幂等键只由 `control/done/` 中的文件名构成：`done/` 已有同名文件时视为已处理、跳过执行并移除重复的待处理文件；被拒请求**不占用幂等键**，可直接重新提交（改文件名亦可）。
- `pause` 默认只停止派发新票，当前 `RUNNING` 票跑完当前尝试；`kill_running:true` 在编码 CLI 子进程运行期间被消费时终止整棵子进程树，票记 `INTERRUPTED`、尝试记 `FAIL_INTERRUPTED`，attempt 不回退，清空 `state.running`，原 worktree 删除（耗尽时按隔离规则保留），run 进入 `paused`、常驻进程存活且不封存，命令移入 `control/done/`。即使 run 已因前一个 `kill_running:false` 命令处于 `paused`，后续 `kill_running:true` 仍中断仍在运行的子进程树；无 `RUNNING` 票时等价普通 `pause`；已在完成边界的票保持正常 `DONE`。`resume` 清除暂停并恢复派发与状态；未耗尽任务重新入队重试，耗尽任务保持 `paused` 直到显式 `resume`（暂停期间立即持久化重算后的下游 `BLOCKED` 等任务状态），`resume` 后收敛为 `NEEDS_HUMAN` 且不重试。运行中轮询只消费 `pause`；若存在针对 `NEEDS_HUMAN` 任务项的有效 `adjudicate reject`，立即取消并杀掉运行中的子进程树，但该命令仍留到执行器返回、子进程树死亡且 worktree 清理后的边界再终态处理并封存；`accept` / `retry` / `rerun-ticket` 等其他命令继续延后到该边界。
- **#36 范围边界**：`kill_running:true` 只覆盖编排器消费 `pause` 时正在运行的编码 CLI 子进程树（父/子/孙）；进程内 `direct` 规划调用、探针执行期间的中途取消、编排器崩溃后的启动对账不在本票实现范围（启动对账仍按 §4.9 / D-013 规范另行实现）。消费点在每次票派发前，覆盖规划票、编码票与返工重试票；编码 CLI 子进程运行期间也会按短间隔轮询 `control/`。
- **常驻模式（#33）**：CLI `se run` 使用常驻模式（公开入口 `se.run(..., wait_for_control=True)` / `Orchestrator.run_to_completion(..., wait_for_control=True)`）：run 在 `paused` / `needs_human` / `waiting_human` 时保持进程存活，按 `run.tick_interval_ms` 轮询 `control/`（并评估 human 节点超时），不空转；只有 run 进入 `completed` 或 `failed` 才封存并退出。默认不开启等待开关时保持旧行为：在 `needs_human` / `waiting_human` / `paused` 立即返回未封存 `run_dir`。
- 同一任务项同一时刻只允许一个活跃票；`rerun-ticket` 遇到 `RUNNING` 票直接拒绝。
- `rerun-ticket` 忽略 `attempt` 等未识别字段（不使用）；轮次由编排器按 `已有 attempts 数量 + 1` 计算。
- 编排器会在每次编码/规划/返工票派发前消费 `control/`；编码 CLI 子进程运行期间按短间隔轮询消费（使 `pause(kill_running:true)` 能及时终止进程树）；此外，执行器返回之后、票状态派生落盘之前（票仍为 `RUNNING`）也会消费一次，使运行期间投递的 `rerun-ticket` 按 `TASK_RUNNING` 拒绝、`pause` 及时生效。
- 合法 `rerun-ticket` 不重置 `attempt`、不删除旧 `attempts[]` 轮次，任务重新入队；非 `paused` 时若任务因预算未耗尽而处于 `NEEDS_HUMAN`，恢复 `running` 并让常驻模式重入调度循环；`paused` 时保持 `paused` 直到显式 `resume`。新尝试编号 `attempt_no = len(task["attempts"]) + 1`（单调递增、不复用票 ID）；`task["attempt"]` 表示当前预算轮已用次数，用于预算耗尽判断与首轮/返工入口选择（正常流程二者相等）。
- 未识别字段忽略，不报错；「精确重跑某一轮」不在 v1 范围内，归 v2。

**尝试历史展示**：`state.json.tasks[].attempts[]` 保留全部历史轮次；界面只显示最新一轮，可展开查看历史；旧轮次不得从 `state.json` 中删除。

**完成与封存**：全部任务项 `DONE` + changelog 已生成 → run `completed` → 目录封存只读。对交付物的人工验收发生在 run 之外（D-003）。

### 4.8 配置错误

| 时机 | 例子 | 结果 |
|---|---|---|
| 启动校验 | 图 schema 非法、`role.yaml` 非法、`task.md` 格式 / 锚点 / `allowed-files` 缺失、playbook 引用不存在 | run `failed`，任何票都不派 |
| 派发时输入拼装 | 必需切片 / 锚点在产物里找不到、输入哈希不一致 | 任务项 `NEEDS_HUMAN`，**不消耗 attempt**；run 状态按 D-057 |

人可以修产物 / 配置后 `adjudicate retry`，或新开 run（D-058）。

### 4.9 持久化、事件与恢复

- `state.json` 只由编排器写，temp + rename 原子替换；形状以 §4.1 为唯一定义处，本节不重复字段。
- `graph.json` 见 4.2；`layout.json` 只由 F 本地页面服务防抖写盘（D-073）；`events.jsonl` 只追加，**仅用于审计与展示，不可重放、不参与状态恢复**（D-013）。恢复只认 `state.json`。
- 编排器发出的事件至少包括：`run_started`、`template_frozen`、`task_created`、`ticket_selected`、`ticket_dispatched`、`ticket_finished`、`outcome_derived`、`retry_scheduled`、`quarantine_created`、`adjudication_received`、`human_accept`、`merge_completed`、`changelog_appended`、`task_graph_sealed`、`doc_status_changed`、`run_status_changed`、`config_error`、`startup_reconciled`、`run_completed`、`run_failed`，以及 v2 human 节点事件 `human_node_waiting`、`human_node_resolved`、`human_node_timeout`（D-112）。每行带同源 `seq`（D-070）；精确字段 schema 由 F 定义。`ticket_finished` 在 provider 失败时另含 `provider_error`（五字段同票字段）。`doc_status_changed` 只记录 D-061 的文档三态推进，不参与票 / 任务 / run 判定（D-093）。
- 阶段 3.2 新增评价事件（追加到 `events.jsonl`，字段与触发见 [spec-evaluation.md](spec-evaluation.md) §6.6）：`goal_snapshot_frozen`、`evaluation_round_started`、`evaluation_review_completed`、`evaluation_decision_recorded`、`evaluation_author_revised`、`evaluation_acceptance_recorded`、`evaluation_human_decision_recorded`、`evaluation_terminated`；`outcome_derived.outcome` 取值集由 8 值扩为 9 值（新增 `NEEDS_HUMAN`，仅用于 `P-EVALUATION` 质量型交人）；`run_failed.phase` 增加 `human_terminate`。评价事件仅用于审计/时间线，不参与状态恢复或正式决定重算。
- **启动对账**：`RUNNING` 票 → `INTERRUPTED`（计入 attempt）；清理其 worktree / 分支后重新入队；`DONE` 票与已合并分支保留；隔离区保留；清理状态中记录的孤儿 PID。
- **中断计次**：派发时 attempt 已递增，重启或 `pause(kill_running:true)` 中断都不回退；人工 `adjudicate retry` 可归零（D-059）。

## 5. Testing Decisions

**接缝一：完整 run（最高接缝）**

用假 CLI harness + 假 `ModelProvider` + 临时 git 仓库，启动一次完整 run，只断言外部可见结果：

- `state.json`：任务 / 票 / 尝试 / run 状态、attempt、配额、隔离区；
- `events.jsonl`：选票、派发、判定、返工、封存等事件；
- `artifacts/`：文档产物与 changelog；
- `project/` 的 git 历史：worktree、合并提交、`--no-ff`；
- `control/` 命令的效果。

**接缝二：四个纯函数单测**

只给决策表开单测：

1. 就绪判定（依赖 / phase / attempt）；
2. 尝试策略（预算、配置错误、超时、中断）；
3. 状态派生（票 → 尝试 → 任务 → run）；
4. `allowed_files` 匹配（精确路径与 glob）。

**测试场景（至少覆盖）**

1. 规划剧本按 `discussion → proposal → requirement → spec → {design, test} → task` 执行，proposal 必定产出。
2. 两段式冻结：`task.md` 前 coding 任务项不存在；校验后出现；第二次追加被拒绝。
3. 相同输入连续两次 run 的选票顺序一致。
4. 4 张编码票、`allowed_files` 两两重叠：最多 3 张 `RUNNING`，重叠者排队。
5. `phase` 不设屏障：后 phase 任务在依赖满足时可先跑。
6. 漂移：假 CLI 写白名单外文件 → `FAILED_DRIFT` → 干净重试；3 次后隔离 + `NEEDS_HUMAN`。
7. 门失败 → `FAIL_GATE` → 从 `main` 重开；输入含上一轮 `prior_diff` / `prior_evidence`。
8. 审查失败 → `FAIL_REVIEW` → 重试。
9. 单任务耗尽 → `NEEDS_HUMAN` + 隔离区；其他独立分支继续跑。
10. 同时 2 个 `NEEDS_HUMAN` → run `paused`；`resume` 后恢复。
11. `accept` 隔离区 → `--no-ff` 合并、不重跑探针、`human_accept` 进状态 / 事件 / changelog；下游解锁。文档 / 讨论票 `accept` 例外：仅最后产物通过 C 校验时生效（`human_accept` `merged=false`，无 commit、不写 changelog）；C 校验失败 → `DOC_VALIDATION_FAILED` 且任务保持 `NEEDS_HUMAN`。
12. `reject` → 任务 `FAILED`、下游 `BLOCKED`、run `failed`。
13. `retry` → attempt 归零、干净 worktree、人工理由进 `prior_evidence`。
14. 对 `FAILED_DRIFT` 隔离区 `accept` → 被拒绝，任务仍 `NEEDS_HUMAN`。
15. 崩溃：`RUNNING` 时杀编排器 → 重启后票 `INTERRUPTED`、worktree 清理、重新入队、attempt 不回退。
16. 派发时配置错误 → 任务 `NEEDS_HUMAN`，attempt 不变。
17. 启动校验错误 → run `failed`，零派发。
18. ready 空但有非终态任务 → `needs_human`。
19. 文档票 `files_modified` 非空 → 票 `FAILED`。
20. 讨论产物缺 `open_questions` → 尝试 `FAIL_CONTRACT`。
21. `completed` 只在全部任务 `DONE` + changelog + 封存时出现。
22. 编辑 `layout.json` 不改变 `graph.json` 或选票顺序。
23. `P-GOAL` 产出并冻结 `targets/goal.json`（含 `DC-01` / `CON-01` 锚点）；`P-PROPOSAL` 输入包含目标快照；`P-EVALUATION` 通过统一官方入口运行 `EvaluationRunner`，三席独立调用、同轮彼此不可见。
24. `P-REQUIREMENT` 门控：无 `AcceptanceRecord`、只有方案文件/两份评审、接受记录哈希与当前方案不符，或 `current_acceptance_id` 不匹配 → 不创建需求票，任务 `NEEDS_HUMAN` 并记 `ACCEPTANCE_INVALID`；有效接受记录时需求输入包含被接受的 proposal 版本与 `AcceptanceRecord`。
25. 评价门集成：`PASS` 自动接受并解锁下游；`revise` 产出修改要求/作者回应/新修订并进入下一轮；技术失败 `FAIL_CONTRACT` 不耗业务预算并按 attempt 重试；质量型 `needs_human` 任务 `NEEDS_HUMAN` 且不自动重试；`evaluation-decision` 四类决定与 `pause` / `resume` / `adjudicate`、双 `NEEDS_HUMAN → paused` 兼容；封存后 `targets/` / `evaluations/` / `acceptances/` 只读且无写入。
26. `P-EVALUATION` 任务状态稳定重派生：人工 `accept` 后 `evaluation_acceptance_id` 非空，多次重新派生仍为 `DONE`；`terminate` 后 `evaluation_terminated = true` 仍为 `FAILED`；`request_revision` / `retry_evaluation` 清空 `evaluation_waiting` 后仍为 `READY`（不因旧尝试 `NEEDS_HUMAN` 或 `FAIL_CONTRACT` 回退 `NEEDS_HUMAN`）；技术耗尽 `evaluation_waiting = "execution_failed"` 仍为 `NEEDS_HUMAN`；质量型交人 `evaluation_waiting = "needs_human"` 仍为 `NEEDS_HUMAN`。

**Prior art**：`spec-runtime.md` 的并发、漂移、崩溃恢复、控制面场景；`spec-execution.md` 的切片缺失 / 返工注入场景；G-33 的假 provider。

## 6. Out of Scope

- 多机分布式、多 run 进程、跨 run 调度；
- 运行时改图、运行时拆任务项、动态重排；
- `CANCELLED` / `SKIPPED` 状态与取消命令；
- proposal 审批、合并前审批等强制人工闸门；
- LLM 选票或 LLM 生成图；
- MCP、容器 / OS 级沙箱、多租户；
- UI 的具体实现（F 域）、changelog 的最终格式（C 域）、存储 / 语言 / 配置数值（G 域）；
- 角色装备、prompt、模型路由的具体内容（E 域）；
- 票的进程树 / 超时 / 端口实现细节（B 域）。

## 7. Further Notes

**跨域接口（需要其他域收口）**

- **C 域**：已收口，见 [spec-doc-contracts.md](spec-doc-contracts.md)。`task.md` 契约含 `allowed-files`；`test.md` 在 `task.md` 之前提供稳定 TC ID；文档三态 `draft/approved/frozen` 用 `doc:` 命名空间，不参与任务 / 票判定（D-061）。
- **F 域**：按 G-56 / G-57 分别渲染任务状态与 run 状态（任务状态读 `state.json.tasks[].status`，不重算）；展示 attempt、隔离区、裁决按钮与 4.9 的事件；只读 `graph.json` / `state.json` / `events.jsonl` / `manifest.json` / `artifacts/` / `logs/` / `quarantine/` / `control/rejected/`，读写 `layout.json`，写 `control/<uuid>.json`（D-073、D-074）。阶段 3.2 起只读白名单加入 `targets/`、`evaluations/`、`acceptances/`（评价展示数据，阶段 4 接页面；v1 不改 UI），并读 `state.json.evaluation` 与新增评价事件。
- **G 域**：`max_concurrency`、每任务项 attempt 上限、单次尝试超时、调度 tick 间隔入配置；`[evaluation]` 配置节（`max_revisions` 默认 2、`checklist_version`）见 `spec-infra.md`；流程模板随系统发布；不引入 HTTP 服务。
- **B / E 域**：已定决策不变；`state.json` 在 `spec-runtime.md` 的示例形状上扩展 `tasks[].attempts[]`、`tickets[]`、`quarantine`、`seq`；`state.json` 形状以本 spec §4.1 为唯一定义。`spec-runtime.md` 的派生状态表由本 spec 细化——探针失败是尝试结果，不是票状态。

**仍待定**

- 精确事件 schema（F 域；事件名与粒度见 [F-observability.md](F-observability.md)，字段表见 [spec-ui.md](spec-ui.md) §1）；
- changelog 机器版格式（C 域 Q-17）；
- 超时、tick 间隔、attempt 上限的具体数值（G 域）；
- ~~`human` 节点在 v2 的启用方式（v1 模板不使用）。~~ → **已定：D-111 ~ D-114 / [spec-human-nodes.md](spec-human-nodes.md)**（opt-in `[human]` 配置、`waiting_human` / `WAITING_HUMAN`、`resolve-human`、超时默认/升级与 UI）。

**纪律**

- `graph.json` 封存后不接受任何结构变更；违反即 run `failed`。
- 任务状态永远由编排器派生；`tasks[].status` 只是写入 `state.json` 的派生视图，任何“顺手存第二份”的实现都会制造第二真源。
- 票状态只描述执行器调用；整轮是否通过看尝试结果；run 是否可验收看 run 状态。
- 人工覆盖只允许 `accept`（且不得用于 `FAILED_DRIFT`）、`reject`、`retry`，全部留痕。

## 8. Decision Index

| 编号 | 决策 |
|---|---|
| D-042 | 票 = 一次执行器调用；任务项 = 业务单位 |
| D-043 | `graph.json` 由代码生成，两段式冻结 |
| D-044 | `graph.json` 结构与封闭节点词表 |
| D-045 | `task.md` 增加 `allowed-files` 元数据 |
| D-046 | 状态取值集与任务状态派生 |
| D-047 | 纯代码确定性调度，`phase` 仅分组 |
| D-048 | 运行时不拆任务项 |
| D-049 | 规划 playbook：`spec` 之后 `design` 与 `test` 并行 |
| D-050 | 讨论是原子子 playbook |
| D-051 | 每次 run 都产出 proposal |
| D-052 | 返工一律干净重写 |
| D-053 | 熔断：每任务项 3 次，局部阻塞，全局双杀 |
| D-054 | 运行中唯一强制 HITL 是 `needs_human` 裁决 |
| D-055 | 返工输入 = 正常切片 + `prior_diff` / `prior_evidence` |
| D-056 | 最后一次失败进只读隔离区，裁决语义 |
| D-057 | run 状态语义 |
| D-058 | 配置错误分启动期与派发期处理 |
| D-059 | 中断的尝试计入一次失败 |
| D-105 ~ D-109 | 阶段 3.2 评价 v1：第 8 个角色 `evaluator` / 固定三席、`targets/`+`evaluations/`+`acceptances/` 不可变存储、确定性规则门与 `AcceptanceRecord` 门控、报告模板 `se.evaluation.report.v1`、9 个规划任务项与 `evaluation` 节点 / `P-EVALUATION` 原子子流程 / `state.evaluation` / 评价事件 / `evaluation-decision` 命令 |
| D-111 | 启用 human 模板节点：opt-in `[human]` 配置与冻结 schema（v2） |
| D-112 | human 节点运行时状态、事件与持久化（v2） |
| D-113 | 新增 `resolve-human` 控制命令边界（v2） |
| D-114 | 页面服务接受 `resolve-human` 并展示等待人工态（v2） |
