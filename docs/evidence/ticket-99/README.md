# 步骤 12 / #99 证据时间线与只读证据文件

本目录是 `feat/99-timeline-evidence` 的真实浏览器验收截图。界面数据来自临时运行目录、本机 `app-service` HTTP 与真实 `RunStore`，不是用 DOM 或接口桩画出的静态样张。

## 实现边界与复现入口

- **注册与视图**：`src/ui/src/modules/evidence/manifest.ts:5` 注册唯一的 `evidence` 运行模块；`src/ui/src/modules/index.ts:22` 只把它加入现有运行模块顺序。`src/ui/src/modules/evidence/EvidenceView.tsx:146` 监听跨模块定位意图，并只从同一个 `RunDataPort`／`RunStore` 取得运行、事件和数据。
- **确认账本**：`src/ui/src/modules/evidence/model.ts:317` 只把服务端分页里的行与 `RunStore` 的已确认序号及同序原始事件对齐。未确认、坏行、重复、未知事件类型与其他运行的事件不混入已确认列表，数量在 `model.ts:39` 单独核算；`model.ts:135` 对未知类型保留原始类型且不猜状态。
- **有界读取**：`src/ui/src/core/run/types.ts:80-81` 为只读端口增加事件页和文件预览方法；`src/ui/src/core/run/http-port.ts:169,182` 只调用白名单 HTTP 接口。`src/shared/app-contract.ts:137-138` 限定预览最大 65,536 字节、事件页最大 32,768 字节；`src/ui/server/app-service.ts` 保留路径、限额与只读边界。
- **时间线**：`src/ui/src/modules/evidence/useEventPages.ts:81` 使用字节可定位事件页向前翻历史；`src/ui/src/modules/evidence/TimelineView.tsx:136` 呈现筛选结果，`:156-201` 管理阅读位置。URL 自身拥有筛选、焦点与文件状态，刷新和前进后退恢复；滚动或阅读时不被刷新或新事件抢走位置。
- **证据文件**：`src/ui/src/modules/evidence/FilesView.tsx:161-189` 只在白名单路径读取预览并把内容按文本展示；`:241-275` 列出受控类别、目录与文件，分别呈现加载、截断、二进制、不可解码、缺失或损坏，不把未知条目变成成功。
- **跨模块定位**：`src/ui/src/core/run/navigation.ts:21-31` 定义可取消定位事件；时间线/证据页的定位遵循同一 URL 形状。评价定位切到真实 `evaluation` 页面并携带规范化的轮次参数；已挂载的流程模块接收任务、工单和节点定位，尚无接收者时以明确提示为准，不静默吞掉意图。

## 截图与观察重点

以下文件均为本目录下真实 Chromium/CDP 截图：

- [时间线浅色](99-timeline-light.png)：已确认事件、未识别事件类型、筛选栏，以及未确认／坏行／重复／其他运行的独立计数。
- [时间线深色](99-timeline-dark.png)：同一运行内容在深色主题下的布局、对比与可读性。
- [未确认事件提示](99-timeline-unconfirmed-notice.png)：1256×1240 真实视口；标题“事件时间线”、计数、筛选、未知事件原文与底部“有 2 条未确认事件”同时可见。此图只扩大真实视口以容纳顶部和底部，不裁剪或拼贴图片。
- [证据文件浅色](99-evidence-artifact-light.png) 与 [证据文件深色](99-evidence-artifact-dark.png)：白名单文件的目录、只读预览、批准文档徽章与安全文本呈现。
- [评价档案跨模块落点](99-evaluation-jump-light.png)：从运行内定位切到真实评价档案，验证 `evaluationId`／`round=1`、当前轮与浅色主题均生效。

## 独立验收与复现

从仓库根目录执行：

```powershell
npm --prefix src/ui run build
uv run --no-sync ruff check tools/verify/ticket_99.py
uv run --no-sync ruff format --check tools/verify/ticket_99.py
uv run --no-sync python tools/verify/ticket_99.py
```

独立验收脚本 `tools/verify/ticket_99.py`（2281 行，SHA-256 `d9d63929cbc5ee1a8e94961a08f6ce498c710ee862836ff9b44adffb4089538c`）由另一名作者维护，实现方只运行、未修改断言。最终全量运行输出：

```text
[gate] npm --prefix src/ui run build -> exit 0 (1.4s)
[ticket_99] app-service pid=47692 upstream=http://127.0.0.1:11770 gateway=http://127.0.0.1:11771
[verify] console.error 记录 0 条（仅诊断，不据此判红）
PASS #99 evidence verify: 200 assertions; screenshots=6; HTTP observations=982; evidence=D:\Project\SE\.se\ctx\99\verify-20261223-012136
PASS scenarios: registration/URL, confirmed/unknown/edge counts, filters/restore, deep/external locate, all evidence categories, HTML safety, doc tri-state, truncation/binary/missing, real evaluation jump, pagination fault/retry/anchor, new-event non-steal, read-only zero writes.
```

它覆盖注册表、URL 与按钮交互、确认账本对齐、所有显式计数、未知事件、深链、旧页失败保留和重试、新事件不抢滚动、文档三态、截断／二进制／缺失、恶意 HTML 文本化、评价跨模块跳转、流程定位以及磁盘字节不变性。按 D-098，脚本作者另做了变异验证：只临时改构建产物 `EvidenceView-B86tm92a.js` 的标题，`--skip-build` 返回退出码 1，输出 `1 failed / 198 assertions; 982 HTTP observations`；随后恢复原字节并核对 SHA-256，再完整构建运行得到上面的 `200 assertions` 全绿。产品源文件没有被变异或改写。

## 截图 SHA-256

```text
62c936aa8cb152d6074d092e460b8e1b3bb49ca39c1f40dbe8e72eb89f78310b  99-evaluation-jump-light.png
e7ade2af00fe04b70442559c98ad0c09a223f7cf9c67d24e6c7c836c1bab4cdb  99-evidence-artifact-dark.png
3161eca18d7d40c1123bc4e5997c17bda487608dc547eaab08513387b646f5e0  99-evidence-artifact-light.png
5ace3ead8d87f6ad33891a6c24358aa03267fdbd1f5e244c400ad8f913585c07  99-timeline-dark.png
0e40360df4b530875427acf6c3c04460d3c3a16c506ab333fed168c252749cd2  99-timeline-light.png
357bc99ebc2198f6c56d28b8d4b183b5db4a45450c7e57680d61e4fd9599cbe8  99-timeline-unconfirmed-notice.png
```

## 范围边界

本票只交付步骤 12。上一步已落地的评价档案与流程模块保持原职责；工作流 intent 只有在实际注册并接受定位时才视为成功，未挂载或目标非法会给出可诊断提示。桌面集成门禁覆盖真实网页壳与原生打包，未在本次新增移动端产品界面。
