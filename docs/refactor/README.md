# 重构总纲

状态：草稿 ｜ 校准基线：`eb257cb`

重构的验收不在"目录变好看了"，而在**改一个概念要碰几个目录**。本文件定义目标形态、阶段、以及每一阶段的完成判据；具体搬迁清单见 [01-目录映射.md](01-目录映射.md)。

## 1. 五条不变量

搬迁期间任何一次提交都不得破坏以下五条，破了就回滚这一块，不要"后面再修"：

1. **测试只增不减**。当前基线 `881 passed / 0 failed`（5 个基线自带的失败已在 `eb257cb` 修掉）。每搬一块，全量测试的 passed 数不得下降，且不得新增失败。
2. **对外行为不变**。前端调用的路由、SSE 事件名、`runs/` 与 `data/` 的目录形态，搬迁期间一律保持原样；要改就单独开一块，写进 ADR。
3. **符号守恒**。拆分文件时，原文件的每个顶层符号（类、函数、常量）在拆分后必须仍然存在且源码语义不变，由 `ast` 比对脚本验证，不靠肉眼。
4. **依赖单向**。`api → domains → core`，`harness` 只依赖 `contracts`，任何"下层 import 上层"的边一律视为未完成（`lint-imports` 会成为硬门）。
5. **一步一回滚**。每一块独立成 PR，合并前 `git status` 必须干净，合并后 `main` 必须能全量跑测试。

## 2. 目标形态

```
apps/{api,web,worker}          可部署单元
packages/py/{core,domains/*,runtime,observability}
packages/ts/{contracts,ui-kit,features}
specs/{workflows,openapi,events,acceptance,fixtures}   契约与黄金用例
ops/{launcher,requirements,docker}                     运行与发布
tools/                                                  开发者工具（启动器、审计、报表）
docs/{adr,architecture,guides,refactor}                 见 docs/README.md
```

判定标准：一个"节点类型"或"角色"从新增到跑通，只应触及 `packages/py/domains/workflow/`（或 `roles/`）内**一个目录 + 一个测试文件**。做不到就说明边界还是错的。

## 3. 模块契约

| 模块 | 允许依赖 | 禁止 |
| --- | --- | --- |
| `packages/py/contracts` | 标准库 | 任何本项目模块、`langgraph` |
| `packages/py/harness` | `contracts` | 业务域、FastAPI、SQLAlchemy |
| `packages/py/core` | `contracts` | 任何 `domains/*` |
| `packages/py/domains/plans` | `core`、`contracts` | `api`、`meeting`、`harness` |
| `packages/py/domains/runs` | `core`、`plans`、`harness` | `api` |
| `packages/py/domains/meetings` | `core`、`contracts` | `engine`（当前是双向，P2 断开） |
| `apps/api` | 任意 `domains/*` | 直接被前端 import |

`contracts` 与 `harness` 两层已存在（`packages/py/`），其余仍是目标。`pyproject.toml` 的 `[tool.importlinter]` 目前只约束这两层，其余行随 P1–P4 逐步加严。

## 4. 阶段

| 阶段 | 内容 | 判据 | 状态 |
| --- | --- | --- | --- |
| **P0 止血** | 基线提交、分支收敛、脏数据清理、文档重置、结构审计入 CI | `git status` 干净、单主干、审计脚本可跑 | **已完成**（`3ffe22b`、ADR 0001、本文档） |
| **P1 改名与边界** | `app/models`→`llm`；`app/tools`→`toolkit`；`agents/templates/roles.py` 并入 `engine/roles/`；`db/models.py` 按域拆；给 `lint-imports` 加最小 3 条约束 | 三个命名撞车消失；`db/models.py` < 200 行/文件 | **进行中**：两个大文件拆分已完成（`handlers/gates.py`→9 文件 `3f75d32`、`plan_generation.py`→7 文件 `8451ba5`）；`app/models`→`app/llm` 已完成（35 个文件 74 处 import 改写）；`app/tools`→`app/toolkit` 已完成（6 个文件 6 处 import 改写）；`agents/templates/roles.py` 已并入 `engine/roles/seed.py`（2 个 import 改写，`app/agents/` 整包删除）；`db/models.py` 已拆成 9 个模块的包（718 → 最大 154 行，P1 全部完成） |
| **P2 摘 planning** | `planner.py` / `plan_compile.py` 纯函数化（不碰 DB/IO），输出 `GraphSpec` | 可在无 DB 环境下单测；现有测试文件一个不改 | 进行中：`plan_compile` 已拆成 `plan_graph.py`（纯）+ 适配层，图声明导出为 `engine/graph_spec.py`（字段与契约 `GraphSpec` 对齐，用 ast 校验）；`meeting/protocols/discussion.py`（1406）已拆成 6 文件包（最大 557）、`meeting/protocols/review.py`（1123）已拆成 5 文件包（最大 434）；`planner.py` 未做 |
| **P3 文档即事实源** | `artifacts/store.py` 收口为唯一写者 `DocStore`，实现 `DocOp`；`task.md` 可全量重建 | 重建 diff = 0；前端改图只发命令不改正文 | 未开始（ADR 0003 待写） |
| **P4 抽 use-case** | `api/*` 里的业务下沉到 `domains/*/service.py`；路由变成薄层 | 每个路由函数 ≤ 60 行；OpenAPI 快照比对无差异 | 未开始 |
| **P5 换芯** | 接入 `LangGraphHarness`（当前是抛错的占位） | ADR 0002 的三项前置齐备 + 3 条黄金用例全绿 | 未开始 |
| **P6 前端收口** | `api/types.ts` 由 `specs/openapi` 生成；`PlanPage` / `plan.css` 按功能拆包 | 前端单文件 ≤ 600 行；`types.ts` 出现"禁止手改"头注释 | 进行中：`api/types.ts`（1472）已拆成 11 文件包（最大 `run.ts` 365）、`api/client.ts`（627）已拆成 12 文件包（最大 `plans.ts` 152）、`graph/plan-canvas.tsx`（1849）已拆出 `graph/canvas/`（剩余 1446）、`plan.css`（2399）已拆成入口 + `plan/` 6 个分片（最大 578）、`group.css`（1927）已拆成入口 + `group/` 6 个分片（最大 475）、`graph/plan-canvas.css`（1146）已拆成入口 + `graph/canvas-css/` 4 个分片（最大 416）、`ui/mac/kit.css`（1470）已拆成入口 + `kit/` 5 个分片（最大 349）；`PlanPage` / `plan-canvas` / 其余 `*.css` 组件体未拆 |

阶段之间不是流水线：P1 与 P3 可并行，因为它们碰的文件不重叠。**P5 必须在最后**，理由见 ADR 0002 的"接 LangGraph 之前必须满足"。

## 5. 现状度量（基线 `1d7ffa2`）

- 结构审计：**2 项失败 / 0 项警告 / 3 项通过**。通过的三项是"顶层目录数"（8 个入库目录）、"无垃圾桶目录"、"无膨胀 util"，说明**问题已收敛到两个前端组件的体量**，不再是命名或分层问题。
- 失败构成：2 项单文件超过 600 行，全是前端组件：`frontend/src/pages/PlanPage.tsx` 3101、`frontend/src/ui/mac/graph/plan-canvas.tsx` 1428。后端、样式层、API 层、其余页面都已清零（`ProvidersPage` 1655 → 565、`GroupPage` 1624 → 598、`RunPage` 1311 → 546、`TemplatesPage` 836 → 409 等，见 [02-执行方案.md](02-执行方案.md) §3）。
- 代码量：后端 245 个 py（含 65 个测试文件）、前端 108 个 ts/tsx、模板 2 份。
- 测试：881 passed / 0 failed / 约 5 分。5 个基线自带的失败已于 `eb257cb` 修掉（4 个 `tests/test_analytics.py` 的契约断言补 `paused`、1 个 `tests/test_plan_compile.py:311` 是 `_GRAPH_LOCKED` 常量漏了 `committed` 的真回归）。
- 三条守卫已在 CI：OpenAPI 快照（`specs/openapi.json`，112 path）、用例计数（≥ 881）、CSS 前缀白名单（10 个前缀）。
- 已知命名撞车（P1 已全部消除）：~~`app/models/`（LLM 接入）vs `app/db/models.py`（ORM）~~（已消除，`app/llm/`）；~~`app/tools/`（Agent 工具）vs 根 `tools/`（启动器）~~（已消除，`app/toolkit/`）；~~`app/engine/roles/`（运行期角色）vs `app/agents/templates/roles.py`（提示词种子）~~（已消除，统一在 `app/engine/roles/`，种子是 `seed.py`）。

## 6. 执行纪律

1. **一块一 PR**：分支名 `chore/` 或 `refactor/` 前缀，标题写清"拆什么 → 几个文件"，正文列出符号守恒结果与测试数字，自审后 squash 合并，分支立即删除。
2. **先立检查点**：拆分类改动先把原文件整段改名为包入口跑一次全量测试（证明包化本身零副作用），再往里切内容。这一步能省掉后面 80% 的排查。
3. **不许顺手**：一块里只做一件事。发现别的坏味道记进 `## 待确认` 或新开 issue，不要在同一次提交里修。
4. **不许把测试改绿**：测试是行为规范。要改断言，先在 PR 正文里写清"代码意图变了，证据是 X"，代码与测试分两个提交。
5. **回滚方式**：每块一个 squash 提交，回滚就是 `git revert <sha>`；`_bak/` 里的文件不参与版本控制，不可作为回滚依据。

## 7. 什么时候算重构结束

`docs/refactor/` 这个目录被删掉的那天。触发条件：§4 的 P0–P6 全部完成，且 §1 的五条不变量在 CI 里各有对应检查项（测试数、行为契约、符号守恒、依赖方向、主干可跑）。在那之前，任何"顺手重构一下"都应该回到本文档挑一行。
