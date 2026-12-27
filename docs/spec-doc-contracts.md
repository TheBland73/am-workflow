# spec · 文档契约层（C 域）

> 状态：C 域定稿（2026-12-11）；阶段 3.2 评价记录契约扩展（2026-12-19）｜ 依据：`DECISIONS.md` D-060 ~ D-069、D-105 ~ D-109；上游 D-005 / D-038 / D-039 / D-041 / D-042 / D-044 / D-045 / D-046 / D-049 / D-051 / D-054 / D-058 / D-068
> 本文件是运行层文档的**唯一契约**。其他域只引用本文件，不重复定义字段。评价记录的字段/枚举/规则模板以 [spec-evaluation.md](spec-evaluation.md) 为准；本文件只定义其运行目录归属、白名单、schema 引用、不可变、封存、清理与 UI 读取权限。
> 总原则：P1 一个概念只在一处定义；P2 能算出来的不存，必须存的只有一个写者；P3 改旧决策只追加新条目 + `supersedes`。

## 0. 范围与两层

C 域定义以下几类文件：

| 层 | 根路径 | 谁写 | 命名 | 本 spec 是否定义 |
|---|---|---|---|---|
| 开发层规矩文件 | `/docs/` | 人 | 全大写，仅四份 | 是（§9） |
| 运行层契约产物 | `runs/<run-id>/artifacts/` | 编排器（内容来自角色 payload 或纯代码） | 全小写（`CHANGELOG.md` 例外） | 是（§1–§8） |
| 运行层评价记录 | `runs/<run-id>/targets/`、`evaluations/`、`acceptances/` | 编排器 / `EvaluationRunner`（纯代码冻结与模板生成） | 全小写（`human-decisions/hd-NNNN.json|md` 等） | 是（§11 与 [spec-evaluation.md](spec-evaluation.md)） |

- **Windows 大小写不敏感**：不得靠文件名大小写区分两份文件；两层靠目录物理隔离；任何提及一律写全路径。
- `docs/` 下的 `spec-*.md`、`README.md`、域文件**不改名**；全大写规则只约束开发层四份规矩文件。
- `tasks.md`（开发层规矩文件，复数）与 `task.md`（运行层产物，单数）**不是同一个文件**；v1 运行层只定义 `task.md`，`tasks.md` 不进入运行层。
- `artifacts/proposal.md` 自阶段 3.2 起只保留为“当前可读副本”；评价与下游消费的冻结真源是 `targets/proposal-0001-rN.md`（§11）。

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

- `artifacts/` 下**只允许**上述文件与 `review/` 子目录；不得新增其他子目录或文件名。评价记录不放进 `artifacts/`，而放在运行级 `targets/`、`evaluations/`、`acceptances/`（§11）。
- `artifacts/proposal.md` 在新建 run 中仍作为初始 proposal 文档产出；自阶段 3.2 起它**只保留为当前可读副本**，每次方案修订后由运行器把新快照内容原子同步到该文件；评价与需求规格的冻结真源是 `targets/proposal-0001-rN.md` 快照及其哈希，不得把可变的 `artifacts/proposal.md` 当作唯一输入。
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

- `evaluator`（第 8 个角色）不是 `artifacts/` frontmatter 文档的作者；它只写评价记录 `evaluations/<eval-id>/reviews/<seat>.json`（`evaluation_review`），评价报告 `evaluation.md` 由程序按 `se.evaluation.report.v1` 生成（不套用本节的 artifacts frontmatter，见 §11 与 [spec-evaluation.md](spec-evaluation.md) §8）。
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
| `change-type` | string | 否 | `feature` / `improvement` / `fix` / `removal` | 可选展示分类；仅任务明确属于该类型时声明，不根据角色或重试猜测（D-119） |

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
| `deploy_cmd` | 是 | 真实可执行命令；轻量准备并快速退出，禁止启动常驻/后台服务（W5）；内联 `python -c <code>` 代码须通过静态语法检查（W2）与标准库导入检查（W7）；禁止固定端口字面量（W6） |
| `probe_cmd` | 是 | 真实可执行命令；退出码即判据；内联 `python -c <code>` 代码须通过静态语法检查（W2）与标准库导入检查（W7）；禁止固定端口字面量（W6） |

- `test.md` 必须先于 `task.md` 产出稳定 TC ID（D-049）。
- `deploy_cmd` / `probe_cmd` 中形如 `python -c <code>` / `python3 -c <code>`（含可执行文件路径与 `-c` 前选项）的内联 Python 代码，由与探针执行相同的命令拆分规则提取，仅用 `compile(code, "<test-probe>", "exec")` 做静态编译检查（不执行、不启动命令、不联网、不调用模型）；语法不合法时 `check-schema` 报 W2，`file=artifacts/test.md`、`path=tc.TC-xx.deploy_cmd` / `tc.TC-xx.probe_cmd`、`message` 指出 Python 语法错误。规划阶段 P-TEST 文档门禁复用同一校验，在冻结与派发 coding 任务前拒绝非法 `test.md`。合法单行分号语句、合法多行续行、无 `-c` 的 Python 命令与非 Python 命令不受影响。
- 标准库导入契约（确定性静态门禁，与 W2 同一 checker、P-TEST 门禁同样生效）：**W7**：`deploy_cmd` / `probe_cmd` 的内联 `python -c` 代码只能导入 Python 标准库顶层模块，允许的顶层导入根名限于 `sys.stdlib_module_names`、`sys.builtin_module_names` 与 `__future__`；用 AST 解析全部 `import` / `from ... import ...` 节点（含多行与续行），相对导入和其他非标准库顶层名报 W7，`path=tc.TC-xx.deploy_cmd` 或 `tc.TC-xx.probe_cmd`。禁止 `import cookiejar`、`from cookiejar import CookieJar` 等错误写法；正确写法为 `from http import cookiejar` 或 `import http.cookiejar`。内联探针应通过 HTTP、子进程或脚本文件使用项目代码，不得直接 import 项目模块或第三方模块；纯字符串/注释中的文本不误报，非 Python 命令不受影响；语法错误仍仅报 W2，不重复报 W7。检查仅做 AST/`sys` 集合判断，不执行、不导入、不启动子进程、不联网、不调用模型。
- HTTP 服务与端口契约（确定性静态门禁，与 W2 同一 checker、P-TEST 门禁同样生效）：
  - **W5**：`deploy_cmd` 仅做轻量准备并快速退出；若其内联 Python 调用 `subprocess.Popen`、`multiprocessing.Process`、`asyncio.create_subprocess_exec` 或 `asyncio.create_subprocess_shell`（含导入别名）启动常驻/后台服务，报 W5，`path=tc.TC-xx.deploy_cmd`，消息指出应改为只在 `probe_cmd` 内启动并在 `finally`/`atexit` 中清理。
  - **W6**：`deploy_cmd` / `probe_cmd` 中禁止固定端口字面量（如 `--port 8171`、`--port '8171'`、`--port=8171`、`port=8171`、`http://127.0.0.1:8171`、`http://localhost:8171`）；动态端口变量、`port=0` / `--port 0` 与运行时绑定（如 socket 绑定 `('127.0.0.1', 0)` 后取实际端口）必须通过。报 W6，`path=tc.TC-xx.deploy_cmd` 或 `tc.TC-xx.probe_cmd`。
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
| `title` | string | 否 | `task.md` 中的非空任务标题 | 供派生 Markdown 展示；旧记录缺省（D-119） |
| `change_type` | string | 否 | `feature` / `improvement` / `fix` / `removal` | 显式展示分类，与 `task.md` 的 `change-type` 同步；缺省不写入（D-119） |

- 只有已合并的编码票、编码票 `human_accept` 与 `ROLLBACK` 才进入；未合并的失败尝试与文档票 `accept` 不写 changelog（D-052、D-056、#35b）。

### 3.10 `CHANGELOG.md`

- 派生物，run 封存时由代码从 `changelog.ndjson` 汇总生成，只读，禁止手写（D-068）。
- 结构固定：`## [<run-id>]` + `### Added` / `### Changed` / `### Fixed` / `### Removed`。每条变更只占一行：`- <任务标题>（<task_id> · <commit 前 8 位>）`；空栏写 `- （无）`。主文档不罗列文件路径，任务标题与同一任务的多文件变更不再拆成多条（D-119）。
- `changelog.ndjson` 的 `title` / `change_type` 是可选可读元数据；显式 `change_type` 按 `feature→Added`、`improvement→Changed`、`fix→Fixed`、`removal→Removed` 归类。旧记录无显式类型时，`FIXED→Fixed`；否则含创建文件归 Added、非空且全为删除归 Removed、其余归 Changed。标题优先取同条记录；旧记录没有 `title` 时只读同 run 已封存的 `task.md` 补齐匹配 `task_id` 的标题，再缺失时才降级为任务 ID 或首个变更路径。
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
| `evaluator`（评价三席，共用一个模板） | read（冻结快照；非 artifacts 副本） | none | none | none | none | none | none | none | read | read |
| 编排器 | read / write | read / write | read / write | read / write | read / write | read / write | read / write | read / write | read / write | read / write（封存时生成） |
| 人 | none | none | none | none | none | none | none | none | read | read |

- **`test.md` 对 `coding` 必须是 `none`**；对 `test-code` 只能是 `read`，不得 `write`（D-038）。
- `evaluator` 的 `evaluation_review` 输出不进入 `artifacts/` 九类产物，而作为正式评审记录写入 `evaluations/<eval-id>/reviews/<seat>.json`（`requirement` / `feasibility` / `delivery` 三席，`evaluation_review`）；三席共用同一 `evaluator` 角色模板，不拆成三个角色。新增第 8 个角色 `evaluator` 不改变原七个运行层角色的 artifacts 读写权限。评价记录的写者/读者/白名单/不可变规则见 §11。
- 矩阵是权限**上限**；实际输入包仍由 `role.yaml.inputs` 与切片规则决定，角色不得自行扩大上下文（D-036、D-041）。
- `docs/` 下四份开发层规矩文件由人写；运行层角色只读（见 §9）。

## 6. 写入层校验清单（W1–W7）

校验顺序：**信封 schema → payload schema → C 写入校验 → 原子落盘**。任一步失败 = 该文档票 `FAILED`，不落半成品（D-039）。

校验器返回结构固定，可直接映射为代码：

```json
{"ok": false, "errors": [{"file": "artifacts/task.md", "rule": "W1", "path": "tasks[2].allowed-files", "message": "missing required field"}]}
```

### W1 必填字段缺失 → 拒写

- frontmatter 缺任一必填字段（`doc_id` / `type` / `doc_status` / `version` / `depends_on` / `author_role` / `created_at`）。
- 正文缺任一必填章节（proposal 四段、requirement 四段、spec 三段、design 三段、review 三段）。
- `task.md` 行缺 `id` / `kind` / `deps` / `design-section` / `test-cases` / `allowed-files`。
- `test.md` TC 块缺 TC ID / `requirement` / `preconditions` / `input` / `expected` / `deploy_cmd` / `probe_cmd`。规划阶段 P-TEST 文档门禁在冻结与派发 coding 任务前按同一 test.md 契约校验（W1–W7）：无 TC 块、非法或重复 TC ID、未知 TC 字段、任一必填 TC 字段缺失或为空，以及 W2/W5/W6/W7 静态规则命中均判 P-TEST 失败。
- `changelog.ndjson` 行缺任一必填字段。

### W2 枚举值不在封闭词表 → 拒写

- `type` ∈ §2 表；`doc_status` ∈ `draft|approved|frozen`；`author_role` ∈ §2 表。
- `kind` ∈ `coding|test-code`；`playbook` ∈ `coding.v1|test-code.v1`。
- `review` 结论 ∈ `PASSED|NOT_CONFIRMED`；`files_modified.change` ∈ `created|modified|deleted`。
- `changelog.status` ∈ `SUCCESS|FAILED|FIXED|ROLLBACK|HUMAN_ACCEPT`；`source` 固定 `code`。
- `test.md` 的 `deploy_cmd` / `probe_cmd` 内联 `python -c` 代码存在 Python `SyntaxError`（静态 `compile`，不执行）；规划阶段 P-TEST 门禁复用同一校验。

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

### W5 `deploy_cmd` 启动后台 / 常驻服务 → 拒写

- `deploy_cmd` 只做轻量准备并快速退出；禁止通过 `subprocess.Popen`、`multiprocessing.Process`、`asyncio.create_subprocess_exec`、`asyncio.create_subprocess_shell`（含导入别名）启动后台/常驻服务或留下后台进程（`ProbeRunner` 会等待整棵进程树退出，后台服务将导致超时）。
- 若 spec 定义 HTTP 服务，只能在 `probe_cmd` 内启动、等待就绪、执行断言，并在 `finally`/`atexit` 中关闭子进程（即使断言失败也先清理）。
- 报 W5，`file=artifacts/test.md`，`path=tc.TC-xx.deploy_cmd`。

### W6 固定端口字面量 → 拒写

- `deploy_cmd` / `probe_cmd` 禁止写死本地端口（含 8171–8177 或任何固定端口字面量）：`--port 8171`、`--port '8171'`、`--port=8171`、`port=8171`、`http://127.0.0.1:8171`、`http://localhost:8171` 等均拒绝。
- 必须在运行时获取空闲回环端口（如 socket 绑定 `('127.0.0.1', 0)` 后用 `getsockname()[1]` 取得实际端口再传给应用与客户端）；动态端口变量、`port=0` / `--port 0` 与运行时绑定必须通过。
- 报 W6，`file=artifacts/test.md`，`path=tc.TC-xx.deploy_cmd` 或 `tc.TC-xx.probe_cmd`。

### W7 内联 Python 导入非标准库 / 相对导入 → 拒写

- `deploy_cmd` / `probe_cmd` 的内联 `python -c` 代码只允许导入 Python 标准库顶层模块：`sys.stdlib_module_names`、`sys.builtin_module_names` 或 `__future__`；相对导入和其他非标准库顶层名一律报 W7。
- 通用拦截 `import cookiejar`、`import json,os,socket,cookiejar`、`from cookiejar import CookieJar`、别名导入与嵌套/惰性导入；放行 `from http import cookiejar`、`import http.cookiejar`、正常标准库多名称导入与 `from __future__ import ...`。
- 内联探针应通过 HTTP、子进程或脚本文件使用项目代码，不直接 import 项目模块；纯字符串/注释中的 `import` 文本不误报，非 Python 命令不受影响；语法错误仅报 W2，不重复报 W7。
- 报 W7，`file=artifacts/test.md`，`path=tc.TC-xx.deploy_cmd` 或 `tc.TC-xx.probe_cmd`。

## 7. 可脚本检查清单

三个检查器都返回退出码 0/1，并输出 `{file, rule, path, message}`。

### `check-schema`

- 文件路径与文件名必须在 §1 白名单内；除 `CHANGELOG.md` 外大小写必须小写（`CHANGELOG.md` 是唯一全大写例外）。
- Markdown frontmatter：W1 必填、W2 枚举、W3 未知字段、`version` 格式。
- `changelog.ndjson`：逐行 JSON 可解析；W1/W2/W3；`seq` 连续。
- `task.md`：行内元数据可解析；W1/W2/W3。
- `test.md`：TC 块字段完整；W1/W2（含 `deploy_cmd` / `probe_cmd` 内联 `python -c` 代码静态 Python 语法检查，路径 `tc.TC-xx.<field>`）；W5 `deploy_cmd` 后台/常驻服务启动模式；W6 `deploy_cmd`/`probe_cmd` 固定端口字面量；W7 `deploy_cmd`/`probe_cmd` 内联 Python 非标准库或相对导入。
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
discussion → goal（targets/goal.json）→ proposal r1 → 评价轮次 E1（evaluations/eval-0001/）→ 修改要求/作者回应 → proposal r2 → … → AcceptanceRecord（acceptances/）→ requirement → spec → {design, test} → task → review/<task-id> → changelog
```

- `test.md` 必须先于 `task.md` 产出稳定 TC ID；`task.md` 同时依赖 `design@<version>` 与 `test@<version>`（D-049）。
- 评价门阶段：`proposal` 每次修订生成新的冻结快照 `targets/proposal-0001-rN.md` 与新 `evaluations/eval-NNNN/` 目录；旧快照与旧轮次不覆盖；`artifacts/proposal.md` 只是当前可读副本；`P-REQUIREMENT` 只消费有效 `AcceptanceRecord`（`acceptances/acceptance-NNNN.json`）解析出的被接受版本。
- 文档失败重跑生成新版本；同一路径原子替换，旧版本不保留为文件（版本与哈希记入 `state.json` / `events.jsonl` 供审计）；下游 `depends_on` 必须指向当前版本；run 封存后全部冻结。评价记录（`targets/`、`evaluations/`、`acceptances/`）例外地按版本/轮次保留旧文件，永不原地覆盖。

## 9. 开发层规矩文件（v1 四份）

| 文件（全路径） | 必填内容 | 规则 |
|---|---|---|
| `/docs/AGENTS.md` | 门禁命令 + 铁律 + 内链 | 根文件 ≤30 行；细节下推 `refs/` |
| `/docs/CONSTRAINTS.md` | ≤10 条编号红线 | 每条都是可判定的事实句，不写形容词 |
| `/docs/DECISIONS.md` | 每条 ADR 三段：决策 / 背景 / 放弃方案 | 只追加；放弃方案必填 |
| `/docs/CONTEXT.md` | 模块 → 路径 → 一句话职责 → 公开入口 | 全篇 ≤30 行；只存指针 |

- A1–A7 / B1–B5 的其余内容一律标 v2，不再合并进 `AGENTS.md`（D-067）。
- 开发层四份全大写；运行层产物除 `CHANGELOG.md` 外全小写；`docs/` 下 `spec-*.md`、`README.md`、域文件保持现有命名（D-067）。
- 权限：这四份文件由人 `write`；编排器与八个运行层角色（含 `evaluator`）只 `read`；运行层不得写 `docs/`。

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

## 11. 运行层评价记录目录契约（阶段 3.2，D-105 ~ D-109）

> 本节定义评价记录在运行目录中的归属、白名单、schema 引用、不可变、哈希、原子写、封存、清理与 UI 读取权限。记录字段、枚举、规则与报告模板以 [spec-evaluation.md](spec-evaluation.md) 为唯一权威；这里不重复字段表。

### 11.1 布局与目录白名单

运行目录新增三个合法运行级目录（与 `artifacts/` 并列，不属于 `artifacts/`）：

```text
runs/<run-id>/
  targets/
    goal.json
    proposal-0001-r1.md
    proposal-0001-r2.md
  evaluations/
    eval-0001/
      plan.json
      request.json
      input-snapshot.json
      reviews/{requirement,feasibility,delivery}.json
      decision.json
      evaluation.md
      revision-request.json
      author-response.json
      author-draft.json        # temporary segmented-author checkpoint, not a formal record
      human-decisions/hd-0001.json
      human-decisions/hd-0001.md
    eval-0002/...
  acceptances/
    acceptance-0001.json
```

- 运行目录合法顶层白名单：`manifest.json`、`state.json`、`events.jsonl`、`graph.json`、`layout.json`、`artifacts/`、`logs/`、`quarantine/`、`control/`、`project/`、`targets/`、`evaluations/`、`acceptances/`。
- `targets/` 只允许 `goal.json` 与方案快照 `proposal-<id>-r<N>.md`；`evaluations/<eval-id>/` 只允许上表列出的文件与 `reviews/`、`human-decisions/` 两个子目录；`acceptances/` 只允许 `acceptance-NNNN.json`。`author-draft.json` 仅是由运行器校验并清理的临时作者分段断点，不是正式记录、不进入哈希链或报告；不得把这些文件写进 `artifacts/`。
- `artifacts/` 白名单保持 §1 不变；`artifacts/proposal.md` 只保留为**当前可读副本**，不是冻结快照，不得作为评价或需求消费的唯一依据。
- 未知文件 / 未知子目录不读取、不写入；`check-schema` 对评价目录执行同样的路径与命名白名单校验（全小写，`human-decisions/hd-NNNN.json|md` 等）。

### 11.2 schema 与校验引用

- 11 个持久化记录 kind 与 schema 版本固定：`goal_snapshot`（`se.evaluation.goal.v1`）、`proposal_revision`（`se.evaluation.proposal_revision.v1`）、`evaluation_plan`（`se.evaluation.plan.v1`）、`evaluation_request`（`se.evaluation.request.v1`）、`input_snapshot`（`se.evaluation.input_snapshot.v1`）、`review`（`se.evaluation.review.v1`）、`decision`（`se.evaluation.decision.v1`）、`revision_request`（`se.evaluation.revision_request.v1`）、`author_response`（`se.evaluation.author_response.v1`）、`human_decision`（`se.evaluation.human_decision.v1`）、`acceptance_record`（`se.evaluation.acceptance_record.v1`）；嵌入的 `Finding` 另有 `validate_record("finding", ...)`。
- 正式保存的三份评审、决定、修改要求、作者回应、人工决定与接受记录必须按声明 schema 校验；`se.evaluation.validate_record(kind, record)` 是机器校验入口，非法字段/枚举/版本/跨字段约束一律拒绝（`EvaluationContractError`，`ValueError` 子类）。
- 临时 `author-draft.json` 不走正式记录 `validate_record`，由运行器每次恢复时做严格结构与绑定校验（版本、轮次身份、待修订父修订、原方案哈希、片段总数/位置/标题/原哈希、规范 JSON 类型与字符预算）；整数不得以浮点代替，每段正文须为非空字符串且不超过绑定预算。损坏断点不跳过、不重置，保留原字节并按合同失败；其内容不可替代 `author-response.json` 或任何冻结快照，正式落盘仍走 `validate_record` 与不可覆盖原子写。
- 评价报告 `evaluation.md` 不使用 §2 的 artifacts frontmatter，而使用固定模板 `se.evaluation.report.v1` 的 YAML 头（`report_type` / `report_version` / `evaluation_id`）与固定八节（见 [spec-evaluation.md](spec-evaluation.md) §8）；`human-decisions/hd-NNNN.md` 固定标题 `# 人工决定报告` 与五节。`check-schema` 对二者执行固定模板契约检查，不套用 `task.md` / `design.md` 的 W1–W4 规则。
- 字段表与字段级校验见 `spec-evaluation.md` §4（GoalSnapshot / ProposalRevision / EvaluationPlan / EvaluationRequest / InputSnapshot / Review / Finding / Decision / RevisionRequest / AuthorResponse / HumanDecision / AcceptanceRecord）；本节不复制第二份字段定义（P1）。

### 11.3 哈希与不可变性

- 内容哈希：文本 `content_hash(text)` 先归一 `\r\n`/`\r` 为 `\n`，UTF-8 + SHA-256 hex，返回 `sha256:<64hex>`；规范 JSON 哈希 `canonical_hash(value)` 按 `json.dumps(ensure_ascii=False, sort_keys=True, separators=(",", ":"))` + UTF-8 + SHA-256 返回同一格式；`version_of(value)` 为 canonical hash 前 8 位。
- 所有冻结与正式记录（`targets/`、`evaluations/` 下 `plan.json` / `request.json` / `input-snapshot.json` / `reviews/` / `decision.json` / `evaluation.md` / `revision-request.json` / `author-response.json` / `human-decisions/`、`acceptances/`）写入后**不可变、不可覆盖**；同一轮重跑不覆盖旧轮次，方案新修订不改写旧快照字节。临时 `author-draft.json` 是唯一可随分段进度更新并在正式回应/快照确认后删除的评价目录文件，不属于上述冻结与正式记录。
- 写入采用同目录临时文件 + `fsync` + 原子替换；目标已存在且内容 canonical 相同幂等返回，不同内容抛 `EvaluationContractError` / `ImmutabilityError`（`ValueError` 子类）。`artifacts/proposal.md` 当前可读副本可原子覆盖为新快照内容，但哈希校验只看 `targets/` 冻结快照。
- 每条阻断项可追溯到具体方案修订、目标锚点或规则依据；每个决定可追溯到同轮评审与计划/规则版本。

### 11.4 封存、manifest 与清理

- `manifest.json` 冻结评价元信息：`{"cycle_id": "ecycle-0001", "policy_version": "se-evaluation-policy-v1", "template_version": "se.evaluation.report.v1", "checklist_version": "se-evaluation-checks-v1", "max_revisions": <config>}`；`manifest.sealed_at` 非空即封存（G-69），封存时最后写入 `sealed_at`，之后不得新增或修改 `targets/`、`evaluations/`、`acceptances/` 中任何文件；编排器拒绝启动已封存 run；UI 写端点返回 `409 RUN_SEALED`。
- run 完成/失败时才封存；评价等待人工决定时 run 为 `needs_human` / `paused`，不封存，常驻模式继续等待 `evaluation-decision`。
- 清理（`se gc`）只删除已 sealed 的整 run 目录（含 `targets/`、`evaluations/`、`acceptances/`）；不按文件清理、不裁剪历史轮次、不删除未 sealed run；未封存 run 永远不删。
- 封存后评价记录只读；历史报告与旧轮次按当时模板版本与记录保存，不能热替换模板或手改文件。
- 新运行完成作者修订后会清理临时断点；历史已封存 run 的目录保持原样，封存操作不改写既有评价文件。

### 11.5 UI / F 域读取白名单

- F 域后续（阶段 4）只读白名单扩展：`runs/<run-id>/targets/`、`runs/<run-id>/evaluations/`、`runs/<run-id>/acceptances/`；允许读取的内容为冻结快照、`evaluation.md`、`reviews/<seat>.json`、`decision.json`、`revision-request.json`、`author-response.json`、`human-decisions/`、`AcceptanceRecord` 与 `plan.json` / `request.json` / `input-snapshot.json`；只读展示，不修改任何评价记录。
- F 仍只读 `state.json` / `graph.json` / `events.jsonl` / `manifest.json` / `artifacts/` / `logs/` / `quarantine/` / `control/rejected/`；评价展示的数据来源同时包含 `state.evaluation` 与上述只读目录；页面不得从事件重放猜正式决定，不调用评审模型，不把按钮当已生效决定。
- 阶段 4 之外（v1）不改 UI/页面；仅锁定只读白名单与展示数据要求（详见 `spec-ui.md` §2.1 / §1.2）。
