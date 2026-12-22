# spec · 工程基建（G 域）

> 状态：定稿（2026-12-12）；阶段 3.2 评价 v1 基建扩展（2026-12-19，D-105 ~ D-109）｜ 依据：D-007 / D-011 / D-019 / D-021 / D-022 / D-053 / D-076 ~ D-086 / D-105 ~ D-109
> 上游：[spec-runtime.md](spec-runtime.md)、[spec-execution.md](spec-execution.md)、[spec-orchestrator.md](spec-orchestrator.md)、[spec-doc-contracts.md](spec-doc-contracts.md)、[spec-ui.md](spec-ui.md)、[spec-evaluation.md](spec-evaluation.md)
> 本文件只回答四件事：技术选型、目录结构、测试策略、CI 配置。运行语义不在这里重复。

## 1. 技术选型表

### 1.1 G1–G10 结论

| 项 | 选择 | 理由 | 被否方案 | 依据 |
|---|---|---|---|---|
| G1 语言栈 | 编排器 / 运行层 Python 3.13；界面 TypeScript + React | 进程控制（job object / process group）、pydantic 契约、React Flow 图交互各自最优 | 全 TypeScript（Windows job object 要 native addon）；全 Python（图交互打折）；Go/Rust 后端（v1 开发速度不划算） | D-022 |
| G2 编排器形态 | `se run` 启动的独立 CLI 进程；不是 HTTP 服务，也不是 UI 可 import 的库 | 一个进程只服务一个 run；状态 / 控制 / 事件只走 run 目录文件；UI 崩溃不带崩编排器 | HTTP 服务（引入端口 / 鉴权 / 生命周期）；同进程库 API（UI 崩溃带崩编排器）；消息队列（v1 单机不需要） | D-021、D-019 |
| G3 存储 | JSON 文件：`state.json` / `graph.json` / `events.jsonl` / `manifest.json` / `layout.json`；无数据库；内存索引从文件重建 | 打开就能看、可 diff、崩溃恢复只读一个文件 | SQLite（schema 迁移与查询工具）；Postgres（单机 v1 过重）；外部 tracker（账号 / 网络依赖） | D-007 |
| G4 git 操作 | `subprocess` 调本机 `git` CLI；`gh` 只用于 v2 GitHub 适配 | 与 D-020 的 rebase / `--no-ff` 直接对应；错误信息可读；Windows 路径由 CLI 处理 | pygit2 / libgit2（原生依赖与构建成本）；dulwich（worktree / rebase 支持不完整）；GitHub API（v1 不依赖账号） | D-076 |
| G5 测试分层 | unit / contract / e2e 三层；pytest marker + Vitest | 纯函数、契约漂移、跨进程 / git 行为分别有最快的失败定位 | 只单测（覆盖不了完整 run）；只 e2e（定位慢、规则组合覆盖不足）；BDD 框架（v1 不需要额外语法层） | D-077 |
| G6 假 LLM provider | `FakeProvider` + `FakeCliHarness` v1 必备；e2e / CI 默认只用假实现 | 离线、零费用、可复现；是 e2e 与契约测的地基 | 真实模型进 CI（费用 / 网络 / 不确定性）；只录制回放（prompt 漂移后维护成本高）；只 mock 单测（覆盖不了完整 run） | D-078 |
| G7 CI 范围 | GitHub Actions 单一 `.github/workflows/ci.yml`；本地执行同一组命令 | PR 有门禁；Windows 进程树必须进矩阵；本地与 CI 不维护两套脚本 | 只本地跑（PR 无门禁）；Jenkins / GitLab CI（多一套配置与凭据）；本地脚本 + CI 调脚本（双维护漂移） | D-079 |
| G8 目录结构 | `src/se/<domain>/` 域包；包根 `__init__.py` 是唯一公开 API，其余进 `_internal/`；`src/ui/` 放 TS/React 与页面服务 | 深模块：接口窄、内部可换；测试只依赖包根；删一个模块不牵连其他包 | 按层分 domain / infra / api（跨层改动散落）；平铺 `src/*.py`（无包边界）；单一大包（公开 / 内部混在一起） | D-080 |
| G9 代码规范 | Python `ruff check` + `ruff format` + `mypy`；TS `eslint` + `tsc --noEmit` + `prettier`；pre-commit 本地可选，CI 强制 | 双工具链各用一套主流工具；类型检查能拦住契约字段漂移；CI 不依赖开发者是否装钩子 | 只 lint 不做类型检查（契约漂移进不来）；black + isort + flake8（三套配置重复）；强制 husky（覆盖不了 Python） | D-081 |
| G10 分支策略 | 开发层一工单一分支 / worktree（`feat/<ticket-id>`）；PR；CI 绿 + 一次人工过目；人 squash merge；`main` 保护 | 开发层人主导、人验收；squash 保持历史可读；与运行层 D-020 的 `--no-ff` 分层 | 直接 push `main`（无门禁）；agent CI 绿后自动 merge（缺人工过目）；保留 merge commit（开发层历史噪音） | D-082 |
| 工具链 | Python 3.13 + `uv` + `pyproject.toml`；Node 22 + npm；Vite + React + React Flow；pydantic v2 → JSON Schema → TS 类型（`json-schema-to-typescript`）+ Ajv；PyYAML；`psutil` + `pywin32`（Windows）；`argparse` | `uv` 固定 Python 与依赖；npm 随 Node 自带；契约只写一次；`argparse` 避免 CLI 框架依赖 | Poetry / pip-tools（慢、锁文件弱）；pnpm / yarn（多一个包管理器）；Next.js（SSR 不需要）；手写 TS 类型（必漂移）；click / typer（v1 子命令少，不值得加依赖） | D-022、D-080 |
| 配置 | `se.toml`（TOML，标准库 `tomllib` 读取）；`role.yaml` 仍用 YAML | 配置有注释、分节；角色契约已由 D-041 定为 YAML，不另起一套 | 全 YAML（配置与角色混用同一解析器）；JSON（不能写注释）；只用环境变量（不可检视） | D-080 |
| 本地页面服务 | 实现 / 构建归 F；`src/ui/server/index.ts` 用 Node `node:http`，只服务静态文件 + 两个窄写端点；G 只定启动、端口、生命周期、安全边界 | 与 UI 同语言、同构建；路由白名单显式；不引入 G 侧服务 | G 侧 Python 服务（与 F 端点双实现，违反 D-019 / D-074）；Express / Fastify（两个路由不值得加依赖）；编排器同进程（UI 崩溃带崩编排器） | D-083 |
| 页面服务写端点 | 不设 token；仅 loopback + Origin 检查；`POST /control` 形状校验、`PUT /layout` schema 校验；命令文件即审计 | 本机任意进程本来就能直接写 `control/`，token 不构成安全边界；与 D-074 一致 | token / 登录（防不住同机进程，增加配置）；绑定 `0.0.0.0`（暴露到局域网）；服务端做命令语义判断（越界） | D-084 |
| 封存 | `manifest.sealed_at` 非空即封存；UI 写盘前检查并返回 `409 RUN_SEALED`；编排器拒绝启动已封存 run；再跑开新 run | Windows 目录只读属性不阻止新建文件，必须有显式门；manifest 在 F 只读清单内（A11） | 只靠文件系统只读（Windows 不可靠）；UI 读 `state.json` 判断（越过 D-074）；允许解封复用 run-id（违反 D-015） | D-086 |
| 清理 | `se gc` 只删除已 sealed 的整 run 目录（含 `targets/`、`evaluations/`、`acceptances/`）；参数见 §1.4；#158 `se retention` 按策略整 run 删除/归档（默认全关） | 审计与封存按整 run 保留；不做按文件裁剪；pins / 未封存 / needs-human 永不自动清理 | 定时自动清理（丢审计）；按条数裁剪（静默截断）；按文件删除（破坏封存语义） | D-085、D-106 |

### 1.2 F 域交接：本地页面服务

| 项 | 结论 |
|---|---|
| 归属 | 实现 / 构建 / 两个端点的契约归 F；进程启动、端口、生命周期、安全边界归 G。不新增 G 侧服务（D-019 / D-074 / D-083）。 |
| 启动与守护 | 操作员在仓库根执行 `npm --prefix src/ui run serve -- --run <run-id> [--port 4173]`。独立前台进程；v1 不守护、不自拉起；崩溃只影响界面，不影响 run。 |
| 端口 | 默认 `127.0.0.1:4173`；`EADDRINUSE` 立即非 0 退出并提示；不自动换端口；`--port` 可覆盖。 |
| 与编排器 | 不同进程、不同启停顺序；编排器不知道 UI 存在；UI 只读 run 目录，写 `control/<uuid>.json` 与 `layout.json`。 |
| 写端点边界 | v1 不设 token。仅绑定 `127.0.0.1`；请求带 `Origin` 时只接受 `http://127.0.0.1:<port>`；`POST /control` 只做 D-074 的 type / 字段形状校验，`PUT /layout` 只做 spec-ui §6 的 schema 校验；通过后 temp + rename 原子写。持久留痕就是命令文件本身：`control/<uuid>.json` 被消费进 `done/`，被拒进 `rejected/`；非法请求写服务 stderr，不落 run 目录。 |
| `control/rejected/` 生命周期 | 随 run 一起封存只读；v1 不自动清理、不按条数 / 时间裁剪；只随人工动作增长，不随调度 tick 增长。清理只通过 `se gc` 删除整 run，且只删已 sealed run。 |
| 封存门 | UI 写盘前只检查 `manifest.sealed_at`，非空返回 `409 RUN_SEALED`；编排器拒绝启动已封存 run；封存后再跑必须新建 run-id。该检查只读 manifest（F 只读清单内，A11），不读 `state.json`、不做命令语义判断。 |

### 1.3 默认配置表

配置文件固定为仓库根 `se.toml`。以下值未写进决策的部分，以本表为准；`max_concurrency` 与 `attempt_limit` 分别引用 D-011 / D-053。

| 键 | 默认值 | 说明 |
|---|---|---|
| `run.max_concurrency` | `3` | 编码票并发槽；文档票不占（D-011） |
| `run.attempt_limit` | `3` | 每任务项尝试上限（D-053） |
| `run.tick_interval_ms` | `500` | 调度 tick；控制命令每 tick 扫描 |
| `run.shutdown_grace_s` | `10` | 杀进程树前的等待 |
| `timeouts.coding_s` | `1800` | 普通编码票单次尝试 |
| `timeouts.test_code_s` | `1800` | 测试代码票单次尝试 |
| `timeouts.doc_s` | `600` | 文档票单次尝试 |
| `timeouts.discussion_s` | `300` | 讨论发言票单次尝试 |
| `timeouts.review_s` | `600` | 审查票单次尝试 |
| `timeouts.probe_s` | `900` | 门 / 探针单条命令 |
| `model.request_timeout_s` | `120` | 单次直调模型请求 |
| `model.max_tokens` | `8192` | 单次直调模型请求的最大输出 token 数（正整数） |
| `discussion.max_rounds` | `3` | 讨论轮数上限（D-035 / D-050） |
| `evaluation.max_revisions` | `2` | 评价门业务修改预算上限（初始评价 + 最多两轮修改 = 最多三次评价；非负整数；D-107） |
| `evaluation.checklist_version` | `se-evaluation-checks-v1` | 评价检查表版本，冻结进 `EvaluationPlan`（非空字符串；D-107） |
| `evaluation.author_revision_chunk_chars` | `8000` | 长方案作者修订单段字符上限（正整数，控制单次输出规模；D-110） |
| `ui.host` | `127.0.0.1` | 只允许 loopback |
| `ui.port` | `4173` | 页面服务默认端口 |
| `ui.layout_debounce_ms` | `300` | `PUT /layout` 防抖（D-073） |
| `ui.assets_dir` | `src/ui/dist` | UI 构建产物 |
| `paths.runs_dir` | `runs` | run 根 |
| `paths.worktrees_dir` | `.se/worktrees` | worktree 根（D-016） |
| `paths.roles_dir` | `roles` | 角色目录 |
| `paths.skills_dir` | `skills` | 全局 skill |
| `harness.default` | `claude` | cli 角色缺省 harness（D-010 / D-041） |
| `harness.claude_bin` | `claude` | Claude Code 可执行名 |
| `harness.pi_bin` | `pi` | Pi 可执行名 |
| `git.bin` | `git` | git CLI |
| `log.level` | `info` | 进程日志级别 |
| `retention.enabled` | `false` | 仅控制 `se.run` 末尾自动清理（#158 / D-111）；显式 `se retention` CLI 始终按策略评估 |
| `retention.max_age_days` | `0` | 已封存 completed run 的 TTL（天）；`0`=不按时间清理 |
| `retention.failed_max_age_days` | `0` | failed run 的 TTL；`0` 回退 `max_age_days` |
| `retention.max_runs` | `0` | `runs_dir` 直接子 run 数上限；`0`=不限 |
| `retention.max_bytes` | `0` | `runs_dir` 直接子 run 目录总字节上限；`0`=不限 |
| `retention.keep_recent` | `0` | 始终保留最新 N 个可清理候选 |
| `retention.archive` | `false` | `true`=归档到 `.se/archive/<run-id>`，`false`=删除 |
| `budget.enabled` | `false` | 预算总开关（#158 / D-116） |
| `budget.on_exceed` | `pause` | 超限动作：`warn` / `pause` / `reject` |
| `budget.warn_percent` | `80` | 1..100；`spent*100 >= limit*warn_percent` → warn |
| `budget.run_tokens` / `budget.run_cost_usd` | `0` / `0.0` | 单 run 阈值（0=关） |
| `budget.ticket_tokens` / `budget.ticket_cost_usd` | `0` / `0.0` | 单票阈值 |
| `budget.role_tokens` / `budget.role_cost_usd` | `0` / `0.0` | 单角色阈值（run 内） |
| `budget.global_tokens` / `budget.global_cost_usd` | `0` / `0.0` | 全局阈值（全账本，跨 run） |

- 所有超时为秒，必须为正数；`0` 不是“无限”，配置 `0` 视为非法。
- 例外：`retention.*` / `budget.*` 的数值 `0` / `false` 表示**该规则关闭**（详见 [retention-budget.md](retention-budget.md) 的「保留策略」与「预算策略」两节）；其余配置项仍遵守上一条。
- 数值只影响运行参数，不改变任何状态机语义。
- `[evaluation]` 配置节（`evaluation.max_revisions`、`evaluation.checklist_version`、`evaluation.author_revision_chunk_chars`）对应 `_EvaluationConfig(max_revisions: int = 2, checklist_version: str = "se-evaluation-checks-v1", author_revision_chunk_chars: int = 8000)`；`max_revisions` 必须为非负整数，`checklist_version` 非空，`author_revision_chunk_chars` 必须为正整数；缺省使用默认值，非法值加载即拒绝。详见 [spec-evaluation.md](spec-evaluation.md) §10.4。

### 1.4 CLI 命令面与 `se gc`

v1 的 CLI 入口是 `se`（Python 包 `src/se/cli/`）。`se gc` 是本项目第一个需要完整参数契约的 CLI 命令。

| 命令 | 作用 | 关键契约 |
|---|---|---|
| `se run --idea <text>` | 启动一个 run | 一进程一 run（D-021）；常驻控制等待：`paused` / `needs_human` 时保持进程存活并轮询 `control/`，到 `completed` / `failed` 自动写 `manifest.sealed_at` 并封存 |
| `se seal <run-id>` | 幂等补写封存 | 只对 `completed` / `failed` 生效；写 `sealed_at`、生成 `CHANGELOG.md`、文档转 `frozen`；已 sealed 为 no-op |
| `se check <run-id>` | 跑 C 域三个检查器 | `check-schema` / `check-vocab` / `check-refs`；退出码 0/1；输出 `{file, rule, path, message}` |
| `se gc [options]` | 删除已 sealed 的整 run | 参数与安全边界见下 |
| `se retention plan/apply/pin/unpin/pins/restore/audit` | 保留策略管理（#158） | 见 [retention-budget.md](retention-budget.md) 的「CLI 命令面」一节；`apply` 缺 `--yes` → exit 2 |
| `se budget status/ledger/reconcile` | 预算状态、账本与 provider 账单对账（#158） | 见 [retention-budget.md](retention-budget.md) 的「预算策略」「预算闸门」「对账」三节 |

**`se gc` 参数**

```text
se gc [--runs-dir <path>] (--older-than <duration> | --all-sealed) [--dry-run] [--yes] [--json]
```

| 参数 | 必填 | 规则 |
|---|---|---|
| `--runs-dir` | 否 | 默认取 `se.toml` 的 `paths.runs_dir`（`runs`） |
| `--older-than` | 二选一 | `<N>d` / `<N>h` / `<N>m`（正整数 + 单位；`m` = 分钟），以 `manifest.sealed_at` 为基准 |
| `--all-sealed` | 二选一 | 删除全部已 sealed run；与 `--older-than` 不得同时出现 |
| `--dry-run` | 否 | 只打印将删除 / 跳过的 run，退出 `0` |
| `--yes` | 否 | 实际删除必须显式给出；缺失时打印计划并退出 `2` |
| `--json` | 否 | 输出 `{"dry_run":bool,"deleted":[...],"skipped":[{"run_id":...,"reason":...}]}` |

**`se gc` 安全边界**

- 只处理 `--runs-dir` 的直接子目录；不递归、不跟随 symlink / junction、不接受 `..` 路径。
- 删除条件必须全部满足：`manifest.json` 可解析；`manifest.sealed_at` 是非空 ISO-8601；`state.json.status` ∈ `completed` / `failed`；若给了 `--older-than`，`sealed_at` 早于截止时间。
- `sealed_at` 非空但 `state.json.status` 仍为 `running` / `paused` / `needs_human` → 视为损坏，跳过并报错，退出码 `1`。
- 任一条件不满足 → 跳过并报告，不删除；**未 sealed 的 run 永远不删**，即使给了 `--all-sealed`。
- 删除单位是整 run 目录（含 `targets/`、`evaluations/`、`acceptances/` 等全部子目录）；不做按文件清理、不裁剪历史评价轮次；不清理 `.se/worktrees/`（孤儿 worktree 由启动对账处理）。#158 起另有 `se retention apply`：按 `[retention]` 策略**整 run 删除或归档**（归档到 `.se/archive/<run-id>`，可 `restore`），受 pins / protect / NEEDS_HUMAN / 未封存保护，仍不按文件；`se gc` 的上述安全边界不变。
- 退出码：`0` 成功 / dry-run；`1` 删除失败或发现损坏 run；`2` 缺少 `--yes`。

**#158 实现与扩展**：`se gc` 由 `se.retention.gc_runs` 驱动，CLI 输出保持上表三字段 JSON（`dry_run` / `deleted` / `skipped`）与 0/1/2 退出码；在 #62 条件上**额外**保护 `pins` / `protect` / `NEEDS_HUMAN` / hidden / symlink（更严，不放松既有删除条件），损坏按 #62 口径（manifest/state 不可读、`sealed_at` 非法、已 sealed 但 `state.status` 非终态 → 跳过并 exit 1）；`gc.delete` / `gc.failed` 写 `.se/audit.jsonl`（`ops-audit/1`），审计失败 → exit 1；`--older-than` 上限 36500d（超限 argparse exit 2）；Windows 下对 runs 子树使用 `\\?\` 扩展路径（>MAX_PATH 可正确计量 / 删除），`pin` / `protect` / `restore` 对大小写 / 尾点别名取规范名。保留策略的 delete/archive 走 `se retention apply`（整 run 目录，同样不按文件）。完整字段、退出码与示例见 [retention-budget.md](retention-budget.md) 的「se gc 契约」一节。

### 1.5 真跑一个 run（真实 provider）

默认 `se run` 用 `PlanningExecutor`（确定性假规划器），不调用网络。要让 planning 票走真实模型，显式设置 `SE_PROVIDER=1` 并提供凭据：

```bash
SE_PROVIDER=1 ANTHROPIC_API_KEY=<key> uv run se run --idea "做一个待办清单"
```

- `SE_PROVIDER=1`（也接受 `true` / `yes` / `on`）：`se.run` 使用 `DirectModelExecutor`，由官方 Anthropic SDK 读取 `ANTHROPIC_API_KEY`（以及可选的 `ANTHROPIC_BASE_URL`）。
- 不设 `SE_PROVIDER`：使用 `PlanningExecutor`，不联网、不需要 key。
- **为什么必须是显式开关**：宿主环境（例如 Claude Code）可能已经设置 `ANTHROPIC_BASE_URL`。若 `se.run` 仅凭该变量判断，测试与本地 walkthrough 会被静默带到宿主/真实 provider 上；`SE_PROVIDER=1` 把「是否真调模型」变成一个显式、可审计的选择。
- 本地假 provider 联调时，同样设置 `SE_PROVIDER=1`，把 `ANTHROPIC_BASE_URL` 指向本机 HTTP 服务，并设置任意非空 `ANTHROPIC_API_KEY`；`tools/verify/ticket_15.py` 就是这一路径的验收。

## 2. 目录树

```text
se/
├─ pyproject.toml                  # Python 3.13 / uv / ruff / mypy / pytest
├─ uv.lock
├─ se.toml                         # 运行配置，见 §1.3
├─ .python-version                 # 3.13
├─ .pre-commit-config.yaml         # 本地可选钩子
├─ .gitignore                      # runs/、.se/、dist/、测试产物
├─ .github/
│  └─ workflows/
│     └─ ci.yml                    # 唯一 workflow，见 §4
├─ docs/                           # 开发层文档（现有）
├─ roles/                          # 八个固定角色，启动时扫描（D-105 新增第 8 个角色 evaluator）
│  ├─ pm/                          #   role.yaml + prompt.md + output.schema.json
│  ├─ architect/
│  ├─ planner/
│  ├─ coder/
│  ├─ tester/
│  ├─ reviewer/
│  ├─ fixer/
│  └─ evaluator/                   #   三席共用模板（requirement/feasibility/delivery 视角块）
├─ skills/                         # 全局 skill；v1 为空，机制就绪
├─ schemas/                        # pydantic 导出的 JSON Schema（契约集）
│  ├─ state.schema.json
│  ├─ graph.schema.json
│  ├─ control.schema.json
│  ├─ envelope.schema.json
│  ├─ layout.schema.json
│  ├─ manifest.schema.json
│  ├─ role.schema.json
│  ├─ events.schema.json
│  ├─ artifact.schema.json
│  └─ evaluation.schema.json       # 评价记录契约（D-105 ~ D-109；与其余 schema 同源生成）
├─ scripts/
│  └─ gen_schemas.py               # pydantic → schemas/*.json；--check 供 CI 用
├─ src/
│  ├─ se/                          # Python 包
│  │  ├─ __init__.py               # 公开 API：__version__、run()
│  │  ├─ __main__.py               # python -m se
│  │  ├─ cli/                      # 公开：main()
│  │  ├─ config/                   # 公开：Config、load_config()
│  │  ├─ contracts/                # 公开：models、check_*、validate_*、version_hash
│  │  ├─ orchestrator/             # 公开：Orchestrator、RunStore、GraphBuilder
│  │  ├─ agents/                   # 公开：RoleRegistry、InputAssembler、ContractValidator
│  │  ├─ runtime/                  # 公开：ExecutorAdapter、ModelProvider、真假实现
│  │  ├─ tracker/                  # 公开：TrackerAdapter、MarkdownTracker
│  │  ├─ vcs/                      # 公开：GitAdapter、CliGit
│  │  ├─ probe/                    # 公开：ProbeRunner
│  │  ├─ roles/                    # 公开：load_roles()（8 角色，含 evaluator）
│  │  ├─ evaluation/               # 公开：评价模型/规则/报告/提示词/EvaluationRunner/冻结存储
│  │  ├─ changelog/                # 公开：ChangelogWriter
│  │  ├─ ops/                      # 公开：ops_dir、append_audit、read_audit、write_json_atomic（#158）
│  │  ├─ retention/                # 公开：RetentionPolicy、plan_retention、apply_retention、gc_runs、pins、restore_archive
│  │  └─ budget/                   # 公开：BudgetPolicy、record_spend、evaluate_budget、reconcile_statement
│  └─ ui/                          # F 交付：TS/React + 页面服务
│     ├─ package.json
│     ├─ package-lock.json
│     ├─ tsconfig.json
│     ├─ eslint.config.js
│     ├─ vite.config.ts
│     ├─ index.html
│     ├─ src/                      # 公开：main.tsx；app/、components/、generated/
│     ├─ server/                   # 公开：index.ts（createPageServer）
│     └─ scripts/
│        └─ gen-types.mjs          # schemas/*.json → src/generated/contracts.ts
├─ tests/
│  ├─ unit/
│  ├─ contract/
│  ├─ e2e/
│  └─ fixtures/
│     ├─ fake_cli.py               # FakeCliHarness 的可执行脚本
│     ├─ scenarios/                # FakeProvider 的预置响应
│     └─ runs/minimal/             # 页面服务 e2e 的固定 run 目录
├─ runs/                           # gitignored；运行层产物
│  └─ <run-id>/                    # D-015 布局
│     ├─ manifest.json
│     ├─ state.json
│     ├─ events.jsonl
│     ├─ graph.json
│     ├─ layout.json
│     ├─ artifacts/                # D-063：九类 + review/<task-id>.md；proposal.md 仅当前可读副本
│     ├─ targets/                  # D-106：goal.json + 不可变 proposal-0001-rN.md 快照
│     ├─ evaluations/              # D-106：eval-NNNN/{plan,request,input-snapshot,reviews/,decision,evaluation.md,...}
│     ├─ acceptances/              # D-106：acceptance-NNNN.json 接受记录
│     ├─ logs/<ticket-id>/         # D-064：result.json + stdout / stderr
│     ├─ quarantine/<task-id>/     # D-056：只读隔离区
│     ├─ control/
│     │  ├─ done/
│     │  └─ rejected/
│     └─ project/                  # D-016：被试项目 git 仓库
└─ .se/                            # gitignored；治理侧车（#158）
   ├─ worktrees/<run-id>/<ticket-id>/
   ├─ audit.jsonl                  # ops-audit/1（全局治理审计，只追加）
   ├─ pins.json                    # ops-pins/1（人工保留标记）
   ├─ archive/<run-id>/            # retention.archive=true 归档的整 run
   └─ budget/ledger.jsonl          # budget-spend/1（预算账本，只追加）
```

### 2.1 包边界与公开 API

每个包只有 `__init__.py` 是公开 API；其余实现放 `_internal/` 或下划线开头。测试只 import 包根，不 import `_internal/`。新增端口实现只加包内文件，不改其他包。

| 包 / 目录 | 公开 API 文件 | 公开符号（最小集） |
|---|---|---|
| `src/se` | `__init__.py` | `__version__`、`run()` |
| `src/se/cli` | `__init__.py` | `main()` |
| `src/se/config` | `__init__.py` | `Config`、`load_config()` |
| `src/se/contracts` | `__init__.py` | `check_schema`、`check_vocab`、`check_refs`、`validate_envelope`、`validate_payload`、`version_hash` |
| `src/se/orchestrator` | `__init__.py` | `Orchestrator`、`RunStore`、`GraphBuilder`、`ControlConsumer`、`DocArtifactWriter`、`Sealer` |
| `src/se/agents` | `__init__.py` | `RoleRegistry`、`InputAssembler`、`ContractValidator`、`DiscussionRunner`、`TicketStatusDeriver` |
| `src/se/roles` | `__init__.py` | `load_roles()`（读取 8 个角色，含 `evaluator` 与 `goal` / `evaluation_review` 输出类型） |
| `src/se/evaluation` | `__init__.py` | 评价常量（`EVALUATION_SEATS`、`SEAT_LABELS`、`POLICY_VERSION`、`CHECKLIST_VERSION`、`REPORT_TEMPLATE_VERSION`、`MAX_REVISIONS`、`SCHEMA_VERSIONS`、`HUMAN_DECISION_TYPES`、`REASON_CODES`）；`EvaluationContractError`、`ImmutabilityError`、`EvaluationReportError`、`content_hash`、`canonical_hash`、`version_of`、`validate_record`、`default_evaluation_plan`、`decide_round`、`build_revision_request`、`validate_review_against_request`、`render_evaluation_report`、`GOAL_OUTPUT_SCHEMA`、`REVIEW_OUTPUT_SCHEMA`、`REVISION_AUTHOR_OUTPUT_SCHEMA`、`evaluator_system_prompt`、`goal_request`、`author_revision_request`、`freeze_goal_snapshot`、`freeze_proposal_snapshot`、`load_goal_snapshot`、`resolve_accepted_proposal`、`EvaluationRunner` |
| `src/se/runtime` | `__init__.py` | `ExecutorAdapter`、`ModelProvider`、`CliAgentExecutor`、`DirectModelExecutor`、`PlanningExecutor`、`FakeProvider`、`FakeCliHarness` |
| `src/se/tracker` | `__init__.py` | `TrackerAdapter`、`MarkdownTracker` |
| `src/se/vcs` | `__init__.py` | `GitAdapter`、`CliGit` |
| `src/se/probe` | `__init__.py` | `ProbeRunner` |
| `src/se/changelog` | `__init__.py` | `ChangelogWriter` |
| `src/se/ops` | `__init__.py` | `ops_dir`、`audit_path`、`append_audit`、`read_audit`、`write_json_atomic`、`AUDIT_SCHEMA_VERSION`（#158） |
| `src/se/retention` | `__init__.py` | `RetentionPolicy`、`plan_retention`、`apply_retention`、`gc_runs`、`restore_archive`、`pin_run`、`unpin_run`、`list_pins`、`parse_duration`（#158） |
| `src/se/budget` | `__init__.py` | `BudgetPolicy`、`record_spend`、`load_ledger`、`evaluate_budget`、`render_budget_status`、`reconcile_statement`、`jsonl_statement_adapter`、`csv_statement_adapter`（#158） |
| `src/ui` | `src/main.tsx`、`server/index.ts` | React 入口、`createPageServer()` |

### 2.2 约定

- `schemas/` 是一个契约集：同源、同版本、同一生成器；按对象拆分文件只是为了可读性，不构成第二份契约（D-022 的“一份 JSON Schema”指这个契约集）。它由 `scripts/gen_schemas.py` 从 pydantic 模型生成，不手写；`src/ui/src/generated/contracts.ts` 由 `src/ui/scripts/gen-types.mjs` 从 `schemas/` 生成。两处生成物都进版本库，CI 用 `--check` 防漂移。
- `roles/`、`skills/`、`schemas/`、`tests/` 固定在仓库根；`runs/` 与 `.se/` 不提交。
- `src/ui/server/` 属于 F 的实现；G 只约束它的启动、端口、生命周期与写端点边界（§1.2）。
- 不建 `src/domain/`、`src/infra/`、`src/api/` 这类层目录；域包内部自行分层。

## 3. 测试策略

### 3.1 三层

| 层 | 测什么 | 不测什么 | 命令 |
|---|---|---|---|
| 单测 `unit` | 纯函数与决策表：就绪判定、尝试预算、票 / 任务 / run 状态派生、`allowed_files` 精确 / glob 匹配、八名切片拼装、契约校验顺序、讨论终止、内容哈希、控制命令形状、`layout.json` schema、`task.md` 元数据解析 | 真实子进程、真实 git、真实文件系统（除 `tmp_path`）、网络、真实模型 | `uv run pytest -m unit`；UI：`npm --prefix src/ui run test:unit` |
| 契约测 `contract` | pydantic ↔ JSON Schema ↔ TS 类型三者不漂移；C 域 `check-schema` / `check-vocab` / `check-refs`；`role.yaml`、`task.md`、`graph.json`、`state.json`、`events.jsonl`、`control` 命令、`layout.json`、`manifest.json` 的 schema；`sealed_at` 字段 | 业务流程是否跑通；真实模型输出 | `uv run pytest -m contract`；`uv run python scripts/gen_schemas.py --check`；UI：`npm --prefix src/ui run gen:check && npm --prefix src/ui run test:contract` |
| e2e `e2e` | 完整 run：规划流水线 → coding 票 → 门 → 审查 → 合并 → changelog → 封存；`state.json` / `events.jsonl` / `artifacts/` / `project/` git 历史 / `control/` / `quarantine/` 的外部可见结果；页面服务对固定 run 的读端点与两个写端点 | 内部实现细节；真实模型 / 真实 CLI；浏览器像素级 UI | `uv run pytest -m e2e`；UI：`npm --prefix src/ui run test:e2e` |

- `live` 是第四类 marker，只跑真实 provider / 真实 CLI，**不进 CI**：`uv run pytest -m live`。默认 `pytest` 不收集 `live`（`addopts = -m "not live"`）。
- 所有测试离线、可复现；不使用真实等待；时间相关行为用可注入时钟；进程相关行为用可脚本化假子进程。
- Windows 专属行为（job object、进程树、路径长度、CRLF）由 Python job 的 `windows-latest` 矩阵覆盖；非 Windows 上用 `skipif` 跳过。
- UI 组件用 Vitest + Testing Library；页面服务用 Vitest 起临时端口、`fetch` 断言状态码与文件效果；v1 CI 不引入 Playwright，浏览器验收留在手动。

### 3.2 假实现

- **`FakeProvider`** 实现 `ModelProvider`：从 `tests/fixtures/scenarios/<name>.json` 读取预置响应，按 `role` + `ticket_kind` + `node_id` + `attempt` 命中；返回合法信封 + payload。未命中的键直接让测试失败，不静默返回默认值。
- **`FakeCliHarness`** 实现 `ExecutorAdapter`，底层是 `tests/fixtures/fake_cli.py`：读 `input.json` 与场景文件，按脚本做文件改动 / 不改动，写 `logs/<ticket>/result.json`，以场景指定退出码结束；支持模拟漂移、超时、坏 JSON、非 0 退出。
- e2e 与 CI **不读任何模型 API key、不联网**；`FakeProvider` 是唯一模型实现，`FakeCliHarness` 是唯一 CLI 实现。
- 真实 `claude` / `pi` 的验收只放在手动 `live`；升级 harness 后重跑基线（D-010）。

### 3.3 e2e 场景

至少覆盖：

1. 规划流水线 `discussion → goal → proposal → evaluation → requirement → spec → {design, test} → task`，proposal 必产出；评价门覆盖首轮 pass、revise 后再 pass、耗尽/交人、`evaluation-decision` 四类决定与接受记录门控（离线假 provider）。
2. `task.md` 前 coding 任务项不存在；校验通过后追加；第二次追加被拒绝。
3. 4 张编码票、`allowed_files` 两两重叠：最多 3 张 `RUNNING`，重叠者排队。
4. 漂移：假 CLI 写白名单外文件 → `FAILED_DRIFT` → 干净重试；3 次后隔离 + `NEEDS_HUMAN`。
5. 门失败 / 审查失败 / 契约失败各自进入对应 `outcome`，并注入 `prior_diff` / `prior_evidence`。
6. 同时 2 个 `NEEDS_HUMAN` → run `paused`；`resume` 后继续。
7. `accept` / `reject` / `retry` 三种裁决，含 `human_accept` 与 `FAILED_DRIFT_ACCEPT` 拒绝。
8. 崩溃恢复：`RUNNING` 时杀编排器 → `INTERRUPTED` → 重新入队，attempt 不回退。
9. `pause` / `resume` / `rerun-ticket` 文件通道；被拒命令进 `control/rejected/` 且不占幂等键。
10. 封存：`manifest.sealed_at` 写入、`se gc` 只删 sealed run、未 sealed run 被跳过。
11. 页面服务：`GET /data/*` 白名单、`POST /control` 四种 type、`PUT /layout` schema、封存后 `409 RUN_SEALED`。

### 3.4 命令汇总

| 目的 | 命令 |
|---|---|
| Python 单测 | `uv run pytest -m unit` |
| Python 契约测 | `uv run pytest -m contract` |
| Python e2e | `uv run pytest -m e2e` |
| Python 单测 + 契约测（CI） | `uv run pytest -m "unit or contract"` |
| schema 漂移检查 | `uv run python scripts/gen_schemas.py --check` |
| Python lint / format / type | `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src/se` |
| UI 单测 / 契约测 / e2e | `npm --prefix src/ui run test:unit`、`test:contract`、`test:e2e` |
| UI lint / type / 生成检查 | `npm --prefix src/ui run lint`、`typecheck`、`gen:check` |
| UI 构建 | `npm --prefix src/ui run build` |
| 手动真实模型 | `uv run pytest -m live` |

## 4. CI 配置

v1 只有一个 workflow：`.github/workflows/ci.yml`。PR 与 `main` push 触发；Python 跑 Ubuntu + Windows，UI 与 e2e 跑 Ubuntu。CI 不注入任何模型 API key，e2e 只走 `FakeProvider` + `FakeCliHarness`。

```yaml
name: ci

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: ci-${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

env:
  PYTHON_VERSION: "3.13"
  NODE_VERSION: "22"

jobs:
  python:
    name: python-${{ matrix.os }}
    runs-on: ${{ matrix.os }}
    timeout-minutes: 30
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, windows-latest]
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
        with:
          python-version: ${{ env.PYTHON_VERSION }}
          enable-cache: true
      - run: uv sync --frozen
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: uv run mypy src/se
      - run: uv run python scripts/gen_schemas.py --check
      - run: uv run pytest -m "unit or contract" --junitxml=python-test-results.xml
      - uses: actions/upload-artifact@v4
        if: failure()
        with:
          name: python-test-results-${{ matrix.os }}
          path: python-test-results.xml
          if-no-files-found: ignore

  ui:
    name: ui
    runs-on: ubuntu-latest
    timeout-minutes: 20
    defaults:
      run:
        working-directory: src/ui
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: ${{ env.NODE_VERSION }}
          cache: npm
          cache-dependency-path: src/ui/package-lock.json
      - run: npm ci
      - run: npm run lint
      - run: npm run typecheck
      - run: npm run gen:check
      - run: npm run test:unit
      - run: npm run test:contract
      - run: npm run build
      - run: npm run test:e2e

  e2e:
    name: e2e-fake-llm
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
        with:
          python-version: ${{ env.PYTHON_VERSION }}
          enable-cache: true
      - run: uv sync --frozen
      - run: uv run pytest -m e2e --junitxml=e2e-test-results.xml
      - uses: actions/upload-artifact@v4
        if: failure()
        with:
          name: e2e-results
          path: e2e-test-results.xml
          if-no-files-found: ignore
```

- `python` job 的 Windows 矩阵是硬要求：D-013 / D-022 的 job object、进程树、路径长度只能在这里验证。
- `ui` job 在 `npm run build` 之后跑 `test:e2e`，页面服务对 `tests/fixtures/runs/minimal/` 起临时端口，不访问网络。
- `e2e` job 不安装 Node、不读 secrets；`FakeProvider` 命中失败即测试失败，不做默认回退。
- 三个 job 全绿才算 PR 可合并；任一失败阻断。CI 不做自动 merge（D-082）。

### 4.1 本地等价命令

本地不另写 CI 脚本，直接执行 §3.4 的命令；与 workflow 的对应关系如下：

| CI 步骤 | 本地命令 |
|---|---|
| `ruff check` / `ruff format --check` | `uv run ruff check .`、`uv run ruff format --check .` |
| `mypy` | `uv run mypy src/se` |
| schema 检查 | `uv run python scripts/gen_schemas.py --check` |
| Python 单测 + 契约测 | `uv run pytest -m "unit or contract"` |
| Python e2e | `uv run pytest -m e2e` |
| UI lint / type / 生成 | `npm --prefix src/ui run lint`、`typecheck`、`gen:check` |
| UI 单测 / 契约测 / 构建 / e2e | `npm --prefix src/ui run test:unit`、`test:contract`、`build`、`test:e2e` |
