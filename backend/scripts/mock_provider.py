r"""离线 OpenAI 兼容 Mock 服务（仅用于本地演示与端到端测试）。

启动：
    .\.venv\Scripts\python.exe scripts\mock_provider.py --port 8100

它按提示词判断当前角色：文档节点按系统提示词路由；讨论三方的 R1 主张与
R2 回应复用同一个 discuss_pro 角色提示词，无法靠系统提示词区分，因此这两个
节点按「系统提示词角色关键词 + user 侧 instruction 关键词」组合路由。
对开发者角色则模拟 write_file → write_file → run_command → finish 的工具
调用序列，让平台无需真实 API Key 也能跑通完整的 SDLC 流程。

生产使用真实供应商时不需要启动本服务。
"""
from __future__ import annotations

import argparse
import json
import re
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="AM-Workflow Mock Provider")

MODELS = [
    {"id": "mock-fast", "object": "model", "owned_by": "mock"},
    {"id": "mock-coder", "object": "model", "owned_by": "mock"},
]


# ---------------------------------------------------------------- 文本工件
def _idea_of(messages: list[dict]) -> str:
    for m in messages:
        if m.get("role") != "user":
            continue
        text = m.get("content") or ""
        match = re.search(r"### idea\n\n(.+?)(?:\n\n### |\Z)", text, re.S)
        if match:
            return match.group(1).strip()[:400]
    return "一个用于团队协作的软件项目"


def _discussion(messages: list[dict], counter: bool) -> str:
    idea = _idea_of(messages)
    if counter:
        return f"""## 质疑

- **Q1 范围偏大**：主张中的「{idea[:40]}…」在第一版里同时做实时协作与权限体系，交付风险高。
  建议动作：W1 只做单人流程 + 只读共享，把实时协作放到 M1。
- **Q2 验收标准不清**：主张只写了"跑通"，没有可观测证据。
  建议动作：每个阶段必须落到工件与退出码。
- **Q3 模型依赖**：讨论中没有定义供应商不可用时的降级路径。
  建议动作：保留离线 mock 与重试预算。
- **Q4 人工门缺失**：方案、需求、设计三处一旦无人确认，返工成本会指数上升。
  建议动作：为每个关键工件增加人工确认门与失败回流路径。
"""
    return f"""## 主张

针对「{idea[:60]}」，建议采用**阶段化多智能体流水线**。

### 目标与非目标

- 目标：把想法到交付固化为可审计、可中断、可恢复的流程，W1 交付最小闭环；
- 非目标：不做实时协作、细粒度权限与容器化执行。

### 首批范围

- 必做：供应商与模型配置、编排引擎、固定 SDLC 模板、工件链、人工确认门；
- 不做：向量记忆、多 run 并行、讨论循环节点。

### 技术路线

1. 选项 A：单体脚本直连模型——实现最快，但无编排与恢复能力，不可审计；
2. 选项 B：阶段化多智能体流水线（推荐）——工件链逐级收敛，控制流由编排器掌握，
   失败可重试、可转人工，事件 append-only 支持断线重放；
3. 选项 C：引入第三方工作流引擎——能力全但引入重依赖，演示与定制成本高。

### 关键假设

- 模型接口遵循 OpenAI 兼容协议，供应商可替换；
- 单机 SQLite（WAL）足以支撑演示与小型团队使用。

### 主要风险与缓解

- 上下文超窗需要预算裁剪；
- 并发写 SQLite 必须单连接 + WAL；
- 模型不稳定：适配器重试一次，失败转人工。
"""


def _proposal(messages: list[dict]) -> str:
    idea = _idea_of(messages)
    return f"""# 建设方案：AM-Workflow 最小可用版本

## 1. 背景与目标

用户想法：{idea[:200]}

目标是用一个可配置的工作流引擎，把「想法 → 讨论 → 方案 → 需求 → 设计 → 任务 → 执行 → 交付」
固化为可审计、可中断、可恢复的流程；W1 先交付可演示的最小闭环。

## 2. 总体架构

- 前端：Vite + React + Ant Design，画布只读展示阶段与节点，SSE 驱动状态；
- 后端：FastAPI + SQLAlchemy，SQLite（WAL）单连接，事件表 append-only；
- 编排器：拓扑分波、同波并发、汇合屏障、失败回流、人工门挂起；
- 模型层：Provider → Model → Binding 三层解耦，openai_chat 协议优先；
- 工件层：Markdown + YAML front-matter，版本化落盘，旧版本标记 superseded。

## 3. 关键流程

1. 创建 run 时固化模板节点并写入 idea 工件；
2. 讨论节点串行产出主张与质疑，合并为一份讨论稿；
3. 方案/需求/设计/任务四个文档节点各设人工门；
4. 任务图解析后展开为并行开发节点，VERIFY 节点统一跑单元测试；
5. 交付节点汇总工件链与执行证据，生成 changelog。

## 4. 风险与对策

- 模型不稳定：适配器重试一次，失败转人工；
- 上下文超窗：按系统/记忆/工件/历史配额裁剪；
- 进程重启：启动时作废未回执 attempt，重排 ready 节点；
- 预算耗尽：run 级 token 预算，超限暂停并请求人工。

## 5. 验收标准

- 8 个阶段全部产出工件，7 类工件齐备；
- 5 个人工门可批准、驳回（带反馈与目标节点）、编辑后批准；
- 并行开发真实调用模型并通过单元测试；
- 杀进程重启后挂起的 run 可继续。
"""


def _requirement(messages: list[dict]) -> str:
    text = """# 需求规格：AM-Workflow W1

## 1. 范围

覆盖想法到交付的最小闭环，不含向量记忆、多 run 并行与容器化执行。

## 2. 功能需求

### R1 供应商配置

WHEN 用户打开供应商设置页 THE SYSTEM SHALL 展示已配置的供应商、协议、脱敏密钥与模型数量。

验收标准：
- Given 已存在一个 openai_chat 供应商，When 打开设置页，Then 密钥仅显示末四位。
- Given 填写非法 base_url，When 点击测试连接，Then 返回可读错误且不写入数据库。

### R2 创建运行

WHEN 用户提交想法并选择模板 THE SYSTEM SHALL 创建 run、固化节点并写入 idea 工件。

验收标准：
- Given 想法非空，When 提交，Then 返回 run 快照且状态为 running。
- Given 模板不存在，When 提交，Then 返回 400 与明确提示。

### R3 阶段推进与人工门

WHEN 节点产出工件且到达人工门 THE SYSTEM SHALL 暂停运行并生成待审批记录。

验收标准：
- Given 方案门待审批，When 点击通过，Then 运行继续且门状态为 approved。
- Given 需求门待审批，When 填写反馈并驳回并指定目标节点，Then 目标节点重跑且下游重置。

### R4 任务图与并行执行

WHEN 任务分解完成 THE SYSTEM SHALL 解析任务清单、校验依赖并按波次并行执行。

验收标准：
- Given 两个无依赖任务，When 进入执行阶段，Then 两个开发节点同时处于 running。
- Given 任务依赖成环，When 保存任务图，Then 返回 400 且不落库。

### R5 验证与交付

WHEN 开发节点全部完成 THE SYSTEM SHALL 运行验证命令并据退出码判定结果。

验收标准：
- Given 单元测试通过，When 执行验证节点，Then 节点 done 且记录输出。
- Given 测试失败，When 执行验证节点，Then 节点失败并进入回流或转人工。

## 3. 非功能需求

- 事件写入必须 append-only，SSE 断线可按 seq 补发；
- SQLite 使用 WAL 与单连接，SSE 生成器不得持有 session；
- 所有模型调用受 run 级 token 预算约束。
"""
    joined = "\n".join(str(m.get("content") or "") for m in messages)
    if "R6" in joined or "周报" in joined or "导出" in joined:
        text = text.replace("## 3. 非功能需求", """### R6 周报导出

WHEN 成员在反馈列表点击「导出周报」THE SYSTEM SHALL 生成当前筛选结果的 Markdown 周报并下载。

验收标准：
- Given 已筛选出至少一条反馈，When 点击导出周报，Then 下载文件包含主题聚类与优先级建议。
- Given 筛选结果为空，When 点击导出周报，Then 提示没有可导出的内容且不生成文件。

## 3. 非功能需求""")
    return text


def _design(messages: list[dict]) -> str:
    return """# 设计规格：AM-Workflow W1

## 1. 模块划分

- `api`：REST 路由与 SSE，负责鉴权占位、参数校验、序列化；
- `engine`：图调度、节点执行、门禁、事件、上下文、预算；
- `models`：供应商适配器、模型池、加密、token 估算；
- `artifacts`：工件读写、版本管理、front-matter；
- `memory`：L0/L1/L2 记忆写入与检索；
- `tools`：工作区文件与命令工具。

## 2. 数据模型

核心表：provider_configs、model_entries、agent_templates、workflows、runs、nodes、
node_attempts、tasks、events、artifacts、gates、messages、memories。
事件表以 (run_id, seq) 唯一，节点状态迁移必须先写事件再更新快照。

## 3. 调度与并发

1. 读取节点依赖，计算拓扑波次；
2. 同波节点用 asyncio.gather 并发，受供应商信号量限制；
3. 汇合节点等待全部上游 done；
4. 失败节点按 max_attempts 重试，超限转人工门；
5. 人工门挂起不占用协程，由决策事件唤醒。

## 4. 接口设计

- `POST /api/runs` 创建运行；
- `GET /api/runs/{id}` 返回快照，`GET /api/runs/{id}/events` 返回 SSE；
- `POST /api/gates/{id}/approve|reject` 处理人工门；
- `PATCH /api/runs/{id}/artifacts/{kind}` 人工编辑工件；
- `POST /api/nodes/{id}/retry` 人工重试失败节点。

## 5. 上下文与预算

按系统 5%、记忆 10%、工件 25%、历史 30% 分配输入预算，输出按 max_output_tokens
硬预留；超窗时依次截断工具结果、摘要历史、把工件降为引用，仍超则报错转人工。

## 6. 错误处理与恢复

- 适配器对 429/5xx/网络错误重试一次；
- 进程重启后作废未回执 attempt，把 running 节点重置为 pending；
- 待决门保持不变，恢复后继续等待人工决策。
"""


def _task_doc(messages: list[dict]) -> str:
    return """# 任务清单：AM-Workflow W1

- [ ] 实现运行创建与快照接口 <!-- id: T1; deps: ; design-section: 4; test-cases: TC-01; assignee: dev; wave: 1; status: pending -->
- [ ] 实现事件总线与 SSE 推送 <!-- id: T2; deps: ; design-section: 3; test-cases: TC-02; assignee: dev; wave: 1; status: pending -->

## 说明

两个任务无相互依赖，可同波并行；验证节点在两者完成后统一运行
`python -m unittest discover -s . -p "test_*.py"`。
"""


def _changelog(messages: list[dict]) -> str:
    return """# Changelog：AM-Workflow W1

## 交付内容

- 供应商与模型配置：CRUD、预设、测试连接、Fernet 加密；
- 编排引擎：拓扑分波、并行执行、失败重试、人工门、断点恢复；
- 固定 SDLC 模板：8 阶段、5 个人工门、任务图解析与展开；
- 工件链：idea / discussion / proposal / requirement / design / task / changelog；
- 前端：阶段列表、节点状态、日志抽屉、审批卡、工件查看与编辑；
- 记忆：L0 会话与 L1 角色经验卡最小实现。

## 验证证据

- 单元测试：`python -m unittest discover -s . -p "test_*.py"` 退出码 0；
- 端到端：mock 供应商下完整跑通 8 阶段；
- 恢复：杀进程重启后挂起 run 可继续，待决门不丢失。

## 已知限制

- Anthropic / Gemini 适配器暂不支持真流式（M1 补齐）；
- 向量检索、多 run 并行、容器化执行按计划延后。
"""


# ---------------------------------------------------------------- 开发工具序列
def _dev_tool_call(messages: list[dict]) -> dict:
    user = next((m.get("content") or "" for m in messages if m.get("role") == "user"), "")
    match = re.search(r"开发任务\s+([A-Za-z0-9_.\-]+)：(.+)", user)
    uid = (match.group(1) if match else "T1").strip()
    title = (match.group(2).splitlines()[0] if match else "示例任务").strip()[:60]
    slug = re.sub(r"[^0-9A-Za-z_]", "_", uid.replace(".", "_"))
    module = f"task_{slug}"
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    step = len(tool_msgs)

    if step == 0:
        code = f'''"""{title}（{uid}）的最小实现。"""

TASK_UID = "{uid}"
TASK_TITLE = "{title}"


def solution() -> str:
    """返回该任务的稳定标识，供接口层与测试复用。"""
    return f"{{TASK_UID}}:{{TASK_TITLE}}"


def describe() -> dict:
    return {{"uid": TASK_UID, "title": TASK_TITLE, "ok": True}}
'''
        return {"name": "write_file", "args": {"path": f"{module}.py", "content": code}}
    if step == 1:
        test = f'''import unittest

from {module} import TASK_UID, describe, solution


class Test{slug}(unittest.TestCase):
    def test_solution_contains_uid(self):
        self.assertIn(TASK_UID, solution())

    def test_describe_ok(self):
        self.assertTrue(describe()["ok"])


if __name__ == "__main__":
    unittest.main()
'''
        return {"name": "write_file", "args": {"path": f"test_{module}.py", "content": test}}
    if step == 2:
        return {"name": "run_command",
                "args": {"command": 'python -m unittest discover -s . -p "test_*.py"'}}
    return {"name": "finish",
            "args": {"summary": f"完成任务 {uid}：新增 {module}.py 与测试 test_{module}.py，"
                                "本地 unittest 全部通过。"}}


def _discussion_response(messages: list[dict]) -> str:
    return """## 回应

- **Q1 范围偏大——采纳**。
  > "建议动作：W1 只做单人流程 + 只读共享，把实时协作放到 M1。"
  理由：W1 首要目标是跑通端到端闭环，范围越大返工越贵。
  调整后的方案：首批只做单人流程 + 只读共享，实时协作放到 M1。
- **Q2 验收标准不清——采纳**。
  > "建议动作：每个阶段必须落到工件与退出码。"
  理由：不可验收的主张等于没有主张。
  调整后的方案：每个阶段必须落到工件与退出码，验证节点以 `python -m unittest` 退出码为准。
- **Q3 模型依赖——采纳**。理由：供应商不可用时必须有降级路径。
  调整后的方案：保留离线 mock 与重试预算，失败按指数退避后转人工。
- **Q4 人工门缺失——不采纳**。理由：主张已在首批范围写明「人工确认门」，质疑与主张重复。
  调整后的方案：门的位置与驳回回流在方案工件中细化。
"""


def _discussion_mod(messages: list[dict]) -> str:
    return """## 共识蒸馏

### 共识

- C1：W1 只做单人流程 + 只读共享，实时协作延后到 M1。
  （依据：> "建议动作：W1 只做单人流程 + 只读共享，把实时协作放到 M1。"）
- C2：每个阶段必须落到工件与退出码，验证以可观测证据为准。
  （依据：> "建议动作：每个阶段必须落到工件与退出码。"）

### 分歧（保留）

- D1：供应商不可用时的降级路径是否充分。
  > "讨论中没有定义供应商不可用时的降级路径。"
  ↔ > "调整后的方案：保留离线 mock 与重试预算，失败按指数退避后转人工。"
  → 已裁决：按回应执行，降级路径写入方案的风险节。
- D2：人工门是否在主张中已有安排。
  > "方案、需求、设计三处一旦无人确认，返工成本会指数上升。"
  ↔ > "调整后的方案：门的位置与驳回回流在方案工件中细化。"
  → 未决：门的具体位置需要人在方案门确认。

### 证据

- 主张与回应均认可：控制流由编排器掌握，模型只是节点；
- 验证命令以 `python -m unittest` 退出码为准（回应 Q2）。

### 未决项

- [ ] 人工门的具体位置与驳回回流路径，需要人拍板。
- [ ] 实时协作放入 M1 还是更晚迭代，需要人拍板。
"""


# ---------------------------------------------------------------- 响应构造
def _pm_plan(messages: list[dict]) -> str:
    """把设计章节索引变成一份可校验的任务候选 JSON（离线演示用）。"""
    joined = "\n".join(str(m.get("content") or "") for m in messages)
    product = "示例产品"
    match = re.search(r"^产品：(.+)$", joined, re.M)
    if match:
        product = match.group(1).strip()[:60]
    sections: list[str] = []
    index_block = re.search(r"## 设计章节索引\n(.+?)\n\n## 设计规格正文", joined, re.S)
    if index_block:
        for line in index_block.group(1).splitlines():
            line = line.strip()
            if line.startswith("- "):
                title = line[2:].strip()
                if title and title != "（未识别到章节标题）":
                    sections.append(title[:40])
    if len(sections) < 8:
        base = sections[0] if sections else "总体设计"
        filler = [
            "数据模型与存储", "接口与错误处理", "前端交互", "权限与安全",
            "测试与回归", "部署与监控", "验收与文档", "边界与降级",
        ]
        for title in filler:
            if len(sections) >= 8:
                break
            sections.append(f"{base}·{title}")
    sections = sections[:10]
    tasks = []
    for i, section in enumerate(sections):
        uid = f"T{i + 1}"
        if i == 0:
            deps: list[str] = []
        elif i in (1, 2):
            deps = ["T1"]
        elif i == 3:
            deps = ["T2"]
        elif i == 4:
            deps = ["T3"]
        elif i == 5:
            deps = ["T4", "T5"]
        elif i in (6, 7):
            deps = ["T6"]
        else:
            deps = ["T7"]
        role = "dev"
        if any(word in section for word in ("测试", "回归", "验收")):
            role = "test" if "测试" in section or "回归" in section else "review"
        elif any(word in section for word in ("设计", "交互", "界面")):
            role = "design"
        elif any(word in section for word in ("部署", "监控", "运维")):
            role = "ops"
        if i == 0:
            role = "pm"
        effort = ["M", "L", "M", "S", "L", "M", "L", "S", "M", "M"][i]
        priority = "P0" if i < 2 else ("P2" if i >= 7 else "P1")
        title = f"实现{section}"[:40]
        if len(title) < 6:
            title = f"实现章节{section}"[:40]
        tasks.append(
            {
                "uid": uid,
                "title": title,
                "description": (
                    f"依据设计章节「{section}」完成该模块的实现、边界处理与自测，"
                    "产出可运行代码、测试与必要的说明，确保与上下游接口一致。"
                )[:200],
                "deps": deps,
                "design_section": section,
                "acceptance": [
                    f"「{section}」的实现可运行，主流程有单元测试覆盖",
                    "失败路径有明确错误提示，验收命令退出码为 0",
                ],
                "role": role,
                "effort": effort,
                "priority": priority,
            }
        )
    payload = {
        "product": product,
        "summary": f"依据设计规格拆分出 {len(tasks)} 个可独立验收的任务，按依赖分波执行。",
        "tasks": tasks,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _meeting_state(messages: list[dict]) -> dict:
    """从组会提示词里解析出「当前状态」，让 mock 的补丁能接着已有编号往下走。"""
    user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    system = next((m.get("content") or "" for m in messages if m.get("role") == "system"), "")
    digest = ""
    marker = "## 当前状态（服务端从各轮补丁计算，不是模型自评）"
    if marker in user:
        digest = user.split(marker, 1)[1]
        cut = digest.find("\n## ")
        if cut > 0:
            digest = digest[:cut]
    decisions = re.findall(r"^- (D\d+) \[(\w+)\](（已冻结）)? (.+)$", digest, re.M)
    questions = re.findall(r"^- (Q\d+) (.+)$",
                           digest.split("### 未决问题", 1)[1].split("###", 1)[0]
                           if "### 未决问题" in digest else "", re.M)
    conflicts = re.findall(r"^- (C\d+) \[(\w+)\] (.+)$",
                           digest.split("### 未决分歧", 1)[1].split("###", 1)[0]
                           if "### 未决分歧" in digest else "", re.M)
    match = re.search(r"## 最近发言（第 (\d+) 轮之前）", user)
    round_no = int(match.group(1)) if match else 1
    speaker = re.search(r"你是 (.+?)（([a-z_]+)）", user)
    role_key = speaker.group(2) if speaker else "discuss_pro"
    name = speaker.group(1) if speaker else role_key
    idea_match = re.search(r"## 会议主题\n(.+?)\n\n", user, re.S)
    idea = (idea_match.group(1).strip() if idea_match else "这次要讨论的产品想法")[:200]
    return {
        "idea": idea, "round": round_no, "role_key": role_key, "name": name,
        "is_host": "主持人的额外职责" in system,
        "decisions": decisions, "questions": questions, "conflicts": conflicts,
        "digest": digest.strip(),
    }


def _next_id(prefix: str, existing: list[str]) -> str:
    numbers = [int(item[1:]) for item in existing if item[1:].isdigit()]
    return f"{prefix}{max(numbers) + 1 if numbers else 1}"


def _meeting_turn(messages: list[dict]) -> str:
    """组会 mock：按角色与当前状态产出一个合法补丁，让离线演示真的会推进。"""
    ctx = _meeting_state(messages)
    idea = ctx["idea"]
    decisions = [row[0] for row in ctx["decisions"]]
    questions = [row[0] for row in ctx["questions"]]
    conflicts = [row[0] for row in ctx["conflicts"]]
    frozen = [row[0] for row in ctx["decisions"] if row[1] == "accepted" or (len(row) > 2 and row[2])]
    role = "host" if ctx["is_host"] else ctx["role_key"]
    payload: dict[str, Any] = {"say": "", "addresses": [], "decisions": [], "questions": [],
                               "conflicts": [], "consensus": [], "changes": []}

    if role == "host":
        open_q = [q for q in ctx["questions"]]
        ref = decisions[0] if decisions else ""
        payload["say"] = (
            f"## 收口（第 {ctx['round']} 轮）\n\n"
            f"围绕「{idea}」，现在能落地的部分已经清楚了："
            + (f"决策 {', '.join(decisions[:4])} 可以视为已定。" if decisions else "还没有形成可执行的决策。")
            + (f"\n\n还卡着的是 {', '.join([q[0] for q in open_q][:3])}。" if open_q else "\n\n问题面基本收干净了。")
            + "\n\n需要人类拍板的是：范围要不要按这一版收，以及先做哪一块。"
            + "\n\n下一轮我点到下一个席位继续把剩下的分歧打完。"
        )
        if open_q:
            payload["questions"].append({"op": "close", "id": open_q[0][0],
                                          "resolution": "按当前决策清单先收敛，细节留到实现阶段"})
        payload["consensus"].append({"text": f"以「{idea}」为本次目标，先交付最小闭环", "ref": ref})
        payload["agenda"] = ["把未决分歧逐条消解", "确认验收证据口径", "确定第一波执行范围"]
        payload["next_speaker"] = "discuss_con" if "discuss_con" in _meeting_roster(messages) else ""
        payload["changes"].append({"kind": "plan", "summary": "主持人收口：关闭一个问题，登记一条共识",
                                    "ref": ref})
    elif role == "discuss_con":
        text = f"「{idea}」这一版最直接的风险是范围与验收口径不清"
        if conflicts:
            payload["conflicts"].append({"op": "close", "id": conflicts[0][0],
                                          "resolution": "拆成两波：第一波只做可验证的核心链路"})
            payload["say"] = (
                f"## 回应分歧 {conflicts[0][0]}\n\n我接受把范围拆波：第一波只做「{idea}」的主链路，"
                "把协作与权限挪到下一波。这样验收能落到可执行证据上。\n\n"
                "但我保留一点：如果验收标准仍然只写「跑通」，这次拆分没有意义——"
                "必须写成可复现的检查步骤。"
            )
        else:
            payload["conflicts"].append({"op": "open", "text": text, "severity": "major",
                                          "with": "discuss_pro"})
            payload["questions"].append({"op": "open",
                                          "text": "第一波的验收证据由谁提供、以什么形式留下？"})
            payload["say"] = (
                f"## 质疑（第 {ctx['round']} 轮）\n\n"
                f"我不反对方向，但「{idea}」现在缺两样东西：\n\n"
                "1. 边界：哪一部分不进第一波？\n"
                "2. 证据：第一波完成时，用什么可复现的东西证明它成了？\n\n"
                "如果这两条不写进决策，后面每一轮都会在这里反复。"
            )
        payload["addresses"] = decisions[:2]
    elif role == "requirement":
        payload["decisions"].append({"op": "add", "text": "验收以可执行检查为准：每条需求必须有 Given/When/Then 与可运行命令",
                                      "rationale": "让完成由证据判定，而不是由模型自称"})
        payload["say"] = (
            "## 需求视角\n\n把刚才的讨论翻译成可验收的条目：\n\n"
            "- 每条需求写成 EARS 句式，附 Given/When/Then；\n"
            "- 每条需求绑定一条可运行检查；\n"
            "- 无法写成检查的需求，视为还没想清楚。\n\n"
            "这样收敛评分才有意义：未决问题必须是真问题，不是措辞问题。"
        )
        if questions:
            payload["questions"].append({"op": "close", "id": questions[0][0],
                                          "resolution": "验收证据=可运行检查 + 退出码 0"})
        payload["addresses"] = decisions[:1]
    elif role == "design":
        target = next((d for d in decisions if d not in frozen), "")
        if target:
            payload["decisions"].append({"op": "revise", "id": target,
                                          "text": f"{idea}：先做主链路，边界与证据写进设计章节",
                                          "rationale": "把讨论结论固化成设计约束"})
        payload["say"] = (
            "## 设计视角\n\n按讨论结论落结构：\n\n"
            "- 模型层与执行层解耦，节点只描述要什么，不描述怎么做；\n"
            "- 状态变化必须可回溯，任何结论都能追到具体一轮发言；\n"
            "- 失败路径先设计，再设计成功路径。\n\n"
            "这样后面换模型、换执行器都不用改控制流。"
        )
        payload["addresses"] = decisions[:2]
    elif role == "review":
        payload["conflicts"].append({"op": "open", "text": "评审认为覆盖率无法从当前证据推出",
                                      "severity": "major", "with": "discuss_pro"})
        payload["say"] = (
            "## 评审视角\n\n我只看证据：\n\n"
            "- 现在的决策清单没有一条带可复现检查；\n"
            "- 未决问题与决策之间有重叠，收敛评分会被高估；\n"
            "- 建议把「证据」写成决策的一部分，而不是会后补。"
        )
    else:
        next_id = _next_id("D", decisions)
        payload["decisions"].append({"op": "add", "text": f"{idea}：先做最小闭环，把扩展留到下一波",
                                      "rationale": "避免第一波范围失控"})
        payload["say"] = (
            f"## 主张（第 {ctx['round']} 轮）\n\n"
            f"针对「{idea}」，我建议先固化一条决策（{next_id}）：第一波只做主链路，"
            "扩展点留到下一波。\n\n"
            "理由有三条：\n"
            "1. 主链路能独立验收，做完就能看到证据；\n"
            "2. 扩展点依赖主链路的接口，先做会反复改；\n"
            "3. 范围小，未决问题才会收敛，而不是越讨论越多。"
        )
        if ctx["questions"]:
            payload["addresses"] = [ctx["questions"][0][0]]
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _meeting_roster(messages: list[dict]) -> str:
    user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    return user.split("## 当前状态", 1)[0]


def _pick(messages: list[dict], tools: list[dict] | None) -> tuple[str, dict | None]:
    system = next((m.get("content") or "" for m in messages if m.get("role") == "system"), "")
    if tools:
        call = _dev_tool_call(messages)
        return "", call
    # 组会：系统提示词里带着组会纪律，输出必须是补丁 JSON；这条要排在
    # 「只输出一个 JSON 对象」（计划生成）之前，否则会被 PM 分支截走。
    if "组会纪律" in system or "主持人的额外职责" in system:
        return _meeting_turn(messages), None
    user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    # 三方讨论：R2 回应复用 discuss_pro 提示词，系统提示词无法区分 R1/R2，
    # 须按 user 侧 instruction 关键词路由；但不能只看 user 关键词——
    # proposal 的 instruction 也含「逐条回应」，蒸馏后的工件全文也会进入
    # 后续节点的 user 消息，故组合「系统角色关键词 + user 指令关键词」判定。
    if "主持人" in system and "共识蒸馏" in user:
        return _discussion_mod(messages), None
    if "主张者" in system and "逐条回应" in user:
        return _discussion_response(messages), None
    if "计划分解器" in system or "只输出一个 JSON 对象" in system:
        return _pm_plan(messages), None
    if "EARS" in system:
        return _requirement(messages), None
    if "任务清单必须使用规定行格式" in system:
        return _task_doc(messages), None
    if "编号章节" in system:
        return _design(messages), None
    if "changelog" in system.lower():
        return _changelog(messages), None
    if "质疑者" in system or "反方" in system:
        return _discussion(messages, counter=True), None
    if "主张者" in system:
        return _discussion(messages, counter=False), None
    return _proposal(messages), None


def _usage(messages: list[dict], text: str) -> dict:
    prompt = sum(len(m.get("content") or "") for m in messages) // 2
    completion = max(1, len(text) // 2)
    return {"prompt_tokens": max(1, prompt), "completion_tokens": completion,
            "total_tokens": max(1, prompt) + completion}


def _chunks(text: str, size: int = 28) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": MODELS}


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Any:
    body = await request.json()
    messages = body.get("messages") or []
    tools = body.get("tools") or None
    text, call = _pick(messages, tools)
    base = {"id": f"mock-{int(time.time() * 1000)}", "object": "chat.completion",
            "created": int(time.time()), "model": body.get("model") or "mock-fast"}
    if not body.get("stream"):
        message: dict = {"role": "assistant", "content": text or None}
        if call:
            message["tool_calls"] = [{
                "id": "call_mock_1", "type": "function",
                "function": {"name": call["name"],
                             "arguments": json.dumps(call["args"], ensure_ascii=False)},
            }]
        return JSONResponse({**base, "choices": [{"index": 0, "message": message,
                                                  "finish_reason": "tool_calls" if call else "stop"}],
                             "usage": _usage(messages, text)})

    async def event_stream():
        def send(payload: dict) -> str:
            return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"

        first = {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""},
                                      "finish_reason": None}]}
        yield send(first)
        if call:
            arguments = json.dumps(call["args"], ensure_ascii=False)
            delta = {"tool_calls": [{"index": 0, "id": "call_mock_1", "type": "function",
                                     "function": {"name": call["name"], "arguments": ""}}]}
            yield send({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
            for piece in _chunks(arguments, 120):
                delta = {"tool_calls": [{"index": 0,
                                         "function": {"arguments": piece}}]}
                yield send({**base, "choices": [{"index": 0, "delta": delta,
                                                 "finish_reason": None}]})
            finish = "tool_calls"
        else:
            for piece in _chunks(text):
                yield send({**base, "choices": [{"index": 0, "delta": {"content": piece},
                                                 "finish_reason": None}]})
            finish = "stop"
        yield send({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                    "usage": _usage(messages, text)})
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
