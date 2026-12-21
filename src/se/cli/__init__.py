"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import se
from se.skills import Skill, SkillError, install_skill, list_skills, remove_skill, upgrade_skill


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


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se run --idea <text>`` or an offline ``se skill ...`` subcommand."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea, wait_for_control=True)
        print(run_dir.name)
        return 0
    if args.command == "skill":
        return _run_skill(args)
    return 2


__all__ = ["main"]
