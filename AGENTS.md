# AGENTS.md

> 这是本仓库的 **Agent 操作手册**，不是 README 的复述。
> 目标：让一个刚接手的编码 Agent 在 10 分钟内知道「这是什么、怎么跑、改哪里、不能碰什么、怎么证明改对了」。
>
> **最后校准**：2026-12-07，分支 `main`，代码基线 `99269bc` + 当前未提交工作区。
> 仓库在快速演进，**数字、行号、未提交状态都会漂**。本文只把稳定的事实和规则写死；具体数字以你实跑的命令为准。
> 如果本文与代码/测试冲突：**以代码和测试为准**，并在同一个 PR 里修正本文。

---

## 目录

1. [先读这一页](#1-先读这一页)
2. [项目是什么、不是什么](#2-项目是什么不是什么)
3. [心智模型：一场 Run 如何运转](#3-心智模型一场-run-如何运转)
4. [组会：项目的主入口](#4-组会项目的主入口)
5. [计划工作台：从图到 Run](#5-计划工作台从图到-run)
6. [执行内核：节点、门、重试、Harness](#6-执行内核节点门重试harness)
7. [数据与真相：SQLite、产物、文档](#7-数据与真相sqlite产物文档)
8. [代码地图](#8-代码地图)
9. [本地启动与调试](#9-本地启动与调试)
10. [验证矩阵：改什么、跑什么](#10-验证矩阵改什么跑什么)
11. [工程规范（硬约束）](#11-工程规范硬约束)
12. [当前工作区实况](#12-当前工作区实况)
13. [常见坑](#13-常见坑)
14. [推荐阅读顺序](#14-推荐阅读顺序)
15. [Agent 交付清单](#15-agent-交付清单)

---

## 1. 先读这一页

### 1.1 五句话认识项目

1. **AM-Workflow 是一个本地单人的「多智能体软件研发工作流」Web 应用**：把一句想法，经过组会讨论、方案、需求、设计、任务拆分、并行开发、验证、交付，跑成一条可人工审批的节点图。
2. **引擎拥有控制流，模型只是节点**：下一步走哪里、要不要重试、何时停，由后端编排器决定，不由模型自述。
3. **人工审批是一等公民**：方案门、评审门、需求门、设计门、任务门都是 `HUMAN_GATE`；门不开，下游不 ready。
4. **完成由证据判定**：`done` 不是模型说完成，而是验证/评审/产物/门共同给出的结果。
5. **它是单机工具，不是多租户 SaaS**：默认只监听 `127.0.0.1`，没有登录、权限、CSRF、限流；不要把它暴露到公网。

### 1.2 30 秒上手

```powershell
# 仓库根目录
.\am.cmd status          # 看是否已启动、端口、各进程状态
.\am.cmd start           # 自动选择 dev/prod；首次会装依赖
.\am.cmd url             # 打印访问地址
.\am.cmd logs api -n 100 # 看后端日志
```

- 默认对外入口：`http://127.0.0.1:8099`
- 后端 API 直连端口：通常是 `18099`（`AM_PORT + 10000`）
- Vite dev 端口：通常是 `15173`（`5173 + 10000`）
- 端口被占用时会自动顺延，**不要硬编码端口**，用 `am status` / `am url`。

### 1.3 第一次改代码前必须知道

- 跑后端测试必须 `cd backend`，否则 `pytest.ini`、`conftest.py` 不生效。
- 虚拟环境在仓库根 `.venv`；显式用 `..\.venv\Scripts\python.exe` 最稳。
- 写数据库只走 `session_scope()`；不要在业务代码里 `commit()`。
- 不要新增第 8 个 run 状态；不要发明事件名；不要绕过结构审计。
- 改代码要在同一个 PR 改对应文档；改 bug 要加回归测试。
- 这个工作区当前是脏的（有未提交改动），**不要回滚、覆盖或格式化别人的改动**。

---

## 2. 项目是什么、不是什么

### 2.1 它是什么

| 维度 | 事实 |
|---|---|
| 形态 | 本地 Web 应用：FastAPI + SQLAlchemy + SQLite + React 18 + Ant Design 5 |
| 使用者 | 单人、本机、可信环境 |
| 核心对象 | `Plan`（设计态图）→ `Run`（执行态）→ `Node` / `Attempt` / `Gate` / `Artifact` |
| 主入口 | 组会（`/group`）、计划工作台（`/plans`）、运行详情（`/runs/:id`） |
| 会议 | 一场组会 = 一个 `Run`；`MEETING` 节点内部跑讨论/评审/确认协议 |
| 执行 | 默认 `legacy` 编排器；可选 LangGraph harness，经桥接层接入 |
| 交付 | `delivery` 节点产出 changelog；配置 GitHub 后提交分支、开 PR、发 release |
| 数据 | `data/am.db` + `runs/<run_id>/` + `docs/`；默认都被 git 忽略 |

### 2.2 它不是什么（避免常见误解）

- **不是聊天工具**：组会不是自由聊天，发言有角色、轮次、立场、共识和确认点。
- **不是「一键生成完整系统」**：模型产出必须经过验证、评审和人工门；失败会重试、返工或升级。
- **不是低代码平台**：节点图是执行图，不是给业务人员拖拽的通用表单引擎。
- **不是多租户/多人协作服务**：没有用户体系、租户隔离、权限模型。
- **不是纯 LangGraph 应用**：LangGraph 只是可选执行后端；默认路径不依赖它。
- **不是微服务**：单进程 FastAPI + 单 SQLite；不要加 `--workers`。

### 2.3 五个设计原则（读代码时反复用到）

1. **控制流归引擎**：`Orchestrator` 决定 ready、并发、重试、门、终止；`NodeRunner` 只负责执行一个节点。
2. **模型是节点**：LLM 返回文本/结构化结果，引擎把它翻译成 `NodeResult`；模型不能直接改状态机。
3. **人工门一等公民**：门是持久化实体，不是前端弹窗；进程重启后仍能恢复。
4. **证据判定完成**：`VERIFY`、`REVIEW`、`ARTIFACT`、`GATE` 共同构成完成条件；不要用「模型说完成了」代替。
5. **文档是事实源（进行中）**：ADR 0003 的目标是「文档为真相、DB 为索引」；当前是过渡期，任务文档这条线已开始反转，其他产物仍以 `Artifact` 记录为准。

---

## 3. 心智模型：一场 Run 如何运转

### 3.1 一张图

```
浏览器 (React 18)
   │  /api 同源请求（dev 走 Vite proxy）
   ▼
FastAPI (backend/app/api)
   │
   ├── Orchestrator ──► NodeRunner ──► LLM / Toolkit / Verify / Review / TaskGraph / Meeting
   │        │                  │
   │        │                  └──► Artifact / Records / Events
   │        │
   │        └──► Gate（人工 / 程序 / 模型评审）
   ▼
SQLAlchemy ──► SQLite (data/am.db)
   +
runs/<run_id>/{artifacts,records,workspace,logs}
```

### 3.2 关键对象

| 对象 | 一句话 | 代码 |
|---|---|---|
| `Plan` | 设计态的计划图：节点、边、任务、快照 | `backend/app/db/models/plans.py`、`backend/app/api/plans/` |
| `Run` | 一次执行实例；节点在创建时快照，模板后续修改不影响它 | `backend/app/engine/run_create.py` |
| `Node` | 运行图里的一个节点；状态只有 6 个 | `backend/app/db/models/runs.py` |
| `Attempt` | 一个节点的某次尝试；超时/失败会产生新 attempt | 同上 |
| `Gate` | 人工/程序/模型裁决点；`open` 时阻塞下游 | `backend/app/engine/gates.py` |
| `Artifact` | 产物元数据/状态/版本在 DB，正文与版本文件在磁盘；两边必须成对 | `backend/app/artifacts/store.py` |
| `Meeting` | 组会实体；与 `Run` 1:1 关联，另存参会人/发言/确认点 | `backend/app/db/models/meetings.py` |
| `PlanSnapshot` | 计划校验通过后的不可变快照；commit 只取最新有效快照 | `backend/app/db/models/plans.py` |

### 3.3 Run 的七个状态（唯一口径）

```
created → running → waiting_human → running → ... → finished
                 ↘ paused ↗
                 ↘ failed / stopped
```

| 状态 | 含义 | 备注 |
|---|---|---|
| `created` | 已创建，尚未开跑 | 启动时会被 recover 重新拉起 |
| `running` | 调度中 | |
| `waiting_human` | 等人工门/会议确认点 | 门不开，下游不 ready |
| `paused` | 用户暂停 | **暂停位优先**：非终态写入不能覆盖它 |
| `finished` | 全部节点 done/skipped | 终态 |
| `failed` | 节点 fatal 失败/预算超限/死锁 | 终态 |
| `stopped` | 用户停止 | 终态 |

- 定义在 `backend/app/engine/analytics.py` 的 `RUN_STATUSES`；终态在 `backend/app/engine/run_status.py` 的 `TERMINAL`。
- **不要新增 `completed`、`ready`、`success` 等第 8 个 run 状态。** 前端 `RunStatus` 必须与后端同集。
- 所有 run 状态写入走 `set_run_status()`；它用条件 `UPDATE` 保证 `paused` 不被旧会话覆盖；终态永远可写。
- 例外只有 pause/resume 两个接口本身。

### 3.4 一次 Run 的生命周期

1. **创建**
   - 模板（`templates/group_meeting.json` 或 `templates/sdlc_workflow.json`）→ 实例化 `Node`/边。
   - 写 `idea` 产物、发事件、`orchestrator.start(run_id)`。
   - 计划提交（commit）还会写 `plan_id`/`plan_version`/`definition_hash`，并生成 `dev_*`、`verify`、验收门等节点。
2. **调度循环**（`backend/app/engine/orchestrator/scheduling.py`）
   - 终态退出；`paused` 轮询等待；`open` 门把节点置 `waiting_human`。
   - 计算 ready：依赖只认 `done`/`skipped`；按 `wave` 成批；空 ready 时退避，全部完成则 `finished`，有失败则 `failed`，长时间无进展则死锁失败。
   - 用 `asyncio.Semaphore` 限制全局并发（`AM_NODE_CONCURRENCY`，默认 4，跨 run 共享）。
3. **节点执行**
   - 每个节点一条 `Attempt`；`execute_node()` 按 `type_key` 分发。
   - 超时 `AM_NODE_TIMEOUT_S`（默认 900s）；失败按 equal jitter 重试（3s 起、60s 封顶、默认 3 次）。
   - 预算按 token 扣减；`BudgetExceededError` 视为 fatal，不走普通重试。
4. **门**
   - 人工节点、失败升级、打回升级三条路径都会 `request_gate()`。
   - 同一节点只保留一扇 `open` 门；裁决者可以是 `program`、`model:<id>` 或人工。
   - `reject` 必须带 `feedback` + `target_node`；目标及其下游级联重置，形成返工。
5. **完成**
   - 所有节点 `done`/`skipped` → `finished`；节点 fatal 或预算超限 → `failed`；用户停止 → `stopped`。
6. **恢复**
   - 启动时 `orchestrator.recover()` 扫描 `created`/`running`/`waiting_human`。
   - 没有回执的 `running` attempt 标 `failed`，节点回 `pending`；`waiting_human` 只补缺失的门。
   - **内存态重启即丢**：`_tasks`、信号量、事件订阅、SSE 连接、计划生成任务都不持久化；门和会议是持久化的。

### 3.5 节点结果协议

`execute_node()` 返回 `dict`，引擎只认这些键：

| 键 | 含义 |
|---|---|
| `suspended=True` | 节点挂起，等人工/会议确认点 |
| `reroute={...}` | 定点回流量：目标节点 + 反馈 |
| `verdict="block"` / `"rework"` | 评审/验证结论，触发门或返工 |
| `restore_to=...` | 恢复到某个检查点 |
| 无上述键 | 视为 `done` |

不要在返回值里塞引擎不认识的「完成标志」；需要新增语义时，先改 `backend/app/engine/runners` 和测试。

---

## 4. 组会：项目的主入口

### 4.1 一场组会是什么

- 前端 `/group/new` 是四步向导：基本信息 → 参会人 → 议题与材料 → 确认。
- 提交后 `POST /api/group-meetings`，后端用 `group_meeting` 模板创建一条 `Run`，同时创建 `Meeting`。
- 所以：**组会 = 一种 Run**；`run_id` 是主键，`meeting_id` 是附属实体；组会页面只是把 Run 的节点投影成「阶段」。
- 组会模板只有 16 个节点；`sdlc_workflow` 模板 17 个，多一道 `gate_accept`。不要照搬 README 里的「18 节点」。

### 4.2 组会阶段

`backend/app/api/group_meetings/stage.py` 把节点状态投影成 12 个阶段：

| 阶段 | 关键节点 | 用户看到什么 |
|---|---|---|
| `idea` | `idea` | 想法/目标 |
| `discuss` | `discuss`（MEETING） | 多角色讨论、立场、共识 |
| `proposal` | `gate_proposal` | 方案门：人批准/打回 |
| `review` | `review`（MEETING） | 评审意见、问题清单、结论 |
| `requirement` | `gate_review` → `requirement` → `confirm` → `gate_requirement` | 需求文档与需求门 |
| `confirm` | `confirm`（MEETING） | 需求确认会 |
| `design` | `design` → `gate_design` | 设计文档与设计门 |
| `tasks` | `tasks` → `taskgraph` → `gate_tasks` | 任务清单、任务图、任务门 |
| `exec` | `expand_exec` → `dev_*` → `verify` | 并行开发与验证证据 |
| `delivery` | `delivery` | changelog、交付证据、可选 GitHub 交付 |

注意：

- `group_meetings/stage.py` 里混入了 `completed` 和 `ready` 两个越界 run 状态（`FINISHED_RUN_STATUSES` / `RUNNING_STATUSES`）。这是已知 bug，**不要照抄**；修它时补测试。
- 组会模板没有 `gate_accept`，`verify` 之后直接进 `delivery`；`sdlc_v1` 才有验收门。

### 4.3 会议内部怎么跑

- 会议协议在 `backend/app/meeting/protocols/`：`discussion`、`review`、`confirm`。
- 每个 `MEETING` 节点进入时：
  - 没有会议 → 新建；
  - 有未处理反馈 → 续开；
  - 会议进行中/等待返工 → 续跑；
  - 挂起且确认点已裁决 → 读决定续跑；
  - 挂起且确认点仍开 → 保持等待；
  - 已完成/确认点被重置 → 归档旧会议、新建。
- `MeetingSession` 提供 `speak`、`speak_many`、`open_checkpoint`、`decision` 等入口；`StepResult.action` 只有 `advance` / `suspend` / `reroute` / `done`。
- 协议的结构归一优先于报错：编号表态、JSON 字符串、单对象、缺 `index` 都会先归一；单人发言失败会整批重问、再逐人重问，仍不合格记「需要更多信息」而不是拖垮整步（ADR 0005）。
- 会议数据在 `meetings`、`meeting_participants`、`meeting_turns`、`decision_points`、`meeting_interventions` 五张表。

### 4.4 人工怎么介入

- 门外：运行详情/组会页的 gate 卡片批准/驳回；驳回必须写意见并选回流目标。
- 会议内：确认点（clarify / roster / consensus / escalation）也是 gate；主持人可裁决、可授权、可接受现状。
- 暂停/恢复：`/runs/:id` 的 pause/resume；暂停期间改图/改配置是允许的，但不要直接写 `run.status`。
- 用户带反馈重试：会进入会议或节点的 feedback 通道，由协议在入口消费；每条反馈只处理一次。

---

## 5. 计划工作台：从图到 Run

### 5.1 Plan 是什么

- `Plan` 是设计态的图：`plan_nodes`、`plan_edges`、`plan_tasks`、`plan_snapshots`。
- 前端 `/plans` 列表、`/plans/:id` 画布；画布用 `@xyflow/react`，纯展示层在 `frontend/src/ui/mac/plan/`。
- 生成计划是后台任务：`POST /api/plans/{id}/generate` 置 `generating`，`asyncio.create_task(generate_plan(...))`，过程通过 `plan_bus` SSE 推送。
- 校验通过才会写 `PlanSnapshot`；**commit 只取最新 `is_valid` 快照**，所以「画布上改过但没校验」不会被提交。

### 5.2 Plan 的状态（与 Run 状态不是一套）

| 状态 | 含义 |
|---|---|
| `draft` | 新建/生成失败后的可编辑态 |
| `generating` | 后台生成中 |
| `validating` | 校验中 |
| `valid` | 校验通过，可提交 |
| `invalid` | 校验失败，需修 |
| `editing` | 用户编辑中 |
| `failed` | 生成失败 |
| `committed` | 已提交为 Run，图锁定 |
| `archived` | 已归档，图锁定 |

- `committed`/`archived` 不能改图；`generating`/`validating` 是忙态。
- 运行中的 Run 会锁计划结构（`api/plans/structure.py` 检查 `Run.status == running`）；要改结构先另存新版本。
- 不要把 Plan 状态和 Run 状态混用；两边常量各自独立。

### 5.3 提交（commit）做了什么

`POST /api/plans/{id}/commit`：

- `mode="save"`：只落快照/版本，不创建 Run。
- `mode="run"`：用最新有效快照创建 Run，生成 `dev_*`/`verify`/验收门节点，写 `design` 产物，启动编排器。
- 提交后 Plan 变 `committed`，Run 带 `plan_id`/`plan_version`/`definition_hash`，用于追溯「这份代码来自哪版计划」。

---

## 6. 执行内核：节点、门、重试、Harness

### 6.1 节点类型

| `type_key` | 作用 | 执行器 |
|---|---|---|
| `PASS` | 起止/占位 | 直接通过 |
| `AGENT` | LLM 角色节点 | `runners/dev.py` 或角色 handler |
| `MEETING` | 讨论/评审/确认会 | `meeting/runner.py` + 协议 |
| `VERIFY` | 跑验证命令、收证据 | `runners/verify.py` |
| `REVIEW` | 评审产物/代码 | `runners/review.py` |
| `TASKGRAPH` | 展开/校验任务图 | `runners/taskgraph.py` |
| `HUMAN_GATE` | 人工/程序/模型裁决 | `engine/gates.py` |

- `DECISION`/`RESTORE`/`CHECKPOINT` 在文档里是预留，不要假设已有完整执行器。
- `dispatch.PENDING` 里有 4 个类型「可见但不可执行」；新增节点类型要同时补 handler、模板、前端图标/文案、测试。

### 6.2 角色

- 角色定义在 `backend/app/engine/roles/catalog.py`，种子在 `seed.py`；约 16 个角色。
- `role_key` 是 snake_case；角色生成的节点类型是两段式 `family.name`（17 个原语 + 角色生成）。
- 角色 handler 在 `engine/roles/handlers/`，通过 `REGISTRY` 注册；`role_key` 找不到时回落 `dev`。
- 团队配置在 `team_configs` / `role_assignments`：默认模型、族默认（judge/exec/plan）、节点 pinned 覆盖。
- 人工角色（如 `host`）走 `is_human_node()`，不要给它们接 LLM。

### 6.3 门

- 三路径：人工节点、失败升级、打回升级。
- `request_gate()` 创建/复用门；同一节点只留一扇 `open` 门。
- `decide_gate()` 是统一裁决入口；`program` 规则、`model:<id>` 评审、人工都走它。
- `reject` 必填 `feedback` 和 `target_node`；级联重置目标及下游，未完成的 attempt 会失效。
- 门状态：`open` → `approved` / `rejected`；前端只展示 `open` 的门。

### 6.4 重试、超时、预算

- 并发：`AM_NODE_CONCURRENCY` 默认 4，信号量挂在事件循环上，**跨 run 共享**。
- 超时：节点配置 `timeout_s` 优先，否则 `AM_NODE_TIMEOUT_S` 默认 900s。
- 重试：`max_attempts` 默认 3；equal jitter，`AM_RETRY_BASE_S` 3s、`AM_RETRY_MAX_S` 60s。
- 预算：`AM_RUN_BUDGET_TOKENS` 默认 1,200,000；超限 fatal，不普通重试。
- 心跳：`AM_HEARTBEAT_S` 15s；`AM_ATTEMPT_STALE_S` 120s；恢复时据此判断 attempt 是否失联。

### 6.5 执行后端：legacy 与 Harness

- 默认 `legacy`：`scheduling.py` 直接走原 `execute_node`。
- 可选 LangGraph harness：`packages/py/harness`，通过 `backend/app/engine/harness_bridge.py` + `harness_adapter.py` 接入。
- `harness_name_for_run()` 读 `AM_HARNESS` 与 `AM_HARNESS_ROLLOUT`（实现名:比例）；坏配置/缺依赖回落 `legacy`。
- 桥接保证同一 `run_id` 的 `execute`/`resume` 用同一个 harness 实例；`resume` 用于门裁决后继续。
- **默认不装 LangGraph**；`langgraph` 只在 `packages/py/harness` 的 extras/CI job 里。不要假设 `import langgraph` 一定成功。

---

## 7. 数据与真相：SQLite、产物、文档

### 7.1 数据库

- 默认 `sqlite:///data/am.db`；`AM_DATABASE_URL` 可覆盖。
- **现状是 `NullPool` + 每会话短连接 + `busy_timeout=30000` + WAL + `foreign_keys=ON`**，不是 README 里写的 `pool_size=1`。并发写靠「短事务 + 上层重试」，不是单连接串行化。
- `SessionLocal` 设了 `expire_on_commit=False`，所以 commit 后对象还能读；但**不要把 ORM 对象带出 `with` 块**，也不要跨请求缓存。
- **没有 Alembic**：`init_db()` 先 `create_all`，再用 `_ensure_columns()` 做「只加列」的兼容演进；已有表加列要同时写 `ALTER TABLE` 和回填；SQLite 改主键只能整表重建（`_drop_legacy_group_tables` 是历史例外，不要模仿）。
- 不要把 SQLite 换成 Postgres 当作顺手重构；连接参数、JSON、`busy_timeout`、测试隔离都绑在 SQLite 上。
- 不要用 `uvicorn --workers N`；编排器、信号量、SSE、内存态都是单进程假设。

### 7.2 文件布局

```
data/
  am.db
  secret.key            # 首次加解密供应商 Key 时懒生成
runs/<run_id>/
  artifacts/            # <kind>.md + <kind>.vN.md（版本文件）
  records/              # task.md、gates.md/json、meeting-*.md/jsonl、README.md、.index.json
  workspace/            # 代码工作区
  logs/                 # run 日志
logs/                   # 服务日志、run.json、last-error.txt、supervisor.pid
```

- `runs/`、`data/`、`logs/` 默认 git 忽略；不要提交运行数据。
- `records/task.md` 是任务执行态文档，8 列；任务端点已开始走文档 op（#124/#125），但**不是所有产物都已文档化**。
- `Artifact` 表记元数据、状态和版本号；正文与 `vN` 版本文件在磁盘；两边必须成对，`set_status` 只改 front-matter 不升版。
- `runs/<run_id>/records/.index.json` 用 sha1 去重；改记录格式时注意别破坏索引重建。

### 7.3 文档真相源的过渡状态（ADR 0003）

- 目标：文档是事实源，DB 只是索引；`DocStore` 是唯一写入口；UI 提交 `DocPatchOp`；索引可全量重建。
- 现状：`FileDocStore` 已实现（hash → 纯函数层 → 临时文件 + `os.replace`，冲突抛 `DocConflictError`），但**尚无完整调用方**；W4 正在接线。
- 因此：
  - **任务文档这条线**：读侧已开始优先信文档（#124/#125），写侧走 task.md op；改任务逻辑要同时看 `task.md` 和 DB。
  - **其他产物**：仍以 `Artifact` 记录 + 磁盘版本为准；不要以为「文档已经是唯一真相」。
  - 改文档格式/章节时，先看 `backend/app/engine/doc_store.py`、`doc_render.py`、`doc_lines.py` 和对应测试。

### 7.4 事件与 SSE

- 事件写在 `events` 表，SSE 推送；支持 `Last-Event-ID` 补发，15s 心跳。
- 事件名是字符串，后端实际发约 45 种；**不要只按 `packages/py/contracts` 的 `EventType`（11 值，重合 4 个）来推断**。
- 新增事件：后端 `emit`、前端 reducer/类型、测试、文档一起改；payload 必须 JSON 可序列化。
- 事件是运行审计线索；排查「run 不动」先看 `events`/history，不只看日志。

---

## 8. 代码地图

### 8.1 后端（`backend/app/`）

| 路径 | 职责 | 什么时候改 |
|---|---|---|
| `main.py` | FastAPI 入口、lifespan、路由注册、SPA 托管 | 加路由/改启动顺序 |
| `config.py` | 所有 `AM_*` 设置 | 加配置项（同步 docs/guides/01） |
| `api/` | HTTP 层：runs、plans、group_meetings、gates、tasks、providers、templates、analytics… | 改接口/契约 |
| `engine/orchestrator/` | 调度循环、门、持久化、恢复、运行时 | 改控制流/状态机 |
| `engine/runners/` | 各节点执行器：dev、verify、review、taskgraph、docs_agent、delivery | 改节点行为 |
| `engine/roles/` | 角色目录、handler、种子、团队运行时 | 加角色/改角色行为 |
| `engine/plan_generation/` | 计划生成 | 改生成逻辑 |
| `engine/plan_graph.py` / `plan_compile.py` / `graph_spec.py` | 计划纯计算层、编译、只读投影 | 改计划图 |
| `meeting/` | 会议运行器、协议、提案、校验、持久化 | 改组会 |
| `llm/` | 供应商/模型/绑定/客户端/流式（不是 ORM） | 接模型 |
| `toolkit/` | Agent 工具：shell、文件、检索、子进程 | 加工具 |
| `artifacts/` | 产物写入、版本、状态 | 改产物 |
| `db/` | 引擎、会话、31 张表的 ORM | 加表/列 |
| `conversation/` | 上下文构建、压缩、telemetry | 改提示词上下文 |

### 8.2 共享包（`packages/py/`）

| 路径 | 职责 |
|---|---|
| `contracts/` | 跨进程/跨实现的协议：NodeInvocation、NodeResult、GateDecision、EventType 等 |
| `harness/` | 可选 LangGraph 执行后端 + 注册表；只依赖 contracts |

### 8.3 前端（`frontend/src/`）

| 路径 | 职责 |
|---|---|
| `App.tsx` | 手写 `page(path)` 路由分发；新增页面要同时改这里和 `ui/mac/nav.ts` |
| `pages/` | 页面容器：group、group-create、plans、plan、run、runs、providers、templates、node-types、analytics、settings |
| `ui/mac/` | 设计系统与展示组件：Shell、nav、tokens.css、kit.css、graph、group、group-wizard、plan、run、providers、team |
| `api/client/` | 唯一 HTTP 出口；`core.ts` 管 base/request/错误，`streams.ts` 管 SSE |
| `api/types/` | 后端 Pydantic schema 的 TS 镜像；改契约两边一起改 |
| `store/` | zustand 状态 |
| `test/` | vitest setup/mocks |

### 8.4 其它

| 路径 | 职责 |
|---|---|
| `templates/` | `group_meeting.json`（16 节点）、`sdlc_workflow.json`（17 节点） |
| `tools/` | 启动器 `am.mjs`、网关、supervisor、守卫脚本、CDP 脚本 |
| `backend/scripts/` | mock provider、e2e demo、setup_real_model、drive_run、smoke_plan |
| `docs/` | ADR、architecture、guides、refactor；`docs/README.md` 是索引 |
| `specs/` | OpenAPI 快照、结构例外、测试基线 |

---

## 9. 本地启动与调试

### 9.1 一键启动（推荐）

```powershell
cd D:\Project\SoftwareProj\TeamWk\am-workflow
.\AM-Workflow.bat        # 或 .\am.cmd start
.\am.cmd status
.\am.cmd url
```

- `am start` 自动判断 dev/prod：有 `frontend/dist` 走 prod，否则 dev。
- `am start --rebuild` 强制重建前端；`--dev` / `--prod` 强制模式；`--no-browser` 不打开浏览器。
- 关掉浏览器页面后网关会自动 `am stop`（默认宽限 30s，有 run 在跑会等它结束）；要常驻用 `--keep-alive`。
- `am stop` 停止全部；`am restart` 重启；`am logs api|web|gateway -n 100` 看日志。
- 端口被占用会顺延；以 `logs/run.json` / `am status` 为准。

### 9.2 手动起后端 + 前端（调试用）

```powershell
# 终端 1：后端
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8099

# 终端 2：前端
cd frontend
$env:AM_API_TARGET = 'http://127.0.0.1:8099'
npm run dev
```

- 后端 cwd 必须是 `backend`；否则相对路径、`pytest.ini`、`conftest.py` 都会错。
- 前端 Vite 固定 `127.0.0.1:5173`，`/api` 代理到 `AM_API_TARGET`。
- 手动跑后端时不要再 `am start`，否则端口/进程会打架。

### 9.3 生产模式

```powershell
cd frontend
npm run build
cd ..
.\am.cmd start --prod
```

- 生产由 FastAPI 托管 `frontend/dist`；改前端后必须重新 build，否则看到旧页面。
- `AM_DISABLE_DIST=1` 时即使有 dist 也不托管，走 dev 指引；排查 404 先看它。

### 9.4 离线验收（不碰真实模型）

```powershell
# 终端 1：mock provider
cd backend
..\.venv\Scripts\python.exe scripts\mock_provider.py --port 8100

# 终端 2：端到端
cd backend
..\.venv\Scripts\python.exe scripts\e2e_demo.py --base http://127.0.0.1:8099 --auto --demo-reject
```

- `e2e_demo.py` 会创建组会、自动批准门、演示一次驳回+返工；适合验收控制流，不代表真实模型质量。
- `setup_real_model.py` 用于配置真实供应商/模型/角色绑定；Key 只进加密存储，不要写进代码或日志。

### 9.5 数据重置

```powershell
.\am.cmd stop
# 备份后再删
Rename-Item data\am.db data\am.db.bak
Remove-Item -Recurse -Force runs\<run_id>
.\am.cmd start
```

- `DELETE /api/group-meetings/<run_id>` 会连带删会议/发言/确认点/目录；优先用它，而不是手删。
- 不要删 `data/secret.key` 除非你准备重新录入所有供应商 Key。

---

## 10. 验证矩阵：改什么、跑什么

### 10.1 命令

```powershell
# 后端（cwd=backend）
cd backend
..\.venv\Scripts\python.exe -m pytest tests\test_gates.py -q          # 目标用例
..\.venv\Scripts\python.exe -m pytest -q                              # 全量，约 6 分钟
..\.venv\Scripts\python.exe -m ruff check app tests

# 前端（cwd=frontend）
cd frontend
npm run typecheck
npm test
npm run build

# 共享包（cwd=仓库根）
.\.venv\Scripts\python.exe -m ruff check packages/py
.\.venv\Scripts\python.exe -m mypy packages/py
.\.venv\Scripts\lint-imports.exe
.\.venv\Scripts\python.exe -m pytest packages\py\harness\tests -q

# 守卫（cwd=仓库根）
.\.venv\Scripts\python.exe tools\structure_audit.py --strict
.\.venv\Scripts\python.exe tools\docs_check.py --strict
.\.venv\Scripts\python.exe tools\import_direction_guard.py --strict
.\.venv\Scripts\python.exe tools\test_count_guard.py
.\.venv\Scripts\python.exe tools\css_prefix_guard.py --strict
.\.venv\Scripts\python.exe tools\openapi_snapshot.py --check
```

### 10.2 改什么 → 至少跑什么

| 改动 | 必跑 | 通过标准 |
|---|---|---|
| 任意后端逻辑 | 目标 pytest + `ruff check` | 相关用例全绿、无新增 ruff |
| 状态机/门/调度 | `test_gates.py`、`test_reroute.py`、`test_recover.py`、`test_run_pause.py`、`test_durability.py` | 状态迁移、暂停优先、恢复、级联重置 |
| 组会/会议协议 | `test_meeting_*.py`、`test_group_meetings_*.py`、`test_discussion_protocol.py`、`test_review_protocol.py` | 发言、确认点、驳回、续开 |
| 计划/图 | `test_plan_*.py`、`test_graph_spec.py`、`test_planner.py`、前端 `plan` 测试 | 生成、校验、快照、提交 |
| 产物/task.md | `test_artifact_*.py`、`test_task_doc_*.py`、`test_doc_*.py` | 单写者、版本、冲突 |
| API 契约 | `openapi_snapshot.py --check` + 前端 `typecheck` | 路径/方法一致、TS 通过 |
| 前端 UI | `npm run typecheck && npm test && npm run build` | 90 个用例全绿、可构建 |
| 文档 | `docs_check.py --strict` | 引用可解析 |
| 结构/拆分 | `structure_audit.py --strict` + `import_direction_guard.py --strict` | 0 失败、无新例外 |
| 测试增删 | `test_count_guard.py` | 不低于 `specs/test-baseline.txt`（当前 983） |

### 10.3 当前基线（2026-12-07 实跑）

| 项 | 数值 |
|---|---|
| 后端用例 | **1074 passed**，359.02s（约 6 分钟） |
| 前端用例 | **10 文件 / 90 用例**，5.45s |
| OpenAPI | 112 条 path，与 `specs/openapi.json` 一致 |
| 结构审计 | 0 失败 / 1 警告 / 3 通过；唯一警告 `PlanPage.tsx` 999 行例外 |
| 文档审计 | 17 份文档、1066 条引用、0 问题 |
| 测试计数基线 | 983（当前 1074） |
| 导入方向 | 2 条契约通过；`dispatch.py` 有 1 处延迟 import 的 INFO |

这些数字会变；**以命令输出为准**，不要把上表当永久断言。

---

## 11. 工程规范（硬约束）

### 11.1 数据库与事务

**必须**

- 所有写库走 `with session_scope() as s:`（`backend/app/db/base.py`）。
- 一次请求/一次操作尽量复用一个会话；多个写操作放同一个 `with`，避免半写。
- 状态迁移用条件 `UPDATE`（如 `WHERE status != 'paused'`），不要「先读再写」。
- JSON 列改内容时整体赋新 dict/list，不要原地改可变对象后指望 SQLAlchemy 跟踪。
- 需要新列：在模型加字段，同时在 `_ensure_columns()` 加 `ALTER TABLE` + 回填；先在 `data/am.db` 的副本上验证。
- 改表结构前备份 `data/am.db`；涉及删表/改主键时写清楚迁移方案。

**不要**

- 在业务代码里 `s.commit()`（`session_scope()` 负责）。
- 在 `with` 块里 `await`（会长时间占连接，SQLite 写锁会放大）。
- 把 ORM 对象带出 `with` 后继续用（即使 `expire_on_commit=False`，关系也可能未加载）。
- 用 `--workers`、多进程写 SQLite。
- 假设「SQLite 是单连接」；现在是 `NullPool` 短连接 + 30s busy timeout。

**为什么**：SQLite 写锁是库级的；长事务/并发写会互相等。项目用短事务 + 条件更新 + 上层重试来避免「暂停被覆盖」「会议发言互等」。

### 11.2 状态机

- Run 只有 7 个状态，Plan 有自己的一套 9 个状态；**两套不要混用**。
- Node：`pending` / `running` / `waiting_human` / `done` / `failed` / `skipped`。
- Attempt：`running` / `done` / `failed`。
- Meeting：`active` / `suspended` / `waiting_rework` / `completed` / `abandoned`。
- Gate：`open` / `approved` / `rejected`。
- 新增状态前先问：能不能用现有状态 + 字段表达？不能的话，后端常量、前端类型、迁移、测试、文档一起改。
- 已知越界：`group_meetings/stage.py` 的 `completed`、`ready`；修它，不要扩散。

### 11.3 事件

- 事件名是契约；后端实际约 45 种，`contracts.EventType` 只有 11 种且重合 4 种，**不要以枚举为准**。
- 新增/改名事件：`engine/events.py` 的 emit 点、前端 reducer、测试、文档同步。
- 事件 payload 必须可 JSON 序列化；不要把 ORM 对象、异常对象、token 塞进去。
- SSE 生成器不持有 DB session；`node_token` 不落库。
- 排查运行问题：先看 `events` 表/history，再看 `logs/`。

### 11.4 配置与密钥

- 所有环境变量 `AM_` 前缀；读取集中在 `backend/app/config.py`。
- 已知例外：
  - `AM_DISABLE_DIST` 在 `main.py` 直接读（决定是否托管 dist）。
  - `AM_AUTO_STOP` / `AM_BYE_GRACE_S` / `AM_IDLE_STOP_S` 在 `tools/gateway.mjs` 读（页面关闭/空闲后自动停服，`am start --keep-alive` 关闭）。
  - `AM_HARNESS` / `AM_HARNESS_ROLLOUT` 在 `packages/py/harness` 注册表读（跨进程实现选择）。
  - `GITHUB_PAT` / `AM_DELIVERY_REPO` / `AM_GIT_HTTP_VERSION` 是交付链路的显式环境变量。
  - `toolkit/registry.py` 透传子进程环境。
- 新增配置：`config.py` 加字段 + 默认值 + `docs/guides/01` 表格 + 需要时 `README`。
- 密钥：供应商 Key 用 Fernet 加密存 DB；`AM_SECRET_KEY` 优先，其次 `data/secret.key`；GitHub token 只从 `GITHUB_PAT` 读。
- **绝不**把 token/Key 写进代码、日志、事件、测试夹具、提交信息；报错信息要脱敏。
- 交付实现里 token 会进本次 `git push` 的 URL（不是 argv），错误信息会抹掉；不要改成明文 argv。

### 11.5 命名、CSS、结构

- 节点类型 key：引擎原语是 `PASS` / `AGENT` / `MEETING` / `VERIFY` / `REVIEW` / `TASKGRAPH` / `HUMAN_GATE`；角色生成的类型用两段式 `family.name`，如 `dev.backend`。不要用裸 `dev` 当类型。
- 角色 key：snake_case；团队配置/节点覆盖都用它。
- 后端 JSON 字段：snake_case；前端 `api/types` 按后端字段名镜像，不要擅自 camelCase。
- CSS：
  - 不用 BEM（`__` 在仓库里是 0 容忍）；状态类用 `.is-*`。
  - 元素类按页面域前缀：`mc`（组会）、`pc`（计划）、`gp`（组会页）、`an`（分析）、`gcs`、`st`、`gmn`、`rp`、`gsb`、`ml` 等；新页面先看同域现有前缀。
  - 设计令牌在 `ui/mac/tokens.css`，组件样式在 `ui/mac/kit.css` 及分片；不要新建第二套设计系统。
- 文件规模：单文件 ≤ 600 行、≤ 200KB；`utils` 类文件 ≤ 200 行；顶层目录 ≤ 9 个；禁止 `common`/`utils`/`shared`/`misc`/`helpers` 目录。
- 唯一例外：`frontend/src/pages/PlanPage.tsx` 999 行（`specs/structure-exceptions.txt`，2027-03-01 前复核）。**不要让它继续长**；能拆就拆。
- 注释/文档用中文；代码标识符用英文；不要为了「整齐」重排无关代码。

### 11.6 分层与依赖

允许方向：

```
api  →  engine / meeting  →  db / llm / toolkit / artifacts
                                   ↑
                            packages/py/contracts
packages/py/harness  →  packages/py/contracts
```

**禁止**

- `engine/` import `api/`。
- `meeting/` import `api/`。
- `packages/py/contracts` 依赖任何实现或 `langgraph`。
- `packages/py/harness` 依赖 `backend/app`。
- 为了图省事把 API 的 schema 塞进 engine。

已知例外：`engine/runners/dispatch.py` 有一处延迟 import `app.meeting.runner`，守卫只报 INFO；**不要新增第二处**。跨层需要协议时，放 `contracts`。

验证：`python tools/import_direction_guard.py --strict`。

### 11.7 API 与前端契约

- 路由放 `backend/app/api/<domain>/`，在 `main.py` 注册；统一前缀 `/api`。
- Pydantic schema 放对应 `schemas.py`；返回结构一旦改变，前端 `api/types/` 和测试同步。
- 新增/删除路由后跑 `openapi_snapshot.py --check`；确认是有意变更再 `--write` 更新快照，并在 PR 说明。
- 前端**只能**通过 `frontend/src/api/client/*` 发请求；组件里不要直接 `fetch`。
- SSE 只走 `api/client/streams.ts`；处理 `Last-Event-ID`、心跳、断线重连。
- 页面路由是 `App.tsx` 手写 `page(path)`，不是 `<Routes>`；新增页面要同时改 `App.tsx` 和 `ui/mac/nav.ts`。
- 不要在组件里复制后端状态机；状态文案/颜色映射放 `ui/mac` 的共享模块。

### 11.8 测试

- 后端 cwd 必须是 `backend`；用 `..\.venv\Scripts\python.exe -m pytest`。
- 每个测试文件自建 `TestClient(app)`；仓库没有全局 client fixture。
- 需要 run 的测试用 `_make_run`/工厂；会议用 `meeting_fakes.install/drive`；不要手搓整张图。
- `monkeypatch` 的打点即契约：`plans_api.orchestrator` 必须是同一单例；拆包/门面再导出不能把打点下沉到别处。
- `conftest.py` 的 autouse 只关 `orchestrator.recover`；不要加会改变全局行为的 autouse fixture。
- 异步用例显式 `@pytest.mark.asyncio`；不要依赖 pytest-asyncio 的自动模式。
- 前端用 vitest + Testing Library + jsdom；断言可访问角色/文本，不断言 `className`。
- 每个 bug 修复加回归测试；不要删测试、改断言来「变绿」；不要降低 `specs/test-baseline.txt`。
- 全量 6 分钟；开发时先跑目标文件，提交前跑全量。

### 11.9 文档

- `docs/README.md` 是索引；先读它，再读具体文档。
- 文档状态行格式：`状态：现行 ｜ 校准基线：<短 sha>`。
- 文档里的 `路径:行号` 会被 `docs_check.py` 机械校验；改代码导致行号漂移时同 PR 更新，或改成符号引用。
- ADR 只追加不改写；决策变了写新 ADR 并在旧 ADR 标注 superseded。
- architecture 跟随代码；guides 跟随工具链；refactor 文档在重构结束后删除。
- 改代码要同 PR 改对应文档（对照表在 `docs/README.md`）；不要留「以后补」。
- 文档里的数字要实测；不要复制过期数字（当前 README 的 803、18 节点、pool_size=1 都已过时）。
- `docs/guides/03` 第 5 行已同步说明 `AGENTS.md` 已在仓库根；以后若移动/改名本文件，记得再改这一句。

### 11.10 Git 与 PR

- 用户没让你提交/推送时，**不要** `git commit` / `git push`。
- 提交标题：`<前缀>: 一句话 (#PR)`；前缀 `feat` / `fix` / `docs` / `refactor`（历史有 `chore`/`test`）。
- 正文写「核验」：命令 + 关键输出；不要只写「测试通过」。
- 一块一 PR；`main` 只接受 squash；合并前工作区干净。
- 不回滚/覆盖用户未提交的改动；`git diff` 先看清楚再改。
- 不提交 `data/`、`runs/`、`logs/`、`.env`、`secret.key`、token。
- 跨文件重命名先整段改完再跑全量；不要「顺手」重构无关模块。
- 交付代码里 `push_branch` 会对 `delivery/<run_id>` 分支 `--force`；这是运行时代码，不是让你手动 force push 主分支。

### 11.11 Windows 与编码

- 本仓库在 Windows 上开发；PowerShell 5.1 的 `Get-Content` 可能把 UTF-8 中文显示成乱码，但文件本身是 UTF-8。
- 读写中文文件优先用编辑器的 `read`/`write` 工具；必须用 shell 时加 `-Encoding utf8`，不要用 `Set-Content` 默认编码重写。
- 路径含空格时加引号；不要假设 `python` 在 PATH；用 `.venv` 的绝对/相对路径。
- 不要为了「修乱码」批量转码整个仓库；先确认是显示问题还是文件损坏。

### 11.12 运行与安全

- 默认只监听 `127.0.0.1`；不要改成 `0.0.0.0` 对外提供服务。
- 没有认证/授权/CSRF/限流；CORS 只放行本地 5173/8099。
- `run_command` 工具会执行模型给的任意 shell 命令；只接可信模型与可信输入。
- GitHub token 用最小 scope；不要把 token 给不可信模板/角色。
- 删除数据/重置运行前先 `am stop` + 备份；不要删 `secret.key`。
- 生产模式前端必须重新 `npm run build`；不要用旧的 `dist` 判断「代码没生效」。

---

## 12. 当前工作区实况

> 本节是「写这份文档时」的快照，不是永久事实。提交前请更新或删除过时项。

- 分支 `main`；工作区**有未提交改动**：
  - 已修改：`orchestrator/scheduling.py`、`run_create.py`、`runners/docs_agent.py`、`meeting/calls.py`、`meeting/proposal.py`、`meeting/protocols/base.py`、`meeting/protocols/discussion/{roster,rules,validators}.py`、`meeting/protocols/review/__init__.py`、`meeting/session.py`，以及 3 个会议测试。
  - 未跟踪：`engine/github_delivery.py`、`runners/delivery.py`、`test_github_delivery.py`、`test_meeting_speak_retry.py`、`test_meeting_stance_align.py`、`docs/adr/0004-交付到-github.md`、`docs/adr/0005-组会抗断裂.md`。
- 正在做的事：
  - **W4 文档即事实源**：`task.md` 承接执行态，任务端点走文档 op；`FileDocStore` 已实现，完整接线未完成。
  - **W5 GitHub 交付**：`delivery` 节点 + `github_delivery.py`，默认未配置仓库时跳过。
  - **Harness 接线**：`#123` 已把执行节点接到注册表桥；默认仍 `legacy`。
  - **组会抗断裂**：ADR 0005，发言重试、立场归一、空复议、最后一步收尾。
- 最近提交（新→旧）：`99269bc` 门挂起索引落盘 / `0405200` 任务端点改走 task.md / `0921aca` task.md 承接执行态 / `56b9f37` 执行节点接注册表桥 / `7401249` task.md 八列 / `680c537` dual_run 对账 / `4ba81c5` 文档同步 / `8234047` 读路径反转 / `91d7219` run 级灰度 + sqlite checkpoint / `0e0d96d` LangGraphHarness 逐节点 + 门挂起。
- 已知文档漂移（不要照抄）：
  - `README.md`：803 tests / 35s、18 节点、SQLite `pool_size=1`、部分目录名。
  - `docs/guides/02`：81 个测试文件 / 937 个 `def test_` / 1005 用例 / 前端 22 用例。
  - `docs/guides/03`：267 个 `session_scope` 调用点、部分状态描述过时（第 5 行关于 `AGENTS.md` 的说明已更新）。
  - `docs/architecture/01`：部分行号/路径已随拆包漂移。
  - `backend/app/config.py` 的 `AGENT_TEMPLATES_DIR` 指向已删除的 `app/agents/templates`（历史残留）。
  - `tools/smoke_plan.py` 的 `BASE` 写死 8375，与默认 8099 不一致。
- 已实跑通过：后端 1074 / 前端 90 / OpenAPI 112 / 结构 0 失败 / 文档 0 问题 / 导入 2 契约 / 测试计数 1074≥983 / CSS 通过。

---

## 13. 常见坑

1. **在仓库根跑 pytest**：`pytest.ini`/`conftest.py` 不生效，`app` 可能导入失败。必须 `cd backend`。
2. **用错 Python**：`python` 可能是系统 3.13 而不是 `.venv`；统一 `..\.venv\Scripts\python.exe`。
3. **SQLite 写锁**：在 `with session_scope()` 里 `await`、或跨请求持有 session，会把写锁拖长；会议并发发言、SSE、恢复线程都可能被拖死。
4. **以为 SQLite 是单连接**：README 过时；现在是 `NullPool` 短连接 + 30s busy timeout。并发写仍要短事务。
5. **直接改 `run.status`**：会覆盖 `paused`；必须 `set_run_status()`。
6. **给 run 加 `completed`**：不许；`group_meetings/stage.py` 的 `completed` 是 bug。
7. **按 `EventType` 枚举写事件**：只有 11 个，后端实发约 45 个；先搜 `emit(`。
8. **`AM_MAX_REWORK_ROUNDS` 当成生效配置**：它当前只有定义，没有读取；返工轮次看节点 `max_rounds`/`round`。
9. **`dispatch.PENDING` 当成可执行**：4 个类型可见不可执行；加 handler 才算支持。
10. **测试里 `recover` 真的跑了**：conftest autouse 把它换 no-op；新增测试不要绕过这个隔离。
11. **前端改了但页面没变**：prod 托管 `frontend/dist`，要 `npm run build` 或 `am start --rebuild`；dev 才有 HMR。
12. **端口硬编码**：`am` 会顺延；用 `am status`/`am url`，不要写死 8099/18099/15173。
13. **跨域**：CORS 只放行 5173/8099；从别的端口访问走网关，不要随手加 `*`。
14. **PowerShell 显示乱码**：文件是 UTF-8；不要用默认编码重写中文。
15. **`smoke_plan.py` 连不上**：它写死 8375；要么改脚本参数化，要么用 `e2e_demo.py`。
16. **`tools/gate_report.py` 找不到 run**：cwd 要在仓库根，它按 `runs/` 相对路径找。
17. **`PlanPage.tsx` 已经 999 行**：结构审计靠例外放行；不要继续加逻辑，拆到 `ui/mac/plan/`。
18. **`task.md` 双写期**：读侧可能优先文档，写侧可能还在 DB/文档之间；改任务逻辑先看 `task_doc_*` 测试。
19. **`secret.key` 被删**：所有供应商 Key 解不开；重置前备份。
20. **工作区脏**：`git status` 里已有别人的改动；不要 `git checkout -- .`、不要全局格式化。

---

## 14. 推荐阅读顺序

如果只有 30 分钟：

1. 本文件第 2–4 节（项目是什么、Run 怎么跑、组会怎么跑）。
2. `docs/architecture/02-运行模型.md`（状态机、调度、门、恢复；最贴近引擎）。
3. `docs/guides/03-工程约定.md`（规则与历史冲突；注意它部分数字过时）。
4. `backend/app/engine/orchestrator/scheduling.py` + `backend/app/engine/gates.py`（控制流核心）。
5. `backend/tests/test_gates.py`、`test_reroute.py`、`test_recover.py`（行为契约，比文档更准）。
6. `frontend/src/App.tsx` + `frontend/src/api/client/core.ts`（前端入口与 HTTP 出口）。

如果只能读三份：**本文件 + `docs/architecture/02` + 相关测试**。

---

## 15. Agent 交付清单

在说「完成」之前，逐项打勾：

- [ ] 我知道这次改的是哪条链路：组会 / 计划 / 执行内核 / 产物 / 前端 / 文档。
- [ ] 我读了对应的 docs 与测试，确认没有逆着现有设计走。
- [ ] 我复用了现有抽象（`session_scope`、`set_run_status`、`request_gate`、`emit`、`api/client`），没有造第二套。
- [ ] 我改了代码，也改了受影响的测试与文档（同 PR）。
- [ ] 我跑了目标测试 + 相关守卫，命令和结果写在交付说明里。
- [ ] 我没有删测试、没有降低基线、没有新增结构例外。
- [ ] 我没有提交 `data/`、`runs/`、`logs/`、密钥或 token。
- [ ] 我没有覆盖/回滚工作区里其他人的未提交改动。
- [ ] 如果本文的事实变了，我更新了本文（至少第 12 节）。

> 最后再强调一次：**代码和测试是事实源；本文是导航。**
> 发现冲突时，先按代码修正行为，再回来修正本文，而不是让后来的人继续读错的说明。
