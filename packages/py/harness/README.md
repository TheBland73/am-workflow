# am-harness —— 执行内核边界

## 它是什么

「把一张编译好的图跑完」的能力。**不是**业务逻辑层。

## 它不是什么（边界写在这里，防止日后膨胀）

| 不该做的事 | 该在哪 |
|---|---|
| 校验 EARS、编号章节、验收条数 | `artifacts/validate` |
| 判断评审 blocker 是否阻塞 | `meetings/protocols/review` |
| 决定「哪些节点要重跑」 | `planning/impact_analyzer` |
| 生成工件正文 | `roles/handlers` + `llm` |
| 决定门能不能放行 | `engine/gates` → 将来 `domains/gates` |
| 写工件、算版本号 | `artifacts/docstore` |

## 它必须保证的三件事

1. **幂等**：同一 `(run_id, node_id, attempt_no)` 重入不产生两份工件。
2. **不持有业务判断**：同样的图 + 同样的输入，换任何 harness 实现，结论必须一致。
3. **只回传指针**：`NodeResult` 里没有工件正文，只有 kind + version。

## 当前实现

```
am_harness/
├─ registry.py        单内核开关（AM_KERNEL=legacy|langgraph，缺省 langgraph）
├─ legacy.py          包装 app.engine.runners.execute_node（行为逐字等价）
├─ langgraph.py       LangGraph 实现（逐节点 + 门挂起；可选依赖，缺包即抛错）
└─ langgraph_graph.py 图执行层（GraphSpec → DAG；super-step 并发 + 失败即止）
```

`langgraph_graph.py` 只做调度：前向边（`flow`/`parallel`/`join`）算依赖，`dispatch` 用
`Send` 把同一批可跑的节点扇出成一个 super-step，`work` 跑单点后回灌状态；任一节点
`failed`/`cancelled` 就停止派发。`rework`/`reject`/`approve` 不参与排序（返工由门与失败
回流决定）。重试退避、预算、门挂起、落库仍留在旧内核，不在这层。

## 为什么先做这一层

因为它是唯一能同时满足三件事的做法：

- **domains 可以先写**：有契约就能写用例与测试替身，不必等新内核
- **新内核已经接上**：缺省就是 `langgraph`，`legacy` 只剩显式回退开关；双跑只留在包内
  测试里当对账尺（P0-1 之后产品路径只有一个内核，按 run 的灰度已删）
- **删除旧内核变成删一个文件**：`legacy.py` 删掉，`app/engine` 整体退役

## 验证方式

```bash
python -c "from am_harness import kernel_name; print(kernel_name())"
```

装了 `langgraph` 后 `get_harness('langgraph')` 能构造出实例，但没注入 `node_impl` 时
执行会抛 `HarnessError`（不静默返回空结果）——这是**预期行为**，
不是 bug：预留接口的验收标准就是「调用即明确失败，而不是静默成功」。
