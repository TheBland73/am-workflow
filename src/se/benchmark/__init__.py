"""Benchmark task library domain package (G-82..G-85, D-105 / D-106)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

import yaml

SCHEMA_VERSION = "1.0"
_TASK_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_ROOT = Path(__file__).resolve().parents[3]
_GIT_ID = ("-c", "user.name=se", "-c", "user.email=se@invalid", "-c", "commit.gpgsign=false")
_DEF = {"init_git": True, "base_branch": "main", "timeout_s": 60.0, "expected_exit_code": 0}
_STR_KEYS = ("id", "version", "title", "idea", "license", "domain")
_CONTAM = frozenset({"none", "low", "medium", "high", "unknown", "contaminated"})
_AVAIL = frozenset({"active", "unavailable", "contaminated", "deprecated"})
_DIFF = frozenset({"easy", "medium", "hard"})
_DEPS = frozenset({"offline", "preinstalled", "restricted"})
_SK = frozenset({"internal", "external"})
_RK = frozenset({"directory", "inline", "empty", "external"})
_P_OPT = {"deploy_cmd": "ocmd", "assets_dir": "op", "timeout_s": "pos", "expected_exit_code": "int"}
_R_OPT = {"path": "op", "files": "fm", "init_git": "b", "base_branch": "s"}
_TOP: dict[str, Any] = {
    **dict.fromkeys(_STR_KEYS, "s"),
    "schema_version": frozenset({SCHEMA_VERSION}),
    "availability": _AVAIL,
    "difficulty": _DIFF,
    "tags": "nl",
}
_RULES: dict[str, tuple[dict[str, Any], dict[str, str]]] = {
    "source": ({"kind": _SK, "origin": "s", "verified": "b"}, {"url": "os", "revision": "os"}),
    "contamination_risk": ({"level": _CONTAM, "reason": "s"}, {"checked_at": "os"}),
    "environment": ({}, {"python": "os", "os": "l", "tools": "l", "packages": "l"}),
    "network": ({"allow_network": "b", "dependency_policy": _DEPS}, {"notes": "os"}),
    "initial_repo": ({"kind": _RK}, _R_OPT),
    "probe": ({"probe_cmd": "cmd"}, _P_OPT),
}
_REQ = set(_RULES) | set(_TOP)


@dataclasses.dataclass(frozen=True, slots=True)
class BenchmarkTask:
    schema_version: str
    id: str
    version: str
    title: str
    idea: str
    source: Mapping[str, Any]
    license: str
    contamination_risk: Mapping[str, Any]
    availability: str
    status_reason: str | None
    initial_repo: Mapping[str, Any]
    environment: Mapping[str, Any]
    network: Mapping[str, Any]
    probe: Mapping[str, Any]
    difficulty: str
    domain: str
    tags: tuple[str, ...]
    adapter: str = "internal"
    metadata: Mapping[str, Any] = dataclasses.field(default_factory=dict)
    task_dir: Path | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class PreparedTask:
    task_id: str
    version: str
    workspace_dir: Path
    source_snapshot_hash: str
    git_initialized: bool
    initial_commit: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class ScoreResult:
    task_id: str
    version: str
    passed: bool
    exit_code: int
    score: float
    duration_s: float
    stdout: str
    stderr: str
    source_snapshot_hash: str
    workspace_dir: Path


def default_library_root() -> Path:
    """Return the default internal benchmark task library directory."""
    return _ROOT / "benchmarks" / "internal"


def _err(tid: str, msg: str) -> ValueError:
    return ValueError(f"基准任务 {tid!r}：{msg}")


def _map(tid: str, lbl: str, raw: Any, req: set[str], opt: set[str]) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise _err(tid, f"{lbl} 必须是映射")
    keys = set(raw)
    if miss := sorted(req - keys):
        raise _err(tid, f"{lbl} 缺少 {', '.join(miss)}")
    if extra := sorted(keys - (req | opt)):
        raise _err(tid, f"{lbl} 含未知字段 {', '.join(extra)}")
    return raw


def _rel(tid: str, lbl: str, raw: Any, td: Path | None = None) -> str:
    text = str(_val(tid, lbl, raw, "s")).replace("\\", "/")
    p, segs = Path(text), text.split("/")
    bad = p.is_absolute() or bool(p.drive) or ":" in segs[0]
    if bad or any(s in ("", ".", "..", ".git") for s in segs):
        raise _err(tid, f"{lbl} 非法路径 {raw!r}")
    if td is not None and not (td / text).is_dir():
        raise _err(tid, f"{lbl} 目录不存在 {td / text}")
    return text


def _val(tid: str, lbl: str, v: Any, spec: Any, td: Path | None = None) -> Any:
    if spec in ("os", "ocmd", "op"):
        return None if v is None else _val(tid, lbl, v, spec[1:], td)
    if spec == "p":
        return _rel(tid, lbl, v, td)
    if spec == "cmd":
        return _val(tid, lbl, v, "s" if isinstance(v, str) else "nl")
    if spec in ("b", "int"):
        if type(v) is not (bool if spec == "b" else int):
            raise _err(tid, f"{lbl} 类型错误 {v!r}")
        return v
    if spec == "pos":
        if type(v) not in (int, float) or not math.isfinite(float(v)) or float(v) <= 0:
            raise _err(tid, f"{lbl} 必须是正有限数")
        return float(v)
    if spec == "fm":
        if not isinstance(v, Mapping) or any(not isinstance(val, str) for val in v.values()):
            raise _err(tid, f"{lbl} 必须是字符串映射")
        return MappingProxyType({_rel(tid, lbl, k): val for k, val in v.items()})
    if spec in ("l", "nl"):
        if not isinstance(v, (list, tuple)):
            raise _err(tid, f"{lbl} 必须是数组")
        out = tuple(_val(tid, f"{lbl}[]", i, "s") for i in v)
        if spec == "nl" and not out:
            raise _err(tid, f"{lbl} 不能为空")
        return out
    if not isinstance(v, str) or not v.strip() or (isinstance(spec, frozenset) and v not in spec):
        raise _err(tid, f"{lbl} 非法值 {v!r}")
    return v


def validate_task_data(data: Mapping[str, Any], *, task_dir: Path | None = None) -> BenchmarkTask:
    """Validate raw task mapping into a frozen :class:`BenchmarkTask`."""
    if not isinstance(data, Mapping):
        raise ValueError("基准任务定义顶层必须是映射")
    hint = str(data.get("id") or "<unknown>")
    _map(hint, "task", data, _REQ, {"status_reason", "adapter", "metadata"})
    tid = _val(hint, "id", data["id"], "s")
    if _TASK_ID_RE.fullmatch(tid) is None or (task_dir is not None and tid != task_dir.name):
        raise _err(tid, "id 非法或与目录名不一致")
    kw: dict[str, Any] = {k: _val(tid, k, data[k], sp) for k, sp in _TOP.items()}
    for name, (req, opt) in _RULES.items():
        m = _map(tid, name, data[name], set(req), set(opt))
        sec = {k: _val(tid, f"{name}.{k}", m[k], sp, task_dir) for k, sp in req.items()}
        for k, sp in opt.items():
            dflt = () if sp == "l" else ({} if sp == "fm" else _DEF.get(k))
            sec[k] = _val(tid, f"{name}.{k}", m.get(k, dflt), sp, task_dir)
        kw[name] = MappingProxyType(sec)
    repo, src, risk = kw["initial_repo"], kw["source"], kw["contamination_risk"]
    rk, rl, avail = repo["kind"], risk["level"], kw["availability"]
    if (rk == "directory") == (repo["path"] is None) or (rk != "inline" and repo["files"]):
        raise _err(tid, f"initial_repo.kind={rk} 与 path/files 冲突")
    if not src["verified"] and rl == "none":
        raise _err(tid, "source.verified=false 时 contamination_risk.level 不得为 none")
    reason = _val(tid, "status_reason", data.get("status_reason"), "os")
    bad = avail == "contaminated" and rl != "contaminated"
    if (
        (avail != "active" and reason is None)
        or bad
        or (avail == "active" and rl == "contaminated")
    ):
        raise _err(tid, f"availability={avail} 状态说明或污染标记不一致")
    meta = data.get("metadata", {})
    if not isinstance(meta, Mapping):
        raise _err(tid, "metadata 必须是映射")
    kw.update(status_reason=reason, metadata=MappingProxyType(dict(meta)))
    kw["adapter"] = _val(tid, "adapter", data.get("adapter", "internal"), "s")
    kw["task_dir"] = task_dir.resolve() if task_dir else None
    return BenchmarkTask(**kw)


def load_task(path: str | Path) -> BenchmarkTask:
    """Load and validate one task from its directory or ``task.yaml`` file."""
    tf = Path(path) / "task.yaml" if Path(path).is_dir() else Path(path)
    if not tf.is_file():
        raise FileNotFoundError(f"基准任务文件不存在：{tf}")
    try:
        raw = yaml.safe_load(tf.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValueError(f"基准任务 YAML 解析失败 {tf}：{exc}") from exc
    return validate_task_data(raw, task_dir=tf.parent)


def load_task_library(
    root: str | Path | None = None, *, include_inactive: bool = False
) -> dict[str, BenchmarkTask]:
    """Scan a benchmark library directory and return validated tasks by id."""
    rp = Path(root) if root is not None else default_library_root()
    if not rp.is_dir():
        raise FileNotFoundError(f"基准任务库目录不存在：{rp}")
    tasks = [load_task(p) for p in sorted(rp.iterdir(), key=lambda x: x.name) if p.is_dir()]
    return {t.id: t for t in tasks if include_inactive or t.availability == "active"}


def snapshot_task(task: BenchmarkTask) -> dict[str, Any]:
    """Return a versioned, canonical snapshot with deterministic ``content_hash``."""

    def _plain(v: Any) -> Any:
        if isinstance(v, Mapping):
            return {k: _plain(x) for k, x in v.items()}
        return [_plain(x) for x in v] if isinstance(v, tuple) else v

    def _tree(b: Path) -> dict[str, str]:
        fs = (p for p in sorted(b.rglob("*")) if p.is_file() and "__pycache__" not in p.parts)
        return {p.relative_to(b).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in fs}

    flds = [f.name for f in dataclasses.fields(task) if f.name != "task_dir"]
    spec = {k: _plain(getattr(task, k)) for k in flds}
    assets: dict[str, dict[str, str]] = {}
    td, repo, pr = task.task_dir, task.initial_repo, task.probe
    if td and repo["path"]:
        assets["initial_repo"] = _tree(td / repo["path"])
    elif repo["files"]:
        items = sorted(repo["files"].items())
        assets["initial_repo"] = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in items}
    if td and pr["assets_dir"]:
        assets["probe_assets"] = _tree(td / pr["assets_dir"])
    blob = json.dumps({"spec": spec, "assets": assets}, sort_keys=True, ensure_ascii=False)
    keys = "schema_version id version adapter availability license source contamination_risk network difficulty domain tags".split()
    return {**{k: spec[k] for k in keys}, "content_hash": hashlib.sha256(blob.encode()).hexdigest()}


def _guard(task: BenchmarkTask, target: Path, label: str, allow: bool) -> None:
    if task.availability != "active" and not allow:
        raise _err(task.id, f"不可执行（{task.availability}）：{task.status_reason}")
    src = task.task_dir
    if src is not None and (target == src or src in target.parents or target in src.parents):
        raise ValueError(f"{label} 不得位于或包含任务源目录 {src}")


def _copy_tree(src: Path, dest: Path) -> None:
    root = src.resolve()
    for p in src.rglob("*"):
        if p.is_symlink() and not p.resolve().is_relative_to(root):
            raise ValueError(f"任务目录包含越界符号链接：{p}")
    ign = shutil.ignore_patterns("__pycache__", "*.py[co]", ".git")
    shutil.copytree(src, dest, ignore=ign, dirs_exist_ok=True)


def _run(argv: list[str], cwd: Path, **kw: Any) -> tuple[int, str, str]:
    try:
        p = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw
        )
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout
        out = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
        return 124, out, f"probe timed out after {kw.get('timeout')}s"


def prepare_task(
    task: BenchmarkTask,
    dest_dir: str | Path,
    *,
    allow_inactive: bool = False,
    overwrite: bool = False,
) -> PreparedTask:
    """Initialize a clean isolated workspace from *task* without mutating task source."""
    dest = Path(dest_dir).resolve()
    _guard(task, dest, "目标工作区", allow_inactive)
    if dest.exists() and any(dest.iterdir()):
        if not overwrite:
            raise FileExistsError(f"目标工作区非空：{dest}")

        def _on_err(_fn: Any, p: str, _e: Any) -> None:
            os.chmod(p, stat.S_IWRITE)
            (os.rmdir if os.path.isdir(p) else os.unlink)(p)

        shutil.rmtree(dest, onexc=_on_err)
    dest.mkdir(parents=True, exist_ok=True)
    repo = task.initial_repo
    if repo["kind"] == "directory":
        assert task.task_dir is not None and repo["path"] is not None
        _copy_tree(task.task_dir / repo["path"], dest)
    elif repo["kind"] == "inline":
        for rel, content in repo["files"].items():
            (out := dest / rel).parent.mkdir(parents=True, exist_ok=True)
            out.write_text(content, encoding="utf-8", newline="\n")
    elif repo["kind"] == "external":
        raise _err(task.id, "external 类型初始仓库必须由适配器初始化")
    commit: str | None = None
    if repo["init_git"]:
        b, m = repo["base_branch"], f"init {task.id}"
        _run(["git", "init", "-b", b], dest, check=True)
        _run(["git", "add", "-A"], dest, check=True)
        _run(["git", *_GIT_ID, "commit", "--allow-empty", "--no-verify", "-m", m], dest, check=True)
        commit = _run(["git", "rev-parse", "HEAD"], dest, check=True)[1].strip()
    h = snapshot_task(task)["content_hash"]
    return PreparedTask(task.id, task.version, dest, h, repo["init_git"], commit)


def score_task(
    task: BenchmarkTask, workspace_dir: str | Path, *, allow_inactive: bool = False
) -> ScoreResult:
    """Execute the task probe inside *workspace_dir* and verify source immutability."""
    ws = Path(workspace_dir).resolve()
    _guard(task, ws, "待评分工作区", allow_inactive)
    if not ws.is_dir():
        raise FileNotFoundError(f"待评分工作区不存在：{ws}")
    before = snapshot_task(task)["content_hash"]
    t0, outs, errs, code, probe = time.monotonic(), [], [], 0, task.probe
    win = sys.platform == "win32"
    with tempfile.TemporaryDirectory(prefix="se-bench-probe-") as raw_stage:
        stage = Path(raw_stage)
        if task.task_dir is not None and probe["assets_dir"] is not None:
            _copy_tree(task.task_dir / probe["assets_dir"], stage)
        mapping = {"python": sys.executable, "workspace": str(ws), "probe_dir": str(stage)}
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
        for k, v in (("TASK_ID", task.id), ("WORKSPACE", str(ws)), ("PROBE_DIR", str(stage))):
            env[f"SE_BENCHMARK_{k}"] = v
        for c in (x for x in (probe["deploy_cmd"], probe["probe_cmd"]) if x is not None):
            toks = shlex.split(c, posix=not win) if isinstance(c, str) else list(c)
            if win and isinstance(c, str):
                toks = [t[1:-1] if len(t) > 1 and t[0] == t[-1] in ("'", '"') else t for t in toks]
            for k, v in mapping.items():
                toks = [t.replace("{" + k + "}", v) for t in toks]
            code, out, err = _run(toks, ws, env=env, timeout=probe["timeout_s"])
            outs.append(out)
            errs.append(err)
            if code != probe["expected_exit_code"]:
                break
    after = snapshot_task(task)["content_hash"]
    if after != before:
        raise RuntimeError(f"基准任务源在评分过程中被修改：{task.id!r}")
    passed, dur = code == probe["expected_exit_code"], round(time.monotonic() - t0, 4)
    a = (task.id, task.version, passed, code, float(passed), dur)
    return ScoreResult(*a, "".join(outs), "".join(errs), after, ws)


@runtime_checkable
class BenchmarkAdapter(Protocol):
    """Port for plugging in internal or external benchmark suites (G-84)."""

    name: str

    def list_tasks(self, *, include_inactive: bool = False) -> tuple[BenchmarkTask, ...]: ...
    def load_task(self, task_id: str) -> BenchmarkTask: ...
    def prepare_workspace(self, task: BenchmarkTask, p: str | Path, **kw: bool) -> PreparedTask: ...
    def score(self, task: BenchmarkTask, workspace_dir: str | Path, **kw: bool) -> ScoreResult: ...


class InternalBenchmarkAdapter:
    """Default adapter backed by ``benchmarks/internal/``."""

    name = "internal"

    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root) if root is not None else default_library_root()

    def list_tasks(self, *, include_inactive: bool = False) -> tuple[BenchmarkTask, ...]:
        return tuple(load_task_library(self._root, include_inactive=include_inactive).values())

    def load_task(self, task_id: str) -> BenchmarkTask:
        if _TASK_ID_RE.fullmatch(task_id) is None:
            raise _err(task_id, "非法基准任务 id")
        return load_task(self._root / task_id)

    def prepare_workspace(self, task: BenchmarkTask, p: str | Path, **kw: bool) -> PreparedTask:
        return prepare_task(task, p, **kw)

    def score(self, task: BenchmarkTask, workspace_dir: str | Path, **kw: bool) -> ScoreResult:
        return score_task(task, workspace_dir, **kw)


class AdapterRegistry:
    """Name-keyed registry of benchmark adapters without hardcoded suite names."""

    def __init__(self) -> None:
        self._adapters: dict[str, BenchmarkAdapter] = {}

    def register(self, adapter: BenchmarkAdapter, *, replace: bool = False) -> None:
        if not (name := adapter.name.strip()):
            raise ValueError("适配器名称不能为空")
        if name in self._adapters and not replace:
            raise ValueError(f"基准适配器已注册：{name!r}")
        self._adapters[name] = adapter

    def get(self, name: str) -> BenchmarkAdapter:
        if (adapter := self._adapters.get(name)) is None:
            raise KeyError(f"未注册基准适配器：{name!r}")
        return adapter

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))


def default_registry(internal_root: str | Path | None = None) -> AdapterRegistry:
    """Create a registry containing only the built-in internal adapter."""
    reg = AdapterRegistry()
    reg.register(InternalBenchmarkAdapter(internal_root))
    return reg


__all__ = [
    "AdapterRegistry",
    "BenchmarkAdapter",
    "BenchmarkTask",
    "InternalBenchmarkAdapter",
    "PreparedTask",
    "SCHEMA_VERSION",
    "ScoreResult",
    "default_library_root",
    "default_registry",
    "load_task",
    "load_task_library",
    "prepare_task",
    "score_task",
    "snapshot_task",
    "validate_task_data",
]
