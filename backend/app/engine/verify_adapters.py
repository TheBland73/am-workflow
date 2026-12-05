"""验证适配器：按工作区内容探测项目类型，给出默认测试命令，并校验交付物声明。

这一层只回答两个问题，而且都必须是**纯函数**（同一个工作区永远给同一个答案）：

- ``detect(workspace)``：命中了哪个项目标记（返回命中依据，给 summary 审计用）；
- ``command(workspace)``：该项目类型该跑哪条测试命令。

``runners/verify.py`` 只调用本模块的注册表，不写死任何项目规则；新增语言支持只需
``register_adapter`` 一个适配器，不用改执行器。

探测优先级是**固定的注册顺序**：命中第一条即止，绝不「先跑一个失败再换下一个」。
``fallback`` 适配器永远命中，所以遍历时被强制排在最后，否则先注册的适配器会把它后面
新注册的适配器全部遮蔽。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

#: 兜底适配器的名字。它永远命中，必须最后尝试，因此单独标记而不是靠插入位置。
FALLBACK_NAME = "fallback"

#: 兜底命令：与改造前 VERIFY 的默认文案保持一致。
FALLBACK_COMMAND = 'python -m unittest discover -s . -p "test_*.py"'

#: 产物声明允许的类型：zip/bin/apk 是文件，dir 是目录。
ARTIFACT_FILE_TYPES = frozenset({"zip", "bin", "apk"})
ARTIFACT_TYPES = ARTIFACT_FILE_TYPES | {"dir"}


class AdapterLike(Protocol):
    """适配器的最小协议：能认项目、能给出命令。"""

    def detect(self, workspace: Path) -> str | None: ...

    def command(self, workspace: Path) -> str: ...


@dataclass(frozen=True)
class VerifyAdapter:
    """一对「怎么认、跑什么」的纯函数；``description`` 只给快照/文档用。"""

    name: str
    description: str
    detect: Callable[[Path], str | None]
    command: Callable[[Path], str]


# ---------------- 内置适配器 ----------------

def _read_package_json(workspace: Path) -> dict[str, Any] | None:
    """读 package.json；不存在、不是对象或坏 JSON 都返回 None。"""
    path = workspace / "package.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _package_test_script(workspace: Path) -> str:
    """package.json 里 ``scripts.test`` 的内容；没有就是空串（含坏 JSON 的情况）。"""
    data = _read_package_json(workspace) or {}
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        script = scripts.get("test")
        if isinstance(script, str):
            return script.strip()
    return ""


def _detect_node(workspace: Path) -> str | None:
    if not (workspace / "package.json").is_file():
        return None
    if _package_test_script(workspace):
        return "package.json:scripts.test"
    if _read_package_json(workspace) is None:
        return "package.json（无法解析 scripts，按无 test 脚本处理）"
    return "package.json（未声明 scripts.test）"


def _command_node(workspace: Path) -> str:
    if _package_test_script(workspace):
        return "npm test --silent"
    return "npm run test"


def _detect_go(workspace: Path) -> str | None:
    return "go.mod" if (workspace / "go.mod").is_file() else None


def _command_go(workspace: Path) -> str:
    return "go test ./..."


def _detect_java(workspace: Path) -> str | None:
    if (workspace / "pom.xml").is_file():
        return "pom.xml"
    for name in ("build.gradle", "build.gradle.kts"):
        if (workspace / name).is_file():
            return name
    return None


def _command_java(workspace: Path) -> str:
    return "mvn -q test" if (workspace / "pom.xml").is_file() else "./gradlew test"


def _detect_python(workspace: Path) -> str | None:
    for name in ("pyproject.toml", "setup.py", "pytest.ini"):
        if (workspace / name).is_file():
            return name
    return "tests/" if (workspace / "tests").is_dir() else None


def _command_python(workspace: Path) -> str:
    return "python -m pytest -q"


def _detect_fallback(workspace: Path) -> str | None:
    """兜底永远命中：走到这里说明没有任何语言标记。"""
    return "未发现已知项目标记"


def _command_fallback(workspace: Path) -> str:
    return FALLBACK_COMMAND


_BUILTINS: tuple[VerifyAdapter, ...] = (
    VerifyAdapter("node", "package.json（npm / Node.js）", _detect_node, _command_node),
    VerifyAdapter("go", "go.mod（Go modules）", _detect_go, _command_go),
    VerifyAdapter("java", "pom.xml 或 build.gradle(.kts)（Maven / Gradle）", _detect_java, _command_java),
    VerifyAdapter("python", "pyproject.toml / setup.py / pytest.ini / tests 目录（Python）",
                  _detect_python, _command_python),
    VerifyAdapter(FALLBACK_NAME, "兜底：未发现已知项目标记", _detect_fallback, _command_fallback),
)


# ---------------- 注册表 ----------------

VERIFY_ADAPTERS: dict[str, AdapterLike] = {}


def register_adapter(name: str, adapter: Any) -> Any:
    """注册适配器并返回它本身。

    重名语义：**同一个对象**重复注册是幂等的（导入期重复执行不会炸）；不同对象同名
    直接 ``ValueError``——静默覆盖会让「到底注册了什么」变成不可审计的状态。
    """
    key = str(name or "").strip()
    if not key:
        raise ValueError("验证适配器名不能为空")
    for method in ("detect", "command"):
        if not callable(getattr(adapter, method, None)):
            raise TypeError(f"验证适配器 {key} 缺少可调用的 {method}()")
    existing = VERIFY_ADAPTERS.get(key)
    if existing is not None and existing is not adapter:
        raise ValueError(f"验证适配器重名：{key}")
    VERIFY_ADAPTERS[key] = adapter
    return adapter


for _builtin in _BUILTINS:
    register_adapter(_builtin.name, _builtin)


def detect_adapter(workspace: Path) -> tuple[str, str] | None:
    """按固定优先级探测，返回 ``(适配器名, 命中依据)``；一个都没命中返回 None。"""
    root = Path(workspace)
    ordered = [(name, adapter) for name, adapter in VERIFY_ADAPTERS.items() if name != FALLBACK_NAME]
    fallback = VERIFY_ADAPTERS.get(FALLBACK_NAME)
    if fallback is not None:
        ordered.append((FALLBACK_NAME, fallback))
    for name, adapter in ordered:
        reason = adapter.detect(root)
        if reason:
            return name, str(reason)
    return None


def command_for(name: str, workspace: Path) -> str:
    """取指定适配器在该工作区应执行的命令；未注册或产出空命令都直接报错。"""
    key = str(name or "").strip()
    adapter = VERIFY_ADAPTERS.get(key)
    if adapter is None:
        raise KeyError(f"未注册的验证适配器：{key or '（空）'}")
    command = str(adapter.command(Path(workspace)) or "").strip()
    if not command:
        raise ValueError(f"验证适配器 {key} 没有给出命令")
    return command


def snapshot() -> dict:
    """只读快照（顺序 + 元信息）。返回全新对象，改它不影响注册表。"""
    return {
        "order": list(VERIFY_ADAPTERS),
        "adapters": {
            name: {"name": name, "description": str(getattr(adapter, "description", "") or "")}
            for name, adapter in VERIFY_ADAPTERS.items()
        },
    }


# ---------------- 产物声明校验 ----------------

def artifact_check(declarations: list[dict]) -> dict:
    """校验交付物声明：文件 size>0、目录至少一个文件、声明的 ``entry`` 必须存在。

    纯校验，不认工作区：调用方负责把相对路径解析好再传进来。``type=dir`` 的 ``entry``
    相对声明目录解析（目录就是归档根）；其它类型的 ``entry`` 按传入路径原样判断，调用方
    应传绝对路径（``runners/verify.py`` 会按工作区补全）。

    空声明一律 ``ok=False``：清单存在却一项产物都没有，正是这套门禁要拦的静默通过。
    """
    checked: list[dict] = []
    missing: list[str] = []
    total = len(declarations or [])
    for index, raw in enumerate(declarations or []):
        if not isinstance(raw, dict):
            missing.append(f"#{index}（声明必须是对象，收到 {type(raw).__name__}）")
            continue
        path_text = str(raw.get("path") or "").strip()
        label = path_text or f"#{index}"
        if not path_text:
            missing.append(f"{label}（缺少 path）")
            continue
        kind = str(raw.get("type") or "").strip().lower()
        if kind not in ARTIFACT_TYPES:
            missing.append(f"{label}（未知产物类型：{kind or '（空）'}）")
            continue
        entry = str(raw.get("entry") or "").strip()
        path = Path(path_text)
        if kind == "dir":
            if not path.is_dir():
                missing.append(f"{label}（目录不存在）")
                continue
            files = [item for item in path.rglob("*") if item.is_file()]
            if not files:
                missing.append(f"{label}（目录为空）")
                continue
            if entry and not (path / entry).is_file():
                missing.append(f"{label}（缺少入口：{entry}）")
                continue
            record: dict[str, Any] = {"path": str(path), "type": kind, "files": len(files)}
            if entry:
                record["entry"] = entry
            checked.append(record)
            continue
        if not path.is_file():
            missing.append(f"{label}（文件不存在）")
            continue
        try:
            size = path.stat().st_size
        except OSError as exc:
            missing.append(f"{label}（无法读取大小：{exc}）")
            continue
        if size <= 0:
            missing.append(f"{label}（文件为空：0 字节）")
            continue
        if entry and not Path(entry).is_file():
            missing.append(f"{label}（缺少入口：{entry}）")
            continue
        record = {"path": str(path), "type": kind, "size": size}
        if entry:
            record["entry"] = entry
        checked.append(record)
    if total == 0:
        return {
            "ok": False,
            "checked": [],
            "missing": ["（声明为空）"],
            "summary": "产物声明为空：没有任何可校验的产物",
        }
    if missing:
        summary = f"产物声明未落地：{len(missing)} 项缺失（共 {total} 项）：" + "；".join(missing)
        return {"ok": False, "checked": checked, "missing": missing, "summary": summary}
    return {
        "ok": True,
        "checked": checked,
        "missing": [],
        "summary": f"产物校验通过：{len(checked)} 项",
    }
