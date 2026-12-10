# 文档体系（唯一索引）

状态：现行 ｜ 校准基线：`8d6334e`

本仓文档只做一件事：**让下一个人在改这块代码之前，不用重新读一遍代码。** 这份 README 是唯一索引：
新增/删除活文档必须同时改第 1 节；`tools/docs_check.py --index` 断言“未入索引 0 篇”，并要求索引 ≤120 行。

## 1. 索引

| 层 | 文档 | 回答什么 |
| --- | --- | --- |
| L1 | [AGENTS.md](../AGENTS.md) | 注入层：红线、门禁、指针 |
| L1 | [CONSTRAINTS.md](CONSTRAINTS.md) | 负面红线（只减不增） |
| L1 | [CONTEXT.md](CONTEXT.md) | 模块地图：要改 X 去哪 |
| L2 | [architecture/01-系统总览.md](architecture/01-系统总览.md) | 四个交付面、后端分层、一次请求的路径 |
| L2 | [architecture/02-运行模型.md](architecture/02-运行模型.md) | run 状态机、调度、节点契约、门、恢复 |
| L2 | [architecture/03-会议式流程.md](architecture/03-会议式流程.md) | discussion / review / confirm 三种协议 |
| L2 | [architecture/04-节点与角色体系.md](architecture/04-节点与角色体系.md) | 节点类型、角色契约、处理器分派 |
| L2 | [guides/01-本地开发与运维.md](guides/01-本地开发与运维.md) | 启动、配置、运维、故障排查 |
| L2 | [guides/02-测试与质量门.md](guides/02-测试与质量门.md) | 测试分层、命令、CI、结构审计 |
| L2 | [guides/03-工程约定.md](guides/03-工程约定.md) | 六组工程约定与守卫命令 |
| L4 | [refs/naming.md](refs/naming.md) | 命名、体量、禁名表 |
| L4 | [refs/test-antipatterns.md](refs/test-antipatterns.md) | 测试反模式 |
| L4 | [refs/migration.md](refs/migration.md) | 三件套、契约四处同改、迁移顺序 |
| L4 | [refs/frontend-routing.md](refs/frontend-routing.md) | 页面注册、令牌、SSE、状态文案 |
| L4 | [refs/footguns.md](refs/footguns.md) | 已经付出过代价的坑 |
| L4 | ADR 0001–0006：[0001](adr/0001-以本地代码为唯一基线.md)、[0002](adr/0002-执行内核边界.md)、[0003](adr/0003-文档即事实源.md)、[0004](adr/0004-交付到-github.md)、[0005](adr/0005-组会抗断裂.md)、[0006](adr/0006-组会输出修复与收敛.md) | 为什么是这个方案，否掉了什么 |
| L4 | ADR 0007–0016：[0007](adr/0007-存储与迁移.md)、[0008](adr/0008-事件契约版本化.md)、[0009](adr/0009-测试策略.md)、[0010](adr/0010-前端架构.md)、[0011](adr/0011-可观测性.md)、[0012](adr/0012-依赖升级.md)、[0013](adr/0013-数据保留.md)、[0014](adr/0014-认证与安全边界.md)、[0015](adr/0015-性能预算.md)、[0016](adr/0016-灰度开关默认值切换.md) | 长期取舍：存储、事件、测试、前端、观测、依赖、数据、安全、性能、灰度默认值 |
| L3 | [../evidence/README.md](../evidence/README.md) | 过程资产：证据记录规范、三闸与顶层索引 |
| L3 | 变更包：[说明](changes/README.md)、[模板](changes/_template/proposal.md)（[spec](changes/_template/spec.md)、[tasks](changes/_template/tasks.md)、[test](changes/_template/test.md)、[evidence](changes/_template/evidence.md)）、[CHG-0001](changes/CHG-0001-spec-snapshots/proposal.md)（[spec](changes/CHG-0001-spec-snapshots/spec.md)、[tasks](changes/CHG-0001-spec-snapshots/tasks.md)、[test](changes/CHG-0001-spec-snapshots/test.md)、[evidence](changes/CHG-0001-spec-snapshots/evidence.md)） | frozen/stale 口径、五件套、change_lock 与首个真实包 |
| L4 | refactor：[README](refactor/README.md)、[01](refactor/01-目录映射.md)、[02](refactor/02-执行方案.md)、[W4D 评估](refactor/w4d-step3-task-copy-assessment.md) | 重构总纲、目录映射、排期 |
| L4 | 分册：[README](refactor/plans/README.md)、[AGENT-BRIEF](refactor/plans/AGENT-BRIEF.md)、[01](refactor/plans/01-规范文档体系.md)、[02](refactor/plans/02-运行规范控制.md)、[03](refactor/plans/03-Agent运行环境.md)、[04](refactor/plans/04-过程资产.md)、[05](refactor/plans/05-目录文件命名.md) | 20 批次整改的五份方案 |
| L5 | [归档层](archive/README.md) | 只读归档规则：何时归档、命名、与 `changes/` 的区别、谁批准 |

L3 过程资产层 `evidence/` 已建立（S10，规范见 `../evidence/README.md`）；S11 落首批 3 条
真实记录（e2e、文档漂移、结构例外收紧），`tools/evidence_check.py --all` 三闸绿。变更包层
`docs/changes/` 已建立（S12：五件套模板 + `tools/change_lock.py`，CHG-0001 走到 frozen），
01/04/05 收口标签见 `changes/README.md`；L5 归档层 `docs/archive/` 已建立（2026-12-10，
规则见 `archive/README.md`）。

## 2. 写作规范

1. **每份文档在第一个二级标题之前写状态与校准点**，格式固定：
   `状态：现行 ｜ 校准基线：<短 sha>`。状态只有 `现行`、`草稿`、`已废弃` 三种；`已废弃` 必须在首段
   指出现行替代品。缺这行 `tools/docs_check.py` 会报错。
2. **论断必须可核对**：涉及行为、字段、默认值的句子后面给 `相对路径:行号` 或
   `相对路径:行号~符号`。给不出依据的段落删掉，不要用“通常”“一般来说”补空。
3. **禁止营销词**：赋能、闭环、抓手、生态、一站式、全面提升、深度打通。动词优先，名词其次。
4. **命令必须真能跑**：写进文档的命令，作者要在写的时候跑过一次；Windows 下仓库根的虚拟环境是
   `.venv`，解释器写全路径 `.venv\Scripts\python.exe`。
5. **不写目录**：GitHub 与编辑器都会生成大纲，手写目录只会和标题打架。
6. **表格只在三个以上同类项时使用**；两个字段的对照直接写成句子或冒号列表。
7. **待确认要显式写**：读代码也判断不了的地方，集中放到文末 `## 待确认`，写清缺什么信息才能确认。
8. **一张图就够**：每份 architecture 文档最多一张 mermaid 图，节点名必须是真实的模块/类名。

## 3. 引用是机械校验的

```
python tools/docs_check.py --strict --all --anchor --cross naming --index --budget
```

它把 `docs/**/*.md` 里所有 `路径:行号` 抽出来，按前缀表与文件名兜底解析到真实文件，再比对行号是否越界。
`--anchor` 接受可选的 `路径:行号~符号`：目标行 ±2 行内必须出现该符号（`Class.method` 只看 `method`），
先只对 `tools/` 与 `backend/app/engine/` 生效。`--all` 纳入 `specs/README.md` 并要求每篇至少 1 条引用；
`--cross naming` 断言禁名表与 `pyproject.toml:85` 同源；`--index` 断言本文覆盖全部活文档；
`--budget` 断言 `AGENTS.md` ≤80、`CONSTRAINTS.md` ≤20、`CONTEXT.md` ≤40 行，活文档 ≤40 篇。

**同名文件必须带父目录**：仓库里 `store.py`、`base.py`、`__init__.py` 都有多份，只写文件名时解析器
只能挑一个，挑错也不报错，所以这种情况会直接报“裸文件名有歧义”。

## 4. 什么时候必须改文档

以下改动，**同一个 PR 内**必须同步对应文档，否则视为未完成：

| 代码改动 | 必须更新 |
| --- | --- |
| 新增/删除 API 路由 | `architecture/01-系统总览.md` 的路由清单 |
| 改 run 状态机、重试/超时/预算参数 | `architecture/02-运行模型.md` |
| 改会议协议回合结构或判定字段 | `architecture/03-会议式流程.md` |
| 新增节点类型、角色、gate handler | `architecture/04-节点与角色体系.md` |
| 新增/改运维脚本、启动方式、端口 | `guides/01-本地开发与运维.md` |
| 改测试组织、CI、质量门阈值 | `guides/02-测试与质量门.md` |
| 做出难以回退的技术选型 | 新增一份 `adr/` |
| 改门禁口径、仓库规则、设计系统、一等公民边界 | 仓库根的 `AGENTS.md` |

反过来也成立：**文档里写的东西如果代码里已经不存在，改代码的那个人负责删掉它**，不需要开会讨论。

## 5. ADR 的格式

编号 `000N-短标题.md`，标题用中文短句，文件名用连字符连接。新写 ADR 正文六节，缺一节就不要写：

- `## 背景` —— 当前状况与触发这次决定的具体问题（带代码/数据依据）
- `## 决策` —— 一句话结论，然后是可执行的约束条目
- `## 为什么` —— 这条路成立的理由；和下一节分开写，避免"因为别的更差"倒推出决策
- `## 被否掉的方案` —— 至少一个，写清否掉的原因，否则下次还会被提出来
- `## 后果` —— 变好的地方、变差的地方（要诚实写代价）、什么条件下应该重新审视
- `## 判据` —— 可执行的命令或断言，不接受"人工看一眼"

`0001`–`0006` 是历史格式（四/五节，`## 决定` 与 `## 决策` 同义），正文不追溯改写；新增 ADR
与后续修订一律按六节。ADR 一经批准不再改写正文；要推翻就新写一份，并在旧的正文顶部加一行
`> 已被 adr/000N 取代`。

## 6. 谁维护

当前仓库只有一名维护者（`TheBland73`），因此不存在“文档 owner”分工，规则是：**改哪块代码，就顺手校准哪份文档**。
当出现第二个人长期维护某个子系统时，在索引表里给该行补一列 owner，再谈评审流程。
