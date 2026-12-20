#!/usr/bin/env python3
"""#38 验收：讨论契约与 pm/architect/planner 讨论提示（D-098 非实现方编写）。

仅经包根公开 API（se.roles / se.runtime）离线断言：三角色声明 discussion_transcript
切片（only_for=discussion）并保持既有配置；各自暴露固定视角 + 统一信封发言契约
（files_modified/evidence 为空，payload={claim, evidence:[{ref,quote}], risk,
response_to, stop}）且不含旧 P-DISCUSSION 单发 artifact 指令；DISCUSSION_OUTPUT_SCHEMA
严格；validate_role_payload 接受合法讨论/文档载荷（含 legacy document）并拒绝验收
列出的非法载荷；六份文档提示仍可生成，roles / planning_prompts 单测回归通过。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PERSPECTIVE = {
    "pm": ("提案", "用户价值", "范围取舍"),
    "architect": ("可行性", "架构", "边界风险"),
    "planner": ("可执行性", "依赖顺序", "拆票代价"),
}
DOC_ARTIFACT = {"pm": "proposal.md", "architect": "design.md", "planner": "task.md"}
OUTPUTS = {
    "pm": ("goal", "proposal", "requirement", "spec"),
    "architect": ("design",),
    "planner": ("task",),
}
FIELDS = {"claim", "evidence", "risk", "response_to", "stop"}
DOC_TASKS = ("P-PROPOSAL", "P-REQUIREMENT", "P-SPEC", "P-DESIGN", "P-TEST", "P-TASK")
_DEL = object()


def _ok(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _token(text: str, word: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text) is not None


def _near(text: str, field: str, words: tuple[str, ...], after: int = 120) -> bool:
    low = text.lower()
    for m in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(field)}(?![A-Za-z0-9_])", text):
        win = low[max(0, m.start() - 20) : m.end() + after]
        if any(w.lower() in win for w in words):
            return True
    return False


def _empty_list(text: str, field: str) -> bool:
    if re.search(rf'["\'`]?{re.escape(field)}["\'`]?[:：]?\[\]', re.sub(r"\s+", "", text)):
        return True
    return any(
        any(
            w in text[m.end() : m.end() + 40]
            for w in ("空数组", "空列表", "empty array", "empty list")
        )
        for m in re.finditer(re.escape(field), text)
    )


def _types(node: Any) -> set[str]:
    if not isinstance(node, dict):
        return set()
    raw = node.get("type")
    out = {raw} if isinstance(raw, str) else {x for x in raw or [] if isinstance(x, str)}
    for key in ("anyOf", "oneOf"):
        for branch in node.get(key) or []:
            out |= _types(branch)
    return out


def _expect_reject(validate: Any, role: str, kind: str, payload: Any, label: str) -> None:
    try:
        validate(role, kind, payload)
    except ValueError:
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"#38 {role}/{kind}「{label}」应抛 ValueError，实际 {type(exc).__name__}: {exc}"
        ) from None
    raise AssertionError(f"#38 {role}/{kind} 接受了非法用例「{label}」：{payload!r}")


def _imports() -> tuple[Any, Any, Any, Any, Any]:
    try:
        from se.roles import load_roles
        from se.runtime import (
            DISCUSSION_OUTPUT_SCHEMA,
            discussion_system_prompt,
            planning_request,
            validate_role_payload,
        )
    except (ImportError, AttributeError) as exc:
        raise AssertionError(
            "#38 未实现：se.roles/se.runtime 缺少本票公开 API（load_roles / "
            f"discussion_system_prompt / DISCUSSION_OUTPUT_SCHEMA / validate_role_payload）：{exc}"
        ) from None
    return (
        load_roles,
        discussion_system_prompt,
        DISCUSSION_OUTPUT_SCHEMA,
        validate_role_payload,
        planning_request,
    )


def _check_roles(load_roles: Any) -> dict[str, Any]:
    roles = load_roles()
    _ok(isinstance(roles, dict), "#38 load_roles() 必须返回 dict")
    for code in PERSPECTIVE:
        role = roles.get(code)
        _ok(role is not None, f"#38 load_roles() 缺少角色 {code!r}")
        slices = {s.name: s for s in role.inputs}
        _ok("discussion_transcript" in slices, f"#38 {code} 缺少 discussion_transcript 输入切片")
        _ok(
            slices["discussion_transcript"].only_for == "discussion",
            f"#38 {code} discussion_transcript.only_for={slices['discussion_transcript'].only_for!r}",
        )
        _ok(
            set(slices) == {"ticket", "upstream", "discussion_transcript"},
            f"#38 {code} inputs={sorted(slices)}",
        )
        _ok(tuple(role.outputs) == OUTPUTS[code], f"#38 {code} outputs={tuple(role.outputs)!r}")
        _ok(role.executor == "direct" and role.harness is None, f"#38 {code} executor/harness 变化")
        # #70 (direct-role-model-alignment) aligned direct role models to the
        # configured OpenAI-compatible provider model (se.toml [model].name);
        # the capability assertion from #38 is unchanged.
        _ok(
            role.model == "deepseek-chat" and role.capabilities == (),
            f"#38 {code} direct model/capabilities 变化：{role.model!r}/{role.capabilities!r}",
        )
    print("OK #38 roles discussion_transcript only_for=discussion preserved=3")
    return roles


def _check_prompts(discussion_system_prompt: Any, roles: dict[str, Any]) -> None:
    prompts = []
    for code, tokens in PERSPECTIVE.items():
        text = discussion_system_prompt(code)
        _ok(
            isinstance(text, str) and bool(text.strip()),
            f"#38 discussion_system_prompt({code}) 非非空字符串",
        )
        _ok(text in roles[code].prompt, f"#38 {code} role.prompt 未暴露讨论提示")
        prompts.append(re.sub(r"\s+", " ", text).strip())
        for tok in tokens:
            _ok(tok in text, f"#38 {code} 讨论提示缺少固定视角关键词 {tok!r}")
        for f in (*FIELDS, "files_modified", "payload", "ref", "quote"):
            _ok(_token(text, f), f"#38 {code} 讨论提示缺字段 {f!r}")
        _ok(_empty_list(text, "files_modified"), f"#38 {code} 未要求信封 files_modified: []")
        _ok(_empty_list(text, "evidence"), f"#38 {code} 未要求信封 evidence: []")
        _ok(
            _near(
                text,
                "claim",
                (
                    "非空",
                    "不为空",
                    "不能为空",
                    "不得为空",
                    "不可为空",
                    "必填",
                    "non-empty",
                    "nonempty",
                ),
            ),
            f"#38 {code} 未说明 claim 必须非空",
        )
        _ok(
            _near(
                text,
                "evidence",
                (
                    "至少一条",
                    "至少一项",
                    "至少1",
                    "不得为空",
                    "不能为空",
                    "非空",
                    "不为空",
                    "non-empty",
                    "at least",
                ),
            ),
            f"#38 {code} 未说明 evidence 不得为空",
        )
        _ok(
            _near(
                text,
                "evidence",
                ("定位", "可定位", "locatable", "行号", "原文", "出处", "ref", "quote"),
            )
            or _near(text, "ref", ("定位", "可定位", "locatable", "行号", "原文", "出处", "文档")),
            f"#38 {code} 未说明 evidence 可定位",
        )
        _ok(
            _near(text, "risk", ("空字符串", "空串", "留空", "为空", "empty string", '""')),
            f"#38 {code} 未说明 risk 无新增为空字符串",
        )
        _ok(
            _near(
                text,
                "response_to",
                ("null", "none", "发言", "utterance", "已有", "现有", "上一条", "id"),
            ),
            f"#38 {code} 未说明 response_to 为 null 或已有发言 ID",
        )
        _ok(
            _near(text, "stop", ("boolean", "bool", "布尔", "true", "false")),
            f"#38 {code} 未说明 stop 为布尔值",
        )
        compact = re.sub(r"\s+", "", text)
        _ok(
            not re.search(r'["\']?artifact["\']?[:：]["\']?[A-Za-z0-9_-]+\.md', compact),
            f"#38 {code} 讨论提示仍含旧单发 artifact 指令",
        )
    _ok(len(set(prompts)) == 3, "#38 三个讨论提示必须各不相同")
    print("OK #38 discussion_prompts perspectives=3 envelope=unified separated=true")


def _check_schema(schema: Any) -> None:
    _ok(isinstance(schema, dict), "#38 DISCUSSION_OUTPUT_SCHEMA 必须是 dict")
    _ok(schema.get("type") == "object", f"#38 schema.type={schema.get('type')!r}")
    _ok(schema.get("additionalProperties") is False, "#38 schema.additionalProperties 必须为 false")
    props = schema.get("properties")
    _ok(isinstance(props, dict) and set(props) == FIELDS, f"#38 schema.properties={props!r}")
    req = schema.get("required")
    _ok(isinstance(req, list) and set(req) == FIELDS, f"#38 schema.required={req!r}")
    _ok(
        "string" in _types(props["claim"]) and "string" in _types(props["risk"]),
        "#38 claim/risk 应为 string",
    )
    _ok("boolean" in _types(props["stop"]), "#38 stop 应为 boolean")
    rt = _types(props["response_to"])
    _ok(
        "string" in rt and ("null" in rt or props["response_to"].get("nullable") is True),
        f"#38 response_to={props['response_to']!r}",
    )
    ev = props["evidence"]
    _ok("array" in _types(ev), "#38 evidence 应为 array")
    items = ev.get("items")
    _ok(isinstance(items, dict), "#38 evidence.items 应为 object")
    _ok(
        {"ref", "quote"} <= set(items.get("required") or []),
        f"#38 evidence.items.required={items.get('required')!r}",
    )
    _ok(
        {"ref", "quote"} <= set(items.get("properties") or {}),
        "#38 evidence.items.properties 缺 ref/quote",
    )
    print("OK #38 DISCUSSION_OUTPUT_SCHEMA strict=true evidence_items=ref,quote")


def _check_validator(validate: Any) -> int:
    n = 0
    for role in PERSPECTIVE:
        disc = {
            "claim": f"{role} 主张：聚焦最小闭环",
            "evidence": [
                {"ref": "docs/spec-runtime.md#4.12", "quote": "一次发言 = 一次 discussion 票派发"}
            ],
            "risk": "",
            "response_to": None
            if role == "pm"
            else ("pm-R1" if role == "architect" else "architect-R1"),
            "stop": role == "planner",
        }
        validate(role, "discussion", disc)
        validate(role, "doc", {"artifact": DOC_ARTIFACT[role], "content": "## 正文\n\n内容"})
        validate(role, "doc", {"document": "# legacy document"})
        n += 3
        bad: list[tuple[str, Any]] = []

        def mut(label: str, **ch: Any) -> None:
            p = dict(disc)
            for k, v in ch.items():
                p.pop(k, None) if v is _DEL else p.__setitem__(k, v)
            bad.append((label, p))

        mut("empty claim", claim="")
        mut("whitespace claim", claim="   ")
        mut("claim non-string", claim=123)
        mut("empty evidence", evidence=[])
        mut("evidence non-list", evidence={"ref": "r", "quote": "q"})
        mut("item missing ref", evidence=[{"quote": "q"}])
        mut("item missing quote", evidence=[{"ref": "r"}])
        mut("item empty ref", evidence=[{"ref": "", "quote": "q"}])
        mut("item empty quote", evidence=[{"ref": "r", "quote": "   "}])
        mut("item not dict", evidence=["r"])
        mut("risk non-string", risk=123)
        mut("risk null", risk=None)
        mut("response_to non-string", response_to=42)
        mut("response_to empty", response_to="")
        mut("response_to whitespace", response_to="   ")
        mut("stop int", stop=1)
        mut("stop string", stop="true")
        mut("extra property", extra="x")
        for f in sorted(FIELDS):
            mut(f"missing {f}", **{f: _DEL})
        bad += [("non-dict discussion", ["x"]), ("none discussion", None)]
        for label, payload in bad:
            _expect_reject(validate, role, "discussion", payload, label)
            n += 1
        bad_doc: list[tuple[str, Any]] = [
            ("doc missing content", {"artifact": DOC_ARTIFACT[role]}),
            ("doc missing artifact", {"content": "x"}),
            ("doc extra property", {"artifact": DOC_ARTIFACT[role], "content": "x", "extra": 1}),
            ("doc artifact non-string", {"artifact": 1, "content": "x"}),
            ("doc content non-string", {"artifact": DOC_ARTIFACT[role], "content": 1}),
            ("legacy extra property", {"document": "x", "extra": 1}),
            ("legacy non-string", {"document": 1}),
            ("empty doc", {}),
            ("non-dict doc", ["x"]),
        ]
        for label, payload in bad_doc:
            _expect_reject(validate, role, "doc", payload, label)
            n += 1
    print(f"OK #38 validate_role_payload cases={n} roles=pm,architect,planner")
    return n


def _check_planning(planning_request: Any) -> None:
    for task in DOC_TASKS:
        req = planning_request(task, idea="verify #38")
        _ok(isinstance(req, dict), f"#38 planning_request({task}) 应返回 dict")
        _ok(
            isinstance(req.get("system"), str) and bool(req["system"].strip()),
            f"#38 {task} system 为空",
        )
        _ok(
            isinstance(req.get("prompt"), str) and bool(req["prompt"].strip()),
            f"#38 {task} prompt 为空",
        )
        _ok(isinstance(req.get("schema"), dict) and bool(req["schema"]), f"#38 {task} schema 为空")
    print(f"OK #38 remaining_planning_prompts={len(DOC_TASKS)}")


def _check_pytest() -> str:
    cmd = [
        shutil.which("uv") or "uv",
        "run",
        "pytest",
        "-q",
        "tests/unit/test_roles.py",
        "tests/unit/test_planning_prompts.py",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AssertionError(f"#38 回归 pytest 启动/超时失败：{exc}") from None
    if proc.returncode != 0:
        raise AssertionError(
            f"#38 回归 pytest 失败 rc={proc.returncode}\nSTDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}"
        )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return lines[-1] if lines else "passed"


def main() -> int:
    load_roles, disc_prompt, schema, validate, planning_request = _imports()
    roles = _check_roles(load_roles)
    _check_prompts(disc_prompt, roles)
    _check_schema(schema)
    cases = _check_validator(validate)
    _check_planning(planning_request)
    summary = _check_pytest()
    print(
        f"OK #38 roles=3 discussion_prompts=3 schema=strict payload_cases={cases} pytest={summary!r}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
