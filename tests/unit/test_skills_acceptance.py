"""Unit acceptance: #150 text-skill governance.

Independent acceptance tests written from the public contract only. They drive
only package-root public entrypoints: ``se.skills``, ``se.roles.load_roles``,
``se.runtime.planning_request`` and ``se.cli.main``. Every skills root is a
``tmp_path``; the repository ``skills/`` directory is only ever read (copied)
as the built-in fixture.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from se.cli import main
from se.roles import load_roles
from se.runtime import planning_request
from se.skills import (
    SKILL_AUDIT,
    SKILL_LOCK,
    SKILL_MANIFEST,
    SKILL_TEXT,
    Skill,
    SkillError,
    install_skill,
    list_skills,
    remove_skill,
    resolve_skill,
    upgrade_skill,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLE_CODES = ("architect", "coder", "fixer", "planner", "pm", "reviewer", "tester")
PROMPT_ROLE = {
    "P-DISCUSSION": "pm",
    "P-PROPOSAL": "pm",
    "P-REQUIREMENT": "pm",
    "P-SPEC": "pm",
    "P-DESIGN": "architect",
    "P-TEST": "tester",
    "P-TASK": "planner",
}
BUILTIN_SKILL = "code-review-checklist"
DEMO_TEXT = "# 演示技能\n\n按步骤执行，并在每步给出证据。\n"
ALPHA_TEXT = "# Alpha\n\nAlpha skill body.\n"
BETA_TEXT = "# Beta\n\nBeta skill body.\n"
V1_TEXT = "# Version one\n\nOriginal instructions.\n"
V2_TEXT = "# Version two\n\nUpgraded instructions.\n"


@pytest.fixture()
def skills_root(tmp_path: Path) -> Path:
    root = tmp_path / "skills"
    root.mkdir()
    return root


# ---------------------------------------------------------------------------
# helpers: build skill sources / catalogs and read installed state through
# public entrypoints or the on-disk contract files only.
# ---------------------------------------------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _manifest(
    name: str,
    *,
    text: str = DEMO_TEXT,
    version: str = "1.0.0",
    source: str = "local:test",
    capabilities: list[str] | None = None,
    roles: list[str] | None = None,
    compatibility: str = ">=0.1.0 <1.0.0",
    description: str | None = "fixture skill",
    **overrides: object,
) -> dict[str, object]:
    manifest: dict[str, object] = {
        "schema_version": 1,
        "kind": "text",
        "name": name,
        "version": version,
        "source": source,
        "capabilities": sorted(capabilities if capabilities is not None else []),
        "roles": sorted(roles if roles is not None else ["reviewer"]),
        "compatibility": compatibility,
        "sha256": _sha256(text.encode("utf-8")),
    }
    if description is not None:
        manifest["description"] = description
    manifest.update(overrides)
    return manifest


def _write_skill_source(
    parent: Path,
    name: str = "demo-skill",
    *,
    text: str = DEMO_TEXT,
    version: str = "1.0.0",
    source: str = "local:test",
    capabilities: list[str] | None = None,
    roles: list[str] | None = None,
    compatibility: str = ">=0.1.0 <1.0.0",
    description: str | None = "fixture skill",
    manifest: dict[str, object] | None = None,
) -> Path:
    directory = parent / name
    directory.mkdir(parents=True, exist_ok=True)
    if manifest is None:
        manifest = _manifest(
            name,
            text=text,
            version=version,
            source=source,
            capabilities=capabilities,
            roles=roles,
            compatibility=compatibility,
            description=description,
        )
    _write_json(directory / SKILL_MANIFEST, manifest)
    (directory / SKILL_TEXT).write_bytes(text.encode("utf-8"))
    return directory


def _write_catalog(
    base: Path,
    specs: dict[str, dict[str, Any]],
    *,
    entry_overrides: dict[str, dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Path]]:
    """Create ``<base>/catalog/catalog.json`` with relative ``path`` entries."""
    catalog_dir = base / "catalog"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    sources: dict[str, Path] = {}
    entries: list[dict[str, Any]] = []
    for name, spec in specs.items():
        kwargs = dict(spec)
        text = kwargs.pop("text", DEMO_TEXT)
        source_dir = _write_skill_source(catalog_dir, name, text=text, **kwargs)
        sources[name] = source_dir
        manifest = _read_json(source_dir / SKILL_MANIFEST)
        entry: dict[str, Any] = {
            "name": name,
            "path": name,
            "version": manifest["version"],
            "sha256": manifest["sha256"],
        }
        entry.update((entry_overrides or {}).get(name, {}))
        entries.append(entry)
    catalog_path = catalog_dir / "catalog.json"
    _write_json(catalog_path, {"schema_version": 1, "skills": entries})
    return catalog_path, sources


def _lock(root: Path) -> dict[str, Any]:
    return _read_json(root / SKILL_LOCK)


def _lock_entries(root: Path) -> list[dict[str, Any]]:
    return list(_lock(root)["skills"])


def _audit_events(root: Path) -> list[dict[str, Any]]:
    path = root / SKILL_AUDIT
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _assert_event(
    record: dict[str, Any],
    *,
    event: str,
    name: str,
    version: str,
    source: str,
    sha256: str,
    previous_version: str | None = None,
) -> None:
    assert record["event"] == event
    assert record["name"] == name
    assert record["version"] == version
    assert record["source"] == source
    assert record["sha256"] == sha256
    assert record.get("previous_version") == previous_version
    assert isinstance(record["ts"], str) and record["ts"].strip()
    _parse_ts(record["ts"])


def _assert_same_skill(actual: Skill, expected: Skill) -> None:
    for field in (
        "name",
        "version",
        "source",
        "capabilities",
        "roles",
        "compatibility",
        "sha256",
        "description",
        "text",
        "locked",
        "path",
    ):
        assert getattr(actual, field) == getattr(expected, field), field


def _assert_not_installed(root: Path, name: str) -> None:
    assert not (root / name).exists(), name
    if (root / SKILL_LOCK).exists():
        assert all(entry["name"] != name for entry in _lock_entries(root)), name
    assert all(record.get("name") != name for record in _audit_events(root)), name


def _cli(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _copy_repo_roles_and_skills(tmp_path: Path) -> tuple[Path, Path]:
    roles_root = tmp_path / "roles"
    skills_root = tmp_path / "skills"
    shutil.copytree(REPO_ROOT / "roles", roles_root)
    shutil.copytree(REPO_ROOT / "skills", skills_root)
    return roles_root, skills_root


def _set_role_skills(role_yaml: Path, names: Sequence[str]) -> None:
    text = role_yaml.read_text(encoding="utf-8")
    if names:
        replacement = "skills:\n" + "\n".join(f"  - {name}" for name in names)
    else:
        replacement = "skills: []"
    updated, count = re.subn(
        r"(?m)^skills:.*(?:\n[ \t]+-[^\n]*)*", lambda _match: replacement, text, count=1
    )
    assert count == 1, f"{role_yaml} must declare a skills field"
    role_yaml.write_text(updated, encoding="utf-8")


# ---------------------------------------------------------------------------
# public surface
# ---------------------------------------------------------------------------


def test_public_constants_and_dataclass_surface() -> None:
    assert SKILL_MANIFEST == "skill.json"
    assert SKILL_TEXT == "SKILL.md"
    assert SKILL_LOCK == "skill-lock.json"
    assert SKILL_AUDIT == "skill-audit.jsonl"
    assert issubclass(SkillError, ValueError)
    assert dataclasses.is_dataclass(Skill)
    assert {field.name for field in dataclasses.fields(Skill)} == {
        "name",
        "version",
        "source",
        "capabilities",
        "roles",
        "compatibility",
        "sha256",
        "description",
        "text",
        "locked",
        "path",
    }


# ---------------------------------------------------------------------------
# local-directory install: layout, lock, audit, list
# ---------------------------------------------------------------------------


def test_install_from_local_directory_records_layout_lock_and_audit(
    skills_root: Path, tmp_path: Path
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources",
        "demo-skill",
        text=DEMO_TEXT,
        source="local:test",
        capabilities=["fs:read"],
        roles=["reviewer", "tester"],
        description="demo description",
    )
    digest = _sha256(DEMO_TEXT.encode("utf-8"))

    skill = install_skill(source_dir, root=skills_root)

    assert isinstance(skill, Skill)
    assert skill.name == "demo-skill"
    assert skill.version == "1.0.0"
    assert skill.source == "local:test"
    assert isinstance(skill.capabilities, tuple)
    assert set(skill.capabilities) == {"fs:read"}
    assert isinstance(skill.roles, tuple)
    assert set(skill.roles) == {"reviewer", "tester"}
    assert skill.compatibility == ">=0.1.0 <1.0.0"
    assert skill.sha256 == digest
    assert skill.description == "demo description"
    assert skill.text == DEMO_TEXT
    assert skill.locked is True
    assert skill.path == skills_root / "demo-skill"
    assert isinstance(skill.path, Path)

    installed = skills_root / "demo-skill"
    assert sorted(path.name for path in installed.iterdir()) == ["SKILL.md", "skill.json"]
    assert (installed / SKILL_TEXT).read_bytes() == DEMO_TEXT.encode("utf-8")
    assert _read_json(installed / SKILL_MANIFEST)["sha256"] == digest

    # The root holds only skill directories plus the lock file and append-only audit.
    assert sorted(path.name for path in skills_root.iterdir()) == [
        "demo-skill",
        SKILL_AUDIT,
        SKILL_LOCK,
    ]

    lock = _lock(skills_root)
    assert set(lock) == {"schema_version", "skills"}
    assert lock["schema_version"] == 1
    assert lock["skills"] == [
        {
            "name": "demo-skill",
            "version": "1.0.0",
            "source": "local:test",
            "capabilities": list(skill.capabilities),
            "roles": list(skill.roles),
            "compatibility": ">=0.1.0 <1.0.0",
            "sha256": digest,
        }
    ]

    events = _audit_events(skills_root)
    assert len(events) == 1
    _assert_event(
        events[0],
        event="install",
        name="demo-skill",
        version="1.0.0",
        source="local:test",
        sha256=digest,
    )

    listed = list_skills(root=skills_root)
    assert isinstance(listed, tuple)
    assert [item.name for item in listed] == ["demo-skill"]
    _assert_same_skill(listed[0], skill)


def test_sha256_covers_exact_skill_md_bytes(skills_root: Path, tmp_path: Path) -> None:
    """The digest is over raw SKILL.md bytes (CRLF and no trailing newline included)."""
    text = "# 精确字节\r\n\r\n- CR-01 检查\r\n- CR-02 验证"
    raw = text.encode("utf-8")
    digest = _sha256(raw)
    source_dir = _write_skill_source(
        tmp_path / "sources", "bytes-skill", text=text, roles=["reviewer"], capabilities=[]
    )

    skill = install_skill(source_dir, root=skills_root)

    assert skill.sha256 == digest
    assert skill.text.replace("\r\n", "\n") == text.replace("\r\n", "\n")
    assert (skills_root / "bytes-skill" / SKILL_TEXT).read_bytes() == raw
    assert _lock_entries(skills_root)[0]["sha256"] == digest
    assert _audit_events(skills_root)[0]["sha256"] == digest


def test_list_skills_discovers_installed_skills_in_lock_order(
    skills_root: Path, tmp_path: Path
) -> None:
    zeta_src = _write_skill_source(
        tmp_path / "sources", "zeta-skill", text=ALPHA_TEXT, source="local:zeta"
    )
    alpha_src = _write_skill_source(
        tmp_path / "sources", "alpha-skill", text=BETA_TEXT, source="local:alpha"
    )
    zeta = install_skill(zeta_src, root=skills_root)
    alpha = install_skill(alpha_src, root=skills_root)

    listed = list_skills(root=skills_root)
    by_name = {item.name: item for item in listed}
    assert set(by_name) == {"alpha-skill", "zeta-skill"}
    assert all(item.locked for item in listed)
    _assert_same_skill(by_name["zeta-skill"], zeta)
    _assert_same_skill(by_name["alpha-skill"], alpha)

    # The lock records are sorted by skill name; audit events keep action order.
    assert [entry["name"] for entry in _lock_entries(skills_root)] == [
        "alpha-skill",
        "zeta-skill",
    ]
    assert [record["name"] for record in _audit_events(skills_root)] == [
        "zeta-skill",
        "alpha-skill",
    ]
    assert all(item.text for item in listed)


# ---------------------------------------------------------------------------
# catalog install: selection, pins, relative paths
# ---------------------------------------------------------------------------


def test_install_from_multi_entry_catalog_selects_by_name(
    skills_root: Path, tmp_path: Path
) -> None:
    catalog_path, _sources = _write_catalog(
        tmp_path,
        {
            "alpha-skill": {"text": ALPHA_TEXT, "source": "catalog:alpha"},
            "beta-skill": {"text": BETA_TEXT, "source": "catalog:beta"},
        },
    )

    beta = install_skill(catalog_path, name="beta-skill", root=skills_root)

    assert beta.name == "beta-skill"
    assert beta.source == "catalog:beta"
    assert beta.sha256 == _sha256(BETA_TEXT.encode("utf-8"))
    assert beta.text == BETA_TEXT
    assert beta.locked is True
    assert [item.name for item in list_skills(root=skills_root)] == ["beta-skill"]
    assert not (skills_root / "alpha-skill").exists()
    assert [record["name"] for record in _audit_events(skills_root)] == ["beta-skill"]
    assert _audit_events(skills_root)[0]["source"] == "catalog:beta"

    alpha = install_skill(catalog_path, name="alpha-skill", root=skills_root)

    assert alpha.name == "alpha-skill"
    assert alpha.source == "catalog:alpha"
    assert alpha.sha256 == _sha256(ALPHA_TEXT.encode("utf-8"))
    assert {item.name for item in list_skills(root=skills_root)} == {
        "alpha-skill",
        "beta-skill",
    }
    assert [entry["name"] for entry in _lock_entries(skills_root)] == [
        "alpha-skill",
        "beta-skill",
    ]
    assert [record["name"] for record in _audit_events(skills_root)] == [
        "beta-skill",
        "alpha-skill",
    ]


def test_install_single_entry_catalog_without_name(skills_root: Path, tmp_path: Path) -> None:
    catalog_path, _sources = _write_catalog(
        tmp_path,
        {"only-skill": {"text": ALPHA_TEXT, "source": "catalog:only"}},
    )

    skill = install_skill(catalog_path, root=skills_root)

    assert skill.name == "only-skill"
    assert skill.source == "catalog:only"
    assert skill.sha256 == _sha256(ALPHA_TEXT.encode("utf-8"))
    assert [item.name for item in list_skills(root=skills_root)] == ["only-skill"]
    _assert_event(
        _audit_events(skills_root)[0],
        event="install",
        name="only-skill",
        version="1.0.0",
        source="catalog:only",
        sha256=skill.sha256,
    )


def test_catalog_selection_errors_leave_root_empty(skills_root: Path, tmp_path: Path) -> None:
    catalog_path, _sources = _write_catalog(
        tmp_path,
        {
            "alpha-skill": {"text": ALPHA_TEXT, "source": "catalog:alpha"},
            "beta-skill": {"text": BETA_TEXT, "source": "catalog:beta"},
        },
    )

    # A multi-entry catalog cannot be installed without selecting one name.
    with pytest.raises(SkillError):
        install_skill(catalog_path, root=skills_root)
    _assert_not_installed(skills_root, "alpha-skill")
    _assert_not_installed(skills_root, "beta-skill")

    with pytest.raises(SkillError):
        install_skill(catalog_path, name="ghost-skill", root=skills_root)
    _assert_not_installed(skills_root, "ghost-skill")
    assert list_skills(root=skills_root) == ()


def test_catalog_pins_must_match_manifest_version_and_skill_sha256(
    skills_root: Path, tmp_path: Path
) -> None:
    catalog_path, _sources = _write_catalog(
        tmp_path,
        {
            "alpha-skill": {"text": ALPHA_TEXT, "source": "catalog:alpha"},
            "beta-skill": {"text": BETA_TEXT, "source": "catalog:beta"},
        },
        entry_overrides={
            "alpha-skill": {"sha256": "0" * 64},
            "beta-skill": {"version": "9.9.9"},
        },
    )

    with pytest.raises(SkillError):
        install_skill(catalog_path, name="alpha-skill", root=skills_root)
    _assert_not_installed(skills_root, "alpha-skill")

    with pytest.raises(SkillError):
        install_skill(catalog_path, name="beta-skill", root=skills_root)
    _assert_not_installed(skills_root, "beta-skill")

    assert list_skills(root=skills_root) == ()
    assert _audit_events(skills_root) == []


@pytest.mark.parametrize("omitted", [("version",), ("sha256",), ("version", "sha256")])
def test_catalog_entries_require_all_pins(
    skills_root: Path, tmp_path: Path, omitted: tuple[str, ...]
) -> None:
    """Every catalog entry carries exactly name/path/version/sha256; pins are mandatory."""
    catalog_path, _sources = _write_catalog(
        tmp_path,
        {"unpinned-skill": {"text": ALPHA_TEXT, "version": "1.2.3", "source": "catalog:unpinned"}},
    )
    catalog = _read_json(catalog_path)
    for field in omitted:
        catalog["skills"][0].pop(field)
    _write_json(catalog_path, catalog)

    with pytest.raises(SkillError):
        install_skill(catalog_path, name="unpinned-skill", root=skills_root)

    _assert_not_installed(skills_root, "unpinned-skill")
    assert _audit_events(skills_root) == []


def test_catalog_entry_extra_fields_are_rejected(skills_root: Path, tmp_path: Path) -> None:
    catalog_path, _sources = _write_catalog(
        tmp_path, {"alpha-skill": {"text": ALPHA_TEXT, "source": "catalog:alpha"}}
    )
    catalog = _read_json(catalog_path)
    catalog["skills"][0]["description"] = "not part of the catalog entry contract"
    _write_json(catalog_path, catalog)

    with pytest.raises(SkillError):
        install_skill(catalog_path, name="alpha-skill", root=skills_root)

    _assert_not_installed(skills_root, "alpha-skill")


def test_catalog_paths_resolve_relative_to_catalog_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skills_root = tmp_path / "installed"
    source_dir = _write_skill_source(
        tmp_path / "store", "relative-skill", text=ALPHA_TEXT, source="catalog:relative"
    )
    manifest = _read_json(source_dir / SKILL_MANIFEST)
    catalog_dir = tmp_path / "catalogs" / "nested"
    catalog_dir.mkdir(parents=True)
    relative = Path(os.path.relpath(source_dir, catalog_dir)).as_posix()
    assert relative.startswith("..")
    catalog_path = catalog_dir / "catalog.json"
    _write_json(
        catalog_path,
        {
            "schema_version": 1,
            "skills": [
                {
                    "name": "relative-skill",
                    "path": relative,
                    "version": manifest["version"],
                    "sha256": manifest["sha256"],
                }
            ],
        },
    )
    other_cwd = tmp_path / "elsewhere"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    skill = install_skill(catalog_path, root=skills_root)

    assert skill.name == "relative-skill"
    assert skill.source == "catalog:relative"
    assert skill.sha256 == _sha256(ALPHA_TEXT.encode("utf-8"))
    assert (skills_root / "relative-skill" / SKILL_TEXT).read_bytes() == ALPHA_TEXT.encode("utf-8")


def test_catalog_schema_version_must_be_1(skills_root: Path, tmp_path: Path) -> None:
    catalog_path, _sources = _write_catalog(
        tmp_path, {"alpha-skill": {"text": ALPHA_TEXT, "source": "catalog:alpha"}}
    )
    catalog = _read_json(catalog_path)
    catalog["schema_version"] = 2
    _write_json(catalog_path, catalog)

    with pytest.raises(SkillError):
        install_skill(catalog_path, name="alpha-skill", root=skills_root)
    _assert_not_installed(skills_root, "alpha-skill")


def test_manifest_description_is_optional(skills_root: Path, tmp_path: Path) -> None:
    manifest = _manifest("no-desc-skill", text=ALPHA_TEXT, roles=["reviewer"], description=None)
    assert "description" not in manifest
    source_dir = _write_skill_source(
        tmp_path / "sources", "no-desc-skill", text=ALPHA_TEXT, manifest=manifest
    )

    skill = install_skill(source_dir, root=skills_root)

    assert skill.name == "no-desc-skill"
    assert isinstance(skill.description, str)
    assert skill.sha256 == _sha256(ALPHA_TEXT.encode("utf-8"))
    assert [item.name for item in list_skills(root=skills_root)] == ["no-desc-skill"]


def test_repo_catalog_installs_builtin_skill_into_temp_root(skills_root: Path) -> None:
    """The shipped catalog is a valid offline source; installation stays in tmp_path."""
    repo_catalog = REPO_ROOT / "skills" / "catalog.json"
    assert repo_catalog.is_file(), "repo skills/catalog.json must ship the built-in catalog"

    skill = install_skill(repo_catalog, name=BUILTIN_SKILL, root=skills_root)

    assert skill.name == BUILTIN_SKILL
    assert skill.source == "builtin"
    assert "reviewer" in skill.roles
    assert skill.text.strip()
    assert skill.locked is True
    assert skill.sha256 == _sha256((REPO_ROOT / "skills" / BUILTIN_SKILL / SKILL_TEXT).read_bytes())
    assert [item.name for item in list_skills(root=skills_root)] == [BUILTIN_SKILL]
    _assert_event(
        _audit_events(skills_root)[0],
        event="install",
        name=BUILTIN_SKILL,
        version=skill.version,
        source="builtin",
        sha256=skill.sha256,
    )


# ---------------------------------------------------------------------------
# resolve: text, role applicability, capability boundary
# ---------------------------------------------------------------------------


def test_resolve_skill_returns_locked_text_for_applicable_role(
    skills_root: Path, tmp_path: Path
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources",
        "review-skill",
        text=DEMO_TEXT,
        roles=["reviewer", "tester"],
        capabilities=["fs:read"],
    )
    installed = install_skill(source_dir, root=skills_root)

    resolved = resolve_skill(
        "review-skill", role="reviewer", capabilities=("fs:read",), root=skills_root
    )
    assert isinstance(resolved, Skill)
    _assert_same_skill(resolved, installed)
    assert resolved.text == DEMO_TEXT
    assert resolved.locked is True
    assert resolved.path == skills_root / "review-skill"

    # A role with a superset of the required capabilities also resolves.
    tester = resolve_skill(
        "review-skill", role="tester", capabilities=("fs:read", "shell"), root=skills_root
    )
    assert tester.sha256 == installed.sha256

    # A zero-capability skill resolves for any declared role with no grants.
    zero_src = _write_skill_source(
        tmp_path / "sources", "zero-skill", text=BETA_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(zero_src, root=skills_root)
    zero = resolve_skill("zero-skill", role="reviewer", capabilities=(), root=skills_root)
    assert zero.name == "zero-skill"
    assert zero.sha256 == _sha256(BETA_TEXT.encode("utf-8"))


def test_resolve_skill_enforces_declared_roles(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "reviewer-only", roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)

    assert (
        resolve_skill("reviewer-only", role="reviewer", capabilities=(), root=skills_root).name
        == "reviewer-only"
    )
    with pytest.raises(SkillError):
        resolve_skill("reviewer-only", role="pm", capabilities=(), root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill(
            "reviewer-only",
            role="coder",
            capabilities=("fs:read", "fs:write", "shell"),
            root=skills_root,
        )
    # An unscoped reference (role omitted) still accepts a zero-capability skill.
    assert resolve_skill("reviewer-only", root=skills_root).name == "reviewer-only"


def test_resolve_skill_enforces_capability_subset(skills_root: Path, tmp_path: Path) -> None:
    writer_src = _write_skill_source(
        tmp_path / "sources",
        "writer-skill",
        roles=["coder"],
        capabilities=["fs:read", "fs:write"],
    )
    install_skill(writer_src, root=skills_root)
    reviewer_writer_src = _write_skill_source(
        tmp_path / "sources-reviewer",
        "review-writer-skill",
        roles=["coder", "reviewer"],
        capabilities=["fs:write"],
    )
    install_skill(reviewer_writer_src, root=skills_root)

    # A skill requiring fs:write cannot be resolved by a role granted nothing.
    with pytest.raises(SkillError):
        resolve_skill("review-writer-skill", role="reviewer", capabilities=(), root=skills_root)

    # Every declared skill capability must be granted; partial grants are insufficient.
    with pytest.raises(SkillError):
        resolve_skill("writer-skill", role="coder", capabilities=(), root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("writer-skill", role="coder", capabilities=("fs:read",), root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("writer-skill", role="coder", capabilities=("fs:write",), root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill(
            "writer-skill", role="coder", capabilities=("fs:read", "shell"), root=skills_root
        )

    ok = resolve_skill(
        "writer-skill", role="coder", capabilities=("fs:read", "fs:write"), root=skills_root
    )
    assert ok.name == "writer-skill"
    assert set(ok.capabilities) == {"fs:read", "fs:write"}

    superset = resolve_skill(
        "writer-skill",
        role="coder",
        capabilities=("fs:read", "fs:write", "shell"),
        root=skills_root,
    )
    assert superset.sha256 == ok.sha256

    # Resolving several names for one role is repeated resolve_skill with the same boundary.
    names = ["writer-skill", "review-writer-skill"]
    resolved = tuple(
        resolve_skill(
            name,
            role="coder",
            capabilities=("fs:read", "fs:write", "shell"),
            root=skills_root,
        )
        for name in names
    )
    assert [item.name for item in resolved] == names


def test_manifest_accepts_network_and_mcp_capability_vocabulary(
    skills_root: Path, tmp_path: Path
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources",
        "net-skill",
        roles=["coder"],
        capabilities=["mcp:github", "network"],
    )

    skill = install_skill(source_dir, root=skills_root)

    assert set(skill.capabilities) == {"mcp:github", "network"}
    resolved = resolve_skill(
        "net-skill",
        role="coder",
        capabilities=("mcp:github", "network"),
        root=skills_root,
    )
    assert set(resolved.capabilities) == {"mcp:github", "network"}
    with pytest.raises(SkillError):
        resolve_skill("net-skill", role="coder", capabilities=("network",), root=skills_root)


# ---------------------------------------------------------------------------
# compatibility with the running se version
# ---------------------------------------------------------------------------


def test_incompatible_se_version_is_rejected_on_install(skills_root: Path, tmp_path: Path) -> None:
    for name, compatibility in (
        ("future-skill", ">=9.0.0"),
        ("old-only-skill", "<0.1.0"),
        ("next-major-skill", ">=1.0.0"),
    ):
        source_dir = _write_skill_source(
            tmp_path / "sources", name, roles=["reviewer"], compatibility=compatibility
        )
        with pytest.raises(SkillError):
            install_skill(source_dir, root=skills_root)
        _assert_not_installed(skills_root, name)

    accepted_src = _write_skill_source(
        tmp_path / "sources", "compat-skill", roles=["reviewer"], compatibility=">=0.1.0"
    )
    accepted = install_skill(accepted_src, root=skills_root)
    assert accepted.compatibility == ">=0.1.0"
    assert accepted.sha256 == _sha256(DEMO_TEXT.encode("utf-8"))


def test_upgrade_to_incompatible_version_is_rejected(skills_root: Path, tmp_path: Path) -> None:
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "compat-skill", text=V1_TEXT, version="1.0.0"
    )
    v2_src = _write_skill_source(
        tmp_path / "sources-v2",
        "compat-skill",
        text=V2_TEXT,
        version="2.0.0",
        compatibility=">=9.0.0",
    )
    install_skill(v1_src, root=skills_root)

    with pytest.raises(SkillError):
        upgrade_skill("compat-skill", v2_src, root=skills_root)

    current = list_skills(root=skills_root)
    assert [(item.name, item.version, item.sha256) for item in current] == [
        ("compat-skill", "1.0.0", _sha256(V1_TEXT.encode("utf-8")))
    ]
    assert [record["event"] for record in _audit_events(skills_root)] == ["install"]


# ---------------------------------------------------------------------------
# upgrade
# ---------------------------------------------------------------------------


def test_upgrade_replaces_files_lock_and_audit(skills_root: Path, tmp_path: Path) -> None:
    v1_src = _write_skill_source(
        tmp_path / "sources-v1",
        "upgrade-skill",
        text=V1_TEXT,
        version="1.0.0",
        source="local:upstream",
        roles=["reviewer"],
        capabilities=[],
    )
    v2_src = _write_skill_source(
        tmp_path / "sources-v2",
        "upgrade-skill",
        text=V2_TEXT,
        version="2.0.0",
        source="local:upstream",
        roles=["reviewer", "tester"],
        capabilities=["fs:read"],
        description="upgraded skill",
    )
    first = install_skill(v1_src, root=skills_root)

    second = upgrade_skill("upgrade-skill", v2_src, root=skills_root)

    assert isinstance(second, Skill)
    assert second.name == "upgrade-skill"
    assert second.version == "2.0.0"
    assert second.source == "local:upstream"
    assert second.sha256 == _sha256(V2_TEXT.encode("utf-8"))
    assert second.text == V2_TEXT
    assert second.description == "upgraded skill"
    assert set(second.capabilities) == {"fs:read"}
    assert set(second.roles) == {"reviewer", "tester"}
    assert second.locked is True
    assert second.path == skills_root / "upgrade-skill"
    assert (skills_root / "upgrade-skill" / SKILL_TEXT).read_bytes() == V2_TEXT.encode("utf-8")
    assert _read_json(skills_root / "upgrade-skill" / SKILL_MANIFEST)["version"] == "2.0.0"
    assert sorted(path.name for path in (skills_root / "upgrade-skill").iterdir()) == [
        "SKILL.md",
        "skill.json",
    ]

    listed = list_skills(root=skills_root)
    assert len(listed) == 1
    _assert_same_skill(listed[0], second)

    lock = _lock(skills_root)
    assert lock["skills"] == [
        {
            "name": "upgrade-skill",
            "version": "2.0.0",
            "source": "local:upstream",
            "capabilities": list(second.capabilities),
            "roles": list(second.roles),
            "compatibility": ">=0.1.0 <1.0.0",
            "sha256": second.sha256,
        }
    ]

    events = _audit_events(skills_root)
    assert [record["event"] for record in events] == ["install", "upgrade"]
    _assert_event(
        events[0],
        event="install",
        name="upgrade-skill",
        version="1.0.0",
        source="local:upstream",
        sha256=first.sha256,
    )
    _assert_event(
        events[1],
        event="upgrade",
        name="upgrade-skill",
        version="2.0.0",
        source="local:upstream",
        sha256=second.sha256,
        previous_version="1.0.0",
    )


@pytest.mark.parametrize("candidate_version", ["1.0.0", "0.9.0"])
def test_upgrade_requires_strictly_higher_version(
    skills_root: Path, tmp_path: Path, candidate_version: str
) -> None:
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "upgrade-skill", text=V1_TEXT, version="1.0.0"
    )
    install_skill(v1_src, root=skills_root)
    snapshot_lock = _lock(skills_root)
    snapshot_audit = _audit_events(skills_root)
    candidate = _write_skill_source(
        tmp_path / "candidate",
        "upgrade-skill",
        text=V2_TEXT,
        version=candidate_version,
    )

    with pytest.raises(SkillError):
        upgrade_skill("upgrade-skill", candidate, root=skills_root)

    current = list_skills(root=skills_root)
    assert [(item.name, item.version) for item in current] == [("upgrade-skill", "1.0.0")]
    assert (skills_root / "upgrade-skill" / SKILL_TEXT).read_bytes() == V1_TEXT.encode("utf-8")
    assert _lock(skills_root) == snapshot_lock
    assert _audit_events(skills_root) == snapshot_audit


def test_upgrade_requires_same_name(skills_root: Path, tmp_path: Path) -> None:
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "upgrade-skill", text=V1_TEXT, version="1.0.0"
    )
    install_skill(v1_src, root=skills_root)
    snapshot_lock = _lock(skills_root)
    candidate = _write_skill_source(
        tmp_path / "candidate", "other-skill", text=V2_TEXT, version="2.0.0"
    )

    with pytest.raises(SkillError):
        upgrade_skill("upgrade-skill", candidate, root=skills_root)

    assert [item.name for item in list_skills(root=skills_root)] == ["upgrade-skill"]
    assert not (skills_root / "other-skill").exists()
    assert _lock(skills_root) == snapshot_lock
    assert [record["event"] for record in _audit_events(skills_root)] == ["install"]


@pytest.mark.parametrize("case", ["bad-checksum", "extra-file", "incompatible"])
def test_upgrade_with_invalid_candidate_leaves_current_install_intact(
    skills_root: Path, tmp_path: Path, case: str
) -> None:
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "upgrade-skill", text=V1_TEXT, version="1.0.0"
    )
    first = install_skill(v1_src, root=skills_root)
    snapshot_lock = _lock(skills_root)
    snapshot_audit = _audit_events(skills_root)
    snapshot_bytes = (skills_root / "upgrade-skill" / SKILL_TEXT).read_bytes()

    if case == "bad-checksum":
        manifest = _manifest(
            "upgrade-skill", text=V2_TEXT, version="2.0.0", sha256="0" * 64, roles=["reviewer"]
        )
        candidate = _write_skill_source(
            tmp_path / "candidate", "upgrade-skill", text=V2_TEXT, manifest=manifest
        )
    elif case == "extra-file":
        candidate = _write_skill_source(
            tmp_path / "candidate", "upgrade-skill", text=V2_TEXT, version="2.0.0"
        )
        (candidate / "helper.sh").write_bytes(b"#!/bin/sh\n")
    else:
        candidate = _write_skill_source(
            tmp_path / "candidate",
            "upgrade-skill",
            text=V2_TEXT,
            version="2.0.0",
            compatibility=">=9.0.0",
        )

    with pytest.raises(SkillError):
        upgrade_skill("upgrade-skill", candidate, root=skills_root)

    assert _lock(skills_root) == snapshot_lock
    assert _audit_events(skills_root) == snapshot_audit
    assert (skills_root / "upgrade-skill" / SKILL_TEXT).read_bytes() == snapshot_bytes
    current = list_skills(root=skills_root)
    assert [(item.name, item.version, item.sha256) for item in current] == [
        ("upgrade-skill", "1.0.0", first.sha256)
    ]


# ---------------------------------------------------------------------------
# remove
# ---------------------------------------------------------------------------


def test_remove_deletes_directory_lock_entry_and_appends_audit(
    skills_root: Path, tmp_path: Path
) -> None:
    alpha_src = _write_skill_source(
        tmp_path / "sources", "alpha-skill", text=ALPHA_TEXT, source="local:alpha"
    )
    beta_src = _write_skill_source(
        tmp_path / "sources", "beta-skill", text=BETA_TEXT, source="local:beta"
    )
    alpha = install_skill(alpha_src, root=skills_root)
    install_skill(beta_src, root=skills_root)

    removed = remove_skill("alpha-skill", root=skills_root)

    assert isinstance(removed, Skill)
    assert removed.name == "alpha-skill"
    assert removed.version == "1.0.0"
    assert removed.source == "local:alpha"
    assert removed.sha256 == alpha.sha256
    assert not (skills_root / "alpha-skill").exists()
    assert [item.name for item in list_skills(root=skills_root)] == ["beta-skill"]
    assert [entry["name"] for entry in _lock_entries(skills_root)] == ["beta-skill"]

    events = _audit_events(skills_root)
    assert [record["event"] for record in events] == ["install", "install", "remove"]
    _assert_event(
        events[-1],
        event="remove",
        name="alpha-skill",
        version="1.0.0",
        source="local:alpha",
        sha256=alpha.sha256,
    )

    assert (
        resolve_skill("beta-skill", role="reviewer", capabilities=(), root=skills_root).name
        == "beta-skill"
    )
    with pytest.raises(SkillError):
        resolve_skill("alpha-skill", role="reviewer", capabilities=(), root=skills_root)


def test_remove_last_skill_leaves_an_empty_consistent_root(
    skills_root: Path, tmp_path: Path
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "only-skill", text=ALPHA_TEXT, source="local:only"
    )
    installed = install_skill(source_dir, root=skills_root)

    removed = remove_skill("only-skill", root=skills_root)

    assert removed.name == "only-skill"
    assert removed.sha256 == installed.sha256
    assert list_skills(root=skills_root) == ()
    assert _lock_entries(skills_root) == []
    assert [record["event"] for record in _audit_events(skills_root)] == [
        "install",
        "remove",
    ]
    with pytest.raises(SkillError):
        resolve_skill("only-skill", role="reviewer", capabilities=(), root=skills_root)


# ---------------------------------------------------------------------------
# unknown names, same-name conflicts, duplicate manifest names
# ---------------------------------------------------------------------------


def test_unknown_skill_is_rejected_by_all_entrypoints(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)

    with pytest.raises(SkillError):
        resolve_skill("ghost-skill", role="reviewer", capabilities=(), root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("ghost-skill", root=skills_root)
    with pytest.raises(SkillError):
        remove_skill("ghost-skill", root=skills_root)
    with pytest.raises(SkillError):
        upgrade_skill("ghost-skill", source_dir, root=skills_root)

    assert [item.name for item in list_skills(root=skills_root)] == ["demo-skill"]
    assert [record["event"] for record in _audit_events(skills_root)] == ["install"]
    assert [entry["name"] for entry in _lock_entries(skills_root)] == ["demo-skill"]


def test_reinstall_same_name_conflicts_and_preserves_existing_install(
    skills_root: Path, tmp_path: Path
) -> None:
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "demo-skill", text=V1_TEXT, version="1.0.0", source="local:v1"
    )
    v2_src = _write_skill_source(
        tmp_path / "sources-v2", "demo-skill", text=V2_TEXT, version="1.1.0", source="local:v2"
    )
    first = install_skill(v1_src, root=skills_root)
    snapshot_lock = _lock(skills_root)
    snapshot_audit = _audit_events(skills_root)

    with pytest.raises(SkillError):
        install_skill(v2_src, root=skills_root)
    # Reinstalling the exact same source/name also conflicts: upgrades go through upgrade_skill.
    with pytest.raises(SkillError):
        install_skill(v1_src, root=skills_root)

    current = list_skills(root=skills_root)
    assert [(item.name, item.version, item.sha256) for item in current] == [
        ("demo-skill", "1.0.0", first.sha256)
    ]
    assert (skills_root / "demo-skill" / SKILL_TEXT).read_bytes() == V1_TEXT.encode("utf-8")
    assert _lock(skills_root) == snapshot_lock
    assert _audit_events(skills_root) == snapshot_audit


def test_duplicate_manifest_names_in_root_are_rejected(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "dup-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    # Two directories now claim the same manifest name; the copy is not in the lock either.
    shutil.copytree(skills_root / "dup-skill", skills_root / "dup-skill-copy")
    assert _read_json(skills_root / "dup-skill-copy" / SKILL_MANIFEST)["name"] == "dup-skill"

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("dup-skill", role="reviewer", capabilities=(), root=skills_root)


# ---------------------------------------------------------------------------
# checksum, lock and metadata consistency
# ---------------------------------------------------------------------------


def test_source_manifest_checksum_mismatch_is_rejected(skills_root: Path, tmp_path: Path) -> None:
    manifest = _manifest("bad-sha-skill", text=DEMO_TEXT, sha256="0" * 64, roles=["reviewer"])
    source_dir = _write_skill_source(
        tmp_path / "sources", "bad-sha-skill", text=DEMO_TEXT, manifest=manifest
    )

    with pytest.raises(SkillError):
        install_skill(source_dir, root=skills_root)

    _assert_not_installed(skills_root, "bad-sha-skill")
    assert list_skills(root=skills_root) == ()


def test_source_manifest_sha256_must_be_lowercase_hex(skills_root: Path, tmp_path: Path) -> None:
    digest = _sha256(DEMO_TEXT.encode("utf-8"))
    manifest = _manifest(
        "upper-sha-skill", text=DEMO_TEXT, sha256=digest.upper(), roles=["reviewer"]
    )
    source_dir = _write_skill_source(
        tmp_path / "sources", "upper-sha-skill", text=DEMO_TEXT, manifest=manifest
    )

    with pytest.raises(SkillError):
        install_skill(source_dir, root=skills_root)

    _assert_not_installed(skills_root, "upper-sha-skill")


def test_post_install_skill_md_tamper_is_rejected(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    installed_md = skills_root / "demo-skill" / SKILL_TEXT
    installed_md.write_bytes(installed_md.read_bytes() + b"\n# tampered\n")

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("demo-skill", role="reviewer", capabilities=(), root=skills_root)
    with pytest.raises(SkillError):
        remove_skill("demo-skill", root=skills_root)

    # A rejected list/resolve/remove must not rewrite lock or audit.
    assert len(_lock_entries(skills_root)) == 1
    assert [record["event"] for record in _audit_events(skills_root)] == ["install"]


@pytest.mark.parametrize(
    "tamper",
    [
        "lock_version",
        "lock_sha256",
        "lock_source",
        "lock_roles",
        "lock_capabilities",
        "lock_compatibility",
        "manifest_version",
        "manifest_sha256",
        "manifest_source",
        "manifest_roles",
        "manifest_capabilities",
        "manifest_compatibility",
    ],
)
def test_lock_or_metadata_mismatch_is_rejected(
    skills_root: Path, tmp_path: Path, tamper: str
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    lock_path = skills_root / SKILL_LOCK
    manifest_path = skills_root / "demo-skill" / SKILL_MANIFEST

    if tamper.startswith("lock_"):
        field = tamper.removeprefix("lock_")
        lock = _read_json(lock_path)
        entry = lock["skills"][0]
        tampered = {
            "version": "9.9.9",
            "sha256": "0" * 64,
            "source": "local:other",
            "roles": ["pm"],
            "capabilities": ["fs:read"],
            "compatibility": ">=0.1.0",
        }[field]
        entry[field] = tampered
        _write_json(lock_path, lock)
    else:
        field = tamper.removeprefix("manifest_")
        manifest = _read_json(manifest_path)
        tampered = {
            "version": "9.9.9",
            "sha256": "f" * 64,
            "source": "local:other",
            "roles": ["pm"],
            "capabilities": ["fs:read"],
            "compatibility": ">=0.1.0",
        }[field]
        manifest[field] = tampered
        _write_json(manifest_path, manifest)

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("demo-skill", role="reviewer", capabilities=(), root=skills_root)


def test_lock_schema_version_must_be_1(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    lock_path = skills_root / SKILL_LOCK
    lock = _read_json(lock_path)
    lock["schema_version"] = 2
    _write_json(lock_path, lock)

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("demo-skill", role="reviewer", capabilities=(), root=skills_root)


def test_missing_lock_file_is_rejected(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    (skills_root / SKILL_LOCK).unlink()

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("demo-skill", role="reviewer", capabilities=(), root=skills_root)


def test_unlocked_skill_directory_is_rejected(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources",
        "installed-skill",
        text=ALPHA_TEXT,
        roles=["reviewer"],
        capabilities=[],
    )
    install_skill(source_dir, root=skills_root)
    rogue_src = _write_skill_source(
        tmp_path / "rogue", "rogue-skill", text=BETA_TEXT, roles=["reviewer"], capabilities=[]
    )
    shutil.copytree(rogue_src, skills_root / "rogue-skill")

    with pytest.raises(SkillError):
        list_skills(root=skills_root)


def test_missing_installed_directory_is_rejected(skills_root: Path, tmp_path: Path) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    shutil.rmtree(skills_root / "demo-skill")

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("demo-skill", role="reviewer", capabilities=(), root=skills_root)


# ---------------------------------------------------------------------------
# text-only layout: extra and executable files are refused
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("helper.sh", b"#!/bin/sh\necho build\n"),
        ("tool.py", b"print('run me')\n"),
        ("payload.bin", b"\x00\x01\x02\xff"),
        ("notes.txt", b"plain text is still not part of the layout\n"),
        ("nested/helper.sh", b"#!/bin/sh\necho nested\n"),
    ],
)
def test_extra_files_in_source_are_rejected(
    skills_root: Path, tmp_path: Path, filename: str, payload: bytes
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "extra-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    extra = source_dir / filename
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_bytes(payload)

    with pytest.raises(SkillError):
        install_skill(source_dir, root=skills_root)

    _assert_not_installed(skills_root, "extra-skill")
    assert list_skills(root=skills_root) == ()


@pytest.mark.parametrize("filename", ["helper.sh", "payload.bin", "notes.txt", "nested/helper.sh"])
def test_post_install_extra_file_is_rejected(
    skills_root: Path, tmp_path: Path, filename: str
) -> None:
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, roles=["reviewer"], capabilities=[]
    )
    install_skill(source_dir, root=skills_root)
    extra = skills_root / "demo-skill" / filename
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_bytes(b"#!/bin/sh\necho not allowed\n")

    with pytest.raises(SkillError):
        list_skills(root=skills_root)
    with pytest.raises(SkillError):
        resolve_skill("demo-skill", role="reviewer", capabilities=(), root=skills_root)


# ---------------------------------------------------------------------------
# manifest validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "changes"),
    [
        ("schema_version", {"schema_version": 2}),
        ("kind_not_text", {"kind": "executable"}),
        ("name_not_lowercase", {"name": "Demo-Skill"}),
        ("version_not_semver", {"version": "1.0"}),
        ("version_leading_v", {"version": "v1.0.0"}),
        ("source_empty", {"source": ""}),
        ("roles_empty", {"roles": []}),
        ("role_unknown", {"roles": ["admin"]}),
        ("capability_unknown", {"capabilities": ["admin"]}),
        ("capability_mcp_without_name", {"capabilities": ["mcp:"]}),
        ("compatibility_unparseable", {"compatibility": ">=banana"}),
        ("sha256_not_hex", {"sha256": "not-a-sha"}),
        ("sha256_too_short", {"sha256": "abc123"}),
    ],
)
def test_invalid_manifest_is_rejected_without_installing(
    skills_root: Path, tmp_path: Path, label: str, changes: dict[str, object]
) -> None:
    manifest = _manifest("demo-skill", text=DEMO_TEXT, roles=["reviewer"])
    manifest.update(changes)
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, manifest=manifest
    )

    with pytest.raises(SkillError):
        install_skill(source_dir, root=skills_root)

    _assert_not_installed(skills_root, "demo-skill")


@pytest.mark.parametrize(
    "missing",
    [
        "schema_version",
        "kind",
        "name",
        "version",
        "source",
        "capabilities",
        "roles",
        "compatibility",
        "sha256",
    ],
)
def test_manifest_missing_required_field_is_rejected(
    skills_root: Path, tmp_path: Path, missing: str
) -> None:
    manifest = _manifest("demo-skill", text=DEMO_TEXT, roles=["reviewer"])
    manifest.pop(missing)
    source_dir = _write_skill_source(
        tmp_path / "sources", "demo-skill", text=DEMO_TEXT, manifest=manifest
    )

    with pytest.raises(SkillError):
        install_skill(source_dir, root=skills_root)

    _assert_not_installed(skills_root, "demo-skill")


def test_missing_source_files_are_rejected(skills_root: Path, tmp_path: Path) -> None:
    no_text = tmp_path / "sources" / "no-text"
    no_text.mkdir(parents=True)
    _write_json(no_text / SKILL_MANIFEST, _manifest("no-text", text=DEMO_TEXT, roles=["reviewer"]))
    with pytest.raises(SkillError):
        install_skill(no_text, root=skills_root)
    _assert_not_installed(skills_root, "no-text")

    no_manifest = tmp_path / "sources" / "no-manifest"
    no_manifest.mkdir(parents=True)
    (no_manifest / SKILL_TEXT).write_bytes(DEMO_TEXT.encode("utf-8"))
    with pytest.raises(SkillError):
        install_skill(no_manifest, root=skills_root)
    _assert_not_installed(skills_root, "no-manifest")

    missing = tmp_path / "sources" / "does-not-exist"
    with pytest.raises(SkillError):
        install_skill(missing, root=skills_root)
    assert list_skills(root=skills_root) == ()


# ---------------------------------------------------------------------------
# audit ordering and fields
# ---------------------------------------------------------------------------


def test_audit_jsonl_is_append_only_with_ordered_fields(skills_root: Path, tmp_path: Path) -> None:
    alpha_v1 = _write_skill_source(
        tmp_path / "alpha-v1", "alpha-skill", text=ALPHA_TEXT, version="1.0.0", source="local:alpha"
    )
    alpha_v2 = _write_skill_source(
        tmp_path / "alpha-v2", "alpha-skill", text=V2_TEXT, version="2.0.0", source="local:alpha"
    )
    beta = _write_skill_source(
        tmp_path / "sources", "beta-skill", text=BETA_TEXT, version="1.0.0", source="local:beta"
    )

    install_skill(alpha_v1, root=skills_root)
    install_skill(beta, root=skills_root)
    upgrade_skill("alpha-skill", alpha_v2, root=skills_root)
    remove_skill("beta-skill", root=skills_root)

    events = _audit_events(skills_root)
    assert [(record["event"], record["name"], record["version"]) for record in events] == [
        ("install", "alpha-skill", "1.0.0"),
        ("install", "beta-skill", "1.0.0"),
        ("upgrade", "alpha-skill", "2.0.0"),
        ("remove", "beta-skill", "1.0.0"),
    ]
    assert [record.get("previous_version") for record in events] == [
        None,
        None,
        "1.0.0",
        None,
    ]
    _assert_event(
        events[0],
        event="install",
        name="alpha-skill",
        version="1.0.0",
        source="local:alpha",
        sha256=_sha256(ALPHA_TEXT.encode("utf-8")),
    )
    _assert_event(
        events[1],
        event="install",
        name="beta-skill",
        version="1.0.0",
        source="local:beta",
        sha256=_sha256(BETA_TEXT.encode("utf-8")),
    )
    _assert_event(
        events[2],
        event="upgrade",
        name="alpha-skill",
        version="2.0.0",
        source="local:alpha",
        sha256=_sha256(V2_TEXT.encode("utf-8")),
        previous_version="1.0.0",
    )
    _assert_event(
        events[3],
        event="remove",
        name="beta-skill",
        version="1.0.0",
        source="local:beta",
        sha256=_sha256(BETA_TEXT.encode("utf-8")),
    )
    for record in events:
        assert {"ts", "event", "name", "version", "source", "sha256"} <= set(record)
        assert len(record["sha256"]) == 64
    parsed = [_parse_ts(record["ts"]) for record in events]
    assert parsed == sorted(parsed)

    lines = [
        line
        for line in (skills_root / SKILL_AUDIT).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == len(events)


# ---------------------------------------------------------------------------
# CLI: se skill list/install/upgrade/remove/verify
# ---------------------------------------------------------------------------


def test_cli_skill_lifecycle_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "cli-skills"
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "cli-skill", text=V1_TEXT, version="1.0.0", source="local:cli"
    )
    v2_src = _write_skill_source(
        tmp_path / "sources-v2", "cli-skill", text=V2_TEXT, version="2.0.0", source="local:cli"
    )

    code, _out, err = _cli(capsys, ["skill", "install", str(v1_src), "--skills-dir", str(root)])
    assert code == 0, err
    assert err == ""
    assert (root / "cli-skill" / SKILL_TEXT).is_file()
    assert [entry["version"] for entry in _lock_entries(root)] == ["1.0.0"]
    assert [record["event"] for record in _audit_events(root)] == ["install"]

    code, out, err = _cli(capsys, ["skill", "list", "--skills-dir", str(root)])
    assert code == 0, err
    assert err == ""
    assert "cli-skill" in out

    code, out, err = _cli(capsys, ["skill", "verify", "--skills-dir", str(root)])
    assert code == 0, err
    assert err == ""

    code, out, err = _cli(capsys, ["skill", "verify", "cli-skill", "--skills-dir", str(root)])
    assert code == 0, err
    assert err == ""

    code, _out, err = _cli(
        capsys, ["skill", "upgrade", "cli-skill", str(v2_src), "--skills-dir", str(root)]
    )
    assert code == 0, err
    assert err == ""
    assert [entry["version"] for entry in _lock_entries(root)] == ["2.0.0"]
    assert (root / "cli-skill" / SKILL_TEXT).read_bytes() == V2_TEXT.encode("utf-8")
    assert [record["event"] for record in _audit_events(root)] == ["install", "upgrade"]

    code, _out, err = _cli(capsys, ["skill", "verify", "cli-skill", "--skills-dir", str(root)])
    assert code == 0, err

    code, _out, err = _cli(capsys, ["skill", "remove", "cli-skill", "--skills-dir", str(root)])
    assert code == 0, err
    assert err == ""
    assert not (root / "cli-skill").exists()
    assert _lock_entries(root) == []
    assert [record["event"] for record in _audit_events(root)] == [
        "install",
        "upgrade",
        "remove",
    ]

    code, out, err = _cli(capsys, ["skill", "list", "--skills-dir", str(root)])
    assert code == 0, err
    assert "cli-skill" not in out


def test_cli_install_from_catalog_selects_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "catalog-skills"
    catalog_path, _sources = _write_catalog(
        tmp_path,
        {
            "alpha-skill": {"text": ALPHA_TEXT, "source": "catalog:alpha"},
            "beta-skill": {"text": BETA_TEXT, "source": "catalog:beta"},
        },
    )

    code, _out, err = _cli(
        capsys,
        [
            "skill",
            "install",
            str(catalog_path),
            "--name",
            "beta-skill",
            "--skills-dir",
            str(root),
        ],
    )
    assert code == 0, err
    assert err == ""
    assert {path.name for path in root.iterdir() if path.is_dir()} == {"beta-skill"}
    assert [entry["name"] for entry in _lock_entries(root)] == ["beta-skill"]

    # A multi-entry catalog without --name is an expected SkillError.
    code, _out, err = _cli(
        capsys,
        ["skill", "install", str(catalog_path), "--skills-dir", str(tmp_path / "no-name")],
    )
    assert code == 1
    assert err.strip()
    assert "Traceback" not in err
    assert not (tmp_path / "no-name" / "alpha-skill").exists()
    assert not (tmp_path / "no-name" / "beta-skill").exists()

    code, _out, err = _cli(
        capsys,
        [
            "skill",
            "install",
            str(catalog_path),
            "--name",
            "ghost-skill",
            "--skills-dir",
            str(tmp_path / "no-name"),
        ],
    )
    assert code == 1
    assert err.strip()
    assert "Traceback" not in err


def test_cli_single_entry_catalog_without_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "single-skills"
    catalog_path, _sources = _write_catalog(
        tmp_path, {"only-skill": {"text": ALPHA_TEXT, "source": "catalog:only"}}
    )

    code, _out, err = _cli(
        capsys, ["skill", "install", str(catalog_path), "--skills-dir", str(root)]
    )

    assert code == 0, err
    assert err == ""
    assert [item.name for item in list_skills(root=root)] == ["only-skill"]


def test_cli_expected_skill_errors_exit_1_with_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "cli-skills"
    v1_src = _write_skill_source(
        tmp_path / "sources-v1", "cli-skill", text=V1_TEXT, version="1.0.0", source="local:cli"
    )
    assert _cli(capsys, ["skill", "install", str(v1_src), "--skills-dir", str(root)])[0] == 0

    error_commands = [
        ["skill", "verify", "ghost-skill", "--skills-dir", str(root)],
        ["skill", "remove", "ghost-skill", "--skills-dir", str(root)],
        ["skill", "upgrade", "ghost-skill", str(v1_src), "--skills-dir", str(root)],
        ["skill", "install", str(v1_src), "--skills-dir", str(root)],  # duplicate name
        ["skill", "upgrade", "cli-skill", str(v1_src), "--skills-dir", str(root)],  # not higher
    ]
    for argv in error_commands:
        code, _out, err = _cli(capsys, argv)
        assert code == 1, (argv, err)
        assert err.strip(), argv
        assert "Traceback" not in err, argv

    # Checksum and compatibility failures are reported, not raised, by the CLI.
    bad_sha = _write_skill_source(
        tmp_path / "bad-sha",
        "bad-sha-skill",
        manifest=_manifest("bad-sha-skill", text=DEMO_TEXT, sha256="0" * 64, roles=["reviewer"]),
    )
    code, _out, err = _cli(
        capsys, ["skill", "install", str(bad_sha), "--skills-dir", str(tmp_path / "bad-root")]
    )
    assert code == 1
    assert err.strip()
    assert "Traceback" not in err
    assert not (tmp_path / "bad-root" / "bad-sha-skill").exists()

    incompatible = _write_skill_source(
        tmp_path / "incompatible",
        "future-skill",
        compatibility=">=9.0.0",
    )
    code, _out, err = _cli(
        capsys,
        ["skill", "install", str(incompatible), "--skills-dir", str(tmp_path / "bad-root")],
    )
    assert code == 1
    assert err.strip()
    assert "Traceback" not in err
    assert not (tmp_path / "bad-root" / "future-skill").exists()

    # Post-install tamper makes list/verify fail with exit 1 and a stderr message.
    installed_md = root / "cli-skill" / SKILL_TEXT
    installed_md.write_bytes(installed_md.read_bytes() + b"\n# tampered\n")
    for argv in (
        ["skill", "list", "--skills-dir", str(root)],
        ["skill", "verify", "--skills-dir", str(root)],
        ["skill", "verify", "cli-skill", "--skills-dir", str(root)],
    ):
        code, _out, err = _cli(capsys, argv)
        assert code == 1, argv
        assert err.strip(), argv
        assert "Traceback" not in err, argv

    # Failed mutations left no audit trail: only the original install is recorded.
    assert [record["event"] for record in _audit_events(root)] == ["install"]
    assert [entry["name"] for entry in _lock_entries(root)] == ["cli-skill"]


# ---------------------------------------------------------------------------
# v1 regression: seven roles, empty skill references, prompts unchanged
# ---------------------------------------------------------------------------


def test_v1_empty_skills_regression_roles_and_prompts() -> None:
    roles = load_roles()
    assert set(roles) == set(ROLE_CODES)
    for code in ROLE_CODES:
        assert roles[code].skills == (), code
        assert roles[code].prompt.strip(), code

    prompts = {role.code: role.prompt for role in roles.values()}
    for task_id, role_code in PROMPT_ROLE.items():
        system = planning_request(task_id)["system"]
        assert system in prompts[role_code], (task_id, role_code)


# ---------------------------------------------------------------------------
# se.roles.load_roles startup validation with a temp roles/ + skills/ pair
# ---------------------------------------------------------------------------


def test_load_roles_accepts_builtin_skill_enabled_for_reviewer(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    builtin = next(
        (item for item in list_skills(root=skills_root) if item.name == BUILTIN_SKILL), None
    )
    assert builtin is not None, "repo skills/ must ship the installed, locked built-in skill"
    assert "reviewer" in builtin.roles
    assert set(builtin.capabilities) <= set(load_roles()["reviewer"].capabilities)

    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL])

    roles = load_roles(root=roles_root, default_harness="claude")

    assert roles["reviewer"].skills == (BUILTIN_SKILL,)
    assert all(roles[code].skills == () for code in ROLE_CODES if code != "reviewer")
    resolved = resolve_skill(
        BUILTIN_SKILL,
        role="reviewer",
        capabilities=roles["reviewer"].capabilities,
        root=skills_root,
    )
    assert resolved.name == BUILTIN_SKILL
    assert resolved.sha256 == builtin.sha256
    assert resolved.text == builtin.text
    assert resolved.locked is True


def test_load_roles_accepts_installed_skill_within_role_capabilities(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    source_dir = _write_skill_source(
        tmp_path / "sources",
        "coder-helper-skill",
        roles=["coder"],
        capabilities=["fs:read", "shell"],
    )
    install_skill(source_dir, root=skills_root)
    _set_role_skills(roles_root / "coder" / "role.yaml", ["coder-helper-skill"])

    roles = load_roles(root=roles_root, default_harness="claude")

    assert roles["coder"].skills == ("coder-helper-skill",)
    assert all(roles[code].skills == () for code in ROLE_CODES if code != "coder")


def test_load_roles_rejects_unknown_skill_reference(tmp_path: Path) -> None:
    roles_root, _skills_root = _copy_repo_roles_and_skills(tmp_path)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", ["ghost-skill"])

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_skill_not_applicable_to_role(tmp_path: Path) -> None:
    roles_root, _skills_root = _copy_repo_roles_and_skills(tmp_path)
    # The built-in skill is reviewer-only; pm has no capability grants either.
    _set_role_skills(roles_root / "pm" / "role.yaml", [BUILTIN_SKILL])

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_skill_capability_overreach(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    source_dir = _write_skill_source(
        tmp_path / "sources", "writer-skill", roles=["reviewer"], capabilities=["fs:write"]
    )
    install_skill(source_dir, root=skills_root)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", ["writer-skill"])

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_tampered_skill(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL])
    skill_md = skills_root / BUILTIN_SKILL / SKILL_TEXT
    skill_md.write_bytes(skill_md.read_bytes() + b"\n# tampered\n")

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_skill_missing_from_lock(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    lock_path = skills_root / SKILL_LOCK
    lock = _read_json(lock_path)
    lock["skills"] = [entry for entry in lock["skills"] if entry["name"] != BUILTIN_SKILL]
    _write_json(lock_path, lock)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL])

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_duplicate_skill_manifest_names(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL])
    shutil.copytree(skills_root / BUILTIN_SKILL, skills_root / "duplicate-copy")
    assert _read_json(skills_root / "duplicate-copy" / SKILL_MANIFEST)["name"] == BUILTIN_SKILL

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_extra_executable_in_skill(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL])
    (skills_root / BUILTIN_SKILL / "helper.sh").write_bytes(b"#!/bin/sh\necho nope\n")

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_incompatible_skill(tmp_path: Path) -> None:
    roles_root, skills_root = _copy_repo_roles_and_skills(tmp_path)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL])
    manifest_path = skills_root / BUILTIN_SKILL / SKILL_MANIFEST
    manifest = _read_json(manifest_path)
    manifest["compatibility"] = ">=9.0.0"
    _write_json(manifest_path, manifest)
    lock_path = skills_root / SKILL_LOCK
    lock = _read_json(lock_path)
    for entry in lock["skills"]:
        if entry["name"] == BUILTIN_SKILL:
            entry["compatibility"] = ">=9.0.0"
    _write_json(lock_path, lock)

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")


def test_load_roles_rejects_duplicate_skill_reference(tmp_path: Path) -> None:
    roles_root, _skills_root = _copy_repo_roles_and_skills(tmp_path)
    _set_role_skills(roles_root / "reviewer" / "role.yaml", [BUILTIN_SKILL, BUILTIN_SKILL])

    with pytest.raises(ValueError):
        load_roles(root=roles_root, default_harness="claude")
