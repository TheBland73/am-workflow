# 重构总纲

> 目标不是"目录好看"，是**让改动可局部化**：改一个概念，只碰一个目录、一个测试文件。
> 判断任何方案好坏都用这一条尺子——"改 X 要碰几个地方"。

## 五条不变量

跨阶段不变、破坏即回退的五条。每条都配了检查手段，不是口号。

| # | 不变量 | 检查手段 |
|---|---|---|
| 1 | **依赖单向**：`api → domains → core`，`runtime` 只被 `domains` 调；`langgraph` 只被 `runtime` import | `lint-imports` 返回 0 |
| 2 | **契约先行**：跨模块只经 `packages/py/contracts` 的类型说话，不 import 对方内部 | CI 里 `am_contracts` 零内部依赖；`mypy` strict |
| 3 | **文档是事实源**：DB 只存索引（ADR-0001） | 删索引→重建→快照 diff 为空 |
| 4 | **执行与判定分离**：内核不含业务判断（ADR-0002） | 双跑同输入，事件序列一致 |
| 5 | **单文件 ≤ 600 行**，`util/helper` ≤ 200 行，顶层目录 ≤ 9 | `python tools/structure_audit.py --strict` |

第 5 条现在有 40 项失败，这份清单就是 P2 的工作量清单，不是耻辱柱。

## 目标形态

```
am-workflow/
├─ apps/                     可部署单元（每目录一个能跑起来的进程）
│  ├─ api/                   FastAPI：HTTP/SSE 唯一入口
│  ├─ web/                   Vite + React：唯一前端
│  └─ worker/                独立执行进程（可后台、可多副本）
├─ packages/
│  ├─ py/
│  │  ├─ contracts/          am-contracts：跨模块类型，零依赖
│  │  ├─ harness/            am-harness：执行内核边界（只接口，见 ADR-0002）
│  │  ├─ core/               DB、配置、日志、加密、事件总线
│  │  └─ domains/
│  │     ├─ runs/            运行生命周期与状态机
│  │     ├─ plans/           模板→计划→图编译
│  │     ├─ meetings/        讨论/评审/确认三种会议协议
│  │     ├─ artifacts/       文档解析、校验、版本、文档即事实源
│  │     ├─ roles/           角色契约、提示词、工具挂载
│  │     ├─ llm/             provider 适配、池、预算
│  │     └─ workflow/        节点语义与门禁规则
│  └─ ts/
│     ├─ contracts/          由 specs/openapi 生成，禁止手改
│     ├─ ui-kit/             设计系统（现 ui/mac）
│     └─ features/           按域切的页面与状态
├─ specs/                    机器可读的对外契约（源，不是产物）
│  ├─ openapi/  events/  workflows/  acceptance/
├─ ops/                      部署与运维：compose、Dockerfile、脚本
├─ docs/                     人的文档（ADR + 索引）
├─ tools/                    开发者工具（结构审计、跑批、报告）
└─ backend/ frontend/        过渡期双轨，P6 后删除
```

`apps/` 与 `packages/` 的分界只有一条：**能不能独立启动**。能启动 → apps；
被 import 的库 → packages。`domains` 之间不允许互相 import 实体类，
只允许经 `contracts` 或对方对外暴露的 service 接口。

## 模块契约表

新增/改代码前先查这张表，答不上"归哪"说明方案还没想清楚。

| 模块 | 一句话职责 | 拥有 | 明确不做 | 对外接口 |
|---|---|---|---|---|
| `core` | 技术底座 | DB session、settings、日志、加密、事件总线 | 任何业务规则 | `get_session()` `settings` `bus.publish()` |
| `domains/runs` | 运行状态机 | run/node 状态迁移、attempt 收据、门挂起 | 图怎么跑（交 runtime） | `start/resume/cancel(run_id)` |
| `domains/plans` | 计划生成与编译 | 模板→`Plan`→`GraphSpec`、确定性校验 | 执行 | `compile(template, params) -> GraphSpec` |
| `domains/meetings` | 会议协议 | 讨论/评审/确认的轮次、收敛、阻塞计分 | 工件怎么写 | `run_meeting(ctx) -> MeetingResult` |
| `domains/artifacts` | 文档治理 | 解析、EARS 校验、分段哈希、版本、`DocStore` | 谁决定内容 | `DocStore.read/write(ops)` `validate(kind, body)` |
| `domains/roles` | 角色与工具 | 角色契约、提示词组装、工具挂载 | 调模型 | `build_prompt(role, ctx)` `tools_for(role)` |
| `domains/llm` | 模型适配 | provider、池、预算、重试 | 提示词内容 | `complete(req) -> Resp` |
| `domains/workflow` | 节点语义 | 节点类型、门禁判定、级联重置 | 调度 | `dispatch(ctx) -> NodeOutcome` |
| `harness` | 执行内核 | super-step、并发、超时退避、checkpoint、恢复 | 任何业务判定 | `execute/resume/recover` |

`meetings` 依赖 `artifacts` 的校验、`roles` 的提示词、`llm` 的调用，
但**不依赖** `runs`——会议不知道自己属于哪条 run，只收到一个已就绪的上下文。
这条约束能挡住"会议协议里到处查 run 状态"的历史包袱重新长出来。

## 阶段

每阶段结束必须可运行、测试全绿。**不允许"改到一半不能跑"。**

### P0 止血（半天）
- 删 P0 残留：根目录 `_*.log`（6 个）、空目录 `am-probe/`
- `.gitignore` 补 `pytest-of-*`、`.pytest-tmp/`、`packages/**/dist/`、`*.egg-info/`
- `git rm --cached` 已删除的 4 个启动器脚本
- 修正 README 里 18 节点 → 17 节点的数字
- 产物：仓库干净，`structure_audit.py` 基线存档

### P1 改名与边界（1–2 天）
- `app/models/` → `app/llm/`（现在这个名字天天被误认为 ORM）
- `app/tools/` → `app/toolkit/`（与根 `tools/` 撞名）
- `app/agents/templates/roles.py` 并入 `app/engine/roles/seed.py`
- 拆 `app/db/models.py`：按域分文件，`base.py` 只放 `Base` 与公共 mixin
- 加 `lint-imports` 最小配置（只约束 3 条：engine 不得 import api、api 不得 import engine 内部、llm 不得 import engine）
- 产物：命名零歧义，依赖有一条可执行的线

### P2 摘 planning（2–3 天）
- `planner.py` + `plan_compile.py` → `domains/plans`，**纯函数**：不碰 DB、不碰 IO
- 输入 `(template_json, params, artifacts_snapshot)`，输出 `GraphSpec`
- 单测覆盖率 ≥ 85%，unit 组 < 3 秒
- 拆超 600 行的 40 个文件（用 `structure_audit.py` 当清单，一次拆一个，每拆一个跑测试）
- 产物：图可离线编译，为 harness 替换准备好输入

### P3 文档即事实源（3–4 天）
- `artifacts/parse.py` 严格/宽松双模；`DocStore` 单一写者
- `rebuild_index()` + "删索引→重建→diff 为空" 的 CI 检查
- 审批卡编辑、程序生成、画布拖拽三条写路径全部改走 `DocOp`
- 产物：ADR-0001 的 6 条硬约束全部可验证

### P4 抽 use-case（3–4 天）
- `api/*.py` 只做参数校验与序列化，业务移入 `domains/*/service.py`
- `runs.py`(886 行) / `plans.py`(1681 行) 拆到每接口 ≤ 60 行
- 门禁逻辑从 `engine/gates.py` 收口到 `domains/workflow/gates`，
  `LegacyHarness.resume` 才能真正实现
- 产物：HTTP 层可被替换，业务可被直接调用测试

### P5 换芯（5+ 天，可独立排期）
前置：Manifest 表落地 + 3 条黄金用例（正常跑完 / 被驳回一次 / kill -9 恢复）+ `planner` 输出 `GraphSpec`。
- `LangGraphHarness` 实现，`AM_HARNESS=langgraph` 切换
- 双跑比对工具：同输入比对 `(node_key, status, summary, artifact_hash)` 序列
- 通过后删 `legacy.py` 与 `app/engine`，`engine/` 目录消失
- 产物：内核可替换的证明（删一个文件即可回退）

### P6 前端收口（3–4 天）
- `pages/PlanPage.tsx`(3493 行) 按域切到 `packages/ts/features/plan/*`
- `api/types.ts`(1472 行) 改为由 `specs/openapi` 生成
- `ui/mac/*.css`(合计 1 万行) 收进 `ui-kit` 的 token + 组件样式
- 产物：前端与新目录同构

## 验收：什么算"不乱了"

打到这 6 条就可以停止重构，剩下的交给日常维护：

1. `structure_audit.py --strict` 全绿（单文件 600 行、顶层 ≤ 9、无垃圾桶目录）
2. `lint-imports` 0 违规，逆向依赖为零
3. `pytest -m unit` < 3 秒，`domains/plans` 覆盖 ≥ 85%
4. 索引重建后快照 diff 为空
5. 新增「节点类型 / 角色 / provider」各只需 **1 个文件 + 1 个测试**
6. `docs/` 有索引且 front-matter 完整，任何文档 2 跳内可达

第 5 条是最硬的：它同时证明了契约、注册表、测试三件事都做对了。

## 执行纪律

- **一次只搬一个模块**，搬完跑测试，绿了再下一 个
- 重构 PR 不带功能改动；功能 PR 不带搬家（review 时才看得懂 diff）
- 每个阶段结束更新本文件的"阶段"段落，标注完成日期
- 拿不准归属时看模块契约表；表里也没有 → 先加表再加代码

## 相关文档

- [ADR-0001 文档即事实源](../adr/0001-docs-as-source-of-truth.md)
- [ADR-0002 Harness 边界](../adr/0002-harness-boundary.md)
- [01 目录映射](01-目录映射.md) —— 现有文件逐个落到新位置
- [项目结构总览与模块化方案](../项目结构总览与模块化方案.md) —— 现状完整盘点
