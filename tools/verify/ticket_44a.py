#!/usr/bin/env python3
"""#44a 验收：evaluator-role-contract（D-098 非实现方独立编写）。

仅经包根公开 API（``se.roles`` / ``se.config`` / ``se.evaluation`` /
``se.runtime``）与仓库文件校验 spec-evaluation §2.2–2.3、§10.1–10.4 与
CONTRACT §6/#44a 验收：

1. ``roles/evaluator/{role.yaml,prompt.md,output.schema.json}`` 存在且加载为第 8 个
   角色（direct / 无 harness / capabilities [] / outputs 仅 evaluation_review /
   skills []），prompt 三席标记块非空、互异、含席位视角与只读/结构化输出规则，
   输出 schema 严格且可被 ``se.runtime.validate_role_payload`` 校验。
2. ``se.roles.load_roles()`` 恰返回 8 个角色；原七角色 executor/harness/
   capabilities/outputs 保持不变（pm outputs 增加 goal），并覆盖目录缺失/多余、
   未知字段/能力/切片/输出、direct+harness、cli 缺 harness、evaluator 变异等负面用例。
3. ``roles/pm/prompt.md`` 追加 P-GOAL 与 author-revision 标记块，既有六份文档
   planning prompt 的基线 SHA-256 逐字不变。
4. ``se.config.load_config`` 新增 ``[evaluation]`` 默认与覆盖/非法值/未知键校验。
5. ``se.evaluation`` 导出三个严格 schema、``evaluator_system_prompt``、
   ``goal_request``、``author_revision_request``，并校验席位提示词、目标请求与
   作者修订请求的 system/prompt/schema。

基线未实现时以 ``AssertionError("#44a ...")`` 失败（退出码 1），不泄漏
ImportError / KeyError traceback；通过时输出 ``OK #44a ...`` 并退出 0。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import se.evaluation as evaluation  # noqa: E402
    from se.config import load_config  # noqa: E402
    from se.roles import load_roles  # noqa: E402
    from se.runtime import planning_request, validate_role_payload  # noqa: E402
except (ImportError, ModuleNotFoundError) as exc:
    raise AssertionError(f"#44a 未实现：缺少公开包入口（{exc}）") from None

ROLES = REPO / "roles"
EXPECTED_ROLES = (
    "architect",
    "coder",
    "evaluator",
    "fixer",
    "planner",
    "pm",
    "reviewer",
    "tester",
)
ROLE_FILES = ("role.yaml", "prompt.md", "output.schema.json")
SEATS = ("requirement", "feasibility", "delivery")
ALLOWED_SLICES = frozenset(
    {
        "ticket",
        "design_section",
        "test_cases",
        "discussion_transcript",
        "prior_diff",
        "prior_evidence",
        "upstream",
        "diff",
    }
)
EXISTING_ROLE_SHAPES: dict[str, tuple[str, str | None, frozenset[str], frozenset[str]]] = {
    "pm": ("direct", None, frozenset(), frozenset({"proposal", "requirement", "spec", "goal"})),
    "architect": ("direct", None, frozenset(), frozenset({"design"})),
    "planner": ("direct", None, frozenset(), frozenset({"task"})),
    "coder": ("cli", "claude", frozenset({"fs:read", "fs:write", "shell"}), frozenset()),
    "tester": ("direct", None, frozenset(), frozenset({"test"})),
    "reviewer": ("direct", None, frozenset(), frozenset({"review"})),
    "fixer": ("cli", "claude", frozenset({"fs:read", "fs:write", "shell"}), frozenset()),
}
REVIEW_FIELDS = (
    "schema_version",
    "review_id",
    "evaluation_id",
    "cycle_id",
    "round_no",
    "seat",
    "target",
    "plan_ref",
    "status",
    "findings",
    "prior_finding_reviews",
    "notes",
)
GOAL_FIELDS = (
    "schema_version",
    "goal_id",
    "idea",
    "confirmed_goals",
    "scope",
    "constraints",
    "decision_criteria",
    "acceptance_expectations",
    "clarifications",
    "open_questions",
)
FINDING_FIELDS = (
    "id",
    "seat",
    "severity",
    "kind",
    "category",
    "target",
    "claim",
    "evidence",
    "rationale",
    "missing_material",
    "required_change",
    "affected_goal_or_rule",
    "status",
)
EVIDENCE_FIELDS = ("source", "ref", "quote")
BASELINE_SHA256 = {
    "P-PROPOSAL": "098c14d49f789049e8930e2f13980a239af9b94f0774b9fd1adb7d215bb5ee57",
    "P-REQUIREMENT": "27057d9f1bf7b62a130d5ac691704fb22466a89b66c2f598690cbe2abc2adf9a",
    # #69 (generic-planning-prompts) reworded P-SPEC / P-DESIGN / P-TEST / P-TASK
    # to be project-agnostic; these frozen digests were updated with that
    # deliberate prompt-contract change.
    "P-SPEC": "d64eeec65b7f9997b71086c04ee3a05e1b6c8db4504c0192a5723e66d3fbd2b2",
    "P-DESIGN": "8c16ea082e30660c499a9e0aa7ecd13c2b831b7574f404296a6367afe2950dbe",
    "P-TEST": "f7e7c5c4582c4548ead41cf3090fa75b9efadf088c3f699380301a59fc27d9c3",
    "P-TASK": "b901734353004b412dd97d4947276feb13b0244594e02080fc08ee316f5d0020",
}
REQUIRED_EVALUATION_EXPORTS = (
    "GOAL_OUTPUT_SCHEMA",
    "REVIEW_OUTPUT_SCHEMA",
    "REVISION_AUTHOR_OUTPUT_SCHEMA",
    "evaluator_system_prompt",
    "goal_request",
    "author_revision_request",
)
PROPOSAL_TEXT = "# 建设方案\n\n## Context\n\nPRIOR-PROPOSAL-TEXT-44A\n"
ISO_NOW = "2026-12-19T00:00:00+00:00"


def _ok(condition: Any, message: str) -> None:
    if not condition:
        raise AssertionError(f"#44a {message}")


def _norm(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_prompt(text: str) -> str:
    text = _norm(text)
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def _text_hash(text: str) -> str:
    return "sha256:" + _sha256(_norm(text))


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + _sha256(raw)


def _version(value: Any) -> str:
    return _canonical_hash(value).split(":", 1)[1][:8]


def _extract_block(text: str, begin: str, end: str, label: str) -> str:
    text = _norm(text)
    start = text.find(begin)
    _ok(start >= 0, f"{label} 缺少起始标记 {begin}")
    start += len(begin)
    stop = text.find(end, start)
    _ok(stop >= 0, f"{label} 缺少结束标记 {end}")
    block = text[start:stop].strip()
    _ok(bool(block), f"{label} 标记块为空")
    return block


def _set_top_block(text: str, key: str, block: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(lines):
        if not replaced and re.match(rf"^{re.escape(key)}\s*:", lines[i]):
            out.append(block.rstrip("\n"))
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "" or nxt[0] in " \t-":
                    i += 1
                    continue
                break
            replaced = True
            continue
        out.append(lines[i])
        i += 1
    if not replaced:
        out.append(block.rstrip("\n"))
    return "\n".join(out).rstrip("\n") + "\n"


def _remove_top_block(text: str, key: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    removed = False
    while i < len(lines):
        if not removed and re.match(rf"^{re.escape(key)}\s*:", lines[i]):
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "" or nxt[0] in " \t-":
                    i += 1
                    continue
                break
            removed = True
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out).rstrip("\n") + "\n"


def _copy_roles(tmp: Path) -> Path:
    target = tmp / "roles"
    shutil.copytree(ROLES, target)
    return target


def _mutate_yaml(target: Path, role: str, transform: Any) -> None:
    path = target / role / "role.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(transform(text), encoding="utf-8")


def _expect_role_rejected(
    label: str, mutate: Any, *, default_harness: str | None = "claude"
) -> None:
    with tempfile.TemporaryDirectory(prefix="se-44a-role-") as raw:
        target = _copy_roles(Path(raw))
        mutate(target)
        try:
            load_roles(root=target, default_harness=default_harness)
        except ValueError:
            return
        except Exception as exc:  # noqa: BLE001 - surface as a clear red assertion
            raise AssertionError(
                f"#44a 角色负面用例 {label} 应抛 ValueError，实际 {type(exc).__name__}: {exc}"
            ) from None
    raise AssertionError(f"#44a 角色负面用例未被拒绝：{label}")


def _check_roles_dir() -> dict[str, Any]:
    _ok(ROLES.is_dir(), "仓库根 roles/ 不存在")
    dirs = sorted(path.name for path in ROLES.iterdir() if path.is_dir())
    _ok(
        dirs == list(EXPECTED_ROLES),
        f"roles/ 子目录必须恰好是 {', '.join(EXPECTED_ROLES)}；实际：{dirs}",
    )
    for role in EXPECTED_ROLES:
        for filename in ROLE_FILES:
            path = ROLES / role / filename
            _ok(path.is_file(), f"缺少文件：{path.relative_to(REPO)}")
    try:
        roles = load_roles()
    except Exception as exc:  # noqa: BLE001 - baseline loader mismatch is a red assertion
        raise AssertionError(f"load_roles() 失败：{type(exc).__name__}: {exc}") from None
    _ok(isinstance(roles, dict), f"load_roles() 必须返回 dict，实际 {type(roles).__name__}")
    _ok(
        set(roles) == set(EXPECTED_ROLES) and list(roles) == list(EXPECTED_ROLES),
        f"load_roles() 必须恰有 8 个排序角色键；实际：{list(roles)}",
    )
    return roles


def _check_role_contracts(roles: Mapping[str, Any]) -> None:
    evaluator = roles["evaluator"]
    _ok(evaluator.code == "evaluator", "evaluator.code 必须为 'evaluator'")
    _ok(evaluator.executor == "direct", f"evaluator.executor 应为 direct：{evaluator.executor!r}")
    _ok(evaluator.harness is None, f"evaluator.harness 应为 None：{evaluator.harness!r}")
    _ok(
        tuple(evaluator.capabilities) == (),
        f"evaluator.capabilities 应为 ()：{evaluator.capabilities!r}",
    )
    _ok(tuple(evaluator.skills) == (), f"evaluator.skills 应为 ()：{evaluator.skills!r}")
    _ok(
        set(evaluator.outputs) == {"evaluation_review"} and len(evaluator.outputs) == 1,
        f"evaluator.outputs 必须恰为 evaluation_review：{evaluator.outputs!r}",
    )
    _ok(isinstance(evaluator.model, str) and evaluator.model.strip(), "evaluator.model 必须非空")
    _ok(isinstance(evaluator.prompt, str) and evaluator.prompt.strip(), "evaluator.prompt 必须非空")
    names = [item.name for item in evaluator.inputs]
    _ok(bool(names), "evaluator.inputs 不能为空")
    _ok("ticket" in names, f"evaluator.inputs 必须声明 ticket：{names!r}")
    _ok(len(names) == len(set(names)), f"evaluator.inputs 不得重复：{names!r}")
    _ok(
        set(names) <= ALLOWED_SLICES,
        f"evaluator.inputs 含未声明切片：{sorted(set(names) - ALLOWED_SLICES)}",
    )

    for code, (executor, harness, caps, outputs) in EXISTING_ROLE_SHAPES.items():
        role = roles[code]
        _ok(role.executor == executor, f"{code}.executor 应为 {executor}，实际 {role.executor!r}")
        _ok(role.harness == harness, f"{code}.harness 应为 {harness!r}，实际 {role.harness!r}")
        _ok(set(role.capabilities) == caps, f"{code}.capabilities 不符：{role.capabilities!r}")
        _ok(set(role.outputs) == outputs, f"{code}.outputs 不符：{role.outputs!r}")


def _check_evaluator_schema(roles: Mapping[str, Any], schema: Mapping[str, Any]) -> None:
    _ok(
        isinstance(evaluator_title := schema.get("title"), str) and evaluator_title.strip(),
        "output.schema.json 缺少非空 title",
    )
    _ok(
        schema.get("type") == "object",
        f"output.schema.json.type 应为 object：{schema.get('type')!r}",
    )
    _ok(
        schema.get("additionalProperties") is False,
        "output.schema.json.additionalProperties 必须为 false",
    )
    props = schema.get("properties")
    required = schema.get("required")
    _ok(isinstance(props, Mapping), "output.schema.json.properties 必须是对象")
    _ok(
        isinstance(required, Sequence) and not isinstance(required, (str, bytes)),
        "output.schema.json.required 必须是数组",
    )
    req_set = [str(item) for item in required]
    _ok(
        len(req_set) == len(set(req_set)) and set(req_set) == set(REVIEW_FIELDS),
        f"output.schema.json.required 必须恰为 Review 顶层 12 字段；实际：{req_set!r}",
    )
    _ok(
        set(props) == set(REVIEW_FIELDS),
        f"output.schema.json.properties 必须恰为 Review 顶层字段；实际：{sorted(props)}",
    )
    valid = _review_payload()
    evaluation.validate_record("review", valid)
    try:
        validate_role_payload("evaluator", "doc", valid)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"validate_role_payload('evaluator','doc', valid) 被拒绝：{type(exc).__name__}: {exc}"
        ) from None
    for label, bad in (
        ("未知顶层字段", {**valid, "unexpected": 1}),
        ("缺少 notes 字段", {key: value for key, value in valid.items() if key != "notes"}),
    ):
        try:
            validate_role_payload("evaluator", "doc", bad)
        except ValueError:
            continue
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"evaluator 非法载荷（{label}）应抛 ValueError，实际 {type(exc).__name__}"
            ) from None
        raise AssertionError(f"evaluator 非法载荷未被拒绝：{label}")


def _check_evaluator_prompt(roles: Mapping[str, Any]) -> None:
    prompt = _norm(roles["evaluator"].prompt)
    tokens: dict[str, tuple[tuple[str, ...], ...]] = {
        "requirement": (
            ("需求与范围", "requirement"),
            ("原始目标", "目标"),
            ("范围",),
            ("边界",),
        ),
        "feasibility": (
            ("技术可行性", "feasibility"),
            ("技术路线",),
            ("依赖",),
            ("风险",),
            ("依据",),
        ),
        "delivery": (
            ("交付与验证", "delivery"),
            ("工作",),
            ("完成标准",),
            ("可执行",),
            ("验证",),
        ),
    }
    blocks: list[str] = []
    seat_labels = {
        "requirement": "需求与范围",
        "feasibility": "技术可行性与风险",
        "delivery": "交付与验证",
    }
    for seat in SEATS:
        begin = f"<!-- se-evaluator-prompt: {seat} -->"
        end = "<!-- /se-evaluator-prompt -->"
        block = _extract_block(prompt, begin, end, f"roles/evaluator/prompt.md {seat}")
        blocks.append(block)
        for other in SEATS:
            if other != seat:
                _ok(
                    seat_labels[other] not in block,
                    f"evaluator {seat} 提示块混入了其他席位（{seat_labels[other]}）",
                )
        for group in tokens[seat]:
            _ok(
                any(token in block for token in group),
                f"evaluator {seat} 提示块缺少席位关键词 {group!r}",
            )
        _ok(
            any(
                word in block
                for word in ("只读", "不修改", "不得修改", "不改文件", "不改动", "不得改动")
            ),
            f"evaluator {seat} 提示块缺少只读/不改文件约束",
        )
        _ok(
            any(word in block for word in ("不执行", "不得执行", "不要执行")) and "指令" in block,
            f"evaluator {seat} 提示块缺少不执行方案指令约束",
        )
        _ok(
            any(
                word in block
                for word in ("JSON", "json", "结构化", "固定结构", "输出结构", "schema")
            ),
            f"evaluator {seat} 提示块缺少结构化输出说明",
        )
    _ok(len(set(blocks)) == len(SEATS), "evaluator 三席提示块必须互不相同")


def _check_loader_negatives() -> None:
    pm_yaml = (ROLES / "pm" / "role.yaml").read_text(encoding="utf-8")
    coder_yaml = (ROLES / "coder" / "role.yaml").read_text(encoding="utf-8")

    def missing_evaluator(target: Path) -> None:
        shutil.rmtree(target / "evaluator")

    def extra_dir(target: Path) -> None:
        (target / "unknown-role").mkdir()

    cases: list[tuple[str, Any, str | None]] = [
        ("缺少 evaluator 目录（7 目录）", missing_evaluator, "claude"),
        (
            "多余未知角色目录",
            extra_dir,
            "claude",
        ),
        (
            "pm 未知字段",
            lambda t: _mutate_yaml(t, "pm", lambda text: text.rstrip("\n") + "\nfoo: 1\n"),
            "claude",
        ),
        (
            "pm 未知能力",
            lambda t: _mutate_yaml(
                t,
                "pm",
                lambda text: _set_top_block(text, "capabilities", "capabilities:\n  - fs:exec"),
            ),
            "claude",
        ),
        (
            "direct 角色声明 harness",
            lambda t: _mutate_yaml(
                t, "pm", lambda text: _set_top_block(text, "harness", "harness: claude")
            ),
            "claude",
        ),
        (
            "cli 角色缺 harness 且无 default_harness",
            lambda t: _mutate_yaml(t, "coder", lambda text: _remove_top_block(text, "harness")),
            None,
        ),
        (
            "未知输入切片",
            lambda t: _mutate_yaml(
                t, "pm", lambda text: _set_top_block(text, "inputs", "inputs:\n  - name: files")
            ),
            "claude",
        ),
        (
            "未知输出类型",
            lambda t: _mutate_yaml(
                t, "pm", lambda text: _set_top_block(text, "outputs", "outputs:\n  - code")
            ),
            "claude",
        ),
        (
            "evaluator direct 声明 harness",
            lambda t: _mutate_yaml(
                t, "evaluator", lambda text: _set_top_block(text, "harness", "harness: claude")
            ),
            "claude",
        ),
        (
            "evaluator capabilities 非空",
            lambda t: _mutate_yaml(
                t,
                "evaluator",
                lambda text: _set_top_block(text, "capabilities", "capabilities:\n  - fs:read"),
            ),
            "claude",
        ),
        (
            "evaluator 未知字段",
            lambda t: _mutate_yaml(
                t, "evaluator", lambda text: text.rstrip("\n") + "\nunknown_field: 1\n"
            ),
            "claude",
        ),
    ]
    # Keep the baseline yaml text read above used: verify it is non-empty and uses
    # the mutation helpers (also documents that the original files exist).
    _ok(bool(pm_yaml.strip()) and bool(coder_yaml.strip()), "roles/pm|coder/role.yaml 为空")
    for label, mutate, default_harness in cases:
        _expect_role_rejected(label, mutate, default_harness=default_harness)


def _check_pm_prompt(roles: Mapping[str, Any]) -> tuple[str, str]:
    prompt = _norm(roles["pm"].prompt)
    goal_block = _extract_block(
        prompt,
        "<!-- se-planning-prompt: P-GOAL -->",
        "<!-- /se-planning-prompt -->",
        "roles/pm/prompt.md P-GOAL",
    )
    _ok(
        ("goal" in goal_block.lower())
        and any(word in goal_block for word in ("JSON", "json", "输出")),
        "roles/pm/prompt.md P-GOAL 块缺少 goal.json 输出说明",
    )
    revision_block = _extract_block(
        prompt,
        "<!-- se-evaluation-prompt: author-revision -->",
        "<!-- /se-evaluation-prompt -->",
        "roles/pm/prompt.md author-revision",
    )
    _ok(
        "proposal_content" in revision_block and "author_response" in revision_block,
        "author-revision 提示块缺少 proposal_content / author_response 输出说明",
    )
    _ok(
        any(word in revision_block for word in ("修改要求", "人工指令", "修订", "修改", "回应")),
        "author-revision 提示块缺少修改要求/人工指令说明",
    )
    for task_id, expected_sha in BASELINE_SHA256.items():
        try:
            system = _normalize_prompt(planning_request(task_id)["system"])
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"planning_request({task_id}) 失败：{type(exc).__name__}: {exc}"
            ) from None
        actual = _sha256(system)
        _ok(
            actual == expected_sha,
            f"{task_id} 既有规划 system prompt 哈希变化：{actual} != {expected_sha}",
        )
        _ok(
            any(system in _normalize_prompt(role.prompt) for role in roles.values()),
            f"{task_id} 的 system prompt 不再逐字出现在 roles/*/prompt.md",
        )
    return goal_block, revision_block


def _check_config() -> None:
    with tempfile.TemporaryDirectory(prefix="se-44a-cfg-") as raw:
        tmp = Path(raw)
        default = load_config(tmp / "missing.toml")
        _ok(hasattr(default, "evaluation"), "se.config.Config 缺少 evaluation 节")
        ev = default.evaluation
        _ok(
            ev.max_revisions == 2, f"evaluation.max_revisions 默认应为 2，实际 {ev.max_revisions!r}"
        )
        _ok(
            ev.checklist_version == "se-evaluation-checks-v1",
            f"evaluation.checklist_version 默认应为 se-evaluation-checks-v1，实际 {ev.checklist_version!r}",
        )
        _ok(default.run.max_concurrency == 3, "旧配置 run.max_concurrency 默认被改动")
        _ok(default.run.attempt_limit == 3, "旧配置 run.attempt_limit 默认被改动")
        _ok(default.timeouts.doc_s == 600, "旧配置 timeouts.doc_s 默认被改动")
        _ok(default.model.provider == "anthropic", "旧配置 model.provider 默认被改动")
        _ok(default.discussion.max_rounds == 3, "旧配置 discussion.max_rounds 默认被改动")
        _ok(default.ui.port == 4173, "旧配置 ui.port 默认被改动")
        _ok(default.paths.roles_dir == "roles", "旧配置 paths.roles_dir 默认被改动")
        _ok(default.harness.default == "claude", "旧配置 harness.default 默认被改动")
        _ok(default.log.level == "info", "旧配置 log.level 默认被改动")

        custom = tmp / "custom.toml"
        custom.write_text("[evaluation]\nmax_revisions = 3\n", encoding="utf-8")
        loaded = load_config(custom)
        _ok(loaded.evaluation.max_revisions == 3, "自定义 evaluation.max_revisions=3 未生效")
        _ok(
            loaded.evaluation.checklist_version == "se-evaluation-checks-v1",
            "仅覆盖 max_revisions 时 checklist_version 默认值应保留",
        )
        _ok(loaded.run.max_concurrency == 3, "自定义 evaluation 节影响了其他配置默认值")

        zero = tmp / "zero.toml"
        zero.write_text("[evaluation]\nmax_revisions = 0\n", encoding="utf-8")
        _ok(
            load_config(zero).evaluation.max_revisions == 0,
            "evaluation.max_revisions = 0 应被接受（仅一次评价，不改稿）",
        )

        checklist = tmp / "checklist.toml"
        checklist.write_text('[evaluation]\nchecklist_version = "checks-v2"\n', encoding="utf-8")
        _ok(
            load_config(checklist).evaluation.checklist_version == "checks-v2",
            "自定义 checklist_version 未生效",
        )

        def expect_rejected(
            label: str, text: str, exc_types: tuple[type[BaseException], ...]
        ) -> None:
            path = tmp / "bad.toml"
            path.write_text(text, encoding="utf-8")
            try:
                load_config(path)
            except exc_types:
                return
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"config 非法值 {label} 抛出了意外异常 {type(exc).__name__}: {exc}"
                ) from None
            raise AssertionError(f"config 非法值未被拒绝：{label}")

        expect_rejected(
            "evaluation.max_revisions = -1", "[evaluation]\nmax_revisions = -1\n", (ValueError,)
        )
        expect_rejected(
            'evaluation.max_revisions = "3"', '[evaluation]\nmax_revisions = "3"\n', (TypeError,)
        )
        expect_rejected(
            "evaluation.max_revisions = true", "[evaluation]\nmax_revisions = true\n", (TypeError,)
        )
        expect_rejected(
            'evaluation.checklist_version = ""',
            '[evaluation]\nchecklist_version = ""\n',
            (ValueError,),
        )
        expect_rejected("evaluation 未知键", "[evaluation]\nunknown = 1\n", (ValueError,))


def _require_evaluation_exports() -> None:
    missing = [name for name in REQUIRED_EVALUATION_EXPORTS if not hasattr(evaluation, name)]
    _ok(not missing, f"se.evaluation 缺少公开导出：{', '.join(missing)}")
    all_names = getattr(evaluation, "__all__", None)
    _ok(
        isinstance(all_names, (list, tuple)) and all(isinstance(name, str) for name in all_names),
        "se.evaluation 必须显式定义字符串 __all__",
    )
    not_exported = [name for name in REQUIRED_EVALUATION_EXPORTS if name not in all_names]
    _ok(not not_exported, f"se.evaluation.__all__ 缺少：{', '.join(not_exported)}")
    for name in ("evaluator_system_prompt", "goal_request", "author_revision_request"):
        _ok(callable(getattr(evaluation, name)), f"se.evaluation.{name} 必须可调用")


def _resolve_schema(schema: Any, root: Mapping[str, Any]) -> Any:
    if not isinstance(schema, Mapping):
        return schema
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        node: Any = root
        for part in ref[2:].split("/"):
            key = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, Mapping) or key not in node:
                return schema
            node = node[key]
        return node
    return schema


def _object_schema(
    schema: Any, root: Mapping[str, Any], path: str
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    node = _resolve_schema(schema, root)
    _ok(isinstance(node, Mapping), f"{path} 的 schema 必须是对象")
    _ok(node.get("type") == "object", f"{path} 必须是 type=object")
    props = node.get("properties")
    _ok(isinstance(props, Mapping), f"{path}.properties 必须是对象")
    return node, props


def _check_object(
    schema: Any,
    root: Mapping[str, Any],
    path: str,
    expected: Sequence[str],
    *,
    strict: bool = True,
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    node, props = _object_schema(schema, root, path)
    if strict:
        _ok(node.get("additionalProperties") is False, f"{path}.additionalProperties 必须为 false")
    required = node.get("required")
    _ok(
        isinstance(required, Sequence) and not isinstance(required, (str, bytes)),
        f"{path}.required 必须是数组",
    )
    values = [str(item) for item in required]
    _ok(
        len(values) == len(set(values)) and set(values) == set(expected),
        f"{path}.required 应为 {sorted(expected)}，实际 {values!r}",
    )
    _ok(
        set(props) == set(expected),
        f"{path}.properties 应为 {sorted(expected)}，实际 {sorted(props)}",
    )
    return node, props


def _array_items(schema: Any, root: Mapping[str, Any], path: str) -> tuple[Mapping[str, Any], Any]:
    node = _resolve_schema(schema, root)
    _ok(isinstance(node, Mapping) and node.get("type") == "array", f"{path} 必须是 type=array")
    items = node.get("items")
    _ok(isinstance(items, Mapping), f"{path}.items 必须是对象 schema")
    return node, items


def _literal_values(schema: Any, root: Mapping[str, Any], path: str) -> list[Any]:
    node = _resolve_schema(schema, root)
    _ok(isinstance(node, Mapping), f"{path} 的 schema 必须是对象")
    if isinstance(node.get("enum"), list):
        return list(node["enum"])
    if "const" in node:
        return [node["const"]]
    raise AssertionError(f"#44a {path} 必须声明 enum 或 const")


def _check_strict_nested(
    schema: Any, root: Mapping[str, Any], path: str, seen: set[int] | None = None
) -> None:
    if seen is None:
        seen = set()
    node = _resolve_schema(schema, root)
    if not isinstance(node, Mapping) or id(node) in seen:
        return
    seen.add(id(node))
    for key in ("anyOf", "oneOf", "allOf"):
        branches = node.get(key)
        if isinstance(branches, list):
            for index, branch in enumerate(branches):
                _check_strict_nested(branch, root, f"{path}.{key}[{index}]", seen)
    props = node.get("properties")
    if isinstance(props, Mapping):
        _ok(node.get("additionalProperties") is False, f"{path}.additionalProperties 必须为 false")
        for key, sub in props.items():
            _check_strict_nested(sub, root, f"{path}.{key}", seen)
    items = node.get("items")
    if isinstance(items, Mapping):
        _check_strict_nested(items, root, f"{path}[]", seen)


def _check_goal_schema(schema: Any) -> None:
    _ok(isinstance(schema, Mapping), "GOAL_OUTPUT_SCHEMA 必须是对象")
    _, props = _check_object(schema, schema, "GOAL_OUTPUT_SCHEMA", GOAL_FIELDS)
    values = _literal_values(props["schema_version"], schema, "GOAL_OUTPUT_SCHEMA.schema_version")
    _ok(
        values == ["se.evaluation.goal.v1"],
        f"Goal schema_version 必须固定为 se.evaluation.goal.v1：{values!r}",
    )
    _, items = _array_items(props["confirmed_goals"], schema, "GOAL_OUTPUT_SCHEMA.confirmed_goals")
    _check_object(
        items, schema, "GOAL_OUTPUT_SCHEMA.confirmed_goals[]", ("id", "statement"), strict=False
    )
    _check_object(props["scope"], schema, "GOAL_OUTPUT_SCHEMA.scope", ("in", "out"), strict=False)
    for key, fields in (
        ("constraints", ("id", "statement")),
        ("decision_criteria", ("id", "statement")),
        ("acceptance_expectations", ("id", "statement")),
        ("clarifications", ("question", "decision", "source")),
        (
            "open_questions",
            ("question", "positions", "default_choice", "recheck_trigger", "rechecker"),
        ),
    ):
        _, item = _array_items(props[key], schema, f"GOAL_OUTPUT_SCHEMA.{key}")
        _check_object(item, schema, f"GOAL_OUTPUT_SCHEMA.{key}[]", fields, strict=False)


def _check_review_schema(schema: Any) -> None:
    _ok(isinstance(schema, Mapping), "REVIEW_OUTPUT_SCHEMA 必须是对象")
    _, props = _check_object(schema, schema, "REVIEW_OUTPUT_SCHEMA", REVIEW_FIELDS)
    values = _literal_values(props["schema_version"], schema, "REVIEW.schema_version")
    _ok(values == ["se.evaluation.review.v1"], f"Review schema_version 必须固定：{values!r}")
    _ok(
        set(_literal_values(props["seat"], schema, "REVIEW.seat")) == set(SEATS),
        "REVIEW_OUTPUT_SCHEMA.seat enum 必须恰为三席",
    )
    _ok(
        _literal_values(props["status"], schema, "REVIEW.status") == ["complete"],
        "REVIEW_OUTPUT_SCHEMA.status 必须固定为 complete",
    )
    _check_object(
        props["target"], schema, "REVIEW.target", ("proposal_revision_id", "content_hash")
    )
    _check_object(props["plan_ref"], schema, "REVIEW.plan_ref", ("plan_id", "content_hash"))
    _, finding_item = _array_items(props["findings"], schema, "REVIEW.findings")
    _, finding_props = _check_object(finding_item, schema, "REVIEW.findings[]", FINDING_FIELDS)
    _check_object(
        finding_props["target"],
        schema,
        "REVIEW.findings[].target",
        ("artifact", "revision", "anchor", "quote"),
    )
    _, evidence_item = _array_items(finding_props["evidence"], schema, "REVIEW.findings[].evidence")
    _check_object(evidence_item, schema, "REVIEW.findings[].evidence[]", EVIDENCE_FIELDS)
    _, prior_item = _array_items(
        props["prior_finding_reviews"], schema, "REVIEW.prior_finding_reviews"
    )
    _, prior_props = _check_object(
        prior_item,
        schema,
        "REVIEW.prior_finding_reviews[]",
        ("finding_id", "resolution", "reason", "evidence"),
    )
    _ok(
        set(
            _literal_values(
                prior_props["resolution"], schema, "REVIEW.prior_finding_reviews[].resolution"
            )
        )
        == {"resolved", "unresolved", "withdrawn"},
        "prior_finding_reviews.resolution enum 不符",
    )
    _, prior_evidence = _array_items(
        prior_props["evidence"], schema, "REVIEW.prior_finding_reviews[].evidence"
    )
    _check_object(
        prior_evidence,
        schema,
        "REVIEW.prior_finding_reviews[].evidence[]",
        EVIDENCE_FIELDS,
    )
    _check_strict_nested(schema, schema, "REVIEW_OUTPUT_SCHEMA")


def _check_revision_author_schema(schema: Any) -> None:
    _ok(isinstance(schema, Mapping), "REVISION_AUTHOR_OUTPUT_SCHEMA 必须是对象")
    _, props = _check_object(
        schema, schema, "REVISION_AUTHOR_OUTPUT_SCHEMA", ("proposal_content", "author_response")
    )
    content = _resolve_schema(props["proposal_content"], schema)
    _ok(isinstance(content, Mapping), "REVISION_AUTHOR_OUTPUT_SCHEMA.proposal_content 必须是对象")
    _ok(content.get("type") == "string", "proposal_content.type 必须为 string")
    _ok(content.get("minLength") == 1, "proposal_content.minLength 必须为 1")
    _ok(
        content.get("pattern") == r"\S",
        f"proposal_content.pattern 应为 \\S：{content.get('pattern')!r}",
    )
    author = _resolve_schema(props["author_response"], schema)
    _ok(
        isinstance(author, Mapping) and author.get("type") == "object",
        "author_response 必须为 object",
    )


def _check_evaluator_system_prompt(roles: Mapping[str, Any]) -> dict[str, str]:
    prompt_text = _norm(roles["evaluator"].prompt)
    extracted: dict[str, str] = {}
    for seat in SEATS:
        block = _extract_block(
            prompt_text,
            f"<!-- se-evaluator-prompt: {seat} -->",
            "<!-- /se-evaluator-prompt -->",
            f"roles/evaluator/prompt.md {seat}",
        )
        try:
            system = evaluation.evaluator_system_prompt(seat)
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"evaluator_system_prompt({seat!r}) 失败：{type(exc).__name__}: {exc}"
            ) from None
        _ok(
            isinstance(system, str) and bool(system.strip()),
            f"evaluator_system_prompt({seat}) 为空或非字符串",
        )
        _ok(
            system in prompt_text,
            f"evaluator_system_prompt({seat}) 未逐字出现在 roles/evaluator/prompt.md",
        )
        _ok(system.strip() == block.strip(), f"evaluator_system_prompt({seat}) 与标记块内容不一致")
        extracted[seat] = system
    _ok(len(set(extracted.values())) == len(SEATS), "三席 evaluator_system_prompt 必须互不相同")
    for bad in ("unknown", "", "requirement "):
        try:
            evaluation.evaluator_system_prompt(bad)
        except ValueError:
            continue
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"evaluator_system_prompt({bad!r}) 应抛 ValueError，实际 {type(exc).__name__}: {exc}"
            ) from None
        raise AssertionError(f"evaluator_system_prompt 未拒绝未知席位：{bad!r}")
    return extracted


def _goal() -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.goal.v1",
        "goal_id": "goal-0001",
        "idea": "IDEA-MARKER-44A",
        "confirmed_goals": [{"id": "G-01", "statement": "目标一"}],
        "scope": {"in": ["桌面端"], "out": ["移动端"]},
        "constraints": [{"id": "CON-01", "statement": "约束一"}],
        "decision_criteria": [{"id": "DC-01", "statement": "标准一"}],
        "acceptance_expectations": [{"id": "AE-01", "statement": "期望一"}],
        "clarifications": [],
        "open_questions": [],
    }


def _plan() -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.plan.v1",
        "plan_id": "evalplan-0001",
        "policy_version": "se-evaluation-policy-v1",
        "checklist_version": "se-evaluation-checks-v1",
        "template_version": "se.evaluation.report.v1",
        "max_revisions": 2,
        "seats": list(SEATS),
        "severity_levels": ["blocking", "advisory"],
        "finding_kinds": ["fixable", "owner_decision"],
        "finding_statuses": ["open", "resolved", "withdrawn", "waived"],
        "seat_checks": {
            seat: [{"id": f"{seat}-01", "description": f"{seat} 检查项"}] for seat in SEATS
        },
    }


def _review_payload() -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.review.v1",
        "review_id": "eval-0001/requirement/R1",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "seat": "requirement",
        "target": {
            "proposal_revision_id": "proposal-0001-r1",
            "content_hash": _text_hash(PROPOSAL_TEXT),
        },
        "plan_ref": {
            "plan_id": "evalplan-0001",
            "content_hash": _canonical_hash(_plan()),
        },
        "status": "complete",
        "findings": [],
        "prior_finding_reviews": [],
        "notes": [],
    }


def _request() -> dict[str, Any]:
    goal, plan = _goal(), _plan()
    return {
        "schema_version": "se.evaluation.request.v1",
        "run_id": "run-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "revisions_used": 0,
        "template_version": "se.evaluation.report.v1",
        "policy_version": "se-evaluation-policy-v1",
        "checklist_version": "se-evaluation-checks-v1",
        "goal_ref": {
            "goal_id": goal["goal_id"],
            "version": _version(goal),
            "content_hash": _canonical_hash(goal),
            "path": "targets/goal.json",
        },
        "goal_snapshot": goal,
        "plan_ref": {
            "plan_id": plan["plan_id"],
            "policy_version": plan["policy_version"],
            "content_hash": _canonical_hash(plan),
        },
        "plan": plan,
        "proposal": {
            "proposal_id": "proposal-0001",
            "revision_id": "proposal-0001-r1",
            "revision_no": 1,
            "path": "targets/proposal-0001-r1.md",
            "content_hash": _text_hash(PROPOSAL_TEXT),
            "full_text": PROPOSAL_TEXT,
        },
        "seats": list(SEATS),
        "prior_blocking_findings": [],
        "author_response": None,
        "discussion_open_questions": [],
        "revision_request_ref": None,
        "author_response_ref": None,
    }


def _revision_request() -> dict[str, Any]:
    finding = {
        "id": "eval-0001/feasibility/F01",
        "seat": "feasibility",
        "severity": "blocking",
        "kind": "fixable",
        "category": "missing_verification",
        "target": {
            "artifact": "proposal",
            "revision": "proposal-0001-r1",
            "anchor": "## Context",
            "quote": "原句",
        },
        "claim": "REVISION-CHANGE-44A",
        "evidence": [{"source": "proposal", "ref": "proposal-0001-r1#context", "quote": "原句"}],
        "rationale": "缺少可验证说明",
        "missing_material": "REVISION-CHANGE-44A",
        "required_change": "REVISION-CHANGE-44A",
        "affected_goal_or_rule": "DC-01",
        "status": "open",
    }
    item = {
        "finding_id": finding["id"],
        "seat": finding["seat"],
        "severity": "blocking",
        "kind": finding["kind"],
        "summary": finding["claim"],
        "evidence": finding["evidence"],
        "target": finding["target"],
        "required_change": finding["required_change"],
        "resolved_when": "原提出席位在后续轮次复核确认已解决或撤回",
        "blocking": True,
    }
    return {
        "schema_version": "se.evaluation.revision_request.v1",
        "request_id": "revreq-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "target": {
            "proposal_revision_id": "proposal-0001-r1",
            "content_hash": _text_hash(PROPOSAL_TEXT),
        },
        "budget": {"max_revisions": 2, "revisions_used": 0, "revisions_remaining": 2},
        "items": [item],
    }


def _human_decision() -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.human_decision.v1",
        "human_decision_id": "hd-0001",
        "evaluation_id": "eval-0001",
        "cycle_id": "ecycle-0001",
        "round_no": 1,
        "proposal_revision_id": "proposal-0001-r1",
        "proposal_hash": _text_hash(PROPOSAL_TEXT),
        "decision": "request_revision",
        "reason": "HUMAN-REASON-44A",
        "required_changes": ["HUMAN-CHANGE-44A"],
        "extra_revisions": 1,
        "waivers": [],
        "conditions": [],
        "automation_decision_id": "evaldec-0001",
        "command_file": "11111111-1111-4111-8111-111111111111.json",
        "created_at": ISO_NOW,
    }


def _check_goal_request(pm_goal_block: str) -> None:
    with tempfile.TemporaryDirectory(prefix="se-44a-goal-") as raw:
        run_dir = Path(raw)
        empty = evaluation.goal_request("IDEA-MARKER-44A", run_dir=run_dir)
        _ok(isinstance(empty, Mapping), "goal_request 必须返回映射")
        for key in ("system", "prompt", "schema"):
            _ok(key in empty, f"goal_request 缺少键 {key!r}")
        (run_dir / "artifacts").mkdir()
        (run_dir / "artifacts" / "discussion.md").write_text(
            "DISCUSSION-MARKER-44A", encoding="utf-8"
        )
        try:
            req = evaluation.goal_request("IDEA-MARKER-44A", run_dir=run_dir)
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(f"goal_request 失败：{type(exc).__name__}: {exc}") from None
        _ok(isinstance(req, Mapping), "goal_request 必须返回映射")
        system, prompt, schema = req.get("system"), req.get("prompt"), req.get("schema")
        _ok(isinstance(system, str) and bool(system.strip()), "goal_request.system 必须非空")
        _ok(
            system.strip() == pm_goal_block.strip(),
            "goal_request.system 必须来自 pm 的 P-GOAL 标记块",
        )
        _ok(isinstance(prompt, str), "goal_request.prompt 必须是字符串")
        _ok("IDEA-MARKER-44A" in prompt, "goal_request.prompt 缺少 idea")
        _ok("DISCUSSION-MARKER-44A" in prompt, "goal_request.prompt 缺少上游 discussion.md 内容")
        _ok(
            any(word in prompt for word in ("JSON", "json", "输出")),
            "goal_request.prompt 缺少返回 JSON 说明",
        )
        _ok(isinstance(schema, Mapping), "goal_request.schema 必须是对象")
        _ok(
            schema == evaluation.GOAL_OUTPUT_SCHEMA
            or (
                schema.get("type") == "object"
                and schema.get("additionalProperties") is False
                and set(schema.get("required", ())) == set(GOAL_FIELDS)
            ),
            "goal_request.schema 必须等价于 GOAL_OUTPUT_SCHEMA",
        )


def _check_author_revision_request(pm_revision_block: str) -> None:
    request = _request()
    revision_request = _revision_request()
    human_decision = _human_decision()
    for kind, record in (
        ("evaluation_request", request),
        ("revision_request", revision_request),
        ("human_decision", human_decision),
    ):
        try:
            evaluation.validate_record(kind, record)
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"#44a verify 夹具 {kind} 非法：{type(exc).__name__}: {exc}"
            ) from None
    prior_text = "PRIOR-PROPOSAL-TEXT-44A\n## Context\n原提案正文"
    new_revision_id = "proposal-0001-r2"
    common = {
        "idea": "IDEA-MARKER-44A",
        "request": request,
        "prior_proposal_text": prior_text,
        "new_revision_id": new_revision_id,
        "run_dir": None,
    }
    try:
        revision_req = evaluation.author_revision_request(
            **common, revision_request=revision_request, human_decision=None
        )
        human_req = evaluation.author_revision_request(
            **common, revision_request=None, human_decision=human_decision
        )
    except TypeError as exc:
        raise AssertionError(f"author_revision_request 签名不符合 spec §10.2：{exc}") from None
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"author_revision_request 调用失败：{type(exc).__name__}: {exc}"
        ) from None
    for label, result, markers in (
        (
            "revision_request",
            revision_req,
            (prior_text, new_revision_id, "REVISION-CHANGE-44A", "eval-0001/feasibility/F01"),
        ),
        (
            "human_decision",
            human_req,
            (prior_text, new_revision_id, "HUMAN-CHANGE-44A"),
        ),
    ):
        _ok(isinstance(result, Mapping), f"author_revision_request({label}) 必须返回映射")
        system, prompt, schema = result.get("system"), result.get("prompt"), result.get("schema")
        _ok(
            isinstance(system, str) and bool(system.strip()),
            f"author_revision_request({label}).system 为空",
        )
        _ok(
            system.strip() == pm_revision_block.strip(),
            f"author_revision_request({label}).system 必须来自 pm author-revision 标记块",
        )
        _ok(isinstance(prompt, str), f"author_revision_request({label}).prompt 必须是字符串")
        for marker in markers:
            _ok(marker in prompt, f"author_revision_request({label}).prompt 缺少 {marker!r}")
        _ok(
            any(word in prompt for word in ("JSON", "json", "输出")),
            f"author_revision_request({label}).prompt 缺少输出 JSON 形状说明",
        )
        _ok(isinstance(schema, Mapping), f"author_revision_request({label}).schema 必须是对象")
        expected = evaluation.REVISION_AUTHOR_OUTPUT_SCHEMA
        _ok(
            schema == expected
            or (
                schema.get("type") == "object"
                and schema.get("additionalProperties") is False
                and set(schema.get("required", ())) == {"proposal_content", "author_response"}
            ),
            f"author_revision_request({label}).schema 必须等价于 REVISION_AUTHOR_OUTPUT_SCHEMA",
        )


def main() -> int:
    roles = _check_roles_dir()
    print(f"OK #44a roles/ dirs={len(EXPECTED_ROLES)} loaded={len(roles)}")
    _check_role_contracts(roles)
    schema = roles["evaluator"].output_schema
    _check_evaluator_schema(roles, schema)
    _check_evaluator_prompt(roles)
    _check_loader_negatives()
    print("OK #44a evaluator role contract + loader negatives")
    goal_block, revision_block = _check_pm_prompt(roles)
    print("OK #44a pm P-GOAL/author-revision blocks + six prompt baseline hashes")
    _check_config()
    print("OK #44a config [evaluation] defaults/overrides/negatives")
    _require_evaluation_exports()
    _check_goal_schema(evaluation.GOAL_OUTPUT_SCHEMA)
    _check_review_schema(evaluation.REVIEW_OUTPUT_SCHEMA)
    _check_revision_author_schema(evaluation.REVISION_AUTHOR_OUTPUT_SCHEMA)
    _check_evaluator_system_prompt(roles)
    _check_goal_request(goal_block)
    _check_author_revision_request(revision_block)
    print(
        "OK #44a roles=8 evaluator prompt=3 schemas=3 "
        "config=evaluation prompts=goal+author_revision"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError:
        raise
    except (ImportError, KeyError, AttributeError) as exc:
        raise AssertionError(f"#44a 未实现或契约缺失：{type(exc).__name__}: {exc}") from None
