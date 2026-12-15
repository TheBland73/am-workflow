# spec · 文档契约层（C 域）

> 状态：C 域定稿（2026-12-11）｜ 依据：`DECISIONS.md` D-060 ~ D-069；上游 D-005 / D-038 / D-039 / D-041 / D-042 / D-044 / D-045 / D-046 / D-049 / D-051 / D-054 / D-058 / D-068
> 本文件是运行层文档的**唯一契约**。其他域只引用本文件，不重复定义字段。
> 总原则：P1 一个概念只在一处定义；P2 能算出来的不存，必须存的只有一个写者；P3 改旧决策只追加新条目 + `supersedes`。

## 0. 范围与两层

C 域只定义两类文件：

| 层 | 根路径 | 谁写 | 命名 | 本 spec 是否定义 |
|---|---|---|---|---|
| 开发层规矩文件 | `/docs/` | 人 | 全大写，仅四份 | 是（§9） |
| 运行层契约产物 | `runs/<run-id>/artifacts/` | 编排器（内容来自角色 payload 或纯代码） | 全小写（`CHANGELOG.md` 例外） | 是（§1–§8） |

- **Windows 大小写不敏感**：不得靠文件名大小写区分两份文件；两层靠目录物理隔离；任何提及一律写全路径。
- `docs/` 下的 `spec-*.md`、`README.md`、域文件**不改名**；全大写规则只约束开发层四份规矩文件。
- `tasks.md`（开发层规矩文件，复数）与 `task.md`（运行层产物，单数）**不是同一个文件**；v1 运行层只定义 `task.md`，`tasks.md` 不进入运行层。

## 1. 运行层产物布局

```text
runs/<run-id>/artifacts/
  proposal.md
  requirement.md
  spec.md
  design.md
  task.md
  test.md
  discussion.md
  review/<task-id>.md
  changelog.ndjson
  CHANGELOG.md
```

- `artifacts/` 下**只允许**上述文件与 `review/` 子目录；不得新增其他子目录或文件名。
- `review/<task-id>.md` 每个任务项一份，避免不同任务项互相覆盖；同一任务项的多次尝试写同一路径，最新一次覆盖，历史 attempts 见 `state.json`；`task-id` 取任务项 `id`。
- 产物写入一律 temp + rename 原子替换；`changelog.ndjson` 追加写后 `fsync`。
- 校验失败 = 该文档票 `FAILED`，`artifacts/` 不留半成品。

## 2. 通用 frontmatter

以下字段适用于 §3 中除 `changelog.ndjson`、`CHANGELOG.md` 外的全部 Markdown 产物。

| 字段名 | 类型 | 必填 | 枚举 / 格式 | 谁写 | 谁读 |
|---|---|---|---|---|---|
| `doc_id` | string | 是 | `^[a-z][a-z0-9-]*$`；run 内唯一 | 编排器 | 编排器 / 角色 / F |
| `type` | string | 是 | `proposal` / `requirement` / `spec` / `design` / `task` / `test` / `review` / `discussion` | 编排器 | 全部 |
| `doc_status` | string | 是 | `draft` / `approved` / `frozen` | 编排器 | 全部 |
| `version` | string | 是 | `^[0-9a-f]{8}$`；内容哈希前 8 位（D-069） | 编排器 | 全部 |
| `depends_on` | string[] | 是，可为空 | 每项 `^[a-z][a-z0-9-]*@[0-9a-f]{8}$` | 编排器 | 编排器 / 校验器 / F |
| `author_role` | string | 是 | `pm` / `architect` / `planner` / `tester` / `reviewer` / `orchestrator` | 编排器 | 全部 |
| `created_at` | string | 是 | ISO-8601 | 编排器 | F |

- `doc_status` 在状态 / UI 中序列化为 `doc:<value>`，例如 `doc:draft`（D-046、D-061）。
- 未知 frontmatter 字段一律拒写（W3）；`version` 行不参与自身哈希计算（D-069）。

## 3. 每份文件的字段表

### 3.0 文件级写者 / 读者

| 文件 | 内容写者 | 物理落盘者 | 读者 |
|---|---|---|---|
| `proposal.md` | `pm` | 编排器 | `pm` / `architect` / `planner` / `tester` / F |
| `requirement.md` | `pm` | 编排器 | `pm` / `architect` / `planner` / `tester` / `reviewer` |
| `spec.md` | `pm` | 编排器 | `architect` / `tester` / `coder` / `reviewer` |
| `design.md` | `architect` | 编排器 | `planner` / `coder` / `reviewer` / `fixer` |
| `task.md` | `planner` | 编排器 | 编排器 / `coder` / `fixer` / `reviewer` |
| `test.md` | `tester` | 编排器 | 编排器 / `tester` / `reviewer`；`coder`（仅 `test-code`） |
| `review/<task-id>.md` | `reviewer` | 编排器 | 编排器 / `fixer` / F |
| `discussion.md` | `pm` / `architect` / `planner`（发言） | 编排器（逐轮追加） | 全部角色 / F |
| `changelog.ndjson` | 代码 / 编排器 | 编排器 | 全部角色 / F |
| `CHANGELOG.md` | 代码（封存时汇总） | 编排器 | 全部角色 / F |

> 下列每份文件的正文表只列“字段 / 必填 / 规则”；内容写者与读者见 §3.0。

### 3.1 `proposal.md`

- `type: proposal`；`author_role: pm`；`depends_on` 引用 `discussion@<version>`。
- 正文章节固定且必填：

| 章节 | 必填 | 内容规则 |
|---|---|---|
| `## Context` | 是 | 现状、痛点、触发来源 |
| `## Proposed Solution` | 是 | 核心举措 + 备选方案及暂不采用原因 |
| `## ROI` | 是 | 预期收益、成本预估（任务项数 / token）、风险 |
| `## 决策依据` | 是 | 为什么做、收益是否覆盖成本、接受哪些风险；**不得出现审批请求字段**（D-060） |

- 每次 run 都产出；不设人工审批闸门（D-051、D-054、D-060）。

### 3.2 `requirement.md`

- `type: requirement`；`author_role: pm`；`depends_on` 引用 `proposal@<version>` 与 `discussion@<version>`。
- 正文章节固定且必填：

| 章节 | 必填 | 内容规则 |
|---|---|---|
| `## 背景与目标` | 是 | Why & What |
| `## 核心用户故事` | 是 | 每条 `### REQ-<nn>`；ID 唯一、稳定 |
| `## Out of Scope` | 是 | 明确不做 |
| `## 验收标准` | 是 | 每条 `### AC-<nn>`；可测量 |

- 唯一合法文件名与类型名是 `requirement.md` / `requirement`；`require.md` / `require` 为废弃写法（D-062）。

### 3.3 `spec.md`

- `type: spec`；`author_role: pm`；`depends_on` 引用 `requirement@<version>`。
- 正文章节固定且必填：

| 章节 | 必填 | 内容规则 |
|---|---|---|
| `## 1. 接口定义` | 是 | Endpoint + Request 字段表（字段名 / 类型 / 必填 / 描述）+ Response 示例 |
| `## 2. 业务状态机与规则` | 是 | 状态流转与业务规则 |
| `## 3. 边界条件与错误码` | 是 | 越界必须有明确错误码与错误体 |

- `spec.md` 是测试的唯一真理；`test.md` 的 TC 必须能追溯到这里。

### 3.4 `design.md`

- `type: design`；`author_role: architect`；`depends_on` 引用 `spec@<version>`。
- 章节必须带稳定编号，供 `design-section` 锚点引用：

| 章节 | 必填 | 内容规则 |
|---|---|---|
| `## 1. 架构总览` | 是 | 架构图 / 分层说明 |
| `## 2. 模块划分与依赖` | 是 | 模块 → 文件路径；写清依赖的具体库 |
| `## 3. 核心数据结构` | 是 | 关键结构定义 |

- 编号格式 `^## [0-9]+(\.[0-9]+)*\.? .+$`；`design-section: 1.2` 必须能唯一匹配一个标题。

### 3.5 `task.md`

- `type: task`；`author_role: planner`；`depends_on` 同时引用 `design@<version>` 与 `test@<version>`。
- 正文用 `## Phase <phase>` 分组；每个任务项一行，**静态清单，不写 `[x]`**（D-065）。
- 行内元数据格式：

```markdown
- [ ] T2.1 实现内存池 <!-- id: T2.1; kind: coding; deps: T2.0; design-section: 1.2; test-cases: TC-01,TC-02; allowed-files: src/memory.py,tests/test_memory.py; retry-limit: 3; scope: memory -->
```

| 元数据键 | 类型 | 必填 | 枚举 / 格式 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | `^[A-Za-z][A-Za-z0-9._-]*$`；run 内唯一 | 任务项 ID；票 ID 由编排器派生 |
| `kind` | string | 是 | `coding` / `test-code` | 任务项主票型（D-041） |
| `deps` | string[] | 是，可为空 | 逗号分隔的任务项 ID | `-` 或空表示无依赖 |
| `design-section` | string | 是 | 对应 `design.md` 的编号 | 锚点不存在 → 拒写（W4） |
| `test-cases` | string[] | 是 | 逗号分隔的 TC ID | 锚点不存在 → 拒写（W4） |
| `allowed-files` | string[] | 是 | 逗号分隔的路径 / glob；非空 | `coding` / `test-code` 缺或空 → `task.md` 校验失败（D-045） |
| `retry-limit` | integer | 否 | `1..10`；缺省用全局配置 | 只对 `coding` / `test-code` 有意义 |
| `scope` | string | 否 | 自由文本 | 只做人读标签，不参与白名单 / 调度（D-045） |
| `playbook` | string | 否 | `coding.v1` / `test-code.v1` | 缺省按 `kind` 取默认（D-044） |

- `phase` 从 `## Phase <phase>` 标题派生，**不重复写进行内元数据**（P2）。
- `test-cases` 在 `task.md` 中必填，供门节点解析探针；普通 `coding` 票**不把** `test_cases` 切片注入 Coder（D-038）。
- `task.md` 生成后只读；运行时不回写、不勾选（D-018、D-065）。

### 3.6 `test.md`

- `type: test`；`author_role: tester`；`depends_on` 只引用 `spec@<version>`。`design` 与 `test` 在 `spec` 之后并行，`test.md` 不得依赖 `design.md`（D-049）。
- 每条 TC 一个 `### TC-<id>` 块，字段固定：

| 字段 | 必填 | 规则 |
|---|---|---|
| TC ID | 是 | `^TC-[A-Za-z0-9]+(-[A-Za-z0-9]+)*$`；run 内唯一、稳定；一经生成不得重编号 |
| `requirement` | 是 | 关联 `REQ-<nn>` |
| `task` | 否 | v1 **不写**；任务 → TC 的映射由 `task.md` 的 `test-cases` 元数据承担（`test.md` 先于 `task.md` 产出，D-049） |
| `preconditions` | 是 | 前置条件 |
| `input` | 是 | 输入参数 |
| `expected` | 是 | 可观察断言 |
| `deploy_cmd` | 是 | 真实可执行命令 |
| `probe_cmd` | 是 | 真实可执行命令；退出码即判据 |

- `test.md` 必须先于 `task.md` 产出稳定 TC ID（D-049）。
- 任务 → TC 映射的唯一真源是 `task.md` 的 `test-cases`；`test.md` 不写 `task` 字段，避免在 `task.md` 尚未生成时引用不存在的 ID。
- 可见范围：`coding` 任务项的 Coder **不拿到** `test.md`；`test-code` 任务项的 Coder 拿到只读输入（D-038）。权限矩阵见 §5。

### 3.7 `review/<task-id>.md`

- `type: review`；`author_role: reviewer`；`depends_on` 引用 `task@<version>`、`test@<version>`。
- 额外 frontmatter 字段：

| 字段名 | 类型 | 必填 | 枚举 / 格式 | 谁写 | 谁读 |
|---|---|---|---|---|---|
| `task_id` | string | 是 | 对应任务项 ID | 编排器 | 编排器 / F |
| `attempt` | integer | 是 | `>=1` | 编排器 | 编排器 / F |

- 正文章节固定且必填：

| 章节 | 必填 | 内容规则 |
|---|---|---|
| `## 结论` | 是 | `PASSED` / `NOT_CONFIRMED` |
| `## Rubric` | 是 | 每项 `PASSED` / `FAILED` + 发现的问题 + 证据（指到行号） |
| `## 修复建议` | 是 | 可直接执行的修改 |

- 证据必须指到行；不接受“我改好了”。

### 3.8 `discussion.md`

- `type: discussion`；`author_role: orchestrator`；追加式，不覆盖前轮。
- 每轮一个 `## R<round>`；每条发言 `### <role>-R<round>`，发言 ID 唯一。
- 发言字段固定：

| 字段 | 必填 | 规则 |
|---|---|---|
| `claim` | 是 | 一句话主张；无 `evidence` 即无效发言 |
| `evidence` | 是 | 数组，每项 `{ref, quote}`；不得为空 |
| `risk` | 是 | 新增风险；无新增写空字符串 |
| `response_to` | 是 | `<role>-R<round>` 或 `null` |
| `stop` | 是 | boolean |

- 末尾必须有 `## open_questions` 一节；缺节即产物不合格（D-035、D-066）。
- 已收敛时该节写“无”；未收敛时每条写 `question` / `positions` / `default_choice` / `recheck_trigger` / `rechecker`。
- 这是第 9 份契约；`discussion_summary` 产物类型映射到本文件（D-066）。

### 3.9 `changelog.ndjson`

- 真源，一行一个 JSON 对象，只追加；**仅代码 / 编排器写，禁止模型写**（D-009、D-068）。
- 每行字段固定：

| 字段 | 类型 | 必填 | 枚举 / 格式 | 说明 |
|---|---|---|---|---|
| `seq` | integer | 是 | 从 1 递增，连续 | 行序 |
| `ts` | string | 是 | ISO-8601 | 写入时间 |
| `task_id` | string | 是 | 任务项 ID | — |
| `ticket_id` | string | 是 | `<task-id>-a<attempt>-<node-id>` | 触发本次记录的执行票 |
| `attempt` | integer | 是 | `>=1` | 尝试号 |
| `agent_role` | string | 是 | `coder` / `fixer` / `reviewer` / `orchestrator` | 相关角色 |
| `status` | string | 是 | `SUCCESS` / `FAILED` / `FIXED` / `ROLLBACK` / `HUMAN_ACCEPT` | 结果 |
| `files_modified` | object[] | 是 | 每项 `{path, change}`；`change` ∈ `created` / `modified` / `deleted` | 来自 `git diff` |
| `reason` | string | 是 | 引用 design 章节或 TC ID | 不得空 |
| `commit` | string | 是 | git commit hash | 合并提交或隔离区提交 |
| `review_evidence` | string | 否 | 引用 review 文件的证据定位 | 无审查时缺省 |
| `source` | string | 是 | 固定 `code` | 防止模型伪造 |

- 只有已合并的票、`human_accept` 与 `ROLLBACK` 才进入；未合并的失败尝试不写 changelog（D-052、D-056）。

### 3.10 `CHANGELOG.md`

- 派生物，run 封存时由代码从 `changelog.ndjson` 汇总生成，只读，禁止手写（D-068）。
- 结构固定：`## [<run-id>]` + `### Added` / `### Changed` / `### Fixed` / `### Removed`；每条带 `task_id` 与 commit。
- 生成后与 run 目录一起封存；不接受后续修改。

## 4. 状态机（文档三态）

| 当前状态 | 事件 | 下一状态 | 谁能改 | 前置条件 |
|---|---|---|---|---|
| （无） | 产物写入 | `doc:draft` | 编排器 | 信封 → payload → C 写入校验全部通过 |
| `doc:draft` | 任务项尝试 `PASS` | `doc:approved` | 编排器 | 该任务项剧本中的 review 节点（若有）全部通过 |
| `doc:approved` | run 封存 | `doc:frozen` | 编排器 | run 进入 `completed` / `failed` 后的封存动作 |
| `doc:frozen` | 任何 | 不允许 | 无 | 封存只读 |
| 任意 | 人工直接编辑 | 不允许 | 无 | 人只能通过 `control/` 间接影响；产物内容由角色 payload + 代码重生成 |

- `doc_status` 只取 `draft` / `approved` / `frozen`；`in_review` / `stale` / `archived` 在 v1 无产生者 / 消费者，删除（D-061）。
- `discussion.md`：讨论期间 `draft`；讨论任务项 `PASS` 后 `approved`；封存时 `frozen`。
- `review/<task-id>.md`：审查通过并随任务项 `PASS` → `approved`；审查 `NOT_CONFIRMED` 时保留为 `draft`，下一次尝试覆盖。
- `changelog.ndjson`：run 期间只追加；封存时 `frozen`。`CHANGELOG.md`：生成即 `frozen`。
- 文档状态**永不参与**票 / 任务项 / run 判定（D-046）。

## 5. 权限矩阵

> `write` = 该角色的 payload 可成为该文件内容；物理落盘永远由编排器执行。`read` = 可进入该角色的输入包。`none` = 不注入、不提供路径。

| 角色 / 票型 | proposal | requirement | spec | design | task | test | review | discussion | changelog.ndjson | CHANGELOG.md |
|---|---|---|---|---|---|---|---|---|---|---|
| `pm` | write | write | write | read | none | none | none | read / write（讨论发言） | read | read |
| `architect` | read | read | read | write | none | none | none | read / write（讨论发言） | read | read |
| `planner` | read | read | read | read | write | read | none | read / write（讨论发言） | read | read |
| `tester` | read | read | read | **none** | none | write | none | read | read | read |
| `reviewer` | none | none | read | read | read | read | write | read | read | read |
| `coder`（`coding`） | none | none | read | read | read | **none** | none | none | read | read |
| `coder`（`test-code`） | none | none | read | read | read | read（只读） | none | none | read | read |
| `fixer`（`coding` 返工） | none | none | read | read | read | **none** | read | none | read | read |
| `fixer`（`test-code` 返工） | none | none | read | read | read | read（只读） | read | none | read | read |
| 编排器 | read / write | read / write | read / write | read / write | read / write | read / write | read / write | read / write | read / write | read / write（封存时生成） |
| 人 | none | none | none | none | none | none | none | none | read | read |

- **`test.md` 对 `coding` 必须是 `none`**；对 `test-code` 只能是 `read`，不得 `write`（D-038）。
- 矩阵是权限**上限**；实际输入包仍由 `role.yaml.inputs` 与切片规则决定，角色不得自行扩大上下文（D-036、D-041）。
- `docs/` 下四份开发层规矩文件由人写；运行层角色只读（见 §9）。

## 6. 写入层校验清单（W1–W4）

校验顺序：**信封 schema → payload schema → C 写入校验 → 原子落盘**。任一步失败 = 该文档票 `FAILED`，不落半成品（D-039）。

校验器返回结构固定，可直接映射为代码：

```json
{"ok": false, "errors": [{"file": "artifacts/task.md", "rule": "W1", "path": "tasks[2].allowed-files", "message": "missing required field"}]}
```

### W1 必填字段缺失 → 拒写

- frontmatter 缺任一必填字段（`doc_id` / `type` / `doc_status` / `version` / `depends_on` / `author_role` / `created_at`）。
- 正文缺任一必填章节（proposal 四段、requirement 四段、spec 三段、design 三段、review 三段）。
- `task.md` 行缺 `id` / `kind` / `deps` / `design-section` / `test-cases` / `allowed-files`。
- `test.md` TC 块缺 TC ID / `requirement` / `preconditions` / `input` / `expected` / `deploy_cmd` / `probe_cmd`。
- `changelog.ndjson` 行缺任一必填字段。

### W2 枚举值不在封闭词表 → 拒写

- `type` ∈ §2 表；`doc_status` ∈ `draft|approved|frozen`；`author_role` ∈ §2 表。
- `kind` ∈ `coding|test-code`；`playbook` ∈ `coding.v1|test-code.v1`。
- `review` 结论 ∈ `PASSED|NOT_CONFIRMED`；`files_modified.change` ∈ `created|modified|deleted`。
- `changelog.status` ∈ `SUCCESS|FAILED|FIXED|ROLLBACK|HUMAN_ACCEPT`；`source` 固定 `code`。

### W3 出现未知字段 → 拒写

- frontmatter 出现未在 §2 / §3.7 定义的键。
- `task.md` 行内元数据出现未在 §3.5 表定义的键。
- `changelog.ndjson` 行出现未在 §3.9 表定义的键。
- 禁止“忽略多余字段”；未知字段一律视为契约违约。

### W4 锚点 / 引用不存在 → 拒写

- `design-section` 指向的编号在 `design.md` 中不存在或不唯一。
- `test-cases` 指向的 TC ID 在 `test.md` 中不存在。
- `depends_on` 指向的产物不存在，或 `@version` 与目标产物当前 `version` 不一致。
- `task.md` 的 `deps` 指向不存在的任务项 ID。
- `review/<task-id>.md` 的 `task_id` 不属于本 run。
- `allowed-files` 缺失或为空；产物路径不在 `runs/<run-id>/artifacts/` 下。
- run 内 `doc_id` / `TC ID` / 任务项 `id` 重复。
- `discussion.md` 缺 `## open_questions`；`claim` 的 `evidence` 为空。

## 7. 可脚本检查清单

三个检查器都返回退出码 0/1，并输出 `{file, rule, path, message}`。

### `check-schema`

- 文件路径与文件名必须在 §1 白名单内；除 `CHANGELOG.md` 外大小写必须小写（`CHANGELOG.md` 是唯一全大写例外）。
- Markdown frontmatter：W1 必填、W2 枚举、W3 未知字段、`version` 格式。
- `changelog.ndjson`：逐行 JSON 可解析；W1/W2/W3；`seq` 连续。
- `task.md`：行内元数据可解析；W1/W2/W3。
- `test.md`：TC 块字段完整；W1/W2。
- `discussion.md`：`## R<n>` / `### <role>-R<n>` 结构；W1。

### `check-vocab`

- `type`、`doc_status`、`author_role`、`kind`、`playbook`、review 结论、`change`、changelog `status`、`source` 全部落在 §2 / §3.5 / §3.7 / §3.9 的封闭词表。
- `require` / `require.md` 出现即失败（D-062）。
- 文档状态出现 `in_review` / `stale` / `archived` 即失败（D-061）。
- `outbox` 出现在任何产物路径即失败（D-064）。

### `check-refs`

- `depends_on`：目标存在；`@version` 与目标当前 `version` 一致；无环。
- `design-section`：在 `design.md` 标题中唯一存在。
- `test-cases`：每个 TC ID 在 `test.md` 中存在；每个 TC 至少被一个任务项引用。
- `task.md`：`deps` 目标存在；`allowed-files` 非空；`kind` 与 `test-cases` / `allowed-files` 组合合法。
- `review/<task-id>.md`：`task_id` 属于本 run；`review` 文件与任务项一一对应。
- `discussion.md`：`## open_questions` 存在；每条 `open_question` 五字段完整。
- `changelog.ndjson`：`task_id` / `ticket_id` 可在 `state.json` 找到；`commit` 存在；`files_modified` 与合并提交 diff 一致。

## 8. 版本、依赖与闭环

- **版本 = 内容哈希前 8 位**：规范化全文（含 frontmatter；UTF-8、LF、去尾部空白、移除 `version` 行）的 SHA-256，取前 8 位小写十六进制（D-069）。
- `depends_on: id@version`、`upstream` 引用（`proposal@<version>` 等）、输入包哈希三处使用**同一算法**；不引入递增计数器。
- 闭环依赖：

```text
discussion → proposal → requirement → spec → {design, test} → task → review/<task-id> → changelog
```

- `test.md` 必须先于 `task.md` 产出稳定 TC ID；`task.md` 同时依赖 `design@<version>` 与 `test@<version>`（D-049）。
- 文档失败重跑生成新版本；同一路径原子替换，旧版本不保留为文件（版本与哈希记入 `state.json` / `events.jsonl` 供审计）；下游 `depends_on` 必须指向当前版本；run 封存后全部冻结。

## 9. 开发层规矩文件（v1 四份）

| 文件（全路径） | 必填内容 | 规则 |
|---|---|---|
| `/docs/AGENTS.md` | 门禁命令 + 铁律 + 内链 | 根文件 ≤30 行；细节下推 `refs/` |
| `/docs/CONSTRAINTS.md` | ≤10 条编号红线 | 每条都是可判定的事实句，不写形容词 |
| `/docs/DECISIONS.md` | 每条 ADR 三段：决策 / 背景 / 放弃方案 | 只追加；放弃方案必填 |
| `/docs/CONTEXT.md` | 模块 → 路径 → 一句话职责 → 公开入口 | 全篇 ≤30 行；只存指针 |

- 本节与 §1–§8 的运行层契约不被修改；A1–A7 / B1–B5 的其余被推迟内容、模板、命名、校验与 `[rules]` 按项目选择性启用规范见 [spec-artifacts.md](spec-artifacts.md)（D-067、D-105）。
- 开发层四份全大写；运行层产物除 `CHANGELOG.md` 外全小写；`docs/` 下 `spec-*.md`、`README.md`、域文件保持现有命名（D-067）。
- 权限：这四份文件由人 `write`；编排器与七个运行层角色只 `read`；运行层不得写 `docs/`。

## 10. 决策索引

| 编号 | 一句话 |
|---|---|
| D-005 | v1 规矩文件与两层命名（命名段由 D-067 取代） |
| D-038 | 普通编码票不注入 `test_cases`；测试代码票只读注入 |
| D-039 | 文档票仍返回统一信封，`files_modified` 必空 |
| D-041 | 产物类型封闭词表；`changelog` / `discussion_summary` 代码生成 |
| D-042 | `task.md` 一行 = 任务项；票 = 一次执行器调用 |
| D-044 | `graph.json` 任务项字段与锚点 |
| D-045 | `task.md` 强制 `allowed-files` |
| D-046 | 文档状态 `doc:` 命名空间，独立判定 |
| D-049 | `spec → {design, test} → task`；`test.md` 先于 `task.md` |
| D-051 | 每次 run 产出 `proposal.md` |
| D-054 | 不设 proposal / 合并前审批 |
| D-058 | 配置错误分启动期 / 派发期 |
| D-060 | proposal 每次产出、无审批闸门；`决策依据` 取代 `Decision Request` |
| D-061 | 文档三态 `draft` / `approved` / `frozen`，仅编排器推进 |
| D-062 | 统一 `requirement.md`；`require` 废弃 |
| D-063 | `artifacts/` 平铺九类 + `review/<task-id>.md` |
| D-064 | 不引入 `outbox/`；结果落 `logs/<ticket-id>/result.json` |
| D-065 | `task.md` 静态清单，不写 `[x]` |
| D-066 | `discussion.md` 为第 9 份契约，追加式，必须含 `open_questions` |
| D-067 | 开发层四份全大写、运行层产物全小写；`tasks.md` ≠ `task.md` |
| D-068 | `changelog.ndjson` 真源 + `CHANGELOG.md` 派生物 |
| D-069 | 版本 = 内容哈希前 8 位，三处同一算法 |
| D-105 | v2 补齐 A1–A7 / B1–B5 规矩文件与 `[rules]` 按项目选择性启用边界 |
| D-106 | 规矩文件校验落入 `se.contracts`，不改写运行层 `doc_contracts.py` |
