# E · 执行层

> 状态：**已定稿（2026-12-11）**；E1–E9 → D-023 ~ D-036；增量收口 E10–E14 → D-037 ~ D-041；独立 spec：[spec-execution.md](spec-execution.md)（B+E 合并视图仍见 [spec-runtime.md](spec-runtime.md)）
> 上游：[B-runtime.md](B-runtime.md)（载体）｜ 同层：[D-orchestrator.md](D-orchestrator.md)（派什么活）

## 0. 本域要回答的问题

1. v1 到底有哪几个角色？
2. agent 怎么跑起来：自研 runner，还是把 DSH / Claude Code / pi 当执行器？
3. 每个角色挂什么 tool / skill / mcp，配在哪，怎么版本化？
4. 发给 agent 的上下文怎么打包（给多少、什么格式）？
5. 输出怎么保证是结构化的（不能是"我改好了"）？

## 1. 素材

### 角色体系 — L13-15
Review / Test / Dev / QA / PM / Coder / Planner / Fix 等角色，来源于真实软件开发流程的岗位划分。每个角色 / 节点支持接入不同模型。

### 坐标 TEAM — L103-109
谁来做：DEV、Junior-QA、Senior-QA。不同角色绑不同模型以省成本——初级用便宜模型跑探针，高级用强模型做 Rubric 审查。

### 三件套 — L804-826
- **Tools = 手脚**：读写文件、跑 shell、调 API、查库，是能实际执行动作的单元。
- **Skills = 操作手册 / 菜谱**：一套"如何组合现有 tool 解决特定问题"的程序性知识，形态是含 `SKILL.md` 的文件夹，写明流程、步骤、判断标准、风险边界。价值：把一次性 prompt 沉淀成可复用、可维护的 SOP。
- **MCP = 万能插座 / 工具总线**：把工具包成标准 server，任何支持 MCP 的 client 即插即用，解决 N 个模型 × M 个工具的适配爆炸。
- 关系一句话：Skills 教打法，Tools 是武器，MCP 是接口标准化。

### 每角色不同装备 — L334-336
为每个 agent / role 搭配不同的 tool、skill、mcp，加强专业性和能力。

### 多模型 / MCP 接入 — L111-113、L546-548
tools 的封装、mcp 服务、接入不同模型。
**harness 选型 → 已上调 B 域，改名 B0**（L546-548）：本域不再回答这个问题。E 域只负责"载体定了之后，里面放哪些角色、每个角色挂什么装备、吐什么格式"。

### 坐标 CATEGORY — L103-109
属于什么领域：决定给它挂什么知识库、给什么权限。本域的装备表按 category 分组，而不是按角色名硬编码。

### 专业化分工的本质 — L550-552
用专业化分工解决单点瓶颈：每个智能体只负责一个明确领域，有专属提示词和工具集，从而在各自领域内更强更准。

### agent 与节点的映射 — L704-792
`JQA Audit` → Junior-QA｜`SQA Review` → Senior-QA｜`RESTORE (DEV)` → Coder / Fixer。本域负责这些角色的定义、装备、模型绑定；节点归 D。
> **已被 D-030 / A12 修正**：`JQA Audit` 是工具节点名，不是角色；`Junior-QA` / `Senior-QA` 只是岗位别名，v1 角色固定 7 个。`SQA Review` 由 `reviewer` 承担，`RESTORE (DEV)` 对应 `rework` / `fixer`。

### 上下文打包的接收端 — L462-482
Fixer 收到三样：原始任务、代码 diff、错误证据。这是"最小充分输入"的样板，其他角色都要照此定义自己该收到什么。

### 结构化输出 — L33-101、L462-482
changelog 不许模型手写，必须由代码从 git diff 生成（L94-101）。推论：**agent 的输出应该是"声明 + 客观产物"，不是自述**。Reviewer 输出 `{status, evidence}` 这样的结构化对象（L468）。

## 2. 未决（grill 议程）

| # | 问题 | 结论 |
|---|---|---|
| ~~E1~~ | ~~v1 角色最小集~~ → **D-023（七角色）、D-030（探针岗位不建角色）** | 7 套 prompt；探针归工具节点 |
| ~~E2~~ | ~~执行器选型~~ → **已上调 B 域 D-008（按是否写文件切分）** | — |
| ~~E3~~ | ~~输入包格式与字段~~ → **D-036（声明式切片 + 代码拼装）、D-032（返工复用同一机制）** | 切片清单即接口 |
| ~~E4~~ | ~~输出契约~~ → **D-026（信封 + 载荷）、D-027（status 由编排器派生）** | 校验失败即失败 |
| ~~E5~~ | ~~模型路由配在哪、粒度~~ → **D-024（role.yaml）、D-028（角色级 + 票覆盖，节点不带模型）** | F 不做节点级模型面板 |
| ~~E6~~ | ~~tool / skill / mcp 挂载与权限~~ → **D-025（能力清单）、D-029（只落地 tools + skills）、D-034（一角色一执行器）** | 无 MCP、无容器 |
| ~~E7~~ | ~~沙箱与隔离~~ → **D-017（cwd + `allowed_files` + 事后 diff，不做容器）** | 与 B4 合并 |
| ~~E8~~ | ~~prompt 放哪、怎么版本化~~ → **D-024（一角色一目录）、D-015（run 启动时配置快照）** | git 即版本 |
| ~~E9~~ | ~~长任务中断与续跑~~ → **D-033（不支持票内 HITL，只在票边界介入）** | 与 D8 的闸门位置解耦 |

### 增量收口（2026-12-11）

| # | 问题 | 结论 |
|---|---|---|
| E10 | 执行器解析：票型 vs 角色 | **D-037**（票型定类别，role.yaml 只声明默认） |
| E11 | `test.md` 可见范围 / 测试代码票 | **D-038**（测试代码票才注入 `test_cases`） |
| E12 | 文档票输出形态 | **D-039**（仍返回统一信封，`files_modified` 必空） |
| E13 | 强模型审查 / 角色变体 | **D-040**（不引入变体，Reviewer 即 SQA） |
| E14 | `role.yaml` 总表 + 切片词表 | **D-041**（一张总表，八名切片封闭词表） |

## 3. 已定要点（权威在 DECISIONS.md）

- 角色 = 7 个，代码名小写：`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer`；探针类岗位是工具节点，不建角色；不引入角色变体。（D-023、D-030、D-040）
- 角色 = 一个目录：`role.yaml` + `prompt.md` + `output.schema.json`；模型按 `票 > 角色` 解析，图节点不带模型。（D-024、D-028）
- 票型（`coding` / `test-code` / `doc` / `discussion`）决定执行器类别；`role.yaml.executor` 只声明默认并与票型校验；票级覆盖只换同类 `harness`。（D-037）
- 权限 = 能力词表，由 adapter 映射；v1 只有 tools + skills，不接 MCP；`role.yaml` 未知字段 / 未知枚举启动即拒绝。（D-025、D-029、D-041）
- 输入包 = 声明式切片段 + 代码拼装；返工只是 `mode: rework`，不另立格式；八名切片段封闭词表。（D-036、D-032、D-041）
- 编码票分普通 / 测试代码；`test_cases` 只注入测试代码票；`allowed_files` 收进 `ticket` 强制注入。（D-038、D-041）
- 输出 = 统一信封 + 角色载荷；文档票 `files_modified` 必空；`payload` 是唯一落盘内容；`status` 由编排器派生，agent 自述只进日志。（D-026、D-027、D-039）
- 测试代码归 Coder 的编码票；Tester 只出 `test.md`。（D-034、D-038）
- 不支持票内挂起；HITL 只在票边界。（D-033）
- 讨论 = PM / Architect / Planner 固定视角，结构化发言，规则终止，`open_questions` 兜底。（D-035）
- `role.yaml` 一张总表，未知字段 / 未知枚举 / 未知切片 / 未知 skill 启动即拒绝。（D-041）

## 4. 收尾清单

- [x] E1–E9 → [DECISIONS.md](DECISIONS.md)（D-023 ~ D-036；Q-15 结案）
- [x] 新术语（能力清单 / 信封 / 载荷 / 自述 / 输入切片 / 发言 / 未决项 / 派生状态 / 讨论记录）→ [glossary.md](glossary.md)（G-36 ~ G-44，状态待确认；其中 G-36 / G-40 已由 G-47 / G-46 取代）
- [x] 产出 [spec-runtime.md](spec-runtime.md)（B + E 合并的运行时 spec）
- [x] 增量收口 E10–E14 → [DECISIONS.md](DECISIONS.md)（D-037 ~ D-041）
- [x] 新术语（票型 / 切片段 / 能力词表 / 测试代码票）→ [glossary.md](glossary.md)（G-45 ~ G-48，状态待确认）
- [x] 产出 [spec-execution.md](spec-execution.md)（E 域独立 spec）
