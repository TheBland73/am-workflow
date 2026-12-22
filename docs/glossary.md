# 术语表（GLOSSARY）

> **规则**
> 1. 一个概念只能有一个名字。代码、文档、前端、数据库、prompt 里必须同词同义。
> 2. 新词先在这里登记，再进代码。**这里没有的词，不许出现在 spec 和代码里。**
> 3. 已确认的条目永不删除。改了含义就新增一条，旧条目标 `superseded by G-0xx`。
> 4. 客户/老师/别人的说法（比如"任务订单""指挥节点"）记在"别名"列，不作为正式名。
> 5. 状态：`待确认` → 第一次进 spec 时改 `已定`。

## 两层，别混（最容易犯的错）

| | **开发层** | **运行层** |
|---|---|---|
| 是什么 | 我和 agent 现在正在干的：把这套系统写出来 | 系统写好后，它调度 agent 去改一个真实项目 |
| 文档谁产 | 本人写在 `docs/` 下的 spec | 系统自己生成那 9 类契约 |
| 一份活叫 | **工单** G-21 | **任务项** G-49（它每次执行调用才是**票** G-50） |
| 变更记录叫 | `DEVLOG.md` + `git log` | `changelog.md`（双层，代码生成） |
| 验收靠 | 跑测试、人点一下 | 探针 G-03 + 门 G-05 |

> **写任何设计文档之前先问一句：这句话说的是哪一层？**
> 运行层的词（票、探针、门、返工、熔断、changelog）不许拿去讲开发层的活。

## 词表

| ID | 中文 | 英文 / 代码名 | 定义（能判定的一句话） | 别名 / 别写成 | 出处 | 状态 |
|---|---|---|---|---|---|---|
| G-01 | 域 | domain | 本文档体系里的一个决策单元，对应 `docs/` 下一个文件 | 模块（≠域） | 本文档体系 | 待确认 |
| G-02 | 票 | ticket | **仅运行层**：一张可独立派发、独立验收、独立回滚的工作单，对应 task.md 里的一行及其元数据 | 任务、task、work item（开发层的活不叫票，见 G-21） | L245-280 | superseded by G-50 |
| G-03 | 探针 | probe | 一段只认退出码 / 客观输出的确定性检测（跑测试、跑 lint、跑 e2e），不含任何模型判断 | 检查、检测 | L437-445、L508-509 | 待确认 |
| G-04 | 用例 / TC | test case | test.md 里一条带 ID、前置条件、输入、可观察断言、执行命令的验收项 | 测试项 | L115-154 | 待确认 |
| G-05 | 门 | gate | `GATESNODE`：一次质量门控，由若干探针组成；过不去就分流到返工 | 检查点、关卡 | L636-647 | 待确认 |
| G-06 | 返工 | rework | 失败后回滚到干净状态、重新执行这张票（不是打补丁） | 修复、修改 | L462-482 | 待确认 |
| G-07 | 熔断 | circuit breaker | 达到重试上限后强制停机，把票标 `needs_human` 并停下等人工裁决 | 重试上限、放弃 | L505-507 | 待确认 |
| G-08 | 现场包 | context package | 返工时只打包三样：原始票 + 代码 diff + 错误证据 | 上下文、上下文包 | L470-474 | 待确认 |
| G-09 | 漂移 | drift | 执行体越出允许范围（改了不该改的文件）或偏离当前票的验收标准 | 跑偏、越界 | L495-509 | 待确认 |
| G-10 | 岗位 | slot | 图上一个方块所代表的"动作 / 工位"语义；**不等于**某个 agent 个体 | 节点（≠岗位） | L704-792 | 待确认 |
| G-11 | 双子图 | Twin Graph | 左 Task Graph（业务任务）+ 右 Logic Graph（控制流）的一对视图，共享同一份状态 | 双图、编排图 | L615-651 | 待确认 |
| G-12 | 角色 | role | 一个 agent 的岗位定义（Planner / Coder / Tester / Reviewer / Fixer …） | agent（≠角色，一个角色可被多个实例占） | L13-15 | 待确认 |
| G-13 | 装备 | loadout | 绑定在角色上的 tool / skill / mcp / 模型的组合 | 配置、挂载 | L334-336 | 待确认 |
| G-14 | 人工介入 | HITL | Human-in-the-loop：必须由人给结论的节点或时刻 | 人工、审批 | L31 | 待确认 |
| G-15 | 输入包 | input package | 派发一张票时喂给角色的最小充分输入（票 + 设计章节 + 用例 + 允许改的文件） | prompt、上下文 | L462-482、L245-280 | 待确认 |
| G-16 | 输出契约 | output contract | 角色必须返回的 JSON Schema 对象；解析失败即算一次失败 | 结构化输出、返回格式 | L468、L94-101 | 待确认 |
| G-17 | 被试 | subject | v1 用来验证系统能干活的那个真实项目 | 样本、demo 项目 | A 域定义 | 待确认 |
| G-18 | 线 | vertical slice | 一条从输入到产出、能独立跑通的最小端到端路径 | 竖线、主流程 | 本文档体系 | 待确认 |
| G-19 | 开发层 | dev layer | 把本系统写出来的过程与产物，人主导、人验收 | 三件套层（不准确） | 本文档体系 | 待确认 |
| G-20 | 运行层 | runtime layer | 系统跑起来之后，调度 agent 去改一个真实项目的过程与产物 | 产品层、AutoPilot、真正跑的时候 | 本文档体系 | 待确认 |
| G-21 | 工单 | dev ticket | **仅开发层**：一张活，一个会话能做完，有明确的"做完"标志（不是 run 出来的任务） | 票（错）、任务（错）、ticket（错） | 本文档体系 | 待确认 |
| G-22 | 编排器 | orchestrator | 运行层唯一的状态写入者与调度进程：读图、取票、派发、收结果、写状态、启动对账 | 调度进程（别名）、Controller（别名，指编排器内的纯代码判定循环，不是独立组件） | B 域本次 / D-021、D-047 | 待确认 |
| G-23 | 执行器 | executor | 执行一张票的适配层统称；v1 含 CLI agent、直调模型与规划执行器（G-77），类别由票型决定（D-037、D-092） | runner（别名） | B0 / D-008、D-009、D-092 | 待确认 |
| G-24 | 编码票 | coding ticket | 产出会使被试项目文件发生改动的票，交给外包 CLI 执行 | 写文件类票 | B0 / D-008 | 待确认 |
| G-25 | 文档票 | doc ticket | 产出是判断或文本、不修改被试项目文件的票，由自研直调模型执行 | 判断类票 | B0 / D-008 | 待确认 |
| G-26 | 工作树 | worktree | 从被试项目仓库 `main` 拉出的独立 git 工作区，一票一个，票结束即删 | 分支目录、沙箱（不准确） | B4 / D-011、D-016 | 待确认 |
| G-27 | 事件日志 | event log | 只追加的 `events.jsonl`，记录运行事件，只供审计与 UI，不参与恢复；每行带同源 `seq`（D-070） | 应用日志（≠）、event sourcing（≠）、重放源（≠） | B6 / D-013、D-070 | 待确认 |
| G-28 | 状态真源 | source of truth | 唯一可据以判定票 / 图状态的持久化对象；v1 是 `state.json` | 状态文件、真相 | D-007 | 待确认 |
| G-29 | 运行实例 | run | 一次从输入想法到产物的完整执行，对应一个 `runs/<run-id>/` 目录，结束后封存 | 任务、job（别名） | B 域本次 / D-015 | 待确认 |
| G-30 | 启动对账 | startup reconciliation | 编排器启动时依据 `state.json` 与 git 状态修正中断票、清理 worktree / 孤儿进程的动作 | 恢复（≠完整恢复） | B6 / D-013 | 待确认 |
| G-31 | 控制面 | control plane | 人 / UI 向运行实例下达暂停、继续、重跑、裁决的通道；v1 为 `control/` 下四个 JSON 命令文件，处理完成进 `control/done/`，被拒进 `control/rejected/`（不占幂等键） | 控制接口、API（不准确） | D-019、D-072 | 待确认 |
| G-32 | 白名单 | allowed_files | 一张票允许改动的文件集合；派发时声明，回收时用 git diff 校验 | 权限（≠通用权限） | B4 / D-017 | 待确认 |
| G-33 | 假模型提供方 | fake provider | 返回预置结构化结果、不调用真实模型的 `ModelProvider` 实现，用于离线可复现测试 | mock、stub | G / Q-20 | 待确认 |
| G-34 | 端口 | port | 一个可替换的能力边界；v1 四个：执行器 / 模型 / 票源 / 代码工作区 | 接口、adapter（别名） | B5 / D-012 | 待确认 |
| G-35 | 封存 | seal | run 结束后将目录置为只读、禁止续写；重跑必须新建 run-id | 归档、冻结 | B 域本次 / D-015 | 待确认 |
| G-36 | 能力清单 | capabilities | `role.yaml` 里中立的权限词表（`fs:read` / `fs:write` / `shell` / `network` / `mcp:<name>`），由执行器 adapter 映射为 harness 参数，未识别的条目视为不授予 | 权限配置、allowedTools（≠，后者是 harness 原生） | D-025 | superseded by G-47（旧称“能力清单”） |
| G-37 | 输出信封 | envelope | agent 必须返回的统一外层对象 `{files_modified, evidence, payload, self_report}`，不含 `status` | OutputContract（信封是它的一部分，不是同义词） | D-026 | 待确认 |
| G-38 | 载荷 | payload | 信封里由角色专属 schema 定义的内容（Reviewer 的分项 rubric、Coder 的改动说明） | 输出、结果（太泛） | D-026 | 待确认 |
| G-39 | 自述 | self_report | agent 对自己工作的文字描述；只进日志与 UI，永不参与判定 | reason、说明 | D-027 | 待确认 |
| G-40 | 输入切片 | input slice | 输入包中按锚点精准抽出的一个片段（`ticket` / `design_section` / `test_cases` / `allowed_files` / `prior_diff` / `prior_evidence`） | 上下文块 | D-036 | superseded by G-46（旧称“输入切片”） |
| G-41 | 发言 | utterance | 讨论阶段中一个角色在一轮里提交的一条结构化记录 `{claim, evidence, risk, response_to, stop}`，无 `evidence` 的 `claim` 判无效 | 消息、回复 | D-035 | 待确认 |
| G-42 | 未决项 | open_question | 讨论未收敛时留下的待决问题，必须写明问题 / 各方立场 / 默认选择 / 复查触发条件 / 复查人 | TODO（≠，TODO 不要求默认选择） | D-035 | 待确认 |
| G-43 | 派生状态 | derived status | 编排器根据退出码、diff、探针与 schema 校验算出的票状态；不是 agent 返回值 | 自报状态（≠） | D-027 | 待确认 |
| G-44 | 讨论记录 | discussion.md | 讨论阶段逐轮追加的产物，末尾必须含 `open_questions` 一节；缺该节即产物不合格 | 聊天记录（≠） | D-035 | 待确认 |
| G-45 | 票型 | ticket kind | 运行层票的分类，决定执行器类别与切片适用条件；v1 四值：`coding` / `test-code` / `doc` / `discussion` | 任务类型、票类型（不准确） | D-037、D-041 | 待确认 |
| G-46 | 切片段 | input slice | 输入包中按 `role.yaml.inputs` 声明、由编排器抽出的一段材料；v1 八名封闭词表：`ticket` / `design_section` / `test_cases` / `discussion_transcript` / `prior_diff` / `prior_evidence` / `upstream` / `diff`；`allowed_files` 不单列，收进 `ticket` | 输入切片（G-40，旧称）、上下文块 | D-036、D-041 | 待确认 |
| G-47 | 能力词表 | capability set | `role.yaml.capabilities` 可取的封闭词表：`fs:read` / `fs:write` / `shell` / `network` / `mcp:<name>`；未知词条启动即拒绝；direct 角色必须为空 | 能力清单（G-36，旧称）、权限配置、allowedTools（≠，后者是 harness 原生） | D-025、D-041 | 待确认 |
| G-48 | 测试代码票 | test-code ticket | 编码票的一种：产出包含测试代码文件，输入含 `test_cases` 切片段；由 Coder 执行，`test.md` 对它只读 | 测试票、test ticket | D-038、D-041 | 待确认 |
| G-49 | 任务项 | task item | 运行层的业务单位：`task.md` 的一行或一个文档阶段产物；承载依赖、`allowed_files`、锚点与尝试次数，按剧本展开成票链 | 任务、ticket（≠）、票（≠，票是一次执行调用） | D-042 | 待确认 |
| G-50 | 票 | ticket | 一次执行器调用及其完整输入输出；`cli` 类为独立子进程，`direct` 类在编排器进程内执行（D-092）；票状态是唯一持久化的执行状态 | 工作项（≠）、任务项（≠）、G-02 旧义（superseded） | D-042、D-092 | 待确认 |
| G-51 | 流程模板 | workflow | `graph.json` 里冻结的节点、边与剧本集合；run 初始化从代码内置模板复制 | 图（太泛）、剧本（子集，≠） | D-043、D-044 | 待确认 |
| G-52 | 剧本 | playbook | `workflow` 里一个有名字的子图，定义任务项从进入到终结经过的节点顺序，并声明首次 / 返工入口 | 子图（别名）、流程图（太泛） | D-044、D-052 | 待确认 |
| G-53 | 尝试 | attempt | 一个任务项完整走一遍剧本的一次执行；默认上限 3 次，失败即丢弃，最后一次失败进隔离区 | 轮次、retry（≠，retry 是控制命令） | D-052、D-053 | 待确认 |
| G-54 | 隔离区 | quarantine | 任务项耗尽尝试后保留的只读 worktree，仅供人裁决；永不作为自动返工的起点 | 沙箱（≠）、备份 | D-056 | 待确认 |
| G-55 | 两段式冻结 | two-phase freeze | run 初始化冻结流程模板与规划任务项；`task.md` 校验通过后一次性追加 coding / test-code 任务项并封存任务区 | 冻结（太泛）、动态图（≠） | D-043 | 待确认 |
| G-56 | 任务状态 | task status | 由票链与依赖派生、由编排器写入 `state.json.tasks[].status` 的任务项状态；取值 `TODO/READY/RUNNING/BLOCKED/DONE/FAILED/NEEDS_HUMAN`（7 值，封闭集合） | 票状态（≠）、文档 status（≠） | D-046；A7 | 已定 |
| G-57 | 运行状态 | run status | 编排器“现在还能不能派活”的汇总：`running/paused/needs_human/completed/failed`；不等同于票状态或任务状态 | 票状态（≠）、任务状态（≠） | D-057 | 待确认 |
| G-58 | 配置错误 | config error | 因输入 / 配置不满足可派发条件而无法开跑的错误；不消耗尝试；启动期致命、派发期置 `NEEDS_HUMAN` | 执行失败（≠）、票失败（≠） | D-058 | 待确认 |
| G-59 | 人工接受 | human accept | `adjudicate accept` 的人工覆盖：编码票合并隔离区、文档票接受已校验产物，记入事件与 changelog | 通过、approve（≠，本系统无审批闸门） | D-056 | 待确认 |
| G-60 | 内容哈希版本 | content-hash version | 文档版本 = 规范化正文的 SHA-256 前 8 位小写十六进制；`depends_on`、`upstream` 引用、输入包哈希三处同一算法，不引入递增计数器 | 版本号（≠，不是递增整数）、revision | D-069 | 待确认 |
| G-61 | 文档三态 | doc status | 文档状态只取 `draft` / `approved` / `frozen`，序列化为 `doc:draft` 等；只有编排器按写入校验、审查通过、run 封存推进，人不直接改 | 文档状态机、六态（v1 已删减）、票状态（≠） | D-061 | 待确认 |
| G-62 | 产物布局 | artifact layout | 运行层产物固定在 `runs/<run-id>/artifacts/`：九类文件平铺 + `review/<task-id>.md` 子目录；除 `CHANGELOG.md` 外全小写，不得新增其他子目录 | 文档目录、输出目录 | D-063 | 待确认 |
| G-63 | changelog 双文件 | changelog pair | `changelog.ndjson` 是唯一真源（一行一条 JSON，只追加，代码写）；`CHANGELOG.md` 是封存时由代码汇总生成的只读派生物 | 变更日志、change log（别名） | D-068 | 待确认 |
| G-64 | 决策依据 | decision basis | `proposal.md` 中记录为什么做、收益是否覆盖成本、接受哪些风险的段落；取代原 `Decision Request`，不是审批闸门 | 审批请求（≠）、Decision Request（旧称） | D-060 | 待确认 |
| G-65 | 任务项元数据行 | task-item metadata line | `task.md` 任务项行内注释，固定承载 `id` / `kind` / `deps` / `design-section` / `test-cases` / `allowed-files` / `retry-limit` / `scope`；`phase` 从标题派生 | 任务行、task line | D-044、D-045、D-065 | 待确认 |
| G-66 | JQA Audit | JQA Audit | 工具节点名（探针 / 退出码），**不是角色**；`Junior-QA` / `Senior-QA` 只是岗位别名（G-10），v1 角色固定 7 个 | 第 8 个角色（错）、junior-qa 角色（错） | D-030；A12 | 已定 |
| G-67 | 任务项 ID | task_id | 任务项的唯一标识，形态如 `T2.1`；控制命令的 `task_id` 字段只填这个值 | 票 ID（≠） | D-042；A14 | 已定 |
| G-68 | 票 ID | ticket_id | 一次执行器调用的唯一标识，形态 `<task-id>-a<attempt>-<node-id>`，如 `T2.1-a1-N_code`；不得填进控制命令的 `task_id` | 任务项 ID（≠）、T2.1（错） | D-042；A14 | 已定 |
| G-69 | 封存门 | seal gate | `manifest.json.sealed_at` 非空后，UI 写端点返回 `409 RUN_SEALED`、编排器拒绝启动该 run 的基础设施门；只读 manifest，不读 state | 语义判断（≠）、解封（≠） | D-086 | 已定 |
| G-70 | 本地页面服务 | page server | F 交付的 loopback-only HTTP 服务：静态只读 + `POST /control` + `PUT /layout`；不是编排器的 HTTP API | UI 服务（别名）、业务 web 服务（≠） | D-072 / D-074 / D-083 | 已定 |
| G-71 | 契约集 | contract set | `schemas/` 下由 pydantic 模型生成、Python 与 TS 共同消费的 JSON Schema 集合；不手写、不双写 | 一份 schema（口语）、接口文档（≠） | D-022 / D-080 | 已定 |
| G-72 | 领域包 | domain package | `src/se/<domain>/` 下的 Python 包；包根 `__init__.py` 是唯一公开 API，其余进 `_internal/` | 模块（≠）、目录（太泛） | D-080 | 已定 |
| G-73 | 开发层分支 | dev branch | 开发层一工单一分支 / worktree（`feat/<ticket-id>`），PR + CI 绿 + 一次人工过目后由人 squash merge；与运行层 D-020 的 `--no-ff` 合并不同层 | 票分支（≠）、运行层 worktree（≠） | D-082 | 已定 |
| G-74 | 清理命令 | `se gc` | 只删除已 sealed run 的整目录清理命令；参数见 `spec-infra.md` §1.4；不删未封存 run、不按文件清理 | 删除（太泛）、prune（别名） | D-085 / D-086 | 已定 |
| G-75 | harness | harness | CLI 角色实际接入的具体命令行 agent 工具名（v1：`claude` / `pi`），由 adapter 注册表解析，未知名称启动即拒绝 | CLI 工具（≠）、执行器（G-23，≠） | D-010、D-041 | 已定 |
| G-76 | 缺省 harness | default_harness | cli 角色未在 `role.yaml.harness` 声明时采用的全局缺省值；配置键固定为 `harness.default`（spec-infra §1.3），v1 为 `claude` | 默认 harness、harness.default（配置键） | D-041、spec-infra §1.3 | 已定 |
| G-77 | 规划执行器 | planning executor | 无模型接线时的 direct 执行器（D-008 的「只输出判断、不改文件」一类）：按票返回确定性的规划文档 payload，由编排器落盘；在编排器进程内执行，不产生子进程与 pid（D-092）；公开入口 `se.runtime.PlanningExecutor` | 假执行器（≠，G-33 是测试替身）、直调执行器（≠，D-008 的模型直调） | D-092、D-008、D-026 | 已定 |
| G-78 | 文档状态变更 | doc status change | 编排器按 D-061 推进文档 `doc_status` 时追加的审计事件 `doc_status_changed`；字段 `artifact` / `doc_id` / `from` / `to`；只进 `events.jsonl` 与 UI 时间线，不参与票 / 任务 / run 判定 | 文档状态迁移（口语）、doc 变更（别名） | D-061、D-093 | 已定 |
| G-79 | 失败分类 | failure kind | 真 provider 调用失败的可判定分类，封闭四值 `retryable` / `fatal` / `timeout` / `contract`；只有 `retryable` 重试到 `max_attempts`，其余不重试 | 错误原因（太泛）、HTTP 状态码（≠） | D-097、spec-execution §4.5 | 已定 |
| G-80 | 提供方错误 | `ProviderError` | 直调模型适配层抛出的失败；携带 `kind`（G-79）与 `attempts`（实际 HTTP 请求数），由编排器按 spec-execution §4.5 派生 `FAILED` / `NEEDS_HUMAN` | provider exception（别名）、模型错误（口语） | D-097、spec-execution §4.5 | 已定 |
| G-81 | OpenAI 兼容执行器 | OpenAI-compatible executor | 以 OpenAI chat-completions 协议调用模型的结构化输出适配器；与 `DirectModelExecutor` 同签名、同失败分类（G-79 / G-80），由 `model.provider = "openai"` 或 `SE_MODEL_PROVIDER=openai` 选中；公开入口 `se.runtime.OpenAICompatibleExecutor` | OpenAI 客户端（别名）、另一套 provider 语义（≠） | D-100、D-097 | 已定 |
| G-82 | 基准任务 | benchmark task | 带版本号、来源、许可证、污染风险、初始状态、想法描述、环境/网络约束与可执行探针的独立评测任务定义；与 v1 验收样本物理隔离 | 验收样本（≠，G-17）、开发工单（≠，G-21） | D-105、D-106 | 已定 |
| G-83 | 基准任务库 | benchmark library | 存放版本化基准任务定义与只读初始状态资产的独立目录（如 `benchmarks/internal/`）；初始化只复制到临时工作区，永不原地改写任务源 | 测试夹具（≠）、教务样本（≠） | D-105、D-106 | 已定 |
| G-84 | 基准适配器 | benchmark adapter | 将外部或内部数据集格式规范化为统一基准任务 schema、准备干净工作区并执行评分探针的可替换接口（`BenchmarkAdapter`）；核心代码不硬编码具体外部套件名 | 核心解析器（≠）、硬编码套件分支（≠） | D-105 | 已定 |
| G-85 | 数据污染风险 | contamination risk | 任务源公开于预训练语料或来源不可核验导致评测失真的风险等级（`none` / `low` / `medium` / `high` / `unknown` / `contaminated`）及溯源核验标记 | 任务可用性（≠，availability） | D-106 | 已定 |
| G-86 | 全局调度器 | global scheduler | 单机外围独立模块 `src/se/scheduler/`：在多个 run 之间维护队列、执行公平与配额校验、施加预算闸门并持久化恢复；不修改 v1 单 run 编排器（D-021）内部状态机 | 多 run 编排器（≠，不改 D-021）、分布式调度（≠，#140） | D-107、ADR-142 | 已定 |
| G-87 | 调度队列 | scheduler queue | 全局调度器持久化在 `<state_dir>/queue.json` 的 run/任务项状态真源（原子替换写），记录 `queued` / `running` / `done` / `failed` / `terminated` 任务状态与公平调度游标 | 队列服务（≠，无外部消息队列） | D-107、ADR-142 | 已定 |
| G-88 | 资源配额 | resource quota | 全局并发上限、per-run 并发上限、按 model 与 kind（任务维度）的并发上限四类闸门；派发前同时校验，任一满额任务跳过，禁止超卖 | 限流（≠，限流是速率）、资源上限（别名） | D-107、ADR-142 | 已定 |
| G-89 | 预算闸门 | budget gate | 对 token、金额、耗时、尝试次数四类累计阈值做校验的闸门；超限按 `pause` 或 `terminate` 策略停止调度并写 `budget_exceeded` 审计事件，返回约定退出码 | 费用告警（≠，只告警不阻断） | D-107、ADR-142 | 已定 |
| G-90 | 公平调度 | fair scheduling | 有效优先级 = run priority + 等待老化加成（`(tick - last_served) // aging_steps`），同优先级按上次服务轮次轮转的调度规则；保证低优先级 run 在有限步内获得派发机会，避免饥饿 | 严格优先级（≠，无老化会饥饿） | D-107、ADR-142 | 已定 |
| G-91 | MCP 配置 | MCP config | `role.yaml.mcp.servers[]` 中声明的本地 MCP server 列表（name / transport / command / args / version / tools / resources / timeout_s / env），与 `capabilities` 的 `mcp:<name>` 双向显式授权，未知或未授权 server 启动即拒绝 | 工具市场（≠）、harness 原生 MCP 参数（≠） | D-108、ADR-143 | 已定 |
| G-92 | MCP 传输适配器 | MCP transport adapter | 通过 `register_mcp_adapter(name, factory)` 注册的传输实现（默认 `stdio`）；工厂接收 `McpServerSpec` 返回连接对象，未知 transport 在加载期拒绝 | harness adapter（≠，G-75 是 CLI 工具） | D-108、ADR-143 | 已定 |
| G-93 | MCP 版本锁定 | MCP version lock | `mcp.servers[].version` 必填，且必须与 server `initialize` 返回的 `serverInfo.version` 完全相等；不符抛 `McpVersionError` 并停止 server | 版本建议（≠，不强制） | D-108、ADR-143 | 已定 |
| G-94 | MCP 网关 | MCP gateway | `se.mcp.McpGateway`：一次 run 内所有 MCP server 的唯一生命周期与调用入口，负责启动/发现/健康检查/停止/崩溃回收、权限校验与审计事件 | MCP server（≠）、编排器（≠，gateway 是编排器内的组件） | D-108、ADR-143 | 已定 |
| G-95 | MCP 权限边界 | MCP permission boundary | 角色 `capabilities` 的 `mcp:<name>` 授权 server、角色 `mcp.servers[].tools` / `resources` 白名单、ticket 可选 `mcp_tools` / `mcp_resources` 只能收窄授权的三层约束；越权调用抛 `McpPermissionError` 并记 `mcp_call_denied` | 能力词表（≠，G-47 是静态词表） | D-108、ADR-143 | 已定 |
| G-96 | MCP 审计事件 | MCP audit event | run `events.jsonl` 中记录 MCP 生命周期、工具调用摘要、权限拒绝与异常的事件（`mcp_server_started` / `mcp_tools_discovered` / `mcp_resources_discovered` / `mcp_server_failed` / `mcp_server_timeout` / `mcp_server_crashed` / `mcp_server_stopped` / `mcp_tool_called` / `mcp_tool_failed` / `mcp_resource_read` / `mcp_resource_failed` / `mcp_call_denied` / `mcp_config_rejected`），只记摘要与密钥脱敏后的原因 | 应用日志（≠）、调用参数原文（≠） | D-108、ADR-143 | 已定 |

## 四套状态索引：封闭集合，不得互相借用

> 本表只做索引，枚举的权威定义见“权威定义”列；其余文档引用，不另立枚举。

| 命名空间 | 归属 | 取值（封闭集合） | 权威定义 |
|---|---|---|---|
| 票状态 | 票 G-50 | `QUEUED` / `RUNNING` / `DONE` / `FAILED` / `FAILED_DRIFT` / `INTERRUPTED` / `NEEDS_HUMAN`（7 值） | `spec-orchestrator.md` §4.1 |
| 任务状态 | 任务项 G-49 / G-56 | `TODO` / `READY` / `RUNNING` / `BLOCKED` / `DONE` / `FAILED` / `NEEDS_HUMAN`（7 值） | `spec-orchestrator.md` §4.1 |
| 运行状态 | run G-29 / G-57 | `running` / `paused` / `needs_human` / `completed` / `failed`（5 值） | `spec-orchestrator.md` §4.1 |
| 文档状态 | 文档产物 G-61 | `doc:draft` / `doc:approved` / `doc:frozen`（3 值） | `spec-doc-contracts.md` §4 |

> 四套状态各自独立，永不混用；界面分栏显示，不得跨层比较字符串。

## 待登记（讨论中冒出、还没定名的）

- **已定**：编排器（G-22）是运行层唯一进程与状态写入者；“Controller”是编排器内的纯代码判定循环，不是独立组件（D-047）。
- **已定**：运行层有两层——任务项（G-49）负责业务 / 验收 / 回滚，票（G-50）负责一次执行调用；G-02 的旧义已由 G-50 取代。
- **已定**：状态分四个命名空间——票状态（G-50 的 7 值）、任务状态（G-56，派生）、运行状态（G-57）、文档 status（`doc:` 三态，D-061）；四者不得混用。
- `Junior-QA` / `Senior-QA` 是岗位别名（G-10），**不是角色**（G-12）；`JQA Audit` 是工具节点。见 D-030。
- `输入切片`（G-40）与 `能力清单`（G-36）已分别由 `切片段`（G-46）与 `能力词表`（G-47）取代；旧称保留在别名列，不再作为正式名。
- 角色代码一律小写（`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer`），展示名可大写；见 D-041。
- `task.md` 新增 `allowed-files` 元数据（D-045），承载 G-32 白名单；`scope` 只是人读标签，不是白名单。→ C 域契约待补。
- 票型（G-45）指票的分类；任务项的 `kind` 取同一封闭词表，表示它的主票型；子票（如 review）的票型由节点 `ticket_kind` 决定。
- **已定**：G 域目录为 `src/se/<domain>/`；`roles/<role>/` 与 `skills/<name>/SKILL.md` 固定在仓库根；见 D-080 / `spec-infra.md`。`角色目录` 不再单列为术语，使用 G-72 的“领域包”描述代码包。
- **已定**：`proposal.md` 每次 run 都产出，但不设审批闸门；`Decision Request` 由“决策依据”取代（D-060）。
- **已定**：`requirement.md` 是唯一写法，`require.md` / `require` 废弃（D-062）。
- **已定**：文档状态只留 `draft` / `approved` / `frozen`；`in_review` / `stale` / `archived` 在 v1 没有机器动作，删除（D-061）。
- **已定**：`outbox/` 不引入；执行器结果落 `logs/<ticket-id>/result.json`（D-064）。
- **已定**：`task.md` 只写静态 `- [ ]`，不写 `[x]`；`tasks.md`（开发层规矩文件）与 `task.md`（运行层产物）不是同一文件（D-065、D-067）。
- **已定**：`artifacts/` 平铺九类 + `review/<task-id>.md`；`discussion.md` 是第 9 份契约（D-063、D-066）。
- **已定**：`harness`（G-75）与缺省 harness（G-76）已登记；配置节名固定为 spec-infra §1.3 的 `harness.default`，`default_harness` 只作概念名，不另设配置节。
- **已定**：changelog 双文件 `changelog.ndjson` + `CHANGELOG.md`（D-068）；文档版本 = 内容哈希前 8 位（D-069）。
