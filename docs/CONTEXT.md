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
| 文档体系 | `docs/` | 规格、决策、术语、背景与验收证据 | `README.md` |
| CLI | `src/se/cli/` | 子命令入口：run / usage / seal / check / gc | `main()` |
| Python 包入口 | `src/se/__init__.py` | 组合配置、执行器与探针，暴露 `run()` | `run()` |
| 配置 | `src/se/config/` | `se.toml` 加载、默认值与配置校验 | `Config` / `load_config()` |
| 契约校验 | `src/se/contracts/` | 校验运行产物 schema、词表和引用 | `check_schema` / `check_vocab` / `check_refs` |
| 编排器 | `src/se/orchestrator/` | 读图、算依赖、派票、收结果、写状态、封存 | `Orchestrator` |
| 运行时 | `src/se/runtime/` | 执行器 / 模型端口：规划、直调、OpenAI 兼容与 CLI 适配；提取 usage | `ExecutorAdapter` |
| 用量观测 | `src/se/usage/` | usage 旁路契约、账本、查询与保留清理；不参与判定 | `se.usage`：`load_usage` / `summarize_usage` / `record_usage` / `prune_usage` |
| 角色配置 | `roles/` | 八个固定角色的 `role.yaml`、`prompt.md` 与 `output.schema.json` | `roles/<role>/role.yaml` |
| 角色加载 | `src/se/roles/` | 加载并校验角色配置与输入切片段 | `load_roles()` |
| 评价 | `src/se/evaluation/` | 三席评审、规则门与评价报告 | `EvaluationRunner` / `decide_round` |
| 验收 | `src/se/acceptance/` | 验收合同、接受记录与验收执行 | `freeze_contract` / `run_acceptance` |
| 探针 | `src/se/probe/` | 跑测试、看退出码，只认客观结果 | `ProbeRunner` |
| git 适配 | `src/se/vcs/` | worktree / diff / rebase / merge / reset | `GitAdapter` |
| 变更日志 | `src/se/changelog/` | 从 git diff 生成 changelog | `ChangelogWriter` |
| UI 工作台 | `src/ui/src/` | React 壳、run 工作台、状态、核心端口与模块装配 | `modules/index.ts`（`workbenchRunModules`） |
| 用量与成本面板（UI） | `src/ui/src/modules/usage/` | 独立只读 run 模块；经 run-data 端口读 usage 摘要，局部降级 | `usageModule` / view `usage.cost` |
| 本地页面服务 | `src/ui/server/` | 本地 HTTP API、运行监督、设置、布局、共享只读 run-data 访问与控制队列 | `app-service.ts` / `index.ts` / `run-access.ts` |
| 桌面壳 | `src/desktop/` | Electron 窗口、预加载、本地服务引导与打包 | `src/desktop/src/main/index.ts` |
| 共享契约 | `src/shared/` | UI、桌面与本地服务共享的 TypeScript 契约 | `app-contract.ts` 等 |
| Python 测试 | `tests/` | 单元测试、端到端测试与假 CLI 夹具 | `conftest.py` |
| 界面测试 | `src/ui/src/__tests__/` | React 组件与交互测试（Vitest + Testing Library） | `npm --prefix src/ui test` |
| 桌面测试 | `src/desktop/tests/` | Electron 主进程、预加载、安全与运行监督测试 | `npm --prefix src/desktop test` |
| 工单独立验收 | `tools/verify/` | 按工单编号执行的独立验收脚本 | `ticket_*.py` / `*.mjs` |
| 辅助工具 | `tools/` | 启动器构建、文档巡检、干净克隆检查与离线假模型服务 | 各脚本入口 |
| 运行产物 | `runs/<run-id>/` | `artifacts/`、`targets/`、`evaluations/`、`acceptances/`、`logs/`、`control/`、`quarantine/`、`project/`、`usage.jsonl`/`usage.json`（旁路账本） | 整个目录 |

## 防漂移校验

每周或每次集成会话跑一遍，检查表里列的路径是否都还存在：

```powershell
Select-String -Path docs\CONTEXT.md -Pattern '`((?:src|docs|runs|roles|tests|tools)/[^`]+)`' -AllMatches |
  ForEach-Object { $_.Matches } |
  ForEach-Object { $_.Groups[1].Value } |
  Where-Object { $_ -notmatch '<' } |
  Sort-Object -Unique |
  ForEach-Object { "{0}  {1}" -f (Test-Path $_), $_ }
```

出现 `False` 那一行，就是这份文件已经和代码对不上了。

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-11 | 建立；先填文档体系与运行产物，代码模块留 TBD |
| 2026-12-12 | G 域定稿：路径改为 `src/se/<domain>/`；补 runtime / contracts / config / ui server；见 [spec-infra.md](spec-infra.md) |
| 2026-12-27 | 同步当前源码布局：补角色、评价、验收、UI/桌面/共享契约及 tests/tools；移除已不存在的 agents、tracker、skills；扩展漂移校验路径范围 |
| 2026-12-30 | 集成 #157：补用量观测模块、CLI usage 子命令与旁路账本；UI 面板以独立 run 模块 `usage.cost` 接入 `workbenchRunModules`，经当前 `HttpRunDataPort` 读取，旧 `/data/usage.*` 仅兼容 |
