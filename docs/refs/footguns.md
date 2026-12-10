# 坑与已经付出的代价

状态：现行 ｜ 校准基线：`8d6334e`

命中"跑不起来 / 状态被覆盖 / 密钥解不开"时先读这里；每条都写过代价，不要重新踩。

## 运行环境

- **在仓库根跑 pytest**：`pytest.ini` 与 `conftest.py` 只在 `backend/` 生效，`app` 会导入失败。必须 `cd backend`。
- **用系统 python**：可能是 3.13 而不是 `.venv`。统一 `..\.venv\Scripts\python.exe`。
- **prod 下看不到自己的改动**：FastAPI 托管 `frontend/dist`，改完必须 `npm run build` 或 `am start --rebuild`。只有 dev 有 HMR。
- **硬编码端口**：`am` 首选端口被占时在 49152–65535 随机重试 20 次（不顺序顺延），用 `am status` / `am url`，不写死 8099 / 18099 / 15173。
- **`backend/scripts/smoke_plan.py` 连不上**：它写死的 `BASE`（`http://127.0.0.1:8375/api`）与默认端口不一致；验控制流用 `backend/scripts/e2e_demo.py`。
- **把 `resolve_in_workspace(..., writable=False)` 当成「只读访问」**：它的语义是「这次要写，但挂载只读」，会直接抛 `E_READONLY_MOUNT`；读操作不要传 `False`。S17 起 `Toolbox` 内部用 `_resolve(..., write=True)` 区分写隔离，读验收资产仍然允许。

## 状态机与事件

- **直接改 `run.status`**：会覆盖 `paused`。必须走 `set_run_status()`，它用条件 UPDATE 保证暂停位不被旧会话盖掉。
- **造第 8 个 Run 状态**：`completed` / `ready` / `success` 一律不许。`api/group_meetings/stage.py` 的 `RUNNING_STATUSES` / `FINISHED_RUN_STATUSES` 与 `api/group_meetings/delete.py` 的 `PURGE_BLOCKED` 里混进了 `ready` / `completed`，**这是已知越界，修它，不要照抄**。
- **按 `contracts.EventType` 推断事件名**：枚举只有 11 个成员，后端实际发的事件名有数十个且大多不在枚举里。要事件名就搜 `emit(` 的第二个参数。
- **以为内存态能活着**：`_tasks`、信号量、事件订阅、SSE 连接、计划生成任务重启即丢；只有门与会议是持久化的。

## 契约与前端

- **改路由不更快照**：`openapi_snapshot.py --check` 会红；确认是有意变更再 `--write`，并在 PR 说明。
- **前端绕过 `api/client`**：组件里 `fetch` 会绕掉 base、错误处理与鉴权头。
- **新增页面只改一处**：`App.tsx` 与 `ui/mac/nav.ts` 都要改，否则页面存在但进不去。
- **`PlanPage.tsx` 已经 999 行**：靠 `specs/structure-exceptions.txt` 放行到 2027-03-01，上限只许往下调。不要继续往里加逻辑，拆到 `pages/plan/` 与 `ui/mac/plan/`。
- **任务文档双写期**：`task.md` 读侧已开始优先文档、写侧走文档 op，但其他产物仍以 `Artifact` 记录为准。改任务逻辑先看 `test_task_doc_*` / `test_doc_*`。

## 数据与密钥

- **删 `data/secret.key`**：所有供应商 Key 都解不开。重置数据只删 `am.db` 与 `runs/<id>`，且先 `am stop` + 备份。
- **在 `session_scope()` 里 `await`**：会长期占住 SQLite 写锁，把并发发言、SSE、恢复线程一起拖死。
- **以为 SQLite 是单连接**：现在是 `NullPool` 短连接 + busy timeout；并发写靠短事务，不靠串行化。

## 已经付出过代价的坑

- **把文档里的数字当真**：`README.md` 与 `docs/guides/02-测试与质量门.md` 都写过当时正确的旧数字（测试条数、模板节点数、连接池参数）。**要数字就跑命令，不要引用文档里的数**。
- **`config.py` 的 `AGENT_TEMPLATES_DIR`** 指向已删除的 `app/agents/templates`，是历史残留，别顺着它找文件。
- **工作区可能已经是脏的**：动手前先 `git status` / `git diff` 看清楚，再决定改哪里。
- **并发重算同一条 run 的记录**：`records._atomic_write` 若用固定 `<file>.tmp`，事件循环线程里的
  `emit → mirror_records` 与线程池里的导出接口会撞 Windows `os.replace` 的 WinError 5/32，
  被 `mirror_records` 吞成一条告警（run 仍 finished）。修法是 `tempfile.mkstemp` 唯一临时名 +
  瞬时 `PermissionError` 退避重试 + `sync_run` 的 run 级锁；不要退回共享 `.tmp`。
