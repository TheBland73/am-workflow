1. 我需要开发一个项目，它的核心定位类似于一个SWE，类似于一个多智能体协作的工作流（模拟真实场景下软件工程团队的项目开发，成员被替换为了多个智能体），可以有具体的产出，能开发大型的一个项目。大致流程是 想法->多智能体讨论->建设方案->多智能体评价->需求规格->设计规格->开发任务分解->开发任务编排(编排器)->执行可视化和控制->

PM Agent 读 requirement.md，产出 spec.md。
Architect Agent 读 spec.md 和 requirement.md，产出 design.md。
Planner Agent 读 design.md 和 spec.md，产出 task.md（注意：Planner 必须在 task 里绑定 spec 里的具体用例，比如 test-cases）。
Coder Agent 读 design.md（拿架构） + spec.md（拿边界条件） -> 写代码。
QA Agent 读 spec.md -> 生成自动化测试去卡代码。

-----------------

1. 进行模块化，各部分功能可插拔，让迭代开发时新增\删除\修改模块，新增\删除修改功能时，其他模块不会崩塌导致不可运转使用

-----------------

3. agent有不同角色，比如Review agent，Test agent，Dev Agent，QA Agent，PM Agent，Coder Agent，Planner Agent，Fix Agent等角色，角色来源于真实软件开发流程中的岗位划分.每个智能体角色/节点支持接入不同模型

-----------------

4. 任务尽可能细颗粒度分配

-----------------

5. 要制定严格的规范文档

-----------------

6. Agent Infra很重要

-----------------

7. 节点，大方向上有不同类型的节点： Agent 节点（智能推理节点），工具/执行节点（Tool Node），路由/逻辑节点（Router / Control Node），数据/状态节点（Data / State Node），人工干预节点（Human-in-the-loop Node）

-----------------

8. Changelog Changelog 就是一个记录项目“改了什么、为什么改、什么时候改的”的流水账。
真实的团队协作和复杂的 AI Agent 编排中，Changelog 是防止系统失控、防止人类和 AI “集体失忆”的终极武器。

Changelog-给人看
## [1.2.0] - 2026-12-10
### Added (新增)
- 增加了微信扫码登录功能 (#101)
### Changed (修改)
- 优化了商品详情页的加载速度
### Fixed (修复)
- 修复了由于时区错误导致的订单创建失败问题 (#105)
### Removed (移除)
- 移除了过时的 v1 支付接口

这是“对外的窗口”。只有当你的大工作流全部跑完（Deliver 阶段），才由一个 Summary Agent 把内部日志浓缩成 [1.2.0] 这种格式，展示在最终报告里给你（人类）看。



在 Agent Infra 中，Changelog 就是 Agent 们的“共享大脑”：

每个 Agent 干完活，必须强制输出一段结构化的 Changelog（比如 {"action": "edit", "file": "A.py", "reason": "修复e2e报错"}）。

当统筹节点（Orchestrator）分配下一个任务时，不需要把所有代码都塞进上下文，只需要把最新的 Changelog 喂给下一个 Agent。

作用：极大地节省了上下文 Token，而且让后续的 Agent 清楚“前人踩了什么坑，为什么这么改”。

在做 Agent 编排系统，把 Changelog 设计成一个强制性的系统级数据结构。
不要指望大模型每次都乖乖在 Markdown 里手写 Changelog。你需要写代码，强制提取每次任务修改的 Diff 和 Reason，自动生成 Changelog，然后把它作为下一个流程节点的必填输入参数。

Changelog.md-给机器看
# 变更日志 (SYSTEM CHANGELOG)

## [Unreleased] - 2026-12-10

### [T2.1.1] 实现 MemoryCube dataclass
- **Agent**: Coder-Agent-03
- **Status**: SUCCESS
- **Files Modified**: 
  - `src/core/memory_cube.py` (Created)
- **Reason**: 根据 `design.md` 1.2 节实现基础数据结构。
- **Commit Hash**: `a1b2c3d`

### [T2.1.2] 编写 MemoryCube 单元测试
- **Agent**: QA-Agent-01
- **Status**: FAILED -> FIXED
- **Files Modified**: 
  - `tests/test_memory_cube.py` (Created)
  - `src/core/memory_cube.py` (Modified: 修复了 __init__ 未校验负数的问题)
- **Reason**: 探针测试 TC-Ch-01 报错，自动触发 Coder 修复。
- **Review Evidence**: `review.md` 中判定 NOT_CONFIRMED 的逻辑已闭环。

### [T2.2.1] 实现 EmbeddingManager
- **Agent**: Coder-Agent-04
- **Status**: ROLLBACK
- **Files Modified**: 
  - `src/core/embedding.py` (Reverted)
- **Reason**: 与并发运行的 Coder-Agent-03 在 `src/core/__init__.py` 产生代码冲突，系统自动回滚。

每次 Agent 跑完，自动追加记录。给 Orchestrator 和 Reviewer 看。
最核心建议：千万别让 Agent 手写 Changelog
大模型写代码很牛，但让它在干完活后自己去编辑 changelog.md，它极易发生幻觉，或者覆盖掉别人写的内容。
正确的做法是：由底层的“编排器（Orchestrator 代码）”自动生成。
你的系统执行流应该是这样的：
Coder Agent 把代码写完，提交到 Git。
Orchestrator 监听到 Git commit 发生，直接通过 git diff 提取出改了哪些文件。
Orchestrator 获取当前正在执行的 Task ID 和 Agent 名字。
Orchestrator 根据上述信息，用纯代码（Python 脚本）自动拼装并追加一条格式完美的 Changelog 记录。

-----------------

9. 工业级 Agent Infra 的坐标体系
TEAM（团队）：谁来做？（包含 DEV、Junior-QA、Senior-QA，且不同角色可绑定不同大模型以节省成本）。
PROCESS（流程）：按什么顺序做？（定义了谁先写、谁后测、谁审批）。
LEVEL（层级）：有多复杂？（复合组件需要多 Agent 协作，单文件则不需要）。
CATEGORY（类别）：属于什么领域？（决定给它挂载什么知识库、给什么权限）。

-----------------

10.  tools的封装，mcp服务，接入不同模型

-----------------

11. test.md (测试)

# 验收测试用例集 (TEST CASES)

## TC-Ch-01: 内存池分配成功测试
- **关联任务**: `T2.1.2` (或关联需求: REQ-01)
- **前置条件**: 系统启动，可用内存 > 4GB。
- **输入参数**: `{"pool_size_mb": 1024}`
- **预期行为**: 
  - 接口返回 HTTP 200。
  - 返回体中的 `status` 字段为 `"success"`。
  - 内存监控探针读数增加约 1024MB。
- **执行动作**: `pytest tests/test_memory.py::test_alloc_success`

## TC-Ch-02: 内存池参数越界测试 (边界测试)
- **关联任务**: `T2.2.2`
- **输入参数**: `{"pool_size_mb": 256}`
- **预期行为**: 
  - 接口返回 HTTP 400。
  - 错误信息包含 `Invalid pool size`。
- **执行动作**: `pytest tests/test_memory.py::test_alloc_invalid`

test.md 在你的工作流中是怎么被“消费”的？
回顾一下你之前的 task.md，里面有一行是这么写的：
Task 2.1.2: 编写 MemoryCube 单元测试 <|-- id: T2.1.2; ... test-cases: TC-Ch-01 -->
这就是完美配合：
Planner Agent 在拆解任务时，生成了 task.md，并且根据 
spec.md
（规格说明书），把具体的测试用例 ID（TC-Ch-01）绑在了任务上。
Orchestrator（编排器） 跑完 T2.1.1（代码写完）后，看到了 T2.1.2。
编排器不会把整个 
test.md
 丢给测试员，而是精准提取出 TC-Ch-01 这一段，发给 Tester Agent。
Tester Agent 收到指令：“去跑一下 TC-Ch-01，输入参数是 {"pool_size_mb": 1024}”。
Tester 生成对应的测试脚本并执行，看结果。

它和 task.md 里的 test-cases: TC-xx 是强绑定的。
它是从“人类语言的需求”向“机器可执行的验证”过渡的最后一块拼图。有了它，你的 Agent 系统才具备了自我验证（Self-Correction）的能力。

-----------------

1.  review.md 
核心目的：解决 How。告诉写代码的 Agent 具体的模块划分、数据结构设计。注意：必须分章节，方便在 task.md 中精准引用。
# 代码审查与验收报告 (REVIEW REPORT)

## 1. 宏观结论
- **审查目标**: Task `T2.1.1` (实现 MemoryCube)
- **最终结论**: `NOT_CONFIRMED` (需打回重修)
- **评分**: 60/100

## 2. 深度审查项 (Rubric 结果)
### 2.1 逻辑与边界审查
- **审查状态**: `FAILED`
- **发现的问题**: `MemoryCube` 初始化时未校验 `size` 是否为负数。
- **证据 (Evidence)**: 第 45 行 `self.data = [None] * self.size` 缺乏前置拦截逻辑。

### 2.2 安全审查
- **审查状态**: `PASSED`
- **证据**: 未发现敏感信息硬编码。

## 3. 修复建议 (Fix Suggestion)
- 在 `__init__` 方法中加入 `assert self.size > 0, "Size must be positive"`。
  
-----------------

13. requirement.md (需求规格) 
核心目的：解决 Why & What。告诉系统为什么要做，用户的痛点是什么，以及绝对不做什么（划定边界）。

# 需求文档 (REQUIREMENTS)

## 1. 背景与目标 (Why)
- **业务背景**: 当前系统处理大规模向量数据时经常 OOM。
- **目标**: 重构数据层，支持分片存储，降低 30% 内存占用。

## 2. 核心用户故事 (User Stories)
- **REQ-01**: 作为开发者，我希望能动态配置内存池大小，以便适应不同服务器环境。
- **REQ-02**: 作为运维，系统内存达到 80% 时必须触发告警日志。

## 3. 范围界定 (Out of Scope)
- **不做**: 本期不涉及磁盘持久化功能的改造。
- **不做**: 不引入新的外部数据库依赖。

## 4. 验收标准 (Acceptance Criteria)
- [ ] AC-1: 在 100 万条数据下，内存占用不超过 2GB。
- [ ] AC-2: 告警日志格式必须符合 JSON 规范，包含 `memory_usage` 字段。

-----------------

14. spec.md
核心目的：解决 What precisely。把模糊的需求变成没有歧义、可测试、带具体参数的工程定义。它是测试的“唯一真理”。
# 规格说明书 (SPECIFICATION)

## 1. 接口定义 (API Specs)
### 1.1 更新内存配置接口
- **Endpoint**: `POST /api/v1/config/memory`
- **Request Body**:
  | 字段名 | 类型 | 必填 | 描述 |
  | :--- | :--- | :--- | :--- |
  | `pool_size_mb` | Integer | 是 | 内存池大小，范围 512 - 4096 |
  | `enable_alert` | Boolean | 否 | 默认 true |
- **Response (200)**: `{"status": "success", "updated_at": "timestamp"}`

## 2. 业务状态机与规则
- **状态流转**: `INIT` -> `ALLOCATED` -> `FULL` -> `RELEASED`
- **边界条件**: 当 `pool_size_mb` < 512 时，接口必须返回 400 错误码及 `{"error": "Invalid pool size"}`。
  
-----------------

15. design.md
核心目的：解决 How。告诉写代码的 Agent 具体的模块划分、数据结构设计。注意：必须分章节，方便在 task.md 中精准引用。
# 系统设计文档 (DESIGN)

## 1. 架构总览
- 引入 `MemoryCube` 作为底层数据结构，由 `EmbeddingManager` 调度。

## 1.1 模块划分与依赖
- `MemoryCube`: 负责底层数据的读写锁机制（依赖 `ThreadLock`）。
- `ChromaStore`: 负责持久化连接（依赖 `chromadb` 库）。

## 1.2 核心数据结构定义

# [标记: MemoryCube 结构]
class MemoryCube:
    size: int
    data: dict

-----------------

16. task.md
核心目的就三个：
翻译器：把非结构化的 design.md（比如“我们要建一个用户系统”），翻译成引擎能懂的颗粒度（T1.1 建表，T1.2 写接口）。
拓扑图（DAG）：通过 deps 字段，告诉编排器：哪些活可以同时干（并发），哪些活必须等别人干完（串行），防止死锁。
微上下文绑定：通过 design-section: 1.2 和 test-cases: TC-01，它像 U 盘的插槽一样，告诉引擎：“派发这个任务时，只把 1.2 节的设计文档和 TC-01 测试用例塞给 Agent，别给它看全局，给它减负！”

# [项目名称/模块名称] 变更任务清单 (CHANGE_TASK)

> **变更名称**: [例如: INFRA MemPlus v1.0]
> **状态**: [TODO / IN_PROGRESS / DONE]

---

## Phase 1: [阶段名称, 例如: Preparation (准备阶段)]

- [ ] Task 1.1: [任务简述，例如: 环境对齐与 BASE 规格同步] `<|-- id: T1.1; deps: None; design-section: 0.1 -->`
- [ ] Task 1.2: [任务简述，例如: 变更规格确认] `<|-- id: T1.2; deps: T1.1; design-section: 1.0 -->`

---

## Phase 2: [阶段名称, 例如: Data Layer Implementation (数据层实现)]

### 2.1 [模块名称，例如: MemoryCube 数据结构]
- [ ] Task 2.1.1: [例如: 实现 MemoryCube dataclass] `<|-- id: T2.1.1; deps: T1.2; design-section: 1.2 -->`
- [ ] Task 2.1.2: [例如: 编写 MemoryCube 单元测试] `<|-- id: T2.1.2; deps: T2.1.1; design-section: 1.2; test-cases: TC-Ch-01 -->`

### 2.2 [模块名称，例如: EmbeddingManager]
- [ ] Task 2.2.1: [例如: 实现 EmbeddingManager] `<|-- id: T2.2.1; deps: T1.2; design-section: 1.1 -->`
- [ ] Task 2.2.2: [例如: 编写 EmbeddingManager 单元测试] `<|-- id: T2.2.2; deps: T2.2.1; design-section: 1.1; test-cases: TC-Ch-02 -->`

---

## Phase 3: [阶段名称，例如: Integration Layer (集成层实现)]
*(按上述格式继续)*

对于刚开始的任务，你只需要把“变更名称”在语义上替换成它的真实面貌即可：

-----------------

17. proposal.md
# 立项建议书 (PROPOSAL)

## 1. 提案背景与痛点 (Context)
- **当前现状**: 现有系统的订单接口响应时间高达 2.5s，用户投诉率上升。
- **触发来源**: 监控系统告警 / 客服反馈汇总。

## 2. 建议方案 (Proposed Solution)
- **核心举措**: 引入 Redis 缓存订单查询结果，并优化 SQL 索引。
- **备选方案**: 引入 Elasticsearch（暂不采用，因为资源成本过高）。

## 3. 预期收益与成本预估 (ROI)
- **预期收益**: 订单查询响应时间降至 200ms 以内，减少 30% 客服工单。
- **预估成本**: 需要 1 个 Coder Agent 执行 5 个 Task 节点，消耗约 50 万 Token。
- **风险评估**: 引入缓存可能导致数据一致性问题（需增加双写一致性测试）。

## 4. 决策请求 (Decision Request)
> ⚠️ **请人类或审批 Agent 确认**：
> 是否批准该提案，并允许生成后续的 `require.md` 和 `design.md`？

-----------------

18. 完整闭环：把你的所有 .md 串联起来
现在，你的“AI 虚拟软件公司”文档体系彻底完整了，它们像齿轮一样咬合：

proposal.md（提案）：为什么做？值不值得做？（决定要不要干）
require.md（需求）：做哪些功能？不做什么？（决定范围）
spec.md（规格）：接口、字段、边界、异常怎么定义？（决定规则）
design.md（设计）：技术架构、底层数据结构怎么搭？（决定图纸）
task.md（任务清单）：谁先干、谁后干、依赖谁？（决定调度）
test.md（测试）：怎么验证做对了没？（决定验收）
review.md（审查）：代码逻辑有没有坑？（决定质量）
(内部) changelog.md：干了什么，改了哪些文件？（决定溯源）

总结：proposal.md 是需求的源头。如果是你主动给 AI 派活，你不需要写它；如果是 AI 主动向你提建议，或者你想在系统里留一个“人类审批闸门（Human-in-the-loop）”，那它就必须存在

-----------------

19. AGENTS.md 的规范
-----------------

20. 需要wf执行过程的观测数据、执行交互
-----------------

21. 编排由大模型进行编排，人可以调整一下可视化过程，比方说大模型编排出来的节点图是横向的，比较死板，人就可以调整一下，比如换成竖向的，更清晰一点，边不会缠在一起，但编排图的node、edge、state完全不变。node只有左右两个进入的方向，edge常态为虚线，当有多个edge要进入同一个node时，它们会在一个地方进行相交，相交部分变为实线，然后连入节点，也就是自始至终，节点左右两个进入方向只各连一条edge

-----------------

22. 任务分解时颗粒度最好细一些

-----------------

23. 能为每个不同agent/role 搭配不同的tool，skill，mcp，加强他们的专业性和能力

-----------------

24. 可以参考langGraph，Autogen，DSH super agent架构

-----------------

25. 希望能实现git管理

-----------------

1.  上“云”：业界被称为 “基于 Git 的分布式多智能体协作（Distributed Multi-Agent Collaboration via Git）”。
    一、 核心原理：为什么 GitHub 能当“媒介”？
在单机模式下，Agent 们通过本地的内存变量或 task.md 来共享状态。
但在多机模式下，GitHub 不再只是一个存代码的网盘，它变成了一个“消息总线（Message Bus）”和“状态机（State Machine）”。

GitHub 上的每一个元素，在 Agent 眼里都是通信协议：

Issue = 任务订单（task.md 里的某个 Task）。

Branch（分支） = 各自的独立工作区（互不干扰）。

Pull Request (PR) = 交接单/验收申请。

CI / GitHub Actions = 自动化探针（跑单元测试）。

Review = QA Agent 的审查意见。

Merge（合并） = 验收通过，任务打勾。

二、 场景推演：两台电脑是怎么自己跑起来的？
假设你的项目里有两台电脑：电脑 A（前端专精 Agent） 和 电脑 B（后端专精 Agent）。它们各自跑着一个工作流。

第一幕：认领任务（分布式解耦）

你的 task.md 被推送到了 GitHub 仓库的主分支（main）上。

电脑 A 和 B 的 Orchestrator（编排器）同时轮询（或通过 Webhook 监听）这个仓库。

电脑 A 看到 T1.1 (写前端登录页)，电脑 B 看到 T2.1 (写后端鉴权 API)。

根据 deps 规则，它们都没有互相依赖，于是两台电脑同时开工。它们分别从 main 拉取最新代码，建了属于自己的分支：feat/T1.1 和 feat/T2.1。

第二幕：自己提 PR（物理隔离与交付）

电脑 A 写完了前端代码，它调用 gh pr create 命令，自己给自己提了一个 PR。

同时，它在自己的 changelog.md 里写上了一笔，并推送到 GitHub。

此时，电脑 A 的工作流暂时挂起（等待验收），它继续去干 
T1.2
 了。

第三幕：跨机审查与探针（互相质检）

电脑 B 干完活，拉取了最新代码，发现 GitHub 上多了一个电脑 A 提的 PR。

电脑 B 上的 Reviewer Agent 决定去审查电脑 A 的 PR。它用 gh pr diff 拉取代码，检查逻辑。

同时，GitHub 的 Actions（CI 探针） 自动触发，跑了一遍 
test.md
 里的测试用例。

如果测试挂了，电脑 B 的 Agent 甚至可以直接在 PR 下留言评论（通过 
gh pr comment
）：“你这里少了个边界校验，把 user_id 加上。” 电脑 A 看到评论，自动修改代码再推上来。

第四幕：合并与状态同步（闭环）

当代码被审查通过，且测试全绿，电脑 B 的 Agent（或人类）点击 Approve，并将 PR Merge 进 main 分支。

此时，main 分支的代码更新了。另一台正在待机的电脑看到 main 分支更新，自动拉取最新代码，并更新本地的 
task.md
，把 T1.1 勾选为 
[x]
。

三、 这种方式带来的三大核弹级优势
突破单机算力与上下文极限
一台电脑开 20 个 Agent 可能就卡死了，上下文也容易爆。现在，你的系统可以通过网络无限横向扩展（Scale out）。10 台电脑跑 100 个 Agent，每个人只专注自己的 task.md，互不干扰。

绝对的物理隔离（防踩踏）
在多 Agent 并发时，最怕两个 Agent 同时改一个文件。现在，因为是通过 Git 分支，每个 Agent 都在自己的沙盒里干活。如果两个 PR 产生冲突（Conflict），Git 会明确标出来，交由专门的 Conflict-Resolver Agent 去解决。

异步解耦
电脑 A 提完 PR 就去睡觉了（休眠），没关系。电脑 B 明天早上开机，照样能去测 A 的代码。它们不需要同时在线上开会，GitHub 就是它们的“留言板”。

四、 你该如何落地这个架构？
你老师其实是在要求你把你之前学的所有东西“上云”：

你已经有了 
gh
：你的 Agent 必须能熟练使用 gh 命令（gh pr create, gh pr checks, gh issue 等），这就是它的“手”。

你有了 task.md 和 deps：这就是分布式的“锁”。只有依赖解除了，Agent 才能去认领任务。

你有了 review.md 和 test.md：这就是 GitHub 上 PR Review 和 CI Checks 的底层逻辑依据。

在单机上，你的 Workflow 跑的是本地的文件流转；在多机上，你的 Workflow 跑的是 GitHub 的 API。 这就是你老师想让你实现的终极形态：让 Agent 像一个真实的远程打工人一样，自己拉代码、写代码、提 PR、看反馈、拿合并。

-----------------

27. 架构上的终极建议：拥抱“GitHub Actions”，
GitHub Actions 是 GitHub 提供的云端自动化流水线（CI/CD），它是个“无情的按规则执行命令的机器”。

1. GitHub Actions：云端流水线上的“机械臂”
怎么工作：你在仓库里写一个 .github/workflows/test.yml 文件。只要有人往仓库里推代码（Push），GitHub 的云端服务器就会自动启动，按你写好的 YAML 脚本，无脑执行：npm install -> npm run test -> 输出测试报告。

特点：确定性极强、绝对服从指令、跑在 GitHub 的服务器上。它不会思考，不会帮你写代码，不会帮你改 Bug。测出错了，它就亮个红灯，然后停下。

-----------------

28. 关于 27 和 26：
它们是怎么配合的？（这才是精髓所在）
你老师的设计之所以精妙，是因为你的本地 Agent 团队，会疯狂地“驱使” GitHub Actions 来当免费的质检员。

想象一下这个画面：
本地电脑 A 的 Coder Agent 哼哧哼哧写完了一段代码。
它通过 gh 命令行，建了个 PR 提交到 GitHub。
GitHub Actions（云端） 监听到有新 PR，立刻触发，自动跑一遍所有的单元测试。跑完发现，有 2 个测试挂了，Actions 把结果标记为红色（CI Failed）。
本地电脑 A 的 Fixer Agent 睡醒了，它通过 gh 去查这个 PR 的状态，发现 Actions 亮红灯了，并且拿到了错误日志。
Fixer Agent 开始思考、查文档、改代码，然后在本地修好，再次推送到这个 PR 上。
GitHub Actions 再次被触发，重新跑测试。这次全绿！
本地电脑 B 的 Reviewer Agent 看到测试通过了，人工（AI）审查代码后，点击了 Merge。

-----------------

29. agent团队协作之间会存在返工loop：假如codeagent 写的代码出错了或者不好，review agent和test agent会打回进行返工，并且需要重构 > 修改，因为对于大模型而言，重构速度远快于修改速度
流程通常为：
-拦截与阻断（Fail & Block）
Test 失败：底层的探针脚本跑完 test.md 的用例，发现退出码非 0（报错了），编排器会直接阻断这个 Task。
Review 失败：Reviewer Agent 看完代码，通过结构化输出返回了 {status: "NOT_CONFIRMED", evidence: "第45行缺少负数校验"}。

-打包“犯罪现场”（Context Packaging）
编排器（Orchestrator）不会把整个项目丢给负责修复的 Agent，而是精准提取三个东西打包：
原始任务（比如 task.md 中的 T2.1.1）。
原始代码 Diff（Coder 刚刚提交的代码）。
错误证据（Test 的报错日志，或 Reviewer 的 evidence）。

-指派 Fixer Agent 修复（Trigger Fixer）
编排器将这个“打包好的上下文”发送给 Fixer Agent（或者重新唤醒原先的 Coder Agent）。
Prompt 大概是这样：“你之前执行 T2.1.1 时交的代码没通过测试。这是报错日志，这是 Reviewer 的意见，请你修复。”

-验证与重试上限（Validation & Max Retries）
Fixer 改完后，重新提交给 Test/Review 验证。
关键防呆机制：必须设置最大重试次数（比如 3 次）。如果 3 次还没改对，系统会强制打上 needs_human 标签，暂停流程并向人类报警，绝不能让 Agent 陷入死循环无限烧 Token。

-------------------
30. 整个workflow部分需要是可观测，透明的，不能是暗箱操作和黑盒

-------------------

31. 语言python还是typescript/javascript

-------------------

32. web localhost启动 还是做成 桌面应用，类似于各家的harness，比如codex，dsh desktop等等

-------------------

33. 需要设置controller，防止项目漂移
Controller 防止漂移的四大杀手锏：
1. 边界锁死（Scope Control）
怎么防：Controller 在派发任务时，直接对 Coder Agent 说：“你只能改 src/login.py 这个文件”。如果 Controller 检测到 Agent 尝试写 src/database.py，立刻中断它的操作并报错。
对应你的模板：这就是为什么每个任务要绑定 design-section。Controller 靠这个限制 Agent 的上下文和权限。
2. 周期性状态对齐（State Alignment）
怎么防：Agent 每跑完一步，Controller 就会拦截它的输出，问一句：“这符合 task.md 里当前节点的验收标准吗？”
如果偏离了，Controller 强制要求 Agent 重做，或者把 design.md 重新强塞进它的 Prompt 里，把它“拉回正轨”。
3. 强制熔断机制（Circuit Breaker）
怎么防：你之前提到的“连续 2 个开关 e2e 失败就停止”、“最大重试 3 次”。这就是 Controller 里的熔断器。
如果 Agent 陷入了死循环漂移，Controller 会直接切断电源（Kill 进程），把状态标记为 FAILED 或 needs_human。
4. 物理级校验（Diff Check）
怎么防：无论 Agent 嘴上说得多么天花乱坠（“我已经完美修复了所有问题”），Controller 都只认客观数据。它通过 Git Diff 检查到底动了哪些代码，通过测试退出码（Exit Code）判断到底过没过。这是最高级别的防漂移。

不需要用一个超级聪明的大模型去做 Controller。相反，Controller 最好是用“纯代码（Python/JS）”来写。
因为代码没有幻觉，代码绝对不会“漂移”。
在你的架构里，Controller 的逻辑大概长这样：
# 这是一个极度简化的 Controller 伪代码
def controller_loop(current_task):
    retry_count = 0
    
    while retry_count < 3: # 1. 防死循环
        # 派发任务给 Coder
        code_diff = call_coder_agent(current_task)
        
        # 2. 物理边界校验
        if not is_within_allowed_files(code_diff, current_task.allowed_files):
            return "FAILED_DRIFT" # 发生越权修改，拦截！

        # 3. 跑客观测试 (探针)
        test_result = run_test(current_task.test_cases)
        
        if test_result == "PASSED":
            # 4. 人工或 AI Reviewer 验收
            review = call_reviewer_agent(code_diff, current_task.design_section)
            if review.status == "CONFIRMED":
                return "SUCCESS"
            else:
                current_task.feedback = review.evidence # 打包反馈
        else:
            current_task.feedback = test_result.error_log
            
        retry_count += 1
        # 5. 重置环境，防止上下文污染 (老师说的重构比修改快)
        git_reset_hard() 
        
    return "NEEDS_HUMAN" # 彻底失败，呼叫人类


-------------------

34. harness部分接入已有harness吗？比如接入pi或者Claude？自研harness会不会跑项目时效果不好，质量差

-------------------

35. 多智能体系统的本质，是用“专业化分工”来解决单点瓶颈。每个智能体只负责一个明确的领域（如“研究”、“编码”、“审查”），拥有专属的提示词和工具集，从而在各自领域内做到更强、更精准。

-------------------

36. 在工业级架构里，Agent 之间的协作绝对不是靠发自然语言信息，而是靠“结构化契约”和“共享状态”。
转的：

1. 共享黑板模式（Blackboard Pattern）
不靠发消息，靠往黑板上贴告示。

想象一个教室，有一块大黑板（也就是你的 Git 仓库或共享文件系统）。

Coder Agent 写完代码，他不去敲 Tester 的门，而是把代码提交到 Git 分支，然后在黑板（比如数据库状态表或一个 status.json 文件）上写一行结构化数据：{"task_id": "T2.1", "status": "
READY_FOR_TEST"}
。

Tester Agent 就像一个轮询机器人，它不断地看黑板。看到 T2.1 状态变了，直接去 Git 仓库拉取代码，开跑测试。

协作本质：没有聊天，没有寒暄。大家通过读写同一个共享介质来同步进度。

2. 中央调度模式（Orchestrator-mediated）
不靠互相找，靠“包工头”派活。

这是你目前用的 Claude Code 动态工作流的核心。Agent 之间根本不认识彼此。

Coder Agent 干完活，把输出结果（结构化 JSON 或 Markdown）返回给 Controller（编排器）。

Controller 校验一下格式没毛病，然后拿着这个结果去唤醒 Reviewer Agent，并把需要的上下文喂给它。

协作本质：所有 Agent 只跟 Controller 单线联系。Controller 就像个路由器，把正确的数据，在正确的时间，传给正确的人。

3. 契约式接口（Structured Contracts）
不靠自然语言，靠“填表”。

.md模板，其实就是契约。

如果 Coder Agent 要给 Reviewer Agent 交接工作，它不是发一段话解释“我改了什么”，而是必须生成一份符合格式的 changelog.md（里面写死了 Files Modified: [...] 和 Commit Hash）。

Reviewer Agent 只认这个格式。格式不对，直接打回。

协作本质：消除了自然语言的歧义。自然语言会有幻觉，但 Schema 和结构化数据不会。

1. 代码即协作（Git-based Collaboration）
这就是你老师让你用 GitHub 的终极目的。

在多台电脑的分布式协作中，最好的沟通语言就是代码差异（Git Diff）。

Agent A 在自己的机器上写了代码。

Agent B 在自己的机器上拉取这个 PR。

如果 A 和 B 改了同一行，Git 会直接报 冲突（Conflict）。这时候，派一个专门的 Conflict-Resolver Agent 去根据 design.md 的规则解决冲突。

协作本质：用版本控制工具作为物理边界，用代码本身来对话。

-------------------

37. 用节点（Node）执行具体动作，用边（Edge）控制逻辑流向，用状态（State）传递数据

-------------------

38. ui设计

-------------------

39. flow设计（1）

想要让大模型（如 Claude 或 GPT-4）帮你“搓”出类似老师展示的那种 “Twin Graph（左侧业务任务树 + 右侧底层控制流）” 的编排系统，你不能只发一句“帮我写个编排图”。

你需要给大模型一套严密的架构约束和 Schema 定义。这本质上是一个“让 AI 生成 AI 调度系统”的元提示词（Meta-Prompt）。

这里为你准备了一套“三连发”提示词，你可以直接复制到 Claude Code 或你的对话框中，分步骤让它帮你生成这个编排系统的核心产物。

🎯 第一步：生成双子图的数据结构（核心蓝图）
目的：让大模型把你的 task.md 翻译成既能渲染左侧进度，又能驱动右侧逻辑的 JSON 数据。

复制以下提示词：

你现在是一个资深的 AI Agent 编排架构师。请根据我提供的 task.md，设计一个 Twin Graph（双子图） 的数据结构。

设计需求：

Task Graph（左侧业务视图）：按 Phase 和 Module 分组，包含任务的 id、name、status（TODO, IN_PROGRESS, DONE）。

Logic Graph（右侧控制流视图）：这是底层的状态机，必须包含以下节点类型：

PASSNODE（开始/结束/流转节点）

VERIFYNODE（输入规格校验）

GATESNODE（质量门控，如 Lint/Test）

DECISIONNODE（条件分流，如判断 PASS 还是 FAIL）

RESTORENODE（回滚节点，如果 QA 不通过，触发 git reset 或重构）

连线规则（Edges）：节点之间用 logic 连线连接，支持条件分支（如 condition: "PASS" 或 "FAIL"）。

输出要求：
请输出一份标准的 JSON，包含 nodes 和 edges 两个数组。每个 node 必须包含 id, type, label, phase。在业务任务节点中，必须通过 linked_logic_node 属性，关联到右侧对应的控制流节点上。

🎯 第二步：生成可视化渲染代码（让它看起来像老师的界面）
目的：拿到上面的 JSON 后，让大模型直接写前端代码，帮你画出这个图。

复制以下提示词：

基于上一步生成的 Twin Graph JSON 数据，请帮我用 React Flow（或 Mermaid.js）生成一个前端可视化界面的代码。

界面要求：

左侧是一个折叠面板（Accordion），展示 Task Graph 的 Phase 和任务列表，带进度条。

右侧是一个画布，渲染 Logic Graph。

不同节点类型用不同颜色区分（如 GATESNODE 用绿色，RESTORENODE 用红色，DECISIONNODE 用黄色）。

连线必须是带动画的虚线（对应老师图里的 logic 虚线）。

如果可能，请把左侧点击某个 Task，右侧高亮显示其对应控制流节点的交互逻辑也写出来。

🎯 第三步：生成底层 Controller 执行器代码（让图真正跑起来）
目的：光有图没用，你需要大模型帮你写那个“包工头”代码，让它能读懂这套图，并指挥底层 Agent 干活。

复制以下提示词：

现在，请为上述的 Twin Graph 写一个 Python 版本的 Controller（控制器） 执行逻辑。

Controller 职责：

读取 JSON 数据，构建基于 deps 的 DAG（有向无环图）。

轮询执行 Task Graph 中的任务，如果当前 Task 的依赖都已完成，则将其交给 AgentRunner 执行。

任务执行时，必须走对应的 Logic Graph 流程。例如：

遇到 GATESNODE 时，调用测试工具跑 e2e。

遇到 DECISIONNODE 时，判断探针结果。如果失败，路由到 RESTORENODE。

进入 RESTORENODE 时，执行 git reset --hard 并清空本地代码，将 Task 状态打回 TODO。

设置最大重试上限（比如 3 次），防止死循环。

每完成一步，实时更新内存中的 JSON 状态，以便前端刷新。

💡 你需要注意的落地细节（避坑指南）
别让大模型一次性全写：大模型写几百行状态机代码容易断片。一定要按照上面的三步走：先设计 JSON 结构，再画图，最后写核心的 Controller。

老师的图是怎么生成的？ 老师的界面大概率是用 React Flow 或类似的开源库（如 X6）写的。你可以直接让 Claude 给你写基于 React Flow 的代码，那几张图的效果它都能复刻出来。

核心不在于“画图”，在于“数据驱动”：不要花太多时间在 CSS 样式调整上。你只要确保大模型生成的 JSON 能准确地表达状态、依赖和门控规则，你的系统就已经成功了 80%。

-------------------

40. flow设计（2）
之所以在图里找不到“Agent 在哪”，是因为你老师设计的这套 UI 极其高级，他把“人（Agent）”和“事（任务/节点）”进行了严格的解耦。

在初级系统里，大家会把节点命名为 CoderAgent、ReviewerAgent。但在你老师的图里，你看到的是 GATESNODE、DECISIONNODE、JQA Audit、RESTORE (DEV)。这些方块代表的不是 Agent 本体，而是“工作岗位（动作/状态）”。

我们可以用“工厂流水线”来打个比方：图上的方块是“加工站”，而 Agent 是“隐形的工人”。只有流水线运转到那个加工站时，工人（Agent）才会被唤醒去干活。

我来教你怎么从这张图里“揪出”背后的多 Agent 团队：

1. 找括号里的“接头暗号”
你看图2里面，有几个方块的名字非常有讲究：

RESTORE (DEV)：回到开发状态。当流程走到这个红色方块时，系统在后台会唤醒一个 Coder / Fixer Agent 去重写代码。

JQA Audit (Junior QA Audit)：初级质量审计。走到这里，后台会唤醒一个 Junior-QA Agent（你可能在之前“Change Team Configuration”的截图里见过它，挂载的是豆包模型）。

SQA Review (Senior QA Review)：高级质量复查。走到这里，后台会唤醒那个挂载了更强模型的 Senior-QA Agent 去深度审查逻辑。

2. 看 QA 节点的“梯队”
看图2中间部分的走势：

先走 Pre-Q
A Selfcheck
（这可能是 Coder Agent 写完代码后触发的自带 Linter 检查）。

不行就进入 
JQA Audit
（初级 Agent 探针测试）。

再不行进入 SQA Review（高级 Agent 基于 Rubric 的代码审查）。

这就是最典型的多 Agent 协作体系（Ensemble Reviewing）。它们不在一起聊天，而是像接力赛一样，在不同的节点交替上场。

3. 看左侧的“任务树”（并行协作的实锤）
看第一张图的左侧任务面板，在 Phase 2 里：

Task 2.1.1: 定义 TaskNode 数据结构 是 Completed（已完成）。

Task 2.1
.2: 定义 TaskGraph 数据结构
 也是 
Completed
。

同时，右边还有好几个任务在跑。

为什么能跑这么快？因为系统在底层同时派出了多个不同的 
Coder Agent
 在各自的分支上并行写代码。如果是单 Agent，它只能一行一行串行着写。左侧面板上密密麻麻的并发任务，就是多 Agent 存在的最大铁证。

4. 看图上的“流转路线”（为什么把 Agent 藏起来？）
仔细看图2的 PASS 和 FAIL 的线。

如果让 JQA Agent 直接去和 
SQA Agent
 聊天，系统就乱了。

老师的设计是：JQA Agent 干完活，把结论变成一个状态（PASS 或 FAIL），交给 DECISIONN
ODE
（中央控制器）。

控制器看到 FAIL，就把任务打回给 RESTORE (DEV) 节点，唤醒 Fixer Agent 重新重构。

为什么老师不把方块直接命名为 Agent？
因为这是工业级编排的最优解。一个 GATESNODE（测试关卡），既可以是 Tester Agent 1 来跑，也可以是 Tester Agent 2 来跑，甚至可以直接是一段纯 Python 代码去跑（探针）。节点是固定的流程规则，而 Agent 是随时可以被替换的算力资源。

💡 总结：怎么在你的代码里对应起来？
如果你要写代码实现这张图，你的 Controller（控制器）代码大概是这么个逻辑：

python
def execute_node(node_name):
    if node_name == "JQA Audit":
        # 唤醒初级 QA Agent
        result = JuniorQAAgent.run(task) 
        return "PASS" if result.ok else "FAIL"
        
    elif node_name == "SQA Review":
        # 唤醒高级 QA Agent
        result = SeniorQAAgent.run(task)
        return "PASS" if result.ok else "FAIL"

    elif node_name == "RESTORE (DEV)":
        # 唤醒开发 Agent 重构
        CoderAgent.fix(task, error_log)
        git_reset_hard()
        return "RESTORED"
所以你明白了吗？这张图表面上是冷冰冰的“逻辑流程图”，但当它跑起来的时候，每一个节点背后都坐着一个特定的 AI 员工。这就是多 Agent 协作的最高境界：大象无形，Agent 隐藏在流程节点的背后，按需出场，打完就撤。

-------------------

41. 一个高级的 Agent 编排系统，绝对不能把“流程”和“模型”写死在一起。

Twin Graph 管流程（定规矩）。

Team Configuration 管资源（配大脑）。

以后你在写自己的系统时，一定要设计一个类似这样的“团队配置面板”。哪怕一开始没有可视化界面，你也应该在数据库或配置文件里，用一个 JSON 把这些 Agent（角色、模型、Prompt、可用工具）定义清楚，让底层引擎可以动态调用它们。

-------------------

42. 构建Agent的“三件套”（Skills、Tools、MCP）。
关系可以用一个比喻来理解：Tools是“手”，Skills是“操作手册/菜谱”，MCP是“万能插座”。

🔧 Tools：Agent的“手和脚”
Tools是Agent能实际执行动作的单元，是与外部世界交互的手段。它可以是任何东西：读写文件、运行Shell命令、调用API、查询数据库等。你之前跑的Claude Code能执行 Bash 命令、读写文件，就是因为它配备了这些Tools。

📖 Skills：Agent的“专业操作手册”
这是三者中最容易被误解的。Skills不是一个新的工具，而是一套“如何组合使用现有Tools来解决特定问题”的程序性知识。

它的形态：通常是一个包含 SKILL.md 文件的文件夹，里面用自然语言写明特定任务的流程、步骤、判断标准和风险边界。

举个例子：一个“代码审查”Skill，会明确规定：先运行哪些Lint工具（Tool），然后按什么标准检查代码逻辑，最后如何格式化工单反馈。它教会Agent的是一套“打法”，而不是给它一把新“武器”。

价值：它把散乱的、一次性的提示词（Prompt），沉淀为可复用、可维护的“标准作业程序（SOP）”，让Agent的表现更稳定、更专业。

🔌 MCP：Agent与工具生态的“万能接口”
MCP（Model Context Protocol，模型上下文协议）是一套标准化通信协议，它解决了“工具太多、接口太乱”的问题。

它解决的问题：如果没有MCP，你写的 get_weather 工具，可能要为ChatGPT、Claude等不同模型分别适配一次。有了MCP，你只需把工具包装成一个标准的 MCP Server，任何支持MCP的 Client（Agent或IDE）都能“即插即用”地发现并调用它。

它的角色：MCP是基础设施层的“工具总线”。它不关心工具具体是什么，只负责用统一的方式把它们暴露给需要它们的Agent。

-------------------

43. 各模块功能开发顺序怎样好
  
-------------------

44. 需要有自动化测试

-------------------

45. 有一份术语表，这份术语表是我在和agent不断沟通过程中约定下来的，让代码、前端、数据库说同一种话

-------------------

46. 好的代码库，就是容易改的代码库，改一个地方，不太容易把别的东西弄坏

-------------------

47. 模块内部的实现基本应对测试隐藏起来，测试看不到模块里面的东西，这样就只通过一个很窄的入口来测它。这样就可以改模块内的任何东西而不用改测试

-------------------

48. 深模块，让系统易于导航，修改，同时便与测试，接口是模块对外公开的API,能精细控制、施加自己的品味去设计
这样能有3个好处：
第一，代码库会变得更容易导航
第二，减少管理代码库的认知负担
第三，我知道我在重复自己？

-------------------

49. 智能体约束控制文档  部分文档已经在之前讨论过，这里做再次强调，重复显示
A 档 · 必选内核（7 份，缺一份约束就漏一环）
#	文档（建议名）	作用	可借鉴的关键机制
A1	CONSTRAINTS.md<br>常驻红线卡	每次会话启动即注入的极短禁令集，防技术栈漂移与底线越界	全篇 ≤10 条、编号、每条都是可判定的事实句（不写形容词）；写入示例：写权限隔离、禁止空壳 Mock、进程树零残留
A2	DECISIONS.md<br>决策账本（ADR）	只追加的架构决策记录，防智能体反复重新发明已否决方案	每条固定三段：决策 / 背景 / 放弃方案。「放弃方案」是核心——没有它，下一轮对话必然重提旧案
A3	CONTEXT.md<br>架构活地图	给智能体一份「模块 → 文件路径」索引，替代它到处 grep	只存指针、绝不存代码副本；双份真相必然漂移。全篇控制在 30 行内
A4	AGENTS.md（分形）<br>上下文路由器	在每层目录就近下发该层规则，越靠近代码越具体	根文件最短（≤30 行）只放门禁命令 + 铁律 + 内链；细节下推到 refs/ 专题文档，长规则不占常驻上下文
A5	规格件模板规范<br>（本仓 spec-artifacts.md）	定义全部文档的类型、字段、状态与拆分规则	8 字段 frontmatter + status 六态（draft/in_review/approved/frozen/stale/archived）+ depends_on: id@version；缺项或非法枚举直接拒写（写入层校验，非提示词提醒）
A6	tasks.md<br>任务清单 / 机器可读 DAG	把任务拆解成可被程序消费的执行图	每行 20–35 字 + 行内 HTML 注释承载元数据：<!-- id:1.1 deps:1.0 scope:src/x.ts req:REQ-01 cp:cp-1.1 -->；文件域、依赖、需求号全部锁死在文本里
A7	test.md<br>黑盒验收计划	验收标准与执行者分离，防「自己出题自己打分」	只写 deploy_cmd + probe_cmd + 可观察断言；对编码执行者物理只读，越权直接 POLICY_DENIED

B 档 · 推荐增强（5 份，构成完整变更包）
#	文档（建议名）	作用	可借鉴的关键机制
B1	proposal.md 变更提案	冻结「为什么做」与「本期不做什么」	四段固定：Why / What Changes / Capabilities / Non-Goals；Non-Goals 是范围蔓延的闸门
B2	prd.md 需求规格	把口语需求编译成可验证条款	EARS 句式强制 REQ-ID + MUST/SHALL + 可测量阈值；每个需求至少一条 GIVEN/WHEN/THEN 场景，正常/异常路径都要覆盖
B3	design.md 技术设计	记录方案选型过程而非只记结论	备选方案与淘汰理由、PoC 评分、回滚计划；T2/T3 级变更才要求，避免小改动被流程压死
B4	evidence.md 证据回执	用可复现的命令输出替代「我改好了」	只认退出码、SHA、截图路径、探针结果；机器签发（signed_by: deterministic-e2e-verifier），禁止模型主观打分
B5	HANDOFF.md 交接单	直接补「智能体没有记忆」这个洞	系统自动维护的压缩上下文 + 未决项 + 下一步；记忆不写在模型里，写在磁盘上

-------------------

