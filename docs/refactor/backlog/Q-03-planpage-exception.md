状态：已完成 ｜ 校准基线：`be8b1fa`

# Q-03 `PlanPage.tsx` 999 行豁免到期

## 现在卡在哪

`frontend/src/pages/PlanPage.tsx` 实测 **999 行**（`[System.IO.File]::ReadAllLines` 口径），靠例外表豁免：

- `specs/structure-exceptions.txt` 最后一行：`frontend/src/pages/PlanPage.tsx | 999 | 剩余体量是装配 JSX + 30 多个 query/mutation/state 的挂接… | 2027-03-01`
- `tools/structure_audit.py` 对命中例外的文件报 `WARN` 而不是 `FAIL`，所以它现在是"1 警告"里的那一条。

到期后 `exception-expired` 会让 structure job 直接红。

## 为什么非做不可

三个理由：①例外是债，不是免费额度；②它现在是全仓唯一一个超限文件，卡着"0 失败 / 0 警告"那一步；③它挡着 W1 的收尾验收（"单文件 < 600"）。

## 现在剩下什么

页面里已经搬走了：派生的纯计算（`pages/plan/derive.ts`）、区块 JSX（`pages/plan/*.tsx`）、五个抽屉（`pages/plan/sheets.tsx`）、事件编排（`pages/plan/use-plan-handlers.ts`）、mutation（`use-plan-mutations.ts`）、查询键与刷新链（`query-keys.ts` / `use-plan-queries.ts`）。

剩下的 999 行主要是：

1. **15 个 `useQuery` 的挂接**（每个 2–4 行声明 + 参数）；
2. **30 多个 `useState`** 的声明与相互派生；
3. 页面骨架 JSX（tab 容器 + 主要布局）。

## 怎么做

两条路，选一：

- **路线 A（聚合并发查询）**：把 15 个 `useQuery` 收成 `pages/plan/use-plan-bundle.ts` 里的 2–3 个聚合查询。代价是取数粒度变粗（切 tab 会整块重取），需要先把"哪些查询真正互相独立"划清，并补前端用例锁住"切 tab 不重复请求"。
- **路线 B（继续外提骨架）**：把 tab 容器的三段 JSX 与状态派生继续外提。收益线性、风险低，但要动 `selectedUid`/`draft`/`sheet`/`note`/`undoStack` 这些必须留父层单实例的状态——每提一段都要重跑一次 `vitest` 与 CSS 产物比对。

推荐顺序：先 B 再 A。B 的每一步都能独立验收，A 需要一次较大的重构窗口。

## 验收

- 每刀：`npm run typecheck` exit 0 → `npm run build` 通过且 CSS 产物 `index-DyA0qFR_.css` / **194631 B** / 硬编码的 SHA256 不变（前端的等价性硬判据）→ `npm run test` 全绿 → `python tools/structure_audit.py --strict` 的 WARN 行数下降。
- 达标后：把 `specs/structure-exceptions.txt` 的这一行删掉，`structure_audit --strict` 变成 **0 失败 / 0 警告**。

## 不做

- 不为迁就 600 行去拆 `ui/mac/` 的设计系统组件（那是另一条线，且已达标）。
- 不用 `React.lazy` 分包来"减少行数"——行数是文件体积指标，分包解决的是加载，不是可读性。

## 风险

`useState` 里有几个是"跨 tab 共享的选中态"。外提时若被放进子组件，会出现"切 tab 后选中丢失"——这类 bug 前端没有自动化能抓（没有 e2e），只能靠人工走查。每刀提交前手点一遍：选中节点 → 切 tab → 回来。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `frontend/src/pages/PlanPage.tsx`
  - `frontend/src/pages/plan/`（新增的 hook / 区块）
  - `specs/structure-exceptions.txt`（达标后删掉那一行）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不用 `React.lazy` 分包来凑行数
- 不动 `frontend/src/ui/mac/` 的设计系统组件
- `selectedUid`/`draft`/`sheet`/`note`/`undoStack` 必须留在父层单实例

### 禁止

- 不通读项目、不重排无关代码、不"顺手修一个小问题"
- 不 push、不开 PR、不合并（交付到本地分支即可）
- 不改 `specs/openapi.json`（除非本题就是改对外契约）

### 交付时允许改的两处

这两处不受「只改开工前必读列出的文件」限制，收尾时必须一起改：

1. `specs/test-baseline.txt` —— 跑 `python tools/test_count_guard.py --update` 把数字抬到当前真实值（只增不减）。
2. **本工单文件自己的首行状态** —— 把 `状态：待办 ｜ 校准基线：<旧 sha>` 改成 `状态：已完成 ｜ 校准基线：<本轮合并后的短 sha>`。

改完这两处，再跑一次 `python tools/docs_check.py --strict`，确认 0 问题。

### 验收

| 命令 | 期望 |
|---|---|
| `cd frontend; npm run typecheck` | exit 0 |
| `cd frontend; npm run test` | 全绿（当前 90 例，只增不减） |
| `cd frontend; npm run build` | 通过；CSS 产物 194631 字节、SHA256 以 `A6598F2A` 开头 |
| `python tools/css_prefix_guard.py --strict` | 0 失败（动过样式才要跑） |
| `python tools/structure_audit.py --strict` | WARN 从 1 降到 0（删掉例外行后） |

每刀都要手点一次：选中节点 → 切 tab → 回来，确认选中不丢。
