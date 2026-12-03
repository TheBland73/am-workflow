状态：现行 ｜ 校准基线：`99269bc`

# 单任务工作流（一个对话做完一件事）

这份文档解决一个问题：**新开一个对话，只有一页工单，怎么保证它做完的就是要的那件事，而且不用人来逐行验。**

答案不是"让它先熟悉项目"，是**给它足够的上下文、明确的边界、机器可验的终点**。下面这套协议，就是这三样东西的模板。

## 1. 什么时候用这套

- 任务已经拆到"一个 PR 能装下"（≤ 6 个文件、≤ 1 个对外契约变化）。
- 任务在 `docs/refactor/backlog/` 里有对应文档（那 13 份就是标准工单）。
- 你要么自己开新对话执行，要么把它交给子代理/同事。

不适用：跨模块的探索性改造、还没想清"做完是什么样"的需求。那类先写工单，别开工。

## 2. 一轮对话的六个动作

| # | 动作 | 产物 |
|---|---|---|
| 1 | 贴开场块（见 §3） | 对话开始 |
| 2 | 核对基线 sha，不一致就停 | 一句确认 |
| 3 | 按工单「怎么做」改，一次只动一件事 | 代码 + 用例 |
| 4 | 跑工单「验收」全表 | 输出数字 |
| 5 | 按收尾清单自检（§5） | 全绿或明确列出没绿的项 |
| 6 | 交付：一个 commit + 一份回报 | 分支上待审 |

## 3. 开场块（整段复制，改三处）

```text
任务：<编号> <标题>
基线：main @ <短 sha>（先跑 git log -1 --oneline 确认；不一致就停下来问我）
读：docs/refactor/backlog/<编号>-<slug>.md，以及该文档「开工前必读」列出的文件
边界：只改「怎么做」涉及的文件；要读别的文件先说明理由（一行即可）
验收：按该文档「验收」逐条跑，把命令与输出贴给我
交付：一个 commit，不 push、不开 PR；回报改了哪些文件、行号、测试数、守卫输出
```

三处要改：`<编号> <标题>`、`<短 sha>`、必要时补一句"这次只要 X，不要顺手做 Y"。

这段的价值在于**把"读什么"限定死了**。不限定的对话会去读 `docs/architecture/` 全篇、再翻三个 handler，然后开始按自己的理解重构——那不是能力问题，是缺边界。

## 4. 到处都会用到的命令（抄这张表就够）

### 后端（在 `backend\` 下跑）

```powershell
python -m pytest -q                     # 全量；一轮约 5~6 分钟，只在收尾跑一次
python -m pytest tests/<某文件> -q      # 改一点跑一点，别每次都全量
python -m ruff check app tests           # 期望 All checks passed
python ..\tools\test_count_guard.py      # 用例数不低于基线；--update 抬高基线
python ..\tools\test_count_guard.py --update
```

### 仓库根（守卫，全部用仓库根的 `.venv\Scripts\python.exe`）

```powershell
.\.venv\Scripts\python.exe tools\structure_audit.py --strict    # 期望 0 失败 / 1 警告（PlanPage 例外）
.\.venv\Scripts\python.exe tools\docs_check.py --strict          # 期望 0 问题
.\.venv\Scripts\python.exe tools\openapi_snapshot.py --check     # 期望 112 个 path 一致
.\.venv\Scripts\python.exe tools\import_direction_guard.py --strict  # 期望 0 失败 / 2 通过
.\.venv\Scripts\python.exe tools\css_prefix_guard.py --strict    # 只在动前端样式时跑
.\.venv\Scripts\python.exe tools\doc_drift.py --limit 20         # 只报告，不阻断
```

### 前端（在 `frontend\` 下跑）

```powershell
npm run typecheck     # 期望 exit 0
npm run test          # 期望 N passed（当前 90 例）
npm run build         # 期望通过，并比对 CSS 产物
```

动过样式/JSX 时，**必须**比对构建产物：`frontend/dist/assets/index-*.css` 应是 `194631` 字节、SHA256 以 `A6598F2A` 开头。CSS 顺序是产物契约，字节变了就说明全局样式顺序被改动了，要立刻查。

### 契约与 harness（在仓库根）

```powershell
.\.venv\Scripts\python.exe -m ruff check packages\py
.\.venv\Scripts\python.exe -m mypy packages\py
.\.venv\Scripts\python.exe -m pytest packages\py\harness\tests -q
lint-imports
```

## 5. 收尾清单（逐条打勾，缺一条就不算完）

- [ ] 工单「验收」每条都跑过，输出贴在回报里（不是"应该没问题"）
- [ ] `specs/test-baseline.txt` 与实际用例数一致（`test_count_guard.py --update`）
- [ ] 文档里被改动的 `路径:行号` 已同步（`docs_check --strict` 会说）
- [ ] 如果做了取舍（选 A 不选 B），写进工单的「不做」或一份 ADR
- [ ] 工作树干净（`git status --porcelain` 只剩该提交的内容）
- [ ] 分支名与工单编号对得上（`feat/w4g-…`、`chore/q01-…`）
- [ ] **没 push、没开 PR**（除非这次的活就是"发 PR"）

最后一条是纪律不是形式：push 与合并是**有代价的动作**（要等 CI、要同步 main、要清理分支），集中到一处做才不会互相踩。

## 6. 交接：让下一个对话接得住

做完三件事，下一个对话才不需要重新理解世界：

1. **工单首行的校准基线**改成合并后的新 sha（或由 `docs/refactor/backlog/README.md` 的"当前基线"统一记录）。
2. **改过的行号**同步到文档（守卫会逼你做，别绕过）。
3. **决定记进文书**：为什么删掉某个 op、为什么选补偿扫描而不是同连接写——写进该工单的「不做」或 ADR。下一个对话不会继承你的记忆，只会继承你写的文件。

## 7. 常见的四种跑偏，以及怎么一句话纠正

| 现象 | 说明什么 | 怎么回 |
|---|---|---|
| 改了 8 个文件、工单只提到 3 个 | 边界没写死 | "只保留与工单相关的改动，其余回滚" |
| 说"顺手修了一个小问题" | 混了第二件事 | "把它拆成另一张票，这次回滚" |
| 报告里只有"测试通过"没有数字 | 没收尾清单 | "把工单「验收」六条命令的输出贴出来" |
| 改了代码没改文档 | 守卫没跑 | "跑 `docs_check --strict`，红哪修哪" |

## 8. 一页速查

```text
开场：任务 + 基线 sha + 只读这些文件 + 验收命令 + 不 push
干活：一次一件事，先改后测，小步跑单文件测试
收尾：工单验收全表 → 基线/文档同步 → 干净工作树 → 一个 commit
交接：新 sha 写回工单；决定写进「不做」或 ADR
```

核心判断只有一条：**如果这次改动的中间状态是"能跑但答案错"的，就不要拆成两个对话；如果是"能跑且答案对、只是少个功能"，才拆。**
