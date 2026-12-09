结论：通过
复跑：cd . && .venv\Scripts\python.exe tools\doc_drift.py --runs-root logs/e2e-s11/runs --db logs/e2e-s11/data/am.db --json
覆盖 AC：无
复核：2026-12-08（复核时改为当天）

# doc-drift-report

- 记录：`2026-12-08/doc-drift-report`
- 运行：无（非 run 记录，如只读报告或结构审计）
- 钉住 commit：`b0125a2`
- 记录生成：`tools/evidence_record.py`；结论行由人填。

## 谁读它

| 文件 | 谁读它 |
| --- | --- |
| `README.md` | 评审先读结论与复跑命令 |
| `receipt.json` | `tools/evidence_check.py` 闸 1/3 |
| `*.patch` | 在 `b0125a2` 上 `git apply --check`（闸 2） |
