状态：现行 ｜ 校准基线：e54055f

# 给 agent 的开工简报（AGENT-BRIEF）

> 用法：**一次会话 = 一个批次**，开场只贴「§1 通用简报 + §4 的该批次那一行 + 该批次在分册里的段落行号」。
> 不要把五份方案整篇倒给 agent——它会在六个热点文件上自作主张跨维度改（见 §3）。

## 1. 通用简报（每次原样粘贴）

```
你是本仓（Windows 本地单人工具）的工程师。本次只做我指定批次，只改我列出的文件。

仓库事实（先认下来，不要重新探索）：
- 后端 FastAPI + 单进程单 SQLite（data/am.db），只听 127.0.0.1，不加 --workers，不换 Postgres。
- 写库唯一入口 `with session_scope() as s:`，块内不 await；状态迁移用条件 UPDATE，paused 优先。
- Run 七态 / Plan 九态封闭，不得新增状态；回滚/降级用事件与 epoch 表达。
- 前端只经 `frontend/src/api/client/*`，SSE 只走 `streams.ts`。

硬约束（违反即回滚本次改动）：
1. 不放宽任何阈值：`specs/test-baseline.txt` 只升不降，`specs/structure-exceptions.txt` 不加新行，
   `pyproject.toml` 与 `backend/ruff.toml` 不动。
2. 不新增顶层目录（现 8 个，上限 9）。
3. 不 commit、不 push、不 checkout -- .、不全局格式化、不顺手重构清单外文件。
4. 每个新行为都带默认关/`shadow` 的开关；关掉后 `e2e_demo.py --auto --demo-reject` 仍要跑完一轮。
5. 代码注释用中文、标识符英文；不写"TODO 以后补"。

工作方式（照做，不要省）：
- 先 grep 定位，再 read；只读你要改的文件与它的一跳依赖，不要通读全仓。
- 动手前先输出三行：①要改的文件清单 ②每个文件改什么 ③验收命令。等我确认。
- 改完自己跑验收命令，把原始输出贴出来；失败就先修，不要改断言。
- 收尾输出：`git diff --stat`、每条验收命令 + 退出码、未做项与原因。

验收命令（按批次取舍，全在仓库根或 backend 下执行）：
  cd backend; ..\.venv\Scripts\python.exe -m ruff check app tests
  cd backend; ..\.venv\Scripts\python.exe -m pytest -q
  .\.venv\Scripts\python.exe tools\structure_audit.py --strict
  .\.venv\Scripts\python.exe tools\docs_check.py --strict
  .\.venv\Scripts\python.exe tools\test_count_guard.py
  .\.venv\Scripts\python.exe tools\openapi_snapshot.py --check
  .\.venv\Scripts\lint-imports.exe
```

## 2. 会话切分：20 个批次，不是一个文档一个

| # | 批次 | 内容（分册任务号） | 独占文件 | 前置 | 工时 |
| --- | --- | --- | --- | --- | --- |
| S1 | 守卫地基 | 05 N0–N2 | `tools/structure_audit.py`、`docs/refs/naming.md` | — | 0.7d |
| S2 | 守卫反例测试 | 05 N3 + 01 D5（合并） | `backend/tests/test_guard_*.py` | S1 | 1.0d |
| S3 | 改名批 A/B | 05 N4+N5（api 4 个 + engine 顶层 2 个） | 对应 `common.py` 与其 import 点 | S1 | 0.5d |
| S4 | 改名批 C/D/E | 05 N6+N7+N8（含 2 处拆分） | 同上 | S3 | 0.6d |
| S5 | 分支与术语 | 05 N9+N10 | `.githooks/`、`tools/branch_name_check.py` | S1 | 0.4d |
| S6 | 注入面冻结 | 01 D1（AGENTS 173→80 + CONSTRAINTS/CONTEXT/footguns） | `AGENTS.md`、`docs/{CONSTRAINTS,CONTEXT}.md` | S1 | 1.5d |
| S7 | 校验扩面 | 01 D2+D3+D4 | `tools/docs_check.py`、`docs/refs/*.md` | S1、S6 | 3.5d |
| S8 | 索引与约定 | 01 D10+D7 | `docs/README.md`、`tools/convention_check.py` | S7 | 3.0d |
| S9 | 声明对齐与 ADR | 01 D9 + 04 A9+A11（合并） | `specs/README.md`、`docs/adr/0007-0015` | S6 | 6.5d |
| S10 | 证据管道 | 04 A1+A2+A3 | `evidence/`、`tools/evidence_{record,check}.py` | S6 | 4.0d |
| S11 | 首批证据与 AC 契约 | 04 A4+A5+A6 + 02 C4（合并） | `evidence/2026-*`、`specs/acceptance/` | S10 | 4.5d |
| S12 | 规格快照与变更包 | 04 A7+A8+A10+A12+A13 | `specs/{events,workflows,benchmarks,fixtures}/`、`docs/changes/` | S10、S11 | 9.0d |
| S13 | 门与判分 | 02 C1+C2+C3+C5 | `db/models/runs.py`、`engine/gate_*.py`、`engine/verification/` | S11 | 13.0d |
| S14 | 回滚与重试 | 02 C7+C8 | `engine/storage.py`、`checkpoints.py`、`orchestrator/failures.py` | S13 | 6.0d |
| S15 | 执行面 | 03 R1+R2+R3 | `toolkit/registry.py`、`toolkit/{guard,procs}.py` | S14 | 6.0d |
| S16 | journal 与续跑 | 03 R4+R5 | `db/models/runs.py`（第二段）、`orchestrator/resume.py` | S15 | 6.0d |
| S17 | 写隔离 | 02 C6（依赖 S15 的新工具权限模型） | `toolkit/guard.py`、`engine/verification/scores.py` | S15、S13 | 2.0d |
| S18 | CLI 与预算 | 03 R7+R8+R9 | `llm/providers/cli/`、`llm/pool.py`、`engine/usage.py` | S15 | 8.0d |
| S19 | 隔离与收口 | 03 R10+R11+R6+R12 | `engine/worktree.py`、`tools/am.mjs`、`instance_lock.mjs` | S18 | 8.5d |
| S20 | CI 收口 | 01 D14 + 04 A14 + 05 N9 的 CI 部分（合并） | `.github/workflows/ci.yml` | 全部 | 1.0d |

合计 ≈ 92 人日，与五份分册自报工时一致。**S1–S5 五天内能把"规范性"这个主观项拉起来**，建议先做。

## 3. 六个热点文件：为什么不能"一份文档一个对话框"

| 热点文件 | 被几份方案同时改 | 冲突后果 | 唯一归属 |
| --- | --- | --- | --- |
| `tools/structure_audit.py` | 05 N0、01 D5/D6、04 A10 | 两套黑名单常量、两次改判定 | **05**，之后只允许追加断言 |
| `tools/docs_check.py` | 01 D2/D3/D4/D10/D14、05 N1 | CLI flag 打架、扫描面被改两次 | **05 N1 先**，01 后续只加 flag |
| `backend/app/toolkit/registry.py` | 03 R1/R2/R3、02 C5/C6 | 执行器被重写两次，权限模型冲突 | **03 先**，02 C6 变成新执行器里的一条策略 |
| `backend/app/db/models/runs.py` | 02 C1、03 R4、03 R9 | 同一张表加三批列，迁移顺序错乱 | 串行：02 C1 → 03 R4 → 03 R9 |
| `specs/README.md` | 01 D9、04 A9 | 同一份文件被重写两遍 | **04**（specs/ 归它） |
| `AGENTS.md` | 01 D1、04 A1/A14、05 的命名口径 | 173 行砍两次，指针表互相覆盖 | **01 D1 先**，其余只追加段落 |
| `.github/workflows/ci.yml` | 01 D14、04 A14、05 N9 | 三个 job 表版本 | **S20 一次性接线** |

另外三处**重复工作**已合并，别让两个会话各做一遍：守卫反例测试（01 D5 与 05 N3，位置统一 `backend/tests/`）、ADR 十五篇（01 D8 与 04 A11，格式归 04）、AC 契约（04 A6 与 02 C4，归 02）。

## 4. 三个可复用话术

**开场（贴完 §1 后追加）**
```
本次批次：S13 = 02 分册 C1+C2+C3+C5，段落见 docs/refactor/plans/02-运行规范控制.md 第 249-296 行。
只改这些文件：<逐条列出>。不改其它任何文件；发现必须改，先停下来告诉我。
先给三行确认（清单 / 改法 / 验收），我说"开始"再动手。
```

**纠偏（它想顺手改别的时）**
```
停。清单外的文件一律不动。把你发现的"顺手问题"记成三行（文件:行 / 症状 / 建议归属哪个批次），
放进收尾报告，不要现在改。
```

**收尾**
```
按 §1 的收尾格式交付：git diff --stat、每条验收命令与退出码、未做项。
再把本次改动写一条 evidence 记录（S10 之后可用 tools/evidence_record.py），没有就写"无证据，原因"。
```

## 5. 六条经验（都是本仓踩过的）

1. **给行号范围，不给整篇**：`02-运行规范控制.md` 316 行，只贴 249–296 那一段，上下文省一半。
2. **一次会话 ≤6 个文件、≤400 行 diff**：超了就拆批次，否则 agent 会在第三个文件开始"优化"。
3. **先确认再动手**：让它输出三行清单，30 秒能省 30 分钟返工。
4. **验收命令必须由你给**：本仓的坑（在根目录跑 pytest、用系统 python、prod 看不到前端改动）agent 不会自己知道。
5. **证据优先于聊天记录**：S10 之后每个会话落一条 `evidence/`，下一个会话读 receipt，不读上一个会话的对话。
6. **不要并行两个会写同一文件的会话**：照 §3 的表排，串行执行；其余互不重叠的批次（如 S9 与 S10）可并行。
