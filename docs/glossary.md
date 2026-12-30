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
| G-59 | 人工接受 | human accept | `adjudicate accept` 的人工覆盖：编码票合并隔离区、文档票接受已校验产物；记入状态与事件，编码票另记入 changelog（文档票不产生 commit、不写 changelog） | 通过、approve（≠，本系统无审批闸门） | D-056 | 待确认 |
| G-60 | 内容哈希版本 | content-hash version | 文档版本 = 规范化正文的 SHA-256 前 8 位小写十六进制；`depends_on`、`upstream` 引用、输入包哈希三处同一算法，不引入递增计数器 | 版本号（≠，不是递增整数）、revision | D-069 | 待确认 |
| G-61 | 文档三态 | doc status | 文档状态只取 `draft` / `approved` / `frozen`，序列化为 `doc:draft` 等；只有编排器按写入校验、审查通过、run 封存推进，人不直接改 | 文档状态机、六态（v1 已删减）、票状态（≠） | D-061 | 待确认 |
| G-62 | 产物布局 | artifact layout | 运行层产物固定在 `runs/<run-id>/artifacts/`：九类文件平铺 + `review/<task-id>.md` 子目录；除 `CHANGELOG.md` 外全小写，不得新增其他子目录 | 文档目录、输出目录 | D-063 | 待确认 |
| G-63 | changelog 双文件 | changelog pair | `changelog.ndjson` 是唯一真源（一行一条 JSON，只追加，代码写）；`CHANGELOG.md` 是封存时由代码汇总生成的只读派生物 | 变更日志、change log（别名） | D-068 | 待确认 |
| G-64 | 决策依据 | decision basis | `proposal.md` 中记录为什么做、收益是否覆盖成本、接受哪些风险的段落；取代原 `Decision Request`，不是审批闸门 | 审批请求（≠）、Decision Request（旧称） | D-060 | 待确认 |
| G-65 | 任务项元数据行 | task-item metadata line | `task.md` 任务项行内注释，固定承载 `id` / `kind` / `deps` / `design-section` / `test-cases` / `allowed-files` / `retry-limit` / `scope`；`phase` 从标题派生 | 任务行、task line | D-044、D-045、D-065 | 待确认 |
| G-66 | JQA Audit | JQA Audit | 工具节点名（探针 / 退出码），**不是角色**；`Junior-QA` / `Senior-QA` 只是岗位别名（G-10）。角色集数量与定义以 G-83 / D-105 为准（当前为 8 个固定角色，含第 8 个角色 `evaluator`）；本条只说明 `JQA Audit` 不是角色 | 工具节点（≠角色）、junior-qa 角色（错）、按本条推断角色数（错，见 G-83 / D-105） | D-030；A12；D-105 | 已定 |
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
| G-80 | 提供方错误 | `ProviderError` | 直调模型适配层抛出的失败；携带 `kind`（G-79）、`attempts`（实际 HTTP 请求数）、`status_code`（可为 null）与 `finish_reason`（可为 null；`length` 表示输出被截断），由编排器按 spec-execution §4.5 派生 `FAILED` / `NEEDS_HUMAN` 并保留结构化 `provider_error` | provider exception（别名）、模型错误（口语） | D-097、spec-execution §4.5 | 已定 |
| G-81 | OpenAI 兼容执行器 | OpenAI-compatible executor | 以 OpenAI chat-completions 协议调用模型的结构化输出适配器；与 `DirectModelExecutor` 同签名、同失败分类（G-79 / G-80），由 `model.provider = "openai"` 或 `SE_MODEL_PROVIDER=openai` 选中；公开入口 `se.runtime.OpenAICompatibleExecutor` | OpenAI 客户端（别名）、另一套 provider 语义（≠） | D-100、D-097 | 已定 |
| G-82 | 常驻模式 | resident mode | `se run` 在 run 状态为 `paused` / `needs_human` 时保持进程存活、按 `run.tick_interval_ms` 轮询 `control/` 的运行方式；公开开关 `wait_for_control`（默认关闭；CLI `se run` 开启），只有 `completed` / `failed` 才封存并退出 | 常驻等待（别名） | D-019、#33 | 已定 |
| G-83 | 评审角色 | `evaluator` | **第 8 个角色**（8 个固定角色之一，D-105）：面向文档评审的专用角色模板，三席共用同一模板；`executor: direct`、`capabilities: []`、`outputs: [evaluation_review]`；与编码 `reviewer` 职责分离 | 第 9 个角色（错）、编码 reviewer 的别名（≠） | D-105、spec-evaluation §2.2 | 已定 |
| G-84 | 评审席位 | `seat` | 评价门的三个固定评审席位：`requirement`（需求与范围）、`feasibility`（技术可行性与风险）、`delivery`（交付与验证）；三席共用同一个 `evaluator` 角色模板下的三套独立视角提示词，独立调用、同轮彼此不可见 | 三个评审角色（错，是同一角色的三席）、部门 | D-105、spec-evaluation §2.2–2.3 | 已定 |
| G-85 | 目标快照 | `GoalSnapshot` | 原始想法与已确认目标、范围、限制、决策标准与验收期望的结构化冻结记录 `targets/goal.json`；锚点如 `DC-01`、`CON-01`；有 `goal_id` / 版本 / 哈希 | 需求规格（≠）、proposal（≠） | D-105、spec-evaluation §4.2 | 已定 |
| G-86 | 方案修订 | `ProposalRevision` | 建设方案的一个不可变版本快照 `targets/proposal-0001-rN.md` 及其结构化引用；新修改产生新修订号与新文件，不覆盖旧修订 | 新提案（口语）、覆盖 proposal.md | D-105、spec-evaluation §4.3 | 已定 |
| G-87 | 评价计划 | `EvaluationPlan` | 每轮评价开始前冻结的规则版本、席位检查项、枚举词表、模板版本与 `max_revisions`，保存在 `evaluations/<eval-id>/plan.json` | 评审记录（≠）、评分表（≠） | D-105、spec-evaluation §4.4 | 已定 |
| G-88 | 评价轮次 | `EvaluationRound` | 针对某一方案修订版的一次完整评价（一个 `evaluation_id`）的复合记录：request、input-snapshot、三份 reviews、decision、evaluation.md 及可选修订/人工记录 | 评价周期（≠）、重试（≠） | D-105、spec-evaluation §4.1 | 已定 |
| G-89 | 评价周期 | `EvaluationCycle` | 从方案 r1 首次评价到最终接受或终止的整段过程（`ecycle-0001`），记录返工预算并串起多轮评价；`state.evaluation` 保存当前进度与指针 | 评价轮次（≠）、run（≠） | D-105、spec-evaluation §4.1 | 已定 |
| G-90 | 评审 | `Review` | 一个席位提交的结构化意见记录 `evaluations/<eval-id>/reviews/<seat>.json`；不等于最终结果，须三席齐全后由规则计算 | 评价决定（≠）、评审报告（≠） | D-105、spec-evaluation §4.7 | 已定 |
| G-91 | 问题 | `Finding` | 有稳定 ID、严重度（`blocking`/`advisory`）、种类（`fixable`/`owner_decision`）、类别、锚点、依据、理由与修改要求的单条意见；状态 `open`/`resolved`/`withdrawn`/`waived` | 建议（≠）、评审结论（≠） | D-105、spec-evaluation §4.8 | 已定 |
| G-92 | 修改要求 | `RevisionRequest` | 从本轮未解决阻断项整理而成、交给方案作者的工作单 `evaluations/<eval-id>/revision-request.json`；仅 `revise` 时生成 | 评审意见（≠）、完整方案（≠） | D-105、spec-evaluation §4.10 | 已定 |
| G-93 | 作者回应 | `AuthorResponse` | 作者针对每条阻断问题逐条说明 `fixed` / `disputed` / `needs_human` 并给依据的记录 `author-response.json`；回应不是自动关闭，需原评审复核或交人 | 评审结论（≠）、修改说明（口语） | D-105、spec-evaluation §4.11 | 已定 |
| G-94 | 人工决定 | `HumanDecision` | 人通过 `evaluation-decision` 对决策包作出的选择及理由（`accept`/`request_revision`/`terminate`/`retry_evaluation`），保存在 `human-decisions/hd-NNNN.json|md`；与自动决定分开保存，不覆盖自动结论 | 自动决定（≠）、adjudicate（旧编码裁决，≠） | D-107、D-109、spec-evaluation §7 | 已定 |
| G-95 | 接受记录 | `AcceptanceRecord` | 允许需求规格消费哪份方案修订、目标版本、内容哈希、接受方式、豁免项与条件的记录 `acceptances/acceptance-NNNN.json`；下游只认可哈希匹配的有效记录 | 评价决定（≠）、自动通过标志 | D-105、spec-evaluation §4.13 | 已定 |
| G-96 | 评价报告模板 | `se.evaluation.report.v1` | 每轮 `evaluation.md` 的固定版本化模板：固定 YAML 头、固定一级标题与八个固定二级章节、固定字段/排序/空值写法（无。/不适用）；模板版本随运行冻结，不热替换 | 自由排版报告、模型总结（≠） | D-108、spec-evaluation §8 | 已定 |
| G-97 | 评价决定 | `Decision`（EvaluationDecision） | 确定性规则对一轮有效评审的正式机器结论 `evaluations/<eval-id>/decision.json`；`outcome` 只取 `pass`/`revise`/`needs_human`；不被人工裁决覆盖改写 | 评审（≠）、人工决定（≠） | D-106、spec-evaluation §4.9 / §5 | 已定 |
| G-98 | 评价状态 | evaluation status | `state.json.evaluation.status` 的封闭集合：`pending`/`running`/`waiting_human`/`accepted`/`terminated`/`execution_failed`；只表示评价周期进度，不替代自动决定 outcome 或 run 状态 | run 状态（≠）、任务状态（≠）、自动决定 outcome（≠） | D-107、spec-evaluation §6.3 | 已定 |
| G-99 | 评价请求 | `EvaluationRequest` | 一轮评价的冻结输入包 `evaluations/<eval-id>/request.json`：绑定运行/轮次身份、GoalSnapshot、EvaluationPlan、方案修订全文与哈希、三席、prior blocking findings、作者回应与讨论未决问题；`schema_version = se.evaluation.request.v1` | 输入快照（≠，G-100）、评审请求（口语） | D-105 ~ D-107、spec-evaluation §4.5 | 已定 |
| G-100 | 输入快照 | `InputSnapshot` | 一轮冻结输入的哈希绑定记录 `evaluations/<eval-id>/input-snapshot.json`：含 `request_ref`/`request_hash`、`goal_hash`、`plan_hash`、方案修订 ID 与哈希、`prior_findings_hash`、`author_response_hash` 与 `input_hash`；`schema_version = se.evaluation.input_snapshot.v1` | 评价请求（≠，G-99）、方案快照（≠，G-86） | D-105 ~ D-107、spec-evaluation §4.6 | 已定 |
| G-101 | 作者分段草稿 | `AuthorRevisionDraft` | 长方案作者修订的临时断点 `evaluations/<eval-id>/author-draft.json`（`schema_version = se.evaluation.author-draft.v1`）：绑定轮次与父修订、原方案哈希、片段字符预算及各段标题/哈希/正文；由运行器校验恢复，正式回应与快照确认后删除；不是正式记录 | 作者回应（≠，G-93）、方案快照（≠，G-86） | D-110、spec-evaluation §10.3 | 已定 |
| G-102 | 窗口控制浮层 | `titleBarOverlay` | 窗口隐藏系统标题栏后，由原生系统绘制在窗口右上角的「最小化 / 最大化 / 关闭」控制区；由 `BrowserWindow` 的 `titleBarOverlay` 配置底色 `color`、图标色 `symbolColor` 与高度 `height`，渲染层不接管按钮与窗口行为 | 自绘标题栏按钮、无边框（太泛）、`frame: false`（≠，D-111 放弃） | D-111、#107a | 已定 |
| G-103 | 拖拽区 | drag region | 渲染层中声明 `-webkit-app-region: drag` 的区域，按住可拖动原生窗口；区域内的交互元素（`button` / `a` / `input` / `.se-shell__toolbar-slot`）必须声明 `no-drag` 以保留点击 | 自定义拖拽手柄、标题栏（≠，系统标题栏已隐藏） | D-111、#107a | 已定 |
| G-104 | Claude 模型映射 | `harness.claude_models` | 中心配置 `[harness.claude_models]` 中以当前 `[model].name` 为键、Claude Code CLI 目标模型标识为值的显式映射；表缺失或全空且 `model.name` 已配置时同值回落 `model.name`；表非空时，在强制解析路径（`_require_cli_model=True`）下 harness=`claude` 的 CLI 角色须精确命中，缺少 `model.name` 或未命中由 `_resolve_cli_model` 抛 `ValueError`；显式非注册命令路径传 `_require_cli_model=False`，不消费 Claude 模型，解析失败时角色 `model` 回落为空字符串；不按名称猜测别名 | 模型别名猜测、角色内 `model.cli`（旧来源，≠）、显式非注册命令的模型路由（不消费） | D-114、T01 | 已定 |
| G-105 | 失败分类 | `failure_class` / `FailureDecision` | 一次派单的可审计稳定归类；`failure_code` 必须给出原因，`retryable` 与 `consumes_attempt` 分别表示本次是否仍有资格按任务预算再次派发与本次是否消耗尝试；`failure_class` 是封闭集合 `normal`/`config`/`transient`/`contract`/`gate`/`merge_conflict`/`interrupted`。provider 适配器的 `contract`/`fatal` 在编排器归类为 `contract` 并保留既有任务级预算重试至耗尽（非 `transient` 无退避等待），明确配置错误不耗尝试/不重试，仅 `transient` 使用有界指数退避；reviewer 非字符串 verdict 仅记录类型名并归 `contract/invalid_result`，不序列化原值；reviewer 非法字符串 verdict 归 `contract/invalid_result` 且只写固定 `[REDACTED]` 占位、不回显原内容；诊断脱敏按完整 `Authorization`/`Proxy-Authorization` 头值、camelCase/分隔键名、Unicode 与逐字符转义规范化及结构化值扫描（含 Python 三引号/前缀字符串、圆括号容器、YAML 引号键续行、缩进映射/序列块、与键对齐的 YAML 缩进序列、标签/锚点值及敏感键值内（含嵌套映射/序列/flow 容器）别名引用的锚点定义），保留非敏感文本并截断至 600 字符 | 原始 stderr 子串、单一 `unrecognized_model` 字符串、HTTP 状态码本身、把未知异常混为一类、把所有 `contract` 类一律立即人工停、把正则脱敏当完整污点追踪 | D-115、D-116、T02、`src/se/orchestrator/_internal/failure.py` | 已定 |
| G-106 | 有界重试退避 | `retry_backoff_s` / `retry_backoff_max_s` | `transient` 失败在 `attempt_limit` 内按 `min(retry_backoff_max_s, retry_backoff_s × 2^(round_no-1))` 计算的确定性等待；只重试新尝试，不重复已成功结果；单测注入时钟与休眠回调；配置值必须为非负有限数且上限不小于初值；默认初值 0.5 秒、上限 30 秒、尝试上限 3，配置 `0` 表示无等待 | 无限重试、未分类失败一律重试、用真实墙钟等待证明策略、把警告当失败、忽略预算直接失败 | D-115、T02、`src/se/config/__init__.py` | 已定 |
| G-107 | 心跳 | heartbeat / `heartbeat.json` | 编排器按 `run.heartbeat_interval_s` 节流记录的单票活动观测：原子替换 `logs/<ticket>/heartbeat.json`，记录版本、票/任务标识、`pid`、`pid_create_time`、`phase`、`observed_at`、`last_activity_at`、`deadline_at`、`progress`、`elapsed_s`、`remaining_s`、`timeout_s`、`stall_timeout_s`，不含环境变量或秘密；只作活动与时限证据，不逐次重写 `state.json` 或 `events.jsonl`，不裁决成功。 | 成功回执、运行状态权威、每次心跳全量写盘、进程树探针 | D-117、T03、`src/se/orchestrator/_internal/orchestrator.py` | 已定 |
| G-108 | 看门狗 | watchdog | 由 `CliAgentExecutor` 的实际轮询执行期限与进展观测、由编排器持久化结果与归类的有界运行监督：到期回收经核实的任务进程树并有界排空后代，返回 `timed_out`、`timeout_kind` 与触发期限；编排器将超时记为 `FAILED`/`FAIL_TIMEOUT`，复用 T02 `transient/timeout` 重试或最终归因；心跳与活动不裁决成功。 | 独立守护进程、仅靠心跳超时、把活动量当作 PASS | D-117、T03、`src/se/runtime/_internal/cli_agent.py`、`src/se/orchestrator/_internal/orchestrator.py` | 已定 |
| G-109 | 无进展超时 | stall timeout / `run.stall_timeout_s` | 默认 `0.0` 的可选连续无进展期限；配置要求有限非负值，`0` 关闭，执行器仅在 `>0` 时启用；只有连续该秒数内 stdout/stderr 字节数与任务树 CPU 时间均无增长才触发 `timeout_kind=stall` 并交看门狗回收整树。短暂 stdout 静默但 CPU 仍在增长时不算无进展。 | stdout 静默超时、绝对执行期限（≠，G-110）、把心跳当成进展 | D-117、T03、`src/se/runtime/_internal/cli_agent.py`、`src/se/config/__init__.py` | 已定 |
| G-110 | 执行期限 | execution deadline / `timeout_s` | `CliAgentExecutor` 在自身轮询中真实强制执行的绝对墙钟上限：到期回收任务树并返回 `timed_out=true`、`timeout_kind=execution`、`timeout_s`；与可选的无进展超时独立。合法自然结果在完成或 kill 边界落地时予以保留，仍由后续契约校验、探针与评审裁决是否通过。 | 心跳次数上限、仅在最后检查一次退出码、把超时结果直接当 PASS | D-117、T03、`src/se/runtime/_internal/cli_agent.py`、`src/se/orchestrator/_internal/orchestrator.py` | 已定 |
| G-111 | 孤儿对账 | orphan reconciliation / `run_reconciled` | 再次进入 `run_once` 时在派发前对旧 `RUNNING` 与持久化 `(pid, pid_create_time)` 的核对：进程消失为 `process_missing`；身份不符为 `pid_reused` 且绝不杀；旧记录无可用身份且进程仍活为 `unverified_legacy_pid` 且绝不杀（进程已消失仍为 `process_missing`）；仅身份匹配的存活任务才回收经核实的任务树。随后票 `FAILED`、所属任务 `NEEDS_HUMAN`（`FAIL_INTERRUPTED`/`orphaned_running`，不耗尝试、不自动重试），清 `running`、重算 `queue`、删心跳并写含逐票 `reports`/`reason` 的 `run_reconciled`，重复进入无待处理项时零事件、零写盘。 | 凭裸 PID 杀进程、把旧 `RUNNING` 判成功、与 G-30 启动对账混为同一动作 | D-117、T03、`src/se/orchestrator/_internal/orchestrator.py`、`tests/unit/test_heartbeat_watchdog.py` | 已定 |
| G-112 | 探针结果 | `probe-result.json` | `ProbeRunner` 写入 `logs/<ticket-id>/probe-result.json` 的本次执行诊断：顶层与每个命令项含状态（封闭四值 `passed` / `nonzero` / `timeout` / `start_error`；顶层取未通过项，全部通过为 `passed`）、`runner_code`、自然退出的 `raw_exit_code`（未自然退出为 null）、`timed_out`、`stage`（`deploy` / `probe`）、`field`、`test_case`、解析到的可执行文件绝对路径 `executable`、原样 stdout/stderr 日志绝对路径与启动前错误原因；不含命令参数或环境变量，非0与超时永不判通过。 | 门禁报告、退出码快照（不完整）、只写 stderr 的提示（无结构） | D-118、T05、`src/se/probe/__init__.py` | 已定 |
| G-113 | 变更类型 | `change-type` / `change_type` | 可选的人读变更分类：`task.md` 元数据写作 `change-type`，运行状态与 `changelog.ndjson` 写作 `change_type`；封闭四值 `feature` / `improvement` / `fix` / `removal`，分别对应 Added / Changed / Fixed / Removed；缺省不猜测，旧记录由展示层按兼容规则归类 | 文件级 change（`created` / `modified` / `deleted`）、票状态、重试次数（均不等于变更类型） | D-119、#273 | 待确认 |
| G-114 | 自动化总开关 | `cd_automation_enabled` | 开发层控制 CI 自动合并与自动发布的总布尔开关；默认 `false`，关闭时 100% 退回 v1 人工 squash 流程（D-082）与本地工单验证 | 自动合并开关（太窄）、CI 开关（≠，门禁检查始终开启） | D-120、Issue #159 | 已定 |
| G-115 | 准入策略 | `merge_policy` | 判定开发层 PR 是否可进入只读评估或受控自动合并的纯规则集合（非草稿、无冲突、必需检查双平台全绿、审查阈值、CODEOWNERS、保护分支、无强制推送） | 合并规则（口语）、分支保护（子集，≠） | D-121、Issue #159 | 已定 |
| G-116 | 只读状态评估 | `read_only_gate_report` | 阶段 1 开发层流水线动作：仅汇总门禁结果、`merge_policy` 命中项与阻塞原因并发表/更新幂等 PR 评论，对分支零写操作 | 自动合并（≠，无写动作）、门（G-05 属运行层） | D-122、Issue #159 | 已定 |
| G-117 | 受控自动合并 | `controlled_auto_merge` | 阶段 2 开发层流水线动作：仅在 `cd_automation_enabled` 与阶段开关同为 `true`、满足 `merge_policy` 且取得人工批准后，按 `squash` 策略无 `--admin`/`--force` 合入 PR；失败或冲突立即中止并给回滚指引 | 无条件自动合入（≠）、跳过人工批准（≠）、运行层 `--no-ff`（D-020 属运行层） | D-123、Issue #159 | 已定 |
| G-118 | 发布流水线 | `release_pipeline` | 阶段 3 开发层持续交付动作：发布前必须经 GitHub 受保护环境指定 Reviewer 人工批准，再由批准后的任务校验开发层版本号与发布说明并附带校验/溯源证明；无免审批通道，失败可回滚且绝不改写已封存 run | 免审批 tag 发布（≠）、运行层 `ChangelogWriter`（G-63 属运行层） | D-124、Issue #159 | 已定 |
| G-119 | 短时凭据与溯源 | `oidc_provenance` | 仅经人工批准后的发布任务采用 OIDC 短时联邦凭据、最小权限 `GITHUB_TOKEN` 与产物 SHA-256 / SLSA provenance 证明；审批前不签发，禁止静态长效 PAT 进入常规 PR CI | secrets 管理（太泛）、静态 API key（≠） | D-125、Issue #159 | 已定 |
| G-120 | 用量账本 | usage ledger | 旁路观测账本：`runs/<run-id>/usage.jsonl`（append-only，每执行一条 `usage-record/1`，`seq` 单调）＋ `usage.json`（`usage-summary/1` 聚合快照，随账本原子重写）；不进入 `state.json` / `events.jsonl` / `manifest.json` 判定，封存前写完、封存后不再写；代码 `src/se/usage/`，公开入口 `se.usage` | 审计日志（≠，events.jsonl 不是账本）、遥测（口语） | D-127 | 已定 |
| G-121 | 用量记录 | usage record | `usage-record/1` 的一条执行聚合记录：身份（run_id/ticket/task_id/attempt/node/kind/role/executor/harness）、来源（status/reporter/model）、tokens 五桶、cost、requests、tool_calls、duration_ms、error_code、seq、recorded_at；`additionalProperties:false`；只含白名单标量，不含 prompt/stdout/result/tool 参数 | 用量事件（≠）、token 明细（≠） | D-129、D-130 | 已定 |
| G-122 | 用量摘要 | usage summary | `usage-summary/1` 聚合快照（`usage.json`）：records/reported/unavailable、totals、by_executor、by_harness、by_model、by_ticket、degraded、retention；仅 `status=reported` 计入 token/cost/tool 合计；`cost_complete` 仅在无 unavailable 且全部 reported 都有已知成本时为 true | 成本报告（口语）、统计页（≠） | D-129 | 已定 |
| G-123 | 用量上报 | usage report | 执行器挂到 `outcome["usage"]` 的统一报告形状 `{reporter, harness, model, tokens, cost, requests, tool_calls}`：CLI 由 stdout 事件流按内容识别（claude JSON / pi JSONL / DSH JSONL），direct 取 provider `response.usage`（Anthropic/OpenAI）；无报告时 outcome 不附该键 | 采集结果（别名）、遥测事件（≠） | D-128 | 已定 |
| G-124 | 上报降级 | usage degradation | 无 usage 报告（旧式/显式 argv/未知格式/失败无输出/`PlanningExecutor`）时账本写 `status=unavailable`（reporter=none、tokens 0、cost null、requests/tool_calls null）并在 summary.degraded 列出；`[usage] enabled=false` 不写；采集/写账本异常一律吞掉；**不影响票/attempt/run/封存判定** | 静默失败（≠）、降级运行（太泛） | D-131 | 已定 |
| G-125 | 工具调用统计 | tool call stats | `tool_calls{total, errors, by_name}`：pi 取 `tool_execution_start/end`（toolName、isError/result.isError），DSH 取 `tool_call`/`tool_result.status!=completed`；`by_name` 最多 32 桶（非法名→`other`，溢出并 `other`），总和等于 total；claude/direct 无工具清单 → `null`（不是 0） | 工具日志（≠）、工具市场（≠） | D-128、D-130 | 已定 |
| G-126 | 用量保留 | usage retention | `[usage] retention_days`（正整数，默认 30）→ `usage.json.retention={days, expires_at}`（最后 recorded_at+days）；`se usage prune --runs-dir … [--days N] [--apply]` 默认 dry-run，只删**已封存且过期** run 的 `usage.jsonl`/`usage.json` 两个侧车（不动 state/events/artifacts/logs/manifest/graph；未封存/未过期跳过；幂等）；通用 run 保留归 #158 | TTL（别名）、清理策略（太泛） | D-130 | 已定 |
| G-127 | 成本观测 | cost observation | 记录 `cost={usd, source}`：`usd` 只取执行器/harness 报告值（claude `total_cost_usd`、pi `cost.total` 合计），`source="reported"`；无报告 → `usd=null, source="none"`；**不内置价目表、不估算**；汇总 `cost_usd`/`cost_known_records`/`cost_complete` 仅由 reported 记录导出 | 预算（≠，属 #158）、成本估算（≠） | D-129 | 已定 |

## 状态索引（全部封闭集合，不得互相借用）

> 本表只做索引，枚举的权威定义见“权威定义”列；其余文档引用，不另立枚举。

| 命名空间 | 归属 | 取值（封闭集合） | 权威定义 |
|---|---|---|---|
| 票状态 | 票 G-50 | `QUEUED` / `RUNNING` / `DONE` / `FAILED` / `FAILED_DRIFT` / `INTERRUPTED` / `NEEDS_HUMAN`（7 值） | `spec-orchestrator.md` §4.1 |
| 任务状态 | 任务项 G-49 / G-56 | `TODO` / `READY` / `RUNNING` / `BLOCKED` / `DONE` / `FAILED` / `NEEDS_HUMAN`（7 值） | `spec-orchestrator.md` §4.1 |
| 运行状态 | run G-29 / G-57 | `running` / `paused` / `needs_human` / `completed` / `failed`（5 值） | `spec-orchestrator.md` §4.1 |
| 文档状态 | 文档产物 G-61 | `doc:draft` / `doc:approved` / `doc:frozen`（3 值） | `spec-doc-contracts.md` §4 |
| 评价决定结果 | 评价决定 G-97 | `pass` / `revise` / `needs_human`（3 值；终止只由人决定） | `spec-evaluation.md` §4.9 / §5 |
| 评价状态 | 评价周期 G-98 | `pending` / `running` / `waiting_human` / `accepted` / `terminated` / `execution_failed`（6 值） | `spec-evaluation.md` §6.3 |
| 人工决定类型 | 人工决定 G-94 | `accept` / `request_revision` / `terminate` / `retry_evaluation`（4 值） | `spec-evaluation.md` §7 |

> 上述状态各自独立，永不混用；界面分栏显示，不得跨层比较字符串。评价相关状态与既有 run / 任务 / 票 / 文档状态也不是同一命名空间。
> 角色代码与固定席位：8 个固定角色为 `pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`（第 8 个角色，D-105）；三席固定为 `requirement` / `feasibility` / `delivery`，共用同一 `evaluator` 角色模板。

## 待登记（讨论中冒出、还没定名的）

- **已定**：编排器（G-22）是运行层唯一进程与状态写入者；“Controller”是编排器内的纯代码判定循环，不是独立组件（D-047）。
- **已定**：运行层有两层——任务项（G-49）负责业务 / 验收 / 回滚，票（G-50）负责一次执行调用；G-02 的旧义已由 G-50 取代。
- **已定**：状态分多个命名空间——既有四套为票状态（G-50 的 7 值）、任务状态（G-56，派生）、运行状态（G-57）、文档 status（`doc:` 三态，D-061），互不混用；阶段 3.2 新增评价状态（G-98）、评价决定结果与人工决定类型（见上表），同样各自独立、不跨层借用。
- `Junior-QA` / `Senior-QA` 是岗位别名（G-10），**不是角色**（G-12）；`JQA Audit` 是工具节点。见 D-030。
- `输入切片`（G-40）与 `能力清单`（G-36）已分别由 `切片段`（G-46）与 `能力词表`（G-47）取代；旧称保留在别名列，不再作为正式名。
- 角色代码一律小写：`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`（第 8 个角色，D-105）；展示名可大写；见 D-041、D-105。
- **已定（D-105）**：角色集扩展为八个固定角色，新增第 8 个角色 `evaluator`（G-83）；三席固定为 `requirement` / `feasibility` / `delivery`（G-84），共用同一 `evaluator` 角色模板。G-66 仅保留“JQA Audit 不是角色”的历史语义，不再承载角色数量结论；现有编码 `reviewer` 仍是代码审查角色且行为不变。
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
- **已定**：T02 的 `failure_class` 与退避配置使用 G-105 / G-106；完整失败路径表见 `.se/ctx/chain-hardening/T02/taxonomy.md`，入口为 `se.orchestrator` 的既有编排流程，不新增公共执行器入口。

> **PR #178 集成重编号（2026-12-30）**：主线已占用 G-102～G-119，原 usage 术语 G-102～G-109 统一映射为 G-120～G-127，来源 ADR 同步为 D-127～D-132；历史 DEVLOG/PROGRESS 中旧号仅作历史记录。
