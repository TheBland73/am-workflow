# 工单 106 · 步骤 17 界面加固证据

本目录归档 `feat/106-hardening` 的审查、实现回归与独立验收证据。范围只包含步骤 17 的界面加固，未开始步骤 18，也没有新增远端服务或产品流程。

## 工单与改动边界

- `106a`：服务端能力事实按真实宿主状态计算；主壳/运行工作台读取并按真实能力显示、禁用和解释原因；能力失败、撤回、恢复与迟到响应都有回归。
- `106b`：人工干预要求 `run:control`，流程布局保存要求 `run:layout:write`，并与封存/未知上下文合并为只读；服务端检查继续是最终边界。
- `106c`：命令面板具有对话框语义、Tab/Shift+Tab 焦点约束、Escape 关闭与触发元素焦点恢复。
- `106d`：生产入口与旧归档 barrel 隔离；错误边界及壳层通知使用有界 `safeErrorText`，不把原始路径、URL、栈帧、凭据样式文本或超长错误直接铺到页面。

实现和回归测试由实现方提交；`tools/verify/ticket_106.py` 由独立 `verify-author-106` 编写与维护，实现方只读该脚本。变异验证临时改动生产实现后已逐字节恢复，恢复后重新跑绿。

## 独立验收

- 脚本：`tools/verify/ticket_106.py`（最终版 1824 行，76573 字节；SHA-256 `d4ccf36495a3b3e7a3319def3acf9ce18e7630a764c21523317a2ec95b1f7f45`）。独立验收方为通过 lint/format 并将 CDP 传输改为标准库 WebSocket，更新过脚本；未改断言/验收逻辑。
- 复现命令（仓库根目录）：`uv run python tools/verify/ticket_106.py`。
- 最终结果：exit 0，`checks=77`，验收耗时 7.03 秒（恢复变异后的最终绿，墙钟 7.62 秒），输出 `TICKET106 PASS`；原始记录见 `verification/green-final.log`，结构化记录见 `verification/report.json`。
- 覆盖：隔离的生产 Vite 构建与组件夹具、真实 `app-service` 与本机会话/loopback HTTP `/api/capabilities`、真实 Chromium/CDP 下能力撤回/恢复与界面原因、真实流程拖拽后布局 `PUT` 持久化及撤回写能力后零 `PUT` 且布局文件字节不变、人工干预有无 `run:control` 的禁用/可用正反路径、命令面板真实 Tab/Shift+Tab/Escape 焦点循环与恢复、错误边界五类敏感/超长输入回退且 DOM 无泄漏。
- 关键观测：能力 GET 17 次、测试脚本 fulfilled overrides 6 次、布局 PUT 1 次（允许写场景）、reader error 为 `None`；验收结束清理 Chromium 子进程与临时 profile。

### D-098 变异验证

1. 用**最终版验收脚本**临时把 `src/ui/src/workbench/RunWorkbench.tsx` 第 64 行的活动能力选择从 `activeCapabilities ?? registry.capabilities` 变异为 `registry.capabilities`（其余逻辑不变）。
2. 同一验收命令变红：exit 1，`TICKET106 FAIL: AssertionError: timed out waiting for FlowView is editable with real layout:write active; last=False; ...`（日志第 43 行）；见 `verification/mutation-red.log` 与 `verification/mutation-red-failure.json`。
3. 按原文件逐字节恢复（9623 字节）；恢复前后 SHA-256 均为 `99f0a1ed6047722adc86dfa64ad1856d040e391a3d2833546e5a71f1bd3f15a1`。证据在 `mutation/before-after-mutation.json`、`restore-proof.json`、`RunWorkbench.tsx.orig`；最终闭环摘要见 `mutation/closure-evidence.json`。
4. 恢复后重跑 exit 0，`checks=77`、`TICKET106 PASS`；最终日志即 `verification/green-final.log`。变异前同版最终脚本也已独立完整跑绿一次，原始记录保留在被忽略的临时目录 `.se/ctx/106-verify/logs/green-lintfix.log`。

## 真实 Chromium 截图

截图位于 `screenshots/`，均为本轮独立验收生成：

| 文件 | 场景 |
| --- | --- |
| `01-shell-settings-withdrawn.png` | 主壳撤回 `settings:read` 后，“未启用”区显示模块标记与原因，能力恢复后入口回来 |
| `02-flow-readonly-denied.png` | 流程页缺少 `run:layout:write` 时只读、禁用拖动/保存并说明原因 |
| `03-workbench-control-withdrawn.png` | 工作台撤回 `run:control` 后入口隐藏、相关页面保护与原因 |
| `04-interventions-no-control.png` | 人工干预缺 `run:control` 时草稿和提交均禁用并显示原因 |
| `05-error-boundary-redacted.png` | 错误边界对敏感/超长错误统一回退，页面不出现原文片段 |

这些是真实生产构建件（含真实 shell 与真实组件夹具）经 Chromium/CDP 的页面截图，不是原生 Electron 窗口截图，也不是对无关真实用户数据的截图。

## 通用门禁

最终门禁在正式分支工作区执行，每个命令的输出与退出码保存在 `logs/`：

- `ui-build.log`：`npm --prefix src/ui run build`
- `ui-test.log`：`npm --prefix src/ui run test`
- `ui-tsc.log`：`cd src/ui && npx tsc --noEmit`
- `desktop-build.log`：`npm --prefix src/desktop run build`
- `desktop-test.log`：`npm --prefix src/desktop run test`
- `desktop-typecheck.log`：`npm --prefix src/desktop run typecheck`
- `ruff-check.log`：`uv run ruff check .`
- `ruff-format-check.log`：`uv run ruff format --check .`
- `mypy.log`：`uv run mypy src/se`
- `pytest.log`：`uv run pytest -q`
- `summary.log`：各门禁退出码汇总（以该文件与各日志末尾为准）。

## 边界与未做事项

- 本机没有可用 Electron 可执行文件，未声称完成原生 Electron 启动/快捷键/系统对话框键盘走查；桌面侧以 build/test/typecheck 为证。
- 能力刷新依赖轮询、焦点/可见性事件和自定义刷新事件；最终权限边界仍在服务端按请求校验，界面门控只防止误操作。
- `safeErrorText` 是有界展示脱敏保守规则，不替代服务端不回传密钥/路径、不泄密的职责。
- 不开始步骤 18；不新增远端服务或产品流程。
