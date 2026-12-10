"""Agent 工具：读写文件 / 搜索 / git / 执行命令 / 声明完成（设计规格 §5.7）。

工具面分两级（S15 · 03 R1）：
- `AM_TOOLSET_V2=0`（默认）：保持原来的 5 个工具，行为逐字不变；
- `AM_TOOLSET_V2=1`：扩到 15 个，按 R0 只读 / R1 写工作区 / R2 执行 / R3 交付
  过滤 `schemas()`，权限靠 schema 不给，不靠提示词约束。

执行边界（R2）与进程树回收（R3）分别在 `toolkit/guard.py`、`toolkit/procs.py`，
各带一个灰度开关；关掉后退回旧路径判定与单 pid kill。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.toolkit import procs
from app.toolkit.guard import (
    MAX_COMMAND_BYTES,
    ToolError,
    check_command,
    check_command_write,
    check_verification_write,
    fail,
    resolve_in_workspace,
)
from app.toolkit.schemas import (
    LEGACY_TOOLS,
    TOOL_PERMISSIONS,
    TOOL_SCHEMAS,
    TOOL_SCHEMAS_V2,
)

MAX_OUTPUT = 8000
MAX_READ = 20000
IGNORED_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache"}
TEXT_SUFFIXES = frozenset({
    ".py", ".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg",
    ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".sql", ".sh", ".ps1",
})
DENY_CODES = frozenset({
    "E_ABS_PATH", "E_PATH_ESCAPE", "E_PROTECTED_PATH", "E_READONLY_MOUNT",
    "E_READONLY_NODE", "E_DENY_CMD", "E_TOOL_PERM", "E_GATE_REQUIRED",
    "E_POLICY_DENIED",
})


@dataclass
class ToolOutcome:
    output: str
    is_error: bool = False
    finished: bool = False
    code: str = ""


def _truncate(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    head = text[: int(limit * 0.7)]
    tail = text[-int(limit * 0.25):]
    return f"{head}\n…（输出过长已截断 {len(text) - limit} 字符）…\n{tail}"


def _safe_path(workspace: Path, rel: str) -> Path:
    """旧路径判定：只拒绝对路径与越界，不做保护清单（`AM_EXEC_GUARD=0` 时使用）。"""
    rel = (rel or ".").strip().replace("\\", "/")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        raise ToolError("只允许工作区内的相对路径")
    target = (workspace / rel).resolve()
    root = workspace.resolve()
    if target != root and root not in target.parents:
        raise ToolError("路径越界：只能访问工作区内的文件")
    return target


class Toolbox:
    def __init__(self, workspace: Path, *, allow_shell: bool = True, writable: bool = True,
                 allow_finish: bool = True, allow_git_commit: bool = False,
                 run_id: str = "", node_id: int | None = None,
                 v2: bool | None = None, guard: bool | None = None,
                 kill_tree: bool | None = None,
                 write_isolation: bool | None = None) -> None:
        self.workspace = workspace
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.allow_shell = allow_shell
        self.writable = writable
        self.allow_finish = allow_finish
        self.allow_git_commit = allow_git_commit
        self.run_id = run_id
        self.node_id = node_id
        # 三个开关在构造时读 settings，测试可以直接给构造参数，不必改全局单例。
        self.v2 = settings.toolset_v2 if v2 is None else v2
        self.exec_guard = settings.exec_guard if guard is None else guard
        self.kill_tree = settings.proc_kill_tree if kill_tree is None else kill_tree
        # 写隔离独立于路径守卫：守卫关掉也拦，因为它保护的是验收证据本身。
        self.write_isolation = (
            settings.write_isolation if write_isolation is None else write_isolation
        )

    def schemas(self) -> list[dict]:
        if not self.v2:
            return [s for s in TOOL_SCHEMAS if self.allow_shell or s["name"] != "run_command"]
        allowed: list[dict] = []
        for schema in TOOL_SCHEMAS_V2:
            name = schema["name"]
            level = TOOL_PERMISSIONS.get(name, "R0")
            if level == "R1" and not self.writable:
                continue
            if level == "R2" and not self.allow_shell:
                continue
            if name == "finish" and not self.allow_finish:
                continue
            if name == "git_commit" and not self.allow_git_commit:
                continue
            allowed.append(schema)
        return allowed

    async def execute(self, name: str, args: dict) -> ToolOutcome:
        try:
            return await self._dispatch(name, args or {})
        except ToolError as exc:
            await self._emit_denied(name, exc)
            return self._error(exc)
        except Exception as exc:  # 工具异常回传给模型，而不是炸掉循环
            return ToolOutcome(f"工具执行异常：{exc}", True, code="E_TOOL_INTERNAL")

    def _error(self, exc: ToolError) -> ToolOutcome:
        text = f"[{exc.code}] {exc}" if exc.code else str(exc)
        return ToolOutcome(text, True, code=exc.code)

    async def _dispatch(self, name: str, args: dict) -> ToolOutcome:
        self._check_tool(name)
        if name == "write_file":
            return self._write(args)
        if name == "read_file":
            return self._read(args)
        if name == "list_files":
            return self._list(args)
        if name == "search_text":
            return self._search(args)
        if name == "git_status":
            return self._git_status()
        if name == "git_diff":
            return self._git_diff(args)
        if name == "git_commit":
            return self._git_commit(args)
        if name == "read_artifact":
            return self._read_artifact(args)
        if name == "plan_read":
            return self._plan_read()
        if name == "apply_patch":
            return self._apply_patch(args)
        if name == "move_file":
            return self._move(args)
        if name == "delete_file":
            return self._delete(args)
        if name == "run_command":
            return await self._run(args)
        if name == "run_tests":
            return await self._run_tests(args)
        if name == "finish":
            return ToolOutcome(str(args.get("summary") or "完成"), False, True)
        raise fail("E_TOOL_UNKNOWN", f"未知工具：{name}")

    def _check_tool(self, name: str) -> None:
        if name not in TOOL_PERMISSIONS or (not self.v2 and name not in LEGACY_TOOLS):
            raise fail("E_TOOL_UNKNOWN", f"未知工具：{name}")
        level = TOOL_PERMISSIONS[name]
        if level == "R1" and not self.writable:
            raise fail("E_READONLY_NODE", f"该节点不可写工作区：{name}")
        if level == "R2" and not self.allow_shell:
            raise fail("E_TOOL_PERM", "该节点不允许执行命令")
        if name == "finish" and not self.allow_finish:
            raise fail("E_TOOL_PERM", "该节点不允许声明完成")
        if name == "git_commit" and not self.allow_git_commit:
            raise fail("E_GATE_REQUIRED", "git_commit 需要交付门放行")

    async def _emit_denied(self, name: str, exc: ToolError) -> None:
        if not self.run_id or exc.code not in DENY_CODES:
            return
        from app.engine.events import emit

        with contextlib.suppress(Exception):
            await emit(self.run_id, "tool_denied", self.node_id,
                       {"tool": name, "code": exc.code, "message": str(exc)[:300]})

    def _resolve(self, raw: object, *, write: bool = False) -> Path:
        """解析路径；``write`` 为真时额外过写隔离（读验收资产仍然允许）。"""
        isolate = write and self.write_isolation
        if self.exec_guard:
            return resolve_in_workspace(
                self.workspace, str(raw or ""), isolate_verification=isolate,
            )
        target = _safe_path(self.workspace, str(raw or ""))
        if isolate:
            check_verification_write(self._rel(target, self.workspace))
        return target

    def _target(self, raw: object, *, write: bool = False) -> Path:
        if not str(raw or "").strip():
            raise fail("E_BAD_ARGS", "path 不能为空")
        return self._resolve(raw, write=write)

    @staticmethod
    def _rel(path: Path, root: Path) -> str:
        with contextlib.suppress(ValueError):
            return path.resolve().relative_to(root.resolve()).as_posix()
        return path.name

    # ---------- 文件 ----------
    def _write(self, args: dict) -> ToolOutcome:
        path = self._target(args.get("path"), write=True)
        content = args.get("content")
        if not isinstance(content, str):
            raise fail("E_BAD_ARGS", "content 必须是字符串")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        rel = self._rel(path, self.workspace)
        return ToolOutcome(_truncate(f"已写入 {rel}（{len(content)} 字符）", 2000))

    def _read(self, args: dict) -> ToolOutcome:
        path = self._target(args.get("path"))
        if not path.exists() or path.is_dir():
            raise fail("E_NOT_FOUND", f"文件不存在：{args.get('path')}")
        text = path.read_text(encoding="utf-8", errors="replace")
        if self.v2:
            lines = text.splitlines()
            try:
                start = max(1, int(args.get("start") or 1))
                limit = min(2000, max(1, int(args.get("limit") or 400)))
            except (TypeError, ValueError):
                start, limit = 1, 400
            text = "\n".join(lines[start - 1:start - 1 + limit])
        return ToolOutcome(_truncate(text, MAX_READ))

    def _list(self, args: dict) -> ToolOutcome:
        root = self._resolve(args.get("path") or ".")
        if not root.exists():
            raise fail("E_NOT_FOUND", f"目录不存在：{args.get('path')}")
        depth: int | None = None
        if self.v2:
            try:
                depth = max(0, int(args.get("depth") if args.get("depth") is not None else 2))
            except (TypeError, ValueError):
                depth = 2
        lines: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
            dir_rel = Path(dirpath).resolve().relative_to(root.resolve())
            if depth is not None and len(dir_rel.parts) >= depth:
                dirnames[:] = []
            for filename in filenames:
                full = Path(dirpath) / filename
                if depth is not None and len(full.relative_to(root).parts) > depth:
                    continue
                rel = self._rel(full, self.workspace)
                lines.append(f"{rel}  ({full.stat().st_size} B)")
                if len(lines) >= 200:
                    lines.append("…（文件过多，已截断）")
                    return ToolOutcome("\n".join(lines))
        return ToolOutcome("\n".join(lines) or "（空目录）")

    def _search(self, args: dict) -> ToolOutcome:
        pattern = str(args.get("pattern") or "")
        if not pattern:
            raise fail("E_BAD_ARGS", "pattern 不能为空")
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            raise fail("E_BAD_REGEX", f"正则无效：{exc}") from exc
        glob = str(args.get("glob") or "**/*").replace("\\", "/")
        if glob.startswith("/") or ".." in Path(glob).parts:
            raise fail("E_PATH_ESCAPE", f"glob 不能越界：{glob}")
        try:
            max_hits = min(200, max(1, int(args.get("max_hits") or 50)))
        except (TypeError, ValueError):
            max_hits = 50
        hits: list[str] = []
        for path in sorted(self.workspace.glob(glob)):
            if not path.is_file() or any(p in IGNORED_DIRS for p in path.parts):
                continue
            if path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            try:
                if path.stat().st_size > 512_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = self._rel(path, self.workspace)
            for lineno, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    hits.append(f"{rel}:{lineno}: {line.strip()[:200]}")
                    if len(hits) >= max_hits:
                        return ToolOutcome("\n".join(hits))
        return ToolOutcome("\n".join(hits) or "（没有命中）")

    def _apply_patch(self, args: dict) -> ToolOutcome:
        path = self._target(args.get("path"), write=True)
        if not path.exists() or path.is_dir():
            raise fail("E_NOT_FOUND", f"文件不存在：{args.get('path')}")
        old, new = args.get("old"), args.get("new")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            raise fail("E_BAD_ARGS", "old/new 必须是非空字符串")
        text = path.read_text(encoding="utf-8", errors="replace")
        hits = text.count(old)
        if hits == 0:
            raise fail("E_PATCH_NO_MATCH", f"没有找到要替换的片段：{args.get('path')}")
        replace_all = bool(args.get("replace_all"))
        text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        path.write_text(text, encoding="utf-8")
        count = hits if replace_all else 1
        rel = self._rel(path, self.workspace)
        return ToolOutcome(_truncate(f"已替换 {rel}（{count} 处，匹配 {hits} 处）", 2000))

    def _move(self, args: dict) -> ToolOutcome:
        src = self._target(args.get("src"), write=True)
        dst = self._target(args.get("dst"), write=True)
        if not src.exists():
            raise fail("E_NOT_FOUND", f"源路径不存在：{args.get('src')}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return ToolOutcome(_truncate(
            f"已移动 {self._rel(src, self.workspace)} → {self._rel(dst, self.workspace)}", 500))

    def _delete(self, args: dict) -> ToolOutcome:
        path = self._target(args.get("path"), write=True)
        if not path.exists():
            raise fail("E_NOT_FOUND", f"文件不存在：{args.get('path')}")
        if path.is_dir():
            raise fail("E_BAD_ARGS", "delete_file 只删除文件，不删除目录")
        path.unlink()
        return ToolOutcome(_truncate(f"已删除 {self._rel(path, self.workspace)}", 500))

    # ---------- git ----------
    def _git_run(self, argv: list[str], timeout: int = 15) -> tuple[int, str]:
        if not (self.workspace / ".git").exists():
            raise fail("E_NO_GIT", "工作区不是 git 仓库")
        try:
            done = subprocess.run(
                ["git", *argv], cwd=str(self.workspace), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", timeout=timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise fail("E_NO_GIT", f"git 不可用：{exc}") from exc
        return done.returncode or 0, done.stdout or ""

    def _git_status(self) -> ToolOutcome:
        code, output = self._git_run(["status", "--porcelain"])
        if code != 0:
            raise fail("E_NO_GIT", output.strip() or "git status 失败")
        return ToolOutcome(_truncate(output.strip() or "（工作区干净）", 4000))

    def _git_diff(self, args: dict) -> ToolOutcome:
        argv = ["diff"]
        if args.get("staged"):
            argv.append("--cached")
        raw = str(args.get("path") or "").strip()
        if raw:
            target = self._resolve(raw)
            argv += ["--", self._rel(target, self.workspace)]
        code, output = self._git_run(argv)
        if code != 0:
            raise fail("E_NO_GIT", output.strip() or "git diff 失败")
        return ToolOutcome(_truncate(output or "（没有差异）", 8000))

    def _git_commit(self, args: dict) -> ToolOutcome:
        message = str(args.get("message") or "").strip()
        if not message:
            raise fail("E_BAD_ARGS", "message 不能为空")
        self._git_run(["add", "-A"], timeout=30)
        code, output = self._git_run(["commit", "-m", message], timeout=30)
        if code != 0:
            return ToolOutcome(_truncate(output or "git commit 失败", 4000), True)
        return ToolOutcome(_truncate(output or "已提交", 4000))

    # ---------- 只读上下文 ----------
    def _read_artifact(self, args: dict) -> ToolOutcome:
        from app.artifacts.store import ARTIFACT_KINDS, read_artifact

        kind = str(args.get("kind") or "")
        if kind not in ARTIFACT_KINDS:
            raise fail("E_BAD_ARGS", f"未知工件类型：{kind}")
        if not self.run_id:
            raise fail("E_ARTIFACT_MISSING", "当前工具未绑定运行")
        text = read_artifact(self.run_id, kind)
        if text is None:
            raise fail("E_ARTIFACT_MISSING", f"产物不存在：{kind}")
        return ToolOutcome(_truncate(text, MAX_READ))

    def _plan_read(self) -> ToolOutcome:
        if not self.run_id:
            raise fail("E_NO_RUN", "当前工具未绑定运行")
        from app.db.base import session_scope
        from app.db.models import Plan, PlanEdge, PlanNode, Run

        with session_scope() as session:
            run = session.get(Run, self.run_id)
            plan = session.get(Plan, run.plan_id) if run is not None and run.plan_id else None
            if plan is None:
                # 兼容旧数据：部分导入路径只写了 plans.run_id，没回填 runs.plan_id。
                plan = session.query(Plan).filter(Plan.run_id == self.run_id).first()
            if plan is None:
                raise fail("E_NO_PLAN", "本次运行没有关联计划")
            plan_id = plan.id
            nodes = session.query(PlanNode).filter(PlanNode.plan_id == plan_id).all()
            edges = session.query(PlanEdge).filter(PlanEdge.plan_id == plan_id).all()
            payload = {
                "plan_id": plan_id,
                "product_name": plan.product_name if plan is not None else "",
                "status": plan.status if plan is not None else "",
                "nodes": [
                    {"node_uid": n.node_uid, "name": n.name, "type_key": n.type_key,
                     "role_key": n.role_key, "description": n.description}
                    for n in sorted(nodes, key=lambda row: (row.order_index, row.node_uid))
                ],
                "edges": [
                    {"from": e.from_node, "to": e.to_node, "kind": e.kind,
                     "label": e.label, "condition": e.condition}
                    for e in sorted(edges, key=lambda row: (row.order_index, row.id))
                ],
            }
        body = json.dumps(payload, ensure_ascii=False, indent=1)
        return ToolOutcome(_truncate(body, 8000))

    # ---------- 执行 ----------
    async def _run(self, args: dict, *, command: str = "", cwd: Path | None = None,
                   default_timeout: int = 180) -> ToolOutcome:
        command = str(command or args.get("command") or "").strip()
        if not command:
            raise fail("E_BAD_ARGS", "command 不能为空")
        try:
            timeout = min(300, max(5, int(args.get("timeout_s") or default_timeout)))
        except (TypeError, ValueError):
            timeout = default_timeout
        if command.startswith("python "):
            command = f'"{sys.executable}" ' + command[len("python "):]
        if self.exec_guard:
            check_command(command)
        if self.write_isolation:
            check_command_write(command)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        limit = MAX_COMMAND_BYTES if self.exec_guard else None
        target_dir = cwd or self.workspace
        try:
            result = await procs.run_shell(
                command, cwd=target_dir, env=env, timeout_s=timeout,
                limit_bytes=limit, kill_tree_on_timeout=self.kill_tree,
            )
        except NotImplementedError:
            # Windows 的 SelectorEventLoop（uvicorn --reload 下常见）不支持子进程，
            # 退回线程里跑同步 subprocess，保证 VERIFY / 开发节点照样能执行命令。
            result = await asyncio.to_thread(
                procs.run_shell_sync, command, cwd=target_dir, env=env, timeout_s=timeout,
                limit_bytes=limit, kill_tree_on_timeout=self.kill_tree,
            )
        if result.tree_killed:
            await self._emit_tree_killed(command, timeout)
        if result.timed_out:
            return ToolOutcome(f"命令超时（>{timeout}s）：{command}", True, code="E_TIMEOUT")
        text = result.output.decode("utf-8", errors="replace")
        if result.truncated:
            text = f"{text}\n…（输出超过上限，已截断）…"
        code = result.exit_code
        body = _truncate(text) or "（无输出）"
        return ToolOutcome(f"[exit code: {code}]\n{body}", code != 0)

    async def _run_tests(self, args: dict) -> ToolOutcome:
        target = str(args.get("target") or "").strip()
        if target and (not re.fullmatch(r"[A-Za-z0-9_./\-]+", target) or ".." in target):
            raise fail("E_BAD_ARGS", "target 只能是测试文件名")
        cwd = self.workspace
        if (self.workspace / "backend" / "tests").is_dir():
            cwd = self.workspace / "backend"
        command = f'"{sys.executable}" -m pytest -q' + (f" {target}" if target else "")
        return await self._run(args, command=command, cwd=cwd, default_timeout=300)

    async def _emit_tree_killed(self, command: str, timeout: float) -> None:
        if not self.run_id:
            return
        from app.engine.events import emit

        with contextlib.suppress(Exception):
            await emit(self.run_id, "proc_tree_killed", self.node_id,
                       {"command": command[:200], "reason": "timeout", "timeout_s": timeout})
