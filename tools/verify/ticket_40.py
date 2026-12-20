#!/usr/bin/env python3
"""#40 阶段 3 端到端验收（D-098 独立编写）：公开 ``se run`` + 离线假 provider/CLI。

每场景独立临时目录 + 真实项目 git + loopback 假 OpenAI 服务 + 假 claude（写 src/app.py）：
1. 收敛：3 次讨论 [pm,architect,planner]，risk 空/stop=false -> completed/sealed；
   discussion.md frozen + D-069 哈希 + open_questions=无；提案/需求含全文与 discussion@<v>；
   graph 封存 T1.1，project/main 含 src/app.py，任务/票全 DONE，无残留 worktree，DAG 38/47。
2. stop：risk 全非空 + planner stop=true -> 恰好 3 次仅 R1；open_questions 五字段完整。
3. max_rounds=2 未收敛：6 次调用（R1/R2 无 R3）；3 条五字段 open_questions；frozen + 哈希；
   提案/需求含全文、三条风险与版本标签；其他文档 frozen。
4. 无效发言重试：首条 response_to=pm-R99 -> FAIL_CONTRACT，attempt2 收敛；4 次调用
   [pm,pm,architect,planner]；attempt1 票 FAILED、retry_scheduled、attempt2 PASS；最终 frozen。
5. 持续无效发言：3 次尝试耗尽 -> P-DISCUSSION NEEDS_HUMAN、run needs_human、未封存、
   无隔离区、无下游产物、retry_scheduled 两次。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _stage3_e2e_helper import (  # noqa: E402
    INVALID_MARKER,
    PLACEHOLDER,
    ROLES,
    _assert,
    _base_checks,
    _check_downstream_prompts,
    _check_graph,
    _check_headings,
    _check_open_questions,
    _check_requests,
    _run_scenario,
)


def _check_scenario_1(result: dict[str, Any]) -> None:
    _check_requests(result, list(ROLES))
    _base_checks(result)
    for item in result["discussion_requests"]:
        _assert(
            item["payload"]["risk"] == "" and item["payload"]["stop"] is False,
            "#40 1 应 risk 空 stop=false",
        )
    _check_headings(result, [1])
    _check_open_questions(result, [], "收敛")
    _check_downstream_prompts(result, [], "收敛")


def _check_scenario_2(result: dict[str, Any]) -> None:
    _base_checks(result)
    _check_requests(result, list(ROLES))
    requests = result["discussion_requests"]
    risks = [i["payload"]["risk"] for i in requests]
    _assert(all(r.strip() for r in risks), "#40 2 stop 场景 risk 应全非空")
    _assert([i["payload"]["stop"] for i in requests] == [False, False, True], "#40 2 stop 标志异常")
    _check_headings(result, [1])
    entries = _check_open_questions(result, risks, "stop")
    _assert(len(entries) == 3, f"#40 2 open_questions 条目数 {len(entries)} != 3")
    _check_downstream_prompts(result, risks, "stop")


def _check_scenario_3(result: dict[str, Any]) -> None:
    _base_checks(result)
    _check_requests(result, [role for _ in range(2) for role in ROLES])
    requests = result["discussion_requests"]
    _assert(
        [i["round"] for i in requests] == [1, 1, 1, 2, 2, 2],
        f"#40 3 轮次异常：{[i['round'] for i in requests]}",
    )
    _assert(all(i["payload"]["risk"].strip() for i in requests), "#40 3 risk 应全非空")
    _assert(all(i["payload"]["stop"] is False for i in requests), "#40 3 stop 应全 false")
    _check_headings(result, [1, 2])
    final_risks = [i["payload"]["risk"] for i in requests if i["round"] == 2]
    entries = _check_open_questions(result, final_risks, "未收敛")
    _assert(len(entries) == 3, f"#40 3 open_questions 条目数 {len(entries)} != 3")
    _check_downstream_prompts(result, final_risks, "未收敛")


def _check_scenario_4(result: dict[str, Any]) -> None:
    _base_checks(result)
    _check_requests(result, ["pm", "pm", "architect", "planner"])
    requests = result["discussion_requests"]
    _assert(requests[0]["payload"]["response_to"] == "pm-R99", "#40 4 首条应 response_to=pm-R99")
    _assert(PLACEHOLDER in requests[1]["user"], "#40 4 attempt2 首条缺占位文本")
    for item in requests[1:]:
        _assert(
            item["payload"]["risk"] == "" and item["payload"]["stop"] is False,
            "#40 4 attempt2 应收敛",
        )
    task = next(t for t in result["state"]["tasks"] if t.get("id") == "P-DISCUSSION")
    _assert(task.get("status") == "DONE" and task.get("attempt") == 2, f"#40 4 task 异常：{task!r}")
    outcomes = [a.get("outcome") for a in task.get("attempts") or []]
    _assert(outcomes == ["FAIL_CONTRACT", "PASS"], f"#40 4 attempts={outcomes!r}")
    tickets = [t for t in result["state"]["tickets"] if t.get("kind") == "discussion"]
    expected_ids = [
        "P-DISCUSSION-a1-pm-R1",
        "P-DISCUSSION-a2-pm-R1",
        "P-DISCUSSION-a2-architect-R1",
        "P-DISCUSSION-a2-planner-R1",
    ]
    _assert(
        [t.get("id") for t in tickets] == expected_ids,
        f"#40 4 票 ID {[t.get('id') for t in tickets]}",
    )
    _assert(
        [t.get("status") for t in tickets] == ["FAILED", "DONE", "DONE", "DONE"], "#40 4 票状态异常"
    )
    retries = [
        e
        for e in result["events"]
        if e.get("event") == "retry_scheduled" and e.get("task_id") == "P-DISCUSSION"
    ]
    _assert(
        len(retries) == 1 and retries[0].get("attempt") == 2, f"#40 4 retry 事件异常：{retries!r}"
    )
    _check_headings(result, [1])
    text = result["artifacts"]["discussion.md"]
    _assert(INVALID_MARKER not in text and "pm-R99" not in text, "#40 4 无效发言不应写入")
    for item in requests[1:]:
        _assert(item["payload"]["claim"] in text, f"#40 4 合法发言 {item['utterance_id']} 未写入")
    _check_open_questions(result, [], "重试收敛")
    _check_downstream_prompts(result, [], "重试收敛")


def _check_scenario_5(result: dict[str, Any]) -> None:
    label, state, manifest, events = (
        result["label"],
        result["state"],
        result["manifest"],
        result["events"],
    )
    _check_graph(result, completed=False)
    _assert(state.get("status") == "needs_human", f"#40 {label} status={state.get('status')!r}")
    _assert(
        manifest.get("sealed_at") is None, f"#40 {label} sealed_at={manifest.get('sealed_at')!r}"
    )
    task = next((t for t in state["tasks"] if t.get("id") == "P-DISCUSSION"), None)
    _assert(
        task is not None and task.get("status") == "NEEDS_HUMAN", f"#40 {label} task 异常：{task!r}"
    )
    outcomes = [a.get("outcome") for a in task.get("attempts") or []]
    _assert(outcomes == ["FAIL_CONTRACT"] * 3, f"#40 {label} attempts={outcomes!r}")
    requests = result["discussion_requests"]
    _assert(
        len(requests) == 3 and [i["role"] for i in requests] == ["pm", "pm", "pm"],
        f"#40 {label} 讨论调用 {len(requests)} 次 roles={[i['role'] for i in requests]}",
    )
    tickets = [t for t in state.get("tickets") or [] if t.get("kind") == "discussion"]
    _assert(
        [t.get("attempt_no") for t in tickets] == [1, 2, 3]
        and [t.get("status") for t in tickets] == ["FAILED", "FAILED", "NEEDS_HUMAN"],
        f"#40 {label} discussion 票异常",
    )
    retries = [e for e in events if e.get("event") == "retry_scheduled"]
    _assert(
        len(retries) == 2
        and all(e.get("task_id") == "P-DISCUSSION" for e in retries)
        and [e.get("attempt") for e in retries] == [2, 3],
        f"#40 {label} retry_scheduled={retries!r}",
    )
    _assert(
        not result["quarantine_entries"]
        and not any(q.get("task_id") == "P-DISCUSSION" for q in state.get("quarantine") or []),
        f"#40 {label} 不应有 quarantine：{result['quarantine_entries']}",
    )
    _assert(
        not result["doc_requests"]
        and not result["review_requests"]
        and not result["goal_requests"]
        and not result["evaluator_requests"]
        and not result["author_requests"],
        f"#40 {label} 不应请求下游 doc/review/goal/evaluation/author",
    )
    for name in ("discussion.md", "proposal.md", "requirement.md"):
        _assert(name not in result["artifacts"], f"#40 {label} 不应产出 {name}")
    _assert(not any(t.get("status") == "DONE" for t in state["tasks"]), f"#40 {label} 不应有 DONE")
    _assert(
        not any(t.get("status") == "RUNNING" for t in state["tasks"]),
        f"#40 {label} 不应有 RUNNING 任务",
    )
    _assert(
        not any(t.get("status") == "RUNNING" for t in state.get("tickets") or []),
        f"#40 {label} 不应有 RUNNING 票",
    )
    _assert(
        not any(e.get("event") == "run_completed" for e in events),
        f"#40 {label} 出现 run_completed",
    )
    _assert(
        any(
            e.get("event") == "run_status_changed" and e.get("to") == "needs_human" for e in events
        ),
        f"#40 {label} 缺 needs_human 事件",
    )


def main() -> int:
    uv = shutil.which("uv")
    _assert(uv is not None, "#40 找不到 uv")
    s1 = _run_scenario(uv, "1", "normal convergence", mode="converge", expect_status="completed")
    _check_scenario_1(s1)
    s2 = _run_scenario(uv, "2", "stop true", mode="stop", expect_status="completed")
    _check_scenario_2(s2)
    s3 = _run_scenario(
        uv,
        "3",
        "max rounds unconverged",
        mode="max_rounds",
        expect_status="completed",
        extra=["[discussion]", "max_rounds = 2"],
    )
    _check_scenario_3(s3)
    s4 = _run_scenario(uv, "4", "invalid retry", mode="invalid_once", expect_status="completed")
    _check_scenario_4(s4)
    s5 = _run_scenario(
        uv, "5", "persistent invalid", mode="always_invalid", expect_status="needs_human"
    )
    _check_scenario_5(s5)
    print(
        "OK #40 stage3 e2e converge=(3 calls,sealed,app.py); stop=(3 calls,R1,5-fields); "
        "max_rounds=(6 calls,R1/R2,3 open_questions,frozen); retry=(4 calls,attempt2 PASS); "
        "invalid=(3 attempts,needs_human/unsealed,2 retries)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
