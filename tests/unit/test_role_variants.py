"""Unit: #144 role variants and role pack loading, inheritance, and wiring."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.orchestrator import GraphBuilder, Orchestrator, RunStore
from se.roles import load_roles
from se.runtime import PlanningExecutor

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
VARIANTS = ROOT / "examples" / "role-variants"
BASE_ROLES = {"architect", "coder", "fixer", "planner", "pm", "reviewer", "tester"}


def _write_variant(
    variants_root: Path,
    name: str,
    role_yaml: str,
    *,
    prompt: str | None = None,
    schema: str | None = None,
) -> Path:
    vdir = variants_root / name
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "role.yaml").write_text(role_yaml, encoding="utf-8")
    if prompt is not None:
        (vdir / "prompt.md").write_text(prompt, encoding="utf-8")
    if schema is not None:
        (vdir / "output.schema.json").write_text(schema, encoding="utf-8")
    return vdir


def test_default_load_roles_does_not_include_examples() -> None:
    roles = load_roles()
    assert set(roles) == BASE_ROLES
    for role in roles.values():
        assert role.extends is None
        assert role.version is None


def test_loads_example_role_variants_with_inheritance() -> None:
    roles = load_roles(variants_root=VARIANTS)

    assert set(roles) == BASE_ROLES | {"reviewer-strict", "coder-python"}

    strict = roles["reviewer-strict"]
    base_rev = roles["reviewer"]
    assert strict.extends == "reviewer"
    assert strict.version == "1.0.0"
    assert strict.executor == "direct"
    assert strict.model == base_rev.model
    assert strict.capabilities == ()
    assert strict.outputs == base_rev.outputs
    assert strict.output_schema == base_rev.output_schema
    assert strict.prompt.startswith(base_rev.prompt.strip())
    assert "reviewer-strict" in strict.prompt

    py_coder = roles["coder-python"]
    base_coder = roles["coder"]
    assert py_coder.extends == "coder"
    assert py_coder.version == "1.0.0"
    assert py_coder.executor == "cli"
    assert py_coder.harness == base_coder.harness
    assert py_coder.capabilities == base_coder.capabilities
    assert "Python 3.13" in py_coder.prompt


def test_enabled_variants_selects_subset_only() -> None:
    roles = load_roles(variants_root=VARIANTS, enabled_variants=["reviewer-strict"])
    assert set(roles) == BASE_ROLES | {"reviewer-strict"}


def test_variant_inherits_prompt_and_overrides_schema(tmp_path: Path) -> None:
    variants = tmp_path / "variants"
    _write_variant(
        variants,
        "reviewer-custom",
        'extends: reviewer\nversion: "2.1.0"\n',
        schema=json.dumps({"type": "object", "required": ["verdict", "rubric"]}),
    )

    roles = load_roles(variants_root=variants)
    custom = roles["reviewer-custom"]
    assert custom.prompt == roles["reviewer"].prompt
    assert custom.output_schema["required"] == ["verdict", "rubric"]
    manifest = custom.to_manifest()
    assert manifest["role"] == "reviewer-custom"
    assert manifest["extends"] == "reviewer"
    assert manifest["version"] == "2.1.0"


def test_missing_variants_dir_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="角色变体目录不存在"):
        load_roles(variants_root=tmp_path / "absent")


def test_unknown_enabled_variant_is_rejected() -> None:
    with pytest.raises(ValueError, match="不存在"):
        load_roles(variants_root=VARIANTS, enabled_variants=["no-such-variant"])


def test_duplicate_enabled_variant_is_rejected() -> None:
    with pytest.raises(ValueError, match="重复变体"):
        load_roles(variants_root=VARIANTS, enabled_variants=["reviewer-strict", "reviewer-strict"])


@pytest.mark.parametrize(
    ("dirname", "yaml_text", "match"),
    [
        ("ReviewerStrict", 'extends: reviewer\nversion: "1.0.0"\n', "不合法"),
        ("coder", 'extends: coder\nversion: "1.0.0"\n', "重名"),
        ("bad-ext", 'extends: unknown\nversion: "1.0.0"\n', "基础七角色"),
        ("bad-field", 'extends: reviewer\nversion: "1.0.0"\nextra: 1\n', "未知字段"),
        ("bad-ver", 'extends: reviewer\nversion: "v1"\n', "SemVer"),
        (
            "high-se",
            'extends: reviewer\nversion: "1.0.0"\nmin_se_version: "99.0.0"\n',
            "需要更高版本",
        ),
        ("bad-exec", 'extends: reviewer\nversion: "1.0.0"\nexecutor: cli\n', "不得变更"),
        (
            "bad-harness",
            'extends: reviewer\nversion: "1.0.0"\nharness: claude\n',
            "不得声明 harness",
        ),
        (
            "bad-cap",
            'extends: reviewer\nversion: "1.0.0"\ncapabilities:\n  - fs:read\n',
            "capabilities 必须为",
        ),
        (
            "bad-model",
            'extends: coder\nversion: "1.0.0"\nmodel:\n  direct: foo\n',
            "不得声明 model.direct",
        ),
        (
            "bad-slice",
            'extends: reviewer\nversion: "1.0.0"\ninputs:\n  - name: nope\n',
            "未知输入切片",
        ),
        (
            "bad-out",
            'extends: reviewer\nversion: "1.0.0"\noutputs:\n  - nope\n',
            "未知产物类型",
        ),
        (
            "bad-skill",
            'extends: reviewer\nversion: "1.0.0"\nskills:\n  - missing\n',
            "不存在的技能",
        ),
        (
            "bad-pmode",
            'extends: reviewer\nversion: "1.0.0"\nprompt_mode: append\n',
            "存在 prompt.md",
        ),
    ],
)
def test_variant_startup_rejections(
    tmp_path: Path, dirname: str, yaml_text: str, match: str
) -> None:
    variants = tmp_path / "variants"
    _write_variant(variants, dirname, yaml_text)
    with pytest.raises(ValueError, match=match):
        load_roles(variants_root=variants)


def test_graph_builder_role_overrides_and_optional_task_role(tmp_path: Path) -> None:
    run_dir = RunStore(tmp_path / "runs").create_run(idea="variant graph")
    builder = GraphBuilder(
        run_dir,
        role_overrides={"coding": "coder-python", "reviewer": "reviewer-strict"},
    )
    graph_path = builder.freeze_template()
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in graph["workflow"]["nodes"]}
    assert nodes["N_code"]["role"] == "coder-python"
    assert nodes["N_review"]["role"] == "reviewer-strict"
    assert nodes["N_fix"]["role"] == "fixer"

    builder.seal_tasks(
        [
            {
                "id": "T1.1",
                "phase": "P1",
                "kind": "coding",
                "playbook": "coding.v1",
                "deps": ["P-TASK"],
                "allowed_files": ["src/app.py"],
                "anchors": {"design_section": "1"},
                "role": "coder-python",
            }
        ]
    )
    sealed = json.loads(graph_path.read_text(encoding="utf-8"))
    assert sealed["tasks"][-1]["role"] == "coder-python"


class _VariantCoder:
    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        del run_dir, on_start
        self.seen.append(dict(ticket))
        wt = Path(str(ticket["worktree"]))
        (wt / "src").mkdir(parents=True, exist_ok=True)
        (wt / "src" / "app.py").write_text("print('variant')\n", encoding="utf-8")
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [{"path": "src/app.py", "change": "created"}],
                "evidence": [{"type": "log", "ref": "src/app.py", "summary": "created"}],
                "payload": {},
                "self_report": "variant coder ok",
            },
        }


class _VariantDirect(PlanningExecutor):
    def __init__(self) -> None:
        self.review_tickets: list[dict[str, Any]] = []

    def run(
        self,
        ticket: Mapping[str, Any],
        run_dir: Path,
        *,
        on_start: Callable[[int], None] | None = None,
    ) -> Mapping[str, Any]:
        if ticket.get("role") != "reviewer-strict":
            return super().run(ticket, run_dir, on_start=on_start)
        self.review_tickets.append(dict(ticket))
        return {
            "returncode": 0,
            "pid": None,
            "result": {
                "files_modified": [],
                "evidence": [{"type": "review", "ref": ticket["id"], "summary": "PASSED"}],
                "payload": {
                    "verdict": "PASSED",
                    "rubric": [{"item": "variant", "status": "PASSED", "evidence": "ok"}],
                    "suggestions": [],
                },
                "self_report": "ok",
            },
        }


def test_orchestrator_executes_role_variants_end_to_end(tmp_path: Path) -> None:
    toml_path = tmp_path / "se.toml"
    toml_path.write_text(
        "\n".join(
            [
                "[roles]",
                f'variants_dir = "{VARIANTS.as_posix()}"',
                'enabled = ["reviewer-strict", "coder-python"]',
                'coding_role = "coder-python"',
                'review_role = "reviewer-strict"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(toml_path)
    coder = _VariantCoder()
    direct = _VariantDirect()
    orch = Orchestrator(
        tmp_path / "runs",
        config=cfg,
        executor=coder,
        direct_executor=direct,
        probe=lambda ticket, wt: 0,
        doc_verify=PlanningExecutor.verify,
    )

    run_dir = orch.run_to_completion("用角色变体跑一次")

    assert len(coder.seen) == 1
    assert coder.seen[0]["role"] == "coder-python"
    assert coder.seen[0]["role_version"] == "1.0.0"
    assert "Python 3.13" in coder.seen[0]["system"]

    assert len(direct.review_tickets) == 1
    assert direct.review_tickets[0]["role"] == "reviewer-strict"
    assert "reviewer-strict" in direct.review_tickets[0]["system"]

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    by_role = {entry["role"]: entry for entry in manifest["roles"]}
    assert by_role["reviewer-strict"]["extends"] == "reviewer"
    assert by_role["coder-python"]["version"] == "1.0.0"

    review_md = (run_dir / "artifacts" / "review" / "T1.1.md").read_text(encoding="utf-8")
    assert "author_role: reviewer-strict" in review_md
    changelog_line = json.loads(
        (run_dir / "artifacts" / "changelog.ndjson").read_text(encoding="utf-8").splitlines()[0]
    )
    assert changelog_line["agent_role"] == "coder-python"

    proc = subprocess.run(
        ["git", "-C", str(run_dir / "project"), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == ""


def test_orchestrator_rejects_mismatched_or_unknown_variant_at_startup(tmp_path: Path) -> None:
    for overrides in (
        ['coding_role = "reviewer-strict"'],
        ['rework_role = "reviewer-strict"'],
        ['review_role = "coder-python"'],
        ['coding_role = "nonexistent-variant"'],
    ):
        run_root = tmp_path / f"runs_{len(overrides)}_{overrides[0].split()[0]}"
        toml_path = tmp_path / f"se_{overrides[0].split()[0]}.toml"
        toml_path.write_text(
            "\n".join(
                [
                    "[roles]",
                    f'variants_dir = "{VARIANTS.as_posix()}"',
                    'enabled = ["coder-python", "reviewer-strict"]',
                    *overrides,
                    "",
                ]
            ),
            encoding="utf-8",
        )
        cfg = load_config(toml_path)
        orch = Orchestrator(run_root, config=cfg)

        with pytest.raises(ValueError):
            orch.start("bad role override")
        assert not run_root.exists()
