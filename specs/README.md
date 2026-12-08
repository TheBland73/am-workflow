# specs/ —— 机器可读的对外契约

状态：现行 ｜ 校准基线：`8d6334e`

放**源**，不放生成物。这里的东西被代码消费、被 CI 比对。目录树只列**已经存在**的条目：
还没建成的契约目录不在这里预告，建成时在同一个 PR 里补进来（规则见 `docs/README.md:78`）。

```
specs/
├─ openapi.json               FastAPI 导出的接口快照（tools/openapi_snapshot.py --write 生成，--check 比对）
├─ test-baseline.txt          pytest 用例数基线（只升不降，tools/test_count_guard.py:5）
├─ structure-exceptions.txt   结构审计已知例外（只减不增，tools/structure_audit.py:150~load_exceptions）
└─ fixtures/
   └─ doc-drift/              文档漂移检测用例：consistent、db-extra、renamed 三个输入目录
```

**fixtures 命名**：`fixtures/<工具名>/<用例名>/`。用例目录只放输入；同一个工具的所有用例共享
一份 `fixtures/<工具名>/expected.json`，内容是工具 `--json` 实跑输出裁剪后的结果，不许手写期望值。
`fixtures/doc-drift/` 是目前唯一的实例：三个用例目录（`consistent`、`db-extra`、`renamed`）
各放 `db.json` 与 `task.md`，期望值在上一级的 `expected.json`，由
`backend/tests/test_doc_drift.py:183` 读取比对。改判定逻辑时先改期望文件，再让测试从红变绿。

**规则**：

- `openapi.json` 是生成物，不得手改。改路由或请求/响应模型后运行
  `tools/openapi_snapshot.py --write` 并提交；`--check` 不一致即失败，
  两个用法都写在 `tools/openapi_snapshot.py:5` 的模块说明里。
- `test-baseline.txt` 只存一个整数，只升不降。新增回归用例后运行
  `tools/test_count_guard.py --update` 抬高基线；只有删测才允许下调，且同 PR 写理由。
- `structure-exceptions.txt` 每行四字段 `路径 | 上限行数 | 理由 | 复核日期`；不加新行，
  续期必须重写理由，上限只许下调。当前唯一一条是 `frontend/src/pages/PlanPage.tsx:999`：
  实测 999 行、上限 999，零松弛；再拆一档之前不得调高，也不得用它为新逻辑放行。
- 版本与兼容性：接口快照与契约目录带版本号或校准点；破坏性变更升版本或换新文件，
  不原地改。`specs/` 下的文件改动必须在 PR 描述里说明兼容性影响。
