# spec · 规矩文件与制品治理规范（v2，A1–A7 / B1–B5）

> 状态：v2 定稿（2026-12-15）｜ 依据：`DECISIONS.md` D-005 / D-038 / D-045 / D-049 / D-060 ~ D-069 / D-105 ~ D-106
> 术语依据：[glossary.md](glossary.md) `G-19`、`G-20`、`G-21`、`G-49`、`G-50`、`G-61`、`G-62`、`G-67`、`G-82` ~ `G-86`
> 与 [spec-doc-contracts.md](spec-doc-contracts.md) 的关系：`spec-doc-contracts.md` §1–§8 仍是**运行层 9 类契约产物**的唯一契约；本文件承接原案 A5（`spec-artifacts.md`），盘点并补齐被推迟的 A1–A7 / B1–B5 规矩文件（`G-82`）模板、命名、校验、引用与 `[rules]`（`G-83`）按项目选择性启用机制，不重复定义运行层字段，不静默改变旧 run 契约。

## 1. 被推迟条目盘点与取舍说明

### 1.1 背景与决策口径勘误

- `D-005`（2026-12-11）原定 v1 只保留五份规矩文件，其余 A1–A7 / B1–B5 内容留 v2。
- `D-067`（2026-12-11）取代 `D-005` 的混层清单，明确拆分为：**开发层 `docs/` 四份全大写规矩文件**（`AGENTS.md`、`CONSTRAINTS.md`、`DECISIONS.md`、`CONTEXT.md`）与**运行层 `runs/<run-id>/artifacts/` 九类全小写契约产物**（`CHANGELOG.md` 为唯一全大写例外）；同时明确开发层 `TASKS.md`（复数）≠ 运行层 `task.md`（单数）。
- `D-060`–`D-069` 完成运行层 C 域契约收口（`D-061` 裁去六态中的 `in_review`/`stale`/`archived`，`D-062` 统一 `requirement.md` 废弃 `require.md`，`D-065` 规定运行层 `task.md` 不写 `[x]`）。注：账本中 `D-070` 实际是 `state.json`/`events.jsonl` 的 `seq` 对齐（属 F/B/D 域），规矩文件与文档契约决策以 `D-005`、`D-060`–`D-069` 为准。

### 1.2 A1–A7 / B1–B5 全量盘点与处置总表（共 12 份）

素材来源：[`_source/design.snapshot-2026-12-11.md`](_source/design.snapshot-2026-12-11.md) 第 49 条（L858–L876）。

| 编号 | 原案文件 | 规矩键（`[rules]`） | 层级与启用状态 | v1 现状与已承接部分 | v2 补齐边界与取舍说明 |
|---|---|---|---|---|---|
| **A1** | `CONSTRAINTS.md`（常驻红线卡） | `constraints` | 开发层 · v1 默认（[CONSTRAINTS.md](CONSTRAINTS.md)） | `D-067` / `spec-doc-contracts.md` §9 已纳入 v1；仓库根 `CLAUDE.md` 承担等价铁律，但 `/docs/CONSTRAINTS.md` 此前缺失 | 补齐 `/docs/CONSTRAINTS.md`、模板与机器校验（≤10 条编号、可判定事实句、禁止形容词） |
| **A2** | `DECISIONS.md`（ADR 账本） | `decisions` | 开发层 · v1 默认（[DECISIONS.md](DECISIONS.md)） | v1 已完整落地并持续追加（`D-001`–`D-106`），含三段结构与放弃方案 | 补齐模板与校验规则（每条必须含 `决策`/`背景`/`放弃方案`/`状态`，编号无重号缺号） |
| **A3** | `CONTEXT.md`（架构活地图） | `context` | 开发层 · v1 默认（[CONTEXT.md](CONTEXT.md)） | v1 已落地，存模块 → 路径 → 一句话职责 → 公开入口；曾讨论标 v2，后由 `D-067` 收归 v1 四份之一 | 补齐模板与校验（模块表 ≤30 行、仅指针不贴实现代码副本）；同步更新 `src/se/contracts/`、`src/se/roles/` 等实际路径 |
| **A4** | `AGENTS.md`（分形上下文路由器） | `agents`（根）/ `fractal_agents`（分形） | 根文件 v1 默认（[AGENTS.md](AGENTS.md)）；分形子目录 + `refs/` 为 **v2 可选**（`G-86`） | `D-067` 保留根文件 `/docs/AGENTS.md`（≤30 行 + 门禁 + 内链），此前仅根 `CLAUDE.md` 存在；分形目录覆盖与 `refs/` 下推推迟到 v2 | 补齐 `/docs/AGENTS.md`（≤30 行）与 `docs/refs/rule-files.md`；将子目录 `AGENTS.md` 与 `refs/` 指针校验纳入可选规则 `fractal_agents` |
| **A5** | `spec-artifacts.md`（规格件模板规范） | 本规范本身 | 开发层治理规范（全量覆盖 A1–A7 / B1–B5） | 原案 8 字段 frontmatter + `depends_on: id@version` + W1–W4 已在 `spec-doc-contracts.md` §2/§4/§6/§8 落为运行层契约；**六态**被 `D-061` 削减为三态（`draft`/`approved`/`frozen`） | **取舍**：绝不把已废弃的 `in_review`/`stale`/`archived` 回流进运行层 `doc_status`（`D-061`）；本规范统一提供规矩文件模板、命名、校验与 `[rules]` 按项目启用边界（`D-105`） |
| **A6** | `tasks.md`（开发层任务 DAG） | `tasks` | 开发层 · **v2 可选**（`TASKS.md`，复数） | 运行层已实现 `runs/<run-id>/artifacts/task.md`（单数，静态 `- [ ]`，9 键元数据，`doc_contracts.py`）；开发层本仓使用 `BACKLOG.json` + `PROGRESS.md` | **取舍**：按 `D-067` 严格分离 `TASKS.md` 与运行层 `task.md`。补齐开发层 `TASKS.md` 模板与 DAG 校验（`id`/`deps`/`scope`/`req`/`cp` + 无环）；禁止写入运行层 `artifacts/`，也不允许在运行层 `task.md` 写 `[x]`（`D-065`） |
| **A7** | `test.md`（黑盒验收计划） | `test` | 开发层 · **v2 可选**（`TEST.md`） | 运行层已实现 `runs/<run-id>/artifacts/test.md`（`D-038`/`D-049`，`coding` 权限 `none`）；开发层使用 `tools/verify/ticket_*.py` | **取舍**：保留运行层 `test.md` 与 `D-038` 权限隔离不变；补齐开发层可选黑盒验收计划 `TEST.md`（`TC-` 用例 + `deploy_cmd`/`probe_cmd` + 编码执行器物理只读 / `POLICY_DENIED` 边界声明） |
| **B1** | `proposal.md`（变更提案） | `proposal` | 开发层 · **v2 可选**（`PROPOSAL.md`） | 运行层 `runs/<run-id>/artifacts/proposal.md` 每次 run 必产、四段固定、**无审批闸门**（`D-051`/`D-054`/`D-060`） | **取舍**：运行层保持无审批闸门与 `spec-doc-contracts.md` §3.1 四段；将原案 B1 的变更包四段（`Why`/`What Changes`/`Capabilities`/`Non-Goals`）作为开发层可选规矩文件 `PROPOSAL.md` 补齐 |
| **B2** | `prd.md`（EARS + GWT 需求规格） | `prd` | 开发层 · **v2 可选**（`PRD.md`） | 运行层统一为 `requirement.md`（`D-062` 废弃 `require.md`），仅要求 `REQ-<nn>`/`AC-<nn>`，未强制 EARS 与 `GIVEN/WHEN/THEN` | **取舍**：不改名也不取代运行层 `requirement.md`（`D-062`）；补齐可选开发层 `PRD.md` 模板与校验，强制 `REQ-` + `MUST/SHALL` + 可测量阈值 + 正常/异常路径 `GIVEN/WHEN/THEN` |
| **B3** | `design.md`（分级技术设计） | `design` | 开发层 · **v2 可选**（`DESIGN.md`） | 运行层 `runs/<run-id>/artifacts/design.md` 固定三段编号章节；开发层无 T2/T3 分级设计文档校验 | **取舍**：不修改运行层 `design.md` 的三段式契约；补齐可选开发层 `DESIGN.md`（声明 `change_tier: T1|T2|T3`，要求备选方案与淘汰理由、PoC 评分、回滚计划） |
| **B4** | `evidence.md`（证据回执） | `evidence` | 开发层 · **v2 可选**（`EVIDENCE.md`，`G-84`） | v1 在 `C-doc-contracts.md` 明确推迟到 v2；运行层散落在 `OutputContract.evidence` / `review/` / `changelog.ndjson`，开发层贴入 `DEVLOG.md` | 补齐结构化 `EVIDENCE.md` 模板与机器签发校验：必填 `signed_by`（如 `deterministic-e2e-verifier`，禁止模型自签/自评）、命令与 `exit_code`、SHA-256 指纹与探针输出 |
| **B5** | `HANDOFF.md`（跨会话交接单） | `handoff` | 开发层 · **v2 可选**（`HANDOFF.md`，`G-85`） | v1 在 `C-doc-contracts.md` 明确推迟到 v2；仅靠 `DEVLOG.md` 末尾 20 行与 `discussion.md` `open_questions` 局部替代 | 补齐跨会话交接单 `HANDOFF.md` 模板与校验：压缩上下文指针、已定与未决项、阻塞与下一步可执行动作，落盘保留跨会话记忆 |

## 2. 分层隔离、命名规则与启用策略

### 2.1 开发层 vs 运行层（延续 `D-067`）

| 维度 | 开发层规矩文件（本规范主责） | 运行层契约产物（`spec-doc-contracts.md` 主责） |
|---|---|---|
| 路径根 | 仓库/项目 `<rules.dir>/`（默认 `docs/`，或 `docs/changes/<change-id>/`） | `runs/<run-id>/artifacts/` |
| 命名大小写 | **全大写**（`AGENTS.md`、`CONSTRAINTS.md`、`DECISIONS.md`、`CONTEXT.md`、`TASKS.md`、`TEST.md`、`PROPOSAL.md`、`PRD.md`、`DESIGN.md`、`EVIDENCE.md`、`HANDOFF.md`）；`docs/refs/*.md` 小写专题文档与既有 `spec-*.md` / 域文件除外 | **全小写**（`proposal.md`、`requirement.md`、`spec.md`、`design.md`、`task.md`、`test.md`、`discussion.md`、`review/<task-id>.md`、`changelog.ndjson`），`CHANGELOG.md` 是唯一全大写例外 |
| 谁写 / 谁读 | 人或确定性验证器写入；运行层 7 个角色与编排器仅 `read` | 编排器校验角色 payload 或纯代码后原子写入（`D-031`/`D-039`） |
| Windows 安全 | 禁止在 `<rules.dir>/` 放置小写同名冲突文件（如 `task.md`/`test.md`/`proposal.md`/`design.md`/`require.md`）；路径校验拒绝 `..` 越界与外部 symlink/junction | 仅允许 `spec-doc-contracts.md` §1 白名单路径 |

### 2.2 默认启用 vs 按项目选择性启用

- **默认基线（`[rules].enabled = []`）**：不强制启用任何 v2 可选规矩文件，旧项目与旧 run 100% 保持 v1 行为；`doc_contracts.py` 与 `Orchestrator` 行为不变（`D-105`、`D-106`）。
- **按项目选择性启用**：项目在仓库根 `se.toml` 声明 `[rules]` 后，通过 `se.contracts.check_rules()` 或 `uv run se check-rules` 对所选规则做确定性校验：
  - `strict = false`（默认）：只校验 `[rules].enabled` 中在 `<rules.dir>/` 下**已存在**的文件，尚未产生的阶段性文件（如未进入收尾阶段的 `EVIDENCE.md`）记录为 `skipped`；
  - `strict = true`：`[rules].enabled` 列出的每项文件都必须存在且通过校验，缺失即报错（`R0_MISSING`）。

## 3. 配置契约：`se.toml` `[rules]` 节

```toml
[rules]
enabled = ["constraints", "decisions", "context", "agents", "handoff"]
dir = "docs"
strict = false
```

| 配置键 | 类型 | 默认值 | 校验约束（`se.config.load_config()` 启动期拦截） |
|---|---|---|---|
| `rules.enabled` | `string[]` | `[]` | 必须为封闭词表 `RULE_FILE_KEYS` 的子集且无重复：`constraints`、`decisions`、`context`、`agents`、`fractal_agents`、`tasks`、`test`、`proposal`、`prd`、`design`、`evidence`、`handoff`；未知键或非字符串数组直接抛错 |
| `rules.dir` | `string` | `"docs"` | 非空字符串；由 `se.contracts.check_rules` 解析时必须落在项目根内，禁止 `..` 越界或指向运行层 `runs/` |
| `rules.strict` | `boolean` | `false` | 严格布尔值（非整数、非字符串） |

> 未配置 `[rules]` 节的既有 `se.toml` 返回完全一致的默认值（`enabled = ()`, `dir = "docs"`, `strict = false`），不破坏任何现有配置测试或运行逻辑。

## 4. 各规矩文件详细定义（A1–A7 / B1–B5）

全部模板位于仓库 [`templates/rules/`](../templates/rules/CONSTRAINTS.md)，校验实现位于 [`src/se/contracts/`](../src/se/contracts/__init__.py)，可运行示例位于 [`examples/rules/`](../examples/rules/v2-selective/se.toml)。错误输出结构与 [spec-doc-contracts.md](spec-doc-contracts.md) §6 保持一致：`{file, rule, path, message}`。

### 4.1 A1 · `CONSTRAINTS.md`（`constraints`）

- **用途**：会话启动即加载的极短红线卡，锁定技术栈、权限隔离与进程/契约底线。
- **应用阶段**：会话启动 / 任务派发前只读前置。
- **命名与模板**：`<rules.dir>/CONSTRAINTS.md`；模板 `templates/rules/CONSTRAINTS.md`。
- **校验规则**：全大写文件名（`R1`）；存在 1–10 条编号红线 `1.`..`10.`（`R2`）；禁止主观模糊词（`尽量`、`适当`、`尽可能`、`最好`、`合理`）（`R3`）。
- **引用关系**：与根 `CLAUDE.md`、`DECISIONS.md` 对齐；不直接参与运行层 `doc_status` 状态机。

### 4.2 A2 · `DECISIONS.md`（`decisions`）

- **用途**：只追加的架构决策账本（ADR），通过必填「放弃方案」防止反复重提已否决方案。
- **应用阶段**：架构变更 / 方案定稿前。
- **命名与模板**：`<rules.dir>/DECISIONS.md`；模板 `templates/rules/DECISIONS.md`。
- **校验规则**：全大写（`R1`）；至少 1 条 `## D-<digits>` 且编号不重复（`R2`）；每条必须含 `决策：`、`背景：`、`放弃方案：`、`状态：`（`R3`）。
- **引用关系**：上游驱动全部 `spec-*.md` 与 `CONSTRAINTS.md`。

### 4.3 A3 · `CONTEXT.md`（`context`）

- **用途**：模块到文件路径与公开入口的活地图指针，替代全仓盲目 grep。
- **应用阶段**：会话启动导航 / 模块目录变更时同步更新。
- **命名与模板**：`<rules.dir>/CONTEXT.md`；模板 `templates/rules/CONTEXT.md`。
- **校验规则**：全大写（`R1`）；含模块指针表且数据行 1–30 行（`R2`）；禁止内嵌 `python`/`ts`/`js`/`typescript`/`javascript` 代码实现副本（`R3`）。
- **引用关系**：指针指向 `src/se/<domain>/`、`src/ui/`、`roles/`、`templates/rules/`、`examples/rules/`，必须以实际代码为准。

### 4.4 A4（根）· `AGENTS.md`（`agents`）

- **用途**：开发层总路由器，只放门禁命令、核心铁律与专题文档内链。
- **应用阶段**：开发层每次会话启动必读。
- **命名与模板**：`<rules.dir>/AGENTS.md`；模板 `templates/rules/AGENTS.md`。
- **校验规则**：全大写（`R1`）；全篇总行数 ≤30 行（`R2`）；必须包含门禁命令（反引号命令或代码块）与至少一个 Markdown 内链（`R3`）。
- **引用关系**：链接至 `CONSTRAINTS.md`、`DECISIONS.md`、`CONTEXT.md`、`spec-artifacts.md` 与 `refs/`。

### 4.5 A4（分形）· 分形 `AGENTS.md` + `refs/`（`fractal_agents`）

- **用途**：在子目录就近下发局部规则，长篇细节下推 `<rules.dir>/refs/*.md`，控制常驻上下文体积（`G-86`）。
- **应用阶段**：跨子系统开发 / 多包协作项目（按需启用）。
- **命名与模板**：`<rules.dir>/refs/*.md` + 子目录 `AGENTS.md`；模板 `templates/rules/AGENTS.fractal.md`、`templates/rules/REF.md`。
- **校验规则**：`<rules.dir>/refs/` 下至少存在 1 份非空 `.md` 或存在子目录 `AGENTS.md`（`R1`）；所有发现的 `AGENTS.md` 必须全大写（排除 `runs/`/`.se/`/`.venv/`/`node_modules/`），根文件 ≤30 行、子目录文件 ≤40 行，且不得包含小写 `agents.md`（`R2`）；根 `AGENTS.md` 中指向 `refs/*.md` 的相对链接必须真实存在（`R3`）。
- **引用关系**：由根 `AGENTS.md` 下发，不得与 `CONSTRAINTS.md` 冲突。

### 4.6 A5 · `spec-artifacts.md`（本规范）

- **用途**：定义规矩文件盘点、模板、命名、校验、`[rules]` 选择性启用及与运行层契约的边界；运行层三态（`draft`/`approved`/`frozen`，`G-61`）与内容哈希版本（`G-60`）直接引用 [spec-doc-contracts.md](spec-doc-contracts.md) §2/§4/§8，不在此重复或扩增状态枚举。

### 4.7 A6 · `TASKS.md`（`tasks`）

- **用途**：开发层机器可读任务 DAG，锁死任务边界、依赖、需求号与检查点。
- **应用阶段**：开发层多工单拆解与执行规划阶段。
- **命名与模板**：`<rules.dir>/TASKS.md`（严格复数全大写，禁止与运行层 `runs/<run-id>/artifacts/task.md` 混淆，`D-067`）；模板 `templates/rules/TASKS.md`。
- **校验规则**：文件名必须为 `TASKS.md` 且不得位于 `runs/` 下（`R1`）；至少 1 条任务行 `- [ ]` 或 `- [x]`（注：开发层可标记完成，运行层 `task.md` 仍按 `D-065` 禁止 `[x]`）（`R2`）；每条任务行必须带行内注释 `<!-- ... -->` 且包含 `id`、`deps`、`scope`、`req`（匹配 `REQ-[A-Za-z0-9_-]+`）、`cp` 五个非空字段（`R3`）；`id` 全局唯一、`deps` 全部可解析且 DAG 无环（`R4`）。
- **引用关系**：`req` 追溯 `PRD.md`（或运行层 `requirement.md`），`scope` 对应模块路径，`cp` 对应 `EVIDENCE.md` / 验证检查点。

### 4.8 A7 · `TEST.md`（`test`）

- **用途**：开发层黑盒验收计划，落实「验收标准与编码执行者物理分离」。
- **应用阶段**：需求/设计定稿后、编码实现前。
- **命名与模板**：`<rules.dir>/TEST.md`（严格全大写，禁止污染运行层 `test.md`）；模板 `templates/rules/TEST.md`。
- **校验规则**：全大写（`R1`）；至少 1 个 `### TC-<id>` 用例块（`R2`）；每个用例块必须包含 `requirement`、`preconditions`、`input`、`expected`、`deploy_cmd`、`probe_cmd` 与 `read_only_for`（含 `coder` 或 `POLICY_DENIED` 边界声明）（`R3`）；`deploy_cmd` / `probe_cmd` 不得含 `<...>` 或 `TBD` 占位符（`R4`）。
- **引用关系**：与运行层 `D-038` 一脉相承（运行层 `coding` 票对 `test.md` 权限仍为 `none`）。

### 4.9 B1 · `PROPOSAL.md`（`proposal`）

- **用途**：开发层变更提案，在立项前冻结「为什么做」与 `Non-Goals` 闸门。
- **应用阶段**：变更立项 / 范围冻结前（可选）。
- **命名与模板**：`<rules.dir>/PROPOSAL.md`；模板 `templates/rules/PROPOSAL.md`。
- **校验规则**：全大写（`R1`）；必须包含四段标题 `## Why`、`## What Changes`、`## Capabilities`、`## Non-Goals`（`R2`）；四段均非空且 `## Non-Goals` 至少含 1 条明确列表项（`R3`）。
- **引用关系**：仅用于开发层变更提案；运行层仍使用 `spec-doc-contracts.md` §3.1 的 `proposal.md`（`Context`/`Proposed Solution`/`ROI`/`决策依据`，无审批闸门，`D-060`）。

### 4.10 B2 · `PRD.md`（`prd`）

- **用途**：开发层高严谨需求规格，把口语需求编译成 EARS 条款与 GWT 可测场景。
- **应用阶段**：开发层需求冻结阶段（需要严格契约验收的项目启用）。
- **命名与模板**：`<rules.dir>/PRD.md`（禁止使用废弃名 `require.md`/`REQUIRE.md`，`D-062`）；模板 `templates/rules/PRD.md`。
- **校验规则**：全大写（`R1`）；至少 1 个 `### REQ-<id>` 条目（`R2`）；每个 `REQ-` 条目必须同时包含 EARS 情态词（`MUST` 或 `SHALL`）、可测量数值/判定条件以及包含 `GIVEN` / `WHEN` / `THEN`（且同时覆盖正常与异常/失败路径）的场景（`R3`）。
- **引用关系**：为开发层 `TASKS.md`（`req:`）与 `TEST.md`（`requirement:`）提供上游依据；不取代运行层 `requirement.md`。

### 4.11 B3 · `DESIGN.md`（`design`）

- **用途**：开发层 T2/T3 级变更的技术设计记录，保留备选方案淘汰理由、PoC 评分与回滚计划，豁免 T1 小改动。
- **应用阶段**：中大型设计变更（`change_tier: T2` 或 `T3`）评审前。
- **命名与模板**：`<rules.dir>/DESIGN.md`；模板 `templates/rules/DESIGN.md`。
- **校验规则**：全大写（`R1`）；声明 `change_tier:` ∈ `{T1, T2, T3}`（`R2`）；对于 `T2`/`T3`（或默认）必须包含四节 `## 1. 变更分级与架构影响`、`## 2. 备选方案与淘汰理由`、`## 3. PoC 评分`、`## 4. 回滚计划` 且各节非空（`R3`）。
- **引用关系**：引用 `DECISIONS.md` 与 `PRD.md`；运行层仍使用 `spec-doc-contracts.md` §3.4 的 `design.md`。

### 4.12 B4 · `EVIDENCE.md`（`evidence`）

- **用途**：机器签发的验证证据回执（`G-84`），只认退出码、SHA-256 与探针输出，取代主观自评。
- **应用阶段**：门禁验收 / 里程碑交付签发。
- **命名与模板**：`<rules.dir>/EVIDENCE.md`；模板 `templates/rules/EVIDENCE.md`。
- **校验规则**：全大写（`R1`）；声明非空 `signed_by:` 且不得为模型自述/人工自报（拒绝 `llm` / `agent` / `self-report` / `model` 等未受信任签发者，推荐 `deterministic-e2e-verifier`）（`R2`）；必须含 `## 命令与退出码`（且有 `exit_code: <整数>`）、`## 产物校验与指纹`（且有 `sha256` 摘要或哈希值）、`## 探针与可观察结果`（`R3`）；禁止出现未附带 `exit_code` 的 `"我改好了"`/`"self-attested"` 等主观语句（`R4`）。
- **引用关系**：补充开发层 `PROGRESS.md` / `DEVLOG.md` 的结构化回执；不替代运行层 `changelog.ndjson`（`D-068`）。

### 4.13 B5 · `HANDOFF.md`（`handoff`）

- **用途**：跨会话交接单（`G-85`），把压缩上下文、未决项与下一步指针落盘，解决智能体跨会话失忆。
- **应用阶段**：会话暂停 / 交接 / 新会话续接前。
- **命名与模板**：`<rules.dir>/HANDOFF.md`；模板 `templates/rules/HANDOFF.md`。
- **校验规则**：全大写（`R1`）；包含 `updated_at:`（ISO-8601）与 `branch:`（或 `run_id:`）元数据（`R2`）；必须含 `## 压缩上下文`、`## 已定与未决项`、`## 下一步` 三节且均非空（`R3`）。
- **引用关系**：引用 `DECISIONS.md`、`CONTEXT.md`、`PROGRESS.md`、`DEVLOG.md`；不替代运行层返工现场包（`G-08`）。

## 5. 与 v1 文档契约、术语表及角色提示词的一致性

1. **与 `spec-doc-contracts.md` 一致**：
   - 9 类运行层产物（`proposal.md`、`requirement.md`、`spec.md`、`design.md`、`task.md`、`test.md`、`discussion.md`、`review/<task-id>.md`、`changelog.ndjson` / `CHANGELOG.md`）的路径、frontmatter 7+2 字段、三态 `doc_status`（`draft`/`approved`/`frozen`）、内容哈希版本（`D-069`）与写入校验 W1–W4 **保持不变**。
   - 废弃词拦截继续生效：`require.md`、`REQUIRE.md`、`outbox/` 与运行时 `in_review`/`stale`/`archived` 在两层均禁止进入。
2. **与 `glossary.md` 一致**：
   - 开发层用**工单**（`G-21`）与**开发层分支**（`G-73`），运行层用**任务项**（`G-49`）与**票**（`G-50`）；新概念已在 `G-82`–`G-86` 登记。
3. **与角色配置及提示词（`roles/`）一致**：
   - `roles/<role>/role.yaml` 维持 `D-041` 封闭字段集（`executor` / `harness` / `model` / `capabilities` / `inputs` / `outputs` / `skills`），不向 `role.yaml` 强加未知字段。
   - `roles/pm/prompt.md`、`roles/architect/prompt.md`、`roles/tester/prompt.md`、`roles/planner/prompt.md` 内由 `tools/verify/ticket_23.py` 冻结哈希的 `<!-- se-planning-prompt: ... -->` 区块与 `roles/reviewer/prompt.md` 保持逐字不变（`D-103`、`D-106`）。
   - 权限边界不变：所有运行层角色对开发层 `<rules.dir>/` 仅只读；`coder` 执行 `coding` 票时对运行层 `test.md` 仍为 `none`，对开发层 `TEST.md` 同样遵守只读/隔离边界。

## 6. 模板、校验入口与示例索引

| 类别 | 路径 | 说明 |
|---|---|---|
| 模板集 | `templates/rules/` | 12 份标准模板：`CONSTRAINTS.md`、`DECISIONS.md`、`CONTEXT.md`、`AGENTS.md`、`AGENTS.fractal.md`、`REF.md`、`TASKS.md`、`TEST.md`、`PROPOSAL.md`、`PRD.md`、`DESIGN.md`、`EVIDENCE.md`、`HANDOFF.md` |
| 配置校验 | [src/se/config/__init__.py](../src/se/config/__init__.py) | `[rules]` 节解析与 `RULE_FILE_KEYS` 封闭词表校验；缺省 `enabled = ()` |
| 规则校验器 | [src/se/contracts/__init__.py](../src/se/contracts/__init__.py) | 公开入口 `RULE_FILE_KEYS`、`RULE_SPECS`、`check_rules`、`validate_rule_file` |
| CLI 入口 | [src/se/cli/__init__.py](../src/se/cli/__init__.py) | `uv run se check-rules [--root <dir>] [--config <path>] [--json]` |
| 示例（v1 兼容） | `examples/rules/v1-minimal/` | 不启用 v2 规则的 `se.toml`，验证 100% 兼容旧行为 |
| 示例（v2 选择启用） | `examples/rules/v2-selective/` | 按项目在 `se.toml` 启用全部或部分 `[rules].enabled`，含完整可校验样本文档 |
