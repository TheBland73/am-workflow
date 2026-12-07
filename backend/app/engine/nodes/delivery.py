"""交付节点的事实采集：这次运行到底交付了什么。

交付物是**可核对的事实**，不是模型的一段描述：提交 sha、构建命令的退出码、产物路径与
体积都必须从工作区本身读出来。所以这里只做三件事：

1. 读 git 事实（分支、HEAD、最近提交、是否有未提交改动）；
2. 若节点 config 里给了 ``build_command``，在工作区跑一次并记录退出码与输出末尾；
3. 若给了 ``artifact_paths``，逐个核对「文件非空 / 目录非空」，缺了直接失败。

失败语义：构建非零退出、声明的产物不存在，都抛 ``NodeFailureError(fatal=True)``——
交付这一步是「我说有，就真有」的地方，不能静默降级成一句「未提供」。

配置项（都在节点 config 里，全部可选）：

``build_command``   构建命令（如 ``flutter build apk --debug``）
``build_cwd``       构建目录（相对工作区，缺省工作区根）
``build_timeout_s`` 构建超时秒数（缺省 600）
``artifact_paths``  产物相对路径列表；``dir`` 视为目录、其余视为文件
"""

from __future__ import annotations

import json
from pathlib import Path

from app.artifacts.store import workspace_dir
from app.extras import workspace_git

from .base import NodeContext, NodeFailureError

#: 构建超时缺省值：apk / 桌面构建常常几分钟，180s 不够。
BUILD_TIMEOUT_S = 600

#: 提交列表最多引用多少条：交付文档是给人看的，不是 git log 的镜像。
MAX_COMMITS = 10

#: 产物清单最多列多少项。
MAX_ARTIFACTS = 20


def _git_facts(workspace: Path) -> dict:
    """工作区的 git 事实；没有仓库时 ``initialized=False``，不报错。"""
    if not (workspace / ".git").exists():
        return {"initialized": False, "branch": "", "head": "", "dirty": False, "commits": []}
    return {
        "initialized": True,
        "branch": workspace_git.current_branch(workspace),
        "head": workspace_git.head_sha(workspace),
        "dirty": workspace_git.is_dirty(workspace),
        "commits": workspace_git.recent_commits(workspace, limit=MAX_COMMITS),
    }


def _artifact_rows(config: dict, workspace: Path) -> list[dict]:
    """核对声明的产物，返回可写进文档的行；缺一个就整体失败。"""
    raw = config.get("artifact_paths") or []
    if isinstance(raw, str):
        raw = [raw]
    rows: list[dict] = []
    missing: list[str] = []
    for item in list(raw)[:MAX_ARTIFACTS]:
        text = str(item or "").strip()
        if not text:
            continue
        path = Path(text)
        absolute = path if path.is_absolute() else workspace / path
        if absolute.is_dir():
            files = [one for one in absolute.rglob("*") if one.is_file()]
            if not files:
                missing.append(f"{text}（目录为空）")
                continue
            rows.append({"path": text, "type": "dir", "size": sum(one.stat().st_size for one in files),
                         "files": len(files)})
            continue
        if not absolute.is_file():
            missing.append(f"{text}（不存在）")
            continue
        size = absolute.stat().st_size
        if size <= 0:
            missing.append(f"{text}（空文件）")
            continue
        rows.append({"path": text, "type": "file", "size": size})
    if missing:
        raise NodeFailureError(f"交付产物未落地：{'；'.join(missing)}", fatal=True)
    return rows


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _render(facts: dict) -> str:
    """把事实渲染成交付文档里的一段（确定性输出，便于用例断言）。"""
    git = facts["git"]
    lines = ["## 交付证据（系统采集）", ""]
    if not git["initialized"]:
        lines.append("- 工作区未 git 化：这次运行没有提交记录可引用。")
    else:
        head = git["head"][:7] or "（无提交）"
        branch = git["branch"] or "（游离 HEAD）"
        lines.append(f"- 分支：`{branch}` ｜ HEAD：`{head}`")
        if git["dirty"]:
            lines.append("- 工作区有未提交改动（交付前请确认这是有意为之）。")
        commits = git["commits"]
        if commits:
            lines.append(f"- 最近提交（{len(commits)} 条）：")
            lines.extend(f"  - `{item['sha']}` {item['subject']}" for item in commits)
        else:
            lines.append("- 没有提交记录。")
    build = facts.get("build")
    if build:
        status = "成功" if build["ok"] else "失败"
        lines.append(f"- 构建：`{build['command']}` → {status}（退出码 {build['exit_code']}）")
        tail = (build.get("output_tail") or "").strip()
        if tail:
            lines.append("")
            lines.append("```text")
            lines.extend(tail.splitlines()[-10:])
            lines.append("```")
    rows = facts.get("artifacts") or []
    if rows:
        lines.append("- 产物：")
        for row in rows:
            suffix = f"，{row['files']} 个文件" if row["type"] == "dir" else ""
            lines.append(f"  - `{row['path']}`（{_human_size(row['size'])}{suffix}）")
    else:
        lines.append("- 产物：未声明（config.artifact_paths 为空）。")
    return "\n".join(lines)


async def collect(ctx: NodeContext) -> tuple[str, dict]:
    """采集交付事实，返回 ``(markdown 段, facts)``；构建/产物不达标直接失败。"""
    config = dict(ctx.config or {})
    workspace = workspace_dir(ctx.run_id)
    facts: dict = {"workspace": str(workspace), "git": _git_facts(workspace), "build": None}

    command = str(config.get("build_command") or "").strip()
    if command:
        from app.engine.roles.support import run_command  # 局部导入：避免 nodes ← roles 的导入环

        outcome = await run_command(
            ctx.run_id, command,
            timeout_s=int(config.get("build_timeout_s") or BUILD_TIMEOUT_S),
            cwd=str(config.get("build_cwd") or ""),
        )
        facts["build"] = {
            "command": command,
            "ok": bool(outcome.get("ok")),
            "exit_code": outcome.get("exit_code"),
            "output_tail": str(outcome.get("output") or "")[-2000:],
        }
        if not facts["build"]["ok"]:
            tail = facts["build"]["output_tail"].strip().splitlines()[-5:]
            raise NodeFailureError(
                f"交付构建失败（退出码 {facts['build']['exit_code']}）：{' | '.join(tail) or '无输出'}",
                fatal=True,
            )

    facts["artifacts"] = _artifact_rows(config, workspace)
    return _render(facts), facts


def manifest_body(facts: dict) -> str:
    """``delivery_manifest`` 工件正文：只写核对通过的产物，供 verify 侧再校验。"""
    rows = [
        {"type": row["type"], "path": row["path"]}
        for row in facts.get("artifacts") or []
    ]
    return json.dumps({"artifacts": rows}, ensure_ascii=False, indent=2)
