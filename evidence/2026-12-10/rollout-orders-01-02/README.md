结论：通过
复跑：cd backend && AM_GATE_LEDGER=on AM_VERIFY_PROBE=on ../.venv/Scripts/python.exe -m pytest -q tests/test_e2e_demo_script.py tests/test_gate_judge.py tests/test_gates.py tests/test_gate_actions.py tests/test_gate_decisions.py tests/test_verify_probe.py tests/test_verify_probe_e2e.py
覆盖 AC：无
复核：2026-12-10（复核时改为当天）

# rollout-orders-01-02

- 记录：`2026-12-10/rollout-orders-01-02`
- 运行：无（非 run 记录，如只读报告或结构审计）
- 钉住 commit：`bf5b192`
- 记录生成：`tools/evidence_record.py`；结论行由人填。

## 逐开关明细（order 1–2）

按轮落盘理由：本记录覆盖 order 1–2。两条门控命令钉在同一真实运行基线 `bf5b192` 上（order 1 的 pipeline 已完成于此；order 2 的契约隔离修复提交 `6afd731` 紧随其后）。evidence 闸 1 要求一条记录只绑定一组 `argv`/`cwd`，闸 2 只在一个 commit 上 apply patch；18 个开关横跨 `bf5b192`/`8ee05be`/`01f397d` 三个真实运行基线，单条 18 行无法诚实钉住一个 commit，pipeline 又是多进程编排、没有单一可复跑 argv。故按「一轮一个真实门控 argv」落 3 条记录，18 行逐开关明细全量保留。pipeline 行的命令列是**按 `continue-rollout.js` 模板重建的命令**，不冒充原始实测 argv。

| order | 开关 | 旧→目标 | 门控命令(argv) | 前置/env | 退出码 | run id | 日期 | e2e 范围/结果 | 日志/清理 | 备注 |
| ---: | --- | --- | --- | --- | ---: | --- | --- | --- | --- | --- |
| 1 | `AM_GATE_LEDGER` | shadow → on | 重建命令（continue-rollout.js 模板 + 端口 8200）：`cd backend && <累计 env> AM_DATA_DIR=data/rollout/0-AM_GATE_LEDGER AM_RUNS_DIR=runs/rollout/0-AM_GATE_LEDGER ../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8200`，随后 `../.venv/Scripts/python.exe scripts/e2e_demo.py --base http://127.0.0.1:8200/api --auto --demo-reject --idea "做一个待办清单" --timeout 600` | `AM_GATE_LEDGER=on` + 独立 `AM_DATA_DIR`/`AM_RUNS_DIR` | 0 | `df15b3cf63af` | 2026-12-10 | 完整 pipeline（mock provider，`--demo-reject`）；run `finished`、`error=None`、delivery 阶段收尾 | `runs/rollout-logs/0-AM_GATE_LEDGER.log`；backend/mock 按 PID 回收，8200/8100 无 LISTENING 残留 | 首轮 solve-three-issues 模板执行；argv 为重建，非原始实测 argv |
| 2 | `AM_VERIFY_PROBE` | shadow → on | `cd backend && AM_GATE_LEDGER=on AM_VERIFY_PROBE=on ../.venv/Scripts/python.exe -m pytest -q tests/test_e2e_demo_script.py tests/test_gate_judge.py tests/test_gates.py tests/test_gate_actions.py tests/test_gate_decisions.py tests/test_verify_probe.py tests/test_verify_probe_e2e.py` | `AM_GATE_LEDGER=on AM_VERIFY_PROBE=on`；`test_gate_judge.py` 的 autouse fixture 继续 pin `verify_probe=shadow`，on 模式由 `test_verify_probe_e2e.py` 覆盖 | 0 | 无（pytest-only） | 2026-12-10 | pytest 7 个文件；复跑 `83 passed in 24.04s`；首跑为 `12 failed, 71 passed`，由 `6afd731` 的 autouse fixture 做契约隔离后转绿 | `runs/rollout-logs/2-AM_VERIFY_PROBE.rerun.log`（exit 0）与 `.rerun.exit`；未启动外部后端/mock，无端口残留 | 结论以真实复跑日志为准；首跑失败日志 `1-AM_VERIFY_PROBE.log` 保留但不得用作通过依据 |

## 谁读它

| 文件 | 谁读它 |
| --- | --- |
| `README.md` | 评审先读结论与复跑命令 |
| `receipt.json` | `tools/evidence_check.py` 闸 1/3 |
| `*.patch` | 在 `bf5b192` 上 `git apply --check`（闸 2） |
