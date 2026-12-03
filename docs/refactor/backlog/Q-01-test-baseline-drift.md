状态：已完成 ｜ 校准基线：`68225bb`

# Q-01 测试基线已漂移（983 vs 1053）

## 现在卡在哪

`specs/test-baseline.txt` 里写的是 **983**，而 `99269bc` 上实际收集到 **1053** 个用例（含 `W4-03` 那条分支新增的 4 例）。差 70 例，一路绿灯没人发现。

原因在守卫本身：

- `tools/test_count_guard.py:119` 只在 `current < baseline` 时报失败；
- `:127` 对 `current > baseline` 只打印提示（"--update 可抬高基线"），不失败。

于是"加用例忘了更新基线"永远不会被拦——而这正是基线存在的意义之一（防止有人批量删用例时把数字一起改小，也防止把新增用例真当基线记录）。

## 为什么非做不可

基线现在是**陈旧且乐观**的：它只保证"不少于 983"。如果哪天有人删掉 60 个用例又同时改了基线，`--strict` 依然全绿。守卫的实际约束力已经比宣称的弱。

## 怎么做

1. 先 `cd backend; python ..\tools\test_count_guard.py --update`，把基线抬到当前真实值（1053）。
2. 改逻辑：`current > baseline` 时**失败**并给出"要么补 `--update`、要么解释为什么多"的提示；同时保留一个 `--allow-growth` 开关给"批量新增用例"的分支用（CI 里不传）。
3. 更新 `docs/guides/02-测试与质量门.md` 里"用例数不减"那段的表述，写清"漂移两个方向都拦"。

## 验收

- 本地构造三种情形各跑一次：相等（通过）、少 1（失败）、多 1（失败/需 `--allow-growth`）。
- `cd backend; python ..\tools\test_count_guard.py --update` 后基线文件内容等于 `pytest --collect-only -q` 的行数。
- CI `guards` job 仍绿（它跑的是不带参数的那条）。

## 不做

- 不把基线改成"按文件分别计数"——维护成本高，收益低。
- 不引入覆盖率门槛（那是 `Q-02` 的事，后端还没到那一步）。

## 风险

`current > baseline` 直接失败会让"分批合入、每批都加用例"的流程每次都要 `--update`，容易变成机械操作而失去警觉。折中：失败信息里必须打印**差值与新增用例所在的文件**，让人一眼看出多的是不是自己这批加的。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `tools/test_count_guard.py`
  - `specs/test-baseline.txt`
  - `docs/guides/02-测试与质量门.md`

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不改成按文件分别计数
- 不在 CI 里传 `--allow-growth`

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
| `cd backend; python ..\tools\test_count_guard.py` | 相等时通过 |
| `手动删一条用例后再跑` | 失败并打印差值与该文件的用例归属 |
| `cd backend; python ..\tools\test_count_guard.py --update` | 基线被写成当前真实值 |

回报里要写：三种情形的实际输出、基线从多少改到多少。
