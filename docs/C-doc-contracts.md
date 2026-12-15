# C · 文档契约层

> 状态：C 域已定稿（2026-12-11）｜ 契约以 [spec-doc-contracts.md](spec-doc-contracts.md) 为准；本文件只记录域范围与 17 条对账的落点
> 上游：[A-scope.md](A-scope.md) 的 A5 ｜ 依据：`DECISIONS.md` D-060 ~ D-069
> **适用范围（重要）**：运行层产物在 `runs/<run-id>/artifacts/`；开发层规矩文件在 `docs/`。两层物理隔离，任何提及一律写全路径。

## 0. 一句话

这些契约文件（8 份流水线产物 + `discussion.md`，共 9 类）不是文档，是 agent 之间的结构化契约：谁写、谁读、什么字段、什么状态。**格式不对就直接打回**，不靠模型自觉。

## 1. 素材（每份文档的原文定义）

### proposal.md — L282-302
四段固定：
- Context：现状、痛点、触发来源。
- Proposed Solution：核心举措 + 备选方案（以及为什么暂不采用）。
- ROI：预期收益、成本预估（多少个 Task 节点、多少 token）、风险评估。
- Decision Request：~~人类或审批 Agent 的闸门——批准才允许生成后续 `require.md` 和 `design.md`。~~ **已被 D-060 取代**：改为「决策依据」，不设审批闸门；`require.md` 统一为 `requirement.md`（D-062）。
何时需要（L318）：~~人给 AI 派活 → 不需要；AI 主动提建议、或要留 HITL 闸门 → 必须有。~~ **已被 D-051 / D-054 / D-060 取代**：每次 run 都产出，人派活也不跳过，无审批闸门。

### requirement.md — L180-201
> **命名（D-062）**：唯一合法写法是 `requirement.md` / `requirement`；`require.md` / `require` 是废弃写法，任何模板与引用不得再使用。
解决 Why & What，并划边界：背景与目标 ｜ 核心用户故事（REQ-01…）｜ Out of Scope（明确不做）｜ 验收标准（AC-1…，可测量）。

### spec.md — L203-221
解决 What precisely，是测试的"唯一真理"：
- 接口定义：Endpoint + Request 字段表（字段名 / 类型 / 必填 / 描述）+ Response 示例。
- 业务状态机与规则：状态流转（如 INIT → ALLOCATED → FULL → RELEASED）。
- 边界条件：越界必须给明确错误码与错误体（例：`pool_size_mb < 512` → 400 + `{"error": "Invalid pool size"}`）。

### design.md — L223-243
解决 How：架构总览 ｜ 模块划分与依赖（写清依赖的具体库）｜ 核心数据结构定义。**必须分章节**，因为 task.md 要按节精准引用（`design-section`）。章节标题必须带稳定编号（`## 1.2 ...`），否则锚点不唯一、写入层拒写（W4）。

### task.md — L245-280
三个作用：翻译器（把非结构化 design 翻成机器颗粒度）｜ 拓扑图（deps 表达 DAG，防死锁、定并发）｜ 微上下文绑定（design-section + test-cases 当插槽，只喂需要的部分）。
> **已被 D-042 取代**：解析 `task.md` 产出**任务项**；编排器再按剧本展开成票链。禁止再写“解析 `task.md` 产出票”。
行内元数据格式（v1，扩展自原文）：
`<!-- id: T2.1; kind: coding; deps: T1.2; design-section: 1.2; test-cases: TC-Ch-01; allowed-files: src/memory.py,tests/test_memory.py; retry-limit: 3; scope: memory -->`
结构：`## Phase <phase>` 分组 + 静态 `- [ ]` 清单；**不写 `[x]`、运行时不回写**（D-018、D-065）。`phase` 从标题派生，不重复写进元数据；`allowed-files` 对 `coding` / `test-code` 必填且非空（D-045）。

### test.md — L115-154
每条 TC 的字段：关联需求 ｜ 前置条件 ｜ 输入参数 ｜ 预期行为（可观察断言）｜ 执行动作（真实命令）。任务 → TC 的映射由 `task.md` 的 `test-cases` 元数据承担（D-049）。
**消费方式（关键）**：编排器不把整份 test.md 丢给 Tester，而是按 task 里的 `test-cases:` 精准抽出那一段下发。
> **已被 D-038 取代**：`coding` 任务项的 Coder **不拿到** `test.md`（权限矩阵为 `none`）；`test-code` 任务项的 Coder 拿到**只读**输入。禁止笼统写“编码执行者不可见”。
**时序与稳定性（D-049）**：`test.md` 必须先于 `task.md` 产出稳定 TC ID；TC ID 一经生成不得重编号。每条 TC 的 `deploy_cmd` / `probe_cmd` 必须是真实可执行命令（D-034）。
定位：它是"人类语言的需求 → 机器可执行的验证"的最后一块拼图，有了它系统才有自我纠错能力。

### review.md — L156-178
> **落盘路径（D-063）**：`runs/<run-id>/artifacts/review/<task-id>.md`，每个任务项一份；结论枚举固定为 `PASSED` / `NOT_CONFIRMED`。
- 宏观结论：审查目标 + 最终结论（`NOT_CONFIRMED` / PASSED）+ 评分。
- Rubric 分项：逻辑与边界、安全等，每项 `PASSED` / `FAILED` + 发现的问题 + **证据（指到行号）**。
- 修复建议：给出可直接执行的修改。
硬要求：证据必须指到行，例："第 45 行 `self.data = [None] * self.size` 缺乏前置拦截逻辑"。不接受"我改好了"。

### changelog.ndjson + CHANGELOG.md — 双层 — L33-101
> **格式（D-068）**：`changelog.ndjson` 是唯一真源，一行一条 JSON、只追加、仅代码写；`CHANGELOG.md` 是 run 封存时由代码从 ndjson 汇总生成的只读派生物。**不存在 Summary Agent**；七角色里没有、也不许有。
- **给人看**：`CHANGELOG.md`，`## [<run-id>]` + Added / Changed / Fixed / Removed。~~由 Summary Agent 浓缩~~ **已被 D-068 取代**：由代码从 ndjson 汇总，禁止手写。
- **给机器看**：每条挂 Task ID、Agent 名、Status（`SUCCESS` / `FAILED` / `FIXED` / `ROLLBACK` / `HUMAN_ACCEPT`）、Files Modified（`created` / `modified` / `deleted`）、Reason（引用 design 第几节、或哪个 TC 报错）、Commit Hash、Review Evidence。字段以 `spec-doc-contracts.md` §3.9 为准。
- 铁律（L94-101）：**绝不能靠大模型手写**。由编排器在 git commit 后自动 `git diff` 提取文件、带上当前 Task ID 与 Agent 名，用纯代码拼装追加。
- 作用：给下一个 agent 当上下文（省 token），并让后人知道"踩了什么坑、为什么这么改"。

### 开发层规矩文件（v1 四份）— L320-322、L858-876
> **已被 D-067 取代**：v1 只保留四份开发层规矩文件：`docs/AGENTS.md`、`docs/CONSTRAINTS.md`、`docs/DECISIONS.md`、`docs/CONTEXT.md`，全大写、人写。A1–A7 / B1–B5 的其余被推迟内容（含 A4 分形路由、A5 规格件模板规范、B4 `evidence.md`、B5 `HANDOFF.md` 等）已在 v2 补齐至 [spec-artifacts.md](spec-artifacts.md)（D-105），不再全量合并进 `AGENTS.md`。
- `AGENTS.md`：门禁命令 + 铁律 + 内链；根文件 ≤30 行，细节下推 `refs/`。
- `CONSTRAINTS.md`：≤10 条编号红线，每条可判定。
- `DECISIONS.md`：每条 ADR 三段（决策 / 背景 / 放弃方案）。
- `CONTEXT.md`：模块 → 路径指针，≤30 行。
> **A5 的六态不再进入 v1**：文档状态只留 `draft` / `approved` / `frozen`（D-061）；`depends_on` 的版本语义见 D-069。

### 闭环 — L304-318
proposal（为什么做、值不值得）→ requirement（做哪些、不做什么）→ spec（接口 / 字段 / 边界 / 异常）→ **{design（架构 / 数据结构）, test（怎么验证）} 并行** → task（谁先谁后、依赖谁；同时引用 design 与 test）→ review（有没有坑）→ changelog（干了什么、改了哪些文件）。
> **已被 D-049 取代**：~~design → task → test~~ 已废弃；否则 `task.md` 引用的 TC 尚未存在。`test.md` 必须先于 `task.md` 产出稳定 TC ID。

## 2. 对账结论（C1–C7 与 M1–M17 落点）

C1–C7 全部结案：

| 旧编号 | 原问题 | 落点 |
|---|---|---|
| C1 | 产物放哪、子布局 | D-063：`artifacts/` 平铺 + `review/<task-id>.md` |
| C2 | 六态与谁能改 | D-061：三态 `draft/approved/frozen`，仅编排器 |
| C3 | 版本语义 | D-069：内容哈希前 8 位，三处同一算法 |
| C4 | changelog 机器版格式 | D-068：`changelog.ndjson` 真源 + `CHANGELOG.md` 派生 |
| C5 | 文档语言 | 字段名英文 + 内容中文；枚举值英文小写；见 `spec-doc-contracts.md` 全表 |
| C6 | `test.md` 物理权限 | D-038 + 权限矩阵：`coding` = `none`；`test-code` = `read`；靠 cwd 隔离与不注入路径实现 |
| C7 | 缺什么拒写 | `spec-doc-contracts.md` §6 W1–W4 |

M1–M17 全部落点：

| 编号 | 处置 | 落点 |
|---|---|---|
| M1 | proposal 每次产出、无审批闸门；`Decision Request` → `决策依据` | D-060；`spec-doc-contracts.md` §3.1 |
| M2 | 统一 `requirement.md`，`require` 废弃 | D-062；§3.2 |
| M3 | 删除 `Summary Agent`；changelog 仅代码生成 | D-041 / D-068；§3.9–§3.10 |
| M4 | 文档三态 `draft/approved/frozen`，仅编排器改 | D-061；§4 |
| M5 | 顺序 `spec → {design, test} → task` | D-049；§8 |
| M6 | `artifacts/` 平铺九类 + `review/` 子目录 | D-063；§1 |
| M7 | 不引入 `outbox/`；结果落 `logs/<ticket-id>/result.json` | D-064 |
| M8 | `task.md` 静态清单，不写 `[x]` | D-065；§3.5 |
| M9 | `coding` 不注入 `test.md`；`test-code` 只读注入 | D-038；§5 |
| M10 | 解析 `task.md` 产出任务项，不产出票 | D-042；§3.5 |
| M11 | `discussion.md` 为第 9 份契约，必须含 `open_questions` | D-066；§3.8 |
| M12 | 删除 A1–A7 / B1–B5 全量合并；v1 只留四份规矩文件 | D-067；§9 |
| M13/M14 | 开发层四份全大写、运行层产物全小写；`tasks.md` ≠ `task.md` | D-067；§0、§9 |
| M15 | “只返回 payload” 标为已被 D-039 取代 | D-039；`spec-runtime.md` 4.11 已标注 |
| M16 | changelog 双文件 | D-068；§3.9–§3.10 |
| M17 | 版本 = 内容哈希前 8 位 | D-069；§8 |

## 3. 收尾（本域产出物）

已产出 [spec-doc-contracts.md](spec-doc-contracts.md)，包含：

1. 每份文件字段表（字段名 / 类型 / 必填 / 枚举 / 谁写 / 谁读）：§2–§3、§9。
2. 文档三态状态机（谁能从哪个状态改到哪个状态）：§4。
3. 权限矩阵（角色 × 文件 × read/write/none；`test.md` 对 `coding` = `none`）：§5。
4. 写入层校验 W1–W4（缺什么拒写、非法枚举拒写、未知字段拒写、锚点不存在拒写）：§6。
5. 可脚本检查清单（`check-schema` / `check-vocab` / `check-refs`）：§7。

本文件不再重复字段细节，只保留素材与落点。

## 4. 收口校验

- [x] `spec-doc-contracts.md` 五样齐全：字段表、状态机、权限矩阵、W1–W4、check-schema / check-vocab / check-refs。
- [x] `DECISIONS.md` 追加 D-060 ~ D-069，每条带放弃方案。
- [x] M3 / M5 / M9 / M10 / M12 / M15 在对应文件有“已被 D-0xx 取代”标注。
- [x] `glossary.md` 新增 G-60 ~ G-65（内容哈希版本、文档三态、产物布局、changelog 双文件、决策依据、任务项元数据行）。
- [x] `README.md` 与 `C-doc-contracts.md` 索引同步；17 条全部有落点。
