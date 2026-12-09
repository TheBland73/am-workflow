结论：通过
复跑：cd backend && ..\.venv\Scripts\python.exe -m pytest -q
覆盖 AC：无
复核：2026-12-09（复核时改为当天）

# s14-rollback-retry

- 记录：`2026-12-09/s14-rollback-retry`
- 运行：无（非 run 记录，如只读报告或结构审计）
- 钉住 commit：`b0125a2`
- 记录生成：`tools/evidence_record.py`；结论行由人填。

## 谁读它

| 文件 | 谁读它 |
| --- | --- |
| `README.md` | 评审先读结论与复跑命令 |
| `receipt.json` | `tools/evidence_check.py` 闸 1/3 |
| `*.patch` | 在 `b0125a2` 上 `git apply --check`（闸 2） |
