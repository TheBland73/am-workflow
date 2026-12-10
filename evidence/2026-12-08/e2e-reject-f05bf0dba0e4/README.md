结论：通过
复跑：cd backend && D:\Project\SoftwareProj\TeamWk\am-workflow\.venv\Scripts\python.exe scripts/e2e_demo.py --auto --demo-reject --timeout 900
覆盖 AC：无
复核：2026-12-08（复核时改为当天）

# e2e-reject-f05bf0dba0e4

- 记录：`2026-12-08/e2e-reject-f05bf0dba0e4`
- 运行：`f05bf0dba0e4`（finished）
- 钉住 commit：`b0125a2`
- 记录生成：`tools/evidence_record.py`；结论行由人填。

## 谁读它

| 文件 | 谁读它 |
| --- | --- |
| `README.md` | 评审先读结论与复跑命令 |
| `receipt.json` | `tools/evidence_check.py` 闸 1/3 |
| `*.patch` | 在 `b0125a2` 上 `git apply --check`（闸 2） |
