# Issue #159 设计方案与 ADR：CI 自动合并与持续交付流水线

> 状态：设计定稿（2026-12-30 按主线基线与当前决策/术语账本重编号）｜ 对应议题：[TheBland73/se-workflow#159](https://github.com/TheBland73/se-workflow/issues/159)
> 依据决策：[DECISIONS.md](DECISIONS.md) `D-120` ~ `D-126`（衔接 `D-078` / `D-079` / `D-080` / `D-082` / `D-086` / `D-094` ~ `D-098` / `D-102`）
> 术语依据：[glossary.md](glossary.md) `G-114` ~ `G-119`（严格区分开发层 `G-19` 与运行层 `G-20`）
> 范围声明：本文件为响应 `needs-adr` 的架构设计与拆票规划，**不包含**生产代码与 `.github/workflows/*.yml` 实现改动；下列工作包均为待立项设计。原提案与主线冲突的决策号、术语号及工单号均已重编/退役，本文件只引用当前有效编号与稳定工作包 slug。

---

## 1. 背景、基线现状与目标

### 1.1 v1 约定与当前主线基线
- `D-079` 与 [spec-infra.md](spec-infra.md) §4 定义了开发层 CI 工作流 `.github/workflows/ci.yml`，只执行构建、静态检查、测试与门禁，不做自动合并（`D-082`）。
- 截至集成基线（`main` @ `1dd9b9b`），仓库已经具备初版 CI，ADR 不再把“仓库完全没有工作流”当作事实：
  1. `.github/workflows/ci.yml` 已定义 `python` 矩阵（`ubuntu-latest`、`windows-latest`，任务名为 `python-<os>`）、`ui` 与 `e2e-fake-llm` 三个 job；顶层已限制 `permissions: contents: read`；执行 `uv sync --locked`、ruff、mypy、完整 `pytest`、前端构建与 `vitest`、离线 e2e；
  2. 仍需补强：`actions/checkout@v4`、`astral-sh/setup-uv@v5`、`actions/setup-node@v4` 使用可变 tag 而非完整 commit SHA；尚无显式 `doc-check` job；尚无平台无关的合并策略/审计核心与自动合并、发布工作流；
  3. `src/ui/package.json`（版本 `0.1.0`）已声明 `build`、`serve`、`test`、`preview:foundation`、`preview:shell`，尚无独立 `lint`、`typecheck` 脚本，后续如需新增必须单独验收；
  4. 本地开发层依赖 `uv run`、`npm --prefix src/ui run build/test`、`tools/doc_check.py` 与 `tools/verify/ticket_*.py`（`D-095`、`D-098`）。

### 1.2 设计目标与核心红线
在门禁与审查可信的前提下，为后续演进提供**可选、可完全关闭、可审计、可回滚**的自动合并与持续交付流水线设计：
1. **默认关闭、兼容 v1**：`cd_automation_enabled`（`G-114`）默认 `false`；关闭时保持 `D-082` 人工 squash merge 与本地 `tools/verify/` 验证流程不变（`D-120`）。
2. **核心与平台解耦**：准入判定（`merge_policy`、`G-115`）与发布校验逻辑落在纯 Python 域包中，输入输出为中立 JSON 契约，GitHub Actions 仅作薄适配层（`D-121`）。
3. **两层物理隔离**：开发层 PR 合并（`squash`）与版本发布（`release_pipeline`、`G-118`）绝不复用运行层 `--no-ff`（`D-020`）、`ChangelogWriter`（`G-63`）或改写 `runs/<run-id>/` 已封存产物（`D-086`、`D-124`）。
4. **分阶段渐进与最小权限**：按 `Phase 0 → Phase 1 → Phase 2 → Phase 3` 逐步放权（`D-122`），严禁 `pull_request_target` 检出不可信代码、静态长效密钥进 PR CI 或 `--admin`/`--force` 绕过门禁（`D-125`）。

---

## 2. 架构总览与平台无关边界

### 2.1 分层架构

```text
+-------------------------------------------------------------------+
| 平台事件层（GitHub Actions 薄适配层 / 未来其他 CI 平台适配）         |
|  - ci.yml (pull_request / push main, contents: read, SHA 锁定 Actions) |
|  - gate-report.yml (workflow_run, pull-requests: write, 不跑 PR 代码) |
|  - auto-merge.yml (workflow_run / reviewed, 受总开关门控, squash)   |
|  - release.yml (tag / workflow_dispatch, Environment 审批 + OIDC)   |
+---------------------------------+---------------------------------+
                                  | 传入中立 JSON 上下文（Checks/PR/Diff/Config）
                                  v
+-------------------------------------------------------------------+
| 平台无关核心域包（未来落在 src/se/delivery/，遵循 D-080 窄公开入口）   |
|  - PolicyEvaluator: 评估 merge_policy（草稿/冲突/矩阵/审查/CODEOWNERS）|
|  - GateReportFormatter: 生成幂等 PR 状态评论 Markdown 与阻塞清单     |
|  - MergeExecutor: squash 合并执行适配、失败分类与 revert 回滚规划     |
|  - ReleasePlanner: 校验 SemVer 同步、生成开发层发布 changelog 与校验清单 |
|  - AuditRecorder: 产出结构化审计事件 JSON（不接触运行层 state.json）  |
+-------------------------------------------------------------------+
```

### 2.2 平台差异与跨运行环境抽象
为遵守 Issue #159「多运行环境与平台差异（暂不绑定单一平台）」要求：
- **核心策略输入契约**：平台适配器先把平台原生上下文归一化为平台无关 JSON：
  - `pr`: `{number, is_draft, base_ref, head_sha, mergeable_state, labels, changed_files}`
  - `checks`: `[{name, os, status, conclusion, head_sha}]`
  - `reviews`: `{approvals, changes_requested, codeowners_satisfied}`
  - `branch_protection`: `{required_checks, require_up_to_date, allow_admin_bypass}`
  - `config`: `{cd_automation_enabled, phase1_comment_enabled, phase2_auto_merge_enabled, phase3_release_enabled, merge_strategy}`
- **多环境矩阵门禁**：`D-079` 强制要求 Python 门禁覆盖 `ubuntu-latest` 与 `windows-latest`（覆盖 Windows job object、进程树、CRLF 与路径长度）；策略引擎必须把平台矩阵名（`python-ubuntu-latest`、`python-windows-latest`、`ui`、`e2e-fake-llm`、`doc-check`）作为独立必需检查项逐一核对，任一平台缺失或失败即整体拒绝合并（`D-121`）。

---

## 3. 详细设计与四阶段路线（`D-122`）

### 3.1 Phase 0：v1 基线门禁补强（工作包 `ci-baseline-workflow`）
- 在现有 `.github/workflows/ci.yml` 上补强，而不是重复新建第二套流水线：
  - 保留 `python` 矩阵的 `ubuntu-latest` / `windows-latest`、`ui` 与 `e2e-fake-llm`，补上显式 `doc-check` 门禁并确保各 job 名称与策略引擎的稳定检查名一致；
  - 对齐 `D-095`：完整 `pytest` 前先构建 UI；Python 依赖使用锁文件安装（现有 `uv sync --locked`），前端继续 `npm ci`；
  - 顶层权限严格锁定 `permissions: contents: read`；所有第三方 Action 固定到完整 40 位 commit SHA，并附版本注释。
- 本工作包只处理 CI 基线，不启用评论、自动合并或发布写权限。

### 3.2 Phase 1：只读状态评估与 PR 评论（`read_only_gate_report`，`G-116`）
对应工作包 `merge-policy-engine`（纯核心）与 `pr-readonly-gate-report`（CLI 与工作流集成）。
- **触发边界与安全隔离**：
  - `ci.yml` 在 `pull_request` 上以只读权限运行，并把结构化门禁摘要（JSON）上传为 workflow artifact；摘要只作为不可信数据处理，不执行其中任何内容；
  - 独立报告工作流由 `workflow_run`（`workflows: ["ci"]`, `types: [completed]`）触发，显式检出默认分支可信代码并校验事件来源，仅读取门禁摘要 artifact 与 GitHub API 中的 PR 状态（Draft、冲突、Review、CODEOWNERS），调用纯 Python `PolicyEvaluator` 与 `GateReportFormatter`，对 PR 发表或幂等更新**唯一一条**带标记注释（如 `<!-- se-gate-report -->`）的状态报告。
- **报告内容**：
  - 自动化开关状态（当前 `cd_automation_enabled` 为 `false` 时明确标注「仅只读报告，保持人工 squash merge」）；
  - 逐项门禁结果（Ubuntu / Windows / UI / e2e / `doc-check`）；
  - `merge_policy` 检查表（Draft 状态、冲突/过期状态、批准数、CODEOWNERS 命中情况、本地工单约束核验如是否改动 `PROGRESS.md`/`DEVLOG.md`）；
  - 阻塞原因与下一步操作指引。
- **写入约束**：Phase 1 对任何 git 分支、tag、合并队列**零写操作**；`phase1_comment_enabled` 关闭时连评论也不写。

### 3.3 Phase 2：受控自动合并（`controlled_auto_merge`，`G-117`，工作包 `controlled-auto-merge`）
- **双开关 + 策略门控**：必须同时满足以下全部条件才会调用合并 API：
  1. 仓库级总开关 `cd_automation_enabled == true` 且阶段开关 `phase2_auto_merge_enabled == true`；
  2. PR 必须带显式 opt-in 标签（如 `auto-merge`）且至少 1 位维护者 Approve；无人值守仅指满足这些前置并经人工批准后由流水线执行合并，不提供跳过人工批准、必需检查或 CODEOWNERS 的通道；任何放宽须另立 ADR；
  3. `PolicyEvaluator` 返回 `eligible == true`（非草稿、无冲突、head SHA 与全部检查匹配、`ubuntu-latest` + `windows-latest` 全绿、无 `CHANGES_REQUESTED`、CODEOWNERS 满足、保护分支就绪）。
- **合并策略**：固定采用 `squash`（延续 `D-082` 开发层单提交可读历史；与运行层 `D-020` 的 `--no-ff` 分层互不干扰）。严禁 `--admin` 绕过门禁、严禁 `--force` 强推。
- **失败场景、反馈与回滚矩阵（`D-123`）**：

| 异常场景 | 判定信号 | 流水线动作与用户反馈 | 回滚 / 恢复路径 |
|---|---|---|---|
| **门禁红灯或检查缺失/过期** | 必需 check 非 `success` 或关联旧 SHA | 立即拒绝合并；更新 PR 状态评论标明失败 job、平台与日志链接 | 修复提交并重推 PR 分支，CI 重新变绿后重新评估 |
| **合并冲突 / 分支过期** | `mergeable_state` 为 `dirty`/`behind` 或 merge API 报冲突 | 不自动解冲突、不自动强推；撤回 opt-in 自动合并标签，PR 评论提示冲突文件与本地 `git fetch && git rebase origin/main` 步骤 | 由作者本地解决冲突并重推，触发新一轮完整 CI |
| **权限不足 / 保护分支拒收** | HTTP `403` / 缺 CODEOWNERS / 审查阈值不足 | 中止合并并记录结构化错误码 `PERMISSION_DENIED` / `APPROVAL_REQUIRED`；PR 评论明确指出缺少哪位 CODEOWNER 或分支保护规则 | 补充对应 Reviewer 审批或由仓库管理员人工 squash merge |
| **合入 `main` 后集成回归** | `push` 到 `main` 的 `ci.yml` 失败 | 自动创建带故障提交 SHA 与失败 job 摘要的告警 Issue，并自动准备（或提示一键创建）一条 `git revert <squash-sha>` 回滚 PR | 合并回滚 PR 恢复 `main` 绿灯，禁止 `git reset` / 强推 |

### 3.4 Phase 3：受控持续交付与发布流水线（`release_pipeline`，`G-118`，工作包 `release-pipeline-oidc`）
- **开关与审批门**：
  - 必须同时满足 `cd_automation_enabled == true` 且 `phase3_release_enabled == true`；
  - Phase 3 固定采用单轨审批：可通过 `workflow_dispatch` 或受保护 `main` 上的规范 `vX.Y.Z` tag 发起，但都必须前置全部 `main` CI 门禁全绿，并由 GitHub Protected Environment（`release`）指定 Reviewer 人工点击 Approve 后，才进入构建、OIDC 签发与发布；批准后的同一任务可无人值守执行。v1 不提供免人工审批的自动发布路径，后续若引入须另立 ADR 明确保护边界。
- **版本号与开发层 Changelog（`D-124`）**：
  - 严格区分两层产物：
    - 开发层发布说明基于 `main` 上已合入 PR 标题/标签与 `DEVLOG.md` 生成 GitHub Release Notes；校验 `pyproject.toml`（当前 `0.1.0`）与 `src/ui/package.json`（当前 `0.1.0`）的 SemVer 版本号一致且与 tag 对齐；
    - 运行层 `src/se/changelog/__init__.py`（`ChangelogWriter`，`G-63`）与 `runs/<run-id>/artifacts/CHANGELOG.md` 保持只服务被试项目运行期交付，绝不被开发层发布脚本复用或覆盖。
- **构建产物、证明与发布回滚**：
  - 构建 Python wheel/sdist（`uv build`）与 UI 构建产物校验，生成 `SHA256SUMS.txt`，并由 OIDC 短时凭据驱动的构建溯源证明（`oidc_provenance`，`G-119`）绑定仓库、提交与产物摘要；
  - 发布失败或发布后发现致命回归时，保持已发布 tag 不可篡改，按「标记 GitHub Release 为 pre-release/yank + 发补丁回滚版本 `vX.Y.(Z+1)` + 创建 revert PR」执行前向回滚，不删除或强推历史 tag。

---

## 4. 安全、权限、供应链与本地衔接

### 4.1 权限矩阵与威胁防护（`D-125`）

| 工作流 | 触发事件 | 最高 `permissions` | 密钥 / 凭据策略 | 防越权约束 |
|---|---|---|---|---|
| `ci.yml` | `pull_request`、`push` (`main`) | `contents: read` | 零 Secrets；不注入模型 API Key（`D-078`） | Fork PR 只读执行，不可写仓库、不可发评论 |
| `gate-report.yml` | `workflow_run`（`ci` 完成后） | `contents: read`、`pull-requests: write`、`checks: read` | 仅默认短时 `GITHUB_TOKEN` | 不检出 PR 头分支代码；只读可信默认分支脚本，artifact JSON 按不可信数据解析 |
| `auto-merge.yml` | `workflow_run` / `pull_request_review` | `contents: write`、`pull-requests: write`、`issues: write`、`checks: read` | 仅受保护 `GITHUB_TOKEN`（若保护分支拒绝则配合 GitHub App 最小权限） | 不检出 PR 头分支代码；禁止 `--admin` / `--force`；总开关或阶段开关为 `false` 时直接退出 |
| `release.yml` | 规范 tag / `workflow_dispatch` | `contents: write`、`id-token: write`、`attestations: write` | 仅 OIDC 短时凭据，禁止静态 PAT；受 `release` Environment 人工审批保护 | 只从受保护 `main` 提交发布；禁止非主分支发布；不使用可变 Action tag |

### 4.2 供应链与审计要求
1. **Action 钉死 SHA**：所有 `uses:` 必须固定为完整 40 位 commit SHA 并附版本注释。
2. **依赖锁定**：Python 必须校验 `uv.lock`（`uv sync --locked`），前端必须执行 `npm ci` 校验 `src/ui/package-lock.json`（`#9`）。
3. **审计记录与测试**：每次策略评估、自动合并、拒绝/回滚与发布均产出结构化 JSON 审计记录（包含 `pr_number`、`head_sha`、`policy_version`、`decision`、`reason_codes`、`actor`/`workflow_run_id`、`timestamp`），并由离线单元测试与 `tools/verify/ticket_*.py`（`D-098`）覆盖红灯拒合、冲突、权限不足与开关关闭路径。

### 4.3 与本地工单流、`tools/verify/`、封存 run 的衔接
- **本地工单流**：继续保持一工单一分支 `feat/<no>-<slug>`（`G-73`）、`BACKLOG.json`、`PROGRESS.md`、`DEVLOG.md` 与 `CLAUDE.md` 铁律。Phase 1 只读评估可附加检查 PR 是否同步更新了 `PROGRESS.md`/`DEVLOG.md` 与 `tools/doc_check.py`。
- **与 `tools/verify/`**：当前 `ci.yml` 只运行静态检查、构建、全量 `pytest`（不含 `live` marker，`D-078`）与 UI 测试，**尚未运行** `tools/verify/ticket_*.py`，不把本地验收写成既有 CI 能力。`ci-baseline-workflow` 负责逐项识别可在 CI 离线、只读、无真实模型密钥条件下执行的脚本，把确定性的可运行清单与统一调用方式接入 Phase 0 门禁；需要本机可变运行目录或交互环境的脚本仍只作本地工单验收。纳入清单的脚本需以 `uv run python tools/verify/ticket_<新号>.py` 独立实跑通过，并由立项 `verify` 校验清单与本地命令一致。
- **与封存 run（`runs/<run-id>/`）**：`runs/` 在 `.gitignore` 中被忽略；CI/CD 对封存 run 遵循封存门（`G-69`、`D-086`）：若验证工具需要读取固定测试夹具（如 `tests/fixtures/`）或检查 `manifest.sealed_at`，一律只读，绝不解封、续写或清理旧 run。

---

## 5. 拆票规划（6 个独立工作包，遵循 `D-094` / `D-096` / `D-098` / `D-102` / `D-126`）

待立项时按以下 slug 重新分配真实工单号；每个工作包独立验收、独立回滚，每张 `src/` `.py` 改动 ≤5 个文件、净增 ≤500 行（数据文件与测试不计入代码回滚范围）。本 ADR 不提前向活跃 `BACKLOG.json` 导入 `future` 工单。

| 工作包 slug | 阶段 | 依赖工作包 | 预估 `src/` 规模 | 核心范围与边界 | 独立 `verify` 入口（`D-098`） |
|---|---|---|---|---|---|
| `ci-baseline-workflow` | Phase 0 | 无 | 0 个 `.py`（YAML + `package.json`/门禁脚本对齐） | 补强现有 `.github/workflows/ci.yml`：Ubuntu+Windows Python、UI、e2e-fake-llm、显式 `doc-check`，Action SHA 锁定，`contents: read`，对齐 `D-095` 与 `spec-infra.md` §4；同时审定并接入仅离线、只读、无密钥的 `tools/verify/ticket_*.py` 子集，不纳入依赖本机可变运行状态的脚本 | 立项后的 `tools/verify/ticket_<新号>.py`：离线校验 workflow YAML 结构/权限/SHA 锁定/矩阵/UI 先构建/verify 子集，并逐一以 `uv run python tools/verify/ticket_<已有号>.py` 执行本地等价门禁命令 |
| `merge-policy-engine` | Phase 1 核心 | `ci-baseline-workflow` | 3 个 `.py`（约 260 行） | 新增 `src/se/delivery/`（窄根公开入口 + 内部 policy/report 模块），实现默认关闭总开关、平台无关 `merge_policy` 判定表与 PR 评论渲染；不直接写 GitHub API | 立项后的独立 `verify`：只经包根公开入口覆盖草稿、冲突、Ubuntu/Windows 红灯、CODEOWNERS 缺失、总开关关闭等场景 |
| `pr-readonly-gate-report` | Phase 1 集成 | `merge-policy-engine` | 2 个 `.py`（约 160 行） | 在 `src/se/cli/` 增加只读评估子命令 + `gate-report.yml`（`workflow_run` 隔离、仅评论、零写分支），显式读取可信默认分支与有限权限 | 立项后的独立 `verify`：用样本 PR/checks JSON + workflow 安全断言验证只读报告输出与开关关闭 noop 行为 |
| `controlled-auto-merge` | Phase 2 | `pr-readonly-gate-report` | 3 个 `.py`（约 280 行） | 在 `src/se/delivery/` 扩展 `squash` 合并执行适配器、冲突/红灯/403 结构化反馈与 `main` 回归 `revert` PR 规划 + `auto-merge.yml` | 立项后的独立 `verify`：用假 GitHub API 离线验证受控合并、红灯阻断、冲突撤标、403 反馈与回滚 PR 生成 |
| `release-pipeline-oidc` | Phase 3 | `controlled-auto-merge` | 3 个 `.py`（约 240 行） | 在 `src/se/delivery/` 增加开发层 SemVer 一致性校验、开发层发布说明生成器 + `release.yml`（Environment 人工审批前置、批准后 OIDC/构建/发布、SHA-256、provenance） | 立项后的独立 `verify`：离线验证版本不一致拒发、无人工批准不签发 OIDC/不发布、生成开发层 Release Notes 不触碰 `runs/`、workflow 权限与 Action 固定 SHA |
| `cd-security-audit-e2e` | 安全与兼容闭环 | `release-pipeline-oidc` | 1 个 `.py`（约 120 行） | 补齐审计记录输出、权限/安全矩阵校验脚本、文档更新与全链路关闭开关回归测试 | 立项后的独立 `verify`：验证全关开关下保持 v1、拒绝 `pull_request_target`/`--admin`/`--force`、审计字段完整且 `runs/` 零写入 |

---

## 6. Issue #159 验收标准对照矩阵

| Issue #159 验收标准 | ADR 裁定 | 覆盖阶段与工作包 | 验收方式 |
|---|---|---|---|
| CI 流水线在门禁红灯时拒绝合并/发布，在满足策略时可按配置自动合并 | `D-121`、`D-122`、`D-123` | Phase 0–2（`ci-baseline-workflow` → `controlled-auto-merge`） | 策略引擎与合并执行器的独立 `verify` 覆盖离线全矩阵判定 + 假 API 端到端断言 |
| 冲突、失败检查、权限不足均有明确反馈和回滚路径 | `D-123` | Phase 1–3（`pr-readonly-gate-report` → `release-pipeline-oidc`） | 合并/发布工作包的独立 `verify` 验证失败分类评论、撤标与 `git revert` PR 路径 |
| 密钥、权限与供应链安全有文档、测试和审计记录 | `D-124`、`D-125` | 全阶段设计 + `release-pipeline-oidc`、`cd-security-audit-e2e` | 本文 §4 + 两工作包的独立 `verify` 对权限头、OIDC、SHA Pinning、审计事件断言 |
| 可完全关闭自动化，保持 v1 手动合并与本地验证流程兼容；关键边界产出 ADR | `D-120`、`D-126` | **本设计集成（`D-120`–`D-126`）** + `cd-security-audit-e2e` | 本 PR 交付重编号后的 `D-120`–`D-126`、术语 `G-114`–`G-119` 与 6 工作包规划；闭环工作包复验关闭开关兼容 v1 |
