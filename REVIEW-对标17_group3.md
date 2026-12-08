# am-workflow 对标 17_group3（Harnessless）评估与整改路线

> 评估日期：2026-12-08　评估对象：本仓（A）vs `D:\Project\Pi_workspace\17_group3`（B）
> 方法：双向只读取证，逐条落到 `path:line`；所有数字为命令实测，不引用文档里的旧数字。
> 本文放在仓库根而非 `docs/`，是刻意的：`tools/docs_check.py` 只扫 `docs/**/*.md` 且会把带行号的引用当机械校验对象，本文大量引用仓外路径（B 侧），放进 `docs/` 必然变红。放根目录不进入 `CODE_ROOTS`，也不会触发 `structure_audit`。

---

## 0. 一句话结论

**你的项目不是屎山，是"工程卫生做得比对手好、过程资产几乎为零"的项目。**

代码卫生这一项 A 明显反超 B（A 只有 8 个超 600 行文件，B 有 149 个；A 有 7 job CI，B 连 workflow 文件都没有）。老师给 B 高分，给的不是"代码更干净"，而是**四层文档体系 + 证据归档 + 验收项绑定**——恰好是你权重最高的那几项。

所以真正的差距只有三处：**文档分层与指针索引（含"防跑偏"机制）、过程资产/证据链、运行规范控制的证据绑定与回滚**。其余你自认为的"问题"，一半是假短板。

---

## 1. 评估口径与权重

按你给的优先级（"各种规范化的文档优先级更高，分数更大"）定权重：

| # | 维度 | 权重 | 判据 |
|---|---|---|---|
| 1 | **规范文档体系**（含工程项目约定、流程制定、agent 上下文注入） | **30%** | 文档是否分层、能否机械校验、agent 启动读多少行、规范是否可执行 |
| 2 | **运行规范控制**（状态机、门禁、证据判定、测试绑定、失败回滚） | **20%** | 谁宣布完成、证据能否被伪造、驳回能否级联、能否回滚 |
| 3 | **Agent 运行环境**（工具执行、会话可追溯、隔离、模型接入、失败取消） | **20%** | 谁真执行代码、能否续跑、能否隔离、能否管住成本与孤儿进程 |
| 4 | **过程资产**（证据归档、变更包、基线、ADR、基准测试） | **15%** | 三个月后能否复现"当时怎么验的" |
| 5 | **命名规范** | **8%** | 零信息量名字、大小写风格一致性 |
| 6 | **代码卫生**（体量、分层、依赖方向、仓内垃圾） | **7%** | 单文件体量、顶层目录数、能否长期维护 |

---

## 2. 总分

| 维度 | A（am-workflow） | B（17_group3） | 差 |
|---|---|---|---|
| 规范文档体系 30% | **62** | 88 | −26 |
| 运行规范控制 20% | **45** | 92 | −47 |
| Agent 运行环境 20% | **55** | 90 | −35 |
| 过程资产 15% | **35** | 95 | −60 |
| 命名规范 8% | **40** | 88 | −48 |
| 代码卫生 7% | **85** | 45 | **+40** |
| **加权总分** | **53.0** | **86.2** | −33.2 |

一句话读法：**你在"看得见的代码"上赢了 40 分，在"看不见的流程"上输了 60 分，而后者占 92% 权重。**

---

## 3. 逐维证据对照

### 3.1 规范文档体系（30 分，A=62 / B=88）

**B 做对的：五层分层 + 常驻 113 行**

| 层 | 职责 | 载体与体量 |
|---|---|---|
| ① 注入层 | 只放门禁与指针 | 根 `AGENTS.md:1-70`（70 行）+ `tests/AGENTS.md:5-11` + `tests/e2e/AGENTS.md:28-32` + `docs/CONSTRAINTS.md:10-16`（5 条常驻红线）+ `docs/CONTEXT.md:15-27`（27 行，"模块→文件路径"+2 条命令）→ **常驻上下文 113 行，两屏读完** |
| ② 架构层 | 16 篇，每篇 40-50 行，按需下钻 | `docs/architecture/architecture.md:18` 明写"按需下钻、不堆砌万字单体长文"；每个 hub 带 `references/` 子层（`docs/architecture/phase-3-verification/verification.md:36-41`） |
| ③ 变更包层 | 短生命周期，6-7 件/包 | `docs/architecture/phase-1-requirements/references/spec-artifacts.md:9-25` |
| ④ 主规格层 | long-lived，frontmatter 锁版本 | `docs/specs/stash-grounding-contract.spec.md:1-22`（`depends_on` 锁版本） |
| ⑤ 归档层 | 结项移出主树 | `spec-artifacts.md:24`、`:162` |

旁挂：`docs/styleguide/` 5 篇（`ux-rules.md:9-19` 时长-反馈表、`color.md`、`components.md`、`ux-review-rubric.md`）、`docs/agents-md-refs/` 4 篇（`test-antipatterns.md:7-34` 20 余条禁令、`git-workflow.md`、`cross-platform-support.md`、`component-fixtures.md`）、`skills/` + `skill-guides/`。

**"防跑偏"的三件套机制**（这是你最该偷的）：
1. **指针索引而非内容索引**：`AGENTS.md:7` 只写一行链接指向细节，全文不写具体命令细节；细节下沉到 `docs/agents-md-refs/*.md`（各 2-3.6KB），**只在触发条件命中时才读**（`AGENTS.md:15,51,63`）。
2. **skills 是 discovery stub 而非手册**：`skills/orchestration/SKILL.md:11,23-35` 只有 1.1-1.7KB，先解析 CLI 再 `harnessless skills get` 拉版本一致的手册，细节再落 `skill-guides/**/references/*.md`。也就是**给 agent 的文档和给 CLI 的文档同源，不会各写一份然后互相矛盾**。
3. **变更包按状态机冻结**：`status` 取 `draft/in_review/approved/frozen/stale/archived`（`spec-artifacts.md:46`），只有全文件 SHA-256 指纹的 `frozen` 包可移交下一阶段（`architecture.md:41`），`requirement` 未 frozen 时 tasks 不许开跑（`src/main/core/openspec-manager.ts:692-699`）。

**B 的机械校验（在 change 包层）**：必填字段缺失即 `MISSING_FRONTMATTER_FIELD`、`doc_type` 白名单、层级任务 ID 去重与断依赖、`test.md` 无 `deploy_cmd`/`probe_cmd` 直接报 `MISSING_RUNTIME_PROBE`（`openspec-manager.ts:522-538,539-561,601-637,643-651`），且有 e2e 用例驱动（`tests/e2e/openspec-e2e-gate.test.mjs:49`）。

**A 的现状与真实短板**：
- 有 `AGENTS.md` 173 行 / 12152B、`docs` 18 份 / 179216 字符、6 篇 ADR、3 篇 guide、4 篇 refactor。
- **机械校验反而比 B 强**：`tools/docs_check.py` 扫 `docs/**/*.md`，支持 `path:12` 与 `path:12-34`（`:27-30`），校验状态行 `状态：现行 ｜ 校准基线：<7-40 hex>`（`:153-165`）、引用可解析、无冲突标记、端点不越界（`:212-227`）——**当前 1070 条引用、0 问题**。B 没有等价物（它校的是字段，不校"文档里写的行号是否还指向那段代码"）。
- 短板是**分层与注入**：没有"阶段"概念（B 是 phase-1/2/3）、没有 `agents-md-refs`（B 把"别再犯"的禁令单独攒成一册）、没有 `styleguide`、没有 `skills`、没有 EARS/`GIVEN-WHEN-THEN` 这类需求书写格式、没有"变更包"这一层（`docs/refactor/` 是重构记录，不是变更契约）。
- **`AGENTS.md` 自己违反"要短"**：173 行 ≈ 4 屏，B 是 70 行。你自己写的规则里都有"事实源先读这个""跑命令不要引用文档数字"这类经验，但和门禁混在一份文件里，agent 每次启动都得全读。
- ADR 6 篇（`docs/adr/0001-0006`）覆盖：单主干基线、契约包/harness 边界、文档即源、GitHub 交付、组会抗断裂、输出收敛。**缺**：存储与迁移、事件契约版本化、认证与安全边界、测试策略、前端架构/路由、可观测性、依赖升级、数据保留、性能预算。且 `0006` 缺"被否掉的方案"，违反 `docs/README.md:89-94` 自己定的 ADR 格式。
- **`specs/README.md` 是空承诺**：声明 `openapi/`、`events/*.json`、`workflows/`、`acceptance/`、`fixtures/`、生成物 `packages/ts/contracts/types/`（`specs/README.md:6-12,19`），实际只有平铺的 `openapi.json` 和 `fixtures/doc-drift/`；`events/`、`workflows/`、`acceptance/`、`packages/ts` **四个目录不存在**。反过来，真实存在的 `test-baseline.txt`、`structure-exceptions.txt` 没写进 README。

### 3.2 运行规范控制（20 分，A=45 / B=92）

| 子项 | A | B |
|---|---|---|
| 状态集合 | Run **7** 态（`backend/app/engine/analytics.py:16`）、Plan **9** 态（`engine/graph.py:28`，`validating` 只有读点无写点）、Node **7** 态含 `waiting_human`（`engine/node_actions.py:47`） | Mission **12** 态、Change **11** 态、Node **8** 态含 `rewound`/`waived`（`src/shared/v3-types.ts:13`、`src/main/persistence/types.ts:63,143`） |
| 门是什么 | `gates` 表行（`backend/app/db/models/runs.py:135`），3 处触发点：显式 `HUMAN_GATE` / 失败升级 / 连驳 2 次 | `mission_gates` **16 种 kind** + `mission_decisions` 幂等账本（`persistence/schema.ts:65-98`） |
| 决策能力 | approve / reject / delegate（`api/gates.py:23`）+ stop/pause/resume（`api/runs/control.py:23`） | **20 种 DecisionAction** + **10 种 ControlAction** 含 `retry_node`/`rewind_checkpoint`（`v3-types.ts:29-79`），决策绑 `target_hash` 可重放（`orchestration/mission-orchestrator.ts:1037`） |
| 驳回级联 | `reject` 必带 `feedback`+`target_node`，级联重置目标及下游（`engine/gates.py:364`） | 驳回开新 recovery 门，失败切片整片回退（`mission-orchestrator.ts:1112`） |
| 重启恢复 | 只重扫 3 态补门（`engine/orchestrator/recovery.py:28`），内存态丢 | checkpoint + epoch 递增（`orchestration/continuity.ts:2510`） |
| 谁宣布完成 | VERIFY/REVIEW/ARTIFACT/GATE 共判（`AGENTS.md:113`）——方向对 | certifier + rubric + live-verification |
| VERIFY 强不强 | **只做 AC 文本子串命中**（`engine/roles/handlers/gates/verify.py:68`） | 硬门**真跑命令 180s**（`verification/certifier.ts:140,241`） |
| 可追溯 | 只查 `test_cases_json` 非空（`.../gates/traceability.py:325`） | 5 维 100 分 + 3 条二值硬门，硬门失败**封顶 49**（`verification/verification-rubric.ts:345,598`），≥85 PASS / <70 FAIL（`:601`） |
| 评审转人 | 模型 judge 连驳 2 次转人（`engine/judge.py:293`） | audit 必须独立候选回执且 required AC 全过（`certifier.ts:583`） |
| 测试证据绑定 | **无此层**：`test_cases_json` 只是任务列（`db/models/runs.py:96`），无回执、无篡改检测、无空跑检测 | 规划期校验每个 required AC 有可执行映射（`orchestration/acceptance-plan.ts:88-116`）→ 执行按**精确用例名**判 `passed`/`not_run`（`verification/report.ts:219-308`） |
| 失败/重试 | attempts **3**（`orchestrator/failures.py:141`）、超时 900s、并发 4（`config.py:34`）、返工 3 轮、restore 2 次 | attempts **1..20** 默认 1/2/3（`spec-workflow/spec-validator.ts:274`）、显式超时 gate 180 / audit 60 / live 120（`certifier.ts:241,536`） |
| 回滚 | 状态回 `pending` + JSON 快照（`.../state/checkpoints.py:165`），**不动工作区** | worktree 回退 commit + rescue ref + epoch+1（`continuity.ts:2504`），超限 `failed`（`:2467`） |

**结论**：A 的"运行规范控制"不是没有，是**只做到"状态与门"这一层，停在"记录"层面**：门是挂起记录，证据是文本匹配，回滚是数据库字段。B 把门做成"绑对象哈希的决策单 + 独立账本"，把证据做成"必须真跑命令的评级器"，把回滚做成"工作区真的退回去"。**差的不是理念（理念你写对了），是执行深度。**

最尖锐的一条：你的 VERIFY 判"AC 是否达成"用的是**文本子串命中**。模型只要在总结里抄一遍 AC 原文，VERIFY 就绿。这一条单独就值 30 分的差距。

### 3.3 Agent 运行环境（20 分，A=55 / B=90）

**工具执行面**
- A：`Toolbox` 只有 **5 个工具**（write_file / read_file / list_files / run_command / finish），shell 走 `create_subprocess_shell(cwd=workspace)`；边界=拒绝绝对路径 + `resolve()` 后要求 `root in target.parents`，忽略 `.git/__pycache__/.venv/node_modules`，输出截断 8000 字符、读文件 20000、超时 120s（`backend/app/toolkit/registry.py:46-99,180-193`）。**无沙箱、无命令白名单**。调用点只有 3 处（`engine/runners/dev.py:76`、`verify.py:27`、`engine/roles/support.py:88`）。
- B：`spawn(exe,args,{cwd})` 后由 CLI 自己读写文件、自己执行 shell（`src/main/providers/local-cli-discovery.ts:2573-2583`），工具面用 `--dangerously-skip-permissions --add-dir cwd` 打开（`:2435-2444`）；宿主只向内暴露 **14 个只读工具 + plan_update**（`session/host-tool-bridge-server.ts:35-49`）。

**这里有个双方都有的"不纯"**：B 的 `AGENTS.md:16-17` 主张 Native CLI first，但它自己也留了一个自建 loop——`daemon/adapters/native-api.ts:165-236`，4 个工具、无 shell、`isFileInsideScope` 兜底。所以"B 完全不自造 Runtime"是误读，它只是**把自建 loop 降级成兜底路径**。

**会话可追溯**
- A：消息级落盘 `messages(node_id, attempt_id, role, content_json)`，assistant 与 tool 各一条（`db/models/runs.py:154-164`、`engine/agent_loop.py:40-54`）；`events` 有 run 内 `seq` 唯一键，`GET /runs/{id}/events` 按 `last-event-id`/`?since=` 先回放再转推送（`api/runs/events.py:38-58`）；**token 增量不落库**（`engine/events.py:167-180`）。resume 只到"节点重试 + 重启接管"（`engine/orchestrator/recovery.py:21-80`），**不续跑被打断的那一轮 loop**。
- B：**条目级 journal**——13 种 kind、7 种 status、`UNIQUE(turn_id, attempt_id, item_key)`、`superseded_by_attempt_id`（`session/session-journal-store.ts:173-194`），`session_turns` 带 step_count/error_count/active_tool_*（`:202-225`），启动时对账写 `turn_interrupted`（`session/turn-state-machine.ts:618-630`）；续跑靠 `session_native_bindings` + `pi --session *.jsonl` / `codex·claude --resume <id>`（`session/native-session-runner.ts:2151-2167`）。

**隔离**
- A：单进程单库，`uvicorn --host 127.0.0.1` 无 `--workers`（`tools/am.mjs:656,698`），单 `data/am.db` 31 张表（`config.py:27-28`）；隔离只有"每 run 一次 clone + force push 分支"（`engine/github_delivery.py:169-185,203-211`），**全后端无 worktree、无多仓**。
- B：change 级 worktree `<root>/<repo>-<change>-<suffix>`（`git/git-worktree.ts:507-536`）+ 按 git common-dir 串行锁（`git/worktree-lock.ts:60-70`）+ 独占锁单实例（`daemon/runtime-ownership.ts:79-99`，独立 sqlite `BEGIN EXCLUSIVE`）+ 随机私有端口 49152-65535（`daemon/http-router.ts:232-237`）。**代价与漏洞**：每棵 worktree 一份磁盘、git 操作排队、要 `worktree prune`；且**聊天会话 cwd 是主仓 localPath，不吃 worktree 隔离**（`native-session-runner.ts:494-502`）——B 这条自己也漏了。

**模型接入与成本**
- A：3 个协议适配器、17 供应商 25 个模型预设；能力位 `context_window/max_output_tokens/cap_tools/cap_json/cap_vision/price_in/price_out`（`llm/pool.py:20-46`）；密钥 Fernet + `data/secret.key`（`llm/crypto.py:17-31`）；控制=供应商信号量 `max_concurrency` + run 级 **token** 预算（`engine/usage.py:31-41`），美元只做事后估算（`engine/analytics.py:199`）。
- B：只抽象进程——9 个 CLI id、每 CLI 的模型清单带 contextK/maxOutK/reasoning/images/authReady（`local-cli-discovery.ts:77-117`）；密钥 safeStorage 加密 + 临时文件 rename 原子写（`daemon/secret-vault.ts:126-142`）；预算按**美元**、mission 与 change 各默认 25，超限开 `budget_extension` 门 +25（`persistence/schema.ts:55`、`mission-orchestrator.ts:2828-2837`）；**上下文窗口不由宿主裁剪**。

**失败与取消**
- A：节点 900s `wait_for`（`orchestrator/scheduling.py:202`）、最多 3 次指数退避 3→60s（`config.py:38-39`、`scheduling.py:277-284`）、fatal 位决定是否重试（`runners/base.py:58-68`）、停止=`task.cancel()`（`orchestrator/base.py:54-63`）、心跳 15s / 僵尸 120s（`config.py:41-42`）。**孤儿风险**：超时只 `proc.kill()` 直接子进程，**无进程树回收**（`toolkit/registry.py:189-193`）。
- B：idle 150s（带工具）/ 硬顶 3-4 倍、重试 3 次并解析 `Retry-After`（`local-cli-discovery.ts:2302-2310,2041,2122-2147`）；watchdog 触发即 `reapProcessTree`，Windows `taskkill /T /F`、POSIX 进程组 SIGKILL + `pkill -P` 兜底（`providers/process-tree-reap.ts:89-165`），中断宽限 2500ms（`native-session-runner.ts:362-367`），尝试作废走 superseded（`turn-state-machine.ts:355-375`）。

**A 真实优势（B 没有的）**，这部分不要自弃：
1. **压缩是一等公民**：阈值 0.80 / 压到 0.50 / 保 6 条、`tool_calls` 与结果同组不拆、摘要调用上限 8、压不下逐级截半到 200 字再整组并入（`conversation/policy.py:9-11`、`conversation/compact.py:107-113,187-204`）。B 完全不管上下文。
2. **预算可计算**：段比例 5/10/25/30% + 输出预留 15%（`llm/budget.py:7-13,42-56`）。
3. **事件流可回放**：run 内 seq + `Last-Event-ID`（`engine/events.py:82-119`）。
4. **前缀缓存受保护**：冻结段逐字节不变（`conversation/builder.py:9-11,120-124`）。

**A 缺的**：真实工具面（5 个工具 + 无树杀 + 无沙箱）、条目级 journal（无 supersede 语义）、多仓/worktree、中断续跑、美元预算。

### 3.4 过程资产（15 分，A=35 / B=95）

- A：**没有 `evidence/` 目录**（实测 `Test-Path` = False）；`specs/` 5 项声明 3 项空；`structure-exceptions.txt` 只有 1 行且已过期（`PlanPage.tsx | 999` vs 实际 886 行）；`test-baseline.txt` = 983（实测 94 个测试文件 / 1035 个 `def test_`）；`fixtures/doc-drift/` 3 个目录 + `expected.json` 是唯一成体系的资产。
- B：`evidence/` **1000+ 文件按日期/阶段归档**（`2026-11-29/` 377 个、`forgebench-v2.1/` 284、`phase-4/` 78、`整项目交付记录/` 63…）。一条记录的构成（`evidence/2026-11-29/shortmark/README.md:5-25`、`evidence/phase-4/a0/README.md:6-16`）：`README.md`（人读结论 + 离线复跑命令）+ 机读回执 json + png 截图 + 可独立复核的 `.bundle/.patch` + 校验值；命名 `<日期|阶段>/<主题>/`，文件带短哈希（`age-db839b26.patch`），对比用 `改动前-*/改动后-*` 前缀；顶层还有 `evidence-bundle.json:2-18` 钉 SHA。

**四道"防自说自话"闸**（B 的核心设计，值得整段搬）：
1. 编码者**物理上不能改** `test.md` / `verify/`，改就 `POLICY_DENIED`（`verification/write-isolation-and-risk.ts:9-31`）；
2. `evidence.md` 必须 `signed_by: deterministic-e2e-verifier`（`tests/fixtures/changes/chg-mp-stash-grounding/evidence.md:7`）；
3. tasks 标 `verified` 前 test 必须 verified，否则 `UNVERIFIED_DELIVERY_CLAIM`（`openspec-manager.ts:703-714`）；
4. 静态看 diff 不得判 verified（`docs/architecture/phase-3-verification/verification.md:28`）。

### 3.5 命名规范（8 分，A=40 / B=88）

- B：`utils|common|helpers|shared|misc` 命中 **0 个**（全 `src` 454 个 ts/tsx 实测）；camelCase 源文件仅 10/454（且都是 React 组件，符合前端惯例）；其余 kebab-case 一致。分支名规则也写死了：禁用 `test/misc/tmp/changes`（`.github/CONTRIBUTING.md`）。
- A：`common.py` **12 个** + `helpers.py` **1 个** = 13 个零信息量名字，分布在 `api/{analytics,group_meetings,plans,runs}/`、`engine/{runners,team}/`、`engine/node_types/catalog/`、`engine/roles/handlers/{gates,generic,reviews,state}/`；`utils/shared/misc` 为 0。
- **为什么守卫没拦住**（这条最扎心，因为它直接说明"文档承诺 ≠ 机械校验"）：
  - `AGENTS.md:97` 写的是"禁止 `common/utils/shared/misc/helpers`（`structure_audit.py` 硬拦）"；
  - 实际 `structure_audit.py:177` 只判 `p.is_dir()`——**只查目录名，不查文件名**；
  - 作用范围只有 `backend/app`、`frontend/src`、`packages`（`:175`）；
  - 命中只报 **WARN**（`:181`），`--strict` 只认 FAIL（`:235`）；
  - `check_utils` 只管 `util/helper` 命名且要求 **>200 行**（`:189-192`）→ 37 行的 `helpers.py` 完全静默。
  - 同类问题：`README.md` 735 行破了 `AGENTS.md:100` 的"≤600 行"，因为 `CODE_ROOTS`（`:27`）不含仓库根。

**这一项的教训比分数重要**：你的规范写法是"规则 + 声称有硬拦"，但硬拦的实现是半成品，且**没有任何测试守护这个守卫本身**。这是"规范控制"里最贵的一类债——规则读起来在，执行时不在。

### 3.6 代码卫生（7 分，A=85 / B=45）

| 指标 | A | B |
|---|---|---|
| 源文件数 / 行数 | 758 / ≈9.8 万 | 670 / ≈32.2 万 |
| >600 行文件 | **8** | **149** |
| 最大单文件 | 1498（测试）／886（`PlanPage.tsx`） | 6525（CSS）／5422（`requirements-collab.ts`）／3223（`local-cli-discovery.ts`）／3218（`mission-orchestrator.ts`） |
| CI | `.github/workflows/ci.yml` **7 job**（structure / docs / contracts / harness / backend / web / guards） | **无 workflow 文件**，只有 `CONTRIBUTING.md` + PR 模板 + `SECURITY.md`，靠 `npm run verify` 本地兜底（`package.json:18-25`） |
| 依赖方向 | `lint-imports` + `import_direction_guard.py`（2 条规则 `:57-70`，`--strict` 连 WARN 也拦 `:285`） | 无 |
| 样式约束 | `css_prefix_guard.py` 白名单 10 前缀（`:44`）+ `tokens.css` 唯一真相 | 无（`chat_styles.css` 6525 行、`workspace_visual_system.css` 6127 行） |
| 契约快照 | `openapi_snapshot.py --check`（112 条路径） | 无 |
| Git | `main` + 14 分支，一次"以本地代码为基准合并"造出 5 对重复提交 | 1 commit / 1 branch（历史被压平，不可追溯） |

**B 的卫生问题不比你轻**：149 个巨型文件 + 零 CI + 历史压平。老师没扣它分，是因为**评分看的是"这个项目能不能被别人接着干"，而不是"代码匀不匀"**——它的文档和证据补齐了这一点。反过来理解：你的代码卫生是加分项，但它补不上流程的窟窿。

**A 的卫生短板（可修）**：仓内垃圾 `backend/backend/.pytest-tmp/`（嵌套重复目录）、`frontend/node_modules/.ignored_*`（pnpm 残留）、`.venv`/`data`/`logs`/`runs` 在工作区；mypy 未启用（CI 注释自承 1339 条）；`specs/structure-exceptions.txt` 例外未随拆分更新。

---

## 4. "屎山"判词的修正

**你自认的问题里，一半是假短板**：

| 你的怀疑 | 实测结论 |
|---|---|
| 代码乱、文件大 | **假**。8 个 >600 行，B 有 149 个 |
| 没有 CI / 门禁 | **假**。7 job CI + 6 个守卫脚本，B 连 workflow 都没有 |
| 文档没人管 | **假**。`docs_check.py` 机械校验 1070 条引用行号，B 无等价物 |
| 没有分层 | **半真**。后端分层清楚（api / engine / meeting / db / llm / conversation），但**没有代码域分层**（没 `planning/`、`execution/`、`verification/` 这种按阶段切的顶层） |

**真短板只有五条**（按修复收益排序）：
1. **过程资产为零**：没有 `evidence/`，没有变更包，`specs/` 空承诺 → 老师看不到"你怎么验的"。
2. **证据判定浅**：VERIFY = 文本子串匹配，可追溯 = 非空检查 → 完成声明可信度低。
3. **agent 上下文注入没有设计**：`AGENTS.md` 173 行全量灌入，没有 `agents-md-refs`/`skills` 这类"按需下钻"。
4. **规范自称硬拦、实际不拦**：13 个 `common.py` 是最好的物证。
5. **执行面与中断续跑不足**：5 工具、无树杀、无 journal、无 worktree。

---

## 5. 专项：文档体系改造方案（最高权重）

### 5.1 目标目录树（对齐 B 的五层，但不照抄体量）

```
AGENTS.md                    # ≤ 80 行：只放门禁 + 指针，不放细节
docs/
  CONSTRAINTS.md             # ≤ 20 行：常驻红线（5-8 条，永不扩张）
  CONTEXT.md                 # ≤ 40 行：模块 → 文件路径 + 两条命令
  architecture/
    architecture.md          # 索引，≤ 60 行，写"按需下钻"原则
    foundation/              # 环境、术语、模型分层
    runtime/                 # 状态机、门、调度、恢复（现有 02 升格为 hub）
    flow/                    # 会议式流程、节点与角色（现有 03/04）
      references/            # 单屏细节，按 hub 按需读
  guides/                    # 现有 01-03 保留，定位为"操作手册"
  refs/                      # ← 新增：agents-md-refs 等价物
    test-antipatterns.md     # 20 条"别这么写测试"
    naming.md                # 命名禁令 + 守卫脚本的判定范围 + 白名单
    migration.md             # 改 schema / 改事件要动哪些文件
    frontend-routing.md      # 新页面必须改 App.tsx + nav.ts
  adr/                       # 保留，补 9 个缺失主题
  changes/                   # ← 新增：变更包（短生命周期）
    <change-id>/{proposal,spec,tasks,test,evidence}.md
  archive/                   # ← 新增：结项归档
specs/
  README.md                  # 改写：只写实际存在的目录
  acceptance/                # ← 新增：AC 清单（每 run 引用一份）
evidence/                    # ← 新增：按日期/主题归档
```

### 5.2 六条硬规则（写进 `docs/README.md`，可被 `docs_check.py` 兜住的优先）

1. **`AGENTS.md` ≤ 80 行**，只允许三类内容：门禁命令、`docs/refs/*` 的指针、绝对禁令（≤6 条）。从 173 行砍到 80 行的办法：把现有"Footguns / 已经付出过代价的坑"整段搬进 `docs/refs/footguns.md`，`AGENTS.md` 留一行链接。
2. **`docs/CONTEXT.md` ≤ 40 行**：只写"要改 X 就去 Y"的映射，不写解释。
3. **任何 `docs/**/*.md` 首行必须是 `状态：现行 ｜ 校准基线：<7-40 hex>`**（`docs_check.py:153-165` 已强制）。新增文档照做即绿。
4. **引用代码一律带目录前缀 + 行号**（`backend/app/engine/agent_loop.py:87`），并且**端点不超过目标文件行数**（`:212-227` 会红）。这样文档和代码的偏移会被 CI 抓住——这是你比 B 强的地方，别丢。
5. **`docs/refs/*.md` 每条禁令必须附"违反后果"一句**（照 `test-antipatterns.md:7-34` 的写法：禁令 → 为什么 → 正确做法）。没有后果的禁令半年后没人遵守。
6. **变更包五件套**：`proposal`（Why/What/Non-Goals）→ `spec`（ADDED/MODIFIED/REMOVED + `REQ-ID`）→ `tasks`（每行带 `id/parent/deps/scope/req`）→ `test`（黑盒探针矩阵：`deploy_cmd` + `probe_cmd`）→ `evidence`（`signed_by` + 结论 + 复跑命令）。`tasks` 未全绿不许开跑，`requirement` 未 frozen 不许生成任务——这条状态机直接搬 B 的（`openspec-manager.ts:692-699`）。

### 5.3 让"agent 更新开发不跑偏"的三个机制（缺一个就会跑偏）

| 机制 | 做法 | 为什么有效 |
|---|---|---|
| **指针索引** | `AGENTS.md` 只写链接，细节在 `docs/refs/*`，触发条件命中才读 | agent 启动常驻上下文从 173 行降到 80 行，省下的预算给任务本身 |
| **规范与代码同源** | `docs/refs/naming.md` 里的黑名单必须和 `structure_audit.py` 的常量**同一处定义**（脚本读 md 或 md 引用脚本常量），任一方改动 CI 就红 | 你现在 13 个 `common.py` 的根因就是两处各写一份 |
| **守卫自带测试** | 给 6 个守卫各写 1 条"故意违规必须红"的用例（喂一个假文件进临时目录） | 你自己承认 `AGENTS.md:97` 写了"硬拦"而实际不拦——没有测试的守卫等于没有守卫 |

### 5.4 证据归档规范（照搬 B 的最小可用版）

```
evidence/<YYYY-MM-DD>/<主题>/
  README.md      # 人读：结论一句话 + 离线复跑命令 + 逐文件说明"谁读它"
  receipt.json   # 机读：命令、退出码、耗时、覆盖的 AC 列表
  *.png          # 对比截图（改动前-*.png / 改动后-*.png）
  *.patch        # 可独立复核的 diff（带短哈希命名）
evidence/bundle.json  # 顶层索引：每个目录的 SHA-256
```
一条规矩：**`README.md` 里的结论必须能被 `receipt.json` 里的退出码复现**，否则不许写"通过"。

---

## 6. 专项：Native CLI 路线的取舍与迁移路径

### 6.1 明确判断：**混合（Hybrid），不是照搬**

理由不是折中主义，是四条代码级事实：

| 事实 | 含义 |
|---|---|
| A 的压缩/预算/事件流/前缀缓存是**一等公民**（`conversation/compact.py:107-113,187-204`、`llm/budget.py:7-13`、`engine/events.py:82-119`、`conversation/builder.py:120-124`） | 这些能力 B 完全没有（`runtime` 证据："上下文窗口不由宿主裁剪"）。换成纯 CLI 路线，**等于把这四项全扔掉** |
| B 的宿主自己也留了自建 loop（`daemon/adapters/native-api.ts:165-236`，4 工具无 shell） | "Native CLI first"是**优先级主张**，不是排他教条 |
| A 的 short-call 场景占比高：`judge.py` 402 行、`meeting/` 32 文件、`plan_generation/` 9 文件全是结构化短调用 | 这些走 CLI 进程，启动开销（秒级）比 HTTP 调用（百毫秒级）差一个数量级，**收益为负** |
| A 缺的正好是 B 强项：真实执行面（5 工具/无树杀）、journal/supersede、worktree、中断续跑 | 这四项**必须**从 B 借，且只能靠"进程 + 会话"模型拿到 |

所以结论是：**保留 HTTP loop 作为"控制面"（planner / judge / meeting / 压缩 / 预算 / 事件流），新增 CLI adapter 作为"执行面"（dev / verify / docs_agent 这类需要真的改代码跑命令的节点）。** 这就是 B 自己也在做的事，只是它把优先级写得更绝对。

### 6.2 三阶段迁移路径

**阶段 1：补执行面的下限（不引入 CLI，2-3 周）**
1. `toolkit/registry.py` 扩容：现有 5 个 → 加 `apply_patch`、`search`（rg 包装）、`run_tests`（带结构化结果解析）、`finish` 保留。工具边界从"路径包含"升级为"路径包含 + 危险命令拒绝列表 + 只读工具与写工具分离"。
2. **进程树回收**：把 `proc.kill()`（`registry.py:189-193`）换成"Windows `taskkill /T /F` / POSIX 进程组 SIGKILL + `pkill -P`"，照 `providers/process-tree-reap.ts:89-165` 抄。
3. **条目级 journal**：`messages` 表加 `item_key` + `attempt_id` + `superseded_by_attempt_id`，唯一约束 `(turn, attempt, item_key)`；启动时对账写 `turn_interrupted`（照 `session-journal-store.ts:173-194`、`turn-state-machine.ts:618-630`）。
4. **中断续跑**：`recovery.py` 从"重扫 3 态补门"升级为"读 journal 重建 loop 上下文再续跑"，要能回答"上一轮第 7 步的工具结果是什么"。
   *验收门*：kill -9 服务后重启，run 能从中断的 step 继续，事件流不重不漏。

**阶段 2：把执行面换成 CLI（3-5 周）**
1. 新增 `backend/app/llm/providers/cli/`：`base.py`（抽象 `spawn`/解析结构化输出/超时/树杀）+ `pi.py`、`codex.py`、`claude.py` 三个 adapter（B 的 9 个 CLI id 里挑 3 个够用）。
2. `ModelInfo` 加 `kind: http|cli` 位；`pool.adapter_for()` 按 kind 分派；`agent_loop.run_agent()` 增加 CLI 分支：不再自己发工具调用，而是把任务交给 CLI 进程，宿主只做**事件翻译 + 超时 + 成本核算**。
3. `engine/runners/{dev,verify,docs_agent}.py` 切到 CLI 路径；`judge` / `meeting` / `plan_generation` **保持 HTTP**（写死不许切，理由见 6.1）。
4. **模型白名单**：照 `AGENTS.md:16-17` + `benchmark-model-lock.ts:163-172` 做"非白名单 403"，别再让 25 个预设全部可跑真实联调。
   *验收门*：同一个 dev 节点分别走 HTTP 与 CLI，产物 diff 无差异；CLI 路径的中断续跑、树杀、成本记录三条测试全绿。

**阶段 3：隔离与审计（3-4 周）**
1. `git worktree` 管理：每 run 一棵 `<repo>-<run>-<suffix>`，`prune` 纳入 `am.cmd` 清理命令（照 `git-worktree.ts:507-536` + `worktree-lock.ts:60-70`）。
2. 决策账本：`gates` 表加 `target_hash` + 幂等语义，`decision` 与 `gate` 分离（照 `schema.ts:65-98`、`mission-orchestrator.ts:1037`）。
3. 工作区级回滚：`checkpoints.py` 的 JSON 快照升级为"commit + rescue ref"（照 `continuity.ts:2504`）。
   *验收门*：驳回一次，工作区真的回到目标节点之前的状态，且能证明回滚前后 `git status` 干净。

**不建议做的事**（写下来防止未来跑偏）：
- 不要为了"对齐 B"而把 `judge`/`meeting` 改成 CLI 驱动——短调用走进程是纯亏。
- 不要引入第二套状态机（A 的 7/9/7 已经封闭，B 的 12/11/8 是它的复杂度，不是标杆）。
- 不要把 `AGENTS.md` 写得更长来"补文档"——长度不是规范，**可执行**才是。

---

## 7. 整改路线图

### P0（不改架构，1-2 周，收益最大）

| # | 事项 | 具体动作 | 验收 |
|---|---|---|---|
| 1 | **修正规范失信** | 二选一：① 真拦——`structure_audit.py:177` 改成同时查文件名、范围加全仓、命中升 FAIL；② 改文档——`AGENTS.md:97` 降级为"仅目录名 WARN"。**推荐 ①**，并顺手把 13 个 `common.py` 按领域改名（如 `api/plans/common.py` → `plans/shared_inputs.py` 这类真名字） | `ruff`/`structure_audit --strict` 全绿；13 个文件消失 |
| 2 | **守卫自带测试** | 6 个守卫各加 1 条 `test_guard_*.py`：喂违规样本进 tmp 目录，必须红 | `pytest -k guard` 全绿，且故意改坏守卫会红 |
| 3 | **`specs/README.md` 对齐现实** | 删掉 4 个不存在的目录声明，补上 `test-baseline.txt` / `structure-exceptions.txt`；`structure-exceptions.txt` 的 PlanPage 999 → 886 | `docs_check`/`structure_audit` 绿 |
| 4 | **仓内垃圾清理** | 删 `backend/backend/.pytest-tmp/`、`frontend/node_modules/.ignored_*`；`am.cmd` 增加 `clean` 子命令 | `git status` 只剩预期改动 |
| 5 | **`AGENTS.md` 瘦身到 ≤80 行** | Footguns 整段搬 `docs/refs/footguns.md`；新增 `docs/CONTEXT.md`（≤40 行模块映射） | `wc -l AGENTS.md` ≤ 80；`docs_check` 绿 |
| 6 | **VERIFY 换判定** | `verify.py:68` 的 AC 子串匹配 → "AC 必须绑定一个可执行命令/测试 ID，跑完拿退出码"（最小版即可，不必上 B 的 certifier） | 新增 `test_verify_requires_execution`：只有文本没有执行的 VERIFY 必须判 fail |

### P1（补过程资产，2-4 周）

| # | 事项 | 验收 |
|---|---|---|
| 7 | **建 `evidence/` + 归档规范** | 至少 3 条记录（一条来自 `e2e_demo.py --auto --demo-reject`），每条含 README+receipt.json+patch |
| 8 | **建 `docs/changes/` 五件套 + 状态机** | 选一个真实小改动走完整套；`status` 状态迁移有脚本校验 |
| 9 | **补 `docs/refs/` 四篇** | `naming.md`（与守卫常量同源）、`test-antipatterns.md`（≥20 条带后果）、`migration.md`、`frontend-routing.md` |
| 10 | **`specs/acceptance/` + AC→用例映射** | 每个 run 从 `specs/acceptance/*.json` 取 AC 清单；`report` 能输出 `AC-X = passed/not_run` |
| 11 | **补 5 篇 ADR** | 存储与迁移、事件契约版本化、测试策略、前端架构、可观测性；每篇含"被否方案" |
| 12 | **mypy 增量门** | `mypy --strict` 白名单 3-5 个模块起步，只进不出（照 `test-baseline.txt` 的"只升不降"思路） |

### P2（架构升级，见 §6 三阶段）

| # | 事项 |
|---|---|
| 13 | 工具面扩容 + 进程树回收 + 条目级 journal + 中断续跑（阶段 1） |
| 14 | CLI adapter + 执行面切换 + 模型白名单（阶段 2） |
| 15 | worktree 隔离 + 决策账本 + 工作区回滚（阶段 3） |

**预估**：P0 ≈ 8 人日，P1 ≈ 15 人日，P2 ≈ 40-50 人日。P0 做完，这份评估的"规范控制"分数会从 45 涨到 70 左右；P1 做完"过程资产"从 35 涨到 75。

---

## 8. 我刻意不建议做的事

1. **不要照搬 B 的规模**。B 的 `docs/` 有 251 篇、`evidence/` 1000+ 文件，那是 32 万行项目的配套体量。你 9.8 万行，文档目标应该是"少于 40 篇但每篇都被引用"。
2. **不要放弃 `docs_check.py`**。它是你比 B 强的地方（1070 条引用机械校验），B 完全没有等价物。
3. **不要把 CI 从 7 job 扩到更多**。你的问题是 job 里"守卫不够狠"，不是"job 不够多"。
4. **不要压平你的 Git 历史去模仿 B 的"1 commit"**。B 那是交付压平的结果，不是开发过程；你的 14 个分支该做的是合并收敛，不是压成一个。
5. **不要写更多"自检清单"类文档**。你已经有一份 173 行 `AGENTS.md` 证明"长文件不产生遵守"。

---

## 附录：关键证据索引

**A 侧**
- `AGENTS.md:97`（命名禁令自称硬拦）、`:100`（≤600 行）、`:113`（证据判定四共判）
- `tools/structure_audit.py:27`（CODE_ROOTS）、`:175`（作用范围）、`:177`（只判目录）、`:181`（WARN）、`:189-192`（util >200 行才查）、`:235`（strict 只认 FAIL）
- `tools/docs_check.py:27-30`（`:12-34` 语法）、`:71-75`（扫描范围）、`:153-165`（状态行）、`:212-227`（红条件）
- `backend/app/engine/agent_loop.py:87-240`（run_agent 主循环）、`:243-289`（JSON 协议降级）
- `backend/app/toolkit/registry.py:46-99`（5 工具与边界）、`:189-193`（只 kill 直接子进程）
- `backend/app/engine/roles/handlers/gates/verify.py:68`（AC 子串匹配）
- `.../gates/traceability.py:325`（只查 test_cases_json 非空）
- `backend/app/engine/judge.py:293`（连驳 2 次转人）
- `backend/app/engine/gates.py:364`（reject 级联）、`orchestrator/failures.py:141`（attempts 3）、`.../state/checkpoints.py:165`（回滚=状态回 pending）
- `backend/app/conversation/policy.py:9-11`、`compact.py:107-113,187-204`（压缩策略）
- `backend/app/llm/pool.py:20-46`（能力位）、`llm/budget.py:7-13`（预算比例）、`llm/crypto.py:17-31`（Fernet）
- `backend/app/engine/events.py:82-119`（seq + Last-Event-ID）、`api/runs/events.py:38-58`（回放 + 15s ping）
- `specs/README.md:6-12,19`（5 项声明）、`specs/structure-exceptions.txt`（PlanPage 999）
- `docs/README.md:89-94`（ADR 格式要求）

**B 侧**
- `AGENTS.md:1-70`、`:7`（指针）、`:15`（测试取舍）、`:16-17`（Native CLI first + 模型白名单）、`:70`（产物不许写回本仓）
- `docs/CONSTRAINTS.md:10-16`、`docs/CONTEXT.md:15-27`（27 行）
- `docs/architecture/architecture.md:18,41`、`docs/architecture/phase-3-verification/verification.md:11,28,36-41`
- `docs/architecture/phase-1-requirements/references/spec-artifacts.md:9-25,29,46,53-70,74-109,113-138,142-148,162`
- `docs/agents-md-refs/test-antipatterns.md:7-34`、`skills/orchestration/SKILL.md:11,23-35`
- `src/main/core/openspec-manager.ts:522-561,601-651,692-699,703-714`（change 包机械校验 + 冻结态 + 交付声明校验）
- `src/main/verification/write-isolation-and-risk.ts:9-31`（写隔离）、`certifier.ts:140,241,536,583`、`verification-rubric.ts:345,598,601`、`report.ts:219-308`
- `src/main/session/session-journal-store.ts:173-194,202-225`、`turn-state-machine.ts:355-375,618-630`、`native-session-runner.ts:197-204,362-367,494-502,2151-2167`
- `src/main/providers/local-cli-discovery.ts:77-117,2041,2122-2147,2302-2310,2435-2444,2573-2583`、`process-tree-reap.ts:89-165`、`benchmark-model-lock.ts:163-172`
- `src/main/git/git-worktree.ts:507-536`、`git/worktree-lock.ts:60-70`、`daemon/runtime-ownership.ts:79-99`、`daemon/http-router.ts:232-237`
- `src/main/persistence/schema.ts:55,65-98`、`src/shared/v3-types.ts:13,29-79`、`orchestration/continuity.ts:2467,2504,2510`
- `evidence/2026-11-29/shortmark/README.md:5-25`、`evidence/phase-4/a0/README.md:6-16`、`evidence/2026-11-29/evidence-bundle.json:2-18`
- `tests/fixtures/changes/chg-mp-stash-grounding/evidence.md:7`
