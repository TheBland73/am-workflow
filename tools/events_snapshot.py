#!/usr/bin/env python3
r"""事件名清单快照：把 emit 调用点固化成可校验的契约。

对应 `docs/refactor/plans/04-过程资产.md` A7 与 §3.9：

* `specs/events/events.json` 由 `emit(...)` / `.emit(...)` 调用点生成（事件总线）；
* 另列 `transport_events`：`emit_token(...)` 与 `plan_bus.publish(...)` 这类
  不落库的传输事件，前端同样消费，不能从契约里漏掉；
* `specs/events/payloads/<event_name>.schema.json` 手写，只覆盖前端 reducer
  真正读字段的事件；清单里没有的事件名不许建 schema；
* `specs/events/CHANGELOG.md` 记兼容性规则（增字段 = minor，改名/删 = major）。

用法（仓库根）：
    .\.venv\Scripts\python.exe tools\events_snapshot.py --write
    .\.venv\Scripts\python.exe tools\events_snapshot.py --check
    .\.venv\Scripts\python.exe tools\events_snapshot.py --check --json

退出码：0 = 快照与代码一致；1 = 缺项/多项/schema 不合法；2 = 参数或目录缺失。
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_REL = Path("specs/events/events.json")
PAYLOAD_DIR_REL = Path("specs/events/payloads")
SOURCE_REL = Path("backend/app")

# 这些调用点产生 transport 事件（不落库或走 plan_bus），它们不是 `emit`，
# 但前端按事件名订阅，所以必须进同一份契约。
TRANSPORT_HELPERS = {
    "emit_token": "node_token",
}


def _constant_strings(tree: ast.Module) -> dict[str, str]:
    """模块级常量名 → 字符串值；同名多值时丢弃（避免误判）。"""
    values: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
            value = node.value
        else:
            continue
        if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                values.setdefault(target.id, set()).add(value.value)
    return {name: next(iter(found)) for name, found in values.items() if len(found) == 1}


def _call_name(node: ast.expr) -> tuple[str, bool]:
    """返回 (函数名, 是否方法调用)。`emit(...)` → ("emit", False)，`rc.emit(...)` → ("emit", True)。"""
    if isinstance(node, ast.Name):
        return node.id, False
    if isinstance(node, ast.Attribute):
        return node.attr, True
    return "", False


def _literal_name(node: ast.expr | None, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    return None


def _emit_argument(node: ast.Call, *, method: bool) -> ast.expr | None:
    if method:
        # rc.emit("node_log", {...})：事件名是第一个位置参数。
        return node.args[0] if node.args else None
    # emit(run_id, "run_finished", ...)：第二个位置参数，或 type_=/type= 关键字。
    if len(node.args) > 1:
        return node.args[1]
    for keyword in node.keywords:
        if keyword.arg in {"type_", "type"}:
            return keyword.value
    return None


def _plan_bus_event(node: ast.Call) -> ast.expr | None:
    if not isinstance(node.func, ast.Attribute) or node.func.attr != "publish":
        return None
    receiver = node.func.value
    if not (isinstance(receiver, ast.Name) and receiver.id == "plan_bus"):
        return None
    return node.args[1] if len(node.args) > 1 else None


def collect(root: Path) -> dict:
    """扫描 backend/app 下的事件调用点，返回快照载荷（无时间戳，保证可复现）。"""
    source = root / SOURCE_REL
    events: dict[str, set[str]] = {}
    transports: dict[str, set[str]] = {}

    trees: list[tuple[str, ast.Module]] = []
    for path in sorted(source.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        try:
            trees.append((rel, ast.parse(path.read_text(encoding="utf-8"))))
        except (OSError, SyntaxError):
            continue

    # 跨模块常量：`EVENT_RUN_PAUSED` 定义在 events.py、在 control.py 被 emit 引用，
    # 只看本模块会漏掉。同名常量值唯一才允许解析，避免撞名误判。
    global_values: dict[str, set[str]] = {}
    for _, tree in trees:
        for name, value in _constant_strings(tree).items():
            global_values.setdefault(name, set()).add(value)
    shared = {name: next(iter(found)) for name, found in global_values.items() if len(found) == 1}

    for rel, tree in trees:
        constants = {**shared, **_constant_strings(tree)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name, method = _call_name(node.func)
            site = f"{rel}:{node.lineno}"
            if name == "emit":
                argument = _emit_argument(node, method=method)
                event_name = _literal_name(argument, constants)
                if event_name:
                    events.setdefault(event_name, set()).add(site)
            elif name in TRANSPORT_HELPERS:
                transports.setdefault(TRANSPORT_HELPERS[name], set()).add(site)
                continue
            plan_event = _plan_bus_event(node)
            if plan_event is not None:
                event_name = _literal_name(plan_event, constants)
                if event_name:
                    transports.setdefault(event_name, set()).add(site)

    def as_list(mapping: dict[str, set[str]]) -> list[dict]:
        return [
            {"name": name, "sites": sorted(mapping[name])}
            for name in sorted(mapping)
        ]

    event_list = as_list(events)
    transport_list = as_list(transports)
    return {
        "schema_version": 1,
        "generated_by": "tools/events_snapshot.py",
        "emit_count": len(event_list),
        "events": event_list,
        "transport_count": len(transport_list),
        "transport_events": transport_list,
    }


def dump(snapshot: dict) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"


def load_snapshot(root: Path) -> tuple[dict | None, list[str]]:
    path = root / SNAPSHOT_REL
    if not path.is_file():
        return None, [f"快照不存在：{SNAPSHOT_REL.as_posix()}；先运行 --write"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"快照无法解析：{exc}"]
    if not isinstance(data, dict):
        return None, ["快照顶层必须是对象"]
    return data, []


def _names(entries: object) -> set[str]:
    if not isinstance(entries, list):
        return set()
    return {
        str(item.get("name"))
        for item in entries
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def compare(snapshot: dict, current: dict) -> list[str]:
    problems: list[str] = []
    for key, label in (
        ("events", "emit 事件"),
        ("transport_events", "transport 事件"),
    ):
        stored = _names(snapshot.get(key))
        computed = _names(current.get(key))
        missing = sorted(computed - stored)
        stale = sorted(stored - computed)
        if missing:
            problems.append(f"{label}有调用点但不在快照：{', '.join(missing)}")
        if stale:
            problems.append(f"{label}快照里有、代码里找不到：{', '.join(stale)}")
    if snapshot.get("emit_count") != len(_names(current.get("events"))):
        problems.append(
            f"emit_count 不一致：快照 {snapshot.get('emit_count')}，"
            f"实际 {len(_names(current.get('events')))}"
        )
    if snapshot.get("transport_count") != len(_names(current.get("transport_events"))):
        problems.append(
            f"transport_count 不一致：快照 {snapshot.get('transport_count')}，"
            f"实际 {len(_names(current.get('transport_events')))}"
        )
    return problems


def check_payloads(root: Path, current: dict) -> list[str]:
    """payload schema 的名字必须出现在清单里，且是合法的 JSON Schema 骨架。"""
    directory = root / PAYLOAD_DIR_REL
    if not directory.is_dir():
        return [f"payload 目录不存在：{PAYLOAD_DIR_REL.as_posix()}"]
    known = _names(current.get("events")) | _names(current.get("transport_events"))
    problems: list[str] = []
    for path in sorted(directory.glob("*.schema.json")):
        event_name = path.name[: -len(".schema.json")]
        if event_name not in known:
            problems.append(f"{path.relative_to(root).as_posix()}：事件名 {event_name} 不在清单里")
            continue
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"{path.relative_to(root).as_posix()}：无法解析（{exc}）")
            continue
        if not isinstance(schema, dict) or schema.get("type") != "object":
            problems.append(f"{path.relative_to(root).as_posix()}：顶层必须是 type=object 的 schema")
            continue
        if not isinstance(schema.get("properties"), dict):
            problems.append(f"{path.relative_to(root).as_posix()}：缺少 properties 对象")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="事件名清单快照")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="重新生成 specs/events/events.json")
    mode.add_argument("--check", action="store_true", help="与快照比对")
    parser.add_argument("--json", action="store_true", help="输出机读汇总")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    source = root / SOURCE_REL
    if not source.is_dir():
        print(f"[events] 源码目录不存在：{source}", file=sys.stderr)
        return 2

    current = collect(root)
    if args.write:
        path = root / SNAPSHOT_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump(current), encoding="utf-8", newline="\n")
        print(
            f"[events] 已写入 {SNAPSHOT_REL.as_posix()}："
            f"emit {current['emit_count']} 个、transport {current['transport_count']} 个"
        )
        return 0

    snapshot, problems = load_snapshot(root)
    if snapshot is not None:
        problems.extend(compare(snapshot, current))
    problems.extend(check_payloads(root, current))
    code = 1 if problems else 0
    if args.json:
        print(json.dumps(
            {
                "ok": code == 0,
                "emit_count": current["emit_count"],
                "transport_count": current["transport_count"],
                "problems": problems,
            },
            ensure_ascii=False, indent=2,
        ))
        return code
    for item in problems:
        print(f"[events] {item}")
    print(
        f"\n事件清单：emit {current['emit_count']} 个、transport {current['transport_count']} 个；"
        f"问题 {len(problems)} 条；退出码 {code}"
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
