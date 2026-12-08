# 模块地图：要改 X 去哪

状态：现行 ｜ 校准基线：`8d6334e`

| 模块 | 路径 | 改它先读 |
| --- | --- | --- |
| API 层 | `backend/app/api/` | `docs/architecture/01-系统总览.md`、`docs/guides/03-工程约定.md` |
| 引擎与编排 | `backend/app/engine/orchestrator/` | `docs/architecture/02-运行模型.md` |
| 角色与节点 | `backend/app/engine/roles/`、`backend/app/engine/node_types/` | `docs/architecture/04-节点与角色体系.md` |
| 会议 | `backend/app/meeting/` | `docs/architecture/03-会议式流程.md` |
| 数据与迁移 | `backend/app/db/models/` | `docs/architecture/02-运行模型.md`、`docs/guides/03-工程约定.md` §1-2 |
| 模型与供应商 | `backend/app/llm/` | `docs/guides/01-本地开发与运维.md` |
| 前端 | `frontend/src/` | `docs/guides/03-工程约定.md` §3、`frontend/src/ui/mac/tokens.css` |
| 工具与守卫 | `tools/` | `docs/guides/02-测试与质量门.md`、`docs/refs/naming.md` |

两条最常用的命令：

```powershell
am.cmd start
backend\scripts\e2e_demo.py --auto --demo-reject
```

完整事实源索引见 `docs/README.md`。
