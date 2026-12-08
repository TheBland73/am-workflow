# 前端路由与样式

状态：现行 ｜ 校准基线：`8d6334e`

触发条件：新增页面、改路由、改样式体系。前端只有一套外壳和一套令牌，第二套就是事故。

## 1. 页面注册双改

新增页面要同时改两处：

1. `frontend/src/App.tsx:31~page` 的路径分派；
2. `frontend/src/ui/mac/nav.ts:24~NAV_GROUPS` 的侧栏条目。

只改 `App.tsx`：URL 能打开，但侧栏没有入口；只改 `nav.ts`：点了跳到兜底 `/plans`。
深链页面（如 `/runs/:id`）可以不上侧栏，但必须在 `page()` 里显式分派，不能靠兜底。

**后果**：页面「进不去」——不是构建红，而是用户找不到入口，回归时最容易被漏掉。

## 2. 设计令牌唯一真相

颜色、间距、圆角、阴影只从 `frontend/src/ui/mac/tokens.css:7~mc-root` 取。页面 CSS 只引用
`--mc-*` 变量，不新建第二套设计系统、不写死十六进制色值。

**后果**：深色/浅色对比度漂移；`tools/css_prefix_guard.py` 会拦类名前缀，但拦不住写死的
颜色，最终靠 review。

## 3. SSE 只走 streams.ts

浏览器端只允许 `frontend/src/api/client/streams.ts:6~subscribeRun` 与
`frontend/src/api/client/streams.ts:44~subscribePlan` 创建 `EventSource`。页面不要自己
`new EventSource`：终态事件关闭连接、`since` 游标、额外事件名这三件事都在这里统一处理。

**后果**：自建连接不会在 `run_finished` 后关闭，浏览器无限重连并重放整段历史。

## 4. 状态文案集中

run 状态的文案与 tone 在 `frontend/src/ui/mac/run-format.ts:3~STATUS_LABEL`；页面直接引用，
不要各写一份。组会阶段的 `pending / waiting_rework` 等是另一套词汇，允许留在域内共享层
`frontend/src/pages/group/shared.ts:99~STATUS_LABEL`（结构审计的既有例外）。

**后果**：同一个 `waiting_human` 在两个页面显示两种中文，用户以为状态不同。

## 5. API 只经 api/client

页面与组件只从 `frontend/src/api/client/*` 取数据；`BASE`、错误包装、超时与类型都在
`frontend/src/api/client/core.ts:5~BASE` 统一。不要在页面里直接 `fetch` 后端路径。

**后果**：错误处理与 base path 各写一套，prod 部署到子路径时页面静默失败。

## 6. 页面外壳不重复造

每页自带 `Shell + PageHeader`，路由层不再套一层 `<Routes>`（见 `frontend/src/App.tsx:31~page`
上方的注释）。新增页面沿用现有外壳，不要新建布局容器或第二套导航。

**后果**：面包屑 `CrumbProvider` 挂载层级错位，页面读不到上下文，表现为面包屑空白。
