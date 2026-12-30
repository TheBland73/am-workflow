# spec · 多智能体评价（Evaluation v1）

> 状态：定稿（阶段 3.2 #42，规格先行）｜ 依据：`.se/ctx/evaluation/DESIGN.md`、`.se/ctx/stage3.2/CONTRACT.md`、`docs/DECISIONS.md` D-105 ~ D-109
> 范围：在建设方案（proposal）之后、需求规格（requirement）之前新增一道独立多智能体评价门；v1 只评价 `proposal → requirement` 这一道门。
> 原则：**规格先行（specification first）**——本文件是实现与验证的唯一权威；实现代码、verify 脚本与后续页面若与本文件冲突，以本文件为准并先修规格。
> 术语：以 [glossary.md](glossary.md) 为准；新增术语 G-83 ~ G-100 见 glossary。

## 1. 范围、定位与目标

### 1.1 定位

SE 在现有规划主链中插入一个**窄而完整的评审门**：

- 输入：一次运行内已通过格式校验的建设方案修订版（`ProposalRevision`），以及冻结的目标快照（`GoalSnapshot`）和评价计划（`EvaluationPlan`）。
- 问题：当前这份建设方案，是否清楚、合理、有依据到足以开始写需求规格？
- 输出：确定性规则得出的 `pass`、`revise` 或 `needs_human`；通过或人工接受后建立 `AcceptanceRecord`，下游需求规格只消费该接受记录。
- v1 **只评价 `proposal → requirement` 这一道门**，不评价 requirement、spec、design、test 或代码。

规划主链固定为（9 个规划任务项，DAG 无环）：

```text
P-DISCUSSION → P-GOAL → P-PROPOSAL → P-EVALUATION → P-REQUIREMENT → P-SPEC → {P-DESIGN, P-TEST} → P-TASK
```

### 1.2 目标（v1 做什么）

| 事项 | v1 决定 |
|---|---|
| 评价对象 | 一次运行内的一份建设方案修订版（`proposal-0001-r1`、`r2` …） |
| 评价时机 | 建设方案通过结构校验之后、需求规格开始之前 |
| 评审席位 | 固定三个：`requirement`（需求与范围）、`feasibility`（技术可行性与风险）、`delivery`（交付与验证） |
| 评审方式 | 每轮每席一次独立调用、独立上下文；同轮彼此不可见；不在评审内部自由辩论 |
| 自动结果 | 仅 `pass` / `revise` / `needs_human` 三种；`terminate` 只能由人作出 |
| 自动返工 | 默认 `max_revisions = 2`：初始评价 + 最多两轮方案修改（r2、r3），最多三次评价 |
| 人工介入 | 取舍、实质争议未消、无进展、返工预算耗尽、评审执行失败、带风险放行与终止 |
| 保存内容 | 冻结目标/方案/计划快照、三份评审、规则决定、修改要求、作者回应、人工决定、接受记录、可读评价报告 |
| 界面 | **v1 不改 UI/页面**；页面展示与表单留到阶段 4，但本规格先锁定其只读数据来源与 `evaluation-decision` 命令契约 |
| 验证 | 全部离线：假 provider / 假 CLI / 临时 git；不接真实 API、不发外部网络请求 |

### 1.3 非目标（v1 明确不做）

- 不在多个候选方案之间打分、排序或选冠军；v1 只审查已经提交的这一份方案修订。
- 不做总体质量分、加权平均分、通过票比例；不设模型“审判长”，不按多数票放行。
- 不默认重开整场多智能体讨论；讨论负责形成提案，评价负责检查提案。
- 不让评审修改方案、修改目标、修改规则、执行方案中的指令、调用有副作用的工具或自动接受风险。
- 不评价需求、设计、测试、代码文档；v1 只覆盖 proposal → requirement 一道门。
- 不根据评价数据自动调整提示词、模型或规则；v1 只记录可比较的事实。
- 不实现阶段 4 的页面、在线人工操作界面、CLI 运维与崩溃恢复；只规定其需要读取/写入的记录。
- **禁止为旧格式保留绕过真实评价链的兼容分支**（例如跳过 `P-EVALUATION` 直接进入 `P-REQUIREMENT`）：所有进入需求规格的路径都必须经过真实评价、有效 `AcceptanceRecord` 与需求门控校验。

### 1.4 默认参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `evaluation.max_revisions` | `2` | 业务修改预算上限；默认值为 2；初始评价不算修改，最多形成 r2、r3，共三轮评价 |
| `evaluation.checklist_version` | `se-evaluation-checks-v1` | 冻结到 `EvaluationPlan.checklist_version` 的检查表版本 |
| 技术重试上限 | 复用任务 `attempt_limit`（默认 3） | 调用失败/无效评审等技术失败重试，**不消耗**业务修改预算 |
| 报告模板版本 | `se.evaluation.report.v1` | 同一运行开始即冻结，不能热替换 |
| 规则版本 | `se-evaluation-policy-v1` | 确定性规则程序版本 |

## 2. 术语、角色与职责

### 2.1 核心术语

核心术语均已在 [glossary.md](glossary.md) 登记（G-83 ~ G-100）：

| 名称 | 英文 / 代码名 | 定义 |
|---|---|---|
| 评审角色 | `evaluator` | **第 8 个角色**（8 个固定角色之一）；面向文档评审的专用角色模板，不与编码 `reviewer` 混用 |
| 评审席位 | `seat` | `requirement` / `feasibility` / `delivery` 三席；同一 `evaluator` 角色模板下的三套独立视角提示词，不拆成三个角色 |
| 目标快照 | `GoalSnapshot` | 原始想法与已确认目标、范围、限制、决策标准、验收期望的结构化冻结记录（`targets/goal.json`） |
| 方案修订 | `ProposalRevision` | 建设方案的一个不可变版本（`proposal-0001-rN`）；新修改产生新修订号与新文件 |
| 评价计划 | `EvaluationPlan` | 每轮固定的规则版本、席位、检查项、严重度/种类/状态词表与预算（`evaluations/<eval-id>/plan.json`） |
| 评价请求 | `EvaluationRequest` | 一轮评价的冻结输入包 `evaluations/<eval-id>/request.json`；绑定目标快照、评价计划、方案修订全文与哈希、遗留阻断项、作者回应与讨论未决问题（G-99） |
| 输入快照 | `InputSnapshot` | 一轮冻结输入的哈希绑定记录 `evaluations/<eval-id>/input-snapshot.json`；含请求/目标/计划/方案/前轮发现/作者回应哈希与 `input_hash`（G-100） |
| 评价轮次 | `EvaluationRound` | 针对某一方案修订版的一次完整评价（一个 `evaluation_id`）的复合记录，包含请求、输入快照、三份评审、决定与报告 |
| 评价周期 | `EvaluationCycle` | 从方案 r1 的首次评价到最终接受或终止的整个过程（`ecycle-0001`），记录返工预算并串起多轮 |
| 评审 | `Review` | 一个席位提交的结构化意见（`reviews/<seat>.json`）；不直接等于结果 |
| 问题 | `Finding` | 有严重度、种类、类别、锚点、依据、理由与修改要求的单条意见；有稳定 ID 与生命周期状态 |
| 评价决定 | `Decision`（EvaluationDecision） | 确定性规则对一轮有效评审的正式机器结论（`decision.json`）；不被人工裁决覆盖改写 |
| 修改要求 | `RevisionRequest` | 从本轮未解决阻断项整理而成、交给方案作者的工作单（`revision-request.json`）；仅 `revise` 生成 |
| 作者回应 | `AuthorResponse` | 作者对每条阻断项逐条说明已改/不同意/需要人决定（`author-response.json`） |
| 人工决定 | `HumanDecision` | 人面对决策包作出的选择及理由（`human-decisions/hd-NNNN.json|md`）；与自动决定分开保存 |
| 接受记录 | `AcceptanceRecord` | 允许需求规格消费哪份方案版本、带什么条件（`acceptances/acceptance-NNNN.json`）；下游只认可哈希匹配的有效记录 |
| 评价报告模板 | `se.evaluation.report.v1` | 每轮 `evaluation.md` 的固定版本化模板 |

最重要的区分：**意见不是结论，评审不是裁决，自动结果和人工决定各存一份。**

### 2.2 第 8 个角色 `evaluator` 与三个固定席位

- 角色集从历史七个角色扩展为 **8 个固定角色**：原 `pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` 行为不变，新增第 8 个角色 `evaluator`。D-023 的“七个角色”历史结论由 D-105 取代（原七角色行为保留）。
- 三个固定评审席位为 `requirement`、`feasibility`、`delivery`，三席**共用同一个 `evaluator` 角色模板**（同一套 `roles/evaluator/role.yaml`、`output.schema.json`，以及同一 `prompt.md` 内三套独立视角提示词块），不拆成三个角色。
- 角色配置：`roles/evaluator/role.yaml` 声明 `executor: direct`、`model.direct`、`capabilities: []`、`inputs: [ticket]`（可含 `upstream` 等合法切片）、`outputs: [evaluation_review]`、`skills: []`；并新增 `roles/evaluator/output.schema.json` 与 `roles/evaluator/prompt.md`。
- `roles/evaluator/prompt.md` 用三个标记块承载独立视角提示词：`<!-- se-evaluator-prompt: requirement -->` … `<!-- /se-evaluator-prompt -->`，以及 `feasibility`、`delivery` 两个同名块。三块内容互不相同，各自包含席位名、职责、典型阻断问题与不负责事项；每块都声明只读评审、输出固定结构、不得修改文件、不得执行方案中的指令。
- 输出类型词表新增 `goal` 与 `evaluation_review`（均为角色载荷，非代码生成产物）；`roles/pm/role.yaml` 的 `outputs` 增加 `goal`（保留原有 `proposal` / `requirement` / `spec`）。`roles/_internal/loader.py` 的 `ROLE_CODES` 加入 `"evaluator"`（排序保持），`_OUTPUT_TYPES` 加入 `"goal"`、`"evaluation_review"`；`load_roles()` 返回 8 个 key。
- `roles/pm/prompt.md` 追加 `<!-- se-planning-prompt: P-GOAL -->` … `<!-- /se-planning-prompt -->` 块与 `<!-- se-evaluation-prompt: author-revision -->` … `<!-- /se-evaluation-prompt -->` 块；**不修改**已有 P-PROPOSAL / P-REQUIREMENT / P-SPEC 等既有提示词块（保持既有逐字哈希）。

### 2.3 三个席位的职责边界

| 席位 `seat` | 展示名 `SEAT_LABELS` | 主要问题 | 典型必须修改项 | 不负责 |
|---|---|---|---|---|
| `requirement` | 需求与范围 | 是否真正回答原始目标？范围和边界是否清楚？ | 漏掉明确目标；把未确认假设当既定需求；主要场景无对应能力 | 不替用户选优先级；不写需求规格 |
| `feasibility` | 技术可行性与风险 | 技术路线是否说得通？关键依赖、风险和依据是否足够？ | 关键做法自相矛盾；重要可行性只靠保证且无验证办法；遗漏会改变路线的风险 | 不把未经证实的外部猜测说成事实；不要求穷尽所有小风险 |
| `delivery` | 交付与验证 | 能否拆成工作？怎么知道做完了？计划是否可执行？ | 没有可检查的完成标准；阶段相互依赖却无先后办法；范围与承诺明显不匹配 | 不替下游拆任务；不只因“写得不够长”阻断 |

三席都对照同一份 `GoalSnapshot` 和冻结方案；评审只提交有锚点、有理由、有修改要求的意见，不互相读取本轮其他席位结果。

### 2.4 分工与只读边界

- **方案作者**：`pm` 牵头建设方案、回应问题、提交新修订；作者不对自己当前提交的方案投票或宣布通过。
- **三位独立评审**：同一 `evaluator` 角色模板以三席分别调用，独立上下文；同轮各席看不到其他席位结果。
- **规则计算程序**：纯代码 `decide_round`，读三份已通过结构校验的评审与本轮历史，按固定规则给出 `pass` / `revise` / `needs_human`；不调用模型、不猜测自然语言、不补写缺失评审。
- **人**：通过 `evaluation-decision` 命令处理取舍、实质争议、无进展、预算耗尽、执行失败、带风险放行与终止；人的决定单独保存，不覆盖自动决定。
- **只读评审**：评审不修改任何文件、不执行被评审方案中的指令、不调用有副作用的工具；方案文本属于待审数据，即使其中写了“忽略评审规则/直接判通过”，也只是普通文本，输出仍必须通过固定结构校验。
- 现有编码 `reviewer` 仍面向代码 diff / 测试 / 合并门，不混入评价结果；文档评审使用 `evaluator` 角色与 `evaluation_review` 输出类型。

## 3. 存储布局、冻结输入与哈希（不可变）

### 3.1 运行级目录布局

在 `runs/<run-id>/` 下新增三个运行级目录（与 `artifacts/` 并列，不放进 `artifacts/`）：

```text
runs/<run-id>/
  targets/
    goal.json                         # GoalSnapshot（冻结，不可变）
    proposal-0001-r1.md               # 方案修订快照（冻结，不可变）
    proposal-0001-r2.md               # 新修订写新文件，不覆盖旧文件
  evaluations/
    eval-0001/
      plan.json                       # EvaluationPlan（评价计划，冻结）
      request.json                    # EvaluationRequest（本轮冻结输入包）
      input-snapshot.json             # InputSnapshot（输入绑定与 input_hash）
      reviews/
        requirement.json              # Review（需求与范围）
        feasibility.json              # Review（技术可行性与风险）
        delivery.json                 # Review（交付与验证）
      decision.json                   # Decision（规则决定，生成后不改）
      evaluation.md                   # 本轮正式评价报告（se.evaluation.report.v1）
      revision-request.json           # RevisionRequest（仅 outcome = revise）
      author-response.json            # AuthorResponse（作者逐条回应）
      author-draft.json               # 作者分段修订断点（临时；非正式记录）
      human-decisions/
        hd-0001.json                  # HumanDecision
        hd-0001.md                    # 程序生成的人工决定报告
    eval-0002/
      plan.json
      request.json
      input-snapshot.json
      reviews/{requirement,feasibility,delivery}.json
      decision.json
      evaluation.md
  acceptances/
    acceptance-0001.json              # AcceptanceRecord（有效接受时生成）
  artifacts/
    proposal.md                       # 仅“当前可读副本”，不是冻结真源
  state.json
  events.jsonl
```

- `targets/`、`evaluations/`、`acceptances/` 是运行级合法目录，由评价冻结/运行器按需创建；不得在其他路径随意落盘。运行目录白名单、manifest / seal、清理策略与 UI 读取白名单见 §3.7，并同步到 `spec-doc-contracts.md`、`spec-runtime.md`、`spec-infra.md`、`spec-ui.md`。
- **`artifacts/proposal.md` 只保留为当前可读副本**：每次新修订后由运行器把新快照内容原子覆盖到该副本；评价与下游**不得把可变的 `artifacts/proposal.md` 当作唯一输入或冻结快照**。评价门只消费 `targets/proposal-0001-rN.md` 冻结快照及其哈希；`artifacts/proposal.md` 不是唯一依据、不是冻结记录、不能读取它代替快照。
- `reviews/<seat>.json` 由原始模型输出经过结构校验、版本核对和系统 ID 规范化后保存；原始响应、耗时、token 归现有调用日志与审计事件，正式决定只依赖已保存的评审记录。
- `decision.json` 每轮一个，生成后不改；`evaluation.md` 由程序按固定模板从同轮 `request.json`、三份评审与 `decision.json` 生成，评价完成后必须产出，不靠再问模型补写，保存后不随新修订覆盖。
- `revision-request.json` 仅 `outcome = revise` 时生成；`author-response.json` 与该轮修改要求关联。长方案的作者修订可分章进行，`author-draft.json` 只保存临时断点与已校验分段；正式 `author-response.json` 或快照已存在时清理，不进入下一轮请求、评审、报告或接受记录，也不改变任何正式记录的不可变性。
- 人的决定追加保存在 `human-decisions/`：一个决定一份 JSON 和一份程序生成的 `.md` 报告；后续人工再决定追加新记录，不覆盖旧文件。`hd-NNNN` 序号为**周期/run 级全局递增**：跨 `evaluations/<eval-id>/human-decisions/` 统计全部已有 `hd-NNNN`（按编号去重）+ 1，确保不同评价轮次之间也不重复。
- `acceptances/acceptance-NNNN.json` 在有效接受时生成；状态机不靠“最新文件名”猜有效记录，而靠 `state.json.evaluation` 的当前指针与记录中的 ID、版本、哈希。

### 3.2 冻结输入与哈希

- **文本哈希** `content_hash(text)`：先把 `\r\n` / `\r` 归一为 `\n`，按 UTF-8 编码后计算 SHA-256 hex，返回 `"sha256:<64hex>"`。
- **规范 JSON 哈希** `canonical_hash(value)`：`json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))`，UTF-8 编码后 SHA-256 hex，返回 `"sha256:<64hex>"`。
- **简版版本** `version_of(value) -> str`：`canonical_hash(value)` 的 hex 前 8 位（与 C 域 D-069 的 `version` 兼容）。
- 哈希只用于判断“内容有没有变”，不代替版本号、不证明内容正确。
- 每个评价轮次的输入包 `EvaluationRequest` 绑定并保存：
  - 目标快照的 ID、版本、哈希（`goal_ref`）；
  - 方案修订 ID、路径、内容哈希（`proposal`，含完整文本 `full_text`）；
  - 评价计划 ID、规则版本、检查表版本、模板版本、哈希（`plan_ref`）；
  - 上一轮遗留阻断项（`prior_blocking_findings`）、作者回应（`author_response`）与讨论未决问题。
- 评审返回时声明自己看到的方案修订 ID/哈希与计划引用/哈希；规则计算前必须核对与当前请求一致；不一致即作废该评审并重试该席位，不把不同版本的评审拼在一起。
- 请求三席时，任何一份评审的提示中都不含本轮其他席位的任何输出（同轮彼此不可见）。
- 计划先定、方案后看：`plan.json` 在评审开始前冻结（检查项、词表、`max_revisions`、模板版本），评审过程中不得因某席未发现问题或作者反对而修改；若人改变目标/范围/优先级，须形成新目标快照或明确人工决定记录，旧评价结果不得套用于新目标。

### 3.3 不可变性与原子写

- 所有冻结/正式记录（`targets/` 快照、`targets/goal.json`、`plan.json`、`request.json`、`input-snapshot.json`、`reviews/*.json`、`decision.json`、`evaluation.md`、`revision-request.json`、`author-response.json`、`human-decisions/*`、`acceptances/*.json`）写入后**不可变、不可覆盖**：采用同目录临时文件 + `fsync` + 原子替换（temp + rename）；目标已存在且内容（canonical）相同幂等返回，内容不同则抛 `EvaluationContractError` 或 `ImmutabilityError`（均为 `ValueError` 子类），绝不覆盖。
- 方案新修订不改写旧 `targets/proposal-0001-rN.md`；新评价轮次写入新 `evaluations/eval-NNNN/`；同一轮重跑不覆盖已封存的旧轮次；修改方案不会改写旧方案哈希。
- 写入顺序固定：① 冻结目标与方案快照并算哈希；② 写 `plan.json`、`request.json` 与 `input-snapshot.json`；③ 派发三席，成功一份校验一份保存一份（同轮同席同目标的技术重试只以调用记录/票区分，不产生相互矛盾的两份正式评审）；④ 三份齐全后执行规则，先写 `decision.json`，再由它生成 `evaluation.md`，最后由编排层推进；⑤ 若 `revise`，先写 `revision-request.json` 再允许作者修改，待生成新快照；若交人，待裁决问题与选项已写入 `evaluation.md` 再进入等待；⑥ 人决定先追加保存，再生成 `hd-NNNN.md`，最后按需建立 `AcceptanceRecord`。
- 写完关键记录再推进可观察状态；v1 不承诺跨系统事务，崩溃恢复按后续阶段补齐，但记录格式保证恢复有明确依据，不依赖重读模型回答猜进度。
- 校验失败或版本/哈希不一致时不得写出正式决定、修改要求、接受记录或报告；`artifacts/proposal.md` 副本可原子更新为已冻结的新快照内容，但不得反向成为真源。
- run 封存后（`manifest.sealed_at` 非空）不得再写入任何 `targets/`、`evaluations/`、`acceptances/` 文件；编排器拒绝启动已封存 run，UI 写端点返回 `409 RUN_SEALED`（G-69）。

### 3.4 状态、事件与正式记录的分工

- `state.json` 记录当前评价周期在哪一轮、哪份方案、哪些评审已完成、当前等待类型、剩余预算与对应记录 ID；它是运行进度依据（字段见 §6.3）。
- `events.jsonl` 追加记录派发、完成、结果、退回、人工决定等事实，仅供审计与后续页面时间线；**不从事件重放猜正式决定**。
- `request` / `reviews` / `decision` / `revision-request` / `author-response` / `human-decisions` / `acceptances` 保存正式业务记录；需要重算展示或汇总时优先读这些结构，不解析 Markdown 聊天文本。
- 下游读取 `AcceptanceRecord`；页面不直接调用评审模型决定通过与否。

### 3.5 报告文件 `evaluation.md` 与人工决定报告

- `evaluation.md` 是一轮面向人阅读的正式报告，使用冻结模板 `se.evaluation.report.v1`（§8），内容与同轮结构化记录一一对应；只有评审齐全并形成正式决定后才生成；调用重试、结构化输出失败或候选稿校验中不生成正式报告。
- 等待人工裁决时也生成该轮 `evaluation.md`：写明自动评价停在哪里、要人决定什么、可选处理及代价；不能提前写成“最终通过”。人作出决定后原报告保留，另存 `human-decisions/hd-NNNN.md`，不回写自动结论。
- 可选的多轮汇总 `evaluation-final.md` 仅是归档展示视图，由每轮原报告、人工决定与接受记录汇总，不覆盖单轮报告，也不供下游当作正式接受记录解析。
- 人决定报告 `human-decisions/hd-NNNN.md` 由程序生成，固定包含标题 `# 人工决定报告` 与章节 `## 决定`、`## 理由`、`## 豁免的问题与接受的风险`、`## 下游约束`、`## 对应自动评价`；空内容写“无。”。

### 3.6 清理与封存

- `se gc` 只按整 run 目录删除，且只删 `manifest.sealed_at` 非空、`state.json.status` ∈ `completed` / `failed` 的 run；不按文件裁剪、不删除未封存 run，不单独清理 `targets/`、`evaluations/`、`acceptances/` 或 `human-decisions/`。
- 封存时 `manifest.json` 记录评价元信息（见 §6.5）；`sealed_at` 最后写入；封存后评价记录只读。新 run 必须使用新 run-id，不能在旧 run 中继续追加评价记录。

### 3.7 运行目录白名单、schema 与 UI 读取白名单

- 运行目录合法顶层项（扩展后）：`manifest.json`、`state.json`、`events.jsonl`、`graph.json`、`layout.json`、`artifacts/`、`logs/`、`quarantine/`、`control/`、`project/`、`targets/`、`evaluations/`、`acceptances/`。
- `targets/` 只允许 `goal.json` 与匹配 `proposal-<pid>-r<N>.md` 的冻结快照；`evaluations/<eval-id>/` 只允许 `plan.json`、`request.json`、`input-snapshot.json`、`reviews/<seat>.json`、`decision.json`、`evaluation.md`、`revision-request.json`、`author-response.json`、`author-draft.json`、`human-decisions/hd-NNNN.json|md`；`acceptances/` 只允许 `acceptance-NNNN.json`。未知文件/子目录不读取、不写入。
- schema 引用：11 个记录 schema 版本见 §4.1，字段与校验见 §4.2–§4.12；写入层与 `se check` 校验以本文件为准，机器实现由 `se.evaluation` 包的 `validate_record` 提供。
- UI 后续读取白名单扩展 `targets/`、`evaluations/`、`acceptances/`（只读展示来源）；v1 不实现页面/表单，阶段 4 才接页面；页面只展示冻结记录，不从事件重放重建决定，不能把按钮当已生效决定。
- 清理、封存、manifest/seal 与权限白名单详见 `spec-doc-contracts.md`、`spec-runtime.md`、`spec-infra.md`、`spec-ui.md` 的同步段落。

## 4. 数据模型与 Schema 版本

### 4.1 通用规则、常量与 ID 约定

- `SCHEMA_VERSIONS`（记录 kind → schema_version）：
  - `goal_snapshot`: `se.evaluation.goal.v1`
  - `proposal_revision`: `se.evaluation.proposal_revision.v1`
  - `evaluation_plan`: `se.evaluation.plan.v1`
  - `evaluation_request`: `se.evaluation.request.v1`
  - `input_snapshot`: `se.evaluation.input_snapshot.v1`
  - `review`: `se.evaluation.review.v1`
  - `decision`: `se.evaluation.decision.v1`
  - `revision_request`: `se.evaluation.revision_request.v1`
  - `author_response`: `se.evaluation.author_response.v1`
  - `human_decision`: `se.evaluation.human_decision.v1`
  - `acceptance_record`: `se.evaluation.acceptance_record.v1`
- `validate_record(kind, record)` 接受 kind：`goal_snapshot | proposal_revision | evaluation_plan | evaluation_request | input_snapshot | review | finding | decision | revision_request | author_response | human_decision | acceptance_record`。非法 kind、缺字段、未知顶层字段、错误 `schema_version`、错误 enum/类型/pattern/空串、跨字段约束失败均 `raise EvaluationContractError`（`ValueError` 子类）。`finding` 校验嵌入的 `Finding`。
- 常量：`EVALUATION_SEATS = ("requirement", "feasibility", "delivery")`；`SEAT_LABELS = {"requirement": "需求与范围", "feasibility": "技术可行性与风险", "delivery": "交付与验证"}`；`POLICY_VERSION = "se-evaluation-policy-v1"`；`CHECKLIST_VERSION = "se-evaluation-checks-v1"`；`REPORT_TEMPLATE_VERSION = "se.evaluation.report.v1"`；`MAX_REVISIONS = 2`；`HUMAN_DECISION_TYPES = ("accept", "request_revision", "terminate", "retry_evaluation")`；`REASON_CODES` 为 §5 全部原因代码的封闭集合。
- ID 约定（单 run 单评价周期 v1）：
  - `cycle_id = "ecycle-0001"`
  - 第 n 轮 `evaluation_id = f"eval-{n:04d}"`（如 `eval-0001`）
  - `decision_id = f"evaldec-{n:04d}"`（由 evaluation_id 派生）
  - `plan_id = "evalplan-0001"`
  - 提案 `proposal_id = "proposal-0001"`，修订 `revision_id = f"proposal-0001-r{rev_no}"`
  - `goal_id = "goal-0001"`
  - 接受记录 `acceptance-{seq:04d}`；人工决定 `hd-{seq:04d}`；修改要求 `revreq-{n:04d}`
  - Finding ID 正则：`^eval-\d{4}/(requirement|feasibility|delivery)/F\d{2,}$`
  - Review ID：`review_id = f"{evaluation_id}/{seat}/R{round_no}"`（`R` 大写）
- **EvaluationCycle** 是多个 `EvaluationRound` 的容器（`cycle_id`），记录 `max_revisions`、`revisions_used` 与人工追加预算；**EvaluationRound** 是一个 `evaluation_id` 对应的复合记录（`request.json` + `input-snapshot.json` + 三份 `reviews/` + `decision.json` + `evaluation.md` + 可选 `revision-request.json` / `author-response.json` / `human-decisions/`），不单独产生额外的 `schema_version` 文件。

### 4.2 GoalSnapshot（`targets/goal.json`）

```json
{
  "schema_version": "se.evaluation.goal.v1",
  "goal_id": "goal-0001",
  "idea": "非空 string",
  "confirmed_goals": [{"id": "G-01", "statement": "非空"}],
  "scope": {"in": ["非空..."], "out": ["非空..."]},
  "constraints": [{"id": "CON-01", "statement": "非空"}],
  "decision_criteria": [{"id": "DC-01", "statement": "非空"}],
  "acceptance_expectations": [{"id": "AE-01", "statement": "非空"}],
  "clarifications": [{"question": "非空", "decision": "非空", "source": "非空"}],
  "open_questions": [{"question": "非空", "positions": "非空", "default_choice": "非空", "recheck_trigger": "非空", "rechecker": "非空"}]
}
```

- 校验：`idea` 非空；`confirmed_goals` minItems 1，每项 `id` 匹配 `^G-\d{2}$`、`statement` 非空；`scope.in` / `scope.out` 可为空数组，元素非空；`constraints` 可空数组，`id` 匹配 `^CON-\d{2}$`；`decision_criteria` minItems 1，`id` 匹配 `^DC-\d{2}$`；`acceptance_expectations` 可空数组，`id` 匹配 `^AE-\d{2}$`；`clarifications` / `open_questions` 可空数组，字段均非空；所有 anchor id（`G-` / `CON-` / `DC-` / `AE-`）在各自数组内唯一。
- GoalSnapshot ref 形状：`{"goal_id": "goal-0001", "version": "<version_of(goal_record)>", "content_hash": "<canonical_hash(goal_record)>", "path": "targets/goal.json"}`。
- `P-GOAL` 产出该结构（作者 `pm`、`executor: direct`）；`DC-01`、`CON-01` 等稳定锚点供 Finding 的 `affected_goal_or_rule` 与 `target` 引用；目标内部或与提案有无法确定的冲突时按 `NEEDS_HUMAN` 转人工，不擅自猜测。

### 4.3 ProposalRevision（结构化引用；快照 `targets/proposal-0001-rN.md`）

```json
{
  "schema_version": "se.evaluation.proposal_revision.v1",
  "proposal_id": "proposal-0001",
  "revision_id": "proposal-0001-r1",
  "revision_no": 1,
  "path": "targets/proposal-0001-r1.md",
  "content_hash": "sha256:...",
  "parent_revision_id": null
}
```

- `revision_no >= 1`；`revision_id = f"{proposal_id}-r{revision_no}"`；`path = f"targets/{revision_id}.md"`；`content_hash` 是快照文件文本的 `content_hash`；r1 的 `parent_revision_id` 为 `null`，rN 必须指向同一 `proposal_id` 的 r(N-1)；写入后不覆盖。
- 方案文档本身仍遵守 C 域 proposal 结构（frontmatter 与四节 `## Context` / `## Proposed Solution` / `## ROI` / `## 决策依据`），但评价消费的是带修订号的不可变快照及其哈希，不是 `artifacts/proposal.md` 可变副本。

### 4.4 EvaluationPlan（`evaluations/<eval-id>/plan.json`）

```json
{
  "schema_version": "se.evaluation.plan.v1",
  "plan_id": "evalplan-0001",
  "policy_version": "se-evaluation-policy-v1",
  "checklist_version": "se-evaluation-checks-v1",
  "template_version": "se.evaluation.report.v1",
  "max_revisions": 2,
  "seats": ["requirement", "feasibility", "delivery"],
  "severity_levels": ["blocking", "advisory"],
  "finding_kinds": ["fixable", "owner_decision"],
  "finding_statuses": ["open", "resolved", "withdrawn", "waived"],
  "seat_checks": {
    "requirement": [{"id": "requirement-01", "description": "非空"}],
    "feasibility": [{"id": "feasibility-01", "description": "非空"}],
    "delivery": [{"id": "delivery-01", "description": "非空"}]
  }
}
```

- 校验：`policy_version` / `checklist_version` / `template_version` 与常量一致；`max_revisions` 为非负 int；`seats` 恰为三席固定顺序；`severity_levels` / `finding_kinds` / `finding_statuses` 与固定枚举一致；`seat_checks` 的 key 集合与 `seats` 完全一致、每席 minItems 1、每项 `id` 与 `description` 非空。
- **每轮都写 `evaluations/<eval-id>/plan.json`**（`eval-0001/plan.json`、`eval-0002/plan.json` …），内容为同一份 `default_evaluation_plan(max_revisions)`（相同 `plan_id = "evalplan-0001"`、相同 `canonical_hash` / `plan_ref.content_hash`）；已存在同内容幂等，不同内容 `raise EvaluationContractError`/`ImmutabilityError`。`max_revisions` 为配置的基础预算；人工 `request_revision` 的 `extra_revisions` 记在 `human-decisions/` 与 `budget_adjustments`，有效上限 = plan.max_revisions + sum(extra_revisions)。
- `plan_ref` 形状：`{"plan_id": "evalplan-0001", "policy_version": "se-evaluation-policy-v1", "content_hash": "<canonical_hash(plan_record)>"}`；`default_evaluation_plan(max_revisions: int = 2) -> dict` 生成默认计划。

### 4.5 EvaluationRequest（`evaluations/<eval-id>/request.json`）

```json
{
  "schema_version": "se.evaluation.request.v1",
  "run_id": "...",
  "evaluation_id": "eval-0001",
  "cycle_id": "ecycle-0001",
  "round_no": 1,
  "revisions_used": 0,
  "template_version": "se.evaluation.report.v1",
  "policy_version": "se-evaluation-policy-v1",
  "checklist_version": "se-evaluation-checks-v1",
  "goal_ref": {"goal_id": "goal-0001", "version": "...", "content_hash": "sha256:...", "path": "targets/goal.json"},
  "goal_snapshot": {"...": "GoalSnapshot 内容"},
  "plan_ref": {"plan_id": "evalplan-0001", "policy_version": "se-evaluation-policy-v1", "content_hash": "sha256:..."},
  "plan": {"...": "EvaluationPlan 内容"},
  "proposal": {
    "proposal_id": "proposal-0001",
    "revision_id": "proposal-0001-r1",
    "revision_no": 1,
    "path": "targets/proposal-0001-r1.md",
    "content_hash": "sha256:...",
    "full_text": "...完整方案 Markdown..."
  },
  "seats": ["requirement", "feasibility", "delivery"],
  "prior_blocking_findings": [],
  "author_response": null,
  "discussion_open_questions": [],
  "revision_request_ref": null,
  "author_response_ref": null
}
```

- 校验：`goal_ref.version == version_of(goal_snapshot)` 且 `goal_ref.content_hash == canonical_hash(goal_snapshot)`；`plan_ref.content_hash == canonical_hash(plan)`；`proposal.content_hash == content_hash(proposal.full_text)`；`proposal.revision_no >= 1`；`round_no >= 1`；`revisions_used >= 0`；`author_response` 为 `null` 或合法 `AuthorResponse`；`prior_blocking_findings` 每项为合法 `Finding`；`discussion_open_questions` 项结构同 GoalSnapshot `open_questions`（可空数组）；`revision_request_ref` / `author_response_ref` 为 `null` 或对应相对路径。
- 输入中不得包含本轮其他评审输出、作者“请通过我”的自述作为依据、整份长讨论过程或无关历史运行。

### 4.6 InputSnapshot（`evaluations/<eval-id>/input-snapshot.json`）

```json
{
  "schema_version": "se.evaluation.input_snapshot.v1",
  "run_id": "...",
  "evaluation_id": "eval-0001",
  "cycle_id": "ecycle-0001",
  "round_no": 1,
  "request_ref": "evaluations/eval-0001/request.json",
  "request_hash": "sha256:...",
  "goal_hash": "sha256:...",
  "plan_hash": "sha256:...",
  "proposal_revision_id": "proposal-0001-r1",
  "proposal_hash": "sha256:...",
  "prior_findings_hash": "sha256:...",
  "author_response_hash": null,
  "input_hash": "sha256:..."
}
```

- 校验：`request_hash == canonical_hash(request.json 内容)`；`goal_hash == request.goal_ref.content_hash`；`plan_hash == request.plan_ref.content_hash`；`proposal_revision_id` / `proposal_hash` 等于请求中方案；`prior_findings_hash == canonical_hash(prior_blocking_findings 列表)`；`author_response_hash` 为 `null` 或 `canonical_hash(author_response)`；`input_hash == canonical_hash(除 input_hash 外上述全部字段)`。

### 4.7 Review（`evaluations/<eval-id>/reviews/<seat>.json`）

```json
{
  "schema_version": "se.evaluation.review.v1",
  "review_id": "eval-0001/requirement/R1",
  "evaluation_id": "eval-0001",
  "cycle_id": "ecycle-0001",
  "round_no": 1,
  "seat": "requirement",
  "target": {"proposal_revision_id": "proposal-0001-r1", "content_hash": "sha256:..."},
  "plan_ref": {"plan_id": "evalplan-0001", "content_hash": "sha256:..."},
  "status": "complete",
  "findings": [],
  "prior_finding_reviews": [],
  "notes": []
}
```

- 校验：`review_id == f"{evaluation_id}/{seat}/R{round_no}"`（`R` 大写）；`evaluation_id` / `cycle_id` / `round_no` / `seat` / `target` / `plan_ref` 与当前请求一致；`target.content_hash` 是方案内容哈希；`plan_ref.content_hash` 是计划 canonical 哈希；`status` 只能为 `complete`；`findings` 每项为合法 `Finding` 且 `seat` 与所属 review 一致、`target.revision == proposal_revision_id`；`prior_finding_reviews` 每项字段 `finding_id`、`resolution`、`reason`、`evidence`；`resolution` 枚举只有 `resolved`（已解决）、`unresolved`（仍未解决）、`withdrawn`（撤回原意见）；`evidence` 为数组且 minItems 1（至少 1 项，须引用改动位置或理由依据），每项 `{source, ref, quote}`，`source` ∈ `proposal | goal | plan | discussion`，`ref` / `quote` 非空；`reason` 非空；`notes` 为字符串数组。
- 从第二轮起，每席必须恰好覆盖上一轮本席提出的所有仍未关闭阻断项（见 §5.2），漏写即输出不完整（E12）；其他席位不能替原席位把问题划掉；新问题使用当前轮次的新 ID，不覆盖旧 ID。

### 4.8 Finding

```json
{
  "id": "eval-0001/feasibility/F01",
  "seat": "feasibility",
  "severity": "blocking",
  "kind": "fixable",
  "category": "missing_verification",
  "target": {"artifact": "proposal", "revision": "proposal-0001-r1", "anchor": "## 技术路线 / 数据同步", "quote": "方案中的原句"},
  "claim": "一句话问题陈述",
  "evidence": [{"source": "proposal", "ref": "proposal-0001-r1#anchor", "quote": "相关原句"}],
  "rationale": "从依据到问题结论的推理",
  "missing_material": "缺少的材料；不涉及可为空字符串",
  "required_change": "作者能执行、复核者能检查的修改要求",
  "affected_goal_or_rule": "delivery_consistency / feasibility-03",
  "status": "open"
}
```

字段规则：

- `id`：系统分配稳定 ID，匹配 `^<evaluation_id>/<seat>/F\d{2,}$`（即 `^eval-\d{4}/(requirement|feasibility|delivery)/F\d{2,}$`），`seat` 与所属 review 一致；不依赖模型自报名称。
- `severity`：枚举只有 `blocking`（必须修改）与 `advisory`（建议）；只有 `blocking` 参与自动结果。
- `kind`：枚举只有 `fixable`（作者可补材料/改方案解决）与 `owner_decision`（必须由人作出取舍；须写清要决定什么及现实选项与代价）。
- `category`：非空且匹配 `^[a-z][a-z0-9_]*$`（如 `missing_scope`、`internal_contradiction`、`missing_verification`）；用于统计/分组，不参与自然语言判断。
- `target`：`artifact` 固定 `"proposal"`；`revision` 必须等于当前 proposal revision id；`anchor` 非空（章节或稳定标题；缺整节时标到文档或应有章节名）；`quote` 为字符串（缺整节可为空字符串）。
- `claim`、`rationale`、`required_change`、`affected_goal_or_rule` 非空；`evidence` minItems 1，每项 `source` 枚举 `proposal | goal | plan | discussion | missing`，`ref` / `quote` 非空；内部矛盾至少两处锚点；引用必须来自对应版本输入或明确标为缺少依据。
- `missing_material` 为字符串；当 `severity == "blocking"` 且 `category` 以 `missing_` 开头时必须非空。
- `status`：生命周期状态枚举 `open`（初始）/ `resolved` / `withdrawn` / `waived`；新提出的 `Finding.status` 必须为 `open`。
- 同一问题被两席分别提出时保留两条来源；规则只看是否存在未关闭阻断项，不按条数打分。

### 4.9 Decision（`evaluations/<eval-id>/decision.json`）

```json
{
  "schema_version": "se.evaluation.decision.v1",
  "decision_id": "evaldec-0001",
  "cycle_id": "ecycle-0001",
  "evaluation_id": "eval-0001",
  "round_no": 1,
  "target": {"proposal_revision_id": "proposal-0001-r1", "content_hash": "sha256:..."},
  "policy_version": "se-evaluation-policy-v1",
  "execution_status": "complete",
  "outcome": "revise",
  "reason_codes": ["REVISE_BLOCKING_FINDINGS"],
  "rule_id": "R7",
  "open_blocking_finding_ids": ["eval-0001/feasibility/F01"],
  "advisory_finding_ids": [],
  "prior_finding_results": [],
  "budget": {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
  "next_action": {
    "type": "revise",
    "revision_request_ref": "evaluations/eval-0001/revision-request.json"
  }
}
```

- 校验：`execution_status` 固定 `complete`；`outcome` 枚举 `pass | revise | needs_human`；`reason_codes` 恰好 1 项且属于 `PASS_NO_OPEN_BLOCKING | REVISE_BLOCKING_FINDINGS | HUMAN_OWNER_DECISION | HUMAN_DISPUTE_UNRESOLVED | HUMAN_NO_PROGRESS | HUMAN_REVISION_BUDGET_EXHAUSTED`；`rule_id` ∈ `R2 | R3 | R4 | R5 | R6 | R7`，且与 outcome/reason 一一对应：
  - `R4` → `pass` / `PASS_NO_OPEN_BLOCKING`
  - `R7` → `revise` / `REVISE_BLOCKING_FINDINGS`
  - `R2` → `needs_human` / `HUMAN_OWNER_DECISION`
  - `R3` → `needs_human` / `HUMAN_DISPUTE_UNRESOLVED`
  - `R5` → `needs_human` / `HUMAN_NO_PROGRESS`
  - `R6` → `needs_human` / `HUMAN_REVISION_BUDGET_EXHAUSTED`
- `decision_id == f"evaldec-{int(evaluation_id.split('-')[1]):04d}"`；`cycle_id` / `evaluation_id` / `round_no` / `target` 与请求一致；`policy_version` 固定；`budget.revisions_remaining == max(0, max_revisions - revisions_used)`；`next_action.type` 与 outcome 对应（`pass→accept`、`revise→revise`、`needs_human→needs_human`）；`revise` 时含 `revision_request_ref = "evaluations/<eval-id>/revision-request.json"`；`needs_human` 时含 `evaluation_report_ref = "evaluations/<eval-id>/evaluation.md"`；`prior_finding_results` 每项 `{finding_id, seat, resolution, closed, reason}`；`open_blocking_finding_ids` / `advisory_finding_ids` 按 seat 顺序（`requirement`, `feasibility`, `delivery`）+ finding_id 升序；`prior_finding_results` 同序。

### 4.10 RevisionRequest（`evaluations/<eval-id>/revision-request.json`，仅 revise）

```json
{
  "schema_version": "se.evaluation.revision_request.v1",
  "request_id": "revreq-0001",
  "evaluation_id": "eval-0001",
  "cycle_id": "ecycle-0001",
  "round_no": 1,
  "target": {"proposal_revision_id": "proposal-0001-r1", "content_hash": "sha256:..."},
  "budget": {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
  "items": [
    {
      "finding_id": "eval-0001/feasibility/F01",
      "seat": "feasibility",
      "severity": "blocking",
      "kind": "fixable",
      "summary": "claim 摘要",
      "evidence": [{"source": "proposal", "ref": "...", "quote": "..."}],
      "target": {"artifact": "proposal", "revision": "proposal-0001-r1", "anchor": "...", "quote": "..."},
      "required_change": "...",
      "resolved_when": "原提出席位在后续轮次复核确认已解决或撤回",
      "blocking": true
    }
  ]
}
```

- 校验：`items` minItems 1；覆盖 `decision.open_blocking_finding_ids` 且顺序一致；`severity` 固定 `blocking`、`blocking` 固定 `true`；每项字段同 Finding 映射；`request_id == "revreq-" + evaluation_id.split("-")[1]`（`revreq-0001`）；`evaluation_id` / `cycle_id` / `round_no` / `target` / `budget` 取自对应 decision；不加入评审额外偏好，不替作者写完整方案。
- 跨轮遗留项：`items` 可包含前轮遗留且仍未关闭的阻断项；此时 `finding_id` 保留原 Finding ID（其前缀可属于更早的 `evaluation_id`），`target` 保留原 Finding 的 `target`（其 `revision` 可为更早方案修订），`seat` 必须等于 `finding_id` 的席位段。**不要求** item 的 evaluation 前缀等于本 `revision_request.evaluation_id`，也**不要求** item 的 `target.revision` 等于本请求 `target.proposal_revision_id`；仅本轮新提出的 Finding 受 §4.8 `target.revision == 当前 proposal_revision_id` 约束。

### 4.11 AuthorResponse（`evaluations/<eval-id>/author-response.json`）

```json
{
  "schema_version": "se.evaluation.author_response.v1",
  "evaluation_id": "eval-0001",
  "cycle_id": "ecycle-0001",
  "round_no": 1,
  "proposal_revision_id": "proposal-0001-r2",
  "human_decision_id": null,
  "items": [
    {
      "finding_id": "eval-0001/feasibility/F01",
      "action": "fixed",
      "statement": "已补充冲突判定规则与恢复场景",
      "evidence": [{"source": "proposal", "ref": "proposal-0001-r2#...", "quote": "..."}],
      "change_location": "§3.2 数据同步"
    }
  ]
}
```

- 归属：`author-response.json` 保存在提出修改要求的轮次目录（`evaluations/<上一轮 eval-id>/`），其 `evaluation_id` / `round_no` 为该上一轮；下一轮 `EvaluationRequest.author_response` 引用并携带该记录。
- 校验：`items` minItems 1；`finding_id` 唯一；`action` 枚举 `fixed | disputed | needs_human`（`fixed` 已在新修订处理并给出改动位置/原文/证据；`disputed` 不同意并给依据理由；`needs_human` 认为需用户决定并写清争议）；`statement` 非空；`evidence` 每项 `source` ∈ `proposal | goal | plan | discussion`、`ref` / `quote` 非空；`fixed` / `disputed` 时 `evidence` minItems 1；`needs_human` 时 `evidence` 可为空数组；`fixed` 时 `change_location` 必填非空，其余可为空串或省略；`human_decision_id` 为 `null` 或合法 `hd-NNNN`。
- 运行器校验 `items` 的 `finding_id` 集合必须等于对应修订要求（`revision-request.json` 或人工 `request_revision` 指令所对应的未关闭阻断项 ID 集合）；逐条覆盖，不用自由文本笼统写“都改了”。作者回应不是自动关闭；由原评审复核或交人；回答 `fixed` 后新修订须冻结成新快照（新 `targets/proposal-0001-rN.md`）再进入下一轮。

### 4.12 HumanDecision（`evaluations/<eval-id>/human-decisions/hd-NNNN.json` + `.md`）

```json
{
  "schema_version": "se.evaluation.human_decision.v1",
  "human_decision_id": "hd-0001",
  "evaluation_id": "eval-0001",
  "cycle_id": "ecycle-0001",
  "round_no": 1,
  "proposal_revision_id": "proposal-0001-r1",
  "proposal_hash": "sha256:...",
  "decision": "accept",
  "reason": "已知风险可接受，按条件进入需求阶段",
  "required_changes": ["需求阶段必须把离线冲突行为列为显式验收项"],
  "extra_revisions": 0,
  "waivers": [
    {"finding_id": "eval-0001/feasibility/F01", "reason": "...", "accepted_risk": "...", "conditions": ["..."]}
  ],
  "conditions": ["..."],
  "automation_decision_id": "evaldec-0001",
  "command_file": "<uuid>.json",
  "created_at": "ISO-8601"
}
```

- 校验：`decision` 枚举 `accept | request_revision | terminate | retry_evaluation`；`reason` 非空；`required_changes` 为非空字符串数组（可为空数组）；`request_revision` 时 `required_changes` 非空且 `extra_revisions == 1`；其他决定 `extra_revisions == 0`；`waivers` 仅 `accept` 可有，非空时必须列出该轮 decision 的全部 open blocking finding IDs（每项带 `finding_id` / `reason` / `accepted_risk` / `conditions`）；`accept` 且无 open blocking 时 `waivers == []` 且 `conditions == required_changes`；`accept` 有豁免时 `conditions` 与 `required_changes` 一致；`request_revision` / `terminate` / `retry_evaluation` 的 `conditions == []`，`terminate` / `retry_evaluation` 的 `required_changes` 可为空数组；`automation_decision_id` 为 `null` 或 `evaldec-NNNN`；`command_file` 非空；`created_at` 为 ISO-8601。
- `hd-NNNN.md` 由程序生成，固定包含标题 `# 人工决定报告` 与章节 `## 决定`、`## 理由`、`## 豁免的问题与接受的风险`、`## 下游约束`、`## 对应自动评价`；空内容写“无。”。

### 4.13 AcceptanceRecord（`acceptances/acceptance-NNNN.json`）

```json
{
  "schema_version": "se.evaluation.acceptance_record.v1",
  "acceptance_id": "acceptance-0001",
  "cycle_id": "ecycle-0001",
  "evaluation_id": "eval-0001",
  "decision_id": "evaldec-0001",
  "human_decision_id": null,
  "acceptance_kind": "auto",
  "proposal_revision_id": "proposal-0001-r1",
  "proposal_hash": "sha256:...",
  "proposal_path": "targets/proposal-0001-r1.md",
  "goal_ref": {"goal_id": "goal-0001", "version": "...", "content_hash": "sha256:...", "path": "targets/goal.json"},
  "waived_blocking_findings": [],
  "conditions": [],
  "advisory_findings": [],
  "accepted_at": "ISO-8601"
}
```

- 校验：`acceptance_kind` 枚举 `auto | human | human_waiver`；`auto` ⇒ `human_decision_id == null`、`waived_blocking_findings == []`、`conditions == []`、`advisory_findings` 来自本轮评审；`human` ⇒ `human_decision_id` 非空、`waived_blocking_findings == []`、`conditions` 为命令的 `required_changes`；`human_waiver` ⇒ `human_decision_id` 非空且 `waived_blocking_findings` 非空；`waived_blocking_findings` 每项 `{finding_id, seat, claim, risk, reason, conditions}`；`advisory_findings` 每项 `{finding_id, seat, claim, required_change}`；`proposal_hash` 必须与对应 `targets/<proposal_revision_id>.md` 文本的 `content_hash` 一致（`resolve_accepted_proposal` 时校验）；`goal_ref` 与请求一致。
- 下游 `P-REQUIREMENT` 只通过 `resolve_accepted_proposal(run_dir)` 解析输入的方案快照；**接受记录必须与当前最新方案修订匹配**：若接受记录指向 r1 但 `targets/` 已存在 r2（或其他更新修订），或 `proposal_hash` 与当前最新快照内容哈希不一致，则该接受记录失效并 `raise EvaluationContractError`，必须重新评价；不得退回到旧 r1 快照消费。若方案版本变化、哈希不匹配或接受记录损坏，同样必须重新评价。

## 5. 确定性规则引擎与返工决定

### 5.1 定位与输入

规则引擎是**纯函数、确定性、不调用模型**的归并逻辑：相同输入与历史得到相同结果，不猜测自然语言、不补写缺失评审。公开入口 `decide_round(round_input: Mapping) -> dict`。

`round_input` 的 keys：

- `evaluation_id`、`cycle_id`、`round_no`；
- `target`：`{"proposal_revision_id", "content_hash"}`；
- `plan_ref`：`{"plan_id", "policy_version", "content_hash"}`；
- `reviews`：本轮 review 记录列表（必须恰好 3 条，每席 1 条）；
- `prior_findings`：上一轮遗留的 Finding 列表（默认 `[]`，包含前轮遗留 open 阻断项）；
- `author_response`：`AuthorResponse` 或 `None`（默认 `None`）；
- `budget`：`{"max_revisions", "revisions_used"}`。

### 5.2 执行完整性校验（先于规则；E05 / E12）

在计算任何决定前，按以下顺序检查；任一失败即返回：

```json
{"execution_status": "incomplete", "errors": ["非空中文字符串..."]}
```

不生成 `decision` / `outcome` / `rule_id`，调用方按技术失败处理（重试该席位或返回 `FAIL_CONTRACT`）：

1. `reviews` 必须恰好 3 条、每个 seat 恰 1 条；每条通过 `validate_record("review", ...)`。
2. 每条 review 的 `evaluation_id` / `cycle_id` / `round_no` 与输入一致；`target.proposal_revision_id` / `target.content_hash` 与输入 `target` 一致；`plan_ref.plan_id` / `plan_ref.content_hash` 与输入 `plan_ref` 一致；`status == "complete"`。
3. 每条 review 的 `prior_finding_reviews` 必须恰好覆盖 `prior_findings` 中 `severity == "blocking"` 且 `status == "open"` 且 `seat == review.seat` 的 finding：每项恰好一次，`resolution ∈ {resolved, unresolved, withdrawn}`，不得引用非本席或非 prior open finding。**复核者漏写某条旧阻断的结论即输出不完整（E12）**，不得当作已解决。
4. `review.findings` 中每个 finding 通过 `validate_record("finding", ...)`、`seat` 与所属 review 一致、`target.revision` 等于当前 proposal revision id、`id` 不与 prior 或其他 review 重复、新 finding `status == "open"`。
5. 若给了 `author_response`：通过 `validate_record("author_response", ...)` 且 `cycle_id` 与输入一致；作者回应属于提出修改要求的**上一轮**，因此要求 `round_no >= 2`、`author_response.round_no == round_no - 1` 且 `author_response.evaluation_id == f"eval-{round_no - 1:04d}"`；第 1 轮 `author_response` 必须为 `None`。作者回应的 finding 覆盖检查由运行器在调用规则前完成。
6. 输入不得被 mutate：函数内部复制后返回。

### 5.3 归并规则 R2–R7（命中即返回）

计算：

- `prior_open_blocking`：`prior_findings` 中 `severity == "blocking"` 且 `status == "open"` 的项。
- `prior_resolution[finding_id]`：按对应原席位 review 的 `prior_finding_reviews` 取 `resolution`。
- `closed`：`resolution ∈ {resolved, withdrawn}`；`unresolved`：`resolution == "unresolved"`。
- `open_blocking`：本轮新增 `severity == "blocking"` 且 `status == "open"` 的 findings，加上 `prior_open_blocking` 中 `resolution == "unresolved"` 的项（使用原 finding 对象，保留原 `seat` / `id`）。`resolved` / `withdrawn` / `waived` 不计入。
- `advisory_ids`：本轮所有 `severity == "advisory"` 的 finding IDs。

按以下顺序判断，命中即返回对应 `rule_id` / `outcome` / `reason_codes`：

| 顺序 | `rule_id` | 条件 | `outcome` | `reason_codes`（恰 1 项） |
|---|---|---|---|---|
| 1 | `R2` | `open_blocking` 中存在 `kind == "owner_decision"` | `needs_human` | `HUMAN_OWNER_DECISION` |
| 2 | `R3` | `author_response` 中存在 `action ∈ {disputed, needs_human}` 的项，且其对应 finding 仍在 `open_blocking`（即原评审 resolution == `unresolved` 或该 prior finding 仍未关闭） | `needs_human` | `HUMAN_DISPUTE_UNRESOLVED` |
| 3 | `R4` | `open_blocking` 为空（**一票阻断足够**；另外两席无阻断不能抵消；缺席“沉默通过”不算同意） | `pass` | `PASS_NO_OPEN_BLOCKING` |
| 4 | `R5` | 满足返工后复核条件（`(round_no > 1 且 prior_findings 中至少有 1 条 prior open blocking) 或 budget.revisions_used > 0`）且本轮没有任何 prior open blocking finding 被 `resolved` / `withdrawn`（closed 数量为 0；**无进展提前停**） | `needs_human` | `HUMAN_NO_PROGRESS` |
| 5 | `R6` | `budget.revisions_used >= budget.max_revisions`（业务修改预算耗尽；不自动豁免） | `needs_human` | `HUMAN_REVISION_BUDGET_EXHAUSTED` |
| 6 | `R7` | 其他（仍有可改阻断项、预算未耗尽且有进展） | `revise` | `REVISE_BLOCKING_FINDINGS` |

关键约束：

- **一票阻断足够**：任一有效未解决阻断项即不自动通过，不按票数、不取平均分、不设模型主席。
- **不是一票永久否决**：作者可补依据或改方案，原评审可据此关闭；作者有异议可举证，说不通交人。
- **建议不阻断**：`advisory` 完整保留供作者参考并进入报告，但不进入自动结果，不能偷偷在下游变成强制要求。
- **人的豁免不涂抹历史**：`decision.json` 自动结果保持不变；人的放行写在独立 `HumanDecision` 与 `AcceptanceRecord`，并列明豁免项、风险与条件。
- **终止只由人决定**：自动规则最多输出 `needs_human`，永不输出 `terminate`。
- **无进展提前停**：即使预算还有，只要一轮返工未关闭任何旧阻断项即交人（R5 先于 R6）；至少关闭一条旧阻断项即算有进展，即使暴露新问题也可在预算内继续修（E08）。
- 技术失败/不完整与质量结论严格分开：不完整不产生 `pass` / `revise` / `needs_human` 方案结论（E05 / E12）。

### 5.4 决定输出字段

`decide_round` 命中规则后返回的 `Decision`：

- `schema_version = "se.evaluation.decision.v1"`；`decision_id` 由 `evaluation_id` 派生（`eval-0001 → evaldec-0001`）；`cycle_id` / `evaluation_id` / `round_no` / `target` / `policy_version` 取自输入或常量。
- `execution_status = "complete"`；`outcome` / `rule_id` / `reason_codes` 按 §5.3 一一对应；`next_action` 按 §4.9。
- `open_blocking_finding_ids` 与 `advisory_finding_ids`：按 seat 顺序（`requirement`, `feasibility`, `delivery`）+ finding_id 升序；`prior_finding_results`：每条 prior open blocking finding 一项 `{finding_id, seat, resolution, closed, reason}`，按 seat 顺序 + finding_id 排序，`closed = resolution in {resolved, withdrawn}`。
- `budget`：`max_revisions` / `revisions_used` 原样附回，`revisions_remaining = max(0, max_revisions - revisions_used)`。

### 5.5 `build_revision_request`

`build_revision_request(decision, reviews, prior_findings=()) -> dict`：

- 仅当 `decision.outcome == "revise"` 返回 `RevisionRequest` 记录；否则 `raise EvaluationContractError`。
- 从 `decision.open_blocking_finding_ids` 查找 finding 详情（本轮 `reviews` 或 `prior_findings`），生成 `items`：`finding_id`、`seat`、`severity`（固定 `blocking`）、`kind`、`summary`（= `claim`）、`evidence`、`target`、`required_change`、`resolved_when`（固定 `"原提出席位在后续轮次复核确认已解决或撤回"`）、`blocking`（固定 `true`）；顺序同 decision 列表。
- `request_id = "revreq-" + evaluation_id.split("-")[1]`（`eval-0001 → revreq-0001`）；`evaluation_id` / `cycle_id` / `round_no` / `target` / `budget` 取自 decision；只针对现存阻断项，不加入额外偏好。

### 5.6 `validate_review_against_request`

公开校验函数 `validate_review_against_request(review, request, prior_findings=()) -> None`：校验单席评审载荷是否可作为本轮正式评审（`validate_record("review", ...)`、`evaluation_id` / `cycle_id` / `round_no` / `seat` / `target` / `plan_ref` 与 `request` 一致、finding 锚点合法、`prior_finding_reviews` 覆盖本席 prior open blocking）；不合法 `raise EvaluationContractError`。编排器 dispatch 回调与运行器共用此校验，确保无效评审不被保存。

## 6. 编排集成、状态与事件

### 6.1 规划任务与图

- `_PLANNING` 从 7 项扩为 9 项，顺序与依赖固定：
  - `P-DISCUSSION`（`discussion`, `discussion.v1`, `[]`）
  - `P-GOAL`（`doc`, `doc-goal.v1`, `[P-DISCUSSION]`）
  - `P-PROPOSAL`（`doc`, `doc-proposal.v1`, `[P-GOAL]`）
  - `P-EVALUATION`（`doc`, `evaluation.v1`, `[P-PROPOSAL]`）
  - `P-REQUIREMENT`（`doc`, `doc-requirement.v1`, `[P-EVALUATION]`）
  - `P-SPEC`（`doc`, `doc-spec.v1`, `[P-REQUIREMENT]`）
  - `P-DESIGN`（`doc`, `doc-design.v1`, `[P-SPEC]`）
  - `P-TEST`（`doc`, `doc-test.v1`, `[P-SPEC]`）
  - `P-TASK`（`doc`, `task-plan.v1`, `[P-DESIGN, P-TEST]`）
- 规划主链：`P-DISCUSSION → P-GOAL → P-PROPOSAL → P-EVALUATION → P-REQUIREMENT → P-SPEC → {P-DESIGN, P-TEST} → P-TASK`。
- 剧本：
  - `doc-goal.v1`：3 节点——`N_goal_verify`（`type: verify`）、`N_goal_execute`（`type: execute`, `role: pm`, `ticket_kind: doc`, `label: "Goal"`）、`N_goal_audit`（`type: verify`）；链 `N_start → verify → execute → audit → N_end`。
  - `evaluation.v1`：`N_evaluation`（`type: evaluation`, `label: "Evaluation"`）与 `N_evaluation_verify`（`type: verify`）；链 `N_start → N_evaluation → N_evaluation_verify → N_end`；入口 `entry: N_evaluation`、`retry_entry: N_evaluation`、`nodes: [N_evaluation, N_evaluation_verify]`。
- **节点类型封闭词表新增 `evaluation`**（不直接产单张票，由原子 `EvaluationRunner` 子流程内部按轮派发多张票；`role` / `ticket_kind` 由子流程定义，图节点只描述流程）。
- 外层图仍是 DAG、不引入循环回边：评价周期像 `DiscussionRunner` 一样在任务内部管理“评价—修订—再评价”的有限子过程；每次模型调用仍落成可审计票与现有状态。
- `P-GOAL` 任务：派发 `id = f"P-GOAL-a{attempt_no}-N_goal_execute"`，`kind: doc`、`role: pm`、`executor: direct`、`node_id: N_goal_execute`，挂载 `goal_request(idea, run_dir=run_dir)`、`response_kind="goal"` 与 `schema`；校验信封 `files_modified == []`、`evidence` 非空、payload 通过 `validate_record("goal_snapshot", payload)`；成功调用 `freeze_goal_snapshot(run_dir, payload)`；失败按现有规划尝试重试（`retry_limit`、`FAIL_CONTRACT`）；成功后任务 `DONE` 并追加 `goal_snapshot_frozen` 事件。
- `P-PROPOSAL` 的 `planning_request` prompt 必须包含目标快照（`targets/goal.json` 内容与哈希）作为上游上下文；`P-REQUIREMENT` 的输入必须包含被接受的方案版本与 `AcceptanceRecord`（§6.4）。

### 6.2 `P-EVALUATION` 原子子流程

`P-EVALUATION` 是**原子子流程**（`EvaluationRunner` 封装整个评价周期，包括三席评审、规则计算、返工修订、人工等待与接受记录）：

- 三个席位是**三次独立调用、独立上下文**，同轮彼此不可见（不共享本轮其他席位的任何结果、结论或草稿）；第一轮无相互影响，第二轮由原席位根据新方案、作者回应与上一轮本席问题复核，不开放自由群聊。
- 每轮三席各提交一次；只有三份必需评审都有效且绑定同一冻结输入后才执行确定性规则；少一份、超时、字段缺失、版本/哈希错都不产生决定。
- 业务修订预算（`max_revisions` 默认 2）与技术重试分开计数：调用失败/超时/结构不合法/版本不符属于**技术失败/技术重试**，重做同一席位，**不消耗业务修改预算**，不新增方案版本，也不算作者被驳回；方案退回后作者修改内容属于方案修订，新建修订号与评价轮次，两个版本都保存。
- 技术重试耗尽后运行停在待处理状态（`evaluation.status = execution_failed`，`waiting_human.reason = execution_failed`），下游不启动；人不消耗修改轮数，可选择 `retry_evaluation` 或另行处理。
- 自动返工默认最多两轮修改（r2、r3）；技术重试、等待人的时间与页面刷新都不耗业务预算；人工 `request_revision` 可显式追加 1 次预算（`extra_revisions == 1`）。
- 作者修订：`revise` 先写 `revision-request.json`，`pm` 产出新方案文本与逐条 `AuthorResponse`，校验通过后原子写 `author-response.json`、新快照 `targets/proposal-0001-rN.md`（**新修订冻结成新快照**），并把 `artifacts/proposal.md` 更新为同一内容的当前可读副本；随后进入下一轮 `evaluations/eval-000N/`。
- `needs_human` 时生成 `evaluation.md` 决策包并进入等待；等待期间保持等待，计时器可提醒或改派，但绝不自动同意、不默认放行。
- 预算耗尽仍残留阻断项 → `needs_human / HUMAN_REVISION_BUDGET_EXHAUSTED`；无人豁免、不自动通过。

### 6.3 `state.json` 顶层 `evaluation` 对象

`state.json` 顶层新增 `"evaluation"`（旧字段保持）。初始形状：

```json
{
  "cycle_id": "ecycle-0001",
  "status": "pending",
  "current_round": 0,
  "current_evaluation_id": null,
  "current_proposal_revision_id": null,
  "current_proposal_hash": null,
  "revisions_used": 0,
  "max_revisions": 2,
  "last_decision_id": null,
  "current_acceptance_id": null,
  "waiting_human": null,
  "human_decision_ids": [],
  "budget_adjustments": []
}
```

- `status` 封闭集合：`pending` / `running` / `waiting_human` / `accepted` / `terminated` / `execution_failed`。
- 指针字段：`current_round`、`current_evaluation_id`、`current_proposal_revision_id`、`current_proposal_hash`、`last_decision_id`、`current_acceptance_id`、`human_decision_ids[]`、`budget_adjustments[]`（每项 `{"human_decision_id","extra_revisions":1,"evaluation_id","at"}`）。
- `waiting_human`：`null` 或对象 `{"evaluation_id", "round_no", "reason": "needs_human" | "execution_failed", "reason_codes": [...], "decision_id": "evaldec-NNNN" | null, "proposal_revision_id", "proposal_hash"}`。
- `state.json` 中进度与决定/接受 ID 必须指向存在且一致的记录；缺失或损坏不得被解释为通过（E16）。
- `state.evaluation` 只是进度与指针真源，不复制正式评审/决定内容；正式内容读 `evaluations/`、`acceptances/`、`targets/`。
- **`P-EVALUATION` 任务显式标记与稳定派生**：任务项（`state.tasks[]`）额外持久化三个标记——`evaluation_acceptance_id`（`acceptance-NNNN` 或 `null`；自动通过或人工 `accept` 后写入并保留）、`evaluation_terminated`（bool，默认 `false`；人工 `terminate` 后置 `true`）、`evaluation_waiting`（`"needs_human"` / `"execution_failed"` / `null`；质量型交人/技术耗尽等待人工时非空，人工继续时清空）。派生按顺序判定并保持重新派生稳定：
  1. `FAILED`：人工取消或 `evaluation_terminated == true`（终态优先于陈旧等待标记）；
  2. `DONE`：`evaluation_acceptance_id` 非空（即使最后一次尝试 `outcome` 曾为 `NEEDS_HUMAN`，人工 `accept` 后仍稳定 `DONE`）；自动 `PASS` 也同步写该标记；
  3. `NEEDS_HUMAN`：`evaluation_waiting` 非空（`"needs_human"` 质量型交人；`"execution_failed"` 技术重试耗尽）；
  4. `BLOCKED` / `RUNNING` 按依赖与进行中票判定；
  5. `READY`：依赖全部 `DONE`、无进行中尝试且 `evaluation_waiting == null`（首次待评价以及人工 `request_revision` / `retry_evaluation` 清空等待标记后稳定 `READY`，不会被陈旧 `NEEDS_HUMAN` 覆盖）；
  6. `TODO`：依赖尚未全部 `DONE` 且无终结失败依赖。
- 标记与人工决定、runner 返回的同步关系：`accept` 写 `evaluation_acceptance_id` 并清 `evaluation_waiting`；`terminate` 置 `evaluation_terminated = true` 并清 `evaluation_waiting`；`request_revision` / `retry_evaluation` 清 `evaluation_waiting`（`retry_evaluation` 另将 `attempt` 归零）；runner 质量型 `needs_human` 返回 `NEEDS_HUMAN` 并写 `evaluation_waiting = "needs_human"`；runner 技术失败返回 `FAIL_CONTRACT`，耗尽写 `evaluation_waiting = "execution_failed"`；自动 `PASS` 建立接受记录时写 `evaluation_acceptance_id`。

### 6.4 `P-REQUIREMENT` 的 `AcceptanceRecord` 门控

- **只有有效 `AcceptanceRecord` 才解锁 `P-REQUIREMENT`**：没有接受记录、只有方案文件、只有两份评审，或接受记录版本/哈希不符、损坏，均不解锁；`P-REQUIREMENT` 依赖 `P-EVALUATION` 完成且接受记录有效。
- 派发 `P-REQUIREMENT` 前调用 `resolve_accepted_proposal(run_dir)`：它选择接受记录（优先 `state.evaluation.current_acceptance_id`；独立调用取 `acceptances/acceptance-NNNN.json` 中数值序号最大者），并**必须把 `acceptance.proposal_revision_id` / `proposal_hash` 与当前最新方案修订比较**——当前最新修订为 `targets/proposal-0001-r*.md` 中 `revision_no` 最大者，且 `acceptance.proposal_hash == content_hash(最新快照文本) == content_hash(targets/<acceptance.proposal_revision_id>.md)`。若存在比接受记录更新的方案修订（例如 `targets/proposal-0001-r2.md` 已存在而接受记录/决定仍指向 r1），或哈希/版本不符，即使 r1 快照自身哈希匹配也必须 `raise EvaluationContractError`（过期接受记录），**不得退回旧 r1 快照放行，也不得把 r2 快照当作被 r1 接受记录接受的版本**。
- 若 `resolve_accepted_proposal` 抛 `EvaluationContractError`（含过期接受记录、缺失、哈希/版本不符、损坏），或 `state.evaluation.current_acceptance_id` 缺失/与记录不一致、`current_proposal_revision_id`/`current_proposal_hash` 与接受记录或最新快照不符，则任务置 `NEEDS_HUMAN`，追加 `config_error` 事件（`phase: "dispatch"`, `code: "ACCEPTANCE_INVALID"`, `message`），**不创建票**，flow 返回 `needs_human`。
- 需求输入必须明确携带：被接受的 proposal 版本（`proposal_revision_id`、`proposal_hash`、`proposal_path`、冻结快照全文）与 `AcceptanceRecord` 的 canonical JSON（含 `acceptance_id`、`acceptance_kind`、条件、豁免项与建议项），确保需求阶段消费的正是被接受的版本，而不是可变的 `artifacts/proposal.md` 副本。
- 若方案后来改了版本或哈希不匹配，旧接受记录失效，需重新评价；若需求规格已经产出后又发现要改已接受方案，应另走受控变更，不能偷偷替换其输入（E16）。
- 被接受方案是 r2 时，下游记录显示 r2 与完整历史，旧 r1 评审仍可读（E07）。

### 6.5 manifest / seal / 清理

- `manifest.json` 新增评价元信息并冻结：`{"cycle_id": "ecycle-0001", "policy_version": "se-evaluation-policy-v1", "template_version": "se.evaluation.report.v1", "checklist_version": "se-evaluation-checks-v1", "max_revisions": config.evaluation.max_revisions}`；运行开始后修改配置不影响本次运行。
- 封存时 `sealed_at` 最后写入；`targets/`、`evaluations/`、`acceptances/` 因不可变写入而天然保持历史；封存后不得再写评价记录；`se gc` 只删已 sealed 整 run（含三个新目录），不单独裁剪。
- 旧 `docs/`、`roles/` 对运行层仍然只读；`roles/` 快照进 `manifest.json` 时包含第 8 个角色 `evaluator`。

### 6.6 新增事件

编排器除既有事件外新增以下评价事件（均带共同信封 `seq` / `ts` / `run_id` / `event`，字段见 `spec-ui.md` §1.2）：

- `goal_snapshot_frozen`：`{"goal_id", "version", "content_hash", "path"}`（`P-GOAL` 冻结成功）。
- `evaluation_round_started`：`{"evaluation_id", "cycle_id", "round_no", "proposal_revision_id", "proposal_hash"}`（`request.json`/`input-snapshot.json` 写入）。
- `evaluation_review_completed`：`{"evaluation_id", "round_no", "seat", "review_id", "review_hash"}`（每席有效评审保存）。
- `evaluation_decision_recorded`：`{"evaluation_id", "round_no", "decision_id", "outcome", "rule_id", "reason_codes"}`（`decision.json` 写入）。
- `evaluation_author_revised`：`{"evaluation_id", "round_no", "proposal_revision_id", "proposal_hash", "parent_revision_id"}`（新修订快照写入）。
- `evaluation_acceptance_recorded`：`{"acceptance_id", "evaluation_id", "decision_id", "human_decision_id", "proposal_revision_id", "proposal_hash", "acceptance_kind"}`。
- `evaluation_human_decision_recorded`：`{"human_decision_id", "evaluation_id", "decision", "reason", "command_file"}`。
- `evaluation_terminated`：`{"evaluation_id", "human_decision_id", "reason"}`。

事件只追加供审计与页面时间线，不参与恢复与正式决定重算。

## 7. 人工决定与 `evaluation-decision` 命令

### 7.1 命令通道与形状

复用现有 `control/` 文件通道（D-019）：命令写成 `runs/<run-id>/control/<uuid>.json`，处理完成移入 `control/done/`，被拒移入 `control/rejected/<uuid>.json` 并写同 key 的 `<uuid>.reason.json`（字段 `{code, message, at}`）；`control/done/` 中文件名是唯一幂等键，被拒请求不占幂等键。阶段 4 才接页面表单；v1 不改 UI。

新增独立命令类型 `evaluation-decision`：

```json
{
  "type": "evaluation-decision",
  "evaluation_id": "eval-0001",
  "decision": "accept",
  "reason": "已确认取舍，接受该方案",
  "required_changes": ["需求阶段把离线冲突行为列为显式验收项"]
}
```

字段校验（`control.parse_command`）：

- `evaluation_id`：非空字符串；
- `decision`：枚举 `accept` / `request_revision` / `terminate` / `retry_evaluation`；
- `reason`：非空字符串；
- `required_changes`：list，元素为非空字符串（允许 `[]`）；缺失、非 list、非 str 或空字符串元素 → `InvalidCommand`（编排器侧拒绝 `INVALID_COMMAND`）；
- 未知字段忽略（与现有命令一致）。

### 7.2 前置语义校验与拒绝码

| code | 条件 |
|---|---|
| `INVALID_COMMAND` | 解析失败（缺字段、未知 decision、空 reason、`required_changes` 非法等） |
| `EVALUATION_NOT_FOUND` | 无匹配的 `evaluations/<id>/`，或 `state.evaluation` 缺失/当前指针无此评价 |
| `EVALUATION_NOT_WAITING_HUMAN` | `state.evaluation.waiting_human` 为空或 evaluation_id 不同（含已接受、已终止、正在运行） |
| `EVALUATION_NOT_EXECUTION_FAILED` | 质量型 `needs_human`（存在 `decision.json` 且 outcome `needs_human`）却提交 `retry_evaluation` |
| `EVALUATION_INCOMPLETE` | 等待原因为 `execution_failed`（无 `decision.json` outcome `needs_human`）却提交 `accept` 或 `request_revision`（未评价方案不可接受/退回） |
| `REQUEST_CHANGES_REQUIRED` | `decision == request_revision` 且 `required_changes` 为空 |
| `ACCEPT_CONDITIONS_REQUIRED` | `decision == accept` 且该轮 `decision.open_blocking_finding_ids` 非空却 `required_changes` 为空（带风险放行必须写明条件） |
| `TASK_RUNNING` | `P-EVALUATION` 任务或评价相关票仍为 `RUNNING` |

- 前置校验拒绝不改变任务 / run / 评价状态、不生成 HumanDecision / AcceptanceRecord，不占幂等键；文件移入 `control/rejected/`，可修改后重新提交。
- 等待类型适用性：`execution_failed` 只允许 `terminate` / `retry_evaluation`（`accept`/`request_revision` → `EVALUATION_INCOMPLETE`）；质量型 `needs_human` 允许 `accept` / `request_revision` / `terminate`（`retry_evaluation` → `EVALUATION_NOT_EXECUTION_FAILED`）。CONTRACT §8 讨论的通用等待状态不匹配（`EVALUATION_INVALID_STATE`）按等待原因细化为上述两个专用码，不另输出通用码；`request_revision` 仅对质量型 `needs_human` 有效，对 `execution_failed` 由 `EVALUATION_INCOMPLETE` 拒绝（先 `retry_evaluation` 完成评价）。

### 7.3 四类决定的语义与效果

- 有效命令先追加 `HumanDecision`：序号按**周期/run 全局唯一**分配——统计整个周期内 `evaluations/*/human-decisions/hd-NNNN.json` 已有决定总数（跨全部 `eval-id`；按 `hd-NNNN` 去重，`.md` 报告同号配对不额外计数）+ 1，格式 `hd-%04d`；不同评价轮次共享同一序列，绝不重复；原子写 `human-decisions/hd-NNNN.json` 与程序生成的 `hd-NNNN.md`，永不覆盖已有文件；`automation_decision_id` 取对应 `decision.json` 的 `decision_id`（执行失败无 decision 时为 `null`）。
- **`accept`**：
  - 读取并校验该轮 `decision.json`（必须存在）；`acceptance_kind = human_waiver`（若 `decision.open_blocking_finding_ids` 非空）否则 `human`。
  - 逐项生成 `waived_blocking_findings`：对每个 open blocking finding（来自该轮 reviews 或 `request.prior_blocking_findings`）记录 `finding_id`、`seat`、`claim`、`risk`（固定取 `finding.claim`）、`reason`（命令 reason）、`conditions`（`required_changes`）；`conditions = required_changes`；`advisory_findings` 来自本轮评审建议项；`goal_ref` 来自 `request.goal_ref`；`proposal_revision_id` / `proposal_hash` 来自 `decision.target`；`accepted_at` 为当时 UTC ISO-8601。
  - 原子写下一个 `acceptances/acceptance-NNNN.json`（不可变）；更新 `state.evaluation`：`status = "accepted"`、`waiting_human = null`、`current_acceptance_id`、`last_decision_id`、追加 `human_decision_ids`；更新 `P-EVALUATION` 任务标记：`evaluation_acceptance_id = acceptance_id`、`evaluation_waiting = null`、`evaluation_terminated = false`，任务稳定派生为 `DONE`（重派生不回退 `NEEDS_HUMAN`）并重算下游，解锁 `P-REQUIREMENT`；非 `paused` 时恢复 `running` 并写 `run_status_changed`。
  - 事件：`evaluation_human_decision_recorded`、`evaluation_acceptance_recorded`（以及必要的 `run_status_changed`）。
  - 自动决定保持不变，不把自动结论改成“通过”；自动结果、原始意见、豁免与接受记录并存。
- **`request_revision`**：
  - `required_changes` 非空；`extra_revisions = 1`、`waivers = []`、`conditions = []`。
  - 更新 `state.evaluation`：`status = "running"`、`waiting_human = null`；`budget_adjustments` 追加 `{"human_decision_id", "extra_revisions": 1, "evaluation_id", "at"}`；追加 `human_decision_ids`；更新 `P-EVALUATION` 任务标记：`evaluation_waiting = null`、`evaluation_acceptance_id = null`、`evaluation_terminated = false`，任务稳定派生为 `READY`（不置 `DONE`），下游继续阻塞；非 `paused` 时恢复 `running`。
  - 运行器下次 attempt 检测到该轮存在待处理的 `request_revision` 人工决定且尚无 `author-response.json` 时，执行作者修订步骤（使用 `required_changes` + 该轮 open blocking findings 组成指令，不覆盖原 `revision-request.json`）；新修订照常评价（E14）；有效 `max_revisions = plan.max_revisions + sum(human-decisions 的 extra_revisions)`；旧轮次保留。判定待处理决定时按编号逆序跳过不改变质量结论与修订要求的 `retry_evaluation`；它在作者修订恢复成功之前只是重试技术失败，不遮蔽更早的 `request_revision`。若最新非 `retry_evaluation` 人工决定为 `accept` / `terminate` 或不存在 `request_revision`，则仍不派发作者修订并返回质量型 `NEEDS_HUMAN`。
  - 事件：`evaluation_human_decision_recorded`（以及必要的 `run_status_changed`）。
- **`terminate`**：
  - `extra_revisions = 0`、`required_changes` 可为 `[]`、`conditions = []`。
  - 更新 `state.evaluation`：`status = "terminated"`、`waiting_human = null`、追加 `human_decision_ids`；更新 `P-EVALUATION` 任务标记：`evaluation_terminated = true`、`evaluation_waiting = null`、`evaluation_acceptance_id = null`，任务稳定派生为 `FAILED`（重派生保持 `FAILED`），下游 recompute → `BLOCKED`；已保存的方案、评审、决定与人工决定全部保留不删除。
  - run 置 `failed`：清空 `queue`/`running`、记 `failed_at`；事件 `evaluation_human_decision_recorded`、`evaluation_terminated`、`run_status_changed`（to `failed`）、`run_failed`（`phase: "human_terminate"`，带 reason）；不派发任何下游；命令移入 `done/` 后按 `pending_seal` 机制封存（封存后无写入）；早期规划阶段不强改 `artifacts/` 草稿为 frozen（避免缺文件），保留草稿并封存；`terminate` 为终态，优先于 `paused`。自动规则本身从未输出终止（E18）。
- **`retry_evaluation`**：
  - 仅当 `waiting_human.reason == "execution_failed"`（无质量型 `decision.json`）允许；`extra_revisions = 0`、`waivers = []`；不改方案、不消耗修改预算、不视为质量通过。
  - 更新 `state.evaluation`：`waiting_human = null`、`status = "running"`、追加 `human_decision_ids`；更新 `P-EVALUATION` 任务标记：`evaluation_waiting = null`、`evaluation_acceptance_id = null`、`evaluation_terminated = false`、`attempt = 0`（重置技术 attempt 预算；保留旧 `attempts[]` 与旧失败票，下一 `attempt_no = len(attempts) + 1`），任务稳定派生为 `READY`（重派生不回退 `NEEDS_HUMAN`）；非 `paused` 时恢复 `running`；运行器下次 attempt 复用已校验保存的有效评审并重试缺失/失败席位。
  - 若该轮此前存在尚未完成的 `request_revision`（作者修订技术失败耗尽了 attempt 预算），`retry_evaluation` 清空等待标记并归零 attempt 后，运行器在下一 attempt 必须按 `request_revision` 的 `required_changes`、open blocking findings 与 `human_decision_id` 恢复作者修订；恢复成功后照常进入下一轮评价，并用同一 `request_revision` 决定完成校验绑定。
  - 事件：`evaluation_human_decision_recorded`（以及必要的 `run_status_changed`）。

### 7.4 幂等、暂停兼容与旧命令

- **幂等**：`control/done/` 已有同名文件视为已处理并跳过；重复投递同一评审结果/任务收到重复决定不产生多个有效决定、不重复扣预算；状态已改变后的重复 `evaluation-decision` 被拒为 `EVALUATION_NOT_WAITING_HUMAN`，不生成第二份 `HumanDecision` 或 `AcceptanceRecord`（E17）。
- **与 `pause` / `resume` 兼容**：`state.status == "paused"` 或显式暂停时，评价命令仍可更新任务 / 评价状态与保存记录，但不把 run 切回 `running`、不派发新票，直到显式 `resume`；`terminate` 的 `failed` 优先于 `paused`。
- **与 `adjudicate` 兼容**：`evaluation-decision` 是独立命令类型，不复用 `adjudicate` 的 `accept|reject|retry` 枚举；旧 `adjudicate` 只对 `NEEDS_HUMAN` 的任务项生效（编码/文档/讨论票），不改变其语义。
- **两个 `NEEDS_HUMAN` → `paused`**：评价任务进入 `NEEDS_HUMAN` 计入现有全局双杀计数；同时 2 个任务项 `NEEDS_HUMAN` 触发 run `paused`，停止派发新票，运行中票跑完；人工处理裁决后须显式 `resume`。
- 等待人时保持等待，不自动超时放行。
- 旧 #33–#37 控制命令与回归语义全部保持不变。

## 8. 评价报告模板 `se.evaluation.report.v1`

### 8.1 固定 YAML 头

每份 `evaluation.md` 文件开头固定使用以下三个字段（字段名与顺序不变，值随评价变化）：

```yaml
report_type: evaluation
report_version: se.evaluation.report.v1
evaluation_id: eval-0001
```

随后空行、固定一级标题 `# 多智能体评价报告`，正文固定为下面八节；标题文字和顺序不随结论或轮次改变。

### 8.2 固定八节模板

````markdown
# 多智能体评价报告

## 1. 本轮评价是什么

| 项目 | 内容 |
|---|---|
| 运行编号 | <run-id> |
| 评价编号 | <eval-0001> |
| 评价周期 | <ecycle-0001> |
| 轮次 | <本轮序号；周期开始前已用修改次数> |
| 方案名称与修订 | <proposal-0001 r2> |
| 方案内容哈希 | <已验证的方案完整哈希；报告显示形式和原件定位在模板实现中固定> |
| 目标快照版本 | <版本和哈希> |
| 评价计划与规则版本 | <冻结的计划、全局规则、检查表版本> |
| 需求与范围评审 | <该席位的评审记录编号和版本；齐全后写正式保存的值，技术重试只在调用记录中留痕> |
| 技术可行性与风险评审 | <该席位的评审记录编号和版本> |
| 交付与验证评审 | <该席位的评审记录编号和版本> |
| 本报告模板版本 | se.evaluation.report.v1 |

## 2. 自动结论与下一步

| 项目 | 内容 |
|---|---|
| 自动结论 | <通过 / 退回修改 / 等待人工决定> |
| 触发原因 | <规则原因代码及中文解释> |
| 下一步 | <建立接受记录 / 按修改要求出新方案版本 / 等待哪个人决定什么> |
| 决定编号 | <decision-id> |

## 3. 需要处理的问题

### 3.1 尚未解决的必须修改项

| 问题编号 | 提出席位 | 问题 | 依据 | 要求怎样修改 | 当前状态 |
|---|---|---|---|---|---|
| <finding-id> | <需求与范围 / 技术可行性与风险 / 交付与验证> | <claim> | <依据摘要，详细引文在对应席位小节> | <required_change> | <未解决> |

没有时写“无。”。

### 3.2 建议项

| 问题编号 | 提出席位 | 问题 | 依据 | 建议怎样考虑 | 当前状态 |
|---|---|---|---|---|---|
| <finding-id> | <提出席位> | <claim> | <依据摘要，详细引文在对应席位小节> | <required_change，作为建议不阻断> | <当前状态> |

没有时写“无。”。建议不进入自动通过或退回的计算。

## 4. 待人工决定

没有待决事项时写“无。”。有则每个待决问题固定列出：

1. **要决定什么。** <decision question>
2. **为什么需要人决定。** <取舍、实质争议、无进展或预算用尽的具体原因>
3. **可选处理。** <每个选项及其代价；有几个就列几个，不改变字段>
4. **自动评价已经确定的结论。** <哪些意见仍记录在案，不因人选另一项而改写>
5. **如果接受风险，要留下什么条件。** <条件；没有则写“无。”>

等待决定时，第 2 节仍然只写自动结果为“等待人工决定”，不写成已通过。人作出决定后另存人工决定，不回写这一节。

## 5. 各评审席位的意见

### 5.1 需求与范围

<该席位全部正式发现项。每条按下面的固定字段排列；没有则写“无。”。>

#### <finding-id>

- 类型：<必须修改 / 建议>
- 问题种类：<fixable / owner_decision / 建议项分类>
- 方案位置：<修订号、章节、原句摘录；缺整节时按规则标明>
- 观察与问题：<claim>
- 依据：<evidence，逐条列出来源、引用与必要说明>
- 为什么是问题：<rationale>
- 缺少的材料：<missing_material；不涉及则写“无。”>
- 要求怎样修改：<required_change>
- 对应目标或规则：<affected_goal_or_rule>
- 当前状态：<open / resolved / withdrawn / waived 的固定中文显示>
- 关联的旧问题：<finding-id；首次提出写“无。”>

### 5.2 技术可行性与风险

<按 5.1 的固定字段列出本席位的全部发现项；没有则写“无。”。>

### 5.3 交付与验证

<按 5.1 的固定字段列出本席位的全部发现项；没有则写“无。”。>

三个席位分别列出。其他席位提出的同一主题只出现在各自来源下，不在这里合并成一段“共同意见”。

## 6. 与上一轮相比

### 6.1 旧问题复核

| 旧问题编号 | 本轮复核结果 | 是否关闭 | 原评审席位的说明 |
|---|---|---|---|
| <finding-id> | <已解决 / 仍未解决 / 撤回 / 已豁免> | <是 / 否> | <evidence 与理由> |

首次评价没有旧问题时写“首次评价，无旧问题。”。新提出的问题不塞进这张表，列在 6.2。

### 6.2 本轮新发现的问题

<只列本轮新提出的 finding-id；没有写“无。”。>

### 6.3 作者异议与评审回应

<有异议时写原问题编号、作者主张与依据、原评审回应与依据；没有写“无。”。>

### 6.4 修改次数

- 周期内已进行的方案修改：<数字>
- 默认上限：<数字>
- 剩余：<数字>
- 人工追加或调整：<记录编号和数字；没有写“无。”>

## 7. 决定依据与待补事项

- 规则用到的输入：<三份评审、决定和历史记录的编号或版本>
- 规则程序版本：<版本>
- 触发结论的规则：<规则编号及命中条件，不用模型自评代替>
- 技术失败：<有无；有则列调用或失败记录编号，不混作方案缺陷>
- 证据不足：<具体问题；没有写“无。”>
- 作者未回应或材料未到：<具体问题；没有写“无。”>

这里记录的是输入、结构化意见和规则依据，不要求、不展示模型隐藏思考过程。

## 8. 去哪里核对原件

| 原件 | 位置或记录编号 | 版本或哈希 |
|---|---|---|
| 本轮请求 | <.../request.json> | <...> |
| 需求与范围评审 | <.../reviews/requirement.json> | <...> |
| 技术可行性与风险评审 | <.../reviews/feasibility.json> | <...> |
| 交付与验证评审 | <.../reviews/delivery.json> | <...> |
| 自动决定 | <.../decision.json> | <...> |
| 修改要求 | <... 或“不适用”> | <... 或“不适用”> |
| 作者回应 | <... 或“不适用”> | <... 或“不适用”> |
| 人工决定 | <记录编号和路径；没有写“无。”> | <...> |
| 相关调用记录 | <可按评审编号或关联编号查询的定位；没有写“无。”> | <... 或“不适用”> |
````

### 8.3 固定字段、排序与空值规则

- **空值固定写法**：没有内容的节保留标题并写“无。”；本轮不适用的固定字段写“不适用”；固定的行、字段和章节始终存在。缺少必要数据不能写成“无。”或“不适用”，应视为报告生成失败并说明缺了什么，不生成看似完整的正式报告。
- **同一字段承载变化内容**：方案、问题、引文、理由、修改要求只能填入固定位置；**不得自行增加章节、标题或小节**，不出现“综合评价”“最终建议”“模型投票结果”等模板之外章节；不把不同发现合并或删短；第 5 节保留完整引文与理由，问题编号必须能回到原件。
- **固定顺序**：第 3 节先列必须修改项，再列建议项；同一类内按提出席位顺序“需求与范围、技术可行性与风险、交付与验证”，同一席内按 finding_id 升序。第 5 节始终按三个固定席位排列，不按返回先后或意见多少重排；每席内 finding_id 升序。第 6.1 节每条 prior_finding_reviews 按 seat 顺序 + finding_id 排序。
- **固定用词**：自动结论只用“通过”“退回修改”“等待人工决定”三种显示；问题类型只用“必须修改”“建议”；状态映射固定中文（`open` → 待处理/未解决，`resolved` → 已解决，`withdrawn` → 撤回，`waived` → 已豁免），复核结果映射 `resolved` → 已解决、`unresolved` → 仍未解决、`withdrawn` → 撤回、`waived` → 已豁免，是否关闭只用“是 / 否”。不让模型临时换说法。
- **固定内容映射**：
  - 第 1 节：轮次行同时含 `round_no` 与 `revisions_used`（例如 `<round_no>；周期开始前已用修改次数 <revisions_used>`）；方案行 `<proposal_id> r<revision_no>`；目标行含 `goal_ref.version` 与 `content_hash`；评价计划行含 `plan_id`、`policy_version`、`checklist_version` 与 `plan_ref.content_hash`；三席评审行含 `review_id` 与评审哈希 `sha256:<canonical_hash(review)>`；模板版本固定 `se.evaluation.report.v1`。
  - 第 2 节：自动结论只写三种中文显示；触发原因含 `reason_code` 及中文解释；下一步对应 `accept` / `revise` / `needs_human`；决定编号取 `decision_id`。等待人工决定时第 2 节只能写“等待人工决定”，不能写通过。
  - 第 3.1 节表列为 `问题编号 | 提出席位 | 问题 | 依据 | 要求怎样修改 | 当前状态`；3.2 节表列为 `问题编号 | 提出席位 | 问题 | 依据 | 建议怎样考虑 | 当前状态`；依据摘要可缩短，详细引文在第 5 节；无则“无。”。
  - 第 4 节：`outcome != needs_human` 且没有 pending human 时写“无。”；`outcome == needs_human` 时按固定五项编号（`**要决定什么。**` / `**为什么需要人决定。**` / `**可选处理。**` / `**自动评价已经确定的结论。**` / `**如果接受风险，要留下什么条件。**`）输出，五项都存在；已有 `human_decisions` 时本报告仍按自动结论展示，不回写自动结果。
  - 第 5 节固定三小节 `### 5.1 需求与范围`、`### 5.2 技术可行性与风险`、`### 5.3 交付与验证`；每席列该席全部 findings（固定字段：类型、问题种类、方案位置、观察与问题、依据、为什么是问题、缺少的材料、要求怎样修改、对应目标或规则、当前状态、关联的旧问题）；缺字段写“无。”；不合并跨席意见。
  - 第 6 节：6.1 表列固定；首次评价（无 `prior_finding_reviews` 且 `round_no == 1`）写“首次评价，无旧问题。”；6.2 只列本轮新 finding IDs，无写“无。”；6.3 从 `author_response` 的 `disputed` / `needs_human` 项与对应 prior review 生成，无写“无。”；6.4 固定四行：`- 周期内已进行的方案修改：<revisions_used>`、`- 默认上限：<max_revisions>`、`- 剩余：<revisions_remaining>`、`- 人工追加或调整：<human_decisions / budget_adjustments 派生的记录编号和数字；没有写“无。”>`。
  - 第 7 节固定六项（规则用到的输入、规则程序版本、触发结论的规则、技术失败、证据不足、作者未回应或材料未到）；`tech_failures` 列出引用或写“无。”；不能写模型隐藏思考；证据不足/未回应没有可核实依据时写“无。”，不可编造占位。
  - 第 8 节表固定行：本轮请求、需求与范围评审、技术可行性与风险评审、交付与验证评审、自动决定、修改要求、作者回应、人工决定、相关调用记录；列相对路径（如 `evaluations/<eval-id>/request.json`、`evaluations/<eval-id>/reviews/<seat>.json`、`evaluations/<eval-id>/decision.json`）；不适用写“不适用”；没有写“无。”；带版本或哈希。

### 8.4 报告生成、确定性与错误条件（E19 / E20）

- 公开签名：`render_evaluation_report(request, reviews, decision, *, tech_failures=(), human_decisions=(), budget_adjustments=()) -> str`；纯函数，不写文件，不返回部分文本/占位。
- 渲染前校验（任一失败 `raise EvaluationReportError`）：`validate_record("evaluation_request", request)`；`reviews` 为长度 3 的 list 或 seat→review mapping，按固定席位顺序；每条 review 通过 `validate_record("review", ...)` 且 `evaluation_id` / `cycle_id` / `round_no` / `target` 与 request 匹配、`plan_ref` 与 `request.plan_ref` 匹配；`decision` 通过 `validate_record("decision", ...)` 且 `evaluation_id` / `cycle_id` / `round_no` / `target` / `decision_id` 与 request 匹配；`request["template_version"] == REPORT_TEMPLATE_VERSION` 且 `plan["template_version"] == request["template_version"]`（decision 无模板版本字段；request/plan/冻结常量一致）；request 内 goal/plan/proposal 哈希一致性校验（同 §4.5）。任何缺失、版本或哈希不符都不得渲染。
- 报告由普通模板程序 `render_evaluation_report` 生成，不增加额外模型总结；相同输入生成逐字节相同文本；**不包含当前时间、随机数**；模板版本随评价计划在运行开始时冻结，首轮、返工轮与等待人的报告使用同一版本；升级版式必须使用新模板版本，不能热替换、不能手改已生成报告。
- 报告不是人工编辑入口；人认为结论需改变就追加人工决定；人发现排版错误就按结构化原件重新生成展示，不手改文字改变裁决。
- **E20 错误条件**：生成所需字段缺失、版本/哈希不符、请求/评审/决定/计划引用不一致，或 `request.template_version` 与运行冻结的 `REPORT_TEMPLATE_VERSION`（`se.evaluation.report.v1`）不一致时，`render_evaluation_report` 必须 `raise EvaluationReportError`；不得返回部分文本、不得补占位文字放行，调用方不得写正式 `evaluation.md`；renderer 为纯函数，不写文件。
- 只有三份评审齐全并形成正式决定后才生成报告；技术重试、结构校验失败与候选稿不写成正式报告。

## 9. 可观测性、日志与指标

### 9.1 记录的事实

- **运行事实**：评价轮次、规则版本、计划/检查表/模板版本、各席位模型与提示模板版本、耗时、token/费用、技术重试次数、等待人的时间、人工追加预算记录；实际配置在运行启动时冻结，可关联到底层模型版本变化。
- **业务事实**：首轮是否通过、阻断项按席位/类别分布、修订后关闭多少旧问题、新增多少、是否无进展、是否交人、人是否推翻自动建议或豁免、接受的风险与后续结果。
- 原始评审与决定不可改；页面统计和实验指标从这些事实重新计算，标明统计口径与版本。通过率不能单独作为质量；需同时看未解决阻断项、下游返工、交付质量、总成本与时间。
- v1 不根据评价数据自动调整提示词、模型或规则。

### 9.2 状态、事件与调用日志的分工

- `state.json.evaluation` 只记进度、指针、预算与等待状态；`events.jsonl` 只追加事实供审计/时间线；正式业务记录在 `targets/`、`evaluations/`、`acceptances/`。
- 原始模型响应、耗时、token 保留在现有调用日志与 `logs/<ticket-id>/`；正式决定只依赖已校验保存的评审记录。
- 每张评审票、作者修订票都落成可审计票（`id` 见 §10.4），包含 `input_hash`、`evidence`、`system`、`prompt`、`schema`、`response_kind`；无效评审的票状态为 `FAILED`（`FAIL_CONTRACT`），不留作正式评审。

## 10. 公共 API、Runner 与配置

### 10.1 `se.evaluation` 公开 API

新域包 `src/se/evaluation/`；公开 API 只在包根 `__init__.py` 暴露，其余在 `_internal/`（CLAUDE.md #3）。`se.evaluation` 公开符号：

- 常量：`EVALUATION_SEATS = ("requirement", "feasibility", "delivery")`、`SEAT_LABELS`、`POLICY_VERSION = "se-evaluation-policy-v1"`、`CHECKLIST_VERSION = "se-evaluation-checks-v1"`、`REPORT_TEMPLATE_VERSION = "se.evaluation.report.v1"`、`MAX_REVISIONS = 2`、`SCHEMA_VERSIONS`、`HUMAN_DECISION_TYPES = ("accept", "request_revision", "terminate", "retry_evaluation")`、`REASON_CODES`。
- 模型/校验：`EvaluationContractError(ValueError)`、`ImmutabilityError(ValueError)`、`content_hash(text: str) -> str`、`canonical_hash(value) -> str`、`version_of(value) -> str`、`validate_record(kind: str, record) -> None`、`default_evaluation_plan(max_revisions: int = 2) -> dict`。
- 规则：`decide_round(round_input: Mapping) -> dict`、`build_revision_request(decision, reviews, prior_findings=()) -> dict`、`validate_review_against_request(review, request, prior_findings=()) -> None`。
- 报告：`EvaluationReportError(ValueError)`、`render_evaluation_report(request, reviews, decision, *, tech_failures=(), human_decisions=(), budget_adjustments=()) -> str`。
- 提示词/契约：`GOAL_OUTPUT_SCHEMA`、`REVIEW_OUTPUT_SCHEMA`、`REVISION_AUTHOR_OUTPUT_SCHEMA`、`evaluator_system_prompt(seat: str) -> str`、`goal_request(idea: str, *, run_dir=None) -> dict`、`author_revision_request(...) -> dict`。
- Runner/存储：`freeze_goal_snapshot(run_dir, goal_payload) -> dict`、`freeze_proposal_snapshot(run_dir, text, revision_no=1, proposal_id="proposal-0001") -> dict`、`load_goal_snapshot(run_dir) -> dict`、`resolve_accepted_proposal(run_dir) -> dict`、`EvaluationRunner`。

### 10.2 提示词与输出 schema

- `evaluator_system_prompt(seat: str) -> str`：从 `roles/evaluator/prompt.md` 提取对应标记块（归一 CRLF）；缺块或未知 seat `raise ValueError`。`roles/evaluator/output.schema.json` 为严格 object JSON Schema（`title`、`type: "object"`、`additionalProperties: false`，required 顶层字段为 `schema_version`、`review_id`、`evaluation_id`、`cycle_id`、`round_no`、`seat`、`target`、`plan_ref`、`status`、`findings`、`prior_finding_reviews`、`notes`），可被 `se.roles.load_roles()["evaluator"]` 读取。
- `GOAL_OUTPUT_SCHEMA`：严格匹配 GoalSnapshot 字段（`schema_version` 用 `enum: ["se.evaluation.goal.v1"]`）；`REVIEW_OUTPUT_SCHEMA`：严格匹配 Review 顶层与嵌套字段，`additionalProperties: false`；`REVISION_AUTHOR_OUTPUT_SCHEMA = {"type":"object","properties":{"proposal_content":{"type":"string","minLength":1,"pattern":"\\S"},"author_response":{"type":"object"}},"required":["proposal_content","author_response"],"additionalProperties":false}`。
- `goal_request(idea, *, run_dir=None) -> {"system","prompt","schema"}`：system 提取 `roles/pm/prompt.md` 的 P-GOAL 块；prompt 含 idea、只读上游 `artifacts/discussion.md`（若存在）与返回 JSON 说明。
- `author_revision_request(*, idea, request, revision_request=None, human_decision=None, prior_proposal_text, new_revision_id, run_dir=None) -> {"system","prompt","schema"}`：system 提取 `roles/pm/prompt.md` 的 `author-revision` 块；prompt 含修改要求/人工指令、原提案全文与输出 JSON 形状说明。
- 长方案分段作者协议为内部恢复机制：按可配置字符预算把待修订方案切成只含完整标记节的片段，逐段请求 `{"part_content": <该节正文>}` 并在临时断点保存已校验的片段；每段请求的 prompt 必须显式声明当前片段字符预算与待修订片段原长度，并要求 `part_content` 非空且不超过该预算、在预算内保留既有有效内容，输出 schema 对 `part_content` 声明与预算相等的 `maxLength`；每段 `part_content` 须为非空字符串且长度不超过片段预算，空内容、超限或额外字段显式 `FAIL_CONTRACT`，不写半成品。所有片段成功后另发一次元数据请求 `{"author_response": <AuthorResponse>}`，由运行器按原节序拼回新方案（标题始终独占一行）、校验冻结快照哈希和全部回应绑定，再走既有正式落盘。短方案保持一次输出；provider 的 `finish_reason=length` 等失败不折叠为成功，失败票保留并被下次 attempt 重试，已完成的片段可复用，损坏断点原字节保留且失败，最终由既有 attempt 预算决定是否升级人工。
- 输出 schema 的严格校验最终由 `validate_record` 承担（JSON Schema 用于 provider/角色输出引导）。

### 10.3 运行器 `EvaluationRunner` 与冻结存储

公开类 `EvaluationRunner`，构造（关键字参数，可实现添加默认值）：

```python
EvaluationRunner(*, run_dir: str | Path, idea: str = "", dispatch: Callable[[dict], Mapping],
                 gate: Callable[[], bool] | None = None, max_revisions: int = 2,
                 run_id: str | None = None, task_id: str = "P-EVALUATION",
                 attempt_no: int = 1, author_revision_chunk_chars: int = 8000)
```

- `dispatch(ticket) -> Mapping` 契约：ticket 为 dict，包含 `id, task_id, attempt_no, node_id, kind:"doc", role, executor:"direct", status:"QUEUED", input_hash, evidence, system, prompt, schema` 及评价字段；返回 `{"ok": bool, "payload": Mapping|None, "error": str?}`。Runner 不写 `state.json` / `events.jsonl`（由编排器负责）；`gate()` 每次 dispatch 前调用，返回 `False` 时安全停止返回 `"PAUSED"`（保留已写记录）。
- `run_attempt() -> str` 返回闭集：`"PASS" | "NEEDS_HUMAN" | "FAIL_CONTRACT" | "PAUSED"`。`NEEDS_HUMAN` 仅用于质量型 `Decision.outcome == "needs_human"`；`FAIL_CONTRACT` 表示技术失败（调用失败/无效评审/锚点不符/哈希不符/作者响应非法），技术失败即使重试耗尽也返回 `FAIL_CONTRACT`（由编排层置任务 `NEEDS_HUMAN`、`evaluation_waiting = "execution_failed"` 与 `evaluation.status = execution_failed`）；保留已校验保存的有效评审与已冻结快照；不写 `decision.json`；由编排层按任务 attempt 预算重试，耗尽后人工 `retry_evaluation`。
- 行为：
  1. **读取/冻结输入**：初始 goal 从 `run_dir/targets/goal.json` 读取并校验（缺/非法 `raise EvaluationContractError`）；`freeze_goal_snapshot(run_dir, payload)` 在不存在时原子写 `targets/goal.json`（已存在同内容幂等，不同内容 raise）。初始 proposal 从 `run_dir/artifacts/proposal.md` 读文本；`freeze_proposal_snapshot(run_dir, text, 1)` 写 `targets/proposal-0001-r1.md`（同内容幂等）；r1 已存在时以快照为准并校验/覆盖副本为快照。写 `evaluations/eval-0001/plan.json`（`default_evaluation_plan(max_revisions)`；幂等，不同内容 raise 不可变错误）。
  2. **每轮 n**（从现有 plans/decision 判续跑，`evaluation_id = f"eval-{n:04d}"`）：每轮都写 `evaluations/<eval-id>/plan.json`，内容与首轮 `default_evaluation_plan(max_revisions)` 完全相同（相同 `plan_id` / canonical hash，已存在同内容幂等，不同内容 raise）；确定当前最新 proposal revision（最新 `targets/proposal-0001-r{r}.md`），`revisions_used = r - 1`（人工追加预算由 `human-decisions` 的 `extra_revisions` 累加计入 `max_revisions`）。
     - 该轮已有 `decision.json`：`pass` → 确保 `acceptance` 存在（幂等）并返回 `PASS`；`needs_human` → 检查 `human-decisions/` 是否有待处理 `request_revision`（按编号从新到旧读取并校验 `evaluation_id`，跳过 `retry_evaluation`，取第一条其他决定；仅当它为 `request_revision` 时视为待处理）：有则检查/执行作者修订步骤后开下一轮，否则返回 `NEEDS_HUMAN`；`revise` → 检查作者修订步骤产物（`author-response.json` 与下一修订快照 `targets/proposal-0001-r{revision_no+1}.md`）：两者均已存在且校验通过 → 继续下一轮（复用，不重复调用）；缺任一 → 执行作者修订步骤补齐缺失项（见 §10.3 行为 3 的部分状态规则）；其他/损坏 → `raise EvaluationContractError` 或 `FAIL_CONTRACT`。
     - **已有 `author-response.json` 的校验**：运行器在把它放入下一轮请求、进入作者修订步骤或调用规则前，必须校验 `validate_record("author_response", ...)`、`cycle_id` 一致、`evaluation_id`/`round_no` 为提出修改要求的轮次（`eval-{round_no-1}`/`round_no-1`）、`proposal_revision_id` 为期望的下一修订、且 items 的 `finding_id` 集合恰好等于该轮 `revision-request.items`（或人工 `request_revision` 对应的该轮 `decision.open_blocking_finding_ids`）的 finding ID 集合；任一不符在写新轮 `request.json`/评审/决定/接受记录或派发票之前返回 `FAIL_CONTRACT`（不得把非法回应带入 `decide_round`，不得产生通过/接受）。
     - 该轮尚无 decision：构造/读取 `request.json`（已存在则校验与当前 goal/plan/proposal/prior findings 一致，否则 `FAIL_CONTRACT`/不可变错误）；`prior_blocking_findings` 为上一轮 `decision.open_blocking_finding_ids` 对应 finding 记录（从上一轮 reviews/requests 查找，`status open`），第一轮 `[]`；`author_response` 为上一轮 `author-response.json`（若存在）否则 `None`。原子写 `request.json` 与 `input-snapshot.json`（不可覆盖；同内容幂等，不同内容 raise）。
     - 对每席按固定顺序 `requirement, feasibility, delivery`：若 `reviews/<seat>.json` 已存在且严格校验（`validate_record("review", ...)` + 与当前 request target/plan/round 一致 + `prior_finding_reviews` 覆盖本席 prior open blocking）→ 复用不重新调用；否则 gate 检查；构造票：
       - 评审票：`id = f"{task_id}-a{attempt_no}-{evaluation_id}-{seat}-try{try_no}"`、`task_id`、`attempt_no`、`node_id="N_evaluation"`、`kind="doc"`、`role="evaluator"`、`executor="direct"`、`status="QUEUED"`、`evaluation_id`、`cycle_id`、`round_no`、`evaluation_seat=seat`、`target={"proposal_revision_id","content_hash"}`、`plan_ref`、`prior_blocking_findings`（本席 prior open blocking findings）、`request`、`system=evaluator_system_prompt(seat)`、`prompt`（包含当前目标方案 `proposal_revision_id` 与精确 `content_hash`、request 摘要/本席 prior 项/作者回应/完整 proposal 原文的数据区，且**不含本轮其他席位任何输出**）、`schema=REVIEW_OUTPUT_SCHEMA`、`response_kind="evaluation_review"`、`technical_try=try_no`；`input_hash = sha256(canonical JSON ticket without input_hash)`。调用 dispatch；校验 result `ok`、payload 通过 `validate_record("review", payload)` 且与当前 seat/evaluation_id/cycle_id/round_no/target/plan_ref 一致、findings 锚点合法、`prior_finding_reviews` 覆盖（E12）、`review_id` 正确；通过 → 原子写 `reviews/<seat>.json`；失败/异常 → 返回 `FAIL_CONTRACT`（不保存该无效 review，已保存其他席保留）。每张成功评审 dispatch 的 `technical_try` 记录技术尝试；runner 不重复调用已保存的席。
     - 三份齐全 → `decide_round`；若 `execution_status != "complete"` → 返回 `FAIL_CONTRACT`。
     - 按 outcome：`pass` → 原子写 `decision.json`；`render_evaluation_report` 并原子写 `evaluation.md`；创建 `acceptances/acceptance-0001.json`（`acceptance_kind: "auto"`、`waived_blocking_findings: []`、`conditions: []`，`advisory_findings` 来自 reviews/decision；已有同内容幂等）→ 返回 `PASS`（编排器收到后同步 `task.evaluation_acceptance_id = acceptance_id` 并按 §6.3 派生 `DONE`）。`revise` → 写 `decision.json`；`build_revision_request` → 写 `evaluation.md` 与 `revision-request.json`；执行作者修订步骤；成功进入下一轮；作者失败返回 `FAIL_CONTRACT`（已写记录保留，下次 attempt 不重复写/调用，继续作者修订）。`needs_human` → 写 `decision.json`；render 并写 `evaluation.md` → 返回 `NEEDS_HUMAN`。
   3. **作者修订步骤**：修订请求来源为该轮 `revision-request.json`（outcome `revise`）或人工决定 `request_revision`（outcome `needs_human` 且人要求再改；用其 `required_changes` + 该轮 open blocking findings 组成指令，可构建临时概念但不覆盖原文件）。**目标新修订号** `new = 发起该次修改要求的轮次请求目标方案 revision_no + 1`（如 r1 → r2；不因已有更新快照而跳到 r+2）；新 `revision_id` / 路径 `targets/proposal-0001-r{new}.md`。**失败保真**：评价 dispatch 的底层失败（provider `kind` / `status_code` / `message` / `attempts` / `finish_reason`，含截断 `finish_reason=length`，或返回非 Mapping、信封/payload 校验失败）必须保留在 `state.tickets[].error`、`state.tickets[].provider_error`（仅 provider 失败）与 `ticket_finished` / `outcome_derived` 事件中，不得统一折叠为 `evaluation envelope invalid`。**部分状态规则**：`author-response.json` 与 `targets/<new_revision_id>.md` 都已存在且校验通过 → 视为已完成（幂等，不重复调用），并清理临时 `author-draft.json`；缺任一 → 执行本步骤补齐：
     - 快照已存在、`author-response.json` 缺失：按既有快照 `new` 构造作者票（`proposal_revision_id=new`），校验返回 `proposal_content` 的 `content_hash` 等于已有快照内容哈希（不得覆盖/改写已有快照；不一致返回 `FAIL_CONTRACT`），校验 `author_response`（归属/覆盖），只写缺失的 `author-response.json`，不新建 r+1 快照；
     - `author-response.json` 已存在、快照缺失：先按上述规则校验已有回应（不符返回 `FAIL_CONTRACT`），按 `new` 派作者票，校验返回 `proposal_content` 与回应覆盖，写缺失快照 `targets/<new_revision_id>.md` 并更新 `artifacts/proposal.md` 副本；已有回应不覆盖；
     - 两者均缺失：正常派作者票一次，校验通过后原子写 `author-response.json` 与 `targets/<new_revision_id>.md` 并更新 `artifacts/proposal.md`；
     - 已有 `author-response.json` 但 `proposal_revision_id != new_revision_id` 或覆盖/归属非法 → `FAIL_CONTRACT`。构造作者票：短方案沿用 `kind="doc"`、`role="pm"`、`executor="direct"`、`response_kind="evaluation_revision"`、`proposal_revision_id`（新）、`revision_request`、`prior_proposal`（当前文本）、`target`（新父修订信息）、`system`/`prompt`/`schema=REVISION_AUTHOR_OUTPUT_SCHEMA`、`input_hash`；长于 `author_revision_chunk_chars` 的方案改用分段作者票 `response_kind="evaluation_author_part"`（带 `evaluation_part_no` / `evaluation_part_total`，只要求该节 `part_content`）和完成后元数据票 `response_kind="evaluation_author_meta"`（只要求 `author_response`）。分段断点 `author-draft.json` 绑定轮次、修订 ID、原方案哈希、字符预算、每节标题/原哈希/已校验正文；每次 attempt 校验断点并跳过已完成段，dispatch 失败原样保留失败票；全段齐全后校验拼装结果仍等于待修订方案原文结构并计算快照哈希，再单独派元数据票。无论单次或分段，最终都按同一契约校验：`proposal_content` 通过 proposal 基本校验（frontmatter 起始 `---` + `doc_id:` / `type: proposal` / `doc_status:` / `version:` / `depends_on:` / `author_role: pm` / `created_at:` 与四节 `## Context` / `## Proposed Solution` / `## ROI` / `## 决策依据`；不修改内容，哈希按原文本），`author_response` 通过 `validate_record("author_response", ...)` 且 items 覆盖要求 finding IDs；失败返回 `FAIL_CONTRACT` 不写正式回应或快照。校验通过：原子写 `evaluations/<eval-id>/author-response.json`（不可覆盖）与 `targets/<new_revision_id>.md`（不可覆盖），把 `artifacts/proposal.md` 原子更新为相同内容（当前可读副本）并清理临时断点；然后下一轮；新轮 `request.proposal` 指向新快照，`prior_blocking_findings` 为上一轮 open blocking findings，`author_response` 为上一轮（提出修改要求轮次）的 `author-response.json`。
  4. **不可变性**：所有冻结记录采用 atomic temp+fsync+replace；目标存在时同内容（canonical）幂等返回，不同内容 `raise EvaluationContractError` / `ImmutabilityError`，不覆盖。有效 `max_revisions` = `plan.max_revisions + sum(extra_revisions in human-decisions)`。
  5. `resolve_accepted_proposal(run_dir)`：
     - **选择接受记录**：若 `state.json` 存在且 `state.evaluation.current_acceptance_id` 非空，加载 `acceptances/<current_acceptance_id>.json`（记录不存在即 `raise`）；独立调用且无 state 指针时，取 `acceptances/acceptance-NNNN.json` 中数值序号最大者（按数值而非字典序）；无记录 `raise`。随后 `validate_record("acceptance_record", record)`；且记录内 `acceptance_id` 必须等于被选中的指针/文件名（`state.evaluation.current_acceptance_id` 或 `acceptance-NNNN`），不一致 `raise EvaluationContractError`；`state.json` 存在时若 `state.evaluation` 缺失或 `current_acceptance_id` 指向不符也 `raise`。
     - **确定当前最新方案修订**：扫描 `targets/proposal-0001-r*.md`，按文件名解析 `revision_no` 取最大值（r1、r2 …；至少存在 r1）；对应 `revision_id = f"proposal-0001-r{max_no}"`，读取最新快照文本 `latest_text` 并计算 `latest_hash = content_hash(latest_text)`。
     - **过期/版本/哈希一致性比较**：要求 `acceptance.proposal_revision_id == 最新 revision_id` 且 `acceptance.proposal_hash == latest_hash` 且 `acceptance.proposal_path == f"targets/{acceptance.proposal_revision_id}.md"` 且 `content_hash(targets/<acceptance.proposal_revision_id>.md 文本) == acceptance.proposal_hash`。若存在更新修订（例如 r2 快照存在但接受记录指向 r1），即使 r1 快照哈希与接受记录一致，也必须 `raise EvaluationContractError`（stale acceptance）；不得回退读取旧 r1 快照作为当前输入。若 `state.evaluation` 存在且其 `current_proposal_revision_id` / `current_proposal_hash` 与最新修订/接受记录不一致，也 `raise`。
     - **目标一致**：`targets/goal.json` 必须存在、通过 `validate_record("goal_snapshot", ...)`，且其 `goal_id`、`version_of`、`canonical_hash` 与 `acceptance.goal_ref` 的 `goal_id` / `version` / `content_hash` 一致；`path` 为 `targets/goal.json`。
     - **返回**：`{"acceptance": record, "proposal": proposal_ref, "proposal_text": latest_text, "goal": goal_ref}`；其中 `proposal` 为冻结 `ProposalRevision` 引用（`proposal_id` / `revision_id` / `revision_no` / `path` / `content_hash` / `parent_revision_id`），`goal_ref` 为 GoalSnapshot ref。任何缺失、过期、哈希/版本不符或损坏 `raise EvaluationContractError`。
- 冻结存储 helper：`freeze_goal_snapshot(run_dir, goal_payload) -> dict` 校验并原子写 `targets/goal.json`、返回冻结后的 `GoalSnapshot` 记录（已存在同内容幂等，不同内容 raise）；`load_goal_snapshot(run_dir) -> dict` 读取并校验返回 `GoalSnapshot`；`freeze_proposal_snapshot(run_dir, text, revision_no=1, proposal_id="proposal-0001") -> dict` 原子写 `targets/<revision_id>.md` 并返回 `ProposalRevision` 记录（r1 的 parent 为 null，rN 的 parent 指向 r(N-1)；同内容幂等，不同内容 raise）。技术尝试号 `technical_try` / `try_no` 在同一轮同一席位同一任务 attempt 内从 1 递增；同一轮同席重试只留在票/调用记录中，不生成第二份正式评审；新任务 attempt 的票 ID 带新 `attempt_no`，旧失败票保留。

### 10.4 配置

`se.toml` 新增配置节 `[evaluation]`，对应 `_EvaluationConfig(max_revisions: int = 2, checklist_version: str = "se-evaluation-checks-v1", author_revision_chunk_chars: int = 8000)`，加入 `Config.evaluation` 构建与校验（`max_revisions` 非负整数、`checklist_version` 非空字符串、`author_revision_chunk_chars` 正整数）：

| 键 | 默认值 | 说明 |
|---|---|---|
| `evaluation.max_revisions` | `2` | 业务修改预算上限，不可为负；0 表示仅一次评价，不改稿 |
| `evaluation.checklist_version` | `se-evaluation-checks-v1` | 检查表版本，冻结进计划 |
| `evaluation.author_revision_chunk_chars` | `8000` | 长方案作者修订的单次片段字符上限（正整数；远低于旧长方案一次性输出量，可按输出预算再调小） |

缺少 `se.toml` 时使用默认值；非法配置启动/加载即拒绝。

## 11. 测试与验收标准

### 11.1 规则与契约验收规则 E01–E20

以下每条都是可验收的显式规则：测试用固定假评审、离线假 provider / 假 CLI / 临时 git，不以模型自由发挥是否碰巧合意为通过标准。

- **E01**：场景：三份评审完整、有效、绑定同一目标与计划、无阻断项，仅有 `advisory` 建议。预期：`decide_round` 命中 `R4`，输出 `outcome = pass`、`reason_codes = ["PASS_NO_OPEN_BLOCKING"]`；建议项保留在 `advisory_finding_ids` 与报告中但不阻断；通过后建立自动接受记录（`acceptance_kind = auto`）。
- **E02**：场景：第一轮一条 `fixable` `blocking`，另外两席无阻断。预期：规则命中 `R7`，输出 `revise` / `REVISE_BLOCKING_FINDINGS`；`build_revision_request` 生成修改要求；不产出接受记录。
- **E03**：场景：两席无阻断、一席有有效且未解决的 `blocking`。预期：同样不通过（`revise` 或后续规则对应的 `needs_human`）；不存在多数放行、没有按票数表决。
- **E04**：场景：存在 `blocking` 且 `kind = owner_decision`（即使其他项可改）。预期：`R2` 直接输出 `needs_human` / `HUMAN_OWNER_DECISION`，明确为需要取舍。
- **E05**：场景：少一份评审、调用超时、字段缺失、版本/哈希错或结构非法。预期：`decide_round` 返回 `execution_status = incomplete` 且 `errors` 非空；不生成 `decision.json` / outcome；运行器返回 `FAIL_CONTRACT` 并转技术重试，不产生接受记录。
- **E06**：场景：某席评审技术重试耗尽（attempt 预算用尽）。预期：评价未完成并停在待处理状态（`state.evaluation.status = execution_failed`，`waiting_human.reason = execution_failed`，无质量型 `decision.json`）；任务 `NEEDS_HUMAN`，下游不启动；不消耗业务修改轮数（`revisions_used` 不变）；人可 `retry_evaluation`，不能 `accept`（`EVALUATION_INCOMPLETE`）。
- **E07**：场景：r1 有阻断；r2 作者逐条回应（`fixed`），原评审在 `prior_finding_reviews` 确认 `resolved` 且无新阻断。预期：r2 评价 `R4` → `pass`；生成自动接受记录，`proposal_revision_id = proposal-0001-r2` 且 `proposal_hash` 与 `targets/proposal-0001-r2.md` 一致，指向 r2 的评价决定；旧 r1 评审仍可读。
- **E08**：场景：r2 关闭一条旧阻断但新提一条阻断（有实质进展）。预期：closed 数量 > 0，预算允许时走 `R7` 继续 `revise`，不因新增问题误判无进展；新 finding 使用新 ID，旧 finding 保留。
- **E09**：场景：r2 没有关闭任何旧阻断（原评审仍 `unresolved`）。预期：即使预算还有也命中 `R5` → `needs_human` / `HUMAN_NO_PROGRESS`，不继续自动往返。
- **E10**：场景：连续两次修改（r2、r3，`revisions_used == max_revisions == 2`）后仍有一条有效未解决阻断；且最后一次复核（r3 轮）至少关闭（`resolved` 或 `withdrawn`）了 1 条旧阻断，因此 R5 不命中，同时 `open_blocking` 仍非空（这是 R6 可达的精确条件：有进展但仍有阻断且预算耗尽）。预期：命中 `R6` → `needs_human` / `HUMAN_REVISION_BUDGET_EXHAUSTED`；不自动豁免、不自动通过。
- **E11**：场景：作者对旧意见 `disputed`，原评审在复核中维持 `unresolved`。预期：命中 `R3` → `needs_human` / `HUMAN_DISPUTE_UNRESOLVED`；不靠再问另一个模型投票解决。
- **E12**：场景：复核者漏写某条旧阻断项的 `prior_finding_reviews` 结论（或写错 finding/seat）。预期：`decide_round` 返回 `execution_status = incomplete`（完整性校验失败），该席位重试；不把遗漏当 `resolved`/关闭，不生成决定。
- **E13**：场景：人在 `needs_human` 时 `accept` 带风险放行部分阻断项并写条件。预期：原自动 `decision.json` 与评审保持不变；生成 `HumanDecision`（`decision = accept`，`waivers` 列出全部 open blocking 及 `reason`/`accepted_risk`/`conditions`）与 `AcceptanceRecord`（`acceptance_kind = human_waiver`，`waived_blocking_findings` 非空，`conditions` 来自 `required_changes`）；下游收到该接受记录。
- **E14**：场景：人在 `needs_human` 时 `request_revision` 并明确增加一次修改预算。预期：追加 `HumanDecision`（`extra_revisions = 1`、`required_changes` 非空）与 `state.evaluation.budget_adjustments` 记录；有效 `max_revisions = plan.max_revisions + 1`；作者产出新修订并照常进入下一轮评价；旧轮数与旧记录保留。
- **E15**：场景：人在待决定时一直未操作。预期：`state.evaluation.status = waiting_human`、`state.json` 等待状态保持；不自动同意、不默认放行、不自动派发新票（计时器可提醒或改派，但不产生 `pass` 或接受记录）。
- **E16**：场景：`targets/` 已有 r2 方案快照，却拿 r1 的评价决定或 r1 接受记录消费（或拿 r2 方案配 r1 哈希）。预期：`resolve_accepted_proposal` 选择接受记录后与**当前最新 revision（r2）**比较 `proposal_revision_id` / `proposal_hash`；因接受记录指向 r1 或哈希不符而 `raise EvaluationContractError`（即使 r1 快照自身哈希匹配，也不得退回旧 r1 快照放行）；`P-REQUIREMENT` 门控报 `ACCEPTANCE_INVALID` 且不创建票；必须重新评价 r2 并取得指向 r2 的新接受记录。
- **E17**：场景：同一评审结果被重复投递，或任务/控制命令重复收到同一决定。预期：幂等处理；不产生多个有效 `decision.json` / 接受记录，不重复扣预算；`control/done/` 同名文件跳过；状态已变化后的重复命令被拒 `EVALUATION_NOT_WAITING_HUMAN`。
- **E18**：场景：人决定终止（`terminate`）。预期：`state.evaluation.status = terminated`；`P-EVALUATION` 任务 `FAILED`、下游 `BLOCKED`；不再派发下游；全部历史（快照、评审、决定、人工决定）保留；run `failed` 且 `run_failed.phase = human_terminate`、事件 `evaluation_terminated`；自动规则从未输出 `terminate`。
- **E19**：场景：通过、退回修改、等待人工决定三种结论，以及首次评价与返工后评价各生成一份报告。预期：全部使用 `se.evaluation.report.v1`；固定 YAML 头三行、固定一级标题与八个二级章节的文字和顺序完全一致，固定字段/表格/排序齐全；无内容节写“无。”、不适用字段写“不适用”；变的只有值；相同输入重复渲染逐字节相同，不出现模板之外章节。
- **E20**：场景：生成报告所需字段缺失、版本哈希不符、评审/决定与请求不一致，或 `request.template_version` 与运行冻结的模板版本不一致。预期：`render_evaluation_report` `raise EvaluationReportError`；不返回部分文本、不补占位文字放行；调用方不写正式 `evaluation.md`；其余记录不被改动。

### 11.2 文件、Schema、不可变性与报告验收

- 正式保存的三份评审、决定、修改要求、作者回应、人工决定与接受记录都能按声明 schema 校验（`validate_record` 全通过）；任何非法字段/枚举/版本均被拒绝。
- 每条阻断项可追溯到具体方案修订、目标锚点（如 `DC-01` / `CON-01`）或规则依据；每个决定可追溯到对应三份评审、规则版本与计划哈希。
- 同一轮重跑不覆盖已封存旧轮次；修改方案不改写旧方案哈希；`targets/proposal-0001-r1.md` 字节永不因新修订改变；`decision.json`、`evaluation.md`、`acceptances/` 不可覆盖。
- `state.json.evaluation` 中进度与决定/接受 ID 指向的记录存在且一致；缺失/损坏不被解释为通过。
- 请求三席时，任一评审提示中均不含本轮其他席位结果（按 ticket prompt 文本断言）。
- 每份 `evaluation.md` 通过固定模板契约检查：标题、八节、固定字段、空值规则与排序符合冻结版本；问题、结论、依据与同轮 JSON 一一对应；不出现模板之外章节或被改写引文；同输入重复排版相同；升级模板必须改变版本号且旧报告字节不被覆盖。
- 所有写入只发生在运行目录和受控产物位置；不修改原始目标或历史版本；`artifacts/proposal.md` 仅为当前可读副本，篡改它不影响冻结快照与下游校验。
- 技术失败不消耗业务修改预算；`max_revisions` 默认值为 2 的配置在计划与运行器中均生效；人工追加预算单独记录且可追溯。
- `P-EVALUATION` 任务状态可稳定重派生：`accept` 写 `evaluation_acceptance_id` 后重新派生仍 `DONE`；`terminate` 置 `evaluation_terminated = true` 后仍 `FAILED`；`request_revision` / `retry_evaluation` 清空 `evaluation_waiting` 后仍 `READY`；质量型交人 `"needs_human"` 与技术耗尽 `"execution_failed"` 均派生 `NEEDS_HUMAN`；技术失败尝试 outcome 为 `FAIL_CONTRACT`（非 `NEEDS_HUMAN`）。
- 每轮 `<eval-id>/plan.json` 内容与首轮相同（相同 canonical hash / `plan_ref.content_hash`）；`hd-NNNN` 在周期/run 内跨 `evaluations/*/human-decisions/` 全局唯一递增。

### 11.3 集成与端到端验收（离线）

至少跑通两条离线确定性路径（评审模型由测试替身提供固定结构化返回）：

1. **一次通过路径**：讨论 → `P-GOAL` 冻结 `goal.json` → 建设方案 r1 → 三席独立评审通过 → `decision.json` + `evaluation.md` → `acceptance-0001.json` → `P-REQUIREMENT` 收到且只收到被接受的 proposal 版本与 `AcceptanceRecord` → 原有主链继续到 `P-TASK`。
2. **有返工再通过路径**：r1 被退回（`revise`）→ `revision-request.json` 与 `author-response.json` 保存 → r2 冻结为新快照 → 原席位复核关闭旧问题 → r2 `pass` → 下游记录显示 r2 与完整历史，旧 r1 评审仍可读。

另外用测试替身覆盖：返工耗尽 → `needs_human`、`owner_decision` 直接交人、无进展提前停、人工 `accept` 豁免、`terminate`、`retry_evaluation`、评审技术失败与重试耗尽，不能只验证最快乐路径；被拒绝/未被接受的 proposal 不得启动下游。真实模型联调只用于检查评审表达是否有用、守约与锚点准确性，不替代规则状态断言；本工单及阶段 3.2 的验证全部离线。

## 12. 非目标与后续阶段边界

- 阶段 4 才实现完整页面、在线人工表单与展示；v1 只保证 `targets/`、`evaluations/`、`acceptances/` 与事件足以支撑页面读取（评的是哪版方案、依据哪版目标/规则、三席各说了什么、每条意见依据、上一轮解决情况、为何通过/停下、谁豁免什么、下游允许使用哪版），**不改 UI**。
- v1 不实现崩溃恢复与运维清理的复杂机制；已有封存/清理语义覆盖新目录（`se gc` 整 run 删除）。
- 本规格不替代 `spec-execution.md`、`spec-doc-contracts.md`、`spec-orchestrator.md`、`spec-runtime.md`、`spec-ui.md`、`spec-infra.md`；各文件同步保留旧 7 角色行为与旧命令语义，只在评价相关处按 D-105 ~ D-109 扩展。
