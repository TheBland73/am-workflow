"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import se
from se.cli._internal.gc import duration_arg, run_gc
from se.config import load_config
from se.contracts import check_refs, check_schema, check_vocab
from se.orchestrator import Sealer
from se.skills import Skill, SkillError, install_skill, list_skills, remove_skill, upgrade_skill

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _skill_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    skill = commands.add_parser("skill", help="离线管理本地技能（#150）")
    actions = skill.add_subparsers(dest="skill_action", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--skills-dir", help="技能根目录（缺省 paths.skills_dir）")
    actions.add_parser("list", parents=[common], help="列出已锁定技能")
    parser = actions.add_parser("install", parents=[common], help="从本地目录/清单安装")
    parser.add_argument("source", help="本地技能目录或 catalog.json")
    parser.add_argument("--name", help="清单含多个技能时选择 name")
    parser = actions.add_parser("upgrade", parents=[common], help="升级已安装技能")
    parser.add_argument("name")
    parser.add_argument("source", help="本地技能目录或 catalog.json")
    parser = actions.add_parser("remove", parents=[common], help="卸载技能")
    parser.add_argument("name")
    parser = actions.add_parser("verify", parents=[common], help="校验锁、清单与 SHA-256")
    parser.add_argument("names", nargs="*")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="启动一个 run（D-021）")
    run_command.add_argument("--idea", required=True, help="一句话想法")
    _skill_parser(commands)
    check_command = commands.add_parser("check", help="运行 C 域三个检查器（§1.4）")
    check_command.add_argument("run_id", help="run-id")
    seal_command = commands.add_parser("seal", help="幂等补写封存（§1.4）")
    seal_command.add_argument("run_id", help="run-id")
    gc_command = commands.add_parser("gc", help="清理已封存 run（§1.4）")
    gc_command.add_argument("--runs-dir", metavar="PATH", help="run 根目录")
    older = gc_command.add_mutually_exclusive_group(required=True)
    older.add_argument("--older-than", metavar="DURATION", type=duration_arg)
    older.add_argument("--all-sealed", action="store_true")
    gc_command.add_argument("--dry-run", action="store_true")
    gc_command.add_argument("--yes", action="store_true")
    gc_command.add_argument("--json", action="store_true")
    return parser


def _skill_line(skill: Skill) -> str:
    return f"{skill.name}@{skill.version} sha256={skill.sha256} roles={','.join(skill.roles)}"


def _run_skill(args: argparse.Namespace) -> int:
    root, action = args.skills_dir, args.skill_action
    try:
        if action == "list":
            for skill in list_skills(root):
                print(_skill_line(skill))
        elif action == "install":
            print("installed " + _skill_line(install_skill(args.source, name=args.name, root=root)))
        elif action == "upgrade":
            print("upgraded " + _skill_line(upgrade_skill(args.name, args.source, root=root)))
        elif action == "remove":
            print("removed " + _skill_line(remove_skill(args.name, root=root)))
        else:
            selected = list_skills(root)
            if args.names:
                by_name = {skill.name: skill for skill in selected}
                missing = [name for name in args.names if name not in by_name]
                if missing:
                    raise SkillError(f"未知 skill：{'、'.join(missing)} 未安装或不存在")
                selected = tuple(by_name[name] for name in args.names)
            for skill in selected:
                print("verified " + _skill_line(skill))
            print(f"OK {len(selected)} skill(s) verified")
    except (SkillError, OSError) as exc:
        print(f"skill: {exc}", file=sys.stderr)
        return 1
    return 0


def _resolve_run(run_id: str) -> Path:
    if _RUN_ID.fullmatch(run_id) is None or run_id in {".", ".."} or run_id.endswith("."):
        raise ValueError(f"非法 run-id：{run_id!r}")
    runs_dir = Path(load_config().paths.runs_dir)
    run_dir = runs_dir / run_id
    if not run_dir.is_dir():
        raise FileNotFoundError(f"run 不存在：{run_dir}")
    resolved_root = runs_dir.resolve(strict=True)
    if run_dir.resolve(strict=True).parent != resolved_root:
        raise ValueError(f"run 路径越界：{run_dir}")
    return run_dir


def _check(run_id: str) -> int:
    run_dir = _resolve_run(run_id)
    findings = []
    for checker in (check_schema, check_vocab, check_refs):
        findings.extend(checker(run_dir))
    findings.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    for finding in findings:
        print(json.dumps(finding, ensure_ascii=True, sort_keys=True))
    return 1 if findings else 0


def _seal(run_id: str) -> int:
    run_dir = _resolve_run(run_id)
    sealed_at = Sealer(run_dir).seal()
    print(f"sealed {run_id} at {sealed_at}")
    return 0


def _fail(command: str, exc: BaseException) -> int:
    message = f"se {command} 失败：{exc}"
    try:
        print(message, file=sys.stderr)
    except UnicodeEncodeError:
        print(f"se {command} failed: {ascii(str(exc))}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se run --idea <text>``, ``se check/seal/gc`` or ``se skill ...``."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea, wait_for_control=True)
        print(run_dir.name)
        return 0
    if args.command == "skill":
        return _run_skill(args)
    if args.command == "check":
        try:
            return _check(args.run_id)
        except (OSError, ValueError) as exc:
            return _fail("check", exc)
    if args.command == "seal":
        try:
            return _seal(args.run_id)
        except (OSError, ValueError) as exc:
            return _fail("seal", exc)
    if args.command == "gc":
        try:
            return run_gc(args)
        except (OSError, ValueError) as exc:
            return _fail("gc", exc)
    return 2


__all__ = ["main"]
