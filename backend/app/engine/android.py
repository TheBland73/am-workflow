"""Android 构建节点：``build_android`` 模式的实现。

契约（P2-2）：``verify.command`` 节点带 ``{"mode": "build_android", "platform": "android"}`` 时，
``runners/verify.py`` 会把 ``ctx`` 交给 :func:`run_build`。三条硬边界：

1. **环境缺失不算失败**：没有 JDK / Android SDK / gradlew 时返回 ``skipped=True`` 并点名缺哪个
   组件，既不抛错，也不假装构建成功（本机没装 Android 工具链是常态，必须被下游看见）。
2. **命令失败不算跳过**：工具链齐全还构建失败就 ``NodeFailureError(fatal=True)``，并带出输出尾部
   1500 字——「命令没跑通」和「环境里没这个命令」是两件事，不能混。
3. **产物要自证**：``app-debug.apk`` 必须存在且非空；manifest 校验优先 ``aapt``、其次
   ``apkanalyzer``，两个工具都缺时把 ``verified=False`` 显式写进工件与 summary，不留静默降级。

循环导入注意：``app.engine.runners.__init__`` 会 import ``verify``，而 ``verify``（改造后）会
import 本模块。所以这里**不能**在模块顶层 import ``app.engine.runners``：``NodeContext`` 只做
类型注解（``TYPE_CHECKING``），``NodeFailureError`` 在真正要抛错时再延迟导入。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.artifacts.store import workspace_dir, write_json_artifact

if TYPE_CHECKING:
    from app.engine.runners.base import NodeContext

#: APK 相对 ``<workspace>/android`` 的位置（Gradle 默认 debug 输出路径）。
APK_REL = Path("app/build/outputs/apk/debug/app-debug.apk")
#: 构建命令默认超时；``config["timeout_s"]`` 可覆盖。
DEFAULT_TIMEOUT_S = 900
#: 失败信息里保留的输出尾部长度（字符）。
OUTPUT_TAIL_CHARS = 1500
#: 没有 aapt/apkanalyzer 时的固定说明，必须同时出现在 summary 与工件里。
MANIFEST_TOOL_MISSING = "未找到 aapt/apkanalyzer，未校验 manifest"


def platform_gate(config: dict | None) -> str | None:
    """检查节点是否声明了 android 平台。

    返回 ``None`` 表示可以继续构建；返回字符串表示跳过原因。
    """
    platform = str((config or {}).get("platform") or "").strip().lower()
    if platform == "android":
        return None
    return "platform 未声明 android"


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _sdk_root() -> str:
    """Android SDK 根目录：新旧两个变量名都认，``ANDROID_SDK_ROOT`` 优先。"""
    return _env("ANDROID_SDK_ROOT") or _env("ANDROID_HOME")


def _gradlew_path(android_dir: Path) -> Path | None:
    """``android/`` 下的 gradle 包装器；Windows 优先 ``gradlew.bat``。"""
    names = (
        ("gradlew.bat", "gradlew.cmd", "gradlew")
        if os.name == "nt"
        else ("gradlew", "gradlew.bat")
    )
    for name in names:
        candidate = android_dir / name
        if candidate.is_file():
            return candidate
    return None


def _has_capacitor_config(workspace: Path) -> bool:
    return any(path.is_file() for path in workspace.glob("capacitor.config.*"))


def detect_toolchain(workspace: Path) -> dict:
    """探测构建 Android 所需的组件。

    返回 ``{"ok": bool, "missing": [...]}``，``missing`` 里是给人看、能直接照着装的组件名。
    ``npx`` 只在工作区存在 ``capacitor.config.*`` 时才算必需：没有 Capacitor 配置时
    ``npx cap sync android`` 本来就不该跑，把它当硬缺失会把能构建的环境误判成跳过。
    """
    workspace = Path(workspace)
    android_dir = workspace / "android"
    has_capacitor = _has_capacitor_config(workspace)
    missing: list[str] = []
    if not _env("JAVA_HOME"):
        missing.append("JAVA_HOME")
    if not _sdk_root():
        missing.append("ANDROID_SDK_ROOT")
    gradlew: Path | None = None
    if not android_dir.is_dir():
        missing.append("android/")
    else:
        gradlew = _gradlew_path(android_dir)
        if gradlew is None:
            missing.append("gradlew")
    npx = shutil.which("npx") or ""
    if has_capacitor and not npx:
        missing.append("npx")
    return {
        "ok": not missing,
        "missing": missing,
        "android_dir": str(android_dir),
        "gradlew": str(gradlew) if gradlew else "",
        "npx": npx,
        "has_capacitor": has_capacitor,
        "sdk_root": _sdk_root(),
    }


@dataclass(slots=True)
class RunOutcome:
    """一次外部命令的结果。

    ``missing`` 非空表示「命令本身在当前环境找不到」（FileNotFoundError / OSError），
    与「命令跑了但退出码非 0」严格区分：前者是环境缺失，后者是构建失败。
    """

    ok: bool
    output: str = ""
    missing: str = ""
    timed_out: bool = False


def _decode(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


def _tail(text: str, limit: int = OUTPUT_TAIL_CHARS) -> str:
    return (text or "").strip()[-limit:]


def _run(cmd: list[str], cwd: Path, timeout_s: int) -> RunOutcome:
    """执行外部命令；不吞异常、不把「找不到命令」当成功。"""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        return RunOutcome(False, f"可执行文件不存在：{cmd[0]}（{exc}）", missing=str(cmd[0]))
    except subprocess.TimeoutExpired as exc:
        output = (_decode(exc.stdout) + _decode(exc.stderr)).strip()
        detail = f"{output}\n（命令超时：{timeout_s}s）".strip()
        return RunOutcome(False, detail, timed_out=True)
    except OSError as exc:
        return RunOutcome(False, f"命令无法启动：{cmd[0]}（{exc}）", missing=str(cmd[0]))
    return RunOutcome(proc.returncode == 0, (proc.stdout or "") + (proc.stderr or ""))


def _wrap_exec(executable: str, args: list[str]) -> list[str]:
    """Windows 上 ``.bat``/``.cmd`` 不能被 CreateProcess 直接执行，统一交给 ``cmd /c``。"""
    if os.name == "nt" and Path(executable).suffix.lower() in {".bat", ".cmd"}:
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", executable, *args]
    return [executable, *args]


def _skip(reason: str) -> dict:
    return {"summary": f"build_android 跳过：{reason}", "skipped": True, "skip_reason": reason}


def _fatal(message: str) -> Exception:
    """延迟导入 ``NodeFailureError``：模块顶层 import 会和 ``runners`` 成环。"""
    from app.engine.runners.base import NodeFailureError

    return NodeFailureError(message, fatal=True)


def _failure_text(command: str, outcome: RunOutcome, timeout_s: int) -> str:
    tail = _tail(outcome.output) or "（命令没有输出）"
    if outcome.timed_out:
        return f"Android 构建失败：{command}（超时 {timeout_s}s）\n{tail}"
    return f"Android 构建失败：{command}\n{tail}"


def _resolve_tool(name: str) -> str | None:
    """先在 PATH 里找，再退到 SDK 的 build-tools / cmdline-tools。"""
    found = shutil.which(name)
    if found:
        return found
    sdk = _sdk_root()
    if not sdk:
        return None
    root = Path(sdk)
    patterns = [f"build-tools/*/{name}", f"build-tools/*/{name}.exe"]
    if name == "apkanalyzer":
        patterns = [
            f"cmdline-tools/*/bin/{name}",
            f"cmdline-tools/*/bin/{name}.bat",
            f"cmdline-tools/*/bin/{name}.exe",
            *patterns,
        ]
    for pattern in patterns:
        hits = sorted(root.glob(pattern), reverse=True)
        if hits:
            return str(hits[0])
    return None


_AAPT_FIELDS = {
    "package": re.compile(r"package:\s*name='([^']*)'"),
    "version_name": re.compile(r"versionName='([^']*)'"),
    "min_sdk": re.compile(r"sdkVersion:'([^']*)'"),
}
_APKANALYZER_FIELDS = {
    "package": re.compile(r'\bpackage="([^"]*)"'),
    "version_name": re.compile(r'android:versionName="([^"]*)"'),
    "min_sdk": re.compile(r'android:minSdkVersion="([^"]*)"'),
}


def _match_fields(patterns: dict[str, re.Pattern[str]], text: str) -> dict[str, str]:
    return {key: (match.group(1) if (match := pattern.search(text)) else "")
            for key, pattern in patterns.items()}


def _manifest_result(tool: str, fields: dict[str, str], note: str = "") -> dict:
    return {
        "tool": tool,
        "verified": True,
        "package": fields["package"],
        "version_name": fields["version_name"],
        "min_sdk": fields["min_sdk"],
        "note": note,
    }


def _manifest_unverified(note: str) -> dict:
    return {
        "tool": "",
        "verified": False,
        "package": "",
        "version_name": "",
        "min_sdk": "",
        "note": note,
    }


def _verify_manifest(apk: Path, timeout_s: int) -> dict:
    """``aapt dump badging`` 优先，``apkanalyzer manifest print`` 兜底。

    两个工具都不在 → ``verified=False`` + 固定说明；工具在但跑挂了 → 同样 ``verified=False``，
    并把失败原因写进 note（不静默、也不因此判定构建失败——APK 本身已经产出）。
    """
    attempts: list[str] = []
    candidates = (
        ("aapt", ["dump", "badging", str(apk)], _AAPT_FIELDS),
        ("apkanalyzer", ["manifest", "print", str(apk)], _APKANALYZER_FIELDS),
    )
    for tool, args, patterns in candidates:
        executable = _resolve_tool(tool)
        if not executable:
            continue
        outcome = _run(_wrap_exec(executable, args), apk.parent, timeout_s)
        if not outcome.ok:
            attempts.append(f"{tool}: {_tail(outcome.output, 300) or '无输出'}")
            continue
        fields = _match_fields(patterns, outcome.output)
        if not fields["package"]:
            attempts.append(f"{tool}: 输出里没有 package 字段")
            continue
        return _manifest_result(tool, fields)
    return _manifest_unverified("；".join(attempts) if attempts else MANIFEST_TOOL_MISSING)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _summary(apk_size: int, manifest: dict, notes: list[str]) -> str:
    detail = [_human_size(apk_size)]
    if manifest["version_name"]:
        detail.append(f"versionName {manifest['version_name']}")
    detail.append(f"{manifest['tool']} 校验通过" if manifest["verified"] else "manifest 未校验")
    head = f"Android 调试包 app-debug.apk（{'，'.join(detail)}）"
    return "；".join([head, *notes]) if notes else head


def _cap_sync(toolchain: dict, workspace: Path, timeout_s: int) -> RunOutcome:
    cmd = _wrap_exec(toolchain["npx"], ["cap", "sync", "android"])
    return _run(cmd, workspace, timeout_s)


def _gradle_build(toolchain: dict, workspace: Path, timeout_s: int) -> RunOutcome:
    cmd = _wrap_exec(toolchain["gradlew"], ["assembleDebug"])
    return _run(cmd, workspace / "android", timeout_s)


async def run_build(ctx: NodeContext) -> dict:
    """构建 Android 调试包。

    正常返回 ``{"summary", "artifact", "apk", "skipped": False}``；
    环境缺失返回 ``{"summary", "skipped": True, "skip_reason"}``；
    构建失败/产物缺失抛 ``NodeFailureError(fatal=True)``。
    """
    config = ctx.config or {}
    gate_reason = platform_gate(config)
    if gate_reason:
        return _skip(gate_reason)

    workspace = workspace_dir(ctx.run_id)
    toolchain = detect_toolchain(workspace)
    if not toolchain["ok"]:
        return _skip("缺少 " + "、".join(toolchain["missing"]))
    timeout_s = int(config.get("timeout_s") or DEFAULT_TIMEOUT_S)
    notes: list[str] = []

    if toolchain["has_capacitor"]:
        sync = _cap_sync(toolchain, workspace, timeout_s)
        if sync.missing:
            return _skip(f"缺少 {sync.missing}（npx cap sync 无法执行）")
        if not sync.ok:
            raise _fatal(_failure_text("npx cap sync android", sync, timeout_s))
    else:
        notes.append("未找到 capacitor.config.*，跳过 npx cap sync")

    build = _gradle_build(toolchain, workspace, timeout_s)
    if build.missing:
        return _skip(f"缺少 {build.missing}（gradlew 无法执行）")
    if not build.ok:
        raise _fatal(_failure_text("gradlew assembleDebug", build, timeout_s))

    apk = workspace / "android" / APK_REL
    if not apk.is_file():
        raise _fatal(f"构建成功但未找到 app-debug.apk：{apk}")
    size = apk.stat().st_size
    if size <= 0:
        raise _fatal(f"构建成功但 app-debug.apk 是空文件：{apk}")

    manifest = _verify_manifest(apk, timeout_s)
    if not manifest["verified"]:
        notes.append(manifest["note"] or MANIFEST_TOOL_MISSING)
    payload = {
        "apk": str(apk),
        "size": size,
        "sha256": _sha256(apk),
        "package": manifest["package"],
        "version_name": manifest["version_name"],
        "min_sdk": manifest["min_sdk"],
        "verified": manifest["verified"],
        "tool": manifest["tool"],
    }
    if manifest["note"]:
        payload["note"] = manifest["note"]
    artifact = write_json_artifact(ctx.run_id, "apk_manifest", payload, created_by=ctx.node_key)
    return {
        "summary": _summary(size, manifest, notes),
        "artifact": artifact,
        "apk": str(apk),
        "skipped": False,
    }
