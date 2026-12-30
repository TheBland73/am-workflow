"""Planning-ticket prompts (15e): system / prompt / schema for the seven docs.

#23 moved the seven system prompts to ``roles/*/prompt.md``; D-103 supersedes
D-101's "prompts stay out of roles/" rule. :func:`planning_request` still
returns the exact same ``system`` bytes (frozen by
``tools/verify/ticket_23.py``), now extracted from the role files. This module
keeps the user-prompt assembly and the unified reply shape
:data:`PLANNING_OUTPUT_SCHEMA` (``{artifact: string, content: string}``).
OpenAI's ``json_object`` mode ignores a schema parameter, so the provider
adapter appends this schema's text to the system message.

Nothing here writes files or calls a model: :func:`planning_request` returns
``{"system", "prompt", "schema"}`` for the orchestrator to attach to a ticket,
and the provider adapter performs the request (15e).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...roles import load_roles

#: The only reply shape a planning ticket may return (15e acceptance a).
PLANNING_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "artifact": {"type": "string"},
        "content": {"type": "string"},
    },
    "required": ["artifact", "content"],
    "additionalProperties": False,
}

#: task id -> (artifact, doc_id/type, author role, upstream planning task ids).
PLANNING_SPECS: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "P-DISCUSSION": ("discussion.md", "discussion", "orchestrator", ()),
    "P-PROPOSAL": ("proposal.md", "proposal", "pm", ("P-DISCUSSION",)),
    "P-REQUIREMENT": (
        "requirement.md",
        "requirement",
        "pm",
        ("P-PROPOSAL", "P-DISCUSSION"),
    ),
    "P-SPEC": ("spec.md", "spec", "pm", ("P-REQUIREMENT",)),
    "P-DESIGN": ("design.md", "design", "architect", ("P-SPEC",)),
    "P-TEST": ("test.md", "test", "tester", ("P-SPEC",)),
    "P-TASK": ("task.md", "task", "planner", ("P-DESIGN", "P-TEST")),
}

#: Which role's ``prompt.md`` carries this task's system prompt (#23).
_PLANNING_PROMPT_ROLE = {
    "P-PROPOSAL": "pm",
    "P-REQUIREMENT": "pm",
    "P-SPEC": "pm",
    "P-DESIGN": "architect",
    "P-TEST": "tester",
    "P-TASK": "planner",
}
_PROMPT_BEGIN = "<!-- se-planning-prompt: {} -->\n"
_PROMPT_END = "<!-- /se-planning-prompt -->"


def _system(task_id: str) -> str:
    """Extract the task's system prompt verbatim from ``roles/*/prompt.md``.

    The text is frozen by ``tools/verify/ticket_23.py`` (acceptance e): moving
    the prompts must not change one character of what the model receives.
    Line endings are normalised because a Windows checkout may turn ``LF`` into
    ``CRLF``; the content between the markers is otherwise untouched.
    """
    role = load_roles()[_PLANNING_PROMPT_ROLE[task_id]]
    text = role.prompt.replace("\r\n", "\n").replace("\r", "\n")
    begin = _PROMPT_BEGIN.format(task_id)
    start = text.find(begin)
    if start < 0:
        raise ValueError(f"roles/{role.code}/prompt.md 缺少 {task_id} 的 system prompt 块")
    start += len(begin)
    stop = text.find(_PROMPT_END, start)
    if stop < 0:
        raise ValueError(f"roles/{role.code}/prompt.md 的 {task_id} 块缺少结束标记")
    return text[start:stop]


def _upstream_text(task_id: str, run_dir: Path | None) -> str:
    """Return the upstream artifacts as read-only context for the user prompt."""
    upstream = PLANNING_SPECS[task_id][3]
    if run_dir is None or not upstream:
        return "（无）"
    parts: list[str] = []
    for dep in upstream:
        stem = PLANNING_SPECS[dep][1]
        path = Path(run_dir) / "artifacts" / f"{stem}.md"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        version = next(
            (
                line.partition(":")[2].strip()
                for line in text.splitlines()
                if line.startswith("version:")
            ),
            "",
        )
        label = f"{stem}@{version}" if version else stem
        parts.append(f"--- {label} ---\n{text.strip()}")
    return "\n\n".join(parts) if parts else "（无）"


def _prompt(task_id: str, idea: str, run_dir: Path | None) -> str:
    """Build the user prompt: the idea plus read-only upstream context."""
    artifact = PLANNING_SPECS[task_id][0]
    return (
        f"一句话想法：{idea.strip() or '（未提供）'}\n\n"
        "上游产物（只读参考；用于保持一致，不要照抄）：\n"
        f"{_upstream_text(task_id, run_dir)}\n\n"
        f"请产出 {artifact}。只返回 JSON 对象 "
        '{"artifact": "' + artifact + '", "content": "<完整 Markdown>"}。\n'
        "content 必须包含上面要求的全部标题与 frontmatter，且至少 400 字。"
    )


def planning_request(
    task_id: str, *, idea: str = "", run_dir: Path | None = None
) -> dict[str, Any]:
    """Return ``system`` / ``prompt`` / ``schema`` for one planning task (15e).

    Raises ``KeyError`` for a task id that is not one of the seven planning
    tickets, so a wiring mistake fails loudly instead of silently sending the
    ticket JSON as the prompt again.
    """
    if task_id not in _PLANNING_PROMPT_ROLE:
        raise KeyError(f"不是规划票：{task_id!r}")
    return {
        "system": _system(task_id),
        "prompt": _prompt(task_id, idea, run_dir),
        "schema": PLANNING_OUTPUT_SCHEMA,
    }


__all__ = ["PLANNING_OUTPUT_SCHEMA", "PLANNING_SPECS", "planning_request"]
