#!/usr/bin/env python3
"""#88 Electron 桌面壳与安全基线独立验收（D-098 独立 verify-author，仅标准库）。

覆盖 #88 acceptance：
1. src/desktop 的 electron-vite + 严格 TypeScript 主进程/preload/最小渲染页、
   共享契约单一定义，以及统一 dev/build/start/test/typecheck/smoke 脚本；
2. 真实执行 npm --prefix src/desktop run build / typecheck / test / smoke；
3. 单测真实覆盖导航策略、窗口选项、preload 暴露面、会话权限（解析 vitest 输出）；
4. 生产 HTML CSP 与共享契约、Vite 构建插件三方一致；开发 CSP 仅额外允许
   ws://127.0.0.1:5173（真实加载 electron.vite.config.ts 并执行其 HTML 转换）；
5. 冒烟报告 47 项全部 passed，并逐项核对窗口选项/权限/preload 暴露面/无通用 IPC/
   单实例/CSP 运行时探针/网络阻断等关键运行字段；浅色、深色 PNG 为本次新鲜产物、
   像素尺寸 > 0 且内容不同；
6. 独立 Electron 进程探针：隔离 userData 启动，核对渲染页无 Node/fs/child_process/
   通用 IPC 全局；创建第二窗口调用 appInfo 必须被主进程 sender 校验拒绝且原窗口
   不受影响；关闭最后窗口后进程以 0 退出并清理临时 userData；
7. 静态断言辅证：窗口选项、导航/权限监听、单实例与退出清理、preload/IPC 面、
   renderer 无远程资源与内联脚本。

不依赖宿主已有的 Electron 窗口或残留进程：smoke 与独立探针都使用全新的隔离
userData 目录并在 finally 中关闭进程、清理目录。仅 smoke 会写 artifacts 运行产物。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
DESKTOP = REPO / "src" / "desktop"
SHARED = REPO / "src" / "shared"
OUT = DESKTOP / "out"
ARTIFACTS = DESKTOP / "artifacts"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

EXPECTED_SMOKE_CHECKS = 47
REQUIRED_TEST_FILES = {
    "tests/navigation-policy.test.ts": 4,
    "tests/window-options.test.ts": 3,
    "tests/preload-contract.test.ts": 5,
    "tests/window-security.test.ts": 4,
}
REQUIRED_SMOKE_CHECK_NAMES = {
    "exactly one native window is created",
    "native frame surrounds the content bounds",
    "app name comes from the desktop package",
    "app version comes from the desktop package",
    "current platform is rendered",
    "shell ready status is rendered",
    "all context isolation and sandbox preferences are locked down",
    "DevTools stay closed in the production window",
    "preload exposes only the typed getAppInfo method",
    "preload bridge is frozen and each app-info response is isolated from mutations",
    "renderer has no Node.js or generic IPC globals",
    "production CSP contains strict no-network baseline",
    "inline script injection is blocked by CSP",
    "inline event handler is blocked by CSP",
    "arbitrary network fetch is blocked",
    "unapproved remote image load is blocked",
    "CSP violations cover script, connect and image policies",
    "off-policy location navigation is denied",
    "window.open is denied and opens no window",
    "original renderer remains ready after navigation attacks",
    "browser permission checks and requests are denied",
    "light and dark themes use distinct semantic surfaces",
    "both real window screenshots were written",
    "second instance exits after failing to acquire the lock",
    "second instance created no extra window",
    "second instance restores the original window",
    "second instance returns focus to the original window",
    "original renderer is unchanged after second-instance handoff",
}


class VerifyFailure(AssertionError):
    pass


def check(condition: Any, message: str) -> None:
    if not condition:
        raise VerifyFailure(message)


def _read(rel: str) -> str:
    path = REPO / rel
    check(path.is_file(), f"缺少文件 {rel}")
    return path.read_text(encoding="utf-8")


def _find_npm() -> str:
    for name in ("npm", "npm.cmd"):
        found = shutil.which(name)
        if found:
            return found
    return "npm"


def _find_node() -> str:
    for name in ("node", "node.exe"):
        found = shutil.which(name)
        if found:
            return found
    return "node"


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for name in (
        "ELECTRON_RUN_AS_NODE",
        "NODE_ENV_ELECTRON_VITE",
        "ELECTRON_RENDERER_URL",
        "SE_DESKTOP_USER_DATA_DIR",
        "SE_DESKTOP_NO_SANDBOX",
    ):
        env.pop(name, None)
    if extra:
        env.update(extra)
    return env


def _decode(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _run(
    cmd: list[str],
    *,
    label: str,
    timeout: int,
    input_text: str | None = None,
    cwd: Path = REPO,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    printable = " ".join(cmd)
    if input_text is not None:
        printable += f"  (stdin script, {len(input_text)} chars)"
    print(f"$ {printable}", flush=True)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError as error:
        raise VerifyFailure(f"{label} 无法启动：{error}") from error
    except subprocess.TimeoutExpired as error:
        out = _decode(error.stdout)
        err = _decode(error.stderr)
        if out:
            print(out, end="", flush=True)
        if err:
            print(err, end="", file=sys.stderr, flush=True)
        raise VerifyFailure(f"{label} 超时（{timeout}s）") from error
    if proc.stdout:
        print(proc.stdout, end="", flush=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr, flush=True)
    if proc.returncode != 0:
        raise VerifyFailure(f"{label} 失败（exit {proc.returncode}）")
    return proc


def _parse_marker(stdout: str, marker: str, label: str) -> dict[str, Any]:
    payload = None
    for line in stdout.splitlines():
        if line.startswith(marker):
            payload = line[len(marker) :]
    check(payload is not None, f"{label} 未输出结果标记 {marker}")
    try:
        data = json.loads(payload)
    except ValueError as error:
        raise VerifyFailure(f"{label} 结果不是合法 JSON：{error}") from error
    check(isinstance(data, dict), f"{label} 结果顶层不是对象")
    return data


def _assert_patterns(text: str, patterns: list[tuple[str, str]], source: str) -> None:
    for description, pattern in patterns:
        check(
            re.search(pattern, text, re.S) is not None,
            f"{source} 缺少静态断言：{description}（pattern={pattern!r}）",
        )


def _assert_forbidden(text: str, patterns: list[tuple[str, str]], source: str) -> None:
    for description, pattern in patterns:
        check(
            re.search(pattern, text, re.S) is None,
            f"{source} 命中禁止模式：{description}（pattern={pattern!r}）",
        )


def _extract_csp_meta(html_text: str) -> str | None:
    for tag in re.findall(r"<meta\b[^>]*>", html_text, re.I | re.S):
        if re.search(r'http-equiv\s*=\s*["\']Content-Security-Policy["\']', tag, re.I):
            match = re.search(r'content\s*=\s*"([^"]*)"', tag, re.I | re.S)
            if match is None:
                match = re.search(r"content\s*=\s*'([^']*)'", tag, re.I | re.S)
            if match is not None:
                return match.group(1)
    return None


def _parse_iso_epoch(value: str) -> float:
    try:
        return _dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError) as error:
        raise VerifyFailure(f"时间戳非法：{value!r}（{error}）") from error


def _png_size(path: Path) -> tuple[int, int, int]:
    data = path.read_bytes()
    check(len(data) >= 33, f"{path} 过短，不是完整 PNG（{len(data)} bytes）")
    check(data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} PNG 魔数不匹配")
    chunk_len = int.from_bytes(data[8:12], "big")
    check(chunk_len == 13 and data[12:16] == b"IHDR", f"{path} 缺少合法 IHDR 块")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    check(width > 0 and height > 0, f"{path} 像素尺寸必须 > 0，实际 {width}x{height}")
    return width, height, len(data)


# ---------------------------------------------------------------------------
# 1. 结构、统一脚本、严格 TypeScript 与共享契约单一定义
# ---------------------------------------------------------------------------


def check_project_structure_and_scripts() -> dict[str, Any]:
    pkg_path = DESKTOP / "package.json"
    check(pkg_path.is_file(), f"缺少 {pkg_path}")
    try:
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise VerifyFailure(f"无法解析 {pkg_path}：{error}") from error
    check(isinstance(pkg, dict), "src/desktop/package.json 顶层不是对象")
    check(
        pkg.get("name") == "se-desktop", f"package.name 应为 se-desktop，实际 {pkg.get('name')!r}"
    )
    check(
        pkg.get("productName") == "SE",
        f"package.productName 应为 SE，实际 {pkg.get('productName')!r}",
    )
    check(
        pkg.get("main") == "./out/main/index.js",
        f"package.main 应为 ./out/main/index.js，实际 {pkg.get('main')!r}",
    )
    version = pkg.get("version")
    check(
        isinstance(version, str)
        and re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version) is not None,
        f"package.version 非法：{version!r}",
    )

    scripts = pkg.get("scripts")
    check(isinstance(scripts, dict), "package.json 缺少 scripts 对象")
    for name in ("dev", "build", "start", "test", "typecheck", "smoke"):
        value = scripts.get(name)
        check(
            isinstance(value, str) and bool(value.strip()),
            f"package.json 缺少统一脚本 scripts.{name}",
        )
    check(
        "electron-vite build" in scripts["build"],
        f"scripts.build 应调用 electron-vite build：{scripts['build']!r}",
    )
    check(
        "scripts/launch-dev.mjs" in scripts["dev"],
        f"scripts.dev 应经 scripts/launch-dev.mjs 启动：{scripts['dev']!r}",
    )
    check(
        "scripts/launch-start.mjs" in scripts["start"],
        f"scripts.start 应经 scripts/launch-start.mjs 启动：{scripts['start']!r}",
    )
    check(
        "scripts/smoke.mjs" in scripts["smoke"],
        f"scripts.smoke 应经 scripts/smoke.mjs 运行：{scripts['smoke']!r}",
    )
    check(
        "vitest run" in scripts["test"] and "watch" not in scripts["test"],
        f"scripts.test 应为非 watch 的 vitest run：{scripts['test']!r}",
    )
    typecheck = scripts["typecheck"]
    check(
        "tsc" in typecheck
        and "--noEmit" in typecheck
        and "tsconfig.node.json" in typecheck
        and "tsconfig.web.json" in typecheck,
        f"scripts.typecheck 应覆盖 node/web 两个 tsconfig 且 noEmit：{typecheck!r}",
    )

    dev_deps = pkg.get("devDependencies")
    check(isinstance(dev_deps, dict), "package.json 缺少 devDependencies 对象")
    for dep in (
        "electron",
        "electron-vite",
        "typescript",
        "vitest",
        "playwright-core",
        "@types/node",
        "vite",
    ):
        ver = dev_deps.get(dep)
        check(
            isinstance(ver, str)
            and re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", ver.strip()) is not None,
            f"devDependencies.{dep} 必须精确锁定：{ver!r}",
        )

    required_files = (
        "src/desktop/electron.vite.config.ts",
        "src/desktop/vitest.config.mts",
        "src/desktop/tsconfig.json",
        "src/desktop/tsconfig.node.json",
        "src/desktop/tsconfig.web.json",
        "src/desktop/scripts/launch-dev.mjs",
        "src/desktop/scripts/launch-start.mjs",
        "src/desktop/scripts/process-utils.mjs",
        "src/desktop/scripts/smoke.mjs",
        "src/desktop/src/main/index.ts",
        "src/desktop/src/main/app-info.ts",
        "src/desktop/src/main/navigation-policy.ts",
        "src/desktop/src/main/window-options.ts",
        "src/desktop/src/main/window-security.ts",
        "src/desktop/src/preload/index.ts",
        "src/desktop/src/preload/bridge.ts",
        "src/desktop/src/renderer/index.html",
        "src/desktop/src/renderer/main.ts",
        "src/desktop/src/renderer/env.d.ts",
        "src/desktop/src/renderer/styles.css",
        "src/shared/desktop-contract.ts",
    )
    for rel in required_files:
        path = REPO / rel
        check(path.is_file() and path.stat().st_size > 0, f"缺少或为空：{rel}")

    node_ts = json.loads(_read("src/desktop/tsconfig.node.json"))
    web_ts = json.loads(_read("src/desktop/tsconfig.web.json"))
    root_ts = json.loads(_read("src/desktop/tsconfig.json"))
    for name, data in (("tsconfig.node.json", node_ts), ("tsconfig.web.json", web_ts)):
        opts = data.get("compilerOptions", {})
        check(opts.get("strict") is True, f"{name} 未启用 strict TypeScript")
        check(opts.get("noEmit") is True, f"{name} 未启用 noEmit")
    node_include = " ".join(node_ts.get("include", []))
    check(
        "src/main/**/*.ts" in node_include
        and "src/preload/**/*.ts" in node_include
        and "tests/**/*.ts" in node_include,
        f"tsconfig.node.json include 未覆盖 main/preload/tests：{node_include!r}",
    )
    web_include = " ".join(web_ts.get("include", []))
    check(
        "src/renderer/**/*.ts" in web_include and "src/renderer/**/*.d.ts" in web_include,
        f"tsconfig.web.json include 未覆盖 renderer：{web_include!r}",
    )
    refs = {item.get("path") for item in root_ts.get("references", []) if isinstance(item, dict)}
    check(
        {"./tsconfig.node.json", "./tsconfig.web.json"} <= refs,
        f"tsconfig.json references 不完整：{refs!r}",
    )

    config_text = _read("src/desktop/electron.vite.config.ts")
    _assert_patterns(
        config_text,
        [
            ("共享契约导入", r"\.\./shared/desktop-contract"),
            ("main 构建配置", r"\bmain\s*:\s*\{"),
            ("preload 构建配置", r"\bpreload\s*:\s*\{"),
            ("renderer 构建配置", r"\brenderer\s*:\s*\{"),
            ("main 输出目录", r"outDir\s*:\s*resolve\(__dirname,\s*['\"]out/main['\"]\)"),
            ("preload 输出目录", r"outDir\s*:\s*resolve\(__dirname,\s*['\"]out/preload['\"]\)"),
            ("renderer 输出目录", r"outDir\s*:\s*resolve\(__dirname,\s*['\"]out/renderer['\"]\)"),
            ("renderer root", r"root\s*:\s*resolve\(__dirname,\s*['\"]src/renderer['\"]\)"),
            ("CSP 占位符", r"__SE_DESKTOP_CSP__"),
            ("CSP 构建期注入", r"buildContentSecurityPolicy\(mode\)"),
            (
                "serve=development / build=production 口径",
                r"command\s*===\s*['\"]serve['\"]\s*\?\s*['\"]development['\"]\s*:\s*['\"]production['\"]",
            ),
            ("开发服务器仅绑定 loopback", r"host\s*:\s*['\"]127\.0\.0\.1['\"]"),
            ("开发服务器固定端口 5173", r"port\s*:\s*5173\b"),
            ("开发服务器 strictPort", r"strictPort\s*:\s*true"),
            ("共享别名", r"['\"]@shared['\"]\s*:\s*resolve\(__dirname,\s*['\"]\.\./shared['\"]\)"),
        ],
        "src/desktop/electron.vite.config.ts",
    )

    shared_path = SHARED / "desktop-contract.ts"
    shared_text = shared_path.read_text(encoding="utf-8")
    for name in (
        "DESKTOP_APP_INFO_CHANNEL",
        "DESKTOP_BRIDGE_KEY",
        "DESKTOP_DEV_SERVER_URL",
        "buildContentSecurityPolicy",
        "DesktopAppInfo",
        "DesktopBridge",
        "DesktopPlatform",
    ):
        check(
            re.search(rf"\bexport\s+(?:const|function|interface|type)\s+{name}\b", shared_text)
            is not None,
            f"共享契约未导出 {name}",
        )
    contract_names = (
        "DESKTOP_APP_INFO_CHANNEL",
        "DESKTOP_BRIDGE_KEY",
        "DESKTOP_DEV_SERVER_URL",
        "buildContentSecurityPolicy",
    )
    candidates = list((DESKTOP / "src").rglob("*.ts")) + [shared_path]
    for path in candidates:
        text = path.read_text(encoding="utf-8")
        for name in contract_names:
            if re.search(rf"\b(?:const|let|var|function)\s+{name}\b", text):
                check(
                    path.resolve() == shared_path.resolve(),
                    f"共享契约非单一定义：{name} 同时在 {path.relative_to(REPO)} 定义",
                )
    for rel in (
        "src/desktop/src/main/index.ts",
        "src/desktop/src/main/app-info.ts",
        "src/desktop/src/main/navigation-policy.ts",
        "src/desktop/src/preload/index.ts",
        "src/desktop/src/preload/bridge.ts",
        "src/desktop/src/renderer/main.ts",
        "src/desktop/src/renderer/env.d.ts",
    ):
        check(
            "@shared/desktop-contract" in _read(rel),
            f"{rel} 未从共享契约 @shared/desktop-contract 导入",
        )

    print(
        "structure OK: electron-vite main/preload/renderer, strict TS node+web, "
        "unified scripts dev/build/start/test/typecheck/smoke, single shared contract"
    )
    return pkg


# ---------------------------------------------------------------------------
# 2. 静态安全契约（运行时/单测为主，这里只作辅证）
# ---------------------------------------------------------------------------


def check_static_security_contracts() -> None:
    window_options = _read("src/desktop/src/main/window-options.ts")
    for key, value in (
        ("width", "1200"),
        ("height", "800"),
        ("show", "false"),
        ("frame", "true"),
        ("transparent", "false"),
        ("autoHideMenuBar", "true"),
        ("contextIsolation", "true"),
        ("sandbox", "true"),
        ("nodeIntegration", "false"),
        ("nodeIntegrationInWorker", "false"),
        ("nodeIntegrationInSubFrames", "false"),
        ("webSecurity", "true"),
        ("allowRunningInsecureContent", "false"),
        ("webviewTag", "false"),
        ("experimentalFeatures", "false"),
        ("navigateOnDragDrop", "false"),
        ("devTools", "isDevelopment"),
    ):
        check(
            re.search(rf"\b{key}\s*:\s*{re.escape(value)}\b", window_options) is not None,
            f"window-options.ts 缺少安全窗口选项 {key}: {value}",
        )
    check(
        re.search(r"titleBarStyle\s*:\s*['\"]default['\"]", window_options) is not None,
        "window-options.ts 未保留原生默认标题栏 titleBarStyle: 'default'",
    )
    _assert_patterns(
        window_options,
        [("原生 frame 开启", r"\bframe\s*:\s*true")],
        "src/desktop/src/main/window-options.ts",
    )

    nav = _read("src/desktop/src/main/navigation-policy.ts")
    _assert_patterns(
        nav,
        [
            ("开发入口精确匹配共享常量", r"candidate\.href\s*!==\s*DESKTOP_DEV_SERVER_URL"),
            ("开发仅允许 http 协议", r"candidate\.protocol\s*===\s*['\"]http:['\"]"),
            ("开发拒绝带用户名 URL", r"candidate\.username\s*===\s*['\"]['\"]"),
            ("开发拒绝带密码 URL", r"candidate\.password\s*===\s*['\"]['\"]"),
            ("生产入口要求 file 协议", r"entry\.protocol\s*!==\s*['\"]file:['\"]"),
            ("生产入口拒绝 query", r"entry\.search\s*!==\s*['\"]['\"]"),
            ("生产入口拒绝 hash", r"entry\.hash\s*!==\s*['\"]['\"]"),
            ("生产入口转换本地文件路径", r"fileURLToPath\(entry\)"),
            (
                "生产导航比较规范路径",
                r"comparePath\(fileURLToPath\(candidate\)\)\s*===\s*comparePath\(policy\.entryFilePath\)",
            ),
            ("导出 isAllowedNavigation", r"export\s+function\s+isAllowedNavigation"),
        ],
        "src/desktop/src/main/navigation-policy.ts",
    )

    security = _read("src/desktop/src/main/window-security.ts")
    _assert_patterns(
        security,
        [
            ("监听 will-navigate", r"contents\.on\(\s*['\"]will-navigate['\"]"),
            ("监听 will-redirect", r"contents\.on\(\s*['\"]will-redirect['\"]"),
            ("监听 will-frame-navigate", r"contents\.on\(\s*['\"]will-frame-navigate['\"]"),
            ("监听 will-attach-webview", r"contents\.on\(\s*['\"]will-attach-webview['\"]"),
            (
                "拒绝 window.open",
                r"setWindowOpenHandler\(\(\)\s*=>\s*\(\{\s*action:\s*['\"]deny['\"]\s*\}\)\)",
            ),
            ("权限请求处理器", r"setPermissionRequestHandler\("),
            ("权限请求默认拒绝", r"callback\(false\)"),
            ("权限检查处理器默认拒绝", r"setPermissionCheckHandler\(\(\)\s*=>\s*false\)"),
            ("屏幕媒体请求处理器", r"setDisplayMediaRequestHandler\("),
            ("屏幕媒体默认拒绝", r"callback\(null\)"),
            ("清理 will-navigate 监听", r"contents\.off\(\s*['\"]will-navigate['\"]"),
            ("清理 will-redirect 监听", r"contents\.off\(\s*['\"]will-redirect['\"]"),
            ("清理 will-frame-navigate 监听", r"contents\.off\(\s*['\"]will-frame-navigate['\"]"),
            ("清理 will-attach-webview 监听", r"contents\.off\(\s*['\"]will-attach-webview['\"]"),
            ("清理权限请求处理器", r"setPermissionRequestHandler\(null\)"),
            ("清理权限检查处理器", r"setPermissionCheckHandler\(null\)"),
            ("清理屏幕媒体处理器", r"setDisplayMediaRequestHandler\(null\)"),
        ],
        "src/desktop/src/main/window-security.ts",
    )

    main = _read("src/desktop/src/main/index.ts")
    _assert_patterns(
        main,
        [
            ("单实例锁", r"requestSingleInstanceLock\(\)"),
            ("监听 second-instance", r"app\.on\(\s*['\"]second-instance['\"]"),
            ("恢复已有窗口", r"restoreMainWindow\(\)"),
            ("恢复最小化窗口", r"window\.restore\(\)"),
            ("显示已有窗口", r"window\.show\(\)"),
            ("聚焦已有窗口", r"window\.focus\(\)"),
            ("关闭窗口清理安全监听", r"window\.on\(\s*['\"]closed['\"][\s\S]*?disposeSecurity\(\)"),
            (
                "will-quit 清理安全监听",
                r"app\.on\(\s*['\"]will-quit['\"][\s\S]*?disposeSecurity\(\)",
            ),
            ("will-quit 移除 IPC handler", r"ipcMain\.removeHandler\(DESKTOP_APP_INFO_CHANNEL\)"),
            ("IPC 固定 channel handler", r"ipcMain\.handle\(\s*DESKTOP_APP_INFO_CHANNEL\b"),
            ("IPC sender 校验", r"event\.sender\s*!==\s*mainWindow\.webContents"),
            (
                "IPC 非预期 sender 抛错",
                r"throw new Error\(\s*['\"]Desktop app-info request came from an unexpected sender\.(['\"])\s*\)",
            ),
            (
                "全部窗口关闭后退出（非 darwin）",
                r"app\.on\(\s*['\"]window-all-closed['\"][\s\S]*?process\.platform\s*!==\s*['\"]darwin['\"][\s\S]*?app\.quit\(\)",
            ),
        ],
        "src/desktop/src/main/index.ts",
    )
    check(
        len(re.findall(r"\bipcMain\.handle\(", main)) == 1, "主进程应且仅应注册一个 ipcMain.handle"
    )
    _assert_forbidden(
        main,
        [
            ("不得注册通用 ipcMain.on", r"\bipcMain\.on\("),
            ("不得注册 ipcMain.handleOnce", r"\bipcMain\.handleOnce\("),
            ("不得注册 ipcMain.once", r"\bipcMain\.once\("),
        ],
        "src/desktop/src/main/index.ts",
    )

    preload = _read("src/desktop/src/preload/index.ts")
    _assert_patterns(
        preload,
        [
            (
                "仅经 contextBridge 暴露 bridge",
                r"contextBridge\.exposeInMainWorld\(\s*DESKTOP_BRIDGE_KEY\s*,\s*bridge\s*\)",
            ),
            (
                "仅调用固定 app-info channel",
                r"ipcRenderer\.invoke\(\s*DESKTOP_APP_INFO_CHANNEL\s*\)",
            ),
        ],
        "src/desktop/src/preload/index.ts",
    )
    check(
        len(re.findall(r"\bexposeInMainWorld\(", preload)) == 1,
        "preload 应且仅应 exposeInMainWorld 一次",
    )
    check(
        len(re.findall(r"\bipcRenderer\.", preload)) == 1,
        "preload 应且仅应调用一次 ipcRenderer.invoke",
    )
    _assert_forbidden(
        preload,
        [
            ("不得暴露/调用 ipcRenderer.send", r"ipcRenderer\.send\b"),
            ("不得暴露/调用 ipcRenderer.sendSync", r"ipcRenderer\.sendSync\b"),
            ("不得暴露/调用 ipcRenderer.on", r"ipcRenderer\.on\b"),
            ("不得暴露/调用 ipcRenderer.once", r"ipcRenderer\.once\b"),
            ("不得暴露 ipcRenderer 自身", r"exposeInMainWorld\([^)]*ipcRenderer"),
            ("preload 不得引入 fs", r"(?:node:)?fs\b"),
            ("preload 不得引入 child_process", r"child_process\b"),
            ("preload 不得使用 require", r"\brequire\("),
        ],
        "src/desktop/src/preload/index.ts",
    )
    electron_import = re.search(r"import\s*\{([^}]*)\}\s*from\s*['\"]electron['\"]", preload, re.S)
    check(electron_import is not None, "preload/index.ts 缺少 electron 导入")
    imported = {item.strip() for item in electron_import.group(1).split(",") if item.strip()}
    check(
        imported == {"contextBridge", "ipcRenderer"},
        f"preload 仅应从 electron 导入 contextBridge/ipcRenderer：{imported!r}",
    )

    bridge = _read("src/desktop/src/preload/bridge.ts")
    _assert_patterns(
        bridge,
        [
            ("bridge 冻结", r"return\s+Object\.freeze\(\s*\{"),
            ("只读 getAppInfo 方法", r"async\s+getAppInfo\(\)\s*:\s*Promise<DesktopAppInfo>"),
            ("返回值复制并冻结", r"return\s+Object\.freeze\(\s*\{"),
            (
                "返回字段白名单",
                r"name:\s*info\.name[\s\S]*version:\s*info\.version[\s\S]*platform:\s*info\.platform[\s\S]*shellStatus:\s*info\.shellStatus",
            ),
        ],
        "src/desktop/src/preload/bridge.ts",
    )
    _assert_forbidden(
        bridge,
        [
            ("不得转发 ipcRenderer", r"ipcRenderer"),
            ("不得转发 fs", r"(?:node:)?fs\b"),
            ("不得转发 child_process", r"child_process"),
            ("不得暴露通用 invoke", r"\binvoke\s*[:(]"),
            ("不得暴露通用 send", r"\bsend\s*[:(]"),
        ],
        "src/desktop/src/preload/bridge.ts",
    )

    renderer_main = _read("src/desktop/src/renderer/main.ts")
    _assert_patterns(
        renderer_main,
        [
            ("读取 preload bridge", r"window\.seDesktop"),
            ("调用只读 getAppInfo", r"bridge\.getAppInfo\(\)"),
            ("渲染应用名", r"setText\(\s*['\"]app-name['\"]\s*,\s*info\.name\s*\)"),
            ("渲染版本", r"setText\(\s*['\"]app-version['\"]\s*,\s*info\.version\s*\)"),
            (
                "渲染平台",
                r"setText\(\s*['\"]app-platform['\"]\s*,\s*platformNames\[info\.platform\]\s*\)",
            ),
            ("渲染就绪状态", r"setText\(\s*['\"]shell-status-text['\"]\s*,\s*['\"]就绪['\"]\s*\)"),
        ],
        "src/desktop/src/renderer/main.ts",
    )
    _assert_forbidden(
        renderer_main,
        [
            ("renderer 不得使用 Node require", r"\brequire\("),
            ("renderer 不得使用 ipcRenderer", r"ipcRenderer"),
            ("renderer 不得发起 fetch", r"\bfetch\("),
            ("renderer 不得使用 XMLHttpRequest", r"XMLHttpRequest"),
            ("renderer 不得使用 WebSocket", r"WebSocket"),
            ("renderer 不得引入 fs", r"(?:node:)?fs\b"),
            ("renderer 不得引入 child_process", r"child_process"),
            ("renderer 不得包含远程 URL", r"https?://|wss?://"),
        ],
        "src/desktop/src/renderer/main.ts",
    )

    source_html = _read("src/desktop/src/renderer/index.html")
    check("__SE_DESKTOP_CSP__" in source_html, "renderer/index.html 缺少 CSP 占位符")
    check(
        re.search(r"<script[^>]*\bsrc\s*=\s*['\"]\./main\.ts['\"]", source_html, re.I) is not None,
        "renderer/index.html 未引用本地 ./main.ts 入口",
    )
    check(
        re.search(r"<link[^>]*\bhref\s*=\s*['\"]\./styles\.css['\"]", source_html, re.I)
        is not None,
        "renderer/index.html 未引用本地 ./styles.css",
    )
    _check_html_is_local_and_strict(
        source_html, "src/desktop/src/renderer/index.html", allow_placeholder=True
    )

    print(
        "static security contract OK: window options, navigation whitelist, permission deny, "
        "single-instance/focus/quit cleanup, sender validation, single fixed IPC channel, "
        "frozen preload bridge only getAppInfo, no generic IPC/fs/child_process"
    )


def _check_html_is_local_and_strict(
    html_text: str, source: str, *, allow_placeholder: bool = False
) -> None:
    if not allow_placeholder:
        check("__SE_DESKTOP_CSP__" not in html_text, f"{source} 仍残留 CSP 占位符")
    _assert_forbidden(
        html_text,
        [
            ("不得出现远程 http(s) URL", r"https?://"),
            ("不得出现远程 ws(s) URL", r"wss?://"),
            ("不得出现协议相对远程 URL", r"(?:src|href)\s*=\s*['\"]//"),
            ("不得出现 iframe", r"<iframe\b"),
            ("不得出现 webview", r"<webview\b"),
            ("不得出现 object", r"<object\b"),
            ("不得出现 embed", r"<embed\b"),
            ("不得出现内联事件处理器", r"\son[a-z]+\s*="),
        ],
        source,
    )
    for attrs, body in re.findall(r"<script\b([^>]*)>(.*?)</script>", html_text, re.I | re.S):
        check(body.strip() == "", f"{source} 存在内联脚本内容")
        src_match = re.search(r"\bsrc\s*=\s*['\"]([^'\"]+)['\"]", attrs, re.I)
        check(src_match is not None, f"{source} 存在无 src 的脚本标签")
        value = src_match.group(1)
        check(value.startswith("./"), f"{source} 脚本必须使用本地相对路径：{value!r}")
    for attrs in re.findall(r"<link\b([^>]*)>", html_text, re.I | re.S):
        href_match = re.search(r"\bhref\s*=\s*['\"]([^'\"]+)['\"]", attrs, re.I)
        check(href_match is not None, f"{source} 存在无 href 的 link 标签")
        value = href_match.group(1)
        check(value.startswith("./"), f"{source} 样式/资源必须使用本地相对路径：{value!r}")


# ---------------------------------------------------------------------------
# 3. 真实命令与产物
# ---------------------------------------------------------------------------


CSP_PROBE_JS = r"""
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { loadConfigFromFile } from 'vite';

const root = process.cwd();
const contract = await import(pathToFileURL(resolve(root, '../shared/desktop-contract.ts')).href);
const sourceHtml = readFileSync(resolve(root, 'src/renderer/index.html'), 'utf8');

async function renderCsp(command) {
  const loaded = await loadConfigFromFile(
    { command, mode: command === 'serve' ? 'development' : 'production' },
    resolve(root, 'electron.vite.config.ts'),
    root,
  );
  if (!loaded || !loaded.config) throw new Error(`cannot load electron.vite.config.ts for ${command}`);
  const renderer = loaded.config.renderer ?? {};
  const rawPlugins = renderer.plugins ?? [];
  const plugins = rawPlugins.flatMap((plugin) =>
    plugin && typeof plugin === 'object' && Array.isArray(plugin.plugins) ? plugin.plugins : [plugin],
  );
  const cspPlugin = plugins.find(
    (plugin) => plugin && typeof plugin === 'object' && plugin.name === 'se-desktop-content-security-policy',
  );
  if (!cspPlugin) throw new Error(`CSP plugin missing for ${command}`);
  const hook = cspPlugin.transformIndexHtml;
  const transform = typeof hook === 'function' ? hook : hook?.handler;
  if (typeof transform !== 'function') throw new Error(`CSP transformIndexHtml handler missing for ${command}`);
  const output = await transform.call(cspPlugin, sourceHtml);
  const html = typeof output === 'string' ? output : output?.html;
  if (typeof html !== 'string') throw new Error(`CSP transform returned no HTML for ${command}`);
  const tag = html.match(/<meta\b[^>]*http-equiv=["']Content-Security-Policy["'][^>]*>/i)?.[0] ?? '';
  const meta = tag.match(/content="([^"]*)"/i)?.[1] ?? tag.match(/content='([^']*)'/i)?.[1] ?? null;
  return { csp: meta, hasPlaceholder: html.includes('__SE_DESKTOP_CSP__') };
}

const result = {
  constants: {
    channel: contract.DESKTOP_APP_INFO_CHANNEL,
    bridgeKey: contract.DESKTOP_BRIDGE_KEY,
    devServerUrl: contract.DESKTOP_DEV_SERVER_URL,
  },
  contract: {
    production: contract.buildContentSecurityPolicy('production'),
    development: contract.buildContentSecurityPolicy('development'),
  },
  vite: {
    serve: await renderCsp('serve'),
    build: await renderCsp('build'),
  },
};
console.log('SE_VERIFY_CSP_RESULT=' + JSON.stringify(result));
"""


ELECTRON_PROBE_JS = r"""
import { _electron as electron } from 'playwright-core';
import { createRequire } from 'node:module';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const pkgRoot = process.cwd();
const utils = await import(pathToFileURL(join(pkgRoot, 'scripts/process-utils.mjs')).href);
const electronPath = String(require('electron'));
const userDataDir = mkdtempSync(join(tmpdir(), 'se-desktop-verify-probe-'));
const env = utils.cleanInheritedEnvironment({ SE_DESKTOP_USER_DATA_DIR: userDataDir });
const sandboxArgs = utils.requiresNoSandbox() ? ['--no-sandbox'] : [];

const result = { userDataDir };
let app = null;
try {
  app = await electron.launch({
    executablePath: electronPath,
    args: [...sandboxArgs, pkgRoot],
    cwd: pkgRoot,
    env,
    timeout: 30_000,
  });
  const page = await app.firstWindow();
  await page.waitForFunction(() => document.documentElement.dataset.shellState === 'ready');

  result.main = await page.evaluate(async () => {
    const bridge = window.seDesktop;
    return {
      bridgeKeys: bridge ? Object.keys(bridge) : [],
      bridgeFrozen: bridge ? Object.isFrozen(bridge) : false,
      getAppInfoType: typeof bridge?.getAppInfo,
      forbiddenGlobals: {
        require: typeof window.require,
        process: typeof window.process,
        ipcRenderer: typeof window.ipcRenderer,
        fs: typeof window.fs,
        child_process: typeof window.child_process,
        module: typeof window.module,
      },
      forbiddenBridgeKeys: [
        'ipcRenderer',
        'invoke',
        'send',
        'sendSync',
        'fs',
        'child_process',
        'require',
        'process',
      ].filter((key) => bridge && key in bridge),
      info: await bridge.getAppInfo(),
    };
  });

  const preloadPath = resolve(pkgRoot, 'out/preload/index.js');
  const htmlPath = resolve(pkgRoot, 'out/renderer/index.html');
  const secondId = await app.evaluate(
    async ({ BrowserWindow }, paths) => {
      const win = new BrowserWindow({
        show: false,
        webPreferences: {
          preload: paths.preloadPath,
          contextIsolation: true,
          sandbox: true,
          nodeIntegration: false,
        },
      });
      await win.loadFile(paths.htmlPath);
      return win.webContents.id;
    },
    { preloadPath, htmlPath },
  );

  let secondPage = null;
  for (let attempt = 0; attempt < 100 && secondPage === null; attempt += 1) {
    secondPage = app.windows().find((candidate) => candidate !== page) ?? null;
    if (secondPage === null) await delay(100);
  }
  if (secondPage === null) throw new Error('second BrowserWindow page was not observed');
  await secondPage.waitForFunction(() => document.documentElement.dataset.shellState !== undefined);

  result.second = await secondPage.evaluate(async () => {
    const bridge = window.seDesktop;
    let call;
    try {
      const info = await bridge.getAppInfo();
      call = { ok: true, info };
    } catch (error) {
      call = { ok: false, message: error instanceof Error ? error.message : String(error) };
    }
    return {
      bridgeKeys: bridge ? Object.keys(bridge) : [],
      forbiddenBridgeKeys: ['ipcRenderer', 'invoke', 'send', 'sendSync', 'fs', 'child_process', 'require', 'process'].filter(
        (key) => bridge && key in bridge,
      ),
      call,
      shellState: document.documentElement.dataset.shellState ?? null,
      shellError: document.documentElement.dataset.shellError ?? null,
    };
  });

  result.afterAttack = await page.evaluate(() => window.seDesktop.getAppInfo());
  await app.evaluate(({ BrowserWindow }, id) => {
    const win = BrowserWindow.getAllWindows().find((candidate) => candidate.webContents.id === id);
    if (win) win.destroy();
  }, secondId);
  result.windowCountAfterSecondClosed = await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().length);

  const proc = app.process();
  const exitPromise = new Promise((resolveExit) => {
    proc.once('exit', (code, signal) => resolveExit({ code, signal }));
  });
  await app.evaluate(({ BrowserWindow }) => {
    BrowserWindow.getAllWindows()[0]?.close();
  });
  result.exit = await Promise.race([exitPromise, delay(10_000).then(() => ({ timeout: true }))]);
} catch (error) {
  result.error = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
} finally {
  if (app !== null) {
    try {
      await app.close();
    } catch {
      // The main window close path may already have ended the app.
    }
  }
  try {
    rmSync(userDataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  } catch (cleanupError) {
    result.cleanupError = String(cleanupError);
  }
  result.userDataCleanup = !existsSync(userDataDir);
}

console.log('SE_VERIFY_ELECTRON_RESULT=' + JSON.stringify(result));
if (result.error) process.exitCode = 1;
"""


def run_build(pkg: dict[str, Any]) -> float:
    npm = _find_npm()
    if not (DESKTOP / "node_modules").is_dir():
        _run(
            [npm, "--prefix", "src/desktop", "ci"], label="npm --prefix src/desktop ci", timeout=600
        )
    started = time.time()
    _run(
        [npm, "--prefix", "src/desktop", "run", "build"],
        label="npm --prefix src/desktop run build",
        timeout=300,
    )
    for rel in (
        "src/desktop/out/main/index.js",
        "src/desktop/out/preload/index.js",
        "src/desktop/out/renderer/index.html",
    ):
        path = REPO / rel
        check(path.is_file() and path.stat().st_size > 0, f"build 后缺少或为空：{rel}")
        check(path.stat().st_mtime >= started - 2, f"build 产物不是本次生成：{rel}")
    return started


def run_typecheck() -> None:
    npm = _find_npm()
    _run(
        [npm, "--prefix", "src/desktop", "run", "typecheck"],
        label="npm --prefix src/desktop run typecheck",
        timeout=300,
    )
    print("typecheck OK: tsc --noEmit for tsconfig.node.json and tsconfig.web.json")


def run_unit_tests() -> None:
    npm = _find_npm()
    proc = _run(
        [npm, "--prefix", "src/desktop", "run", "test"],
        label="npm --prefix src/desktop run test",
        timeout=300,
    )
    stdout = proc.stdout or ""
    total_tests = 0
    for rel, minimum in REQUIRED_TEST_FILES.items():
        match = re.search(rf"[✓✔√]\s+{re.escape(rel)}\s+\((\d+)\s+tests?\)", stdout)
        check(match is not None, f"vitest 输出未显示必需测试文件通过：{rel}")
        count = int(match.group(1))
        check(count >= minimum, f"{rel} 测试数量不足：{count} < {minimum}")
        total_tests += count
    files_summary = re.search(r"Test Files\s+(\d+)\s+passed\s+\((\d+)\)", stdout)
    check(files_summary is not None, "vitest 输出缺少 Test Files passed 汇总")
    check(
        int(files_summary.group(1)) == int(files_summary.group(2))
        and int(files_summary.group(1)) >= len(REQUIRED_TEST_FILES),
        f"vitest Test Files 汇总异常：{files_summary.group(0)!r}",
    )
    tests_summary = re.search(r"Tests\s+(\d+)\s+passed\s+\((\d+)\)", stdout)
    check(tests_summary is not None, "vitest 输出缺少 Tests passed 汇总")
    check(
        int(tests_summary.group(1)) == int(tests_summary.group(2))
        and int(tests_summary.group(1)) >= total_tests,
        f"vitest Tests 汇总异常：{tests_summary.group(0)!r}",
    )
    check(
        re.search(r"\b\d+\s+(?:failed|skipped|todo)\b", stdout) is None,
        "vitest 存在 failed/skipped/todo 测试",
    )
    check(total_tests >= 16, f"单测总数不足 16：{total_tests}")
    print(
        f"unit tests OK: {len(REQUIRED_TEST_FILES)} required files passed, "
        f"{tests_summary.group(1)} tests passed (navigation/options/preload/security)"
    )


def check_csp_and_built_artifacts() -> str:
    node = _find_node()
    env = _clean_env({"VITE_CONFIG_NATIVE_IGNORE_WARNING": "true"})
    proc = _run(
        [node, "--input-type=module", "-"],
        label="CSP contract + Vite config probe",
        timeout=120,
        input_text=CSP_PROBE_JS,
        cwd=DESKTOP,
        env=env,
    )
    data = _parse_marker(proc.stdout or "", "SE_VERIFY_CSP_RESULT=", "CSP probe")
    constants = data.get("constants", {})
    check(
        constants.get("channel") == "se-desktop:app-info",
        f"共享契约 channel 非预期：{constants.get('channel')!r}",
    )
    check(
        constants.get("bridgeKey") == "seDesktop",
        f"共享契约 bridge key 非预期：{constants.get('bridgeKey')!r}",
    )
    check(
        constants.get("devServerUrl") == "http://127.0.0.1:5173/",
        f"共享契约开发地址非预期：{constants.get('devServerUrl')!r}",
    )

    prod = data["contract"]["production"]
    dev = data["contract"]["development"]
    check(isinstance(prod, str) and isinstance(dev, str), "CSP 契约返回值必须为字符串")
    expected_dev = prod.replace("connect-src 'none'", "connect-src 'self' ws://127.0.0.1:5173")
    check(prod != dev, "开发与生产 CSP 必须有且仅有 HMR websocket 的差异")
    check(
        dev == expected_dev,
        f"开发 CSP 应只在 connect-src 增加本地 HMR websocket：\nprod={prod}\ndev={dev}",
    )
    check(
        prod.count("connect-src 'none'") == 1,
        f"生产 CSP 必须包含且仅包含一次 connect-src 'none'：{prod}",
    )
    check("ws://" not in prod and "wss://" not in prod, f"生产 CSP 不得允许 websocket：{prod}")
    check(dev.count("ws://127.0.0.1:5173") == 1, f"开发 CSP 必须且仅允许本地 HMR websocket：{dev}")
    for name, value in (("production", prod), ("development", dev)):
        for directive in (
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self'",
            "img-src 'self' data:",
            "font-src 'self'",
            "media-src 'none'",
            "object-src 'none'",
            "frame-src 'none'",
            "worker-src 'none'",
            "child-src 'none'",
            "manifest-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        ):
            check(directive in value, f"{name} CSP 缺少指令 {directive!r}：{value}")
        check(
            re.search(r"unsafe-inline|unsafe-eval|\*|https:|wss:|http://", value) is None,
            f"{name} CSP 出现不安全/远程来源：{value}",
        )

    check(data["vite"]["build"]["csp"] == prod, "Vite build 注入的生产 CSP 与共享契约不一致")
    check(data["vite"]["serve"]["csp"] == dev, "Vite serve 注入的开发 CSP 与共享契约不一致")
    check(data["vite"]["build"]["hasPlaceholder"] is False, "Vite build 输出仍残留 CSP 占位符")
    check(data["vite"]["serve"]["hasPlaceholder"] is False, "Vite serve 输出仍残留 CSP 占位符")

    html_path = OUT / "renderer" / "index.html"
    html_text = html_path.read_text(encoding="utf-8")
    html_csp = _extract_csp_meta(html_text)
    check(
        html_csp == prod,
        f"构建产物 index.html 的 CSP 与共享契约不一致：\nhtml={html_csp}\nprod={prod}",
    )
    _check_html_is_local_and_strict(html_text, "src/desktop/out/renderer/index.html")

    renderer_root = (OUT / "renderer").resolve()
    script_sources: list[str] = []
    for attrs, _body in re.findall(r"<script\b([^>]*)>(.*?)</script>", html_text, re.I | re.S):
        match = re.search(r"\bsrc\s*=\s*['\"]([^'\"]+)['\"]", attrs, re.I)
        check(match is not None, "构建 HTML 的 script 缺少 src")
        script_sources.append(match.group(1))
    link_sources: list[str] = []
    for attrs in re.findall(r"<link\b([^>]*)>", html_text, re.I | re.S):
        match = re.search(r"\bhref\s*=\s*['\"]([^'\"]+)['\"]", attrs, re.I)
        check(match is not None, "构建 HTML 的 link 缺少 href")
        link_sources.append(match.group(1))
    check(len(script_sources) >= 1 and len(link_sources) >= 1, "构建 HTML 缺少本地脚本或样式引用")
    for value in script_sources + link_sources:
        check(value.startswith("./assets/"), f"构建 HTML 资源必须指向本地 ./assets/：{value!r}")
        asset = (renderer_root / value).resolve()
        check(
            asset.is_file() and asset.stat().st_size > 0,
            f"构建 HTML 引用的资源不存在或为空：{value}",
        )
        check(asset.is_relative_to(renderer_root), f"构建 HTML 资源越出 renderer 输出目录：{value}")

    for asset in sorted((renderer_root / "assets").glob("*")):
        if asset.suffix == ".js":
            js_text = asset.read_text(encoding="utf-8")
            _assert_forbidden(
                js_text,
                [
                    ("renderer 包不得含远程 URL", r"https?://|wss?://"),
                    ("renderer 包不得调用 fetch", r"\bfetch\("),
                    ("renderer 包不得使用 XMLHttpRequest", r"XMLHttpRequest"),
                    ("renderer 包不得使用 WebSocket", r"\bWebSocket\b"),
                ],
                f"built renderer asset {asset.name}",
            )
        if asset.suffix == ".css":
            css_text = asset.read_text(encoding="utf-8")
            check(
                re.search(r"https?://|@import\b", css_text) is None,
                f"构建样式含远程资源：{asset.name}",
            )

    preload_bundle = (OUT / "preload" / "index.js").read_text(encoding="utf-8")
    check(
        preload_bundle.count("exposeInMainWorld(") == 1,
        "构建 preload 应且仅应 exposeInMainWorld 一次",
    )
    check(preload_bundle.count("ipcRenderer.invoke(") == 1, "构建 preload 应且仅应 invoke 一次")
    _assert_patterns(
        preload_bundle,
        [
            ("固定 bridge key", r"DESKTOP_BRIDGE_KEY\s*=\s*['\"]seDesktop['\"]"),
            ("固定 IPC channel", r"DESKTOP_APP_INFO_CHANNEL\s*=\s*['\"]se-desktop:app-info['\"]"),
            (
                "仅暴露 bridge",
                r"contextBridge\.exposeInMainWorld\(\s*DESKTOP_BRIDGE_KEY\s*,\s*bridge\s*\)",
            ),
            ("仅调用固定 channel", r"ipcRenderer\.invoke\(\s*DESKTOP_APP_INFO_CHANNEL\s*\)"),
        ],
        "src/desktop/out/preload/index.js",
    )
    _assert_forbidden(
        preload_bundle,
        [
            ("构建 preload 不得引入 fs", r"require\(['\"](?:node:)?fs['\"]\)"),
            ("构建 preload 不得引入 child_process", r"child_process"),
            ("构建 preload 不得注册 ipcRenderer.on", r"ipcRenderer\.on\("),
            ("构建 preload 不得调用 ipcRenderer.send", r"ipcRenderer\.send\b"),
            ("构建 preload 不得调用 ipcRenderer.sendSync", r"ipcRenderer\.sendSync\b"),
        ],
        "src/desktop/out/preload/index.js",
    )

    main_bundle = (OUT / "main" / "index.js").read_text(encoding="utf-8")
    check(
        len(re.findall(r"\bipcMain\.handle\(", main_bundle)) == 1,
        "构建 main 应且仅应注册一个 ipcMain.handle",
    )
    _assert_patterns(
        main_bundle,
        [
            ("固定 IPC channel", r"DESKTOP_APP_INFO_CHANNEL\s*=\s*['\"]se-desktop:app-info['\"]"),
            ("IPC sender 校验", r"event\.sender\s*!==\s*mainWindow\.webContents"),
            ("非预期 sender 抛错", r"Desktop app-info request came from an unexpected sender\."),
            ("退出移除 handler", r"ipcMain\.removeHandler\(DESKTOP_APP_INFO_CHANNEL\)"),
            ("权限请求处理器", r"setPermissionRequestHandler\("),
            ("权限检查处理器", r"setPermissionCheckHandler\("),
            ("屏幕媒体处理器", r"setDisplayMediaRequestHandler\("),
            (
                "拒绝 window.open",
                r"setWindowOpenHandler\(\(\)\s*=>\s*\(\{\s*action:\s*['\"]deny['\"]\s*\}\)\)",
            ),
            ("单实例锁", r"requestSingleInstanceLock\(\)"),
        ],
        "src/desktop/out/main/index.js",
    )
    _assert_forbidden(
        main_bundle,
        [
            ("构建 main 不得注册 ipcMain.on", r"\bipcMain\.on\("),
            ("构建 main 不得注册 ipcMain.handleOnce", r"\bipcMain\.handleOnce\("),
        ],
        "src/desktop/out/main/index.js",
    )

    print(
        "CSP/HTML OK: production HTML CSP == shared contract == Vite build transform; "
        "dev transform == contract development CSP (only adds ws://127.0.0.1:5173); "
        "local assets only; preload/main bundles keep single fixed IPC + sender check"
    )
    return prod


def run_smoke_and_check_report(pkg: dict[str, Any], prod_csp: str) -> None:
    npm = _find_npm()
    started = time.time()
    proc = _run(
        [npm, "--prefix", "src/desktop", "run", "smoke"],
        label="npm --prefix src/desktop run smoke",
        timeout=600,
    )
    check(
        "Desktop smoke passed: 47 checks" in (proc.stdout or ""),
        f"smoke 原始输出未声明 47 checks passed：{proc.stdout!r}",
    )

    report_path = ARTIFACTS / "smoke-report.json"
    check(report_path.is_file(), f"smoke 后缺少 {report_path}")
    check(report_path.stat().st_mtime >= started - 2, "smoke-report.json 不是本次运行的新鲜产物")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise VerifyFailure(f"smoke-report.json 无法解析：{error}") from error

    check(
        report.get("status") == "passed", f"smoke 报告 status 应为 passed：{report.get('status')!r}"
    )
    check("error" not in report, f"smoke 报告包含 error：{report.get('error')!r}")
    report_started = _parse_iso_epoch(report.get("startedAt", ""))
    report_finished = _parse_iso_epoch(report.get("finishedAt", ""))
    check(
        report_started >= started - 15,
        f"smoke 报告 startedAt 不是本次运行：{report.get('startedAt')!r}",
    )
    check(report_finished >= report_started, "smoke 报告 finishedAt 早于 startedAt")
    check(
        report.get("package") == {"name": pkg["productName"], "version": pkg["version"]},
        f"smoke 报告 package 与 package.json 不一致：{report.get('package')!r}",
    )

    checks = report.get("checks")
    check(isinstance(checks, list), "smoke 报告缺少 checks 数组")
    check(
        len(checks) == EXPECTED_SMOKE_CHECKS,
        f"smoke 报告检查项应为 {EXPECTED_SMOKE_CHECKS}，实际 {len(checks)}",
    )
    names: list[str] = []
    for item in checks:
        check(isinstance(item, dict), "smoke checks 条目不是对象")
        name = item.get("name")
        check(isinstance(name, str) and bool(name.strip()), f"smoke check 名称非法：{item!r}")
        check(item.get("passed") is True, f"smoke check 未通过：{name} | {item.get('detail')!r}")
        names.append(name)
    check(len(set(names)) == len(names), "smoke checks 存在重名")
    missing = REQUIRED_SMOKE_CHECK_NAMES - set(names)
    check(not missing, f"smoke 缺少关键验收检查项：{sorted(missing)}")

    runtime = report.get("runtime", {})
    native = runtime.get("native", {})
    check(native.get("count") == 1, f"原生窗口数量应为 1：{native.get('count')!r}")
    check(
        native.get("visible") is True and native.get("destroyed") is False, "原生窗口必须可见且存活"
    )
    check(native.get("resizable") is True, "原生窗口必须可调整大小")
    check(native.get("menuIsNull") is True, "原生菜单应已移除")
    check(
        native.get("appName") == pkg["productName"],
        f"应用名应为 {pkg['productName']!r}：{native.get('appName')!r}",
    )
    check(
        native.get("version") == pkg["version"],
        f"应用版本应为 {pkg['version']!r}：{native.get('version')!r}",
    )
    check(
        native.get("platform") == sys.platform,
        f"原生平台应为 {sys.platform!r}：{native.get('platform')!r}",
    )
    check(
        isinstance(native.get("electron"), str) and bool(native["electron"]), "缺少 Electron 版本"
    )
    bounds = native.get("bounds", {})
    content = native.get("contentBounds", {})
    check(
        bounds.get("width", 0) >= 1200 and bounds.get("height", 0) >= 800,
        f"初始窗口尺寸不足 1200x800：{bounds}",
    )
    check(
        bounds.get("width", 0) > content.get("width", 0)
        and bounds.get("height", 0) > content.get("height", 0),
        f"原生标题栏/边框未体现在 bounds 与 contentBounds 差异：bounds={bounds} content={content}",
    )
    prefs = native.get("preferences", {})
    expected_prefs = {
        "contextIsolation": True,
        "sandbox": True,
        "nodeIntegration": False,
        "nodeIntegrationInWorker": False,
        "nodeIntegrationInSubFrames": False,
        "webSecurity": True,
        "allowRunningInsecureContent": False,
        "webviewTag": False,
        "experimentalFeatures": False,
    }
    for key, value in expected_prefs.items():
        check(
            prefs.get(key) is value,
            f"原生窗口 webPreferences.{key} 应为 {value}，实际 {prefs.get(key)!r}",
        )
    check(
        runtime.get("devToolsGuard") == {"before": False, "after": False},
        f"生产窗口 DevTools 应保持关闭：{runtime.get('devToolsGuard')!r}",
    )

    renderer = runtime.get("renderer", {})
    entry_url = (OUT / "renderer" / "index.html").resolve().as_uri()
    check(
        renderer.get("url") == entry_url,
        f"renderer 应只加载构建 file URL：{renderer.get('url')!r} != {entry_url!r}",
    )
    check(
        renderer.get("readyState") == "complete",
        f"renderer 未加载完成：{renderer.get('readyState')!r}",
    )
    check(
        renderer.get("shellState") == "ready" and renderer.get("shellError") is None,
        f"renderer 未进入 ready：{renderer.get('shellState')!r} / {renderer.get('shellError')!r}",
    )
    check(renderer.get("title") == "SE · 桌面壳", f"窗口标题非预期：{renderer.get('title')!r}")
    platform_display = {"win32": "Windows", "darwin": "macOS", "linux": "Linux"}.get(
        sys.platform, "其他平台"
    )
    expected_text = {
        "name": pkg["productName"],
        "version": pkg["version"],
        "platform": platform_display,
        "status": "就绪",
    }
    text = renderer.get("text", {})
    for key, value in expected_text.items():
        check(text.get(key) == value, f"renderer 渲染 {key} 应为 {value!r}，实际 {text.get(key)!r}")
    check(
        renderer.get("info")
        == {
            "name": pkg["productName"],
            "version": pkg["version"],
            "platform": sys.platform,
            "shellStatus": "ready",
        },
        f"preload bridge 返回 appInfo 非预期：{renderer.get('info')!r}",
    )
    check(
        renderer.get("bridgeKeys") == ["getAppInfo"],
        f"preload 暴露面应仅 ['getAppInfo']：{renderer.get('bridgeKeys')!r}",
    )
    check(renderer.get("bridgeFrozen") is True, "preload bridge 必须冻结")
    check(renderer.get("infoMutationIsolated") is True, "appInfo 返回值必须只读/与主进程状态隔离")
    unsafe = renderer.get("unsafeGlobals", {})
    check(
        isinstance(unsafe, dict)
        and len(unsafe) >= 6
        and all(value == "undefined" for value in unsafe.values()),
        f"renderer 不得存在 Node/通用 IPC 全局：{unsafe!r}",
    )
    check(renderer.get("csp") == prod_csp, "renderer 实际生效 CSP 与共享契约生产 CSP 不一致")

    csp_runtime = runtime.get("csp", {})
    check(
        csp_runtime.get("inlineMarker") == "clear",
        f"内联脚本/事件处理器未被 CSP 拦截：{csp_runtime.get('inlineMarker')!r}",
    )
    check(
        csp_runtime.get("fetchProbe", {}).get("resolved") is False,
        f"CSP 未拦截任意网络 fetch：{csp_runtime.get('fetchProbe')!r}",
    )
    check(
        csp_runtime.get("imageProbe") == "error",
        f"CSP 未拦截未授权远程图片：{csp_runtime.get('imageProbe')!r}",
    )
    violations = csp_runtime.get("violations", [])
    directives = [
        item.get("effectiveDirective", "") for item in violations if isinstance(item, dict)
    ]
    check(
        any(item.startswith("script-src") for item in directives),
        f"CSP 违规未覆盖 script-src：{directives!r}",
    )
    check("connect-src" in directives, f"CSP 违规未覆盖 connect-src：{directives!r}")
    check("img-src" in directives, f"CSP 违规未覆盖 img-src：{directives!r}")
    check(
        all(item.get("disposition") == "enforce" for item in violations if isinstance(item, dict)),
        f"CSP 违规必须为 enforce：{violations!r}",
    )

    navigation = runtime.get("navigation", {})
    check(
        navigation.get("openedWindow") is None,
        f"window.open 应被拒绝：{navigation.get('openedWindow')!r}",
    )
    check(navigation.get("afterNavigation", {}).get("count") == 1, "导航攻击后应仍只有一个窗口")
    check(
        navigation.get("afterNavigation", {}).get("url") == entry_url,
        "导航攻击后 URL 应保持构建入口",
    )

    permissions = runtime.get("permissions", {})
    check(
        permissions.get("permissionStates") == {"notifications": "denied", "geolocation": "denied"},
        f"权限检查应全部 denied：{permissions!r}",
    )
    check(
        permissions.get("notificationRequest") == "denied",
        f"Notification.requestPermission 应为 denied：{permissions!r}",
    )

    theme = runtime.get("theme", {})
    light_theme = theme.get("light", {})
    dark_theme = theme.get("dark", {})
    check(
        light_theme.get("scheme") == "light" and dark_theme.get("scheme") == "dark",
        f"主题切换失败：{theme!r}",
    )
    check(
        light_theme.get("cardBackground") != dark_theme.get("cardBackground"),
        "浅色/深色卡片表面颜色应不同",
    )
    check(light_theme.get("bodyColor") != dark_theme.get("bodyColor"), "浅色/深色正文颜色应不同")
    check(
        light_theme.get("cardRadius") == "24px" and dark_theme.get("cardRadius") == "24px",
        f"renderer 样式未生效：{theme!r}",
    )

    single = runtime.get("singleInstance", {})
    before = single.get("beforeSecond", {})
    second = single.get("second", {})
    restored = single.get("restored", {})
    check(
        before.get("count") == 1
        and before.get("minimized") is True
        and before.get("visible") is False,
        f"单实例探针前主窗口未最小化：{before!r}",
    )
    check(
        second.get("code") == 0 and second.get("signal") is None,
        f"第二实例应因拿不到锁而正常退出（exit 0）：{second!r}",
    )
    check(restored.get("count") == 1, f"第二实例不得创建额外窗口：{restored!r}")
    check(
        restored.get("minimized") is False
        and restored.get("visible") is True
        and restored.get("focused") is True,
        f"第二实例应恢复并聚焦原窗口：{restored!r}",
    )

    network = report.get("network", {})
    for key in ("cspProbe", "navigationProbe", "allObserved"):
        entries = network.get(key, [])
        check(isinstance(entries, list), f"smoke network.{key} 应为数组")
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url", ""))
            if re.match(r"^(?:https?|wss?):", url, re.I):
                check(
                    entry.get("responseStatus") is None,
                    f"smoke network.{key} 出现拿到响应的远程请求：{entry!r}",
                )
            else:
                check(url.startswith("file:"), f"smoke network.{key} 出现非本地请求：{entry!r}")
    observed = network.get("allObserved", [])
    check(
        any(
            str(entry.get("url", "")).startswith("file:")
            for entry in observed
            if isinstance(entry, dict)
        ),
        "smoke 未观察到本地构建资源加载",
    )

    screenshots = report.get("screenshots", {})
    expected_light = (ARTIFACTS / "shell-light.png").resolve()
    expected_dark = (ARTIFACTS / "shell-dark.png").resolve()
    light_path = Path(str(screenshots.get("light", ""))).resolve()
    dark_path = Path(str(screenshots.get("dark", ""))).resolve()
    check(light_path == expected_light, f"浅色截图路径非预期：{light_path} != {expected_light}")
    check(dark_path == expected_dark, f"深色截图路径非预期：{dark_path} != {expected_dark}")
    for label, path in (("light", light_path), ("dark", dark_path)):
        check(path.is_file(), f"缺少 {label} 截图：{path}")
        check(path.stat().st_mtime >= started - 2, f"{label} 截图不是本次 smoke 新鲜产物：{path}")
        width, height, size = _png_size(path)
        print(
            f"screenshot {label}: {path.name} {width}x{height}, {size} bytes, mtime={path.stat().st_mtime:.3f}"
        )
    light_bytes = light_path.read_bytes()
    dark_bytes = dark_path.read_bytes()
    check(light_bytes != dark_bytes, "浅色与深色截图像素文件内容完全相同，疑似未真实切换主题")
    light_w, light_h, _ = _png_size(light_path)
    dark_w, dark_h, _ = _png_size(dark_path)
    check(
        (light_w, light_h) == (dark_w, dark_h),
        f"浅色/深色截图尺寸应一致：light={light_w}x{light_h}, dark={dark_w}x{dark_h}",
    )

    user_data = native.get("userData")
    check(isinstance(user_data, str) and bool(user_data), "smoke 未记录隔离 userData 路径")
    check(not Path(user_data).exists(), f"smoke 退出后未清理隔离 userData：{user_data}")

    print(
        f"smoke report OK: status=passed, {len(checks)}/{EXPECTED_SMOKE_CHECKS} checks passed, "
        f"native prefs/permissions/single-instance/CSP runtime probes verified, "
        f"screenshots light={light_w}x{light_h} dark={dark_w}x{dark_h} fresh and distinct, "
        "isolated userData cleaned"
    )


def run_electron_probe(pkg: dict[str, Any]) -> None:
    node = _find_node()
    env = _clean_env()
    proc = _run(
        [node, "--input-type=module", "-"],
        label="independent Electron sender-validation probe",
        timeout=120,
        input_text=ELECTRON_PROBE_JS,
        cwd=DESKTOP,
        env=env,
    )
    data = _parse_marker(proc.stdout or "", "SE_VERIFY_ELECTRON_RESULT=", "Electron probe")
    check("error" not in data, f"独立 Electron 探针异常：{data.get('error')!r}")
    check("cleanupError" not in data, f"独立 Electron 探针清理失败：{data.get('cleanupError')!r}")
    check(data.get("userDataCleanup") is True, "独立 Electron 探针退出后未清理临时 userData")

    main_probe = data.get("main", {})
    check(
        main_probe.get("bridgeKeys") == ["getAppInfo"],
        f"独立探针 bridge 暴露面非预期：{main_probe.get('bridgeKeys')!r}",
    )
    check(main_probe.get("bridgeFrozen") is True, "独立探针 bridge 未冻结")
    check(main_probe.get("getAppInfoType") == "function", "独立探针 getAppInfo 不是函数")
    check(
        main_probe.get("forbiddenBridgeKeys") == [],
        f"bridge 出现禁止键：{main_probe.get('forbiddenBridgeKeys')!r}",
    )
    forbidden_globals = main_probe.get("forbiddenGlobals", {})
    check(
        isinstance(forbidden_globals, dict)
        and set(forbidden_globals)
        >= {"require", "process", "ipcRenderer", "fs", "child_process", "module"}
        and all(value == "undefined" for value in forbidden_globals.values()),
        f"renderer 出现 Node/fs/child_process/通用 IPC 全局：{forbidden_globals!r}",
    )
    expected_info = {
        "name": pkg["productName"],
        "version": pkg["version"],
        "platform": sys.platform,
        "shellStatus": "ready",
    }
    check(
        main_probe.get("info") == expected_info,
        f"独立探针 appInfo 非预期：{main_probe.get('info')!r}",
    )

    second = data.get("second", {})
    check(
        second.get("bridgeKeys") == ["getAppInfo"],
        f"第二窗口 bridge 暴露面非预期：{second.get('bridgeKeys')!r}",
    )
    check(
        second.get("forbiddenBridgeKeys") == [],
        f"第二窗口 bridge 出现禁止键：{second.get('forbiddenBridgeKeys')!r}",
    )
    call = second.get("call", {})
    check(call.get("ok") is False, f"主进程未拒绝来自非主窗口的 appInfo 请求：{call!r}")
    message = str(call.get("message", ""))
    check("unexpected sender" in message.lower(), f"sender 校验错误信息非预期：{message!r}")
    check(
        second.get("shellState") == "error",
        f"第二窗口 renderer 应因 sender 被拒进入 error：{second.get('shellState')!r}",
    )
    check(
        "unexpected sender" in str(second.get("shellError", "")).lower(),
        f"第二窗口 renderer 未记录 sender 拒绝错误：{second.get('shellError')!r}",
    )
    check(
        data.get("afterAttack") == expected_info,
        f"sender 拒绝后原主窗口 appInfo 不应受影响：{data.get('afterAttack')!r}",
    )
    check(data.get("windowCountAfterSecondClosed") == 1, "销毁第二窗口后应只剩主窗口")
    exit_info = data.get("exit", {})
    check(
        exit_info.get("timeout") is not True,
        f"关闭最后窗口后 Electron 未在 10s 内退出：{exit_info!r}",
    )
    check(
        exit_info.get("code") == 0 and exit_info.get("signal") is None,
        f"关闭最后窗口后 Electron 应以 exit 0 退出：{exit_info!r}",
    )
    print(
        "independent Electron probe OK: renderer globals require/process/ipcRenderer/fs/child_process absent, "
        "bridge only frozen getAppInfo, foreign window appInfo rejected with 'unexpected sender', "
        "main window unaffected, closing last window exits 0, isolated userData cleaned"
    )


def main() -> int:
    if not (REPO / "src" / "desktop" / "package.json").is_file():
        print(f"FAIL #88 工作目录不是 #88 worktree：{REPO}", file=sys.stderr)
        return 1
    try:
        pkg = check_project_structure_and_scripts()
        check_static_security_contracts()
        run_build(pkg)
        run_typecheck()
        run_unit_tests()
        prod_csp = check_csp_and_built_artifacts()
        run_smoke_and_check_report(pkg, prod_csp)
        run_electron_probe(pkg)
    except VerifyFailure as error:
        print(f"FAIL #88 {error}", file=sys.stderr, flush=True)
        return 1
    print(
        "OK #88 electron-desktop-shell: structure/scripts/shared-contract, build, typecheck, "
        "16+ unit tests, prod/dev CSP & HTML口径, 47-check real Electron smoke with fresh "
        "light/dark PNGs, independent sender-validation/exit-cleanup Electron probe all passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
