# spec · 执行层（E 域）

> 状态：E 域定稿（2026-12-11）｜ 依据：`DECISIONS.md` D-023 ~ D-041
> 与 [spec-runtime.md](spec-runtime.md) 的关系：本文件是 E 域独立 spec；B+E 合并视图保留在 spec-runtime.md，E 部分以本文件为准。
> 本文件只写已拍板的内容。跨域未定项集中在最后一节「仍待定」，不作推测。

## 1. Problem Statement

运行时骨架（B 域）已经能起子进程、存状态、隔离 worktree、收结果；但它回答不了执行层的问题：**谁在干活、每个角色能碰什么、拿到什么、必须交回什么、凭什么相信它做完了。**

没有这一层，每张票都会各自发明一套角色定义、输入格式和“我改好了”的自述：
- 角色与装备散落在 prompt 里，加一个角色或换一个 harness 要牵动多处；
- 输入靠“把整个项目塞进 prompt”，agent 自行扩大上下文，`test.md`、`design.md` 的精准切片失效；
- 输出是自由文本，编排器无法校验、返工无法定位、UI 无法结构化展示；
- 文档流水线（proposal → requirement → spec → {design, test} → task → review）和讨论阶段没有统一的输入/输出契约，八份流水线产物 + `discussion.md` 无法互相喂养；
- agent 自报“完成”会进入判定链，熔断和返工不再是纯代码。

E 域要给出的，是一套**可校验、可复现、可替换**的执行层契约：八个固定角色（含第 8 个角色 `evaluator`）、四种票型、一张 `role.yaml` 总表、八名切片段封闭词表、统一输出信封、编排器派生状态，以及规则化的讨论阶段。

## 2. Solution

- **八个固定角色，一角色一目录**：`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`。目录名 = 角色代码 = `agent_role`，一律小写。每个目录含 `role.yaml`、`prompt.md`、`output.schema.json`。`evaluator` 是第 8 个角色（D-105），原有七个角色行为保持不变。
- **四种票型**：`coding`（普通编码票）、`test-code`（测试代码票）、`doc`（文档票）、`discussion`（讨论发言票）。票型决定执行器类别：`coding` / `test-code` → `cli`；`doc` / `discussion` → `direct`。
- **`role.yaml` 一张总表**：`executor` / `harness` / `model.direct|model.cli` / `capabilities` / `inputs` / `outputs` / `skills`。未知字段、未知枚举、未知切片名、未知能力、未知 skill、缺失 harness adapter 一律启动即拒绝。
- **输入包 = 声明式切片段 + 代码拼装**：八名封闭词表 `ticket` / `design_section` / `test_cases` / `discussion_transcript` / `prior_diff` / `prior_evidence` / `upstream` / `diff`；`allowed_files` 不单列，作为 `ticket` 在编码票下的强制字段。`only_for` 只承载票型，`rework` 走独立 `mode`。
- **输出 = 统一信封 + 角色载荷**：所有角色、两种执行器返回同一 `{files_modified, evidence, payload, self_report}`；文档票的 `files_modified` 必须为空数组；`payload` 是唯一落盘内容；`status` 由编排器按退出码、diff、探针与 schema 校验派生，agent 自述只进日志。
- **讨论阶段结构化**：`pm` / `architect` / `planner` 固定视角，每轮每人一条 `{claim, evidence, risk, response_to, stop}`；无证据的 claim 判无效；规则终止；未收敛以 `open_questions` 收尾。
- **不引入角色变体**：角色数为 8 个固定角色（D-105 将原七角色扩展出第 8 个角色 `evaluator`，原七角色行为不变）；`reviewer` 即 SQA 岗位，v1 直接绑强模型；票级 `model` 覆盖保留为逃生口，但无内置门依赖。
- **评价角色与三席**：`evaluator` 使用 `direct` 执行器、`capabilities: []`、输出类型 `evaluation_review`；评价门固定三个评审席位 `requirement`（需求与范围）、`feasibility`（技术可行性与风险）、`delivery`（交付与验证），三席共用同一个 `evaluator` 角色模板下的三套独立视角提示词块，不拆成三个角色；`pm` 输出增加 `goal`（`P-GOAL` 目标快照）。详见 [spec-evaluation.md](spec-evaluation.md)。

## 3. User Stories

1. 作为系统开发者，我想要八个固定角色各有独立 prompt 与配置，以便分工是看得见的，而不是一个万能 agent 换帽子。
2. 作为配置维护者，我想要每个角色是一个目录，以便加角色、换 harness 只动一处，不牵动别的角色。
3. 作为配置维护者，我想要角色代码一律小写且与目录名完全一致，以便 Windows 大小写不敏感的文件名不会把 `Reviewer` 和 `reviewer` 落成同一个目录。
4. 作为编排器，我想要 `role.yaml` 拒绝未知字段，以便拼写错误不会静默失效。
5. 作为编排器，我想要启动时校验 `roles/` 下恰好八个角色目录，以便缺角色、多角色、拼错名在开跑前就失败。
6. 作为安全审查者，我想要能力必须来自封闭词表，以便拼写错误不会悄悄扩权或撤权。
7. 作为安全审查者，我想要 `direct` 角色的 `capabilities` 必须为空，以便纯模型角色不能声明 `shell` / `network`。
8. 作为成本控制者，我想要 `network` 默认不授予，以便编码 agent 不会随手联网装包。
9. 作为 harness 接入者，我想要 `harness` 是自由字符串并由 adapter 注册表解析，以便加一个 harness 只加 adapter、不改核心代码。
10. 作为编排器，我想要缺失 harness adapter 时启动失败，以便角色不会跑在一个未实现的 harness 上。
11. 作为配置维护者，我想要 `model.direct` 与 `model.cli` 分开，以便 API 模型 id 和 harness 模型名不会混用。
12. 作为编排器，我想要票级模型覆盖沿用同一命名空间，以便 CLI 票不能携带 API 模型 id，direct 票也不能携带 harness 模型名。
13. 作为编排器，我想要票型决定执行器类别，以便 direct 角色永远不会被派到编码票。
14. 作为编排器，我想要票级覆盖只能在同类内换 harness，以便“写文件必须走 CLI”的边界不被绕开。
15. 作为 Coder，我想要 `design_section` 与 `allowed_files` 进入输入包，以便我只看到相关设计，且不能写白名单之外的文件。
16. 作为测试代码票的 Coder，我想要 `test_cases` 进入输入包，以便我能照着 `test.md` 写测试代码。
17. 作为普通编码票的 Coder，我不想要 `test_cases` 被注入，以便我不能针对验收用例写特判。
18. 作为 Fixer，我想要 `prior_diff` 与 `prior_evidence` 在 `mode: rework` 下进入输入包，以便我能看到上一次失败，而不是重读整个项目。
19. 作为编排器，我想要 `mode: rework` 与 `only_for` 分开，以便“返工”这个重试模式不会被误当成一种票型。
20. 作为 Reviewer，我想要当前这次尝试的 `diff` 切片段，以便我审的是实际改动，而不是上一轮返工前的 diff。
21. 作为 PM / Architect / Planner / Tester，我想要 `upstream` 切片段按产物引用给我上一阶段的文档，以便文档流水线不用把整个 `artifacts/` 塞进上下文。
22. 作为编排器，我想要 `upstream` 引用带哈希，以便输入包可复现、可审计。
23. 作为编排器，我想要必需切片段缺失时拒绝派发，以便 agent 不会在缺材料的情况下开跑。
24. 作为讨论发起者，我想要在派发第 1 轮发言前注入 `discussion_transcript` 占位，以便“第 1 轮无上一轮记录”由产生方负责，而不是让校验器开例外。
25. 作为讨论参与者，我想要每条发言是 `{claim, evidence, risk, response_to, stop}`，以便讨论可被程序逐轮渲染和定位。
26. 作为讨论参与者，我想要没有 `evidence` 的 `claim` 判无效，以便没有依据的意见不能驱动方案。
27. 作为编排器，我想要讨论终止由规则判定（轮数上限 / 无新增风险 / 结构化喊停），以便轮数与收敛可复现。
28. 作为人，我想要讨论未收敛时留下 `open_questions`，每条写明问题、各方立场、默认选择、复查触发条件与复查人，以便分歧不被假装解决。
29. 作为编排器，我想要 `discussion_summary` 映射到 `artifacts/discussion.md`，以便 F 域按轮渲染讨论过程。
30. 作为编排器，我想要所有角色返回同一信封，以便校验、返工、熔断和 UI 都不按角色分支。
31. 作为文档票执行器，我想要仍返回信封但 `files_modified` 为空数组，以便契约统一，同时任何“我改了文件”的声明都是硬失败。
32. 作为编排器，我想要 `payload` 是唯一落盘内容，以便落盘时机、路径与校验顺序集中在一处。
33. 作为 Reviewer，我想要分项 rubric 放进 `payload`，以便结构化证据不被公共信封限制。
34. 作为验收者，我想要票状态由退出码、diff、探针和 schema 校验派生，以便 agent 自述永远不进判定链。
35. 作为审计者，我想要 `self_report` 单独留存，以便复盘时能看到 agent 说了什么，又不影响结论。
36. 作为 Coder，我想要需要测试代码时以编码票实现 `test.md`，以便测试代码也受白名单、worktree 与 diff 校验约束。
37. 作为配置维护者，我想要 skill 全局共享在 `skills/<name>/SKILL.md`，以便同名技能只有一份，不用每个角色复制。
38. 作为编排器，我想要引用不存在的 skill 时启动失败，以便角色不会挂着一个空技能目录跑。
39. 作为系统开发者，我想要不引入角色变体，以便 `agent_role` 保持 8 个固定角色代码之一、图节点保持资源无关。
40. 作为 Reviewer，我想要默认绑强模型，以便 SQA 审查质量不需要额外造一个 `senior-qa` 角色。
41. 作为编排器，我想要 `outputs` 是封闭产物类型词表，以便 C 域能认领、F 域能展示每一份产物。
42. 作为编排器，我想要 `changelog` 与 `discussion_summary` 由代码生成、不归任何角色，以便它们不能被模型手写或伪造。
43. 作为人，我想要 run 启动时把 `roles/` 快照进 `manifest.json`，以便 run 期间修改角色配置只影响下一次 run。
44. 作为 F 域，我想要从 `role.yaml` 直接读出每个角色的 `{executor, harness, model, capabilities, inputs, outputs, skills}`，以便不用硬编码装备表。
45. 作为编排器，我想要 `allowed_files` 是编码票 `ticket` 的强制字段，以便角色配置永远不会把白名单弄丢。
46. 作为测试作者，我想要切片段词表封闭在八名，以便未知切片名在启动时就失败，不会悄悄漂移。
47. 作为测试作者，我想要角色目录名与八角色枚举严格校验，以便目录拼写错误在启动时被抓到。
48. 作为系统开发者，我想要 E 域有独立 spec，以便改执行层时不用重读整个运行时骨架。
49. 作为评价门维护者，我想要 `evaluator` 作为第 8 个角色且三席共用同一角色模板，以便文档评审与编码 `reviewer` 职责分离，同时不把三个视角扩成三个角色。

## 4. Implementation Decisions

### 4.1 角色与角色目录

v1 角色集为八个固定角色（D-105 在历史七角色基础上新增第 8 个角色 `evaluator`；原七角色行为不变），角色代码一律小写：

| 角色代码 | 展示名 | executor | 默认 harness | model 命名空间 |
|---|---|---|---|---|
| `pm` | PM | `direct` | — | `model.direct` |
| `architect` | Architect | `direct` | — | `model.direct` |
| `planner` | Planner | `direct` | — | `model.direct` |
| `coder` | Coder | `cli` | `claude` | `model.cli` |
| `tester` | Tester | `direct` | — | `model.direct` |
| `reviewer` | Reviewer | `direct` | — | `model.direct` |
| `fixer` | Fixer | `cli` | `claude` | `model.cli` |
| `evaluator` | Evaluator | `direct` | — | `model.direct` |

- 目录结构：`roles/<role>/role.yaml` + `prompt.md` + `output.schema.json`。
- 目录名 = 角色代码 = `agent_role`。启动时校验 `roles/` 下恰好八个目录，名字必须在八角色枚举内；`Reviewer` / `reviewer` 这类大小写差异视为非法（Windows 上会落成同一目录）。
- 角色是岗位定义，可被多个执行实例占用；图节点只引用 `agent_role`，不带模型、不带执行器。
- 加角色 = 加目录；v1 角色集固定为 8 个（历史七角色 + 第 8 个角色 `evaluator`）；后续新增角色仍需新决策，不在本 spec 内。
- `evaluator` 的内部视角：三个固定评审席位 `requirement`（需求与范围）、`feasibility`（技术可行性与风险）、`delivery`（交付与验证）共用同一个 `evaluator` 角色模板与同一套输出 schema（`evaluation_review`），`roles/evaluator/prompt.md` 用三个独立标记块分别承载三席视角说明；三席独立调用、同轮彼此不可见。详见 [spec-evaluation.md](spec-evaluation.md) §2。

### 4.2 `role.yaml` 总表

`role.yaml` 是唯一的配置契约。未知字段、未知枚举值一律启动即拒绝，不允许“忽略多余字段”。

```yaml
# roles/<role>/role.yaml   目录名 = 角色代码，必须是八角色之一
executor: cli | direct      # 必填
harness: <string>           # cli 角色可选，缺省用 default_harness；direct 角色不得出现
model:
  direct: <model-id>        # direct 角色只能声明这一支
  cli: <harness-model>      # cli 角色只能声明这一支
capabilities:               # 默认 []
  - fs:read
  - fs:write
  - shell
inputs:                     # 必填
  - name: ticket
  - name: design_section
    optional: true
  - name: test_cases
    only_for: [test-code]
  - name: prior_diff
    optional: true
    mode: rework
outputs: [...]              # 必填；文档角色列产物类型，编码角色 []
skills: [...]               # 可选；缺省为空集
```

字段规则：

- **`executor`**：`cli | direct`，必填。角色只能声明一个类别。
- **`harness`**：自由字符串，cli 角色可选；缺省用全局 `default_harness`（v1 `claude`），direct 角色不得出现。启动时校验 adapter 注册表（`runtime/_internal/harness_registry.py` 的 `HARNESS_SPECS`，公开入口 `se.runtime.harness_names()`）存在该 harness，缺失即拒绝启动（D-111）。新增 harness 只加一条 `HarnessSpec` + 能力映射 + 测试/文档，不改核心代码；注册表只接受通过 D-010 四条验收（非交互、cwd、退出码 + 结果、日志路径；清单与验法见 `docs/harness-adapters.md`）的实现。当前已注册三个真实 harness：`claude`、`pi`（1.8.0 基线）、`dsh`（0.3.0-rc.3 基线）（D-114）。安装/最低兼容版本前检（D-113）在 run 创建前与编码票派发前执行：失败抛 `HarnessError`（`kind` ∈ `not_installed` / `version_incompatible` / `launch_failed`），不建 run、不烧 attempt；版本写入 `manifest.json` 的 `versions.harness` 与 `run_started` 事件的 `harness` 字段。**模型注入按角色声明的 harness 归属**：只有 `role.harness == [harness] default`（执行器实际选中的 harness）时才注入 `role.model.cli`；不一致时用目标 harness 自身默认模型、operator 用 `<name>_args` 覆盖（D-115）。stdout 回退只认最终消息/最终事件并要四键完整信封（D-116）。
- **`model`**：必填对象，分 `direct` / `cli` 两支。direct 角色只能声明 `model.direct`（模型 id 直传 API）；cli 角色只能声明 `model.cli`（模型名作为参数传给 harness，名字空间由 harness 决定）。另一支出现即拒绝。票级覆盖沿用同一命名空间。
- **`capabilities`**：默认 `[]`。必须来自封闭能力词表 `fs:read` / `fs:write` / `shell` / `network` / `mcp:<name>`；未知词条启动即拒绝。`direct` 角色必须为 `[]`。v1 所有角色默认不授予 `network`；`coder` / `fixer` 只有 `fs:read` / `fs:write` / `shell`。MCP 只作为 `mcp:<name>` 词条，v1 恒空，删除独立 `mcp:` 字段。各 harness 的映射由 adapter 完成（D-025 / D-112）：`claude` → `--allowedTools`、`pi` → `--tools`（空能力 → `--no-tools`，并固定 `--no-mcp`）、`dsh` → `--permission-mode`（含 `fs:write` 或 `shell` → `workspace-write`，否则 `read-only`）；`skills` 不在能力词表内，v1 不映射成 harness 旗标（D-112，详见 `docs/harness-adapters.md`）。
- **`inputs`**：必填。每项 `{name, optional?, only_for?, mode?}`。
  - `name` 必须来自八名封闭词表：`ticket` / `design_section` / `test_cases` / `discussion_transcript` / `prior_diff` / `prior_evidence` / `upstream` / `diff`；未知切片名启动即拒绝。
  - `optional` 默认 `false`；适用票型下切片缺失且未标 `optional` → 拒绝派发。
  - `only_for` 只承载票型 `coding` / `test-code` / `doc` / `discussion`；`rework` 是模式，走独立 `mode` 字段，不得混入 `only_for`。
  - `allowed_files` 不单列为切片，作为 `ticket` 在 `coding` / `test-code` 票下的强制字段，始终注入；角色不得声明或关闭。
- **`outputs`**：必填，可为空数组 `[]`。必须是封闭产物类型词表 `proposal` / `requirement` / `spec` / `design` / `task` / `test` / `review` / `goal` / `evaluation_review` / `changelog` / `discussion_summary` 的子集；未知值启动即拒绝。`changelog` 与 `discussion_summary` 是代码生成产物，不归任何角色；`goal` 与 `evaluation_review` 是角色载荷（分别归 `pm` 与 `evaluator`），不是代码生成产物。`outputs` 只声明产物类型；payload 结构固定由同级 `output.schema.json` 定义（每角色一份文件；`coder` 与 `fixer` 的字段可以相同）。
- **`skills`**：可选，缺省为空集。全局共享 `skills/<name>/SKILL.md`，`role.yaml` 只引用名字；同名技能只允许一份，不得每角色复制；引用不存在的 skill 启动即拒绝。v1 八个角色 `skills` 为空集，机制就绪。
- **必填与默认**：必填 `executor` / `model` / `inputs` / `outputs`（`outputs` 可为空数组）；默认 `capabilities=[]`、`inputs.optional=false`、`skills=[]`；cli 角色 `harness` 缺省用全局 `default_harness`（v1 `claude`）。

### 4.3 票型与执行器解析

票型枚举与执行器类别：

| 票型 | 含义 | executor 类别 |
|---|---|---|
| `coding` | 普通编码票：改被试项目代码，不写测试代码 | `cli` |
| `test-code` | 测试代码票：按 `test.md` 写测试代码文件 | `cli` |
| `doc` | 文档票：产出判断或文本，不改被试项目文件 | `direct` |
| `discussion` | 讨论发言票：讨论阶段的一次结构化发言 | `direct` |

角色与可承接票型（启动校验用）：

| 角色 | 可承接票型 |
|---|---|
| `pm` | `doc` / `discussion` |
| `architect` | `doc` / `discussion` |
| `planner` | `doc` / `discussion` |
| `tester` | `doc` |
| `reviewer` | `doc` |
| `coder` | `coding` / `test-code` |
| `fixer` | `coding` / `test-code`（仅 `mode: rework`） |
| `evaluator` | `doc`（仅评价门的三席评审调用） |

- 票型决定执行器类别，`role.yaml.executor` 只声明该角色的默认类别；启动时校验角色可承接的票型与 executor 一致。
- 票级覆盖只能在同类内更换 `harness`（如 `claude` ↔ `pi`），不允许跨类别改 `executor`。
- 编码票（`coding` / `test-code`）在独立 worktree 中执行，受 `allowed_files` 白名单与事后 `git diff` 校验；文档票（`doc` / `discussion`）不开 worktree、不产生 git 改动。

### 4.4 输入包与切片段

派发时生成 `input.md`（人读）与 `input.json`（机器读），内容一致，写入票记录并参与输入哈希。

**八名切片段封闭词表**：

| 切片段 | 来源 | 适用 |
|---|---|---|
| `ticket` | 票本身及元数据；编码票下含强制字段 `allowed_files` | 全部 |
| `design_section` | `design.md` 对应小节（按票的 `design-section` 锚点） | 按角色声明 |
| `test_cases` | `test.md` 对应 TC 段（按票的 `test-cases` 锚点） | 由角色声明：Coder 只对 `test-code` 票声明，Reviewer 对所有 review 票声明 |
| `discussion_transcript` | 当前 `artifacts/discussion.md` 全文 | 仅 `discussion` 票 |
| `prior_diff` | 上一轮尝试的 `git diff` | 仅 `mode: rework` |
| `prior_evidence` | 上一次尝试的 `evidence` | 仅 `mode: rework` |
| `upstream` | 按票元数据的产物引用列表（如 `discussion_summary@hash` / `proposal@hash` / `requirement@hash` / `spec@hash` / `design@hash`）抽取 | 文档流水线角色 |
| `diff` | 当前这次尝试的 `git diff` | `reviewer` 等需要审改动的角色 |

规则：

- 必需切片段缺失，或锚点在 C 域产物里找不到 → **拒绝派发**，记配置错误，**不消耗重试次数**。
- `only_for` 只写票型；`mode` 只写 `rework`；两者不得混用。
- `upstream` 引用必须带哈希；输入包据此可复现、可审计。
- `diff` 与 `prior_diff` 不得混用：`diff` 是当前尝试的改动，`prior_diff` 是返工前的上一轮改动。
- **第 1 轮讨论**：`discussion_transcript` 对 `discussion` 票必需；发起者（DiscussionRunner / 编排器）在派发前注入固定占位（如“第 1 轮，无上一轮记录”）。校验器不对空历史开例外；切片缺失即拒绝派发。
- `allowed_files` 收进 `ticket`：编码票的 `ticket` 切片必须包含 `allowed_files`，编排器始终注入；角色配置不得声明或关闭它。票记录中同时保留一份供 `git diff` 校验。
- agent 不得自行扩大上下文：执行器只拿到拼装好的包；`input.json` 里没有的产物路径不应出现在提示中。

### 4.5 输出契约与派生状态

**统一信封**（所有角色、两种执行器共用，唯一 schema）：

```json
{
  "files_modified": [
    {"path": "src/memory.py", "change": "created|modified|deleted"}
  ],
  "evidence": [
    {"type": "probe|diff|log|review", "ref": "TC-01 / commit / 路径", "summary": "一句话"}
  ],
  "payload": {},
  "self_report": "自由文本，只进日志与 UI"
}
```

- 信封**不含** `status`，也**不含** `next`。
- 文档票（`doc` / `discussion`）仍返回完整信封，但 `files_modified` 必须为空数组；非空即契约违约。
- `payload` 由 `roles/<role>/output.schema.json` 校验；文档票在 payload 校验通过后还要过 C 域写入校验。
- 直调模型失败以 `ProviderError` 保留 `kind`、`status_code`、`message`、`attempts`、`finish_reason`；`finish_reason = "length"`（Anthropic `stop_reason = "max_tokens"` 归一为 `length`）表示输出被 `max_tokens` 截断，按 `contract` 失败处理。评价校验将该结构化 `provider_error` 写入票与 `ticket_finished`，并将可区分原因写入 `ticket.error` / `outcome_derived.reason`，不得统一折叠为 `evaluation envelope invalid`。
- 校验顺序固定：信封 schema → payload schema →（文档票）C 域写入校验 → 落盘。任一步失败即本次尝试失败；**不做“尽力解析”**。
- `evidence` 分层：信封的 `evidence` 只放客观产物引用；讨论发言的论证证据放在 `payload.evidence`。讨论票的信封 `evidence` 固定为空数组，校验器按层级分别校验，不合并。
- agent 返回的任何状态/结论字段一律落入 `self_report`，不参与判定。

**派生状态**（由编排器计算，完整取值集归 D 域 Q-10）：

| 客观条件 | 派生 `status` |
|---|---|
| 进程超时，或退出码非 0 | `FAILED` |
| `git diff --name-only` 超出 `allowed_files` | `FAILED_DRIFT` |
| 信封 / payload schema 校验失败 | `FAILED` |
| 文档票 `files_modified` 非空 | `FAILED` |
| 必需探针未全部通过 | `FAILED` |
| 全部客观检查通过 | `DONE` |
| 重试耗尽 | `NEEDS_HUMAN`（阈值归 D 域 Q-12） |

派生规则只有一处实现，必须是纯函数、可单测；D 域熔断只读派生 `status`。

### 4.6 讨论阶段

- **参与者与视角**：`pm`（提案）、`architect`（可行性与架构风险）、`planner`（可执行性与拆票代价）。
- **一次发言 = 一次 `discussion` 票派发**（`direct`），输入包含 `discussion_transcript`；第 1 轮占位由发起者注入。
- **发言载荷**：

  ```json
  {
    "claim": "本轮主张，一句话",
    "evidence": [{"ref": "requirement.md#REQ-03 / 原始想法 L45", "quote": "证据原文或定位"}],
    "risk": "新增风险；无新增写空字符串",
    "response_to": "pm-R1 | architect-R2 | null",
    "stop": false
  }
  ```

  发言 ID = `<role>-R<round>`。`claim` 无 `evidence` → **无效发言**，按一次失败尝试处理。
- **终止规则**（由编排器判定，不采信模型自述；任一命中即停）：
  1. 轮数达到上限（默认 3，最终值归 D 域）；
  2. 本轮没有任何发言产生新增风险；
  3. 任一角色以 `stop: true` 明确喊停。
- **记录与收尾**：编排器逐轮追加 `artifacts/discussion.md`，产物类型为 `discussion_summary`；末尾必须有 `## open_questions` 一节；缺失即产物不合格。已收敛时该节写“无”。
- **未收敛是正常结局**，三种去处：带 `open_questions` 前进（每条写明 `question` / `positions` / `default_choice` / `recheck_trigger` / `rechecker`，先按默认做）；把争议部分切成独立票或小实验；`needs_human` 交人裁决。
- `open_questions` 成为 `proposal.md` / `requirement.md` 的输入（通过 `upstream` 引用 `discussion_summary@hash`）。

### 4.7 文档票产物落盘

- 文档票执行器返回完整信封，但 `files_modified` 为空；不开 worktree、不产生 git 改动。
- 编排器在校验全部通过后，把 `payload` 写入 `runs/<run-id>/artifacts/`；`artifacts/` 下的子布局归 C 域 C1。
- 写入必须先写临时文件再 rename，与 `state.json` 的原子写规则一致。
- 校验失败 → 票 `FAILED`，`artifacts/` 中不留半成品。
- 若最终交付需要携带文档，封存时由 A / G 域决定是否拷贝进 `project/`；E 不把文档写进项目仓库。

### 4.8 返工与人工介入边界

- 返工 = 输入包 `mode: rework`；角色 `inputs` 里 `mode: rework` 的切片段由编排器注入（`prior_diff` / `prior_evidence`）。哪些切片段进返工（是否连整节 design）由 D 域 D9 定；E 只提供机制与空值语义。
- 不支持票内挂起与会话续存：执行器一次性跑完、超时被杀、或失败重跑。
- HITL 只发生在票与票之间：门禁、合并前、`needs_human`；闸门位置归 D 域 D8。
- 干预仍走 `control/` 文件通道（D-019）；配置错误（能力非法、切片缺失、执行器与票型不匹配、model 命名空间不匹配）在派发前拒绝，不进入运行。

### 4.9 模型绑定与角色变体

- 模型写在 `roles/<role>/role.yaml`，按命名空间分 `model.direct` / `model.cli`；解析顺序 `票 > 角色`。
- 票级 `model` 由 D 域在生成/重跑票时写入 `state.json`；E 只消费。v1 没有内置门依赖票级覆盖。
- 不引入 `senior-qa` 等角色变体：角色集为 8 个固定角色（`pm` / `architect` / `planner` / `coder` / `tester` / `reviewer` / `fixer` / `evaluator`），`agent_role` 只取这 8 个小写值；`reviewer` 即 SQA 岗位，直接在 `role.yaml` 绑强模型；`evaluator` 是独立文档评审角色，三席共用同一模板，不另立三个变体。
- `graph.json` 的节点只带 `agent_role`，不得携带 `model` / `harness` / `executor`。

### 4.10 角色矩阵（闭环检查）

`model` 列写命名空间，具体 id 由 G 域配置；`skills` v1 为空集。

| 角色 | executor | harness | model | capabilities | inputs | outputs | skills |
|---|---|---|---|---|---|---|---|
| `pm` | `direct` | — | `model.direct` | `[]` | `ticket`；`discussion_transcript`（discussion）；`upstream`（doc） | `proposal` / `requirement` / `spec` / `goal` | `[]` |
| `architect` | `direct` | — | `model.direct` | `[]` | `ticket`；`discussion_transcript`（discussion）；`upstream`（doc） | `design` | `[]` |
| `planner` | `direct` | — | `model.direct` | `[]` | `ticket`；`discussion_transcript`（discussion）；`upstream`（doc） | `task` | `[]` |
| `tester` | `direct` | — | `model.direct` | `[]` | `ticket`；`upstream`（doc） | `test` | `[]` |
| `reviewer` | `direct` | — | `model.direct`（强） | `[]` | `ticket`；`design_section`；`test_cases`；`diff` | `review` | `[]` |
| `coder` | `cli` | `claude`（v1） | `model.cli` | `fs:read` / `fs:write` / `shell` | `ticket`（含 `allowed_files`）；`design_section`；`test_cases`（test-code） | `[]` | `[]` |
| `fixer` | `cli` | `claude`（v1） | `model.cli` | `fs:read` / `fs:write` / `shell` | `ticket`（含 `allowed_files`）；`prior_diff`（mode=rework）；`prior_evidence`（mode=rework）；`design_section`（optional） | `[]` | `[]` |
| `evaluator` | `direct` | — | `model.direct` | `[]` | `ticket`（评价门三席评审输入；可含 `upstream`） | `evaluation_review` | `[]` |

补充：

- `pm` 写 `goal`（`P-GOAL` 目标快照）时引用 `discussion_summary@hash`；写 `proposal` 时引用 `discussion_summary@hash` 与目标快照（`goal@hash`）；写 `requirement` 时引用被接受的 `proposal@hash` 与 `AcceptanceRecord`；写 `spec` 时引用 `requirement@hash`；评价返工时 `pm` 按 `RevisionRequest` / 人工指令产出新方案修订与 `AuthorResponse`（输出类型仍为 `proposal` 域内的修订载荷）。
- `architect` 写 `design` 引用 `spec@hash`；`planner` 写 `task` 引用 `design@hash`；`tester` 写 `test` 只引用 `spec@hash`（`design` 与 `test` 并行，D-049）。
- `reviewer` 的 `test_cases` 用于对照验收用例；`diff` 是当前尝试的改动；`reviewer` 不承担评价门的 `evaluation_review` 输出。
- `evaluator` 以 `evaluation_review` 输出对应 `requirement`（需求与范围）/ `feasibility`（技术可行性与风险）/ `delivery`（交付与验证）三席评审；三席共用同一个 `evaluator` 角色模板与同一套输出 schema，同轮彼此不可见（详见 [spec-evaluation.md](spec-evaluation.md)）。
- `changelog` 与 `discussion_summary` 由编排器 / DiscussionRunner 生成，不归任何角色；`goal` 与 `evaluation_review` 是角色载荷，不是代码生成产物。

## 5. Testing Decisions

### 5.1 什么算好测试

- 只测外部行为：RoleRegistry 的启动校验、InputAssembler 的拼装结果、ContractValidator 的校验顺序、StatusDeriver 的规则表、DocArtifactWriter 的落盘结果、DiscussionRunner 的终止与产物。不测内部循环，不 mock 私有函数。
- 输入拼装、契约校验、派生状态、讨论终止都是**纯函数**，用表驱动测试覆盖规则组合。
- 时间与进程相关行为用可注入时钟 / 可脚本化假子进程；所有测试离线、可复现，真实模型与真实 CLI 只放手动验收。
- 角色配置测试用临时假角色目录（`role.yaml` + 极简 payload schema + 空 skill 目录），不依赖真实角色内容。

### 5.2 测哪些模块

| 模块 | 测什么 |
|---|---|
| RoleRegistry | 扫描 `roles/`、八角色枚举（含 `evaluator`）、目录名小写一致性、未知字段/枚举/切片/能力/skill 拒绝、`direct` 空能力、model 命名空间、harness adapter 存在性、run 启动快照 |
| Evaluator 角色与三席 | `roles/evaluator/` 三文件合法、`outputs: [evaluation_review]`、`capabilities: []`；`evaluator_system_prompt(seat)` 提取三席独立提示词块；`pm` 输出增加 `goal`；`load_roles()` 返回 8 个 key |
| InputAssembler | 八名切片精确抽取、`only_for` 票型过滤、`mode: rework` 注入、`upstream` 引用解析、`diff` 与 `prior_diff` 区分、`allowed_files` 在 `ticket` 内强制注入、必需切片缺失拒绝派发、首轮讨论占位、输入哈希 |
| ContractValidator | 信封 → payload → C 域写入校验的固定顺序；文档票 `files_modified` 非空判失败；不做尽力解析 |
| StatusDeriver | 退出码 / diff / 探针 / schema 到派生 `status` 的规则表；文档票 `files_modified` 非空；重试耗尽 |
| DocArtifactWriter | 校验通过才落盘、原子写、失败不留半成品 |
| DiscussionRunner | 发言无证据判无效、三种终止规则、`open_questions` 缺节判不合格、首轮占位注入、`discussion_summary` 映射 |
| ExecutorAdapter | 两种执行器返回同一信封；cli 角色按 `harness` 解析 adapter；direct 角色按 `model.direct` 调模型 |

### 5.3 测试接缝

- **最高接缝 = 编排器入口**：用假模型 provider + 假 CLI agent + 临时 git 仓库跑完整 run。
- **端口接缝**：`ExecutorAdapter`、`ModelProvider`、`TrackerAdapter`、`GitAdapter` 各有一个测试用实现或包装。
- **控制面接缝**：直接往 `control/` 写 JSON 文件，断言 `state.json` 与 `done/`。
- **角色 / 输入 / 契约接缝**：临时假角色目录 + 固定假切片，断言 RoleRegistry、InputAssembler、ContractValidator、StatusDeriver 的行为。
- **没有既有代码接缝可复用**（仓库尚无实现）；以上是提议的最小接缝集。

### 5.4 关键测试场景

1. **八角色启动校验**：缺一个目录、多一个目录、目录名大小写不一致、非八角色名 → 启动拒绝；`evaluator` 目录与 `evaluation_review` 输出合法。
2. **未知字段 / 枚举**：`role.yaml` 多一个字段、未知 capability、未知 slice、未知 output、未知 skill → 启动拒绝。
3. **model 命名空间**：cli 角色写 `model.direct`、direct 角色写 `model.cli` → 启动拒绝；票级覆盖跨命名空间 → 派发拒绝。
4. **harness 解析**：cli 角色写不存在的 harness → 启动拒绝；cli 角色省略 harness → 用 `default_harness`；direct 角色写 harness → 启动拒绝；新增假 adapter 后同名 harness 可启动。
5. **票型与执行器**：`coding` 票派给 `direct` 角色 → 拒绝；`doc` 票派给 `cli` 角色 → 拒绝；票级把 `coding` 改成 `direct` → 拒绝。
6. **测试代码票切片**：`test-code` 票注入 `test_cases`；普通 `coding` 票不注入；普通编码票声明 `test_cases` → 启动拒绝。
7. **allowed_files**：编码票的 `ticket` 始终含 `allowed_files`；角色配置无法关闭；越界 diff → `FAILED_DRIFT`。
8. **upstream 切片**：PM 写 `spec` 引用 `requirement@hash`，Architect 写 `design` 引用 `spec@hash`；引用缺失 → 拒绝派发；哈希不一致 → 拒绝或记配置错误。
9. **diff vs prior_diff**：Reviewer 拿到当前 `diff`；rework 票拿到 `prior_diff` / `prior_evidence`；两者不混用。
10. **首轮讨论**：发起者注入 `discussion_transcript` 占位；未注入 → 拒绝派发；校验器不对空历史开例外。
11. **文档票信封**：文档票返回完整信封且 `files_modified: []` → 通过；`files_modified` 非空 → `FAILED`。
12. **输出落盘**：payload 校验失败 → `artifacts/` 不出现半成品；成功时才原子写入。
13. **派生状态**：agent 自述成功但探针非 0 → `FAILED`；文档票非空 `files_modified` → `FAILED`。
14. **讨论规则**：无 `evidence` 的 `claim` 判无效；三种终止条件各命中一次即停；`discussion.md` 缺 `open_questions` 判产物不合格。
15. **skills 全局共享**：两个角色引用同名 skill，只解析到一份 `skills/<name>/SKILL.md`；引用不存在 → 启动拒绝。
16. **角色快照**：run 启动后改 `role.yaml`，本次 run 的 `manifest.json` 快照不变；下一次 run 才生效。
17. **评价角色三席**：`requirement` / `feasibility` / `delivery` 共用同一 `evaluator` 角色模板，但接收三套不同视角提示词、三次独立调用，同轮提示中彼此不可见；`evaluator` 只读评审，不修改文件、不执行方案指令，输出必须过 `evaluation_review` 结构校验。
18. **输出词表**：`goal` 与 `evaluation_review` 被 `role.yaml` 接受为合法 `outputs`；`changelog` / `discussion_summary` 仍不归任何角色；未知输出值启动拒绝。
19. **pm 输出扩展**：`roles/pm/role.yaml` 的 `outputs` 含 `goal` 且原有 `proposal` / `requirement` / `spec` 保留；`roles/pm/prompt.md` 新增 P-GOAL 与 author-revision 标记块且既有规划提示词块逐字不变。

## 6. Out of Scope

- B 域的运行时细节：进程模型、状态真源、worktree 隔离、并发槽、崩溃恢复、控制面文件通道；见 `spec-runtime.md`。
- D 域：Twin Graph schema、图冻结时机、任务状态完整取值集、返工策略、熔断阈值、下一票由谁决定、HITL 闸门位置、D9（返工切片段选择）。
- C 域：已定；见 [spec-doc-contracts.md](spec-doc-contracts.md)（D-061 / D-063 / D-068 / D-069）。
- F 域：UI 形态、实时通道、布局编辑。
- G 域：语言栈、目录结构、模型 id、harness 版本、CI、具体 skill 内容。
- v2 及以后：多机分布式、MCP 接入、角色变体、模型微调、通用工具市场、移动端。
- 票内挂起、会话续存、交互式执行器。
- 文档产物写进被试项目仓库。
- 容器 / OS 级沙箱。
- 一个进程管理多个 run 的全局调度器。

## 7. Further Notes

- **实现语言**：编排器与运行层 Python 3.13（`asyncio` / `pydantic` / `pytest`）；schema 用 pydantic 定义并生成 TS 类型（D-022）。
- **角色配置快照**：run 启动时把 `roles/` 全量内容快照进 `manifest.json`；run 期间修改角色配置（prompt / model / capabilities / skills）只影响下一次 run。
- **Harness 注册表**：adapter 以插件/注册表方式加载；新增 harness 只加 adapter 包，不改核心代码；升级 harness 版本必须重跑基线，版本号写 `manifest.json` 与 `events.jsonl`。
- **模型命名空间**：`model.direct` 是 API 模型 id；`model.cli` 是 harness 自己的模型名，不要互相翻译。具体 id 由 G 域配置。
- **skills 治理**：`skills/<name>/SKILL.md` 全局唯一；同名多份视为配置错误。v1 不预置 skill，机制先就绪；首个 skill 的内容属于后续工单。
- **输入哈希**：`input.json` 规范化后计算哈希，写入票记录与 event log；返工与跨 run 对比据此判断“是不是同一份输入”。
- **讨论成本上界**：每次发言是一次直调，一轮 3 次调用；默认 3 轮即上界。D 域可下调，不应无限上调。
- **`open_questions` 复查**：`rechecker` 可为 `human` 或角色名；`recheck_trigger` 必须可判定（例如“TC-03 在 P3 阶段仍失败”），不得写“再看看”。
- **文档票原子写**：临时文件必须与目标同目录、同盘，`fsync` 后 rename；不要跨盘。
- **残余风险**：worktree 只约束 cwd，不阻止 agent 写 worktree 之外的绝对路径；v1 靠输入包、cwd 与日志约束（B 域 D-017）。
- **Windows 大小写**：角色目录、`agent_role`、切片段名、能力词条、产物类型一律小写；启动校验按小写归一后再比较，防止大小写不敏感文件系统把两个名字落成一个目录。

## 8. 决策索引

| 编号 | 一句话 |
|---|---|
| D-023 | v1 角色最小集：七个（角色集部分由 D-105 取代，扩为八个） |
| D-024 | 角色定义：一角色一目录（`role.yaml` + `prompt.md`） |
| D-025 | 工具权限用能力清单，不写 harness 原生参数 |
| D-026 | 输出契约 = 统一信封 + 角色载荷 |
| D-027 | `status` 由编排器派生，agent 不得自报 |
| D-028 | 模型绑定角色级 + 票级覆盖，节点不带模型 |
| D-029 | v1 三件套只落地 tools + skills，不接 MCP |
| D-030 | 探针类岗位不建角色 |
| D-031 | 文档票产物由编排器校验后落盘 |
| D-032 | 返工输入复用同一套切片机制 |
| D-033 | 不支持票内 HITL |
| D-034 | 一角色一执行器；`Tester` 只出 `test.md` |
| D-035 | 讨论阶段：固定视角 + 结构化发言 + 规则终止 |
| D-036 | 输入包 = 声明式切片 + 代码拼装 |
| D-037 | 执行器类别由票型决定，`role.yaml` 只声明默认与能力 |
| D-038 | 编码票分普通 / 测试代码，`test_cases` 只注入测试代码票 |
| D-039 | 文档票仍返回统一信封，`files_modified` 必须为空 |
| D-040 | 不引入角色变体，强模型审查由 Reviewer 单角色承担 |
| D-041 | `role.yaml` 一张总表 + 八名切片封闭词表 |
| D-105 | 多智能体评价 v1 规格先行；新增第 8 个角色 `evaluator` 与固定三席（`requirement` / `feasibility` / `delivery`），`goal` / `evaluation_review` 输出类型 |

## 9. 仍待定（不在本 spec 内）

| 编号 | 待定事项 | 域 |
|---|---|---|
| Q-08 | Twin Graph JSON schema | D |
| Q-09 | 图与状态冻结时机 | D |
| Q-10 | 任务状态机完整取值集 | D |
| Q-11 | 返工策略（重构重写 vs 打补丁） | D |
| Q-12 | 熔断阈值与超时默认值 | D |
| Q-14 | 谁决定下一票（代码 vs LLM） | D |
| D8 | HITL 闸门放在哪些节点 | D |
| D9 | 返工输入选择哪些切片段（是否连整节 design） | D |
| ~~C1~~ | ~~`artifacts/` 下的子布局~~ → **D-063 已定** | C |
| ~~C6~~ | ~~`test.md` 的物理权限机制~~ → **D-038 + 权限矩阵已定（`coding` = none；`test-code` = read）** | C |
| ~~Q-16~~ | ~~文档放哪 + 六态 status + 版本语义~~ → **D-061 / D-063 / D-069 已定** | C |
| ~~Q-17~~ | ~~changelog 机器版格式~~ → **D-068 已定** | C |
| Q-18 | UI 形态与实时通道 | F |
| Q-19 | 存储选型 | G |
| Q-20 | 假 LLM provider 是否 v1 必备 | G |

> E 域本身无未决项：D-023 ~ D-041 已覆盖角色、票型、装备、输入包、输出契约、派生状态与讨论阶段。上表均属其他域。
