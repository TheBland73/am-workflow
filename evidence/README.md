# 过程资产：证据记录规范

状态：现行 ｜ 校准基线：`b0125a2`

这里放**可被外部复核**的交付证据：一条记录 = 一次真实命令的执行回执 + 可独立 apply 的
patch + 人写的结论。目录结构与校验规则来自 `docs/refactor/plans/04-过程资产.md` §3.1–§3.6。

## 1. 什么时候该产一条记录

- 演示 / 验收跑完一轮（`scripts/e2e_demo.py --auto --demo-reject`）；
- 一次会改变门禁、契约或结构的 PR 合入前；
- 一次结构例外收紧、基线抬升（patch 就是被改的 `specs/*.txt`）。

**不为凑数造证据**：没有真实执行过的 run 不写记录；`expected_exit_code` 与实际不符时
删记录，不改数字（计划 §7）。每条记录钉住一个 commit，历史只追加、不改写。

## 2. 目录与五件套

```
evidence/
  README.md                       # 本文件：规范与索引说明
  bundle.json                     # 顶层索引：只记目录 + 两个聚合 SHA（只追加）
  <YYYY-MM-DD>/<topic>/
    README.md                     # 人写结论段；其余由记录器生成
    receipt.json                  # 机器回执：退出码、耗时、run/gates/usage/files SHA
    <topic>-<6hex>.patch          # git diff 原文；在钉住的 commit 上可独立 apply
    改动前-*.png / 改动后-*.png   # 仅 UI 相关记录需要
    bundle.json                   # 记录根目录索引：最后写，覆盖 receipt 自身 SHA
```

| 件 | 谁写 | 谁读 |
| --- | --- | --- |
| `README.md` | `tools/evidence_record.py` 写；结论由人通过 `--conclusion` 给出 | 评审、老师、后来的 agent |
| `receipt.json` | 记录器 | `tools/evidence_check.py` 闸 1/3 |
| `*.patch` | 记录器（`git diff HEAD` 或 `--patch`） | 任何人 `git apply` 复核 |
| `*.png` | 人放进 `--screenshot` | 评审看 UI 差异 |
| `bundle.json` | 记录器（最后写） | 校验器闸 3 |
| 顶层 `bundle.json` | 记录器追加 | 校验器闸 3 |

单条记录 ≤ 6 MiB、≤ 40 个文件；截图单张 ≤ 800 KB，没有 UI 改动的记录不放 png。
原始 `stdout/stderr` 全文不入库，只存摘要哈希（`stdout_sha256`）与末 40 行
（`stderr_tail`）。

## 3. 三层单向 SHA

1. `receipt.files[]` 只覆盖 README / patch / png，**不含 `receipt.json` 自身**；
   `receipt.root_sha256` = 对 `files[]` 按 path 排序后 `path + "\0" + sha256 + "\n"` 的 SHA-256。
2. 记录根 `bundle.json` 的 `files[]` 再加上 `receipt.json`，`root_sha256` 用同一算法；
   `receipt_sha256` 钉住回执文件本身。
3. 顶层 `evidence/bundle.json` 只记 `dir / root_sha256 / bundle_sha256 / verified_at`。

任一层被改都会在闸 3 露馅。`receipt.files` 最少 2 项（README + patch）：计划 §3.4 的
schema 写 `minItems: 3`，但 §3.5 的无截图示例只有 2 项，落地按实际形态取 2。

不是每个可复核动作都产生 run：`tools/doc_drift.py --json` 只读报告、`structure_audit --strict`
只读审计都属于「非 run 记录」。这类记录用 `--no-run` 生成，回执里没有 `run` 字段
（计划 §3.4 的 required 列表本来就不含 `run`），README 写「运行：无」。命令、退出码、
patch 与三层 SHA 的规则不变。

## 4. 三闸与退出码

```powershell
# 全量、含 patch apply（提交前）
.\.venv\Scripts\python.exe tools\evidence_check.py --all

# 本地增量：只查 git diff 命中的记录目录（CI 固定用 --all）
.\.venv\Scripts\python.exe tools\evidence_check.py --changed

# 单条 / 机读 / 自检
.\.venv\Scripts\python.exe tools\evidence_check.py --record evidence\2026-12-08\<topic>
.\.venv\Scripts\python.exe tools\evidence_check.py --json
.\.venv\Scripts\python.exe tools\evidence_check.py --self-test
```

| 闸 | 判定 | 失败退出码 |
| --- | --- | --- |
| 1 结论↔退出码 | `结论：通过` ⇔ `exit_code == expected_exit_code`；`结论：失败（预期红）` ⇔ 非 0；`复跑：` 的 argv 与 `receipt.command.argv` 归一化后相等，`cd <dir>` 与 `receipt.command.cwd` 一致 | 1 |
| 2 patch 可独立 apply | 在 `receipt.git.commit` 上开临时 worktree，`git apply --check --whitespace=nowarn`；patch 含 CRLF 直接失败 | 3 |
| 3 SHA 自洽 + 顶层索引 | 重算 `files[]` / `root_sha256` / `bundle_sha256`；顶层索引缺条目 | 1（内容不符）/ 4（schema 或索引缺条目） |

其它退出码：`0` 全绿；`2` 参数/目录缺失；`5` 仅 `--self-test` 自身失效。
**闸 1 是硬规则**：README 写「通过」而回执退出码非 0 的记录，删掉重做，不改回执。
`覆盖 AC：` 也不是自由文本：`evidence_check` 校验它的 id/status 与 `receipt.ac` 完全一致；
`acceptance_check` 要求每条 required AC 的 `evidence_packages[]` 指向真实证据包，且包内已把
该 AC 记为 `passed`、`exit_code == 0`。批量跑 `pytest -q` 的历史记录可以继续写
`覆盖 AC：无`（它们没有逐条跑 AC 探针）；AC 级覆盖由专门的验收证据包提供（如
`evidence/2026-12-10/acceptance-sdlc-v1`），并在 `specs/acceptance/*.json` 的
`evidence_packages[]` 绑定，不回写历史记录。

`--self-test` 会在临时目录造一条最小合法记录，再篡改 1 字节；**返回 1 表示校验器按预期
捕获了篡改**，返回 5 表示校验器被架空。

## 5. 记录器用法

```powershell
# 1) 跑完一轮演示后，从后端拉快照并记录（patch 默认取 git diff HEAD）
.\.venv\Scripts\python.exe tools\evidence_record.py `
    --run-id <run_id> --topic e2e-reject-rework --conclusion 通过 `
    --exit-code 0 --duration-ms 41230 `
    --command "..\.venv\Scripts\python.exe scripts/e2e_demo.py --auto --demo-reject"

# 2) 只改文档/规格时，用现成 patch + 离线快照
.\.venv\Scripts\python.exe tools\evidence_record.py `
    --snapshot run.json --topic baseline-ratchet --conclusion 通过 --patch changes.patch `
    --command "python tools/test_count_guard.py --update" --network none

# 3) 有 UI 改动时补截图（文件名必须是 改动前-*.png / 改动后-*.png）
--screenshot 改动前-gate.png --screenshot 改动后-gate.png
```

**结论由人给、由工具写字节**：传 `--conclusion 通过` 或 `--conclusion 失败（预期红）`。
不要在记录生成后再手改 README——那会让 `files[]` 的 SHA 失配，闸 3 直接红；如果当时传了
`待填写`，换一个 topic 重新记录（快照可先用 `--snapshot` 存好）。
记录器不替你执行被记录的命令：退出码、耗时、stdout/stderr 由调用方实测传入。
`git diff HEAD` **不含未跟踪文件**；记录新增文件时先 `git add -N`，或用 `--patch` 传入完整 diff。

## 6. 入库与体积

- `evidence/` **入库**（否则交付方看不到证据）；`runs/`、`data/`、`logs/` 仍不入库。
- `.gitattributes` 固定 `*.patch text eol=lf`、`*.png binary`；Windows 的 CRLF 会让闸 2
  永远 apply 失败。
- 体积超标时把大文件移到 `evidence/_archive/` 并 gitignore，保留 receipt/bundle
  （SHA 仍可校验）。

## 7. 顶层封盘

`evidence/` 是第 9 个顶层目录，`pyproject.toml` 的 `max_top_level_dirs = 9` 已用满：
**此后新增顶层目录必须先合并或删除一个，并写 ADR**。见 `docs/refs/naming.md` §1 的体量行
与 `AGENTS.md` 的红线。

## 8. 明确不做

- 不把 `evidence/` 塞进 `docs_check` 的扫描面：历史记录不背状态行与引用校验的债。
- 不复制 17_group3 的 1000+ 文件体量，只借「记录构成 + 三闸 + 顶层索引」三件结构。
- 不为每次 commit 产记录；粒度是 run 与里程碑 PR。
- 不引外部系统：全部是 `.venv` 里的 Python 脚本，离线可跑。
- 不放宽既有门禁阈值；`evidence_check` 只能加，不能替 `docs_check` / `structure_audit` /
  `test_count_guard` 做判定。

## 9. 待落地

S10 只交付机制；首批 3 条真实记录（`e2e_demo --demo-reject`、`doc_drift --json`、结构例外
收紧）在 S11 落盘，届时顶层 `bundle.json` 的 `records` 不再为空。
