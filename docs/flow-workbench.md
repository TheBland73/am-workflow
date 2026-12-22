# 工作流模块：图、树与检查器（#100）

本页说明步骤 11 / V2-11 的运行内工作流视图。模块只经 `src/ui/src/modules/index.ts` 注册进通用运行工作台，不直接依赖应用壳或绕过注册表。

## 入口与导航

- 运行路由 `/runs/:runId`（以及历史别名 `/run/:runId`）内，侧栏出现“流程”入口；工作台通过 `?tab=flow.flow` 直达。
- `view=graph|tree` 控制当前视图；选中对象写入 `node` 查询参数。兼容 `?ticket=T2.2` 并规范化为 `ticket:T2.2`。
- 图/树/检查器共享同一选中状态；浏览器前进、后退和硬刷新恢复同一选中对象。未知引用显示“未找到节点”，不会静默改选其他对象。

## 图视图

- 节点和依赖边只来自权威 `graph` 投影；节点状态只显示 `state.tasks` 同名项的权威状态，缺少映射时如实显示“未记录”，不按节点类型猜测成功。
- 支持指针居中缩放、空白平移、节点选择和指针拖拽；拖拽后只经受控 `PUT /api/runs/:id/layout` 持久化 `viewport` 与节点坐标，绝不回写 `graph.json` 或 `state.json`。
- 布局写入失败保留内存中的本次位置并显示可重试提示；封存 run 为只读，拖拽不产生写请求；服务端在 `manifest.json` 缺失、损坏或封存时拒绝写入并保留原布局字节。
- 未识别的节点类型保留原始类型文本并降级展示；小图和窄屏仍可访问。

## 树视图与检查器

- 树使用可访问 `tree`/`treeitem` 语义，按任务项、票、尝试与依赖分组，支持展开/收起、上下左右/Home/End 与 Enter；外部节点或票意图会自动展开祖先并聚焦检查器。
- 检查器是独立 `aside`，按选中对象显示权威状态、原始类型/角色、所属任务项、依赖/被依赖、尝试与结果、审查/合并、允许修改范围及证据入口。票和尝试显示自身对象，并附上关联任务上下文，不被父任务覆盖。
- 缺失、未知和坏形态字段明确显示“未记录”或“未识别”；文件路径存在不作为成功证据。
- 证据/时间线定位生成稳定意图 URL（`tab=timeline&view=timeline.evidence&...`），但时间线模块尚未接入；当前页明确说明未执行跳转，不留下死链。

## 证据截图

以下均由独立验收脚本在真实 Chromium/CDP 中从构建产物截取：

![工作流图视图](assets/flow-workbench-graph.png)

![节点检查器](assets/flow-workbench-inspector.png)

![结构化树与票检查器](assets/flow-workbench-tree.png)

![权威 RUNNING 状态映射后的图](assets/flow-workbench-graph-running.png)

## 复现

```powershell
cd D:\Project\SE\.se\worktrees\100
npm --prefix src/ui run build
Push-Location src/ui
npm test -- --run
Pop-Location
$env:NO_COLOR='1'; $env:PYTHONUTF8='1'
uv run --no-sync python tools/verify/ticket_100.py
```

独立脚本 `tools/verify/ticket_100.py` 覆盖聚焦契约测试、真实 `app-service` 的布局 HTTP 边界（有效保存、非法值、封存、损坏 manifest）以及真实浏览器交互（9 节点/10 带标签边、检查器、前进后退、刷新、树键盘、缺失引用、权威状态、证据意图）。其源码由独立 verify-author 维护；实现方未改断言。

## 已知边界

- 时间线接收端属于后续步骤；当前只输出意图并明确提示。
- 图形布局没有引入第三方图库；自动布局是确定性的网格摆放，避免新增依赖。
- 浏览器验收使用临时真实 run 目录与真实本地服务；没有访问公网或外部服务。
