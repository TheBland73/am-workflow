# 离线演示：本机假 provider

`tools/fake_provider.py` 是一个本机假 Anthropic Messages 端点，从
`tools/verify/ticket_15.py` 内嵌的假 provider 抽出。它把每个
`POST /v1/messages` 变成一个由 `se.runtime.PlanningExecutor` 生成的确定性
文档 payload，因此不需要联网、不需要真实 API key（G-33「假模型提供方」）。

## 终端 A：启动假 provider（前台常驻）

```powershell
uv run python tools/fake_provider.py --port 41998
```

输出：

```text
listening on http://127.0.0.1:41998
```

每收到一次请求打印一行 `REQUEST POST /v1/messages task_id=...`；Ctrl+C 退出。

## 结构化运行与人工待办场景（步骤 18）

同一个离线端点还支持 `DirectModelExecutor` 的结构化请求：当系统提示携带
JSON Schema 时，按 schema 字段返回讨论发言、目标快照、规划文档、评审结论
和评价复核，不访问网络、不读取真实凭据。默认 `--scenario clean`。

```powershell
uv run python tools/fake_provider.py --port 41998 --scenario owner-decision
```

`owner-decision` 让第一轮评价的需求席产出一条阻断性的
`owner_decision` 发现，运行因此真实停在“等待人工”；其他席位/轮次保持干净。
自动端到端由 `src/desktop/e2e/harness.mjs` 选空闲回环端口并拉起同一脚本，
不占用固定 41998。作者修订回复（`part_content` / `author_response`）未扩展；
桌面端到端走的是“带条件接受”，不伪造退回重生成。编排规则未为测试改动。

## 终端 B：跑一次离线 run

```powershell
$env:SE_PROVIDER="1"
$env:ANTHROPIC_BASE_URL="http://127.0.0.1:41998"
$env:ANTHROPIC_API_KEY="test"
uv run se run --idea "做一个待办清单"
```

最后一行是 run-id。`SE_PROVIDER=1` 是显式开关（D-092）；只设置
`ANTHROPIC_BASE_URL` 不会让 `se.run` 使用 `DirectModelExecutor`。

## 实测（2026-12-14）

终端 A：

```text
listening on http://127.0.0.1:41998
REQUEST POST /v1/messages task_id=P-DISCUSSION
REQUEST POST /v1/messages task_id=P-PROPOSAL
REQUEST POST /v1/messages task_id=P-REQUIREMENT
REQUEST POST /v1/messages task_id=P-SPEC
REQUEST POST /v1/messages task_id=P-DESIGN
REQUEST POST /v1/messages task_id=P-TEST
REQUEST POST /v1/messages task_id=P-TASK
```

终端 B：`20261214T020753819571Z-19eb0792`（用上面的原样命令复跑；更早一次
`20261214T020458994420Z-71cb2565` 结果相同）。该 run `status=completed`，
54 条事件、8 个 artifact。若宿主环境同时设置了 `ANTHROPIC_AUTH_TOKEN`，
SDK 会打印一行提示但仍使用 `ANTHROPIC_API_KEY`，不影响本地演示。

## 已知差异（不在本工具修复）

同一次 run 的 `state.json.tasks` 为 7 条（仅规划任务），
`graph.json.tasks` 为 8 条（多出 `T1.1`）。这是 #15c 要修的缺陷；
这里只记录，不在演示工具里改。
