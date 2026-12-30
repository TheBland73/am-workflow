# Ticket #102 · 启动向导视觉证据

这两张图用于核对启动向导的排版、长文案换行、结果卡信息层级与确认弹窗焦点可见性。截图在 1440px 宽的 Chromium 视口中，以**固定预检夹具**渲染真实的 `StartView` 组件与真实样式；不是对真实项目检查结果的声称，也不代替独立脚本对真实 HTTP、预检与启动路径的验收。

| 文件 | 场景 | SHA-256 |
| --- | --- | --- |
| `102-preflight-ready-light.png` | 已完成预检：项目可继续，其中 `tools` 行为黄色注意项，其余行为绿色通过项；想法区已填写。 | `875046e0bd03786b47745c674b19fe0db2d9260fdad791668512e1cdcb6ded25` |
| `102-confirm-modal-light.png` | 点击“开始运行”后的确认层：展示项目路径、原始想法、“返回修改”和“确认开始”，背景被遮罩。 | `8312cc340aa4e5963b320bc1c861313052b132405d8147a2658d5dcd566ffdae` |

截图是临时的 Vite 渲染夹具完成后的原件移除后的静态文件，生产源码不依赖该夹具。要复现相同场景，应使用真实 `src/ui/src/modules/start/StartView.tsx` 与 `start.css`，传入与图中一致的 `PreflightResult`（`ready: true`，`tools` 为 `warn`，其余为 `pass`），再按“开始运行”打开确认层。运行时交互、键盘焦点、真实预检与 HTTP 行为以 `tools/verify/ticket_102.py` 的独立验收日志为准。


## 独立验收与变异记录

- 独立脚本：`tools/verify/ticket_102.py`（`verify-author-102` 编写；最终 1643 行，SHA-256 `6D831D2B0BC62A9242343817D04BAD6B3EDD47FEA289E7CD6DF0BE35BE0E262E`）。正常全量运行退出码 0：`PASS #102 verify: 99 checks green`。
- 变异对照：临时将 `StartView.tsx:543` 的 `disabled={!canStart}` 改为 `disabled={!canStart && false}`，脚本退出码 1：`FAIL L1302: 预检阻塞时“开始运行”按钮 disabled`，`FAIL #102 verify: 1 failed / 96 checks`；随后恢复原始字节（SHA-256 `0A1E52765E0735D2D67B08DDF30A6FB4D203880F3A2B817F622DACA8EA98A085`）并再次全量通过。详见 `DEVLOG.md` 的 #102 记录。
- 预览文件：`102-preflight-ready-light.png`、`102-confirm-modal-light.png`（均位于本目录）。