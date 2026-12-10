"""端到端演示脚本：配置供应商 → 建 run → 逐个处理人工门。

前置：
1. `.\\.venv\\Scripts\\python.exe scripts\\mock_provider.py --port 8100`（Mock 演示）
2. `.\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8099`

用法（在 backend 目录）：
    .\\.venv\\Scripts\\python.exe scripts\\e2e_demo.py --auto
        Mock 演示：自动批准所有门。
    .\\.venv\\Scripts\\python.exe scripts\\e2e_demo.py
        真实模型验收：手动模式，脚本按确认点类型逐个提问（澄清答复、名单驳回意见、
        共识选项与指导语、升级接受或回流意见），运行级工件门仍是三选一。
    .\\.venv\\Scripts\\python.exe scripts\\e2e_demo.py --full-history
        建运行时打开 discussion.full_history，用于对照实验。
    .\\.venv\\Scripts\\python.exe scripts\\e2e_demo.py --idea "……" --timeout 7200
        --idea 换想法；--timeout 是等待运行的超时秒数，真实模型要留够时间。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]

# mock 供应商地址；与 mock_provider.py 的监听端口保持一致。
DEMO_BASE_URL = os.environ.get("AM_DEMO_BASE_URL", "http://127.0.0.1:8100/v1")

DEFAULT_IDEA = (
    "做一个面向小团队的「客户反馈收集与归类」内部工具：成员提交反馈，"
    "系统按主题聚类并给出优先级建议，支持导出周报。"
)


def ensure_provider(client: httpx.Client) -> tuple[int, int]:
    providers = client.get("/providers").json()["items"]
    row = next((p for p in providers if p["name"] == "Mock 供应商"), None)
    if row is None:
        resp = client.post("/providers", json={
            "name": "Mock 供应商", "protocol": "openai_chat",
            "base_url": DEMO_BASE_URL, "api_key": "sk-mock-key",
            "timeout_s": 60, "max_concurrency": 4, "enabled": True,
        })
        resp.raise_for_status()
        row = resp.json()
        print(f"[setup] 已创建供应商 #{row['id']} {row['name']}")
    models = client.get("/models", params={"provider_id": row["id"]}).json()["items"]
    model = next((m for m in models if m["model_name"] == "mock-fast"), None)
    if model is None:
        resp = client.post("/models", json={
            "provider_id": row["id"], "model_name": "mock-fast",
            "display_name": "Mock Fast", "context_window": 32768,
            "max_output_tokens": 4096, "cap_tools": True, "cap_json": True,
        })
        resp.raise_for_status()
        model = resp.json()
        print(f"[setup] 已创建模型 #{model['id']} {model['model_name']}")
    test = client.post(f"/providers/{row['id']}/test").json()
    print(f"[setup] 测试连接：{test.get('message')}")
    return row["id"], model["id"]


def snapshot(client: httpx.Client, run_id: str) -> dict:
    resp = client.get(f"/runs/{run_id}")
    resp.raise_for_status()
    return resp.json()


def create_run(client: httpx.Client, idea: str, full_history: bool = False) -> str:
    """建运行；只有要求时才带运行级配置，避免多发字段。"""
    body: dict = {"idea": idea, "template_key": "sdlc_v1"}
    if full_history:
        body["config"] = {"params": {"discussion": {"full_history": True}}}
    resp = client.post("/runs", json=body)
    resp.raise_for_status()
    return resp.json()["run"]["id"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8099/api")
    parser.add_argument("--idea", default=DEFAULT_IDEA)
    parser.add_argument("--auto", action="store_true", help="自动批准所有门（Mock 演示用）")
    parser.add_argument("--demo-reject", action="store_true",
                        help="在需求门演示一次驳回 + 反馈 + 重跑")
    parser.add_argument("--full-history", action="store_true",
                        help="打开 discussion.full_history（对照实验用）")
    parser.add_argument("--timeout", type=int, default=3600,
                        help="等待运行的超时时间（秒）；真实模型要留够时间，默认 3600")
    parser.add_argument("--record-evidence", metavar="DIR",
                        help="跑完后调用 tools/evidence_record.py，把回执写进证据根目录 DIR")
    return parser


def show_gate(snap: dict, gate: dict) -> None:
    node = next((n for n in snap["nodes"] if n["id"] == gate["node_id"]), None)
    print("\n" + "=" * 66)
    print(f"[门] {node['name'] if node else gate['node_key']}  ({gate['node_key']})")
    print(f"     阶段：{node['phase'] if node else '-'}  状态：{gate['status']}")
    for kind in ("proposal", "requirement", "design", "task"):
        art = next((a for a in snap["artifacts"] if a["kind"] == kind and a["status"] == "active"), None)
        if art:
            print(f"     工件：{kind} v{art['version']}  {art['path']}")
    print("=" * 66)


def decide(client: httpx.Client, gate: dict, action: str, **kwargs) -> None:
    resp = client.post(f"/gates/{gate['id']}/{action}", json=kwargs)
    if resp.status_code >= 400:
        raise SystemExit(f"门决策失败：{resp.status_code} {resp.text}")
    data = resp.json()
    print(f"[门] {action} -> {data.get('status')}", end="")
    if data.get("reset_nodes"):
        print(f"；重置 {len(data['reset_nodes'])} 个节点：{data['reset_nodes']}")
    else:
        print()


def approve_gate(client: httpx.Client, gate: dict) -> None:
    """按确认点的类型作答：会议内的确认点要带决定的内容，工件门直接通过。"""
    kind = gate.get("kind") or ""
    if kind == "clarify":
        questions = (gate.get("payload") or {}).get("questions") or []
        decide(client, gate, "approve", decided_by="demo",
               data={"answers": ["以背景材料为准"] * max(1, len(questions))})
    elif kind == "roster":
        decide(client, gate, "approve", decided_by="demo")
    elif kind == "consensus":
        decide(client, gate, "approve", decided_by="demo", data={"option": "integrate"})
    elif kind == "escalation":
        decide(client, gate, "approve", decided_by="demo", data={"option": "accept"})
    else:
        decide(client, gate, "approve", decided_by="demo")


def manual_decide(client: httpx.Client, gate: dict, ask=input, run_id: str = "") -> None:
    """手动处理一个确认点：按类型提问；会议内确认点驳回时不带 target_node。"""
    kind = gate.get("kind") or ""
    if kind == "clarify":
        questions = (gate.get("payload") or {}).get("questions") or []
        answers = [ask(f"{question}\n答（留空=按假设处理）：").strip() for question in questions]
        decide(client, gate, "approve", decided_by="human", data={"answers": answers})
    elif kind == "roster":
        if (ask("通过(a) / 驳回并给意见(r)? [a]").strip().lower() or "a") == "r":
            feedback = ask("驳回意见：").strip()
            decide(client, gate, "reject", feedback=feedback, decided_by="human")
        else:
            decide(client, gate, "approve", decided_by="human")
    elif kind == "consensus":
        choice = ask("整合成稿(i) / 继续讨论(c) / 交主持人裁决(d)? [i]").strip().lower() or "i"
        if choice == "d":
            decide(client, gate, "approve", decided_by="human", data={"option": "delegate"})
        elif choice == "c":
            guidance = ask("继续讨论的指导语（可留空）：").strip()
            decide(client, gate, "approve", decided_by="human",
                   data={"option": "continue"}, feedback=guidance)
        else:
            decide(client, gate, "approve", decided_by="human", data={"option": "integrate"})
    elif kind == "escalation":
        if (ask("接受现状(a) / 带意见再回流一轮(r)? [a]").strip().lower() or "a") == "r":
            feedback = ask("回流意见：").strip()
            decide(client, gate, "reject", feedback=feedback, decided_by="human")
        else:
            decide(client, gate, "approve", decided_by="human", data={"option": "accept"})
    else:
        # 运行级的工件门：三选一，驳回时照旧指定退回节点。
        action = ask("通过(a) / 驳回(r) / 编辑后通过(e)? [a] ").strip().lower() or "a"
        if action == "r":
            feedback = ask("驳回反馈：").strip()
            target = ask("退回节点 key：").strip()
            decide(client, gate, "reject", feedback=feedback,
                   target_node=target, decided_by="human")
        elif action == "e":
            kind = ask("工件类型：").strip()
            art = client.get(f"/runs/{run_id}/artifacts/{kind}").json()
            body = art["body"] + "\n\n## 人工补充\n\n（此处由审批人补充。）\n"
            client.patch(f"/runs/{run_id}/artifacts/{kind}",
                         json={"body": body, "status": "approved"})
            decide(client, gate, "approve", decided_by="human")
        else:
            decide(client, gate, "approve", decided_by="human")


def replay_argv(argv: list[str]) -> list[str]:
    """去掉 `--record-evidence`，否则复跑命令会把记录动作再执行一遍。"""
    kept: list[str] = []
    skip_next = False
    for arg in argv:
        if skip_next:
            skip_next = False
            continue
        if arg == "--record-evidence":
            skip_next = True
            continue
        if arg.startswith("--record-evidence="):
            continue
        kept.append(arg)
    return kept


def quote_arg(arg: str) -> str:
    return f'"{arg}"' if any(char.isspace() for char in arg) else arg


def record_evidence(
    *, evidence_root: Path, snapshot: dict, run: dict, started_at: float,
    demo_reject: bool = False,
) -> int:
    """把最终快照交给记录器；默认行为不变，只有传了 `--record-evidence` 才会走这里。"""
    if run.get("status") != "finished":
        print("[evidence] 运行未完成，不写证据；修好后重跑")
        return 2
    duration_ms = int((time.monotonic() - started_at) * 1000)
    run_id = str(run.get("id") or "")
    prefix = "reject" if demo_reject else "auto"
    topic = f"e2e-{prefix}-{run_id.lower()}"
    command = " ".join(quote_arg(arg) for arg in [sys.executable, *replay_argv(sys.argv)])
    cwd = os.path.relpath(os.getcwd(), ROOT).replace("\\", "/")

    with tempfile.TemporaryDirectory(prefix="e2e-evidence-") as tmp:
        snapshot_path = Path(tmp) / "snapshot.json"
        snapshot_path.write_text(
            json.dumps(snapshot, ensure_ascii=False), encoding="utf-8",
        )
        cmd = [
            sys.executable, str(ROOT / "tools" / "evidence_record.py"),
            "--root", str(ROOT),
            "--snapshot", str(snapshot_path),
            "--evidence-dir", str(evidence_root),
            "--topic", topic,
            "--command", command,
            "--cwd", cwd,
            "--conclusion", "通过",
            "--exit-code", "0",
            "--duration-ms", str(duration_ms),
            "--network", "mock",
            "--provider", "mock",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.returncode != 0:
        print(f"[evidence] 记录失败（exit {proc.returncode}）：{proc.stderr.strip()}", file=sys.stderr)
        return proc.returncode
    return 0


def main() -> None:
    started_at = time.monotonic()
    parser = build_parser()
    args = parser.parse_args()

    with httpx.Client(base_url=args.base, timeout=60.0) as client:
        ensure_provider(client)
        run_id = create_run(client, args.idea, full_history=args.full_history)
        print(f"[run] {run_id} 已创建，idea 已落盘")

        rejected = False
        deadline = time.time() + args.timeout
        last_status = None
        while time.time() < deadline:
            snap = snapshot(client, run_id)
            run = snap["run"]
            if run["status"] != last_status:
                print(f"[run] 状态：{run['status']}  阶段：{run.get('current_phase') or '-'}")
                last_status = run["status"]
            if run["status"] in ("finished", "failed", "stopped"):
                break
            if run["status"] == "waiting_human":
                gate = next((g for g in snap["gates"] if g["status"] == "open"), None)
                if gate is None:
                    time.sleep(0.5)
                    continue
                show_gate(snap, gate)
                if args.demo_reject and not rejected and gate["node_key"] == "gate_requirement":
                    rejected = True
                    decide(client, gate, "reject",
                           feedback="需求规格的 R1 缺少验收标准，请补充 Given/When/Then。",
                           target_node="requirement", decided_by="demo")
                    continue
                if args.auto:
                    approve_gate(client, gate)
                else:
                    manual_decide(client, gate, run_id=run_id)
                continue
            time.sleep(0.6)

        snap = snapshot(client, run_id)
        run = snap["run"]
        print("\n" + "#" * 66)
        print(f"# 结果：{run['status']}  错误：{run.get('error')}")
        usage = snap["usage"]
        print(f"# 用量：in={usage['tokens_in']} out={usage['tokens_out']} "
              f"剩余预算={usage['remaining']}/{usage['budget']}")
        print("# 工件：")
        for art in snap["artifacts"]:
            if art["status"] == "active":
                print(f"#   - {art['kind']:<12} v{art['version']}  {art['path']}")
        print("# 任务：")
        for task in snap["tasks"]:
            print(f"#   - {task['task_uid']:<6} wave {task['wave']}  {task['status']:<8} {task['title']}")
        print("# 节点：")
        for node in snap["nodes"]:
            print(f"#   - {node['node_key']:<14} {node['status']:<14} attempts={node['attempts']}")
        print("#" * 66)
        if args.record_evidence and run["status"] == "finished":
            evidence_root = Path(args.record_evidence).resolve()
            code = record_evidence(
                evidence_root=evidence_root, snapshot=snap, run=run,
                started_at=started_at, demo_reject=args.demo_reject,
            )
            if code != 0:
                raise SystemExit(code)
        if run["status"] == "finished":
            changelog = client.get(f"/runs/{run_id}/artifacts/changelog").json()
            print("\n" + changelog["body"][:1200])
        else:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
