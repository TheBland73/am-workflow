# 步骤 18 · 端到端验收与 Windows 交付包

> 2026-12-23 · 分支 `feat/18-e2e-package` · 只完成步骤 18，停在本步交付；未开始步骤 19。

## 结论

桌面真实链路 E2E 六场景通过；Windows 安装包、便携包与未打包目录产出完成；
静默安装后的独立目录启动冒烟、卸载与重启复验通过。交付证据在
`docs/evidence/ticket-18/`，原始完整 trace 留在被忽略的 `src/desktop/artifacts/e2e/`。

## 运行形态与改动

- `src/desktop/e2e/harness.mjs`：启动真实 Electron 主进程、真实 Node 回环
  app-service、真实 Python 运行时；只把模型 HTTP 换成离线假 provider。
  临时项目、用户数据目录、端口彼此隔离，结束后核对没有遗留后端进程并清理临时目录。
- `src/desktop/e2e/run.mjs`：`accept / sealed / stale / offline / degraded / isolation`
  六个独立场景，产出 JSON、日志、截屏；单场景可单独重跑。
- `src/desktop/e2e/packaged-smoke.mjs`：把交付的未打包目录复制到仓库外运行，
  或经 `SE_PACKAGED_EXE` 直接运行已安装副本；核对安装包哈希、清除开发环境变量、
  真实写操作、封存只读、重启恢复与本机回执。
- `tools/fake_provider.py`：保留旧规划模式，新增结构化讨论/目标/文档/评审/评价
  回复；`owner-decision` 第一轮需求席产生一条阻断项，使运行真的停在等待人工。
  不生成作者修订回复；不修改编排语义。说明见 `docs/fake-provider.md`。
- `src/desktop/scripts/prepare-runtime.mjs`、`electron-builder.yml`、`resources/`：
  将本机 CPython、venv 依赖、`se` 后端、角色数据、已构建 UI 与 Node 侧产物装入
  NSIS 安装器、便携包与 `win-unpacked`。
- `src/desktop/src/main/index.ts`、`src/ui/server/app-service.ts`：
  打包模式定位随包 Python 与后端，并把受限环境传给后端服务；开发模式保留原入口。
- `src/desktop/src/main/navigation-policy.ts`、`src/ui/src/shell-main.tsx`、
  `src/ui/src/workbench/run-route.ts`：修复从首页进入工作台后的合法 URL 导航，
  只放行同源且 run-id 合法的 `/runs/:id`、`/run/:id` 入口。

## 验收矩阵

| 入口 | 真实经过 | 结果与证据 |
| --- | --- | --- |
| accept · 开发入口 | 建目标 → 起 run → 等待人工 → 填草稿 → 无效提交被拦 → 二次确认 → 待处理回执 → 刷新后正式接受 → 评价已接受 | PASS 29.1s；run `…ec628080`，seq=33，评价 `accepted`，控制文件 `control/done/d759f28e-….json` |
| sealed · 封存 | 外部终止活动运行 → 刷新为终止/只读 → 正式文件哈希不变 → 重启仍只读且回执仍在 | PASS 38.7s；run `…2e9a9764`，seq=23，`failed/terminated`，8 个正式文件哈希保持不变 |
| stale · 过期草稿 | 页面先填草稿 → 外部使草稿过期 → 提交被拒并展示本地回执/未生效 | PASS 24.9s；run `…029ebf84`，直接提交键与过期键不同，`rejectedUi=true` |
| offline · 断网降级 | 浏览器层中止运行权威服务请求 → 保留待办并显示降级与重试 → 恢复后重提交成功 | PASS 24.4s；run `…50d2b7ce`，seq=22，恢复后的待办保留 |
| degraded · 坏数据 | 损坏评价文件 → 时间线计数显示坏行/重复 → 其余视图可用 → 恢复文件后重读成功 | PASS 43.0s；`未确认 0 坏行 1 重复 31 未识别类型 0`，`restored=true` |
| isolation · 多运行隔离 | 活动 run A 与封存 run B 来回切换 | PASS 63.0s；两 run 状态哈希互不污染，seq 分别 22/23 |
| win-unpacked · 仓库外副本 | 复制交付目录到临时目录，清开发环境变量，起真后端与 Electron，走接受、封存、重启 | PASS 58.1s；21 项检查通过，副本 SHA-256 `2B86131B…3F97` |
| installed · 安装副本 | 由静默安装后的 `installed\SE.exe` 同样走完真实链路 | PASS 68.1s；21 项检查通过，安装副本哈希与 win-unpacked 一致 |
| installer · 生命周期 | 静默安装 → 检查运行时资源/快捷方式/注册表 → 卸载 → 检查用户文件 | 卸载退出码 0；安装目录/快捷方式/注册表项消失；项目哨兵与用户数据哨兵原样保留 |

六场景汇总原文：`SUMMARY total=6 passed=6 failed=0`，逐项
`RESULT accept/sealed/stale/offline/degraded/isolation: PASS`；各场景 `pageErrors` 均为空。
开发场景的控制台错误是负向请求自身触发的 404/409/连接拒绝，未出现未捕获页面异常。

## 交付物

位于 `src/desktop/dist/`（构建产物不入 Git，哈希与日志已归档）：

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `SE-Setup-0.1.0-x64.exe` | 145,062,950 | `9117814718ED7DB72885BF06BA489699B2A7A18E6F44C0C21D158C488FF25C6D` |
| `SE-Portable-0.1.0-x64.exe` | 128,416,320 | `DCA9F36475A15C0AFD0C71D6F218388F0E494BF960E192639FA737F4191B4467` |
| `win-unpacked/SE.exe` | 250,923,008 | `2B86131B2E4294AC6046FA346D5BA2413645E67342FB9BB2F2739800496D3F97` |

应用内产品版本 `0.1.0`，Windows x64，NSIS 非一键/可按当前用户安装，删除应用不主动删除
`%APPDATA%\SE` 用户数据。构建日志显示未配置代码签名证书，签名被跳过。

## 通用门禁（原始日志在 `docs/evidence/ticket-18/logs/`）

| 命令 | 原始摘要 |
| --- | --- |
| `npm --prefix src/ui run build` | exit 0；vite 构建成功 |
| `npm --prefix src/ui test` | `Test Files 43 passed (43)`；`Tests 420 passed (420)` |
| `src/ui/node_modules/.bin/tsc.cmd --noEmit -p src/ui/tsconfig.json` | exit 0，无诊断输出 |
| `npm --prefix src/desktop run build` | exit 0；main/preload/renderer 均构建成功 |
| `npm --prefix src/desktop test` | `Test Files 8 passed (8)`；`Tests 43 passed (43)` |
| `npm --prefix src/desktop run typecheck` | exit 0，无诊断输出 |
| `uv run ruff check .` | `All checks passed!` |
| `uv run mypy src/se` | `Success: no issues found in 53 source files` |
| `uv run pytest -q` | `472 passed, 2 deselected in 194.47s`（deselect 为仓库既有配置） |

## 复现

```powershell
npm --prefix src/ui ci
npm --prefix src/desktop ci
npm --prefix src/ui run build
npm --prefix src/desktop run build
npm --prefix src/desktop run test:e2e
npm --prefix src/desktop run test:e2e -- accept isolation
npm --prefix src/desktop run package:win
node src/desktop/e2e/packaged-smoke.mjs
```

单场景截图、日志、完整 JSON 见 `docs/evidence/ticket-18/README.md`。设置
`SE_PACKAGED_EXE=<安装目录>\SE.exe` 可对安装副本复跑打包冒烟；
`SE_PACKAGED_REPORT=<路径>` 可指定报告落点。

## 已知边界与未做事项

1. 安装器仅以静默、当前用户、自选临时目录方式验证；未逐步点击交互向导、未验证
   系统级安装、自动更新、代码签名或 SmartScreen 表现。便携包文件已生成并校验哈希，
   冒烟直接运行的是仓库外复制的 `win-unpacked\SE.exe`，未把便携单文件外壳当作已启动证据。
2. 打包冒烟覆盖真实后端、UI、文件落盘、封存只读与重启；不重跑全部六个故障注入场景，
   这些由开发入口矩阵承担。
3. 假 provider 仅用于离线演示/验收，不随应用生产路径启用；未伪造真实模型调用、
   作者修订回复或步骤 19 后续能力。
4. 本轮未提交安装包二进制到 Git 或 GitHub Release；仓库提交的是实现、测试、打包配置与证据文档。
5. 未修改编排语义，未开始下一阶段；发布渠道、签名证书属于后续产品运维取舍。
