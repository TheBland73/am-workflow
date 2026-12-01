# specs/ —— 机器可读的对外契约

预留位置。放**源**，不放生成物。这里的东西被代码消费，被 CI 校验。

```
specs/
├─ openapi/openapi.json       由 FastAPI 导出，CI 比对，前端 types 由此生成
├─ events/*.json              SSE 事件 schema（run_status/node_token/gate_pending…）
├─ workflows/                 流程模板（现 templates/*.json 迁入）
├─ acceptance/                黄金用例：正常跑完 / 被驳回一次 / kill -9 恢复
└─ fixtures/                  测试素材（现 backend/tests/fixtures 迁入）
```

为什么模板也算契约：模板决定图的形状，图的形状决定 harness 的输入。
它一旦随手改，`GraphSpec` 的哈希就漂移，双跑比对失去意义。

规则：
- `specs/` 下的文件改动必须在 PR 描述里说明兼容性影响；
- 生成物（`packages/ts/contracts/types/`）不得手改，改 `specs/` 或后端模型后重新生成；
- 每个 schema 带版本号，破坏性变更要升版本而不是原地改。
