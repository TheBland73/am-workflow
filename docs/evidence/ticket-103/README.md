# 工单 #103 · 首页真实渲染截图

三张图由 `capture-home.mjs` 生成：启动真实的本机应用服务（真实回环 HTTP、会话 Cookie、真实环境探测、经 `/api/runs` 读取临时 run 目录），在不替换生产 UI 的前提下用真实 Chromium 渲染构建产物 `src/ui/dist`，截取整页。

## 截图

| 文件 | 场景 | 尺寸 | SHA-256 |
| --- | --- | --- | --- |
| `103-home-light.png` | 浅色、4 条不同状态的运行（含 `NEEDS_HUMAN`） | 1440 × 1316 | `1207B355A046CC25C7E320523822B33C892F5FF2BFB9A8B27128B431DB4F6F7D` |
| `103-home-dark.png` | 深色、同一组 4 条运行 | 1440 × 1316 | `A9E38CA1E28261EB577509959B6F2455289378B44373C96EBFC0CB90DB268A7E` |
| `103-home-empty-light.png` | 浅色、临时 run 目录为空 | 1440 × 1227 | `AEB73F3488CB0F929B29143A441DA9FE5EF8CFC30C20EC78C5F08791B6E8C286` |

## 复现

从仓库根目录执行（需要 Node 24 与本机 Chrome 或 Edge；其他位置可设 `CHROME_PATH`）：

```powershell
npm --prefix src/ui run build
node docs/evidence/ticket-103/capture-home.mjs
```

脚本在 `.se/ctx/103/capture/`（git 忽略）下创建隔离的临时 runs、用户数据与浏览器配置目录，不读写正式 run 目录。输出应包含：

```text
[light] screenshot -> ...\103-home-light.png (1440x1316); rows=4; env="✓结果有效"
[dark] screenshot -> ...\103-home-dark.png (1440x1316); rows=4; env="✓结果有效"
[empty-light] screenshot -> ...\103-home-empty-light.png (1440x1227); rows=0; env="✓结果有效"
DONE ticket-103 screenshots
```

## 证据边界

- 运行记录来自临时 run 目录中的 `manifest.json` / `state.json`，经真实应用服务 `/api/runs` 返回；不是页面内演示数组。
- 环境区展示的是截图时本机真实探测结果（本次 `ready`，模型凭据为 `warning`），因此截图中的完成时间/最近刷新时间会随复现时间变化，PNG 字节哈希也可能不同；版式与内容由固定夹具保证。
- 截图为只读首页视觉证据：监督器端口用只读夹具声明 `resumeExistingRun=false`、`terminateProcessTree=true`，用于观察能力行与空的后台摘要。真实能力的继续/停止、鉴权失败、超时及摘要错误降级由 `src/ui/src/__tests__/ticket_103_home.test.tsx` 与独立验证脚本覆盖，不由截图单独证明。
- 页面截图不含任何凭据或密钥；模型凭据检查只报告警告状态。
