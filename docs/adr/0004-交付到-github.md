# ADR-0004 交付到 GitHub：一条分支、一个 PR、一个 release

状态：现行 ｜ 校准基线：`99269bc`

## 背景

链路最后一步是「产出实际结果」。当前 `delivery` 节点只是 `agent.task` + `config.artifact=changelog`：让模型写一份汇总文档，代码改动留在 run workspace 里，用户看不到、也 review 不了。

三件事实决定了这一层必须由代码做、不能交给模型：

1. **git 状态不能靠模型叙述**。谁提交、提到哪条分支、有没有 PR，模型只能复述，不能保证。
2. **凭据不能进日志**。`GITHUB_PAT` 在环境里；把 token 拼进命令行的写法会被 `ps`、错误消息、`set -x` 抄进事件流。
3. **PR 与 release 是外部系统的状态**，重复调用要幂等（同一条分支再推一次不该炸，PR 已存在应复用而不是报错）。

## 决策

1. **交付由 `engine/github_delivery.py` 做**，`delivery` 节点通过 `runners/delivery.py` 调用它；模型只负责 `changelog` 正文，交付证据由代码采集后附在正文末尾。
2. **一次运行一条分支**：`delivery/<run_id>`（可用 `repo_branch` 覆盖），基分支缺省 `main`。
3. **只 push，不改远程历史**：`git push <url> HEAD:refs/heads/<branch>`；`--force` 只在显式配置 `repo_force` 时加。
4. **PR 幂等**：`POST /pulls` 返回 422 且消息含 `already exists` 时，`GET /pulls?head=owner:branch` 复用已有 PR；复用与新建都在结果里标注。
5. **release 幂等**：tag 用 `delivery-<run_id>`（可覆盖），422 时复用已有 release；asset 由 `zip -x` 跳过 `.git/__pycache__/node_modules` 等目录，文件名带 tag。
6. **凭据只走环境变量**：`GITHUB_PAT`（可用 `config.delivery.token_env` 换名），通过 `git -c http.<url>.extraheader="AUTHORIZATION: basic <b64>"` 注入；token 不写进 argv、不进工件、不进事件。
7. **仓库由运行配置指定**：`config.delivery.repo_url`（`owner/name`、https、`git@`、带 `.git` 四种写法都认），缺省读环境变量 `AM_DELIVERY_REPO`；两者都没有就跳过交付，并在日志里说明「没配交付仓库」。
8. **工作区可在建 run 时播种**：`config.delivery.repo_url` 存在时，`run_create` 用 `seed_workspace()` 把仓库 `--depth 1` 克隆进 run workspace，agent 在真实代码上改。
9. **失败即致命**：交付失败（token 缺失、非 GitHub 主机、工作区为空、PR 403、release 资产读不到）一律 `NodeFailureError(fatal=True)`，让这次运行在 `delivery` 处停下并留下原因，而不是产出一份「已完成」的 changelog。

## 被否掉的方案

- **让模型执行 git 命令**：工具执行不属于模型职责，且无法保证 token 不进日志。
- **直推 `main`**：破坏「分支 + PR」的人工 review 面，也无法在一个运行失败后干净回滚。
- **只产 bundle 文件**：用户拿不到可点的 PR 与可下载的 release，链路结论无法验证。
- **把交付写进 harness**：harness 是节点执行适配器，交付是业务结果，落在 `engine/`。

## 后果

- `changelog` 工件末尾固定带一节「交付证据（系统采集）」：远端、基分支、分支地址、PR 编号、release 地址、HEAD sha。
- 交付失败会让运行 `failed`，需要在真实 GitHub 上手工清理半成品分支（幂等推送会覆盖同名分支）。
- `run_create` 多一次网络克隆；离线环境下必须不配 `repo_url`，否则建 run 就失败（错误码 `delivery`）。
- 事件流多一条 `node_log`（交付结果摘要），不含 token。

## 判据

1. `pytest backend/tests/test_github_delivery.py` 全绿（地址解析、缺 token、token 不进 argv、PR 复用、403 提示、`publish` 步骤顺序、`make_release=False`、资产打包跳过缓存、证据渲染）。
2. 不配 `repo_url` 时运行照常完成，`changelog` 里没有交付证据一节。
3. 配了 `repo_url` 的真机冒烟：分支出现在远端、PR 可打开、release 有 asset，`changelog` 与 GitHub 上的编号一致。

## 不做什么

- 不做 fork、不做跨仓库同步、不做 GitHub Enterprise 的自定义 API 根。
- 不管理仓库本身（建仓库、改分支保护仍走人工）。
- 不在运行中做增量推送（一次运行结束后推一次）。
