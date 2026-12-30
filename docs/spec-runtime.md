# spec · 运行时（B 域 + E 域）

> 状态：B 域定稿；E 域定稿并抽出 [spec-execution.md](spec-execution.md)（2026-12-11）；2026-12-30 集成 #157 用量观测（D-127 ~ D-132）｜ 依据：`DECISIONS.md` D-006 ~ D-022（B 域）、D-023 ~ D-041（E 域）、D-127 ~ D-132（用量观测）
> E 域已抽出独立 spec：[spec-execution.md](spec-execution.md)（含 D-037 ~ D-041）。本文件保留 B 域内容与 B+E 合并视图；E 部分以 spec-execution.md 为准。
> 本文件只写已拍板的内容。未定项集中在最后一节「范围外 / 仍待定」，不作推测。

## 1. Problem Statement

系统需要在一台机器上，把一张票从"被派发"跑到"被验收"：启动执行体、限定它能改什么、收它的结果、判断它是否真的完成、失败后回滚重来、崩溃后接着跑。当前缺的是这层**运行时骨架**——票跑在什么里面、状态存哪、并发怎么隔离、人怎么干预、执行器怎么替换。

没有这层骨架，D 域的调度、E 域的角色、F 域的界面、G 域的进程管理都没有共同的地基，每张票都会各自发明一套"怎么跑、怎么算完成"。

骨架之上还需要一层**执行层**：谁在干活（角色）、每个角色能碰什么（装备与能力）、拿到什么（输入包）、必须交回什么（输出契约）、以及"凭什么相信它做完了"。这一层若不收紧，B 域再稳也只是"能跑"，不是"能验收"。

## 2. Solution

一个**编排器进程** + **每票一个子进程** + **JSON 状态真源** + **每 run 一个目录**：

- 编码票在独立 git worktree 中并行（默认 3 槽，`allowed_files` 互斥预检）；文档票只受模型限流，不占编码槽。
- 两种执行器（外包 CLI / 直调模型）共用父进程权威、客观产物判据和同一 `OutputContract`。
- 状态只写 `state.json`；事件只追加 `events.jsonl`；崩溃后用 JSON 检查点 + 启动对账恢复。
- 人/UI 通过 `control/` 下的 JSON 命令文件暂停、继续、重跑、裁决，不需要 HTTP 服务。
- 四个端口（执行器 / 模型 / 票源 / 代码工作区）把可替换边界收在一处，v2 上 GitHub 只换实现。
- 八个固定角色（`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`：第 8 个角色 `evaluator` 于阶段 3.2 新增，D-105；原七角色行为不变），一角色一个目录：`role.yaml` + `prompt.md` + `output.schema.json`；模型与执行器按 `票 > 角色` 解析，图节点不带模型。`evaluator` 供评价门固定三席（`requirement` 需求与范围 / `feasibility` 技术可行性与风险 / `delivery` 交付与验证）共用同一角色模板，输出 `evaluation_review`；`pm` 输出增加 `goal`。
- 评价门（阶段 3.2）：`P-GOAL` 冻结 `targets/goal.json`，`P-EVALUATION` 是原子评价子流程（三席独立调用、规则裁决、返工与接受记录），`P-REQUIREMENT` 只消费有效 `AcceptanceRecord`；正式评价记录落 `targets/`、`evaluations/`、`acceptances/`，详见 [spec-evaluation.md](spec-evaluation.md)。
- 角色权限用能力清单（`fs:read` / `fs:write` / `shell` / `network`）表达，由执行器 adapter 映射；v1 只落地 tools 与纯文本 skills，不接 MCP。
- 输入包 = 声明式切片 + 代码拼装；返工只是 `mode: rework`，不另立格式。
- 输出 = 统一信封 + 角色载荷；票状态由编排器按客观产物派生，agent 自述只进日志。
- 文档票返回完整信封（`files_modified` 必须为空数组），`payload` 是唯一落盘内容；由编排器校验后写 `runs/<run-id>/artifacts/`，不进被试项目仓库（D-039）。
- 讨论阶段由 PM / Architect / Planner 固定视角结构化发言，规则终止，未收敛以 `open_questions` 收尾。

## 3. User Stories

1. 作为系统开发者，我想要每张票在一个独立子进程里执行，以便一张票崩溃不影响编排器和其他票。
2. 作为编排器，我想要所有超时、重试和杀进程树都由我说了算，以便外包 agent 不能自行续跑或赖着不退。
3. 作为验收者，我想要只认退出码、git diff、探针结果和文件系统变化，以便 agent 说"我完成了"不会污染验收。
4. 作为系统开发者，我想要编码票和文档票返回同一个 `OutputContract`，以便 D 域和 F 域不用按执行器分支。
5. 作为系统开发者，我想要编码票交给 Claude Code headless 执行，以便 v1 用现成工具循环而不自研 harness。
6. 作为系统开发者，我想要第二个 CLI harness 接入只新增 adapter 文件 + 改一行配置，以便验证"可插拔"不是口号。
7. 作为 harness 接入者，我想要四条验收（非交互、cwd、退出码、日志路径）可逐条检查，以便不合格的 harness 在接入前就被挡掉。
8. 作为运维者，我想要 harness 版本写进 event log，以便升级后能追溯行为变化。
9. 作为编排器，我想要 `state.json` 是唯一状态真源，以便崩溃后只读一个文件就能恢复。
10. 作为编排器，我想要 `state.json` 只由自己写、temp + rename 原子替换，以便并发不写坏状态文件。
11. 作为编码 agent，我想要自己的 worktree，以便我改文件不会和别的票互相踩踏。
12. 作为并行编码票，我想要准入前检查 `allowed_files` 交集，以便重叠的票排队而不是制造合并冲突。
13. 作为文档 agent，我想要不受编码票 3 槽限制、只受模型限流，以便文档阶段能更快推进且不占编码位置。
14. 作为成本控制者，我想要 `max_concurrency` 可配置，以便按机器和预算调整并行度。
15. 作为验收者，我想要越界改动被 `git diff --name-only` 抓出来并判 `FAILED_DRIFT`，以便"只改允许的文件"是可判定的。
16. 作为运维者，我想要崩溃重启后 `RUNNING` 票变 `INTERRUPTED`、worktree 被清理、重新入队，以便不用全丢重来。
17. 作为运维者，我想要父进程退出时杀掉整个进程树、启动时清理孤儿 PID，以便不会留下吃资源的僵尸 agent。
18. 作为 Windows 用户，我想要进程树用 job object 绑定，以便 Windows 上也能可靠地一锅端。
19. 作为 UI，我想要只读 `state.json` 和 `events.jsonl` 就能展示进度，以便不需要编排器提供 HTTP 服务。
20. 作为人，我想要往 `control/` 放一个 JSON 文件就能暂停、继续、重跑某票、裁决 `needs_human`，以便干预不依赖终端或 API。
21. 作为编排器，我想要 `task.md` 生成后冻结、状态只写 `state.json`，以便计划和事实不互相覆盖。
22. 作为审计者，我想要编码票合并时留一个 `--no-ff` 合并提交，以便整票回滚和 changelog 对得上。
23. 作为验收者，我想要合并前若 `main` 前进就 rebase 并重跑探针，以便不会出现"分支绿、合并后红"的假验收。
24. 作为 run 的对比者，我想要 run-id 是时间戳 + 短哈希且目录封存，以便两次 run 能并存并逐项对比。
25. 作为被试项目的维护者，我想要项目代码在 `runs/<run-id>/project/` 的独立 git 仓库里，以便开发层仓库零污染。
26. 作为 v2 迁移者，我想要 `TrackerAdapter` 和 `GitAdapter` 是端口，以便上 GitHub 时只换实现、不动编排器。
27. 作为测试者，我想要 `FakeProvider` 和可脚本化的假 CLI agent，以便离线、可复现、不烧钱地跑端到端测试。
28. 作为运维者，我想要一个进程只服务一个 run，以便 run 之间不共享状态、互不影响。

29. 作为系统开发者，我想要八个固定角色各有独立 prompt 与配置，以便分工是看得见的，而不是一个万能 agent 换帽子。
30. 作为配置维护者，我想要每个角色是一个目录，以便加角色、换 harness 只动一处，不牵动别的角色。
31. 作为安全审查者，我想要角色权限用能力清单表达，以便一眼看出谁能写文件、谁不能、有没有人能联网。
32. 作为编排器，我想要直调执行器只接受空能力清单，以便"没有工具循环的角色却声明 shell"在启动时就报配置错误。
33. 作为 harness 接入者，我想要 adapter 把不认识的能力条目视为不授予，以便换 harness 不会意外扩权。
34. 作为成本控制者，我想要模型默认按角色绑定、票可覆盖，以便特殊票临时用强模型而不改冻结的图。
35. 作为编排器，我想要输入包按锚点切片拼装，以便每张票只拿到它需要的部分，而不是整个项目。
36. 作为验收者，我想要必需切片缺失就拒绝派发，以便"它凭什么能完成这活"在开跑前就可判定。
37. 作为返工者，我想要返工复用同一套切片机制，以便 D 域调整返工上下文时不需要换格式。
38. 作为编排器，我想要所有角色返回同一信封，以便校验、返工、熔断和 UI 都不按角色分支。
39. 作为 Reviewer，我想要分项 rubric 放进 payload，以便结构化证据不被公共信封限制。
40. 作为验收者，我想要票状态由退出码、diff、探针和 schema 校验派生，以便 agent 自述永远不进判定链。
41. 作为审计者，我想要 self_report 单独留存，以便复盘时能看到 agent 说了什么，又不影响结论。
42. 作为文档票执行器，我想要返回完整信封且 `payload` 是唯一落盘内容，以便落盘时机、路径和校验顺序由编排器统一负责（D-039）。
43. 作为 Coder，我想要需要测试代码时以编码票实现 test.md，以便测试代码也受白名单、worktree 和 diff 校验约束。
44. 作为 F 域，我想要 discussion.md 逐轮追加且结构固定，以便按轮渲染讨论过程而不是整段显示。
45. 作为讨论参与者，我想要每条发言能回应上一轮某一条，以便讨论有交锋而不是各说各话。
46. 作为编排器，我想要讨论终止由规则判定（轮数上限 / 无新增风险 / 结构化喊停），以便轮数与收敛可复现。
47. 作为人，我想要讨论未收敛时留下 open_questions，以便分歧不被假装解决。
48. 作为验收者，我想要 discussion.md 缺 open_questions 就判产物不合格，以便讨论不会停在半截。
49. 作为运维者，我想要票内不能挂起等人，以便所有人工介入都发生在可复现的票边界。

## 4. Implementation Decisions

### 4.1 执行载体与执行器

- **一票一子进程**：票被派发时起一个独立子进程，进程结束即该次执行结束，不常驻、不复用。（D-006）
- **两种执行器**：编码票（会改被试项目文件）交外包 CLI；文档票（只出判断或文本）由自研 runner 直调模型。（D-008）
- **三条硬边界**：① 超时、重试、杀进程树只由编排器决定；② 完成判据只认客观产物（退出码、git diff、探针结果、文件系统变化），不认自述；③ 两种执行器返回同一 `OutputContract`。（D-009）
- **首个 CLI harness = Claude Code**：`claude -p` headless + JSON 输出；第二个接 `pi`；`dsh` 不作为 v1 前置。接入前必须过四条验收：非交互一条命令跑完并退出、可指定工作目录、可拿到退出码 + 最终结果、过程日志可落指定路径。版本号写入 event log；升级版本必须重跑基线。（D-010）
- **输出契约校验**：所有执行结果按 schema 校验；解析失败即算一次失败，不做"尽力解析"。（D-014；schema 本身由 E4 定义）

### 4.2 状态、目录与仓库

- **状态真源 = `state.json`**：编排器状态、票状态、图状态都以它为唯一真源；SQLite / 外部 tracker 不参与 v1 状态判定。（D-007）
- **单写 + 原子替换**：只有编排器进程写 `state.json`；写入走同目录临时文件 + rename，避免并发与半写。（D-015）
- **运行目录**（每次 run 一个，结束后封存只读）：

  ```
  runs/<run-id>/
    manifest.json      # 时间、被试项目、配置快照、组件版本
    state.json         # 状态真源
    events.jsonl       # 只追加；每行带同源 seq；审计与 UI 用，不参与恢复
    graph.json         # 本次流程（冻结）
    layout.json        # 布局唯一真源；F 本地页面服务防抖写盘
    artifacts/         # C 域契约产物；布局见 spec-doc-contracts.md（D-063）；proposal.md 仅当前可读副本
    targets/           # 评价：目标快照 goal.json + 不可变方案快照 proposal-0001-rN.md
    evaluations/       # 评价：<eval-id>/ plan/request/input-snapshot/reviews/decision/evaluation.md/revision-request/author-response/human-decisions
    acceptances/       # 评价：acceptance-NNNN.json 接受记录
    logs/<ticket-id>/  # 每票 stdout/stderr 与 agent 日志
    quarantine/<task-id>/  # 耗尽尝试后的只读隔离区
    control/           # 控制命令通道
    control/done/      # 已处理命令
    control/rejected/  # 被拒命令与原因（只读展示）
  ```

- **运行目录清理与封存**：run 结束（`completed` / `failed`）后封存只读；`se gc` 只按整 run 目录删除已 `sealed_at` 的 run（含 `targets/`、`evaluations/`、`acceptances/`），不按文件裁剪、不删除未封存 run。评价记录写入后不可变，新修订/新轮次写新文件；`manifest.json` 冻结 `evaluation` 元信息（策略/模板/检查表版本与 `max_revisions`），`sealed_at` 最后写入，封存后不得再写评价目录。
- **run-id = 时间戳 + 短哈希**：禁止递增编号、禁止复用；两次 run 目录可并存对比。重跑必须新建 run-id。（D-015）
- **被试项目仓库 = `runs/<run-id>/project/`**：`git init` + 一个空初始 commit；开发层仓库零污染。run 封存后 `project/` 即交付物，可打包或推 GitHub。（D-016）
- **worktree 放目录外**：`.se/worktrees/<run-id>/<ticket-id>/`，从 `project` 的 `main` 拉出；票完成或失败即删。（D-016）
- **`task.md` 只读**：TrackerAdapter 解析成票写入 `state.json` 后不再回写；`task.md` 保持生成时原样，作为交付快照；不另出状态 markdown。（D-018）

### 4.3 并发与隔离

- **编码票并发**：`max_concurrency` 默认 3（可配置）。编码票准入前必须与所有运行中编码票的 `allowed_files` 交集为空；重叠则排队。合并冲突与预检漏网一律 `needs_human`。（D-011）
- **文档票并发**：不占编码票的 3 个槽，只受 `ModelProvider` 限流（默认不设硬上限，可配置）。（D-011）
- **防漂移**：子进程 cwd 固定在票的 worktree；派发输入包写明 `allowed_files`；回收时 `git diff --name-only` 与白名单比对，越界整票 `FAILED_DRIFT`，丢弃 worktree 并按返工处理。探针在同一 worktree 跑。v1 不做容器 / OS 级沙箱；worktree 之外的绝对路径写入属残余风险，靠 cwd + prompt + 日志约束。（D-017）
- **合并顺序**：编码票先在 worktree 过门；合并前若 `project/main` 已前进，rebase 到最新 `main` 并重跑探针；全绿后 `git merge --no-ff` 生成一个合并提交；冲突或重跑失败 → `needs_human`。（D-020）

### 4.4 进程生命周期与控制

- **父进程唯一权威**：超时、重试、杀进程树只由编排器执行；子进程不得自行续跑。（D-009）
- **进程树绑定**：Windows 用 job object（`KILL_ON_JOB_CLOSE`，子进程以挂起方式创建、加入 job 后再恢复，防止赋值前逃逸），Unix 用独立 session / process group；父进程退出、超时或取消时杀整棵树（父/子/孙），正常退出也清理遗留后代，且只作用于该票子进程树，不误杀编排器 / 宿主；启动时清理状态中记录的孤儿 PID。（D-013、#36）
- **控制面 = 文件通道**：编排器只认文件；F 的本地页面服务可 `POST /control` 把命令写成 `runs/<run-id>/control/<uuid>.json`，并 `PUT /layout` 写布局。UI 其余只读运行目录中的只读文件（`state.json` / `events.jsonl` / `graph.json` / `artifacts/` / `logs/` / `manifest.json` / `quarantine/` / `control/rejected/`，以及阶段 3.2 起的只读评价目录 `targets/` / `evaluations/` / `acceptances/`；v1 不改 UI）。编排器只扫描 `control/` 直接子级 `*.json`（文件名升序）并消费命令；处理完成移入 `control/done/`，请求被拒移入 `control/rejected/` 并写 `<uuid>.reason.json`；`done/` 同名文件构成唯一幂等键，被拒不占幂等键。（D-019、D-073、D-074）
- **常驻模式（#33）**：真实 `se run` 在 run 为 `paused` / `needs_human` 时保持进程存活，按 `run.tick_interval_ms` 轮询 `control/`；只有 `completed` / `failed` 才封存并退出；`wait_for_control=False` 的库调用保持原立即返回语义。
- **控制命令**（v1 定稿）：

  ```json
  {"type":"pause","kill_running":false}
  {"type":"resume"}
  {"type":"rerun-ticket","task_id":"T2.1"}
  {"type":"adjudicate","task_id":"T2.1","decision":"accept|reject|retry","reason":"..."}
  {"type":"evaluation-decision","evaluation_id":"eval-0001","decision":"accept|request_revision|terminate|retry_evaluation","reason":"...","required_changes":["..."]}
  ```

  `pause` 默认只停止派发新票，运行中的票跑完；`kill_running: true` 在编码 CLI 子进程运行期间被消费时连带终止整棵子进程树（父/子/孙，Windows job object / POSIX process group；不误杀编排器与宿主），当前票 `INTERRUPTED`、尝试 `FAIL_INTERRUPTED`、已派发 attempt 不回退、不跑探针 / 审查 / 合并、清空 `state.running`，原 worktree 删除（耗尽时按隔离规则转 `quarantine/<task-id>`），run 进入 `paused` 且常驻进程存活不封存，命令移入 `control/done/`。即使 run 已因前一个 `kill_running:false` 处于 `paused`，后续 `kill_running:true` 仍中断仍在运行的子进程树；无 `RUNNING` 票时等价普通 `pause`；已到达完成边界的票保持正常 `DONE`。运行中轮询只消费 `pause`；针对 `NEEDS_HUMAN` 任务项的有效 `adjudicate reject` 会立即取消并杀掉运行中的子进程树，但命令保持 pending，直到执行器返回、子进程树死亡且 worktree 清理后才终态处理（`failed`、清空 `running`、移入 `done/` 并封存）；`accept` / `retry` / `rerun-ticket` 等其他命令继续延后到该边界。预算未耗尽时 `resume` 后以剩余预算重试（attempt 单调递增）；`retry_limit=1` 耗尽时任务 `NEEDS_HUMAN`、进入隔离区且不安排重试，暂停状态保持到显式 `resume` 后才收敛为 `NEEDS_HUMAN`（暂停期间立即持久化重算后的下游 `BLOCKED` 等任务状态），不派新尝试。**#36 范围边界**：只覆盖编码 CLI 子进程树；进程内 `direct` 规划调用、探针执行期间的中途取消、编排器崩溃后的启动对账不在 #36 实现范围（启动对账仍按 §4.5 / D-013 规范另行实现）。

  **`rerun-ticket` 字段与语义（A14）**：
  - 类型名保留 `rerun-ticket`，这是历史命名，**不代表填票 ID**。
  - 字段为 `task_id`，值填任务项 ID（例如 `T2.1`）；票 ID 是 `<task-id>-a<attempt>-<node-id>`，不得填进 `task_id`。
  - 轮次由编排器计算：`attempt = 该任务项已有 attempts 数量 + 1`，人不需要填写；`attempt` 等未识别字段忽略（不使用）。
  - 前置检查：若该任务项存在处于 `RUNNING` 的票，拒绝该请求——文件移入 `control/rejected/`，写日志说明原因，**不占用幂等键**；可直接重新提交（改文件名亦可）。
  - 同一任务项同一时刻只允许一个活跃票。
  - 未识别字段忽略，不报错（为后续扩展留余地）。
  - 「精确重跑某一轮」不在 v1 范围内，归 v2。

  **`adjudicate` 的 `task_id` 同理**：填任务项 ID，不填票 ID；`NEEDS_HUMAN` 是任务项状态，不是票 ID。字段 `decision` ∈ `accept|reject|retry`、`reason` 非空；未知字段忽略。语义拒绝码：`TASK_RUNNING`（存在 RUNNING 票）、`NOT_NEEDS_HUMAN`、`FAILED_DRIFT_ACCEPT`（漂移隔离区不允许 accept）、`DOC_VALIDATION_FAILED`（文档 / 讨论票 accept 时最后产物未过 C 校验，校验先于任何状态变更）、`MERGE_FAILED`（合并失败可恢复）；解析失败统一 `INVALID_COMMAND`。编码票 `accept` 将隔离区以 `--no-ff` 合入 `main` 且不重跑探针；文档 / 讨论票 `accept` 仅当最后产物通过 C 校验时生效，记 `human_accept`（`merged=false`）但不产生 commit、不写 changelog；`reject` 为终态（优先于 `paused`），若另一独立票正在 `RUNNING` 窗口，则先终止其整棵子进程树、清理 worktree、中止当前票/清空 `running`，再封存 run 并退出常驻进程（无探针 / 审查 / 合并 / changelog，封存后无写入）；`retry` 归零 `attempt`、保留旧 `attempts[]`、从当前 `main` 重开并在 `prior_evidence` 注入人工理由。`paused` 下的裁决不自动派发，须显式 `resume`。

  **`evaluation-decision`（阶段 3.2，D-109）**：独立命令类型，字段 `evaluation_id`（非空字符串）、`decision` ∈ `accept|request_revision|terminate|retry_evaluation`、`reason`（非空字符串）、`required_changes`（非空字符串列表，允许 `[]`）；未知字段忽略，解析失败 `INVALID_COMMAND`。只对 `state.evaluation.waiting_human` 对应评价有效；语义拒绝码：`EVALUATION_NOT_FOUND`、`EVALUATION_NOT_WAITING_HUMAN`、`EVALUATION_NOT_EXECUTION_FAILED`（质量型 `needs_human` 上用 `retry_evaluation`）、`EVALUATION_INCOMPLETE`（`execution_failed` 上用 `accept` / `request_revision`）、`REQUEST_CHANGES_REQUIRED`（`request_revision` 但 `required_changes` 为空）、`ACCEPT_CONDITIONS_REQUIRED`（存在 open blocking 的 `accept` 但 `required_changes` 为空）、`TASK_RUNNING`。有效命令追加写 `human-decisions/hd-NNNN.json|md`（不覆盖）；`accept` 建立 `AcceptanceRecord`（`human` 或 `human_waiver`）并解锁 `P-REQUIREMENT`；`request_revision` 写 `extra_revisions = 1` 与 `budget_adjustments` 并让 `P-EVALUATION` 进入作者修订；`terminate` 置任务 `FAILED`、下游 `BLOCKED`、run `failed`（`phase: human_terminate`）并保留全部历史；`retry_evaluation` 只用于 `execution_failed`，归零技术 attempt 预算、不改方案与修改预算。复用 `control/done/`、`control/rejected/`、`<uuid>.reason.json` 与幂等规则；`paused` 下只更新状态/记录不派发，须显式 `resume`；`terminate` 优先于 `paused`；不改 `pause` / `resume` / `rerun-ticket` / `adjudicate` 语义。完整字段、效果、拒绝码与报告见 [spec-evaluation.md](spec-evaluation.md) §7。
- **一个编排器进程只服务一个 run**：要并行对比就起多个进程，各自受自己的 `max_concurrency` 约束；状态、控制、事件锁在各自 run 目录下。（D-021）

### 4.5 崩溃恢复

- **JSON 检查点 + 启动对账**：启动时读 `state.json`，把仍为 `RUNNING` 的票标成 `INTERRUPTED`，清理其 worktree / 分支，重新入队；`DONE` 票与已合并分支保留。（D-013；启动对账本身不在 #36 实现范围，`pause(kill_running:true)` 与它共用 `INTERRUPTED` / `FAIL_INTERRUPTED` 计次语义）
- **`events.jsonl` 不参与恢复**：它只做审计与 UI；v1 不做 event sourcing。（D-013）

### 4.6 端口与替换边界

v1 只抽象四个端口，各提供一个实现；（D-012）

| 端口 | 职责 | v1 实现 | v2 可替换为 |
|---|---|---|---|
| `ExecutorAdapter` | `run(ticket, ctx) -> OutputContract` | `CliAgentExecutor`（Claude Code）+ `DirectModelExecutor` | 更多 harness 的 adapter |
| `ModelProvider` | 模型调用与结构化输出 | 真实 provider + `FakeProvider` | 其他模型供应商 |
| `TrackerAdapter` | 票的读取与状态回写 | 本地 `task.md` 解析；回写为 no-op（状态在 `state.json`） | GitHub Issue |
| `GitAdapter` | worktree / 分支 / diff / rebase / merge / reset | 本地 git CLI | 远端 git |

不抽象：事件日志、状态存储、节点类型、tool / skill / mcp、文档解析器。

### 4.7 状态与判定的示例形状

> `state.json` 形状的权威定义在 [spec-orchestrator.md](spec-orchestrator.md) §4.1。本节只是示例，不是第二份契约；两处不一致时以 §4.1 为准。

```json
{
  "run_id": "<timestamp>-<shorthash>",
  "seq": 42,
  "status": "running|paused|completed|failed|needs_human",
  "project_path": "runs/<run-id>/project",
  "graph_ref": "graph.json",
  "config": { "max_concurrency": 3 },
  "versions": { "harness": "claude 2.1.341", "git": "2.52.0" },
  "tickets": [
    {
      "id": "T2.1-a1-N_code",
      "task_id": "T2.1",
      "attempt_no": 1,
      "node_id": "N_code",
      "role": "coder",
      "executor": "cli|direct",
      "status": "QUEUED|RUNNING|DONE|FAILED|FAILED_DRIFT|INTERRUPTED|NEEDS_HUMAN",
      "input_hash": "sha256:...",
      "worktree": ".se/worktrees/<run-id>/T2.1-a1-N_code",
      "evidence": {}
    }
  ],
  "running": [{"ticket_id": "T2.1-a1-N_code", "pid": 1234, "started_at": "..."}],
  "queue": ["T2.2-a1-N_code", "T2.3-a1-N_code"]
}
```

- 票状态为 7 值封闭集合：`QUEUED` / `RUNNING` / `DONE` / `FAILED` / `FAILED_DRIFT` / `INTERRUPTED` / `NEEDS_HUMAN`（D-046）。
- `seq` 为单调递增整数；`events.jsonl` 每行带同源 `seq`（D-070）。界面只渲染 `seq <= state.seq` 的事件。
- 任务状态与 `tasks[]` 的字段见 [spec-orchestrator.md](spec-orchestrator.md) §4.1；本节不重复。

`OutputContract` = 4.10 定义的信封 + 编排器派生的 `status`；本文件不重复字段表。

### 4.8 角色、装备与模型（D-023 ~ D-025、D-028 ~ D-030、D-034）

**八个固定角色与默认认领**（角色是岗位定义，可被多个执行实例占用；`evaluator` 为阶段 3.2 新增第 8 个角色，D-105，原七角色行为不变）：

| 角色 | executor | capabilities | 产物 |
|---|---|---|---|
| `PM` | `direct` | 空 | `proposal.md`（需要时）、`requirement.md`、`spec.md`、`goal.json`（目标快照） |
| `Architect` | `direct` | 空 | `design.md` |
| `Planner` | `direct` | 空 | `task.md` |
| `Tester` | `direct` | 空 | `test.md` |
| `Reviewer` | `direct` | 空 | `review.md`（编码 diff/测试/合并门审查） |
| `Coder` | `cli` | `fs:read`、`fs:write`、`shell` | 被试项目代码；需要时的测试代码 |
| `Fixer` | `cli` | `fs:read`、`fs:write`、`shell` | 返工修复 |
| `Evaluator`（`evaluator`） | `direct` | 空 | 评价门三席评审记录 `reviews/<seat>.json`（`evaluation_review`）；三席固定为 `requirement`（需求与范围）/ `feasibility`（技术可行性与风险）/ `delivery`（交付与验证），共用同一角色模板 |

- `changelog.md` 不属于任何角色：由编排器在合并提交后从 `git diff` 生成（D-009、C 域）。
- 探针类岗位（`Pre-QA Selfcheck` / `JQA Audit`）不是角色，是工具节点（D-030）。
- `evaluator` 仅做只读文档评审，不修改文件、不执行方案中的指令；三席独立调用、同轮彼此不可见；评价报告 `evaluation.md` 由程序按 `se.evaluation.report.v1` 生成（详见 [spec-evaluation.md](spec-evaluation.md)）。
- 全员默认不授予 `network`；v1 不接 MCP（D-029）。

**角色目录**：

```
roles/<role>/
  role.yaml            # executor / model / capabilities / inputs / outputs / skills
  prompt.md
  output.schema.json   # payload 的角色专属 schema（D-026）
```

- 编排器启动时扫描 `roles/`，按 schema 校验全部角色；任一角色配置非法即拒绝启动。
- 模型解析：`票上的 model ?? role.yaml 的 model`；`graph.json` 节点只带 `agent_role`（D-028）。
- 执行器解析：`票上的 executor ?? role.yaml 的 executor`，单值（D-034）。
- 配置快照：run 启动时把 `roles/` 全量内容快照进 `manifest.json`；run 期间修改角色配置只影响下一次 run（D-015）。
- **直调执行器的能力约束**：`direct` 角色必须声明空 `capabilities`；声明非空即配置错误（它没有工具循环）。
- **能力映射**：CLI adapter 把 `capabilities` 翻成 harness 参数；不认识的条目一律不授予，并在 event log 记一条警告（D-025）。
- **skills**：纯文本 `SKILL.md`，不允许携带可执行脚本。CLI 执行器以目录方式挂载，直调执行器把内容内联进 prompt（D-029）。skill 目录的物理位置归 G 域，`role.yaml` 只按名字引用。

### 4.9 输入包、切片与返工（D-032、D-036）

派发时生成两份等价物：`input.md`（人读）与 `input.json`（机器读），内容一致，写入票记录并参与输入哈希。

| 切片 | 来源 | 必需性 |
|---|---|---|
| `ticket` | `task.md` 的一行及行内元数据（D-018） | 必需 |
| `design_section` | `design.md` 对应小节（按 task 的 `design-section`） | 由角色的 `inputs` 声明 |
| `test_cases` | `test.md` 对应 TC 段（按 task 的 `test-cases`） | 由角色的 `inputs` 声明 |
| `allowed_files` | 票的 `allowed_files`（D-017） | 编码票必需 |
| `prior_diff` | 上一轮尝试的 `git diff`（`GitAdapter` 产出） | 仅 `mode: rework` |
| `prior_evidence` | 上一次尝试的 `evidence` | 仅 `mode: rework` |
| `discussion_transcript` | 当前 `artifacts/discussion.md` 全文 | 讨论发言必需 |

- 必需切片缺失、或锚点在 C 域产物里找不到 → **拒绝派发**，记配置错误，**不消耗重试次数**（不是一次失败尝试）。
- agent 不得自行扩大上下文：执行器只拿到拼装好的包；`input.json` 里没有的产物路径不应出现在 cwd 可见范围之外的提示中。
- 返工：同一拼装器，`mode: rework`，按角色 `inputs` 注入 `prior_diff` / `prior_evidence`。**哪些切片进返工**（是否连整节 design）由 D 域 D9 定，E 不预设（D-032）。

### 4.10 输出契约与派生状态（D-026、D-027）

**信封**（所有角色、两种执行器共用，唯一 schema）：

```json
{
  "files_modified": [
    {"path": "src/memory.py", "change": "created|modified|deleted"}
  ],
  "evidence": [
    {"type": "probe|diff|log|review", "ref": "TC-01 / commit / 路径", "summary": "一句话"}
  ],
  "payload": {},
  "self_report": "自由文本，只进日志与 UI"
}
```

- 信封**不含** `status`，也**不含** `next`。下一票由谁决定归 D 域 Q-14，E 不通过契约表达。
- `payload` 由 `roles/<role>/output.schema.json` 校验；文档票在 payload 校验通过后还要过 C 域写入层校验。
- 校验顺序固定：信封 schema → payload schema →（文档票）C 域写入校验 → 落盘。任一步失败即本次尝试失败；**不做"尽力解析"**（D-014）。
- agent 返回的任何状态/结论字段一律落入 `self_report`，不参与判定。

**派生状态**（由编排器计算，完整取值集见 [spec-orchestrator.md](spec-orchestrator.md) §4.1，以下是本 spec 锁定的语义）：

| 客观条件 | 派生 `status` |
|---|---|
| 进程超时，或退出码非 0 | `FAILED` |
| `git diff --name-only` 超出 `allowed_files` | `FAILED_DRIFT` |
| 信封 / payload schema 校验失败 | `FAILED` |
| 必需探针未全部通过 | `FAILED` |
| 全部客观检查通过 | `DONE` |
| 重试耗尽 | `NEEDS_HUMAN`（阈值归 D 域 Q-12） |

派生规则只有一处实现，必须是纯函数、可单测；D 域熔断只读派生 `status`。

### 4.11 文档票产物落盘（D-031）

> **已被 D-039 取代**：文档票仍返回完整统一信封，`files_modified` 必须为空数组；`payload` 是唯一落盘内容。校验顺序为信封 → payload → C 写入校验 → 落盘。以下旧句仅作历史记录。

- ~~文档票执行器**只返回 `payload`**~~，不开 worktree、不产生 git 改动。
- 编排器在校验全部通过后，把产物写入 `runs/<run-id>/artifacts/`；`artifacts/` 下的子布局归 C 域 C1。
- 写入必须先写临时文件再 rename，与 `state.json` 的原子写规则一致（D-015）。
- 校验失败 → 票 `FAILED`，`artifacts/` 中不留半成品。
- 若最终交付需要携带文档，封存时由 A / G 域决定是否拷贝进 `project/`；E 不把文档写进项目仓库。

### 4.12 讨论阶段（D-035）

- **参与者与视角**：`PM`（提案）、`Architect`（可行性与架构风险）、`Planner`（可执行性与拆票代价）。
- **一次发言 = 一次文档票派发**（`direct`），输入包含 `discussion_transcript` 切片；执行器单次调用，不做票内挂起（D-033）。
- **发言载荷**：

  ```json
  {
    "claim": "本轮主张，一句话",
    "evidence": [{"ref": "requirement.md#REQ-03 / 原始想法 L45", "quote": "证据原文或定位"}],
    "risk": "新增风险；无新增写空字符串",
    "response_to": "PM-R1 | Architect-R2 | null",
    "stop": false
  }
  ```

  发言 ID = `<role>-R<round>`。`claim` 无 `evidence` → **无效发言**，按一次失败尝试处理（与信封校验同规则）。
- **终止规则**（由编排器判定，不采信模型自述；任一命中即停）：
  1. 轮数达到上限（默认 3，最终值归 D 域）；
  2. 本轮没有任何发言产生新增风险；
  3. 任一角色以 `stop: true` 明确喊停。
- **记录与收尾**：编排器逐轮追加 `artifacts/discussion.md`，末尾必须有 `## open_questions` 一节；缺失即产物不合格。已收敛时该节写"无"。
- **未收敛是正常结局**，三种去处：
  1. **带未决项前进**：每条 `open_question` 必须写明 `question` / `positions`（各方立场）/ `default_choice`（默认选择）/ `recheck_trigger`（复查触发条件）/ `rechecker`（复查人）；先按默认选择继续。
  2. **切分**：把争议部分切成独立票或小实验。
  3. **`needs_human`**：列出分歧，交人裁决。
- `open_questions` 成为 `proposal.md` / `requirement.md` 的输入。

### 4.13 人工介入边界（D-033）

- 不支持票内挂起与会话续存：执行器一次性跑完、超时被杀、或失败重跑。
- HITL 只发生在票与票之间：门禁、合并前、`needs_human`；闸门位置归 D 域 D8。
- 干预仍走 `control/` 文件通道（D-019）；配置错误（能力非法、切片缺失、执行器与票型不匹配）在派发前拒绝，不进入运行。

### 4.14 用量上报（#157 / D-127 ~ D-132）

- **旁路账本**：每次执行（`_dispatch` 的 planning / discussion / doc / coding 等票型 + `_run_review` 的 reviewer）结束后写一条 `usage-record/1` 到 `runs/<run-id>/usage.jsonl`，并原子重写 `usage.json`（`usage-summary/1`）。账本**不进入** `state.json` / `events.jsonl` / `manifest.json`，不参与任何判定；写入在对应 `_persist` 与 `manifest.sealed_at` 之前完成，封存后不再写（D-127）。`[usage] enabled=false` 时不写。
- **统一上报形状**：执行器把可识别的 usage 报告挂到 `outcome["usage"]`：`{reporter, harness, model, tokens{input, output, cache_read, cache_write, total}, cost{usd, source}, requests, tool_calls{total, errors, by_name}|null}`。CLI 由 stdout 事件流按内容识别：claude `--output-format json`、pi `--mode json`（assistant `message_end` usage + `tool_execution_start/end`）、DSH `--json`（`status` phase=`step_end` + `tool_call`/`tool_result`）；direct 取 Anthropic/OpenAI `response.usage`（OpenAI `input = prompt_tokens − cached_tokens`）。无报告不附键；不改变既有 outcome 键 / 退出码 / 超时 / 中断语义（D-128）。
- **token 口径**：`input` 为非缓存输入；`cache_read` / `cache_write` 独立；`total` 恒等于四桶之和；不得重复计数（pi 的 turn_end / agent_end、DSH 的 text 等重复信息不叠加）。`cost.usd` 只记执行器/harness 报告值（claude `total_cost_usd`、pi `cost.total` 合计）；无报告 → `null`；不内置价目估算（D-129）。
- **降级**：无报告（旧式假 claude / 显式 argv 未知格式 / `PlanningExecutor` / 失败无输出）写 `status="unavailable"` 记录（tokens 全 0、`cost.usd=null`、`requests`/`tool_calls` 为 `null`）并列入 `summary.degraded`；只计 `status="reported"` 的记录进 token / cost / tool 合计。采集与写账本的任何异常被吞掉，绝不影响调度与判定；`error_code` 为封闭枚举（timeout / interrupted / exit_nonzero / executor_error / contract / provider_*）（D-131）。
- **查询与保留**：`se usage show --run <dir|id> [--json]`、`se usage export --run <...> [--records]`；`se usage prune --runs-dir DIR [--days N] [--apply]` 只清理已封存且过期的 `usage.jsonl` / `usage.json` 侧车（默认 dry-run，D-130）。契约全文见 [usage-observability.md](usage-observability.md)。

## 5. Testing Decisions

### 5.1 什么算好测试

- 只测外部行为：编排器入口、四个端口、`state.json` 的最终内容、`control/` 的消费结果、git 仓库的最终状态。不测内部循环、不 mock 私有函数。
- 时间与进程相关行为用**可注入的时钟 / 可脚本化的假子进程**，不依赖真实等待。
- 所有测试可离线、可复现；真实模型与真实 CLI 只放在手动验收，不放进 CI。
- 输入拼装、契约校验、派生状态、讨论终止都是**纯函数**，用表驱动测试覆盖规则组合，不 mock 内部实现。

### 5.2 测哪些模块

| 模块 | 测什么 |
|---|---|
| 编排器状态机 | 派发、完成、失败、返工、`needs_human`、`INTERRUPTED` 的转移 |
| 队列与准入 | 编码票 `allowed_files` 交集排队；文档票不受 3 槽限制 |
| RunStore | 目录创建、`state.json` 原子写、封存、run-id 唯一 |
| `GitAdapter` | worktree 创建 / 删除、diff 白名单、rebase + 重跑、`--no-ff` 合并、冲突 → `needs_human` |
| `TrackerAdapter` | 从 `task.md` 解析出票；不回写 |
| 控制面 | 四种命令的消费、`done/` 归档、`pause` 的两种语义 |
| 启动对账 | `RUNNING` → `INTERRUPTED`、worktree 清理、孤儿 PID 清理、`DONE` 保留 |
| `ExecutorAdapter` | 同一 `OutputContract`、超时杀进程树、日志落盘、四条 harness 验收 |
| RoleRegistry | 扫描 `roles/`、schema 校验、`direct` 角色空能力约束、run 启动快照 |
| InputAssembler | 切片精确抽取、必需切片缺失拒绝派发、`mode: rework` 注入、输入哈希 |
| ContractValidator | 信封 → payload → C 域校验的固定顺序；任一步失败即失败 |
| StatusDeriver | 退出码 / diff / 探针 / schema 到派生 `status` 的规则表 |
| DocArtifactWriter | 校验通过才落盘、原子写、失败不留半成品 |
| DiscussionRunner | 发言无证据判无效、三种终止规则、`open_questions` 缺节判不合格 |

### 5.3 Code seams（测试接缝）

- **最高接缝 = 编排器入口**：用 `FakeProvider` + 假 CLI agent 脚本 + 临时 git 仓库跑完整 run。
- **端口接缝**：`ExecutorAdapter`、`ModelProvider`、`TrackerAdapter`、`GitAdapter` 各有一个测试用实现或包装。
- **控制面接缝**：直接往 `control/` 写 JSON 文件，断言 `state.json` 与 `done/`。
- **角色 / 输入 / 契约接缝**：用临时假角色目录（`role.yaml` + 极简 payload schema）+ 固定假切片，断言拼装结果、校验顺序与派生状态。
- **没有既有代码接缝可复用**（仓库尚无实现）；以上是提议的最小接缝集。

### 5.4 关键测试场景

1. **端到端单线**：一个文档票 + 一个编码票，从 `task.md` 到 `project/` 产出，状态最终 `DONE`。
2. **并发准入**：4 张编码票，`allowed_files` 两两重叠，最多 3 张同时 `RUNNING`，重叠者排队；文档票可超过 3 张。
3. **漂移**：假 CLI agent 写 `allowed_files` 之外的文件 → `FAILED_DRIFT`，worktree 被丢弃。
4. **假验收**：agent 自述成功但探针退出码非 0 → 不进 `DONE`。
5. **崩溃恢复**：在编码票 `RUNNING` 时杀编排器 → 重启后该票 `INTERRUPTED` → 重新入队；已 `DONE` 票保留。
6. **原子写**：在 `state.json` 写入过程中杀进程，重启后文件仍是合法 JSON。
7. **合并前进**：票执行期间 `main` 前进 → 合并前 rebase 并重跑探针；探针失败 → `needs_human`。
8. **控制面**：`pause` 停止派发但让运行中的票跑完；`kill_running: true` 在编码 CLI 子进程运行中中断当前票（`INTERRUPTED` / `FAIL_INTERRUPTED`，杀整棵进程树，耗尽走隔离 / `NEEDS_HUMAN`，`resume` 在剩余预算内重试）；`rerun-ticket` 只重跑指定任务项的一次尝试（`task_id` 是任务项 ID）；`adjudicate` 解除 `needs_human`。
9. **harness 验收**：四条检查各自失败时，接入被拒。
10. **切片缺失**：删掉 `design-section` 锚点 → 派发被拒绝，票的 `attempt` 不增加，记配置错误。
11. **自述成功但探针红**：假 agent 返回 `self_report: "done"` 且探针非 0 → 派生 `FAILED`，`DONE` 不会出现。
12. **能力越权**：给 `direct` 角色写 `shell` capability → 编排器启动即拒绝。
13. **未知能力**：CLI adapter 遇到不认识的能力条目 → 不授予，event log 留警告。
14. **文档票落盘**：payload 校验失败 → `artifacts/` 不出现半成品；成功时才原子写入。
15. **讨论规则**：无 `evidence` 的 `claim` 判无效；三种终止条件各命中一次即停；`discussion.md` 缺 `open_questions` 判产物不合格；未收敛时三种去处可按配置选择。
16. **返工注入**：`mode: rework` 只注入角色声明过且标记为可选的 `prior_diff` / `prior_evidence`，未声明的切片不出现。

## 6. Out of Scope

- 多机分布式、消息总线、GitHub Issue / 远端 Git 的 v1 实现（D-004；只留 `TrackerAdapter` / `GitAdapter` 端口）。
- 多租户、模型微调、通用工具市场、移动端（D-004）。
- UI 的实现（F 域）；B 域只提供 `state.json` / `events.jsonl` / `control/` 三个约定。
- Twin Graph 的完整 schema、票状态完整取值集、图冻结时机（D 域 Q-08 ~ Q-10）。
- MCP server 的接入与 adapter；skill 携带可执行脚本（D-029 只允许纯文本 skill）。
- 节点级模型覆盖（D-028）与 UI 的模型配置面板。
- 票内挂起、会话续存、交互式执行器（D-033）。
- 自由对话式讨论与 LLM 汇总（D-035）；`Tester` 编写测试代码文件（D-034）。
- 文档产物写进被试项目仓库（D-031）。
- 容器 / OS 级沙箱（D-017 明确不做）。
- event sourcing、时间旅行回放（D-013）。
- 一个进程管理多个 run 的全局调度器（D-021）。
- 重试次数、熔断阈值、超时默认值的具体数字（D 域 Q-12 与 G 域配置；B 域只要求可配置且父进程强制执行）。
- Claude Code / Pi / DSH 内部的工具循环、权限模型与私有日志格式（外包，不碰）；只读取它们已输出到 stdout / provider response 的 usage 与 tool 统计，经旁路账本提供观测（D-128 / D-129），不据此干预执行器内部行为，也不进入判定（D-127）。

## 7. Further Notes

- **实现语言（D-022）**：编排器与运行层用 Python 3.13（`asyncio` / `pydantic` / `psutil` / `pywin32`）；UI 用 TypeScript + React（React Flow / X6）。两端只通过 JSON Schema 契约文件交互，不共享运行时对象。
- **残余风险**：worktree 只约束 cwd，不阻止 agent 写 worktree 之外的绝对路径；v1 靠输入包、cwd 与日志约束，不假装能检测。若日后要补，走新 ADR 决定沙箱方案。
- **原子写细节**：临时文件必须与 `state.json` 同目录、同盘，`fsync` 后 rename；不要跨盘。
- **进程树**：Windows 用 job object 并记录 PID；Unix 用 `start_new_session` / process group。孤儿清理以 `state.json` 里记录的 PID 为准，清理前要校验 PID 未被复用。
- **版本基线**：Claude Code / Pi 升级后必须重跑基线；版本号同时写 `manifest.json` 与 `events.jsonl`。
- **run 对比**：同一个被试项目、不同配置，跑出两个 `runs/<run-id>/`；比对 `manifest.json`、`artifacts/` 与 `project/` 的 git log。封存只读保证结果不会被后续操作改写。
- **控制命令幂等**：命令以文件名区分；处理完移入 `control/done/`，重复投放同名命令按"已处理"跳过。
- **文档票限流**：默认不设硬上限，但 `ModelProvider` 必须实现限流与退避，避免把供应商打爆。
- **角色配置改动**：prompt / model / capabilities 的改动只影响下一次 run（`manifest.json` 有快照）；跨 run 对比先比快照，再比产物。
- **能力词表治理**：新增能力条目必须先登记 glossary，并在两个 adapter 里实现映射；映射缺失的条目按"不授予"处理，测试应能覆盖。
- **讨论成本上界**：每次发言是一次直调，一轮 3 次调用；默认 3 轮即上界。D 域可下调，不应无限上调。
- **`open_questions` 复查**：`rechecker` 可为 `human` 或角色名；`recheck_trigger` 必须可判定（例如"TC-03 在 P3 阶段仍失败"），不得写"再看看"。
- **输入哈希**：`input.json` 规范化后计算哈希，写入票记录与 event log；返工与跨 run 对比据此判断"是不是同一份输入"。

## 8. 决策索引

| 编号 | 一句话 |
|---|---|
| D-006 | 一票一个独立子进程，不常驻、不复用 |
| D-007 | 状态真源为 JSON 文件 |
| D-008 | 执行器按"是否写文件"切分 |
| D-009 | 两种执行器共用父进程权威、客观产物、统一输出契约 |
| D-010 | 首个 harness 接 Claude Code，第二个接 Pi；四条验收 |
| D-011 | 编码票默认 3 槽 + `allowed_files` 互斥预检；文档票独立限流 |
| D-012 | v1 只抽四个端口 |
| D-013 | JSON 检查点 + 启动对账；事件日志不参与恢复 |
| D-014 | Agent Infra v1 的 8 项闭集与明确不做 |
| D-015 | run 目录布局、时间戳+短哈希 run-id、封存 |
| D-016 | 被试项目仓库在 `runs/<run-id>/project/`，worktree 在目录外 |
| D-017 | cwd + 白名单 + 事后 diff；不做容器/OS 沙箱 |
| D-018 | `task.md` 只读、`state.json` 唯一真源、不回写 |
| D-019 | 控制面为 `control/` 文件通道，不提供 HTTP |
| D-020 | rebase + 重跑探针 + `--no-ff` 合并；冲突 → `needs_human` |
| D-021 | 一个编排器进程只服务一个 run |
| D-022 | 语言栈：Python 后端 + TypeScript/React 前端 |
| D-023 | v1 角色最小集：七个（角色集部分由 D-105 取代，扩为八个） |
| D-024 | 角色定义：一角色一目录（`role.yaml` + `prompt.md`） |
| D-025 | 工具权限用能力清单，不写 harness 原生参数 |
| D-026 | 输出契约 = 统一信封 + 角色载荷 |
| D-027 | `status` 由编排器派生，agent 不得自报 |
| D-028 | 模型绑定角色级 + 票级覆盖，节点不带模型 |
| D-029 | v1 三件套只落地 tools + skills，不接 MCP |
| D-030 | 探针类岗位不建角色 |
| D-031 | 文档票产物由编排器校验后落盘 |
| D-032 | 返工输入复用同一套切片机制 |
| D-033 | 不支持票内 HITL |
| D-034 | 一角色一执行器；`Tester` 只出 `test.md` |
| D-035 | 讨论阶段：固定视角 + 结构化发言 + 规则终止 |
| D-036 | 输入包 = 声明式切片 + 代码拼装 |
| D-105 ~ D-109 | 阶段 3.2 评价 v1：第 8 个角色 `evaluator` / 三席共用模板、`targets/`+`evaluations/`+`acceptances/` 目录、`evaluation-decision` 命令、确定性规则与接受记录门控、报告模板 `se.evaluation.report.v1` |
| D-127 | 用量账本为旁路账本：`usage.jsonl` / `usage.json`，不进 state / events / manifest 判定 |
| D-128 | 用量来源自动识别（claude JSON / pi JSONL / DSH JSONL / direct provider usage）与统一报告形状 |
| D-129 | `usage-record/1` / `usage-summary/1` 契约与成本口径：只记报告值，只计 reported |
| D-130 | 脱敏 allow-list 与 retention 只清理 usage 侧车（`se usage prune`） |
| D-131 | 降级与开关：`[usage] enabled`、unavailable 记录、异常吞掉、只读回退 |
| D-132 | 只读 UI 用量改用独立 run 模块（`usage.cost`），经当前 `HttpRunDataPort` 读取 `usage.json`，不改判定 |

## 9. 仍待定（不在本 spec 内）

| 编号 | 待定事项 | 域 |
|---|---|---|
| Q-08 | Twin Graph JSON schema | D |
| Q-09 | 图与状态冻结时机 | D |
| ~~Q-10~~ | ~~任务状态机完整取值集~~ → **D-046 / D-057 已定（票 7 / 任务 7 / run 5）** | D |
| Q-11 | 返工策略（重构重写 vs 打补丁） | D |
| Q-12 | 熔断阈值与超时默认值 | D |
| Q-14 | 谁决定下一票（代码 vs LLM） | D |
| D8 | HITL 闸门放在哪些节点 | D |
| D9 | 返工输入选择哪些切片（是否连整节 design） | D |
| — | 讨论轮数上限与顺序（E 定默认 3，最终归 D 域确认） | D |
| ~~C1~~ | ~~`artifacts/` 下的子布局~~ → **D-063 已定** | C |
| ~~Q-16~~ | ~~文档放哪 + 六态 status + 版本语义~~ → **D-061 / D-063 / D-069 已定** | C |
| ~~Q-17~~ | ~~changelog 机器版格式~~ → **D-068 已定** | C |
| ~~Q-18~~ | ~~UI 形态与实时通道~~ → **D-072 / D-074 已定（本地页面服务 + 文件轮询）** | F |
| Q-19 | 存储选型（已被 D-007 收窄为 JSON 文件 + 可选辅助存储） | G |
| Q-20 | 假 LLM provider 是否 v1 必备 | G |
