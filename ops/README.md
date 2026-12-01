# ops/ —— 部署与运维

预留位置。放「怎么跑起来」的东西，不放业务代码。

计划内容：

```
ops/
├─ requirements/{api,worker,dev}.txt   从 backend/requirements.txt 拆出
├─ docker/{Dockerfile.api,Dockerfile.web}
├─ compose.yaml                        api + worker + 可选 redis
└─ launcher/                           现有 AM-Workflow.bat / am.cmd 的逻辑
```

迁移原则：
- 依赖清单按**部署单元**拆，不按"后端需要什么"混在一起；
- 镜像构建上下文指向仓库根，`COPY packages/ backend/`，避免重复安装；
- 启动器脚本保持现有双击可用，只把内部逻辑换成 `tools/am.mjs`。
