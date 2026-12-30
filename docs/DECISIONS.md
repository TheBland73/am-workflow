# 决策账本（DECISIONS / ADR）

> **规则**
> 1. **只追加**，不改旧条目。推翻就写新条目并标 `supersedes: D-00x`。
> 2. 每条必须有**放弃方案**。没有它，下一轮对话必然重提旧案——这是这份文件存在的唯一理由。
> 3. 决策必须可判定（是 / 否），不写"尽量""适当""考虑一下"。
> 4. 定稿后回对应域文件，把那条"未决"划掉并写上决策编号。
> 5. 状态：`accepted` / `superseded by D-0xx` / `rejected`。

## 模板

```
## D-001 <一句话决策>
- 日期：2026-12-11
- 域：B 运行时骨架
- 决策：<具体的、可判定的一句话>
- 背景：<为什么现在必须定>
- 放弃方案：<做过 / 想过的其他做法 + 为什么不用>
- 影响：<会被这条波及的域与票>
- 状态：accepted
```

## 已定（accepted）

## D-001 v1 交付"从想法到中型项目落地"的多智能体协作编排系统
- 日期：2026-12-11
- 域：A 范围与验收
- 决策：v1 交付一套多智能体协作与编排系统——输入一个已有想法，按"多智能体讨论 → 建设方案 → 评价 → 需求规格 → 设计规格 → 开发任务分解 → 任务编排 → 执行"逐步推进，过程全程可视化、可交互；成功判据是它能真的把一个中型项目（如教务管理系统）做出来。
- 背景：A1 未决，直接决定 B（是否分布式）、E（执行器选型）、F（是否做 UI）的取舍；没有交付物定义，后面 20 条待定无法排序。
- 放弃方案：① 只交付"能跑通的 demo"——无法证明能落地真实项目；② 只交付"可复用框架"——没有可展示的落地能力；③ 过程不做可视化与交互——与本条明确要求冲突。
- 影响：F 域 UI 升级为 v1 必做；A2（第一个被试项目）、A3（"真的做出来"的可判定定义）仍待细化；B / E / G 均按"单机跑通一个真实中型项目"来取舍。
- 状态：accepted

## D-002 第一个被试项目：教务管理系统（仅作验收样本）
- 日期：2026-12-11
- 域：A 范围与验收
- 决策：第一个被试项目定为教务管理系统；该项目只作为 v1 的验收测试样本。系统本身必须是相对通用、可定制的 SE Workflow，不得为教务管理系统做任何专用化设计或硬编码。
- 背景：A2 未决；没有具体被试项目，后续所有票都无法具体化。同时必须防止"为跑通样本而把系统做成单项目脚手架"的范围退化。
- 放弃方案：① 不设被试项目——无法判定"真的做出来"；② 以本项目自举——只能验证小型改动，不满足"中型项目"的验收强度；③ 为教务系统做专用模板/硬编码——会让系统退化为一次性脚手架，违背"通用可定制 SE Workflow"定位。
- 影响：v1 验收必须额外检查通用性（换一个被试项目只改配置/输入，不改代码）；A3 的判据需包含通用性约束；B / E / F / G 不得出现教务系统专属逻辑；更复杂项目留到后续迭代。
- 状态：accepted

## D-003 v1 成功的可判定标准
- 日期：2026-12-11
- 域：A 范围与验收
- 决策：v1 成功的判据是——在干净环境中，从一句"我要做一个教务管理系统"出发，系统按阶段端到端跑完流程（包含多智能体讨论过程、各阶段文档产出、changelog / test / review 等过程记录，且全过程可视化并展示相关信息）；最终以代码交付物为准，产出的教务管理系统能启动并通过其 spec 中定义的验收用例；交付方式为本地交付或 GitHub repo + release 二者之一。
- 背景：A3 未决；D-001 只说了"真的做出来"，若不定义判据，D 域熔断阈值和 F 域观测项无从下手。
- 放弃方案：① 以"并发 N 个 agent"为成功指标——那是 v2 的指标且不可控；② 以"流程跑完"为成功——不检查产物等于自欺；③ 强制 GitHub 交付——给干净环境验收增加不必要的网络/账号依赖。
- 影响：D 域门与熔断需对齐"端到端跑通"；F 域必须可视化阶段、讨论与过程记录；C 域需定义 changelog / test / review 的记录格式；E 域必须包含讨论阶段角色；验收必须在干净环境执行。
- 状态：accepted

## D-004 v1 Non-Goals
- 日期：2026-12-11
- 域：A 范围与验收
- 决策：v1 明确不做：多机分布式、多租户、模型微调、通用工具市场、移动端。其中多机分布式由 v2 开发，v1 只预留扩展接口、不做实现；其余四项 v1 不预留实现。
- 背景：A4 / Q-02 未决；Non-Goals 是范围蔓延的闸门，且直接决定 B（是否分布式）、E（执行器边界）、G（语言与存储）的取舍。
- 放弃方案：① v1 就上分布式——"验证过的单机"的扩展，不是绕过单机的捷径；② 完全不预留接口——v2 需重写 B 域；③ 连多租户、工具市场等一起预留——无故扩大 v1 面积。
- 影响：B 域按单机实现，但执行器、状态存储、通信边界必须抽象到"可替换"；E 域选型需留远程适配点；C / D / F 不受多租户约束。
- 状态：accepted

## D-005 v1 规矩文件清单与两层命名规则
- 日期：2026-12-11
- 域：A 范围与验收
- 决策：v1 只上五份规矩文件——`CONSTRAINTS.md`、`AGENTS.md`、`tasks.md`、`test.md`、`DECISIONS.md`，其余七份（A1–A7 / B1–B5 中的剩余项）留 v2。命名规则：开发层（构建编排器本身）的同类文件用全大写，如 `TASK.md` / `TEST.md`；运行层（产出教务管理系统）的流程文件与规矩文件用小写，如 `task.md` / `test.md`。
- 背景：A5 未决。8 份流水线产物已由 D-003 锁定；12 份规矩文件若全上，C 域工作量和每票输入上下文都会失控。
- 放弃方案：① 12 份全上——首条线跑不起来；② 只上 `tasks.md` / `test.md`——缺行为约束，agent 会乱改技术栈、重复已否决方案、自评打分；③ 两层同名文件不做大小写区分——无法判断归属，易互相覆盖。
- 影响：C 域先实现五份规矩文件的模板与写入校验；开发层文档统一大写命名；运行层产物与规矩文件统一小写命名；其余七份规矩文件留 v2。
- 状态：accepted
- 已被 D-067 取代：命名规则与规矩文件清单段（拆为开发层四份全大写 + 运行层产物全小写）

## D-006 一票的执行载体：独立子进程
- 日期：2026-12-11
- 域：B 运行时骨架
- 决策：运行层每派发一张票，就起一个独立子进程执行；进程结束即该次执行结束，不常驻、不复用。
- 背景：Q-03 未决；执行载体决定隔离方式、取消语义、状态存放位置与执行器适配层的形状。
- 放弃方案：① 常驻进程——执行体状态互相污染，隔离差；② CLI 交互会话——依赖终端交互，难自动化与可复现；③ 容器——v1 已排除分布式与多租户，容器只会增加环境复杂度。
- 影响：B 域编排器以子进程为单位派发与回收；D 域返工等于杀掉旧进程、重起新进程；取消 = 杀进程树；状态不能只存在进程内存里（牵动 Q-04）；E 域执行器需封装"起子进程 + 收输出契约"；需处理 Windows/Unix 进程树差异。
- 状态：accepted
- 已被 D-092 取代：子进程适用范围段（`direct` 类执行器在编排器进程内执行）

## D-007 状态真源：JSON 文件
- 日期：2026-12-11
- 域：B 运行时骨架
- 决策：运行层的状态真源为 JSON 文件——编排器状态、票状态、图状态都以 JSON 文件为唯一真源；SQLite 或外部 tracker 不参与 v1 的状态判定。
- 背景：Q-04 未决。D-006 已定票跑在独立子进程里且不常驻，状态必须外置、可检视、可 diff，否则进程退出即丢。
- 放弃方案：① SQLite——单机 v1 引入 schema 迁移与额外查询工具，检查状态不再"打开就能看"；② 外部 tracker——网络与账号依赖，违背 D-003 的干净环境验收；③ 进程内存态——子进程一退就丢，无法返工与恢复。
- 影响：B 域需定义 JSON 落盘位置与原子写入；F 域直接读 JSON 做可视化；D 域返工、熔断、恢复均以 JSON 为准；Q-19 存储选型被本项收窄为"JSON 文件 + 可选辅助存储"。
- 状态：accepted

## D-008 执行器按"是否写文件"切分（B0）
- 日期：2026-12-11
- 域：B 运行时骨架（原 E 域 Q-06，上调为 B0）
- 决策：执行器按"是否改文件"切分——凡是会写文件的活交给外包 CLI（Pi / Claude Code / DSH 等），只输出判断、不改文件的活由自研 runner 直接调用模型完成；不按角色切分。
- 背景：B0 未决；执行器形状决定 B 域派发方式与 E 域输出契约。按角色切分无法安放"读代码但一行不改"的 Reviewer，也不该为一条 pytest 开一个 CLI 会话。
- 放弃方案：① 全自研 runner 执行写文件——自研 harness 质量风险直接赌上；② 全外包 CLI——判断类活开 CLI 成本高、延迟大；③ 按角色切分——Reviewer、Tester 这类"读/跑但不改"的角色归不进任何一边。
- 影响：B 域派发前需按票/步骤判定"是否写文件"；E 域需两类执行适配器（CLI adapter / model adapter）；D 域返工只对写文件类重起 CLI；F 域观测需记录执行器类型；Q-15 角色集不因本切分而改变。
- 状态：accepted

## D-009 两种执行器共用三条硬边界
- 日期：2026-12-11
- 域：B 运行时骨架（B0 落地）
- 决策：编码票外包 CLI、文档票自研直调，但两种执行器都服从同一条父进程权威：① 超时、重试、杀进程树只由编排器决定；② 完成判据只认客观产物（退出码、git diff、探针结果、文件系统变化），不认 agent 自述；③ 两种执行器都返回同一 `OutputContract`。
- 背景：B0 已定混合路线；没有统一边界，父进程与外包 agent 会互相夺权，结果无法比较，E 域要写两套契约。
- 放弃方案：① 让外包 agent 自行控制超时与重试——父进程无法统一熔断；② 以 agent 文本自述作为完成判据——等于把幻觉当验收；③ 两种执行器各自定义输出格式——D 域与 F 域必须分支处理。
- 影响：E4 输出契约必须同时适配两种执行器；D 域返工与熔断只认客观产物；F 域记录执行器类型。
- 状态：accepted

## D-010 v1 首个 CLI harness：Claude Code
- 日期：2026-12-11
- 域：B 运行时骨架（B0 落地）
- 决策：`CliAgentExecutor` 先接 Claude Code headless（`claude -p` + JSON 输出），第二个接 `pi`；`dsh` 不作为 v1 前置。任何 harness 接入前必须通过四条验收：非交互一条命令跑完并退出、可指定工作目录、可拿到退出码 + 最终结果、过程日志可落指定路径。CLI 版本号写入 event log；升级版本必须重跑基线。
- 背景：B0 已定编码票外包；接口一次做对、实现先接一个，避免三份适配账同时开工。本机已验证 `claude` 与 `pi` 存在，`dsh` 未安装。
- 放弃方案：① 先接 Pi——需先验证四条，且不是本机默认；② 先接 DSH——本机未安装，第一条线会被环境卡住；③ 不写死任何 harness、只做通用模板解析——v1 多一层模板语法且无人验证。
- 影响：G 域把 Claude Code 列入环境前置；E 域 CLI 适配器只实现一个具体解析器；F 域记录 harness 版本。
- 状态：accepted

## D-011 并发模型：编码 3 槽 + allowed_files 互斥预检；文档票独立限流
- 日期：2026-12-11
- 域：B 运行时骨架（B4 / Q-13）
- 决策：`max_concurrency` 默认 3（可配置），但只约束编码票；编码票准入前必须与所有运行中编码票的 `allowed_files` 交集为空，重叠则排队。文档票不占这 3 个槽，只受 `ModelProvider` 限流（默认不设硬上限，可配置）。状态 JSON 只由编排器单写；合并冲突与预检漏网一律 `needs_human`。
- 背景：B4 / Q-13 未决；并行多智能体是 v1 卖点，验收要看得见；但 D-004 排除 Conflict-Resolver，不能让并发制造冲突。
- 放弃方案：① 串行（并发 1）——卖点看不见；② 不做 allowed_files 预检——冲突率高、人工介入吃掉并行收益；③ 编码/文档各固定配额——浪费槽位；④ 编码票无上限——冲突面最大。
- 影响：D 域调度需维护编码票资源锁；E 域 `allowed_files` 必须机器可读；F 域可展示并行票；G 域 `max_concurrency` 入配置。
- 状态：accepted

## D-012 v1 只抽四个端口
- 日期：2026-12-11
- 域：B 运行时骨架（B5）
- 决策：v1 抽象四个端口——`ExecutorAdapter`、`ModelProvider`、`TrackerAdapter`、`GitAdapter`，各提供一个实现；事件日志、状态存储、节点类型、tool/skill/mcp、文档解析器不抽象。
- 背景：B5 未决；D-004 要求预留扩展接口，但抽多了会拖慢第一条线。
- 放弃方案：① 只抽 2 个（执行器/模型）——v2 上 GitHub 要改编排器；② 全抽——接口爆炸；③ 不抽——违背 D-004。
- 影响：G 域目录按四个端口 + 具体实现组织；v2 的 GitHub 适配只新增 `TrackerAdapter` / `GitAdapter` 实现；C/D/E 域不得把自身能力塞进 B 端口。
- 状态：accepted

## D-013 崩溃恢复：JSON 检查点 + 启动对账
- 日期：2026-12-11
- 域：B 运行时骨架（B6）
- 决策：以 `state.json` 为检查点，启动时把 `RUNNING` 票标为 `INTERRUPTED`，清理其 worktree / 分支后重新入队；已 `DONE` 的票与已合并分支保留。父进程用 job object（Windows）/ process group（Unix）绑定子进程，退出时杀进程树；启动时清理状态中记录的孤儿 PID。`events.jsonl` 只做审计与 UI，不参与恢复；v1 不做 event sourcing。
- 背景：B6 未决；D-007 已把 JSON 定为唯一真源；外部子进程副作用无法重放。
- 放弃方案：① event sourcing——与 D-007 冲突且副作用不可重放；② 全丢重来——已完成阶段成本全丢；③ 不恢复——一次崩溃打断端到端验收。
- 影响：编排器需有启动对账阶段；D 域 `INTERRUPTED` 状态入状态机；F 域可显示恢复记录；G 域需处理 Windows / Unix 进程树差异。
- 状态：accepted

## D-014 Agent Infra v1 闭集
- 日期：2026-12-11
- 域：B 运行时骨架（B7）
- 决策：B 域 v1 只交付 8 项机制：状态机与单写 `state.json` + 启动对账；依赖队列与派发；子进程生命周期（启动 / 超时 / 杀进程树 / 退出码 / 日志）；四个端口及实现；输出契约 schema 校验（失败即失败）；`allowed_files` 白名单 + worktree 隔离 + 事后 diff；`events.jsonl` 追加写；run 目录与封存。明确不做：分布式、消息总线、event sourcing、动态重排图、内置 UI、工具市场、多租户、模型微调、图形化编排编辑器。
- 背景：B7 未决；Agent Infra 容易变成无底洞。
- 放弃方案：① 再缩小（只做状态 / 队列 / 进程）——编排器无法判断票是否真的完成；② 再扩大（含 HTTP / UI 后端）——把 F 域的活拖进 B；③ 不设闭集——范围蔓延。
- 影响：G 域按此闭集拆模块；F 域只能消费文件与事件；D / E 域不得要求 B 新增运行时能力而不走 ADR。
- 状态：accepted

## D-015 运行目录布局、run-id 与封存
- 日期：2026-12-11
- 域：B 运行时骨架
- 决策：每次 run 建 `runs/<run-id>/`，内含 `manifest.json`、`state.json`、`events.jsonl`、`graph.json`、`layout.json`、`artifacts/`、`logs/<ticket-id>/`、`quarantine/<task-id>/`、`control/`、`control/done/`、`control/rejected/`；F 的写通道只有 `control/` 与 `layout.json`：`POST /control` 写命令文件，`PUT /layout` 写布局；`manifest.json`、`quarantine/`、`control/rejected/` 对 F 只读。`state.json` 由编排器单写，采用 temp + rename 原子替换。run-id = 时间戳 + 短哈希，禁止递增编号与复用。run 结束即封存只读；重跑必须新建 run-id。
- 背景：B 域收口；A-scope 要求运行层与开发层物理隔离；两次 run 需要并存对比。
- 放弃方案：① 状态放项目根——两次 run 抢同一文件；② worktree 塞进 run 目录——归档巨大、Windows 路径长度风险；③ 递增 run-id——复用与覆盖风险，无法稳定对比。
- 影响：F 域按目录约定读数据，写 `control/` 与 `layout.json`；G 域实现封存 / 清理命令；A 域验收从 run 目录取产物。
- 状态：accepted
> 依据：A10 裁定（文档对齐，非新增能力）：补 `control/`、`quarantine/`、`manifest.json`、`control/rejected/` 的读写归属。
> 修订：D-073 / D-074 将 F 写通道扩展为 `control/<uuid>.json` 与 `layout.json`，由 F 本地页面服务写入。

## D-016 被试项目仓库位置与交付物
- 日期：2026-12-11
- 域：B 运行时骨架
- 决策：每个 run 在 `runs/<run-id>/project/` 初始化独立 git 仓库（`git init` + 空初始 commit）；编码票 worktree 落 `.se/worktrees/<run-id>/<ticket-id>/`，从 `project` 的 `main` 拉出；合并回 `main`。run 封存后 `project/` 即交付物，可打包或推 GitHub。开发层仓库不受影响。
- 背景：输入是一句想法，代码从零生成；worktree / 分支 / 合并需要一个仓库。D-002 要求不得污染开发层。
- 放弃方案：① 项目仓库放 run 目录外——交付物与快照分离，干净环境要管两处；② 复用开发层仓库——污染开发层；③ 不用 git——worktree / 回滚失效。
- 影响：G 域需保证 git 可用；A 域验收从 `project/` 取代码；F 域显示的是 `project/` 的图与状态。
- 状态：accepted

## D-017 防漂移执行强度
- 日期：2026-12-11
- 域：B 运行时骨架（B4，E6 / E7 继承）
- 决策：子进程 cwd 固定在票的 worktree；派发输入包写明 `allowed_files`；回收时用 `git diff --name-only` 与白名单比对，越界整票 `FAILED_DRIFT`，丢弃 worktree 并按返工处理。探针在同一 worktree 跑。v1 不做容器 / OS 级沙箱；worktree 之外的绝对路径写入列为残余风险，靠 cwd + prompt + 日志约束。
- 背景：B4 与 E6 / E7 交叉；编码 agent 乱改文件是 B0 列出的首要风险。
- 放弃方案：① 只事后校验、不固定 cwd——可能污染 run 外状态且查不出；② v1 上容器——Windows 复杂、慢，与单机低成本目标不符；③ 只信自述——违反 B0 硬边界。
- 影响：E 域输入包必须含 `allowed_files`；D 域返工需处理 `FAILED_DRIFT`；G 域探针在同一 worktree 执行。
- 状态：accepted

## D-018 票的读取与状态回写
- 日期：2026-12-11
- 域：B 运行时骨架（TrackerAdapter 语义）
- 决策：`task.md` 是 Planner 产出的只读输入；`TrackerAdapter` 解析成票写入 `state.json` 后不再回写 `task.md`。状态变化只进 `state.json`，UI 从 `state.json` 渲染；`task.md` 保持生成时原样，作为交付快照。不另出状态 markdown。
- 背景：D-007 已定 JSON 真源；若回写 `task.md` 会出现两个真源并污染 changelog。
- 放弃方案：① 双向回写 checkbox——两个真源；② Planner 直接吐 `task.json`——改 C 域契约；③ 结束时另出 `task-status.md`——多一份易混淆的生成物。
- 影响：C 域 `task.md` 字段必须可被代码稳定解析；F 域状态视图只读 `state.json`；changelog 不记录任务状态变化。
- 状态：accepted

## D-019 控制面：文件控制通道
- 日期：2026-12-11
- 域：B 运行时骨架（F6 的 B 侧）
- 决策：B 域不提供 HTTP API；UI / 人通过 `runs/<run-id>/control/` 下的 JSON 命令文件控制运行（`pause` / `resume` / `rerun-ticket` / `adjudicate`），编排器每个调度 tick 扫描并消费。处理完成移入 `control/done/`；请求被拒移入 `control/rejected/` 并写原因日志。被拒请求**不占幂等键**；重复投放同名命令文件按“已处理”跳过（仅 `done/` 中的文件名构成幂等键）。`pause` 默认只停止派发新票，运行中的票跑完；命令可带 `kill_running: true` 连带杀进程树。`rerun-ticket` 与 `adjudicate` 的 `task_id` 填任务项 ID，不填票 ID。
- 背景：B7 排除 UI 后端，但 D / F 域要求暂停、重跑、裁决。
- 放弃方案：① 本地 HTTP API——引入服务生命周期、端口、鉴权；② 同进程库 API——UI 崩溃会带崩编排器；③ 信号 / CLI——表达不了重跑单票与裁决。
- 影响：F 本地页面服务 `POST /control` 写命令文件，编排器仍只轮询文件；F 只读 `control/rejected/`；D 域 HITL 裁决走 `adjudicate`；G 域无需起业务 web 服务，F 的本地页面服务归 F。
- 状态：accepted
> 依据：A2 / A10 / A14 裁定（文档对齐，非新增能力）：区分 `done/` 与 `rejected/`，被拒不占幂等键，控制命令使用 `task_id`。
> 修订：D-074 允许 F 的本地页面服务代写 `control/<uuid>.json`；编排器接口不变，仍只认文件。

## D-020 合并策略与验收顺序
- 日期：2026-12-11
- 域：B 运行时骨架（GitAdapter 语义）
- 决策：编码票先在 worktree 过门；合并前若 `project/main` 已前进，rebase 到最新 `main` 并重跑探针；全绿后 `git merge --no-ff` 生成一个合并提交。冲突或重跑失败 → `needs_human`。
- 背景：B4 允许编码票并发；main 会在票执行期间前进，分支上绿不等于合并后绿。
- 放弃方案：① 直接合并不重跑——假验收；② squash merge——丢票内提交、整票回滚困难；③ 只允许 fast-forward——rebase 失败率高。
- 影响：`GitAdapter` 需实现 rebase / merge / 探针重跑；D 域返工以合并提交为回滚单位；changelog 以每票合并提交为边界。
- 状态：accepted

## D-021 一个编排器进程只服务一个 run
- 日期：2026-12-11
- 域：B 运行时骨架
- 决策：一个编排器进程只管理一个 run；要并行对比就起多个进程，各自受自己的 `max_concurrency` 约束。状态、控制、事件都锁在各自 `runs/<run-id>/` 下。
- 背景：run 目录已是天然边界；多 run 调度会撑大 B6 / B7。
- 放弃方案：① 一个进程管多个 run——需要跨 run 队列与资源池；② 全局单 run 锁——多一层锁，收益低。
- 影响：CLI 一次启动一个 run；F 域若要同时看两个 run，需开两个实例或做只读聚合；G 域进程管理按单 run 设计。
- 状态：accepted

## D-022 语言栈：Python 后端 + TypeScript/React 前端
- 日期：2026-12-11
- 域：G 工程基建（Q-07；由 B 域落地需求触发）
- 决策：编排器与运行层用 Python 3.13（`asyncio` + `pydantic` + `pytest`；Windows 进程树用 `psutil` + `pywin32` job object，Unix 用 process group）；UI 用 TypeScript + React（React Flow / X6）。两端以一份 JSON Schema 为契约（`state.json` / `control` 命令 / `OutputContract`），运行层与 UI 之间只走文件，不走 HTTP RPC。
- 背景：D-013 要求 Windows job object；B 域需要一个可测试、进程控制可靠的实现语言；F 域需要 React Flow 级别的图交互。
- 放弃方案：① 全 TypeScript——Windows job object 需 native addon，否则要推翻 D-013 降级为 `taskkill /T`；② 全 Python（NiceGUI / Streamlit / PyWebView）——图交互明显打折；③ Go/Rust 后端 + TS 前端——v1 开发速度与生态不划算。
- 影响：G 域拆 Python / TS 两个工具链与 CI job；C / E 域的 schema 用 pydantic 定义并生成 TS 类型；B 域四端口用 Python 实现；F 域 UI 用 TS / React Flow。
- 状态：accepted
> 依据：A1 裁定（文档对齐，非新增能力）：F 的 loopback-only 本地页面服务只发文件内容或写 `control` / `layout`，不是 HTTP RPC，不改变“运行层与 UI 只走文件”的边界。
> 修订：D-074 将“只读静态服务”扩展为带两个窄写端点的本地页面服务。

## D-023 v1 角色最小集：七个
- 日期：2026-12-11
- 域：E 执行层（E1）
- 决策：v1 角色集固定为七个——`PM`、`Architect`、`Planner`、`Coder`、`Tester`、`Reviewer`、`Fixer`。每个角色一套 prompt、一份 `role.yaml`；角色是岗位定义，可被多个执行实例占用（G-12）。
- 背景：E1 未决。D-003 把"多智能体讨论"写进成功判据，D-005 锁定运行层 8 份产物；五角色无法认领 proposal / require / spec / design 四份文档。
- 放弃方案：① 五角色，由 Planner 换提示词兼写全部文档——正是 L550-552 与 A 域反对的"万能 agent 换帽子"，讨论也会退化成执行层自言自语；② 在 PM / Architect 之外再拆 DocWriter / Summary 等文档角色——proposal/require/spec 同属产品判断、design 属架构判断，再拆只增 prompt 不增能力。
- 影响：E 域需 7 套 prompt 与 7 份 payload schema；C 域 8 份产物按角色认领（changelog 无角色，由代码生成）；D 域票的 `agent_role` 只能取这七个值；F 域按角色展示分工。
- 状态：accepted
- 已被 D-105 取代（角色集部分）：v1 角色集扩展为八个固定角色，新增第 8 个角色 `evaluator`；原七个角色与既有行为保持不变。

## D-024 角色定义：一角色一目录
- 日期：2026-12-11
- 域：E 执行层（E5 / E8 交叉）
- 决策：每个角色一个目录 `roles/<role>/`，内含 `role.yaml`（executor / model / capabilities / inputs / outputs）与 `prompt.md`；编排器启动时扫描全部角色并按 schema 校验。加角色 = 加目录；换 harness = 改一行配置。prompt 不内联进 YAML。
- 背景：E5 问模型路由配在哪、E8 问 prompt 放哪，两者必须同处，否则 prompt 与模型绑定会分家。7 角色 × 装备写在一份 `team.yaml` 会变成 merge 冲突高发区。
- 放弃方案：① 单文件 `team.yaml` 集中——几百行、diff 全红、prompt 内联不可读，单独引用又让一个文件管两处；② prompt 跟 skill 走——角色与装备解耦后，看不出某角色到底吃什么。
- 影响：G 域目录结构按 `roles/` 组织；D 域图节点只引用角色名；F 域可展示角色与装备；run 启动时按 D-015 把 roles 配置快照进 `manifest.json`。
- 状态：accepted

## D-025 工具权限用能力清单，不写 harness 原生参数
- 日期：2026-12-11
- 域：E 执行层（E6）
- 决策：`role.yaml` 用中立的 `capabilities` 词表声明权限——`fs:read`、`fs:write`、`shell`、`network`、`mcp:<name>`；各执行器 adapter 负责映射成自家参数（如 Claude Code 的 `--allowedTools` / 权限模式），adapter 不识别的条目视为不授予。禁止任何 harness 原生参数进入 `role.yaml`。
- 背景：E6 未决。D-017 只锁了 cwd 与 `allowed_files`，管不到"能不能联网、能不能跑 shell"。
- 放弃方案：① 原生参数直写（如 `claude_args`）——换 `pi` 时 7 份角色配置全要重写，违背 B0 "加 harness = 加 adapter + 改一行配置"；② 不声明、直接用 harness 默认权限——无法表达"Reviewer 只读、全员禁网"这类断言。
- 影响：两个 adapter 各需一张能力映射表；能力词表必须保持小（≤5），新词条先登记 glossary；D 域可在派发前按能力拒绝；F 域可展示角色能力。
- 状态：accepted

## D-026 输出契约 = 统一信封 + 角色载荷
- 日期：2026-12-11
- 域：E 执行层（E4）
- 决策：agent 只返回统一信封 `{files_modified, evidence, payload, self_report}`；`payload` 的结构由 `roles/<role>/output.schema.json` 定义（Reviewer 放分项 rubric，Coder 放改动说明）。先校验信封、再校验载荷；任一步失败即算一次失败，不做"尽力解析"。持久化的 `OutputContract` = 信封 + 编排器派生的 `status`。
- 背景：E4 未决；D-009 要求两种执行器共用一套契约，但未定角色专属内容放哪。
- 放弃方案：① 每角色一份完整独立契约——D / F 每加一个角色就要加一个分支，正是 D-009 想消除的；② 自由 JSON + 尽力解析——把幻觉放进判定链，与 D-014 冲突。
- 影响：D 域返工只读 `status` / `evidence`；F 域按信封渲染、详情看 payload；C 域写入层校验接在 payload 校验之后。
- 状态：accepted

## D-027 `status` 由编排器派生，agent 不得自报
- 日期：2026-12-11
- 域：E 执行层（E4）
- 决策：agent 返回的任何状态字段一律降级进 `self_report`；票的 `status`（`DONE` / `FAILED` / `FAILED_DRIFT` / `NEEDS_HUMAN`，完整取值集由 D 域 Q-10 定）由编排器按退出码、git diff 与 `allowed_files` 比对、探针结果、schema 校验结果算出。派生规则只有一处实现，必须可单测。
- 背景：D-009 说"只信客观产物，不信自述"；若信封让 agent 填 `status`，等于把自述请回判定链。
- 放弃方案：① agent 自报 + 纠偏——"agent 说 DONE、探针说红"谁赢没有可判定规则，返工与熔断不再是纯代码；② agent 自报 + 仅格式校验——等于把幻觉当验收。
- 影响：D 域熔断只依赖派生 `status`；F 域把 `status` 与 `self_report` 分栏；G 域测试需覆盖派生规则表；文档票也必须靠 schema + C 域写入校验提供客观判据。
- 状态：accepted

## D-028 模型绑定：角色级 + 票级覆盖，节点不带模型
- 日期：2026-12-11
- 域：E 执行层（E5）
- 决策：模型写在 `roles/<role>/role.yaml`；解析顺序 `票 > 角色`（与 B0 的 executor 解析同构）。`graph.json` 的节点只带 `agent_role`，不得携带 `model`。
- 背景：E5 未决；素材 L103-109 "每个角色 / 节点支持不同模型"与 L794-802 "流程与资源分离"冲突。
- 放弃方案：① 节点级 `model`——资源绑定写进冻结图，换模型要重生成 `graph.json`，违反流程/资源分离，D1 schema 与 F 渲染都要多背一个字段；② 只到角色、不开放票级覆盖——特殊票无法临时换强模型，且与 executor 的覆盖语义不一致。
- 影响：D1 schema 不含 `model`；D 域沿用同一套解析、不学第二套；需要强模型的门通过定义 `senior-qa` 之类角色变体实现。
- 状态：accepted

## D-029 v1 三件套只落地 tools + skills，不接 MCP
- 日期：2026-12-11
- 域：E 执行层（E6 范围）
- 决策：工具由 harness 现成提供；skill 是纯文本 `SKILL.md`（CLI 执行器挂目录，直调执行器内联进 prompt）；`role.yaml` 保留 `mcp:` 字段但 v1 恒为空，不接任何 MCP server、不写 adapter，空值即校验通过。
- 背景：E6；接 MCP 会引入 server 生命周期、启动失败处理、权限映射三块新面积，而 v1 验收不需要。
- 放弃方案：① 内置至少一个 MCP server 证明机制——收益只是演示，成本是三块新运行时能力，且与 D-014 排除"工具市场"不一致；② 完全不保留 `mcp:` 字段——v2 接 MCP 时要改角色 schema。
- 影响：G 域不需要 MCP server 进程管理；D-012 "不抽象 tool / skill / mcp"保持不变；F 域展示装备时 MCP 恒为空；v2 接 MCP 只填配置 + 写 adapter。
- 状态：accepted

## D-030 探针类岗位不建角色
- 日期：2026-12-11
- 域：E 执行层（E1 尾巴 / 岗位映射）
- 决策：`Pre-QA Selfcheck`、`JQA Audit` 是工具节点（纯命令 + 退出码），不设 `junior-qa` 角色；`Junior-QA` / `Senior-QA` 只作岗位别名（G-10），不进入角色集。角色数固定为 7。
- 背景：L704-792 把 `JQA Audit` 映射到 `Junior-QA`，容易被读成第 8 个角色；但 D-008 已定"跑测试不需要 agent"。
- 放弃方案：① 建第 8 角色 `junior-qa`，用便宜模型读日志初判——对已是确定信号的退出码增加成本与幻觉面，且与探针结论不一致时还要定义优先级；② 把 Senior-QA 也并进 `Tester`——Rubric 审查与写测试用例是两种专业判断，合并会削弱审查独立性。
- 影响：D 域的门直接消费探针结果；E 域 prompt 套数锁定 7；F 域需把"岗位"与"角色"分开显示。
- 状态：accepted

## D-031 文档票产物由编排器校验后落盘
- 日期：2026-12-11
- 域：E 执行层（E3 / E4 边界）
- 决策：文档票执行器只返回 `payload`；编排器在信封与 payload schema 校验、且 C 域写入层校验通过后，把产物写入 `runs/<run-id>/artifacts/`。文档票不开 worktree、不产生 git 改动；校验失败即票失败。
- 背景：G-25 定义文档票"不修改被试项目文件"；若执行器直接写项目文件，按 D-008 它就该算编码票，分类立刻崩。
- 放弃方案：① 执行器写项目 `docs/`——markdown 要走 worktree / 白名单 / 合并 / 回滚全套机器，成本远大于收益，还把文档失败变成合并冲突；② 执行器自己写 `artifacts/`——写盘时机与校验顺序失控，可能出现"未校验产物已落盘"。
- 影响：C 域产物根目录为 `artifacts/`（子布局仍归 C1）；D 域文档票返工不涉及 git reset；F 域直接读 `artifacts/`；若最终交付要带文档，封存时拷贝，归 A / G 域收尾。
- 状态：accepted
- 已被 D-039 取代：输出形态段（文档票仍返回完整信封，`files_modified` 必须为空数组；“只返回 payload”仅指 payload 是唯一落盘内容）

## D-032 返工输入复用同一套切片机制
- 日期：2026-12-11
- 域：E 执行层（E3）
- 决策：返工 = 输入包 `mode: rework`；`role.yaml` 的 `inputs` 增加可选切片 `prior_diff` / `prior_evidence`，由编排器注入。**哪些切片进返工**（是否连整节 design）留给 D 域 D9；E 只提供机制与空值语义——切片缺失且未标 `optional` 即拒绝派发。不另立"现场包"格式。
- 背景：E3 未决；G-08 已定义现场包为"原始票 + diff + 证据"三样。
- 放弃方案：① 独立现场包格式——造出第二条拼装、校验、哈希记录路径，D9 改主意时还要改格式；② 返工全量重给输入——漂移面与 token 成本同时上升。
- 影响：D 域返工只需切 `mode` 与切片选择；C 域需提供稳定可解析的锚点；diff 由 `GitAdapter` 产出。
- 状态：accepted

## D-033 不支持票内 HITL
- 日期：2026-12-11
- 域：E 执行层（E9）
- 决策：执行器一次性跑完、超时被杀、或失败重跑；不支持"跑到一半挂起等人确认"。HITL 只发生在票与票之间的闸门（门禁、合并前、`needs_human`），闸门位置由 D 域 D8 定；控制面仍走 D-019 的文件通道。
- 背景：E9 与 D8 交叉；D-010 的 harness 准入第一条要求非交互一条命令跑完并退出，D-006 已定"进程结束即执行结束"。
- 放弃方案：① 票内挂起 + 同一会话续存——headless CLI 没有稳定的跨进程会话续存保证，且与 D-006 冲突；② 交互式执行器——违反 harness 准入第 1 条，自动化起不来。
- 影响：D 域 HITL 只能在票粒度，需要更细控制就把票拆细；F 域不提供"agent 中途提问"交互；配置错误必须在派发前拒绝，不能跑起来再问。
- 状态：accepted

## D-034 一角色一执行器；`Tester` 只出 `test.md`
- 日期：2026-12-11
- 域：E 执行层（E6 / B0 落点）
- 决策：`role.yaml` 的 `executor` 是单值，票可覆盖（B0 落点规则不变）。`Tester` 绑 `direct`；v1 的测试停在 `test.md`（`deploy_cmd` / `probe_cmd` / 可观察断言）。确实需要测试代码文件时，由 `Coder` 以编码票实现，`test.md` 是它的只读输入。
- 背景：7 角色里只有 `Tester` 横跨文档票与编码票；B0 提到过"Tester 写测试代码时算编码票"。
- 放弃方案：① 一角色多绑定（`executor: {doc, coding}`）——为 1 个角色引入"多绑定 + 票型"解析，收益不抵复杂度；② 拆成 `test-author` / `test-coder` 两个角色——角色膨胀，且把"测什么"与"怎么测"的同一判断拆散。
- 影响：E 域 executor 解析保持单值；C 域 `test.md` 必须含真实可执行命令；D 域测试代码票归 `Coder`，受 `allowed_files` 与 diff 校验约束；"照着实现写测试"的串谋风险由 `test.md` 先行 + 只读压住。
- 状态：accepted

## D-035 讨论阶段：固定视角 + 结构化发言 + 规则终止
- 日期：2026-12-11
- 域：E 执行层（E1 / D-003 的讨论要求）
- 决策：讨论由 `PM`（提案）、`Architect`（可行性与架构风险）、`Planner`（可执行性与拆票代价）三个角色按固定视角进行；每次发言是一次文档票派发。每轮每人一条结构化发言 `{claim, evidence, risk, response_to}`，与输出信封同一套校验规则；**无证据的 `claim` 判无效发言**。编排器逐轮追加 `artifacts/discussion.md`。终止条件由规则判定，任一命中即停：① 轮数上限（默认 3）；② 本轮无新增风险；③ 角色以结构化字段明确喊停。未收敛是正常结局，去处三选一：a) 带 `open_questions` 前进——每条写明问题 / 各方立场 / 默认选择 / 复查触发条件 / 复查人，先按默认做；b) 把争议部分切成独立票或小实验；c) `needs_human`，列出分歧交人裁决。`discussion.md` 末尾必须有 `open_questions` 一节，缺失即产物不合格。
- 背景：D-003 把"多智能体讨论过程"写进 v1 成功判据，但 8 份产物里没有讨论记录；不定义形态，F 域无物可画。
- 放弃方案：① 自由对话 + LLM 汇总——没有停止条件、不可复现、记录非结构化，F 只能整段显示，返工也无法定位到"哪一轮的哪个风险"；② 讨论不落盘、只作为 prompt 上下文——不满足可视化验收，也无法复查。
- 影响：D 域定轮数上限与顺序并执行终止规则（默认 3）；F 域按轮渲染；`open_questions` 成为 proposal / require 的输入；每次发言是一次 `direct` 文档票，输入含上一轮记录切片；讨论产物校验失败与普通文档票同规则。
- 状态：accepted

## D-036 输入包 = 声明式切片 + 代码拼装
- 日期：2026-12-11
- 域：E 执行层（E3）
- 决策：`role.yaml` 的 `inputs` 声明本角色需要的切片——`ticket` / `design_section` / `test_cases` / `allowed_files` / `prior_diff` / `prior_evidence`；编排器按 task 行元数据（`design-section` / `test-cases`）从 C 域产物中精准抽出，用固定模板拼成 `input.md`（人读）+ `input.json`（机器读）。必需切片缺失即拒绝派发；agent 不得自行扩大上下文。
- 背景：E3 未决。C 域的 `design.md` / `test.md` 本来就是为精准抽取设计的，素材 L17-19 的"微上下文绑定"也要求只喂需要的部分。
- 放弃方案：① 全量上下文 + prompt 里写"只看 1.2 节"——token 成本与漂移面一起涨，C6 要求的"`test.md` 对编码执行者物理不可见"直接失效；② 让 agent 自己检索产物——不可复现，也无法在派发前校验"它凭什么能完成这活"。
- 影响：C 域产物必须有稳定可解析的锚点（D-018 已要求 `task.md` 可解析）；D 域派发前做切片完整性校验；输入包内容可哈希进 event log 供审计；F 域可展示每票实际输入。
- 状态：accepted

## D-037 执行器类别由票型决定，role.yaml 只声明默认与能力
- 日期：2026-12-11
- 域：E 执行层（E2 / E6 / B0 落点）
- 决策：执行器**类别**（`cli` / `direct`）由票型唯一决定：`coding` / `test-code` → `cli`，`doc` / `discussion` → `direct`。`role.yaml.executor` 只声明该角色的默认类别，启动时校验它与角色可承接的票型一致；票级覆盖只允许在同类内更换 `harness`（如 `claude` ↔ `pi`），不允许跨类别改 `executor`。
- 背景：D-008 定“按是否写文件切分、不按角色切分”，但 D-024 / D-034 把 executor 放进 role.yaml 并允许票级覆盖，形成两个权威源；不统一会让 direct 被派去跑编码票、CLI 被派去跑文档票。
- 放弃方案：① 角色为权威、票级可跨类别覆盖——`direct` 没有文件写入能力，`cli` 会绕过文档票 payload-only 落盘路径，D-008 与 D-031 同时失效；② 取消票级 harness 覆盖——换 harness 只能改 role.yaml，与 D-010“加 harness = 加 adapter”冲突。
- 影响：D 域生成票时必须带票型；RoleRegistry 启动校验 executor 与票型映射；F 域展示票型与 harness；B 域按票型选择 `CliAgentExecutor` / `DirectModelExecutor`。
- 状态：accepted
- supersedes: D-034（executor 解析段）

## D-038 编码票分普通 / 测试代码两类，test_cases 只注入测试代码票
- 日期：2026-12-11
- 域：E 执行层（E3 / E4 / Tester 落地）
- 决策：编码票分 `coding`（普通编码票）与 `test-code`（测试代码票）两类。`test_cases` 切片段只对 `test-code` 票注入；普通编码票不得声明 `test_cases`。`test.md` 对普通编码执行者不进入输入包；对测试代码票作为只读输入。物理权限机制归 C 域 C6。
- 背景：D-034 要求测试代码票的 Coder 拿 `test.md` 只读输入，但 D-036 的切片按角色声明，Coder 一旦声明 `test_cases` 就会让所有编码票都拿到；D-036 又把 C6 的“只读”误写成“不可见”。
- 放弃方案：① 不分子类型，Coder 所有编码票都可拿 `test.md`——D-034 的测试代码票特例失去意义，串谋面扩大；② 让 Tester 直接写测试代码——违反 D-034 的“Tester 只出 test.md”，并把测试代码排除在 `allowed_files` / worktree / diff 校验之外。
- 影响：D 域生成测试代码票时必须标 `test-code`；InputAssembler 按 `only_for` 过滤；C 域 C6 只需决定物理权限，不再决定“是否可见”；F 域可区分两类编码票。
- 状态：accepted
- supersedes: D-034（test.md 可见范围段）、D-036（切片适用条件段）

## D-039 文档票仍返回统一信封，files_modified 必须为空
- 日期：2026-12-11
- 域：E 执行层（E4）
- 决策：文档票返回与编码票相同的信封 `{files_modified, evidence, payload, self_report}`；`files_modified` 必须为空数组，非空即契约违约。`payload` 是唯一落盘内容；校验顺序仍为信封 → payload → C 域写入校验。D-031 的“只返回 payload”修正为“payload 是唯一产物内容”，其“编排器校验后落盘”不变。
- 背景：D-026 / D-009 要求所有角色、两种执行器共用同一 `OutputContract`；D-031 写“只返回 payload”，同句又要求信封校验，自相矛盾。
- 放弃方案：① 文档票只返回 payload、不套信封——D-009 的“同一 OutputContract”要在 B 域开例外，D / F / 校验器都要按票型分支；② 文档票单独一套契约——D-026 的统一信封退化为编码票专用。
- 影响：ContractValidator 对文档票也校验信封；`files_modified` 非空直接判失败；F 域统一按信封渲染；D 域返工只读 `status` / `evidence`。
- 状态：accepted
- supersedes: D-031（输出形态段）

## D-040 不引入角色变体，强模型审查由 Reviewer 单角色承担
- 日期：2026-12-11
- 域：E 执行层（E5 / E1 尾巴）
- 决策：v1 不引入 `senior-qa` 等角色变体，角色数固定为七，`agent_role` 只取七个小写值。`reviewer` 即 SQA 岗位，v1 直接在 `roles/reviewer/role.yaml` 绑强模型；票级 `model` 覆盖保留为逃生口，但 v1 没有内置门依赖它。
- 背景：D-028 的影响段提出用 `senior-qa` 角色变体实现强模型门；D-030 已把 `Junior-QA` 降为探针、角色数固定为 7；D-023 规定 `agent_role` 只能取七个值。D-030 之后模型审查只剩 Reviewer 一档，变体没有存在理由。
- 放弃方案：① 新增 `senior-qa` 第 8 角色——破 D-023 / D-030 的固定七角色，D / F 的角色枚举全要改；② 引入 `role_profile` 档位——为已被删除的两档 QA 需求新增一个配置概念，且让图节点重新携带资源绑定，违背 D-028 的流程 / 资源分离。
- 影响：D 域图节点只写 `agent_role`；F 域不展示角色变体；G 域 role.yaml 不需要 profile 字段；Reviewer 的强模型只改一处配置。
- 状态：accepted
- supersedes: D-028（角色变体段）

## D-041 role.yaml 一张总表 + 八名切片封闭词表
- 日期：2026-12-11
- 域：E 执行层（E5 / E6 / E8 / E3 收口）
- 决策：`roles/<role>/role.yaml` 按下列唯一 schema 校验；未知字段、未知枚举值一律启动即拒绝。
  - **身份**：目录名 = 角色代码 = `agent_role`，一律小写：`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer`；展示名可大写。
  - **`executor: cli | direct`**（必填）。
  - **`harness: <string>`**（cli 角色可选，缺省用全局 `default_harness`，v1 为 `claude`；direct 角色不得出现）：自由字符串；启动时校验 adapter 注册表存在该 harness，缺失即拒绝启动；新增 harness 只加 adapter，不改核心代码。
  - **`model`**（必填）分两支：`model.direct`（直调模型 id，传给 API）与 `model.cli`（模型名，作为参数传给 harness，名字空间由 harness 决定）。角色只能声明与 executor 类别匹配的那一支，另一支出现即拒绝；票级覆盖沿用同一命名空间（cli 票只认 `model.cli`，direct 票只认 `model.direct`）。
  - **`capabilities`**（默认 `[]`）：必须来自封闭能力词表 `fs:read` / `fs:write` / `shell` / `network` / `mcp:<name>`；未知词条启动即拒绝。`direct` 角色必须为 `[]`。v1 所有角色默认不授予 `network`；`coder` / `fixer` 只有 `fs:read` / `fs:write` / `shell`；MCP 只作为 `mcp:<name>` 词条，v1 恒空，删除独立 `mcp:` 字段。
  - **`inputs`**（必填）：切片段声明列表，每项 `{name, optional?, only_for?, mode?}`。`name` 必须来自八名封闭词表 `ticket` / `design_section` / `test_cases` / `discussion_transcript` / `prior_diff` / `prior_evidence` / `upstream` / `diff`，未知切片名启动即拒绝。`optional` 默认 `false`；`only_for` 只承载票型 `coding` / `test-code` / `doc` / `discussion`，`rework` 是模式、走独立 `mode` 字段，不得混入 `only_for`。适用票型下切片缺失且未标 `optional` → 拒绝派发。`allowed_files` 不单列为切片，作为 `ticket` 在 `coding` / `test-code` 票下的强制字段，始终注入，角色不得声明或关闭。
  - **`outputs`**（必填，可为空数组 `[]`）：产物类型封闭词表 `proposal` / `requirement` / `spec` / `design` / `task` / `test` / `review` / `changelog` / `discussion_summary`；未知值启动即拒绝。`changelog` 与 `discussion_summary` 是代码生成产物，不归任何角色。`outputs` 只声明产物类型；payload 结构固定由同级 `output.schema.json` 定义（七份，各自一份文件）。
  - **`skills`**（可选，缺省为空集）：全局共享 `skills/<name>/SKILL.md`，role.yaml 只引用名字；同名技能只允许一份，不得每角色复制；引用不存在的 skill 启动即拒绝。v1 七个角色 `skills` 为空集。
  - **必填与默认**：必填 `executor` / `model` / `inputs` / `outputs`（`outputs` 可为空数组）；默认 `capabilities=[]`、`inputs.optional=false`、`skills=[]`；cli 角色 `harness` 缺省用全局 `default_harness`（v1 `claude`）。
  - **首轮讨论**：`discussion_transcript` 对 `discussion` 票必需；第 1 轮占位由发起者（DiscussionRunner / 编排器）在派发前注入，校验器不对空历史开例外；缺失即拒绝派发。
  - **`upstream` 切片**：由票元数据按引用列表指定上游产物（如 `discussion_summary@<hash>` / `proposal@<hash>` / `requirement@<hash>` / `spec@<hash>` / `design@<hash>`），编排器按引用抽取；用于 PM / Architect / Planner / Tester 的文档流水线输入。
  - **`diff` 切片**：当前尝试的 `git diff`，用于 Review；`prior_diff` 仍是返工前的上一轮 diff，两者不得混用。
- 背景：D-024 / D-025 / D-026 / D-029 / D-034 / D-036 各说一块，role.yaml 出现 MCP 两个家、`outputs` 与 `output.schema.json` 关系不明、`skills` 仅存于 spec、`harness` 无字段、切片词表不够文档流水线与 Review 用等裂缝。
- 放弃方案：① 保持六条分散决策，只补 glossary——实现时各写各的，MCP / outputs / harness / 切片四处必然漂移；② 保留六名切片词表，把上游产物塞进 `ticket`、Review diff 走独立字段——形成三条制度外输入通道，角色声明看不全自己吃什么，启动校验管不到；③ 每个角色复制一份同名 skill——同名技能多份维护，改一处漏一处。
- 影响：G 域按此 schema 落 `roles/` 与全局 `skills/`；D 域派发前按 `only_for` / `mode` / 票型校验切片完整性；C 域 `outputs` 与产物认领按封闭词表；F 域按 role.yaml 展示装备；B 域 adapter 注册表提供 harness 名称；D-025 的“adapter 未知能力不授予”保留，但 role.yaml 层的未知词条改为启动拒绝。
- 状态：accepted
- supersedes: D-024（字段表）、D-025（MCP 声明段）、D-026（outputs / output.schema.json 分工段）、D-029（mcp / skills 段）、D-034（executor 单值 / 角色代码大小写段）、D-036（切片词表段）

## D-042 票 = 一次执行器调用；任务项 = 业务单位
- 日期：2026-12-11
- 域：D 编排器
- 决策：引入**任务项**（task item）作为运行层的业务 / 验收 / 回滚单位——它对应 `task.md` 的一行或一个文档阶段产物，承载 `deps`、`allowed_files`、锚点与尝试次数；**票**重新定义为一次执行器调用（一个子进程）及其完整输入输出，任务项按剧本展开成票链。票状态是唯一持久化的执行状态；任务项状态由票链与依赖派生（D-046）。
- 背景：G-02 把票定义成 `task.md` 的一行，D-006 又说一张票一个子进程，D-037 说票型唯一决定执行器；但素材 L515-543 的 Controller 把一个任务当工作项，内部要调 Coder、跑探针、叫 Reviewer、合并，一个工作项不止一个子进程。不拆层，三条已定决策必有一条要推翻。
- 放弃方案：① 票 = 工作项，步骤不算票——要改 D-006 的“一票一子进程”和 D-037 的“票型唯一决定执行器”，B 域派发循环也要跟着改；② 票与任务项合并成一个实体——无法同时表达“一个子进程”和“一个可回滚业务单位”。
- 影响：G-02 由 G-50 取代，新增 G-49；`spec-runtime.md` 的票状态机保留，另加任务项派生视图；F 左树显示任务项、右图 / 详情显示票；C 域解析 `task.md` 产出任务项；B / E 已定决策不变。
- 状态：accepted

## D-043 graph.json 由代码生成，两段式冻结
- 日期：2026-12-11
- 域：D 编排器
- 决策：`graph.json` 由编排器按代码内置的固定流程模板生成，LLM 不生成、不编辑图。冻结分两段：① run 初始化时写入 `workflow` 模板与规划阶段任务项（discussion → proposal → requirement → spec → {design, test} → task），标 `phase: planning`；② `task.md` 通过 C 域校验后，编排器解析出 coding / test-code 任务项，一次性原子追加进 `graph.json`，记 `task_graph_sealed_at`；此后图只读。运行时状态只进 `state.json`；`layout.json` 由 F 本地页面服务防抖写盘，编排器不读它做调度。
- 背景：Q1 A、Q10 A。`task.md` 是 run 中途由 Planner 产出的，run 启动时不可能知道 coding 任务项；但 D-014 排除动态改图，D-003 又要求可复现。
- 放弃方案：① LLM 生成 `graph.json`——多一个无验收、无返工路径的生成物，同一输入可能产出不同图；② 把规划阶段移出编排器、等 `task.md` 生成后再启动一次冻结——一次 run 被拆成两个系统，讨论与文档阶段不可观测，D-035 落空。
- 影响：D-044 schema 带冻结元数据；事件记录追加与封存；F 直接读 `graph.json`；`task.md` 非法 → run `failed`（D-058）；E 的 Planner prompt 需要产出 `allowed-files`（D-045）。
- 状态：accepted
> 依据：A3 裁定（文档对齐，非新增能力）。
> 修订：D-073 取消 `localStorage`，改为 `layout.json` 直接写盘。

## D-044 graph.json 结构与封闭节点词表
- 日期：2026-12-11
- 域：D 编排器
- 决策：`graph.json` 只有一个文件，含三块：`workflow`（`nodes` / `edges` / `playbooks`）、`tasks[]`、冻结元数据（`template_frozen_at` / `task_graph_sealed_at?`）。`nodes` 字段固定为 `{id, type, label, role?, ticket_kind?}`；`edges` 固定为 `{from, to, condition?}`，`condition ∈ {pass, fail}`；`playbooks` 是命名子图；`tasks[]` 字段固定为 `{id, phase, kind, playbook, deps, allowed_files, anchors, retry_limit?}`。`type` 取封闭词表 `start / end / verify / execute / discussion / gate / review / decision / rework / merge / human`。节点上不出现 `model` / `executor` / `inputs` / `outputs` / `allowed_files` / `retry_limit` / 运行时 `status`。
- 背景：D1；Q3 / Q4 / Q13 / Q19。`discussion` 是 Q19 引入的原子复合节点，补进 Q4 的执行语义词表。
- 放弃方案：① 照素材把 `inputs` / `outputs` / `retry_limit` / `allowed_files` 挂在节点上——复制 `role.yaml` 与任务项字段，换装备就要重生成冻结图，违反 D-028 的流程 / 资源分离；② 拆成 `workflow.json` + `tasks.json`——Twin Graph 不再是“一份图”，又多一个真源；③ 用素材五类节点 + `action` 字段——每个消费者要读两个字段，`data` 与 `hitl` 在 v1 没有落点。
- 影响：F 按 `type` 上色；G 校验模板；E 的 `role.yaml` 不改；D-045 提供 `allowed_files`；D-043 的冻结元数据进本 schema。
- 状态：accepted

## D-045 task.md 增加 allowed-files 元数据
- 日期：2026-12-11
- 域：D 编排器（跨 C 域接口）
- 决策：`task.md` 的行内元数据增加 `allowed-files`（逗号分隔的路径 / glob）。编排器原样解析成任务项的 `allowed_files`，并在所有 coding / test-code 票中强制注入。coding / test-code 任务项缺该字段或为空 → `task.md` 校验失败 → run `failed`。`scope` 保留为人读的模块标签，不参与白名单判定。
- 背景：D-011 的互斥预检与 D-017 的漂移校验都需要精确文件集合；C 域现有 `task.md` 元数据没有它，A6 的 `scope` 语义不足以当白名单。
- 放弃方案：从 `design-section` 或 `scope` 推导路径——启发式不可复现，容易放行不该改的文件或挡住该改的文件。
- 影响：C 域需把 `allowed-files` 加进 `task.md` 契约并在写入层校验（→ 转 C 域）；E 的 Planner prompt 必须产出该字段；D 的漂移校验直接消费；F 展示白名单。
- 状态：accepted

## D-046 状态取值集与任务状态派生
- 日期：2026-12-11
- 域：D 编排器
- 决策：票状态沿用 `spec-runtime.md` 的 7 值——`QUEUED / RUNNING / DONE / FAILED / FAILED_DRIFT / INTERRUPTED / NEEDS_HUMAN`。run 状态 5 值——`running / paused / needs_human / completed / failed`。任务项状态由票链与依赖派生，由编排器写入 `state.json.tasks[].status` 派生视图，取 `TODO / READY / RUNNING / BLOCKED / DONE / FAILED / NEEDS_HUMAN`（7 值）；票链仍是唯一持久化执行状态。文档状态用 `doc:` 命名空间、v1 三态，独立，永不参与票 / 任务 / run 判定。不新增 `CANCELLED` / `SKIPPED`；run `failed` 只用于不可恢复的启动 / 配置 / 校验错误或人工 reject。
- 背景：Q5 B、Q12 A、Q22 A。D-007 要求单一状态真源；D-019 没有 cancel 命令；D-003 不允许用 `SKIPPED` 产出不完整交付物。
- 放弃方案：① 任务项另存一套独立状态账本（不是从票链派生的视图）——第二真源，票完成 / 崩溃恢复时会出现两份状态不一致；② 加 `CANCELLED` / `SKIPPED`——前者没有产生路径，后者会让下游在缺依赖时继续跑；③ 任一 `NEEDS_HUMAN` 立即把 run 置 `needs_human`——状态与“仍在派发其他分支”的行为矛盾。
- 影响：F 只读编排器写入的 `tasks[].status`，不重算；C 的文档状态不受影响；D 的派生函数必须纯函数、可单测；`state.json` 只存任务项与票，不存独立 `task_status` 账本，只存派生视图 `tasks[].status`。
- 状态：accepted
- 已被 D-061 取代：文档状态取值段（六态 → `draft` / `approved` / `frozen`；`doc:` 命名空间保留）
> 依据：A7 裁定（文档对齐，非新增能力）：任务状态由编排器派生后写入 `state.json.tasks[].status`，前端只读。

## D-047 纯代码确定性调度，phase 仅分组
- 日期：2026-12-11
- 域：D 编排器
- 决策：调度完全由代码完成。任务项所有 `deps` 为 `DONE` 才进入 ready；任务项内部按剧本顺序出票；全局按确定性的 `(phase, task.md 顺序, 票序)` 排序；编码票准入受 3 槽与 `allowed_files` 互斥约束（D-011），文档票只受 `ModelProvider` 限流。`phase` 只是分组 / 展示字段，不是执行屏障。ready 集为空但仍有未终结任务项 → 判依赖环或配置错误 → `needs_human`。
- 背景：Q6 A、Q14 A。D-003 要求可复现；D-009 / D-014 要求纯代码；素材 L327 的“编排由大模型进行”在 v1 不用于选票。
- 放弃方案：① LLM 从 ready 集挑票——同一输入顺序不确定，失败时给不出可判定的“为什么现在跑这张”；② phase 屏障——第二套隐式依赖，压低并行，一张卡住冻结整个阶段。
- 影响：F 显示确定性队列；G 配置 `max_concurrency`；D-058 处理 ready 空与配置错误；事件记录选票理由。
- 状态：accepted

## D-048 运行时不拆任务项
- 日期：2026-12-11
- 域：D 编排器
- 决策：运行时不再拆分任务项。`task.md` 的颗粒度就是最终颗粒度；`task_graph_sealed_at` 之后只创建票，不创建新任务项。LEVEL 只作为任务项上的展示 / 统计元数据，不触发任何调度行为。任务项过大时走失败 / `needs_human`，或新开 run 改 `task.md`。
- 背景：Q15 A；Q10 已封存任务区；D-014 排除动态重排图。
- 放弃方案：派发前按 LEVEL / 规模一次性再拆——重新打开封条，要新 ID、重写依赖、重分 `allowed_files`、处理父任务回滚，且同一 `task.md` 可能拆出不同图。
- 影响：Planner 拆票质量成为关键；F 只把 LEVEL 当元数据；不需要拆分模块。
- 状态：accepted

## D-049 规划 playbook：spec 之后 design 与 test 并行
- 日期：2026-12-11
- 域：D 编排器
- 决策：规划阶段固定顺序为 `discussion → proposal → requirement → spec → {design, test} → task`。`design` 与 `test` 在 `spec` 之后互相独立、可并行；`task` 同时依赖两者；`task.md` 校验通过后追加 coding / test-code 任务项并封存任务区。`proposal` 每次 run 都产出（D-051）。
- 背景：Q16 B。Architect 读 spec + requirement，Tester 读 spec，两者输入独立；`task.md` 需要 `design-section` 与 `test-cases` 两类锚点。素材的 design → task → test 顺序会让 `task.md` 引用尚不存在的 TC。
- 放弃方案：① 严格串行 design → test → task——`test` 被迫等 `design`，两个独立角色被串行化，长期把测试与实现绑在一起；② design → task → test——`task.md` 无法引用 TC。
- 影响：模板用 `task` 的 `deps = [design, test]` 表达 join，不新增节点类型；F 显示并行文档分支；文档票不占编码 3 槽（D-011）；C 域必须保证 `test.md` 在 `task.md` 之前提供稳定 TC ID。
- 状态：accepted

## D-050 讨论是原子子 playbook
- 日期：2026-12-11
- 域：D 编排器
- 决策：`discussion` 是一个原子剧本节点，由专用 `DiscussionRunner` 执行。它内部最多 3 轮；每轮按 PM / Architect / Planner 各派一张 `discussion` 票；按 D-035 的规则终止；结束时写 `discussion.md`（含 `open_questions`）与 summary。外层图保持 DAG，不引入循环节点或回边。
- 背景：Q19 A；D-035 已经完整定义讨论规则；Q4 的节点词表没有 loop；Q10 要求任务区封存后不再变。
- 放弃方案：把每轮展开成图节点并加回边——调度器要支持有环图，每轮动态加节点，Q6 的拓扑就绪与“ready 空 = 依赖环”检测全部失效。
- 影响：F 从事件与 `discussion.md` 渲染轮次；讨论规则只在 `DiscussionRunner` 一处；图里只有一个“讨论”方块；E 的讨论角色与切片不变。
- 状态：accepted

## D-051 每次 run 都产出 proposal
- 日期：2026-12-11
- 域：D 编排器
- 决策：每次 run 在讨论结束后都由 `PM` 综合发言产出 `proposal.md`，作为 `requirement.md` 的上游；不设人工审批闸门（D-054）。人派活也不跳过 proposal。
- 背景：Q21 A；D-003 的成功判据包含“多智能体讨论过程 + 各阶段文档产出”；C 的 8 份流水线包含 proposal；L282-318 只豁免“闸门”，不豁免“产物”。
- 放弃方案：人派活就跳过 proposal——省一张廉价文档票，但丢掉“建设方案 / 评价”产物，讨论与 requirement 断开，E 的 `proposal` 输出与 C 的契约在 v1 变成死代码。
- 影响：规划剧本包含 proposal；F 展示；C 校验；PM 的输出契约被使用。
- 状态：accepted
- 表述由 D-060 明确：proposal 每次产出，但无审批闸门；`Decision Request` 改为“决策依据”

## D-052 返工一律干净重写
- 日期：2026-12-11
- 域：D 编排器
- 决策：每次失败尝试都丢弃 worktree / 分支 / 本次 diff；下一次尝试从当时的 `main` 重新拉干净 worktree。`prior_diff` / `prior_evidence` 只作为参考材料注入，永远不作为起点。文档票没有 worktree，返工是带上一轮证据重新调一次。不存在“打补丁模式”。例外见 D-056：任务项耗尽尝试后，最后一次失败保留为只读隔离区，仅供人裁决，永不用于自动返工。
- 背景：Q7 A；素材 L464“对模型来说重构比修改快”；D-017 的漂移处理；Controller 伪代码每轮 `git reset --hard`。
- 放弃方案：① 保留 worktree 打补丁——错误编辑层层叠加，需要 diff 应用与冲突处理，回滚 / changelog 变脏；② 只在 `FAILED_DRIFT` 时 reset——失败处理出现两套语义。
- 影响：D-056 隔离区；`GitAdapter` 每轮新建 worktree；changelog 只记录已合并的票；F 显示 attempt；单票 token 成本上升。
- 状态：accepted

## D-053 熔断：每任务项 3 次，局部阻塞，全局双杀
- 日期：2026-12-11
- 域：D 编排器
- 决策：每个任务项最多 3 次尝试（1 次初始 + 2 次返工，可配置）。门 / 探针不单独计次；每次尝试把门全跑一遍，失败即结束该次尝试。配置错误不消耗尝试（D-058）。单个 `NEEDS_HUMAN` 只阻塞该任务项及其下游，其他独立分支继续跑。同时有 2 个任务项处于 `NEEDS_HUMAN` → run 置 `paused` 并告警。单次尝试超时算一次失败（数值归 G 域配置，D 只定语义）。中断的尝试也计入一次（D-059）。
- 背景：Q8 A；Q2 B 决定计次单位只能是任务项；D-011 的并行卖点；D-017 已用丢弃 worktree 处理漂移。
- 放弃方案：① 任一 `NEEDS_HUMAN` 立即暂停整个 run——一张坏票冻住所有独立分支；② `FAILED_DRIFT` 单独计数——多一条记账规则，收益只是让漂移更早熔断；③ 按票计次——Coder → Reviewer → Fixer 每张票重置，永远熔断不了。
- 影响：`state.json` 按任务项存 attempt；F 显示次数与原因；G 配置上限；D-057 的 run 状态。
- 状态：accepted

## D-054 运行中唯一强制 HITL 是 needs_human 裁决
- 日期：2026-12-11
- 域：D 编排器
- 决策：运行中唯一强制人工介入是 `needs_human` 裁决——单任务 `adjudicate`（accept / reject / retry）；同时 2 个 `NEEDS_HUMAN` 触发全局 `paused`。不设 proposal 审批，不设合并前审批。run 自动跑完即 `completed` 并封存；对交付物的人工验收发生在 run 之外。人仍可随时用 `control/` 的 pause / resume / rerun-ticket / adjudicate 介入。
- 背景：Q9 A；D-003 要求干净环境端到端；L282-318 说人派活不需要 proposal 闸门；D-020 已定全绿自动 merge；D-033 限定 HITL 只在票边界。
- 放弃方案：增加 proposal 审批与每票合并前审批——阻塞无人值守的端到端验收，把 D-011 的 3 槽并行串行化，与 D-020 的自动 merge 冲突，还要求每次 run 都有人守着。
- 影响：F 只需裁决 UI；控制面不变；规划剧本不含审批节点；run 结束自动封存。
- 状态：accepted
- 表述由 D-060 明确：proposal 每次产出与无审批闸门并存

## D-055 返工输入 = 正常切片 + prior_diff / prior_evidence
- 日期：2026-12-11
- 域：D 编排器
- 决策：返工使用角色正常声明的切片，再加 `prior_diff` 与 `prior_evidence`。编码票 = `ticket`（含 `allowed_files`）+ `design_section`；测试代码票再加 `test_cases`；文档票 = `ticket` + `upstream` + `prior_evidence`。不为返工另立拼装器，也不强制裁掉 `design_section` / `test_cases`。
- 背景：Q11 A；D-032 要求返工复用同一套切片机制；D-041 已定切片封闭词表；L470-474 的三样是最小充分输入，不是上限。
- 放弃方案：硬编码“现场包三样”（ticket + diff + evidence）——去掉设计锚点，Fixer 容易把“让报错消失”当目标，并在拼装器里开出第二条分支。
- 影响：`InputAssembler` 不变；F 可展示每票输入；返工 token 略增；D-056 的裁决理由走 `prior_evidence`。
- 状态：accepted

## D-056 最后一次失败进只读隔离区，裁决语义
- 日期：2026-12-11
- 域：D 编排器
- 决策：任务项耗尽 3 次后，最后一次失败的 worktree 不删，转为只读 `quarantine/<task-id>`，并继续持有其 `allowed_files` 预留，直到裁决结束。`accept`：编码票把隔离区 `--no-ff` 合并进 `main`，不重跑探针，任务 `DONE`，下游解锁；文档票只在最后产物已过 C 校验时接受；事件与 changelog 记 `human_accept`。`accept` 不允许用于 `FAILED_DRIFT`（越界不能由人覆盖，只能 retry / reject）。`reject`：丢弃隔离区，任务 `FAILED`，下游 `BLOCKED`，run `failed`；改输入只能新开 run（`task.md` 只读）。`retry`：丢弃隔离区，attempt 归零，从当前 `main` 重开干净票，人工理由注入 `prior_evidence`。
- 背景：Q18 A；Q7 A；D-017 的白名单边界；D-018 的 `task.md` 只读；Q9 / Q17 / Q22 的裁决与 run 状态。
- 放弃方案：① 失败即删、不留隔离区——`accept` 没有可合并对象，编码票的裁决变成空操作；② `accept` 只对文档票有效——编码失败是最常见情形，人反而无法裁决；③ 保留 worktree 继续打补丁——违反 D-052 的干净重写；④ `retry` 只加 1 次不归零——人工介入后往往立刻再次耗尽；⑤ `reject` 保持 `NEEDS_HUMAN`——留下僵尸任务。
- 影响：`GitAdapter` 增加 quarantine / no-ff 合并；`state.json` 记录隔离区路径；F 展示隔离区与裁决；changelog 记 `human_accept`（仅编码票）；`allowed_files` 锁持有到裁决。
- 补充（#35b，用户确认的文档票例外）：文档 / 讨论票没有 worktree，耗尽后不创建隔离区；其 `accept` 仅当最后产物通过 C 校验时生效，通过则状态与事件记 `human_accept`（`merged=false`）并解封下游，但**不产生 commit、不写 changelog，也不发 `merge_completed` / `changelog_appended`**；C 校验失败 → `DOC_VALIDATION_FAILED`，任务保持 `NEEDS_HUMAN` 且 state / events / changelog 不变。上面 D-056 的编码票裁决语义保持不变。
- 状态：accepted

## D-057 run 状态语义
- 日期：2026-12-11
- 域：D 编排器
- 决策：run 状态按调度器“现在还能不能干活”判定：`running` = 还有可派发的票（即使某个任务项 `NEEDS_HUMAN`，其他分支照跑）；`paused` = 人工 `pause` 或 2 个任务项同时 `NEEDS_HUMAN` 触发全局停派；`needs_human` = 没有可派发工作且至少一个任务项 `NEEDS_HUMAN`；`completed` = 所有任务项 `DONE` + changelog 已生成 + 已封存；`failed` = 人工 reject 或不可恢复的启动 / 配置 / 校验 / 内部错误。任务项状态按 D-046 派生。
- 背景：Q17 A、Q22 A；Q8 的局部阻塞与全局双杀；D-011 的并行。
- 放弃方案：① 任一 `NEEDS_HUMAN` 立即把 run 置 `needs_human` 但继续派票——状态与行为矛盾，F 与控制面无法解释；② 队列空即 `completed`，不看结果——把失败伪装成成功，验收脚本还得另读 summary。
- 影响：F 顶部状态；控制面 pause / resume；启动对账；D-053。
- 状态：accepted

## D-058 配置错误分启动期与派发期处理
- 日期：2026-12-11
- 域：D 编排器
- 决策：启动校验错误（图 schema、`role.yaml`、`task.md` 格式 / 锚点 / `allowed-files`、playbook 引用）→ run 在任何派发前 `failed`。派发时输入拼装错误（必需切片或锚点在产物里找不到、输入哈希不一致等）→ 任务项立即 `NEEDS_HUMAN`，**不消耗 attempt**；run 状态按 D-057 判定。人可以修产物 / 配置后 `adjudicate retry`，或新开 run。
- 背景：Q23 A；`spec-runtime.md` 已定“配置错误拒绝派发、不消耗重试次数”，但未定之后怎么办；Q6 的 ready 空检测。
- 放弃方案：① 保持 `READY`、每个 tick 记错误——重试不会自愈，烧 CPU、刷事件，run 永远不终结；② 当成一次失败尝试——违反 spec-runtime，把预算花在非 agent 错误上。
- 影响：`InputAssembler` / 启动校验器需区分错误类别；F 显示配置错误；事件记录；run 终态。
- 状态：accepted

## D-059 中断的尝试计入一次失败
- 日期：2026-12-11
- 域：D 编排器
- 决策：`RUNNING` 票在启动对账时转为 `INTERRUPTED`，该次尝试计入任务项的 3 次尝试上限；attempt 在派发时递增，不因重启回退。人工 `adjudicate retry` 仍可把 attempt 归零。
- 背景：D-013 只说清理并重新入队，未定是否占预算；不计数会让崩溃成为免费重试。
- 放弃方案：不计入——基础设施故障不该惩罚任务，但会让“崩溃—重启—再崩溃”无限循环，且无法暴露系统性问题。
- 影响：启动对账把 `INTERRUPTED` 计入 attempt；F 可显示中断次数；D-053 的 3 次上限包含中断。
- 状态：accepted

## D-060 `proposal.md` 每次 run 都产出，但不设审批闸门
- 日期：2026-12-11
- 域：C 文档契约（跨 D）
- 决策：每次 run 在讨论结束后都由 `pm` 产出 `proposal.md`，作为 `requirement.md` 的上游；人派活也不跳过。`proposal.md` **不含审批请求字段**，原 `Decision Request` 改为 `决策依据`，记录为什么做、收益是否覆盖成本、接受哪些风险。D-051 的“每次产出”与 D-054 的“无审批闸门”同时成立：产出与闸门是两件事。
- 背景：M1。素材 L282-318 的“人派活不需要 proposal / 批准才允许后续文档”只描述闸门，不描述产物；D-051 已定每次产出，D-054 已定不设 proposal 审批。C 草稿仍把 `Decision Request` 写成必填闸门。
- 放弃方案：① 按需产出、人派活跳过——讨论与 `requirement.md` 断开，`proposal` 输出契约在 v1 变成死代码；② 保留审批闸门——阻塞无人值守的端到端验收，与 D-054 冲突，并要求每次 run 有人守着；③ 把 `Decision Request` 保留为“建议批准”软闸门——仍会让实现者误以为可以阻塞派发。
- 影响：C 的 `proposal.md` 字段表与写入校验；D 的规划剧本；E 的 `pm` 输出契约；F 的产物视图。
- 状态：accepted
- 修正表述：D-051 的“每次产出”与 D-054 的“无审批闸门”是两件事；不 supersedes（二者与本品不冲突）

## D-061 文档状态只留三态：`draft` / `approved` / `frozen`
- 日期：2026-12-11
- 域：C 文档契约
- 决策：文档状态只取 `draft` / `approved` / `frozen`，在状态 / UI 中序列化为 `doc:draft` / `doc:approved` / `doc:frozen`。只有编排器能改：① 生成并通过 C 写入校验 → `draft`；② 信封 + payload + C 写入校验 + 该任务项剧本中的 review 节点（若有）全过 → `approved`；③ run 封存 → `frozen`。人不直接改；人只能通过 `control/` 间接影响。`in_review` / `stale` / `archived` 在 v1 没有对应机器动作，删除。
- 背景：M4。D-046 只定 `doc:` 命名空间，未定取值；唯一枚举来自 A5，而 D-005 已把 A5（`spec-artifacts.md`）列入“其余七份留 v2”。v1 必须有一组有产生者、消费者和校验点的状态。
- 放弃方案：① 保留 A5 六态——`in_review` / `stale` / `archived` 没有机器动作，是死状态，写入校验无法判定；② 允许人直接改 `doc_status`——绕过“编排器单写”，制造第二真源；③ 把审查状态并入 `doc_status`（如 `reviewed`）——与票 / 任务 / run 状态混用，违背 D-046；④ 取消文档状态——F 无法区分“已落盘未审查”与“已审查”。
- 影响：C 状态机与权限矩阵；F 文档视图；D 封存；E 文档票校验；A5 六态在 v1 不再使用。
- 状态：accepted
- supersedes: A5 六态枚举在 v1 的使用（D-005 已把 A5 推迟到 v2）；D-046 的 `doc:` 命名空间保留

## D-062 统一使用 `requirement.md`，废弃 `require.md`
- 日期：2026-12-11
- 域：C 文档契约
- 决策：运行层产物统一为 `requirement.md`，产物类型枚举统一为 `requirement`；`upstream` 引用统一为 `requirement@<version>`。`require.md` / `require` 是废弃写法，任何模板、字段、引用、索引都不得再使用。
- 背景：M2。D-041 的 `outputs` 词表、`spec-execution.md`、`upstream@hash` 全部用 `requirement`；素材与 C 草稿混用 `require`。Windows 上两个文件名是两个文件，不能靠缩写或大小写兼容。
- 放弃方案：① 保留 `require.md` 作为别名——同一产物两个文件名，引用歧义，`check-refs` 无法判定；② 继续混用——产物词表与文件名不一致，E 的 `upstream` 可能引用到不存在的文件；③ 用大小写区分——Windows 大小写不敏感，且违背 D-005。
- 影响：C 字段表 / 索引 / 校验；A-scope 文案；D 规划剧本；E `upstream` 引用；F 展示。
- 状态：accepted
- 修正：素材 L302/L310 与 C 草稿中的 `require.md`（非决策，不 supersedes）

## D-063 产物根为 `artifacts/` 平铺，仅审查单开子目录
- 日期：2026-12-11
- 域：C 文档契约
- 决策：运行层产物固定放在 `runs/<run-id>/artifacts/`，平铺九类：`proposal.md`、`requirement.md`、`spec.md`、`design.md`、`task.md`、`test.md`、`discussion.md`、`changelog.ndjson`、`CHANGELOG.md`；审查单放 `artifacts/review/<task-id>.md`，每个任务项一份。`artifacts/` 下不得出现其他子目录或文件名。
- 背景：M6 / C1。D-015 与 D-031 已把产物根定为 `artifacts/`；审查单若平铺会因不同任务项互相覆盖。
- 放弃方案：① 每任务项一个目录（`artifacts/<task-id>/task.md` 等）——路径深、Windows 路径长度风险、与平铺契约和 `check-refs` 不一致；② 全部平铺、审查单也平铺——不同 `task-id` 互相覆盖，多个任务项的审查只剩最后一份；③ 产物放 run 根或 `docs/`——D-031 已排除，且与开发层污染。
- 影响：C 布局 / 权限 / 校验；D 落盘路径；F 读取；G 封存。
- 状态：accepted
- supersedes: C1（`artifacts/` 子布局未定）

## D-064 不引入 `outbox/`，执行器结果落 `logs/<ticket-id>/result.json`
- 日期：2026-12-11
- 域：C 文档契约（跨 B）
- 决策：运行目录不引入 `outbox/`。执行器结果文件固定为 `runs/<run-id>/logs/<ticket-id>/result.json`，stdout / stderr 与 agent 日志同目录；编排器只从该路径收结果。
- 背景：M7。你的布局清单列了 `outbox/`，但 A/B/D/E 的已定决策中没有任何一条提到它；D-006 已定票是子进程，结果由父进程从子进程输出与日志收集。无写者 / 读者的目录不能进入契约。
- 放弃方案：① 新增 `outbox/`——没有产生者与消费者，重复日志落点；② 把结果放 `artifacts/`——与文档产物混用，C 的路径白名单和写入校验都会混乱；③ 只读 stdout、不落文件——崩溃后无法复查，F 也读不到。
- 影响：B 的日志布局；C 不把 `outbox/` 写进契约；F / G 读 `logs/<ticket-id>/result.json`。
- 状态：accepted

## D-065 `task.md` 只保留静态清单，不写 `[x]` 勾选
- 日期：2026-12-11
- 域：C 文档契约
- 决策：`task.md` 只用静态清单行（`- [ ]`），不写 `[x]`，运行时不回写、不勾选。任务进度只从 `state.json` 派生。
- 背景：M8。C 草稿沿用素材的 `- [ ]` / `- [x]` 勾选状态；D-018 已定 `task.md` 永不回写。允许 `[x]` 就等于允许一个第二真源。
- 放弃方案：① 保留 `[x]` 回写——与 `state.json` 双真源，changelog 也会被污染；② 保留 `[x]` 但只读——用户会误以为可勾，且文档与状态不一致；③ 完全去掉清单符号——与素材形态差异过大，Planner 生成成本变高。
- 影响：C 的 `task.md` 模板与写入校验；D 的解析；F 只读 `state.json`。
- 状态：accepted
- 修正：C 草稿中 `- [x]` 的写法（非决策，不 supersedes）

## D-066 `discussion.md` 是第 9 份契约，追加式且必须含 `open_questions`
- 日期：2026-12-11
- 域：C 文档契约
- 决策：`runs/<run-id>/artifacts/discussion.md` 是第 9 份契约产物，追加式：每轮 `## R<round>`，每条发言 `### <role>-R<round>`，末尾必须有 `## open_questions` 一节；缺节即产物不合格。`discussion_summary` 产物类型映射到本文件。
- 背景：M11。D-035 规定“缺 `open_questions` 即产物不合格”，有校验就必须有契约；C 草稿只定义 8 份流水线产物，没有给 `discussion.md` 字段与小节。
- 放弃方案：① 不立契约，只在 D 的 DiscussionRunner 里校验——C 写入层无法统一校验，F 也没有稳定结构可渲染；② 每轮生成独立文件（`discussion-r1.md` 等）——轮次引用与 `response_to` 定位困难，封存时还要额外合并；③ 把讨论记录并入 `proposal.md`——丢失轮次与发言结构，违反 D-035。
- 影响：C 字段表 / 校验；D 的 DiscussionRunner；E 的发言 payload；F 按轮渲染。
- 状态：accepted

## D-067 两层规矩文件拆开：开发层四份全大写，运行层产物除 `CHANGELOG.md` 外全小写
- 日期：2026-12-11
- 域：C 文档契约（跨 A / G）
- 决策：开发层 `docs/` 只保留四份全大写规矩文件：`AGENTS.md`、`CONSTRAINTS.md`、`DECISIONS.md`、`CONTEXT.md`，由人写；运行层契约产物除 `CHANGELOG.md` 外全部小写（`CHANGELOG.md` 为约定俗成的全大写例外），固定在 `runs/<run-id>/artifacts/`。`docs/` 下的 `spec-*.md`、`README.md`、域文件不改名。`tasks.md`（开发层规矩文件，复数）与 `task.md`（运行层产物，单数）不是同一个文件；v1 运行层只定义 `task.md`，`tasks.md` 不进入运行层。A1–A7 / B1–B5 的其余内容标 v2，不再全量合并进 `AGENTS.md`。
- 背景：M12 / M13 / M14。D-005 的五份清单混了三份大写、两份小写，而同条的命名规则是“开发层全大写、运行层小写”；A-scope 又把五份都当运行层规矩文件。现有 `docs/` 文件名也不是全大写。若不拆，任何一边都违反 D-005。
- 放弃方案：① 五份全放运行层、全小写——与 D-005 的字面清单冲突，且 `AGENTS.md` / `CONSTRAINTS.md` / `DECISIONS.md` 是开发层人写文件；② 五份全放开发层、全大写——`task.md` / `test.md` 是运行层产物，没有输入契约；③ 把 `docs/` 下所有文件改成全大写——`spec-*.md` / `README.md` / 域文件全部要重命名，索引成本无收益；④ 保留 A1–A7 / B1–B5 全量合并——把已推迟的七份规矩文件提前纳入 v1，违反 D-005。
- 影响：C 的两层路径与权限矩阵；README 索引；G 的目录；D 的规划输入；A-scope 的规矩文件清单。
- 状态：accepted
- supersedes: D-005（命名与规矩文件清单段）

## D-068 changelog 双文件：`changelog.ndjson` 真源 + `CHANGELOG.md` 派生物
- 日期：2026-12-11
- 域：C 文档契约
- 决策：`runs/<run-id>/artifacts/changelog.ndjson` 是唯一真源，一行一条 JSON，只追加，仅代码 / 编排器写；`runs/<run-id>/artifacts/CHANGELOG.md` 在 run 封存时由代码从 ndjson 汇总生成，只读，禁止手写。机器版字段见 `spec-doc-contracts.md` §3.9。
- 背景：M16 / Q-17。C 草稿说 changelog 双层，但未定机器版是 md 还是 ndjson；D-009 / D-041 已定 changelog 必须由代码生成、不归任何角色。逐行 JSON 最易被程序和 F 消费，写坏一行也不毁整份。
- 放弃方案：① 单份 `changelog.md` 内嵌结构化块——程序解析脆弱，一行坏掉整份不可读；② 单份 `changelog.ndjson`——人读体验差，交付物缺少可读变更记录；③ 两份都允许手写——双真源，违反 D-009 / D-041；④ 人读版由 Summary Agent 生成——七角色中没有、也不许有 Summary。
- 影响：C 字段 / 校验 / 校验脚本；D 合并后追加；G 封存；F 展示。
- 状态：accepted
- supersedes: Q-17（changelog 机器版格式）

## D-069 文档版本 = 内容哈希前 8 位，三处同一算法
- 日期：2026-12-11
- 域：C 文档契约
- 决策：文档版本 = 规范化全文（含 frontmatter；UTF-8、LF、去尾部空白、移除 `version` 行）的 SHA-256 前 8 位小写十六进制。`depends_on: id@version`、`upstream` 引用（`proposal@<version>` 等）、输入包哈希三处使用同一算法；不引入递增计数器。
- 背景：M17 / C3。A5 只写 `depends_on: id@version`，未定义 `version`；D-041 已要求 `upstream` 引用带哈希，给出了强先例。若版本是递增整数，就需要额外版本状态，制造第二真源。
- 放弃方案：① 递增整数——需要版本账本与写入协调，第二个真源，跨 run 对比还要另存映射；② 文档一改不升版——引用无法判定是否同一份，返工与审计失效；③ 使用完整 64 位哈希——路径与可读性差，前 8 位已足够做 run 内冲突检测；完整哈希可另存 ndjson 供审计；④ 用文件 mtime / 大小——不可复现，跨平台不稳定。
- 影响：C 的 `version` 字段与校验；E 的 `upstream` 引用；D 的输入哈希；F 显示；G 封存对比。
- 状态：accepted
- supersedes: Q-16 的版本语义部分

## D-070 `state.json` 带 `seq`，`events.jsonl` 带同源序号
- 日期：2026-12-12
- 域：F 可观测与 UI（跨 B / D）
- 决策：`state.json` 顶层带单调递增整数 `seq`（从 1 开始，每次原子写递增一次）；`events.jsonl` 每行带同源 `seq`，同一次状态变更追加的事件共享该序号。写序为先追加事件并 `fsync`、再原子写 `state.json`；界面只渲染 `seq <= state.seq` 的事件。
- 背景：`state.json` 整体替换、`events.jsonl` 只追加，没有共同序号会出现“状态已 `DONE`、事件未到”的撕裂视图；F 的轮询需要一条对齐线。
- 放弃方案：① 不给序号、只按时间戳对齐——时钟回拨 / 同毫秒多事件无法判定先后；② 前端各自维护快照——两份时钟，刷新即丢；③ 用 event sourcing 重放——D-013 已排除，副作用不可重放。
- 影响：编排器每次写 `state.json` 维护 `seq`；事件写入带 `seq`；F 过滤未确认事件；G 域测试需覆盖崩溃在 state / event 之间的恢复。
- 状态：accepted
> 依据：A16 裁定（文档对齐，非新增能力）

## D-071 布局坐标由浏览器 `localStorage` 持有，磁盘 `layout.json` 由人写入
- 日期：2026-12-12
- 域：F 可观测与 UI
- 决策：v1 拖拽只改屏幕坐标；坐标按 run 隔离存浏览器 `localStorage`（key `se.layout.<run-id>`），不写磁盘；持久化布局仍只有磁盘 `layout.json` 一份。磁盘 `layout.json` 是基线，由人写入，F 只读。F 服务端不提供任何写接口；工具栏提供「回到磁盘布局」和「导出全量 `layout.json`（下载）」，导出文件由人手动放回 run 目录。
- 背景：D-043 要求布局只写 `layout.json` 且不影响调度；F 的只读静态服务不能写盘；直接给服务端加写接口会破坏 D-019 的文件通道边界。
- 放弃方案：① 服务端写 `layout.json`——新增写接口，违背只读静态服务；② 拖拽即写磁盘——浏览器无法直接写本地文件，且会绕过人审；③ 只用 `localStorage`——刷新换机器即丢，无法交付布局。
- 影响：F 的拖拽实现排最后，可标 `v1-deferred` 回退为人手写磁盘；`layout.json` schema 不扩展；编排器仍不读 `layout.json`。
- 状态：superseded by D-073
- 已被 D-073 取代：`localStorage` 方案取消，改为 `layout.json` 直接写盘。
> 依据：A3 裁定（文档对齐，非新增能力）

## D-072 F 形态与实时通道：只读静态 Web + 文件轮询
- 日期：2026-12-12
- 域：F 可观测与 UI
- 决策：F 为网页，由 F 自起 loopback-only 只读静态文件服务（默认 `127.0.0.1:4173`），只发文件内容，不承接业务请求、不调用编排器、不提供 RPC；实时刷新用轮询 `state.json` + 按 offset 追 `events.jsonl`，不使用推送通道或长连接；观测粒度为节点进出 + 每票三事件，tool / token 级不进契约。
- 背景：D-019 / D-022 要求“文件即接口”；F 需要把刷新方式与观测粒度定稿，Q-18 才能结案。
- 放弃方案：① 桌面壳——只是打包问题，v1 增加分发成本；② 推送通道 / 长连接——引入第二套传输契约与连接生命周期；③ tool / token 级——需穿透 harness，D-014 与 spec-runtime §6 已排除。
- 影响：F 只读静态服务；编排器不新增 HTTP；F 只消费节点 / 票级事件；Q-18 结案。
- 状态：accepted
- 部分被 D-074 取代：“只读静态服务 / 不承接业务请求”段；轮询与观测粒度保留。
> 依据：A1 / A5 / A6 裁定（文档对齐，非新增能力）

## D-073 `layout.json` 是布局唯一真源，F 本地服务防抖写盘
- 日期：2026-12-12
- 域：F 可观测与 UI
- 决策：`layout.json` 是布局唯一真源；节点坐标与 viewport 变化后防抖 300ms，由 F 本地页面服务 `PUT /layout` 原子写盘（temp + rename）；取消 `localStorage`、导出 / 回导流程。`layout.json` 只含 `viewport` 与 `nodes`（节点 ID → `{x, y}`），不存 `edges`、节点顺序、状态、`label` / `role`。
- 背景：D-071 的 `localStorage` 方案让磁盘不是唯一真源；BLOCKED-2 已拍定直接写盘。
- 放弃方案：① `localStorage` 覆盖 + 导出——存在两份布局，刷新 / 换机丢；② 人手写盘——无法拖拽即时保存；③ 服务端写 `graph.json`——越界。
- 影响：F 服务新增 `PUT /layout`；D-015 写通道扩展；D-043 的 `localStorage` 句作废；编排器仍不读 `layout.json`。
- 状态：accepted
- supersedes: D-071
> 依据：A3 二次裁定（BLOCKED-2）

## D-074 F 本地页面服务新增窄写端点 `POST /control`
- 日期：2026-12-12
- 域：F 可观测与 UI（跨 B / D）
- 决策：F 的本地页面服务在 loopback 上接受 `POST /control`，body 必须是 `pause` / `resume` / `rerun-ticket` / `adjudicate` 四种之一；界面用 `Idempotency-Key`（UUIDv4）作文件名，校验通过后原子写 `control/<uuid>.json`，编排器仍只轮询文件；其他 type 返回 `400`，不落文件；不提供 RPC、不调用编排器。语义拒绝（如任务存在 `RUNNING` 票）由编排器移入 `control/rejected/`，不占幂等键。
- 背景：BLOCKED-1 已拍定；D-072 的“只读静态服务”不足以让界面落盘命令。
- 放弃方案：① 人手动放文件——体验差且易错；② 直接调用编排器 / RPC——违反 D-019、D-022；③ 只做下载——仍要人搬文件。
- 影响：F 服务有唯一窄写端点；控制命令形状仍按 D-019；D-072 静态段由本项扩展；G 不新增服务。
- 状态：accepted
- supersedes: D-072 的“只读静态服务 / 不承接业务请求”段（轮询与粒度保留）
> 依据：A2 二次裁定（BLOCKED-1）

## D-075 manifest 展示字段冻结
- 日期：2026-12-12
- 域：F 可观测与 UI（跨 G）
- 决策：F 只读 `manifest.roles[].{model, executor}` 与 `manifest.versions.*`；`manifest.roles[]` 每项还必须含 `role`（七角色代码之一）作为行键。字段名 `roles` / `role` / `model` / `executor` / `versions` 冻结，G 域以后只许加字段、不许改名。缺字段按 F 规范降级显示，不推断。
- 背景：BLOCKED-3 已拍定；F 需要展示角色装备与版本，但没有字段契约。
- 放弃方案：① F 直接读 `roles/` 或 `role.yaml`——越过 run 快照，运行中变更会漂移；② 允许字段改名——F 解析脆弱；③ 只显示 `state.versions`——缺少角色装备。
- 影响：G 的 manifest 生成；F 的角色 / 版本面板；跨 run 对比。
- 状态：accepted
> 依据：A10 二次裁定（BLOCKED-3）

## D-076 git 操作统一走 git CLI subprocess
- 日期：2026-12-12
- 域：G 工程基建（G4）
- 决策：所有 git 操作（init / worktree / diff / rebase / merge / reset / log）统一通过 `subprocess` 调本机 `git` CLI；不引入 pygit2 / libgit2 / dulwich 等库。`gh` CLI 只在 v2 GitHub 适配中使用，v1 不调用。
- 背景：G4 未决；D-020 要求 rebase + `--no-ff`，D-016 要求 worktree；G-infra §3 倾向 CLI 但未落决策。
- 放弃方案：① pygit2 / libgit2——Windows 原生依赖与构建成本高，错误信息不如 CLI 直接；② dulwich——纯 Python，但 worktree / rebase 支持不完整；③ 直接调 GitHub API——v1 单机、不依赖账号（D-004）。
- 影响：`GitAdapter` 封装 CLI 调用与退出码；CI runner 自带 git；Windows 路径与 CRLF 由 CLI 处理；v2 的 `gh` 只新增适配，不改核心。
- 状态：accepted

## D-077 测试分 unit / contract / e2e 三层
- 日期：2026-12-12
- 域：G 工程基建（G5）
- 决策：v1 测试固定三层：单测（纯函数 / 决策表 / 解析器）、契约测（pydantic ↔ JSON Schema ↔ TS 类型、C 检查器、`role.yaml` / `task.md` / graph / state / control / layout）、e2e（假 provider + 假 CLI + 临时 git 仓库跑完整 run）。用 pytest marker `unit` / `contract` / `e2e` / `live`；CI 只跑前三层，`live` 仅手动。
- 背景：G5 未决；`spec-runtime.md` §5 与 `spec-execution.md` §5 已给出接缝与场景，但没有命名与命令。
- 放弃方案：① 只做单测——无法验证跨进程 / 文件 / git 行为；② 只做 e2e——失败定位慢、覆盖不了规则组合；③ 引入第三方 BDD 框架——v1 不需要额外语法层。
- 影响：CI 三个 job；测试目录按层分；e2e 只依赖假实现；`live` 不进 CI。
- 状态：accepted

## D-078 FakeProvider 与 FakeCliHarness 为 v1 必备
- 日期：2026-12-12
- 域：G 工程基建（G6 / Q-20）
- 决策：`FakeProvider`（实现 `ModelProvider`）与 `FakeCliHarness`（可脚本化假 CLI）v1 必须交付；e2e 与 CI 默认只用假实现，不读模型 API key、不联网；真实 provider / harness 只进 `live` 手动测试。Q-20 结案。
- 背景：G6 / Q-20 未决；没有假实现，e2e 烧钱且不可复现。
- 放弃方案：① 只做录制回放——录制内容会随 prompt 漂移，维护成本高；② 用真实模型跑 CI——费用、网络、不确定性；③ 只做 mock 单测——覆盖不了完整 run。
- 影响：`src/se/runtime` 暴露两个假实现；`tests/fixtures` 放场景与假 CLI 脚本；CI 不配置 secrets。
- 状态：accepted

## D-079 CI 使用 GitHub Actions 单一 ci.yml，本地执行同一组命令
- 日期：2026-12-12
- 域：G 工程基建（G7）
- 决策：v1 CI 只在 GitHub Actions 上运行，仓库内只有一个 `.github/workflows/ci.yml`；本地开发执行与该文件完全相同的命令（ruff / mypy / pytest / npm lint / typecheck / test / build），不维护第二套本地 CI 脚本。Python job 跑 Ubuntu + Windows 矩阵（Windows 覆盖 job object / 进程树）；UI job 只跑 Ubuntu；e2e job 只跑 Ubuntu。
- 背景：G7 未决；D-013 / D-022 要求 Windows 进程树；D-003 要求干净环境验收。
- 放弃方案：① 只本地跑——PR 无门禁；② 另建 Jenkins / GitLab CI——多一套配置与凭据；③ 写一份本地脚本再让 CI 调它——脚本与 workflow 双维护，容易漂移。
- 影响：PR 必须全绿；Windows 失败视为阻断；不引入 CI 专用 secrets；本地命令见 `spec-infra.md` §3.4。
- 状态：accepted

## D-080 目录按域包组织，包根 `__init__.py` 是唯一公开 API
- 日期：2026-12-12
- 域：G 工程基建（G8）
- 决策：Python 代码放 `src/se/<domain>/`，域包为 `cli` / `config` / `contracts` / `orchestrator` / `agents` / `runtime` / `tracker` / `vcs` / `probe` / `changelog`；每个包的 `__init__.py` 是唯一公开 API，其余实现放 `_internal/` 或下划线开头。UI 放 `src/ui/`（React 应用 + `server/` 页面服务）；`roles/`、`skills/`、`schemas/`、`tests/` 在仓库根；不按 `domain / infra / api` 分层。
- 背景：G8 未决；D-012 影响段要求目录按四个端口 + 具体实现组织；G-infra §3 要求深模块与窄入口。
- 放弃方案：① 按层分（domain / infra / api）——跨层改动要动多个目录，端口实现散落；② 平铺 `src/*.py`——无包边界，测试无法只依赖窄入口；③ 单一大包 `se/`——公开与内部混在一起，删模块会牵连。
- 影响：测试只 import 包根；新增端口实现只加包内文件；CONTEXT 路径同步为 `src/se/...`；`src/ui/server/` 的实现归 F，G 只定运维契约。
- 状态：accepted

## D-081 代码规范与门禁
- 日期：2026-12-12
- 域：G 工程基建（G9）
- 决策：Python 用 `ruff check` + `ruff format` + `mypy`（`src/se` 全量）；TS 用 `eslint` + `tsc --noEmit` + `prettier`；`.pre-commit-config.yaml` 提供本地可选钩子，CI 强制执行同一组检查，不依赖 pre-commit 是否安装。
- 背景：G9 未决；D-022 已定 Python / TS 双工具链。
- 放弃方案：① 只 lint 不做类型检查——契约字段漂移无法在 CI 拦住；② black + isort + flake8——三套工具重复配置；③ 强制 husky——Node 侧钩子覆盖不了 Python。
- 影响：PR 门禁；`pyproject.toml` / `eslint.config.js` / `.pre-commit-config.yaml`；不引入运行时依赖。
- 状态：accepted

## D-082 开发层一工单一分支，CI 绿 + 一次人工过目后 squash merge
- 日期：2026-12-12
- 域：G 工程基建（G10）
- 决策：开发层每个工单从 `main` 拉一个分支 / worktree（`feat/<ticket-id>`）；完成后开 PR；CI 必须全绿；至少一次人工过目；由人执行 squash merge 到 `main`；`main` 保护，禁止直接 push；agent 不自合。该策略只约束开发层，运行层编码票仍按 D-020 的 rebase + `--no-ff` 合并。
- 背景：G10 未决；D-020 只定运行层合并；glossary G-19 明确开发层人主导、人验收。
- 放弃方案：① trunk-based 直接 push——无 PR 门禁，回滚困难；② agent 在 CI 绿后自动 merge——缺少人工过目，违反开发层人验收；③ 保留 merge commit——开发层历史噪音大，squash 更易读；运行层的 `--no-ff` 语义不受影响。
- 影响：PR 模板需含工单号与测试命令；CI 门禁；agent 只开 PR；`main` 保护规则。
- 状态：accepted
- 衔接：默认流程始终有效；`D-120`、`D-122`、`D-123` 仅在总开关与阶段开关同时开启、且满足 `D-121` 策略时扩展受控自动合并，不改变本条默认的人工 squash merge 路径。

## D-083 本地页面服务：实现归 F，运维契约归 G
- 日期：2026-12-12
- 域：G 工程基建（F 交接）
- 决策：F 的本地页面服务（`127.0.0.1:4173`，静态只读 + `POST /control` + `PUT /layout`）的实现、构建与端点契约归 F；G 只定运维契约：由操作员以 `npm --prefix src/ui run serve -- --run <run-id> [--port 4173]` 启动；独立前台进程，v1 不守护、不自拉起；默认只绑 `127.0.0.1:4173`，端口占用立即非 0 退出并提示，不自动换端口，可 `--port` 覆盖；与编排器不同进程、不同启停顺序，编排器不知道 UI 存在。
- 背景：F 刚定稿，页面服务缺进程归属；D-019 影响段写“F 的本地页面服务归 F”“G 无需起业务 web 服务”，D-074 写“G 不新增服务”。
- 放弃方案：① G 另写一个 Python 页面服务——与 F 的端点契约双实现，违反 D-019 / D-074；② 编排器同进程起 UI——UI 崩溃带崩编排器，违反 D-021；③ 自动换端口——URL / Origin 校验与文档地址漂移，多实例更易混。
- 影响：`src/ui/server/` 随 F 交付；G 的 spec 只写启动 / 端口 / 生命周期；不新增 G 服务。
- 状态：accepted

## D-084 页面服务写端点：不设 token，loopback + Origin + 形状校验
- 日期：2026-12-12
- 域：G 工程基建（F 交接）
- 决策：`POST /control` 与 `PUT /layout` v1 不设 token / 登录；仅绑定 `127.0.0.1`；请求带 `Origin` 时只接受 `http://127.0.0.1:<port>`；`POST /control` 只做 D-074 的 type / 字段形状校验，`PUT /layout` 只做 `spec-ui.md` §6 的 schema 校验；通过后 temp + rename 原子写。持久留痕就是命令文件本身：`control/<uuid>.json` 被消费进 `done/`，被拒进 `rejected/`；非法请求写服务 stderr，不落 run 目录。
- 背景：F 交接要求写死写端点边界；本机任意进程本来就能直接写 `control/`，token 不构成安全边界。
- 放弃方案：① token / 登录——增加 F 与人的配置成本，防不住同机进程；② 绑定 `0.0.0.0`——把控制面暴露到局域网；③ 服务端做命令语义判断——越界到编排器职责，违反 D-074。
- 影响：F 服务实现；G 的运维文档；UI 必须用 `127.0.0.1` 访问（`localhost` 的 Origin 会被拒）。
- 状态：accepted

## D-085 control/rejected/ 随 run 封存，不自动清理
- 日期：2026-12-12
- 域：G 工程基建（F 交接）
- 决策：`control/rejected/` 是 run 审计的一部分，随 run 一起封存只读；v1 不自动清理、不按条数 / 时间裁剪；它只随人工动作增长，不随调度 tick 增长。清理只允许整 run 删除：由 `se gc` 只删除已 sealed 的 run；不提供单文件删除命令，也不清理 `.se/worktrees/`（孤儿 worktree 由启动对账处理）。
- 背景：F 交接要求定生命周期；D-015 已定 run 结束封存只读；D-019 已定 rejected 不占幂等键。
- 放弃方案：① 定时清空 rejected——丢审计，且无法解释历史拒绝；② 达到 N 条后裁剪——审计被静默截断；③ 按文件删除——破坏 run 目录的整块封存语义。
- 影响：F 只读展示；`se gc` 的安全边界；run 目录保留策略。
- 状态：accepted

## D-086 封存门：manifest.sealed_at 非空即拒绝写与重启
- 日期：2026-12-12
- 域：G 工程基建（F 交接）
- 决策：`manifest.json` 增加 `sealed_at`（ISO-8601，可空）。run 进入 `completed` / `failed` 时由编排器写入；`se seal <run-id>` 可幂等补写。封存后：① UI 写盘前只检查 `manifest.sealed_at`，非空返回 `409 RUN_SEALED`；② 编排器拒绝启动 `sealed_at` 非空的 run；③ 要再跑同一输入必须新建 run-id，不得复用 / 解封。该检查只读 `manifest.json`（F 只读清单内，A11），不读 `state.json`、不做命令语义判断。
- 背景：F 交接要求 rejected 随 run 封存；D-015 定封存只读；D-075 允许 G 在 manifest 加字段。
- 放弃方案：① 只靠文件系统只读——Windows 目录只读属性不阻止新建文件；② UI 读 `state.json` 判断封存——越过 D-074“不读 state”；③ 允许解封复用 run-id——与 D-015 的“禁止复用”冲突。
- 影响：`manifest.schema.json` 增加 `sealed_at`；F 服务写端点；`se seal` / `se gc`；启动校验。
- 状态：accepted

## D-087 单票行数上限的例外与预估义务
- 日期：2026-12-12
- 域：G 工程基建
- 决策：铁律 #2（单票 ≤300 行）保留。新建子系统类工单在建票时必须预估行数并拆到 300 行以内。已有实现若超限、但审查有效（blocking 全部落在本票范围内），允许一次性记 DONE，并把实际行数与例外理由写进 DEVLOG。同一原因不得例外第二次。
- 背景：#4 页面服务一次交付最小 UI 工程与服务实现共 1057 行，门禁全绿但按铁律 #2 本应拆单；拆单会改变已实现内容的交付边界，需给一次性放行与后续预防口径。
- 放弃方案：① 直接放宽到无上限——单票体量失控，审查与回滚成本上升；② 一律打回重拆——已通过审查的整块实现被机械切割，收益低；③ 只记 BLOCKED 不结案——已有效的实现无法进入主线。
- 影响：DEVLOG 的记录义务；后续建票的行数预估；同一原因不得二次例外。
- 状态：accepted

## D-088 orchestrator 的调度与判定必须分文件
- 日期：2026-12-12
- 域：D 编排器（G 工程基建）
- 决策：`src/se/orchestrator/_internal/` 的调度主循环（挑票、起子进程、持久化）留在 `orchestrator.py`；单票结果判定 `derive` 与终态事件构造 `finished_event` 放在 `outcome.py`。公开 API 仍只经 `src/se/orchestrator/__init__.py` 暴露，`outcome.py` 属于 `_internal/`。
- 背景：#5 假票跑全程把调度与判定写进同一文件，单文件 338 行，按铁律 #2 无法在 300 行预算内交付；判定逻辑与调度生命周期混在一起，审查与后续拆票都缺少稳定切口。
- 放弃方案：① 继续单文件并按 D-087 例外放行——同一原因已用于 #4，不得二次例外；② 按行数机械切分同一文件——切口跨函数边界，语义不成立；③ 把判定暴露为公开 API——违反包根暴露约定。
- 影响：orchestrator 新功能按调度 / 判定分文件落位；`outcome.py` 的测试仍只经 `se.orchestrator` 包根入口。
- 状态：accepted

## D-089 单票行数预算只计生产代码
- 日期：2026-12-12
- 域：G 工程基建
- 决策：单票 ≤300 行的预算只统计 `src/` 下的生产代码；`tests/` 与 fixtures 不计入。
- 背景：测试是验收证据，为凑行数砍测试会直接制造缺陷（#2 已有先例）；把测试计入预算会诱导缩水测试，或把测试拆成没有验收意义的碎票。
- 放弃方案：① 维持全量计入——测试与实现争预算，#2 的失败回滚 / fsync 缺口正是在压缩测试时漏掉的；② 完全不限行——生产代码体量失控，审查与回滚成本上升。
- 影响：后续建票按 `src/` 生产代码预估；按此口径 5a 生产 196 行合规，5b 生产新增 340 行（净 321）仍超 300，是否再拆见 QUESTIONS.md。
- 状态：accepted

## D-090 每张票的 verify 必须覆盖 acceptance
- 日期：2026-12-12
- 域：G 工程基建
- 决策：每张票的 verify 必须覆盖它的 acceptance。acceptance 里写了什么可观察结果，verify 里就必须有能产生该结果的真实命令（不是单元测试直调内部函数）。做不到就说明这张票的边界不对，拆票，不许降级成内部单元测试。
- 背景：工单 #3 的验收要求“跑完流程标 completed”，但 verify 只跑了 `tests/unit/test_run_smoke.py` 并直调 `se.cli.main()`；集成验收时 `se run` 只建空 run、`status` 停在 `running`、`events.jsonl` 为空，缺口直到干净环境验收才暴露。
- 放弃方案：① 沿用只跑单测的 verify——可观察结果无人验证，缺口会拖到集成验收；② 让 acceptance 迁就现有测试——把验收降级成内部实现细节，等于取消验收。
- 影响：建票时 acceptance 与 verify 必须同源；#8 的 verify 直接运行 `se run` 并断言 `state.json` / `events.jsonl` / `graph.json`。
- 状态：accepted

## D-091 单票行数阈值由 300 调整为 400
- 日期：2026-12-12
- 域：G 工程基建
- 决策：单票净生产代码行数上限从 300 调整为 400；`tests/` 与 fixtures 仍不计入。
- 依据：已交付 9 张票的实测净行数为 196 / 219 / 316 / 321 / 1057，除 1057 属明显过大外，其余均落在 200–330，说明 300 定得过紧，导致连续记例外。400 能容纳正常子系统的单票交付，同时仍能拦住需要拆分的大票。
- 背景：D-087 的一次性例外连续触发；D-089 把预算收敛到 `src/` 生产代码后，300 仍偏紧。
- 放弃方案：① 维持 300——继续制造例外；② 放宽到 500+——拦不住需要拆分的大票。
- 影响：CLAUDE.md 铁律 #2；D-087 的补充说明继续有效；后续建票按 `src/` 生产代码预估。
- 状态：accepted
- supersedes: CLAUDE.md 铁律 #2 的 300 行阈值（D-087 的例外机制保留）

## D-092 票的执行载体按执行器类别区分
- 日期：2026-12-12
- 域：B 运行时骨架 / E 执行层
- 决策：票仍定义为「一次执行器调用」（D-042 / G-50）。`cli` 类执行器（写文件的编码票）每票起独立子进程，D-006 的子进程要求只适用于这一类；`direct` 类执行器（含规划执行器 G-77 与直调模型）在编排器进程内完成调用，不产生子进程与 pid。`ticket_dispatched.pid` 对 `direct` 票为 `null`，`ticket_finished` 与票状态语义不变。
- 背景：#8 的 `se run` 最小链路用进程内规划执行器跑 7 张 `direct` 票；G-50 / D-006 的「一票一子进程」与 D-008 / D-037 的 `direct` 执行器冲突，glossary 自相矛盾，复审判 blocking。
- 放弃方案：① 让 `direct` 票也起子进程——无隔离收益，增加启动延迟与 pid 管理面；② 把票重新定义为「一次子进程」——与 D-042 的任务项 / 票分层冲突，`direct` 票无处安放；③ v1 不使用 `direct` 执行器——文档流水线与规划阶段无法在无模型环境下跑通。
- 影响：G-23 / G-50 表述；spec-orchestrator §1 / §4.1 / §4.4 的「子进程」措辞；事件表中 `pid` 可空；runtime 端口实现。
- 状态：accepted
- supersedes: D-006（子进程适用范围段）

## D-093 新增文档状态变更事件 `doc_status_changed`
- 日期：2026-12-12
- 域：D 编排器 / F 可观测与 UI（跨 C 文档契约）
- 决策：编排器在按 D-061 推进文档 `doc_status` 时追加 `doc_status_changed` 事件，字段 `artifact`（`artifacts/` 相对路径）、`doc_id`（frontmatter `doc_id`）、`from` / `to`（`draft` / `approved` / `frozen`）。事件只进 `events.jsonl` 与 UI 时间线，不参与票 / 任务 / run 判定。`spec-orchestrator.md` §4.9 的事件清单与 `spec-ui.md` §1.2 的事件表同步登记，事件总数 19 → 20。
- 背景：#10 修复「doc_status 停在 draft」时，需要让 `draft → approved → frozen` 三态推进可被外部观察；只改文件 frontmatter 无法在事件时间线上证明状态推进，也无法让 F 在轮询中更新文档徽章。
- 放弃方案：① 不新增事件、只靠文件轮询——UI 需要额外解析每份产物的 frontmatter，且事件时间线缺一条审计记录；② 复用 `run_status_changed` 承载文档状态——两个命名空间混用，违反 D-046；③ 把 `doc_status` 写进 `state.json`——制造第二真源，违反 D-061「只有编排器推进、文档状态不参与判定」。
- 影响：`spec-orchestrator.md` §4.9 事件清单；`spec-ui.md` §1.2 事件表（19→20）；glossary G-78；编排器事件写入；F 文档徽章刷新。
- 状态：accepted

## D-094 一票一因果单元
- 日期：2026-12-13
- 域：G 工程基建
- 决策：一张票只承担一个可独立描述的因果单元。多个互不相干的修复（如 4 个 nit）必须各建一张票，不许打包。行数上限（D-091 的 400）是结果约束，不是切分依据；切分依据是「这件事能不能独立验收、独立回滚」。
- 背景：#10 把封存时序 / changelog 坏行 / doc_status / task.md 解析这 4 个互不相干的 nit 打包成一张票，实测净 448 行、超 D-091 上限 48 行，只能套用例外；问题出在建票切面，不在行数本身。
- 放弃方案：① 继续按行数切票——行数只是结果，无法保证每张票可独立验收；② 允许打包并用例外兜底——例外会被反复触发（D-087 已有前车之鉴）。
- 影响：CLAUDE.md 铁律 #2 追加补充说明；后续建票以「可独立验收、独立回滚」为切分依据；D-087 / D-091 的例外机制保留，但不得用于打包票。
- 状态：accepted

## D-095 门禁跑全量 pytest（含 e2e），不得用 marker 排除
- 日期：2026-12-13
- 域：G 工程基建
- 决策：门禁跑全量 `pytest` 前先执行 `npm --prefix src/ui run build`；不得用 `-m "unit or contract"` 之类把 e2e 排除在外——e2e 是门禁的一部分。
- 背景：#11 删除 `FakeCliHarness.probe` 后，`tests/e2e/test_fake_ticket.py` 仍以 `probe=harness.probe` 构造 Orchestrator，全量 `uv run pytest -q` 为 3 failed；但门禁只跑 `-m "unit or contract"`（73 passed、13 deselected），回归未被门禁拦住，只被审查抓到。
- 放弃方案：① 继续只跑 unit/contract——e2e 接线回归会长期漏检；② 让 e2e 依赖外部已构建的 dist 并在缺失时跳过——跳过等于没有门禁。
- 影响：CLAUDE.md 铁律 #4 追加说明；门禁固定为“先 `npm --prefix src/ui run build`，再 `uv run pytest -q`”，静态检查照旧；CI 同步。
- 状态：accepted

## D-096 单票行数阈值由 400 调整为 500
- 日期：2026-12-13
- 域：G 工程基建
- 决策：净生产代码上限 400 → 500。依据：新建子系统阶段连续三张票落在 430–456（#10 448、#11 ~430、#12 456），400 已连续产生例外，说明该阈值对「新建」类工单不成立。500 之后不再设例外；凡超过 500 的票必须建票阶段就拆。
- 影响：CLAUDE.md 铁律 #2 与 D-087 补充说明同步为 500；D-087 的例外机制自 D-096 起不再适用于 500 以内，超过 500 一律拆票、无例外。
- 状态：accepted

## D-097 真 provider 的失败分类指向 spec-execution §4.5 的派生状态
- 日期：2026-12-13
- 域：E 执行层
- 决策：直调模型失败统一抛 `ProviderError`，`kind` 封闭为 `retryable` / `fatal` / `timeout` / `contract`；分类与派生状态沿用 `spec-execution.md` §4.5——超时 / 退出码非 0 与契约校验失败派生 `FAILED`，重试耗尽派生 `NEEDS_HUMAN`；超时与重试只由父进程执行（D-009），SDK 内建重试（`max_retries`）必须关闭。
- 背景：#13 落地 `DirectModelExecutor` 时，SDK 默认 `max_retries=2` 会让实际请求数超过 `max_attempts`，且畸形 2xx 的 `JSONDecodeError` / 缺 `content` 的 `TypeError` 会绕过失败分类；若不把分类指向既有派生状态表，编排器无法把 provider 失败映射为票状态。
- 放弃方案：① 让 SDK 自行重试并直接抛原始异常——请求数与 `attempts` 不可判定，违反 D-009；② 另立一套 provider 状态词表——与 spec-execution §4.5 的派生状态重复且会漂移。
- 影响：#13 的 `ProviderError` / `ProviderError.kind`（G-79 / G-80）；后续直调模型执行器与编排器判定统一读 §4.5，不新增状态名。
- 状态：accepted

## D-098 verify 脚本的写作方与变异验证
- 日期：2026-12-13
- 域：G 工程基建
- 决策：`tools/verify/ticket_*.py` 必须由「不实现该票的一方」写，实现 agent 只许读、不许写。建票时若脚本只能是占位（`assert False`），该票在建票阶段就标 `verify: placeholder`，并在实现前由人或另一 agent 补成真实断言。任何被补写过的 verify 脚本，必须记录一次变异验证：临时把被验收的实现改坏，脚本必须打红；改回后再跑一次必须绿。两次输出都进 `DEVLOG.md`。
- 背景：#11b 的 `tools/verify/ticket_11b.py` 在 main 上是 `assert False` 占位，实现 agent 为满足 acceptance 5（未实现时 `AssertionError`、实现后退出 0）自行补写了脚本与断言；实现方自写验收脚本会让「通过」失去独立性。事后补做的变异验证（`orchestrator.py:511` 由 `_missing_worktree_gate` 临时改为 `return probe` 时 verify 红，恢复后绿）通过，故 #11b 判 DONE，但按本决策记流程违规一次。
- 编号说明：本次指令原称 D-097，但该号已由 #13 的真 provider 决策占用（见上方 D-097），为避免重复编号，本决策落为 D-098。
- 放弃方案：① 允许实现方自写 verify——验收与实现同源，无法独立证明行为；② 只靠人工审查——审查无法穷举「脚本是否被写成恰好通过」，变异验证是可复现的最低证据。
- 影响：CLAUDE.md 铁律 #11 追加补充；BACKLOG 工单增加 `verify_placeholder_fixed` 字段供审计；`PROGRESS.md` / `DEVLOG.md` 记录流程违规与变异验证的两次原文输出。
- 状态：accepted

## D-099 真 provider 的显式开关 `SE_PROVIDER`
- 日期：2026-12-13
- 域：E 执行层 / G 工程基建
- 决策：`se.run` 只有在环境变量 `SE_PROVIDER` 为 `1` / `true` / `yes` / `on` 时才把 `direct_executor` 换成 `DirectModelExecutor`；否则保持 `PlanningExecutor`。开关打开后，base_url 与 API key 由 Anthropic SDK 从 `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY` 读取。
- 背景：#15 首次实现把 `provider_requests=1` 误当成 `se.run` 的证据，实际 `se.run` 仍用 `PlanningExecutor`，手动 run 假 provider 0 请求。重做时若仅以 `ANTHROPIC_BASE_URL` 是否存在判断，宿主环境（Claude Code）自带的 `ANTHROPIC_BASE_URL` 会让全部测试误走 provider（实测 9 个测试失败）。
- 放弃方案：① 仅凭 `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY` 判断——宿主环境不可控，测试与 walkthrough 会被污染；② 把 `PlanningExecutor` 永久替换成 `DirectModelExecutor`——离线测试和 walking skeleton 需要确定性、无网络的规划器。
- 影响：`src/se/__init__.py` 的 `_direct_executor`；`tests/unit/test_se_run_wiring.py` 覆盖两条路径；`tools/verify/ticket_15.py` 经 `se.run` 子进程断言 `provider_requests >= 1`；`se.toml` 与 `docs/spec-infra.md` §1.5 记录用法；`REOPENED` 状态用于此类假 DONE。
- 状态：accepted

## D-100 provider 可切换，协议适配层独立，不改编排器
- 日期：2026-12-14
- 域：E 执行层 / G 工程基建
- 决策：模型 provider 由配置 `model.provider`（`anthropic` | `openai`）或环境变量 `SE_MODEL_PROVIDER` 选择；两套适配器（`DirectModelExecutor` / `OpenAICompatibleExecutor`）实现同一签名与同一失败分类，由 `se.run` 的 `_direct_executor` 装配，编排器与 `DirectModelExecutor` 都不感知 provider 差异。`SE_PROVIDER` 仍是总开关（D-099）。
- 背景：15d 要求接入 OpenAI 兼容协议（DeepSeek 等），但不得改 `orchestrator.py`，也不得改变 `DirectModelExecutor` 行为；把协议差异关在 runtime 适配层内，是唯一不碰编排器的切法。
- 放弃方案：① 在 `DirectModelExecutor` 内部按 provider 分支——会改既有行为，两套协议耦合；② 在编排器里判断 provider——违反「编排器 provider 无关」；③ 只读环境变量、不加配置键——acceptance 明确列出 `model.provider` / `model.base_url` / `model.name` / `model.api_key_env`。
- 影响：`src/se/runtime/_internal/openai_model.py`（新）、`src/se/runtime/__init__.py`、`src/se/config/__init__.py`、`src/se/__init__.py`、`pyproject.toml` / `uv.lock`；verify `tools/verify/ticket_15d.py`；测试 `tests/unit/test_openai_model.py`。
- 状态：accepted

## D-101 规划票的 prompt 契约放在 `runtime/_internal/planning_prompts.py`
- 日期：2026-12-14
- 域：E 执行层 / C 文档契约
- 决策：七张规划票（P-DISCUSSION … P-TASK）的 system prompt、user prompt 与统一输出 schema 集中在 `src/se/runtime/_internal/planning_prompts.py`，由 `runtime` 包根导出 `planning_request` / `PLANNING_OUTPUT_SCHEMA`，编排器在派发规划票时把三者挂到票上；不放在 `roles/`。
- 理由：规划票是**阶段**，不是角色。`roles/<role>/` 描述的是角色能力与输入切片，而规划票在角色目录被使用之前就由编排器按固定图派发；把它们塞进 `roles/` 会让「阶段」和「角色」两个概念混在一起，也会让 planner/pm/architect/tester 的 prompt 依赖一个并未参与该阶段的角色装配流程。
- 放弃方案：① 放在 `roles/`——概念错位，且需要为「编排器自产」的 discussion 伪造角色；② 放在 `orchestrator/_internal/`——prompt 是模型协议适配的一部分，和 provider adapter 同域更内聚；③ 让 provider 在 `run()` 里自行拼 prompt——编排器才是输入装配者（G-46 / D-036），provider 只发请求。
- 影响：`src/se/runtime/_internal/planning_prompts.py`（新）、`src/se/runtime/__init__.py`、`src/se/orchestrator/_internal/orchestrator.py`（挂载 + `_write_payload` 认 `{artifact, content}` + 回填 `created_at`）、`tools/fake_provider.py`（返回新形状）；测试 `tests/unit/test_planning_prompts.py`。
- 状态：accepted

## D-102 文件数限制只计 `src/` 下的代码文件
- 日期：2026-12-14
- 域：G 工程基建
- 决策：D-096 的「单票 ≤5 个文件」只统计 `src/` 下的 `.py` 文件；`roles/`、`skills/`、`schemas/`、`tests/fixtures/` 下的数据文件不计入。行数上限仍按 D-089 / D-096 只计 `src/` 生产代码。
- 理由：这些是配置与数据，不参与代码回滚；把它们计入会让「建七个角色目录」这种单一因果单元被迫拆成七张票，与 D-094 的切分依据（可独立验收、独立回滚）冲突。
- 编号说明：本次指令原称 D-101，但该编号已由同日 15e 的「规划票 prompt 契约」决策占用（见上方 D-101）；按 D-098 的既有先例（指令编号被占用时改号并留说明），本决策落为 D-102。
- 影响：CLAUDE.md 铁律 #2 追加补充（D-102）；`roles/`、`skills/`、`schemas/`、`tests/fixtures/` 的数据文件不占单票文件数配额。
- 状态：accepted

## D-103 规划 prompt 迁入 `roles/*/prompt.md`，取代 D-101 的位置约束
- 日期：2026-12-14
- 域：E 执行层 / G 工程基建
- 决策：#23 把七张规划票的 system prompt 逐字迁到 `roles/<role>/prompt.md`，由 `se.roles.load_roles()` 统一加载；`runtime/_internal/planning_prompts.py` 只保留 user prompt 拼装、统一输出 schema 与按票提取 system prompt。D-101 关于「规划 prompt 不放在 roles/」的位置结论由本条取代；D-101 的其余部分（统一 `{artifact, content}` 输出契约、由 runtime 包根导出 `planning_request`）继续有效。
- 理由：D-041 已把 `prompt.md` 定为角色目录的一部分，而 #23 的 acceptance (e) 要求模型收到的 system prompt 逐字不变。保留两份文本会形成双真源；迁入角色文件后只有一份数据源，`ticket_23.py` 用迁移前的规范化 sha256 冻结逐字一致性。
- 放弃方案：① 继续留在 `planning_prompts.py`、再在 `roles/` 复制一份——双真源，改一处漏一处；② 为规划阶段伪造角色目录——违背 D-041 的七角色固定集；discussion 的 prompt 由 `pm/prompt.md` 承载。
- 影响：`roles/*/prompt.md`（七份）、`src/se/roles/`（新包）、`src/se/runtime/_internal/planning_prompts.py`（改为提取）、`pyproject.toml` / `uv.lock`（PyYAML）；verify `tools/verify/ticket_23.py`。
- 状态：accepted
- supersedes: D-101（仅「prompt 不放 roles/」的位置约束）

## D-104 验 harness 参数一律用假 claude，真跑只用于最终验收
- 日期：2026-12-14
- 域：G 工程基建 / E 执行层
- 决策：所有 harness 参数（argv、env、权限模式、模型名）的验收一律使用脚本化假 claude；真实 provider + 真实 claude 的运行只用于最终端到端验收，不作为参数调试手段。
- 理由：2026-12-14 三个真 run 白烧 11.07 USD，且失败原因都是可在本地零成本复现的 argv/env 缺陷（空 worktree、无权限模式、`model.cli` 未接线、宿主 `ANTHROPIC_DEFAULT_*_MODEL` 污染）。假 claude 能记录 argv 与 env，回归成本为零。
- 影响：新增 #25/#26/#27 三张票与 `tools/verify/ticket_25.py` / `ticket_26.py` / `ticket_27.py`；后续 harness 参数票的 verify 默认按本条执行。
- 状态：accepted

## D-105 多智能体评价 v1 契约、规格先行与第 8 个角色 `evaluator`
- 日期：2026-12-19
- 域：E 执行层 / C 文档契约 / D 编排器 / F 可观测与 UI（阶段 3.2 #42）
- 决策：按 `docs/spec-evaluation.md`（**规格先行 / specification first**，实现与 verify 的唯一权威）落地 proposal → requirement 评价门 v1。新增**第 8 个角色 `evaluator`**（8 个固定角色之一），三席固定为 `requirement`（需求与范围）、`feasibility`（技术可行性与风险）、`delivery`（交付与验证），三席共用同一个 `evaluator` 角色模板下的三套独立视角提示词；新增 `goal` / `evaluation_review` 输出类型。v1 只评价 proposal → requirement 这一道门，默认 `max_revisions = 2`，离线验证，不改 UI（阶段 4 才接页面），禁止为旧格式保留绕过真实评价链的兼容分支。
- 背景：阶段 3.2 需要独立的多智能体评价门，防止单一“建设方案”未经独立审查直接进入需求规格；规格先行可把 E01–E20、11 个记录模型、目录/哈希/不可变、规则与报告模板一次性锁定，避免实现各方自行发明协议。
- 放弃方案：① 拆成三个评审角色——三席只是同一评审角色的不同视角，拆角色会复制模板并让角色集失控；② 复用编码 `reviewer`——其职责面向 diff/测试/合并门，会混入编码审查语义；③ 先写实现再补规格——目录、字段与状态机将无法统一，verify 也会失去独立契约依据。
- 影响：`docs/spec-evaluation.md`（新）、`spec-execution.md`（7→8 角色、goal/evaluation_review 输出）、`roles/evaluator/*`、`roles/pm/*`、`src/se/roles/_internal/loader.py`、`docs/DECISIONS.md` / `glossary.md`（G-83 ~ G-98）；原七个角色行为不变；D-023 的七角色结论仅保留历史，角色集部分由本条取代。
- 状态：accepted
- supersedes: D-023（角色集部分）

## D-106 评价记录存储布局与不可变语义
- 日期：2026-12-19
- 域：C 文档契约 / B 运行时 / G 工程基建（阶段 3.2 #42）
- 决策：在 `runs/<run-id>/` 下新增运行级合法目录 `targets/`（`goal.json` + 不可变方案快照 `proposal-0001-rN.md`）、`evaluations/<eval-id>/`（`plan.json`、`request.json`、`input-snapshot.json`、`reviews/<seat>.json`、`decision.json`、`evaluation.md`、`revision-request.json`、`author-response.json`、`human-decisions/hd-NNNN.json|md`）、`acceptances/`（`acceptance-NNNN.json`）。`artifacts/proposal.md` 只保留为当前可读副本，不得作为评价的唯一/冻结输入。所有冻结与正式记录使用 SHA-256 内容哈希与规范 JSON 哈希（`sha256:<64hex>`），以 temp + fsync + replace 原子写且写入后不可覆盖；同内容幂等、不同内容拒绝。`manifest.json` 冻结评价元信息（`cycle_id` / `policy_version` / `template_version` / `checklist_version` / `max_revisions`），`sealed_at` 最后写入；`se gc` 只删除已 sealed 整 run（含新目录），不按文件裁剪；UI 后续读取白名单加入三个目录。
- 背景：机器决定不能藏在 Markdown 或调用日志里；多轮评价必须区分方案版本、目标版本与规则版本，并保证历史不可被新修订覆盖；旧 `artifacts/` 布局会被覆盖，不能承担冻结真源。
- 放弃方案：① 把评价记录放进 `artifacts/`——会破坏现有九类平铺白名单且被文档三态覆盖语义混淆；② 只保存最新方案与最新决定——无法追溯旧轮次与人工豁免历史；③ 用递增文件覆盖写入——违反“旧版本不可变”，崩溃或重跑可能拼错版本。
- 影响：`docs/spec-doc-contracts.md`（目录/白名单/schema 引用/不可变/哈希/原子写/封存/清理/UI 读取）、`spec-runtime.md`、`spec-infra.md`、`spec-ui.md`；`src/se/evaluation` 冻结存储与 `resolve_accepted_proposal`；manifest / seal / gc。
- 状态：accepted

## D-107 确定性评价规则门、返工预算与接受记录门控
- 日期：2026-12-19
- 域：D 编排器 / E 执行层（阶段 3.2 #42）
- 决策：评价结论由纯代码确定性规则引擎 `decide_round` 计算（不调用模型）：完整性校验失败返回 `execution_status = incomplete`（不产生决定）；否则按 `R2`（`owner_decision` → `needs_human` / `HUMAN_OWNER_DECISION`）→ `R3`（作者异议且原评审未解决 → `HUMAN_DISPUTE_UNRESOLVED`）→ `R4`（无未解决阻断 → `pass` / `PASS_NO_OPEN_BLOCKING`）→ `R5`（返工无进展 → `HUMAN_NO_PROGRESS`）→ `R6`（预算耗尽 → `HUMAN_REVISION_BUDGET_EXHAUSTED`）→ `R7`（`revise` / `REVISE_BLOCKING_FINDINGS`）判断。默认 `max_revisions = 2`（初始评价 + 最多两轮修改 = 最多三次评价），配置节 `[evaluation]` 提供 `max_revisions` 与 `checklist_version`。技术失败/重试使用现有 attempt 预算，**不消耗业务修改预算**；方案修订产出新快照与新轮次。`P-EVALUATION` 是原子子流程，三席三次独立调用、同轮彼此不可见；返工由 `RevisionRequest` + `AuthorResponse` + 原席位复核推进。**只有有效 `AcceptanceRecord` 才解锁 `P-REQUIREMENT`**，requirement 输入必须携带被接受的 proposal 版本与 `AcceptanceRecord`；无效/过期哈希的接受记录永不解锁。
- 背景：多智能体评审容易退化为投票或模型主席拍板；需要可复现、可单测的状态规则，并把技术失败与业务返工分开计数；下游必须确认消费的是哪份被接受方案。
- 放弃方案：① 多数票或加权评分——一票有依据的阻断即可被两票“通过”抵消，且无法解释；② 技术重试计入修改预算——网络/格式问题会误耗作者修改机会；③ 只要 proposal 文件存在就启动需求——旧版本或未评审方案可能被偷偷消费。
- 影响：`decide_round` / `build_revision_request` / `validate_review_against_request`；`RevisionRequest`、`AuthorResponse`、`Decision`、`AcceptanceRecord` 模型；`EvaluationRunner`；`P-EVALUATION` 与 `P-REQUIREMENT` 门控；E01–E18、E20 规则验收。
- 状态：accepted

## D-108 评价报告模板 `se.evaluation.report.v1`
- 日期：2026-12-19
- 域：F 可观测与 UI / C 文档契约（阶段 3.2 #42）
- 决策：每轮正式评价生成 `evaluations/<eval-id>/evaluation.md`，固定使用模板 `se.evaluation.report.v1`：固定 YAML 头三字段（`report_type: evaluation`、`report_version: se.evaluation.report.v1`、`evaluation_id`）、固定一级标题 `# 多智能体评价报告` 与八个固定二级章节（`1. 本轮评价是什么`、`2. 自动结论与下一步`、`3. 需要处理的问题`、`4. 待人工决定`、`5. 各评审席位的意见`、`6. 与上一轮相比`、`7. 决定依据与待补事项`、`8. 去哪里核对原件`）。固定字段、表格列、排序与用词；“无。”表示确实没有，“不适用”表示本轮不涉及，空节保留标题；不得自行增加章节/标题/小节。模板由普通程序 `render_evaluation_report` 从同轮结构化记录生成，不增加模型总结；同输入逐字节确定；模板版本随运行冻结。生成所需字段缺失、版本/哈希不符或模板版本不一致时必须 `raise EvaluationReportError`，不得补占位文字放行（E19 / E20）。人工决定另生成 `hd-NNNN.md`（固定标题与五节）。
- 背景：机器记录需要一份可直接阅读、归档和展示的稳定报告；若由模型自由排版，标题/顺序/空值会漂移，页面、下游与报告结论对不上。
- 放弃方案：① 让模型额外写总结报告——多一轮不确定输出，且可能改写结构化结论；② 只存 JSON 不生成可读报告——人需要打开即读，阶段 4 页面也需要稳定展示源；③ 允许缺字段时写“无。”——会把生成错误伪装成“没有问题”。
- 影响：`render_evaluation_report`、`EvaluationReportError`；`evaluation.md` / `hd-NNNN.md` 生成与测试（E19 / E20）；`spec-ui.md` 报告展示数据要求。
- 状态：accepted

## D-109 `P-GOAL` / `P-EVALUATION` 编排集成与 `evaluation-decision` 控制命令
- 日期：2026-12-19
- 域：D 编排器 / B 运行时 / F 可观测与 UI（阶段 3.2 #42）
- 决策：规划任务扩为 9 项，主链 `P-DISCUSSION → P-GOAL → P-PROPOSAL → P-EVALUATION → P-REQUIREMENT → P-SPEC → {P-DESIGN, P-TEST} → P-TASK`；`P-GOAL` 由 `pm`（direct）输出结构化 `goal.json`（含 `DC-01`/`CON-01` 锚点），`P-PROPOSAL` 以下游输入携带目标快照。节点类型封闭词表新增 `evaluation`；新增剧本 `doc-goal.v1` 与 `evaluation.v1`；`P-EVALUATION` 内部为原子子流程，外层图保持 DAG。`state.json` 顶层新增 `evaluation` 对象（`cycle_id`、`status`、`current_round`、`current_evaluation_id`、`current_proposal_revision_id`、`current_proposal_hash`、`revisions_used`、`max_revisions`、`last_decision_id`、`current_acceptance_id`、`waiting_human`、`human_decision_ids`、`budget_adjustments`）；评价任务新增尝试结果 `NEEDS_HUMAN`（八值→九值）与 `evaluation_*` / `goal_snapshot_frozen` 事件。扩展 `control/` 文件通道新增独立命令类型 `evaluation-decision`（字段 `evaluation_id`、`decision` ∈ {`accept`,`request_revision`,`terminate`,`retry_evaluation`}、`reason`、`required_changes`），复用 `control/done/`、`control/rejected/`、`<uuid>.reason.json` 与幂等规则；拒绝码包括 `EVALUATION_NOT_FOUND`、`EVALUATION_NOT_WAITING_HUMAN`、`EVALUATION_NOT_EXECUTION_FAILED`、`EVALUATION_INCOMPLETE`、`REQUEST_CHANGES_REQUIRED`、`ACCEPT_CONDITIONS_REQUIRED`、`TASK_RUNNING`、`INVALID_COMMAND`；与 `pause` / `resume` / `adjudicate` 及“两个 `NEEDS_HUMAN` → `paused`”兼容，不改旧命令语义。阶段 4 才接页面表单（v1 不改 UI）。
- 背景：评价门必须接入真实规划主链与状态/事件/封存体系，人的四类决定需要可审计的文件命令入口；复用 `adjudicate` 枚举会混淆编码裁决与业务评价决策。
- 放弃方案：① 在图上画回边循环——破坏 DAG 冻结与调度；② 用 `adjudicate` 复用 `accept/reject/retry`——语义与对象不同，无法表达 `request_revision` 追加预算或 `retry_evaluation` 区分技术失败；③ 只做 runner 不接编排器/状态/事件——无法经公开入口验证，也无法形成可封存运行记录。
- 影响：`spec-orchestrator.md`（9 任务、playbooks、`evaluation` 节点、P-EVALUATION、state.evaluation、事件、门控）、`spec-runtime.md`（目录、控制命令、8 角色）、`spec-ui.md`（读取白名单、事件表 20→28、命令表、拒绝码、展示数据要求）、`spec-infra.md`（目录树、`[evaluation]` 配置、角色数 8、`se.evaluation` 公开 API、gc）；`src/se/evaluation`、`roles/evaluator/*`、编排器与控制命令实现。
- 状态：accepted

## D-110 长方案作者修订分段输出与可恢复断点
- 日期：2026-12-21
- 域：E 评价 / D 编排器（票 #83）
- 决策：作者修订超过 `evaluation.author_revision_chunk_chars`（默认 8000 字符，正整数，可配置）时，不把整篇长方案压进一次模型输出；运行器把原方案按四个标记节切成有界片段，逐段请求该节正文并把已校验片段写入临时 `author-draft.json` 断点，恢复时跳过已完成段；全段齐全后单独请求 `author_response` 元数据，按原节序拼回全文，再按原快照哈希与 `AuthorResponse` 契约校验并冻结正式记录。短方案维持原单次输出；provider 的 `finish_reason=length` 仍经 #81 的保真链路进入失败票和下一次 attempt，不吞错、不削弱契约；临时断点在正式回应/快照确认后删除，不属于正式记录或历史 run 迁移。
- 背景：约 36.9 KB 的 `proposal-0001-r6.md` 作者修订一次性输出受输出预算/截断风险影响，旧 run 根因未证实；分段和字符预算提供可观测、可重试、可调小的稳健路径。
- 放弃方案：① 仅调大 `max_tokens`——成本高且仍可能超限；② 自动删节内容或改契约——会损坏方案；③ 把半成品当正式回应——破坏不可变门控。
- 影响：`config`、`contracts` 草稿校验、`evaluation` prompts/runner、`orchestrator` 作者票校验、`spec-evaluation` / `spec-doc-contracts` / `spec-infra` / `spec-ui` / `glossary` 与离线测试。
- 状态：accepted

## D-111 无边框窗口采用隐藏标题栏与原生窗口控制浮层，不启用 frame: false
- 日期：2026-12-24
- 域：F 桌面壳 / UI（票 #107a）
- 决策：桌面主窗口保留 `frame: true` 与既有隔离基线，以 `titleBarStyle: 'hidden'` 隐藏系统标题栏，并用 Electron 原生 `titleBarOverlay: { color: '#f3f1eb', symbolColor: '#1f1c16', height: 40 }` 在右上角绘制最小化 / 最大化 / 关闭控件；窗口行为由原生系统接管，渲染层不自绘按钮。渲染层把 `.se-shell__topbar`（高 `2.5rem` 与浮层 40px 对齐，声明 `-webkit-app-region: drag`）与 `.se-shell__brand` 声明为拖拽区；顶栏内 `button` / `a` / `input` / `.se-shell__toolbar-slot` 声明 `no-drag` 以保留点击；窄屏媒体查询不再覆盖顶栏最小高度。外观沿用中性、灰阶、收敛的配色（底色 `#f3f1eb`、图标色 `#1f1c16`）。
- 背景：#107 无边框窗口拆票 107a 要求隐藏系统标题栏、保留原生窗口控制并让顶栏可拖动；Chromium 中 `-webkit-app-region: drag` 会吞掉区域内的点击，需要显式切出 `no-drag` 区。
- 放弃方案：① `frame: false`——需在渲染层自绘窗口按钮并重实现最小化 / 最大化 / 关闭与拖拽行为，破坏既有 `frame: true` 隔离基线，且验收脚本明确禁止遗留 `frame: false`；② 保留默认系统标题栏——占用纵向空间，不满足 107a 的无边框目标；③ 渲染层自绘控制按钮——与原生浮层重复并增加窗口控制 IPC。
- 影响：`src/desktop/src/main/window-options.ts`、`src/desktop/tests/window-options.test.ts`、`src/ui/src/shell/shell.css`、`docs/glossary.md`（G-102 窗口控制浮层、G-103 拖拽区）。仅影响桌面主窗口标题栏外观与顶栏拖拽，不改 `webPreferences` 隔离基线。
- 状态：accepted

## D-112 主题枚举收敛为显式 light / dark，设置 schema v1 → v2
- 日期：2026-12-24
- 域：F 桌面壳 / UI（票 #108b，依赖 #108a）
- 决策：主题偏好只保留显式 `light` / `dark` 两个选项，`APP_THEMES = ['light', 'dark']`，默认值为 `light`；设置 `APP_SETTINGS_SCHEMA_VERSION = 2`。`parseAppSettings` 对 `schemaVersion === 1` 保留合法旧枚举 `system` / `light` / `dark`，其中旧 `system` 确定性地迁移为 `light`（不读取系统颜色偏好），旧显式 `light` / `dark` 原值保留，`uiScale` / `reduceMotion` 原样保留，结果统一输出 `schemaVersion: 2`。v2 是严格闭集：`theme: 'system'` 与其他非法值均报 theme 问题并拒绝，不静默改写；既有设置存储按损坏文件回退默认值、保留原文件并提示，且拒绝保存非法 v2 值。运行期主题模型只有显式偏好，`resolveTheme` 直接返回偏好，`applyTheme` 写入根属性及对应浅/深原生标题栏配色但不注册系统颜色偏好监听，也不读取 `matchMedia`；设置面板仅渲染“浅色 / 深色”两项并直接显示当前生效主题。`reduceMotion: 'system'` 及其独立监听不在本决策内，保持不变。证据：实现提交 `238c8f6`，`DEVLOG.md` #108b 与 `.se/ctx/108b/impl-final/`。
- 背景：跟随系统在设置里形成第三态，实际外观随运行环境变化，迁移、文档与视觉验收难以复现；把旧设置确定映射到 `light` 可保留用户可识别的显式两态，用户可一键切换到 `dark`，同时保持契约纯净、可测试、跨平台一致。
- 放弃方案：① 保留 `system` 隐藏第三态——继续引入运行期环境分支和不确定外观；② 迁移时读取当前系统颜色偏好——迁移结果依赖环境，破坏确定性；③ 对 v1 统一重置默认——丢失旧显式 `light` / `dark` 与缩放、动态偏好；④ 对 v2 的 `system` 宽容兼容——非法值会被静默覆盖，掩盖损坏配置。
- 影响：`src/shared/settings-contract.ts`、`src/ui/src/shared/ui/theme.ts`、`src/ui/src/modules/settings/AppearancePanel.tsx`、`settings.css`、`src/ui/src/shell/preferences.tsx`、预览入口与相关测试/冒烟脚本；原生标题栏双色继续经既有桥同步，108a 中性色值不变。
- 状态：accepted（已生效）

## D-113 调色板改为中性灰阶与石墨强调色
- 日期：2026-12-24
- 域：F UI / 桌面壳（票 #108a）
- 决策：视觉基座由暖纸底色与藏蓝强调收敛为中性灰阶加石墨强调色：浅色主画布 `#f5f5f7`、深色主画布 `#1c1c1e`，强调与焦点在浅色用 `#1d1d1f`、深色用 `#f5f5f7`，新增 `--se-color-canvas-raised`（浅 `#ffffff`、深 `#232325`）；`success` / `warning` / `danger` 保留色相语义但降低饱和度。既有 token 名、布局与组件结构不改，只替换颜色值与少量消费方硬编码为语义 token；原生窗口与标题栏配色同步为浅 `#f5f5f7` / 符号 `#1d1d1f`、深 `#1c1c1e` / 符号 `#f5f5f7`。证据：实现提交 `ed3e6e7`，`DEVLOG.md` #108a 与 `.se/ctx/108a/independent-restored-green-v2.log`（独立验收 70/70，另含变异红与逐字节还原绿记录）。
- 背景：旧藏蓝交互色和大面积暖底造成明显蓝偏与暖纸观感，不符合中性、低干扰的工作台方向；只收敛颜色 token 能在不重构组件的前提下统一浅/深两态，并让原生标题栏与页面一致。
- 放弃方案：① 只改亮色或仅替换单个强调色——侧栏活动区、焦点环、图表与原生标题栏仍出现旧蓝偏或暖色残留；② 重命名/重排 token 并重写组件——扩大回归面且越过单票边界；③ 保留高饱和语义色——在低色度中性底上形成新的视觉焦点。
- 影响：`src/ui/src/styles/tokens.css`、`src/ui/src/features/graph/GraphView.tsx`、`src/desktop/src/main/window-options.ts`、`src/shared/desktop-contract.ts` 及对应主题测试；不改桥协议与窗口选项结构。
- 状态：accepted（已生效）

## D-114 CLI 模型统一来自中心配置，Claude 显式映射并路由到子进程
- 日期：2026-12-24
- 域：G 配置 / B 执行器（票 T01）
- 决策：中心配置 `[model].name`（当前 `deepseek-chat`）是直调模型与 CLI 角色模型解析的同一权威来源；新增 `[harness.claude_models]` 显式映射 `"deepseek-chat" = "claude-haiku-5-5"`，目标 ID 经真实最小探活确认，不按名称猜测别名。`cli` 角色一律禁止声明 `model`（loader 抛 `ValueError`），`roles/coder/role.yaml` 与 `roles/fixer/role.yaml` 不再保存 `model.cli` 字面量；loader 通过 `se.config._resolve_cli_model(config, harness)` 解析。映射表缺失或完全为空且 `model.name` 已配置时同值回落 `[model].name`；非 `claude` harness 返回 `model.name`（Pi 等保留既有回退，不接入新 harness）；任意 harness 缺少 `model.name` 时 `_resolve_cli_model` 抛 `ValueError`。表非空时，强制解析路径（`_require_cli_model=True`）下 harness=`claude` 的 CLI 角色须以当前 `model.name` 精确命中，否则 `_resolve_cli_model` 抛 `ValueError`；显式非注册命令路径传 `_require_cli_model=False`，不消费 Claude 模型，解析 `ValueError` 时角色 `model` 回落为空字符串，不要求旧夹具提供 `model.name`/映射。`load_config` 校验映射整体类型、键/值非空字符串及模型标识合法性：整体非 mapping 由既有通用校验抛 `TypeError`，键/值非字符串或空白、非法模型标识抛 `ValueError`，但不要求表命中当前模型名。已注册 Claude 在创建 Orchestrator 或 `runs` 目录前以 `_require_cli_model=True` 完成角色校验，错误不落到派单；未支持 harness 仍由既有路径拒绝。`Orchestrator._roles()` 使用自身冻结的 `_config` 而非重读 cwd 的 `se.toml`，仅当执行器暴露非 `None` 的 `harness`（已注册 CLI）时设 `_require_cli_model=True`，显式非注册命令传 `False`，使派单与预检共用同一模型源并兼容旧夹具。直调与 OpenAI 适配器未改。`src/se/runtime/_internal/cli_agent.py` 的 `_SCRUBBED_ENV` 扩为六个路由变量：`ANTHROPIC_MODEL`、`ANTHROPIC_DEFAULT_HAIKU_MODEL`、`ANTHROPIC_DEFAULT_OPUS_MODEL`、`ANTHROPIC_DEFAULT_SONNET_MODEL`、`ANTHROPIC_SMALL_FAST_MODEL`、`CLAUDE_CODE_SUBAGENT_MODEL`；复制子进程环境时先清除宿主值，再仅对已注册 Claude 且有效模型非空写入有效模型（操作员 `harness_args` 的 `--model <id>` / `--model=<id>` 优先，已给 `--model` 时不再重复注入）。子进程不污染父 `os.environ`，保留 `ANTHROPIC_BASE_URL`、`ANTHROPIC_API_KEY`、`ANTHROPIC_AUTH_TOKEN` 等地址凭据，并保留 `.cmd`/`.exe` 定位与参数安全约束；显式非注册命令不获得模型参数或六项环境重写。证据：T01 实现方自测最终七门禁全绿（`483 passed, 2 deselected` 等）、真实探活 `PROBE_RESULT=SUCCESS`；`red.log` 的 `6 failed, 4 passed` 为实现方旧 10 用例测试集基线产物（非最终 11 用例基线、非独立验收或变异验证）。账实更正与独立验收：非实现方 `t01-independent-verifier` 对 HEAD `a9c9362` 判定 PASS/APPROVE、阻断项 0，独立定向 `112 passed`、独立七门禁全 exit 0（pytest `483 passed, 2 deselected`，先 UI build 后 pytest），独立基线用最终 11 用例得 `8 failed, 3 passed` exit 1 并已清理临时 worktree，独立操作员探针 `INDEPENDENT_OPERATOR_ENV_PROBE=PASS`；见 `DEVLOG.md` T01 段、`PROGRESS.md` T01 行与 `.se/ctx/chain-hardening/T01/independent-acceptance.json:6-10,145-147,300`、`independent-acceptance.md:20-39,58-61,90-95`、`independent-acceptance/raw/`；原实现方 `full-gates.json`、`full-gates-raw/`、`red.log`、`real-probe.log` 保留不改。
- 背景：coder 与 fixer 各自维护 `model.cli: deepseek-v4.1-flash`，与中心 `[model].name = "deepseek-chat"` 脱节，修改模型需多处同步且易漂移；Claude Code 的模型标识与直调接口不同，须由操作员显式给出可验证的映射；宿主环境中的 `ANTHROPIC_MODEL` 等变量可能覆盖命令行选择，因此路由必须同时清理并重写子进程环境；编排器角色加载若重读进程 cwd 而非本实例冻结配置，会使每次运行的预检与派单模型源不一致。
- 放弃方案：① 继续在 `role.yaml` 保存 `model.cli`——两角色字面量重复、换模型易遗漏，无法形成单一权威来源；② 按 `model.name` 拼接或猜测 `claude-*` 目标，或在映射表非空时静默回退同值——供应商模型标识不可由名称推导，错误会延迟到外部调用；③ 仅传 `--model` 而清理宿主路由环境变量——子进程可能被宿主 `ANTHROPIC_MODEL` 等覆盖，真实路由失去确定性；④ 操作员已给模型仍强行再注入 `--model`——产生重复参数与语义歧义，显式操作员选择应保留最高优先级。空表同值回落只为兼容未配置映射的既有路径，其供应商支持不在离线可判定范围。
- 影响：`se.toml`、`roles/coder/role.yaml`、`roles/fixer/role.yaml`、`src/se/config/__init__.py`、`src/se/orchestrator/_internal/orchestrator.py`、`src/se/roles/_internal/loader.py`、`src/se/runtime/_internal/cli_agent.py`、`src/se/__init__.py`、测试夹具及新增 `tests/unit/test_model_config_t01.py`；新增术语 G-104。`direct_model.py`、`openai_model.py` 与直调/OpenAI/显式非注册路径不变。T01 已完成实现方自测（11 个已跟踪适配文件 `+195/-39` 加已跟踪新增测试共 12 个非文档文件 `+521/-39`）及独立验收；新增测试 `tests/unit/test_model_config_t01.py`（326 行、11 个收集用例）已跟踪并包含在实现提交 `c862680`（不再表述为未跟踪）。非实现方 `t01-independent-verifier` 判定 PASS/APPROVE（阻断项 0）；主流程已本地合入 `feat/chain-hardening` @ `c06dc2d41f089046676228312eae300f886473cf`，未推送，工单 `DONE`。
- 状态：accepted（T01 DONE：独立验收 PASS/APPROVE，阻断项 0；已本地合入 `feat/chain-hardening` @ `c06dc2d41f089046676228312eae300f886473cf`，未推送；非阻断残余：真实支持仅一次探活、空表同值回落不保证可用、操作员 override 六项 env 由独立探针覆盖、模型标识可选后续白名单，详见 `DEVLOG.md` 独立验收段与 `independent-acceptance.json:301-350`）

## D-115 失败先分类，仅临时故障按预算退避；永久配置错误不耗尝试
- 日期：2026-12-24
- 域：B / D 执行器与编排器（票 T02）
- 决策：新增内部模块 `src/se/orchestrator/_internal/failure.py`，以退出码、合法完整结果、结构化 `error.kind/code` 和执行器/契约错误为主生成 `FailureDecision`；`failure_class` 封闭取 `normal`/`config`/`transient`/`contract`/`gate`/`merge_conflict`/`interrupted`，并保留稳定 `failure_code`、`retryable`、`consumes_attempt`。正常退出 0 且有完整结果时为 `normal`，stderr 诊断仅脱敏保留，不参与失败判定；未完成/非零或缺少合法结果时，仅明确结构化配置类别，或在没有结构化供应商类别且结果缺失/不可读时由失败信封诊断命中配置正则，才归 `config`，编排器记为 `needs_human:config`、触发 `config_error`、不追加尝试、不调度重试；退出码非零但完整信封不因 stderr 配置警告截停，结构化临时类别优先于 stderr 诊断。provider 的结构化 `retryable`/`timeout` 及临时网络/服务类别归 `transient` 并在 `attempt_limit` 内指数退避重试（即使 stderr 含配置警告也不覆盖结构化类别）；provider `contract`/`fatal`（以及未知 provider 类别）归 `contract` 的 `provider_*`，沿用既有编码任务预算重试至耗尽（不等待；`retry_delay_s=0.0`），耗尽后 `NEEDS_HUMAN`/`exhausted` 且不启动下游。这是全量回归确认的既有行为：`test_author_revision_segmented.py` 的分片/元数据修订与 `test_evaluation_error_reporting.py` 的 provider `contract`/`fatal` 场景要求任务级再次派发，保持旧错误类别且不弱化旧断言。`MERGE_CONFLICT` 与中断不重试；无效 payload、其余 `FAIL_CONTRACT`/`FAILED`、门失败、漂移等沿用原尝试预算语义，非 `transient` 类别不等待，不新增无记录重试。仅 `transient` 执行指数退避，`retry_delay(round_no, retry_backoff_s, retry_backoff_max_s)` 封顶并支持配置 `[run]` 初值/上限（默认 0.5/30 秒，非负有限且上限不小于初值，尝试上限沿用 `attempt_limit` 默认 3），`Orchestrator` 支持注入时钟与休眠；每次派单结果/尝试记录/事件保留分类、原因、尝试号、是否重试、下次时间与最终归因，日志与结构化错误中的凭据模式脱敏且诊断截断；`run_attempts` 对已记录配置错误不重复回调，并在任务已被判定为 `NEEDS_HUMAN` 时停止继续轮询。评审轮次以最后实际派发的 reviewer 的结构化结果为主：reviewer 超时/限流（不把其 stderr 警告作为任务配置信号）归 `transient` 并按实际退避，`NOT_CONFIRMED` 归 `gate/gate_failed`，普通 reviewer 失败沿用预算与零等待；外层真正决定是否重试后，同一组最终归因同步写入实现票、评审票、两者的 `ticket_finished` 与 `retry_scheduled`，不得提前写 `success`/`exhausted`。评审路径的明确配置错误同属永久人工停点：仅在 reviewer 结构化结果/诊断进入 `classify_dispatch` 的 `config` 类时，编排器保留实现票的真实完成态，将评审票与任务置 `NEEDS_HUMAN`，任务 `attempt` 保持派发前值且不追加尝试、不休眠，两票/两 `ticket_finished`/`state.last_failure` 与单次 `config_error` 使用同一组 `config/model_config` 字段和评审尝试号；持久化后以 `DispatchConfigError(recorded=True)` 走既有去重收口。评审执行器抛异常（非结构化 outcome）改归 `contract/executor_error`，不误走配置零尝试；非法 verdict、契约错误与异常写入持久化评审票 `error` 及事件前统一经 `failure.redact` 并截断至 600 字符，外层 `review_event` 再次脱敏，原始凭据不得进入任务状态、票或任何事件。脱敏覆盖普通 JSON/Python repr、反斜杠转义引号、嵌套对象/数组值、`\uXXXX` 键转义及 Authorization 认证方案/Cookie 头；非字符串 verdict（dict/list/null/数值/布尔等）只记录类型名 `non-string <type>`，不序列化原值，统一走 `contract/invalid_result` 的既有任务预算与零等待重试，不因不可哈希对象逃逸。未改 `direct_model.py`/`openai_model.py`（已读并复用其既有 `ProviderError.kind` 语义；适配器内部仍只重试 `retryable`）。新增术语 G-105 / G-106。
- 背景：旧 `run_attempts` 只按轮次上限决定是否重试，未区分明确模型配置错误与临时故障，导致 `unrecognized_model` 被当成可重试错误连续撞三次；同时只看 stderr 关键字会将带警告但退出 0 且产出合法结果的执行误判为失败。T02 需要可审计分类、有界且可证明的等待、配置错误零尝试消耗的人工停点，并保留旧 provider `contract`/`fatal`、payload、门禁等预算与回归行为。
- 放弃方案：① 仅 grep stderr — 会误杀合法输出，也不能区分部分成功；② 把所有 `FAIL_CONTRACT` 或 provider `fatal`/`contract` 立即判人工停 — 全量门禁 9 个既有 author revision/evaluation 错误报告用例失败，破坏已有多轮修订与错误类别契约；③ 将所有非 `config` 失败统一套用指数退避 — 会改变非 `transient` 失败的原派发时序，等待只用于有界临时故障；④ 固定三次或真实 sleep — 预算不可配置、单测变慢且无法证明有界；⑤ 新公共错误类/入口 — 复用 `DispatchConfigError` 与既有结果字段即可，避免扩展公共 API。
- 影响：`src/se/orchestrator/_internal/failure.py`（新增）、`outcome.py`、`attempts.py`、`orchestrator.py`、`src/se/config/__init__.py`；新增 `tests/unit/test_failure_policy.py` 及 `tests/unit/test_review_loop.py` 的事件字段回归；文档 glossary 与 DECISIONS。失败路径表、红绿日志、全量门禁与风险见 `.se/ctx/chain-hardening/T02/`；本记录仅表明实现方自测，独立验收前不得把工单标为 `DONE`。
- 状态：proposed（实现方自测；待独立验收）

## D-116 评审诊断按整头、键名规范化与全量转义脱敏，非法字符串 verdict 不回显
- 日期：2026-12-24
- 域：B / D 执行器与编排器（票 T02，第六、七轮整改）
- 决策：`src/se/orchestrator/_internal/failure.py` 的 `redact` 在 600 字符截断前先规范化重复 Unicode 转义与逐字符反斜杠转义链，再用 `_AUTH_HEADER_RE` 将完整 `Authorization` / `Proxy-Authorization` 头值替换为 `[REDACTED]`，覆盖 RFC2617 Digest 多参数及未登记认证 scheme；保留既有 Bearer、查询参数、`sk-`、Cookie 头与结构化键值扫描。键值扫描按大小写、camelCase 与分隔符切词，敏感片段覆盖 token/secret/password/credential/cookie/authorization/signature/passphrase/passcode/apiKey/privateKey/accessKey/authKey/sessionId，敏感词覆盖 key/keys/pwd/auth/authentication/bearer/session/session(s)/sid/jwt/dsn 及以 `key` 结尾的别名；因此 `aws_secret_access_key`、`secretKey`、`accessToken`、`x-api-key`、`clientSecret` 等均作为整体键匹配。扫描到非敏感键时保留原始前缀并继续向后搜索，只有命中敏感键才替换其有界值；嵌套对象/数组、JSON/Python repr、转义引号、Unicode 键及逐字符转义键均解析为完整值，普通文本与 Windows 路径不被逐字符转义链规则改写。第七轮扩展值边界：Python 三/单/双引号及 r/b/f 前缀字符串、圆括号容器按完整字面量脱敏；YAML 带引号键的裸标量续行、冒号后换行的缩进映射/序列/标量块、标签(!)、锚点(&)与别名(*)行按完整缩进块脱敏。`src/se/orchestrator/_internal/orchestrator.py:2252-2259` 对非法字符串 verdict 不再使用 `!r` 回显原内容，固定写入 `reviewer verdict invalid: string '[REDACTED]'`；非字符串分支仍只写类型名 `non-string <type>`，两者都走 `contract/invalid_result` 的既有有界预算、零等待与耗尽语义。边界：针对已知敏感头、键名、查询参数、凭据模式和受限结构化表示（JSON/Python repr 与常见 YAML 块/缩进/标签/锚点形态）的有界规则脱敏，不是任意秘密污点追踪；无敏感键名标签或不符合这些结构形态的无结构/编码文本仍可能保留在诊断中，但非法 verdict 本身不再回显原文。
- 背景：第五轮独立验收 R5-B1/R5-B2 证明旧正则的固定键名表漏掉 AWS/camelCase/未知 scheme，且 Digest 只替换首个 token；非法 verdict 经 `!r` 后对逐字符 `\uXXXX` 键产生 `\t\o\k\e\n` 形态，旧单层 Unicode 解码无法命中。评审路径的持久化 `error`、任务/票诊断与事件必须同源脱敏，不能因表示层绕过或选择性前缀丢失而泄漏或破坏诊断文本。
- 放弃方案：① 只继续往固定键名正则里补几个别名 — 无法覆盖未知认证 scheme、camelCase 与多层转义；② 一律清空所有 reviewer 诊断 — 丢失非敏感错误原因且破坏既有契约错误文本；③ 对所有文本逐字符删除反斜杠 — 会把 Windows 路径改坏；改为只对反斜杠分隔且键名归一后命中敏感词的赋值键做收敛，普通文本与 Windows 路径保持原样。④ 对非法字符串 verdict 继续 `!r` 后加脱敏 — 任何新编码仍可能绕过，改为封闭枚举外值固定占位、不回显原文。
- 影响：`src/se/orchestrator/_internal/failure.py`、`orchestrator.py`、`tests/unit/test_review_loop.py`；文档 `docs/DECISIONS.md`、`docs/glossary.md` G-105、`.se/ctx/chain-hardening/T02/taxonomy.md`、`PROGRESS.md`、`DEVLOG.md` 与 `summary.json`。不新增公共 API、依赖或术语；`src/` 改动仍限任务书允许的 5 个 `.py` 文件。
- 状态：proposed（实现方自测；待第七轮独立验收）

## D-117 心跳只作活动证据，执行期限与整树回收由执行器实际执行，恢复凭 PID 身份对账
- 日期：2026-12-24
- 域：B / D 执行器与编排器（票 T03 心跳与看门狗；分支 `feat/t03-heartbeat-watchdog`）
- 决策：配置 `Config.run` 新增 `heartbeat_interval_s=1.0`（须 `>0`）与 `stall_timeout_s=0.0`（有限非负，`0` 关闭；执行器仅在 `>0` 启用）。`CliAgentExecutor` 在自身轮询中读取 stdout/stderr 字节增长与任务树 CPU 增长，按间隔节流发出只含运行观测字段的载荷；编排器在启动确认后限流更新内存 `running` 记录，并以同目录临时文件 + fsync + rename 原子替换单票 `logs/<ticket>/heartbeat.json`，记录票/任务、PID/`pid_create_time`、阶段、观测/最近活动/期限、超时配置与进展证据，不携带环境变量或秘密，也不为每次心跳重写 `state.json` 或追加 `events.jsonl`。运行权威仍是 `state.json` 与合法结果、探针和评审：心跳存在或 `progress=true` 永不产生 PASS；心跳落盘或观察回调失败只计为非致命观测错误，不杀健康子进程，终态写盘由 `RunStore` 有界重试并在崩溃后由对账收敛。取消/控制轮询与自然退出竞争时先复查退出并给予 0.5 秒宽限，退出已有合法自然结果即保留；超时 kill 边界已返回 `returncode=0` 且带结构化结果的完成同样保留自然结果，仍须经契约校验与门禁。`CliAgentExecutor` 的实际轮询强制执行绝对 `timeout_s`；可选 `stall_timeout_s` 仅在连续窗口内 stdout/stderr 字节数与任务树 CPU 时间均无增长时到期，短暂 stdout 静默本身不判失败。执行或 stall 到期时回收经核实的任务进程树与 leader、有界排空后代，返回 `timed_out=true`、`timeout_kind=execution|stall` 与触发期限；编排器将票记为 `FAILED`/`FAIL_TIMEOUT`、清 `running` 与心跳并持久化超时字段，再复用 T02 `classify_dispatch` 得到 `transient/timeout` 后按尝试预算重试或最终人工归因，不新增失败分类。`run_once` 在派发前对持久化旧 `RUNNING` 做孤儿对账：以 `(pid, pid_create_time)` 核实身份，进程消失记 `process_missing`，身份不同记 `pid_reused`，旧记录无可用身份而进程仍活记 `unverified_legacy_pid`（已消失仍为 `process_missing`），这些不可核实/已复用情况绝不发信号；仅身份匹配且仍存活才回收已核实的任务树。对账将票置 `FAILED`、所属任务置 `NEEDS_HUMAN`，归为 `FAIL_INTERRUPTED`/`orphaned_running`，`retryable=false`、`consumes_attempt=false`，清 `running`、重算 `queue`、删除心跳，并写含逐票 `reports`/`reason` 的 `run_reconciled` 及必要的 `run_status_changed`；无旧 `RUNNING`/`running` 的再次进入不写事件或状态。旧 state 缺少身份字段仍可读，但不凭 PID 直杀。编排器以函数签名探测 `on_heartbeat` 支持，只向支持者传回调，旧直接/假执行器保持原 `on_start`/`on_poll` 路径且不伪造主机 PID。
- 背景：仅把 RUNNING 留在 `state.json` 无法区分慢模型健康工作、真实超期与编排器已死的孤儿；可观察心跳须有界且不放大状态写。原死亡/取消协议已有进程树身份、回收与 pause 竞态语义，T03 应复用轮询、Windows Job/POSIX 组及 T02 分类，同时让旧 state 与旧执行器可兼容并保持单写者权威。
- 放弃方案：① 凭持久化 PID 直接杀旧 RUNNING 或仅以心跳超时判死 — OS 会复用 PID，慢模型短暂无 stdout 也可能仍健康；改为 create_time 身份核实且只由实际执行/无进展期限触发回收。② 每次心跳重写 `state.json`/`events.jsonl` 或让进展产生 PASS — 放大写盘并把活动误当成功权威；改为单票原子证据且明确非权威。③ 另起独立 watchdog 进程、再造失败分类或强制所有执行器实现心跳 — 重复执行与写状态权、破坏旧适配器；改为现有轮询执行、T02 分类与签名兼容。④ 恢复时把旧 RUNNING 自动重试或照旧规格计一次尝试 — 会把无法核实的中断混入普通失败预算；本票固定 `FAIL_INTERRUPTED`/`orphaned_running`、不耗尝试且人工收口。
- 影响：生产改动限 `src/se/config/__init__.py`、`src/se/orchestrator/_internal/orchestrator.py`、`src/se/runtime/_internal/cli_agent.py` 三文件（+470/−30，恰 500 变更行）；新增 `tests/unit/test_heartbeat_watchdog.py`（510 行、10 条；含 `pause`/`kill_running:true` 与执行期限的明确时序竞争回归）。登记 G-107 ~ G-111；状态机、红绿与真实超时/恢复证据在 `.se/ctx/chain-hardening/T03/`。复用既有退出边界与 T02，不新增公共入口、依赖或独立失败类别。已知残留：身份核对与 suspend/kill 非原子的微小 PID-TOCTOU；崩溃后原 Windows Job 句柄不可取回、已脱离根树的后代无枚举保证；`RunStore` 为原子替换加写冲突重试，无 run 级互斥锁，假设同一 run 目录只有单写者串行进入。候选提交为本地 `ffe55ff8dafe02d8a41673039c534c82703fbd43`（未推送）；最终七门禁（ruff check、ruff format --check、mypy、UI build、全量 pytest、UI test、desktop test）七条均 `exit_code=0`、`timed_out=false`，全量 pytest 原始输出 `645 passed, 2 deselected in 462.34s (0:07:42)`（仓库默认配置的原始收集结果，未额外以 marker 排除，保留 2 deselected），UI test 44 files / 423 passed、desktop test 8 files / 45 passed。最终轮首跑因工作树中自建残缺 `.venv`（0 字节 `python.exe`）使 UI test 1/423、desktop test 1/45 失败，归档 `full-gates-attempt3-partial-venv.json` 及 raw；删除残缺目录并将 ignored worktree `.venv` junction 至根完整 `.venv` 后，仅以 `rerun_ui_desktop_gates.py` 在同一候选重跑两条成功，最终 JSON 保留原始 pytest 全绿记录，未改源码/配置/测试断言。最终 `residuals-final.log` 原始输出：`{"known_pids": [28008, 35356, 33448], "live_known": [], "live_markers": []}`。独立验收方 `t03-verifier` 于 2026-12-24 20:33–20:38 Asia/Shanghai 对同一候选 `ffe55ff` 判 `verdict:"approved"`、`blocking_findings:[]`，报告为 `.se/ctx/chain-hardening/T03/independent-acceptance.md`（103 行）及同名 `.json`；独立复跑新增测试 `10 passed in 7.09s`、7 个既有套件 `70 passed in 18.98s`、pause/timeout 竞争重复 5 轮均 `1 passed`、env 密钥探针 `secret_occurrences: 0` / `PROBE_EXIT=0`，ruff/format/mypy/UI build/UI 44 files 423 passed/desktop 8 files 45 passed 独立 exit 0。独立验收方未重跑 7 分多钟全量 pytest（`full_pytest_repeated_by_verifier=false`），审阅归档原始 `645 passed, 2 deselected in 462.34s (0:07:42)` 与 `full-gates.json` exit 0；此限制与残余风险均非阻断。文档状态落后等非阻断 hygiene 已由本轮四文档收口（提交与本地合入由实现方随后执行，历史证据与测试不改）。本记录状态 accepted（已采纳）：T03 DONE，独立验收 `approved`、阻断 0；本地合入 `feat/chain-hardening` 由实现方随后执行，未 push。
- 状态：accepted（T03 DONE：独立验收 `approved` `ffe55ff`，`blocking_findings=[]`；本地合入 `feat/chain-hardening` 由实现方随后执行；未 push）

## D-118 探针直接 argv 执行，启动前/业务非0/超时用结构化结果与退出码区分
- 日期：2026-12-24
- 域：G 探针 / T05
- 决策：`test.md` 的 `deploy_cmd` / `probe_cmd` 保持纯文本旧格式，不引入结构化命令字段、不改角色提示与 schema 契约；`split_command` 继续不作为 shell，Windows 按反斜杠引号规则还原 argv 并兼容既有空格路径、单引号路径、Unicode 与多行续行，POSIX 用 `shlex`。引号外出现 `|`、`&`、`;`、`<`、`>` 时在启动前显式拒绝（操作符在引号内属于普通参数，不拒绝）。`ProbeRunner.run` 保留 `-> int` 探针端口：`0` 通过，`124` 超时且到期仍回收整树，`125` 为未启动或启动前错误，其余自然非0原样返回。每次运行写 `logs/<ticket-id>/probe-result.json`（G-112），逐 `test_case`/`stage`/`field` 记录状态、运行器码、自然退出原始码、解析到的可执行文件、stdout/stderr 绝对路径与无参数的原因；日志头只标明可执行文件，不写参数，避免启动前诊断回显秘密。`deploy` 失败不执行 `probe`；子进程自然退出 `124` 的报告状态为 `nonzero` 而非 `timeout`。`ProbeRunner` 不重写编排器分类，非0一律保持未通过。
- 背景：真实审计发现 Windows `shlex(posix=False)` 会把内嵌转义双引号拆错；未转义的管道/重定向被当成普通参数，甚至 `python` 忽略额外参数后误报通过；现有缺失字段、缺文件、缺可执行文件都只返回裸 `1`，无法与业务断言非0和超时区分，也没有统一落盘诊断。T05 需如实执行并准确报告，不能掩盖上游脚本自身缺陷。
- 放弃方案：① 新增结构化 argv 字段并同步 schema/角色/生成链路——会扩散到契约升级，本票明确要求旧格式向后兼容；② 在 `ProbeRunner` 内调用 shell 或 `shell=True`——扩大注入面且违背原直接 argv 边界；③ 解析失败时猜测拆词或把启动错误映射为通过/普通 `1`——不可判定或丢失归因；④ 改编排器错误文案为多行诊断——会破坏 T04 已验收的 `probe exit N` 兼容与现有分离，诊断进入既有日志目录的结构化报告即可；⑤ 只把错误打到 stderr 临时缓冲——长超时失败或调用方只读返回码时定位不足，且需要可用文件路径。
- 影响：修改 `src/se/probe/_internal.py`、`src/se/probe/__init__.py`、`src/se/contracts/_internal/schema.py`；新增 `tests/unit/test_probe_reliability_t05.py`；登记 G-112。运行期无新依赖、无新公共类、无新命令格式。
- 状态：accepted（T05 DONE：实现提交 `ecec979`；独立验收 `t05-verifier` 对最终源码判 approved、15/15 PASS；本地合入 `feat/chain-hardening`，未 push）

## D-119 Changelog 按任务描述与显式变更类型展示，旧记录保守兼容
- 日期：2026-12-27
- 域：C 文档契约 / 运行记录
- 决策：`task.md` 可在行内元数据中声明可选 `change-type`（`feature` / `improvement` / `fix` / `removal`），其左侧标题就是面向用户的任务描述；编排器将非空标题与可选类型写入任务状态和 `changelog.ndjson`（字段名 `change_type`），缺失时不写字段。`CHANGELOG.md` 每条只展示一行 `- <任务标题>（<task_id> · <commit 前 8 位>）`，保留 Added / Changed / Fixed / Removed 四栏，空栏显示 `- （无）`；显式类型优先映射。标题优先取同条 `ndjson` 记录；旧记录没有 `title` 时，只读同一 run 已封存的 `task.md` 补齐匹配 `task_id` 的标题，仍缺失才降级为任务 ID 或首个变更路径。旧记录无显式类型时，`status=FIXED` 归 Fixed；否则含创建文件归 Added、非空且全为删除归 Removed，其余归 Changed。`changelog.ndjson` 仍是只由代码追加的机器真源，重渲染不改源行。
- 背景：旧 Markdown 仅逐文件列出路径与完整 hash，用户无法看出完成了什么功能，重试产生的修复尝试以及新增源码也容易被误读为“修复”。
- 放弃方案：① 根据 fixer 角色或重试次数推断 Fixed——重试只是执行路径，不代表用户可见缺陷；② 要求所有任务必须显式分类——会阻断旧任务文档与旧记录；③ 让模型手写发布说明——破坏确定性生成与只追加真源。
- 影响：`#273` 打通任务元数据、状态/图、changelog 源与契约校验；`#274` 调整 `ChangelogWriter` 展示与兼容测试，并仅对贝贝单词真实运行重新生成派生 Markdown。新增术语 G-113。
- 状态：accepted

## D-120 开发层 CI/CD 自动化默认关闭开关与 v1 兼容边界
- 日期：2026-12-15
- 域：G 工程基建（Issue #159 / 跨 D-079、D-082）
- 决策：引入开发层自动化总开关 `cd_automation_enabled`（G-114），默认值恒为 `false`。开关为 `false` 时，所有自动合并与自动发布工作流直接以 no-op 退出，不执行任何合并、标签或发布写动作，100% 保持 v1 门禁 CI（D-079）与人工 squash merge（D-082）流程不变，且不影响本地 `se run`、`tools/verify/` 与封存 run（D-086）。只有显式把总开关与目标阶段开关同时设为 `true` 时，才允许启用对应阶段能力。
- 背景：GitHub Issue #159 标有 `future` 与 `needs-adr` 标签，要求「可完全关闭自动化，保持 v1 手动合并与本地验证流程兼容」；当前 D-082 明确禁止 CI 自动 merge，必须在实现前确定开关语义与兼容边界。
- 放弃方案：① 默认开启、靠单个 PR 加跳过标签关闭——新分支或误操作漏标即会触发自动合入，破坏最小意外原则与 v1 基线；② 修改或禁用 `.github/workflows/ci.yml` 本身来开关自动化——会把基础门禁与自动合并绑死，关闭自动化时连只读门禁一起失效；③ 为兼容 v1 维护第二套独立分支流程——制造双份规则与回滚歧义。
- 影响：扩展 D-082（保留人工 squash merge 为默认路径，仅在总开关开启时开放受控自动合并；不改变运行层 D-020 `--no-ff` 语义）；`docs/ci-cd-auto-merge-design.md`；`docs/glossary.md`（G-114）；后续工作包见 D-126。
- 状态：accepted

## D-121 平台无关的 PR 准入策略（`merge_policy`）与多环境检查约束
- 日期：2026-12-15
- 域：G 工程基建（Issue #159）
- 决策：`merge_policy`（G-115）的规则判定逻辑以纯 Python 模块实现，输入输出为中立 JSON 契约，不绑定 GitHub Actions 表达式或单一 CI 平台；工作流 YAML 只负责采集 PR/检查元数据并调用判定器。允许合入必须同时满足：① PR 非草稿（`is_draft == false`）且无合并冲突、分支未过期；② 全部必需检查（包含 `python` 的 `ubuntu-latest` 与 `windows-latest` 双平台矩阵、`ui`、`e2e-fake-llm` 与 `tools/doc_check.py`）均关联最新 head SHA 且全部通过，任一红灯或缺失立即阻断；③ 至少 1 个有效批准审查、无未解决的 `CHANGES_REQUESTED`，若改动命中 CODEOWNERS 路径则必须获得对应所有者批准；④ 满足目标保护分支规则；⑤ 禁止使用 `--admin` 绕过门禁，禁止向保护分支执行 `--force` 强推。
- 背景：Issue #159 要求明确覆盖「草稿/可合并判定、必需检查、审查阈值、CODEOWNERS/保护分支、多运行环境与平台差异（暂不绑定单一平台）」与「禁止绕过门禁或强制推送」，且 D-079 强制要求 Windows 进程树/路径矩阵为必过门禁。
- 放弃方案：① 把判定条件写死在 GitHub Actions YAML `if:` 与 shell 脚本里——强绑定单一平台且无法被 `pytest` 与 `tools/verify/` 离线验证；② 仅以 Ubuntu 门禁结果放行——会漏过 Windows 独占的 job object 与路径边界回归（D-013、D-022）；③ 允许缺失检查或超时后宽容放行——违背「门禁红灯或不完整时拒绝合并」的硬线。
- 影响：未来在 `src/se/` 新增纯策略判定模块、离线契约单测与独立 `verify`；GitHub Actions 工作流作为薄适配器；工作包见 D-126。
- 状态：accepted

## D-122 CI 自动合并与持续交付分四阶段渐进实施
- 日期：2026-12-15
- 域：G 工程基建（Issue #159）
- 决策：Issue #159 的工程实现严格按四个递增阶段交付、逐阶段验收，禁止在首轮直接启用无人值守自动合并与自动发布：① Phase 0 补齐 v1 基线 CI（`.github/workflows/ci.yml` 对齐 `spec-infra.md` §4 与 `tools/doc_check.py`）；② Phase 1 仅上线 `read_only_gate_report`（G-116），只输出/幂等更新 PR 门禁汇总评论与阻塞原因，对仓库分支零写操作；③ Phase 2 上线 `controlled_auto_merge`（G-117），在总开关与阶段开关同为 `true` 且通过 `merge_policy`（G-115）时试运行受控自动合并；④ Phase 3 才开放 `release_pipeline`（G-118），发布任务必须经 GitHub 受保护 `release` Environment 的人工批准；批准后执行可无人值守，但不存在免人工审批的 tag 或开关通道。
- 背景：原设计时 `main` 在基线重构后尚未存在 `.github/workflows/ci.yml`，且 Issue #159 明确要求「按阶段拆分：先只读状态检查/PR 评论，再试运行受控合并，最后才开放自动发布」。集成时（2026-12-30）当前 `main` 已补入初版 `ci.yml`，因此 Phase 0 以该现状为起点补齐文档校验、门禁矩阵和供应链约束，不重复新建。
- 放弃方案：① 跳过 Phase 0/1 直接开放自动合并与发布——在基础门禁尚未稳定运行前授予写权限，一旦规则误判会直接污染 `main` 与发布产物；② 在一个巨型 PR 里同时交付全部阶段——违背 D-094（一因果单元一票）与 D-096/D-102（≤500 行 / ≤5 文件）铁律，且无法独立回滚。
- 影响：工作包 `ci-baseline-workflow`、`merge-policy-engine`、`pr-readonly-gate-report`、`controlled-auto-merge`、`release-pipeline-oidc`、`cd-security-audit-e2e`（见 D-126）；`docs/ci-cd-auto-merge-design.md`；每阶段对应独立配置开关与独立 `verify`。
- 状态：accepted

## D-123 受控自动合并策略、失败反馈与回滚路径
- 日期：2026-12-15
- 域：G 工程基建（Issue #159）
- 决策：开发层 `controlled_auto_merge`（G-117）固定采用 `squash` 合并策略（沿用 D-082 保持 `main` 线性可读，不改变运行层 D-020 的 `--no-ff`）。CI 永不自动解决合并冲突，也永不自动强推或覆盖 PR 分支。当出现①合并冲突、②必需检查失败或过期、③权限不足（`403` / CODEOWNERS 缺失 / 分支保护拒收）时，流水线必须立即终止合并、撤回自动合并标签或队列状态、在 PR 发表结构化失败分类与人工修复指引评论并写审计日志。若已合并提交导致 `main` CI 转红，流水线必须触发告警并创建（或预备）新的 `git revert` 回滚 PR，禁止 `git reset` 或强推改写 `main`。
- 背景：Issue #159 范围与验收标准要求覆盖「squash/merge 策略、冲突处理、失败回滚与告警」「冲突、失败检查、权限不足均有明确反馈和回滚路径」。
- 放弃方案：① 由 CI 自动合并 `main` 到 PR 分支或调用模型自动解冲突——在未经人审的情况下修改待合代码，破坏审查可信度；② `main` 转红后自动 `git push --force` 回退历史——违背保护分支与不可篡改审计基线；③ 失败后仅打印日志不留 PR 反馈——贡献者无法区分冲突、红灯或权限问题。
- 影响：工作包 `controlled-auto-merge`（受控合并执行器、失败反馈分类码与回滚 PR 路径）；`D-082`；`docs/ci-cd-auto-merge-design.md`。
- 状态：accepted

## D-124 持续交付版本、发布说明与本地运行层产物严格分层
- 日期：2026-12-15
- 域：G 工程基建 / C 文档契约（Issue #159）
- 决策：`release_pipeline`（G-118）只服务开发层制品（校验并推进 `pyproject.toml` 与 `src/ui/package.json` 同步的 SemVer 版本号、基于开发层已合入 PR 与 `DEVLOG.md` 生成发布说明和 GitHub Release），与运行层 `runs/<run-id>/artifacts/CHANGELOG.md`（G-63、D-068）严格隔离、不得混用。CI/CD 对本地工单流、verify 与封存 run 只执行只读核验（`tools/doc_check.py`、离线 `tools/verify/` 脚本、核对封存门 G-69 不可写），严禁修改、重签或删除已封存 `runs/<run-id>/`（D-015、D-086）；Phase 3 的发布触发可由 `workflow_dispatch` 或规范 tag 发起，但进入构建与发布前都必须经 GitHub 受保护 `release` Environment 的人工批准，审批通过后的同一任务可无人值守执行，不提供免审批通道。
- 背景：Issue #159 要求明确「版本号与 changelog 生成」「与本地工单流、verify、封存 run 的衔接；无人值守与人工审批开关」，而本仓库已严格拆分开发层（G-19）与运行层（G-20）。
- 放弃方案：① 复用 `se.changelog.ChangelogWriter` 生成开发层发布说明——该模块面向运行层 `changelog.ndjson`，会把被试项目记录混入编排器本身版本发布；② 在 CI 中读写或重新封存 `runs/` 目录或运行真实模型 `live` 测试——违反 D-078（CI 无模型密钥）与 D-086（封存 run 只读不可解封）。
- 影响：工作包 `release-pipeline-oidc`（开发层版本校验、发布 changelog 生成与审批门）；`src/se/changelog/` 保持运行层职责不变。
- 状态：accepted

## D-125 最小权限、OIDC 无静态凭据与供应链安全边界
- 日期：2026-12-15
- 域：G 工程基建（Issue #159）
- 决策：所有 CI/CD 工作流必须遵守最小权限与供应链可审计约束：① PR 门禁工作流仅声明 `permissions: contents: read`，严禁在 `pull_request_target` 中检出或执行不可信 Fork PR 代码；跨 Fork PR 的评论与自动合并触发必须拆分为只读 `pull_request`（产出摘要 artifact）与受限 `workflow_run`（仅读 artifact 与 PR 元数据，不执行 PR 代码）两段隔离；② 常规 PR CI 严禁配置长期静态 PAT 或发布 Token，并继续遵守 D-078（CI 不含 LLM API Key）；③ Phase 3 发布阶段采用 OIDC 短时联邦凭据（`id-token: write`），且仅在 GitHub 受保护 `release` Environment 的人工批准完成后签发，用于生成 SHA-256 校验清单与构建溯源证明（`oidc_provenance`，G-119）；④ 第三方 GitHub Action 固定到完整 commit SHA，依赖安装强制锁定（`uv sync --locked` / `npm ci`），权限与安全规则均有离线单测、审计记录格式与文档。
- 背景：Issue #159 明确要求「密钥管理（OIDC 等）、最小权限、供应链安全、依赖与产物签名」「密钥、权限与供应链安全有文档、测试和审计记录」。
- 放弃方案：① 使用 `pull_request_target` 在单 job 中检出 PR 代码并持写权限发评论或合并——存在经典跨 Fork 凭据窃取风险；② 在仓库 Secrets 存放长期静态 PAT 供日常 PR 流水线调用——静态密钥泄露影响面过大且违背最小权限原则；③ Action 仅引用可变 tag（如 `@v4`）——无法防止上游 tag 被劫持导致的供应链投毒。
- 影响：D-126 所列全部工作包的 workflow `permissions` 头、Action SHA 锁定与 `workflow_run` 隔离边界；`cd-security-audit-e2e` 安全审计验收。
- 状态：accepted

## D-126 Issue #159 后续实现拆分为 6 个独立工作包
- 日期：2026-12-15（2026-12-30 集成时解除编号冲突）
- 域：G 工程基建（Issue #159）
- 决策：Issue #159 的后续代码与工作流实现拆分为 6 个顺序可独立验收、独立回滚的工作包：`ci-baseline-workflow`（Phase 0）、`merge-policy-engine`（Phase 1 纯代码核心）、`pr-readonly-gate-report`（Phase 1 只读报告与 `workflow_run`）、`controlled-auto-merge`（Phase 2 受控自动合并与回滚）、`release-pipeline-oidc`（Phase 3 发布与 OIDC/审批门）、`cd-security-audit-e2e`（安全/开关关闭兼容性审计闭环）。每张工单严格遵守 D-094、D-096/D-102（≤5 个 `src/` `.py` 文件、≤500 净生产行）与 D-098（独立 `verify` 与变异验证）。原设计使用的编号 `#33`–`#38` 已被后续不相关的运行层工单占用；本决策仅保留工作包 slug、依赖和验收边界，实际立项时重新分配编号，不将工作包提前加入当前 `BACKLOG.json`，本设计也不修改 `src/` 或新增 `.github/workflows/` 实现。
- 背景：原设计时 `BACKLOG.json` 由本地自动构建流程消费至 `#32`，直接导入未审定的 `future` 需求会干扰活跃队列，且完整实现超出单票 500 行 / 5 文件上限。集成时仓库已完成多轮后续演进，`#33`–`#38` 已有其他实际语义，继续沿用会指向错误工单和验收脚本。
- 放弃方案：① 直接把 6 个工作包写入当前 `BACKLOG.json` 为待执行状态——未审定的 `future` 需求会污染本地默认任务队列；② 合为 1–2 张大工单——单张超 500 行、混杂多个因果单元，违反 D-094 与 D-096；③ 沿用已占用的 `#33`–`#38`——会与现有控制面/裁决/发布等工单混淆。
- 影响：`docs/ci-cd-auto-merge-design.md` 载明完整 6 个工作包的拆解规范；待立项时按依赖顺序分配新编号并各自独立验收。
- 状态：accepted

> **PR #178 集成（2026-12-30）**：以下 D-127～D-132 为原 #157 usage 提案在合入主线时的统一重编号（原 D-111～D-116；主线 D-111～D-126 各自有效，原提案号不再表示 usage）。术语同步 G-120～G-127（原 G-102～G-109）。`DEVLOG.md` / `PROGRESS.md` 历史 #157 行保留旧号作历史证据；当前规范、ADR、术语与交叉引用以新号为准。

## D-127 用量观测账本是旁路账本：usage.jsonl + usage.json，不进入判定真源
- 日期：2026-12-18
- 域：B 运行时骨架 / E 执行层 / F 可观测
- 决策：新增 `runs/<run-id>/usage.jsonl`（append-only，一条 `usage-record/1` / 每次执行，`seq` 单调）与 `usage.json`（`usage-summary/1` 聚合快照，随账本原子重写）。二者是**旁路账本**：不进 `state.json` 顶层键（main 现 13 键）、不新增 `events.jsonl` 事件（既有事件表 28 条不变）、不改 `manifest.json` 字段集、不参与 tickets / attempts / outcome / 门 / 审查 / 合并 / 封存判定。每次执行（`_dispatch` 各票型 + `_run_review`）完成后写一条；写入在对应 `_persist` 与 `manifest.sealed_at` 之前完成，封存后不再写。`[usage] enabled=false` 时不写、查询优雅降级。
- 背景：#157 验收「与事件日志和封存一致性：…不改变 ticket 判定真源」；F5 原为节点/票粒度事件（F-observability §4），tool/token 数据原先只从 harness 日志旁路看。
- 放弃方案：① 把 usage 塞进 `events.jsonl`（改既有事件表 + UI 契约 + 与 state.seq 对齐，并让旁观数据进入判定通道）；② 写进 `state.json.tasks[]`（破坏既有 state 顶层键与判定真源）；③ 继续只从 harness 日志旁路看（无版本化契约、不可查询、不可聚合）。
- 影响：`src/se/usage/_internal/ledger.py`（写入）、`orchestrator.py`（`_dispatch` / `_run_review` 接线）、`RunStore` 骨架不变（usage 文件首次执行时创建）；F-observability / spec-runtime §4.14 / spec-ui §2.1 §8 同步；`state.json` 13 键、events 28 条与既有测试不变。
- 与旧决策关系：**部分取代 D-072** 的「tool / token 级不进观测契约」表述（D-072 的只读静态服务 / 轮询 / 无推送 / 无回放仍有效）；观测仍不进 events（D-013 不改）。
- 状态：accepted

## D-128 用量来源自动识别与统一上报形状（`outcome["usage"]`），token 口径固定
- 日期：2026-12-18
- 域：E 执行层 / B 运行时骨架
- 决策：CLI 用量按 **stdout 内容/事件形状**自动识别，不依赖 harness 名或版本：claude `--output-format json`（整段 JSON 的 `usage`/`total_cost_usd`/`num_turns`）、pi `--mode json`（assistant `message_end` 的 `message.usage`、`tool_execution_start/end`）、DSH `--json`（`status` phase=`step_end` 的 `usage`、`tool_call`/`tool_result`）；direct 取 provider `response.usage`（Anthropic `input_tokens/output_tokens/cache_read_input_tokens/cache_creation_input_tokens`；OpenAI `prompt_tokens/completion_tokens/prompt_tokens_details.cached_tokens`，`input = prompt - cached`）。统一为 `outcome["usage"]` = `{reporter, harness, model, tokens{input,output,cache_read,cache_write,total}, cost{usd,source}, requests, tool_calls{total,errors,by_name}|null}`；**无报告不附键**，既有 outcome 键/退出码/超时/中断语义不变。token 口径：`input` 为非缓存输入、`total` 恒等于四桶之和；**不得重复计数**（pi 只读 assistant `message_end`，turn_end/agent_end 不叠加；DSH 只读 step_end，每请求一次）。
- 背景：#157 范围「数据来源：Claude、Pi、DSH、直调模型 provider、MCP 等执行器的标准上报或适配解析」；#153 的注册表尚在途（未合入 main），显式 argv 的假 harness 必须也能被识别。
- 放弃方案：① 按 harness 名分支（依赖注册表、显式 argv 无名字；版本差异易漂）；② 只支持 claude（验收要求覆盖 CLI 与 direct 两类；pi/DSH 是明确来源）；③ 从原始 harness 日志文本做正则/LLM 提取（不可靠、易把提示词/输出带进账本）。
- 影响：新 `src/se/runtime/_internal/usage.py`；`cli_agent.py`（outcome 附 `usage` + `harness` 只读属性）、`direct_model.py` / `openai_model.py`（捕获 response.usage，`requests`=实际尝试次数）；`tests/unit/test_usage_extraction.py`。
- 状态：accepted

## D-129 版本化指标契约 `usage-record/1` / `usage-summary/1`；成本只记报告值、聚合只计 reported
- 日期：2026-12-18
- 域：B 运行时骨架 / F 可观测
- 决策：`se.usage` 包根导出 `USAGE_RECORD_SCHEMA`、`USAGE_SUMMARY_SCHEMA`（JSON Schema，`$id` = `usage-record/1` / `usage-summary/1`）、`validate_usage_record`、`validate_usage_summary`、`summarize_usage(records, *, run_id, generated_at, retention_days=30)`、`load_usage`、`load_usage_summary`、`record_usage`、`summary_for_run`、`render_usage_summary`、`prune_usage`。记录字段/封闭枚举见 `docs/usage-observability.md` §2；`executor∈{cli,direct}`、`status∈{reported,unavailable}`、`reporter∈{claude,pi,dsh,anthropic,openai,none}`、`error_code` 封闭集（timeout/interrupted/exit_nonzero/executor_error/contract/provider_*）。**聚合只计 `status=="reported"`**；`cost.usd` 只取执行器/harness 报告值（不内置价目表、不估算）；`cost_complete` 仅在 records>0 且 unavailable==0 且 cost_known_records==reported 时为 true；`by_harness` 的 null→`none`、`by_model` 的 null→`unknown`；`retention={days, expires_at}`。G-71 的 `schemas/` 生成器尚未落地：本契约的 JSON Schema 作为 `se.usage` 包内常量单源，不在 `schemas/` 手写第二份。
- 背景：#157 验收「定义 JSON Schema 或指标契约，至少覆盖 CLI 与 direct 两类执行器」「成本与执行器报告一致」。
- 放弃方案：① 只写文档散文、无机器校验（契约会漂）；② 手写 `schemas/*.json` 双份（违反 G-71 单源，且生成器不存在）；③ 给 direct 内置价目估算成本（价格易变、无权威来源，且与“执行器报告一致”冲突）。
- 影响：`src/se/usage/__init__.py`、`_internal/contract.py`、`_internal/summary.py`、`_internal/ledger.py`、`_internal/query.py`；`tests/unit/test_usage_contract.py`、`test_usage_ledger.py`、`test_usage_cli.py`；docs `usage-observability.md` §2。
- 校验：`validate_usage_record` 在 JSON Schema 之上还校验可判定的跨字段不变量（`tokens.total` = 四桶和、`tool_calls.by_name` 之和 = `total`、`errors ≤ total`、拒绝 NaN/Inf）；`unavailable` 的残留字段与 `cost.source`/`usd` 一致性不拒（`record_usage` 归一化；聚合层只计 reported 的防御见 D-131）；`retention_days` 上限 36500；`model`/tool 名为字符级白名单（信任边界见 docs §7）。
- 状态：accepted

## D-130 脱敏（allow-list）与保留（retention_days + 只清理 usage 侧车的 prune）
- 日期：2026-12-18
- 域：B 运行时骨架 / G 工程基建
- 决策：账本记录从白名单字段逐个构造并经 `validate_usage_record`（`additionalProperties:false`）校验；**绝不写入** prompt/system、stdout/stderr、result、self_report、tool 参数/结果、环境变量、凭据；tool 名只接受 `[A-Za-z0-9_.:-]{1,64}`（非法→`other`），`by_name` 最多 32 桶（溢出并 `other`，总和=total）；`model` 白名单字元 ≤80 否则 null；身份字段截断 200；`harness` 白名单 ≤32。保留：`[usage] retention_days`（正整数，默认 30）→ `usage.json.retention={days, expires_at=最后 recorded_at+days}`；`se usage prune --runs-dir … [--days N] [--apply] [--json]` 默认 dry-run，`--apply` **只删已封存且过期 run 的 `usage.jsonl` 与 `usage.json`**（绝不动 state/events/artifacts/logs/manifest/graph/project；未封存/未过期跳过；幂等）；通用 run/artifact 保留、自动清理与成本预算归 #158。
- 背景：#157 验收「脱敏与保留策略有文档和自动化测试」。
- 放弃方案：① 黑名单删字段（漏一个就泄）；② 记账本时连 prompt/result 一起存以便离线复算（隐私/体积/密钥风险）；③ 在 `se gc`/编排器里顺手删 run 产物（越界到 #158、碰封存只读）。
- 影响：`ledger.py`（sanitize/allow-list）、`contract.py`（`sanitize_tool_calls`）、`retention.py`、`query.py`、`cli`（prune）；`tests/unit/test_usage_ledger.py`、`test_usage_cli.py`；docs §7。
- 例外与信任边界：① `se usage prune` 允许删除已封存 run 的 `usage.jsonl` / `usage.json` 两个侧车——这是 spec-infra 「不做按文件清理」的唯一例外（通用 run 产物仍只经 `se gc` 整 run 删除；#158 另议）；② `retention_days` 上限 36500；③ `model` / tool 名为字符级白名单（非内容语义脱敏），provider 自报标识符被信任，见 `docs/usage-observability.md` §7。
- 状态：accepted

## D-131 降级策略与开关：`[usage] enabled`、`unavailable` 记录、异常吞掉、只读回退
- 日期：2026-12-18
- 域：B 运行时骨架 / E 执行层
- 决策：`[usage] enabled`（bool，默认 true）、`retention_days`（int，默认 30）入配置（非法值启动即报错）。`enabled=false` → 不写 usage 文件，run 照常完成/封存，`show/export` 提示「无 usage 记录」且 exit 0。无 usage 报告 → 写 `status="unavailable"` 记录（reporter=none、tokens 0、cost null、requests/tool_calls null）并在 `summary.degraded` 列出；`error_code` 由 outcome/异常映射（timeout/interrupted/exit_nonzero/executor_error/contract/provider_*）。`_record_usage` 吞掉 `record_usage` 的任何异常（best-effort）；采集/账本失败**绝不**改变 ticket 状态、outcome、attempts、run 状态或封存。读侧：`load_usage` 跳过坏行；`load_usage_summary` 缺失/损坏→None；`summary_for_run` 在快照缺失/损坏/落后于账本时只读地从 `usage.jsonl` 重算。
- 背景：#157 验收「未启用或不支持上报的 harness 自动降级，不影响调度正确性」；#153 已确立「既有假 claude 不支持 `--version` → 不阻塞」的降级先例。
- 放弃方案：① 缺 usage 就失败/重试（把观测问题变成调度问题）；② 只支持新 harness、旧 harness 直接忽略（无法解释成本缺口，也没有 degraded 列表）；③ `enabled=false` 时也写空账本（用户明确关掉却仍有文件）。
- 影响：`config/__init__.py`（`_UsageConfig` + bool 校验）、`orchestrator.py`（`_record_usage` / `_usage_error_code`）、`usage/_internal/summary.py`（loaders）、`query.py`（`summary_for_run`）；`tests/unit/test_usage_ledger.py`、`tests/e2e/test_usage_ledger_e2e.py`；docs §8。
- 早退落账：`_dispatch` 的 one-shot `flush_usage` 在 `drift_check` 的 git 基础设施异常、pending reject 的 `_consume_control`（其内部 `_seal` 之前先 flush）、`_consume_control` 抛异常（re-raise 前 flush）、on_poll 触发 `_RunTerminated` 等执行后早退路径上也先写记录再抛；git / 控制基础设施异常不属于执行层错误 → `error_code=null`（被中断的 outcome 仍按 `interrupted` 映射）；未进入执行则无记录。`--json` 无 usage 时提示走 stderr、stdout 为空。
- 状态：accepted

## D-132 只读 UI 用量模块与 #158 边界：独立 run 模块、当前 run-data 端口、不改判定、不新增事件
- 日期：2026-12-18（2026-12-30 集成时同步最终 UI 接线，语义边界不变）
- 域：F 可观测 / G 工程基建
- 决策：新增独立 run 作用域模块 `src/ui/src/modules/usage/`（manifest `id=usage`、标题「用量与成本」、view `usage.cost`、`order=40`、`requires=["run:read"]`），注册到 `src/ui/src/modules/index.ts` 的 `workbenchRunModules`；`runModules` 保持 run-overview / evaluation / evidence 三模块契约，`workbenchModules` 保持 home / start / settings。当前 `RunWorkbench` / `AppShell` 懒加载 usage 模块，`src/ui/src/main.tsx` 只保持 main 壳入口，不再承载旧 `/data/usage.json` 单文件页路由。面板使用当前 `HttpRunDataPort` 只读 `GET /api/runs/<runId>/data/usage.json`，校验 `{ok:true,data}` 且 `data.kind=="file"` 后解析 `content` 中的 `usage-summary/1`；展示 tokens 五桶、成本（`usd=null` 显示「未上报」、`cost_complete=false` 显示「不完整」）、requests、tool_calls、duration_ms、records/reported/unavailable、degraded、retention 与 by_executor/by_ticket 简表。`usage.json` / `usage.jsonl` 同时加入 `src/ui/server/run-access.ts` 的 `DATA_FILES` 与 `src/ui/src/core/run/paths.ts` 的 `RUN_DATA_TOP_FILES`；旧 `/data/usage.json`、`/data/usage.jsonl` 继续作为页面服务只读兼容路由，既有穿越 / 点文件 / 未授权 / 封存门规则不变，缺失 404。面板缺文件显示「无 usage 记录」；读取/形状/渲染异常由 `src/ui/src/usage.js` 的形状守卫、装载状态与模块内 `UsageBoundary` 隔离并支持重试，不影响 run 状态。面板只读、不写 state、不参与调度或判定、不新增事件/时间线条目。与 #158 的边界不变：本票只提供 usage 侧车的过期清理与元数据，run/artifact 保留、自动清理、成本预算阈值与告警归 #158。
- 背景：#157 范围要求只读 UI 用量与成本面板；原 PR 实现于旧单文件 `main.tsx`，集成主线后 UI 已是模块化 run 工作台，故按最终接线更新落点，保留只读、旁路与降级的原始边界。
- 放弃方案：① 把 usage 塞进事件时间线（改既有事件表）；② 让 UI 自己聚合 `usage.jsonl`，或继续在 `main.tsx` 单文件页路由读取（前端重算 = 第二份聚合逻辑，与 G-122 单源冲突且不适用于当前工作台）；③ 本票同时做预算/清理（与 #158 冲突）；④ 删除旧 `/data/usage.*` 兼容读取（无必要地破坏旧客户端与外部导出）。
- 影响：`src/ui/src/modules/usage/`（manifest / UsageView / model / styles）、`src/ui/src/modules/index.ts`（workbenchRunModules）、`src/ui/src/core/run/paths.ts`、`src/ui/server/run-access.ts`、`src/ui/src/main.tsx`（保持壳入口）；`tests/e2e/ui/test_page_server.py`、`tests/e2e/test_usage_ui.py` 及 UI 模块测试；`spec-ui.md` §2.1/§8、`F-observability.md`、`usage-observability.md` §6、`spec-infra.md` UI 模块图同步。
- 状态：accepted

## 待定（按先决顺序排，前面的不定，后面的别碰）

| 编号 | 待定事项 | 域 | 阻塞谁 |
|---|---|---|---|
| ~~Q-01~~ | ~~v1 交付物与成功判据~~ → **D-001 / D-003 已定** | A | 全部 |
| ~~Q-02~~ | ~~v1 不做什么（Non-Goals）~~ → **D-004 已定** | A | C / D / F / G 的范围 |
| ~~Q-03~~ | ~~一票的执行载体~~ → **D-006 已定（独立子进程）** | B | D / E / G |
| ~~Q-04~~ | ~~状态真源~~ → **D-007 已定（JSON 文件）** | B | C / D / F |
| ~~Q-05~~ | ~~v1 是否分布式（GitHub）~~ → **D-004 已定（v1 单机，仅留替代端口）** | B | F / G |
| ~~Q-06~~ | ~~执行器选型~~ **→ 归入 B 域改名 B0；D-008 已定（按是否写文件切分）** | B（原 E） | Q-07 与全部票 |
| ~~Q-07~~ | ~~语言栈~~ → **D-022 已定（Python 后端 + TypeScript/React 前端）** | G | 全部票 |
| ~~Q-08~~ | ~~Twin Graph JSON schema~~ → **D-043 / D-044 / D-045 已定** | D | F、Controller |
| ~~Q-09~~ | ~~图与状态的冻结时机~~ → **D-043 已定（代码生成 + 两段式冻结）** | D | F 的干预范围 |
| ~~Q-10~~ | ~~任务状态机取值集~~ → **D-046 已定（票 7 值 / run 5 值 / 任务派生 7 值）** | D | C / D / F |
| ~~Q-11~~ | ~~返工策略~~ → **D-052 已定（干净重写）** | D | 成本、changelog |
| ~~Q-12~~ | ~~熔断阈值~~ → **D-053 已定（3 次 / 局部阻塞 / 全局双杀）** | D | 成本 |
| ~~Q-13~~ | ~~并发上限与隔离粒度~~ → **D-011 已定（编码 3 槽 + `allowed_files` 互斥；文档独立限流）** | B+D | 稳定性 |
| ~~Q-14~~ | ~~谁决定下一票~~ → **D-047 已定（纯代码确定性调度）** | D | 可复现性 |
| ~~Q-15~~ | ~~角色最小集~~ → **D-023 / D-030 / D-034 已定（七角色、探针不建角色、一角色一执行器）** | E | 所有 prompt |
| ~~Q-16~~ | ~~文档放哪 + 六态 status + 版本语义~~ → **D-061（三态）/ D-063（布局）/ D-069（版本）已定** | C | 全套契约 |
| ~~Q-17~~ | ~~changelog 机器版格式（md vs ndjson）~~ → **D-068 已定（ndjson 真源 + md 派生）** | C | 编排器实现 |
| ~~Q-18~~ | ~~UI 形态（web / 桌面）与实时通道~~ → **D-072 / D-074 已定（本地页面服务 + 文件轮询）** | F | 前端票 |
| ~~Q-19~~ | ~~存储选型~~ → **D-007 已定（JSON 文件；v1 无辅助存储，见 `spec-infra.md`）** | G | Q-04 |
| ~~Q-20~~ | ~~假 LLM provider 是否 v1 必备~~ → **D-078 已定（v1 必备）** | G | 测试策略 |

## 建议（我的倾向，不是决策，等你点头）

| 编号 | 倾向 | 理由 |
|---|---|---|
| ~~Q-05~~ | ~~v1 单机 + adapter~~ → 已采纳，见 D-004 | 分布式是"验证过的单机"的扩展，不是绕过单机的捷径 |
| ~~Q-06~~ | ~~编码角色外包 DSH，文档角色自研~~ → 已采纳，见 D-008；首个 harness 改为 Claude Code，见 D-010 | "自研 harness 质量差"的顾虑直接不用赌 |
| ~~Q-08~~ | ~~先 6 个必填字段的极简 schema~~ → 已采纳，见 D-044 | 完备 schema 会拖死第一条线 |
| ~~Q-09~~ | ~~图 LLM 生成一次落 `graph.json` 冻结，布局另存 `layout.json`~~ → **未采纳**：改为代码生成 + 两段式冻结，见 D-043；布局仍单独存 `layout.json` | 可复现性优先 |
| ~~Q-14~~ | ~~代码挑票，LLM 只拆票~~ → 已采纳，见 D-047 | 可复现性优先 |
| ~~Q-20~~ | ~~v1 必备~~ → 已采纳，见 D-078 | 没它，测试烧钱且不可复现 |

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-30 | 集成 Issue #159 的 CI/CD 自动化 ADR：原提案中已被评价/窗口/故障恢复等后续决策占用的决策号和术语号，分别顺序重编为 `D-120`–`D-126` 与 `G-114`–`G-119`；已与实际控制面/裁决/发布工单冲突的原提案编号退役，6 个工作包改用稳定 slug 并在未来立项时重新编号（D-126） |
| 2026-12-11 | 建立账本；从 `design.md` 抽出 20 条待定；写入 6 条倾向 |
| 2026-12-11 | 新增 D-001（v1 交付物与成功判据），Q-01 结案 |
| 2026-12-11 | 新增 D-002（被试项目：教务管理系统，仅作验收样本，系统保持通用可定制） |
| 2026-12-11 | 新增 D-003（v1 成功判据：干净环境端到端 + 过程记录 + 可视化 + 可运行产物） |
| 2026-12-11 | 新增 D-004（v1 Non-Goals；多机分布式留接口给 v2） |
| 2026-12-11 | 新增 D-005（五份规矩文件 + 开发层/运行层大小写命名规则），A 域结案 |
| 2026-12-11 | 新增 D-006（一票的执行载体：独立子进程） |
| 2026-12-11 | 新增 D-007（状态真源：JSON 文件），Q-04 结案 |
| 2026-12-11 | 新增 D-008（执行器按"是否写文件"切分），B0 结案 |
| 2026-12-11 | Q-06（执行器选型）从 E 域上调 B 域，改名 B0，先于 B1 回答；E 域不再承载该问题 |
| 2026-12-11 | B 域 grill 完成：新增 D-009 ~ D-021（硬边界、harness、并发、端口、恢复、Infra 闭集、run 目录、项目仓库、防漂移、票读写、控制面、合并、单 run 进程）；Q-05 / Q-13 结案 |
| 2026-12-11 | 新增 D-022（语言栈：Python 后端 + TypeScript/React 前端），Q-07 结案 |
| 2026-12-11 | E 域 grill 完成：新增 D-023 ~ D-036（七角色、角色目录、能力清单、信封+载荷、派生 status、模型粒度、三件套范围、探针岗位、文档落盘、返工切片、票内 HITL、Tester 单执行器、讨论阶段、输入切片）；Q-15 结案 |
| 2026-12-11 | E 域增量收口：新增 D-037 ~ D-041（票型决定执行器、测试代码票、文档票信封、不引入角色变体、role.yaml 总表 + 八名切片词表）；D-024 / D-025 / D-026 / D-029 / D-034 / D-036 的相关片段由 D-041 取代；产出 `spec-execution.md` |
| 2026-12-11 | D 域 grill 完成：新增 D-042 ~ D-059（任务项/票两层、graph 两段式冻结与 schema、状态派生、纯代码调度、返工/熔断/隔离区、HITL 与 run 状态、配置错误、中断计次）；Q-08 ~ Q-12、Q-14 结案；产出 `spec-orchestrator.md` |
| 2026-12-11 | C 域收口：新增 D-060 ~ D-069（proposal 无闸门、文档三态、requirement 命名、artifacts 布局、outbox 不引入、task.md 静态、discussion.md 契约、两层规矩文件、changelog 双文件、内容哈希版本）；Q-16 / Q-17 结案；产出 `spec-doc-contracts.md` |
| 2026-12-12 | F 文档对齐：修订 D-015 / D-019 / D-043 / D-046；新增 D-070（`seq` 对齐）、D-071（localStorage 布局）、D-072（只读静态 Web + 文件轮询）；Q-18 结案 |
| 2026-12-12 | F 第二轮：D-071 由 D-073 取代（`layout.json` 直接写盘）；新增 D-074（`POST /control` 窄写端点）、D-075（manifest 展示字段冻结）；产出 `spec-ui.md` |
| 2026-12-12 | G 域定稿：新增 D-076 ~ D-086（git CLI、测试分层、假 provider、CI、目录、规范、开发层分支、F 服务运维契约、写端点、rejected 生命周期、封存门）；Q-19 / Q-20 结案；产出 `spec-infra.md` |
| 2026-12-12 | 新增 D-087（单票行数上限的例外与预估义务）；CLAUDE.md 铁律 #2 追加补充说明 |
| 2026-12-12 | 新增 D-088（orchestrator 的调度与判定必须分文件） |
| 2026-12-12 | 新增 D-089（单票行数预算只计 `src/` 生产代码，tests/fixtures 不计入） |
| 2026-12-12 | 新增 D-090（每张票的 verify 必须覆盖 acceptance，不许降级成内部单元测试） |
| 2026-12-12 | 新增 D-091（单票净生产代码上限 300 → 400；tests/fixtures 仍不计入） |
| 2026-12-12 | 新增 D-092（票的执行载体按执行器类别区分：`cli` 子进程 / `direct` 进程内） |
| 2026-12-12 | 新增 D-093（`doc_status_changed` 事件；`spec-orchestrator.md` §4.9 与 `spec-ui.md` §1.2 事件表 19→20） |
| 2026-12-13 | 新增 D-094（一票一因果单元：切分依据是可独立验收 / 回滚，行数上限只是结果约束） |
| 2026-12-13 | 新增 D-095（门禁跑全量 pytest：先 build 前端，不许用 marker 排除 e2e）；CLAUDE.md 铁律 #4 追加说明 |
| 2026-12-13 | 新增 D-096（单票净生产代码上限 400 → 500；500 以内无例外，超过一律建票阶段拆票）；CLAUDE.md 铁律 #2 与 D-087 同步 |
| 2026-12-13 | 新增 D-097（真 provider 失败分类指向 spec-execution §4.5；`ProviderError.kind` 四值，父进程独占重试）；glossary 登记 G-79 / G-80 |
| 2026-12-13 | 新增 D-098（verify 脚本必须由非实现方写；占位脚本标 `verify: placeholder` 并在实现前补成真实断言；补写过的脚本必须记录变异验证的两次输出）；CLAUDE.md 铁律 #11 追加说明；#11b 记流程违规一次 |
| 2026-12-13 | 新增 D-099（`SE_PROVIDER` 显式开关：只有显式开启才用 `DirectModelExecutor`，避免宿主 `ANTHROPIC_BASE_URL` 污染测试；#15 重做关闭） |
| 2026-12-14 | 新增 D-100（provider 由 `model.provider` / `SE_MODEL_PROVIDER` 切换；OpenAI 兼容协议适配层独立，两套执行器同签名同失败分类，不改编排器与 `DirectModelExecutor`）；glossary 登记 G-81 |
| 2026-12-14 | 新增 D-101（规划票 prompt 放在 `runtime/_internal/planning_prompts.py`：规划票是阶段不是角色，不塞进 `roles/`） |
| 2026-12-14 | 新增 D-102（文件数限制只计 `src/` 下的 `.py`；`roles/`、`skills/`、`schemas/`、`tests/fixtures/` 数据文件不计入）；CLAUDE.md 铁律 #2 追加说明；指令原称 D-101，因该号已被 15e 占用而改号 |
| 2026-12-14 | 新增 D-104（验 harness 参数一律用假 claude，真跑只用于最终验收）；新增 #25/#26/#27 三张票与三个离线 verify |
| 2026-12-19 | 阶段 3.2 #42：新增 D-105 ~ D-109（多智能体评价 v1 契约与规格先行、第 8 个角色 evaluator / 固定三席、`targets/`+`evaluations/`+`acceptances/` 不可变存储、确定性规则门与 AcceptanceRecord 门控、报告模板 `se.evaluation.report.v1`、`P-GOAL`/`P-EVALUATION` 集成与 `evaluation-decision` 命令）；产出 `docs/spec-evaluation.md`；同步 spec-execution / spec-doc-contracts / spec-orchestrator / spec-runtime / spec-ui / spec-infra / glossary / README / spec-scope；glossary 登记 G-83 ~ G-98；D-023 角色集部分标注 superseded by D-105 |
| 2026-12-24 | 新增 D-111（无边框窗口采用隐藏标题栏 + 原生 `titleBarOverlay` 浮层，不启用 `frame: false`；顶栏 / 品牌区 drag、交互控件 no-drag）；glossary 登记 G-102 / G-103；完成 #107a |
| 2026-12-24 | 新增 D-112（主题枚举收敛为显式 `light` / `dark`，设置 schema v1→v2，存量 v1 `system` 确定性迁移为 `light`，运行期不读取系统主题偏好）；完成 #108b |
| 2026-12-24 | 补记 D-113（调色板改为中性灰阶 + 石墨强调色，语义色保留去饱和，仅改 token 值与原生标题栏配色，不改名）；#108a 已独立验收 |
| 2026-12-24 | 新增 D-114（CLI 模型统一来自 `[model].name`，Claude 显式映射表非空时强制解析路径须命中、缺失/非法抛 `ValueError`，显式非注册命令不强制；编排器改用自身冻结配置；角色删除 `model.cli`；操作员 `--model` 优先，六个路由环境变量仅在已注册 Claude 子进程清理并写入）；glossary 登记 G-104；T01 实现方自测及非实现方 t01-independent-verifier 独立验收 PASS/APPROVE（阻断项 0），已本地合入 feat/chain-hardening @ c06dc2d41f089046676228312eae300f886473cf、未推送，工单 DONE；账实更正：tests/unit/test_model_config_t01.py 已跟踪并含于 c862680，旧 red.log 6 failed/4 passed 为旧 10 用例产物，最终 11 用例独立基线红为 8 failed/3 passed，独立 pytest 483 passed, 2 deselected、UI 423、desktop 45 |
| 2026-12-24 | 新增 D-115（失败先分类：配置不耗尝试，仅 transient 有界退避，provider contract/fatal 及旧契约/门禁保留既有任务级预算至耗尽并记录每次 verdict；有效结果保留脱敏诊断）；glossary 登记 G-105 / G-106；T02 实现方自测记录与证据，待独立验收 |
| 2026-12-24 | 新增 D-116（r6：整 Authorization/Proxy-Authorization 头值、camelCase/分隔键名、Unicode 与逐字符转义链、结构化值整体脱敏；非敏感前缀保真；非法字符串 verdict 固定占位且不回显原内容）；同步 glossary G-105；T02 第六轮实现方自测，待独立验收 |
| 2026-12-24 | 扩展 D-116（r7：Python 三引号/前缀字符串与圆括号容器、YAML 引号键续行、冒号后缩进映射/序列、标签/锚点值按完整字面量或块脱敏；非敏感前缀与短 Windows 路径保真）；T02 第七轮实现方自测，待独立验收 |
| 2026-12-24 | 补充 D-116（r7b：YAML 与键对齐的缩进序列按完整块脱敏，敏感键通过 `*alias` 引用的 `&anchor` 定义值同步按完整标量/容器/块脱敏）；T02 第七轮独立探针边界补漏，待独立复验 |
| 2026-12-24 | 补充 D-116（r8：别名收集覆盖敏感键完整值块/flow 容器内嵌套映射或序列中的 `*alias`，清除间接引用的 `&anchor` 定义明文）；T02 第八轮独立探针边界补漏 |
| 2026-12-24 | 新增 D-117（心跳仅作单票原子活动证据，执行器轮询强制绝对期限与可选无进展期限并回收整树，T02 超时分类复用；旧 RUNNING 凭 PID+create_time 孤儿对账，不安全身份绝不杀，FAILED/NEEDS_HUMAN 幂等收敛）；glossary 登记 G-107 ~ G-111；T03 实现与定向自测完成（新增 10 条，`targeted-after-race-coverage.log`：`10 passed in 7.04s`），候选 `ffe55ff` 最终七门禁七条全部 `exit_code=0`；全量 pytest 原始输出 `645 passed, 2 deselected in 462.34s (0:07:42)`（仓库默认配置原始收集、未额外以 marker 排除），UI test 44 files / 423 passed、desktop test 8 files / 45 passed；最终轮首跑残缺 `.venv` 环境影响已归档，删除残缺目录并 junction 根完整 `.venv` 后以 `rerun_ui_desktop_gates.py` 同候选重跑成功，未改源码/配置/测试断言；最终 `residuals-final.log` 原始输出 `{"known_pids": [28008, 35356, 33448], "live_known": [], "live_markers": []}`；独立验收 `t03-verifier` 对 `ffe55ff` 判 `approved`、`blocking_findings=[]`（`independent-acceptance.md` 103 行及同名 `.json`）：独立实测新增 `10 passed in 7.09s`、7 个既有套件 `70 passed in 18.98s`、pause/timeout 竞争重复 5 轮均 `1 passed`、env 密钥探针 `secret_occurrences=0` / `PROBE_EXIT=0`，ruff/format/mypy/UI build/UI 44 files 423 passed/desktop 8 files 45 passed 独立 exit 0；未重跑全量 pytest（`full_pytest_repeated_by_verifier=false`），审阅归档原始 `645 passed, 2 deselected in 462.34s (0:07:42)`、exit 0；非阻断文档 hygiene 已收口，本地合入 `feat/chain-hardening` 由实现方随后执行、未 push，T03 DONE，状态 accepted |
