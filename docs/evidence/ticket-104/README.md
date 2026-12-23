# 工单 104 验收证据（步骤 14 · 干预工作台）

本目录保存夜间续作**最终交付版本**的可复核证据。实现提交为
`558dc34`（`feat(step14): restore controlled interventions workbench`），
在正式工单拆分 `104a`–`104e` 的统一因果关系下交付。此前的 `step-14`
探索实现和 `night-s14-a2` 分支不作为最终验收对象。

## 结论

独立校验脚本 `tools/verify/ticket_104.py` 在最终实现上返回 `ok: true`：

- **137** 条浏览器验收检查全部为 `true`，浏览器运行时异常为空、控制台错误为空；
- 全量门禁 9 项全部退出 `0`，包括先构建 UI 后运行的全量 `pytest`；
- D-098 变异验证：将验收实现改坏后，同一校验脚本非零退出、浏览器检查打红；
  还原后源文件哈希和 diff 均回到原值，再跑同一校验脚本全量通过。

校验脚本的 SHA-256：
`f44bae38be2f5b4844450c935f1e4ca385e8368ea2a9ad7aab318da722bba439`。
脚本由未实现本票的 `verifier-104` 独立适配、修订；实现方只运行，未编辑该脚本。

## 原始运行结果

最终实现 `558dc34` 的完整基线运行：

| 项目 | 命令 | 退出码 | 原始结果 |
|---|---|---:|---|
| UI 构建（`src/ui`） | `npm run build` | 0 | 159 modules transformed；built in 976ms |
| UI 测试（`src/ui`） | `npm test` | 0 | Test Files 38 passed；Tests 406 passed |
| UI 类型检查（`src/ui`） | `npx tsc --noEmit` | 0 | 无诊断 |
| Desktop 构建（`src/desktop`） | `npm run build` | 0 | 主进程、preload 与页面构建均成功 |
| Desktop 测试（`src/desktop`） | `npm test` | 0 | Test Files 8 passed；Tests 43 passed |
| Desktop 类型检查（`src/desktop`） | `npm run typecheck` | 0 | 两个 tsconfig 均通过 |
| Python lint | `uv run ruff check .` | 0 | `All checks passed!` |
| Python 类型检查 | `uv run mypy src/se` | 0 | `Success: no issues found in 53 source files` |
| 全量 Python 测试 | `uv run pytest -q` | 0 | `472 passed, 2 deselected in 143.19s` |

完整外层命令退出 `0`，`verification-summary.json` 记录 `ok: true`、`checks: 137`，
耗时约 205.5 秒。门禁原始输出见 [`logs/verification-summary.json`](logs/verification-summary.json)
和 [`logs/gate-*.log`](logs/)；浏览器逐项断言见同一汇总中的 `browserChecks` 以及
[`logs/browser-observations.json`](logs/browser-observations.json)。

### D-098 变异—还原—复跑

<!-- MUTATION_EVIDENCE_START -->
- **原字节**：`src/ui/server/control-store.ts` 为 86 行，SHA-256
  `48a866a2180cf87aab64304ff344491d789562e313d7684b749251444d88d34a`。
  `mutation/red-control-store.before.sha256` 与
  `mutation/red-mutation.diff` 保留了变异前的摘要和实际 diff。
- **临时改坏**：仅将 `control-store.ts:65` 的队列文件正文从紧凑单行
  `JSON.stringify(checked.command)` 改成带缩进的
  `JSON.stringify(checked.command, null, 2)`，模拟绕过正常资源装配器写到盘上的
  非规范格式。行列结构、文件名、幂等键与 HTTP 逻辑均未改。
- **打红**：用最终校验脚本重跑全量门禁和 API 验收。脚本非零退出，在 API
  断言时抛 `AssertionError: resume: command file must be one compact JSON
  document + newline`；当时的 `verification-summary.json` 为 `ok: false`、
  `checks: 74`。完整 traceback 在
  [`mutation/red-failure.txt`](mutation/red-failure.txt)，逐项结果在
  [`mutation/red-verification-summary.json`](mutation/red-verification-summary.json)。
- **原字节恢复**：以原文件逐字节恢复，恢复后 SHA-256 回到
  `48a866a2180cf87aab64304ff344491d789562e313d7684b749251444d88d34a`，
  与备份 `bytes == bytes` 相等，`git diff` 字节数回到 `0`。
- **复跑全绿**：同一脚本再次全量运行，`ok: true`、`checks: 137`、137/137 条
  浏览器检查为 `true`，耗时 204.5 秒；9 项门禁重新全部退出 `0`。逐项结果在
  [`mutation/green-restored-summary.json`](mutation/green-restored-summary.json)。
<!-- MUTATION_EVIDENCE_END -->

## 验收场景与证据

浏览器证据由真实应用服务、真实静态构建产物和真实 Chromium 会话产生；隔离网关
复用正式 `app-service` 与 `control-store`，只固定测试所需的时间、会话及场景状态。
网关原始命中记录保存在 [`logs/gateway-hits.jsonl`](logs/gateway-hits.jsonl)，服务
响应保存在 [`logs/api-log.json`](logs/api-log.json)。

### 1. 中枢总览、筛选、主题与无障碍

任务中枢正好显示 7 个需要处理的干预项目；已完成、`evaluation-control` 和无预算的
项目被过滤；阻塞的评估优先显示。亮色、暗色与跟随系统可切换，且主操作色随主题
变化；窄至 390px 的亮/暗页面均无横向溢出；减少动态效果偏好会把主过渡和动画时长
降到 0。Tab 遍历能到 `T-RISK`，焦点轮廓可见，Enter 可切换选择。

| 亮色总览（1440） | 暗色总览（1440） | 窄屏暗色（390） |
|---|---|---|
| ![亮色任务中枢](screenshots/104-hub-light-1440.png) | ![暗色任务中枢](screenshots/104-hub-dark-1440.png) | ![窄屏暗色任务中枢](screenshots/104-hub-narrow-dark-390.png) |

原始截图：[亮色](screenshots/104-hub-light-1440.png)、
[暗色](screenshots/104-hub-dark-1440.png)、
[跟随系统暗色](screenshots/104-hub-system-dark-1440.png)、
[窄屏亮色](screenshots/104-hub-narrow-light-390.png)、
[窄屏暗色](screenshots/104-hub-narrow-dark-390.png)、
[键盘焦点](screenshots/104-keyboard-todo-focus-1440.png)。

### 2. 任务类低风险确认

`T-RISK` 修改前打开模态确认，标题通过 `aria-labelledby` 关联；摘要显示所选选项与
去除首尾空白后的理由。打开确认不入队；焦点移到危险动作；Escape 关闭而不提交，
并保留选项、理由与幂等键。真正提交后才产生待处理回执。

![任务确认](screenshots/104-task-risk-confirm-1440.png)

### 3. 评估判定、下游条件与待处理回执

阻塞评估展示 `accept`、`request_revision`、`terminate`，并暴露规则和阻塞发现。
风险确认使用 `alertdialog`，包含准确目标、所选动作、下游条件摘要、逐行条件和
裁剪后的理由。必填下游条件缺失时阻止确认，错误通过 `role=alert` 宣布并接收焦点，
不发送 POST；编辑草稿会轮换幂等键。通过后焦点落在危险确认按钮，确认前不入队；
提交中锁定字段，确认后进入准确命名队列文件的待处理回执，正式运行数据不变。

![评估确认](screenshots/104-evaluation-confirm-1440.png)

![评估待处理回执](screenshots/104-evaluation-pending-1440.png)

校验还真实观察了规范化语义请求体、同一 `Idempotency-Key` 的单个 POST、语义
拒绝响应及刷新不重复 POST。相关截图：
[校验失败](screenshots/104-evaluation-validation-1440.png)、
[提交中](screenshots/104-evaluation-submitting-1440.png)、
[语义拒绝](screenshots/104-evaluation-semantic-rejected-1440.png)。

### 4. 暂停与重启类干预

运行中的 run 只显示暂停干预；`kill_running` 默认未勾选，不显示理由/变更字段。
勾选后确认摘要包含中断后果，焦点落到危险按钮，Escape 保留勾选状态；用户取消
勾选后提交无需风险确认、字段进入锁定并持久化准确的
`{"kill_running":false}`。重启只提供非风险动作，不显示理由，不触发风险确认，
队列文件只含规范的 `task_id`，不含票号或尝试次数。

原始截图：[暂停确认](screenshots/104-pause-kill-confirm-1440.png)、
[暂停待处理回执](screenshots/104-pause-pending-1440.png)、
[重启待处理回执](screenshots/104-rerun-pending-1440.png)。

### 5. 幂等、故障重试与外部状态变化

- 同一键的重复待处理请求得到真实 HTTP `409`，已有 pending 文件未被覆盖；
  界面以 `alert` 保留原草稿、选择和键。
- 已处理请求得到真实 HTTP `200 already_processed`，界面不声称正式状态已被替换，
  不创建 pending 文件，也不改写已完成记录。
- `400`、`403`、映射后的 `500` 与连接中断均保留输入、选择和原幂等键，提供同键
  重试且不会意外再次弹出非风险动作的确认；失败不产生 pending 文件。
- 五步故障场景实际收到状态序列 `400, 403, 503, 0, 202`；五次 POST 共用同一
  `Idempotency-Key`，最终只成功入队一次，重试内容已按规范裁剪。
- 同状态指纹变化会禁用旧草稿并保留键和输入；目标消失后显示 orphan 上下文和旧
  草稿，旧草稿无法提交。竞态中唯一一次合法 `202` 成功入队后，即使目标随后消失，
  回执仍保持原键和锁定，刷新不追加控制 POST，正式状态不被 UI 改写。

![故障重试](screenshots/104-fault-400-retryable-1440.png)

![故障恢复并待处理](screenshots/104-fault-recovered-1440.png)

![状态指纹变化后的过期草稿](screenshots/104-stale-fingerprint-1440.png)

![目标消失后的孤立草稿](screenshots/104-orphan-draft-1440.png)

![目标消失后仍保留的已入队回执](screenshots/104-orphan-submitted-receipt-1440.png)

其他原始截图：
[409 重复待处理](screenshots/104-duplicate-pending-1440.png)、
[已处理](screenshots/104-already-processed-1440.png)、
[网络中断重试](screenshots/104-fault-network-retryable-1440.png)、
[失败/等待人工的只读态](screenshots/104-readonly-failed-1440.png)。

## 边界

本工单交付的是**干预工作台与待处理命令写入协议**的完整验收，不把它表述为已在
真实运行中执行了暂停、终止、重启或评估裁决。独立校验确认：提交只写规范命令到
待处理队列，正式运行/评估状态保持不变；等待人工处理的票与执行失败的任务是只读，
没有可执行命令控件。该边界与本票“受控确认、幂等提交、故障可恢复、外部变化不
覆盖”的验收直接对应。

## 本地复现

在仓库根目录执行（依赖安装一次即可；证据目录须为空目录或不存在的目录）：

```powershell
uv sync
npm --prefix src/ui ci
npm --prefix src/desktop ci
uv run python tools/verify/ticket_104.py --evidence-dir C:\Temp\ticket-104-repro
```

校验脚本正常结束应退出 `0`，其 `verification-summary.json` 应为 `ok: true`、
`checks: 137`。脚本不会修改正式源码。
