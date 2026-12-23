# #105 · 回执、只读保护与人工动作追溯

本目录记录 V2-15 / 步骤 15 的可复核证据。实现说明见 [步骤 15 交接](../step15-receipts-readonly.md)，独立验收脚本是 `tools/verify/ticket_105.py`（1645 行，SHA-256 `5b23b1a502c89bdaed347fa623f670121b8d3f0aa32a3d470b130b7be10a88ac`）与 `tools/verify/ticket_105_ui.py`（834 行，SHA-256 `276faa896c6fe9ab764c78aa35991c3cb46f1ff1cc90b4ef8278e76ee70b65cb`）。

## 复现

先按仓库流程准备 UI 构建和 Python 环境，再在工作树根运行：

```powershell
npm --prefix src/ui run build
python tools/verify/ticket_105.py --evidence-dir .se/verify-105/local-repro
```

脚本自建临时应用数据、运行目录和本地 Chromium/CDP，不访问远端模型或公网。它不修改实现脚本，也不调用真人在用的应用数据目录。完整全量约 65 秒，其中批量上限压力阶段约 48 秒。

独立验收与通用门禁分开记录；最后又复跑并归档了以下九项：

```powershell
npm --prefix src/ui run build
npm --prefix src/ui run test
Push-Location src/ui; npx tsc --noEmit; Pop-Location
npm --prefix src/desktop run build
npm --prefix src/desktop run test
npm --prefix src/desktop run typecheck
uv run ruff check .
uv run mypy src/se
uv run pytest -q
```

## 截图

六张均为真实 Chromium 对真实构建产物和真实 `app-service` 的抓取，不是设计稿或手绘模拟。截图是 1440×1200 的可滚动页面顶部，长列表/折叠详情以验收断言补充。

| 截图 | 可观察结果 |
| --- | --- |
| [01 等待处理](screenshots/01-waiting-local-receipt.png) | `202 submitted` 只标为本机历史，等正式记录出现前仍待核对 |
| [02 排队重复被拒](screenshots/02-queued-rejected.png) | 同一排队命令返回 `409 DUPLICATE_PENDING`，没有第二条命令；拒绝尝试与本机回执并列保留 |
| [03 正式人工结果](screenshots/03-formal-human.png) | 自动结论、人工决定、接受记录三份正式来源同时存在；理由、要求修改、条件与原始字段可展开 |
| [04 封存只读：已有草稿](screenshots/04-sealed-readonly.png) | 封存前已填写的真实浏览器草稿保留原文；表单与提交按钮禁用、丢弃入口不显示，并说明“运行已封存，只能查看” |
| [04b 封存只读：无草稿](screenshots/04b-sealed-no-draft.png) | 无待办的封存 run 仍可看历史，没有可操作草稿；绕过界面直接 POST 会被服务端 `RUN_SEALED` 拒绝 |
| [05 清空仅本机](screenshots/05-cleared-local-only.png) | 清除后本机段为空，正式决定、接受记录和被拒原件仍在；另一 run 的本机记录不受影响 |

## 一次最终验收的原始结果

独立脚本末次完整运行在工作树 `.se/verify-105/full-final`，退出码 0，`failure.txt` 不存在：

```text
TICKET105 PASS assertions=304/304 seconds=65.04 evidence=D:\Project\SE\.se\worktrees\105\.se\verify-105\full-final
VERIFY_EXIT=0
```

落盘摘要 `verification-summary.json` 为 `ok:true`、`error:""`、`seconds:65.02`，304 项检查全部 `ok:true`。脚本最终字节摘要见上；检查索引已归一为 [compact 摘要](logs/verification-summary-compact.json)（保留逐项 `ok` 和原文标签，省略含大段临时目录回显的 `detail`/`report`）。

304 项包括真实应用服务/会话/回执/封存/布局/白名单边界共 99 项 HTTP 检查、真实 Chromium 场景 33 项 UI 检查、48 项批量上限检查、6 项重启检查，以及逐次读取账本隔离和基础设施检查。批量上限阶段实际保留 2000 条、总淘汰 25 条；其摘要在 [limits-summary.json](logs/limits-summary.json)，重启后的完整本机账本快照在 [restart-log.json](logs/restart-log.json)。

九项门禁的原始日志位于 [logs](logs/)。最终退出均为 0：

| 门禁 | 原始输出末尾 | 日志 |
| --- | --- | --- |
| UI build | `✓ built in 830ms` | [build.log](logs/build.log) |
| UI test | `Test Files  38 passed (38)` / `Tests  406 passed (406)` / `Duration  14.61s` | [ui-test.log](logs/ui-test.log) |
| UI `tsc --noEmit` | 无错误输出；`ui-tsc exit=0` | [ui-tsc.log](logs/ui-tsc.log) |
| Desktop build | 主进程、preload、renderer 三段均 built；`desktop-build exit=0` | [desktop-build.log](logs/desktop-build.log) |
| Desktop test | `Test Files  8 passed (8)` / `Tests  43 passed (43)` | [desktop-test.log](logs/desktop-test.log) |
| Desktop typecheck | 两个 tsconfig 均无错误输出；`desktop-typecheck exit=0` | [desktop-typecheck.log](logs/desktop-typecheck.log) |
| ruff check | `All checks passed!` | [ruff-check.log](logs/ruff-check.log) |
| ruff format check | `259 files already formatted` | [ruff-format.log](logs/ruff-format.log) |
| mypy | `Success: no issues found in 53 source files` | [mypy.log](logs/mypy.log) |
| 全量 pytest | `472 passed, 2 deselected in 142.57s (0:02:22)` | [pytest.log](logs/pytest.log) |

全量 pytest 在 UI build 后执行；两个带 `live` 标记的既有测试按仓库配置不选，离线完成。UI/desktop 测试数量与 #104 基线相同：本票没有改弱或删除既有断言，304 项新增黑盒验收由独立验收方编写，实现方只读。

桌面端四份日志、UI tsc 是独立验收退出后由主流程补跑的最后一次门禁，针对同一未再改动的实现；此前独立方运行的同类门禁也全部通过。文档/README 不计入代码验收。

## 覆盖定位

### 回执落盘、隔离与生命周期

- HTTP 检查覆盖未授权无读写副作用、跨 Origin 写被 403、非法/编码斜杠 run-id 访问本地端点被拒；本机回执读取不泄露会话令牌。
- 真实 `POST /control` 响应之后才追加观察，依次覆盖 `202`、同键 `409 DUPLICATE_PENDING`、已处理 `200`、服务形状 `400`、封存 `409 RUN_SEALED`、内部 `500` 与客户端网络失败。写入失败不改变控制端点原响应；队列文件原字节不被触碰。
- 同键重复尝试保留原排队正文与幂等键；浏览器不自动重发成功请求，网络结果未知时保留原键及本机失败观察，后续是否重试仍由人决定。本机记录按尝试追加，不把重复观察解释为重复命令。
- 每 run 200 条、跨 run 2000 条与 `droppedCount` 由真实批量写入、并发写、越界与重启复验。`restart` 证明封存拒绝、网络未知、`500` 失败、显式清空及时间戳在服务重启后仍成立；旧会话失效。
- 损坏账本按 `unreadable` 返回，不以空账本覆盖，也拒绝悄悄追加覆盖；显式清除仅删该 run 本机文件。删除 run 目录后旧本机回执仍可见但正式来源 reported absent，界面不会把它说成当前正式结果。

### 来源与关联

正式投影读取已有的评价账本（自动结论、HumanDecision、AcceptanceRecord）与 RunStore 已确认事件；不调用评价器、不重算规则、不读 `control/done/`，也不从事件猜一个未落盘的正式决定。旧轮次按各自 ID 与时间保留，新人工结论不会替换之前自动结论；同编号的接受/HumanDecision/事件只计一次。

| 本机观察到什么 | 历史页怎么显示 | 正式结果如何确认 |
| --- | --- | --- |
| `202 submitted` | 已提交，待编排器处理；仅有本机记录时明确“待核对” | 只靠后续 RunStore 刷新、人工决定/接受/拒绝原件；不自动重探 |
| `200 processed` | 已处理；可能关联同键正式条目，无对应正式依据仍为待核对 | 正式状态/决定/接受/拒绝记录 |
| `409 DUPLICATE_PENDING` | 重复幂等键，待处理中；仍待核对 | 原始排队被消费或被拒绝的正式记录 |
| `409 RUN_SEALED`、`400/403`、其他失败 | 服务拒绝或失败；本质是本次尝试的观察 | 不产生正式生效；核对原因为准 |
| 浏览器网络失败 | 网络结果未知，`httpStatus:null`；本机不猜成功或失败 | 正式记录、允许的拒绝原件与再次核对 |
| 本机与正式同键唯一匹配 | 关联线索提示；正式卡仍独立保留权威标签 | 权威记录本身 |
| 无线索、多个正式键线索或只有同键拒绝 | 待核对或并列展示，不强行配成同一动作 | 可选到对应正式 ID 核对 |

编码映射和界面标签在 `src/ui/src/modules/interventions/history.ts:198-225`；关联仅按键精确小写比较，来源在 `:127-196`、`:253-322`。`HistoryView.tsx:56-132` 只读分栏；清空按钮只调用本机清除端点并二次确认。

### 只读边界不是按钮装饰

- `app-service.ts:690-691,881-915,974-1002` 把本机端点挂在真实会话服务上，控制队列结果先由既有校验器决定，再异步保存观察；额外路由不接受任意文件路径。
- 服务级检查覆盖：有效布局 PUT 只改允许的布局，未封存成功；封存 run 的布局 PUT/POST 被拒且整 run 字节不变；布局失败不影响其他数据。`state.json`/manifest 等无通用写通道，直接尝试写只返回不存在/方法拒绝。
- 白名单检查覆盖编码斜杠、反斜杠穿越、`control/done/` 等禁止来源、非法方法及未认证/错误凭证；正常允许的 `control/rejected/<uuid>.json` 与 `.reason.json` 可读，不扩大任何读取例外。
- 浏览器真实封存把仍有输入的旧草稿转为只读，同时保留原文与历史/证据入口。页面上下文直接 POST 绕过禁用按钮得到 `RUN_SEALED`，封存目录前后逐字节一致。首次陈旧目标消失后同样不提供可提交表单。
- 被拒演示同时含合法原因、缺 reason 的 `rejected (no reason)` 与坏原因原样文本；坏原件不会拖垮其他被拒或正式卡。正式阅读页仍无布局编辑、评价/接受/决定修改入口。

## 关键实现索引

- `src/shared/local-receipts.ts:5-64`：非权威来源常量、200/2000 上限、七种结果和白名单形状守卫。
- `src/ui/server/local-receipts.ts:87-124`：应用数据目录串行事务、同目录临时文件、写后落盘再原子替换；`:129-175` 损坏判定与跨 run 淘汰；`:177-253` 追加/读/清除、响应映射与仅接受网络失败观察。
- `src/ui/src/core/control/receipts.ts:26-107`：超时/中止/错误码归类与受控本机回执端口，不持有新的命令键。
- `src/ui/server/app-service.ts:690-691,881-915,974-1002`：真实会话下 GET/POST/DELETE 本机端点与 `submitControl` 后置保存。
- `src/ui/src/modules/interventions/history.ts:127-196`：正式记录投影；`:198-250` 结果口径、幂等键关联与时间线；`:253-322` 拒绝原件读取和独立降级。
- `src/ui/src/modules/interventions/HistoryView.tsx:56-132`：四段只读历史与仅本机清除。
- `src/ui/src/modules/interventions/InterventionsView.tsx:84-92,175-188,226-234`：回执页切换、网络失败留痕、封存/未就绪只读原因。
- `src/ui/src/modules/interventions/DraftForm.tsx:105,144-146,172-178`：可解释只读与禁用写入口，保留现有草稿输入。

## 已知边界

- 本机回执是单机便利与提交线索，不是审计合规担保或正式状态副本；远端模型/真实编排器消费、跨设备同步、导出、全部数据删除与签名证明不在本票。
- 进程被强杀在 `rename` 前的半写恢复没有做崩溃注入；常规写入失败、损坏已有账本、重启后的落盘与读取已经覆盖。临时文件留在本机目录且不被当作正式账本。
- 已处理 `200` 或 202 都没有被写成“已生效”；没有可靠幂等键线索的旧正式记录保持独立、不可强关联。同键存在拒绝原件但同时也存在正式记录时仍显示正式权威，而不把拒绝旧尝试覆盖掉。
- 未开始步骤 16；不回写或改写封闭的 #104 证据。
