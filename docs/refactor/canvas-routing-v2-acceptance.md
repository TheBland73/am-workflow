状态：已完成 ｜ 校准基线：97cca01

> **冻结的实现契约（同上）。** 验收记录保留，不构成架构约束。

# Canvas 路由 v2（三批合流）验收报告 · D 批

- 验收对象：`http://127.0.0.1:8099/plans/c32e2dea5649`（14 nodes / 21 edges，最富数据）
- 方式：真实浏览器（Edge headless + CDP，`Emulation.setDeviceMetricsOverride` 1600×1000、`deviceScaleFactor=1`）、**真实鼠标事件**（`Input.dispatchMouseEvent` 分步 `pointermove`）、页内 `Runtime.evaluate` 取证
- 源码只读；仅在 `_diag/` 下新增探针脚本、计划文件与截图
- 计数（17 项）：**PASS 13 / FAIL 1 / N/A 3**（逐条见 §2，缺陷见 §3）

---

## 0. 环境与方法

### 0.1 栈与基线

| 项 | 值 |
| --- | --- |
| 网关 | `http://127.0.0.1:8099` |
| Vite / API | `:15173` / `:18099` |
| 页面 | `/plans/c32e2dea5649`（「编排图表」tab 激活），画布缩放 `72%` |
| 基线 DOM | `.pc-node`=14、`.pc-edge`=21、`.pc-edge-line`=21、`.pc-edge-hit`=21、`.pc-handle`=56、`.pc-port`=56、`.pc-edge-temp`=0 |
| 画布实例 | `svg.pc-edges`=1、`.pc-canvas`=1 |

### 0.2 静态门（本次复核，与 lead 前提一致）

| 门 | 结果 |
| --- | --- |
| `cd frontend; npx tsc --noEmit` | **exit 0**，无输出（0 error） |
| `npx vitest run` | **14 文件 / 141 测试全绿**（5.19s） |
| `python tools/css_prefix_guard.py` | 通过（`pc` 70、`rp` 37、`st` 35 均在白名单） |
| `python tools/structure_audit.py` | 6 FAIL，全为仓库既有账：`backend/app/engine/node_actions.py`（606 行）、`backend/app/meeting/calls.py`（712 行）、`backend/app/engine/orchestrator/failures.py`（805 行）、`GroupCreatePage.tsx`（642）、`group-wizard/03-search.css`（605）、`group/pipeline.tsx`（682）→ 本次新增 **0** 条。（行号为当次 `structure_audit` 的输出；这些文件此后都已拆分：`0f26674` 拆 `node_actions.py`→366、`calls.py`→384、`failures.py`→292，`a85ac66` 拆 `03-search.css` 为 `03-search-base.css`(216) + `03-search-roster.css`(390) 并把 `GroupCreatePage.tsx`(333)、`group/pipeline.tsx`(153) 迁到 `frontend/src/pages/` 下） |
| `npx vite build` | 未重跑（按 lead 前提事实；注意须把 `$env:TEMP` 指到仓库内目录，否则 esbuild 在 `C:\Users\...\Temp` 上 `Access is denied`） |

### 0.3 自建取证驱动

`tools\cdp-eval.ps1` / `cdp-shot.ps1` / `cdp-click.ps1` 只能单次 eval / 截图 / 单击，做不出「按住 1 秒 + 多次 pointermove」。故在 `_diag/` 自建 `cdp-run.ps1`（读 JSON 计划驱动真实浏览器）：

- step：`eval / evalFile / shot / hover / hoverSel / key(带 mods) / move / drag / release`
- `drag`：`from,to,fromSel,toSel,dxy,steps,stepMs,holdMs,midAt,midEval(FILE),midShot,release:false`，以及 `afterReleaseMs/afterShot/afterLabel`
- 探针：`_diag/js/{snap,cold,geometry2,world2,glow,rcancel,runpage,css-probe,synthetic,synthetic2}.js`
- 计划：`_diag/plans/p{11..21}-*.json`

复跑示例：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File _diag\cdp-run.ps1 -Plan _diag\plans\p18-glow-leave.json
```

### 0.4 数据快照（世界坐标，来自 `.pc-node` inline `left/top`，NODE_W=176）

```
N1  -256,112,176,72   N2   416,144,176,78   N3  -240,336,176,78   N4   220,192,176,78
N5   660,0,176,72     N6   880,0,176,72     N7   -64,-32,176,72   N8   848,464,176,72
N9   440,0,176,78     N10  256,592,176,78   N11  496,-128,176,78  N12  488,164,176,78
N13  488,254,176,78   N14  488,344,176,78
```

`.pc-world` 子元素顺序：`svg.pc-edges` **在 14 个 `.pc-node` 之前** → 连线层在卡片**下方**（这就是「线穿卡片看不见」的解释，见 B5）。

### 0.5 数据状态声明

探针过程中有一次**误操作**：我把「拖线」的起手坐标打在了 N1 卡片正中心，`onNodePointerDown` 在未按 Shift 时按「移动节点」处理，N1 被拖到世界 `(688,160)` 并 PATCH 到后端。发现后用同样的真实拖拽把 N1 拖回原位，并实测复核：

| 阶段 | N1 inline `left/top` | 其余 13 节点 | 证据 |
| --- | --- | --- | --- |
| 误操作后 | `688px / 160px` | 与原始快照一致 | `_diag/acc-17-before-restore.png`、`p16-world.json` |
| 复原后 | **`-256px / 112px`** | 与原始快照一致 | `_diag/acc-18-after-restore.png`、`p17-restore.json` |

B 组因此有「误拖布局」与「复原布局」两份扫描结果，二者都按原样记录（这本身成了 P0-1 的对照组）。节点拖动会 300ms 合并后写库（`frontend/src/pages/plan/use-plan-handlers.ts:503-530`），Ctrl+Z 也可复原（实测 N1 回到 `583,392,127,52`，`_diag/acc-11-undo.png`）。

---

## 1. 结论摘要

1. **性能达标**：稳态单帧 `routing.ms` 0.2–0.5ms、拖动中 `computed` 3–5 / `total` 21（复用 76%–86%），远低于 spec §5 的 6ms / 12ms 预算；冷启动首帧 `routed=4, ms=0.4–2.7`（原因见 A3 与 P2-1）。
2. **走线干净**：折线无斜段（`diagSegs=0`）、无零长段（`zeroSegs=0`）、无断头（`danglingEdges=0`，端点 gapS/gapE ≤ 0.1px）。
3. **B5 判为 PASS？不 —— 判 FAIL**：`crossed`（穿卡静态集合）与实际渲染几何**双向不一致**：既有**漏报**（真穿卡但 `data-crossed` 为空 → 卡片不变淡），也有**误报**（没穿却把远处 N1 标成 `.is-traversed` 0.55 常驻变淡）。详见 §2 B5 与 §3 **P0-1**。
4. **半透明三条链路目视 + 数值双证通过**：拖拽中 `.is-crossed` = `0.45`、静态 `.is-traversed` = `0.55`（本数据下命中的是误报节点，见 P0-1）、源节点 `.is-link-source` = `1` 且 out 端口双层光晕 + `scale(1.2)`。
5. **受限反馈**：self / duplicate / reverse 三种限制都有底栏可见文案；readonly 无法在本环境进入只读画布（版本历史为空、run 无 plan_id），记 **N/A** 并给出静态缺陷 P2-2（readonly 分支无任何提示）。

---

## 2. 逐条验收

### A. 性能预算（spec §5）

#### A1 页面加载后读 `__pcPerf.routing` 与 `frames` —— **[PASS]**

| 采样 | `routing` | `frame` | `frames` 尾部 |
| --- | --- | --- | --- |
| 会话 A（waitMs 2400） | `{total:21,reused:17,computed:4,ms:0.5}` | 5 | `{f3,4,17,1.6} {f4,4,17,0.4} {f5,4,17,0.4}` |
| 会话 B | `{total:21,reused:17,computed:4,ms:0.4}` | 5 | `{f3,4,17,2.0} {f4,4,17,0.7} {f5,3,18,0.4}` |
| 会话 C | `{total:21,reused:17,computed:4,ms:0.4}` | 5 | `{f3,4,17,2.7} {f4,4,17,0.5} {f5,4,17,0.4}` |

- `readyState=complete`（t=2496ms）、`pointerMoves=0`、nodes=14、edges=21 → 采样时机正常
- 复用比 `17/21 = 81%`，满足「每帧 `reused/total ≥ 0.8`」
- 命令：`powershell -NoProfile -ExecutionPolicy Bypass -File _diag\cdp-run.ps1 -Plan _diag\plans\p12-cold.json`（`_diag/js/cold.js`）

#### A2 真实鼠标按住节点拖动 ~1s —— **[PASS]**

- 动作：N1 卡片中心 `(646,418)` 按 ↓ 18 步 × 55ms 拖到 `(736,448)`，`holdMs 150`，途中快照（`midAt 0.7`），松手后再快照
- 拖动中（frame=10）：`routing={total:21,reused:17,computed:4,ms:0.3}`、`frames` 末三帧 `{f8,5,16,1.6} {f9,5,16,0.5} {f10,4,17,0.3}`
- 松手后（frame=13）：`routing={total:21,reused:18,computed:3,ms:0.2}`、`{f11,4,17,0.4} {f12,4,17,0.3} {f13,3,18,0.2}`
- **`pointerMoves=84`**（本会话累计；本次拖拽期间 +12，与 18 步中触发 rAF 的帧数一致）
- **`computed` 3–5 ≪ `total` 21** → 增量复用生效（被拖节点自身相关边重算，其余复用）
- 截图：`_diag/acc-09-node-drag.png`、`_diag/acc-10-node-after.png`；计划 `_diag/plans/p11-interact.json`

#### A3 首帧全量 `routing.ms`（冷启动）vs 稳态 —— **[N/A]**

- 冷启动记录里 **从未出现 `routed=21` 的全量帧**：`frames[0..1]` 是 `{routed:0}`（rects 还没测完，14 个节点 `w/h=0` 被 `route/index.ts:54` 过滤），`frames[2]` 起就是 `routed:4, reused:17`
- 因此「首帧全量 modems」在 `window.__pcPerf` 里**不可观测**（缺陷 P2-1），只能给替代证据：页内直接 `routeEdges`（21 边 / 14 节点 / 默认 options，无 `prev`）两次实测 **8.9ms、11ms**（含冷 JIT），仍低于 spec 6ms 于 warm 之后的量级
- 稳态值取 A1/A2：**0.2–0.5ms**

### B. 连线正确性

#### B4 渲染路径 × 卡片矩形求交 —— **[PASS]**（方法学成立，结果见 B5）

方法（`_diag/js/geometry2.js`）：
1. `path.pc-edge-line.getTotalLength()` + `getPointAtLength()` 按 **1 屏幕 px** 采样；
2. `svg.pc-edges.getScreenCTM()` 反算世界坐标（实测 `a=0.728448, e=757.79, f=308.78`）；
3. 端点归属：采样点落在某卡片「边框 ±1.5px」内判为 src/dst 并排除（避免把端点当穿越）；
4. 穿卡判据：采样点落在卡片矩形**内缩 0.72px（= 世界 1px）**之外 → 真穿过；
5. 同时读该边的 `data-crossed` 与目标卡片是否带 `.is-traversed`，逐条比对。

**复原布局（权威）扫描结果**：

```json
{"edges":21,"edgesCrossingCards":0,"edgesWithCrossedAttr":1,"disagreeEdges":1,
 "edgesWithDiagSeg":0,"edgesWithZeroSeg":0,"danglingEdges":0,
 "traversedNodes":1,"crossedNodes":0,"overlaps":[{"a":"N2","b":"N12","ox":75.8,"oy":42.3}]}
```

唯一不一致：`rework N9→N2`（`startsAt [1207,355] → endsAt [1189,424]`，len 169px），`data-crossed = "node:N1"` 而几何采样 `hits = []` → **误报**。N1 世界坐标 `-256,112`，与该边相距 600px 以上，却常驻 `.is-traversed`（`opacity 0.55`）。

#### B5 `data-crossed` / `.is-traversed` 与几何是否一致 —— **[FAIL]**（缺陷 P0-1）

**证据 1（误操作布局，漏报可复现）**：N1 被拖到 `(688,160)` 时同脚本扫全表：

```json
{"edges":21,"edgesCrossingCards":2,"edgesWithCrossedAttr":1,"disagreeEdges":2,
 "diagSegs":0,"zeroSegs":0,"danglingEdges":0,"traversedNodes":2,"crossedNodes":0}
perEdge[1] = {"key":"parallel N1->N3","startsAt":[1282,478],"endsAt":[711,564],"len":897,
              "hits":["N14"],"attr":""}                      // 漏报
perEdge[2] = {"key":"parallel N1->N4","hits":["N12","N2"],"attr":"node:N12,node:N2"}  // 正确
```

→ `N1→N3` **真的穿过 N14**，而 `data-crossed` 为空、N14 无 `.is-traversed`。

**证据 2（首轮会话，lead 截图那次）**：`approve N7→N8` 的竖直段 `x=728, y=3..463` 贯穿 **N5**（世界 `660,0,176,72`），`data-crossed=null`、`.pc-node.is-traversed` = **0** —— 与 lead 在 `_diag/canvas-v2.png` 看到的现象完全对应，这里是它的数值化证据（`_diag/js/geometry2.js` 首轮输出 `hits:["N5"]`）。补充：复原布局下同一条边被扫成 `hits:[]`（len 1313，`startsAt[816,285]→endsAt[1399,647]`）—— 说明穿卡集合还会随「帧序列（复用）」变化，属同一机制的另一面。

**证据 3（误报，复原布局常驻）**：见 B4 —— `N9→N2` 的 `attr="node:N1"` 但几何未穿,导致**N1 永远半透明 0.55**（`_diag/acc-01-baseline.png` 中 N1 明显偏淡）。

**判定**：不是「几何未相交被误读」，而是 **crossed 检测与渲染几何双向不一致**。机制（源码）：
- `frontend/src/ui/mac/graph/canvas/route/index.ts:128-131`：`if (!moved.has(edge.key)) { out.set(edge.key, route); continue; }` —— 未重算的边**原样返回上一帧 route**，其 `crossed` 一并沿用；
- `route/index.ts:138`：`crossed: crossedBy(pts, [edge.from, edge.to], uids, deps.act)` **只对本帧新算（moved）的边执行**；
- `route/index.ts:93-99 canReuse`：仅检查 `!dirty.has(edge.from) && !dirty.has(edge.to) && !dirty.has(edge.key) && anchorsMatch(...)`，**不感知第三方节点移动/测量落定**；
- `route/index.ts:54`：`w <= 0 || h <= 0` 的节点被跳过 → 首帧未测量的节点不在障碍索引里，等它们落定后，已复用的边不会补算 crossed。

#### B6 斜段 / 零长段 / 断头 —— **[PASS]**

`edgesWithDiagSeg=0`（相邻点 x 与 y 同时变化 = 0 处）、`edgesWithZeroSeg=0`、`danglingEdges=0`：21 条边全部端点 gapS/gapE ≤ 0.1 屏幕 px（贴合卡片边框），无不落在边框上的断头。

说明（非缺陷）：并行边的起手点会沿卡片边缘分散（`parallel N1→N2` 起点 `[700,433]` vs N1 右端口中心 `[709,418]`，世界最多偏 ~36px），这是 `route/ports.ts` + `route/lanes.ts normalizeLanes` 的并行分道设计，视觉上见 P1-1。

#### B7 渲染 21 条 vs API 19 条 —— **[PASS]**

| 来源 | 数量 | 说明 |
| --- | --- | --- |
| `curl http://127.0.0.1:8099/api/plans/c32e2dea5649/edges` | **19**（parallel 3 / flow 5 / join 3 / approve 1 / rework 6 / reject 1） | HTTP 200 |
| 页面 `.pc-edge` | **21**（同 kind 分布，但 **flow 7**） | 多出的 2 条**全是 flow** |

- 机制：`frontend/src/pages/plan/derive.ts:312-346 buildGraphEdges` 先放编译边（记录 covered 的 from→to），再用 `derive.ts:286-306 buildNodeEdges` **按 `task.deps` 补「未被编译边覆盖的节点对」**，生成的补线 kind 固定 `flow`，且去重键只有 `from->to`、不带 kind
- 页面自证：画布顶部状态条文案里就有 **「2 条依赖」**
- 旁证（另一条「DOM 边数 ≠ edges 长度」的路）：把画布平移让部分边两端都离开视口后，`g.pc-edge` 由 21 → **18**（`frontend/src/ui/mac/graph/canvas/edge-layer.tsx:251-261` 的视口裁剪 `return null`）
- 结论：21 = 编译 19 + 依赖补线 2，**属设计行为**，与路由改造无关

### C. 半透明（新需求）

#### C8 拖拽中经过节点 → `opacity: 0.45` + `.is-crossed` —— **[PASS]**

- 动作：N1 右端口 `(710,418)` 按住 → 18 步拖到 `(1300,430)`，途中快照
- 读数（`_diag/acc-02-link-crossed.png`）：`temp=1, tempPort=1, canvasCls="pc-canvas is-linking"`；
  `crossedNodes=[{uid:"N2", op:"0.45", outline:"dashed 1px"}, {uid:"N12", op:"0.45", outline:"dashed 1px"}]`；
  `sourceNodes=[{uid:"N1", op:"1", flags:["is-link-source"]}]`
- 另一次（拖到 `(929,658)`）：`crossedNodes=[{N2,0.45},{N9,0.45}]`
- 松手后：`temp=0`、`linking=false`、`crossedNodes=[]`、`noteText=null`（落空白静默取消）
- CSS 落地值：`frontend/src/ui/mac/graph/canvas-css/02-node.css:108-112` —— `opacity: 0.45; outline: 1.5px dashed var(--mc-accent); outline-offset: 3px`

#### C9 静态 `.is-traversed` / 合成验证 `crossNodeCost` —— **[PASS]**

- 真实数据：`.is-traversed` 实测 **`opacity: 0.55`**（复原布局命中 N1 的误报案例；另一会话命中 N2、N12 同为 0.55）；CSS `02-node.css:102-104`
- `_diag/js/css-probe.js` 对同一张卡加/去类读数：无类 `1`、加 `is-traversed` **`0.55`**、加 `is-crossed` **`0.45`** + `outline: dashed 1px rgb(0,113,227)` + `outline-offset: 3px`、加 `is-link-source` **`1`** 且端口 `op 1 / matrix(1.2,0,0,1.2,0,0) / box-shadow: rgb(0,113,227) 0 0 0 1.5px, rgba(0,113,227,.18) 0 0 0 5px`（普通端口 `0.7`）
- **合成验证**（`await import('/src/ui/mac/graph/canvas/route/index.ts')`，`_diag/js/synthetic2.js`，`thresholdPx=157 = 55/0.35`）：

| 用例 | 输入 | `crossed` | `points` | `length` |
| --- | --- | --- | --- | --- |
| tightDefault | A(0,0,160,64)、C(240,-200,160,464)、B(480,0,160,64) | **`["node:C"]`** | `[{160,32},{640,32}]` | 480 |
| tightCostFree | 同上 + `crossNodeCost: 0` | `["node:C"]` | `[{160,32},{640,32}]` | 480 |
| looseDefault | A(0,0)、C(280,0,160,64)、B(560,0) | `[]` | 4 点（131.2,64 / 131.2,184 / 588.8,184 / 588.8,64） | 697.6 |

→ `crossNodeCost=55` 的触发条件：绕行代价 > `55/0.35 ≈ 157px` 时宁可直接穿卡（卡片变淡），否则走外圈。**「穿卡半透明」不是死代码**：卡片比两节点间距还高时，直线 480px 完胜绕行 697.6px，必然触发。

#### C10 源节点 `opacity: 1` + 端口光晕 —— **[PASS]**

- 起手：`fromSel=[title^="Start"] .pc-handle[data-handle="right"]`（= N1 右端口），dxy `[220,240]`
- 拖动中：`source={uid:"N1", op:"1", cls:"pc-node is-idle is-link-source"}`；**right 与 bottom 两个 out 端口同时点亮**（`op 1`、`transform: matrix(1.2,0,0,1.2,0,0)`、双层 `box-shadow`），left/top 保持 `0.7`；`.pc-edge-temp` 的 `d` 为 `M -80 148 L -74 148 Q -68 148 -62 148 L 160 148 Q 168 148 168 156 L 168 419`（正交 + 圆角，含 12px 直出 stub）
- 4 个 `.pc-handle` 均可见（`op 0.85`、屏幕 9–10px = 世界 12px）
- 截图：`_diag/acc-19-glow.png`、`_diag/acc-12-reverse-mid.png`；计划 `_diag/plans/p15-fit-glow.json`、`p18-glow-leave.json`

### D. 连线受限与反馈

#### D11-a self（连自己） —— **[PASS]**

- 动作：N1 右端口 → N1 自身，松手后读底栏：`noteText="不能连自己：N1 到自己的连线已忽略"`、`noteCls="mc-plan-note is-bad"`
- 截图 `_diag/acc-05-self.png`；文案源 `frontend/src/pages/plan/use-plan-queries.ts:67-72 LINK_HINT.self`

#### D11-b duplicate（已存在同向） —— **[PASS]**

- 动作：N1 右端口 → N3 中心 `(657,581)`：`"已存在 N1 → N3 的连线，没有重复创建"`（`is-bad`）
- 截图 `_diag/acc-06-dup.png`

#### D11-c reverse（已存在反向） —— **[PASS]**

- 动作：N3 **右端口** `(721,581)` → N1 中心 `(646,418)`；归一化后 `from=N3, to=N1`
- 途中：`sourceNodes=[{uid:"N3"}]`、`crossedNodes=[{uid:"N1", op:"0.45"}]`（`_diag/acc-12-reverse-mid.png`）
- 松手：`noteText="已有反向连线 N1 → N3，先删再连"`（`is-bad`，`_diag/acc-13-reverse-after.png`）
- 附带验证方向归一化：从 N3 的**左端口** `(594,581)` 起手（`roleOfSide('left')='in'`）会被归一化成 `N1→N3`，于是报 duplicate 而不是 reverse —— 说明 `use-interactions.ts:348-423` 的 `from = side==="out" ? active.from : active.over` 生效

#### D11-d readonly（只读画布） —— **[N/A]（本环境不可达）+ 静态缺陷 P2-2**

- `/plans/c32e2dea5649` 的版本入口 `.mc-snap-btn` 文本 `v0`，点开后版本历史显示「**还没有快照**」→ 无法进入 `viewing != null` 的只读态
- `/runs/a2cc21135052` 的「图谱」tab 可达（`api/runs` 最近 50 条 `plan_id` 全空、`nodes_total:1`），但：tab=`[节点1,图谱,事件0,评审,工件0,组会,参数,概览]`、`canvas=true`、`nodes=9`（全部 `getBoundingClientRect()` = `[0,0,0,0]`）、**`handles=0`**、`ports=36`、`edges=0`、`note=null`、`readonlyWords=[]`（页面无「只读 / 锁定」字样）→ 没有可拖的端口，拖拽实验无意义
- 截图 `_diag/acc-22-readonly-run.png`；`/runs/:id` 在有 `plan_id` 时会被 `frontend/src/pages/RunRedirect.tsx:28` 重定向到 `/plans/:id?run=`，进一步压缩可达性
- 静态结论（列为缺陷）：`frontend/src/ui/mac/graph/canvas/use-interactions.ts:214-244 beginLink` 在 `readonly` 时直接 `return`，**不调 `onLinkResult`**，用户点端口毫无反馈；`frontend/src/ui/mac/graph/canvas/node-card.tsx:176,286-316` 在 readonly 下干脆不渲染 `.pc-handle`/`.pc-node-frame` → 恰好掩盖了静默问题

#### D12 四边端口（14×4=56）+ 上边端口起线 —— **[PASS]**

- 计数：`.pc-handle` = **56**、`.pc-port` = **56**、`[data-handle]` 四边各 **14**（`top=14 right=14 bottom=14 left=14`；把 `.pc-port` 一并计则每边 28）
- 上边端口实测：N4 上端口 `(988,449)`（`data-role="in"`）→ N3 中心：途中 `temp=1, linking=true, sourceNodes=[{uid:"N4"}]`（`_diag/acc-08-top-mid.png`）；松手 `noteText="已存在 N3 → N4 的连线，没有重复创建"`（方向被正确归一化为 `N3→N4`）

### E. 交互状态机回归（spec §6）

#### E13-a Esc / 右键 后预览消失、mode 回落 —— **[PASS]**

| 动作 | 前 | 后 | 证据 |
| --- | --- | --- | --- |
| 拖线中按 **Esc** | `temp=1, tempPort=1, linking=true, canvasCls="pc-canvas is-linking"` | `temp=0, tempPort=0, linking=false, canvasCls="pc-canvas", sourceNodes=[]` | `_diag/acc-04-esc-mid.png`、`p11-interact.json` |
| 拖线中派发 **contextmenu**（右键） | `temp=1, linking=true, sources=["N1"]` | `temp=0, tempPort=0, linking=false, sources=[], crossed=[]` | `_diag/acc-21-rcancel.png`、`p19-rcancel.json` |
| 松手未命中节点 | `temp=1` | `temp=0, linking=false, noteText=null`（静默取消） | `p13` / `p18` |

`.pc-edge-temp` 归零、`mode` 回落（`is-linking` 消失）、无残留源节点高亮 → 通过。

#### E13-b 拖线中指针离开画布 —— **[N/A]**

未单独取到现场证据：90% 行程处的快照仍是 `linking=true`（该点仍在画布热区），随后抬手才归零。静态路径为 `frontend/src/ui/mac/graph/canvas/use-interactions.ts:439-457 onPointerLeave → cancelLink`，与 Esc/右键共用同一收敛函数 `cancelLink`（`use-interactions.ts:194-202`，幂等），语义等价但缺现场读数。

---

## 3. 判定为缺陷的条目（按严重度）

### P0-1 `crossed` 静态集合与渲染几何双向不一致（漏报 + 误报）

- **现象**：① 真被穿过的卡片不变淡（`.is-traversed` 缺失）；② 完全没被穿过的卡片（N1）被标 `.is-traversed`、常驻 `opacity 0.55`。用户侧表现就是「半透明时有时无，还淡错卡」。
- **证据**：
  - 误拖布局：`parallel N1→N3` `hits:["N14"]`、`attr:""`（漏报）；`parallel N1→N4` `hits:["N12","N2"]`、`attr:"node:N12,node:N2"`（正确）
  - 首轮会话：`approve N7→N8` 竖直段 `x=728, y=3..463` 穿过 N5（世界 `660,0,176,72`），`data-crossed=null`、`.is-traversed`=0 —— 即 lead 在 `_diag/canvas-v2.png` 的观察
  - 复原布局：`rework N9→N2` `attr:"node:N1"`、`hits:[]`（误报），N1 常驻 0.55（`_diag/acc-01-baseline.png`）
  - 数值汇总：`{edgesCrossingCards:0, edgesWithCrossedAttr:1, disagreeEdges:1}`（复原）／`{2, 1, 2}`（误拖）
- **最小复现**：`powershell -NoProfile -ExecutionPolicy Bypass -File _diag\cdp-run.ps1 -Plan _diag\plans\p15-fit-glow.json` → 看 `perEdge` 中 `attr` 与 `hits` 的分歧；或页内 `await import('/src/ui/mac/graph/canvas/route/spatial.ts')` 用 `crossedBy` 对渲染路径复算。
- **建议修复位置**：
  1. `frontend/src/ui/mac/graph/canvas/route/index.ts:128-131` 复用分支不要 `continue`，而是保留 `points/label` 但**重算** `crossed`；或让 `frontend/src/ui/mac/graph/canvas/edge-layer.tsx:146-156` 的 `dirty` 集合在 `rectKey` 变化时对全部边生效（`crossed` 本质是「矩形集合 × 路径」的派生值，21 边 × 14 节点实测 <1ms，直接派生更稳）。
  2. `frontend/src/ui/mac/graph/canvas/route/index.ts:93-99 canReuse`：把「第三方矩形变化」纳入失效条件。
  3. `frontend/src/ui/mac/graph/canvas/route/index.ts:54`：`w<=0||h<=0` 过滤改成 `!Number.isFinite(w) || !Number.isFinite(h) || w<=0 || h<=0`，避免首帧测量未落定时进入复用链。

### P1-1 并行边的起手点沿卡片边缘分散，看起来像「线从卡片中间冒出来」

- **现象**：同一源节点的 3 条并行边起点沿右边/下边分散，最远偏离端口中心 ~36 世界 px（`parallel N1→N2` 起点 `[700,433]`，N1 右端口中心 `[709,418]`）；端口圆点只有 1 个，视觉上对不上。
- **证据**：`_diag/acc-01-baseline.png`、`p12-cold.json` 的 `perEdge[*].startsAt`；机制在 `frontend/src/ui/mac/graph/canvas/route/ports.ts`（端口分配）+ `route/lanes.ts normalizeLanes`（分道）。
- **最小复现**：打开 `http://127.0.0.1:8099/plans/c32e2dea5649`，看 N1 右侧三条边与端口圆点的偏移。
- **建议修复位置**：`frontend/src/ui/mac/graph/canvas/route/ports.ts`（`maxPortPairs`/`portMin..portMax` 分配策略）与 `frontend/src/ui/mac/graph/canvas/route/lanes.ts normalizeLanes`（首段 stub 长度 `portStub`），或让端口区在并行时渲染成一枚「合并端口」。

### P2-1 `__pcPerf` 观测不到冷启动全量帧

- **现象**：`window.__pcPerf.frames` 从 `routed:0` 直接跳到 `routed:4, reused:17`，没有 `routed:21` 的样本，冷启动全量耗时无法取证（本报告 A3 只能给替代测量）。
- **证据**：A1/A3 的 frames 序列。
- **最小复现**：`_diag/plans/p12-cold.json` 读 `__pcPerf.frames`。
- **建议修复位置**：`frontend/src/ui/mac/graph/canvas/edge-layer.tsx:186-199` —— 首次 `stats.total > 0 && stats.reused === 0` 时额外写 `window.__pcPerf.cold = stats`。

### P2-2 readonly 画布起线完全静默（无任何提示）

- **现象**：只读态下点端口/拖线没有任何反馈，也无 toast；`LINK_HINT.readonly`「只读画布，连线已忽略」永远不会显示。
- **证据**：静态 `frontend/src/ui/mac/graph/canvas/use-interactions.ts:214-244`（readonly 直接 `return`，不调 `onLinkResult`）；`frontend/src/ui/mac/graph/canvas/node-card.tsx:176,286-316`（readonly 不渲染 `.pc-handle`）；现场因 D11-d 不可达未能直采。
- **最小复现**：把 `frontend/src/pages/plan/use-plan-data.ts:123` 的 `readOnly` 临时置真后用真实鼠标点任一节点端口。
- **建议修复位置**：`frontend/src/ui/mac/graph/canvas/use-interactions.ts:214-244` —— readonly 时调 `onLinkResult({ ok: false, reason: "readonly", from, to })`，文案已有（`frontend/src/pages/plan/use-plan-queries.ts:67-72`）。

### P2-3 文档漂移：spec 数值与实现不一致

- **现象**：spec §7.1 写 `.is-traversed 0.35 / .is-crossed 0.42`，实现是 `0.55 / 0.45`；spec §3.1 写 `crossNodeCost 260`，实现是 `55`（注释里已说明 260 会让「穿卡半透明」成死代码）。
- **证据**：`frontend/src/ui/mac/graph/canvas-css/02-node.css:102-112`、`frontend/src/ui/mac/graph/canvas/route/options.ts:34-61`，本报告 C9 实测值。
- **建议修复位置**：更新 spec §3.1 / §7.1（代码侧是对的，注释也已解释原因）。

### P2-4 N2 与 N12 卡片重叠（布局侧既有问题，非路由改造引入）

- **现象**：N12（标题带 `1 ` 前缀的同列卡）压住 N2，重叠 `75.8 × 42.3` 屏幕 px（世界 104 × 58），导致 N2 的文字/端口被盖住。
- **证据**：B4 扫描的 `overlaps`；`_diag/acc-01-baseline.png`。
- **建议修复位置**：`frontend/src/pages/plan/derive.ts` 的初始布局/列分配（N12/N13/N14 的 `x=488` 与 N2 的 `x=416` 冲撞）。

---

## 4. 附件（`_diag/`）

| 文件 | bytes | 说明 |
| --- | --- | --- |
| `acc-01-baseline.png` | 196741 | 基线（N1 因误报而 0.55） |
| `acc-02-link-crossed.png` | 216232 | 拖线中 N2/N12 `is-crossed` 0.45 |
| `acc-03-link-after.png` | 196764 | 松手后预览清除 |
| `acc-04-esc-mid.png` | 212674 | Esc 前（有预览） |
| `acc-05-self.png` | 200427 | self 限制文案 |
| `acc-06-dup.png` | 201175 | duplicate 限制文案 |
| `acc-07-rev.png` | 200708 | 反向（早期作废样本） |
| `acc-08-top-mid.png` | 215175 | 上边端口起线中 |
| `acc-09-node-drag.png` / `acc-10-node-after.png` | 200151 / 199877 | 拖节点中 / 拖后 |
| `acc-11-undo.png` | 199614 | Ctrl+Z 复原 |
| `acc-12-reverse-mid.png` / `acc-13-reverse-after.png` | 212462 / 200368 | reverse 途中（N1 0.45）/ 文案 |
| `acc-17-before-restore.png` / `acc-18-after-restore.png` | 198194 / 199369 | N1 误拖后 / 复原后 |
| `acc-19-glow.png` | 213658 | 源节点 + 出口端口光晕 |
| `acc-20-leave.png` | 215448 | 90% 行程快照（仍 linking） |
| `acc-21-rcancel.png` | 196831 | 右键取消后 |
| `acc-22-readonly-run.png` | 87318 | `/runs/a2cc21135052` 图谱 tab（handles=0） |

驱动与探针：`_diag/cdp-run.ps1`、`_diag/js/*.js`、`_diag/plans/p{11..21}-*.json`。
（作废样本：`acc-14/15-glow.png` —— 那两次起手点落在节点中心，走的是「移动节点 / 平移画布」，不作证据。）

---

## 5. 未覆盖面

- 只读画布（D11-d）不可达：无快照版本、无带 `plan_id` 的 run → 现场证据缺，仅静态判定 P2-2。
- 指针离开画布（E13-b）缺现场读数，静态路径与 Esc 同一 `cancelLink`。
- 60 节点 / 90 边的大规模预算（spec §5 的 6ms/12ms 指标）未在真实页面构造，仅以本页 21 边 + 页内全量 21 边 8.9/11ms 作代理；如需严格达标需另造 60/90 的合成计划。
- `vite build` 未重跑（沿用 lead 前提事实）。

---

## 6. 复验记录（lead 在修复后重跑，2026-12-05 20:30 之后）

修复批次：A 批 `route/index.ts`（P0-1 stale `crossed`、`__pcPerf.cold`）、B 批 `use-interactions.ts:337-341`（P2-2 只读回传）、`route/options.ts:48-49`（P1-1 端口收窄 `portMin/portMax 0.36/0.64`）、lead 把 `crossNodeCost` 默认 260 → 55（`route/options.ts:34-61`，理由见 spec §3.1 注）。

**P0-1 复验（真页面 `plans/c32e2dea5649`，重启 dev 栈后全新加载）**
探针 `_diag/js/verify-crossed.js`：沿每条 `path.pc-edge-line` 每 4px 采样，用 `getScreenCTM` 投到屏幕坐标，与 14 张卡片矩形做内点判定（排除两端点），同时读 `data-crossed` 与 `.is-traversed`：

```json
{"edges":21,"nodes":14,"realCrossedNodes":[13],"fadedNodes":[13],
 "fadedWithoutCrossing":[],"crossedWithoutFade":[],"mismatchedEdges":0,
 "perf":{"cold":null,"routing":{"total":21,"reused":17,"computed":4,"ms":0.5}}}
```

- 唯一被穿过的节点与唯一变淡的节点是同一个（`N14`，`0.55`），**漏报 0、误报 0**；该边同时带 `is-crossing` 与 `data-crossed="node:N14"`。
- 视觉：`_diag/canvas-v2-final.png` 中「模块清单与边界 (service 行) · 4.4」明显比邻卡淡，红线从卡片下穿过。
- `__pcPerf.cold` 为 null 属正常：探针在页面已挂载后取样，冷启动帧发生在加载期；重启后首帧实测写在 `window.__pcPerf.cold`，需在 `-WaitMs` 之前不注入任何 JS 才抓得到。

**门禁复跑（lead）**
```
npx tsc --noEmit        → exit 0，整体 0 error
npx vitest run          → Test Files 14 passed (14) / Tests 145 passed (145)
npx vite build          → ✓ built in 4.07s（$env:TEMP 需指向仓库内目录，否则 esbuild 在用户 Temp 上 Access denied）
```
（145 = 验收时的 141 + B 批只读用例 1 + A 批 crossed 回归 3。）

**仍未处理（转已知残留，不阻塞本次交付）**
- P1-1 未闭合部分：长边最远仍约有 25px 的起手点偏移（B 批选 (a) 收窄端口，未做「圆点跟着真实端口走」）。
- P2-4：`N2/N12` 卡片重叠 75.8×42.3px，来自 `pages/plan/derive.ts` 的既有布局 + 库里存的旧坐标，非本次写域。
- `PlanPage.tsx` 仍走 `connectNodes` 兼容壳（行为等价，多一跳）。

