# AGENTS

状态：现行 ｜ 校准基线：`8d6334e`

## 红线

- 单进程单 SQLite，只听 `127.0.0.1`；不加 `--workers`、不换 Postgres、不改对外服务。
- 阈值只升不降：`specs/test-baseline.txt`、`specs/structure-exceptions.txt`、`pyproject.toml`、`backend/ruff.toml`。
- Run 七态 / Plan 九态封闭；写库只走 `session_scope()`，块内不 `await`。
- 契约面四处同改：配置项 / 事件 / 节点类型 / 路由各按清单同步，见 `docs/CONSTRAINTS.md`。
- 改代码同 PR 改测试与文档；门禁红了先修，禁止改断言、删用例、放宽阈值换绿。
- 顶层目录 9 个已满（`evidence/` 是第 9 个）：新增必须先合并或删除一个，并写 ADR。
- 不入库：`data/`、`runs/`、`logs/`、`.env`、`secret.key`、token；`evidence/` 入库，但原始 stdout 只存摘要。

完整负面清单见 `docs/CONSTRAINTS.md`。

## 门禁

合并前全绿；命令与 CI 七个 job 的对应关系见 `docs/guides/02-测试与质量门.md`。

```powershell
cd backend
..\.venv\Scripts\python.exe -m ruff check app tests
..\.venv\Scripts\python.exe -m pytest -q
cd ..
.\.venv\Scripts\python.exe tools\structure_audit.py --strict
.\.venv\Scripts\python.exe tools\docs_check.py --strict --all --anchor --cross naming --index --budget
.\.venv\Scripts\python.exe tools\convention_check.py --strict
.\.venv\Scripts\python.exe tools\import_direction_guard.py --strict
.\.venv\Scripts\python.exe tools\openapi_snapshot.py --check
.\.venv\Scripts\python.exe tools\test_count_guard.py
.\.venv\Scripts\python.exe tools\css_prefix_guard.py --strict
.\.venv\Scripts\python.exe tools\evidence_check.py --all
.\.venv\Scripts\python.exe tools\acceptance_check.py --check
.\.venv\Scripts\python.exe tools\events_snapshot.py --check
.\.venv\Scripts\python.exe tools\graph_spec_snapshot.py --check
.\.venv\Scripts\python.exe tools\change_lock.py --verify docs\changes\CHG-0001-spec-snapshots
.\.venv\Scripts\python.exe tools\bench_check.py --check
```

按改动面选最小集合见 `docs/guides/02-测试与质量门.md` 的「按改动面收敛」。

## 一等公民

门、控制流、证据、可追溯见 `docs/architecture/02-运行模型.md`；单写者短事务见 `docs/guides/03-工程约定.md` §1。

## 前端

只能经 `frontend/src/api/client/*`，SSE 只走 `streams.ts`；设计令牌唯一真相是 `frontend/src/ui/mac/tokens.css`，
不建第二套设计系统。新增页面同时改 `App.tsx` 与 `ui/mac/nav.ts`；细节见 `docs/guides/03-工程约定.md` §3。

## 要改 X 去哪

模块地图与"改它先读哪篇"见 `docs/CONTEXT.md`；完整事实源索引见 `docs/README.md`。

- 架构与运行模型：`docs/architecture/01-系统总览.md`、`docs/architecture/02-运行模型.md`
- 会议式流程：`docs/architecture/03-会议式流程.md`
- 节点与角色：`docs/architecture/04-节点与角色体系.md`
- 启动 / 配置 / 运维：`docs/guides/01-本地开发与运维.md`
- 测试 / CI / 质量门：`docs/guides/02-测试与质量门.md`
- 工程约定：`docs/guides/03-工程约定.md`
- 命名与体量：`docs/refs/naming.md`
- 坑：`docs/refs/footguns.md`
- 决策记录：`docs/adr/`
