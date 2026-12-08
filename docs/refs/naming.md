# 目录与文件命名规则

状态：现行 ｜ 校准基线：e54055f

命名检查的运行时真相只有两份：`pyproject.toml:85` 的 `forbid_dir_names`（本地试验用的覆盖口）与
`tools/structure_audit.py:36` 的 `EXTRA_BANNED`。本文的 `naming-forbidden` 代码块是两者的并集，
守卫自测会断言三者一致（S2 落地 `tools/tests/test_guard_structure.py`）。

## 1. 命名规则

| 对象 | 规则 | 现状核查 |
| --- | --- | --- |
| 目录名 | 不得命中第 2 节的禁名表；目录的每一段都比 | 现状 0 命中 |
| 后端文件 | snake_case；`__init__.py` / `conftest.py` 在白名单内 | 33 个 `__init__.py` 全部合规 |
| 前端页面容器 | `pages/**/<Name>Page.tsx` 用 PascalCase | 16 个 PascalCase（13 个在 `pages/`） |
| 前端片段 / 面板 | `ui/mac/**` 与 `pages/<域>/**` 用 kebab-case | 74 个 kebab-case 是既有事实，不批量改 |
| hooks | `use-*.ts`，配套 `use-*.spec.ts` | 8/8 合规 |
| 前端测试 | `*.spec.ts(x)` | 11/11 合规，无 `.test.` |
| 后端测试 | `test_*.py`；夹具模块 `meeting_fakes.py` 在白名单内 | 92/92 合规 |
| 脚本 | `tools/*.mjs` 只放长驻 / Node 侧（`am.mjs`、`gateway.mjs`、`supervisor.mjs`）；`tools/*.py` 只放只读守卫与一次性报告 | 3 个 mjs + 17 个 py，无越界 |

判定范围是 `backend`、`frontend/src`、`packages`、`tools`、`specs` 下所有 git 跟踪路径
（`tools/structure_audit.py:29`）；体量检查仍只看 `backend/app`、`frontend/src`、`packages`
（`tools/structure_audit.py:31`），两者不要混用。

文件名去前导下划线后比（`_helpers.py` 按 `helpers` 判）。命中即 FAIL。两张显式清单只描述本仓库
已跟踪的旧账，报 WARN 而不是 FAIL：`PENDING_RENAMES`（S3/S4 改名批次的 13 个文件，
`tools/structure_audit.py:51`）与 `LEGACY_ALLOWED`（前端页面按域拆分后的既有共享层，
`tools/structure_audit.py:43`）。两张表只许缩短，不许新增；新增文件一律按 FAIL 判。

## 2. 禁名表

| 禁名 | 理由 |
| --- | --- |
| `temp` `tmp` | 「临时的东西永远不会被删」；`SKIP_DIRS` 又排除了 `.tmp` / `.work`，等于自建法外之地 |
| `new` `old` `old2` `final` `final2` | 用时间 / 序号代替语义，读者必须猜谁更新 |
| `bak` `backup` | 与 `SKIP_DIRS` 的 `_bak` 冲突；历史备份的正确位置是 git tag |
| `test1` `test2` `other` `misc2` | 无法从名字推断职责，等价于匿名 |
| `common` `utils` `shared` `misc` `helpers` | 零信息量垃圾桶名；一个文件只能叫 `helpers`，说明它混了多个职责 |

```naming-forbidden
bak
backup
common
final
final2
helpers
misc
misc2
new
old
old2
other
shared
temp
test1
test2
tmp
utils
```

## 3. 术语表

一词一义；四个词同时是表名、API 资源名与前端路由段，这是故意的，术语表只禁止它们互相借用。

| 词 | 唯一含义 | 代码锚点 | 禁止用法 |
| --- | --- | --- | --- |
| `node` | Run 内一个可执行节点实例 | `backend/app/db/models/runs.py:45` | 指计划里的抽象步骤（那是 `PlanTask`） |
| `role` | 角色 key 与角色处理器，产出文本 / 结构化结果 | `backend/app/engine/roles/spec.py:153` | 指节点类型 |
| `runner` | 按 `node_type` 执行节点、返回 dict 的执行器 | `backend/app/engine/runners/dispatch.py:10` | 指 handler |
| `handler` | 角色内部能力实现，注册进 `HANDLERS` | `backend/app/engine/roles/handlers/__init__.py:26` | 指 runner |
| `gate` | 持久化的人工门实体，重启后仍可恢复 | `backend/app/db/models/runs.py:135` | 指前端弹窗 |
| `plan` | 计划版本与结构，节点定义的源头 | `backend/app/db/models/plans.py:24` | 指一次运行 |
| `run` | 一次执行，锁定 `plan_version` | `backend/app/db/models/runs.py:23` | 指进程 |
| `attempt` | 节点的一次尝试记录，上限 `max_attempts` | `backend/app/db/models/runs.py:65` | 指「重试次数」这个数字 |

## 4. 分支命名

新分支必须是单斜杠、kebab-case、≤40 字符，且命中下面这条正则：

```python
BRANCH = re.compile(
    r"^(main"
    r"|(feat|fix|chore|docs|refactor|test|perf|integ|safety)/[a-z0-9]+(-[a-z0-9]+){1,5}"
    r"|archive/[0-9]{2}-[a-z0-9]+(-[a-z0-9]+)*)$"
)
BANNED_SEGMENTS = {"test", "misc", "tmp", "temp", "new", "old", "bak", "backup", "changes", "wip", "final"}
```

检查点两处（S5 落地，本文先固定口径）：本地 `.githooks/pre-commit` 跑
`python tools/branch_name_check.py "$(git symbolic-ref --short HEAD)"`；CI 在 `pull_request`
事件上跑同一脚本、入参 `$GITHUB_HEAD_REF`。

## 5. 明确不做

- 不为改名批次批量重写 74 个 kebab-case 前端片段：两套风格并存是现状，强行统一会产生无意义
  的 diff 与 `git blame` 断裂。
- 不把 `common.py` 换成 `domain_shared.py` / `base.py` / `core.py` / `gate_support.py` 等同义词：
  守卫按词表拦，评审按「能否从名字推断职责」二次拦。
- 不放宽 `pyproject.toml` 与 `backend/ruff.toml` 的任何阈值，也不往
  `specs/structure-exceptions.txt` 加新行。
