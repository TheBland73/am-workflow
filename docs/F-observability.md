# F · 可观测与 UI

> 状态：定稿（2026-12-12；2026-12-18 增补 usage 旁路账本，2026-12-30 以 PR #178 集成最终只读 UI，D-127 ~ D-132 / #157）｜ 依据：D-001 / D-003 / D-015 / D-019 / D-022 / D-043 / D-046 / D-057 / D-061 / D-064 / D-070 / D-072 / D-073 / D-074 / D-075 / D-127 ~ D-132
> 上游：[spec-orchestrator.md](spec-orchestrator.md) §4.1（票 / 任务 / run 与 `state.json` 形状的权威定义）、[spec-doc-contracts.md](spec-doc-contracts.md)（文档三态）
> 本域产出：[spec-ui.md](spec-ui.md)（事件表、视图结构、control 文件形状、`layout.json`、状态字段映射）

## 0. 本域定稿

| # | 问题 | 结论 |
|---|---|---|
| F1 | 形态 | 网页 + 本地页面服务；静态文件只读，另有 `POST /control` 与 `PUT /layout` 两个窄写端点；不提供 RPC、不调用编排器 |
| F2 | 实时通道 | 轮询 `state.json` + 按字节 offset 追 `events.jsonl`；不使用任何推送通道或长连接 |
| F3 | 数据源 | `state.json` 是状态唯一来源；`events.jsonl` 只用于审计与时间线浏览，不参与恢复 |
| F4 | 图库 | React Flow（D-022）；只读渲染，不做图编辑器 |
| F5 | 观测粒度 | 节点进出 + 每票三事件：`ticket_dispatched` / `ticket_finished` / `outcome_derived`；另加**旁路 usage 账本**（`usage.jsonl` / `usage.json`，D-127），不计入事件表与判定 |
| F6 | 干预 | `POST /control` 写 `control/<uuid>.json`，只认 `pause` / `resume` / `rerun-ticket` / `adjudicate` 四种 type；不提供改图、改 prompt、手动勾选、强制 merge |
| F7 | 布局 | `layout.json` 是布局唯一真源；拖动 / 缩放后防抖 300ms 由本地页面服务 `PUT /layout` 写盘；取消 `localStorage` |
| F8 | 回放 | 不做时间旅行回放；只支持按 offset 往回翻时间线 |

## 1. 素材与落地边界

### 硬要求 — L324-325、L484-485
需要 workflow 执行过程的**观测数据和执行交互**；整个流程必须可观测、透明，**不能是黑箱**。

### 布局可调，流程不可变 — L327-328
人可以调整可视化布局（例如横向改竖向、避免边缠绕），但**node、edge、state 完全不变**。这是画法规范，不是数据结构约束：
- 每个 node 只有左右两个进入方向。
- edge 常态为虚线。
- 多条 edge 要进入同一 node 时，先在一个地方相交，**相交段变为实线**，然后再连入节点。
- 每个 node 左右两个进入方向各只连一条 edge。

### 三栏结构 — L615-702
- 左侧：折叠面板（Accordion），按 Phase 展示任务项列表，带进度条。
- 右侧：画布渲染 Logic Graph。
- 不同节点类型不同颜色（原文举例：GATESNODE 绿、RESTORENODE 红、DECISIONNODE 黄）。
- 连线是虚线；多条边汇入按 L327-328 折叠。
- 交互：点左侧某个任务项，右侧高亮对应的控制流节点。

### 界面语义：看到的是岗位 — L704-792
方块代表岗位 / 动作，**不是 agent 名字**。人看到的是流程；agent 是隐形工人，走到这个工位才被唤醒。

> **不得照抄素材里的岗位名**：`JQA Audit` 是工具节点名，不是角色；`Junior-QA` / `Senior-QA` 只是岗位别名（D-030）。`SQA Review` 由 `reviewer` 角色承担；`RESTORE (DEV)` 对应 `rework` 节点，由 `fixer` 承担。节点文案按「7 个角色 + 动作」规则生成，见 §9。

### 形态 — L491-493
原文是问句：web localhost，还是桌面应用。v1 定为网页 + F 自己的本地页面服务（静态只读 + `POST /control` / `PUT /layout` 两个窄写端点）；桌面壳属于打包问题，不是架构问题。

### UI 设计 — L611-613
原文只有“ui设计”三个字，无内容；本域按 §5 的视图结构落地。

## 2. 形态：本地页面服务（F1）

### F1–F8 未决项状态（逐条）

| # | 问题 | 状态 | 落点 |
|---|---|---|---|
| F1 | 形态 | **已定** | 网页 + 本地页面服务；静态只读，另有两个窄写端点（D-072、D-074） |
| F2 | 实时通道 | **已定** | 轮询 `state.json` + 按 offset 追 `events.jsonl`；无推送通道（D-072） |
| F3 | 数据源 | **已定** | `state.json` 唯一状态源；`events.jsonl` 只做审计与时间线（D-013、D-070） |
| F4 | 图库 | **已定** | React Flow（D-022）；只读渲染，不做图编辑器 |
| F5 | 观测粒度 | **已定（增补）** | 节点进出 + 每票三事件（D-072）；tool / token / 成本 / 延迟走旁路 usage 账本（D-127 ~ D-132，#157），仍不进 events / state |
| F6 | 干预 | **已定** | `POST /control` 写四个命令文件；不做改图、改 prompt、手动勾选、强制 merge（D-019、D-054、D-074） |
| F7 | 布局 | **已定（修订）** | `layout.json` 唯一真源；拖动 / 缩放防抖 300ms 写盘；取消 `localStorage`（D-073） |
| F8 | 回放 | **不做** | 不做时间旅行回放；只支持按 offset 往回翻时间线（D-013） |

- F 是一个网页应用。启动时由 F 自己起一个 **loopback-only 本地页面服务**：静态文件只读，另有两个窄写端点 `POST /control` 与 `PUT /layout`。
- 默认地址：`http://127.0.0.1:4173/`；端口可用启动参数覆盖，但只允许绑定 `127.0.0.1`，不得绑定 `0.0.0.0`。
- 数据根目录 = `runs/<run-id>/`；UI 构建产物根目录由启动参数指定。
- 静态读取只允许 `GET` / `HEAD`；写端点只允许 `POST /control` 与 `PUT /layout`；其他方法 / 路由一律 `405` / `404`。不提供登录、不提供 RPC、不调用编排器、不读写编排器内存。
- 一次只服务一个 run（D-021）；run 目录由启动参数指定。
- 服务根与 URL 映射：

| URL / 路由 | 物理位置 | 权限 |
|---|---|---|
| `/`、`/index.html`、`/assets/*` | UI 构建产物目录 | 只读 |
| `/data/graph.json` | `runs/<run-id>/graph.json` | 只读 |
| `/data/state.json` | `runs/<run-id>/state.json` | 只读 |
| `/data/events.jsonl` | `runs/<run-id>/events.jsonl` | 只读 |
| `/data/layout.json` | `runs/<run-id>/layout.json` | 只读 |
| `/data/manifest.json` | `runs/<run-id>/manifest.json` | 只读 |
| `/api/runs/<run-id>/data/usage.json` | `runs/<run-id>/usage.json` | 只读（当前 run-data 端口；`{ok:true,data:{kind:"file",...}}`，成本面板 D-132） |
| `/api/runs/<run-id>/data/usage.jsonl` | `runs/<run-id>/usage.jsonl` | 只读（当前 run-data 端口；账本外部查询 / 导出，面板不直接读取） |
| `/data/usage.json` | `runs/<run-id>/usage.json` | 旧页面服务只读兼容（新 run 模块不依赖） |
| `/data/usage.jsonl` | `runs/<run-id>/usage.jsonl` | 旧页面服务只读兼容（账本外部导出） |
| `/data/artifacts/*` | `runs/<run-id>/artifacts/` | 只读 |
| `/data/logs/*` | `runs/<run-id>/logs/` | 只读 |
| `/data/quarantine/*` | `runs/<run-id>/quarantine/` | 只读 |
| `/data/control/rejected/*` | `runs/<run-id>/control/rejected/` | 只读 |
| `POST /control` | `runs/<run-id>/control/<uuid>.json` | 写；只认四个 type（D-074） |
| `PUT /layout` | `runs/<run-id>/layout.json` | 写；只写 `viewport` + `nodes`（D-073） |

- 明确拒绝：`/data/project/*`、`/data/.se/*`、`/data/control/*`（`rejected/` 除外）、点文件、`..` 路径穿越；`POST /control` 与 `PUT /layout` 之外的写方法一律拒绝。
- 数据文件响应头固定 `Cache-Control: no-store`；`events.jsonl` 可选支持 `Range`，仍只是静态文件读取。
- 不采用任何推送通道或长连接。刷新恢复靠重新拉取 `state.json` 与从 offset 续读 `events.jsonl`。
- 两个写端点的确切 JSON 形状、响应码与幂等规则见 `spec-ui.md` §5；`layout.json` schema 见 `spec-ui.md` §6。

## 3. 数据源与状态（F3 / F8 / A16）

- **状态唯一来源 = `state.json`**。票状态、任务状态、run 状态都由编排器写入；F 只读，不反写（D-007、D-015）。
- **任务状态不在前端重算**：编排器派生后写入 `state.json.tasks[].status`，F 只渲染。若后续确需前端派生，必须共用同一份规则文档与同一组测试用例，禁止两份实现。
- **`state.json` 形状**：权威定义在 `spec-orchestrator.md` §4.1；F 不另立形状。
- **票状态 = 7 值封闭集合**：`QUEUED` / `RUNNING` / `DONE` / `FAILED` / `FAILED_DRIFT` / `INTERRUPTED` / `NEEDS_HUMAN`（D-046）。
- **文档状态**从 `artifacts/` 产物的 frontmatter 读取，显示时序列化为 `doc:draft` / `doc:approved` / `doc:frozen`；它不参与票 / 任务 / run 判定（D-061）。
- **`events.jsonl` 的地位**：只用于审计与时间线浏览。**不支持重放、不参与状态恢复**；恢复只认 `state.json`（D-013）。“时间旅行回放”降级为“按 offset 往回翻时间线”。

### 状态与事件的对齐（A16）

- `state.json` 带单调递增整数 `seq`，从 1 开始；每次原子写 `state.json` 递增一次。
- `events.jsonl` 每一行带同源 `seq`；同一次状态变更追加的事件共享该 `seq`。
- 写序：先追加事件并 `fsync`，再原子写 `state.json`；事件行以 `seq` 幂等，重启对账后由同一 `seq` 确认，不重复追加。
- 界面只渲染 `seq <= state.seq` 的事件；`seq > state.seq` 的事件视为未确认，暂不显示。
- 原因：`state.json` 整体替换、`events.jsonl` 只追加，没有共同序号会出现“状态已 `DONE`、事件未到”的撕裂视图。

## 4. 事件与观测粒度（F5）

> 本域产物名为 `spec-ui.md`；事件字段表在该文件 §1。
- 事件名以 `spec-orchestrator.md` §4.9 的 19 个为准；精确字段 schema 由 F 在 `spec-ui.md` 定义。
- 观测粒度：**节点进出 + 每票三事件** `ticket_dispatched` / `ticket_finished` / `outcome_derived`。
- **usage 旁路账本（#157 / D-127 ~ D-132）**：tool / token / 成本 / 延迟由 `usage.jsonl`（`usage-record/1`）与 `usage.json`（`usage-summary/1`）记录，**不进入 events / state / manifest，不参与判定**；当前 run 工作台通过独立 `usage` 模块（`usage.cost`）经 `HttpRunDataPort` 只读 `usage.json`（§5）；`usage.jsonl` 仅供 CLI / 只读导出，旧 `/data/usage.*` 兼容路由与只读查询均不由此新增事件。契约、来源、脱敏与保留见 [usage-observability.md](usage-observability.md)。
- 既有事件表（main 现 28 条）不变，**不新增 usage 事件**（D-127）。
- `self_report` 只进日志与副栏，不作为主状态；主状态只认编排器派生结果（D-009、D-027）。

## 5. 视图结构（定稿）

- **状态分栏**：run 状态在顶部、任务状态在左树、票状态在任务详情 / 底部日志、文档状态在产物面板；四套枚举各自独立，永不混用。
- **顶部**：run 状态（G-57，5 值）+ `run_id` + 封存标记。
- **左树**：按 Phase 分组，显示任务项（G-49），状态用 G-56 的 7 值；任务项详情只显示最新一次尝试，可展开查看历史（`attempts[]` 全量保留，不从 `state.json` 删除）；点击任务项高亮右图对应节点。
- **右图**：只读渲染 `graph.json` 的 `workflow`；节点类型上色；任务项状态叠加为徽章；不提供图编辑。
- **底部日志**：`events.jsonl` 时间线 + 当前选中票的 `logs/<ticket-id>/` 日志；支持按 offset 往回翻，不支持回放。
- **隔离区与裁决面板**：展示 `quarantine/<task-id>/`（只读）与 `NEEDS_HUMAN` 任务项；提供 `adjudicate` 的 `accept` / `reject` / `retry` 命令生成。
- **请求被拒面板**：读取 `control/rejected/`，展示被拒原因；只读。
- **用量与成本面板（#157 / D-132）**：独立 run 模块 `src/ui/src/modules/usage/`（`usage.cost`）经 `HttpRunDataPort` 只读 `/api/runs/<run-id>/data/usage.json`（旧 `/data/usage.json` 兼容），展示总 tokens（input / output / cache_read / cache_write / total）、成本（`cost.usd=null` →「未上报」、`cost_complete=false` →「不完整」）、模型请求数、工具调用、records / reported / unavailable 与降级票、retention、by_executor / by_ticket 简表；`usage.json` 缺失显示「无 usage 记录」；读取 / 形状 / 渲染异常只降级本面板并支持重试，不影响 run 状态。只读、不写 state、不参与判定。

## 6. 干预（F6）

干预只有一个通道：**F 的本地页面服务 `POST /control`，把命令 JSON 原子写到 `runs/<run-id>/control/<uuid>.json`**。编排器每个调度 tick 扫描并消费；处理完成移入 `control/done/`，请求被拒移入 `control/rejected/`。编排器不知道界面存在，界面也不调用编排器。

| 命令 | 字段 | 语义 |
|---|---|---|
| `pause` | `type`、`kill_running`（可选，默认 `false`） | 停止派发新票；运行中的票跑完；`kill_running: true` 才杀进程树 |
| `resume` | `type` | 恢复派发；全局暂停后也必须显式 resume |
| `rerun-ticket` | `type`、`task_id` | 对任务项重开一次尝试；`task_id` 填任务项 ID，轮次由编排器计算 |
| `adjudicate` | `type`、`task_id`、`decision`、`reason` | 只对 `NEEDS_HUMAN` 任务项有效；`decision` ∈ `accept` / `reject` / `retry` |

- `POST /control` 只认上述四种 `type`；未知 / 缺失 `type`、非法 JSON、字段不合法一律 `400`，不落文件。
- 服务端只做形状校验；语义拒绝（如任务存在 `RUNNING` 票、`adjudicate` 目标不是 `NEEDS_HUMAN`）由编排器处理，文件移入 `control/rejected/` 并写原因。
- `control/done/` 中的文件名是幂等键；`control/rejected/` 不占幂等键。界面每次用户动作生成一个 UUID，通过 `Idempotency-Key` 头传给本地服务，服务端写 `control/<uuid>.json`。
- F 不新增控制命令，不直接改 `state.json`，**不提供任何写 `state.json` 的入口**。
- 删除改图、改 prompt、手动勾选、强制 merge 四类动作：分别被 D-043、D-018 / D-065、D-054 否决。
- 四个命令的确切 JSON 形状、`POST /control` 响应码、幂等与拒绝反馈见 `spec-ui.md` §5；`control/rejected/` 只读展示。

## 7. 布局与拖拽（F7 / D-073）

- `layout.json` 是布局的**唯一真源**；取消 `localStorage`，也取消导出 / 回导流程。
- v1 提供拖拽与画布缩放，作用**仅限屏幕坐标**：不碰 `edges`、不碰 `nodes` 的结构、不碰任何状态字段。
- 拖动节点或改变 viewport 后，**防抖 300ms**，由本地页面服务 `PUT /layout` 原子写盘（temp + rename）。
- 打开页面先读磁盘 `layout.json`；文件缺失 → 全部自动布局；某节点缺坐标 → 该节点自动布局，不做插值。
- 写盘内容是**全量快照**：`viewport` + 当前 `graph.json` 中每个节点的 `{x, y}`。不写 `edges`、不写节点顺序、不写 `label` / `role` / 状态。
- `layout.json` schema 见 `spec-ui.md` §6；只允许 `viewport` 与 `nodes` 两个顶层键，节点坐标只允许数字。
- 拖拽时边路径随新坐标重算（纯画法），`edges` 数据不变；多入边折叠仍按 L327-328 规则生效。
- `layout.json` 只影响显示，编排器从不读它做调度（D-043）；F 不写 `graph.json`。
- 写盘失败时界面显示“布局未保存”提示并保留内存坐标，按 300ms 节奏重试；不得静默丢坐标。

## 8. 读 / 写清单（A10）

| 方向 | 路径 | 说明 |
|---|---|---|
| 只读 | `graph.json` | 冻结流程；不得改节点 / 边 / 状态 |
| 只读 | `state.json` | 票 / 任务 / run 状态与 `seq` |
| 只读 | `events.jsonl` | 审计与时间线；不参与恢复 |
| 只读 + 写 | `layout.json` | 布局唯一真源；F 本地服务 `PUT /layout` 防抖写盘；只含 `viewport` + `nodes` |
| 只读 | `artifacts/` | 九类产物 + `review/<task-id>.md`；文档三态从 frontmatter 读取 |
| 只读 | `logs/` | 每票 stdout / stderr / agent 日志与 `result.json` |
| 只读 | `manifest.json` | 展示角色、装备、harness 版本的唯一来源；`state.json.versions` 仅编排器内部对照，不用于展示 |
| 只读 | `usage.jsonl` | usage 账本（`usage-record/1`，append-only，每次执行一条聚合记录）；查询 / 导出；不含 prompt / stdout / result / tool 参数 |
| 只读 | `usage.json` | usage 摘要（`usage-summary/1`）与 retention；当前 usage 面板的唯一摘要源（经 `HttpRunDataPort` 读取；旧 `/data/usage.json` 兼容） |
| 只读 | `quarantine/` | 隔离区只读展示 |
| 只读 | `control/rejected/` | 展示请求被拒原因 |
| 写 | `control/<uuid>.json` | 四个命令文件；由 F 本地服务 `POST /control` 写；写完不再改动 |

## 9. 节点与连线（A12 / A15）

- **节点文案**：按「7 个角色 + 动作」生成。`execute` / `rework` / `review` 显示角色岗位（如 `Coder`、`Fixer`、`Reviewer`）；`gate`、`merge`、`decision`、`verify` 显示动作（如 `Gate`、`Merge`、`Decision`、`Verify`）。不显示 agent 个体名。
- L704-792 的 `JQA Audit` / `SQA Review` / `RESTORE (DEV)` 仅为示意，不得照抄。`JQA Audit` 是工具节点名，不是角色；`Junior-QA` / `Senior-QA` 只是岗位别名（D-030）。
- **连线**：数据层 `edges` 不限入度；渲染层做视觉折叠——多条边先在一个地方相交，相交段画实线，再连入节点。**只改画法，不改 `edges` 数据**。
- 每个节点左右两个进入方向各只画一条进入边；常态虚线；这是画法规范，不是 `graph.json` 的数据约束。
- 节点 / 边 / 状态均来自 `graph.json` 与 `state.json`，F 不生成、不改写、不重排节点顺序。

## 10. 不做

- 不做可视化编程；不改流程、图、prompt。改流程归 v2（D-043、D-054）。
- 不提供图编辑器、节点拖拽入图、边增删、状态手工修改。
- 不提供 `state.json` 写入入口；磁盘写只允许 `control/<uuid>.json` 与 `layout.json`，不写任何其他文件。
- 不做事件重放、时间旅行恢复、event sourcing（D-013）。
- 不做实时推送、跨 run 聚合、价格估算与采样（D-129 / D-132）；tool / token 观测以只读旁路账本（`usage.jsonl` / `usage.json`）提供，**不进入判定与事件表**。

## 11. 收尾产出

`spec-ui.md`：
1. 事件表（事件名 / 触发时机 / 字段 / 消费者）。
2. 视图结构（左树右图 + 底部日志 + 隔离区与裁决面板）与各元素的数据字段。
3. 干预命令（四个 `control/` 命令文件的确切 JSON 形状，含被拒请求）。
4. 布局持久化格式（`layout.json`）、写盘时机与 `graph.json` 的隔离边界。
5. 四套状态（票 / 任务 / run / 文档）的分栏字段映射。

> 两条铁律：状态恢复只看 `state.json`；`events.jsonl` 只用于展示与审计。`layout.json` 是布局唯一真源，由 F 本地页面服务防抖写盘；界面不把坐标藏在浏览器里。
