状态：待办 ｜ 校准基线：`99269bc`

# W4-02 补 `SetWave` / `SetAssignee` 两个 op

## 现在卡在哪

`backend/app/engine/doc_store.py` 的 op 集只有八个：`AddTask` / `DeleteTask` / `RenameTask` / `SetAcceptance` / `AddDep` / `RemoveDep` / `MoveTask` / `SetStatus`（`SetStatus` 在 `:314`）。

缺两个：

- **`SetWave`** —— 只有 `AddTask` 能写 `wave`，且只在建行那一瞬；`_rewave` 之后每次重算波次都只能改库，文档永远停在建行时的值。
- **`SetAssignee`** —— `AddTask` 硬编码 `assignee: dev`，非 dev 角色只能留在库行。

后果：文档"说不了"波次与指派，读侧只能回落库（`task_rows` 的合并规则），于是 `W4-04` 删不掉复制。

## 为什么非做不可

这是 `W4-04` 的 3 号前置。没有这两个 op，`Wave`/`Assignee` 两列永远是"库说、文档不说"，删复制就必然丢信息。

## 怎么做

1. 照 `SetStatus`（`backend/app/engine/doc_store.py:314`）的写法加两个 op，走 `DocOp` 的 `validate` / `apply` / `inverse` 三方法，落笔时只改目标字段值，行内其它字段、空白、换行一律不动（CRLF 进 CRLF 出）。
2. `validate` 拦三种：index 越界、`wave` 非正整数、`assignee` 空串。
3. `AddTask` 扩两个关键字参数 `assignee="dev"`、`wave=0`（默认值保住现有调用方），签名向后兼容。
4. `doc_store.py` 有 600 行硬上限（`tools/structure_audit.py` 的 `max_file_lines`）。加完若超线，把行拼装下沉到 `backend/app/engine/doc_lines.py`（那里已经是行模型），不要新开第三个文件。

## 验收

- 新增 `backend/tests/test_doc_ops_wave.py`：①`apply` 后 `inverse` 还原逐字节相同；②只改目标字段（其余列与空白比对相等）；③越界/`wave=0`/空 assignee 报 `DocPatchError`；④`AddTask(assignee="qa", wave=3)` 渲染出的行能被 `parse_tasks` 读回同一组值。
- `cd backend; pytest -q` 通过；`structure_audit --strict` 仍 0 失败且 `doc_store.py` ≤ 600 行。

## 不做

- 不做 `SetDeps`（整体重写依赖）——`AddDep`/`RemoveDep` 已能表达，再开一个只会让逆操作变复杂。
- 不让 op 支持批量（一次 patch 多条）——现有的 `apply_all` 已经够。

## 风险

`AddTask` 加参数会改变现有 12 处调用点的语义边界。改完把 `backend/tests/test_doc_store.py` 里 `AddTask` 相关用例全跑一遍，尤其是那条"`index == 任务数` 时接在最后一条任务行之后"的边界。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `backend/app/engine/doc_store.py`
  - `backend/app/engine/doc_lines.py`
  - `backend/app/engine/doc_render.py`
  - `backend/tests/test_doc_ops_wave.py`（新建）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不加 `SetDeps`，也不加批量 op
- `doc_store.py` 不许超过 600 行（`structure_audit` 会红）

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
| `cd backend; python -m pytest tests/test_doc_store.py tests/test_doc_ops_wave.py -q` | 全绿 |
| `python tools/structure_audit.py --strict` | 0 失败，且 `doc_store.py` ≤ 600 行 |

回报里要写：两个新 op 的行号、`doc_store.py` 最终行数。
