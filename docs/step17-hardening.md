# 步骤 17 · 界面加固审查与修复记录

审查日期：2026-12-23。范围是已落地的本机工作台、运行域、启动向导、评价、证据、流程和人工控制页；不开始步骤 18，不增加远端服务或产品流程。

## 结论

完成的是一轮以真实入口和真实能力事实为准的加固：默认入口与运行入口不再经过归档 barrel 拉入旧状态/旧页面；能力列表按服务端实时事实刷新并在失败时撤回；运行内模块按实际能力显示或停用；命令面板具备 Tab 焦点约束与关闭后焦点恢复；错误边界不再直接把异常栈、路径、URL 或带标签的凭据文本铺到页面。服务端已有校验继续是最终边界，界面禁用不替代服务端拒绝。

审查也发现并记录下列边界：没有可用的 Electron 可执行文件，因此没有声称完成真实 Electron 键盘走查。本轮已由独立验收用真实生产构建（shell 与真实组件夹具）、真实 app-service / loopback HTTP 和 Chromium/CDP 留下 5 张新截图：能力撤回与原因、流程只读拒绝写入、工作台撤回控制能力、人工干预缺控制能力、错误边界脱敏；键盘焦点陷阱与恢复、真实拖拽持久化也有同轮运行断言。既有窄屏/主题/封存证据另作相邻回归，不把旧截图说成新截图。`#99` 的大日志/事件分页和 `#105` 的 2000 条回执上限属于已验证的相邻保障，不代替本轮独立验收。

## 模块 × 能力 × 降级矩阵

| 入口/模块 | 所需能力或依赖 | 真实来源与授权口径 | 缺少、失败或未知时用户看到什么 | 证据 |
| --- | --- | --- | --- | --- |
| `app-home` | 无模块能力 | 一律允许查看；启动时仍需宿主能力接口成功 | 接口读取中显示等待；失败显示“连不上本机服务”和重新读取，不假装能力齐全 | `src/ui/src/modules/home/manifest.ts`；`shell/use-host-capabilities.ts`；`shell-main.tsx` |
| `app-start` | 无模块能力；启动/恢复由向导内部再查监督器事实 | 新运行与恢复必须同时具备宿主与适配器声明，不能由清单声明“变出”权限 | 未接监督器或未声明时保留解释，相关入口隐藏/禁用；失败保留输入幂等语义，确认有焦点陷阱与恢复 | `modules/start/manifest.ts`；`ticket_102_start_wizard.test.tsx` |
| `app-settings` | `settings:read` | 环境/偏好服务可用时由宿主返回；缺失时通知与偏好读取不冒充成功 | 导航不启用，侧栏“未启用”区列出缺失标记和原因；不提供假保存结果 | `modules/settings/manifest.ts`；`environment-service.ts`；`shell/AppShell.tsx:214` |
| `run-overview` | `run:read` | 运行能力端点返回后进入；缺读权限时不提供页面 | 隐藏未授权入口，未启用区说明缺失项；请求失败按错误状态展示 | `modules/run-overview/manifest.ts`；`workbench/RunCapabilityHost.tsx` |
| `evaluation` | `run:read` | 只读评价记录；决定/接受是独立端点与幂等合同 | 能力未知或读取失败时不把旧数据冒充当前；没有提交入口时仅保留可读结果或错误说明 | `modules/evaluation/manifest.ts`；`ticket_101_evaluation_screen.test.tsx` |
| `flow` | `run:read`；保存另有 `run:layout:write` | 宿主声明接口能力只说明可保存；运行封存、汇总未知、清单非法或结构不合法仍只读 | 缺写能力或上下文未知时节点拖动和布局保存停用，显示“布局写入未开启（原因）”；封存保留明确只读提示 | `modules/flow/FlowView.tsx:113-125,319-323`；`ticket_100_flow_workbench.test.tsx` |
| `evidence` | `run:read` | 只读分页和预览；只走白名单路径与字节上限 | 分页失败保留当前时间线并给重试；截断/二进制/缺失分状态，不渲染恶意 HTML；大日志最多取有界前缀 | `modules/evidence/manifest.ts`；`useEventPages.ts`；`ticket-99` 证据 |
| `interventions` | `run:read`、`run:control` | `run:control` 只表示本机控制队列接口存在，排队/受理不代表执行；正式结果由权威历史决定 | 缺控制能力时禁用草稿修改与提交并显示原因；封存、状态过期或权威状态不可用时保留原文只读；不可把 202 或本机回执当已生效 | `modules/interventions/manifest.ts`；`InterventionsView.tsx:59-60,238-246`；`ticket_104`/`ticket_105` 证据 |
| 示例 `sample-alpha` / `sample-beta` | 无 | 内置演示注册项，不访问宿主权限或伪造运行数据 | 只作为本地示例页面存在，不被当作真实运行模块 | `modules/index.ts`；示例清单 |

### 能力刷新与恢复事实

- `src/ui/server/app-service.ts:693-711` 在每次请求时读取环境服务所提供的宿主事实：`settings:read` 来自可用偏好/环境服务；`run:read` 来自环境服务阅读接口；`run:control` 和 `run:layout:write` 只声明本机接口表面；`run:start`/`run:resume` 必须同时存在已附着的 supervisor 且适配器明确声明对应布尔能力。未附着时布尔值为 `false`，详情解释原因。
- `useHostCapabilities` 初次读取后，监听 `se:capabilities-changed`、窗口 `focus`、页面可见性变化并按 15 秒轮询刷新；递增请求序号丢弃迟到响应，卸载时清理计时器和监听器。任何刷新失败都清空活能力并返回安全错误，不以旧授权继续渲染。
- 主壳的静态注册表校验以所有模块 `requires` 的并集为声明集（`src/ui/src/shell-main.tsx`），不拿实时活跃能力充当声明集；否则撤下 `settings:read` 会把整个主壳打成注册表错误，`AppShell` 的“未启用”降级区永远不可达。真实宿主事实与活跃能力仍只传给 `createCapabilityContext`，因此被撤回或未知的入口会从导航/命令中消失，并在侧栏“未启用”区给出服务端 detail。这项修复由独立验收的真实 Chromium/CDP 在撤回、恢复闭环中发现并复验。
- `RunCapabilityHost.tsx` 在能力加载中不渲染运行模块；出错时只显示重试页；成功后把活跃事实和带原因的完整事实交给 `RunWorkbench`。`RunWorkbench.tsx:30` 计算所有运行模块所需能力的并集，缺项模块不进入可执行页面，已挂载模块收到新的能力上下文后再次过滤。
- 原因来自 `createCapabilityContext(activeIds, facts)`：已声明但未启用时取宿主给出的 detail；未声明时明确返回“宿主未声明能力 ID”，不编造“系统故障”或默许通过。

## 安全与边界矩阵

| 面 | 已有/本轮加固事实 | 验证证据 |
| --- | --- | --- |
| Electron 渲染隔离 | `nodeIntegration: false`、`contextIsolation: true`、`sandbox: true`、`webviewTag/frame/node worker` 关闭；仅本机开发/打包入口；阻止新窗口和任意导航，权限请求默认拒绝 | `src/desktop/src/main/window-options.ts:21-25`、`window-security.ts`、`window-options.test.ts`、`window-security.test.ts` |
| 页面服务会话 | 仅回环地址、短期启动票据/会话、校验 Origin/Content-Type、限制请求体、路径白名单；拒绝穿越与符号链接越界 | `src/ui/server/app-service.ts` 对应测试 `app-service.test.ts`（127.0.0.1、bootstrap、方法/来源/大小/路径等，退出均通过） |
| 能力事实 | 宿主缺省不授予运行能力；后台每次请求计算；前端失败撤回。前端禁用仅防止误操作，最终由控制队列与布局存储的封存/合法性检查拒绝 | 本轮 `ticket_106_capabilities_http.test.ts`、`ticket_106_ui_hardening.test.tsx`、独立 `ticket_106.py` |
| 人工控制 | 202 只是受理，409 重复未决、200 已处理、拒绝可重试、封存/非法目标被拒；不因本机回执写失败而改写控制队列结果 | `ticket-104`、`ticket-105` 真实验收与截图 |
| 布局写入 | 仅未封存、汇总可解析且结构合法的展示布局可保存；缺能力/未知上下文只读并显示原因 | `FlowView.tsx`；本轮单测/独立验收 |
| 错误展示 | `safeErrorText` 只放行不超过 160 字符、无控制字符且不含路径（盘符/UNC/Unix 绝对路径）、URL、栈帧、IPv4 或 `token/secret/password/authorization/cookie` 赋值的短消息；其余统一安全回退，根/壳错误边界与模块通知均使用它 | `src/ui/src/app/ErrorBoundary.tsx:8-14`、`AppShell.tsx:41-42,148-161`、`ticket_106_ui_hardening.test.tsx`、本轮独立验收 |
| 入口隔离 | 默认/运行入口直接引用 `app/ErrorBoundary` 与各页面，不经归档 `app/index.ts` barrel；归档 barrel 仅为旧测试兼容导出，不进入生产依赖链 | `shell-main.tsx`、`workbench/mount.tsx`、`ticket_106_legacy-entry.test.ts` |
| 文本与原生内容 | 证据文件在 DOM 中按文本处理；日志限长预览/截断标记；未知/恶意 HTML 不当作可执行标记；不加载远端资源 | `ticket-99` evidence 与 `TimelineView`/`FilesView` 回归 |

安全边界说明：`safeErrorText` 是有界的展示脱敏规则，不是秘密检测或污点追踪系统；若错误文本短、无上述模式且未带敏感标签，仍可能按普通中文提示显示。真正的边界是服务端不回传密钥/路径并保持拒绝，不把前端正则当作授权机制。

## 无障碍、主题与视觉回归

| 面 | 检查结果与实现 | 证据 |
| --- | --- | --- |
| 键盘可达性 | 命令面板打开聚焦搜索框，Tab/Shift+Tab 在可用项和输入框间循环；Escape 关闭；关闭或卸载把焦点还给仍连接的触发元素 | `CommandPalette.tsx:24-60`；`ticket_106_ui_hardening.test.tsx`；独立 Chromium 验收 |
| 语义与焦点 | 导航/侧栏/检查器/通知/toast 有关联标签；对话框有 `role=dialog`、`aria-modal`、`aria-labelledby`；禁用模块区有可读名称而不是仅颜色；交互保持可见焦点样式 | `AppShell.tsx`、`CommandPalette.tsx`、`shell.css`；现有壳层/向导测试 |
| 主题与缩放 | 亮、暗、跟随系统与 200 步缩放有既有回归；新增能力说明沿用既有语义色变量，不新造仅靠颜色的状态 | `ticket_97_settings_ui.test.tsx`、`ticket_104` 截图与观测 |
| 减少动态效果 | 保留 `prefers-reduced-motion` 路径；新增错误/能力说明不引入必须靠动画理解的状态 | `design-foundation.test.tsx`、`ticket_104` 证据 |
| 窄屏 | 既有真实 Chromium 在 390px 亮/暗全页无横向溢出；新增禁用说明与缺失原因允许换行，不改变主栅格宽度 | `docs/evidence/ticket-104/screenshots/*390.png`、`ticket-104` README |
| 真实页面截图 | 亮/暗首页、窄屏、键盘焦点、评价/人工提交等待、排队拒绝、正式结果、封存只读和清空本机均已有真实 Chromium 截图 | `docs/evidence/ticket-104/screenshots/`、`docs/evidence/ticket-105/screenshots/` |

步骤 17 的独立验收新增 5 张真实 Chromium 截图，归档于 `docs/evidence/ticket-106/screenshots/`：`01-shell-settings-withdrawn.png`（主壳撤回 `settings:read` 后的未启用说明）、`02-flow-readonly-denied.png`（流程页缺 `run:layout:write` 的只读拒绝）、`03-workbench-control-withdrawn.png`（撤回 `run:control` 后入口与保护）、`04-interventions-no-control.png`（人工干预无控制能力的原因与禁用）、`05-error-boundary-redacted.png`（错误边界安全回退）。截图由真实生产构建件与真实 `app-service` 的测试夹具经 Chromium/CDP 生成，不是对第三方真实运行目录的截图，也不是原生 Electron 窗口截图；不声称做过真实 Electron 截图或键盘走查。

## 大数据、性能与资源清理

- `#99` 的有界读取：真实事件页上限 32,768 字节，文件预览上限 65,536 字节，按游标向前翻页，不把整个事件文件或大日志塞入 DOM；DOM 只用当前页/截断预览，失败保留已读位置。证据见 `docs/evidence/ticket-99/README.md`（既有真实 Chromium 验收 198/200 assertions，模拟变异红一次后恢复绿）。
- `#105` 的大批量写入：每 run 200 条、总量 2000 条本机回执，真实 app-service 对不同会话批量写入、上限淘汰、重启读取；证据见 `docs/evidence/ticket-105/README.md`（304/304 assertions、6 张真实 Chromium 截图）。
- 本轮新增 `ticket_106_scale.test.ts` 的合成规模夹具（若验收环境支持更大数据时同样适用）：用 300+ 个任务/工单待办、3,000+ 条事件页条目、64 KiB 长日志、120 轮评价/决定投影连续跑纯模型与渲染断言，检查 DOM 输出条数有界、日志前缀不超过上限、缺失/恶意文本不执行，并记录耗时；这类夹具只验证回归稳定性与有界性，不做绝对毫秒 SLA，不把它混同为真实生产数据。
- 资源清理：能力轮询/窗口统一在卸载时清计时器、监听器和请求序号；错误边界退回整页重新加载会销毁 React 树；事件页保留取消/迟到响应保护；既有测试证明卸载后无额外计时器或异步写入。

## 修复清单（同一步骤的四个独立因果票）

| 票 | 因果单元与改动 | 独立验收 |
| --- | --- | --- |
| 106a 能力事实与运行入口 | `app-service.ts` 真宿主事实、`use-host-capabilities.ts` 刷新撤回、`RunCapabilityHost.tsx`/`RunWorkbench.tsx`/`mount.tsx` 按实际事实授权、注册表原因解析、主壳静态图校验与实时授权解耦 | 服务端真实 HTTP 能力变化；前端加载/撤回/恢复/丢弃迟到响应；无关模块不越权；真实主壳撤回 `settings:read` 不白屏且恢复可用 |
| 106b 运行内写操作闸门 | `interventions` 强制 `run:control`；`FlowView` 强制 `run:layout:write` 且与封存/未知上下文合并只读；`InterventionsView` 明确原因文案 | 针对两模块四个状态的正反路径；后台封存/非法写入继续拒绝 |
| 106c 命令面板键盘约束 | `CommandPalette` 焦点陷阱、Escape 与焦点恢复、Dialog 语义；`shell.css` 焦点可见性 | 真实浏览器键盘 Tab/Shift+Tab/Escape 与 jsdom 回归 |
| 106d 入口隔离与安全错误 | 生产入口脱离归档 barrel；`ErrorBoundary.safeErrorText` 过滤路径/URL/栈/凭据/IP/控制字符/超长文本；壳层通知统一走安全摘要 | 根边界、模块视图/检查器/通知错误路径；入口依赖静态断言 |

各子票共享同一正式分支 `feat/106-hardening` 和总验收 `tools/verify/ticket_106.py`，与之前步骤将同一集成工单拆成可独立验收子票的台账方式一致。实现与验收由不同执行方完成；验收脚本落盘后做 D-098 变异红→逐字节恢复→绿。

## 未解决风险与后续建议

1. 真实 Electron 可执行文件在本机未安装，当前只能以桌面构建/主进程测试和真实 Chromium 页面证据验收。下一轮若装回 Electron，应补一次原生启动、菜单/快捷键、系统对话框和打包资源的键盘走查，不把 jsdom 或 Chrome 当作 Electron。
2. 本轮新增截图的夹具场景聚焦能力撤回/只读拒绝/错误脱敏；命令面板键盘焦点已用真实 Chromium 的 Tab/Shift+Tab/Escape 断言验证但未单独截图，也不是原生 Electron 窗口截图。后续在可用 Electron 环境中补原生壳与窄屏/主题复核，不以测试夹具截图替代。
3. 能力事实是轮询/事件加焦点刷新，最坏存在最长一个轮询周期的可见延迟；真正的敏感动作仍须由服务端按请求拒绝，若后续需要秒级强制收回，应把能力变化推送为 SSE 或让每个写操作先验会话授权。
4. 错误脱敏有意保守到丢弃含路径/IP/常见凭据标签的短文本，可能降低可诊断性；改进方向是结构化错误码 + 用户安全摘要，而不是放宽前端正则或回传原始栈。

## 验证入口

- 独立验收：`uv run python tools/verify/ticket_106.py`，最终脚本 1824 行 / 76573 字节，SHA-256 `d4ccf36495a3b3e7a3319def3acf9ce18e7630a764c21523317a2ec95b1f7f45`；最终完整复跑 `checks=77`、`TICKET106 PASS`，真实 Chromium 截图 5 张；D-098 变异红→逐字节恢复→绿证据在 `docs/evidence/ticket-106/verification/` 与 `mutation/`。
- 单元/集成：`npm --prefix src/ui run test -- --run src/ui/src/__tests__/ticket_106_*.test.ts*` 对应的项目脚本；本轮全量回归日志在 `docs/evidence/ticket-106/logs/`。
- 最终门禁原始摘要：UI 418 tests / 42 files、desktop 43 tests / 8 files、UI build/tsc、desktop build/typecheck、ruff check/format、mypy 53 files、pytest 472 passed / 2 deselected in 148.46s，全部 exit 0；各命令原始输出与 `summary.log` 见 `docs/evidence/ticket-106/logs/`，详见 `DEVLOG.md` 与 `PROGRESS.md`。
