"""Offline skill registry (#150): text-only skills, manifests, lock and audit."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from operator import eq, ge, gt, le, lt
from pathlib import Path
from typing import Any

from ..config import load_config

SKILL_MANIFEST, SKILL_TEXT = "skill.json", "SKILL.md"
SKILL_LOCK, SKILL_AUDIT = "skill-lock.json", "skill-audit.jsonl"
_ROLES = ("architect", "coder", "evaluator", "fixer", "planner", "pm", "reviewer", "tester")
_CAPS = frozenset({"fs:read", "fs:write", "shell", "network"})
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_SHA, _CLAUSE = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^(>=|<=|>|<|==)?(\d+\.\d+\.\d+)$")
_CMP = {"==": eq, ">=": ge, "<=": le, ">": gt, "<": lt}
_ROOT = Path(__file__).resolve().parents[3]
_LOCK_KEYS = ("name", "version", "source", "capabilities", "roles", "compatibility", "sha256")
_MANIFEST_KEYS = frozenset(_LOCK_KEYS) | {"schema_version", "kind", "description"}
_CATALOG_KEYS = frozenset({"name", "path", "version", "sha256"})


class SkillError(ValueError):
    """Skill contract, lock, checksum or governance violation."""


@dataclasses.dataclass(frozen=True, slots=True)
class Skill:
    name: str
    version: str
    source: str
    capabilities: tuple[str, ...]
    roles: tuple[str, ...]
    compatibility: str
    sha256: str
    description: str
    text: str
    locked: bool
    path: Path


def _need(ok: object, message: str) -> None:
    if not ok:
        raise SkillError(message)


def _match(value: Any, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _root(root: str | Path | None) -> Path:
    if root is not None:
        return Path(root)
    path = Path(load_config().paths.skills_dir)
    return path if path.is_absolute() else _ROOT / path


def _se_version() -> str:
    with (_ROOT / "pyproject.toml").open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def _key(version: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(version)
    if match is None:
        raise SkillError(f"版本须为 X.Y.Z：{version!r}")
    a, b, c = match.groups()
    return int(a), int(b), int(c)


def _check_compat(spec: str, name: str) -> None:
    clauses = [part for part in re.split(r"[\s,]+", spec.strip()) if part]
    _need(bool(clauses), f"{name} compatibility 为空")
    current, have = _se_version(), _key(_se_version())
    for clause in clauses:
        match = _CLAUSE.fullmatch(clause)
        if match is None:
            raise SkillError(f"{name} compatibility 子句非法：{clause!r}")
        want = _key(match.group(2))
        ok = _CMP[match.group(1) or "=="](have, want)
        _need(ok, f"不兼容：{name} 要求 se {spec}，当前 {current}")


def _read_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SkillError(f"{label} {path} 无法读取：{exc}") from exc


def _capabilities(value: Any, label: str) -> None:
    _need(isinstance(value, list), f"{label}.capabilities 必须是数组")
    words: list[Any] = []
    for word in value:
        ok = isinstance(word, str) and (
            word in _CAPS or (word.startswith("mcp:") and len(word) > 4)
        )
        _need(ok, f"未知能力：{word!r}")
        _need(word not in words, f"重复能力：{word!r}")
        words.append(word)


def _roles(value: Any, label: str) -> None:
    _need(isinstance(value, list) and bool(value), f"{label}.roles 必须是非空数组")
    roles: list[Any] = []
    for word in value:
        _need(
            isinstance(word, str) and word in _ROLES and word not in roles,
            f"未知或重复角色：{word!r}",
        )
        roles.append(word)


def _read_manifest(directory: Path) -> Mapping[str, Any]:
    path = directory / SKILL_MANIFEST
    data = _read_json(path, "skill 清单")
    tag = "skill 清单"
    _need(isinstance(data, Mapping), f"{tag} 必须是对象")
    unknown, missing = (
        sorted(set(data) - _MANIFEST_KEYS),
        sorted(_MANIFEST_KEYS - {"description"} - set(data)),
    )
    _need(not unknown and not missing, f"{tag} 字段错：未知 {unknown}，缺少 {missing}")
    schema_ok = type(data.get("schema_version")) is int and data["schema_version"] == 1
    _need(schema_ok, f"{tag} schema_version 须为 1")
    _need(data.get("kind") == "text", f"{tag} kind 须为 'text'")
    name, version, source = data.get("name"), data.get("version"), data.get("source")
    compat, digest = data.get("compatibility"), data.get("sha256")
    _need(_match(name, _NAME), f"{tag} name 非法：{name!r}")
    _need(_match(version, _VERSION), f"{tag} version 非法：{version!r}")
    _need(isinstance(source, str) and bool(source.strip()), f"{tag} source 必须非空")
    _need("description" not in data or isinstance(data["description"], str), "description 非法")
    _need(isinstance(compat, str) and bool(compat.strip()), f"{tag} compatibility 必须非空")
    _check_compat(compat, name)
    _need(_match(digest, _SHA), f"{tag} sha256 非法")
    _capabilities(data.get("capabilities"), f"skill {name}")
    _roles(data.get("roles"), f"skill {name}")
    return data


def _load_dir(directory: Path) -> Skill:
    _need(directory.is_dir(), f"skill 目录不存在：{directory}")
    entries = {path.name: path for path in directory.iterdir()}
    extras = sorted(set(entries) - {SKILL_MANIFEST, SKILL_TEXT})
    _need(not extras, f"文本型 skill 边界违规：{directory} 发现额外文件 {extras}")
    for filename in (SKILL_MANIFEST, SKILL_TEXT):
        path = entries.get(filename)
        _need(
            path is not None and not path.is_symlink() and path.is_file(),
            f"{directory} 缺 {filename}",
        )
    manifest = _read_manifest(directory)
    content = entries[SKILL_TEXT].read_bytes()
    actual, expected = hashlib.sha256(content).hexdigest(), str(manifest["sha256"])
    _need(actual == expected, f"SHA-256 校验失败：{manifest['name']} 期望 {expected} 实际 {actual}")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillError(f"{manifest['name']} 的 {SKILL_TEXT} 不是 UTF-8：{exc}") from exc
    _need(bool(text.strip()), f"{manifest['name']} 的 {SKILL_TEXT} 为空")
    return Skill(
        str(manifest["name"]),
        str(manifest["version"]),
        str(manifest["source"]),
        tuple(map(str, manifest["capabilities"])),
        tuple(map(str, manifest["roles"])),
        str(manifest["compatibility"]),
        actual,
        str(manifest.get("description", "")),
        text,
        False,
        directory,
    )


def _lock_record(skill: Skill) -> dict[str, Any]:
    fields = dataclasses.asdict(skill)
    return {
        key: list(fields[key]) if key in ("capabilities", "roles") else fields[key]
        for key in _LOCK_KEYS
    }


def _read_lock(root: Path) -> dict[str, dict[str, Any]]:
    path = root / SKILL_LOCK
    if not path.is_file():
        return {}
    data = _read_json(path, "skill 锁文件")
    tag = "skill 锁文件"
    skills: Any = data.get("skills") if isinstance(data, Mapping) else None
    _need(isinstance(skills, list) and data.get("schema_version") == 1, f"{tag} {path} 无效")
    records: dict[str, dict[str, Any]] = {}
    for entry in skills:
        name: Any = entry.get("name") if isinstance(entry, Mapping) else None
        _need(_match(name, _NAME) and name not in records, f"{tag} name 非法或重复：{name!r}")
        records[name] = dict(entry)
    return records


def _write_lock(root: Path, records: Mapping[str, Mapping[str, Any]]) -> None:
    path = root / SKILL_LOCK
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    payload = {"schema_version": 1, "skills": [dict(records[name]) for name in sorted(records)]}
    try:
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _discover(root: Path, *, require_lock: bool = True) -> tuple[Skill, ...]:
    lock = _read_lock(root)
    if not root.exists():
        _need(not lock, f"skill 根不存在但存在锁记录：{root}")
        return ()
    _need(root.is_dir(), f"skill 根不是目录：{root}")
    found: dict[str, Skill] = {}
    for directory in sorted(root.iterdir(), key=lambda path: path.name):
        if not directory.is_dir():
            continue
        _need(not directory.is_symlink(), f"文本型 skill 边界违规：不允许符号链接 {directory}")
        skill = _load_dir(directory)
        _need(directory.name == skill.name, f"同名冲突：{directory.name!r} != {skill.name!r}")
        record = lock.get(skill.name)
        _need(record is not None or not require_lock, f"未锁定：{skill.name} 不在 {SKILL_LOCK} 中")
        _need(
            record is None or record == _lock_record(skill),
            f"锁文件不一致：{skill.name} 的清单/SHA-256 不符",
        )
        found[skill.name] = dataclasses.replace(skill, locked=record is not None)
    if require_lock:
        stale = sorted(set(lock) - set(found))
        _need(not stale, f"锁文件记录不存在目录：{'、'.join(stale)}")
    return tuple(found[name] for name in sorted(found))


def _from_source(source: str | Path, name: str | None) -> Skill:
    path = Path(source)
    _need(path.exists(), f"本地来源不存在：{path}")
    if path.is_dir() and (path / SKILL_MANIFEST).is_file():
        skill = _load_dir(path)
        _need(name is None or skill.name == name, f"同名冲突：来源为 {skill.name!r}，请求 {name!r}")
        return skill
    if path.is_dir():
        path = path / "catalog.json"
    _need(path.is_file(), f"本地来源无效：{source}（需 skill 目录或 catalog.json）")
    data = _read_json(path, "本地清单")
    tag = "本地清单"
    skills: Any = data.get("skills") if isinstance(data, Mapping) else None
    valid = isinstance(skills, list) and bool(skills) and data.get("schema_version") == 1
    _need(valid, f"{tag} {path} 无效")
    entries: list[Mapping[str, Any]] = []
    for entry in skills:
        _need(isinstance(entry, Mapping) and set(entry) == _CATALOG_KEYS, f"{tag} 条目字段错")
        ename = entry.get("name")
        no_dup = all(e["name"] != ename for e in entries)
        _need(_match(ename, _NAME) and no_dup, f"{tag} name 非法或重复：{ename!r}")
        _need(
            isinstance(entry.get("path"), str) and bool(str(entry["path"]).strip()),
            f"{tag} {ename!r} 缺少 path",
        )
        entries.append(entry)
    _need(
        name is not None or len(entries) == 1, f"{tag} 含 {len(entries)} 个 skill，请用 name 选择"
    )
    selected = [e for e in entries if name is None or e["name"] == name]
    _need(bool(selected), f"{tag} 未声明 {name!r}")
    entry = selected[0]
    skill = _load_dir(path.parent / str(entry["path"]))
    _need(skill.name == entry["name"], f"{tag} 声明 {entry['name']!r}，实际 {skill.name!r}")
    _need(
        str(entry["version"]) == skill.version,
        f"清单校验失败：{skill.name} 版本 {skill.version} 不符",
    )
    _need(entry["sha256"] == skill.sha256, f"SHA-256 校验失败：{skill.name} 与本地清单声明不符")
    return skill


def _append_audit(root: Path, event: str, skill: Skill, previous: str | None = None) -> None:
    payload: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "event": event,
        "name": skill.name,
        "version": skill.version,
        "source": skill.source,
        "sha256": skill.sha256,
    }
    if previous is not None:
        payload["previous_version"] = previous
    with (root / SKILL_AUDIT).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _stage(candidate: Skill, root: Path) -> tuple[Path, Skill]:
    stage = Path(tempfile.mkdtemp(prefix=f".skill-{candidate.name}-", dir=root.parent))
    try:
        shutil.copyfile(candidate.path / SKILL_MANIFEST, stage / SKILL_MANIFEST)
        shutil.copyfile(candidate.path / SKILL_TEXT, stage / SKILL_TEXT)
        return stage, _load_dir(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def _check_role_grant(skill: Skill, role: str, capabilities: tuple[str, ...]) -> None:
    _need(
        role in skill.roles,
        f"越权：{skill.name} 不适用于角色 {role}（适用：{'、'.join(skill.roles)}）",
    )
    missing = sorted(set(skill.capabilities) - set(capabilities))
    _need(not missing, f"越权：{skill.name} 需要 capabilities {missing}，角色 {role} 不具备")


def list_skills(root: str | Path | None = None) -> tuple[Skill, ...]:
    """Discover installed skills in *root*, verifying checksums, lock and conflicts."""
    return _discover(_root(root))


def resolve_skill(
    name: str,
    *,
    role: str | None = None,
    capabilities: Iterable[str] = (),
    root: str | Path | None = None,
) -> Skill:
    """Reference one installed, locked skill; optionally enforce role/capability boundary."""
    _need(not isinstance(capabilities, str), "capabilities 必须是能力集合，不能是单个字符串")
    skill = next((item for item in _discover(_root(root)) if item.name == name), None)
    _need(skill is not None, f"未知 skill：{name!r} 未安装或不存在")
    assert skill is not None
    if role is not None:
        _check_role_grant(skill, role, tuple(capabilities))
    return skill


def install_skill(
    source: str | Path, *, name: str | None = None, root: str | Path | None = None
) -> Skill:
    """Install a skill from a local directory or JSON catalog (offline)."""
    skill_root = _root(root)
    candidate = _from_source(source, name)
    skill_root.mkdir(parents=True, exist_ok=True)
    lock = _read_lock(skill_root)
    target = skill_root / candidate.name
    existing = {item.name for item in _discover(skill_root, require_lock=False)}
    _need(
        candidate.name not in existing and candidate.name not in lock and not target.exists(),
        f"同名冲突：skill {candidate.name!r} 已安装；升级请用 upgrade",
    )
    stage, staged = _stage(candidate, skill_root)
    os.replace(stage, target)
    lock[candidate.name] = _lock_record(staged)
    _write_lock(skill_root, lock)
    _append_audit(skill_root, "install", staged)
    return dataclasses.replace(staged, locked=True, path=target)


def upgrade_skill(name: str, source: str | Path, *, root: str | Path | None = None) -> Skill:
    """Upgrade an installed skill from a local source; target version must be higher."""
    skill_root = _root(root)
    current = next((skill for skill in _discover(skill_root) if skill.name == name), None)
    _need(current is not None, f"未安装：无法升级 skill {name!r}")
    assert current is not None
    candidate = _from_source(source, name)
    _need(
        _key(candidate.version) > _key(current.version),
        f"升级必须提升版本：{name} {current.version} -> {candidate.version}",
    )
    target = skill_root / name
    stage, staged = _stage(candidate, skill_root)
    shutil.rmtree(target)
    os.replace(stage, target)
    lock = _read_lock(skill_root)
    lock[name] = _lock_record(staged)
    _write_lock(skill_root, lock)
    _append_audit(skill_root, "upgrade", staged, current.version)
    return dataclasses.replace(staged, locked=True, path=target)


def remove_skill(name: str, *, root: str | Path | None = None) -> Skill:
    """Uninstall *name*: remove its directory and lock entry, then audit the removal."""
    skill_root = _root(root)
    current = next((skill for skill in _discover(skill_root) if skill.name == name), None)
    _need(current is not None, f"未安装：无法移除 skill {name!r}")
    assert current is not None
    target = skill_root / name
    shutil.rmtree(target)
    lock = _read_lock(skill_root)
    lock.pop(name, None)
    _write_lock(skill_root, lock)
    _append_audit(skill_root, "remove", current)
    return dataclasses.replace(current, locked=False, path=target)
