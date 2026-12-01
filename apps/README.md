# apps/ —— 可部署单元

预留位置。判定标准只有一条：**能不能独立启动**。

| 目录 | 进程 | 现状 | 迁入时机 |
|---|---|---|---|
| `api/` | FastAPI（HTTP + SSE） | 内容在 `backend/app` | P4 |
| `web/` | Vite + React 静态站 | 内容在 `frontend/src` | P6 |
| `worker/` | 独立执行进程 | 未拆分，当前与 api 同进程 | P5 之后（换芯后才有意义） |

`worker/` 现在不存在不是缺陷：单进程下 harness 就是协程池。
只有在需要「api 重启不影响正在跑的 run」时才拆，届时 `apps/api` 与 `apps/worker`
共用 `packages/py/*`，差异仅在入口装配。

约定：
- `apps/*` 里**不放业务规则**，只做装配与协议转换（HTTP/SSE/静态资源）。
- 每个 app 一个 `main.py`（或 `index.tsx`），读 `core.settings`，不自己造配置。
- 前端产物由 `apps/api` 在启动时托管（保持现有单端口行为）。
