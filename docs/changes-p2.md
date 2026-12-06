状态：已完成 ｜ 校准基线：97cca01

> **历史流水，不作为行动依据。**

# P2 批次改动记录（AM-Workflow 补强 v1）

- 批次：P2（P2-1 verify 可插拔注册表 / P2-2 build_android / P2-3 返工语义 / P2-4 无出口恢复环防护）
- 前置：P0、P1 批次全绿（见 `docs/changes-p0.md`、`docs/changes-p1.md`）
- 批次收尾状态：全量 `1309 passed in 408.29s`，本批次 0 failed

---

## P2-1 verify 可插拔注册表 + artifact_check

**【任务】** `verify_adapters={python,node,go,java}` 注册表 + `artifact_check`（manifest 声明的 zip/bin/apk/dir 必须真实存在非空）。

**【改动】**
- `backend/app/engine/verify_adapters.py`：`VerifyAdapter`(:44) 描述符（name / evidence / command / marker）；`register_adapter`(:150) 允许后续插适配器；`detect_adapter`(:173) 一次性探测返回 **一个** 适配器（不存在「试一遍失败再试下一个」）；`command_for`(:187)；`snapshot`(:199) 输出可用探测依据；`artifact_check`(:212) 校验声明产物。
- `backend/app/engine/runners/verify.py:159 _check_delivery`：manifest 声明的相对路径经 `_resolve_declarations`(:186-207) 落到工作区绝对路径，再交 `artifact_check`；缺失/空文件/空目录一律 `NodeFailureError(fatal=True)`。

**【为什么】** 硬编码单一命令 + 没有产物复核，等于「命令退出码 0 就算交付成功」。注册表让新增技术栈只加一个适配器、不改调度；artifact_check 把「声称产出了」变成「磁盘上真的有」。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_verify_adapters.py tests/test_verify_detect.py -q -p no:cacheprovider
```

**【验收输出】** 42 passed（26 + 16）。

**【真实运行证据】** run `44cb52a881fa`：manifest 声明三件套但工作区没有 → `package` 连续失败并熔断（见 P2-4）。

**【回归】** 全量 `1309 passed`。

**【越界检查】** 只新增 `verify_adapters.py`；`verify.py` 白名单内。

---

## P2-2 build_android 节点

**【任务】** `build_android` 节点（默认 `enabled_when:{"platform":"android"}`）：`npx cap sync android && ./gradlew assembleDebug`，产物 `app/build/outputs/apk/debug/app-debug.apk`，`aapt dump badging` / `apkanalyzer manifest print` 校验并输出 `artifacts/apk_manifest.json`；无 SDK 必须 `skipped` 且写明缺哪个组件。

**【改动】**
- 新增 `backend/app/engine/android.py`：`APK_REL`(:35) 固定产物路径；`platform_gate`(:44) 处理 `enabled_when`；`detect_toolchain`(:82) 探测 `ANDROID_SDK_ROOT` / `android/` / gradle；`run_build` 末尾生成 `apk_manifest.json`。
- 节点定义在 `templates/sdlc_workflow_release.json`：`build_android`（`{"mode":"build_android","platform":"android"}`），经 `backend/app/engine/runners/verify.py:36 _MODE_TARGETS` 路由到 `android.run_build`。

**【为什么】** Android 交付物不是「跑完命令」就算数，必须有能被 `aapt` 解析的 APK。环境缺 SDK 时判 skipped 并点名（而不是 failed 卡住整条流水线，也不是 warn 后当成功）——这符合规格「无 SDK 必须 skipped 且写明缺哪个组件」。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_android_build.py -q -p no:cacheprovider
```

**【验收输出】** 11 passed。

**【真实运行证据】** run `81cb0ff91dff` 的 `build_android` 节点 done(attempts=1)，summary：
```
build_android 跳过：缺少 ANDROID_SDK_ROOT、android/
```

**【回归】** 全量 `1309 passed`。

**【越界检查】** 新增 `android.py` + `test_android_build.py`；未改既有节点类型与 executor 白名单（复用 `verify.command` + `config.mode`）。

---

## P2-3 返工语义（fix 节点）

**【任务】** verify 失败插 `fix_<task_uid>` 节点（deps=[verify]，assignee=dev），prompt 前缀固定「【失败证据】<命令>输出（截断 4000 字）…【要求】只修复最小改动…复跑贴结果」；修好回流 verify；连续 2 次失败 → 升级门，升级门必须终止（failed）。

**【改动】**
- 新增 `backend/app/engine/orchestrator/repair.py`：`EVIDENCE_HEAD="【失败证据】"`/`OUTPUT_LIMIT=4000`/`FIX_PREFIX="fix_"`/`REPAIR_ESCALATE_AFTER=2`；`fix_prompt`(:82) 拼装失败证据与最小改动要求（超长截断并标注）；`open_repair`(:156) 建 fix 节点并接依赖；`is_verify_node`(:101)/`collect_evidence`(:111)/`affected_task_uids`(:134)/`error_code`(:69)/`repair_extra`(:258)。
- `backend/app/engine/orchestrator/failures.py`：verify 失败不原地重试；先 `open_repair` 建 fix 节点再回流；升级门 payload 带 `fix_history` + `evidence`。（行号对应当次取证时的文件；该文件已由 `0f26674` 按职责拆分，现行位置是 `failures_flow.py:290` 的 retry 判定与 `:318-327` 的 verify 返工分支、`:355-372` 的升级门载荷）
- 依赖方向：`verify.deps += fix_<task_uid>`（写成 `fix → verify` 会造成调度死锁）。

**【为什么】** 失败后原地重试同一个 dev 节点，等于让模型在缺少错误现场的情况下重猜。把失败输出塞进新节点的 prompt，返工才有依据；「返工 2 次不行就交人」避免无限自动重试烧钱。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_repair_flow.py -q -p no:cacheprovider
```

**【验收输出】** 9 passed。

**【覆盖说明（如实记录）】** 真实 run 里 `verify` 均一次通过，fix 节点路径由 `tests/test_repair_flow.py` 覆盖（构造 verify 失败 → 断言建 `fix_<task_uid>`、名字/依赖方向/证据截断 4000 字、二次失败转升级门）。不谎称真实 run 里跑过 fix 节点。

**【回归】** 全量 `1309 passed`（含 `test_orchestrator_*` 既有套件）。

**【越界检查】** `failures.py` 白名单内；`repair.py` 新增。

---

## P2-4 无出口恢复环防护

**【任务】** 同一 `error_code` 连续 3 次升级 → 直接 failed 并冻结现场（保存 workspace + 最后输出），禁止再 `request_gate`。

**【改动】**
- `backend/app/engine/orchestrator/failures.py`：`_ESCALATION_LIMIT = 3`；`_bump_escalation_streak` 把 streak 持久化到 `Node.config_json["escalation_streak"]`（重启不归零）；`_circuit_open` 达阈值 → `_freeze_scene` + `_set_run("failed")` + `scene_frozen` 事件，且门调用点前置检查拒绝再开门；冻结落 `runs/<run_id>/frozen/<node_key>-attempt<n>/`（`MANIFEST.jsonl` / `FREEZE.json` / `<node_key>-last-output.txt`）。以上行号对应当次取证时的 805 行版本（`0f26674` 已把它拆到 `failures_flow.py`：`_ESCALATION_LIMIT:30`、`_freeze_scene:160`、`_bump_escalation_streak:189`、`_circuit_open:234`），四处门调用点现在是 `failures_flow.py:333`、`failures.py:99`、`failures.py:196`、`failures_role.py:37`。

**【为什么】** 模型报同一个错时，恢复环会「失败 → 升级 → 人批 → 再失败 → 再升级」，永远不收敛。熔断 + 冻结现场让用户拿到可复盘的证据，而不是一个永远转圈的运行。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_repair_flow.py tests/test_orchestrator_escalation.py -q -p no:cacheprovider
```

**【验收输出】** 9 passed（+ 既有升级门套件）。

**【真实运行证据】** run `44cb52a881fa`：`package` 连续 3 次同码失败后熔断，现场目录实际存在：
```
runs\44cb52a881fa\frozen\package-attempt3\
  FREEZE.json
  MANIFEST.jsonl
  task_T1.py
runs\44cb52a881fa\frozen\package-last-output.txt
```
事件侧：`scene_frozen: 1`、`run_error: 1`，此后不再出现 `gate_requested`。run `81cb0ff91dff` 同样因 `acceptance_map` 三连失败触发熔断（`node_failed: 3` + `scene_frozen: 1`）。

**【回归】** 全量 `1309 passed`。

**【越界检查】** 冻结目录写在运行目录下（`.gitignore` 覆盖 `runs/`），不污染仓库。

---

## 批次总览

| 任务 | 状态 | 测试文件 | 用例数 |
|---|---|---|---|
| P2-1 注册表 + artifact_check | 完成 | `test_verify_adapters.py` / `test_verify_detect.py` | 42 |
| P2-2 build_android | 完成 | `test_android_build.py` | 11 |
| P2-3 返工语义 | 完成 | `test_repair_flow.py` | 9 |
| P2-4 恢复环防护 | 完成 | `test_repair_flow.py` + 既有升级门套件 | 9 |

**拒绝/降级说明：** 无静默降级项。`build_android` 在无 SDK 环境按规格判 `skipped` 并点名缺失组件（这是规格要求的行为，不是降级），其余项全部有落地与测试。

**未改动：** `frontend/**` 零改动；`backend/tests/**` 既有断言零改动（只新增文件）。
