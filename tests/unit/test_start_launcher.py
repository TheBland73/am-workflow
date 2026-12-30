"""Regression coverage for the Windows start.exe launcher's single-instance guard."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows start.exe launcher")

_ROOT = Path(__file__).resolve().parents[2]
_LAUNCHER_SOURCE = _ROOT / "tools" / "start-launcher.cs"

_FAKE_WINDOW_SOURCE = r"""
using System;
using System.IO;
using System.Runtime.InteropServices;

internal static class FakeElectronWindow
{
    private delegate IntPtr WndProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct WNDCLASS
    {
        public uint style;
        public WndProc wndProc;
        public int classExtra;
        public int windowExtra;
        public IntPtr instance;
        public IntPtr icon;
        public IntPtr cursor;
        public IntPtr background;
        public string menuName;
        public string className;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MSG
    {
        public IntPtr hwnd;
        public uint message;
        public IntPtr wParam;
        public IntPtr lParam;
        public uint time;
        public int x;
        public int y;
    }

    private static readonly WndProc WindowProcDelegate = WindowProc;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr GetModuleHandle(string moduleName);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern ushort RegisterClassW(ref WNDCLASS windowClass);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateWindowExW(
        uint exStyle, string className, string windowName, uint style,
        int x, int y, int width, int height, IntPtr parent, IntPtr menu,
        IntPtr instance, IntPtr param
    );

    [DllImport("user32.dll")]
    private static extern IntPtr DefWindowProcW(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hwnd, int command);

    [DllImport("user32.dll")]
    private static extern int GetMessageW(out MSG msg, IntPtr hwnd, uint min, uint max);

    [DllImport("user32.dll")]
    private static extern bool TranslateMessage(ref MSG msg);

    [DllImport("user32.dll")]
    private static extern IntPtr DispatchMessageW(ref MSG msg);

    [DllImport("user32.dll")]
    private static extern void PostQuitMessage(int code);

    private static IntPtr WindowProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        if (msg == 0x0002)
        {
            PostQuitMessage(0);
            return IntPtr.Zero;
        }
        return DefWindowProcW(hwnd, msg, wParam, lParam);
    }

    [STAThread]
    private static int Main()
    {
        IntPtr instance = GetModuleHandle(null);
        WNDCLASS windowClass = new WNDCLASS();
        windowClass.wndProc = WindowProcDelegate;
        windowClass.instance = instance;
        windowClass.className = "Chrome_WidgetWin_1";
        if (RegisterClassW(ref windowClass) == 0) return 2;

        IntPtr hwnd = CreateWindowExW(
            0, "Chrome_WidgetWin_1", "SE run view", 0x00CF0000,
            100, 100, 360, 180, IntPtr.Zero, IntPtr.Zero, instance, IntPtr.Zero
        );
        if (hwnd == IntPtr.Zero) return 3;
        ShowWindow(hwnd, 5);
        string record = Environment.GetEnvironmentVariable("SE_TEST_WINDOW_RECORD");
        if (!String.IsNullOrEmpty(record)) File.WriteAllText(record, hwnd.ToInt64().ToString());
        MSG msg;
        while (GetMessageW(out msg, IntPtr.Zero, 0, 0) > 0)
        {
            TranslateMessage(ref msg);
            DispatchMessageW(ref msg);
        }
        return 0;
    }
}
"""

_FAKE_NPM = r"""@echo off
>>"%SE_TEST_NPM_COUNT%" echo started
if "%SE_TEST_NPM_MODE%"=="slowblock" goto slowblock
if "%SE_TEST_NPM_MODE%"=="block" goto block
if "%SE_TEST_NPM_MODE%"=="fail" goto fail
exit /b 0
:block
start "" /wait "%SE_TEST_ELECTRON_EXE%"
exit /b %errorlevel%
:slowblock
ping -n 7 127.0.0.1 >nul
start "" /wait "%SE_TEST_ELECTRON_EXE%"
exit /b %errorlevel%
:fail
echo fake npm failure 1>&2
exit /b 7
"""


@pytest.fixture(scope="module")
def csc() -> Path:
    compiler = (
        Path(os.environ.get("WINDIR", r"C:\Windows"))
        / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    if not compiler.is_file():
        pytest.skip("Windows C# compiler is unavailable for the launcher probe")
    return compiler


def _compile(csc_path: Path, source: Path, output: Path, target: str) -> None:
    command = [
        str(csc_path),
        "/nologo",
        f"/target:{target}",
        "/platform:anycpu",
        "/optimize+",
        "/codepage:65001",
        "/reference:System.Windows.Forms.dll",
        f"/out:{output}",
        str(source),
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, f"compile failed:\n{result.stdout}\n{result.stderr}"
    assert output.is_file()


@pytest.fixture(scope="module")
def launcher_binary(tmp_path_factory: pytest.TempPathFactory, csc: Path) -> Path:
    override = os.environ.get("SE_TEST_LAUNCHER_EXE")
    if override:
        binary = Path(override)
        assert binary.is_file(), f"SE_TEST_LAUNCHER_EXE not found: {binary}"
        return binary
    build_dir = tmp_path_factory.mktemp("launcher-source-build")
    binary = build_dir / "start.exe"
    _compile(csc, _LAUNCHER_SOURCE, binary, "winexe")
    return binary


@pytest.fixture(scope="module")
def window_helper_binary(tmp_path_factory: pytest.TempPathFactory, csc: Path) -> Path:
    build_dir = tmp_path_factory.mktemp("fake-electron-window")
    source = build_dir / "FakeElectronWindow.cs"
    source.write_text(_FAKE_WINDOW_SOURCE, encoding="utf-8")
    binary = build_dir / "electron.exe"
    _compile(csc, source, binary, "winexe")
    return binary


@pytest.fixture
def launcher_fixture(
    tmp_path: Path, launcher_binary: Path, window_helper_binary: Path
) -> dict[str, object]:
    project_root = tmp_path / "project"
    electron_exe = (
        project_root / "src" / "desktop" / "node_modules" / "electron" / "dist" / "electron.exe"
    )
    electron_exe.parent.mkdir(parents=True)
    launcher = project_root / "start.exe"
    shutil.copy2(launcher_binary, launcher)
    shutil.copy2(window_helper_binary, electron_exe)

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "npm.cmd").write_text(_FAKE_NPM, encoding="ascii")

    npm_count = tmp_path / "npm-count.txt"
    window_record = tmp_path / "window-record.txt"
    environment = os.environ.copy()
    environment["PATH"] = str(fake_bin) + os.pathsep + environment.get("PATH", "")
    environment["PATHEXT"] = environment.get("PATHEXT", ".COM;.EXE;.BAT") + ";.CMD"
    environment["SE_LAUNCHER_NO_DIALOG"] = "1"
    environment["SE_TEST_NPM_COUNT"] = str(npm_count)
    environment["SE_TEST_ELECTRON_EXE"] = str(electron_exe)
    environment["SE_TEST_WINDOW_RECORD"] = str(window_record)
    return {
        "root": project_root,
        "launcher": launcher,
        "count": npm_count,
        "window_record": window_record,
        "env": environment,
    }


def _wait_until(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _count_launches(path: Path) -> int:
    if not path.exists():
        return 0
    return len([line for line in path.read_text(encoding="ascii").splitlines() if line.strip()])


def _read_hwnd(record: Path) -> int:
    try:
        text = record.read_text(encoding="ascii").strip()
    except (FileNotFoundError, PermissionError):
        return 0
    return int(text) if text.isdigit() else 0


def _start(launcher_fixture: dict[str, object], mode: str) -> subprocess.Popen[bytes]:
    environment = dict(launcher_fixture["env"])
    environment["SE_TEST_NPM_MODE"] = mode
    return subprocess.Popen(
        [str(launcher_fixture["launcher"])],
        cwd=str(launcher_fixture["root"]),
        env=environment,
    )


def _run(
    launcher_fixture: dict[str, object], mode: str, timeout: float = 10.0
) -> subprocess.CompletedProcess[bytes]:
    environment = dict(launcher_fixture["env"])
    environment["SE_TEST_NPM_MODE"] = mode
    return subprocess.run(
        [str(launcher_fixture["launcher"])],
        cwd=str(launcher_fixture["root"]),
        env=environment,
        capture_output=True,
        timeout=timeout,
    )


def _is_window_visible(hwnd: int) -> bool:
    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    return bool(user32.IsWindowVisible(ctypes.c_void_p(hwnd)))


def _hide_window(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_int
    user32.ShowWindow(ctypes.c_void_p(hwnd), 0)  # SW_HIDE


def _close_window(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    ]
    user32.PostMessageW.restype = ctypes.c_int
    user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE


def _force_kill_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def test_duplicate_click_restores_existing_window_without_restarting_or_truncating_log(
    launcher_fixture: dict[str, object],
) -> None:
    first = _start(launcher_fixture, "block")
    first_hwnd = 0
    try:
        count = launcher_fixture["count"]
        record = launcher_fixture["window_record"]
        root = launcher_fixture["root"]
        assert _wait_until(lambda: _count_launches(count) == 1, timeout=10)
        assert _wait_until(lambda: _read_hwnd(record) != 0, timeout=10)
        first_hwnd = _read_hwnd(record)
        assert _is_window_visible(first_hwnd)

        _hide_window(first_hwnd)
        assert _wait_until(lambda: not _is_window_visible(first_hwnd), timeout=5)
        latest_log = root / ".se" / "start.log"
        run_logs = list((root / ".se" / "logs").glob("start-*.log"))
        assert len(run_logs) == 1
        log_before = latest_log.read_text(encoding="utf-8")
        archive_before = run_logs[0].read_text(encoding="utf-8")
        assert "Starting desktop development app" in log_before

        duplicate = _run(launcher_fixture, "block", timeout=5)
        assert duplicate.returncode == 0
        assert _count_launches(count) == 1
        assert _is_window_visible(first_hwnd)
        assert latest_log.read_text(encoding="utf-8") == log_before
        assert run_logs[0].read_text(encoding="utf-8") == archive_before
        assert list((root / ".se" / "logs").glob("start-*.log")) == run_logs

        _close_window(first_hwnd)
        assert first.wait(timeout=10) == 0
    finally:
        if first_hwnd:
            _close_window(first_hwnd)
        _force_kill_tree(first)

    # The mutex belongs to the launcher lifetime, not the process forever: a later start
    # must be able to launch a fresh desktop process.
    next_start = _run(launcher_fixture, "ok", timeout=10)
    assert next_start.returncode == 0
    assert _count_launches(launcher_fixture["count"]) == 2
    assert len(list((launcher_fixture["root"] / ".se" / "logs").glob("start-*.log"))) == 2


def test_duplicate_click_during_early_startup_does_not_spawn_or_overwrite_log(
    launcher_fixture: dict[str, object],
) -> None:
    first = _start(launcher_fixture, "slowblock")
    first_hwnd = 0
    try:
        count = launcher_fixture["count"]
        record = launcher_fixture["window_record"]
        root = launcher_fixture["root"]
        assert _wait_until(lambda: _count_launches(count) == 1, timeout=10)
        assert not record.exists()
        latest_log = root / ".se" / "start.log"
        log_before = latest_log.read_text(encoding="utf-8")
        assert "Starting desktop development app" in log_before

        duplicate = _run(launcher_fixture, "slowblock", timeout=5)
        assert duplicate.returncode == 0
        assert _count_launches(count) == 1
        assert not record.exists()
        assert latest_log.read_text(encoding="utf-8") == log_before
        assert len(list((root / ".se" / "logs").glob("start-*.log"))) == 1

        assert _wait_until(lambda: _read_hwnd(record) != 0, timeout=15)
        first_hwnd = _read_hwnd(record)
        assert _is_window_visible(first_hwnd)
        assert _count_launches(count) == 1
        _close_window(first_hwnd)
        assert first.wait(timeout=10) == 0
    finally:
        if first_hwnd:
            _close_window(first_hwnd)
        _force_kill_tree(first)


def test_failed_start_keeps_latest_log_and_distinct_per_run_archive(
    launcher_fixture: dict[str, object],
) -> None:
    root = launcher_fixture["root"]
    latest_log = root / ".se" / "start.log"
    runs_dir = root / ".se" / "logs"

    first = _run(launcher_fixture, "fail", timeout=10)
    assert first.returncode == 7
    first_latest = latest_log.read_text(encoding="utf-8")
    assert "fake npm failure" in first_latest
    assert "Startup failed. Exit code: 7" in first_latest
    first_logs = list(runs_dir.glob("start-*.log"))
    assert len(first_logs) == 1
    assert first_logs[0].read_text(encoding="utf-8") == first_latest

    second = _run(launcher_fixture, "fail", timeout=10)
    assert second.returncode == 7
    second_latest = latest_log.read_text(encoding="utf-8")
    second_logs = list(runs_dir.glob("start-*.log"))
    assert len(second_logs) == 2
    assert first_logs[0].read_text(encoding="utf-8") == first_latest
    updated = [path for path in second_logs if path.name != first_logs[0].name]
    assert len(updated) == 1
    assert updated[0].read_text(encoding="utf-8") == second_latest
    assert "Launcher PID: " in first_latest
    assert "Launcher PID: " in second_latest
    assert first_latest != second_latest
