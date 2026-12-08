# 负面红线（只减不增）

状态：现行 ｜ 校准基线：`8d6334e`

- **main 随时可构建、可启动、可演示**：`am.cmd start` 能起、`am.cmd url` 能打开、`e2e_demo.py --auto --demo-reject` 能跑完一轮；发现红灯先合修复 PR，再做新功能。
- **测试是交付证据**：修 bug 必须带回归用例；不为按钮文案、静态常量、mock 调用次数写测试；一个不变量写一条。
- **单进程单 SQLite**：不加 `uvicorn --workers`、不多进程写 SQLite、不换 Postgres；编排器、信号量、SSE、内存态都绑在单进程上。
- **只听 `127.0.0.1`**：无认证 / CSRF / 限流；不改造成对外服务。
- **阈值只升不降**：`specs/test-baseline.txt` 只升；`specs/structure-exceptions.txt` 不加新行、续期必须重写理由；`pyproject.toml` 与 `backend/ruff.toml` 的阈值不放宽。
- **状态集封闭**：Run 七态、Plan 九态各自独立，不新增、不交叉复用。
- **契约面四处同改**：新配置项 → `config.py` + `docs/guides/01-本地开发与运维.md` 的变量表；新事件 → `emit` 点 + 前端 reducer/类型 + 测试 + 文档；新节点类型 → handler + 模板 + 前端图标/文案 + 测试；新路由 → `main.py` + 前端 `api/types` + OpenAPI 快照。
- **不入库**：`data/`、`runs/`、`logs/`、`.env`、`secret.key`、任何 token。
- **零信息量命名禁止**：`common` / `utils` / `shared` / `misc` / `helpers`；体量与顶层目录判据见 `docs/refs/naming.md`。
- **不改别人的工作区**：用户没要求就不 `commit` / `push`；不 `checkout -- .`、不全局格式化、不"顺手"重构无关模块。
