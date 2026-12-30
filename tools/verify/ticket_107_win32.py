"""Win32 input/observation helper for ticket 107a runtime verification.

This helper is deliberately independent of Electron, Playwright, and app
internals. Geometry comes from Win32/DWM; the real cursor/keyboard-style mouse
input is injected through Win32 `mouse_event` after moving the system cursor.
It only observes windows and produces evidence below `.se/ctx/107a/`.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

U = ctypes.WinDLL("user32", use_last_error=True)
K = ctypes.WinDLL("kernel32", use_last_error=True)
DWM = ctypes.WinDLL("dwmapi", use_last_error=True)
try:
    U.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
except Exception:
    try:
        U.SetProcessDPIAware()
    except Exception:
        pass

LRESULT = ctypes.c_ssize_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
U.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
U.GetWindowLongW.restype = ctypes.c_long
U.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
U.GetWindowLongPtrW.restype = LRESULT
U.IsWindow.argtypes = [wt.HWND]
U.IsWindowVisible.argtypes = [wt.HWND]
U.IsWindowEnabled.argtypes = [wt.HWND]
U.IsZoomed.argtypes = [wt.HWND]
U.IsIconic.argtypes = [wt.HWND]
U.GetForegroundWindow.restype = wt.HWND
U.GetWindowTextLengthW.argtypes = [wt.HWND]
U.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
U.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
U.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
U.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
U.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
U.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
U.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
U.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
U.SetForegroundWindow.argtypes = [wt.HWND]
U.BringWindowToTop.argtypes = [wt.HWND]
U.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
U.GetWindowThreadProcessId.restype = wt.DWORD
K.GetCurrentThreadId.restype = wt.DWORD
U.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
U.GetWindow.argtypes = [wt.HWND, ctypes.c_uint]
U.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
U.GetAncestor.restype = wt.HWND
for name in ("GetDpiForWindow", "GetSystemMetricsForDpi"):
    fn = getattr(U, name, None)
    if fn is not None:
        fn.restype = ctypes.c_uint
DWM.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
DWM.DwmGetWindowAttribute.restype = ctypes.c_long
K.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
K.CreateToolhelp32Snapshot.restype = wt.HANDLE
K.Process32FirstW.argtypes = [wt.HANDLE, ctypes.c_void_p]
K.Process32NextW.argtypes = [wt.HANDLE, ctypes.c_void_p]
K.CloseHandle.argtypes = [wt.HANDLE]

TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
GA_ROOT = 2
SW_RESTORE = 9
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
SCRIPT_DIR = Path(__file__).resolve().parent
PS1 = SCRIPT_DIR / "ticket_107_native.ps1"


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


def _hwnd(value: int) -> int:
    h = int(value)
    if not U.IsWindow(h):
        raise RuntimeError(f"HWND {h} 已不存在")
    return h


def _descendants(root_pid: int) -> set[int]:
    snapshot = K.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    children: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = K.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = K.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        K.CloseHandle(snapshot)
    seen: set[int] = set()
    stack = [int(root_pid)]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        stack.extend(children.get(pid, []))
    return seen


def _window_text(hwnd: int) -> str:
    length = U.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    U.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    U.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _visible_windows(pids: set[int] | None = None) -> list[dict]:
    found: list[dict] = []
    callback_type = WNDENUMPROC

    @callback_type
    def callback(hwnd: int, _lparam: int) -> bool:
        if not U.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD()
        U.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pids is not None and int(pid.value) not in pids:
            return True
        rect = wt.RECT()
        U.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": _window_text(hwnd),
                "className": _class_name(hwnd),
                "rect": [rect.left, rect.top, rect.right, rect.bottom],
                "area": max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top),
            }
        )
        return True

    U.EnumWindows(callback, 0)
    return found


def find_main_window(root_pid: int) -> int:
    pids = _descendants(root_pid)
    windows = [
        window
        for window in _visible_windows(pids)
        if window["className"] == "Chrome_WidgetWin_1" and window["title"] and window["area"] > 0
    ]
    if not windows:
        raise RuntimeError(
            f"进程树 {root_pid} 下没有可见的 Chromium/Electron 顶层窗口（后代 PID={sorted(pids)}）"
        )
    return int(max(windows, key=lambda window: window["area"])["hwnd"])


def inspect_window(hwnd: int) -> dict:
    hwnd = _hwnd(hwnd)
    rect = wt.RECT()
    client = wt.RECT()
    origin = wt.POINT(0, 0)
    if not U.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError(ctypes.get_last_error(), "GetWindowRect failed")
    if not U.GetClientRect(hwnd, ctypes.byref(client)):
        raise OSError(ctypes.get_last_error(), "GetClientRect failed")
    if not U.ClientToScreen(hwnd, ctypes.byref(origin)):
        raise OSError(ctypes.get_last_error(), "ClientToScreen failed")
    dwm_rect = wt.RECT()
    dwm_hr = DWM.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(dwm_rect), ctypes.sizeof(dwm_rect))
    pid = wt.DWORD()
    U.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    dpi = int(U.GetDpiForWindow(hwnd)) if hasattr(U, "GetDpiForWindow") else 0
    caption = int(U.GetSystemMetricsForDpi(4, dpi)) if dpi else int(U.GetSystemMetrics(4))
    frame = int(U.GetSystemMetricsForDpi(33, dpi)) if dpi else int(U.GetSystemMetrics(33))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    cw, ch = client.right - client.left, client.bottom - client.top
    return {
        "ok": True,
        "hwnd": hwnd,
        "pid": int(pid.value),
        "title": _window_text(hwnd),
        "className": _class_name(hwnd),
        "rect": {
            "left": rect.left,
            "top": rect.top,
            "right": rect.right,
            "bottom": rect.bottom,
            "width": width,
            "height": height,
        },
        "client": {"width": cw, "height": ch, "originX": origin.x, "originY": origin.y},
        "insets": {
            "left": origin.x - rect.left,
            "top": origin.y - rect.top,
            "right": rect.right - (origin.x + cw),
            "bottom": rect.bottom - (origin.y + ch),
        },
        "dwmFrame": {
            "left": dwm_rect.left,
            "top": dwm_rect.top,
            "right": dwm_rect.right,
            "bottom": dwm_rect.bottom,
            "hr": int(dwm_hr),
        },
        "dpi": dpi,
        "metrics": {"captionHeight": caption, "frameHeight": frame},
        "style": f"0x{U.GetWindowLongPtrW(hwnd, -16) & 0xFFFFFFFF:08x}",
        "exStyle": f"0x{U.GetWindowLongPtrW(hwnd, -20) & 0xFFFFFFFF:08x}",
        "zoomed": bool(U.IsZoomed(hwnd)),
        "minimized": bool(U.IsIconic(hwnd)),
        "visible": bool(U.IsWindowVisible(hwnd)),
        "enabled": bool(U.IsWindowEnabled(hwnd)),
        "foreground": int(U.GetForegroundWindow() or 0) == hwnd,
    }


def _foreground_hwnd() -> int:
    return int(U.GetForegroundWindow() or 0)


def focus_window(hwnd: int) -> bool:
    hwnd = _hwnd(hwnd)
    if _foreground_hwnd() == hwnd:
        return True
    current_tid = K.GetCurrentThreadId()
    foreground_tid = U.GetWindowThreadProcessId(U.GetForegroundWindow(), None)
    target_tid = U.GetWindowThreadProcessId(hwnd, None)
    attached_fg = (
        bool(U.AttachThreadInput(current_tid, foreground_tid, True))
        if foreground_tid and foreground_tid != current_tid
        else False
    )
    attached_target = (
        bool(U.AttachThreadInput(current_tid, target_tid, True))
        if target_tid and target_tid != current_tid
        else False
    )
    try:
        U.BringWindowToTop(hwnd)
        U.SetForegroundWindow(hwnd)
    finally:
        if attached_target:
            U.AttachThreadInput(current_tid, target_tid, False)
        if attached_fg:
            U.AttachThreadInput(current_tid, foreground_tid, False)
    time.sleep(0.15)
    fg = _foreground_hwnd()
    return fg == hwnd or int(U.GetAncestor(fg, GA_ROOT) or 0) == hwnd


def _mouse(flags: int) -> None:
    U.mouse_event(flags, 0, 0, 0, 0)


def _powershell() -> str:
    candidates = [
        os.environ.get("SE_VERIFY_PWSH", ""),
        shutil.which("pwsh") or "",
        shutil.which("pwsh.exe") or "",
        shutil.which("powershell.exe") or "",
        str(
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        ),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise RuntimeError("找不到 PowerShell（pwsh / powershell.exe）")


def run_native_ps(mode: str, hwnd: int, out_path: str | None = None) -> dict:
    command = [
        _powershell(),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(PS1),
        "-Mode",
        mode,
        "-Hwnd",
        str(int(hwnd)),
    ]
    if out_path:
        command.extend(["-OutPath", str(Path(out_path).resolve())])
    completed = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"native ps1 {mode} exit={completed.returncode}: stdout={completed.stdout.strip()} stderr={completed.stderr.strip()}"
        )
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError(f"native ps1 {mode} 无输出: stderr={completed.stderr.strip()}")
    try:
        result = json.loads(lines[-1])
    except json.JSONDecodeError as error:
        raise RuntimeError(f"native ps1 {mode} 输出不是 JSON: {lines[-1]!r} ({error})") from error
    if not result.get("ok"):
        raise RuntimeError(f"native ps1 {mode} 返回失败: {result}")
    return result


def cmd_inspect(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd) if args.hwnd else find_main_window(args.root_pid)
    return inspect_window(hwnd)


def cmd_capture(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd) if args.hwnd else find_main_window(args.root_pid)
    result = run_native_ps("capture", hwnd, args.out)
    payload = Path(result["path"]).read_bytes()
    result["bytes"] = len(payload)
    result["sha256"] = hashlib.sha256(payload).hexdigest()
    return result


def cmd_uia(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd) if args.hwnd else find_main_window(args.root_pid)
    return run_native_ps("inspect", hwnd)


def cmd_dialog(args: argparse.Namespace) -> dict:
    pids = _descendants(args.root_pid)
    # The dialog belongs to Electron (a descendant), not to the npm/cmd root.
    windows = [
        window
        for window in _visible_windows(pids)
        if window["className"] == "#32770" and (not args.title or window["title"] == args.title)
    ]
    detailed = []
    for window in windows:
        item = inspect_window(window["hwnd"])
        item["pidInLauncherTree"] = window["pid"] in pids
        detailed.append(item)
    return {"ok": True, "windows": detailed}


def cmd_process_tree(args: argparse.Namespace) -> dict:
    snapshot = K.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    processes: list[dict] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = K.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            processes.append(
                {
                    "pid": int(entry.th32ProcessID),
                    "parentPid": int(entry.th32ParentProcessID),
                    "name": entry.szExeFile,
                }
            )
            ok = K.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        K.CloseHandle(snapshot)
    wanted = _descendants(args.root_pid)
    return {
        "ok": True,
        "rootPid": args.root_pid,
        "processes": [item for item in processes if item["pid"] in wanted],
    }


def cmd_focus(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd)
    ok = focus_window(hwnd)
    return {"ok": True, **inspect_window(hwnd), "focusRequested": True, "focusSucceeded": ok}


def cmd_restore(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd)
    before = inspect_window(hwnd)
    if before["minimized"]:
        U.ShowWindow(hwnd, SW_RESTORE)
    elif before["zoomed"]:
        U.ShowWindow(hwnd, SW_RESTORE)
    time.sleep(0.45)
    return {"ok": True, "before": before, "after": inspect_window(hwnd)}


def cmd_click(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd) if args.hwnd else None
    focus_before = focus_window(hwnd) if hwnd else None
    fg_before = _foreground_hwnd()
    U.SetCursorPos(args.x, args.y)
    time.sleep(0.12)
    actual = wt.POINT()
    U.GetCursorPos(ctypes.byref(actual))
    if (actual.x, actual.y) != (args.x, args.y):
        raise RuntimeError(
            f"SetCursorPos 未生效: wanted=({args.x},{args.y}) actual=({actual.x},{actual.y})"
        )
    for index in range(args.count):
        _mouse(MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.045)
        _mouse(MOUSEEVENTF_LEFTUP)
        if index + 1 < args.count:
            time.sleep(args.gap_ms / 1000.0)
    time.sleep(args.settle_ms / 1000.0)
    return {
        "ok": True,
        "action": "doubleclick" if args.count == 2 else "click",
        "hwnd": hwnd,
        "point": [args.x, args.y],
        "cursorAfter": [actual.x, actual.y],
        "count": args.count,
        "gapMs": args.gap_ms if args.count > 1 else None,
        "foregroundBefore": fg_before,
        "focusSucceeded": focus_before,
        "foregroundAfter": _foreground_hwnd(),
        "windowAfter": inspect_window(hwnd) if hwnd else None,
    }


def cmd_drag(args: argparse.Namespace) -> dict:
    hwnd = _hwnd(args.hwnd)
    before = inspect_window(hwnd)
    focus_before = focus_window(hwnd)
    fg_before = _foreground_hwnd()
    U.SetCursorPos(args.x, args.y)
    time.sleep(0.15)
    actual = wt.POINT()
    U.GetCursorPos(ctypes.byref(actual))
    if (actual.x, actual.y) != (args.x, args.y):
        raise RuntimeError(
            f"SetCursorPos 未生效: wanted=({args.x},{args.y}) actual=({actual.x},{actual.y})"
        )
    path: list[list[int]] = [[args.x, args.y]]
    _mouse(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.15)
    fg_during = _foreground_hwnd()
    for index in range(1, args.steps + 1):
        nx = round(args.x + (args.to_x - args.x) * index / args.steps)
        ny = round(args.y + (args.to_y - args.y) * index / args.steps)
        U.SetCursorPos(nx, ny)
        path.append([nx, ny])
        time.sleep(args.step_ms / 1000.0)
    # The native move loop follows the pointer asynchronously; let the last
    # intermediate WM_MOUSEMOVE settle before releasing capture.
    time.sleep(args.final_hold_ms / 1000.0)
    _mouse(MOUSEEVENTF_LEFTUP)
    time.sleep(args.settle_ms / 1000.0)
    after = inspect_window(hwnd)
    return {
        "ok": True,
        "action": "drag",
        "hwnd": hwnd,
        "from": [args.x, args.y],
        "to": [args.to_x, args.to_y],
        "expectedDelta": [args.to_x - args.x, args.to_y - args.y],
        "steps": args.steps,
        "stepMs": args.step_ms,
        "finalHoldMs": args.final_hold_ms,
        "path": path,
        "foregroundBefore": fg_before,
        "foregroundDuring": fg_during,
        "foregroundAfter": _foreground_hwnd(),
        "focusSucceeded": focus_before,
        "before": before,
        "after": after,
        "delta": [
            after["rect"]["left"] - before["rect"]["left"],
            after["rect"]["top"] - before["rect"]["top"],
        ],
    }


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser()
    sub = root.add_subparsers(dest="command", required=True)
    for name, handler in (("inspect", cmd_inspect), ("capture", cmd_capture), ("uia", cmd_uia)):
        p = sub.add_parser(name)
        p.add_argument("--hwnd", type=int, default=0)
        p.add_argument("--root-pid", type=int, default=0)
        if name == "capture":
            p.add_argument("--out", required=True)
        p.set_defaults(handler=handler)
    p = sub.add_parser("dialog")
    p.add_argument("--root-pid", type=int, required=True)
    p.add_argument("--title", default="")
    p.set_defaults(handler=cmd_dialog)
    p = sub.add_parser("process-tree")
    p.add_argument("--root-pid", type=int, required=True)
    p.set_defaults(handler=cmd_process_tree)
    p = sub.add_parser("focus")
    p.add_argument("--hwnd", type=int, required=True)
    p.set_defaults(handler=cmd_focus)
    p = sub.add_parser("restore")
    p.add_argument("--hwnd", type=int, required=True)
    p.set_defaults(handler=cmd_restore)
    p = sub.add_parser("click")
    p.add_argument("--hwnd", type=int, default=0)
    p.add_argument("--x", type=int, required=True)
    p.add_argument("--y", type=int, required=True)
    p.add_argument("--count", type=int, choices=(1, 2), default=1)
    p.add_argument("--gap-ms", type=int, default=80)
    p.add_argument("--settle-ms", type=int, default=350)
    p.set_defaults(handler=cmd_click)
    p = sub.add_parser("drag")
    p.add_argument("--hwnd", type=int, required=True)
    p.add_argument("--x", type=int, required=True)
    p.add_argument("--y", type=int, required=True)
    p.add_argument("--to-x", type=int, required=True)
    p.add_argument("--to-y", type=int, required=True)
    p.add_argument("--steps", type=int, default=6)
    p.add_argument("--step-ms", type=int, default=60)
    p.add_argument("--final-hold-ms", type=int, default=350)
    p.add_argument("--settle-ms", type=int, default=550)
    p.set_defaults(handler=cmd_drag)
    return root


def main() -> int:
    args = parser().parse_args()
    try:
        result = args.handler(args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as error:  # noqa: BLE001 - never emit an unparseable success-looking result
        print(
            json.dumps(
                {"ok": False, "error": f"{type(error).__name__}: {error}"}, ensure_ascii=False
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
