结论：通过
复跑：cd backend && ../.venv/Scripts/python.exe scripts/e2e_demo.py --base http://127.0.0.1:8098/api --auto --demo-reject --idea 做一个待办清单
覆盖 AC：无
复核：2026-12-09（复核时改为当天）

# e2e-off-all-switches

- 记录：`2026-12-09/e2e-off-all-switches`
- 运行：`2485800cf8c4`（finished）
- 钉住 commit：`f91e99a`
- 记录生成：`tools/evidence_record.py`；结论行由人填。

## 谁读它

| 文件 | 谁读它 |
| --- | --- |
| `README.md` | 评审先读结论与复跑命令 |
| `receipt.json` | `tools/evidence_check.py` 闸 1/3 |
| `*.patch` | 在 `f91e99a` 上 `git apply --check`（闸 2） |
