状态：现行 ｜ 校准基线：97cca01

> **冻结的实现契约。** 只在改前端几何路由时按「实现必须满足」执行，不要用它约束架构层改动。

# 画布连线 v2：路由 + 交互规格

适用：`/plans/:id` 编排画布，`/runs/:id` 复用同一组件 ｜ 唯一事实源：本文件 + `canvas/route/types.ts`
读者：A 批（路由引擎）、B 批（画布交互）、C 批（样式与页面接线）。三批并行，但都以本文件的契约和验收为准。

本文件只定义「连线怎么算、怎么交互、怎么验收」，不改后端、不改数据结构、不新增 npm 依赖。所有坐标是画布世界坐标，单位 px。

---

## 0. 一句话方案

把「按固定列宽猜一条 H-V-H 折线」换成「端口对评分 + 正交可见性图 A* + 动态泳道」，把「每次 pointermove 全量重算」换成「rAF 合并 + 1px 签名 + 上一帧复用」，把「左右两个手柄」换成「四边端口 + 统一落点/清理状态机」，再用 `EdgeRoute.crossed` 驱动节点半透明。

---

## 1. 缺陷与根因

> 本节是 v2 落地前的取证快照，`路径:行号` 记录的是当时（`8cf9037` 之前）的位置。相关前端文件已被 `e897fa0` 重写或迁移：`edges.ts` 现为 215 行薄兼容层（几何全部迁进 `canvas/route/`），`plan-canvas.tsx` 移到 `frontend/src/ui/mac/graph/plan-canvas.tsx`。因此这里不写 `edges.ts` 的行号，只按函数名/常量名指代旧实现；其余行号保留当时的取证结论，不再对应现行代码。

### 1.1 拖拽卡顿

| 证据 | 根因 |
|---|---|
| `frontend/src/ui/mac/graph/canvas/edge-layer.tsx:71` | `routeEdges(...)` 直接写在组件渲染体里；任何一次父组件重渲染都会全量重算，没有 `useMemo`，也没有「位置没变就跳过」。 |
| `frontend/src/ui/mac/graph/canvas/plan-canvas.tsx:264` | `positionOf` 每次渲染新建；拖拽时它返回新的 `drag.point`，EdgeLayer 的入参身份每帧都变。 |
| `frontend/src/ui/mac/graph/canvas/use-interactions.ts:271-280` | 每个 `pointermove` 都 `setDrag`，高刷新率鼠标一帧可触发多次；React 渲染次数跟着指针事件走，而不是跟着屏幕帧走。 |
| 旧 `edges.ts` 的 `gapLeft` / `rightEdgeAt` / `leftEdgeAfter`（v2 前） | 每条边都对全部节点做 `reduce` 求列间隙与左右边缘；90 条边 × 60 个节点，且没有缓存。 |
| `frontend/src/ui/mac/graph/canvas/edge-layer.tsx:95` | `edges.map` 每帧重建全部 `<g>`；节点卡也未 `memo`，`plan-canvas.tsx:348-367` 每次渲染新建回调，所有卡一起重渲染。 |
| 全局 | 没有 `prev` 复用：拖一个节点也会把 90 条边全部重算，尽管只有它的邻边可能变化。 |

结论：卡顿不是单点，是「事件频率 × 全量算法 × 全量 React 重建」叠乘。只加 `useMemo` 不够，必须同时做增量路由和 rAF 合并。

### 1.2 两节点连接 bug

| 证据 | 根因 |
|---|---|
| `frontend/src/ui/mac/graph/canvas/plan-canvas.tsx:276` | `onPointerCancel={onPointerUp}`：系统取消（触控被父级接管、窗口失焦）会被当成成功落线，凭空建边。 |
| `frontend/src/ui/mac/graph/canvas/use-interactions.ts:344` | `if (mode.current === "link" && link)` 读的是渲染闭包里的 `link`；快速按下/抬起或一帧内多次 move 时，闭包可能还是旧值，落线被跳过。 |
| `frontend/src/ui/mac/graph/canvas/use-interactions.ts:284-288` | 命中只用 `pos[node.uid]` 的精确矩形，既不用 `drag.point`，也不用卡片实际高度；展开的卡下半截点不中。 |
| 同上 | `over.uid !== link.from` 把源节点排除，落到自己身上没有任何反馈，`self` 这一路永远走不到。 |
| `frontend/src/ui/mac/graph/canvas/use-interactions.ts:246-255` | 起线只认 `LinkSide`（out/in），物理边固定为左/右；没有四边端口，也没有「任意边到任意边」。 |
| `frontend/src/ui/mac/graph/canvas/plan-canvas.tsx:172-201` | Esc 只清菜单/选择，不清 `mode`/`link`；`plan-canvas.tsx:227-235` 右键在边上直接 return，同样不清。 |
| 全局 | 指针移出画布没有清理；`mode` 停在 `link`，下次 pointerdown 还可能带着旧预览线。 |
| `frontend/src/pages/plan/use-plan-queries.ts:87-97` | 页面层对 `readOnly` / `from===to` 静默 return，对重复边只发一句 toast；没有 `reverse`，调用方拿不到结构化结果。 |

结论：连接链路的「开始 → 命中 → 落线 → 清理 → 回传」五段各自有漏洞，必须用一个显式状态机收口，而不是继续在 `onPointerUp` 里打补丁。

### 1.3 限制多

- `node-card.tsx:211-226`：只有左右两个 12px 手柄；顶部/底部、整条边框、Shift+节点体都不能起线。
- `use-interactions.ts:36-41`：`LinkDraft` 只有 `side: "out" | "in"`，没有物理边，也没有端口偏移。
- 旧 `edges.ts` 的 `isForwardBox`（v2 前）：以 `to.x >= from.x + from.w + 20` 判定「正向」，20px 是拍脑袋阈值；不满足就掉进回退/叠放分支。
- 旧 `edges.ts` 的 `boxOf`（v2 前）：固定 `NODE_W/NODE_H`，展开卡的真实高度不参与避障。
- 旧 `edges.ts` 的正向走线（v2 前）：正向只走 H-V-H 三折，不允许「先下后右再上」这类更短路径。

### 1.4 连线展示诡异、几何硬编码

旧 `edges.ts` 的常量表（v2 前）把布局当成固定值：

```ts
LANE_INSET = 16; LANE_STEP = 14; LANE_MIN = 5;
BACK_OFFSET = 34; BACK_LANE_GAP = 14; BACK_GUTTER = 14; STACK_STEP = 13; LANE_CLEAR = 6;
```

具体表现：

- 旧 `edges.ts` 的泳道（v2 前）按固定 `LANE_INSET/LANE_STEP` 递增，空隙大时线挤在一边，空隙小时线叠在一起。
- 旧 `edges.ts` 的回退线（v2 前）固定从 `BACK_OFFSET=34` 绕出，节点多时绕到别的卡上；同文件的叠放线固定 `STACK_STEP=13`。
- 旧 `edges.ts` 找不到列间隙时用 `columnX - 44` 兜底（v2 前），44 与真实间隙无关。
- 旧 `edges.ts` 的预览线（v2 前）硬编码 `+24/+28`，与最终落线不是同一套几何。
- 旧 `edges.ts` 的固定高度（`boxOf`，v2 前）让连线穿过展开卡的任务列表。
- CSS `frontend/src/ui/mac/graph/canvas-css/02-node.css:116-119` 用 `top: 36px` 把展开卡的端口钉死，卡片内容一变就错位。

### 1.5 「节点在连线上」没有表达

现有 `EdgeRoute` 只有 `points/label/back`，没有「这条线穿过了哪些节点」的信息；`node-card` 也没有对应的透明态。需求⑤不是加一条 CSS 就能完成，必须先让路由结果携带 `crossed`，再把集合压成稳定签名传给 `memo` 组件。

---

## 2. 新规则（实现必须满足）

### 2.1 端口

- 四条物理边：`left | right | top | bottom`。
- 端口位置 = 边上的内缩比例 `offset ∈ [portMin, portMax]`（默认 `[0.18, 0.82]`）；`0` 是左/上端，`1` 是右/下端。
- 语义方向与物理边解耦：`out` 表示本节点是源，`in` 表示本节点是目标；同一条物理边既可能作为出口，也可能作为入口，由评分决定。
- 端口对评分选出，评分函数见 §3.3；同输入必须同输出（禁止 `Math.random`、禁止依赖对象插入顺序）。
- 非端点节点默认不再是「绝对墙」：`crossNodeCost`（默认 260）给穿越定价，`0` 才退回严格避障；规则见 §3.3.1。否则 `.is-traversed` 永远不会出现，需求⑤等于没做。

### 2.2 路径

- 正交折线，只允许水平/垂直段。
- 严格候选：使用节点矩形膨胀 `obstacleGap` 后的正交可见性图 + A*，路径不得进入任何**非端点**节点的膨胀矩形。
- 有价穿越候选：当 `crossNodeCost > 0` 时，另算 L/Z 直连候选，允许穿过非端点节点，按 §3.3.1 与严格候选比价；选中的穿越节点写进 `EdgeRoute.crossed`。
- 与已占用平行段的间距必须 `≥ edgeGap`；小于它视为贴线，严格候选与有价穿越候选都直接淘汰；`2*edgeGap` 内的近邻才计软惩罚。
- 垂直交叉允许；有价穿越时线会落在被穿节点内部，这是需求⑤要展示的状态，不是 bug。
- 端口外伸段（端口 → 膨胀边界外 `portStub`）允许穿过本节点自己的膨胀框；严格候选不得穿过其它节点。

### 2.3 泳道

- 不再使用任何固定 `LANE_INSET / LANE_STEP / BACK_OFFSET / BACK_LANE_GAP / STACK_STEP / BACK_GUTTER / LANE_CLEAR`。
- 泳道在「自由走廊」内动态计算：`step = clamp(可用空隙 / (n + 1), laneMinGap, laneMaxGap)`，`n` 是该走廊内需要并行的段数。
- 走廊内按 `(当前坐标, route.key, segmentIndex)` 排序后取槽位；槽位带居中，保证两侧留白对称。
- 空隙不足时保持原坐标（A* 已保证 `obstacleGap` 和 `edgeGap`），不强行挤压。

### 2.4 自环

- `from === to` 时走专用回路，不走 A*。
- 绕自身一侧，4~6 个折点；优先选择空隙最大的一侧，其次按 `right → bottom → left → top` 的固定顺序。
- 回路不得穿过自身矩形；默认同样不穿其它节点（自环没有「直连」语义，不给穿越定价），所有候选都失败时走 §3.8 的兜底并填 `crossed`。

### 2.5 数据契约

- `EdgeRoute` 必须带 `crossed: string[]`、`ports: PortPair`、`length: number`、`key: string`。
- `crossed` 是**有价穿越或兜底**命中的非端点 uid，已排序；UI 据此加 `.is-traversed`，不再当作「异常兜底」。
- `RouteInput.prev?: ReadonlyMap<string, EdgeRoute>` + `RouteInput.dirty?: ReadonlySet<string>`，返回 `RouteStats { total, reused, computed, ms }`。
- `window.__pcPerf` 只在 `perfDebug` 打开时写，结构见 `canvas/types.ts` 的 `CanvasPerfSnapshot`。

### 2.6 兼容

- `canvas/edges.ts` 改成薄兼容层，继续导出 `edgeKeyOf`、`EDGE_KINDS`、`edgeLook`、`MARKERS`、`roundPath`，避免 `edge-layer`、`flow-tab`、`pages/run` 等调用点一起炸。
- 所有新 props 可选；`/runs/:id` 不传新 props 也必须编译、渲染、只读行为不变。
- `onConnect` 保留但标 `@deprecated`；`onLinkResult` 优先。

### 2.7 交互

- 起线：hover 显示四边手柄；整条边框可起线；`Shift` + 节点体起线。
- 手柄语义：`left/top = in`，`right/bottom = out`；四边都有，任意边到任意边，落线时端口由引擎重算。
- 落点矩形膨胀 `linkHitSlop`（默认 8px）；连线期间 `positionOf(uid) = drag?.uid === uid ? drag.point : pos[uid]`。
- 清理：`pointerup`、`pointercancel`、`Esc`、右键、移出画布、`lostpointercapture` 都必须清 `mode`、`link`、`link.over`、`linkCrossed`、pointer capture。
- 结果回传：`onLinkResult({ from, to, ok, reason })`，`reason ∈ self | duplicate | reverse | readonly | ok`；`pointercancel`/空落点不回调。
- 页面按 reason 出中文提示（文案见 §6.7），不再静默。

---

## 3. 引擎算法

入口：

```ts
// canvas/route/index.ts
export function routeEdges(input: RouteInput): RouteOutput;
```

### 3.1 规范化

1. 节点按 `uid` 字典序排序；`w/h` 取 `max(1, 实测值)`。调用方传实际卡片尺寸；未测量时 B 批回退 `NODE_W/NODE_H`。
2. 边按 `key` 字典序排序；端点缺失的边跳过（不写入 `routes`，但仍计入 `total`）。
3. 合并 `RouteOptions` 默认值；默认值集中在 `route/options.ts`，`types.ts` 不写运行时常量。
4. 预计算每个节点的 `center`、四条边的端口点函数。

默认参数：

| 参数 | 默认 | 说明 |
|---|---:|---|
| `obstacleGap` | 12 | 障碍膨胀 |
| `edgeGap` | 8 | 平行线最小间距 |
| `laneMinGap` | 8 | 泳道最小步距 |
| `laneMaxGap` | 18 | 泳道最大步距 |
| `portMin` / `portMax` | 0.18 / 0.82 | 端口内缩范围 |
| `portStub` | 12 | 端口外伸段 |
| `bendCost` | 14 | 折角权重 w1 |
| `crossNodeCost` | **55** | 单次穿越非端点节点的代价；`0` = 严格避障。**lead 定稿改值**，理由见下方注 |
| `portCrowdCost` | 10 | 端口拥挤权重 w2 |
| `laneCrowdCost` | 8 | 平行段软惩罚 |
| `directionPenalty` | 24 | 背向目标惩罚 |
| `detourFactor` | 0.35 | 绕远系数 |
| `maxBends` | 10 | 折角上限 |
| `labelMinSpan` | 58 | 标签最小水平段 |
| `cornerRadius` | 12 | 绘制圆角，不参与路由 |
| `selfLoopGap` | 28 | 自环基准外扩 |
| `maxPortPairs` | 8 | 每边评估的端口对上限 |
| `reuseEpsilon` | 0.5 | 复用坐标容差 |

> **`crossNodeCost` 定稿值：55（原稿 260 作废）**
> 实测（10×6 网格、90 条边、A 批 `edges.spec.ts`）在 `260 / detourFactor 0.35 ≈ 743px` 的阈值下，`crossed` 非空的边数是 **0** —— 紧凑布局里绕开一张卡只多走 100~150px，永远买不起一次穿越。那意味着需求⑤（「节点处于连线上时变半透明」）在真实数据上是死代码。
> 取 `55`：`55 / 0.35 ≈ 157px`，比常见绕行差价低一档，于是引擎宁可走直线、把被穿过的卡片交给 `.is-traversed` 变淡，而不是为了「不压卡片」绕出一堆折角。这也正是用户要的「动态计算、别死板」。
> 需要旧语义时用 prop 覆盖：`<PlanCanvas routing={{ crossNodeCost: 0 }} />`（严格避障）。
> 依赖 260 的历史表述（§3.3.1 示例、§5.4 断言阈值、§9/§10）一律按 55 读；`crossNodeCost: 0` 的行为不变。

### 3.2 障碍与可见性图

```text
O_i = inflate(rect_i, obstacleGap)
frame = inflate(bounds(all O_i), max(32, obstacleGap * 2))
```

- 顶点：每个 `O_i` 的四个角 + `frame` 的四个角。
- 连线：对每个唯一的 x，把同 x 的顶点按 y 排序，相邻两点若线段不穿过任何 `O_i` 内部则连边；对每个唯一的 y 同理。这样得到 O(N) 条边，而不是 O(N²)。
- 端点判定：线段端点落在 `O_i` 边界上算可见；内部算遮挡。用 `eps = 0.01`，避免浮点误差把贴边判成穿透。
- 图只依赖节点，和边无关；一次 `routeEdges` 调用内构建一次，所有边复用。

伪代码：

```ts
interface V { x: number; y: number; id: number }
function buildGraph(rects: NodeRect[], opt: RouteOptions) {
  const obs = rects.map(r => inflate(r, opt.obstacleGap));
  const verts = obs.flatMap(o => corners(o)).concat(corners(frameOf(obs, opt)));
  const adj: number[][] = Array.from({ length: verts.length }, () => []);
  for (const axis of ["x", "y"] as const) {
    for (const line of groupBy(verts, v => round(v[axis]))) {
      line.sort((a, b) => other(a) - other(b) || a.id - b.id);
      for (let i = 1; i < line.length; i++) {
        if (segmentFree(line[i - 1], line[i], obs)) {
          adj[line[i - 1].id].push(line[i].id);
          adj[line[i].id].push(line[i - 1].id);
        }
      }
    }
  }
  return { verts, adj, obs, frame };
}
```

### 3.3 端口对与评分

对每条边枚举 16 个 `(outSide, inSide)` 组合，先算一个便宜的启发值，排序后取前 `maxPortPairs` 个做完整 A*：

```text
portPoint(rect, side, offset):
  left   -> (rect.x,               rect.y + offset*rect.h)
  right  -> (rect.x + rect.w,      rect.y + offset*rect.h)
  top    -> (rect.x + offset*rect.w, rect.y)
  bottom -> (rect.x + offset*rect.w, rect.y + rect.h)

offset(side, otherCenter):
  left/right  -> clamp((otherCenter.y - rect.y) / rect.h, portMin, portMax)
  top/bottom  -> clamp((otherCenter.x - rect.x) / rect.w, portMin, portMax)
```

端口拥挤时的确定性微调：若同节点同边已有端口用过，且新 offset 与已用 offset 相差 `< 0.08`，向空闲方向平移 `0.12`，再夹回 `[portMin, portMax]`。只做一次，不做搜索。

方向合理性：

```text
normal(left)=(-1,0)  normal(right)=(1,0)  normal(top)=(0,-1)  normal(bottom)=(0,1)
dirBad(out) = dot(normal(out), to.center - from.center) < 0 ? 1 : 0
dirBad(in)  = dot(normal(in),  from.center - to.center) < 0 ? 1 : 0
```

完整评分（越小越好）：

```text
score =
    length
  + bends * bendCost
  + portCrowd * portCrowdCost
  + dirBad * directionPenalty
  + max(0, length - manhattan(portFrom, portTo)) * detourFactor
  + crossed.length * crossNodeCost
  + laneSoft
```

- `length` 含两段端口外伸。
- `bends` = 简化后折线的内点数（`points.length - 2`）。
- `portCrowd` = 两个端点所在 `(uid, side)` 的已用次数之和。
- `laneSoft` = `laneCrowdCost * Σ min(1, overlapLength / 40)`，只对与已提交段平行且间距 `< 2*edgeGap` 的段计。
- 严格候选的硬约束（任一命中则作废）：穿入非端点 `O_i`；与已提交平行段间距 `< edgeGap` 且投影重叠；`bends > maxBends`。
- 有价穿越候选不套用「穿入非端点」这条硬约束，改由 §3.3.1 计价；平行贴线与折角上限仍然是硬约束。

确定性排序：

1. `score` 升序；
2. `outSide` 按 `right, bottom, left, top` 的序号；
3. `inSide` 同上；
4. `fromOffset`、`toOffset` 升序；
5. 折线序列化（坐标四舍五入到 0.01）字典序。

`maxPortPairs` 截断只用于省时间，不改变「同输入同输出」：截断前的排序必须完全确定。

#### 3.3.1 有价穿越（`crossNodeCost`）

A* 仍在「膨胀矩形是墙」的图上跑，不把穿越边塞进可见性图——那会把 O(N) 条边膨胀成 O(N²)，还会让平局不确定。穿越是**端口对内的第二候选**，只在比价赢的时候替换严格路径：

```text
if (crossNodeCost <= 0 || from === to) → 只用严格候选（0 = 严格禁止）

strict = routePair(...)                    // §3.4，crossed 必为空
if (!strict) → 走 §3.8 兜底

directs = [
  H-V:   fromStub → (toStub.x, fromStub.y) → toStub,
  V-H:   fromStub → (fromStub.x, toStub.y) → toStub,
  H-V-H: fromStub → (xm, fromStub.y) → (xm, toStub.y) → toStub,  xm = (fromStub.x + toStub.x) / 2,
  V-H-V: fromStub → (fromStub.x, ym) → (toStub.x, ym) → toStub,  ym = (fromStub.y + toStub.y) / 2,
]
每个候选都接回真实端口点并 simplify；按 §3.3 的确定性键排序。

对每个 direct：
  crossed = 与**实际矩形**相交的非端点节点（去重、排序）
  crossingCost = crossed.length * crossNodeCost
  directScore = length + bends * bendCost
              + portCrowd * portCrowdCost + dirBad * directionPenalty
              + crossingCost + laneSoft
  detourCost = max(0, strict.length - direct.length) * detourFactor

选 direct 当且仅当：
  crossingCost < detourCost        // lead 定的比价规则
  且 directScore < strictScore     // 折角/拥挤更差时仍不穿越
  且 bends <= maxBends
  且 与已提交平行段不贴线（< edgeGap 且投影重叠 → 淘汰）
```

要点：

- `direct.length` 是「直线长度」的实操定义：同一对端口点、含两端 `portStub` 的最短 L/Z 折线。
- `crossed` 只统计**非端点**节点；端点自己的实际矩形不算。
- 多个节点被穿时按次数累加，不按「一次穿越」打包；`crossNodeCost: 260` 时，绕行差价要超过 260 才值得穿一个。
- `crossNodeCost: 0` 直接跳过 `directs`，行为与旧版严格避障一致，供 `routing={{ crossNodeCost: 0 }}` 覆盖。
- 选中的 `direct` 也必须填 `label`、`back`、`ports`、`length`，与 A* 结果同构；`rows` 的平行间距归位（§3.6）只对未穿越段做，被穿节点的段保持直线。
- 这条规则只影响「选哪条」，不改变 A* 的启发与最优性；同输入仍同输出。

### 3.4 A*

- 状态：`(vertexId, incomingDir)`，`incomingDir ∈ {none, right, down, left, up}`；起点为 `none`。
- 起点/终点：端口点沿外法线走 `obstacleGap + portStub` 得到 `startStub` / `goalStub`；A* 在 stub 之间跑，最终路径再接回真实端口点。
- 虚拟边：`startStub`/`goalStub` 与图中所有同 x 或同 y 且可见的顶点相连；若 stub 之间同 x/y 且可见，直接连。
- 边权：

```text
w(u -> v) =
    dist(u, v)
  + (dir(u -> v) !== incomingDir(u) ? bendCost : 0)
  + occupancyPenalty(u -> v)
```

`occupancyPenalty` 对已提交段做线性扫描：平行且间距 `< edgeGap` 且投影重叠 → `Infinity`；间距 `< 2*edgeGap` → 软惩罚（同 `laneSoft`）。垂直交叉不计。

- 启发：`h = manhattan(v, goalStub)`，可采纳（所有边权 ≥ 长度）。
- 邻居顺序：先按顶点 `(x, y, id)` 排序，再按方向 `right, down, left, up`；堆比较键 `(f, g, vertexId, dir)`，保证平局稳定。
- 早停：第一个端口对完整跑完后得到 `best`；后续端口对的 A* 在 `g + h >= best` 时剪枝。剪枝只影响速度，不影响最优性和确定性。
- 路径简化：去掉共线中间点；连续重复点去重；相邻段方向必须交替。

伪代码：

```ts
function routePair(from, to, ports, graph, committed, opt) {
  const start = stubOf(from, ports.from, opt);
  const goal = stubOf(to, ports.to, opt);
  if (stubHitsOtherNode(start, from.uid, graph.obs)) return null;
  if (stubHitsOtherNode(goal, to.uid, graph.obs)) return null;
  const raw = astar(start, goal, graph, committed, opt);
  if (!raw) return null;
  return simplify([portPoint(from, ports.from), start, ...raw, goal, portPoint(to, ports.to)]);
}
```

### 3.5 结果字段

- `length`：所有段欧氏长度之和，`round2`。
- `label`：简化后最长的水平段；长度 `≥ labelMinSpan` 时取中点，否则 `null`；平局取 y 小、再 x 小。
- `crossed`：对每一段与每个**非端点**节点的**实际矩形**做相交测试（不含膨胀），命中的 uid 去重、排序。默认 `crossNodeCost: 260` 时，非空是 §3.3.1 有价穿越的结果；`0` 时只可能来自 §3.8 兜底。UI 一律据此加 `.is-traversed`。
- `back`：`to.center.x < from.center.x`，或 x 相等且 `to.center.y < from.center.y`，或自环。
- `ports`：实际使用的 `PortPair`，offset 保留 4 位小数。

### 3.6 动态泳道

A* 的路径可能贴着膨胀边界，多个边会共用同一条线；在全部边选完后做一次「泳道归位」：

0. 先跳过 `crossed.length > 0` 的路线：有价穿越已经是一条第直线，再归位会把它推回节点里；它们的坐标保持原样。
1. 收集每条路线剩余段，标记首/末段为端口外伸段（不参与移动）。
2. 垂直段按「自由走廊」分组：
   - `left = max(o.right)`，取所有 `o.right <= x + eps` 且与段 y 区间重叠的膨胀矩形；
   - `right = min(o.left)`，取所有 `o.left >= x - eps` 且与段 y 区间重叠的膨胀矩形；
   - 没有边界时用外框。组键 `V:${left}:${right}`。
3. 水平段同理，组键 `H:${top}:${bottom}`。
4. 组内按 `(当前坐标, route.key, segmentIndex)` 排序；`n = 段数`；`step = clamp((right-left)/(n+1), laneMinGap, laneMaxGap)`。
5. 槽位居中：`start = left + (width - step*(n-1)) / 2`；第 i 段目标坐标 `start + i*step`。
6. 若 `width < laneMinGap * (n + 1)`，该组跳过（保持 A* 原坐标），不强行挤压。
7. 把目标坐标写回共享折点：垂直段改 x，水平段改 y；同一折点被同方向两段争用时跳过该组，避免撕裂路径。
8. 逐条路线校验：仍在所有 `O_i` 外、与其它平行段间距 `≥ edgeGap`、不自交。校验失败则整条路线回退到泳道前坐标（按 `route.key` 升序处理，保证确定性）。
9. 重算 `length`、`label`、`crossed`。

这一步不改变拓扑，只把「贴着障碍边」的线推进走廊中央；`MIN_GAP=8` 与 `EDGE_GAP=8` 对齐，所以归位后不会比 A* 阶段更挤。

### 3.7 自环

```text
候选出口边：right, bottom, left, top（固定顺序）
对每条出口边：
  d = clamp(到最近障碍/外框的距离 / 2, selfLoopGap, selfLoopGap * 2)
  p0 = 出口边上 offset=.30 的端口点
  p1 = p0 + normal * portStub
  p2 = p1 + normal * d
  p3 = p2 沿边方向走 1/3 边长
  p4 = p3 + normal * (d * 0.55)
  p5 = p4 沿边方向走回 1/3 边长，落到同一条边的 offset=.70 处的外侧
  p6 = 该边的端口点
  points = [p0, p1, p2, p3, p4, p5, p6]
```

- 简化后保留 4~6 个折点。
- 逐段检查不穿自身实际矩形、不穿其它节点膨胀矩形、不自交。
- 所有出口边都失败 → §3.8。

### 3.8 兜底

当所有端口对都失败（目标被完全围住、节点重叠等）：

- 取「穿过节点数最少、长度最短」的 L 形或 Z 形路径；
- 照常填 `crossed`，让 UI 把被穿节点变半透明；`crossNodeCost: 0` 时这是唯一会填 `crossed` 的路径；
- 该结果仍写入 `routes`，不让线消失；
- 兜底路径也参与 `stats.computed`，不参与 `reused`。

### 3.9 增量复用

对每条 `prev` 中的路线：

```text
可复用 ⇔
  key 仍在当前边集合
  且 端点存在
  且 端点矩形按同 ports 重算的端口点与 route.points 首尾相差 ≤ reuseEpsilon
  且 dirty 不含任一端点
  且 对每个 dirty 节点：
       - 不在 route.crossed
       - 实际矩形膨胀 edgeGap/2 后不与任何段相交
```

- `dirty === undefined` → 全部重算（保守）。
- `dirty` 为空集 → 全部可复用（边集合没变时）。
- 复用的路线先按 key 注册到「已占用段/端口」表，再计算新边；这样新边会避开复用线，结果稳定。
- 新增/删除边只影响相关路线；删除边不会让其它线失效，但会释放占用的段/端口。

### 3.10 复杂度

- 图构建：`O(N log N)`（每条 x/y 线排序 + 相邻段 O(N) 检测）。
- 单条边：`≤ maxPortPairs` 次 A*，图规模 `4N + 4` 个顶点、`O(N)` 条边；A* 扩展量远小于网格法。
- 泳道：`O(S log S + S²)`，`S` 为段数（90 边约 450 段）。
- 全量 90 边在 60 节点上应落在 6ms 内；拖拽时只重算受影响边。

---

## 4. 类型契约

### 4.1 `canvas/route/types.ts`（纯类型，无运行时）

必须导出：

| 导出 | 说明 |
|---|---|
| `PortSide` | `"left" \| "right" \| "top" \| "bottom"` |
| `Point` | `{ x: number; y: number }` |
| `NodeRect` | `{ uid, x, y, w, h }`，`w/h` 为实际尺寸 |
| `Port` | `{ side, offset, x, y }` |
| `PortPair` | `{ from, to, fromOffset, toOffset }` |
| `RouteEdgeInput` | `{ key, from, to, kind?, critical? }` |
| `RouteOptions` | 全部路由参数，见 §3.1 |
| `RouteInput` | `{ nodes, edges, options?, prev?, dirty? }` |
| `EdgeRoute` | `{ key, points, label, back, crossed, ports, length }` |
| `RouteStats` | `{ total, reused, computed, ms }` |
| `RouteOutput` | `{ routes: Map<string, EdgeRoute>, stats }` |

约束：

- 不 import 任何模块，避免 `route ←→ canvas` 循环依赖。
- 不写默认常量；默认值在 `route/options.ts`。
- 所有数组用 `readonly` 入参，输出用普通数组（调用方可能排序）。

### 4.2 `canvas/types.ts`

新增/调整（全部保持向后兼容）：

| 导出 | 说明 |
|---|---|
| `NodeSize` | `{ w, h }`，卡片实测尺寸 |
| `CanvasLinkReason` | `self \| duplicate \| reverse \| readonly \| ok` |
| `CanvasLinkResult` | `{ from, to, ok, reason }`，`from → to` 始终是语义方向 |
| `CanvasLinkDraft` | `{ from, side, fromPort, cursor, over, overPort, preview }` |
| `InteractionMode` | `idle \| pan \| node \| link \| marquee` |
| `DragDraft` / `MarqueeRect` | 从 hook 移到公共类型，hook 可再导出保持兼容 |
| `UseCanvasInteractionsArgs` | hook 入参；含 `sizes?`、`onLinkResult?`、`showLinkHints?`、`linkHitSlop?` |
| `CanvasInteractions` | hook 返回值；含 `linkCrossed`、`onPointerCancel`、`onPointerLeave`、`cancelLink` |
| `CanvasPerfFrame` / `CanvasPerfSnapshot` | `window.__pcPerf` 的结构 |

`PlanCanvasProps` 新增可选字段：

```ts
onLinkResult?: (result: CanvasLinkResult) => void;
showLinkHints?: boolean;   // 默认 true
perfDebug?: boolean;       // 默认 false
routing?: Partial<RouteOptions>;
linkHitSlop?: number;      // 默认 8
```

`onConnect?` 保留并标 `@deprecated`；两者同时给时只调 `onLinkResult`。

`sizes` 不在 `PlanCanvasProps` 上暴露：它由 `PlanCanvas` 内部的 `use-viewport` 返回，再传给 `useCanvasInteractions` 和 `EdgeLayer`；外部调用方不需要知道测量细节。

### 4.3 `canvas/edges.ts` 兼容层

仍导出：

```ts
edgeKeyOf(from, to, kind?) : string
EDGE_KINDS, edgeLook, MARKERS, roundPath
```

内部改为调用 `route/routeEdges`；旧的 `LANE_INSET` 等常量删除。其它调用点只依赖上述符号，无需改动。

---

## 5. 性能预算与测法

### 5.1 预算

| 场景 | 预算 | 环境 |
|---|---:|---|
| 60 节点 / 90 边全量路由 | 中位数 ≤ 6ms，p95 ≤ 12ms | Node（vitest，warm 3 次后取 5 次） |
| 拖拽一帧 | 每帧最多 1 次 `routeEdges`；`reused / total ≥ 0.8` | jsdom 组件测试 |
| 单次 pointermove | 不直接路由；只写 pending 点 | 两者 |
| 60 节点渲染 | 只有位置/透明签名变化的卡重渲染 | React Profiler 手工验收 |

jsdom 不测毫秒（CI 波动大），只测调用次数与复用率；真实 6ms 由 `edges.spec.ts` 在 Node 环境守。

### 5.2 rAF 合并 + 1px 签名

B 批在 `use-interactions.ts` 内实现：

```ts
const pending = useRef<Point | null>(null);
const raf = useRef(0);

function onPointerMove(e) {
  const p = toWorld(e.clientX, e.clientY);
  pending.current = p;
  if (!raf.current) {
    raf.current = requestAnimationFrame(() => {
      raf.current = 0;
      const next = pending.current;
      if (!next) return;
      const q = { x: Math.round(next.x), y: Math.round(next.y) };
      setDrag(prev => samePoint(prev?.point, q) ? prev : { uid, point: q });
    });
  }
}
```

- 位置量化到 1px；相同则返回原对象，React 不重渲染。
- 拖线同样在 rAF 里更新 `cursor/over/overPort/preview/linkCrossed`。
- 不在 `pointermove` 里调用 `routeEdges`；路由只发生在渲染期的 `useMemo`。

### 5.3 EdgeLayer 的 memo 键

```ts
const rectKey = nodeRects
  .map(r => `${r.uid}:${round(r.x)},${round(r.y)},${round(r.w)},${round(r.h)}`)
  .join("|");
const edgeKey = edges.map(e => e.key ?? edgeKeyOf(e.from, e.to, e.kind)).join("|");

const out = useMemo(
  () => routeEdges({ nodes: nodeRects, edges, prev: prevRef.current, dirty, options }),
  [rectKey, edgeKey, optionsKey],
);
```

- `dirty` 由上一帧 rect 与当前 rect 的差异算出；尺寸变化也算 dirty。
- `prevRef` 在 `useEffect`/`useLayoutEffect` 里更新，保证同一帧只算一次。
- `perfDebug` 打开时把本次 `stats`、帧号、pointermove 次数写进 `window.__pcPerf`；`frames` 最多保留 120 条。

### 5.4 必测断言

`edges.spec.ts`：

1. 同输入跑两次，`JSON.stringify(routes)` 完全相等；默认参数与 `crossNodeCost: 0` 各跑一遍。
2. 20 个固定种子的随机布局，`crossNodeCost: 0`：所有路线不穿非端点节点（实际矩形与膨胀矩形都断言），`crossed` 全空。
3. 有价穿越：A、B 之间放一个节点，构造绕行差价远大于默认代价的布局（默认 `crossNodeCost` 已由 260 改 55，见 §3.1 注）；默认参数下该节点进 `crossed`（`.is-traversed` 的 DOM 断言放 B 批）；改成 `0` 后同布局 `crossed` 为空且路线绕开。再放一个绕行只差 40px 的近距离节点，默认参数不得穿越（`55 > 40*0.35`，比价不成立）。
4. 三条平行边跨同一走廊：三条线的垂直坐标互不相同，相邻间距 `∈ [8, 18]`，且不是旧的固定 14。
5. 目标在右侧：`ports` 优先 `right → left`；目标在左侧：优先 `left → right`。
6. 自环：`from === to` 时 `4 ≤ points.length - 2 ≤ 6`，且不自交。
7. 增量：60 节点 / 90 边，移动一个节点后 `stats.reused / stats.total ≥ 0.8`；只移动远处节点时 `computed` 不超过它的度数 + 2。
8. 全量耗时：warm 3 次后 5 次中位数 `≤ 6ms`。
9. 兜底：`crossNodeCost: 0` 且目标被四个节点围住时仍返回路线，`crossed.length > 0`。
10. 平行间距：任意两条平行段投影重叠时，垂直距离 `≥ 8`（被穿节点的穿越段除外）。
11. `EdgeRoute` 字段齐全，`length` 与逐段求和一致（误差 < 0.01）。

`use-interactions.spec.ts`：

1. 连续 40 次 `pointermove` + 一次 rAF：`routeEdges` 调用次数 ≤ 1。
2. `pointercancel`：`onLinkResult` 调用 0 次，`link` 归 null，capture 释放。
3. `Esc` / 右键 / `pointerleave`：各自清空 `link` 与预览。
4. 落在源节点：`{ ok: false, reason: "self" }`。
5. 已有同向边：`duplicate`；已有反向边：`reverse`；`readonly`：`readonly`。
6. 落点膨胀：目标边缘外 6px 命中，10px 不命中。
7. 四边手柄都渲染；整条边框可起线；`Shift` + 节点体可起线。
8. 从 `in` 手柄起线并落在 B 上：`from = B`、`to = 源节点`。
9. `linkCrossed` 包含预览线穿过的节点，不包含源节点。

---

## 6. 交互状态机

### 6.1 状态

| 状态 | 含义 | 渲染 |
|---|---|---|
| `idle` | 无手势 | 正常 |
| `pan` | 平移画布 | 光标 `grabbing` |
| `node` | 拖节点 | 节点跟手，画布不路由全量 |
| `link` | 拖线 | 预览线 + 四边手柄 + 落点高亮 |
| `marquee` | 框选 | 选框 |

`mode` 放 `useRef`，pointermove 读 ref，避免闭包旧值；`drag/link/marquee` 放 state 驱动渲染。

### 6.2 转移表

| 当前 | 事件 | 守卫 | 下一 | 副作用 |
|---|---|---|---|---|
| idle | pointerdown 画布空白 | 左键 | pan | 记录 origin，setPointerCapture(viewport)，清选择 |
| idle | pointerdown 画布空白 | 右键 | idle | 打开画布菜单 |
| idle | pointerdown 节点体 | 无 Shift、非手柄 | node | 选中，记录 origin，capture，`userMoved=false` |
| idle | pointerdown 节点体 | Shift | link(out) | 从最近边起线；`fromPort` 取最近边 |
| idle | pointerdown 手柄 | 非只读 | link(role) | `fromPort=side`，`role=side` 映射，capture 在 viewport |
| idle | pointerdown 节点边框 7px | 非只读、非手柄 | link(out) | 边框边即 `fromPort` |
| pan | pointermove | — | pan | 更新 view；不路由 |
| pan | pointerup | — | idle | 释放 capture |
| node | pointermove | — | node | rAF 更新 `drag.point`（1px 量化） |
| node | pointerup | 未移动 | idle | 单击/双击打开逻辑 |
| node | pointerup | 已移动 | idle | `onMove(uid, point)`，释放 capture |
| link | pointermove | — | link | rAF 更新 cursor、`over`、`overPort`、`preview`、`linkCrossed` |
| link | pointerup | 落在节点 | idle | 归一化 from/to；校验 reason；`onLinkResult`；清理 |
| link | pointerup | 落在空白 | idle | 清理，不回调 |
| link | pointercancel | — | idle | 清理，不回调 |
| link | Esc | — | idle | `cancelLink`，释放 capture |
| link | contextmenu | — | idle | `cancelLink`，阻止菜单 |
| link | pointerleave / lostpointercapture | — | idle | `cancelLink` |
| link | window blur | — | idle | `cancelLink` |
| marquee | pointermove | — | marquee | 更新选框 |
| marquee | pointerup | — | idle | 选中框内节点，释放 capture |
| 任意 | pointercancel | — | idle | 清 mode/drag/link/marquee，释放 capture；node 不提交位置 |

### 6.3 起线

- 四边手柄：`data-port="left|right|top|bottom"`；`role = left/top ? "in" : "out"`。
- 手柄 12px 圆点，hover 节点时 opacity 0 → 1；`showLinkHints=false` 时不渲染。
- 整条边框：节点内缩 7px 的透明带；`pointerdown` 命中带且不在任务行/滚动条上 → 起线。
- `Shift` + 节点体：从指针最近的边起线，默认 `right`。
- 只读：以上三条全部短路；`readonly` 时不进入 link。

### 6.4 命中

```ts
function hitTest(point: Point): { uid: string; side: PortSide } | null {
  for (const node of nodes.slice().reverse()) {       // 后画的在上面
    const p = positionOf(node.uid);                   // 拖拽中读 drag.point
    const s = sizes[node.uid] ?? { w: NODE_W, h: NODE_H };
    const r = { x: p.x - slop, y: p.y - slop, w: s.w + 2*slop, h: s.h + 2*slop };
    if (inside(point, r)) return { uid: node.uid, side: nearestSide(point, p, s) };
  }
  return null;
}
```

- `slop = linkHitSlop`，默认 8。
- `nearestSide` 取点到四条边距离最小者；相同距离按 `right → bottom → left → top`。
- 允许命中源节点；落线后得到 `self`，用户能看到反馈。
- `overPort` 的 offset 用 §3.3 的投影公式，供预览线和落点高亮使用。

### 6.5 清理

`cancelLink()` 必须幂等，做五件事：

1. `mode.current = "idle"`；
2. `linkRef.current = null`、`setLink(null)`；
3. `setLinkCrossed(EMPTY_SET)`；
4. `dragRef` 不清（拖节点与连线互斥）；
5. `releasePointerCapture(pointerId)`（存在且 `hasPointerCapture` 时）。

`pointerup` 成功落线也走同一套清理，只是先回调 `onLinkResult`。

### 6.6 结果归一化

```ts
function normalize(link: CanvasLinkDraft, over: string): { from: string; to: string } {
  return link.side === "out"
    ? { from: link.from, to: over }
    : { from: over, to: link.from };
}
```

校验顺序：

1. `readonly` → `{ ok: false, reason: "readonly" }`（正常不会进入 link，防御）。
2. `from === to` → `self`。
3. 已存在同向 `(from, to)` 任意 kind → `duplicate`。
4. 已存在反向 `(to, from)` 任意 kind → `reverse`。
5. 否则 → `{ ok: true, reason: "ok" }`。

`ok=true` 只表示「可以提交」；后端失败由页面 mutation 的错误提示负责。

### 6.7 页面提示

C 批在 `pages/plan/*` 用统一映射：

```ts
const LINK_MESSAGE: Record<Exclude<CanvasLinkReason, "ok">, string> = {
  self: "同一个节点之间的连线已忽略",
  duplicate: "同向连线已经存在",
  reverse: "反向连线已经存在，先删除再连",
  readonly: "只读画布，连线已忽略",
};
```

- `ok`：调用现有 `connectNodes` 的 mutation，不弹成功 toast（线出现就是反馈）。
- 失败：`notify("bad", LINK_MESSAGE[reason])`。
- `onConnect` 旧路径保留到 C 批迁移完；新代码只传 `onLinkResult`。

---

## 7. 节点半透明与数据流

### 7.1 类名与触发

| 类名 | 元素 | 触发 | 视觉 |
|---|---|---|---|
| `is-crossed` | 节点卡 | 拖线预览折线矩形相交，或候选落点 | `opacity: .45`（C 批定稿值），`transition: opacity 120ms` |
| `is-link-source` | 节点卡 | 起线节点 | `opacity: 1`，置顶 |
| `is-traversed` | 节点卡 | 静态 `EdgeRoute.crossed` 含该 uid | `opacity: .55`（C 批定稿值） |
| `is-crossing` | 边 `<g>` | 该边 `crossed.length > 0` | 线加深，`opacity: .9` |
| `is-target` | 节点卡 | `link.over === uid` | 落点描边（沿用现有样式） |

CSS（**以实际落地值为准**，见 `canvas-css/02-node.css:102-124`、`01-canvas.css:108-118`）：

```css
.pc-node.is-traversed { opacity: .55; }
.pc-node.is-crossed { opacity: .45; }
.pc-canvas:not(.is-linking) .pc-node.is-traversed:hover,
.pc-node.is-traversed.is-on,
.pc-node.is-link-source { opacity: 1; }
.pc-edge.is-crossing { opacity: .9; }
```

具体数值 C 批可微调，但「hover 恢复不透明」「源节点始终不透明」是硬要求；`is-crossed` 必须写在 `is-traversed` 之后（同级 specificity 决定拖拽反馈优先），悬停恢复必须用 `.pc-canvas:not(.is-linking)` 隔离，否则拖线时指针压在被扫过的卡上会把 `.45` 拉回 1。

### 7.2 数据流

```text
EdgeLayer（静态）
  routes: Map<key, EdgeRoute>
  → crossedStatic: Set<uid> = ∪ route.crossed
  → PlanCanvas

use-interactions（拖拽）
  linkCrossed: Set<uid>（预览线扫过的节点，不含源节点）
  link.over: uid | null
  → PlanCanvas

PlanCanvas（唯一汇总点）
  crossedDrag = link ? new Set([...linkCrossed, ...(link.over ? [link.over] : [])]) : ∅
  crossedAll  = new Set([...crossedStatic, ...crossedDrag])

  overlay(uid) = [
    crossedStatic.has(uid) ? "t" : "",
    crossedDrag.has(uid)  ? "x" : "",
    link?.from === uid    ? "s" : "",
  ].filter(Boolean).sort().join("")
  → <PlanNodeCard overlay={overlay(uid)} />
```

- `PlanCanvas` 是唯一汇总点：`EdgeLayer` 只交静态并集，`use-interactions` 只交拖拽并集；不要让两边各自算一套。
- `overlay` 是**每个节点**的排序后 `join("")` 签名字符串；不要把所有节点的全局签名塞给每张卡，那会让 60 张卡在任意一个节点被穿过时全部重渲染。全局 `crossedAll` 只给 `EdgeLayer` 判 `.is-crossing` 和 `perfDebug` 用。
- `PlanNodeCard` 用 `memo` 包裹；`overlay` 值相同就不重渲染。不要传 `Set` 或每帧新建的对象。
- 静态 `is-traversed` 与拖线 `is-crossed` 同时命中时，`is-link-source` 优先不透明；其余取更低的 opacity。
- 拖拽结束、`crossedDrag` 清空后，静态 `crossedAll` 仍是上一帧的真值，不闪回。

尺寸来源（透明度准不准的前提）：`use-viewport` 的 `registerNodeRef`（`use-viewport.ts:48`、`:196-199`）目前只把节点 DOM 存进 `nodeRefs`，视口 `ResizeObserver`（`:164-174`）只观察画布。B 批要在 `registerNodeRef` 登记时量 `offsetWidth/offsetHeight`，并给每个节点挂 `ResizeObserver`，扩成 `sizes: Record<string, NodeSize>`；`PlanCanvas` 同时传给 `use-interactions`（命中）与 `EdgeLayer`（`RouteInput.nodes` 的 `w/h`）。缺实测时回退 `NODE_W/NODE_H`（`layout.ts:8-11`），否则展开的任务区会被线穿过，`.is-traversed` 也会落在错误位置。

### 7.3 `crossed` 什么时候非空

`crossed` 是引擎的**正常输出**，不是异常：

1. 默认 `crossNodeCost: 260` 下，A、B 之间正好卡着一个节点、绕行差价超过 260 时，引擎主动穿过去，`crossed` 报出该 uid，UI 显示 `.is-traversed`——这是需求⑤的主路径。
2. `crossNodeCost: 0` 时退回严格避障，`crossed` 只可能来自 §3.8 兜底（目标被围死、节点重叠）。
3. 如果 60 节点普通布局里 `crossed` 大面积非空，先查 `sizes` 是否用了实测尺寸（§8.2），再查 `crossNodeCost` 是否被误设成 0 以下；按 §5.4 第 2、3 条分别跑两种模式。

---

## 8. 三批派工

### 8.1 A 批：路由引擎

**任务**：`task-2`。写域：

- `frontend/src/ui/mac/graph/canvas/route/types.ts`（只读契约，本文件已由架构师写好）
- `route/options.ts`、`route/geometry.ts`、`route/visibility.ts`、`route/astar.ts`、`route/ports.ts`、`route/lane.ts`、`route/index.ts`
- `frontend/src/ui/mac/graph/canvas/edges.ts`（薄兼容层）
- `frontend/src/ui/mac/graph/canvas/edges.spec.ts`（重写）

**动手前必读**：§1.1、§1.3、§1.4、§2.1–§2.6、§3 全部（**§3.3.1 有价穿越必须逐字实现**）、§5.1–§5.3、§5.4 的 `edges.spec.ts` 部分、§4.1。

**约束**：

- 每个 `route/*.ts` ≤ 400 行（架构师加严，仓规是 600）。
- 不 import React；不 import `canvas/types.ts`。
- 不新增依赖；不用 `any`；浮点比较统一 `EPS = 0.01`。
- 所有遍历顺序显式排序；禁止依赖 `Object.keys` / `Map` 插入顺序做几何决策。
- `edges.ts` 兼容层不得再出现旧常量名。

**验收**：

```bash
cd frontend
npx tsc --noEmit
npx vitest run src/ui/mac/graph/canvas/edges.spec.ts
cd ..
python tools/structure_audit.py --strict
rg "LANE_INSET|LANE_STEP|LANE_MIN|BACK_OFFSET|BACK_LANE_GAP|STACK_STEP|BACK_GUTTER|LANE_CLEAR" frontend/src
```

最后一条应无输出（docs 除外）。

### 8.2 B 批：画布组件与交互

**任务**：`task-3`。写域：

- `frontend/src/ui/mac/graph/plan-canvas.tsx`
- `canvas/edge-layer.tsx`、`canvas/use-interactions.ts`、`canvas/node-card.tsx`
- `canvas/use-viewport.ts`、`canvas/layout.ts`、`canvas/metrics.ts`
- 新增 `canvas/use-interactions.spec.ts`

**动手前必读**：§1.1、§1.2、§2.5–§2.7、§3.3.1、§3.9、§4.2、§5.2–§5.4 的 `use-interactions.spec.ts` 部分、§6 全部、§7 全部（**§7.2 的 sizes 与汇总职责**）。

**约束**：

- 所有新 props 可选；`/runs/:id` 不传新 props 仍只读可用。
- 节点卡实际尺寸：`use-viewport` 已有 `registerNodeRef`（`use-viewport.ts:48`、`:196-199`）和视口 `ResizeObserver`（`:164-174`），B 批把它扩成 `sizes: Record<string, NodeSize>`——`registerNodeRef` 登记时立刻量 `offsetWidth/offsetHeight`，并对**每个节点**挂 `ResizeObserver`（展开卡更高，必须跟着变）；卸载/换 uid 时 `disconnect` 并删 key。
- `PlanCanvas` 把 `sizes` 同时传给 `useCanvasInteractions` 与 `EdgeLayer`；`RouteInput.nodes` 的 `w/h` 读实测值，缺实测（首帧、未挂载、jsdom）回退 `NODE_W/NODE_H`（`layout.ts:8-11`）。不读实测，展开的任务区一定被线穿过。
- `positionOf` 是唯一位置入口；禁止在命中/路由里直接读 `pos[uid]`。
- `PlanNodeCard` 用 `memo`；传给它的 `overlay` 必须是字符串；回调用 `useCallback` 稳定。
- `mode`/`linkRef`/`pointerId` 放 ref；`drag/link` 放 state。
- pointermove 不直接调 `routeEdges`。
- `pointercancel` 与 `pointerup` 分开；`lostpointercapture` 兜底清理。

**验收**：

```bash
cd frontend
npx tsc --noEmit
npx vitest run src/ui/mac/graph/canvas/use-interactions.spec.ts
npx vitest run src/ui/mac
```

手工：`/plans/:id` 拖一个节点看帧率；四边起线、Shift 起线、自环提示、重复/反向提示、Esc/右键/移出画布清理；`/runs/:id` 只读不报错。

### 8.3 C 批：样式与页面接线

**任务**：`task-4`。写域：

- `frontend/src/ui/mac/graph/canvas-css/01-canvas.css`、`02-node.css`、`03-chrome.css`、`04-overlay.css`
- `frontend/src/ui/mac/graph/plan-canvas.css`
- `frontend/src/pages/plan/use-plan-queries.ts`、`use-plan-mutations.ts`
- `frontend/src/pages/plan/graph-tab.tsx`、`plan-body.tsx`、`flow-tab.tsx`

**动手前必读**：§1.5、§2.7、§4.2（`onLinkResult`）、§6.7、§7.1–§7.2、§8.3。

**约束**：

- 删除 `02-node.css:116-119` 的 `top: 36px` 硬编码；端口/手柄用 `top: 50%` + `translateY(-50%)` 或 `inset`。
- 四边手柄位置：left/right 垂直居中，top/bottom 水平居中；角色 `left/top=in`、`right/bottom=out` 用 `data-role` 暴露。
- 节点透明类与 hover 恢复写在 `02-node.css`；边加深写在 `01-canvas.css`。
- 页面把 `onConnect` 换成 `onLinkResult`；`ok` 走原 mutation，失败按 §6.7 文案提示。
- 保留 `onConnect` 兼容路径，直到 B 批合入后再删。

**验收**：

```bash
cd frontend
npx tsc --noEmit
npx vitest run src/pages/plan
```

手工：四边手柄位置随卡片高度变化；展开卡端口不悬空；透明/恢复；`/runs/:id` 无手柄、无连线入口。

### 8.4 合入顺序

A → B → C。B 依赖 A 的 `routeEdges`；C 依赖 B 的 `onLinkResult`。A 合入后 `edges.ts` 兼容层保证 B 未合入时画布仍能跑（旧交互 + 新引擎），可单独回滚 B/C。

---

## 9. 验收清单（总）

| # | 检查 | 命令/看什么 |
|---|---|---|
| 1 | 类型 | `cd frontend && npx tsc --noEmit` |
| 2 | A 单测 | `npx vitest run src/ui/mac/graph/canvas/edges.spec.ts` |
| 3 | B 单测 | `npx vitest run src/ui/mac/graph/canvas/use-interactions.spec.ts` |
| 4 | 全量前端 | `npx vitest run` |
| 5 | 结构 | `python tools/structure_audit.py --strict` |
| 6 | 旧常量 | `rg "LANE_INSET|LANE_STEP|LANE_MIN|BACK_OFFSET|BACK_LANE_GAP|STACK_STEP|BACK_GUTTER|LANE_CLEAR" frontend/src` 无输出 |
| 7 | 只读复用 | 打开 `/runs/:id`，无报错、无手柄、边正常 |
| 8 | 拖拽 | 60 节点/90 边，拖节点无长帧；`window.__pcPerf.routing.reused/total ≥ 0.8` |
| 9 | 连接 | 四边、整框、Shift、out→in、in→out、self/duplicate/reverse/readonly 提示 |
| 10 | 清理 | pointerup/cancel/Esc/右键/移出画布后无残留预览线 |
| 11 | 透明 | 拖线扫过节点半透明；源节点不透明；静态 crossed 节点变淡；hover 恢复 |
| 12 | 有价穿越 | 两节点之间卡一个节点、绕行足够远时，线穿过它且该卡 `.is-traversed`；`routing={{ crossNodeCost: 0 }}` 时绕开且不变淡 |

---

## 10. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| A* 在密集布局下仍慢 | 拖拽掉帧 | 增量复用优先；`maxPortPairs=8`；早停剪枝；性能测试守 6ms |
| 实际卡片高度测量不稳 | 线穿展开卡 | `sizes` 首帧回退固定值；ResizeObserver 更新后 `dirty` 含尺寸变化；测试覆盖展开卡 |
| 泳道归位把线推进障碍 | 视觉错线 | 归位后逐条校验，失败整条回退；`crossed` 兜底 |
| `crossNodeCost` 太低 | 线大量穿卡、看着乱 | 默认 260；测试用「远绕行/近绕行」两例锁住阈值；C 批可只改 `routing` prop 调参 |
| `crossNodeCost` 设 0 或太高 | `.is-traversed` 永远不出现，需求⑤不可见 | 默认值走 260；验收清单第 12 项必须看到静态半透明节点 |
| 透明签名破坏 memo | 全卡重渲染 | 只传字符串；`overlay` 排序拼接；React Profiler 抽查 |
| 6ms 断言在 CI 抖动 | 误报 | Node 环境取中位数；jsdom 只测调用次数；超时单独记录为欠账 |
| 端口/手柄可发现性差 | 用户找不到四边 | hover 显示、光标变化、`showLinkHints` 默认开；C 批做视觉验收 |
| B/C 未合入时旧交互不认新引擎 | 中间态异常 | A 的兼容层保持旧导出；按 A→B→C 合入，每批独立可回滚 |

回滚：

- 单批回滚：`git revert` 该批文件集合；不改后端、不改数据，无迁移。
- A 回滚：恢复旧 `edges.ts` + 删 `route/**`；B/C 若已合入需一起回滚（依赖 `routeEdges`）。
- B 回滚：`plan-canvas`/`edge-layer`/`use-interactions`/`node-card` 回到旧版；A 的兼容层仍可供旧 `edge-layer` 调用。
- C 回滚：CSS 与页面回调回旧版；B 的 `onLinkResult` 仍在，只是页面继续用 `onConnect`。
- 任何一批回滚后跑 §9 的 1–3 与 7–8，确认只读画布与拖拽未退化。

---

## 附录 A：旧常量 → 新机制

| 旧常量（`edges.ts`） | 旧值 | 新机制 |
|---|---:|---|
| `LANE_INSET` | 16 | 走廊居中 + `laneMinGap/laneMaxGap` |
| `LANE_STEP` | 14 | `clamp(空隙/(n+1), 8, 18)` |
| `LANE_MIN` | 5 | `laneMinGap = 8` |
| `BACK_OFFSET` | 34 | 方向惩罚 + A* 绕行 + `selfLoopGap`（自环） |
| `BACK_LANE_GAP` | 14 | `laneMinGap = 8` + 走廊分组 |
| `STACK_STEP` | 13 | 动态泳道槽位 |
| `BACK_GUTTER` | 14 | `laneMinGap = 8` |
| `LANE_CLEAR` | 6 | 删除；由 `edgeGap` 统一约束 |
| `NODE_W/NODE_H`（`boxOf`） | 176/72 | 实测尺寸，首帧回退 |
| `isForwardBox` 的 `+20` | 20 | 方向合理性惩罚，不再分「正向/回退」两套几何 |
| `previewPath` 的 `+24/+28` | 24/28 | `portStub=12` + 指针坐标 |

## 附录 B：术语

- **走廊**：两个膨胀矩形之间的自由矩形区域；泳道在走廊内分配。
- **端口对**：`(from side, to side)` + 两个 offset；评分后选出。
- **stub**：端口沿外法线伸到膨胀框外的短段，允许穿过本节点自己的膨胀框。
- **dirty**：本帧位置或尺寸发生变化的节点集合，用于增量复用。
- **有价穿越**：`crossNodeCost > 0` 时，L/Z 直连候选按 `crossed.length * crossNodeCost` 计价，比严格 A* 路径便宜就选它；结果写 `crossed`。
- **兜底**：所有端口对失败时的最后一条路径，允许穿过节点并填 `crossed`；与有价穿越是两条不同路径。

---

## 12. 变更记录 · 2026-12-05：端口收窄到左右（lead 执行，用户口径）

> 本节与 §3.2/§3.3/§6/§8 里「四边端口」的条文冲突时，**以本节为准**；其余算法（评分、A*、泳道、有价穿越、增量复用、半透明）一律未改。

### 12.1 新口径

1. **上下两条边彻底退出连线系统**：既不能起线，也不能落线。端口枚举只剩左右，端口对从 16 组降到 4 组（`route/geometry.ts` 的 `LINK_SIDES = ["right", "left"]`，`route/ports.ts` 只按它做双重循环）。
2. **上下不再有任何圆点**：`.pc-handle` / `.pc-port` / `[data-frame]` 每张卡只剩左右各一个，上下原有的 7px 起线带一并删除。DOM 实测（14 节点 `/plans/c32e2dea5649`）：`handles=28 ports=28 frames=28`，`[data-port=top] / [data-handle=top] / [data-frame=top]` 与 `bottom` 三组选择器**全部为 0**。
3. **hover 只亮两颗**：`.pc-handle` 透明度 0 → 0.85，且只有当前卡片的那两颗被点亮（实测 `visibleHandles=2`）。
4. **自环**改为 right 出、right 回：`xOut = p0.x + normal(right) * portStub`，两个 offset 取 `portMin / portMax`，`simplify` 后 4 点 3 折，共用一段竖直走廊（原先走 right→top）。
5. **落线/落点的边判定**：`canvas/interaction-geometry.ts` 的 `nearestSideOf` 只在左右两条边里取距离最小者，平手取 `right`；因此「拖到卡片上沿正中间」也只会落到 left/right。

### 12.2 交互实测（真浏览器 + 真鼠标，`_diag/plan-ports2.json`、`plan-ports3.json`）

| 场景 | 结果 |
| --- | --- |
| 悬停卡片 | 只有左右两颗圆点，`opacity 0.85` |
| 从左端口按下并拖到空白处 | 拖拽中 `temp=1 / linking=1 / sources=1`；松手在空白 → `temp=0`，边数仍 21（**没有**凭空生成边） |
| 在卡片上沿（旧顶端口/旧起线带所在处）按下 | 全程 `temp=0 / linking=0 / sources=0`，边数不变 → 上下确实无法起线 |
| 静态穿越态 | `traversed=2`（被线穿过的卡片变淡），路由耗时 0.1–0.6ms，21 条边全部复用上一帧 |

### 12.3 新增/改写的断言

- `route/ports.spec.ts`：端口对只有 4 组，`side` 只出现 `left/right`；`maxPortPairs` 用例 4 → 2。
- `canvas/edges.spec.ts`：自环改为 `ports.to === "right"`、`fromOffset !== toOffset`、`points.length >= 4`；`避障与有价穿越` 三例＝「留得出走廊就必须绕（crossed 为空）」/「crossingCost 阈值上下两侧」/「整堵墙封死走廊时必须穿过去并如实标 crossed」。
- `canvas/use-interactions.spec.ts`：手柄 4 → 2、`.pc-port` 2、`[data-frame]` 2，并断言 `top/bottom` 的 handle/port/frame 全部为 null。

### 12.4 一个已知几何事实（不是 bug）

A* 的可见性图只在「两端 stub 的包围盒外扩 42px」这片局部区域里建图。当一张卡**竖着把这片区域整条封死**（例：`wall` 高 168，膨胀后覆盖 `y ∈ [-32, 92]`，而带内可用行只有 -6/36/78）时，带内没有任何走廊，A* 必然返回 null，于是走兜底直线——这条直线会穿过卡片，并由 `crossed` 如实标出（`edges.spec.ts` 第三个用例把这条行为固定下来了）。这正好是用户要的：**宁可让线穿过去、卡片变半透明，也不要把线顶开或不画**。

### 12.5 想回到四边（不推荐）

`LINK_SIDES` 加回 `top/bottom`、`node-card.tsx` 的 `SIDES` / `HANDLE_STYLE` / `PORT_STYLE` / `FRAME_STYLE` 补齐上下、`02-node.css` 恢复三段上下的选择器即可；引擎侧无需改评分函数（`PortSide` 联合类型与 `offsetOf` 仍支持四边）。
