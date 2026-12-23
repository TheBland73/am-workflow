# 步骤 18 验收证据索引

交付说明、验收矩阵、哈希与已知边界见 `docs/step18-e2e-package.md`。
本目录只归档文本与最终截图；大体积安装包和完整 Playwright trace 保留在
`src/desktop/dist/`、`src/desktop/artifacts/e2e/`，不提交 Git。

## 原始输出

- `logs/e2e-dev.log`：六场景 `SUMMARY total=6 passed=6 failed=0`。
- `logs/packaged-installed-smoke.log`：安装副本 21 项检查通过，68.1s。
- `logs/packaged-smoke-portable.log`：仓库外 win-unpacked 副本 21 项检查通过，58.1s。
- `logs/package-win.log`：Windows 安装包/便携包/blockmap 构建；未配置签名证书。
- `logs/{ui-build,ui-test,ui-tsc,desktop-build,desktop-test,desktop-typecheck,ruff-check,mypy,pytest}.log`：
  最终全量门禁原文；`ui-tsc.log` 为改在 `src/ui` 下用项目自带 `tsc` 实跑的结果。
- `verification/dev-e2e-report.json`：六场景耗时、证据对象、页面错误与控制台错误计数。
- `verification/packaged-{installed,smoke-portable}-report.json`：打包冒烟逐项检查与安装副本元数据。
- `verification/installer-verification.json`：卸载前后的路径、注册表、快捷方式与用户哨兵。

## 截图

| 目录 | 张数 | 可观察结果 |
| --- | ---: | --- |
| `screenshots/accept/` | 9 | 首页就绪、等待人工待办、无效提交拦截、二次确认、已提交待处理、刷新后正式接受、评价已接受、证据预览 |
| `screenshots/sealed/` | 9 | 封存前后待办/只读/评价/流程/证据、重启后首页/评价/历史回执 |
| `screenshots/stale/` | 4 | 已填草稿、外部过期后页面尚未得知、过期确认、服务端拒绝 |
| `screenshots/offline/` | 2 | 运行权威不可用降级、重试恢复 |
| `screenshots/degraded/` | 4 | 坏文件计数、评价降级、其他视图仍可用、修复后恢复 |
| `screenshots/isolation/` | 6 | run B 等待人工/封存只读、重启首页、切回 A 仍可操作、再切到 B 仍只读 |
| `screenshots/packaged/` | 10 | 打包应用首页、环境检查、等待人工、确认、封存、评价、证据、历史回执、重启首页/详情 |

共 44 张最终 PNG。推荐先看
[等待人工待办](screenshots/accept/02-waiting-human-todo.png)、
[刷新后正式接受](screenshots/accept/06-accepted-after-refresh.png) 与
[安装副本的工作台](screenshots/packaged/03-packaged-waiting-human.png)。

## 复跑

根目录先执行 `npm --prefix src/ui run build && npm --prefix src/desktop run build`，
再 `npm --prefix src/desktop run test:e2e`；单场景：
`npm --prefix src/desktop run test:e2e -- accept isolation`。
打包后 `node src/desktop/e2e/packaged-smoke.mjs`。自动化会自己选空闲端口、起离线假
provider、创建并清理临时项目；不愿意残留测试数据时只需确认没有遗留 Electron/Python 进程。
