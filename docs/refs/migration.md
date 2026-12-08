# 变更与迁移

状态：现行 ｜ 校准基线：`8d6334e`

触发条件：改契约、改表结构、动 `specs/`。这里只写「必须同时改什么」和「漏改哪个门会红」。

## 1. 三件套同改

代码、测试、文档在同一个 PR 里改完。改行为不加回归用例，等于把验证责任推给下一个人；
改契约不更新文档，`docs_check.py` 会在下一次引用漂移时红。

**后果**：review 以「三件套不全」打回；CI 的 `guards` / `docs` job 至少一个红。

## 2. 契约面四处同改

| 新契约 | 必须同时改 | 漏改的后果 |
| --- | --- | --- |
| 配置项 | `backend/app/config.py:20~Settings` + `docs/guides/01-本地开发与运维.md` 的变量表 | 本地能跑、换机器起不来 |
| 事件 | `backend/app/engine/events.py:96~emit` 的发出点 + 前端 `api/types` 与 reducer + 测试 + 文档 | SSE 帧被前端忽略，或类型编译红 |
| 节点类型 | `backend/app/engine/node_types/registry.py:1` 的注册校验 + 模板 + 前端图标/文案 + 测试 | 模板选不到类型，或执行器白名单拒绝 |
| 路由 | `backend/app/main.py:87~include_router` + 前端 `api/client` + `specs/openapi.json` | `openapi_snapshot.py --check` 红；前端 404 |

**后果**：四处任缺一处，`contracts` 或 `guards` job 红；最坏是路由存在但前端永远调不到。

## 3. 数据库迁移顺序

SQLite 没有 Alembic，启动时 `Base.metadata.create_all` 补表，
`backend/app/db/base.py:107~_ensure_columns` 用 `ALTER TABLE ... ADD COLUMN` 幂等补列
（`backend/app/db/base.py:195`）。

顺序固定：**先加可空列 → 业务代码兜底 NULL → 再收紧约束**。不要在原地改列名、改主键或
DROP 有数据的表；主键变更只能整表重建，并且要先确认旧数据已归档。

**后果**：老库启动即失败，或新列在旧行上是 NULL 而读取处没兜底，运行期才炸。

## 4. 阈值只升不降

- `specs/test-baseline.txt:1` 只存用例总数，只许升；`tools/test_count_guard.py` 比对。
- `specs/structure-exceptions.txt:1` 是结构例外的显式清单，不加新行；续期必须重写理由和复核日期。
- `pyproject.toml` 与 `backend/ruff.toml` 的阈值不放宽。

**后果**：`guards` job 红；用删测试或放宽阈值换绿，review 直接拒绝。

## 5. 例外续期写法

`specs/structure-exceptions.txt` 一行一条：`路径 | 上限行数 | 理由 | 复核日期`。上限只许往下调；
日期到期后结构审计报 FAIL，不是 WARN。续期要重写「为什么还需要」，不能只改日期。

**后果**：过期例外会让 `structure_audit.py --strict` 红，且无法用沉默续期绕过。

## 6. 规格快照

`specs/openapi.json` 由 `tools/openapi_snapshot.py:5` 生成，CI 只跑 `--check`。改路由后先在
backend 下重新导出快照，再提交；不要手改 JSON。

**后果**：`contracts` job 红；手改快照会让前端类型生成与后端真实契约分叉。
