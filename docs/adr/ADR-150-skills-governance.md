# ADR-150：技能（Skill）注册表与离线治理

| 项 | 值 |
| --- | --- |
| 状态 | 已采纳（Accepted） |
| 日期 | 2026-12-21 |
| 工单 | #150（分支 `feat/150-skills-registry`） |
| 范围 | v1 文本型技能的清单契约、角色引用校验、离线安装 / 升级 / 移除、版本锁、审计 |
| 主要代码 | 本票新增 `src/se/skills/__init__.py`（409 行）；`src/se/cli/__init__.py`、`src/se/roles/_internal/loader.py`、`src/se/orchestrator/_internal/orchestrator.py` 内为技能接线（合并上游 main 后含 evaluator 第八角色，见 D-105） |
| 数据 | `skills/code-review-checklist/{SKILL.md,skill.json}`、`skills/catalog.json`、`skills/skill-lock.json`、`skills/skill-audit.jsonl` |

## 状态

已采纳，随 #150 实现并冻结。本文只覆盖 v1 的**文本型技能**（`kind: "text"`）；远程市场、可执行插件、执行沙箱、MCP 与模型质量评测不在本文范围内（见「边界与拒绝策略」「后果与限制」）。配置键 `paths.skills_dir` 已存在于 `docs/spec-infra.md` §1.3（默认 `skills`，`src/se/config/__init__.py:73`）；本 ADR 不改变配置键，只固定该目录下的数据契约与校验时机。

## 背景

- `roles/<role>/role.yaml` 已有 `skills` 字段，`paths.skills_dir` 默认指向仓库根的 `skills/`；但原实现只做「`skills/<name>/SKILL.md` 是否存在」的最小检查（旧 `loader.py` 的 `_parse_skills`）。没有注册表来回答：技能从哪来、如何离线安装、版本怎么锁、篡改如何发现、能挂给谁、能要求什么能力。
- 技能是**指令文本，不是工具**。如果允许技能夹带脚本、二进制、子目录，或让技能声明 `shell` / `network` 就获得这些能力，就会绕过角色能力边界；`direct` 角色的 `capabilities` 必须为 `[]`（`loader.py:166-177`），例如 `reviewer` 只读。
- 需要离线可复现：安装来源仅限本地技能目录与本地 `catalog.json`，不访问网络；同名覆盖、降级、无锁目录、哈希不符都必须**失败关闭**，并在启动与派发前发现，而不是运行中静默生效。
- 需要向后兼容：v1 八个角色的 `skills` 均为 `[]`；空引用路径必须短路、零副作用，不改变既有 run 行为与 prompt。

## 决策

1. **文本技能，双文件、无执行。** 每个技能只由 `SKILL.md` 与 `skill.json` 两个普通文件组成；注册表只读取、校验、复制这两个文件的字节，绝不执行 `SKILL.md`，不向 harness 注入参数，也不注册工具。
2. **单一严格解析器。** 清单白名单字段、未知字段拒绝、角色词表 / 能力词表 / 版本 / 兼容性 / 哈希校验统一由 `src/se/skills/__init__.py` 完成；安装、升级、发现、`list`、`verify`、角色引用共用同一套规则，避免「安装时严、运行时松」。
3. **能力是声明，不是授权。** `skill.capabilities` 只表达「需要什么」；真实权限仍由 `role.capabilities` 决定。引用技能时要求 `role ∈ skill.roles` 且 `skill.capabilities ⊆ role.capabilities`。`direct` 角色 `capabilities` 为 `[]`，因此只能引用零能力技能。
4. **离线安装 / 升级 / 移除。** 来源仅限本地技能目录或本地 `catalog.json`；安装先完整校验并暂存，再换入目标目录；同名已安装拒绝 `install` 并要求 `upgrade`；`upgrade` 只接受更高 semver 且名称必须匹配；`remove` 同时删除目录与锁记录。无网络、无远程下载、无自动更新、无降级 / 多版本共存。
5. **版本锁 + 只追加审计。** 安装状态由 `<skills-root>/skill-lock.json` 固定（name / version / source / capabilities / roles / compatibility / sha256），并与已安装清单逐字段交叉校验；每次 install / upgrade / remove 向 `<skills-root>/skill-audit.jsonl` 追加一条事件（upgrade 带 `previous_version`）。
6. **校验前置且失败关闭。** 启动时 `se.roles.load_roles` 解析角色引用的技能；`Orchestrator._dispatch` 在把票置为 `RUNNING` 之前再次 `load_roles()`，防止启动后目录被替换或锁被改动。失败即拒绝（启动失败 / 不派发），不降级为「忽略该技能」。`skills: []` 短路：不读注册表、不要求锁、不影响 prompt。
7. **CLI 与内置技能。** `se skill list|install|upgrade|remove|verify` 默认以 `paths.skills_dir`（解析到仓库源根）为根，`--skills-dir` 覆盖；内置 `code-review-checklist@1.0.0` 由 `skills/catalog.json` 固定 name/path/version/sha256，为 `reviewer` 提供 CR-01..CR-08 只读审查 SOP。

## 契约

### 1. `skill.json` 清单

| 字段 | 类型与取值 | 必填 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | 整数，必须为 `1`（`bool` 不算） | 是 | 清单格式版本；其他值拒绝 |
| `kind` | 字符串，必须为 `"text"` | 是 | v1 唯一允许的类型；可执行 / 插件类一律拒绝 |
| `name` | 字符串，匹配 `^[a-z0-9][a-z0-9-]{0,63}$` | 是 | 安装目录名必须等于它；catalog 条目名、`--name` 选择值也必须一致 |
| `version` | 字符串，`X.Y.Z`（各段非负整数、无前导零） | 是 | `upgrade` 必须严格高于已安装版本 |
| `source` | 非空字符串（去空白后） | 是 | 来源标签；内置技能固定 `"builtin"`；不参与网络定位 |
| `description` | 字符串 | 否 | 缺省 `""`；仅说明用途 |
| `capabilities` | 字符串数组 | 是 | 只能取 `fs:read` / `fs:write` / `shell` / `network` / `mcp:<name>`（`mcp:` 后非空）；不得重复；**只是声明需求，不授予能力** |
| `roles` | 非空字符串数组 | 是 | 八个角色代码的非空子集：`architect` / `coder` / `evaluator` / `fixer` / `planner` / `pm` / `reviewer` / `tester`；不得重复 |
| `compatibility` | 非空字符串 | 是 | 对 `se` 版本的比较子句，空格或逗号分隔；操作符 `>=` `<=` `>` `<` `==`（省略等价于 `==`），全部成立才通过；内置为 `>=0.1.0 <1.0.0` |
| `sha256` | 64 位小写十六进制字符串 | 是 | `SKILL.md` **原始字节**的 SHA-256；不换行归一化、不去空白、不剥 BOM |

约束细节（行号均指 `src/se/skills/__init__.py`）：

- **未知字段拒绝、除 `description` 外缺字段拒绝**（`_MANIFEST_KEYS`，`:32`；`_read_manifest`，`:127-151`）。`schema_version` 用 `type(...) is int` 校验，`true` / `false` 不算 `1`（`:137-138`）；`kind` 必须严格为 `"text"`（`:139`）。
- `name` 正则与长度上限在 `:26`，校验在 `:142`；`version` 正则与无前导零约束在 `:27`，校验在 `:143`，semver 比较见 `_key`（`:76-81`）。
- `source` 必须非空（`:144`）；`description` 缺省合法、若给出必须是字符串（`:145`）；`compatibility` 的切分与比较在 `_check_compat`（`:84-94`），当前 `se` 版本读仓库 `pyproject.toml` 的 `[project].version`（当前 `0.1.0`，`pyproject.toml:3`；`_se_version`，`:71-73`）。子句为空、格式非法、任一比较不成立都拒绝；`pyproject.toml` 读不到时抛异常，不会默认通过。
- `capabilities` 词表在 `:25`，校验在 `:104-113`：非数组、含未知词、`mcp:` 后为空、重复词都拒绝（`:105`、`:111`、`:112`）。**能力只用于声明与子集校验，不写入也不覆盖 `role.capabilities`**。
- `roles` 词表在 `:24`，校验在 `:116-124`：空数组、未知角色、重复角色都拒绝（`:117`、`:122`）。
- `sha256` 必须是 64 位小写十六进制（`:28`、`:148`），摘要对象是 `SKILL.md` 的**原始字节**，校验在 `:166-168`。贡献者必须先固定字节再写哈希；本文内置技能按 UTF-8、LF、无 BOM 落盘（137 行）。
- `source` 只是来源标签，不参与网络解析；内置技能固定为 `"builtin"`。

### 2. 目录布局与文本边界

```text
<skills-root>/
  catalog.json            # 可选：本地离线 catalog（内置技能根目录带一份）
  skill-lock.json         # 版本锁：install / upgrade / remove 维护
  skill-audit.jsonl       # 只追加审计日志
  <name>/
    SKILL.md              # 必须是 UTF-8、非空
    skill.json            # 清单
```

- **已安装**技能目录只能含 `SKILL.md` 和 `skill.json` 两个普通文件；任何额外条目（脚本、二进制、子目录、隐藏文件）被拒绝（`_load_dir`，`:154-158`）；两个文件不得是符号链接或缺失（`:159-164`）；技能目录本身不得是符号链接（`_discover`，`:236`）。
- `SKILL.md` 必须 UTF-8 可解码且非空白（`:169-173`），字节哈希与清单 `sha256` 一致（`:166-168`）；否则拒绝。`skill.json` 必须是合法 JSON 对象（`:97-101`、`:127-131`）。
- 已安装目录名必须等于清单 `name`（`:238`）；**来源**目录可以不同名，安装时按清单 `name` 落到目标目录（`:255-258`、`:353-361`）；catalog 条目通过 `path` 定位来源目录，其 `name` 必须等于来源清单 `name`（`:284-285`）。
- `_discover` 只扫描根的**目录**（`:233-235`）；根级 `catalog.json` / `skill-lock.json` / `skill-audit.jsonl` 是元数据文件，不当作技能。根目录不存在且没有锁记录时发现结果为空（`:228-230`）。
- 仓库根 `skills/` 同时是内置注册表根：`skills/code-review-checklist/`、`skills/catalog.json`、`skills/skill-lock.json` 与 `skills/skill-audit.jsonl` 均随 #150 提交；内置清单 / catalog / 锁的 `sha256` 必须与 `SKILL.md` 实际字节一致。

### 3. 内置技能 `code-review-checklist`

- 位置：`skills/code-review-checklist/SKILL.md`（137 行）、`skills/code-review-checklist/skill.json`；`skills/catalog.json` 固定四字段：`name=code-review-checklist`、`path=code-review-checklist`、`version=1.0.0`、`sha256=5973e24253cff85526785d1eecedffc504aa4fbc9b1f2888f4e0b0a2d5bb7ef6`。
- 清单取值：`schema_version=1`、`kind="text"`、`source="builtin"`、`capabilities=[]`、`roles=["reviewer"]`、`compatibility=">=0.1.0 <1.0.0"`、`description` 为一句中文用途说明。零能力意味着它也可被任何零能力角色引用，但 `roles` 只声明 `reviewer`。
- 内容：面向 `reviewer` 的只读审查 SOP——目的、适用场景、输入与审查立场、审查流程、八项控制项 CR-01..CR-08、严重程度、判定规则、输出要求、禁止事项（`SKILL.md:5-137`）。控制项分别为：CR-01 范围与可追溯性（`:34`）、CR-02 正确性与边界条件（`:41`）、CR-03 安全与权限（`:48`）、CR-04 测试与证据（`:55`）、CR-05 状态与数据完整性、失败处理（`:63`）、CR-06 兼容性与契约（`:70`）、CR-07 可维护性与最小改动（`:77`）、CR-08 结论与证据纪律（`:84`）。判定规则与 `roles/reviewer/output.schema.json` 的 `{verdict, rubric}` 对齐：仅当不存在未解决 BLOCKING 才可 `PASSED`，否则 `NOT_CONFIRMED`（`SKILL.md:98-103`）；rubric 每条引用具体文件:行号证据（`:105-126`）。纯 Markdown，无脚本、无 shell 命令块、无外链。
- 启用方式：在 `roles/reviewer/role.yaml` 的 `skills` 中引用 `code-review-checklist`（或直接调用 `se.skills.resolve_skill("code-review-checklist", role="reviewer", capabilities=())` / CLI 解析）。**v1 仓库八个角色仍全部是 `skills: []`**（如 `roles/reviewer/role.yaml:17`），所以内置技能虽已安装并锁定，但默认不进入任何 prompt；启用只需改角色引用，无需改动技能或注册表。

### 4. 公共 API、启动与派发前校验

`se.skills`（`src/se/skills/__init__.py`）的公开面（模块不定义 `__all__`，以下即文档化契约）：

| 名称 | 签名 / 值 | 说明 |
| --- | --- | --- |
| `SKILL_MANIFEST`、`SKILL_TEXT` | `"skill.json"`、`"SKILL.md"` | 两个文件名（`:22`） |
| `SKILL_LOCK`、`SKILL_AUDIT` | `"skill-lock.json"`、`"skill-audit.jsonl"` | 版本锁与审计文件名（`:23`） |
| `SkillError` | `ValueError` 子类 | 契约 / 锁 / 哈希 / 治理违规（`:36-37`） |
| `Skill` | frozen dataclass：`name, version, source, capabilities, roles, compatibility, sha256, description, text, locked, path` | 已校验技能快照；`locked` 表示存在匹配锁记录（`:40-52`） |
| `list_skills(root=None)` | `tuple[Skill, ...]` | 发现并严格校验全部已安装技能，按 `name` 排序（`:331-333`、`:226-249`） |
| `resolve_skill(name, *, role=None, capabilities=(), root=None)` | `Skill` | 引用一个已安装、已锁定技能；给定 `role` 时校验 `role ∈ roles` 且 `capabilities ⊆ 角色能力`；`capabilities` 不得是单个字符串（`:336-350`） |
| `install_skill(source, *, name=None, root=None)` | `Skill` | 从本地目录 / catalog 安装（`:353-372`） |
| `upgrade_skill(name, source, *, root=None)` | `Skill` | 以严格更高版本升级已安装技能（`:375-394`） |
| `remove_skill(name, *, root=None)` | `Skill` | 卸载技能并移除锁记录（`:397-409`） |

**启动校验**（`se.roles.load_roles`，`loader.py:293-317`）：

- 扫描 `roles/` 恰好八个角色（`:314-316`），逐个解析 `role.yaml`；随后 `_parse_skills`（`:226-242`）读取 `skills` 数组：逐项必须是字符串，重复引用直接拒绝（`:231-232`）。
- 非空引用逐名调用 `resolve_skill(name, role=角色代码, capabilities=角色已解析的 capabilities, root=角色根/../skills)`（`:234-238`）。技能缺失、未锁定、哈希 / 锁不一致、不兼容、角色不适用、能力越界等 `SkillError` 被包装为 `roles/<role>/role.yaml 校验失败：skills 校验失败：...` 的 `ValueError`（`:239-240`；`_fail` 见 `:121-122`），启动失败。
- 解析成功的 `SKILL.md` 文本按引用顺序追加到 `Role.prompt` 末尾（`:270-271`）；`Role.skills` 保留名称元组（`:287`）。
- **空引用短路**：`skills: []` 时循环不执行，不读取技能根、锁或审计，`skill_texts` 为空、prompt 原样不变（`:226-242`、`:271`）。v1 八个角色的 `skills` 全为 `[]`，因此 `load_roles` 与现有 run 行为零变化。

**派发前校验**（`orchestrator.py`）：

- `_dispatch` 在把 `ticket["status"]` / `task["status"]` 置为 `RUNNING` **之前**调用 `load_roles()`（`orchestrator.py:3123-3125`），对八个角色及其引用技能做一次全新校验；启动后对 `SKILL.md`、清单、锁或 `role.yaml` 的篡改会在派发前失败，而不是沿用启动时的缓存。
- 校验失败时不进入派发、不产生新的 `RUNNING` 票。**经 `run_to_completion` 的编码路径**：`_dispatch` 异常在 `_dispatch_coding_attempt` 里触发 worktree 清理并重抛（`orchestrator.py:1923-1930`），由 `run_to_completion` 捕获后调用 `_fail` 并重抛（`:671-675`）→ run 进入 `failed` 并封存。**规划路径**：`_run_planning_flow` 的调用点（`:624`）没有包在 try 中，`attempts.run_attempts` 只捕获 `DispatchConfigError`（`attempts.py:123-129`），因此这里的角色 / 技能校验异常会从 `run_to_completion` 抛出，磁盘上的 run 可能停留在 `running` 且未封存。**直接调用 `run_once()`**（`orchestrator.py:3079-3093`）同样不经过 `run_to_completion` 的捕获：异常抛给调用方，ticket 保持 `QUEUED`、不产生 `ticket_dispatched`，run 可能仍是 `running`。见「后果与限制」；这些都不影响「拒绝派发」本身。
- 预派发校验会校验**全部**八个角色（`load_roles()`），不只当前票的角色；被引用技能的 `SKILL.md`、清单、锁或 `role.yaml` 若在启动后被改动，会在派发前失败；`_roles()` 的缓存（`orchestrator.py:1950-1954`）不因这次校验而刷新。

**技能文本到达模型的路径**：`reviewer` 使用 `self._roles().get("reviewer")` 并以 `system=role.prompt` 发起直调（`orchestrator.py:2030,2057`），因此 `reviewer` 引用内置技能后，`SKILL.md` 全文会进入审查者 system prompt。规划系 prompt 只抽取 `prompt.md` 中 `<!-- se-planning-prompt: ... -->` 标记块（`planning_prompts.py:64-82`），追加在标记块之外的技能文本不会进入；CLI 角色（coder / fixer）的 stdin prompt 由 `cli_agent.py` 另行构造（`:733-745`），不走 `role.prompt`，其技能引用在 v1 只做校验与 `Role.prompt` 追加，不会送达 harness（见「后果与限制」）。

## 离线安装与锁定

### CLI 命令面

`se` 的 `skill` 子命令（`src/se/cli/__init__.py:22-37`、`65-91`）：

```text
se skill list    [--skills-dir DIR]
se skill install SOURCE [--name NAME] [--skills-dir DIR]
se skill upgrade NAME SOURCE [--skills-dir DIR]
se skill remove  NAME [--skills-dir DIR]
se skill verify  [NAME ...] [--skills-dir DIR]
```

- `--skills-dir` 放在子命令之后（`common` parent parser，`:25-37`）；缺省使用 `paths.skills_dir`：`_root(None)` 读取配置，相对路径解析到仓库源根 `_ROOT = Path(__file__).resolve().parents[3]`（默认即仓库根；`skills/__init__.py:30,64-68`）。显式 `--skills-dir` 按给定路径使用（相对路径相对进程 cwd），不读 `paths.skills_dir`。
- 输出行统一为 `<name>@<version> sha256=<hex> roles=<csv>`（`_skill_line`，`:40-41`）：
  - `list`：每个已锁定技能一行（`:68-70`）；
  - `install` / `upgrade` / `remove`：分别输出 `installed <行>`、`upgraded <行>`、`removed <行>`（`:71-76`）；
  - `verify`：先逐个输出 `verified <行>`，再输出 `OK N skill(s) verified`（`:77-88`）；有 `NAME` 参数时先要求这些名称均已安装，否则报未知（`:79-84`）。`verify` 本身不写审计。
- 退出码：成功 `0`；预期的 `SkillError` / `OSError` 打印 `skill: <message>` 到 stderr 并返回 `1`（`:89-91`）；argparse 用法错误由 argparse 以 `2` 退出（`:40-58`、`:134-158`）。`install` 成功输出 `installed ...`、`upgrade` 输出 `upgraded ...`、`remove` 输出 `removed ...`。
- 默认根下 `se skill list` / `se skill verify` 的实测输出见「验证」。

### 来源与 `catalog.json`

- 来源两类（`_from_source`，`skills/__init__.py:252-291`）：
  1. **本地技能目录**：含 `skill.json` 的目录，直接校验该目录（`:255-258`）；若同时给了 `--name`，必须等于清单 `name`（`:257`）。
  2. **本地 catalog**：`catalog.json` 文件路径，或含 `catalog.json` 的目录（`:259-261`）。
- catalog 形状：`{"schema_version": 1, "skills": [{"name", "path", "version", "sha256"}, ...]}`。
  - `schema_version` 必须为 `1`，`skills` 必须是非空数组（`:264-266`）。
  - 每个条目**必须恰好**含 `name` / `path` / `version` / `sha256` 四个字段，多一个或少一个都拒绝（`set(entry) == _CATALOG_KEYS`，`:268-269`；`_CATALOG_KEYS`，`:33`）——`version` 与 `sha256` 都是**必填 pin**，不是可选项。
  - `name` 必须匹配名称正则且在 catalog 内唯一（`:270-272`）；`path` 必须是非空字符串，相对 catalog 所在目录解析（`:273-276`、`:284`）。
  - catalog 含多个技能时必须用 `--name` 选择，否则报错（`:278-280`）；选中的 `name` 必须被声明（`:281-282`）。
  - 选中条目加载来源目录后，校验 `skill.name == entry.name`（`:285`）、`entry.version == skill.version`（`:286-289`）、`entry.sha256 == skill.sha256`（`:290`），任何不符都拒绝。内置 `skills/catalog.json` 四个字段全部 pin 到内置技能。
- 无网络访问、无远程 URL 解析、无包管理器；`source` 只是标签，`path` 是本地相对路径（可使用 `..` 指向 catalog 外的本地目录，仍仅读本地文件）。catalog 校验发生在安装 / 升级的目标写入之前。

### 安装 / 升级 / 移除语义

- **install**（`install_skill`，`:353-372`）：
  1. `_from_source` 完整校验候选（清单、目录边界、哈希、兼容性、角色 / 能力词法；catalog 另校验四字段 pin）。
  2. 读取锁并扫描已安装技能（`require_lock=False`，仍校验已有目录与已有锁记录，`:360-362`）；若候选名已在已安装集合、锁记录或目标目录中存在 → 拒绝：`同名冲突：skill '<name>' 已安装；升级请用 upgrade`（`:363-366`）。`install` 永不覆盖已有技能，也不隐式升级。
  3. 在技能根的同级父目录创建临时 stage（`tempfile.mkdtemp(prefix=".skill-<name>-", dir=root.parent)`），只复制 `skill.json` 与 `SKILL.md` 并重新校验（`_stage`，`:311-319`）；`os.replace(stage, target)` 换入目标目录（`:368`）；写入锁（`:369-370`）；追加 `install` 审计（`:371`）；返回 `locked=True` 的快照（`:372`）。
  4. 候选 / 冲突 / 格式等校验失败发生在目标目录、锁与审计写入之前，不会留下半安装技能、锁记录或审计事件。**但目录、锁、审计不是单一事务**：极端 I/O 失败可能留下「目录存在但未锁定」或「锁 / 目录不一致」，后续 `list` / `verify` / 引用会失败关闭（详见「后果与限制」）。
- **upgrade**（`upgrade_skill`，`:375-394`）：
  - 目标必须已安装且通过当前锁 / 哈希校验（`:378-380`），否则 `未安装：无法升级 skill '<name>'`；候选由 `_from_source(source, name)` 解析，名称必须等于 `<name>`（`:257`、`:381`）；候选 semver 必须**严格大于**当前版本，否则 `升级必须提升版本：<name> <old> -> <new>`（`:382-385`）；同版本与降级一律拒绝。
  - 暂存候选后，先删除旧目录、再 `os.replace` 换入候选（`:386-389`），随后更新锁记录并写锁（`:390-392`），最后追加 `upgrade` 审计并带 `previous_version`（`:393`）；返回新快照（`:394`）。**没有备份 / 回滚**：删除旧目录之后若发生 I/O 失败，旧版本可能已不在；失败由后续 `list` / `verify` 的锁校验发现，不会静默成功。
- **remove**（`remove_skill`，`:397-409`）：
  - 目标必须已安装且当前注册表通过校验（`:400-402`），否则 `未安装：无法移除 skill '<name>'`；先删除技能目录（`:404`），再从锁中移除记录并写锁（`:405-407`），最后追加 `remove` 审计（`:408`）并返回 `locked=False` 的快照（`:409`）。审计的 `version` / `source` / `sha256` 是被移除时的值，不带 `previous_version`。同样无事务回滚：目录删除后若写锁失败，会留下 stale lock，后续 `list` / `verify` 失败关闭。
- **list / verify**：
  - `list_skills` 是严格发现：读取锁、扫描目录、逐个校验清单 / 哈希 / 目录名 / 锁记录 / stale lock（`:226-249`），按名称排序返回（`:249`）；并非单纯列目录，任何不一致都会失败。
  - `se skill verify [NAME ...]` 在 CLI 里复用 `list_skills`（`cli:78-88`）：先全量校验，再对给定名称核对是否存在；空根 / 不存在的根且无锁时 `list_skills` 返回 `()`，`verify` 输出 `OK 0 skill(s) verified` 并退出 `0`。
  - `resolve_skill` 只解析已安装、已锁定、哈希与锁一致的技能（`:336-350`）；`resolve_skill(name)` 不带 `role` 时仍完成清单 / 锁 / 哈希校验，但不检查角色与能力适用性；带 `role` 时追加角色与能力边界（`:348-349`）。

### 版本锁 `skill-lock.json`

形状（写入 `_write_lock`，`:213-223`；读取 `_read_lock`，`:197-210`）：

```json
{
  "schema_version": 1,
  "skills": [
    {
      "name": "code-review-checklist",
      "version": "1.0.0",
      "source": "builtin",
      "capabilities": [],
      "roles": ["reviewer"],
      "compatibility": ">=0.1.0 <1.0.0",
      "sha256": "5973e24253cff85526785d1eecedffc504aa4fbc9b1f2888f4e0b0a2d5bb7ef6"
    }
  ]
}
```

- 每条记录的字段集合为 `name` / `version` / `source` / `capabilities` / `roles` / `compatibility` / `sha256`（`_LOCK_KEYS`，`:31`；`_lock_record`，`:189-194`）；`capabilities` / `roles` 为数组，其余为字符串。写入按 `name` 排序，经同目录临时文件 + `os.replace` 原子替换（`:215-220`）。
- 读取时要求 `schema_version == 1` 与 `skills` 数组（`:203-204`）；锁内 `name` 必须合法且唯一（`:206-209`）。读取后 `_discover` 用 `record == _lock_record(skill)` **整条记录逐字段相等**做交叉校验（`:241-244`）：多字段、少字段、任何值不同都报「锁文件不一致」。
- 交叉校验失败情形（`_discover`，`:226-249`）：已安装目录存在但无锁记录 → `未锁定：<name> 不在 skill-lock.json 中`（`:240`）；清单 / 哈希与锁不一致 → `锁文件不一致：<name> 的清单/SHA-256 不符`（`:243`）；锁记录存在但目录缺失 → `锁文件记录不存在目录：...`（`:248`）；根不存在但锁非空 → `skill 根不存在但存在锁记录`（`:229`）；锁 JSON 损坏或 schema 错 → `skill 锁文件 ... 无效` / `无法读取`（`:204`、`:101`）。
- 篡改判定：改 `SKILL.md` → 「SHA-256 校验失败」；同时改 `SKILL.md` 与清单 `sha256` 而不改锁 → 「锁文件不一致」；改清单任一锁定字段 → 「锁文件不一致」；删锁记录 → 「未锁定」；删目录留锁 → stale lock；删整个锁文件 → 已安装目录「未锁定」；改锁内 `sha256` / 字段 → 「锁文件不一致」。均失败关闭。

### 审计 `skill-audit.jsonl`

- 只追加 JSON Lines；事件只有 `install` / `upgrade` / `remove` 三种；每条字段为 `ts`（UTC ISO-8601，`Z` 结尾，`datetime.now(timezone.utc)` 生成）、`event`、`name`、`version`、`source`、`sha256`；`upgrade` 额外带 `previous_version`（`_append_audit`，`:294-308`）。内置根现有记录：`install`，`name=code-review-checklist`、`version=1.0.0`、`sha256=5973e2...b7ef6`、`ts=2026-12-21T14:12:08.782764Z`。
- 每条以追加模式打开、写入一行 JSON 并 `flush` + `fsync`（`:305-308`）；没有修改 / 删除 / 读取审计的公开 API，`verify` / `list` 也不读取审计文件。因此审计是「只追加的变更记录」，不是防篡改日志（见「后果与限制」）。

## 边界与拒绝策略

### 拒绝矩阵

「报错前缀」为 `src/se/skills/__init__.py` 的 `SkillError` 原文前缀；未标文件名的行号均指该文件。启动 / 派发前还会被 `loader.py:239-240` 包成 `roles/<role>/role.yaml 校验失败：skills 校验失败：<原文>`。

| 类别 | 触发条件（示例） | 典型报错前缀（出处） | 发生阶段 |
| --- | --- | --- | --- |
| 未知技能 | 角色引用未安装技能；`resolve_skill` / `--name` 选择不存在的技能；`verify` 指定未安装名；catalog 未声明所选 name；upgrade / remove 目标不存在 | `未知 skill：... 未安装或不存在`（`:346`；CLI `cli:60-62`）；`本地清单 未声明 ...`（`:282`）；`未安装：无法升级 / 移除 ...`（`:379`、`:401`） | 启动 / 派发前 / 引用 / CLI |
| 同名冲突 | 重复 install（即使同版本同内容）；已安装根中目录名 ≠ 清单 name（如复制出的 `dup-skill-copy`）；catalog 重名；catalog 声明名 ≠ 来源清单名；`--name` / `upgrade` 请求名 ≠ 来源清单名；锁内重名；角色重复引用同名技能 | `同名冲突：skill '<name>' 已安装；升级请用 upgrade`（`:363-366`）；`同名冲突：'<dir>' != '<name>'`（`:238`）；`本地清单 name 非法或重复`（`:270-272`）；`本地清单 声明 ... 实际 ...`（`:285`）；`同名冲突：来源为 ...，请求 ...`（`:257`）；`skill 锁文件 name 非法或重复`（`:206-209`）；`roles/... 校验失败：skills 不得重复引用同名技能`（`loader.py:231-232`） | install / 发现 / 启动 / CLI |
| SHA-256 不符 | `SKILL.md` 字节被改；catalog 声明哈希与实际不符；清单哈希格式非法（非 64 位小写 hex） | `SHA-256 校验失败：<name> 期望 <expected> 实际 <actual>`（`:166-168`）；`SHA-256 校验失败：<name> 与本地清单声明不符`（`:290`）；`skill 清单 sha256 非法`（`:148`） | 安装 / 升级 / 发现 / 引用 / list / verify |
| 锁不一致 / 篡改 | 已安装清单与锁记录不同；锁条目多 / 少 / 改字段；锁重名或非法 name；锁 JSON 坏或 schema 错 | `锁文件不一致：<name> 的清单/SHA-256 不符`（`:241-244`）；`skill 锁文件 name 非法或重复`（`:206-209`）；`skill 锁文件 ... 无效`（`:204`）、`... 无法读取`（`:101`） | 发现 / 引用 / list / verify / install / upgrade |
| 缺少锁 / 未锁定 | 有技能目录但无锁记录；删锁记录；删整个锁文件；根不存在但锁非空；留锁删目录 | `未锁定：<name> 不在 skill-lock.json 中`（`:239-240`）；`skill 根不存在但存在锁记录`（`:228-229`）；`锁文件记录不存在目录：...`（`:246-248`） | 启动 / 派发前 / 发现 / 引用 / list / verify |
| 版本不兼容 | `se` 版本不满足 `compatibility`；子句非法 / 为空；`pyproject.toml` 缺失 | `不兼容：<name> 要求 se <spec>，当前 <current>`（`:94`）；`compatibility 子句非法`（`:91`）、`compatibility 为空`（`:86`）；缺 `pyproject.toml` 时抛 `OSError`（`:71-73`） | 清单解析 / 安装 / 升级 / 启动 / 派发前 |
| 角色不适用 | 引用技能的 `roles` 不含当前角色（如把 reviewer-only 的 builtin 挂给 pm） | `越权：<name> 不适用于角色 <role>（适用：...）`（`:322-326`） | 启动 / 派发前 / `resolve_skill(role=...)` |
| 能力越界 | 技能声明的 `capabilities` 不是角色 capabilities 的子集；清单含未知 / 重复能力；`roles` 为空 / 未知 / 重复 | `越权：<name> 需要 capabilities [...]，角色 <role> 不具备`（`:327-328`）；`未知能力：...`（`:111`）、`重复能力：...`（`:112`）；`未知或重复角色：...`（`:122`）、`roles 必须是非空数组`（`:117`） | 清单解析 / 引用 / 启动 / 派发前 |
| 非文本附件 | 技能目录含脚本 / 二进制 / 子目录 / 隐藏文件 / 符号链接；缺文件；`kind != "text"`；`SKILL.md` 非 UTF-8 或为空 | `文本型 skill 边界违规：<dir> 发现额外文件 [...]`（`:158`）；`文本型 skill 边界违规：不允许符号链接 ...`（`:236`）；`<dir> 缺 <filename>`（`:159-164`）；`kind 须为 'text'`（`:139`）；`不是 UTF-8` / `SKILL.md 为空`（`:170-173`） | 安装 / 升级 / 发现 / 引用 / 启动 / verify |
| 升级 / 移除语义 | 未安装就 upgrade / remove；同版本或降级；来源名称不符 | `未安装：无法升级 / 移除 ...`（`:379`、`:401`）；`升级必须提升版本：<name> <old> -> <new>`（`:382-385`）；`同名冲突：来源为 ...，请求 ...`（`:257`） | upgrade / remove |
| 清单 / 来源格式 | 清单缺字段、未知字段、`schema_version` 非 1、name / version / source / description 类型错；catalog 非 schema 1、空数组、条目字段多 / 少、path 缺失；来源不存在 / 不可读 | `skill 清单 字段错：未知 [...]，缺少 [...]`（`:136`）；`skill 清单 ... schema_version / kind / name / version / sha256 非法`（`:138-148`）；`本地清单 ... 无效`（`:266`）；`本地清单 条目字段错`（`:269`）；`本地清单 ... 缺少 path`（`:276`）；`本地来源不存在` / `本地来源无效`（`:254`、`:261`）；`... 无法读取`（`:101`） | 安装 / 升级 / 来源解析 |
| 空引用（非错误） | `role.skills == []` | 无——短路返回空元组、不读注册表（`loader.py:226-242`） | 启动 / 派发前 |

### 拒绝策略

- **失败关闭**：未知、冲突、哈希 / 锁不一致、不兼容、越权、非文本附件、格式错误一律抛出 `SkillError`（`ValueError` 子类，`:36-37`）；CLI 捕获后打印 `skill: ...` 到 stderr 并以 `1` 退出（`cli:89-91`）。不静默忽略、不「尽力而为」、不自动修复或删除未知内容。
- **不隐式覆盖 / 降级**：`install` 不覆盖同名技能（同版本重装也冲突）；`upgrade` 只升不降；`remove` 必须点名；`resolve_skill` / `load_roles` 只接受已安装、已锁定的技能。
- **不把声明当授权**：技能声明 `shell` 等能力不会获得它；`role.capabilities` 始终是唯一授权来源；技能永远不新增能力或工具。
- **空引用例外**：`skills: []` 不读取注册表、不要求锁存在（`loader.py:226-242`），这是 v1 兼容路径，不是放宽校验。

### 明确不做（Out of scope）

- 不做 HTTP marketplace、远程下载 / 远程 registry、包管理器、签名源 / 信任根 / 撤销列表。
- 不做执行沙箱、插件运行时或 MCP；不执行 `SKILL.md`，不允许脚本、二进制、子目录；技能不新增工具、不改变 `capabilities_to_claude_args` 等能力映射。
- 不做模型质量评估或在线 A/B。`tools/eval/code_review_skill_ab.py` 只是**离线、确定性的 prompt-coverage ablation**：用固定合成 diff 与规则化 reviewer 桩（只识别 prompt 中字面 `CR-01`..`CR-08` 与 diff 中 `AB150-*` 证据标记），比较 baseline reviewer prompt 与「baseline + 内置 SKILL.md 文本」的覆盖差异；它不调用模型、不联网、不含时钟 / 随机性，不是在线 benchmark，不能证明真实模型效果提升。
- 不做多版本共存、降级 / 回滚、跨文件事务、技能依赖解析、技能间组合约束、热加载、跨进程写锁、审计哈希链 / 签名。
- 后续若需要，建议分别立项：远程签名源与信任根；工具型 / 沙箱化技能（需独立能力模型）；多版本、事务化安装与回滚、防篡改审计；技能内容安全扫描与 prompt injection 防护；真实模型 A/B 评测；把技能文本接入规划系与 CLI 角色 prompt，并给规划路径 / 直接 `run_once()` 的预派发校验失败补终态处理。

## 后果与限制

- **收益**：离线可复现；安装 / 升级 / 移除有明确契约与审计；同名冲突、降级、篡改、越权、非文本附件在安装、启动或派发前失败关闭；`skills: []` 对 v1 行为零影响；首个内置审查清单让 `reviewer` 的审查产出更可追溯。
- **纯文本 ≠ 内容无害**：边界是「不执行、不加工具」，不是「内容安全」。`SKILL.md` 仍可能包含诱导性指令；注册表不做内容扫描，也不限制模型如何使用它。实际防护仍依赖角色能力边界（`reviewer` 为 direct 且零能力，没有 shell / 写工具）与对来源的信任；技能来源本身是信任前提。
- **`capabilities` 仅静态声明**：只用于「声明的需求 ⊆ 角色已授予能力」的检查，没有运行时隔离或强制；真正权限仍由 `role.capabilities` 经既有 adapter 映射决定。零能力技能的文本在角色引用后仍进入模型上下文。
- **锁与审计不是防篡改安全边界**：无签名，审计非哈希链且未被 `verify` / `list` 读取校验。同时能改写 `SKILL.md`、`skill.json` 与 `skill-lock.json` 的人可让三者重新自洽，`verify` 无法发现；能改 / 删审计文件的人可伪造或删除事件。它们防的是意外漂移、误改与无记录变更，不是对抗恶意管理员。
- **写入不是单一事务，也没有回滚**：`install` 的顺序是「stage → 换入目录 → 写锁 → 追加审计」，`upgrade` 是「删旧目录 → 换入 → 写锁 → 追加审计」，`remove` 是「删目录 → 写锁 → 追加审计」。候选 / 冲突 / 格式校验失败发生在写入之前，不会留下半安装技能、锁记录或审计事件；但 I/O 中途失败（磁盘满、权限、进程中断）可能留下「目录存在但未锁定」「锁指向已删除目录」「目录 / 锁已更新但审计少一条」「upgrade 中途旧版本已删」等状态。后续 `list` / `verify` / `resolve_skill` / `load_roles` 会以未锁定 / 锁不一致 / stale lock 失败关闭，不会静默报告成功，但需要人工重装或修复；`install` / `upgrade` / `remove` 之间也没有跨进程文件锁，按单写者使用。
- **版本锁只固定当前已安装的一个版本**：无多版本共存、无降级 / 回滚（回滚需重新安装旧版本）；`upgrade` 要求严格更高的 semver；无依赖解析、无自动更新；`catalog.json` 只是本地来源清单，不是市场。
- **根路径约定**：`se.skills` 默认根是 `paths.skills_dir` 相对 `_ROOT` 解析（`skills/__init__.py:30,64-68`）；`se.roles.load_roles` 则以「角色根的同级 `skills/`」为技能根（`loader.py:237`）。默认配置（`paths.roles_dir=roles`、`paths.skills_dir=skills`，`src/se/config/__init__.py:72-73`）下两者都指向仓库根 `skills/`；自定义 `paths.skills_dir` 或 CLI `--skills-dir` **不会**改变 `load_roles` 的技能根，反之自定义 `paths.roles_dir` 会连带改变 `load_roles` 查找技能的位置。`load_roles` 默认角色根见 `loader.py:90-92,306`。
- **启动校验只覆盖被引用技能**：`load_roles` 只解析 `role.yaml` 引用的技能；未被引用的已安装技能由 `se skill verify` / `se skill list` 显式校验。v1 八个角色均为 `skills: []`，因此默认 run 完全不读取注册表——内置技能已安装 / 锁定，但不影响任何既有 prompt，直到某个角色引用它。
- **技能文本送达范围（v1）**：`reviewer` 走 `system=role.prompt`（`orchestrator.py:2030,2057`），内置技能文本可送达；规划系 prompt 只取 `prompt.md` 标记块（`planning_prompts.py:64-82`），CLI 角色（coder / fixer）的 stdin prompt 由 `cli_agent.py:733-745` 单独构造，追加在 `Role.prompt` 末尾的技能文本在 v1 不会送达这两类角色——它们引用技能时只做校验，不产生提示词效果（后续接线）。
- **预派发失败的非编码路径终态**：`orchestrator.py:3124` 的 `load_roles()` 在置 `RUNNING` 前抛出，经 `run_to_completion` 的编码路径会被捕获并 `_fail`（`:671-675`）成 `failed` 并封存；规划路径的 `_run_planning_flow` 调用（`:624`）没有这层捕获，直接调用 `run_once()`（`:3079-3093`）也不经过 `run_to_completion`，异常会抛给调用方，磁盘上的 run 可能保持 `running` 且未封存（ticket 保持 `QUEUED`、无 `ticket_dispatched`）。拒绝派发本身成立，但这两条路径的终态收敛是已知缺口（后续补）。
- **兼容性只检查 `se` 版本**（仓库 `pyproject.toml`），不检查模型、harness 或 Python 版本；`load_roles` 每次派发的 `load_roles()` 是重新校验但不刷新 `_role_cache`（`orchestrator.py:1950-1954`），运行中合法升级技能后已缓存的 reviewer prompt 仍可能是旧版本文本。
- **发现只扫描目录**：`_discover` 跳过根级非目录项（`:233-235`），根级杂项文件不会被拒绝或清理；技能目录内部的额外文件才受「仅两个文件」约束。

## 验证

以下为在冻结代码上的实测（2026-12-21，worktree 根；Python 用 worktree `.venv\Scripts\python.exe`）：

- **内置清单 / 字节 / 哈希自检**：`skills/code-review-checklist/SKILL.md` 为 137 行、UTF-8、LF、无 BOM；SHA-256 为 `5973e24253cff85526785d1eecedffc504aa4fbc9b1f2888f4e0b0a2d5bb7ef6`；`skill.json`、`skills/catalog.json`、`skills/skill-lock.json` 三处 `sha256` 与该值一致；catalog 条目恰为 `{name,path,version,sha256}` 四字段；`skill.json` 的 `schema_version=1`、`kind="text"`、`name="code-review-checklist"`、`version="1.0.0"`、`source="builtin"`、`capabilities=[]`、`roles=["reviewer"]`、`compatibility=">=0.1.0 <1.0.0"`；`SKILL.md` 恰含 `CR-01`..`CR-08` 八个控制项，判定规则为「无未解决 BLOCKING 才 PASSED，否则 NOT_CONFIRMED」（`SKILL.md:98-103`）；八个 `roles/*/role.yaml` 的 `skills` 均为 `[]`。
- **仓库根 CLI**：
  - `python -m se skill list` → `code-review-checklist@1.0.0 sha256=5973e24253cff85526785d1eecedffc504aa4fbc9b1f2888f4e0b0a2d5bb7ef6 roles=reviewer`，退出 `0`。
  - `python -m se skill verify` → `verified code-review-checklist@1.0.0 sha256=... roles=reviewer` + `OK 1 skill(s) verified`，退出 `0`。
- **验收测试**：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_skills_acceptance.py tests/unit/test_skills_wiring.py --no-header -p no:cacheprovider` → `105 passed`（102 + 3）。`test_skills_acceptance.py` 只经公开入口（`se.skills`、`se.roles.load_roles`、`se.runtime.planning_request`、`se.cli.main`），覆盖本地目录 / catalog 安装、`list`、`resolve_skill`、`upgrade`、`remove`、锁 / 审计 / 哈希、同名 / 未知 / 越权 / 不兼容 / 非文本附件、CLI 退出码与 stderr、`skills: []` v1 回归，以及 `load_roles(root=...)` 对未知技能、角色不适用、能力越界、篡改、缺锁、重复清单名、额外可执行文件、不兼容、重复引用的拒绝。
- **接线测试**（`tests/unit/test_skills_wiring.py`）：`:51-69` 在临时 roles 中为 `reviewer` 启用内置技能后跑完一次离线 `se.run`，reviewer 票 `status=DONE` 且 `system` 含 `code-review-checklist`、`CR-01`、`CR-08`，而仓库 `roles/reviewer/role.yaml` 仍为 `skills: []`；`:72-133` 启动后篡改被 coder 引用的 `SKILL.md`，`orchestrator.run_once()` 抛 `ValueError`（含 `SHA-256`），执行器调用次数为 `0`、ticket 保持 `QUEUED`、事件中无 `ticket_dispatched`；`:136-154` 连续运行 `tools/eval/code_review_skill_ab.py` 两次，stdout 一致且退出 `0`，`delta=1.0`、7/7 finding 命中、`limitations` 含「NOT an online model-quality benchmark」。
- **临时根 CLI 冒烟**（`--skills-dir <tmp>`，不触碰仓库 `skills/`）：从 `skills/catalog.json` 安装退出 `0`；`list` / `verify code-review-checklist` 退出 `0`；同名重装退出 `1`；向已安装 `SKILL.md` 追加字节后 `verify` 退出 `1`；对已篡改根执行 `remove` 退出 `1`（保持失败关闭）。审计生命周期（`install` → `upgrade` 带 `previous_version` → `remove`）由上述验收测试覆盖。
- **离线 A/B**：`python tools/eval/code_review_skill_ab.py` 连续两次运行的 stdout 字节一致、退出 `0`；输出 `kind="deterministic prompt-coverage ablation"`，baseline `0/7`（`score=0.0`，`PASSED`）→ enabled `7/7`（`score=1.0`，`delta=1.0`，`NOT_CONFIRMED`），enabled 的 `controls` 为 `CR-01`..`CR-08`，`limitations` 明确写明「不是在线模型质量基准」。该结果只验证**提示词覆盖**与确定性，不代表真实模型会遵循清单，也不构成质量结论。
- **尚未在本 ADR 中声称已验证的**：规划路径与直接 `run_once()` 在预派发失败后的 run 终态自动收敛（拒绝派发、ticket 保持 `QUEUED`、无 `ticket_dispatched` 已由接线测试验证；「自动 `failed` 并封存」未覆盖，属已知缺口，见「后果与限制」）、CLI / 规划角色的技能文本送达（v1 未接线，内置技能只面向 reviewer）、真实模型审查质量（不在范围）。
