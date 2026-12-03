状态：已完成 ｜ 校准基线：`3002ef3`

# Q-02 前端覆盖率阈值未开

## 现在卡在哪

前端已经有测试，但没有闸门：

- `frontend/vitest.config.ts` 里**没有 `coverage` 段**（`grep -n "coverage|thresholds"` 零命中）；
- `frontend/package.json` 的 scripts 只有 `test` / `test:watch`，没有 `test:coverage`；
- 当前规模：10 个 spec 文件、90 个用例，覆盖的是纯函数（`pages/run/format.ts`、`ui/mac/graph/canvas/layout.ts`、`pages/group/shared.ts`）与可注入的展示组件。

后果：新增页面组件可以完全不写测试而 CI 全绿，前端测试会随人员流动慢慢荒废。

## 为什么非做不可

后端已经有 `test_count_guard` 守着"用例数不减"，前端没有对应物。长期看，"有没有测"这件事在前端只能靠自觉。

## 怎么做

1. 加 `@vitest/coverage-v8` 与 `frontend/vitest.config.ts` 的 `coverage: { provider: "v8", include: ["src/**/*.{ts,tsx}"], exclude: ["src/api/types/**", "src/test/**"], thresholds: { lines: <当前值>, ... } }`。
2. **阈值不拍脑袋**：先跑一次 `npm run test:coverage` 拿到真实数字，把 `lines`/`functions` 设成"当前值 − 2"作为起点，只许往上抬。
3. `frontend/package.json` 加 `"test:coverage": "vitest run --coverage"`；CI 的 `web` job 用 `npm run test:coverage` 替换 `npm test`。

## 验收

- `cd frontend; npm run test:coverage` 在本地产出报告且达标（exit 0）。
- 故意删掉一个 spec 文件后该命令 exit 非 0（阈值真的生效）。
- `npm run typecheck`、`npm run build` 仍通过；CSS 产物字节数与 SHA256 不变（`index-DyA0qFR_.css` / 194631 B）。

## 不做

- 不追求高阈值。前端大量是 JSX 装配，覆盖率天然上不去；先到"能防倒退"即可。
- 不给 `frontend/src/pages/PlanPage.tsx` 设文件级阈值（它 999 行，是结构性豁免）。

## 风险

`coverage-v8` 对 TSX 的行映射会有假低（未被渲染的分支算未覆盖）。若首跑数字低得离谱，先检查 `exclude` 是否漏掉了 `src/api/types/**`（那里全是类型声明，执行不到）。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `frontend/vitest.config.ts`
  - `frontend/package.json`
  - `.github/workflows/ci.yml`（`web` job）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不追求高阈值（目标只是能防倒退）
- 不给 `frontend/src/pages/PlanPage.tsx` 设文件级阈值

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
| `cd frontend; npm run test:coverage` | 达标（exit 0） |

回报里要写：首跑的覆盖率真实数字、阈值定成了多少、删一个 spec 后是否真的红。
