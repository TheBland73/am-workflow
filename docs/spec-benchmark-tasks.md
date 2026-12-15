# spec · 基准任务库与适配器（Benchmark Tasks）

> 状态：定稿（2026-12-15）｜ 依据：`DECISIONS.md` D-002 / D-012 / D-015 / D-016 / D-105 / D-106
> 上游：[spec-scope.md](spec-scope.md)、[spec-runtime.md](spec-runtime.md)、[spec-infra.md](spec-infra.md)
> 术语以 [glossary.md](glossary.md) 为准：基准任务 G-82、基准任务库 G-83、基准适配器 G-84、数据污染风险 G-85、探针 G-03、被试 G-17。

## 1. 定位与边界（与 v1 验收样本的区别）

| 维度 | v1 验收样本（教务管理系统） | 基准任务库（`benchmarks/internal/`） |
|---|---|---|
| 依据 | D-002 / D-003（端到端构建可运行中型项目） | D-105 / D-106（v1 后的能力基线与多场景度量数据集） |
| 输入形态 | 一句话 `idea` 从零启动 | 版本化任务清单：含 `initial_repo`、`idea`、环境/网络约束与确定性 `probe` |
| 涵盖范围 | 单一中型业务系统样本 | 覆盖 CLI、Web/API、bugfix、feature、重构、测试补全等独立小中型任务 |
| 物理位置 | 运行时在 `runs/<run-id>/project/` 生成 | 仓库根 `benchmarks/internal/<task-id>/`，与验收样本及 `tests/fixtures/` 物理隔离 |
| 读写规则 | 每次 run 新建独立 `project/` 并封存 | 任务源严格只读；初始化只复制到临时或 run 隔离工作区，永不原地修改 |

## 2. 版本化任务 Schema（`benchmark-task.v1`）

每份任务定义（`task.yaml` 或适配器产出的规范字典）必须通过 `se.benchmark` 的严格校验（未知字段、类型不符、枚举越界或越权路径一律拒绝）。

| 字段 | 类型 | 必填 | 规则 / 枚举 |
|---|---|---|---|
| `schema_version` | string | 是 | 固定 `"1.0"` |
| `id` | string | 是 | `^[a-z][a-z0-9-]*$`；目录加载时必须等于目录名 |
| `version` | string | 是 | 非空语义版本或修订标识（如 `"1.0.0"`） |
| `title` | string | 是 | 非空简短标题 |
| `idea` | string | 是 | 非空任务想法 / 需求描述，直接兼容 `se run --idea` |
| `source` | object | 是 | `{kind: "internal"\|"external", origin, verified: bool, url?, revision?}` |
| `license` | string | 是 | 非空 SPDX 标识或 `"UNKNOWN"`（外部任务需如实记录） |
| `contamination_risk` | object | 是 | `{level: "none"\|"low"\|"medium"\|"high"\|"unknown"\|"contaminated", reason, checked_at?}` |
| `availability` | string | 是 | `active` / `unavailable` / `contaminated` / `deprecated` |
| `status_reason` | string | 条件 | `availability != "active"` 时必填且非空 |
| `initial_repo` | object | 是 | `{kind: "directory"\|"inline"\|"empty"\|"external", path?, files?, init_git: bool, base_branch: "main"}` |
| `environment` | object | 是 | `{python?, os?: string[], tools?: string[], packages?: string[]}` |
| `network` | object | 是 | `{allow_network: bool, dependency_policy: "offline"\|"preinstalled"\|"restricted", notes?}` |
| `probe` | object | 是 | `{probe_cmd, deploy_cmd?, assets_dir?, timeout_s: number, expected_exit_code: int}` |
| `difficulty` | string | 是 | `easy` / `medium` / `hard` |
| `domain` | string | 是 | 非空领域标识（如 `cli` / `web-api` / `data-processing` / `testing`） |
| `tags` | string[] | 是 | 非空类型标签数组（如 `["cli", "bugfix"]`） |
| `adapter` | string | 否 | 默认 `"internal"`；外部数据集填写对应适配器名 |
| `metadata` | object | 否 | 适配器扩展元数据映射（核心校验只检查其为映射，不解析外部私有字段） |

### 2.1 来源不可核验与污染校验规则

- 当 `source.verified == false` 时，`contamination_risk.level` **禁止**填写 `"none"`，必须显式标为 `"unknown"`、`"medium"`、`"high"` 或 `"contaminated"`。
- 当 `availability == "contaminated"` 时，`contamination_risk.level` 必须为 `"contaminated"`。
- `initial_repo.path`、`initial_repo.files` 的键以及 `probe.assets_dir` 均禁止绝对路径、`..` 越界路径与 `.git` 目录写入。
- 任务快照（`snapshot_task`）对规范化任务定义及 `initial_repo` / `probe.assets_dir` 全部文件按相对路径排序计算 `SHA-256`，产出确定性 `content_hash`，用于版本对比与源目录篡改检测。

## 3. 内部基准任务库与干净环境隔离规则

内部任务库固定位于 `benchmarks/internal/`，每题一个目录：

```text
benchmarks/internal/<task-id>/
  task.yaml          # 版本化任务清单
  initial_repo/      # 只读初始项目文件
  probe/             # 只读评分脚本（如 grade.py）
```

当前内置任务覆盖 CLI、Web/API、bugfix、feature 新增、重构与测试补全六类场景（全部仅依赖 Python 3.13 标准库与 `git`，`network.allow_network = false`）：

| 任务 ID | 领域 | 标签 | 难度 | 评分探针验收要点 |
|---|---|---|---|---|
| `cli-log-filter-bugfix` | `cli` | `cli`, `bugfix` | `easy` | 大小写不敏感 level、`--since` 边界、`--since` 非法时间退出码 `2` |
| `cli-kv-export-feature` | `cli` | `cli`, `feature` | `medium` | 新增 `export --format json\|env` 与 `--prefix` 确定性排序输出 |
| `web-api-bookmarks-feature` | `web-api` | `web-api`, `feature` | `medium` | `DELETE /bookmarks/<id>`、`?tag=` 过滤、`url` 校验返回 `400` |
| `web-api-rate-limit-bugfix` | `web-api` | `web-api`, `bugfix` | `medium` | 滑窗过期清理、边界阈值、`429` + `Retry-After` 响应头 |
| `refactor-csv-normalizer` | `data-processing` | `refactor`, `library` | `medium` | 抽取共享规范化函数消除重复、保持既有行为且通过 AST 结构探针 |
| `test-backfill-pricing` | `testing` | `test-backfill`, `testing` | `easy` | 补全单测：通过原实现且拦截 `probe` 注入的 3 个缺陷变异体 |

### 3.1 隔离、运行与清理约定

1. **只读复制**：`prepare_task(task, dest_dir)` 将 `initial_repo` 复制到调用方指定的工作区目录（如临时目录或 `runs/<run-id>/project/`）；若 `init_git=true`，在目标目录初始化独立 `git` 仓库并创建 `main` 初始提交（遵循 D-016，不依赖宿主全局 git 用户配置，不碰开发层主仓库）。
2. **禁止污染任务源**：`score_task(task, workspace_dir)` 在 `workspace_dir` 执行 `probe` 命令，向子进程注入 `PYTHONDONTWRITEBYTECODE=1`（防止在 `probe/` 生成 `__pycache__`）并以只读临时副本或只读参数访问评分脚本；若 `workspace_dir` 为仓库内 `runs/<run-id>/`，遵循 D-015 / `se gc` 清理边界，工作区生命周期由调用方或 `TemporaryDirectory` 负责。
3. **默认拦截不可用/已污染任务**：`availability` 为 `unavailable` 或 `contaminated` 时，`prepare_task` 与 `score_task` 默认拒绝执行（抛出错误），除非显式传入审计开关 `allow_inactive=True`。

## 4. 外部评测套件评估与独立 Adapter 设计

### 4.1 外部套件接入评估（重点：SWE-bench Verified）

| 评估维度 | SWE-bench Verified（500 题） | HumanEval / MBPP（对照参考） | 接入结论 |
|---|---|---|---|
| **许可证** | 题目元数据集为 MIT；但底层 12 个开源 Python 仓库各有独立许可证（BSD-3-Clause、MIT、PSF、Apache-2.0 等） | HumanEval（MIT）；MBPP（CC-BY-4.0） | Adapter 必须逐题保留 `source` 与原仓库 `license`，禁止默认统一标成单一许可证 |
| **联网限制** | 评测期应禁网（`allow_network: false`）；但镜像/环境构建期往往依赖拉取历史 Python/Conda 包或 Docker 镜像 | 纯本地标准库即可运行，可完全离线 | 运行期保持 `allow_network: false`；`dependency_policy` 标为 `"preinstalled"`（需预先落盘镜像/环境） |
| **环境预装与平台** | 强依赖 Linux Docker 容器 + 历史 Conda/Python/C 扩展环境（例如旧版 Django/SymPy/Matplotlib），Windows 原生无容器无法直接执行 | 仅需 Python 解释器 | 通过外部 Docker/worker adapter 执行；内部核心不绑定 Docker 或 Conda |
| **评分脚本** | 官方 `swebench` harness：回滚测试改动、注入 `test_patch`，统计 `FAIL_TO_PASS` 与 `PASS_TO_PASS` | 单函数断言脚本 | 评分通过 `BenchmarkAdapter.score()` 委托外部 harness，核心只消费退出码与结构化 `ScoreResult` |
| **数据污染风险** | **高（`high`）**：题目源于 2023 年前公开 GitHub PR；此外工作区初始化必须裁掉未来提交历史，避免 `git log` 泄漏答案 | **极高（`high`）**：广泛进入各类公开预训练语料 | 统一在 `contamination_risk.level` 标 `"high"`；HumanEval/MBPP 仅作单函数辅助对照，不作为 SE 多智能体主评测 |

### 4.2 独立 Adapter 架构（`BenchmarkAdapter`）

核心模块 `src/se/benchmark/` **禁止出现任何具体外部套件名称的硬编码分支**（D-105）。接入方式统一为实现 `BenchmarkAdapter` 协议并向 `AdapterRegistry` 注册：

1. `name: str`：适配器标识（默认仅内置 `"internal"`）。
2. `list_tasks(*, include_inactive: bool = False) -> tuple[BenchmarkTask, ...]`：加载并校验任务列表，返回标准 `BenchmarkTask`。
3. `load_task(task_id: str) -> BenchmarkTask`：读取并校验单个任务。
4. `prepare_workspace(task: BenchmarkTask, dest_dir: Path, ...) -> PreparedTask`：将外部快照（如本地缓存仓库 commit、tarball 或 Docker 上下文）隔离初始化到 `dest_dir`。
5. `score(task: BenchmarkTask, workspace_dir: Path, ...) -> ScoreResult`：运行评分命令或委托外部评测脚本，返回统一 `ScoreResult`。

> 示例接入流程：外部套件（如将外部 JSONL 元数据映射为 `BenchmarkTask`）只需在独立扩展模块中把每条外部记录映射为 `BenchmarkTask`（填入 `source.origin`、`source.revision`、`source.verified`、`license`、`contamination_risk`、`network`、`probe` 与 `metadata`），并调用 `AdapterRegistry.register(...)` 注册即可，无需修改 `src/se/benchmark/` 或 `Orchestrator`。

## 5. 任务维护、新增与污染/不可用治理

### 5.1 新增与维护内部任务

1. 在 `benchmarks/internal/<new-task-id>/` 下创建 `task.yaml`、`initial_repo/` 与 `probe/grade.py`。
2. 确保 `task.yaml` 满足 §2 全部必填字段，设置 `schema_version: "1.0"`、`version: "1.0.0"`、`availability: "active"`、`source: {kind: "internal", origin: "se-benchmark-internal", verified: true}`、`network.allow_network: false`。
3. 运行门禁校验与双态验证：
   - `uv run se benchmark validate <new-task-id>`：确认 schema 校验通过。
   - 初始化到临时目录后执行 `uv run se benchmark score <new-task-id> --workspace <tmp>`：未修复初始仓库必须失败（非 0），应用参考修改后必须通过（退出码 0）。
   - 执行 `uv run se benchmark snapshot <new-task-id>` 记录初始 `content_hash`。
4. 修改任务定义或初始仓库/探针内容后，必须递增 `version` 并重新校验快照。

### 5.2 标记不可用、来源不可核验或已污染任务

- **禁止静默删号**：已发布或进入历史评测记录的任务 ID 不得直接从清单语义中“静默换壳”，应原地更新状态并保留追溯字段。
- **标记不可用**：将 `availability` 改为 `"unavailable"`（或不再推荐时改为 `"deprecated"`），并在 `status_reason` 写明原因（如缺失依赖、平台限制、探针缺陷）。默认加载与运行会自动跳过或拦截该任务。
- **标记已污染**：将 `availability` 改为 `"contaminated"`，同时将 `contamination_risk.level` 设为 `"contaminated"`、`contamination_risk.reason` 写明泄漏证据与时间，并在 `status_reason` 说明不可用于主评分。
- **标记不可验证来源**：将 `source.verified` 设为 `false`，`contamination_risk.level` 设为 `"unknown"`（禁止标 `"none"`），`license` 若无法确认需标 `"UNKNOWN"`。
