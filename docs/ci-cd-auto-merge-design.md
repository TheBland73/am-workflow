# Issue #159 设计方案与 ADR：CI 自动合并与持续交付流水线

> 状态：设计定稿（待 PR 审查合入，2026-12-15）｜ 对应议题：[TheBland73/am-workflow#159](https://github.com/TheBland73/am-workflow/issues/159)
> 依据决策：[DECISIONS.md](DECISIONS.md) `D-105` ~ `D-111`（衔接 `D-078` / `D-079` / `D-080` / `D-082` / `D-086` / `D-094` ~ `D-098` / `D-102`）
> 术语依据：[glossary.md](glossary.md) `G-82` ~ `G-87`（严格区分开发层 `G-19` 与运行层 `G-20`）
> 范围声明：本文件为响应 `needs-adr` 标签的架构设计与拆票文档，**不包含**生产代码与 `.github/workflows/*.yml` 实现改动。

---

## 1. 背景、基线现状与目标

### 1.1 v1 约定与当前仓库基线事实
- `D-079` 与 [spec-infra.md](spec-infra.md) §4 定义了 v1 单一 CI 工作流 `.github/workflows/ci.yml`，只执行构建、静态检查、schema 校验、全量测试与门禁，不做自动合并（`D-082`）。
- 截至当前基线（`main` @ `f6c28d1`），仓库刚完成 SE v1 基线合入，但存在以下待补齐现状：
  1. 仓库根目录尚无 `.github/workflows/ci.yml` 与 `scripts/gen_schemas.py`；
  2. `src/ui/package.json` 目前只声明了 `build` 与 `serve`，尚无 `spec-infra.md` §3.4 / §4 中列出的 `lint`、`typecheck`、`gen:check`、`test:*` 脚本；
  3. 当前全部开发层工单验证依靠本地 `uv run`、`npm --prefix src/ui run build`、`tools/doc_check.py` 与 `tools/verify/ticket_*.py`（`D-095`、`D-098`）。

### 1.2 设计目标与核心红线
在门禁与审查可信的前提下，为后续演进提供**可选、可完全关闭、可审计、可回滚**的自动合并与持续交付流水线设计：
1. **默认关闭、兼容 v1**：`cd_automation_enabled`（`G-82`）默认 `false`；关闭时 100% 保持 `D-082` 人工 squash merge 与本地 `tools/verify/` 验证流程不变（`D-105`）。
2. **核心与平台解耦**：准入判定（`merge_policy`、`G-83`）与发布校验逻辑落在纯 Python 域包中，输入输出为中立 JSON 契约，GitHub Actions 仅作薄适配层（`D-106`）。
3. **两层物理隔离**：开发层 PR 合并（`squash`）与版本发布（`release_pipeline`、`G-86`）绝不混用运行层 `--no-ff`（`D-020`）、`ChangelogWriter`（`G-63`）或改写 `runs/<run-id>/` 已封存产物（`D-086`、`D-109`）。
4. **分阶段渐进与最小权限**：按 `Phase 0 → Phase 1 → Phase 2 → Phase 3` 逐步放权（`D-107`），严禁 `pull_request_target` 检出不可信代码、静态长效密钥进 PR CI 或 `--admin`/`--force` 绕过门禁（`D-110`）。

---

## 2. 架构总览与平台无关边界

### 2.1 分层架构

```text
+-------------------------------------------------------------------+
| 平台事件层（GitHub Actions 薄适配层 / 未来其他 CI 平台适配）         |
|  - ci.yml (pull_request / push main, contents: read)               |
|  - gate-report.yml (workflow_run, pull-requests: write, 不跑 PR 代码) |
|  - auto-merge.yml (workflow_run / merge_group, 受总开关门控)        |
|  - release.yml (tag / workflow_dispatch, Environment 人工审批 + OIDC)|
+---------------------------------+---------------------------------+
                                  | 传入中立 JSON 上下文（Checks/PR/Diff/Config）
                                  v
+-------------------------------------------------------------------+
| 平台无关核心域包（未来落在 src/se/delivery/，遵循 D-080 窄公开入口）   |
|  - PolicyEvaluator: 评估 merge_policy（草稿/冲突/矩阵/审查/CODEOWNERS）|
|  - GateReportFormatter: 生成幂等 PR 状态评论 Markdown 与阻塞清单     |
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
- **多环境矩阵门禁**：`D-079` 强制要求 Python 门禁覆盖 `ubuntu-latest` 与 `windows-latest`（覆盖 Windows job object、进程树、CRLF 与路径长度）；策略引擎必须把平台矩阵名（如 `python-ubuntu-latest`、`python-windows-latest`、`ui`、`e2e-fake-llm`、`doc-check`）作为独立必需检查项逐一核对，任一平台缺失或失败即整体拒绝合并（`D-106`）。

---

## 3. 详细设计与四阶段路线（`D-107`）

### 3.1 Phase 0：v1 基线门禁补齐（工单 `#33`）
- 落地 [spec-infra.md](spec-infra.md) §4 的 `.github/workflows/ci.yml`：
  - `python` job（`matrix.os: [ubuntu-latest, windows-latest]`）：`uv sync --frozen`、`ruff check .`、`ruff format --check .`、`mypy src/se`、`tools/doc_check.py`、`pytest -m "unit or contract"`。
  - `ui` job（`ubuntu-latest`）：`npm ci`、`npm run build`（以及按基线补齐的前端静态检查/测试脚本）。
  - `e2e-fake-llm` job（`ubuntu-latest`）：先 build 前端再跑全量 `pytest -m e2e`（遵循 `D-095`、`D-078` 离线假实现，零 API Key）。
- 权限严格锁定 `permissions: contents: read`；Action 引用全部固定到完整 commit SHA。

### 3.2 Phase 1：只读状态评估与 PR 评论（`read_only_gate_report`，`G-84`，工单 `#34`、`#35`）
- **触发边界与安全隔离**：
  - `ci.yml` 在 `pull_request` 上以只读权限运行，并把结构化门禁摘要（JSON）上传为 workflow artifact。
  - 独立报告工作流由 `workflow_run`（`workflows: ["ci"]`, `types: [completed]`）触发，仅下载主分支可信代码与门禁摘要 artifact，通过 GitHub API 读取 PR 状态（Draft、冲突、Review、CODEOWNERS），调用纯 Python `PolicyEvaluator` 与 `GateReportFormatter`，对 PR 发表或幂等更新**唯一一条**带标记注释（如 `<!-- se-gate-report -->`）的状态报告。
- **报告内容**：
  - 自动化开关状态（当前 `cd_automation_enabled` 为 `false` 时明确标注「仅只读报告，保持人工 squash merge」）；
  - 逐项门禁结果（Ubuntu / Windows / UI / e2e / `doc_check.py`）；
  - `merge_policy` 检查表（Draft 状态、冲突/过期状态、批准数、CODEOWNERS 命中情况、本地工单约束核验如是否改动 `PROGRESS.md`/`DEVLOG.md`）；
  - 阻塞原因与下一步操作指引。
- **写入约束**：Phase 1 对任何 git 分支、tag、合并队列**零写操作**。

### 3.3 Phase 2：受控自动合并（`controlled_auto_merge`，`G-85`，工单 `#36`）
- **双开关 + 策略门控**：必须同时满足以下全部条件才会调用合并 API：
  1. 仓库级总开关 `cd_automation_enabled == true` 且阶段开关 `phase2_auto_merge_enabled == true`；
  2. 若配置为「半自动审批模式」，需 PR 带显式 opt-in 标签（如 `auto-merge`）且至少 1 位维护者 Approve；若后续开启「特定低风险目录无人值守模式」（如纯文档/白名单目录），仍必须经过显式策略白名单且不跳过必需检查与 CODEOWNERS；
  3. `PolicyEvaluator` 返回 `eligible == true`（非草稿、无冲突、head SHA 与全部检查匹配、`ubuntu-latest` + `windows-latest` 全绿、无 `CHANGES_REQUESTED`、CODEOWNERS 满足、保护分支就绪）。
- **合并策略**：固定采用 `squash`（延续 `D-082` 开发层单提交可读历史；与运行层 `D-020` 的 `--no-ff` 分层互不干扰）。严禁 `--admin` 绕过门禁、严禁 `--force` 强推。
- **失败场景、反馈与回滚矩阵（`D-108`）**：

| 异常场景 | 判定信号 | 流水线动作与用户反馈 | 回滚 / 恢复路径 |
|---|---|---|---|
| **门禁红灯或检查缺失/过期** | 必需 check 非 `success` 或关联旧 SHA | 立即拒绝合并；更新 PR 状态评论标明失败 job、平台与日志链接 | 修复提交并重推 PR 分支，CI 重新变绿后重新评估 |
| **合并冲突 / 分支过期** | `mergeable_state` 为 `dirty`/`behind` 或 merge API 报冲突 | 不自动解冲突、不自动强推；撤回 opt-in 自动合并标签，PR 评论提示冲突文件与本地 `git fetch && git rebase origin/main` 步骤 | 由作者本地解决冲突并重推，触发新一轮完整 CI |
| **权限不足 / 保护分支拒收** | HTTP `403` / 缺 CODEOWNERS / 审查阈值不足 | 中止合并并记录结构化错误码 `PERMISSION_DENIED` / `APPROVAL_REQUIRED`；PR 评论明确指出缺少哪位 CODEOWNER 或分支保护规则 | 补充对应 Reviewer 审批或由仓库管理员人工 squash merge |
| **合入 `main` 后集成回归** | `push` 到 `main` 的 `ci.yml` 失败 | 自动创建带故障提交 SHA 与失败 job 摘要的告警 Issue，并自动准备（或提示一键创建）一条 `git revert <squash-sha>` 回滚 PR | 合并回滚 PR 恢复 `main` 绿灯，禁止 `git reset` / 强推 |

### 3.4 Phase 3：受控持续交付与发布流水线（`release_pipeline`，`G-86`，工单 `#37`）
- **开关与审批门**：
  - 必须同时满足 `cd_automation_enabled == true` 且 `phase3_release_enabled == true`；
  - 提供两档触发/审批控制：
    1. **人工审批模式（默认推荐）**：通过 `workflow_dispatch` 或打 `vX.Y.Z` tag 触发，必须经 GitHub Protected Environment（`release`）指定 Reviewer 人工点击 Approve 后才进入构建与发布；
    2. **受控无人值守模式**：仅允许来自受保护 `main` 上受保护规则约束的签名/规范发布 tag 或显式开启的无人值守发布开关，且前置必须全部 `main` CI 门禁全绿。
- **版本号与开发层 Changelog（`D-109`）**：
  - 严格区分两层产物：
    - 开发层发布说明基于 `main` 上已合入 PR 标题/标签与 `DEVLOG.md` 生成 GitHub Release Notes；校验 `pyproject.toml`（当前 `0.1.0`）与 `src/ui/package.json`（当前 `0.1.0`）的 SemVer 版本号一致且与 tag 对齐；
    - 运行层 `src/se/changelog/__init__.py`（`ChangelogWriter`，`G-63`）与 `runs/<run-id>/artifacts/CHANGELOG.md` 保持只服务被试项目运行期交付，绝不被开发层发布脚本复用或覆盖。
- **构建产物、签名与发布回滚**：
  - 构建 Python wheel/sdist（`uv build`）与 UI 构建产物校验，生成 `SHA256SUMS.txt` 与 GitHub Artifact Attestations（`actions/attest-build-provenance`）；
  - 发布失败或发布后发现致命回归时，保持已发布 tag 不可篡改，按「标记 GitHub Release 为 pre-release/yank + 发补丁回滚版本 `vX.Y.(Z+1)` + 创建 revert PR」执行前向回滚，不删除或强推历史 tag。

---

## 4. 安全、权限、供应链与本地衔接

### 4.1 权限矩阵与威胁防护（`D-110`）

| 工作流 | 触发事件 | 最高 `permissions` | 密钥 / 凭据策略 | 防越权约束 |
|---|---|---|---|---|
| `ci.yml` | `pull_request`、`push` (`main`) | `contents: read` | 零 Secrets；不注入模型 API Key（`D-078`） | Fork PR 只读执行，不可写仓库、不可发评论 |
| `gate-report.yml` | `workflow_run`（`ci` 完成后） | `contents: read`、`pull-requests: write`、`checks: read` | 仅默认短时 `GITHUB_TOKEN` | 不检出 PR 头分支代码；只读可信 `main` 脚本与 artifact JSON |
| `auto-merge.yml` | `workflow_run` / `pull_request_review` | `contents: write`、`pull-requests: write`、`issues: write` | 仅受保护 `GITHUB_TOKEN`（若启用保护分支约束则配合 GitHub App 最小权限） | 禁止 `--admin` / `--force`；总开关或阶段开关为 `false` 时直接退出 |
| `release.yml` | `push` tag `v*` / `workflow_dispatch` | `contents: write`、`id-token: write`、`attestations: write` | **仅 OIDC 联邦短时凭据**，禁止静态 PAT；受 `release` Environment 人工审批保护 | 只从受保护 `main` 提交发布；禁止非主分支发布 |

### 4.2 供应链与审计要求
1. **Action 钉死 SHA**：所有 `uses:` 必须固定为完整 40 位 commit SHA 并附版本注释。
2. **依赖锁定**：Python 必须执行 `uv sync --frozen` 校验 `uv.lock`，前端必须执行 `npm ci` 校验 `src/ui/package-lock.json`（`#9`）。
3. **审计记录与测试**：每次策略评估、自动合并、拒绝/回滚与发布均产出结构化 JSON 审计记录（包含 `pr_number`、`head_sha`、`policy_version`、`decision`、`reason_codes`、`actor`/`workflow_run_id`、`timestamp`），并由离线单元测试与 `tools/verify/ticket_*.py`（`D-098`）覆盖红灯拒合、冲突、权限不足与开关关闭路径。

### 4.3 与本地工单流、`tools/verify/`、封存 run 的衔接
- **本地工单流**：继续保持一工单一分支 `feat/<no>-<slug>`（`G-73`）、`BACKLOG.json`、`PROGRESS.md`、`DEVLOG.md` 与 `CLAUDE.md` 铁律。Phase 1 只读评估可附加检查 PR 是否同步更新了 `PROGRESS.md`/`DEVLOG.md` 与 `tools/doc_check.py`。
- **与 `tools/verify/`**：CI 门禁运行离线可复现的 `tools/verify/ticket_*.py` 回归集与 `pytest` 全量（不含 `live` marker，`D-078`），不引入真实 LLM API 调用。
- **与封存 run（`runs/<run-id>/`）**：`runs/` 在 `.gitignore` 中被忽略；CI/CD 对封存 run 遵循封存门（`G-69`、`D-086`）：若验证工具需要读取固定测试夹具（如 `tests/fixtures/`）或检查 `manifest.sealed_at`，一律只读，绝不解封、续写或清理旧 run。

---

## 5. 拆票实施计划（`#33`–`#38`，遵循 `D-094` / `D-096` / `D-098` / `D-102`）

按 `D-111`，待本 ADR 设计 PR 审查合入 `main` 后，将以下 6 张独立工单导入 `BACKLOG.json` 按依赖顺序执行（每张 `src/` `.py` 改动 ≤5 个文件、净增 ≤500 行，测试与数据/YAML 文件不占 `src/` 行数配额）：

| 工单 | slug | 阶段 | 依赖 | 预估 `src/` 规模 | 核心范围与白名单 | 独立 `verify` 入口（`D-098`） |
|---|---|---|---|---|---|---|
| **#33** | `ci-baseline-workflow` | Phase 0 | `["32"]` | 0 `.py` 文件（YAML + 脚本/UI `package.json` 对齐） | 补齐 `.github/workflows/ci.yml`（Ubuntu+Windows Python、UI、e2e-fake-llm、`doc_check.py`），Action SHA 锁定，`contents: read`，对齐 `spec-infra.md` §4 | `tools/verify/ticket_33.py`：离线校验 workflow YAML 结构/权限/SHA 锁定并执行本地等价门禁命令 |
| **#34** | `merge-policy-engine` | Phase 1 核心 | `["33"]` | 3 个 `.py`（~260 行） | 新增 `src/se/delivery/`（`__init__.py` + `_internal/policy.py` + `_internal/report.py`），实现 `cd_automation_enabled`、`merge_policy` 纯判定表与 PR 评论渲染；更新 `docs/CONTEXT.md` | `tools/verify/ticket_34.py`：经 `se.delivery` 公开入口覆盖草稿、冲突、Ubuntu/Windows 红灯、CODEOWNERS 缺失、总开关关闭等场景 |
| **#35** | `pr-readonly-gate-report` | Phase 1 集成 | `["34"]` | 2 个 `.py`（~160 行） | 在 `src/se/cli/` 增加只读评估子命令（或独立 CLI 入口）+ 新增 `.github/workflows/gate-report.yml`（`workflow_run` 隔离、仅评论、零写分支） | `tools/verify/ticket_35.py`：用样本 PR/checks JSON + workflow 安全断言验证只读报告输出与开关关闭 noop 行为 |
| **#36** | `controlled-auto-merge` | Phase 2 | `["35"]` | 3 个 `.py`（~280 行） | 在 `src/se/delivery/` 扩展 `squash` 合并执行适配器、冲突/红灯/403 反馈与 `main` 回归 `revert` PR 规划 + `.github/workflows/auto-merge.yml` | `tools/verify/ticket_36.py`：用假 GitHub API 服务离线验证受控合并、红灯阻断、冲突撤标、403 反馈与回滚 PR 生成 |
| **#37** | `release-pipeline-oidc` | Phase 3 | `["36"]` | 3 个 `.py`（~240 行） | 在 `src/se/delivery/` 增加开发层 SemVer 一致性校验、开发层发布说明生成器 + `.github/workflows/release.yml`（Environment 人工审批 + OIDC + SHA-256 + provenance） | `tools/verify/ticket_37.py`：离线验证版本不一致拒发、生成开发层 Release Notes 不触碰 `runs/`、workflow OIDC 权限头检查 |
| **#38** | `cd-security-audit-e2e` | 安全与兼容闭环 | `["37"]` | 1 个 `.py`（~120 行） | 补齐审计记录输出、权限/安全矩阵校验脚本、文档更新与全链路关闭开关回归测试 | `tools/verify/ticket_38.py`：验证全关开关下 100% 兼容 v1、拒绝 `pull_request_target`/`--admin`/`--force`、审计日志字段完整 |

---

## 6. Issue #159 验收标准对照矩阵

| Issue #159 验收标准 | ADR 裁定 | 覆盖阶段与工单 | 验收方式 |
|---|---|---|---|
| CI 流水线在门禁红灯时拒绝合并/发布，在满足策略时可按配置自动合并 | `D-106`、`D-107`、`D-108` | Phase 0–2（`#33`–`#36`） | `ticket_34.py` / `ticket_36.py` 离线全矩阵判定 + 假 API 端到端断言 |
| 冲突、失败检查、权限不足均有明确反馈和回滚路径 | `D-108` | Phase 1–3（`#35`–`#37`） | `ticket_36.py` / `ticket_37.py` 验证失败分类评论、撤标与 `git revert` PR 路径 |
| 密钥、权限与供应链安全有文档、测试和审计记录 | `D-109`、`D-110` | 全阶段设计 + `#37`、`#38` | 本文 §4 + `ticket_37.py` / `ticket_38.py` 对权限头、OIDC、SHA Pinning、审计事件断言 |
| 可完全关闭自动化，保持 v1 手动合并与本地验证流程兼容；关键边界产出 ADR | `D-105`、`D-111` | **本设计 PR（`D-105`–`D-111`）** + `#38` | 本 PR 交付 `D-105`–`D-111`、术语 `G-82`–`G-87` 与拆票计划；`#38` 复验关闭开关兼容 v1 |
