# 模块注册表：两份示例模块与扩展指南

`sample-alpha` 与 `sample-beta` 是两张没有业务依赖的样张，用来证明：新增内置模块只需在 `src/ui/src/modules/` 下放入自己的清单和视图，再登记到模块汇总入口；应用壳、注册表实现与其他模块都不用改。

本步只把它们接入评审入口 `?suite=builtin`。正式产品入口 `src/ui/src/main.tsx`、Electron 启动路径和旧业务页面保持原状。两份样张只在浏览器内存中计数和切换提示，不读取文件、不请求后端。

## 复现

在仓库根目录运行：

```powershell
npm --prefix src/ui run build
npm --prefix src/ui test -- --run src/__tests__/ticket_91_module_demo.test.tsx src/__tests__/ticket_89_shell_registry.test.tsx
npx --prefix src/ui tsc --noEmit
npm --prefix src/ui run preview:shell
```

打开 <http://127.0.0.1:5188/?suite=builtin>，默认落在「示例 Alpha」。不加 `?suite=builtin` 时仍是 [应用壳评审预览](shell-preview.md) 的夹具数据；可用 `&theme=dark` 或页眉按钮切换外观。若 5188 已被占用，先执行 `npm --prefix src/ui run preview:shell` 的构建部分，再在 `src/ui` 下用 `npx vite preview --config vite.shell.config.ts --port 5191 --strictPort` 复用构建产物。

入口与检查点：

- 聚合清单：`src/ui/src/modules/index.ts` 只做静态导入并导出 `builtInModules`。
- 样张：`src/ui/src/modules/sample-alpha/`、`src/ui/src/modules/sample-beta/` 各有 `manifest.ts` 与一个视图文件；清单用 `lazy(() => import(...))`，模块顶层没有请求、存储或文件操作。
- 评审宿主：`src/ui/src/preview-shell-main.tsx:26-39` 按 `suite` 选择注册表并校验；`?suite=builtin` 把 `builtInModules` 交给通用 `AppShell`，初始位置指向 `sample-alpha.home`。
- 契约测试：`src/ui/src/__tests__/ticket_91_module_demo.test.tsx` 覆盖稳定顺序、懒组件、同一外壳切换、局部状态隔离、两个命令真实执行后的通知、单个视图崩溃隔离及依赖边界。

手动观察顺序：

1. 打开页面后看左侧「资源库」自动出现两个条目，默认选中 Alpha。打开浏览器 Network 面板并按 JS 过滤：首屏只请求共享壳包和 `AlphaView-*.js`，没有 `BetaView-*.js`。
2. 点「记录一次 Alpha 操作」，本地计数到 1，右下出现通知。点「前往示例 Beta」或侧栏 Beta：外壳元素不重建，才发出 `BetaView-*.js` 请求；Alpha 视图卸载，其本地计数不带到 Beta。
3. Beta 的「切换 Beta 样张提示」只改自己的 A/B 提示。按 `Ctrl+K`，搜「验收标记」，执行唯一匹配的命令，出现「示例 Beta 已记下验收标记」；再切回 Alpha，计数从 0 开始。
4. 再按 `Ctrl+K`，搜「Alpha」，执行「示例 Alpha：发送就绪提示」，出现「示例 Alpha 已就绪」，当前视图不变。
5. 视图崩溃隔离在契约测试里用故障组件注入验证：只有当前内容区出现 `role="alert"`，侧栏、命令入口和 Beta 仍可使用，切回 Alpha 才再次看到错误。

## 真实构建样张

以下截图来自 Chrome 158 无头模式加载生产预览构建，1440 × 1050 视口、减少动态效果，按上述交互操作后由 DevTools Protocol 原样截取，未拼接或后期调色。浅色与深色为同一入口的 Alpha；第三张为切到 Beta 并执行其命令后的状态。

| Alpha 浅色 | Alpha 深色 | Beta 浅色 |
| --- | --- | --- |
| ![示例 Alpha 浅色](assets/shell-91-alpha-light.png) | ![示例 Alpha 深色](assets/shell-91-alpha-dark.png) | ![示例 Beta 浅色与命令通知](assets/shell-91-beta-light.png) |

## 以后新增内置模块

1. 新建 `src/ui/src/modules/<module-id>/`。在 `manifest.ts` 中从 `../../core/registry` 只导入类型 `ModuleManifest`，声明全局唯一的 `id`、视图、导航和所需能力。把 `lazy(() => import("./<View>"))` 放在模块顶层，让构建按视图拆包；视图接收 `ModuleSurfaceProps`，需要反馈时调用 `context.notify(...)`，需要跳转时调用 `context.navigate(...)`。
2. 在 `src/ui/src/modules/index.ts` 静态导入该清单并放入 `builtInModules` 数组。需要控制展示先后就设置不同的 `order`；现有分组为 `run`、`library`、`settings`。注册表校验会拒绝重复模块、视图、命令或检查器 id，以及引用不存在能力的贡献。
3. 让宿主继续通过 `validateRegistry({ modules: builtInModules, capabilities })` 构造注册表并交给 `AppShell`。当前评审的内置套件已经从汇总自动取数，新增普通模块不用改那里。若新模块声明了 `requires`，宿主必须提供对应能力；当前两张样张的 `requires` 都是空数组。

不需要改：`src/ui/src/shell/`、`src/ui/src/core/registry/`、`src/ui/src/shared/ui/`、其他模块目录、既有测试夹具或旧业务。需要避免：在壳里按模块 id 写特判、让一个示例导入另一个样张的视图或状态、在清单导入时发送请求或写文件、把局部页面状态提升到壳里。若将来需要新的导航分组、检查器懒加载或跨模块状态协议，那是注册表契约的新工单，不属于本扩展路径。
