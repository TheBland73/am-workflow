# AM-Workflow 项目地图

> 一句话定位：**AM-Workflow 是一个网页端多智能体软件研发工作流平台**——把「想法 → 讨论 → 方案 → 评审 → 需求 → 设计 → 任务 → 并行开发 → 验收 → 交付」固化成可执行的节点图（18 节点 / 8~9 阶段 / 5 道人工门），由服务端编排器推进状态，模型只是图里的一个节点。
>
> 本文件回答两件事：**每个文件夹装了什么**，以及**它在浏览器里对应哪个页面。** 最小单位是文件夹，文件只在能说明职责时点名。
>
> 读法：先看 §0 大纲定位入口，再按 §1–§9 逐层深入。若只想追一个页面是怎么被拼出来的，直接跳到 §10「页面 → 目录反向索引」和 §11「三条点击链路」。

---

## 0. 目录大纲

```
am-workflow/
├── AM-Workflow.bat / am.cmd        双击启动入口（转调 tools/am.mjs）
├── pyproject.toml                  uv workspace + ruff/mypy/importlinter + 结构阈值
├── README.md                       59KB 使用指南（网页端每个按钮的说明书）
│
├── tools/                          §1 启动器、质量门、浏览器取证、运行驱动
├── .github/                        §1 CI 七连门 + CODEOWNERS
│
├── backend/                        §2 FastAPI 服务端
│   ├── app/                        主包：6 个根模块 + 12 个子包
│   │   ├── api/                    §2.2 HTTP 层（18 个 router，4 个按域子包）
│   │   ├── engine/                 §2.3 编排内核（49 模块 + 6 子包）
│   │   ├── meeting/                §2.4 会议协议（discussion / review / confirm）
│   │   ├── conversation/           §2.5 上下文装配与压缩
│   │   ├── memory/                 §2.6 四层记忆
│   │   ├── artifacts/              §2.7 十三类工件版本链
│   │   ├── llm/                    §2.8 模型池与供应商适配
│   │   ├── toolkit/                §2.9 Agent 工具集
│   │   └── db/                     §2.10 ORM 与 30 张表
│   ├── scripts/                    §2.11 运维脚本
│   └── tests/                      §2.12 115 个测试文件
│
├── frontend/                       §3 React 网页端
│   └── src/
│       ├── api/                    §3.2 唯一 HTTP 出口 + 类型镜像
│       ├── pages/                  §3.3 13 个页面
│       ├── ui/mac/                 §3.4 设计系统与业务组件（含 graph/ 画布）
│       ├── store/                  §3.5 SSE 客户端缓冲
│       └── test/                   §3.6 测试打桩层
│
├── packages/py/                    §4 可复用纯包
│   ├── contracts/                  am_contracts：零依赖契约（文档/事件/内核/版本）
│   └── harness/                    am_harness：执行内核（legacy / langgraph 双实现）
│
├── specs/                          §5 契约快照与质量基线
├── templates/                      §6 三份流程模板 JSON（sdlc_v1 / sdlc_v1_release / group_meeting）
├── docs/                           §7 ADR / 架构 / 指南 / 重构规划
│
├── data/                           §8 运行库与密钥（不入库）
├── runs/                           §8 每次运行的落盘区（不入库）
├── logs/                           §8 九份运维日志（不入库）
├── assets/                         §8 图标与品牌图
│
├── _bak/                           §9 本机一次性归档（.gitignore）
├── _diag/                          §9 数据库取证脚本（不入库）
└── tmp_events.py 等                §9 三个一次性查询脚本
```

**一览：目录 → 启动后你能看到的什么**

| 目录 | 你在浏览器里感知到它的方式 |
|---|---|
| `tools/` | 双击 `.bat` 才有的网站；右上/右下角的进程状态；`am status` 的输出 |
| `backend/app/api/` | 所有页面的数据——每一次点击都走这里的 `/api/*` |
| `backend/app/engine/` | 点「创建运行」后进度条开始动；运行详情里节点一个个变绿 |
| `backend/app/meeting/` | `/group/:runId` 里一条条发言、决策点卡片、逐条确认清单 |
| `backend/app/conversation/` | 长对话不爆上下文；统计页的 token 与缓存命中 |
| `backend/app/memory/` | 事件流里的「写入记忆」；下一轮角色自动带上上一轮经验 |
| `backend/app/artifacts/` | 运行页「工件」面板的 v1 / v2 / v3 |
| `backend/app/llm/` | `/providers` 的供应商、模型、密钥、测试连接 |
| `backend/app/toolkit/` | 事件面板里的「调用 write_file」「工具返回（错误）」 |
| `backend/app/db/` | 列表页的排序、筛选、翻页——全部来自这 30 张表 |
| `frontend/src/pages/` | 十三个页面本身就是它 |
| `frontend/src/ui/mac/` | 侧栏、面包屑、卡片、图谱画布、聊天流——你看到的皮肤 |
| `packages/py/contracts/` | 看不见；它保证前后端字段名与事件名不走样 |
| `packages/py/harness/` | 看不见；换执行内核时门仍能挂起、重启仍能续跑 |
| `specs/` | 看不见；CI 里挡住前后端路由漂移与「删测试换绿灯」 |
| `templates/` | 新建运行时的模板下拉；`/group/new` 向导背后的阶段定义 |
| `docs/` | 看不见；但每一处「为什么这样设计」都记在这里 |
| `data/` `runs/` | `/settings` 的存储占用条与磁盘余量；组会页只显示自己那一条落盘目录 |

---

## 1. 启动与运维：`tools/`、根入口、`.github/`

### 1.1 根入口

| 路径 | 作用 | 网页端对应 |
|---|---|---|
| `AM-Workflow.bat` / `am.cmd` | 双击即起。两者都只是 `node tools/am.mjs` 的壳 | 网站本身的存在前提 |
| `pyproject.toml` | uv workspace（`packages/py/*`、`apps/*`，排除 `backend`/`frontend`）；ruff py311/行宽 100；mypy strict 只覆盖 `packages/py`；importlinter 三条契约；`[tool.amworkflow.structure]` 结构阈值（顶层目录 ≤9、单文件 ≤600 行、禁用 `common/utils/shared/misc/helpers`） | 由 `tools/structure_audit.py` 与 CI 消费，不直接出页面 |
| `README.md` | 59KB 使用指南 | 网页端每个按钮的说明书：运行页组成、人工门三动作、编排工作台五步、团队配置两个入口、断点恢复演练 |
| `LICENSE` | 许可 | — |

### 1.2 `tools/`（12 类脚本，全部面向「让网页端跑起来 / 别跑坏」）

**启动链路（readme 里的唯一入口）**

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `am.mjs`（1077 行） | 唯一启动器：挑空闲端口、注入环境变量拉起网关/后端/前端、写 `logs/run.json`、`.start.lock` 防连点、就绪判定、失败回滚写 `last-error.txt`、失败提示怎么看日志；子命令 `start/stop/restart/status/url/open/logs`。就绪后开浏览器：**默认 Chrome**（`Program Files` / `x86` / `LocalAppData` 三处找 `chrome.exe`），找不到退 Edge，再没有才交给系统默认；想换：`AM_BROWSER=edge` 或 `AM_BROWSER=default`，`--no-browser` 直接不开 | 你按下双击到看到界面的全过程；退出码 `3` = 另一启动流程正持锁 |
| `gateway.mjs` | 单端口网关：`/api` `/docs` `/redoc` `/openapi.json` → 内部 uvicorn `18099`，其余（含 Vite HMR WebSocket）→ `15173`。**对外只有 `8099`** | 浏览器地址栏里那一串 `127.0.0.1:8099`；热更新不换端口 |
| `supervisor.mjs` | 盯 `backend/app/**/*.py`，改完自动整进程重启，退避 1→15s | 改后端代码刷新页面即生效，无需手动重启 |
| `boot.html` | 未就绪时的引导页（轮询后自动 reload） | 启动瞬间那几秒看到的「正在启动」页 |
| `restart-backend.ps1` | 按端口杀后端及其父进程，再 `--reload` 重起并等 `/api/health` 20s | 后端卡死时的「重启后端」 | 

**浏览器取证（前端视觉与交互问题专用）**

| 文件 | 作用 |
|---|---|
| `cdp-shot.ps1` | headless Edge + CDP 延迟截图。解决 `--screenshot` 只抓首帧、canvas 上 `--virtual-time-budget` 不收敛的问题 |
| `cdp-eval.ps1` | 在页面里执行 JS 并回传，用来查 computed style / DOM 结构 |
| `cdp-click.ps1` | 用 CDP `Input` 发真实鼠标事件（双击画布节点卡）再截图。原生 pointer 不认合成事件，这是唯一能验「拖拽/双击」的办法 |

**质量门（CI 里各占一个 job）**

| 文件 | 作用 | 头发丝级的细节 |
|---|---|---|
| `structure_audit.py` | 目录/文件体量审计，阈值读 `pyproject.toml`；跳过 `_bak` | 超限默认 WARN，`--strict` 才失败 |
| `write_point_guard.py` | **加法写点守卫**（P0-2 / ADR-0008）：`backend/app` 里出现 `write_text`/`write_bytes`/`open(...,"w")`/`os.open(O_WRONLY)`/`shutil.copy2` 即失败 | 例外只有 `specs/write-points-allowlist.txt`（存储层探针）；接在门 A 快速集与 CI `structure` job |
| `drift_audit.py` | 18 项漂移度量 ↔ `specs/drift-baseline.json`，涨了就 exit 1 | `--write` 重写基线（只在指标真变好时）；`--markdown` 出汇报表 |
| `import_direction_guard.py` | 模块级导入方向守卫 | `TYPE_CHECKING` 与类体内导入记 WARN |
| `css_prefix_guard.py` | `frontend/src/**/*.css` 类前缀白名单（`mc-`/`gp-`…） | 跳过 `.is-*` 与 `.ant-*` |
| `test_count_guard.py` | `pytest --collect-only` 计数 ↔ `specs/test-baseline.txt` 双向比对 | 堵「删测试换绿」；当前漂移 983 vs 1053，归 Q-01 |
| `docs_check.py` | 校验 docs 里每条 `路径:行号` 真能解析到 | 文档里的引用不会烂掉 |
| `doc_drift.py` | `runs/<id>/artifacts/task.md` ↔ `tasks` 表 ↔ `plan_tasks` 三方漂移 | 只读 `mode=ro`，只报告不修 |
| `openapi_snapshot.py` | 只锁「路径 + HTTP 方法」到 `specs/openapi.json` | `--write` 出快照 / `--check` 比对 |
| `pipeline_check.py` | 轮询 `/api/group-meetings/{run_id}`，打印每段 state、节点状态、未决门数 | 命令行观察 `/group/:runId` 的同一份数据 |

**存储与运行驱动**

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `storage_check.py` | 走 `/api/storage` 端到端自检存储根/可写性/run 列表/单 run 导出 | `/settings` 那套接口的冒烟测试 |
| `storage_migrate_check.py` | 把存储根 PUT 到外部 `am-store-live` 搬迁一轮再搬回 | `/settings` 里「迁移」按钮的回归 |
| `drive_run.py` | 盯一条组会，自动批掉人工门（clarify 自动答「按假设继续」）直到 `done` | 无人值守把 `/group/:runId` 走完 |
| `dual_run.py` | 同一张图交两个内核（legacy / langgraph）跑并打印差异 | ADR-0002 换芯对账 |
| `make_run.py` / `make_short_run.py` | UTF-8 安全 POST `/api/group-meetings`（PowerShell 内联中文会变问号）/ 最短 L1 组会 | 等价于在 `/group/new` 点完成 |
| `run_report.py` / `gate_report.py` / `run_spec_dump.py` | 直连 `data/am.db` dump run 的 nodes/gates/artifacts；展开 gate payload；导出 RunSpec | 运行详情与门卡片背后的原始数据 |

### 1.3 `.github/`

| 路径 | 作用 |
|---|---|
| `CODEOWNERS` | `* @TheBland73` |
| `workflows/ci.yml` | push main / PR 触发，7 个 job：`structure`（结构审计）、`docs`（文档引用校验）、`contracts`（ruff+mypy+lint-imports+契约自检，harness 走 `--no-deps`）、`harness`（装 langgraph 跑行为用例）、`backend`（ruff+pytest）、`web`（npm ci → typecheck → test:coverage → build）、`guards`（导入方向 / OpenAPI 快照 / 用例计数 / CSS 前缀 / doc_drift 只报告） |

---

## 2. `backend/`（FastAPI 服务端）

结构上只有三层：**`api/` 收请求、`engine/` 做决定、`db/`+`storage.py`+`records.py` 负责落库落盘。** 模型调用统一从 `llm/` 出，长上下文统一从 `conversation/` 出。

### 2.1 `backend/app/` 根模块

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `main.py`（4479 行） | FastAPI 入口。`lifespan` 顺序：`ensure_dirs → init_db → seed_defaults → seed_builtin_types → orchestrator.recover`；CORS 放行 `127.0.0.1:5173`；**18 个 router 统一挂 `/api`**（providers, model_entries, agent_templates, runs, artifacts, gates, group_meetings, tasks, nodes, memories, plans, meetings, node_types, workflows, roles, team, analytics, storage_api）；`/api/health`；生产同源托管 `frontend/dist` 并做 SPA 回退（`AM_DISABLE_DIST=1` 时只当 API，根路径返回 `{ui: ...}`） | **全站外壳**。正因为有 SPA 回退，`/runs/:id`、`/group/:runId/:stage` 这类深链接刷新才不会 404 |
| `config.py` | Settings 全局：`BASE_DIR`=仓库根；`AM_DATA_DIR` 默认 `<repo>/data`；`AM_RUNS_DIR` 默认 `<repo>/runs`；`sqlite:///<data>/am.db`；`AM_CORS_ORIGINS`；`AM_NODE_CONCURRENCY=4`；`AM_NODE_TIMEOUT_S=900`；`AM_RETRY_BASE_S=3` / `AM_RETRY_MAX_S=60`；`AM_HEARTBEAT_S=15` / `AM_ATTEMPT_STALE_S=120`；`AM_RUN_BUDGET_TOKENS=1200000`；`AM_MAX_REWORK_ROUNDS=3`；`secret.key` / `AM_SECRET_KEY`；`AM_DEMO_BASE_URL`；`AM_MATERIALS_MAX_CHARS=40000` / `AM_MATERIALS_CONTEXT_TOKENS=6000` | 无独立页面，但 `/settings` 的默认值、`/plans/:id` 的预算与并发、`/runs/:id` 的超时重试都由它定 |
| `storage.py` | run 落盘根解析（读 `app_settings.storage_root`，支持 `~`/环境变量/相对仓库根，3s 缓存）、`RUN_SUBDIRS=("artifacts","records","workspace","logs")`、可写探测、容量统计、旧目录搬迁 | **`/settings` 存储目录页**：读写存储根、`/api/storage` 的占用与磁盘余量、迁移与「打开目录」 |
| `records.py` | 把发言/门账本/README 派生写入 `records/`，用 sha1 比对免重复写。**DB 仍是唯一真相** | `/settings` 的文件浏览；组会页只显示落盘目录，不再列记录文件 |

### 2.2 `backend/app/api/`（HTTP 层）

原则：路由里只做「收参数 → 调 engine → 转 schema」，不写业务判断。全局请求体集中在 `schemas.py`（`RunIn` / `TaskIn` / `RoleChangeIn`）。

**四个按域子包**

| 子包 | 文件与职责 | 网页端对应 |
|---|---|---|
| `api/plans/`（9） | router 只在 `common.py` 建一次，按 `crud → views → generation → structure → snapshots → commit → graph` 顺序注册。`crud`=列表/新建/归档/删除；`views`=`/phases`、`/activity`（事件流已迁到 `api/streams.py`，见 `api/streams.py`）；`generation`=`/generate`、`/cancel`、`/validate`；`structure`=节点/任务/布局/依赖边增删改；`snapshots`=任务版本、计划快照、`/restore/{version}`；`commit`=`/commit`；`graph`=手工边与 `/compile` | `/plans` 列表页 + `/plans/:id` 整个编排工作台（画布、任务面板、版本回滚、提交成运行） |
| `api/runs/`（9） | `crud`=`GET /runs`、`/runs/{id}`（含 `create_run` shim 与 `add_run_material` 打桩点，`usage` 里带 `per_node` 成本分项）；`config`=模板详情与运行配置；`control`=stop/pause/resume；`events`=单条事件详情（SSE 与历史回放已迁到 `api/streams.py`）；`metrics`=耗时成本；`review`=评审与驳回重跑；`materials`=材料 | `/runs` 列表与 `/runs/:id` 旧运行页的八个视图 |
| `api/group_meetings/`（8） | `views`=`GET /group-meetings`、`/{run_id}`（把流水线/收敛/工件/门聚合成一包）、`/turns` 增量；`create`=`POST /group-meetings`（四步向导落库）；`delete`；`stage`=节点状态→阶段推导；`points`=立场计数与收敛度；`plan`=`/{run_id}/plan` 生成与重编译；`models`=请求体 | `/group`、`/group/new`、`/group/:runId[/:stage]` 三页的全部数据 |
| `api/analytics/`（4） | `overview`（概览/趋势/状态分布）、`runs`（最近/失败）、`usage`（按模型按天 token 与费用） | `/analytics` 的柱、环、比率行 |

**顶层 router 与其页面**

| 文件 | 端点族 | 网页端对应 |
|---|---|---|
| `providers.py` + `model_entries.py` | 供应商预设、连通性测试、远端模型导入、模型条目 | `/providers` 双栏与四张 Sheet |
| `agent_templates.py` | 角色模板 CRUD | `/templates`（侧栏叫「角色」） |
| `node_types.py` | 类型注册表与 palette | `/node-types` 与新建节点面板的选择器 |
| `roles.py` | 角色目录、就地换角色、计划期预览 | `/plans/:id` 角色面板与角色槽校验 |
| `team.py` | 团队配置、候选、指派、异构体检、`apply` | `/group/new` 第四步 + 工作台团队面板 |
| `workflows.py` | 流程定义读写与预校验 | 新建运行时的模板下拉 |
| `gates.py` | 门列表、通过/驳回/编辑后通过、`/delegate` 交模型判（会议节点一律由程序代点，空 kind 的历史门＝接受现状）；重复决定不再 400 打转，回 **409 + 门的最新快照**（`already_decided`） | 组会与运行页的检查点卡 |
| `nodes.py` | 节点详情、重试、重置、跳过、带反馈 | 节点抽屉（`run-node-inspector`） |
| `tasks.py` | 任务图维护（先改 `task.md` 再落库、乐观锁） | 任务面板的编辑与冲突提示 |
| `artifacts.py` | 工件读写 | 运行页「工件」面板 |
| `meetings.py` | 旧版 run 内会议查询与介入 | `/runs/:id` 的「会议」页签 |
| `memories.py` | 记忆查看与人工修订 | 无独立页面，事件流与角色提示消费 |
| `storage.py` | 存储设置与落盘目录（记录只落盘，不列/不导出/不读单文件） | `/settings`；组会详情页只给一行落盘目录路径 |

### 2.3 `backend/app/engine/`（编排内核，49 个模块 + 6 个子包）

**这是整个系统的「中央神经系统」：代码拥有控制流，模型只被叫来产出内容。**

**调度与生命周期**

| 模块 | 作用 | 网页端对应 |
|---|---|---|
| `orchestrator`（子包） | 代码实现的编排器（不是 LLM）：按依赖就绪推波次、占并发槽、管超时与重试，门挂起不占线程；重试预算只数「真实执行过」的尝试（热重启留下的空转收据不算），断点恢复会把已裁决的运行续跑 | 点「创建运行」后进度持续推进；运行详情里节点依次变绿 |
| `run_create.py` | 新建运行全编排：校验 → 建 run/task/node → 落盘 → 起跑，失败标 `failed` 并清目录 | `/group/new` 点完成、新建运行表单提交 |
| `run_status.py` | run 状态唯一写口（条件 UPDATE、暂停位优先） | 列表页状态徽标、暂停/续跑按钮 |
| `feedback.py` | 带反馈重开节点，`feedback_seq` 递增让会议认出「未处理反馈」 | 门卡片里「驳回 + 写反馈」 |
| `validate.py` | 工件正文程序化校验（长度、必备小节） | 工件不合格时的红字提示 |

**图与计划（编排工作台的后台）**

| 模块 | 作用 | 网页端对应 |
|---|---|---|
| `planner.py` | 结构校验 / 波次 / 并行组 / 关键路径 / 指标（模型只提任务，DAG 由代码定） | `/plans/:id` 任务详情与流程监控列 |
| `plan_graph.py` | 纯计算层：按节点 + 任务算节点/边/泳道坐标，无 session、无模型、无随机 | **执行图的自动布局**（刷新后节点不乱跳） |
| `plan_compile.py` | 编译适配层：读真相 `document` → 调 `plan_graph` → `mutate_document` 一次写回（S3 起不再直接建行） | 点「重新布局」 |
| `../graph/document.py` | **图的唯一真相 + 唯一写入口**：`plan_graphs.document` 的校验/指纹/`load_document`/`save_document`/`mutate_document`，两张行表由 `to_rows()` 对齐物化（P0-4 / ADR-0007） | 看不见，画布与执行都从它读 |
| `graph_spec.py` | 把真相 `document` 导成与契约包同构的 `GraphSpec`（`to_graph_spec`/`structure_hash`/`validate_spec`）；导出形状只定义一次，同构靠构造器校验 | 看不见，换内核与双跑对账的输入 |
| `plan_commit.py` | 提交成运行：计划固化 Run/Task/Node 并启动编排器，失败抛 `PlanCommitError` | `/plans/:id` 的「创建运行」 |
| `plan_nodes.py` | 计划的三层形态「计划 → 节点 → 任务」；写节点一律经 `graph_document.mutate_document`（S3） | 画布上「节点卡 → 任务小格」 |
| `graph.py` | 拓扑排序、wave、环检测 | 流程监控按波次分列、成环阻断 |

**文档即事实源（ADR-0003 的落地）**

| 模块 | 作用 | 网页端对应 |
|---|---|---|
| `doc_store.py` | `task.md` 的**唯一写者内核**：八个 patch 操作 + 逆操作，纯字符串，不碰库与盘 | 任务详情里改标题/状态/依赖/验收 |
| `doc_store_file.py` | 落盘层：找路径、原子写、乐观锁，冲突抛 `DocConflictError` | 「文档已被别人改过」的冲突提示 |
| `doc_read.py` | 读入口：文档有这行就整行信文档，缺行才回落库 | 任务面板显示最新状态 |
| `doc_render.py` | 文档尚未生成时，首次把库里计划行渲染成 `task.md` | 老计划打开也能编辑 |
| `doc_lines.py` | `task.md` 行模型 | — |
| `doc_drift.py` / `doc_drift_text.py` | 文档/计划期/运行期三方漂移比对与文本报告 | 无页面，`tools/doc_drift.py` 的只读报告 |

**判定与干预**

| 模块 | 作用 | 网页端对应 |
|---|---|---|
| `gates.py` | 人工门 approve / reject / edit：驳回必带 `feedback`+`target_node`，目标 attempt+1、下游全重置；`request_gate` 可带 `kind/meeting_id/payload`（同一 open 门原地升级，失败转人工门带 `escalation` 与标题/原因/目标节点）；重复决定抛 `GateConflict`（API 409 带门的最新快照）；approve 会把人写的反馈写成重试输入，不再冲掉原始失败原因 | 门卡片的三个按钮 |
| `judge.py` | 确认点的模型判定：先写要点再给结论；判不了 / 输出不合格 / 连续驳回达上限 → 转人工门 | 检查点卡上的「交给模型判」 |
| `node_actions.py` | 节点级人工动作：状态矩阵校验、状态迁移、下游重置、详情投影 | 节点抽屉里的重试/跳过 |
| `events.py` | `events` 表 append-only + 进程内扇出；`node_token` 只走内存不落库，落的是摘要块 `node_token_summary` | 活动时间线、节点流式输出 |
| `stream.py` | 统一事件流（D5）：一个信封 `{seq,type,node_id,ts,payload}`、一个键 `subject:subject_id`、一个订阅入口；run 落 `events` 表、plan 落 `streams/plan-<id>.jsonl`（走 `artifacts.writer`）；`follow()` 负责游标补发与终态收尾。**没有第二条通道** | `/plans/:id` 生成进度、`/runs/:id` 活动时间线（同一套 SSE） |

**运行期与度量**

| 模块 | 作用 | 网页端对应 |
|---|---|---|
| `agent_loop.py` | 节点内的 Agent 循环：流式 → 工具调用 → 观测 → 再推理，超限抛 `AgentExceeded` | 节点执行中不断冒出的工具调用事件 |
| `context.py` | 上下文组装与预算截断 | 长提示不报错 |
| `usage.py` | token 计量与 run 级预算（超额抛 `BudgetExceeded`） | 运行概览的用量、`/analytics` |
| `analytics.py` | 统计聚合（不依赖 HTTP） | `/analytics` 的全部数字 |
| `manifest.py` | 节点尝试账本：输入指纹、输出哈希、快照落 `manifests` 表 | 工件版本历史可审计 |
| `versioning.py` | 定义指纹算法（冻结与回填同一套 sha256） | 工件指纹稳定 |
| `tasks.py` / `task_versions.py` | `task.md` 解析成任务并算 wave；任务内容版本留档 | 任务面板的版本选择器（如 `v1.3.0`） |
| `templates.py` / `params.py` / `materials.py` | 模板装载与指纹 / 参数表 schema + 自动化等级 / 背景材料存取（不进版本链）；`max_output_tokens` 对 deepseek-chat 与 deepseek-reasoner 默认 32768，可按模型条目覆盖 | 新建运行的参数表单、`/group/new` 材料上传 |
| `roster.py` | 运行配置里参与者与评审者名单校验 | `/group/new` 选人报错提示 |
| `tags.py` | 提示末尾的「调用类型」标记（供 Mock 供应商路由） | 无页面 |
| `run_spec.py` | 导出 RunSpec（图 + 参数 + 预算） | 无页面，`tools/run_spec_dump.py` 用 |
| `harness_adapter.py` / `harness_bridge.py` | `NodeContext` ↔ 契约 `NodeInvocation`/`NodeResult` 映射，按 run 选内核 | 无页面；决定这条 run 跑 legacy 还是 langgraph |
| `agent_engine.py` | agent 执行引擎的选路（P1-5 第 4 步）：`AGENT_ENGINE=external`（缺省）把节点 prompt 打包成 `TaskSpec` 交给 `HARNESS_PROVIDER`（缺省 `pi`），把 `HarnessResult` 投影成 `content/steps/stopped_by`；`AGENT_ENGINE=local` 走本仓工具循环，仅作回滚 | 无页面；`runners.run_agent` 绑的就是它，`AGENT_ENGINE` 决定 agent 节点在哪跑 |

**交付、验收与运行快照（v1 补强新增）**

| 模块 | 作用 | 网页端对应 |
|---|---|---|
| `verify_adapters.py` | 验证命令按工作区探测（node / go / java / python / 兜底），探测依据写进 verify 的 summary；`artifact_check` 核对 manifest 声明的产物真实存在且非空 | 运行详情里 verify 节点那句「验证通过：…（来源：…）」 |
| `acceptance.py` | 把 requirement 的每条 AC 映射到测试节点或测试函数，产 `acceptance_map` 工件；映射缺失即失败并点名缺哪几条 | 无页面；`gate_accept` 之前的机器闸 |
| `release.py` | 发布打包：`dist/<name>-v<ver>.zip` + `SHA256SUMS` + `RELEASE.md` + `git tag v<ver>`，release 段回写 `delivery_manifest` | 交付面板里「发布包」那一行 |
| `android.py` | Android 交付：`npx cap sync android` + `gradlew assembleDebug`，用 `aapt dump badging` / `apkanalyzer manifest print` 产 `apk_manifest`；缺 SDK 判 skipped 并点名缺哪个组件 | 无页面；`sdlc_v1_release` 模板的 `build_android` 节点 |
| `checkpoint.py` | 节点开始/结束各记一次工作区指纹；重启后「内容未变 + 已有成功 attempt」直接复用不重跑 | 重启后进度不倒退、不重复烧 token |
| `workspace_git.py` | 运行工作区 git 化：逐节点 `node:<id> attempt:<n>` 提交、`orchestrator/<run_id>` 分支、`git bundle` 导出；身份固定 `am-workflow <am@local>`，不碰用户全局 git 配置 | 无页面；`scripts/export_run.py` 与 `delivery_manifest` 里的分支/sha |
| `cost.py` | 成本派生：把 attempt 用量折成 `usage.per_node` 与 changelog 的「成本摘要」工件 | 运行概览的成本分项、changelog 第 5 节 |

**六个子包**

| 子包 | 作用 | 网页端对应 |
|---|---|---|
| `engine/flow/` | 按职责拆成 mixin：`base`（生命周期）、`scheduling`（波次调度）、`gates`（门挂起与恢复）、`failures`（失败回流升级：预算只数真实尝试，转人工门带 `escalation` 载荷；同一错误码连续 3 次升级即熔断、冻结现场且不再开门）、`persistence`（落库）、`recovery`（断点恢复：`waiting_human` 无门则补门、门已裁决则续跑、工作区未变的节点直接复用）、`repair`（verify 失败插 `fix_<task_uid>` 返工节点，喂失败证据、只要求最小改动）、`runtime`（测试打桩转发） | 断点恢复演练：跑到人工门 → 杀 API → 重启 → 刷新，门还在；重复点「通过」只生效一次 |
| `engine/node_types/` | 类型注册表（内置 + 用户自建、`type_key` 唯一、`builtin_hash` 区分升级不覆盖）+ `dispatch` 把 type 解析成执行原语 | `/node-types` 目录与执行图的节点选择器 |
| `engine/node_types/catalog/` | 内置类型字面量：`KINDS`、端口/字段声明、原语（`prompt/command/http/manual/timer/fanout/subflow/condition/loop/noop/role/meeting` 与角色驱动类型）、指纹工具 | `/node-types` 每条内置项及其预览 |
| `engine/nodes/` | 节点运行器：dev 工具链、docs_agent、review 出问题清单、verify 跑命令取指纹（命令按工作区探测、零测试判失败、`mode` 可转 release/acceptance/android）、taskgraph 展开子任务；`base` 提供 `NodeContext` 与失败分类 | 各类节点在运行详情里不同的产出与状态 |
| `engine/roles/` | 角色即「位置」：`RoleSpec`/`TaskSlot`/`RoleContext`/`RoleResult`，verdict 六态；`mounts` 把任务挂进角色槽，`runtime` 调处理器并落证据 | `/plans/:id` 角色面板、任务与角色的挂载关系 |
| `engine/roles/catalog/` | 八个 family 的 `RoleSpec` 与查找表（`entrance/plan/exec/judge/govern/state/control/human`）+ 可复用任务槽 | 角色页的分类与「家族」标签 |
| `engine/roles/handlers/` | `REGISTRY`：角色键 → 处理器，唯一注册表，按族拆模块——`control/`（只管去向：start/end/pass/route/decision_mode/fanout/join/merger/loop/supervisor/subflow）、`gates/`（只判定不改工件：gate/verify/guardrail/audit/verifier/pre_qa_selfcheck/spec_integrity_guard/traceability_check）、`generic/`（intake/planner/需求/设计/拆任务/任务图/dev/specialist/tool_call/集成/部署/预算/SLO/评测/追踪/通知/计时/人工代理）、`reviews/`（critic/jqa_audit/junior_qa/senior_qa/sqa_reviewer/arbiter/debate/review_meeting）、`state/`（checkpoint/restore/compensate/archive/spec_integrator/state_patch/memory_write） | 每个节点「按角色干活」的具体行为 |
| `engine/plan_generation/` | PM 任务分解：`prompts`、`llm_calls`（预算与截断续写）、`json_parse`（抽取抢救）、`chunking`（长规格分块）、`tasks`（生成与告警）、`errors`（中止收尾） | `/plans/:id` 点「生成任务」的全流程与告警 |
| `engine/team/` | Change Team：角色实例化、候选池打分、同质/异构/厂商多样化策略、异构体检、前端序列化 | `/plans/:id` 团队面板的策略与异构分 |

### 2.4 `backend/app/meeting/`（会议协议）

一个节点内跑一套多角色会议。`runner.py` 取或建会议、按反馈判定续开还是重开、把 `StepResult` 翻成节点结果（失败时把原因落成一条 `error` 发言 + `state_json.last_error`）；`session.py` 的 `MeetingSession` 是协议唯一入口（state / participants / decision / open_checkpoint / 压缩锁）；`calls.py` 的 `speak()` 拼上下文 → 调模型 → 落盘 → 推事件，并做结构化校验与 JSON 修复重发（JSON 坏掉与语义不合格都补发一次，补发带上这一步的写法原文）；`store.py` 读写会议/参会者/发言/决策点；`checkpoints.py` 把确认点复挂到门上；`rules.py`+`render.py`+`proposal.py`+`minutes.py` 把决策点账本算成纪要/方案/发模型的段；`prompts.py` 固定系统提示与人设，保证前缀缓存命中。

> **对应页面**：`/group`、`/group/:runId`（阶段条、对话流、决策点卡片、确认点卡片）、`/runs/:id` 的「会议」页签。

| 子目录 | 拆分方式与内容 | 网页端对应 |
|---|---|---|
| `meeting/protocols/` | `base.py` 定义 `StepResult`（advance / suspend / reroute / done）、步进循环、`register_protocol` 注册表、`reroute_or_escalate`（回流轮次用尽转人工确认点） | `/group/:runId` 的挂起状态与「再评一轮」 |
| `protocols/discussion/` | 13 步 prepare→clarify→roster→positions→agenda→stances→exchange→summary→restance→consensus→reopen→draft→check。`constants` 提示词与词表（`RESTANCE_INSTRUCTION` 自包含示例，不再说「格式同上」）、`validators` 结构化输出校验归一（index/level 别名表；level 可写在 position/stance/态度 上）、`state` 只读视图与记账（不调模型、不写工件）、`roster` 名单/立场/初稿、`rules` 重新表态与轮次共识；`__init__` 只放调 `speak` 的步 + `DiscussionProtocol` 组装 + 重导出（打桩测试要求） | `/group/:runId` 的 discuss 段、左侧决策点卡片 |
| `protocols/review/` | intake→prepare→points→review→merge→respond→discuss→verdict→revise→verify→report。`steps.py` 是普通步，`__init__` 放调 `speak` 的步 + `ReviewProtocol` + `_family_hint`（异家族提示）；`state` 有 `_step_key` 幂等键；revise 按 `PROPOSAL_SECTIONS` 只补缺失章节并逐轮拼接，仍缺则文案点名缺哪几节 | `/group/:runId` 的 review 段（多方评价、退回意见） |
| `protocols/confirm/` | intake→prepare→expect→fidelity→quality→merge→verdict→report。`validators` 只收问题不做裁决；`state` 纯查询与表格格式化；`__init__` 放 prepare（机械核对、参会者从讨论会议复制）与 verdict（程序按清单出结论，不通过则回流需求分析师） | `/group/:runId` 的 confirm 段（逐条确认清单，未定项留 `- [ ]`） |

### 2.5 `backend/app/conversation/`（上下文与压缩）

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `builder.py` | `Segment` / `ContextBuilder` 按「冻结 → 追加 → 尾部」排序装配消息；预算不足每次缩 20%（系统提示与尾部不动） | 长会议不爆上下文 |
| `compact.py` | 达阈值才压缩，**只改发给模型的视图，不改存储**；滚动摘要按前缀指纹复用 | 刷新后对话流仍是全文 |
| `policy.py` | 默认 `ContextPolicy`（`compact_at 0.80` / `compact_to 0.50` / `keep_recent 6`） | 与模板 `params.context` 对齐 |
| `store.py` | 会话日志只追加 | `/group/:runId/:stage` 的对话流 |
| `telemetry.py` | 把各家 usage 的缓存命中 token 归一 | `/runs` 与 `/analytics` 的 token 与缓存命中断言 |

### 2.6 `backend/app/memory/`（四层记忆）

`store.py`：L0 会话 / L1 角色经验卡 / L2 项目 / L3 全局；不做向量，`scope` 过滤 + LIKE；`add_memory` 做 Reconcile（同 subject 旧记忆置 `superseded`，不删除）；`record_lesson` 抽取 agent 级 procedural 经验卡；`memory_block` 按 L1→L2 拼段注入提示词；`invalidate` 置 `archived`。

> **对应页面**：没有独立页面。它支撑 `/runs` 事件流里的「写入记忆」、`/templates` 的「记忆作用域」选项、dev / docs_agent 节点的提示词注入——表现为「第二轮比第一轮少犯错」。

### 2.7 `backend/app/artifacts/`（十三类工件版本链）

`store.py` 维护十三类工件（`idea / discussion / proposal / review / requirement / design / task / test / changelog / delivery_manifest / acceptance_map / apk_manifest / cost_summary`），正文 = YAML front-matter + `runs/<run_id>/artifacts/<kind>.vN.md`；`write_artifact` 递增版本并把旧版置非 active，`write_json_artifact` 写机器可读的四类（manifest / 验收映射 / APK 清单 / 成本摘要），配 `latest_artifact` / `read_artifact` / `parse_front_matter` / `strip_outer_fence`。**`task` 是例外**，走 DocStore（ADR-0003）。

`writer.py` 是**全仓唯一的字节写者**（P0-2 / ADR-0008）：算完整 sha256、同目录临时文件 + `fsync` + `os.replace` 原子落盘、按 `path` 记一行 `file_writes` 台账（`writes` 累加、`sha256/size/last_at` 覆盖）、`verify()` 给出 `ok/missing/drifted/untracked`。对外只有 `put_text / put_bytes / put_json`（叫 `put_*` 是为了让 `direct_writes` 归零可数）。它**不发事件**（同步层，`artifact_written` 由上层三处 `await emit()` 发），内容未变时连 mtime 都不动。S3 起 22 处直写全部改调它，`direct_writes` 实测 `22 → 0`；台账表在 `db/models/files.py`。

> **对应页面**：`/runs/:id` 的「工件」面板、`/group/:runId` 的阶段产物与时间戳、确认点卡片里展示的工件正文。

### 2.8 `backend/app/llm/`（模型层）

| 文件/子包 | 作用 | 网页端对应 |
|---|---|---|
| `pool.py` | Provider → Model → Binding 三层；`role_model_candidates` 排序（健康冷却 → 显式绑定 → 非 loopback → id）；`pick_node_model` 先节点 `model_id`、再 `team.model_id`、再角色兜底；`adapter_for` 按 protocol 取适配器；`slot` 按供应商限并发 | `/providers` 的「默认模型」「测试连接」「拉取模型」；`/group/new` 选模型 |
| `crypto.py` | 由 `AM_SECRET_KEY` 经 SHA-256 派生 Fernet key 加解密 `api_key` | 密钥输入框的脱敏与保存 |
| `budget.py` | 给 `ContextBudget` 与分区比例（system 5% / memory 10% / artifact 25% / history 30%） | 长节点不超预算 |
| `health.py` | 按 `base_url` 记 120s 冷却 | 供应商挂掉后自动降级到下一个 |
| `providers/` | 统一 `ProtocolAdapter` + `openai_chat` / `anthropic_messages` / `gemini_generate` 三适配器 + presets | 「协议」下拉与预设一键填 |
| 能力降级 | `cap_tools=false` 时 `agent_loop` 转 `_run_json_protocol`（无工具、JSON 协议）；`cap_json=false` 关 json_mode；死地址排到候选末尾 | `/providers` 的模型能力勾选直接决定节点怎么跑 |

### 2.9 `backend/app/toolkit/`（Agent 工具集）

`registry.py` 给出角色工具集 `TOOL_SCHEMAS`：`write_file` / `read_file` / `list_files` / `run_command` / `finish`；`Toolbox(workspace, allow_shell)` 构造，`_safe_path` 把读写锁在工作区内相对路径（拒绝绝对路径与盘符），`run_command` 默认 120s、上限 300s，输出截断（写入 8000 / 读取 20000），统一返回 `ToolOutcome(output, is_error, finished)`；由 dev、verify、support 三类执行器装上。

> **对应页面**：`/runs/:id` 事件面板里的「调用 write_file」「工具返回（错误）」、`/analytics` 的 `tool_calls`、`/settings` 里 workspace 目录的占用说明。

### 2.10 `backend/app/db/`（ORM 与 30 张表）

`base.py`：SQLite `NullPool` + WAL + `busy_timeout`、`session_scope`、`init_db`。`models/` 按域拆 9 个模块：

| 模块 | 表 | 网页端对应 |
|---|---|---|
| `plans.py` | `Plan` / `PlanNode` / `PlanEdge` | `/plans` 与画布 |
| `plan_tasks.py` | `PlanTask` / 版本 / 快照 | 任务面板与回滚 |
| `runs.py` | `Run` / `Node`（含 `checkpoint_json` 工作区指纹）/ `NodeAttempt`（含 `finish_reason` 截断原因）/ `Task` / `Event` / `Artifact` / `Gate` / `Message` | `/runs` 与运行详情全部 |
| `meetings.py` | `Meeting` / `MeetingTurn` / 参会者 / 决策点 | `/group/:runId` |
| `providers.py` | `ProviderConfig` / `ModelEntry` | `/providers` |
| `templates.py` | `AgentTemplate` / `Workflow` / `NodeType` | `/templates`、`/node-types` |
| `team.py` | 团队配置与指派 | `/group/new` 第四步 |
| `settings.py` | `AppSetting`（含 `storage_root`） | `/settings` |
| `memory.py`、`manifests.py` | 记忆、尝试账本（审计） | 无直接页面 |

### 2.11 `backend/scripts/` 与 2.12 `backend/tests/`

| 路径 | 作用 |
|---|---|
| `backend/scripts/`（8 个） | 开发期小工具：数据修复、指纹回填、模板重播种、Mock 供应商、`e2e_demo.py`（起一条真实 run 走到验收）、`export_run.py`（把某次运行的 `workspace/` 打成 `git bundle`）等一次性维护动作 |
| `backend/tests/` | 115 个 `test_*.py` **平铺**（无子目录）+ `conftest.py`（统一 TestClient 与临时 data/runs 目录）+ `meeting_fakes.py`（会议协议的打桩模型）；`fixtures/designs` 为空占位 |
| `backend/pytest.ini` / `requirements.txt` / `ruff.toml` | 测试与依赖、lint 配置 |

---

## 3. `frontend/`（React 网页端）

技术栈：Vite + React 18 + antd 5 + `@tanstack/react-query` + zustand + react-router-dom。**注意**：`package.json` 里仍有 `@xyflow/react` 与 `dayjs`，但 `src/` 内已无任何 import——图谱画布是纯 React + SVG 手写的。

### 3.1 根配置

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `package.json` | 依赖与脚本唯一真源：`dev`=vite、`build`=vite build、`typecheck`=`tsc --noEmit`、`test`=`vitest run` | 全站构建 |
| `vite.config.ts` | dev 固定 `127.0.0.1:5173`；`/api` 代理到 `process.env.AM_API_TARGET || http://127.0.0.1:8099`；`define` 注入 `__APP_VERSION__` / `__APP_BUILT_AT__`；`build.outDir=dist` | 右下角版本角标读它；开发态接口全靠这条代理 |
| `vitest.config.ts` | 独立单测配置，**不读** `vite.config`（避免带进 dev 代理）；jsdom；`setupFiles ./src/test/setup.ts`；`include src/**/*.spec.{ts,tsx}`；覆盖率地板贴着实测：`lines 13.6 / functions 22.2` | CI `web` job |
| `tsconfig.json` | ES2022 + `moduleResolution: bundler` + `strict` + `jsx: react-jsx`，`noEmit`，`include: ["src"]` | 全站类型 |
| `index.html` | 单页挂载点：`<div id="root">` + `/src/main.tsx`，`lang=zh-CN`，`color-scheme: light` | 全站 |

### 3.2 `frontend/src/` 入口三件

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `main.tsx` | React 根：`ConfigProvider`（zhCN + 压平的 antd token：主色 `#0071e3`、`borderRadius 6`、`controlHeight 32`）→ `AntApp` → `QueryClientProvider`（`retry:1`、`refetchOnWindowFocus:false`）→ `BrowserRouter` → `ErrorBoundary` → `App` | 全站配色与控件高度 |
| `App.tsx` | **不用 `<Routes>`**，按 `pathname` 正则直接返回页面（嵌套一层会让页面拿不到 `useParams`）；`/group/new` 必须排在 `:runId` 之前；未匹配一律 `<Navigate to="/plans">`；外层包 `CrumbProvider`（面包屑 Provider 必须在页面之上，页面自己 `useContext` 注册细节段） | 全站路由表 |
| `ErrorBoundary.tsx` | 类组件渲染兜底，捕获渲染期异常（网络错误仍交 react-query），展示 `RENDER ERROR` 卡 + 错误栈 + 重试/重新加载 | 白屏时看到的那张错误卡 |

**路由表（= 你能去的页面）**

| 路由 | 页面组件 | 侧栏位置 |
|---|---|---|
| `/group` | `GroupListPage` | 工作台 · 组会 |
| `/group/new` | `GroupCreatePage` | 组会页「新建」 |
| `/group/:runId` / `/group/:runId/:stage` | `GroupPage` | 组会详情（地址不变、模块切换） |
| `/plans` | `PlansPage` | 工作台 · 编排 |
| `/plans/:id`（`?run=` 叠加运行） | `PlanPage` | 编排工作台 |
| `/analytics` | `AnalyticsPage` | 工作台 · 统计 |
| `/templates` | `TemplatesPage` | 工作台 · 角色 |
| `/providers` | `ProvidersPage` | 配置 · 供应商 |
| `/node-types` | `NodeTypesPage` | 配置 · 节点类型 |
| `/settings` | `SettingsPage` | 配置 · 存储目录 |
| `/runs` | `RunsPage` | 已下线导航位，仍可深链 |
| `/runs/:id` | `RunRedirect`（有 `plan_id` 就跳 `/plans/:planId?run=:runId`，否则落 `RunPage`） | 深链兼容 |

### 3.3 `frontend/src/api/`（唯一 HTTP 出口）

| 子目录/文件 | 作用 | 网页端对应 |
|---|---|---|
| `client/core.ts` | `BASE = import.meta.env.VITE_API_BASE \|\| "/api"`、`ApiError`、`request<T>()`（204 返回 undefined，错误从 `detail` / `detail.message` 取文案） | 所有请求的唯一通道 |
| `client/runs.ts` | run / node / task / gate / artifact / review / 指标 / health（119 行） | `/runs`、节点抽屉 |
| `client/plans.ts` | 计划 CRUD、生成、任务、节点、边、相位、快照、活动、版本 | `/plans/:id` |
| `client/groups.ts` | 组会列表/创建/明细/回合/删除/转计划 | `/group*` |
| `client/meetings.ts` | 会议列表/明细/回合/纪要/干预/议题 | 会议面板 |
| `client/team.ts` | 团队配置/分配/家族默认/候选/异构度 | 团队面板 |
| `client/providers.ts` / `analytics.ts` / `node-types.ts` / `storage.ts` | 供应商、统计、类型、存储 | `/providers`、`/analytics`、`/node-types`、`/settings` |
| `client/streams.ts` | 一个 `subscribeStream(subject, id, …)`（带 `since` 与可追加事件名），`subscribeRun` / `subscribePlan` 只是两个薄包装 | 断线重连后不漏事件（`Last-Event-ID` 补发） |
| `client/index.ts` | 用 spread 合并成单个 `api` 对象（「后者覆盖前者，顺序即优先级」） | 页面只 `import { api }` |
| `types/` | 与后端 schema 对齐的纯类型，按域 10 个文件（run/plan/role/meeting/node-type/team/analytics/provider/template/group），`index.ts` 统一 `export *` | 字段名与后端一致，改名即编译报错 |
| `storage.ts` | `StorageInfo` / `StorageFile` / `RecordFile` / `RunStorage` | `/settings` 的根目录、四类子目录占用、磁盘余量 |

### 3.4 `frontend/src/pages/`（13 个页面）

| 页面 | 作用 | 关系 |
|---|---|---|
| `pages/RunsPage.tsx` | 运行列表：筛选（全部/进行中/待人工）+ 搜索 + 右侧详情 + 新建运行 `RunConfigForm` | `/runs` |
| `pages/RunRedirect.tsx` | 跳板：有 `plan_id` → `/plans/:planId?run=:runId`，无 plan 的模板直跑 → `RunPage` | `/runs/:id` |
| `pages/RunPage.tsx` | 旧运行页，八视图（nodes/graph/events/review/artifacts/meetings/config/overview）+ 左 `SideRail` + 抽屉（节点详情/工件/日志/评审）+ `stage-view` 阶段图 | `/runs/:id` 兜底 |
| `pages/GroupListPage.tsx` | 组会卡片列表，状态筛选对齐后端 `status`，卡片画「讨论→方案→评价→需求」四段进度 | `/group` |
| `pages/GroupCreatePage.tsx` | 四步建会向导（想法 → 组员 → 参数 → 确认），把想法 + 名单 + 参数攒成一个 run 请求体；常量在 `group-create/model.ts`（`STEPS`/`ENGINEERING_SEATS`/`CLOSURE_RULES`/`LEVELS`/`Draft`） | `/group/new` |
| `pages/GroupPage.tsx` | 组会详情：把一次 run 摊成流水线（想法/讨论/方案/评价/需求），**模块化切换而非纵向堆卡**，地址不变；数据走 `GET /group-meetings/{id}` + `turns?since_seq=`；`waiting_human` 下 SSE 与兜底轮询都不停（轮询降到 `RESYNC_MS`），门卡判定 409 视为已处理并自动重取 | `/group/:runId[/:stage]` |
| `pages/PlansPage.tsx` | 计划列表：状态排序把「要动手的」放前、归档垫底 + 搜索 + `CreatePlanSheet` | `/plans` |
| `pages/PlanPage.tsx` | 编排工作台：只做「取数 → 装配 → 事件接线」，三层分工写在文件头（数据层 `plan/use-plan-data.ts` 15 个查询 + 派生；画布层 `plan/use-plan-graph.ts`；正文 `plan/plan-body.tsx`），页面独持 `selectedUid/draft/sheet/note/undoStack` | `/plans/:id` |
| `pages/ProvidersPage.tsx` | 供应商双栏（左列表可拖宽并记 `localStorage`，右检视器）+ 四张 Sheet（供应商/模型/密钥/远端/默认） | `/providers` |
| `pages/TemplatesPage.tsx` | 角色模板库：列表 + 详情 + 提示词查看 | `/templates` |
| `pages/NodeTypesPage.tsx` | 把节点类型当可编辑模板管（声明 = 端口 + 字段 + UI 分组 + 一个执行原语）；内置来自后端 catalog，改过的标「已自定义」；旁边 `NodePreview` 预览 | `/node-types` |
| `pages/AnalyticsPage.tsx` | 数据统计：7/30/90 天分段，趋势柱/状态环/比率行全为原生 SVG；图元在 `ui/mac/analytics-charts.tsx` | `/analytics` |
| `pages/SettingsPage.tsx` | 存储目录设置：根目录、四子目录占用条、磁盘余量、迁移/打开 | `/settings` |

**页面子目录（每个都是对应页面的「零件」）**

| 子目录 | 内容 |
|---|---|
| `pages/group/` | `header`（页头/缺失页）、`pipeline`（`StepBar`/各阶段 Section/`StageArea`）、`discussion`、`gates`（`GateList`/`GateDecide`）、`monitor`（`ThinkingStrip`/`MonitorPanel`）、`todo`（`TodoBar`/`HaltBar`）、`delivery`（`HandoffCard`/`PageFooter`）、`markdown`、`shared.ts`（`POLL_MS`/`RESYNC_MS`、`foldStages`、`gateVerb`、`gateCardKind`/`isGateConflict` 等 40+ 纯函数 + 3 个 spec） |
| `pages/group-create/` | `model.ts` 与四步向导的零件 |
| `pages/plan/` | 20+ 模块：`columns`（`PlanTab`/`GraphColumn`）、`derive`（30+ 纯函数：`buildCanvasNodes`/`buildNodeCards`/`buildStageCells`/`progressOf`）、`header`/`view-bar`/`tasks-tab`/`flow-tab`/`graph-tab`/`plan-dock`/`foot`/`rail`/`run-bars`、`sheet`/`sheets`/`task-sheet`/`node-sheet`/`source-sheet`/`commit-sheet`/`version-sheet`、`early`（`MissingPlanId`/`PlanLoading`/`PlanFailed`）、`use-plan-mutations`/`use-plan-handlers`/`use-plan-stream`/`use-plan-queries`/`use-team-assign`/`use-undo`、`query-keys`、`format`（`LAYOUT_VERSION`） |
| `pages/plans/` | `CreatePlanSheet`（新建计划：粘贴 Markdown / 上传 .md / 从运行 design 工件导入） |
| `pages/providers/` | `list`、`editor`（`ProviderDetailPane`/`InlineDiscovery`）、`model-sheet`、`preset-sheet`、`format` |
| `pages/templates/` | `create-sheet`/`edit-sheet`/`prompt-sheet`/`shared`（`SCOPE_LABEL`/`MEETING_ROLE_OPTIONS`/`useEscape`） |
| `pages/node-types/` | `rows`（`PortRows`/`FieldRows`）、`type-sheet`、`shared` |
| `pages/run/` | 旧运行页的零件 |

### 3.5 `frontend/src/ui/mac/`（设计系统 + 业务组件）

**外壳与基础件**

| 路径 | 作用 | 网页端对应 |
|---|---|---|
| `Shell.tsx` + `nav.ts` | 最外层 macOS 外壳：可折叠/可拖宽侧栏（宽度与折叠态存 `localStorage`）；右下角版本角标读 `__APP_VERSION__`；`nav.ts` 定义 `NAV_GROUPS`（工作台：组会/角色/编排/统计；配置：供应商/节点类型/存储目录）与 `activeNav()` 最长前缀匹配 | 你看到的整个网站框架 |
| `kit.tsx` + `tokens.css` + `kit/` | 设计系统基础件：`PageHeader`（eyebrow/title/facts/sub/right，右侧挂 `<Crumbs/>`）、`Btn`/`Chip`/`Dot`/`KV`/`Section`/`Bar`/`Empty`/`Seg`/`Tabs`/`SearchBox`/`Code`/`Divider`/`IconButton`；`tokens.css` 是**唯一取值表**（`--mc-bg-window #f5f5f7`、`--mc-accent #0071e3`、三级 label 灰、半像素分隔线）；`kit.css` 按 `@import` 顺序拼 `kit/01-shell…05-tabs` | 全站视觉一致性 |
| `crumbs.tsx` / `confirm.tsx` / `split.tsx` / `icons.tsx` / `run-format.ts` / `plan-mark.tsx` / `snapshot-picker.tsx` / `param-field.tsx` / `analytics-charts.tsx` / `node-type-groups.ts` | 面包屑（路径→段）/ 不可撤销动作确认单 / 可拖分隔条（只报增量）/ 线性图标集 / 运行状态文案（`statusTone`/`relTime`/`eventText`）/ 任务勾选字形 / 页头版本选择器 / 模板参数控件（按 `ParamSpec` 渲染原生控件）/ 统计图元 / 节点家族分组与搜索 | 面包屑、确认弹窗、可拖分栏、参数表单、`/analytics` 图元 |

**会议与组会（`/group*` 与 `/runs/:id` 的会议面板）**

| 文件 | 作用 |
|---|---|
| `chat-stream.tsx`（20KB） | 群聊式发言流：自己靠右强调色、同轮同人合并头像、轮次分割线、流程事件居中成小条 |
| `group-monitor.tsx` | 右侧四格监视盘（收敛/轮次/消耗/组员）；token 只算「发言自带」，与 run 级 `spent_tokens` 分开 |
| `group-stage-bar.tsx` | 五段流水线条，把后端 `confirm` 折进「需求规格」 |
| `meeting-roles.ts` | 组会名单口径：`suitsDiscussion` 必须与后端 `role_suits_meeting` 逐字同口径 |
| `meeting-labels.ts` | 阶段/确认点/判定者的中文映射 |
| `checkpoint-card.tsx` | 四类确认点（clarify/roster/consensus/escalation）作答卡，按后端认的形状回填 `data.answers`/`data.option`，支持「交给模型判」；409（门已处理）自动收卡重取，其它失败也催一次刷新 |
| `meeting-pane.tsx` | 运行页内的会议面板（协议/参与人/回合），因为嵌在卡片里所以不画房间头 |

**编排工作台（`/plans/:id`）**

| 路径 | 作用 |
|---|---|
| `role-panel.tsx` | 角色目录 / 角色槽校验（家族、准则中文兜底） |
| `run-node-inspector.tsx` | 节点运行检视抽屉：`GET /nodes/{id}` 一次带回尝试/用量/门禁/可用动作，可裁决·重试·跳过 |
| `node-type-picker.tsx` | 71 个节点类型分组选择器（原生 `<optgroup>`，选项写作「家族 · 名称（type_key）」） |
| `team/plan-team-panel.tsx` | 覆盖式团队配置面板（策略/家族默认/异构度/只读态） |
| `graph/` | **可编辑图谱画布**。`plan-canvas.tsx` 纯 React + SVG（平移/缩放/拖节点/拖线/框选/删除，不依赖 xyflow）；`canvas/` 拆 `types`/`layout`（度量常量与 `autoLayout` 纯函数）/`edges`（kind→线型/墨色/箭头、回绕折线）/`metrics`（token 与耗时缩写、状态色阶）/`node-card`/`edge-layer`/`minimap`/`canvas-menu`/`use-interactions`（手势→状态，红线：`mode/origin/movedRef/pressRef` 必须同 hook）/`use-viewport`（世界↔屏幕、`autoFit`）；`stage-view.ts` 被 `PlanPage` 与 `RunPage` 共用（聚合口径 bad→wait→全落完→进行中）；`node-visual.ts` 按家族上色；`canvas-css/01-canvas…04-overlay` 由 `plan-canvas.css` 串联 |

**CSS 分层**

七个 `ui/mac/{plan,group,group-wizard,run,providers,team,kit}/` 子目录**只含 CSS 片段**，各自由一个入口 css `@import` 串成 cascade（`plan/01-layout…06-versions`、`group/01-frame…06-todo`、`group-wizard/01-steps…03-search`、`run/01-board,02-detail`、`providers/01-list,02-inspector`、`team/01-overview,02-table`、`kit/01-shell…05-tabs`），拆分前后产物逐字节一致——所以「改样式」只需在对应片段里动手。

顶层 `*.css` 由页面自己 import：`runs.css`/`group-list.css`/`plans.css`/`node-types.css`/`analytics.css`/`storage.css`/`providers.css`/`role-panel.css`/`node-type-picker.css`/`confirm.css`/`team.css`。**`meeting-list.css` 在 `src/` 内已无任何 import，是遗留死文件。**

### 3.6 `frontend/src/store/` 与 `frontend/src/test/`

| 路径 | 作用 | 网页端对应 |
|---|---|---|
| `store/runStore.ts` | 唯一 zustand store，SSE 事件的客户端缓冲：`reset(runId)`、`push(event)` 累积 `node_token` 成 `streams[nodeKey]`、`pushHistory(events, nodeKeyOf)` 回填、维护 `logs: LogEntry[]` 与 `lastSeq` | `/runs/:id` 的日志与节点流式输出；刷新后从历史补齐 |
| `test/setup.ts` | 补 jsdom 缺件（`matchMedia`、`ResizeObserver`）并 `cleanup()` | 测试环境 |
| `test/mocks.ts` | 组件级用例共享打桩层：`apiStub` 工厂（因 `vi.mock` 工厂被提升，只能引 `vi.hoisted`）、`renderWithQuery`（默认不重试、不进缓存）、微任务冲刷、控制台噪声白名单 | 12 个 `.spec` 的公共底座 |
| `test/mocks.spec.tsx` | 打桩层自测 | — |

---

## 4. `packages/py/`（可复用纯包，uv workspace）

**为什么要单拎出来**：把「契约」与「执行内核」从 `backend/app` 里剥出来，让 importlinter 用物理依赖方向锁住它们——`am_contracts` 不得依赖 `am_harness` 或 `app`；只有 `runtime/harness` 能 import `langgraph`。

### 4.1 `packages/py/contracts/`

| 路径 | 作用 | 网页端对应 |
|---|---|---|
| `pyproject.toml` | hatchling 打包，`dependencies = []`、`requires-python >=3.11`：纯数据或协议、零依赖 | 无页面；它是「契约不引入运行时」的物理保证 |
| `am_contracts/__init__.py` | 唯一公共面，导出 21 个符号（`Document`/`DocOp`/`Event`/`Decision`/`Harness`/`GraphSpec`/`Manifest`…），外部只从包根 import | 前后端共享类型的来源 |
| `am_contracts/documents.py` | 把 ADR-0001「文档是唯一事实源，DB 只是索引」类型化：`Document(kind, version, body, meta, segments, status)` 带版本做乐观锁；`Segment(key, deps, inputs_hash, body_hash)` 让 design 的章节、task 的行可按段重算（上游 hash 未变就继承旧文本）；`DocOp` 协议的 `validate`/`apply`/`inverse` 保证可逆 | 工件面板的编辑、审批卡改写并存版本、Ctrl+Z 的撤销栈 |
| `am_contracts/events.py` | 统一事件流的契约（D5）：`Subject`（run / plan）、`EventType` 33 个值与线上 type **逐字一致**、`TERMINAL_EVENTS` 定两个主体的终态、`namespace_of()` 由前缀推命名空间、`StreamEvent` 是信封本体、`TOKEN_EVENT`/`TOKEN_SUMMARY_EVENT` 一处定义；`Decision(actor, action, reason_code)` 专记「为什么重跑」 | 运行页「事件」流、计划生成进度、门卡片、断线重连 |
| `am_contracts/harness.py` | 执行内核唯一接口：`Harness` Protocol 三方法 `execute`/`resume`/`recover` + 三条硬约束（幂等、不持业务判断、resume 只处理门放行不做重算）；`NodeInvocation` 字段与旧 `NodeContext` 一一对应；`NodeResult` 只回 `artifact_kind`/`version` 不回正文；`GateDecision` 驳回必须带 `target_node` 才能算级联 | 节点状态、通过/驳回按钮、`/metrics` |
| `am_contracts/versions.py` | `content_hash`/`file_hash` 取 sha256 前 16 位；`Snapshot(uri, rev)` 规定评审只接受可重新物化的引用；`Manifest` 把工件版本、代码快照、attempt 缝成一条链，`input_fingerprint()` 供失效传播判断「是否真的需要重跑」 | 工件版本历史与回退 |
| 测试 | 无 `tests/`，靠 mypy strict、importlinter 与消费方用例兜底 | — |

### 4.2 `packages/py/harness/`

| 路径 | 作用 | 网页端对应 |
|---|---|---|
| `pyproject.toml` | `am-harness` 唯一依赖 `am-contracts`（`[tool.uv.sources] am-contracts = { workspace = true }`），落实 harness → contracts 单向依赖 | — |
| `registry.py` | 单内核注册表（D1）：进程级 `AM_KERNEL`（缺省 `langgraph`，P0-1 S3 已切）由 `kernel_name()` 解析、`get_kernel()` 构造，`get_harness(name)` 留给显式取实现与测试替身；**写错或选到未注册实现直接抛 `HarnessError`，不回落**——内核是契约不是开关，事故不许藏在 warning 里；按 run 的灰度已随双内核一起删除 | 无页面，运维开关 |
| `legacy.py` | 适配层而非重构：惰性 `importlib` 取 `app.engine.nodes`（向上找 `backend/app/main.py` 定位 backend）；`execute` 逐字透传 `execute_node`，异常经 `classify_failure` 映到 `ReasonCode`；`resume` 翻成 `orchestrator.decide_gate`（`edit_and_approve → approve`，`delegate` 指向 `POST /api/gates/{id}/delegate`）；`recover` 只报事实不做事 | 现有节点执行与门审批全链路 |
| `langgraph.py` | 用 LangGraph 承载「一次尝试」+ 门挂起：线程号 `f"{run_id}:{node_key}:{attempt_no}"`；门节点先 `interrupt()` 再产生任何副作用；`checkpoint_path` 给值时按调用开关 `AsyncSqliteSaver`（跨 `asyncio.run` 复用会炸在已关闭循环）；`resume` 用 `Command(resume=...)` | 门「挂起—续跑」的持久化路径 |
| `langgraph_graph.py` | `GraphSpec` → DAG 调度层：`FORWARD_KINDS={flow,parallel,join}` 才算依赖（`rework/reject/approve` 参与会成环）；`dependencies()` 对重复 uid、悬空边、自环当场抛 `HarnessError`；`waves()` 静态分层；`dispatch` 用 `Send` 扇出一个 super-step，`max_parallel` 信号量限流，`HALT_STATUSES={failed,cancelled}` 即停止派发 | 运行详情「图」面板的 wave 语义 |
| `dual_run.py` | 对账尺：左边 `run_graph`、右边 `LangGraphHarness` 逐节点，产出 `DualRunReport(same_order, missing, extra, result_diffs, digest_*)`；digest = `sha256(status\|artifact_kind\|summary[:120]\|tokens)[:8]`，`ok` 要求顺序、集合、逐节点摘要全等 | `tools/dual_run.py` 的命令行/CI 对账 |
| `pending_store.py` | 待决门索引落盘：`harness_pending_gates(gate_id PK, run_id, node_key, attempt_no, thread_id, payload_json, created_at)`，UPSERT 只留最新，WAL + 5000ms `busy_timeout`，连接用完即关 | **门列表在 API 重启后仍可点** |
| `tests/`（7 + `conftest.py`） | `test_dual_run`/`test_langgraph_graph`/`test_langgraph_harness`/`test_langgraph_sqlite`/`test_pending_store`/`test_registry_kernel`/`test_task_provider`；`requirements-langgraph.txt` 留一份给「只跑 harness 测试」的场景，同一组依赖**已并入 backend/requirements.txt**（S3 起是运行时依赖，缺包即启动期 `HarnessError`） | CI 的 `harness` job |
| `providers/`（P1-5） | 外部 agent 适配器：`base.py` 目录快照 + NDJSON 归一化 + 杀进程树（Windows 用 `taskkill /T /F`）；`pi.py` 起 `pi -p --mode json` 子进程；`mock.py` 供门 A 的确定性替身；`__init__.py` 注册表 `HARNESS_PROVIDER=pi|mock`（缺省 `pi`，选不到即 `HarnessError`）。**适配器只起进程、解析事件、管超时取消**，不做提示词编排与工具实现 | P1-5 第 4 步把 agent 节点接到这里 |
| 接线现状 | **已接线**（P0-1 S3）：`backend/app/engine/kernel_entry.py` 是唯一装配点，注入 `node_impl`＝`runners.execute_node`，缺省内核 `langgraph`；`harness_bridge` 的 `execute`/`resume`/`harness_name`/`forget` 签名不变、按 run 缓存实例；`checkpoint_path` 仍未传（归 P1-1） | 你现在看到的行为由新内核驱动 |

---

## 5. `specs/`（契约快照与质量基线）

| 路径 | 作用 | 网页端对应 |
|---|---|---|
| `openapi.json` | **不是完整 OpenAPI**，而是路由清单快照 `{"path_count":110,"paths":{"/api/agent-templates":["get","post"],…}}`（367 行 / 6.7KB），由 `tools/openapi_snapshot.py` 导出供 CI 比对 | 无页面；挡住前后端路由漂移，也是 TS types 生成的源 |
| `README.md` | 规矩：只放源不放生成物；规划 openapi/events/workflows/acceptance/fixtures；并说明**模板也是契约**（随手改会让 `GraphSpec` 哈希漂移，双跑失去意义） | — |
| `structure-exceptions.txt` | 结构审计例外表，格式 `路径 \| 上限行数 \| 理由 \| 复核日期`，过期即 `exception-expired`；`--strict` 时报 WARN 而非 PASS，阈值 `max_file_lines = 600`；当前**只有注释 = 零例外** | — |
| `test-baseline.txt` | 单值 `1067`：测试数量基线，`tools/test_count_guard.py` 用它挡「删测试换绿灯」 | — |
| `fixtures/doc-drift/` | 文档漂移三方比对（`task.md` ↔ `tasks` 表 ↔ `plan_tasks`）的黄金样本：`consistent/` 零漂移、`renamed/` 一条 `renamed`（标题改名 id 不变）、`db-extra/` 一条 `id_db_only`；`expected.json` 声明 `runs:3, three_way:3, drift_total:2, by_category:{renamed:1,id_db_only:1}`。`task.md` 行格式带注释块：`- [ ] 实现登录 <!-- id: T1; deps: ; design-section: 2.1; test-cases: TC-01; assignee: dev; wave: 1; status: pending -->` | 无页面，`tools/doc_drift.py` 的只读报告 |

---

## 6. `templates/`（三份流程模板 JSON）

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `sdlc_workflow.json`（`key: sdlc_v1`，13786B） | 固定 SDLC 模板。三层结构：`phases` 9 段（idea→discussion→proposal→review→requirement→design→tasks→execution→delivery）；`automation_levels` L1/L2/L3 按 clarify/roster/consensus/proposal/review/requirement 声明人/程序/模型谁来做；`params` 五组（discussion 9 项含 `rounds_max=20`、`closure_rule`、`proxy_enabled`；review 6 项；confirm 4 项；`gates.max_auto_rejects=2`；`context.compact_at=0.8`/`compact_to=0.5`）；`rubrics` 4 条评审口径。`nodes` **17 个**，边不单列、写在节点 `deps` 里：`idea(PASS) → discuss → gate_proposal(带 routes: skip_review) → review → gate_review → requirement → confirm → gate_requirement → design → gate_design → tasks → taskgraph(parse) → gate_tasks → expand_exec(expand) → verify(unittest) → gate_accept → delivery(changelog)` | `/runs` 的「新建运行」选模板；运行详情「配置」页签展示参数 |
| `group_meeting.json`（`key: group_meeting`，16470B） | 组会模板。同 9 段，但 `nodes` **16 个**：删掉 `gate_accept`（verify 直连 delivery），`design_gate`/`tasks_gate` 在 L1–L3 全为 auto，`rubrics` 多两条，节点 config 多带 `role/instruction/timeout_s/max_attempts`，task 节点指令把任务行注释格式写死为契约 | **`/group/new` 建会向导的骨架**；`/group/:runId` 流水线的五段就来自这里 |
| `sdlc_workflow_release.json`（`key: sdlc_v1_release`，20 节点） | 交付版 SDLC：沿用 `sdlc_v1` 骨架，verify 之后接成 `verify → package(发布包) → {acceptance_map, build_android} → delivery → gate_accept`，新增 phase `release`；`package` 的 config 写 `{"mode":"release_package","release":{"version":"0.1.0"}}`，三条 `mode` 经 `engine/nodes/verify.py` 的 `_MODE_TARGETS` 路由到 `release.py` / `acceptance.py` / `android.py` | 新建运行的模板下拉；`gate_accept` 前多两道机器闸 |
| 装载方式 | `backend/app/engine/templates.py:32` 的 `load_definition()` 读 `settings.templates_dir`，`WORKFLOW_FILES = {"sdlc_v1": "sdlc_workflow.json", "sdlc_v1_release": "sdlc_workflow_release.json", "group_meeting": "group_meeting.json"}`；启动时 seed 落库并按指纹判断是否被用户改过 | `GET /api/templates/{template_key}`（`backend/app/api/runs/config.py:36`）→ `frontend/src/api/client/providers.ts:48` 的 `templateDefinition` → `frontend/src/ui/mac/param-field.tsx` 参数表单 + `frontend/src/pages/GroupCreatePage.tsx` 向导 |

> ⚠️ **易混点**：侧栏 `/templates`（`frontend/src/App.tsx:38`）是「**角色**」页，读 `/api/agent-templates`（DB 表），**不是**这三个 JSON。这三个 JSON 是「流程模板」。

---

## 7. `docs/`（文档即事实源）

分层的判据写在 `docs/README.md`：**adr 记取舍、architecture 记现状、guides 记怎么跑、refactor 记要搬到哪**；状态行有固定格式、引用做机械校验（`tools/docs_check.py`）、禁营销词。

| 子目录/文件 | 作用 | 网页端对应 |
|---|---|---|
| `docs/adr/` | `0001-以本地代码为唯一基线`（分支树收敛单主干）、`0002-执行内核边界`（`am_contracts`/`am_harness` 边界与换芯前置条件）、`0003-文档即事实源`（计划与产物以文档为准、DB 退为索引；六条硬约束 + 迁移三步，**未实施**）、`0005-唯一执行内核`（D1 落地：langgraph 侧唯一、装配点 `kernel_entry`、门归后端、取消语义由后端定义）、`0006-harness-换人`（执行内核留下、agent 执行交给外部 CLI，`TaskSpec`/`HarnessResult` 最小契约）、`0007-图的唯一真相`（`plan_graphs.document` 为源、两张行表为投影、`graph_spec` 只导出）、`0008-产物唯一写入口`（三层职责、`writer.py`、`file_writes` 台账、`Artifact.sha256`） | ADR-0003 已部分落地在 `engine/doc_*`，所以任务面板能直接改 `task.md` |
| `docs/architecture/` | `01-系统总览`（四交付面：计划/运行/组会/模板与角色；后端分层；前端结构；两条请求路径）、`02-运行模型`（run 状态机、调度循环与并发闸门、节点执行契约、门裁决 human/program/model、产物版本、恢复语义）、`03-会议式流程`（discussion/review/confirm 三协议分工、回合结构、组会与前端对应面、一轮时序）、`04-节点与角色体系`（节点类型 catalog、六类别十二原语、注册表与分派、`type` 与 `type_key` 双写、55 份角色契约） | **写页面功能说明时应先读这四篇**——它们就是「网页端实际启动后的功能」的文字版 |
| `docs/guides/` | `01-本地开发与运维`（两条启动路径、运维脚本表、数据目录、环境变量、故障排查）、`02-测试与质量门`（测试分层与覆盖率地板、门清单、结构审计与不稳定点）、`03-工程约定`（事务与写库、状态值、命名、**打桩点即契约**、提交与 PR）、`04-single-task-workflow`（一个对话只做一件事的六动作） | 你按 `am start` 起网站、按 `npm run test` 验改动 |
| `docs/refactor/` | `README`（五条不变量、目标形态、模块契约、P0–P6、结束判据）、`01-目录映射`（现有文件→目标位置逐项映射 + 搬迁顺序 9 步：`config/storage/records/db → packages/py/core`；`models/ → llm/`；`tools/ → toolkit/`；planner+plan_compile → domains/plans；artifacts+versioning → domains/artifacts；roles+handlers+catalogs → domains/roles；**meeting/\* → domains/meetings（解锁点）**；engine/\* → harness+domains/workflow；api/\* → apps/api+domains/\*/service.py）、`02-执行方案`（W1–W6 六批排期、每刀判据、度量看板、待拍板四件事）、`w4d-step3-task-copy-assessment.md` | 无页面；解释「为什么现在 `meeting/` 是最难搬的一块」 |
| `docs/refactor/backlog/`（13 篇） | `P-01`、`Q-01`（测试计数漂移 983 vs 1053）、`Q-02`、`Q-03`、`W4-01..04`、`W5-01..05`（含 `W5-01-bridge-wiring`：harness 已摆好但未接线）、`README` | 无页面；现存已知欠账都在这里 |

---

## 8. 运行期产物：`data/`、`runs/`、`logs/`、`assets/`（均不入库）

### 8.1 `data/`

| 文件 | 作用 | 网页端对应 |
|---|---|---|
| `am.db`（1.4MB） | SQLite 主库（`settings.db_url` 默认 `sqlite:///data/am.db`）：runs/nodes/gates/artifacts 索引/meetings/plans/agent_templates/providers/app_settings（含 `storage_root`）。**文档是事实源，它只是索引** | **全部列表页与运行详情的数据来源**；`tools/{gate_report,run_report,doc_drift}.py` 只读打开它 |
| `harness_checkpoints.sqlite`（40KB） | `LangGraphHarness(checkpoint_path=…)` 的默认落点，同库存 checkpointer 的 `checkpoints`/`writes` 与 `harness_pending_gates`。**装配时未传 `checkpoint_path`**（`kernel_entry._build_kernel`），此文件来自本地跑 harness/dual_run | 无页面；P1-1 接上 `checkpoint_path` 后重启续跑就靠它 |
| `secret.key`（44B） | Fernet 密钥，`backend/app/llm/crypto.py` 用它加解密模型 API Key（`AM_SECRET_KEY` 可覆盖，缺文件自动生成）。**丢了就得重填所有供应商 key** | `/providers` 密钥框的脱敏显示与保存 |

### 8.2 `runs/`（每次运行一个目录）

约定 `<root>/<run_id>/{artifacts,records,workspace,logs}`（`RUN_SUBDIRS` 见 `backend/app/storage.py:25`）；根目录可在 `/settings` 改（`app_settings.storage_root`），**改后只影响之后的读写**。

| 子目录 | 内容 | 网页端对应 |
|---|---|---|
| `artifacts/` | 工件正文：每次写 `{kind}.md`（当前版）+ `{kind}.v{version}.md`（历史），另有 `*.ledger.json` 决策点账本。写者：各 runner（dev/verify/review/delivery）+ `release` / `acceptance` / `android` / `cost` 四个派生模块 + docstore | 运行页「工件」面板、门卡片读 active 版 |
| `records/` | 组会记录：`meeting-N.md`/`.jsonl` 发言全文、`gates.md`/`gates.json` 门账本、`README.md` 人读索引、`.index.json`（文件名→sha1，判断是否被外部改）；每次发言/门决定后同步 | 组会页记录区与交付页文件统计；接口 `/api/group-meetings/{run_id}/records/*` |
| `workspace/` | 节点隔离工作区：dev 写 `task_T1.py`，verify 在里面跑 `python -m unittest discover`，`Toolbox._safe_path` 把读写锁在根内；`package` 产 `dist/`（zip + SHA256SUMS + RELEASE.md），`workspace_git` 在里面建 `.git`（逐节点提交 + `orchestrator/<run_id>` 分支） | 前端不直接浏览，只经 review/verify 摘要呈现；`/settings` 显示占用 |
| `frozen/`、`export.bundle` | 熔断冻结现场（`<node>-attempt<n>/FREEZE.json`、`MANIFEST.jsonl`、`<node>-last-output.txt`）与整仓快照 bundle（`backend/scripts/export_run.py` 导出） | 无页面；事故复盘与交付拷走用 |
| `logs/` | 附加日志。`logs_dir()` 已定义但**无写入点**，现有 run 目录里也没有该子目录——属预留 | 无 |

**实例对照（帮你建立「目录不是每个 run 都齐全」的直觉）**

- `runs/1119b3b84182`：完整 SDLC run——`artifacts` 20 个文件（idea/proposal/discussion/review/requirement/design/task/changelog 及 `.vN` 历史）、`records` 三场会 + 门账本 + README、`workspace` 4 个 py。
- `runs/a29a973e64b7`：`artifacts/idea.md` + `idea.v1.md` + `idea.v2.md`；`records/.index.json`、`gates.json`、`gates.md`、`meeting-7.jsonl`(61KB)、`meeting-7.md`(58KB)、`README.md`。
- `runs/ee027cdc6ec1`：**失败的组会 run**，只有 `records`（`gates.json` 一条 open 门，feedback「不支持的节点类型：ENTRY.START」）——说明四个子目录是按 run 类型自然生长，不是每个都齐。

### 8.3 `logs/`（运维日志，`am logs` 读这里）

| 文件 | 内容 |
|---|---|
| `api.log` | uvicorn access log：每个 `/api/*` 请求、SSE 长连接 |
| `api.err.log` | 后端 stdout/stderr：启动横幅、节点类型 seed（「新增 0 / 升级 0 / 保留 72」）、traceback |
| `gateway.log` | 三行启动横幅（对外 `8099` / api `18099` / web `15173`） |
| `web.log` | Vite ready 与 `HMR update` |
| `supervisor.log` | 重起审计流：`change detected` → restart → pid → 退出码 |
| `run.json` | **状态契约**：`mode`/`ports`/`pids`/`url`/`ready`/`phase`/`startedAt` |
| `supervisor.pid` | 当前守夜人 PID |
| `*.err.log` | 对应进程的错误流 |

### 8.4 `assets/`

`app.ico`（Windows 应用/启动器图标）、`launcher.png`（启动器品牌图）。全仓 grep **无代码引用**，只有 `docs/refactor/01-目录映射.md:84` 把 `assets/` 映射到 `apps/web/public/assets/`；`backend/app/main.py:79` 的 `/assets/` 是 SPA 构建产物前缀，与本目录无关。→ **发布/品牌资源，没有对应页面。**

---

## 9. 非入库目录与本机脚本

| 路径 | 作用 | 备注 |
|---|---|---|
| `_bak/` | 本机一次性归档。`.work/`（`deps.py`、`hmr-probe.mjs`）、`data/`（旧 `am.db` + `secret.key`）、`docs-legacy/`（29 项历史设计文档，`README` 已声明废弃）、`logs/`（38 份旧日志与抓包）、`orphan-worktrees-20261203/`（5 个孤儿 worktree `aw-w1g/w1h/w1i/w1l/w2d2`）、`runs/`（16 条旧 run）、`tmp/`（空）；另有 `db_models_original.py`、`deleted-remote-branches.txt`（11 条被删远端分支→sha） | `.gitignore` 内；`tools/structure_audit.py` **显式跳过**它，所以再胖也不挡 CI |
| `_diag/` | 数据库与供应商探针：`dump.py`（只读列全表 + 列 + 行数，抽样 providers/model_entries/group_meetings）、`dump2.py`（抽样 provider_configs/meetings/runs/最近 20 条 node_attempts）、`pick.py`（打印 facilitator/architect/qa/judge 四角色模型候选与首选 provider）、`probe.py`（非流式探活「只回复 OK」）、`probe_stream.py`（真实供应商流式探活，`kind` 计数、usage、health 是否置 `down`）、`fixtures` | 一次性取证，硬编码 `data/am.db` 与 `run_id`，**不入 CI** |
| 根 `tmp_events.py` | 倒序取某 run 某节点的 12 条 events payload | 同性质：调试完就该删的一次性脚本 |
| 根 `tmp_tables.py` | 列 `sqlite_master` 全部表名 | 同上 |
| 根 `tmp_turns.py` | 按 `kind` 统计 `meeting_turns`、抽样 `stance` 发言、打印 `conversation_messages` 列 | 同上 |
| `.venv/` | Python 虚拟环境 | 不入库 |

---

## 10. 页面 → 目录反向索引（查「改这个按钮要动哪」）

| 页面 / 面板 | 前端 | 后端 | 落盘 |
|---|---|---|---|
| `/group` 组会列表 | `pages/GroupListPage.tsx`、`ui/mac/group-list.css` | `api/group_meetings/views.py`、`db/models/runs.py`+`meetings.py`、`engine/run_status.py` | — |
| `/group/new` 建会向导 | `pages/GroupCreatePage.tsx`、`pages/group-create/`、`ui/mac/param-field.tsx`、`ui/mac/group-wizard/*.css` | `api/group_meetings/create.py`、`templates/group_meeting.json`、`engine/run_create.py`、`engine/roster.py`、`api/team.py`、`llm/pool.py` | `runs/<id>/` 初建 |
| `/group/:runId[/:stage]` | `pages/GroupPage.tsx`、`pages/group/`、`ui/mac/{chat-stream,group-monitor,group-stage-bar,meeting-labels,meeting-roles,checkpoint-card}.tsx`、`ui/mac/group/*.css` | `api/group_meetings/{views,stage,points,plan}.py`、`meeting/**`、`conversation/**`、`artifacts/store.py`、`api/gates.py`、`records.py` | `records/*`、`artifacts/*` |
| `/plans` 计划列表 | `pages/PlansPage.tsx`、`pages/plans/CreatePlanSheet`、`ui/mac/plans.css` | `api/plans/crud.py`、`db/models/plans.py` | — |
| `/plans/:id` 编排工作台 | `pages/PlanPage.tsx`、`pages/plan/**`、`ui/mac/graph/**`、`ui/mac/{role-panel,run-node-inspector,node-type-picker}.tsx`、`ui/mac/team/plan-team-panel.tsx`、`ui/mac/plan/*.css` | `api/plans/{structure,graph,snapshots,generation,commit}.py`、`engine/{planner,plan_graph,plan_compile,plan_commit,stream}.py`、`engine/plan_generation/**`、`engine/team/**`、`api/tasks.py` | `artifacts/task.md` |
| `/runs` 运行列表 | `pages/RunsPage.tsx`、`ui/mac/run-config-form.tsx`、`ui/mac/runs.css` | `api/runs/{crud,config}.py`、`engine/templates.py` | — |
| `/runs/:id` 运行详情 | `pages/RunPage.tsx`、`pages/run/`、`ui/mac/{meeting-pane,checkpoint-card,run-node-inspector,run-format}.ts(x)`、`ui/mac/graph/`、`store/runStore.ts` | `api/runs/{crud,events,control,metrics,review,materials}.py`、`api/nodes.py`、`engine/{orchestrator,events,gates,judge,node_actions,usage}.py` | `runs/<id>/**` 全部 |
| `/providers` 供应商 | `pages/ProvidersPage.tsx`、`pages/providers/**`、`ui/mac/providers/*.css` | `api/{providers,model_entries}.py`、`llm/pool.py`、`llm/crypto.py`、`llm/health.py`、`llm/providers/**` | `data/secret.key` |
| `/templates` 角色 | `pages/TemplatesPage.tsx`、`pages/templates/**` | `api/agent_templates.py`、`db/models/templates.py`、`engine/roles/catalog/**` | — |
| `/node-types` 节点类型 | `pages/NodeTypesPage.tsx`、`pages/node-types/**`、`ui/mac/node-type-picker.tsx` | `api/node_types.py`、`engine/node_types/**`、`engine/node_types/catalog/**` | DB `node_types` 表 |
| `/analytics` 统计 | `pages/AnalyticsPage.tsx`、`ui/mac/analytics-charts.tsx`、`ui/mac/analytics.css` | `api/analytics/**`、`extras/analytics.py`、`engine/usage.py` | — |
| `/settings` 存储目录 | `pages/SettingsPage.tsx`、`api/storage.ts`、`ui/mac/storage.css` | `api/storage.py`、`storage.py`、`records.py` | `app_settings.storage_root` |
| 全站外壳 | `ui/mac/{Shell.tsx,nav.ts,kit.tsx,tokens.css,kit/*,crumbs.tsx,confirm.tsx,split.tsx,icons.tsx}`、`App.tsx`、`main.tsx`、`ErrorBoundary.tsx` | `main.py`（SPA 回退）、`api/client/core.ts` | — |

---

## 11. 三条点击链路（把目录串起来看）

**① 你在 `/group/new` 点「完成」**
`GroupCreatePage`（`pages/group-create/model.ts` 的 `STEPS`）→ `api.createGroupMeeting`（`api/client/groups.ts`）→ `POST /api/group-meetings`（`api/group_meetings/create.py`）→ `engine/run_create.py`（校验 + 建 run/task/node + 落盘）→ `templates/group_meeting.json` 的 16 个节点被固化 → `orchestrator.start()`（`engine/flow/scheduling.py`）→ 首个节点 `execute_node`（`engine/nodes/dispatch.py`）→ 会议节点进 `meeting/runner.py`。

**② 你在 `/group/:runId` 看一条发言出来**
`GroupPage` 先 `GET /group-meetings/{id}`（一次拿全流水线）→ 之后 `GET .../turns?since_seq=` 增量 → 后端 `meeting/calls.py: speak()`（拼上下文 ← `conversation/builder.py` → 调模型 ← `llm/pool.py` + `adapters` → 结构化校验与 JSON 修复）→ 落 `meeting/store.py` + `records.py` 写 `records/meeting-N.md/.jsonl` + `events.py` 推 `meeting_turn` → 前端 `chat-stream.tsx` 渲染、`group-monitor.tsx` 更新收敛/轮次/消耗。若这一步是确认点，`checkpoints.py` 把确认点挂到门上 → `checkpoint-card.tsx` 出现作答卡。提交时 `POST /api/gates/{id}/{approve|reject}` 决定门；门若已被处理（重复点击/并发/崩溃前已裁决），后端回 **409 + 门的最新快照**，前端据此重取而不是停在旧页面上。

**③ 你在 `/plans/:id` 点「创建运行」**
`PlanPage` → `api.commitPlan`（`api/client/plans.ts`）→ `POST /api/plans/{id}/commit`（`api/plans/commit.py`）→ `engine/plan_commit.py: commit_plan`（模式 `save` 只存库、`run` 才起跑）→ 写 `Run/Task/Node`（`db/models/runs.py`）→ `orchestrator.start()` → 同一套调度；提交前还会跑 `POST /plans/{id}/validate`（`api/plans/generation.py` 的 validate）把成环/缺依赖/章节不可追溯挡下来、覆盖率不足只警告 → 前端 `plan/derive` 的 30+ 纯函数把这些数据摊成画布节点、任务小格与阶段列。

---

## 12. 三句话总结

1. **`backend/app` 是脑**：`api/` 收、`engine/` 决、`meeting/` 谈、`db/`+`storage.py`+`records.py` 记。
2. **`frontend/src` 是脸**：`pages/` 定页面、`ui/mac/` 出皮肤与画布、`api/` 一个出口、`store/` 一个 SSE 缓冲。
3. **`packages/py` + `specs` + `tools` 是护栏**：契约锁字段、快照锁路由、七道 CI 门锁结构——你之所以能放心改一个按钮，是因为它们会在你改坏时先叫。
