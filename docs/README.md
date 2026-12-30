# SE · 多智能体软件工程系统 — 设计文档索引

> 本目录是把 `design.md`（桌面原件，未修改）重组为 7 个决策域的产物。
> 目的：让每个会话只加载一个域，避免上下文暴涨；让结论落到共享底座，避免术语漂移。
> **行号约定**：文中所有 `L###` 都指 [`_source/design.snapshot-2026-12-11.md`](_source/design.snapshot-2026-12-11.md) 的行号（SHA256 `20FBA66C…B771CF609`，与桌面原件逐字节一致）。

## 目录

| 文件 | 域 | 要回答什么 | 是否 grill |
|---|---|---|---|
| [A-scope.md](A-scope.md) | 范围与验收 | v1 交付什么、不做什么、怎么算成功 | 否（自己拍 30 分钟） |
| [B-runtime.md](B-runtime.md) | 运行时骨架 | **B0 执行器选型**（自研 / 调现成 agent / 混合）、单机 vs 分布式、进程模型、状态存哪、模块边界 | 已定稿 → [spec-runtime.md](spec-runtime.md) |
| [C-doc-contracts.md](C-doc-contracts.md) | 文档契约层 | 运行层产物的字段 / 状态 / 读写权限 / 写入校验 / 怎么被消费 | 已定稿 → [spec-doc-contracts.md](spec-doc-contracts.md) |
| [D-orchestrator.md](D-orchestrator.md) | 编排器 | Twin Graph schema、DAG 调度、返工 loop、熔断、防漂移 | 已定稿 → [spec-orchestrator.md](spec-orchestrator.md) |
| [E-execution.md](E-execution.md) | 执行层 | 角色、模型绑定、tool/skill/mcp、上下文打包、结构化输出 | 已定稿 → [spec-execution.md](spec-execution.md)（独立 E spec；B+E 合并视图见 [spec-runtime.md](spec-runtime.md)） |
| [F-observability.md](F-observability.md) | 可观测与 UI | 观测什么、怎么画、人能干预到哪一步 | 已定稿 → [spec-ui.md](spec-ui.md) |
| [G-infra.md](G-infra.md) | 工程基建 | 语言、框架、存储、git、CI、测试、模块深度 | 已定稿 → [spec-infra.md](spec-infra.md) |
| [usage-observability.md](usage-observability.md) | 运行层观测 | tool / token / 成本 / 延迟的用量旁路账本契约（`usage-record/1` / `usage-summary/1`）、来源、查询、脱敏与保留（D-127 ~ D-132） | 现行（#157，集成 #178） |
| [glossary.md](glossary.md) | 共享底座 | 一个词只能有一个意思 | 持续维护 |
| [DECISIONS.md](DECISIONS.md) | 共享底座 | 已拍板 + 放弃了什么 | 持续维护 |

**已产出的域 spec**：[spec-scope.md](spec-scope.md)（A）、[spec-runtime.md](spec-runtime.md)（B）、[spec-execution.md](spec-execution.md)（E）、[spec-orchestrator.md](spec-orchestrator.md)（D）、[spec-doc-contracts.md](spec-doc-contracts.md)（C）、[spec-ui.md](spec-ui.md)（F）、[spec-infra.md](spec-infra.md)（G）。

**阶段 3.2 评价 v1 规格**：[spec-evaluation.md](spec-evaluation.md)（多智能体评价 proposal → requirement 质量门：第 8 个角色 `evaluator` 与三席、`targets/`/`evaluations/`/`acceptances/` 记录、确定性规则与报告模板 `se.evaluation.report.v1`、E01–E20）；上游设计稿 `.se/ctx/evaluation/DESIGN.md`。

**F 域**：[F-observability.md](F-observability.md) 已定稿 → [spec-ui.md](spec-ui.md)。

**G 域**：[G-infra.md](G-infra.md) 已定稿 → [spec-infra.md](spec-infra.md)。

**用量观测（#157，集成 #178）**：[usage-observability.md](usage-observability.md)（usage 旁路账本：契约、来源提取、`se usage show/export/prune`、独立只读 run 模块 `usage.cost` 成本面板、脱敏与保留；D-127 ~ D-132、G-120 ~ G-127）。

**Future / Issue #159 扩展设计（2026-12-30 集成重编号）**：[ci-cd-auto-merge-design.md](ci-cd-auto-merge-design.md)（ADR：`D-120`–`D-126`，术语：`G-114`–`G-119`，6 个待立项工作包使用稳定 slug；原提案中已与主线冲突的编号全部退役，不再引用）。

## 每个会话怎么开

1. 先读 [glossary.md](glossary.md) 和 [DECISIONS.md](DECISIONS.md)。这两个必读，别的按需。
2. 再读你负责的那**一个**域文件。
3. 只在这个域里讨论。跨域的话题记一行 `→ 转 X 域`，不要在这个会话里顺手解决。
4. 收尾两件事：新术语写进 glossary；新结论写进 decisions，并回域文件把那条"未决"划掉、写上决策编号。

## 主线

7 个域 → **只 grill B / D / E** → 每个域聊完**立刻**出该域的 spec → 第一批工单走一条竖线打通 → 每 5 张工单插一次集成会话。

> 注意用词：**工单**是我们现在的活（开发层），**票**是系统跑起来之后的活（运行层）。两层别混，详见 [glossary.md](glossary.md) 开头那张表。

## 覆盖对照（design.md 的 49 条分别去哪了）

用来核对"拆的时候没丢东西"。完整原文仍在 `_source/`。

| 条目 | 行号 | 落在 | | 条目 | 行号 | 落在 |
|---|---|---|---|---|---|---|
| 1 定位 / 流程链 / 文档流水线 | L1-7 | A、C、D | | 26 上云（GitHub 分布式） | L346-435 | B（+D/G） |
| 3 角色体系与多模型 | L13-15 | E | | 27 GitHub Actions | L437-460 | G |
| 4 细颗粒度 | L17-19 | D | | 28 27 与 26 的配合 | L447-460 | G、D |
| 5 严格规范文档 | L21-23 | C | | 29 返工 loop / 熔断 | L462-482 | D |
| 6 Agent Infra | L25-27 | B | | 30 可观测 / 不黑箱 | L484-485 | F |
| 7 五类节点 | L29-31 | D | | 31 语言选型 | L487-489 | G |
| 8 Changelog 双层 | L33-101 | C（+D/E） | | 32 web / 桌面 | L491-493 | F |
| 9 坐标 TEAM/PROCESS/LEVEL/CATEGORY | L103-109 | E、D | | 33 Controller 防漂移 | L495-543 | D |
| 10 tools / mcp / 多模型 | L111-113 | E | | 34 harness 接不接 | L546-548 | B（B0） |
| 11 test.md | L115-154 | C | | 35 多智能体本质 | L550-552 | A、E |
| 12 review.md | L156-178 | C | | 36 协作模式四选 | L554-605 | B、D |
| 13 requirement.md | L180-201 | C | | 37 节点 / 边 / 状态 | L607-609 | D |
| 14 spec.md | L203-221 | C | | 38 ui 设计 | L611-613 | F |
| 15 design.md | L223-243 | C | | 39 flow 设计（1）Twin Graph | L615-702 | D、F |
| 16 task.md | L245-280 | C、D | | 40 flow 设计（2）Agent 藏在节点后 | L704-792 | D、E、F |
| 17 proposal.md | L282-302 | C | | 41 流程与资源分离 | L794-802 | D、E |
| 18 闭环串联 | L304-318 | C | | 42 三件套 Tools/Skills/MCP | L804-826 | E |
| 19 AGENTS.md 规范 | L320-322 | C | | 43 开发顺序 | L828-830 | A |
| 20 观测数据与交互 | L324-325 | F | | 44 自动化测试 | L832-834 | G |
| 21 布局可调、流程不可变 | L327-328 | F | | 45 术语表 | L836-838 | C（本体即 glossary.md） |
| 22 颗粒度（重申） | L330-332 | D | | 46 易改的代码库 | L840-842 | G |
| 23 每角色配 tool/skill/mcp | L334-336 | E | | 47 测试只看窄入口 | L844-848 | G |
| 24 参考 LangGraph/Autogen/DSH | L338-340 | B | | 48 深模块 | L850-854 | G |
| 25 git 管理 | L342-344 | G | | 49 约束文档体系 A1-A7 / B1-B5 | L858-876 | C |

## 别做的事

- 别改 `_source/` 里的快照。那是原矿。
- 别在域文件里写结论。结论只有一个家：[DECISIONS.md](DECISIONS.md)。
- 别把 `design.md` 当规格用。它是素材合集，里面混着问句、设想和别人的转述。
