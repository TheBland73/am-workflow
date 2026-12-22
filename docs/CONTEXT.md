# CONTEXT · 模块活地图

> **这份文件只干一件事**：告诉 agent "哪个模块在哪个路径"，省掉它满地 grep。
> **不存代码、不存解释**——只存指针。双份真相必然漂移。

## 规则

1. 全篇 ≤ 30 行（不含本说明段）。超了就是该拆模块了，不是该加行。
2. 只写"模块 → 路径 → 一句话职责 → 公开入口"。**不写实现细节、不贴代码、不写设计理由**（理由去 `DECISIONS.md`）。
3. 新增 / 删除 / 重命名模块，同一次提交里必须改这里。忘了改 = 这份文件开始烂。
4. **与代码不一致时，以代码为准。** 这份文件是索引，不是权威。
5. 每次会话开场读它，读完就能定位，不该再去 grep 目录树。

## 模块表

| 模块 | 路径 | 一句话职责 | 公开入口 |
|---|---|---|---|
| 文档体系 | `docs/` | 决策域、术语、决策账本、活地图 | `README.md` |
| CLI | `src/se/cli/` | 子命令入口：run / seal / check / gc | `main()` |
| 编排器 | `src/se/orchestrator/` | 读图、算依赖、派票、收结果、写状态、封存 | `Orchestrator` |
| 执行层 | `src/se/agents/` | 角色、切片、契约校验、讨论、派生票状态 | `RoleRegistry` |
| 运行时端口 | `src/se/runtime/` | 执行器 / 模型端口与真假实现 | `ExecutorAdapter` |
| 票源 | `src/se/tracker/` | 从 `task.md` 解析任务项 | `TrackerAdapter` |
| git 适配 | `src/se/vcs/` | worktree / diff / rebase / merge / reset | `GitAdapter` |
| 探针 | `src/se/probe/` | 跑测试、看退出码，只认客观结果 | `ProbeRunner` |
| 变更日志 | `src/se/changelog/` | 从 git diff 生成 changelog | `ChangelogWriter` |
| 契约 | `src/se/contracts/` | pydantic / JSON Schema / C 检查器 | `check_schema` |
| 配置 | `src/se/config/` | `se.toml` 加载与默认值 | `load_config()` |
| 界面 + 页面服务 | `src/ui/` | React 页面、左树右图、日志；本地页面服务 | `src/ui/server/index.ts` |
| 角色配置 | `roles/` | 七角色 `role.yaml` + prompt + payload schema | `roles/<role>/role.yaml` |
| 技能 | `skills/` | 全局共享 skill | `skills/<name>/SKILL.md` |
| 运行产物 | `runs/<run-id>/` | `artifacts/`、`logs/`、`control/`、`quarantine/`、`project/` | 整个目录 |
| 基准任务域 | `src/se/benchmark/` | 基准任务 schema 校验、快照、只读初始化、探针评分与适配器端口 | `BenchmarkAdapter` |
| 内部基准库 | `benchmarks/internal/` | 自研版本化基准任务清单、初始仓库与评分探针 | `benchmarks/internal/<id>/task.yaml` |
| 全局调度域 | `src/se/scheduler/` | 单机多 run 队列、公平调度、配额与预算闸门、JSON 崩溃恢复（D-107 / ADR-142） | `Scheduler` |
| MCP 接入域 | `src/se/mcp/` | 角色 MCP 配置、适配器注册、stdio 生命周期、工具权限与审计事件（D-108 / ADR-143） | `McpGateway` |

## 防漂移校验

每周或每次集成会话跑一遍，检查表里列的路径是否都还存在：

```powershell
Select-String -Path docs\CONTEXT.md -Pattern '`(src/|docs/|runs/)' |
  ForEach-Object { ($_.Matches[0].Value -replace '`','') } |
  Sort-Object -Unique |
  ForEach-Object { "{0}  {1}" -f (Test-Path $_), $_ }
```

出现 `False` 那一行，就是这份文件已经和代码对不上了。

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-11 | 建立；先填文档体系与运行产物，代码模块留 TBD |
| 2026-12-12 | G 域定稿：路径改为 `src/se/<domain>/`；补 runtime / contracts / config / ui server；见 [spec-infra.md](spec-infra.md) |
| 2026-12-15 | Issue #139 新增 `src/se/benchmark/` 与 `benchmarks/internal/`（D-105 / D-106） |
| 2026-12-15 | Issue #142 新增 `src/se/scheduler/` 全局调度域（D-107 / ADR-142） |
| 2026-12-22 | Issue #143 新增 `src/se/mcp/` MCP 接入域（D-108 / ADR-143） |
